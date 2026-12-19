"""Published and prospective model routes have explicit owners."""

import importlib.util
import json
import re
from pathlib import Path

import pytest

from eslams.providers import ModelCapabilities, load_provider_registry
from eslams.providers.registry import (
    _resolve_packaged_slugs,
    load_provider_registry_from_paths,
    snapshot_slugs,
)


def _read(tmp_path, rows):
    path = tmp_path / "registry.json"
    path.write_text(json.dumps({"models": rows}), encoding="utf-8")
    registry = load_provider_registry_from_paths(path)
    return {key: row.public_slug for key, row in registry.models.items()}


def test_snapshot_owners_are_stable_across_additions_and_filters(tmp_path):
    rows = [{"provider": "p", "model": "model"}]
    first = _read(tmp_path, rows)
    assert first == {("p", "model"): "p-model"}
    rows.extend([
        {"provider": "p", "model": "MODEL"},
        {"provider": "p", "model": "another", "public_slug": "p-model"},
        {"provider": "p", "model": "mé"},
        {"provider": "p", "model": "m_c3_a9"},
        {"provider": "a-b", "model": "c"},
        {"provider": "a", "model": "b-c"},
        {"provider": "snowflake", "model": "snowflake/llama3.3-70b"},
    ])
    current = _read(tmp_path, rows)
    assert current[("p", "model")] == "p-model"
    assert current == _read(tmp_path, rows[::-1])
    assert len(set(current.values())) == len(rows)
    assert all(re.fullmatch("[a-z0-9][a-z0-9._-]*", slug) for slug in current.values())
    filtered = _read(tmp_path, rows[-2:])
    assert all(current[key] == value for key, value in filtered.items())
    assert current["snowflake", "snowflake/llama3.3-70b"].endswith("-02e217117fe5")


def test_legacy_collision_group_with_an_already_reserved_suffix():
    keys = [("a-b", "c"), ("a", "b-c"), ("a-b", "c-a9504b44f8b6")]
    mappings = []
    for order in (keys, keys[::-1]):
        models = {
            key: ModelCapabilities.from_mapping({"provider": key[0], "model": key[1]})
            for key in order
        }
        _resolve_packaged_slugs(models)
        mappings.append({key: row.public_slug for key, row in models.items()})
    assert mappings[0] == mappings[1]
    assert len(set(mappings[0].values())) == len(keys)
    assert mappings[0][keys[-1]] == "a-b-c-a9504b44f8b6"


def test_every_packaged_slug_is_retained_in_a_refresh():
    registry = load_provider_registry()
    slugs = snapshot_slugs(registry.models)
    assert len(set(slugs.values())) == len(registry.models)
    assert slugs == {key: row.public_slug for key, row in registry.models.items()}


def test_registry_refresh_rejects_ambiguous_provider_aliases(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[1] / "scripts/update_provider_registry.py"
    spec = importlib.util.spec_from_file_location("slug_fixture", path)
    updater = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(updater)
    monkeypatch.setattr(updater, "_records_from_provider_apis", lambda: [])
    overrides = tmp_path / "overrides.json"
    overrides.write_text(json.dumps({"models": [
        {"provider": "deep-seek", "model": "sample"},
        {"provider": "deepseek", "model": "sample"},
    ]}), encoding="utf-8")
    output = tmp_path / "snapshot.json"
    with pytest.raises(SystemExit):
        updater.main(["--output", str(output), "--overrides", str(overrides), "--skip-public"])
    assert not output.exists()
