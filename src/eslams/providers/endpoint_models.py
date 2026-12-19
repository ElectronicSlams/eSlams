"""Model identifiers that become one HTTP route component."""

from __future__ import annotations

import re
from urllib.parse import quote


def model_segment(model: str, *, bedrock: bool = False) -> str:
    """Quote catalogue namespaces without changing Bedrock's version separator."""
    syntax = r"[A-Za-z0-9._*/:-]+" if bedrock else r"[A-Za-z0-9._/-]+"
    if (
        not isinstance(model, str) or not re.fullmatch(syntax, model)
        or any(part in {"", ".", ".."} for part in model.split("/"))
    ):
        raise ValueError("invalid model name for provider endpoint")
    return quote(model, safe=":" if bedrock else "")


def check_path_model(provider: str, model: str) -> None:
    if provider in {"google", "gemini", "bedrock"}:
        model_segment(model, bedrock=provider == "bedrock")
