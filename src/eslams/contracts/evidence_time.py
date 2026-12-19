"""Representable, offset-aware timestamps for recorded artifact evidence."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from eslams.contracts.security import parse_utc_timestamp

_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-5][0-9])"
)


def evidence_time(value: object, field: str) -> datetime:
    if isinstance(value, str) and _TIMESTAMP.fullmatch(value) and not value.endswith("-00:00"):
        try:
            return parse_utc_timestamp(value)
        except (ValueError, OverflowError):
            pass
    raise ValueError(f"{field} must be an RFC 3339 timestamp with a known UTC offset")


def signature_time_errors(created_at: object, signed_at: object) -> list[str]:
    """Require a possible event order before considering trust or key configuration."""
    try:
        created = evidence_time(created_at, "manifest.created_at")
        signed = evidence_time(signed_at, "runner signature signed_at")
    except ValueError as exc:
        return [str(exc)]
    if signed < created:
        return ["runner signature signed_at precedes manifest.created_at"]
    if signed > datetime.now(timezone.utc) + timedelta(seconds=60):
        return ["runner signature signed_at is in the future"]
    return []
