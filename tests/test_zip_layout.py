"""Use ordinary ZIP writers and injected reader faults, with no corrupt fixtures."""

from __future__ import annotations

import io
import json
import zipfile
import zlib

import pytest

from eslams.cli import main
from eslams.runner import RunConfig, Runner
from eslams.zip_extract import extract_archive
from eslams.zip_layout import ArchiveReadError, validate_layout


class StreamingFile(io.BytesIO):
    def seek(self, *args):
        raise io.UnsupportedOperation("stream")


@pytest.mark.parametrize("compression", [zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED])
@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("wide", [False, True])
def test_normal_archives_round_trip(tmp_path, compression, streaming, wide):
    content = b"fixture line\n" * 11000
    target = StreamingFile() if streaming else io.BytesIO()
    with zipfile.ZipFile(target, "w", compression=compression) as writer:
        with writer.open("docs/café.txt", "w", force_zip64=wide) as member:
            member.write(content)
        writer.writestr("empty.txt", b"")
    source = tmp_path / "ordinary.zip"
    source.write_bytes(target.getvalue())
    dest = tmp_path / "out"
    extract_archive(source, dest)
    assert (dest / "docs/café.txt").read_bytes() == content
    assert (dest / "empty.txt").read_bytes() == b""


def test_single_disk_zip64_end_and_directory_use_the_same_count(tmp_path, monkeypatch):
    monkeypatch.setattr(zipfile, "ZIP_FILECOUNT_LIMIT", 1)
    monkeypatch.setattr(zipfile, "ZIP64_LIMIT", 50)
    source = tmp_path / "ordinary.zip"
    with zipfile.ZipFile(source, "w") as writer:
        writer.writestr("one.txt", "fixture" * 12)
        writer.writestr("two.txt", "two")
    extract_archive(source, tmp_path / "out")
    assert (tmp_path / "out/two.txt").read_text() == "two"


def test_archive_profile_has_no_comment(tmp_path):
    source = tmp_path / "note.zip"
    with zipfile.ZipFile(source, "w") as writer:
        writer.writestr("one.txt", "one")
        writer.comment = b"fixture note"
    with pytest.raises(ArchiveReadError, match="comment"):
        extract_archive(source, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_reader_checks_the_directory_count_against_supplied_records(tmp_path, monkeypatch):
    source = tmp_path / "ordinary.zip"
    with zipfile.ZipFile(source, "w") as writer:
        writer.writestr("one.txt", "one")
    with zipfile.ZipFile(source) as reader:
        monkeypatch.setattr(reader, "infolist", lambda: [])
        with pytest.raises(ArchiveReadError, match="entry count"):
            validate_layout(reader, archive_limit=1024)


@pytest.mark.parametrize("failure", [zlib.error, zipfile.BadZipFile, EOFError, NotImplementedError])
def test_reader_errors_are_cli_diagnostics_without_partial_exports(
    failure, tmp_path, monkeypatch, capsys,
):
    run = Runner().run(RunConfig("tic-tac-toe", archive=True, output_dir=tmp_path))
    source = str(run.artifact_path)
    assert main(["validate", source, "--summary-json"]) == 0
    assert json.loads(capsys.readouterr().out)["valid"]

    def unavailable(*args, **kwargs):
        raise failure("fixture-only diagnostic")

    monkeypatch.setattr("eslams.zip_layout._check_deflate", unavailable)
    assert main(["validate", source, "--summary-json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert not report["valid"] and "ZIP" in report["errors"][0]
    html, public = tmp_path / "view.html", tmp_path / "public"
    assert main(["replay", source, "--output", str(html)]) != 0
    assert main(["artifact", "public-export", source, "--out", str(public)]) != 0
    log = capsys.readouterr()
    assert "Traceback" not in log.err and "fixture-only" not in log.out + log.err
    assert not html.exists() and not public.exists()
