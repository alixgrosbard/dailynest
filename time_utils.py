"""Timezone-aware "today" for the digest pipeline (audit V11, 2026-05-29).

On Render the process clock is UTC. The digest's past-event gates and the
parser prompt's "TODAY'S DATE" must reflect the PARENT's local day, not the
server's UTC day — otherwise a west-of-UTC parent on an evening digest
(e.g. 7 PM PDT = 02:00 UTC the next calendar day) has same-day events
filtered out as "past" because UTC has already rolled over to tomorrow.

`tz_name` is an IANA name (e.g. 'America/Los_Angeles'), the same value the
scheduler already resolves per household (scheduler.py). When it's empty or
unknown, or pytz is unavailable, these helpers fall back to the legacy
server-local behavior so nothing changes for callers that don't pass a tz.
"""
from datetime import datetime, timezone as _timezone

try:
    import pytz
except Exception:  # pragma: no cover - pytz is a hard dep in prod
    pytz = None


def local_now(tz_name=None, now=None):
    """Current time in `tz_name`.

    now: optional injected base instant (for tests). Aware or naive UTC.
    Returns a tz-aware datetime in tz_name, or the legacy naive
    `datetime.now()` when tz_name is falsy/unknown.
    """
    if tz_name and pytz is not None:
        try:
            tz = pytz.timezone(tz_name)
            base = now if now is not None else datetime.now(_timezone.utc)
            if base.tzinfo is None:
                base = base.replace(tzinfo=_timezone.utc)
            return base.astimezone(tz)
        except Exception:
            pass
    # Legacy fallback: server-local (UTC on Render). Honor an injected `now`
    # so tests are deterministic; otherwise read the wall clock.
    return now if now is not None else datetime.now()


def today_iso(tz_name=None, now=None):
    """'YYYY-MM-DD' for the parent's local day in `tz_name`."""
    return local_now(tz_name, now).strftime('%Y-%m-%d')
