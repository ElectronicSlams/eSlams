"""Participant identities round trip through the runner and public replay."""

import json
from types import SimpleNamespace

import pytest

from eslams.agent_versions import PREFIX
from eslams.agents import FirstLegalAgent, ModelProviderAgent
from eslams.artifacts import ArtifactValidator, _model_identity_by_player
from eslams.providers import load_provider_registry
from eslams.runner import RunConfig, Runner, _agent_versions


def test_simple_identities_keep_their_previous_fingerprint_input():
    agents = {"player_2": FirstLegalAgent(), "player_1": FirstLegalAgent(version="a:1")}
    assert _agent_versions(agents) == "player_1:first-legal:a:1;player_2:first-legal:1.0.0"
    assert _model_identity_by_player(_agent_versions(agents))["player_1"]["agent_version"] == "a:1"


def test_all_packaged_colon_models_and_default_bedrock_id_round_trip():
    agents = {
        f"seat_{i}": SimpleNamespace(id=f"{provider}-{model}", version=model)
        for i, (provider, model) in enumerate(load_provider_registry().models)
        if ":" in model
    }
    assert agents
    agents["player_1"] = ModelProviderAgent("bedrock", "ai21.jamba-1-5-large-v1:0", "FIXTURE")
    agents["extra:seat"] = FirstLegalAgent(id="a;b", version="1;2:3")
    assert _model_identity_by_player(_agent_versions(agents)) == {
        player: {"agent_id": agent.id, "agent_version": agent.version}
        for player, agent in agents.items()
    }


@pytest.mark.parametrize("archive", [False, True])
def test_match_manifest_and_replay_have_the_same_exact_participant(tmp_path, archive):
    agent = FirstLegalAgent(id="broker:sample;édition", version="v:1;rc")
    result = Runner().run(RunConfig(
        "tic-tac-toe", agent_1=agent, output_dir=tmp_path, archive=archive,
    ))
    assert not ArtifactValidator().validate(result.artifact_path)
    manifest = json.loads((result.expanded_path / "manifest.json").read_text("utf-8"))
    replay = json.loads((result.expanded_path / "replay/replay_manifest.json").read_text("utf-8"))
    assert manifest["agent_version"].startswith(PREFIX)
    expected = {"agent_id": agent.id, "agent_version": agent.version}
    assert manifest["model_identity_by_player"]["player_1"] == expected
    participants = {row["player_id"]: row["model_identity"] for row in replay["participants"]}
    assert participants == manifest["model_identity_by_player"]


@pytest.mark.parametrize("rows", [None, {}, ["abc"], [["a", "b", 1]], [["a", "b", "c"]] * 2])
def test_ambiguous_or_untyped_structured_rows_are_rejected(rows):
    with pytest.raises(ValueError):
        _model_identity_by_player(PREFIX + json.dumps(rows))


def test_validator_requires_structured_identities_to_agree(tmp_path):
    result = Runner().run(RunConfig(
        "tic-tac-toe", agent_1=FirstLegalAgent(id="sample:0"), output_dir=tmp_path,
    ))
    path = result.expanded_path / "manifest.json"
    manifest = json.loads(path.read_text("utf-8"))
    manifest["model_identity_by_player"]["player_1"]["agent_id"] = "sample"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    errors = ArtifactValidator().validate(result.artifact_path)
    assert any("agent_version disagrees" in message for message in errors)
