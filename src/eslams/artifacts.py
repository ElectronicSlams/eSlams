"""Artifact writer and validator for .eslams proof packages."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import shutil
import stat
import tempfile
import zipfile
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from eslams.contracts.artifact import (
    VALIDATION_PROFILES,
    PublicArtifactManifest,
    PublicResultSummary,
)
from eslams.contracts.provider import provider_receipt_validation_errors
from eslams.contracts.replay import PublicReasoningRow, PublicReplayManifest, ReplayParticipant
from eslams.contracts.safety import scan_public_payload
from eslams.contracts.versions import (
    ARTIFACT_MANIFEST_SCHEMA_VERSION,
    ARTIFACT_VALIDATION_SCHEMA_VERSION,
    CORE_PACKAGE_VERSION,
    OFFICIAL_RESULT_SCHEMA_VERSION,
    REPLAY_MANIFEST_SCHEMA_VERSION,
    RUNNER_VERSION,
)
from eslams.events import ReplayEvent, ScoreSummary, TraceEvent
from eslams.hashing import canonical_json, sha256_file, sha256_json
from eslams.output_lock import output_lock
from eslams.policy import artifact_profile_label as policy_artifact_profile_label
from eslams.policy import policy_key, policy_label
from eslams.provider_exchanges import MEMBER as PROVIDER_EXCHANGES
from eslams.replay import _write_artifact_replay
from eslams.replay_projection import display_frame_rows
from eslams.zip_extract import extract_archive, portable_member_path

ARTIFACT_VERSION = "eslams-artifact-v1"
RUNNER_SIGNATURE_VERSION = "eslams-runner-signature-v2"
RUNNER_SIGNATURE_ALGORITHM = "ed25519"
LEGACY_RUNNER_SIGNATURE_VERSION = "eslams-runner-signature-v1"
LEGACY_RUNNER_SIGNATURE_ALGORITHM = "hmac-sha256"
RUNNER_SIGNATURE_PATH = "signatures/runner_signature.json"
RUNNER_ARTIFACT_SIGNING_PRIVATE_KEY_ENV = "RUNNER_ARTIFACT_SIGNING_PRIVATE_KEY"
RUNNER_ARTIFACT_VERIFY_PUBLIC_KEY_ENV = "RUNNER_ARTIFACT_VERIFY_PUBLIC_KEY"
RUNNER_ARTIFACT_SIGNING_KEY_ID_ENV = "RUNNER_ARTIFACT_SIGNING_KEY_ID"
LEGACY_RUNNER_SIGNING_KEY_ENV = "RUNNER_SIGNING_KEY"
DETERMINISTIC_REPLAY_VERSION = "eslams-deterministic-replay-v1"
REQUIRED_FILES = {
    "manifest.json",
    "traces/public_trace.jsonl",
    "traces/agent_visible_trace.jsonl",
    "traces/private_judge_trace.jsonl",
    "traces/auditor_trace.jsonl",
    "replay/replay_events.jsonl",
    "replay/display_frames.jsonl",
    "replay/replay_manifest.json",
    "scores/score.json",
    "scores/metrics.json",
    "logs/runner.log",
    "logs/agent_io.jsonl",
    "logs/errors.jsonl",
    "receipts/provider_receipts.jsonl",
    "environment/lockfile.json",
    "environment/container_digest.txt",
    "environment/package_versions.json",
    "broadcast/broadcast_manifest.json",
    "broadcast/vod_metadata.json",
}
PUBLIC_REPLAY_PACKAGE_REQUIRED_FILES = {
    "manifest.json",
    "replay/replay_events.jsonl",
    "replay/display_frames.jsonl",
    "replay/replay_manifest.json",
}
PUBLIC_SUMMARY_FILES = {
    "public/public_manifest.json",
    "public/public_result_summary.json",
    "validation/validation_summary.json",
    "scores/official_result.json",
}
UNHASHED_FILE_PATHS = {"timings/timings.json"}
HASH_EXCLUDED_TIMING_KEYS = {"created_at", "latency_ms", "elapsed_ms"}
PROFILE_REQUIRED_FILES = {
    "runner_bundle": REQUIRED_FILES,
    "official_bundle": REQUIRED_FILES | {"scores/official_result.json"},
    "battlefield_bundle": REQUIRED_FILES
    | {"public/public_manifest.json", "public/public_result_summary.json"},
    "public_replay_package": PUBLIC_REPLAY_PACKAGE_REQUIRED_FILES,
    "official_case": REQUIRED_FILES | {"scores/official_result.json"},
}
PROFILE_ALIASES = {
    "runner-bundle": "runner_bundle",
    "official-bundle": "official_bundle",
    "battlefield-bundle": "battlefield_bundle",
    "public-replay-package": "public_replay_package",
    "official-case": "official_case",
    "auto": "auto",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True)
class ArtifactManifest:
    artifact_version: str
    artifact_id: str
    run_id: str
    created_at: str
    agent_version: str
    arena_version: str
    wrapper_version: str
    eval_suite_version: str
    scoring_policy_version: str
    runner_version: str
    verification_level: str
    verification_level_key: str
    verification_level_label: str
    artifact_profile_key: str
    artifact_profile_label: str
    scoring_policy_key: str
    scoring_policy_label: str
    deterministic_replay: dict[str, Any]
    match_valid_for_scoring: bool
    invalid_reason: str | None
    per_case_run_valid: bool
    per_case_scoring_eligible: bool
    proof_row_publication_eligible: bool
    aggregate_leaderboard_eligible: bool
    aggregate_ineligibility_reason: str | None
    agent_error_count_by_player: dict[str, int]
    illegal_action_count_by_player: dict[str, int]
    fallback_action_count_by_player: dict[str, int]
    provider_status_by_player: dict[str, str]
    provider_action_count_by_player: dict[str, int]
    logical_action_count_by_player: dict[str, int]
    invalid_reason_codes: list[str]
    integrity_status: str
    usage_complete: bool
    cost_complete: bool
    attempt_ledger_complete: bool
    model_identity_verified: bool
    files: list[dict[str, Any]]
    hash_algorithm: str
    signature: dict[str, Any]
    unhashed_files: list[dict[str, Any]] = field(default_factory=list)
    manifest_schema_version: str = ARTIFACT_MANIFEST_SCHEMA_VERSION
    artifact_profile: str = "runner_bundle"
    artifact_kind: str = "local_match"
    model_identity_by_player: dict[str, Any] = field(default_factory=dict)
    run_metadata: dict[str, Any] = field(default_factory=dict)
    scoring_safety_reason: str | None = None
    runner_signature_status: str = "unsigned"
    public_exports: dict[str, Any] = field(default_factory=dict)
    validation_summary_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_schema_version": self.manifest_schema_version,
            "artifact_version": self.artifact_version,
            "artifact_profile": self.artifact_profile,
            "artifact_kind": self.artifact_kind,
            "artifact_id": self.artifact_id,
            "run_id": self.run_id,
            "created_at": self.created_at,
            "agent_version": self.agent_version,
            "arena_version": self.arena_version,
            "model_identity_by_player": self.model_identity_by_player,
            "run_metadata": self.run_metadata,
            "wrapper_version": self.wrapper_version,
            "eval_suite_version": self.eval_suite_version,
            "scoring_policy_version": self.scoring_policy_version,
            "runner_version": self.runner_version,
            "verification_level": self.verification_level,
            "verification_level_key": self.verification_level_key,
            "verification_level_label": self.verification_level_label,
            "artifact_profile_key": self.artifact_profile_key,
            "artifact_profile_label": self.artifact_profile_label,
            "scoring_policy_key": self.scoring_policy_key,
            "scoring_policy_label": self.scoring_policy_label,
            "deterministic_replay": self.deterministic_replay,
            "match_valid_for_scoring": self.match_valid_for_scoring,
            "invalid_reason": self.invalid_reason,
            "per_case_run_valid": self.per_case_run_valid,
            "per_case_scoring_eligible": self.per_case_scoring_eligible,
            "proof_row_publication_eligible": self.proof_row_publication_eligible,
            "aggregate_leaderboard_eligible": self.aggregate_leaderboard_eligible,
            "aggregate_ineligibility_reason": self.aggregate_ineligibility_reason,
            "agent_error_count_by_player": self.agent_error_count_by_player,
            "illegal_action_count_by_player": self.illegal_action_count_by_player,
            "fallback_action_count_by_player": self.fallback_action_count_by_player,
            "provider_status_by_player": self.provider_status_by_player,
            "provider_action_count_by_player": self.provider_action_count_by_player,
            "logical_action_count_by_player": self.logical_action_count_by_player,
            "invalid_reason_codes": self.invalid_reason_codes,
            "integrity_status": self.integrity_status,
            "usage_complete": self.usage_complete,
            "cost_complete": self.cost_complete,
            "attempt_ledger_complete": self.attempt_ledger_complete,
            "model_identity_verified": self.model_identity_verified,
            "scoring_safety_reason": self.scoring_safety_reason,
            "runner_signature_status": self.runner_signature_status,
            "public_exports": self.public_exports,
            "validation_summary_path": self.validation_summary_path,
            "files": self.files,
            "unhashed_files": self.unhashed_files,
            "hash_algorithm": self.hash_algorithm,
            "signature": self.signature,
        }


@dataclass(frozen=True)
class ArtifactBuildInput:
    run_id: str
    arena_version: str
    agent_version: str
    score: ScoreSummary
    trace_events: list[TraceEvent]
    replay_events: list[ReplayEvent]
    metrics: dict[str, Any]
    runner_log: str
    agent_io: list[dict[str, Any]]
    errors: list[dict[str, Any]]
    provider_receipts: list[dict[str, Any]] = field(default_factory=list)
    continuation_files: dict[str, bytes] = field(default_factory=dict)
    recovery_files: dict[str, bytes] = field(default_factory=dict)
    run_metadata: dict[str, Any] = field(default_factory=dict)
    wrapper_version: str = "legal_action_v1:1.0.0"
    eval_suite_version: str = "public-smoke:1.0.0"
    scoring_policy_version: str = "standard-score:1.0.0"
    runner_version: str = RUNNER_VERSION
    verification_level: str = "Local Artifact"
    provider_exchanges: bytes = field(default=b"", repr=False)


@dataclass(frozen=True)
class SignatureValidationStatus:
    status: str
    path: str | None = None
    algorithm: str | None = None
    key_id: str | None = None
    verified: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": self.status,
            "verified": self.verified,
        }
        if self.path is not None:
            payload["path"] = self.path
        if self.algorithm is not None:
            payload["algorithm"] = self.algorithm
        if self.key_id is not None:
            payload["key_id"] = self.key_id
        return payload


@dataclass(frozen=True)
class DeterministicReplayValidationStatus:
    status: str
    verified: bool = False
    arena_id: str | None = None
    action_event_count: int | None = None
    replay_event_count: int | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": self.status,
            "verified": self.verified,
        }
        if self.arena_id is not None:
            payload["arena_id"] = self.arena_id
        if self.action_event_count is not None:
            payload["action_event_count"] = self.action_event_count
        if self.replay_event_count is not None:
            payload["replay_event_count"] = self.replay_event_count
        return payload


@dataclass(frozen=True)
class ArtifactValidationReport:
    errors: list[str]
    signature: SignatureValidationStatus
    deterministic_replay: DeterministicReplayValidationStatus
    profile: str = "runner_bundle"
    artifact: str | None = None
    artifact_id: str | None = None
    run_id: str | None = None
    verification_level: str | None = None
    scoring_eligible: bool | None = None
    archive_sha256: str | None = None
    artifact_size_bytes: int | None = None
    verification_level_key: str | None = None
    verification_level_label: str | None = None
    artifact_profile_key: str | None = None
    artifact_profile_label: str | None = None
    per_case_run_valid: bool | None = None
    per_case_scoring_eligible: bool | None = None
    proof_row_publication_eligible: bool | None = None
    aggregate_leaderboard_eligible: bool | None = None
    aggregate_ineligibility_reason: str | None = None
    schema_version: str = ARTIFACT_VALIDATION_SCHEMA_VERSION
    recovered_position: dict[str, Any] | None = None

    @property
    def valid(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "valid": self.valid,
            "validation_status": "valid" if self.valid else "invalid",
            "profile": self.profile,
            "artifact": self.artifact,
            "artifact_id": self.artifact_id,
            "run_id": self.run_id,
            "verification_level": self.verification_level,
            "scoring_eligible": self.scoring_eligible,
            "archive_sha256": self.archive_sha256,
            "artifact_size_bytes": self.artifact_size_bytes,
            "verification_level_key": self.verification_level_key,
            "verification_level_label": self.verification_level_label,
            "artifact_profile_key": self.artifact_profile_key,
            "artifact_profile_label": self.artifact_profile_label,
            "per_case_run_valid": self.per_case_run_valid,
            "per_case_scoring_eligible": self.per_case_scoring_eligible,
            "proof_row_publication_eligible": self.proof_row_publication_eligible,
            "aggregate_leaderboard_eligible": self.aggregate_leaderboard_eligible,
            "aggregate_ineligibility_reason": self.aggregate_ineligibility_reason,
            "signature": self.signature.to_dict(),
            "runner_signature_status": self.signature.status,
            "deterministic_replay": self.deterministic_replay.to_dict(),
            "replay_status": self.deterministic_replay.status,
        }
        if self.errors:
            payload["errors"] = self.errors
        else:
            payload["errors"] = []
        if self.recovered_position is not None:
            payload["recovered_position"] = dict(self.recovered_position)
        return payload


def write_artifact(
    build: ArtifactBuildInput,
    output_path: Path,
    *,
    archive: bool = False,
    overwrite: bool = False,
) -> Path:
    """Write a directory artifact or zip-compatible .eslams archive."""

    validate_artifact_signing_configuration()
    for index, receipt in enumerate(build.provider_receipts):
        receipt_errors = provider_receipt_validation_errors(receipt)
        if receipt_errors:
            raise ValueError(
                f"invalid provider receipt at index {index}: " + "; ".join(receipt_errors)
            )

    destinations = [expanded_artifact_path(output_path)]
    if archive:
        destinations.append(archive_artifact_path(output_path))
    with _staged_artifact_outputs(destinations, overwrite=overwrite) as staged:
        artifact_dir = staged / "payload.eslams.d"
        _write_artifact_directory(build, artifact_dir)
        outputs = [(artifact_dir, destinations[0].resolve())]
        if archive:
            staged_archive = staged / "payload.eslams"
            _write_archive(artifact_dir, staged_archive)
            if build.provider_exchanges:
                staged_archive.chmod(0o600)
            outputs.append((staged_archive, destinations[1].resolve()))
        _install_artifact_outputs(outputs, overwrite=overwrite)
    return destinations[-1].resolve()


def _write_artifact_directory(build: ArtifactBuildInput, artifact_dir: Path) -> None:
    required_dirs = {
        str(Path(item).parent) for item in REQUIRED_FILES if Path(item).parent != Path(".")
    }
    for rel in sorted(required_dirs):
        (artifact_dir / rel).mkdir(parents=True, exist_ok=True)

    _write_jsonl(
        artifact_dir / "traces/public_trace.jsonl",
        (_canonical_hashed_payload(event.view("public")) for event in build.trace_events),
    )
    _write_jsonl(
        artifact_dir / "traces/agent_visible_trace.jsonl",
        (_canonical_hashed_payload(event.view("agent_visible")) for event in build.trace_events),
    )
    _write_jsonl(
        artifact_dir / "traces/private_judge_trace.jsonl",
        (_canonical_hashed_payload(event.view("private_judge")) for event in build.trace_events),
    )
    _write_jsonl(
        artifact_dir / "traces/auditor_trace.jsonl",
        (_canonical_hashed_payload(event.view("auditor")) for event in build.trace_events),
    )
    _write_jsonl(
        artifact_dir / "replay/replay_events.jsonl",
        (event.to_dict() for event in build.replay_events),
    )
    _write_jsonl(
        artifact_dir / "replay/display_frames.jsonl",
        display_frame_rows(build.replay_events),
    )
    arena_id = _arena_id_from_version(build.arena_version)
    replay_manifest = _public_replay_manifest(build, arena_id)
    _write_json(artifact_dir / "replay/replay_manifest.json", replay_manifest)
    _write_jsonl(
        artifact_dir / "public_reasoning/reasoning.jsonl",
        _public_reasoning_rows(build.replay_events),
    )
    _write_artifact_replay(
        artifact_dir, public_summary=_public_result_summary(build.score, arena_id).to_dict()
    )
    _write_json(artifact_dir / "scores/score.json", _canonical_score_summary(build.score))
    publication_eligible = _case_publication_eligible(build.score)
    _write_json(
        artifact_dir / "scores/official_result.json",
        _official_result_summary(build.score, arena_id),
    )
    _write_json(artifact_dir / "scores/metrics.json", _canonical_hashed_payload(build.metrics))
    _write_text(artifact_dir / "logs/runner.log", build.runner_log)
    _write_jsonl(
        artifact_dir / "logs/agent_io.jsonl",
        (_canonical_hashed_payload(row) for row in build.agent_io),
    )
    _write_jsonl(artifact_dir / "logs/errors.jsonl", build.errors)
    _write_jsonl(
        artifact_dir / "receipts/provider_receipts.jsonl",
        (_canonical_hashed_payload(row) for row in build.provider_receipts),
    )
    if build.provider_exchanges:
        private_log = artifact_dir / PROVIDER_EXCHANGES
        private_log.parent.mkdir(mode=0o700)
        private_log.write_bytes(build.provider_exchanges)
        private_log.chmod(0o600)
    for relative, content in build.continuation_files.items():
        if relative not in {
            "continuation/lineage.json", "continuation/source_prefix.json",
            "continuation/source_provider_receipts.jsonl",
        }:
            raise ValueError("unsupported continuation evidence path")
        destination = artifact_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
    for relative, content in build.recovery_files.items():
        if relative not in {
            "recovery/lineage.json", "recovery/source_prefix.json",
            "recovery/source_provider_receipts.jsonl", "recovery/source.eslams",
            "recovery/public_result.json",
        }:
            raise ValueError("unsupported recovery evidence path")
        destination = artifact_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
    _write_json(artifact_dir / "timings/timings.json", _timings_sidecar(build))
    _write_json(
        artifact_dir / "environment/lockfile.json",
        {"python": ">=3.9", "package": "eslams-core"},
    )
    _write_text(artifact_dir / "environment/container_digest.txt", "local-development\n")
    _write_json(
        artifact_dir / "environment/package_versions.json",
        {"eslams-core": CORE_PACKAGE_VERSION},
    )
    _write_json(
        artifact_dir / "broadcast/broadcast_manifest.json",
        {
            "broadcast_version": "eslams-broadcast-v1",
            "run_id": build.run_id,
            "vod_available": False,
            "broadcastVideoAvailable": False,
        },
    )
    _write_json(
        artifact_dir / "broadcast/vod_metadata.json",
        {
            "status": "not_requested",
            "failure_reason": "video_generation_not_owned_by_core",
        },
    )
    _write_json(
        artifact_dir / "public/public_result_summary.json",
        _public_result_summary(build.score, arena_id).to_dict(),
    )
    _write_json(
        artifact_dir / "public/public_manifest.json",
        PublicArtifactManifest(
            run_id=build.run_id,
            artifact_id="see-manifest",
            arena_id=arena_id,
            artifact_profile="runner_bundle",
            artifact_kind="recovered_position" if build.recovery_files else "local_match",
            replay_manifest_path="replay/replay_manifest.json",
            replay_events_path="replay/replay_events.jsonl",
            display_frames_path="replay/display_frames.jsonl",
            public_result_summary_path="public/public_result_summary.json",
            notes=["Artifact id is recorded in manifest.json to avoid recursive hashing."],
        ).to_dict(),
    )
    _write_json(
        artifact_dir / "validation/validation_summary.json",
        {
            "schema_version": ARTIFACT_VALIDATION_SCHEMA_VERSION,
            "artifact": "see-manifest",
            "profile": "runner_bundle",
            "artifact_profile_key": "runner_bundle",
            "artifact_profile_label": "Runner Bundle",
            "valid": True,
            "validation_status": "not_validated_at_write_time",
            "errors": [],
            "run_id": build.run_id,
            "artifact_id": "see-manifest",
            "verification_level": build.verification_level,
            "verification_level_key": policy_key(
                build.verification_level,
                fallback="local_artifact",
            ),
            "verification_level_label": build.verification_level,
            "replay_status": "recorded",
            "scoring_eligible": build.score.match_valid_for_scoring,
            "per_case_run_valid": build.score.match_valid_for_scoring,
            "per_case_scoring_eligible": publication_eligible,
            "proof_row_publication_eligible": publication_eligible,
            "aggregate_leaderboard_eligible": False,
            "aggregate_ineligibility_reason": "single_case_not_full_suite",
            "runner_signature_status": "pending",
        },
    )

    signing_key = _runner_artifact_signing_key()
    files = _file_entries(artifact_dir)
    unhashed_files = _unhashed_file_entries(artifact_dir)
    artifact_id = sha256_json(files)
    manifest = ArtifactManifest(
        artifact_kind="recovered_position" if build.recovery_files else "local_match",
        artifact_version=ARTIFACT_VERSION,
        artifact_id=artifact_id,
        run_id=build.run_id,
        created_at=utc_now_iso(),
        agent_version=build.agent_version,
        arena_version=build.arena_version,
        wrapper_version=build.wrapper_version,
        eval_suite_version=build.eval_suite_version,
        scoring_policy_version=build.scoring_policy_version,
        runner_version=build.runner_version,
        verification_level=build.verification_level,
        verification_level_key=policy_key(build.verification_level, fallback="local_artifact"),
        verification_level_label=build.verification_level,
        artifact_profile_key="runner_bundle",
        artifact_profile_label=policy_artifact_profile_label("runner_bundle"),
        scoring_policy_key=policy_key(build.scoring_policy_version, fallback="standard_score"),
        scoring_policy_label=policy_label(build.scoring_policy_version, fallback="Standard Score"),
        deterministic_replay={
            "version": DETERMINISTIC_REPLAY_VERSION,
            "status": "recorded",
            "source": "traces/auditor_trace.jsonl",
            "action_event_count": len(build.trace_events),
            "replay_event_count": len(build.replay_events),
            "checks": [
                "auditor_state_chain",
                "registered_arena_transition",
                "public_replay_snapshot",
            ],
        },
        match_valid_for_scoring=build.score.match_valid_for_scoring,
        invalid_reason=build.score.invalid_reason,
        per_case_run_valid=build.score.match_valid_for_scoring,
        per_case_scoring_eligible=publication_eligible,
        proof_row_publication_eligible=publication_eligible,
        aggregate_leaderboard_eligible=False,
        aggregate_ineligibility_reason="single_case_not_full_suite",
        agent_error_count_by_player=build.score.agent_error_count_by_player,
        illegal_action_count_by_player=build.score.illegal_action_count_by_player,
        fallback_action_count_by_player=build.score.fallback_action_count_by_player,
        provider_status_by_player=build.score.provider_status_by_player,
        provider_action_count_by_player=build.score.provider_action_count_by_player,
        logical_action_count_by_player=build.score.logical_action_count_by_player,
        invalid_reason_codes=build.score.invalid_reason_codes,
        integrity_status=build.score.integrity_status,
        usage_complete=build.score.usage_complete,
        cost_complete=build.score.cost_complete,
        attempt_ledger_complete=build.score.attempt_ledger_complete,
        model_identity_verified=build.score.model_identity_verified,
        scoring_safety_reason=build.score.scoring_safety_reason,
        runner_signature_status="signed" if signing_key is not None else "unsigned",
        model_identity_by_player=_model_identity_by_player(build.agent_version),
        run_metadata={
            "time_source": "system_utc",
            "artifact_writer": "eslams-core",
            **build.run_metadata,
        },
        public_exports={
            "public_manifest": "public/public_manifest.json",
            "public_result_summary": "public/public_result_summary.json",
            "public_replay_manifest": "replay/replay_manifest.json",
            "public_replay_events": "replay/replay_events.jsonl",
            "public_display_frames": "replay/display_frames.jsonl",
            "public_reasoning": "public_reasoning/reasoning.jsonl",
        },
        validation_summary_path="validation/validation_summary.json",
        files=files,
        unhashed_files=unhashed_files,
        hash_algorithm="sha256",
        signature=_manifest_signature_metadata(signed=signing_key is not None),
    )
    manifest_dict = manifest.to_dict()
    manifest_path = artifact_dir / "manifest.json"
    _write_json(manifest_path, manifest_dict)
    if signing_key is not None:
        signature_path = artifact_dir / RUNNER_SIGNATURE_PATH
        signature_path.parent.mkdir(parents=True, exist_ok=True)
        _write_json(signature_path, _runner_signature(manifest_path, manifest_dict, signing_key))



def _check_artifact_destination(path: Path, *, overwrite: bool) -> None:
    if path.is_symlink():
        raise ValueError(f"artifact destination must not be a symlink: {path}")
    if not path.exists():
        return
    if not overwrite:
        raise FileExistsError(f"artifact path already exists: {path}; pass overwrite=True")
    if path.is_dir():
        cwd = Path.cwd().resolve()
        if cwd == path or cwd.is_relative_to(path) or (path / ".git").exists():
            raise ValueError(f"refusing to replace working directory or Git checkout: {path}")
        manifest = path / "manifest.json"
        if manifest.is_symlink() or not manifest.is_file():
            raise ValueError(
                f"refusing to replace a directory without an artifact manifest: {path}"
            )
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or payload.get("artifact_version") != ARTIFACT_VERSION:
            raise ValueError(f"refusing to replace a nonartifact directory: {path}")


@contextmanager
def _staged_artifact_outputs(paths: list[Path], *, overwrite: bool) -> Iterator[Path]:
    # Lock both canonical names: directory-only and archive writers must contend.
    with ExitStack() as ownership:
        for raw in sorted(paths):
            _check_artifact_destination(raw, overwrite=overwrite)
            path = raw.resolve()
            path.parent.mkdir(parents=True, exist_ok=True)
            lock = path.with_name(f".{path.name}.eslams-output.lock")
            ownership.enter_context(output_lock(lock))
        for raw in paths:
            _check_artifact_destination(raw, overwrite=overwrite)
        with tempfile.TemporaryDirectory(
            prefix=".eslams-artifact-", dir=paths[0].resolve().parent
        ) as name:
            yield Path(name)

def _install_artifact_outputs(outputs: list[tuple[Path, Path]], *, overwrite: bool) -> None:
    # Each installed path is complete. A directory and ZIP cannot be renamed in
    # one filesystem operation; preserve old outputs to roll back a failed pair.
    backups: dict[Path, Path] = {}
    installed: list[Path] = []
    try:
        for source, destination in outputs:
            _check_artifact_destination(destination, overwrite=overwrite)
            if destination.exists():
                backup = destination.with_name(f".{destination.name}.eslams-backup-{uuid4().hex}")
                if destination.is_dir():
                    destination.rename(backup)
                else:
                    # Keep an existing archive continuously available to readers.
                    os.link(destination, backup)
                backups[destination] = backup
            if not overwrite and source.is_file():
                os.link(source, destination)
                installed.append(destination)
                source.unlink()
            else:
                os.replace(source, destination)
                installed.append(destination)
    except BaseException:
        for destination in reversed(installed):
            if destination.is_dir():
                shutil.rmtree(destination)
            else:
                destination.unlink()
        for destination, backup in backups.items():
            # If rollback itself fails, the backup stays outside the temporary
            # tree rather than being erased by its cleanup.
            os.replace(backup, destination)
            # POSIX rename is a no-op when both names already reference one inode.
            backup.unlink(missing_ok=True)
        raise
    else:
        for backup in backups.values():
            if backup.is_dir():
                shutil.rmtree(backup, ignore_errors=True)
            else:
                backup.unlink(missing_ok=True)


def _write_archive(artifact_dir: Path, archive_path: Path) -> None:
    paths = _artifact_file_paths(artifact_dir)
    if not paths:
        raise ValueError("refusing to write an empty artifact archive")
    with zipfile.ZipFile(archive_path, "x", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in paths:
            info = zipfile.ZipInfo(path.relative_to(artifact_dir).as_posix(), (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | 0o600) << 16
            with path.open("rb") as source, archive.open(info, "w") as destination:
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    destination.write(block)


def archive_artifact_path(path: Path) -> Path:
    """Return the canonical .eslams archive path for an artifact output path."""

    if path.suffix == ".eslams":
        return path
    if path.name.endswith(".eslams.d"):
        return path.with_suffix("")
    return path.with_suffix(".eslams")


def expanded_artifact_path(path: Path) -> Path:
    """Return the canonical expanded .eslams.d path for an artifact output path."""

    if path.name.endswith(".eslams.d"):
        return path
    return archive_artifact_path(path).with_suffix(".eslams.d")


@contextmanager
def open_artifact(path: Path) -> Iterator[Path]:
    """Materialize an artifact archive or directory for read-only inspection."""

    artifact_dir, cleanup = _materialize(path)
    try:
        _artifact_file_paths(artifact_dir)
        yield artifact_dir
    finally:
        if cleanup:
            shutil.rmtree(artifact_dir, ignore_errors=True)


def read_member(path: Path, member: str) -> bytes:
    """Read a member from an expanded or archived artifact."""

    with open_artifact(path) as root:
        target, error = _confine_artifact_member(root, member)
        if target is None:
            raise ValueError(error)
        return target.read_bytes()


def extract_validation_summary(path: Path) -> dict[str, Any] | None:
    return _extract_json_member(path, "validation/validation_summary.json")


def extract_provider_usage(path: Path) -> dict[str, Any]:
    rows = _extract_jsonl_member(path, "receipts/provider_receipts.jsonl")
    totals = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_input_tokens": 0,
        "reasoning_tokens": 0,
        "total_tokens": 0,
    }
    unavailable_reasons: list[str] = []
    for row in rows:
        usage = row.get("usage")
        if not isinstance(usage, dict):
            reason = row.get("usage_unavailable_reason")
            if isinstance(reason, str):
                unavailable_reasons.append(reason)
            continue
        for key in totals:
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                totals[key] += value
    return {
        "usage": totals,
        "usage_unavailable_reasons": sorted(set(unavailable_reasons)),
        "receipt_count": len(rows),
    }


def extract_public_manifest(path: Path) -> dict[str, Any] | None:
    return _extract_json_member(path, "public/public_manifest.json")


class ArtifactValidator:
    def validate(self, path: Path, *, profile: str = "runner_bundle") -> list[str]:
        return self.validate_report(path, profile=profile).errors

    def validate_report(
        self,
        path: Path,
        *,
        profile: str = "runner_bundle",
    ) -> ArtifactValidationReport:
        artifact_dir, cleanup = _materialize(path)
        try:
            try:
                _artifact_file_paths(artifact_dir)
            except ValueError as exc:
                return ArtifactValidationReport(
                    errors=[str(exc)], profile=profile, artifact=str(path),
                    signature=SignatureValidationStatus(status="not_checked"),
                    deterministic_replay=DeterministicReplayValidationStatus(status="not_checked"),
                    scoring_eligible=False, per_case_run_valid=False,
                    per_case_scoring_eligible=False, proof_row_publication_eligible=False,
                    aggregate_leaderboard_eligible=False,
                )
            normalized_profile = _normalize_validation_profile(profile, artifact_dir)
            return self._validate_dir(artifact_dir, normalized_profile, path.resolve())
        finally:
            if cleanup:
                shutil.rmtree(artifact_dir, ignore_errors=True)

    def _validate_dir(
        self,
        artifact_dir: Path,
        profile: str,
        source_path: Path,
    ) -> ArtifactValidationReport:
        errors: list[str] = []
        required_files = PROFILE_REQUIRED_FILES[profile]
        missing = sorted(rel for rel in required_files if not (artifact_dir / rel).exists())
        errors.extend(f"missing required file: {rel}" for rel in missing)
        manifest_path = artifact_dir / "manifest.json"
        if not manifest_path.exists():
            return _validation_report(
                errors=errors,
                signature=SignatureValidationStatus(status="not_checked"),
                deterministic_replay=DeterministicReplayValidationStatus(status="not_checked"),
                profile=profile,
                source_path=source_path,
                artifact_dir=artifact_dir,
            )
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return _validation_report(
                errors=[*errors, f"manifest is invalid JSON: {exc}"],
                signature=SignatureValidationStatus(status="not_checked"),
                deterministic_replay=DeterministicReplayValidationStatus(status="not_checked"),
                profile=profile,
                source_path=source_path,
                artifact_dir=artifact_dir,
            )
        if not isinstance(manifest, dict):
            return _validation_report(
                errors=[*errors, "manifest must be a JSON object"],
                signature=SignatureValidationStatus(status="not_checked"),
                deterministic_replay=DeterministicReplayValidationStatus(status="not_checked"),
                profile=profile, source_path=source_path, artifact_dir=artifact_dir,
            )
        if manifest.get("artifact_version") != ARTIFACT_VERSION:
            errors.append("manifest.artifact_version is unsupported")
        manifest_schema_version = manifest.get("manifest_schema_version")
        if (
            manifest_schema_version is not None
            and manifest_schema_version != ARTIFACT_MANIFEST_SCHEMA_VERSION
        ):
            errors.append("manifest.manifest_schema_version is unsupported")
        file_entries = manifest.get("files")
        if not isinstance(file_entries, list):
            errors.append("manifest.files must be a list")
            signature_status, signature_errors = _validate_runner_signature(
                artifact_dir,
                manifest,
                manifest_path,
            )
            errors.extend(signature_errors)
            replay_status, replay_errors = _profile_replay_validation(
                artifact_dir,
                manifest,
                profile,
            )
            errors.extend(replay_errors)
            errors.extend(
                _profile_specific_errors(artifact_dir, manifest, profile, signature_status)
            )
            errors.extend(_public_safety_errors(artifact_dir, profile))
            return _validation_report(
                errors=errors,
                signature=signature_status,
                deterministic_replay=replay_status,
                profile=profile,
                source_path=source_path,
                artifact_dir=artifact_dir,
                manifest=manifest,
            )
        errors.extend(_validate_file_table(artifact_dir, manifest, file_entries))
        recovery_present = ((artifact_dir / "recovery").exists()
                            or manifest.get("artifact_kind") == "recovered_position"
                            or manifest.get("run_metadata", {}).get("execution_mode")
                            == "unscored_recovered_position")
        if recovery_present and profile == "public_replay_package":
            errors.append("recovered positions require the separate unscored publication reader")
        if profile != "public_replay_package":
            from eslams.continuation import validate_continuation_artifact

            if recovery_present:
                from eslams.board_recovery import validate_recovered_position_artifact

                errors.extend(validate_recovered_position_artifact(artifact_dir, manifest))
                if (artifact_dir / "continuation").exists():
                    errors.append("recovery and continuation evidence are mutually exclusive")
            else:
                errors.extend(validate_continuation_artifact(artifact_dir, manifest))
        signature_status, signature_errors = _validate_runner_signature(
            artifact_dir,
            manifest,
            manifest_path,
        )
        errors.extend(signature_errors)
        replay_status, replay_errors = _profile_replay_validation(
            artifact_dir,
            manifest,
            profile,
        )
        errors.extend(replay_errors)
        errors.extend(_profile_specific_errors(artifact_dir, manifest, profile, signature_status))
        errors.extend(_public_safety_errors(artifact_dir, profile))
        recovered_position = None
        if recovery_present and not errors and replay_status.status == "verified":
            from eslams.contracts.board_recovery import validate_board_recovery_validation

            recovered_position = dict(validate_board_recovery_validation({
                "schemaVersion": "board-recovery-validation/v1", "status": "verified",
                "lineageSchemaVersion": "board-recovery-lineage/v1",
                "executionMode": "unscored_recovered_position", "scoringEligible": False,
                "officialAdmission": False, "validatorScope": "child_internal_source_replay",
                "publicationRequiresAuthoritativeSourceReread": True,
            }))
        return _validation_report(
            errors=errors,
            signature=signature_status,
            deterministic_replay=replay_status,
            profile=profile,
            source_path=source_path,
            artifact_dir=artifact_dir,
            manifest=manifest,
            recovered_position=recovered_position,
        )


def _normalize_validation_profile(profile: str, artifact_dir: Path) -> str:
    normalized = PROFILE_ALIASES.get(profile, profile).replace("-", "_")
    if normalized == "auto":
        manifest_path = artifact_dir / "manifest.json"
        if manifest_path.exists():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return "runner_bundle"
            if not isinstance(manifest, dict):
                return "runner_bundle"
            artifact_profile = manifest.get("artifact_profile")
            if isinstance(artifact_profile, str):
                candidate = PROFILE_ALIASES.get(artifact_profile, artifact_profile).replace(
                    "-",
                    "_",
                )
                if candidate in PROFILE_REQUIRED_FILES:
                    return candidate
        return "runner_bundle"
    if normalized not in PROFILE_REQUIRED_FILES:
        valid = ", ".join(sorted(VALIDATION_PROFILES))
        raise ValueError(f"validation profile must be one of: {valid}")
    return normalized


def _validate_file_table(
    artifact_dir: Path,
    manifest: dict[str, Any],
    file_entries: list[Any],
) -> list[str]:
    errors: list[str] = []
    valid_entries: list[dict[str, Any]] = []
    listed_paths: set[str] = set()
    for entry in file_entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            errors.append("manifest.files contains invalid entry")
            continue
        valid_entries.append(entry)
        if entry["path"] in listed_paths:
            errors.append(f"duplicate manifest path: {entry['path']}")
        listed_paths.add(entry["path"])
        file_path, path_error = _confine_artifact_member(artifact_dir, entry["path"])
        if path_error is not None:
            errors.append(path_error)
            continue
        if file_path is None or not file_path.is_file():
            errors.append(f"manifest file missing on disk: {entry['path']}")
            continue
        expected = entry.get("sha256")
        actual = sha256_file(file_path)
        if expected != actual:
            errors.append(f"hash mismatch for {entry['path']}")
    unhashed_paths = _validate_unhashed_file_table(artifact_dir, manifest, errors)
    actual_paths = {
        path.relative_to(artifact_dir).as_posix()
        for path in _artifact_file_paths(artifact_dir)
    }
    actual_payload_paths = {
        rel for rel in actual_paths if rel != "manifest.json" and not rel.startswith("signatures/")
    }
    for rel in sorted(actual_payload_paths - listed_paths - unhashed_paths):
        errors.append(f"unlisted artifact file: {rel}")
    expected_artifact_id = sha256_json(sorted(valid_entries, key=lambda item: item["path"]))
    if manifest.get("artifact_id") != expected_artifact_id:
        errors.append("manifest.artifact_id does not match file table")
    return errors


def _validate_unhashed_file_table(
    artifact_dir: Path,
    manifest: dict[str, Any],
    errors: list[str],
) -> set[str]:
    entries = manifest.get("unhashed_files", [])
    if entries in (None, []):
        return set()
    if not isinstance(entries, list):
        errors.append("manifest.unhashed_files must be a list")
        return set()
    paths: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            errors.append("manifest.unhashed_files contains invalid entry")
            continue
        rel = entry["path"]
        paths.add(rel)
        if rel not in UNHASHED_FILE_PATHS:
            errors.append(f"unsupported unhashed artifact file: {rel}")
        file_path, path_error = _confine_artifact_member(artifact_dir, rel)
        if path_error is not None:
            errors.append(path_error)
            continue
        if file_path is None or not file_path.is_file():
            errors.append(f"manifest unhashed file missing on disk: {rel}")
            continue
        expected = entry.get("sha256")
        if expected is not None and expected != sha256_file(file_path):
            errors.append(f"hash mismatch for unhashed file {rel}")
        expected_bytes = entry.get("bytes")
        if isinstance(expected_bytes, int) and expected_bytes != file_path.stat().st_size:
            errors.append(f"byte count mismatch for unhashed file {rel}")
    return paths


def _profile_replay_validation(
    artifact_dir: Path,
    manifest: dict[str, Any],
    profile: str,
) -> tuple[DeterministicReplayValidationStatus, list[str]]:
    if profile == "public_replay_package":
        errors: list[str] = []
        replay_rows = _read_jsonl(artifact_dir / "replay/replay_events.jsonl", errors)
        replay_count = len(replay_rows) if replay_rows is not None else None
        replay_manifest_path = artifact_dir / "replay/replay_manifest.json"
        try:
            replay_manifest = json.loads(replay_manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"replay/replay_manifest.json cannot be read: {exc}")
            replay_manifest = {}
        if isinstance(replay_manifest, dict) and replay_manifest.get("schema_version") not in {
            None,
            REPLAY_MANIFEST_SCHEMA_VERSION,
        }:
            errors.append("replay manifest schema_version is unsupported")
        return (
            DeterministicReplayValidationStatus(
                status="not_required_for_public_profile" if not errors else "invalid",
                verified=not errors,
                replay_event_count=replay_count,
            ),
            errors,
        )
    return _validate_deterministic_replay(artifact_dir, manifest)


def _profile_specific_errors(
    artifact_dir: Path,
    manifest: dict[str, Any],
    profile: str,
    signature: SignatureValidationStatus,
) -> list[str]:
    errors: list[str] = []
    if profile in {"official_bundle", "official_case"}:
        if signature.status in {"unsigned", "missing", "not_checked"}:
            errors.append("runner_signature_missing")
        elif not signature.verified or signature.algorithm != RUNNER_SIGNATURE_ALGORITHM:
            if signature.algorithm == LEGACY_RUNNER_SIGNATURE_ALGORITHM:
                errors.append("runner_signature_legacy_untrusted")
            else:
                errors.append("runner_signature_untrusted")
        if not (artifact_dir / "scores/official_result.json").exists():
            errors.append("missing required file: scores/official_result.json")
    if profile == "official_case":
        errors.extend(_official_case_integrity_errors(artifact_dir, manifest))
    if profile == "public_replay_package":
        if (artifact_dir / PROVIDER_EXCHANGES).exists():
            errors.append("public replay package contains private provider exchanges")
        artifact_profile = manifest.get("artifact_profile")
        if artifact_profile not in {None, "public_replay_package", "uploaded_replay"}:
            errors.append("public replay package has incompatible artifact_profile")
    return errors


def _official_case_integrity_errors(
    artifact_dir: Path,
    manifest: dict[str, Any],
) -> list[str]:
    errors: list[str] = []
    score_path = artifact_dir / "scores/score.json"
    try:
        score = json.loads(score_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"official_case score cannot be read: {exc}"]
    if not isinstance(score, dict):
        return ["official_case score must be a JSON object"]

    def _sum_counts(name: str) -> int | None:
        value = score.get(name)
        if not isinstance(value, dict):
            errors.append(f"official_case missing {name}")
            return None
        counts = list(value.values())
        if not all(isinstance(item, int) and not isinstance(item, bool) for item in counts):
            errors.append(f"official_case {name} must contain integer counts")
            return None
        return sum(cast(list[int], counts))

    fallback_count = _sum_counts("fallback_action_count_by_player")
    agent_error_count = _sum_counts("agent_error_count_by_player")
    if fallback_count not in {None, 0}:
        errors.append("fallback_action_present")
    if agent_error_count not in {None, 0}:
        errors.append("agent_error_present")
    if score.get("match_valid_for_scoring") is not True:
        errors.append("source_score_invalid")

    metrics_value = score.get("metrics")
    metrics = metrics_value if isinstance(metrics_value, dict) else {}
    suite_context = metrics.get("suite_context")
    case_id = suite_context.get("case_id") if isinstance(suite_context, dict) else None
    if not isinstance(case_id, str) or not case_id.strip():
        errors.append("case_id_missing")
        case_id = None
    else:
        metadata = manifest.get("run_metadata")
        if not isinstance(metadata, dict) or metadata.get("case_id") != case_id:
            errors.append("case_id_mismatch")
    evaluated_player = metrics.get("evaluated_player", "player_1")
    statuses = score.get("provider_status_by_player")
    if not isinstance(statuses, dict) or statuses.get(evaluated_player) != "provider_ok":
        errors.append("provider_status_not_ok")

    provider_actions = score.get("provider_action_count_by_player")
    logical_actions = score.get("logical_action_count_by_player")
    if (
        not isinstance(provider_actions, dict)
        or not isinstance(logical_actions, dict)
        or provider_actions.get(evaluated_player) != logical_actions.get(evaluated_player)
    ):
        errors.append("action_provenance_incomplete")
    errors.extend(
        _official_action_reconciliation_errors(
            artifact_dir,
            evaluated_player=str(evaluated_player),
            case_id=case_id,
            expected_logical_actions=(
                logical_actions.get(evaluated_player) if isinstance(logical_actions, dict) else None
            ),
        )
    )

    if score.get("usage_complete") is not True:
        errors.append("usage_incomplete")
    if score.get("cost_complete") is not True:
        errors.append("cost_incomplete")
    if score.get("attempt_ledger_complete") is not True:
        errors.append("attempt_reconciliation_failed")
    if score.get("model_identity_verified") is not True:
        errors.append("model_route_mismatch")
    if manifest.get("integrity_status") != "valid":
        errors.append("integrity_status_not_valid")
    return list(dict.fromkeys(errors))


def _official_action_reconciliation_errors(
    artifact_dir: Path,
    *,
    evaluated_player: str,
    case_id: str | None,
    expected_logical_actions: Any,
) -> list[str]:
    read_errors: list[str] = []
    trace_rows = _read_jsonl(artifact_dir / "traces/public_trace.jsonl", read_errors)
    replay_rows = _read_jsonl(artifact_dir / "replay/replay_events.jsonl", read_errors)
    receipt_rows = _read_jsonl(
        artifact_dir / "receipts/provider_receipts.jsonl",
        read_errors,
    )
    if read_errors or trace_rows is None or replay_rows is None or receipt_rows is None:
        return ["action_provenance_incomplete", "attempt_reconciliation_failed"]

    provider_traces = [
        row
        for row in trace_rows
        if row.get("seat") == evaluated_player and row.get("action_provenance") == "provider_action"
    ]
    provider_replays = [
        row
        for row in replay_rows
        if row.get("seat") == evaluated_player and row.get("action_provenance") == "provider_action"
    ]
    provenance_invalid = (
        not isinstance(expected_logical_actions, int)
        or isinstance(expected_logical_actions, bool)
        or len(provider_traces) != expected_logical_actions
        or len(provider_replays) != expected_logical_actions
    )
    ledger_invalid = False
    case_invalid = False
    case_id_mismatch = False

    receipts_by_event: dict[str, dict[str, Any]] = {}
    for receipt in receipt_rows:
        if provider_receipt_validation_errors(receipt):
            ledger_invalid = True
            provenance_invalid = True
        event_id = receipt.get("event_id")
        if not isinstance(event_id, str) or not event_id or event_id in receipts_by_event:
            ledger_invalid = True
            continue
        receipts_by_event[event_id] = receipt
        if case_id is not None and receipt.get("case_id") != case_id:
            ledger_invalid = True
            case_id_mismatch = True

    referenced_event_ids: list[str] = []
    trace_join_keys: list[tuple[str, str]] = []
    for trace in provider_traces:
        event_id = trace.get("successful_attempt_event_id")
        logical_action_id = trace.get("logical_action_id")
        if not isinstance(event_id, str) or not isinstance(logical_action_id, str):
            provenance_invalid = True
            continue
        referenced_event_ids.append(event_id)
        trace_join_keys.append((logical_action_id, event_id))
        joined_receipt = receipts_by_event.get(event_id)
        if (
            joined_receipt is None
            or joined_receipt.get("logical_action_id") != logical_action_id
            or (joined_receipt.get("seat_id") or joined_receipt.get("active_player"))
            != evaluated_player
            or joined_receipt.get("outcome") != "ok"
            or joined_receipt.get("status") != "completed"
            or joined_receipt.get("action_applied") is not True
        ):
            provenance_invalid = True
        if (
            joined_receipt is not None and case_id is not None
            and joined_receipt.get("case_valid_for_scoring") is not True
        ):
            case_invalid = True

    if len(referenced_event_ids) != len(set(referenced_event_ids)):
        provenance_invalid = True
        ledger_invalid = True

    replay_join_keys = [
        (row.get("logical_action_id"), row.get("successful_attempt_event_id"))
        for row in provider_replays
    ]
    if Counter(trace_join_keys) != Counter(replay_join_keys):
        provenance_invalid = True

    applied_success_event_ids = {
        event_id
        for event_id, receipt in receipts_by_event.items()
        if (receipt.get("seat_id") or receipt.get("active_player")) == evaluated_player
        and receipt.get("outcome") == "ok"
        and receipt.get("action_applied") is True
    }
    if applied_success_event_ids != set(referenced_event_ids):
        provenance_invalid = True
        ledger_invalid = True

    errors: list[str] = []
    if provenance_invalid:
        errors.append("action_provenance_incomplete")
    if ledger_invalid:
        errors.append("attempt_reconciliation_failed")
    if case_invalid:
        errors.append("case_scoring_ineligible")
    if case_id_mismatch:
        errors.append("case_id_mismatch")
    return errors


def _public_safety_errors(artifact_dir: Path, profile: str) -> list[str]:
    errors: list[str] = []
    candidates = [
        "replay/replay_events.jsonl",
        "replay/replay_manifest.json",
        "replay/display_frames.jsonl",
        "public/public_manifest.json",
        "public/public_result_summary.json",
        "public_reasoning/reasoning.jsonl",
    ]
    if profile == "public_replay_package":
        candidates.append("manifest.json")
    for rel in candidates:
        path = artifact_dir / rel
        if not path.exists():
            continue
        if path.suffix == ".jsonl":
            rows = _read_public_jsonl(path)
            for row_index, row in enumerate(rows):
                for issue in scan_public_payload(row, root=f"{rel}[{row_index}]"):
                    errors.append(f"unsafe public payload key in {rel}: {issue.path} ({issue.key})")
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"{rel} is invalid JSON: {exc}")
            continue
        for issue in scan_public_payload(payload, root=rel):
            errors.append(f"unsafe public payload key in {rel}: {issue.path} ({issue.key})")
    return errors


def _read_public_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            rows.append({"invalid_json_line": line_number})
            continue
        if isinstance(value, dict):
            rows.append(value)
    return rows


def _extract_json_member(path: Path, member: str) -> dict[str, Any] | None:
    try:
        payload = json.loads(read_member(path, member).decode("utf-8"))
    except (OSError, KeyError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _extract_jsonl_member(path: Path, member: str) -> list[dict[str, Any]]:
    try:
        lines = read_member(path, member).decode("utf-8").splitlines()
    except (OSError, KeyError):
        return []
    rows: list[dict[str, Any]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            rows.append(value)
    return rows


def _validation_report(
    *,
    errors: list[str],
    signature: SignatureValidationStatus,
    deterministic_replay: DeterministicReplayValidationStatus,
    profile: str,
    source_path: Path,
    artifact_dir: Path,
    manifest: dict[str, Any] | None = None,
    recovered_position: dict[str, Any] | None = None,
) -> ArtifactValidationReport:
    level = _optional_manifest_str(manifest, "verification_level")
    level_key = _optional_manifest_str(manifest, "verification_level_key")
    level_label = _optional_manifest_str(manifest, "verification_level_label")
    privileged = any(
        "official" in "".join(char for char in value.lower() if char.isalnum())
        or "grandslam" in "".join(char for char in value.lower() if char.isalnum())
        for value in (level, level_key, level_label) if value
    )
    if privileged and (errors or not signature.verified):
        level, level_key, level_label = "Untrusted", "untrusted", "Untrusted"
    return ArtifactValidationReport(
        errors=errors,
        recovered_position=recovered_position,
        signature=signature,
        deterministic_replay=deterministic_replay,
        profile=profile,
        artifact=str(source_path),
        artifact_id=_optional_manifest_str(manifest, "artifact_id"),
        run_id=_optional_manifest_str(manifest, "run_id"),
        verification_level=level,
        scoring_eligible=(
            False
            if errors
            else _optional_manifest_bool(manifest, "match_valid_for_scoring")
        ),
        archive_sha256=_artifact_source_hash(source_path, artifact_dir),
        artifact_size_bytes=_artifact_source_size(source_path, artifact_dir),
        verification_level_key=level_key,
        verification_level_label=level_label,
        artifact_profile_key=_optional_manifest_str(manifest, "artifact_profile_key") or profile,
        artifact_profile_label=_optional_manifest_str(manifest, "artifact_profile_label")
        or policy_artifact_profile_label(profile),
        per_case_run_valid=(
            False if errors else _optional_manifest_bool(manifest, "per_case_run_valid")
        ),
        per_case_scoring_eligible=False if errors else _optional_manifest_bool(
            manifest,
            "per_case_scoring_eligible",
        ),
        proof_row_publication_eligible=False if errors else _optional_manifest_bool(
            manifest,
            "proof_row_publication_eligible",
        ),
        aggregate_leaderboard_eligible=False if errors else _optional_manifest_bool(
            manifest,
            "aggregate_leaderboard_eligible",
        ),
        aggregate_ineligibility_reason=_optional_manifest_str(
            manifest,
            "aggregate_ineligibility_reason",
        ),
    )


def _optional_manifest_str(manifest: dict[str, Any] | None, key: str) -> str | None:
    if manifest is None:
        return None
    value = manifest.get(key)
    return value if isinstance(value, str) else None


def _optional_manifest_bool(manifest: dict[str, Any] | None, key: str) -> bool | None:
    if manifest is None:
        return None
    value = manifest.get(key)
    return value if isinstance(value, bool) else None


def _artifact_source_hash(source_path: Path, artifact_dir: Path) -> str | None:
    if source_path.is_file():
        return sha256_file(source_path)
    if artifact_dir.is_dir():
        return sha256_json(_file_entries(artifact_dir))
    return None


def _artifact_source_size(source_path: Path, artifact_dir: Path) -> int | None:
    if source_path.is_file():
        return source_path.stat().st_size
    if artifact_dir.is_dir():
        return sum(path.stat().st_size for path in _artifact_file_paths(artifact_dir))
    return None


def _write_text(path: Path, text: str) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_text(path, canonical_json(payload) + "\n")


def _write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_text(path, "".join(canonical_json(row) + "\n" for row in rows))


def _canonical_hashed_payload(payload: Any) -> Any:
    if isinstance(payload, dict):
        return {
            key: _canonical_hashed_payload(value)
            for key, value in payload.items()
            if key not in HASH_EXCLUDED_TIMING_KEYS
        }
    if isinstance(payload, list):
        return [_canonical_hashed_payload(item) for item in payload]
    return payload


def _canonical_score_summary(score: ScoreSummary) -> dict[str, Any]:
    return cast(dict[str, Any], _canonical_hashed_payload(score.to_dict()))


def _timings_sidecar(build: ArtifactBuildInput) -> dict[str, Any]:
    return {
        "schema_version": "eslams.timings.v1",
        "run_id": build.run_id,
        "score_metrics": {
            "elapsed_ms": build.score.metrics.get("elapsed_ms"),
        },
        "trace_events": [
            {
                "event_id": event.event_id,
                "turn_id": event.turn_id,
                "event_type": event.event_type,
                "created_at": event.created_at,
                "latency_ms": event.public.get("latency_ms"),
            }
            for event in build.trace_events
        ],
        "agent_io": [
            {
                "turn_id": row.get("turn_id"),
                "agent_id": row.get("agent_id"),
                "latency_ms": row.get("latency_ms"),
            }
            for row in build.agent_io
        ],
        "provider_receipts": [
            {
                "turn_id": row.get("turn_id"),
                "active_player": row.get("active_player"),
                "latency_ms": row.get("latency_ms"),
            }
            for row in build.provider_receipts
        ],
    }


def _arena_id_from_version(arena_version: str) -> str:
    return arena_version.split(":", 1)[0] if ":" in arena_version else arena_version


def _model_identity_by_player(agent_version: str) -> dict[str, dict[str, str]]:
    identities: dict[str, dict[str, str]] = {}
    for item in agent_version.split(";"):
        parts = item.split(":")
        if len(parts) < 3:
            continue
        player_id = parts[0]
        identities[player_id] = {
            "agent_id": parts[1],
            "agent_version": ":".join(parts[2:]),
        }
    return identities


def _public_replay_manifest(build: ArtifactBuildInput, arena_id: str) -> dict[str, Any]:
    event_count = len(build.replay_events)
    move_frame_count = sum(1 for event in build.replay_events if event.action is not None)
    state_frame_count = sum(1 for event in build.replay_events if event.public_state)
    visible_frame_count = sum(1 for event in build.replay_events if event.visibility == "public")
    setup_only = move_frame_count == 0
    timeline_completeness = "setup_only" if setup_only else "playable"
    reasoning_count = sum(1 for event in build.replay_events if event.public_reasoning_ref)
    participants = [
        ReplayParticipant(
            player_id=player_id,
            seat=player_id,
            label=player_id.replace("_", " ").title(),
            model_identity=({} if build.score.metrics.get("execution_mode")
                            == "unscored_recovered_position" else
                            _model_identity_by_player(build.agent_version).get(player_id, {})),
        )
        for player_id in sorted(build.score.scores_by_player)
    ]
    return PublicReplayManifest(
        replay_id=f"{build.run_id}:public-replay",
        run_id=build.run_id,
        arena_id=arena_id,
        variant_id="default",
        event_count=event_count,
        visible_frame_count=visible_frame_count,
        state_frame_count=state_frame_count,
        move_frame_count=move_frame_count,
        setup_only=setup_only,
        timeline_completeness=timeline_completeness,
        renderer_kind="eslams-html-v1",
        render_hints_version="render-hints-v1",
        public_state_shape_version="public-state-v1",
        has_public_state=state_frame_count > 0,
        state_hash_valid=True,
        participants=participants,
        showcase_ready=not setup_only and visible_frame_count >= 2,
        minimum_autoplay_frames=2,
        autoplay_ready=not setup_only and visible_frame_count >= 2,
        reasoning_frame_coverage=(reasoning_count / move_frame_count if move_frame_count else 0.0),
    ).to_dict()


def _public_reasoning_rows(replay_events: list[ReplayEvent]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for event in replay_events:
        if event.action is None:
            continue
        rows.append(
            PublicReasoningRow(
                turn=event.turn_id,
                seat=event.seat,
                actor_player=event.actor_player,
                action=event.action,
                state_hash_before=event.state_hash_before,
                state_hash_after=event.state_hash_after,
                public_explanation=None,
                source_event_id=event.event_id,
            ).to_dict()
        )
    return rows


def _public_result_summary(score: ScoreSummary, arena_id: str) -> PublicResultSummary:
    reason = None
    if score.outcome and isinstance(score.outcome.get("reason"), str):
        reason = cast(str, score.outcome["reason"])
    publication_eligible = _case_publication_eligible(score)
    if score.match_valid_for_scoring:
        winner = score.winner
        outcome = score.outcome
        public_score: dict[str, Any] = {
            "primary_score": score.primary_score,
            "scores_by_player": score.scores_by_player,
            "scoring_status": "scored",
        }
    else:
        # The run is recorded but excluded from scoring. Do not let the
        # spectator-facing fields claim a winner or a score; keep the raw board
        # result explicitly labelled, plus the counts that explain the exclusion.
        winner = None
        outcome = (
            {**score.outcome, "winner": None, "board_winner": score.outcome.get("winner")}
            if score.outcome
            else score.outcome
        )
        public_score = {
            "primary_score": None,
            "scores_by_player": None,
            "scoring_status": "excluded_invalid_run",
            "board_scores_by_player": score.scores_by_player,
            "invalid_reason_codes": score.invalid_reason_codes,
            "fallback_action_count_by_player": score.fallback_action_count_by_player,
            "agent_error_count_by_player": score.agent_error_count_by_player,
            "illegal_action_count_by_player": score.illegal_action_count_by_player,
        }
    if score.metrics.get("execution_mode") == "unscored_recovered_position":
        public_score.update({
            "execution_mode": "unscored_recovered_position",
            "execution_label": "Recovered position; historical model routing unverified",
            "reconstructed_turns": score.metrics.get("reconstructed_turns"),
            "incremental_turns": score.metrics.get("incremental_turns"),
            "accounting_scope": "incremental_only",
            "historical_spend": "unknown",
        })
    if score.metrics.get("continuation"):
        public_score.update({
            "execution_label": "continued",
            "reconstructed_turns": score.metrics.get("reconstructed_turns"),
            "incremental_turns": score.metrics.get("incremental_turns"),
            "accounting_scope": "incremental_only",
        })
    return PublicResultSummary(
        run_id=score.run_id,
        arena_id=arena_id,
        winner=winner,
        outcome=outcome,
        score=public_score,
        reason=reason,
        valid_for_scoring=score.match_valid_for_scoring,
        scoring_safety_reason=score.scoring_safety_reason,
        per_case_run_valid=score.match_valid_for_scoring,
        per_case_scoring_eligible=publication_eligible,
        proof_row_publication_eligible=publication_eligible,
        aggregate_leaderboard_eligible=False,
        aggregate_ineligibility_reason="single_case_not_full_suite",
    )


def public_result_summary_for_score(score: ScoreSummary, arena_id: str) -> dict[str, Any]:
    """The public result projection, as written to public/public_result_summary.json.

    CLI output and the replay viewer derive their winner display from this
    projection so they can never disagree with the published summary.
    """
    return _public_result_summary(score, arena_id).to_dict()


def _official_result_summary(score: ScoreSummary, arena_id: str) -> dict[str, Any]:
    public_summary = _public_result_summary(score, arena_id).to_dict()
    publication_eligible = _case_publication_eligible(score)
    return {
        **public_summary,
        "schema_version": OFFICIAL_RESULT_SCHEMA_VERSION,
        "case_counts": {
            "completed": 1,
            "failed": 0 if score.match_valid_for_scoring else 1,
            "non_scoring": 0 if publication_eligible else 1,
        },
        "aggregate_usage": score.aggregate_usage,
        "aggregate_cost": score.aggregate_cost,
        "integrity": {
            "schemaVersion": "eslams.run-integrity.v2",
            "integrityStatus": score.integrity_status,
            "validForScoring": score.match_valid_for_scoring,
            "invalidReasonCodes": score.invalid_reason_codes,
            "agentErrorCountByPlayer": score.agent_error_count_by_player,
            "fallbackActionCountByPlayer": score.fallback_action_count_by_player,
            "illegalActionCountByPlayer": score.illegal_action_count_by_player,
            "providerStatusByPlayer": score.provider_status_by_player,
            "providerActionCountByPlayer": score.provider_action_count_by_player,
            "logicalActionCountByPlayer": score.logical_action_count_by_player,
            "usageComplete": score.usage_complete,
            "costComplete": score.cost_complete,
            "modelIdentityVerified": score.model_identity_verified,
            "attemptLedgerComplete": score.attempt_ledger_complete,
        },
        "proof_counts": {
            "artifact": 1,
            "public_replay": 1,
            "provider_receipt": score.aggregate_usage.get("receiptCount", 0),
        },
        "runner_signature_status": "pending",
        "audit_links": [],
    }


def _case_publication_eligible(score: ScoreSummary) -> bool:
    """Return the fail-closed eligibility claim for proof/publication surfaces."""

    context = score.metrics.get("suite_context")
    case_id = context.get("case_id") if isinstance(context, dict) else None
    return bool(
        not score.metrics.get("continuation")
        and score.metrics.get("execution_mode") != "unscored_recovered_position"
        and isinstance(case_id, str) and case_id.strip()
        and score.match_valid_for_scoring
        and score.integrity_status == "valid"
        and score.usage_complete
        and score.cost_complete
        and score.attempt_ledger_complete
        and score.model_identity_verified
    )


def _validate_deterministic_replay(
    artifact_dir: Path,
    manifest: dict[str, Any],
) -> tuple[DeterministicReplayValidationStatus, list[str]]:
    errors: list[str] = []
    deterministic_metadata_value = manifest.get("deterministic_replay")
    deterministic_metadata = (
        deterministic_metadata_value if isinstance(deterministic_metadata_value, dict) else None
    )
    required = (
        deterministic_metadata is not None and deterministic_metadata.get("status") == "recorded"
    )
    if (
        deterministic_metadata is not None
        and required
        and deterministic_metadata.get("version") != DETERMINISTIC_REPLAY_VERSION
    ):
        errors.append("deterministic replay version is unsupported")

    auditor_rows = _read_jsonl(artifact_dir / "traces/auditor_trace.jsonl", errors)
    replay_rows = _read_jsonl(artifact_dir / "replay/replay_events.jsonl", errors)
    if auditor_rows is None or replay_rows is None:
        return (
            DeterministicReplayValidationStatus(status="invalid"),
            errors,
        )

    transition_rows = [
        row for row in auditor_rows if row.get("event_type") in {"action", "forfeit"}
    ]
    has_state_snapshots = all(
        isinstance(row.get("state_before"), dict) and isinstance(row.get("state_after"), dict)
        for row in transition_rows
    )
    if not transition_rows and not required:
        return (
            DeterministicReplayValidationStatus(
                status="not_recorded",
                action_event_count=0,
                replay_event_count=len(replay_rows),
            ),
            errors,
        )
    if not has_state_snapshots:
        if required:
            errors.append("deterministic replay audit is missing auditor state snapshots")
            return (
                DeterministicReplayValidationStatus(
                    status="invalid",
                    action_event_count=len(transition_rows),
                    replay_event_count=len(replay_rows),
                ),
                errors,
            )
        return (
            DeterministicReplayValidationStatus(
                status="not_recorded",
                action_event_count=len(transition_rows),
                replay_event_count=len(replay_rows),
            ),
            errors,
        )

    arena_id = _artifact_arena_id(artifact_dir, manifest, errors)
    if arena_id is None:
        return (
            DeterministicReplayValidationStatus(
                status="invalid",
                action_event_count=len(transition_rows),
                replay_event_count=len(replay_rows),
            ),
            errors,
        )

    from eslams.arenas import registry

    try:
        arena = registry.create(arena_id)
    except KeyError as exc:
        errors.append(f"deterministic replay arena is unavailable: {exc}")
        return (
            DeterministicReplayValidationStatus(
                status="invalid",
                arena_id=arena_id,
                action_event_count=len(transition_rows),
                replay_event_count=len(replay_rows),
            ),
            errors,
        )

    _validate_deterministic_replay_counts(
        deterministic_metadata,
        transition_rows,
        replay_rows,
        errors,
    )
    if len(replay_rows) != len(transition_rows) + 1:
        errors.append("deterministic replay event count does not match action trace length")
    _validate_score_terminal_matches_last_replay(artifact_dir, manifest, replay_rows, errors)

    previous_state = None
    for index, row in enumerate(transition_rows):
        state_before = _arena_state_from_payload(
            row.get("state_before"),
            f"auditor trace event {index} state_before",
            errors,
        )
        state_after = _arena_state_from_payload(
            row.get("state_after"),
            f"auditor trace event {index} state_after",
            errors,
        )
        if state_before is None or state_after is None:
            continue

        if previous_state is not None and state_before.state_hash != previous_state.state_hash:
            errors.append(f"auditor trace event {index} state_before does not continue prior state")
        if not _canonical_equal(row.get("turn_id"), state_before.turn):
            errors.append(f"auditor trace event {index} turn_id does not match state_before")
        if row.get("active_player") != state_before.active_player:
            errors.append(f"auditor trace event {index} active_player does not match state_before")
        if row.get("state_hash_before") != state_before.state_hash:
            errors.append(
                f"auditor trace event {index} state_hash_before does not match state_before"
            )
        if row.get("state_hash_after") != state_after.state_hash:
            errors.append(
                f"auditor trace event {index} state_hash_after does not match state_after"
            )

        _compare_replay_snapshot(replay_rows, index, state_before, errors)
        if row.get("event_type") == "forfeit":
            if not state_after.terminal:
                errors.append(f"auditor trace event {index} forfeit state_after is not terminal")
            if (
                not isinstance(state_after.outcome, dict)
                or state_after.outcome.get("reason") != "forfeit"
            ):
                errors.append(
                    f"auditor trace event {index} forfeit state_after has no forfeit outcome"
                )
            _compare_replay_snapshot(replay_rows, index + 1, state_after, errors)
            previous_state = state_after
            continue

        recorded_action = row.get("action")
        action = _resolve_recorded_action(
            legal_actions=arena.legal_actions_for(state_before, state_before.active_player),
            recorded_action=recorded_action,
        )
        if not arena.is_legal(state_before, state_before.active_player, action):
            errors.append(f"auditor trace event {index} action is not legal for state_before")
            previous_state = state_after
            continue
        try:
            computed_state = arena.apply_action(state_before, state_before.active_player, action)
        except Exception as exc:  # pragma: no cover - defensive validation path
            errors.append(f"auditor trace event {index} action replay failed: {exc}")
            previous_state = state_after
            continue

        if index + 1 < len(replay_rows) and not _canonical_equal(
            replay_rows[index + 1].get("action"), arena.public_action(computed_state, action)
        ):
            errors.append(f"replay event {index + 1} action does not match public action")
        if computed_state.state_hash != state_after.state_hash:
            errors.append(f"auditor trace event {index} state_after does not match replayed action")
        if not _canonical_equal(computed_state.to_dict(), state_after.to_dict()):
            errors.append(
                f"auditor trace event {index} state_after payload does not match replayed action"
            )
        _compare_replay_snapshot(replay_rows, index + 1, computed_state, errors)
        previous_state = state_after

    status = "verified" if not errors else "invalid"
    return (
        DeterministicReplayValidationStatus(
            status=status,
            verified=not errors,
            arena_id=arena_id,
            action_event_count=len(transition_rows),
            replay_event_count=len(replay_rows),
        ),
        errors,
    )


def _read_jsonl(path: Path, errors: list[str]) -> list[dict[str, Any]] | None:
    rows: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        errors.append(f"{path.relative_to(path.parents[2]).as_posix()} cannot be read: {exc}")
        return None
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"{path.name} line {line_number} is invalid JSON: {exc}")
            return None
        if not isinstance(row, dict):
            errors.append(f"{path.name} line {line_number} must be a JSON object")
            return None
        rows.append(row)
    return rows


def _artifact_arena_id(
    artifact_dir: Path,
    manifest: dict[str, Any],
    errors: list[str],
) -> str | None:
    score_path = artifact_dir / "scores/score.json"
    try:
        score = json.loads(score_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"scores/score.json cannot be read for deterministic replay: {exc}")
        return None
    if isinstance(score, dict) and isinstance(score.get("arena_id"), str):
        return cast(str, score["arena_id"])
    arena_version = manifest.get("arena_version")
    if isinstance(arena_version, str) and ":" in arena_version:
        return arena_version.split(":", 1)[0]
    errors.append("deterministic replay arena_id is missing")
    return None


def _validate_score_terminal_matches_last_replay(
    artifact_dir: Path,
    manifest: dict[str, Any],
    replay_rows: list[dict[str, Any]],
    errors: list[str],
) -> None:
    if not replay_rows:
        errors.append("deterministic replay has no replay events")
        return
    score_path = artifact_dir / "scores/score.json"
    try:
        score = json.loads(score_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"scores/score.json cannot be read for terminal replay check: {exc}")
        return
    if not isinstance(score, dict):
        errors.append("scores/score.json must be a JSON object for terminal replay check")
        return
    score_outcome = score.get("outcome")
    last_replay = replay_rows[-1]
    replay_outcome = last_replay.get("outcome")
    if last_replay.get("terminal") is not True and (
        score.get("match_valid_for_scoring") is True
        or any(manifest.get(key) is True for key in (
            "match_valid_for_scoring", "per_case_scoring_eligible",
            "proof_row_publication_eligible", "aggregate_leaderboard_eligible",
        ))
    ):
        errors.append("nonterminal replay cannot be eligible for scoring or publication")
    _validate_terminal_score_fields(artifact_dir, score, last_replay, errors)
    if score_outcome is None:
        if last_replay.get("terminal") and replay_outcome is not None:
            errors.append("last replay terminal outcome does not match score.json")
        return
    if last_replay.get("terminal") is not True:
        errors.append("score.json has terminal outcome but last replay event is not terminal")
    if not _canonical_equal(score_outcome, replay_outcome):
        errors.append("score.json terminal outcome does not match last replay event")


def _validate_terminal_score_fields(
    root: Path, score: dict[str, Any], replay: dict[str, Any], errors: list[str]
) -> None:
    outcome = replay.get("outcome")
    winner = outcome.get("winner") if isinstance(outcome, dict) else None
    scores = replay.get("scores")
    if not isinstance(scores, dict):
        errors.append("last replay event is missing scores")
        return
    primary = scores.get("player_1", 0.0)
    if type(primary) not in (float, int):
        errors.append("last replay event has invalid primary score")
        return
    if "winner" not in score or not _canonical_equal(score["winner"], winner):
        errors.append("score.json winner does not match terminal outcome")
    if not _canonical_equal(score.get("scores_by_player"), scores):
        errors.append("score.json scores_by_player does not match last replay event")
    if type(score.get("primary_score")) not in (float, int) or score["primary_score"] != primary:
        errors.append("score.json primary_score does not match last replay event")

    # A non-scoring run exposes the board result separately and cannot declare a win.
    valid = score.get("match_valid_for_scoring") is True
    for member in ("scores/official_result.json", "public/public_result_summary.json"):
        path = root / member
        if not path.exists():
            continue
        try:
            summary = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError, RecursionError):
            errors.append(f"{member} cannot be read for terminal replay check")
            continue
        if not isinstance(summary, dict) or not isinstance(summary.get("score"), dict):
            errors.append(f"{member} must include a score object")
            continue
        if summary.get("valid_for_scoring") is not valid:
            errors.append(f"{member} valid_for_scoring differs from score.json")
        if "winner" not in summary or not _canonical_equal(
            summary["winner"], winner if valid else None
        ):
            errors.append(f"{member} winner does not match terminal outcome")
        expected_outcome = outcome
        if not valid and isinstance(outcome, dict) and outcome:
            expected_outcome = {**outcome, "winner": None, "board_winner": winner}
        if not _canonical_equal(summary.get("outcome"), expected_outcome):
            errors.append(f"{member} outcome does not match terminal outcome")
        expected = {
            "scores_by_player": scores if valid else None,
            "primary_score": score.get("primary_score") if valid else None,
        }
        if not valid:
            expected["board_scores_by_player"] = scores
        for key, value in expected.items():
            if key not in summary["score"] or not _canonical_equal(summary["score"][key], value):
                errors.append(f"{member} {key} does not match the recorded score")


def _validate_deterministic_replay_counts(
    deterministic_metadata: Any,
    action_rows: list[dict[str, Any]],
    replay_rows: list[dict[str, Any]],
    errors: list[str],
) -> None:
    if not isinstance(deterministic_metadata, dict):
        return
    action_count = deterministic_metadata.get("action_event_count")
    replay_count = deterministic_metadata.get("replay_event_count")
    if type(action_count) is not int or action_count != len(action_rows):
        errors.append("deterministic replay action_event_count does not match auditor trace")
    if type(replay_count) is not int or replay_count != len(replay_rows):
        errors.append("deterministic replay replay_event_count does not match replay trace")


def _arena_state_from_payload(
    payload: Any,
    context: str,
    errors: list[str],
) -> Any | None:
    if not isinstance(payload, dict):
        errors.append(f"{context} must be a JSON object")
        return None
    if type(payload.get("turn")) is not int:
        errors.append(f"{context} turn must be an integer")
        return None
    try:
        from eslams.state import ArenaState

        return ArenaState(
            state_id=payload["state_id"],
            turn=payload["turn"],
            active_player=payload["active_player"],
            public_state=payload["public_state"],
            private_state_by_player=payload["private_state_by_player"],
            legal_actions_by_player=payload["legal_actions_by_player"],
            scores=payload["scores"],
            terminal=payload["terminal"],
            outcome=payload["outcome"],
            rng_commitment=payload["rng_commitment"],
            render_hints=payload["render_hints"],
            metadata=payload.get("metadata", {}),
            state_hash=payload.get("state_hash"),
        )
    except KeyError as exc:
        errors.append(f"{context} is missing field {exc}")
    except (TypeError, ValueError) as exc:
        errors.append(f"{context} is invalid: {exc}")
    return None


def _resolve_recorded_action(*, legal_actions: list[Any], recorded_action: Any) -> Any:
    for action in legal_actions:
        if _canonical_equal(action, recorded_action):
            return action
    return recorded_action


def _canonical_equal(left: Any, right: Any) -> bool:
    return canonical_json(left) == canonical_json(right)


def _compare_replay_snapshot(
    replay_rows: list[dict[str, Any]],
    index: int,
    state: Any,
    errors: list[str],
) -> None:
    if index >= len(replay_rows):
        errors.append(f"replay event {index} is missing")
        return
    replay = replay_rows[index]
    expected = {
        "state_hash": state.state_hash,
        "active_player": state.active_player,
        "public_state": state.public_state,
        "scores": state.scores,
        "terminal": state.terminal,
        "outcome": state.outcome,
        "render_hints": state.render_hints,
    }
    for key, value in expected.items():
        if not _canonical_equal(replay.get(key), value):
            errors.append(f"replay event {index} {key} does not match deterministic state")
    if not _canonical_equal(replay.get("turn_id"), state.turn):
        errors.append(f"replay event {index} turn_id does not match deterministic state")


def _artifact_file_paths(artifact_dir: Path) -> list[Path]:
    """Fail closed on traversal/stat errors, links and nonregular members."""
    if not stat.S_ISDIR(artifact_dir.lstat().st_mode):
        raise ValueError("artifact root must be a real directory")
    paths: list[Path] = []

    def raise_on_walk_error(error: OSError) -> None:
        raise error

    for root, directories, filenames in os.walk(
        artifact_dir, onerror=raise_on_walk_error, followlinks=False
    ):
        for name in directories:
            path = Path(root) / name
            if not stat.S_ISDIR(path.lstat().st_mode):
                raise ValueError(f"artifact directory must not be a symlink: {path}")
        for name in filenames:
            path = Path(root) / name
            if not stat.S_ISREG(path.lstat().st_mode):
                raise ValueError(f"artifact member must be a regular file: {path}")
            paths.append(path)
    return sorted(paths)


def _file_entries(artifact_dir: Path) -> list[dict[str, Any]]:
    entries = []
    for path in _artifact_file_paths(artifact_dir):
        rel = path.relative_to(artifact_dir).as_posix()
        if rel == "manifest.json" or rel.startswith("signatures/") or rel in UNHASHED_FILE_PATHS:
            continue
        entries.append({"path": rel, "sha256": sha256_file(path), "bytes": path.stat().st_size})
    return sorted(entries, key=lambda item: item["path"])


def _unhashed_file_entries(artifact_dir: Path) -> list[dict[str, Any]]:
    entries = []
    for rel in sorted(UNHASHED_FILE_PATHS):
        path = artifact_dir / rel
        if path.is_file():
            entries.append({"path": rel, "sha256": sha256_file(path), "bytes": path.stat().st_size})
    return entries


def _manifest_signature_metadata(*, signed: bool) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "level": "Runner Signed" if signed else "Unsigned Local",
        "status": "signed" if signed else "unsigned",
        "covers": ["manifest_sha256", "artifact_id", "artifact_version", "run_id"],
    }
    if signed:
        metadata["algorithm"] = RUNNER_SIGNATURE_ALGORITHM
        metadata["signature_path"] = RUNNER_SIGNATURE_PATH
    return metadata


def _runner_signature(
    manifest_path: Path,
    manifest: dict[str, Any],
    signing_key: Ed25519PrivateKey,
) -> dict[str, Any]:
    signed_at = utc_now_iso()
    key_id = _runner_artifact_signing_key_id()
    signed_payload = _signature_payload(
        manifest=manifest,
        manifest_sha256=sha256_file(manifest_path),
        signed_at=signed_at,
        key_id=key_id,
    )
    return {
        "signature_version": RUNNER_SIGNATURE_VERSION,
        "status": "signed",
        "algorithm": RUNNER_SIGNATURE_ALGORITHM,
        "key_id": key_id,
        "signed_at": signed_at,
        "signed_payload": signed_payload,
        "signature": _ed25519_signature(signing_key, signed_payload),
    }


def _signature_payload(
    *,
    manifest: dict[str, Any],
    manifest_sha256: str,
    signed_at: str,
    key_id: str,
    signature_version: str = RUNNER_SIGNATURE_VERSION,
    algorithm: str = RUNNER_SIGNATURE_ALGORITHM,
) -> dict[str, Any]:
    return {
        "signature_version": signature_version,
        "algorithm": algorithm,
        "key_id": key_id,
        "signed_at": signed_at,
        "artifact_version": manifest.get("artifact_version"),
        "artifact_id": manifest.get("artifact_id"),
        "run_id": manifest.get("run_id"),
        "manifest_sha256": manifest_sha256,
    }


def validate_artifact_signing_configuration() -> None:
    """Reject malformed signing configuration before agent/provider work."""
    _runner_artifact_signing_key()


def _runner_artifact_signing_key_id() -> str:
    key_id = os.environ.get(RUNNER_ARTIFACT_SIGNING_KEY_ID_ENV, "runner-artifact-env-key")
    if (not key_id or key_id.strip() != key_id or len(key_id) > 128
            or any(char.isspace() or ord(char) < 32 for char in key_id)):
        raise ValueError(f"{RUNNER_ARTIFACT_SIGNING_KEY_ID_ENV} must be a nonempty token")
    return key_id


def _runner_artifact_signing_key() -> Ed25519PrivateKey | None:
    value = os.environ.get(RUNNER_ARTIFACT_SIGNING_PRIVATE_KEY_ENV)
    if value is None:
        return None
    _runner_artifact_signing_key_id()
    return Ed25519PrivateKey.from_private_bytes(
        _decode_key_material(value, expected_len=32, label=RUNNER_ARTIFACT_SIGNING_PRIVATE_KEY_ENV)
    )


def _runner_artifact_verify_key() -> Ed25519PublicKey | None:
    value = os.environ.get(RUNNER_ARTIFACT_VERIFY_PUBLIC_KEY_ENV)
    if value is not None and value.strip() != "":
        return Ed25519PublicKey.from_public_bytes(
            _decode_key_material(
                value,
                expected_len=32,
                label=RUNNER_ARTIFACT_VERIFY_PUBLIC_KEY_ENV,
            )
        )
    signing_key = _runner_artifact_signing_key()
    if signing_key is None:
        return None
    return signing_key.public_key()


def _decode_key_material(value: str, *, expected_len: int, label: str) -> bytes:
    raw = value.strip()
    decoders = []
    if raw.startswith("base64:"):
        decoders.append(("base64", raw.removeprefix("base64:")))
    elif raw.startswith("hex:"):
        decoders.append(("hex", raw.removeprefix("hex:")))
    else:
        decoders.extend((("base64", raw), ("hex", raw)))

    last_error: Exception | None = None
    for encoding, payload in decoders:
        try:
            if encoding == "base64":
                decoded = base64.b64decode(payload, validate=True)
            else:
                decoded = bytes.fromhex(payload)
        except (binascii.Error, ValueError) as exc:
            last_error = exc
            continue
        if len(decoded) == expected_len:
            return decoded
        last_error = ValueError(f"decoded length {len(decoded)}")
    raise ValueError(f"{label} must decode to {expected_len} bytes") from last_error


def _legacy_runner_signing_key() -> str | None:
    value = os.environ.get(LEGACY_RUNNER_SIGNING_KEY_ENV)
    if value is None or value == "":
        return None
    return value


def _ed25519_signature(signing_key: Ed25519PrivateKey, payload: dict[str, Any]) -> str:
    signature = signing_key.sign(canonical_json(payload).encode("utf-8")).hex()
    return f"{RUNNER_SIGNATURE_ALGORITHM}:{signature}"


def _hmac_sha256(signing_key: str, payload: dict[str, Any]) -> str:
    digest = hmac.new(
        signing_key.encode("utf-8"),
        canonical_json(payload).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return f"{LEGACY_RUNNER_SIGNATURE_ALGORITHM}:{digest}"


def _validate_runner_signature(
    artifact_dir: Path,
    manifest: dict[str, Any],
    manifest_path: Path,
) -> tuple[SignatureValidationStatus, list[str]]:
    signature_metadata = manifest.get("signature")
    manifest_signature_status = None
    signature_rel = RUNNER_SIGNATURE_PATH
    if isinstance(signature_metadata, dict):
        status = signature_metadata.get("status")
        if isinstance(status, str):
            manifest_signature_status = status
        manifest_path_value = signature_metadata.get("signature_path")
        if isinstance(manifest_path_value, str):
            signature_rel = manifest_path_value

    signature_subpath = _safe_artifact_subpath(signature_rel)
    if signature_subpath is None:
        return (
            SignatureValidationStatus(status="invalid", path=signature_rel),
            ["runner signature path is invalid"],
        )

    signature_path, path_error = _confine_artifact_member(artifact_dir, signature_rel)
    if signature_path is None:
        return (SignatureValidationStatus(status="invalid", path=signature_rel),
                [path_error or "runner signature path is invalid"])
    if not signature_path.exists():
        if manifest_signature_status == "signed":
            return (
                SignatureValidationStatus(status="missing", path=signature_rel),
                ["runner signature is declared signed but the signature file is missing"],
            )
        return SignatureValidationStatus(status="unsigned"), []

    try:
        signature_record = json.loads(signature_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return (
            SignatureValidationStatus(status="invalid", path=signature_rel),
            [f"runner signature is invalid JSON: {exc}"],
        )
    if not isinstance(signature_record, dict):
        return (
            SignatureValidationStatus(status="invalid", path=signature_rel),
            ["runner signature must be a JSON object"],
        )

    record_status = signature_record.get("status")
    if record_status == "unsigned":
        if manifest_signature_status == "signed":
            return (
                SignatureValidationStatus(status="invalid", path=signature_rel),
                ["runner signature is declared signed but the signature file is unsigned"],
            )
        return SignatureValidationStatus(status="unsigned", path=signature_rel), []
    if record_status != "signed":
        return (
            SignatureValidationStatus(status="invalid", path=signature_rel),
            ["runner signature status is unsupported"],
        )

    return _validate_signed_runner_signature(
        signature_record=cast(dict[str, Any], signature_record),
        signature_rel=signature_rel,
        manifest=manifest,
        manifest_path=manifest_path,
    )


def _validate_signed_runner_signature(
    *,
    signature_record: dict[str, Any],
    signature_rel: str,
    manifest: dict[str, Any],
    manifest_path: Path,
) -> tuple[SignatureValidationStatus, list[str]]:
    errors: list[str] = []
    signature_version = signature_record.get("signature_version")
    algorithm = signature_record.get("algorithm")
    key_id = signature_record.get("key_id")
    signed_at = signature_record.get("signed_at")
    signed_payload = signature_record.get("signed_payload")
    signature_value = signature_record.get("signature")

    if (
        signature_version == LEGACY_RUNNER_SIGNATURE_VERSION
        or algorithm == LEGACY_RUNNER_SIGNATURE_ALGORITHM
    ):
        return _validate_legacy_runner_signature(
            signature_record=signature_record,
            signature_rel=signature_rel,
            manifest=manifest,
            manifest_path=manifest_path,
        )

    if signature_version != RUNNER_SIGNATURE_VERSION:
        errors.append("runner signature version is unsupported")
    if algorithm != RUNNER_SIGNATURE_ALGORITHM:
        errors.append("runner signature algorithm is unsupported")
    if not isinstance(key_id, str) or not key_id:
        errors.append("runner signature key_id must be a non-empty string")
        key_id = None
    if not isinstance(signed_at, str) or not signed_at:
        errors.append("runner signature signed_at must be a non-empty string")
        signed_at = None
    if not isinstance(signed_payload, dict):
        errors.append("runner signature signed_payload must be a JSON object")
    if not isinstance(signature_value, str) or not signature_value.startswith(
        f"{RUNNER_SIGNATURE_ALGORITHM}:"
    ):
        errors.append("runner signature value is missing or unsupported")

    status = SignatureValidationStatus(
        status="invalid",
        path=signature_rel,
        algorithm=algorithm if isinstance(algorithm, str) else None,
        key_id=key_id if isinstance(key_id, str) else None,
    )
    if errors:
        return status, errors

    expected_payload = _signature_payload(
        manifest=manifest,
        manifest_sha256=sha256_file(manifest_path),
        signed_at=cast(str, signed_at),
        key_id=cast(str, key_id),
    )
    signed_payload_dict = cast(dict[str, Any], signed_payload)
    if signed_payload_dict != expected_payload:
        return status, ["runner signature payload does not match manifest"]

    try:
        verify_key = _runner_artifact_verify_key()
    except ValueError as exc:
        return status, [f"runner signature verify key is invalid: {exc}"]
    if verify_key is None:
        return (
            SignatureValidationStatus(
                status="unverified_missing_key",
                path=signature_rel,
                algorithm=RUNNER_SIGNATURE_ALGORITHM,
                key_id=cast(str, key_id),
            ),
            ["runner_signature_unverified"],
        )

    try:
        signature_hex = cast(str, signature_value).split(":", 1)[1]
        signature_bytes = bytes.fromhex(signature_hex)
    except ValueError:
        return status, ["runner signature value is missing or unsupported"]
    try:
        verify_key.verify(signature_bytes, canonical_json(signed_payload_dict).encode("utf-8"))
    except InvalidSignature:
        return status, ["runner signature verification failed"]
    return (
        SignatureValidationStatus(
            status="verified",
            path=signature_rel,
            algorithm=RUNNER_SIGNATURE_ALGORITHM,
            key_id=cast(str, key_id),
            verified=True,
        ),
        [],
    )


def _validate_legacy_runner_signature(
    *,
    signature_record: dict[str, Any],
    signature_rel: str,
    manifest: dict[str, Any],
    manifest_path: Path,
) -> tuple[SignatureValidationStatus, list[str]]:
    errors: list[str] = []
    key_id = signature_record.get("key_id")
    signed_at = signature_record.get("signed_at")
    signed_payload = signature_record.get("signed_payload")
    signature_value = signature_record.get("signature")
    if not isinstance(key_id, str) or not key_id:
        errors.append("runner signature key_id must be a non-empty string")
        key_id = None
    if not isinstance(signed_at, str) or not signed_at:
        errors.append("runner signature signed_at must be a non-empty string")
        signed_at = None
    if not isinstance(signed_payload, dict):
        errors.append("runner signature signed_payload must be a JSON object")
    if not isinstance(signature_value, str) or not signature_value.startswith(
        f"{LEGACY_RUNNER_SIGNATURE_ALGORITHM}:"
    ):
        errors.append("runner signature value is missing or unsupported")

    status = SignatureValidationStatus(
        status="invalid",
        path=signature_rel,
        algorithm=LEGACY_RUNNER_SIGNATURE_ALGORITHM,
        key_id=key_id if isinstance(key_id, str) else None,
    )
    if errors:
        return status, errors

    expected_payload = _signature_payload(
        manifest=manifest,
        manifest_sha256=sha256_file(manifest_path),
        signed_at=cast(str, signed_at),
        key_id=cast(str, key_id),
        signature_version=LEGACY_RUNNER_SIGNATURE_VERSION,
        algorithm=LEGACY_RUNNER_SIGNATURE_ALGORITHM,
    )
    signed_payload_dict = cast(dict[str, Any], signed_payload)
    if signed_payload_dict != expected_payload:
        return status, ["runner signature payload does not match manifest"]

    legacy_key = _legacy_runner_signing_key()
    if legacy_key is not None:
        expected_signature = _hmac_sha256(legacy_key, signed_payload_dict)
        if not hmac.compare_digest(cast(str, signature_value), expected_signature):
            return status, ["runner signature verification failed"]
    return (
        SignatureValidationStatus(
            status="legacy_hmac",
            path=signature_rel,
            algorithm=LEGACY_RUNNER_SIGNATURE_ALGORITHM,
            key_id=cast(str, key_id),
            verified=False,
        ),
        [],
    )


def _safe_artifact_subpath(rel: str) -> Path | None:
    try:
        return Path(portable_member_path(rel))
    except ValueError:
        return None


def _confine_artifact_member(artifact_dir: Path, rel: str) -> tuple[Path | None, str | None]:
    subpath = _safe_artifact_subpath(rel)
    if subpath is None:
        return None, f"unsafe manifest member path: {rel!r}"
    root = artifact_dir.resolve()
    current = root
    for part in subpath.parts:
        current = current / part
        if current.is_symlink():
            return None, f"refusing artifact member symlink: {rel!r}"
    try:
        current.resolve().relative_to(root)
    except ValueError:
        return None, f"manifest path escapes artifact root: {rel!r}"
    return current, None


def _materialize(path: Path) -> tuple[Path, bool]:
    path = path.resolve()
    if path.is_dir():
        return path, False
    if not path.is_file():
        raise FileNotFoundError(path)
    if zipfile.is_zipfile(path):
        tmp = Path(tempfile.mkdtemp(prefix=f"{path.stem}.validate."))
        try:
            extract_archive(path, tmp)
        except BaseException:
            shutil.rmtree(tmp)
            raise
        return tmp, True
    raise ValueError(f"not an artifact directory or ZIP archive: {path}")
