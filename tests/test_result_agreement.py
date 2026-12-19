import json

import pytest

from eslams.arena import registry
from eslams.cli import main
from eslams.contracts.result import no_secret_example, result_contract_for_topology, validate_result
from eslams.contracts.topology import (
    head_to_head_topology,
    multi_seat_topology,
    solo_score_topology,
)


@pytest.mark.parametrize("changes", [
    {"winner": "player_2"},
    {"winner": ["player_1"]},
    {"winner": None},
    {"draw": 0},
    {"draw": True, "resultType": "draw"},
    {"draw": True, "resultType": "draw", "winner": None},
    {"draw": True, "winner": None, "scores": {"player_1": 1, "player_2": 1}},
    {"resultType": "draw"},
    {"resultType": []},
    {"scores": {"player_1": 1, "player_2": False}},
    {"scores": {"player_1": 10**310, "player_2": 0}},
    {"scores": {"player_1": 1, "player_2": 0, "other": 1}},
    {"scores": {"player_1": 1}},
    {"placements": ["player_1", "player_2"]},
])
def test_inconsistent_head_to_head_result(changes):
    topology = head_to_head_topology().to_dict()
    result = no_secret_example()
    assert validate_result(result, topology) == []
    assert validate_result({**result, **changes}, topology)


@pytest.mark.parametrize("invalid", [True, 2, float("inf"), 10**310])
def test_solo_primary_is_the_evaluated_score(invalid):
    topology = solo_score_topology().to_dict()
    result = dict(no_secret_example(), mode="solo_score", winner=None, evaluatedPlayer="player_1",
                  resultType="score", primaryScore=1, scores={"player_1": 1.0})
    assert validate_result(result, topology) == []
    assert validate_result(dict(result, primaryScore=invalid), topology)


@pytest.mark.parametrize("invalid", [
    ["player_1", "player_2", {}], ["player_1", "player_1", "player_2"], [],
    ["player_2", "player_1", "player_3"], ["player_1", "player_3", "player_2"], None,
])
def test_placement_checks_membership_order_and_permission(invalid):
    topology = multi_seat_topology(default_players=3).to_dict()
    result = dict(no_secret_example(), mode="multi_seat", resultType="placement",
                  placements=topology["controlledPlayers"],
                  scores={"player_1": 1, "player_2": 1, "player_3": 0})
    assert validate_result(result, topology) == []
    assert validate_result(dict(result, placements=invalid), topology)
    restricted = dict(topology, placementsAllowed=False)
    assert validate_result(result, restricted)
    assert "placement" not in result_contract_for_topology(restricted).result_types
    assert validate_result(dict(result, resultType="draw", winner=None, draw=True), topology)
    points = dict(result, resultType="points", winner=None)
    assert validate_result(points, topology)
    assert validate_result(points, dict(topology, winnerRequired=False)) == []


def _catalogue(capsys, name):
    assert main(["catalogue", name, "--json"]) == 0
    return {row["game_id"]: row for row in json.loads(capsys.readouterr().out)}


def _check_draw(state, row):
    assert state.terminal and state.outcome["winner"] is None
    topology = row["topology"]
    contract = row["resultContract"]
    assert topology["drawAllowed"] is contract["drawAllowed"] is True
    assert "draw" in contract["resultTypes"]
    result = dict(no_secret_example(), mode=topology["mode"], winner=None,
                  scores=state.scores, draw=True, resultType="draw")
    assert validate_result(result, topology) == []
    assert validate_result(result, dict(topology, drawAllowed=False))


@pytest.mark.parametrize(("game", "seed", "actions"), [
    ("leduc-holdem", 12, ["check"] * 8),
    ("limit-texas-holdem", 4, ["check"] * 16),
    ("no-limit-texas-holdem", 4, ["check"] * 16),
    ("first-price-sealed-bid-auction", 0, [6, 6]),
])
def test_draws_agree_with_published_result_contract(capsys, game, seed, actions):
    arena = registry.create(game)
    state = arena.initial_state(seed)
    for action in actions:
        state = arena.apply_action(state, state.active_player, action)
    assert list(state.scores.values()).count(0.5) == 2
    _check_draw(state, _catalogue(capsys, "games")[game])


def test_compact_leduc_has_four_active_seats_in_both_catalogues(capsys):
    game = "leduc-holdem"
    row = _catalogue(capsys, "games")[game]
    renderer = _catalogue(capsys, "renderers")[game]
    assert renderer["player_count"] == row["player_count"] == 4
    assert renderer["variant_token"] == row["variant_token"] == "core_compact_leduc_fixed_menu"
    assert "compact four-seat" in row["help"]["objective"]
    arena = registry.create(game)
    state = arena.initial_state(112)
    seats = []
    for action in ["bet", "call", "fold", "call", "check", "bet", "fold", "raise", "call"]:
        seats.append(state.active_player)
        state = arena.apply_action(state, state.active_player, action)
    assert seats[:4] == row["topology"]["controlledPlayers"]
    assert state.scores == {"player_1": 0.5, "player_2": 0.5, "player_3": 0, "player_4": 0}
    _check_draw(state, row)


def test_dou_dizhu_farmer_team_can_share_first_at_turn_limit(capsys):
    arena = registry.create("dou-dizhu")
    state = arena.initial_state(62)
    for _ in range(120):
        legal = arena.legal_actions_for(state, state.active_player)
        singles = [move for move in legal if move != "pass" and "," not in move]
        owner = state.public_state["last_owner"]
        # Let each leader play down to seven cards before contesting their lead.
        if "pass" in legal and (not singles or state.public_state["hand_counts"][owner] > 7):
            action = "pass"
        else:
            action = singles[0]
        state = arena.apply_action(state, state.active_player, action)
    assert state.outcome["reason"] == "turn_limit_count"
    assert state.outcome["winner_role"] == "farmers"
    assert state.scores == {"player_1": 1, "player_2": 1, "player_3": 0}
    row = _catalogue(capsys, "games")["dou-dizhu"]
    assert "120 actions" in row["help"]["scoringSummary"]
    _check_draw(state, row)
