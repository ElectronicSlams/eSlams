"""Exercise plain text, structured output and the checked-in Markdown renderer."""

import importlib.util
import json
from html import unescape
from pathlib import Path

import pytest

from eslams import catalogue, cli
from eslams.display import line_text
from eslams.providers import ModelCapabilities, ProviderRegistry

NAMES = ["a|b", "a`b", "line\nbreak", "two words", "a\tb", "café", "m=2", "מ"]


@pytest.fixture
def fixture_registry(monkeypatch):
    rows = {
        ("openai", name): ModelCapabilities.from_mapping({"provider": "openai", "model": name})
        for name in NAMES
    }
    registry = ProviderRegistry(rows, {"openai": "OpenAI"})
    monkeypatch.setattr(cli, "load_provider_registry", lambda: registry)
    monkeypatch.setattr(catalogue, "load_provider_registry", lambda: registry)
    return registry


@pytest.mark.parametrize("char", ["\x1b", "\u202e", "\u2066", "\u2028", "\r", "\x7f"])
def test_control_characters_show_as_ascii_text(char):
    assert line_text(char) == f"\\u{ord(char):04x}"


@pytest.mark.parametrize("args,fields", [(["models", "list"], 5), (["catalogue", "models"], 2)])
def test_listing_preserves_one_row_per_model_and_original_json(
    args, fields, fixture_registry, capsys,
):
    assert cli.main(args) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == len(NAMES)
    assert all(len(line.split()) == fields and line.count("=") == fields - 1 for line in lines)
    assert any("café" in line for line in lines)
    assert cli.main([*args, "--json"]) == 0
    assert {row["model"] for row in json.loads(capsys.readouterr().out)} == set(NAMES)


def test_markdown_cells_keep_one_readable_row_per_record(fixture_registry, monkeypatch):
    path = Path(__file__).resolve().parents[1] / "scripts/render_provider_registry_docs.py"
    spec = importlib.util.spec_from_file_location("display_fixture", path)
    renderer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(renderer)
    monkeypatch.setattr(renderer, "load_provider_registry", lambda: fixture_registry)
    rows = [row for row in renderer.render().splitlines() if row.startswith("| OpenAI |")]
    assert len(rows) == len(NAMES)
    assert all(row.count("|") == 3 for row in rows)
    for name in NAMES:
        assert any(line_text(name) in unescape(row) for row in rows)
    assert renderer.markdown_code("a|b") == "<code>a&#124;b</code>"


def test_publication_errors_and_json_use_separate_rendering(monkeypatch, capsys):
    payload = {"valid": False, "errors": ["two\nlines"]}
    monkeypatch.setattr(cli, "validate_publication_bundle", lambda path: payload)
    args = ["publish", "validate", "fixture"]
    assert cli.main(args) == 1
    assert capsys.readouterr().out.splitlines() == [
        "publication bundle invalid", "- two\\u000alines",
    ]
    assert cli.main([*args, "--json"]) == 1
    assert json.loads(capsys.readouterr().out) == payload


def test_preflight_and_warnings_each_use_a_single_line(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    # Stop after the same preflight the console entry point prints.
    def stop(*a, **kw):
        raise ValueError("fixture complete")

    monkeypatch.setattr(cli.Runner, "run", stop)
    monkeypatch.setattr(cli, "_agent_label", lambda agent: "openai:two\nlines")
    cli.main(["run", "--agent", "openai:fixture", "--output-dir", str(tmp_path)])
    errors = capsys.readouterr().err.splitlines()
    assert any(line.startswith("Running eSlams") and "two\\u000alines" in line for line in errors)
    assert any(line.startswith("warning:") and "two\\u000alines" in line for line in errors)
    assert all(not line.startswith("lines") for line in errors)


def test_status_and_reason_keep_one_display_field(monkeypatch, capsys):
    status = "review\tpending"
    reason = "awaiting\u2028review"
    model = ModelCapabilities.from_mapping({
        "provider": "fixture", "model": "sample", "launch_status": status,
        "game_agent_supported": True,
        "capability_flags": {"arena": {"enabled": False, "reason": reason}},
    })
    registry = ProviderRegistry({("fixture", "sample"): model}, {"fixture": "Example"})
    monkeypatch.setattr(catalogue, "load_provider_registry", lambda: registry)
    monkeypatch.setattr(catalogue, "game_catalogue_rows", lambda: [{"game_id": "chess"}])
    assert cli.main(["catalogue", "models"]) == 0
    assert capsys.readouterr().out.splitlines() == [r"fixture:sample status=review\u0009pending"]
    assert cli.main(["catalogue", "availability"]) == 0
    summary = capsys.readouterr().out.splitlines()
    assert len(summary) == 2
    assert summary[1] == r"chess status=not_evaluated reason=awaiting\u2028review models=1"
    assert cli.main(["catalogue", "models", "--json"]) == 0
    row, = json.loads(capsys.readouterr().out)
    assert row["launch_status"] == status
    assert row["capability_flags"]["arena"]["reason"] == reason
