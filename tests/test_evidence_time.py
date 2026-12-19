import json
from pathlib import Path

import pytest

from eslams.cli import main
from eslams.contracts.evidence_time import signature_time_errors
from eslams.contracts.pricing import no_secret_example, validate_price_card_reference
from eslams.zip_extract import extract_archive


def test_timestamp_offsets_are_normalized():
    assert signature_time_errors("2026-01-01T08:00:00+08:00", "2026-01-01T00:00:00Z") == []


@pytest.mark.parametrize(
    "timestamp", ["2001-01-01T00:00:00Z", "9999-12-31T23:59:59Z", "2026-01-01T15:00:00", "invalid"]
)
def test_validate_reports_timestamp_problems_before_key_lookup(tmp_path, capsys, timestamp):
    fixture = Path(__file__).resolve().parents[1] / "fixtures/artifacts/official_signed.eslams"
    extract_archive(fixture, tmp_path)
    record = tmp_path / "signatures/runner_signature.json"
    data = json.loads(record.read_text(encoding="utf-8"))
    data["signed_at"] = timestamp
    record.write_text(json.dumps(data), encoding="utf-8")
    assert main(["validate", str(tmp_path), "--summary-json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["signature"]["verified"] is False
    assert any("signed_at" in message for message in report["errors"])


@pytest.mark.parametrize("field", ["effectiveAt", "retrievedAt"])
def test_optional_price_card_timestamps_must_identify_an_instant(field):
    card = no_secret_example()
    assert validate_price_card_reference(card)
    assert validate_price_card_reference({**card, field: "2026-09-30T09:30:50+01:00"})
    for stamp in ("", "2026-03-08T02:05:00", "2026-09-30T23:59:60Z", "2026-09-30T59:59:57Z"):
        assert not validate_price_card_reference({**card, field: stamp})
