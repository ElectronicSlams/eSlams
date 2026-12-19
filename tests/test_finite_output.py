"""Output boundaries use finite JSON on stdout and on disk."""

import json
from types import SimpleNamespace

import pytest

from eslams import bench
from eslams.arena_transport import _encode_payload
from eslams.cli import _provider_error_summary, main
from eslams.json_output import display_json
from eslams.replay import _script_json, _write_replay


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_finite_output_required_for_sessions_and_replay(value, tmp_path):
    payload = {"scores": {"player_1": value}}
    with pytest.raises(ValueError):
        _encode_payload(payload)
    with pytest.raises(ValueError):
        display_json(payload)
    target = tmp_path / "preview.html"
    with pytest.raises(ValueError):
        _write_replay(target, [], scoring=payload)
    assert not target.exists()
    with pytest.raises(ValueError):
        _write_replay(target, [payload])
    assert not target.exists()


def test_bench_commands_finish_encoding_before_output(monkeypatch, tmp_path, capsys):
    def measurement(**_):
        return [{"elapsed": float("inf")}]

    monkeypatch.setattr("eslams.cli.arena_step_benchmark", measurement)
    monkeypatch.setattr(bench, "arena_step_benchmark", measurement)
    target = tmp_path / "result.json"
    args = ["arena-step", "--iterations", "2"]
    for options in ([], ["--json", str(target)]):
        assert main(["bench", *args, *options]) == 1
        out, err = capsys.readouterr()
        assert not out and "JSON" in err and "Traceback" not in err
        assert not target.exists()
    with pytest.raises(SystemExit) as error:
        bench.main([*args, "--json", str(target)])
    assert error.value.code == 2 and not target.exists()


def test_normal_serialization_keeps_numbers_and_safe_html():
    row = {"score": 1.5, "label": "A < B & C"}
    assert json.loads(display_json(row)) == json.loads(_script_json(row)) == row
    assert "<" not in _script_json(row)


def test_cli_reads_error_records_on_physical_lines(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    detail = "line\u2028next\u2029end\u0085"
    row = {"response_metadata": {"error_kind": "timeout", "error": detail}}
    (logs / "errors.jsonl").write_text(json.dumps(row, ensure_ascii=False) + "\n",
                                       encoding="utf-8")
    result = _provider_error_summary(SimpleNamespace(expanded_path=tmp_path))
    assert result["message"] == detail
