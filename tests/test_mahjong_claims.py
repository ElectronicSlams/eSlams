import pytest

from eslams.arenas.tile_card_games import MahjongArena
from eslams.native_public_facts import shared_facts


def test_ron_before_drawing_on_actual_deal():
    a = MahjongArena()
    s = a.initial_state(37526)
    original = s.private_state_by_player["player_2"]["hand"]
    reply = a.apply_action(s, "player_1", "discard:B3")
    assert reply.active_player == "player_2"
    assert a.legal_actions_for(reply, "player_2") == ["ron", "pass"]
    assert reply.private_state_by_player["player_2"]["hand"] == original
    assert reply.public_state["wall_count"] == s.public_state["wall_count"]
    assert reply.public_state["phase"] == "claim"
    result = a.apply_action(reply, "player_2", "ron")
    assert result.terminal and result.outcome["reason"] == "ron"
    assert result.outcome["winner"] == "player_2" and result.scores["player_2"] == 1
    assert result.outcome["discarder"] == "player_1"
    assert result.outcome["winning_tile"] == "B3"
    assert sorted(result.outcome["hand"]) == sorted([*original, "B3"])
    assert not result.public_state["discard_pile"] and sum(result.scores.values()) == 1
    assert all(not a.legal_actions_for(result, seat) for seat in a.players)
    facts = shared_facts(a.id, "redacted_unit_action", result, "ron")
    assert facts["move"] == "ron" and "hand" not in facts


def last_discard(a, ready=True):
    waiting = ["B1", "B2", "B4", "B4", "C1", "C2", "C3", "D1", "D2", "D3"]
    hands = {
        "player_1": ["B3", "C5", "C5", "C6", "C6", "C7", "C7", "D7", "D7", "D8", "D8"],
        "player_2": waiting if ready else [*waiting[:-1], "D9"],
        "player_3": ["B5", "B5", "C1", "C2", "C3", "C4", "C5", "C6", "D5", "D5"],
        "player_4": waiting,
    }
    return a._state(hands, [], "player_1", 268, 42, [], None)


def test_last_discard_offers_several_opponents_in_seat_order():
    a = MahjongArena()
    ready, other = (a.apply_action(last_discard(a, ready), "player_1", "discard:B3")
                    for ready in (True, False))
    assert ready.public_state == other.public_state
    assert a.observation_for(ready, "player_1") == a.observation_for(other, "player_1")
    assert a.legal_actions_for(ready, "player_2") == ["ron", "pass"]
    assert a.legal_actions_for(other, "player_2") == ["pass"]
    with pytest.raises(ValueError):
        a.apply_action(other, "player_2", "ron")
    with pytest.raises(ValueError):
        a.apply_action(ready, "player_4", "ron")
    assert a.apply_action(ready, "player_2", "ron").terminal
    s = a.apply_action(ready, "player_2", "pass")
    assert a.legal_actions_for(s, "player_3") == ["pass"]
    s = a.apply_action(s, "player_3", "pass")
    assert not s.terminal and s.active_player == "player_4"
    assert a.apply_action(s, "player_4", "ron").outcome["winner"] == "player_4"
    exhausted = a.apply_action(s, "player_4", "pass")
    assert exhausted.terminal and exhausted.outcome["reason"] == "wall_exhausted"


def test_clockwise_passes_resume_original_turn_and_preserve_self_draw():
    a = MahjongArena()
    s = last_discard(a)
    hands = {seat: s.private_state_by_player[seat]["hand"] for seat in a.players}
    s = a._state(hands, ["B3"], "player_1", 0, 42, [], None)
    s = a.apply_action(s, "player_1", "discard:B3")
    for seat in a.players[1:]:
        assert s.public_state["wall_count"] == 1
        s = a.apply_action(s, seat, "pass")
    assert s.active_player == "player_2" and s.public_state["wall_count"] == 0
    assert s.public_state["phase"] == "play"
    assert "ron" not in a.legal_actions_for(s, s.active_player)
    assert a.apply_action(s, "player_2", "mahjong").outcome["reason"] == "complete_hand"


def test_every_draw_and_pass_fits_rule_horizon():
    a = MahjongArena()
    s = a.initial_state(7)
    while not s.terminal:
        legal = a.legal_actions_for(s, s.active_player)
        action = "pass" if "pass" in legal else legal[-1]
        s = a.apply_action(s, s.active_player, action)
    assert s.turn == 68 * 4 and s.outcome["reason"] == "wall_exhausted"
    assert len(s.public_state["discard_pile"]) == 68


@pytest.mark.parametrize("history", [False, True])
def test_claim_journal_still_encodes_the_full_public_array(history):
    from eslams.hashing import sha256_json
    from eslams.native_rounds_demo import NativeProfile, NativeRoundArena

    arena = NativeRoundArena(NativeProfile("mahjong"), "claim-sequence")
    state = arena.start()
    for _ in range(12):
        seat = arena.active_seat(state)
        view = arena.observe(state, seat, history=history)
        documents = [entry.public_document() for entry in view.journal]
        assert view.public_digest == sha256_json(documents)
        documents[-1]["game_facts"].clear()
        assert view.journal[-1].public_document()["game_facts"]
        state = arena.transition(state, seat, view.legal[-1])
