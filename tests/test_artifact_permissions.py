"""Permission policy for private runner bundles."""

import base64
import os
import stat
from pathlib import Path

import pytest

from eslams.artifacts import RUNNER_SIGNATURE_PATH, ArtifactValidator
from eslams.cli import main


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
@pytest.mark.parametrize("mask", [0o000, 0o022, 0o077])
@pytest.mark.parametrize("style", ["--archive", "--expanded"])
def test_runner_creates_private_bundles(tmp_path: Path, monkeypatch, mask: int, style: str):
    outer = tmp_path / "existing"
    outer.mkdir()
    outer.chmod(0o750)
    output = outer / "new" / "runs"
    monkeypatch.setenv(
        "RUNNER_ARTIFACT_SIGNING_PRIVATE_KEY",
        "base64:" + base64.b64encode(os.urandom(32)).decode("ascii"),
    )
    previous = os.umask(mask)
    try:
        args = [
            "run", "--arena", "tic-tac-toe", "--agent", "first-legal",
            "--opponent", "first-legal", "--output-dir", str(output), "--run-id", "sample",
            style,
        ]
        assert main(args) == 0
        assert main([*args, "--overwrite"]) == 0
    finally:
        assert os.umask(previous) == mask

    expanded = output / "sample.eslams.d"
    assert (expanded / RUNNER_SIGNATURE_PATH).is_file()
    assert (expanded / "traces/private_judge_trace.jsonl").is_file()
    archive = output / "sample.eslams"
    assert archive.is_file() == (style == "--archive")
    report = ArtifactValidator().validate_report(archive if archive.exists() else expanded)
    assert report.valid and report.signature.verified
    assert stat.S_IMODE(outer.stat().st_mode) == 0o750
    for path in outer.rglob("*"):
        if not path.is_symlink():
            expected = 0o700 if path.is_dir() else 0o600
            assert stat.S_IMODE(path.stat().st_mode) == expected, path
