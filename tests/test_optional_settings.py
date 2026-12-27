import pytest

from eslams.cli import Runner, main
from eslams.provider_preflight import provider_preflight
from eslams.providers import tencent_hunyuan, watsonx
from eslams.runner_server import create_runner_app


@pytest.mark.parametrize("blank", ["", " ", "  \t "])
def test_blank_optional_settings_keep_default_configuration(monkeypatch, tmp_path, capsys, blank):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ESLAMS_RUNNER_NONCE_DB", blank)
    create_runner_app()
    assert not list(tmp_path.iterdir())
    monkeypatch.setenv("WATSONX_REGION", "eu-de")
    monkeypatch.setenv("WATSONX_PROJECT_ID", "project-id")
    for key in ("WATSONX_API_VERSION", "WATSONX_SPACE_ID", "WATSONX_DEPLOYMENT_ID"):
        monkeypatch.setenv(key, blank)
    url, options = watsonx.configuration(None)
    assert url.endswith("?version=" + watsonx.API_VERSION)
    assert options == {"project_id": "project-id"}
    monkeypatch.setenv("TENCENTCLOUD_SECRET_KEY", "fixture-secondary")
    monkeypatch.setenv("TENCENTCLOUD_REGION", blank)
    assert tencent_hunyuan.credentials()[2] is None
    monkeypatch.setenv("TENCENTCLOUD_SECRET_ID", blank)

    def stop_before_inference(self, config):
        raise RuntimeError("stop after preflight")

    monkeypatch.setattr(Runner, "run", stop_before_inference)
    with pytest.raises(RuntimeError, match="stop after preflight"):
        main(["run", "--arena", "tic-tac-toe", "--agent", "hunyuan:hunyuan-a13b"])
    assert "missing credentials for tencent-hunyuan:hunyuan-a13b" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["0", "false", " :memory: ", " padded"])
def test_ambiguous_nonce_paths_are_rejected_before_io(monkeypatch, tmp_path, value):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ESLAMS_RUNNER_NONCE_DB", value)
    with pytest.raises(ValueError, match="ESLAMS_RUNNER_NONCE_DB"):
        create_runner_app()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("value", ["0", "false", " ap-guangzhou ", "ap--shanghai"])
def test_region_syntax_checked_at_offline_preflight(monkeypatch, value):
    monkeypatch.setenv("TENCENTCLOUD_SECRET_ID", "fixture-primary")
    monkeypatch.setenv("TENCENTCLOUD_SECRET_KEY", "fixture-secondary")
    monkeypatch.setenv("TENCENTCLOUD_REGION", value)
    result = provider_preflight("hunyuan", "hunyuan-a13b", "tic-tac-toe")
    assert not result["ok"] and not result["readiness"]["configuration_ready"]
    assert result["readiness"]["inference"] == "not_attempted"
    monkeypatch.setenv("TENCENTCLOUD_REGION", "ap-guangzhou")
    assert tencent_hunyuan.credentials()[2] == "ap-guangzhou"


@pytest.mark.parametrize("value", ["0", "false", "two words"])
def test_deployment_placeholders_report_configuration_error(monkeypatch, value):
    monkeypatch.setenv("WATSONX_REGION", "us-south")
    monkeypatch.setenv("WATSONX_DEPLOYMENT_ID", value)
    with pytest.raises(ValueError, match="WATSONX_DEPLOYMENT_ID"):
        watsonx.configuration(None)
