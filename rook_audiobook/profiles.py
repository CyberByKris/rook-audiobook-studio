from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import ConfigurationError
from .util import load_json


@dataclass(frozen=True)
class Profile:
    id: str
    version: str
    kind: str
    config: dict[str, Any]

    @property
    def operations(self) -> set[str]:
        return set(self.config.get("operations", []))

    @property
    def output_formats(self) -> set[str]:
        return set(self.config.get("output_formats", []))


def default_profile_root() -> Path:
    return Path(__file__).resolve().parent.parent / "profiles"


def load_profile(profile_id: str, root: Path | None = None) -> Profile:
    root = (root or default_profile_root()).resolve(strict=True)
    path = root / f"{profile_id}.json"
    data = load_json(path)
    for key in ("id", "version", "kind", "operations", "output_formats"):
        if key not in data:
            raise ConfigurationError(f"Profile {path} missing {key}")
    if data["id"] != profile_id:
        raise ConfigurationError(f"Profile identity mismatch: requested {profile_id}, found {data['id']}")
    return Profile(data["id"], data["version"], data["kind"], data)


def list_profiles(root: Path | None = None) -> list[Profile]:
    root = (root or default_profile_root()).resolve(strict=True)
    return [load_profile(path.stem, root) for path in sorted(root.glob("*.json"))]
