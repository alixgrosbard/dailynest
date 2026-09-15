from datetime import datetime, timedelta, timezone
import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
import threading

import pytest

from briefing_checkpoints import (
    CheckpointContext,
    Checkpoints,
    FrozenCheckpointError,
    LeaseLostError,
    input_digest,
)
from database import Database


class Clock:
    def __init__(self):
        self.value = datetime(2026, 9, 15, 12, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += timedelta(seconds=seconds)


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "checkpoints.db"
    Database(db_path=str(path))
    clock = Clock()
    return Checkpoints(str(path), enabled=True, lease_seconds=30, clock=clock), clock


def test_freeze_reuses_original_payloads_after_reopen(store):
    checkpoints, clock = store
    lease = checkpoints.claim(
        "family-a", "2026-09-15T08:00:00Z", "daily", 1, "worker-a",
        input_manifest={"source_ids": ["mail-a"]}, pipeline_version="memory-test",
    )
    first = checkpoints.freeze_many(lease.build_id, lease.lease_token, [
        ("memory-response", "input-a", 1, {"approved": "original"}),
        ("memory-bindings", "input-a", 1, {"ctx1": "server-id-original"}),
    ])
    reopened = Checkpoints(str(checkpoints.db_path), enabled=True, clock=clock)
    second = reopened.freeze_many(lease.build_id, lease.lease_token, [
        ("memory-response", "input-a", 1, {"approved": "retry"}),
        ("memory-bindings", "input-a", 1, {"ctx1": "server-id-new"}),
    ])

    assert first == second == [
        {"approved": "original"}, {"ctx1": "server-id-original"},
    ]
    second[1]["ctx1"] = "local-mutation"
    assert checkpoints.load(lease.build_id, "memory-bindings", "input-a", 1) == {
        "ctx1": "server-id-original"
    }


def _claim(checkpoints, owner="family-a", worker="worker-a"):
    result = checkpoints.claim(
        owner, "2026-09-15T08:00:00Z", "daily", 1, worker,
        input_manifest={"source_ids": ["mail-a"]}, pipeline_version="memory-test",
    )
    assert result.acquired
    return result


def test_context_freeze_uses_exact_input_digests_and_returns_canonical_values(store):
    checkpoints, _ = store
    lease = _claim(checkpoints)
    context = CheckpointContext(checkpoints, lease.build_id, lease.lease_token)
    inputs = {"source_ids": ["mail-a"], "page": 1}

    values = context.freeze_many([
        ("memory-response", inputs, {"items": ("one", "two")}, 2),
    ])

    assert values == [{"items": ["one", "two"]}]
    with sqlite3.connect(checkpoints.db_path) as conn:
        row = conn.execute(
            "SELECT input_digest, schema_version FROM briefing_checkpoints "
            "WHERE build_id = ? AND stage_key = ?",
            (lease.build_id, "memory-response"),
        ).fetchone()
    assert row == (input_digest(inputs), 2)


@pytest.mark.parametrize(
    "entries",
    [
        [],
        [("", "digest", 1, {})],
        [("stage", "", 1, {})],
        [("stage", "digest", True, {})],
        [("stage", "digest", 0, {})],
        [("stage", "digest", 1, {"bad": float("nan")})],
        [("stage", "digest", 1, {}), ("stage", "other", 1, {})],
    ],
)
def test_freeze_rejects_invalid_bundle_before_writing(store, entries):
    checkpoints, _ = store
    lease = _claim(checkpoints)

    with pytest.raises(FrozenCheckpointError):
        checkpoints.freeze_many(lease.build_id, lease.lease_token, entries)

    with sqlite3.connect(checkpoints.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_checkpoints WHERE build_id = ?",
            (lease.build_id,),
        ).fetchone()[0] == 0


def test_freeze_rejects_changed_digest_or_schema_without_writing(store):
    checkpoints, _ = store
    lease = _claim(checkpoints)
    checkpoints.freeze_many(lease.build_id, lease.lease_token, [
        ("response", "digest-a", 1, {"value": "saved"}),
    ])

    with pytest.raises(FrozenCheckpointError):
        checkpoints.freeze_many(lease.build_id, lease.lease_token, [
            ("response", "digest-b", 1, {"value": "candidate"}),
        ])
    with pytest.raises(FrozenCheckpointError):
        checkpoints.freeze_many(lease.build_id, lease.lease_token, [
            ("response", "digest-a", 2, {"value": "candidate"}),
        ])
    assert checkpoints.load(lease.build_id, "response", "digest-a", 1) == {
        "value": "saved"
    }


def test_freeze_rejects_partial_bundle_without_adding_missing_stage(store):
    checkpoints, _ = store
    lease = _claim(checkpoints)
    checkpoints.save(lease.build_id, lease.lease_token, "response", "digest-a", 1,
                     {"value": "saved"})

    with pytest.raises(FrozenCheckpointError):
        checkpoints.freeze_many(lease.build_id, lease.lease_token, [
            ("response", "digest-a", 1, {"value": "candidate"}),
            ("bindings", "digest-a", 1, {"ctx": "new"}),
        ])

    assert checkpoints.load(lease.build_id, "bindings", "digest-a", 1) is None


def test_freeze_rejects_duplicate_persisted_stage_identities(store):
    checkpoints, _ = store
    lease = _claim(checkpoints)
    checkpoints.save(lease.build_id, lease.lease_token, "response", "digest-a", 1,
                     {"value": "one"})
    checkpoints.save(lease.build_id, lease.lease_token, "response", "digest-b", 1,
                     {"value": "two"})

    with pytest.raises(FrozenCheckpointError):
        checkpoints.freeze_many(lease.build_id, lease.lease_token, [
            ("response", "digest-a", 1, {"value": "candidate"}),
        ])


@pytest.mark.parametrize("kind", ["checksum", "json"])
def test_freeze_rejects_corrupt_saved_payload(store, kind):
    checkpoints, _ = store
    lease = _claim(checkpoints)
    checkpoints.freeze_many(lease.build_id, lease.lease_token, [
        ("response", "digest-a", 1, {"value": "saved"}),
    ])
    with sqlite3.connect(checkpoints.db_path) as conn:
        if kind == "checksum":
            conn.execute(
                "UPDATE briefing_checkpoints SET checksum = ? WHERE build_id = ?",
                ("wrong", lease.build_id),
            )
        else:
            bad_payload = "not-json"
            conn.execute(
                "UPDATE briefing_checkpoints SET payload = ?, checksum = ? "
                "WHERE build_id = ?",
                (bad_payload,
                 hashlib.sha256(bad_payload.encode("utf-8")).hexdigest(),
                 lease.build_id),
            )

    with pytest.raises(FrozenCheckpointError):
        checkpoints.freeze_many(lease.build_id, lease.lease_token, [
            ("response", "digest-a", 1, {"value": "retry"}),
        ])


def test_freeze_rolls_back_all_inserts_when_second_insert_fails(store):
    checkpoints, _ = store
    lease = _claim(checkpoints)
    with sqlite3.connect(checkpoints.db_path) as conn:
        conn.execute("""
            CREATE TRIGGER interrupt_frozen_checkpoint
            BEFORE INSERT ON briefing_checkpoints
            WHEN NEW.stage_key = 'second'
            BEGIN SELECT RAISE(ABORT, 'simulated interruption'); END
        """)

    with pytest.raises(sqlite3.IntegrityError, match="simulated interruption"):
        checkpoints.freeze_many(lease.build_id, lease.lease_token, [
            ("first", "digest-a", 1, {"value": "one"}),
            ("second", "digest-a", 1, {"value": "two"}),
        ])

    with sqlite3.connect(checkpoints.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_checkpoints WHERE build_id = ?",
            (lease.build_id,),
        ).fetchone()[0] == 0


def test_freeze_scopes_bundles_to_independent_builds(store):
    checkpoints, _ = store
    first = _claim(checkpoints, owner="family-a", worker="worker-a")
    second = _claim(checkpoints, owner="family-b", worker="worker-b")

    assert checkpoints.freeze_many(first.build_id, first.lease_token, [
        ("response", "digest", 1, {"owner": "a"}),
    ]) == [{"owner": "a"}]
    assert checkpoints.freeze_many(second.build_id, second.lease_token, [
        ("response", "digest", 1, {"owner": "b"}),
    ]) == [{"owner": "b"}]


def test_ordinary_save_can_still_overwrite_after_freeze(store):
    checkpoints, _ = store
    lease = _claim(checkpoints)
    checkpoints.freeze_many(lease.build_id, lease.lease_token, [
        ("response", "digest", 1, {"value": "frozen"}),
    ])

    checkpoints.save(lease.build_id, lease.lease_token, "response", "digest", 1,
                     {"value": "ordinary-save"})

    assert checkpoints.load(lease.build_id, "response", "digest", 1) == {
        "value": "ordinary-save"
    }


def test_freeze_rejects_stale_lease_on_first_write(store):
    checkpoints, clock = store
    lease = _claim(checkpoints)
    clock.advance(31)

    with pytest.raises(LeaseLostError):
        checkpoints.freeze_many(lease.build_id, lease.lease_token, [
            ("response", "digest", 1, {"value": "stale"}),
        ])


def test_freeze_rejects_replaced_lease_on_first_write(store):
    checkpoints, clock = store
    old = _claim(checkpoints, worker="worker-a")
    clock.advance(31)
    current = _claim(checkpoints, worker="worker-b")

    with pytest.raises(LeaseLostError):
        checkpoints.freeze_many(old.build_id, old.lease_token, [
            ("response", "digest", 1, {"value": "old"}),
        ])
    assert checkpoints.freeze_many(current.build_id, current.lease_token, [
        ("response", "digest", 1, {"value": "current"}),
    ]) == [{"value": "current"}]


def test_freeze_rejects_replaced_lease_on_reuse(store):
    checkpoints, clock = store
    old = _claim(checkpoints, worker="worker-a")
    checkpoints.freeze_many(old.build_id, old.lease_token, [
        ("response", "digest", 1, {"value": "original"}),
    ])
    clock.advance(31)
    current = _claim(checkpoints, worker="worker-b")

    with pytest.raises(LeaseLostError):
        checkpoints.freeze_many(old.build_id, old.lease_token, [
            ("response", "digest", 1, {"value": "retry"}),
        ])
    assert checkpoints.freeze_many(current.build_id, current.lease_token, [
        ("response", "digest", 1, {"value": "new-owner-candidate"}),
    ]) == [{"value": "original"}]


def test_freeze_rejects_terminal_lease_on_first_write(store):
    checkpoints, _ = store
    lease = _claim(checkpoints)
    checkpoints.finish(lease.build_id, lease.lease_token, "completed")

    with pytest.raises(LeaseLostError):
        checkpoints.freeze_many(lease.build_id, lease.lease_token, [
            ("response", "digest", 1, {"value": "too-late"}),
        ])


def test_freeze_rejects_expired_lease_on_reuse(store):
    checkpoints, clock = store
    lease = _claim(checkpoints)
    checkpoints.freeze_many(lease.build_id, lease.lease_token, [
        ("response", "digest", 1, {"value": "saved"}),
    ])
    clock.advance(31)

    with pytest.raises(LeaseLostError):
        checkpoints.freeze_many(lease.build_id, lease.lease_token, [
            ("response", "digest", 1, {"value": "retry"}),
        ])


def test_freeze_rejects_terminal_lease_on_reuse(store):
    checkpoints, _ = store
    lease = _claim(checkpoints)
    checkpoints.freeze_many(lease.build_id, lease.lease_token, [
        ("response", "digest", 1, {"value": "saved"}),
    ])
    checkpoints.finish(lease.build_id, lease.lease_token, "completed")

    with pytest.raises(LeaseLostError):
        checkpoints.freeze_many(lease.build_id, lease.lease_token, [
            ("response", "digest", 1, {"value": "retry"}),
        ])


def test_competing_same_lease_freezes_return_one_untorn_bundle(tmp_path):
    path = tmp_path / "concurrent.db"
    Database(db_path=str(path))
    entered = threading.Event()
    release = threading.Event()
    clock = Clock()

    class HoldingClock:
        def __call__(self):
            entered.set()
            assert release.wait(2)
            return clock.value

    class BeginSignalConnection:
        def __init__(self, connection, event):
            self.connection = connection
            self.event = event

        def execute(self, sql, *parameters):
            if sql == "BEGIN IMMEDIATE":
                self.event.set()
            return self.connection.execute(sql, *parameters)

        def __getattr__(self, name):
            return getattr(self.connection, name)

    first_store = Checkpoints(str(path), enabled=True, lease_seconds=30, clock=clock)
    lease = _claim(first_store)
    first_store._clock = HoldingClock()
    second_store = Checkpoints(str(path), enabled=True, lease_seconds=30, clock=clock)
    second_begin = threading.Event()
    second_connect = second_store._connect
    second_store._connect = lambda: BeginSignalConnection(
        second_connect(), second_begin)

    def freeze(store, values):
        return store.freeze_many(lease.build_id, lease.lease_token, [
            ("response", "digest", 1, {"value": values[0]}),
            ("bindings", "digest", 1, {"value": values[1]}),
        ])

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_future = pool.submit(freeze, first_store, ("first-response", "first-binding"))
        assert entered.wait(2)
        second_future = pool.submit(freeze, second_store, ("second-response", "second-binding"))
        assert second_begin.wait(2)
        release.set()
        first = first_future.result(timeout=3)
        second = second_future.result(timeout=3)

    assert first == second == [
        {"value": "first-response"}, {"value": "first-binding"},
    ]


def test_lock_waiter_checks_lease_after_lock_and_writes_nothing(store):
    checkpoints, clock = store
    lease = _claim(checkpoints)
    blocker = sqlite3.connect(checkpoints.db_path)
    blocker.execute("BEGIN IMMEDIATE")
    begin_attempt = threading.Event()

    class WaitingClock:
        def __call__(self):
            return clock.value

    waiter = Checkpoints(str(checkpoints.db_path), enabled=True, lease_seconds=30,
                         clock=WaitingClock())
    waiter_connect = waiter._connect

    class BeginSignalConnection:
        def __init__(self, connection):
            self.connection = connection

        def execute(self, sql, *parameters):
            if sql == "BEGIN IMMEDIATE":
                begin_attempt.set()
            return self.connection.execute(sql, *parameters)

        def __getattr__(self, name):
            return getattr(self.connection, name)

    waiter._connect = lambda: BeginSignalConnection(waiter_connect())
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            waiter.freeze_many, lease.build_id, lease.lease_token,
            [("response", "digest", 1, {"value": "too-late"})],
        )
        assert begin_attempt.wait(2)
        clock.advance(31)
        blocker.commit()
        blocker.close()
        with pytest.raises(LeaseLostError):
            future.result(timeout=3)

    assert checkpoints.load(lease.build_id, "response", "digest", 1) is None
