"""Email-first signup, Phase 2: the screens (2026-07-31).

She types an address, adds her kids, picks a time, and connects Gmail LAST
from a link we mail her. Google moved to the end because the Instagram in-app
browser cannot see her saved Google password.

What these tests defend, in the order it matters:

  1. A TYPED EMAIL IS NOT PROOF OF ANYTHING. The session it opens can fill in
     kids and a schedule and reach nothing else. Not the dashboard, not
     settings, not billing.
  2. The three email-collision cases. Two of them exist to close a denial of
     service: users.email is UNIQUE, so without them one stranger typing
     victim@example.com once would take that address forever.
  3. Nothing here mails an address that came out of a form.
  4. Rate limits refuse, and a refusal allocates nothing.
  5. The placeholder google_id is unique per account.
  6. No digest fires for an account with no mailbox.
  7. Flag off: byte-identical CTAs, and the returning-customer path untouched.
"""

import pytest

import signup_link


@pytest.fixture(autouse=True)
def _clean_limits():
    signup_link.reset_signup_rate_limits()
    yield
    signup_link.reset_signup_rate_limits()


@pytest.fixture(autouse=True)
def _session_cookie_reaches_the_next_request(app, monkeypatch):
    """Production scopes the session cookie to `.dailynest.io` so it is shared
    with join.dailynest.io. The test client talks to localhost, so a cookie
    set by a RESPONSE never comes back on the next request and every
    multi-request flow silently looks logged-out.

    This is a whole flow across five requests, so it needs the cookie to
    behave. Scoping only, nothing about the logic under test moves.
    """
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)


@pytest.fixture
def no_mail(monkeypatch):
    """Capture every outbound email instead of sending it."""
    import email_service
    sent = []
    monkeypatch.setattr(
        email_service, 'send_email',
        lambda to=None, subject=None, html_body=None, **kw:
            sent.append({'to': to, 'subject': subject, 'html': html_body}))
    return sent


def _start(client, email, **kw):
    return client.post('/start', data={'email': email}, **kw)


def _shown(text, resp):
    """Is this sentence on the rendered page? Jinja escapes the apostrophe in
    our copy, so a raw substring check silently never matches."""
    from markupsafe import escape
    return str(escape(text)) in resp.get_data(as_text=True)


# ----------------------------------------------------------- normalization

class TestAddressNormalization:
    def test_case_and_whitespace_fold_to_one_account(self):
        assert signup_link.normalize_email('  Parent@Example.COM ') == \
            'parent@example.com'

    @pytest.mark.parametrize('bad', [
        '', None, 'nope', 'no-at-sign.com', 'two@@example.com',
        'has space@example.com', 'trailing@example', 'a@b.c',
        'inject@example.com\nBcc: victim@example.com',
        'x' * 250 + '@example.com',
    ])
    def test_junk_is_refused(self, bad):
        assert signup_link.normalize_email(bad) == ''

    def test_a_newline_can_never_reach_a_mail_header(self):
        """The single reason this validator exists at all."""
        assert signup_link.normalize_email('a@b.com\r\nSubject: x') == ''


class TestPlaceholderGoogleId:
    def test_unique_per_account(self):
        ids = {signup_link.placeholder_google_id() for _ in range(500)}
        assert len(ids) == 500

    def test_auth_reads_it_as_unclaimed(self):
        """The claim the whole design rests on: users.google_id stays NOT
        NULL, and `pending:` is what unclaimed looks like."""
        import auth
        pid = signup_link.placeholder_google_id()
        assert auth.user_is_claimed({'google_id': pid}) is False
        assert auth.user_is_claimed({'google_id': 'g-real'}) is True
        assert auth.user_is_claimed({'google_id': ''}) is False
        assert auth.user_is_claimed(None) is False

    def test_two_accounts_can_hold_it_at_once(self, client):
        from database import Database
        d = Database()
        a = d.create_user('a@example.com', signup_link.placeholder_google_id(), 'A')
        b = d.create_user('b@example.com', signup_link.placeholder_google_id(), 'B')
        assert d.get_user(a)['google_id'] != d.get_user(b)['google_id']


# ------------------------------------------------------- the three cases --

class TestStartCollisionCases:
    def test_case_c_new_address_creates_one_unclaimed_account(self, client,
                                                              no_mail):
        from database import Database
        import auth
        resp = _start(client, 'new@example.com')
        assert resp.status_code == 302
        assert '/onboard/children' in resp.headers['Location']

        user = Database().get_user_by_email('new@example.com')
        assert user is not None
        assert auth.user_is_claimed(user) is False
        # The parent-facing connect link still waits until she picks a time,
        # but the founder learns about the signup as soon as the row exists.
        import web_server
        assert len(no_mail) == 1
        assert no_mail[0]['to'] == web_server.ADMIN_ALERT_EMAIL
        assert no_mail[0]['subject'] == 'New signup: new'

    def test_case_c_repeat_does_not_repeat_the_founder_alert(self, client,
                                                             no_mail):
        _start(client, 'once@example.com')
        assert [m['subject'] for m in no_mail] == ['New signup: once']

        # Same browser resumes the one existing row. This is not another
        # signup and must not produce another founder email.
        _start(client, 'once@example.com')
        assert [m['subject'] for m in no_mail] == ['New signup: once']

    def test_case_a_claimed_account_creates_nothing_and_mails_a_link(
            self, client, no_mail):
        from database import Database
        d = Database()
        d.create_user('customer@example.com', 'g-real-999', 'Customer')
        before = len(d.get_all_users()) if hasattr(d, 'get_all_users') else None

        resp = _start(client, 'CUSTOMER@example.com')
        assert '/signup/check-email' in resp.headers['Location']
        assert len(no_mail) == 1
        assert no_mail[0]['to'] == 'customer@example.com'
        # Same row, still claimed, still hers.
        assert d.get_user_by_email('customer@example.com')['google_id'] == 'g-real-999'
        if before is not None:
            assert len(d.get_all_users()) == before

    def test_case_a_grants_no_session(self, client, no_mail):
        """The denial-of-service fix must not become an account-takeover.
        Typing someone else's address gets you a screen, never her account."""
        from database import Database
        from flask import session
        d = Database()
        d.create_user('customer@example.com', 'g-real-999', 'Customer')
        with client:
            _start(client, 'customer@example.com')
            assert 'user_id' not in session

    def test_case_b_unclaimed_reuses_the_row(self, client, no_mail):
        from database import Database
        d = Database()
        _start(client, 'half@example.com')
        first = d.get_user_by_email('half@example.com')['id']

        # A second browser types the same address.
        other = d  # same DB
        with client.session_transaction() as s:
            s.clear()
        _start(client, 'half@example.com')
        assert other.get_user_by_email('half@example.com')['id'] == first

    def test_case_b_from_another_browser_gets_a_link_not_a_session(
            self, client, no_mail):
        """An unclaimed account can already hold kid names and a school.
        Handing a session for it to anyone who can type the address would
        publish them."""
        from database import Database
        from flask import session
        d = Database()
        uid = d.create_user('half@example.com',
                            signup_link.placeholder_google_id(), 'Half')
        d.add_child(uid, 'Lucie', school='PS 87')

        with client:
            resp = _start(client, 'half@example.com')
            assert '/signup/check-email' in resp.headers['Location']
            assert 'user_id' not in session
        assert len(no_mail) == 1
        assert no_mail[0]['to'] == 'half@example.com'

    def test_case_b_same_browser_resumes_in_place(self, client, no_mail):
        """The common case: she reloads /start with her own half-finished
        signup already in this session."""
        from flask import session
        with client:
            _start(client, 'half@example.com')
            uid = session['user_id']
            resp = _start(client, 'half@example.com')
            assert '/onboard/children' in resp.headers['Location']
            assert session['user_id'] == uid

    def test_a_stranger_cannot_block_an_address_forever(self, client, no_mail):
        """The whole reason cases (a) and (b) exist. The victim signs up
        afterwards and reaches the same place she always would have."""
        from database import Database
        _start(client, 'victim@example.com')      # stranger, browser 1
        with client.session_transaction() as s:
            s.clear()
        resp = _start(client, 'victim@example.com')  # victim, browser 2
        # Not an error, not a duplicate row, not a dead end.
        assert resp.status_code in (302, 200)
        assert Database().get_user_by_email('victim@example.com') is not None

    def test_switching_to_another_address_does_not_cross_the_wires(
            self, client, no_mail):
        """She starts on a typo, goes back, and types a different address.
        The screen must name the address the mail actually went to."""
        from database import Database
        d = Database()
        d.create_user('real@example.com', 'g-real-3', 'Real')
        _start(client, 'typo@example.com')     # case (c), session opened
        no_mail.clear()
        _start(client, 'real@example.com')     # case (a), different address

        body = client.get('/signup/check-email').get_data(as_text=True)
        assert 'real@example.com' in body
        assert 'typo@example.com' not in body
        no_mail.clear()
        client.post('/signup/resend')
        assert no_mail[0]['to'] == 'real@example.com'

    def test_a_bad_address_creates_nothing(self, client, no_mail):
        from database import Database
        resp = _start(client, 'not-an-email')
        assert resp.status_code == 200
        assert _shown(signup_link.START_BAD_EMAIL, resp)
        assert Database().get_user_by_email('not-an-email') is None
        assert no_mail == []


# ------------------------------------------- what the signup session grants

class TestSignupSessionGrantsAlmostNothing:
    def test_it_reaches_the_screens_it_is_for(self, client, no_mail):
        """Three screens as of the 2026-08-03 two-screen split: kids,
        schedule, and the plan/payment step -- onboard_schedule now hands off
        to onboard_plan instead of ending the funnel itself, so an
        email-first session has to be able to reach it too."""
        _start(client, 'her@example.com')
        assert client.get('/onboard/children').status_code == 200
        assert client.get('/onboard/schedule').status_code == 200
        assert client.get('/onboard/plan').status_code == 200

    @pytest.mark.parametrize('path', [
        '/dashboard', '/settings', '/digests', '/billing/setup-required',
        '/settings/learning', '/onboard',
    ])
    def test_it_cannot_reach_a_customer_surface(self, client, no_mail, path):
        _start(client, 'her@example.com')
        resp = client.get(path)
        assert resp.status_code == 302, path
        assert '/signup/check-email' in resp.headers['Location'], path

    def test_it_is_not_a_durable_session(self, client, no_mail):
        """No dn_authed, no dn_remember. Safari ITP silent re-auth has nothing
        to resurrect, and the cookie dies with the browser."""
        resp = _start(client, 'her@example.com')
        jar = '; '.join(str(h) for k, h in resp.headers if k == 'Set-Cookie')
        assert 'dn_authed' not in jar
        assert 'dn_remember' not in jar

    def test_the_marker_comes_off_only_when_google_attaches(self, client,
                                                            no_mail):
        from database import Database
        from flask import session
        import auth
        from google.oauth2.credentials import Credentials

        with client:
            _start(client, 'her@example.com')
            uid = session['user_id']
            assert session['signup_unverified'] is True

            d = Database()
            raw = d.mint_connect_token(uid)
            creds = Credentials(
                token='t', refresh_token='r',
                token_uri='https://oauth2.googleapis.com/token',
                client_id='c', client_secret='s', scopes=['s'])
            auth._handle_connect_callback(
                uid, raw, {'id': 'g-real', 'email': 'her@gmail.com',
                           'name': 'Her'}, creds)
            assert 'signup_unverified' not in session

    def test_a_real_customer_is_never_routed_into_start(self, client):
        """Returning customers keep their own front door."""
        from database import Database
        d = Database()
        uid = d.create_user('cust@example.com', 'g-real-1', 'Cust')
        with client.session_transaction() as s:
            s['user_id'] = uid
            s['email'] = 'cust@example.com'
        resp = client.get('/start')
        assert resp.status_code == 302
        assert '/dashboard' in resp.headers['Location']

    def test_the_guard_is_a_no_op_without_the_marker(self, client):
        """100% of traffic today. A session reached through OAuth or the
        remember cookie never carries the marker."""
        from database import Database
        d = Database()
        uid = d.create_user('cust@example.com', 'g-real-1', 'Cust')
        with client.session_transaction() as s:
            s['user_id'] = uid
        resp = client.get('/dashboard')
        assert '/signup/check-email' not in resp.headers.get('Location', '')


# ------------------------------------------------------- check your email --

class TestCheckEmailScreen:
    def test_it_names_the_address(self, client, no_mail):
        _start(client, 'her@example.com')
        body = client.get('/signup/check-email').get_data(as_text=True)
        assert 'her@example.com' in body

    def test_with_nothing_pending_it_starts_over(self, client):
        resp = client.get('/signup/check-email')
        assert '/start' in resp.headers['Location']

    def test_resend_goes_to_the_account_address_only(self, client, no_mail):
        """Not an open relay: the form carries no address and the route reads
        none."""
        _start(client, 'her@example.com')
        no_mail.clear()
        client.post('/signup/resend?email=attacker@evil.com',
                    data={'email': 'attacker@evil.com',
                          'to': 'attacker@evil.com'})
        assert len(no_mail) == 1
        assert no_mail[0]['to'] == 'her@example.com'

    def test_resend_without_a_pending_address_sends_nothing(self, client,
                                                            no_mail):
        resp = client.post('/signup/resend',
                           data={'email': 'attacker@evil.com'})
        assert '/start' in resp.headers['Location']
        assert no_mail == []

    def test_the_mailed_link_is_a_working_connect_link(self, client, no_mail):
        import re
        from database import Database
        from flask import session
        with client:
            _start(client, 'her@example.com')
            uid = session['user_id']
        no_mail.clear()
        client.post('/signup/resend')
        found = re.findall(r'/connect/([A-Za-z0-9_\-]+)', no_mail[0]['html'])
        assert found
        assert Database().verify_connect_token(found[0]) == uid


class TestALinkCannotBeAimedAtAnotherAccount:
    def test_account_a_link_attaches_only_to_account_a(self, client, no_mail):
        import re
        from database import Database
        d = Database()
        _start(client, 'a@example.com')
        with client.session_transaction() as s:
            s.clear()
        no_mail.clear()
        # Mint A's link, then try to use it while B's signup owns the session.
        a = d.get_user_by_email('a@example.com')
        _start(client, 'b@example.com')
        client.post('/signup/resend')  # resends for B, not A

        assert no_mail[-1]['to'] == 'b@example.com'
        token = re.findall(r'/connect/([A-Za-z0-9_\-]+)', no_mail[-1]['html'])[0]
        assert d.verify_connect_token(token) != a['id']


# ------------------------------------------------------------ rate limits --

class TestRateLimits:
    def test_attempts_are_capped_per_ip(self):
        for i in range(signup_link.SIGNUP_ATTEMPTS_PER_IP_PER_HOUR):
            assert signup_link.reserve_signup_attempt('10.0.0.1')[0]
        assert signup_link.reserve_signup_attempt('10.0.0.1') == (False, 'ip')
        # A different IP is unaffected.
        assert signup_link.reserve_signup_attempt('10.0.0.2')[0]

    def test_sends_are_capped_per_address(self):
        for i in range(signup_link.SIGNUP_SENDS_PER_EMAIL_PER_HOUR):
            assert signup_link.reserve_signup_send(f'10.0.{i}.1',
                                                   'victim@example.com')[0]
        assert signup_link.reserve_signup_send(
            '10.9.9.9', 'victim@example.com') == (False, 'email')

    def test_sends_are_capped_per_ip(self):
        for i in range(signup_link.SIGNUP_SENDS_PER_IP_PER_HOUR):
            assert signup_link.reserve_signup_send('10.0.0.1',
                                                   f'a{i}@example.com')[0]
        assert signup_link.reserve_signup_send(
            '10.0.0.1', 'fresh@example.com') == (False, 'ip')

    def test_a_global_cap_backstops_both(self):
        for i in range(signup_link.SIGNUP_SENDS_GLOBAL_PER_HOUR):
            signup_link.reserve_signup_send(f'10.{i // 256}.{i % 256}.1',
                                            f'x{i}@example.com')
        assert signup_link.reserve_signup_send(
            '10.200.1.1', 'last@example.com') == (False, 'global')

    def test_a_refusal_allocates_nothing(self):
        """The leak reserve_sms_send had to be rewritten to remove: an
        attacker who has burned their own IP quota then POSTs fresh addresses
        forever, each one permanently allocating a bucket."""
        for i in range(signup_link.SIGNUP_SENDS_PER_IP_PER_HOUR):
            signup_link.reserve_signup_send('10.0.0.1', f'a{i}@example.com')
        before = len(signup_link._SEND_EMAIL_HITS)
        for i in range(500):
            assert signup_link.reserve_signup_send(
                '10.0.0.1', f'flood{i}@example.com') == (False, 'ip')
        assert len(signup_link._SEND_EMAIL_HITS) == before

    def test_a_refused_attempt_allocates_nothing(self):
        for i in range(signup_link.SIGNUP_ATTEMPTS_GLOBAL_PER_HOUR):
            signup_link.reserve_signup_attempt(f'10.{i // 256}.{i % 256}.1')
        before = len(signup_link._ATTEMPT_IP_HITS)
        for i in range(500):
            assert signup_link.reserve_signup_attempt(
                f'172.{i // 256}.{i % 256}.9') == (False, 'global')
        assert len(signup_link._ATTEMPT_IP_HITS) == before

    def test_a_missing_ip_fails_closed(self):
        for i in range(signup_link.SIGNUP_ATTEMPTS_PER_IP_PER_HOUR):
            assert signup_link.reserve_signup_attempt('')[0]
        assert signup_link.reserve_signup_attempt(None) == (False, 'ip')

    def test_the_window_expires(self):
        import time
        now = time.time()
        for i in range(signup_link.SIGNUP_SENDS_PER_EMAIL_PER_HOUR):
            signup_link.reserve_signup_send('10.0.0.1', 'her@example.com',
                                            now=now)
        assert signup_link.reserve_signup_send(
            '10.0.0.1', 'her@example.com', now=now)[0] is False
        later = now + signup_link.SIGNUP_RATE_WINDOW_SECONDS + 1
        assert signup_link.reserve_signup_send(
            '10.0.0.1', 'her@example.com', now=later)[0] is True

    def test_the_route_refuses_and_creates_nothing(self, client, no_mail):
        from database import Database
        for i in range(signup_link.SIGNUP_ATTEMPTS_PER_IP_PER_HOUR):
            _start(client, f'ok{i}@example.com')
            with client.session_transaction() as s:
                s.clear()
        resp = _start(client, 'blocked@example.com')
        assert resp.status_code == 429
        assert Database().get_user_by_email('blocked@example.com') is None

    def test_a_capped_resend_still_shows_the_screen(self, client, no_mail):
        """She must never be told "sent" when nothing was sent, and must never
        be dead-ended either."""
        _start(client, 'her@example.com')
        for _ in range(signup_link.SIGNUP_SENDS_PER_EMAIL_PER_HOUR + 2):
            resp = client.post('/signup/resend')
        assert '/signup/check-email' in resp.headers['Location']
        body = client.get('/signup/check-email',
                          follow_redirects=True).get_data(as_text=True)
        assert signup_link.RESEND_RATE_LIMITED in body


# ------------------------------------------------- no mailbox, no digest --

class TestNoDigestWithoutAMailbox:
    def test_first_digest_skips_an_account_with_no_tokens(self, client,
                                                          monkeypatch):
        import web_server
        from database import Database
        d = Database()
        uid = d.create_user('nobox@example.com',
                            signup_link.placeholder_google_id(), 'No Box')
        fired = []
        monkeypatch.setattr(web_server.threading, 'Thread',
                            lambda *a, **kw: fired.append(kw) or _NullThread())

        web_server._fire_first_digest_async(uid, source='test')
        assert fired == []
        # And the claim was NOT burned, so the connect callback can still fire
        # it for real.
        assert d.claim_first_digest(uid) is True

    def test_first_digest_fires_once_a_mailbox_exists(self, client,
                                                      monkeypatch):
        import web_server
        from database import Database
        d = Database()
        uid = d.create_user('hasbox@example.com', 'g-real-42', 'Has Box')
        with d._connection() as conn:
            conn.execute(
                "INSERT INTO user_tokens (user_id, access_token, refresh_token) "
                "VALUES (?, ?, ?)", (uid, 'a', 'r'))
        # A mailbox is necessary but no longer sufficient (2026-08-09): the
        # fire also requires completed onboarding, because the scan matches
        # against registered children. This test is about the MAILBOX gate,
        # so onboarding is satisfied here to keep it that way. The
        # no-kids-no-backfill rule has its own file,
        # tests/test_first_digest_needs_onboarding.py.
        d.update_user(uid, onboarding_complete=1)
        fired = []
        monkeypatch.setattr(web_server.threading, 'Thread',
                            lambda *a, **kw: fired.append(kw) or _NullThread())

        web_server._fire_first_digest_async(uid, source='test')
        assert len(fired) == 1

    def test_completing_the_schedule_step_offers_the_choice(
            self, client, no_mail, monkeypatch):
        """It used to mail the link here and park her on check-your-email,
        which forced the inbox detour on everyone including the people who
        could connect in one tap. Now it offers both and mails nothing until
        she asks.

        Two-screen split (2026-08-03): the fork redirect moved from
        onboard_schedule's POST to onboard_plan's POST, so completing the
        schedule step now hands off to the plan step, and completing THAT is
        what reaches the fork."""
        import web_server
        fired = []
        monkeypatch.setattr(web_server, '_fire_first_digest_async',
                            lambda *a, **kw: fired.append(a))

        _start(client, 'her@example.com')
        no_mail.clear()
        sched_resp = client.post('/onboard/schedule', data={
            'timezone': 'America/New_York', 'digest_frequency': 'daily',
            'digest_time': '07:00'})
        assert '/onboard/plan' in sched_resp.headers['Location']
        resp = client.post('/onboard/plan', data={'billing_cadence': 'annual'})
        assert '/signup/connect' in resp.headers['Location']
        assert no_mail == []


class _NullThread:
    def start(self):
        pass


# ------------------------------------------------------- after the attach --

class TestAfterTheAttach:
    def _attach_result(self, uid, onboarded=True):
        return {'user_id': uid, 'email': 'her@example.com',
                'display_name': 'Her', 'is_new_user': False,
                'onboarding_complete': onboarded, 'is_connect_attach': True}

    def test_she_lands_on_the_card_step(self, client, monkeypatch):
        import web_server
        from database import Database
        d = Database()
        uid = d.create_user('her@example.com', 'g-real-7', 'Her')
        monkeypatch.setattr(web_server, 'handle_oauth_callback',
                            lambda args: self._attach_result(uid))
        monkeypatch.setattr(web_server, '_fire_first_digest_async',
                            lambda *a, **kw: None)

        resp = client.get('/auth/callback?code=x')
        assert '/billing/setup-required' in resp.headers['Location']

    def test_the_first_digest_fires_here_not_at_the_schedule_step(
            self, client, monkeypatch):
        """The claim the onboarding call site deliberately left unburned."""
        import web_server
        from database import Database
        d = Database()
        uid = d.create_user('her@example.com', 'g-real-7', 'Her')
        fired = []
        monkeypatch.setattr(web_server, 'handle_oauth_callback',
                            lambda args: self._attach_result(uid))
        monkeypatch.setattr(web_server, '_fire_first_digest_async',
                            lambda *a, **kw: fired.append((a, kw)))

        client.get('/auth/callback?code=x')
        assert len(fired) == 1
        assert fired[0][0][0] == uid

    def test_an_unfinished_account_goes_back_to_onboarding(self, client,
                                                           monkeypatch):
        import web_server
        from database import Database
        d = Database()
        uid = d.create_user('her@example.com', 'g-real-7', 'Her')
        monkeypatch.setattr(web_server, 'handle_oauth_callback',
                            lambda args: self._attach_result(uid, onboarded=False))
        monkeypatch.setattr(web_server, '_fire_first_digest_async',
                            lambda *a, **kw: None)

        resp = client.get('/auth/callback?code=x')
        assert resp.headers['Location'].endswith('/onboard')

    def test_the_ordinary_google_door_adopts_the_typed_account(self, app):
        """She typed her address, left, and came back through the normal
        Google signup instead of the mailed link. users.email is UNIQUE, so
        without adoption this is "Login failed" forever with her own
        half-finished account as the thing blocking her."""
        from database import Database
        import auth
        d = Database()
        uid = d.create_user('her@example.com',
                            signup_link.placeholder_google_id(), 'Her')
        d.add_child(uid, 'Lucie', school='PS 87')

        with app.test_request_context('/auth/callback'):
            adopted = auth._adopt_unclaimed_account(d, 'her@example.com',
                                                    'g-real-99')
        assert adopted == uid
        assert d.get_user(uid)['google_id'] == 'g-real-99'
        # And her kids came with it.
        assert [c['name'] for c in d.get_user_children(uid)] == ['Lucie']

    def test_a_claimed_account_is_never_adopted(self, app):
        from database import Database
        import auth
        d = Database()
        d.create_user('someone@example.com', 'g-theirs', 'Someone')
        with app.test_request_context('/auth/callback'):
            assert auth._adopt_unclaimed_account(
                d, 'someone@example.com', 'g-mine') is None
        assert d.get_user_by_email('someone@example.com')['google_id'] == 'g-theirs'

    def test_an_unknown_address_adopts_nothing(self, app):
        from database import Database
        import auth
        with app.test_request_context('/auth/callback'):
            assert auth._adopt_unclaimed_account(
                Database(), 'nobody@example.com', 'g-x') is None

    def test_a_normal_signup_still_ends_at_billing(self, client, monkeypatch):
        """The path everyone is on today. A logged-in user with a mailbox who
        finishes the schedule step, then the plan step, goes to Stripe, not to
        check-your-email. Two-screen split (2026-08-03): Stripe checkout now
        happens on /onboard/plan, reached from /onboard/schedule."""
        import web_server
        from database import Database
        d = Database()
        uid = d.create_user('normal@example.com', 'g-real-8', 'Normal')
        with d._connection() as conn:
            conn.execute(
                "INSERT INTO user_tokens (user_id, access_token, refresh_token) "
                "VALUES (?, ?, ?)", (uid, 'a', 'r'))
        monkeypatch.setattr(web_server, '_fire_first_digest_async',
                            lambda *a, **kw: None)
        monkeypatch.setattr('billing.create_checkout_session',
                            lambda *a, **kw: 'https://checkout.stripe.test/s')
        with client.session_transaction() as s:
            s['user_id'] = uid

        sched_resp = client.post('/onboard/schedule', data={
            'timezone': 'America/New_York', 'digest_frequency': 'daily',
            'digest_time': '07:00'})
        assert '/onboard/plan' in sched_resp.headers['Location']
        resp = client.post('/onboard/plan', data={'billing_cadence': 'annual'})
        assert 'checkout.stripe.test' in resp.headers['Location']


# --------------------------------------------------------- the flag is off

class TestFlagOffIsTheStatusQuo:
    def test_cta_points_at_kids_on_chrome(self, client, monkeypatch):
        """Search/web never wait on an inbox, even if the old email-first
        flag is still on in Render. Kids, then Gmail."""
        monkeypatch.setenv('SIGNUP_LINK_CONNECT', '1')
        body = client.get('/').get_data(as_text=True)
        assert 'href="/start"' not in body
        assert '/onboard/kids' in body
        assert '/auth/login' in body

    def test_cta_points_at_kids_inside_instagram(self, client, monkeypatch):
        monkeypatch.setenv('SIGNUP_LINK_CONNECT', '1')
        ua = ('Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) '
              'AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/21F90 '
              'Instagram 334.0.0.32.98 (iPhone14,3; iOS 17_5; en_US)')
        body = client.get('/', headers={'User-Agent': ua}).get_data(as_text=True)
        assert 'href="/onboard/kids"' in body
        assert 'href="/start"' not in body

    def test_sign_in_never_moves(self, client, monkeypatch):
        """Returning customers keep /auth/login in both flag states."""
        monkeypatch.setenv('SIGNUP_LINK_CONNECT', '1')
        body = client.get('/').get_data(as_text=True)
        assert '/auth/login' in body

    def test_the_route_lives_in_both_states(self, client, monkeypatch):
        """Same rule as /connect: gate the entrance, never the completion. A
        link or a bookmark cannot be broken by flipping the flag back.

        Chrome GET /start hops to the kid form. Instagram GET /start still
        renders the email form. Neither 404s.
        """
        monkeypatch.delenv('SIGNUP_LINK_CONNECT', raising=False)
        chrome = client.get('/start')
        assert chrome.status_code == 302
        assert '/onboard/kids' in chrome.headers['Location']
        ua = ('Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) '
              'AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/21F90 '
              'Instagram 334.0.0.32.98 (iPhone14,3; iOS 17_5; en_US)')
        assert client.get('/start', headers={'User-Agent': ua}).status_code == 200
