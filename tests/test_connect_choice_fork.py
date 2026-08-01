"""The connect fork (2026-08-01): she picks how to connect, and the device
only picks the default.

Until this shipped, the schedule step ALWAYS mailed a link and parked her on
check-your-email. Right inside Instagram, where the Google button cannot see
her saved password. Wrong on a laptop, where connecting is one tap and a trip
to her inbox is friction we invented for her.

What these tests defend:

  1. BOTH options render in BOTH device states, in the right ORDER, with the
     right EMPHASIS. Presence alone is not the property: presence passes on
     either arrangement, which is exactly the bug that would ship.
  2. Direct connect attaches to the ACCOUNT /START ALREADY CREATED. No second
     user row, and the kids and schedule she already entered survive. This is
     the one thing on this screen that can hurt someone if it is wrong.
  3. Direct connect still goes through the three attach guards, so a Google
     account that belongs to someone else is still refused.
  4. The mailed path still works, unchanged.
  5. Copy: no child named in the connect-link subject, no first-name greeting
     anywhere before the Google attach, the payment sentence on the card
     screen, no em dashes.
"""

import pytest

import signup_link


# A real Instagram iOS user-agent, and a real desktop Safari one. Both go
# through inapp_browser.detect, which is the ONE detector; nothing here writes
# a second one.
UA_INSTAGRAM = ('Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) '
                'AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/21F90 '
                'Instagram 334.0.0.32.98 (iPhone14,3; iOS 17_5; en_US)')
UA_DESKTOP = ('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
              'AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15')


@pytest.fixture(autouse=True)
def _clean_limits():
    signup_link.reset_signup_rate_limits()
    yield
    signup_link.reset_signup_rate_limits()


@pytest.fixture(autouse=True)
def _session_cookie_reaches_the_next_request(app, monkeypatch):
    """Production scopes the session cookie to `.dailynest.io`; the test client
    talks to localhost, so without this every multi-request flow looks logged
    out. Scoping only."""
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)


@pytest.fixture
def no_mail(monkeypatch):
    import email_service
    sent = []
    monkeypatch.setattr(
        email_service, 'send_email',
        lambda to=None, subject=None, html_body=None, **kw:
            sent.append({'to': to, 'subject': subject, 'html': html_body}))
    return sent


def _reach_the_fork(client, email='her@example.com', ua=UA_DESKTOP):
    """Type an address, add a kid, save a schedule. Lands on the fork."""
    client.post('/start', data={'email': email},
                headers={'User-Agent': ua})
    client.post('/onboard/children', data={
        'name': 'Emma', 'school': 'PS 234', 'grade': '1'},
        headers={'User-Agent': ua})
    return client.post('/onboard/schedule', data={
        'timezone': 'America/New_York', 'digest_frequency': 'daily',
        'digest_time': '07:00'}, headers={'User-Agent': ua})


def _fork_html(client, ua):
    return client.get('/signup/connect',
                      headers={'User-Agent': ua}).get_data(as_text=True)


def _order_of(html, *needles):
    """Index of each needle, for asserting DOM order rather than presence."""
    return [html.index(n) for n in needles]


# ------------------------------------------------------------ the two options

class TestBothOptionsAlwaysRender:
    def test_desktop_shows_both(self, client, no_mail):
        _reach_the_fork(client)
        html = _fork_html(client, UA_DESKTOP)
        assert signup_link.CONNECT_CHOICE_GOOGLE in html
        assert signup_link.CONNECT_CHOICE_EMAIL in html
        assert '/signup/connect/google' in html
        assert '/signup/connect/email' in html

    def test_in_app_shows_both(self, client, no_mail):
        """DEVICE-AWARE, NOT DEVICE-RESTRICTED. Some people are already signed
        in to Google inside the app and sail straight through; taking the
        button away from them would be a regression, not a fix."""
        _reach_the_fork(client, ua=UA_INSTAGRAM)
        html = _fork_html(client, UA_INSTAGRAM)
        assert signup_link.CONNECT_CHOICE_EMAIL_INAPP in html
        assert signup_link.CONNECT_CHOICE_GOOGLE_INAPP in html
        assert '/signup/connect/google' in html
        assert '/signup/connect/email' in html


class TestOrderAndEmphasis:
    """Presence passes on either arrangement, so these assert ORDER (position
    in the document) and EMPHASIS (which element carries which class)."""

    def test_desktop_leads_with_google(self, client, no_mail):
        _reach_the_fork(client)
        html = _fork_html(client, UA_DESKTOP)
        google_at, email_at = _order_of(html, '/signup/connect/google',
                                        '/signup/connect/email')
        assert google_at < email_at

    def test_desktop_emphasis_is_on_google(self, client, no_mail):
        _reach_the_fork(client)
        html = _fork_html(client, UA_DESKTOP)
        primary_at = html.index('dn-connect-primary')
        secondary_at = html.index('dn-connect-secondary')
        google_at = html.index('/signup/connect/google')
        email_at = html.index('/signup/connect/email')
        # The primary class belongs to the form that posts to Google.
        assert google_at < primary_at < email_at
        assert email_at < secondary_at

    def test_in_app_leads_with_the_mailed_link(self, client, no_mail):
        _reach_the_fork(client, ua=UA_INSTAGRAM)
        html = _fork_html(client, UA_INSTAGRAM)
        google_at, email_at = _order_of(html, '/signup/connect/google',
                                        '/signup/connect/email')
        assert email_at < google_at

    def test_in_app_emphasis_is_on_the_mailed_link(self, client, no_mail):
        _reach_the_fork(client, ua=UA_INSTAGRAM)
        html = _fork_html(client, UA_INSTAGRAM)
        primary_at = html.index('dn-connect-primary')
        secondary_at = html.index('dn-connect-secondary')
        email_at = html.index('/signup/connect/email')
        google_at = html.index('/signup/connect/google')
        assert email_at < primary_at < google_at
        assert google_at < secondary_at

    def test_in_app_says_why_and_does_not_shame_the_other_option(
            self, client, no_mail):
        import inapp_browser
        _reach_the_fork(client, ua=UA_INSTAGRAM)
        html = _fork_html(client, UA_INSTAGRAM)
        # ONE source for the sentence, shared with the escape screen.
        assert inapp_browser.escape_reason('Instagram') in html
        assert signup_link.CONNECT_CHOICE_INAPP_SECONDARY in html

    def test_a_normal_browser_gets_no_in_app_explanation(self, client, no_mail):
        import inapp_browser
        _reach_the_fork(client)
        html = _fork_html(client, UA_DESKTOP)
        assert inapp_browser.escape_reason('Instagram') not in html


# ------------------------------------------- direct connect attaches, not adds

class TestDirectConnectAttachesToTheExistingAccount:
    def test_it_routes_through_the_connect_branch(self, client, no_mail):
        """The whole safety property in one line: it sets
        session['connect_account_id'], which is what sends
        handle_oauth_callback into _handle_connect_callback instead of the
        ordinary create-a-new-user branch."""
        from flask import session
        with client:
            _reach_the_fork(client)
            uid = session['user_id']
            resp = client.post('/signup/connect/google')
            assert '/auth/google' in resp.headers['Location']
            assert session['connect_account_id'] == uid

    def test_no_second_account_is_created(self, client, no_mail, monkeypatch):
        """Drive the real callback the way the route does and count rows."""
        from flask import session
        from database import Database
        import auth
        from google.oauth2.credentials import Credentials

        d = Database()
        with client:
            _reach_the_fork(client)
            uid = session['user_id']
            before = _user_count(d)

            client.post('/signup/connect/google')
            account_id = session.pop('connect_account_id')
            token = session.pop('connect_token', None)
            auth._handle_connect_callback(
                account_id, token,
                {'id': 'g-real-fork', 'email': 'her@gmail.com', 'name': 'Her'},
                _creds())

            assert account_id == uid
            assert _user_count(d) == before
            assert d.get_user(uid)['google_id'] == 'g-real-fork'

    def test_the_kids_and_schedule_she_entered_survive(self, client, no_mail):
        from flask import session
        from database import Database
        import auth

        d = Database()
        with client:
            _reach_the_fork(client)
            uid = session['user_id']
            client.post('/signup/connect/google')
            auth._handle_connect_callback(
                session.pop('connect_account_id'),
                session.pop('connect_token', None),
                {'id': 'g-real-fork-2', 'email': 'her@gmail.com',
                 'name': 'Her'},
                _creds())

        kids = d.get_user_children(uid)
        assert [k['name'] for k in kids] == ['Emma']
        assert d.get_user(uid)['digest_time'] == '07:00'

    def test_it_refuses_a_google_account_that_belongs_to_someone_else(
            self, client, no_mail):
        """Guard (a) still applies to the direct path. Same door, same
        guards."""
        from flask import session
        from database import Database
        import auth

        d = Database()
        d.create_user('someone@example.com', 'g-taken', 'Someone')
        with client:
            _reach_the_fork(client)
            client.post('/signup/connect/google')
            with pytest.raises(auth.ConnectRefused):
                auth._handle_connect_callback(
                    session.pop('connect_account_id'),
                    session.pop('connect_token', None),
                    {'id': 'g-taken', 'email': 'other@gmail.com',
                     'name': 'Other'},
                    _creds())

    def test_it_refuses_a_claimed_account_on_the_google_address(
            self, client, no_mail):
        """Guard (b)."""
        from flask import session
        from database import Database
        import auth

        d = Database()
        d.create_user('taken@gmail.com', 'g-claimed', 'Taken')
        with client:
            _reach_the_fork(client)
            client.post('/signup/connect/google')
            with pytest.raises(auth.ConnectRefused):
                auth._handle_connect_callback(
                    session.pop('connect_account_id'),
                    session.pop('connect_token', None),
                    {'id': 'g-fresh', 'email': 'taken@gmail.com',
                     'name': 'Taken'},
                    _creds())

    def test_it_accepts_no_account_from_the_request(self, client, no_mail):
        from flask import session
        from database import Database
        d = Database()
        victim = d.create_user('victim@example.com', 'g-victim', 'Victim')
        with client:
            _reach_the_fork(client)
            uid = session['user_id']
            client.post('/signup/connect/google',
                        data={'user_id': victim, 'account_id': victim,
                              'connect_account_id': victim})
            assert session['connect_account_id'] == uid

    def test_without_a_signup_session_it_starts_over(self, client):
        from flask import session
        with client:
            resp = client.post('/signup/connect/google')
            assert '/start' in resp.headers['Location']
            assert 'connect_account_id' not in session


# ----------------------------------------------------- the mailed path stands

class TestTheMailedPathStillWorks:
    def test_choosing_email_mails_the_link_and_shows_check_email(
            self, client, no_mail):
        _reach_the_fork(client)
        no_mail.clear()
        resp = client.post('/signup/connect/email')
        assert '/signup/check-email' in resp.headers['Location']
        assert len(no_mail) == 1
        assert no_mail[0]['to'] == 'her@example.com'

    def test_that_link_attaches_to_the_same_account(self, client, no_mail):
        import re
        from flask import session
        from database import Database
        with client:
            _reach_the_fork(client)
            uid = session['user_id']
        no_mail.clear()
        client.post('/signup/connect/email')
        found = re.findall(r'/connect/([A-Za-z0-9_\-]+)', no_mail[0]['html'])
        assert found
        assert Database().verify_connect_token(found[0]) == uid

    def test_it_mails_the_account_address_not_a_posted_one(self, client,
                                                           no_mail):
        _reach_the_fork(client)
        no_mail.clear()
        client.post('/signup/connect/email?email=attacker@evil.com',
                    data={'email': 'attacker@evil.com',
                          'to': 'attacker@evil.com'})
        assert len(no_mail) == 1
        assert no_mail[0]['to'] == 'her@example.com'

    def test_without_a_signup_session_it_mails_nothing(self, client, no_mail):
        resp = client.post('/signup/connect/email')
        assert '/start' in resp.headers['Location']
        assert no_mail == []


class TestTheForkIsNotAnOpenSurface:
    def test_a_stranger_gets_sent_to_start(self, client):
        resp = client.get('/signup/connect')
        assert resp.status_code == 302
        assert '/start' in resp.headers['Location']

    def test_the_signup_guard_lets_the_fork_through(self, client, no_mail):
        """It is on the deny-by-default allowlist, so the guard cannot bounce
        her off the one screen she needs."""
        _reach_the_fork(client)
        assert client.get('/signup/connect').status_code == 200


# ---------------------------------------------------------------------- copy

class TestCopy:
    def test_the_subject_names_no_child(self):
        import email_service
        subject, _, _ = email_service.build_connect_link_email(
            'Sarah', 'https://dailynest.io/connect/x')
        assert subject == 'One tap and your briefings start'

    def test_the_connect_email_greets_no_one_by_name(self):
        """display_name comes from Google (auth.py) and Google has not happened
        yet. On this path it is the local part of the typed address, so a
        greeting would read "Hi sarah.k.jones"."""
        import email_service
        _, html, text = email_service.build_connect_link_email(
            'sarah.k.jones', 'https://dailynest.io/connect/x')
        assert 'sarah.k.jones' not in html
        assert 'sarah.k.jones' not in text
        assert 'Hi ' not in text
        assert "You're almost set." in text

    def test_the_connect_landing_greets_no_one_by_name(self, client, no_mail):
        from database import Database
        d = Database()
        uid = d.create_user('sarah.k.jones@example.com',
                            signup_link.placeholder_google_id(),
                            'sarah.k.jones')
        raw = d.mint_connect_token(uid)
        html = client.get(f'/connect/{raw}').get_data(as_text=True)
        assert 'sarah.k.jones@example.com' in html   # the address still shows
        assert 'Hi sarah.k.jones' not in html

    def test_the_kids_screen_says_your_family(self, client, no_mail,
                                              monkeypatch):
        """children_v2.html is the redesigned screen, behind
        ONBOARD_REQUIRED_FIELDS. That flag is where the heading lives."""
        monkeypatch.setenv('ONBOARD_REQUIRED_FIELDS', '1')
        client.post('/start', data={'email': 'her@example.com'})
        html = client.get('/onboard/children').get_data(as_text=True)
        assert 'Your <em>family.</em>' in html
        assert 'Tell us about' not in html

    def test_the_card_screen_carries_the_payment_sentence(self, client):
        from database import Database
        d = Database()
        uid = d.create_user('card@example.com', 'g-card', 'Card')
        d.update_user(uid, onboarding_complete=1)
        with client.session_transaction() as s:
            s['user_id'] = uid
        html = client.get('/billing/setup-required').get_data(as_text=True)
        sentence = ("You'll add a payment method to start your trial; you "
                    "won't be charged for 30 days, and you can cancel anytime "
                    "before then.")
        assert sentence in html
        # BEFORE the card, not a footnote after it. The card itself is entered
        # at Stripe, so the checkout form is the last thing on this side.
        assert html.index(sentence) < html.index('billing/checkout')

    def test_no_em_dashes_in_the_copy_we_write(self):
        """Checked against the copy constants and the template SOURCE, not the
        rendered page: base.html carries an em dash inside a CSS comment that
        rides on every screen in the app and has nothing to do with this
        flow."""
        import pathlib
        for name in dir(signup_link):
            if not name.startswith('CONNECT_CHOICE'):
                continue
            value = getattr(signup_link, name)
            assert '—' not in value, name

        root = pathlib.Path(__file__).resolve().parent.parent
        for rel in ('templates/signup/connect_choice.html',
                    'templates/connect.html',
                    'templates/signup/start.html',
                    'templates/signup/check_email.html'):
            src = (root / rel).read_text()
            assert '—' not in src, rel
            assert '&mdash;' not in src, rel

    def test_no_em_dashes_in_the_connect_emails(self):
        import email_service
        for build in (
            lambda: email_service.build_connect_link_email(
                'x', 'https://dailynest.io/connect/x'),
            lambda: email_service.build_gmail_connected_email(
                'Sarah', 'her@gmail.com'),
        ):
            subject, html, text = build()
            for blob in (subject, html, text):
                assert '—' not in blob
                assert '&mdash;' not in blob

    @pytest.mark.parametrize('banned', ['reads your inbox', 'scans your inbox',
                                        'watching for kid email',
                                        'reads the school emails'])
    def test_we_never_describe_reading_her_inbox(self, client, no_mail, banned):
        """Founder, 2026-08-01: "this sounds creepy, please as a rule dont say
        anything like this anywhere again." The narrow exception is permission
        copy naming a LIMIT ("read only", "never sends"), which is why that
        sentence survives on the same screens."""
        import email_service
        _reach_the_fork(client)
        surfaces = [client.get('/signup/connect').get_data(as_text=True)]
        for build in (
            email_service.build_connect_link_email(
                'x', 'https://dailynest.io/connect/x'),
            email_service.build_gmail_connected_email('Sarah', 'her@gmail.com'),
        ):
            surfaces.extend(build)
        for blob in surfaces:
            assert banned.lower() not in blob.lower()


# --------------------------------------------------------------------- helpers

def _creds():
    from google.oauth2.credentials import Credentials
    return Credentials(
        token='t', refresh_token='r',
        token_uri='https://oauth2.googleapis.com/token',
        client_id='c', client_secret='s', scopes=['s'])


def _user_count(db):
    with db._connection() as conn:
        return conn.execute('SELECT COUNT(*) FROM users').fetchone()[0]
