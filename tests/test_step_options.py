import json

import pytest

from eslams.arena_transport import initial_state
from eslams.cli import main
from eslams.core_contract import CORE_CONTRACT_VERSION, CoreStepTimer, core_step
from eslams.hashing import action_hash
from eslams.runner_session import RunnerSessionStore


def request_body(**options):
    return {
        "gameId": "tic-tac-toe",
        "coreContractVersion": CORE_CONTRACT_VERSION,
        "state": initial_state("tic-tac-toe"),
        "action": {"actionId": "4"},
        **options,
    }


@pytest.mark.parametrize("deadline", [0, -1, "1", "1_000", True, False, 1.0])
def test_deadline_type_is_checked_before_state_mutation(deadline):
    result = core_step(request_body(deadlineMs=deadline))
    assert not result["ok"] and result["state"] is None
    assert result["error"]["code"] == "schema_mismatch"
    assert result["error"]["stage"] == "validate_request"
    assert "deadlineMs" in result["error"]["message"]
    store = RunnerSessionStore()
    store.create(session_id="fixture", game_id="tic-tac-toe")
    failed = store.step(session_id="fixture", action=4, deadline_ms=deadline)
    assert failed["error"] == result["error"]
    assert store.snapshot("fixture")["state"]["turn"] == 0


def test_positive_deadline_is_enforced_while_absent_and_null_are_unbounded(monkeypatch):
    monkeypatch.setattr(CoreStepTimer, "elapsed_ms", lambda self: 2)
    assert core_step(request_body(deadlineMs=1))["error"]["code"] == "core_timeout"
    assert core_step(request_body(deadlineMs=3))["ok"]
    assert core_step(request_body(deadlineMs=None))["ok"]
    assert core_step(request_body())["ok"]


@pytest.mark.parametrize("field", ["includeObservation", "includeReplayEvent"])
def test_step_flags_only_take_booleans(field):
    for value in ("false", 0, None):
        result = core_step(request_body(**{field: value}))
        assert not result["ok"] and result["error"]["code"] == "schema_mismatch"
        assert field in result["error"]["message"]
    key = "observation" if field == "includeObservation" else "replayEvent"
    assert core_step(request_body(**{field: False}))[key] is None
    assert core_step(request_body(**{field: True}))[key]


@pytest.mark.parametrize("number", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_action_or_state_always_returns_json(number, tmp_path, capsys):
    for location in ("action", "nested", "state"):
        body = request_body()
        if location == "action":
            body["action"] = number
        elif location == "nested":
            body["action"] = {"amount": number}
        else:
            body["state"]["scores"]["player_1"] = number
        result = core_step(body)
        assert not result["ok"] and result["state"] is None
        assert result["error"]["stage"] == "validate_request"
        assert result["error"]["code"] == "schema_mismatch"
        assert result["actionHash"] == action_hash(None)
        json.dumps(result, allow_nan=False)
        path = tmp_path / "request.json"
        path.write_text(json.dumps(body))
        assert main(["core", "step", "--request", str(path)]) == 1
        response = json.loads(capsys.readouterr().out)
        assert response["error"] == result["error"]
