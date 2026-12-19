"""Finite USD arithmetic shared by receipts, scores and publication bundles.

Accumulate the decimal spellings of JSON numbers exactly, rounding once per
reported total to twelve places (nearest, ties to even). Assign residual
picodollars to the largest fractional remainders, then by field name, so a
displayed breakdown adds up to its parent independently of receipt order.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Any

_SCALE = 10**12
_MAX_SAFE_USD = 2**53 - 1


def usd_amount(value: Any) -> Fraction | None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not 0 <= value <= _MAX_SAFE_USD
    ):
        return None
    return Fraction(str(value))


def _wire_amount(units: int) -> float | None:
    if not 0 <= units <= _MAX_SAFE_USD * _SCALE:
        return None
    amount = units / _SCALE
    # A JSON consumer must see the same rounded amount, even for large totals.
    return amount if Fraction(str(amount)) * _SCALE == units else None


def rounded_usd(value: Fraction) -> float | None:
    return _wire_amount(round(value * _SCALE))


def usd_breakdown(amounts: dict[str, Fraction]) -> dict[str, float | None]:
    scaled = {key: value * _SCALE for key, value in amounts.items()}
    floors = {key: int(value) for key, value in scaled.items()}
    extra = round(sum(scaled.values(), Fraction())) - sum(floors.values())
    for key in sorted(scaled, key=lambda k: (floors[k] - scaled[k], k))[:extra]:
        floors[key] += 1
    return {key: _wire_amount(value) for key, value in floors.items()}
