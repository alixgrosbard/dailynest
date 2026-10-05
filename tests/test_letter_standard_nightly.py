"""The nightly fleet number: yesterday's delivered letters, one grade each."""

import json
from datetime import date, datetime, timezone

import letter_standard_nightly as lsn
from tests.test_letter_standard import _letter, _row, _section


def _seed(db, email, html_by_id, sent_at='2026-09-26 11:01:00'):
    uid = db.create_user(email=email, google_id='g-' + email)
    db.add_child(uid, 'Jack', school='Ethical Culture Fieldston School')
    db.add_child(uid, 'Lucie', school='Ethical Culture Fieldston School')
    for rid in html_by_id:
        hid = db.log_digest(1, 1, '<html>stored copy</html>', user_id=uid,
                            resend_message_id=rid, subject='stored subject')
        with db._connection() as conn:
            conn.execute("UPDATE digest_history SET sent_at = ? WHERE id = ?",
                         (sent_at, hid))
            conn.execute("UPDATE users SET timezone = 'America/New_York' "
                         "WHERE id = ?", (uid,))
            conn.commit()
    return uid


GOOD = _letter(_section('Today'), _row('Soccer', 'Sat, Sep 26', '9:00 AM'))
BAD = _letter(_section('Today'),
              _row('ECFS Homecoming', 'Sat, Sep 26', '11:30 AM', rid='a'),
              _row('Ethical Culture Fieldston School: Homecoming canceled',
                   'Sat, Sep 26', rid='b'))


def _fetch(pages):
    return lambda rid: (pages.get(rid), 'Your daily briefing')


def test_one_number_for_the_day_from_the_delivered_html(temp_db):
    _seed(temp_db, 'a@example.com', {'r1': GOOD})
    _seed(temp_db, 'b@example.com', {'r2': BAD})
    summary = lsn.run(temp_db, report_day=date(2026, 9, 26),
                      fetch=_fetch({'r1': GOOD, 'r2': BAD}))
    assert (summary['graded'], summary['passing']) == (2, 1)
    assert 'canceled_replaces_live' in {r for r, _ in summary['top_rules']}
    assert summary['worst'][0]['email'] == 'b@example.com'
    lines = lsn.report_lines(summary)
    assert lines[0].startswith('Letter standard: 1 of 2 letters met every hard rule (50%)')


def test_running_twice_grades_each_letter_once(temp_db):
    _seed(temp_db, 'a@example.com', {'r1': GOOD})
    fetch = _fetch({'r1': GOOD})
    lsn.run(temp_db, report_day=date(2026, 9, 26), fetch=fetch)
    lsn.run(temp_db, report_day=date(2026, 9, 26), fetch=fetch)
    with temp_db._connection() as conn:
        n = conn.execute("SELECT COUNT(*) FROM digest_quality_events "
                         "WHERE kind = 'letter_standard'").fetchone()[0]
    assert n == 1


def test_a_letter_resend_cannot_return_is_graded_from_our_copy_and_said_so(temp_db):
    _seed(temp_db, 'a@example.com', {'r1': GOOD})
    summary = lsn.run(temp_db, report_day=date(2026, 9, 26),
                      fetch=lambda rid: (None, None))
    assert summary['from_stored_copy'] == 1
    assert any('our own copy' in line for line in lsn.report_lines(summary))


def test_letters_outside_the_eastern_day_are_not_counted(temp_db):
    _seed(temp_db, 'a@example.com', {'r1': GOOD}, sent_at='2026-09-26 03:30:00')
    summary = lsn.run(temp_db, report_day=date(2026, 9, 26),
                      fetch=_fetch({'r1': GOOD}))
    assert summary['graded'] == 0
    assert lsn.report_lines(summary) == [
        'Letter standard: no delivered letters were graded.']


def test_an_evening_send_is_judged_as_an_evening_letter():
    assert lsn.local_hour('2026-09-26 23:01:00', 'America/New_York') == 19 + 1 / 60
    assert lsn.local_hour('2026-09-26 23:01:00', 'America/Los_Angeles') == 16 + 1 / 60


def test_the_nightly_grade_uses_the_familys_own_slot(temp_db):
    # Astra's review, finding 2: the nightly grader read only the landing
    # hour. A 7:00 family whose letter landed at 7:40 (11:40 UTC) keeps its
    # 7:00 row, exactly as the send-time check does.
    html = _letter(_section('Today'), _row('Drop-off', 'Sat, Sep 26', '7:00 AM'))
    uid = _seed(temp_db, 'c@example.com', {'r3': html}, sent_at='2026-09-26 11:40:00')
    with temp_db._connection() as conn:
        conn.execute("UPDATE users SET digest_time = '07:00' WHERE id = ?", (uid,))
        conn.commit()
    rows = lsn.sent_rows(temp_db, *lsn.day_bounds_utc(date(2026, 9, 26)))
    assert rows and rows[0]['digest_time'] == '07:00'
    rec = lsn.grade_row(temp_db, rows[0], fetch=_fetch({'r3': html}))
    assert 'already_happened' not in {f['rule'] for f in rec['findings']}
