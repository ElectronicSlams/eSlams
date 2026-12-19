import random

import pytest

from eslams.arena import registry
from eslams.catalogue import game_catalogue_rows


@pytest.mark.parametrize(("game", "seed", "policy_seed", "limit"), [
    ("checkers", 0, 116, 200), ("shogi", 1, 1, 320), ("xiangqi", 0, 0, 240),
    ("backgammon", 33, 55, 160),
])
def test_live_compact_games_draw_at_the_stated_limit(game, seed, policy_seed, limit):
    arena = registry.create(game)
    state = arena.initial_state(seed)
    rng = random.Random(policy_seed)

    def prefer_kings(move):
        start, column, end, _ = map(int, move.replace("-", ",").split(","))
        king = state.public_state["board"][start][column] in ("R", "B")
        return rng.random() + 2 * king - 10 * (abs(end - start) == 2)

    for _ in range(limit):
        legal = arena.legal_actions_for(state, state.active_player)
        move = max(legal, key=prefer_kings) if game == "checkers" else rng.choice(legal)
        state = arena.apply_action(state, state.active_player, move)

    assert state.terminal and state.turn == limit
    assert state.outcome["winner"] is None
    assert state.scores == {"player_1": 0.5, "player_2": 0.5}
    assert not any(state.legal_actions_by_player.values())
    if game == "backgammon":
        assert state.outcome["borne_off"] == {"player_1": 1, "player_2": 0}
    elif game == "shogi":
        assert state.public_state["hands"]["player_1"] == {"P": 1, "R": 1}
    row = next(r for r in game_catalogue_rows() if r["game_id"] == game)
    assert str(limit) in row["public_scoring_summary"]
    assert "draw" in row["public_scoring_summary"] and row["topology"]["drawAllowed"]


@pytest.mark.parametrize(("game", "rows", "pieces"), [
    ("shogi", 9, [(0, 0, "k"), (1, 1, "G"), (2, 1, "G"), (8, 4, "K")]),
    ("xiangqi", 10, [(0, 4, "g"), (1, 4, "R"), (1, 3, "R"), (1, 5, "R"), (9, 4, "G")]),
])
def test_no_legal_reply_still_wins_on_the_last_action(game, rows, pieces):
    arena = registry.create(game)
    board = [[None] * 9 for _ in range(rows)]
    for row, col, piece in pieces:
        board[row][col] = piece
    extra = {"hands": {"player_1": {}, "player_2": {}}} if game == "shogi" else {}
    state = arena._state(board=board, active="player_2", turn=arena.max_turns, seed=0,
                         outcome=None, **extra)
    assert state.outcome == {"winner": "player_1", "reason": "no_legal_moves"}


@pytest.mark.parametrize("game", ["checkers", "backgammon"])
def test_a_decisive_last_action_takes_priority_over_the_budget(game):
    arena = registry.create(game)
    state = arena.initial_state(12)
    while not state.terminal:
        before = state
        move = arena.legal_actions_for(state, state.active_player)[0]
        state = arena.apply_action(state, state.active_player, move)
    assert state.outcome["winner"] == "player_2"
    arena.max_turns = state.turn
    repeat = arena.apply_action(before, before.active_player, move)
    assert repeat.outcome == state.outcome
    assert repeat.scores["player_2"] == 1.0
