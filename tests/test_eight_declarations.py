import pytest

from eslams.arenas.classic_cards import CrazyEightsArena, SheddingCardGameArena
from eslams.native_public_facts import shared_facts, valid_shared_facts


@pytest.mark.parametrize(("suit", "allowed"), [
    ("C", ["5C", "AC"]), ("D", ["2D"]), ("H", ["2H", "7H"]), ("S", []),
])
def test_eight_declares_public_suit_at_seed_five(suit, allowed):
    arena = CrazyEightsArena()
    state = arena.initial_state(5)
    p1, p2 = arena.players
    assert state.public_state["discard"] == "10D"
    assert arena.observation_for(state, p1)["declared_suit"] is None
    for invalid in ("play:8H", "play:8H:X", "play:10C:C", "play:8H:C:S"):
        with pytest.raises(ValueError):
            arena.apply_action(state, p1, invalid)
    move = f"play:8H:{suit}"
    state = arena.apply_action(state, p1, move)
    for seat in arena.players:
        view = arena.observation_for(state, seat)
        assert (view["discard"], view["declared_suit"]) == ("8H", suit)
    assert arena.legal_actions_for(state, p2) == ([f"play:{c}" for c in allowed] or ["draw"])
    kind = "redacted_unit_action"
    facts = shared_facts(arena.id, kind, state, move)
    assert facts["declared_suit"] == suit and facts["move"] == move
    for change in ({"move": "play:8H"}, {"move": "play:5C:C"}, {"declared_suit": None},
                   {"declared_suit": "D" if suit == "C" else "C"}):
        assert not valid_shared_facts(arena.id, kind, {**facts, **change})
    if not allowed:
        state = arena.apply_action(state, p2, "draw")
        assert state.public_state["declared_suit"] == "S"
        assert arena.legal_actions_for(state, p1) == ["draw"]
    else:
        state = arena.apply_action(state, p2, f"play:{allowed[0]}")
        assert state.public_state["declared_suit"] is None


def test_redeclaration_and_blocked_pass_use_chosen_suit():
    arena = CrazyEightsArena()
    p1, p2 = arena.players
    state = arena._state(
        hands={p1: ["8H", "7C"], p2: ["8D", "2C", "5C", "AC", "7H"]},
        deck=[], discard="10D", active=p1, turn=0, seed=5, history=[], outcome=None,
    )
    state = arena.apply_action(state, p1, "play:8H:C")
    assert arena.legal_actions_for(state, p2) == [
        "play:8D:C", "play:8D:D", "play:8D:H", "play:8D:S", "play:2C", "play:5C", "play:AC",
    ]
    state = arena.apply_action(state, p2, "play:8D:H")
    assert state.public_state["declared_suit"] == "H"
    state = arena.apply_action(state, p1, "pass")
    assert not state.terminal and arena.legal_actions_for(state, p2) == ["play:7H"]
    state = arena.apply_action(state, p2, "play:7H")
    assert arena.legal_actions_for(state, p1) == ["play:7C"]


def test_ordinary_shedding_eights_remain_ordinary():
    arena = SheddingCardGameArena()
    p1, p2 = arena.players
    state = arena._state(
        hands={p1: ["8H", "7C"], p2: ["8D", "2C"]},
        deck=[], discard="10H", active=p1, turn=0, seed=5, history=[], outcome=None,
    )
    assert arena.legal_actions_for(state, p1) == ["play:8H"]
    state = arena.apply_action(state, p1, "play:8H")
    assert arena.legal_actions_for(state, p2) == ["play:8D"]
    assert "declared_suit" not in arena.observation_for(state, p2)
