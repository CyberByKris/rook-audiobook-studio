from __future__ import annotations

from typing import Any

from .errors import ConfigurationError


RIGHTS_CATEGORIES = (
    "manuscript",
    "audiobook",
    "narration_model",
    "voice",
    "music_composition",
    "music_master",
    "artwork",
    "distribution_eligibility",
)
RIGHTS_STATUSES = {"UNKNOWN", "VERIFIED", "RESTRICTED", "DENIED"}


def validate_rights(rights: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for category in RIGHTS_CATEGORIES:
        value = rights.get(category, {"status": "UNKNOWN", "evidence": []})
        status = value.get("status", "UNKNOWN")
        if status not in RIGHTS_STATUSES:
            raise ConfigurationError(f"Invalid rights status for {category}: {status}")
        evidence = value.get("evidence", [])
        if status == "VERIFIED" and not evidence:
            raise ConfigurationError(f"VERIFIED rights require evidence: {category}")
        result[category] = {"status": status, "evidence": evidence, "note": value.get("note", "")}
    result["commercially_cleared"] = all(
        result[category]["status"] == "VERIFIED" for category in RIGHTS_CATEGORIES
    )
    result["technical_validation_is_commercial_clearance"] = False
    return result
