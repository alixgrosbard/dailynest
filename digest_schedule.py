"""One normalizer for digest_time, used by every path that writes it.

Until now there was NO server-side validation of digest_time anywhere. Both
write paths did `request.form.get('digest_time', '07:00')` and stored whatever
arrived; the nine-option <select> was the only thing keeping junk out. Replacing
that select with `<input type="time">` (so a parent can pick 6:30, not one of
nine) removes the last thing standing between the form and the cron, so the
check has to become real.

What downstream does with this string, and therefore what this must guarantee:

  * scheduler._schedule_household_digest  -> `map(int, t.split(':'))` into a
    CronTrigger, after splitting on ','. Raises on anything else.
  * scheduler._catch_up_missed_digests    -> same parse on the first element.
  * digest_sender                         -> `int(s.split(':')[0].split(',')[0])`
  * database.py get-cohort SQL            -> `SUBSTR(digest_time, 1, 2)`

So: zero-padded 24-hour HH:MM, or a comma-joined list of them.

The comma pair matters. A retired-but-live twice-daily customer stores
"07:00,19:00", and collapsing that to "07:00" is exactly the bug that made a
7 AM / 7 PM customer start getting 6 AM and 2 PM (scheduler derives the second
send as hour+8 when only one time is stored). Each part is normalized
independently and the pair is kept a pair.
"""
import re

DEFAULT_DIGEST_TIME = '07:00'
DEFAULT_TIMEZONE = 'America/New_York'

# Founder decision 2026-07-31: hour and half hour, nothing finer. We don't
# deliver minute precision -- the cron fires, then we scan the inbox and run the
# model, so the email lands several minutes after the chosen time. Offering 7:03
# claims an accuracy we don't have. 6:30 vs 7:00 is still a real choice.
HALF_HOUR_MINUTES = 30

# The last half hour of the day. Rounding 23:50 UP would wrap to 00:00, which is
# a different day, not a fifteen-minute nudge -- so the top of the range clamps.
_LAST_SLOT = 23 * 60 + 30

# "7:00 PM", "7pm", "07:00 p.m." -- an <input type="time"> never posts these,
# but a hand-crafted POST or a future control might, and reading "7:00 PM" as
# 07:00 would move her digest half a day.
_TWELVE_HOUR = re.compile(
    r'^(?P<h>\d{1,2})(?::(?P<m>\d{1,2}))?\s*(?P<ampm>[ap])\.?\s*m\.?$',
    re.IGNORECASE)
_TWENTY_FOUR = re.compile(r'^(?P<h>\d{1,2}):(?P<m>\d{1,2})$')


def _normalize_one(part):
    """One time value -> 'HH:MM', or None if it isn't a time."""
    part = (part or '').strip()
    if not part:
        return None

    m = _TWENTY_FOUR.match(part)
    if m:
        hour, minute = int(m.group('h')), int(m.group('m'))
    else:
        m = _TWELVE_HOUR.match(part)
        if not m:
            return None
        hour = int(m.group('h'))
        minute = int(m.group('m') or 0)
        if hour < 1 or hour > 12:
            return None
        if m.group('ampm').lower() == 'p':
            hour = hour if hour == 12 else hour + 12
        elif hour == 12:            # 12:30 AM is 00:30
            hour = 0

    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return f'{hour:02d}:{minute:02d}'


def _to_half_hour(hhmm):
    """'07:12' -> '07:00'. Rounds to the nearest half hour, ties going DOWN.

    step="1800" on the input constrains the native picker, but that's a client
    hint and a crafted POST ignores it, so the rule has to live here too.

    Rounding rather than rejecting: someone arriving with 07:12 should land on
    07:00, not get an error or fall back to a default that moves her an hour.

    Ties (:15 and :45) go DOWN, deliberately. The scan-and-model latency already
    pushes actual arrival later than the time she picked, so rounding up would
    compound a delay she can't see, while rounding down only ever delivers
    slightly earlier than asked. Earlier is harmless; later can mean she reads
    about the jersey after drop-off.
    """
    hour, minute = int(hhmm[:2]), int(hhmm[3:])
    total = hour * 60 + minute
    offset = total % HALF_HOUR_MINUTES
    if offset > HALF_HOUR_MINUTES // 2:
        total += HALF_HOUR_MINUTES
    total -= offset
    total = min(total, _LAST_SLOT)
    return f'{total // 60:02d}:{total % 60:02d}'


def normalize_digest_time(value, fallback=DEFAULT_DIGEST_TIME, half_hour=False):
    """Coerce a posted digest time to what the scheduler can parse.

    `fallback` is what to use when nothing in `value` is a time. Callers should
    pass the customer's CURRENT stored time: rewriting her to 07:00 because a
    form posted junk is itself a silent reschedule, which is the whole class of
    bug this module exists to end. A corrupt fallback lands on 07:00.

    `half_hour` snaps a value SHE JUST CHOSE to the hour or half hour. It is off
    by default and it never applies to `fallback`, because a stored 07:12 that
    predates the rule must survive the page being opened -- only a deliberate
    edit may move her time. Callers decide which case they're in; see
    is_same_time.

    Never raises -- a validator that throws inside a settings POST would be a
    500 on the page a customer just tried to save.
    """
    try:
        parts = str(value or '').split(',')
        out = []
        for part in parts:
            norm = _normalize_one(part)
            if norm and half_hour:
                norm = _to_half_hour(norm)
            # Two twins would schedule the same send twice. Can happen after
            # snapping, e.g. "07:10,07:20" both landing on 07:00.
            if norm and norm not in out:
                out.append(norm)
        if out:
            return ','.join(out)

        if fallback is not None and str(fallback) != str(value):
            return normalize_digest_time(fallback, fallback=None)
    except Exception:                            # noqa: BLE001 -- fail-safe
        pass
    return DEFAULT_DIGEST_TIME


def _strict(value):
    """Normalized form, or None if any part of it isn't a time.

    Deliberately unlike normalize_digest_time, which always returns something
    usable. For "did this change?" an unparseable value must not quietly
    resolve to the default and read as equal to a stored 07:00.
    """
    parts = str(value or '').split(',')
    out = []
    for part in parts:
        norm = _normalize_one(part)
        if not norm:
            return None
        if norm not in out:
            out.append(norm)
    return ','.join(out) if out else None


def is_same_time(posted, stored):
    """Did she actually change the time, or just submit the form?

    The browser posts the time field on every save, including the saves where
    she only flipped the Saturday-recap checkbox. This is what lets an untouched
    off-grid value (07:12, or a legacy pair) survive: unchanged means keep her
    stored bytes exactly, changed means snap the new choice to a half hour.

    Compared as times, not strings, so a stored "7:12" rendered back by the
    field as "07:12" still reads as untouched.
    """
    try:
        a = _strict(posted)
        return a is not None and a == _strict(stored)
    except Exception:                            # noqa: BLE001 -- fail-safe
        return False


def normalize_timezone(value, fallback=DEFAULT_TIMEZONE):
    """Coerce a posted timezone to one pytz can actually load.

    This is not cosmetic. scheduler._schedule_household_digest does
    `pytz.timezone(timezone_str)` and RETURNS on failure, so an unrecognized
    zone doesn't send her digest at the wrong hour -- it schedules no cron for
    her household at all and she silently stops getting digests. There was no
    check on this field on either write path.
    """
    import pytz
    for candidate in (value, fallback, DEFAULT_TIMEZONE):
        name = str(candidate or '').strip()
        if not name:
            continue
        try:
            pytz.timezone(name)
            return name
        except Exception:                        # noqa: BLE001 -- fail-safe
            continue
    return DEFAULT_TIMEZONE
