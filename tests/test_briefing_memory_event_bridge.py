import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from briefing_memory import validate_memory_decisions

from tests.test_briefing_memory_persistence import memory_db


OLD_QUOTE = "Practice is September 24 from 6 PM to 8 PM"
NEW_QUOTE = "Practice is September 24 from 6:30 PM to 8:30 PM"


def _seed_event(db):
    uid = db.create_user("event-bridge@example.com", "event-bridge-google")
    db.add_pending_event(
        "practice", "Practice", "2026-09-24 18:00:00",
        end_time="2026-09-24 20:00:00", user_id=uid,
        source_email_id="old-mail")
    with db._connection() as conn:
        if hasattr(conn, "execute"):
            conn.execute(
                "UPDATE pending_events SET source_mailbox_user_id=? "
                "WHERE event_id=? AND user_id=?",
                ("mailbox-a", "practice", uid))
        else:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE pending_events SET source_mailbox_user_id=%s "
                "WHERE event_id=%s AND user_id=%s",
                ("mailbox-a", "practice", uid))
    assert db.register_briefing_item_source(uid, "event", "practice", {
        "gmail_id": "old-mail",
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-04 12:00:00",
        "body": OLD_QUOTE,
        "_schedule_field_evidence": {
            "start_time": OLD_QUOTE,
            "end_time": OLD_QUOTE,
        },
    })
    snapshot = db.get_briefing_memory_snapshot(uid, "2026-09-14")
    return uid, snapshot


def _new_source():
    return {
        "gmail_id": "new-mail",
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-08 12:00:00",
        "subject": "Practice moved",
        "body": NEW_QUOTE,
    }


def _valid_raw(snapshot, source=None, **overrides):
    source = source or _new_source()
    raw = {
        "memory_ref": snapshot["facts"][0]["memory_ref"],
        "item_id": "practice",
        "kind": "event",
        "revision": snapshot["facts"][0]["revision"],
        "action": "update",
        "reason": "new schedule confirmed",
        "values": {"end_time": "2026-09-24 20:30:00"},
        "source_email_id": source["gmail_id"],
        "source_mailbox_user_id": source["source_mailbox_user_id"],
        "source_timestamp": source["source_timestamp"],
        "evidence_quote": NEW_QUOTE,
        "field_quotes": {"end_time": NEW_QUOTE},
    }
    raw.update(overrides)
    return raw


def _apply(db, uid, snapshot, raw, sources, build="event-safety"):
    return db.apply_memory_decisions(
        uid, snapshot, raw if isinstance(raw, list) else [raw], sources, build,
        acceptance_time="2026-09-15 03:00:00+00:00")


def test_validated_full_schedule_update_uses_memory_receipt_and_retries(
        memory_db):
    uid, snapshot = _seed_event(memory_db)
    source = _new_source()
    raw = {
        "memory_ref": snapshot["facts"][0]["memory_ref"],
        "revision": snapshot["facts"][0]["revision"],
        "action": "update",
        "reason": "new schedule confirmed",
        "values": {
            "start_time": "2026-09-24 18:30:00",
            "end_time": "2026-09-24 20:30:00",
        },
        "source_email_id": "new-mail",
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": source["source_timestamp"],
        "evidence_quote": NEW_QUOTE,
        "field_quotes": {
            "start_time": NEW_QUOTE,
            "end_time": NEW_QUOTE,
        },
    }
    validated = validate_memory_decisions(snapshot, [raw], [source])
    assert len(validated["accepted"]) == 1

    first = memory_db.apply_memory_decisions(
        uid, snapshot, validated["accepted"], [source], "event-build",
        acceptance_time="2026-09-15 03:00:00+00:00")
    assert first["applied"][0]["item_id"] == "practice"
    assert first["applied"][0]["changes"]
    assert memory_db.get_pending_event("practice")["start_time"] == \
        "2026-09-24 18:30:00"
    assert memory_db.get_pending_event("practice")["end_time"] == \
        "2026-09-24 20:30:00"
    with memory_db._connection() as conn:
        if hasattr(conn, "execute"):
            execute = conn.execute
            placeholder = "?"
        else:
            execute = lambda sql, params: _pg_execute(conn, sql, params)
            placeholder = "%s"
        state = execute(
            "SELECT revision, applied_at FROM briefing_item_state "
            f"WHERE user_id={placeholder} AND item_kind='event' "
            f"AND item_id={placeholder}", (uid, "practice")).fetchone()
        receipt = execute(
            "SELECT created_at, result_json FROM briefing_memory_receipts "
            f"WHERE user_id={placeholder} AND build_id={placeholder}",
            (uid, "event-build")).fetchone()
        changes = execute(
            "SELECT accepted_at, old_value, new_value "
            f"FROM briefing_schedule_changes WHERE user_id={placeholder}",
            (uid,)).fetchall()
    assert state[0] == 1
    assert state[1] == "2026-09-15 03:00:00+00:00"
    assert receipt[0] == "2026-09-15 03:00:00+00:00"
    assert json.loads(receipt[1])["item_id"] == "practice"
    assert [(row[0], row[1], row[2]) for row in changes] == [
        ("2026-09-15 03:00:00+00:00", "2026-09-24 18:00:00",
         "2026-09-24 18:30:00"),
        ("2026-09-15 03:00:00+00:00", "2026-09-24 20:00:00",
         "2026-09-24 20:30:00"),
    ]

    retry = memory_db.apply_memory_decisions(
        uid, snapshot, validated["accepted"], [source], "event-build",
        acceptance_time="2026-09-15 03:00:00+00:00")
    assert retry["applied"] == []
    assert retry["reused"] == [first["applied"][0]]


def test_identical_event_retry_reuses_receipt_before_new_parent_state(
        memory_db):
    uid, snapshot = _seed_event(memory_db)
    source = _new_source()
    raw = _valid_raw(snapshot, source=source)
    first = _apply(memory_db, uid, snapshot, raw, [source], build="retry-parent")
    assert first["applied"]
    assert memory_db.mark_event_hidden(uid, "practice", "parent")
    retry = _apply(memory_db, uid, snapshot, raw, [source], build="retry-parent")
    assert retry["reused"] == [first["applied"][0]]
    assert retry["rejected"] == []


@pytest.mark.parametrize(
    "overrides, expected_reason",
    [
        ({"values": {"title": "Practice"}}, "unsupported_field"),
        ({"values": {"end_time": "20:30"}},
         "full_schedule_value_required"),
        ({"evidence_quote": "not present in this email",
          "field_quotes": {"end_time": "not present in this email"}},
         "source_quote_not_found"),
        ({"source_timestamp": "not-a-clock"}, "source_timestamp_mismatch"),
    ],
)
def test_event_bridge_rejects_unsupported_or_unproven_schedule_without_mutation(
        memory_db, overrides, expected_reason):
    uid, snapshot = _seed_event(memory_db)
    raw = _valid_raw(snapshot, **overrides)
    result = _apply(memory_db, uid, snapshot, raw, [_new_source()])
    assert result["applied"] == []
    assert result["rejected"][0]["reason"] == expected_reason
    event = memory_db.get_pending_event("practice")
    assert event["start_time"] == "2026-09-24 18:00:00"
    assert event["end_time"] == "2026-09-24 20:00:00"


@pytest.mark.parametrize(
    "case, expected_reason",
    [
        ("owner", "wrong_owner"),
        ("boolean_revision", "invalid_revision"),
        ("wrong_ref", "memory_identity_mismatch"),
        ("status", "unsupported_field"),
        ("relationships", "unsupported_field"),
        ("already_hidden", "parent_hidden"),
    ],
)
def test_event_bridge_rejects_identity_and_unsupported_authority_inputs(
        memory_db, case, expected_reason):
    uid, snapshot = _seed_event(memory_db)
    raw = _valid_raw(snapshot)
    if case == "owner":
        raw["owner_id"] = "foreign-owner"
    elif case == "boolean_revision":
        raw["revision"] = True
    elif case == "wrong_ref":
        raw["memory_ref"] = raw["memory_ref"] + "-wrong"
    elif case == "status":
        raw["status"] = "active"
    elif case == "relationships":
        raw["relationships"] = [{"memory_ref": "other"}]
    else:
        snapshot["facts"][0]["status"] = "hidden"
    result = _apply(memory_db, uid, snapshot, raw, [_new_source()],
                    build="identity-boundary-" + case)
    assert result["applied"] == []
    assert result["rejected"][0]["reason"] == expected_reason


def test_invalid_event_schedule_order_is_rejected_without_mutation(memory_db):
    uid, snapshot = _seed_event(memory_db)
    source = dict(_new_source(),
                  body="Practice is September 24 from 6 PM to 5 PM")
    raw = _valid_raw(
        snapshot, source=source,
        values={"end_time": "2026-09-24 17:00:00"},
        evidence_quote=source["body"],
        field_quotes={"end_time": source["body"]})
    result = _apply(memory_db, uid, snapshot, raw, [source],
                    build="invalid-order")
    assert result["rejected"][0]["reason"] == "invalid_schedule_range"
    assert memory_db.get_pending_event("practice")["end_time"] == \
        "2026-09-24 20:00:00"


def test_complete_date_only_schedule_update_stays_date_only(memory_db):
    uid = memory_db.create_user("date-only@example.com", "date-only-google")
    old_quote = "Practice is September 24 for all students"
    memory_db.add_pending_event(
        "date-practice", "Practice", "2026-09-24", end_time="2026-09-24",
        user_id=uid, source_email_id="date-old")
    assert memory_db.register_briefing_item_source(uid, "event", "date-practice", {
        "gmail_id": "date-old", "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-04 12:00:00", "body": old_quote,
        "_schedule_field_evidence": {
            "start_time": old_quote, "end_time": old_quote,
        },
    })
    snapshot = memory_db.get_briefing_memory_snapshot(uid, "2026-09-14")
    fact = next(f for f in snapshot["facts"] if f["item_id"] == "date-practice")
    source = dict(_new_source(), gmail_id="date-new",
                  body="Practice is September 25 for all students")
    raw = {
        "memory_ref": fact["memory_ref"], "item_id": "date-practice",
        "kind": "event", "revision": fact["revision"], "action": "update",
        "reason": "new day confirmed",
        "values": {"start_time": "2026-09-25", "end_time": "2026-09-25"},
        "source_email_id": "date-new", "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": source["source_timestamp"],
        "evidence_quote": source["body"],
        "field_quotes": {"start_time": source["body"],
                          "end_time": source["body"]},
    }
    result = _apply(memory_db, uid, snapshot, raw, [source], build="date-only")
    assert result["applied"][0]["changes"]
    event = memory_db.get_pending_event("date-practice")
    assert event["start_time"] == "2026-09-25"
    assert event["end_time"] == "2026-09-25"


def test_partial_helper_acceptance_rolls_back_entire_event_decision(memory_db):
    uid, snapshot = _seed_event(memory_db)
    source = dict(_new_source(),
                  body="Practice is September 24 from 6:30 PM to 8 PM")
    raw = _valid_raw(
        snapshot, source=source,
        values={"start_time": "2026-09-24 18:30:00",
                "end_time": "2026-09-24 20:30:00"},
        evidence_quote=source["body"],
        field_quotes={"start_time": source["body"],
                      "end_time": NEW_QUOTE})
    result = _apply(memory_db, uid, snapshot, raw, [source],
                    build="partial-helper")
    assert result["rejected"][0]["reason"] == "partial_schedule_application"
    event = memory_db.get_pending_event("practice")
    assert event["start_time"] == "2026-09-24 18:00:00"
    assert event["end_time"] == "2026-09-24 20:00:00"


def test_duplicate_message_id_from_wrong_mailbox_cannot_prove_event_change(
        memory_db):
    uid, snapshot = _seed_event(memory_db)
    wrong = dict(_new_source(), source_mailbox_user_id="mailbox-b")
    raw = _valid_raw(snapshot, source=wrong)
    result = _apply(memory_db, uid, snapshot, raw, [_new_source()],
                    build="wrong-mailbox")
    assert result["rejected"][0]["reason"] == "source_not_current"
    assert memory_db.get_pending_event("practice")["end_time"] == \
        "2026-09-24 20:00:00"


def test_missing_old_schedule_proof_is_rejected_by_authoritative_helper(
        memory_db):
    uid, snapshot = _seed_event(memory_db)
    with memory_db._connection() as conn:
        if hasattr(conn, "execute"):
            row = conn.execute(
                "SELECT provenance_json FROM briefing_item_state "
                "WHERE user_id=? AND item_kind='event' AND item_id=?",
                (uid, "practice")).fetchone()
            provenance = json.loads(row[0])
            provenance["schedule_fields"].pop("end_time")
            conn.execute(
                "UPDATE briefing_item_state SET provenance_json=? "
                "WHERE user_id=? AND item_kind='event' AND item_id=?",
                (json.dumps(provenance), uid, "practice"))
        else:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT provenance_json FROM briefing_item_state "
                "WHERE user_id=%s AND item_kind='event' AND item_id=%s",
                (uid, "practice"))
            provenance = json.loads(cursor.fetchone()[0])
            provenance["schedule_fields"].pop("end_time")
            cursor.execute(
                "UPDATE briefing_item_state SET provenance_json=%s "
                "WHERE user_id=%s AND item_kind='event' AND item_id=%s",
                (json.dumps(provenance), uid, "practice"))
    result = _apply(memory_db, uid, snapshot, _valid_raw(snapshot), [_new_source()],
                    build="missing-old-proof")
    assert result["rejected"][0]["reason"] == "unproven_field_value"
    assert memory_db.get_pending_event("practice")["end_time"] == \
        "2026-09-24 20:00:00"


@pytest.mark.parametrize("control", ["date", "hide"])
def test_parent_control_after_snapshot_wins_without_revision_increment(
        memory_db, control):
    uid, snapshot = _seed_event(memory_db)
    if control == "date":
        assert memory_db.save_parent_item_correction(
            uid, "event", "practice", new_date="2026-09-25")
    else:
        assert memory_db.mark_event_hidden(uid, "practice", "parent")
    result = _apply(memory_db, uid, snapshot, _valid_raw(snapshot), [_new_source()],
                    build="parent-race")
    assert result["rejected"][0]["reason"] == "parent_state_changed"
    assert result["applied"] == []


@pytest.mark.parametrize("order", ["undo-first", "bridge-first"])
def test_postgres_parent_undo_and_event_bridge_do_not_deadlock(memory_db,
                                                               monkeypatch,
                                                               order):
    """A parent Undo and the private bridge must serialize without a lock cycle."""
    if not hasattr(memory_db, "dsn"):
        pytest.skip("real PostgreSQL interleaving only")

    uid, snapshot = _seed_event(memory_db)
    decision_id = memory_db.save_parent_item_correction(
        uid, "event", "practice", new_child="Jack")
    assert decision_id
    raw = _valid_raw(snapshot)
    undo_has_parent = Event()
    bridge_has_event = Event()

    import briefing_memory
    from database_pg import PostgresDatabase

    original_dict_cursor = PostgresDatabase._dict_cursor

    class PausedCursor:
        def __init__(self, cursor):
            self._cursor = cursor

        def execute(self, sql, params=None):
            result = self._cursor.execute(sql, params)
            if ("SELECT d.* FROM parent_item_decisions" in sql and
                    "FOR UPDATE" in sql):
                undo_has_parent.set()
                if order == "undo-first":
                    assert bridge_has_event.wait(10)
            return result

        def __getattr__(self, name):
            return getattr(self._cursor, name)

    def paused_dict_cursor(conn):
        return PausedCursor(original_dict_cursor(conn))

    original_execute = briefing_memory._execute

    def observed_execute(conn, sql, params=()):
        result = original_execute(conn, sql, params)
        if ("SELECT * FROM pending_events" in sql and
                "FOR UPDATE" in sql):
            bridge_has_event.set()
            if order == "bridge-first":
                assert undo_has_parent.wait(10)
        return result

    monkeypatch.setattr(PostgresDatabase, "_dict_cursor",
                        staticmethod(paused_dict_cursor))
    monkeypatch.setattr(briefing_memory, "_execute", observed_execute)

    with ThreadPoolExecutor(max_workers=2) as pool:
        if order == "undo-first":
            undo_future = pool.submit(
                memory_db.undo_parent_decision, uid, decision_id,
                "event", "practice")
            assert undo_has_parent.wait(10)
            bridge_future = pool.submit(
                _apply, memory_db, uid, snapshot, raw, [_new_source()],
                "parent-undo-interleave")
            assert bridge_has_event.wait(10)
        else:
            bridge_future = pool.submit(
                _apply, memory_db, uid, snapshot, raw, [_new_source()],
                "parent-undo-interleave")
            assert bridge_has_event.wait(10)
            undo_future = pool.submit(
                memory_db.undo_parent_decision, uid, decision_id,
                "event", "practice")
            assert undo_has_parent.wait(10)
        undo_result = undo_future.result(timeout=10)
        bridge_result = bridge_future.result(timeout=10)

    assert undo_result is True
    assert bridge_result["applied"] == []
    assert bridge_result["rejected"][0]["reason"] == "parent_state_changed"
    assert memory_db.get_pending_event("practice")["child_name"] is None


def test_event_bridge_rechecks_series_parent_projection(memory_db):
    uid = memory_db.create_user("series-bridge@example.com", "series-bridge-google")
    series_key = "https://karate.example/series/bridge"
    old_body = "Enrollment URL in source. Practice is September 24 from 6 PM to 8 PM"
    for event_id, day, source_id in (
            ("practice-1", "2026-09-24", "old-series-1"),
            ("practice-2", "2026-10-01", "old-series-2")):
        memory_db.add_pending_event(
            event_id, "Practice", f"{day} 18:00:00",
            end_time=f"{day} 20:00:00", user_id=uid, child_name="Avery",
            source_email_id=source_id, source_series_key=series_key,
            series_key_evidence="Enrollment URL in source",
            source_mailbox_user_id="mailbox-a")
        assert memory_db.register_briefing_item_source(uid, "event", event_id, {
            "gmail_id": source_id,
            "source_mailbox_user_id": "mailbox-a",
            "source_timestamp": "2026-09-04 12:00:00",
            "body": old_body,
            "_schedule_field_evidence": {
                "start_time": old_body,
                "end_time": old_body,
            },
        })

    snapshot = memory_db.get_briefing_memory_snapshot(uid, "2026-09-14")
    first = next(f for f in snapshot["facts"] if f["item_id"] == "practice-1")
    decision_id = memory_db.save_parent_item_correction(
        uid, "event", "practice-1", new_child="Jack", scope="series")
    assert decision_id

    current = memory_db.get_briefing_memory_snapshot(uid, "2026-09-14")
    current_series = [f for f in current["facts"] if f["kind"] == "event"]
    assert {f["item_id"] for f in current_series if f["parent_decision"]} == {
        "practice-1", "practice-2"}
    assert all(f["parent_decision"][0]["decision_id"] == decision_id
               for f in current_series)

    source = dict(_new_source(), gmail_id="new-series-1")
    raw = {
        "memory_ref": first["memory_ref"], "item_id": "practice-1",
        "kind": "event", "revision": first["revision"], "action": "update",
        "reason": "new schedule confirmed",
        "values": {"end_time": "2026-09-24 20:30:00"},
        "source_email_id": source["gmail_id"],
        "source_mailbox_user_id": source["source_mailbox_user_id"],
        "source_timestamp": source["source_timestamp"],
        "evidence_quote": NEW_QUOTE,
        "field_quotes": {"end_time": NEW_QUOTE},
    }
    result = _apply(memory_db, uid, snapshot, raw, [source],
                    build="series-parent-guard")
    assert result["applied"] == []
    assert result["rejected"][0]["reason"] == "parent_state_changed"


def test_competing_event_memory_updates_have_one_winner(memory_db):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    uid, snapshot = _seed_event(memory_db)
    sources = [
        dict(_new_source(), gmail_id="new-a"),
        dict(_new_source(), gmail_id="new-b"),
    ]
    decisions = [
        _valid_raw(snapshot, source=source,
                   source_email_id=source["gmail_id"],
                   values={"end_time": "2026-09-24 20:30:00"},
                   field_quotes={"end_time": NEW_QUOTE},
                   evidence_quote=NEW_QUOTE)
        for source in sources
    ]
    barrier = Barrier(2)

    def call(raw, source, build):
        barrier.wait(timeout=10)
        return _apply(memory_db, uid, snapshot, raw, [source], build)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(call, raw, source, "competing-" + source["gmail_id"])
                   for raw, source in zip(decisions, sources)]
        results = [future.result(timeout=30) for future in futures]
    assert sum(bool(result["applied"]) for result in results) == 1
    assert sum(item["reason"] == "stale_revision"
               for result in results for item in result["rejected"]) == 1


def test_event_receipt_failure_rolls_back_prior_context_in_same_batch(
        memory_db, monkeypatch):
    uid, snapshot = _seed_event(memory_db)
    source = _new_source()
    context_source = dict(source, gmail_id="context-mail",
                           body="Pickup policy: Aunt Maya may pick up Jack after school.")
    context = {
        "decision_key": "ctx-before-event",
        "action": "create",
        "kind": "context",
        "context_id": "ctx-before-event",
        "revision": 0,
        "fields": {
            "context_type": "pickup_policy",
            "description": "Aunt Maya may pick up Jack after school.",
        },
        "source_email_id": "context-mail",
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": context_source["source_timestamp"],
        "evidence_quote": context_source["body"],
    }
    event = _valid_raw(snapshot, source=source)
    import briefing_memory
    original = briefing_memory._execute
    receipt_inserts = 0

    def fail_second_receipt(conn, sql, params=()):
        nonlocal receipt_inserts
        if "INSERT INTO briefing_memory_receipts" in sql:
            receipt_inserts += 1
            if receipt_inserts == 2:
                raise RuntimeError("event receipt failed")
        return original(conn, sql, params)

    monkeypatch.setattr(briefing_memory, "_execute", fail_second_receipt)
    with pytest.raises(RuntimeError, match="event receipt failed"):
        _apply(memory_db, uid, snapshot, [context, event],
               [source, context_source], build="mixed-atomic")
    assert memory_db.get_pending_event("practice")["end_time"] == \
        "2026-09-24 20:00:00"
    assert not [fact for fact in memory_db.get_briefing_memory_snapshot(
        uid, "2026-09-14")["facts"] if fact["kind"] == "context"]


def test_real_receipt_database_error_rolls_back_event_and_keeps_caller_write(
        memory_db):
    import briefing_memory

    uid, snapshot = _seed_event(memory_db)
    raw = _valid_raw(snapshot)
    if hasattr(memory_db, "_get_connection"):
        conn = memory_db._get_connection()
        release = conn.close
        placeholder = "?"
    else:
        conn = memory_db._pool.getconn()
        release = lambda: memory_db._pool.putconn(conn)
        placeholder = "%s"
    unrelated_id = "caller-unrelated"
    try:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO pending_events (event_id,user_id,title,start_time) "
            f"VALUES ({placeholder},{placeholder},{placeholder},{placeholder})",
            (unrelated_id, uid, "Caller event", "2026-09-30 08:00:00"))
        if placeholder == "?":
            cursor.execute(
                "CREATE TRIGGER reject_bridge_receipt BEFORE INSERT ON "
                "briefing_memory_receipts BEGIN SELECT RAISE(ABORT, "
                "'receipt failed'); END")
        else:
            cursor.execute(
                "CREATE FUNCTION reject_bridge_receipt_fn() RETURNS trigger "
                "LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION "
                "'receipt failed'; END; $$")
            cursor.execute(
                "CREATE TRIGGER reject_bridge_receipt BEFORE INSERT ON "
                "briefing_memory_receipts FOR EACH ROW EXECUTE FUNCTION "
                "reject_bridge_receipt_fn()")
        if placeholder == "?":
            expected_error = sqlite3.IntegrityError
        else:
            from psycopg2 import errors
            expected_error = errors.RaiseException
        with pytest.raises(expected_error, match="receipt failed"):
            briefing_memory.apply_memory_decisions(
                conn, uid, snapshot, [raw], [_new_source()], "real-db-error",
                acceptance_time="2026-09-15 03:00:00+00:00")
        cursor = conn.cursor()
        cursor.execute("DROP TRIGGER reject_bridge_receipt ON briefing_memory_receipts"
                       if placeholder != "?" else
                       "DROP TRIGGER reject_bridge_receipt")
        if placeholder != "?":
            cursor.execute("DROP FUNCTION reject_bridge_receipt_fn()")
        conn.commit()
    finally:
        release()

    assert memory_db.get_pending_event(unrelated_id)["title"] == "Caller event"
    event = memory_db.get_pending_event("practice")
    assert event["end_time"] == "2026-09-24 20:00:00"
    with memory_db._connection() as check:
        if hasattr(check, "execute"):
            receipt = check.execute(
                "SELECT count(*) FROM briefing_memory_receipts "
                "WHERE user_id=? AND build_id=?", (uid, "real-db-error")).fetchone()[0]
            state_revision = check.execute(
                "SELECT revision FROM briefing_item_state "
                "WHERE user_id=? AND item_kind='event' AND item_id=?",
                (uid, "practice")).fetchone()[0]
            schedule_changes = check.execute(
                "SELECT count(*) FROM briefing_schedule_changes "
                "WHERE user_id=? AND event_id=?", (uid, "practice")).fetchone()[0]
        else:
            cursor = check.cursor()
            cursor.execute(
                "SELECT count(*) FROM briefing_memory_receipts "
                "WHERE user_id=%s AND build_id=%s", (uid, "real-db-error"))
            receipt = cursor.fetchone()[0]
            cursor.execute(
                "SELECT revision FROM briefing_item_state "
                "WHERE user_id=%s AND item_kind='event' AND item_id=%s",
                (uid, "practice"))
            state_revision = cursor.fetchone()[0]
            cursor.execute(
                "SELECT count(*) FROM briefing_schedule_changes "
                "WHERE user_id=%s AND event_id=%s", (uid, "practice"))
            schedule_changes = cursor.fetchone()[0]
    assert state_revision == 0
    assert schedule_changes == 0
    assert receipt == 0


def _pg_execute(conn, sql, params):
    cursor = conn.cursor()
    cursor.execute(sql, params)
    return cursor
