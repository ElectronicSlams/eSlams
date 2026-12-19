"""Small in-memory payloads exercise JSON resource and type boundaries."""

from __future__ import annotations

from dataclasses import replace

import pytest

from eslams import json_tree
from eslams.agents import _sanitize_receipt_value
from eslams.arena import _same_json_action, registry
from eslams.contracts.provider import _public_secret_errors
from eslams.contracts.safety import scan_public_payload
from eslams.hashing import canonical_json
from eslams.model_actions import InvalidModelAction, parse_model_action
from eslams.protocol import ActResponse, ProtocolError, validate_json_payload
from eslams.runner_server import _strip_private_state, _strip_private_value

READERS = (
    canonical_json, scan_public_payload, _public_secret_errors, _sanitize_receipt_value,
    _strip_private_value, _strip_private_state, validate_json_payload,
    lambda value: _same_json_action(value, value),
)


@pytest.mark.parametrize("reader", READERS)
def test_recursive_values_are_rejected_before_projection(reader):
    row = {}
    row["item"] = row
    with pytest.raises(ValueError) as raised:
        reader(row)
    assert not isinstance(raised.value, RecursionError)


@pytest.mark.parametrize("reader", READERS)
def test_logical_counts_include_each_use_of_a_shared_value(reader, monkeypatch):
    shared = {"label": "abc"}
    payload = {"rows": [shared, shared]}
    monkeypatch.setattr(json_tree, "MAX_JSON_NODES", 6)
    reader(payload)
    monkeypatch.setattr(json_tree, "MAX_JSON_NODES", 5)
    with pytest.raises(ValueError):
        reader(payload)


def test_shared_text_and_deeper_reuse_have_independent_limits(monkeypatch):
    shared = ["abc"]
    monkeypatch.setattr(json_tree, "MAX_TEXT_CHARS", 6)
    assert canonical_json([shared, shared]) == '[["abc"],["abc"]]'
    with pytest.raises(ValueError, match="text"):
        canonical_json([shared, shared, shared])
    monkeypatch.setattr(json_tree, "MAX_CONTAINERS", 2)
    with pytest.raises(ValueError, match="nesting"):
        canonical_json([shared, [shared]])


@pytest.mark.parametrize("name", [None, True, 1, 0.5])
def test_object_keys_must_be_text_at_each_python_boundary(name):
    metadata = {"extra": [{name: "sample"}]}
    with pytest.raises(ValueError, match="keys must be strings"):
        canonical_json(metadata)
    with pytest.raises(ProtocolError):
        ActResponse.from_mapping({"action": 1, "metadata": metadata})
    with pytest.raises(ValueError, match="keys must be strings"):
        _sanitize_receipt_value(metadata)
    state = registry.create("tic-tac-toe").initial_state(1)
    with pytest.raises(ValueError, match="keys must be strings"):
        replace(state, metadata=metadata, state_hash=None)
    assert ActResponse.from_mapping({"action": 1, "metadata": {"1": "sample"}}).action == 1


def test_action_json_limit_uses_the_normal_provider_parse_error(monkeypatch):
    monkeypatch.setattr(json_tree, "MAX_CONTAINERS", 2)
    assert parse_model_action('{"action":[0]}', [[0]]).action == [0]
    with pytest.raises(InvalidModelAction, match="invalid_json"):
        parse_model_action('{"action":[[0]]}', [[0]])


def test_native_journal_preserves_canonical_array_and_counts_each_record(monkeypatch):
    from eslams.hashing import sha256_json
    from eslams.native_rounds_demo import NativeProfile, NativeRoundArena

    arena = NativeRoundArena(NativeProfile("rock-paper-scissors"), "native-records")
    state = arena.start()
    for _turn in range(4):
        seat = arena.active_seat(state)
        view = arena.observe(state, seat, history=True)
        documents = [event.public_document() for event in view.journal]
        assert view.public_digest == sha256_json(documents)
        documents[0].clear()
        assert arena.observe(state, seat, history=True).public_digest == view.public_digest
        state = arena.transition(state, seat, "rock")

    seat = arena.active_seat(state)
    documents = [event.public_document() for event in state.events]
    nodes, chars, height = json_tree.check_json_tree(documents)
    for name, value in [
        ("MAX_JSON_NODES", nodes), ("MAX_TEXT_CHARS", chars), ("MAX_CONTAINERS", height),
    ]:
        with monkeypatch.context() as context:
            context.setattr(json_tree, name, value)
            arena.observe(state, seat, history=True)
            context.setattr(json_tree, name, value - 1)
            with pytest.raises(ValueError):
                arena.observe(state, seat, history=True)
