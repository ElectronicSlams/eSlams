"""Display-safe identity fields shared by the runner and evidence readers."""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping

MODEL_FIELDS = (
    "provider", "model", "requested_model", "locked_model_id", "resolved_model",
    "model_version_id", "served_model_name", "agent_id", "agent_version",
)
RUN_FIELDS = (
    "case_id", "suite_id", "official_run_id", "model_lane_id", "run_job_id",
    "environment", "physical_run_id", "run_id", "event_id", "logical_action_id",
    "seat_id", "episode_id", "suite_fingerprint", "plan_hash",
    "wrapper_version", "runner_version", "scoring_policy_version", "arena_version",
)
_SCRIPTS = {"LATIN", "CYRILLIC", "GREEK"}


def model_key(provider: str, model: str) -> tuple[str, str]:
    """Use registry aliases for grouping without changing native model spelling."""
    from eslams.providers.registry import PROVIDER_ALIASES

    name = unicodedata.normalize("NFC", provider.casefold()).replace("_", "-")
    if name != "moonshotai-cn":
        name = PROVIDER_ALIASES.get(name, name)
    return name, unicodedata.normalize("NFC", model)


def valid_identity(value: object, *, limit: int = 1024) -> bool:
    """Accept readable Unicode, rejecting hidden formatting and mixed-script words."""
    if not isinstance(value, str) or not 0 < len(value) <= limit or not value.isprintable():
        return False
    if value != value.strip():
        return False
    if value.isascii():
        return True
    script = None
    for char in value:
        if ord(char) == 0x034F or 0xFE00 <= ord(char) <= 0xFE0F or 0xE0100 <= ord(char) <= 0xE01EF:
            return False
        if not char.isalnum() and not unicodedata.combining(char):
            script = None
            continue
        current = unicodedata.name(char, "").partition(" ")[0]
        if current in _SCRIPTS:
            if script and script != current:
                return False
            script = current
    return True


def require_identity(value: object, field: str, *, limit: int = 1024) -> None:
    if not valid_identity(value, limit=limit):
        raise ValueError(f"{field} must be a printable identity without mixed-script words")


def invalid_model_field(row: Mapping[str, object]) -> str | None:
    for key in MODEL_FIELDS:
        value = row.get(key)
        if value is not None and not valid_identity(value):
            return key
    return None


def invalid_run_field(row: Mapping[str, object]) -> str | None:
    for key in RUN_FIELDS:
        value = row.get(key)
        if value is not None and not valid_identity(value, limit=4096):
            return key
    return None


def manifest_identity_errors(manifest: Mapping[str, object]) -> list[str]:
    errors = []
    invalid = invalid_run_field(manifest)
    if invalid:
        errors.append(f"invalid manifest identity in {invalid}")
    for name in ("agent_version", "verification_level", "verification_level_label",
                 "verification_level_key", "eval_suite_version"):
        value = manifest.get(name)
        if value is not None and not valid_identity(
            value, limit=65536 if name == "agent_version" else 1024,
        ):
            errors.append(f"invalid manifest identity in {name}")
    participants = manifest.get("model_identity_by_player")
    if isinstance(participants, dict):
        for seat, row in participants.items():
            if not valid_identity(seat) or not isinstance(row, dict) or invalid_model_field(row):
                errors.append("invalid manifest participant identity")
                break
    metadata = manifest.get("run_metadata")
    if isinstance(metadata, dict):
        invalid = invalid_run_field(metadata)
        if invalid:
            errors.append(f"invalid manifest identity in {invalid}")
        pins = metadata.get("model_id_by_player")
        if isinstance(pins, dict) and any(
            not valid_identity(key) or not valid_identity(value) for key, value in pins.items()
        ):
            errors.append("invalid manifest model identity")
    return errors
