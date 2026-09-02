"""Softer signup (SIGNUP_V2, founder 2026-09-02).

OFF is byte-for-byte the flow that shipped before: school and grade
required on the kid form, the static Gmail page, schedule then plan, the
dashboard after payment, the static homepage phone. ON: name-only kid
form, the animated Gmail page with three trust tiles, the schedule folded
into the plan screen with the 6:30 / 7:00 / 7:30 spread, /welcome after
payment, the animated homepage phone.
"""
import os
import sqlite3

import pytest

import signup_v2


CHROME = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)


@pytest.fixture(autouse=True)
def _cookie_on_localhost(app, monkeypatch):
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)
    monkeypatch.delenv('SIGNUP_V2', raising=False)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv('SIGNUP_V2', '1')


def _body(r):
    return r.get_data(as_text=True)


def _make_user(email='v2parent@example.com', gid='g-v2-1', complete=False):
    from database import Database
    db = Database()
    uid = db.create_user(email, gid, 'V2 Parent')
    if complete:
        db.update_user(uid, onboarding_complete=1)
    return db, uid


def _login(client, uid, email):
    with client.session_transaction() as s:
        s['user_id'] = uid
        s['email'] = email


# ---------------------------------------------------------------- module

class TestModule:
    def test_default_off(self):
        assert signup_v2.enabled() is False

    def test_env_on(self, on):
        assert signup_v2.enabled() is True

    def test_spread_is_deterministic_and_in_set(self):
        seen = set()
        for i in range(60):
            t = signup_v2.default_digest_time(f'user-{i}')
            assert t in signup_v2.TIME_SPREAD
            assert t == signup_v2.default_digest_time(f'user-{i}')
            seen.add(t)
        # sixty users do not all land on the same minute
        assert len(seen) == 3

    def test_labels(self):
        assert signup_v2.time_label('06:30') == '6:30 AM'
        assert signup_v2.time_label('07:00') == '7:00 AM'
        assert signup_v2.time_label('19:00') == '7:00 PM'
        assert signup_v2.tz_label('America/Los_Angeles') == 'Pacific'


# ---------------------------------------------------------------- kid form

class TestKidForm:
    def test_off_still_requires_school_and_grade(self, client):
        r = client.post('/onboard/kids', data={'name': 'Emma', 'action': 'done'},
                        headers={'User-Agent': CHROME})
        assert r.status_code == 200
        assert 'school' in _body(r) and 'grade' in _body(r)
        html = _body(client.get('/onboard/kids'))
        assert 'name="school" placeholder="e.g., PS 234" required' in html
        assert "That's everyone" in html

    def test_on_name_alone_is_enough(self, client, on):
        html = _body(client.get('/onboard/kids', headers={'User-Agent': CHROME}))
        assert 'Help us sort through' in html
        assert 'name="school" placeholder="e.g., PS 234" required' not in html
        assert '<select id="grade" name="grade" required>' not in html
        assert '>Continue<' in html
        # nickname and camp stay folded
        assert html.index('<details') < html.index('name="nicknames"')
        r = client.post('/onboard/kids', data={'name': 'Emma', 'action': 'done'},
                        headers={'User-Agent': CHROME})
        assert r.status_code == 302
        assert r.headers['Location'].endswith('/onboard/connect')

    def test_preview_param_turns_it_on_for_the_session(self, client):
        html = _body(client.get('/onboard/kids?signup_v2=1', headers={'User-Agent': CHROME}))
        assert 'Help us sort through' in html
        html2 = _body(client.get('/onboard/kids', headers={'User-Agent': CHROME}))
        assert 'Help us sort through' in html2


# ---------------------------------------------------------------- connect

class TestConnectGmail:
    def _to_connect(self, client):
        client.post('/onboard/kids', data={'name': 'Emma', 'school': 'PS 234',
                                           'grade': '2', 'action': 'done'},
                    headers={'User-Agent': CHROME})
        return _body(client.get('/onboard/connect', headers={'User-Agent': CHROME}))

    def test_off_is_the_static_page(self, client):
        html = self._to_connect(client)
        assert 'Continue with Google' in html
        assert 'sv2a-card' not in html
        assert 'We never store your email content' in html

    def test_on_has_animation_tiles_and_new_button(self, client, on):
        html = self._to_connect(client)
        assert 'sv2a-card' in html
        assert 'Read-only' in html and 'Google verified' in html and 'Revoke anytime' in html
        assert '>Connect Gmail' in html or 'Connect Gmail\n' in html
        assert 'Continue with Google' not in html
        assert "Now let's find" in html
        # the example is labeled as invented, never her own inbox
        assert 'Lincoln Elementary' in html
        assert '/start' in html  # start without Gmail door


# ---------------------------------------------------------------- instagram

INSTAGRAM = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Mobile/15E148 Instagram 300.0.0.0"
)


class TestInApp:
    """Google cannot open inside Instagram, so the in-app door is the emailed
    connect link. Walked 2026-09-02 on a real in-app session: kids typed on
    the public form were dropped at /start and asked for again."""

    def _type_kids_in_app(self, client, on_flag=False):
        data = {'name': 'Maya', 'action': 'done'}
        if not on_flag:
            data.update({'school': 'Lincoln Elementary', 'grade': '0'})
        r = client.post('/onboard/kids', data=data, headers={'User-Agent': INSTAGRAM})
        assert r.status_code == 302, _body(r)

    def test_kids_typed_before_email_are_kept_flag_off(self, client, monkeypatch):
        monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
        self._type_kids_in_app(client)
        r = client.post('/start', data={'email': 'inapp-off@example.com'},
                        headers={'User-Agent': INSTAGRAM})
        assert r.status_code == 302
        # no second kid form: straight to the schedule step
        assert r.headers['Location'].endswith('/onboard/schedule')
        from database import Database
        u = Database().get_user_by_email('inapp-off@example.com')
        kids = Database().get_user_children(u['id'])
        assert [k['name'] for k in kids] == ['Maya']
        assert kids[0]['school'] == 'Lincoln Elementary'

    def test_off_connect_page_is_unchanged_in_app(self, client, monkeypatch):
        monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
        self._type_kids_in_app(client)
        html = _body(client.get('/onboard/connect', headers={'User-Agent': INSTAGRAM}))
        assert 'Email me a link instead' in html
        assert 'name="send_link"' not in html
        assert 'inapp-escape' in html

    def test_on_connect_page_leads_with_the_email_link(self, client, on, monkeypatch):
        monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
        self._type_kids_in_app(client, on_flag=True)
        html = _body(client.get('/onboard/connect', headers={'User-Agent': INSTAGRAM}))
        assert "Google won't open inside Instagram" in html
        assert 'name="send_link" value="1"' in html
        assert 'Email me the link' in html
        assert 'Maya' in html
        # the way out by hand stays, quietly
        assert 'Open in external browser' in html
        # the texted-link banner is not stacked on top while SMS is off
        assert 'inapp-escape-phone' not in html
        assert 'sv2a-card' not in html

    def test_on_email_sends_the_link_now_and_parks_on_check_email(self, client, on, monkeypatch):
        monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
        import email_service
        sent = {}

        def fake_send(to_email, user_name, connect_url):
            sent['to'] = to_email
            sent['url'] = connect_url
        monkeypatch.setattr(email_service, 'send_connect_link_email', fake_send)
        self._type_kids_in_app(client, on_flag=True)
        r = client.post('/start', data={'email': 'inapp-on@example.com', 'send_link': '1'},
                        headers={'User-Agent': INSTAGRAM})
        assert r.status_code == 302
        assert r.headers['Location'].endswith('/signup/check-email')
        assert sent['to'] == 'inapp-on@example.com'
        assert '/connect/' in sent['url']
        from database import Database
        db = Database()
        u = db.get_user_by_email('inapp-on@example.com')
        assert [k['name'] for k in db.get_user_children(u['id'])] == ['Maya']
        # time and plan are not asked inside Instagram
        assert not u.get('onboarding_complete')
        html = _body(client.get('/signup/check-email', headers={'User-Agent': INSTAGRAM}))
        assert 'pick your time and plan there' in html

    def test_on_without_kids_send_link_falls_back_to_the_kid_form(self, client, on, monkeypatch):
        monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
        import email_service
        monkeypatch.setattr(email_service, 'send_connect_link_email',
                            lambda **kw: (_ for _ in ()).throw(AssertionError('no mail')))
        r = client.post('/start', data={'email': 'nokids@example.com', 'send_link': '1'},
                        headers={'User-Agent': INSTAGRAM})
        assert r.status_code == 302
        assert r.headers['Location'].endswith('/onboard/children')

    def test_preview_rides_the_mailed_link(self, client, monkeypatch):
        monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
        import email_service
        sent = {}
        monkeypatch.setattr(email_service, 'send_connect_link_email',
                            lambda to_email, user_name, connect_url: sent.update(url=connect_url))
        client.get('/onboard/kids?signup_v2=1', headers={'User-Agent': INSTAGRAM})
        self._type_kids_in_app(client, on_flag=True)
        client.post('/start', data={'email': 'preview@example.com', 'send_link': '1'},
                    headers={'User-Agent': INSTAGRAM})
        assert 'signup_v2=1' in sent['url']


# ---------------------------------------------------------------- last step

class TestLastStep:
    def test_off_plan_screen_unchanged(self, client):
        db, uid = _make_user()
        _login(client, uid, 'v2parent@example.com')
        html = _body(client.get('/onboard/plan'))
        assert 'Choose your' in html
        assert 'ls-form' not in html

    def test_on_plan_screen_carries_schedule_and_saves_it(self, client, on):
        db, uid = _make_user()
        _login(client, uid, 'v2parent@example.com')
        html = _body(client.get('/onboard/plan'))
        assert 'ls-form' in html
        assert 'name="digest_time"' in html and 'name="timezone"' in html
        default = signup_v2.default_digest_time(uid)
        assert f'value="{default}"' in html
        # posting saves the schedule daily at the chosen time in the chosen zone
        client.post('/onboard/plan', data={
            'digest_time': '06:30', 'timezone': 'America/Los_Angeles',
            'digest_frequency': 'daily', 'billing_cadence': 'annual',
        })
        u = db.get_user(uid)
        assert u['digest_time'] == '06:30'
        assert u['timezone'] == 'America/Los_Angeles'
        assert u['digest_frequency'] == 'daily'
        assert u['onboarding_complete'] == 1


# ---------------------------------------------------------------- welcome

class TestWelcome:
    def test_off_forwards_to_dashboard(self, client):
        db, uid = _make_user(complete=True)
        _login(client, uid, 'v2parent@example.com')
        r = client.get('/welcome')
        assert r.status_code == 302
        assert '/dashboard' in r.headers['Location'] and 'first_digest=1' in r.headers['Location']

    def test_on_renders_real_data_no_fake_rows(self, client, on):
        db, uid = _make_user(complete=True)
        db.add_child(uid, 'Ethan', school='PS 234', grade=2)
        _login(client, uid, 'v2parent@example.com')
        html = _body(client.get('/welcome'))
        assert "You're all set" in html
        assert 'Ethan' in html and 'PS 234' in html
        assert 'Just you' in html
        assert 'dailynest.io/dashboard' in html
        # no invented briefing rows
        assert 'School health forms due' not in html
        assert 'first_digest=1' in html


# ---------------------------------------------------------------- homepage

class TestHomepage:
    def test_off_static_phone(self, client):
        html = _body(client.get('/'))
        assert 'sv2g-screen' not in html
        assert 'This week ahead, Sarah.' in html

    def test_on_animated_phone_ends_on_the_real_digest(self, client, on):
        html = _body(client.get('/'))
        assert 'sv2g-screen' in html
        assert 'This week ahead, Sarah.' in html
        assert 'School health forms due' in html
        assert 'sv2g-digest' in html
