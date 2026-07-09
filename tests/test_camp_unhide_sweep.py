"""FIX 2 (2026-07-08) — /admin/camp-unhide-sweep retro-rescue.

Camp logistics hidden as marketing_sender BEFORE the camp-platform exemption
covered the sender (Mohawk Day Camp via mail.campsite-mail.com) must be
recoverable. The sweep un-hides pending_events + action_items from a camp-
platform root whose date/deadline is TODAY-or-future ONLY. Past-dated items and
non-camp marketing rows stay buried. Dry-run mutates nothing.
"""
import os
import sys
import tempfile
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

CAMP_ROOTS = frozenset({'campsite-mail.com', 'campminder.com'})
TODAY = date.today().isoformat()
FUTURE = (date.today() + timedelta(days=10)).isoformat()
PAST = (date.today() - timedelta(days=10)).isoformat()


@pytest.fixture
def db_path():
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    yield path
    try:
        os.unlink(path)
    except OSError:
        pass


@pytest.fixture
def seeded(db_path):
    from database import Database
    db = Database(db_path)
    uid = 'u-sweep'
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            (uid, 'p@x.com', 'g', 'America/New_York'))
        conn.commit()

    def _ev(eid, title, sender, start, hidden='marketing_sender'):
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO pending_events (event_id, user_id, title, "
                "start_time, source_sender, hidden_at, hidden_reason) "
                "VALUES (?,?,?,?,?,?,?)",
                (eid, uid, title, start, sender,
                 '2026-07-01 00:00:00' if hidden else None, hidden))
            conn.commit()

    def _pe(email_id, sender):
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO processed_emails (email_id, user_id, subject, sender) "
                "VALUES (?,?,?,?)", (email_id, uid, 's', sender))
            conn.commit()

    def _ac(iid, task, email_id, deadline, hidden='marketing_sender'):
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO action_items (item_id, user_id, task, deadline, "
                "source_email_id, hidden_at, hidden_reason) "
                "VALUES (?,?,?,?,?,?,?)",
                (iid, uid, task, deadline, email_id,
                 '2026-07-01 00:00:00' if hidden else None, hidden))
            conn.commit()

    CAMP = 'Mohawk Day Camp <camp@mail.campsite-mail.com>'
    NONCAMP = 'Deals <offers@doordash.com>'

    # events
    _ev('ev-future-camp', 'Week 3', CAMP, FUTURE)          # UNHIDE
    _ev('ev-today-camp', 'Week 2', CAMP, TODAY)            # UNHIDE
    _ev('ev-past-camp', 'Week 1', CAMP, PAST)              # stays buried (past)
    _ev('ev-future-noncamp', 'Sale', NONCAMP, FUTURE)      # stays (not camp)
    _ev('ev-not-hidden', 'Open', CAMP, FUTURE, hidden=None)  # not hidden -> skip

    # actions (sender via processed_emails join)
    _pe('m-camp', CAMP)
    _pe('m-noncamp', NONCAMP)
    _ac('ac-future-camp', 'Bring rain jacket', 'm-camp', FUTURE)   # UNHIDE
    _ac('ac-null-camp', 'Download app', 'm-camp', None)            # UNHIDE (open)
    _ac('ac-past-camp', 'Old form', 'm-camp', PAST)                # stays (past)
    _ac('ac-future-noncamp', 'Coupon', 'm-noncamp', FUTURE)        # stays (not camp)

    return db, uid


def _hidden(db, table, id_col, id_val):
    with db._connection() as conn:
        row = conn.execute(
            f"SELECT hidden_reason FROM {table} WHERE {id_col}=?",
            (id_val,)).fetchone()
    return row[0]


def test_dry_run_mutates_nothing(seeded):
    db, uid = seeded
    res = db.camp_unhide_sweep(CAMP_ROOTS, TODAY, execute=False)
    # it identifies the right rows...
    assert len(res['events']) == 2      # future + today camp
    assert len(res['actions']) == 2     # future + null-deadline camp
    assert res['executed'] is False
    # ...but changes nothing
    assert _hidden(db, 'pending_events', 'event_id', 'ev-future-camp') \
        == 'marketing_sender'
    assert _hidden(db, 'action_items', 'item_id', 'ac-future-camp') \
        == 'marketing_sender'


def test_execute_unhides_future_camp_only(seeded):
    db, uid = seeded
    db.camp_unhide_sweep(CAMP_ROOTS, TODAY, execute=True)
    # UNHIDDEN
    assert _hidden(db, 'pending_events', 'event_id', 'ev-future-camp') is None
    assert _hidden(db, 'pending_events', 'event_id', 'ev-today-camp') is None
    assert _hidden(db, 'action_items', 'item_id', 'ac-future-camp') is None
    assert _hidden(db, 'action_items', 'item_id', 'ac-null-camp') is None
    # STILL BURIED — past-dated camp
    assert _hidden(db, 'pending_events', 'event_id', 'ev-past-camp') \
        == 'marketing_sender'
    assert _hidden(db, 'action_items', 'item_id', 'ac-past-camp') \
        == 'marketing_sender'
    # STILL BURIED — non-camp marketing
    assert _hidden(db, 'pending_events', 'event_id', 'ev-future-noncamp') \
        == 'marketing_sender'
    assert _hidden(db, 'action_items', 'item_id', 'ac-future-noncamp') \
        == 'marketing_sender'


def test_per_user_report(seeded):
    db, uid = seeded
    res = db.camp_unhide_sweep(CAMP_ROOTS, TODAY, execute=False)
    assert uid in res['per_user']
    assert res['per_user'][uid]['count'] == 4
