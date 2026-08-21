"""/auth/inapp-send-link — the escape that texts her the link from our number.

This is the first endpoint in the product that can send a real SMS to a
number a stranger typed, unauthenticated, on our bill. So most of what is
below is about the refusals rather than the happy path: the flag, the two
independent rate limits, the global backstop, the opt-out guard, and the
promise that nothing about her number is written down.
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

FORM_MARKUP = 'id="inapp-phone-form"'


def inapp_browser_failed_message():
    import inapp_browser
    return inapp_browser.SMS_HANDOFF_FAILED


@pytest.fixture(autouse=True)
def _clean_limits():
    import inapp_browser
    inapp_browser.reset_sms_rate_limits()
    inapp_browser.reset_sms_tokens()
    yield
    inapp_browser.reset_sms_rate_limits()
    inapp_browser.reset_sms_tokens()


@pytest.fixture
def sends(monkeypatch):
    """Capture send_sms calls at the route's import site. Returns the list
    of kwargs; every call reports success."""
    import sms_service
    calls = []

    def _fake(**kwargs):
        calls.append(kwargs)
        return {'sent': True, 'message_sid': 'SM-fake'}

    monkeypatch.setattr(sms_service, 'send_sms', _fake)
    return calls


def _post(client, phone, ip='203.0.113.9', ua=INSTAGRAM_IOS):
    return client.post('/auth/inapp-send-link', json={'phone': phone},
                       environ_base={'REMOTE_ADDR': ip},
                       headers={'User-Agent': ua})


# ------------------------------------------------------------- the flag

def test_flag_off_form_does_not_render(client, monkeypatch):
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    monkeypatch.delenv('INAPP_SMS_HANDOFF_ENABLED', raising=False)
    body = client.get('/auth/login',
                      headers={'User-Agent': INSTAGRAM_IOS}).get_data(as_text=True)
    # The banner is up (the other two escapes are already live) but the
    # only affordance that can text a stranger is absent.
    assert 'class="inapp-escape"' in body
    assert FORM_MARKUP not in body
    assert 'inapp-send-link' not in body


def test_flag_off_route_refuses_and_sends_nothing(client, monkeypatch, sends):
    monkeypatch.delenv('INAPP_SMS_HANDOFF_ENABLED', raising=False)
    r = _post(client, '2053907434')
    assert r.status_code == 404
    assert sends == []


def test_flag_on_form_renders_with_its_copy(client, monkeypatch):
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    body = client.get('/auth/login',
                      headers={'User-Agent': INSTAGRAM_IOS}).get_data(as_text=True)
    assert FORM_MARKUP in body
    assert 'Text me the sign-in link' in body
    assert 'placeholder="Your phone number"' in body
    assert 'Text it to me' in body
    # It has to be obvious this leaves the device, unlike the other two.
    assert "We&#39;ll send one text with your sign-in link." in body
    assert "won&#39;t save your number" in body


def test_three_options_render_in_order_and_nothing_else(client, monkeypatch):
    """Founder, verbatim, 2026-07-31: "We should have visible these
    options: Open in external browser / Continue with Google / Text me
    Sign up Link."

    ORDER FLIPPED LATER THE SAME DAY. The texted link is the only escape
    that reliably works (a link tapped in Messages opens her real default
    browser; x-safari- no-ops when Safari isn't it), so the form is now
    FIRST and the browser button follows as the fallback. This test asserted
    the old order and had to be rewritten, which is the point of asserting
    order rather than presence: presence passed on both.

    Reading down the screen: why she's stuck, the phone form, "or open it
    here yourself" plus the browser button, then the email-link (Google
    in this webview loops back to /start, so that button is hidden).

    ANDROID, because 2026-07-31 (later still) removed the browser button on
    iOS entirely: the founder proved the x-safari- scheme dead on her own
    handset. The iOS shape is pinned separately below.
    """
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    body = client.get('/auth/login',
                      headers={'User-Agent': INSTAGRAM_ANDROID}).get_data(as_text=True)

    # The reason is located by its ELEMENT, not by its sentence: the copy
    # was rewritten on 2026-08-01 and this test is about the ORDER things
    # appear in, which survives any rewrite of the line itself.
    reason = 'class="inapp-escape-reason"'
    form = 'Text me the sign-in link'
    or_line = 'Or open it here yourself.'
    button = '>Open in external browser</a>'
    email_link = 'Email me a link instead'
    for marker in (reason, form, or_line, button, email_link):
        assert marker in body, marker
    assert (body.index(reason) < body.index(form) < body.index(or_line)
            < body.index(button) < body.index(email_link))
    assert 'Continue with Google' not in body

    # The fourth option, the client-side compose sheet, is gone.
    assert 'sms:' not in body
    assert 'Text myself the link instead' not in body


def test_ios_with_the_form_up_is_the_form_then_the_instructions(
        client, monkeypatch):
    """The iOS shape of the same screen. There is no browser button on iOS
    (escape_url returns None; the scheme was tested dead on the founder's
    iPhone), so the order is: why she's stuck, the phone form, the
    instructions that drive Instagram's own menu, then the email-link.
    Google in this webview loops back to /start, so that button is hidden.

    The connective "Or open it here yourself." must NOT render: it only
    makes sense when a button follows it, and pointing at nothing is the
    exact failure the removal was meant to end.
    """
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    body = client.get('/auth/login',
                      headers={'User-Agent': INSTAGRAM_IOS}).get_data(as_text=True)

    # Located by element, same reasoning as the Android order test above.
    reason = 'class="inapp-escape-reason"'
    form = 'Text me the sign-in link'
    steps = 'then Open in external browser.'
    email_link = 'Email me a link instead'
    for marker in (reason, form, steps, email_link):
        assert marker in body, marker
    assert body.index(reason) < body.index(form) < body.index(steps) \
        < body.index(email_link)

    assert 'Continue with Google' not in body

    assert 'Or open it here yourself.' not in body
    assert 'id="inapp-escape-btn"' not in body
    assert 'x-safari-' not in body
    # Form is the hero, so the instructions take the demoted slot rather
    # than shouting over it. Still not the 13px muted footnote class.
    assert 'class="inapp-escape-do has-form"' in body
    assert 'class="inapp-escape-help"' not in body


def test_with_the_form_up_the_form_is_the_hero_and_the_button_is_not(
        client, monkeypatch):
    """Emphasis, not just order. The phone form's send button keeps the
    filled-blue primary treatment; the browser link drops to the outline
    `is-secondary` variant. Android, since that is where a button exists."""
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    body = client.get('/auth/login',
                      headers={'User-Agent': INSTAGRAM_ANDROID}).get_data(as_text=True)
    assert 'class="inapp-escape-btn is-secondary"' in body
    assert 'class="inapp-escape-btn"' not in body
    # The promise line points at the text, because the text is the path.
    assert "We&#39;ll text you a link" in body
    assert 'Open this in your regular browser' not in body


def test_flag_registered_so_admin_flags_can_report_it(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.delenv('INAPP_SMS_HANDOFF_ENABLED', raising=False)
    d = client.get('/admin/flags?key=test-admin-key-only').get_json()
    assert d['flags']['INAPP_SMS_HANDOFF_ENABLED'] == {
        'set': False, 'on': False, 'effective': False, 'default': 'off'}


# ------------------------------------------------------- number handling

@pytest.mark.parametrize('raw', [
    '2053907434', '205-390-7434', '(205) 390-7434', '+12053907434',
    ' 205.390.7434 ', '12053907434',
])
def test_common_us_formats_are_accepted(client, monkeypatch, sends, raw):
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    r = _post(client, raw)
    assert r.status_code == 200, raw
    assert r.get_json()['message'] == 'Sent. Check your texts.'
    assert sends[-1]['to'] == '+12053907434'


@pytest.mark.parametrize('raw', [
    '', '   ', 'not a phone', '555', '20539074341234567', 'DROP TABLE users',
    '<script>alert(1)</script>',
])
def test_garbage_is_refused_before_twilio(client, monkeypatch, sends, raw):
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    r = _post(client, raw)
    assert r.status_code == 400, raw
    d = r.get_json()
    assert d['reason'] == 'bad_number'
    assert d['message'] == "That doesn't look like a US number. Try again?"
    assert sends == []


# International numbers. normalize_us_phone deliberately PRESERVES an
# explicit non-US country code that parses as E.164, because other callers
# want that latitude — so a US-only check has to live in the route. The
# first version of this file had exactly one international case and it had
# a stray 'x' in it, so it was rejected for the typo and passed for the
# wrong reason (review, 2026-07-31, drove all five of these to Twilio).
@pytest.mark.parametrize('raw', [
    '+442079460000',     # UK
    '+8613800138000',    # China
    '+639171234567',     # Philippines, a standard SMS-pumping destination
    '+881612345678',     # global satellite
    '+263771234567',     # Zimbabwe
    '+35315671234',      # Ireland
])
def test_international_numbers_never_reach_twilio(client, monkeypatch, sends, raw):
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    r = _post(client, raw)
    assert r.status_code == 400, raw
    assert r.get_json()['reason'] == 'bad_number'
    assert sends == [], raw


def test_the_international_guard_is_not_just_normalize_us_phone(monkeypatch):
    """Pins WHY the route needs its own check: the shared helper hands
    these back intact. If this ever starts returning '', the helper's
    contract changed and the route's guard needs re-reading, not deleting."""
    import sms_service
    assert sms_service.normalize_us_phone('+442079460000') == '+442079460000'
    assert sms_service.normalize_us_phone('+639171234567') == '+639171234567'


def test_us_numbers_still_pass_the_plus_one_guard(client, monkeypatch, sends):
    """The guard is +1 AND exactly 12 chars, so it can't be widened by a
    longer national number that happens to start +1."""
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    assert _post(client, '+12053907434').status_code == 200
    assert sends[-1]['to'] == '+12053907434'
    assert _post(client, '+120539074349', ip='198.51.100.4').status_code == 400
    assert len(sends) == 1


def test_a_bad_number_does_not_burn_a_rate_limit_slot(client, monkeypatch, sends):
    """Typos are the common case. Five fat-fingered attempts must not lock
    her out of the one that would have worked."""
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    for _ in range(8):
        assert _post(client, '555').status_code == 400
    assert _post(client, '2053907434').status_code == 200


# ------------------------------------------------------- what we send

def test_body_carries_the_real_handoff_url(client, monkeypatch, sends):
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    assert _post(client, '2053907434').status_code == 200
    body = sends[-1]['body']
    assert 'https://localhost/auth/login?' in body
    assert 'dnh=1' in body          # the arrival marker that rehydrates
    assert '&ht=' in body           # the opaque id the attribution hides behind
    assert body.startswith('DailyNest: tap this to finish signing in')
    assert 'Reply STOP to opt out.' in body


def test_send_is_forced_past_quiet_hours_and_gets_a_db(client, monkeypatch, sends):
    """She is staring at the form waiting for it. Quiet hours are for
    scheduled nudges, not for something she asked for ten seconds ago.
    The db handle is not optional: it's what makes the opt-out check run."""
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    _post(client, '2053907434')
    assert sends[-1]['force'] is True
    assert sends[-1]['db'] is not None
    # Short timeout: one gunicorn sync worker, so this call is site-wide
    # downtime while it runs.
    assert sends[-1]['timeout'] <= 10


# The attribution round trip now lives in
# test_attribution_survives_the_round_trip below: it is no longer visible
# in the body, so asserting on the body would test the wrong surface.


# ------------------------------------------- the SMS body is read prose

PHISH = 'YOUR ACCOUNT IS LOCKED: CALL 855-555-0142 NOW TO VERIFY'
PHISH_PATH = '/YOUR-ACCOUNT-IS-LOCKED-CALL-855-555-0142-NOW-TO-VERIFY'


def _send_with_session(app, seed, phone='2053907434'):
    """Drive the route with an attacker-primed session and hand back the
    body we would have texted."""
    from flask import session
    from web_server import inapp_send_link
    with app.test_request_context(
            '/auth/inapp-send-link', method='POST', json={'phone': phone},
            headers={'User-Agent': INSTAGRAM_IOS}):
        for k, v in seed.items():
            session[k] = v
        inapp_send_link()


def _texted_url(sends):
    return sends[-1]['body'].split('Reply STOP to opt out. ')[1]


def test_the_texted_link_carries_nothing_but_a_token(app, monkeypatch, sends):
    """The whole answer. Not a narrowed param set, not a sanitized one:
    the query string is `dnh=1&ht=<token>` and there is nowhere for a
    sender-chosen value to appear in a message sent to someone else."""
    import inapp_browser
    from urllib.parse import urlsplit, parse_qs
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    _send_with_session(app, {
        'referer_url': PHISH,
        'utm_campaign': 'Chase-Bank-Security',
        'landing_path': PHISH_PATH,
        'utm_source': 'meta',
    })
    q = parse_qs(urlsplit(_texted_url(sends)).query)
    assert sorted(q) == ['dnh', inapp_browser.SMS_TOKEN_PARAM]
    body = sends[-1]['body']
    for trace in ('LOCKED', '855', 'Chase', 'meta', 'hr=', 'ug=', 'hl='):
        assert trace not in body, trace


def test_the_reviewers_attack_end_to_end(client, monkeypatch, sends):
    """ROUND 2's PROOF, verbatim, over real HTTP with no session poking.

    The attacker primes their OWN session with one GET (rehydrate() writes
    landing_path straight from the query string, and _inapp_arrival reaches
    it on any dnh=1 request with no flag required), then POSTs a stranger's
    number. This used to text that string to the stranger.
    """
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    r = client.get('/auth/login?dnh=1&hl=' + PHISH_PATH,
                   headers={'User-Agent': INSTAGRAM_IOS})
    assert r.status_code == 200
    assert _post(client, '2053907434').status_code == 200
    body = sends[-1]['body']
    assert PHISH_PATH not in body
    assert 'LOCKED' not in body
    assert '855' not in body
    assert 'VERIFY' not in body


@pytest.mark.parametrize('key,param', [
    ('referer_url', 'hr'), ('utm_campaign', 'ug'), ('utm_content', 'ut'),
    ('utm_source', 'us'), ('utm_medium', 'um'), ('landing_path', 'hl'),
    ('signup_cohort', 'hc'), ('referrer_id', 'hi'),
])
def test_no_carried_key_can_reach_the_body_by_any_route(
        client, monkeypatch, sends, key, param):
    """The round-2 lesson generalized. It was never about landing_path:
    EVERY carried key is writable from the query string through
    rehydrate(), so each one is driven through the real GET-then-POST and
    asserted absent. A new entry in CARRY_KEYS should be added here."""
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    client.get(f'/auth/login?dnh=1&{param}=ZZmarkerZZ',
               headers={'User-Agent': INSTAGRAM_IOS})
    assert _post(client, '2053907434').status_code == 200
    assert 'ZZmarkerZZ' not in sends[-1]['body']
    assert f'{param}=' not in sends[-1]['body']


def test_the_browser_button_still_carries_everything(app, monkeypatch):
    """The token treatment is SMS-only. Nobody reads the button's href as
    prose, and stripping its attribution would be a real cost for nothing.

    ANDROID: the only platform that still renders a button. iOS lost its
    x-safari- one on 2026-07-31 after the founder proved it dead, so there
    is no href there to carry anything.
    """
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
    from flask import session
    from web_server import auth_login
    with app.test_request_context('/auth/login',
                                  headers={'User-Agent': INSTAGRAM_ANDROID}):
        session['referer_url'] = 'https://school.example.org/newsletter'
        session['utm_campaign'] = 'sept-mom-01'
        rv = auth_login()
        body = rv if isinstance(rv, str) else rv.get_data(as_text=True)
    assert 'hr=' in body
    assert 'ug=sept-mom-01' in body


def test_attribution_survives_the_round_trip(client, monkeypatch, sends):
    """The token has to actually WORK, or this trades a phishing hole for
    a broken funnel. Prime a session, send, then follow the texted link
    and check the attribution landed."""
    from urllib.parse import urlsplit
    from flask import session
    from web_server import auth_login
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    _send_with_session(client.application, {
        'signup_cohort': 'demo_funnel', 'utm_source': 'meta',
        'utm_campaign': 'sept-mom-01', 'landing_path': '/back-to-school',
    })
    landing = '/auth/login?' + urlsplit(_texted_url(sends)).query
    with client.application.test_request_context(
            landing, headers={'User-Agent': REAL_SAFARI}):
        auth_login()
        s = dict(session)
    assert s['signup_cohort'] == 'demo_funnel'
    assert s['utm_source'] == 'meta'
    assert s['utm_campaign'] == 'sept-mom-01'
    assert s['landing_path'] == '/back-to-school'
    assert s['inapp_handoff'] == 'Instagram'


def test_the_returning_user_hint_survives_the_token(client, monkeypatch, sends):
    """hz isn't in the URL any more, so the copy branch has to read it off
    the stash. Without this a six-month customer gets the first-time pitch."""
    from urllib.parse import urlsplit
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    client.set_cookie('dn_authed', '1', domain='localhost')
    assert _post(client, '2053907434').status_code == 200
    landing = '/auth/login?' + urlsplit(_texted_url(sends)).query
    client.delete_cookie('dn_authed', domain='localhost')
    body = client.get(landing + '&show_login=1',
                      headers={'User-Agent': REAL_SAFARI}).get_data(as_text=True)
    assert 'Welcome back' in body
    assert 'Connect your Gmail to get started' not in body


def test_a_token_is_readable_more_than_once(app, monkeypatch, sends):
    """NOT single-use on purpose. iMessage and some carriers fetch the URL
    to build a link preview; a one-shot token would be burned by that
    preview and her real tap would arrive with no attribution."""
    import inapp_browser
    from urllib.parse import urlsplit, parse_qs
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    _send_with_session(app, {'utm_source': 'meta'})
    token = parse_qs(urlsplit(_texted_url(sends)).query)[
        inapp_browser.SMS_TOKEN_PARAM][0]
    for _ in range(3):
        assert inapp_browser.resolve_sms_token(token)['us'] == 'meta'


def test_an_expired_token_costs_attribution_and_nothing_else(app, monkeypatch):
    """Fail open. A miss means an unattributed signup, never an error."""
    import inapp_browser
    from flask import session
    from web_server import auth_login
    token = inapp_browser.mint_sms_token({'us': 'meta'}, now=1000.0)
    assert inapp_browser.resolve_sms_token(token, now=1000.0) == {'us': 'meta'}
    stale = 1000.0 + inapp_browser.SMS_TOKEN_TTL_SECONDS + 1
    assert inapp_browser.resolve_sms_token(token, now=stale) is None
    with app.test_request_context(
            f'/auth/login?dnh=1&ht={token}&show_login=1',
            headers={'User-Agent': REAL_SAFARI}):
        inapp_browser.reset_sms_tokens()
        rv = auth_login()
        s = dict(session)
    assert (rv if isinstance(rv, str) else rv.get_data(as_text=True))
    assert 'utm_source' not in s


def test_a_guessed_token_grants_nothing(app):
    import inapp_browser
    assert inapp_browser.resolve_sms_token('not-a-real-token') is None
    assert inapp_browser.resolve_sms_token('') is None
    assert inapp_browser.resolve_sms_token(None) is None
    assert inapp_browser.resolve_sms_token('x' * 5000) is None


def test_a_token_cannot_be_smuggled_alongside_query_params(app, monkeypatch, sends):
    """When a token resolves it is the ONLY source of attribution, so
    `?ht=<valid>&hl=<hostile>` can't ride in beside it."""
    import inapp_browser
    from urllib.parse import urlsplit, parse_qs
    from flask import session
    from web_server import auth_login
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    _send_with_session(app, {'utm_source': 'meta'})
    token = parse_qs(urlsplit(_texted_url(sends)).query)[
        inapp_browser.SMS_TOKEN_PARAM][0]
    with app.test_request_context(
            f'/auth/login?dnh=1&ht={token}&hl={PHISH_PATH}&ug=evil'
            '&show_login=1', headers={'User-Agent': REAL_SAFARI}):
        auth_login()
        s = dict(session)
    assert s['utm_source'] == 'meta'
    assert s.get('landing_path') != PHISH_PATH
    assert 'landing_path' not in s
    assert s.get('utm_campaign') != 'evil'


def test_the_token_map_is_bounded_and_only_grows_on_a_grant(client, monkeypatch, sends):
    """Same shape of risk as the refusal leak, so it gets the same kind of
    test rather than an assumption. Tokens are minted only AFTER
    reserve_sms_send grants, so the map is bounded by the global send cap."""
    import inapp_browser
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    granted = 0
    for i in range(500):
        r = _post(client, '20155501%02d' % (i % 100), ip='198.18.0.%d' % (i % 250))
        granted += 1 if r.status_code == 200 else 0
    assert granted == inapp_browser.SMS_SENDS_GLOBAL_PER_HOUR
    assert inapp_browser.sms_token_count() == granted
    assert inapp_browser.sms_token_count() <= inapp_browser.SMS_TOKEN_MAX


def test_a_full_token_map_still_sends_just_without_attribution(app, monkeypatch, sends):
    """Fail open at the ceiling too: the point of the text is signing in,
    and attribution is the cheaper thing to lose."""
    import inapp_browser
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    for i in range(inapp_browser.SMS_TOKEN_MAX):
        inapp_browser.mint_sms_token({'us': 'filler%d' % i})
    assert inapp_browser.mint_sms_token({'us': 'meta'}) == ''
    _send_with_session(app, {'utm_source': 'meta'})
    url = _texted_url(sends)
    assert url.endswith('/auth/login?dnh=1')
    assert 'meta' not in sends[-1]['body']


def test_the_link_points_at_us_no_matter_what_is_primed(app, monkeypatch, sends):
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    _send_with_session(app, {
        'utm_source': 'https://evil.example.com',
        'referer_url': 'https://evil.example.com/login',
    })
    url = _texted_url(sends)
    assert url.startswith('https://localhost/auth/login?dnh=1&ht=')
    assert 'evil.example.com' not in url


def test_the_body_fits_in_one_sms_segment(app, monkeypatch, sends):
    """The side benefit of carrying nothing: no query soup, so a normal
    send is one segment (160 GSM-7 chars) instead of two, and no ad
    campaign name can silently push it to three.

    MEASURED AGAINST THE PRODUCTION HOST, not the test server. Under
    SERVER_NAME='localhost' the URL is 8 chars shorter, which is exactly
    enough to hide the real 164 this copy started at.
    """
    import inapp_browser
    from urllib.parse import urlsplit, parse_qs
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    _send_with_session(app, {
        'utm_campaign': 'a-very-long-back-to-school-campaign-name-2026',
        'referer_url': 'https://some.school.example.org/very/long/path',
        'utm_content': 'variant-b-headline-test-cell-four',
    })
    token = parse_qs(urlsplit(_texted_url(sends)).query)[
        inapp_browser.SMS_TOKEN_PARAM][0]
    real = inapp_browser.sms_handoff_body(
        f'https://dailynest.io/auth/login?dnh=1&ht={token}')
    assert len(real) <= 160, len(real)
    # Constant length: the token is fixed-width and nothing else varies,
    # so no primed session can move the segment count.
    _send_with_session(app, {}, phone='2125550143')
    token2 = parse_qs(urlsplit(_texted_url(sends)).query)[
        inapp_browser.SMS_TOKEN_PARAM][0]
    assert len(token2) == len(token)
    assert len(sends[-1]['body']) == len(sends[-2]['body'])


# ---------------------------------------------------------- rate limits

def test_per_phone_limit_trips_across_different_ips(client, monkeypatch, sends):
    """THE attack per-IP limiting does nothing about: many addresses all
    pointed at one victim's handset."""
    import inapp_browser
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    victim = '2053907434'
    allowed = inapp_browser.SMS_SENDS_PER_PHONE_PER_HOUR
    for i in range(allowed):
        assert _post(client, victim, ip=f'198.51.100.{i}').status_code == 200
    r = _post(client, victim, ip='198.51.100.99')
    assert r.status_code == 429
    assert r.get_json()['reason'] == 'rate_limit_phone'
    assert len(sends) == allowed
    # A different number from a fresh IP is unaffected — the cap is on the
    # destination, not on everyone.
    assert _post(client, '2125550188', ip='198.51.100.99').status_code == 200


def test_a_stranger_gets_exactly_one_text_per_hour(client, monkeypatch, sends):
    """Named separately from the cap test because the NUMBER is the point,
    not the mechanism. She needs one text. Three was a 72-a-day harassment
    budget whose only backstop was the victim knowing to reply STOP."""
    import inapp_browser
    assert inapp_browser.SMS_SENDS_PER_PHONE_PER_HOUR == 1
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    assert _post(client, '2053907434', ip='198.51.100.1').status_code == 200
    for i in range(2, 8):
        r = _post(client, '2053907434', ip=f'198.51.100.{i}')
        assert r.status_code == 429
        assert r.get_json()['reason'] == 'rate_limit_phone'
    assert len(sends) == 1


def test_per_ip_limit_trips_across_different_numbers(client, monkeypatch, sends):
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    numbers = ['201555010%d' % i for i in range(6)]
    for n in numbers[:5]:
        assert _post(client, n, ip='192.0.2.7').status_code == 200
    r = _post(client, numbers[5], ip='192.0.2.7')
    assert r.status_code == 429
    assert r.get_json()['reason'] == 'rate_limit_ip'
    assert len(sends) == 5
    # Same untouched number, different IP: allowed. The cap is per-actor.
    assert _post(client, numbers[5], ip='192.0.2.8').status_code == 200


def test_global_cap_is_the_backstop(client, monkeypatch, sends):
    """Spread thin enough to clear both per-IP and per-phone, and the
    process cap still stops it."""
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    import inapp_browser
    n = 0
    for i in range(inapp_browser.SMS_SENDS_GLOBAL_PER_HOUR):
        r = _post(client, '20155501%02d' % i, ip='198.18.0.%d' % (i % 200))
        assert r.status_code == 200, i
        n += 1
    r = _post(client, '2015559999', ip='198.18.99.1')
    assert r.status_code == 429
    assert r.get_json()['reason'] == 'rate_limit_global'
    assert len(sends) == n


def test_a_refused_send_does_not_deepen_its_own_hole(monkeypatch):
    """A rejected request must not record a hit, or a hammering client
    keeps its own window permanently full."""
    import inapp_browser
    assert inapp_browser.reserve_sms_send('10.0.0.1', '+12053907434')[0]
    for _ in range(5):
        assert inapp_browser.reserve_sms_send('10.0.0.1', '+12053907434') == (
            False, 'phone')
    # The IP bucket holds 1, not 6, so it still has room for other numbers.
    for i in range(inapp_browser.SMS_SENDS_PER_IP_PER_HOUR - 1):
        assert inapp_browser.reserve_sms_send('10.0.0.1', '+1212555010%d' % i)[0]


def test_a_refused_request_allocates_no_bucket(monkeypatch):
    """THE LEAK. An attacker who has burned their own per-IP grant then
    POSTs fresh numbers forever. Every refusal used to permanently create
    a phone bucket (setdefault ran before the IP check) that eviction
    never reached (it only ran on the grant path): 170MB retained over
    200,000 refusals, zero texts, zero cost to the attacker. One gunicorn
    worker, so that is an outage.
    """
    import inapp_browser
    # Burn this IP's grant on throwaway numbers.
    for i in range(inapp_browser.SMS_SENDS_PER_IP_PER_HOUR):
        assert inapp_browser.reserve_sms_send('10.0.0.9', '+1201555000%d' % i)[0]
    granted = len(inapp_browser._SMS_PHONE_HITS)

    for i in range(5000):
        assert inapp_browser.reserve_sms_send(
            '10.0.0.9', '+1999%07d' % i) == (False, 'ip')

    # 5,000 refusals, not one new bucket in either map.
    assert len(inapp_browser._SMS_PHONE_HITS) == granted
    assert len(inapp_browser._SMS_IP_HITS) == 1


def test_a_phone_refusal_allocates_no_ip_bucket_either(monkeypatch):
    """Mirror of the above from the other side: many fresh IPs refused by
    the per-phone cap must not each leave an IP bucket behind."""
    import inapp_browser
    assert inapp_browser.reserve_sms_send('10.0.0.1', '+12053907434')[0]
    for i in range(5000):
        assert inapp_browser.reserve_sms_send(
            '10.1.%d.%d' % (i // 256, i % 256), '+12053907434') == (
                False, 'phone')
    assert len(inapp_browser._SMS_IP_HITS) == 1
    assert len(inapp_browser._SMS_PHONE_HITS) == 1


def test_map_growth_is_bounded_by_the_global_cap(monkeypatch):
    """The structural guarantee behind both tests above: only a GRANT can
    store anything, and grants are capped per hour. Nothing an attacker
    does without spending our money can grow these maps."""
    import inapp_browser
    for i in range(3000):
        inapp_browser.reserve_sms_send('10.2.%d.%d' % (i // 256, i % 256),
                                       '+1888%07d' % i)
    cap = inapp_browser.SMS_SENDS_GLOBAL_PER_HOUR
    assert len(inapp_browser._SMS_PHONE_HITS) <= cap
    assert len(inapp_browser._SMS_IP_HITS) <= cap


def test_missing_client_ip_fails_closed(monkeypatch):
    """An unusable address shares one bucket rather than being waved
    through — otherwise stripping the header is the bypass."""
    import inapp_browser
    for i in range(inapp_browser.SMS_SENDS_PER_IP_PER_HOUR):
        assert inapp_browser.reserve_sms_send('', '201555010%d' % i)[0]
    assert inapp_browser.reserve_sms_send(None, '2015559999') == (False, 'ip')


def test_rate_limit_message_points_at_the_other_escape(client, monkeypatch, sends):
    """It names the outcome, not an affordance. On an unrecognised platform
    there is no button above this form at all, only instructions."""
    import inapp_browser
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    for i in range(inapp_browser.SMS_SENDS_PER_PHONE_PER_HOUR):
        _post(client, '2053907434', ip=f'198.51.100.{i}')
    msg = _post(client, '2053907434', ip='198.51.100.99').get_json()['message']
    assert msg == ('Too many tries. Wait a bit, or open this page in your '
                   'browser instead.')


# -------------------------------------------------------- the opt-out

def test_opted_out_number_never_receives_a_send(client, monkeypatch, temp_dir):
    """Not mocked: the real send_sms guard, against the real table. Someone
    who texted us STOP must not be textable through a form on a public
    page. Twilio's HTTP call is stubbed so a leak is visible as a call."""
    import sms_service
    from database import Database
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    monkeypatch.setenv('SMS_ENABLED', '1')
    monkeypatch.setenv('TWILIO_ACCOUNT_SID', 'AC-test')
    monkeypatch.setenv('TWILIO_AUTH_TOKEN', 'tok-test')
    monkeypatch.setenv('TWILIO_PHONE_NUMBER', '+18885550100')

    posted = []
    monkeypatch.setattr(sms_service.requests, 'post',
                        lambda *a, **k: posted.append(k) or (_ for _ in ()).throw(
                            AssertionError('Twilio was called for an opted-out number')))

    Database().add_sms_optout('+12053907434')
    r = _post(client, '2053907434')
    assert posted == []
    assert r.status_code == 502
    d = r.get_json()
    assert d['ok'] is False
    # We do NOT say "that number opted out". Confirming a stranger's
    # opt-out state to whoever typed the number is a leak, so this is the
    # SAME message a credential failure or a Twilio 500 produces.
    assert 'opted out' not in d['message'].lower()
    assert 'unsubscrib' not in d['message'].lower()
    assert 'stop' not in d['message'].lower()
    assert d['message'] == inapp_browser_failed_message()


def test_a_number_that_never_opted_out_does_reach_twilio(client, monkeypatch):
    """Control for the test above: proves the stub would have caught a leak."""
    import sms_service
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    monkeypatch.setenv('SMS_ENABLED', '1')
    monkeypatch.setenv('TWILIO_ACCOUNT_SID', 'AC-test')
    monkeypatch.setenv('TWILIO_AUTH_TOKEN', 'tok-test')
    monkeypatch.setenv('TWILIO_PHONE_NUMBER', '+18885550100')

    posted = []

    class _Resp:
        status_code = 201

        @staticmethod
        def json():
            return {'sid': 'SM-real'}

    monkeypatch.setattr(sms_service.requests, 'post',
                        lambda *a, **k: posted.append(k) or _Resp())
    assert _post(client, '2053907434').status_code == 200
    assert len(posted) == 1
    assert posted[0]['data']['To'] == '+12053907434'


def test_sms_master_flag_off_still_blocks_the_send(client, monkeypatch):
    """Our own flag is IN ADDITION to send_sms's guards, not instead of
    them. SMS_ENABLED off means no text, even here."""
    import sms_service
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    monkeypatch.delenv('SMS_ENABLED', raising=False)
    posted = []
    monkeypatch.setattr(sms_service.requests, 'post',
                        lambda *a, **k: posted.append(k))
    r = _post(client, '2053907434')
    assert posted == []
    assert r.status_code == 502


# ------------------------------------------------------ nothing is kept

def _table_counts(db, tables):
    out = {}
    with db._connection() as conn:
        for t in tables:
            try:
                out[t] = conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
            except Exception:
                out[t] = None
    return out


PHONE_BEARING_TABLES = ('users', 'texting_beta_requests', 'sms_optouts',
                        'user_drips', 'waitlist')


def test_no_phone_number_is_persisted_anywhere(client, monkeypatch, sends):
    """She has no account and has consented to exactly one message. No
    customer row, no phone column, no marketing list."""
    from database import Database
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    db = Database()
    before = _table_counts(db, PHONE_BEARING_TABLES)

    assert _post(client, '2053907434').status_code == 200

    after = _table_counts(db, PHONE_BEARING_TABLES)
    assert after == before
    with db._connection() as conn:
        assert conn.execute(
            "SELECT count(*) FROM users WHERE phone IS NOT NULL "
            "AND phone != ''").fetchone()[0] == 0


def test_the_only_record_is_the_sms_log_and_it_holds_no_full_number(
        client, monkeypatch):
    """send_sms's own logging is the whole audit trail, and it stores four
    digits. Anything more would be storing a stranger's phone number."""
    import sms_service
    from database import Database
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    monkeypatch.setenv('SMS_ENABLED', '1')
    monkeypatch.setenv('TWILIO_ACCOUNT_SID', 'AC-test')
    monkeypatch.setenv('TWILIO_AUTH_TOKEN', 'tok-test')
    monkeypatch.setenv('TWILIO_PHONE_NUMBER', '+18885550100')

    class _Resp:
        status_code = 201

        @staticmethod
        def json():
            return {'sid': 'SM-real'}

    monkeypatch.setattr(sms_service.requests, 'post', lambda *a, **k: _Resp())
    assert _post(client, '2053907434').status_code == 200

    rows = Database().get_sms_log(limit=10)
    assert rows and rows[0]['status'] == 'sent'
    assert rows[0]['phone_last4'] == '7434'
    for r in rows:
        assert '2053907434' not in str(r)


def test_logs_carry_the_ip_and_last4_but_never_the_full_number(
        client, monkeypatch, sends, capsys):
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    _post(client, '2053907434', ip='203.0.113.55')
    out = capsys.readouterr().out
    assert 'ip=203.0.113.55' in out
    assert 'phone=...7434' in out
    assert 'result=sent' in out
    assert '2053907434' not in out
    assert '+12053907434' not in out


def test_a_rate_limited_attempt_is_visible_in_the_logs(
        client, monkeypatch, sends, capsys):
    import inapp_browser
    monkeypatch.setenv('INAPP_SMS_HANDOFF_ENABLED', '1')
    for i in range(inapp_browser.SMS_SENDS_PER_PHONE_PER_HOUR):
        _post(client, '2053907434', ip=f'198.51.100.{i}')
    capsys.readouterr()
    _post(client, '2053907434', ip='198.51.100.99')
    out = capsys.readouterr().out
    assert 'result=rate_limited:phone' in out
    assert 'ip=198.51.100.99' in out


# ------------------------------------------------------------ the copy

def test_no_em_dashes_anywhere_in_the_copy():
    import inapp_browser
    strings = [
        inapp_browser.sms_handoff_body('https://dailynest.io/auth/login?dnh=1'),
        inapp_browser.sms_handoff_label(),
        inapp_browser.sms_handoff_note(),
        inapp_browser.sms_handoff_placeholder(),
        inapp_browser.sms_handoff_button(),
        inapp_browser.SMS_HANDOFF_SENT,
        inapp_browser.SMS_HANDOFF_BAD_NUMBER,
        inapp_browser.SMS_HANDOFF_RATE_LIMITED,
        inapp_browser.SMS_HANDOFF_FAILED,
    ]
    for s in strings:
        assert '—' not in s, s
        assert '–' not in s, s
        assert '&mdash;' not in s, s


def test_the_stop_instruction_is_not_swallowed_by_the_link():
    """URL last, STOP before it. A trailing 'Reply STOP' after a URL gets
    linkified into the href by some clients."""
    import inapp_browser
    url = 'https://dailynest.io/auth/login?dnh=1&hg=Instagram'
    body = inapp_browser.sms_handoff_body(url)
    assert body.endswith(url)
    assert body.index('Reply STOP to opt out.') < body.index(url)
