from __future__ import annotations

from pathlib import Path
from typing import Any

from . import ENGINE_ID, __version__
from .errors import ConfigurationError, IntegrityError
from .inventory import inventory_asset
from .profiles import list_profiles
from .rights import validate_rights
from .util import load_json, sha256_file, utc_now


def load_project(project_path: Path) -> dict[str, Any]:
    project_path = project_path.resolve(strict=True)
    project = load_json(project_path)
    for key in ("project_id", "title", "source_roots", "output_root", "sections", "rights"):
        if key not in project:
            raise ConfigurationError(f"Project missing required field: {key}")
    if not isinstance(project["sections"], list) or not project["sections"]:
        raise ConfigurationError("Project sections must be an ordered non-empty list")
    return project


def dry_run_plan(project_path: Path, inspect_media: bool = True) -> dict[str, Any]:
    project_path = project_path.resolve(strict=True)
    project = load_project(project_path)
    source_roots = [Path(item).resolve(strict=True) for item in project["source_roots"]]
    sections = []
    seen: set[str] = set()
    for order, section in enumerate(project["sections"]):
        section_id = section.get("id")
        if not section_id or section_id in seen:
            raise ConfigurationError(f"Invalid or duplicate section id: {section_id!r}")
        seen.add(section_id)
        path = Path(section["path"]).resolve(strict=True)
        if not any(path.is_relative_to(root) for root in source_roots):
            raise ConfigurationError(f"Section escapes source roots: {path}")
        actual_hash = sha256_file(path)
        if actual_hash != section["sha256"]:
            raise IntegrityError(f"Source SHA-256 mismatch during dry run: {section_id}")
        observed = inventory_asset(path) if inspect_media else {}
        sections.append({
            "order": order,
            "id": section_id,
            "title": section.get("title", section_id),
            "kind": section.get("kind", "narration"),
            "path": str(path),
            "sha256": actual_hash,
            "configured_duration_seconds": section.get("duration_seconds"),
            "intentional_gap_after_seconds": section.get("gap_after_seconds", 0.0),
            "observed": observed,
        })

    artwork = None
    if project.get("artwork"):
        artwork_path = Path(project["artwork"]["path"]).resolve(strict=True)
        artwork_hash = sha256_file(artwork_path)
        if artwork_hash != project["artwork"]["sha256"]:
            raise IntegrityError("Artwork SHA-256 mismatch during dry run")
        artwork = {**project["artwork"], "path": str(artwork_path), "sha256": artwork_hash}

    references = []
    for reference in project.get("authoritative_references", []):
        path = Path(reference["path"]).resolve(strict=True)
        actual_hash = sha256_file(path)
        if actual_hash != reference["sha256"]:
            raise IntegrityError(f"Authoritative reference SHA-256 mismatch: {reference.get('role', path.name)}")
        references.append({**reference, "path": str(path), "sha256": actual_hash, "size_bytes": path.stat().st_size})

    profile_summary = [{
        "id": profile.id,
        "version": profile.version,
        "kind": profile.kind,
        "output_formats": sorted(profile.output_formats),
    } for profile in list_profiles()]

    return {
        "state": "READ_ONLY_DRY_RUN",
        "processing_executed": False,
        "production_authorization_present": False,
        "production_authorization_generated": False,
        "engine": {"id": ENGINE_ID, "version": __version__},
        "project": {"id": project["project_id"], "title": project["title"], "path": str(project_path)},
        "generated_at": utc_now(),
        "sections": sections,
        "artwork": artwork,
        "authoritative_references": references,
        "metadata": project.get("metadata", {}),
        "rights": validate_rights(project["rights"]),
        "available_profiles": profile_summary,
        "planned_editions": project.get("planned_editions", []),
        "known_limitations": project.get("known_limitations", []),
    }
