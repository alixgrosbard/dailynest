"""date_sanity.py — out-of-season guard.

When a school newsletter publishes a full-year calendar, the parser can
stamp many entries with a single date (e.g. an entire term's events landing
on one Sunday). The most VISIBLY-wrong result is a fixed-season holiday or
break showing up in the wrong month — "Presidents' Day", "Lunar New Year",
or "No DOE Bus Service During Winter Break" dated in June (Samantha R. /
Dalton). This guard flags events whose title names a well-known fixed-season
term that can't fall in the event's month, so the caller can route them to
the recoverable "We hid the following items" footer instead of cluttering
the digest.

Deliberately HIGH-PRECISION: it only fires on a short list of unambiguous,
fixed-season names, and only when the date is present and parseable. It is
NOT a general fix for date-flattening — undated/mis-dated items that aren't
named holidays are out of scope (they belong to the parser's date
extraction).
"""
import re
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
