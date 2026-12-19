import json

import pytest

from eslams.cli import main
from eslams.provider_preflight import provider_preflight


@pytest.mark.parametrize("credential", [None, "", "   "])
def test_keyless_local_check_distinguishes_readiness(monkeypatch, capsys, credential):
    if credential is None:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    else:
        monkeypatch.setenv("OPENAI_API_KEY", credential)
    command = ["providers", "preflight", "--provider", "openai", "--model", "gpt-5-mini"]
    assert main(command) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ok"]
    assert not result["readiness"]["configuration_ready"]
    assert any("Missing provider credentials" in warning for warning in result["warnings"])
    assert main([*command, "--live"]) == 1
    status = json.loads(capsys.readouterr().out)
    assert status["error"]["error_class"] == "provider_auth_failed"
    assert not status["readiness"]["configuration_ready"]


def test_nonblank_provider_model_required_in_both_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "offline-fixture")
    monkeypatch.setattr(
        "eslams.agents.bounded_post", lambda *a, **k: pytest.fail("unexpected call")
    )
    result = provider_preflight("openai", " ", "tic-tac-toe")
    assert not result["ok"] and not result["readiness"]["configuration_ready"]
    assert result["error"]["error_class"] == "provider_request_rejected"
    assert main(["run", "--agent", "openai: ", "--output-dir", str(tmp_path)]) == 1
    assert not list(tmp_path.iterdir())
