import random
from pathlib import Path
from types import SimpleNamespace

import pytest

import eslams.arenas  # noqa: F401
from eslams.agents import RandomAgent
from eslams.arena import registry, seeded_random
from eslams.arena_transport import initial_state, start_session
from eslams.runner import RunConfig, Runner
from eslams.runner_session import RunnerSessionStore


def test_all_registered_arenas_reject_coerced_seeds_and_keep_commitments():
    for game_id in registry.list():
        arena = registry.create(game_id)
        for invalid in (True, False, 1.5, 1.0, "1", None):
            with pytest.raises(ValueError, match="seed must be an integer"):
                arena.initial_state(invalid)
        for seed in (0, -1, 2**40):
            state = arena.initial_state(seed)
            assert state.metadata["seed"] == seed
            action = arena.legal_actions_for(state, state.active_player)[0]
            next_state = arena.apply_action(state, state.active_player, action)
            assert next_state.rng_commitment == state.rng_commitment, (game_id, seed)
            assert next_state.metadata["seed"] == seed


def test_invalid_seed_is_rejected_before_runner_outputs_and_session_storage(tmp_path: Path):
    output = tmp_path / "must-not-exist"
    with pytest.raises(ValueError, match="seed must be an integer"):
        Runner().run(RunConfig(arena_id="tic-tac-toe", seed=1.5, output_dir=output))
    assert not output.exists()
    with pytest.raises(ValueError, match="seed must be an integer"):
        initial_state("tic-tac-toe", seed=True)
    with pytest.raises(ValueError, match="seed must be an integer"):
        start_session(
            "tic-tac-toe",
            variant=None,
            seed=1.5,
            players={"player_1": {"kind": "human"}, "player_2": {"kind": "human"}},
        )
    store = RunnerSessionStore()
    with pytest.raises(ValueError, match="seed must be an integer"):
        store.create(game_id="tic-tac-toe", initial_seed="1")


@pytest.mark.parametrize(
    "game",
    [
        "alien-shooter",
        "battleship",
        "bipedal-walker",
        "blackjack",
        "bridge",
        "car-racing",
        "cartpole",
        "crazy-eights",
        "cribbage",
        "dou-dizhu",
        "euchre",
        "gin-rummy",
        "goofspiel",
        "hanabi",
        "hearts",
        "leduc-holdem",
        "liars-dice",
        "limit-texas-holdem",
        "lunar-lander",
        "mahjong",
        "mountain-car",
        "no-limit-texas-holdem",
        "paddle-ball",
        "shedding-card-game",
        "spades",
    ],
)
def test_signed_seeds_select_reproducible_gameplay(game):
    arena = registry.create(game)
    left = arena.initial_state(-42)
    right = arena.initial_state(42)
    assert left == arena.initial_state(-42)
    assert left.metadata["seed"] == -42
    assert (left.public_state, left.private_state_by_player) != (
        right.public_state,
        right.private_state_by_player,
    )


def test_rng_seed_mapping_preserves_standard_positive_streams():
    boundary = 1 << 256
    for seed in (0, 1, 42, 2**100, boundary - 1):
        assert seeded_random(seed).getstate() == random.Random(seed).getstate()
    seeds = (0, 1, -1, -2, boundary - 1, boundary, boundary + 1, -boundary, 2**500, -(2**500))
    assert len({seeded_random(seed).getstate() for seed in seeds}) == len(seeds)


def test_random_agent_uses_signed_seed_for_its_action_stream():
    request = SimpleNamespace(legal_actions=list(range(30)))

    def choices(seed):
        agent = RandomAgent(seed=seed)
        return [agent.act(request).action for _ in range(10)]

    assert choices(-42) == choices(-42)
    assert choices(-42) != choices(42)
    with pytest.raises(ValueError, match="seed must be an integer"):
        RandomAgent(seed=True)
