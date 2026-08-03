"""Missing-grades collection flow (roadmap item 3, 2026-08-03).

~20 May-cohort parents signed up before grade became a required onboarding
field, so 39 kids have no grade and the grade-scope sibling resolution +
the school-tier wrong-grade filter are inert for them. This module owns the
one-tap mechanics: the signed per-kid grade links that go into the ask
email and the fixup page, plus the flag for the dashboard prompt card.

BUILT TO APPROVAL: nothing in this build sends anything on its own. The
founder approves copy + send list, then /admin/send-grade-ask?...&execute=1
sends ONE parent's email at a time. No cron, no drip hook.

Token threat model mirrors digest_sender.signed_unhide_url (HMAC over
SECRET_KEY, 32 hex chars), with two additions this flow needs:

  - EXPIRY. The signed payload carries a mint timestamp and verification
    refuses tokens older than GRADE_ASK_TTL_DAYS (30). The other digest
    tokens live forever; a link that can WRITE a kid's grade from a
    forwarded email should not. Fix links minted on the landing page
    inherit the ORIGINAL ask token's ts, so the window is a ceiling, not
    renewable.
  - MODE. 'ask' (minted into the email) vs 'fix' (minted on the landing
    page's correction row) records where a link came from; it is inside
    the signed payload so the two can't be forged into each other. Mode
    does NOT gate the write anymore — an earlier design refused an 'ask'
    write over a different non-NULL grade, but that inverted precedence
    (an earlier unattended write out-ranked a later human tap). Today the
    protection is structural instead: NO token writes on a GET. Every
    link lands on a confirm page that states what we have on file, and
    only its POST writes — so a stale or conflicting link shows the
    conflict to a human, and the human's explicit choice wins.

The grade vocabulary is K-12 only (GRADE_KEYS); each key round-trips
through web_server._admin_grade_to_fields at write time so this flow
shares the existing grade-normalization rules instead of duplicating them.
"""
import hashlib
import hmac
import os
import time

GRADE_ASK_TTL_DAYS = 30
# One-day tolerance for clock skew on the future side; a token "minted in
# the future" beyond this is treated as forged.
_FUTURE_SKEW_SECONDS = 24 * 3600

# The tappable vocabulary, K through 12. Keys appear in URLs and in the
# signed payload; labels are what the pill renders.
GRADE_KEYS = ('K', '1', '2', '3', '4', '5', '6', '7', '8', '9', '10', '11', '12')
GRADE_KEY_LABELS = {
    'K': 'K', '1': '1st', '2': '2nd', '3': '3rd', '4': '4th', '5': '5th',
    '6': '6th', '7': '7th', '8': '8th', '9': '9th', '10': '10th',
    '11': '11th', '12': '12th',
}
_MODES = ('ask', 'fix')


def grade_prompt_card_enabled() -> bool:
    """GRADE_PROMPT_CARD_ENABLED — dashboard prompt card for logged-in
    parents with grade-missing kids. Default OFF; read at call time so a
    Render env flip takes effect without a redeploy (same idiom as
    REFERRAL_FLOW_ENABLED). Registered in web_server._KNOWN_FLAGS."""
    return (os.environ.get('GRADE_PROMPT_CARD_ENABLED', '') or '') \
        .strip().lower() in ('1', 'true', 'yes', 'on')


def _secret() -> bytes:
    return os.environ.get(
        'SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')


def _payload(user_id: str, child_id: str, grade_key: str, mode: str,
             ts: int) -> bytes:
    return f"gradeset:{mode}:{user_id}:{child_id}:{grade_key}:{ts}" \
        .encode('utf-8')


def signed_grade_set_url(base_url: str, user_id: str, child_id: str,
                         grade_key: str, mode: str = 'ask',
                         ts: int = None, html_escaped: bool = False) -> str:
    """Tamper-proof one-tap URL that sets THIS kid's grade to THIS value
    for THIS parent. Empty string on any bad input so a mint-time bug
    renders a dead pill, never a mis-signed one.

    html_escaped joins the query params with `&amp;` instead of `&`. It
    defaults to FALSE, and that default is load-bearing: the fixup page
    renders these through Jinja (`{{ link.url }}`), which autoescapes, so a
    pre-escaped URL would arrive as `&amp;amp;` and every pill on the
    correction surface would lose its params. Only the EMAIL builder — an
    f-string with no autoescaping — passes True, where `&amp;` is the
    correct thing to put inside an href."""
    if not user_id or not child_id:
        return ''
    if grade_key not in GRADE_KEYS or mode not in _MODES:
        return ''
    if ts is None:
        ts = int(time.time())
    sig = hmac.new(_secret(), _payload(user_id, child_id, grade_key, mode, ts),
                   hashlib.sha256).hexdigest()[:32]
    amp = '&amp;' if html_escaped else '&'
    query = amp.join([f"u={user_id}", f"g={grade_key}", f"m={mode}",
                      f"ts={ts}", f"t={sig}"])
    return f"{base_url.rstrip('/')}/grade/set/{child_id}?{query}"


def verify_grade_set_token(user_id: str, child_id: str, grade_key: str,
                           mode: str, ts, token: str, now: int = None) -> bool:
    """Counterpart for GET /grade/set/<child_id>. Constant-time HMAC check
    plus the 30-day expiry window. False on ANY malformed input."""
    if not all([user_id, child_id, grade_key, mode, token]):
        return False
    if grade_key not in GRADE_KEYS or mode not in _MODES:
        return False
    try:
        ts_int = int(ts)
    except (TypeError, ValueError):
        return False
    if now is None:
        now = int(time.time())
    age = now - ts_int
    if age > GRADE_ASK_TTL_DAYS * 24 * 3600:
        return False  # expired
    if age < -_FUTURE_SKEW_SECONDS:
        return False  # minted "in the future" — forged ts
    expected = hmac.new(
        _secret(), _payload(user_id, child_id, grade_key, mode, ts_int),
        hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(expected, token)


def display_first_name(name: str) -> str:
    """First name, display-cased, for email/page copy. Kid names are stored
    with whatever casing the parent typed ("Scarlett jablow" exists in
    prod), so copy must format for DISPLAY without ever touching the stored
    value. Upper-cases only the first letter and preserves the rest, so
    "jack" -> "Jack" while "McKenna" stays "McKenna"."""
    first = (name or '').strip().split()[0] if (name or '').strip() else ''
    if not first:
        return ''
    return first[:1].upper() + first[1:]


def kids_missing_grade(children) -> list:
    """The cohort predicate, in one place: a kid is 'missing a grade' when
    children.grade (INTEGER) is NULL. current_grade partials still count as
    set for the guard, but the roadmap cohort definition is grade IS NULL
    and the write path fills both columns anyway."""
    return [c for c in (children or []) if c.get('grade') is None]
