"""Render narration, measured timing, and publication audio."""

import fcntl
import hashlib
import json
import logging
import re
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from btgen.media.audio import (
    SAMPLE_RATE,
    concatenate,
    crossfade_wrap,
    duration_frames,
    encode_mp3,
    enforce_frames,
    mix_music,
    normalize,
    prepare_music,
    repeat_music,
    verify_audio,
    write_silence,
)
from btgen.models import Episode, Narration, NarrationSection, Plan, PlanSection
from btgen.providers.audio import MusicProvider, TTSProvider

PAUSE_PATTERNS = {
    "tr": re.compile(r"\[duraklama ([0-9]+) sn\]"),
    "en": re.compile(r"\[pause ([0-9]+) s\]"),
}

BreathPhase = Literal["inhale", "hold", "exhale"]


class SegmentTiming(BaseModel):
    section: str
    kind: Literal["speech", "pause"]
    text: str
    start: float
    end: float


class BreathTiming(BaseModel):
    section: str
    phase: BreathPhase
    start: float
    end: float
    target_seconds: float


class LanguageTiming(BaseModel):
    seconds: float
    segments: list[SegmentTiming] = Field(default_factory=list)
    breaths: list[BreathTiming] = Field(default_factory=list)


class AudioTiming(BaseModel):
    sample_rate: Literal[48_000] = SAMPLE_RATE
    languages: dict[str, LanguageTiming]


class VoiceFiles(BaseModel):
    seconds: float
    wav: str
    mp3: str


class AudioResult(BaseModel):
    timing: AudioTiming
    languages: dict[str, VoiceFiles]
    files: list[str]


class MusicFiles(BaseModel):
    seconds: float
    wav: str | None = None
    mp3: str | None = None
    mixed_wav: str
    mixed_mp3: str


class MusicResult(BaseModel):
    languages: dict[str, MusicFiles]
    files: list[str]


@dataclass(frozen=True)
class SpeechPause:
    text: str
    pause_frames: int | None


@dataclass(frozen=True)
class ScheduledPair:
    pair: SpeechPause
    speech_hint: int
    phase: BreathPhase | None = None
    phase_frames: int = 0


def split_pauses(text: str, language: str) -> list[SpeechPause]:
    parts = []
    position = 0
    for match in PAUSE_PATTERNS[language].finditer(text):
        seconds = int(match.group(1))
        if seconds <= 0:
            raise ValueError("Duraklama süresi sıfırdan büyük olmalı.")
        parts.append(SpeechPause(text[position : match.start()].strip(), seconds * SAMPLE_RATE))
        position = match.end()
    remainder = text[position:].strip()
    if remainder:
        parts.append(SpeechPause(remainder, None))
    if any("[" in part.text or "]" in part.text for part in parts):
        raise ValueError("Anlatımda geçersiz duraklama işareti var.")
    return parts


def split_speech(text: str, limit: int | None) -> list[str]:
    if limit is None or len(text) <= limit:
        return [text]
    if limit <= 0:
        raise ValueError("Seslendirme sağlayıcısının metin sınırı sıfırdan büyük olmalı.")
    parts: list[str] = []
    remaining = text
    while len(remaining) > limit:
        window = remaining[: limit + 1]
        boundary = max(
            (match.start() for match in re.finditer(r"(?<=[.!?…])\s+", window)), default=0
        )
        if boundary < limit // 2:
            boundary = max((match.start() for match in re.finditer(r"\s+", window)), default=0)
        boundary = boundary or limit
        parts.append(remaining[:boundary].rstrip())
        remaining = remaining[boundary:].lstrip()
    if remaining:
        parts.append(remaining)
    return parts


def breath_phases(section: PlanSection) -> list[tuple[BreathPhase, int]]:
    phases: list[tuple[BreathPhase, int]] = []
    for breath in section.breaths:
        cycle: list[tuple[BreathPhase, float]] = [
            ("inhale", breath.inhale),
            ("hold", breath.hold),
            ("exhale", breath.exhale),
        ]
        for _ in range(breath.repetitions):
            phases.extend(
                (phase, round(seconds * SAMPLE_RATE)) for phase, seconds in cycle if seconds
            )
    return phases


def schedule_section(section: PlanSection, text: str, language: str) -> list[ScheduledPair]:
    pairs = split_pauses(text, language)
    phases = breath_phases(section)
    if phases and sum(pair.pause_frames is not None for pair in pairs) != len(phases):
        raise ValueError(
            f"{section.title_tr} bölümünde her nefes evresi için bir duraklama gerekiyor. "
            f"Plana göre {len(phases)} duraklama bekleniyor."
        )

    phase_queue = iter(phases)
    available = round(section.seconds * SAMPLE_RATE)
    fixed: list[ScheduledPair] = []
    for pair in pairs:
        phase, target_frames = next(phase_queue, (None, 0)) if pair.pause_frames else (None, 0)
        pause_frames = pair.pause_frames or 0
        speech_frames = target_frames - pause_frames if phase else 0
        if speech_frames < 0 or (speech_frames > 0 and not pair.text):
            raise ValueError(
                f"{section.title_tr} bölümündeki nefes evresi planlanan süreye uymuyor."
            )
        fixed.append(ScheduledPair(pair, speech_frames, phase, target_frames))
        available -= pause_frames + speech_frames

    weights = [
        len(pair.pair.text.split()) if pair.pair.text and not pair.speech_hint else 0
        for pair in fixed
    ]
    weight_total = sum(weights)
    start = 0
    weight_so_far = 0
    scheduled: list[ScheduledPair] = []
    for current, weight in zip(fixed, weights, strict=True):
        if not weight:
            scheduled.append(current)
            continue
        weight_so_far += weight
        stop = round(max(available, 0) * weight_so_far / weight_total)
        # The hint gives the mock provider a plausible clip even with a tight section budget.
        frames = max(SAMPLE_RATE // 5, stop - start)
        scheduled.append(ScheduledPair(current.pair, frames, current.phase, current.phase_frames))
        start = stop
    return scheduled


def cached_voice(
    cache_dir: Path,
    episode: Episode,
    provider: TTSProvider,
    text: str,
    language: str,
    frames_hint: int,
    logger: logging.Logger,
) -> Path:
    coach = episode.coach
    key = {
        "provider": provider.cache_key,
        "text": text,
        "language": language,
        "voice_id": coach.voice_id,
        "voice_settings": coach.voice_settings,
        "duration_hint": frames_hint if provider.uses_duration_hint else None,
    }
    encoded = json.dumps(key, sort_keys=True, ensure_ascii=False).encode()
    digest = hashlib.sha256(encoded).hexdigest()
    destination = cache_dir / f"{digest}.wav"
    with (cache_dir / f"{digest}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if destination.is_file():
            try:
                if duration_frames(destination) > 0:
                    logger.info("Seslendirme önbellekten alındı", extra={"sha256": digest})
                    return destination
            except (ValueError, wave.Error, EOFError):
                logger.warning(
                    "Seslendirme önbelleği yeniden oluşturuluyor", extra={"sha256": digest}
                )
        with tempfile.TemporaryDirectory(dir=cache_dir, prefix="ses-") as temporary:
            generated = Path(temporary) / "parca.wav"
            provider.synthesize(
                text=text,
                language=language,
                voice_id=coach.voice_id,
                voice_settings=coach.voice_settings,
                frames_hint=frames_hint,
                output=generated,
                logger=logger,
            )
            if duration_frames(generated) <= 0:
                raise ValueError("Seslendirme sağlayıcısı boş ses döndürdü.")
            generated.replace(destination)
    return destination


class LanguageRenderer:
    def __init__(
        self,
        work: Path,
        cache_dir: Path,
        episode: Episode,
        provider: TTSProvider,
        variant: str,
        logger: logging.Logger,
    ) -> None:
        self.work = work
        self.cache_dir = cache_dir
        self.episode = episode
        self.provider = provider
        self.variant = variant
        self.language = variant.rsplit("_", 1)[-1]
        self.logger = logger
        self.clips: list[Path] = []
        self.segments: list[SegmentTiming] = []
        self.breaths: list[BreathTiming] = []
        self.frames = 0

    def append(self, section: str, kind: Literal["speech", "pause"], text: str, path: Path) -> None:
        start = self.frames
        self.frames += duration_frames(path)
        self.clips.append(path)
        self.segments.append(
            SegmentTiming(
                section=section,
                kind=kind,
                text=text,
                start=start / SAMPLE_RATE,
                end=self.frames / SAMPLE_RATE,
            )
        )

    def speak(self, section: PlanSection, current: ScheduledPair) -> None:
        parts = split_speech(current.pair.text, self.provider.max_clip_characters)
        pause_frames = current.pair.pause_frames or 0
        timed_speech = current.phase_frames - pause_frames if current.phase else 0
        if timed_speech and len(parts) > 1:
            raise ValueError(f"{section.title_tr} bölümündeki nefes komutunu kısaltın.")
        for text in parts:
            hint = max(1, round(current.speech_hint * len(text) / len(current.pair.text)))
            speech = cached_voice(
                self.cache_dir,
                self.episode,
                self.provider,
                text,
                self.language,
                hint,
                self.logger,
            )
            if timed_speech:
                fitted = self.work / f"{self.variant}-ipuclari-{len(self.clips)}.wav"
                enforce_frames(self.logger, speech, fitted, timed_speech)
                speech = fitted
            self.append(section.key, "speech", text, speech)

    def render_section(self, section: PlanSection, schedule: list[ScheduledPair]) -> None:
        section_start = self.frames
        for current in schedule:
            start = self.frames
            pause_frames = current.pair.pause_frames
            if current.pair.text:
                self.speak(section, current)
            if pause_frames:
                if current.phase_frames == pause_frames:
                    start = self.frames
                silence = self.work / f"duraklama-{pause_frames}.wav"
                if not silence.exists():
                    write_silence(self.logger, silence, pause_frames)
                self.append(section.key, "pause", "", silence)
                if current.phase:
                    self.breaths.append(
                        BreathTiming(
                            section=section.key,
                            phase=current.phase,
                            start=start / SAMPLE_RATE,
                            end=self.frames / SAMPLE_RATE,
                            target_seconds=current.phase_frames / SAMPLE_RATE,
                        )
                    )
        measured = (self.frames - section_start) / SAMPLE_RATE
        words = sum(len(pair.pair.text.split()) for pair in schedule)
        self.logger.info(
            "Anlatım bölümünün ses süresi ölçüldü",
            extra={
                "section": section.key,
                "variant": self.variant,
                "target_seconds": section.seconds,
                "measured_seconds": measured,
                "words_per_minute": round(words * 60 / measured, 2) if measured else None,
            },
        )

    def write(self) -> tuple[VoiceFiles, LanguageTiming]:
        raw = self.work / f"{self.variant}-ham.wav"
        listing = self.work / f"{self.variant}-parcalar.ffconcat"
        wav = f"ses-{self.variant}.wav"
        mp3 = f"ses-{self.variant}.mp3"
        concatenate(self.logger, self.clips, raw, listing)
        normalize(self.logger, raw, self.work / wav)
        encode_mp3(self.logger, self.work / wav, self.work / mp3)
        verify_audio(self.logger, self.work / wav, self.frames)
        verify_audio(self.logger, self.work / mp3, self.frames)
        seconds = self.frames / SAMPLE_RATE
        return VoiceFiles(seconds=seconds, wav=wav, mp3=mp3), LanguageTiming(
            seconds=seconds, segments=self.segments, breaths=self.breaths
        )


def narration_schedule(
    plan: Plan, sections: list[NarrationSection], language: str
) -> list[tuple[PlanSection, list[ScheduledPair]]]:
    by_key = {section.key: section.text for section in sections}
    if {section.key for section in plan.sections} != by_key.keys() or len(by_key) != len(sections):
        raise ValueError("Anlatım bölümleri planla eşleşmiyor.")
    return [
        (section, schedule_section(section, by_key[section.key], language))
        for section in plan.sections
    ]


def render_audio(
    run_dir: Path,
    cache_dir: Path,
    episode: Episode,
    plan: Plan,
    narrations: dict[str, Narration],
    provider: TTSProvider,
    logger: logging.Logger,
) -> AudioResult:
    cache_dir.mkdir(parents=True, exist_ok=True)
    languages: dict[str, VoiceFiles] = {}
    timing_languages: dict[str, LanguageTiming] = {}
    files = ["zamanlar.json"]
    schedules: dict[str, list[tuple[PlanSection, list[ScheduledPair]]]] = {}
    for language, narration in narrations.items():
        schedules[language] = narration_schedule(plan, narration.sections, language)
        if narration.podcast_sections:
            schedules[f"podcast_{language}"] = narration_schedule(
                plan, narration.podcast_sections, language
            )
    with tempfile.TemporaryDirectory(dir=run_dir, prefix=".ses-") as temporary:
        work = Path(temporary)
        for variant, schedule in schedules.items():
            renderer = LanguageRenderer(work, cache_dir, episode, provider, variant, logger)
            for section, pairs in schedule:
                renderer.render_section(section, pairs)
            voice_files, timing = renderer.write()
            languages[variant] = voice_files
            timing_languages[variant] = timing
            files.extend((voice_files.wav, voice_files.mp3))
        audio_timing = AudioTiming(languages=timing_languages)
        (work / "zamanlar.json").write_text(
            audio_timing.model_dump_json(indent=2), encoding="utf-8"
        )
        for file in files:
            (work / file).replace(run_dir / file)
    return AudioResult(timing=audio_timing, languages=languages, files=files)


def render_music(
    run_dir: Path,
    episode: Episode,
    plan: Plan,
    audio: AudioResult | None,
    provider: MusicProvider,
    logger: logging.Logger,
    speech_gain_db: float = -24,
    sleep_tail_seconds: int = 20,
) -> MusicResult:
    if speech_gain_db > -12 or sleep_tail_seconds < 0:
        raise ValueError(
            "Müzik seviyesi en çok eksi on iki desibel, müzik kuyruğu en az sıfır saniye olmalı."
        )
    if audio is None and episode.category != "Ses manzarası":
        raise ValueError("Müzik miksinden önce anlatım sesi üretilmeli.")
    tail_frames = sleep_tail_seconds * SAMPLE_RATE if episode.category == "Uyku hikâyesi" else 0
    target_frames = round(episode.minutes * 60 * SAMPLE_RATE)
    if audio:
        target_frames = max(
            round(voice.seconds * SAMPLE_RATE) for voice in audio.languages.values()
        )
    target_frames += tail_frames
    languages: dict[str, MusicFiles] = {}
    files: list[str] = []
    with tempfile.TemporaryDirectory(dir=run_dir, prefix=".muzik-") as temporary:
        work = Path(temporary)
        source = work / "kaynak.wav"
        prompt = "\n".join((plan.music_prompt, *plan.layers))
        provider.compose(
            prompt=prompt, seconds=target_frames / SAMPLE_RATE, output=source, logger=logger
        )
        bed = prepare_music(logger, source, work)
        if audio:
            for language, voice in audio.languages.items():
                wav = f"muzikli-{language}.wav"
                mp3 = f"muzikli-{language}.mp3"
                voice_path = run_dir / voice.wav
                frames = duration_frames(voice_path) + tail_frames
                mix_music(logger, voice_path, bed, work / wav, frames, tail_frames, speech_gain_db)
                encode_mp3(logger, work / wav, work / mp3)
                verify_audio(logger, work / wav, frames)
                verify_audio(logger, work / mp3, frames)
                languages[language] = MusicFiles(
                    seconds=frames / SAMPLE_RATE,
                    wav=voice.wav,
                    mp3=voice.mp3,
                    mixed_wav=wav,
                    mixed_mp3=mp3,
                )
                files.extend((wav, mp3))
        else:
            wav, mp3 = "ses-manzarasi.wav", "ses-manzarasi.mp3"
            overlap = min(3 * SAMPLE_RATE, target_frames // 4)
            extended = work / "ses-manzarasi-uzatilmis.wav"
            repeat_music(logger, bed, extended, target_frames + overlap)
            crossfade_wrap(logger, extended, work / wav, overlap)
            encode_mp3(logger, work / wav, work / mp3)
            verify_audio(logger, work / wav, target_frames)
            verify_audio(logger, work / mp3, target_frames)
            languages["ambient"] = MusicFiles(
                seconds=target_frames / SAMPLE_RATE, mixed_wav=wav, mixed_mp3=mp3
            )
            files.extend((wav, mp3))
        for file in files:
            (work / file).replace(run_dir / file)
    return MusicResult(languages=languages, files=files)
