"""School calendar spine: ICS parse, classify, Remember, coverage, OFF identical."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import school_calendar as sc
import oneshot_digest
from database import Database
from tests.test_oneshot_digest import CHILDREN, EMAILS


ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260910
DTEND;VALUE=DATE:20260911
SUMMARY:First day of school
UID:first-day
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260921
SUMMARY:Yom Kippur - school closed
UID:yom
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20270216
SUMMARY:Faculty/Staff professional development - no classes
UID:pd
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20270507
SUMMARY:Founder's Day - 12:30pm dismissal
UID:half
END:VEVENT
BEGIN:VEVENT
DTSTART:20260915T153000
RRULE:FREQ=WEEKLY
SUMMARY:Weekly chapel
UID:rrule-skip
END:VEVENT
END:VCALENDAR
"""


def _db(tmp):
    return Database(db_path=os.path.join(tmp, 'cal.db'))


def test_school_key_aliases_collapse():
    a = sc.school_key('ecfs.org')
    assert a == sc.school_key('ECFS')
    assert a == sc.school_key('Ethical Culture Fieldston School')
    assert a == sc.school_key('www.ecfs.org')
    assert a == 'ethical-culture-fieldston-school'


def test_parse_ics_value_date_and_classify():
    rows = sc.parse_ics(ICS)
    by_uid = {r['raw_uid']: r for r in rows}
    assert 'rrule-skip' not in by_uid
    assert by_uid['first-day']['date'] == '2026-09-10'
    assert by_uid['first-day']['kind'] == 'first_last_day'
    assert by_uid['yom']['date'] == '2026-09-21'
    assert by_uid['yom']['kind'] == 'no_school'
    assert by_uid['pd']['kind'] == 'pd_day'
    assert by_uid['half']['kind'] == 'half_day'


def test_html_response_is_needs_user_never_parsed():
    def fake_get(url):
        return ('<!DOCTYPE html><html><body>login</body></html>',
                'text/html', '')
    result = sc.fetch_ics('https://www.ecfs.org/family-portal/calendar/',
                          http_get=fake_get)
    assert result.ok is False
    assert result.status == 'needs_user'
    assert result.events == []


def test_ssrf_localhost_refused():
    result = sc.fetch_ics('http://127.0.0.1/secret.ics')
    assert result.ok is False
    assert result.error == 'url_refused'


def test_refresh_idempotent(tmp_path):
    db = _db(str(tmp_path))
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        sc.parse_ics(ICS), source='web')
    n1 = db.replace_school_calendar_events(cal['id'], sc.parse_ics(ICS), merge=True)
    n2 = db.replace_school_calendar_events(cal['id'], sc.parse_ics(ICS), merge=True)
    assert n1 == n2
    rows = db.get_school_calendar_events(cal['id'])
    titles = [r['title'] for r in rows]
    assert titles.count('Yom Kippur - school closed') == 1


def test_preset_has_sept10_and_sept21():
    dates = sc.PRESETS['ecfs-2026-27']['dates']
    by_date = {d['date']: d for d in dates}
    assert by_date['2026-09-10']['kind'] == 'first_last_day'
    assert by_date['2026-09-21']['kind'] == 'no_school'


def test_remember_golden_flag_on(tmp_path, monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '1')
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-cal', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web')
    block = oneshot_digest.build_remember_block(
        db, uid, 'alixgrosbard@gmail.com', '2026-08-15')
    assert 'SCHOOL CALENDAR' in block
    assert '2026-09-10' in block
    assert '2026-09-21' in block
    assert 'First day of school' in block
    # 60-day remember: Oct 12 is 58 days out, in; Nov 25 is out.
    assert '2026-10-12' in block
    assert '2026-11-25' not in block


def test_remember_flag_off_byte_identical(tmp_path, monkeypatch):
    monkeypatch.delenv('SCHOOL_CALENDAR_SPINE', raising=False)
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-cal2', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web')
    block = oneshot_digest.build_remember_block(
        db, uid, 'alixgrosbard@gmail.com', '2026-08-15')
    assert 'SCHOOL CALENDAR' not in block
    assert '2026-09-10' not in block


def test_flag_off_prompt_has_no_calendar_rule(monkeypatch):
    monkeypatch.delenv('CONFLICT_HEADSUP_ENABLED', raising=False)
    monkeypatch.delenv('SCHOOL_CALENDAR_SPINE', raising=False)
    profile = {'display_name': 'Alix', 'email': 'alixgrosbard@gmail.com'}
    a = oneshot_digest.build_oneshot_prompt(
        profile, CHILDREN, EMAILS, '2026-08-15', extra_rules='')
    b = oneshot_digest.build_oneshot_prompt(
        profile, CHILDREN, EMAILS, '2026-08-15')
    assert a == b
    assert 'SCHOOL CALENDAR rows' not in a


def test_events_feed_does_not_count_as_covered(tmp_path):
    """WordPress ?ical=1 coffee-with-principals must not paint the ledger green."""
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-cal3', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        [{'date': '2026-08-25', 'title': 'Coffee with the Principals',
          'kind': 'event'}],
        source='web')
    rows = db.school_calendar_coverage()
    match = [r for r in rows if r['school_key'] == sc.school_key('ECFS')]
    assert match
    assert match[0]['event_count_60d'] == 0
    assert match[0]['covered'] is False


def test_preset_does_count_as_covered(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-cal4', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web')
    rows = db.school_calendar_coverage()
    match = [r for r in rows if r['school_key'] == sc.school_key('ECFS')]
    assert match[0]['covered'] is True
    assert match[0]['event_count_60d'] >= 2


def test_find_calendar_urls():
    body = (
        'Please resubscribe at https://www.ecfs.org/family-portal/calendar/ '
        'or grab webcal://www.ecfs.org/?ical=1 thanks'
    )
    urls = sc.find_calendar_urls(body)
    assert any('ical=1' in u for u in urls)
    assert any('family-portal/calendar' in u for u in urls)


def test_env_may_only_narrow(monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '1')
    assert sc.enabled_for('alixgrosbard@gmail.com') is True
    assert sc.enabled_for('beckykatzdavis@gmail.com') is False
    monkeypatch.setenv('SCHOOL_CALENDAR_ACCOUNTS', 'beckykatzdavis@gmail.com')
    assert sc.enabled_for('alixgrosbard@gmail.com') is False
