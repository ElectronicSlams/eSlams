import json
from pathlib import Path

import pytest

from eslams.artifacts import ArtifactValidator
from eslams.cli import main
from eslams.runner import RunConfig, Runner


def _run(root: Path, **kwargs):
    path = (
        Runner()
        .run(RunConfig("tic-tac-toe", seed=3, run_id="same", output_dir=root, **kwargs))
        .artifact_path
    )
    assert ArtifactValidator().validate(path) == []
    return path, json.loads((path / "manifest.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("created_at", "2001-01-01T00:00:00Z"),
        ("run_id", "another-run"),
        ("match_valid_for_scoring", False),
        ("per_case_run_valid", 1),
        ("aggregate_leaderboard_eligible", True),
        ("unexpected", 4),
        ("agent_version", "test-agent:2"),
        ("arena_version", "tic-tac-toe:2"),
        ("run_metadata", []),
        ("invalid_reason_codes", ["invalid_match"]),
        ("verification_level", "Unknown Label"),
        ("wrapper_version", None),
    ],
)
def test_validate_reconciles_runner_manifest(tmp_path, capsys, key, value):
    path, m = _run(tmp_path)
    if value is None:
        m.pop(key)
    else:
        m[key] = value
    (path / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    assert main(["validate", str(path), "--summary-json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["scoring_eligible"] is False
    assert any(key in error or "execution identity" in error for error in report["errors"])
    if key == "verification_level":
        assert report["verification_level"] == "Untrusted"


def test_different_execution_policies_have_independent_identities(tmp_path):
    configs = [
        {},
        {"runner_version": "test-runner:2"},
        {"eval_suite_version": "suite:2"},
        {"wrapper_version": "wrapper:2"},
        {"scoring_policy_version": "score:2"},
        {"time_budget_ms": 20000},
    ]
    manifests = [_run(tmp_path / str(i), **c)[1] for i, c in enumerate(configs)]
    assert len({m["artifact_id"] for m in manifests}) == len(configs)
    assert len({m["run_metadata"]["match_fingerprint"] for m in manifests}) == len(configs)
    same = _run(tmp_path / "repeat", scoring_policy_version="tic-tac-toe-score:1.0.0")[1]
    assert same["artifact_id"] == manifests[0]["artifact_id"]
    assert (
        same["run_metadata"]["match_fingerprint"]
        == manifests[0]["run_metadata"]["match_fingerprint"]
    )


def test_pre_digest_runner_fixture_is_still_valid():
    source = Path(__file__).resolve().parents[1] / "fixtures/artifacts/local_tic_tac_toe.eslams"
    assert ArtifactValidator().validate(source) == []
