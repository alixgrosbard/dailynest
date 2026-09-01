"""
Entry point for the Render Cron Job that checks whether anything shipped
without being written down in the Production Log.

On Render: PRODUCTION_LOG_AUDIT_TRIGGER_URL + ADMIN_KEY are set. This
script makes one HTTP request to the web service, which is the single
source of truth -- it reads git, reads Notion, and drops the Cursor Tasks
card if there is anything to say. This script only triggers and reports.

`&scheduled=1` makes the endpoint honour PRODUCTION_LOG_AUDIT_ENABLED, so
turning that flag off leaves the cron green and silent rather than red.
`&execute=1` is what allows the card to be written; without it the run is
a dry read.

A run that could NOT establish the answer (git unreadable, Notion down)
exits 1 so the Render cron goes red. That is deliberate: an auditor whose
outage looks like a clean board is worse than no auditor at all.

Locally: env vars unset -> no-op. To try it by hand:
  curl 'https://dailynest.io/admin/production-log-audit?key=...&days=7'
"""

import os
import sys
import json
from datetime import datetime

from cron_secrets import redact_secrets, print_exc_redacted


def _run_via_http(url: str, admin_key: str, days: str) -> int:
    import requests
    params = {'key': admin_key, 'scheduled': '1', 'execute': '1'}
    if days:
        params['days'] = days
    try:
        r = requests.get(url, params=params, timeout=180,
                         allow_redirects=False)
    except Exception as e:
        print(f"[cron_production_log_audit] HTTP request FAILED: {redact_secrets(e)}")
        return 1

    try:
        body = r.json()
    except Exception:
        print(f"[cron_production_log_audit] non-JSON response "
              f"(status {r.status_code}): {redact_secrets(r.text[:500])}")
        return 1

    if body.get('skipped'):
        print(f"[cron_production_log_audit] Skipped: {body.get('why')}")
        return 0

    if r.status_code != 200 or not body.get('ok'):
        print(f"[cron_production_log_audit] Could NOT establish the answer: "
              f"{body.get('reason') or json.dumps(body)[:400]}")
        return 1

    missing = body.get('missing', 0)
    checked = body.get('checked', 0)
    unmatched = len(body.get('unmatched') or [])
    wrote = body.get('wrote')

    if not missing:
        print(f"[cron_production_log_audit] Every day that shipped work has "
              f"a row. Checked {checked} change(s); {unmatched} commit "
              f"code(s) unrecorded but on days that did get rows.")
        return 0

    days_list = [d.get('day') for d in (body.get('missed_days') or [])]
    action = (wrote or {}).get('action', 'no card written')
    print(f"[cron_production_log_audit] {missing} day(s) shipped work with "
          f"no Production Log row: {days_list}. Card {action}: "
          f"{(wrote or {}).get('url', 'n/a')}")
    return 0


def main() -> int:
    started = datetime.utcnow()
    print(f"[cron_production_log_audit] Start at {started.isoformat()}Z")

    url = os.environ.get('PRODUCTION_LOG_AUDIT_TRIGGER_URL', '').strip()
    admin_key = os.environ.get('ADMIN_KEY', '').strip()
    days = os.environ.get('PRODUCTION_LOG_AUDIT_DAYS', '').strip()

    if not url or not admin_key:
        print("[cron_production_log_audit] PRODUCTION_LOG_AUDIT_TRIGGER_URL "
              "or ADMIN_KEY unset — nothing to do locally. Set both env "
              "vars to run.")
        return 0

    try:
        code = _run_via_http(url, admin_key, days)
    except Exception as e:
        print(f"[cron_production_log_audit] FAILED: {redact_secrets(e)}")
        print_exc_redacted()
        return 1

    elapsed = (datetime.utcnow() - started).total_seconds()
    print(f"[cron_production_log_audit] Done in {elapsed:.1f}s (exit {code})")
    return code


if __name__ == '__main__':
    sys.exit(main())
