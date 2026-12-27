"""New typed values have stable spellings without re-encoding existing records."""

import json
from dataclasses import replace

import httpx
import pytest

from eslams.agents import FunctionAgent, ModelProviderAgent
from eslams.arena_transport import deserialize_state, serialize_state
from eslams.arenas.connect_four import ConnectFourArena
from eslams.arenas.modern_control import LunarLanderArena
from eslams.artifacts import ArtifactValidator
from eslams.hashing import canonical_json, state_hash
from eslams.protocol import ActResponse
from eslams.runner import RunConfig, Runner


@pytest.mark.parametrize("value", [-0.0, 0.0, 0, 1000, 1e3, 1e-5, 5e-324])
def test_new_scores_are_floats_and_zero_has_one_spelling(value):
    state = ConnectFourArena().initial_state(3)
    supplied = {"player_1": value, "player_2": 0}
    updated = replace(state, scores=supplied, state_hash=None)
    expected = float(value) if value else 0.0
    assert canonical_json(updated.scores) == canonical_json({"player_1": expected, "player_2": 0.0})
    assert updated.scores is not supplied
    assert deserialize_state(json.loads(json.dumps(serialize_state(updated)))) == updated
    if value == 0:
        assert updated.state_hash == state.state_hash


def test_existing_snapshot_uses_original_spelling():
    snapshot = serialize_state(ConnectFourArena().initial_state(3))
    snapshot["scores"]["player_1"] = -0.0
    snapshot["state_hash"] = state_hash(snapshot)
    restored = deserialize_state(snapshot)
    assert restored.state_hash == snapshot["state_hash"]
    assert canonical_json(restored.scores["player_1"]) == "-0.0"


@pytest.mark.parametrize("value", [False, "0", 2**53 + 1])
def test_new_score_cannot_be_coerced_or_rounded(value):
    with pytest.raises(ValueError):
        replace(ConnectFourArena().initial_state(3), scores={"player_1": value}, state_hash=None)


def test_control_arena_rounding_has_no_negative_zero():
    state = LunarLanderArena()._state(
        x=-1e-9, y=0.7, vx=-1e-9, vy=-1e-9, angle=-1e-9, angular_velocity=0.0,
        fuel=70, turn=1, seed=3, history=[], outcome=None,
    )
    assert "-0.0" not in canonical_json(state.public_state)


def test_agent_confidence_is_canonical_in_recorded_response(tmp_path):
    agent = FunctionAgent(lambda request: ActResponse(request.legal_actions[0], confidence=-0.0))
    result = Runner().run(RunConfig("tic-tac-toe", agent_1=agent, output_dir=tmp_path))
    assert ArtifactValidator().validate(result.expanded_path) == []
    data = (result.expanded_path / "logs/agent_io.jsonl").read_text(encoding="utf-8")
    assert '"confidence":0.0' in data
    assert '"confidence":-0.0' not in data
    response = ActResponse.from_mapping({"action": 0, "confidence": -0.0})
    assert canonical_json(response.confidence) == "0.0"
    for path in result.expanded_path.rglob("*.jsonl"):
        assert '"confidence":-0.0' not in path.read_text(encoding="utf-8")


def test_native_zero_cost_in_full_runner_receipt(tmp_path, monkeypatch):
    calls = []

    def post(url, **kwargs):
        calls.append(kwargs["json"])
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "stop", "message": {"content": '{"action":0}'}}],
                "usage": {"prompt_tokens": 2, "completion_tokens": 1, "cost": -0.0},
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-fixture")
    monkeypatch.setattr("eslams.agents.bounded_post", post)
    agent = ModelProviderAgent(
        "openrouter", "synthetic-model", "OPENROUTER_API_KEY", temperature=-0.0,
    )
    result = Runner().run(RunConfig("tic-tac-toe", agent_1=agent, output_dir=tmp_path, max_turns=1))
    assert len(calls) == 1
    assert canonical_json(agent.temperature) == "0.0"
    path = result.expanded_path / "receipts/provider_receipts.jsonl"
    row = json.loads(path.read_text(encoding="utf-8"))
    cost = row["estimated_cost"]
    assert cost["source"] == "provider_native"
    assert canonical_json(cost["cost_usd"]) == "0.0"
    for record in result.expanded_path.rglob("*.jsonl"):
        assert '"cost_usd":-0.0' not in record.read_text(encoding="utf-8")
    assert ArtifactValidator().validate(result.expanded_path) == []
