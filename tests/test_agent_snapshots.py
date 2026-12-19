"""In-process callers can edit their own working copies between moves."""

import json

import pytest

from eslams.agents import FunctionAgent
from eslams.arena import registry
from eslams.arena_transport import deserialize_state, serialize_state
from eslams.artifacts import ArtifactValidator
from eslams.catalogue import game_catalogue_rows
from eslams.game_metadata import BOARD_SIZES
from eslams.protocol import ActResponse
from eslams.runner import RunConfig, Runner


@pytest.mark.parametrize("budget", [None, 5000])
def test_runner_detaches_turn_inputs_and_recorded_outputs(tmp_path, budget):
    notes = {"move": {"index": 0}}
    seen = []

    def choose(request):
        seen.append(request.action_schema["maximum"])
        request.action_schema["maximum"] = 9
        choice = request.legal_actions.pop(0)
        request.observation["board"][choice] = "preview"
        notes["move"]["index"] += 1
        return ActResponse(action=choice, metadata=notes)

    for run_index in range(2):
        notes["move"]["index"] = 0
        result = Runner().run(RunConfig(
            arena_id="tic-tac-toe", agent_1=FunctionAgent(choose, id="working-copy"),
            time_budget_ms=budget, output_dir=tmp_path / str(run_index),
        ))
        assert ArtifactValidator().validate_report(result.artifact_path).valid
        entries = [json.loads(row) for row in
                   (result.expanded_path / "logs/agent_io.jsonl").read_bytes().splitlines()]
        turns = [row for row in entries if row["request"]["agent"]["id"] == "working-copy"]
        assert len(turns) > 1
        assert [row["response"]["metadata"]["move"]["index"] for row in turns] == list(
            range(1, len(turns) + 1)
        )
        first = turns[0]["request"]
        assert first["action_schema"]["maximum"] == 8
        assert first["legal_actions"] == list(range(9))
        assert "preview" not in first["observation"]["board"]
        assert registry.create("tic-tac-toe").action_schema["maximum"] == 8
    assert set(seen) == {8}


def test_snapshots_are_detached_on_both_sides_of_transport():
    state = registry.create("tic-tac-toe").initial_state(1)
    document = serialize_state(state)
    restored = deserialize_state(document)
    for view in (document, state.public_view(), restored.to_dict()):
        view["public_state"]["board"][0] = "preview"
        view["scores"].clear()
    for item in (state, restored):
        assert item.public_state["board"][0] is None
        assert item.calculate_hash() == item.state_hash


def test_catalogue_rows_do_not_retain_module_board_sizes():
    def dimensions():
        row = next(row for row in game_catalogue_rows() if row["game_id"] == "tic-tac-toe")
        return row["renderSpec"]["boardSize"]

    dimensions()["rows"] = 4
    assert BOARD_SIZES["tic-tac-toe"]["rows"] == dimensions()["rows"] == 3
