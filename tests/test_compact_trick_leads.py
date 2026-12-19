import json

import pytest

from eslams.arena import registry
from eslams.cli import main


@pytest.mark.parametrize(("game", "sequence", "lead_index"), [
    ("hearts", "3H 4H 10C 5C 2C 6C 6D 2D 7D 3S 9D 4C", 0),
    ("spades", "2C QC 10D 5D 10H 5H 2D 8D 3S 2S 5C 7S", 8),
])
def test_catalogue_describes_unrestricted_leads_and_forced_follow_suit(
    capsys, game, sequence, lead_index,
):
    assert main(["catalogue", "games", "--json"]) == 0
    row = next(r for r in json.loads(capsys.readouterr().out) if r["game_id"] == game)
    arena = registry.create(game)
    assert row["fidelity"] == "compact" and row["player_count"] == 2
    assert arena.version in row["public_rules"]
    assert f"before {game} are broken" in row["public_rules"]
    state = arena.initial_state(112)
    cards = sequence.split()
    suit = cards[lead_index][-1]
    assert all(card[-1] != suit for card in cards[:lead_index])
    for turn, card in enumerate(cards):
        active = state.active_player
        hand = arena.observation_for(state, active)["hand"]
        legal = arena.legal_actions_for(state, active)
        if turn == lead_index:
            assert active == "player_1" and "5C" in hand
            assert not state.public_state["current_trick"]
            assert set(legal) == {f"play:{held}" for held in hand}
        elif turn == lead_index + 1:
            assert legal and all(action.endswith(suit) for action in legal)
        state = arena.apply_action(state, active, f"play:{card}")
    assert state.turn == 12
