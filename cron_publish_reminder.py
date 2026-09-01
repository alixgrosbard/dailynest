"""
Daily publish-reminder cron entry point.

On Render: PUBLISH_REMINDER_TRIGGER_URL + ADMIN_KEY are set, so this script
makes one HTTP request to /admin/blog/publish-reminders on the web service.

Locally: those env vars are unset, so we call send_publish_reminders() directly.
"""

import json
import os
import sys
from datetime import datetime

from cron_secrets import redact_secrets, print_exc_redacted


def _run_via_http(url: str, admin_key: str) -> int:
    import requests
    r = requests.get(url, params={'key': admin_key}, timeout=60)
    if r.status_code == 200:
        try:
            body = r.json()
            print(f"[cron_publish_reminder] OK: {json.dumps(body, indent=2)}")
        except Exception:
            print(f"[cron_publish_reminder] OK (status 200, non-JSON body)")
        return 0
    print(f"[cron_publish_reminder] FAILED (status {r.status_code}): {redact_secrets(r.text[:1000])}")
    return 1


def _run_locally() -> int:
    from blog_drafter import send_publish_reminders
    result = send_publish_reminders()
    print(f"[cron_publish_reminder] Local run: {json.dumps(result, indent=2)}")
    return 0


def main() -> int:
    started = datetime.utcnow()
    print(f"[cron_publish_reminder] Start at {started.isoformat()}Z")

    url = os.environ.get('PUBLISH_REMINDER_TRIGGER_URL', '').strip()
    admin_key = os.environ.get('ADMIN_KEY', '').strip()

    try:
        code = _run_via_http(url, admin_key) if url and admin_key else _run_locally()
    except Exception as e:
        print(f"[cron_publish_reminder] FAILED: {redact_secrets(e)}")
        print_exc_redacted()
        return 1

    elapsed = (datetime.utcnow() - started).total_seconds()
    print(f"[cron_publish_reminder] Done in {elapsed:.1f}s (exit {code})")
    return code


if __name__ == '__main__':
    sys.exit(main())
