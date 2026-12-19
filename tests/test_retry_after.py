"""Deterministic HTTP date parsing and end-to-end provider error custody."""

import json
from datetime import datetime, timezone

import httpx
import pytest
from test_model_agents import _openai_wire, _request

from eslams.agents import ModelProviderAgent
from eslams.contracts.provider import ProviderRuntimeConfig
from eslams.providers import azure
from eslams.providers.retry_after import retry_after_seconds
from eslams.runner import RunConfig, Runner


def parse(*values, now=None):
    response = httpx.Response(429, headers=[("Retry-After", value) for value in values])
    return retry_after_seconds(response, now=now)


@pytest.mark.parametrize("value", ["-5", "1e2", "+10", "1_0", "10.5", "NaN", "-0"])
def test_delay_only_accepts_ascii_digits(value):
    assert parse(value) is None


def test_repeated_headers_keep_maximum_valid_delay():
    assert parse("invalid", "12", "8") == 12
    assert parse("000", " \t003 ") == 3
    assert parse("0" * 500 + "2") == 2
    assert parse("9" * 400) > 86_400
    assert (
        azure.retry_after_seconds(
            httpx.Response(
                429,
                headers=[
                    ("retry-after-ms", "2750"),
                    ("retry-after-ms", "invalid"),
                    ("retry-after-ms", "250"),
                ],
            )
        )
        == 2.75
    )
    assert (
        azure.retry_after_seconds(
            httpx.Response(
                429,
                headers={"retry-after-ms": "9" * 400},
            )
        )
        > 86_400
    )


@pytest.mark.parametrize(
    "suffix",
    [
        "IST",
        "CST",
        "BST",
        "AST",
        "PST",
        "GMT+05:30",
        "+05:30",
        "-0000",
        "XYZ",
        "UTC",
    ],
)
def test_mail_zones_are_not_http_dates(suffix):
    assert parse(f"Fri, 01 Jan 2027 00:00:00 {suffix}") is None


def test_http_dates_use_utc_and_rolling_century():
    now = datetime(2026, 12, 12, tzinfo=timezone.utc)
    delta = (datetime(2027, 1, 1, tzinfo=timezone.utc) - now).total_seconds()
    for date in [
        "Fri, 01 Jan 2027 00:00:00 GMT",
        "Friday, 01-Jan-27 00:00:00 GMT",
        "Fri Jan  1 00:00:00 2027",
    ]:
        assert parse(date, now=now) == delta
    for year in (2068, 2069, 2076):
        target = datetime(year, 1, 1, tzinfo=timezone.utc)
        assert (
            parse(f"Sunday, 01-Jan-{year % 100} 00:00:00 GMT", now=now)
            == (target - now).total_seconds()
        )
    assert parse("Sunday, 01-Jan-77 00:00:00 GMT", now=now) == 0
    assert parse("Sunday, 12-Dec-76 00:00:01 GMT", now=now) == 0
    assert parse("Sunday, 12-Dec-76 00:00:00 GMT", now=now) > 0


def test_utc_end_of_day_leap_second_syntax():
    now = datetime(2016, 12, 31, 23, 59, tzinfo=timezone.utc)
    assert parse("Sat, 31 Dec 2016 23:59:59 GMT", now=now) == 59
    assert parse("Sat, 31 Dec 2016 23:59:60 GMT", now=now) == 60
    assert parse("Sat, 31 Dec 2016 23:59:61 GMT", now=now) is None
    assert parse("Sat, 31 Dec 2016 12:59:60 GMT", now=now) is None
    assert parse("Sun, 01 Jan 2017 23:59:60 GMT", now=now) == 86460


def test_invalid_hint_uses_backoff_and_marks_receipt(monkeypatch):
    responses = iter(
        [
            httpx.Response(429, headers={"Retry-After": "-1"}, json={"error": {"code": 429}}),
            httpx.Response(200, json=_openai_wire('{"action":1}')),
        ]
    )
    delays = []
    monkeypatch.setenv("OPENAI_API_KEY", "offline-fixture")
    monkeypatch.setattr("eslams.agents.bounded_post", lambda *a, **kw: next(responses))
    monkeypatch.setattr("eslams.agents.sleep_with_cancellation", delays.append)
    agent = ModelProviderAgent(
        "openai",
        "gpt-test",
        "OPENAI_API_KEY",
        runtime_config=ProviderRuntimeConfig(max_retries=1, retry_jitter=False),
    )
    assert agent.act(_request()).action == 1
    assert delays == [0.25]
    assert agent.attempt_receipts[0]["retry_after_invalid"] is True
    assert agent.attempt_receipts[0]["retry_after_ms"] is None


@pytest.mark.parametrize("header", [None, "60", "9" * 400])
def test_refused_wait_keeps_runner_error_and_receipt_aligned(monkeypatch, tmp_path, header):
    sent = []

    def post(*args, **kwargs):
        sent.append(1)
        return httpx.Response(
            429,
            json={"error": {"code": 429}},
            headers={"Retry-After": header} if header else {},
        )

    monkeypatch.setenv("OPENAI_API_KEY", "offline-fixture")
    monkeypatch.setattr("eslams.agents.bounded_post", post)
    monkeypatch.setattr("eslams.agents.sleep_with_cancellation", lambda _: pytest.fail("no wait"))
    agent = ModelProviderAgent(
        "openai",
        "gpt-test",
        "OPENAI_API_KEY",
        runtime_config=ProviderRuntimeConfig(max_retries=1, retry_backoff_ms=60000),
    )
    result = Runner().run(
        RunConfig(
            arena_id="tic-tac-toe",
            agent_1=agent,
            agent_2="first-legal",
            output_dir=tmp_path,
            time_budget_ms=3000,
            archive=False,
        )
    )
    assert sent == [1]
    error = json.loads((result.artifact_path / "logs/errors.jsonl").read_text())
    receipt = json.loads((result.artifact_path / "receipts/provider_receipts.jsonl").read_text())
    assert error["response_metadata"]["error_kind"] == receipt["outcome"] == "provider_rate_limited"
    assert "provider_rate_limited" in result.score.invalid_reason
