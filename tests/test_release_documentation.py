"""Check the public installation path and the Runner options it documents."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from eslams import __version__, runner_server

ROOT = Path(__file__).resolve().parents[1]


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_labs_pin_matches_current_package() -> None:
    for path in ("README.md", "docs/LABS.md", "docs/LABS_PAGE_CONTRACT.md"):
        assert f"eslams-core=={__version__}" in read(path)
    assert f"pins Core {__version__}" in read("docs/DOCS_INDEX.md")
    assert f"v{__version__}" in read("docs/LABS.md")


def test_historical_evidence_uses_durable_release_and_commit_links() -> None:
    selection = json.loads(read("docs/internal/release-selection-0.7.0.json"))
    assert selection["version"] == "0.7.0"
    assert selection["publication_performed"] is True
    assert selection["published_release"] in read("docs/internal/release-0.7.0.md")
    record = read("docs/BACKLOG_RESOLUTION.md")
    assert "/actions/runs/" not in record
    assert record.count("github.com/ElectronicSlams/eSlams/commit/") >= 2


@pytest.mark.parametrize("setting", [None, "", "nonces.sqlite"])
def test_runner_store_selection_matches_public_guidance(
    setting: str | None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    variable = "ESLAMS_RUNNER_NONCE_DB"
    for path in ("README.md", "SECURITY.md", "docs/PLATFORM_CONTRACTS.md"):
        assert variable in read(path)
    if setting is None:
        monkeypatch.delenv(variable, raising=False)
    else:
        monkeypatch.setenv(variable, str(tmp_path / setting) if setting else "")
    with (
        patch.object(runner_server, "MemoryNonceStore") as memory,
        patch.object(runner_server, "SQLiteNonceStore") as sqlite,
    ):
        runner_server.create_runner_app()
        if setting:
            sqlite.assert_called_once_with(str(tmp_path / setting))
            memory.assert_not_called()
        else:
            memory.assert_called_once_with()
            sqlite.assert_not_called()
        runner_server.create_runner_app(nonce_store=memory.return_value)
        assert memory.call_count + sqlite.call_count == 1
