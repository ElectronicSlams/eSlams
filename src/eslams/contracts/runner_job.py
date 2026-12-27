"""Runner/container input and output contracts."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, fields
from typing import Any

from eslams.contracts.limits import MAX_SHARDS, MAX_TIMER_MS, MAX_WIRE_INTEGER, bounded_integer
from eslams.contracts.versions import RUNNER_JOB_REQUEST_SCHEMA_VERSION, RUNNER_JOB_SCHEMA_VERSION
from eslams.execution_policy import model_execution_policy, validate_model_execution_policy
from eslams.hashing import sha256_json
from eslams.protocol import validate_json_payload

FAILURE_CATEGORIES: tuple[str, ...] = (
    "provider_timeout",
    "runner_timeout",
    "artifact_validation_failed",
    "illegal_action",
    "no_action",
    "state_hash_invalid",
    "gateway_auth_failed",
    "runner_signature_missing",
)

RETRY_RECOMMENDATIONS: tuple[str, ...] = (
    "rerun_after_repair",
    "record_non_scoring_result",
    "retry_with_reviewed_policy",
    "do_not_retry",
)


@dataclass(frozen=True)
class RunnerJobRequest:
    job_id: str
    arena_id: str
    seed: int
    agents: dict[str, dict[str, Any]]
    artifact_output: dict[str, Any]
    suite_context: dict[str, Any] = field(default_factory=dict)
    case_id: str | None = None
    model_id: str | None = None
    time_budget_ms: int | None = None
    shard_index: int | None = None
    shard_count: int | None = None
    policy_ids: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    schema_version: str = RUNNER_JOB_REQUEST_SCHEMA_VERSION

    def __post_init__(self) -> None:
        budget = self.time_budget_ms
        if budget is not None and not bounded_integer(budget, 1, MAX_TIMER_MS):
            raise ValueError("time_budget_ms must be a positive operator choice or null")
        if self.schema_version not in (RUNNER_JOB_SCHEMA_VERSION,
                                       RUNNER_JOB_REQUEST_SCHEMA_VERSION):
            raise ValueError("unsupported runner job request version")
        if self.schema_version == RUNNER_JOB_SCHEMA_VERSION and budget is None:
            raise ValueError("legacy runner job v1 requires an explicit finite time budget")
        if not isinstance(self.metadata, dict):
            raise ValueError("runner metadata must be an object")
        metadata = deepcopy(self.metadata)
        if self.schema_version == RUNNER_JOB_REQUEST_SCHEMA_VERSION:
            metadata.setdefault("model_execution_policy", model_execution_policy(budget))
        validate_model_execution_policy(
            "eslams-act-v2" if self.schema_version == RUNNER_JOB_REQUEST_SCHEMA_VERSION
            else "eslams-act-v1", budget, metadata,
        )
        object.__setattr__(self, "metadata", metadata)
        for name in ("job_id", "arena_id", "case_id", "model_id"):
            item = getattr(self, name)
            if name in ("case_id", "model_id") and item is None:
                continue
            if not isinstance(item, str) or not item.strip():
                raise ValueError(f"{name} must be a nonempty string")
        if type(self.seed) is not int or (
            self.schema_version == RUNNER_JOB_REQUEST_SCHEMA_VERSION
            and abs(self.seed) > MAX_WIRE_INTEGER
        ):
            raise ValueError("seed must be an exact integer within the supported wire range")
        if self.shard_count is not None and not bounded_integer(self.shard_count, 1, MAX_SHARDS):
            raise ValueError(f"shard_count must be an integer from 1 to {MAX_SHARDS}")
        if self.shard_index is not None and not bounded_integer(
            self.shard_index, 0, (self.shard_count or MAX_SHARDS) - 1
        ):
            raise ValueError("shard_index must be a nonnegative integer below the shard count")
        if not isinstance(self.agents, dict) or not self.agents or any(
            not isinstance(seat, str) or not seat.strip() or not isinstance(agent, dict)
            or not agent for seat, agent in self.agents.items()
        ):
            raise ValueError("agents must map nonempty seat names to agent objects")
        if not isinstance(self.artifact_output, dict) or not self.artifact_output:
            raise ValueError("artifact_output must be a nonempty object")
        if not isinstance(self.suite_context, dict):
            raise ValueError("suite_context must be an object")
        if not isinstance(self.policy_ids, list) or any(
            not isinstance(item, str) or not item.strip() for item in self.policy_ids
        ):
            raise ValueError("policy_ids must be an array of nonempty strings")
        # Copy each seat separately so two seats backed by one caller object
        # cannot affect one another after construction.
        agents = {seat: deepcopy(agent) for seat, agent in self.agents.items()}
        if self.schema_version == RUNNER_JOB_REQUEST_SCHEMA_VERSION:
            for agent in agents.values():
                for key in ("kind", "id"):
                    if key in agent and (
                        not isinstance(agent[key], str) or not agent[key].strip()
                    ):
                        raise ValueError(f"agents must use a nonblank string for {key}")
                if agent.get("kind") == "builtin" and "id" not in agent:
                    raise ValueError("builtin agents require an id")
        object.__setattr__(self, "agents", agents)
        for name in ("artifact_output", "suite_context", "policy_ids"):
            object.__setattr__(self, name, deepcopy(getattr(self, name)))

    @classmethod
    def from_mapping(cls, value: dict[str, Any]) -> RunnerJobRequest:
        validate_json_payload(value, max_bytes=None)
        if set(value) - {entry.name for entry in fields(cls)}:
            raise ValueError("unknown runner job fields; execution policy belongs in metadata")
        required = {"schema_version", "job_id", "arena_id", "seed", "agents",
                    "artifact_output", "time_budget_ms"}
        if not required <= value.keys():
            raise ValueError(
                "runner request requires explicit version and time_budget_ms (v2 null)",
            )
        version = value["schema_version"]
        if version == RUNNER_JOB_REQUEST_SCHEMA_VERSION:
            metadata = value.get("metadata", {})
            if not isinstance(metadata, dict):
                raise ValueError("runner metadata must be an object")
            validate_model_execution_policy("eslams-act-v2", value["time_budget_ms"], metadata)
        return cls(**value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "job_id": self.job_id,
            "arena_id": self.arena_id,
            "seed": self.seed,
            "agents": deepcopy(self.agents),
            "artifact_output": deepcopy(self.artifact_output),
            "suite_context": deepcopy(self.suite_context),
            "case_id": self.case_id,
            "model_id": self.model_id,
            "time_budget_ms": self.time_budget_ms,
            "shard_index": self.shard_index,
            "shard_count": self.shard_count,
            "policy_ids": list(self.policy_ids),
            "metadata": deepcopy(self.metadata),
        }


@dataclass(frozen=True)
class RunnerJobResult:
    job_id: str
    runner_completed: bool
    scoring_eligible: bool
    artifact_uri: str | None
    failure_category: str | None = None
    retry_recommendation: str | None = None
    artifact_key: str | None = None
    validation_status: str | None = None
    scoring_safety_reason: str | None = None
    runner_error: dict[str, Any] = field(default_factory=dict)
    schema_version: str = RUNNER_JOB_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "job_id": self.job_id,
            "runner_completed": self.runner_completed,
            "scoring_eligible": self.scoring_eligible,
            "artifact_uri": self.artifact_uri,
            "failure_category": self.failure_category,
            "retry_recommendation": self.retry_recommendation,
            "artifact_key": self.artifact_key,
            "validation_status": self.validation_status,
            "scoring_safety_reason": self.scoring_safety_reason,
            "runner_error": dict(self.runner_error),
        }


@dataclass(frozen=True)
class RunnerHealthPayload:
    core_commit: str | None
    core_version: str
    registry_hash: str
    game_count: int
    renderer_vocabulary_hash: str
    action_schema_hash: str
    schema_version: str = RUNNER_JOB_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "core_commit": self.core_commit,
            "core_version": self.core_version,
            "registry_hash": self.registry_hash,
            "game_count": self.game_count,
            "renderer_vocabulary_hash": self.renderer_vocabulary_hash,
            "action_schema_hash": self.action_schema_hash,
        }


@dataclass(frozen=True)
class ArenaBrowserStartResponse:
    created: bool
    existing: bool
    session_id: str
    current_turn: int
    state_hash: str
    legal_action_count: int
    replay_readiness: str
    idempotency_key: dict[str, Any] = field(default_factory=dict)
    schema_version: str = RUNNER_JOB_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "created": self.created,
            "existing": self.existing,
            "session_id": self.session_id,
            "current_turn": self.current_turn,
            "state_hash": self.state_hash,
            "legal_action_count": self.legal_action_count,
            "replay_readiness": self.replay_readiness,
            "idempotency_key": dict(self.idempotency_key),
        }


def validate_runner_job_result(result: RunnerJobResult) -> list[str]:
    errors: list[str] = []
    if result.runner_completed and not result.artifact_uri:
        errors.append("completed runner result without artifact_uri is invalid")
    if result.failure_category is not None and result.failure_category not in FAILURE_CATEGORIES:
        errors.append("failure_category is unsupported")
    if (
        result.retry_recommendation is not None
        and result.retry_recommendation not in RETRY_RECOMMENDATIONS
    ):
        errors.append("retry_recommendation is unsupported")
    return errors


def runner_health_payload(
    *,
    core_commit: str | None,
    core_version: str,
    registry_rows: list[dict[str, Any]],
    game_ids: list[str],
    renderer_vocabulary: list[str],
    action_schemas: list[dict[str, Any]],
) -> RunnerHealthPayload:
    return RunnerHealthPayload(
        core_commit=core_commit,
        core_version=core_version,
        registry_hash=sha256_json(registry_rows),
        game_count=len(game_ids),
        renderer_vocabulary_hash=sha256_json(sorted(renderer_vocabulary)),
        action_schema_hash=sha256_json(action_schemas),
    )


def no_secret_examples() -> dict[str, dict[str, Any]]:
    examples = {
        RUNNER_JOB_REQUEST_SCHEMA_VERSION: RunnerJobRequest(
            job_id="job_example",
            arena_id="tic-tac-toe",
            seed=1,
            agents={"player_1": {"kind": "builtin", "id": "first-legal"}},
            artifact_output={"kind": "local_path", "path": "runs/job_example.eslams"},
            case_id="case_example",
            model_id="builtin:first-legal",
            shard_index=0,
            shard_count=1,
            policy_ids=["public-smoke-v1"],
        ).to_dict()
    }

    legacy = dict(examples[RUNNER_JOB_REQUEST_SCHEMA_VERSION])
    legacy.update(schema_version=RUNNER_JOB_SCHEMA_VERSION, time_budget_ms=30000, metadata={})
    examples[RUNNER_JOB_SCHEMA_VERSION] = legacy
    return examples
