"""Documented native choice wires. No credentials, default network or model discovery."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Protocol

from eslams.deadlines import ExecutionCancelled, current_deadline, remaining_seconds
from eslams.decisions import (
    Answer,
    Capabilities,
    DecisionError,
    Question,
    Usage,
    _result,
    _validate,
)
from eslams.hashing import canonical_json
from eslams.protocol import MAX_RESPONSE_BYTES


class API(Enum):
    JEV = (
        "https://api.typesafe.ai/v1/systemone",
        Capabilities("typesafe", "jev-1.14.0", 255, True, True, True),
    )
    OPENAI = (
        "https://api.openai.com/v1/decisions",
        Capabilities("openai", "gpt-6-luna", 255, True, True, True),
    )
    GEMINI = (
        "https://generativelanguage.googleapis.com/v1beta/decisions",
        Capabilities("google", "gemini-decision-1", 255, True, True, False),
    )

    @property
    def endpoint(self) -> str:
        url: str = self.value[0]
        return url

    @property
    def capabilities(self) -> Capabilities:
        caps: Capabilities = self.value[1]
        return caps


@dataclass(frozen=True)
class WireRequest:
    api: API
    body: bytes = field(repr=False)


@dataclass(frozen=True)
class WireResponse:
    status: int
    body: bytes = field(repr=False)


class Exchange(Protocol):
    def __call__(self, request: WireRequest, *, timeout: float) -> WireResponse: ...


def _encode(api: API, question: Question) -> WireRequest:
    model = api.capabilities.model
    prompt = {"type": "choice", "instructions": question.instructions}
    body: dict[str, Any]
    if api is API.OPENAI:
        labels = [{"value": c.id, "description": c.description} for c in question.choices]
        body = {
            "model": model,
            "input": question.context,
            "questions": [{**prompt, "name": question.name, "choices": labels}],
        }
    elif api in (API.JEV, API.GEMINI):
        criteria = {c.id: c.description for c in question.choices}
        key = "state" if api is API.JEV else "input"
        body = {
            "model": model,
            key: question.context,
            "questions": {question.name: {**prompt, "criteria": criteria}},
        }
    else:
        raise DecisionError("unsupported_api")
    payload = canonical_json(body).encode("utf-8")
    if len(payload) > 1024 * 1024:
        raise DecisionError("request_too_large")
    return WireRequest(api, payload)


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise DecisionError("duplicate_field")
    return data


def _invalid_number(_: str) -> None:
    raise DecisionError("invalid_number")


def _object(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DecisionError("malformed_response")
    return value


def _decode(api: API, question: Question, response: WireResponse) -> Answer:
    if not isinstance(response, WireResponse) or type(response.status) is not int:
        raise DecisionError("malformed_response")
    if response.status in (408, 504):
        raise TimeoutError("decision_timeout")
    if response.status != 200:
        raise DecisionError("decision_http_error")
    if not isinstance(response.body, bytes) or len(response.body) > MAX_RESPONSE_BYTES:
        raise DecisionError("malformed_response")
    try:
        data = _object(
            json.loads(
                response.body.decode("utf-8"),
                object_pairs_hook=_unique,
                parse_constant=_invalid_number,
            )
        )
    except DecisionError:
        raise
    except (ValueError, RecursionError):
        raise DecisionError("malformed_response") from None

    if data.get("error") is not None:
        raise DecisionError("decision_http_error")
    if api is API.GEMINI and _object(data.get("prompt_feedback", {})).get("block_reason"):
        raise DecisionError("blocked")
    answers = data.get("answers")
    if api is API.OPENAI:
        if not isinstance(answers, list) or len(answers) != 1:
            raise DecisionError("malformed_response")
        item = _object(answers[0])
        if item.get("name") != question.name:
            raise DecisionError("stale_answer")
    else:
        if set(_object(answers)) != {question.name}:
            raise DecisionError("stale_answer")
        item = _object(_object(answers)[question.name])
    if item.get("type") == "refusal":
        raise DecisionError("refused")
    if item.get("type") != "choice" or not isinstance(item.get("choice"), str):
        raise DecisionError("malformed_response")

    distribution = item.get("probabilities")
    probabilities: list[tuple[str, float]] = []
    if api is API.OPENAI:
        if not isinstance(distribution, list):
            raise DecisionError("invalid_distribution")
        for pair in distribution:
            row = _object(pair)
            if not isinstance(row.get("value"), str) or "probability" not in row:
                raise DecisionError("invalid_distribution")
            probabilities.append((row["value"], row["probability"]))
    else:
        probabilities.extend(_object(distribution).items())
    usage = _object(data.get("usage", {}))
    prefix = "total_" if api is API.GEMINI else ""
    answer = Answer(
        question.name,
        item["choice"],
        data.get("model"),
        tuple(probabilities),
        item.get("confidence"),
        Usage(
            usage.get(prefix + "input_tokens"),
            usage.get(prefix + "output_tokens"),
            usage.get("total_tokens"),
        ),
    )
    probability = _result(question, api.capabilities, answer)
    if (
        api is API.GEMINI
        and probability is not None
        and answer.confidence is not None
        and abs(probability - answer.confidence) > 1e-5
    ):
        raise DecisionError("inconsistent_confidence")
    return answer


@dataclass(frozen=True)
class NativeChoices:
    """An explicit exchange is required. The shipped fixture never sends a request."""

    api: API
    exchange: Exchange | None = field(default=None, repr=False)

    @property
    def capabilities(self) -> Capabilities:
        if not isinstance(self.api, API):
            raise DecisionError("unsupported_api")
        return self.api.capabilities

    def ask(self, question: Question, *, timeout: float) -> Answer:
        _validate(question, self.capabilities)
        if self.exchange is None:
            raise DecisionError("transport_not_enabled")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (float, int))
            or not 0 < timeout <= 300
        ):
            raise DecisionError("invalid_timeout")
        wire = _encode(self.api, question)
        remaining = remaining_seconds(current_deadline())
        if remaining is not None:
            timeout = min(remaining, timeout)
        try:
            response = self.exchange(wire, timeout=timeout)
        except ExecutionCancelled:
            raise
        except TimeoutError:
            raise TimeoutError("decision_timeout") from None
        except Exception:
            raise DecisionError("decision_transport") from None
        remaining_seconds(current_deadline())
        return _decode(self.api, question, response)
