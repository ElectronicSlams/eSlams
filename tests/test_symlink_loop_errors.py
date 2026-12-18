"""Symlink loops on user paths must be clean errors, not tracebacks."""

from pathlib import Path

import pytest

from eslams.cli import main
from eslams.output import staged_directory, staged_file


def _run_args(output_dir: Path) -> list[str]:
    return [
        "run",
        "--arena",
        "tic-tac-toe",
        "--agent",
        "first-legal",
        "--opponent",
        "first-legal",
        "--run-id",
        "x1",
        "--output-dir",
        str(output_dir),
    ]


def test_staged_outputs_reject_parent_symlink_loop(tmp_path: Path) -> None:
    (tmp_path / "ploop").symlink_to("ploop")

    with (
        pytest.raises(ValueError, match="symlink loop"),
        staged_directory(tmp_path / "ploop" / "out"),
    ):
        pytest.fail("symlink loop reached the directory writer")

    with (
        pytest.raises(ValueError, match="symlink loop"),
        staged_file(tmp_path / "ploop" / "file.txt"),
    ):
        pytest.fail("symlink loop reached the file writer")


def test_cli_run_reports_symlink_loop_as_clean_error(tmp_path: Path, capsys) -> None:
    (tmp_path / "ploop").symlink_to("ploop")
    (tmp_path / "self").symlink_to("self")

    assert main(_run_args(tmp_path / "ploop" / "runs")) == 1
    err = capsys.readouterr().err
    assert "error: symlink loop in path: Symlink loop from" in err
    assert "Traceback" not in err

    assert main(_run_args(tmp_path / "self")) == 1
    err = capsys.readouterr().err
    assert "error: " in err
    assert "Traceback" not in err


def test_cli_fixtures_reports_symlink_loop_as_clean_error(tmp_path: Path, capsys) -> None:
    (tmp_path / "ploop").symlink_to("ploop")

    assert (
        main(
            [
                "fixtures",
                "replay",
                "--kind",
                "uploaded-smoke",
                "--out",
                str(tmp_path / "ploop" / "bundle"),
            ]
        )
        == 1
    )
    err = capsys.readouterr().err
    assert err.startswith("error: ")
    assert "symlink loop" in err
    assert "Traceback" not in err
