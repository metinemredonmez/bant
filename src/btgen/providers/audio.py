"""Interfaces and implementations for spoken and instrumental audio."""

import hashlib
import json
import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from btgen.media.audio import SAMPLE_RATE, save_pcm, write_tone

ELEVENLABS_BASE_URL = "https://api.elevenlabs.io"
ELEVENLABS_OUTPUT_FORMAT = "mp3_44100_128"


class TTSProvider(Protocol):
    uses_duration_hint: bool
    max_clip_characters: int | None

    @property
    def cache_key(self) -> str: ...

    def synthesize(
        self,
        *,
        text: str,
        language: str,
        voice_id: str,
        voice_settings: dict[str, float | bool],
        frames_hint: int,
        output: Path,
        logger: logging.Logger,
    ) -> None: ...


class MusicProvider(Protocol):
    def compose(
        self, *, prompt: str, seconds: float, output: Path, logger: logging.Logger
    ) -> None: ...


class MockTTSProvider:
    cache_key = "mock-tts-v1"
    uses_duration_hint = True
    max_clip_characters = None

    def synthesize(
        self,
        *,
        text: str,
        language: str,
        voice_id: str,
        voice_settings: dict[str, float | bool],
        frames_hint: int,
        output: Path,
        logger: logging.Logger,
    ) -> None:
        digest = hashlib.sha256(f"{language}:{voice_id}:{text}".encode()).digest()
        write_tone(logger, output, frames_hint, 165 + digest[0] % 70)


class MockMusicProvider:
    def compose(self, *, prompt: str, seconds: float, output: Path, logger: logging.Logger) -> None:
        frequency = 110 + hashlib.sha256(prompt.encode()).digest()[0] % 50
        frames = round(min(max(seconds, 3), 12) * SAMPLE_RATE)
        write_tone(logger, output, frames, frequency)


@dataclass(frozen=True)
class LocalFileMusicProvider:
    root: Path
    filename: str

    def compose(self, *, prompt: str, seconds: float, output: Path, logger: logging.Logger) -> None:
        root = self.root.resolve()
        source = (root / self.filename).resolve()
        if not source.is_relative_to(root) or not source.is_file():
            raise ValueError(f"Yerel müzik dosyası bulunamadı: {self.filename}")
        logger.info("Yerel müzik okunuyor", extra={"source": str(source)})
        shutil.copyfile(source, output)


@dataclass(frozen=True)
class ElevenLabsAudioClient:
    api_key: str = field(repr=False)
    model: str
    base_url: str = ELEVENLABS_BASE_URL
    output_format: str = ELEVENLABS_OUTPUT_FORMAT

    def post(
        self, route: str, body: dict, output: Path, logger: logging.Logger, timeout: int
    ) -> None:
        if not self.api_key or not self.model:
            raise ValueError(
                "ElevenLabs için .env anahtarı ve config.yaml model kimliği gerekiyor."
            )
        query = urlencode({"output_format": self.output_format})
        request = Request(
            f"{self.base_url.rstrip('/')}/{route}?{query}",
            data=json.dumps({"model_id": self.model, **body}, ensure_ascii=False).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        request.add_unredirected_header("xi-api-key", self.api_key)
        logger.info("ElevenLabs ses isteği", extra={"route": route, "model": self.model})
        try:
            with urlopen(request, timeout=timeout) as response:
                content_type = response.headers.get_content_type()
                if not (
                    content_type.startswith("audio/") or content_type == "application/octet-stream"
                ):
                    description = response.read(4000).decode(errors="replace")
                    logger.error(
                        "ElevenLabs beklenmedik yanıt",
                        extra={"response": description.replace(self.api_key, "[gizli]")},
                    )
                    raise ValueError(f"ElevenLabs ses dosyası yerine {content_type} döndürdü.")
                with output.open("wb") as destination:
                    shutil.copyfileobj(response, destination)
        except HTTPError as exc:
            description = exc.read(4000).decode(errors="replace")
            logger.error(
                "ElevenLabs isteği başarısız",
                extra={
                    "status": exc.code,
                    "response": description.replace(self.api_key, "[gizli]"),
                },
            )
            raise ValueError(f"ElevenLabs isteği başarısız oldu (HTTP {exc.code}).") from exc
        except (TimeoutError, URLError) as exc:
            raise ValueError(
                "ElevenLabs ses isteğinde bağlantı kurulamadı veya zaman aşımı oldu."
            ) from exc
        if output.stat().st_size == 0:
            raise ValueError("ElevenLabs boş ses dosyası döndürdü.")

    def pcm_input(self) -> tuple[str, ...]:
        if self.output_format.startswith("pcm_"):
            sample_rate = self.output_format.removeprefix("pcm_")
            return "-f", "s16le", "-ar", sample_rate, "-ac", "1"
        return ()


class ElevenLabsProvider(ElevenLabsAudioClient):
    uses_duration_hint = False
    # Below the request limits of ElevenLabs' supported multilingual speech models.
    max_clip_characters = 4000

    @property
    def cache_key(self) -> str:
        return f"elevenlabs:{self.base_url}:{self.model}:{self.output_format}"

    def synthesize(
        self,
        *,
        text: str,
        language: str,
        voice_id: str,
        voice_settings: dict[str, float | bool],
        frames_hint: int,
        output: Path,
        logger: logging.Logger,
    ) -> None:
        if not voice_id:
            raise ValueError("Gerçek seslendirme için koçun ElevenLabs ses kimliği gerekiyor.")
        body = {"text": text, "voice_settings": voice_settings}
        raw_file = output.with_name(f"{output.stem}.elevenlabs")
        self.post(
            f"v1/text-to-speech/{quote(voice_id, safe='')}", body, raw_file, logger, timeout=90
        )
        save_pcm(logger, output, *self.pcm_input(), "-i", str(raw_file))
        raw_file.unlink()


class ElevenLabsMusicProvider(ElevenLabsAudioClient):
    def compose(self, *, prompt: str, seconds: float, output: Path, logger: logging.Logger) -> None:
        # A one-minute source gives longer episodes a reusable bed and caps the generated length.
        milliseconds = round(min(max(seconds, 3), 60) * 1000)
        body = {"prompt": prompt, "music_length_ms": milliseconds, "force_instrumental": True}
        raw_file = output.with_name(f"{output.stem}.elevenlabs")
        self.post("v1/music", body, raw_file, logger, timeout=300)
        save_pcm(logger, output, *self.pcm_input(), "-i", str(raw_file))
        raw_file.unlink()
