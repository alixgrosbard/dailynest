"""Is it safe to restart the box right now?

2026-08-26. Three deploys went out at 11:05, 11:23 and 11:31 UTC, all
inside the 7am ET send wave, and each restart killed a letter that was
mid-flight. Nothing stopped them because nothing could answer the
question. This module answers it.

Two facts, both cheap:

1. THE CLOCK. The send hours are measured, not guessed — the same
   census `digest_qa.quiet_window_state` is built on (2026-08-07: every
   active user's `digest_time` converted through their own timezone to
   UTC). 11:00 UTC carries 26 families and 23:00 UTC carries 20; those
   are the hours a restart is most likely to land on somebody's letter.

2. THE FLOOR. How many digest jobs are marked 'running' this second. A
   restart during any of those kills that letter, whatever hour it is.
   The clock is a probability; this is a fact, and it outranks the
   clock in both directions.

Read-only, no key, no PII — counts and clock only — so an agent with no
ADMIN_KEY can check before it ships. Served at GET /deploy-safety.

Why gunicorn's `--graceful-timeout 600` does not already cover this: a
digest does not run inside a request. The scheduler, the catch-up and
the watchdog retry all dispatch `run_digest_for_user` into a DAEMON
thread. Gunicorn's graceful shutdown waits on in-flight REQUESTS, and a
daemon thread does not hold the process open at all — it dies with the
worker, mid-letter, with no chance to record where it got to. Ten
minutes of grace buys a digest send nothing.
"""

from __future__ import annotations

from datetime import datetime, timezone

# The census, 2026-08-07 (digest_qa.py holds the same numbers and the
# quiet band derived from them). Hour in UTC -> families whose digest
# starts in it. Update this when the census is re-run; do not guess.
SEND_CENSUS_UTC = {
    23: 20, 11: 26, 12: 5, 14: 5, 10: 2,
    0: 1, 1: 1, 9: 1, 13: 1, 16: 1, 21: 1,
}

# An hour where enough letters start that a restart is very likely to
# land on one.
HEAVY_THRESHOLD = 10

# A letter takes minutes, not seconds, so an hour's sends spill into the
# next one. Treat the hour after a send hour as still busy.
SPILL_HOURS = 1


def heavy_hours_utc():
    return sorted(h for h, n in SEND_CENSUS_UTC.items()
                  if n >= HEAVY_THRESHOLD)


def busy_hours_utc():
    """Every hour a send may still be running in, spill included."""
    hours = set()
    for hour in SEND_CENSUS_UTC:
        for offset in range(SPILL_HOURS + 1):
            hours.add((hour + offset) % 24)
    return sorted(hours)


def window_label(hour):
    return f"{hour:02d}:00-{(hour + 1) % 24:02d}:00 UTC"


def next_quiet_hour_utc(now=None):
    """The next hour with no sends starting and no spill. None if there
    is somehow no quiet hour at all."""
    now = now or datetime.now(timezone.utc)
    busy = set(busy_hours_utc())
    for step in range(1, 25):
        hour = (now.hour + step) % 24
        if hour not in busy:
            return hour
    return None


def clock_state(now=None):
    """(busy, heavy, sentence) for the hour we are in. Pure function."""
    now = now or datetime.now(timezone.utc)
    hour = now.hour
    heavy = hour in heavy_hours_utc()
    starting = SEND_CENSUS_UTC.get(hour, 0)
    busy = hour in busy_hours_utc()

    if heavy:
        return True, True, (
            f"{window_label(hour)} is a heavy send window — {starting} "
            f"families' briefings start in it. Do not restart.")
    if starting:
        one = starting == 1
        return True, False, (
            f"{window_label(hour)} is a send window — {starting} "
            f"famil{'y' if one else 'ies'} "
            f"{'starts' if one else 'start'} their briefing in it.")
    if busy:
        prev = (hour - 1) % 24
        return True, False, (
            f"{window_label(hour)} has no sends of its own, but "
            f"{window_label(prev)} does and a briefing takes minutes, so "
            f"one may still be running.")
    return False, False, f"{window_label(hour)} has no scheduled sends."


# Extra letter builds (scheduler catch-up, digest recovery) wait while this
# many letters are already being written in this process. Scheduled sends
# and watchdog retries do not wait on it. Above the letters pool (10) on
# purpose, so a full pool never shuts catch-up out entirely. Nov 3 code
# review, 2026-11-12.
MAX_EXTRA_BUILDS_IN_FLIGHT = 15


def extra_builds_must_wait():
    """(wait, count): True while this process is already writing
    MAX_EXTRA_BUILDS_IN_FLIGHT letters. Counts live build threads
    (job_liveness), never digest_jobs rows, so rows a killed process left
    'running' cannot hold catch-up back after a restart. Fails open: a
    count that cannot be read lets the build start, as before this rule."""
    try:
        import job_liveness
        count = job_liveness.live_count()
    except Exception:                             # noqa: BLE001 — fail-open
        return False, None
    return count >= MAX_EXTRA_BUILDS_IN_FLIGHT, count


def digests_in_flight(db):
    """How many digest jobs are marked 'running' right now.

    Returns (count, error). A count we cannot read is not zero, so the
    caller treats an error as "assume something is running".
    """
    try:
        with db._connection() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM digest_jobs "
                "WHERE status = 'running'").fetchone()
        return (int(row[0]) if row else 0), ''
    except Exception as e:                        # noqa: BLE001 — fail-soft
        return None, str(e)[:200]


def restart_safety(db=None, now=None):
    """The whole answer, as a JSON-safe dict. Never raises."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    out = {
        'utc_now': now.strftime('%Y-%m-%d %H:%M:%S') + 'Z',
        'hour_utc': now.hour,
        'in_send_window': True,
        'heavy_send_window': False,
        'digests_in_flight': None,
        'safe_to_restart': False,
        'verdict': '',
        'why': [],
        'heavy_windows_utc': [window_label(h) for h in heavy_hours_utc()],
        'next_quiet_hour_utc': None,
    }
    try:
        busy, heavy, sentence = clock_state(now)
        out['in_send_window'] = busy
        out['heavy_send_window'] = heavy
        out['why'].append(sentence)

        in_flight, err = (None, '')
        if db is not None:
            in_flight, err = digests_in_flight(db)
        out['digests_in_flight'] = in_flight
        if err:
            out['why'].append(
                f"Could not count briefings in flight ({err}), so assume "
                f"one is running.")
        elif in_flight:
            out['why'].append(
                f"{in_flight} briefing{'' if in_flight == 1 else 's'} "
                f"being written right now. A restart kills "
                f"{'it' if in_flight == 1 else 'them'} mid-letter.")
        elif in_flight == 0:
            out['why'].append('No briefings in flight.')

        floor_clear = (in_flight == 0)
        out['safe_to_restart'] = bool(floor_clear and not busy)
        nq = next_quiet_hour_utc(now)
        out['next_quiet_hour_utc'] = window_label(nq) if nq is not None else None

        if out['safe_to_restart']:
            out['verdict'] = 'Safe to restart.'
        elif not floor_clear:
            out['verdict'] = 'Do not restart — a briefing is being written.'
        elif heavy:
            out['verdict'] = ('Do not restart — this is a heavy send '
                              'window.')
        else:
            out['verdict'] = ('Wait — this hour can still be sending. '
                              f"Next clear hour: {out['next_quiet_hour_utc']}.")
    except Exception as e:                        # noqa: BLE001 — fail-soft
        out['verdict'] = f'Could not tell ({e}). Assume it is not safe.'
        out['safe_to_restart'] = False
    return out
