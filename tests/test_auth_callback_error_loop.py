"""/auth/callback must break the silent-reauth loop on ANY Google error.

Reproduced live 2026-07-29: a returning visitor with the dn_authed cookie
set hit /auth/login, which fired a silent prompt=none re-auth. Google
answered with `error=immediate_failed&error_subtype=access_denied` -- its
GIS-library name for "silent auth couldn't complete", not one of the three
OAuth2-standard prompt=none codes (login_required / consent_required /
interaction_required) the callback originally enumerated.

That unenumerated error fell through into handle_oauth_callback, which
raises ValueError on any error param, caught by the generic except block,
which redirected back to /auth/login WITHOUT show_login='1'. auth_login()
saw the still-present dn_authed cookie and retried prompt=none -- Google
returned the same error -- infinite loop. Chrome eventually gave up with
ERR_TOO_MANY_REDIRECTS: a hard browser error page, not a DailyNest one.

The fix generalizes the check to ANY non-empty error value, not a fixed
list -- enumerating 'immediate_failed' would just swap one unhandled
string for the next Google error name nobody's seen yet.
"""
import pytest


def test_paused_reconnect_without_refresh_token_gets_force_consent_retry(
        client, monkeypatch):
    import auth
    import web_server
    monkeypatch.setattr(
        web_server, 'handle_oauth_callback',
        lambda args: (_ for _ in ()).throw(
            auth.ReconnectConsentRequired('fresh consent required')))

    resp = client.get('/auth/callback?code=accepted&state=x')

    assert resp.status_code == 302
    assert '/auth/login?' in resp.headers['Location']
    assert 'show_login=1' in resp.headers['Location']
    assert 'reconnect=1' in resp.headers['Location']

    retry = client.get(resp.headers['Location'])
    assert retry.status_code == 200
    assert b'approve Gmail access on Google' in retry.data
    assert b'/auth/google?force_consent=1' in retry.data


def test_reconnect_retry_ignores_stale_signup_kids_shelf(client):
    with client.session_transaction() as session:
        session['pending_kids'] = [{'id': 'old', 'name': 'Mia'}]

    retry = client.get('/auth/login?show_login=1&reconnect=1')

    assert retry.status_code == 200
    assert b'Reconnect Gmail' in retry.data
    assert b'/auth/google?force_consent=1' in retry.data
    assert b'/onboard/connect' not in retry.data


class TestAnyErrorBreaksTheLoop:
    def test_known_error_still_redirects_with_show_login(self, client):
        # The three originally-enumerated codes must keep working.
        for code in ('login_required', 'consent_required', 'interaction_required'):
            resp = client.get(f'/auth/callback?error={code}&state=x')
            assert resp.status_code == 302
            assert '/auth/login' in resp.headers['Location']
            assert 'show_login=1' in resp.headers['Location']

    def test_immediate_failed_also_redirects_with_show_login(self, client):
        # The exact error string Google returned live, that the old fixed
        # list didn't recognize.
        resp = client.get(
            '/auth/callback?error=immediate_failed&error_subtype=access_denied&state=x')
        assert resp.status_code == 302
        assert '/auth/login' in resp.headers['Location']
        assert 'show_login=1' in resp.headers['Location']

    def test_any_unrecognized_google_error_string_also_breaks_the_loop(self, client):
        # Forward-looking: whatever Google calls the NEXT error we haven't
        # seen yet must not fall through to the generic exception handler.
        resp = client.get('/auth/callback?error=some_future_google_error&state=x')
        assert resp.status_code == 302
        assert '/auth/login' in resp.headers['Location']
        assert 'show_login=1' in resp.headers['Location']

    def test_case_insensitive(self, client):
        resp = client.get('/auth/callback?error=IMMEDIATE_FAILED&state=x')
        assert resp.status_code == 302
        assert 'show_login=1' in resp.headers['Location']

    def test_no_error_param_does_not_short_circuit(self, client):
        # No error at all (e.g. a bare/garbage callback with no code) must
        # NOT be caught by this check -- it should proceed into the normal
        # handle_oauth_callback path (which will itself fail without a
        # valid code, but via the ORIGINAL exception path, not this guard).
        resp = client.get('/auth/callback?state=x')
        assert resp.status_code == 302
        assert '/auth/login' in resp.headers['Location']
        # Reached via the generic except-block redirect (no code present),
        # which does NOT set show_login -- confirms this test exercises a
        # different path than the error-param short-circuit above.
        assert 'show_login=1' not in resp.headers['Location']


class TestShowLoginActuallyStopsTheRetry:
    """The other half of the loop: auth_login() must honor show_login=1 and
    NOT fire another prompt=none attempt even when the dn_authed cookie is
    still present."""

    def test_show_login_skips_silent_retry_even_with_dn_authed_cookie(self, client):
        client.set_cookie('dn_authed', '1', domain='localhost')
        resp = client.get('/auth/login?show_login=1')
        assert resp.status_code == 200
        assert b'accounts.google.com' not in resp.data

    def test_without_show_login_the_silent_retry_still_fires(self, client):
        # Confirms the test above is actually exercising the guard, not a
        # fixture default -- without show_login=1 the cookie DOES trigger
        # the prompt=none redirect (this is the intended, non-buggy
        # behavior for a fresh page load with a valid remember cookie).
        client.set_cookie('dn_authed', '1', domain='localhost')
        resp = client.get('/auth/login')
        assert resp.status_code == 302
        assert 'prompt=none' in resp.headers['Location']
