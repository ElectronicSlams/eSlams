import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest

from eslams.nonce_store import MemoryNonceStore, NonceStoreError, SQLiteNonceStore, claim_in_mapping


@pytest.mark.parametrize("backend", ["mapping", "memory", "sqlite"])
def test_bounded_admission_remembers_retirement_and_preserves_live_capacity(tmp_path, backend):
    entries = {}
    memory = MemoryNonceStore(max_entries=2)
    path = tmp_path / "claims.sqlite"

    def admit(label, start, end):
        if backend == "mapping":
            return claim_in_mapping(entries, label, now=start, expires_at=end, max_entries=2)
        store = memory if backend == "memory" else SQLiteNonceStore(path, max_entries=2)
        return store.claim(label, now=start, expires_at=end)

    def snapshot():
        if backend == "mapping":
            return dict(entries)
        if backend == "memory":
            return dict(memory._entries)
        with closing(sqlite3.connect(path)) as db:
            return dict(db.execute("SELECT nonce, expires_at FROM runner_nonces"))

    assert admit("first", 10, 20)
    assert admit("second", 12, 30)
    with pytest.raises(NonceStoreError, match="capacity"):
        admit("full", 20, 40)
    assert admit("third", 21, 40)
    assert snapshot() == {"": 20, "second": 30, "third": 40}
    assert admit("fourth", 32, 50)
    assert snapshot() == {"": 30, "third": 40, "fourth": 50}
    assert admit("fifth", 51, 60)
    assert snapshot() == {"": 50, "fifth": 60}
    assert admit("sixth", 52, 65)
    assert len(snapshot()) == 3


def test_retired_expiries_are_outside_the_admission_window():
    # Test a pre-existing policy boundary with distinct synthetic identifiers.
    entries = {"": 40.0}
    for label, end in (("earlier", 39), ("boundary", 40)):
        assert not claim_in_mapping(entries, label, now=38, expires_at=end, max_entries=2)
    assert entries == {"": 40.0}
    assert claim_in_mapping(entries, "later", now=38, expires_at=41, max_entries=2)


def test_independent_workers_retain_one_retirement_record(tmp_path):
    file = tmp_path / "workers.sqlite"
    store = SQLiteNonceStore(file, max_entries=8)
    for index in range(8):
        assert store.claim(f"initial-{index}", now=10, expires_at=20 + index)

    def admit(index):
        peer = SQLiteNonceStore(file, max_entries=8)
        return peer.claim(f"worker-{index}", now=30, expires_at=50)

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(pool.map(admit, range(8)))
    with closing(sqlite3.connect(file)) as db:
        entries = dict(db.execute("SELECT nonce, expires_at FROM runner_nonces"))
        assert entries.pop("") == 27
        assert set(entries) == {f"worker-{n}" for n in range(8)}


def test_reduced_capacity_does_not_remove_active_records(tmp_path):
    path = tmp_path / "reduced.sqlite"
    large = SQLiteNonceStore(path, max_entries=2)
    assert large.claim("early", now=10, expires_at=20)
    assert large.claim("late", now=11, expires_at=50)
    small = SQLiteNonceStore(path, max_entries=1)
    with pytest.raises(NonceStoreError, match="capacity"):
        small.claim("new", now=30, expires_at=40)
    with closing(sqlite3.connect(path)) as db:
        assert dict(db.execute("SELECT nonce, expires_at FROM runner_nonces")) == {
            "early": 20, "late": 50,
        }


def test_caller_owned_cache_accepts_distinct_fresh_requests():
    from datetime import datetime, timezone

    from eslams.contracts.security import (
        RunnerAuthConfig,
        sign_runner_request,
        verify_signed_runner_request,
    )

    fixture = "offline-request-test-fixture-only-" * 2
    config = RunnerAuthConfig("signed", {"sample": fixture}, 30)
    entries = {}
    for i in range(3):
        now = 1_700_000_000 + i
        label = f"example-{i}"
        signature = sign_runner_request(
            secret=fixture, method="GET", path="/runner/session/ping", body={},
            timestamp=datetime.fromtimestamp(now, timezone.utc).isoformat(),
            key_id="sample", request_id=label, nonce=label,
        )
        verify_signed_runner_request(
            config=config, method="GET", path="/runner/session/ping", body={},
            signature_payload=signature, seen_nonces=entries, now=now,
        )
        assert entries[label] == now + 30
