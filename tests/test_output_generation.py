"""Check complete latest generations across ordinary runs and interrupted installs."""

import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import eslams.latest as latest
from eslams.artifacts import ArtifactValidator
from eslams.cli import main
from eslams.path_install import install
from eslams.publication_export import export_publication_bundle
from eslams.runner import RunConfig, Runner


def _run(root: Path, name: str, *, archive=True, overwrite=False, arena="tic-tac-toe"):
    return Runner().run(RunConfig(
        arena_id=arena, run_id=name, output_dir=root, archive=archive, overwrite=overwrite,
    ))


def _pair(root: Path) -> str:
    archive = (root / "latest.eslams").resolve(strict=True)
    expanded = (root / "latest.eslams.d").resolve(strict=True)
    assert archive == expanded.with_suffix("")
    assert archive.is_file() and expanded.is_dir()
    return archive.stem


def test_one_pointer_commits_a_complete_generation(tmp_path, monkeypatch):
    _run(tmp_path, "first")
    original = latest.install
    changes = []

    def observe(source, target, prior, incoming):
        changes.append((target.name, _pair(tmp_path)))
        original(source, target, prior, incoming)
        changes.append((target.name, _pair(tmp_path)))

    monkeypatch.setattr(latest, "install", observe)
    _run(tmp_path, "second")
    assert changes == [("current", "first"), ("current", "second")]


def test_interrupt_before_switch_preserves_old_pair_and_new_explicit_run(tmp_path, monkeypatch):
    _run(tmp_path, "first")

    def interrupt(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(latest, "install", interrupt)
    with pytest.raises(KeyboardInterrupt):
        _run(tmp_path, "second")
    assert _pair(tmp_path) == "first"
    assert ArtifactValidator().validate(tmp_path / "second.eslams") == []


def test_legacy_direct_link_migration_retains_previous_pair_until_switch(tmp_path, monkeypatch):
    result = _run(tmp_path / "input", "old")
    root = tmp_path / "legacy"
    root.mkdir()
    shutil.copyfile(result.artifact_path, root / result.artifact_path.name)
    shutil.copytree(result.expanded_path, root / result.expanded_path.name)
    (root / "latest.eslams").symlink_to(result.artifact_path.name)
    (root / "latest.eslams.d").symlink_to(result.expanded_path.name, target_is_directory=True)
    original = latest.install

    def observe(*args):
        assert _pair(root) == "old"
        original(*args)

    monkeypatch.setattr(latest, "install", observe)
    _run(root, "new")
    assert _pair(root) == "new"


def test_concurrent_runs_choose_both_aliases_from_one_generation(tmp_path):
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda i: _run(tmp_path, f"run{i}"), range(8)))
    assert _pair(tmp_path) in {result.run_id for result in results}


@pytest.mark.parametrize("native", [True, False])
def test_expanded_overwrite_retires_matching_package_before_publication(
    tmp_path, monkeypatch, native,
):
    if not native:
        monkeypatch.setattr("eslams.path_install._rename", lambda *a, **kw: False)
    root = tmp_path / "runs"
    initial = _run(root, "demo")
    assert main([
        "run", "--arena", "connect-four", "--run-id", "demo", "--expanded", "--overwrite",
        "--output-dir", str(root), "--agent", "first-legal", "--opponent", "first-legal",
    ]) == 0
    assert not initial.artifact_path.exists()
    assert not (root / "latest.eslams").is_symlink()
    assert (root / "latest.eslams.d").resolve(strict=True) == initial.expanded_path
    manifest = json.loads((initial.expanded_path / "manifest.json").read_text())
    bundle = export_publication_bundle(
        kind="uploaded-replay", artifacts_dir=root, output_dir=tmp_path / "public",
    )
    assert json.loads((bundle / "proof_index.jsonl").read_text())["artifact_id"] == (
        manifest["artifact_id"]
    )
    _run(root, "demo", overwrite=True)
    assert _pair(root) == "demo"


def test_failed_retirement_restores_earlier_package(tmp_path, monkeypatch):
    before = _run(tmp_path, "demo")
    original = os.replace
    contents = before.artifact_path.read_bytes()

    def fail(source, target):
        if Path(source).name == "payload.eslams.d":
            raise OSError("interrupted installation")
        original(source, target)

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="interrupted installation"):
        _run(tmp_path, "demo", archive=False, overwrite=True)
    assert before.artifact_path.read_bytes() == contents
    assert _pair(tmp_path) == "demo"


def test_unconfirmed_destination_is_preserved(tmp_path):
    source, output = tmp_path / "new", tmp_path / "old"
    source.write_bytes(b"new")
    output.write_bytes(b"old")
    with pytest.raises(FileExistsError, match="changed"):
        install(source, output, tmp_path.lstat(), source.lstat())
    assert source.read_bytes() == b"new" and output.read_bytes() == b"old"


def test_latest_name_is_reserved_before_writing(tmp_path):
    with pytest.raises(ValueError, match="run_id"):
        _run(tmp_path, "LaTeSt")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(("phase", "expected"), [("before", "first"), ("after", "second")])
def test_abrupt_child_exit_at_pointer_switch_keeps_pair(tmp_path, phase, expected):
    _run(tmp_path, "first")
    script = '''
import os
import sys
from pathlib import Path

from eslams import latest
from eslams.runner import RunConfig, Runner

install = latest.install
def stop(source, target, previous, incoming):
    assert target.name == "current"
    if sys.argv[2] == "after":
        install(source, target, previous, incoming)
    os._exit(71)

latest.install = stop
Runner().run(RunConfig(
    arena_id="tic-tac-toe", run_id="second", archive=True, output_dir=Path(sys.argv[1]),
))
'''
    child = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path), phase], timeout=30, check=False,
    )
    assert child.returncode == 71
    assert _pair(tmp_path) == expected
    for name in ("latest.eslams", "latest.eslams.d"):
        assert ArtifactValidator().validate(tmp_path / name) == []
