"""Email-first signup: the pieces that are not Flask routes.

She types an address, adds her kids, picks a time, and only then connects
Gmail from a link we mail her. Google moves to the END of signup because the
Instagram in-app browser cannot see her saved Google password, and that is
where most ad clicks die.

What lives here:

  * address normalization, so "  Parent@Example.COM " and "parent@example.com"
    are one account and not two;
  * the `pending:` placeholder google_id, because users.google_id is TEXT
    UNIQUE NOT NULL on both backends and rebuilding that table is a worse risk
    than parking a placeholder in it;
  * two rate limiters, because /start does two separable dangerous things
    (creates an account, and mails a stranger's address on our sending domain)
    and one counter cannot bound both.

Deliberately no Flask import: this module is unit-testable without a request.
"""

import re
import threading
import time
import uuid
from collections import deque


# ---------------------------------------------------------------- addresses

# Deliberately permissive, and deliberately not RFC 5322. The only jobs here
# are (a) reject obvious junk before we mail it, (b) reject anything with
# whitespace or a control character, which is what would let a typed address
# become a header-injection vector downstream. Anything that passes and is
# still undeliverable bounces at Resend, which is the correct place for that
# to be discovered.
_EMAIL_RE = re.compile(r'^[^@\s;,<>"]{1,64}@[A-Za-z0-9]([A-Za-z0-9.-]{0,251})\.[A-Za-z]{2,24}$')


def normalize_email(raw) -> str:
    """Lowercased, trimmed address, or '' if it isn't usable.

    Lowercasing is what makes the three collision cases in /start actually
    collide: users.email is UNIQUE, so a capitalized retype that slipped past
    would either create a second account or hit a constraint error and look
    like the product is broken.
    """
    if not raw or not isinstance(raw, str):
        return ''
    addr = raw.strip().strip('<>').lower()
    if len(addr) > 254:
        return ''
    if not _EMAIL_RE.match(addr):
        return ''
    return addr


# ---------------------------------------------------- the pending google_id

PENDING_PREFIX = 'pending:'


def placeholder_google_id() -> str:
    """A google_id for an account with no Google account yet.

    UNIQUE per call (uuid4), so two people signing up in the same second
    cannot collide on the users.google_id constraint. auth.user_is_claimed is
    the single reader that decides what this shape means; it treats any
    google_id starting with `pending:` as unclaimed, and it was written before
    this function existed precisely so the two could not drift.
    """
    return f"{PENDING_PREFIX}{uuid.uuid4()}"


# ------------------------------------------------------------ rate limiting
# Same shape as inapp_browser.reserve_sms_send, including the property that
# cost that function a rewrite: A REFUSED REQUEST ALLOCATES NOTHING. Every cap
# is read with .get() before any bucket is created, so only a GRANT can grow
# these maps, and grants are bounded by the global cap. The earlier SMS
# version used .setdefault() ahead of a later check, which let an attacker who
# had already burned their own quota allocate a fresh bucket per refusal
# forever (measured: 170MB over 200,000 refusals, zero messages sent). One
# gunicorn sync worker, so in-process counting is the whole fleet.
#
# TWO limiters, because /start does two different dangerous things:
#
#   ATTEMPTS bound ACCOUNT CREATION. A typed address that has no account
#   creates a row. That is cheap for the attacker and permanent for us, and it
#   happens on the path where we deliberately send NO mail, so the send
#   limiter never sees it.
#
#   SENDS bound MAIL TO A STRANGER. Every real send goes through
#   reserve_signup_send: the /start branch that mails an existing account, the
#   post-schedule send, and the resend button. The per-address cap is the one
#   that matters, because the address is chosen by the sender and the person
#   who receives the mail is not the person who asked for it.

SIGNUP_ATTEMPTS_PER_IP_PER_HOUR = 10
SIGNUP_ATTEMPTS_GLOBAL_PER_HOUR = 300

# Three per address per hour covers the honest worst case: the /start send,
# one resend when the first is slow, and one more when she gives up and hits
# it again. It does not cover a harassment campaign, which is the point.
SIGNUP_SENDS_PER_EMAIL_PER_HOUR = 3
SIGNUP_SENDS_PER_IP_PER_HOUR = 5
SIGNUP_SENDS_GLOBAL_PER_HOUR = 60

SIGNUP_RATE_WINDOW_SECONDS = 3600
_MAP_SOFT_MAX = 5000

_LOCK = threading.Lock()
_ATTEMPT_IP_HITS = {}
_ATTEMPT_GLOBAL_HITS = deque()
_SEND_EMAIL_HITS = {}
_SEND_IP_HITS = {}
_SEND_GLOBAL_HITS = deque()


def _prune(dq, cutoff):
    while dq and dq[0] < cutoff:
        dq.popleft()


def _evict(mapping, cutoff):
    """Caller holds _LOCK. Checks each bucket's NEWEST hit, which is O(1) and
    needs no pruning pass."""
    if len(mapping) <= _MAP_SOFT_MAX:
        return
    for k in [k for k, dq in mapping.items() if not dq or dq[-1] < cutoff]:
        mapping.pop(k, None)


def reserve_signup_attempt(ip, now=None):
    """Claim one /start submission. Returns (ok, reason) with reason in
    ('global', 'ip').

    Fails CLOSED: a missing or unusable IP counts against a shared 'unknown'
    bucket rather than being waved through.
    """
    now = time.time() if now is None else now
    cutoff = now - SIGNUP_RATE_WINDOW_SECONDS
    ip_key = (ip or '').strip() or 'unknown'
    with _LOCK:
        _prune(_ATTEMPT_GLOBAL_HITS, cutoff)
        if len(_ATTEMPT_GLOBAL_HITS) >= SIGNUP_ATTEMPTS_GLOBAL_PER_HOUR:
            return False, 'global'
        ip_hits = _ATTEMPT_IP_HITS.get(ip_key)
        if ip_hits is not None:
            _prune(ip_hits, cutoff)
            if len(ip_hits) >= SIGNUP_ATTEMPTS_PER_IP_PER_HOUR:
                return False, 'ip'
        _evict(_ATTEMPT_IP_HITS, cutoff)
        if ip_hits is None:
            ip_hits = _ATTEMPT_IP_HITS.setdefault(ip_key, deque())
        ip_hits.append(now)
        _ATTEMPT_GLOBAL_HITS.append(now)
        return True, ''


def reserve_signup_send(ip, email, now=None):
    """Claim one outbound signup email. Returns (ok, reason) with reason in
    ('global', 'email', 'ip').

    Called at EVERY send point. The post-schedule send is included on purpose:
    reaching it needs a signup session, but a signup session can be opened
    against an address its holder does not own, so without a cap here one
    session could mail a stranger's inbox in a loop.
    """
    now = time.time() if now is None else now
    cutoff = now - SIGNUP_RATE_WINDOW_SECONDS
    ip_key = (ip or '').strip() or 'unknown'
    email_key = (email or '').strip().lower() or 'unknown'
    with _LOCK:
        _prune(_SEND_GLOBAL_HITS, cutoff)
        if len(_SEND_GLOBAL_HITS) >= SIGNUP_SENDS_GLOBAL_PER_HOUR:
            return False, 'global'
        email_hits = _SEND_EMAIL_HITS.get(email_key)
        if email_hits is not None:
            _prune(email_hits, cutoff)
            if len(email_hits) >= SIGNUP_SENDS_PER_EMAIL_PER_HOUR:
                return False, 'email'
        ip_hits = _SEND_IP_HITS.get(ip_key)
        if ip_hits is not None:
            _prune(ip_hits, cutoff)
            if len(ip_hits) >= SIGNUP_SENDS_PER_IP_PER_HOUR:
                return False, 'ip'
        # Granted. Only now does anything get stored.
        _evict(_SEND_EMAIL_HITS, cutoff)
        _evict(_SEND_IP_HITS, cutoff)
        if email_hits is None:
            email_hits = _SEND_EMAIL_HITS.setdefault(email_key, deque())
        if ip_hits is None:
            ip_hits = _SEND_IP_HITS.setdefault(ip_key, deque())
        email_hits.append(now)
        ip_hits.append(now)
        _SEND_GLOBAL_HITS.append(now)
        return True, ''


def reset_signup_rate_limits():
    """TEST SEAM. Production never calls this."""
    with _LOCK:
        _ATTEMPT_IP_HITS.clear()
        _ATTEMPT_GLOBAL_HITS.clear()
        _SEND_EMAIL_HITS.clear()
        _SEND_IP_HITS.clear()
        _SEND_GLOBAL_HITS.clear()


# ------------------------------------------------------------- screen copy
# Kept out of the templates so the tests can assert on the sentence a parent
# reads, not on markup. DailyNest voice: calm, plain, contractions fine, no em
# dashes, no exclamation stacks.

START_HEADLINE_LEAD = "Let's start with"
START_HEADLINE_EM = "your email."
START_SUB = ("No password to make up. We'll set up your kids and your time "
             "first, then connect your inbox from a link we send you.")
START_PLACEHOLDER = 'you@example.com'
START_BUTTON = 'Continue'
START_BAD_EMAIL = "That doesn't look like an email address. Try again?"
# Says nothing about whether the address is busy, on purpose: at this point we
# may have just discovered an account exists, and telling a stranger that is a
# free account-enumeration oracle.
START_RATE_LIMITED = ("We're seeing a lot of signups from here right now. "
                      "Give it a few minutes and try again.")

# ------------------------------------------------------- the connect fork
# The screen after the schedule step, and the reason it is a FORK and not a
# redirect: mailing her a link is the right answer inside Instagram, where the
# Google button cannot see her saved password, and the wrong answer everywhere
# else, where she can connect in one tap and a trip to her inbox is friction we
# invented.
#
# BOTH OPTIONS ALWAYS RENDER. The device decides only which one leads. A
# device-RESTRICTED screen would be worse than the forced detour it replaces:
# our detection is deliberately conservative (named apps only), so every miss
# would strand someone in the webview with no way out, and every false positive
# would deny a laptop the one-tap path for no reason.

CONNECT_CHOICE_HEADLINE_LEAD = 'One last step.'
CONNECT_CHOICE_HEADLINE_EM = 'Connect your Gmail.'
CONNECT_CHOICE_SUB = ("Your kids and your time are saved. Connecting Gmail is "
                      "what turns them into a daily briefing.")

# The address is printed on this screen either way. These two lines say WHAT it
# is and offer a way to fix it, and the direct path is why they exist: the
# mailed link proved she can read the address she typed, so a typo corrected
# itself ("I never got the link"). Connecting here proves nothing, and
# users.email is the first briefing recipient, so an unnoticed typo would send
# her briefing, with her kids' names in it, to a stranger within moments and
# keep going every day. The realistic case is a typo rather than malice, so the
# fix is proportionate: name the destination, and let her go back.
CONNECT_CHOICE_DESTINATION = 'Your briefing will go to'
CONNECT_CHOICE_DESTINATION_FIX = 'Wrong address? Change it.'

CONNECT_CHOICE_GOOGLE = 'Continue with Google'
CONNECT_CHOICE_EMAIL = 'Email me the link instead'

# In-app wording for the same two buttons. "Connect here anyway" does not shame
# the choice on purpose: plenty of people are already signed in to Google
# inside the app and will sail straight through, and telling those people they
# picked wrong would be both rude and false.
CONNECT_CHOICE_EMAIL_INAPP = 'Email me the link'
CONNECT_CHOICE_GOOGLE_INAPP = 'Connect here anyway'
CONNECT_CHOICE_INAPP_SECONDARY = ("Already signed in to Google? This works "
                                  "fine too.")

# The one place naming what we do is right rather than creepy: it names a
# LIMIT. Everything else on this screen says what she gets.
CONNECT_CHOICE_PERMISSION = ("Read only. We never send mail from your account, "
                             "and you can disconnect anytime.")

CHECK_EMAIL_HEADLINE_LEAD = 'Check your email.'
CHECK_EMAIL_HEADLINE_EM = "One tap and you're set."
CHECK_EMAIL_BODY = ("We sent a link to connect your inbox. Open it from your "
                    "phone's mail app and Google will sign you in, no "
                    "password needed.")
CHECK_EMAIL_SPAM_NOTE = ("Nothing yet? Give it a minute, then check your spam "
                         "folder.")
CHECK_EMAIL_RESEND = 'Send it again'
CHECK_EMAIL_WRONG = 'Wrong address?'
RESEND_DONE = "Sent. Check your inbox."
RESEND_RATE_LIMITED = ("We just sent one. Give it a minute, then check your "
                       "spam folder.")
