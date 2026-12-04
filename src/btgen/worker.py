"""Backend'den iş alan, üreten ve sonucu geri yükleyen işçi.

Sözleşme ISCI_SOZLESMESI.md dosyasında. İşçi yalnız ayardaki backend adresine bağlanır,
işten gelen hiçbir adrese gitmez ve yalnız kendi ürettiği ses dosyalarını yükler.
"""

import logging
import re
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from fcntl import LOCK_EX, LOCK_NB, LOCK_UN, flock
from pathlib import Path
from shutil import which
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import httpx
import yaml
from dotenv import dotenv_values
from pydantic import AfterValidator, ConfigDict, Field, StringConstraints, ValidationError
from pydantic.alias_generators import to_camel

from btgen.config import BTError, Workspace, read_episode
from btgen.lint.text import spoken_text
from btgen.models import Episode, Metadata, Model, Narration, Plan
from btgen.pipeline import STAGES, RunOptions, run
from btgen.providers.remote_text import text_selector
from btgen.stages.audio import AudioTiming, MusicResult
from btgen.state import file_digest, read_json, run_logger, write_json, write_text

CONTRACT = 1
TOKEN_NAME = "BTGEN_WORKER_TOKEN"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
LEDGER = ".isci-harcama.json"
MAX_RESPONSE_BYTES = 64 * 1024
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
MAX_FAILURES = 3
MAX_BACKOFF_SECONDS = 300

Outcome = Literal["idle", "done", "failed", "lost"]


class BackendError(BTError):
    """Geçici backend hatası. Sonra yeniden denenebilir."""


class BackendRefused(BTError):
    """Backend isteği kalıcı olarak reddetti. İşçi durur."""


class LeaseLost(BTError):
    """İşin kirası artık bu işçide değil."""


class BudgetExhausted(BTError):
    """Günlük harcama sınırı doldu. İşçi durur."""


class JobFailure(BTError):
    def __init__(self, code: str, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


def _matching(pattern: str) -> AfterValidator:
    compiled = re.compile(pattern)

    def check(value: str) -> str:
        if not compiled.fullmatch(value):
            raise ValueError("Beklenen biçimde değil.")
        return value

    return AfterValidator(check)


def _plain(value: str) -> str:
    if any(unicodedata.category(char).startswith("C") for char in value):
        raise ValueError("Denetim karakteri içeremez.")
    return value


Label = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=60),
    AfterValidator(_plain),
]
Topic = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_plain),
]


class Wire(Model):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, alias_generator=to_camel, populate_by_name=True
    )


class VoiceSettings(Wire):
    stability: float | None = Field(default=None, ge=0, le=1)
    similarity_boost: float | None = Field(default=None, ge=0, le=1)
    style: float | None = Field(default=None, ge=0, le=1)
    speed: float | None = Field(default=None, ge=0.7, le=1.2)
    use_speaker_boost: bool | None = None


class JobCoach(Wire):
    name: Label
    voice_id: Annotated[str, _matching(r"[A-Za-z0-9]{0,64}")] = ""
    voice_settings: VoiceSettings = Field(default_factory=VoiceSettings)


class Brief(Wire):
    category: Label
    subcategory: Label | None = None
    level: Label | None = None
    minutes: float | None = Field(default=None, ge=1, le=60)
    topic: Topic | None = None


class Job(Wire):
    id: Annotated[str, _matching(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")]
    lease_token: Annotated[str, _matching(r"[\x21-\x7e]{16,512}")]
    lease_seconds: int = Field(ge=30, le=3600)
    brief: dict[str, Any]
    coach: dict[str, Any]


class SectionOut(Wire):
    key: str
    title_tr: str
    title_en: str
    start_tr: float
    start_en: float
    text_tr: str
    text_en: str


class ArtifactOut(Wire):
    kind: str
    name: str
    sha256: str
    size: int


class Completion(Wire):
    title_tr: str
    title_en: str
    description_tr: str
    description_en: str
    tags: list[str]
    duration_seconds: dict[str, float]
    sections: list[SectionOut]
    artifacts: list[ArtifactOut]
    cost_usd: float
    cost_estimated: bool
    mock: bool
    ai_generated: Literal[True] = True


def _summary(error: ValidationError) -> str:
    # Girdi değerleri mesaja alınmaz; yalnız alan yolu ve kural yazılır.
    return "; ".join(
        f"{'.'.join(str(part) for part in item['loc']) or 'kayıt'}: {item['msg']}"
        for item in error.errors(include_input=False, include_url=False)[:5]
    )


def backend_address(value: str, *, real: bool) -> str:
    value = value.strip()
    if not value:
        raise BTError("config.yaml içinde worker.backend_url değerini doldur.")
    try:
        parts = urlsplit(value)
        host, _ = parts.hostname, parts.port
    except ValueError as exc:
        raise BTError("worker.backend_url geçerli bir adres değil.") from exc
    if (
        parts.scheme not in {"http", "https"}
        or not host
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise BTError("worker.backend_url yalnız şema, sunucu ve yol içermeli.")
    local = host in LOCAL_HOSTS
    if parts.scheme != "https" and not local:
        raise BTError("worker.backend_url https olmalı.")
    if not real and not local:
        raise BTError(
            "Yerel deneme yalnız yerel backend ile çalışır. Gerçek backend için --real kullan."
        )
    return value.rstrip("/")


def worker_token(workspace: Workspace) -> str:
    token = workspace.secret(TOKEN_NAME).strip()
    if not re.fullmatch(r"[\x21-\x7e]{32,512}", token) or len(set(token)) < 10:
        raise BTError(f".env içinde {TOKEN_NAME} değerini doldur. En az 32 rastgele karakter.")
    return token


class Backend:
    def __init__(self, base_url: str, token: str, *, client: httpx.Client | None = None):
        self.base_url = base_url
        self.token = token
        self.client = client or httpx.Client(follow_redirects=False)

    def _post(
        self, path: str, *, job: Job | None = None, timeout: float = 30, **content: Any
    ) -> bytes | None:
        """Yanıt gövdesini döndürür. İçerik yoksa (204) None döner."""
        headers = {"Authorization": f"Bearer {self.token}"}
        if job is not None:
            headers["X-Lease-Token"] = job.lease_token
        body = bytearray()
        try:
            with self.client.stream(
                "POST",
                f"{self.base_url}/{path}",
                headers=headers,
                timeout=timeout,
                follow_redirects=False,
                **content,
            ) as response:
                status = response.status_code
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise BackendRefused("Backend yanıtı beklenenden büyük.")
        except httpx.HTTPError as exc:
            raise BackendError(f"Backend bağlantı hatası ({type(exc).__name__}).") from exc
        if status == 429 or status >= 500:
            raise BackendError(f"Backend şu an yanıt vermiyor (HTTP {status}).")
        if status in {401, 403}:
            raise BackendRefused("Backend işçi anahtarını kabul etmedi.")
        if job is not None and status in {404, 409, 410}:
            raise LeaseLost("İşin kirası geçersiz.")
        if not 200 <= status < 300:
            raise BackendRefused(f"Backend isteği kabul etmedi (HTTP {status}).")
        return None if status == 204 else bytes(body)

    def claim(self, worker: str, mode: Literal["mock", "real"]) -> Job | None:
        body = self._post("jobs/claim", json={"worker": worker, "mode": mode, "contract": CONTRACT})
        if body is None:
            return None
        try:
            return Job.model_validate_json(body)
        except ValidationError as exc:
            raise BackendRefused(f"İş kaydı sözleşmeye uymuyor. {_summary(exc)}") from exc

    def progress(self, job: Job, stage: str | None, cost: float) -> None:
        self._post(f"jobs/{job.id}/progress", job=job, json={"stage": stage, "costUsd": cost})

    def upload(self, job: Job, kind: str, path: Path, sha256: str) -> None:
        with path.open("rb") as handle:
            self._post(
                f"jobs/{job.id}/artifacts",
                job=job,
                timeout=300,
                data={"kind": kind, "sha256": sha256},
                files={"file": (path.name, handle, "audio/mpeg")},
            )

    def complete(self, job: Job, result: Completion) -> None:
        self._post(
            f"jobs/{job.id}/complete", job=job, json=result.model_dump(mode="json", by_alias=True)
        )

    def fail(self, job: Job, code: str, message: str, retryable: bool) -> None:
        self._post(
            f"jobs/{job.id}/fail",
            job=job,
            json={"code": code, "message": message, "retryable": retryable},
        )


class Ledger:
    """Gün ve iş başına ayrılan harcama. Okunamıyorsa işçi iş almaz."""

    def __init__(self, path: Path):
        self.path = path

    def read(self) -> dict[str, dict[str, float]]:
        if not self.path.exists() and not self.path.is_symlink():
            return {}
        try:
            data = read_json(self.path)
            valid = isinstance(data, dict) and all(
                isinstance(day, dict)
                and all(
                    isinstance(usd, int | float) and not isinstance(usd, bool) and usd >= 0
                    for usd in day.values()
                )
                for day in data.values()
            )
        except (OSError, ValueError):
            valid = False
        if not valid:
            raise BTError(
                f"Harcama defteri okunamadı, iş alınmadı. Dosyayı denetle: {self.path.name}"
            )
        return data

    def spent(self, day: str, *, without: str | None = None) -> float:
        return sum(usd for job, usd in self.read().get(day, {}).items() if job != without)

    def entry(self, day: str, job: str) -> float:
        return self.read().get(day, {}).get(job, 0.0)

    def set(self, day: str, job: str, usd: float) -> None:
        data = self.read()
        data.setdefault(day, {})[job] = round(usd, 4)
        write_json(self.path, data)


def costs(directory: Path) -> tuple[float, bool]:
    """Bilinen harcama toplamı ve ücreti bilinmeyen adım olup olmadığı."""
    try:
        records = read_json(directory / "durum.json")
    except (OSError, ValueError):
        return 0.0, True
    known, unknown = 0.0, not isinstance(records, dict)
    for record in records.values() if isinstance(records, dict) else ():
        cost = record.get("maliyet") if isinstance(record, dict) else None
        if isinstance(cost, int | float) and not isinstance(cost, bool) and cost >= 0:
            known += cost
        elif not isinstance(record, dict) or record.get("durum") not in {"atlandı", "bekliyor"}:
            unknown = True
    return round(known, 4), unknown


def artifact_names(directory: Path) -> list[tuple[str, str]]:
    music = MusicResult.model_validate(read_json(directory / "muzik.json"))
    names: list[tuple[str, str]] = []
    for language in ("tr", "en"):
        files = music.languages.get(language)
        if files is None or not files.mp3:
            raise JobFailure("artifact", "Üretilen ses dosyaları eksik.")
        names.extend(((f"audio_{language}", files.mixed_mp3), (f"voice_{language}", files.mp3)))
    return names


def artifact_path(directory: Path, name: str) -> Path:
    path = directory / name
    if not re.fullmatch(r"[a-z0-9-]{1,64}\.mp3", name) or path.is_symlink() or not path.is_file():
        raise JobFailure("artifact", "Yüklenecek dosya iş klasöründe düz bir MP3 olmalı.")
    if not 0 < path.stat().st_size <= MAX_UPLOAD_BYTES:
        raise JobFailure("artifact", "Yüklenecek dosyanın boyutu sınır dışında.")
    with path.open("rb") as handle:
        head = handle.read(3)
    framed = len(head) == 3 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0
    if head != b"ID3" and not framed:
        raise JobFailure("artifact", "Yüklenecek dosya MP3 değil.")
    return path


def completion(
    directory: Path, artifacts: list[ArtifactOut], cost: float, *, estimated: bool, mock: bool
) -> Completion:
    plan = Plan.model_validate(read_json(directory / "plan.json"))
    metadata = Metadata.model_validate(read_json(directory / "metadata.json"))
    timing = AudioTiming.model_validate(read_json(directory / "zamanlar.json"))
    music = MusicResult.model_validate(read_json(directory / "muzik.json"))
    texts: dict[str, dict[str, str]] = {}
    starts: dict[str, dict[str, float]] = {}
    try:
        for language, name in (("tr", "denetim.json"), ("en", "anlatim_en.json")):
            narration = Narration.model_validate(read_json(directory / name))
            texts[language] = {
                section.key: " ".join(spoken_text(section.text, language).split())
                for section in narration.sections
            }
            starts[language] = {}
            for segment in timing.languages[language].segments:
                starts[language].setdefault(segment.section, segment.start)
        durations = {language: music.languages[language].seconds for language in ("tr", "en")}
        sections = [
            SectionOut(
                key=section.key,
                title_tr=section.title_tr,
                title_en=section.title_en,
                start_tr=starts["tr"][section.key],
                start_en=starts["en"][section.key],
                text_tr=texts["tr"][section.key],
                text_en=texts["en"][section.key],
            )
            for section in plan.sections
        ]
    except KeyError as exc:
        raise JobFailure("artifact", "Anlatım ve ses bölümleri planla eşleşmiyor.") from exc
    return Completion(
        title_tr=metadata.title_tr,
        title_en=metadata.title_en,
        description_tr=metadata.description_tr,
        description_en=metadata.description_en,
        tags=metadata.tags,
        duration_seconds=durations,
        sections=sections,
        artifacts=artifacts,
        cost_usd=cost,
        cost_estimated=estimated,
        mock=mock,
    )


class Heartbeat:
    """Kirayı uzatır, adımı bildirir ve iş başına harcama sınırını denetler."""

    def __init__(self, backend: Backend, job: Job, directory: Path, limit: float | None):
        self.backend = backend
        self.job = job
        self.directory = directory
        self.limit = limit
        self.stage: str | None = None
        self.interval = max(job.lease_seconds / 3, 5)
        self._stop = threading.Event()
        self._lost = threading.Event()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def __enter__(self) -> "Heartbeat":
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self._send()
            except LeaseLost:
                self._lost.set()
                return
            except BTError:
                continue

    def _send(self) -> None:
        known, _ = costs(self.directory)
        with self._lock:
            self.backend.progress(self.job, self.stage, known)

    def ensure(self) -> None:
        if self._lost.is_set():
            raise LeaseLost("İşin kirası geçersiz.")

    def advance(self, message: str) -> None:
        """Hattın her adım mesajında çağrılır."""
        self.ensure()
        name = message.partition(" · ")[0]
        if name not in STAGES or name == self.stage:
            return
        self.stage = name
        known, _ = costs(self.directory)
        if self.limit is not None and known > self.limit:
            raise JobFailure("job_budget", "İş başına harcama sınırı aşıldı, üretim durduruldu.")
        try:
            self._send()
        except BackendError:
            # Geçici ağ hatası üretimi kesmez; kira bir sonraki bildirimde uzar.
            return


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


@dataclass
class Worker:
    workspace: Workspace
    backend: Backend
    report: Callable[[str], None]
    real: bool = False

    @property
    def runs(self) -> Path:
        return self.workspace.root / "runs"

    def _secrets(self, job: Job) -> list[str]:
        values = dotenv_values(self.workspace.root / ".env", interpolate=False).values()
        return [job.lease_token, *(value for value in values if value and len(value) >= 8)]

    def _clean(self, message: str, job: Job) -> str:
        for secret in self._secrets(job):
            message = message.replace(secret, "[gizli]")
        return " ".join(message.split())[:500]

    def run_once(self) -> Outcome:
        settings = self.workspace.settings.worker
        ledger = Ledger(self.runs / LEDGER)
        day = _today()
        if self.real and ledger.spent(day) >= (settings.daily_usd_limit or 0):
            raise BudgetExhausted("Günlük harcama sınırı doldu, yeni iş alınmadı.")
        job = self.backend.claim(settings.name, "real" if self.real else "mock")
        if job is None:
            return "idle"
        directory = self.runs / f"is-{job.id}"
        directory.mkdir(parents=True, exist_ok=True)
        self.report(f"İş alındı · {job.id}")
        with run_logger(directory) as logger:
            logger.info("İş alındı: %s", job.id)
            try:
                result = self._produce(job, directory, ledger, day, logger)
                self.backend.complete(job, result)
            except (BackendError, BackendRefused):
                raise
            except LeaseLost:
                logger.warning("Kira kaybedildi, iş bırakıldı")
                self.report(f"Kira kaybedildi, iş bırakıldı · {job.id}")
                return "lost"
            except JobFailure as exc:
                self._fail(job, exc.code, str(exc), exc.retryable, logger)
                if exc.code == "daily_budget":
                    raise BudgetExhausted(str(exc)) from exc
                return "failed"
            except Exception as exc:
                known = isinstance(exc, BTError)
                message = str(exc) if known else f"Beklenmeyen hata ({type(exc).__name__})."
                self._fail(job, "pipeline", message, False, logger)
                return "failed"
            logger.info("İş tamamlandı")
        self.report(f"İş tamamlandı · {job.id}")
        return "done"

    def _fail(
        self, job: Job, code: str, message: str, retryable: bool, logger: logging.Logger
    ) -> None:
        message = self._clean(message, job)
        logger.error("İş başarısız (%s): %s", code, message)
        self.report(f"İş başarısız · {job.id} · {message}")
        try:
            self.backend.fail(job, code, message, retryable)
        except (BackendError, LeaseLost) as exc:
            self.report(f"Başarısızlık backend'e bildirilemedi · {exc}")

    def _episode(self, job: Job, source: Path) -> Episode:
        try:
            brief = Brief.model_validate(job.brief)
            coach = JobCoach.model_validate(job.coach)
        except ValidationError as exc:
            raise JobFailure("invalid_brief", f"İş tarifi geçersiz. {_summary(exc)}") from exc
        coach_input = {
            "ad": coach.name,
            "elevenlabs_ses_kimligi": coach.voice_id,
            "ses_ayarlari": coach.voice_settings.model_dump(exclude_none=True),
        }
        fields = {
            "kategori": brief.category,
            "alt_kategori": brief.subcategory,
            "seviye": brief.level,
            "sure_dk": brief.minutes,
            "konu": brief.topic,
            "bicim": "Yalnız ses",
            "bolum_sayisi": 1,
            "koc": {key: value for key, value in coach_input.items() if value},
        }
        write_text(
            source,
            yaml.safe_dump(
                {key: value for key, value in fields.items() if value is not None},
                allow_unicode=True,
                sort_keys=False,
            ),
        )
        try:
            episode = read_episode(source, self.workspace)
        except (BTError, ValidationError) as exc:
            message = _summary(exc) if isinstance(exc, ValidationError) else str(exc)
            raise JobFailure("invalid_brief", f"İş tarifi geçersiz. {message}") from exc
        if not episode.has_narration or episode.has_podcast or episode.has_video:
            raise JobFailure("invalid_brief", "Bu işçi sürümü yalnız anlatımlı ses üretir.")
        if self.real and not episode.coach.voice_id:
            raise JobFailure("invalid_brief", f"{episode.coach.name} için ses kimliği yok.")
        return episode

    def _reserve(self, job: Job, minutes: float, ledger: Ledger, day: str) -> float:
        settings = self.workspace.settings.worker
        rate, job_limit, daily_limit = (
            settings.estimate_usd_per_minute,
            settings.job_usd_limit,
            settings.daily_usd_limit,
        )
        if rate is None or job_limit is None or daily_limit is None:
            raise BTError("İşçinin harcama sınırları tanımlı değil.")
        estimate = round(minutes * rate, 4)
        if estimate > job_limit:
            raise JobFailure(
                "job_budget",
                f"Tahmini maliyet ${estimate:.2f}, iş başına sınır ${job_limit:.2f}.",
            )
        if ledger.spent(day, without=job.id) + estimate > daily_limit:
            raise JobFailure(
                "daily_budget", "Günlük harcama sınırı bu işe yetmiyor.", retryable=True
            )
        reserved = max(ledger.entry(day, job.id), estimate)
        ledger.set(day, job.id, reserved)
        return reserved

    def _produce(
        self, job: Job, directory: Path, ledger: Ledger, day: str, logger: logging.Logger
    ) -> Completion:
        source = directory / "is-girdisi.yaml"
        episode = self._episode(job, source)
        reserved = self._reserve(job, episode.minutes, ledger, day) if self.real else 0.0
        limit = self.workspace.settings.worker.job_usd_limit if self.real else None
        with Heartbeat(self.backend, job, directory, limit) as beat:

            def progress(message: str) -> None:
                self.report(message)
                beat.advance(message)

            try:
                run(
                    source,
                    self.workspace,
                    RunOptions(real=self.real),
                    progress,
                    destination=directory,
                )
            finally:
                known, unknown = costs(directory)
                charge = max(reserved, known) if self.real else known
                if self.real:
                    ledger.set(day, job.id, charge)
            uploads: list[ArtifactOut] = []
            for kind, name in artifact_names(directory):
                beat.ensure()
                path = artifact_path(directory, name)
                digest = file_digest(path) or ""
                self.backend.upload(job, kind, path, digest)
                logger.info("Yüklendi: %s", kind)
                self.report(f"Yüklendi · {kind}")
                uploads.append(
                    ArtifactOut(kind=kind, name=name, sha256=digest, size=path.stat().st_size)
                )
            beat.ensure()
        return completion(directory, uploads, charge, estimated=unknown, mock=not self.real)


@contextmanager
def worker_lock(runs: Path) -> Iterator[None]:
    runs.mkdir(parents=True, exist_ok=True)
    with (runs / ".isci-kilit").open("a") as handle:
        try:
            flock(handle, LOCK_EX | LOCK_NB)
        except BlockingIOError as exc:
            raise BTError("Bu klasörde başka bir işçi çalışıyor.") from exc
        try:
            yield
        finally:
            flock(handle, LOCK_UN)


def preflight(workspace: Workspace, *, real: bool) -> None:
    """İş almadan önce yerel eksikleri yakalar; eksik kurulum kuyruğu tüketmez."""
    if not which("ffmpeg") or not which("ffprobe"):
        raise BTError("Ses için ffmpeg ve ffprobe kurulu olmalı.")
    if not real:
        return
    settings = workspace.settings.worker
    if None in (
        settings.job_usd_limit,
        settings.daily_usd_limit,
        settings.estimate_usd_per_minute,
    ):
        raise BTError(
            "config.yaml içinde worker.job_usd_limit, worker.daily_usd_limit ve "
            "worker.estimate_usd_per_minute değerlerini doldur."
        )
    select = text_selector(workspace, real=True)
    for task in ("plan", "anlatim_tr", "anlatim_en", "metadata"):
        select(task)
    if not workspace.secret("ELEVENLABS_API_KEY"):
        raise BTError(".env içinde ELEVENLABS_API_KEY değerini doldur.")


def serve(
    workspace: Workspace,
    report: Callable[[str], None],
    *,
    real: bool = False,
    once: bool = False,
    client: httpx.Client | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    settings = workspace.settings.worker
    address = backend_address(settings.backend_url, real=real)
    token = worker_token(workspace)
    preflight(workspace, real=real)
    worker = Worker(workspace, Backend(address, token, client=client), report, real=real)
    with worker_lock(workspace.root / "runs"):
        report("Gerçek servisler açık" if real else "Yerel deneme · sağlayıcı çağrısı yok")
        failures = 0
        delay = settings.poll_seconds
        while True:
            try:
                outcome = worker.run_once()
            except BackendError as exc:
                if once:
                    raise
                report(f"{exc} {delay:.0f} sn sonra yeniden denenecek.")
                sleep(delay)
                delay = min(delay * 2, MAX_BACKOFF_SECONDS)
                continue
            delay = settings.poll_seconds
            if outcome == "failed":
                failures += 1
            elif outcome == "done":
                failures = 0
            if once:
                if outcome == "idle":
                    report("Bekleyen iş yok.")
                if outcome in {"failed", "lost"}:
                    raise BTError("İş tamamlanamadı.")
                return
            if failures >= MAX_FAILURES:
                raise BTError(f"Üst üste {MAX_FAILURES} iş başarısız oldu, işçi durduruldu.")
            if outcome == "idle":
                sleep(settings.poll_seconds)
