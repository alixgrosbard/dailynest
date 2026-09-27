"""The daily "read the drawer" review of parked first letters.

Since the freeze log was cut to counts (it was carrying medication notes
into the hosting log), nobody reads a parked letter before it mails.
parked_letter_review.py emails the founder twice a day, before each
wave, with every parked letter, its release time, its row count, the
rows that look wrong, and a signed one-click discard link.
"""
import json
import os
import sys
from datetime import date, datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import parked_letter_review as plr
from database import Database

NOW = datetime(2026, 9, 1, 12, 0, tzinfo=timezone.utc)   # Sep 1, 08:00 ET
TODAY = date(2026, 9, 1)


# ------------------------------------------------------------ fixtures --

def _row(title, kid='', date_label=''):
    """The renderer's own row markup: <!--dn-row-->, an uppercase date
    eyebrow, a Fraunces title div with the kid pill inside it."""
    eyebrow = ''
    if date_label:
        eyebrow = ('<div style="font-family:Nunito,sans-serif;font-size:11px;'
                   'font-weight:800;color:#8a8a94;letter-spacing:1.6px;'
                   f'text-transform:uppercase;margin:0 0 6px 0;">{date_label}</div>')
    pill = ''
    if kid:
        pill = ('<span style="display:inline-block;background:#F8F0E6;color:#4A4A52;'
                'font-family:Nunito,sans-serif;font-size:11px;font-weight:600;'
                'padding:3px 11px;border-radius:100px;margin-right:6px;'
                f'vertical-align:1px;">{kid}</span>')
    return ('<!--dn-row--><!--dn-acts:1--><tr><td style="padding:12px 0;">'
            + eyebrow +
            '<div style="font-family:\'Fraunces\',Georgia,serif;font-size:17px;'
            'line-height:1.4;color:#1a1a1f;font-weight:400;letter-spacing:-0.1px;">'
            + pill + title + '</div></td></tr>')


def _letter(*rows):
    return ('<html><body><div style="font-family:\'Fraunces\',Georgia,serif;'
            'font-size:26px;">Your daily briefing.</div><table>'
            + ''.join(rows) + '</table></body></html>')


def _freeze_reason(release_at='2026-09-02T11:02:00+00:00'):
    import first_letter_freeze as flf
    return flf.REASON_PREFIX + '|' + json.dumps({'release_at': release_at})


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / 'review.db')
    monkeypatch.setenv('DATABASE_PATH', path)
    monkeypatch.setenv('SECRET_KEY', 'review-secret')
    monkeypatch.delenv('PARKED_LETTER_REVIEW_ENABLED', raising=False)
    monkeypatch.delenv('NOTIFY_EMAIL', raising=False)
    return Database(db_path=path)


def _park(db, email, html, reason=None, status='held'):
    uid = db.create_user(email, 'g-' + email, 'Parent')
    return uid, db.create_held_digest(
        uid, email, reason or _freeze_reason(), html, subject='Briefing',
        text_body='t', recipients=json.dumps([email]), status=status)


def _three_parked(db):
    # 1. a to-do dated before today
    _park(db, 'felicia@example.com', _letter(
        _row('Sign the media release form', 'Paisley', 'AUG 28'),
        _row('First day at Riverside', 'Paisley', 'SEP 2')))
    # 2. two rows for the same kid that are nearly the same
    _park(db, 'meg@example.com', _letter(
        _row('Soccer practice at Riverside Park', 'Owen', 'SEP 3'),
        _row('Soccer practice at the Riverside Park', 'Owen', 'SEP 3'),
        _row('Piano recital at the community center', 'Owen', 'SEP 9')))
    # 3. fragment titles
    _park(db, 'jordan@example.com', _letter(
        _row('their permission slip', 'Millie', 'SEP 4'),
        _row('Bake sale', 'Millie', 'SEP 5'),
        _row('Pick up Millie from practice or', 'Millie', 'SEP 6'),
        _row('Bring the signed physical to the nurse', 'Millie', 'SEP 8')))
    # Not in the drawer: a non-freeze hold and an already-released freeze
    _park(db, 'other@example.com', _letter(_row('x y z', 'A', 'AUG 1')),
          reason='manual_review_hold')
    _park(db, 'gone@example.com', _letter(_row('x y z', 'A', 'AUG 1')),
          status='released')


# --------------------------------------------------------------- units --

def test_extract_rows_reads_title_kid_and_date_off_the_markup():
    rows = plr.extract_rows(_letter(_row('Sign the form', 'Paisley', 'AUG 28'),
                                    _row('Field day', '', '')))
    assert rows == [
        {'title': 'Sign the form', 'kid': 'Paisley', 'date_label': 'AUG 28'},
        {'title': 'Field day', 'kid': '', 'date_label': ''},
    ]


def test_extract_rows_is_empty_on_markup_without_row_markers():
    assert plr.extract_rows('<p>hello</p>') == []
    assert plr.extract_rows('') == []


@pytest.mark.parametrize('label,expected', [
    ('AUG 28', date(2026, 8, 28)),
    ('THU SEP 4', date(2026, 9, 4)),
    ('Tomorrow', date(2026, 9, 2)),
    ('Today', date(2026, 9, 1)),
    ('JAN 5', date(2027, 1, 5)),        # far behind -> next year, not past
    ('9/4', date(2026, 9, 4)),
    ('Thursday', None),                 # bare weekday names no date
    ('', None),
])
def test_parse_date_label(label, expected):
    assert plr.parse_date_label(label, TODAY) == expected


@pytest.mark.parametrize('title,fragment', [
    ('their permission slip', True),
    ('or the bus form', True),
    ('Bake sale', False),           # short is not cut
    ('No School', False),
    ('Pick up Millie from practice or', True),
    ('Sign the form, and', True),
    ('Field trip to the zoo,', True),
    ('picture day at Riverside school', True),   # lowercase non-verb start
    ('sign the field trip form today', False),   # lowercase VERB start
    ('Bring the signed physical to the nurse', False),
    ('First day at Riverside', False),
])
def test_title_is_fragment(title, fragment):
    assert plr.title_is_fragment(title) is fragment


def test_flag_rows_same_row_is_the_letters_own_twin_rule_not_fuzzy():
    rows = [
        {'title': 'Soccer practice at Riverside Park', 'kid': 'Owen', 'date_label': 'SEP 3'},
        {'title': 'Soccer practice at the Riverside Park', 'kid': 'Owen', 'date_label': 'SEP 3'},
        {'title': 'Soccer practice at Riverside Park', 'kid': 'Maddie', 'date_label': 'SEP 3'},
        {'title': 'Soccer practice Riverside Park Tuesday', 'kid': 'Owen', 'date_label': 'SEP 3'},
        {'title': 'Soccer practice at Riverside Park', 'kid': 'Owen', 'date_label': 'SEP 10'},
        {'title': 'CGPS: first day of school', 'kid': 'Owen', 'date_label': 'SEP 8'},
        {'title': 'PS 198: first day of school', 'kid': 'Owen', 'date_label': 'SEP 8'},
    ]
    flags = plr.flag_rows(rows, TODAY)
    by_idx = {f['idx']: f['reasons'] for f in flags}
    # Only the article-only twin on the same day for the same kid.
    assert by_idx == {0: ['same row as row 2'], 1: ['same row as row 1']}


def test_signed_discard_link_round_trips_and_rejects_forgery(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'review-secret')
    url = plr.signed_discard_url('https://dailynest.io', 17, 'u-1')
    token = url.split('?t=')[1]
    assert url.startswith('https://dailynest.io/freeze/discard/17?t=')
    assert plr.verify_discard_token(17, 'u-1', token) is True
    assert plr.verify_discard_token(17, 'u-2', token) is False
    assert plr.verify_discard_token(18, 'u-1', token) is False
    assert plr.verify_discard_token(17, 'u-1', '') is False


# -------------------------------------------------------------- report --

def test_three_parked_letters_produce_the_expected_flags(db):
    _three_parked(db)
    report = plr.build_report(db, now=NOW)
    assert report['count'] == 3
    by = {l['localpart']: l for l in report['letters']}
    assert set(by) == {'felicia', 'meg', 'jordan'}

    f = by['felicia']
    assert f['row_count'] == 2
    assert f['release_et'] == 'Wed Sep 2, 7:02 AM ET'
    assert [x['row']['title'] for x in f['flags']] == ['Sign the media release form']
    assert f['flags'][0]['reasons'] == ['dated 2026-08-28, before today']

    m = by['meg']
    assert m['row_count'] == 3
    assert [x['idx'] for x in m['flags']] == [0, 1]
    assert 'same row as row 2' in m['flags'][0]['reasons']

    j = by['jordan']
    titles = [x['row']['title'] for x in j['flags']]
    assert titles == ['their permission slip',
                      'Pick up Millie from practice or']
    for x in j['flags']:
        assert 'title reads as a fragment' in x['reasons']

    for l in report['letters']:
        assert l['discard_url'].startswith(
            f"https://dailynest.io/freeze/discard/{l['hold_id']}?t=")
        assert plr.verify_discard_token(l['hold_id'], l['user_id'],
                                        l['discard_url'].split('?t=')[1])


def test_report_sends_one_founder_email_with_flags_and_discard_links(db, monkeypatch):
    _three_parked(db)
    sends = []
    import email_service
    monkeypatch.setattr(email_service, 'send_email',
                        lambda to, subject, html_body, text_body=None, **kw:
                        sends.append((to, subject, html_body, text_body)))
    result = plr.send_report(db, now=NOW)
    assert result['sent'] is False and result['status'] == 'queued'
    assert result['count'] == 3
    assert len(sends) == 1
    to, subject, html, text = sends[0]
    assert to == 'alixgrosbard@gmail.com'
    assert '[Action needed]' in subject and '3 parked letters' in subject
    for needle in ('felicia', 'meg', 'jordan', 'Wed Sep 2, 7:02 AM ET',
                   'Sign the media release form', 'same row as',
                   'their permission slip', '/freeze/discard/'):
        assert needle in html and needle in text
    assert 'other' not in text.split('discard')[0] or 'other@' not in text


def test_empty_drawer_sends_nothing(db, monkeypatch):
    sends = []
    import email_service
    monkeypatch.setattr(email_service, 'send_email',
                        lambda *a, **k: sends.append(a))
    result = plr.send_report(db, now=NOW)
    assert result == {'sent': False, 'reason': 'empty drawer', 'count': 0}
    assert sends == []


def test_kill_switch_stops_the_send(db, monkeypatch):
    _three_parked(db)
    monkeypatch.setenv('PARKED_LETTER_REVIEW_ENABLED', '0')
    sends = []
    import email_service
    monkeypatch.setattr(email_service, 'send_email',
                        lambda *a, **k: sends.append(a))
    assert plr.send_report(db, now=NOW)['sent'] is False
    assert sends == []


def test_unreadable_letter_is_still_listed(db):
    _park(db, 'blank@example.com', '<html><body><p>no markers here</p></body></html>')
    report = plr.build_report(db, now=NOW)
    assert report['count'] == 1
    assert report['letters'][0]['unreadable'] is True
    assert 'could not read' in plr.render_text(report).lower()


# -------------------------------------------------------------- routes --

def test_signed_discard_route_confirms_on_get_and_discards_on_post(db, monkeypatch):
    import web_server
    monkeypatch.setenv('ADMIN_KEY', 'k')
    web_server.app.config['TESTING'] = True
    uid, hold_id = _park(db, 'felicia@example.com',
                         _letter(_row('Sign the form', 'Paisley', 'SEP 3')))
    url = plr.signed_discard_url('', hold_id, uid).split('dailynest.io')[1]
    with web_server.app.test_client() as c:
        # a wrong token is a plain 404 and changes nothing
        assert c.get(f'/freeze/discard/{hold_id}?t=nope').status_code == 404
        assert db.get_held_digest(hold_id)['status'] == 'held'
        # GET only asks
        page = c.get(url)
        assert page.status_code == 200
        assert b'Yes, discard and rebuild' in page.data
        assert db.get_held_digest(hold_id)['status'] == 'held'
        # POST does it
        token = url.split('?t=')[1]
        done = c.post(f'/freeze/discard/{hold_id}', data={'t': token})
        assert done.status_code == 200 and b'Discarded.' in done.data
        assert db.get_held_digest(hold_id)['status'] == 'superseded'
        # and a second click is idempotent
        again = c.post(f'/freeze/discard/{hold_id}', data={'t': token})
        assert again.status_code == 200 and b'Nothing to discard' in again.data


def test_admin_parked_review_page_and_send(db, monkeypatch):
    import web_server
    monkeypatch.setenv('ADMIN_KEY', 'k')
    web_server.app.config['TESTING'] = True
    _three_parked(db)
    sends = []
    import email_service
    monkeypatch.setattr(email_service, 'send_email',
                        lambda *a, **k: sends.append(a))
    with web_server.app.test_client() as c:
        assert c.get('/admin/parked-review').status_code == 404
        page = c.get('/admin/parked-review?key=k')
        assert page.status_code == 200
        assert b'3 parked letters' in page.data
        assert b'their permission slip' in page.data
        assert sends == []
        sent = c.get('/admin/parked-review?key=k&send=1')
        assert sent.status_code == 200
        assert sent.get_json()['sent'] is False
        assert sent.get_json()['status'] == 'queued'
        assert len(sends) == 1


def test_flag_is_registered_and_scheduler_jobs_named():
    src = open(os.path.join(os.path.dirname(__file__), '..', 'web_server.py'),
               errors='ignore').read()
    assert "('PARKED_LETTER_REVIEW_ENABLED', 'killsw', None)" in src
    assert "parked_letter_review_" in src
    assert plr.REVIEW_TIMES_UTC == ((9, 30), (21, 30))


def test_review_times_unset_is_after_the_pre_builds(monkeypatch):
    monkeypatch.delenv('PARKED_LETTER_REVIEW_TIMES_UTC', raising=False)
    assert plr._review_times() == ((9, 30), (21, 30))


def test_review_times_reads_the_env(monkeypatch):
    monkeypatch.setenv('PARKED_LETTER_REVIEW_TIMES_UTC', '10:15,22:45')
    assert plr._review_times() == ((10, 15), (22, 45))


def test_review_times_junk_falls_back_rather_than_raising(monkeypatch):
    monkeypatch.setenv('PARKED_LETTER_REVIEW_TIMES_UTC', 'nope')
    assert plr._review_times() == ((9, 30), (21, 30))
    monkeypatch.setenv('PARKED_LETTER_REVIEW_TIMES_UTC', '')
    assert plr._review_times() == ((9, 30), (21, 30))


def test_review_times_keeps_a_valid_clock_when_the_other_is_impossible(
        monkeypatch):
    """A typo of 25:00 must not wipe the good 09:30, and must not crash."""
    monkeypatch.setenv('PARKED_LETTER_REVIEW_TIMES_UTC', '09:30,25:00')
    assert plr._review_times() == ((9, 30),)
