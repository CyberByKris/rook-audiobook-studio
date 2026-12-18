from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .errors import ConfigurationError


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_utc(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as error:
        raise ConfigurationError(f"Invalid ISO-8601 timestamp: {value!r}") from error
    if parsed.tzinfo is None:
        raise ConfigurationError(f"Timestamp must include timezone: {value!r}")
    return parsed.astimezone(timezone.utc)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ConfigurationError(f"Cannot load JSON {path}: {error}") from error
    if not isinstance(value, dict):
        raise ConfigurationError(f"Top-level JSON must be an object: {path}")
    return value


def write_json_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def resolve_existing(path: Path, allowed_roots: list[Path], label: str) -> Path:
    resolved = path.resolve(strict=True)
    roots = [root.resolve(strict=True) for root in allowed_roots]
    if not any(is_within(resolved, root) for root in roots):
        raise ConfigurationError(f"{label} escapes allowed roots: {path} -> {resolved}")
    return resolved


def resolve_destination(path: Path, allowed_root: Path) -> Path:
    allowed = allowed_root.resolve(strict=False)
    parent = path.parent.resolve(strict=False)
    resolved = parent / path.name
    if not is_within(resolved, allowed):
        raise ConfigurationError(f"Destination escapes authorized root: {path} -> {resolved}")
    return resolved


def ensure_no_path_overlap(sources: list[Path], destination: Path) -> None:
    destination = destination.resolve(strict=False)
    for source in sources:
        source = source.resolve(strict=True)
        if is_within(destination, source) or is_within(source, destination):
            raise ConfigurationError(f"Source/output path overlap: {source} <-> {destination}")
