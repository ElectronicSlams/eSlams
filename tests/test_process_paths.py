from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from eslams.agents import FirstLegalAgent
from eslams.cli import main
from eslams.providers.registry import load_provider_registry_from_paths
from eslams.runner import RunConfig, Runner


def test_agent_working_directory_does_not_move_latest_links(tmp_path, monkeypatch):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    monkeypatch.chdir(first)

    class LocalAgent(FirstLegalAgent):
        def act(self, request):
            os.chdir(second)
            return super().act(request)

    result = Runner().run(RunConfig(
        arena_id="tic-tac-toe", agent_1=LocalAgent(), output_dir=Path("runs"), archive=True,
    ))
    assert Path.cwd() == second.resolve()
    assert (first / "runs/latest.eslams").resolve() == result.artifact_path
    assert (first / "runs/latest.eslams.d").resolve() == result.expanded_path
    assert not (second / "runs").exists()


def test_registry_files_share_one_working_directory(tmp_path, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(tmp_path)
    model = {"provider": "openai", "model": "example"}
    Path("generated.json").write_text(json.dumps({"models": [model]}))
    Path("settings.json").write_text(json.dumps({
        "models": [{**model, "game_agent_supported": True}],
    }))
    original = Path.read_text

    def read(path, *args, **kwargs):
        data = original(path, *args, **kwargs)
        if path.name == "generated.json":
            os.chdir(elsewhere)
        return data

    monkeypatch.setattr(Path, "read_text", read)
    registry = load_provider_registry_from_paths(Path("generated.json"), Path("settings.json"))
    assert registry.resolve("openai", "example").game_agent_supported is True
    with pytest.raises(FileNotFoundError, match="missing.json"):
        load_provider_registry_from_paths(tmp_path / "generated.json", tmp_path / "missing.json")


def test_absolute_cli_exports_without_a_working_directory(tmp_path, monkeypatch, capsys):
    args = ["run", "--arena", "tic-tac-toe", "--run-id", "example", "--output-dir"]
    assert main([*args, str(tmp_path)]) == 0
    source = tmp_path / "example.eslams"

    def unavailable(cls):
        raise FileNotFoundError("synthetic unavailable working directory")

    monkeypatch.setattr(Path, "cwd", classmethod(unavailable))
    assert main([*args, str(tmp_path), "--overwrite"]) == 0
    assert main(["artifact", "public-export", str(source), "--out", str(tmp_path / "pub")]) == 0
    assert main(["publish", "export", "--artifact", str(source), "--kind", "uploaded-replay",
                 "--out", str(tmp_path / "bundle")]) == 0
    assert main(["publish", "validate", str(tmp_path / "bundle"), "--json"]) == 0
    assert main([*args, "relative"]) == 1
    assert "current working directory" in capsys.readouterr().err
