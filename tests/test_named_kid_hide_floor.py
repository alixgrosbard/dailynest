"""PART 1 — named-kid HIDE-VETO (flag NAMED_KID_HIDE_FLOOR).

If an item's title/task names EXACTLY ONE registered kid, a FLOORED-reason hide
(grade_mismatch / judge_relevance / critic_cleanup* / duplicate / dedup) is
REFUSED at the chokepoint (mark_event_hidden / mark_action_hidden). Sender/source
hides (marketing_sender / family_noise) are EXCLUDED — they still hide. Flag off
is byte-identical to today. Fail-open.
"""
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


@pytest.fixture
def db(monkeypatch):
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    monkeypatch.setenv('DATABASE_PATH', path)
    from database import Database
    database = Database(path)
    uid = 'uid-floor'
    with database._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, timezone) VALUES (?,?,?,?)",
            (uid, 'parent@x.com', 'g', 'America/New_York'))
        conn.commit()
    database.add_child(uid, 'Jack')      # roster: Jack only
    yield database, uid
    try:
        os.unlink(path)
    except OSError:
        pass


def _ev(database, uid, eid, title):
    with database._connection() as conn:
        conn.execute(
            "INSERT INTO pending_events (event_id, user_id, title, start_time) "
            "VALUES (?,?,?,?)", (eid, uid, title, '2026-07-08 00:00:00'))
        conn.commit()


def _ac(database, uid, iid, task):
    with database._connection() as conn:
        conn.execute(
            "INSERT INTO action_items (item_id, user_id, task) VALUES (?,?,?)",
            (iid, uid, task))
        conn.commit()


def _ev_hidden(database, eid):
    with database._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            "SELECT hidden_at FROM pending_events WHERE event_id=?", (eid,)).fetchone()
    return r['hidden_at'] is not None


def _ac_hidden(database, iid):
    with database._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            "SELECT hidden_at FROM action_items WHERE item_id=?", (iid,)).fetchone()
    return r['hidden_at'] is not None


# ---------------- events ----------------

def test_floored_hide_refused_for_named_kid(db, monkeypatch):
    monkeypatch.setenv('NAMED_KID_HIDE_FLOOR', '1')
    database, uid = db
    _ev(database, uid, 'e1', 'Register Jack for ECFS Fall After School')
    assert database.mark_event_hidden(uid, 'e1', 'grade_mismatch') is False
    assert _ev_hidden(database, 'e1') is False


def test_judge_relevance_also_floored(db, monkeypatch):
    monkeypatch.setenv('NAMED_KID_HIDE_FLOOR', '1')
    database, uid = db
    _ev(database, uid, 'e2', "Jack's class photo day")
    assert database.mark_event_hidden(uid, 'e2', 'judge_relevance') is False
    assert _ev_hidden(database, 'e2') is False


def test_camp_week_mismatch_also_floored(db, monkeypatch):
    # Aug 1 punch list Fix 2 follow-up (dn-principal review): the new
    # camp_week_authority cross-item hide is a heuristic comparing one
    # stored row against another, same class as grade_mismatch/judge_relevance
    # -- never silently drops a row the parent can see is about Jack.
    monkeypatch.setenv('NAMED_KID_HIDE_FLOOR', '1')
    database, uid = db
    _ev(database, uid, 'e2b', "Jack's Week 6 Spirit Day")
    assert database.mark_event_hidden(uid, 'e2b', 'camp_week_mismatch') is False
    assert _ev_hidden(database, 'e2b') is False


def test_no_named_kid_still_hides(db, monkeypatch):
    monkeypatch.setenv('NAMED_KID_HIDE_FLOOR', '1')
    database, uid = db
    _ev(database, uid, 'e3', '5th Grade Celebration')   # no registered kid named
    assert database.mark_event_hidden(uid, 'e3', 'grade_mismatch') is True
    assert _ev_hidden(database, 'e3') is True


def test_marketing_sender_excluded_still_hides_named_kid(db, monkeypatch):
    monkeypatch.setenv('NAMED_KID_HIDE_FLOOR', '1')
    database, uid = db
    _ev(database, uid, 'e4', "Jack's soccer gear 20% off")
    # marketing_sender is a source-class hide -> NOT floored -> still hides.
    assert database.mark_event_hidden(uid, 'e4', 'marketing_sender') is True
    assert _ev_hidden(database, 'e4') is True


def test_family_noise_excluded_still_hides_named_kid(db, monkeypatch):
    monkeypatch.setenv('NAMED_KID_HIDE_FLOOR', '1')
    database, uid = db
    _ev(database, uid, 'e4b', "JCC gala (Jack invited)")
    assert database.mark_event_hidden(uid, 'e4b', 'family_noise') is True
    assert _ev_hidden(database, 'e4b') is True


def test_two_named_kids_not_floored(db, monkeypatch):
    monkeypatch.setenv('NAMED_KID_HIDE_FLOOR', '1')
    database, uid = db
    database.add_child(uid, 'Lucie')   # now roster = Jack, Lucie
    _ev(database, uid, 'e5', "Bring Jack's cleats to Lucie's tryout")
    # two registered kids named -> not "exactly one" -> floor does not apply.
    assert database.mark_event_hidden(uid, 'e5', 'grade_mismatch') is True
    assert _ev_hidden(database, 'e5') is True


def test_flag_off_hides_normally(db, monkeypatch):
    monkeypatch.delenv('NAMED_KID_HIDE_FLOOR', raising=False)
    database, uid = db
    _ev(database, uid, 'e6', 'Register Jack for ECFS Fall After School')
    assert database.mark_event_hidden(uid, 'e6', 'grade_mismatch') is True
    assert _ev_hidden(database, 'e6') is True


# ---------------- actions ----------------

def test_action_floored_hide_refused_for_named_kid(db, monkeypatch):
    monkeypatch.setenv('NAMED_KID_HIDE_FLOOR', '1')
    database, uid = db
    _ac(database, uid, 'a1', 'Sign Jack permission slip')
    assert database.mark_action_hidden(uid, 'a1', 'grade_mismatch') is False
    assert _ac_hidden(database, 'a1') is False


def test_action_duplicate_reason_floored(db, monkeypatch):
    monkeypatch.setenv('NAMED_KID_HIDE_FLOOR', '1')
    database, uid = db
    _ac(database, uid, 'a2', 'Upload form for Jack')
    assert database.mark_action_hidden(uid, 'a2', 'critic_cleanup:duplicate') is False
    assert _ac_hidden(database, 'a2') is False


def test_action_marketing_excluded_still_hides(db, monkeypatch):
    monkeypatch.setenv('NAMED_KID_HIDE_FLOOR', '1')
    database, uid = db
    _ac(database, uid, 'a3', "Jack's gear sale")
    assert database.mark_action_hidden(uid, 'a3', 'marketing_sender') is True
    assert _ac_hidden(database, 'a3') is True


def test_action_flag_off_hides_normally(db, monkeypatch):
    monkeypatch.delenv('NAMED_KID_HIDE_FLOOR', raising=False)
    database, uid = db
    _ac(database, uid, 'a4', 'Sign Jack permission slip')
    assert database.mark_action_hidden(uid, 'a4', 'grade_mismatch') is True
    assert _ac_hidden(database, 'a4') is True
