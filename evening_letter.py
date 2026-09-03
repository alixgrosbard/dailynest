"""An evening Digest 2.0 letter never says "Today" and never shows a
stale today row.

Founder rule, 2026-09-02: "We can't say 'today' in an evening digest.
It should say tomorrow and not show earlier events." Anchor: Nora
Murphy's 7pm Central letter on Sep 1 led with "Today: Eisenhower: first
day of kindergarten" twelve hours after it happened.

An "evening letter" is a Digest 2.0 send whose SLOT -- the family's own
send time, `users.digest_time` -- is at or after 15:00 local. In one:
  - a row dated TODAY with no confidently-parsed clock time still in
    the future at the slot leaves the render entirely. Aged out, not
    hidden to the footer, not deleted from the store.
  - a row dated TODAY whose clock time IS still in the future at the
    slot (e.g. slot 19:00, event 20:30) survives and is tagged
    `_evening_tonight` so the section renderer can eyebrow it "Tonight"
    instead of "Today" / "Later tonight".
  - the subject, preheader and the opening "one thing" line never lead
    with a today row; they lead with TOMORROW's first row instead.

Digest 2.0 only (`digest_sender.DigestSender._is_oneshot_render()`).
Morning/afternoon sends (before 15:00 local) are untouched either way --
`is_evening_hour()` is False for them, so nothing in this module fires.

Kill switch EVENING_LETTER_TOMORROW, unset = ON; set to a falsy value
for the byte-identical pre-feature render. Read at call time.

SUNSET: retire when the Ledger renderer (LETTER_LEDGER_LIVE_ENABLED)
owns day framing end to end.
"""

from __future__ import annotations

import os
import re
from typing import Optional, Sequence, Tuple

FLAG = 'EVENING_LETTER_TOMORROW'

# The family's send SLOT at or after this local hour makes the letter
# "evening" for the purposes of this module.
EVENING_SLOT_HOUR = 15

# A row whose clock time is within this many minutes of the slot (before
# or after) still counts as "still in the future at the slot" -- mirrors
# the 15-minute grace the rest of the 2.0 renderer already uses for
# "starting now" items.
GRACE_MINUTES = 15


def enabled() -> bool:
    """EVENING_LETTER_TOMORROW -- kill switch, unset = ON. Read at call
    time so a Render env-var flip takes effect on the next send."""
    return (os.environ.get(FLAG, '') or '').strip().lower() \
        not in ('0', 'false', 'no', 'off')


def is_evening_hour(hour) -> bool:
    """True once the local hour is at or after EVENING_SLOT_HOUR."""
    try:
        return int(hour) >= EVENING_SLOT_HOUR
    except (TypeError, ValueError):
        return False


def slot_hour_minute(user_obj: Optional[dict], explicit_hour=None,
                      explicit_minute=None) -> Tuple[int, int]:
    """The (hour, minute) of the send SLOT this letter is being built
    for.

    An explicit override -- the freeze/pre-build path's own release
    slot, when it is known -- wins. Otherwise this falls back to the
    family's LATEST configured slot in `users.digest_time` (a comma
    list for a twice-daily account), per spec: "if you cannot determine
    it, fall back to the family's latest slot." Reuses
    `digest_recovery.slot_times`, the module that already owns parsing
    that comma list, rather than re-implementing it here."""
    if isinstance(explicit_hour, int):
        try:
            minute = int(explicit_minute or 0)
        except (TypeError, ValueError):
            minute = 0
        return explicit_hour, minute
    try:
        from digest_recovery import slot_times
        slots = list(slot_times(user_obj or {}) or [])
    except Exception:
        slots = []
    if not slots:
        slots = [(7, 0)]
    return max(slots)


def release_local_hour(release_at_iso, user_obj: Optional[dict]):
    """The local hour a PARKED letter will mail, read off the park's
    release stamp in the family's own timezone. None when unreadable.

    Meg Roth 2026-09-02: her 7pm letter was pre-built at 1:30pm local,
    so the render clock said afternoon and the evening rule stayed off;
    the letter said "Today: assessment today" at 8pm. For a parked
    letter the clock that matters is the hour it mails."""
    try:
        from datetime import datetime, timezone
        import pytz
        dt = datetime.fromisoformat(str(release_at_iso or '').replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        tz_name = ((user_obj or {}).get('timezone') or 'America/New_York').strip()
        return dt.astimezone(pytz.timezone(tz_name)).hour
    except Exception:  # noqa: BLE001
        return None


_TIME_RE = re.compile(r'^(\d{1,2}):(\d{2})')


def _parse_clock(date_field: str):
    """'YYYY-MM-DD HH:MM[:SS]' / 'YYYY-MM-DDTHH:MM' -> (hh, mm), or None
    when there is no confidently-parsed time component (all-day, blank,
    or an unparseable/ambiguous string)."""
    s = (date_field or '').strip()
    if len(s) < 10:
        return None
    time_part = s[10:].strip().lstrip('Tt').strip()
    if not time_part:
        return None
    m = _TIME_RE.match(time_part)
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    low = time_part.lower()
    if 'pm' in low and hh < 12:
        hh += 12
    elif 'am' in low and hh == 12:
        hh = 0
    if hh > 23 or mm > 59:
        return None
    return hh, mm


def row_still_live_at_slot(date_field: str, slot_hour: int, slot_minute: int,
                           end_date: str = None, today_str: str = None) -> bool:
    """True only when a TODAY row carries a confidently-parsed clock
    time still in the future (GRACE_MINUTES grace) at the family's send
    SLOT.

    An all-day / date-only row, or one whose time cannot be confidently
    read, is False -- conservative on purpose. This predicate decides
    whether the row survives AT ALL in an evening letter, which is a
    stricter question than `digest_sender.DigestSender.
    _v2_marquee_still_live` answers: that one only gates whether a
    today item may LEAD the marquee/subject and fails OPEN on
    ambiguity so a real event's lead is never wrongly blanked. Here,
    failing open on ambiguity would ship a row we cannot confirm is
    still relevant tonight, so an unreadable time is dropped instead.

    An in-progress multi-day span (start date before today, end date
    on/after today -- an overnight camp session, say) is still "live"
    tonight regardless of its own all-day start date.
    """
    if end_date and today_str:
        start = (date_field or '')[:10]
        end = (end_date or '')[:10]
        if start and start < today_str and end >= today_str:
            return True
    parsed = _parse_clock(date_field)
    if parsed is None:
        return False
    hh, mm = parsed
    return (hh * 60 + mm) + GRACE_MINUTES >= (slot_hour * 60 + slot_minute)


def filter_today_rows(rows: Sequence[dict], date_key: str, today_str: str,
                      slot_hour: int, slot_minute: int,
                      end_key: str = None,
                      keep_dateonly: bool = False,
                      keep_all: bool = False) -> Tuple[list, int]:
    """Split `rows` into (survivors, dropped_count).

    A row not dated today passes through untouched (identity-preserved,
    not copied). A row dated today is copied and tagged
    `_evening_tonight=True` when it survives `row_still_live_at_slot`;
    otherwise it is left out of the returned list entirely -- aged out,
    never routed to a hidden footer and never deleted from the store
    (the caller only ever holds a render-local `dict` copy of the row).

    `keep_dateonly=True` (to-dos): a row dated today with NO clock time
    is still due until midnight, so it survives tagged; only a today
    row whose clock time has already passed ages out.
    """
    survivors = []
    dropped = 0
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        date_val = (row.get(date_key) or '')
        if date_val[:10] != today_str:
            survivors.append(row)
            continue
        end_val = row.get(end_key) if end_key else None
        keep = row_still_live_at_slot(date_val, slot_hour, slot_minute,
                                      end_date=end_val, today_str=today_str)
        if not keep and keep_dateonly and _parse_clock(date_val) is None:
            keep = True
        if not keep and keep_all:
            # A to-do due today is still due (row hygiene keeps a past
            # to-do for three days; an evening letter must not be
            # stricter than tomorrow morning's).
            keep = True
        if keep:
            live = dict(row)
            live['_evening_tonight'] = True
            survivors.append(live)
        else:
            dropped += 1
    return survivors, dropped


_TODAY_WORD_RE = re.compile(r'\btoday\b', re.I)


def sanitize_today_word(text: Optional[str]) -> Optional[str]:
    """Replace a stray 'today' / 'Today' with 'tonight' / 'Tonight',
    preserving the original capitalization. Defense-in-depth for
    surfaces (subject, preheader, the opening "one thing" line) that
    compose their own sentence from a template rather than reading our
    `_evening_tonight`-tagged rows directly."""
    if not text:
        return text

    def _sub(m):
        w = m.group(0)
        return 'Tonight' if w[0].isupper() else 'tonight'

    return _TODAY_WORD_RE.sub(_sub, text)
