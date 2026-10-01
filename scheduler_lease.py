"""Only one running copy of the site runs the scheduler.

Today one box runs the web service, and a file lock in /tmp picks which
gunicorn worker on that box runs the scheduler. A file lock only works for
processes sharing one machine. Once the disk comes off the web service,
Render starts the new copy before it stops the old one, so for a minute or
two there are two machines, each with its own /tmp, and each would run the
scheduler: two copies of every send-hold release, every drip pass, every
catch-up loop.

This module adds a lease kept in the database (`app_state`, the same table
the outage pager's lock uses). The file lock still picks the worker on one
box; the lease picks the box. A process that does not hold the lease waits
and asks again every `POLL_SECONDS`. The holder renews every
`RENEW_SECONDS`; a holder that stops renewing (killed, frozen) is taken over
after `TTL_SECONDS`. A holder that finds someone else took over stops its
scheduler at once and goes back to waiting.

On shutdown the lease is given back, so the next copy takes over on its
next poll instead of waiting out the TTL.

Kill switch `SCHEDULER_LEASE` (unset = ON). `0` = the file lock alone, as
before. SUNSET: permanent; retire the switch after two clean weeks on
Postgres with the disk gone.
"""

from __future__ import annotations

import atexit
import os
import socket
import threading
import time
import uuid
from typing import Callable, Optional

LEASE_KEY = 'lease:scheduler'
TTL_SECONDS = 90
RENEW_SECONDS = 20
POLL_SECONDS = 20

_OWNER: Optional[str] = None
_owner_lock = threading.Lock()
_held = threading.Event()
_atexit_registered = False


def enabled() -> bool:
    raw = (os.environ.get('SCHEDULER_LEASE') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


def owner_id() -> str:
    """One id per process: machine, pid and a random tag, so a pid reused
    on another machine (or after a restart) is never mistaken for us."""
    global _OWNER
    with _owner_lock:
        if _OWNER is None:
            _OWNER = '%s:%s:%s' % (socket.gethostname(), os.getpid(),
                                   uuid.uuid4().hex[:8])
        return _OWNER


def held() -> bool:
    return _held.is_set()


def _acquire(acquire: Callable[[str, str, float], bool]) -> bool:
    return bool(acquire(LEASE_KEY, owner_id(), TTL_SECONDS))


def _default_acquire(key, owner, ttl):
    import app_state
    return app_state.acquire_lease(key, owner, ttl)


def _default_release(key, owner):
    import app_state
    app_state.release_lease(key, owner)


def _default_holder():
    import app_state
    return app_state.get(LEASE_KEY)


def wait_for_lease(*, acquire=None, sleep=time.sleep,
                   poll_seconds: float = POLL_SECONDS,
                   stop: Optional[threading.Event] = None) -> bool:
    """Block until this process holds the lease. Returns True when it does,
    False only if `stop` is set first.

    A database error is logged and retried; it never counts as holding the
    lease, because a second scheduler is the failure this exists to stop.
    """
    acquire = acquire or _default_acquire
    said_waiting = False
    while True:
        if stop is not None and stop.is_set():
            return False
        try:
            if _acquire(acquire):
                _held.set()
                _register_release()
                print('[scheduler-lease] held by %s' % owner_id())
                return True
            if not said_waiting:
                print('[scheduler-lease] another copy runs the scheduler; '
                      'waiting (asking every %ss)' % int(poll_seconds))
                said_waiting = True
        except Exception as e:  # noqa: BLE001
            print('[scheduler-lease] could not ask for the lease: %s' % e)
        sleep(poll_seconds)


def start_heartbeat(on_lost: Callable[[], None], *, acquire=None,
                    sleep=time.sleep, renew_seconds: float = RENEW_SECONDS,
                    ttl_seconds: float = TTL_SECONDS,
                    clock=time.monotonic,
                    stop: Optional[threading.Event] = None,
                    daemon: bool = True) -> threading.Thread:
    """Renew the lease every `renew_seconds` on a daemon thread.

    `on_lost` is called once, and the thread ends, when the lease is gone:
    either another copy now holds it, or renewing has failed for longer
    than the TTL (by then another copy may have taken over, so carrying on
    would risk two schedulers).
    """
    acquire = acquire or _default_acquire

    def _run():
        last_ok = clock()
        while True:
            sleep(renew_seconds)
            if stop is not None and stop.is_set():
                return
            try:
                if _acquire(acquire):
                    last_ok = clock()
                    continue
                print('[scheduler-lease] lost: another copy holds it now')
            except Exception as e:  # noqa: BLE001
                if clock() - last_ok < ttl_seconds:
                    print('[scheduler-lease] renew failed, will retry: %s'
                          % e)
                    continue
                print('[scheduler-lease] lost: could not renew for %ss: %s'
                      % (int(clock() - last_ok), e))
            _held.clear()
            try:
                on_lost()
            except Exception as e:  # noqa: BLE001
                print('[scheduler-lease] stopping after loss failed: %s' % e)
            return

    t = threading.Thread(target=_run, daemon=daemon,
                         name='scheduler-lease-heartbeat')
    t.start()
    return t


def release(*, release_fn=None) -> None:
    """Give the lease back if this process holds it. Never raises."""
    if not _held.is_set():
        return
    _held.clear()
    try:
        (release_fn or _default_release)(LEASE_KEY, owner_id())
        print('[scheduler-lease] released by %s' % owner_id())
    except Exception as e:  # noqa: BLE001
        print('[scheduler-lease] release failed (the TTL frees it): %s' % e)


def _register_release() -> None:
    global _atexit_registered
    if not _atexit_registered:
        atexit.register(release)
        _atexit_registered = True


def status() -> dict:
    """For the admin health page: who holds it and whether we do."""
    out = {'enabled': enabled(), 'held_here': held(),
           'owner_here': owner_id()}
    try:
        out['holder'] = _default_holder()
    except Exception as e:  # noqa: BLE001
        out['holder_error'] = str(e)
    return out
