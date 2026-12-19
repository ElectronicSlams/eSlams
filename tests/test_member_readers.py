"""Strict member checks use local records with no external provider activity."""

import errno
import io
import json

import pytest

from eslams.agents import MockProviderAgent
from eslams.artifacts import (
    ArtifactValidator,
    extract_provider_usage,
    extract_public_manifest,
    extract_validation_summary,
)
from eslams.cli import main
from eslams.contracts.provider import provider_receipt_validation_errors
from eslams.json_input import MAX_JSON_DEPTH, InputTooLarge, iter_jsonl, read_json, strict_json
from eslams.runner import RunConfig, Runner


@pytest.fixture
def artifact(tmp_path):
    return (
        Runner()
        .run(RunConfig("tic-tac-toe", agent_1=MockProviderAgent(), output_dir=tmp_path / "runs"))
        .artifact_path
    )


@pytest.mark.parametrize(
    "raw,reason",
    [
        (b'{"seat":1,"seat":2}', "duplicate"),
        (b'{"seat":1,"se\\u0061t":2}', "duplicate"),
        (b'{"amount":1e999}', "non-finite"),
        (b'{"score":NaN}', "non-finite"),
        (b'{"score":-Infinity}', "non-finite"),
        (b'{"score":Infinity}', "non-finite"),
        (b'{"note":"\\ud800"}', "UTF-8"),
        (b"\xff", "UTF-8"),
    ],
)
def test_strict_input_rejects_ambiguous_json(raw, reason):
    with pytest.raises(ValueError, match=reason):
        strict_json(raw)


def test_jsonl_unicode_and_eof_are_handled_as_physical_records(tmp_path):
    path = tmp_path / "example.jsonl"
    path.write_text('{"label":"one\u2028two"}\n{"label":"three"}', encoding="utf-8")
    assert list(iter_jsonl(path)) == [{"label": "one\u2028two"}, {"label": "three"}]
    path.write_bytes(b'{}\n{"label":')
    with pytest.raises(ValueError, match="line 2"):
        list(iter_jsonl(path))


@pytest.mark.parametrize(
    "member,data",
    [
        ("scores/score.json", b'{"score":NaN}'),
        ("scores/metrics.json", b'{"average":1e999}'),
        ("environment/lockfile.json", b""),
        ("broadcast/vod_metadata.json", b"not JSON"),
        ("manifest.json", b'{"run_metadata":null,"files":[]}'),
        ("replay/replay_manifest.json", b'{"schema_version":"future"}'),
        ("public/public_result_summary.json", b'{"schema_version":"future"}'),
        (
            "validation/validation_summary.json",
            b'{"schema_version":"eslams.artifact.validation.v1","valid":false}',
        ),
        ("logs/errors.jsonl", b'{"event":'),
        ("traces/agent_visible_trace.jsonl", b'{}\n{"event":'),
        ("receipts/provider_receipts.jsonl", b'{"schema_version":"future"}'),
        ("replay/display_frames.jsonl", b"\xff"),
    ],
)
def test_validate_reports_member_errors_as_json(artifact, capsys, member, data):
    (artifact / member).write_bytes(data)
    assert main(["validate", str(artifact), "--summary-json"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert not result["valid"] and not result["scoring_eligible"]
    assert any(member in issue or "run_metadata" in issue for issue in result["errors"])


def test_complete_receipt_required_at_end_of_file(artifact):
    path = artifact / "receipts/provider_receipts.jsonl"
    with path.open("ab") as stream:
        stream.write(b'{"usage":')
    with pytest.raises(ValueError, match="line"):
        extract_provider_usage(artifact)
    assert any("line" in e for e in ArtifactValidator().validate(artifact))


def test_depth_limit_is_checked_before_replay(artifact, tmp_path, capsys):
    depth = MAX_JSON_DEPTH + 1
    (artifact / "manifest.json").write_text("[" * depth + "]" * depth)
    assert main(["validate", str(artifact), "--summary-json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert "nesting" in report["errors"][0]
    assert main(["replay", str(artifact), "--output", str(tmp_path / "view.html")]) == 1
    assert "nesting" in capsys.readouterr().err


def test_malformed_receipt_shapes_return_contract_errors(artifact):
    path = artifact / "receipts/provider_receipts.jsonl"
    receipt = next(iter_jsonl(path))
    assert not provider_receipt_validation_errors(receipt)
    for field, value in [
        ("status", []),
        ("status_code", ""),
        ("wire_parse_status", {}),
        ("usage", {"usage_validation_errors": None}),
    ]:
        assert provider_receipt_validation_errors({**receipt, field: value})


@pytest.mark.parametrize(
    "extract", [extract_public_manifest, extract_validation_summary, extract_provider_usage]
)
def test_resource_errors_are_not_absent_evidence(artifact, monkeypatch, extract):
    def unavailable(*args, **kwargs):
        raise OSError(errno.EMFILE, "fixture resource limit")

    monkeypatch.setattr("pathlib.Path.open", unavailable)
    with pytest.raises(OSError) as exc:
        extract(artifact)
    assert exc.value.errno == errno.EMFILE


def test_bundle_nonfinite_input_returns_structured_report(artifact, tmp_path, capsys):
    bundle = tmp_path / "bundle"
    assert (
        main(
            [
                "publish",
                "export",
                "--kind",
                "uploaded-replay",
                "--artifact",
                str(artifact),
                "--out",
                str(bundle),
            ]
        )
        == 0
    )
    capsys.readouterr()
    (bundle / "aggregate_usage.json").write_text('{"pricing":{"cost_usd":1e999}}')
    assert main(["publish", "validate", str(bundle), "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert not report["valid"] and any("non-finite" in s for s in report["errors"])


@pytest.mark.parametrize(("setting", "expected"), [
    ("MAX_JSONL_RECORD_BYTES", "record byte limit"),
    ("MAX_JSONL_ROWS", "line limit"),
])
def test_cli_jsonl_limits_are_structured(artifact, capsys, monkeypatch, setting, expected):
    monkeypatch.setattr(f"eslams.json_input.{setting}", 1)
    assert main(["validate", str(artifact), "--summary-json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert any(expected in error for error in report["errors"])


def test_validation_streams_state_pairs_instead_of_collecting_both_traces(
    artifact, monkeypatch
):
    from eslams import artifacts

    original = artifacts._arena_state_from_payload
    positions = {}

    def tracked(path):
        for index, row in enumerate(iter_jsonl(path)):
            positions[path.name] = index
            yield row

    def parse(payload, context, errors):
        if context == "auditor trace event 0 state_before":
            assert positions["auditor_trace.jsonl"] == 0
            assert positions["replay_events.jsonl"] == 1
            positions["checked"] = True
        return original(payload, context, errors)

    monkeypatch.setattr(artifacts, "iter_jsonl", tracked)
    monkeypatch.setattr(artifacts, "_arena_state_from_payload", parse)
    assert ArtifactValidator().validate(artifact) == []
    assert positions["checked"]


def test_plain_artifact_does_not_load_complete_auditor_trace(artifact, monkeypatch):
    from pathlib import Path

    original = Path.read_bytes

    def read_bytes(path):
        assert path.name != "auditor_trace.jsonl"
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert ArtifactValidator().validate(artifact) == []


def test_projection_rows_have_the_same_canonical_digest(tmp_path, monkeypatch):
    from eslams.hashing import sha256_json
    from eslams.publication_export import _PROJECTIONS, _projection_hash_and_proofs

    rows = {}
    for key, filename in _PROJECTIONS.items():
        rows[key] = [{"label": "one\u2028two", "seat": 2}, {"seat": 1, "label": "é"}]
        (tmp_path / filename).write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows[key]),
            encoding="utf-8",
        )
    errors = []
    digest, proofs = _projection_hash_and_proofs(tmp_path, errors)
    assert errors == [] and digest == sha256_json(rows)
    assert proofs == rows["proof_rows"]
    monkeypatch.setattr("eslams.publication_export._MAX_PROOF_ROWS", 1)
    _projection_hash_and_proofs(tmp_path, errors)
    assert any("proof index exceeds" in error for error in errors)


def test_json_input_requests_only_bounded_chunks(tmp_path, monkeypatch):
    sizes = []
    raw = b'{"label":"' + (b"a" * 65536) + b'"}'
    path = tmp_path / "example.json"

    class Reader(io.BytesIO):
        def read(self, size=-1):
            sizes.append(size)
            return super().read(size)

    monkeypatch.setattr(type(path), "open", lambda self, mode: Reader(raw))
    assert read_json(path)["label"] == "a" * 65536
    assert len(sizes) >= 2 and max(sizes) <= 65536
    assert read_json(path, max_bytes=len(raw)) == json.loads(raw)
    with pytest.raises(InputTooLarge):
        read_json(path, max_bytes=len(raw) - 1)
