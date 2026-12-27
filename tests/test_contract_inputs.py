"""The JSON and Python entry points agree on safe, detached inputs."""

from dataclasses import replace

import pytest
from jsonschema import Draft202012Validator
from test_model_agents import _request
from test_provider_attempt_contract_v06 import _event
from test_runner_job_policy_v2 import request

from eslams.contracts.animation import GameAnimationSpec, validate_animation_spec
from eslams.contracts.board_recovery import no_secret_examples, validate_board_recovery_descriptor
from eslams.contracts.json_schema import schema_for_version
from eslams.contracts.limits import MAX_SHARDS, MAX_WIRE_INTEGER
from eslams.contracts.provider import ProviderRuntimeConfig, provider_attempt_event_id
from eslams.contracts.runner_job import RunnerJobRequest
from eslams.contracts.topology import head_to_head_topology, multi_seat_topology, validate_topology
from eslams.contracts.versions import BOARD_RECOVERY_SCHEMA_VERSION
from eslams.protocol import ActRequest


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("suite_context", None),
        ("policy_ids", None),
        ("policy_ids", "p1"),
        ("policy_ids", [" "]),
        ("case_id", ""),
        ("model_id", " "),
        ("agents", {}),
        ("agents", {"player_1": None}),
        ("agents", {"player_1": {"kind": "builtin"}}),
        ("agents", {"player_1": {"kind": "builtin", "id": " "}}),
        ("agents", {"player_1": {"kind": False, "id": "first-legal"}}),
        ("agents", {"player_1": {"kind": " ", "id": "first-legal"}}),
        ("agents", {"player_1": {"id": None}}),
        ("agents", {"player_1": {"id": 5}}),
        ("artifact_output", {}),
        ("shard_index", True),
        ("shard_index", -1),
        ("shard_index", 0.1),
        ("shard_index", "1"),
        ("shard_index", MAX_SHARDS),
        ("shard_count", False),
        ("shard_count", MAX_SHARDS + 1),
        ("shard_count", 0),
    ],
)
def test_runner_rejects_invalid_fields_in_schema_and_constructor(field, value):
    payload = request().to_dict()
    payload[field] = value
    with pytest.raises(ValueError, match=field):
        RunnerJobRequest.from_mapping(payload)
    assert not Draft202012Validator(schema_for_version(payload["schema_version"])).is_valid(payload)


def test_runner_accepts_detached_adapter_specific_seat_records():
    settings = {"limits": [10, 20]}
    source = {"player_1": {"kind": "extension", "options": settings},
              "player_2": {"adapter": settings}}
    job = replace(request(), agents=source)
    settings["limits"].append(30)
    body = job.to_dict()
    Draft202012Validator(schema_for_version(job.schema_version)).validate(body)
    assert body["agents"]["player_1"]["options"]["limits"] == [10, 20]
    body["agents"]["player_1"]["options"]["limits"].append(40)
    assert body["agents"]["player_2"]["adapter"]["limits"] == [10, 20]
    assert job.agents["player_1"]["options"]["limits"] == [10, 20]
    assert RunnerJobRequest.from_mapping(job.to_dict()) == job


def test_request_owns_nested_policy_and_each_seat_after_validation():
    body = request(time_budget_ms=1500).to_dict()
    body["agents"]["player_2"] = body["agents"]["player_1"]
    job = RunnerJobRequest.from_mapping(body)
    body["agents"]["player_1"]["id"] = "other"
    job.to_dict()["metadata"]["model_execution_policy"]["thinking"]["duration_ms"] = 10
    assert job.agents["player_1"]["id"] == "first-legal"
    assert job.agents["player_1"] is not job.agents["player_2"]
    assert job.metadata["model_execution_policy"]["thinking"]["duration_ms"] == 1500
    assert RunnerJobRequest.from_mapping(job.to_dict()) == job

    raw = _request().to_dict()
    raw["observation"]["cells"] = [1]
    raw["legal_actions"] = [{"cell": [2]}]
    raw["history"] = [{"turn": {"cell": [3]}}]
    action = ActRequest.from_mapping(raw)
    for source in (raw, action.to_dict()):
        source["observation"]["cells"].append(2)
        source["legal_actions"][0]["cell"].append(3)
        source["history"][0]["turn"]["cell"].append(4)
    assert action.observation["cells"] == [1]
    assert action.legal_actions == [{"cell": [2]}]
    assert action.history == [{"turn": {"cell": [3]}}]


@pytest.mark.parametrize("direction", [-1, 1])
def test_job_and_recovery_numeric_seed_boundaries(direction):
    maximum = direction * MAX_WIRE_INTEGER
    descriptor = no_secret_examples()[BOARD_RECOVERY_SCHEMA_VERSION]
    descriptor["history"]["seed"] = maximum
    assert validate_board_recovery_descriptor(descriptor)["history"]["seed"] == maximum
    job = request().to_dict()
    job["seed"] = maximum
    assert RunnerJobRequest.from_mapping(job).seed == maximum
    for data, version in [
        (job, job["schema_version"]),
        (descriptor, BOARD_RECOVERY_SCHEMA_VERSION),
    ]:
        Draft202012Validator(schema_for_version(version)).validate(data)
    descriptor["history"]["seed"] += direction
    job["seed"] += direction
    with pytest.raises(ValueError, match="seed"):
        RunnerJobRequest.from_mapping(job)
    with pytest.raises(ValueError, match="board recovery"):
        validate_board_recovery_descriptor(descriptor)
    assert not Draft202012Validator(schema_for_version(job["schema_version"])).is_valid(job)
    assert not Draft202012Validator(schema_for_version(BOARD_RECOVERY_SCHEMA_VERSION)).is_valid(
        descriptor
    )


def test_shards_and_region_before_dispatch():
    with pytest.raises(ValueError, match="shard_index"):
        request(shard_index=2, shard_count=2)
    assert request(shard_index=1, shard_count=2).shard_index == 1
    with pytest.raises(ValueError, match="bedrock_region"):
        ProviderRuntimeConfig(bedrock_region=None)


@pytest.mark.parametrize("value", [True, 1.5, -1, "2", 2**63])
def test_topology_and_animation_reject_invalid_counts(value):
    spec = GameAnimationSpec(family="square_grid").to_dict()
    assert validate_animation_spec({**spec, "defaultMoveMs": value})
    with pytest.raises(ValueError):
        GameAnimationSpec(family="square_grid", default_move_ms=value)
    topology = head_to_head_topology().to_dict()
    assert validate_topology({**topology, "minPlayers": value})
    with pytest.raises(ValueError):
        multi_seat_topology(default_players=value)


@pytest.mark.parametrize("value", [True, 1.0, "1", None])
def test_attempt_fields_and_identity_reject_coercion(value):
    event = _event()
    for field in ["shard_index", "turn_index", "attempt_index", "case_attempt_index"]:
        with pytest.raises(ValueError, match=field):
            replace(event, **{field: value})
    if value is not None:
        for field in ["latency_ms", "http_status"]:
            with pytest.raises(ValueError, match=field):
                replace(event, **{field: value})
    for field in ["case_attempt_index", "attempt_index"]:
        indexes = {"case_attempt_index": 1, "attempt_index": 1, field: value}
        with pytest.raises(ValueError, match=field):
            provider_attempt_event_id(
                physical_run_id="fixture", case_id="case", logical_action_id="a", **indexes
            )
