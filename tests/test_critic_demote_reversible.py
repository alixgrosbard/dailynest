"""Invariant: the critic's DEMOTE never destroys a date.

2026-06-13 review found `demote_event_dateless` / `demote_action_dateless`
nulled a stored row's date with no way back — destruction, violating the
rebuild's "removal is a status change, never destroy" rule, and it was running
live on 5 real accounts. The fix stashes the original date before nulling so a
demote is RECOVERABLE. These tests encode the invariant so it can't silently
erode again.
"""
import uuid
import sqlite3
from datetime import date, timedelta


def _row(db, table, idcol, idval, cols):
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        r = conn.execute(
            f"SELECT {cols} FROM {table} WHERE {idcol} = ?", (idval,)).fetchone()
        return dict(r) if r else None


def test_event_demote_preserves_then_restores_date(temp_db):
    uid = temp_db.create_user('demote-ev@x.com', 'g-dem-ev', 'D')
    eid = str(uuid.uuid4())
    d = (date.today() + timedelta(days=3)).isoformat()
    temp_db.add_pending_event(event_id=eid, title='Recital',
                              start_time=d + ' 18:00', child_name='Lucie',
                              source_email_id='e1', user_id=uid)

    # DEMOTE: leaves the dated set BUT the original date is stashed, not destroyed.
    assert temp_db.demote_event_dateless(uid, eid) is True
    r = _row(temp_db, 'pending_events', 'event_id', eid,
             'start_time, demoted_start_time')
    assert r['start_time'] == ''                       # no longer dated
    assert (r['demoted_start_time'] or '').startswith(d)   # ORIGINAL preserved

    # RESTORE: date comes back, stash cleared.
    assert temp_db.restore_event_date(uid, eid) is True
    r2 = _row(temp_db, 'pending_events', 'event_id', eid,
              'start_time, demoted_start_time')
    assert r2['start_time'].startswith(d)              # recovered
    assert (r2['demoted_start_time'] or '') == ''      # stash cleared


def test_action_demote_preserves_then_restores_deadline(temp_db):
    uid = temp_db.create_user('demote-ac@x.com', 'g-dem-ac', 'D')
    iid = str(uuid.uuid4())
    dl = (date.today() + timedelta(days=2)).isoformat()
    temp_db.add_action_item(item_id=iid, task='Pay dues', user_id=uid,
                            deadline=dl, child_name='Family',
                            source_email_id='a1', item_type='action')

    assert temp_db.demote_action_dateless(uid, iid) is True
    r = _row(temp_db, 'action_items', 'item_id', iid,
             'deadline, demoted_deadline')
    assert not (r['deadline'] or '')                   # nulled
    assert (r['demoted_deadline'] or '').startswith(dl)    # ORIGINAL preserved

    assert temp_db.restore_action_date(uid, iid) is True
    r2 = _row(temp_db, 'action_items', 'item_id', iid,
              'deadline, demoted_deadline')
    assert (r2['deadline'] or '').startswith(dl)       # recovered
    assert (r2['demoted_deadline'] or '') == ''        # stash cleared


def test_redemote_after_restore_restashes_current_date(temp_db):
    # demote -> restore -> demote again must re-stash the (restored) date,
    # never lose it.
    uid = temp_db.create_user('demote-re@x.com', 'g-dem-re', 'D')
    eid = str(uuid.uuid4())
    d = (date.today() + timedelta(days=5)).isoformat()
    temp_db.add_pending_event(event_id=eid, title='Swim meet',
                              start_time=d + ' 10:00', child_name='Lucie',
                              source_email_id='e3', user_id=uid)
    temp_db.demote_event_dateless(uid, eid)
    temp_db.restore_event_date(uid, eid)
    temp_db.demote_event_dateless(uid, eid)            # re-demote
    r = _row(temp_db, 'pending_events', 'event_id', eid,
             'start_time, demoted_start_time')
    assert r['start_time'] == ''
    assert (r['demoted_start_time'] or '').startswith(d)   # re-stashed, not lost


def test_restore_is_noop_on_undemoted_row(temp_db):
    uid = temp_db.create_user('demote-noop@x.com', 'g-dem-noop', 'D')
    eid = str(uuid.uuid4())
    d = (date.today() + timedelta(days=4)).isoformat()
    temp_db.add_pending_event(event_id=eid, title='Field trip',
                              start_time=d + ' 09:00', child_name='Jack',
                              source_email_id='e4', user_id=uid)
    # Never demoted -> restore changes nothing and reports False.
    assert temp_db.restore_event_date(uid, eid) is False
    r = _row(temp_db, 'pending_events', 'event_id', eid, 'start_time')
    assert r['start_time'].startswith(d)
