import pytest

from eslams.arenas.poker import (
    PLAYERS,
    LeducHoldemArena,
    LimitTexasHoldemArena,
    NoLimitTexasHoldemArena,
    _settle_chips,
)


def table(values):
    return dict(zip(PLAYERS, values, strict=True))


def deal(arena, committed, stacks):
    return arena._state(
        hole=table((["AS", "AH"], ["KS", "KH"], ["QS", "QH"], ["JS", "JH"])),
        board=[], deck=["2C", "5D", "7S", "9H", "TC"], street="preflop",
        active="player_1", pot=sum(committed), committed=table(committed), stacks=table(stacks),
        folded=[], street_actions=["bet", "raise", "call"] if committed[1] > 1 else [],
        history=[], turn=0, seed=1, outcome=None,
    )


def step(arena, state, action):
    actor = state.active_player
    assert state.public_state["stacks"][actor] > 0
    assert actor not in state.public_state["folded"]
    result = arena.apply_action(state, actor, action)
    assert sum(result.public_state["contributions"].values()) == result.public_state["pot"]
    assert not arena.legal_actions_for(result, "player_1")
    return result


@pytest.mark.parametrize("kind", [LimitTexasHoldemArena, NoLimitTexasHoldemArena])
def test_short_call_skips_betting_but_contests_main_pot(kind):
    a = kind()
    s = deal(a, [1, 5, 5, 5], [1, 15, 15, 15])
    assert a.legal_actions_for(s, "player_1") == ["call", "fold"]
    s = step(a, s, "call")
    assert s.public_state["street"] == "flop"
    assert s.active_player == "player_2" and s.public_state["stacks"]["player_1"] == 0
    assert a.observation_for(s, "player_2")["contributions"] == table([2, 5, 5, 5])
    with pytest.raises(ValueError):
        a.apply_action(s, "player_1", "fold")
    for action in ("bet" if kind is LimitTexasHoldemArena else "bet:2", "call", "fold"):
        s = step(a, s, action)
    assert s.public_state["street"] == "turn"
    while not s.terminal:
        s = step(a, s, "check")
    assert s.outcome["reason"] == "showdown" and s.outcome["winner"] == "player_1"
    assert s.outcome["folded"] == ["player_4"]
    assert s.outcome["pots"] == [
        {"amount": 8, "eligible": list(PLAYERS[:3]), "winners": ["player_1"]},
        {"amount": 13, "eligible": list(PLAYERS[1:3]), "winners": ["player_2"]},
    ]
    assert s.outcome["payouts"] == table([8, 13, 0, 0])
    assert s.scores == table([1, 0, 0, 0])


def test_raise_behind_short_all_in_and_uncalled_excess():
    a = NoLimitTexasHoldemArena()
    s = deal(a, [1, 1, 1, 1], [1, 20, 9, 9])
    for action in ("all-in", "raise:4", "call", "fold"):
        s = step(a, s, action)
    assert s.public_state["street"] == "flop" and s.active_player == "player_2"
    s = step(a, s, "all-in")
    assert a.legal_actions_for(s, "player_3") == ["call", "fold"]
    s = step(a, s, "call")
    assert s.terminal and len(s.public_state["board"]) == 5
    assert s.public_state["contributions"] == table([2, 21, 10, 1])
    assert s.outcome["refunds"] == table([0, 11, 0, 0])
    assert s.outcome["payouts"] == table([7, 27, 0, 0])
    assert sum(s.outcome["payouts"].values()) == s.public_state["pot"]


def test_lone_funded_seat_must_resolve_call_but_cannot_raise():
    a = NoLimitTexasHoldemArena()
    s = deal(a, [1, 1, 1, 1], [4, 8, 10, 15])
    for action in ("all-in", "fold", "fold"):
        s = step(a, s, action)
    assert not s.terminal and a.legal_actions_for(s, "player_4") == ["call", "fold"]
    assert step(a, s, "call").outcome["reason"] == "showdown"
    folded = step(a, s, "fold")
    assert folded.outcome["reason"] == "fold"
    assert folded.outcome["refunds"] == table([4, 0, 0, 0])


def test_odd_chip_and_side_pot_share_are_accounted_separately():
    outcome = {"pot": 13, "folded": ["player_4"], "hand_values": table([8, 8, 7, 9])}
    settled = _settle_chips(outcome, table([2, 5, 5, 1]))
    assert settled["payouts"] == table([4, 9, 0, 0])
    assert settled["pots"][0]["winners"] == list(PLAYERS[:2])
    assert settled["pots"][1]["winners"] == ["player_2"]


@pytest.mark.parametrize("kind", [LeducHoldemArena, LimitTexasHoldemArena, NoLimitTexasHoldemArena])
def test_conserve_chips_and_never_schedule_an_all_in_seat(kind):
    a = kind()
    for seed in range(12):
        s = a.initial_state(seed)
        initial = sum(s.public_state["stacks"].values()) + s.public_state["pot"]
        while not s.terminal:
            actor = s.active_player
            assert s.public_state["stacks"][actor] > 0
            legal = a.legal_actions_for(s, actor)
            action = next(m for m in ("all-in", "raise", "bet", "call", "check") if m in legal)
            s = a.apply_action(s, actor, action)
        returned = sum(s.outcome["payouts"].values())
        assert returned + sum(s.public_state["stacks"].values()) == initial
        assert sum(s.scores.values()) == pytest.approx(1)
