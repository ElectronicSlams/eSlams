"""Exercise checkout-only registry refresh with local, finite inputs."""

import json
import os
import subprocess
import sys
import time

import pytest

from eslams import cli


@pytest.mark.parametrize(("name", "provider", "setting"), [
    ("OpenAI", "openai", "OPENAI_API_KEY"),
    ("gemini", "google", "GEMINI_API_KEY"),
    ("google,gemini", "google", "GEMINI_API_KEY"),
])
def test_update_shares_lifetime_and_uses_only_selected_providers(
    tmp_path, monkeypatch, name, provider, setting,
):
    output = tmp_path / "snapshot.json"
    seen, checked = [], []
    original_path, original_argv = sys.path[:], sys.argv[:]

    def configured(key):
        checked.append(key)
        return "offline-setting"

    def local(selected):
        seen.append((os.getpid(), selected))
        return ["offline-fixture"]

    monkeypatch.setattr("eslams.provider_credentials.provider_key", configured)
    monkeypatch.setattr("eslams.provider_preflight.provider_models_live", local)
    args = ["models", "update", "--output", str(output),
            "--providers", name, "--skip-public"]
    assert cli.main(args) == 0
    assert checked == [setting]
    assert seen == [(os.getpid(), provider)]
    rows = json.loads(output.read_text())["models"]
    assert {row["provider"] for row in rows} == {provider}
    assert "offline-fixture" in {row["model"] for row in rows}
    assert cli.main(args) == 2
    assert checked == [setting] and seen == [(os.getpid(), provider)]
    assert sys.path == original_path and sys.argv == original_argv


@pytest.mark.parametrize("providers", ["", "   ", "openai,", ",google", "openai,,google"])
def test_empty_selection_does_not_expand_to_all_providers(providers, tmp_path, monkeypatch):
    def unexpected(key):
        pytest.fail("an invalid selection must stop before credential checks")

    monkeypatch.setattr("eslams.provider_credentials.provider_key", unexpected)
    output = tmp_path / "snapshot.json"
    assert cli.main(["models", "update", "--output", str(output),
                     "--providers", providers, "--skip-public"]) == 2
    assert not output.exists()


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
(root / "ready").touch()
sys.exit(cli.main(["models", "update", "--output", str(root / "result.json")]))
"""
    with subprocess.Popen([sys.executable, "-c", runner, str(tmp_path)]) as child:
        try:
            # Interpreter and import time vary on shared machines. Start the
            # command watchdog only once the CLI has finished importing.
            ready = tmp_path / "ready"
            deadline = time.monotonic() + 45
            while not ready.exists() and child.poll() is None:
                if time.monotonic() >= deadline:
                    pytest.fail("registry fixture did not finish importing the CLI")
                time.sleep(0.01)
            assert ready.exists()
            assert child.wait(timeout=15) in {-15, 143}
            assert (tmp_path / "result.pid").read_text() == str(child.pid)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
    assert not (tmp_path / "result.json").exists()
