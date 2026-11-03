import json
import sqlite3
from tests.neutral_db import connect as neutral_connect
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from briefing_checkpoints import (
    Checkpoints,
    LeaseLostError,
    input_digest,
    normalize_slot_key,
)
from database import Database


class Clock:
    def __init__(self):
        self.value = datetime(2026, 9, 11, 12, 0, tzinfo=timezone.utc)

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


def claim(store, owner="family-a", slot="2026-09-11T08:00:00-04:00", worker="worker-a",
          manifest=None, pipeline="briefing-v1"):
    result = store.claim(owner, slot, "daily", 1, worker,
                         input_manifest=manifest or {"sources": ["email-1"]},
                         pipeline_version=pipeline)
    assert result.acquired
    return result


def test_saved_payload_survives_reopen_and_load_is_a_deep_copy(store):
    checkpoints, _ = store
    lease = claim(checkpoints)
    payload = {"events": [{"title": "Picture day"}], "page": 2}
    checkpoints.save(lease.build_id, lease.lease_token, "gather", "inputs-a", 1, payload)

    reopened = Checkpoints(str(checkpoints.db_path), enabled=True)
    loaded = reopened.load(lease.build_id, "gather", "inputs-a", 1)
    assert loaded == payload
    loaded["events"][0]["title"] = "changed in memory"
    assert reopened.load(lease.build_id, "gather", "inputs-a", 1) == payload


@pytest.mark.sqlite_only("depends on SQLite's BEGIN IMMEDIATE write lock / a SQLite RAISE(ABORT) trigger and sqlite3.IntegrityError")
def test_failed_checkpoint_update_rolls_back_to_last_complete_payload(store):
    checkpoints, _ = store
    lease = claim(checkpoints)
    checkpoints.save(lease.build_id, lease.lease_token, "writer", "inputs-a", 1,
                     {"subject": "Original"})
    with neutral_connect(checkpoints) as conn:
        conn.execute("""
            CREATE TRIGGER interrupt_checkpoint_update
            BEFORE UPDATE ON briefing_checkpoints
            BEGIN SELECT RAISE(ABORT, 'simulated interruption'); END
        """)

    with pytest.raises(sqlite3.IntegrityError, match="simulated interruption"):
        checkpoints.save(lease.build_id, lease.lease_token, "writer", "inputs-a", 1,
                         {"subject": "Partial replacement"})

    assert checkpoints.load(lease.build_id, "writer", "inputs-a", 1) == {
        "subject": "Original"
    }


def test_corrupt_payload_checksum_is_a_cache_miss(store):
    checkpoints, _ = store
    lease = claim(checkpoints)
    checkpoints.save(lease.build_id, lease.lease_token, "review", "inputs-a", 1,
                     {"approved": True})
    with neutral_connect(checkpoints) as conn:
        conn.execute("UPDATE briefing_checkpoints SET payload = ? WHERE build_id = ?",
                     (json.dumps({"approved": False}), lease.build_id))

    assert checkpoints.load(lease.build_id, "review", "inputs-a", 1) is None


def test_family_and_slot_have_independent_builds(store):
    checkpoints, _ = store
    morning = "2026-09-11T08:00:00-04:00"
    evening = "2026-09-11T19:00:00-04:00"
    family_a = claim(checkpoints, owner="family-a", slot=morning, worker="a")
    family_b = claim(checkpoints, owner="family-b", slot=morning, worker="b")
    next_slot = claim(checkpoints, owner="family-a", slot=evening, worker="c")

    assert len({family_a.build_id, family_b.build_id, next_slot.build_id}) == 3


def test_changed_input_digest_invalidates_a_saved_stage(store):
    checkpoints, _ = store
    lease = claim(checkpoints)
    checkpoints.save(lease.build_id, lease.lease_token, "gather", "manifest-v1", 1,
                     ["email-1"])

    assert checkpoints.load(lease.build_id, "gather", "manifest-v2", 1) is None
    assert checkpoints.load(lease.build_id, "gather", "manifest-v1", 1) == ["email-1"]


def test_build_identity_includes_manifest_and_pipeline_version(store):
    checkpoints, clock = store
    first = claim(checkpoints, manifest={"sources": ["email-1"]})
    clock.advance(31)
    changed_inputs = claim(checkpoints, worker="worker-b",
                           manifest={"sources": ["email-2"]})
    changed_pipeline = claim(checkpoints, worker="worker-c",
                             manifest={"sources": ["email-1"]}, pipeline="briefing-v2")

    assert len({first.build_id, changed_inputs.build_id,
                changed_pipeline.build_id}) == 3
    with neutral_connect(checkpoints) as conn:
        row = conn.execute(
            "SELECT input_manifest, input_digest, pipeline_version "
            "FROM briefing_builds WHERE build_id = ?", (first.build_id,),
        ).fetchone()
    assert json.loads(row[0]) == {"sources": ["email-1"]}
    assert row[1] == input_digest({"sources": ["email-1"]})
    assert row[2] == "briefing-v1"


def test_equivalent_timezone_offsets_claim_the_same_slot(store):
    checkpoints, _ = store
    first = claim(checkpoints, slot="2026-09-11T08:00:00-04:00")
    second = checkpoints.claim(
        "family-a", "2026-09-11T12:00:00+00:00", "daily", 1, "worker-b",
        input_manifest={"sources": ["email-1"]}, pipeline_version="briefing-v1")

    assert normalize_slot_key("2026-09-11T08:00:00-04:00") == "2026-09-11T12:00:00Z"
    assert not second.acquired
    assert second.build_id == first.build_id


def test_competing_claims_across_connections_have_one_winner(store):
    checkpoints, clock = store
    stores = [checkpoints, Checkpoints(str(checkpoints.db_path), enabled=True,
                                      lease_seconds=30, clock=clock)]
    barrier = threading.Barrier(2)

    def contend(index):
        barrier.wait()
        return stores[index].claim("family-a", "2026-09-11T08:00:00-04:00",
                                   "daily", 1, f"worker-{index}")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(contend, (0, 1)))

    assert sum(result.acquired for result in results) == 1
    assert sum(result.busy for result in results) == 1
    assert results[0].build_id == results[1].build_id
    assert [result.lease_token for result in results].count(None) == 1


def test_expired_lease_can_be_taken_over_without_losing_checkpoints(store):
    checkpoints, clock = store
    first = claim(checkpoints)
    checkpoints.save(first.build_id, first.lease_token, "gather", "inputs-a", 1,
                     {"ids": ["email-1"]})
    clock.advance(31)

    second = checkpoints.claim("family-a", "2026-09-11T08:00:00-04:00",
                               "daily", 1, "worker-b",
                               input_manifest={"sources": ["email-1"]},
                               pipeline_version="briefing-v1")

    assert second.acquired
    assert second.build_id == first.build_id
    assert second.lease_token != first.lease_token
    assert checkpoints.load(second.build_id, "gather", "inputs-a", 1) == {
        "ids": ["email-1"]
    }


def test_old_worker_cannot_write_after_lease_takeover(store):
    checkpoints, clock = store
    first = claim(checkpoints)
    clock.advance(31)
    second = checkpoints.claim("family-a", "2026-09-11T08:00:00-04:00",
                               "daily", 1, "worker-b",
                               input_manifest={"sources": ["email-1"]},
                               pipeline_version="briefing-v1")
    assert second.acquired

    with pytest.raises(LeaseLostError):
        checkpoints.save(first.build_id, first.lease_token, "writer", "inputs-a", 1,
                         {"subject": "stale"})
    checkpoints.save(second.build_id, second.lease_token, "writer", "inputs-a", 1,
                     {"subject": "current"})
    assert checkpoints.load(second.build_id, "writer", "inputs-a", 1) == {
        "subject": "current"
    }


def test_renew_extends_a_live_lease_but_cannot_revive_an_expired_one(store):
    checkpoints, clock = store
    first = claim(checkpoints)
    clock.advance(20)
    assert checkpoints.renew(first.build_id, first.lease_token)
    clock.advance(20)
    assert checkpoints.renew(first.build_id, first.lease_token)
    clock.advance(31)
    assert not checkpoints.renew(first.build_id, first.lease_token)


def test_finish_fences_later_writes_and_claims(store):
    checkpoints, _ = store
    lease = claim(checkpoints)
    checkpoints.finish(lease.build_id, lease.lease_token, "completed")

    with pytest.raises(LeaseLostError):
        checkpoints.save(lease.build_id, lease.lease_token, "writer", "inputs-a", 1, {})
    retry = checkpoints.claim("family-a", "2026-09-11T08:00:00-04:00",
                              "daily", 1, "worker-b",
                              input_manifest={"sources": ["email-1"]},
                              pipeline_version="briefing-v1")
    assert not retry.acquired
    assert retry.reason == "terminal"


def test_another_owner_does_not_reuse_the_same_inputs(store):
    checkpoints, _ = store
    manifest = {"sources": ["email-1"]}
    first = claim(checkpoints, owner="family-a", manifest=manifest)
    checkpoints.save(first.build_id, first.lease_token, "gather", "inputs-a", 1,
                     {"events": [{"title": "Only family A"}]})
    second = checkpoints.claim(
        "family-b", "2026-09-11T08:00:00-04:00", "daily", 1, "worker-b",
        input_manifest=manifest, pipeline_version="briefing-v1")
    assert second.acquired
    assert second.build_id != first.build_id
    assert checkpoints.load(second.build_id, "gather", "inputs-a", 1) is None


def test_input_digest_is_canonical_and_full_sha256():
    first = input_digest({"sources": ["b", "a"], "settings": {"mode": "full", "n": 2}})
    reordered_keys = input_digest({"settings": {"n": 2, "mode": "full"},
                                   "sources": ["b", "a"]})
    reordered_sources = input_digest({"sources": ["a", "b"],
                                      "settings": {"mode": "full", "n": 2}})

    assert first == reordered_keys
    assert first != reordered_sources
    assert len(first) == 64


def test_default_off_switch_refuses_claim(tmp_path, monkeypatch):
    monkeypatch.delenv("BRIEFING_CHECKPOINTS_ENABLED", raising=False)
    path = tmp_path / "off.db"
    Database(db_path=str(path))

    result = Checkpoints(str(path)).claim("family-a", "morning", "daily", 1, "worker")

    assert not result.acquired
    assert result.reason == "disabled"


@pytest.mark.sqlite_only("depends on SQLite's BEGIN IMMEDIATE write lock / a SQLite RAISE(ABORT) trigger and sqlite3.IntegrityError")
def test_clock_is_read_after_waiting_for_the_write_lock(store):
    checkpoints, clock = store
    first = claim(checkpoints)
    blocker = neutral_connect(checkpoints)
    blocker.execute("BEGIN IMMEDIATE")
    started = threading.Event()

    class WaitingClock:
        def __call__(self):
            started.set()
            return clock.value

    contender = Checkpoints(str(checkpoints.db_path), enabled=True,
                            lease_seconds=30, clock=WaitingClock())
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            contender.claim, "family-a", "2026-09-11T08:00:00-04:00",
            "daily", 1, "worker-b",
            input_manifest={"sources": ["email-1"]},
            pipeline_version="briefing-v1")
        assert not started.wait(0.05), "clock was captured before the database lock"
        clock.advance(31)
        blocker.commit()
        blocker.close()
        result = future.result(timeout=2)

    assert result.acquired
    assert result.build_id == first.build_id


@pytest.mark.sqlite_only("depends on SQLite's BEGIN IMMEDIATE write lock / a SQLite RAISE(ABORT) trigger and sqlite3.IntegrityError")
def test_save_waiting_on_a_lock_cannot_write_after_lease_expiry(store):
    checkpoints, clock = store
    lease = claim(checkpoints)
    blocker = neutral_connect(checkpoints)
    blocker.execute("BEGIN IMMEDIATE")
    clock_read = threading.Event()

    class WaitingClock:
        def __call__(self):
            clock_read.set()
            return clock.value

    writer = Checkpoints(str(checkpoints.db_path), enabled=True,
                         lease_seconds=30, clock=WaitingClock())
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(
            writer.save, lease.build_id, lease.lease_token, "writer",
            "inputs-a", 1, {"subject": "too late"})
        assert not clock_read.wait(0.05)
        clock.advance(31)
        blocker.commit()
        blocker.close()
        with pytest.raises(LeaseLostError):
            future.result(timeout=2)

    assert checkpoints.load(lease.build_id, "writer", "inputs-a", 1) is None


def test_foreign_key_cascade_removes_checkpoints_with_the_build(store):
    checkpoints, _ = store
    lease = claim(checkpoints)
    checkpoints.save(lease.build_id, lease.lease_token, "gather", "inputs-a", 1,
                     {"private": "mail body"})

    with checkpoints._connect() as conn:
        conn.execute("DELETE FROM briefing_builds WHERE build_id = ?", (lease.build_id,))
    with neutral_connect(checkpoints) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM briefing_checkpoints WHERE build_id = ?",
            (lease.build_id,),
        ).fetchone()[0]
    assert count == 0


def test_migration_0046_statements_execute_on_sqlite(tmp_path):
    sql_path = (Path(__file__).parents[1] / "migrations" / "sql" /
                "0046_briefing_checkpoints.sql")
    sql = "".join(line.split("--", 1)[0] + "\n"
                  for line in sql_path.read_text().splitlines())
    statements = [statement.strip() for statement in sql.split(";")
                  if statement.strip()]
    conn = sqlite3.connect(tmp_path / "migration.db")
    try:
        conn.execute("CREATE TABLE digest_jobs (id TEXT PRIMARY KEY)")
        for statement in statements:
            conn.execute(statement)
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(digest_jobs)").fetchall()
        }
    finally:
        conn.close()

    assert {"checkpoint_build_id", "checkpoint_lease_token"} <= columns
