"""Synthetic non-streaming HTTP exchanges. No credentials or live provider required."""

import json
import zipfile
from pathlib import Path

import httpx
import pytest

from eslams.agents import HttpAgent, ModelProviderAgent
from eslams.artifacts import ArtifactValidator, read_member
from eslams.cli import main
from eslams.contracts.provider import ProviderRuntimeConfig
from eslams.deadlines import ExecutionCancelled
from eslams.hashing import canonical_json, sha256_file
from eslams.provider_exchanges import MEMBER, VERSION
from eslams.public_replay import export_public_replay
from eslams.publication_export import export_publication_bundle
from eslams.replay import render_replay_html
from eslams.runner import RunConfig, Runner

FIXTURES = Path(__file__).parent / "fixtures" / "provider"
RECEIPTS = "receipts/provider_receipts.jsonl"
CREDENTIAL = "synthetic-credential-for-test"
CANARY = "synthetic private reasoning sample"


def _fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _rows(path, member=MEMBER):
    return [json.loads(line) for line in read_member(path, member).splitlines()]


def _run(
    tmp_path,
    monkeypatch,
    *responses,
    provider="openai",
    model="gpt-5-mini",
    enabled=True,
    **options,
):
    monkeypatch.setenv("TEST_PROVIDER_KEY", CREDENTIAL)
    pending = iter(responses)

    def post(*args, **kwargs):
        response = next(pending)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr("eslams.agents.bounded_post", post)
    agent = ModelProviderAgent(
        provider,
        model,
        "TEST_PROVIDER_KEY",
        runtime_config=ProviderRuntimeConfig(**options),
    )
    result = Runner().run(
        RunConfig(
            "tic-tac-toe",
            agent,
            max_turns=1,
            output_dir=tmp_path,
            archive=True,
            run_id="run_example",
            capture_provider_exchanges=enabled,
        )
    )
    assert next(pending, None) is None
    return result.artifact_path


def test_cli_real_http_path_private_only(tmp_path, monkeypatch, capsys):
    data = _fixture("openai_responses_success.json")
    data["output"][0].update(
        summary=[{"type": "summary_text", "text": CANARY}],
        encrypted_content="opaque-canary",
    )
    data["usage"]["output_tokens_details"] = {"reasoning_tokens": 2}
    data["usage"]["input_tokens_details"] = {"cached_tokens": 3}
    data["extensions"] = {
        "headers": {"X-Unusual": "header-canary"},
        "apiKey": "key-canary",
        "auth_key": "auth-canary",
        "sig": "sig-canary",
        "logprobs": [{"bytes": [52, 53, 54], "token": "probability-canary"}],
        "url": "https://example.invalid/?auth=url-canary",
        "credentials": "other-canary",
        "echo": CREDENTIAL,
        "encoded": CREDENTIAL.replace("-", "%2D"),
        "embedded": '{"access_token":"nested-canary"}',
        "bearer": "Bearer fake-canary",
        CREDENTIAL: "hidden-value",
        "reasoning_details": [{"type": "reasoning.encrypted", "data": "encrypted-canary"}],
    }
    sent = []

    def handle(request):
        sent.append(json.loads(request.content))
        return httpx.Response(
            200,
            stream=httpx.ByteStream(json.dumps(data).encode()),
            headers={"X-Other": "unrelated-header"},
        )

    monkeypatch.setenv("OPENAI_API_KEY", CREDENTIAL)
    client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kw: client(
            transport=httpx.MockTransport(handle),
            **kw,
        ),
    )
    assert (
        main(
            [
                "run",
                "--arena",
                "tic-tac-toe",
                "--agent",
                "openai:gpt-5-mini",
                "--run-id",
                "cli-test",
                "--max-turns",
                "1",
                "--output-dir",
                str(tmp_path),
                "--capture-provider-exchanges",
            ]
        )
        == 0
    )
    output = capsys.readouterr()
    assert CANARY not in output.out + output.err
    path = tmp_path / "cli-test.eslams"
    expanded = tmp_path / "cli-test.eslams.d"
    assert not ArtifactValidator().validate(path)
    log = expanded / MEMBER
    assert log.read_bytes() == read_member(path, MEMBER)
    manifest = json.loads(read_member(path, "manifest.json"))
    assert {"path": MEMBER, "bytes": log.stat().st_size, "sha256": sha256_file(log)} in manifest[
        "files"
    ]
    (row,) = _rows(path)
    assert row["schema_version"] == VERSION
    assert row["request_body"] == sent[0]
    assert row["response_body"]["output"][0]["summary"][0]["text"] == CANARY
    assert row["response_body"]["output"][1] == data["output"][1]
    assert row["raw_usage"] == data["usage"]
    assert row["usage"]["reasoning_included_in_output"] is True
    assert row["usage"]["reasoning_tokens"] == 2
    assert row["usage"]["total_tokens"] == 16
    assert row["usage"]["cached_input_tokens"] == 3
    assert row["flags"] == ["redacted"]
    assert row["event_id"] == _rows(path, RECEIPTS)[0]["event_id"]
    assert row["latency_ms"] >= 0
    assert row["resolved_model"] == data["model"]
    assert row["returned_provider"] is None
    assert row["requested_reasoning"] is None
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            content = archive.read(name).decode()
            assert CREDENTIAL not in content and "-canary" not in content
            assert "unrelated-header" not in content
            if name != MEMBER:
                assert CANARY not in content
    assert CANARY not in render_replay_html(path).read_text(encoding="utf-8")
    replay = export_public_replay(path, tmp_path / "public")
    bundle = export_publication_bundle(
        kind="battlefield-sample",
        artifact=path,
        output_dir=tmp_path / "bundle",
    )
    for root in (replay, bundle):
        for item in root.rglob("*"):
            if item.is_file():
                assert CANARY.encode() not in item.read_bytes()
                assert MEMBER.encode() not in item.read_bytes()
    (replay / MEMBER).parent.mkdir()
    (replay / MEMBER).write_bytes(log.read_bytes())
    errors = ArtifactValidator().validate(replay, profile="public_replay_package")
    assert any("private provider exchanges" in e for e in errors)
    log.write_text("{}\n", encoding="utf-8")
    assert f"hash mismatch for {MEMBER}" in ArtifactValidator().validate(expanded)


def test_retry_then_repair(tmp_path, monkeypatch):
    bad = _fixture("openai_responses_success.json")
    bad["output"][1]["content"][0]["text"] = "not json"
    path = _run(
        tmp_path,
        monkeypatch,
        httpx.Response(429, json={"error": {"code": "rate_limit_exceeded"}}),
        httpx.Response(200, json=bad),
        httpx.Response(200, json=_fixture("openai_responses_success.json")),
        max_retries=1,
        retry_backoff_ms=0,
        action_repair_attempts=1,
        reasoning_effort="high",
    )
    rows = _rows(path)
    assert [r["attempt_index"] for r in rows] == [1, 2, 3]
    assert [r["status_code"] for r in rows] == [429, 200, 200]
    assert [r["outcome"] for r in rows] == [
        "provider_rate_limited",
        "action_response_unparseable",
        "ok",
    ]
    assert [r["event_id"] for r in rows] == [r["event_id"] for r in _rows(path, RECEIPTS)]
    assert len({r["event_id"] for r in rows}) == 3
    assert rows[2]["attempt_kind"] == "action_repair"
    assert rows[1]["request_body"] != rows[2]["request_body"]
    assert rows[0]["requested_reasoning"] == {"reasoning": {"effort": "high"}}
    assert rows[0]["usage"]["reasoning_tokens"] is None


def test_shared_fixture(tmp_path, monkeypatch):
    sample = _fixture("provider_exchange_v1.jsonl")
    path = _run(
        tmp_path,
        monkeypatch,
        httpx.Response(200, json=sample["response_body"]),
        provider="openrouter",
        model=sample["requested_model"],
        gateway_mode="disabled",
    )
    (row,) = _rows(path)
    # Exact synthetic reader contract, except the actual game prompt and elapsed time.
    for key in ("latency_ms", "request_body", "requested_reasoning"):
        row[key] = sample[key]
    assert canonical_json(row) == canonical_json(sample)


def test_gemini_partial_excludes_thinking(tmp_path, monkeypatch):
    data = _fixture("gemini_generate_content_success.json")
    data["candidates"][0]["finishReason"] = "MAX_TOKENS"
    data["usageMetadata"].update(thoughtsTokenCount=3, totalTokenCount=19)
    path = _run(
        tmp_path,
        monkeypatch,
        httpx.Response(200, json=data),
        provider="gemini",
        model="gemini-2.5-flash",
    )
    (row,) = _rows(path)
    assert row["response_body"] == data and row["finish_reason"] == "MAX_TOKENS"
    assert row["outcome"] == "provider_output_truncated"
    assert "partial" in row["flags"]
    assert row["usage"]["reasoning_included_in_output"] is False
    assert row["usage"]["reasoning_tokens"] == 3
    assert row["usage"]["total_tokens"] == 19


def test_anthropic_thinking_and_cache(tmp_path, monkeypatch):
    data = _fixture("anthropic_messages_success.json")
    data["content"][0].update(thinking=CANARY, signature="signature-canary")
    data["content"].insert(1, {"type": "redacted_thinking", "data": "opaque-canary"})
    data["usage"].update(cache_creation_input_tokens=5, cache_read_input_tokens=7)
    path = _run(
        tmp_path,
        monkeypatch,
        httpx.Response(200, json=data),
        provider="anthropic",
        model="claude-sonnet-4-20250514",
    )
    (row,) = _rows(path)
    assert row["response_body"]["content"][0]["thinking"] == CANARY
    assert "-canary" not in canonical_json(row)
    assert row["finish_reason"] == "end_turn"
    assert row["usage"]["reasoning_tokens"] is None
    assert row["usage"]["cache_read_input_tokens"] == 7
    assert row["usage"]["cache_write_input_tokens"] == 5
    assert row["usage"]["input_tokens"] == 24
    assert row["usage"]["total_tokens"] == 28


@pytest.mark.parametrize(
    ("response", "flag"),
    [
        (httpx.Response(502, content=b"bad-canary"), "response_invalid"),
        (httpx.Response(200, content=b'{"x":1,"x":2}'), "response_invalid"),
        (httpx.Response(200, content=b'data: {"bad":"bad-canary"}'), "stream_unsupported"),
        (httpx.Response(200, content=b"X" * 1048577), "response_oversized"),
        (httpx.ReadTimeout("bad-canary"), "response_unavailable"),
    ],
)
def test_loss(tmp_path, monkeypatch, response, flag):
    path = _run(tmp_path, monkeypatch, response)
    (row,) = _rows(path)
    assert flag in row["flags"] and row["response_body"] is None
    assert row["raw_usage"] is None and row["usage"]["total_tokens"] is None
    assert row["stream_events"] is None and row["request_body"]
    assert row["event_id"] == _rows(path, RECEIPTS)[0]["event_id"]
    assert "bad-canary" not in canonical_json(row)


def test_default_and_remote_act_no_capture(tmp_path, monkeypatch):
    data = _fixture("openai_responses_success.json")
    path = _run(tmp_path, monkeypatch, httpx.Response(200, json=data), enabled=False)
    with zipfile.ZipFile(path) as archive:
        assert MEMBER not in archive.namelist()
    monkeypatch.setattr(
        "eslams.agents.bounded_post",
        lambda *a, **k: httpx.Response(
            200,
            request=httpx.Request("POST", "https://example.invalid/act"),
            json={"action": 1, "metadata": {"provider": "anthropic"}},
        ),
    )
    result = Runner().run(
        RunConfig(
            "tic-tac-toe",
            HttpAgent("https://example.invalid/act"),
            max_turns=1,
            output_dir=tmp_path,
            capture_provider_exchanges=True,
        )
    )
    assert not (result.artifact_path / MEMBER).exists()


def test_failed_attempt_unverified_usage_and_gateway(tmp_path, monkeypatch):
    data = {
        "error": {
            "message": "synthetic rejection",
            "metadata": {"usage": {"input_tokens": 4, "output_tokens": 1}},
        },
        "diagnostic": "sensitive-route-value",
        "provider_name": "test-route",
        "endpoint_kind": "chat_completions",
    }
    path = _run(
        tmp_path,
        monkeypatch,
        httpx.Response(400, json=data),
        gateway_mode="platform_gateway",
        gateway_base_url="https://example.invalid/?token=sensitive-route-value",
    )
    (row,) = _rows(path)
    assert "sensitive-route-value" not in canonical_json(row)
    assert row["raw_usage"] == data["error"]["metadata"]["usage"]
    assert row["usage"]["total_tokens"] == 5
    assert row["usage"]["total_tokens_source"] == "derived_input_plus_output"
    assert {"upstream_unobserved", "redacted", "usage_unverified"} <= set(row["flags"])
    assert row["status_code"] == 400 and row["outcome"] == "provider_request_rejected"
    assert row["returned_provider"] == "test-route"
    assert row["returned_endpoint"] == "chat_completions"
    assert row["resolved_model"] is None


def test_capture_limit_keeps_attempt_and_receipt(tmp_path, monkeypatch):
    monkeypatch.setattr("eslams.provider_exchanges.MAX_LOG_BYTES", 8192)
    data = _fixture("openai_responses_success.json")
    data["large"] = "x" * 10000
    path = _run(tmp_path, monkeypatch, httpx.Response(200, json=data))
    (row,) = _rows(path)
    assert row["request_body"] is None and row["response_body"] is None
    assert row["flags"] == ["capture_limit"]
    assert row["usage"]["total_tokens"] == 16
    assert row["outcome"] == "ok" and row["event_id"] == _rows(path, RECEIPTS)[0]["event_id"]


def test_split_echo_and_no_usage(tmp_path, monkeypatch):
    data = _fixture("openai_responses_success.json")
    data.pop("usage")
    data["output"][0]["summary"] = [
        {"type": "summary_text", "text": CREDENTIAL[:8]},
        {"type": "summary_text", "text": CREDENTIAL[8:]},
    ]
    path = _run(tmp_path, monkeypatch, httpx.Response(200, json=data))
    (row,) = _rows(path)
    assert row["response_body"] is None and row["raw_usage"] is None
    assert row["flags"] == ["redacted", "usage_unavailable"]
    assert all(v is None for v in row["usage"].values())


def test_missing_key_never_dispatched(tmp_path, monkeypatch):
    monkeypatch.delenv("NO_PROVIDER_KEY", raising=False)
    agent = ModelProviderAgent("openai", "gpt-5-mini", "NO_PROVIDER_KEY")
    result = Runner().run(
        RunConfig(
            "tic-tac-toe",
            agent,
            output_dir=tmp_path,
            capture_provider_exchanges=True,
        )
    )
    assert _rows(result.artifact_path, RECEIPTS)[0]["outcome"] == "provider_auth_failed"
    assert not (result.artifact_path / MEMBER).exists()


def test_cohere_usage_tokens_and_secondary_key(tmp_path, monkeypatch):
    monkeypatch.setenv("CO_API_KEY", "other-credential-canary")
    data = _fixture("cohere_chat_thinking.json")
    data["extra"] = {"reasoning": "other-credential-canary"}
    path = _run(
        tmp_path,
        monkeypatch,
        httpx.Response(200, json=data),
        provider="cohere",
        model="command-a-reasoning-08-2025",
    )
    (row,) = _rows(path)
    assert row["raw_usage"] == data["usage"]
    assert row["response_body"]["message"] == data["message"]
    assert "other-credential-canary" not in canonical_json(row)


def test_nested_reasoning_control(tmp_path, monkeypatch):
    data = _fixture("qwen_dashscope_success.json")
    path = _run(
        tmp_path,
        monkeypatch,
        httpx.Response(200, json=data),
        provider="qwen",
        model="qwen-plus",
        reasoning="enabled",
    )
    (row,) = _rows(path)
    assert row["finish_reason"] == "stop"
    assert row["requested_reasoning"] == {"parameters": {"enable_thinking": True}}


def test_cancelled_before_receipt_retains_dispatch_identity(tmp_path, monkeypatch):
    path = _run(tmp_path, monkeypatch, ExecutionCancelled("cancelled"))
    (row,) = _rows(path)
    assert not _rows(path, RECEIPTS)
    assert "receipt_missing" in row["flags"]
    assert row["outcome"] == "operator_cancelled"
    assert row["provider"] == "openai"
    assert row["provider_endpoint"] == "openai_responses"
    assert row["requested_model"] == "gpt-5-mini"
    assert row["resolved_model"] is None and row["response_body"] is None
    assert row["event_id"] == _fixture("provider_exchange_v1.jsonl")["event_id"]
