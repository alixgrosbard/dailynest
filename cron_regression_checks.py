"""
Entry point for the Render Cron Job that runs the regression checks
dashboard and emails the founder if any are failing.

On Render: REGRESSION_CHECKS_TRIGGER_URL + ADMIN_KEY are set. This
script makes one HTTP request to the web service's run-and-alert
endpoint. That endpoint is the single source of truth — it runs the
checks AND sends the email if needed. This script just triggers and
logs the outcome.

Locally: env vars unset → no-op with a friendly message. Run the
endpoint manually if you want to test:
  curl 'https://dailynest.io/admin/regression-checks/run-and-alert?key=...'
"""

import os
import sys
import json
from datetime import datetime

from cron_secrets import redact_secrets, print_exc_redacted


def _run_via_http(url: str, admin_key: str) -> int:
    import requests
    try:
        r = requests.get(
            url, params={'key': admin_key}, timeout=120,
            allow_redirects=False,
        )
    except Exception as e:
        print(f"[cron_regression_checks] HTTP request FAILED: {redact_secrets(e)}")
        return 1

    if r.status_code != 200:
        print(
            f"[cron_regression_checks] HTTP trigger FAILED "
            f"(status {r.status_code}): {redact_secrets(r.text[:500])}"
        )
        return 1

    try:
        body = r.json()
    except Exception:
        print(f"[cron_regression_checks] non-JSON response: {redact_secrets(r.text[:500])}")
        return 1

    failing = body.get('failing', 0)
    total = body.get('total', 0)
    alerted_to = body.get('alerted_to')
    failing_titles = body.get('failing_titles', [])

    if failing == 0:
        print(f"[cron_regression_checks] All {total} checks healthy. No alert sent.")
        return 0

    if alerted_to:
        print(
            f"[cron_regression_checks] {failing}/{total} failing. "
            f"Alert email sent to {alerted_to}. Failing: {failing_titles}"
        )
        return 0

    # Failing > 0 but no email sent → email error
    print(
        f"[cron_regression_checks] {failing}/{total} failing but email "
        f"DID NOT send. Body: {json.dumps(body)[:500]}"
    )
    return 1


def main() -> int:
    started = datetime.utcnow()
    print(f"[cron_regression_checks] Start at {started.isoformat()}Z")

    url = os.environ.get('REGRESSION_CHECKS_TRIGGER_URL', '').strip()
    admin_key = os.environ.get('ADMIN_KEY', '').strip()

    if not url or not admin_key:
        print(
            "[cron_regression_checks] REGRESSION_CHECKS_TRIGGER_URL "
            "or ADMIN_KEY unset — nothing to do locally. Set both env "
            "vars to run."
        )
        return 0

    try:
        code = _run_via_http(url, admin_key)
    except Exception as e:
        print(f"[cron_regression_checks] FAILED: {redact_secrets(e)}")
        print_exc_redacted()
        return 1

    elapsed = (datetime.utcnow() - started).total_seconds()
    print(f"[cron_regression_checks] Done in {elapsed:.1f}s (exit {code})")
    return code


if __name__ == '__main__':
    sys.exit(main())
