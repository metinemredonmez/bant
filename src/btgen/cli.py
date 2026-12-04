from collections.abc import Callable
from functools import wraps
from pathlib import Path
from secrets import randbelow
from typing import Annotated
from uuid import uuid4

import typer
import yaml
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table

from btgen.config import BTError, Workspace, slug
from btgen.lint import lint_audio_duration, lint_metadata, lint_plan, lint_shots, lint_sleep
from btgen.models import Episode, Metadata, Narration, Plan
from btgen.pipeline import STAGES, RunOptions, run
from btgen.providers.remote_text import text_selector
from btgen.render.package import timestamp
from btgen.stages.audio import AudioTiming, MusicResult
from btgen.stages.media import audio_issues
from btgen.stages.text import _section_issues
from btgen.stages.video import ReviewChoice, ShotPlan, review_rows, set_review
from btgen.state import read_json, run_lock, run_logger, write_text
from btgen.worker import serve

console = Console()
errors = Console(stderr=True)
app = typer.Typer(no_args_is_help=True, help="Blue Therapy içerik üreticisi.")
coach_app = typer.Typer(no_args_is_help=True, help="Koç listesi.")
app.add_typer(coach_app, name="koc")


def cli_errors[**P](action: Callable[P, None]) -> Callable[P, None]:
    @wraps(action)
    def wrapped(*args: P.args, **kwargs: P.kwargs) -> None:
        try:
            action(*args, **kwargs)
        except (OSError, ValueError, ValidationError, yaml.YAMLError, RuntimeError) as exc:
            errors.print(f"Hata — {exc}", markup=False)
            raise typer.Exit(1) from exc

    return wrapped


def report(message: str) -> None:
    console.print(message, markup=False)


@app.command("run", help="Girdiden bölüm veya seri paketi üret.")
@cli_errors
def run_command(
    input_path: Annotated[
        Path, typer.Argument(exists=True, dir_okay=False, help="Bölüm YAML dosyası.")
    ],
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Ağ ve servis anahtarları kullanmadan çalıştır.")
    ] = False,
    real: Annotated[
        bool, typer.Option("--real", help="Ücret oluşturabilen gerçek servisleri kullan.")
    ] = False,
    text_only: Annotated[
        bool, typer.Option("--text-only", help="Sadece metin ve yayın paketini üret.")
    ] = False,
    video: Annotated[
        bool, typer.Option("--video", help="Çekim üretimini ve onaylı kurguyu aç.")
    ] = False,
    start: Annotated[
        str | None, typer.Option("--from", help="Bu adımdan itibaren çıktıları yenile.")
    ] = None,
    force: Annotated[
        bool, typer.Option("--force", help="Bütün adımları yeniden çalıştır.")
    ] = False,
    max_shots: Annotated[
        int | None, typer.Option("--max-cekim", min=1, help="Bu çalıştırmadaki yeni çekim sınırı.")
    ] = None,
) -> None:
    if dry_run and real:
        raise BTError("--dry-run ve --real birlikte kullanılamaz.")
    if force and start:
        raise BTError("--force ve --from seçeneklerinden birini kullan.")
    workspace = Workspace.find(input_path)
    report("Gerçek servisler açık" if real else "Yerel deneme · ağ çağrısı yok")
    options = RunOptions(
        force=force, start=start, text_only=text_only, real=real, video=video, max_shots=max_shots
    )
    for target in run(input_path, workspace, options, report):
        report(f"Paket hazır · {target / 'paket.md'}")


@app.command("compare", help="Metin paketlerini sağlayıcı isimlerini göstermeden karşılaştır.")
@cli_errors
def compare(
    input_path: Annotated[
        Path, typer.Argument(exists=True, dir_okay=False, help="Bölüm YAML dosyası.")
    ],
    a: Annotated[str, typer.Option("--a", help="İlk metin sağlayıcısı.")] = "gemini",
    b: Annotated[str, typer.Option("--b", help="İkinci metin sağlayıcısı.")] = "kaptan",
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="İki tarafta da yerel örnekleri kullan.")
    ] = False,
    real: Annotated[
        bool, typer.Option("--real", help="Belirtilen gerçek sağlayıcıları kullan.")
    ] = False,
) -> None:
    if dry_run and real:
        raise BTError("--dry-run ve --real birlikte kullanılamaz.")
    if a == b or {a, b} - {"gemini", "kaptan"}:
        raise BTError("--a ve --b için gemini ve kaptan sağlayıcılarını seç.")
    workspace = Workspace.find(input_path)
    directory = (
        workspace.root
        / "runs"
        / f"{slug(input_path.stem) or 'bolum'}-karsilastirma-{uuid4().hex[:8]}"
    )
    providers = (a, b) if randbelow(2) else (b, a)
    selectors = [text_selector(workspace, real=real, override=provider) for provider in providers]
    for select in selectors:
        select("plan")
    results = []
    for label, select in zip(("A", "B"), selectors, strict=True):
        report(f"Paket {label} hazırlanıyor.")
        results.append(
            run(
                input_path,
                workspace,
                RunOptions(text_only=True, real=real),
                report,
                select=select,
                destination=directory / label,
                text_key=f"karsilastirma-{label}",
            )
        )
    rows = ["# Yayın paketi karşılaştırması", "", "| Paket A | Paket B |", "| --- | --- |"]
    if not real:
        rows[1] = "\nYerel deneme · iki sütunda aynı sahte sağlayıcı kullanıldı.\n"
    for left, right in zip(*results, strict=True):
        links = []
        for package in (left, right):
            metadata = Metadata.model_validate_json((package / "metadata.json").read_bytes())
            title = metadata.title_tr.replace("|", "｜").replace("]", "］").replace("\n", " ")
            links.append(f"[{title}]({(package / 'paket.md').relative_to(directory).as_posix()})")
        rows.append(f"| {links[0]} | {links[1]} |")
    output = directory / "karsilastirma.md"
    write_text(output, "\n".join(rows) + "\n")
    report(f"Karşılaştırma hazır · {output}")


@app.command("review", help="Çekimleri sırayla incele ve karar kaydet.")
@cli_errors
def review(
    directory: Annotated[Path, typer.Argument(exists=True, file_okay=False, help="Bölüm klasörü.")],
    shot: Annotated[
        int | None, typer.Option("--cekim", min=1, help="Karar verilecek çekim numarası.")
    ] = None,
    decision: Annotated[ReviewChoice | None, typer.Option("--karar", help="Çekim kararı.")] = None,
    replacement: Annotated[
        Path | None,
        typer.Option("--b-roll", exists=True, dir_okay=False, help="Yerine kullanılacak video."),
    ] = None,
) -> None:
    if (shot is None) != (decision is None) or (replacement is not None and decision != "b-roll"):
        raise BTError(
            "--cekim ile --karar birlikte kullanılır. --b-roll dosyası yalnız b-roll kararına eklenir."
        )
    with run_lock(directory):
        shot_plan = ShotPlan.model_validate_json((directory / "cekimler.json").read_bytes())
        if shot is not None and decision is not None:
            with run_logger(directory) as logger:
                set_review(directory, shot_plan, shot, decision, replacement, logger=logger)
            report(f"{shot:02} numaralı çekim · {decision} kaydedildi.")
        if shot is None:
            table = Table("Çekim", "Zaman", "Durum", "Dosya", "İnceleme")
            for row in review_rows(directory, shot_plan):
                table.add_row(
                    f"{row.shot.number:02}",
                    f"{timestamp(row.shot.start)}–{timestamp(row.shot.end)}",
                    row.status,
                    row.clip or "—",
                    row.shot.manual_review or "—",
                )
            console.print(table, markup=False)


@app.command("status", help="Her adımın durumunu, süresini ve maliyetini göster.")
@cli_errors
def status(
    directory: Annotated[Path, typer.Argument(exists=True, file_okay=False, help="Bölüm klasörü.")],
) -> None:
    records = read_json(directory / "durum.json")
    table = Table("Adım", "Durum", "Süre", "Tahmini maliyet", "Not")
    for name in dict.fromkeys((*STAGES, *records)):
        info = records.get(name, {})
        duration = f"{info['sure']:.2f} sn" if "sure" in info else "—"
        cost = info.get("maliyet")
        table.add_row(
            name,
            info.get("durum", "bekliyor"),
            duration,
            f"${cost:.4f}" if cost is not None else "—",
            info.get("notlar", ""),
        )
    console.print(table, markup=False)


@app.command("lint", help="Önceden üretilen bölümün içerik kurallarını denetle.")
@cli_errors
def lint(
    directory: Annotated[Path, typer.Argument(exists=True, file_okay=False, help="Bölüm klasörü.")],
) -> None:
    episode = Episode.model_validate(read_json(directory / "girdi.json"))
    plan = Plan.model_validate(read_json(directory / "plan.json"))
    metadata = Metadata.model_validate(read_json(directory / "metadata.json"))
    violations = [*lint_plan(episode, plan), *lint_metadata(metadata, episode=episode)]
    if episode.has_narration:
        tr = Narration.model_validate(read_json(directory / "denetim.json"))
        en = Narration.model_validate(read_json(directory / "anlatim_en.json"))
        for pod, tr_sections, en_sections in (
            (False, tr.sections, en.sections),
            (True, tr.podcast_sections, en.podcast_sections),
        ):
            if not pod or episode.has_podcast:
                if len(tr_sections) != len(plan.sections) or len(en_sections) != len(plan.sections):
                    raise BTError("Anlatım bölümleri planla eşleşmiyor.")
                for index, (tr_section, en_section) in enumerate(
                    zip(tr_sections, en_sections, strict=True)
                ):
                    violations.extend(
                        _section_issues(episode, plan, index, tr_section, "tr", None, pod)
                    )
                    violations.extend(
                        _section_issues(
                            episode, plan, index, en_section, "en", tr_section.text, pod
                        )
                    )
                if episode.category == "Uyku hikâyesi":
                    violations.extend(lint_sleep(plan, tr_sections, "tr"))
                    violations.extend(lint_sleep(plan, en_sections, "en"))
    records = read_json(directory / "durum.json")
    if records.get("ses", {}).get("durum") == "tamam":
        timing = AudioTiming.model_validate_json((directory / "zamanlar.json").read_bytes())
        if not {"tr", "en"}.issubset(timing.languages):
            raise BTError("Ses zaman dosyasında Türkçe veya İngilizce zaman çizelgesi eksik.")
        violations.extend(audio_issues(episode, timing))
    if not episode.has_narration and records.get("muzik", {}).get("durum") == "tamam":
        music = MusicResult.model_validate_json((directory / "muzik.json").read_bytes())
        violations.extend(lint_audio_duration(episode, music.languages["ambient"].seconds, "tr"))
    if records.get("cekimler", {}).get("durum") == "tamam":
        shots = ShotPlan.model_validate_json((directory / "cekimler.json").read_bytes())
        violations.extend(lint_shots(shots.shots, episode.coach.character_description))
    if violations:
        for violation in violations:
            report(
                violation.model_dump_json()
                if hasattr(violation, "model_dump_json")
                else str(violation)
            )
        raise typer.Exit(1)
    report("Kural denetimi geçti.")


@app.command("worker", help="Backend'den iş al, üret ve sonucu yükle.")
@cli_errors
def worker_command(
    real: Annotated[
        bool, typer.Option("--real", help="Ücret oluşturabilen gerçek servisleri kullan.")
    ] = False,
    once: Annotated[bool, typer.Option("--once", help="Tek iş dene ve çık.")] = False,
) -> None:
    workspace = Workspace.find(Path.cwd() / "config.yaml")
    try:
        serve(workspace, report, real=real, once=once)
    except KeyboardInterrupt:
        report("İşçi durduruldu.")


@coach_app.command("list", help="Kayıtlı koçları listele.")
@cli_errors
def list_coaches() -> None:
    for coach in Workspace.find(Path.cwd() / "config.yaml").coaches:
        label = " · yer tutucu" if coach.placeholder else ""
        report(f"{coach.name} · {coach.personality} · {coach.focus}{label}")
