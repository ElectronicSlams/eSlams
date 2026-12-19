import io
import json

import httpx
import pytest
from test_runner_job_policy_v2 import request

from eslams.agents import HttpAgent
from eslams.artifacts import ArtifactValidator
from eslams.cli import main
from eslams.contracts.runner_job import RunnerJobRequest
from eslams.contracts.safety import scan_public_payload
from eslams.eval_runtime import load_resume_checkpoint
from eslams.model_actions import InvalidModelAction, parse_model_action
from eslams.planning import public_match_plan
from eslams.providers.registry import load_provider_registry_from_paths
from eslams.runner import RunConfig, Runner


@pytest.mark.parametrize("field", ["models", "status", "complete", "arena_id"])
def test_file_decoders_refuse_repeated_fields(tmp_path, capsys, field):
    path = tmp_path / "input.json"
    path.write_text(f'{{"{field}":1,"{field}":2}}')
    for reader in (
        load_provider_registry_from_paths,
        load_resume_checkpoint,
        lambda p: public_match_plan(request_path=p),
    ):
        with pytest.raises(ValueError, match="duplicate JSON key"):
            reader(path)
    assert main(["run", "--arena", "tic-tac-toe", "--rate-card-reference", str(path)]) == 1
    assert "duplicate JSON key" in capsys.readouterr().err
    assert main(["core", "step", "--request", str(path)]) == 1
    assert "duplicate JSON key" in capsys.readouterr().err


def test_json_players_rejects_repeated_seats_before_session_creation(capsys):
    assert (
        main(
            [
                "arena",
                "start",
                "--game",
                "tic-tac-toe",
                "--players-json",
                '{"player_1":{},"player_1":{}}',
            ]
        )
        == 1
    )
    assert "duplicate JSON key" in capsys.readouterr().err


def test_runner_job_accepts_original_json_and_checks_uniqueness():
    payload = request().to_dict()
    raw = json.dumps(payload)
    assert RunnerJobRequest.from_json(raw).to_dict() == payload
    with pytest.raises(ValueError, match="duplicate JSON key"):
        RunnerJobRequest.from_json('{"job_id":"another",' + raw[1:])


def test_step_cli_reads_only_the_limit_and_one_sentinel_byte(tmp_path, capsys, monkeypatch):
    reads = []

    class Input(io.BytesIO):
        def read(self, size=-1):
            reads.append(size)
            return super().read(size)

    monkeypatch.setattr("eslams.core_contract.DEFAULT_PAYLOAD_SIZE_LIMIT_BYTES", 16)
    path = tmp_path / "request.json"
    original = type(path).open

    def open_file(self, *args, **kwargs):
        return Input(b'{"label":"fixture"}') if self == path else original(self, *args, **kwargs)

    monkeypatch.setattr(type(path), "open", open_file)
    assert main(["core", "step", "--request", str(path)]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "payload_too_large"
    assert reads == [17]


def test_depth_policy_precedes_recursive_walkers(monkeypatch, capsys):
    monkeypatch.setattr("eslams.json_input.MAX_JSON_DEPTH", 3)
    value = {"action": 1, "metadata": {"label": [["deep"]]}}
    with pytest.raises(InvalidModelAction, match="invalid_json"):
        parse_model_action(json.dumps(value), [1])
    with pytest.raises(ValueError, match="nesting"):
        scan_public_payload(value)
    assert (
        main(
            [
                "arena",
                "start",
                "--game",
                "tic-tac-toe",
                "--players-json",
                "{}",
                "--options-json",
                json.dumps(value),
            ]
        )
        == 1
    )
    assert "nesting" in capsys.readouterr().err


@pytest.mark.parametrize(
    "raw", [b'{"action":1,"action":2}', b'{"action":1,"metadata":{"label":[[[[[["example"]]]]]]}}']
)
def test_http_agent_invalid_metadata_keeps_diagnostic_run(tmp_path, monkeypatch, raw):
    def post(url, **kwargs):
        return httpx.Response(200, content=raw, request=httpx.Request("POST", url))

    monkeypatch.setattr("eslams.agents.bounded_post", post)
    with monkeypatch.context() as limits:
        limits.setattr("eslams.json_input.MAX_JSON_DEPTH", 7)
        result = Runner().run(
            RunConfig(
                "tic-tac-toe",
                agent_1=HttpAgent("https://agent.invalid/act"),
                output_dir=tmp_path,
                max_turns=1,
            )
        )
    assert "action_response_unparseable" in result.score.invalid_reason_codes
    assert ArtifactValidator().validate(result.artifact_path) == []


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_nonfinite_step_file_reports_structured_validation_error(tmp_path, capsys, token):
    path = tmp_path / "request.json"
    path.write_text('{"action":' + token + "}")
    assert main(["core", "step", "--request", str(path)]) == 1
    response = json.loads(capsys.readouterr().out)
    assert not response["ok"] and response["state"] is None
    assert response["error"]["code"] == "schema_mismatch"
    assert response["error"]["stage"] == "validate_request"
