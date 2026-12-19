"""Public descriptor and provider-field decisions on synthetic metadata."""

from __future__ import annotations

import pytest

from eslams.agents import _sanitize_receipt_value
from eslams.contracts.provider import no_secret_examples, provider_receipt_validation_errors
from eslams.contracts.safety import assert_public_payload_safe, scan_public_payload
from eslams.public_replay import export_public_replay, validate_public_replay
from eslams.runner import RunConfig, Runner


@pytest.mark.parametrize("name", [
    "authorization", "password", "cookie", "setCookie", "credential", "accessKey",
    "privateKey", "accessToken", "clientSecret", "authHeader", "refreshToken", "APIKey",
    "api key", "access/key", "auth:header", "[token]", "api\u200b_key", "passw\u043erd",
])
def test_same_field_policy_for_public_rows_and_nested_receipts(name):
    labels = {"region": "north", name: None}
    with pytest.raises(ValueError, match="unsafe public payload key"):
        assert_public_payload_safe(labels)
    data = no_secret_examples()["eslams.provider.receipt.v2"]
    data["endpoint_metadata"] = {"routes": [labels]}
    assert any("sensitive field" in row for row in provider_receipt_validation_errors(data))
    clean = _sanitize_receipt_value(data)
    assert clean["endpoint_metadata"] == {"routes": [{"region": "north"}]}
    assert not provider_receipt_validation_errors(clean)


def test_receipt_url_and_pricing_controls():
    details = {"cost_per_token": 0.01, "region": "test",
               "url": "https://example.invalid/result?mode=short&accessToken=sample"}
    assert _sanitize_receipt_value(details) == {
        **details, "url": "https://example.invalid/result?mode=short&accessToken=[REDACTED]",
    }


def test_descriptors_are_recognized_by_location_and_shape():
    row = {"token": "e4", "label": "Move", "prompt_label": "Move e4", "verb": "move"}
    for key in ("rows", "legal_action_descriptors"):
        assert not scan_public_payload({key: [row]})
        assert scan_public_payload({key: [{"token": "sample"}]})
        assert scan_public_payload({key: [{**row, "info": {"token": "sample"}}]})
    assert not scan_public_payload({"action_descriptor": row})
    assert scan_public_payload({"rows[0]": row})
    assert scan_public_payload(row, root="$.action_descriptor")
    assert not scan_public_payload({"display_cells": [{"key": "score", "value": 1}]})


def test_localized_labels_and_public_replay(tmp_path):
    labels = {"café": "Paris", "得点": 8, "βαθμός": 5, "счёт": 2}
    assert not scan_public_payload(labels)
    assert _sanitize_receipt_value(labels) == labels
    result = Runner().run(RunConfig(arena_id="tic-tac-toe", output_dir=tmp_path))
    exported = export_public_replay(result.artifact_path, tmp_path / "public")
    assert validate_public_replay(exported)["valid"]
