"""Public exports take their permissions from the destination."""

import errno
import os
import stat
from pathlib import Path

import pytest

from eslams.cli import main
from eslams.output import write_text_file
from eslams.public_replay import export_public_replay
from eslams.publication_export import export_publication_bundle
from eslams.runner import RunConfig, Runner


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
@pytest.mark.parametrize("archive", [False, True])
@pytest.mark.parametrize("mask", [0o000, 0o022, 0o027, 0o077])
def test_public_cli_outputs_honor_current_mask(tmp_path: Path, archive: bool, mask: int):
    result = Runner().run(
        RunConfig(arena_id="tic-tac-toe", seed=8, output_dir=tmp_path, archive=archive)
    )
    source = result.artifact_path
    if not archive:
        (source / "public/public_manifest.json").chmod(0o700)
    view, public, bundle = (tmp_path / name for name in ["view.html", "public", "bundle"])
    previous = os.umask(mask)
    try:
        assert main(["replay", str(source), "--output", str(view)]) == 0
        assert main(["artifact", "public-export", str(source), "--out", str(public)]) == 0
        assert main([
            "publish", "export", "--kind", "uploaded-replay", "--artifact", str(source),
            "--out", str(bundle),
        ]) == 0
        private = write_text_file(tmp_path / "private", "private")
        assert stat.S_IMODE(private.stat().st_mode) == 0o600
    finally:
        assert os.umask(previous) == mask
    assert main(["publish", "validate", str(bundle), "--json"]) == 0
    for path in [view, public, bundle, *public.rglob("*"), *bundle.rglob("*")]:
        assert not path.name.endswith(".eslams-output.lock")
        expected = 0o755 if path.is_dir() else 0o644
        assert stat.S_IMODE(path.stat().st_mode) == expected & ~mask, path
    if not archive:
        assert stat.S_IMODE((source / "public/public_manifest.json").stat().st_mode) == 0o700


@pytest.mark.skipif(not hasattr(os, "setxattr"), reason="requires user metadata support")
def test_exports_copy_only_file_content(tmp_path: Path):
    source = Runner().run(
        RunConfig(arena_id="tic-tac-toe", seed=8, output_dir=tmp_path, archive=False)
    ).artifact_path
    member = source / "public/public_manifest.json"
    name = "user.eslams_test_note"
    try:
        os.setxattr(member, name, b"fixture")
    except OSError as exc:
        if exc.errno in {errno.EPERM, errno.ENOTSUP, errno.EACCES}:
            pytest.skip("user metadata unavailable on this filesystem")
        raise
    package = export_public_replay(source, tmp_path / "public")
    bundle = export_publication_bundle(
        kind="uploaded-replay", artifact=source, output_dir=tmp_path / "bundle"
    )
    assert os.getxattr(member, name) == b"fixture"
    for root in [package, bundle]:
        copies = list(root.rglob("public_manifest.json"))
        assert len(copies) == 1
        assert copies[0].read_bytes() == member.read_bytes()
        assert name not in os.listxattr(copies[0])
