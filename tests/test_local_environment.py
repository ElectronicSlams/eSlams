import pytest

from eslams.arena_transport import SessionSecretError, require_session_secret
from eslams.contracts.security import (
    RunnerAuthConfigError,
    is_non_dev_environment,
    load_runner_auth_config,
)


@pytest.mark.parametrize("name", ["", "  ", "production", "staging", "shared-service", "review"])
def test_only_local_environment_can_use_development_settings(monkeypatch, name):
    monkeypatch.setenv("ESLAMS_ENV", name)
    monkeypatch.delenv("ESLAMS_RUNNER_REQUEST_SECRET", raising=False)
    monkeypatch.delenv("ESLAMS_RUNNER_REQUEST_SECRET_PREVIOUS", raising=False)
    monkeypatch.delenv("ESLAMS_ARENA_SESSION_SECRET", raising=False)
    monkeypatch.setenv("ESLAMS_RUNNER_REQUEST_ALLOW_UNSIGNED", "1")
    monkeypatch.setenv("ESLAMS_ARENA_SESSION_ALLOW_DEVELOPMENT_SECRET", "1")
    assert is_non_dev_environment()
    with pytest.raises(RunnerAuthConfigError, match="ESLAMS_RUNNER_REQUEST_SECRET is required"):
        load_runner_auth_config()
    with pytest.raises(SessionSecretError, match="ESLAMS_ARENA_SESSION_SECRET is required"):
        require_session_secret()


@pytest.mark.parametrize("name", [None, "local", " DEV ", "Development"])
def test_local_names_do_not_grant_permission_by_themselves(monkeypatch, name):
    if name is None:
        monkeypatch.delenv("ESLAMS_ENV", raising=False)
    else:
        monkeypatch.setenv("ESLAMS_ENV", name)
    assert not is_non_dev_environment()
    monkeypatch.delenv("ESLAMS_RUNNER_REQUEST_ALLOW_UNSIGNED", raising=False)
    monkeypatch.delenv("ESLAMS_RUNNER_REQUEST_SECRET", raising=False)
    monkeypatch.delenv("ESLAMS_ARENA_SESSION_ALLOW_DEVELOPMENT_SECRET", raising=False)
    monkeypatch.delenv("ESLAMS_ARENA_SESSION_SECRET", raising=False)
    with pytest.raises(RunnerAuthConfigError):
        load_runner_auth_config()
    with pytest.raises(SessionSecretError):
        require_session_secret()


@pytest.mark.parametrize("name", ["local", "staging", "service"])
def test_configured_credentials_take_precedence(monkeypatch, name):
    monkeypatch.setenv("ESLAMS_ENV", name)
    monkeypatch.setenv("ESLAMS_RUNNER_REQUEST_KEY_ID", "local-fixture")
    monkeypatch.setenv("ESLAMS_RUNNER_REQUEST_SECRET", "offline-fixture-" * 3)
    monkeypatch.setenv("ESLAMS_RUNNER_REQUEST_ALLOW_UNSIGNED", "1")
    monkeypatch.delenv("ESLAMS_RUNNER_REQUEST_SECRET_PREVIOUS", raising=False)
    assert load_runner_auth_config().mode == "signed"
