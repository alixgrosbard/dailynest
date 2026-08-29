"""
Entry point for the Render Cron Job that fires the stale-digest
watchdog sweep on its own schedule.

Why a separate cron service: the in-process APScheduler watchdog
runs inside the gunicorn web service. If a hung Anthropic / Gmail
call wedges that scheduler (launch-night incident, May 2 2026), the
in-process watchdog stops too — and any orphaned digest jobs sit at
'running' forever. This cron lives in its own Render service, so
its HTTP call to /admin/watchdog/sweep lands on a fresh gunicorn
request thread (different from the wedged scheduler thread) and
keeps the sweep running.

On Render: WATCHDOG_TRIGGER_URL + ADMIN_KEY are set; this script
makes one HTTP request to the web service's sweep endpoint.

Locally: both env vars unset, so we call run_watchdog_sweep()
directly against the local SQLite DB.
"""

import os
import sys
from datetime import datetime

from cron_secrets import redact_secrets, print_exc_redacted


def _run_via_http(url: str, admin_key: str) -> int:
    import requests
    r = requests.get(url, params={'key': admin_key}, timeout=60,
                     allow_redirects=False)
    if r.status_code == 200:
        try:
            body = r.json()
        except Exception:
            body = {}
        retries = body.get('retries_spawned', 0)
        errors = body.get('errors') or []
        print(f"[cron_watchdog] HTTP trigger OK — retries_spawned={retries}, errors={len(errors)}")
        for e in errors[:3]:
            print(f"[cron_watchdog]   error: {redact_secrets(e)}")
        return 0
    print(f"[cron_watchdog] HTTP trigger FAILED (status {r.status_code}): {redact_secrets(r.text[:500])}")
    return 1


def _run_locally() -> int:
    from web_server import run_watchdog_sweep
    out = run_watchdog_sweep()
    print(f"[cron_watchdog] Local run OK — {out}")
    return 0


def main() -> int:
    started = datetime.utcnow()
    print(f"[cron_watchdog] Start at {started.isoformat()}Z")

    url = os.environ.get('WATCHDOG_TRIGGER_URL', '').strip()
    admin_key = os.environ.get('ADMIN_KEY', '').strip()

    try:
        if url and admin_key:
            code = _run_via_http(url, admin_key)
        else:
            code = _run_locally()
    except Exception as e:
        print(f"[cron_watchdog] FAILED: {redact_secrets(e)}")
        print_exc_redacted()
        return 1

    elapsed = (datetime.utcnow() - started).total_seconds()
    print(f"[cron_watchdog] Done in {elapsed:.1f}s (exit {code})")
    return code


if __name__ == '__main__':
    sys.exit(main())
