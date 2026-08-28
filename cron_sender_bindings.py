"""
Entry point for the Render Cron Job that runs the Phase 1 signal
aggregator nightly. Reads sender_kid_signals (populated by
smart_scanner during normal scans), proposes sender_kid_bindings
auto-bindings, persists those where dominance + volume thresholds
are met. User-corrected bindings are never overwritten.

On Render: SENDER_BINDINGS_TRIGGER_URL + ADMIN_KEY env vars are set.
This script hits /admin/sender-bindings/aggregate?user_id=all&execute=1
which does all the work in-process and returns JSON.

Locally: env vars unset → no-op. To test, hit the endpoint manually.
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
            url, params={'key': admin_key, 'user_id': 'all', 'execute': '1'},
            timeout=300, allow_redirects=False,
        )
    except Exception as e:
        print(f"[cron_sender_bindings] HTTP request FAILED: {redact_secrets(e)}")
        return 1

    if r.status_code != 200:
        print(
            f"[cron_sender_bindings] HTTP trigger FAILED "
            f"(status {r.status_code}): {redact_secrets(r.text[:500])}"
        )
        return 1

    try:
        body = r.json()
    except Exception:
        print(f"[cron_sender_bindings] non-JSON response: {redact_secrets(r.text[:500])}")
        return 1

    total_users = body.get('user_count', 0)
    total_written = sum(
        (u.get('written') or 0) for u in body.get('per_user', [])
    )
    total_proposals = sum(
        len(u.get('proposals') or []) for u in body.get('per_user', [])
    )
    total_skipped = sum(
        (u.get('skipped_user_correction') or 0)
        for u in body.get('per_user', [])
    )

    print(
        f"[cron_sender_bindings] Ran for {total_users} user(s). "
        f"{total_proposals} proposals, {total_written} bindings written, "
        f"{total_skipped} skipped (user-correction wins)."
    )
    return 0


def main() -> int:
    started = datetime.utcnow()
    print(f"[cron_sender_bindings] Start at {started.isoformat()}Z")

    url = os.environ.get('SENDER_BINDINGS_TRIGGER_URL', '').strip()
    admin_key = os.environ.get('ADMIN_KEY', '').strip()

    if not url or not admin_key:
        print(
            "[cron_sender_bindings] SENDER_BINDINGS_TRIGGER_URL or "
            "ADMIN_KEY unset — nothing to do locally. Set both env "
            "vars to run."
        )
        return 0

    try:
        code = _run_via_http(url, admin_key)
    except Exception as e:
        print(f"[cron_sender_bindings] FAILED: {redact_secrets(e)}")
        print_exc_redacted()
        return 1

    elapsed = (datetime.utcnow() - started).total_seconds()
    print(f"[cron_sender_bindings] Done in {elapsed:.1f}s (exit {code})")
    return code


if __name__ == '__main__':
    sys.exit(main())
