"""Sample-accurate WAV handling and FFmpeg audio operations."""

import json
import logging
import math
import shutil
import subprocess
import wave
from pathlib import Path

SAMPLE_RATE = 48_000
TARGET_LUFS = -16
PEAK_LIMIT_DB = -1.5


def run_tool(logger: logging.Logger, *command: str) -> subprocess.CompletedProcess[str]:
    logger.info("Medya komutu", extra={"command": command})
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except FileNotFoundError as exc:
        raise ValueError(f"Sistemde {command[0]} bulunamadı.") from exc
    if result.returncode:
        logger.error("Medya komutu başarısız", extra={"stderr": result.stderr})
        raise ValueError(f"{command[0]} çalıştırılamadı: {result.stderr.strip()[-1000:]}")
    return result


def ffmpeg(
    logger: logging.Logger, *args: str, log_level: str = "error"
) -> subprocess.CompletedProcess[str]:
    return run_tool(
        logger, "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", log_level, "-y", *args
    )


def duration_frames(path: Path) -> int:
    with wave.open(str(path), "rb") as source:
        if (source.getframerate(), source.getnchannels(), source.getsampwidth()) != (
            SAMPLE_RATE,
            1,
            2,
        ):
            raise ValueError(f"Beklenen ses biçimi 48 kHz tek kanallı PCM: {path.name}")
        return source.getnframes()


def verify_audio(logger: logging.Logger, path: Path, frames: int) -> None:
    output = run_tool(
        logger,
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=sample_rate,channels,duration",
        "-of",
        "json",
        str(path),
    )
    streams = json.loads(output.stdout)["streams"]
    if len(streams) != 1 or int(streams[0]["sample_rate"]) != SAMPLE_RATE:
        raise ValueError(f"Ses dosyasında 48 kHz ses kanalı bulunamadı: {path.name}")
    if streams[0]["channels"] != 1:
        raise ValueError(f"Ses dosyası tek kanallı olmalı: {path.name}")
    if path.suffix.lower() == ".wav":
        if duration_frames(path) != frames:
            raise ValueError(f"Ses dosyası zaman çizelgesinden farklı: {path.name}")
    elif abs(float(streams[0]["duration"]) - frames / SAMPLE_RATE) > 0.1:
        raise ValueError(f"Ses dosyası zaman çizelgesinden farklı: {path.name}")


def save_pcm(logger: logging.Logger, output: Path, *args: str) -> None:
    ffmpeg(logger, *args, "-ar", str(SAMPLE_RATE), "-ac", "1", "-c:a", "pcm_s16le", str(output))


def write_silence(logger: logging.Logger, output: Path, frames: int) -> None:
    save_pcm(
        logger,
        output,
        "-f",
        "lavfi",
        "-i",
        f"anullsrc=channel_layout=mono:sample_rate={SAMPLE_RATE}",
        "-af",
        f"atrim=end_sample={frames}",
    )


def write_tone(logger: logging.Logger, output: Path, frames: int, frequency: int) -> None:
    fade_frames = min(SAMPLE_RATE // 50, frames // 2)
    filters = [f"atrim=end_sample={frames}"]
    if fade_frames:
        filters.extend(
            (
                f"afade=t=in:ns={fade_frames}",
                f"afade=t=out:ss={frames - fade_frames}:ns={fade_frames}",
            )
        )
    save_pcm(
        logger,
        output,
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency={frequency}:sample_rate={SAMPLE_RATE}",
        "-af",
        ",".join(filters),
    )


def enforce_frames(logger: logging.Logger, source: Path, output: Path, frames: int) -> None:
    existing = duration_frames(source)
    if existing == frames:
        shutil.copyfile(source, output)
        return
    if existing <= 0:
        raise ValueError("Seslendirme sağlayıcısı boş ses üretti.")
    ratio = existing / frames
    if not 0.25 <= ratio <= 4:
        raise ValueError("Nefes komutu planlanan aralığa sığmıyor. Anlatım komutunu kısaltın.")
    save_pcm(
        logger,
        output,
        "-i",
        str(source),
        "-af",
        f"atempo={math.sqrt(ratio):.8f},atempo={math.sqrt(ratio):.8f},"
        f"apad,atrim=end_sample={frames}",
    )


def concatenate(logger: logging.Logger, clips: list[Path], output: Path, list_file: Path) -> None:
    if not clips:
        raise ValueError("Birleştirilecek ses parçası bulunamadı.")
    paths = [str(clip.resolve()).replace("'", "'\\''") for clip in clips]
    if any("\n" in path or "\r" in path for path in paths):
        raise ValueError("Ses dosyası yolunda satır sonu bulunamaz.")
    list_file.write_text("\n".join(f"file '{path}'" for path in paths) + "\n", encoding="utf-8")
    ffmpeg(logger, "-f", "concat", "-safe", "0", "-i", str(list_file), "-c:a", "copy", str(output))


def normalize(logger: logging.Logger, source: Path, output: Path) -> None:
    analysis = ffmpeg(
        logger,
        "-i",
        str(source),
        "-af",
        f"loudnorm=I={TARGET_LUFS}:TP={PEAK_LIMIT_DB}:print_format=json",
        "-f",
        "null",
        "-",
        log_level="info",
    )
    report = json.loads(
        analysis.stderr[analysis.stderr.rindex("{") : analysis.stderr.rindex("}") + 1]
    )
    loudness = float(report["input_i"])
    peak = float(report["input_tp"])
    # A constant gain keeps the sample count and the inserted silence intact.
    if math.isfinite(loudness) and math.isfinite(peak):
        gain = min(TARGET_LUFS - loudness, PEAK_LIMIT_DB - peak)
        save_pcm(logger, output, "-i", str(source), "-af", f"volume={gain:.3f}dB")
        return
    shutil.copyfile(source, output)


def encode_mp3(logger: logging.Logger, source: Path, output: Path) -> None:
    ffmpeg(logger, "-i", str(source), "-c:a", "libmp3lame", "-b:a", "128k", str(output))


def crossfade_wrap(logger: logging.Logger, source: Path, output: Path, overlap: int) -> None:
    end = duration_frames(source)
    save_pcm(
        logger,
        output,
        "-i",
        str(source),
        "-filter_complex",
        f"[0:a]asplit=3[body][tail][head];"
        f"[body]atrim=start_sample={overlap}:end_sample={end - overlap},asetpts=PTS-STARTPTS[main];"
        f"[tail]atrim=start_sample={end - overlap},asetpts=PTS-STARTPTS[ending];"
        f"[head]atrim=end_sample={overlap},asetpts=PTS-STARTPTS[opening];"
        f"[ending][opening]acrossfade=ns={overlap}[blend];[main][blend]concat=n=2:v=0:a=1",
    )


def prepare_music(logger: logging.Logger, source: Path, work: Path) -> Path:
    pcm = work / "muzik-kaynak.wav"
    save_pcm(logger, pcm, "-i", str(source))
    overlap = min(3 * SAMPLE_RATE, duration_frames(pcm) // 4)
    if overlap < SAMPLE_RATE // 10:
        raise ValueError("Müzik kaynağı kesintisiz döngü için çok kısa.")
    loop = work / "muzik-dongu.wav"
    crossfade_wrap(logger, pcm, loop, overlap)
    normalized = work / "muzik-normal.wav"
    normalize(logger, loop, normalized)
    return normalized


def repeat_music(logger: logging.Logger, source: Path, output: Path, frames: int) -> None:
    save_pcm(
        logger,
        output,
        "-stream_loop",
        "-1",
        "-i",
        str(source),
        "-af",
        f"atrim=end_sample={frames}",
    )


def mix_music(
    logger: logging.Logger,
    voice: Path,
    bed: Path,
    output: Path,
    frames: int,
    tail_frames: int,
    gain_db: float,
) -> None:
    fade_in = min(3 * SAMPLE_RATE, frames // 3)
    fade_out = min(max(5 * SAMPLE_RATE, tail_frames), frames // 2)
    save_pcm(
        logger,
        output,
        "-i",
        str(voice),
        "-stream_loop",
        "-1",
        "-i",
        str(bed),
        "-filter_complex",
        "[0:a]apad[speech];"
        f"[1:a]atrim=end_sample={frames},volume={gain_db:.3f}dB,"
        f"afade=t=in:ns={fade_in},afade=t=out:ss={frames - fade_out}:ns={fade_out}[music];"
        "[speech][music]amix=inputs=2:duration=shortest:normalize=0",
    )
