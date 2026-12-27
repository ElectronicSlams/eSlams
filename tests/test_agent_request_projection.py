import json

import httpx
import pytest

from eslams.agents import FunctionAgent, HttpAgent
from eslams.arena import registry
from eslams.artifacts import ArtifactValidator
from eslams.runner import RunConfig, Runner


def check_request(payload):
    fields = {"state_hash", "state_hash_before", "state_hash_after", "rng_commitment", "seed"}
    assert fields.isdisjoint(payload["metadata"])
    assert all(fields.isdisjoint(entry) for entry in payload["history"])
    assert payload["metadata"]["logical_action_id"]
    assert payload["observation"] and payload["legal_actions"]


@pytest.mark.parametrize("game", [
    "battleship", "leduc-holdem", "hearts", "hanabi", "mahjong", "first-price-sealed-bid-auction",
])
def test_only_seat_information_reaches_local_decisions(tmp_path, game):
    requests = []

    def choose(request):
        requests.append(request.to_dict())
        return request.legal_actions[0]

    arena = registry.create(game)
    result = Runner().run(RunConfig(
        arena_id=game, seed=7, output_dir=tmp_path, max_turns=6,
        agents={seat: FunctionAgent(choose) for seat in arena.players},
    ))
    assert len(requests) >= 2
    for payload in requests:
        check_request(payload)
    for row in result.trace_events:
        assert row.auditor["state_before"]["state_hash"]
        assert row.auditor["state_after"]["rng_commitment"]
    assert ArtifactValidator().validate(result.artifact_path) == []


def test_http_decisions_keep_released_history_and_auditor_replay(tmp_path, monkeypatch):
    calls = []

    def post(url, *, json, headers, timeout):
        calls.append(json)
        return httpx.Response(200, request=httpx.Request("POST", url),
                              json={"action": json["legal_actions"][0]})

    monkeypatch.setattr("eslams.agents.bounded_post", post)
    result = Runner().run(RunConfig(
        arena_id="hearts", seed=5, output_dir=tmp_path,
        agents={seat: HttpAgent("https://fixture.invalid/act")
                for seat in registry.create("hearts").players},
    ))
    assert len(calls) == 26
    for turn, payload in enumerate(calls):
        check_request(payload)
        assert len(payload["history"]) == turn
        assert all(row["action"] and row["player"] for row in payload["history"])
        audit = result.trace_events[turn].auditor
        assert audit["state_before"]["state_hash"] not in json.dumps(payload)
        assert audit["state_before"]["rng_commitment"] not in json.dumps(payload)
    report = ArtifactValidator().validate_report(result.artifact_path)
    assert report.valid and report.deterministic_replay.verified
