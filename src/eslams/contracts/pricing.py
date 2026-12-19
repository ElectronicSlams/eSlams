"""Immutable references to reviewed pricing or provider-native cost contracts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from eslams.contracts.versions import PRICE_CARD_REFERENCE_SCHEMA_VERSION

_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


@dataclass(frozen=True)
class PriceCardReference:
    rate_card_id: str
    rate_card_hash: str
    provider: str
    model: str
    currency: str
    source_uri: str
    complete: bool
    effective_at: str | None = None
    retrieved_at: str | None = None
    schema_version: str = PRICE_CARD_REFERENCE_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.schema_version != PRICE_CARD_REFERENCE_SCHEMA_VERSION:
            raise ValueError(f"schemaVersion must be {PRICE_CARD_REFERENCE_SCHEMA_VERSION}")
        for field, value in (
            ("rateCardId", self.rate_card_id),
            ("provider", self.provider),
            ("model", self.model),
            ("sourceUri", self.source_uri),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field} must be a nonempty string")
        if not isinstance(self.rate_card_hash, str) or not _SHA256_PATTERN.fullmatch(
            self.rate_card_hash
        ):
            raise ValueError("rateCardHash must be sha256:<64 lowercase hex characters>")
        if self.currency != "USD":
            raise ValueError("currency must be USD")
        for name, date in (("effectiveAt", self.effective_at), ("retrievedAt", self.retrieved_at)):
            if date is not None and not isinstance(date, str):
                raise ValueError(f"{name} must be a string or null")
        if self.complete is not True:
            raise ValueError("price-card reference complete must be true")

    @classmethod
    def from_mapping(cls, value: dict[str, Any]) -> PriceCardReference:
        """Read the closed wire schema without converting JSON values to strings."""
        fields = {
            "schemaVersion",
            "rateCardId",
            "rateCardHash",
            "provider",
            "model",
            "currency",
            "sourceUri",
            "effectiveAt",
            "retrievedAt",
            "complete",
        }
        missing = fields - value.keys()
        if missing:
            raise ValueError(f"missing price-card field: {min(missing)}")
        for key in value:
            if key not in fields:
                raise ValueError(f"unknown price-card field: {key!r}")
        return cls(
            schema_version=value["schemaVersion"],
            rate_card_id=value["rateCardId"],
            rate_card_hash=value["rateCardHash"],
            provider=value["provider"],
            model=value["model"],
            currency=value["currency"],
            source_uri=value["sourceUri"],
            effective_at=value["effectiveAt"],
            retrieved_at=value["retrievedAt"],
            complete=value["complete"],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": self.schema_version,
            "rateCardId": self.rate_card_id,
            "rateCardHash": self.rate_card_hash,
            "provider": self.provider,
            "model": self.model,
            "currency": self.currency,
            "sourceUri": self.source_uri,
            "effectiveAt": self.effective_at,
            "retrievedAt": self.retrieved_at,
            "complete": self.complete,
        }


def validate_price_card_reference(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    try:
        PriceCardReference.from_mapping(value)
    except (TypeError, ValueError):
        return False
    return True


def no_secret_example() -> dict[str, Any]:
    return PriceCardReference(
        rate_card_id="example-provider-cost-contract:v1",
        rate_card_hash="sha256:" + "0" * 64,
        provider="mock",
        model="mock-legal-action",
        currency="USD",
        source_uri="https://example.invalid/pricing",
        effective_at=None,
        retrieved_at=None,
        complete=True,
    ).to_dict()
