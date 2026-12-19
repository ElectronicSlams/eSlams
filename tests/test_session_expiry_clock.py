from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from eslams import arena_transport as transport


def test_expiry_clock_tracks_both_elapsed_and_observed_time():
    clock = transport._SessionExpiryClock()
    origin = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert clock.read(origin, 0) == origin
    assert clock.read(origin, 2_000_000_000) == origin + timedelta(seconds=2)
    later = origin + timedelta(seconds=5)
    assert clock.read(later, 3_000_000_000) == later
    assert clock.read(origin + timedelta(seconds=4), 4_000_000_000) == later
    clock.after_fork()
    assert clock.read(later, 6_000_000_000) == origin + timedelta(seconds=6)


def test_independent_callers_observe_a_common_expiry_floor():
    clock = transport._SessionExpiryClock()
    base = datetime.now(timezone.utc)
    clock.read(base, 0)
    samples = [base + timedelta(seconds=i) for i in range(16)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        observed = list(pool.map(lambda sample: clock.read(sample, 0), samples))
    assert all(actual >= sample for actual, sample in zip(observed, samples, strict=True))
    assert clock.read(base, 0) == max(samples)


@pytest.mark.usefixtures("arena_session_env")
def test_signed_session_uses_the_worker_clock_for_age(monkeypatch):
    players = {seat: {"kind": "human"} for seat in ("player_1", "player_2")}
    started = transport.start_session("tic-tac-toe", None, 4, players)
    envelope = started["session_state"]
    monkeypatch.setenv(transport.SESSION_MAX_AGE_ENV, "30")
    clock = transport._SessionExpiryClock()
    monkeypatch.setattr(transport, "_expiry_clock", clock)
    assert transport.deserialize_session_state(envelope).turn == 0
    clock.read(datetime.now(timezone.utc) + timedelta(seconds=31), 0)
    with pytest.raises(transport.SessionStateEnvelopeError) as caught:
        transport.deserialize_session_state(envelope)
    assert caught.value.diagnostics["signature_status"] == "timestamp_expired"
