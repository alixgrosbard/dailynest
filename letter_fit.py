"""One briefing fits in Gmail and reads as what matters now.

Founder 2026-09-20, reading Meg Vlasto's Sunday letter (60 rows,
107 KB, Gmail cut it off with "View entire message"): "We need to trim it
and make sure only important items are in. And set up a way to make sure
it stays that way and is true for all users."

Measured off the delivered Resend HTML that morning, the weight was:

  28 KB   an invisible HTML comment (the "what changed since yesterday"
          snapshot) that the NEXT morning's build reads back out of
          ``digest_history`` and that Gmail never shows. A quarter of the
          mailed bytes.
  71 KB   53 rows at ~1.3 KB each: three signed links (calendar, source,
          hide), a detail line, and nested table markup per row.
   8 KB   header, the Sunday planning panel and the footer.

And the one-brain renderer had no size ladder at all: the 1.0 never-clip
tiers are skipped on this path by design, so a fat letter shipped fat.
About a third of the fleet's letters were past Gmail's line that week.

Three rules, all deterministic, all in this module, all behind ONE kill
switch (``ONE_BRAIN_FIT_LETTER``, unset = ON, set ``0`` for the pre-fit
letter byte for byte):

1. **Invisible weight never rides in the mail.** The snapshot comment is
   stripped from the copy handed to Resend. The copy written to
   ``digest_history`` keeps it, so tomorrow's "what changed" comparison
   still has its baseline. Nothing a parent can see changes.

2. **The near window is the letter; further out is a glance.** Today,
   tomorrow and the next ``NEAR_DAYS`` days render in full. Beyond that,
   a row renders as one compact line (date, title, time, kid, one source
   link) under a "Further out" heading, UNLESS it still needs the parent:
   a writer-marked must-know row, any to-do with a deadline, a school
   closure day (childcare planning), a curated row, or an event carrying
   nested to-dos. Those stay full however far out they are. A compact row
   is the same fact, present once, in the same chronological spine; it
   grows back to a full row as its date enters the near window. Nothing
   is deleted and nothing is hidden.

3. **A ladder that ends under Gmail's line.** If the mailed bytes are
   still over the renderer's own soft budget after rule 2, the ladder
   tightens one notch at a time and re-renders: first every row beyond
   the near window goes compact (must-know and deadlines included), then
   the rows between tomorrow and the end of the near window go compact
   too (today and tomorrow never do). If the letter is STILL over the
   hard ceiling, the farthest-out compact rows that carry no obligation
   are deferred to a later morning, farthest first, with an honest count
   in the letter ("N more further out"). Must-know rows, to-dos, school
   closures and curated rows are never deferred. A letter that cannot be
   fitted by any of this ships as it is and says so in the log; the
   existing pre-send ``gmail_clip`` finding keeps it visible on the
   nightly scoreboard.

The fleet guarantee is the ladder plus the nightly regression check on
the Production Log row (mailed bytes of yesterday's letters against the
clip line), so a regression shows up as a failing check the next
morning, not as a customer's "View entire message" link.

SUNSET: rule 1 and rule 3 are correctness floors and retire the switch
after two clean fleet weeks (make them unconditional). Rule 2's near
window is a product decision the founder can move by changing NEAR_DAYS.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

from user_config import env_flag

FLAG = 'ONE_BRAIN_FIT_LETTER'

# Rows dated within this many days of today render in full. Beyond it, a
# row that carries no obligation renders as one compact line.
NEAR_DAYS = 7

# Rough mailed size of one compact row (measured: ~450-650 bytes with a
# source link and a hide link). Only used to decide how many far rows the
# deferral step drops per re-render; the loop re-measures every pass.
COMPACT_ROW_BYTES = 600

# The ladder never re-renders more than this many times in the deferral
# step. Each pass removes at least one row, so this is a hard cap on the
# letter's render cost, not a tuning knob.
MAX_DEFER_PASSES = 6

# Ladder notches. 0 is the product rule (rule 2 above); 1 and 2 are the
# byte-pressure tightenings; the deferral count is tracked separately.
LEVEL_PRODUCT = 0
LEVEL_FAR_ALL_COMPACT = 1
LEVEL_WEEK_COMPACT = 2

FURTHER_OUT_HEADING = 'Further out'

_SNAPSHOT_RE = re.compile(r'<!--dn-briefing-snapshot:[A-Za-z0-9_-]+-->')


def enabled() -> bool:
    """Kill switch, unset = ON. Read at call time."""
    return env_flag(FLAG, default_on=True)


# ------------------------------------------------------------------ rule 1
# Invisible per-row origin tags (row_origin.py). They live in the stored
# copy so measurement can read them and never ride to Resend.
_ORIGIN_ATTR_RE = re.compile(r' data-dn-origin(?:-merged)?="[a-z_,]*"')
_CLEAN_HELD_RE = re.compile(r'<!--dn-clean-held:[^>]*-->')
_SINCE_NOTE_RE = re.compile(r'<!--dn-since:[A-Za-z0-9_-]+-->')


def mailed_html(html: str) -> str:
    """The bytes Resend gets: the letter without its invisible snapshot
    and without its invisible row-origin tags.

    The stored copy (``digest_history``, ``held_digests``) is never touched
    here; callers strip only the value they hand to the provider. The
    origin tags are removed whether or not the fit switch is on, so the
    mailed bytes equal what they were before the tags existed.
    """
    if not html:
        return ''
    html = _ORIGIN_ATTR_RE.sub('', html)
    # The clean letter's invisible list of far-off rows held back today
    # (clean_letter.py) is for carry_forward, never for the inbox.
    html = _CLEAN_HELD_RE.sub('', html)
    # The since-yesterday note (since_yesterday.py) is tomorrow's baseline,
    # never for the inbox.
    html = _SINCE_NOTE_RE.sub('', html)
    if not enabled():
        return html
    return _SNAPSHOT_RE.sub('', html)


def mailed_bytes(html: str) -> int:
    return len((mailed_html(html) or '').encode('utf-8'))


# ------------------------------------------------------------------ rule 2
def row_day(kind: str, item: Dict) -> Optional[date]:
    value = str((item or {}).get('date' if kind == 'event' else 'deadline')
                or '').strip()
    try:
        return datetime.strptime(value[:10], '%Y-%m-%d').date()
    except (TypeError, ValueError):
        return None


def is_school_closure(item: Dict) -> bool:
    """A published or written no-school day: a parent plans childcare
    around it, so it keeps its full row however far out it is."""
    if not isinstance(item, dict):
        return False
    if str(item.get('_school_calendar_kind') or '').strip() == 'no_school':
        return True
    try:
        import school_calendar as _sc
        return _sc.classify(str(item.get('title') or '')) == 'no_school'
    except Exception:
        return False


def _is_curated(item: Dict) -> bool:
    try:
        import row_hygiene as _rh
        return bool(_rh.is_curated(item))
    except Exception:
        return False


def keeps_full_beyond_window(kind: str, item: Dict) -> bool:
    """A far-out row that still needs the parent renders in full."""
    if not isinstance(item, dict):
        return False
    if kind == 'action':
        return True
    if str(item.get('_editorial_layer') or '').strip() == 'must_know':
        return True
    if item.get('_context_actions'):
        return True
    # A game row that absorbed its coach update and its snack duty (the
    # one-brain game grouping folds those into its detail line) carries
    # more than one fact, one of them a duty; a compact line would drop it.
    if item.get('_context_event_titles') or item.get('_game_source_members'):
        return True
    if is_school_closure(item) or _is_curated(item):
        return True
    return False


def deferrable(kind: str, item: Dict) -> bool:
    """Only a far-out row carrying no obligation may wait for a later
    morning. Everything rule 2 keeps full is also never deferred."""
    return not keeps_full_beyond_window(kind, item)


def is_far(day: Optional[date], today: date) -> bool:
    return day is not None and day > today + timedelta(days=NEAR_DAYS)


def render_mode(kind: str, item: Dict, day: Optional[date], today: date,
                level: int) -> str:
    """'full' or 'compact' for one dated row at one ladder notch.

    Undated rows, today and tomorrow are always full. Level 0 is the
    product rule; level 1 compacts every far row; level 2 also compacts the
    rest of the near window beyond tomorrow, must-know rows excepted.
    """
    if day is None or day <= today + timedelta(days=1):
        return 'full'
    far = is_far(day, today)
    # Compact rendering skips nested children in the chronological section,
    # so retain events that carry them even during pressure fallback.
    if item.get('_context_actions'):
        return 'full'
    if level >= LEVEL_WEEK_COMPACT and not far:
        if str(item.get('_editorial_layer') or '') == 'must_know':
            return 'full'
        if kind == 'action':
            return 'full'
        return 'compact'
    if not far:
        return 'full'
    if level >= LEVEL_FAR_ALL_COMPACT:
        return 'compact'
    return 'compact' if not keeps_full_beyond_window(kind, item) else 'full'


def plan_deferrals(far_rows: Iterable[Tuple[date, str, Dict]],
                   count: int) -> List[int]:
    """Which far rows (by position in ``far_rows``) wait for a later
    morning: the farthest-out deferrable rows first, at most ``count``."""
    if count <= 0:
        return []
    candidates = [(day, idx) for idx, (day, kind, item)
                  in enumerate(far_rows) if deferrable(kind, item)]
    candidates.sort(key=lambda pair: (pair[0], pair[1]), reverse=True)
    return sorted(idx for _day, idx in candidates[:count])


def deferred_line(count: int) -> str:
    if count <= 0:
        return ''
    noun = 'thing' if count == 1 else 'things'
    return (f'{count} more {noun} further out. '
            f'They will show up here as they get closer.')
