"""
Weekly content engine cron.

On Render: BLOG_DRAFTER_TRIGGER_URL + ADMIN_KEY are set, so this script
makes a short HTTP request to /admin/blog/draft-next on the web service,
then polls its job status until completion or failure.
The web service runs the content engine (pick one timely post, stage or
draft if needed, email Alix) because it owns the persistent disk.

Locally: those env vars are unset, so we call run_blog_cron() directly.
"""

import json
import os
import sys
from datetime import datetime

from cron_secrets import redact_secrets, print_exc_redacted


def _run_via_http(url: str, admin_key: str) -> int:
    from cron_blog_http import run_via_http
    return run_via_http(url, admin_key, 'cron_blog_drafter')


def _run_locally() -> int:
    from blog_drafter import run_blog_cron
    result = run_blog_cron()
    print(f"[cron_blog_drafter] Local run: {json.dumps(result, indent=2)}")
    return 0


def main() -> int:
    started = datetime.utcnow()
    print(f"[cron_blog_drafter] Start at {started.isoformat()}Z")

    url = os.environ.get('BLOG_DRAFTER_TRIGGER_URL', '').strip()
    admin_key = os.environ.get('ADMIN_KEY', '').strip()

    try:
        code = _run_via_http(url, admin_key) if url and admin_key else _run_locally()
    except Exception as e:
        print(f"[cron_blog_drafter] FAILED: {redact_secrets(e)}")
        print_exc_redacted()
        return 1

    elapsed = (datetime.utcnow() - started).total_seconds()
    print(f"[cron_blog_drafter] Done in {elapsed:.1f}s (exit {code})")
    return code


if __name__ == '__main__':
    sys.exit(main())
