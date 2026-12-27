"""Deterministic publication bundle exports without storage/database execution."""

from __future__ import annotations

import json
from collections.abc import Iterable
from fractions import Fraction
from pathlib import Path
from typing import Any

from eslams.artifact_inputs import artifact_inputs
from eslams.artifacts import (
    ArtifactValidator,
    extract_public_manifest,
    open_provider_receipts,
    read_member,
)
from eslams.contracts.usage import PROJECTION_COUNTERS, ReceiptUsage, project_receipt_usage
from eslams.contracts.versions import (
    PUBLICATION_BUNDLE_SCHEMA_VERSION,
    PUBLICATION_VALIDATION_SCHEMA_VERSION,
)
from eslams.hashing import canonical_json, sha256_file, sha256_json
from eslams.output import staged_directory
from eslams.policy import policy_key, publication_kind_label
from eslams.public_replay import export_public_replay, validate_public_replay

PUBLICATION_KINDS = ("official-proof", "battlefield-sample", "uploaded-replay")
REQUIRED_BUNDLE_FILES: tuple[str, ...] = (
    "aggregate_usage.json",
    "bundle_manifest.json",
    "checkpoint_manifest.json",
    "leaderboard_rows.jsonl",
    "object_manifest.json",
    "proof_index.jsonl",
    "provider_model_rows.jsonl",
    "public_manifest.jsonl",
    "signature_readback_manifest.json",
)


def export_publication_bundle(
    *,
    kind: str,
    output_dir: Path,
    artifacts_dir: Path | None = None,
    artifact: Path | None = None,
    plan_path: Path | None = None,
) -> Path:
    sources = [path for path in (artifacts_dir, artifact, plan_path) if path is not None]
    with staged_directory(output_dir, sources=sources) as staged:
        _export_publication_bundle(
            kind=kind,
            output_dir=staged,
            artifacts_dir=artifacts_dir,
            artifact=artifact,
            plan_path=plan_path,
        )
    return output_dir.resolve()


def _export_publication_bundle(
    *,
    kind: str,
    output_dir: Path,
    artifacts_dir: Path | None,
    artifact: Path | None,
    plan_path: Path | None,
) -> None:
    if kind not in PUBLICATION_KINDS:
        valid = ", ".join(PUBLICATION_KINDS)
        raise ValueError(f"publication kind must be one of: {valid}")

    artifacts = artifact_inputs(directory=artifacts_dir, artifact=artifact)
    plan_payload = _read_plan(plan_path)
    plan_hash = _plan_hash(plan_payload)
    suite_fingerprint = (
        plan_payload.get("suite_fingerprint") if isinstance(plan_payload, dict) else None
    )
    publication_kind_key = policy_key(kind, fallback="uploaded_replay")
    publication_kind_display = publication_kind_label(kind)
    proof_rows: list[dict[str, Any]] = []
    leaderboard_rows: list[dict[str, Any]] = []
    public_manifest_rows: list[dict[str, Any]] = []
    provider_model_rows: list[dict[str, Any]] = []
    receipts = _PublicationReceipts()

    for index, artifact_path in enumerate(artifacts):
        validation = ArtifactValidator().validate_report(artifact_path, profile="auto")
        identity = str(validation.artifact_id).removeprefix("sha256:")
        public_dir = output_dir / "public_replays" / f"{index:05d}_{identity}"
        export_public_replay(artifact_path, public_dir)
        public_manifest = extract_public_manifest(artifact_path)
        if public_manifest:
            public_manifest_rows.append(public_manifest)
        summary = _read_optional_json(artifact_path, "public/public_result_summary.json")
        if summary:
            leaderboard_rows.append(
                {
                    "run_id": summary.get("run_id"),
                    "arena_id": summary.get("arena_id"),
                    "winner": summary.get("winner"),
                    "valid_for_scoring": summary.get("valid_for_scoring"),
                    "per_case_run_valid": summary.get("per_case_run_valid"),
                    "per_case_scoring_eligible": summary.get("per_case_scoring_eligible"),
                    "aggregate_leaderboard_eligible": False,
                    "aggregate_ineligibility_reason": "publication_bundle_evidence_only",
                    "source": "artifact_public_summary",
                    "proof_row": False,
                }
            )
        with open_provider_receipts(artifact_path) as source_rows:
            for receipt in source_rows:
                receipts.add(receipt)
        proof_rows.append(
            {
                "artifact": validation.artifact_id,
                "artifact_id": validation.artifact_id,
                "run_id": validation.run_id,
                "validation_status": "valid" if validation.valid else "invalid",
                "per_case_run_valid": validation.per_case_run_valid,
                "per_case_scoring_eligible": validation.per_case_scoring_eligible,
                "proof_row_publication_eligible": validation.proof_row_publication_eligible,
                "aggregate_leaderboard_eligible": False,
                "aggregate_ineligibility_reason": "publication_bundle_evidence_only",
                "public_replay_path": public_dir.relative_to(output_dir).as_posix(),
                "evidence_row": True,
                "leaderboard_predicate": False,
            }
        )

    provider_model_rows = receipts.rows()
    _write_jsonl(output_dir / "public_manifest.jsonl", public_manifest_rows)
    _write_jsonl(output_dir / "proof_index.jsonl", proof_rows)
    _write_jsonl(output_dir / "leaderboard_rows.jsonl", leaderboard_rows)
    _write_jsonl(output_dir / "provider_model_rows.jsonl", provider_model_rows)
    statement_projection_hash = sha256_json(
        {
            "public_manifest_rows": public_manifest_rows,
            "proof_rows": proof_rows,
            "leaderboard_rows": leaderboard_rows,
            "provider_model_rows": provider_model_rows,
        }
    )
    _write_json(
        output_dir / "aggregate_usage.json",
        {
            **receipts.total.to_dict(),
            "aggregate_leaderboard_eligible": False,
            "aggregate_ineligibility_reason": "publication_bundle_evidence_only",
        },
    )
    object_manifest = _object_manifest(output_dir)
    _write_json(output_dir / "object_manifest.json", {"objects": object_manifest})
    checkpoint = {
        "completed_object_count": len(object_manifest),
        "completed_projection_chunk_count": 4,
        "object_manifest_hash": sha256_json(object_manifest),
        "statement_projection_hash": statement_projection_hash,
    }
    _write_json(output_dir / "checkpoint_manifest.json", checkpoint)
    _write_json(output_dir / "signature_readback_manifest.json", {"status": "not_signed_by_core"})
    bundle_manifest = {
        "schema_version": PUBLICATION_BUNDLE_SCHEMA_VERSION,
        "kind": kind,
        "publication_kind_key": publication_kind_key,
        "publication_kind_label": publication_kind_display,
        "plan_hash": plan_hash,
        "suite_fingerprint": suite_fingerprint,
        "object_manifest_hash": checkpoint["object_manifest_hash"],
        "statement_projection_hash": statement_projection_hash,
        "completed_object_count": checkpoint["completed_object_count"],
        "completed_projection_chunk_count": checkpoint["completed_projection_chunk_count"],
        "artifact_count": len(artifacts),
        "aggregate_leaderboard_eligible": False,
        "aggregate_ineligibility_reason": "publication_bundle_evidence_only",
    }
    _write_json(output_dir / "bundle_manifest.json", bundle_manifest)


def validate_publication_bundle(bundle_dir: Path) -> dict[str, Any]:
    """Validate a deterministic publication bundle without storage credentials."""

    bundle_dir = bundle_dir.resolve()
    errors: list[str] = []
    for required in REQUIRED_BUNDLE_FILES:
        if not (bundle_dir / required).is_file():
            errors.append(f"missing required file: {required}")

    bundle_manifest = _read_bundle_json(bundle_dir / "bundle_manifest.json", errors)
    object_payload = _read_bundle_json(bundle_dir / "object_manifest.json", errors)
    checkpoint = _read_bundle_json(bundle_dir / "checkpoint_manifest.json", errors)
    signature_readback = _read_bundle_json(
        bundle_dir / "signature_readback_manifest.json",
        errors,
    )
    aggregate_usage = _read_bundle_json(bundle_dir / "aggregate_usage.json", errors)
    objects = object_payload.get("objects") if isinstance(object_payload, dict) else None
    object_rows = objects if isinstance(objects, list) else []
    if not isinstance(objects, list):
        errors.append("object_manifest.json must contain an objects array")

    kind = bundle_manifest.get("kind") if isinstance(bundle_manifest, dict) else None
    if bundle_manifest.get("schema_version") != PUBLICATION_BUNDLE_SCHEMA_VERSION:
        errors.append("bundle_manifest.json schema_version mismatch")
    if kind not in PUBLICATION_KINDS:
        errors.append("bundle_manifest.json has unknown publication kind")

    validated_object_count = 0
    for index, row in enumerate(object_rows):
        if not isinstance(row, dict):
            errors.append(f"object manifest row {index} is not an object")
            continue
        rel_path = row.get("path")
        expected_sha = row.get("sha256")
        expected_bytes = row.get("bytes")
        if not isinstance(rel_path, str) or not isinstance(expected_sha, str):
            errors.append(f"object manifest row {index} is missing path or sha256")
            continue
        path = _safe_bundle_path(bundle_dir, rel_path, errors)
        if path is None:
            continue
        if not path.is_file():
            errors.append(f"object missing from bundle: {rel_path}")
            continue
        if sha256_file(path) != expected_sha:
            errors.append(f"object hash mismatch: {rel_path}")
        if not isinstance(expected_bytes, int) or path.stat().st_size != expected_bytes:
            errors.append(f"object size mismatch: {rel_path}")
        validated_object_count += 1

    object_manifest_hash = sha256_json(object_rows)
    _compare_field(
        checkpoint,
        "object_manifest_hash",
        object_manifest_hash,
        "checkpoint_manifest.json",
        errors,
    )
    _compare_field(
        bundle_manifest,
        "object_manifest_hash",
        object_manifest_hash,
        "bundle_manifest.json",
        errors,
    )
    _compare_field(
        checkpoint,
        "completed_object_count",
        len(object_rows),
        "checkpoint_manifest.json",
        errors,
    )
    _compare_field(
        bundle_manifest,
        "completed_object_count",
        len(object_rows),
        "bundle_manifest.json",
        errors,
    )

    projection_rows = {
        "public_manifest_rows": _read_bundle_jsonl(bundle_dir / "public_manifest.jsonl", errors),
        "proof_rows": _read_bundle_jsonl(bundle_dir / "proof_index.jsonl", errors),
        "leaderboard_rows": _read_bundle_jsonl(bundle_dir / "leaderboard_rows.jsonl", errors),
        "provider_model_rows": _read_bundle_jsonl(
            bundle_dir / "provider_model_rows.jsonl",
            errors,
        ),
    }
    statement_projection_hash = sha256_json(projection_rows)
    _compare_field(
        checkpoint,
        "statement_projection_hash",
        statement_projection_hash,
        "checkpoint_manifest.json",
        errors,
    )
    _compare_field(
        bundle_manifest,
        "statement_projection_hash",
        statement_projection_hash,
        "bundle_manifest.json",
        errors,
    )
    proof_rows = projection_rows["proof_rows"]
    if not proof_rows:
        errors.append("publication bundle requires at least one proof row")
    identities = [row.get("artifact_id") for row in proof_rows]
    if any(not isinstance(value, str) or not value for value in identities):
        errors.append("proof rows require artifact identities")
    if len({value for value in identities if isinstance(value, str)}) != len(identities):
        errors.append("duplicate proof artifact identity")
    _compare_field(
        bundle_manifest, "artifact_count", len(proof_rows), "bundle_manifest.json", errors
    )
    _validate_proof_rows(bundle_dir, proof_rows, errors)
    _reconcile_usage(aggregate_usage, projection_rows["provider_model_rows"], errors)
    if signature_readback and "status" not in signature_readback:
        errors.append("signature_readback_manifest.json missing status")

    return {
        "schema_version": PUBLICATION_VALIDATION_SCHEMA_VERSION,
        "bundle_dir": str(bundle_dir),
        "kind": kind,
        "valid": not errors,
        "status": "valid" if not errors else "invalid",
        "object_count": validated_object_count,
        "projection_chunk_count": 4,
        "object_manifest_hash": object_manifest_hash,
        "statement_projection_hash": statement_projection_hash,
        "errors": errors,
    }


def _read_plan(plan_path: Path | None) -> dict[str, Any] | None:
    if plan_path is None:
        return None
    from eslams.planning import validate_plan

    value = json.loads(plan_path.read_text(encoding="utf-8"))
    validate_plan(value)
    assert isinstance(value, dict)
    if value["case_count_expected"] == 0:
        raise ValueError("publication plan contains no cases")
    return value


def _plan_hash(plan_payload: dict[str, Any] | None) -> str | None:
    if plan_payload is None:
        return None
    value = plan_payload.get("plan_hash")
    return value if isinstance(value, str) else sha256_json(plan_payload)


def _read_optional_json(artifact_path: Path, member: str) -> dict[str, Any] | None:
    try:
        value = json.loads(read_member(artifact_path, member).decode("utf-8"))
    except (OSError, KeyError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _object_manifest(output_dir: Path) -> list[dict[str, Any]]:
    rows = []
    for path in sorted(output_dir.rglob("*")):
        if not path.is_file() or path.name == "object_manifest.json":
            continue
        rows.append(
            {
                "path": path.relative_to(output_dir).as_posix(),
                "sha256": sha256_file(path),
                "bytes": path.stat().st_size,
            }
        )
    return rows


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical_json(payload) + "\n", encoding="utf-8", newline="\n")


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(canonical_json(row) + "\n" for row in rows), encoding="utf-8", newline="\n"
    )


def _read_bundle_json(path: Path, errors: list[str]) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        errors.append(f"invalid JSON: {path.name}")
        return {}
    if not isinstance(value, dict):
        errors.append(f"{path.name} must contain a JSON object")
        return {}
    return value


def _read_bundle_jsonl(path: Path, errors: list[str]) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            errors.append(f"invalid JSONL row: {path.name}:{line_number}")
            continue
        if not isinstance(value, dict):
            errors.append(f"JSONL row must be an object: {path.name}:{line_number}")
            continue
        rows.append(value)
    return rows


def _safe_bundle_path(bundle_dir: Path, rel_path: str, errors: list[str]) -> Path | None:
    path = (bundle_dir / rel_path).resolve()
    try:
        path.relative_to(bundle_dir)
    except ValueError:
        errors.append(f"object path escapes bundle: {rel_path}")
        return None
    return path


def _compare_field(
    payload: dict[str, Any],
    field: str,
    expected: Any,
    label: str,
    errors: list[str],
) -> None:
    if payload.get(field) != expected:
        errors.append(f"{label} {field} mismatch")


def _validate_proof_rows(
    bundle_dir: Path,
    proof_rows: list[dict[str, Any]],
    errors: list[str],
) -> None:
    for index, row in enumerate(proof_rows):
        if row.get("evidence_row") is not True:
            errors.append(f"proof row {index} must be marked as evidence_row")
        publication_eligible = row.get("proof_row_publication_eligible")
        if not isinstance(publication_eligible, bool):
            errors.append(f"proof row {index} must declare publication eligibility")
        if row.get("aggregate_leaderboard_eligible") is True:
            errors.append(f"proof row {index} cannot be aggregate leaderboard eligible")
        if (
            row.get("leaderboard_predicate") is True
            and row.get("leaderboard_predicate_configured") is not True
        ):
            errors.append(f"proof row {index} cannot be a leaderboard predicate by default")
        if row.get("leaderboard_predicate") is True and publication_eligible is not True:
            errors.append(f"proof row {index} is ineligible for leaderboard publication")
        public_replay_path = row.get("public_replay_path")
        if not isinstance(public_replay_path, str):
            errors.append(f"proof row {index} missing public_replay_path")
            continue
        replay_path = _safe_bundle_path(bundle_dir, public_replay_path, errors)
        if replay_path is None or not replay_path.exists():
            errors.append(f"proof row {index} public replay is missing")
            continue
        replay_report = validate_public_replay(replay_path)
        if replay_report.get("valid") is not True:
            errors.append(f"proof row {index} public replay failed validation")


def _is_count(value: Any) -> bool:
    return type(value) is int and 0 <= value <= 2**64 - 1


def _validate_aggregate_usage(
    payload: dict[str, Any], errors: list[str], label: str = "aggregate_usage.json"
) -> None:
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        errors.append(f"{label} missing usage object")
        return
    count = payload.get("receipt_count")
    complete = payload.get("usage_complete")
    separate = payload.get("separate_reasoning_tokens")
    reasons = payload.get("usage_unavailable_reasons")
    if not _is_count(count):
        errors.append(f"{label} requires a nonnegative integer receipt_count")
    if not isinstance(complete, bool):
        errors.append(f"{label} requires a boolean usage_complete")
    if not isinstance(reasons, list) or not all(isinstance(r, str) and r for r in reasons):
        errors.append(f"{label} requires usage_unavailable_reasons")
    elif bool(reasons) == complete:
        errors.append(f"{label} usage reasons contradict completeness")
    if complete is False:
        if separate is not None or any(
            usage.get(key, 0) is not None for key in PROJECTION_COUNTERS
        ):
            errors.append(f"{label} incomplete usage must have null totals")
    else:
        if count == 0:
            errors.append(f"{label} complete usage requires receipts")
        if not _is_count(separate) or not all(_is_count(usage.get(k)) for k in PROJECTION_COUNTERS):
            errors.append(f"{label} usage counters must be unsigned 64-bit integers")
        elif (
            usage["cached_input_tokens"] > usage["input_tokens"]
            or separate > usage["reasoning_tokens"]
            or usage["reasoning_tokens"] - separate > usage["output_tokens"]
            or usage["total_tokens"] != usage["input_tokens"] + usage["output_tokens"] + separate
        ):
            errors.append(f"{label} usage counters do not reconcile")
    pricing = payload.get("pricing")
    if not isinstance(pricing, dict):
        errors.append(f"{label} missing pricing object")
        return
    if pricing.get("status") == "ok" and not pricing.get("source"):
        errors.append(f"{label} pricing.source is required when pricing is available")
    for name in ("cost_usd", "known_cost_usd"):
        value = pricing.get(name)
        if value is None and pricing.get("status") == "cost_unavailable":
            continue
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not 0 <= value <= 2**53 - 1
        ):
            errors.append(f"{label} pricing.{name} must be a finite nonnegative amount")
    if not _is_count(pricing.get("receipt_count")) or pricing["receipt_count"] != count:
        errors.append(f"{label} pricing receipt count does not match usage")


def _reconcile_usage(
    aggregate: dict[str, Any], rows: list[dict[str, Any]], errors: list[str]
) -> None:
    # Early v1 local samples have no model rows or provider calls. The pricing
    # block attests to the absence of calls, so no usage can be inferred.
    usage = aggregate.get("usage")
    pricing = aggregate.get("pricing")
    no_calls = _receipt_pricing([])
    if (
        not rows
        and not {
            "usage_complete",
            "receipt_count",
            "usage_unavailable_reasons",
            "separate_reasoning_tokens",
        }.intersection(aggregate)
        and isinstance(usage, dict)
        and set(usage) == set(PROJECTION_COUNTERS)
        and all(type(value) is int and value == 0 for value in usage.values())
        and isinstance(pricing, dict)
        and pricing == no_calls
        and all(type(pricing[key]) is type(value) for key, value in no_calls.items())
    ):
        aggregate = {**aggregate, **project_receipt_usage([])}
    initial = len(errors)
    _validate_aggregate_usage(aggregate, errors)
    for index, row in enumerate(rows):
        _validate_aggregate_usage(row, errors, f"provider_model_rows.jsonl row {index + 1}")
    if len(errors) > initial:
        return
    if sum(row["receipt_count"] for row in rows) != aggregate["receipt_count"]:
        errors.append("provider receipt counts disagree with aggregate usage")
    if not rows or not all(row["usage_complete"] for row in rows):
        if aggregate["usage_complete"]:
            errors.append("aggregate usage cannot be more complete than its provider rows")
        return
    totals = {key: sum(row["usage"][key] for row in rows) for key in PROJECTION_COUNTERS}
    if any(not _is_count(total) for total in totals.values()):
        if aggregate["usage_complete"]:
            errors.append("aggregate usage exceeds counter limits")
        return
    if (
        not aggregate["usage_complete"]
        or totals != aggregate["usage"]
        or sum(row["separate_reasoning_tokens"] for row in rows)
        != aggregate["separate_reasoning_tokens"]
    ):
        errors.append("provider token totals disagree with aggregate usage")


class _ReceiptGroup:
    """Compact usage and price totals for one output group."""

    def __init__(self) -> None:
        self.usage = ReceiptUsage()
        self.cost = Fraction()
        self.priced = 0
        self.sources: set[str] = set()

    def add(self, receipt: dict[str, Any]) -> None:
        self.usage.add(receipt)
        estimate = receipt.get("estimated_cost")
        if not isinstance(estimate, dict):
            return
        cost = estimate.get("cost_usd")
        source = estimate.get("source")
        if (
            estimate.get("status") == "ok"
            and estimate.get("currency", "USD") == "USD"
            and isinstance(cost, (int, float))
            and not isinstance(cost, bool)
            and 0 <= cost <= 2**53 - 1
            and isinstance(source, str)
            and source
        ):
            self.cost += Fraction(cost)
            self.priced += 1
            self.sources.add(source)

    def pricing(self) -> dict[str, Any]:
        total = float(self.cost) if self.cost <= 2**53 - 1 else None
        count = self.usage.count
        complete = bool(count) and self.priced == count and total is not None
        return {
            "status": "ok" if complete else "cost_unavailable",
            "currency": "USD",
            "cost_usd": total if complete else None,
            "known_cost_usd": total,
            "cost_complete": complete,
            "receipt_count": count,
            "priced_receipt_count": self.priced,
            "source": "receipt_aggregate",
            "cost_sources": sorted(self.sources),
            "unavailable_reason": None
            if complete
            else "receipt_cost_incomplete"
            if count
            else "no_provider_calls",
        }

    def to_dict(self) -> dict[str, Any]:
        return {**self.usage.to_dict(), "pricing": self.pricing()}


class _PublicationReceipts:
    def __init__(self) -> None:
        self.groups: dict[tuple[str, str, str | None], _ReceiptGroup] = {}
        self.total = _ReceiptGroup()

    def add(self, receipt: dict[str, Any]) -> None:
        provider, model = receipt.get("provider"), receipt.get("model")
        resolved = receipt.get("locked_model_id") or receipt.get("resolved_model")
        if not isinstance(provider, str) or not isinstance(model, str):
            raise ValueError("provider receipt requires provider and model identity")
        key = (provider, model, resolved if isinstance(resolved, str) else None)
        if key not in self.groups:
            self.groups[key] = _ReceiptGroup()
        self.groups[key].add(receipt)
        self.total.add(receipt)

    def rows(self) -> list[dict[str, Any]]:
        return [
            {
                "provider": provider,
                "model": model,
                "resolved_model": resolved,
                **group.to_dict(),
                "aggregate_leaderboard_eligible": False,
            }
            for (provider, model, resolved), group in sorted(
                self.groups.items(), key=lambda item: (item[0][0], item[0][1], item[0][2] or "")
            )
        ]


def _receipt_pricing(receipts: Iterable[dict[str, Any]]) -> dict[str, Any]:
    group = _ReceiptGroup()
    for receipt in receipts:
        group.add(receipt)
    return group.pricing()


def _provider_model_rows(receipts: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    projection = _PublicationReceipts()
    for receipt in receipts:
        projection.add(receipt)
    return projection.rows()
