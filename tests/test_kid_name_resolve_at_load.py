"""Audit #12: get_week_ahead_events dropped a kid's own event forever when the
stored name didn't EXACTLY match the registered name. New rows are already
fixed by add_pending_event's write-time canonicalizer; this load-time first-
token match is the safety net for LEGACY rows (written before the canonicalizer)
and nickname/last-name cases it misses. An unrelated kid still drops.
"""
import uuid
from datetime import datetime, timedelta
from database import Database


def _future():
    return (datetime.now() + timedelta(days=5)).strftime('%Y-%m-%d')


def _legacy_row(db, uid, child_name):
    """Insert a normal event, then force a legacy-style stored child_name
    (bypassing the write-time canonicalizer) to simulate a pre-canonicalizer row."""
    eid = str(uuid.uuid4())
    db.add_pending_event(eid, "Field Day", _future(), user_id=uid, child_name="Charlie")
    with db._connection() as conn:
        conn.execute("UPDATE pending_events SET child_name=? WHERE event_id=?", (child_name, eid))
        conn.commit()
    return eid


def test_legacy_appended_lastname_event_kept(tmp_path):
    db = Database(str(tmp_path / 'wk.db'))
    uid = db.create_user("c12@x.com", "g-c12", "C12")
    db.add_child(uid, "Charlie")
    _legacy_row(db, uid, "Charlie B.")
    kids = [(e.get('child_name') or '').lower() for e in db.get_week_ahead_events(uid)]
    assert any(k.startswith('charlie') for k in kids)   # kept via first-token match


def test_unrelated_kids_event_still_dropped(tmp_path):
    db = Database(str(tmp_path / 'wk2.db'))
    uid = db.create_user("c12b@x.com", "g-c12b", "C12B")
    db.add_child(uid, "Charlie")
    _legacy_row(db, uid, "Maya Jones")
    titles = [e['title'] for e in db.get_week_ahead_events(uid)]
    assert titles == []                                  # Maya not registered → dropped
