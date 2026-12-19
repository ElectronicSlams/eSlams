import json

import pytest

from eslams.arenas.advanced_cards import CribbageArena
from eslams.native_artifact import verify_native_replay
from eslams.native_rounds_demo import NativeProfile, NativeRoundArena, run_native_match
from eslams.runner import RunConfig, Runner


def test_cribbage_only_reveals_the_cut_after_both_discards():
    arena = CribbageArena()
    for seed in range(-20, 40):
        state = arena.initial_state(seed)
        for turn in range(2):
            assert not state.terminal
            assert state.public_state["starter"] is None
            assert state.public_state["history"] == []
            assert not any(state.public_state["discards"].values())
            assert sum(state.public_state["discard_counts"].values()) == turn * 2
            for player in arena.players:
                assert arena.observation_for(state, player)["starter"] is None
            action = arena.legal_actions_for(state, state.active_player)[0]
            state = arena.apply_action(state, state.active_player, action)
        assert state.terminal and state.public_state["starter"]
        for seat in arena.players:
            assert arena.observation_for(state, seat)["starter"] == state.outcome["starter"]
        assert len(state.public_state["history"]) == 2
        assert state.outcome["heels"] == (2 if state.outcome["starter"].startswith("J") else 0)


@pytest.mark.parametrize(("seed", "points"), [(6, (13, 2)), (7, (9, 6))])
def test_jack_starter_awards_two_to_the_dealer_in_the_replay(tmp_path, seed, points):
    result = Runner().run(RunConfig(
        arena_id="cribbage", seed=seed, output_dir=tmp_path,
        agent_1="first-legal", agent_2="first-legal",
    ))
    assert result.score.outcome["heels"] == 2
    assert result.score.outcome["hand_scores"] == dict(zip(CribbageArena.players, points))
    start, pending, show = result.replay_events
    assert start.public_state["starter"] is pending.public_state["starter"] is None
    assert pending.action is None
    assert show.public_state["starter"] == "JH"
    assert show.public_state["dealer"] == CribbageArena.players[seed % 2]


def test_native_journal_and_seat_observations_observe_the_same_cut_timing():
    arena = NativeRoundArena(NativeProfile("cribbage"), "hidden-cut")
    seen = []

    def discard(view):
        seen.append(json.loads(view.current_game_json)["starter"])
        return view.legal[0]

    replay = verify_native_replay(run_native_match(arena, dict.fromkeys(
        arena.seats, discard
    )).contents)
    assert seen == [None] * 6
    for event in replay.events:
        facts = event["game_facts"]
        if facts:
            assert bool(facts["starter"]) == (event["round_turn"] == 2)
