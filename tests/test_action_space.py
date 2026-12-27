"""Validate independent action bounds using normal states and parser fixtures."""

import pytest

from eslams.arena import registry
from eslams.arena_transport import StatePayloadError, deserialize_state, legal_actions, step
from eslams.core_contract import CORE_CONTRACT_VERSION, core_step


@pytest.mark.parametrize(
    ("game", "inside", "outside"),
    [
        ("tic-tac-toe", 8, 9),
        ("connect-four", 6, 7),
        ("gomoku", 224, 225),
        ("hex", 120, 121),
        ("go", 80, 81),
        ("go", "pass", False),
        ("ultimate-tic-tac-toe", 80, 81),
        ("mancala", 5, 6),
        ("goofspiel", 1, 0),
        ("first-price-sealed-bid-auction", 0, -1),
        ("othello", [7, 7], [7, 8]),
        ("othello", "pass", [True, 2]),
        ("othello", [0, 0], [0]),
        ("hanabi", "discard:3", "discard:4"),
        ("hanabi", "play:0", "play:00"),
        ("hanabi", "play:3", "play:４"),
        ("nine-mens-morris", "place:23", "place:24"),
        ("nine-mens-morris", "move:0-2:capture:23", "move:0-2:capture:24"),
        ("pentago", "35:3:cw", "36:3:cw"),
        ("battleship", "4,4", "4,5"),
        ("backgammon", "move:bar-2", "move:24-off"),
        ("shogi", "1g1f", "1g0f"),
        ("checkers", "5,0-4,1", "5,0-4,8"),
    ],
)
def test_bounds_are_independent_of_the_legal_list(game, inside, outside):
    arena = registry.create(game)
    state = arena.initial_state(1)
    assert arena.action_in_space(state, state.active_player, inside)
    assert not arena.action_in_space(state, state.active_player, outside)
    assert not arena.action_in_space(state, "spectator", inside)


@pytest.mark.parametrize("strict_hash", [True, False])
@pytest.mark.parametrize("include_hash", [True, False])
def test_narrower_fixture_rejects_an_otherwise_well_formed_board(strict_hash, include_hash):
    arena = registry.create("tic-tac-toe")
    state = arena.initial_state(1)
    payload = state.to_dict()
    if not include_hash:
        payload.pop("state_hash")
    arena.action_schema = {**arena.action_schema, "maximum": 7}
    assert arena.is_legal(state, state.active_player, 7)
    assert not arena.is_legal(state, state.active_player, 8)
    with pytest.raises(StatePayloadError, match="action space"):
        deserialize_state(payload, strict_hash=strict_hash, arena=arena)


@pytest.mark.parametrize("key", ["scores", "private_state_by_player", "legal_actions_by_player"])
def test_deserializer_requires_complete_seat_maps(key):
    arena = registry.create("tic-tac-toe")
    row = arena.initial_state(1).to_dict()
    row[key].pop("player_2")
    with pytest.raises(StatePayloadError, match=key):
        deserialize_state(row, arena=arena)


def test_active_seat_is_required_even_without_game_context():
    row = registry.create("tic-tac-toe").initial_state(1).to_dict()
    row["active_player"] = "spectator"
    with pytest.raises(StatePayloadError, match="active_player"):
        deserialize_state(row)


def test_gameplay_boundaries_use_the_requested_arena(monkeypatch):
    arena = registry.create("tic-tac-toe")
    state = arena.initial_state(1)
    row = state.to_dict()
    arena.action_schema = {**arena.action_schema, "maximum": 7}
    monkeypatch.setattr(registry, "create", lambda game_id: arena)
    with pytest.raises(StatePayloadError, match="action space"):
        legal_actions(arena.id, row, state.active_player)
    with pytest.raises(StatePayloadError, match="action space"):
        step(arena.id, row, state.active_player, 0)
    result = core_step({
        "gameId": arena.id, "state": row, "action": 0,
        "coreContractVersion": CORE_CONTRACT_VERSION,
    })
    assert result["ok"] is False
    assert result["error"]["stage"] == "deserialize"
    assert result["error"]["code"] == "schema_mismatch"
