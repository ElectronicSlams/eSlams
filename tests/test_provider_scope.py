"""Operator isolation at the provider HTTP and catalogue boundaries."""

import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from test_model_agents import _openai_wire, _request

from eslams import agents
from eslams.agents import ModelProviderAgent, ProviderCallError
from eslams.arena import ArenaRegistry
from eslams.arenas.connect_four import ConnectFourArena
from eslams.contracts.provider import ProviderRuntimeConfig
from eslams.hashing import sha256_json
from eslams.planning import battlefield_plan, official_plan
from eslams.providers import (
    ModelCapabilities,
    ProviderRegistry,
    load_provider_registry,
    reload_provider_registry,
)


@pytest.fixture
def two_accounts(monkeypatch):
    monkeypatch.setenv("FIRST_ACCOUNT", "first-local-fixture")
    monkeypatch.setenv("SECOND_ACCOUNT", "second-local-fixture")
    monkeypatch.setattr(agents, "_PROVIDER_RATE_RESERVATIONS", {})


def _agent(account="FIRST_ACCOUNT", gateway="https://a.example", **limits):
    return ModelProviderAgent(
        "openai", "gpt-5-mini", account,
        runtime_config=ProviderRuntimeConfig(gateway_base_url=gateway, **limits),
    )


def _reply(*args, **kwargs):
    return httpx.Response(200, json=_openai_wire(
        '{"action":1}', usage={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
    ))


def test_rate_slots_follow_credential_and_effective_endpoint(two_accounts, monkeypatch):
    waits = []
    clock = [3.0]
    monkeypatch.setattr(agents.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(agents, "sleep_with_cancellation", waits.append)
    monkeypatch.setattr(agents, "bounded_post", _reply)
    limits = {"rate_limit_per_minute": 60}
    _agent(**limits).act(_request())
    _agent("SECOND_ACCOUNT", **limits).act(_request())
    _agent(gateway="https://b.example", **limits).act(_request())
    assert waits == []
    _agent(gateway="https://a.example/", **limits).act(_request())
    assert waits == [1.0]
    assert len(agents._PROVIDER_RATE_RESERVATIONS) == 3
    assert "local-fixture" not in repr(agents._PROVIDER_RATE_RESERVATIONS)
    assert agents._CREDENTIAL_SCOPE.get() == ""
    monkeypatch.setattr(agents, "_MAX_RATE_SCOPES", 3)
    with pytest.raises(ProviderCallError, match="capacity"):
        _agent(gateway="https://c.example", **limits).act(_request())
    assert agents._CREDENTIAL_SCOPE.get() == ""
    clock[0] += 3
    _agent(gateway="https://c.example", **limits).act(_request())
    assert len(agents._PROVIDER_RATE_RESERVATIONS) == 1


def test_distinct_credentials_and_gateways_can_run_while_slot_is_held(two_accounts, monkeypatch):
    started, finish = threading.Event(), threading.Event()

    def post(*args, **kwargs):
        if not started.is_set():
            started.set()
            assert finish.wait(5)
        return _reply()

    monkeypatch.setattr(agents, "bounded_post", post)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(_agent().act, _request())
        try:
            assert started.wait(5)
            assert _agent("SECOND_ACCOUNT", timeout_ms=500).act(_request()).action == 1
            other = _agent(gateway="https://b.example", timeout_ms=500)
            assert other.act(_request()).action == 1
            with pytest.raises(ProviderCallError, match="consistent concurrency limit"):
                _agent(concurrency_limit=2).act(_request())
        finally:
            finish.set()
        assert pending.result(timeout=5).action == 1


def test_catalogue_reads_cannot_change_another_agents_cost(two_accounts, monkeypatch):
    monkeypatch.setattr(agents, "bounded_post", _reply)
    registry = load_provider_registry()
    first = _agent()
    expected = first.act(_request()).metadata["provider_receipt"]["estimated_cost"]
    assert expected["status"] == "ok" and expected["cost_usd"] > 0
    key = ("openai", "gpt-5-mini")
    snapshots = [
        first.capabilities, registry.models[key], registry.get(*key), registry.resolve(*key),
        next(row for row in registry.list_models(provider="openai") if row.model == key[1]),
    ]
    for record in snapshots:
        record.pricing.clear()
        record.modalities["input"].clear()
    other = _agent("SECOND_ACCOUNT")
    assert other.capabilities.modalities["input"]
    assert other.act(_request()).metadata["provider_receipt"]["estimated_cost"] == expected
    with pytest.raises(TypeError):
        registry.models[key] = snapshots[0]
    with pytest.raises(TypeError):
        registry.organizations["openai"] = "changed"
    refreshed = reload_provider_registry()
    assert refreshed is load_provider_registry() and refreshed is not registry
    assert refreshed.resolve(*key).pricing == other.capabilities.pricing


def test_planning_uses_one_immutable_catalogue_per_snapshot(monkeypatch):
    def catalogue(name):
        models = {}
        for label, enabled in [(name, True), ("disabled", False), ("another", True)]:
            row = ModelCapabilities(
                provider="openai", model=label,
                capability_flags={"official_eval": {"enabled": enabled}},
            )
            models[(row.provider, row.model)] = row
        return ProviderRegistry(models, {})

    original = catalogue("first")
    current = original
    loads = []

    def load():
        loads.append(current)
        return current

    def plan():
        return official_plan(
            suite="public-smoke", providers=["openai"], arenas=["tic-tac-toe"],
        )

    monkeypatch.setattr("eslams.planning.load_provider_registry", load)
    rows = original.list_models()
    expected = sha256_json([row.to_dict() for row in rows])
    rows[0].capability_flags.clear()
    first = plan()
    assert len(loads) == 1
    assert first["selected_models"] == ["openai:another", "openai:first"]
    assert first["registry_hash"] == expected
    snapshot = original.plan_inputs
    with pytest.raises(AttributeError):
        original.plan_inputs = None
    assert original.plan_inputs is snapshot
    assert battlefield_plan(
        pairs=["mock:local"], arenas=["tic-tac-toe"],
    )["registry_hash"] == expected

    current = catalogue("second")
    second = plan()
    assert second["selected_models"] == ["openai:another", "openai:second"]
    assert second["registry_hash"] == sha256_json([row.to_dict() for row in current.list_models()])
    assert second["registry_hash"] != expected
    assert original.plan_inputs.registry_hash == expected


def test_duplicate_registration_preserves_original_arena():
    class Alternative(ConnectFourArena):
        pass

    registry = ArenaRegistry()
    registry.register(ConnectFourArena)
    with pytest.raises(ValueError, match="already registered"):
        registry.register(Alternative)
    assert type(registry.create(ConnectFourArena.id)) is ConnectFourArena
