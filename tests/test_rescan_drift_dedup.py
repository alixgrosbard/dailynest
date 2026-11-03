"""Re-scan drift dedup (2026-06-05): the SAME email re-parsed in a LATER scan can
drift the event date, escaping the same-DATE dedup in add_pending_event and
manufacturing a duplicate -- the Ramapo "Jun 22 / duplicate bus" bug.

Fix: a same source_email_id + similar title + DIFFERENT date + EARLIER scan run
match is treated as drift -> keep the first-seen (correct) row, drop the drifted
copy. Legit same-run multi-date events (one email listing recurring dates, emitted
in a single parse) are NOT collapsed, and distinct titles from the same email
(theme days) are never collapsed.
"""
import uuid
from tests.neutral_db import session as neutral_session


def _rows(db, user_id):
    with neutral_session(db) as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT title, start_time FROM pending_events WHERE user_id = ?",
            (user_id,))
        return [{'title': r[0], 'start_time': r[1]} for r in cur.fetchall()]


def _age_all(db, user_id, minutes):
    """Push existing pending_events' created_at into the past so the next insert
    sees them as an EARLIER scan run."""
    with neutral_session(db) as conn:
        conn.execute(
            "UPDATE pending_events SET created_at = datetime('now', ?) "
            "WHERE user_id = ?",
            (f'-{minutes} minutes', user_id))
        conn.commit()


def test_rescan_drift_keeps_first_seen_date(temp_db):
    uid = temp_db.create_user('drift@x.com', 'g-d1', 'D')
    EMAIL = 'ramapo-transport-1'
    # Scan A: correct extraction (Jun 29).
    temp_db.add_pending_event(str(uuid.uuid4()), 'Camp bus 13', '2026-06-29',
                              user_id=uid, child_name='Jack', source_email_id=EMAIL)
    _age_all(temp_db, uid, 60)  # an hour ago = earlier scan run
    # Scan B re-parses the SAME email and drifts the date to the scan date.
    temp_db.add_pending_event(str(uuid.uuid4()), 'Camp bus 13', '2026-06-04',
                              user_id=uid, child_name='Jack', source_email_id=EMAIL)
    bus = [e for e in _rows(temp_db, uid) if 'bus 13' in (e['title'] or '').lower()]
    assert len(bus) == 1, f"drifted re-scan must not create a duplicate: {bus}"
    assert (bus[0]['start_time'] or '')[:10] == '2026-06-29'


def test_same_run_recurring_dates_both_survive(temp_db):
    uid = temp_db.create_user('rec@x.com', 'g-r1', 'R')
    EMAIL = 'weekly-1'
    # One email lists the same event on two dates, extracted in the SAME run
    # (no aging between inserts) -> both must survive.
    temp_db.add_pending_event(str(uuid.uuid4()), 'Pizza Day', '2026-06-06',
                              user_id=uid, source_email_id=EMAIL)
    temp_db.add_pending_event(str(uuid.uuid4()), 'Pizza Day', '2026-06-13',
                              user_id=uid, source_email_id=EMAIL)
    pizza = [e for e in _rows(temp_db, uid) if 'pizza' in (e['title'] or '').lower()]
    assert len(pizza) == 2, f"same-run recurring dates must both survive: {pizza}"


def test_distinct_titles_same_email_not_collapsed(temp_db):
    uid = temp_db.create_user('theme@x.com', 'g-t1', 'T')
    EMAIL = 'guide-1'
    temp_db.add_pending_event(str(uuid.uuid4()), 'Water Day', '2026-07-15',
                              user_id=uid, source_email_id=EMAIL)
    _age_all(temp_db, uid, 60)
    temp_db.add_pending_event(str(uuid.uuid4()), 'Wacky Day', '2026-07-16',
                              user_id=uid, source_email_id=EMAIL)
    titles = {e['title'] for e in _rows(temp_db, uid)}
    assert titles == {'Water Day', 'Wacky Day'}, titles


def test_different_email_same_title_not_drift_collapsed(temp_db):
    # Two DIFFERENT emails about a same-named event on different dates is NOT a
    # re-scan (a genuine reschedule comes as a new email). The drift branch is
    # scoped to one source_email_id, so both survive here.
    uid = temp_db.create_user('resch@x.com', 'g-rs1', 'RS')
    temp_db.add_pending_event(str(uuid.uuid4()), 'Spring Concert', '2026-06-10',
                              user_id=uid, source_email_id='email-a')
    _age_all(temp_db, uid, 60)
    temp_db.add_pending_event(str(uuid.uuid4()), 'Spring Concert', '2026-06-17',
                              user_id=uid, source_email_id='email-b')
    concerts = [e for e in _rows(temp_db, uid) if 'concert' in (e['title'] or '').lower()]
    assert len(concerts) == 2
