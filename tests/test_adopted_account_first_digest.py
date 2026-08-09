"""ADOPTED_ACCOUNT_FIRST_DIGEST_FIRE — the adoption path must fire the
first-digest pipeline (2026-08-09).

THE HOLE. She typed her address at /start, never clicked the mailed connect
link, and came back through the ordinary Google door. `handle_oauth_callback`
adopts her half-finished row (`_adopt_unclaimed_account`), which is the exact
moment the account first HAS an inbox — and fires nothing. No 30-day backfill,
no NewSignup alert. The mailed-link branch (`is_connect_attach`) was the only
attach-time fire in the product.

WHY IT MATTERS BEYOND A MISSING ALERT. With no backfill, the next thing she
taps ("Send Digest Now") reads a 24-hour window of an inbox nobody has
scanned, renders zero rows, and the quiet-start branch mails her "nothing
needs you yet". A real customer got that over an inbox holding 150
kid-related emails.

The callback here is the REAL one — only Google's two network hops are faked —
because a test that stubbed the branch decision would pass on the bug.

What is pinned:
  1. An adopted callback reports `is_adopted`; no other login shape does.
  2. Flag ON: exactly one fire, source='connect_attach'. NOT a new source
     string — a new one re-opens the multi-identity watchdog race the
     first-touch redesign closed.
  3. Mid-onboarding is not a special case at the call site.
  4. Ordinary existing-user login and ordinary new signup never fire here.
  5. Flag OFF fires nothing.
  6. A raising fire never turns a successful login into "Login failed".
"""

import pytest

FLAG = 'ADOPTED_ACCOUNT_FIRST_DIGEST_FIRE'


@pytest.fixture(autouse=True)
def _session_cookie_reaches_the_next_request(app, monkeypatch):
    """Production scopes the session cookie to `.dailynest.io`; the test
    client talks to localhost, so without this a multi-request flow looks
    logged out. Scoping only."""
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)


@pytest.fixture
def fires(monkeypatch):
    """Capture every _fire_first_digest_async the route makes."""
    import web_server
    calls = []
    monkeypatch.setattr(
        web_server, '_fire_first_digest_async',
        lambda uid, source='onboarding': calls.append((uid, source)))
    return calls


@pytest.fixture
def google_returns(monkeypatch):
    """Finish a REAL OAuth callback without touching Google. Only the token
    exchange and the userinfo read are faked."""
    import requests
    import auth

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

    def _complete(client, google_id, email, name='Parent'):
        state['info'] = {'id': google_id, 'email': email, 'name': name}
        with client.session_transaction() as s:
            s['oauth_state'] = 'state-token'
        return client.get('/auth/callback?code=code&state=state-token')

    return _complete


def _unclaimed(db, email='parent@example.com', onboarding_complete=True):
    """An email-first account: a real row with a placeholder Google id."""
    uid = db.create_user(email, f'pending:{email}', 'Parent')
    db.update_user(uid, onboarding_complete=1 if onboarding_complete else 0)
    return uid


# ------------------------------------------------- 1. the callback contract


class TestCallbackReportsAdoption:
    def test_adopted_login_reports_is_adopted(self, client, google_returns,
                                              fires, monkeypatch):
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _unclaimed(d)

        resp = google_returns(client, 'g-real', 'parent@example.com')

        assert resp.status_code in (301, 302)
        # She was adopted, not duplicated: still one row, now claimed.
        assert d.get_user(uid)['google_id'] == 'g-real'
        assert [c[0] for c in fires] == [uid]

    def test_ordinary_new_signup_is_not_adopted(self, client, google_returns,
                                                fires, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        google_returns(client, 'g-new', 'brand-new@example.com')
        assert fires == [], (
            'a genuinely new OAuth signup fires at the END of onboarding; '
            'this branch must not add a second fire')

    def test_existing_user_login_is_not_adopted(self, client, google_returns,
                                                fires, monkeypatch):
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        d.create_user('returning@example.com', 'g-returning', 'Returning')

        google_returns(client, 'g-returning', 'returning@example.com')

        assert fires == [], (
            'a two-year customer signing in must not re-enter the '
            'first-digest pipeline')


# ------------------------------------------------------------ 2-5. the fire


class TestRouteFiresOnAdoption:
    def test_flag_on_fires_once_as_connect_attach(self, client,
                                                  google_returns, fires,
                                                  monkeypatch):
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        uid = _unclaimed(Database())

        google_returns(client, 'g-real', 'parent@example.com')

        assert fires == [(uid, 'connect_attach')], (
            'exactly one first-digest run, under the SAME source string the '
            'mailed link uses')

    def test_mid_onboarding_adoption_does_NOT_fire(self, client,
                                                   google_returns, fires,
                                                   monkeypatch):
        """The correction to this file's first draft, which asserted the
        opposite and was pinning a bug.

        `_fire_first_digest_async` guards on a MAILBOX, not on kids — there
        is no onboarding check inside it anywhere. is_connect_attach can
        afford to ignore onboarding state because the mailed link is only
        ever offered after kids and schedule are saved. Adoption has no such
        ordering: a parent who quit at the kids screen and came back through
        Google would fire a 30-day backfill with ZERO children on file. That
        scan matches against no kid names, finds almost nothing, and STILL
        completes status='success' — and that success row is exactly what
        lifts the quiet-start guard, so she'd be told "Quiet so far" over a
        real unread inbox once she finished setting up. The failure this
        branch exists to end, through a new door.
        """
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        _unclaimed(Database(), onboarding_complete=False)

        google_returns(client, 'g-real', 'parent@example.com')

        assert fires == [], (
            'a backfill with no kids on file is worse than no backfill: it '
            'writes the success row that later suppresses the quiet-start '
            'guard')

    def test_mid_onboarding_adoption_does_not_burn_the_claim(
            self, client, google_returns, monkeypatch):
        """The claim has to survive, or the /onboard/schedule fire that runs
        once her kids ARE on file would no-op and she'd get no backfill at
        all."""
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _unclaimed(d, onboarding_complete=False)

        google_returns(client, 'g-real', 'parent@example.com')

        assert d.claim_first_digest(uid) is True, (
            'the claim must still be available to the onboarding-completion '
            'fire')

    def test_it_fires_once_she_finishes_onboarding(self, client,
                                                   google_returns, fires,
                                                   monkeypatch):
        """Waiting costs her nothing. She signs in mid-onboarding (no fire),
        completes setup, and the next adopted-shape sign-in fires with her
        kids in place — as does /onboard/schedule's own call site."""
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        d = Database()
        uid = _unclaimed(d, onboarding_complete=False)

        google_returns(client, 'g-real', 'parent@example.com')
        assert fires == []

        # She comes back and finishes setup. The account is claimed now, so
        # re-drive the adopted shape directly at the route.
        d.update_user(uid, onboarding_complete=1)
        import web_server
        monkeypatch.setattr(
            web_server, 'handle_oauth_callback',
            lambda args: {'user_id': uid, 'email': 'parent@example.com',
                          'display_name': 'Parent', 'is_new_user': False,
                          'is_adopted': True, 'onboarding_complete': True})

        client.get('/auth/callback?code=abc&state=xyz')

        assert fires == [(uid, 'connect_attach')]

    def test_flag_off_fires_nothing(self, client, google_returns, fires,
                                    monkeypatch):
        from database import Database
        monkeypatch.delenv(FLAG, raising=False)
        _unclaimed(Database())

        resp = google_returns(client, 'g-real', 'parent@example.com')

        assert resp.status_code in (301, 302)
        assert fires == [], 'OFF must be byte-identical to today'

    @pytest.mark.parametrize('raw', ['0', 'false', 'no', 'off', ''])
    def test_offish_values_fire_nothing(self, client, google_returns, fires,
                                        monkeypatch, raw):
        from database import Database
        monkeypatch.setenv(FLAG, raw)
        _unclaimed(Database())
        google_returns(client, 'g-real', 'parent@example.com')
        assert fires == []

    def test_flag_off_still_adopts_the_account(self, client, google_returns,
                                               fires, monkeypatch):
        """The flag governs the FIRE only. Adoption itself — the thing that
        stops "Login failed" forever — is unconditional."""
        from database import Database
        monkeypatch.delenv(FLAG, raising=False)
        d = Database()
        uid = _unclaimed(d)

        google_returns(client, 'g-real', 'parent@example.com')

        assert d.get_user(uid)['google_id'] == 'g-real'

    def test_a_raising_fire_does_not_break_the_login(self, client,
                                                     google_returns,
                                                     monkeypatch):
        import web_server
        from database import Database
        monkeypatch.setenv(FLAG, '1')
        _unclaimed(Database())

        def _boom(uid, source='onboarding'):
            raise RuntimeError('backfill thread refused to start')

        monkeypatch.setattr(web_server, '_fire_first_digest_async', _boom)

        resp = google_returns(client, 'g-real', 'parent@example.com')

        assert resp.status_code in (301, 302)
        assert '/auth/login' not in (resp.headers.get('Location') or ''), (
            'a failed backfill fire must never turn a successful login into '
            '"Login failed"')


# -------------------------------------------------------------- 6. the flag


def test_flag_helper_is_read_at_call_time(monkeypatch):
    from web_server import _adopted_account_first_digest_fire_enabled as f
    monkeypatch.delenv(FLAG, raising=False)
    assert f() is False
    monkeypatch.setenv(FLAG, 'on')
    assert f() is True
    monkeypatch.setenv(FLAG, '0')
    assert f() is False


def test_flag_is_registered_for_admin_flags():
    """An unregistered flag is an unverifiable flag — the exact class
    /admin/flags exists to end."""
    from web_server import _KNOWN_FLAGS
    assert any(name == FLAG for name, _k, _c in _KNOWN_FLAGS)


def test_auth_reports_the_adoption_to_its_caller():
    """The route can only fire on a signal auth actually emits."""
    import inspect
    import auth
    src = inspect.getsource(auth.handle_oauth_callback)
    assert "'is_adopted'" in src
