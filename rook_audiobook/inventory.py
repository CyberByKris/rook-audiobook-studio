from __future__ import annotations

import json
import re
import shutil
import statistics
import subprocess
from pathlib import Path
from typing import Any

from .errors import ConfigurationError
from .util import sha256_file


def require_tool(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise ConfigurationError(f"Required installed dependency is unavailable: {name}")
    return path


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def probe_media(path: Path) -> dict[str, Any]:
    require_tool("ffprobe")
    result = run([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-show_chapters", "-of", "json", str(path)
    ])
    return json.loads(result.stdout)


def audio_stream(probe: dict[str, Any]) -> dict[str, Any]:
    try:
        return next(stream for stream in probe["streams"] if stream.get("codec_type") == "audio")
    except (KeyError, StopIteration) as error:
        raise ConfigurationError("No audio stream found") from error


def inventory_asset(path: Path) -> dict[str, Any]:
    resolved = path.resolve(strict=True)
    probe = probe_media(resolved)
    stream = audio_stream(probe)
    file_format = probe.get("format", {})
    return {
        "path": str(resolved),
        "sha256": sha256_file(resolved),
        "size_bytes": resolved.stat().st_size,
        "duration_seconds": float(file_format.get("duration", stream.get("duration", 0.0))),
        "codec": stream.get("codec_name"),
        "sample_rate_hz": int(stream.get("sample_rate", 0)),
        "channels": int(stream.get("channels", 0)),
        "channel_layout": stream.get("channel_layout", "unspecified"),
        "bit_rate_bps": int(stream.get("bit_rate") or file_format.get("bit_rate") or 0),
        "tags": file_format.get("tags", {}),
        "chapter_count": len(probe.get("chapters", [])),
        "attached_artwork_count": sum(
            1 for item in probe.get("streams", [])
            if item.get("codec_type") == "video" and item.get("disposition", {}).get("attached_pic") == 1
        ),
    }


def volume_metrics(path: Path) -> dict[str, float]:
    require_tool("ffmpeg")
    result = run([
        "ffmpeg", "-nostdin", "-hide_banner", "-v", "info", "-i", str(path),
        "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-"
    ])
    mean = re.findall(r"mean_volume:\s*(-?[0-9.]+) dB", result.stderr)
    peak = re.findall(r"max_volume:\s*(-?[0-9.]+) dB", result.stderr)
    if not mean or not peak:
        raise ConfigurationError(f"Could not measure volume: {path}")
    return {"average_rms_dbfs": float(mean[-1]), "sample_peak_dbfs": float(peak[-1])}


def ebur128_metrics(path: Path) -> dict[str, float | None]:
    result = run([
        "ffmpeg", "-nostdin", "-hide_banner", "-v", "info", "-i", str(path),
        "-map", "0:a:0", "-af", "ebur128=peak=true", "-f", "null", "-"
    ])
    summary = result.stderr.split("Summary:")[-1]
    loudness = re.search(r"I:\s*(-?[0-9.]+) LUFS", summary)
    audio_range = re.search(r"LRA:\s*([0-9.]+) LU", summary)
    peak = re.search(r"Peak:\s*(-?[0-9.]+) dBFS", summary)
    return {
        "integrated_lufs": float(loudness.group(1)) if loudness else None,
        "loudness_range_lu": float(audio_range.group(1)) if audio_range else None,
        "true_peak_dbfs": float(peak.group(1)) if peak else None,
    }


def noise_window_samples(sample_rate_hz: int, window_seconds: float = 0.1) -> int:
    if sample_rate_hz <= 0:
        raise ConfigurationError("Sample rate must be positive")
    return max(1, round(sample_rate_hz * window_seconds))


def estimated_noise_floor(path: Path) -> dict[str, Any]:
    probe = probe_media(path)
    sample_rate = int(audio_stream(probe).get("sample_rate", 0))
    window = noise_window_samples(sample_rate)
    result = run([
        "ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-i", str(path),
        "-map", "0:a:0",
        "-af", (
            f"asetnsamples=n={window}:p=1,astats=metadata=1:reset=1,"
            "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-"
        ),
        "-f", "null", "-"
    ])
    values: list[float] = []
    for raw in re.findall(r"lavfi\.astats\.Overall\.RMS_level=(-?(?:[0-9.]+|inf))", result.stdout):
        if raw == "-inf":
            continue
        value = float(raw)
        if -100 < value < -35:
            values.append(value)
    return {
        "estimated_noise_floor_dbfs": statistics.median(values) if values else None,
        "sample_rate_hz": sample_rate,
        "window_samples": window,
        "window_seconds": 0.1,
        "qualifying_windows": len(values),
        "limitation": "Analytical estimate; natural room tone and audible defects require listening."
    }


def silence_metrics(path: Path, threshold_dbfs: float = -50.0) -> dict[str, Any]:
    probe = probe_media(path)
    duration = float(probe["format"]["duration"])
    result = run([
        "ffmpeg", "-nostdin", "-hide_banner", "-v", "info", "-i", str(path),
        "-map", "0:a:0", "-af", f"silencedetect=noise={threshold_dbfs}dB:d=0.1", "-f", "null", "-"
    ])
    starts = [float(value) for value in re.findall(r"silence_start:\s*([0-9.]+)", result.stderr)]
    ends = [(float(end), float(length)) for end, length in re.findall(
        r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)", result.stderr
    )]
    leading = ends[0][0] if starts and ends and abs(starts[0]) < 0.001 else 0.0
    trailing = ends[-1][1] if ends and abs(ends[-1][0] - duration) < 0.05 else 0.0
    return {
        "threshold_dbfs": threshold_dbfs,
        "leading_silence_seconds": leading,
        "trailing_silence_seconds": trailing,
        "event_count": len(ends),
        "maximum_silence_seconds": max((item[1] for item in ends), default=0.0),
    }


def measure_audio(path: Path) -> dict[str, Any]:
    return {
        **inventory_asset(path),
        **volume_metrics(path),
        **ebur128_metrics(path),
        **silence_metrics(path),
        **estimated_noise_floor(path),
    }
