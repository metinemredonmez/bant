from __future__ import annotations

import base64
import json
import logging
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from shutil import copyfileobj
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from btgen.media.video import FPS, color_clip
from btgen.state import read_json, write_json


class VideoProvider(Protocol):
    @property
    def identity(self) -> str: ...

    @property
    def requires_reference(self) -> bool: ...

    def estimate(self, seconds: float) -> float: ...

    def generate(
        self,
        prompt: str,
        seconds: float,
        avatar: Path | None,
        target: Path,
        journal: Path,
        logger: logging.Logger,
    ) -> None: ...


class MockVideoProvider:
    identity = "mock:color-clip-v1"
    requires_reference = False

    def estimate(self, seconds: float) -> float:
        return 0.0

    def generate(
        self,
        prompt: str,
        seconds: float,
        avatar: Path | None,
        target: Path,
        journal: Path,
        logger: logging.Logger,
    ) -> None:
        colors = ("0x9ab9c6", "0xc9dbe1", "0xd9ccbc", "0xafc5cb")
        color = colors[sum(prompt.encode("utf-8")) % len(colors)]
        color_clip(target, math.ceil(seconds * FPS), color, logger)


_IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
_FILE_PATH = re.compile(r"(?:^|/)files/([\w-]+)(?::download)?$")
_INTERACTION_ID = re.compile(r"[\w-]+")


class _GeminiRequestError(RuntimeError):
    def __init__(self, message: str, status: int | None) -> None:
        super().__init__(message)
        self.status = status


def _video_output(response: dict[str, Any]) -> dict[str, Any]:
    if isinstance(response.get("output_video"), dict):
        return response["output_video"]
    steps = response.get("steps")
    if not isinstance(steps, list):
        return {}
    for step in steps:
        if isinstance(step, dict) and step.get("type") == "model_output":
            contents = step.get("content")
            if not isinstance(contents, list):
                continue
            for content in contents:
                if isinstance(content, dict) and content.get("type") == "video":
                    return content
    return {}


def _redact_media(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _redact_media(item) for key, item in value.items() if key != "data"}
    if isinstance(value, list):
        return [_redact_media(item) for item in value]
    return value


@dataclass(frozen=True)
class GeminiVideoProvider:
    api_key: str = field(repr=False)
    model: str
    base_url: str
    usd_per_second: float
    resolution: str = "1080p"
    timeout: float = 300
    requires_reference = True

    @property
    def identity(self) -> str:
        return f"gemini-video:{self.base_url.rstrip('/')}:{self.model}:{self.resolution}"

    def estimate(self, seconds: float) -> float:
        return self.usd_per_second * math.ceil(seconds)

    def _request(self, endpoint: str, payload: dict[str, Any] | None = None) -> Request:
        data = json.dumps(payload).encode() if payload is not None else None
        request = Request(f"{self.base_url.rstrip('/')}/{endpoint}", data=data)
        request.add_header("Content-Type", "application/json")
        request.add_unredirected_header("x-goog-api-key", self.api_key)
        return request

    def _log_failure(self, logger: logging.Logger, error: HTTPError | URLError) -> None:
        detail = (
            error.read(6000).decode(errors="replace")
            if isinstance(error, HTTPError)
            else str(error.reason)
        )
        logger.error("Gemini video servis hatası: %s", detail.replace(self.api_key, "[gizli]"))

    def _json(
        self, endpoint: str, logger: logging.Logger, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        try:
            with urlopen(self._request(endpoint, payload), timeout=self.timeout) as response:
                raw = response.read()
        except (HTTPError, URLError) as exc:
            self._log_failure(logger, exc)
            status = exc.code if isinstance(exc, HTTPError) else None
            raise _GeminiRequestError(
                f"Gemini video servisine erişilemedi ({endpoint.split('/')[0]}).", status
            ) from exc
        except TimeoutError as exc:
            raise RuntimeError("Gemini video isteği zaman aşımına uğradı.") from exc
        try:
            result = json.loads(raw)
        except ValueError as exc:
            logger.error(
                "Gemini video JSON yanıtı bekleniyordu: %s", raw[:3000].decode(errors="replace")
            )
            raise RuntimeError("Gemini video servisi geçerli JSON döndürmedi.") from exc
        if not isinstance(result, dict):
            logger.error("Gemini video yanıtı: %s", str(_redact_media(result))[:6000])
            raise RuntimeError("Gemini video servisi bir JSON nesnesi döndürmedi.")
        return result

    def _download(self, uri: str, target: Path, logger: logging.Logger) -> None:
        file_match = _FILE_PATH.search(urlsplit(uri).path)
        if file_match is None:
            raise RuntimeError("Gemini video dosya kimliği çözümlenemedi.")
        endpoint = f"files/{file_match[1]}"
        expires = time.monotonic() + self.timeout
        while time.monotonic() < expires:
            result = self._json(endpoint, logger)
            state = result.get("state")
            if state == "ACTIVE":
                break
            if state != "PROCESSING":
                logger.error("Gemini video dosya yanıtı: %s", result)
                raise RuntimeError("Gemini üretilen video dosyasını hazırlayamadı.")
            time.sleep(min(5, max(0, expires - time.monotonic())))
        else:
            raise RuntimeError("Gemini video dosyası zamanında hazır olmadı.")
        try:
            request = self._request(f"{endpoint}:download?alt=media")
            with urlopen(request, timeout=self.timeout) as response, target.open("wb") as file:
                copyfileobj(response, file)
        except (HTTPError, URLError) as exc:
            self._log_failure(logger, exc)
            status = exc.code if isinstance(exc, HTTPError) else None
            raise _GeminiRequestError("Gemini video dosyası indirilemedi.", status) from exc
        except TimeoutError as exc:
            raise RuntimeError("Gemini video indirmesi zaman aşımına uğradı.") from exc

    def _save_output(self, output: dict[str, Any], target: Path, logger: logging.Logger) -> None:
        if isinstance(output.get("uri"), str):
            self._download(output["uri"], target, logger)
            return
        if isinstance(output.get("data"), str):
            try:
                target.write_bytes(base64.b64decode(output["data"], validate=True))
            except ValueError as exc:
                raise RuntimeError("Gemini geçersiz video verisi döndürdü.") from exc
            return
        raise RuntimeError("Gemini yanıtında video verisi ya da dosya adresi eksik.")

    def _parameters(self, prompt: str, seconds: float, avatar: Path | None) -> dict[str, Any]:
        content: list[dict[str, str]] = []
        mode = "text_to_video"
        if avatar is not None:
            image_type = _IMAGE_TYPES.get(avatar.suffix.lower())
            if image_type is None:
                raise ValueError(f"Avatar dosyası PNG, JPEG veya WebP olmalı: {avatar.name}")
            content.append(
                {
                    "type": "image",
                    "mime_type": image_type,
                    "data": base64.b64encode(avatar.read_bytes()).decode("ascii"),
                }
            )
            mode = "reference_to_video"
        content.append({"type": "text", "text": prompt})
        return {
            "model": self.model,
            "input": content,
            "generation_config": {"video_config": {"task": mode}},
            "response_format": {
                "type": "video",
                "delivery": "uri",
                "duration": f"{math.ceil(seconds)}s",
                "aspect_ratio": "16:9",
                "resolution": self.resolution,
            },
            "store": True,
        }

    def generate(
        self,
        prompt: str,
        seconds: float,
        avatar: Path | None,
        target: Path,
        journal: Path,
        logger: logging.Logger,
    ) -> None:
        if not self.api_key:
            raise ValueError("Gerçek video için .env dosyasına GEMINI_API_KEY ekle.")
        if journal.exists():
            recorded = read_json(journal)
            uri = recorded.get("uri")
            if isinstance(uri, str) and uri:
                try:
                    self._download(uri, target, logger)
                    return
                except _GeminiRequestError as exc:
                    if exc.status not in {404, 410}:
                        raise
            interaction_id = recorded.get("id", "")
            if not isinstance(interaction_id, str) or not _INTERACTION_ID.fullmatch(interaction_id):
                raise RuntimeError(f"Kayıtlı Gemini etkileşim kimliği okunamadı: {journal.name}")
            try:
                response = self._json(f"interactions/{interaction_id}", logger)
            except _GeminiRequestError as exc:
                if exc.status not in {404, 410}:
                    raise
                journal.unlink()
                raise RuntimeError(
                    "Gemini video kaydının süresi doldu. Yeni maliyet tahmini için komutu yeniden çalıştır."
                ) from exc
        else:
            response = self._json("interactions", logger, self._parameters(prompt, seconds, avatar))
        output = _video_output(response)
        if not output:
            logger.error("Gemini video yanıtı: %s", str(_redact_media(response))[:6000])
            raise RuntimeError("Gemini istenen video çıktısını döndürmedi.")
        saved = {
            key: value
            for key, value in (("id", response.get("id")), ("uri", output.get("uri")))
            if isinstance(value, str) and value
        }
        if saved:
            write_json(journal, saved)
        self._save_output(output, target, logger)
