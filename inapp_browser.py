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

  iOS      None. No button at all. We shipped `x-safari-https://...`; the
           founder tested it on a real iPhone (iOS 26.5.2, then again with
           Safari set as her default) and it silently did nothing both
           times. See escape_url for the full note. iOS gets
           `escape_instructions()` as the primary affordance instead,
           because Instagram's own menu is a real control that works.
  Android  `intent://...#Intent;scheme=https;...;end` with the BROWSABLE
           category and NO package pin, so the OS opens the user's own
           default browser (Chrome, Samsung Internet, Firefox) rather
           than failing when Chrome is absent. `S.browser_fallback_url`
           keeps a failed intent on a real page instead of an error.
  unknown  None. Instructions only. Never render a button we can't
           make do something.

`sms_compose_url()` built a client-side `sms:` compose sheet for her to
text HERSELF the link. NOTHING RENDERS IT as of 2026-07-31 — the founder
cut the screen to three options and this was the fourth. It is kept,
unrendered and still unit-tested, because the server-sent text below is
the strictly better version of the same idea and this is the fallback if
that one ever has to come down. See the block comment above it.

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
import secrets
import threading
import time
from collections import deque, namedtuple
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


# Instagram and Facebook (including Messenger) in-app browsers. Google
# sign-in is clunky there because the webview has its own cookie jar and
# cannot see the saved Google password. Those visitors get the email-link
# /start path. Chrome, Safari, and Google Search do not.
META_INAPP_APPS = frozenset({'Instagram', 'Facebook'})


def is_meta_inapp(user_agent) -> bool:
    """True only for Instagram/Facebook in-app browsers.

    TikTok/Snapchat/etc. are still in-app, but Search traffic does not
    come from them, and the rec that rerouted the homepage is scoped to
    the Meta webviews that actually broke OAuth. Fail-open: junk UA is
    a normal browser.
    """
    result = detect(user_agent)
    return bool(result.is_inapp and result.app_name in META_INAPP_APPS)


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
        # NO BUTTON ON iOS, AND THIS IS NOT AN OVERSIGHT. Do not "restore"
        # x-safari-, and do not swap in x-web-search:// or googlechrome://
        # hoping one of them lands.
        #
        # We shipped `x-safari-https://…` here. Founder tested it on a real
        # iPhone, iOS 26.5.2, inside Instagram: the button did NOTHING. She
        # then set Safari as her default browser and retested: STILL
        # NOTHING. The URL we generated was correctly formed, so this is
        # not a construction bug. `x-safari-` is undocumented by Apple and
        # appears to be closed or blocked on current iOS, at least from
        # inside Instagram's webview.
        #
        # A button that silently does nothing is worse than no button: she
        # taps it, nothing happens, and she concludes the product is
        # broken. And we cannot verify any replacement scheme from here, so
        # guessing another one just ships the same failure with a different
        # prefix.
        #
        # The path that DOES work on iOS is escape_instructions() below,
        # because it drives Instagram's own menu instead of the OS. With
        # this returning None the template drops the button entirely and
        # promotes those instructions to the primary affordance.
        return None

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
    """Button text, founder's own words 2026-07-31: "Open in external
    browser".

    Deliberately names no browser on either platform. On Android the
    intent opens whatever her default is, so "Safari" would be a lie; on
    iOS the x-safari- scheme silently does nothing when Safari is not her
    default, so naming Safari there is a promise the button can't keep.
    The platform-specific escape_instructions() below still name the app
    she should look for, which is the place that naming helps.
    """
    return 'Open in external browser'


def escape_reason(app_name) -> str:
    """One line, and it has to say WHY. A bare 'Open in external browser'
    with no reason reads as a broken site."""
    # 2026-08-01: was "{app}'s browser can't see your saved Google
    # password." True, but it led with our limitation and made the screen
    # read as an apology. Lead with what she gets instead; the instruction
    # line below carries the how.
    who = app_name or 'this app'
    return f"Sign in faster outside {who}."


def escape_promise(can_text=False) -> str:
    """The line under the reason, and it points at whichever escape is the
    hero of the screen right now.

    TOOK `platform` UNTIL 2026-07-31 AND IGNORED IT. The argument was dead
    (no browser can be named on either platform, same reasoning as
    escape_label), and the thing this line actually has to track is not the
    OS, it's which affordance renders first. So the parameter was replaced
    rather than deleted: `can_text` is True exactly when the phone form is
    on the screen (INAPP_SMS_HANDOFF_ENABLED).

    Why the split matters: the texted link is the RELIABLE escape, because
    a link tapped in Messages opens whatever her default browser is. The
    x-safari- button silently no-ops when Safari isn't her default, which
    is the founder's own phone. When the form is up we point at it; when
    it's down, pointing at it would be pointing at nothing.
    """
    if can_text:
        return "We'll text you a link that opens in your normal browser."
    # 2026-08-01: was "Open this in your regular browser and signing in is
    # usually one tap." Cut because the instruction line below it already
    # says where to tap, and saying it twice in different words was most of
    # what made this screen read as an apology rather than a direction.
    return ''


def escape_instructions(platform, app_name='') -> str:
    """Always rendered. On Android it's the fallback under a button that
    usually works; on iOS it IS the escape, because escape_url returns None
    there (see the note in escape_url).

    THE TWO LINES ARE WRITTEN IN DIFFERENT REGISTERS ON PURPOSE. Android
    opens with "Nothing happened?" because it's catching a button that
    misfired. iOS can't: there is no button above it to have failed, so the
    same opener would be answering a question she never asked. It leads
    with the instruction instead.

    iOS names the control the way INSTAGRAM names it. The menu item reads
    "Open in external browser", not "Open in Safari", and her default
    browser may well not be Safari, so saying Safari sends her looking for
    a row that isn't there.

    Its second sentence pays off escape_reason (her password IS over
    there), NOT escape_promise. With the phone form down, the promise line
    sits two lines above this one and already says "one tap"; saying it
    again here reads as filler.
    """
    if platform == 'android':
        return ("Nothing happened? Tap the three dots at the top of this "
                "screen, then Open in browser.")
    if platform == 'ios':
        # 2026-08-01: was three sentences that re-explained the reason line
        # and the promise line. Founder on seeing it live: "this is
        # embarrassing." It read as the product apologizing for itself and
        # then assigning homework. One instruction, no apology.
        # No literal dots here: the template renders a styled ••• glyph
        # immediately before this string, so repeating them reads twice.
        return "at the top right, then Open in external browser."
    return ("Copy this page's link and paste it into Safari or Chrome, "
            "then sign in there.")


# ------------------------------------------------- text-myself escape
# NOT RENDERED ANYWHERE. Founder, 2026-07-31, after seeing four things on
# one screen: the sign-in screen shows exactly three, and this is not one
# of them. The server-sent text further down does the same job without
# asking her to compose and send a message to herself, so this lost. Kept
# unrendered rather than deleted because it is the only escape with no
# backend and no cost, which is what we would want back if the Twilio one
# ever has to be switched off. To restore: pass sms_url/sms_label/
# sms_help back into the template context in
# web_server._inapp_login_treatment and re-add the block to
# templates/_inapp_escape.html.
#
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


# --------------------------------------------- server-sent handoff text
# THIRD escape, and the only one with a backend. Founder ask 2026-07-31,
# after looking at how Ollie AI onboards: stop trying to defeat the
# webview with OS tricks and just move the conversation to a real text
# thread. She types her number, WE text her the handoff link from our own
# Twilio number, she taps it in Messages and lands in her real browser.
#
# WHAT TRAVELS. The same URL the Safari button points at, and nothing
# more. It carries attribution (utm/cohort/landing path), a copy hint,
# and the HMAC-signed referral code — no session, no token, no auth of
# any kind. Tapping it lands her on /auth/login where she still does
# Google OAuth normally. That is what makes it safe to put in an SMS,
# which is neither encrypted end-to-end nor delivered only to the handset.
#
# ABUSE IS THE DESIGN CONSTRAINT. This is the first endpoint that can
# send a real text to a number a stranger typed, on our bill and against
# our number's carrier reputation. Its own flag, its own rate limits, and
# nothing is persisted about the number.

def sms_handoff_enabled() -> bool:
    """INAPP_SMS_HANDOFF_ENABLED. Default OFF, read at call time.

    Deliberately SEPARATE from INAPP_BROWSER_HANDOFF: the banner's other
    two escapes are a link and an `sms:` href with no abuse surface and
    are already live. This one spends money at a stranger's request, so
    it gets a kill switch that can be flipped without taking the banner
    down with it.
    """
    v = (os.environ.get('INAPP_SMS_HANDOFF_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def sms_handoff_body(target_url) -> str:
    """The text we actually send. Says what the link is, what tapping it
    does, and how to make us stop. STOP sits before the URL so no client
    swallows it into the link.

    THE URL IS PROSE HERE, so it carries NOTHING but `dnh=1&ht=<token>`.
    See the SMS HANDOFF TOKEN block below for why sanitizing the params
    instead was the wrong answer twice running.

    ONE SEGMENT, and the length is now CONSTANT because the token is
    fixed-width. "DailyNest sign-in link. Tap it to finish signing in
    from your normal browser." said sign-in twice and came to 164 with
    the URL, four over the 160-char GSM-7 boundary — every send billed as
    two. STOP still sits before the URL so no client swallows it into the
    link. If you edit this line, re-check the total; the guard is
    tests/test_inapp_sms_handoff.py::test_the_body_fits_in_one_sms_segment.
    """
    return ("DailyNest: tap this to finish signing in from your normal "
            "browser. Reply STOP to opt out. "
            + (target_url or '').strip())


def sms_handoff_label() -> str:
    return 'Text me the sign-in link'


def sms_handoff_note() -> str:
    """Under the field. It has to be obvious this sends a real text to a
    real phone, because the other two escapes don't leave the device."""
    return ("We'll send one text with your sign-in link. Nothing else, "
            "and we won't save your number.")


def sms_handoff_placeholder() -> str:
    return 'Your phone number'


def sms_handoff_button() -> str:
    return 'Text it to me'


SMS_HANDOFF_SENT = 'Sent. Check your texts.'
SMS_HANDOFF_BAD_NUMBER = "That doesn't look like a US number. Try again?"
# Both of these used to say "one of the options above", which stopped
# being true when the screen went to three options: above the form there
# is now one button, and on an unrecognised platform there isn't even
# that (escape_url returns None and we render instructions only). So they
# point at the OUTCOME she wants instead of at an affordance that may not
# be on her screen.
SMS_HANDOFF_RATE_LIMITED = ("Too many tries. Wait a bit, or open this page in "
                            "your browser instead.")
SMS_HANDOFF_FAILED = ("We couldn't text that number. Open this page in your "
                      "browser instead.")


# ------------------------------------------------ handoff rate limiting
# Two independent caps, because they stop different attacks. Per-IP stops
# one actor burning our balance. Per-PHONE stops many actors (or one
# behind a proxy pool) pointing this at a single victim's handset, which
# per-IP alone does nothing about. The global cap is the backstop for
# anything both of them miss. Same in-process shape as
# paste_demo.reserve_parse; one gunicorn sync worker, so in-process
# counting is the whole fleet.

# ONE per destination number per hour. She needs exactly one text; three
# was a 72-a-day harassment budget against a stranger's handset whose only
# backstop was the victim knowing to reply STOP (review, 2026-07-31). A
# second send costs the real use case nothing, because the first one
# already arrived.
SMS_SENDS_PER_PHONE_PER_HOUR = 1
SMS_SENDS_PER_IP_PER_HOUR = 5
SMS_SENDS_GLOBAL_PER_HOUR = 30
SMS_RATE_WINDOW_SECONDS = 3600
_SMS_MAP_SOFT_MAX = 5000

_SMS_LOCK = threading.Lock()
_SMS_IP_HITS = {}
_SMS_PHONE_HITS = {}
_SMS_GLOBAL_HITS = deque()


def _sms_prune(dq, cutoff):
    while dq and dq[0] < cutoff:
        dq.popleft()


def _sms_evict(mapping, cutoff):
    """Caller holds _SMS_LOCK. Drops buckets whose NEWEST hit has aged
    out — checking the newest is O(1) and needs no pruning pass, which is
    the bug paste_demo._evict_expired had to fix."""
    if len(mapping) <= _SMS_MAP_SOFT_MAX:
        return
    for k in [k for k, dq in mapping.items() if not dq or dq[-1] < cutoff]:
        mapping.pop(k, None)


def reserve_sms_send(ip, phone, now=None):
    """Claim one send slot. Returns (ok, reason) with reason in
    ('global', 'phone', 'ip') on refusal.

    Records the hit ONLY when granted, so a refused request doesn't
    deepen its own hole. Fails CLOSED: an unusable IP counts against a
    shared 'unknown' bucket rather than being waved through.

    A REFUSED REQUEST ALLOCATES NOTHING. Every cap is checked with .get()
    before any bucket is created, so the only thing that can grow these
    maps is a GRANT, and grants are capped at SMS_SENDS_GLOBAL_PER_HOUR.
    The first version used .setdefault() for the phone bucket ahead of the
    IP check: an attacker who had already burned their own 5/hour then
    POSTed fresh numbers forever, each one permanently allocating a bucket
    that eviction never reached because eviction only ran on the grant
    path. Review measured 170MB retained over 200,000 refusals, for zero
    texts sent and zero cost to the attacker. One gunicorn worker, so that
    is an outage, not a leak.
    """
    now = time.time() if now is None else now
    cutoff = now - SMS_RATE_WINDOW_SECONDS
    ip_key = (ip or '').strip() or 'unknown'
    phone_key = (phone or '').strip() or 'unknown'
    with _SMS_LOCK:
        _sms_prune(_SMS_GLOBAL_HITS, cutoff)
        if len(_SMS_GLOBAL_HITS) >= SMS_SENDS_GLOBAL_PER_HOUR:
            return False, 'global'
        phone_hits = _SMS_PHONE_HITS.get(phone_key)
        if phone_hits is not None:
            _sms_prune(phone_hits, cutoff)
            if len(phone_hits) >= SMS_SENDS_PER_PHONE_PER_HOUR:
                return False, 'phone'
        ip_hits = _SMS_IP_HITS.get(ip_key)
        if ip_hits is not None:
            _sms_prune(ip_hits, cutoff)
            if len(ip_hits) >= SMS_SENDS_PER_IP_PER_HOUR:
                return False, 'ip'
        # Granted. Only now does anything get stored.
        _sms_evict(_SMS_PHONE_HITS, cutoff)
        _sms_evict(_SMS_IP_HITS, cutoff)
        if phone_hits is None:
            phone_hits = _SMS_PHONE_HITS.setdefault(phone_key, deque())
        if ip_hits is None:
            ip_hits = _SMS_IP_HITS.setdefault(ip_key, deque())
        phone_hits.append(now)
        ip_hits.append(now)
        _SMS_GLOBAL_HITS.append(now)
        return True, ''


def reset_sms_rate_limits():
    """TEST SEAM. Production never calls this."""
    with _SMS_LOCK:
        _SMS_IP_HITS.clear()
        _SMS_PHONE_HITS.clear()
        _SMS_GLOBAL_HITS.clear()


# ----------------------------------------------- the SMS handoff token
# THE SMS URL CARRIES NOTHING BUT AN OPAQUE ID. Not the attribution, not
# a narrowed subset of it, not a sanitized version of it. `dnh=1&ht=…`
# and that is the whole query string.
#
# We arrived here by getting it wrong twice, and the shape of both
# mistakes is why the params cannot ride at all:
#
#   Round 1  `referer_url` (raw HTTP Referer, 300 chars) rode into the
#            body verbatim. Fix: drop it, sanitize the rest.
#   Round 2  the sanitizer held, but the model behind it did not. The
#            claim was "landing_path has one writer and it takes a
#            hardcoded literal". FALSE: rehydrate() below is a SECOND
#            writer, it assigns straight from the query string, and
#            _inapp_arrival reaches it on any GET carrying dnh=1 with no
#            flag required. So an attacker primes their OWN session with
#            one GET, then POSTs a stranger's number, and review drove
#            exactly that through real HTTP:
#              GET  /auth/login?dnh=1&hl=/YOUR-ACCOUNT-IS-LOCKED-CALL-…
#              POST /auth/inapp-send-link  -> that string, texted.
#
# Every carried key is reachable that way, not just landing_path. The
# lesson is not "sanitize harder": it is that ANY value chosen by the
# sender and rendered into a message delivered to someone else is a
# publishing surface on our verified number, and the only reliable
# defence is to publish nothing.
#
# The params live here instead, server-side, keyed by a random token.
#
# NOT SINGLE-USE, deliberately. iMessage and several carriers fetch a URL
# to build a link preview, which would consume a one-shot token before
# she ever taps it and cost her the attribution the token exists to
# preserve. Reads are idempotent until the TTL expires.
#
# NOT SECURITY-SENSITIVE, also deliberately. A token grants no access; it
# resolves to attribution and nothing else. A guessed or expired token
# means an unattributed signup, which is why every miss fails open to no
# attribution rather than erroring.

SMS_TOKEN_PARAM = 'ht'
# Generous next to the seconds-to-minutes she actually needs, because
# carrier delivery can lag and the only cost of a longer window is a
# slightly larger map. The map is bounded by the global SEND cap, not by
# this number.
SMS_TOKEN_TTL_SECONDS = 900
# Belt and braces on top of that bound. Minting stops rather than growing
# past this; an unattributed send beats an unbounded map.
SMS_TOKEN_MAX = 200
_SMS_TOKEN_BYTES = 16

_SMS_TOKENS = {}
_SMS_TOKEN_LOCK = threading.Lock()


def _sweep_sms_tokens(now):
    """Caller holds _SMS_TOKEN_LOCK."""
    for k in [k for k, v in _SMS_TOKENS.items()
              if now - v['created'] > SMS_TOKEN_TTL_SECONDS]:
        _SMS_TOKENS.pop(k, None)


def mint_sms_token(params, now=None) -> str:
    """Stash `params` and return the opaque id that stands for them.

    Returns '' when the map is full, which the caller treats as "send it
    without attribution" rather than as a failure.

    MINT ONLY AFTER reserve_sms_send HAS GRANTED. Minting before the cap
    check would rebuild, in this map, the exact allocate-on-refusal leak
    that reserve_sms_send had to be rewritten to remove.
    """
    now = time.time() if now is None else now
    with _SMS_TOKEN_LOCK:
        _sweep_sms_tokens(now)
        if len(_SMS_TOKENS) >= SMS_TOKEN_MAX:
            print('[inapp] sms token map full, sending without attribution')
            return ''
        token = secrets.token_urlsafe(_SMS_TOKEN_BYTES)
        _SMS_TOKENS[token] = {'created': now, 'params': dict(params or {})}
        return token


def resolve_sms_token(token, now=None):
    """Params for `token`, or None if unknown or expired.

    Read-only and repeatable: a link-preview fetch must not burn it.
    """
    now = time.time() if now is None else now
    key = (token or '').strip()[:64]
    if not key:
        return None
    with _SMS_TOKEN_LOCK:
        _sweep_sms_tokens(now)
        entry = _SMS_TOKENS.get(key)
        return dict(entry['params']) if entry else None


def sms_token_count():
    with _SMS_TOKEN_LOCK:
        return len(_SMS_TOKENS)


def reset_sms_tokens():
    """TEST SEAM. Production never calls this."""
    with _SMS_TOKEN_LOCK:
        _SMS_TOKENS.clear()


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
#   gads_events          same drain as fb_events; carrying it would
#                        double-fire a Google Ads conversion.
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
