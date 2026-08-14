"""date_sanity.py — out-of-season guard + first-day year-plausibility guard.

OUT-OF-SEASON GUARD. When a school newsletter publishes a full-year
calendar, the parser can stamp many entries with a single date (e.g. an
entire term's events landing on one Sunday). The most VISIBLY-wrong result
is a fixed-season holiday or break showing up in the wrong month —
"Presidents' Day", "Lunar New Year", or "No DOE Bus Service During Winter
Break" dated in June (Samantha R. / Dalton). This guard flags events whose
title names a well-known fixed-season term that can't fall in the event's
month, so the caller can route them to the recoverable "We hid the
following items" footer instead of cluttering the digest.

Deliberately HIGH-PRECISION: it only fires on a short list of unambiguous,
fixed-season names, and only when the date is present and parseable. It is
NOT a general fix for date-flattening — undated/mis-dated items that aren't
named holidays are out of scope (they belong to the parser's date
extraction).

FIRST-DAY YEAR-PLAUSIBILITY GUARD (2026-08-14, flag
FIRST_DAY_YEAR_SANITY_ENABLED, default OFF). Anchor: tonight's manual QA
found synthesized first-day events stamped with the WRONG YEAR — "First day
of dance" 2027-06-10, "First day of tennis" 2027-05-26, "Carroll ISD: First
day" 2027-05-19 — 9-10 months out, from August-2026 emails. Root cause is
`date_reader._build_date`'s bare-month/day year roll: a month/day more than
31 days in the PAST rolls to anchor.year+1, landing up to ~11 months
forward. That roll is RIGHT for a school-calendar reference ("last day of
school June 10" in an August email genuinely means next June), so the roll
itself is not changed fleet-wide; but for a FIRST-DAY/program-start event
the same resolution is implausible — programs are announced weeks-to-months
ahead, and the far more likely truth is a stale/recap reference to the date
that just passed. This guard runs at the sanity layer so it covers every
producer of a first-day title (first_session mint/mark, the camp
"First Day of {camp}" mint, and model-extracted titles):

  * TRIGGER — a first-day/first-session/classes-begin titled event dated
    more than FIRST_DAY_MAX_FORWARD_DAYS (~9 months) after its source
    email's date.
  * EXEMPT — the event's own text names the stamped year explicitly
    ("first day June 24, 2027" announced early is real; never touch it).
  * RE-ANCHOR — when the same month/day one year EARLIER lands in the
    forward window [anchor, anchor + ~9mo], that is the only plausible
    reading (a model explicit-year slip) and the date is re-anchored.
  * NULL — otherwise (the roll's own signature: the year-earlier
    alternative is a recent-PAST date) the reading is ambiguous — recap of
    a past first day vs. a genuine next-year announcement — and per "wrong
    info worse than missing info" the date is NULLED, never guessed. The
    ITEM ALWAYS SURVIVES (house rule: nulling a date is acceptable,
    dropping an item is not); every touch is logged.

OFF = byte-identical (pinned in tests/test_first_day_year_sanity.py).
Read at call time; rollback = unset the env var. Fail-open: any error stops
the guard mid-pass without ever dropping an item.
"""
import re
import datetime
from typing import List, Dict, Optional, Tuple

# Each entry: (compiled title pattern, set of months (1-12) the term can
# plausibly fall in). A US-school-calendar bias is fine — these are the
# fixed-season terms that show up in school newsletters.
_SEASONAL = [
    (re.compile(r"presidents'?\s+day", re.IGNORECASE), {2}),
    (re.compile(r'lunar\s+new\s+year', re.IGNORECASE), {1, 2}),
    (re.compile(r'winter\s+(?:break|recess|holiday)', re.IGNORECASE), {12, 1, 2}),
    (re.compile(r'spring\s+(?:break|recess)', re.IGNORECASE), {3, 4}),
    (re.compile(r'thanksgiving', re.IGNORECASE), {11}),
    (re.compile(r'memorial\s+day', re.IGNORECASE), {5}),
    (re.compile(r'labor\s+day', re.IGNORECASE), {9}),
    (re.compile(r'(?:columbus|indigenous\s+peoples?)\s+day', re.IGNORECASE), {10}),
    (re.compile(r'(?:martin\s+luther\s+king|\bmlk\b)', re.IGNORECASE), {1}),
    (re.compile(r'halloween', re.IGNORECASE), {10}),
    (re.compile(r"new\s+year'?s?\s+(?:day|eve)", re.IGNORECASE), {12, 1}),
    (re.compile(r'juneteenth', re.IGNORECASE), {6}),
    (re.compile(r'(?:independence\s+day|fourth\s+of\s+july|july\s+4)', re.IGNORECASE), {7}),
    (re.compile(r'(?:rosh\s+hashanah|yom\s+kippur)', re.IGNORECASE), {9, 10}),
    (re.compile(r'(?:hanukkah|chanukah)', re.IGNORECASE), {11, 12}),
    (re.compile(r'passover', re.IGNORECASE), {3, 4}),
    (re.compile(r'valentine', re.IGNORECASE), {2}),
]

_DATE_RE = re.compile(r'\s*(\d{4})-(\d{2})-(\d{2})')


def _event_month(date_str: Optional[str]) -> Optional[int]:
    """Pull the month (1-12) from a 'YYYY-MM-DD' / 'YYYY-MM-DD HH:MM' string.
    Returns None when the date is missing or unparseable — callers treat
    that as 'can't judge', not 'out of season'."""
    if not date_str or not isinstance(date_str, str):
        return None
    m = _DATE_RE.match(date_str)
    if not m:
        return None
    mo = int(m.group(2))
    return mo if 1 <= mo <= 12 else None


def out_of_season(title: Optional[str], date_str: Optional[str]) -> bool:
    """True when the title names a fixed-season holiday/break whose plausible
    months do NOT include the event's month — i.e. a date-extraction error.
    Conservative: False when the date is missing/unparseable or the title
    names no known fixed-season term."""
    mo = _event_month(date_str)
    if mo is None:
        return False
    t = title or ''
    if not t:
        return False
    for pat, months in _SEASONAL:
        if pat.search(t) and mo not in months:
            return True
    return False


def apply_out_of_season_guard(
    items: Optional[List[Dict]],
    date_field: str = 'date',
    item_kind: str = 'event',
) -> Tuple[List[Dict], List[Dict]]:
    """Split items into (kept, filtered). A filtered item gets
    _filter_reason='out_of_season' so the persistence layer can store it with
    hidden_reason and render it in the recoverable footer. No-op-safe on
    empty input. item_kind selects the title field ('title' for events,
    'task' otherwise); the date is read from date_field with sensible
    fallbacks ('date'/'start_time')."""
    if not items:
        return [], []
    title_field = 'title' if item_kind == 'event' else 'task'
    kept: List[Dict] = []
    filtered: List[Dict] = []
    for it in items:
        title = (it.get(title_field) or '').strip()
        date_str = it.get(date_field) or it.get('date') or it.get('start_time') or ''
        if title and out_of_season(title, date_str):
            it['_filter_reason'] = 'out_of_season'
            filtered.append(it)
            print(
                f"[out-of-season filter] dropping {item_kind} "
                f"title={title!r} date={date_str!r}"
            )
        else:
            kept.append(it)
    return kept, filtered


# ---------------------------------------------------------------------------
# First-day year-plausibility guard (FIRST_DAY_YEAR_SANITY_ENABLED).
# See the module docstring for the full rationale.
# ---------------------------------------------------------------------------

# ~9 months. Derived from the bug shape, not picked in the abstract: the
# date_reader roll bumps a 31+-days-past month/day to next year, which lands
# 274-334 days forward — every wrong prod row sat in that band, while every
# legitimately-announced program start observed sat well inside it (the
# "First day of golf" 2026-08-31 control was 17 days out).
FIRST_DAY_MAX_FORWARD_DAYS = 274

# A title that claims a program START. Mirrors the producers' own output
# shapes: first_session.mint_title ("First day of dance", "First ballet
# class", "Carroll ISD: First day"), the camp mint ("First Day of Camp
# Vega"), and the model's own phrasings ("Dance classes begin"). Kept
# high-precision on purpose — a generic far-future event is NOT this
# guard's business (school-calendar dates genuinely live 10 months out).
_FIRST_DAY_TITLE_RE = re.compile(
    r'\b(?:'
    r'first\s+day\b|first\s+session\b|'
    r'first\s+(?:ever\s+)?(?:[A-Za-z]+\s+){0,2}?'
    r'(?:class|practice|lesson|rehearsal|session|game|meet|clinic)\b|'
    r'(?:classes|practices?|season|lessons)\s+(?:begin|start)s?\b|'
    r'opening\s+day\b|season\s+opener\b'
    r')', re.IGNORECASE)
# Same not-a-session vetoes first_session.py uses ("First grade picnic",
# "first aid", "first-come first-served").
_FIRST_DAY_VETO_RE = re.compile(
    r'\bfirst[\s-](?:come|served|grade|graders?|aid|name|floor|choice)\b',
    re.IGNORECASE)

_FULL_DATE_RE = re.compile(r'\s*(\d{4})-(\d{2})-(\d{2})')


def first_day_year_sanity_enabled() -> bool:
    """FIRST_DAY_YEAR_SANITY_ENABLED flag (default OFF, read at CALL TIME so
    a Render env-var flip takes effect on the next scan, no redeploy).

    ON  = apply_first_day_year_guard re-anchors / nulls implausibly-far
          first-day event dates.
    OFF = no-op; the pipeline is byte-identical to legacy.
    Rollback: unset the env var."""
    try:
        from user_config import env_flag
        return env_flag('FIRST_DAY_YEAR_SANITY_ENABLED', default_on=False)
    except Exception:
        return False


def is_first_day_title(title: Optional[str]) -> bool:
    """True when `title` claims a program's first day / first session /
    classes-begin — the only class of event this guard may touch."""
    t = (title or '').strip()
    if not t:
        return False
    if _FIRST_DAY_VETO_RE.search(t):
        return False
    return bool(_FIRST_DAY_TITLE_RE.search(t))


def _parse_iso_date(date_str) -> Optional[datetime.date]:
    if not date_str or not isinstance(date_str, str):
        return None
    m = _FULL_DATE_RE.match(date_str)
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def reanchor_first_day_date(date_str: Optional[str],
                            anchor: datetime.date
                            ) -> Optional[Tuple[Optional[str], str]]:
    """Decide what an implausibly-far first-day `date_str` should become,
    relative to `anchor` (the source email's date).

    Returns None when the date is fine (missing, unparseable, or within the
    forward window — the caller leaves the item alone). Otherwise returns
    (new_date_str_or_None, action) with action in ('reanchored', 'nulled'):

      * 'reanchored' — the same month/day one year earlier lands INSIDE
        [anchor, anchor + FIRST_DAY_MAX_FORWARD_DAYS]: the only plausible
        reading, so the year is re-anchored (any ' HH:MM' suffix is kept).
      * 'nulled' — the year-earlier alternative is a past date (the
        date_reader roll's own signature) or doesn't exist (Feb 29):
        ambiguous, so the date is dropped rather than guessed.
    """
    d = _parse_iso_date(date_str)
    if d is None:
        return None
    if (d - anchor).days <= FIRST_DAY_MAX_FORWARD_DAYS:
        return None
    try:
        alt = d.replace(year=d.year - 1)
    except ValueError:  # Feb 29 with no earlier-year twin
        return (None, 'nulled')
    if anchor <= alt <= anchor + datetime.timedelta(
            days=FIRST_DAY_MAX_FORWARD_DAYS):
        suffix = date_str[10:] if isinstance(date_str, str) else ''
        return (alt.strftime('%Y-%m-%d') + suffix, 'reanchored')
    return (None, 'nulled')


def apply_first_day_year_guard(
    events: Optional[List[Dict]],
    anchors: Optional[Dict[str, datetime.date]] = None,
    default_anchor: Optional[datetime.date] = None,
) -> List[Dict]:
    """Re-anchor or null the date of first-day-titled events stamped more
    than ~9 months past their source email's date. Mutates matching events
    IN PLACE and NEVER removes one (house rule: nulling a date is
    acceptable, dropping an item is not). Returns the list of touched
    events (each carries `_first_day_year_sanity` = 'reanchored'/'nulled').

    `anchors` maps gmail_id/source_email_id -> the email's own received
    date; `default_anchor` (today when None) covers events with no mapped
    email. Flag-gated (FIRST_DAY_YEAR_SANITY_ENABLED, default OFF) and
    fail-open: OFF or any error returns [] with nothing touched.
    """
    if not events:
        return []
    if not first_day_year_sanity_enabled():
        return []
    touched: List[Dict] = []
    try:
        anchors = anchors or {}
        fallback = default_anchor or datetime.date.today()
        for ev in events:
            if not isinstance(ev, dict):
                continue
            title = (ev.get('title') or '').strip()
            if not is_first_day_title(title):
                continue
            date_str = ev.get('date') or ev.get('start_time') or ''
            d = _parse_iso_date(date_str)
            if d is None:
                continue
            gid = ev.get('gmail_id') or ev.get('source_email_id') or ''
            anchor = anchors.get(gid) or fallback
            # EXEMPT: the event's own text names the stamped year — a real
            # early announcement ("first day is June 24, 2027"), never touch.
            haystack = ' '.join(str(ev.get(k) or '') for k in
                                ('title', 'description', 'source_subject',
                                 'sentence'))
            if str(d.year) in haystack:
                continue
            verdict = reanchor_first_day_date(date_str, anchor)
            if verdict is None:
                continue
            new_date, action = verdict
            old = date_str
            # Apply per-field so each keeps its own ' HH:MM' suffix.
            for field in ('date', 'start_time'):
                fv = ev.get(field)
                if _parse_iso_date(fv) is None:
                    continue
                fverdict = reanchor_first_day_date(fv, anchor)
                if fverdict is None:
                    continue
                ev[field] = fverdict[0]
            ev['_first_day_year_sanity'] = action
            touched.append(ev)
            print(f"[first-day-year-sanity] {action} {title!r}: "
                  f"{old!r} -> {new_date!r} (anchor {anchor.isoformat()})")
    except Exception as e:
        print(f"[first-day-year-sanity] guard skipped (non-fatal): {e}")
    return touched
