from __future__ import annotations

import json
import logging
import shlex
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

FPS = 24
WIDTH = 1920
HEIGHT = 1080


def _execute(command: list[str], logger: logging.Logger, *, cwd: Path | None = None) -> str:
    logger.info("Medya komutu: %s", shlex.join(command))
    try:
        result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=True)
    except FileNotFoundError as exc:
        raise RuntimeError(f"{command[0]} bulunamadı.") from exc
    except subprocess.CalledProcessError as exc:
        logger.error("%s yanıtı: %s", command[0], exc.stderr[-6000:])
        raise RuntimeError(
            f"{command[0]} video işlemini tamamlayamadı. Ayrıntılar çalışma günlüğünde."
        ) from exc
    return result.stdout


def _ffmpeg(arguments: list[str], logger: logging.Logger, *, cwd: Path | None = None) -> None:
    _execute(
        ["ffmpeg", "-nostdin", "-y", "-hide_banner", "-loglevel", "error", *arguments],
        logger,
        cwd=cwd,
    )


def _probe_video(path: Path, logger: logging.Logger) -> dict[str, Any]:
    data = json.loads(
        _execute(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=duration,width,height,nb_frames:format=duration",
                "-of",
                "json",
                str(path),
            ],
            logger,
        )
    )
    streams = data.get("streams", [])
    if not streams:
        raise ValueError(f"Video kanalı bulunamadı: {path}")
    stream = streams[0]
    duration = stream.get("duration") or data.get("format", {}).get("duration")
    try:
        return {**stream, "duration": float(duration)}
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Klip süresi ölçülemedi: {path}") from exc


def inspect_clip(path: Path, seconds: float, logger: logging.Logger) -> None:
    stream = _probe_video(path, logger)
    if stream["duration"] + 1 / FPS < seconds:
        raise ValueError(
            f"{path.name} çekim için kısa: {stream['duration']:.3f} sn, gereken {seconds:.3f} sn."
        )


def color_clip(path: Path, frames: int, color: str, logger: logging.Logger) -> None:
    _ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=640x360:r={FPS}",
            "-frames:v",
            str(frames),
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        logger,
    )


def _title_image(title: str, path: Path) -> None:
    font = ImageFont.load_default(size=54)
    for font_path in (
        Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ):
        if font_path.is_file():
            font = ImageFont.truetype(str(font_path), 54)
            break
    image = Image.new("RGBA", (WIDTH, HEIGHT))
    draw = ImageDraw.Draw(image)
    max_width = WIDTH - 310
    while draw.textlength(title, font=font) > max_width and font.size > 22:
        font = font.font_variant(size=font.size - 2)
    x, y = 115, 140
    left, top, right, bottom = draw.textbbox((0, 0), title, font=font)
    draw.rounded_rectangle(
        (x - 27, y - 20, x + right - left + 27, y + bottom - top + 20),
        radius=14,
        fill=(16, 34, 44, 190),
    )
    draw.text((x - left, y - top), title, font=font, fill=(248, 251, 250, 255))
    image.save(path)


def _normalize_clip(
    source: Path,
    target: Path,
    frames: int,
    logger: logging.Logger,
    *,
    title: Path | None = None,
) -> None:
    filters = (
        f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
        f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={FPS},"
        f"tpad=stop_mode=clone:stop_duration={2 / FPS}"
    )
    arguments = ["-i", str(source)]
    if title is None:
        arguments.extend(["-vf", filters, "-map", "0:v:0"])
    else:
        arguments.extend(
            [
                "-i",
                str(title),
                "-filter_complex",
                f"[0:v:0]{filters}[base];[base][1:v:0]overlay=enable='lt(t,4)'[out]",
                "-map",
                "[out]",
            ]
        )
    _ffmpeg(
        [
            *arguments,
            "-frames:v",
            str(frames),
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "19",
            "-pix_fmt",
            "yuv420p",
            "-video_track_timescale",
            str(FPS * 1024),
            str(target),
        ],
        logger,
    )
    stream = _probe_video(target, logger)
    if stream.get("nb_frames") != str(frames):
        raise ValueError(f"Klip istenen kare sayısına getirilemedi: {source.name}")


def render_master(
    sources: Sequence[tuple[Path, int]],
    audio: Path,
    subtitles: Sequence[tuple[str, Path]],
    title: str,
    seconds: float,
    work_dir: Path,
    logger: logging.Logger,
) -> Path:
    title_path = work_dir / "title.png"
    _title_image(title, title_path)
    names = []
    for index, (source, frames) in enumerate(sources):
        normalized = work_dir / f"{index:06d}.mp4"
        _normalize_clip(
            source, normalized, frames, logger, title=title_path if index == 0 else None
        )
        names.append(f"file {normalized.name}\nduration {frames / FPS:.6f}\n")
    concat_path = work_dir / "shots.txt"
    concat_path.write_text("".join(names), encoding="utf-8")

    arguments = ["-f", "concat", "-safe", "1", "-i", str(concat_path), "-i", str(audio)]
    for _, path in subtitles:
        arguments.extend(["-i", str(path)])
    arguments.extend(
        [
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "1",
            "-metadata:s:a:0",
            "language=tur" if subtitles else "language=und",
        ]
    )
    if subtitles:
        arguments.extend(["-c:s", "mov_text"])
    for index, (language, _) in enumerate(subtitles):
        arguments.extend(
            [
                "-map",
                f"{index + 2}:s:0",
                f"-metadata:s:s:{index}",
                f"language={language}",
                f"-disposition:s:{index}",
                "0",
            ]
        )
    result = work_dir / "kurgu.mp4"
    _ffmpeg([*arguments, "-t", f"{seconds:.6f}", "-movflags", "+faststart", str(result)], logger)
    inspect_clip(result, seconds, logger)
    return result
