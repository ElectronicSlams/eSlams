from collections import Counter

import pytest

from eslams.arenas.tile_card_games import (
    DouDizhuArena,
    _candidate_dou_plays,
    _dou_combination,
    _dou_legal_actions,
    _sorted_dou_cards,
)
from eslams.native_public_facts import shared_facts


def cards(pattern):
    suits = Counter()
    result = []
    for rank in pattern:
        if rank in ("x", "y"):
            result.append("BJ" if rank == "x" else "RJ")
        else:
            result.append(rank + "CDHS"[suits[rank]])
            suits[rank] += 1
    return _sorted_dou_cards(result)


@pytest.mark.parametrize(("ranks", "kind"), [
    ("A", "single"), ("22", "pair"), ("AAA", "triple"), ("444x", "triple_single"),
    ("44422", "triple_pair"), ("TJQKA", "straight"), ("3456789TJQKA", "straight"),
    ("QQKKAA", "pair_run"), ("KKKAAA", "triple_run"), ("55566688", "plane_single"),
    ("5556662x", "plane_single"), ("5556667722", "plane_pair"),
    ("44442x", "quad_singles"), ("44448822", "quad_pairs"),
    ("2222", "bomb"), ("xy", "rocket"),
])
def test_classifier_and_legal_generation_agree(ranks, kind):
    hand = cards(ranks)
    assert _dou_combination(hand)[0] == kind
    candidates = [_sorted_dou_cards(play) for play in _candidate_dou_plays(hand)]
    assert hand in candidates and len(candidates) == len({tuple(c) for c in candidates})
    assert all(_dou_combination(c) is not None for c in candidates)


@pytest.mark.parametrize("ranks", [
    "3456", "34579", "JQKA2", "33AA", "KKAA22", "AAA222", "555666xy",
    "55566678x", "5556667777", "4444xy", "444488", "44448899T",
])
def test_invalid_sequences_and_wings_are_absent(ranks):
    hand = cards(ranks)
    assert _dou_combination(hand) is None
    assert hand not in [_sorted_dou_cards(play) for play in _candidate_dou_plays(hand)]


def answers(previous, held):
    before = cards(previous)
    kind, rank = _dou_combination(before)
    replies = _dou_legal_actions(
        cards(held), {"cards": before, "kind": kind, "rank": rank}, "player_2", "player_1",
    )
    assert replies[-1] == "pass"
    return {item[5:] for item in replies[:-1]}


def token(pattern):
    return ",".join(cards(pattern))


def test_reply_checks_length_type_and_main_rank_only():
    assert answers("34567", "4567892") == {token("45678"), token("56789")}
    assert answers("34567", "6789TJJJJxy") == {
        token("6789T"), token("789TJ"), token("JJJJ"), token("xy"),
    }
    assert answers("3332", "44455") == {token("4445")}
    assert answers("4443", "3332") == set()
    assert answers("33322", "44455") == {token("44455")}
    assert answers("334455", "44556677") == {token("445566"), token("556677")}
    assert answers("33334455", "4444") == {token("4444")}
    assert answers("9999", "8888AAAAxy") == {token("AAAA"), token("xy")}
    assert answers("xy", "2222") == set()


def test_seed_one_straight_and_triple_choices_reach_the_table():
    a = DouDizhuArena()
    s = a.initial_state(1)
    leader = s.active_player
    choices = {
        "play:TD,JC,QH,KC,AS": "straight",
        "play:JC,JD,JH": "triple",
        "play:3H,JC,JD,JH": "triple_single",
        "play:JC,JD,JH,2C,2S": "triple_pair",
    }
    for action, kind in choices.items():
        assert action in a.legal_actions_for(s, leader)
        reply = a.apply_action(s, leader, action)
        assert reply.public_state["last_play"]["kind"] == kind
        facts = shared_facts(a.id, "redacted_unit_action", reply, action)
        assert facts["last_play"]["kind"] == kind and facts["move"] == action
        for _ in range(2):
            reply = a.apply_action(reply, reply.active_player, "pass")
        assert reply.active_player == leader and reply.public_state["last_play"] is None
        assert "pass" not in a.legal_actions_for(reply, leader)
