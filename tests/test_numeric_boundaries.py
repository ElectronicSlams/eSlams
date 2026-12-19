"""Check numeric and run identity inputs before they can affect a match."""
import json
from dataclasses import replace
from pathlib import Path

import pytest

from eslams.agents import RandomAgent, create_builtin_agent
from eslams.arena import registry
from eslams.arena_transport import (
    SESSION_MAX_AGE_ENV,
    SessionSecretError,
    _session_max_age_seconds,
    deserialize_state,
    start_session,
)
from eslams.arenas.tic_tac_toe import TicTacToeArena
from eslams.cli import main
from eslams.contracts.provider import ProviderRuntimeConfig
from eslams.contracts.result import no_secret_example, validate_result
from eslams.contracts.security import (
    RUNNER_REQUEST_MAX_AGE_ENV,
    RunnerAuthConfigError,
    _positive_seconds,
)
from eslams.contracts.topology import head_to_head_topology
from eslams.numbers import MAX_RUNTIME_INTEGER, MAX_TURN
from eslams.planning import battlefield_plan
from eslams.provider_preflight import provider_preflight
from eslams.runner import RunConfig, Runner


@pytest.mark.parametrize("name", ["latest", "Latest", "LATEST"])
def test_reserved_run_id_refused_before_output(tmp_path, name, capsys):
    args = ["run", "--arena", "tic-tac-toe", "--output-dir", str(tmp_path)]
    assert main([*args, "--run-id", name]) == 1
    assert "reserved" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())
    assert main([*args, "--run-id", "next-run"]) == 0


def test_run_limits_match_the_written_manifest(tmp_path, capsys):
    args = ["run", "--arena", "tic-tac-toe", "--output-dir", str(tmp_path)]
    for option, bound in [("--max-turns", MAX_TURN), ("--time-budget-ms", MAX_RUNTIME_INTEGER)]:
        assert main([*args, option, str(bound + 1)]) == 1
        assert str(bound) in capsys.readouterr().err
        assert not list(tmp_path.iterdir())
    assert main([*args, "--max-turns", str(MAX_TURN)]) == 0
    output = capsys.readouterr()
    assert "exceeds the arena limit" in output.err and "max_turns=9 " in output.err
    path = Path(json.loads(output.out)["expanded_artifact"]) / "manifest.json"
    assert json.loads(path.read_bytes())["run_metadata"]["max_turns"] == 9


def test_portable_custom_arena_run_id(tmp_path, monkeypatch):
    class Custom(TicTacToeArena):
        id = "囲碁"

    monkeypatch.setitem(registry._arenas, Custom.id, Custom)
    result = Runner().run(RunConfig(Custom.id, output_dir=tmp_path))
    assert result.run_id.startswith("run_arena-") and result.run_id.isascii()
    assert result.artifact_path.is_dir()


@pytest.mark.parametrize("value", [True, 1.5, "1", None, float("nan")])
def test_agents_only_accept_integer_seeds(value):
    for construct in (RandomAgent, lambda seed: create_builtin_agent("first-legal", seed=seed)):
        with pytest.raises(ValueError, match="seed must be an integer"):
            construct(seed=value)
    with pytest.raises(ValueError, match="seed must be an integer"):
        RunConfig("tic-tac-toe", seed=value)


@pytest.mark.parametrize("field", [
    "timeout_ms", "read_timeout_ms", "connect_timeout_ms", "reasoning_budget_tokens",
    "concurrency_limit", "rate_limit_per_minute", "max_retries", "action_repair_attempts",
    "retry_backoff_ms", "history_window_turns", "gemini_thinking_budget",
])
def test_runtime_config_rejects_out_of_range_values(field):
    with pytest.raises(ValueError, match=field):
        ProviderRuntimeConfig(**{field: MAX_RUNTIME_INTEGER + 1})


def test_turn_and_score_boundaries():
    state = TicTacToeArena().initial_state(0)
    assert replace(state, turn=MAX_TURN, state_hash=None).turn == MAX_TURN
    for value in [True, 1.5, "1", MAX_TURN + 1]:
        with pytest.raises(ValueError, match="turn"):
            deserialize_state({**state.to_dict(), "turn": value})
    for score in (True, 10**310):
        example = no_secret_example()
        example["scores"]["player_1"] = score
        assert validate_result(example, head_to_head_topology().to_dict()) == [
            "result.scores.player_1 must be finite"
        ]


@pytest.mark.parametrize("sample", ["7_0", "+7", "７", " 7 ", "01"])
def test_cli_numeric_grammar(sample, capsys):
    for args in [["run", "--seed"], ["agent", "serve", "--port"]]:
        with pytest.raises(SystemExit) as invalid:
            main([*args, sample])
        assert invalid.value.code == 2
        assert args[-1] in capsys.readouterr().err


@pytest.mark.parametrize("sample", ["", "  ", "3_00", "３００", " 300 ", "2592001"])
def test_max_age_settings_require_bounded_decimal_seconds(sample, monkeypatch):
    monkeypatch.setenv(SESSION_MAX_AGE_ENV, sample)
    monkeypatch.setenv(RUNNER_REQUEST_MAX_AGE_ENV, sample)
    with pytest.raises(SessionSecretError):
        _session_max_age_seconds()
    with pytest.raises(RunnerAuthConfigError):
        _positive_seconds(RUNNER_REQUEST_MAX_AGE_ENV, 300)


def test_action_limit_and_progress_validation(tmp_path, capsys, arena_session_env):
    players = {seat: {"kind": "human"} for seat in TicTacToeArena.players}
    for bad in (1.5, "1,000", 0, True, None, float("inf")):
        with pytest.raises(ValueError, match="legal_actions_limit"):
            start_session("tic-tac-toe", None, 1, players, {"legal_actions_limit": bad})

    plan = battlefield_plan(pairs=["mock:one"], arenas=["tic-tac-toe"])
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    dest = tmp_path / "progress.jsonl"
    args = ["plan", "progress", "--plan", str(path), "--out", str(dest)]
    for bad_args in [
        ["--completed-cases", str(10**400)],
        ["--completed-cases", "1", "--failed-cases", "1"],
        ["--provider-latencies-ms", "1,000"],
    ]:
        assert main([*args, *bad_args]) == 1
        assert "error:" in capsys.readouterr().err and not dest.exists()
    assert main([*args, "--completed-cases", "1", "--provider-latencies-ms", "30,40"]) == 0
    assert json.loads(dest.read_bytes())["provider_latency_rolling_stats"]["mean_ms"] == 35

@pytest.mark.parametrize("field", ["time_budget_ms", "max_output_tokens"])
def test_preflight_numeric_caps_are_checked_before_provider_setup(field):
    with pytest.raises(ValueError, match=field):
        provider_preflight("openai", "fixture", "tic-tac-toe", **{field: MAX_RUNTIME_INTEGER + 1})
