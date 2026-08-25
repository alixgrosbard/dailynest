"""Founder guinea pig: extra Google Calendar tap, not on Connect Gmail."""
import os
import re
import unittest
from unittest.mock import patch

import pytest

import auth
import calendar_connect as cc


@pytest.fixture(autouse=True)
def _session_cookie_reaches_the_next_request(app, monkeypatch):
    """Production scopes the session cookie to `.dailynest.io`; the test
    client talks to localhost. Same fixture as test_connect_choice_fork.
    """
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_SECURE', False)


class TestScopesStayGmailOnly(unittest.TestCase):
    def test_connect_gmail_does_not_request_calendar(self):
        self.assertFalse(any('calendar' in s.lower() for s in auth.SCOPES))

    def test_calendar_connect_adds_events_scope_on_top(self):
        union = cc.calendar_connect_scopes(auth.SCOPES)
        self.assertIn(cc.CALENDAR_EVENTS_SCOPE, union)
        for s in auth.SCOPES:
            self.assertIn(s, union)

    def test_login_page_still_does_not_promise_calendar(self):
        root = os.path.join(os.path.dirname(__file__), '..')
        with open(os.path.join(root, 'templates', 'login.html'),
                  encoding='utf-8') as fh:
            html = re.sub(r'\{#.*?#\}', '', fh.read(), flags=re.S)
        self.assertIsNone(re.search(r'[Gg]oogle [Cc]alendar', html))


class TestAllowlistAndKillSwitch(unittest.TestCase):
    def test_founder_is_on(self):
        self.assertTrue(cc.calendar_connect_enabled('alixgrosbard@gmail.com'))
        self.assertTrue(cc.calendar_connect_enabled('AlixGrosbard@gmail.com'))

    def test_anyone_else_is_off(self):
        self.assertFalse(cc.calendar_connect_enabled('parent@example.com'))
        self.assertFalse(cc.calendar_connect_enabled(''))

    def test_kill_switch_shuts_the_door(self):
        with patch.dict(os.environ, {'CALENDAR_CONNECT_ENABLED': '0'}):
            self.assertFalse(
                cc.calendar_connect_enabled('alixgrosbard@gmail.com'))


class TestGrantParsing(unittest.TestCase):
    def test_events_scope_counts(self):
        self.assertTrue(cc.has_calendar_grant(cc.CALENDAR_EVENTS_SCOPE))
        self.assertTrue(cc.has_calendar_grant(
            ['https://www.googleapis.com/auth/gmail.readonly',
             cc.CALENDAR_EVENTS_SCOPE]))

    def test_gmail_only_does_not_count(self):
        self.assertFalse(cc.has_calendar_grant(auth.SCOPES))
        self.assertFalse(cc.has_calendar_grant(''))


class TestGuineaPigEmail(unittest.TestCase):
    def test_copy_says_google_calendar_and_one_tap(self):
        built = cc.build_guinea_pig_email(first_name='Alix')
        blob = built['subject'] + built['html_body'] + built['text_body']
        self.assertIn('Google Calendar', built['subject'])
        self.assertIn('one tap', built['subject'].lower())
        self.assertIn('https://dailynest.io/calendar/connect', blob)
        self.assertIn('not verified', built['text_body'].lower())
        self.assertNotIn('to gmail in one tap', blob.lower())

    def test_send_refuses_off_allowlist(self):
        with self.assertRaises(ValueError):
            cc.send_guinea_pig_email('stranger@example.com', sender=lambda **k: k)

    def test_send_calls_sender_for_founder(self):
        captured = {}

        def fake_send(**kwargs):
            captured.update(kwargs)
            return {'id': 're_test'}

        out = cc.send_guinea_pig_email(
            'alixgrosbard@gmail.com', first_name='Alix', sender=fake_send)
        self.assertEqual(out['id'], 're_test')
        self.assertEqual(captured['to'], 'alixgrosbard@gmail.com')
        self.assertEqual(captured['from_name'], 'Alix at DailyNest')
        self.assertTrue(
            str(captured.get('idempotency_key') or '').startswith(
                'calendar-connect-guinea-pig/alixgrosbard@gmail.com/'))

    def test_fresh_send_skips_idempotency(self):
        captured = {}

        def fake_send(**kwargs):
            captured.update(kwargs)
            return {'id': 're_fresh'}

        cc.send_guinea_pig_email(
            'alixgrosbard@gmail.com', sender=fake_send, skip_idempotency=True)
        self.assertNotIn('idempotency_key', captured)

    def test_first_name_from_user(self):
        self.assertEqual(
            cc.first_name_from_user({'display_name': 'Alix Grosbard'}),
            'Alix')
        self.assertEqual(cc.first_name_from_user({}, fallback='Alix'), 'Alix')


def test_places_all_day_tomorrow_on_primary():
    class FakeClient:
        def __init__(self, credentials, calendar_id='primary', timezone=None):
            self.calendar_id = calendar_id
            self.kwargs = None

        def add_event(self, **kwargs):
            self.kwargs = kwargs
            return {'htmlLink': 'https://calendar.google.com/event/test'}

    fake = FakeClient(None)
    with patch('calendar_client.CalendarClient', return_value=fake):
        created = cc.place_guinea_pig_event(object(), timezone='UTC')
    assert created['htmlLink'] == 'https://calendar.google.com/event/test'
    assert fake.kwargs['title'] == cc.TEST_EVENT_TITLE
    assert fake.kwargs['all_day'] is True
    assert re.match(r'^\d{4}-\d{2}-\d{2}$', fake.kwargs['start_time'])


def test_calendar_deny_does_not_hit_gmail_login_loop(client):
    with client.session_transaction() as sess:
        sess['oauth_intent'] = 'calendar_connect'
    resp = client.get('/auth/callback?error=access_denied&state=x')
    assert resp.status_code == 302
    assert '/calendar/connect' in resp.headers['Location']
    assert 'show_login=1' not in resp.headers['Location']
    assert '/auth/login' not in resp.headers['Location']


def test_connect_page_ok_for_founder(client, temp_db):
    uid = temp_db.create_user(
        'alixgrosbard@gmail.com', 'g-alix', 'Alix Grosbard')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
    with client.session_transaction() as sess:
        sess['user_id'] = uid
    resp = client.get('/calendar/connect')
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert 'Google Calendar' in body
    assert 'Add to Google Calendar' in body
    assert 'hasn’t verified' in body or 'has not verified' in body


def test_connect_page_404_for_anyone_else(client, temp_db):
    uid = temp_db.create_user('parent@example.com', 'g-other', 'Other Parent')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
    with client.session_transaction() as sess:
        sess['user_id'] = uid
    resp = client.get('/calendar/connect')
    assert resp.status_code == 404


def test_connect_page_404_when_kill_switch_off(client, temp_db, monkeypatch):
    monkeypatch.setenv('CALENDAR_CONNECT_ENABLED', '0')
    uid = temp_db.create_user(
        'alixgrosbard@gmail.com', 'g-alix2', 'Alix Grosbard')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
    with client.session_transaction() as sess:
        sess['user_id'] = uid
    resp = client.get('/calendar/connect')
    assert resp.status_code == 404


def test_auth_calendar_starts_google_for_founder(client, temp_db):
    uid = temp_db.create_user(
        'alixgrosbard@gmail.com', 'g-alix3', 'Alix Grosbard')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
    with client.session_transaction() as sess:
        sess['user_id'] = uid
    with patch(
        'web_server.get_calendar_authorization_url',
        return_value=('https://accounts.google.com/o/oauth2/auth?calendar=1', 'st'),
    ):
        resp = client.get('/auth/calendar')
    assert resp.status_code == 302
    assert 'accounts.google.com' in resp.headers['Location']
    assert resp.data == b''


def test_admin_send_dry_run(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    resp = client.get(
        '/admin/calendar-connect/send?key=test-admin-key-only'
        '&email=alixgrosbard@gmail.com')
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['dry_run'] is True
    assert data['to'] == 'alixgrosbard@gmail.com'
    assert 'Google Calendar' in data['subject']
    assert data['connect_url'] == 'https://dailynest.io/calendar/connect'


def test_admin_send_refuses_stranger(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    resp = client.get(
        '/admin/calendar-connect/send?key=test-admin-key-only'
        '&email=stranger@example.com&execute=1')
    assert resp.status_code == 403


def test_admin_send_execute(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    with patch('calendar_connect.send_guinea_pig_email',
               return_value={'id': 're_sent'}) as mocked:
        resp = client.get(
            '/admin/calendar-connect/send?key=test-admin-key-only'
            '&email=alixgrosbard@gmail.com&execute=1')
    assert resp.status_code == 200
    assert resp.get_json()['sent'] is True
    mocked.assert_called_once()


def test_done_page_shows_test_title(client, temp_db):
    uid = temp_db.create_user(
        'alixgrosbard@gmail.com', 'g-alix4', 'Alix Grosbard')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['calendar_connect_result'] = {
            'event_ok': True,
            'event_error': '',
            'html_link': 'https://calendar.google.com/event/test',
        }
    resp = client.get('/calendar/connect/done')
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert cc.TEST_EVENT_TITLE in body
    assert 'Open the test day' in body
    assert 'wrong Tuesday' in body
    assert 'cal-connect-btn' in body
