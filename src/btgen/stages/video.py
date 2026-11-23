from __future__ import annotations

import logging
import math
import re
import shutil
import textwrap
from bisect import bisect_left
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from btgen.lint import video_policy
from btgen.media.video import FPS, inspect_clip, render_master
from btgen.models import Episode, Plan
from btgen.providers.video import VideoProvider
from btgen.state import digest, file_digest, write_json

_CLOCK = 1_000_000
_RISK_ACTION = re.compile(
    r"\b(foot|feet|hands?|fingers?|eyes?|posture|alignment|inhale|exhale|breath\w*|"
    r"ayak\w*|el|eller\w*|parmak\w*|göz\w*|duruş\w*|nefes\w*)\b",
    re.IGNORECASE,
)
_LOG = logging.getLogger(__name__)


class ShotDirection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: str = Field(min_length=1)
    camera: str = Field(min_length=1)


class Shot(BaseModel):
    number: int = Field(ge=1)
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    section: str
    narration: str
    action: str
    camera: str
    prompt: str
    has_person: bool
    manual_review: str | None = None

    @property
    def seconds(self) -> float:
        return round(self.end - self.start, 6)


class ShotPlan(BaseModel):
    seconds: float = Field(gt=0)
    shots: list[Shot] = Field(min_length=1)
    character: str


class ClipRecord(BaseModel):
    number: int
    path: str
    generation: str
    shot_hash: str
    input_hash: str
    content_hash: str


class ClipWork(BaseModel):
    generation: str
    input_hash: str


class VideoResult(BaseModel):
    complete: bool
    estimated_cost: float
    clips: list[ClipRecord]


class VideoEdit(BaseModel):
    mp4: str
    srt_tr: str
    srt_en: str


ReviewChoice = Literal["onay", "yeniden", "b-roll"]


class ReviewDecision(BaseModel):
    decision: ReviewChoice
    shot_hash: str
    generation: str | None = None
    path: str | None = None
    content_hash: str | None = None


@dataclass(frozen=True)
class ReviewRow:
    shot: Shot
    status: str
    clip: str | None


@dataclass(frozen=True)
class VideoPreview:
    total: int
    pending: int
    selected: int
    estimated_cost: float


class ReviewPendingError(RuntimeError):
    pass


def _shot_ranges(
    seconds: float, min_seconds: int | float, max_seconds: int | float, cut_marks: list[float]
) -> list[tuple[float, float]]:
    end = round(seconds * _CLOCK)
    minimum = round(min_seconds * _CLOCK)
    maximum = round(max_seconds * _CLOCK)
    count = math.ceil(end / maximum)
    if end < count * minimum:
        raise ValueError(
            f"{seconds:.3f} saniyelik ses, {min_seconds}–{max_seconds} sn aralığına bölünemedi."
        )
    marks = sorted({round(mark * _CLOCK) for mark in cut_marks})
    starts = [0]
    for remaining in range(count - 1, 0, -1):
        start = starts[-1]
        low = max(start + minimum, end - remaining * maximum)
        high = min(start + maximum, end - remaining * minimum)
        target = start + round((end - start) / (remaining + 1))
        index = bisect_left(marks, target)
        nearby = [
            mark
            for mark in marks[max(0, index - 1) : index + 1]
            if low <= mark <= high and abs(mark - target) <= 0.65 * _CLOCK
        ]
        starts.append(min(nearby, key=lambda mark: abs(mark - target)) if nearby else target)
    return [
        (start / _CLOCK, stop / _CLOCK)
        for start, stop in zip(starts, [*starts[1:], end], strict=True)
    ]


def _segments(timeline: Mapping[str, Any], language: str) -> list[dict[str, Any]]:
    return timeline.get("languages", {}).get(language, {}).get("segments", [])


def _master_audio(music: Mapping[str, Any]) -> dict[str, Any]:
    languages = music["languages"]
    return languages["tr"] if "tr" in languages else languages["ambient"]


def plan_shots(
    episode: Episode,
    plan: Plan,
    timeline: Mapping[str, Any],
    music: Mapping[str, Any],
    generate_shot: Callable[[dict[str, Any]], ShotDirection],
) -> ShotPlan:
    policy = video_policy()
    seconds = float(_master_audio(music)["seconds"])
    segments = _segments(timeline, "tr")
    ranges = _shot_ranges(
        seconds, policy.min_seconds, policy.max_seconds, [item["end"] for item in segments]
    )
    sections = {item.key: item for item in plan.sections}
    physical = episode.category in {"Yoga", "Pilates"}
    scenery = episode.category in {"Ses manzarası", "Uyku hikâyesi"}
    character = episode.coach.character_description
    shots: list[Shot] = []
    for number, (start, end) in enumerate(ranges, start=1):
        matches = [item for item in segments if item["start"] < end and item["end"] > start]
        overlap: dict[str, float] = {}
        for item in matches:
            section = item["section"]
            overlap[section] = (
                overlap.get(section, 0) + min(end, item["end"]) - max(start, item["start"])
            )
        key = max(overlap, key=overlap.__getitem__) if overlap else "ambiyans"
        speech = " ".join(item["text"] for item in matches if item["kind"] == "speech")
        has_person = physical or (not scenery and bool(matches) and number % 3 != 0)
        if has_person and not character.strip():
            raise ValueError(f"{episode.coach.name} için İngilizce karakter tarifi eksik.")
        context = {
            "category": episode.category,
            "subcategory": episode.subcategory,
            "topic": episode.topic,
            "section": sections[key].model_dump(mode="json") if key in sections else None,
            "number": number,
            "start": start,
            "end": end,
            "narration": speech,
            "has_person": has_person,
        }
        direction = generate_shot(context)
        subject = character if has_person else "No people."
        prompt = " ".join(
            (subject, direction.action, direction.camera, policy.palette, policy.negative_prompt)
        )
        caution = None
        if has_person and (physical or _RISK_ACTION.search(f"{speech} {direction.action}")):
            caution = "Koçun duruşunu, anatomisini ve hareketin anlatımla uyumunu kontrol et."
        shots.append(
            Shot(
                number=number,
                start=start,
                end=end,
                section=key,
                narration=speech,
                action=direction.action,
                camera=direction.camera,
                prompt=prompt,
                has_person=has_person,
                manual_review=caution,
            )
        )
    return ShotPlan(seconds=seconds, shots=shots, character=character)


def _shot_hash(shot: Shot) -> str:
    return digest(shot)


def _load[Model: BaseModel](path: Path, model: type[Model]) -> Model | None:
    try:
        return model.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def _clip_base(run_dir: Path, shot: Shot) -> Path:
    return run_dir / "cekimler" / f"{shot.number:02}"


def _clip_record(run_dir: Path, shot: Shot) -> ClipRecord | None:
    record = _load(_clip_base(run_dir, shot).with_suffix(".json"), ClipRecord)
    if record is not None and record.shot_hash == _shot_hash(shot):
        path = run_dir / record.path
        if file_digest(path) == record.content_hash:
            return record
    return None


def _review_path(run_dir: Path, shot: Shot) -> Path:
    return run_dir / "onaylar" / f"{shot.number:02}.json"


def _decision(run_dir: Path, shot: Shot) -> ReviewDecision | None:
    decision = _load(_review_path(run_dir, shot), ReviewDecision)
    return decision if decision is not None and decision.shot_hash == _shot_hash(shot) else None


def _replacement(run_dir: Path, decision: ReviewDecision | None) -> Path | None:
    if decision is None or decision.decision != "b-roll" or decision.path is None:
        return None
    path = run_dir / decision.path
    if decision.content_hash and file_digest(path) == decision.content_hash:
        return path
    return None


def _is_retry(decision: ReviewDecision | None, record: ClipRecord | None) -> bool:
    return (
        decision is not None
        and decision.decision == "yeniden"
        and record is not None
        and decision.generation == record.generation
    )


@dataclass(frozen=True)
class _Candidate:
    shot: Shot
    input_hash: str
    resume: ClipWork | None


def _selection(
    run_dir: Path,
    shot_plan: ShotPlan,
    provider: VideoProvider,
    avatar: Path | None,
    force: bool,
) -> tuple[list[_Candidate], list[ClipRecord], int]:
    avatar_hash = file_digest(avatar) if avatar is not None else None
    pending: list[_Candidate] = []
    existing = []
    replacements = 0
    for shot in shot_plan.shots:
        decision = _decision(run_dir, shot)
        if _replacement(run_dir, decision) is not None:
            replacements += 1
            continue
        input_hash = digest(
            provider.identity, _shot_hash(shot), avatar_hash if shot.has_person else None
        )
        work = _load(_clip_base(run_dir, shot).with_suffix(".bekleyen.json"), ClipWork)
        record = _clip_record(run_dir, shot)
        resume = (
            work
            if (
                work is not None
                and work.input_hash == input_hash
                and (record is None or work.generation != record.generation)
            )
            else None
        )
        if (
            force
            or resume is not None
            or record is None
            or record.input_hash != input_hash
            or _is_retry(decision, record)
        ):
            pending.append(_Candidate(shot, input_hash, resume))
        else:
            existing.append(record)
    return pending, existing, replacements


def _journal(run_dir: Path, shot: Shot, work: ClipWork) -> Path:
    return _clip_base(run_dir, shot).with_suffix(f".{work.generation}.istek.json")


def _prepare(run_dir: Path, candidate: _Candidate) -> ClipWork:
    if candidate.resume is not None:
        return candidate.resume
    path = _clip_base(run_dir, candidate.shot).with_suffix(".bekleyen.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    work = ClipWork(generation=uuid4().hex, input_hash=candidate.input_hash)
    write_json(path, work)
    return work


def _cost(run_dir: Path, selected: Sequence[_Candidate], provider: VideoProvider) -> float:
    return sum(
        provider.estimate(item.shot.seconds)
        for item in selected
        if item.resume is None or not _journal(run_dir, item.shot, item.resume).is_file()
    )


def preview_video(
    run_dir: Path,
    shot_plan: ShotPlan,
    provider: VideoProvider,
    avatar: Path | None,
    *,
    max_shots: int | None = None,
    force: bool = False,
) -> VideoPreview:
    pending, _, _ = _selection(run_dir, shot_plan, provider, avatar, force)
    selected = pending[:max_shots]
    return VideoPreview(
        len(shot_plan.shots), len(pending), len(selected), _cost(run_dir, selected, provider)
    )


def generate_videos(
    run_dir: Path,
    shot_plan: ShotPlan,
    provider: VideoProvider,
    avatar: Path | None,
    logger: logging.Logger,
    *,
    max_shots: int | None = None,
    force: bool = False,
) -> VideoResult:
    pending, complete, replacements = _selection(run_dir, shot_plan, provider, avatar, force)
    selected = pending[:max_shots]
    if provider.requires_reference and any(item.shot.has_person for item in selected):
        if avatar is None or not avatar.is_file():
            raise ValueError(
                "Gerçek kişili çekimler için koç dosyasında avatar görselinin yolunu belirt."
            )
    cost = _cost(run_dir, selected, provider)
    prepared = {
        item.shot.number: _prepare(run_dir, item) for item in (pending if force else selected)
    }
    for candidate in selected:
        shot = candidate.shot
        base = _clip_base(run_dir, shot)
        work = prepared[shot.number]
        journal = _journal(run_dir, shot, work)
        target = base.with_suffix(".mp4")
        with TemporaryDirectory(dir=target.parent, prefix=f".{base.name}-") as working:
            temporary = Path(working) / "clip.mp4"
            provider.generate(
                shot.prompt,
                shot.seconds,
                avatar if shot.has_person else None,
                temporary,
                journal,
                logger,
            )
            inspect_clip(temporary, shot.seconds, logger)
            content_hash = file_digest(temporary)
            assert content_hash is not None
            temporary.replace(target)
        record = ClipRecord(
            number=shot.number,
            path=str(target.relative_to(run_dir)),
            generation=work.generation,
            shot_hash=_shot_hash(shot),
            input_hash=candidate.input_hash,
            content_hash=content_hash,
        )
        write_json(base.with_suffix(".json"), record)
        base.with_suffix(".bekleyen.json").unlink(missing_ok=True)
        journal.unlink(missing_ok=True)
        complete.append(record)
    return VideoResult(
        complete=len(complete) + replacements == len(shot_plan.shots),
        estimated_cost=cost,
        clips=sorted(complete, key=lambda item: item.number),
    )


def review_rows(run_dir: Path, shot_plan: ShotPlan) -> list[ReviewRow]:
    rows = []
    for shot in shot_plan.shots:
        decision = _decision(run_dir, shot)
        if (replacement := _replacement(run_dir, decision)) is not None:
            rows.append(ReviewRow(shot, "b-roll", str(replacement.relative_to(run_dir))))
            continue
        record = _clip_record(run_dir, shot)
        work = _load(_clip_base(run_dir, shot).with_suffix(".bekleyen.json"), ClipWork)
        if decision is not None and decision.decision == "b-roll":
            status = "b-roll eksik"
        elif record is None:
            status = "çekim bekliyor"
        elif (
            work is not None
            and work.input_hash == record.input_hash
            and work.generation != record.generation
        ):
            status = "yeniden"
        elif _is_retry(decision, record):
            status = "yeniden"
        elif (
            decision is not None
            and decision.decision == "onay"
            and decision.generation == record.generation
        ):
            status = "onay"
        elif shot.manual_review:
            status = "elle kontrol"
        else:
            status = "hazır"
        rows.append(ReviewRow(shot, status, record.path if record else None))
    return rows


def set_review(
    run_dir: Path,
    shot_plan: ShotPlan,
    number: int,
    decision: ReviewChoice,
    replacement: Path | None = None,
    *,
    logger: logging.Logger = _LOG,
) -> None:
    shot = next((item for item in shot_plan.shots if item.number == number), None)
    if shot is None:
        raise ValueError(f"Çekim bulunamadı: {number}")
    base = _review_path(run_dir, shot)
    base.parent.mkdir(parents=True, exist_ok=True)
    stamp = _shot_hash(shot)
    if decision != "b-roll":
        record = _clip_record(run_dir, shot)
        if record is None:
            raise ValueError(f"{number} numaralı çekim henüz üretilmedi ya da dosyası değişti.")
        write_json(
            base, ReviewDecision(decision=decision, shot_hash=stamp, generation=record.generation)
        )
        return
    if replacement is None or not replacement.is_file():
        raise ValueError("B-roll için geçerli bir video dosyası belirt.")
    inspect_clip(replacement, shot.seconds, logger)
    folder = run_dir / "alternatifler"
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=folder, prefix=".b-roll-") as working:
        temporary = Path(working) / "source.mp4"
        shutil.copyfile(replacement, temporary)
        checksum = file_digest(temporary)
        assert checksum is not None
        target = folder / f"{number:02}-{checksum[:12]}.mp4"
        temporary.replace(target)
    write_json(
        base,
        ReviewDecision(
            decision=decision,
            shot_hash=stamp,
            path=str(target.relative_to(run_dir)),
            content_hash=checksum,
        ),
    )


def _srt_time(seconds: float) -> str:
    seconds, milliseconds = divmod(round(seconds * 1000), 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02},{milliseconds:03}"


def _captions(items: Sequence[tuple[float, float, str]]) -> str:
    entries = []
    for start, end, speech in items:
        lines = textwrap.wrap(" ".join(speech.split()), width=42)
        groups = [lines[index : index + 2] for index in range(0, len(lines), 2)]
        sizes = [sum(map(len, group)) for group in groups]
        position = start
        for group, size in zip(groups, sizes, strict=True):
            next_position = min(end, position + (end - start) * size / sum(sizes))
            if round(next_position * 1000) > round(position * 1000):
                entries.append(
                    "\n".join(
                        (
                            str(len(entries) + 1),
                            f"{_srt_time(position)} --> {_srt_time(next_position)}",
                            *group,
                        )
                    )
                )
            position = next_position
    return "\n\n".join(entries) + ("\n" if entries else "")


def _subtitles(timeline: Mapping[str, Any]) -> tuple[str, str]:
    original = [item for item in _segments(timeline, "tr") if item["kind"] == "speech"]
    english = [item for item in _segments(timeline, "en") if item["kind"] == "speech"]
    translated = []
    for key in dict.fromkeys(item["section"] for item in original):
        source = [item for item in original if item["section"] == key]
        target = [item for item in english if item["section"] == key]
        if len(source) == len(target):
            translated.extend(
                (tr["start"], tr["end"], en["text"]) for tr, en in zip(source, target, strict=True)
            )
        elif target:
            translated.append(
                (source[0]["start"], source[-1]["end"], " ".join(item["text"] for item in target))
            )
    return _captions([(item["start"], item["end"], item["text"]) for item in original]), _captions(
        translated
    )


def render_video(
    run_dir: Path,
    shot_plan: ShotPlan,
    timeline: Mapping[str, Any],
    music: Mapping[str, Any],
    title: str,
    logger: logging.Logger,
) -> VideoEdit:
    rows = review_rows(run_dir, shot_plan)
    blocked = [
        str(row.shot.number)
        for row in rows
        if row.clip is None or row.status not in {"hazır", "b-roll", "onay"}
    ]
    if blocked:
        raise ReviewPendingError(f"Kurgu için onay veya çekim bekleyenler: {', '.join(blocked)}.")
    clips = []
    for row in rows:
        assert row.clip is not None
        frames = round(row.shot.end * FPS) - round(row.shot.start * FPS)
        clips.append(((run_dir / row.clip).resolve(), frames))
    source = _master_audio(music)
    tr, en = _subtitles(timeline)
    with TemporaryDirectory(dir=run_dir, prefix=".kurgu-") as working:
        work_dir = Path(working).resolve()
        subs = []
        for content, name, language in (
            (tr, "altyazi-tr.srt", "tur"),
            (en, "altyazi-en.srt", "eng"),
        ):
            path = work_dir / name
            path.write_text(content, encoding="utf-8")
            if content:
                subs.append((language, path))
        output = render_master(
            clips,
            (run_dir / source["mixed_wav"]).resolve(),
            subs,
            title,
            shot_plan.seconds,
            work_dir,
            logger,
        )
        for name in ("altyazi-tr.srt", "altyazi-en.srt"):
            (work_dir / name).replace(run_dir / name)
        output.replace(run_dir / "kurgu.mp4")
    return VideoEdit(mp4="kurgu.mp4", srt_tr="altyazi-tr.srt", srt_en="altyazi-en.srt")
