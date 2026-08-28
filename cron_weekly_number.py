"""
Entry point for the Render Cron Job that runs THE WEEKLY NUMBER
(docs/CONVERGENCE_PLAN.md Phase 1 — MEASURE).

On Render: WEEKLY_NUMBER_TRIGGER_URL + ADMIN_KEY are set. This script makes one
HTTP request to the web service's /admin/weekly-number/run endpoint, which
pools the consenting accounts through the September simulator, persists a
snapshot, and emails the founder the Monday report. The endpoint kicks the work
onto a background thread and returns 202 immediately, so this cron just triggers
and logs that it started — the email arrives when the run finishes.

Reporter only: the underlying sim is read-only against customer state and sends
nothing to customers (see sim_september.py's SAFETY CONTRACT).

Locally: env vars unset → no-op. To test the real run:
  curl 'https://dailynest.io/admin/weekly-number/run?key=...'
"""

import os
import sys
from datetime import datetime

from cron_secrets import redact_secrets, print_exc_redacted


def _run_via_http(url: str, admin_key: str) -> int:
    import requests
    try:
        r = requests.get(url, params={'key': admin_key}, timeout=60,
                         allow_redirects=False)
    except Exception as e:
        print(f"[cron_weekly_number] HTTP request FAILED: {redact_secrets(e)}")
        return 1

    # 202 = accepted/started (the normal path), 200 = a skip (flag off) or a
    # status/preview response.
    if r.status_code not in (200, 202):
        print(f"[cron_weekly_number] HTTP trigger FAILED "
              f"(status {r.status_code}): {redact_secrets(r.text[:500])}")
        return 1

    try:
        body = r.json()
    except Exception:
        body = {}
    print(f"[cron_weekly_number] Triggered OK (status {r.status_code}): {body}")
    return 0


def main() -> int:
    started = datetime.utcnow()
    print(f"[cron_weekly_number] Start at {started.isoformat()}Z")

    url = os.environ.get('WEEKLY_NUMBER_TRIGGER_URL', '').strip()
    admin_key = os.environ.get('ADMIN_KEY', '').strip()

    if not url or not admin_key:
        print("[cron_weekly_number] WEEKLY_NUMBER_TRIGGER_URL or ADMIN_KEY "
              "unset — nothing to do locally. Set both env vars to run.")
        return 0

    try:
        code = _run_via_http(url, admin_key)
    except Exception as e:
        print(f"[cron_weekly_number] FAILED: {redact_secrets(e)}")
        print_exc_redacted()
        return 1

    elapsed = (datetime.utcnow() - started).total_seconds()
    print(f"[cron_weekly_number] Done in {elapsed:.1f}s (exit {code})")
    return code


if __name__ == '__main__':
    sys.exit(main())
