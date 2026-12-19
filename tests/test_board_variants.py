import json
from pathlib import Path

import pytest

from eslams.arena import registry
from eslams.arena_transport import SESSION_METADATA_KEY, deserialize_session_state, start_session
from eslams.cli import main


def _play(game, actions):
    arena = registry.create(game)
    state = arena.initial_state(1)
    for action in actions:
        state = arena.apply_action(state, state.active_player, action)
    return state


@pytest.fixture
def catalogue(capsys):
    assert main(["catalogue", "games", "--json"]) == 0
    return {row["game_id"]: row for row in json.loads(capsys.readouterr().out)}


def test_red_first_checkers_lists_seven_openings(catalogue):
    row = catalogue["checkers"]
    assert row["variant_token"] == "core_compact_red_first"
    assert row["fidelity"] == "compact"
    assert "Red (player 1) moves first" in row["public_rules"]
    state = _play("checkers", [])
    assert state.active_player == "player_1"
    assert state.public_state["board"][5][0] == "r"
    assert state.legal_actions_by_player["player_1"] == [
        "5,0-4,1", "5,2-4,1", "5,2-4,3", "5,4-4,3", "5,4-4,5", "5,6-4,5", "5,6-4,7",
    ]


def test_go_counts_the_position_as_played(catalogue):
    row = catalogue["go"]
    assert row["variant_token"] == "core_compact_9x9_area"
    assert row["fidelity"] == "compact"
    assert "6.5 komi" in row["public_rules"] and "without dead-stone removal" in row["public_rules"]
    state = _play("go", [2, 0, 11, 80, 18, 79, 19, 78, 20, 70, "pass", "pass"])
    assert state.public_state["board"][0][0] == "W"
    assert state.outcome["reason"] == "two_passes"
    assert state.outcome["area"] == {"player_1": 5.0, "player_2": 11.5}


def test_freestyle_gomoku_six_stone_line_wins(catalogue):
    row = catalogue["gomoku"]
    assert row["variant_token"] == "freestyle"
    assert "five or more" in row["public_rules"] and "Overlines" in row["public_scoring_summary"]
    state = _play("gomoku", [0, 15, 1, 17, 2, 19, 4, 21, 5, 23, 3])
    assert state.public_state["board"][0][:6] == ["B"] * 6
    assert state.outcome == {"winner": "player_1", "reason": "five_in_a_row"}


@pytest.mark.usefixtures("arena_session_env")
@pytest.mark.parametrize(("game", "old"), [
    ("go", "board_9x9"), ("checkers", "standard"), ("gomoku", "standard"),
])
def test_existing_start_requests_resolve_to_catalogue_variant(game, old, catalogue):
    players = {player: {"kind": "human"} for player in registry.create(game).players}
    token = catalogue[game]["variant_token"]
    for request in (old, token, None):
        result = start_session(game, request, 1, players)
        state = deserialize_session_state(result["session_state"])
        assert state.metadata[SESSION_METADATA_KEY]["variant"] == token
    with pytest.raises(ValueError, match="unsupported variant"):
        start_session(game, "unknown", 1, players)


def test_readme_variants_match_exported_tokens_and_fidelity(catalogue):
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    for game, row in catalogue.items():
        assert f"| `{game}` | `{row['variant_token']}` | {row['fidelity']} |" in readme
