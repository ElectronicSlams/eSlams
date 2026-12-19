"""Deterministic masking for exact credential matches in diagnostic text."""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from heapq import merge


def marker_order(value: str) -> tuple[int, str]:
    """Prefer longer strings with a stable tie-break for equal lengths."""
    return -len(value), value


def _spans(text: str, value: str) -> Iterator[tuple[int, int]]:
    position = text.find(value)
    while position != -1:
        yield position, position + len(value)
        position = text.find(value, position + 1)


def mask_values(text: str, values: Iterable[str], replacement: str = "[REDACTED]") -> str:
    """Replace the union of matching ranges in the original text.

    Searching the original text preserves overlapping matches and avoids
    reinterpreting replacement text as input. Only one range per marker is
    buffered while scanning.
    """
    matches = merge(*(_spans(text, value) for value in set(values) if value))
    parts: list[str] = []
    end = 0
    for start, stop in matches:
        if start >= end:
            parts.extend((text[end:start], replacement))
        end = max(end, stop)
    if not parts:
        return text
    parts.append(text[end:])
    return "".join(parts)
