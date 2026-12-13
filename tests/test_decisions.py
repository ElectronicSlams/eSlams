"""Keyless native contract vectors and public Core entry points."""

from __future__ import annotations

import json
import threading
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from eslams import ArtifactValidator, RunConfig, Runner
from eslams.agent import AgentServer
from eslams.arenas import registry
from eslams.deadlines import ExecutionCancelled, cancellation_scope
from eslams.decision_agent import DecisionAgent
from eslams.decision_bench import fixture, measure, synthetic
from eslams.decisions import Answer, Capabilities, Choice, DecisionError, Question, Usage, select
from eslams.providers.decisions import API, NativeChoices, WireResponse

Q = Question("example", "Select one.", (Choice("a", "Left"), Choice("b", "Right")), "local")
ENDPOINTS = {
    API.JEV: ("https://api.typesafe.ai/v1/systemone", "jev-1.14.0"),
    API.OPENAI: ("https://api.openai.com/v1/decisions", "gpt-6-luna"),
    API.GEMINI: ("https://generativelanguage.googleapis.com/v1beta/decisions", "gemini-decision-1"),
}


def respond(body):
    return WireResponse(200, json.dumps(body).encode())


@pytest.mark.parametrize("api", API)
def test_contracts_and_abstention(api):
    seen = []

    def exchange(wire, *, timeout):
        seen.append(wire)
        model = ENDPOINTS[api][1]
        if api is API.OPENAI:
            return respond(
                {
                    "model": model,
                    "answers": [
                        {
                            "name": Q.name,
                            "type": "choice",
                            "choice": "b",
                            "confidence": 0.4,
                            "probabilities": [
                                {"value": "b", "probability": 0.7},
                                {"value": "a", "probability": 0.3},
                            ],
                        }
                    ],
                    "usage": {"input_tokens": 10, "output_tokens": 0, "total_tokens": 10},
                }
            )
        body = {
            "answers": {
                Q.name: {
                    "type": "choice",
                    "choice": "b",
                    "probabilities": {"a": 0.3, "b": 0.7},
                    "confidence": 0.7 if api is API.GEMINI else 0.4,
                }
            }
        }
        if api is API.JEV:
            body.update(model=model, usage={"input_tokens": 10, "output_tokens": 0})
        else:
            body.update(
                usage={"total_input_tokens": 10, "total_output_tokens": 0, "total_tokens": 10}
            )
        return respond(body)

    adapter = NativeChoices(api, exchange)
    result = select(adapter, Q, timeout_ms=5000, min_probability=0.8)
    assert len(seen) == 1 and seen[0].api is api
    assert seen[0].api.endpoint == ENDPOINTS[api][0]
    body = json.loads(seen[0].body)
    spec = {"type": "choice", "instructions": "Select one."}
    if api is API.OPENAI:
        questions = [
            {
                **spec,
                "name": Q.name,
                "choices": [
                    {"value": "a", "description": "Left"},
                    {"value": "b", "description": "Right"},
                ],
            }
        ]
    else:
        questions = {Q.name: {**spec, "criteria": {"a": "Left", "b": "Right"}}}
    key = "state" if api is API.JEV else "input"
    assert body == {"model": ENDPOINTS[api][1], key: "example", "questions": questions}
    assert result.abstained and result.selected is None
    assert result.answer.choice == "b" and result.probability == 0.7
    assert result.answer.confidence == (0.7 if api is API.GEMINI else 0.4)
    assert result.answer.observed_model == (None if api is API.GEMINI else ENDPOINTS[api][1])
    assert result.answer.usage == Usage(10, 0, None if api is API.JEV else 10)
    assert select(adapter, Q, timeout_ms=5000).selected == "b"


@pytest.mark.parametrize("api", API)
@pytest.mark.parametrize("count", [0, 1, 2, 255, 256])
def test_limit_no_truncation(api, count):
    q = replace(Q, choices=tuple(Choice(f"v{i}", str(i)) for i in range(count)))
    calls = []

    def exchange(wire, *, timeout):
        calls.append(wire)
        return synthetic(wire, timeout=timeout)

    if count in (2, 255):
        result = select(NativeChoices(api, exchange), q, timeout_ms=5000)
        assert len(result.answer.probabilities) == count
        assert len(calls) == 1
    else:
        with pytest.raises(DecisionError, match="choice"):
            select(NativeChoices(api, exchange), q, timeout_ms=5000)
        assert not calls


@pytest.mark.parametrize("api", API)
@pytest.mark.parametrize("game", ["tic-tac-toe", "chess"])
def test_agent_server_one_view_and_core_application(api, game):
    req = fixture(game)
    req.history.append({"private": "SENTINEL"})
    req.metadata["user"] = "SENTINEL"
    req.observation["opponent"] = "SENTINEL"
    calls = []

    def exchange(wire, *, timeout):
        calls.append(wire)
        return synthetic(wire, timeout=timeout)

    agent = DecisionAgent(NativeChoices(api, exchange))
    server = AgentServer(agent_id=agent.id, version=agent.version)
    server.act(agent.act)
    with TestClient(server.app) as client:
        response = client.post("/act", json=req.to_dict())
    assert response.status_code == 200
    assert len(calls) == 1 and b"SENTINEL" not in calls[0].body
    assert b"decision-fixture" not in calls[0].body
    assert "SENTINEL" not in response.text
    arena = registry.create(game)
    state = arena.initial_state(1)
    action = response.json()["action"]
    assert arena.is_legal(state, state.active_player, action)
    assert arena.apply_action(state, state.active_player, action).turn == 1


@pytest.mark.parametrize("game", ["tic-tac-toe", "chess"])
def test_runner_plays_validated_local_game(tmp_path, game):
    agent = DecisionAgent(NativeChoices(API.JEV, synthetic))
    result = Runner().run(RunConfig(arena_id=game, agent_1=agent, output_dir=tmp_path))
    assert result.replay_events[-1].terminal
    assert not result.score.invalid_reason_codes
    assert ArtifactValidator().validate(result.artifact_path) == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"environment": "production"},
        {"execution_profile": "official_eval"},
        {"on_agent_error": "fallback"},
        {"on_illegal_action": "fallback"},
        {"arena_id": "battleship"},
    ],
)
def test_local_only(tmp_path, overrides):
    config = {
        "arena_id": "chess",
        "agent_1": DecisionAgent(NativeChoices(API.JEV)),
        "output_dir": tmp_path,
        **overrides,
    }
    with pytest.raises(ValueError):
        Runner().run(RunConfig(**config))


@pytest.mark.parametrize(
    "mutation",
    [
        {"choice": "z"},
        {"choice": True},
        {"type": "score"},
        {"confidence": False},
        {"confidence": float("nan")},
        {"confidence": 1.1},
        {"probabilities": {"a": 1}},
        {"probabilities": {"a": 0.5, "z": 0.5}},
        {"probabilities": {"a": 0.3, "b": 0.2}},
        {"probabilities": {"a": 1.01, "b": -0.01}},
        {"probabilities": {"a": 0.2, "b": 0.8}},
    ],
)
def test_reject_inconsistent_answers(mutation):
    item = {
        "type": "choice",
        "choice": "a",
        "confidence": 0.8,
        "probabilities": {"a": 0.8, "b": 0.2},
    }
    reply = respond({"model": "jev-1.14.0", "answers": {Q.name: {**item, **mutation}}})
    with pytest.raises(DecisionError):
        select(NativeChoices(API.JEV, lambda *a, **kw: reply), Q, timeout_ms=1000)


@pytest.mark.parametrize(
    "api,wire",
    [
        (API.JEV, WireResponse(200, b'{"answers":{},"answers":{}}')),
        (API.JEV, WireResponse(401, b"SENTINEL")),
        (API.JEV, WireResponse(200, b"not-json")),
        (API.JEV, WireResponse(200, b"x" * 1048577)),
        (API.GEMINI, respond({"prompt_feedback": {"block_reason": "SAFETY"}})),
        (API.OPENAI, respond({"answers": [{"name": Q.name, "type": "refusal"}]})),
        (
            API.OPENAI,
            respond(
                {
                    "model": "gpt-6-luna",
                    "answers": [
                        {
                            "type": "choice",
                            "name": Q.name,
                            "choice": "a",
                            "confidence": 1,
                            "probabilities": [
                                {"value": "a", "probability": 1},
                                {"value": "a", "probability": 0},
                            ],
                        }
                    ],
                }
            ),
        ),
    ],
)
def test_bad_wires_never_retry(api, wire):
    calls = []

    def exchange(request, *, timeout):
        calls.append(request)
        return wire

    with pytest.raises(DecisionError) as exc:
        select(NativeChoices(api, exchange), Q, timeout_ms=5000)
    assert len(calls) == 1 and "SENTINEL" not in str(exc.value)


def test_stale_turn_changed_model_or_mutated_position():
    cached = []

    def exchange(request, *, timeout):
        cached.append(synthetic(request, timeout=timeout))
        return cached[0]

    agent = DecisionAgent(NativeChoices(API.OPENAI, exchange))
    req = fixture("tic-tac-toe")
    agent.act(req)
    with pytest.raises(DecisionError, match="stale_answer"):
        agent.act(replace(req, episode_id="next"))
    body = json.loads(cached[0].body)
    body["model"] = "another"
    cached[0] = respond(body)
    with pytest.raises(DecisionError, match="model_mismatch"):
        agent.act(req)

    def mutate(request, *, timeout):
        req.legal_actions.pop()
        return synthetic(request, timeout=timeout)

    with pytest.raises(DecisionError, match="stale"):
        DecisionAgent(NativeChoices(API.JEV, mutate)).act(req)


def test_invalid_request_preflight_and_no_implicit_access():
    req = fixture("tic-tac-toe")
    bad = [
        replace(req, legal_actions=[]),
        replace(req, legal_actions=[True, *range(1, 9)]),
        replace(req, legal_actions=req.legal_actions[:-1]),
        replace(req, active_player="player_2"),
    ]
    calls = []
    for item in bad:
        with pytest.raises(DecisionError):
            DecisionAgent(NativeChoices(API.OPENAI, lambda *a, **kw: calls.append(1))).act(item)
    assert not calls
    with pytest.raises(DecisionError, match="transport_not_enabled"):
        DecisionAgent(NativeChoices(API.GEMINI)).act(req)
    with pytest.raises(DecisionError, match="invalid_choice"):
        select(NativeChoices(API.JEV), replace(Q, choices=(Q.choices[0],) * 2), timeout_ms=1000)


def test_single_forced_move_has_no_confidence_or_remote_call():
    req = fixture("tic-tac-toe")
    obs = {
        "board": ["X", "O", "X", "O", "X", "O", "O", "X", None],
        "mark": "X",
        "you_are": "player_1",
        "legal_squares": [8],
    }
    response = DecisionAgent(NativeChoices(API.JEV)).act(
        replace(req, turn_id=8, observation=obs, legal_actions=[8])
    )
    assert response.action == 8 and response.confidence is None
    assert response.metadata == {"decision": "forced_no_call"}


def test_cancellation_and_no_confidence_invention():
    event = threading.Event()

    def cancel(request, *, timeout):
        event.set()
        return synthetic(request, timeout=timeout)

    with cancellation_scope(event), pytest.raises(ExecutionCancelled):
        DecisionAgent(NativeChoices(API.OPENAI, cancel)).act(fixture("tic-tac-toe"))

    class LabelsOnly:
        capabilities = Capabilities("local", "labels", 3, False, False, False)

        def ask(self, question, *, timeout):
            return Answer(question.name, "a")

    result = select(LabelsOnly(), Q, timeout_ms=1000)
    assert (
        result.selected == "a" and result.probability is None and result.answer.confidence is None
    )
    with pytest.raises(DecisionError, match="probability_unsupported"):
        select(LabelsOnly(), Q, timeout_ms=1000, min_probability=0.3)


def test_synthetic_load_counts():
    row = measure(API.GEMINI, "chess", 10, 2, 2)
    assert (row["accepted"], row["errors"], row["timeouts"]) == (5, 2, 3)
    assert row["usage"] is row["cost"] is None
    assert row["success_ms"]["p50"] <= row["success_ms"]["p95"] <= row["success_ms"]["p99"]


def test_chess_turn_and_contract_hold_before_dispatch():
    req = fixture("chess")
    agent = DecisionAgent(NativeChoices(API.JEV))
    with pytest.raises(DecisionError, match="invalid_board"):
        agent.act(replace(req, turn_id=2))
    for observed in ({"you_are": "player_2"}, {"side_to_move": "black"}):
        with pytest.raises(DecisionError, match="wrong_actor"):
            agent.act(replace(req, observation={**req.observation, **observed}))
    with pytest.raises(DecisionError, match="unsupported_arena"):
        agent.act(replace(req, arena=replace(req.arena, version="other")))


def test_draw_claim_and_stable_public_chess_move_ids():
    arena = registry.create("chess")
    state = arena.initial_state(1)
    for move in ["g1f3", "g8f6", "f3g1", "f6g8"] * 2:
        state = arena.apply_action(state, state.active_player, move)
    seat = state.active_player
    req = replace(
        fixture("chess"),
        turn_id=state.turn,
        observation=arena.observation_for(state, seat),
        legal_actions=arena.legal_actions_for(state, seat),
    )

    def exchange(request, *, timeout):
        question = next(iter(json.loads(request.body)["questions"].values()))
        keys = set(question["criteria"])
        assert "v1_e2e4" in keys and "v1_claim-draw" in keys
        return synthetic(request, timeout=timeout)

    response = DecisionAgent(NativeChoices(API.GEMINI, exchange)).act(req)
    # Sorted mock labels need not select the draw. Core makes the final ruling.
    assert arena.is_legal(state, seat, response.action)
    assert response.metadata["requested_contract"] == "GEMINI"


def test_stops_on_abstention_and_late_answer(monkeypatch):
    import eslams.deadlines as deadlines

    now = [40.0]
    monkeypatch.setattr(deadlines.time, "monotonic", lambda: now[0])

    class Low:
        capabilities = Capabilities("local", "fixture", 255, True, False, False)

        def ask(self, question, *, timeout):
            labels = [c.id for c in question.choices]
            return Answer(
                question.name, labels[0], probabilities=tuple((x, 1 / len(labels)) for x in labels)
            )

    with pytest.raises(DecisionError, match="abstained"):
        DecisionAgent(Low(), min_probability=0.8).act(fixture("tic-tac-toe"))

    def late(wire, *, timeout):
        now[0] += timeout + 1
        return synthetic(wire, timeout=timeout)

    with pytest.raises(TimeoutError):
        DecisionAgent(NativeChoices(API.OPENAI, late)).act(fixture("chess"))


@pytest.mark.parametrize(
    "overrides",
    [
        {"official_run_id": "claimed"},
        {"verification_level": "Verified"},
        {"model_lane_id": "claimed"},
        {"model_id_by_player": {"player_1": "claimed"}},
    ],
)
def test_no_verified_identity_or_official_label(tmp_path, overrides):
    with pytest.raises(ValueError):
        Runner().run(
            RunConfig(
                arena_id="chess",
                agent_1=DecisionAgent(NativeChoices(API.OPENAI)),
                output_dir=tmp_path,
                **overrides,
            )
        )


def test_packaged_decision_benchmark_entrypoint(capsys):
    from eslams.bench import main

    assert main(["decision-load", "--iterations", "2", "--concurrency", "1"]) == 0
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(rows) == 6
    assert all(r["accepted"] == 2 and r["mode"] == "offline_synthetic" for r in rows)
    with pytest.raises(SystemExit):
        main(["decision-load", "--concurrency", "0"])
