import json
import os
import shutil
from pathlib import Path

import pytest

from eslams.artifacts import ArtifactValidator
from eslams.cli import main
from eslams.publication_export import validate_publication_bundle
from eslams.zip_extract import PortableMemberNames, extract_archive, portable_member_path

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def bundle(tmp_path):
    sample = ROOT / "sample_runs/model_eval_sample/publication_bundle"
    copy = shutil.copytree(sample, tmp_path / "copy")
    assert validate_publication_bundle(copy)["valid"]
    return copy


@pytest.mark.parametrize("name", ["extra.txt", ".extra", "additional/files/notice.txt"])
def test_publish_validate_requires_an_exact_inventory(bundle, name, capsys):
    path = bundle / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("additional information", encoding="utf-8")
    assert main(["publish", "validate", str(bundle), "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert any(f"unlisted object in bundle: {name}" in e for e in report["errors"])


def test_unlisted_empty_directory_is_reported(bundle):
    (bundle / "extra").mkdir()
    assert "unlisted object in bundle: extra" in validate_publication_bundle(bundle)["errors"]


@pytest.mark.parametrize("alias", ["exact", "case"])
def test_object_table_counts_each_object_once(bundle, alias):
    file = bundle / "object_manifest.json"
    value = json.loads(file.read_text(encoding="utf-8"))
    row = dict(value["objects"][0])
    if alias == "case":
        row["path"] = row["path"].upper()
    value["objects"].append(row)
    file.write_text(json.dumps(value), encoding="utf-8")
    report = validate_publication_bundle(bundle)
    assert any("aliased or duplicate" in e for e in report["errors"])
    assert report["object_count"] == len(value["objects"]) - 1


@pytest.mark.parametrize(
    "key,value",
    [
        ("artifact_id", "sha256:" + "a" * 12),
        ("artifact_id", "sha256:" + "A" * 64),
        ("artifact_id", "sha256:" + "a" * 64),
        ("run_id", "different-run"),
    ],
)
def test_proof_identity_is_bound_to_the_recorded_replay(bundle, key, value):
    path = bundle / "proof_index.jsonl"
    proof = json.loads(path.read_text(encoding="utf-8"))
    proof[key] = value
    if key == "artifact_id":
        proof["artifact"] = value
    path.write_text(json.dumps(proof) + "\n", encoding="utf-8")
    errors = validate_publication_bundle(bundle)["errors"]
    assert any("does not match the replay" in e for e in errors)


def test_bundle_limit_checked_before_opening_control_file(bundle, monkeypatch):
    monkeypatch.setattr("eslams.bundle_inventory.MAX_METADATA_BYTES", 1)
    monkeypatch.setattr(Path, "read_text", lambda *args, **kwargs: pytest.fail("unexpected read"))
    assert "byte limit" in validate_publication_bundle(bundle)["errors"][0]


def test_size_mismatch_never_hashes_the_mismatched_object(bundle, monkeypatch):
    from eslams import publication_export

    original = publication_export.sha256_file
    file = bundle / "object_manifest.json"
    manifest = json.loads(file.read_text(encoding="utf-8"))
    row = manifest["objects"][0]
    row["bytes"] = False
    file.write_text(json.dumps(manifest), encoding="utf-8")

    def verify(path):
        assert path != bundle / row["path"]
        return original(path)

    monkeypatch.setattr(publication_export, "sha256_file", verify)
    assert any("object size mismatch" in e for e in validate_publication_bundle(bundle)["errors"])


@pytest.mark.parametrize(
    "name",
    [
        "CON .txt",
        "CONIN$",
        "CONOUT$.txt",
        "LPT0",
        "COM0",
        "COM¹.txt",
        "LPT².md",
        "COM³",
        "report.",
        "re\u200bport.json",
        "d\u0430ta.json",
    ],
)
def test_portability_rejects_reserved_and_ambiguous_names(name):
    with pytest.raises(ValueError, match="unsafe"):
        portable_member_path(name)


@pytest.mark.parametrize("first,second", [("Data/one", "data/two"), ("café", "cafe\u0301/two")])
def test_portability_checks_every_ancestor(first, second):
    names = PortableMemberNames()
    names.add(first)
    with pytest.raises(ValueError, match="aliased"):
        names.add(second)


def test_regular_files_have_single_ownership_in_both_trees(tmp_path, bundle):
    expanded = tmp_path / "source.eslams.d"
    expanded.mkdir()
    extract_archive(ROOT / "fixtures/artifacts/local_tic_tac_toe.eslams", expanded)
    assert ArtifactValidator().validate(expanded) == []
    try:
        os.link(expanded / "manifest.json", tmp_path / "extra-copy")
        os.link(bundle / "proof_index.jsonl", tmp_path / "extra-proof")
    except OSError:
        pytest.skip("hard links unavailable")
    assert any("hard link" in msg for msg in ArtifactValidator().validate(expanded))
    assert any("without links" in msg for msg in validate_publication_bundle(bundle)["errors"])
