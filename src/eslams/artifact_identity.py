"""Reconcile the unindexed manifest with the runner's indexed evidence."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from eslams.contracts.security import parse_utc_timestamp
from eslams.hashing import canonical_json, sha256_json
from eslams.policy import policy_key, policy_label

_VERSIONS = (
    "agent_version",
    "arena_version",
    "wrapper_version",
    "eval_suite_version",
    "scoring_policy_version",
    "runner_version",
)
_LABELS = (
    "Local Artifact",
    "Local Fixture",
    "Official Fixture",
    "Platform Verified",
    "Gateway Verified",
    "Server Verified",
    "Container Verified",
    "Official",
    "Grand Slam",
)
_SCORE = (
    "run_id",
    "verification_level",
    "match_valid_for_scoring",
    "invalid_reason",
    "agent_error_count_by_player",
    "illegal_action_count_by_player",
    "fallback_action_count_by_player",
    "provider_status_by_player",
    "provider_action_count_by_player",
    "logical_action_count_by_player",
    "invalid_reason_codes",
    "integrity_status",
    "usage_complete",
    "cost_complete",
    "attempt_ledger_complete",
    "model_identity_verified",
    "scoring_safety_reason",
)
_VALIDATION = (
    "run_id",
    "verification_level",
    "verification_level_key",
    "verification_level_label",
    "artifact_profile_key",
    "artifact_profile_label",
    "per_case_run_valid",
    "per_case_scoring_eligible",
    "proof_row_publication_eligible",
    "aggregate_leaderboard_eligible",
    "aggregate_ineligibility_reason",
)


def known_verification(manifest: dict[str, Any]) -> bool:
    level = manifest.get("verification_level")
    return (
        isinstance(level, str)
        and level in _LABELS
        and manifest.get("verification_level_label") == level
        and manifest.get("verification_level_key") == policy_key(level, fallback="local_artifact")
    )


def execution_identity(source: dict[str, Any], metadata: dict[str, Any]) -> str:
    """Bind stable inputs, excluding wall time and the artifact's own identifier."""
    return sha256_json(
        {
            "run_id": source.get("run_id"),
            "versions": {key: source.get(key) for key in _VERSIONS},
            "run_metadata": metadata,
        }
    )


def _read(root: Path, member: str, errors: list[str]) -> dict[str, Any]:
    try:
        value = json.loads((root / member).read_text(encoding="utf-8"))
        if isinstance(value, dict):
            return value
    except (ValueError, OSError, RecursionError):
        pass
    errors.append(f"{member} must be a readable JSON object")
    return {}


def identity_errors(
    root: Path,
    manifest: dict[str, Any],
    expected: set[str],
) -> list[str]:
    errors = [f"missing manifest field: {key}" for key in sorted(expected - manifest.keys())]
    errors.extend(f"unexpected manifest field: {key}" for key in sorted(manifest.keys() - expected))
    for key in ("run_id", *_VERSIONS):
        if not isinstance(manifest.get(key), str) or not manifest[key].strip():
            errors.append(f"manifest.{key} must be a nonempty string")
    for key in (
        "match_valid_for_scoring",
        "per_case_run_valid",
        "per_case_scoring_eligible",
        "proof_row_publication_eligible",
        "aggregate_leaderboard_eligible",
        "usage_complete",
        "cost_complete",
        "attempt_ledger_complete",
        "model_identity_verified",
    ):
        if type(manifest.get(key)) is not bool:
            errors.append(f"manifest.{key} must be a boolean")
    if not known_verification(manifest):
        errors.append("unsupported or inconsistent verification_level")
    if manifest.get("hash_algorithm") != "sha256":
        errors.append("unsupported manifest.hash_algorithm")
    if manifest.get("artifact_profile") != "runner_bundle":
        errors.append("inconsistent manifest.artifact_profile")
    if manifest.get("validation_summary_path") != "validation/validation_summary.json":
        errors.append("inconsistent manifest.validation_summary_path")
    codes = manifest.get("invalid_reason_codes")
    if not isinstance(codes, list) or any(not isinstance(item, str) or not item for item in codes):
        errors.append("invalid manifest.invalid_reason_codes")
    if manifest.get("match_valid_for_scoring") is True and (
        codes or manifest.get("invalid_reason") is not None
    ):
        errors.append("scoring-valid manifest contains invalid_reason or invalid_reason_codes")
    version = manifest.get("scoring_policy_version")
    if isinstance(version, str) and (
        manifest.get("scoring_policy_key") != policy_key(version, fallback="standard_score")
        or manifest.get("scoring_policy_label") != policy_label(version, fallback="Standard Score")
    ):
        errors.append("inconsistent scoring policy labels")
    created = manifest.get("created_at")
    try:
        if not isinstance(created, str):
            raise ValueError
        parse_utc_timestamp(created)
    except (OverflowError, ValueError):
        errors.append("manifest.created_at must be a timezone-aware timestamp")
    metadata = manifest.get("run_metadata")
    if not isinstance(metadata, dict):
        errors.append("manifest.run_metadata must be an object")
        metadata = {}
    score = _read(root, "scores/score.json", errors)
    summary = _read(root, "validation/validation_summary.json", errors)
    try:
        for evidence, keys, member in (
            (score, _SCORE, "scores/score.json"),
            (summary, _VALIDATION, "validation/validation_summary.json"),
        ):
            if evidence:
                for key in keys:
                    if key not in evidence or canonical_json(manifest.get(key)) != canonical_json(
                        evidence[key]
                    ):
                        errors.append(f"manifest.{key} does not match {member}")
        if summary and summary.get("scoring_eligible") is not manifest.get(
            "match_valid_for_scoring"
        ):
            errors.append("manifest.match_valid_for_scoring does not match validation summary")
        # Earlier v1 writers did not include the execution digest or the timestamp mirror.
        if "execution_identity" in summary:
            if summary["execution_identity"] != execution_identity(manifest, metadata):
                errors.append("manifest execution identity does not match validation summary")
            timings = _read(root, "timings/timings.json", errors)
            if timings.get("artifact_created_at") != created:
                errors.append("manifest.created_at does not match the timings sidecar")
    except (ValueError, RecursionError):
        errors.append("manifest evidence is not canonical JSON")
    return errors
