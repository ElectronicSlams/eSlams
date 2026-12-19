"""Shared model-action parsing, schema, and retry contracts."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote

from eslams.action_descriptors import action_token
from eslams.arena import _same_json_action
from eslams.protocol import ActResponse, ProtocolError

INVALID_ACTION_CODES: tuple[str, ...] = (
    "invalid_json",
    "schema_mismatch",
    "unknown_action_id",
    "illegal_action_for_state",
    "action_valid_but_wrong_actor",
    "empty_output",
    "timeout_before_action",
    "provider_error",
)


class InvalidModelAction(ProtocolError):
    """Raised when a model output cannot be mapped to a legal Core action."""

    def __init__(self, code: str, detail: str) -> None:
        if code not in INVALID_ACTION_CODES:
            code = "schema_mismatch"
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")

    def to_dict(self) -> dict[str, str]:
        return {"code": self.code, "detail": self.detail}


@dataclass(frozen=True)
class ParsedModelAction:
    action: Any
    action_id: str
    confidence: float | None
    public_explanation: str | None


def parse_model_action(text: str, legal_actions: list[Any]) -> ParsedModelAction:
    """Parse a provider response into one legal action using the shared policy."""

    if not text.strip():
        raise InvalidModelAction("empty_output", "model output was empty")
    token_to_action = {action_token(action): action for action in legal_actions}
    try:
        payload = extract_json(text, reject_duplicate_fields=True)
    except (ValueError, RecursionError) as exc:
        raise InvalidModelAction("invalid_json", "expected unambiguous action JSON") from exc
    if not isinstance(payload, dict):
        raise InvalidModelAction(
            "invalid_json",
            "model response must be a JSON object with action",
        )

    action_value = _action_value(payload)
    if action_value is _MISSING:
        raise InvalidModelAction("schema_mismatch", "response.action is required")

    action = coerce_action(action_value, legal_actions, token_to_action)
    try:
        response = ActResponse.from_mapping({**payload, "action": action})
    except ProtocolError as exc:
        raise InvalidModelAction("schema_mismatch", str(exc)) from exc
    return ParsedModelAction(
        action=action,
        action_id=action_token(action),
        confidence=response.confidence,
        public_explanation=response.public_explanation,
    )


class _DuplicateActionField(ValueError):
    pass


def _unique_json_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateActionField("duplicate action JSON field")
        result[key] = value
    return result


def strip_json_fence(text: str) -> str:
    """Remove one complete Markdown fence using bounded delimiter checks."""
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    if len(stripped) < 6 or not stripped.endswith("```"):
        return ""
    return stripped[3:-3].removeprefix("json").strip()


def extract_json(text: str, *, reject_duplicate_fields: bool = False) -> Any:
    object_hook = _unique_json_fields if reject_duplicate_fields else None
    stripped = strip_json_fence(text)
    try:
        return json.loads(stripped, object_pairs_hook=object_hook)
    except json.JSONDecodeError:
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start != -1 and end > start:
            with_json = stripped[start : end + 1]
            try:
                return json.loads(with_json, object_pairs_hook=object_hook)
            except json.JSONDecodeError:
                return None
    return None


def coerce_action(
    value: Any,
    legal_actions: list[Any],
    token_to_action: dict[str, Any] | None = None,
) -> Any:
    tokens = token_to_action or {action_token(action): action for action in legal_actions}
    if isinstance(value, str) and value in tokens:
        return tokens[value]
    for action in legal_actions:
        if _same_json_action(value, action):
            return action
    if isinstance(value, str):
        raise InvalidModelAction("unknown_action_id", "unknown action id")
    raise InvalidModelAction("illegal_action_for_state", "model returned illegal action")


def find_legal_action(text: str, legal_actions: list[Any]) -> Any:
    raise InvalidModelAction(
        "invalid_json",
        "model response must be a JSON object with action",
    )


def invalid_action_retry_prompt(
    prompt: str,
    legal_actions: list[Any],
    error: Exception | None,
) -> str:
    detail = str(error) if error is not None else "response was invalid"
    legal_ids = [action_token(action) for action in legal_actions]
    return (
        f"{prompt}\n\nYour previous answer was invalid: {detail}.\n"
        "Return exactly one JSON object with action first. Use either "
        '{"action": {"action_id": "..."} } or the legacy {"action": ...} form. '
        f"The action_id must be one of: {json.dumps(legal_ids, ensure_ascii=False)}. "
        "No markdown. No prose outside the JSON object."
    )


def action_output_schema(legal_actions: list[Any], *, max_enum: int = 200) -> dict[str, Any]:
    legal_ids = [action_token(action) for action in legal_actions]
    action_id_schema: dict[str, Any] = {"type": "string"}
    if len(legal_ids) <= max_enum:
        action_id_schema["enum"] = legal_ids
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["action", "public_explanation"],
        "properties": {
            "action": {
                "type": "object",
                "additionalProperties": False,
                "required": ["action_id"],
                "properties": {"action_id": action_id_schema},
            },
            "public_explanation": {"type": "string", "maxLength": 500},
        },
    }


def streaming_action_status(buffer: str, legal_actions: list[Any]) -> dict[str, Any]:
    """Return a provider-independent parse status for a streamed response buffer."""

    if not buffer.strip():
        return {"status": "incomplete"}
    try:
        parsed = parse_model_action(buffer, legal_actions)
    except InvalidModelAction as exc:
        if _looks_incomplete(buffer) and not isinstance(exc.__cause__, _DuplicateActionField):
            return _preview_action(buffer, legal_actions)
        return {"status": "invalid", "reason": str(exc), "code": exc.code}
    return {
        "status": "complete",
        "action": {"action_id": parsed.action_id, "payload": parsed.action},
        "explanation": parsed.public_explanation or "",
    }


def _preview_action(buffer: str, legal_actions: list[Any]) -> dict[str, Any]:
    """Preview only an ID wrapper that lacks closing braces and nothing else."""
    prefix = buffer.strip()
    if not prefix.startswith("{") or not prefix.endswith(('"', "}")):
        return {"status": "incomplete"}
    for suffix in ("}", "}}"):
        try:
            payload = json.loads(prefix + suffix, object_pairs_hook=_unique_json_fields)
        except _DuplicateActionField:
            return {"status": "invalid", "reason": "duplicate action field", "code": "invalid_json"}
        except (ValueError, RecursionError):
            continue
        if not isinstance(payload, dict):
            break
        wrapped = payload.get("action") if set(payload) == {"action"} else payload
        if not isinstance(wrapped, dict) or set(wrapped) not in ({"action_id"}, {"actionId"}):
            break
        if not isinstance(_action_value(payload), str):
            break
        try:
            parsed = parse_model_action(prefix + suffix, legal_actions)
        except InvalidModelAction:
            break
        return {"status": "action_ready", "action": {"action_id": parsed.action_id}}
    return {"status": "incomplete"}


_MISSING = object()


def _action_value(payload: dict[str, Any]) -> Any:
    if "action_id" in payload:
        return payload["action_id"]
    if "actionId" in payload:
        return payload["actionId"]
    action = payload.get("action", _MISSING)
    if isinstance(action, dict):
        if "action_id" in action:
            return action["action_id"]
        if "actionId" in action:
            return action["actionId"]
        if "payload" in action:
            return action["payload"]
    return action


def _looks_incomplete(buffer: str) -> bool:
    stripped = buffer.strip()
    if stripped.count("{") > stripped.count("}"):
        return True
    if stripped.count("[") > stripped.count("]"):
        return True
    return stripped.endswith((",", ":", '"'))


_JSON_ESCAPE_RUN = re.compile(r'(?:\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))+')


def normalized_text_matches(value: str, matches: Callable[[str], bool]) -> bool:
    """Inspect a single provider string without parsing it as an action."""
    if matches(value):
        return True
    # Bound the work even when a provider repeatedly escapes its output.
    for _ in range(8):
        url_decoded = unquote(value)
        if url_decoded != value and matches(url_decoded):
            return True
        normalized = _JSON_ESCAPE_RUN.sub(
            lambda match: str(json.loads('"' + match.group(0) + '"')), url_decoded,
        )
        if normalized == value:
            return False
        if matches(normalized):
            return True
        value = normalized
    return True  # Still nested after the inspection limit.


def action_text_matches(text: str, matches: Callable[[str], bool]) -> bool:
    """Inspect wire prose and parsed action fields before accepting an action."""
    try:
        if normalized_text_matches(text, matches):
            return True
        pending = [extract_json(text)]
        while pending:
            value = pending.pop()
            if isinstance(value, str) and normalized_text_matches(value, matches):
                return True
            if isinstance(value, dict):
                pending.extend(value.keys())
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
    except (ValueError, RecursionError):
        return True  # The action could not be checked reliably.
    return False
