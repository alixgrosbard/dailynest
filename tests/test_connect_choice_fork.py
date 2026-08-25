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
  6. An ABANDONED direct connect does not stay in the browser. Tapping the
     Google button writes the account id to the session before the hop, and
     walking away at Google leaves it there aimed at an unclaimed account. The
     next OAuth completion in that browser would then attach a stranger's
     mailbox to her row. Reaching the fork or choosing the mailed link both
     mean she is not mid-OAuth, so both clear it.
  7. The direct path names the address her briefings go to, and offers a way
     back to fix it. The mailed link proved she can read what she typed;
     direct connect proves nothing, so a typo has to be correctable here.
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
def google_returns(monkeypatch):
    """Finish a REAL OAuth callback without touching Google.

    Only the two network hops are faked: the token exchange and the userinfo
    read. The branch decision under test, and every guard past it, is the live
    code in auth.handle_oauth_callback, because a test that stubbed the branch
    would pass on the bug.
    """
    import requests
    import auth
    import web_server

    state = {'info': {}}

    class _TokenResponse:
        status_code = 200
        text = ''

        @staticmethod
        def json():
            return {'access_token': 'a', 'refresh_token': 'r',
                    'expires_in': 3600,
                    'scope': 'https://www.googleapis.com/auth/gmail.readonly'}

    class _UserInfoService:
        def userinfo(self):
            return self

        def get(self):
            return self

        def execute(self):
            return state['info']

    monkeypatch.setattr(requests, 'post', lambda *a, **kw: _TokenResponse())
    monkeypatch.setattr(auth, 'get_google_client_config',
                        lambda: {'web': {'client_id': 'c',
                                         'client_secret': 's'}})
    monkeypatch.setattr(auth, 'build', lambda *a, **kw: _UserInfoService())
    # A side effect of the connect branch, not the branch decision. Left armed
    # it would start a real pipeline run from inside the test.
    monkeypatch.setattr(web_server, '_fire_first_digest_async',
                        lambda *a, **kw: None)

    def _complete(client, google_id, email, name='Chris'):
        state['info'] = {'id': google_id, 'email': email, 'name': name}
        with client.session_transaction() as s:
            s['oauth_state'] = 'state-token'
        return client.get('/auth/callback?code=code&state=state-token')

    return _complete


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
    """Type an address, add a kid, save a schedule, save the plan step.

    Lands on the fork. Two-screen split (2026-08-03): /onboard/schedule no
    longer redirects to the fork itself -- it saves the digest fields and
    hands off to /onboard/plan, whose POST is what actually redirects an
    email-first (unverified) session to signup_connect_choice.
    """
    client.post('/start', data={'email': email},
                headers={'User-Agent': ua})
    client.post('/onboard/children', data={
        'name': 'Emma', 'school': 'PS 234', 'grade': '1'},
        headers={'User-Agent': ua})
    client.post('/onboard/schedule', data={
        'timezone': 'America/New_York', 'digest_frequency': 'daily',
        'digest_time': '07:00'}, headers={'User-Agent': ua})
    return client.post('/onboard/plan', data={
        'billing_cadence': 'annual'}, headers={'User-Agent': ua})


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


# ------------------------------------- an abandoned connect must not stick

class TestAbandonedConnectDoesNotStickToTheBrowser:
    """The Google button writes session['connect_account_id'] BEFORE the hop
    to Google, and only a completed callback pops it. Walk away at the Google
    screen and that key stays in the browser, still aimed at an account nobody
    has claimed yet.

    Two people get hurt by it. The next OAuth completion in that browser, with
    any Google account not already in DailyNest, goes down the connect branch
    and attaches that mailbox to HER row: no second users row is created, so
    nothing looks wrong, and her address starts receiving briefings built from
    his inbox. And a real existing customer signing in normally on that browser
    is diverted into the same branch, where guard (a) refuses them their own
    login.

    The fork manufactures these at exactly the rate of the failure it exists to
    route around, because the in-app variant deliberately offers "Connect here
    anyway" on the device where Google auth is expected to fail.
    """

    def _abandon_at_google(self, client, email='sarah@school-mom.com'):
        """Reach the fork, tap the Google button, and never come back from
        Google. Returns the signup account id."""
        from flask import session
        with client:
            _reach_the_fork(client, email=email)
            uid = session['user_id']
            resp = client.post('/signup/connect/google')
            assert '/auth/google' in resp.headers['Location']
            assert session['connect_account_id'] == uid
        return uid

    def test_choosing_the_mailed_link_clears_it(self, client, no_mail):
        """The reviewer's exact sequence, which ends with the key still set."""
        from flask import session
        self._abandon_at_google(client)
        with client:
            client.post('/signup/connect/email')
            client.get('/signup/check-email')
            client.get('/start')
            assert 'connect_account_id' not in session
            assert 'connect_token' not in session

    def test_coming_back_to_the_fork_clears_it(self, client, no_mail):
        """Rendering the fork means she is not mid-OAuth, by definition."""
        from flask import session
        self._abandon_at_google(client)
        with client:
            assert client.get('/signup/connect').status_code == 200
            assert 'connect_account_id' not in session
            assert 'connect_token' not in session

    def test_the_next_google_account_gets_its_own_row_not_hers(
            self, client, no_mail, google_returns):
        """The mis-attach itself, end to end through the real callback."""
        from database import Database
        d = Database()
        sarah = self._abandon_at_google(client)
        client.post('/signup/connect/email')
        client.get('/start')

        google_returns(client, 'g-chris', 'chris@example.com', 'Chris')

        hers = d.get_user(sarah)
        assert hers['google_id'] != 'g-chris'
        assert hers['email'] == 'sarah@school-mom.com'
        his = d.get_user_by_google_id('g-chris')
        assert his is not None and his['id'] != sarah
        assert his['email'] == 'chris@example.com'
        # Her kid stays hers. This is the visible half of the failure: a
        # promoted session on her account, looking at her child.
        assert [k['name'] for k in d.get_user_children(sarah)] == ['Emma']
        assert d.get_user_children(his['id']) == []

    def test_an_existing_customer_is_not_refused_their_own_login(
            self, client, no_mail, google_returns):
        """The second consequence of the same stale key: a returning customer
        diverted into the connect branch, where guard (a) fires and tells her
        the Google account she has always used belongs to someone else."""
        from flask import session
        from database import Database
        d = Database()
        customer = d.create_user('returning@gmail.com', 'g-returning',
                                 'Returning')
        d.update_user(customer, onboarding_complete=1)

        self._abandon_at_google(client)
        client.post('/signup/connect/email')

        with client:
            resp = google_returns(client, 'g-returning', 'returning@gmail.com',
                                  'Returning')
            assert resp.status_code == 302
            assert '/auth/login' not in resp.headers['Location']
            assert session['user_id'] == customer

    def test_the_google_button_still_sets_it(self, client, no_mail):
        """Clear-then-set, not blanket-clear. This route legitimately writes
        the key on its way to Google, and taking that away turns direct connect
        into a fresh signup that collides with her own half-finished row."""
        from flask import session
        with client:
            _reach_the_fork(client)
            uid = session['user_id']
            client.get('/signup/connect')
            client.post('/signup/connect/google')
            assert session['connect_account_id'] == uid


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


# ------------------------------------- the address is named and correctable

class TestTheDestinationAddressIsNamedAndCorrectable:
    """The mailed link proved she could read the address she typed, so a typo
    corrected itself: she never got the link. The direct path proves nothing,
    and users.email is the first briefing recipient, so an unnoticed typo would
    send her briefing (her kids' names in it) to a stranger within moments and
    keep going daily. Guard (b) does not catch it, because a plain typo is not
    a claimed account.

    So the address is LABELLED as the destination, and there is a way back.
    """

    def test_the_address_is_labelled_as_the_destination(self, client, no_mail):
        _reach_the_fork(client, email='sarah@school-mom.com')
        html = _fork_html(client, UA_DESKTOP)
        assert signup_link.CONNECT_CHOICE_DESTINATION in html
        assert 'sarah@school-mom.com' in html
        # The label has to sit with the address, not float somewhere else on
        # the page: unlabelled, the address reads as "the account".
        assert (html.index('sarah@school-mom.com')
                - html.index(signup_link.CONNECT_CHOICE_DESTINATION)) < 400

    def test_she_can_get_back_to_the_email_step_to_fix_it(self, client,
                                                          no_mail):
        _reach_the_fork(client)
        html = _fork_html(client, UA_DESKTOP)
        assert signup_link.CONNECT_CHOICE_DESTINATION_FIX in html
        fix_at = html.index(signup_link.CONNECT_CHOICE_DESTINATION_FIX)
        # The link around it points at the email step.
        assert 'href="/start"' in html[fix_at - 300:fix_at]

    def test_it_is_above_the_buttons_not_a_footnote(self, client, no_mail):
        """Before she commits, not after. Either device order."""
        for ua in (UA_DESKTOP, UA_INSTAGRAM):
            _reach_the_fork(client, ua=ua)
            html = _fork_html(client, ua)
            fix_at = html.index(signup_link.CONNECT_CHOICE_DESTINATION_FIX)
            assert fix_at < html.index('dn-connect-primary')

    def test_both_device_states_name_it(self, client, no_mail):
        _reach_the_fork(client, email='sarah@school-mom.com', ua=UA_INSTAGRAM)
        html = _fork_html(client, UA_INSTAGRAM)
        assert signup_link.CONNECT_CHOICE_DESTINATION in html
        assert signup_link.CONNECT_CHOICE_DESTINATION_FIX in html

    def test_going_back_lands_on_the_email_field(self, client, no_mail):
        """The link is only worth having if the screen it reaches actually lets
        her type a different address."""
        _reach_the_fork(client)
        resp = client.get('/start')
        assert resp.status_code == 200
        assert 'name="email"' in resp.get_data(as_text=True)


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
        # Measured against the LAST checkout form: the founder added a second
        # CTA at the very top of the page (2026-08-03, "people are dropping
        # off here"), so the first occurrence is above all copy by design.
        assert html.index(sentence) < html.rindex('billing/checkout')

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
