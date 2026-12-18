"""Symlink loops on user paths must be clean errors, not tracebacks."""

from pathlib import Path

import pytest

from eslams.cli import main
from eslams.output import staged_directory, staged_file, write_text_file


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
    assert "error: symlink loop in path: " in err
    assert "Traceback" not in err

    assert main(_run_args(tmp_path / "self")) == 1
    err = capsys.readouterr().err
    assert "error: symlink loop in path: " in err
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
    assert "error: symlink loop in path: " in err
    assert "Traceback" not in err


def test_staging_helpers_report_symlink_loop_when_resolve_does_not_raise(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Python 3.13+ non-strict Path.resolve() returns without raising on loops."""
    (tmp_path / "ploop").symlink_to("ploop")
    original_resolve = Path.resolve

    def non_strict_resolve(self: Path, strict: bool = False) -> Path:
        try:
            return original_resolve(self, strict=strict)
        except RuntimeError as exc:
            if str(exc).startswith("Symlink loop from "):
                return self
            raise

    monkeypatch.setattr(Path, "resolve", non_strict_resolve)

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

    assert main(_run_args(tmp_path / "ploop" / "runs")) == 1
    err = capsys.readouterr().err
    assert "error: symlink loop in path: " in err
    assert "Traceback" not in err


def test_staged_outputs_allow_long_acyclic_symlink_chain(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    previous = target
    for index in range(45):
        link = tmp_path / f"link{index}"
        link.symlink_to(previous, target_is_directory=True)
        previous = link

    chain = tmp_path / "link44"
    output_dir = chain / "out"
    with staged_directory(output_dir) as staged:
        (staged / "ok.txt").write_text("ok", encoding="utf-8")
    assert (target / "out" / "ok.txt").read_text(encoding="utf-8") == "ok"

    output_file = chain / "file.txt"
    written = write_text_file(output_file, "hello")
    assert written == target / "file.txt"
    assert written.read_text(encoding="utf-8") == "hello"
