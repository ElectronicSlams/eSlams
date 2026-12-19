"""Eval resume checkpoints and progress events."""

from __future__ import annotations

import json
import math
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from eslams.contracts.versions import (
    EVAL_PROGRESS_SCHEMA_VERSION,
    EVAL_RESUME_CHECKPOINT_SCHEMA_VERSION,
)
from eslams.hashing import canonical_json, sha256_json

PROGRESS_SCHEMA_VERSION = EVAL_PROGRESS_SCHEMA_VERSION
RESUME_CHECKPOINT_SCHEMA_VERSION = EVAL_RESUME_CHECKPOINT_SCHEMA_VERSION


@dataclass(frozen=True)
class ResumeInvariant:
    case_id: str
    artifact_digest: str
    model_id: str
    suite_fingerprint: str
    runner_version: str
    plan_hash: str

    def __post_init__(self) -> None:
        for name in ("case_id", "model_id", "runner_version"):
            text = getattr(self, name)
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f"{name} must be a nonempty string")
        for name in ("artifact_digest", "suite_fingerprint", "plan_hash"):
            text = getattr(self, name)
            if not isinstance(text, str) or not re.fullmatch("sha256:[a-f0-9]{64}", text):
                raise ValueError(f"{name} must be a full sha256 digest")

    @property
    def resume_key(self) -> str:
        return sha256_json(self.to_dict())

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "artifact_digest": self.artifact_digest,
            "model_id": self.model_id,
            "suite_fingerprint": self.suite_fingerprint,
            "runner_version": self.runner_version,
            "plan_hash": self.plan_hash,
        }


@dataclass(frozen=True)
class ResumeCheckpointRecord:
    invariant: ResumeInvariant
    artifact_path: str
    status: str = "completed"
    validation_status: str = "valid"
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "resume_key": self.invariant.resume_key,
            "invariant": self.invariant.to_dict(),
            "artifact_path": self.artifact_path,
            "status": self.status,
            "validation_status": self.validation_status,
            "metadata": dict(self.metadata),
        }


def write_resume_checkpoint(path: Path, records: list[ResumeCheckpointRecord]) -> Path:
    payload = {
        "schema_version": RESUME_CHECKPOINT_SCHEMA_VERSION,
        "records": [
            record.to_dict() for record in sorted(records, key=lambda item: item.invariant.case_id)
        ],
    }
    checkpoint_records(payload)
    contents = canonical_json(payload) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents, encoding="utf-8", newline="\n")
    return path


class _LoadedCheckpoint(dict[str, Any]):
    """Keep path context local without adding a field to the wire format."""

    def __init__(self, payload: dict[str, Any], directory: Path):
        super().__init__(payload)
        self.directory = directory


def load_resume_checkpoint(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    checkpoint_records(payload)
    return _LoadedCheckpoint(payload, path.absolute().parent)


def should_skip_case(checkpoint: dict[str, Any], invariant: ResumeInvariant) -> bool:
    from eslams.artifacts import ArtifactValidator

    for record in checkpoint_records(checkpoint):
        if record["resume_key"] != invariant.resume_key:
            continue
        if record["status"] != "completed" or record["validation_status"] != "valid":
            return False
        if record["invariant"] != invariant.to_dict():
            return False
        path = Path(record["artifact_path"])
        if not path.is_absolute():
            if not isinstance(checkpoint, _LoadedCheckpoint):
                return False  # No base directory, so the artifact cannot be verified.
            path = checkpoint.directory / path
        try:
            if path.is_symlink() or not path.name.endswith((".eslams", ".eslams.d")):
                return False
            report = ArtifactValidator().validate_report(path)
        except (OSError, ValueError, zipfile.BadZipFile, RecursionError):
            return False
        return report.valid and report.archive_sha256 == invariant.artifact_digest
    return False


def checkpoint_records(checkpoint: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(checkpoint, dict):
        raise ValueError("resume checkpoint must be a JSON object")
    if checkpoint.get("schema_version") != RESUME_CHECKPOINT_SCHEMA_VERSION:
        raise ValueError("resume checkpoint schema_version is unsupported")
    records = checkpoint.get("records")
    if not isinstance(records, list):
        raise ValueError("resume checkpoint records must be an array")
    seen: set[str] = set()
    for index, record in enumerate(records):
        name = f"resume checkpoint records[{index}]"
        if not isinstance(record, dict) or not isinstance(record.get("invariant"), dict):
            raise ValueError(f"{name} must be an object with an invariant")
        try:
            invariant = ResumeInvariant(**record["invariant"])
        except TypeError as exc:
            raise ValueError(f"{name} has invalid invariant fields") from exc
        if record.get("resume_key") != invariant.resume_key:
            raise ValueError(f"{name} resume_key does not match the invariant")
        if invariant.case_id in seen:
            raise ValueError(f"{name} contains a duplicate case_id")
        seen.add(invariant.case_id)
        for key in ("artifact_path", "status", "validation_status"):
            if not isinstance(record.get(key), str) or not record[key].strip():
                raise ValueError(f"{name} requires a nonempty {key}")
        if not isinstance(record.get("metadata", {}), dict):
            raise ValueError(f"{name} metadata must be an object")
    return records


def plan_case_ids(plan: dict[str, Any]) -> list[str]:
    case_ids: list[str] = []
    shards = plan.get("shards")
    if not isinstance(shards, list):
        return []
    for shard in shards:
        if not isinstance(shard, dict):
            continue
        values = shard.get("case_ids")
        if isinstance(values, list):
            case_ids.extend(str(value) for value in values)
    return sorted(case_ids)


def progress_event(
    *,
    plan: dict[str, Any],
    current_case: str | None,
    completed_cases: int,
    failed_cases: int,
    skipped_cases: int,
    elapsed_seconds: float,
    provider_latencies_ms: list[int] | None = None,
) -> dict[str, Any]:
    for name, count in (
        ("completed_cases", completed_cases),
        ("failed_cases", failed_cases),
        ("skipped_cases", skipped_cases),
    ):
        if type(count) is not int or count < 0:
            raise ValueError(f"{name} must be a non-negative integer")
    if (
        isinstance(elapsed_seconds, bool)
        or not isinstance(elapsed_seconds, (int, float))
        or not math.isfinite(elapsed_seconds)
        or elapsed_seconds < 0
    ):
        raise ValueError("elapsed_seconds must be finite and non-negative")
    if provider_latencies_ms is not None and any(
        type(value) is not int or value < 0 for value in provider_latencies_ms
    ):
        raise ValueError("provider latencies must be non-negative integers")
    total_cases = int(plan.get("case_count_expected") or len(plan_case_ids(plan)))
    processed = completed_cases + failed_cases + skipped_cases
    case_rate = processed / elapsed_seconds if elapsed_seconds > 0 else None
    remaining = max(total_cases - processed, 0)
    estimated_remaining_time_seconds = (
        remaining / case_rate if case_rate and case_rate > 0 else None
    )
    latencies = provider_latencies_ms or []
    return {
        "schema_version": PROGRESS_SCHEMA_VERSION,
        "plan_hash": plan.get("plan_hash"),
        "current_case": current_case,
        "total_cases": total_cases,
        "completed_cases": completed_cases,
        "failed_cases": failed_cases,
        "skipped_cases": skipped_cases,
        "case_rate": case_rate,
        "provider_latency_rolling_stats": _latency_stats(latencies),
        "estimated_remaining_time_seconds": estimated_remaining_time_seconds,
    }


def append_progress_event(path: Path, event: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(canonical_json(event) + "\n")
    return path


def _latency_stats(latencies: list[int]) -> dict[str, Any]:
    if not latencies:
        return {
            "count": 0,
            "min_ms": None,
            "max_ms": None,
            "mean_ms": None,
        }
    return {
        "count": len(latencies),
        "min_ms": min(latencies),
        "max_ms": max(latencies),
        "mean_ms": sum(latencies) / len(latencies),
    }
