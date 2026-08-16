"""School calendar spine: ICS parse, classify, Remember, coverage, OFF identical."""
import json
import os
import sys
from datetime import datetime
from unittest.mock import MagicMock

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


def test_click_here_near_calendar_is_found():
    """Ramapo-style: opaque href, 'Click here', calendar in the window."""
    body = (
        'The 2026-27 school calendar is ready. '
        '<a href="https://www.dalton.org/news/summer-update">Click here</a> '
        'to view it.'
    )
    urls = sc.find_calendar_page_urls(body)
    assert any('summer-update' in u for u in urls)


def test_click_here_without_calendar_is_ignored():
    body = (
        'Sale ends Friday. '
        '<a href="https://shop.example.com/promo">Click here</a>.'
    )
    urls = sc.find_calendar_page_urls(body)
    assert urls == []


def test_env_may_only_narrow(monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '1')
    assert sc.enabled_for('alixgrosbard@gmail.com') is True
    assert sc.enabled_for('beckykatzdavis@gmail.com') is False
    monkeypatch.setenv('SCHOOL_CALENDAR_ACCOUNTS', 'beckykatzdavis@gmail.com')
    assert sc.enabled_for('alixgrosbard@gmail.com') is False


# ---------------------------------------------------------------------------
# Gap C — PDF ingest + coverage sweep
# ---------------------------------------------------------------------------

HM_DATES = [
    {'date': '2026-09-07', 'title': 'Labor Day - school closed',
     'kind': 'no_school'},
    {'date': '2026-11-25', 'title': 'Conference day', 'kind': 'conference'},
]


def _fake_claude(dates=None):
    payload = {'dates': dates or HM_DATES}

    def _call(_prompt):
        return json.dumps(payload)
    return _call


def test_looks_like_calendar_pdf_matches_hints():
    assert sc.looks_like_calendar_pdf(
        'https://school.org/files/2026-27-school-year-calendar.pdf') is True
    assert sc.looks_like_calendar_pdf(
        'https://school.org/docs/important-dates.pdf') is True
    assert sc.looks_like_calendar_pdf(
        'https://school.org/x.pdf', 'Year at a glance') is True
    assert sc.looks_like_calendar_pdf(
        'https://school.org/lunch-menu.pdf') is False
    assert sc.looks_like_calendar_pdf(
        'https://school.org/calendar') is False


def test_find_calendar_pdfs_from_body_and_attachment_marker():
    body = (
        'See <a href="https://www.horacemann.org/files/2026-27-calendar.pdf">'
        'School year calendar</a> and [Important Dates.pdf]'
    )
    found = sc.find_calendar_pdfs(body)
    assert any('2026-27-calendar.pdf' in u for u in found)
    assert any('Important Dates.pdf' in u for u in found)


def test_ingest_document_dry_does_not_store(tmp_path):
    db = _db(str(tmp_path))
    result = sc.ingest_document(
        db, 'Horace Mann School', 'Labor Day school closed',
        school_name='Horace Mann School', apply=False,
        claude_call=_fake_claude())
    assert result['applied'] is False
    assert result['n_structure'] >= 1
    assert db.get_school_calendar_by_key(sc.school_key('Horace Mann School')) is None


def test_horace_mann_pdf_ingest_reaches_active(tmp_path):
    """Gap C acceptance: a school other than the ECFS preset reaches active."""
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-hm', 'Alix')
    db.add_child(uid, 'Jack', school='Horace Mann School')
    result = sc.ingest_document(
        db, 'Horace Mann School',
        '2026-27 calendar. Labor Day school closed. Conference day Nov 25.',
        school_name='Horace Mann School', apply=True, source='pdf',
        claude_call=_fake_claude())
    assert result['applied'] is True
    cal = result['calendar']
    assert cal['status'] == 'active'
    assert cal['source'] == 'pdf'
    assert cal['school_key'] == sc.school_key('Horace Mann School')
    assert cal['school_key'] != sc.school_key('ECFS')
    rows = db.school_calendar_coverage()
    match = [r for r in rows if r['school_key'] == cal['school_key']]
    assert match and match[0]['covered'] is True


def test_yearless_dates_resolve_to_school_year_in_progress():
    as_of = '2026-08-15'
    sept = sc._coerce_extracted_row(
        {'date': 'September 10', 'title': 'First day of school'}, as_of=as_of)
    jan = sc._coerce_extracted_row(
        {'date': 'January 18', 'title': 'MLK - school closed'}, as_of=as_of)
    bad = sc._coerce_extracted_row(
        {'date': 'February 30', 'title': 'Nope - school closed'}, as_of=as_of)
    assert sept['date'] == '2026-09-10'
    assert jan['date'] == '2027-01-18'
    assert bad is None


def test_discover_pdf_never_auto_applies(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-dal', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')

    def fake_fetch(url, http_get=None):
        if url.endswith('.pdf'):
            return 'Labor Day school closed September 7', 'ok'
        return (
            '<a href="https://www.dalton.org/files/school-year-calendar.pdf">'
            '2026-27 school year</a>',
            'ok',
        )

    monkeypatch.setattr(sc, 'fetch_document_text', fake_fetch)

    def fake_ics(url):
        return '<html>login</html>', 'text/html', ''

    result = sc.discover_school(
        db, 'The Dalton School', domain='dalton.org',
        execute=True, http_get=fake_ics, claude_call=_fake_claude(),
        as_of='2026-08-15', scrape_gmail=False)
    assert result['outcome'] == 'found_pdf'
    assert result['stored'] is False
    cal = db.get_school_calendar_by_key(sc.school_key('The Dalton School'))
    assert cal is not None
    assert cal['status'] == 'needs_user'
    assert cal['source'] == 'pdf'


def test_sweep_dry_reports_without_storing(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-sw', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')
    seen = []

    def fake_discover(*_a, **k):
        seen.append(bool(k.get('execute')))
        return {
            'school': 'The Dalton School',
            'school_key': sc.school_key('The Dalton School'),
            'outcome': 'nothing',
            'stored': False,
        }

    monkeypatch.setattr(sc, 'discover_school', fake_discover)
    out = sc.sweep_uncovered(db, execute=False, limit=5)
    assert out['execute'] is False
    assert out['n_swept'] >= 1
    assert seen and seen[0] is False
    assert 'nothing' in (out.get('by_outcome') or {})
    assert db.get_school_calendar_by_key(
        sc.school_key('The Dalton School')) is None


def test_sweep_stores_ics_with_structure_not_ecfs(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-hm2', 'Pat')
    db.add_child(uid, 'Sam', school='Horace Mann School')
    ics = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260907
SUMMARY:Labor Day - school closed
UID:hm-labor
END:VEVENT
END:VCALENDAR
"""

    def fake_ics(url):
        if 'horacemann' in url:
            return ics, 'text/calendar', ''
        return '<html></html>', 'text/html', ''

    result = sc.discover_school(
        db, 'Horace Mann School', domain='horacemann.org',
        execute=True, http_get=fake_ics, scan_pdfs=False, scrape_gmail=False)
    assert result['outcome'] == 'found_feed'
    assert result['stored'] is True
    cal = result['calendar']
    assert cal['status'] == 'active'
    assert cal['school_key'] != sc.school_key('ECFS')


CLOSURE_ICS = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260907
SUMMARY:Labor Day - school closed
UID:dalton-labor
END:VEVENT
END:VCALENDAR
"""


def test_discover_email_ics_stores_email_link(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-em', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')

    monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [
        ('census:kyle',
         'Please resubscribe webcal://www.dalton.org/closures.ics thanks'),
    ])

    def fake_ics(url):
        if 'closures.ics' in url:
            return CLOSURE_ICS, 'text/calendar', ''
        return '<html>login</html>', 'text/html', ''

    result = sc.discover_school(
        db, 'The Dalton School', domain='dalton.org', user_id=uid,
        execute=True, http_get=fake_ics, scan_pdfs=False, scrape_gmail=False)
    assert result['outcome'] == 'found_feed'
    assert result['stored'] is True
    cal = result['calendar']
    assert cal['source'] == 'email_link'
    assert cal['status'] == 'active'
    assert 'closures.ics' in (cal.get('feed_url') or '')


def test_discover_follows_click_here_html_to_ics(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-ram', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')

    monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [
        ('census:1',
         'The school calendar is up. '
         '<a href="https://www.dalton.org/news/summer-update">Click here</a>.'),
    ])

    def fake_ics(url):
        if url.endswith('closures.ics'):
            return CLOSURE_ICS, 'text/calendar', ''
        return '<html></html>', 'text/html', ''

    def fake_doc(url, http_get=None):
        if 'summer-update' in url:
            return (
                'Subscribe at https://www.dalton.org/closures.ics',
                'ok',
            )
        return '', 'skip'

    monkeypatch.setattr(sc, 'fetch_document_text', fake_doc)

    result = sc.discover_school(
        db, 'The Dalton School', domain='dalton.org', user_id=uid,
        execute=True, http_get=fake_ics, scan_pdfs=False, scrape_gmail=False)
    assert result['outcome'] == 'found_feed'
    assert result['stored'] is True
    assert result['calendar']['source'] == 'email_link'
    assert result['winner']['via'] == 'https://www.dalton.org/news/summer-update'


def test_discover_html_dates_never_auto_applies(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-html', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')

    monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [
        ('census:1',
         'See the calendar at https://www.dalton.org/academic-calendar'),
    ])

    def fake_ics(_url):
        return '<html>not ics</html>', 'text/html', ''

    def fake_doc(url, http_get=None):
        if 'academic-calendar' in url:
            return (
                'Academic calendar. Labor Day school closed September 7.',
                'ok',
            )
        return '', 'skip'

    monkeypatch.setattr(sc, 'fetch_document_text', fake_doc)

    result = sc.discover_school(
        db, 'The Dalton School', domain='dalton.org', user_id=uid,
        execute=True, http_get=fake_ics, scan_pdfs=False,
        claude_call=_fake_claude(), scrape_gmail=False)
    assert result['outcome'] == 'found_html'
    assert result['stored'] is False
    cal = db.get_school_calendar_by_key(sc.school_key('The Dalton School'))
    assert cal is not None
    assert cal['status'] == 'needs_user'


# ---------------------------------------------------------------------------
# Live Gmail hunt when a school has no stored calendar
# ---------------------------------------------------------------------------

def test_gmail_calendar_queries_include_domain():
    qs = sc.gmail_calendar_queries('dalton.org', days=365)
    assert len(qs) == 2
    assert 'filename:ics' in qs[0]
    assert 'from:dalton.org' in qs[1]
    assert 'newer_than:365d' in qs[0]


def test_inline_ics_blocks_extracts_vcalendar():
    blocks = sc.inline_ics_blocks('hello\n' + CLOSURE_ICS + '\nbye')
    assert len(blocks) == 1
    assert 'BEGIN:VCALENDAR' in blocks[0]
    assert sc._n_structure(sc.parse_ics(blocks[0])) >= 1


def test_gmail_scrape_finds_ics_after_census_miss(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-scrape', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')
    monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [])
    calls = []

    def fake_fetch(user_id, queries, max_messages=20):
        calls.append((user_id, list(queries), max_messages))
        return [{
            'gmail_id': 'm1',
            'label': 'gmail:m1',
            'text': 'Please subscribe webcal://www.dalton.org/closures.ics',
        }]

    def fake_ics(url):
        if 'closures.ics' in url:
            return CLOSURE_ICS, 'text/calendar', ''
        return '<html>login</html>', 'text/html', ''

    dry = sc.discover_school(
        db, 'The Dalton School', domain='dalton.org', user_id=uid,
        execute=False, http_get=fake_ics, scan_pdfs=False,
        scrape_gmail=True, gmail_fetch=fake_fetch)
    assert dry['gmail_scraped'] is True
    assert dry['stored'] is False
    assert dry['outcome'] == 'found_feed'
    assert db.get_school_calendar_by_key(
        sc.school_key('The Dalton School')) is None

    result = sc.discover_school(
        db, 'The Dalton School', domain='dalton.org', user_id=uid,
        execute=True, http_get=fake_ics, scan_pdfs=False,
        scrape_gmail=True, gmail_fetch=fake_fetch)
    assert calls and calls[0][0] == uid
    assert result['stored'] is True
    cal = result['calendar']
    assert cal['source'] == 'email_link'
    assert cal['status'] == 'active'
    assert 'closures.ics' in (cal.get('feed_url') or '')


def test_gmail_inline_ics_stores_without_http(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-inline', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')
    monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [])

    def fake_fetch(user_id, queries, max_messages=20):
        return [{
            'gmail_id': 'm9',
            'label': 'gmail:m9',
            'text': 'School year attached.\n' + CLOSURE_ICS,
        }]

    result = sc.discover_school(
        db, 'The Dalton School', domain='dalton.org', user_id=uid,
        execute=True, http_get=lambda _u: ('<html></html>', 'text/html', ''),
        scan_pdfs=False, scrape_gmail=True, gmail_fetch=fake_fetch)
    assert result['stored'] is True
    assert result['calendar']['source'] == 'email_link'
    assert (result['calendar'].get('feed_url') or '').startswith('gmail:inline:')
    assert result['winner']['outcome'] == 'inline_ics'


def test_covered_school_does_not_scrape_gmail(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-cov', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')
    sc.apply_dates(
        db, 'The Dalton School', 'The Dalton School',
        [{'date': '2026-09-07', 'title': 'Labor Day - school closed',
          'kind': 'no_school'}],
        source='web', feed_url='https://www.dalton.org/closures.ics')
    monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [])
    calls = []

    def fake_fetch(*_a, **_k):
        calls.append(1)
        return []

    result = sc.discover_school(
        db, 'The Dalton School', domain='dalton.org', user_id=uid,
        execute=False, http_get=lambda _u: ('<html></html>', 'text/html', ''),
        scan_pdfs=False, scrape_gmail=True, gmail_fetch=fake_fetch)
    assert calls == []
    assert result['gmail_scraped'] is False
    assert result['gmail_skipped'] == 'already_covered'


def test_gmail_scrape_off_is_census_only(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-off', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')
    monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [])
    calls = []

    def fake_fetch(*_a, **_k):
        calls.append(1)
        return [{
            'gmail_id': 'm1',
            'label': 'gmail:m1',
            'text': 'webcal://www.dalton.org/closures.ics',
        }]

    result = sc.discover_school(
        db, 'The Dalton School', domain='dalton.org', user_id=uid,
        execute=True, http_get=lambda _u: ('<html></html>', 'text/html', ''),
        scan_pdfs=False, scrape_gmail=False, gmail_fetch=fake_fetch)
    assert calls == []
    assert result['gmail_scraped'] is False
    email_links = result.get('email_links') or []
    assert not any('gmail:m1' in str(h.get('from') or '') for h in email_links)
    assert result['stored'] is False


def test_gmail_sweep_budget_skips_fetch(tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-bud', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')
    monkeypatch.setattr(sc, '_email_blobs_for_user', lambda *_a, **_k: [])
    calls = []

    def fake_fetch(*_a, **_k):
        calls.append(1)
        return []

    out = sc.sweep_uncovered(
        db, execute=False, limit=5, scrape_gmail=True,
        gmail_fetch=fake_fetch, gmail_budget={'left': 0},
        http_get=lambda _u: ('<html></html>', 'text/html', ''),
        pdf_http_get=lambda _u: ('', 'skip'))
    assert out['n_swept'] >= 1
    assert calls == []
    skipped = [r.get('gmail_skipped') for r in out.get('schools') or []]
    assert 'budget' in skipped


def test_refresh_skips_gmail_inline_feed(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-ref', 'Pat')
    db.add_child(uid, 'Sam', school='The Dalton School')
    cal = sc.apply_dates(
        db, 'The Dalton School', 'The Dalton School',
        sc.parse_ics(CLOSURE_ICS), source='email_link',
        feed_url='gmail:inline:m9')
    fetched = []

    def fake_ics(url):
        fetched.append(url)
        return CLOSURE_ICS, 'text/calendar', ''

    out = sc.refresh_for_user(db, uid, http_get=fake_ics)
    assert fetched == []
    assert out['skipped'] >= 1
    assert db.get_school_calendar(cal['id'])['feed_url'] == 'gmail:inline:m9'


# ---------------------------------------------------------------------------
# Gap D — once-only assurance + change history
# ---------------------------------------------------------------------------

def test_initial_load_records_no_changes():
    assert sc.diff_calendar_events([], HM_DATES) == []


def test_date_move_is_one_moved_change():
    old = [{'date': '2026-11-25', 'title': 'Conference day', 'kind': 'conference'}]
    new = [{'date': '2026-12-02', 'title': 'Conference day', 'kind': 'conference'}]
    changes = sc.diff_calendar_events(old, new)
    assert len(changes) == 1
    assert changes[0]['change'] == 'moved'
    assert changes[0]['old_date'] == '2026-11-25'
    assert changes[0]['date'] == '2026-12-02'
    copy = sc.change_copy('Ethical Culture Fieldston School', changes[0])
    assert 'moved to' in copy
    assert 'Nov' in copy and 'Dec' in copy


def test_refresh_records_added_moved_removed_once(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-ch', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        [
            {'date': '2026-11-25', 'title': 'Conference day', 'kind': 'conference'},
            {'date': '2026-10-12', 'title': 'Indigenous Peoples Day - school closed',
             'kind': 'no_school'},
        ],
        source='web', feed_url='https://www.ecfs.org/calendar.ics')
    assert db.list_unreported_school_calendar_changes(cal['id']) == []

    ics_new = """BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
DTSTART;VALUE=DATE:20261202
SUMMARY:Conference day
UID:conf
END:VEVENT
BEGIN:VEVENT
DTSTART;VALUE=DATE:20260305
SUMMARY:Faculty/Staff professional development - no classes
UID:pd
END:VEVENT
END:VCALENDAR
"""

    def fake_get(url):
        return ics_new, 'text/calendar', ''

    with db._connection() as conn:
        conn.execute(
            "UPDATE school_calendars SET last_fetched_at = '2026-01-01 00:00:00' "
            "WHERE id = ?",
            (cal['id'],))
    out = sc.refresh_for_user(db, uid, http_get=fake_get)
    assert out['refreshed'] == 1
    pending = db.list_unreported_school_calendar_changes(cal['id'])
    kinds = sorted(p['change'] for p in pending)
    assert 'moved' in kinds
    assert 'removed' in kinds
    assert 'added' in kinds

    with db._connection() as conn:
        conn.execute(
            "UPDATE school_calendars SET last_fetched_at = '2026-01-01 00:00:00' "
            "WHERE id = ?",
            (cal['id'],))
    sc.refresh_for_user(db, uid, http_get=fake_get)
    pending2 = db.list_unreported_school_calendar_changes(cal['id'])
    assert len(pending2) == len(pending)


def test_announcement_copy_matches_spec():
    line = sc.announcement_copy('Ethical Culture Fieldston School', 2)
    assert line == (
        "We've got Ethical Culture Fieldston's calendar. "
        "Two days off in the next 30 days are below.")
    one = sc.announcement_copy('Ethical Culture Fieldston School', 1)
    assert 'One day off' in one
    zero = sc.announcement_copy('Ethical Culture Fieldston School', 0)
    assert 'no days off' in zero.lower()


def test_assurance_announces_once_then_silent(tmp_path, monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_ASSURANCE', '1')
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-as1', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web')
    first = sc.assurance_lines(db, uid, '2026-08-15', stamp=True)
    assert len(first) == 1
    assert "We've got" in first[0]
    assert 'calendar' in first[0]
    second = sc.assurance_lines(db, uid, '2026-08-16', stamp=True)
    assert second == []


def test_second_school_announces_separately(tmp_path, monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_ASSURANCE', '1')
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-as2', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    db.add_child(uid, 'Lucie', school='Horace Mann School')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web')
    sc.assurance_lines(db, uid, '2026-08-15', stamp=True)
    sc.apply_dates(
        db, 'Horace Mann School', 'Horace Mann School',
        HM_DATES, source='pdf')
    lines = sc.assurance_lines(db, uid, '2026-08-15', stamp=True)
    assert len(lines) == 1
    assert 'Horace Mann' in lines[0]
    assert sc.assurance_lines(db, uid, '2026-08-16', stamp=True) == []


def test_change_notice_once_then_silent(tmp_path, monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_ASSURANCE', '1')
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-as3', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        [{'date': '2026-11-25', 'title': 'Conference day', 'kind': 'conference'}],
        source='web')
    sc.assurance_lines(db, uid, '2026-08-15', stamp=True)
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        [{'date': '2026-12-02', 'title': 'Conference day', 'kind': 'conference'}],
        source='web', merge=False)
    lines = sc.assurance_lines(db, uid, '2026-08-16', stamp=True)
    assert len(lines) == 1
    assert 'moved to' in lines[0]
    assert sc.assurance_lines(db, uid, '2026-08-17', stamp=True) == []
    assert db.list_unreported_school_calendar_changes(cal['id']) == []


def test_no_calendar_renders_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '1')
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-as4', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    assert sc.assurance_lines(db, uid, '2026-08-15', stamp=True) == []
    from digest_sender import DigestSender
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._oneshot_path = True
    s._cached_user_email = 'alixgrosbard@gmail.com'
    s._v2_local_now_cache = datetime(2026, 8, 15, 7, 0, 0)
    html = s._v2_school_calendar_assurance({})
    assert html == ''
    assert "couldn't find" not in html.lower()


def test_assurance_html_flag_off_empty(monkeypatch):
    monkeypatch.delenv('SCHOOL_CALENDAR_SPINE', raising=False)
    from digest_sender import DigestSender
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=MagicMock(), user_id='u1')
    s._oneshot_path = True
    s._cached_user_email = 'alixgrosbard@gmail.com'
    assert s._v2_school_calendar_assurance({}) == ''


def test_live_stamps_shadow_does_not(tmp_path, monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '1')
    monkeypatch.setenv('SCHOOL_CALENDAR_ASSURANCE', '1')
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-as5', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web')
    from digest_sender import DigestSender
    shadow = DigestSender(
        gmail_client=MagicMock(), base_url='https://dailynest.io',
        database=db, user_id=uid)
    shadow._oneshot_path = True
    shadow._oneshot_read_only = True
    shadow._cached_user_email = 'alixgrosbard@gmail.com'
    shadow._v2_local_now_cache = datetime(2026, 8, 15, 7, 0, 0)
    html = shadow._v2_school_calendar_assurance({})
    assert 'got Ethical Culture Fieldston' in html
    assert 'School calendar' in html
    assert sc.assurance_lines(db, uid, '2026-08-15', stamp=False)
    live = DigestSender(
        gmail_client=MagicMock(), base_url='https://dailynest.io',
        database=db, user_id=uid)
    live._oneshot_path = True
    live._cached_user_email = 'alixgrosbard@gmail.com'
    live._v2_local_now_cache = datetime(2026, 8, 15, 7, 0, 0)
    live_html = live._v2_school_calendar_assurance({})
    assert 'got Ethical Culture Fieldston' in live_html
    assert sc.assurance_lines(db, uid, '2026-08-16', stamp=False) == []


def test_reactivation_after_error_is_fresh_once(tmp_path, monkeypatch):
    monkeypatch.setenv('SCHOOL_CALENDAR_ASSURANCE', '1')
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-as6', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web')
    sc.assurance_lines(db, uid, '2026-08-15', stamp=True)
    db.touch_school_calendar(cal['id'], status='error', last_error='fetch')
    sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web')
    lines = sc.assurance_lines(db, uid, '2026-08-16', stamp=True)
    assert len(lines) == 1
    assert "We've got" in lines[0]


def test_assurance_flag_off_holds_line_and_does_not_stamp(tmp_path, monkeypatch):
    """Spine can be on; the days-off sentence stays out of mail until
    SCHOOL_CALENDAR_ASSURANCE is flipped. Must not stamp, or the intro
    is spent forever when the flag later turns on."""
    monkeypatch.setenv('SCHOOL_CALENDAR_SPINE', '1')
    monkeypatch.delenv('SCHOOL_CALENDAR_ASSURANCE', raising=False)
    db = _db(str(tmp_path))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-hold', 'Alix')
    db.add_child(uid, 'Jack', school='ECFS')
    cal = sc.apply_dates(
        db, 'ecfs.org', 'Ethical Culture Fieldston School',
        list(sc.ECFS_SHORT_CALENDAR_2026_27), source='web')
    assert sc.assurance_lines(db, uid, '2026-08-15', stamp=True) == []
    assert db.school_calendar_announced(uid, cal['id']) is False
    from digest_sender import DigestSender
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._oneshot_path = True
    s._cached_user_email = 'alixgrosbard@gmail.com'
    s._v2_local_now_cache = datetime(2026, 8, 15, 7, 0, 0)
    assert s._v2_school_calendar_assurance({}) == ''
    assert db.school_calendar_announced(uid, cal['id']) is False
