"""Offline contract checks for readable identities in plans and public evidence."""

import json
from dataclasses import replace

import httpx
import pytest
from test_model_agents import _request
from test_provider_attempt_contract_v06 import _event

from eslams.agents import FirstLegalAgent, HttpAgent, ModelProviderAgent
from eslams.artifacts import ArtifactValidator
from eslams.cli import main
from eslams.contracts.provider import no_secret_examples, provider_receipt_validation_errors
from eslams.identity_fields import valid_identity
from eslams.planning import battlefield_plan
from eslams.protocol import ActResponse, AgentIdentity, ProtocolError
from eslams.publication_export import _provider_model_rows
from eslams.runner import RunConfig, Runner


@pytest.mark.parametrize("name", ["Игра", "שחמט", "café", "Jeu Москва", "ai21.jamba-v1:0"])
def test_localized_display_names_and_real_model_syntax_work(name, capsys):
    assert valid_identity(name)
    assert main(["agent", "publish", "--name", name, "--url", "https://agent.example/act"]) == 0
    assert json.loads(capsys.readouterr().out)["name"] == name


@pytest.mark.parametrize("character", ["\x1b", "\u200b", "\ufeff", "\u202e", "\u2068", "\x7f"])
def test_hidden_controls_are_disallowed_at_public_boundaries(character, capsys):
    label = "example" + character
    assert main(["agent", "publish", "--name", label, "--url", "https://agent.example/act"]) == 1
    assert not capsys.readouterr().out
    with pytest.raises(ValueError):
        ModelProviderAgent("openai", label, "FIXTURE")
    with pytest.raises(ValueError):
        RunConfig("tic-tac-toe", suite_id=label)
    with pytest.raises(ValueError):
        battlefield_plan(pairs=[f"mock:{label}"], arenas=["tic-tac-toe"])
    receipt = dict(no_secret_examples()["eslams.provider.receipt.v2"], locked_model_id=label)
    assert any("locked_model_id" in error for error in provider_receipt_validation_errors(receipt))
    with pytest.raises(ValueError, match="identity"):
        _provider_model_rows([receipt])


@pytest.mark.parametrize("value", ["aЖ", "βb", "a" * 1025])
def test_mixed_script_words_and_unbounded_model_fields_are_rejected(value):
    with pytest.raises(ValueError):
        battlefield_plan(pairs=[f"{value}:sample"], arenas=["tic-tac-toe"])
    with pytest.raises(ValueError):
        _provider_model_rows([{"provider": "mock", "model": value}])


def test_http_bridge_does_not_accept_an_unreadable_model_identity(monkeypatch):
    def reply(url, **kwargs):
        payload = {
            "schema_version": "eslams.provider.receipt.v2",
            "provider": "mock", "model": "sample", "locked_model_id": "sample\t",
            "usage": {"input_tokens": 3, "output_tokens": 1, "total_tokens": 4},
        }
        return httpx.Response(
            200, json={"action": 0, "metadata": {"provider_receipt": payload}},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr("eslams.agents.bounded_post", reply)
    agent = HttpAgent("https://agent.example/act")
    with pytest.raises(ProtocolError, match="identity"):
        agent.act(_request())
    assert agent.last_receipt["outcome"] == "provider_response_schema_mismatch"
    assert agent.last_receipt["usage"]["total_tokens"] == 4
    assert agent.last_receipt["locked_model_id"] is None


def test_valid_run_and_manifest_identity_checks(tmp_path):
    result = Runner().run(RunConfig(
        "tic-tac-toe", agent_1=FirstLegalAgent(id="Игра"), suite_id="café", case_id="שחמט",
        output_dir=tmp_path,
    ))
    path = result.artifact_path / "manifest.json"
    assert not ArtifactValidator().validate(result.artifact_path)
    original = path.read_text("utf-8")
    for keys in [
        ["agent_version"], ["verification_level"], ["run_metadata", "suite_id"],
        ["run_metadata", "case_id"], ["model_identity_by_player", "player_1", "agent_id"],
    ]:
        row = manifest = json.loads(original)
        for key in keys[:-1]:
            row = row[key]
        row[keys[-1]] += "\n"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        errors = ArtifactValidator().validate(result.artifact_path)
        assert any("identity" in error for error in errors)


def test_public_rows_and_default_agent_ids_share_one_canonical_model():
    receipts = [
        {"provider": "google", "model": "café", "locked_model_id": "café"},
        {"provider": "Gemini", "model": "cafe\u0301", "locked_model_id": "cafe\u0301"},
    ]
    rows = _provider_model_rows(receipts)
    assert len(rows) == 1
    assert rows[0]["receipt_count"] == 2
    assert rows[0]["model"] == rows[0]["resolved_model"] == "café"
    assert rows[0]["provider"] == "google"
    # Test the native alias on a path-safe ID. For Unicode spelling, use a
    # model sent in the request body instead of in a provider URL.
    assert ModelProviderAgent("Gemini", "sample", "FIXTURE").id == (
        ModelProviderAgent("google", "sample", "FIXTURE").id
    )
    first = ModelProviderAgent("openai", receipts[0]["model"], "FIXTURE")
    second = ModelProviderAgent("OpenAI", receipts[1]["model"], "FIXTURE")
    assert first.id == second.id
    assert first.model == "café"
    assert second.model == "cafe\u0301"
    assert len(_provider_model_rows([
        {"provider": "mock", "model": "Title"}, {"provider": "mock", "model": "title"},
    ])) == 2


@pytest.mark.parametrize(
    "field",
    [
        "suite_id", "case_id", "run_job_id", "official_run_id", "model_lane_id", "environment",
        "verification_level", "eval_suite_version", "wrapper_version", "runner_version",
        "suite_fingerprint", "plan_hash", "scoring_policy_version",
    ],
)
def test_config_identities_are_checked_before_run(field):
    for sep in ("\x00", "\t"):
        with pytest.raises(ValueError, match="identity"):
            RunConfig("tic-tac-toe", **{field: f"part{sep}two"})


@pytest.mark.parametrize(
    "field", ["run_job_id", "official_run_id", "model_lane_id", "environment", "case_id"],
)
def test_attempt_receipt_and_publication_share_run_identity_rules(field):
    example = dict(no_secret_examples()["eslams.provider.receipt.v2"])
    example[field] = "part\x00two"
    assert any(field in error for error in provider_receipt_validation_errors(example))
    with pytest.raises(ValueError, match="identity"):
        replace(_event(), **{field: example[field]})
    with pytest.raises(ValueError, match="identity"):
        _provider_model_rows([example])


def test_agent_identity_and_pins_are_single_printable_fields():
    with pytest.raises(ProtocolError, match="identity"):
        AgentIdentity.from_mapping({"id": "fixture", "version": "v1\x00local"})
    with pytest.raises(ValueError, match="identity"):
        RunConfig("tic-tac-toe", model_id_by_player={"player_1": "sample\x00text"})


def test_prose_allows_new_lines_but_disallows_non_text_controls():
    example = {"action": 0, "public_explanation": "first\nsecond", "metadata": {"a": ["b\tc"]}}
    assert ActResponse.from_mapping(example).to_dict() == example
    for extra in (
        {"public_explanation": "one\x00two"},
        {"metadata": {"text": [{"title": "one\x00two"}]}},
        {"metadata": {"one\x00two": 3}},
    ):
        with pytest.raises(ProtocolError, match="control"):
            ActResponse.from_mapping({**example, **extra})


@pytest.mark.parametrize("flag", ["--case-id", "--suite-id"])
def test_cli_rejects_unreadable_config_before_writing(flag, tmp_path, capsys):
    assert main(["run", "--output-dir", str(tmp_path), flag, "one\ttwo"]) == 1
    assert not list(tmp_path.iterdir())
    assert "identity" in capsys.readouterr().err
