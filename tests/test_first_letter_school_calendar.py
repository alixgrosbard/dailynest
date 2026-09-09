"""First-letter hunt for a published school year calendar."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import school_calendar as sc
import oneshot_digest
from database import Database
from tests.test_school_calendar import _fake_claude


def _db(tmp):
    return Database(db_path=os.path.join(tmp, 'cal.db'))


def _family(db, school='Keewaydin Elementary', kid='August'):
    uid = db.create_user('emily@example.com', 'g-emily', 'Emily')
    db.add_child(uid, kid, school=school)
    children = [c for c in (db.get_user_children(uid) or []) if c.get('name')]
    return uid, children


def _history(db, uid, n):
    with db._connection() as conn:
        for _ in range(n):
            conn.execute(
                "INSERT INTO digest_history (user_id, sent_at, subject) "
                "VALUES (?, datetime('now'), 'briefing')",
                (uid,))


YOM_DATES = [
    {'date': '2026-09-21', 'title': 'Yom Kippur', 'kind': 'no_school'},
    {'date': '2026-10-15', 'title': 'MEA', 'kind': 'no_school'},
]


def test_flag_off_skips_hunt(tmp_path, monkeypatch):
    monkeypatch.setenv('FIRST_LETTER_SCHOOL_CALENDAR', '0')
    db = _db(str(tmp_path))
    uid, children = _family(db)
    out = sc.ensure_first_letter_calendar(
        db, uid, children, today_iso='2026-09-09', persist=True,
        claude_call=_fake_claude(YOM_DATES))
    assert out['skipped'] == 'flag_off'
    assert out['hunted_rows'] == []


def test_email_pdf_text_extracts_closures(tmp_path):
    db = _db(str(tmp_path))
    uid, children = _family(db)
    emails = [{
        'from': 'ward@mpls.k12.mn.us',
        'subject': 'Year calendar',
        'body': (
            'PDF ATTACHMENT TEXT\n'
            'Yom Kippur - school closed September 21, 2026\n'
            'MEA - no school October 15, 2026'
        ),
    }]
    out = sc.ensure_first_letter_calendar(
        db, uid, children, emails=emails, today_iso='2026-09-09',
        persist=True, allow_web=False, claude_call=_fake_claude(YOM_DATES))
    assert out['skipped'] == ''
    assert out['applied'] is False
    dates = {r['date']: r for r in out['hunted_rows']}
    assert dates['2026-09-21']['title'] == 'Yom Kippur - school closed'
    assert dates['2026-10-15']['kind'] == 'no_school'
    stored = db.get_school_calendar_events_for_user(
        uid, start='2026-09-09', end='2026-11-01')
    assert stored == [] or not any(
        r['date'][:10] == '2026-09-21' for r in stored)


def test_no_school_on_kids_skips(tmp_path):
    db = _db(str(tmp_path))
    uid = db.create_user('parent@example.com', 'g-p', 'Pat')
    db.add_child(uid, 'Sam')
    children = db.get_user_children(uid)
    out = sc.ensure_first_letter_calendar(
        db, uid, children, today_iso='2026-09-09', persist=True)
    assert out['skipped'] == 'no_school'


def test_already_covered_skips(tmp_path):
    db = _db(str(tmp_path))
    uid, children = _family(db)
    sc.apply_dates(
        db, 'Keewaydin Elementary', 'Keewaydin Elementary',
        [
            {'date': '2026-09-21', 'title': 'Yom Kippur - school closed',
             'kind': 'no_school'},
            {'date': '2026-10-15', 'title': 'MEA - school closed',
             'kind': 'no_school'},
        ],
        source='web')
    out = sc.ensure_first_letter_calendar(
        db, uid, children, today_iso='2026-09-09', persist=True,
        claude_call=_fake_claude(YOM_DATES))
    assert out['skipped'] == 'already_covered'
    assert out['hunted_rows'] == []


def test_adult_service_without_school_closed_is_not_applied(tmp_path):
    db = _db(str(tmp_path))
    uid, children = _family(db)
    emails = [{
        'from': 'office@mpls.k12.mn.us',
        'subject': 'High holidays',
        'body': 'PDF ATTACHMENT TEXT Yom Kippur morning service tickets',
    }]
    dates = [{
        'date': '2026-09-21',
        'title': 'Yom Kippur morning service',
        'kind': 'no_school',
    }]
    out = sc.ensure_first_letter_calendar(
        db, uid, children, emails=emails, today_iso='2026-09-09',
        persist=True, allow_web=False, claude_call=_fake_claude(dates))
    assert out['hunted_rows'] == []
    assert out['skipped'] == 'nothing_found'


def test_two_history_rows_skip_hunt(tmp_path):
    db = _db(str(tmp_path))
    uid, children = _family(db)
    _history(db, uid, 2)
    out = sc.ensure_first_letter_calendar(
        db, uid, children, today_iso='2026-09-09', persist=True,
        claude_call=_fake_claude(YOM_DATES))
    assert out['skipped'] == 'not_first_letters'


def test_new_user_is_within_first_letters(tmp_path):
    db = _db(str(tmp_path))
    uid, children = _family(db)
    emails = [{
        'from': 'info@mpls.k12.mn.us',
        'body': 'PDF ATTACHMENT TEXT no school Yom Kippur',
    }]
    out = sc.ensure_first_letter_calendar(
        db, uid, children, emails=emails, today_iso='2026-09-09',
        persist=False, allow_web=False, claude_call=_fake_claude(YOM_DATES))
    assert out['skipped'] == ''
    assert len(out['hunted_rows']) >= 2
    assert out['applied'] is False


def test_guess_domain_keewaydin():
    assert sc.guess_domain('Keewaydin Elementary') == 'mpls.k12.mn.us'
    assert sc.guess_domain('Lake Nokomis Keewaydin') == 'mpls.k12.mn.us'
    assert sc.hunt_guess_domain('Keewaydin Elementary') == 'mpls.k12.mn.us'
    assert sc.hunt_guess_domain('Camp Keewaydin') == ''
    assert 'mpls.k12.mn.us' in sc.SCHOOL_CALENDAR_PAGES
    assert sc.SCHOOL_CALENDAR_PAGES['mpls.k12.mn.us'][0].endswith('/calendars')


def test_k12_sender_domain_from_mail():
    emails = [{'from': 'Principal Ward <ward@mpls.k12.mn.us>'}]
    domains = sc.school_domains_from_mail(emails, 'Keewaydin Elementary')
    assert 'mpls.k12.mn.us' in domains
    gmail = sc.school_domains_from_mail(
        [{'from': 'mom@gmail.com'}], 'Unknown School')
    assert 'gmail.com' not in gmail


def test_web_html_applies_on_first_letter_not_fleet_discover(
        tmp_path, monkeypatch):
    db = _db(str(tmp_path))
    uid, children = _family(db)

    html = (
        '<html><body><h1>2026-27 Student Calendar</h1>'
        '<p>September 21, 2026 - Yom Kippur - school closed</p>'
        '<p>October 15, 2026 - MEA - no school</p>'
        '</body></html>'
    )

    def fake_get(url):
        return html, 'text/html', ''

    monkeypatch.setattr(sc, 'fetch_document_text',
                        lambda url, http_get=None: (html, 'ok'))

    out = sc.ensure_first_letter_calendar(
        db, uid, children, emails=[], today_iso='2026-09-09',
        persist=True, allow_web=True, http_get=fake_get,
        claude_call=_fake_claude(YOM_DATES))
    assert len(out['hunted_rows']) >= 2
    assert out['applied'] is False
    stored = db.get_school_calendar_events_for_user(
        uid, start='2026-09-09', end='2026-11-01')
    assert not any(r['date'][:10] == '2026-09-21' for r in (stored or []))

    # Fleet discover still parks PDF/HTML as needs_user.
    db2 = _db(str(tmp_path) + '-fleet')
    uid2 = db2.create_user('pat@example.com', 'g-dal', 'Pat')
    db2.add_child(uid2, 'Sam', school='The Dalton School')

    def fake_fetch(url, http_get=None):
        if str(url).endswith('.pdf'):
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
        db2, 'The Dalton School', domain='dalton.org',
        execute=True, http_get=fake_ics, claude_call=_fake_claude(),
        as_of='2026-08-15')
    assert result['outcome'] == 'found_pdf'
    assert result['stored'] is False
    cal = db2.get_school_calendar_by_key(sc.school_key('The Dalton School'))
    assert cal['status'] == 'needs_user'


def test_hunted_days_merge_with_spine_off(tmp_path, monkeypatch):
    monkeypatch.delenv('SCHOOL_CALENDAR_SPINE', raising=False)
    db = _db(str(tmp_path))
    uid, children = _family(db)
    hunted = sc._filter_hunted_rows(
        YOM_DATES, school_name='Keewaydin Elementary',
        source_url='https://mpls.k12.mn.us/calendars')
    parsed = {'events': [], 'action_items': []}
    user_ctx = {'hunted_school_days': hunted, 'timezone': 'America/Chicago'}
    out = sc.merge_published_school_days(
        parsed, children, '2026-09-09', user_ctx=user_ctx)
    titles = [e['title'] for e in out['events']]
    assert any('Yom Kippur' in t for t in titles)
    yom = next(e for e in out['events'] if 'Yom Kippur' in e['title'])
    assert yom['child'] == 'August'
    assert yom['_school_calendar'] is True
    assert yom['source_url'] == 'https://mpls.k12.mn.us/calendars'


def test_recover_injects_hunted_rows(tmp_path):
    db = _db(str(tmp_path))
    uid, children = _family(db)
    hunted = sc._filter_hunted_rows(
        YOM_DATES, school_name='Keewaydin Elementary')
    parsed = oneshot_digest.recover_published_school_days(
        {'events': [], 'action_items': []}, children, '2026-09-09',
        user_ctx={'hunted_school_days': hunted})
    assert any(e.get('date') == '2026-09-21' for e in parsed['events'])


def test_half_day_is_not_rewritten_as_school_closed():
    rows = sc._filter_hunted_rows([
        {'date': '2026-10-01', 'title': 'Early release', 'kind': 'half_day'},
        {'date': '2026-10-02', 'title': 'Parent-Teacher Conferences',
         'kind': 'conference'},
        {'date': '2026-09-21', 'title': 'Yom Kippur', 'kind': 'no_school'},
    ], school_name='Keewaydin Elementary')
    by_date = {r['date']: r for r in rows}
    assert by_date['2026-10-01']['title'] == 'Early release'
    assert 'school closed' not in by_date['2026-10-02']['title'].lower()
    assert by_date['2026-09-21']['title'] == 'Yom Kippur - school closed'


def test_holiday_boutique_is_not_a_closure():
    rows = sc._filter_hunted_rows([
        {'date': '2026-11-20', 'title': 'Holiday Boutique', 'kind': 'no_school'},
        {'date': '2026-10-15', 'title': 'MEA', 'kind': 'no_school'},
    ], school_name='Keewaydin Elementary')
    titles = [r['title'] for r in rows]
    assert not any('Boutique' in t for t in titles)
    assert any('MEA' in t for t in titles)


def test_strict_shadow_skips_hunt(tmp_path):
    db = _db(str(tmp_path))
    uid, children = _family(db)
    ctx = oneshot_digest.hunt_first_letter_school_days(
        db, uid, children, [], '2026-09-09', persist=True,
        strict_shadow=True)
    assert 'hunted_school_days' not in ctx
