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


# --------------------------- 2026-10-05: late passes and other steps count

def _window():
    now = datetime.now(timezone.utc)
    return now - timedelta(hours=1), now + timedelta(hours=1)


def test_a_late_acting_pass_that_cannot_fetch_still_sounds_the_alarm(monkeypatch):
    # The two late passes run with live_fetch=False on a REAL build. They
    # used to be recorded as non-live, so five erased dates there never
    # reached the alarm.
    import date_proof
    import oneshot_digest
    db = _db()
    monkeypatch.setenv('LETTER_DATE_PROOF', '1')
    monkeypatch.setattr(date_proof, 'prove_letter_dates',
                        lambda *a, **k: {'changed': _changes(5)})
    monkeypatch.setattr(date_proof, 'parent_fixed_rows', lambda *a: set())
    oneshot_digest._prove_one_brain_dates(
        db, 'u1', {}, [], live_fetch=False, live=True, today='2026-10-05')
    r = lca.evaluate(db, *_window())
    assert r['summary'][('date_check', 'act')]['removed'] == 5
    assert any('in one letter' in a for a in r['alarms'])


def test_a_shadow_build_with_no_fetch_is_still_not_counted(monkeypatch):
    import date_proof
    import oneshot_digest
    db = _db()
    monkeypatch.setattr(date_proof, 'prove_letter_dates',
                        lambda *a, **k: {'changed': _changes(5)})
    monkeypatch.setattr(date_proof, 'parent_fixed_rows', lambda *a: set())
    oneshot_digest._prove_one_brain_dates(
        db, 'u1', {}, [], live_fetch=False, live=False)
    assert lca.evaluate(db, *_window())['summary'] == {}


def test_the_build_day_reaches_the_date_check(monkeypatch):
    import date_proof
    import oneshot_digest
    seen = {}

    def fake(parsed, emails, **kw):
        seen.update(kw)
        return {'changed': []}
    monkeypatch.setattr(date_proof, 'prove_letter_dates', fake)
    monkeypatch.setattr(date_proof, 'parent_fixed_rows', lambda *a: set())
    oneshot_digest._prove_one_brain_dates(
        _db(), 'u1', {}, [], live_fetch=False, live=True, today='2026-10-05')
    assert seen['today'] == '2026-10-05'


def test_every_call_site_passes_the_live_build_flag():
    import re
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), 'oneshot_digest.py')).read()
    calls = re.findall(r'_prove_one_brain_dates\(\n?[^)]*?\)\n', src)
    calls = [c for c in calls if 'live_fetch' in c]
    assert len(calls) == 3
    assert all('live=persist and not strict_shadow' in c and 'today=today_iso' in c
               for c in calls)


def test_other_steps_leave_notes_that_flush_records_once():
    db = _db()
    parsed = {}
    lca.note(parsed, 'checker_undate', 'act', 'event', 'Picnic', '2026-10-09',
             None, 'date not supported', 'check')
    lca.note(parsed, 'weekday_mismatch', 'act', 'action', 'Form', '2026-10-09',
             None, 'weekday mismatch', 'finalizer')
    lca.note(parsed, 'near_term_fill', 'act', 'event', 'Game', '', '2026-10-10',
             'stated', 'letter')
    assert lca.flush(db, 'u1', parsed) == 3
    assert lca.flush(db, 'u1', parsed) == 0  # drained: never counted twice
    r = lca.evaluate(db, *_window())
    assert set(r['summary']) == {('checker_undate', 'act'),
                                 ('weekday_mismatch', 'act'),
                                 ('near_term_fill', 'act')}
    assert r['summary'][('near_term_fill', 'act')]['moved'] == 1
    text = '\n'.join(lca.lines(r))
    assert 'The pre-send checker changed 1 dates' in text
    assert 'The near-term date fill changed 1 dates' in text


def test_five_checker_undates_in_one_letter_alarm():
    db = _db()
    parsed = {}
    for i in range(5):
        lca.note(parsed, 'checker_undate', 'act', 'event', f'E{i}',
                 '2026-10-09', None, 'date not supported', 'check')
    lca.flush(db, 'u1', parsed)
    assert any('the pre-send checker changed 5 dates in one letter' in a
               for a in lca.evaluate(db, *_window())['alarms'])


def test_apply_check_actions_notes_each_erased_date_by_step():
    import oneshot_digest as od
    parsed = {'events': [
        {'title': 'Spring picnic', 'date': '2026-10-09', 'child': 'Mara'},
        {'title': 'Round-up row', 'date': '2026-10-10', 'child': 'Mara'},
        {'title': 'Wrong weekday', 'date': '2026-10-11', 'child': 'Mara'},
        {'title': 'Already undated', 'date': '', 'child': 'Mara'}],
        'action_items': []}
    flags = [
        {'idx': 0, 'kind': 'event', 'title': 'Spring picnic', 'action': 'undate',
         'cls': 'date_suspect', 'reason': 'no support'},
        {'idx': 1, 'kind': 'event', 'title': 'Round-up row', 'action': 'undate',
         'cls': 'roundup_source_not_evidence', 'reason': 'round-up'},
        {'idx': 2, 'kind': 'event', 'title': 'Wrong weekday', 'action': 'undate',
         'cls': 'weekday_mismatch', 'reason': 'weekday'},
        {'idx': 3, 'kind': 'event', 'title': 'Already undated', 'action': 'undate',
         'cls': 'date_suspect', 'reason': 'x'}]
    od.apply_check_actions(parsed, flags)
    got = sorted((n[0], n[3]) for n in parsed['_letter_changes'])
    assert got == [('checker_undate', 'Spring picnic'),
                   ('roundup_undate', 'Round-up row'),
                   ('weekday_mismatch', 'Wrong weekday')]


def test_persisting_a_live_letter_flushes_the_notes():
    import oneshot_digest as od
    import uuid
    db = _db()
    uid = db.create_user('p@example.com', str(uuid.uuid4()))
    parsed = {'events': [], 'action_items': []}
    lca.note(parsed, 'checker_undate', 'act', 'event', 'Picnic', '2026-10-09',
             None, 'x', 'check')
    od.persist_one_brain_letter(db, uid, parsed, 'https://dailynest.io')
    assert ('checker_undate', 'act') in lca.evaluate(db, *_window())['summary']
    assert '_letter_changes' not in parsed


def test_the_near_term_fill_notes_a_real_fill_only(monkeypatch):
    import missing_dates
    em = {'gmail_id': 'g1', 'date': 'Mon, 28 Sep 2026 09:00:00 -0400',
          'subject': 'Games', 'body': 'Game 1 vs Yonkers Force is on Saturday, October 3 at 10am.'}
    row = {'title': 'Game 1 vs Yonkers Force', 'date': '', 'gmail_id': 'g1'}
    monkeypatch.setattr(missing_dates, 'guard_enabled', lambda: False)
    parsed = {'events': [dict(row)], 'action_items': []}
    missing_dates.recover_missing_dates(parsed, [em], today_iso='2026-09-28')
    assert '_letter_changes' not in parsed  # watch-only: nothing happened
    monkeypatch.setattr(missing_dates, 'guard_enabled', lambda: True)
    parsed = {'events': [dict(row)], 'action_items': []}
    missing_dates.recover_missing_dates(parsed, [em], today_iso='2026-09-28')
    assert [n[0] for n in parsed['_letter_changes']] == ['near_term_fill']
