from __future__ import annotations

import json
import math
import wave
from array import array
from datetime import datetime, timedelta, timezone
from pathlib import Path

from rook_audiobook import ENGINE_ID, __version__
from rook_audiobook.profiles import load_profile
from rook_audiobook.metadata import POLICY_VERSION, canonical_from_project
from rook_audiobook.util import sha256_file


def make_wav(path: Path, duration: float = 2.0, rate: int = 24000, channels: int = 1, amplitude: int = 3000, frequency: float = 440.0, phase: float = 0.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels); handle.setsampwidth(2); handle.setframerate(rate)
        samples=array("h")
        for index in range(int(duration * rate)):
            sample = int(amplitude * math.sin(2 * math.pi * frequency * index / rate + phase))
            samples.extend([sample] * channels)
        handle.writeframes(samples.tobytes())


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def fixture(root: Path, configured_duration: float = 2.0) -> tuple[Path, Path]:
    source = root / "source" / "section.wav"; make_wav(source)
    project_path = root / "project" / "project.json"
    write_json(project_path, {"project_id":"TEST","title":"Synthetic","source_roots":[str(source.parent)],"output_root":"outputs","metadata":{"title":"Synthetic Title","author":"Synthetic Author","artist":"Synthetic Artist","narrator":"Synthetic Narrator","album":"Synthetic Album","copyright":"Copyright Synthetic","ai_disclosure":"AI-narrated synthetic fixture"},"sections":[{"id":"section","title":"Synthetic section","path":str(source),"sha256":sha256_file(source),"duration_seconds":configured_duration,"gap_after_seconds":0}],"rights":{}})
    return project_path, source


def authorization(root: Path, project_path: Path, source: Path, *, end: float = 1.0, maximum: float = 1.0, auth_id: str = "auth-1", profile_id: str = "mono_narration", expires_delta: int = 60) -> tuple[Path, str]:
    profile = load_profile(profile_id); now = datetime.now(timezone.utc)
    extension=next(iter(profile.output_formats))
    rate=24000; end_sample=round(end*rate); max_samples=round(maximum*rate)
    project=json.loads(project_path.read_text()); section=project["sections"][0]; gap_ns=round(float(section.get("gap_after_seconds",0))*1_000_000_000) if profile.kind=="m4b" else 0
    duration_ns=end_sample*1_000_000_000//rate; total_ns=duration_ns+gap_ns
    value = {"authorization_id":auth_id,"project_id":"TEST","engine_id":ENGINE_ID,"engine_version":__version__,"profile_id":profile.id,"profile_version":profile.version,"issued_at":(now-timedelta(minutes=1)).isoformat(),"expires_at":(now+timedelta(minutes=expires_delta)).isoformat(),"approved_by":"Synthetic Test Owner","approval_scope":"Synthetic fixture only","authorized_destination":str(project_path.parent/"outputs"/f"{auth_id}.{extension}"),"permitted_operations":sorted(profile.operations),"permitted_output_formats":sorted(profile.output_formats),"processing_parameters":profile.config.get("processing",{}),"metadata_policy_version":POLICY_VERSION,"canonical_metadata":canonical_from_project(project),"max_total_duration_ns":total_ns,"expected_output_duration_ns":total_ns,"sections":[{"id":"section","path":str(source),"sha256":sha256_file(source),"sample_rate_hz":rate,"start_sample":0,"end_sample":end_sample,"max_samples":max_samples}]}
    path = root / f"{auth_id}.json"; write_json(path, value)
    return path, sha256_file(path)
