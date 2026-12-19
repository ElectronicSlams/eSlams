"""Bound the logical JSON tree of an in-memory Python object."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

MAX_CONTAINERS = 128
MAX_JSON_NODES = 1_000_000
MAX_TEXT_CHARS = 64 * 1024 * 1024


def check_json_tree(value: Any) -> tuple[int, int, int]:
    """Check mapping keys, nesting and expansion before walking shared inputs.

    A repeated container is legal. Charge its logical contents for each use,
    but compute them once. Only a reference to an active ancestor is a cycle.
    """
    if not isinstance(value, (list, tuple, dict)):
        if isinstance(value, str) and len(value) > MAX_TEXT_CHARS:
            raise ValueError("JSON exceeds the expanded text limit")
        return 1, len(value) if isinstance(value, str) else 0, 0
    seen: dict[int, tuple[int, int, int] | None] = {}
    return _measure(value, 0, seen)


def check_record_sequence(records: Iterable[tuple[int, int, int]]) -> None:
    """Apply the same array limits when records were measured individually."""
    nodes, chars = 1, 0
    for count, length, height in records:
        nodes += count
        chars += length
        if height + 1 > MAX_CONTAINERS:
            raise ValueError("JSON exceeds the nesting limit")
        if nodes > MAX_JSON_NODES:
            raise ValueError("JSON exceeds the expanded node limit")
        if chars > MAX_TEXT_CHARS:
            raise ValueError("JSON exceeds the expanded text limit")


def _measure(
    value: Any, depth: int, seen: dict[int, tuple[int, int, int] | None],
) -> tuple[int, int, int]:
    identity = id(value)
    if identity in seen:
        prior = seen[identity]
        if prior is None:
            raise ValueError("JSON cannot contain a circular reference")
        if depth + prior[2] > MAX_CONTAINERS:
            raise ValueError("JSON exceeds the nesting limit")
        return prior
    if depth >= MAX_CONTAINERS:
        raise ValueError("JSON exceeds the nesting limit")
    seen[identity] = None
    nodes, chars, height = 1, 0, 1
    mapping = isinstance(value, dict)
    for entry in value:
        if mapping:
            if not isinstance(entry, str):
                raise ValueError("JSON object keys must be strings")
            chars += len(entry)
            child = value[entry]
        else:
            child = entry
        if isinstance(child, (list, tuple, dict)):
            count, length, levels = _measure(child, depth + 1, seen)
            nodes += count
            chars += length
            height = max(height, levels + 1)
        else:
            nodes += 1
            if isinstance(child, str):
                chars += len(child)
        if nodes > MAX_JSON_NODES:
            raise ValueError("JSON exceeds the expanded node limit")
        if chars > MAX_TEXT_CHARS:
            raise ValueError("JSON exceeds the expanded text limit")
    seen[identity] = (nodes, chars, height)
    return nodes, chars, height
