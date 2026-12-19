"""Normalize environment credentials without revealing their contents."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from eslams._redaction import marker_order, mask_values

_ACTIVE_CREDENTIALS: ContextVar[tuple[str, ...]] = ContextVar("provider_credentials", default=())


def credential_setting(name: str) -> bool:
    normalized = name.upper()
    if normalized in {"AWS_ACCESS_KEY_ID", "AWS_BEARER_TOKEN_BEDROCK"}:
        return True
    # Feature flags and token limits are not secrets. Treating values such as
    # '1'/'false' as credentials would corrupt legitimate action JSON.
    parts = set(normalized.split("_"))
    if parts & {"ALLOW", "DISABLE", "ENABLE", "REQUIRE", "MODE", "PATH", "FILE",
                "ENV", "NAME", "ID"}:
        return False
    if re.search(
        r"(?:^|_)(?:API_?KEY|PASSWORD|CREDENTIALS?|PRIVATE_KEY|SIGNING_KEY|SECRET_ACCESS_KEY)"
        r"(?:_(?:PRIMARY|SECONDARY|BACKUP))?$", normalized,
    ):
        return True
    if parts & {"LIMIT", "BUDGET", "COUNT", "MAX", "MIN"}:
        return False
    return re.search(
        r"(?:^|_)(?:API_?KEY|TOKEN|SECRET|PASSWORD|CREDENTIALS?|KEY)$", normalized,
    ) is not None


@contextmanager
def credential_redaction(*values: str) -> Iterator[None]:
    """Keep exact credential values local to one provider invocation."""
    credentials = tuple(sorted({*_ACTIVE_CREDENTIALS.get(), *filter(None, values)},
                               key=marker_order))
    token = _ACTIVE_CREDENTIALS.set(credentials)
    try:
        yield
    finally:
        _ACTIVE_CREDENTIALS.reset(token)


def contains_credentials(value: str) -> bool:
    return any(credential in value for credential in _ACTIVE_CREDENTIALS.get())


def redact_credentials(value: str) -> str:
    return mask_values(value, _ACTIVE_CREDENTIALS.get())


def provider_key(environment_name: str) -> str | None:
    value = os.getenv(environment_name, "").strip()
    if not value:
        return None
    if any(not 33 <= ord(character) <= 126 for character in value):
        raise ValueError(
            f"API key environment variable {environment_name} must contain printable ASCII "
            "without internal whitespace"
        )
    return value
