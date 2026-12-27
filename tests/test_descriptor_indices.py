"""Only canonical, bounded indices describe an indexed action."""

import pytest

import eslams.arenas  # noqa: F401
from eslams.action_descriptors import action_descriptors, action_token
from eslams.arena import registry
from eslams.core_contract import legal_action_view


@pytest.mark.parametrize(
    ("game", "token"),
    [
        ("hanabi", "discard:²"),
        ("hanabi", "discard:٥"),
        ("hanabi", "play:０"),
        ("hanabi", "play:01"),
        ("hanabi", "discard:" + "1" * 5000),
        ("nine-mens-morris", "place:²"),
        ("pentago", "²:0:cw"),
        ("pentago", "0:٠:cw"),
        ("pentago", "0:0:turn"),
        ("battleship", "0,٠"),
        ("battleship", "0,1,2"),
        ("othello", [True, 2]),
        ("othello", [3, "²"]),
        ("liars-dice", "٣x1"),
        ("liars-dice", "  "),
    ],
)
def test_non_index_labels_keep_the_action_id_without_assigning_a_position(game, token):
    state = registry.create(game).initial_state(7)
    view = legal_action_view(game_id=game, state=state, actions=[token], include="full")
    row, = view["actions"]
    assert row["actionId"] == action_token(token)
    assert row["payload"] == token
    assert row["kind"] == "action"
    assert "card" not in row["label"].lower().split()


@pytest.mark.parametrize(
    ("game", "action", "label"),
    [
        ("hanabi", "discard:0", "Discard card 1"),
        ("hanabi", "play:3", "Play card 4"),
        ("cribbage", "discard:2H,10S", "Discard 2♥ and 10♠"),
        ("nine-mens-morris", "place:23", "Place at point 24"),
        ("nine-mens-morris", "place:1:capture:2", "Place 1:capture:2"),
        ("othello", [2, 3], "Place at row 3, column 4"),
        ("battleship", "4,0", "Target row 5, column 1"),
        ("liars-dice", "10x6", "Bid 10 x 6"),
        ("pentago", "35:3:ccw", "Place at cell 36, rotate quadrant 4 counter-clockwise"),
    ],
)
def test_valid_action_labels_are_unchanged(game, action, label):
    state = registry.create(game).initial_state(7)
    row, = action_descriptors(game_id=game, state=state, actions=[action])
    assert row["token"] == action_token(action)
    assert row["label"] == label
