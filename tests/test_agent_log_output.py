"""Exercise the installed server's log configuration without binding a port."""

import io
import logging
import os
import subprocess
import sys

import pytest
import uvicorn

from eslams.agent.log_output import ServerLog
from eslams.cli import main


@pytest.mark.parametrize(("terminal", "values", "expected"), [
    (True, {}, True),
    (False, {}, False),
    (True, {"NO_COLOR": "1"}, False),
    (True, {"TERM": "dumb"}, False),
    (False, {"FORCE_COLOR": "1"}, True),
    (True, {"FORCE_COLOR": "0"}, False),
    (True, {"NO_COLOR": "1", "FORCE_COLOR": "1"}, False),
])
def test_serve_uses_the_actual_log_sink(monkeypatch, terminal, values, expected):
    for key in ("TERM", "NO_COLOR", "FORCE_COLOR"):
        monkeypatch.delenv(key, raising=False)
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    out, err = io.StringIO(), io.StringIO()
    out.isatty = lambda: not terminal
    err.isatty = lambda: terminal
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    calls = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: calls.append(kw))
    assert main(["agent", "serve"]) == 0
    assert calls[0]["use_colors"] is expected
    for name in ("default", "access"):
        assert calls[0]["log_config"]["handlers"][name]["()"] is ServerLog
        assert uvicorn.config.LOGGING_CONFIG["handlers"][name]["class"] == "logging.StreamHandler"


def test_logging_mutes_a_lost_stream_after_the_first_error(monkeypatch):
    class Closed(io.StringIO):
        writes = 0

        def write(self, message):
            self.writes += 1
            raise BrokenPipeError

    sink = Closed()
    monkeypatch.setattr(sys, "stderr", sink)
    record = logging.LogRecord("fixture", logging.INFO, __file__, 1, "done", (), None)
    handler = ServerLog()
    for _ in range(20):
        handler.handle(record)
    assert sink.writes == 1


@pytest.mark.skipif(os.name != "posix", reason="POSIX broken stream fixture")
@pytest.mark.parametrize("closed", ["stdout", "stderr"])
def test_real_uvicorn_formatters_with_a_closed_consumer(closed, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    script = '''
import logging
import uvicorn
from eslams.cli import main
def configure(app, **options):
    uvicorn.Config(app, **options)
    logging.getLogger("uvicorn.error").info("ready")
    # Exercise the optional access formatter even when the sample server
    # disables access logging. This configuration never binds a socket.
    uvicorn.Config(app, **{**options, "access_log": True})
    for _ in range(2):
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d', "local", "GET", "/health", "1.1", 200,
        )
uvicorn.run = configure
raise SystemExit(main(["agent", "serve"]))
'''
    rd, wr = os.pipe()
    os.close(rd)
    with os.fdopen(wr, "wb") as sink:
        result = subprocess.run(
            [sys.executable, "-c", script], timeout=20, text=True, check=False,
            stdout=sink if closed == "stdout" else subprocess.PIPE,
            stderr=sink if closed == "stderr" else subprocess.PIPE,
        )
    assert result.returncode == 0
    if closed == "stdout":
        assert result.stderr.count("/health") == 2 and "ready" in result.stderr
        assert "Traceback" not in result.stderr and "\x1b" not in result.stderr
    else:
        assert result.stdout == ""
