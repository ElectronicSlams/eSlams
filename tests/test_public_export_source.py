import json
import shutil
from pathlib import Path

import pytest

from eslams.artifacts import ArtifactValidator
from eslams.cli import main
from eslams.public_replay import export_public_replay, validate_public_replay
from eslams.publication_export import export_publication_bundle, validate_publication_bundle
from eslams.runner import RunConfig, Runner

ROOT = Path(__file__).resolve().parents[1]
MINIMAL = ROOT / "fixtures/artifacts/uploaded_replay_minimal.eslams"


def test_cli_export_checks_source_before_installing_destination(tmp_path, capsys):
    source = Runner().run(RunConfig("tic-tac-toe", output_dir=tmp_path / "runs")).artifact_path
    (source / "scores/metrics.json").rename(tmp_path / "metrics.json")
    destination = tmp_path / "package"
    assert main(["artifact", "public-export", str(source), "--out", str(destination)]) == 1
    assert "source artifact failed validation" in capsys.readouterr().err
    assert not destination.exists()


def test_public_targets_reflect_actual_members_and_source_profile(tmp_path):
    package = export_public_replay(MINIMAL, tmp_path / "public")
    manifest = json.loads((package / "manifest.json").read_text())
    assert (
        manifest["source_artifact_id"]
        == ArtifactValidator().validate_report(MINIMAL, profile="auto").artifact_id
    )
    assert manifest["source_validation_status"] == "valid"
    assert manifest["source_profile"] == "public_replay_package"
    assert "created_at" not in manifest
    assert "public_reasoning" not in manifest["public_exports"]
    assert all((package / value).is_file() for value in manifest["public_exports"].values())
    assert validate_public_replay(package)["valid"]
    manifest["public_exports"]["public_reasoning"] = "public_reasoning/reasoning.jsonl"
    (package / "manifest.json").write_text(json.dumps(manifest))
    assert (
        "missing public_exports target for public_reasoning"
        in validate_public_replay(package)["errors"]
    )


def test_uploaded_package_cli_publishes_a_valid_evidence_only_bundle(tmp_path, capsys):
    bundle = tmp_path / "upload"
    assert (
        main(
            [
                "publish",
                "export",
                "--kind",
                "uploaded-replay",
                "--artifact",
                str(MINIMAL),
                "--out",
                str(bundle),
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert main(["publish", "validate", str(bundle), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["valid"]
    row = json.loads((bundle / "proof_index.jsonl").read_text())
    for field in (
        "per_case_run_valid",
        "per_case_scoring_eligible",
        "proof_row_publication_eligible",
        "aggregate_leaderboard_eligible",
    ):
        assert row[field] is False


def test_same_match_with_reversed_input_names_has_identical_bytes(tmp_path):
    runs = [
        Runner()
        .run(
            RunConfig(
                "tic-tac-toe", seed=3, run_id="same", archive=True, output_dir=tmp_path / name
            )
        )
        .artifact_path
        for name in ("first", "second")
    ]
    assert len({ArtifactValidator().validate_report(path).artifact_id for path in runs}) == 1
    outputs = []
    for index, order in enumerate((runs, runs[::-1])):
        folder = tmp_path / f"input-{index}"
        folder.mkdir()
        for name, path in zip(("a.eslams", "b.eslams"), order, strict=True):
            shutil.copyfile(path, folder / name)
        bundle = export_publication_bundle(
            kind="uploaded-replay", artifacts_dir=folder, output_dir=tmp_path / f"bundle-{index}"
        )
        assert validate_publication_bundle(bundle)["valid"]
        outputs.append(
            {p.relative_to(bundle): p.read_bytes() for p in bundle.rglob("*") if p.is_file()}
        )
    assert outputs[0] == outputs[1]


def test_post_export_validation_failure_keeps_staging_private(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "eslams.publication_export.validate_publication_bundle",
        lambda p: {"valid": False, "errors": ["fixture validation error"]},
    )
    target = tmp_path / "unpublished"
    with pytest.raises(ValueError, match="fixture validation error"):
        export_publication_bundle(kind="uploaded-replay", artifact=MINIMAL, output_dir=target)
    assert not target.exists()
