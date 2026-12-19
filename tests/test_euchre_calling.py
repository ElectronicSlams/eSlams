import pytest

from eslams.arenas.advanced_cards import EuchreArena
from eslams.native_public_facts import shared_facts


def play(arena, state, action):
    return arena.apply_action(state, state.active_player, action)


@pytest.mark.parametrize("dealer_calls", [False, True])
def test_order_up_picks_up_and_discards_privately(dealer_calls):
    a = EuchreArena()
    s = a.initial_state(0)
    first, dealer = a.players
    assert s.active_player == first and s.public_state["upcard"] == "JC"
    assert a.legal_actions_for(s, first) == ["pass", "call:C"]
    with pytest.raises(ValueError):
        play(a, s, "call:S")
    if dealer_calls:
        s = play(a, s, "pass")
        assert a.legal_actions_for(s, dealer) == ["pass", "call:C"]
    caller = s.active_player
    s = play(a, s, "call:C")
    dealer_view = a.observation_for(s, dealer)
    assert s.active_player == dealer and dealer_view["phase"] == "discard"
    assert dealer_view["maker"] == caller and "JC" in dealer_view["hand"]
    assert dealer_view["hand_counts"] == {first: 5, dealer: 6}
    assert len(a.legal_actions_for(s, dealer)) == 6
    actions = ("discard:KD", "discard:AD")
    left, right = (play(a, s, act) for act in actions)
    assert left.public_state == right.public_state
    assert a.observation_for(left, first) == a.observation_for(right, first)
    assert left.active_player == first and left.public_state["trump"] == "C"
    assert left.public_state["hand_counts"] == {first: 5, dealer: 5}
    assert "KD" not in a.observation_for(left, dealer)["hand"]
    for result, act in zip((left, right), actions, strict=True):
        facts = shared_facts(a.id, "redacted_unit_action", result, act)
        assert facts["move"] == "private_discard" and facts["maker"] == caller


@pytest.mark.parametrize("seed", [0, 1])
def test_second_round_excludes_upcard_and_sticks_dealer(seed):
    a = EuchreArena()
    s = a.initial_state(seed)
    first, dealer = a.players[seed], a.players[1 - seed]
    assert s.public_state["dealer"] == dealer and s.active_player == first
    assert s.private_state_by_player == a.initial_state(1 - seed).private_state_by_player
    initial_hands = s.private_state_by_player
    s = play(a, play(a, s, "pass"), "pass")
    assert s.public_state["phase"] == "name" and s.public_state["trump"] is None
    assert s.active_player == first and s.public_state["maker"] is None
    calls = ["call:D", "call:H", "call:S"]
    assert a.legal_actions_for(s, first) == ["pass", *calls]
    with pytest.raises(ValueError):
        play(a, s, "call:C")
    assert play(a, s, "call:H").public_state["maker"] == first
    s = play(a, s, "pass")
    assert a.legal_actions_for(s, dealer) == calls
    s = play(a, s, "call:S")
    assert s.public_state["maker"] == dealer and s.active_player == first
    assert s.public_state["phase"] == "play" and s.private_state_by_player == initial_hands


@pytest.mark.parametrize(("seed", "euchred", "points"),
                         [(0, True, 2), (1, False, 1), (2, False, 2)])
def test_maker_and_defender_scoring(seed, euchred, points):
    a = EuchreArena()
    s = a.initial_state(seed)
    maker = s.active_player
    s = play(a, s, "call:C")
    while not s.terminal:
        s = play(a, s, a.legal_actions_for(s, s.active_player)[0])
    assert s.outcome["maker"] == maker and s.outcome["euchred"] is euchred
    assert s.outcome["hand_points"] == points
    assert (s.outcome["winner"] != maker) is euchred
    assert s.scores[s.outcome["winner"]] == 1
    assert sum(s.outcome["tricks"].values()) == 5


def test_dealer_discard_is_absent_from_replay_and_later_agent_history(tmp_path):
    from eslams.agents import FunctionAgent
    from eslams.artifacts import ArtifactValidator
    from eslams.protocol import ActResponse
    from eslams.runner import RunConfig, Runner

    requests = []

    def choose(request):
        requests.append(request)
        if len(requests) <= 2:
            token = ("call:C", "discard:KD")[len(requests) - 1]
        else:
            token = request.legal_actions[0]
        return ActResponse(action=token, public_explanation=f"Chose {token}")

    result = Runner().run(RunConfig(
        arena_id="euchre", seed=0, output_dir=tmp_path,
        agents={p: FunctionAgent(choose) for p in EuchreArena.players},
    ))
    assert all("discard:KD" not in str(r.history) for r in requests[2:])
    assert result.trace_events[1].auditor["action"] == "discard:KD"
    assert result.trace_events[1].public["action"] is None
    assert result.trace_events[1].public["public_explanation"] is None
    assert result.replay_events[2].action is None
    assert result.replay_events[3].action.startswith("play:")
    assert ArtifactValidator().validate(result.artifact_path) == []


@pytest.mark.usefixtures("arena_session_env")
def test_discard_is_absent_from_session_and_core_events():
    from eslams.arena_transport import serialize_state, start_session, step_session
    from eslams.contracts.versions import CORE_CONTRACT_VERSION
    from eslams.core_contract import core_step

    a = EuchreArena()
    state = play(a, a.initial_state(0), "call:C")
    response = core_step({"coreContractVersion": CORE_CONTRACT_VERSION, "gameId": a.id,
                          "state": serialize_state(state), "action": "discard:KD"})
    assert response["ok"] and response["replayEvent"]["payload"]["action"] is None
    players = {p: {"kind": "human"} for p in a.players}
    first = start_session(a.id, None, 0, players)
    picked = step_session(first["session_state"], "player_1", "call:C")
    result = step_session(picked["session_state"], "player_2", "discard:KD")
    assert result["accepted"] and result["display_frame"]["action_label"] is None
    assert all(e["action"] is None and e["action_label"] is None for e in result["events"])
