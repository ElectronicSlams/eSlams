"""Offline, deterministic native-choice wire and Core step benchmark. No HTTP."""

from __future__ import annotations

import argparse
import json
import math
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
from typing import Any

from eslams.arenas import registry
from eslams.decision_agent import DecisionAgent
from eslams.decisions import DecisionError
from eslams.protocol import ActRequest, make_act_request
from eslams.providers.decisions import API, NativeChoices, WireRequest, WireResponse


def synthetic(request: WireRequest, *, timeout: float) -> WireResponse:
    """Deterministic first label, with synthetic probabilities only for parsing."""
    if timeout <= 0:
        raise TimeoutError
    data = json.loads(request.body)
    questions = data["questions"]
    api = request.api
    if api is API.OPENAI:
        name = questions[0]["name"]
        labels = [c["value"] for c in questions[0]["choices"]]
    else:
        name = next(iter(questions))
        labels = list(questions[name]["criteria"])
    selected = sorted(labels)[0]
    dist = {key: float(key == selected) for key in labels}
    answer = {"type": "choice", "choice": selected, "confidence": 1.0}
    reply: dict[str, Any] = {}
    if api is not API.GEMINI:
        reply["model"] = api.capabilities.model
    if api is API.OPENAI:
        values = [{"value": k, "probability": v} for k, v in dist.items()]
        reply["answers"] = [{**answer, "name": name, "probabilities": values}]
    else:
        reply["answers"] = {name: {**answer, "probabilities": dist}}
    return WireResponse(200, json.dumps(reply).encode())


def fixture(game: str) -> ActRequest:
    arena = registry.create(game)
    state = arena.initial_state(1)
    seat = state.active_player
    return make_act_request(
        run_id="decision-fixture",
        episode_id="test",
        turn_id=state.turn,
        arena_id=arena.id,
        arena_version=arena.version,
        agent_id=DecisionAgent.id,
        agent_version=DecisionAgent.version,
        active_player=seat,
        observation=arena.observation_for(state, seat),
        legal_actions=arena.legal_actions_for(state, seat),
        action_schema=arena.action_schema,
        history=[],
        time_budget_ms=5000,
        memory_policy="current_observation_plus_public_history",
    )


def measure(api: API, game: str, iterations: int, concurrency: int, faults: int) -> dict[str, Any]:
    request = fixture(game)
    arena = registry.create(game)
    state = arena.initial_state(1)

    def turn(i: int) -> tuple[str, float]:
        def exchange(wire: WireRequest, *, timeout: float) -> WireResponse:
            if faults and i % faults == 0:
                if (i // faults) % 2:
                    raise TimeoutError
                return WireResponse(200, b"{}")
            return synthetic(wire, timeout=timeout)

        agent = DecisionAgent(NativeChoices(api, exchange))
        start = perf_counter()
        try:
            reply = agent.act(request)
            if not arena.is_legal(state, state.active_player, reply.action):
                raise AssertionError("illegal action")
            arena.apply_action(state, state.active_player, reply.action)
            status = "accepted"
        except TimeoutError:
            status = "timeout"
        except DecisionError:
            status = "error"
        return status, (perf_counter() - start) * 1000

    started = perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        samples = list(pool.map(turn, range(1, iterations + 1)))
    elapsed = perf_counter() - started
    times = sorted(ms for outcome, ms in samples if outcome == "accepted")
    return {
        "mode": "offline_synthetic",
        "model_contract": api.capabilities.model,
        "game": game,
        "concurrency": concurrency,
        "attempts": iterations,
        "accepted": len(times),
        "errors": sum(s == "error" for s, _ in samples),
        "timeouts": sum(s == "timeout" for s, _ in samples),
        "attempts_per_second": round(iterations / elapsed, 2),
        "success_ms": {
            f"p{p}": round(times[math.ceil(len(times) * p / 100) - 1], 3) if times else None
            for p in (50, 95, 99)
        },
        "usage": None,
        "cost": None,
        "completed_matches": None,
        "strength": None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=100)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--fault-every", type=int, default=0)
    args = parser.parse_args()
    if (
        not 1 <= args.concurrency <= 32
        or not 1 <= args.iterations <= 10000
        or not 0 <= args.fault_every <= args.iterations
    ):
        parser.error("Use 1–32 workers, 1–10000 iterations and 0–iterations fault interval")
    ok = True
    for api in API:
        for game in ("tic-tac-toe", "chess"):
            row = measure(api, game, args.iterations, args.concurrency, args.fault_every)
            print(json.dumps(row, sort_keys=True))
            failures = args.iterations // args.fault_every if args.fault_every else 0
            ok &= row["timeouts"] == (failures + 1) // 2 and row["errors"] == failures // 2
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
