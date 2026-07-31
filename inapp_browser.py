"""In-app browser detection + the Safari/browser handoff.

WHY THIS EXISTS
---------------
Almost all paid traffic is a woman tapping an Instagram ad on an iPhone.
Instagram opens dailynest.io inside its own embedded webview. Google
sign-in *works* there (this is NOT Google's `disallowed_useragent` hard
block), but the webview has its own cookie jar and no access to the
iOS password manager, so she is asked to type a Gmail password from
memory on a phone keyboard. Founder, on a real device, 2026-07-30:
"its a real blocker... mostly because if your pw isn't saved, it can be
clunky getting through."

The fix is not to work around the webview. It is to get her into her
real browser, where her Google session already exists and sign-in is
usually one tap.

WHAT'S IN HERE
--------------
`detect()` is a pure user-agent string function so it is trivially
testable against a table of real UAs (tests/test_inapp_browser.py),
including negative cases. Nothing in this module touches Flask.

`escape_url()` builds the platform-specific escape. Honest status of
each mechanism:

  iOS      `x-safari-https://...` — widely used, NOT documented by
           Apple, and it can silently no-op. Never the only affordance:
           callers must always render `escape_instructions()` too.
  Android  `intent://...#Intent;scheme=https;...;end` with the BROWSABLE
           category and NO package pin, so the OS opens the user's own
           default browser (Chrome, Samsung Internet, Firefox) rather
           than failing when Chrome is absent. `S.browser_fallback_url`
           keeps a failed intent on a real page instead of an error.
  unknown  None. Instructions only. Never render a button we can't
           make do something.

`sms_compose_url()` is the second, independent escape, added after the
founder found the first one does nothing for anyone who doesn't use
Safari. See the block comment above it.

DETECTION SCOPE (deliberately conservative)
-------------------------------------------
Named apps only. The generic Android `; wv)` webview marker would catch
more in-app browsers, but it also catches WebView-based OEM browsers
where the escape is pointless and the banner reads as a broken site. The
traffic we are actually fixing is Instagram; a false positive costs more
than a miss.
"""

import os
import re
from collections import namedtuple
from urllib.parse import quote, urlsplit


InAppResult = namedtuple('InAppResult', 'is_inapp platform app_name')

NOT_IN_APP = InAppResult(False, '', '')

# Ordered: first match wins. Facebook sits above the rest because its
# tokens (FBAN/FBAV) also ride inside Messenger and a few Meta webviews,
# and "Facebook" is the honest label for all of them.
_APP_PATTERNS = (
    ('Instagram', (r'\binstagram\b',)),
    ('Facebook', (r'\bfban/', r'\bfbav/', r'\bfb_iab\b', r'\bfb4a\b',
                  r'\bfbios\b')),
    # musical_ly has no trailing \b on purpose: the iOS UA reads
    # "musical_ly_31.5.0" and '_' is a word character, so \b never fires.
    ('TikTok', (r'\bbytedancewebview\b', r'\bmusical_ly', r'\btiktok\b')),
    ('Snapchat', (r'\bsnapchat\b',)),
    ('LinkedIn', (r'\blinkedinapp\b',)),
    ('Pinterest', (r'\bpinterest\b',)),
    ('X', (r'\btwitter\b', r'\btwitterandroid\b')),
)

_COMPILED = tuple(
    (name, tuple(re.compile(p) for p in pats))
    for name, pats in _APP_PATTERNS
)

_IOS_RE = re.compile(r'\b(iphone|ipad|ipod)\b')
_ANDROID_RE = re.compile(r'\bandroid\b')


def detect(user_agent) -> InAppResult:
    """Classify a user-agent string.

    Returns (is_inapp, platform, app_name) where platform is 'ios',
    'android' or '' (unknown) and app_name is a display-ready label like
    'Instagram' or '' when we matched nothing.

    Pure. Fail-open: anything unparseable is treated as a normal browser,
    because showing the handoff to someone who doesn't need it is the
    expensive mistake.
    """
    ua = (user_agent or '')
    if not isinstance(ua, str) or not ua.strip():
        return NOT_IN_APP
    low = ua.lower()

    app_name = ''
    for name, pats in _COMPILED:
        if any(p.search(low) for p in pats):
            app_name = name
            break
    if not app_name:
        return NOT_IN_APP

    if _IOS_RE.search(low):
        platform = 'ios'
    elif _ANDROID_RE.search(low):
        platform = 'android'
    else:
        platform = ''
    return InAppResult(True, platform, app_name)


# ---------------------------------------------------------------- flag

def handoff_enabled() -> bool:
    """INAPP_BROWSER_HANDOFF. Default OFF. Read at call time so a Render
    env flip takes effect without a redeploy. Same idiom as
    referral_codes.referral_flow_enabled."""
    v = (os.environ.get('INAPP_BROWSER_HANDOFF') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# ------------------------------------------------------------- escape

def escape_url(target_url, platform):
    """Build the URL that jumps `target_url` out into the real browser.

    Returns None when we have no mechanism we trust for `platform` —
    the caller then renders instructions only.
    """
    url = (target_url or '').strip()
    if not url.lower().startswith('https://'):
        # Both mechanisms below assume https. Anything else (http, a
        # relative path, a custom scheme someone talked us into) gets no
        # button rather than a malformed one.
        return None

    if platform == 'ios':
        # Undocumented but long-standing: iOS hands x-safari-<url> to
        # Safari. The scheme prefix wraps the ENTIRE url, https:// and all.
        return 'x-safari-' + url

    if platform == 'android':
        parts = urlsplit(url)
        rest = parts.netloc + parts.path
        if parts.query:
            rest += '?' + parts.query
        return (
            'intent://' + rest + '#Intent'
            ';scheme=https'
            ';action=android.intent.action.VIEW'
            ';category=android.intent.category.BROWSABLE'
            ';S.browser_fallback_url=' + quote(url, safe='') +
            ';end'
        )

    return None


def escape_label(platform) -> str:
    """Button text. Android users don't all use Safari-shaped mental
    models, and naming a browser they don't have is worse than generic."""
    return 'Open in Safari' if platform == 'ios' else 'Open in your browser'


def escape_reason(app_name) -> str:
    """One line, and it has to say WHY. 'Open in Safari' with no reason
    reads as a broken site."""
    who = f"{app_name}'s browser" if app_name else 'This browser'
    return f"{who} can't see your saved Google password."


def escape_promise(platform) -> str:
    where = 'Safari' if platform == 'ios' else 'your browser'
    return f"Open this in {where} and signing in is usually one tap."


def escape_instructions(platform, app_name='') -> str:
    """Always rendered, never conditional on the button working. The
    x-safari- scheme can silently do nothing, and a dead button with no
    second path is a dead end."""
    if platform == 'android':
        return ("Nothing happened? Tap the three dots at the top of this "
                "screen, then Open in browser.")
    if platform == 'ios':
        return ("Nothing happened? Tap the three dots at the top of this "
                "screen, then Open in Safari.")
    return ("Copy this page's link and paste it into Safari or Chrome, "
            "then sign in there.")


# ------------------------------------------------- text-myself escape
# Founder, on her own iPhone, 2026-07-31: "a lot of people dont have
# safari (like me), so the button does nothing." That is not a bug in
# escape_url. `x-safari-` is Safari-specific by construction, and if
# Safari is not the default browser (or has been removed from the Home
# Screen / restricted) it silently no-ops. There is no tuning that fixes
# it, so this is a SECOND, independent path rather than a replacement.
#
# `sms:` hands off to the OS's own Messages compose sheet. A link tapped
# from inside Messages opens in whatever browser she actually uses, which
# is the property we need and the one x-safari- cannot have.
#
# SEPARATOR, and how sure we are:
#   android  `sms:?body=` — the RFC 5724 form (`sms:<recipients>?<hfields>`,
#            `body` is a defined hfield). Standards-backed.
#   ios      `sms:&body=` — NOT RFC 5724 and not documented by Apple. It is
#            a de-facto convention (pre-iOS-8 the community form was
#            `sms:;body=`). Same epistemic status as `x-safari-`: widely
#            used, undocumented, could change.
#   unknown  None. A wrong separator can open Messages with an EMPTY body,
#            which is worse than not offering the option at all.
#
# The body carries the full handoff URL, so session continuity survives
# the trip exactly as it does through the button.

def sms_body(target_url) -> str:
    """The text that lands in the compose sheet. It has to make sense to
    someone reading it later with no memory of tapping this, so it says
    what the link is and what tapping it does."""
    return ("Your DailyNest sign-in link. Tap it to finish signing in "
            "from your normal browser: " + (target_url or '').strip())


def sms_compose_url(target_url, platform):
    """Build the `sms:` compose-sheet URL, or None when we can't.

    No recipient on purpose: the sheet opens with the To: field empty so
    she picks herself (or anyone), instead of us guessing a number we
    don't have.
    """
    url = (target_url or '').strip()
    if not url.lower().startswith('https://'):
        return None

    if platform == 'ios':
        sep = '&'
    elif platform == 'android':
        sep = '?'
    else:
        return None

    return 'sms:' + sep + 'body=' + quote(sms_body(url), safe='')


def sms_label() -> str:
    return 'Text myself the link instead'


def sms_help() -> str:
    """Honest about the cost. It is visibly not one tap, and overselling
    it here would be the same small lie as a button that does nothing."""
    return ("Takes an extra step (send the text, then tap the link in "
            "Messages), but it works with any browser.")


# -------------------------------------------- session carry-across
# Safari has a completely separate cookie jar from the Instagram webview.
# Everything in the Flask session is GONE the moment she lands. These are
# the pre-auth keys that are actually read later (auth.handle_oauth_callback
# and the checkout helpers), carried as query params and re-hydrated on
# arrival.
#
#   (session key, query param, max length)
#
# DELIBERATELY NOT CARRIED, with reasons:
#   fb_events            base.html pops this on every render, and the login
#                        page extends base.html, so it is already drained by
#                        the time she can see the escape button. Carrying it
#                        would risk double-firing a Meta conversion event.
#   next                 set to a full request.url by auth.login_required and
#                        never read for redirecting (only for copy). Carrying
#                        a URL we'd later redirect to is an open-redirect
#                        shape for no benefit; `hz` below carries the copy
#                        hint instead.
#   oauth_login_hint /   these are email addresses. PII does not go in a URL
#   demo_funnel_email    that lands in webserver + proxy logs. The demo-funnel
#                        conversion link is done by email lookup at callback
#                        time anyway (auth.py), so nothing is lost.
#   dn_authed / remember cookies, not session. Both are absent in Safari by
#                        definition and re-issued on the next successful auth.
CARRY_KEYS = (
    ('signup_cohort', 'hc', 60),
    ('signup_plan', 'hp', 20),
    ('signup_cadence', 'hd', 20),
    ('utm_source', 'us', 120),
    ('utm_medium', 'um', 120),
    ('utm_campaign', 'ug', 120),
    ('utm_content', 'ut', 120),
    ('landing_path', 'hl', 200),
    ('referer_url', 'hr', 300),
    ('referrer_id', 'hi', 64),
    ('demo_funnel_conversion_briefing', 'hb', 4),
)

# Marker param. Its presence (not the flag) is what triggers re-hydration,
# so flipping the flag off between her tap and her arrival can't strand an
# in-flight handoff without its attribution.
MARKER = 'dnh'

# Which app she escaped FROM, for the funnel counters.
APP_PARAM = 'hg'

# "she was a returning user in the webview" — carried because the copy
# branch on /auth/login reads dn_authed/remember cookies that Safari does
# not have, so without this a customer of six months gets the first-time
# "Connect your Gmail to get started" pitch.
RETURNING_PARAM = 'hz'


def carry_params(session_like, app_name='', is_returning=False,
                 referral_code=None) -> dict:
    """Build the query params for the handoff URL from the current
    session. Empty values are omitted so the URL stays short."""
    out = {MARKER: '1'}
    if app_name:
        out[APP_PARAM] = app_name[:24]
    if is_returning:
        out[RETURNING_PARAM] = '1'
    for key, param, cap in CARRY_KEYS:
        val = (session_like or {}).get(key)
        if val is None or val == '':
            continue
        out[param] = str(val)[:cap]
    if referral_code:
        # The signed /r/<code> form, never the raw user_id from the
        # dn_ref cookie. A raw id in a URL is a forgeable referral-credit
        # grant; the HMAC code is exactly as trustworthy as the referral
        # link she originally clicked, and no more.
        out['hk'] = referral_code[:120]
    return out


_ALLOWED_PLAN = ('monthly', 'household', 'annual')
_ALLOWED_CADENCE = ('monthly', 'annual')


def rehydrate(args, session_like) -> list:
    """Write carried params back into the session on arrival in the real
    browser. Returns the list of session keys restored, for logging.

    `args` is anything with .get (request.args). Values are attacker-
    controllable, so plan/cadence are whitelisted and everything is
    length-capped. The blast radius of the rest is a visitor mislabelling
    their own attribution, which they can already do by editing utm params
    on the landing page.
    """
    restored = []
    for key, param, cap in CARRY_KEYS:
        raw = (args.get(param) or '').strip()
        if not raw:
            continue
        val = raw[:cap]
        if key == 'signup_plan' and val.lower() not in _ALLOWED_PLAN:
            continue
        if key == 'signup_cadence' and val.lower() not in _ALLOWED_CADENCE:
            continue
        if key == 'demo_funnel_conversion_briefing':
            if val not in ('1', '2', '3'):
                continue
            val = int(val)
        session_like[key] = val
        restored.append(key)
    return restored
