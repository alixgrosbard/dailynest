"""/auth/login — the in-app-browser escape hatch, wired end to end.

Covers the three things that can go wrong in the route layer that the
pure-function tests can't see: the flag not actually gating, the OFF
render drifting from what shipped before, and the session state silently
not surviving the jump into Safari.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

INSTAGRAM_IOS = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5_1 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
    "Instagram 334.0.0.32.98 (iPhone14,3; iOS 17_5_1; en_US)"
)
INSTAGRAM_ANDROID = (
    "Mozilla/5.0 (Linux; Android 13; SM-S918B; wv) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Version/4.0 Chrome/119.0.6045.163 Mobile "
    "Safari/537.36 Instagram 309.1.0.41.113 Android"
)
REAL_SAFARI = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 "
    "Safari/604.1"
)

MARKER_MARKUP = 'class="inapp-escape"'


def _get(client, ua=REAL_SAFARI, path='/auth/login'):
    return client.get(path, headers={'User-Agent': ua})


def _call_login(app, path='/auth/login', ua=REAL_SAFARI, seed=None):
    """Drive /auth/login through a request context instead of the test
    client, and hand back (body, session-after).

    Pre-existing test-env gotcha (see TestOnboardChildrenContinue in
    test_web.py): SESSION_COOKIE_SECURE=True + SESSION_COOKIE_DOMAIN=
    '.dailynest.io' mean the test client's session cookie never reaches
    the server on http://localhost, so anything that asserts on session
    state has to bypass the cookie round-trip.
    """
    from flask import session
    from web_server import auth_login
    with app.test_request_context(path, headers={'User-Agent': ua}):
        for k, v in (seed or {}).items():
            session[k] = v
        rv = auth_login()
        body = rv if isinstance(rv, str) else rv.get_data(as_text=True)
        headers = {} if isinstance(rv, str) else dict(rv.headers)
        return body, dict(session), headers


# ------------------------------------------------------------ gating

def test_flag_off_inapp_ua_gets_nothing(client, monkeypatch):
    monkeypatch.delenv('INAPP_BROWSER_HANDOFF', raising=False)
    body = _get(client, INSTAGRAM_IOS).get_data(as_text=True)
    assert MARKER_MARKUP not in body
    assert 'x-safari-' not in body
    assert 'google-btn-quiet' not in body


def test_flag_on_real_safari_gets_nothing(client, monkeypatch):
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    body = _get(client, REAL_SAFARI).get_data(as_text=True)
    assert MARKER_MARKUP not in body


def test_flag_on_instagram_ios_gets_the_escape(client, monkeypatch):
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    r = _get(client, INSTAGRAM_IOS)
    body = r.get_data(as_text=True)
    assert r.status_code == 200
    assert MARKER_MARKUP in body
    assert 'href="x-safari-https://' in body
    # The LABEL names no browser: x-safari- silently no-ops when Safari
    # isn't her default, which is the founder's own phone. The
    # instructions below it still say Safari, and should.
    assert '>Open in external browser</a>' in body
    # It says WHY. A bare label with no reason reads as a broken site.
    # (Jinja escapes the apostrophes; the browser renders them back.)
    assert "Instagram&#39;s browser can&#39;t see your saved Google password." in body
    # The Google button survives, de-emphasised, never removed.
    assert 'google-btn google-btn-quiet' in body
    assert 'Continue with Google' in body
    # Instructions render alongside the button, not instead of it.
    assert 'then Open in Safari.' in body


def test_flag_on_instagram_android_gets_an_intent(client, monkeypatch):
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    body = _get(client, INSTAGRAM_ANDROID).get_data(as_text=True)
    assert 'href="intent://' in body
    # Same generic label as iOS. The intent opens whatever her default
    # browser is, so naming one would be a guess.
    assert 'Open in external browser' in body
    assert 'then Open in browser.' in body


def test_preview_override_works_without_the_flag(client, monkeypatch):
    """The founder has to be able to see this on a desktop before real
    Instagram traffic proves it."""
    monkeypatch.delenv('INAPP_BROWSER_HANDOFF', raising=False)
    body = _get(client, REAL_SAFARI, '/auth/login?inapp=1').get_data(as_text=True)
    assert MARKER_MARKUP in body
    assert 'x-safari-' in body
    body = _get(client, REAL_SAFARI,
                '/auth/login?inapp=android').get_data(as_text=True)
    assert 'intent://' in body


def test_unknown_platform_renders_instructions_but_no_dead_button(client):
    body = _get(client, REAL_SAFARI,
                '/auth/login?inapp=other').get_data(as_text=True)
    assert MARKER_MARKUP in body
    assert 'id="inapp-escape-btn"' not in body
    assert 'paste it into Safari or Chrome' in body


# ------------------------------------------------------ the two screens
# The banner has two legitimate shapes, because the phone form has its own
# flag. Both have to look deliberate, so both are pinned.

def test_sms_flag_off_leaves_the_browser_button_primary(client, monkeypatch):
    """TONIGHT'S ACTUAL PROD STATE: INAPP_BROWSER_HANDOFF on,
    INAPP_SMS_HANDOFF_ENABLED off pending a carrier filing.

    With no phone form there is no hero to demote the button in favour of,
    so it keeps the filled-blue primary styling. The failure this guards is
    shipping a screen whose only action is a greyed-out fallback.
    """
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    monkeypatch.delenv('INAPP_SMS_HANDOFF_ENABLED', raising=False)
    body = _get(client, INSTAGRAM_IOS).get_data(as_text=True)
    assert MARKER_MARKUP in body
    # Primary: the base class, with no is-secondary demotion. (The rule
    # itself is always in the stylesheet, so this asserts on the element.)
    assert 'class="inapp-escape-btn"' in body
    assert 'class="inapp-escape-btn is-secondary"' not in body
    # No form, and therefore no "or open it here yourself" either: there is
    # nothing for it to be an alternative to.
    assert 'Text me the sign-in link' not in body
    assert 'Or open it here yourself.' not in body
    # The promise points at the button, since that is what is on screen.
    assert 'Open this in your regular browser' in body
    # Google still there, still quiet.
    assert 'google-btn google-btn-quiet' in body
    assert 'Continue with Google' in body


def test_unknown_platform_with_the_form_up_has_no_orphan_or_line(
        client, monkeypatch):
    """On an unrecognised platform escape_url is None and no button
    renders, so "Or open it here yourself." would be pointing at nothing.
    The form still stands on its own, which is the case for it being the
    primary affordance."""
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    body = _get(client, REAL_SAFARI,
                '/auth/login?inapp=other').get_data(as_text=True)
    assert 'Text me the sign-in link' in body
    assert 'id="inapp-escape-btn"' not in body
    assert 'Or open it here yourself.' not in body


# ------------------------------------------------------- above the fold

@pytest.mark.parametrize('path,headline', [
    ('/auth/login?inapp=1', 'Connect your Gmail to get started'),
    ('/auth/login?inapp=1&hz=1', 'Welcome back'),
])
def test_escape_renders_before_the_headline(client, path, headline):
    """Founder on a real phone, 2026-07-31: the banner was below the fold.

    Asserting presence would have passed on the broken version too, so
    this asserts ORDER: the reason she needs to leave Instagram has to be
    the first thing in the card, above the headline and the permissions
    copy that used to push it down.
    """
    body = _get(client, REAL_SAFARI, path).get_data(as_text=True)
    assert headline in body
    assert MARKER_MARKUP in body
    assert body.index(MARKER_MARKUP) < body.index(headline)
    # And above the permissions paragraph / privacy note too, since those
    # were the other things doing the pushing.
    assert body.index(MARKER_MARKUP) < body.index('Continue with Google')


# --------------------------------------- the retired compose-sheet escape

@pytest.mark.parametrize('ua,path', [
    (INSTAGRAM_IOS, '/auth/login'),
    (INSTAGRAM_ANDROID, '/auth/login'),
    (REAL_SAFARI, '/auth/login?inapp=other'),
])
def test_no_compose_sheet_escape_renders_on_any_platform(client, monkeypatch,
                                                         ua, path):
    """Founder, 2026-07-31: three options on this screen, not four.

    The client-side `sms:` compose sheet (she texts HERSELF the link) was
    the fourth. It is gone from the render on every platform, including
    the two where it used to work. inapp_browser.sms_compose_url still
    exists and is still unit-tested; nothing calls it.
    """
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    body = _get(client, ua, path).get_data(as_text=True)
    assert MARKER_MARKUP in body
    assert 'sms:' not in body
    assert 'id="inapp-sms-btn"' not in body
    assert 'inapp-escape-sms' not in body
    assert 'Text myself the link instead' not in body


# ------------------------------------------------- OFF is byte-identical

LOGIN_HTML = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    'templates', 'login.html')

# The two constructs the handoff added to login.html. Both were placed so
# that the false branch emits exactly what was there before: the include
# sits alone on what used to be a blank line (so it emits just that line's
# newline), and the class suffix sits inside an existing attribute.
#
# 2026-07-31: the include count dropped 2 -> 1 when the banner moved above
# the {% if is_returning %} split, where one site covers both branches.
INCLUDE_LINE = '{% if inapp %}{% include "_inapp_escape.html" %}{% endif %}'
QUIET_CLASS = '{% if inapp %} google-btn-quiet{% endif %}'


def _login_src_without_the_handoff():
    """Mechanically undo the handoff's edits to login.html.

    Deliberately NOT a frozen golden copy or a `git show HEAD` diff: both
    go stale the moment login.html is legitimately edited for some other
    reason, and a byte-identity guard that silently starts skipping is
    worse than none. This stays true for as long as the two constructs
    below are the only thing the handoff added.
    """
    src = open(LOGIN_HTML).read()
    assert src.count(INCLUDE_LINE) == 1, 'handoff include moved or changed'
    assert src.count(QUIET_CLASS) == 2, 'handoff class hook moved or changed'
    return src.replace(INCLUDE_LINE + '\n', '\n').replace(QUIET_CLASS, '')


@pytest.mark.parametrize('is_returning', [False, True])
def test_flag_off_render_is_byte_identical(app, is_returning):
    """The promise is that OFF changes nothing, whitespace included."""
    src = open(LOGIN_HTML).read()
    baseline_src = _login_src_without_the_handoff()
    with app.test_request_context('/auth/login'):
        rendered = app.jinja_env.from_string(src).render(
            is_returning=is_returning)
        baseline = app.jinja_env.from_string(baseline_src).render(
            is_returning=is_returning)
    assert rendered == baseline


# --------------------------------------------- session carry-across

def test_escape_url_carries_the_pre_auth_session(app, monkeypatch):
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    body, _s, _h = _call_login(app, ua=INSTAGRAM_IOS, seed={
        'signup_cohort': 'demo_funnel',
        'utm_source': 'meta',
        'utm_campaign': 'sept-mom-01',
        'landing_path': '/back-to-school',
    })
    assert 'hc=demo_funnel' in body
    assert 'us=meta' in body
    assert 'ug=sept-mom-01' in body
    # url_for leaves '/' unescaped in query values; accept either form.
    assert ('hl=%2Fback-to-school' in body or 'hl=/back-to-school' in body)
    assert 'hg=Instagram' in body
    assert 'dnh=1' in body


def test_escape_url_never_carries_an_email_address(app, monkeypatch):
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    body, _s, _h = _call_login(app, ua=INSTAGRAM_IOS, seed={
        'oauth_login_hint': 'mom@example.com',
        'demo_funnel_email': 'mom@example.com',
        'fb_events': ['Lead'],
    })
    assert 'mom%40example.com' not in body
    assert 'mom@example.com' not in body


def test_arrival_rehydrates_the_session(app):
    """She's in Safari now. The webview's cookie jar is gone."""
    _body, s, _h = _call_login(
        app, '/auth/login?dnh=1&hg=Instagram&hc=demo_funnel&us=meta'
             '&ug=sept-mom-01&hp=monthly&hb=2')
    assert s['signup_cohort'] == 'demo_funnel'
    assert s['utm_source'] == 'meta'
    assert s['utm_campaign'] == 'sept-mom-01'
    assert s['signup_plan'] == 'monthly'
    assert s['demo_funnel_conversion_briefing'] == 2
    assert s['inapp_handoff'] == 'Instagram'


def test_arrival_does_not_show_the_escape_again(client, monkeypatch):
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    body = client.get('/auth/login?dnh=1&hg=Instagram',
                      headers={'User-Agent': REAL_SAFARI}).get_data(as_text=True)
    assert MARKER_MARKUP not in body


def test_arrival_keeps_the_returning_user_copy(client):
    """dn_authed and the remember cookie are in the webview's jar. Without
    the carried hint a six-month customer gets the first-time pitch."""
    first_time = client.get('/auth/login?dnh=1&hg=Instagram',
                            headers={'User-Agent': REAL_SAFARI})
    assert 'Connect your Gmail to get started' in first_time.get_data(as_text=True)
    returning = client.get('/auth/login?dnh=1&hg=Instagram&hz=1',
                           headers={'User-Agent': REAL_SAFARI})
    body = returning.get_data(as_text=True)
    assert 'Welcome back' in body
    assert 'Connect your Gmail to get started' not in body


def test_arrival_rejects_a_forged_plan(app):
    _b, s, _h = _call_login(app, '/auth/login?dnh=1&hp=enterprise&hd=weekly')
    assert 'signup_plan' not in s
    assert 'signup_cadence' not in s


def test_arrival_does_not_overwrite_a_logged_in_users_attribution(app):
    _b, s, _h = _call_login(
        app, '/auth/login?dnh=1&us=meta&hc=demo_funnel',
        seed={'user_id': 'user-existing', 'utm_source': 'organic'})
    assert s['utm_source'] == 'organic'
    assert 'signup_cohort' not in s


def test_referral_rides_as_a_signed_code_not_a_raw_id(app, monkeypatch):
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    monkeypatch.setenv('REFERRAL_FLOW_ENABLED', '1')
    import referral_codes
    from flask import session
    from web_server import auth_login
    referrer_id = 'user-referrer-1234'
    code = referral_codes.referral_code_for(referrer_id)
    with app.test_request_context('/auth/login',
                                  headers={'User-Agent': INSTAGRAM_IOS,
                                           'Cookie': f'dn_ref={referrer_id}'}):
        rv = auth_login()
        body = rv if isinstance(rv, str) else rv.get_data(as_text=True)
    # The raw user_id must never appear in a URL: it would be a forgeable
    # referral-credit grant. Only the HMAC-signed code travels.
    assert f'hk={code}' in body
    assert referrer_id not in body


def test_arrival_reissues_the_referral_cookie_from_a_valid_code(app, monkeypatch):
    monkeypatch.setenv('REFERRAL_FLOW_ENABLED', '1')
    import referral_codes
    from database import Database
    db = Database()
    referrer_id = db.create_user(email='ref@example.com', google_id='g-ref',
                                 display_name='Ref')
    code = referral_codes.referral_code_for(referrer_id)
    _b, _s, headers = _call_login(app, f'/auth/login?dnh=1&hg=Instagram&hk={code}')
    assert f'dn_ref={referrer_id}' in headers.get('Set-Cookie', '')


def test_forged_referral_code_grants_nothing(app, monkeypatch):
    monkeypatch.setenv('REFERRAL_FLOW_ENABLED', '1')
    _b, _s, headers = _call_login(
        app, '/auth/login?dnh=1&hk=not-a-real-signed-code')
    assert 'dn_ref=' not in headers.get('Set-Cookie', '')


def test_referral_not_carried_while_the_referral_flow_is_dark(app, monkeypatch):
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    monkeypatch.delenv('REFERRAL_FLOW_ENABLED', raising=False)
    body, _s, _h = _call_login(app, ua=INSTAGRAM_IOS)
    assert 'hk=' not in body


# ------------------------------------------------------ instrumentation

def test_beacon_endpoint_accepts_the_tap(client):
    r = client.post('/auth/inapp-event',
                    data={'e': 'escape_tap', 'app': 'Instagram',
                          'platform': 'ios'})
    assert r.status_code == 204


def test_beacon_endpoint_ignores_anything_else(client):
    assert client.post('/auth/inapp-event',
                       data={'e': 'whatever'}).status_code == 204


def test_beacon_endpoint_no_longer_logs_a_sms_tap(client, capsys):
    """Retired with the compose-sheet escape that emitted it. A stale page
    still in a webview can post it, so this must stay a quiet 204 rather
    than an error, but it does not go in the log."""
    r = client.post('/auth/inapp-event',
                    data={'e': 'sms_tap', 'app': 'Instagram',
                          'platform': 'ios'})
    assert r.status_code == 204
    assert 'sms_tap' not in capsys.readouterr().out


def test_arrival_logs_a_handoff_arrival(client, capsys):
    client.get('/auth/login?dnh=1&hg=Instagram&hc=demo_funnel',
               headers={'User-Agent': REAL_SAFARI})
    out = capsys.readouterr().out
    assert '[inapp] handoff_arrival app=Instagram' in out
    assert 'signup_cohort' in out


def test_inapp_arrival_is_logged(client, monkeypatch, capsys):
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    _get(client, INSTAGRAM_IOS)
    assert '[inapp] arrival app=Instagram platform=ios' in capsys.readouterr().out


def test_flag_registered_so_admin_flags_can_report_it(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.delenv('INAPP_BROWSER_HANDOFF', raising=False)
    d = client.get('/admin/flags?key=test-admin-key-only').get_json()
    assert d['flags']['INAPP_BROWSER_HANDOFF'] == {
        'set': False, 'on': False, 'effective': False, 'default': 'off'}
