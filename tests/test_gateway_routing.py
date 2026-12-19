"""Gateway configuration and route assembly without contacting a gateway."""

import httpx
import pytest
from test_model_agents import _openai_wire, _request

from eslams.agents import ModelProviderAgent, _provider_endpoint
from eslams.contracts.provider import ProviderRuntimeConfig

BASE = "https://gateway.example/team/"
DEFAULT = "https://provider.example/v1/replies?version=2"


@pytest.mark.parametrize("value", [
    123, "", "relative", "https://", "http://gateway.example",
    "https://gateway.example/a?tenant=test", "https://gateway.example/#label",
    "https://name@gateway.example", "https://gateway.example:65536",
    " https://gateway.example", "https://gateway.example\\team", "https://gateway.example/a/./b",
])
def test_invalid_base_is_reported_by_field_name_only(value):
    with pytest.raises(ValueError, match="gateway_base_url") as error:
        ProviderRuntimeConfig(gateway_base_url=value)
    assert "gateway.example" not in str(error.value)


@pytest.mark.parametrize("mode", ["direct_provider", "disabled"])
def test_direct_modes_cannot_be_routed(mode):
    config = ProviderRuntimeConfig(gateway_mode=mode)
    assert _provider_endpoint(DEFAULT, config) == DEFAULT
    with pytest.raises(ValueError, match="gateway_base_url"):
        ProviderRuntimeConfig(gateway_mode=mode, gateway_base_url=BASE)


@pytest.mark.parametrize("mode", ["generic_base_url", "platform_gateway"])
def test_routed_modes_require_an_https_base_and_preserve_the_provider_path(mode):
    with pytest.raises(ValueError, match="gateway_base_url"):
        ProviderRuntimeConfig(gateway_mode=mode)
    config = ProviderRuntimeConfig(gateway_mode=mode, gateway_base_url=BASE)
    assert _provider_endpoint(DEFAULT, config) == BASE + "v1/replies?version=2"


def test_implicit_gateway_mode_matches_actual_request_and_receipt(monkeypatch):
    assert ProviderRuntimeConfig().gateway_mode == "direct_provider"
    monkeypatch.setenv("FIXTURE", "offline-fixture")
    calls = []

    def post(url, **kwargs):
        calls.append(url)
        return httpx.Response(200, json=_openai_wire('{"action":1}'))

    monkeypatch.setattr("eslams.agents.bounded_post", post)
    config = ProviderRuntimeConfig(gateway_base_url=BASE)
    response = ModelProviderAgent("openai", "sample", "FIXTURE", runtime_config=config).act(
        _request(),
    )
    assert calls == [BASE + "v1/responses"]
    assert config.to_dict()["gateway_mode"] == "generic_base_url"
    assert response.metadata["provider_receipt"]["gateway_mode"] == "generic_base_url"
