from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from pydantic import BaseModel

from btgen.config import BTError, Workspace, read_episode, slug
from btgen.lint.policy import policy
from btgen.models import Episode, Metadata, Narration, Plan, SeriesPlan
from btgen.providers.llm import LLMProvider, TextEngine
from btgen.providers.remote_text import text_selector
from btgen.render.package import Package, write_package
from btgen.stages.media import MediaOptions, media_stages, preflight_media
from btgen.stages.text import narration, plan_episode, plan_series, publishing, revise_turkish
from btgen.state import Checkpoints, digest, run_lock, run_logger, write_text

STAGES = (
    "girdi",
    "plan",
    "anlatim_tr",
    "denetim",
    "anlatim_en",
    "metadata",
    "ses",
    "muzik",
    "cekimler",
    "video",
    "onay",
    "kurgu",
    "paket",
)


@dataclass(frozen=True)
class RunOptions:
    force: bool = False
    start: str | None = None
    text_only: bool = False
    real: bool = False
    video: bool = False
    max_shots: int | None = None

    @property
    def media(self) -> MediaOptions:
        force_video = self.force or (
            self.start in STAGES and STAGES.index(self.start) <= STAGES.index("video")
        )
        return MediaOptions(self.real, not self.text_only, self.video, self.max_shots, force_video)


def run(
    input_path: Path,
    workspace: Workspace,
    options: RunOptions,
    report: Callable[[str], None],
    *,
    select: Callable[[str], LLMProvider] | None = None,
    destination: Path | None = None,
    text_key: object | None = None,
) -> list[Path]:
    if options.start is not None and options.start not in STAGES and options.start != "seri":
        raise BTError(f"Adım geçersiz. Seçenekler: {', '.join(STAGES)}.")
    episode = read_episode(input_path, workspace)
    if options.start == "seri" and episode.count == 1:
        raise BTError("--from seri en az iki bölümlü girdilerde kullanılabilir.")
    if options.text_only and options.video:
        raise BTError("--text-only ve --video birlikte kullanılamaz.")
    if options.max_shots is not None and not options.video:
        raise BTError("--max-cekim için --video seçeneği gerekiyor.")
    if select is None:
        select = text_selector(workspace, real=options.real)
    if text_key is None:
        # İşçi ayarları metni etkilemez; önbellek anahtarına girmez.
        settings = workspace.settings.model_dump(mode="json", exclude={"worker"})
        text_key = settings if options.real else "mock"
    tasks = ["plan", "metadata"]
    if episode.has_narration:
        tasks.extend(("anlatim_tr", "anlatim_en"))
    if episode.has_podcast:
        tasks.extend(("podcast_tr", "podcast_en"))
    if episode.count > 1:
        tasks.append("seri")
    if not options.text_only and episode.has_video:
        tasks.append("cekimler")
    for task in tasks:
        select(task)
    preflight_media(workspace, episode, options.media)
    suffix = "-gercek" if options.real else ""
    target = destination or workspace.root / "runs" / ((slug(input_path.stem) or "bolum") + suffix)
    if episode.count == 1:
        _run_episode(workspace, episode, target, options, report, select, text_key)
        return [target]
    with run_lock(target), run_logger(target) as logger:
        engine = TextEngine(workspace, select, logger)
        series_checkpoint = Checkpoints(
            target, ("seri",), logger, report, force=options.force or options.start == "seri"
        )
        baseline = engine.estimated_cost, engine.unknown_costs
        series = series_checkpoint.step(
            "seri",
            _key(workspace, "seri", text_key, episode),
            SeriesPlan,
            lambda: plan_series(engine, episode),
            cost=lambda result: engine.cost_since(*baseline),
        )
        write_text(
            target / "seri.md",
            "# Seri planı\n\n"
            + "\n\n".join(
                f"## {index}. {item.title}\n\n{item.topic} · {item.minutes:g} dk · {item.level}\n\n"
                f"{item.progression}"
                for index, item in enumerate(series.episodes, 1)
            )
            + "\n",
        )
        results = []
        remaining_shots = options.max_shots
        for index, item in enumerate(series.episodes, 1):
            branch = target / f"{index:02}-{slug(item.title)[:72] or 'bolum'}"
            current = episode.model_copy(
                update={
                    "index": index,
                    "topic": item.topic,
                    "minutes": item.minutes,
                    "level": item.level,
                }
            )
            selected = _run_episode(
                workspace,
                current,
                branch,
                replace(options, max_shots=remaining_shots),
                report,
                select,
                text_key,
            )
            if remaining_shots is not None:
                remaining_shots -= selected
            results.append(branch)
        return results


def _key(workspace: Workspace, task: str, text_key: object, *inputs: object) -> str:
    return digest(2, workspace.source, workspace.prompt(task), policy(), text_key, *inputs)


def _run_episode(
    workspace: Workspace,
    episode: Episode,
    directory: Path,
    options: RunOptions,
    report: Callable[[str], None],
    select: Callable[[str], LLMProvider],
    text_key: object,
) -> int:
    with run_lock(directory), run_logger(directory) as logger:
        engine = TextEngine(workspace, select, logger)
        state = Checkpoints(
            directory,
            STAGES,
            logger,
            report,
            force=options.force or options.start == "seri",
            start=options.start if options.start in STAGES else None,
        )
        state.step("girdi", digest(episode), Episode, lambda: episode)

        def text_step[T: BaseModel](
            name: str, key: str, schema: type[T], action: Callable[[], T]
        ) -> T:
            baseline = engine.estimated_cost, engine.unknown_costs
            return state.step(
                name, key, schema, action, cost=lambda result: engine.cost_since(*baseline)
            )

        plan = text_step(
            "plan",
            _key(workspace, "plan", text_key, episode),
            Plan,
            lambda: plan_episode(engine, episode),
        )
        if episode.has_narration:
            draft_key = _key(
                workspace, "anlatim_tr", text_key, episode, plan, workspace.prompt("podcast_tr")
            )
            draft = text_step(
                "anlatim_tr",
                draft_key,
                Narration,
                lambda: narration(engine, episode, plan, "tr", unvalidated=True),
            )
            tr = text_step(
                "denetim",
                digest(draft_key, draft),
                Narration,
                lambda: revise_turkish(engine, episode, plan, draft),
            )
            en = text_step(
                "anlatim_en",
                _key(
                    workspace,
                    "anlatim_en",
                    text_key,
                    episode,
                    plan,
                    tr,
                    workspace.prompt("podcast_en"),
                ),
                Narration,
                lambda: narration(engine, episode, plan, "en", tr),
            )
        else:
            for name in ("anlatim_tr", "denetim", "anlatim_en"):
                state.skip(name, "Ses manzarası")
            tr = en = Narration(sections=[])
        metadata = text_step(
            "metadata",
            _key(workspace, "metadata", text_key, episode, plan),
            Metadata,
            lambda: publishing(engine, episode, plan),
        )
        media = media_stages(
            state, engine, workspace, episode, plan, tr, en, metadata, options.media, text_key
        )
        shots = (
            [item.model_dump(mode="json") for item in media.shots.shots] if media.shots else None
        )
        state.step(
            "paket",
            digest(3, episode, plan, tr, en, metadata, media.audio, media.music, shots, media.edit),
            Package,
            lambda: write_package(
                directory,
                episode,
                plan,
                tr,
                en,
                metadata,
                tr_starts=media.starts("tr"),
                en_starts=media.starts("en"),
                shots=shots,
                media=media.files,
            ),
            files=lambda item: item.files,
        )
        return media.selected_shots
