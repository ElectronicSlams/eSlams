import json
from copy import deepcopy

import httpx
import pytest
from test_provider_wire_v06 import _fixture

from eslams.artifacts import extract_provider_usage
from eslams.cli import main
from eslams.contracts.usage import project_receipt_usage
from eslams.publication_export import (
    _provider_model_rows,
    _receipt_pricing,
    _reconcile_usage,
    _validate_aggregate_usage,
)


def test_cli_missing_usage_is_unknown_in_every_export(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-key")
    response = _fixture("openai_responses_success.json")
    del response["usage"]
    monkeypatch.setattr(
        "eslams.agents.bounded_post", lambda *args, **kwargs: httpx.Response(200, json=response)
    )
    runs, bundle, merge = tmp_path / "runs", tmp_path / "bundle", tmp_path / "merge.json"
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
                str(runs),
            ]
        )
        == 0
    )
    score = json.loads(capsys.readouterr().out)["score"]
    assert score["aggregate_usage"]["totalTokens"] is None
    assert (
        main(
            [
                "publish",
                "export",
                "--kind",
                "uploaded-replay",
                "--artifacts",
                str(runs),
                "--out",
                str(bundle),
            ]
        )
        == 0
    )
    assert main(["publish", "validate", str(bundle), "--json"]) == 0
    assert main(["official", "merge", str(runs), "--out", str(merge)]) == 0
    total = json.loads((bundle / "aggregate_usage.json").read_text())
    group = json.loads((bundle / "provider_model_rows.jsonl").read_text())
    official = json.loads(merge.read_text())["aggregate_usage"]
    for row in (total, group, official):
        assert row["receipt_count"] == 1
        assert row["usage_complete"] is False
        assert row["usage_unavailable_reasons"]
        assert row.get("usage", row)["total_tokens"] is None


def receipt(included=True):
    return {
        "provider": "fixture",
        "model": "model",
        "usage": {
            "input_tokens": 10,
            "cached_input_tokens": 2,
            "output_tokens": 5,
            "reasoning_tokens": 3,
            "reasoning_included_in_output": included,
            "total_tokens": 15 if included else 18,
        },
    }


def test_mixed_reasoning_modes_reconcile_and_bad_totals_fail():
    rows = [receipt(), {**receipt(False), "model": "other"}]
    data = {**project_receipt_usage(rows), "pricing": _receipt_pricing(rows)}
    groups = _provider_model_rows(rows)
    assert data["usage"]["total_tokens"] == 33
    assert data["separate_reasoning_tokens"] == 3
    errors = []
    _reconcile_usage(data, groups, errors)
    assert not errors
    for field, value in (
        ("total_tokens", True),
        ("total_tokens", 30),
        ("input_tokens", -1),
        ("cached_input_tokens", 21),
        ("reasoning_tokens", 14),
    ):
        bad = deepcopy(data)
        bad["usage"][field] = value
        errors = []
        _validate_aggregate_usage(bad, errors)
        assert errors, field
    data["usage"]["input_tokens"] += 1
    data["usage"]["total_tokens"] += 1
    _reconcile_usage(data, groups, errors := [])
    assert any("disagree" in error for error in errors)


def test_unknown_and_overflow_are_distinct_from_zero():
    partial = project_receipt_usage([receipt(), {}])
    assert partial["receipt_count"] == 2 and not partial["usage_complete"]
    assert partial["usage"]["total_tokens"] is None
    large = receipt()
    large["usage"].update(input_tokens=2**64 - 6, total_tokens=2**64 - 1)
    overflow = project_receipt_usage([large, large])
    assert not overflow["usage_complete"] and overflow["usage"]["input_tokens"] is None
    zero = {
        "usage": {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "reasoning_included_in_output": True,
        }
    }
    projected = project_receipt_usage([zero])
    assert projected["usage_complete"] and projected["usage"]["total_tokens"] == 0


def test_partial_receipt_row_never_silently_undercounts(tmp_path):
    path = tmp_path / "receipts/provider_receipts.jsonl"
    path.parent.mkdir()
    path.write_text(json.dumps(receipt()) + '\n{"usage":', encoding="utf-8")
    with pytest.raises(ValueError, match="line 2"):
        extract_provider_usage(tmp_path)


def test_usage_projects_each_receipt_before_reading_the_next(tmp_path, monkeypatch):
    import eslams.artifacts as artifacts
    from eslams.contracts.usage import ReceiptUsage

    path = tmp_path / "receipts/provider_receipts.jsonl"
    path.parent.mkdir()
    rows = [{**receipt(), "fixture": label} for label in ["one\u2028row", "second"]]
    path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows),
                    encoding="utf-8")
    decoded = []
    projected = []
    read = artifacts.iter_jsonl
    add = ReceiptUsage.add

    def observe(source):
        for row in read(source):
            assert decoded == projected
            decoded.append(row["fixture"])
            yield row

    def accumulate(self, row):
        projected.append(row["fixture"])
        add(self, row)

    monkeypatch.setattr(artifacts, "iter_jsonl", observe)
    monkeypatch.setattr(ReceiptUsage, "add", accumulate)
    result = extract_provider_usage(tmp_path)
    assert result["receipt_count"] == 2 and result["usage"]["total_tokens"] == 30
    assert decoded == projected == ["one\u2028row", "second"]


@pytest.mark.parametrize("limit", ["MAX_JSONL_ROWS", "MAX_JSONL_RECORD_BYTES"])
def test_usage_reports_reader_limits_without_returning_partial_counts(tmp_path, monkeypatch, limit):
    from eslams import json_input

    path = tmp_path / "receipts/provider_receipts.jsonl"
    path.parent.mkdir()
    path.write_text((json.dumps(receipt()) + "\n") * 2, encoding="utf-8")
    monkeypatch.setattr(json_input, limit, 1)
    with pytest.raises(json_input.InputTooLarge, match="provider_receipts.jsonl"):
        extract_provider_usage(tmp_path)


def test_early_consumer_exit_closes_the_provider_receipt_stream(tmp_path, monkeypatch):
    import eslams.artifacts as artifacts

    path = tmp_path / "receipts/provider_receipts.jsonl"
    path.parent.mkdir()
    path.write_text((json.dumps(receipt()) + "\n") * 2, encoding="utf-8")
    active = []
    read = artifacts.iter_jsonl

    def observe(source):
        active.append(source)
        try:
            yield from read(source)
        finally:
            active.pop()

    monkeypatch.setattr(artifacts, "iter_jsonl", observe)
    with artifacts.open_provider_receipts(tmp_path) as stream:
        assert next(stream) == receipt()
        assert len(active) == 1
    assert not active
    assert artifacts.extract_provider_receipts(tmp_path) == [receipt(), receipt()]


def test_partial_read_error_is_not_an_absent_member(tmp_path, monkeypatch):
    import eslams.artifacts as artifacts

    path = tmp_path / "receipts/provider_receipts.jsonl"
    path.parent.mkdir()
    path.touch()

    def interrupted(source):
        yield receipt()
        raise FileNotFoundError("fixture stream interrupted")

    monkeypatch.setattr(artifacts, "iter_jsonl", interrupted)
    with pytest.raises(FileNotFoundError, match="interrupted"):
        extract_provider_usage(tmp_path)


def test_legacy_local_projection_requires_explicit_absence_of_calls():
    usage = dict.fromkeys(project_receipt_usage([])["usage"], 0)
    legacy = {"usage": usage, "pricing": _receipt_pricing([])}
    errors = []
    _reconcile_usage(legacy, [], errors)
    assert not errors
    for value in (
        {"usage": {**usage, "total_tokens": False}},
        {"pricing": _receipt_pricing([receipt()])},
    ):
        _reconcile_usage({**legacy, **value}, [], errors := [])
        assert errors


def test_streamed_receipt_totals_do_not_retain_previous_rows():
    import gc
    import weakref

    from eslams.publication_export import _PublicationReceipts

    class Row(dict):
        pass

    projection = _PublicationReceipts()
    value = Row(receipt(False))
    value["estimated_cost"] = {"source": "fixture", "cost_usd": 0.5, "status": "ok"}
    first = weakref.ref(value)
    projection.add(value)
    snapshot = projection.total.to_dict()
    del value
    gc.collect()
    assert first() is None
    projection.add(receipt())
    assert snapshot["usage"]["total_tokens"] == 18
    assert snapshot["pricing"]["cost_usd"] == 0.5
    rows = projection.rows()
    assert len(rows) == 1 and rows[0]["usage"]["total_tokens"] == 33
    assert rows[0]["pricing"]["known_cost_usd"] == 0.5
    assert rows[0]["pricing"]["cost_complete"] is False
    assert rows[0]["receipt_count"] == 2


def test_cli_publication_folds_multiple_artifacts(tmp_path):
    from eslams.agents import MockProviderAgent
    from eslams.runner import RunConfig, Runner

    expected = 0
    runs = tmp_path / "runs"
    for index in range(3):
        result = Runner().run(
            RunConfig(
                "tic-tac-toe", agent_1=MockProviderAgent(), run_id=f"run-{index}", output_dir=runs
            )
        )
        expected += extract_provider_usage(result.artifact_path)["receipt_count"]
    bundle = tmp_path / "bundle"
    assert (
        main(
            [
                "publish",
                "export",
                "--kind",
                "uploaded-replay",
                "--artifacts",
                str(runs),
                "--out",
                str(bundle),
            ]
        )
        == 0
    )
    assert main(["publish", "validate", str(bundle), "--json"]) == 0
    assert main(["official", "merge", str(runs), "--out", str(tmp_path / "total.json")]) == 0
    assert json.loads((bundle / "aggregate_usage.json").read_text())["receipt_count"] == expected
    assert (
        json.loads((bundle / "provider_model_rows.jsonl").read_text())["receipt_count"] == expected
    )
    assert (
        json.loads((tmp_path / "total.json").read_text())["aggregate_usage"]["receipt_count"]
        == expected
    )
