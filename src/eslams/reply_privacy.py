"""Limit provider and agent reply data before retaining any diagnostic copies."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import replace
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from eslams.model_actions import normalized_text_matches
from eslams.protocol import ActResponse, ProtocolError
from eslams.provider_credentials import credential_setting

FINISH_REASONS = frozenset({
    "max_output_tokens", "content_filter", "steered", "refusal", "max_tokens",
    "end_turn", "stop_sequence", "tool_use", "pause_turn", "model_context_window_exceeded",
    "STOP", "MAX_TOKENS", "SAFETY", "RECITATION", "LANGUAGE", "OTHER", "BLOCKLIST",
    "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT",
    "IMAGE_RECITATION", "ESCALATION", "PUP_LIMITED_DISABLED", "MALFORMED_FUNCTION_CALL",
    "MALFORMED_RESPONSE", "FINISH_REASON_UNSPECIFIED", "BLOCK_REASON_UNSPECIFIED",
    "stop", "length", "error", "tool_calls", "guardrail_intervened", "content_filtered",
    "malformed_model_output", "malformed_tool_use",
    "insufficient_system_resource", "aborted",
})
FINISH_STATUSES = frozenset({
    "completed", "failed", "incomplete", "cancelled", "queued", "in_progress",
})

Matcher = Callable[[str], bool]
_CREDENTIAL_TEXT = re.compile(
    r"(?<![\w-])(?:sk|key|token)-[a-z0-9_-]{8,}\b|\bbearer\s+[^\s,;]+|"
    r"""\b(?:api[_-]?key|authorization|password|secret|token)["']?\s*[:=]\s*\S""",
    re.IGNORECASE,
)
_IDENTIFIERS = frozenset({
    "request_id", "gateway_request_id", "provider_response_id", "locked_model_id",
    "served_model_name",
})


def _url_markers(url: str) -> set[str]:
    try:
        parts = urlsplit(url)
        values = {unquote(item) for item in (parts.username, parts.password) if item}
        for parameter in (parts.query, parts.fragment):
            values.update(
                value for name, value in parse_qsl(parameter)
                if credential_setting(name) or name.casefold() in {"auth", "sig", "jwt"}
            )
        return values
    except ValueError:
        return set()


def reply_markers(*explicit: str | None, url: str | None = None) -> set[str]:
    """Capture just the values needed for a single invocation, before transport."""
    markers = {value.strip() for value in explicit if value and value.strip()}
    if url:
        markers.update(_url_markers(url))
    for name, raw in os.environ.items():
        key = name.upper()
        value = raw.strip()
        if len(value) < 4 or value.lower() in {"none", "true", "false"}:
            continue
        if credential_setting(key) or key.endswith(("_PASSPHRASE", "_AUTHORIZATION", "_DSN")):
            markers.add(value)
            parts = value.split(None, 1)
            if len(parts) == 2 and parts[0].casefold() in {"basic", "bearer"}:
                markers.add(parts[1])
        if "://" in value and key.endswith(("_PROXY", "_URL", "_DSN")):
            markers.update(_url_markers(value))
    return {value for value in markers if value}


def marker_matcher(markers: set[str]) -> Matcher:
    return lambda text: any(value in text for value in markers)


def protected_text(value: str, matches: Matcher) -> bool:
    return normalized_text_matches(
        value, lambda text: matches(text) or _CREDENTIAL_TEXT.search(text) is not None,
    )


def _action_contains_marker(action: Any, matches: Matcher) -> bool:
    pending = [action]
    while pending:
        field = pending.pop()
        if isinstance(field, str) and protected_text(field, matches):
            return True
        if isinstance(field, dict):
            pending.extend(field.keys())
            pending.extend(field.values())
        elif isinstance(field, list):
            pending.extend(field)
    return False


def clean_fields(fields: dict[str, Any], matches: Matcher) -> dict[str, Any]:
    """Clean an already validated JSON mapping without changing the original."""
    from eslams.agents import _sensitive_receipt_key

    def clean(value: Any, key: str = "") -> Any:
        # A short secondary label may coincide with an enumerated wire value.
        # Only admit the exact completion vocabulary used by the parser.
        if isinstance(value, str) and (
            (key == "finish_reason" and value in FINISH_REASONS)
            or (key == "finish_status" and value in FINISH_STATUSES)
        ):
            return value
        if isinstance(value, str) and protected_text(value, matches):
            return None if key in _IDENTIFIERS else "[REDACTED]"
        if isinstance(value, list):
            return [clean(item) for item in value]
        if isinstance(value, dict):
            return clean_fields(value, matches)
        return value

    result = {
        key: clean(value, key) for key, value in fields.items()
        if isinstance(key, str) and not _sensitive_receipt_key(key)
        and not protected_text(key, matches)
    }
    if "locked_model_id" in result and result["locked_model_id"] is None:
        result["model_identity_source"] = None
    return result


def clean_response(response: ActResponse, matches: Matcher) -> ActResponse:
    if _action_contains_marker(response.action, matches):
        raise ProtocolError("agent action contains protected data")
    explanation = response.public_explanation
    if explanation and protected_text(explanation, matches):
        explanation = "[REDACTED]"
    return replace(response, public_explanation=explanation,
                   metadata=clean_fields(response.metadata, matches))
