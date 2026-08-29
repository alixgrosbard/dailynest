"""
Entry point for the Render Cron Job that runs the learned-marketing sender
job nightly. Aggregates senders across all users, applies the enrolled-program
interlock + an AI double-check, and writes confirmed marketing senders to
learned_marketing_senders (which is_marketing_sender() unions in).

The work endpoint is BACKGROUND-threaded (the AI loop is slow and would tie up
the lone gunicorn worker), so this kicks it off then polls until done.

On Render: MARKETING_LEARN_TRIGGER_URL + ADMIN_KEY env vars are set. It hits
/admin/marketing-learn/run?execute=1 then ?poll=1.

Locally: env vars unset -> no-op. The whole feature is also gated by
LEARNED_MARKETING_ENABLED on the web service; when that's off the learner still
runs and writes the table, but the scanner ignores it (safe to run while dark).

See docs/superpowers/specs/2026-06-05-learned-marketing-senders-design.md.
"""

import os
import sys
import time
from datetime import datetime

from cron_secrets import redact_secrets, print_exc_redacted


def _run(base_url: str, admin_key: str) -> int:
    import requests
    try:
        r = requests.get(base_url, params={'key': admin_key, 'execute': '1'},
                         timeout=60, allow_redirects=False)
    except Exception as e:
        print(f"[cron_marketing_learn] kickoff FAILED: {redact_secrets(e)}")
        return 1
    if r.status_code != 200:
        print(f"[cron_marketing_learn] kickoff status {r.status_code}: {redact_secrets(r.text[:300])}")
        return 1
    # Poll until the background job finishes (cap ~12 min).
    for _ in range(48):
        time.sleep(15)
        try:
            p = requests.get(base_url, params={'key': admin_key, 'poll': '1'},
                             timeout=60, allow_redirects=False)
            body = p.json()
        except Exception as e:
            print(f"[cron_marketing_learn] poll error (continuing): {redact_secrets(e)}")
            continue
        status = body.get('status')
        if status == 'done':
            na = body.get('newly_active') or []
            kept = body.get('kept') or []
            print(f"[cron_marketing_learn] done: {body.get('candidates', 0)} candidates, "
                  f"{len(na)} newly dropped, {len(kept)} kept. "
                  f"dropped={[r['domain'] for r in na]}")
            return 0
        if status == 'error':
            print(f"[cron_marketing_learn] job error: {body.get('error')}")
            return 1
    print("[cron_marketing_learn] timed out waiting for the job")
    return 1


def main() -> int:
    started = datetime.utcnow()
    print(f"[cron_marketing_learn] Start at {started.isoformat()}Z")
    url = os.environ.get('MARKETING_LEARN_TRIGGER_URL', '').strip()
    admin_key = os.environ.get('ADMIN_KEY', '').strip()
    if not url or not admin_key:
        print("[cron_marketing_learn] MARKETING_LEARN_TRIGGER_URL / ADMIN_KEY unset — no-op.")
        return 0
    try:
        return _run(url, admin_key)
    except Exception:
        print_exc_redacted()
        return 1


if __name__ == '__main__':
    sys.exit(main())
