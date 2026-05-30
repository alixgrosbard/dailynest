"""Phase 1 canonical-item layer: additive identity columns + persistence.

These columns are inert in Phase 1 (nothing reads them); the tests assert the
schema migration ran and the two write helpers persist thread_id/event_group_id.
"""
import uuid


def _columns(temp_db, table):
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute(f"PRAGMA table_info({table})")
        return {row[1] for row in cur.fetchall()}


_CANON_COLS = {"thread_id", "event_group_id", "canonical_key", "canonical_id"}


def test_canonical_columns_exist_on_pending_events(temp_db):
    assert _CANON_COLS <= _columns(temp_db, "pending_events")


def test_canonical_columns_exist_on_action_items(temp_db):
    assert _CANON_COLS <= _columns(temp_db, "action_items")


def test_add_pending_event_persists_thread_and_group(temp_db):
    uid = temp_db.create_user("canon-ev@x.com", "g-canon-ev", "CanonEv")
    eid = str(uuid.uuid4())
    temp_db.add_pending_event(
        eid, "Spring Concert Canonical Test", "2026-06-01",
        user_id=uid, child_name="Jack",
        thread_id="thread-xyz", event_group_id=7,
    )
    ev = temp_db.get_pending_event(eid)
    assert ev is not None
    assert ev["thread_id"] == "thread-xyz"
    assert ev["event_group_id"] == 7


def test_add_action_item_persists_thread_and_group(temp_db):
    uid = temp_db.create_user("canon-ai@x.com", "g-canon-ai", "CanonAi")
    iid = str(uuid.uuid4())
    temp_db.add_action_item(
        item_id=iid, task="Submit canonical test form", user_id=uid,
        deadline="2026-06-05", source_email_id="gmail-canon-3",
        thread_id="thread-abc", event_group_id=3,
    )
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT thread_id, event_group_id FROM action_items WHERE item_id = ?",
            (iid,),
        )
        row = cur.fetchone()
    assert row is not None
    assert row[0] == "thread-abc"
    assert row[1] == 3
