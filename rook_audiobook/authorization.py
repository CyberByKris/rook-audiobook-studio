from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import ENGINE_ID, __version__
from .capabilities import require_capabilities
from .metadata import POLICY_VERSION, canonical_from_project, validate_preflight_metadata
from .errors import AuthorizationError, ConfigurationError, IntegrityError
from .profiles import Profile
from .util import (
    ensure_no_path_overlap,
    canonical_json,
    load_json,
    parse_utc,
    resolve_destination,
    resolve_existing,
    sha256_file,
    utc_now,
    write_json_atomic,
)


REQUIRED_AUTHORIZATION_FIELDS = {
    "authorization_id", "project_id", "engine_id", "engine_version", "profile_id",
    "profile_version", "issued_at", "expires_at", "approved_by", "approval_scope",
    "authorized_destination", "permitted_operations", "permitted_output_formats", "processing_parameters",
    "metadata_policy_version", "canonical_metadata", "max_total_duration_ns", "expected_output_duration_ns", "sections"
}


def _require_fields(value: dict[str, Any], required: set[str], label: str) -> None:
    missing = sorted(required - set(value))
    if missing:
        raise AuthorizationError(f"{label} missing required fields: {', '.join(missing)}")


def _project_sections(project: dict[str, Any]) -> dict[str, dict[str, Any]]:
    sections = project.get("sections")
    if not isinstance(sections, list) or not sections:
        raise ConfigurationError("Project must define a non-empty ordered sections list")
    result: dict[str, dict[str, Any]] = {}
    for section in sections:
        section_id = section.get("id")
        if not section_id or section_id in result:
            raise ConfigurationError(f"Invalid or duplicate section id: {section_id!r}")
        result[section_id] = section
    return result


def verify_authorization(
    project: dict[str, Any],
    project_path: Path,
    profile: Profile,
    authorization_path: Path,
    expected_sha256: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    if not expected_sha256 or len(expected_sha256) != 64:
        raise AuthorizationError("A separately supplied 64-character authorization SHA-256 is required")
    actual_authorization_hash = sha256_file(authorization_path.resolve(strict=True))
    if actual_authorization_hash != expected_sha256.lower():
        raise AuthorizationError("Authorization file hash mismatch; altered authorization rejected")

    authorization = load_json(authorization_path)
    _require_fields(authorization, REQUIRED_AUTHORIZATION_FIELDS, "Authorization")

    if authorization["project_id"] != project.get("project_id"):
        raise AuthorizationError("Project identity mismatch")
    if authorization["engine_id"] != ENGINE_ID or authorization["engine_version"] != __version__:
        raise AuthorizationError("Engine identity/version mismatch")
    if authorization["profile_id"] != profile.id or authorization["profile_version"] != profile.version:
        raise AuthorizationError("Profile identity/version mismatch")
    if not str(authorization["approved_by"]).strip() or not str(authorization["approval_scope"]).strip():
        raise AuthorizationError("Approval identity and scope are required")

    now = now or datetime.now(timezone.utc)
    issued_at = parse_utc(authorization["issued_at"])
    expires_at = parse_utc(authorization["expires_at"])
    if issued_at > now:
        raise AuthorizationError("Authorization is not yet valid")
    if expires_at <= now:
        raise AuthorizationError("Authorization is expired")
    if expires_at <= issued_at:
        raise AuthorizationError("Authorization expiry must follow issuance")

    operations = set(authorization["permitted_operations"])
    formats = set(authorization["permitted_output_formats"])
    if not profile.operations.issubset(operations):
        raise AuthorizationError(f"Missing permitted operations: {sorted(profile.operations - operations)}")
    if not profile.output_formats.issubset(formats):
        raise AuthorizationError(f"Missing permitted output formats: {sorted(profile.output_formats - formats)}")
    require_capabilities(profile.operations)
    if operations != profile.operations:
        raise AuthorizationError("Authorization operations must exactly match the versioned profile")
    if canonical_json(authorization["processing_parameters"]) != canonical_json(profile.config.get("processing", {})):
        raise AuthorizationError("Processing parameters differ from the versioned profile")
    if authorization["metadata_policy_version"] != POLICY_VERSION:
        raise AuthorizationError("Metadata policy version mismatch")
    canonical=canonical_from_project(project)
    if canonical_json(authorization["canonical_metadata"]) != canonical_json(canonical):
        raise AuthorizationError("Canonical metadata differs from the project manifest")
    metadata_policy=profile.config.get("metadata_policy",{})
    if metadata_policy.get("version") != POLICY_VERSION:
        raise AuthorizationError("Profile metadata policy is incompatible")
    metadata_preflight=validate_preflight_metadata(canonical,next(iter(profile.output_formats)),metadata_policy.get("required_fields",[]))

    project_root = project_path.parent.resolve(strict=True)
    configured_output_root = Path(project["output_root"])
    if not configured_output_root.is_absolute():
        configured_output_root = project_root / configured_output_root
    configured_output_root = configured_output_root.resolve(strict=False)
    if not configured_output_root.is_relative_to(project_root):
        raise AuthorizationError("Project output root must be isolated inside its project directory")

    authorized_destination = Path(authorization["authorized_destination"])
    destination = resolve_destination(authorized_destination, configured_output_root)
    if destination != configured_output_root / authorized_destination.name:
        raise AuthorizationError("Authorized destination mismatch")
    if destination.suffix.lower().lstrip(".") not in profile.output_formats:
        raise AuthorizationError("Authorized destination extension is not permitted by the profile")

    source_roots = [Path(item) for item in project.get("source_roots", [])]
    if not source_roots:
        raise ConfigurationError("Project must define source_roots")
    verified_artwork = None
    if profile.config.get("attach_artwork"):
        artwork = project.get("artwork")
        if not artwork or not artwork.get("path") or not artwork.get("sha256"):
            raise AuthorizationError("Profile requires inventoried artwork")
        artwork_path = resolve_existing(Path(artwork["path"]), source_roots, "Artwork")
        if sha256_file(artwork_path) != artwork["sha256"]:
            raise IntegrityError("Artwork SHA-256 mismatch")
        verified_artwork = {**artwork, "resolved_path": str(artwork_path)}
    project_sections = _project_sections(project)
    requested = authorization["sections"]
    if not isinstance(requested, list) or not requested:
        raise AuthorizationError("Authorization must explicitly name at least one section")

    verified_sections: list[dict[str, Any]] = []
    sources: list[Path] = []
    seen: set[str] = set()
    total_duration_ns = 0
    for item in requested:
        _require_fields(item, {"id", "path", "sha256", "sample_rate_hz", "start_sample", "end_sample", "max_samples"}, "Section")
        section_id = item["id"]
        if section_id in seen:
            raise AuthorizationError(f"Duplicate authorized section: {section_id}")
        seen.add(section_id)
        configured = project_sections.get(section_id)
        if configured is None:
            raise AuthorizationError(f"Unauthorized or unknown section: {section_id}")
        if item["path"] != configured["path"] or item["sha256"] != configured["sha256"]:
            raise AuthorizationError(f"Section path/hash differs from project inventory: {section_id}")

        source = resolve_existing(Path(item["path"]), source_roots, f"Source {section_id}")
        if sha256_file(source) != item["sha256"]:
            raise IntegrityError(f"Source SHA-256 mismatch: {section_id}")
        from .inventory import audio_stream, probe_media
        stream = audio_stream(probe_media(source))
        sample_rate = int(stream.get("sample_rate", 0))
        if int(item["sample_rate_hz"]) != sample_rate:
            raise AuthorizationError(f"Authorized sample rate mismatch: {section_id}")
        start = int(item["start_sample"]); end = int(item["end_sample"]); maximum = int(item["max_samples"])
        if start < 0 or end <= start or maximum <= 0:
            raise AuthorizationError(f"Invalid sample boundaries: {section_id}")
        if end - start > maximum:
            raise AuthorizationError(f"Authorized duration exceeded before processing: {section_id}")
        total_samples = int(stream.get("duration_ts") or round(float(configured["duration_seconds"]) * sample_rate))
        if end > total_samples:
            raise AuthorizationError(f"End sample exceeds inventoried source: {section_id}")
        duration_ns = (end - start) * 1_000_000_000 // sample_rate
        gap_ns = round(float(configured.get("gap_after_seconds", 0.0)) * 1_000_000_000) if profile.kind == "m4b" else 0
        total_duration_ns += duration_ns + gap_ns
        sources.append(source)
        verified_sections.append({**item, "resolved_path": str(source), "start_seconds":start/sample_rate,"end_seconds":end/sample_rate,"duration_seconds":(end-start)/sample_rate,"duration_ns":duration_ns,"gap_ns":gap_ns})

    maximum_total_ns = int(authorization["max_total_duration_ns"])
    expected_total_ns = int(authorization["expected_output_duration_ns"])
    if maximum_total_ns <= 0 or total_duration_ns > maximum_total_ns:
        raise AuthorizationError("Absolute authorization duration ceiling exceeded")
    if expected_total_ns != total_duration_ns:
        raise AuthorizationError("Expected output duration does not match exact authorized source timeline")

    ensure_no_path_overlap(sources, destination)
    state_dir = project_root / "audit" / "authorization-state"
    state_file = state_dir / f"{authorization['authorization_id']}.json"
    if state_file.exists():
        raise AuthorizationError(f"Authorization replay rejected: {authorization['authorization_id']}")

    return {
        "authorization": authorization,
        "authorization_sha256": actual_authorization_hash,
        "profile": profile.config,
        "project_root": str(project_root),
        "destination": str(destination),
        "state_file": str(state_file),
        "sections": verified_sections,
        "authorized_timeline_ns": total_duration_ns,
        "processing_parameters": authorization["processing_parameters"],
        "canonical_metadata": canonical,
        "metadata_preflight": metadata_preflight,
        "artwork": verified_artwork,
        "verified_at": utc_now(),
    }


def claim_authorization(preflight: dict[str, Any]) -> Path:
    state_file = Path(preflight["state_file"])
    state_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(state_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as error:
        raise AuthorizationError(f"Authorization replay or concurrent use rejected: {state_file.stem}") from error
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        import json
        json.dump({
            "authorization_id": preflight["authorization"]["authorization_id"],
            "authorization_sha256": preflight["authorization_sha256"],
            "status": "CLAIMED",
            "claimed_at": utc_now(),
        }, handle, indent=2)
        handle.write("\n")
    return state_file


def complete_authorization(state_file: Path, status: str, evidence: dict[str, Any]) -> None:
    existing = load_json(state_file)
    existing.update({"status": status, "completed_at": utc_now(), "evidence": evidence})
    write_json_atomic(state_file, existing)
