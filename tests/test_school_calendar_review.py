"""Alix confirms every school calendar the nightly search finds (2026-09-30).

"i should definitely confirm you get the schools right" ... "also include
the link to the calendar you found." The signed review page shows the
family, the school found, the calendar link and the days off; GET only
shows, POST answers.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import school_calendar_review as review
from database import Database


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / 'review.db')
    monkeypatch.setenv('DATABASE_PATH', path)
    monkeypatch.setenv('SECRET_KEY', 'review-secret')
    monkeypatch.setenv('ADMIN_KEY', 'k')
    return Database(db_path=path)


def _calendar_proposal():
    target = {'school': 'LMMS', 'school_key': 'lmms', 'grades': ['7']}
    verified = {'name': 'Lost Mountain Middle School', 'city': 'Kennesaw',
                'state': 'GA', 'zip': '30152', 'domain': 'cobbk12.org',
                'street_address': '700 Old Mountain Rd'}
    stored = {'source_url': 'https://cobbk12.org/calendar.pdf', 'n_structure': 2,
              'days_off': [{'date': '2026-10-12', 'end': '', 'title': 'Fall break',
                            'kind': 'no_school'},
                           {'date': '2026-11-25', 'end': '2026-11-27',
                            'title': 'Thanksgiving', 'kind': 'no_school'}],
              'discovery': {}}
    return review.propose_calendar(target, verified, stored,
                                   ['parent@example.com'], '2026-2027')


def _pick_proposal():
    target = {'school': 'Curtis', 'school_key': 'curtis'}
    choices = [{'label': 'Curtis School', 'domain': 'curtisschool.org',
                'website': 'https://curtisschool.org', 'city': 'Los Angeles',
                'state': 'CA'},
               {'label': 'Curtis Creek Elementary', 'domain': 'curtiscreek.org',
                'website': 'https://curtiscreek.org', 'state': 'CA'}]
    return review.propose_pick(target, choices, ['parent@example.com'], '2026-2027')


def _path(pid):
    return review.review_url(pid).split('dailynest.io')[1]


def _client():
    import web_server
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def test_same_school_same_year_is_proposed_once(db):
    assert _calendar_proposal() is not None
    assert _calendar_proposal() is None
    assert len(review.list_all()) == 1


def test_wrong_token_is_a_plain_404(db):
    p = _calendar_proposal()
    with _client() as c:
        assert c.get('/school-calendar/review/%s?t=nope' % p['id']).status_code == 404
        assert c.post('/school-calendar/review/%s' % p['id'],
                      data={'t': 'nope', 'action': 'reject'}).status_code == 404
    assert review.load(p['id'])['status'] == 'pending'


def test_calendar_page_shows_link_days_and_family_and_get_changes_nothing(db):
    p = _calendar_proposal()
    with _client() as c:
        page = c.get(_path(p['id']))
    assert page.status_code == 200
    html = page.data.decode()
    assert 'https://cobbk12.org/calendar.pdf' in html
    assert 'Lost Mountain Middle School' in html
    assert 'parent@example.com' in html
    assert '2026-10-12' in html and 'Fall break' in html
    assert 'Right school, save these days' in html
    assert 'Wrong school' in html
    assert review.load(p['id'])['status'] == 'pending'


def test_wrong_school_rejects_and_a_second_tap_changes_nothing(db):
    p = _calendar_proposal()
    token = _path(p['id']).split('?t=')[1]
    with _client() as c:
        done = c.post('/school-calendar/review/%s' % p['id'],
                      data={'t': token, 'action': 'reject'})
        assert done.status_code == 200 and b'Got it' in done.data
        again = c.post('/school-calendar/review/%s' % p['id'],
                       data={'t': token, 'action': 'approve'})
        assert b'already answered' in again.data
    assert review.load(p['id'])['status'] == 'rejected'
    assert review.blocking_reason('lmms', '2026-2027') == 'answered_by_alix'


def test_pick_page_lists_choices_and_records_her_pick(db):
    p = _pick_proposal()
    token = _path(p['id']).split('?t=')[1]
    with _client() as c:
        page = c.get(_path(p['id']))
        html = page.data.decode()
        assert 'Curtis School' in html and 'Curtis Creek Elementary' in html
        assert 'https://curtisschool.org' in html
        assert 'None of these' in html
        done = c.post('/school-calendar/review/%s' % p['id'],
                      data={'t': token, 'action': 'pick', 'choice': '0'})
    assert done.status_code == 200
    saved = review.load(p['id'])
    assert saved['status'] == 'picked'
    assert saved['chosen']['domain'] == 'curtisschool.org'
    _, choice = review.chosen_for('curtis', '2026-2027')
    assert choice['label'] == 'Curtis School'


def test_admin_list_needs_the_key(db):
    p = _calendar_proposal()
    with _client() as c:
        assert c.get('/admin/school-calendar/review').status_code == 404
        listing = c.get('/admin/school-calendar/review?key=k').get_json()
    [row] = listing['proposals']
    assert row['school'] == 'LMMS'
    assert row['review_url'].endswith(_path(p['id']))
