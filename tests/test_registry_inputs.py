"""Validate source selection before producing a replacement snapshot."""

import importlib.util
import json
from pathlib import Path

import pytest

from eslams.providers.capabilities import ModelCapabilities
from eslams.providers.registry import load_provider_registry_from_paths


@pytest.fixture
def updater(monkeypatch):
    source = Path(__file__).resolve().parents[1] / "scripts/update_provider_registry.py"
    spec = importlib.util.spec_from_file_location("registry_inputs_fixture", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_records_from_provider_apis", lambda: [])
    monkeypatch.setattr(module, "_fetch_json", lambda *args: pytest.fail("unexpected fetch"))
    return module


@pytest.mark.parametrize("content", [None, "", "[]", "{", '{"models": {}}', '{"models":[{}]}'])
def test_bad_local_layer_fails_before_any_fetch(updater, tmp_path, content, capsys):
    overrides = tmp_path / "overrides.json"
    if content is not None:
        overrides.write_text(content, encoding="utf-8")
    output = tmp_path / "snapshot.json"
    with pytest.raises(SystemExit) as caught:
        updater.main(["--output", str(output), "--overrides", str(overrides)])
    assert caught.value.code == 2
    assert "invalid --overrides" in capsys.readouterr().err
    assert not output.exists()
    generated = tmp_path / "generated.json"
    generated.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        load_provider_registry_from_paths(generated, overrides)


@pytest.mark.parametrize("names", [
    "", "openai;google", "openai\tgoogle", "openai,,google", "absent", "openai,absent",
])
def test_invalid_or_partial_filter_writes_no_snapshot(updater, tmp_path, names, capsys):
    output = tmp_path / "snapshot.json"
    with pytest.raises(SystemExit) as caught:
        updater.main(["--output", str(output), "--skip-public", "--providers", names])
    assert caught.value.code == 2
    assert "--providers" in capsys.readouterr().err
    assert not output.exists()


def test_valid_filter_selects_canonical_providers_and_actual_sources(updater, tmp_path):
    output = tmp_path / "snapshot.json"
    updater.main(["--output", str(output), "--skip-public", "--providers", "openai, gemini"])
    data = json.loads(output.read_text(encoding="utf-8"))
    assert {row["provider"] for row in data["models"]} == {"openai", "google"}
    assert data["sources"] == ["local-override"]


def test_empty_registry_cannot_claim_local_override(updater, tmp_path):
    source = tmp_path / "overrides.json"
    source.write_text('{"models":[]}', encoding="utf-8")
    output = tmp_path / "snapshot.json"
    with pytest.raises(SystemExit):
        updater.main(["--output", str(output), "--skip-public", "--overrides", str(source)])
    assert not output.exists()


def test_duplicate_aliases_are_rejected_only_within_each_layer(updater, tmp_path, capsys):
    source, overrides, output = (tmp_path / name for name in ("source", "overrides", "out"))
    first = {"provider": "google", "model": "sample", "lifecycle": "active"}
    second = {"provider": "Gemini", "model": "sample", "lifecycle": "retired"}
    source.write_text(json.dumps({"models": [first]}), encoding="utf-8")
    overrides.write_text(json.dumps({"models": [second]}), encoding="utf-8")
    registry = load_provider_registry_from_paths(source, overrides)
    assert registry.resolve("google", "sample").lifecycle == "retired"
    assert len(registry.models) == 1
    overrides.write_text(json.dumps({"models": [first, second]}), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate canonical identity"):
        load_provider_registry_from_paths(source, overrides)
    with pytest.raises(ValueError, match="duplicate canonical identity"):
        load_provider_registry_from_paths(overrides)
    with pytest.raises(SystemExit):
        updater.main(["--output", str(output), "--overrides", str(overrides)])
    assert "duplicate canonical identity" in capsys.readouterr().err
    assert not output.exists()


def test_unicode_model_override_and_provider_casefold_share_one_owner(tmp_path):
    source = tmp_path / "source.json"
    update = tmp_path / "update.json"
    first = {"provider": "straße", "model": "café", "lifecycle": "active"}
    second = {"provider": "STRASSE", "model": "cafe\u0301", "lifecycle": "retired"}
    source.write_text(json.dumps({"models": [first]}), encoding="utf-8")
    update.write_text(json.dumps({"models": [second]}), encoding="utf-8")
    registry = load_provider_registry_from_paths(source, update)
    assert list(registry.models) == [("strasse", "café")]
    for row in first, second:
        assert registry.resolve(row["provider"], row["model"]).lifecycle == "retired"
    update.write_text(json.dumps({"models": [first, second]}), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate canonical"):
        load_provider_registry_from_paths(source, update)


@pytest.mark.parametrize("invalid", [
    {"provider": False}, {"model": True}, {"supported_reasoning_modes": [False]},
    {"reasoning_efforts": ["low", 1]}, {"mode": False}, {"known": "false"},
    {"supports_reasoning": "no"}, {"supports_temperature": "0"},
    {"supports_google_thinking_config": "off"}, {"game_agent_supported": "true"},
    {"capability_flags": {"arena": {"enabled": "false"}}},
    {"capability_flags": {"battlefield": "true"}},
])
def test_capability_types_validated_before_writing_or_loading(updater, tmp_path, invalid):
    record = {"provider": "fixture", "model": "test-model", **invalid}
    with pytest.raises(ValueError):
        ModelCapabilities.from_mapping(record)
    layer = tmp_path / "overrides.json"
    layer.write_text(json.dumps({"models": [record]}))
    with pytest.raises(ValueError):
        load_provider_registry_from_paths(layer)
    output = tmp_path / "result.json"
    with pytest.raises(SystemExit) as caught:
        updater.main(["--output", str(output), "--overrides", str(layer)])
    assert caught.value.code == 2 and not output.exists()


@pytest.mark.parametrize("value, expected", [
    ("false", False), ("off", False), (0, False), (1, False), (False, False), (True, True),
])
def test_updater_public_controls_only_enable_on_true(updater, value, expected):
    dev, = updater._records_from_models_dev({
        "fixture": {"models": {"model": {"reasoning": value, "temperature": value}}}
    })
    lite, = updater._records_from_litellm({
        "model": {"litellm_provider": "fixture", "supports_reasoning": value}
    })
    assert dev["supports_temperature"] is expected
    for record in (dev, lite):
        assert record["supports_reasoning"] is expected
        assert ModelCapabilities.from_mapping(record).supports_reasoning is expected


def test_public_adapter_rejects_non_string_names_and_modes(updater):
    with pytest.raises(ValueError):
        updater._records_from_models_dev({"fixture": {"models": {"model": {"id": True}}}})
    with pytest.raises(ValueError):
        updater._records_from_litellm({"model": {"litellm_provider": "fixture", "mode": True}})


def test_wrong_public_mode_stops_update_before_output(updater, tmp_path, monkeypatch, capsys):
    outputs = iter([{}, {"demo": {"litellm_provider": "fixture", "mode": True}}])
    monkeypatch.setattr(updater, "_fetch_json", lambda *args: next(outputs))
    path = tmp_path / "snapshot.json"
    with pytest.raises(SystemExit) as invalid:
        updater.main(["--output", str(path)])
    assert invalid.value.code == 2 and not path.exists()
    assert "invalid public registry input" in capsys.readouterr().err
