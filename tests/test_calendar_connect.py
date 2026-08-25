"""Founder guinea pig: extra Google Calendar tap, not on Connect Gmail."""
import json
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

    def test_calendar_only_must_not_persist(self):
        self.assertTrue(cc.has_calendar_grant(cc.CALENDAR_EVENTS_SCOPE))
        self.assertFalse(cc.grant_includes_gmail(cc.CALENDAR_EVENTS_SCOPE))
        self.assertFalse(cc.should_persist_calendar_tokens(cc.CALENDAR_EVENTS_SCOPE))

    def test_union_grant_may_persist(self):
        union = cc.calendar_connect_scopes(auth.SCOPES)
        self.assertTrue(cc.should_persist_calendar_tokens(union))


class TestGoogleAccountMatch(unittest.TestCase):
    def test_same_address_matches(self):
        self.assertTrue(cc.google_account_matches_login(
            'AlixGrosbard@gmail.com', 'alixgrosbard@gmail.com'))

    def test_missing_google_email_is_a_no(self):
        self.assertFalse(cc.google_account_matches_login(
            '', 'alixgrosbard@gmail.com'))
        self.assertFalse(cc.google_account_matches_login(
            None, 'alixgrosbard@gmail.com'))

    def test_other_account_is_a_no(self):
        self.assertFalse(cc.google_account_matches_login(
            'other@gmail.com', 'alixgrosbard@gmail.com'))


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


def test_gmail_start_clears_stale_calendar_intent(client, temp_db):
    """An abandoned Calendar hop must not steal the next Gmail callback."""
    uid = temp_db.create_user(
        'alixgrosbard@gmail.com', 'g-intent', 'Alix Grosbard')
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['oauth_intent'] = 'calendar_connect'
    with patch('auth.create_oauth_flow') as mocked:
        flow = mocked.return_value
        flow.authorization_url.return_value = (
            'https://accounts.google.com/o/oauth2/auth?gmail=1', 'gmail-st')
        resp = client.get('/auth/google')
    assert resp.status_code == 302
    assert 'accounts.google.com' in resp.headers['Location']
    with client.session_transaction() as sess:
        assert sess.get('oauth_intent') is None


def test_gmail_callback_is_not_stolen_after_gmail_start(client, temp_db):
    uid = temp_db.create_user(
        'alixgrosbard@gmail.com', 'g-intent2', 'Alix Grosbard')
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['oauth_intent'] = 'calendar_connect'
    with patch('auth.create_oauth_flow') as mocked:
        flow = mocked.return_value
        flow.authorization_url.return_value = (
            'https://accounts.google.com/o/oauth2/auth?gmail=1', 'gmail-st')
        client.get('/auth/google')
    resp = client.get('/auth/callback?error=access_denied&state=gmail-st')
    assert resp.status_code == 302
    assert '/auth/login' in resp.headers['Location']
    assert 'show_login=1' in resp.headers['Location']
    assert '/calendar/connect' not in resp.headers['Location']


def _calendar_callback_result(app, monkeypatch, uid, email, scope_str):
    """Run handle_calendar_connect_callback with a fake Google token hop."""
    import requests
    from token_manager import TokenManager

    stored = []

    class _TokenResponse:
        status_code = 200
        text = 'ok'

        def json(self):
            return {
                'access_token': 'new-cal-access',
                'refresh_token': 'new-cal-refresh',
                'expires_in': 3600,
                'scope': scope_str,
            }

    class _UserInfoService:
        def userinfo(self):
            return self

        def get(self):
            return self

        def execute(self):
            return {'email': email}

    monkeypatch.setattr(requests, 'post', lambda *a, **kw: _TokenResponse())
    monkeypatch.setattr(auth, 'get_google_client_config',
                        lambda: {'web': {'client_id': 'c',
                                         'client_secret': 's'}})
    monkeypatch.setattr(auth, 'build', lambda *a, **kw: _UserInfoService())
    monkeypatch.setattr(
        TokenManager, 'store_tokens',
        lambda self, user_id, credentials: stored.append(
            {'user_id': user_id, 'scopes': credentials.scopes,
             'token': credentials.token}))

    with app.test_request_context('/auth/callback'):
        from flask import session
        session['user_id'] = uid
        session['oauth_state'] = 'cal-st'
        result = auth.handle_calendar_connect_callback(
            {'code': 'code', 'state': 'cal-st'})
    return result, stored


def test_calendar_only_grant_does_not_replace_gmail_tokens(
        app, temp_db, monkeypatch):
    uid = temp_db.create_user(
        'alixgrosbard@gmail.com', 'g-persist1', 'Alix Grosbard')
    temp_db.upsert_user_tokens(
        uid, access_token='old-gmail-access', refresh_token='old-gmail-refresh',
        scopes=json.dumps(list(auth.SCOPES)))
    result, stored = _calendar_callback_result(
        app, monkeypatch, uid, 'alixgrosbard@gmail.com',
        cc.CALENDAR_EVENTS_SCOPE)
    assert stored == []
    assert result['credentials'] is not None
    tokens = temp_db.get_user_tokens(uid)
    assert tokens['access_token'] == 'old-gmail-access'
    assert tokens['refresh_token'] == 'old-gmail-refresh'


def test_union_grant_does_persist_calendar_tokens(
        app, temp_db, monkeypatch):
    uid = temp_db.create_user(
        'alixgrosbard@gmail.com', 'g-persist2', 'Alix Grosbard')
    result, stored = _calendar_callback_result(
        app, monkeypatch, uid, 'alixgrosbard@gmail.com',
        ' '.join(cc.calendar_connect_scopes(auth.SCOPES)))
    assert len(stored) == 1
    assert stored[0]['user_id'] == uid
    assert cc.has_calendar_grant(stored[0]['scopes'])
    assert cc.grant_includes_gmail(stored[0]['scopes'])
    assert result['calendar_connected'] is True


def test_missing_google_email_does_not_store_tokens(
        app, temp_db, monkeypatch):
    uid = temp_db.create_user(
        'alixgrosbard@gmail.com', 'g-noemail', 'Alix Grosbard')
    temp_db.upsert_user_tokens(
        uid, access_token='old-gmail-access', refresh_token='old-gmail-refresh',
        scopes=json.dumps(list(auth.SCOPES)))
    with pytest.raises(ValueError, match="didn't confirm which account"):
        _calendar_callback_result(
            app, monkeypatch, uid, '',
            ' '.join(cc.calendar_connect_scopes(auth.SCOPES)))
    tokens = temp_db.get_user_tokens(uid)
    assert tokens['access_token'] == 'old-gmail-access'
    assert tokens['refresh_token'] == 'old-gmail-refresh'


def test_other_google_account_does_not_store_tokens(
        app, temp_db, monkeypatch):
    uid = temp_db.create_user(
        'alixgrosbard@gmail.com', 'g-mismatch', 'Alix Grosbard')
    temp_db.upsert_user_tokens(
        uid, access_token='old-gmail-access', refresh_token='old-gmail-refresh',
        scopes=json.dumps(list(auth.SCOPES)))
    with pytest.raises(ValueError, match="doesn't match"):
        _calendar_callback_result(
            app, monkeypatch, uid, 'other@gmail.com',
            ' '.join(cc.calendar_connect_scopes(auth.SCOPES)))
    tokens = temp_db.get_user_tokens(uid)
    assert tokens['access_token'] == 'old-gmail-access'


def test_connect_page_still_says_already_after_scopeless_upsert(client, temp_db):
    uid = temp_db.create_user(
        'alixgrosbard@gmail.com', 'g-already', 'Alix Grosbard')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
    temp_db.upsert_user_tokens(
        uid, access_token='a1', refresh_token='r1',
        scopes=json.dumps(cc.calendar_connect_scopes(auth.SCOPES)))
    temp_db.upsert_user_tokens(
        uid, access_token='a2', refresh_token='r2', scopes=None)
    with client.session_transaction() as sess:
        sess['user_id'] = uid
    resp = client.get('/calendar/connect')
    assert resp.status_code == 200
    assert 'Google already said yes' in resp.get_data(as_text=True)


def test_store_tokens_keeps_calendar_scopes_when_refresh_has_none(temp_db):
    import json
    from token_manager import TokenManager, Credentials

    uid = temp_db.create_user(
        'alixgrosbard@gmail.com', 'g-scopes', 'Alix Grosbard')
    tmgr = TokenManager(temp_db)
    first = Credentials(
        token='access-1',
        refresh_token='refresh-1',
        scopes=cc.calendar_connect_scopes(auth.SCOPES),
    )
    tmgr.store_tokens(uid, first)
    assert cc.has_calendar_grant(temp_db.get_user_tokens(uid)['scopes'])

    refreshed = Credentials(
        token='access-2',
        refresh_token='refresh-1',
        scopes=None,
    )
    tmgr.store_tokens(uid, refreshed)
    row = temp_db.get_user_tokens(uid)
    assert cc.has_calendar_grant(row['scopes'])
    parsed = json.loads(row['scopes'])
    assert cc.CALENDAR_EVENTS_SCOPE in parsed


def test_gmail_relogin_keeps_stored_calendar_scopes(temp_db):
    """A normal Gmail login writes the Gmail-only SCOPES list. That
    must not erase a Calendar grant already on the row."""
    from token_manager import TokenManager, Credentials

    uid = temp_db.create_user(
        'alixgrosbard@gmail.com', 'g-relogin', 'Alix Grosbard')
    tmgr = TokenManager(temp_db)
    tmgr.store_tokens(uid, Credentials(
        token='access-1',
        refresh_token='refresh-1',
        scopes=cc.calendar_connect_scopes(auth.SCOPES),
    ))
    tmgr.store_tokens(uid, Credentials(
        token='access-gmail',
        refresh_token='refresh-1',
        scopes=list(auth.SCOPES),
    ))
    row = temp_db.get_user_tokens(uid)
    assert cc.has_calendar_grant(row['scopes'])
    assert cc.grant_includes_gmail(row['scopes'])


def test_connect_page_still_says_already_after_gmail_relogin(client, temp_db):
    from token_manager import TokenManager, Credentials

    uid = temp_db.create_user(
        'alixgrosbard@gmail.com', 'g-relogin2', 'Alix Grosbard')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
    tmgr = TokenManager(temp_db)
    tmgr.store_tokens(uid, Credentials(
        token='access-1',
        refresh_token='refresh-1',
        scopes=cc.calendar_connect_scopes(auth.SCOPES),
    ))
    tmgr.store_tokens(uid, Credentials(
        token='access-gmail',
        refresh_token='refresh-1',
        scopes=list(auth.SCOPES),
    ))
    with client.session_transaction() as sess:
        sess['user_id'] = uid
    resp = client.get('/calendar/connect')
    assert resp.status_code == 200
    assert 'Google already said yes' in resp.get_data(as_text=True)


def test_token_refresh_keeps_stored_calendar_scopes(temp_db, monkeypatch):
    """get_credentials builds Credentials(scopes=None); a refresh must
    not write that NULL over a Calendar grant."""
    from datetime import datetime, timedelta
    import token_manager as tm

    uid = temp_db.create_user(
        'alixgrosbard@gmail.com', 'g-refresh', 'Alix Grosbard')
    tmgr = tm.TokenManager(temp_db)
    first = tm.Credentials(
        token='access-1',
        refresh_token='refresh-1',
        scopes=cc.calendar_connect_scopes(auth.SCOPES),
    )
    tmgr.store_tokens(uid, first)

    class _RefreshingCreds:
        def __init__(self, **kw):
            self.token = kw.get('token')
            self.refresh_token = kw.get('refresh_token')
            self.scopes = None
            self.expired = True
            self.valid = False
            self.expiry = datetime.utcnow() - timedelta(minutes=5)

        def refresh(self, request):
            self.token = 'access-refreshed'
            self.expired = False
            self.valid = True
            self.expiry = datetime.utcnow() + timedelta(hours=1)

    monkeypatch.setattr(tm, 'Credentials', _RefreshingCreds)
    monkeypatch.setattr(tm, 'Request', lambda: object())
    tmgr.get_credentials(uid)
    row = temp_db.get_user_tokens(uid)
    assert cc.has_calendar_grant(row['scopes'])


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
