from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path
from typing import Any

from .errors import ConfigurationError, ValidationError
from .inventory import require_tool


def measure_presentation(path: Path, sample_rate_hz: int, channels: int, start_sample: int = 0, end_sample: int | None = None) -> dict[str, float | int | None]:
    require_tool("ffmpeg")
    trim = f"atrim=start_sample={start_sample}"
    if end_sample is not None:
        trim += f":end_sample={end_sample}"
    layout = "mono" if channels == 1 else "stereo"
    filters = f"{trim},asetpts=PTS-STARTPTS,aresample={sample_rate_hz},aformat=channel_layouts={layout},ebur128=peak=true"
    result = subprocess.run(["ffmpeg","-nostdin","-hide_banner","-v","info","-i",str(path),"-map","0:a:0","-af",filters,"-f","null","-"],check=True,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    summary = result.stderr.split("Summary:")[-1]
    loudness = re.search(r"I:\s*(-?[0-9.]+) LUFS", summary)
    peak = re.search(r"Peak:\s*(-?[0-9.]+) dBFS", summary)
    if not loudness or not peak:
        raise ConfigurationError(f"Could not measure presentation loudness/true peak: {path}")
    return {"integrated_lufs":float(loudness.group(1)),"true_peak_dbtp":float(peak.group(1)),"sample_rate_hz":sample_rate_hz,"channels":channels}


def plan_true_peak(measured_dbtp: float, ceiling_dbtp: float, max_reduction_db: float, limiter_mode: str = "fallback") -> dict[str, Any]:
    required = max(0.0, measured_dbtp - ceiling_dbtp)
    if required > max_reduction_db + 1e-9:
        raise ValidationError(f"Required static reduction {required:.3f} dB exceeds authorized maximum {max_reduction_db:.3f} dB")
    gain = -required
    limiter = limiter_mode == "always"
    if limiter_mode not in {"disabled","fallback","always"}:
        raise ConfigurationError(f"Unsupported limiter mode: {limiter_mode}")
    return {"input_true_peak_dbtp":measured_dbtp,"ceiling_dbtp":ceiling_dbtp,"static_gain_db":gain,"limiter_executed":limiter,"automatic_makeup_gain":False}


def mastering_filter(plan: dict[str, Any]) -> str:
    filters = [f"volume={plan['static_gain_db']:.6f}dB"]
    if plan["limiter_executed"]:
        linear = 10 ** (float(plan["ceiling_dbtp"]) / 20.0)
        filters.append(f"alimiter=limit={linear:.9f}:level=false")
    return ",".join(filters)


def solve_transition(narration: dict[str,float], music: dict[str,float], config: dict[str,Any]) -> dict[str,Any]:
    n_plan=plan_true_peak(narration["true_peak_dbtp"],float(config["narration_true_peak_ceiling_dbtp"]),float(config["max_static_reduction_db"]),config.get("limiter_mode","fallback"))
    m_plan=plan_true_peak(music["true_peak_dbtp"],float(config["music_true_peak_ceiling_dbtp"]),float(config["max_static_reduction_db"]),config.get("limiter_mode","fallback"))
    low=float(config["music_loudness_above_narration_lu_min"]); high=float(config["music_loudness_above_narration_lu_max"]); target=(low+high)/2
    n_gain=float(n_plan["static_gain_db"]); m_gain=float(m_plan["static_gain_db"])
    delta=(music["integrated_lufs"]+m_gain)-(narration["integrated_lufs"]+n_gain)
    if delta>high: m_gain-=delta-target
    elif delta<low: n_gain-=target-delta
    maximum=float(config["max_static_reduction_db"])
    if -n_gain>maximum+1e-9 or -m_gain>maximum+1e-9:
        raise ValidationError("Loudness relationship and true-peak ceilings conflict within authorized gain limits")
    final_delta=(music["integrated_lufs"]+m_gain)-(narration["integrated_lufs"]+n_gain)
    if not low-1e-9<=final_delta<=high+1e-9:
        raise ValidationError("Transition loudness relationship cannot be satisfied")
    n_plan["static_gain_db"]=n_gain; m_plan["static_gain_db"]=m_gain
    return {"narration":n_plan,"music":m_plan,"predicted_music_above_narration_lu":final_delta,"target_range_lu":[low,high]}
