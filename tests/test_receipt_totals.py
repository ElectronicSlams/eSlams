"""Wire-safe denominators and one rounding rule across accounting surfaces."""

import json
from decimal import Decimal

import httpx
import pytest
from test_provider_wire_v06 import _fixture

from eslams.agents import _estimated_cost
from eslams.cli import main
from eslams.contracts.pricing import no_secret_example
from eslams.contracts.usage import MAX_TOKENS, aggregate_provider_receipts, validate_usage_summary
from eslams.hashing import canonical_json
from eslams.publication_export import _receipt_pricing, validate_publication_bundle


def receipt(cost=0.01, tokens=2, seat="player_1"):
    card = no_secret_example()
    return {
        "provider": card["provider"],
        "model": card["model"],
        "active_player": seat,
        "rate_card_reference": card,
        "usage": {
            "input_tokens": tokens,
            "output_tokens": 0,
            "total_tokens": tokens,
            "reasoning_included_in_output": True,
        },
        "estimated_cost": {"status": "ok", "cost_usd": cost, "source": "fixture"},
    }


@pytest.mark.parametrize(
    ("costs", "expected"),
    [
        ([0.1, 0.2], 0.3),
        ([0.07] * 3, 0.21),
        ([4e-13] * 3, 1e-12),
        ([4e-13] * 1000, 4e-10),
        ([1 / 3] * 3, 1.0),
        ([6e-13] * 2, 1e-12),
        ([1e6, 0.01, 0.02], 1000000.03),
    ],
)
def test_score_breakdowns_and_publication_reconcile_independent_of_order(costs, expected):
    rows = [receipt(cost=value, seat=f"seat-{i % 3}") for i, value in enumerate(costs)]
    usage, cost = aggregate_provider_receipts(rows)
    assert (usage, cost) == aggregate_provider_receipts(rows[::-1])
    assert usage["costComplete"] and cost["costComplete"]
    assert (
        expected == cost["costUsd"] == usage["totalCostUsd"] == _receipt_pricing(rows)["cost_usd"]
    )
    for dimension in ("bySeat", "byModel", "byProvider", "byAttemptKind", "byStatus"):
        values = (Decimal(str(row["observedCostUsd"])) for row in usage[dimension].values())
        assert sum(values) == Decimal(str(expected))


@pytest.mark.parametrize("amount", [10**400, 1e308, 2**63 - 1, 2**64 - 1, True, -1, float("nan")])
def test_invalid_or_unrepresentable_cost_stays_unavailable(amount):
    rows = [receipt(amount), receipt(amount)]
    usage, cost = aggregate_provider_receipts(rows)
    assert not usage["costComplete"] and cost["costUsd"] is None
    assert "cost_out_of_range" in cost["unavailableReasonCodes"]
    assert not _receipt_pricing(rows)["cost_complete"]
    canonical_json([usage, cost, _receipt_pricing(rows)])


def test_totals_above_representable_range_never_claim_completeness():
    for extra in (1, 0.01):
        rows = [receipt(2**53 - 1), receipt(extra)]
        usage, cost = aggregate_provider_receipts(rows)
        assert usage["totalCostUsd"] is None and cost["costComplete"] is False
        assert _receipt_pricing(rows)["cost_usd"] is None


def test_token_range_is_checked_per_receipt_and_after_addition():
    usage, _ = aggregate_provider_receipts([receipt(tokens=MAX_TOKENS)])
    assert usage["usageComplete"] and usage["totalTokens"] == MAX_TOKENS
    assert validate_usage_summary({**usage, "totalTokens": MAX_TOKENS + 1})
    for rows in ([receipt(tokens=MAX_TOKENS + 1)], [receipt(tokens=MAX_TOKENS), receipt(tokens=1)]):
        usage, _ = aggregate_provider_receipts(rows)
        assert not usage["usageComplete"] and usage["totalTokens"] is None
        assert "token_count_out_of_range" in usage["unavailableReasonCodes"]
        assert usage["observedPartialTotals"]["totalTokens"] is None
        assert usage["bySeat"]["player_1"]["observedInputTokens"] is None
        canonical_json(usage)


def test_estimate_overflow_and_category_rounding():
    usage = {"input_tokens": 1, "output_tokens": 1}
    rates = {"status": "ok", "input_cost_per_token": 4e-13, "output_cost_per_token": 4e-13}
    result = _estimated_cost(usage, rates)
    assert result["input_cost_usd"] + result["output_cost_usd"] == result["cost_usd"] == 1e-12
    for bad in (10**400, 1e308):
        result = _estimated_cost(
            {**usage, "input_tokens": 10**9}, {**rates, "input_cost_per_token": bad}
        )
        assert result["status"] == "cost_unavailable"
        canonical_json(result)


def test_run_registry_estimate_without_card_is_missing_not_invalid(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    monkeypatch.setattr(
        "eslams.agents.bounded_post",
        lambda *a, **kw: httpx.Response(200, json=_fixture("openai_responses_success.json")),
    )
    assert (
        main(
            [
                "run",
                "--arena",
                "tic-tac-toe",
                "--agent",
                "openai:gpt-5-mini",
                "--max-turns",
                "1",
                "--output-dir",
                str(tmp_path),
            ]
        )
        == 0
    )
    score = json.loads(capsys.readouterr().out)["score"]
    cost = score["aggregate_cost"]
    assert not cost["costComplete"]
    assert cost["unavailableReasonCodes"] == ["rate_card_reference_missing"]
    assert score["aggregate_usage"]["byModel"]["gpt-5-mini"]["observedCostUsd"] > 0


def test_run_then_publish_native_receipts_keep_same_decimal(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-key")
    calls = iter([(0, 0.1), (2, 0.2), (4, 0), (6, 0)])

    def post(*args, **kwargs):
        action, cost = next(calls)
        payload = _fixture("openrouter_chat_completions_success.json")
        payload["choices"][0]["message"]["content"] = json.dumps({"action": action})
        payload["usage"]["cost"] = cost
        return httpx.Response(200, json=payload)

    monkeypatch.setattr("eslams.agents.bounded_post", post)
    assert (
        main(
            [
                "run",
                "--arena",
                "tic-tac-toe",
                "--agent",
                "openrouter:openai/gpt-5-mini",
                "--opponent",
                "first-legal",
                "--output-dir",
                str(tmp_path / "runs"),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    bundle = tmp_path / "bundle"
    assert (
        main(
            [
                "publish",
                "export",
                "--kind",
                "uploaded-replay",
                "--artifact",
                payload["artifact"],
                "--out",
                str(bundle),
            ]
        )
        == 0
    )
    assert validate_publication_bundle(bundle)["valid"]
    total = json.loads((bundle / "aggregate_usage.json").read_text())["pricing"]["cost_usd"]
    model = json.loads((bundle / "provider_model_rows.jsonl").read_text())["pricing"]["cost_usd"]
    assert total == model == payload["score"]["aggregate_cost"]["costUsd"] == 0.3
