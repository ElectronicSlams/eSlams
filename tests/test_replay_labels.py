"""Render public labels without changing the values held in a run."""

import json
from pathlib import Path

import pytest

from eslams import RunConfig, Runner, artifacts, public_replay, publication_export
from eslams.display_text import escaped_controls, replay_filename
from eslams.hashing import canonical_json
from eslams.replay import _read_replay_events, _script_json, _write_replay, render_replay_html


@pytest.mark.parametrize("module", [artifacts, public_replay, publication_export])
def test_jsonl_escapes_formatting_and_line_separators(module, tmp_path: Path) -> None:
    path = tmp_path / "rows.jsonl"
    label = "نور\u200e"
    rows = [
        {"winner": label, "scores": {label: 1}},
        {"note": "café\u2028second\u0085third\u2029last", "valid_for_scoring": False},
    ]
    module._write_jsonl(path, rows)
    raw = path.read_text(encoding="utf-8")
    assert "نور" in raw and "café" in raw
    assert all(mark not in raw for mark in "\u200e\u2028\u0085\u2029")
    assert [json.loads(line) for line in raw.splitlines()] == rows
    assert canonical_json(rows[0]) == '{"scores":{"نور\u200e":1},"winner":"نور\u200e"}'


def test_formatting_in_embedded_replay_keeps_original_values(tmp_path: Path) -> None:
    name = "נועם\u200e"
    events = [{"active_player": name, "scores": {name: 1, "نور": 0}}]
    scoring = {"public_winner": name}
    output = _write_replay(tmp_path / "viewer.html", events, scoring=scoring)
    text = output.read_text(encoding="utf-8")
    assert "\u200e" not in text
    for value in (events, scoring):
        encoded = _script_json(value)
        assert encoded in text
        assert json.loads(encoded) == value
    assert escaped_controls("ASCII") == "ASCII"


def test_legacy_jsonl_uses_actual_newlines_as_record_boundaries(tmp_path: Path) -> None:
    path = tmp_path / "replay/replay_events.jsonl"
    path.parent.mkdir()
    event = {"note": "line\u2028break"}
    path.write_text(canonical_json(event) + "\n", encoding="utf-8")
    assert _read_replay_events(tmp_path) == [event]


def test_render_infers_visible_name_and_respects_requested_output(tmp_path: Path) -> None:
    run = Runner().run(RunConfig(arena_id="tic-tac-toe", output_dir=tmp_path, archive=True))
    artifact = tmp_path / "résumé\u200e.eslams"
    artifact.write_bytes(run.artifact_path.read_bytes())
    result = render_replay_html(artifact)
    assert result.name == "résumé-u200e-.replay.html"
    assert "Content validated" in result.read_text(encoding="utf-8")
    output = tmp_path / "chosen.html"
    assert render_replay_html(artifact, output) == output


def test_public_export_preserves_legacy_rows_and_line_endings(tmp_path: Path, monkeypatch) -> None:
    # Simulate a previous writer that left ordinary text formatting in its output.
    def write_legacy(path, rows):
        if path.name == "replay_events.jsonl":
            rows[0]["public_state"]["status"] = "début\u200e"
        path.write_bytes(b"".join(canonical_json(row).encode() + b"\r\n" for row in rows))

    with monkeypatch.context() as patch:
        patch.setattr(public_replay, "_write_jsonl", write_legacy)
        source = public_replay.create_uploaded_smoke_fixture(tmp_path / "original")
    assert public_replay.validate_public_replay(source)["valid"]
    package = public_replay.export_public_replay(source, tmp_path / "export")
    assert public_replay.validate_public_replay(package)["valid"]
    member = "replay/replay_events.jsonl"
    before, after = ((root / member).read_bytes() for root in (source, package))
    assert "\u200e".encode() in before
    assert after == before.replace("\u200e".encode(), rb"\u200e")
    assert after.endswith(b"\r\n")
    assert json.loads(before) == json.loads(after)


def test_long_inferred_names_stay_distinct_and_fit_one_component() -> None:
    common = "日" * 80
    one, two = (replay_filename(common + suffix) for suffix in ("a", "b"))
    assert one != two
    assert all(len(name.encode()) <= 255 and name.endswith(".replay.html") for name in (one, two))
