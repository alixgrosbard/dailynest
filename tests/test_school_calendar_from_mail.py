"""The calendar a school mailed the family comes first.

Alix, 2026-10-20: "Every user is a parent who gets school emails" and "We
should be looking through school emails first. We built the public
calendar search tool in the event that the customer doesn't have school
dates in their email." Before the school's website, the live lookup
searches this family's Gmail for the school's own calendar mail this
school year (a PDF attached to a welcome letter, an
"important dates" email, a ParentSquare post) and reads it like a calendar
PDF, under the same trust floor. Only mail the school SENT counts: its own
domain, or a platform post whose From name is the school. Offline: sqlite
on tmp, fake mail, fake model.
"""
import json
import os

import school_calendar as sc
from database import Database

TODAY = '2026-10-20'

CALENDAR_MAIL = (
    '2026-2027 School Calendar. Important dates for families. '
    'Nov 3 Election Day - no school. Nov 25-27 Thanksgiving break - school '
    'closed. Dec 21 - Jan 1 Winter break - school closed. Jan 18 MLK Day - '
    'no school. Mar 22-26 Spring break - school closed.')

MODEL_DATES = {'dates': [
    {'date': '2026-11-03', 'title': 'Election Day - no school', 'kind': 'no_school'},
    {'date': '2026-11-25', 'end_date': '2026-11-27',
     'title': 'Thanksgiving break - school closed', 'kind': 'no_school'},
    {'date': '2026-12-21', 'end_date': '2027-01-01',
     'title': 'Winter break - school closed', 'kind': 'no_school'},
    {'date': '2027-01-18', 'title': 'MLK Day - no school', 'kind': 'no_school'},
]}


def _env(monkeypatch):
    for key in ('SCHOOL_CALENDAR_SPINE', 'SCHOOL_CALENDAR_FLEET',
                'SCHOOL_CALENDAR_LOOKUP', 'SCHOOL_CALENDAR_ACCOUNTS',
                'SCHOOL_CALENDAR_LOOKUP_SECONDS'):
        monkeypatch.delenv(key, raising=False)


def _family(tmp_path, school='Donald Elementary'):
    db = Database(db_path=os.path.join(str(tmp_path), 'mail.db'))
    uid = db.create_user('fam@example.com', 'g-fam', 'Fam')
    db.add_child(uid, 'Sam', school=school)
    return db, uid


def _no_web(url, *a, **k):
    return '', 'text/html', 'http_404'


def _model(prompt):
    return json.dumps(MODEL_DATES)


def _run(db, uid, mail, school='Donald Elementary'):
    return sc.ensure_calendars_for_user(
        db, uid, 'fam@example.com', [{'name': 'Sam', 'school': school}],
        as_of=TODAY, http_get=_no_web, pdf_http_get=_no_web,
        claude_call=_model, school_mail_fetch=lambda *a, **k: mail)


def _stored_titles(db, uid):
    rows = db.get_school_calendar_events_for_user(uid) or []
    return sorted({(r.get('title') or '') for r in rows})


def test_the_schools_own_calendar_mail_is_read_and_saved(tmp_path, monkeypatch):
    _env(monkeypatch)
    db, uid = _family(tmp_path)
    mail = [{'id': 'm1', 'sender': 'Donald Elementary <office@donald.lisd.net>',
             'subject': '2026-27 calendar', 'body': CALENDAR_MAIL}]
    summary = _run(db, uid, mail)
    assert summary['stored'] == 1
    assert 'Thanksgiving break - school closed' in _stored_titles(db, uid)


def test_a_platform_post_from_the_school_counts(tmp_path, monkeypatch):
    _env(monkeypatch)
    db, uid = _family(tmp_path)
    mail = [{'id': 'm1',
             'sender': 'Donald Elementary via ParentSquare <donotreply@parentsquare.com>',
             'subject': 'Important dates', 'body': CALENDAR_MAIL}]
    assert _run(db, uid, mail)['stored'] == 1


def test_another_senders_mail_naming_the_school_does_not(tmp_path, monkeypatch):
    _env(monkeypatch)
    db, uid = _family(tmp_path)
    mail = [{'id': 'm1', 'sender': 'Town Rec <news@townrec.org>',
             'subject': 'Donald Elementary calendar', 'body': CALENDAR_MAIL}]
    assert _run(db, uid, mail)['stored'] == 0
    assert _stored_titles(db, uid) == []


def test_mail_that_is_not_a_calendar_is_not_read(tmp_path, monkeypatch):
    _env(monkeypatch)
    db, uid = _family(tmp_path)
    calls = []

    def model(prompt):
        calls.append(prompt)
        return json.dumps(MODEL_DATES)

    mail = [{'id': 'm1', 'sender': 'office@donald.lisd.net',
             'subject': 'Bake sale Friday', 'body': 'Bring cookies to the gym.'}]
    sc.ensure_calendars_for_user(
        db, uid, 'fam@example.com', [{'name': 'Sam', 'school': 'Donald Elementary'}],
        as_of=TODAY, http_get=_no_web, pdf_http_get=_no_web,
        claude_call=model, school_mail_fetch=lambda *a, **k: mail)
    assert not calls


def test_too_few_days_off_is_not_saved(tmp_path, monkeypatch):
    _env(monkeypatch)
    db, uid = _family(tmp_path)

    def thin(prompt):
        return json.dumps({'dates': MODEL_DATES['dates'][:1]})

    mail = [{'id': 'm1', 'sender': 'office@donald.lisd.net',
             'subject': 'School calendar', 'body': CALENDAR_MAIL}]
    summary = sc.ensure_calendars_for_user(
        db, uid, 'fam@example.com', [{'name': 'Sam', 'school': 'Donald Elementary'}],
        as_of=TODAY, http_get=_no_web, pdf_http_get=_no_web,
        claude_call=thin, school_mail_fetch=lambda *a, **k: mail)
    assert summary['stored'] == 0


def test_the_search_is_this_school_year_and_this_school():
    q = sc.school_mail_query('Donald Elementary', '', as_of=TODAY)
    assert q.startswith('after:2026/06/17 ')
    assert '"donald"' in q and '-category:promotions' in q
    assert sc.school_mail_query('Donald Elementary', 'lisd.net',
                                as_of=TODAY).endswith(' from:lisd.net')
    assert sc.school_mail_query('Elementary School', '', as_of=TODAY) == ''


class _FakeGmail:
    def __init__(self, ids, bodies):
        self._ids, self._bodies, self.queries = ids, bodies, []
        outer = self

        class _Req:
            def __init__(self, q):
                self.q = q

            def execute(self, num_retries=0):
                return {'messages': [{'id': i} for i in outer._ids]}

        class _Msgs:
            def list(self, userId, q, maxResults):
                outer.queries.append((q, maxResults))
                return _Req(q)

        class _Users:
            def messages(self):
                return _Msgs()

        class _Service:
            def users(self):
                return _Users()

        self.service = _Service()

    def _get_email_details(self, mid):
        return {'id': mid, 'sender': 'office@donald.lisd.net',
                'subject': 'Calendar', 'body': self._bodies.get(mid, '')}


def test_fetch_is_bounded_and_skips_empty_mail():
    gmail = _FakeGmail(['a', 'b', 'c'], {'a': CALENDAR_MAIL, 'c': 'x'})
    got = sc.fetch_school_mail('uid', 'Donald Elementary', 'lisd.net',
                               as_of=TODAY, gmail=gmail, max_messages=3)
    assert [m['id'] for m in got] == ['a', 'c']
    assert gmail.queries[0][1] == 3


def test_school_mail_comes_before_the_public_website(tmp_path, monkeypatch):
    _env(monkeypatch)
    db, uid = _family(tmp_path, school='Germantown Academy')
    fetched = []

    def web(url, *a, **k):
        fetched.append(url)
        return '', 'text/html', 'http_404'

    mail = [{'id': 'm1', 'sender': 'GA Office <office@germantownacademy.org>',
             'subject': '2026-27 calendar', 'body': CALENDAR_MAIL}]
    summary = sc.ensure_calendars_for_user(
        db, uid, 'fam@example.com',
        [{'name': 'Sam', 'school': 'Germantown Academy'}],
        as_of=TODAY, http_get=web, pdf_http_get=web, claude_call=_model,
        school_mail_fetch=lambda *a, **k: mail)
    assert summary['stored'] == 1
    assert not any('germantownacademy.org/calendar' in u for u in fetched)


def test_the_website_is_the_fallback_when_mail_has_no_year(tmp_path, monkeypatch):
    _env(monkeypatch)
    db, uid = _family(tmp_path, school='Germantown Academy')
    fetched = []

    def web(url, *a, **k):
        fetched.append(url)
        return '', 'text/html', 'http_404'

    sc.ensure_calendars_for_user(
        db, uid, 'fam@example.com',
        [{'name': 'Sam', 'school': 'Germantown Academy'}],
        as_of=TODAY, http_get=web, pdf_http_get=web, claude_call=_model,
        school_mail_fetch=lambda *a, **k: [])
    assert 'https://www.germantownacademy.org/calendar' in fetched
