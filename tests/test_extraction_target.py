"""Normal writer fixtures verify private creation and parent handle use."""

import os
import stat
import zipfile
from pathlib import Path

import pytest

from eslams import extraction_target
from eslams.zip_extract import extract_archive


def _fixture(source):
    with zipfile.ZipFile(source, "w") as writer:
        writer.writestr("docs/", "")
        for name, mode in (("one", 0o600), ("two", 0o400), ("three", 0o644)):
            member = zipfile.ZipInfo(f"docs/notes/{name}.txt")
            member.external_attr = (stat.S_IFREG | mode) << 16
            writer.writestr(member, name)


def test_regular_members_round_trip_inside_an_existing_parent(tmp_path):
    source = tmp_path / "input.zip"
    _fixture(source)
    root = tmp_path / "output"
    root.mkdir()
    extract_archive(source, root)
    notes = root / "docs/notes"
    assert {f.name: f.read_text() for f in notes.iterdir()} == {
        "one.txt": "one", "two.txt": "two", "three.txt": "three",
    }


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_creation_permissions_are_bounded_before_any_write(tmp_path):
    source = tmp_path / "input.zip"
    _fixture(source)
    root = tmp_path / "output"
    old_mask = os.umask(0)
    try:
        extract_archive(source, root)
    finally:
        os.umask(old_mask)
    notes = root / "docs/notes"
    assert [stat.S_IMODE(p.stat().st_mode) for p in [root, root / "docs", notes]] == [0o700] * 3
    for name, mode in (("one", 0o600), ("two", 0o400), ("three", 0o600)):
        assert stat.S_IMODE((notes / f"{name}.txt").stat().st_mode) == mode


@pytest.mark.skipif(not extraction_target._RELATIVE_IO, reason="directory descriptors")
def test_member_operations_are_relative_to_open_directory_descriptors(tmp_path, monkeypatch):
    source = tmp_path / "input.zip"
    _fixture(source)
    original = os.open
    calls = []

    def record(path, flags, mode=0o777, *, dir_fd=None):
        if dir_fd is not None:
            assert stat.S_ISDIR(os.fstat(dir_fd).st_mode)
            assert len(Path(path).parts) == 1
            assert flags & os.O_NOFOLLOW
            calls.append((path, flags))
        return original(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(extraction_target.os, "open", record)
    extract_archive(source, tmp_path / "output")
    assert any(name == "notes" and flags & os.O_DIRECTORY for name, flags in calls)
    assert sum(bool(flags & os.O_EXCL) for _, flags in calls) == 3
