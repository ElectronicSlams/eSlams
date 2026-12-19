"""The user interface and final parser must describe the same legal move."""

import json

import pytest

from eslams.model_actions import (
    InvalidModelAction,
    extract_json,
    parse_model_action,
    streaming_action_status,
    strip_json_fence,
)
from eslams.providers.krutrim import _decode_action_json

CHOICES = [1, 2]
FENCE = chr(96) * 3


@pytest.mark.parametrize("identifier", ["action_id", "actionId"])
@pytest.mark.parametrize("nested", [True, False])
def test_preview_agrees_with_the_completed_move(identifier, nested):
    move = {identifier: "2"}
    completed = json.dumps({"action": move} if nested else move)
    prefix = completed.rstrip("}")
    assert streaming_action_status(prefix, CHOICES) == {
        "status": "action_ready", "action": {"action_id": "2"},
    }
    final = parse_model_action(completed, CHOICES)
    result = streaming_action_status(completed, CHOICES)
    assert result["status"] == "complete"
    assert result["action"] == {"action_id": final.action_id, "payload": final.action}


@pytest.mark.parametrize("key", ["action_id", r"action\u005fid"])
@pytest.mark.parametrize("second", ["2", "9"])
def test_repeated_move_fields_are_never_ready(key, second):
    text = '{"action_id":"1","' + key + '":"' + second + '"}'
    assert streaming_action_status(text[:-1], CHOICES)["status"] != "action_ready"
    status = streaming_action_status(text, CHOICES)
    assert status["status"] == "invalid" and status["code"] == "invalid_json"
    with pytest.raises(InvalidModelAction, match="invalid_json"):
        parse_model_action(text, CHOICES)


def test_incomplete_auxiliary_fields_are_not_moves():
    row = json.dumps({"metadata": {"action_id": "1"}})
    assert streaming_action_status(row[:-1], CHOICES)["status"] == "incomplete"
    assert streaming_action_status(row, CHOICES)["status"] == "invalid"
    assert streaming_action_status('{"action": ', CHOICES)["status"] == "incomplete"


@pytest.mark.parametrize("tag", ["json", ""])
def test_fence_boundaries_do_not_change_the_answer(tag):
    answer = {"action": 2, "public_explanation": "Look at the opening."}
    text = json.dumps(answer)
    prefix = FENCE + tag + "\n" + text
    assert strip_json_fence(prefix) == ""
    assert extract_json(prefix) is None and _decode_action_json(prefix) is None
    closed = prefix + "\n" + FENCE
    assert strip_json_fence(closed) == text
    assert extract_json(closed) == answer == _decode_action_json(closed)
    assert parse_model_action(closed, CHOICES).action == 2
