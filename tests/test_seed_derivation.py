"""Interoperability with standard library seed primitives, using synthetic inputs."""

import hashlib
import hmac
import json

import pytest

from eslams.arena import registry
from eslams.contracts.security import SeedDerivationError, derive_seed

FIXTURE_KEY = "unit-fixture-" * 3


def encode(fields):
    return json.dumps(fields, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


@pytest.mark.parametrize("seed", [23, "23", "seed:春", -91, 0])
@pytest.mark.parametrize("production", [False, True])
def test_v2_standard_library_interoperability(seed, production):
    namespace = "scheduled:fixtures"
    options = {
        "namespace": namespace,
        "public_seed": seed,
        "secret": FIXTURE_KEY if production else None,
        "production": production,
        "allow_development_fallback": not production,
    }
    result = derive_seed(**options)
    mode = "secret_hmac_sha256" if production else "development_public_fallback"
    fields = ["eslams-seed/v2", mode, namespace, seed]
    message = encode(fields)
    if production:
        expected = hmac.new(FIXTURE_KEY.encode(), message, hashlib.sha256).hexdigest()
    else:
        expected = hashlib.sha256(message).hexdigest()
    commitment = hashlib.sha256(encode(["commitment", *fields, expected])).hexdigest()
    assert result.to_dict() == {
        "seed": int(expected, 16),
        "mode": mode,
        "commitment": "sha256:" + commitment,
        "derivation_version": "eslams-seed/v2",
    }
    assert result == derive_seed(**options)
    assert 0 <= result.seed < 2**256


def test_recorded_full_width_seed_runs_again():
    derived = derive_seed(namespace="fixture", public_seed=78, secret=FIXTURE_KEY, production=True)
    assert derived.seed.bit_length() > 128
    stored = json.loads(json.dumps(derived.to_dict()))
    arena = registry.create("hearts")
    original = arena.initial_state(derived.seed)
    assert original.metadata["seed"] == stored["seed"]
    assert arena.initial_state(stored["seed"]).to_dict() == original.to_dict()


@pytest.mark.parametrize(
    "overrides",
    [
        {"namespace": " "},
        {"namespace": None},
        {"public_seed": False},
        {"public_seed": 1.5},
        {"secret": None},
        {"secret": ""},
        {"secret": "sample"},
        {"secret": " " + FIXTURE_KEY},
        {"production": False, "secret": ""},
        {"production": False, "secret": None, "allow_development_fallback": False},
        {"production": 0},
        {"allow_development_fallback": "false"},
    ],
)
def test_derivation_rejects_invalid_policy_or_inputs(overrides):
    options = {
        "namespace": "local",
        "public_seed": 1,
        "secret": FIXTURE_KEY,
        "production": True,
        "allow_development_fallback": True,
    }
    with pytest.raises(SeedDerivationError):
        derive_seed(**{**options, **overrides})
