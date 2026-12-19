"""Exercise checkout-only registry refresh with local, finite inputs."""

import importlib.util
import json
import os
import subprocess
import sys

import pytest

from eslams import cli


def test_update_shares_caller_lifetime_and_keeps_argv_and_path(tmp_path, monkeypatch):
    output = tmp_path / "snapshot.json"
    seen = []
    original_path, original_argv = sys.path[:], sys.argv[:]
    load = importlib.util.module_from_spec

    def module(spec):
        result = load(spec)
        if spec.name != "_eslams_registry_update":
            return result
        execute = spec.loader.exec_module

        def configure(target):
            execute(target)

            def local():
                seen.append(os.getpid())
                return [target._api_availability_record("openai", "offline-fixture")]

            target._records_from_provider_apis = local
            target._read_json = lambda path: {}
            target._fetch_json = lambda *args: pytest.fail("unexpected public fetch")

        monkeypatch.setattr(spec.loader, "exec_module", configure)
        return result

    monkeypatch.setattr(importlib.util, "module_from_spec", module)
    args = ["models", "update", "--output", str(output),
            "--providers", "openai", "--skip-public"]
    assert cli.main(args) == 0
    assert seen == [os.getpid()]
    snapshot = json.loads(output.read_text())
    assert [row["model"] for row in snapshot["models"]] == ["offline-fixture"]
    assert cli.main(args) == 2
    assert seen == [os.getpid()]
    assert sys.path == original_path and sys.argv == original_argv


def test_checkout_command_does_not_guess_a_missing_updater(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "__file__", str(tmp_path / "src" / "eslams" / "cli.py"))
    output = tmp_path / "missing.json"
    assert cli.main(["models", "update", "--output", str(output)]) == 1
    assert not output.exists()
    assert "unavailable" in capsys.readouterr().err


@pytest.mark.skipif(os.name != "posix", reason="POSIX process exit status")
def test_stopping_the_refresh_stops_the_only_updater(tmp_path):
    script = tmp_path / "scripts" / "update_provider_registry.py"
    script.parent.mkdir()
    script.write_text(
        "import os, signal, sys\n"
        "from pathlib import Path\n"
        "def main(args):\n"
        "    out = Path(args[1])\n"
        "    out.with_suffix('.pid').write_text(str(os.getpid()))\n"
        "    os.kill(os.getpid(), signal.SIGTERM)\n"
        "    out.write_text('unexpected completion')\n"
        "if __name__ == '__main__':\n"
        "    sys.exit(main(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    runner = """
import sys, signal
from pathlib import Path
from eslams import cli
signal.signal(signal.SIGTERM, signal.SIG_DFL)
if hasattr(signal, "pthread_sigmask"):
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
root = Path(sys.argv[1])
cli.__file__ = str(root / "src" / "eslams" / "cli.py")
sys.exit(cli.main(["models", "update", "--output", str(root / "result.json")]))
"""
    with subprocess.Popen([sys.executable, "-c", runner, str(tmp_path)]) as child:
        assert child.wait(timeout=15) in {-15, 143}
        assert (tmp_path / "result.pid").read_text() == str(child.pid)
    assert not (tmp_path / "result.json").exists()
