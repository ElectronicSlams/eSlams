"""Exercise registry, registration and benchmark input boundaries offline."""

import json

import pytest

from eslams import bench, cli
from eslams.providers import ProviderRegistry


@pytest.mark.parametrize("name,url", [
    ("", "https://agent.example/act"),
    ("   ", "https://agent.example/act"),
    ("Two\nLines", "https://agent.example/act"),
    ("Sample", "file:///sample"),
    ("Sample", "agent.example/act"),
    ("Sample", "https://agent.example:invalid/act"),
    ("Sample", "http://"),
])
def test_invalid_registration_prints_no_verification_label(name, url, capsys):
    assert cli.main(["agent", "publish", "--name", name, "--url", url]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "--name" in captured.err or "--url" in captured.err


@pytest.mark.parametrize("url", [
    "https://agent.example/act?version=2", "http://[::1]:8080/act",
])
def test_registration_payload_for_valid_input_is_unchanged(url, capsys):
    assert cli.main(["agent", "publish", "--name", "Chess café", "--url", url]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "name": "Chess café",
        "connection": {"type": "http", "endpoint": url, "protocol": "eslams-act-v1"},
        "verification_level": "Community Validated",
    }


def test_listings_distinguish_unknown_names_from_known_empty_providers(capsys, monkeypatch):
    empty = ProviderRegistry({}, {"google": "G"})
    monkeypatch.setattr(cli, "load_provider_registry", lambda: empty)
    for alias in ("gemini", "google"):
        assert cli.main(["models", "list", "--provider", alias, "--json"]) == 0
        assert json.loads(capsys.readouterr().out) == []
        assert cli.main(["providers", "models", "--provider", alias]) == 0
        result = json.loads(capsys.readouterr().out)
        assert result["ok"] is True and result["models"] == []
    assert cli.main(["models", "list", "--provider", "absent", "--json"]) == 1
    assert "unknown provider" in capsys.readouterr().err
    assert cli.main(["providers", "models", "--provider", "absent"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is False and result["error"]["error_class"] == "unknown_provider"


@pytest.mark.parametrize("iterations", ["0", "-1"])
def test_bad_benchmark_count_writes_no_file(tmp_path, iterations, capsys):
    out = tmp_path / "result.json"
    args = ["arena-step", "--iterations", iterations, "--json", str(out)]
    assert cli.main(["bench", *args]) == 1
    assert "positive integer" in capsys.readouterr().err
    with pytest.raises(SystemExit) as caught:
        bench.main(args)
    assert caught.value.code == 2
    assert not out.exists()


def test_one_benchmark_iteration_is_supported(capsys):
    args = ["bench", "arena-step", "--games", "tic-tac-toe", "--iterations", "1"]
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)["iterations"] == 1
