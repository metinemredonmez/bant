import json
import logging
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from btgen.config import Workspace
from btgen.lint import lint_shots
from btgen.media.video import inspect_clip
from btgen.models import CharacterCard, Coach, Episode, Plan, PlanSection
from btgen.providers.video import GeminiVideoProvider, MockVideoProvider
from btgen.stages.video import (
    ReviewPendingError,
    ShotDirection,
    ShotPlan,
    generate_videos,
    plan_shots,
    preview_video,
    render_video,
    review_rows,
    set_review,
)

LOGGER = logging.getLogger(__name__)
MEDIA = pytest.mark.skipif(
    not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="ffmpeg ve ffprobe gerekli"
)


@pytest.fixture
def episode() -> Episode:
    return Episode(
        category="Nefes",
        subcategory="Sakinleş",
        level="Başlangıç",
        minutes=3,
        topic="Gün ortasında mola",
        format="Video + anlatım",
        coach=Coach(
            name="Deniz",
            gender="kadın",
            personality="sakin",
            focus="nefes",
            character=CharacterCard(
                age_range="30–35",
                hair="kahverengi",
                clothing="açık mavi",
                setting="stüdyo",
                light="gün ışığı",
            ),
            character_description="An adult woman wearing a sky-blue shirt in a sunlit studio.",
        ),
    )


@pytest.fixture
def plan() -> Plan:
    return Plan(
        sections=[PlanSection(key="giris", title_tr="Giriş", title_en="Intro", seconds=180)],
        music_prompt="Gentle wordless ambient tones.",
    )


@pytest.fixture
def timeline() -> dict[str, Any]:
    return {
        "languages": {
            "tr": {
                "seconds": 7.38416,
                "segments": [
                    {
                        "section": "giris",
                        "kind": "speech",
                        "text": "Derin bir nefes al.",
                        "start": 0,
                        "end": 3.1,
                    },
                    {"section": "giris", "kind": "pause", "text": "", "start": 3.1, "end": 5.1},
                    {
                        "section": "giris",
                        "kind": "speech",
                        "text": "Yavaşça ver.",
                        "start": 5.1,
                        "end": 7.38416,
                    },
                ],
            },
            "en": {
                "seconds": 7.2,
                "segments": [
                    {
                        "section": "giris",
                        "kind": "speech",
                        "text": "Take a deep breath.",
                        "start": 0,
                        "end": 2.7,
                    },
                    {"section": "giris", "kind": "pause", "text": "", "start": 2.7, "end": 4.7},
                    {
                        "section": "giris",
                        "kind": "speech",
                        "text": "Breathe out slowly.",
                        "start": 4.7,
                        "end": 7.2,
                    },
                ],
            },
        }
    }


def direction(context: dict[str, Any]) -> ShotDirection:
    return ShotDirection(
        action="She breathes softly." if context["has_person"] else "Water ripples gently.",
        camera="Wide shot, static camera.",
    )


def test_shots_cover_actual_media_time(
    episode: Episode, plan: Plan, timeline: dict[str, Any]
) -> None:
    music = {"languages": {"tr": {"seconds": 183.413621}}}
    shots = plan_shots(episode, plan, timeline, music, direction)
    assert shots.shots[0].start == 0
    assert shots.shots[-1].end == music["languages"]["tr"]["seconds"]
    assert all(5 <= shot.seconds <= 8 for shot in shots.shots)
    assert all(
        left.end == right.start for left, right in zip(shots.shots, shots.shots[1:], strict=False)
    )
    assert shots.shots[0].manual_review
    assert shots.character in shots.shots[0].prompt
    assert not lint_shots(shots.shots, shots.character)


@MEDIA
def test_render_waits_for_review_and_embeds_two_subtitle_tracks(
    tmp_path: Path,
    episode: Episode,
    plan: Plan,
    timeline: dict[str, Any],
) -> None:
    duration = 14.38416
    music = {"languages": {"tr": {"seconds": duration, "mixed_wav": "music.wav"}}}
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=mono",
            "-t",
            str(duration),
            str(tmp_path / "music.wav"),
        ],
        check=True,
    )
    shots = plan_shots(episode, plan, timeline, music, direction)
    provider = MockVideoProvider()
    assert preview_video(tmp_path, shots, provider, None).selected == 2
    result = generate_videos(tmp_path, shots, provider, None, LOGGER)
    assert result.complete and result.estimated_cost == 0
    assert review_rows(tmp_path, shots)[0].status == "elle kontrol"
    with pytest.raises(ReviewPendingError):
        render_video(tmp_path, shots, timeline, music, "Nefes Molası", LOGGER)
    set_review(tmp_path, shots, 1, "onay")
    result = render_video(tmp_path, shots, timeline, music, "Nefes Molası", LOGGER)
    output = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(tmp_path / result.mp4),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    data = json.loads(output.stdout)
    streams = data["streams"]
    assert (streams[0]["width"], streams[0]["height"]) == (1920, 1080)
    assert int(streams[0]["nb_frames"]) == round(duration * 24)
    assert float(data["format"]["duration"]) == pytest.approx(duration, abs=1 / 24)
    assert [
        stream["tags"]["language"] for stream in streams if stream["codec_type"] == "subtitle"
    ] == ["tur", "eng"]
    assert "00:00:05,100 --> 00:00:07,384" in (tmp_path / result.srt_en).read_text()
    assert "Yavaşça ver." in (tmp_path / result.srt_tr).read_text()


@MEDIA
def test_clip_limit_retry_and_broll_replacement(
    tmp_path: Path,
    episode: Episode,
    plan: Plan,
    timeline: dict[str, Any],
) -> None:
    music = {"languages": {"tr": {"seconds": 14.3}}}
    shots = plan_shots(episode, plan, timeline, music, direction)
    provider = MockVideoProvider()
    assert preview_video(tmp_path, shots, provider, None, max_shots=1).pending == 2
    partial = generate_videos(tmp_path, shots, provider, None, LOGGER, max_shots=1)
    assert not partial.complete
    complete = generate_videos(tmp_path, shots, provider, None, LOGGER, max_shots=1)
    assert complete.complete and partial.clips[0].generation == complete.clips[0].generation
    forced = generate_videos(tmp_path, shots, provider, None, LOGGER, max_shots=1, force=True)
    assert not forced.complete and forced.clips[0].generation != complete.clips[0].generation
    assert review_rows(tmp_path, shots)[1].status == "yeniden"
    complete = generate_videos(tmp_path, shots, provider, None, LOGGER, max_shots=1)
    assert complete.complete and forced.clips[0].generation == complete.clips[0].generation
    set_review(tmp_path, shots, 1, "yeniden")
    assert preview_video(tmp_path, shots, provider, None).pending == 1
    retry = generate_videos(tmp_path, shots, provider, None, LOGGER, max_shots=1)
    assert retry.clips[0].generation != complete.clips[0].generation
    assert review_rows(tmp_path, shots)[0].status == "elle kontrol"
    assert preview_video(tmp_path, shots, provider, None).pending == 0
    set_review(tmp_path, shots, 1, "b-roll", tmp_path / retry.clips[0].path)
    assert review_rows(tmp_path, shots)[0].status == "b-roll"
    assert ShotPlan.model_validate_json(shots.model_dump_json()) == shots


def test_gemini_reference_payload_and_download_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = GeminiVideoProvider(
        "test-key", "config-model", "https://example.com/v1beta", 0.104256
    )
    avatar = tmp_path / "avatar.png"
    avatar.write_bytes(b"image")
    journal = tmp_path / "journal.json"
    target = tmp_path / "clip.mp4"
    posts = []
    downloads = []

    def fake_json(
        self: GeminiVideoProvider,
        endpoint: str,
        logger: logging.Logger,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        assert endpoint == "interactions" and payload
        posts.append(payload)
        return {
            "id": "interaction-9",
            "steps": [
                {
                    "type": "model_output",
                    "content": [
                        {
                            "type": "video",
                            "uri": "https://example.com/v1beta/files/file-1:download?alt=media",
                        },
                    ],
                }
            ],
        }

    def fake_download(
        self: GeminiVideoProvider, uri: str, output: Path, logger: logging.Logger
    ) -> None:
        downloads.append(uri)
        if len(downloads) == 1:
            raise RuntimeError("indirme kesildi")
        output.write_bytes(b"video")

    monkeypatch.setattr(GeminiVideoProvider, "_json", fake_json)
    monkeypatch.setattr(GeminiVideoProvider, "_download", fake_download)
    with pytest.raises(RuntimeError, match="indirme kesildi"):
        provider.generate("Static shot.", 6.1, avatar, target, journal, LOGGER)
    provider.generate("Static shot.", 6.1, avatar, target, journal, LOGGER)
    assert target.read_bytes() == b"video" and len(posts) == 1 and len(downloads) == 2
    assert posts[0]["model"] == "config-model"
    assert posts[0]["generation_config"]["video_config"]["task"] == "reference_to_video"
    assert posts[0]["input"][0]["mime_type"] == "image/png"
    assert posts[0]["response_format"] == {
        "type": "video",
        "delivery": "uri",
        "duration": "7s",
        "aspect_ratio": "16:9",
        "resolution": "1080p",
    }
    assert provider.estimate(6.1) == pytest.approx(0.104256 * 7)


@pytest.mark.live
@MEDIA
def test_live_gemini_reference_video(tmp_path: Path) -> None:
    workspace = Workspace.find(Path(__file__))
    settings = workspace.settings.providers.get("gemini_video", {})
    key = workspace.secret("GEMINI_API_KEY")
    if not key or not settings.get("model") or not settings.get("base_url"):
        pytest.skip("Canlı video testi için .env anahtarı ve config.yaml video ayarları gerekiyor.")
    coaches_with_avatars = [
        (coach, folder / Path(coach.avatar).expanduser())
        for coach in workspace.coaches
        if coach.avatar
        for folder in (workspace.root / "koclar", workspace.root)
    ]
    match = next(
        ((coach, avatar) for coach, avatar in coaches_with_avatars if avatar.is_file()), None
    )
    if match is None:
        pytest.skip("Canlı video testi için koç kaydında yerel bir avatar dosyası gerekiyor.")
    coach, avatar = match
    provider = GeminiVideoProvider(
        key,
        str(settings["model"]),
        str(settings["base_url"]),
        float(settings.get("usd_per_second") or 0.0),
        str(settings.get("resolution") or "1080p"),
        float(settings.get("timeout") or 300),
    )
    target = tmp_path / "referans.mp4"
    prompt = (
        f"{coach.character_description} The coach remains relaxed and still. "
        "Wide shot, static camera, soft daylight. No logos or on-screen text."
    )
    provider.generate(prompt, 6, avatar, target, tmp_path / "istek.json", LOGGER)
    inspect_clip(target, 6, LOGGER)
