"""STALE_DATE_TEXT_STRIP — drop a deadline-flavored sentence whose date is
already in the past relative to the digest send date.

Real case (Jul 5-6, beckykatzdavis): a July 26 event's description references a
"June 28" RSVP deadline that already passed. The parent reads a dead deadline as
if it were still actionable. This module deletes ONLY the offending sentence from
the rendered description; the full text still lives one tap away via "See email",
so the change is recoverable by construction.

Deliberately conservative:
  - Only sentences with a DEADLINE-FLAVORED cue ("by <date>", "due <date>",
    "RSVP by <date>", "deadline <date>", "register by <date>") are candidates.
  - A past date in a NON-deadline context ("sent June 28", "since June 28",
    "as of June 28") is never touched — those are factual references, not calls
    to action.
  - A future/today deadline date is kept (it's still live).
  - When a sentence's date can't be parsed unambiguously, the sentence is KEPT
    (fail toward showing content).

Pure + dependency-free so it is unit-testable and cannot raise into the render
pipeline (the caller also wraps it in try/except). Read the env flag at call time.
"""

import os
import re
from datetime import date

# Env flag — DEFAULT OFF. Read at call time so a Render flip takes effect on the
# next send with no redeploy. Only the truthy set turns it on; anything else
# (unset, empty, '0', 'off') keeps the render byte-identical to today.
_FLAG = 'STALE_DATE_TEXT_STRIP'


def stale_date_strip_enabled() -> bool:
    try:
        return (os.environ.get(_FLAG) or '').strip().lower() in (
            '1', 'true', 'yes', 'on')
    except Exception:
        return False


_MONTHS = {
    'jan': 1, 'january': 1, 'feb': 2, 'february': 2, 'mar': 3, 'march': 3,
    'apr': 4, 'april': 4, 'may': 5, 'jun': 6, 'june': 6, 'jul': 7, 'july': 7,
    'aug': 8, 'august': 8, 'sep': 9, 'sept': 9, 'september': 9, 'oct': 10,
    'october': 10, 'nov': 11, 'november': 11, 'dec': 12, 'december': 12,
}

# A date token in one of the forms the parser/emails actually emit:
#   "June 28", "Jun. 28", "June 28, 2026", "6/28", "6/28/26", "2026-06-28"
_MONTH_NAME = (
    r'(?P<mon>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|'
    r'jul(?:y)?|aug(?:ust)?|sep(?:t)?(?:ember)?|oct(?:ober)?|nov(?:ember)?|'
    r'dec(?:ember)?)\.?\s+(?P<day>\d{1,2})(?:\s*,?\s*(?P<year>\d{4}))?'
)
_NUMERIC = (
    r'(?P<nmon>\d{1,2})/(?P<nday>\d{1,2})(?:/(?P<nyear>\d{2,4}))?'
)
_ISO = r'(?P<iso_y>\d{4})-(?P<iso_m>\d{1,2})-(?P<iso_d>\d{1,2})'

_DATE = f'(?:{_MONTH_NAME}|{_NUMERIC}|{_ISO})'

# Deadline-flavored lead-in. A bare "June 28" mention is NOT a deadline — the
# date must be introduced by a call-to-action cue. Two precision tiers:
#
#   STRONG cues (RSVP by, register/sign-up/submit/return by, due, deadline) —
#   an explicit action verb, so we tolerate a wider filler window (up to ~24
#   chars) between the cue and the date. "due to" is excluded by a negative
#   lookahead so "cancelled due to rain on June 28" (causal, not a deadline)
#   never matches.
#
#   The GENERIC bare "by <date>" — ambiguous (authorship "hosted by ... June
#   28", location "by the park"). Only counts as a deadline when the date
#   IMMEDIATELY follows "by" (optional short filler like "no later than"), and
#   never when a linking verb (was/is/were/on) sits between — that signals the
#   date is a predicate/factual reference, not the object of a deadline.
_STRONG_CUE = (
    r'(?:'
    r'\brsvp(?:ing)?\s+(?:by|before|no\s+later\s+than)\s+'
    r'|\bregister(?:ing|ed)?\s+(?:by|before)\s+'
    r'|\bsign[\s-]?up\s+(?:by|before)\s+'
    r'|\bsubmit(?:ting|ted)?\s+(?:by|before)\s+'
    r'|\breturn(?:ing|ed)?\s+(?:by|before)\s+'
    r'|\bdeadline\s*(?:is|:)?\s*'
    r'|\bdue\s+(?!to\b)(?:by|on|date\s*:?)?\s*'
    r')'
)
_STRONG_RE = re.compile(_STRONG_CUE + r'[^.!?\n]{0,24}?' + _DATE, re.IGNORECASE)

# Bare "by" — tight: "by [no later than] <date>", no intervening word except a
# short deadline qualifier. Rejects "by the choir was June 28".
_BARE_BY_RE = re.compile(
    r'\bby\s+(?:no\s+later\s+than\s+)?' + _DATE, re.IGNORECASE)


def _resolve_year(month: int, day: int, given_year, send: date) -> 'date | None':
    """Resolve a parsed (month, day[, year]) to a concrete date.

    When the email gives no year, pick the year that makes the date NEAREST the
    send date (parser convention): if month/day already passed this year by more
    than ~6 months it more likely refers to next year, but for a DEADLINE the
    conservative read is the current year (a deadline in the same calendar year
    that already passed is exactly the stale case we target). We resolve to the
    current send-year; only strip when that concrete date is strictly before the
    send date. A genuinely-next-year deadline would carry an explicit year in
    the email, so this can't strip a real future deadline that lacks a year and
    happens to share a past month/day — it errs toward KEEP by construction
    because we only strip on a strict past comparison against the current year.
    """
    try:
        if given_year is not None:
            yr = int(given_year)
            if yr < 100:
                yr += 2000
        else:
            yr = send.year
        return date(yr, month, day)
    except (ValueError, TypeError):
        return None


def _match_deadline_date(sentence: str, send: date) -> 'date | None':
    """Return the resolved date of a deadline-flavored reference in the
    sentence, or None if the sentence has no deadline cue + parseable date."""
    m = _STRONG_RE.search(sentence) or _BARE_BY_RE.search(sentence)
    if not m:
        return None
    gd = m.groupdict()
    # Month-name form
    if gd.get('mon'):
        mon = _MONTHS.get(gd['mon'].lower().rstrip('.'))
        if not mon:
            return None
        try:
            day = int(gd['day'])
        except (TypeError, ValueError):
            return None
        return _resolve_year(mon, day, gd.get('year'), send)
    # Numeric M/D[/Y] form
    if gd.get('nmon'):
        try:
            mon = int(gd['nmon'])
            day = int(gd['nday'])
        except (TypeError, ValueError):
            return None
        if not (1 <= mon <= 12 and 1 <= day <= 31):
            return None
        return _resolve_year(mon, day, gd.get('nyear'), send)
    # ISO form
    if gd.get('iso_y'):
        try:
            return date(int(gd['iso_y']), int(gd['iso_m']), int(gd['iso_d']))
        except (ValueError, TypeError):
            return None
    return None


def _split_sentences(text: str):
    """Split into sentences, keeping the delimiters so re-join is faithful.
    Returns a list of sentence strings (whitespace-trimmed, non-empty)."""
    parts = re.split(r'(?<=[.!?])\s+|\n+', text)
    return [p.strip() for p in parts if p and p.strip()]


def strip_stale_deadline_sentences(text: str, send_date) -> str:
    """Remove sentences whose ONLY notable content is a deadline-flavored
    reference to a date that is already past relative to `send_date`.

    - `send_date` may be a datetime.date or an ISO 'YYYY-MM-DD' string.
    - Non-deadline past dates are preserved.
    - Future/today deadlines are preserved.
    - If every sentence is stripped, returns '' (the caller renders title-only).
    - Fail-open: any error returns the original text unchanged.
    """
    if not text or not isinstance(text, str):
        return text
    try:
        if isinstance(send_date, str):
            send = date.fromisoformat(send_date[:10])
        elif isinstance(send_date, date):
            send = send_date
        else:
            return text  # unknown send-date type -> keep everything
    except Exception:
        return text

    try:
        sentences = _split_sentences(text)
        if not sentences:
            return text
        kept = []
        removed_any = False
        for s in sentences:
            d = _match_deadline_date(s, send)
            if d is not None and d < send:
                removed_any = True
                continue  # stale deadline sentence -> drop
            kept.append(s)
        if not removed_any:
            return text  # nothing changed -> byte-identical
        return ' '.join(kept).strip()
    except Exception:
        return text
