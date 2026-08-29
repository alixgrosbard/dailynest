"""
Entry point for the Render Cron Job that nightly resolves
classification_outcomes rows whose 7-day observation window has closed.

On Render: sets RESOLVE_CLASSIFICATION_TRIGGER_URL and ADMIN_KEY, so this
script makes one HTTP request to the web service's admin endpoint.
That endpoint is the single source of truth — the worker on the web
service has the live DB connection and pool.

Locally: both env vars are unset, so we call resolve_classification_outcomes
directly against the local SQLite DB.
"""

import os
import sys
from datetime import datetime, timezone

from cron_secrets import redact_secrets, print_exc_redacted


def _run_via_http(url: str, admin_key: str) -> int:
    import requests
    r = requests.get(url, params={'key': admin_key}, timeout=120,
                     allow_redirects=False)
    if r.status_code == 200:
        print(f"[cron_resolve_classification] HTTP OK — {redact_secrets(r.text[:500])}")
        return 0
    print(f"[cron_resolve_classification] HTTP FAILED (status {r.status_code}): {redact_secrets(r.text[:500])}")
    return 1


def _run_locally() -> int:
    from database import Database
    summary = Database().resolve_classification_outcomes(observation_days=7)
    print(f"[cron_resolve_classification] Local run OK — {summary}")
    return 0


def main() -> int:
    started = datetime.now(timezone.utc)
    print(f"[cron_resolve_classification] start {started.isoformat()}")

    url = os.environ.get('RESOLVE_CLASSIFICATION_TRIGGER_URL', '').strip()
    admin_key = os.environ.get('ADMIN_KEY', '').strip()

    try:
        if url and admin_key:
            return _run_via_http(url, admin_key)
        return _run_locally()
    except Exception:
        print_exc_redacted()
        return 1
    finally:
        elapsed = (datetime.now(timezone.utc) - started).total_seconds()
        print(f"[cron_resolve_classification] done in {elapsed:.1f}s")


if __name__ == '__main__':
    sys.exit(main())
