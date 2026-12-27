"""Display limits preserve complete graphemes and distinguish omitted text."""

import json
from types import SimpleNamespace

import httpx
import pytest
from test_model_agents import _openai_wire, _request

from eslams.agents import ModelProviderAgent, _redact_sensitive_text
from eslams.cli import _provider_error_summary
from eslams.diagnostics import diagnostic_excerpt
from eslams.runner import _safe_error_text


@pytest.mark.parametrize(
    "cluster",
    [
        "🇮🇳", "👍🏽", "e\u0301", "👩\u200d💻", "1\ufe0f\u20e3",
        "\U0001f3f4\U000e0067\U000e0062\U000e007f", "क्\u200dष", "한",
    ],
)
def test_cuts_only_at_safe_boundaries(cluster):
    value = "a" * 499 + cluster + " completed"
    snippet = diagnostic_excerpt(value)
    assert len(snippet) <= 500
    assert "truncated" in snippet
    assert snippet.endswith(cluster + " completed")
    for count in (*range(285, 324), *range(527, 565)):
        original = "x" * count + cluster + "y" * (700 - count)
        excerpt = diagnostic_excerpt(original)
        assert len(excerpt) <= 500
        start, _, end = excerpt.split("…")
        assert set((start + end).replace(cluster, "")) <= {"x", "y", " "}


def test_marker_distinguishes_omitted_middles_and_handles_unsplittable_text():
    head, tail = ("界" * 550, "x" * 550)
    first = diagnostic_excerpt(head + "🇮🇳" + tail)
    second = diagnostic_excerpt(head + "🇮🇹" + tail)
    assert first != second
    assert first.startswith("界") and first.endswith("x")
    assert len(first) == 500
    assert "truncated" in diagnostic_excerpt("e" + "\u0301" * 700)
    assert "\u0301" not in diagnostic_excerpt("e" + "\u0301" * 700)
    assert diagnostic_excerpt("界" * 500) == "界" * 500


def test_redaction_precedes_display_and_marker(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    original = "starting " + "a" * 650 + " token=sample"
    other = original.replace("sample", "example")
    expected = _redact_sensitive_text(original)
    assert expected == _redact_sensitive_text(other)
    assert "sample" not in expected and "[REDACTED]" in expected
    assert expected == _safe_error_text(ValueError(original))
    record = {"response_metadata": {"error_kind": "demo", "error": original}}
    (logs / "errors.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    summary = _provider_error_summary(SimpleNamespace(expanded_path=tmp_path))
    assert summary["message"] == expected


def test_provider_diagnostic_does_not_change_the_action_or_explanation(monkeypatch):
    explanation = "description " + "a" * 470 + "👩\u200d💻 completed"
    text = json.dumps({"action": 1, "public_explanation": explanation}, ensure_ascii=False)

    def respond(url, **kwargs):
        return httpx.Response(200, json=_openai_wire(text), request=httpx.Request("POST", url))

    monkeypatch.setenv("OFFLINE_EXAMPLE_KEY", "testing-only")
    monkeypatch.setattr("eslams.agents.bounded_post", respond)
    response = ModelProviderAgent("openai", "gpt-test", "OFFLINE_EXAMPLE_KEY").act(_request())
    assert response.action == 1 and response.public_explanation == explanation
    snippet = response.metadata["raw_action_text"]
    assert "truncated" in snippet and "👩\u200d💻 completed" in snippet
    assert len(snippet) <= 500
