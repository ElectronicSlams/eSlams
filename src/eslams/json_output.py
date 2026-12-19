"""JSON for human-readable CLI responses and files."""

from __future__ import annotations

import json
from typing import Any


def display_json(value: Any, *, indent: int | None = None, sort_keys: bool = False) -> str:
    """Finish encoding before touching the destination or printing a partial row."""
    return json.dumps(value, allow_nan=False, indent=indent, sort_keys=sort_keys)
