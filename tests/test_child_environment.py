"""Verify routine child processes with synthetic settings and offline fixtures."""

from __future__ import annotations

import os
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

from eslams import _build_provenance as provenance
from eslams._child_environment import child_environment, git_environment, registry_environment
from eslams.cli import main

ROOT = Path(__file__).resolve().parents[1]


def test_release_helpers_only_inherit_runtime_settings(monkeypatch):
    consumer = runpy.run_path(str(ROOT / "scripts/verify_distributions.py"))
    supplied = {
        "LANG": "C", "EXAMPLE_APP_SETTING": "synthetic", "NODE_OPTIONS": "synthetic",
        "GIT_DIR": "synthetic", "PYTHONPATH": "synthetic", "SSH_AUTH_SOCK": "synthetic",
        "OPENAI_API_KEY": "synthetic-openai", "GEMINI_API_KEY": "synthetic-gemini",
    }
    monkeypatch.setattr(os, "environ", supplied)
    expected = {"LANG": "C", "PYTHONNOUSERSITE": "1", "PIP_CONFIG_FILE": os.devnull}
    assert consumer["clean_environment"]() == child_environment() == expected
    assert registry_environment("google") == {**expected, "GEMINI_API_KEY": "synthetic-gemini"}
    assert registry_environment("unlisted") == expected
    assert set(git_environment()).intersection(supplied) == {"LANG"}


def test_models_update_scopes_the_requested_provider(monkeypatch, tmp_path):
    launched = []

    def record(command, *, env):
        launched.append((command, env))
        return 0

    monkeypatch.setattr(subprocess, "call", record)
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-openai")
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-gemini")
    target = tmp_path / "registry.json"
    assert main(["models", "update", "--providers", "openai", "--skip-public",
                 "--output", str(target)]) == 0
    (command, env), = launched
    assert command[:2] == [sys.executable, "-I"]
    assert str(target) in command
    assert env["OPENAI_API_KEY"] == "synthetic-openai"
    assert "GEMINI_API_KEY" not in env and "PYTHONPATH" not in env


@pytest.mark.parametrize("modified", [True, False])
def test_source_commit_requires_clean_checkout(modified, monkeypatch):
    def inspect(command, **kwargs):
        assert Path(command[0]).is_absolute()
        assert kwargs["env"] == git_environment()
        if "--show-toplevel" in command:
            output = str(ROOT)
        elif "status" in command:
            output = b" M README.md\n" if modified else b""
        else:
            output = "f" * 40
        return subprocess.CompletedProcess(command, 0, stdout=output)

    monkeypatch.setattr(provenance, "PACKAGED_CORE_COMMIT", None)
    monkeypatch.setattr(provenance, "ARCHIVED_CORE_COMMIT", "")
    monkeypatch.setattr(subprocess, "run", inspect)
    if modified:
        with pytest.raises(RuntimeError, match="uncommitted"):
            provenance.core_source_commit()
    else:
        assert provenance.core_source_commit() == "f" * 40


def test_consumer_failure_only_reports_exit_and_progress(tmp_path, monkeypatch):
    consumer = runpy.run_path(str(ROOT / "scripts/verify_distributions.py"))
    sample = "synthetic diagnostic"

    def finish(command, **kwargs):
        return subprocess.CompletedProcess(command, 1, stdout=sample, stderr="..F [ 80%]\n")

    monkeypatch.setattr(subprocess, "run", finish)
    with pytest.raises(RuntimeError, match="exit 1") as result:
        consumer["run"]([sample], tmp_path)
    assert sample not in str(result.value)
    assert "..F [ 80%]" in str(result.value)
