"""
Entry point for the Render Cron Job that runs the daily Digest Spot-Check.

On Render: DIGEST_QA_TRIGGER_URL + ADMIN_KEY are set. This script makes one
HTTP request to the web service's /admin/qa/spot-check endpoint, which samples
sent digests, runs the deterministic checks + Claude review + camp coverage,
and emails the founder one QA summary. The endpoint kicks the work onto a
background thread and returns 202 immediately, so this cron just triggers and
logs that it started — the email arrives when the run finishes.

Reporter only: nothing here (or downstream) ever blocks a digest send.

Locally: env vars unset → no-op. To test the real run:
  curl 'https://dailynest.io/admin/qa/spot-check?key=...&sync=1'
"""

import os
import sys
import traceback
from datetime import datetime


def _run_via_http(url: str, admin_key: str) -> int:
    import requests
    try:
        r = requests.get(url, params={'key': admin_key}, timeout=60,
                         allow_redirects=False)
    except Exception as e:
        print(f"[cron_digest_qa] HTTP request FAILED: {e}")
        return 1

    # 202 = accepted/started (default async), 200 = sync completion.
    if r.status_code not in (200, 202):
        print(f"[cron_digest_qa] HTTP trigger FAILED "
              f"(status {r.status_code}): {r.text[:500]}")
        return 1

    try:
        body = r.json()
    except Exception:
        body = {}
    print(f"[cron_digest_qa] Triggered OK (status {r.status_code}): {body}")
    return 0


def main() -> int:
    started = datetime.utcnow()
    print(f"[cron_digest_qa] Start at {started.isoformat()}Z")

    url = os.environ.get('DIGEST_QA_TRIGGER_URL', '').strip()
    admin_key = os.environ.get('ADMIN_KEY', '').strip()

    if not url or not admin_key:
        print("[cron_digest_qa] DIGEST_QA_TRIGGER_URL or ADMIN_KEY unset — "
              "nothing to do locally. Set both env vars to run.")
        return 0

    try:
        code = _run_via_http(url, admin_key)
    except Exception as e:
        print(f"[cron_digest_qa] FAILED: {e}")
        traceback.print_exc()
        return 1

    elapsed = (datetime.utcnow() - started).total_seconds()
    print(f"[cron_digest_qa] Done in {elapsed:.1f}s (exit {code})")
    return code


if __name__ == '__main__':
    sys.exit(main())
