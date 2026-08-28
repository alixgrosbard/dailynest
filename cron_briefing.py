"""
Entry point for the Render Cron Job that refreshes the Chief of
Staff briefing hourly.

On Render: sets BRIEFING_TRIGGER_URL and ADMIN_KEY, so this script
makes one HTTP request to the web service's regenerate endpoint.
That endpoint is the single source of truth for briefing generation.

Locally: both env vars are unset, so we call generate_briefing()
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
    # Endpoint redirects to /admin on success, or returns 5xx on failure.
    if r.status_code in (200, 302):
        print(f"[cron_briefing] HTTP trigger OK (status {r.status_code})")
        return 0
    print(f"[cron_briefing] HTTP trigger FAILED (status {r.status_code}): {redact_secrets(r.text[:500])}")
    return 1


def _run_locally() -> int:
    from briefing_generator import generate_briefing
    row = generate_briefing()
    summary = (row or {}).get('summary_text', '(no summary)')
    print(f"[cron_briefing] Local run OK — {summary}")
    return 0


def main() -> int:
    started = datetime.utcnow()
    print(f"[cron_briefing] Start at {started.isoformat()}Z")

    url = os.environ.get('BRIEFING_TRIGGER_URL', '').strip()
    admin_key = os.environ.get('ADMIN_KEY', '').strip()

    try:
        if url and admin_key:
            code = _run_via_http(url, admin_key)
        else:
            code = _run_locally()
    except Exception as e:
        print(f"[cron_briefing] FAILED: {redact_secrets(e)}")
        print_exc_redacted()
        return 1

    elapsed = (datetime.utcnow() - started).total_seconds()
    print(f"[cron_briefing] Done in {elapsed:.1f}s (exit {code})")
    return code


if __name__ == '__main__':
    sys.exit(main())
