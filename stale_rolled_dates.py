"""stale_rolled_dates.py — find the rows the unbounded weekday roll already
walked into this week.

THE ANCHOR (2026-09-07). A customer who signed up the day before had exactly
one dated to-do in her store: "Let school know if <kid> will not attend
Monday's field trip", due 7 September. The email it came off was received
**24 July**. 7 September was Labor Day and her preschool was closed, so a
brand new customer's first ever briefing was going to lead with a six-week-dead
field trip on a day nobody was at school.

`claude_parser._enforce_weekday_sanity` did that: one weekday in the row's
words, a parsed date that did not land on it, and then `while new_date < today:
+= 7` with no bound. The parser fix caps the drift at
`ClaudeParser._WEEKDAY_SANITY_MAX_DRIFT_DAYS`. **That only stops new rows.**
The rows already sitting in customers' accounts are what reaches their letter
tomorrow morning, so they need a retro pass — the same shape as
`/admin/civic-sweep`, which exists for exactly this reason.

THE FREE EVIDENCE. A Gmail message id encodes its own timestamp: the first 11
hex digits are milliseconds since the epoch. `19f94b0b725ebbe7` decodes to
2026-07-24 15:13 UTC, which is how we know that row is a summer email. No
Gmail call, no model call, no new column, nothing to backfill. It is also the
only thing that can catch this class: the pre-send checker sees a row saying
"Monday's field trip" dated a Monday and is right to call it consistent. Only
the received date reveals the lie.

An id we cannot read is **unknown**, and unknown is never swept: a non-hex id
(texted content, calendar synthetics), an id shorter than 11 hex digits, or a
timestamp outside 2015..now+1yr all abstain rather than guess.

THE ACTION IS UNDATE, NEVER DELETE AND NEVER HIDE. This is the established
`date_suspect` answer (COMMUNITY_NEWS_DEADLINE_GUARD, the check rubric): the
row is real, its DATE is a fabrication, so it keeps its words and loses the
claim. An undated to-do still renders under "Date to confirm". Deleting or
hiding it would be the cardinal sin the north star names.

TWO GUARDS ON TOP OF THE FOUR CONDITIONS, both to keep a real date safe:

- The single weekday must appear where the VALIDATOR could read it (the row's
  own title/task, plus the subject only when that email produced one dated
  row — the second half of the parser fix). A weekday found only in a
  description means the override never fired on this row, so its date is not
  ours to take. `description` still counts toward the multi-weekday veto,
  where it can only ever make us more conservative.
- A row whose own words name the stored calendar date ("Monday September 21")
  is corroborated and left alone. A far-off Monday that the sender spelled out
  is a real date the parser never had to guess at.

Pure and side-effect-free. No DB, no model, no network. The one number it
cannot make up is the cap: it is imported by name from the parser so this
sweep and the fix can never disagree about what counts as too far, and a
failed import raises `CapUnavailable` so the drawer refuses to run rather
than sweeping against a guessed 10.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

# Same seven names, same word-boundary match, as the validator builds inline.
WEEKDAY_NAMES = ('monday', 'tuesday', 'wednesday', 'thursday',
                 'friday', 'saturday', 'sunday')
_WEEKDAY_IDX = {n: i for i, n in enumerate(WEEKDAY_NAMES)}
_WEEKDAY_RE = re.compile(r'\b(' + '|'.join(WEEKDAY_NAMES) + r')\b', re.IGNORECASE)

# A Gmail message id is lowercase hex. 11 digits is the whole timestamp for
# any date this product will ever see (0xFFFFFFFFFFF is the year 2527), so a
# shorter id is not one and slicing it would invent a number.
_GMAIL_ID_RE = re.compile(r'^[0-9a-f]{11,}$', re.IGNORECASE)

# Anything outside this is not a received date, it is a decode accident.
_PLAUSIBLE_FLOOR = date(2015, 1, 1)
_PLAUSIBLE_CEILING_DAYS = 366

_MONTHS = ('january', 'february', 'march', 'april', 'may', 'june', 'july',
           'august', 'september', 'october', 'november', 'december')

# Verdicts. Exactly one is ACTED on.
ACT_VERDICT = 'stale_rollforward'


class CapUnavailable(RuntimeError):
    """The parser's drift cap could not be read. Refuse to sweep."""


def drift_cap_days() -> int:
    """The cap, read from the parser by name.

    CLAUDE.md's measurement-parity rule: the sweep must not carry its own
    copy of 10. If the parser cannot be imported, or the constant is gone or
    nonsense, this raises and the caller refuses to sweep — guessing the
    number is how a cleanup tool starts disagreeing with the fix it exists to
    finish.
    """
    try:
        from claude_parser import ClaudeParser
        cap = int(ClaudeParser._WEEKDAY_SANITY_MAX_DRIFT_DAYS)
    except Exception as e:                               # noqa: BLE001
        raise CapUnavailable(
            f'claude_parser.ClaudeParser._WEEKDAY_SANITY_MAX_DRIFT_DAYS is '
            f'unreadable ({type(e).__name__}: {e}); refusing to sweep against '
            f'a guessed cap') from e
    if cap <= 0:
        raise CapUnavailable(
            f'_WEEKDAY_SANITY_MAX_DRIFT_DAYS is {cap!r}; refusing to sweep')
    return cap


def received_date(gmail_id, now: date = None):
    """The date a Gmail message arrived, read off its own id.

    The first 11 hex digits are milliseconds since the epoch. Returns a
    ``date``, or ``None`` for anything we cannot read as one — a non-hex id,
    a short id, or a timestamp outside 2015..now+1yr. None means UNKNOWN and
    an unknown row is never swept.
    """
    s = str(gmail_id or '').strip()
    if not _GMAIL_ID_RE.match(s):
        return None
    try:
        ms = int(s[:11], 16)
        got = datetime.fromtimestamp(ms / 1000, timezone.utc).date()
    except Exception:                                    # noqa: BLE001
        return None
    today = now or datetime.now(timezone.utc).date()
    if got < _PLAUSIBLE_FLOOR or got > today + timedelta(days=_PLAUSIBLE_CEILING_DAYS):
        return None
    return got


def weekdays_mentioned(text) -> set:
    """Every weekday name in the text, lowercased. Same match the validator
    makes; the sweep's single-weekday condition is `len(...) == 1`."""
    return {m.lower() for m in _WEEKDAY_RE.findall(str(text or ''))}


def stored_date(row) -> str:
    """The row's own date, whichever column it lives in. YYYY-MM-DD or ''."""
    if not isinstance(row, dict):
        return ''
    for key in ('deadline', 'start_time', 'date'):
        v = str(row.get(key) or '').strip()
        if v:
            return v[:10]
    return ''


def names_stored_date(text, stored: date) -> bool:
    """True when the text spells out the stored calendar date.

    "Monday September 21" is a date the sender gave us, not one the weekday
    override invented, however far out it is. Corroboration only — a date in
    the text that CONTRADICTS the stored one proves nothing here and is not
    required to.
    """
    t = str(text or '').lower()
    if not t or not stored:
        return False
    if stored.isoformat() in t:
        return True
    month = _MONTHS[stored.month - 1]
    alts = {month, month[:3]}
    if stored.month == 9:
        alts.add('sept')
    names = '|'.join(sorted(alts, key=len, reverse=True))
    d, m, y = stored.day, stored.month, stored.year
    ord_ = r'(?:st|nd|rd|th)?'
    patterns = (
        rf'\b(?:{names})\.?\s+0?{d}{ord_}\b',            # September 21
        rf'\b0?{d}{ord_}\s+(?:{names})\b',               # 21 September
        rf'\b0?{m}[/-]0?{d}(?:[/-](?:{y}|{y % 100:02d}))?\b',   # 9/21, 9/21/26
    )
    return any(re.search(p, t) for p in patterns)


def _narrow_text(row, subject_is_evidence: bool) -> str:
    """Exactly what `_enforce_weekday_sanity` reads: the row's own title/task,
    and the subject only when that email produced a single dated row."""
    parts = [row.get('title'), row.get('task')]
    if subject_is_evidence:
        parts = [row.get('source_subject'),
                 row.get('source_subject_full')] + parts
    return ' '.join(str(p or '') for p in parts)


def _wide_text(row, subject_is_evidence: bool) -> str:
    """The narrow text plus the description. The description can only ADD a
    weekday, i.e. only ever trip the multi-weekday veto — it can never be the
    one weekday we act on."""
    return _narrow_text(row, subject_is_evidence) + ' ' + str(
        row.get('description') or '')


def assess(row, cap_days: int, subject_is_evidence: bool = True,
           now: date = None) -> dict:
    """One row in, one verdict out. The whole judgment lives here so the
    drawer, the tests and any later caller cannot drift.

    Verdicts, in the order they are decided:

      curated                     a person wrote this row; never touched
      no_stored_date              nothing to undate
      unparseable_stored_date     not a YYYY-MM-DD we can read
      no_source_id                no Gmail id, so no received date
      unreadable_source_id        id is not hex / not plausible -> UNKNOWN
      no_single_weekday           zero, or more than one, weekday named
      weekday_only_in_description the validator could not have moved this row
      date_not_on_mentioned_weekday   the override did not put it here
      within_cap                  an ordinary nudge or next-week roll
      stored_date_named_in_text   the sender spelled the date out
      stale_rollforward           ACT: undate it
    """
    out = {
        'verdict': '',
        'stored': '',
        'stored_weekday': '',
        'received': None,
        'drift_days': None,
        'weekday': '',
        'cap_days': cap_days,
    }
    if not isinstance(row, dict):
        out['verdict'] = 'no_stored_date'
        return out

    try:
        from curated_events import is_curated_row
        if is_curated_row(row):
            out['verdict'] = 'curated'
            return out
    except Exception:                                    # noqa: BLE001
        # Fail CLOSED on the floor: if we cannot tell whether a person wrote
        # this row, we do not take its date.
        out['verdict'] = 'curated'
        return out

    raw = stored_date(row)
    if not raw:
        out['verdict'] = 'no_stored_date'
        return out
    out['stored'] = raw
    try:
        stored = datetime.strptime(raw, '%Y-%m-%d').date()
    except Exception:                                    # noqa: BLE001
        out['verdict'] = 'unparseable_stored_date'
        return out
    out['stored_weekday'] = stored.strftime('%A')

    gid = str(row.get('source_email_id') or row.get('gmail_id') or '').strip()
    if not gid:
        out['verdict'] = 'no_source_id'
        return out
    got = received_date(gid, now=now)
    if got is None:
        out['verdict'] = 'unreadable_source_id'
        return out
    out['received'] = got.isoformat()
    out['received_weekday'] = got.strftime('%A')

    wide = weekdays_mentioned(_wide_text(row, subject_is_evidence))
    if len(wide) != 1:
        out['verdict'] = 'no_single_weekday'
        out['weekdays_seen'] = sorted(wide)
        return out
    name = next(iter(wide))
    out['weekday'] = name
    if name not in weekdays_mentioned(_narrow_text(row, subject_is_evidence)):
        out['verdict'] = 'weekday_only_in_description'
        return out

    if stored.weekday() != _WEEKDAY_IDX[name]:
        out['verdict'] = 'date_not_on_mentioned_weekday'
        return out

    drift = (stored - got).days
    out['drift_days'] = drift
    if drift <= cap_days:
        out['verdict'] = 'within_cap'
        return out

    if names_stored_date(_wide_text(row, subject_is_evidence), stored):
        out['verdict'] = 'stored_date_named_in_text'
        return out

    out['verdict'] = ACT_VERDICT
    return out
