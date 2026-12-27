import json

import pytest

from eslams.arena import registry
from eslams.arena_transport import (
    StateHashMismatch,
    StatePayloadError,
    deserialize_state,
    initial_state,
)
from eslams.cli import main
from eslams.hashing import state_hash


@pytest.mark.parametrize("field", [
    "state_id", "turn", "active_player", "public_state", "private_state_by_player",
    "legal_actions_by_player", "scores", "terminal", "rng_commitment", "render_hints",
])
def test_missing_state_field_is_identified_in_prompt_and_python(field, tmp_path, capsys):
    payload = initial_state("tic-tac-toe")
    del payload[field]
    with pytest.raises(StatePayloadError, match=f"missing required field '{field}'"):
        deserialize_state(payload)
    path = tmp_path / "state.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert main(["core", "prompt", "--game", "tic-tac-toe", "--state", str(path)]) == 1
    captured = capsys.readouterr()
    assert not captured.out and f"--state is missing required field '{field}'" in captured.err
    assert "Traceback" not in captured.err



@pytest.mark.parametrize("strict", [True, False])
@pytest.mark.parametrize(
    "field, values",
    [
        ("turn", [True, 7.0, 7.5, "7", -1, None]),
        ("seed", [False, 7.0, "7", "７", None]),
        ("score", [False, "0", None, float("nan"), float("inf")]),
        ("terminal", ["false", 0, 1, None]),
    ],
)
def test_no_scalar_coercion_even_when_repairing_hash(strict, field, values):
    for value in values:
        row = initial_state("tic-tac-toe")
        if field == "seed":
            row["metadata"]["seed"] = value
        elif field == "score":
            row["scores"]["player_1"] = value
        else:
            row[field] = value
        with pytest.raises(StatePayloadError, match=field):
            deserialize_state(row, strict_hash=strict)


@pytest.mark.parametrize("value", [2**53, -(2**53), 2**53 + 1, 2**700])
def test_integer_scores_outside_safe_range_are_explicit_errors(value):
    row = initial_state("tic-tac-toe")
    row["scores"]["player_1"] = value
    row["state_hash"] = state_hash(row)
    with pytest.raises(StatePayloadError, match="safe integer range"):
        deserialize_state(row)


def test_safe_scores_keep_one_canonical_numeric_form():
    row = initial_state("tic-tac-toe", seed=-(2**90))
    row["scores"] = {"player_1": float(2**53 - 1), "player_2": 0.0}
    row["state_hash"] = state_hash(row)
    row["scores"] = {"player_1": 2**53 - 1, "player_2": 0}
    restored = deserialize_state(row)
    assert restored.state_hash == row["state_hash"]
    assert restored.metadata["seed"] == -(2**90)
    row["scores"]["player_1"] -= 1
    with pytest.raises(StateHashMismatch):
        deserialize_state(row)


def test_existing_negative_zero_snapshot_keeps_the_supplied_representation():
    row = initial_state("tic-tac-toe")
    row["scores"]["player_1"] = -0.0
    row["state_hash"] = state_hash(row)
    restored = deserialize_state(row)
    assert restored.state_hash == row["state_hash"]
    assert json.dumps(restored.scores["player_1"]) == "-0.0"


def test_nonfinite_public_field_reports_invalid_state():
    row = initial_state("tic-tac-toe")
    row["public_state"]["measurement"] = float("inf")
    with pytest.raises(StatePayloadError):
        deserialize_state(row)


@pytest.mark.parametrize("game", registry.list())
def test_registered_state_round_trip_including_first_step(game):
    arena = registry.create(game)
    original = arena.initial_state(-19)
    for _ in range(2):
        state = deserialize_state(json.loads(json.dumps(original.to_dict())), arena=arena)
        assert state.state_hash == original.state_hash
        if state.terminal:
            break
        action = arena.legal_actions_for(state, state.active_player)[0]
        original = arena.apply_action(state, state.active_player, action)


@pytest.mark.parametrize("value,expected", [(True, True), (False, False), ("false", False)])
def test_replay_and_golden_only_mark_explicit_terminal_states(value, expected, monkeypatch):
    from eslams import golden
    from eslams.replay_projection import display_frame_rows_from_dicts

    frame, = display_frame_rows_from_dicts([{"terminal": value}])
    assert frame["summary"]["terminal"] is expected
    monkeypatch.setattr(golden, "core_step", lambda request: {
        "ok": True, "nextStateHash": "fixture", "terminal": {"terminal": value},
    })
    row = golden.golden_fixture_for_game(game_id="tic-tac-toe")
    assert row["expectedTerminal"] is expected
