"""Opt-in text projection at the boundary to tabular spreadsheet formats."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from eslams.hashing import canonical_json


def _cell_text(value: str) -> str:
    # Leading whitespace or a byte-order mark can disappear during import.
    offset = 0
    while offset < len(value) and (value[offset].isspace() or value[offset] == "\ufeff"):
        offset += 1
    if value.startswith(("\t", "\r", "\n")) or value.startswith(("=", "+", "-", "@"), offset):
        return "'" + value
    return value


def spreadsheet_cell(value: Any) -> Any:
    """Mark formula-like text for import and serialize nested JSON as one cell."""
    if isinstance(value, str):
        return _cell_text(value)
    if isinstance(value, (dict, list)):
        return canonical_json(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    raise TypeError("spreadsheet cells must contain JSON values")


def spreadsheet_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Return new spreadsheet headers and cells, leaving the source row intact."""
    result: dict[str, Any] = {}
    for key, value in row.items():
        if not isinstance(key, str):
            raise TypeError("spreadsheet column names must be strings")
        header = _cell_text(key)
        if header in result:
            raise ValueError("spreadsheet column names collide after text projection")
        result[header] = spreadsheet_cell(value)
    return result
