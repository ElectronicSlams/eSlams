import json

import pytest

from eslams.artifacts import ArtifactValidator, _file_entries
from eslams.cli import main
from eslams.runner import RunConfig, Runner


@pytest.mark.parametrize("table", ["files", "unhashed_files"])
@pytest.mark.parametrize(
    "field,value",
    [
        ("bytes", None),
        ("bytes", False),
        ("bytes", -1),
        ("bytes", "12"),
        ("bytes", 10**15),
        ("sha256", None),
        ("sha256", True),
        ("sha256", "unknown"),
    ],
)
def test_file_tables_require_digest_and_exact_size(tmp_path, table, field, value):
    artifact = Runner().run(RunConfig("tic-tac-toe", output_dir=tmp_path)).artifact_path
    path = artifact / "manifest.json"
    manifest = json.loads(path.read_text())
    entry = manifest[table][0]
    if value is None:
        del entry[field]
    else:
        entry[field] = value
    path.write_text(json.dumps(manifest))
    report = ArtifactValidator().validate_report(artifact)
    assert not report.valid and not report.scoring_eligible
    message = "byte count mismatch" if field == "bytes" else "hash mismatch"
    assert any(message in error and entry["path"] in error for error in report.errors)


def test_only_designated_detached_record_is_excluded_from_member_inventory(tmp_path):
    folder = tmp_path / "signatures"
    folder.mkdir()
    (folder / "notes.txt").write_text("ordinary inventory fixture")
    assert [row["path"] for row in _file_entries(tmp_path)] == ["signatures/notes.txt"]


def test_cli_validates_declared_empty_member_and_rejects_duplicate_timing(tmp_path, capsys):
    artifact = Runner().run(RunConfig("tic-tac-toe", output_dir=tmp_path)).artifact_path
    assert main(["validate", str(artifact)]) == 0
    capsys.readouterr()
    path = artifact / "manifest.json"
    manifest = json.loads(path.read_text())
    assert any(row["bytes"] == 0 for row in manifest["files"])
    manifest["unhashed_files"] *= 2
    path.write_text(json.dumps(manifest))
    assert main(["validate", str(artifact)]) == 1
    assert "duplicate manifest path" in capsys.readouterr().out
