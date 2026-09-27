"""
Entry point for the Render Cron Job that runs the LUP (Learned User
Patterns) aggregator nightly.

On Render: sets LUP_AGGREGATOR_TRIGGER_URL and ADMIN_KEY. This script
generates a fresh run_id (UUID), then polls the paginated
/admin/lup/run-aggregator endpoint with offset+batch until the web
service reports done=True. Each HTTP call processes one batch of
users — keeps each request well under the gunicorn 240s timeout
that the Phase B engineer-panel review flagged.

Locally: both env vars unset, falls back to driving lup_aggregator
directly against the local SQLite DB so the cron can be exercised
in a dev shell.
"""

import os
import re
import sys
import time
import traceback
import uuid
from datetime import datetime, timedelta

from cron_secrets import redact_secrets


# Match the server's clamping defaults (B.5 enforces 1-100 anyway).
DEFAULT_BATCH_SIZE = 25
HTTP_TIMEOUT_SECONDS = 120
# Overnight deploys take the site down for ~90s (disk = stop-the-world).
# The 03:00 UTC LUP cron shares that window. One 502 used to abort the
# whole night; wait and try again until a typical deploy is back.
TRANSIENT_HTTP = frozenset({502, 503, 504})
RETRY_BACKOFF_SECONDS = (15, 30, 60, 60, 60)
# Render request logs already store the query string. Our own print()
# must not also dump ADMIN_KEY when requests.HTTPError includes the URL.
_KEY_IN_URL = re.compile(r'([?&]key=)[^&\s]+', re.I)
# Cross-cron resume window: if a previous run crashed and got partway
# through the user list, today's run should skip users completed in
# that window. Tuned below 24h so consecutive nightly cron firings
# pick up where the last one left off, without re-processing users
# whose results are already fresh. Wider than typical crash recovery
# would need so brief schedule drift / clock skew is forgiven.
#
# DEPENDENCY: this value is tied to the cron schedule in render.yaml
# (`0 3 * * *` — daily at 03:00 UTC, 24h cadence). If the cron is ever
# changed to twice-daily or a different cadence, revisit this constant
# so the resume window is between (cadence - some margin) and 24h.
RESUME_WINDOW_HOURS = 22


def _redact_secrets(text: str) -> str:
    """Strip ADMIN_KEY out of URLs before they hit stdout.

    Kept as a name because this module's tests and call sites use it,
    but the implementation now lives in `cron_secrets` so all eleven
    crons share ONE redactor rather than one cron having the fix and
    ten repeating the bug.
    """
    return redact_secrets(text)


def _response_preview(response) -> str:
    """Short, secret-safe snippet. A Render 502 body is a 200KB HTML
    error page (embedded font). Dumping 500 chars of that is noise."""
    if response is None:
        return 'no response'
    raw = (getattr(response, 'text', None) or '')[:200]
    stripped = ' '.join(raw.split())
    if stripped.lower().startswith('<!doctype') or stripped.lower().startswith('<html'):
        return f'HTML error page ({len(getattr(response, "text", "") or "")} bytes)'
    return _redact_secrets(stripped)


def _get_with_retry(url: str, params: dict, timeout: int):
    """GET, retrying 502/503/504 and connection errors.

    First try is immediate. Then 15s / 30s / 60s / 60s / 60s — long
    enough to outlast a typical DailyNest deploy (~90s of downtime)
    without hanging the cron if the site is actually broken.
    """
    import requests

    last_status = None
    last_response = None
    delays = (0,) + RETRY_BACKOFF_SECONDS
    attempts = len(delays)
    for i, delay in enumerate(delays):
        if delay:
            print(
                f"[cron_lup_aggregator] site not ready "
                f"(status={last_status}); retry {i}/{attempts - 1} "
                f"in {delay}s"
            )
            time.sleep(delay)
        try:
            last_response = requests.get(url, params=params, timeout=timeout)
        except Exception as e:
            last_status = 'exception'
            last_response = None
            print(
                f"[cron_lup_aggregator] HTTP request error: "
                f"{_redact_secrets(str(e))}"
            )
            continue
        last_status = last_response.status_code
        if last_response.status_code not in TRANSIENT_HTTP:
            return last_response
    return last_response


def _notify_alert(base_url: str, admin_key: str, subject: str, body: str) -> None:
    """Best-effort POST to /admin/notify so Alix gets an email when
    something is wrong. Cron services don't have RESEND_API_KEY in
    their env (only the web service does), so we route through the
    web service. Silent on failure — Render's UI shows red cron runs
    anyway, and we'd rather not have the alert path itself blow up
    the cron exit code.

    _run_locally() (no-network fallback for dev) never calls this —
    by design: alerts only make sense in production where there's an
    admin_key and a reachable web service. Local crashes surface as
    a normal stack trace."""
    import requests
    from urllib.parse import urlparse

    try:
        # The trigger URL points at the aggregator endpoint. Strip its
        # path and use just the origin + /admin/notify. Validate that
        # urlparse extracted both scheme and netloc — a malformed env
        # var ("dailynest.io/...") would otherwise produce a useless
        # "://" URL and quietly fail.
        parsed = urlparse(base_url)
        if not parsed.scheme or not parsed.netloc:
            print(
                f"[cron_lup_aggregator] _notify_alert: malformed base_url "
                f"{base_url!r} (no scheme or netloc) — skipping alert"
            )
            return
        notify_url = f"{parsed.scheme}://{parsed.netloc}/admin/notify"
        r = requests.post(
            notify_url,
            params={'key': admin_key},
            json={'subject': subject, 'body': body},
            timeout=30,
        )
        # Surface a non-2xx in the log so we know the alert path
        # itself broke (e.g., Resend down, admin key rotated mid-run).
        r.raise_for_status()
    except Exception as e:
        print(
            f"[cron_lup_aggregator] _notify_alert failed (silent): "
            f"{_redact_secrets(str(e))}"
        )


def _run_via_http(base_url: str, admin_key: str) -> int:
    """Drive the paginated /admin/lup/run-aggregator endpoint until
    done=True. Each iteration processes `DEFAULT_BATCH_SIZE` users.
    Aggregates per-iteration stats for a single summary print."""
    run_id = uuid.uuid4().hex
    resume_after = (
        datetime.utcnow() - timedelta(hours=RESUME_WINDOW_HOURS)
    ).isoformat(sep=' ', timespec='seconds')
    offset = 0
    total_processed = 0
    total_skipped = 0
    total_failed = 0
    total_items = 0
    total_observed = 0
    total_candidate = 0
    iterations = 0

    while True:
        iterations += 1
        params = {
            'key': admin_key,
            'run_id': run_id,
            'batch': DEFAULT_BATCH_SIZE,
            'offset': offset,
            'resume_after': resume_after,
        }
        r = _get_with_retry(base_url, params, HTTP_TIMEOUT_SECONDS)
        if r is None or r.status_code != 200:
            status = getattr(r, 'status_code', 'no-response')
            body = _response_preview(r)
            print(
                f"[cron_lup_aggregator] HTTP trigger FAILED at offset={offset} "
                f"(status {status}): {body}"
            )
            _notify_alert(
                base_url, admin_key,
                subject=f"LUP aggregator: HTTP {status} from web service",
                body=(
                    f"The LUP aggregator cron got a non-200 response from the "
                    f"web service and aborted after retries.\n\n"
                    f"run_id: {run_id}\n"
                    f"offset: {offset}\n"
                    f"status code: {status}\n\n"
                    f"Response preview:\n{body}"
                ),
            )
            return 1

        try:
            payload = r.json()
        except Exception:
            print(
                f"[cron_lup_aggregator] Bad JSON at offset={offset}: "
                f"{_response_preview(r)}"
            )
            return 1

        total_processed += payload.get('processed', 0)
        total_skipped += payload.get('skipped_already_done', 0)
        for u in payload.get('per_user', []):
            if u.get('status') == 'failed':
                total_failed += 1
                print(
                    f"[cron_lup_aggregator] user {u.get('user_id')} "
                    f"failed: {u.get('error')}"
                )
            total_items += u.get('items_in_window', 0) or 0
            total_observed += u.get('patterns_observed', 0) or 0
            total_candidate += u.get('patterns_candidate', 0) or 0

        if payload.get('done'):
            print(
                f"[cron_lup_aggregator] run_id={run_id} "
                f"iterations={iterations} "
                f"processed={total_processed} "
                f"skipped_already_done={total_skipped} "
                f"failed={total_failed} "
                f"items={total_items} "
                f"observed_patterns={total_observed} "
                f"candidate_patterns={total_candidate}"
            )
            if total_failed > 0:
                # Build a status link from the same origin as the
                # trigger URL so the email lands with a one-click jump
                # to the dashboard. ADMIN_KEY is intentionally omitted
                # — the email lives in Gmail forever, so the recipient
                # should paste their key, not have it inlined.
                try:
                    from urllib.parse import urlparse as _urlparse
                    _p = _urlparse(base_url)
                    status_url = (
                        f"{_p.scheme}://{_p.netloc}/admin/lup/status"
                        f"?key=YOUR_ADMIN_KEY"
                    )
                except Exception:
                    status_url = "/admin/lup/status?key=YOUR_ADMIN_KEY"
                _notify_alert(
                    base_url, admin_key,
                    subject=f"LUP aggregator: {total_failed} user(s) failed",
                    body=(
                        f"The nightly LUP aggregator finished but {total_failed} "
                        f"user(s) failed during the run.\n\n"
                        f"run_id: {run_id}\n"
                        f"iterations: {iterations}\n"
                        f"users processed: {total_processed}\n"
                        f"users skipped (already done): {total_skipped}\n"
                        f"users failed: {total_failed}\n"
                        f"items in window (total): {total_items}\n\n"
                        f"Open the LUP status dashboard (paste your admin key):\n"
                        f"{status_url}\n\n"
                        f"Or check the cron logs directly in the Render dashboard."
                    ),
                )
            return 0

        offset = payload.get('next_offset')
        if offset is None:
            print(
                "[cron_lup_aggregator] done=False but next_offset missing — "
                "exiting to avoid infinite loop"
            )
            return 1


def _run_locally() -> int:
    """Local fallback — iterate all users via lup_aggregator directly.
    Useful for exercising the pipeline against scratch / dev SQLite."""
    import sqlite3 as _sqlite3
    from database import Database
    import lup_aggregator as _agg

    db = Database()
    run_id = uuid.uuid4().hex

    total_processed = 0
    total_failed = 0
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT id FROM users ORDER BY id")
        user_ids = [row['id'] for row in cur.fetchall()]

    for user_id in user_ids:
        result = _agg.recompute_user_patterns(db, user_id, run_id=run_id)
        if result.get('status') == 'failed':
            total_failed += 1
            print(
                f"[cron_lup_aggregator] user {user_id} failed: "
                f"{result.get('error')}"
            )
        total_processed += 1

    print(
        f"[cron_lup_aggregator] LOCAL run_id={run_id} "
        f"processed={total_processed} failed={total_failed}"
    )
    return 0


def main() -> int:
    started = datetime.utcnow()
    print(f"[cron_lup_aggregator] Start at {started.isoformat()}Z")

    url = os.environ.get('LUP_AGGREGATOR_TRIGGER_URL', '').strip()
    admin_key = os.environ.get('ADMIN_KEY', '').strip()

    try:
        if url and admin_key:
            code = _run_via_http(url, admin_key)
        else:
            code = _run_locally()
    except Exception as e:
        tb = _redact_secrets(traceback.format_exc())
        print(f"[cron_lup_aggregator] FAILED: {_redact_secrets(str(e))}")
        print(tb)
        if url and admin_key:
            # Best-effort alert. If the exception came from the network
            # call itself, this will also fail silently — Render UI
            # still shows the red cron run.
            _notify_alert(
                url, admin_key,
                subject="LUP aggregator: uncaught exception in cron",
                body=(
                    f"The LUP aggregator cron raised an uncaught exception.\n\n"
                    f"Error: {e}\n\n"
                    f"Traceback (last 2000 chars):\n{tb[-2000:]}"
                ),
            )
        return 1

    elapsed = (datetime.utcnow() - started).total_seconds()
    print(f"[cron_lup_aggregator] Done in {elapsed:.1f}s (exit {code})")
    return code


if __name__ == '__main__':
    sys.exit(main())
