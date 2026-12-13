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
    return _parse_action_payload(extract_json(text), legal_actions)


def parse_provider_move(text: str, legal_actions: list[Any]) -> ParsedModelAction:
    """Admit a complete assistant answer, never a streaming preview or embedded example."""
    source = text.strip()
    if not source:
        raise InvalidModelAction("empty_output", "model output was empty")
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", source, re.DOTALL)
    if fenced:
        source = fenced.group(1)
    try:
        payload = json.loads(source, object_pairs_hook=_unique_json_fields)
    except (ValueError, RecursionError) as exc:
        raise InvalidModelAction("invalid_json", "expected one unambiguous JSON object") from exc
    if isinstance(payload, dict):
        aliases = {"action", "action_id", "actionId"}
        if payload.keys() - aliases - {"confidence", "public_explanation", "metadata"}:
            raise InvalidModelAction("schema_mismatch", "unexpected action field")
        if len(aliases.intersection(payload)) > 1:
            raise InvalidModelAction("schema_mismatch", "conflicting action selectors")
        inner = payload.get("action")
        if (isinstance(inner, dict) and len(inner) != 1
                and {"action_id", "actionId", "payload"}.intersection(inner)):
            raise InvalidModelAction("schema_mismatch", "ambiguous action wrapper")
        selector = _action_value(payload)
        for obj in (payload, inner):
            if (isinstance(obj, dict) and {"action_id", "actionId"}.intersection(obj)
                    and not isinstance(selector, str)):
                raise InvalidModelAction("schema_mismatch", "action id must be a string")
        if isinstance(selector, str) and sum(
            action_token(action) == selector for action in legal_actions
        ) > 1:
            raise InvalidModelAction("schema_mismatch", "ambiguous legal action id")
    return _parse_action_payload(payload, legal_actions)


def _parse_action_payload(payload: Any, legal_actions: list[Any]) -> ParsedModelAction:
    token_to_action = {action_token(action): action for action in legal_actions}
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


def _unique_json_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate action JSON field")
        result[key] = value
    return result


def extract_json(text: str, *, reject_duplicate_fields: bool = False) -> Any:
    object_hook = _unique_json_fields if reject_duplicate_fields else None
    stripped = text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", stripped, re.DOTALL)
    if fenced:
        stripped = fenced.group(1)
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
    ids = {action_token(action) for action in legal_actions}
    match = re.search(r'"action_id"\s*:\s*"([^"]+)"', buffer)
    if match and match.group(1) in ids and _looks_incomplete(buffer):
        return {"status": "action_ready", "action": {"action_id": match.group(1)}}
    try:
        parsed = parse_model_action(buffer, legal_actions)
    except InvalidModelAction as exc:
        if match and match.group(1) in ids:
            return {"status": "action_ready", "action": {"action_id": match.group(1)}}
        if _looks_incomplete(buffer):
            return {"status": "incomplete"}
        return {"status": "invalid", "reason": str(exc), "code": exc.code}
    return {
        "status": "complete",
        "action": {"action_id": parsed.action_id, "payload": parsed.action},
        "explanation": parsed.public_explanation or "",
    }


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
