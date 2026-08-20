"""inapp_browser — user-agent classification + the escape mechanisms.

The negative cases matter more than the positive ones here. A false
positive shows a woman in real Safari a banner telling her to open the
page in Safari, which reads as a broken site on the last screen before
she hands over her inbox.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import inapp_browser as ib


class _Args(dict):
    """request.args stand-in for the rehydrate tests."""
    def get(self, k, default=None):
        return dict.get(self, k, default)


# Real UA strings, captured shapes (version numbers vary, the tokens don't).
IN_APP_UAS = [
    # (ua, expected platform, expected app)
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5_1 like Mac OS X) AppleWebKit/605.1.15 "
     "(KHTML, like Gecko) Mobile/15E148 Instagram 334.0.0.32.98 (iPhone14,3; iOS 17_5_1; "
     "en_US; en-US; scale=3.00; 1170x2532; 601435378)",
     'ios', 'Instagram'),
    ("Mozilla/5.0 (Linux; Android 13; SM-S918B Build/TP1A.220624.014; wv) "
     "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/119.0.6045.163 "
     "Mobile Safari/537.36 Instagram 309.1.0.41.113 Android "
     "(33/13; 480dpi; 1080x2176; samsung; SM-S918B; dm3q; qcom; en_US; 536367623)",
     'android', 'Instagram'),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 "
     "(KHTML, like Gecko) Mobile/15E148 [FBAN/FBIOS;FBAV/435.0.0.30.109;FBBV/...;"
     "FBDV/iPhone13,2;FBMD/iPhone;FBSN/iOS;FBSV/16.6;FBSS/3;FBID/phone;FBLC/en_US]",
     'ios', 'Facebook'),
    ("Mozilla/5.0 (Linux; Android 12; Pixel 6 Build/SQ3A.220705.003.A1; wv) "
     "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/104.0.5112.97 "
     "Mobile Safari/537.36 [FB_IAB/FB4A;FBAV/380.0.0.29.111;]",
     'android', 'Facebook'),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 "
     "(KHTML, like Gecko) Mobile/15E148 [FBAN/MessengerForiOS;FBAV/430.0.0.24.109;]",
     'ios', 'Facebook'),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_5 like Mac OS X) AppleWebKit/605.1.15 "
     "(KHTML, like Gecko) Mobile/15E148 musical_ly_31.5.0 JsSdk/2.0 "
     "NetType/WIFI Channel/App Store ByteLocale/en Region/US",
     'ios', 'TikTok'),
    ("Mozilla/5.0 (Linux; Android 11; SM-A125F Build/RP1A.200720.012; wv) "
     "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/107.0.5304.105 "
     "Mobile Safari/537.36 BytedanceWebview/d8a21c6",
     'android', 'TikTok'),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_1 like Mac OS X) AppleWebKit/605.1.15 "
     "(KHTML, like Gecko) Mobile/15E148 Snapchat/12.20.0.20 (like Safari/604.1)",
     'ios', 'Snapchat'),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 "
     "(KHTML, like Gecko) Mobile/15E148 [LinkedInApp]/9.28.1234",
     'ios', 'LinkedIn'),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
     "(KHTML, like Gecko) Mobile/15E148 Pinterest for iOS/11.32",
     'ios', 'Pinterest'),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 "
     "(KHTML, like Gecko) Mobile/15E148 Twitter for iPhone/10.10",
     'ios', 'X'),
    ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) "
     "Chrome/117.0.0.0 Mobile Safari/537.36 TwitterAndroid",
     'android', 'X'),
]


NORMAL_UAS = [
    # real mobile Safari
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1",
    # real iPad Safari
    "Mozilla/5.0 (iPad; CPU OS 17_4 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1",
    # Chrome on iOS
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) CriOS/125.0.6422.80 Mobile/15E148 Safari/604.1",
    # Chrome on Android
    "Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/119.0.0.0 Mobile Safari/537.36",
    # desktop Chrome on macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    # desktop Safari
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    # desktop Firefox on Windows
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) Gecko/20100101 Firefox/126.0",
    # Edge
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36 Edg/124.0.2478.51",
    # Firefox on Android
    "Mozilla/5.0 (Android 13; Mobile; rv:126.0) Gecko/126.0 Firefox/126.0",
    # Samsung Internet
    "Mozilla/5.0 (Linux; Android 13; SAMSUNG SM-S918B) AppleWebKit/537.36 "
    "(KHTML, like Gecko) SamsungBrowser/23.0 Chrome/115.0.0.0 Mobile Safari/537.36",
]


@pytest.mark.parametrize('ua,platform,app', IN_APP_UAS)
def test_in_app_uas_detected(ua, platform, app):
    r = ib.detect(ua)
    assert r.is_inapp is True
    assert r.platform == platform
    assert r.app_name == app


@pytest.mark.parametrize('ua', NORMAL_UAS)
def test_real_browsers_never_flagged(ua):
    r = ib.detect(ua)
    assert r.is_inapp is False, ua
    assert r == ib.NOT_IN_APP


@pytest.mark.parametrize('bad', ['', None, '   ', 123, [], {'a': 1}])
def test_garbage_fails_open_to_not_in_app(bad):
    assert ib.detect(bad) == ib.NOT_IN_APP


def test_unknown_platform_still_detected_as_inapp():
    # An Instagram webview on something that is neither iOS nor Android.
    r = ib.detect("Mozilla/5.0 (Unknown) Instagram 300.0.0.0")
    assert r.is_inapp is True
    assert r.platform == ''
    assert r.app_name == 'Instagram'


def test_is_meta_inapp_is_instagram_and_facebook_only():
    assert ib.is_meta_inapp(
        "Mozilla/5.0 (iPhone) Instagram 334.0.0.32.98") is True
    assert ib.is_meta_inapp(
        "Mozilla/5.0 (iPhone) [FBAN/FBIOS;FBAV/435.0.0.30.109;]") is True
    assert ib.is_meta_inapp(
        "Mozilla/5.0 (iPhone) musical_ly_31.5.0") is False
    assert ib.is_meta_inapp(
        "Mozilla/5.0 (Macintosh) Chrome/125.0.0.0 Safari/537.36") is False
    assert ib.is_meta_inapp('') is False
    assert ib.is_meta_inapp(None) is False


# ------------------------------------------------------------- flag

def test_flag_defaults_off(monkeypatch):
    monkeypatch.delenv('INAPP_BROWSER_HANDOFF', raising=False)
    assert ib.handoff_enabled() is False


@pytest.mark.parametrize('v', ['1', 'true', 'YES', 'On', ' 1 '])
def test_flag_truthy_values(monkeypatch, v):
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', v)
    assert ib.handoff_enabled() is True


@pytest.mark.parametrize('v', ['0', 'false', 'no', 'off', '', 'maybe'])
def test_flag_falsy_values(monkeypatch, v):
    monkeypatch.setenv('INAPP_BROWSER_HANDOFF', v)
    assert ib.handoff_enabled() is False


# ------------------------------------------------------------ escape

def test_ios_gets_no_button_because_the_scheme_is_dead():
    """Founder on a real iPhone, iOS 26.5.2, inside Instagram: the
    x-safari- button did NOTHING. She set Safari as her default browser and
    retested: still nothing. The URL we generated was well formed, so this
    was never a construction bug; the scheme is undocumented by Apple and
    appears to be closed.

    A button that silently no-ops is worse than no button, because she
    concludes the product is broken. iOS gets the instructions instead, and
    they work because they drive Instagram's own menu.
    """
    assert ib.escape_url('https://dailynest.io/auth/login?dnh=1', 'ios') is None


def test_no_ios_scheme_guess_replaced_it():
    """The temptation after the above is to try the next undocumented
    scheme. We cannot verify any of them on her device from here, and
    shipping a second silent no-op is the same failure with a new prefix.
    """
    for p in ('ios', 'android', '', 'weird'):
        u = ib.escape_url('https://dailynest.io/auth/login?dnh=1', p) or ''
        for scheme in ('x-safari-', 'x-web-search:', 'googlechrome:',
                       'firefox:', 'ftp:'):
            assert scheme not in u


def test_android_escape_is_browsable_intent_with_fallback():
    u = ib.escape_url('https://dailynest.io/auth/login?dnh=1&us=meta', 'android')
    assert u.startswith('intent://dailynest.io/auth/login?dnh=1&us=meta#Intent')
    assert ';scheme=https;' in u
    assert 'category=android.intent.category.BROWSABLE' in u
    assert u.endswith(';end')
    # No package pin: pinning com.android.chrome dead-ends anyone whose
    # default browser is Samsung Internet or Firefox.
    assert 'package=' not in u
    # Fallback keeps a failed intent on a real page.
    assert 'S.browser_fallback_url=https%3A%2F%2Fdailynest.io' in u


def test_android_escape_can_target_start():
    """From the /start email form, the intent must reopen /start, not
    dump them on /auth/login. escape_url wraps whatever https URL it is
    given; this pins that /start survives that wrap."""
    u = ib.escape_url('https://dailynest.io/start?dnh=1&hg=Instagram', 'android')
    assert u.startswith('intent://dailynest.io/start?dnh=1&hg=Instagram#Intent')
    assert '/auth/login' not in u


def test_unknown_platform_gets_no_button():
    assert ib.escape_url('https://dailynest.io/auth/login', '') is None
    assert ib.escape_url('https://dailynest.io/auth/login', 'windows') is None


@pytest.mark.parametrize('bad', [
    '', None, 'http://dailynest.io/auth/login', '/auth/login',
    'javascript:alert(1)', 'x-safari-https://evil.example',
])
def test_non_https_targets_get_no_button(bad):
    assert ib.escape_url(bad, 'ios') is None
    assert ib.escape_url(bad, 'android') is None


def test_instructions_always_available_for_every_platform():
    for p in ('ios', 'android', '', 'weird'):
        txt = ib.escape_instructions(p, 'Instagram')
        assert txt and len(txt) > 20


def test_ios_instructions_read_as_the_instruction_not_a_fallback():
    """They are the only escape on iOS now, so they cannot open by
    answering a question about a button that isn't there.

    ASSERTS THE ABSENCE OF THE FALLBACK FRAMING, not the presence of a
    sentence. This line has been rewritten twice already (the three dots
    moved out of the string and into a styled glyph in the template on
    2026-08-01), and the rule that survived both rewrites is that it never
    presumes a failed tap above it. What the line has to NAME, Instagram's
    own menu row, is pinned by the test below.
    """
    txt = ib.escape_instructions('ios', 'Instagram')
    low = txt.lower()
    for framing in ('nothing happened', "didn't work", 'did not work',
                    'still stuck', 'if that'):
        assert framing not in low, framing
    # A question presumes she already tried something. Android's line is
    # entitled to ask one because a button really did sit above it; this
    # one is not.
    assert '?' not in txt
    assert txt.strip()


def test_ios_instructions_use_instagrams_own_menu_wording():
    """The row in Instagram's menu says "Open in external browser". It does
    NOT say Safari, and her default browser may not be Safari either, so
    naming Safari sends her hunting for a row that isn't there. That was
    the old copy."""
    txt = ib.escape_instructions('ios', 'Instagram')
    assert 'Open in external browser' in txt
    assert 'Safari' not in txt
    assert 'Open in Safari' not in txt


def test_android_instructions_are_unchanged():
    """Android's intent:// escape is a real, documented OS feature with no
    evidence of breakage, so its button stays primary and this line stays
    the fallback under it, opener and all."""
    assert ib.escape_instructions('android', 'Instagram') == (
        'Nothing happened? Tap the three dots at the top of this screen, '
        'then Open in browser.')


def test_copy_has_no_em_dashes_and_names_the_app():
    strings = [
        ib.escape_label('ios'), ib.escape_label('android'),
        ib.escape_reason('Instagram'), ib.escape_reason(''),
        ib.escape_promise(True), ib.escape_promise(False), ib.escape_promise(),
        ib.escape_instructions('ios'), ib.escape_instructions('android'),
        ib.escape_instructions(''),
    ]
    for s in strings:
        assert '—' not in s, f"em dash in customer copy: {s}"
        assert '&mdash;' not in s
    # NAMES THE APP SHE IS ACTUALLY IN, which is the rule the old
    # exact-sentence assertion was standing in for. A Facebook or TikTok
    # user reading the word "Instagram" is the failure.
    for app in ('Instagram', 'Facebook', 'TikTok'):
        assert app in ib.escape_reason(app), app
    assert 'Instagram' not in ib.escape_reason('Facebook')
    # With nothing to name it still has to read as a finished sentence,
    # and must not fall back to naming an app we didn't detect.
    generic = ib.escape_reason('')
    assert generic.strip()
    assert generic.rstrip().endswith('.')
    for app in ('Instagram', 'Facebook', 'TikTok'):
        assert app not in generic


@pytest.mark.parametrize('platform', ['ios', 'android', '', 'weird'])
def test_the_button_label_never_names_a_browser(platform):
    """Founder's words, 2026-07-31: "Open in external browser".

    Naming one is wrong on both platforms for different reasons. Android
    opens whatever her default is via the intent, so "Safari" is a lie.
    iOS uses the x-safari- scheme, which silently does nothing when Safari
    is not her default, so naming Safari promises what the button can't
    deliver. That failure is the founder's own phone.
    """
    label = ib.escape_label(platform)
    assert label == 'Open in external browser'
    for named in ('Safari', 'Chrome', 'Firefox'):
        assert named not in label
        assert named not in ib.escape_promise(True)
        assert named not in ib.escape_promise(False)


def test_the_promise_points_at_whichever_escape_is_the_hero():
    """2026-07-31: escape_promise took `platform` and ignored it. It now
    takes `can_text`, which is the thing the line actually has to track.

    THE RULE, NOT THE WORDING. With the phone form up, the promise points
    at the text, because that is the escape that reliably works. With the
    form down it must NOT point at it, because it isn't on the screen. As
    of 2026-08-01 the form-down promise is empty by design (the instruction
    line below already says where to tap, and saying it twice in different
    words is most of what made this screen read as an apology), so "does
    not promise a text" is the assertion that holds across both shapes.
    """
    texting = ib.escape_promise(True)
    assert 'text' in texting.lower()

    no_form = ib.escape_promise(False)
    assert 'text' not in no_form.lower()
    # The default is the form-down state: a caller that forgets the
    # argument must not promise a text that isn't on the screen.
    assert ib.escape_promise() == no_form


# ------------------------------------- sms compose escape (NOT RENDERED)
# These cover sms_compose_url as a pure function. Nothing has rendered it
# since 2026-07-31, when the sign-in screen was cut to three options; the
# builder is kept because it is the only escape with no backend and no
# cost, and it is the fallback if the Twilio one has to come down. The
# guard that it does NOT render lives in
# tests/test_inapp_login_route.py::test_no_compose_sheet_escape_renders_on_any_platform.

SMS_TARGET = ('https://dailynest.io/auth/login?dnh=1&hg=Instagram'
              '&hl=%2Fback-to-school&ug=sept mom 01')


def test_ios_sms_uses_the_ampersand_separator():
    """iOS Messages wants `sms:&body=`, not the RFC 5724 `?`. Undocumented
    by Apple, same as x-safari-, which is exactly why this is a SECOND
    path and not the only one."""
    u = ib.sms_compose_url(SMS_TARGET, 'ios')
    assert u.startswith('sms:&body=')


def test_android_sms_uses_the_question_mark_separator():
    """Android follows RFC 5724: sms:<recipients>?<hfields>."""
    u = ib.sms_compose_url(SMS_TARGET, 'android')
    assert u.startswith('sms:?body=')


def test_sms_has_no_recipient_so_she_picks_who_to_text():
    for p in ('ios', 'android'):
        u = ib.sms_compose_url(SMS_TARGET, p)
        assert u[4] in ('&', '?'), 'a recipient snuck in before the body'


@pytest.mark.parametrize('platform', ['', 'windows', None, 'IOS'])
def test_unknown_platform_gets_no_sms_link(platform):
    """A wrong separator can open Messages with an EMPTY body on some OEM
    apps, which is worse than not offering it."""
    assert ib.sms_compose_url(SMS_TARGET, platform) is None


@pytest.mark.parametrize('bad', [
    '', None, 'http://dailynest.io/auth/login', '/auth/login',
    'javascript:alert(1)',
])
def test_non_https_targets_get_no_sms_link(bad):
    assert ib.sms_compose_url(bad, 'ios') is None
    assert ib.sms_compose_url(bad, 'android') is None


def test_sms_body_is_fully_encoded_and_round_trips():
    """The target url carries `&`, `=`, `:`, `/`, a pre-encoded `%2F` and a
    space. Naive interpolation would truncate the body at the first `&`,
    so she'd text herself half a link."""
    from urllib.parse import unquote
    u = ib.sms_compose_url(SMS_TARGET, 'ios')
    encoded = u[len('sms:&body='):]
    # Nothing that a Messages app would read as a new query field survives
    # raw inside the body.
    for ch in ('&', '=', ' ', ':', '/', '?'):
        assert ch not in encoded, f"unencoded {ch!r} in sms body"
    assert unquote(encoded) == ib.sms_body(SMS_TARGET)
    assert SMS_TARGET in unquote(encoded)


def test_sms_copy_stands_alone_and_has_no_em_dashes():
    strings = [ib.sms_body(SMS_TARGET), ib.sms_label(), ib.sms_help()]
    for s in strings:
        assert '—' not in s, f"em dash in customer copy: {s}"
        assert '&mdash;' not in s
    # It has to make sense read cold, hours later, with no memory of
    # tapping anything.
    assert 'DailyNest' in ib.sms_body(SMS_TARGET)
    # And it must not oversell itself as one tap.
    assert 'extra step' in ib.sms_help()


# ------------------------------------------- session carry / rehydrate

def test_carry_params_only_includes_what_is_set():
    p = ib.carry_params({'signup_cohort': 'demo_funnel'}, app_name='Instagram')
    assert p[ib.MARKER] == '1'
    assert p[ib.APP_PARAM] == 'Instagram'
    assert p['hc'] == 'demo_funnel'
    assert 'us' not in p and 'hp' not in p


def test_carry_params_round_trips_every_carried_key():
    sess = {
        'signup_cohort': 'demo_funnel',
        'signup_plan': 'monthly',
        'signup_cadence': 'monthly',
        'utm_source': 'meta',
        'utm_medium': 'cpc',
        'utm_campaign': 'sept-mom-01',
        'utm_content': 'v3',
        'landing_path': '/back-to-school',
        'referer_url': 'https://l.instagram.com/',
        'referrer_id': 'user-abc',
        'demo_funnel_conversion_briefing': 2,
        # not carried:
        'fb_events': ['Lead'],
        'next': 'https://dailynest.io/settings',
        'oauth_login_hint': 'mom@example.com',
    }
    params = ib.carry_params(sess, app_name='Instagram', is_returning=True)
    landed = {}
    restored = ib.rehydrate(params, landed)
    for key, _param, _cap in ib.CARRY_KEYS:
        assert key in landed, key
        assert key in restored
    assert landed['demo_funnel_conversion_briefing'] == 2
    assert landed['utm_campaign'] == 'sept-mom-01'
    assert params[ib.RETURNING_PARAM] == '1'


def test_pii_and_double_fire_keys_are_never_carried():
    sess = {
        'fb_events': ['Lead', 'CompleteRegistration'],
        'gads_events': ['lead', 'purchase'],
        'next': 'https://dailynest.io/settings',
        'oauth_login_hint': 'mom@example.com',
        'demo_funnel_email': 'mom@example.com',
        'demo_funnel_lead_id': 'lead-1',
        'email': 'mom@example.com',
    }
    params = ib.carry_params(sess, app_name='Instagram')
    blob = '&'.join(f'{k}={v}' for k, v in params.items())
    assert 'mom@example.com' not in blob
    assert 'fb_events' not in blob and 'Lead' not in blob
    assert 'gads_events' not in blob
    assert '/settings' not in blob


def test_referral_carried_as_signed_code_not_raw_user_id():
    p = ib.carry_params({}, referral_code='SIGNEDCODE')
    assert p['hk'] == 'SIGNEDCODE'
    # the raw dn_ref user_id must never appear as a carry key
    assert all(param != 'hk' for _k, param, _c in ib.CARRY_KEYS)


def test_rehydrate_rejects_garbage_plan_and_cadence():
    landed = {}
    ib.rehydrate(_Args({'hp': 'enterprise', 'hd': 'weekly'}), landed)
    assert 'signup_plan' not in landed
    assert 'signup_cadence' not in landed
    landed = {}
    ib.rehydrate(_Args({'hp': 'monthly', 'hd': 'monthly'}), landed)
    assert landed['signup_plan'] == 'monthly'
    assert landed['signup_cadence'] == 'monthly'


def test_rehydrate_rejects_bad_briefing_number():
    landed = {}
    ib.rehydrate(_Args({'hb': '9'}), landed)
    assert 'demo_funnel_conversion_briefing' not in landed
    landed = {}
    ib.rehydrate(_Args({'hb': '3'}), landed)
    assert landed['demo_funnel_conversion_briefing'] == 3


def test_rehydrate_caps_lengths():
    landed = {}
    ib.rehydrate(_Args({'ug': 'x' * 500}), landed)
    assert len(landed['utm_campaign']) == 120


def test_rehydrate_of_empty_args_is_a_noop():
    landed = {}
    assert ib.rehydrate(_Args({}), landed) == []
    assert landed == {}
