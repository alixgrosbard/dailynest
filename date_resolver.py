"""C5 date resolver — the single, channel-agnostic date authority.

Design: docs/designs/C5_DATE_RESOLVER_DESIGN.md (principal-reviewed 2026-07-19).

This module is DARK by construction: it is pure functions with no call-site
wiring yet. Gmail / forward-in / SMS admission all route through resolve_and_admit
once the supervised Phase 3 build wires them; until then nothing imports it in the
live path. No DB, no network, no imports from digest/render code. Reusing
date_provenance for its ISO parse + explicit-date-present check is allowed and
deliberate (that stays the span-existence primitive; the DECISION lives here).

What it does, per the design:
  - Deterministically RESOLVES a relative/explicit date reference from the source
    text against an anchor date + timezone. It does not merely verify a span or a
    weekday word exists (the 10-day weekday-proximity hole the plan closes).
  - Returns a per-item RESOLVED_ISO plus a PROVENANCE TYPE that decides admission.
    Admission is a type, not a boolean, so verified-anchor derivation (a dateless
    logistics item inheriting a fetched camp date) is admissible without lowering
    recall.
  - NEVER silently substitutes the resolver's date on conflict: a resolver bug
    must not be able to manufacture its own wrong date. A conflict strips to the
    confirm tray with both dates carried for measurement.

Provenance types (see PROV_*):
  explicit_source_span            date grounded in THIS text
  verified_link_or_attachment_span  date from retrieval-validated link/attachment
  derived_from_verified_anchor    date inherited from a span-grade anchor (1 hop)
  calendar_source                 date from a parsed .ics / calendar attachment
  user_confirmed                  date the parent confirmed via the tray (token req)
  unknown                         no verifiable provenance -> routes to the tray

Timezone: arithmetic is done on calendar dates in the user's tz. The anchor is
passed as an ISO date already normalized to the user's local day, so this module
never needs a live clock (keeps it pure + testable). tz is accepted for interface
completeness and future DST-sensitive extensions; date-granular math doesn't read
it today.
"""

import os
import re
from datetime import date, timedelta

import date_provenance


# ---------------------------------------------------------------------------
# Shadow-mode flag (Phase 3 wiring). Default OFF; read at call time (the
# referral_flow_enabled / MEMBERSHIP_ORG_FILTER_ENABLED idiom) so a Render env
# flip takes effect on the next run with no redeploy. Shadow NEVER alters the
# incumbent admission decision — it only computes the resolver's verdict and logs
# disagreements. The env flag AND date_provenance's 5-friendly allowlist must
# BOTH be satisfied for the shadow to run at all.
# ---------------------------------------------------------------------------

def shadow_enabled():
    """True when DATE_RESOLVER_SHADOW is set truthy. Read at call time."""
    v = (os.environ.get('DATE_RESOLVER_SHADOW') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


# ---------------------------------------------------------------------------
# Provenance types
# ---------------------------------------------------------------------------

PROV_EXPLICIT_SPAN = 'explicit_source_span'
PROV_VERIFIED_LINK = 'verified_link_or_attachment_span'
PROV_DERIVED = 'derived_from_verified_anchor'
PROV_CALENDAR = 'calendar_source'
PROV_USER_CONFIRMED = 'user_confirmed'
PROV_UNKNOWN = 'unknown'

# Types whose provenance is span-grade — strong enough to serve as a derivation
# anchor and to be admitted on their own. (user_confirmed is terminal-trust but is
# NOT a valid derivation anchor: a parent confirming a date doesn't make dateless
# siblings inherit it; only mechanically-grounded spans anchor derivation.)
_SPAN_GRADE = frozenset({PROV_EXPLICIT_SPAN, PROV_VERIFIED_LINK})

# Types admissible into a digest (everything except unknown).
_ADMISSIBLE = frozenset({
    PROV_EXPLICIT_SPAN, PROV_VERIFIED_LINK, PROV_DERIVED,
    PROV_CALENDAR, PROV_USER_CONFIRMED,
})


# ---------------------------------------------------------------------------
# Public result shape
# ---------------------------------------------------------------------------

class Resolution:
    """One item's date decision. Pure data; no behavior beyond a dict view.

    resolved_iso : 'YYYY-MM-DD' when a date was resolved/carried, else ''.
    provenance   : one of PROV_*.
    admitted     : True when provenance is admissible AND (no conflict).
    reason       : short machine tag ('resolved' / 'unresolved' /
                   'resolver_conflict' / 'derived' / 'carried').
    conflict     : None, or {'resolved': iso, 'parsed': iso} when the resolver
                   and the AI-emitted date disagree (never silently substituted).
    detail       : free dict for inspectability (anchor chain, cue matched, etc.).
    """

    __slots__ = ('resolved_iso', 'provenance', 'admitted', 'reason',
                 'conflict', 'detail')

    def __init__(self, resolved_iso='', provenance=PROV_UNKNOWN, admitted=False,
                 reason='unresolved', conflict=None, detail=None):
        self.resolved_iso = resolved_iso
        self.provenance = provenance
        self.admitted = admitted
        self.reason = reason
        self.conflict = conflict
        self.detail = detail or {}

    def as_dict(self):
        return {
            'resolved_iso': self.resolved_iso,
            'provenance': self.provenance,
            'admitted': self.admitted,
            'reason': self.reason,
            'conflict': self.conflict,
            'detail': dict(self.detail),
        }

    def __repr__(self):
        return (f"Resolution(iso={self.resolved_iso!r}, prov={self.provenance!r}, "
                f"admitted={self.admitted}, reason={self.reason!r})")


# ---------------------------------------------------------------------------
# Anchor: forwarded-inner-Date extraction
# ---------------------------------------------------------------------------

# Mirror forward_in._INNER_FROM_RE shape: first inner 'Date:' line of a forwarded
# blob names the ORIGINAL send date, the correct anchor for a stale forward.
_INNER_DATE_RE = re.compile(
    r'^\s*(?:>+\s*)?date:\s*(.+)$', re.IGNORECASE | re.MULTILINE)

# A forwarded original older/newer than this from the receipt day is implausible
# (a mangled header, or a quoted date from deep in a thread) — fall back to receipt.
_FORWARD_HEADER_MAX_YEARS = 2


def anchor_for_forward(forwarded_body, receipt_iso):
    """Pick the anchor date for a forwarded email.

    Attempt the ORIGINAL send date FIRST (the inner 'Date:' header of the
    forwarded blob), falling back to the receipt day. This closes the C3
    today-anchoring hole: a stale forward saying "this Friday" must resolve
    against the real send week, not today's Friday.

    Returns (anchor_iso, source) where source is 'forwarded_header' or
    'receipt_day'. Pure + fail-safe: any parse trouble falls back to receipt.
    """
    receipt = date_provenance.parse_dt(receipt_iso)
    body = forwarded_body or ''
    try:
        for m in _INNER_DATE_RE.finditer(body):
            raw = (m.group(1) or '').strip()
            iso = date_provenance.email_iso(raw)
            hdr = date_provenance.parse_dt(iso)
            if hdr is None:
                continue
            if receipt is not None:
                # Guard against a mangled/quoted header: only trust a header
                # within a plausible window of the receipt day.
                span_days = abs((hdr - receipt).days)
                if span_days > _FORWARD_HEADER_MAX_YEARS * 366:
                    continue
            return hdr.isoformat(), 'forwarded_header'
    except Exception:
        pass
    if receipt is not None:
        return receipt.isoformat(), 'receipt_day'
    return (receipt_iso or ''), 'receipt_day'


# ---------------------------------------------------------------------------
# The resolver ladder
# ---------------------------------------------------------------------------

_MONTHS = {
    'january': 1, 'february': 2, 'march': 3, 'april': 4, 'may': 5, 'june': 6,
    'july': 7, 'august': 8, 'september': 9, 'october': 10, 'november': 11,
    'december': 12,
    'jan': 1, 'feb': 2, 'mar': 3, 'apr': 4, 'jun': 6, 'jul': 7, 'aug': 8,
    'sep': 9, 'sept': 9, 'oct': 10, 'nov': 11, 'dec': 12,
}
_WEEKDAYS = {
    'monday': 0, 'tuesday': 1, 'wednesday': 2, 'thursday': 3, 'friday': 4,
    'saturday': 5, 'sunday': 6,
    'mon': 0, 'tue': 1, 'tues': 1, 'wed': 2, 'weds': 2, 'thu': 3, 'thur': 3,
    'thurs': 3, 'fri': 4, 'sat': 5, 'sun': 6,
}

# Forward-looking window for the year-boundary rule: pick the year that lands the
# date within [anchor, anchor + WINDOW_DAYS]. 330 keeps a "January" from a
# December email in NEXT year while never resolving to the past.
YEAR_WINDOW_DAYS = 330

_ORDINAL = r'(?:st|nd|rd|th)?'
_MONTH_ALT = '|'.join(sorted(_MONTHS.keys(), key=len, reverse=True))
_WD_ALT = '|'.join(sorted(_WEEKDAYS.keys(), key=len, reverse=True))

# month-name day: "June 20", "Jun. 20th", "20 June"
_MD_NAME_RE = re.compile(
    rf'\b(?P<mon>{_MONTH_ALT})\.?\s+(?P<day>\d{{1,2}}){_ORDINAL}\b'
    rf'|\b(?P<day2>\d{{1,2}}){_ORDINAL}\s+(?P<mon2>{_MONTH_ALT})\b',
    re.IGNORECASE)
# numeric m/d(/y): "6/20", "06-20-2026", "6.20.26"
_MD_NUM_RE = re.compile(
    r'\b(?P<m>\d{1,2})[/.\-](?P<d>\d{1,2})(?:[/.\-](?P<y>\d{2,4}))?\b')
# iso: 2026-06-20
_ISO_RE = re.compile(r'\b(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})\b')
# A DAY RANGE anchored on a month name: "July 6-10", "March 3 - 7",
# "Jul 6th-10th", "June 25 - August 14", en/em dashes included. A range is a
# span, not a date. Callers that must land on ONE day use names_a_date_range
# to abstain rather than invent an endpoint.
_DATE_RANGE_RE = re.compile(
    rf'\b(?:{_MONTH_ALT})\.?\s+\d{{1,2}}{_ORDINAL}\s*[-–—]\s*'
    rf'(?:(?:{_MONTH_ALT})\.?\s+)?\d{{1,2}}{_ORDINAL}\b',
    re.IGNORECASE)
# "next Friday" / "this Monday" / bare "Friday"
_WEEKDAY_RE = re.compile(
    rf'\b(?P<qual>next|this|coming)?\s*(?P<wd>{_WD_ALT})\b', re.IGNORECASE)
# relative tokens
_REL_RE = re.compile(
    r'\b(?P<tok>today|tonight|tomorrow|day after tomorrow)\b', re.IGNORECASE)
# bare ordinal: "the 14th", "on the 3rd" (NOT preceded by a month — those are
# caught by _MD_NAME_RE). Requires an ordinal suffix so a stray "the 3" number
# doesn't trigger.
_BARE_ORD_RE = re.compile(
    r'\b(?:the|on the|on)\s+(?P<day>\d{1,2})(?:st|nd|rd|th)\b', re.IGNORECASE)


def _year_for(anchor, month, day):
    """Year-boundary rule: choose the year placing (month, day) within
    [anchor, anchor + YEAR_WINDOW_DAYS]. Never returns a past date when a future
    one fits the window. Returns a date, or None if the day is invalid."""
    for yr in (anchor.year, anchor.year + 1):
        try:
            cand = date(yr, month, day)
        except ValueError:
            return None
        if cand >= anchor and (cand - anchor).days <= YEAR_WINDOW_DAYS:
            return cand
    # Nothing in the forward window — take the first constructible on/after anchor,
    # else the anchor-year date (past is possible only when text names an explicit
    # past year, handled by the explicit-year path, not here).
    try:
        cand = date(anchor.year, month, day)
    except ValueError:
        return None
    return cand if cand >= anchor else date(anchor.year + 1, month, day)


def _next_weekday(anchor, target_wd, qualifier):
    """NEXT occurrence of target_wd strictly after anchor. 'next' adds a week.
    'this'/'coming'/bare all mean the coming occurrence (design: a school email
    reads on its send day)."""
    delta = (target_wd - anchor.weekday()) % 7
    if delta == 0:
        delta = 7                       # strictly AFTER anchor
    result = anchor + timedelta(days=delta)
    if (qualifier or '').lower() == 'next':
        result = result + timedelta(days=7)
    return result


def names_a_date_range(text) -> bool:
    """True when `text` names a day RANGE off a month name ("July 6-10",
    "June 25 - August 14", "Jul 6th-10th"). A range is a span, not a date: a
    caller that has to land on ONE day cannot do it from this without guessing.
    Pure; never raises."""
    try:
        return bool(text) and bool(_DATE_RANGE_RE.search(text))
    except Exception:
        return False


# A hyphenated number pair with NO month name anywhere in the string. In real
# customer titles this is essentially never a date: a scan of 889 stored titles
# on 2026-07-28 found 38 of these and ZERO were dates — they are ages, grades
# and clock times ("Ages 7-14", "Grades 4-6", "Check-in 8:45-9:00am").
# Reading them as month/day is not a near-miss, it is a fabricated date derived
# from a child's age: "All-Sports Camp ends (Ages 6-13)" resolved to June 13.
# The trailing guard matters: a pair that carries its OWN YEAR ("06-20-2026",
# "10-14-26") is a real date, not an age range, so it must not match here.
_BARE_HYPHEN_PAIR_RE = re.compile(
    r'(?<!\d)(?<!\d[-–])\d{1,2}\s*[-–]\s*\d{1,2}(?!\s*[-–/.]\s*\d)(?!\d)')
# Reuses the module's single month vocabulary (_MONTH_ALT) — no second list.
_MONTH_NAME_ANYWHERE_RE = re.compile(r'\b(?:' + _MONTH_ALT + r')\b', re.I)


def bare_hyphen_pair_without_month(text) -> bool:
    """True when `text` contains a hyphenated number pair and NO month name.

    Callers that CORRECT a date should abstain on these. The cost is real and
    deliberate: a title writing Oct 14 as a bare "10-14", with no month named,
    is no longer correctable. That trade was made on evidence (0 of 38 real
    occurrences were dates, 4 of 6 sampled would have been re-dated off an age
    range) and on the standing rule that a wrong date is worse than an
    uncorrected one. Slash and dot forms ("10/14", "10.14") and anything
    carrying its own year are NOT affected.

    Deliberately NOT consulted by resolve_reference: this is a correction-time
    policy, so the shadow admission points and the QUOTE_STRIP date probe keep
    their existing behavior byte-for-byte. Pure; never raises."""
    try:
        t = text or ''
        if not t or _MONTH_NAME_ANYWHERE_RE.search(t):
            return False
        return bool(_BARE_HYPHEN_PAIR_RE.search(t))
    except Exception:
        return False


# --- Correction-time abstentions, round 2 (2026-07-29) -----------------------
# The FIRST fleet dry run of the stored-date repair tool produced 47 candidates.
# Read by hand, 20 of them should never have been offered. Three classes, every
# one with real customer rows behind it. They live HERE, beside the other two
# abstentions, because BOTH callers must inherit them: the parse-time title-date
# rule and the retro repair tool. A class fixed in one and not the other is how
# new mail keeps getting these wrong.

# 1. TERMINAL / RESUME dates. The date names when something ENDS or STARTS BACK
#    UP, not when the item happens. "Closed for Winter Break (through Jan 3)"
#    stored on Dec 22 is CORRECT — Dec 22 is when the closure begins; correcting
#    it moves the event onto its own end date. Real rows (2026-07-29 dry run):
#    stored 2026-12-22 -> "…(through Jan 3)"; stored 2026-11-25 -> "…(through
#    Nov 29)"; stored 2027-01-03 -> "No Clinics End (Holiday Break resumes
#    Jan 4)".
#    The verb cues are deliberately the -s / -ing forms ONLY, never the bare
#    imperative. "Return the health form due 08-08-2026" and "End of year party
#    June 12" are ordinary action titles whose first word is the verb, and a bare
#    'return' / 'end' cue swallowed both in the first cut of this rule (caught by
#    running the currently-safe candidates back through it). "School returns
#    Jan 5" and "Camp ends Aug 20" — the shapes we actually mean — always carry
#    the inflection.
_TERMINAL_CUE_RE = re.compile(
    r'\b(?:through|thru|until|till|resumes|resuming|reopens|reopening|'
    r're-opens|re-opening|returns|returning|ends|ending|back\s+on)\b', re.I)

# 2. SUPERSEDED / MOVED-FROM dates. The title says outright that this date is the
#    OLD one. Real rows: "NORY UES Summer Camp (transferred from June 19)" stored
#    2026-09-03 (June 19 is what it moved OFF); and "Ari camp day - September 3
#    (transferred from June 19)" stored 2026-09-04, where September 3 IS the
#    right correction. So the abstention is scoped to the date that FOLLOWS the
#    cue, never to every date in the title.
_SUPERSEDED_CUE_RE = re.compile(
    r'\b(?:transferred\s+from|moved\s+from|rescheduled\s+from|'
    r'changed\s+from|switched\s+from|was\s+originally|originally\s+scheduled|'
    r'originally|previously|formerly|instead\s+of)\b', re.I)

# 3. RANGES WRITTEN AS TWO FULL DATES. names_a_date_range catches the compact
#    form ("July 6-10") but not two spelled-out dates each carrying its own year,
#    nor two slash-dates. In these the stored date is the range END and the
#    title's first date is the START, so a "correction" silently swaps end for
#    start — a behavior change nobody agreed to. Real rows: "Riley Ormond 6 Weeks
#    Monday, June 29th, 2026 - Thursday, August 20th, 2026" stored 2026-08-20;
#    "…Tuesday, August 4th - Wednesday, August 5th" stored 2026-08-05; "Family
#    Camp Week 11 (08/31/2026-09/04/2026)" stored 2026-09-04.
_MD_NAME_TOKEN = (r'(?:' + _MONTH_ALT + r')\.?\s+\d{1,2}' + _ORDINAL +
                  r'(?:\s*,?\s*\d{4})?')
_SLASH_TOKEN = r'\d{1,2}/\d{1,2}(?:/\d{2,4})?'
# The join: a dash of any width, or the words. The optional word after it absorbs
# a weekday that introduces the second date ("- Thursday, August 20th").
_RANGE_JOIN = (r'\s*(?:[-–—]|\bto\b|\bthrough\b|\bthru\b|\buntil\b)\s*'
               r'(?:[A-Za-z]{3,9}\.?,?\s*)?')
_TWO_DATE_RANGE_RE = re.compile(
    r'(?:' + _MD_NAME_TOKEN + _RANGE_JOIN + _MD_NAME_TOKEN + r')'
    r'|(?:' + _SLASH_TOKEN + _RANGE_JOIN + _SLASH_TOKEN + r')', re.I)


def names_a_two_date_range(text) -> bool:
    """True when `text` names a range as TWO full dates — two month-name dates or
    two slash-dates joined by a dash / "to" / "through". Complements
    names_a_date_range, which only catches the compact "July 6-10" shape.

    A caller that must land on ONE day cannot do it from either form without
    guessing, and here the guess is worse than usual: the stored date is
    typically the range END, so "correcting" to the start moves a camp session's
    row from its last day to its first. Pure; never raises."""
    try:
        return bool(text) and bool(_TWO_DATE_RANGE_RE.search(text))
    except Exception:
        return False


def _month_day_after_cue(text, cue_re, anchor_iso):
    """(month, day) of the first explicit calendar date that FOLLOWS a cue match,
    or None. Year is deliberately dropped: the caller compares against a date it
    has already year-normalized, so comparing month/day sidesteps two different
    year-rolling rules disagreeing. Pure; never raises."""
    try:
        t = text or ''
        m = cue_re.search(t)
        if not m:
            return None
        resolved, cue = resolve_reference(t[m.end():], anchor_iso)
        if resolved is None or cue not in ('md_name', 'md_num', 'iso'):
            return None
        return (resolved.month, resolved.day)
    except Exception:
        return None


def terminal_month_day(text, anchor_iso):
    """(month, day) of the date following a TERMINAL/RESUME cue ('through',
    'until', 'resumes', 'reopens', 'ends', 'back on'), or None.

    A correcting caller abstains when this equals the date it was about to write:
    that date is when the thing ENDS or RESUMES, not when the item happens.
    Scoped to the date after the cue so a title carrying both a real date and a
    terminal one keeps its correctable date. Pure; never raises."""
    return _month_day_after_cue(text, _TERMINAL_CUE_RE, anchor_iso)


def superseded_month_day(text, anchor_iso):
    """(month, day) of the date following a MOVED-FROM cue ('transferred from',
    'rescheduled from', 'originally', 'instead of', ...), or None.

    A correcting caller abstains when this equals the date it was about to write:
    the title says in words that this date is the one the event moved OFF.
    Pure; never raises."""
    return _month_day_after_cue(text, _SUPERSEDED_CUE_RE, anchor_iso)


def resolve_reference(text, anchor_iso):
    """Deterministically resolve the FIRST date reference in `text` against the
    anchor. Returns (resolved_date_or_None, cue_tag). Pure; ladder order matches
    the design (explicit calendar date wins, then weekday, relative, ordinal).

    cue_tag names the class that fired ('md_name' / 'md_num' / 'iso' / 'weekday'
    / 'relative' / 'bare_ordinal' / '') for inspectability + tests.

    CAUTION for future callers — RANGES. Since the 2026-07-28 precedence fix
    this function returns the START of a date range: "Book fair Oct 12-16"
    resolves to Oct 12, "July 6-10" to Jul 6. That is a reasonable reading and
    NOTHING on a live path consumes it today (the title-date corrector abstains
    on ranges via names_a_date_range, and the three admission points are
    shadow-only). But start-of-range is a CLAIM the source text does not make.
    Before wiring a live caller that lands on one day of a range, clear the
    evidence bar: show on real customer data that the start is the date a
    parent needs. The standing rule is that a wrong date is worse than an
    unverified one. See tests/test_title_date_ranges.py.
    """
    anchor = date_provenance.parse_dt(anchor_iso)
    if anchor is None:
        return None, ''
    t = text or ''

    # 1. Explicit calendar date. ISO first (most specific), then numeric, then
    #    month-name. An explicit year is honored as-is; a missing year uses the
    #    year-boundary rule.
    m = _ISO_RE.search(t)
    if m:
        try:
            return date(int(m.group('y')), int(m.group('m')), int(m.group('d'))), 'iso'
        except ValueError:
            pass
    m = _MD_NUM_RE.search(t)
    num_hit = None
    if m:
        mo, dy = int(m.group('m')), int(m.group('d'))
        yr = m.group('y')
        if 1 <= mo <= 12 and 1 <= dy <= 31:
            if yr:
                y = int(yr)
                if y < 100:
                    y += 2000
                try:
                    num_hit = (date(y, mo, dy), 'md_num')
                except ValueError:
                    pass
            else:
                cand = _year_for(anchor, mo, dy)
                if cand:
                    num_hit = (cand, 'md_num')
    # A HYPHENATED pair carrying no year ("6-10") is as likely the tail of a day
    # range as it is a date. When the same string also names a month, the month
    # name is the better evidence: "July 6-10" is July, not June, and
    # "Book fair Oct 12-16" is October, not December. Defer to the month-name
    # pass for that one shape only -- a slash/dot date, or one carrying its own
    # year, still wins outright, and if no month-name date turns up we come back
    # and take the numeric hit unchanged.
    defer_to_month_name = (
        num_hit is not None and not m.group('y') and '-' in m.group(0))
    if num_hit is not None and not defer_to_month_name:
        return num_hit
    m = _MD_NAME_RE.search(t)
    if m:
        mon = (m.group('mon') or m.group('mon2') or '').lower()
        day = m.group('day') or m.group('day2')
        mo = _MONTHS.get(mon)
        if mo and day:
            cand = _year_for(anchor, mo, int(day))
            if cand:
                return cand, 'md_name'
    # Deferred above but no month-name date turned up: the hyphenated pair was
    # a date after all ("Field trip on 10-14"). Take it unchanged.
    if num_hit is not None:
        return num_hit

    # 2. Weekday word -> next occurrence (this/next handled).
    m = _WEEKDAY_RE.search(t)
    if m:
        wd = _WEEKDAYS.get((m.group('wd') or '').lower())
        if wd is not None:
            return _next_weekday(anchor, wd, m.group('qual')), 'weekday'

    # 3. Relative token.
    m = _REL_RE.search(t)
    if m:
        tok = (m.group('tok') or '').lower()
        off = {'today': 0, 'tonight': 0, 'tomorrow': 1,
               'day after tomorrow': 2}.get(tok)
        if off is not None:
            return anchor + timedelta(days=off), 'relative'

    # 4. Bare ordinal -> this month if day >= anchor day, else next month.
    m = _BARE_ORD_RE.search(t)
    if m:
        day = int(m.group('day'))
        if 1 <= day <= 31:
            cand = _roll_ordinal(anchor, day)
            if cand:
                return cand, 'bare_ordinal'

    return None, ''


def _roll_ordinal(anchor, day):
    """Bare day-of-month: this month if day >= anchor.day, else next month."""
    if day >= anchor.day:
        try:
            return date(anchor.year, anchor.month, day)
        except ValueError:
            return None
    nm_year = anchor.year + (1 if anchor.month == 12 else 0)
    nm_month = 1 if anchor.month == 12 else anchor.month + 1
    try:
        return date(nm_year, nm_month, day)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Admission
# ---------------------------------------------------------------------------

def _validate_user_confirmed(item):
    """Build-time rule (principal): the resolver can NEVER emit user_confirmed on
    its own reasoning. user_confirmed is admissible ONLY when the item arrives
    pre-stamped with that provenance AND carries a tray-confirmation token proving
    a real parent YES. An item claiming user_confirmed without a token is a bug or
    a spoof; we reject it to unknown rather than trust it."""
    tok = item.get('_tray_confirmation_token')
    return bool(tok and str(tok).strip())


def _admit_derived(item):
    """derived_from_verified_anchor: admit ONLY when the anchor is span-grade and
    the chain is length one (the anchor is not itself derived). Returns a
    Resolution. The derived item carries no in-text date of its own; it inherits
    the anchor's resolved date."""
    anchor_prov = (item.get('_anchor_provenance') or '').strip()
    anchor_iso = (item.get('_anchor_resolved_iso') or '').strip()
    anchor_src = item.get('_anchor_source_id')
    anchor_span = item.get('_anchor_span')
    rule = item.get('_derivation_rule')
    detail = {
        '_anchor_source_id': anchor_src,
        '_anchor_span': anchor_span,
        '_derivation_rule': rule,
        '_anchor_provenance': anchor_prov,
    }
    # Chain-of-one: an anchor may not itself be derived (or unknown).
    if anchor_prov == PROV_DERIVED:
        return Resolution(provenance=PROV_UNKNOWN, admitted=False,
                          reason='unresolved',
                          detail={**detail, '_rejected': 'chain_gt_1'})
    if anchor_prov not in _SPAN_GRADE:
        return Resolution(provenance=PROV_UNKNOWN, admitted=False,
                          reason='unresolved',
                          detail={**detail, '_rejected': 'anchor_not_span_grade'})
    if date_provenance.parse_dt(anchor_iso) is None:
        return Resolution(provenance=PROV_UNKNOWN, admitted=False,
                          reason='unresolved',
                          detail={**detail, '_rejected': 'anchor_no_date'})
    return Resolution(resolved_iso=anchor_iso, provenance=PROV_DERIVED,
                      admitted=True, reason='derived', detail=detail)


def admit_item(item, source_text, anchor_iso, tz=None):
    """Decide ONE item's date + provenance + admission. Pure; never raises
    (fail-safe: an unexpected error routes to unknown/tray, never a wrong date).

    item is the parser's dict. Recognized provenance-carrying inputs:
      _provenance                  caller-asserted type (verified link, calendar,
                                   user_confirmed, or a derived-anchor bundle)
      date / start_time / deadline the AI-emitted date to reconcile against
      (derived bundle)             _anchor_provenance / _anchor_resolved_iso /
                                   _anchor_source_id / _anchor_span / _derivation_rule

    Absent an asserted provenance, the resolver runs its own ladder over
    source_text and, on success, yields explicit_source_span.
    """
    try:
        asserted = (item.get('_provenance') or '').strip()
        parsed_iso = _item_date(item)

        # ---- caller-asserted provenance branches ----------------------------
        if asserted == PROV_DERIVED:
            return _admit_derived(item)

        if asserted == PROV_USER_CONFIRMED:
            if not _validate_user_confirmed(item):
                return Resolution(provenance=PROV_UNKNOWN, admitted=False,
                                  reason='unresolved',
                                  detail={'_rejected': 'user_confirmed_no_token'})
            iso = _norm_iso(parsed_iso)
            if not iso:
                return Resolution(provenance=PROV_UNKNOWN, admitted=False,
                                  reason='unresolved',
                                  detail={'_rejected': 'user_confirmed_no_date'})
            return Resolution(resolved_iso=iso, provenance=PROV_USER_CONFIRMED,
                              admitted=True, reason='carried')

        if asserted in (PROV_VERIFIED_LINK, PROV_CALENDAR):
            iso = _norm_iso(parsed_iso)
            if not iso:
                return Resolution(provenance=PROV_UNKNOWN, admitted=False,
                                  reason='unresolved',
                                  detail={'_rejected': f'{asserted}_no_date'})
            # Retrieval/calendar already validated the span; carry the date.
            return Resolution(resolved_iso=iso, provenance=asserted,
                              admitted=True, reason='carried')

        # ---- default: resolve from THIS text (explicit_source_span) ---------
        resolved, cue = resolve_reference(source_text, anchor_iso)
        if resolved is None:
            return Resolution(provenance=PROV_UNKNOWN, admitted=False,
                              reason='unresolved', detail={'cue': ''})
        resolved_iso = resolved.isoformat()

        # Reconcile against the AI-emitted date. NEVER silently substitute.
        if parsed_iso:
            p = _norm_iso(parsed_iso)
            if p and p != resolved_iso:
                return Resolution(
                    resolved_iso='', provenance=PROV_UNKNOWN, admitted=False,
                    reason='resolver_conflict',
                    conflict={'resolved': resolved_iso, 'parsed': p},
                    detail={'cue': cue})
        return Resolution(resolved_iso=resolved_iso, provenance=PROV_EXPLICIT_SPAN,
                          admitted=True, reason='resolved', detail={'cue': cue})
    except Exception as e:
        # Fail-safe: an unexpected error must not admit a guessed date.
        return Resolution(provenance=PROV_UNKNOWN, admitted=False,
                          reason='unresolved', detail={'_error': type(e).__name__})


def resolve_and_admit(items, source_text, anchor_iso, tz=None):
    """The single admission entry point every channel calls. Decides each item in
    `items` against `source_text` + `anchor_iso`. Returns a list of Resolution,
    positionally aligned with `items`. Pure; each item is decided independently
    (a grounded sibling never sweeps an ungrounded one — per-item, matching the
    C3 SMS gate). Never raises."""
    out = []
    for item in (items or []):
        if not isinstance(item, dict):
            out.append(Resolution(provenance=PROV_UNKNOWN, admitted=False,
                                  reason='unresolved',
                                  detail={'_rejected': 'not_a_dict'}))
            continue
        out.append(admit_item(item, source_text, anchor_iso, tz=tz))
    return out


# ---------------------------------------------------------------------------
# Shadow-mode runner (Phase 3 wiring)
# ---------------------------------------------------------------------------

def _resolver_verdict(res):
    """Compress a Resolution into the three-way shadow verdict the ledger tracks:
    ADMIT (a date the resolver would keep), CONFLICT (resolver disagrees with the
    AI-emitted date), or TRAY (nothing resolvable -> Date-to-confirm)."""
    if res.reason == 'resolver_conflict':
        return 'CONFLICT'
    if res.admitted:
        return 'ADMIT'
    return 'TRAY'


def run_shadow(user_email, items, source_text, anchor_iso, incumbents,
               context='digest', tz=None):
    """Run the resolver in SHADOW alongside an already-made incumbent decision and
    LOG disagreements only. NEVER alters anything: it returns None and mutates no
    input. Fully fail-open — any error is logged and swallowed so the live
    pipeline is untouched.

    Gate: BOTH date_resolver.shadow_enabled() (DATE_RESOLVER_SHADOW) AND
    date_provenance.user_in_date_allowlist(user_email) (the 5-friendly cohort)
    must hold, or the resolver is never called (zero behavior change with the flag
    off, and no work for non-allowlisted users).

    `items`       : the parser items being admitted (positionally meaningful).
    `source_text` : subject + body grounding haystack for this channel.
    `anchor_iso`  : the channel's anchor date (send date / receipt day / fwd hdr).
    `incumbents`  : a list positionally aligned with `items`, each 'KEPT' or
                    'STRIPPED' — the incumbent guard's decision for that item.
    `context`     : short channel tag for the log line ('digest'/'forward'/'sms').
    """
    try:
        if not shadow_enabled():
            return None
        if not date_provenance.user_in_date_allowlist(user_email):
            return None
        resolutions = resolve_and_admit(items, source_text, anchor_iso, tz=tz)
        for idx, res in enumerate(resolutions):
            incumbent = 'KEPT'
            if idx < len(incumbents or []):
                incumbent = incumbents[idx] or 'KEPT'
            verdict = _resolver_verdict(res)
            item = items[idx] if idx < len(items or []) else {}
            parsed = _item_date(item) if isinstance(item, dict) else ''
            title = ''
            if isinstance(item, dict):
                title = (item.get('title') or item.get('task')
                         or item.get('change') or '')[:80]
            print(f"[date-resolver-shadow] ctx={context} user={user_email} "
                  f"item={title!r} incumbent={incumbent} resolver={verdict} "
                  f"parsed={parsed!r} resolved={res.resolved_iso!r} "
                  f"provenance={res.provenance}")
    except Exception as e:
        print(f"[date-resolver-shadow] error ctx={context} user={user_email}: "
              f"{type(e).__name__}: {e}")
    return None


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _item_date(item):
    """The AI-emitted date on a parser item, across the field names the channels
    use (events: date/start_time; actions: deadline; bring: date/deadline)."""
    for k in ('date', 'start_time', 'deadline'):
        v = (item.get(k) or '').strip() if isinstance(item.get(k), str) else ''
        if v:
            return v
    return ''


def _norm_iso(raw):
    """Normalize a raw date-ish string to 'YYYY-MM-DD', or '' if unparseable."""
    d = date_provenance.parse_dt(raw)
    return d.isoformat() if d else ''
