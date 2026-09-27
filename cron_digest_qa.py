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
from datetime import datetime

from cron_secrets import redact_secrets, print_exc_redacted


def _run_via_http(url: str, admin_key: str) -> int:
    import requests
    try:
        r = requests.get(url, params={'key': admin_key}, timeout=60,
                         allow_redirects=False)
    except Exception as e:
        print(f"[cron_digest_qa] HTTP request FAILED: {redact_secrets(e)}")
        return 1

    # 202 = accepted/started (default async), 200 = sync completion.
    if r.status_code not in (200, 202):
        print(f"[cron_digest_qa] HTTP trigger FAILED "
              f"(status {r.status_code}): {redact_secrets(r.text[:500])}")
        return 1

    try:
        body = r.json()
    except Exception:
        body = {}

    # A quiet-window skip is a 200, but it is NEVER routine and must never
    # exit 0 (2026-08-07). This cron fires once a day at one fixed hour, so
    # a skip means the schedule and the window disagree — a misconfiguration
    # that will repeat every night until someone changes the cron. It has to
    # turn the Render cron RED.
    #
    # The failure mode this closes is specific and silent: run_digest_qa
    # already sends nothing on a clean night, so "no QA email" is the normal
    # case. If a skip also printed "Triggered OK" and exited 0, the founder
    # would have no way at all to tell "graded, everything was clean" from
    # "never graded, for 30 nights." Exiting 1 is the only surface that
    # distinguishes them.
    if isinstance(body, dict) and body.get('status') == 'skipped':
        print(f"[cron_digest_qa] SKIPPED and therefore FAILED: the endpoint "
              f"refused to run at this hour. This cron's schedule disagrees "
              f"with the grading quiet window, so NO QA GRADING HAPPENED. "
              f"Reason: {body.get('reason')}")
        print(f"[cron_digest_qa] Fix the cron schedule in the Render "
              f"dashboard (allowed window {body.get('window_utc')} UTC), or "
              f"re-trigger by hand with &force=1.")
        return 1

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
        print(f"[cron_digest_qa] FAILED: {redact_secrets(e)}")
        print_exc_redacted()
        return 1

    elapsed = (datetime.utcnow() - started).total_seconds()
    print(f"[cron_digest_qa] Done in {elapsed:.1f}s (exit {code})")
    return code


if __name__ == '__main__':
    sys.exit(main())
