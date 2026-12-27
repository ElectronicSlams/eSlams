import json

import pytest

from eslams.cli import main
from eslams.provider_preflight import provider_preflight


@pytest.mark.parametrize("credential", [None, "", "   ", "\t\n"])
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
    assert main([*command, "--require-credentials"]) == 1
    strict = json.loads(capsys.readouterr().out)
    assert not strict["ok"]
    assert strict["error"]["error_class"] == "provider_auth_failed"
    assert not strict["readiness"]["configuration_ready"]
    assert strict["preflight_mode"] == "configuration_only"
    assert strict["readiness"]["inference"] == "not_attempted"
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


def test_required_credentials_are_checked_offline(monkeypatch, capsys):
    def unexpected(*args, **kwargs):
        pytest.fail("offline preflight attempted a provider request")

    monkeypatch.setenv("OPENAI_API_KEY", "local-only-fixture")
    monkeypatch.setattr("eslams.provider_preflight.provider_models_live", unexpected)
    monkeypatch.setattr("eslams.agents.bounded_post", unexpected)
    command = ["providers", "preflight", "--provider", "openai", "--model", "gpt-5-mini"]
    assert main([*command, "--require-credentials", "--strict-catalogue"]) == 0
    output = capsys.readouterr().out
    assert "local-only-fixture" not in output
    result = json.loads(output)
    assert result["ok"] and result["readiness"]["configuration_ready"]
    assert result["model_availability"] == "unverified"
    assert result["readiness"]["inference"] == "not_attempted"
    assert "credentials required" in result["readiness"]["meaning_of_ok"]
    assert result["checks"]["account_model_visible"] is None
    assert result["receipt_shape"]["outcome"] == "not_called"


def test_credential_requirement_is_independent_of_catalogue_policy(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    args = ("openai", "gpt-5-mini", "tic-tac-toe")
    assert provider_preflight(*args, strict_catalogue=True)["ok"]
    result = provider_preflight(*args, require_credentials=True)
    assert not result["ok"]
    assert result["error"]["error_class"] == "provider_auth_failed"
    with pytest.raises(ValueError, match="require_credentials must be boolean"):
        provider_preflight(*args, require_credentials=1)
