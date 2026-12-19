"""Public replay package export and validation helpers."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from eslams.artifacts import (
    ARTIFACT_VERSION,
    PUBLIC_EXPORTS,
    ArtifactValidator,
    open_artifact,
)
from eslams.contracts.versions import ARTIFACT_MANIFEST_SCHEMA_VERSION
from eslams.hashing import canonical_json, sha256_file, sha256_json
from eslams.output import staged_directory
from eslams.replay_projection import display_frame_rows_from_dicts

PUBLIC_EXPORT_MEMBERS = tuple(PUBLIC_EXPORTS.values())


def export_public_replay(artifact_path: Path, output_dir: Path) -> Path:
    """Export a no-secret public replay package directory."""

    with staged_directory(output_dir, sources=[artifact_path]) as staged:
        _export_public_replay(artifact_path, staged)
    return output_dir.resolve()


def _export_public_replay(artifact_path: Path, output_dir: Path) -> None:
    with open_artifact(artifact_path) as artifact_dir:
        validation = ArtifactValidator().validate_report(artifact_dir, profile="auto")
        if not validation.valid or not validation.artifact_id:
            details = "; ".join(validation.errors) or "missing artifact identity"
            raise ValueError(f"source artifact failed validation: {details}")
        manifest = _read_json(artifact_dir / "manifest.json")
        metadata = manifest.get("run_metadata", {})
        if not isinstance(metadata, dict):
            raise ValueError("manifest.run_metadata must be an object")
        if (manifest.get("artifact_kind") == "recovered_position"
                or metadata.get("execution_mode") == "unscored_recovered_position"
                or (artifact_dir / "recovery").exists()):
            raise ValueError("recovered positions require the separate unscored publication reader")
        inventory = {entry["path"]: entry for entry in manifest["files"]}
        if sha256_json([inventory[key] for key in sorted(inventory)]) != validation.artifact_id:
            raise ValueError("source artifact changed during export")
        for member in PUBLIC_EXPORT_MEMBERS:
            source = artifact_dir / member
            if not source.exists():
                continue
            target = output_dir / member
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            if member not in inventory or sha256_file(target) != inventory[member]["sha256"]:
                raise ValueError(f"source member changed during export: {member}")
    summary_path = output_dir / "public/public_result_summary.json"
    if summary_path.is_file():
        summary = _read_json(summary_path)
        if not summary:
            raise ValueError("public result summary must be a nonempty object")
        summary.update(
            per_case_scoring_eligible=False,
            proof_row_publication_eligible=False,
            aggregate_leaderboard_eligible=False,
        )
        _write_json(summary_path, summary)
    _ensure_display_frames(output_dir)
    files = _file_entries(output_dir)
    optional_files = _optional_file_rows(output_dir)
    package_manifest = {
        "manifest_schema_version": ARTIFACT_MANIFEST_SCHEMA_VERSION,
        "artifact_version": ARTIFACT_VERSION,
        "artifact_profile": "public_replay_package",
        "artifact_kind": "uploaded_replay",
        "artifact_id": sha256_json(files),
        "source_artifact_id": validation.artifact_id,
        "source_validation_status": "valid",
        "source_profile": validation.profile,
        "omitted_member_count": len(set(inventory) - set(PUBLIC_EXPORT_MEMBERS)),
        "omitted_manifest_field_count": len(set(manifest) - {"artifact_id", "run_id"}),
        "run_id": validation.run_id or "unknown-run",
        "files": files,
        "optional_files": optional_files,
        "hash_algorithm": "sha256",
        "public_exports": {
            key: rel for key, rel in PUBLIC_EXPORTS.items() if (output_dir / rel).is_file()
        },
    }
    _write_json(output_dir / "manifest.json", package_manifest)
    report = ArtifactValidator().validate_report(output_dir, profile="public_replay_package")
    if report.errors:
        raise ValueError("; ".join(report.errors))


def validate_public_replay(path: Path) -> dict[str, Any]:
    return ArtifactValidator().validate_report(path, profile="public_replay_package").to_dict()


def create_uploaded_smoke_fixture(output_dir: Path) -> Path:
    """Create a minimal uploaded replay package fixture."""

    with staged_directory(output_dir) as staged:
        _write_uploaded_smoke_fixture(staged)
    return output_dir.resolve()


def _write_uploaded_smoke_fixture(output_dir: Path) -> None:
    (output_dir / "replay").mkdir(parents=True)
    replay_event = {
        "schema_version": "eslams.replay.public.v1",
        "event_id": "uploaded-smoke:replay:000000",
        "run_id": "uploaded-smoke",
        "episode_id": "episode_001",
        "turn_id": 0,
        "state_hash": "uploaded-smoke-state",
        "active_player": "player_1",
        "actor_player": None,
        "seat": None,
        "state_hash_before": None,
        "state_hash_after": "uploaded-smoke-state",
        "action": None,
        "action_label": None,
        "public_reasoning_ref": None,
        "visibility": "public",
        "public_safe": True,
        "state_hash_valid": None,
        "state_hash_invalid_reason": None,
        "public_state": {"status": "setup"},
        "scores": {"player_1": 0.0, "player_2": 0.0},
        "terminal": False,
        "render_hints": {"renderer_family": "metadata"},
        "markers": [],
    }
    _write_jsonl(output_dir / "replay/replay_events.jsonl", [replay_event])
    _write_jsonl(
        output_dir / "replay/display_frames.jsonl",
        display_frame_rows_from_dicts([replay_event]),
    )
    _write_json(
        output_dir / "replay/replay_manifest.json",
        {
            "schema_version": "eslams.replay.manifest.v1",
            "replay_id": "uploaded-smoke:public-replay",
            "run_id": "uploaded-smoke",
            "arena_id": "uploaded-smoke",
            "variant_id": "default",
            "event_count": 1,
            "visible_frame_count": 1,
            "state_frame_count": 1,
            "move_frame_count": 0,
            "setup_only": True,
            "timeline_completeness": "setup_only",
            "renderer_kind": "metadata",
            "render_hints_version": "render-hints-v1",
            "public_state_shape_version": "public-state-v1",
            "has_public_state": True,
            "state_hash_valid": None,
            "participants": [],
            "showcase_ready": False,
            "minimum_autoplay_frames": 2,
            "autoplay_ready": False,
            "reasoning_frame_coverage": 0.0,
        },
    )
    files = _file_entries(output_dir)
    _write_json(
        output_dir / "manifest.json",
        {
            "manifest_schema_version": ARTIFACT_MANIFEST_SCHEMA_VERSION,
            "artifact_version": ARTIFACT_VERSION,
            "artifact_profile": "public_replay_package",
            "artifact_kind": "uploaded_replay",
            "artifact_id": sha256_json(files),
            "run_id": "uploaded-smoke",
            "files": files,
            "optional_files": _optional_file_rows(output_dir),
            "hash_algorithm": "sha256",
        },
    )


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    return value if isinstance(value, dict) else {}


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical_json(payload) + "\n", encoding="utf-8", newline="\n")


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(canonical_json(row) + "\n" for row in rows), encoding="utf-8", newline="\n"
    )


def _file_entries(root: Path) -> list[dict[str, Any]]:
    entries = []
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            if rel == "manifest.json":
                continue
            entries.append({"path": rel, "sha256": sha256_file(path), "bytes": path.stat().st_size})
    return entries


def _optional_file_rows(root: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for rel, kind in (("public_reasoning/reasoning.jsonl", "public_reasoning"),):
        path = root / rel
        if path.exists():
            rows.append(
                {
                    "path": rel,
                    "kind": kind,
                    "present": True,
                    "sha256": sha256_file(path),
                    "size_bytes": path.stat().st_size,
                    "absent_reason": None,
                }
            )
        else:
            rows.append(
                {
                    "path": rel,
                    "kind": kind,
                    "present": False,
                    "sha256": None,
                    "size_bytes": None,
                    "absent_reason": "not_emitted_by_source_artifact",
                }
            )
    return rows


def _ensure_display_frames(root: Path) -> None:
    display_path = root / "replay/display_frames.jsonl"
    if display_path.exists():
        return
    replay_path = root / "replay/replay_events.jsonl"
    if not replay_path.exists():
        return
    _write_jsonl(display_path, display_frame_rows_from_dicts(_read_jsonl(replay_path)))


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            rows.append(value)
    return rows
