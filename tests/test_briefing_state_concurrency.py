import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from tests.test_briefing_memory_event_bridge import (
    NEW_QUOTE,
    _apply as apply_memory,
    _new_source,
    _seed_event,
)
from tests.test_briefing_memory_persistence import memory_db


ACCEPTANCE = "2026-09-15 03:00:00+00:00"
OLD_QUOTE = "Practice is September 24 from 6 PM to 8 PM"
INTERMEDIATE_QUOTE = "Practice is September 24 from 6 PM to 8:15 PM"


def _raw_connection(db):
    if hasattr(db, "_get_connection"):
        conn = db._get_connection()
        conn.row_factory = sqlite3.Row
        return conn, conn.close
    conn = db._pool.getconn()
    return conn, lambda: db._pool.putconn(conn)


def _legacy_apply(db, conn, uid, update, source, *, commit=True):
    if hasattr(db, "_get_connection"):
        from briefing_state import apply_state_updates
    else:
        from briefing_state_pg import apply_state_updates
    return apply_state_updates(
        conn, uid, [update], [source], schedule_only=True,
        commit=commit, applied_at=ACCEPTANCE)


def _intermediate_update(snapshot, source):
    return {
        "kind": "event",
        "item_id": "practice",
        "confirmed": True,
        "values": {"end_time": "2026-09-24 20:15:00"},
        "field_quotes": {"end_time": INTERMEDIATE_QUOTE},
        "source_email_ids": [source["gmail_id"]],
        "source_timestamp": source["source_timestamp"],
        "evidence_quote": INTERMEDIATE_QUOTE,
    }


def _intermediate_source():
    return dict(_new_source(), gmail_id="intermediate-mail",
                source_timestamp="2026-09-06 12:00:00",
                body=INTERMEDIATE_QUOTE)


def _new_bridge_source():
    return dict(_new_source(), gmail_id="new-mail", body=NEW_QUOTE)


def _state_row(db, uid):
    conn, release = _raw_connection(db)
    try:
        cur = conn.cursor()
        placeholder = "%s" if hasattr(db, "dsn") else "?"
        cur.execute(
            "SELECT revision, source_email_id, source_timestamp, provenance_json "
            "FROM briefing_item_state WHERE user_id=" + placeholder +
            " AND item_kind='event' AND item_id=" + placeholder,
            (uid, "practice"))
        row = cur.fetchone()
        return row
    finally:
        release()


@pytest.mark.parametrize("operation", ["schedule", "proof"])
def test_legacy_read_then_write_cannot_overwrite_newer_bridge(
        memory_db, monkeypatch, operation):
    """Force each reproduced stale-read race with real backend connections."""
    uid, snapshot = _seed_event(memory_db)
    intermediate = _intermediate_source()
    newer = _new_bridge_source()
    legacy_lock_attempted = Event()
    bridge_write_done = Event()
    bridge_release = Event()
    if operation == "proof":
        conn, release = _raw_connection(memory_db)
        try:
            cur = conn.cursor()
            placeholder = "%s" if hasattr(memory_db, "dsn") else "?"
            cur.execute(
                "SELECT provenance_json FROM briefing_item_state WHERE user_id="
                + placeholder + " AND item_kind='event' AND item_id="
                + placeholder,
                (uid, "practice"))
            provenance = json.loads(cur.fetchone()[0])
            provenance["schedule_fields"].pop("start_time")
            cur.execute(
                "UPDATE briefing_item_state SET provenance_json=" + placeholder
                + " WHERE user_id=" + placeholder
                + " AND item_kind='event' AND item_id=" + placeholder,
                (json.dumps(provenance), uid, "practice"))
            conn.commit()
        finally:
            release()

    state_module = (
        __import__("briefing_state_pg")
        if hasattr(memory_db, "dsn") else __import__("briefing_state")
    )
    original_conflict = state_module._parent_date_conflict
    original_supports = state_module._quote_supports_schedule_value
    original_locked_target = getattr(state_module, "_locked_target", None)
    legacy_thread_id = {"value": None}

    def pause_after_read(result):
        if legacy_lock_attempted.is_set():
            return result
        # The old helper has now completed its real read phase. Keep the
        # bridge's uncommitted write held until the old helper is at its first
        # write, so the stale-MVCC overwrite is deterministic on both backends.
        legacy_lock_attempted.set()
        assert bridge_release.wait(10)
        return result

    def paused_conflict(*args, **kwargs):
        result = original_conflict(*args, **kwargs)
        if threading.get_ident() == legacy_thread_id["value"]:
            return pause_after_read(result)
        return result

    def paused_supports(*args, **kwargs):
        result = original_supports(*args, **kwargs)
        if threading.get_ident() == legacy_thread_id["value"]:
            return pause_after_read(result)
        return result

    def observed_locked_target(*args, **kwargs):
        # PostgreSQL's FOR UPDATE is the first locking SQL in the corrected
        # helper. Signal immediately before it, then let the database block
        # until the newer bridge commits.
        if threading.get_ident() == legacy_thread_id["value"]:
            legacy_lock_attempted.set()
        return original_locked_target(*args, **kwargs)

    monkeypatch.setattr(state_module, "_parent_date_conflict", paused_conflict)
    if operation == "proof":
        monkeypatch.setattr(state_module,
                            "_quote_supports_schedule_value", paused_supports)
    if hasattr(memory_db, "dsn") and original_locked_target is not None:
        monkeypatch.setattr(state_module, "_locked_target", observed_locked_target)

    original_state_apply = state_module.apply_state_updates

    def held_state_apply(*args, **kwargs):
        result = original_state_apply(*args, **kwargs)
        if threading.get_ident() != legacy_thread_id["value"]:
            bridge_write_done.set()
            assert bridge_release.wait(10)
        return result

    monkeypatch.setattr(state_module, "apply_state_updates", held_state_apply)

    def run_legacy():
        conn, release = _raw_connection(memory_db)
        try:
            legacy_thread_id["value"] = threading.get_ident()
            if not hasattr(memory_db, "dsn"):
                conn.set_trace_callback(
                    lambda sql: legacy_lock_attempted.set()
                    if sql.upper().startswith("BEGIN IMMEDIATE") else None)
            if operation == "proof":
                return state_module.register_item_source(
                    conn, uid, "event", "practice", {
                        "gmail_id": "old-mail",
                        "source_mailbox_user_id": "mailbox-a",
                        "source_timestamp": "2026-09-04 12:00:00",
                        "body": OLD_QUOTE,
                        "_schedule_field_evidence": {
                            "start_time": OLD_QUOTE,
                            "end_time": OLD_QUOTE,
                        },
                    })
            return _legacy_apply(
                memory_db, conn, uid,
                _intermediate_update(snapshot, intermediate), intermediate)
        finally:
            release()

    with ThreadPoolExecutor(max_workers=2) as pool:
        bridge_future = pool.submit(
            apply_memory, memory_db, uid, snapshot,
            {
                "memory_ref": snapshot["facts"][0]["memory_ref"],
                "item_id": "practice", "kind": "event",
                "revision": snapshot["facts"][0]["revision"],
                "action": "update", "reason": "new schedule confirmed",
                "values": {"end_time": "2026-09-24 20:30:00"},
                "source_email_id": newer["gmail_id"],
                "source_mailbox_user_id": newer["source_mailbox_user_id"],
                "source_timestamp": newer["source_timestamp"],
                "evidence_quote": NEW_QUOTE,
                "field_quotes": {"end_time": NEW_QUOTE},
            },
            [newer], "legacy-race")
        assert bridge_write_done.wait(10)
        legacy_future = pool.submit(run_legacy)
        assert legacy_lock_attempted.wait(10)
        bridge_release.set()
        legacy_result = legacy_future.result(timeout=10)
        bridge_result = bridge_future.result(timeout=10)

    # The newer bridge owns the write first in this interleaving. The fixed
    # legacy path therefore rereads revision 1 and rejects its old proposal.
    # The unfixed path reads revision 0 and accepts after the bridge commits.
    if operation == "schedule":
        assert not legacy_result["accepted"]
        assert bridge_result["applied"]
    else:
        # Source registration does not advance state revision. Once its
        # target lock is released, the newer bridge may apply normally.
        assert legacy_result is True
        assert bridge_result["applied"]
    state = _state_row(memory_db, uid)
    assert int(state[0]) == 1
    if operation == "schedule":
        assert memory_db.get_pending_event("practice")["end_time"] == \
            "2026-09-24 20:30:00"
    else:
        proof = json.loads(state[3])["schedule_fields"]["end_time"]
        assert proof["value"] == "2026-09-24 20:30:00"
        assert proof["source_email_id"] == "new-mail"


def _original_source_registration(state_module, conn, uid):
    return state_module.register_item_source(
        conn, uid, "event", "practice", {
            "gmail_id": "old-mail",
            "source_mailbox_user_id": "mailbox-a",
            "source_timestamp": "2026-09-04 12:00:00",
            "body": OLD_QUOTE,
            "_schedule_field_evidence": {
                "start_time": OLD_QUOTE,
                "end_time": OLD_QUOTE,
            },
        })


@pytest.mark.parametrize("operation", ["schedule", "proof"])
def test_legacy_then_newer_serial_order_preserves_newer_state(memory_db,
                                                               operation):
    """The legacy operation may commit first; the bridge then sees revision 1."""
    uid, snapshot = _seed_event(memory_db)
    newer = _new_bridge_source()
    if operation == "proof":
        conn, release = _raw_connection(memory_db)
        try:
            cur = conn.cursor()
            placeholder = "%s" if hasattr(memory_db, "dsn") else "?"
            cur.execute(
                "SELECT provenance_json FROM briefing_item_state "
                "WHERE user_id=" + placeholder + " AND item_kind='event' "
                "AND item_id=" + placeholder, (uid, "practice"))
            provenance = json.loads(cur.fetchone()[0])
            provenance["schedule_fields"].pop("start_time")
            cur.execute(
                "UPDATE briefing_item_state SET provenance_json=" + placeholder +
                " WHERE user_id=" + placeholder + " AND item_kind='event' "
                "AND item_id=" + placeholder,
                (json.dumps(provenance), uid, "practice"))
            conn.commit()
        finally:
            release()
    if hasattr(memory_db, "dsn"):
        import briefing_state_pg as state_module
    else:
        import briefing_state as state_module
    conn, release = _raw_connection(memory_db)
    try:
        if operation == "proof":
            legacy_result = _original_source_registration(state_module, conn, uid)
        else:
            legacy_result = _legacy_apply(
                memory_db, conn, uid,
                _intermediate_update(snapshot, _intermediate_source()),
                _intermediate_source())
    finally:
        release()

    bridge_result = apply_memory(
        memory_db, uid, snapshot,
        {
            "memory_ref": snapshot["facts"][0]["memory_ref"],
            "item_id": "practice", "kind": "event",
            "revision": snapshot["facts"][0]["revision"],
            "action": "update", "reason": "new schedule confirmed",
            "values": {"end_time": "2026-09-24 20:30:00"},
            "source_email_id": newer["gmail_id"],
            "source_mailbox_user_id": newer["source_mailbox_user_id"],
            "source_timestamp": newer["source_timestamp"],
            "evidence_quote": NEW_QUOTE,
            "field_quotes": {"end_time": NEW_QUOTE},
        },
        [newer], "legacy-order")
    if operation == "schedule":
        assert legacy_result["accepted"]
        assert not bridge_result["applied"]
        assert bridge_result["rejected"][0]["reason"] == "stale_revision"
        assert memory_db.get_pending_event("practice")["end_time"] == \
            "2026-09-24 20:15:00"
    else:
        assert legacy_result is True
        assert bridge_result["applied"]
    state = _state_row(memory_db, uid)
    if operation == "proof":
        proof = json.loads(state[3])["schedule_fields"]["end_time"]
        assert proof["value"] == "2026-09-24 20:30:00"
        assert proof["source_email_id"] == "new-mail"


@pytest.mark.parametrize("operation", ["schedule", "proof"])
def test_newer_bridge_then_legacy_cannot_overwrite_fresh_state(memory_db,
                                                                operation):
    """The reverse serial order keeps the newer bridge result authoritative."""
    uid, snapshot = _seed_event(memory_db)
    newer = _new_bridge_source()
    if operation == "proof":
        conn, release = _raw_connection(memory_db)
        try:
            cur = conn.cursor()
            placeholder = "%s" if hasattr(memory_db, "dsn") else "?"
            cur.execute(
                "SELECT provenance_json FROM briefing_item_state "
                "WHERE user_id=" + placeholder + " AND item_kind='event' "
                "AND item_id=" + placeholder, (uid, "practice"))
            provenance = json.loads(cur.fetchone()[0])
            provenance["schedule_fields"].pop("start_time")
            cur.execute(
                "UPDATE briefing_item_state SET provenance_json=" + placeholder
                + " WHERE user_id=" + placeholder + " AND item_kind='event' "
                "AND item_id=" + placeholder,
                (json.dumps(provenance), uid, "practice"))
            conn.commit()
        finally:
            release()
    bridge_result = apply_memory(
        memory_db, uid, snapshot,
        {
            "memory_ref": snapshot["facts"][0]["memory_ref"],
            "item_id": "practice", "kind": "event",
            "revision": snapshot["facts"][0]["revision"],
            "action": "update", "reason": "new schedule confirmed",
            "values": {"end_time": "2026-09-24 20:30:00"},
            "source_email_id": newer["gmail_id"],
            "source_mailbox_user_id": newer["source_mailbox_user_id"],
            "source_timestamp": newer["source_timestamp"],
            "evidence_quote": NEW_QUOTE,
            "field_quotes": {"end_time": NEW_QUOTE},
        },
        [newer], "legacy-order")
    assert bridge_result["applied"]
    conn, release = _raw_connection(memory_db)
    try:
        if operation == "proof":
            if hasattr(memory_db, "dsn"):
                import briefing_state_pg as state_module
            else:
                import briefing_state as state_module
            result = _original_source_registration(state_module, conn, uid)
        else:
            result = _legacy_apply(
                memory_db, conn, uid,
                _intermediate_update(snapshot, _intermediate_source()),
                _intermediate_source())
    finally:
        release()
    if operation == "schedule":
        assert not result["accepted"]
    else:
        assert result is True
    state = _state_row(memory_db, uid)
    if operation == "schedule":
        assert memory_db.get_pending_event("practice")["end_time"] == \
            "2026-09-24 20:30:00"
    else:
        proof = json.loads(state[3])["schedule_fields"]["end_time"]
        assert proof["value"] == "2026-09-24 20:30:00"
        assert proof["source_email_id"] == "new-mail"


def test_commit_false_sql_error_stays_with_outer_caller(memory_db):
    uid, snapshot = _seed_event(memory_db)
    conn, release = _raw_connection(memory_db)
    placeholder = "%s" if hasattr(memory_db, "dsn") else "?"
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO pending_events (event_id,user_id,title,start_time) "
            "VALUES (" + ",".join([placeholder] * 4) + ")",
            ("caller-unrelated", uid, "Caller event", "2026-09-30 08:00:00"))
        if hasattr(memory_db, "dsn"):
            from psycopg2 import errors
            cur.execute(
                "CREATE FUNCTION reject_concurrency_schedule_fn() RETURNS trigger "
                "LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION "
                "'state write failed'; END; $$")
            cur.execute(
                "CREATE TRIGGER reject_concurrency_schedule BEFORE INSERT ON "
                "briefing_schedule_changes FOR EACH ROW EXECUTE FUNCTION "
                "reject_concurrency_schedule_fn()")
            expected = errors.RaiseException
        else:
            cur.execute(
                "CREATE TRIGGER reject_concurrency_schedule BEFORE INSERT ON "
                "briefing_schedule_changes BEGIN SELECT RAISE(ABORT, "
                "'state write failed'); END")
            expected = sqlite3.IntegrityError
        with pytest.raises(expected, match="state write failed"):
            _legacy_apply(
                memory_db, conn, uid,
                _intermediate_update(snapshot, _intermediate_source()),
                _intermediate_source(), commit=False)
        if hasattr(memory_db, "dsn"):
            import psycopg2.extensions
            assert conn.get_transaction_status() == \
                psycopg2.extensions.TRANSACTION_STATUS_INERROR
        else:
            assert conn.in_transaction
        # The caller, rather than the helper, decides the outcome.
        conn.rollback()
    finally:
        release()

    assert memory_db.get_pending_event("caller-unrelated") is None
    assert memory_db.get_pending_event("practice")["end_time"] == \
        "2026-09-24 20:00:00"


def test_fresh_commit_false_sql_error_stays_with_caller(memory_db):
    """An idle connection remains in the caller's failed transaction."""
    uid, snapshot = _seed_event(memory_db)
    setup_conn, setup_release = _raw_connection(memory_db)
    try:
        cur = setup_conn.cursor()
        if hasattr(memory_db, "dsn"):
            from psycopg2 import errors
            cur.execute(
                "CREATE FUNCTION reject_fresh_schedule_fn() RETURNS trigger "
                "LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION "
                "'fresh state write failed'; END; $$")
            cur.execute(
                "CREATE TRIGGER reject_fresh_schedule BEFORE INSERT ON "
                "briefing_schedule_changes FOR EACH ROW EXECUTE FUNCTION "
                "reject_fresh_schedule_fn()")
            expected = errors.RaiseException
            setup_conn.commit()
        else:
            cur.execute(
                "CREATE TRIGGER reject_fresh_schedule BEFORE INSERT ON "
                "briefing_schedule_changes BEGIN SELECT RAISE(ABORT, "
                "'fresh state write failed'); END")
            expected = sqlite3.IntegrityError
            setup_conn.commit()
    finally:
        setup_release()

    conn, release = _raw_connection(memory_db)
    try:
        if hasattr(memory_db, "dsn"):
            import psycopg2.extensions
            assert conn.get_transaction_status() == \
                psycopg2.extensions.TRANSACTION_STATUS_IDLE
        else:
            assert not conn.in_transaction
        with pytest.raises(expected, match="fresh state write failed"):
            _legacy_apply(
                memory_db, conn, uid,
                _intermediate_update(snapshot, _intermediate_source()),
                _intermediate_source(), commit=False)
        if hasattr(memory_db, "dsn"):
            assert conn.get_transaction_status() == \
                psycopg2.extensions.TRANSACTION_STATUS_INERROR
        else:
            assert conn.in_transaction
        # The helper leaves rollback to this caller even though it started the
        # fresh SQLite transaction to serialize its authoritative reads.
        conn.rollback()
    finally:
        release()

    assert memory_db.get_pending_event("practice")["end_time"] == \
        "2026-09-24 20:00:00"
