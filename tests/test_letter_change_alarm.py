"""Automatic changes to letters are counted, and a spike sounds the alarm.

Born 2026-10-05: the date check moved or erased about 70 real dates between
Sept 30 and Oct 4 and no quality check noticed, because an erased date
leaves nothing in the letter to read.
"""
import os
import tempfile
from datetime import datetime, timedelta, timezone

import letter_change_alarm as lca
from database import Database


def _db():
    return Database(db_path=os.path.join(tempfile.mkdtemp(), 't.db'))


def _changes(n_erased, n_moved=0):
    out = [('event', f'Practice {i}', '2026-10-0%d' % (i % 9 + 1), None,
            'not in email', 'window') for i in range(n_erased)]
    out += [('event', f'Ski {i}', '2027-01-17', '2026-10-02', 'differs',
             'window') for i in range(n_moved)]
    return out


def _move_recent_rows_to(db, when):
    """Re-date the rows just written (the store stamps them 'now')."""
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime(
        '%Y-%m-%d %H:%M:%S')
    with db._connection() as conn:
        conn.execute("UPDATE digest_quality_events SET created_at = ? "
                     "WHERE kind = ? AND created_at >= ?",
                     (when.strftime('%Y-%m-%d %H:%M:%S'), lca.KIND, cutoff))
        conn.commit()


NOW = datetime.now(timezone.utc)
DAY = NOW - timedelta(hours=1)


def test_nothing_changed_writes_nothing_and_reads_clean():
    db = _db()
    assert lca.record(db, 'u1', 'a@x.com', 'date_check', 'act', []) is False
    r = lca.evaluate(db, DAY, NOW + timedelta(hours=1))
    assert r['status'] == 'complete' and r['alarms'] == []
    assert lca.lines(r) == ['No automatic step moved or erased a date in any letter.']


def test_the_jen_himmel_morning_alarms_on_one_letter_alone():
    # Oct 4: one letter had two ski lessons moved and ~8 more dates erased.
    db = _db()
    lca.record(db, 'jen', 'jen@x.com', 'date_check', 'act', _changes(8, 2))
    r = lca.evaluate(db, DAY, NOW + timedelta(hours=1))
    assert any('in one letter' in a and 'jen@x.com' in a for a in r['alarms'])
    text = '\n'.join(lca.lines(r))
    assert text.startswith('ALARM:')
    assert '2 moved, 8 erased' in text


def test_a_fleet_spike_against_a_quiet_week_alarms():
    db = _db()
    for i in range(6):  # six letters, two or three dates each
        lca.record(db, f'u{i}', f'u{i}@x.com', 'date_check', 'act', _changes(2))
    r = lca.evaluate(db, DAY, NOW + timedelta(hours=1))
    assert any('12 dates in 6 letters' in a for a in r['alarms'])


def test_a_usual_day_does_not_alarm():
    db = _db()
    # A week of ~12 changes a day is the baseline...
    for back in range(1, 8):
        for i in range(6):
            lca.record(db, f'u{i}', '', 'date_check', 'act', _changes(2))
        _move_recent_rows_to(db, NOW - timedelta(days=back))
    # ...so a 12-change day is normal.
    for i in range(6):
        lca.record(db, f'u{i}', '', 'date_check', 'act', _changes(2))
    r = lca.evaluate(db, DAY, NOW + timedelta(hours=1))
    assert r['alarms'] == []


def test_watch_only_is_reported_but_never_alarms():
    db = _db()
    lca.record(db, 'jen', '', 'date_check', 'shadow', _changes(20))
    r = lca.evaluate(db, DAY, NOW + timedelta(hours=1))
    assert r['alarms'] == []
    assert 'would have changed' in '\n'.join(lca.lines(r))


def test_non_live_builds_are_not_counted():
    db = _db()
    lca.record(db, 'jen', '', 'date_check', 'act', _changes(20), live=False)
    r = lca.evaluate(db, DAY, NOW + timedelta(hours=1))
    assert r['summary'] == {}


def test_tick_emails_once_per_day(monkeypatch):
    db = _db()
    lca.record(db, 'jen', 'jen@x.com', 'date_check', 'act', _changes(10))
    sent = []
    import notifications
    monkeypatch.setattr(notifications, 'send_alert_email',
                        lambda subj, body, **k: sent.append((subj, body)))
    now = datetime.now(timezone.utc)
    assert lca.run_alarm_tick(db, now=now)['status'] == 'sent'
    assert lca.run_alarm_tick(db, now=now)['status'] == 'already_sent'
    assert len(sent) == 1 and 'erased' in sent[0][1]


def test_kill_switch_stops_the_email(monkeypatch):
    monkeypatch.setenv('LETTER_CHANGE_ALARM', '0')
    assert lca.run_alarm_tick(_db())['status'] == 'disabled'


def test_an_unreadable_store_never_reads_as_clean():
    class Broken:
        def get_quality_events_for_days(self, *a):
            raise RuntimeError('disk gone')
    r = lca.evaluate(Broken(), DAY, NOW + timedelta(hours=1))
    assert r['status'] == 'unavailable'
    assert "couldn't" in lca.lines(r)[0]


def test_the_date_check_records_what_it_changed(monkeypatch):
    import date_proof
    import oneshot_digest
    db = _db()
    monkeypatch.setattr(date_proof, 'prove_letter_dates',
                        lambda *a, **k: {'changed': _changes(3)})
    monkeypatch.setattr(date_proof, 'parent_fixed_rows', lambda *a: set())
    oneshot_digest._prove_one_brain_dates(db, 'u1', {}, [], live_fetch=True)
    r = lca.evaluate(db, datetime.now(timezone.utc) - timedelta(hours=1),
                     datetime.now(timezone.utc) + timedelta(hours=1))
    s = r['summary'][('date_check', 'shadow')]
    assert s['removed'] == 3 and s['letters'] == 1


def test_the_business_report_leads_with_the_alarm():
    import business_report
    db = _db()
    lca.record(db, 'jen', 'jen@x.com', 'date_check', 'act', _changes(8, 2))
    changes = lca.evaluate(db, DAY, NOW + timedelta(hours=1))
    subject, html_body, text = business_report._render(
        {'report_date': '2026-10-04'}, {}, {}, letter_changes=changes)
    assert 'ALARM' in subject
    assert 'Automatic changes to letters\n• ALARM:' in text


# ------------------------------------------------------------- issue 672
# Oct 18: the alarm said "10 moved, 0 erased" when one date had moved; the
# rest were last days filled in and detail sentences dropped. And its
# footer named the date check's switch for a second-read alarm.

def _second_read_changes():
    return [
        ('event', 'PS9: Parent/Teacher Conferences', '2026-11-05', '2026-11-02',
         'correct_date: date stated in the email', 'original'),
        ('event', 'Pace Academy: ERB Testing', None, '2026-10-29',
         'set_end: span stated in the email', 'original'),
        ('event', 'PS. 102: Book Fair', None, '09:05',
         'set_time: time stated in the email', 'original'),
        ('event', 'Super Soccer Stars: no class', 'No class this Sunday.', '(dropped)',
         'drop_detail: stale relative phrase', 'original'),
        ('action', 'Close windows', 'Do this Monday.', '(dropped)',
         'drop_detail: stale relative phrase', 'original'),
    ]


def test_a_dropped_sentence_and_a_filled_day_are_not_moved_dates():
    db = _db()
    lca.record(db, 'u1', 'u1@x.com', 'second_read', 'act', _second_read_changes())
    r = lca.evaluate(db, DAY, NOW + timedelta(hours=1))
    s = r['summary'][('second_read', 'act')]
    assert (s['moved'], s['removed'], s['filled'], s['details']) == (1, 0, 2, 2)
    text = '\n'.join(lca.lines(r))
    assert '5 dates or details in 1 letters' in text
    assert '1 moved, 0 erased, 2 filled in, 2 detail sentences dropped' in text
    assert any('in one letter' in a for a in r['alarms'])


def test_the_alarm_names_the_switch_for_the_step_that_fired(monkeypatch):
    import notifications
    sent = []
    monkeypatch.setattr(notifications, 'send_alert_email',
                        lambda subject, body, **k: sent.append(body))
    db = _db()
    for i in range(4):
        lca.record(db, f'u{i}', f'u{i}@x.com', 'second_read', 'act',
                   _second_read_changes())
    assert lca.run_alarm_tick(db)['status'] == 'sent'
    assert 'DATE_SECOND_READ=shadow' in sent[0]
    assert 'LETTER_DATE_PROOF' not in sent[0]
