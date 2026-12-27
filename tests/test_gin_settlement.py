import pytest

from eslams.arenas import advanced_cards
from eslams.arenas.advanced_cards import (
    GinRummyArena,
    _deadwood,
    _gin_layout,
    _gin_legal,
    _gin_outcome,
    _without_card,
)


def test_pickup_restricts_the_current_turn_only():
    arena = GinRummyArena()
    state = arena.initial_state(1)
    state = arena.apply_action(state, "player_1", "draw:discard")
    assert state.public_state["taken_discard"] == "QD"
    assert "discard:QD" not in arena.legal_actions_for(state, "player_1")
    with pytest.raises(ValueError, match="illegal"):
        arena.apply_action(state, "player_1", "discard:QD")
    for action in ("discard:4C", "draw:deck", "discard:7C", "draw:deck"):
        state = arena.apply_action(state, state.active_player, action)
        assert state.public_state["taken_discard"] is None
    assert state.active_player == "player_1"
    assert "discard:QD" in arena.legal_actions_for(state, "player_1")


def test_just_taken_card_cannot_be_discarded_to_go_gin():
    hand = ["AH", "2H", "3H", "4H", "5H", "6H", "7H", "QD"]
    choices = _gin_legal(hand, ["KS"], [], "discard", "QD")
    assert "discard:QD" not in choices and "knock:QD" not in choices
    assert "knock:QD" in _gin_legal(hand, ["KS"], [], "discard")


@pytest.mark.parametrize(("seed", "winner", "reduction"), [
    (79, "player_1", 5), (95, "player_1", 5), (164, "player_2", 3),
])
def test_best_deadwood_policy_can_be_undercut_after_layoffs(seed, winner, reduction):
    arena = GinRummyArena()
    state = arena.initial_state(seed)
    while not state.terminal:
        active = state.active_player
        actions = arena.legal_actions_for(state, active)
        if "draw:deck" in actions:
            action = "draw:deck"
        else:
            hand = arena.observation_for(state, active)["hand"]
            knocks = [move for move in actions if move.startswith("knock:")]
            action = min(knocks or actions, key=lambda move: _deadwood(
                _without_card(hand, move.split(":")[1])
            ))
        state = arena.apply_action(state, active, action)
    assert state.outcome["reason"] == "undercut"
    assert state.outcome["winner"] == winner
    assert state.outcome["layoff_points"] == reduction
    assert state.scores[winner] == 1.0
    if seed == 79:
        assert state.outcome["deadwood"] == {"player_1": 7, "player_2": 8}


def test_defender_can_extend_both_ends_of_a_run_and_form_a_separate_set():
    hands = {
        "player_1": ["4H", "5H", "6H", "KD"],
        "player_2": ["2H", "3H", "7H", "8H", "9C", "9D", "9S"],
    }
    result = _gin_outcome(hands, "player_1")
    assert result["deadwood"]["player_2"] == 0 and result["layoff_points"] == 20
    hands["player_1"].remove("KD")
    gin = _gin_outcome(hands, "player_1")
    assert gin["reason"] == "gin" and gin["layoff_points"] == 0
    assert gin["deadwood"]["player_2"] == 20


def test_no_card_can_serve_as_both_set_extension_and_local_meld():
    # The defender can lay off 7C or keep 6C-7C-8C, never both.
    target = (("7D", "7H", "7S"),)
    hand = ["6C", "7C", "8C", "AS"]
    assert _gin_layout(hand, target)[0] == 1
    assert _gin_layout(["7C", "AS"], target)[0] == 1
    overlap = ["4H", "5H", "6H", "5D", "5S"]
    assert _gin_layout(overlap) == _gin_layout(overlap[::-1])


def test_knock_options_skip_mixed_rank_and_suit_subsets(monkeypatch):
    # One run and one set. Judge work by calls, independent of host timing.
    hand = ["2C", "3C", "4C", "6D", "6H", "6S", "JD", "AH"]
    examined = []
    original = advanced_cards._gin_meld

    def record(group):
        examined.append(group)
        return original(group)

    monkeypatch.setattr(advanced_cards, "_gin_meld", record)
    assert advanced_cards._gin_legal(hand, [], [], "discard") == [
        *(f"discard:{card}" for card in hand),
        "knock:JD",
        "knock:AH",
    ]
    # Removing any one card leaves at most two possible three-card groups.
    assert len(examined) <= 2 * len(hand)
