from __future__ import annotations

from pathlib import Path
from typing import Any

from .errors import AuthorizationError, ConfigurationError
from .util import load_json


CANONICAL_FIELDS = ("title","author","artist","narrator","album","copyright","ai_disclosure")
POLICY_VERSION = "1.0.0"

CONTAINER_POLICIES: dict[str,dict[str,Any]] = {
    "wav": {
        "embedded": {"title":"title","artist":"artist","album":"album","copyright":"copyright","ai_disclosure":"comment"},
        "sidecar": {"author","narrator"},
    },
    "mp3": {
        "embedded": {"title":"title","author":"author","artist":"artist","narrator":"narrator","album":"album","copyright":"copyright","ai_disclosure":"comment"},
        "sidecar": set(),
    },
    "m4b": {
        "embedded": {"title":"title","artist":"artist","album":"album","copyright":"copyright","ai_disclosure":"comment"},
        "sidecar": {"author","narrator"},
    },
}


def canonical_from_project(project: dict[str,Any]) -> dict[str,str | None]:
    source=project.get("metadata",{})
    return {
        "title":source.get("title"),"author":source.get("author"),"artist":source.get("artist"),
        "narrator":source.get("narrator"),"album":source.get("album"),"copyright":source.get("copyright"),
        "ai_disclosure":source.get("ai_disclosure",source.get("comment")),
    }


def validate_preflight_metadata(canonical: dict[str,Any], output_format: str, required_fields: list[str]) -> dict[str,Any]:
    policy=CONTAINER_POLICIES.get(output_format)
    if policy is None: raise AuthorizationError(f"No metadata policy for container: {output_format}")
    unknown=sorted(set(required_fields)-set(CANONICAL_FIELDS))
    if unknown: raise ConfigurationError(f"Unknown canonical metadata fields: {unknown}")
    missing=[field for field in required_fields if not isinstance(canonical.get(field),str) or not canonical[field].strip()]
    if missing: raise AuthorizationError(f"Missing required canonical metadata: {missing}")
    unsupported=[field for field in required_fields if field not in policy["embedded"] and field not in policy["sidecar"]]
    if unsupported: raise AuthorizationError(f"Unsupported required metadata for {output_format}: {unsupported}")
    return {"policy_version":POLICY_VERSION,"container":output_format,"required_fields":required_fields}


def metadata_args(canonical: dict[str,Any], output_format: str) -> list[str]:
    policy=CONTAINER_POLICIES[output_format]; result=[]
    for field,target in policy["embedded"].items():
        value=canonical.get(field)
        if value: result.extend(["-metadata",f"{target}={value}"])
    return result


def sidecar_path(output: Path) -> Path:
    return output.with_suffix(output.suffix+".metadata.json")


def validate_metadata_roundtrip(tags: dict[str,Any], canonical: dict[str,Any], output_format: str, required_fields: list[str], sidecar: Path | None) -> dict[str,Any]:
    policy=CONTAINER_POLICIES[output_format]; normalized={str(k).lower():str(v) for k,v in tags.items()}; sidecar_value=load_json(sidecar) if sidecar and sidecar.exists() else None
    fields={}; passed=True
    for field in CANONICAL_FIELDS:
        value=canonical.get(field); required=field in required_fields
        if not value:
            status="missing_required_metadata" if required else "unsupported"
            ok=not required
        elif field in policy["embedded"]:
            target=policy["embedded"][field]; ok=normalized.get(target.lower())==str(value)
            status=("embedded_and_verified" if target==field else "mapped_and_verified") if ok else "missing_required_metadata"
        elif field in policy["sidecar"]:
            ok=bool(sidecar_value and sidecar_value.get("canonical_metadata",{}).get(field)==value)
            status="preserved_in_authorized_sidecar_manifest" if ok else "missing_required_metadata"
        else:
            ok=False; status="unsupported"
        if required and not ok: passed=False
        fields[field]={"value":value,"required":required,"status":status,"verified":ok}
    return {"policy_version":POLICY_VERSION,"container":output_format,"fields":fields,"pass":passed}
