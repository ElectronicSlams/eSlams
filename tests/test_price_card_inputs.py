import json
from dataclasses import replace

import pytest

from eslams.cli import main
from eslams.contracts.pricing import (
    PriceCardReference,
    no_secret_example,
    validate_price_card_reference,
)
from eslams.providers.registry import load_provider_registry_from_paths


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schemaVersion", "unsupported"),
        ("unexpected", "extra"),
        ("rateCardId", 123),
        ("provider", True),
        ("model", 456),
        ("sourceUri", 789),
        ("rateCardHash", []),
        ("effectiveAt", 20260101),
        ("retrievedAt", False),
        ("complete", 1),
        ("rateCardId", float("nan")),
        ("provider", float("inf")),
        ("model", "   "),
        ("currency", "EUR"),
    ],
)
def test_run_rejects_invalid_price_cards_before_writing(tmp_path, capsys, field, value):
    raw = {**no_secret_example(), field: value}
    assert not validate_price_card_reference(raw)
    path = tmp_path / "card.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    output = tmp_path / "out"
    assert (
        main(
            [
                "run",
                "--arena",
                "tic-tac-toe",
                "--rate-card-reference",
                str(path),
                "--output-dir",
                str(output),
            ]
        )
        == 1
    )
    assert field in capsys.readouterr().err
    assert not output.exists()


def test_reference_requires_nullable_fields_and_checks_direct_construction(tmp_path, capsys):
    raw = no_secret_example()
    card = PriceCardReference.from_mapping(raw)
    assert card.to_dict() == raw
    assert validate_price_card_reference(raw)
    with pytest.raises(ValueError, match="schemaVersion"):
        replace(card, schema_version="wrong")
    path = tmp_path / "card.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    assert (
        main(
            [
                "run",
                "--arena",
                "tic-tac-toe",
                "--rate-card-reference",
                str(path),
                "--output-dir",
                str(tmp_path),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["artifact"]
    del raw["effectiveAt"]
    assert not validate_price_card_reference(raw)
    with pytest.raises(ValueError, match="effectiveAt"):
        PriceCardReference.from_mapping(raw)


@pytest.mark.parametrize("field", ["pricing", "http_agent_payload_guidance"])
@pytest.mark.parametrize("bad", ["1e999", "NaN", "-Infinity"])
def test_loader_rejects_nonfinite_registry_metadata(tmp_path, field, bad):
    generated = tmp_path / "generated.json"
    record = {"provider": "mock", "model": "fixture", field: {"amount": "large"}}
    generated.write_text(json.dumps({"models": [record]}).replace('"large"', bad), encoding="utf-8")
    with pytest.raises(ValueError, match=field):
        load_provider_registry_from_paths(generated)
