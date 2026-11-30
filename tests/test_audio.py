import json
import logging
import shutil
import struct
import wave
from email.message import Message
from io import BytesIO
from pathlib import Path
from urllib.request import Request

import pytest

from btgen.config import Workspace, read_episode
from btgen.media.audio import SAMPLE_RATE, duration_frames, write_tone
from btgen.models import (
    BreathCue,
    CharacterCard,
    Coach,
    Episode,
    Narration,
    NarrationSection,
    Plan,
    PlanSection,
)
from btgen.providers import audio as clients
from btgen.providers.audio import (
    ELEVENLABS_BASE_URL,
    ELEVENLABS_OUTPUT_FORMAT,
    ElevenLabsMusicProvider,
    ElevenLabsProvider,
    LocalFileMusicProvider,
    MockMusicProvider,
    MockTTSProvider,
)
from btgen.stages.audio import (
    render_audio,
    render_music,
    schedule_section,
    split_pauses,
    split_speech,
)

LOGGER = logging.getLogger(__name__)
needs_ffmpeg = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
    reason="Bu test için ffmpeg ve ffprobe gerekiyor.",
)


@pytest.fixture
def episode() -> Episode:
    return Episode(
        category="Nefes",
        subcategory="Sakinleş",
        level="Başlangıç",
        minutes=1,
        topic="Kısa mola",
        format="Video + anlatım",
        coach=Coach(
            name="Deniz",
            gender="kadın",
            personality="sakin",
            focus="nefes",
            character=CharacterCard(age_range="30", hair="", clothing="", setting="", light=""),
            character_description="A woman in her thirties.",
        ),
    )


@pytest.fixture
def plan() -> Plan:
    return Plan(
        sections=[
            PlanSection(key="intro", title_tr="Giriş", title_en="Intro", seconds=20),
            PlanSection(
                key="breath",
                title_tr="Nefes",
                title_en="Breath",
                seconds=20,
                breaths=[BreathCue(inhale=4, exhale=6, repetitions=2)],
            ),
            PlanSection(key="close", title_tr="Kapanış", title_en="Closing", seconds=20),
        ],
        music_prompt="Warm instrumental ambient pads.",
    )


def narration(language: str) -> Narration:
    texts = {
        "tr": (
            "Merhaba, ben Deniz. [duraklama 2 sn] Birlikte nefes alalım.",
            "Nefes al. [duraklama 3 sn] Ver. [duraklama 5 sn] "
            "Yeniden al. [duraklama 3 sn] Uzun ver. [duraklama 5 sn]",
            "Kendi ritmine dön. [duraklama 2 sn] Görüşmek üzere.",
        ),
        "en": (
            "Hi, I'm Deniz. [pause 2 s] Let's breathe together.",
            "Breathe in. [pause 3 s] Breathe out. [pause 5 s] "
            "In again. [pause 3 s] Breathe out slowly. [pause 5 s]",
            "Find your own pace. [pause 2 s] See you soon.",
        ),
    }
    return Narration(
        sections=[
            NarrationSection(key=key, text=text)
            for key, text in zip(("intro", "breath", "close"), texts[language], strict=True)
        ]
    )


def test_pause_parsing() -> None:
    parts = split_pauses("Bir nefes al. [duraklama 3 sn] Sonra ver.", "tr")
    assert parts[0].pause_frames == 3 * SAMPLE_RATE
    assert parts[1].text == "Sonra ver."
    assert parts[1].pause_frames is None
    with pytest.raises(ValueError, match="geçersiz"):
        split_pauses("Gently breathe. [duraklama 2 sn]", "en")


def test_long_speech_prefers_sentence_boundaries() -> None:
    first = "Deniz kıyısında sessiz bir akşam."
    second = "Dalgalar usulca kıyıya ulaşıyor."
    text = f"{first} {second}"
    assert split_speech(text, 40) == [first, second]
    assert split_speech(text, None) == [text]
    long_text = " ".join([text] * 500)
    chunks = split_speech(long_text, ElevenLabsProvider.max_clip_characters)
    assert len(chunks) > 1
    assert max(map(len, chunks)) <= ElevenLabsProvider.max_clip_characters
    assert " ".join(chunks) == long_text


def test_schedule_validates_breath_phase_markers(plan: Plan) -> None:
    section = plan.sections[1]
    with pytest.raises(ValueError, match="4 duraklama"):
        schedule_section(section, "Nefes al. [duraklama 3 sn]", "tr")
    text = "Al. [duraklama 5 sn] Ver. [duraklama 5 sn] Al. [duraklama 3 sn] Ver. [duraklama 5 sn]"
    with pytest.raises(ValueError, match="planlanan süreye"):
        schedule_section(section, text, "tr")


@needs_ffmpeg
def test_audio_and_music_match_exact_timing(tmp_path: Path, episode: Episode, plan: Plan) -> None:
    cache = tmp_path / "cache"
    narrations = {language: narration(language) for language in ("tr", "en")}
    audio = render_audio(tmp_path, cache, episode, plan, narrations, MockTTSProvider(), LOGGER)
    first_count = len(list(cache.glob("*.wav")))
    assert first_count > 0
    rerun = render_audio(tmp_path, cache, episode, plan, narrations, MockTTSProvider(), LOGGER)
    assert audio == rerun
    assert len(list(cache.glob("*.wav"))) == first_count
    timing = json.loads((tmp_path / "zamanlar.json").read_text())
    assert timing["sample_rate"] == SAMPLE_RATE
    for language, files in audio.languages.items():
        data = timing["languages"][language]
        assert data["seconds"] == 60
        assert [phase["end"] - phase["start"] for phase in data["breaths"]] == [4, 6, 4, 6]
        for first, second in zip(data["segments"], data["segments"][1:], strict=False):
            assert first["end"] == second["start"]
        with wave.open(str(tmp_path / files.wav), "rb") as source:
            assert source.getnframes() == 60 * SAMPLE_RATE
            assert source.getnchannels() == 1
            pause = next(segment for segment in data["segments"] if segment["kind"] == "pause")
            start = round(pause["start"] * SAMPLE_RATE)
            frames = round((pause["end"] - pause["start"]) * SAMPLE_RATE)
            source.setpos(start)
            assert source.readframes(frames) == bytes(frames * 2)

    music = render_music(tmp_path, episode, plan, audio, MockMusicProvider(), LOGGER)
    assert len(music.files) == 4
    for files in music.languages.values():
        assert duration_frames(tmp_path / files.mixed_wav) == 60 * SAMPLE_RATE
        assert (tmp_path / files.mixed_mp3).is_file()


@needs_ffmpeg
def test_soundscape_wraps_and_matches_target(tmp_path: Path, episode: Episode, plan: Plan) -> None:
    ambient = episode.model_copy(update={"category": "Ses manzarası"})
    music = render_music(tmp_path, ambient, plan, None, MockMusicProvider(), LOGGER)
    track = tmp_path / music.languages["ambient"].mixed_wav
    with wave.open(str(track), "rb") as source:
        first = struct.unpack("<h", source.readframes(1))[0]
        assert source.getnframes() == 60 * SAMPLE_RATE
        source.setpos(source.getnframes() - 1)
        last = struct.unpack("<h", source.readframes(1))[0]
    assert abs(first - last) < 300


def test_local_music_cannot_escape_assets(tmp_path: Path) -> None:
    assets = tmp_path / "assets"
    assets.mkdir()
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(b"data")
    with pytest.raises(ValueError, match="bulunamadı"):
        LocalFileMusicProvider(assets, "../outside.mp3").compose(
            prompt="Müzik", seconds=60, output=tmp_path / "copy.mp3", logger=LOGGER
        )


@needs_ffmpeg
def test_elevenlabs_requests_are_structured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = tmp_path / "response.wav"
    write_tone(LOGGER, response, SAMPLE_RATE, 220)
    requests: list[Request] = []

    class AudioResponse(BytesIO):
        def __init__(self, data: bytes) -> None:
            super().__init__(data)
            self.headers = Message()
            self.headers["Content-Type"] = "audio/wav"

    def mock_urlopen(request: Request, timeout: int) -> AudioResponse:
        requests.append(request)
        return AudioResponse(response.read_bytes())

    monkeypatch.setattr(clients, "urlopen", mock_urlopen)
    ElevenLabsProvider("test-key", "eleven_multilingual_v2").synthesize(
        text="Nefes al.",
        language="tr",
        voice_id="voice/test",
        voice_settings={"stability": 0.5},
        frames_hint=SAMPLE_RATE,
        output=tmp_path / "voice.wav",
        logger=LOGGER,
    )
    ElevenLabsMusicProvider("test-key", "music_v2_5").compose(
        prompt="Warm ambient",
        seconds=600,
        output=tmp_path / "music.wav",
        logger=LOGGER,
    )
    voice, music = requests
    assert "/v1/text-to-speech/voice%2Ftest?" in voice.full_url
    assert "/v1/music?" in music.full_url
    assert all(request.get_header("Xi-api-key") == "test-key" for request in requests)
    assert json.loads(voice.data) == {
        "model_id": "eleven_multilingual_v2",
        "text": "Nefes al.",
        "voice_settings": {"stability": 0.5},
    }
    assert json.loads(music.data) == {
        "model_id": "music_v2_5",
        "prompt": "Warm ambient",
        "music_length_ms": 60_000,
        "force_instrumental": True,
    }


@pytest.mark.live
@needs_ffmpeg
def test_live_elevenlabs_voice_and_music(tmp_path: Path) -> None:
    input_path = Path(__file__).resolve().parents[1] / "girdiler" / "ornek.yaml"
    workspace = Workspace.find(input_path)
    key = workspace.secret("ELEVENLABS_API_KEY")
    coach = read_episode(input_path, workspace).coach
    voice_config = workspace.settings.providers.get("elevenlabs", {})
    music_config = workspace.settings.providers.get("elevenlabs_music", {})
    voice_model = voice_config.get("model")
    music_model = music_config.get("model")
    if not key or not coach.voice_id or not voice_model or not music_model:
        pytest.skip("Canlı ses testi için .env anahtarı, iki model ve koç ses kimliği gerekiyor.")

    voice_file = tmp_path / "elevenlabs-ses.wav"
    voice = ElevenLabsProvider(
        key,
        str(voice_model),
        str(voice_config.get("base_url") or ELEVENLABS_BASE_URL),
        str(voice_config.get("output_format") or ELEVENLABS_OUTPUT_FORMAT),
    )
    voice.synthesize(
        text="Merhaba. Kısa bir mola verelim.",
        language="tr",
        voice_id=coach.voice_id,
        voice_settings=coach.voice_settings,
        frames_hint=SAMPLE_RATE,
        output=voice_file,
        logger=LOGGER,
    )
    assert duration_frames(voice_file) > 0

    music_file = tmp_path / "elevenlabs-muzik.wav"
    music = ElevenLabsMusicProvider(
        key,
        str(music_model),
        str(music_config.get("base_url") or ELEVENLABS_BASE_URL),
        str(music_config.get("output_format") or ELEVENLABS_OUTPUT_FORMAT),
    )
    music.compose(
        prompt="Soft instrumental ambient textures. Warm pads, no percussion.",
        seconds=3,
        output=music_file,
        logger=LOGGER,
    )
    assert duration_frames(music_file) > 0
