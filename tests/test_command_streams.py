"""Check returned status and complete output through the public CLI."""

import collections
import io
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path

import pytest

from eslams import cli
from eslams.console import emit

_POSIX = pytest.mark.skipif(os.name != "posix", reason="POSIX descriptor semantics")
_RUN = ["run", "--arena", "tic-tac-toe", "--agent", "first-legal", "--opponent", "first-legal"]


def _run(*argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE):
    return subprocess.run(
        [sys.executable, "-m", "eslams.cli", *map(str, argv)], stdout=stdout, stderr=stderr,
        capture_output=False, text=True, check=False, timeout=30,
    )


def _closed_reader():
    read, write = os.pipe()
    os.close(read)
    return os.fdopen(write, "wb")


@_POSIX
def test_stderr_closed_at_start_never_redirects_preflight_to_json(tmp_path):
    args = [sys.executable, "-c", "import os,sys;os.close(2);os.execv(sys.executable,sys.argv[1:])",
            sys.executable, "-m", "eslams.cli", *_RUN, "--output-dir", str(tmp_path)]
    result = subprocess.run(args, capture_output=True, text=True, check=False, timeout=30)
    assert result.returncode == 0
    assert Path(json.loads(result.stdout)["artifact"]).is_file()


@_POSIX
def test_lost_diagnostics_do_not_interrupt_work_or_usage_errors(tmp_path):
    with _closed_reader() as sink:
        result = _run(*_RUN, "--output-dir", tmp_path, stderr=sink)
        assert result.returncode == 0
        assert Path(json.loads(result.stdout)["artifact"]).is_file()
        assert _run("run", "--arena", "bad-game", stderr=sink).returncode == 2
        assert _run("validate", tmp_path / "missing", stderr=sink).returncode == 1


@_POSIX
def test_broken_stdout_keeps_validation_status_and_blocks_writes(tmp_path):
    empty = tmp_path / "empty.eslams.d"
    empty.mkdir()
    output = tmp_path / "new"
    with _closed_reader() as sink:
        for command in (["--version"], ["--help"], ["run", "--help"]):
            result = _run(*command, stdout=sink)
            assert result.returncode == 0 and result.stderr == ""
        assert _run("validate", empty, stdout=sink).returncode == 1
        assert _run("publish", "validate", empty, "--json", stdout=sink).returncode == 1
        result = _run(*_RUN, "--output-dir", output, stdout=sink)
        assert result.returncode == 1 and "No work started" in result.stderr
        assert not output.exists()


@pytest.mark.skipif(not Path("/dev/full").exists(), reason="requires a full device")
def test_full_device_exits_cleanly_for_small_and_large_output():
    with Path("/dev/full").open("wb") as full:
        for command in (["--version"], ["catalogue", "games", "--json"]):
            result = _run(*command, stdout=full)
            assert result.returncode == 1
            assert result.stderr.splitlines() == ["error: cannot write to stdout."]


def test_late_confirmation_loss_reports_completed_path(monkeypatch, capsys, tmp_path):
    class Lost(io.StringIO):
        def write(self, value):
            raise BrokenPipeError

    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", Lost())
        status = cli.main([*_RUN, "--output-dir", str(tmp_path), "--run-id", "case-1"])
    text = capsys.readouterr().err
    assert status == 1 and "lost stdout confirmation" in text
    assert "case-1.eslams" in text and 'run_id="case-1"' in text
    assert (tmp_path / "case-1.eslams").is_file()


def test_python_entry_flushes_caught_parser_exits_and_restores_order(monkeypatch):
    order = []

    class Buffered(io.StringIO):
        def flush(self):
            order.append(self.getvalue())
            self.seek(0)
            self.truncate()

    monkeypatch.setattr(sys, "stdout", Buffered())
    monkeypatch.setattr(sys, "stderr", Buffered())
    for argv in (["--version"], ["--help"], ["nonexistent"]):
        with pytest.raises(SystemExit):
            cli.main(argv)
        order.append("marker")
    seen = [item for item in order if item]
    assert seen[0].startswith("eslams-core") and seen[1] == "marker"
    assert seen[2].startswith("usage:") and seen[3] == "marker"
    assert "error:" in seen[-2] and seen[-1] == "marker"


def test_each_text_record_has_one_write_including_newline(monkeypatch):
    records = []

    class Capture(io.StringIO):
        def write(self, value):
            records.append(value)
            return len(value)

    monkeypatch.setattr(sys, "stdout", Capture())
    with ThreadPoolExecutor(max_workers=4) as workers:
        list(workers.map(emit, range(256)))
    assert sorted(records) == sorted(f"{index}\n" for index in range(256))


@pytest.mark.skipif(sys.platform != "linux", reason="Linux FIFO record locks")
def test_shared_pipe_preserves_large_json_records():
    script = """
import json,sys
from eslams.console import emit
for i in range(4):
    emit(json.dumps([sys.argv[1], i, "x" * 180000]))
"""
    read, write = os.pipe()
    with os.fdopen(read, "rb") as source, ExitStack() as stack:
        with os.fdopen(write, "wb") as sink:
            children = [
                stack.enter_context(subprocess.Popen(
                    [sys.executable, "-c", script, name], stdout=sink,
                )) for name in ("anne", "ben", "chao")
            ]
        rows = source.read().splitlines()
        assert all(child.wait(timeout=15) == 0 for child in children)
    records = [json.loads(row) for row in rows]
    assert collections.Counter(record[0] for record in records) == {
        "anne": 4, "ben": 4, "chao": 4,
    }
    assert all(record[2] == "x" * 180000 for record in records)


def test_step_log_uses_single_line_request_ids(caplog):
    from eslams.core_contract import CORE_CONTRACT_VERSION, core_step

    request = {
        "coreContractVersion": CORE_CONTRACT_VERSION,
        "gameId": "missing\u2028game",
        "requestId": "fixture\trequest",
        "action": 1,
    }
    with caplog.at_level("INFO", logger="eslams.core_contract"):
        result = core_step(request)
    assert not result["ok"]
    messages = [r.getMessage() for r in caplog.records if r.name == "eslams.core_contract"]
    assert len(messages) == 2
    assert all(len(m.splitlines()) == 1 and "\t" not in m for m in messages)
    assert all(r"\u2028" in m for m in messages)
    event = json.loads(messages[1].removeprefix("core telemetry "))
    assert event["requestId"] == request["requestId"]
    assert event["gameId"] == request["gameId"]
