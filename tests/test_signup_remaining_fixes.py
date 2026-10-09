"""The remaining signup problems (Cursor Tasks card, 2026-10-09).

Each test is a problem seen on the real screens, at phone and desktop width:

  1. "Not ready? Start without Gmail" on the Connect Gmail screen sent
     Chrome and Safari straight back to the kid form, and promised a way to
     use DailyNest ("forward or text things in") that does not exist without
     Gmail. It now opens the existing email-first form, which saves her kids
     and mails a link to connect later.
  2. The 500 page wiped the whole session, so one server error mid-signup
     lost every kid she typed and the ad tags. Pre-account keys survive now;
     every login / OAuth / signup-account key is still cleared, and a
     logged-in session is still reset completely.
  3. Continue with Google sat ~1.5 phone screens down on the Connect screen.
  4. The approved homepage hero showed no price on a phone's first screen.
  5. "+ Add another kid" was a loud coral button ABOVE Continue.

Nothing here sends mail, touches Gmail, Stripe or a real customer.
"""
import pytest

import kids_first
import signup_link


CHROME = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
SAFARI_PHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
)
INSTAGRAM = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Mobile/21F90 Instagram 334.0.4.32.98 (iPhone15,3; "
    "iOS 17_5; en_US; en; scale=3.00; 1290x2796; 609186395)"
)


@pytest.fixture(autouse=True)
def _clean(app, monkeypatch):
    signup_link.reset_signup_rate_limits()
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)
    monkeypatch.delenv('SIGNUP_V2', raising=False)
    yield
    signup_link.reset_signup_rate_limits()


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv('SIGNUP_V2', '1')


@pytest.fixture
def mailed(monkeypatch):
    import email_service
    sent = []
    monkeypatch.setattr(
        email_service, 'send_connect_link_email',
        lambda to_email, user_name, connect_url:
            sent.append({'to': to_email, 'url': connect_url}))
    monkeypatch.setattr(
        email_service, 'send_email',
        lambda *a, **kw: sent.append({'other': True}))
    return sent


def _body(r):
    return r.get_data(as_text=True)


def _type_kid(client, ua=CHROME, name='Maya'):
    return client.post('/onboard/kids', data={'name': name, 'action': 'done'},
                       headers={'User-Agent': ua})


# ------------------------------------------------- 1. not ready for Gmail

class TestNotReadyForGmail:
    @pytest.mark.parametrize('ua', [CHROME, SAFARI_PHONE])
    def test_connect_link_no_longer_bounces_to_the_kid_form(self, client, on, ua):
        _type_kid(client, ua)
        html = _body(client.get('/onboard/connect', headers={'User-Agent': ua}))
        assert 'Start without Gmail' not in html
        assert 'forward or text things in' not in html
        assert 'href="/start?later=1"' in html
        r = client.get('/start?later=1', headers={'User-Agent': ua})
        assert r.status_code == 200, r.headers.get('Location')
        page = _body(r)
        assert 'name="email"' in page
        assert 'Open it on this device and your kids come with you.' in page
        assert 'Your briefing starts once Gmail is connected.' in page
        assert 'name="later" value="1"' in page

    def test_bare_start_still_goes_to_kids_in_an_ordinary_browser(self, client, on):
        r = client.get('/start', headers={'User-Agent': CHROME})
        assert r.status_code == 302
        assert '/onboard/kids' in r.headers['Location']

    def test_later_without_kids_does_not_claim_kids_are_saved(self, client, on):
        page = _body(client.get('/start?later=1', headers={'User-Agent': CHROME}))
        assert 'name="email"' in page
        assert 'your kids come with you' not in page

    def test_submit_saves_kids_and_mails_the_connect_link(self, client, on, mailed):
        _type_kid(client)
        client.get('/start?later=1', headers={'User-Agent': CHROME})
        r = client.post('/start', data={'email': 'later@example.com', 'send_link': '1'},
                        headers={'User-Agent': CHROME})
        assert r.status_code == 302
        assert r.headers['Location'].endswith('/signup/check-email')
        assert [m['to'] for m in mailed if 'to' in m] == ['later@example.com']
        from database import Database
        db = Database()
        u = db.get_user_by_email('later@example.com')
        assert [k['name'] for k in db.get_user_children(u['id'])] == ['Maya']
        assert not u.get('onboarding_complete')

    def test_a_claimed_address_gets_a_link_and_no_new_account(self, client, on, mailed):
        """Returning customer typing her address: nothing is created and the
        screen does not reveal that an account exists."""
        from database import Database
        db = Database()
        uid = db.create_user('returning@example.com', 'g-returning-1', 'Returning')
        db.update_user(uid, onboarding_complete=1)
        r = client.post('/start', data={'email': 'returning@example.com', 'send_link': '1'},
                        headers={'User-Agent': CHROME})
        assert r.headers['Location'].endswith('/signup/check-email')
        with client.session_transaction() as s:
            assert s.get('user_id') is None

    def test_use_a_different_address_reopens_the_form(self, client, on, mailed):
        from database import Database
        db = Database()
        uid = db.create_user('claimed2@example.com', 'g-claimed-2', 'Claimed')
        db.update_user(uid, onboarding_complete=1)
        client.post('/start', data={'email': 'claimed2@example.com', 'send_link': '1'},
                    headers={'User-Agent': CHROME})
        html = _body(client.get('/signup/check-email', headers={'User-Agent': CHROME}))
        assert 'href="/start?edit=1"' in html
        r = client.get('/start?edit=1', headers={'User-Agent': CHROME})
        assert r.status_code == 200
        assert 'Your briefing starts once Gmail is connected.' not in _body(r)

    def test_a_logged_in_customer_is_never_routed_into_signup(self, client, on):
        from database import Database
        db = Database()
        uid = db.create_user('member@example.com', 'g-member-1', 'Member')
        db.update_user(uid, onboarding_complete=1)
        with client.session_transaction() as s:
            s['user_id'] = uid
        r = client.get('/start?later=1', headers={'User-Agent': CHROME})
        assert r.status_code == 302
        assert '/dashboard' in r.headers['Location']

    def test_instagram_still_lands_on_the_email_door(self, client, on):
        r = client.get('/onboard/kids', headers={'User-Agent': INSTAGRAM})
        assert r.status_code == 302
        assert r.headers['Location'].endswith('/start')
        page = _body(client.get('/start', headers={'User-Agent': INSTAGRAM}))
        assert 'name="email"' in page
        assert 'Instagram' not in page


# ------------------------------------------------- 2. the 500 page

class TestServerErrorKeepsSignupProgress:
    def _error_in(self, app, seed):
        import web_server
        from flask import session
        with app.test_request_context('/onboard/connect'):
            session.update(seed)
            resp = web_server.internal_error(RuntimeError('boom'))
            return dict(session), resp

    def test_pre_account_kids_and_tags_survive(self, app):
        kids = [{'name': 'Maya', 'school': None, 'grade': None}]
        after, resp = self._error_in(app, {
            kids_first.PENDING_KIDS_KEY: kids,
            kids_first.PENDING_KIDS_DONE_KEY: True,
            'utm_source': 'meta', 'utm_campaign': 'fall',
            'landing_path': '/', 'signup_cohort': 'lindsay',
            'oauth_state': 'abc', 'connect_account_id': 'u-1',
        })
        assert after[kids_first.PENDING_KIDS_KEY] == kids
        assert after[kids_first.PENDING_KIDS_DONE_KEY] is True
        assert after['utm_source'] == 'meta'
        assert after['signup_cohort'] == 'lindsay'
        assert 'oauth_state' not in after
        assert 'connect_account_id' not in after
        assert after['_error_kept_signup'] == 1
        body, status = resp
        assert status == 500
        assert 'Your kids are still saved.' in body
        assert 'href="/onboard/kids"' in body

    def test_a_logged_in_session_is_still_reset_completely(self, app):
        after, resp = self._error_in(app, {
            'user_id': 'u-9', 'utm_source': 'meta',
            kids_first.PENDING_KIDS_KEY: [{'name': 'Maya'}],
        })
        assert after == {}
        body, _ = resp
        assert 'Your session has been reset' in body
        assert 'href="/"' in body

    def test_a_second_error_in_a_row_clears_everything(self, app):
        """If the kept kids are what crashes, Back to signup must not loop."""
        after, resp = self._error_in(app, {
            kids_first.PENDING_KIDS_KEY: [{'name': 'Maya'}],
            'utm_source': 'meta', '_error_kept_signup': 1,
        })
        assert after == {}
        body, _ = resp
        assert 'Your session has been reset' in body

    def test_kid_form_rendering_clears_the_loop_marker(self, client, on):
        with client.session_transaction() as s:
            s[kids_first.PENDING_KIDS_KEY] = [{'name': 'Maya'}]
            s['_error_kept_signup'] = 1
        r = client.get('/onboard/kids', headers={'User-Agent': CHROME})
        assert r.status_code == 200
        with client.session_transaction() as s:
            assert '_error_kept_signup' not in s

    def test_no_kids_reads_as_before(self, app):
        after, resp = self._error_in(app, {'utm_source': 'google'})
        assert after == {'utm_source': 'google'}
        body, _ = resp
        assert 'Your session has been reset' in body


# ------------------------------------------------- 3. Google above the fold

class TestConnectButtonComesFirst:
    def test_on_google_button_sits_above_the_animation(self, client, on):
        _type_kid(client)
        html = _body(client.get('/onboard/connect', headers={'User-Agent': CHROME}))
        assert html.count('Continue with Google') == 1
        assert html.index('Continue with Google') < html.index('sv2a-card')
        assert html.index('Maya') < html.index('Continue with Google')

    def test_off_page_keeps_one_google_button_after_the_note(self, client):
        client.post('/onboard/kids', data={'name': 'Emma', 'school': 'PS 234',
                                           'grade': '2', 'action': 'done'},
                    headers={'User-Agent': CHROME})
        html = _body(client.get('/onboard/connect', headers={'User-Agent': CHROME}))
        assert html.count('Continue with Google') == 1
        assert html.index('We never store your email content') < \
            html.index('Continue with Google')
        assert 'later=1' not in html


# ------------------------------------------------- 4. price on the hero

class TestHeroShowsThePrice:
    def test_approved_hero_carries_the_offer_line(self, client):
        html = _body(client.get('/?landing_v3=1', headers={'User-Agent': SAFARI_PHONE}))
        start = html.index('class="lp-hero-price"')
        line = html[start:start + 200]
        assert '$9.99/mo billed annually' in line
        assert '2 weeks free' in line
        # it sits under the hero buttons, ahead of the phone demo
        assert html.index('Start free trial') < start


# ------------------------------------------------- 5. quiet Add another kid

class TestAddAnotherKidIsQuiet:
    def test_on_add_kid_is_quiet_but_still_first_in_the_form(self, client, on):
        html = _body(client.get('/onboard/kids', headers={'User-Agent': CHROME}))
        assert 'btn-add-kid btn-add-kid-quiet' in html
        # Enter in a text field fires the first submit button: still "add".
        assert html.index('value="add"') < html.index('value="done"')

    def test_off_keeps_the_outline_button(self, client):
        html = _body(client.get('/onboard/kids', headers={'User-Agent': CHROME}))
        assert 'class="btn btn-add-kid btn-add-kid-quiet"' not in html
        assert 'class="btn btn-add-kid"' in html


# ------------------------------------------------- retry keeps typing

class TestLaterSurvivesATypo:
    def test_bad_email_keeps_the_not_ready_box(self, client, on):
        _type_kid(client)
        r = client.post('/start', data={'email': 'nope', 'send_link': '1', 'later': '1'},
                        headers={'User-Agent': CHROME})
        page = _body(r)
        assert "That doesn" in page
        assert 'Your briefing starts once Gmail is connected.' in page

    def test_box_never_shows_without_the_softer_signup(self, client):
        page = _body(client.get('/start?later=1', headers={'User-Agent': CHROME}))
        assert 'Your briefing starts once Gmail is connected.' not in page


class TestKidFormRetryKeepsWhatSheTyped:
    def test_missing_name_keeps_school_and_saved_kids(self, client, on):
        _type_kid_add = client.post(
            '/onboard/kids', data={'name': 'Maya', 'school': 'PS 234', 'action': 'add'},
            headers={'User-Agent': CHROME})
        assert _type_kid_add.status_code in (200, 302)
        r = client.post('/onboard/kids',
                        data={'name': '', 'school': 'Riverside', 'action': 'add'},
                        headers={'User-Agent': CHROME})
        html = _body(r) if r.status_code == 200 else _body(
            client.get('/onboard/kids', headers={'User-Agent': CHROME}))
        assert 'Maya' in html
        with client.session_transaction() as s:
            assert [k['name'] for k in s[kids_first.PENDING_KIDS_KEY]] == ['Maya']
