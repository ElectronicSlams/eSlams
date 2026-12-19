"""Check schema publication with small local failures and normal bundles."""

import errno
import json
import os
import stat
from pathlib import Path

import pytest

from eslams.cli import main
from eslams.contracts.json_schema import (
    SCHEMA_BUNDLE_MANIFEST_FILENAME,
    export_schemas,
    schema_bundle_manifest,
    schema_filename,
)
from eslams.contracts.versions import schema_versions
from eslams.output_lock import output_lock
from eslams.runner import RunConfig, Runner


def _command(destination: Path) -> list[str]:
    return ["schemas", "export", "--out", str(destination)]


def _complete(destination: Path) -> None:
    files = list(destination.iterdir())
    assert len(files) == len(schema_versions()) + 1
    manifest = json.loads((destination / SCHEMA_BUNDLE_MANIFEST_FILENAME).read_text())
    assert manifest == schema_bundle_manifest(files)


@pytest.mark.parametrize("exists", [False, True])
def test_schema_cli_installs_complete_bundle_and_preserves_previous(tmp_path, exists):
    target = tmp_path / "target"
    if exists:
        target.mkdir()
    assert main(_command(target)) == 0
    _complete(target)
    before = {p.name: p.read_bytes() for p in target.iterdir()}
    assert main(_command(target)) == 1
    assert before == {p.name: p.read_bytes() for p in target.iterdir()}


@pytest.mark.parametrize("error", [errno.ENOSPC, errno.ENAMETOOLONG])
def test_schema_write_failure_is_retryable(tmp_path, monkeypatch, error):
    target = tmp_path / "bundle"
    original = Path.write_text
    calls = 0

    def fail(path, *args, **kwargs):
        nonlocal calls
        calls += 1
        assert not target.exists()
        if calls == 4:
            raise OSError(error, "fixture write failure")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_text", fail)
        assert main(_command(target)) == 1
    assert calls == 4
    assert not target.exists()
    assert not list(tmp_path.glob(".eslams-schemas-*"))
    assert main(_command(target)) == 0
    _complete(target)


def test_schema_manifest_interrupt_does_not_expose_partial_bundle(tmp_path, monkeypatch):
    target = tmp_path / "bundle"
    target.mkdir()

    def cancel(_):
        assert not list(target.iterdir())
        raise KeyboardInterrupt

    monkeypatch.setattr("eslams.contracts.json_schema.schema_bundle_manifest", cancel)
    with pytest.raises(KeyboardInterrupt):
        export_schemas(target)
    assert target.is_dir() and not list(target.iterdir())


def test_schema_cli_respects_existing_guard_and_unrelated_files(tmp_path):
    target = tmp_path / "target"
    with output_lock(tmp_path / ".target.eslams-output.lock"):
        assert main(_command(target)) == 1
    assert not target.exists()
    target.mkdir()
    notes = target / schema_filename(next(iter(schema_versions())))
    notes.write_text("preserve")
    assert main(_command(target)) == 1
    assert notes.read_text() == "preserve" and list(target.iterdir()) == [notes]


def test_cli_requires_separate_destination_and_api_supports_empty_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(_command(Path("."))) == 1
    assert not list(tmp_path.iterdir())
    files = export_schemas(Path("."))
    assert files[-1].name == SCHEMA_BUNDLE_MANIFEST_FILENAME
    _complete(tmp_path)


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes")
def test_private_schema_stage_and_members(tmp_path):
    target = tmp_path / "new" / "release" / "bundle"
    previous = os.umask(0)
    try:
        files = export_schemas(target)
    finally:
        os.umask(previous)
    for path in (target, target.parent, target.parent.parent):
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in files)


@pytest.mark.skipif(os.name != "posix", reason="POSIX path components")
def test_long_leaf_names_do_not_expand_temporary_names(tmp_path):
    if os.pathconf(tmp_path, "PC_NAME_MAX") < 245:
        pytest.skip("requires long filename support")
    result = Runner().run(
        RunConfig(arena_id="tic-tac-toe", seed=2, output_dir=tmp_path, archive=True)
    )
    archive = tmp_path / ("a" * 238 + ".eslams")
    archive.write_bytes(result.artifact_path.read_bytes())
    assert main(["validate", str(archive)]) == 0
    package = tmp_path / ("p" * 220)
    assert main(["artifact", "public-export", str(archive), "--out", str(package)]) == 0
    assert main(["replay", "validate-public", str(package)]) == 0
