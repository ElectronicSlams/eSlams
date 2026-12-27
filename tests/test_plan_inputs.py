"""Prove that plan identity follows the runnable work on the current build."""

import json

import pytest

from eslams import planning
from eslams.cli import main
from eslams.contracts.provider import ProviderRuntimeConfig
from eslams.eval_runtime import (
    ResumeCheckpointRecord,
    ResumeInvariant,
    load_resume_checkpoint,
    plan_case_ids,
    should_skip_case,
    write_resume_checkpoint,
)
from eslams.hashing import sha256_file, sha256_json
from eslams.planning import battlefield_plan, official_plan, public_match_plan, validate_plan
from eslams.runner import RunConfig, Runner

ARENA = "tic-tac-toe"


@pytest.mark.parametrize(
    "pairs",
    [
        "openai :model",
        " openai:a",
        "mock:a ",
        "mock:a,,mock:b",
        "mock:a;mock:b",
        "builtin:missing-agent",
        "mock:a\tmock:b",
        'mock:"a"',
        "mock:a|mock:b",
        "mock:a\u200b",
        "no-provider:a",
        "abacus:example",
        "apodex:other",
        "shanghai-ai-lab:other",
        "sakana:other",
    ],
)
def test_cli_refuses_invalid_or_unsupported_references(pairs, capsys):
    assert main(["plan", "battlefield", "--pairs", pairs, "--arenas", ARENA, "--json"]) == 1
    captured = capsys.readouterr()
    assert not captured.out and "error:" in captured.err


def test_battlefield_uses_adapter_names_and_retains_exact_model_and_regional_route():
    plan = battlefield_plan(
        pairs=[
            "OpenAI:Model",
            "openai:Model",
            "x-ai:Exact",
            "xai:Exact",
            "gemini:g",
            "google:g",
            "deepseek:m",
            "openrouter:owner/model:free",
            "mistral:m",
            "hunyuan:h",
            "moonshotai-cn:Kimi",
            "moonshot:Kimi",
        ],
        arenas=[ARENA],
    )
    assert plan["selected_models"] == sorted(
        [
            "openai:Model",
            "xai:Exact",
            "google:g",
            "deepseek:m",
            "openrouter:owner/model:free",
            "mistral-ai:m",
            "tencent-hunyuan:h",
            "moonshotai-cn:Kimi",
            "moonshot-ai:Kimi",
        ]
    )
    assert plan["required_environment_names"] == sorted(
        [
            "DEEPSEEK_API_KEY",
            "GEMINI_API_KEY",
            "MISTRAL_API_KEY",
            "MOONSHOT_API_KEY",
            "OPENAI_API_KEY",
            "OPENROUTER_API_KEY",
            "XAI_API_KEY",
            "TENCENTCLOUD_SECRET_ID",
            "TENCENTCLOUD_SECRET_KEY",
        ]
    )
    validate_plan(plan)


def test_public_requests_are_normalized_before_identity(tmp_path):
    path = tmp_path / "request.json"

    def create(**fields):
        path.write_text(json.dumps({"arena_id": ARENA, **fields}))
        return public_match_plan(request_path=path)

    first = create(models=["Google:x", "mock:b"])
    assert first == create(models=["mock:b", "gemini:x", "mock:b"])
    assert first != create(models=["google:y", "mock:b"])
    validate_plan(first)
    assert create()["case_count_expected"] == 1
    with pytest.raises(ValueError, match="models cannot be empty"):
        create(models=[])
    for fields in [{"budget": 10}, {"budget": float("inf")}, {"models": ["mock:a;mock:b"]}]:
        with pytest.raises(ValueError):
            create(**fields)


def test_official_fingerprint_includes_selection_even_without_public_eligibility():
    def make(providers):
        return official_plan(suite="public-smoke", providers=providers, arenas=[ARENA])

    first = make(["openai", "anthropic"])
    assert first == make(["Anthropic", "OpenAI", "openai"])
    assert first["suite_fingerprint"] != make(["openai"])["suite_fingerprint"]
    assert make(["Google"]) == make(["gemini"])
    validate_plan(first)


def test_publication_rejects_a_consistent_hash_over_inconsistent_suite_data(tmp_path):
    plan = battlefield_plan(pairs=["mock:a"], arenas=[ARENA])
    plan["suite_fingerprint"] = sha256_json({"suite": "other"})
    del plan["plan_hash"]
    plan["plan_hash"] = sha256_json(plan)
    with pytest.raises(ValueError, match="suite_fingerprint"):
        validate_plan(plan)
    path = tmp_path / "input.json"
    path.write_text(json.dumps(plan))
    result = Runner().run(RunConfig(arena_id=ARENA, output_dir=tmp_path / "runs"))
    output = tmp_path / "bundle"
    assert (
        main(
            [
                "publish",
                "export",
                "--kind",
                "official-proof",
                "--plan",
                str(path),
                "--artifact",
                str(result.artifact_path),
                "--out",
                str(output),
            ]
        )
        == 1
    )
    assert not output.exists()


def test_planning_bounds_apply_before_product_and_nonfinite_hashing(monkeypatch):
    monkeypatch.setattr(planning, "MAX_PLAN_CASES", 2)
    plan = battlefield_plan(pairs=["mock:a", "mock:b"], arenas=[ARENA])
    assert plan["case_count_expected"] == 2
    with pytest.raises(ValueError, match="case count exceeds"):
        battlefield_plan(pairs=["mock:a", "mock:b"], arenas=[ARENA, "chess"])
    with pytest.raises(ValueError, match="finite"):
        validate_plan({**plan, "budget": float("nan")})


def test_order_preserves_native_route_names_but_rejects_non_comma_lists():
    assert ProviderRuntimeConfig(openrouter_provider_order=("Amazon Bedrock",))
    for invalid in ["Novita;DeepInfra", "A|B", "A\tB", '"Novita"', " Foo"]:
        with pytest.raises(ValueError, match="order"):
            ProviderRuntimeConfig(openrouter_provider_order=(invalid,))


def test_model_identity_uses_nfc_in_both_plans_and_checkpoint_keys(tmp_path):
    forms = ["mock:café", "MOCK:cafe\u0301"]
    plan = battlefield_plan(pairs=forms, arenas=[ARENA])
    assert plan == battlefield_plan(pairs=forms[:1], arenas=[ARENA])
    assert plan["case_count_expected"] == 1
    request = tmp_path / "request.json"
    request.write_text(json.dumps({"arena_id": ARENA, "models": forms}), encoding="utf-8")
    public = public_match_plan(request_path=request)
    assert public["selected_models"] == ["mock:café"]
    assert public["case_count_expected"] == 1

    run = Runner().run(RunConfig(
        arena_id=ARENA, run_id="accent", output_dir=tmp_path / "runs", archive=True,
    ))
    artifact_digest = sha256_file(run.artifact_path)

    def invariant(name, *, digest=artifact_digest):
        return ResumeInvariant(
            case_id=f"round:{name}", model_id=f"mock:{name}", artifact_digest=digest,
            suite_fingerprint=plan["suite_fingerprint"], runner_version=plan["runner_version"],
            plan_hash=plan["plan_hash"],
        )

    path = tmp_path / "checkpoint.json"
    checkpoint = ResumeCheckpointRecord(invariant("cafe\u0301"), "runs/accent.eslams")
    write_resume_checkpoint(path, [checkpoint])
    restored = load_resume_checkpoint(path)
    assert should_skip_case(restored, invariant("café"))
    assert not should_skip_case(restored, invariant("CAFÉ"))
    changed = invariant("café", digest=sha256_json({"different": True}))
    assert not should_skip_case(restored, changed)


def test_tuple_order_matches_packaged_registry():
    rows = planning.load_provider_registry().list_models()
    references = [f"{record.provider}:{record.model}" for record in rows]
    assert references == sorted(references, key=planning._model_order)


@pytest.mark.parametrize("shards", [1, 3, 5])
def test_model_prefixes_and_route_suffixes_keep_tuple_shard_order(shards):
    models = ["mock:a", "mock:a-1", "mock:a:free", "mock:\ufffd", "mock:\U00010000"]
    arenas = ["connect-four", ARENA]
    expected = [f"battlefield:{model}:{arena}" for model in models for arena in arenas]
    plan = battlefield_plan(pairs=models[::-1], arenas=arenas[::-1], shard_count=shards)
    assert plan["selected_models"] == models
    assert plan_case_ids(plan) == expected
    for index, shard in enumerate(plan["shards"]):
        assert shard["case_ids"] == expected[index::shards]
    assert plan == battlefield_plan(pairs=models, arenas=arenas, shard_count=shards)
    validate_plan(plan)


def test_public_match_orders_the_provider_before_the_model(tmp_path):
    # A colon sorts after a hyphen, so joined-string sort would reverse this pair.
    refs = ["mock:model", "mock-region:model"]
    assert sorted(refs, key=planning._model_order) == refs
    req = tmp_path / "request.json"
    req.write_text(json.dumps({"arena_id": ARENA, "models": ["mock:x:free", "mock:x"]}))
    plan = public_match_plan(request_path=req, shard_count=2)
    assert plan["selected_models"] == ["mock:x", "mock:x:free"]
    assert plan_case_ids(plan) == [
        f"public-match:{ARENA}:{model}" for model in plan["selected_models"]
    ]
