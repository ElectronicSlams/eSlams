import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from eslams.arenas.tile_card_games import BridgeArena
from eslams.artifacts import ArtifactValidator
from eslams.cli import main
from eslams.native_observation import seat_facts


@pytest.mark.parametrize("seed", range(4))
def test_only_dummy_is_exposed_after_the_opening_lead(seed):
    arena = BridgeArena()
    state = arena.initial_state(seed)
    dummy = arena.players[(seed + 2) % 4]
    for turn in range(53):
        public = state.public_view()
        text = json.dumps(public)
        assert "legal_actions" not in text and "private_state" not in text
        expected = None
        if turn:
            cards = state.private_state_by_player[dummy]["hand"]
            expected = {"player": dummy, "cards": cards}
            assert public["public_state"]["dummy"]["cards"] is not cards
        assert public["public_state"]["dummy"] == expected
        for seat in arena.players:
            assert arena.observation_for(state, seat)["dummy"] == expected
            if seat != dummy or not turn:
                assert all(json.dumps(card) not in text
                           for card in state.private_state_by_player[seat]["hand"])
        if state.terminal:
            break
        player = state.active_player
        assert json.loads(seat_facts(arena, state, player))["dummy"] == expected
        state = arena.apply_action(state, player, arena.legal_actions_for(state, player)[0])
    assert state.terminal and state.turn == 52
    assert state.public_state["dummy"]["cards"] == []


@pytest.mark.parametrize(("seed", "side", "seat"), [(1, "NS", "player_1"), (7, "EW", "player_2")])
def test_completed_run_projects_a_controlled_winner_and_side(tmp_path, capsys, seed, side, seat):
    arena = BridgeArena()
    args = ["run", "--arena", "bridge", "--seed", str(seed), "--output-dir", str(tmp_path)]
    for player in arena.players:
        args.extend(["--seat-agent", f"{player}=first-legal"])
    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["summary"]["winner"] == seat
    path = Path(result["artifact"])
    assert ArtifactValidator().validate_report(path).valid
    with ZipFile(path) as bundle:
        score = json.loads(bundle.read("scores/score.json"))
        summary = json.loads(bundle.read("public/public_result_summary.json"))
        replay = [json.loads(row) for row in bundle.read("replay/replay_events.jsonl").splitlines()]
    assert score["match_valid_for_scoring"]
    for record in (summary, score):
        assert record["winner"] == record["outcome"]["winner"] == seat
        assert record["outcome"]["winning_side"] == side
    assert score["scores_by_player"][seat] == 1
    assert sum(score["scores_by_player"].values()) == 2
    assert score["scores_by_player"]["player_1"] == score["scores_by_player"]["player_3"]
    assert score["scores_by_player"]["player_2"] == score["scores_by_player"]["player_4"]
    assert replay[0]["public_state"]["dummy"] is None
    assert len(replay[1]["public_state"]["dummy"]["cards"]) == 13
    assert len(replay[2]["public_state"]["dummy"]["cards"]) == 12
    assert replay[-1]["public_state"]["dummy"]["cards"] == []
    assert "legal_actions" not in json.dumps(replay)
