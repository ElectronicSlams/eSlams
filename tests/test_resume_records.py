"""Resume decisions need a unique matching case and a verifiable artifact."""

import json
from dataclasses import replace

import pytest
from jsonschema import Draft202012Validator

from eslams.artifacts import ArtifactValidator
from eslams.cli import main
from eslams.contracts.eval_plan import no_secret_examples
from eslams.contracts.json_schema import schema_for_version
from eslams.eval_runtime import (
    RESUME_CHECKPOINT_SCHEMA_VERSION,
    ResumeCheckpointRecord,
    ResumeInvariant,
    load_resume_checkpoint,
    should_skip_case,
    write_resume_checkpoint,
)
from eslams.hashing import sha256_json
from eslams.runner import RunConfig, Runner


def identity():
    return ResumeInvariant(
        "fixture",
        sha256_json("archive"),
        "mock:one",
        sha256_json("suite"),
        "runner-v1",
        sha256_json("plan"),
    )


def command(path, item):
    return [
        "plan",
        "resume-check",
        "--checkpoint",
        str(path),
        "--case-id",
        item.case_id,
        "--model-id",
        item.model_id,
        "--artifact-digest",
        item.artifact_digest,
        "--suite-fingerprint",
        item.suite_fingerprint,
        "--runner-version",
        item.runner_version,
        "--plan-hash",
        item.plan_hash,
    ]


def test_only_revalidated_relative_artifact_skips(tmp_path, monkeypatch, capsys):
    path = tmp_path / "project" / "checkpoint.json"
    run = Runner().run(
        RunConfig(
            arena_id="tic-tac-toe",
            archive=True,
            output_dir=path.parent / "results",
        )
    )
    report = ArtifactValidator().validate_report(run.artifact_path)
    item = replace(identity(), artifact_digest=report.archive_sha256)
    record = ResumeCheckpointRecord(item, str(run.artifact_path.relative_to(path.parent)))
    write_resume_checkpoint(path, [record])
    monkeypatch.chdir(tmp_path)
    assert main(command(path, item)) == 0
    assert json.loads(capsys.readouterr().out)["skip"] is True
    run.artifact_path.rename(run.artifact_path.with_suffix(".moved"))
    assert main(command(path, item)) == 0
    assert json.loads(capsys.readouterr().out)["skip"] is False
    run.artifact_path.write_text("not an archive")
    assert not should_skip_case(load_resume_checkpoint(path), item)


@pytest.mark.parametrize("records", [None, {}, "records", [7], [{}]])
def test_bad_checkpoint_fails_load_and_cli(tmp_path, capsys, records):
    path = tmp_path / "checkpoint.json"
    path.write_text(
        json.dumps({"schema_version": RESUME_CHECKPOINT_SCHEMA_VERSION, "records": records})
    )
    with pytest.raises(ValueError, match="records"):
        load_resume_checkpoint(path)
    assert main(command(path, identity())) == 1
    output = capsys.readouterr()
    assert not output.out and "records" in output.err


@pytest.mark.parametrize("reverse", [False, True])
def test_conflicting_case_records_are_rejected_in_either_order(tmp_path, reverse):
    path = tmp_path / "checkpoint.json"
    first = ResumeCheckpointRecord(identity(), "results/sample.eslams")
    records = [first, replace(first, status="failed", validation_status="invalid")]
    if reverse:
        records.reverse()
    with pytest.raises(ValueError, match="duplicate case"):
        write_resume_checkpoint(path, records)
    assert not path.exists()
    data = {
        "schema_version": RESUME_CHECKPOINT_SCHEMA_VERSION,
        "records": [row.to_dict() for row in records],
    }
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="duplicate case"):
        load_resume_checkpoint(path)
    with pytest.raises(ValueError, match="duplicate case"):
        should_skip_case(data, first.invariant)


@pytest.mark.parametrize("field", ["artifact_digest", "suite_fingerprint", "plan_hash"])
def test_exact_digest_fields_in_api_cli_and_schema(tmp_path, field, capsys):
    data = no_secret_examples()[RESUME_CHECKPOINT_SCHEMA_VERSION]
    path = tmp_path / "checkpoint.json"
    path.write_text(json.dumps(data))
    load_resume_checkpoint(path)
    schema = Draft202012Validator(schema_for_version(RESUME_CHECKPOINT_SCHEMA_VERSION))
    schema.validate(data)
    value = "sha256:" + "a" * 12
    with pytest.raises(ValueError, match=field):
        replace(identity(), **{field: value})
    args = command(path, identity())
    args[args.index("--" + field.replace("_", "-")) + 1] = value
    assert main(args) == 1
    assert field in capsys.readouterr().err
    data["records"][0]["invariant"][field] = value
    assert not schema.is_valid(data)
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match=field):
        load_resume_checkpoint(path)


def test_inconsistent_record_key_never_becomes_a_cache_miss(tmp_path):
    data = no_secret_examples()[RESUME_CHECKPOINT_SCHEMA_VERSION]
    data["records"][0]["resume_key"] = sha256_json("unrelated")
    with pytest.raises(ValueError, match="resume_key"):
        should_skip_case(data, identity())
