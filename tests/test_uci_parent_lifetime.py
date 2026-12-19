"""Only disposable callers and a local UCI fixture are used in these tests."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from eslams import _uci_linux


def test_missing_original_parent_prevents_start(monkeypatch):
    monkeypatch.setattr(os, "getppid", lambda: 20)
    monkeypatch.setattr(os, "execv", lambda *a: pytest.fail("should not launch an engine"))
    assert _uci_linux.main(19, str(Path(sys.executable).resolve())) == 1


@pytest.mark.skipif(sys.platform != "linux", reason="Linux parent-death signal")
def test_parent_death_during_registration_prevents_start(monkeypatch):
    parents = iter([19, 20])
    monkeypatch.setattr(os, "getppid", lambda: next(parents))
    monkeypatch.setattr(os, "execv", lambda *a: pytest.fail("should not launch an engine"))

    class Library:
        def __init__(self):
            self.prctl = lambda *args: 0

    monkeypatch.setattr(_uci_linux.ctypes, "CDLL", lambda *a, **kw: Library())
    assert _uci_linux.main(19, str(Path(sys.executable).resolve())) == 1


@pytest.mark.skipif(sys.platform != "linux", reason="Linux parent-death signal")
def test_unexpected_cli_exit_stops_and_reaps_direct_engine(tmp_path):
    engine = tmp_path / "fixture engine"
    engine.write_text(
        f"#!{sys.executable}\n"
        "import os, pathlib, sys, time\n"
        "for line in sys.stdin:\n"
        "    if line.strip() == 'uci':\n"
        "        print('uciok', flush=True)\n"
        "    elif line.strip() == 'isready':\n"
        "        print('readyok', flush=True)\n"
        "    elif line.startswith('go'):\n"
        "        pathlib.Path('pid').write_text(str(os.getpid()))\n"
        "        time.sleep(4)\n",
        encoding="utf-8",
    )
    engine.chmod(0o700)
    # Make only the isolated test harness a child subreaper. It can verify
    # the actual wait status without depending on the machine's PID 1.
    harness = """
import ctypes, os, signal, subprocess, sys, time
from pathlib import Path

root = Path(sys.argv[1])
assert ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) == 0
command = [sys.executable, "-m", "eslams.cli", "run", "--arena", "chess",
           "--agent", "uci:" + str(root / "fixture engine"),
           "--opponent", "first-legal", "--output-dir", str(root / "runs")]
with subprocess.Popen(command) as runner:
    try:
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline and runner.poll() is None:
            if (root / "pid").exists() and (root / "pid").read_text().strip():
                break
            time.sleep(0.01)
        engine = int((root / "pid").read_text())
    finally:
        if runner.poll() is None:
            runner.kill()
        runner.wait(timeout=5)
    pid, status = os.waitpid(engine, 0)
    assert pid == engine and os.waitstatus_to_exitcode(status) == -signal.SIGKILL
"""
    result = subprocess.run(
        [sys.executable, "-c", harness, str(tmp_path)], timeout=25,
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert not list((tmp_path / "runs").glob("*.eslams"))
