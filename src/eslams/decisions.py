"""One closed-set question, independent of any provider or game."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Protocol

from eslams.deadlines import (
    ExecutionCancelled,
    action_deadline,
    current_deadline,
    remaining_seconds,
)
from eslams.hashing import sha256_json
from eslams.protocol import ProtocolError


class DecisionError(ProtocolError):
    """Stable, payload-free error for local callers."""


@dataclass(frozen=True)
class Choice:
    id: str
    description: str


@dataclass(frozen=True)
class Question:
    context: str = field(repr=False)
    instructions: str = field(repr=False)
    choices: tuple[Choice, ...] = field(repr=False)
    # Local correlation only. Never send the run, episode or seat identifiers.
    scope: str = field(repr=False)

    @property
    def name(self) -> str:
        binding = [
            self.scope,
            self.context,
            self.instructions,
            [(c.id, c.description) for c in self.choices],
        ]
        return "q1_" + sha256_json(binding).split(":")[1][:32]


@dataclass(frozen=True)
class Capabilities:
    provider: str
    model: str
    max_choices: int
    probabilities: bool
    confidence: bool
    echoes_model: bool


@dataclass(frozen=True)
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


@dataclass(frozen=True)
class Answer:
    name: str
    choice: str
    observed_model: str | None = None
    probabilities: tuple[tuple[str, float], ...] | None = None
    confidence: float | None = None
    usage: Usage = Usage()


class ChoiceAdapter(Protocol):
    @property
    def capabilities(self) -> Capabilities: ...

    def ask(self, question: Question, *, timeout: float) -> Answer: ...


@dataclass(frozen=True)
class Selection:
    answer: Answer
    probability: float | None
    abstained: bool

    @property
    def selected(self) -> str | None:
        return None if self.abstained else self.answer.choice


def _unit(value: object) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 <= value <= 1:
        raise DecisionError("invalid_probability")
    return float(value)


def _text(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
        and len(value) <= 65536
        and not re.search(r"[\ud800-\udfff]", value)
    )


def _validate(question: Question, caps: Capabilities) -> None:
    if (
        not isinstance(caps, Capabilities)
        or not _text(caps.provider)
        or not _text(caps.model)
        or type(caps.max_choices) is not int
        or caps.max_choices < 2
        or any(
            type(x) is not bool for x in (caps.probabilities, caps.confidence, caps.echoes_model)
        )
    ):
        raise DecisionError("invalid_capabilities")
    if (
        not isinstance(question, Question)
        or not isinstance(question.choices, tuple)
        or not all(_text(x) for x in (question.context, question.instructions, question.scope))
    ):
        raise DecisionError("invalid_question")
    if len(question.choices) < 2:
        raise DecisionError("insufficient_choices")
    if len(question.choices) > caps.max_choices:
        raise DecisionError("choice_limit")
    seen: set[str] = set()
    for option in question.choices:
        if (
            not isinstance(option, Choice)
            or not isinstance(option.id, str)
            or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}", option.id)
            or option.id in seen
            or not _text(option.description)
        ):
            raise DecisionError("invalid_choice")
        seen.add(option.id)


def _result(question: Question, caps: Capabilities, answer: Answer) -> float | None:
    if not isinstance(answer, Answer) or answer.name != question.name:
        raise DecisionError("stale_answer")
    ids = {c.id for c in question.choices}
    if not isinstance(answer.choice, str) or answer.choice not in ids:
        raise DecisionError("unknown_choice")
    if (caps.echoes_model or answer.observed_model is not None) and (
        answer.observed_model != caps.model
    ):
        raise DecisionError("model_mismatch")
    usage = answer.usage
    if not isinstance(usage, Usage):
        raise DecisionError("invalid_usage")
    for count in (usage.input_tokens, usage.output_tokens, usage.total_tokens):
        if count is not None and (type(count) is not int or not 0 <= count < 2**63):
            raise DecisionError("invalid_usage")
    if usage.total_tokens is not None and usage.total_tokens < (usage.input_tokens or 0) + (
        usage.output_tokens or 0
    ):
        raise DecisionError("invalid_usage")
    if answer.confidence is not None:
        _unit(answer.confidence)
    elif caps.confidence:
        raise DecisionError("missing_confidence")
    if answer.probabilities is None:
        if caps.probabilities:
            raise DecisionError("missing_probabilities")
        return None
    if not isinstance(answer.probabilities, tuple) or len(answer.probabilities) != len(ids):
        raise DecisionError("invalid_distribution")
    values: dict[str, float] = {}
    for item in answer.probabilities:
        if (
            not isinstance(item, tuple)
            or len(item) != 2
            or not isinstance(item[0], str)
            or item[0] not in ids
            or item[0] in values
        ):
            raise DecisionError("invalid_distribution")
        values[item[0]] = _unit(item[1])
    if abs(math.fsum(values.values()) - 1) > 1e-5 or values[answer.choice] < max(values.values()):
        raise DecisionError("invalid_distribution")
    return values[answer.choice]


def select(
    adapter: ChoiceAdapter,
    question: Question,
    *,
    timeout_ms: int,
    min_probability: float | None = None,
) -> Selection:
    """Validate before dispatch and after the one attempt. Never infer confidence."""
    caps = adapter.capabilities
    _validate(question, caps)
    if type(timeout_ms) is not int or not 0 < timeout_ms <= 300_000:
        raise DecisionError("invalid_timeout")
    if min_probability is not None:
        _unit(min_probability)
        if not caps.probabilities:
            raise DecisionError("probability_unsupported")
    with action_deadline(timeout_ms):
        deadline = current_deadline()
        assert deadline is not None
        try:
            answer = adapter.ask(question, timeout=remaining_seconds(deadline))
        except ExecutionCancelled:
            raise
        except TimeoutError:
            raise TimeoutError("decision_timeout") from None
        except DecisionError:
            raise
        except Exception:
            raise DecisionError("decision_transport") from None
        remaining_seconds(deadline)
        if adapter.capabilities != caps:
            raise DecisionError("adapter_changed")
        probability = _result(question, caps, answer)
        remaining_seconds(deadline)
        abstain = min_probability is not None and (
            probability is None or probability < min_probability
        )
        return Selection(answer, probability, abstain)
