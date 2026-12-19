"""Parse HTTP retry hints without using mail-date timezone or year heuristics."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import httpx

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_SHORT = r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)"
_LONG = r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)"
_TIME = r"(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2}):(?P<second>[0-9]{2})"
_DAY = r"(?P<day>[0-9]{2})"
_MONTH = r"(?P<month>[A-Z][a-z]{2})"
_YEAR = r"(?P<year>[0-9]{4})"
# RFC 9110 section 5.6.7. All three wire formats denote UTC.
_DATES = (
    re.compile(rf"{_SHORT}, {_DAY} {_MONTH} {_YEAR} {_TIME} GMT"),
    re.compile(rf"{_LONG}, {_DAY}-{_MONTH}-(?P<year>[0-9]{{2}}) {_TIME} GMT"),
    re.compile(rf"{_SHORT} {_MONTH} (?P<day>[ 0-9][0-9]) {_TIME} {_YEAR}"),
)


def _date_delay(value: str, now: datetime) -> float | None:
    for pattern in _DATES:
        match = pattern.fullmatch(value)
        if not match:
            continue
        try:
            month = _MONTHS.index(match["month"]) + 1
            day = int(match["day"])
            year = int(match["year"])
            hour, minute, second = (int(match[k]) for k in ("hour", "minute", "second"))
            # A positive leap second at UTC day end has the same POSIX time as
            # the following midnight. This is a syntax check, not a leap table.
            if second > 60 or (second == 60 and (hour, minute) != (23, 59)):
                return None
            if len(match["year"]) == 2:
                year += (now.year + 50) // 100 * 100
                if (year, month, day, hour, minute, second) > (
                    now.year + 50, now.month, now.day, now.hour, now.minute, now.second
                ):
                    year -= 100
            timestamp = datetime(
                year, month, day, hour, minute, min(second, 59), tzinfo=timezone.utc
            )
            if second == 60:
                timestamp += timedelta(seconds=1)
        except (ValueError, OverflowError):
            return None
        return max(0.0, (timestamp - now).total_seconds())
    return None


def _delay(value: str, now: datetime, milliseconds: bool) -> float | None:
    value = value.strip(" \t")
    if re.fullmatch("[0-9]+", value):
        # A finite sentinel beyond the representable wait prevents a numeric
        # overflow from authorizing a fast fallback retry.
        digits = value.lstrip("0")
        count = int(digits or "0") if len(digits) <= 15 else 10**15
        return count / (1000 if milliseconds else 1)
    return None if milliseconds else _date_delay(value, now)


def retry_after_seconds(
    response: httpx.Response, *, milliseconds: bool = False, now: datetime | None = None,
) -> float | None:
    """Use the longest valid field. A date contains its own comma."""
    clock = now if now is not None else datetime.now(timezone.utc)
    name = "retry-after-ms" if milliseconds else "retry-after"
    delays = (_delay(value, clock, milliseconds) for value in response.headers.get_list(name))
    return max((delay for delay in delays if delay is not None), default=None)
