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
import os
from datetime import date as _date, datetime, timezone as _timezone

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


def normalize_as_of(value):
    """Coerce an `as_of` argument to 'YYYY-MM-DD', or None.

    The two durable read-filters in database.py (`get_week_ahead_events`,
    `get_open_action_items`) take an optional `as_of` day and bind it as a
    SQL PARAMETER (never interpolated). SQLite's `date('garbage')` returns
    NULL, and a NULL on either side of a `>=` makes the whole predicate NULL,
    which EXCLUDES the row — i.e. a malformed value would silently drop every
    item, the exact failure class these getters exist to avoid. So anything
    that isn't an unambiguous ISO day is rejected HERE and the caller falls
    back to the server-clock default: same behavior as before the parameter
    existed, never a drop.

    Accepts date/datetime objects, an ISO day, or a full ISO timestamp
    (leading 10 chars). Everything else -> None.
    """
    if value is None:
        return None
    try:
        # datetime is a subclass of date, so this covers both.
        if isinstance(value, _date):
            return value.strftime('%Y-%m-%d')
        s = str(value).strip()[:10]
        if len(s) != 10 or s[4] != '-' or s[7] != '-':
            return None
        y, m, d = s.split('-')
        if not (y.isdigit() and m.isdigit() and d.isdigit()):
            return None
        # Year clamp: SQLite's date() computes NULL past 9999-12-31, so
        # date('9999-11-01', '+61 days') is NULL and the upper bound NULLs —
        # dropping the ENTIRE result set, the exact blackout this validator
        # exists to prevent (measured: 9999-10-31 returns rows, 9999-11-01
        # returns zero). Postgres computes 10000-01-01 fine; the clamp is for
        # the SQLite backend, applied to both for parity. 1900..9000 is far
        # wider than any real "today" and far narrower than the overflow.
        if not (1900 <= int(y) <= 9000):
            return None
        # Rejects 2026-02-31 / 2026-13-01 and friends.
        _date(int(y), int(m), int(d))
        return s
    except Exception:
        return None


def user_local_as_of_enabled():
    """USER_LOCAL_AS_OF -- DEFAULT OFF. Gates whether the DIGEST call sites
    pass the parent's local day into the two durable read-filters
    (`Database.get_week_ahead_events`, `Database.get_open_action_items`).

    Those queries anchor on `date('now')`, which on Render is UTC. UTC is
    never BEHIND a US timezone, so between the UTC rollover in the parent's
    zone (20:00 ET in August, 19:00 ET once EST starts on 2026-11-01) and her
    local midnight, `date('now')` is already TOMORROW: every event and to-do
    dated TODAY is filtered out before the renderer ever sees it, with no
    Hidden-footer entry, because the row is never selected. One-directional:
    it can only drop, never add.

    OFF = every gated call site passes None and the getters keep using
    `date('now')`, byte-identical to today. Read at call time, so a Render env
    flip takes effect on the next digest run with no redeploy.

    KNOWN DIVERGENCE AT FLAG-ON (declared, accepted): the semantic-
    reconciliation input in main.py (the `_todos =
    db.get_open_action_items(user_id)` feed to semantic_reconciliation, its
    own flag/allowlist) deliberately stays on the server day. In the evening
    window a to-do due TODAY is then invisible to the nest-fold, so it renders
    as a standalone Today row instead of nested under its event. Cosmetic
    (fewer nest groups, never a missing row — a missing durable to-do can only
    produce fewer folds), and founder-allowlist-only. If it ever grates, gate
    that read too.
    """
    return (os.environ.get('USER_LOCAL_AS_OF', '') or '').strip().lower() in (
        '1', 'true', 'yes', 'on',
    )


def as_naive_datetime(value):
    """A stored timestamp as a naive datetime, or None when it cannot be read.

    SQLite hands back the text it stored ('YYYY-MM-DD HH:MM:SS', optionally
    with a fraction or an ISO 'T'); Postgres hands back a datetime. Callers
    that used to `datetime.strptime(row['expires_at'], ...)` threw a TypeError
    on Postgres and, with it swallowed, quietly treated the row as having no
    expiry. One reader for both engines. An aware datetime is converted to
    naive UTC."""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip().replace('Z', '+00:00')
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(_timezone.utc).replace(tzinfo=None)
    return parsed
