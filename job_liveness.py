"""Process-local job liveness registry for the digest watchdog.

2026-09-13, Maisie's freeze build (job c5644611): the watchdog
(`database.Database.expire_stale_digest_jobs`) decides a `digest_jobs`
row is an "orphan" purely from its age. It has no way to ask "is the
thread that owns this row still alive right here" -- so a healthy
build that is simply slow (Gmail fetch + writer/checker model calls
over 301 emails) gets declared dead and retried. Her build was
dispatched at 09:12 UTC, declared orphaned at 10:47 (95 minutes, past
the 90-minute SLOW_TRIGGERS cutoff) while it was still running, and a
retry was spawned. The original finished fine at 11:34. The RETRY was
then itself declared orphaned at 12:18 and a THIRD build spawned. Three
full ~2h20m builds for one letter, on one gunicorn worker where
digests run in daemon threads on the same process as the watchdog.

The durable checkpoint lease (`briefing_builds`, checked earlier in the
same watchdog loop) already solves this correctly and would have
prevented all three retries -- but that service is off in production.
This module is its in-process, best-effort twin: a plain dict a build
thread writes into when it starts and clears when it's done, so the
watchdog (running in the SAME process, since it's one gunicorn worker)
can ask "is this job's thread actually still going" before declaring
it dead from age alone.

Deliberately dumb on purpose:
  - It knows nothing outside this process. A restart empties the
    registry, so a row left 'running' by a dead process (the case the
    watchdog exists to catch) still expires exactly as before.
  - It has its own ceiling (JOB_LIVENESS_MAX_MINUTES) independent of
    the watchdog's per-trigger thresholds, so a job that is registered
    but has been "running" absurdly long (a genuinely hung thread) is
    not protected forever.
  - No imports from any app module (main, database, database_pg,
    web_server) -- stdlib only -- so it can be imported by both
    database.py and database_pg.py with zero circular-import risk.
"""

import os
import threading
from datetime import datetime, timezone

_lock = threading.Lock()
_running = {}  # job_id -> {'user_id': ..., 'started_at': <aware UTC datetime>}

JOB_LIVENESS_MAX_MINUTES = 240


def liveness_max_minutes():
    """How long a registered job may run before this registry stops
    vouching for it and lets the watchdog's own age-based path decide.
    Read at call time; clamps to a sane range so a bad env value can't
    disable the ceiling entirely or make it useless.
    """
    raw = os.environ.get('JOB_LIVENESS_MAX_MINUTES')
    if raw is None:
        return JOB_LIVENESS_MAX_MINUTES
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return JOB_LIVENESS_MAX_MINUTES
    return max(60, min(720, value))


def mark_running(job_id, user_id=None):
    """Register a job as actively running on this worker. No-op on a
    falsy job_id (some callers create their own job_id lazily).
    """
    if not job_id:
        return
    with _lock:
        _running[job_id] = {
            'user_id': user_id,
            'started_at': datetime.now(timezone.utc),
        }


def mark_done(job_id):
    """Unregister a job. Never raises; no-op if it was never registered
    (or already removed) here.
    """
    if not job_id:
        return
    try:
        with _lock:
            _running.pop(job_id, None)
    except Exception:
        pass


def is_running(job_id):
    """Is this job currently registered as running on this worker."""
    if not job_id:
        return False
    with _lock:
        return job_id in _running


def running_minutes(job_id, now=None):
    """Minutes since this job was registered, or None if not registered."""
    if not job_id:
        return None
    with _lock:
        entry = _running.get(job_id)
    if not entry:
        return None
    now = now or datetime.now(timezone.utc)
    started_at = entry['started_at']
    delta = now - started_at
    return delta.total_seconds() / 60.0


def watchdog_leaves_running(job_id, now=None):
    """Should the watchdog leave this job alone this sweep because the
    build thread that owns it is still alive on THIS worker.

    Returns (True, reason) when the job is registered in this process
    and has been running less than liveness_max_minutes(). Returns
    (False, reason) otherwise -- not registered here (a restart, a
    different worker, or it genuinely finished/never started), or
    registered but past the ceiling (treated as hung; the watchdog's
    normal age-based path runs).

    Never raises -- a broken liveness check must never block the
    watchdog's real job of recovering actually-dead rows.
    """
    try:
        minutes = running_minutes(job_id, now=now)
        ceiling = liveness_max_minutes()
        if minutes is None:
            return False, 'not registered on this worker'
        if minutes < ceiling:
            return True, (
                f'build thread alive on this worker, {minutes:.0f} min in '
                f'(ceiling {ceiling})'
            )
        return False, (
            f'alive but past the {ceiling}-minute ceiling; treating as hung'
        )
    except Exception as e:
        return False, f'liveness check errored: {e}'


def running_jobs():
    """Snapshot of everything this worker currently thinks is running,
    for diagnostics. Not a live view -- copy at call time.
    """
    now = datetime.now(timezone.utc)
    with _lock:
        items = list(_running.items())
    result = []
    for job_id, entry in items:
        started_at = entry['started_at']
        minutes = (now - started_at).total_seconds() / 60.0
        result.append({
            'job_id': job_id,
            'user_id': entry.get('user_id'),
            'minutes': minutes,
        })
    return result


def live_count(now=None):
    """How many builds are really being written in this process right now:
    registered and not past the liveness ceiling. A row a dead process left
    'running' in digest_jobs is not here (a restart empties the registry),
    and a hung thread stops counting at the ceiling. Used by the shared
    limit on extra builds (send_window.extra_builds_must_wait)."""
    now = now or datetime.now(timezone.utc)
    ceiling = liveness_max_minutes()
    with _lock:
        starts = [e['started_at'] for e in _running.values()]
    return sum(1 for t in starts
               if (now - t).total_seconds() / 60.0 < ceiling)


def _reset_for_tests():
    """Clear the registry. Tests only."""
    with _lock:
        _running.clear()
