from __future__ import annotations

import json
import statistics
import subprocess
from pathlib import Path
from typing import Any

from .inventory import audio_stream, measure_audio, probe_media, require_tool
from .profiles import Profile
from .metadata import validate_metadata_roundtrip


def inspect_encoder_timing(path: Path) -> dict[str, Any]:
    require_tool("ffprobe")
    result = subprocess.run(["ffprobe","-v","error","-select_streams","a:0","-show_entries","stream=start_time,duration,initial_padding:packet=pts_time,duration_time,side_data_list","-of","json",str(path)],check=True,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    value=json.loads(result.stdout); stream=(value.get("streams") or [{}])[0]; packets=value.get("packets",[])
    return {"stream_start_time":float(stream.get("start_time") or 0),"decoded_duration_seconds":float(stream.get("duration") or 0),"initial_padding_samples":int(stream.get("initial_padding") or 0),"first_packet_side_data":packets[0].get("side_data_list",[]) if packets else [],"last_packet_side_data":packets[-1].get("side_data_list",[]) if packets else []}


def verify_mp3_cbr(path: Path, expected_bitrate: int) -> dict[str, Any]:
    require_tool("ffprobe")
    result = subprocess.run([
        "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
        "packet=duration_time,size", "-of", "json", str(path)
    ], check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    packets = json.loads(result.stdout).get("packets", [])
    rates = []
    durations = []
    sizes = []
    for packet in packets:
        try:
            duration = float(packet["duration_time"])
            size = int(packet["size"])
        except (KeyError, TypeError, ValueError):
            continue
        if duration > 0:
            rates.append(size * 8 / duration)
            durations.append(duration)
            sizes.append(size)
    median_rate = statistics.median(rates) if rates else 0.0
    deviation = abs(median_rate - expected_bitrate) / expected_bitrate if expected_bitrate else 1.0
    duration_spread = max(durations) - min(durations) if durations else float("inf")
    return {
        "packet_count": len(rates),
        "packet_sizes": sorted(set(sizes)),
        "packet_duration_values": sorted(set(round(value, 6) for value in durations)),
        "median_packet_bitrate_bps": median_rate,
        "expected_bitrate_bps": expected_bitrate,
        "relative_deviation": deviation,
        "constant_frame_duration": duration_spread < 1e-5,
        "cbr_verified": bool(rates) and deviation <= 0.01 and duration_spread < 1e-5,
    }


def validate_output(
    path: Path,
    profile: Profile,
    expected_channels: int | None = None,
    expected_metadata: dict[str, Any] | None = None,
    expected_chapters: list[dict[str, Any]] | None = None,
    authorized_timeline_ns: int | None = None,
    metadata_sidecar: Path | None = None,
) -> dict[str, Any]:
    path = path.resolve(strict=True)
    probe = probe_media(path)
    stream = audio_stream(probe)
    measured = measure_audio(path)
    config = profile.config
    checks: dict[str, bool] = {}

    output_format = next(iter(profile.output_formats))
    checks["output_extension"] = path.suffix.lower().lstrip(".") == output_format
    expected_rate = config.get("sample_rate_hz")
    if expected_rate != "source":
        checks["sample_rate"] = int(stream.get("sample_rate", 0)) == int(expected_rate)
    profile_channels = config.get("channels")
    if profile_channels == "project":
        checks["channels"] = expected_channels is not None and int(stream.get("channels", 0)) == expected_channels
    elif profile_channels is not None:
        checks["channels"] = int(stream.get("channels", 0)) == int(profile_channels)

    if output_format == "mp3":
        checks["codec"] = stream.get("codec_name") == "mp3"
    elif output_format == "wav":
        checks["codec"] = stream.get("codec_name") == config.get("codec")
    elif output_format == "m4b":
        checks["codec"] = stream.get("codec_name") == "aac"

    if config.get("bit_rate_bps"):
        observed_bitrate = int(stream.get("bit_rate") or probe.get("format", {}).get("bit_rate") or 0)
        target_bitrate = int(config["bit_rate_bps"])
        checks["bit_rate"] = observed_bitrate >= target_bitrate * 0.99 if config.get("cbr") else target_bitrate * 0.25 <= observed_bitrate <= target_bitrate * 1.25
    cbr = None
    if config.get("cbr"):
        cbr = verify_mp3_cbr(path, int(config["bit_rate_bps"]))
        checks["cbr_independent_packet_check"] = cbr["cbr_verified"]

    if config.get("rms_min_dbfs") is not None:
        checks["rms_min"] = measured["average_rms_dbfs"] >= float(config["rms_min_dbfs"])
    if config.get("rms_max_dbfs") is not None:
        checks["rms_max"] = measured["average_rms_dbfs"] <= float(config["rms_max_dbfs"])
    if config.get("true_peak_ceiling_dbtp") is not None:
        checks["true_peak_ceiling"] = measured["true_peak_dbfs"] <= float(config["true_peak_ceiling_dbtp"])
    if config.get("noise_floor_max_dbfs") is not None:
        floor = measured["estimated_noise_floor_dbfs"]
        checks["noise_floor"] = floor is not None and floor <= float(config["noise_floor_max_dbfs"])
    if config.get("head_min_seconds") is not None:
        checks["head_min"] = measured["leading_silence_seconds"] >= float(config["head_min_seconds"])
    if config.get("head_max_seconds") is not None:
        checks["head_max"] = measured["leading_silence_seconds"] <= float(config["head_max_seconds"])
    if config.get("tail_min_seconds") is not None:
        checks["tail_min"] = measured["trailing_silence_seconds"] >= float(config["tail_min_seconds"])
    if config.get("tail_max_seconds") is not None:
        checks["tail_max"] = measured["trailing_silence_seconds"] <= float(config["tail_max_seconds"])
    if config.get("max_duration_seconds") is not None:
        checks["duration"] = measured["duration_seconds"] <= float(config["max_duration_seconds"])
    if config.get("max_file_bytes") is not None:
        checks["file_size"] = path.stat().st_size <= int(config["max_file_bytes"])
    if authorized_timeline_ns is not None:
        authorized_seconds=authorized_timeline_ns/1_000_000_000
        padding=float(config.get("processing",{}).get("encoder_padding_max_seconds",0.0))
        checks["decoded_duration_with_encoder_padding"] = measured["duration_seconds"] <= authorized_seconds + padding + 1e-6

    observed_metadata = probe.get("format", {}).get("tags", {})
    metadata_validation=None
    if expected_metadata:
        required=config.get("metadata_policy",{}).get("required_fields",[])
        metadata_validation=validate_metadata_roundtrip(observed_metadata,expected_metadata,output_format,required,metadata_sidecar)
        checks["metadata_canonical"]=metadata_validation["pass"]
    if config.get("require_ai_disclosure"):
        comment = str(observed_metadata.get("comment", "")).lower()
        checks["ai_disclosure"] = "ai" in comment or "synth" in comment or "digital voice" in comment
    if config.get("attach_artwork"):
        artwork_count = sum(
            1 for item in probe.get("streams", [])
            if item.get("codec_type") == "video" and item.get("disposition", {}).get("attached_pic") == 1
        )
        checks["attached_artwork"] = artwork_count >= 1

    chapters = probe.get("chapters", [])
    if expected_chapters is not None:
        checks["chapter_count"] = len(chapters) == len(expected_chapters)
        if len(chapters) == len(expected_chapters):
            checks["chapter_titles"] = all(
                observed.get("tags", {}).get("title") == expected.get("title")
                for observed, expected in zip(chapters, expected_chapters)
            )
            checks["chapter_timing"] = all(
                abs(float(observed["start_time"]) - float(expected["start_seconds"])) <= 0.02
                and abs(float(observed["end_time"]) - float(expected["end_seconds"])) <= 0.02
                for observed, expected in zip(chapters, expected_chapters)
            )

    return {
        "file": str(path),
        "profile": {"id": profile.id, "version": profile.version},
        "measurement": measured,
        "cbr_evidence": cbr,
        "metadata": metadata_validation,
        "chapters": chapters,
        "checks": checks,
        "technical_pass": all(checks.values()),
        "commercial_clearance": False,
        "commercial_clearance_note": "Technical validation never represents rights or distribution clearance.",
    }
