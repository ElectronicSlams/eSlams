"""The same member contract applies before expanded and ZIP contents are read."""

import json
import unicodedata
import zipfile

import pytest

from eslams.artifacts import _file_entries
from eslams.cli import main
from eslams.runner import RunConfig, Runner
from eslams.zip_extract import PortableMemberNames, extract_archive, portable_member_path


def test_normal_directories_may_be_implicit_or_explicit(tmp_path):
    names = PortableMemberNames(3)
    assert names.add("docs/one.txt", directory=False) == "docs/one.txt"
    assert names.add("docs/", directory=True) == "docs"
    assert names.add("docs/two.txt", directory=False) == "docs/two.txt"
    with pytest.raises(ValueError, match="member-count"):
        names.add("docs/three.txt", directory=False)
    source = tmp_path / "source.zip"
    with zipfile.ZipFile(source, "w") as writer:
        writer.writestr("docs/", "")
        writer.writestr("docs/one.txt", "fixture")
    dest = tmp_path / "out"
    extract_archive(source, dest)
    assert _file_entries(dest)[0]["path"] == "docs/one.txt"


@pytest.mark.parametrize(("first", "second"), [
    ("Notes.txt", "notes.txt"),
    ("Notes/one.txt", "notes/two.txt"),
    ("I.txt", "ı.txt"),
])
def test_components_have_one_portable_spelling(first, second):
    names = PortableMemberNames(10)
    names.add(first, directory=False)
    with pytest.raises(ValueError, match="aliased"):
        names.add(second, directory=False)


@pytest.mark.parametrize("name", ["NOTE~1.TXT", "DOCUME~3", "NUL.txt", "LPT²"])
def test_reserved_windows_component_contract(name):
    with pytest.raises(ValueError, match="unsafe"):
        portable_member_path("docs/" + name)


def test_only_nfc_spelling_is_admitted_before_identity_is_computed():
    canonical = "notes/café.txt"
    assert portable_member_path(canonical) == canonical
    with pytest.raises(ValueError, match="NFC"):
        portable_member_path(unicodedata.normalize("NFD", canonical))


def test_expanded_cli_validates_all_names_including_detached_directory(tmp_path, capsys):
    run = Runner().run(RunConfig("tic-tac-toe", output_dir=tmp_path))
    assert main(["validate", str(run.artifact_path), "--summary-json"]) == 0
    assert json.loads(capsys.readouterr().out)["valid"]
    notes = run.artifact_path / "signatures"
    notes.mkdir(exist_ok=True)
    (notes / "NOTES~1.TXT").write_text("fixture", encoding="utf-8")
    assert main(["validate", str(run.artifact_path), "--summary-json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert not report["valid"] and "unsafe" in report["errors"][0]
