import errno
import json
import shutil
from pathlib import Path

import pytest

from eslams.artifact_inputs import artifact_inputs
from eslams.cli import main
from eslams.official import merge_official_results
from eslams.publication_export import validate_publication_bundle
from eslams.runner import RunConfig, Runner
from eslams.zip_extract import extract_archive

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/artifacts"
LOCAL = FIXTURES / "local_tic_tac_toe.eslams"


def test_cli_merge_and_export_include_nested_backups_with_portable_names(tmp_path, capsys):
    runs = tmp_path / "runs"
    nested = runs / "other"
    nested.mkdir(parents=True)
    shutil.copyfile(LOCAL, runs / "latest.eslams-backup.eslams")
    shutil.copyfile(FIXTURES / "official_unsigned.eslams", nested / "more.ESLAMS")
    output = tmp_path / "merged.json"
    assert main(["official", "merge", str(runs), "--out", str(output)]) == 0
    capsys.readouterr()
    first = output.read_bytes()
    merged = json.loads(first)
    assert merged["case_counts"]["total"] == 2
    assert all(r["artifact"] == r["artifact_id"] for r in merged["rows"])
    assert str(tmp_path).encode() not in first
    (nested / "more.ESLAMS").rename(runs / "alternate.eslams")
    assert merge_official_results(runs, tmp_path / "rerun.json").read_bytes() == first
    bundle = tmp_path / "bundle"
    assert (
        main(
            [
                "publish",
                "export",
                "--kind",
                "uploaded-replay",
                "--artifacts",
                str(runs),
                "--out",
                str(bundle),
            ]
        )
        == 0
    )
    assert validate_publication_bundle(bundle)["valid"]
    assert len((bundle / "proof_index.jsonl").read_text(encoding="utf-8").splitlines()) == 2


def test_duplicate_order_is_posix_lexical_and_reserved_names_are_exact(tmp_path):
    for name in ("Latest.ESLAMS", "B.eslams", "a.eslams"):
        shutil.copyfile(LOCAL, tmp_path / name)
    with pytest.warns(UserWarning, match="reserved latest"):
        assert artifact_inputs(directory=tmp_path) == [(tmp_path / "B.eslams").resolve()]


def test_conflicting_copies_do_not_silently_choose_by_name(tmp_path):
    runs = tmp_path / "inputs"
    runs.mkdir()
    for stem in ("a", "b"):
        folder = runs / (stem + ".eslams.d")
        folder.mkdir()
        extract_archive(LOCAL, folder)
        manifest = folder / "manifest.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["run_metadata"]["display_name"] = stem
        manifest.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="conflicting manifest or signature"):
        merge_official_results(runs, tmp_path / "result.json")
    assert not (tmp_path / "result.json").exists()


def test_overwritten_expanded_sibling_cannot_be_shadowed_by_old_archive(tmp_path):
    archive = tmp_path / "match.eslams"
    shutil.copyfile(LOCAL, archive)
    expanded = tmp_path / "match.eslams.d"
    expanded.mkdir()
    extract_archive(FIXTURES / "official_unsigned.eslams", expanded)
    with pytest.raises(ValueError, match="conflicting archive and expanded"):
        artifact_inputs(directory=tmp_path)


def test_scan_warns_and_keeps_regular_sibling(tmp_path):
    runs = tmp_path / "inputs"
    result = Runner().run(RunConfig("tic-tac-toe", run_id="ok", output_dir=runs))
    link = runs / "ok.eslams"
    try:
        link.symlink_to("unavailable")
    except OSError:
        pytest.skip("no symlink support")
    with pytest.warns(UserWarning, match="non-regular artifact"):
        assert artifact_inputs(directory=runs) == [result.artifact_path]
    with pytest.warns(UserWarning, match="non-regular artifact"):
        assert (
            main(
                [
                    "publish",
                    "export",
                    "--kind",
                    "uploaded-replay",
                    "--artifacts",
                    str(runs),
                    "--out",
                    str(tmp_path / "published"),
                ]
            )
            == 0
        )


def test_validate_returns_structured_path_loop_error(tmp_path, capsys, monkeypatch):
    target = tmp_path / "input.eslams"
    original = Path.stat

    def unavailable(path, *args, **kwargs):
        if path == target:
            raise OSError(errno.ELOOP, "unresolvable fixture")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", unavailable)
    assert main(["validate", str(target), "--summary-json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert not report["valid"] and "symlink loop" in report["errors"][0]
