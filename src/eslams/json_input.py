"""Strict UTF-8 JSON and physical-line JSONL readers for Core inputs."""

from __future__ import annotations

import io
import json
import math
from collections.abc import Iterator
from pathlib import Path
from typing import Any

MAX_JSON_DEPTH = 128
MAX_JSONL_RECORD_BYTES = 8 * 1024 * 1024
MAX_JSONL_ROWS = 100_000


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


class NonFiniteNumber(ValueError):
    """The value cannot be represented by a finite JSON number."""


def _finite(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise NonFiniteNumber("non-finite JSON number")
    return number


def check_json_shape(value: Any, depth: int = 0) -> None:
    """Enforce a portable depth and Unicode boundary before recursive consumers."""
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, (list, dict)):
        if depth >= MAX_JSON_DEPTH:
            raise ValueError(f"JSON nesting exceeds {MAX_JSON_DEPTH} levels")
        if isinstance(value, dict):
            for key, item in value.items():
                if isinstance(key, str):
                    key.encode("utf-8")
                check_json_shape(item, depth + 1)
        else:
            for item in value:
                check_json_shape(item, depth + 1)


def strict_json(raw: bytes | str) -> Any:
    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        value = json.loads(
            text,
            object_pairs_hook=_unique_fields,
            parse_constant=_finite,
            parse_float=_finite,
        )
        check_json_shape(value)
        return value
    except RecursionError as exc:
        raise ValueError(f"JSON nesting exceeds {MAX_JSON_DEPTH} levels") from exc
    except UnicodeError as exc:
        raise ValueError("JSON must be valid UTF-8") from exc


class InputTooLarge(ValueError):
    """Raised before decoding when a file crosses its raw byte allowance."""


def read_json(path: Path, *, max_bytes: int = 64 * 1024 * 1024) -> Any:
    if max_bytes < 0:
        raise ValueError("max_bytes must be nonnegative")
    # BufferedReader.read(limit) can allocate the full allowance even for a
    # tiny sidecar. Request only one chunk at a time and count bytes read.
    buffer = io.BytesIO()
    with path.open("rb") as stream:
        while chunk := stream.read(min(64 * 1024, max_bytes + 1 - buffer.tell())):
            if buffer.tell() + len(chunk) > max_bytes:
                raise InputTooLarge(f"{path.name} exceeds the {max_bytes}-byte limit")
            buffer.write(chunk)
    try:
        return strict_json(buffer.getvalue())
    except NonFiniteNumber as exc:
        raise NonFiniteNumber(f"{path.name} is invalid JSON: {exc}") from exc
    except ValueError as exc:
        raise ValueError(f"{path.name} is invalid JSON: {exc}") from exc


def iter_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    """Only LF terminates a record. Unicode separators inside strings are data."""
    with path.open("rb") as stream:
        number = 0
        while line := stream.readline(MAX_JSONL_RECORD_BYTES + 1):
            number += 1
            if number > MAX_JSONL_ROWS:
                raise InputTooLarge(f"{path.name} exceeds the {MAX_JSONL_ROWS}-line limit")
            if len(line) > MAX_JSONL_RECORD_BYTES:
                raise InputTooLarge(f"{path.name} line {number} exceeds the record byte limit")
            if not line.strip(b" \t\r\n"):
                continue
            try:
                row = strict_json(line)
            except ValueError as exc:
                raise ValueError(f"{path.name} line {number} is invalid JSON: {exc}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"{path.name} line {number} must be a JSON object")
            yield row
