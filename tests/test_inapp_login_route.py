"""/auth/login — the in-app-browser escape hatch, wired end to end.

Covers the three things that can go wrong in the route layer that the
pure-function tests can't see: the flag not actually gating, the OFF
render drifting from what shipped before, and the session state silently
not surviving the jump into Safari.
"""
import os
import re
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


def _card_text(body, cls):
    """Inner text of the escape card's `cls` paragraph, or '' when that
    paragraph did not render at all.

    Tests below assert on the ELEMENT and on what it does or doesn't
    reference, not on a sentence. Every line on this screen has been
    rewritten at least twice (the founder saw the live version on
    2026-08-01: "this is embarrassing"), so pinning exact copy here buys a
    failing suite on the next edit and protects nothing.
    """
    m = re.search(r'<p class="%s[^"]*"[^>]*>(.*?)</p>' % re.escape(cls),
                  body, re.S)
    return m.group(1).strip() if m else ''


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
    """iOS: the escape is the INSTRUCTIONS, and there is no button.

    The x-safari- button was tested dead on the founder's own iPhone (iOS
    26.5.2, Safari set as default, silent no-op). This pins that it is gone
    from the page, not just unstyled.
    """
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    r = _get(client, INSTAGRAM_IOS)
    body = r.get_data(as_text=True)
    assert r.status_code == 200
    assert MARKER_MARKUP in body
    # No dead button, by scheme and by element.
    assert 'x-safari-' not in body
    assert 'id="inapp-escape-btn"' not in body
    assert '>Open in external browser</a>' not in body
    # It says WHY, and it names the app she is actually looking at. A bare
    # instruction with no reason reads as a broken site; a reason naming
    # the wrong app reads worse. Asserted on the element and on the app
    # name, so a copy edit to the sentence doesn't fail here.
    reason = _card_text(body, 'inapp-escape-reason')
    assert reason
    assert 'Instagram' in reason
    # The Google button is hidden in Instagram/Facebook until she has
    # already typed kids. Email-link is the fallback for a first-time
    # Sign in with no kids on file.
    assert 'Continue with Google' not in body
    assert 'Email me a link instead' in body
    # The instructions carry Instagram's own menu wording, not Safari's.
    assert 'then Open in external browser.' in body
    assert 'Open in Safari' not in body


def test_ios_instructions_render_as_the_hero_not_muted_helper_text(
        client, monkeypatch):
    """The failure this guards: dropping the button but leaving the
    instructions styled as the 13px grey footnote they were when a button
    sat above them. They are the only path out of the webview now, so they
    render in the primary style, and the muted class must NOT be on them.
    """
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    monkeypatch.delenv('INAPP_SMS_HANDOFF_ENABLED', raising=False)
    body = _get(client, INSTAGRAM_IOS).get_data(as_text=True)
    assert 'id="inapp-escape-do"' in body
    assert 'class="inapp-escape-do"' in body
    # The fallback element is not what rendered.
    assert 'class="inapp-escape-help"' not in body
    # With no form above it, it is not the demoted second option either.
    assert 'inapp-escape-do has-form' not in body
    # The three-dots cue, drawn to look like the control she is hunting for.
    assert 'inapp-escape-dots' in body


def test_flag_on_instagram_android_gets_an_intent(client, monkeypatch):
    """UNCHANGED by the iOS button removal. intent:// is a real, documented
    Android feature and nothing suggests it is broken, so Android keeps the
    button as the primary affordance and the instructions as the quiet
    fallback under it."""
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    body = _get(client, INSTAGRAM_ANDROID).get_data(as_text=True)
    assert 'href="intent://' in body
    assert 'id="inapp-escape-btn"' in body
    # Label names no browser: the intent opens whatever her default is.
    assert 'Open in external browser' in body
    # Fallback styling, and NOT the hero styling iOS gets. Asserted on the
    # ELEMENT: both rules live in the stylesheet on every platform.
    assert 'class="inapp-escape-help"' in body
    assert 'id="inapp-escape-do"' not in body
    assert 'class="inapp-escape-do' not in body
    assert '<span class="inapp-escape-dots"' not in body
    assert 'then Open in browser.' in body


def test_preview_override_works_without_the_flag(client, monkeypatch):
    """The founder has to be able to see this on a desktop before real
    Instagram traffic proves it."""
    monkeypatch.delenv('INAPP_BROWSER_HANDOFF', raising=False)
    body = _get(client, REAL_SAFARI, '/auth/login?inapp=1').get_data(as_text=True)
    assert MARKER_MARKUP in body
    # iOS preview: instructions, no button, since the scheme is dead.
    assert 'x-safari-' not in body
    assert 'id="inapp-escape-do"' in body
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

    ANDROID, because that is where a button still exists. With no phone
    form there is no hero to demote it in favour of, so it keeps the
    filled-blue primary styling. The failure this guards is shipping a
    screen whose only action is a greyed-out fallback.
    """
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    monkeypatch.delenv('INAPP_SMS_HANDOFF_ENABLED', raising=False)
    body = _get(client, INSTAGRAM_ANDROID).get_data(as_text=True)
    assert MARKER_MARKUP in body
    # Primary: the base class, with no is-secondary demotion. (The rule
    # itself is always in the stylesheet, so this asserts on the element.)
    assert 'class="inapp-escape-btn"' in body
    assert 'class="inapp-escape-btn is-secondary"' not in body
    # No form, and therefore no "or open it here yourself" either: there is
    # nothing for it to be an alternative to.
    assert 'Text me the sign-in link' not in body
    assert 'Or open it here yourself.' not in body
    # Nothing on this screen may promise her a text, because there is no
    # form here to send one. (Whether the promise line renders at all is
    # the separate guard below; this is about what it can't point at.)
    assert 'text' not in _card_text(body, 'inapp-escape-promise').lower()
    # No Google button in-app until she already typed kids. Email-link instead.
    assert 'Continue with Google' not in body
    assert 'Email me a link instead' in body


def test_sms_flag_off_on_ios_makes_the_instructions_the_only_action(
        client, monkeypatch):
    """Same prod state, the other platform. On iOS there is no button and
    no form, so the instructions are the entire escape, and they must not
    render in the muted fallback style."""
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    monkeypatch.delenv('INAPP_SMS_HANDOFF_ENABLED', raising=False)
    body = _get(client, INSTAGRAM_IOS).get_data(as_text=True)
    assert MARKER_MARKUP in body
    assert 'class="inapp-escape-btn"' not in body
    assert 'id="inapp-escape-btn"' not in body
    assert 'class="inapp-escape-do"' in body
    assert 'class="inapp-escape-help"' not in body
    assert 'Text me the sign-in link' not in body
    assert 'Or open it here yourself.' not in body
    assert 'Continue with Google' not in body
    assert 'Email me a link instead' in body
    # ONE DIRECTIVE ON THE CARD, which is what the old `count('one tap')
    # == 1` assertion was reaching for. The screen the founder called
    # embarrassing had a reason line, a promise line and a three-sentence
    # instruction all re-explaining each other. With no button and no form,
    # the instructions are the only thing here that tells her what to do,
    # and nothing sits above them saying it a second time.
    assert _card_text(body, 'inapp-escape-do')
    assert _card_text(body, 'inapp-escape-promise') == ''


def test_the_promise_paragraph_is_absent_rather_than_empty(client, monkeypatch):
    """escape_promise returns '' when the phone form is down, and an empty
    <p> still carries its 16px bottom margin. Rendering it anyway leaves a
    gap between the reason and the instructions that reads as a rendering
    bug on a screen the founder already called embarrassing.

    ASSERTED ON THE ELEMENT, not on the stylesheet: the .inapp-escape-promise
    rule is in the <style> block on every platform whether or not the
    paragraph renders, so a substring check for the class name alone would
    pass on the broken version.
    """
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    monkeypatch.delenv('INAPP_SMS_HANDOFF_ENABLED', raising=False)
    body = _get(client, INSTAGRAM_IOS).get_data(as_text=True)
    assert MARKER_MARKUP in body
    assert '<p class="inapp-escape-promise"' not in body

    # Control, so this can't pass by the promise having been deleted
    # outright: with the form up there IS something to promise, and the
    # paragraph comes back carrying it.
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    body = _get(client, INSTAGRAM_IOS).get_data(as_text=True)
    assert '<p class="inapp-escape-promise"' in body
    assert _card_text(body, 'inapp-escape-promise')


@pytest.mark.parametrize('ua,path', [
    (None, '/auth/login?inapp=other'),
    (None, '/auth/login?inapp=ios'),
])
def test_no_button_platforms_with_the_form_up_have_no_orphan_or_line(
        client, monkeypatch, ua, path):
    """On an unrecognised platform AND on iOS, escape_url is None and no
    button renders, so "Or open it here yourself." would be pointing at
    nothing. The form still stands on its own, which is the case for it
    being the primary affordance."""
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    body = _get(client, ua or REAL_SAFARI, path).get_data(as_text=True)
    assert 'Text me the sign-in link' in body
    assert 'id="inapp-escape-btn"' not in body
    assert 'Or open it here yourself.' not in body
    # And the instructions step back behind the form rather than shouting
    # over it, since here they are the second option, not the only one.
    assert 'class="inapp-escape-do has-form"' in body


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
    # were the other things doing the pushing. Google is hidden in-app;
    # the email-link is the remaining CTA.
    assert 'Continue with Google' not in body
    assert body.index(MARKER_MARKUP) < body.index('Email me a link instead')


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
# 2026-09-02: the condition grew a SIGNUP_V2 clause (the in-app email hero
# replaces the banner unless the texted link is on). With inapp falsy the
# line still emits nothing, so the undo below is unchanged in effect.
INCLUDE_LINE = ('{% if inapp and (not v2_inapp or inapp.send_link) %}'
                '{% include "_inapp_escape.html" %}{% endif %}')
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
    # ANDROID from here down in this section: the carry logic is platform
    # independent, but iOS no longer renders a URL at all (no button), so
    # asserting on one there would pass vacuously or not at all.
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    body, _s, _h = _call_login(app, ua=INSTAGRAM_ANDROID, seed={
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
    body, _s, _h = _call_login(app, ua=INSTAGRAM_ANDROID, seed={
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
                                  headers={'User-Agent': INSTAGRAM_ANDROID,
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
    body, _s, _h = _call_login(app, ua=INSTAGRAM_ANDROID)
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
