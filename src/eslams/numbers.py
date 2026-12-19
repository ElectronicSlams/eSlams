"""Numeric boundaries shared by CLI, environment settings and runner inputs."""

from __future__ import annotations

import math
import re

# Runtime configuration ultimately reaches native timers, OS calls and queues.
MAX_RUNTIME_INTEGER = 2**31 - 1
MAX_TURN = 2**64 - 1
MAX_SAFE_INTEGER = 2**53 - 1


def decimal_integer(text: str) -> int:
    """Accept signed, ungrouped decimal input with the JSON integer spelling."""
    if not re.fullmatch(r"-?(?:0|[1-9][0-9]*)", text):
        raise ValueError("expected an ungrouped decimal integer")
    return int(text)


def decimal_seconds(text: str) -> float:
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", text):
        raise ValueError("expected non-negative decimal seconds")
    result = float(text)
    if not math.isfinite(result):
        raise ValueError("expected finite seconds")
    return result


def finite_number(value: object) -> bool:
    if not isinstance(value, (float, int)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False
