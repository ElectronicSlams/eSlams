"""Opt-in private research observations. Never attach these to an ActResponse or receipt."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from eslams.contracts.provider import provider_attempt_event_id
from eslams.hashing import canonical_json
from eslams.model_actions import normalized_text_matches
from eslams.protocol import MAX_RESPONSE_BYTES, validate_json_payload

MEMBER = "private/provider_exchanges.jsonl"
VERSION = "eslams.provider.exchange.v1"
MAX_LOG_BYTES = 16 * 1024 * 1024
_USAGE_FIELDS = (
    "input_tokens", "cached_input_tokens", "cache_read_input_tokens", "cache_write_input_tokens",
    "output_tokens", "reasoning_tokens", "total_tokens", "reasoning_included_in_output",
    "cached_input_is_subset", "total_tokens_source",
)
_PRIVATE_KEY = re.compile(
    r"authorization|headers?|cookie|credentials?|password|secret|signature|encrypted|"
    r"redacted|ciphertext|privatekey|apikey|accesskey|sessionid|projectid|workspaceid|"
    r"^(?:auth|key|token|tokens|bearer|jwt|data|blob)$|token$"
)
_SECRET_TEXT = re.compile(
    r"(?i)\b(?:bearer|basic)\s+\S+|\b(?:sk-|gh[pousr]_|AIza|AKIA)[\w-]{6,}|"
    r"-----BEGIN [^\n]*PRIVATE KEY|https?://[^\s\"<>]*[?@#]|"
    r"(?:authorization|cookie|api[_ -]?key|password|secret|credential|token|signature|"
    r"encrypted[_ -]?content|headers?)['\"]?\s*[:=]"
)
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,255}")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON field")
    return result


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _first(value: Any) -> dict[str, Any]:
    return _object(value[0]) if isinstance(value, list) and value else {}


def _reasoning(body: dict[str, Any]) -> dict[str, Any] | None:
    keys = ("reasoning", "reasoning_effort", "thinking", "enable_thinking",
            "thinking_budget", "include_reasoning", "reasoning_enabled")
    result = {k: body[k] for k in keys if k in body}
    for group in ("generationConfig", "chat_template_kwargs", "extra_body"):
        options = _object(body.get(group))
        for key in (*keys, "thinkingConfig"):
            if key in options:
                result.setdefault(group, {})[key] = options[key]
    return result or None


@dataclass(repr=False)
class _Attempt:
    index: int
    credentials: set[str]
    request: dict[str, Any]
    started: float = field(default_factory=time.perf_counter)
    response: bytes | None = None
    status: int | None = None
    latency: int | None = None
    flags: set[str] = field(default_factory=set)

    def finish(self, status: int | None, body: bytes | None) -> None:
        self.latency = int((time.perf_counter() - self.started) * 1000)
        self.status = status
        self.response = body

    def _sensitive(self, value: str) -> bool:
        return normalized_text_matches(
            value, lambda s: bool(_SECRET_TEXT.search(s)) or any(k in s for k in self.credentials),
        )

    def _clean(self, value: Any, depth: int = 0) -> Any:
        if depth > 48:
            raise ValueError("excessive nesting")
        if isinstance(value, dict):
            kind = str(value.get("type", "")).lower()
            if "encrypted" in kind or "redacted" in kind:
                self.flags.add("redacted")
                return None
            result = {}
            for key, child in value.items():
                compact = re.sub("[^a-z0-9]", "", key.casefold())
                if _PRIVATE_KEY.search(compact) or self._sensitive(key):
                    self.flags.add("redacted")
                    continue
                result[key] = self._clean(child, depth + 1)
            return result
        if isinstance(value, list):
            return [self._clean(child, depth + 1) for child in value]
        if isinstance(value, str) and self._sensitive(value):
            self.flags.add("redacted")
            return None
        return value

    def _body(self, raw: bytes | dict[str, Any] | None, side: str) -> dict[str, Any] | None:
        if raw is None:
            self.flags.add(f"{side}_unavailable")
            return None
        try:
            if isinstance(raw, bytes):
                if len(raw) > MAX_RESPONSE_BYTES:
                    self.flags.add(f"{side}_oversized")
                    return None
                if raw.lstrip().startswith((b"data:", b"event:")):
                    self.flags.add("stream_unsupported")
                    return None
                raw = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
            if not isinstance(raw, dict):
                raise ValueError("unsupported envelope")
            validate_json_payload(raw)
            return self._clean(raw)  # type: ignore[no-any-return]
        except (ValueError, TypeError, RecursionError, OverflowError):
            self.flags.add(f"{side}_invalid")
            return None

    def _identifier(self, value: Any) -> str | None:
        if value is None:
            return None
        if (isinstance(value, str) and _IDENTIFIER.fullmatch(value)
                and "://" not in value and not self._sensitive(value)):
            return value
        self.flags.add("redacted")
        return None

    def row(self, receipt: dict[str, Any]) -> dict[str, Any]:
        request = self._body(self.request, "request")
        response = self._body(self.response, "response")
        body = response or {}
        finish = (body.get("stop_reason") or body.get("stopReason")
                  or _first(body.get("choices")).get("finish_reason")
                  or _first(body.get("candidates")).get("finishReason")
                  or _object(body.get("incomplete_details")).get("reason")
                  or body.get("finish_reason"))
        raw_usage = next((node[key] for node in (
            body, _object(body.get("result")), _object(body.get("error")),
            _object(_object(body.get("error")).get("metadata")),
        ) for key in ("usage", "usageMetadata") if isinstance(node.get(key), dict)), None)
        usage = _object(receipt.get("usage"))
        if not usage:
            self.flags.add("usage_unavailable")
        if usage.get("usage_validation_errors"):
            self.flags.add("usage_invalid")
        if self.status is not None and self.status >= 400 and raw_usage is not None:
            self.flags.add("usage_unverified")
        if receipt.get("outcome") in ("provider_output_truncated", "provider_interrupted"):
            self.flags.add("partial")
        if receipt.get("gateway_mode") in ("generic_base_url", "platform_gateway"):
            self.flags.add("upstream_unobserved")
        return {
            "schema_version": VERSION,
            **{key: receipt.get(key) for key in (
                "run_id", "event_id", "logical_action_id", "turn_id", "seat_id",
                "attempt_index", "attempt_kind", "outcome", "gateway_mode",
            )},
            "provider": self._identifier(receipt.get("provider")),
            "requested_model": self._identifier(receipt.get("model")),
            "resolved_model": self._identifier(receipt.get("locked_model_id")),
            "returned_provider": self._identifier(body.get("provider")),
            "provider_endpoint": self._identifier(receipt.get("endpoint_kind")),
            "returned_endpoint": self._identifier(body.get("endpoint")),
            "requested_reasoning": _reasoning(request or {}),
            "status_code": self.status if self.status is not None else receipt.get("status_code"),
            "finish_reason": self._identifier(finish),
            "latency_ms": self.latency,
            "request_body": request, "response_body": response, "stream_events": None,
            "raw_usage": raw_usage,
            "usage": {k: usage.get(k) for k in _USAGE_FIELDS},
            "flags": sorted(self.flags),
        }


@dataclass(repr=False)
class _Action:
    attempts: list[_Attempt] = field(default_factory=list)
    credentials: set[str] = field(default_factory=set)
    index: int = 0


_action: ContextVar[_Action | None] = ContextVar("provider_exchange_action", default=None)


@contextmanager
def observe_action(enabled: bool) -> Iterator[list[_Attempt]]:
    action = _Action() if enabled else None
    token = _action.set(action)
    try:
        yield action.attempts if action else []
    finally:
        _action.reset(token)


def prepare_attempt(index: int, credentials: set[str]) -> None:
    action = _action.get()
    if action is not None:
        action.index = index
        action.credentials = credentials


def observe_post(payload: dict[str, Any], headers: dict[str, str]) -> _Attempt | None:
    action = _action.get()
    if action is None or not action.index:
        return None
    # Header values are used only to reject credential echoes (including IAM tokens).
    secrets = set(action.credentials)
    for name, value in headers.items():
        if _PRIVATE_KEY.search(name.lower().replace("-", "")):
            secrets.update((value, value.split(" ")[-1]))
    secrets.discard("")
    attempt = _Attempt(action.index, secrets, payload)
    action.attempts.append(attempt)
    return attempt


def append_exchanges(
    log: bytearray, attempts: list[_Attempt], receipts: list[dict[str, Any]], *,
    run_id: str, logical_action_id: str, turn_id: int, seat_id: str,
    case_id: str | None, case_attempt_index: int,
) -> None:
    """Join after the action deadline. Never feed research observations into accounting."""
    by_index = {r["attempt_index"]: r for r in receipts}
    for attempt in tuple(attempts):
        receipt = by_index.get(attempt.index)
        if receipt is None:
            # A deadline can interrupt an in-flight attempt before receipt publication.
            attempt.flags.add("receipt_missing")
            receipt = {
                "run_id": run_id, "logical_action_id": logical_action_id,
                "turn_id": turn_id, "seat_id": seat_id, "attempt_index": attempt.index,
                "event_id": provider_attempt_event_id(
                    physical_run_id=run_id, case_id=case_id, case_attempt_index=case_attempt_index,
                    logical_action_id=logical_action_id, attempt_index=attempt.index,
                ),
            }
        row = attempt.row(receipt)
        line = (canonical_json(row) + "\n").encode()
        if len(log) + len(line) > MAX_LOG_BYTES:
            row.update(request_body=None, response_body=None, raw_usage=None,
                       requested_reasoning=None, flags=[*row["flags"], "capture_limit"])
            line = (canonical_json(row) + "\n").encode()
        if len(log) + len(line) > MAX_LOG_BYTES:
            return
        log.extend(line)
