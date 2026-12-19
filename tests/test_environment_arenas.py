
from eslams.arenas.battleship import BattleshipArena
from eslams.arenas.gridworld import CliffWalkingArena, FrozenLakeArena, TaxiArena


def test_frozen_lake_reaches_goal_on_safe_path():
    arena = FrozenLakeArena()
    state = arena.initial_state(1)
    for action in ["down", "down", "down", "right", "right", "right"]:
        state = arena.apply_action(state, "player_1", action)

    assert state.terminal is True
    assert state.outcome["reason"] == "reached_goal"
    assert state.scores["player_1"] == 1.0


def test_cliff_walking_penalizes_cliff_entry():
    arena = CliffWalkingArena()
    state = arena.initial_state(1)
    terminal = arena.apply_action(state, "player_1", "right")

    assert terminal.terminal is True
    assert terminal.outcome["reason"] == "fell_from_cliff"
    assert terminal.public_state["cumulative_reward"] == -100.0


def test_taxi_pickup_and_dropoff_complete_delivery():
    arena = TaxiArena()
    state = arena._state(
        taxi=(0, 0),
        passenger=(0, 0),
        destination=(0, 1),
        onboard=False,
        turn=0,
        seed=1,
        outcome=None,
        history=[],
    )

    picked_up = arena.apply_action(state, "player_1", "pickup")
    delivered_ready = arena.apply_action(picked_up, "player_1", "right")
    terminal = arena.apply_action(delivered_ready, "player_1", "dropoff")

    assert terminal.terminal is True
    assert terminal.outcome["reason"] == "passenger_delivered"
    assert terminal.scores["player_1"] == 1.0


def test_taxi_public_location_tracks_pickup_ride_and_delivery():
    arena = TaxiArena()
    state = arena.initial_state(0)
    route = ["up", "up", "left", "left", "pickup", "down", "down", "down", "down", "dropoff"]
    frames = [state]
    for action in route:
        state = arena.apply_action(state, state.active_player, action)
        frames.append(state)
    assert [frame.public_state["passenger"] for frame in frames] == (
        [[0, 0]] * 5 + ["in_taxi"] * 5 + [[4, 0]]
    )
    assert state.terminal and state.public_state["onboard"] is False
    assert state.public_state["taxi"] == state.public_state["destination"]
    assert list(state.metadata["passenger"]) == state.public_state["destination"]
    assert arena.observation_for(state, "player_1")["passenger"] == [4, 0]
    assert arena.legal_actions_for(state, "player_1") == []


def test_battleship_hides_ship_layout_and_scores_hits():
    arena = BattleshipArena()
    state = arena._state(
        ships={"player_1": ["0,0"], "player_2": ["1,1"]},
        shots={"player_1": [], "player_2": []},
        turn=0,
        active="player_1",
        seed=1,
        outcome=None,
    )

    observation = arena.observation_for(state, "player_1")
    assert observation["own_ships"] == ["0,0"]
    assert observation["shots"] == {"player_1": [], "player_2": []}

    terminal = arena.apply_action(state, "player_1", "1,1")

    assert terminal.terminal is True
    assert terminal.outcome["winner"] == "player_1"
    assert terminal.public_state["hits"]["player_1"] == 1
