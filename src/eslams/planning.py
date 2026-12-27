"""Deterministic no-secret eval planning helpers."""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import Any

import eslams.arenas  # noqa: F401
from eslams.agents import ModelProviderAgent, create_builtin_agent
from eslams.arena import registry as arena_registry
from eslams.contracts.eval_plan import EvalPlanEnvelope
from eslams.contracts.versions import CORE_PACKAGE_VERSION, EVAL_PLAN_SCHEMA_VERSION, RUNNER_VERSION
from eslams.hashing import sha256_json
from eslams.provider_preflight import DEFAULT_PROVIDER_ENV
from eslams.providers import load_provider_registry
from eslams.providers.registry import PROVIDER_ALIASES

CORE_VERSION = CORE_PACKAGE_VERSION
PLAN_GENERATED_AT = "1970-01-01T00:00:00Z"
MAX_PLAN_SHARDS = 1024
MAX_PLAN_CASES = 10_000


def _model_order(reference: str) -> tuple[str, str]:
    """Match the registry's Unicode code point order, preserving route suffixes."""
    provider, _, model = reference.partition(":")
    return provider, model


def official_plan(
    *,
    suite: str,
    providers: list[str],
    arenas: list[str],
    shard_count: int = 1,
) -> dict[str, Any]:
    if suite != "public-smoke":
        raise ValueError("unknown official planning suite; supported suite: public-smoke")
    if not isinstance(providers, list) or not providers:
        raise ValueError("official plan requires known provider namespaces")
    providers = sorted({_provider_key(item) for item in providers})
    provider_registry = load_provider_registry()
    unknown = sorted(
        set(providers) - {record.provider for record in provider_registry.list_models()}
    )
    if not providers or unknown:
        raise ValueError("official plan requires known provider namespaces")
    selected_models = sorted(
        (
            f"{record.provider}:{record.model}"
            for record in provider_registry.list_models()
            if record.provider in providers and record.capability_enabled("official_eval")
        ),
        key=_model_order,
    )
    selected_arenas = _selected_arenas(arenas)
    _check_case_count(len(selected_models), len(selected_arenas))
    case_ids = [
        f"{suite}:{model}:{arena_id}" for model in selected_models for arena_id in selected_arenas
    ]
    return EvalPlanEnvelope(
        kind="official",
        generated_at=PLAN_GENERATED_AT,
        suite_fingerprint=sha256_json({
            "suite": suite, "arenas": selected_arenas,
            "providers": providers, "models": selected_models,
        }),
        core_version=CORE_VERSION,
        runner_version=RUNNER_VERSION,
        registry_hash=_registry_hash(),
        selected_providers=sorted(providers),
        selected_models=selected_models,
        selected_arenas=selected_arenas,
        case_count_expected=len(case_ids),
        shards=_shards(case_ids, shard_count),
        required_environment_names=_provider_env_names(providers),
        output_references=[{"kind": "artifact_directory", "path": "runs/official"}],
        policy_ids=["official-eval-v1"],
    ).to_dict()


def battlefield_plan(
    *,
    pairs: list[str],
    arenas: list[str],
    shard_count: int = 1,
) -> dict[str, Any]:
    selected_arenas = _selected_arenas(arenas)
    if not pairs:
        raise ValueError("battlefield pairs must contain provider:model references")
    normalized_pairs = _models(pairs)
    _check_case_count(len(normalized_pairs), len(selected_arenas))
    case_ids = [
        f"battlefield:{pair}:{arena_id}"
        for pair in normalized_pairs
        for arena_id in selected_arenas
    ]
    providers = sorted({pair.split(":", 1)[0] for pair in normalized_pairs if ":" in pair})
    return EvalPlanEnvelope(
        kind="battlefield",
        generated_at=PLAN_GENERATED_AT,
        suite_fingerprint=sha256_json({"pairs": normalized_pairs, "arenas": selected_arenas}),
        core_version=CORE_VERSION,
        runner_version=RUNNER_VERSION,
        registry_hash=_registry_hash(),
        selected_providers=providers,
        selected_models=normalized_pairs,
        selected_arenas=selected_arenas,
        case_count_expected=len(case_ids),
        shards=_shards(case_ids, shard_count),
        required_environment_names=_provider_env_names(providers),
        output_references=[{"kind": "artifact_directory", "path": "runs/battlefield"}],
        policy_ids=["battlefield-smoke-v1"],
    ).to_dict()


def public_match_plan(*, request_path: Path, shard_count: int = 1) -> dict[str, Any]:
    request = json.loads(request_path.read_text(encoding="utf-8"))
    if not isinstance(request, dict) or not isinstance(request.get("arena_id"), str):
        raise ValueError("public match request requires an arena_id")
    if request.keys() - {"arena_id", "models"}:
        raise ValueError("public match requests support only arena_id and models")
    if "models" in request and request["models"] == []:
        raise ValueError("public match models cannot be empty. Omit models for a local case.")
    return _public_plan(request["arena_id"], request.get("models", []), shard_count)


def _public_plan(arena_id: str, models: list[str], shard_count: int) -> dict[str, Any]:
    models = _models(models)
    _check_case_count(len(models), 1)
    request = {"arena_id": arena_id, "models": models}
    case_ids = [f"public-match:{arena_id}:{model}" for model in models] or [
        f"public-match:{arena_id}:local"
    ]
    providers = sorted({model.split(":", 1)[0] for model in models if ":" in model})
    return EvalPlanEnvelope(
        kind="public_match",
        generated_at=PLAN_GENERATED_AT,
        suite_fingerprint=sha256_json({"request": request}),
        core_version=CORE_VERSION,
        runner_version=RUNNER_VERSION,
        registry_hash=_registry_hash(),
        selected_providers=providers,
        selected_models=models,
        selected_arenas=_selected_arenas([arena_id]),
        case_count_expected=len(case_ids),
        shards=_shards(case_ids, shard_count),
        required_environment_names=_provider_env_names(providers),
        output_references=[{"kind": "artifact_directory", "path": "runs/public-match"}],
        policy_ids=["public-match-v1"],
    ).to_dict()


def _selected_arenas(arenas: list[str]) -> list[str]:
    available = set(arena_registry.list())
    if not isinstance(arenas, list) or not arenas or any(
        not isinstance(arena_id, str) or arena_id not in available for arena_id in arenas
    ):
        raise ValueError("plan requires known arena IDs; unknown arenas are not substituted")
    return sorted(set(arenas))


def _check_case_count(models: int, arenas: int) -> None:
    if models * arenas > MAX_PLAN_CASES:
        raise ValueError(f"plan case count exceeds {MAX_PLAN_CASES}")


def _provider_key(value: str) -> str:
    if not isinstance(value, str) or not value or value.strip() != value:
        raise ValueError("plan requires known provider namespaces")
    name = unicodedata.normalize("NFC", value.casefold()).replace("_", "-")
    # The China endpoint is a different route and must not be rewritten.
    if name == "moonshotai-cn":
        return name
    return PROVIDER_ALIASES.get(name, name)


def _models(values: list[str]) -> list[str]:
    if not isinstance(values, list):
        raise ValueError("models must be a list of provider:model references")
    selected: set[str] = set()
    for value in values:
        if not isinstance(value, str) or not value or any(
            ch.isspace() or ch in ",;|\"'" or unicodedata.category(ch).startswith("C")
            for ch in value
        ):
            raise ValueError("expected comma-separated provider:model references")
        raw, _, model = value.partition(":")
        if not raw or not model:
            raise ValueError("expected provider:model references")
        provider = _provider_key(raw)
        model = unicodedata.normalize("NFC", model)
        selected.add(f"{provider}:{model}")
        _check_case_count(len(selected), 1)
    ordered = sorted(selected, key=_model_order)
    for spec in ordered:
        provider, _, model = spec.partition(":")
        if provider == "mock":
            continue
        if provider == "builtin":
            try:
                create_builtin_agent(model)
            except KeyError as exc:
                raise ValueError("unknown built-in in plan") from exc
            continue
        key = DEFAULT_PROVIDER_ENV.get(PROVIDER_ALIASES.get(provider, provider))
        if key is None:
            raise ValueError(f"no runnable adapter for plan provider {provider!r}")
        # Construction applies the same native model checks as run. Do not
        # call act(), read a credential, perform discovery or require live access.
        ModelProviderAgent(provider, model, key)
    return ordered


def validate_plan(value: Any) -> None:
    """Reject malformed or altered supplied plans before producing aggregate output."""
    if not isinstance(value, dict) or value.get("schema_version") != EVAL_PLAN_SCHEMA_VERSION:
        raise ValueError("plan must be an eslams.eval.plan.v1 object")
    if value.get("kind") not in ("official", "battlefield", "public_match"):
        raise ValueError("plan has an unknown kind")
    count = value.get("case_count_expected")
    shards = value.get("shards")
    if type(count) is not int or count < 0 or not isinstance(shards, list) or not shards:
        raise ValueError("plan requires non-negative case count and non-empty shards")
    _check_case_count(count, 1)
    if len(shards) > MAX_PLAN_SHARDS:
        raise ValueError("too many plan shards")
    cases: list[str] = []
    for index, shard in enumerate(shards):
        if not isinstance(shard, dict):
            raise ValueError("plan shard must be an object")
        ids = shard.get("case_ids")
        if (
            not isinstance(ids, list)
            or len(ids) > count - len(cases)
            or any(not isinstance(item, str) or not item for item in ids)
            or type(shard.get("case_count")) is not int
            or shard["case_count"] != len(ids)
            or type(shard.get("shard_index")) is not int
            or shard["shard_index"] != index
            or type(shard.get("shard_count")) is not int
            or shard["shard_count"] != len(shards)
        ):
            raise ValueError("plan shard identity or case count is invalid")
        cases.extend(ids)
    if len(cases) != count or len(set(cases)) != count:
        raise ValueError("plan contains duplicate cases or inconsistent case totals")
    unhashed = {key: item for key, item in value.items() if key != "plan_hash"}
    try:
        digest = sha256_json(unhashed)
    except (ValueError, TypeError, RecursionError) as exc:
        raise ValueError("plan_hash requires finite JSON plan fields") from exc
    if value.get("plan_hash") != digest:
        raise ValueError("plan_hash does not match plan contents")

    # A matching digest alone cannot establish that these cases, suite and
    # environment requirements follow from the selections on this Core build.
    arenas = _selected_arenas(value.get("selected_arenas", []))
    models = value.get("selected_models")
    if not isinstance(models, list):
        raise ValueError("plan requires selected_models")
    if value["kind"] == "official":
        expected = official_plan(
            suite="public-smoke", providers=value.get("selected_providers", []),
            arenas=arenas, shard_count=len(shards),
        )
    elif value["kind"] == "battlefield":
        expected = battlefield_plan(pairs=models, arenas=arenas, shard_count=len(shards))
    else:
        if len(arenas) != 1:
            raise ValueError("public match requires one arena")
        expected = _public_plan(arenas[0], models, len(shards))
    if expected != value:
        raise ValueError("plan fields or suite_fingerprint disagree with the canonical plan")


def _registry_hash() -> str:
    provider_registry = load_provider_registry()
    return sha256_json([record.to_dict() for record in provider_registry.list_models()])


def _shards(case_ids: list[str], shard_count: int) -> list[dict[str, Any]]:
    maximum = min(MAX_PLAN_SHARDS, max(1, len(case_ids)))
    if (
        isinstance(shard_count, bool)
        or not isinstance(shard_count, int)
        or not 1 <= shard_count <= maximum
    ):
        raise ValueError(f"shard_count must be an integer between 1 and {maximum}")
    # The caller already enumerated component tuples. Sorting joined labels here
    # would move model suffixes ahead of their shorter prefix before sharding.
    shards = []
    for shard_index in range(shard_count):
        shard_cases = case_ids[shard_index::shard_count]
        shards.append(
            {
                "shard_index": shard_index,
                "shard_count": shard_count,
                "case_count": len(shard_cases),
                "case_ids": shard_cases,
            }
        )
    return shards


def _provider_env_names(providers: list[str]) -> list[str]:
    required = set()
    for provider in providers:
        canonical = PROVIDER_ALIASES.get(provider, provider)
        if canonical in DEFAULT_PROVIDER_ENV:
            required.add(DEFAULT_PROVIDER_ENV[canonical])
        if canonical == "tencent-hunyuan":
            required.add("TENCENTCLOUD_SECRET_KEY")
    return sorted(required)
