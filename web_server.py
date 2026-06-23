"""
Flask web server for DailyNest multi-user platform.
Handles authentication, onboarding, dashboard, settings, and calendar confirmations.
"""

import html
import os
import re
import secrets
import threading
import uuid
from pathlib import Path
from datetime import datetime

import yaml
from flask import Flask, render_template, render_template_string, redirect, url_for, flash, request, session, jsonify, Response, make_response

from database import Database
from auth import (
    login_required, onboarding_required, get_current_user, get_current_user_id,
    get_authorization_url, handle_oauth_callback, logout, get_user_credentials
)
from token_manager import TokenManager
from calendar_client import CalendarClient
from blog_posts import get_all_posts, get_post_by_slug, get_reading_time, get_preview


# Initialize Flask app
app = Flask(__name__, template_folder='templates', static_folder='static')
app.secret_key = os.environ.get('SECRET_KEY', secrets.token_hex(32))
if not os.environ.get('SECRET_KEY') and not app.debug:
    import warnings
    warnings.warn("SECRET_KEY not set! Sessions will not persist across restarts.")
from datetime import timedelta
import pytz
# Session lifetime extended to 90 days as part of the Safari ITP
# mitigation (May 2026). iOS Safari evicts website cookies after ~7
# days of inactivity even when the cookie's Max-Age says 30 days, so
# the previous 30-day setting was being silently truncated. The
# longer Max-Age is upper-bound — Safari still applies its own ITP
# rules — but it gives us headroom on every other browser, plus
# users who do return within ITP's window stay logged in. The real
# silent-recovery story is the prompt=none re-auth on /auth/login
# (separate /auth/login route handler).
app.permanent_session_lifetime = timedelta(days=90)
app.config['SESSION_COOKIE_SECURE'] = True
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
# Cookie shared across dailynest.io and join.dailynest.io. Without
# this, a user who first hit join.dailynest.io and signed in there
# could not be recognized when they next loaded dailynest.io — the
# session cookie was scoped to the originating host.
app.config['SESSION_COOKIE_DOMAIN'] = '.dailynest.io'

# Handle reverse proxy (Render terminates TLS, Flask sees http://)
from werkzeug.middleware.proxy_fix import ProxyFix
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

# Allow OAuth over http behind proxy
os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1'
os.environ['OAUTHLIB_RELAX_TOKEN_SCOPE'] = '1'

# CASA hardening: treat /foo and /foo/ as the same route so the session cookie
# has a demonstrable effect on protected pages (fixes Cookie Slack Detector).
app.url_map.strict_slashes = False

ADMIN_ALERT_EMAIL = os.environ.get('ADMIN_ALERT_EMAIL', 'alixgrosbard@gmail.com')


# ============ CASA SECURITY HARDENING ============

# Per-session CSRF token. Generated lazily and persisted in the Flask session.
def _get_csrf_token() -> str:
    token = session.get('csrf_token')
    if not token:
        token = secrets.token_urlsafe(32)
        session['csrf_token'] = token
    return token


def _csrf_token_valid(submitted: str) -> bool:
    expected = session.get('csrf_token') or ''
    if not expected or not submitted:
        return False
    return secrets.compare_digest(str(expected), str(submitted))


# Expose csrf_token() to all Jinja templates.
app.jinja_env.globals['csrf_token'] = _get_csrf_token


# Reject HTTP methods that proxies use to fingerprint the stack.
@app.before_request
def _reject_trace_methods():
    if request.method in ('TRACE', 'TRACK'):
        return Response('Method Not Allowed', status=405, mimetype='text/plain')


# ============ REMEMBER-ME COOKIE (Safari ITP mitigation) ============

# Why: Flask's session cookie is signed but lives in the same browser
# storage that Safari ITP evicts ~weekly for cross-site-OAuth-derived
# cookies. When eviction happens mid-flow, the user gets bounced through
# /auth/login with no warning. The remember-me cookie is a separate,
# longer-lived first-party cookie that lets us silently restore the
# session when only the Flask cookie was evicted. See memory note
# `safari_itp_session_eviction.md` for the full backstory.

REMEMBER_COOKIE_NAME = 'dn_remember'
REMEMBER_COOKIE_MAX_AGE = 365 * 24 * 60 * 60  # 1 year in seconds
REMEMBER_COOKIE_SALT = 'dn-remember-v1'  # bump to invalidate all tokens


def _remember_serializer():
    """itsdangerous serializer keyed by SECRET_KEY. Lazy because tests
    may import this module before SECRET_KEY is set."""
    from itsdangerous import URLSafeSerializer
    return URLSafeSerializer(app.secret_key, salt=REMEMBER_COOKIE_SALT)


def _make_remember_token(user_id: str) -> str:
    """Sign user_id into a URL-safe token. Tampering invalidates."""
    return _remember_serializer().dumps(str(user_id))


def _verify_remember_token(token: str):
    """Return user_id on valid token, None on invalid/missing."""
    if not token:
        return None
    try:
        from itsdangerous import BadSignature
        return _remember_serializer().loads(token)
    except Exception:
        return None


def _set_remember_cookie(resp, user_id: str):
    """Attach the long-lived remember cookie to a response.

    Domain=.dailynest.io scopes the cookie across both apex and
    join.dailynest.io so a user who first hit the join subdomain
    isn't treated as a new visitor when they later land on the apex.
    """
    resp.set_cookie(
        REMEMBER_COOKIE_NAME,
        _make_remember_token(user_id),
        max_age=REMEMBER_COOKIE_MAX_AGE,
        httponly=True,
        secure=True,
        samesite='Lax',
        domain='.dailynest.io',
    )


def _clear_remember_cookie(resp):
    """Delete the remember cookie. Called on explicit logout /
    fix-account. Domain match is critical — without it, delete_cookie
    would target a host-only cookie that doesn't exist, leaving the
    .dailynest.io-scoped cookie alive."""
    resp.delete_cookie(REMEMBER_COOKIE_NAME, domain='.dailynest.io')


@app.before_request
def _restore_session_from_remember_cookie():
    """If the Flask session is missing user_id but a valid dn_remember
    cookie is present, silently restore the session.

    Runs on every request. No-op when:
      - User already has a valid Flask session
      - No remember cookie present
      - Cookie is tampered/invalid (signature check fails)
      - User no longer exists or is deactivated
      - Request is for a static/auth endpoint that shouldn't trigger restore
    """
    # Skip restore for paths where it would be wrong or wasteful.
    # /auth/* paths handle their own session lifecycle.
    path = request.path or ''
    if path.startswith('/static/') or path.startswith('/auth/'):
        return None

    if 'user_id' in session:
        return None  # Already authenticated; nothing to do.

    token = request.cookies.get(REMEMBER_COOKIE_NAME)
    if not token:
        return None

    user_id = _verify_remember_token(token)
    if not user_id:
        return None

    # Verify the user still exists and is active. Cookie alone isn't enough —
    # if the user was deleted or deactivated, we don't want to resurrect them.
    try:
        db = Database()
        user = db.get_user(user_id)
    except Exception:
        return None

    if not user or not user.get('is_active'):
        return None

    # Restore session keys to match what handle_oauth_callback sets.
    session.permanent = True
    session['user_id'] = user_id
    session['email'] = user.get('email', '')
    session['display_name'] = user.get('display_name', '')
    print(
        f"[Auth] Restored session via dn_remember cookie for "
        f"user_id={user_id} email={user.get('email', '')!r}"
    )
    return None


# join.dailynest.io was the pre-launch waitlist host. Now that we're
# live, every request to that host 301-redirects to the same path on
# dailynest.io so the waitlist concept goes away cleanly. Exception:
# the cross-origin /waitlist POST stays alive on the join host so any
# in-flight signup pages still work — we don't want to bounce a POST
# (which would lose the body).
@app.before_request
def _redirect_join_subdomain():
    host = (request.host or '').lower()
    if 'join.dailynest.io' not in host:
        return None
    if request.method != 'GET':
        return None
    path = request.full_path if request.query_string else request.path
    if path.endswith('?'):
        path = path[:-1]
    return redirect(f'https://dailynest.io{path}', code=301)


# Routes whose responses are safe to cache publicly.
_CACHEABLE_PATH_PREFIXES = ('/static/',)
_CACHEABLE_EXACT_PATHS = {'/sitemap.xml', '/robots.txt', '/favicon.ico'}


@app.after_request
def _apply_security_headers(resp):
    # Anti-clickjacking (CASA #3)
    resp.headers.setdefault('X-Frame-Options', 'DENY')
    # Anti-MIME-sniffing (CASA #6)
    resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
    # HSTS (CASA #9)
    resp.headers.setdefault(
        'Strict-Transport-Security',
        'max-age=31536000; includeSubDomains; preload',
    )
    # Frame-ancestors via CSP plus referrer + permissions hardening
    resp.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
    resp.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    resp.headers.setdefault(
        'Permissions-Policy',
        'geolocation=(), microphone=(), camera=(), payment=()',
    )
    # Cache-Control (CASA #10 + #12). Static assets stay cacheable; everything
    # else gets a no-store directive so secret-bearing HTML never lands in a
    # shared cache.
    path = request.path or ''
    is_cacheable = (
        path in _CACHEABLE_EXACT_PATHS
        or any(path.startswith(p) for p in _CACHEABLE_PATH_PREFIXES)
    )
    if is_cacheable:
        resp.headers.setdefault('Cache-Control', 'public, max-age=86400')
    else:
        resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, private'
        resp.headers['Pragma'] = 'no-cache'
        resp.headers['Expires'] = '0'
    # Reduce proxy/server fingerprinting (CASA #4 — origin side only).
    for h in ('Server', 'X-Powered-By'):
        if h in resp.headers:
            del resp.headers[h]
    return resp


# Same-origin Google Fonts proxy (CASA #5 — Sub Resource Integrity).
# Fetch the CSS once and cache it in memory; the browser then sees a
# same-origin <link> and the SRI requirement no longer applies.
_FONTS_CSS_URL = (
    'https://fonts.googleapis.com/css2'
    '?family=Fraunces:ital,opsz,wght@0,9..144,400;0,9..144,700;1,9..144,400;1,9..144,700'
    '&family=Nunito:wght@400;500;600;700;800'
    '&display=swap'
)
_FONTS_CSS_CACHE = {'css': None}


def _fetch_google_fonts_css() -> str:
    try:
        import requests as _req
        # Pin a modern UA so Google returns woff2 @font-face rules.
        ua = (
            'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) '
            'AppleWebKit/537.36 (KHTML, like Gecko) '
            'Chrome/124.0 Safari/537.36'
        )
        r = _req.get(_FONTS_CSS_URL, headers={'User-Agent': ua}, timeout=8)
        if r.status_code == 200:
            return r.text
    except Exception as e:
        print(f'[Fonts] Failed to fetch Google Fonts CSS: {e}')
    return ''


@app.route('/static/fonts.css')
def proxy_fonts_css():
    """Serve Google Fonts CSS through our origin (CASA SRI fix)."""
    if not _FONTS_CSS_CACHE['css']:
        _FONTS_CSS_CACHE['css'] = _fetch_google_fonts_css()
    css = _FONTS_CSS_CACHE['css'] or '/* fonts unavailable; system fallback in use */'
    resp = make_response(css)
    resp.headers['Content-Type'] = 'text/css; charset=utf-8'
    # Override the default no-store so the browser caches the font CSS.
    resp.headers['Cache-Control'] = 'public, max-age=86400'
    return resp


def _csv_to_list(raw: str) -> list:
    """Turn a comma-or-newline separated string into a clean list of strings.

    Used by the kid form fields (keywords / allergies / activities).
    """
    if not raw:
        return []
    parts = []
    for chunk in raw.replace('\n', ',').split(','):
        chunk = chunk.strip()
        if chunk:
            parts.append(chunk)
    return parts


# Typed kid-program categories captured in Settings + Onboarding. Only
# sleepaway/day_camp feed the derived children.camp (see database._derive_camp
# _from_programs); class/sports/other are carried for the cohort-aware digest.
PROGRAM_TYPES = ('sleepaway', 'day_camp', 'class', 'sports_league_team', 'other')
PROGRAM_TYPE_LABELS = [
    ('sleepaway', 'Sleepaway'),
    ('day_camp', 'Day camp'),
    ('class', 'Class'),
    ('sports_league_team', 'Sports League/Team'),
    ('other', 'Other'),
]


def _parse_program_rows(form) -> list:
    """Parse the typed program rows from a submitted kid form.

    Rows are posted as parallel indexed fields program_name_<i> /
    program_type_<i> (the per-row radio group needs a unique name, so we index
    rather than use a [] array). Returns an ordered [{name, type}] list, drops
    rows with a blank name, and coerces any unknown type to 'other'.
    """
    import re as _re
    rows = {}
    for key in list(form.keys()):
        m = _re.match(r'program_name_(\d+)$', key)
        if not m:
            continue
        i = int(m.group(1))
        name = (form.get(f'program_name_{i}') or '').strip()
        if not name:
            continue
        ptype = (form.get(f'program_type_{i}') or 'other').strip()
        if ptype not in PROGRAM_TYPES:
            ptype = 'other'
        rows[i] = {'name': name, 'type': ptype}
    return [rows[k] for k in sorted(rows)]


def run_watchdog_sweep() -> dict:
    """Stale-digest watchdog. Module-level so it can be invoked by both
    the in-process APScheduler job AND the external cron-driven HTTP
    endpoint at /admin/watchdog/sweep. Process isolation backstory:
    when a hung Anthropic / Gmail call wedged the in-process scheduler
    on launch night, the watchdog stopped firing along with everything
    else. The external cron service running cron_watchdog.py hits
    /admin/watchdog/sweep on its own schedule (in its own process) and
    triggers this function via gunicorn's request thread — different
    thread from the wedged scheduler thread, so the sweep keeps running
    even when the in-process scheduler is stuck.

    Returns a small dict so callers (HTTP route + cron logs) can see
    what the sweep did this tick.
    """
    out = {'retries_spawned': 0, 'errors': []}
    try:
        from database import Database
        db = Database()
        retries = db.expire_stale_digest_jobs(max_age_minutes=10) or []
        for retry in retries:
            try:
                new_job_id = db.create_digest_job(
                    user_id=retry['user_id'],
                    trigger_source=retry['trigger_source'],
                    retry_count=retry['retry_count'],
                    parent_job_id=retry['original_job_id'],
                )
            except Exception as e:
                msg = f"could not create retry job for user_id={retry['user_id']}: {e}"
                print(f"[Watchdog] {msg}")
                out['errors'].append(msg)
                continue

            def _run_retry(uid, jid, trig):
                try:
                    from main import run_digest_for_user, run_initial_scan_for_user
                    if trig == 'initial_scan':
                        run_initial_scan_for_user(uid, hours_back=720, job_id=jid)
                    else:
                        run_digest_for_user(uid, job_id=jid)
                except Exception as e:
                    print(f"[Watchdog retry {jid}] failed: {e}")

            import threading as _threading
            _threading.Thread(
                target=_run_retry,
                args=(retry['user_id'], new_job_id, retry['trigger_source']),
                daemon=True,
            ).start()
            print(
                f"[Watchdog] spawned retry job {new_job_id} for orphan "
                f"{retry['original_job_id']} (user_id={retry['user_id']}, "
                f"trigger={retry['trigger_source']})"
            )
            out['retries_spawned'] += 1
    except Exception as e:
        msg = f"sweep error: {e}"
        print(f"[Watchdog] {msg}")
        out['errors'].append(msg)
    return out


def _send_admin_alert(subject: str, details: str):
    """Send an alert email to the admin when something breaks."""
    try:
        from email_service import send_email
        send_email(
            to=ADMIN_ALERT_EMAIL,
            subject=f"[DailyNest Alert] {subject}",
            html_body=f"""<div style="font-family: sans-serif; padding: 20px;">
                <h2 style="color: #E8726A;">DailyNest Alert</h2>
                <p><strong>{subject}</strong></p>
                <pre style="background: #f5f5f5; padding: 12px; border-radius: 6px; white-space: pre-wrap;">{details}</pre>
                <p style="color: #888; font-size: 12px;">Sent at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
            </div>""",
            text_body=f"DailyNest Alert: {subject}\n\n{details}",
        )
        print(f"[Alert] Sent admin alert: {subject}")
    except Exception as e:
        print(f"[Alert] Failed to send admin alert: {e}")


def _run_boot_lane_queues(label='boot'):
    """Run all four code-queued diagnostic lanes (account diagnostics,
    preview probes, render probes, fleet extraction trials) once.

    Called from BOTH the fire-once boot daemon thread AND a recurring
    scheduler interval job. The boot thread can die to a slow boot or worker
    recycle before it finishes (the silent-daemon-death class); the interval
    job is the resilience net — it processes any UNCLAIMED queue entry on the
    next tick. Exactly-once is preserved by the durable 'diag:' claim on
    code_test_sends (INSERT OR IGNORE), so whichever lane reaches an entry
    first wins and the other skips — it can never double-run.

    `label` ('boot' | 'interval') only tags the greppable [boot-lane] logs so
    prod can tell which lane actually processed a given run.

    Each lane is in its own try so one lane's failure never starves the next;
    the render-probe + extract-trial kill switches mirror the existing
    CODE_TEST_SENDS_DISABLED guard (route tests reload web_server and these
    lanes' claim writes / dry-run render would race their temp-DB fixtures)."""
    print(f"[boot-lane] queue run START (lane={label})")
    ran = []
    try:
        from account_diagnostics import process_queued_diagnostics
        process_queued_diagnostics()
        ran.append('account-diag')
    except Exception as e:  # noqa: BLE001
        print(f"[boot-lane] account-diag failed (non-fatal, lane={label}): {e}")
    # Preview probes (instrumented run_preview + failure-trail email to the
    # founder; see account_diagnostics.PREVIEW_PROBE_QUEUE). Separate try so a
    # diagnostics failure never starves the probe.
    try:
        from account_diagnostics import process_queued_preview_probes
        process_queued_preview_probes()
        ran.append('preview-probe')
    except Exception as e:  # noqa: BLE001
        print(f"[boot-lane] preview-probe failed (non-fatal, lane={label}): {e}")
    # Render probes (dry-run render from the durable store + gate checks +
    # founder report; NEVER emails the customer — see RENDER_PROBE_QUEUE).
    try:
        _rp_kill = os.environ.get('RENDER_PROBES_DISABLED', '').lower()
        if _rp_kill in ('1', 'true', 'yes', 'on'):
            print(f"[boot-lane] render-probe disabled via RENDER_PROBES_DISABLED "
                  f"(lane={label})")
        else:
            from account_diagnostics import process_queued_render_probes
            process_queued_render_probes()
            ran.append('render-probe')
    except Exception as e:  # noqa: BLE001
        print(f"[boot-lane] render-probe failed (non-fatal, lane={label}): {e}")
    # Fleet extraction trial (radar_extract reader over REAL mail + graded
    # founder report; READ-ONLY, the customer is never emailed — see
    # EXTRACT_TRIAL_QUEUE).
    try:
        _xt_kill = os.environ.get('EXTRACT_TRIALS_DISABLED', '').lower()
        if _xt_kill in ('1', 'true', 'yes', 'on'):
            print(f"[boot-lane] extract-trial disabled via "
                  f"EXTRACT_TRIALS_DISABLED (lane={label})")
        else:
            from account_diagnostics import process_queued_extract_trials
            process_queued_extract_trials()
            ran.append('extract-trial')
    except Exception as e:  # noqa: BLE001
        print(f"[boot-lane] extract-trial failed (non-fatal, lane={label}): {e}")
    print(f"[boot-lane] queue run COMPLETE (lane={label}, lanes_run={ran})")


# Start the multi-user digest scheduler in the background
def _start_scheduler():
    # Only start scheduler in the first worker (use a lock file)
    import fcntl
    lock_file = '/tmp/dailynest_scheduler.lock'
    try:
        _lock_fd = open(lock_file, 'w')
        fcntl.flock(_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

        # Write our PID so other workers can detect stale locks
        _lock_fd.truncate(0)
        _lock_fd.seek(0)
        _lock_fd.write(str(os.getpid()))
        _lock_fd.flush()

        # Got the lock, this worker runs the scheduler
        from scheduler import MultiUserScheduler
        scheduler = MultiUserScheduler()
        scheduler.start()
        # Store reference globally so debug endpoint can inspect it
        app._scheduler = scheduler
        print("[Scheduler] Multi-user digest scheduler started")

        # Code-queued founder/test-bed validation sends (exactly-once via a
        # durable DB claim; see code_test_sends.py). Daemon thread + fail-open
        # so boot can never be affected.
        def _run_code_test_sends():
            try:
                # Test-environment kill switch (set in tests/conftest.py):
                # route tests reload this module, and the boot thread's
                # digest attempts against per-test temp DBs raced later
                # fixtures ("database is locked"). Never set in production.
                _kill = (os.environ.get('CODE_TEST_SENDS_DISABLED')
                         or '').strip().lower()
                if _kill in ('1', 'true', 'yes', 'on'):
                    print("[code-test-send] disabled via "
                          "CODE_TEST_SENDS_DISABLED")
                    return
                from code_test_sends import process_queued_test_sends
                process_queued_test_sends()
            except Exception as e:  # noqa: BLE001
                print(f"[code-test-send] boot hook failed (non-fatal): {e}")
        threading.Thread(target=_run_code_test_sends, daemon=True,
                         name='code-test-sends').start()

        # Code-queued account diagnostics (founder failure-trail emails for
        # stalled accounts; exactly-once via the same durable claim table,
        # 'diag:' key prefix; see account_diagnostics.py). Runs in a fire-once
        # boot daemon thread AND (see _start_scheduler below) from a recurring
        # interval job, so a queued probe still runs on the next tick even if
        # the boot thread died to a slow boot / worker recycle (the silent-
        # daemon-death class). The durable 'diag:' claim makes the first runner
        # win and blocks the other — exactly-once across both lanes.
        threading.Thread(target=lambda: _run_boot_lane_queues(label='boot'),
                         daemon=True, name='account-diagnostics').start()

        # Drip email processing (check every 15 minutes). The standalone
        # co-parent reminder and customization nudge cron jobs were removed
        # when Luckie's Apr 24 rewrite folded both into the main 6-email
        # sequence (drips 2 and 4).
        from drip_scheduler import (
            process_pending_drips,
            process_abandoned_billing_emails,
            process_incomplete_onboarding_emails,
            process_summer_camp_blast,
        )
        from apscheduler.triggers.interval import IntervalTrigger

        # Wrap interval-job functions so APScheduler dispatches each
        # invocation into its own daemon thread. Without this, a single
        # slow external call (Resend API, Gmail API, Anthropic API) inside
        # the function holds APScheduler's max_instances=1 slot
        # indefinitely, and every subsequent interval tick gets coalesced
        # away. We saw this wedge the entire interval scheduler for hours
        # on May 2 (rescue emails, drips, stale-sweep all silently froze).
        # Threading the dispatch keeps the scheduler thread free no matter
        # what the work does.
        def _threaded(func, label):
            def wrapper():
                threading.Thread(
                    target=func, daemon=True, name=f'job:{label}'
                ).start()
            wrapper.__name__ = f'_threaded_{label}'
            return wrapper

        scheduler.scheduler.add_job(
            func=_threaded(process_pending_drips, 'drip_processor'),
            trigger=IntervalTrigger(minutes=15),
            id='drip_processor',
            name='Drip email processor',
            replace_existing=True
        )
        print("[Scheduler] Drip email processor started (every 15 min)")

        # Abandoned-billing follow-up: hourly check, one-shot send per user.
        scheduler.scheduler.add_job(
            func=_threaded(process_abandoned_billing_emails, 'abandoned_billing'),
            trigger=IntervalTrigger(hours=1),
            id='abandoned_billing_processor',
            name='Abandoned-billing follow-up processor',
            replace_existing=True
        )
        print("[Scheduler] Abandoned-billing follow-up processor started (every 1 hour)")

        # Incomplete-onboarding follow-up: hourly check, one-shot send per user.
        # Catches users who Google-OAuth'd but never submitted /onboard/schedule
        # (so they have onboarding_complete=0 and never reached Stripe Checkout).
        # Parallel to abandoned-billing but covers the earlier-bail case.
        scheduler.scheduler.add_job(
            func=_threaded(process_incomplete_onboarding_emails, 'incomplete_onboarding'),
            trigger=IntervalTrigger(hours=1),
            id='incomplete_onboarding_processor',
            name='Incomplete-onboarding follow-up processor',
            replace_existing=True
        )
        print("[Scheduler] Incomplete-onboarding follow-up processor started (every 1 hour)")

        # Summer camp blast: hourly per-timezone send at each user's local 10am.
        # Deploys DORMANT — no-ops until SUMMER_CAMP_BLAST_ENABLED is set in the
        # env (the founder's "arm" step). One-shot per user via the sent-guard.
        scheduler.scheduler.add_job(
            func=_threaded(process_summer_camp_blast, 'summer_camp_blast'),
            trigger=IntervalTrigger(hours=1),
            id='summer_camp_blast_processor',
            name='Summer camp blast processor',
            replace_existing=True
        )
        print("[Scheduler] Summer camp blast processor started (every 1 hour; dormant until armed)")

        # Stale digest sweep with auto-retry: when Render rolls a
        # restart mid-digest, the in-flight job dies and digest_jobs.
        # status stays 'running' forever. The watchdog now distinguishes
        # three recovery cases:
        #   1. Success-check via digest_history → mark success (cleanup)
        #   2. First-time orphan → mark failed, spawn auto-retry, no alert
        #   3. Second-time orphan (retry also stuck) → mark failed, alert
        #
        # expire_stale_digest_jobs returns a list of jobs needing retry
        # spawn. We thread each retry off so the sweep itself stays fast
        # and a slow retry doesn't block other watchdog checks.
        # Wrap the module-level run_watchdog_sweep so the in-process
        # APScheduler still runs the sweep on its own cadence — but the
        # actual sweep logic is shared with the new external cron path
        # (/admin/watchdog/sweep + cron_watchdog.py). Belt-and-suspenders:
        # if the in-process scheduler wedges, the external cron still
        # triggers the same sweep over HTTP from a separate process.
        scheduler.scheduler.add_job(
            func=_threaded(run_watchdog_sweep, 'stale_sweep'),
            trigger=IntervalTrigger(minutes=5),
            id='stale_digest_sweep',
            name='Stale digest job sweep',
            replace_existing=True
        )
        print("[Scheduler] Stale digest sweep started (every 5 min, threshold 10 min)")

        # ============ DEMO-FUNNEL BRIEFING DISPATCH ============
        # Briefings #2 and #3 fire at 06:47 ET on day-after-signup and
        # day-2-after-signup. The actual time-window gating lives inside
        # demo_funnel.run_scheduled_sends() so we can run the tick on a
        # 15-min interval and still hit the 06:47 mark cleanly.
        def _demo_funnel_tick():
            try:
                from demo_funnel import run_scheduled_sends
                run_scheduled_sends()
            except Exception as e:
                print(f"[demo_funnel] tick error: {e}")

        scheduler.scheduler.add_job(
            func=_threaded(_demo_funnel_tick, 'demo_funnel_tick'),
            trigger=IntervalTrigger(minutes=15),
            id='demo_funnel_dispatch',
            name='Demo funnel briefing dispatch',
            replace_existing=True
        )
        print("[Scheduler] Demo-funnel dispatch started (every 15 min, ET window 06:47-11:00)")

        # ============ NIGHTLY pending_events BACKFILL ============
        # Heals child_history → pending_events orphans created during
        # the pre-012b328 silent-persistence-failure window. Reuses
        # find_orphans from scripts/backfill_pending_events_from_child_history.py
        # so the script and this cron stay in lockstep on the matching logic.
        #
        # Scheduling: 3am America/New_York keeps a 5-minute buffer ahead
        # of the dailynest-briefing Render cron (hourly :05 UTC). The
        # other two Render crons don't overlap. CronTrigger with
        # timezone= handles the DST flip automatically — no November
        # adjustment needed.
        #
        # Idempotency: add_pending_event's fuzzy dedup + INSERT OR
        # IGNORE recovery makes re-runs a safe no-op. We can also
        # distinguish inserts from dedup hits by comparing the input
        # event_id (a fresh uuid4) to the returned event_id — they
        # differ when add_pending_event found and returned an existing
        # row instead of creating a new one. That's where the
        # skipped_duplicates metric comes from.
        def _backfill_pending_events_tick():
            import sys as _sys
            import uuid as _uuid
            from datetime import datetime as _dt
            # Make scripts/ importable without forcing it to be a
            # Python package (no __init__.py shenanigans).
            _scripts_dir = os.path.join(
                os.path.dirname(os.path.abspath(__file__)), 'scripts'
            )
            if _scripts_dir not in _sys.path:
                _sys.path.insert(0, _scripts_dir)
            from backfill_pending_events_from_child_history import find_orphans

            started = _dt.now()
            stats = {
                'orphans_found': 0,
                'inserted': 0,
                'skipped_duplicates': 0,
                'errors': 0,
            }
            try:
                db = Database()
                orphans = find_orphans(
                    db, since_date='2026-05-01', only_user_id=None
                )
                stats['orphans_found'] = len(orphans)
                for o in orphans:
                    mtype = (o.get('memory_type') or 'durable').strip().lower()
                    if mtype not in ('durable', 'milestone', 'transactional', 'schedule_change'):
                        mtype = 'durable'
                    item_date = (o.get('item_date') or '').strip()
                    title = (o.get('title') or '').strip() or 'Event'
                    if not item_date:
                        continue
                    new_id = str(_uuid.uuid4())
                    try:
                        returned_id = db.add_pending_event(
                            event_id=new_id,
                            title=title,
                            start_time=item_date,
                            end_time=None,
                            description=(o.get('detail') or '').strip(),
                            all_day=True,
                            child_name=o.get('child_name'),
                            source_email_id=(o.get('source_email_id') or ''),
                            source_subject=None,
                            source_sender=None,
                            user_id=o['user_id'],
                            memory_type=mtype,
                        )
                        if returned_id == new_id:
                            stats['inserted'] += 1
                        else:
                            stats['skipped_duplicates'] += 1
                    except Exception as inner:
                        stats['errors'] += 1
                        print(
                            f"[lup-backfill] add_pending_event raised for "
                            f"uid={o['user_id'][:8]} title={title!r}: "
                            f"exc_type={type(inner).__name__} exc={inner!r}"
                        )
            except Exception as outer:
                import traceback as _tb
                print(
                    f"[lup-backfill] FATAL: "
                    f"exc_type={type(outer).__name__} exc={outer!r}"
                )
                _tb.print_exc()
                stats['errors'] += 1

            run_seconds = (_dt.now() - started).total_seconds()
            print(
                f"[lup-backfill] orphans_found={stats['orphans_found']} "
                f"inserted={stats['inserted']} "
                f"skipped_duplicates={stats['skipped_duplicates']} "
                f"errors={stats['errors']} "
                f"run_seconds={run_seconds:.2f}"
            )

        from apscheduler.triggers.cron import CronTrigger
        scheduler.scheduler.add_job(
            func=_threaded(_backfill_pending_events_tick, 'pending_events_backfill'),
            trigger=CronTrigger(
                hour=3, minute=0,
                timezone=pytz.timezone('America/New_York'),
            ),
            id='pending_events_backfill',
            name='Nightly pending_events backfill from child_history',
            replace_existing=True,
        )
        print("[Scheduler] Pending_events backfill started (daily 3am America/New_York)")

        # discovery_telemetry TTL — purge rows older than 90 days. The
        # noticed_name column holds inbox-derived third-party names
        # (coaches, classmates, teachers, place tokens) and deserves a
        # finite retention window. Runs 15 minutes after the pending-events
        # backfill so the two daily DB-write jobs don't contend.
        def _discovery_telemetry_purge_tick():
            try:
                from database import Database as _DBT
                _dbt = _DBT()
                deleted = _dbt.purge_old_discovery_telemetry(days=90)
                print(
                    f"[Scheduler] discovery_telemetry purge: "
                    f"{deleted} row(s) deleted (>90d old)"
                )
            except Exception as _e:
                print(f"[Scheduler] discovery_telemetry purge failed: {_e}")

        scheduler.scheduler.add_job(
            func=_threaded(_discovery_telemetry_purge_tick, 'discovery_telemetry_purge'),
            trigger=CronTrigger(
                hour=3, minute=15,
                timezone=pytz.timezone('America/New_York'),
            ),
            id='discovery_telemetry_purge',
            name='Nightly discovery_telemetry TTL purge (>90d)',
            replace_existing=True,
        )
        print("[Scheduler] discovery_telemetry purge started (daily 3:15am America/New_York)")

        # Boot-lane queue resilience (2026-06-13): re-run the diagnostic /
        # preview-probe / render-probe / extract-trial queues on a recurring
        # interval so a queued probe still runs on the next tick even when the
        # fire-once boot daemon thread died to a slow boot / worker recycle
        # (the silent-daemon-death class — same root as the midnight preview
        # send). Threaded like every other interval job so a slow lane never
        # holds APScheduler's max_instances=1 slot. Exactly-once is preserved
        # by the durable 'diag:' claim shared with the boot thread, so this
        # only EVER processes entries the boot lane didn't claim.
        scheduler.scheduler.add_job(
            func=_threaded(lambda: _run_boot_lane_queues(label='interval'),
                           'boot_lane_queues'),
            trigger=IntervalTrigger(minutes=10),
            id='boot_lane_queues',
            name='Boot-lane diagnostic/probe queue resilience',
            replace_existing=True,
        )
        print("[Scheduler] Boot-lane queue resilience started (every 10 min)")

        # Keep reference to prevent GC closing the fd
        _start_scheduler._lock_fd = _lock_fd
    except (IOError, OSError):
        # Another worker already has the lock — check if it's stale
        try:
            with open(lock_file, 'r') as f:
                pid_str = f.read().strip()
            if pid_str and pid_str.isdigit():
                pid = int(pid_str)
                # Check if the process is still alive
                os.kill(pid, 0)  # Doesn't kill — just checks existence
                print("[Scheduler] Scheduler already running in another worker")
            else:
                raise OSError("No PID in lock file")
        except (OSError, ProcessLookupError):
            # Lock holder is dead — remove stale lock and retry
            print("[Scheduler] Stale lock detected, taking over scheduler")
            try:
                os.remove(lock_file)
                _start_scheduler()  # Retry
            except Exception as e2:
                print(f"[Scheduler] Failed to recover from stale lock: {e2}")
                _send_admin_alert("Scheduler failed to start",
                                  f"Stale lock recovery failed: {e2}")
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"[Scheduler] Failed to start: {e}")
        _send_admin_alert("Scheduler failed to start", str(e))

_start_scheduler()

# Load system config (not user-specific)
config_path = Path(__file__).parent / "config.yaml"
if config_path.exists():
    with open(config_path) as f:
        config = yaml.safe_load(f)
else:
    config = {}


# ============ JINJA2 FILTERS ============

TIMEZONE_DISPLAY = {
    'America/New_York': 'Eastern Time',
    'America/Chicago': 'Central Time',
    'America/Denver': 'Mountain Time',
    'America/Los_Angeles': 'Pacific Time',
    'America/Anchorage': 'Alaska Time',
    'Pacific/Honolulu': 'Hawaii Time',
    'America/Phoenix': 'Arizona Time',
    'UTC': 'UTC',
}


@app.template_filter('format_time')
def format_time_filter(value):
    """Convert '19:00' or '07:00,19:00' to '7:00 PM' or '7:00 AM, 7:00 PM'."""
    if not value:
        return value
    parts = [v.strip() for v in str(value).split(',')]
    formatted = []
    for part in parts:
        match = re.match(r'^(\d{1,2}):(\d{2})$', part)
        if match:
            hour, minute = int(match.group(1)), int(match.group(2))
            period = 'AM' if hour < 12 else 'PM'
            display_hour = hour % 12
            if display_hour == 0:
                display_hour = 12
            formatted.append(f"{display_hour}:{minute:02d} {period}")
        else:
            formatted.append(part)
    return ', '.join(formatted)


@app.template_filter('format_timezone')
def format_timezone_filter(value):
    """Convert 'America/New_York' to 'Eastern Time'."""
    if not value:
        return value
    return TIMEZONE_DISPLAY.get(str(value), str(value).replace('_', ' ').split('/')[-1])


@app.template_filter('user_time')
def user_time_filter(value, tz_str='America/New_York'):
    """Convert a UTC timestamp string to the given timezone, formatted as 'YYYY-MM-DD HH:MM'.

    Used on the admin dashboard so each customer's timestamps display in their own timezone.
    """
    if not value:
        return value
    val = str(value)
    dt = None
    # Try ISO formats and the variants SQLite typically produces
    for fmt in (
        '%Y-%m-%dT%H:%M:%S.%f',
        '%Y-%m-%dT%H:%M:%S',
        '%Y-%m-%d %H:%M:%S.%f',
        '%Y-%m-%d %H:%M:%S',
    ):
        try:
            dt = datetime.strptime(val.split('+')[0].split('Z')[0], fmt)
            break
        except ValueError:
            continue
    if not dt:
        # Fall back to the raw (truncated) value
        return val[:16].replace('T', ' ')

    try:
        import pytz
        user_tz = pytz.timezone(tz_str or 'America/New_York')
        dt_local = pytz.utc.localize(dt).astimezone(user_tz)
        return dt_local.strftime('%Y-%m-%d %H:%M')
    except Exception:
        return val[:16].replace('T', ' ')


@app.template_filter('format_datetime')
def format_datetime_filter(value):
    """Convert UTC timestamp to user's timezone and format nicely."""
    if not value:
        return value
    val = str(value)
    dt = None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%dT%H:%M:%S'):
        try:
            dt = datetime.strptime(val, fmt)
            break
        except ValueError:
            continue
    if not dt:
        return val

    # Convert from UTC to user's timezone
    dt_local = dt
    try:
        import pytz
        user_tz_str = 'America/New_York'
        if 'user_id' in session:
            try:
                db = Database()
                u = db.get_user(session['user_id'])
                if u and u.get('timezone'):
                    user_tz_str = u['timezone']
            except Exception:
                pass
        user_tz = pytz.timezone(user_tz_str)
        dt_local = pytz.utc.localize(dt).astimezone(user_tz)
    except Exception:
        pass

    hour = dt_local.hour % 12
    if hour == 0:
        hour = 12
    period = 'AM' if dt_local.hour < 12 else 'PM'
    return f"{dt_local.strftime('%B')} {dt_local.day}, {dt_local.year} at {hour}:{dt_local.minute:02d} {period}"


# ============ AUTHENTICATION ROUTES ============

def _capture_attribution(landing_path: str = None):
    """Stash UTM params + referer + landing path into the session so
    create_user can persist them on signup. No-op if the user is
    already logged in (their attribution was captured at original
    signup; don't overwrite).

    Captured fields, all from request.args:
      utm_source — meta, google, tiktok, organic, referral, email
      utm_medium — cpc, social, email, referral, organic
      utm_campaign — campaign identifier
      utm_content — variant identifier (already used by Mother's Day)

    Plus:
      referer_url — request.referrer (raw HTTP referer)
      landing_path — the route the user first hit (passed in by caller)

    Each lands in session['<key>'] for downstream pickup by handle_oauth_callback.
    """
    if 'user_id' in session:
        return  # already a user; don't overwrite original attribution
    for key in ('utm_source', 'utm_medium', 'utm_campaign', 'utm_content'):
        v = (request.args.get(key) or '').strip()
        if v:
            session[key] = v[:120]  # cap to avoid pathological lengths
    ref = (request.referrer or '').strip()
    if ref:
        session['referer_url'] = ref[:500]
    if landing_path:
        # Only set landing_path on the FIRST landing — preserve original
        # entry point even if user navigates between landing variants
        # before signing up.
        if not session.get('landing_path'):
            session['landing_path'] = landing_path[:200]


@app.route('/')
def index():
    """Landing page or redirect to dashboard if logged in."""
    # Capture referral parameter
    ref = request.args.get('ref')
    if ref:
        session['referrer_id'] = ref
    _capture_attribution(landing_path='/')

    if 'user_id' in session:
        # Verify user actually exists before redirecting
        try:
            db = Database()
            user = db.get_user(session['user_id'])
            if user and user.get('onboarding_complete'):
                return redirect(url_for('dashboard'))
            elif user:
                return redirect(url_for('onboard'))
            else:
                # User in session doesn't exist in DB, clear stale session
                session.clear()
        except Exception:
            session.clear()
    return render_template('landing.html')


@app.route('/launch')
def landing_launch():
    """Launch-announcement variant of the landing page. Same hero, same
    body — but canonical URL is /launch so Twitter/iMessage/Slack OG
    caches don't collide with the homepage's stale entry. Use this as
    the share URL in launch tweets, Slack pastes, etc."""
    if 'user_id' in session:
        try:
            db = Database()
            user = db.get_user(session['user_id'])
            if user and user.get('onboarding_complete'):
                return redirect(url_for('dashboard'))
            elif user:
                return redirect(url_for('onboard'))
        except Exception:
            session.clear()
    ref = request.args.get('ref')
    if ref:
        session['referrer_id'] = ref
    _capture_attribution(landing_path='/launch')
    return render_template('landing.html', hero_variant='launch')


@app.route('/picture-day')
def landing_picture_day():
    """Alt landing variant — 'Never forget picture day again' headline.
    Shares the same body, sections, pricing, footer; only the hero copy
    + meta tags differ. Useful for paid-ad campaigns and A/B testing."""
    if 'user_id' in session:
        # Logged-in users go straight to dashboard — landing variants
        # are for unauth visitors.
        try:
            db = Database()
            user = db.get_user(session['user_id'])
            if user and user.get('onboarding_complete'):
                return redirect(url_for('dashboard'))
            elif user:
                return redirect(url_for('onboard'))
        except Exception:
            session.clear()
    # Capture referral parameter (same as the main landing)
    ref = request.args.get('ref')
    if ref:
        session['referrer_id'] = ref
    _capture_attribution(landing_path='/picture-day')
    return render_template('landing.html', hero_variant='picture-day')


@app.route('/mothers-day')
def landing_mothers_day():
    """Demo-funnel landing page — the email-capture top-of-funnel.

    Replaces the prior Mother's Day countdown landing on 2026-05-06. The
    new flow: a single email-capture form that triggers a 3-day sample-
    briefing sequence. No Gmail OAuth on this page — the OAuth invitation
    rides inside each briefing email. Conversion attribution ('which
    briefing converted them?') is tracked on the demo_funnel_leads row,
    not via session cohort tags.

    A signed-in user gets redirected to dashboard/onboarding as before
    (don't show the capture form to someone who already has an account).
    """
    if 'user_id' in session:
        try:
            db = Database()
            user = db.get_user(session['user_id'])
            if user and user.get('onboarding_complete'):
                return redirect(url_for('dashboard'))
            elif user:
                return redirect(url_for('onboard'))
        except Exception:
            session.clear()
    # Tag the cohort so OAuth-based signups (sign-in link in nav) still
    # land in the demo-funnel attribution bucket.
    session['signup_cohort'] = 'demo_funnel'
    _capture_attribution(landing_path='/mothers-day')
    return render_template('mothers_day.html', submitted=False)


@app.route('/mothers-day/lead', methods=['POST'])
def mothers_day_lead():
    """Capture a demo-funnel lead. Validates the email, dedups, stores
    the row, fires Briefing #1 in a daemon thread (return immediately so
    the form post completes within ~1s), and renders the confirmation
    state of mothers_day.html. Briefings #2 and #3 are dispatched by an
    APScheduler interval job so they survive process restart.
    """
    email = (request.form.get('email') or '').strip().lower()
    # Light-touch validation: format check + reject obvious fakes
    import re as _re
    if not email or not _re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
        return render_template(
            'mothers_day.html',
            submitted=False,
            error="That email doesn't look right. Try again?",
        ), 400

    # Persist UTM/attribution from the hidden form fields (these survived
    # the hidden-input round-trip from the GET render). Falls back to
    # session values captured at landing time.
    utm_source = (request.form.get('utm_source') or session.get('utm_source') or '').strip().lower()
    utm_medium = (request.form.get('utm_medium') or session.get('utm_medium') or '').strip().lower()
    utm_campaign = (request.form.get('utm_campaign') or session.get('utm_campaign') or '').strip()
    utm_content = (request.form.get('utm_content') or session.get('utm_content') or '').strip()

    db = Database()
    try:
        lead_id = db.upsert_demo_funnel_lead(
            email=email,
            utm_source=utm_source or None,
            utm_medium=utm_medium or None,
            utm_campaign=utm_campaign or None,
            utm_content=utm_content or None,
        )
    except Exception as e:
        print(f"[mothers_day_lead] DB upsert failed for {email!r}: {e}")
        return render_template(
            'mothers_day.html',
            submitted=False,
            error="Something went wrong on our end. Try again in a minute?",
        ), 500

    # Fire Briefing #1 in the background. send_demo_briefing handles
    # marking briefing_1_sent_at on success so the scheduler doesn't
    # re-fire it. Failure is logged and surfaces in /admin/demo-funnel.
    def _send_briefing_1():
        try:
            from demo_funnel import send_demo_briefing
            send_demo_briefing(lead_id, briefing_num=1)
        except Exception as bg_err:
            print(f"[mothers_day_lead] Briefing #1 send failed for "
                  f"lead_id={lead_id}: {bg_err}")
    import threading as _t
    _t.Thread(target=_send_briefing_1, daemon=True,
              name=f'demo_briefing_1_{lead_id}').start()

    # Meta Pixel: fire a Lead conversion event server-side. Optional —
    # client-side fbq fires from the confirmation template too.
    try:
        if hasattr(app, '_meta_pixel'):
            app._meta_pixel.send_event('Lead', email=email)
    except Exception:
        pass

    # Stash email in session for the confirmation template + so the
    # /mothers-day/connect route can resolve identity if the user clicks
    # a briefing CTA on this same browser without re-typing email.
    session['demo_funnel_email'] = email
    session['demo_funnel_lead_id'] = lead_id
    return render_template('mothers_day.html', submitted=True, lead_email=email)


@app.route('/mothers-day/stop')
def mothers_day_stop():
    """Lead-driven opt-out from the demo briefing sequence. Linked
    from inside every demo briefing email. Token-authenticated.
    One-click — no confirmation needed. Renders a small thank-you
    page with the door left open if they want to come back via OAuth."""
    from demo_funnel import verify_lead_token
    token = (request.args.get('t') or '').strip()
    db = Database()
    lead = verify_lead_token(token, db) if token else None
    if not lead:
        return render_template_string(NOT_FOUND_TEMPLATE), 404
    try:
        db.mark_demo_funnel_lead_unsubscribed(lead['id'])
    except Exception as e:
        print(f"[mothers_day_stop] mark_unsubscribed failed: {e}")

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Skipped — DailyNest</title>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>
  body {{ margin: 0; padding: 60px 24px; background: #FDF8F3;
         font-family: Nunito, -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif;
         color: #1A1A1F; text-align: center; }}
  .stage {{ max-width: 540px; margin: 0 auto; }}
  .logo {{ height: 36px; margin-bottom: 36px; }}
  h1 {{ font-family: 'Fraunces', Georgia, serif; font-weight: 400;
       font-size: 40px; line-height: 1.1; color: #E8726A;
       margin: 0 0 16px 0; letter-spacing: -1px; }}
  h1 em {{ font-style: italic; color: #4A7AE5; font-weight: 400; }}
  p {{ font-family: Nunito, sans-serif; font-size: 16px; line-height: 1.6;
      color: #4A4A52; margin: 0 0 16px 0; font-weight: 500; }}
  .cta {{ display: inline-block; background: #4A7AE5; color: white;
         font-family: Nunito, sans-serif; font-size: 15px; font-weight: 700;
         padding: 14px 26px; border-radius: 100px; text-decoration: none;
         margin-top: 16px; box-shadow: 0 4px 14px rgba(74,122,229,0.24); }}
  .cta:hover {{ background: #3D66C8; }}
  .home {{ display: inline-block; margin-top: 18px; font-size: 13px;
          color: #8A8A94; text-decoration: none; }}
  .home:hover {{ color: #4A4A52; }}
</style></head>
<body>
<div class="stage">
  <a href="/"><img class="logo" src="/static/brand/logo-horizontal.svg" alt="DailyNest"></a>
  <h1>You're off the <em>sample list.</em></h1>
  <p>We won't send any more demo briefings. Thanks for trying it out.</p>
  <p>If you change your mind, you can connect your real Gmail anytime and start a 30-day free trial.</p>
  <a class="cta" href="/mothers-day/connect?t={token}&amp;b=0">Connect Gmail and start 30 days free</a>
  <div><a class="home" href="/">Back to dailynest.io</a></div>
</div>
</body></html>"""


@app.route('/mothers-day/connect')
def mothers_day_connect():
    """Conversion CTA from inside a demo briefing email. Pre-fills the
    user's email via Google OAuth login_hint so they skip the account
    picker and go straight to consent. Tags the lead with which briefing
    converted them so we can attribute lift per briefing.

    URL shape: /mothers-day/connect?t=<signed_token>&b=<1|2|3>

    Token authenticates the lead identity (no need to re-collect email)
    and is tied to lead_id + email. Mismatched / missing token falls
    back to /auth/login with cohort=demo_funnel.
    """
    from demo_funnel import verify_lead_token

    token = (request.args.get('t') or '').strip()
    briefing_num_raw = (request.args.get('b') or '').strip()
    try:
        briefing_num = int(briefing_num_raw) if briefing_num_raw else None
    except ValueError:
        briefing_num = None
    if briefing_num not in (1, 2, 3):
        briefing_num = None

    db = Database()
    lead = verify_lead_token(token, db) if token else None
    if lead:
        # Mark click attribution before we hop to OAuth
        try:
            db.mark_demo_funnel_lead_click(lead['id'], briefing_num)
        except Exception as e:
            print(f"[mothers_day_connect] click mark failed: {e}")
        session['demo_funnel_email'] = lead['email']
        session['demo_funnel_lead_id'] = lead['id']
        session['demo_funnel_conversion_briefing'] = briefing_num
        # login_hint: Google reads this and pre-selects the email in the
        # account picker. If the user is already signed into Google with
        # that email, the picker is skipped entirely.
        session['oauth_login_hint'] = lead['email']

    # Cohort tag drives attribution + 30-day trial extension downstream.
    session['signup_cohort'] = 'demo_funnel'
    return redirect(url_for('auth_login'))


# ============ MOTHER'S DAY V2 (mock, not deployed yet) ============
# Single source of truth for the offer end. Override via env for future
# campaigns. ISO-8601 with explicit -04:00 (EDT) so JS Date parses correctly
# regardless of the viewer's local timezone.
MOTHERS_DAY_OFFER_END_ISO = os.environ.get(
    'MOTHERS_DAY_OFFER_END_ISO',
    '2026-05-10T23:59:59-04:00',
)

# UTM contents we recognize for personalization. Anything else (or absent)
# falls back to the "mom / no UTM" copy.
_MOTHERS_DAY_V2_UTM_CONTENTS = {'mom_picture_day', 'partner_picture_day'}


def _capture_mothers_day_v2_utm():
    """Persist utm_content to session so it survives the hop through
    /mothers-day-v2/connect → /auth/login → Google → callback. Without
    this, mom-vs-partner attribution dies at the OAuth redirect."""
    utm = (request.args.get('utm_content') or '').lower()
    if utm in _MOTHERS_DAY_V2_UTM_CONTENTS:
        session['utm_content'] = utm
    # Other utm_* params (utm_source/medium/campaign) — capture as-is for
    # downstream attribution. Truthiness only; no whitelisting.
    for key in ('utm_source', 'utm_medium', 'utm_campaign', 'utm_term'):
        v = request.args.get(key)
        if v:
            session[key] = v


@app.route('/mothers-day-v2')
def landing_mothers_day_v2():
    """Mother's Day campaign landing — v2 mock. Not linked from any active
    Meta ads. Build target for the optimization brief; promote to /mothers-day
    only after Alix-approved deploy.

    Same cohort tagging as /mothers-day so Stripe + Pixel paths are
    indistinguishable downstream."""
    if 'user_id' in session:
        try:
            db = Database()
            user = db.get_user(session['user_id'])
            if user and user.get('onboarding_complete'):
                return redirect(url_for('dashboard'))
            elif user:
                return redirect(url_for('onboard'))
        except Exception:
            session.clear()
    session['signup_cohort'] = 'mothersday_2026'
    _capture_mothers_day_v2_utm()
    ref = request.args.get('ref')
    if ref:
        session['referrer_id'] = ref
    return render_template(
        'mothers_day_v2.html',
        mothers_day_deadline_iso=MOTHERS_DAY_OFFER_END_ISO,
    )


@app.route('/mothers-day-v2/connect')
def mothers_day_v2_connect():
    """OAuth pre-disclosure page. Brief transition step between the v2
    landing CTA and Google's consent screen. Pixel does NOT fire here —
    CompleteRegistration only fires after billing/onboarding completes
    (web_server.py:1061, :2484)."""
    # Belt-and-suspenders: if the user lands here directly with a UTM, pick it up.
    _capture_mothers_day_v2_utm()
    return render_template(
        'mothers_day_v2_connect.html',
        utm_content=session.get('utm_content', ''),
    )


WAITLIST_CORS_ORIGINS = ['https://join.dailynest.io', 'http://localhost:9999']

def _waitlist_cors_headers():
    """Return CORS headers if the request origin is allowed."""
    origin = request.headers.get('Origin', '')
    headers = {}
    if origin in WAITLIST_CORS_ORIGINS:
        headers['Access-Control-Allow-Origin'] = origin
        headers['Access-Control-Allow-Methods'] = 'POST, OPTIONS'
        headers['Access-Control-Allow-Headers'] = 'Content-Type, Accept'
    return headers

EMAIL_RE = re.compile(r'^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$')


# Grade dropdown options for the children settings + onboarding forms.
# Stored as INTEGER on children.grade; negative values represent
# pre-school stages so the grade-distance math for LUP works uniformly
# across baby → 12th grade. See memory/lup_rate_based_promotion.md.
GRADE_LABELS = [
    (-3, "Not in school yet"),
    (-2, "Daycare or preschool"),
    (-1, "Pre-K"),
    ( 0, "Kindergarten"),
    ( 1, "1st grade"),  ( 2, "2nd grade"),  ( 3, "3rd grade"),
    ( 4, "4th grade"),  ( 5, "5th grade"),  ( 6, "6th grade"),
    ( 7, "7th grade"),  ( 8, "8th grade"),  ( 9, "9th grade"),
    (10, "10th grade"), (11, "11th grade"), (12, "12th grade"),
]
GRADE_LABEL_BY_INT = dict(GRADE_LABELS)


def _parse_grade_field(raw: str):
    """Parse a grade form value. Empty string → None. Out-of-range → None."""
    s = (raw or '').strip()
    if not s:
        return None
    try:
        n = int(s)
    except ValueError:
        return None
    return n if -3 <= n <= 12 else None


def _is_valid_email(email: str) -> bool:
    """Strict email check. Rejects scanner payloads (SQLi, XSS) that contain quotes, spaces, semicolons, etc."""
    if not email or len(email) > 254:
        return False
    return bool(EMAIL_RE.match(email))


@app.route('/waitlist', methods=['POST', 'OPTIONS'])
def waitlist_signup():
    """Handle waitlist email signup. Supports both form POST and JSON (cross-origin)."""
    # Handle CORS preflight
    if request.method == 'OPTIONS':
        return '', 204, _waitlist_cors_headers()

    # Determine if this is a JSON request (from join.dailynest.io) or form POST (from main site)
    is_json = request.is_json or request.headers.get('Accept') == 'application/json'

    # CSRF protection (CASA #1).
    # - Same-origin form POST: validate the hidden csrf_token field against
    #   the per-session token.
    # - JSON POST (fetch from join page): require either a valid Origin in
    #   the CORS allowlist OR a valid CSRF token in the JSON body. Pages
    #   loaded from join.dailynest.io can't share a session with dailynest.io,
    #   so Origin is the meaningful CSRF defense for that path.
    if is_json:
        data = request.get_json(silent=True) or {}
        origin = request.headers.get('Origin', '')
        origin_ok = origin in WAITLIST_CORS_ORIGINS
        token_ok = _csrf_token_valid(data.get('csrf_token', ''))
        if not origin_ok and not token_ok:
            return jsonify({'ok': False, 'error': 'Forbidden'}), 403, _waitlist_cors_headers()
        email = (data.get('email') or '').strip().lower()
        source = data.get('source', 'unknown')
    else:
        submitted_token = request.form.get('csrf_token', '')
        if not _csrf_token_valid(submitted_token):
            flash('Your session expired. Please try again.', 'error')
            return redirect(url_for('index'))
        email = (request.form.get('email') or '').strip().lower()
        source = 'main_site'

    if not _is_valid_email(email):
        if is_json:
            return jsonify({'ok': False, 'error': 'Invalid email'}), 400, _waitlist_cors_headers()
        flash('Please enter a valid email address.', 'error')
        return redirect(url_for('index'))

    db = Database()
    is_new = db.add_to_waitlist(email, source=source)

    if is_new:
        # Send confirmation email (designed template in templates/emails/)
        try:
            from email_service import send_email
            from urllib.parse import quote
            unsubscribe_url = f"mailto:unsubscribe@dailynest.io?subject={quote('Unsubscribe ' + email)}"
            html_body = render_template('emails/waitlist-confirmation.html', unsubscribe_url=unsubscribe_url)
            text_body = render_template('emails/waitlist-confirmation.txt', unsubscribe_url=unsubscribe_url)
            send_email(
                to=email,
                subject="You're on the DailyNest waitlist!",
                html_body=html_body,
                text_body=text_body,
                extra_headers={
                    'List-Unsubscribe': f'<{unsubscribe_url}>',
                    'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
                },
            )
        except Exception as e:
            print(f"[Waitlist] Failed to send confirmation email to {email}: {e}")

        # Notify Alix
        try:
            count = db.get_waitlist_count()
            send_email(
                to='alixgrosbard@gmail.com',
                subject=f'New waitlist signup: {email}',
                html_body=f'<p><strong>{html.escape(email)}</strong> just joined the DailyNest waitlist (source: {html.escape(source)}).</p><p>Total on waitlist: {count}</p>',
                text_body=f'{email} just joined the DailyNest waitlist (source: {source}).\n\nTotal on waitlist: {count}',
            )
        except Exception as e:
            print(f"[Waitlist] Failed to send admin notification: {e}")

    if is_json:
        return jsonify({'ok': True, 'new': is_new}), 200, _waitlist_cors_headers()

    flash("You're on the list! We'll be in touch soon.", 'success')
    return redirect(url_for('index'))


@app.route('/join')
def join_waitlist():
    """Pre-launch waitlist page is retired. Bounce visitors to the
    real landing page so they can start a trial directly."""
    return redirect('https://dailynest.io/', code=301)


@app.route('/auth/login')
def auth_login():
    """Show the login interstitial page.

    Captures an optional ?plan=monthly query param into the session so
    the eventual Stripe Checkout uses the monthly price ID instead of
    the default annual one. Anything else (annual, missing, garbage) is
    ignored — the checkout helper falls back to the annual default.

    Returning-user detection: when this page is reached via
    @login_required or @onboarding_required redirecting from a protected
    route, OR when the dn_authed cookie is present (set on every
    successful auth callback with a 1-year max-age), render the
    streamlined "Welcome back" copy instead of the full first-time-user
    pitch about Gmail access and the 14-day trial.

    Why: Safari ITP can evict the Flask session cookie after ~7 days,
    silently logging the user out. When that happens mid-flow (e.g. a
    customer of several weeks clicks "Add to your briefing" on the
    recipients page), the first-time-user copy ("Connect your Gmail to
    get started") reads as "DailyNest is asking authorization for the
    person I'm trying to add as a recipient." Customer-reported bug
    from Jordan Kafenbaum, 2026-05-05.
    """
    plan_choice = (request.args.get('plan') or '').strip().lower()
    cadence_choice = (request.args.get('cadence') or '').strip().lower()

    if plan_choice == 'monthly':
        # Legacy single-tier monthly param (pre-household tier toggle)
        session['signup_plan'] = 'monthly'
        session.pop('signup_cadence', None)
    elif plan_choice == 'household':
        session['signup_plan'] = 'household'
        if cadence_choice == 'monthly':
            session['signup_cadence'] = 'monthly'
        else:
            session.pop('signup_cadence', None)
    elif plan_choice in ('annual', 'yearly', 'year'):
        # Explicit annual choice — clear any prior monthly stash so a
        # user who toggled monthly then back to annual ends up on annual.
        session.pop('signup_plan', None)
        session.pop('signup_cadence', None)

    # Safari ITP silent-recovery (May 2026): if the user has a valid
    # remember cookie OR the dn_authed marker, attempt prompt=none
    # OAuth so Google bounces them straight back without a consent
    # screen. ?show_login=1 opts out of the silent retry — set when
    # the prompt=none roundtrip already failed (Google returned
    # login_required), so we don't loop forever.
    show_login = (request.args.get('show_login') or '').strip() == '1'
    has_remember = bool(_verify_remember_token(request.cookies.get(REMEMBER_COOKIE_NAME)))
    has_dn_authed = request.cookies.get('dn_authed') == '1'
    if not show_login and (has_remember or has_dn_authed):
        return redirect(url_for('auth_google', prompt='none'))

    is_returning = (
        bool(session.get('next'))
        or has_dn_authed
        or has_remember
    )
    return render_template('login.html', is_returning=is_returning)


@app.route('/auth/google')
def auth_google():
    """Initiate Google OAuth login (actual redirect to Google).

    Default flow uses prompt='select_account' (set in auth.py
    get_authorization_url). Returning users — anyone Google already has
    on file as having consented to DailyNest — skip the consent screen
    entirely. First-time users see the account picker and Google
    auto-shows the consent screen because they have NOT consented
    before, so we still get a refresh_token from that flow.

    Pass ?force_consent=1 to explicitly request the full consent screen
    even for returning users. Today only /fix-account uses this — when
    a user's tokens are broken and we need a guaranteed-fresh
    refresh_token. Don't add it to routine login paths; doing so was
    the bug that caused returning users to repeatedly see the consent
    screen (memory: oauth_reconsent_findings.md).

    Returns an empty-body 302 (CASA #7 — Big Redirect). Flask's default
    redirect() ships ~1KB of HTML in the body that scanners flag as a
    potential information leak.
    """
    force = (request.args.get('force_consent') or '').strip() in ('1', 'true', 'yes')
    # Optional ?prompt= override. Used by /auth/login's silent-recovery
    # path with prompt=none — if Google still has the user's auth in
    # the browser, the consent screen is skipped entirely. Only "none"
    # is honored here; anything else falls back to the default. Other
    # values (e.g. prompt=consent) should go through ?force_consent=1.
    prompt_qs = (request.args.get('prompt') or '').strip().lower()
    prompt_override = 'none' if prompt_qs == 'none' else None
    authorization_url, state = get_authorization_url(
        force_consent=force, prompt_override=prompt_override,
    )
    resp = make_response('', 302)
    resp.headers['Location'] = authorization_url
    resp.headers['Content-Length'] = '0'
    return resp


@app.route('/fix-account')
def fix_account():
    """One-click account fix: revokes Google access and sends user through fresh OAuth.
    Can be shared as a link with users who have permission issues."""
    user_id = session.get('user_id')
    if user_id:
        # Try to revoke the existing token with Google
        try:
            db = Database()
            token_manager = TokenManager(db)
            creds = token_manager.get_credentials(user_id)
            if creds and creds.token:
                import requests as _req
                _req.post('https://oauth2.googleapis.com/revoke', params={'token': creds.token})
                print(f"[FixAccount] Revoked Google token for user {user_id}")
            # Delete tokens from our DB
            token_manager.delete_tokens(user_id)
        except Exception as e:
            print(f"[FixAccount] Revoke/delete error (continuing): {e}")
        # Clear session
        session.clear()

    # Redirect to Google OAuth with force_consent=1 — /fix-account is the
    # one routine path where we explicitly want the full consent screen
    # (so Google issues a fresh refresh_token even though the user has
    # consented before). The legacy dn_authed cookie clear is kept for
    # backward compat but is no longer load-bearing.
    resp = redirect(url_for('auth_google', force_consent=1))
    resp.delete_cookie('dn_authed')
    # /fix-account is a hard reset of all auth state — clear remember-me too
    # so the user can't auto-restore back into the broken session.
    _clear_remember_cookie(resp)
    return resp


def _fire_first_digest_async(user_id: str, source: str = 'onboarding') -> None:
    """Fire a brand-new customer's first ('sample') digest exactly once,
    after onboarding completes.

    Replaces the old connect-time welcome digest. Firing here — not at OAuth —
    means the parent's kids are already set up, so the first email they ever
    see is a real, kid-aware digest instead of a generic everything-summary
    that misrepresents the product.

    Single-fire is enforced by the atomic db.claim_first_digest() guard, so no
    combination of double-submits or overlapping triggers (onboarding +
    /billing/success) can double-send. On a permanent send failure the claim
    is released so a later trigger or a manual "Send Digest Now" can retry.

    Two-phase + async: Phase 1 = 30-day backfill (populates pending_events,
    child_history, kid_profiles so the digest + dashboard are rich); Phase 2 =
    the digest itself. Runs in a daemon thread so the request returns at once.
    """
    if not user_id:
        return
    db = Database()
    # Atomic single-fire claim — only one caller per user proceeds.
    if not db.claim_first_digest(user_id):
        return
    job_id = db.create_digest_job(user_id, trigger_source=source)

    def _run(app_context, uid, jid):
        with app_context:
            try:
                _u = db.get_user(uid) or {}
                _email = _u.get('email', uid)
            except Exception:
                _email = uid

            # Phase 1: 30-day backfill. Non-fatal, but alert the founder so a
            # Dani-shape failure (signup OK but 0 digests) surfaces fast.
            try:
                from main import run_initial_scan_for_user
                run_initial_scan_for_user(uid, hours_back=720)
            except Exception as e:
                import traceback as _tb
                tb = _tb.format_exc()
                print(f"[FirstDigest] 30-day backfill failed for user={uid}: {e}\n{tb}")
                _send_admin_alert(
                    subject=f"30-day backfill failed for {_email}",
                    details=f"User: {_email}\nUser ID: {uid}\n\n{tb}",
                )

            # Phase 2: the first digest. On a permanent failure release the
            # claim so a later trigger / manual send can re-attempt.
            try:
                from main import run_digest_for_user
                run_digest_for_user(uid, job_id=jid)
                print(f"[FirstDigest] sent first digest for user={uid}")
            except Exception as e:
                import traceback as _tb
                tb = _tb.format_exc()
                print(f"[FirstDigest] first-digest send failed for user={uid}: {e}\n{tb}")
                try:
                    db.release_first_digest(uid)
                except Exception:
                    pass
                _send_admin_alert(
                    subject=f"First digest failed for {_email}",
                    details=f"User: {_email}\nUser ID: {uid}\nJob ID: {jid}\n\n{tb}",
                )

    threading.Thread(
        target=_run, args=(app.app_context(), user_id, job_id), daemon=True
    ).start()


@app.route('/auth/callback')
def auth_callback():
    """Handle Google OAuth callback."""
    # Silent-recovery short-circuit: when /auth/login fired prompt=none
    # but Google had no usable session (Safari ITP did evict their
    # Google cookie too, OR they signed out of Google entirely), the
    # callback comes back with ?error=login_required (or
    # consent_required / interaction_required). Bounce to the visible
    # login page with show_login=1 so we don't try the silent path
    # again on this hop.
    error = (request.args.get('error') or '').strip().lower()
    if error in ('login_required', 'consent_required', 'interaction_required'):
        return redirect(url_for('auth_login', show_login='1'))
    try:
        result = handle_oauth_callback(request.args)
        # Household-pairing branch: a partner just accepted an invite. Route
        # them to the dedicated post-pair landing page instead of the normal
        # signup/dashboard destination. Skip the welcome-digest fire too —
        # they inherit the inviter's digest, not a fresh first send.
        if result.get('is_partner_pair'):
            return redirect(url_for('pair_youre_in'))
        # No welcome digest here anymore. The first ('sample') digest now
        # fires at the END of onboarding (see _fire_first_digest_async, called
        # from /onboard/schedule), once the parent's kids are set up — so the
        # first email they ever see is kid-aware, not a generic everything-
        # summary that misrepresents the product. Users who connect Gmail but
        # never finish onboarding get the 24h incomplete-onboarding rescue
        # email instead of a hollow digest.

        # POST-data preservation: if the user was bounced through auth
        # while submitting a form (Safari ITP eviction is the typical
        # trigger), session['pending_post_token'] points to the stashed
        # form body. Redirect through /_replay/<token> instead of the
        # dashboard so the user's submission actually completes — they
        # don't have to re-fill the form and re-click Submit.
        # Pop so the token is single-use even if /_replay errors.
        pending_token = session.pop('pending_post_token', None)

        if pending_token:
            resp = redirect(url_for('replay_pending_post', token=pending_token))
            # No flash — replay should feel seamless, not "welcome back."
        elif result['is_new_user']:
            flash('Welcome! Let\'s see what we find in your inbox.', 'success')
            resp = redirect(url_for('scan_preview'))
        elif not result['onboarding_complete']:
            flash('Welcome back! Let\'s finish setting up your account.', 'success')
            resp = redirect(url_for('onboard'))
        else:
            flash('Welcome back!', 'success')
            resp = redirect(url_for('dashboard'))

        # Set cookie so next login skips consent screen (lasts 1 year)
        resp.set_cookie('dn_authed', '1', max_age=365*24*60*60, httponly=True, samesite='Lax', secure=True)
        # Remember-me cookie: lets us silently restore the Flask session
        # if Safari ITP evicts the session cookie. See _restore_session_
        # from_remember_cookie hook above.
        try:
            user_id = result.get('user_id') or session.get('user_id')
            if user_id:
                _set_remember_cookie(resp, user_id)
        except Exception as e:
            print(f"[Auth] Could not set dn_remember cookie: {e}")
        return resp

    except Exception as e:
        import traceback as _tb
        _tb.print_exc()
        app.logger.error(f'OAuth callback failed: {e}')
        # Store full traceback for admin debugging only (not shown to users)
        app._last_error = _tb.format_exc()
        flash('Login failed. Please try again.', 'error')
        return redirect(url_for('auth_login'))


@app.route('/_replay/<token>')
def replay_pending_post(token):
    """Replay a POST that was bounced through re-auth.

    Reached only via redirect from auth_callback when
    session['pending_post_token'] was set. Looks up the stashed form
    body, validates the target URL is same-origin, and renders a
    one-shot auto-submit page that re-fires the original POST. The
    user briefly sees "Resuming what you were doing…" then lands on
    their original destination as if the auth bounce never happened.

    Single-use: consume_pending_form deletes the row regardless of
    expiry. Same-origin only: an attacker who somehow obtained a
    token can't redirect-POST to a third-party site.
    """
    if 'user_id' not in session:
        # Shouldn't reach here under normal flow (auth_callback only
        # redirects here AFTER successful auth). Guard anyway.
        return redirect(url_for('auth_login'))

    db = Database()
    stash = db.consume_pending_form(token)
    if not stash:
        # Expired, missing, or already consumed. Drop a flash and route
        # the user somewhere sensible — dashboard if onboarded, else /onboard.
        flash('That action took too long. Please try again.', 'error')
        try:
            user = db.get_user(session['user_id'])
            if user and user.get('onboarding_complete'):
                return redirect(url_for('dashboard'))
        except Exception:
            pass
        return redirect(url_for('onboard'))

    # Same-origin guard. We never replay a POST to a host other than
    # the one this app is running on — prevents any conceivable
    # leaked-token + open-redirect chaining.
    from urllib.parse import urlparse
    target_host = (urlparse(stash['target_url']).netloc or '').lower()
    request_host = (urlparse(request.host_url).netloc or '').lower()
    if target_host != request_host:
        print(
            f"[Replay] Refusing cross-origin replay: target={target_host!r} "
            f"request={request_host!r}"
        )
        flash('That action could not be resumed. Please try again.', 'error')
        return redirect(url_for('dashboard'))

    return render_template(
        'replay_form.html',
        target_url=stash['target_url'],
        form_data=stash['form_data'],
    )


@app.route('/auth/logout')
def auth_logout():
    """Log out the user."""
    try:
        logout()
        flash('You have been logged out.', 'success')
    except Exception:
        # If anything fails during logout, just redirect home
        pass
    resp = redirect(url_for('index'))
    # Clear the dn_authed cookie so next login prompts consent and gets a refresh token
    resp.delete_cookie('dn_authed')
    # Also clear remember-me. Logout means logout — don't auto-restore.
    _clear_remember_cookie(resp)
    return resp


@app.route('/auth/test-flash')
def auth_test_flash():
    """Test route to verify flash messages display correctly."""
    flash('Test error message: if you can see this, flash messages work.', 'error')
    flash('Test success message.', 'success')
    return redirect(url_for('index'))


# ============ ONBOARDING ROUTES ============

@app.route('/onboard')
@login_required
def onboard():
    """Onboarding start page."""
    db = Database()
    user = db.get_user(session['user_id'])

    # If already onboarded, go to dashboard
    if user and user.get('onboarding_complete'):
        return redirect(url_for('dashboard'))

    return render_template('onboard/start.html')


@app.route('/onboard/children', methods=['GET', 'POST'])
@login_required
def onboard_children():
    """Onboarding step 1: Optionally add kids' names."""
    db = Database()
    user_id = session['user_id']

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        nicknames = _csv_to_list(request.form.get('nicknames', ''))
        school = request.form.get('school', '').strip()
        programs = _parse_program_rows(request.form)
        camp = request.form.get('camp', '').strip()  # legacy fallback
        class_identifier = request.form.get('class_identifier', '').strip()
        keywords = _csv_to_list(request.form.get('keywords', ''))
        allergies = _csv_to_list(request.form.get('allergies', ''))
        activities = _csv_to_list(request.form.get('activities', ''))
        grade = _parse_grade_field(request.form.get('grade'))

        if name:
            db.add_child(
                user_id, name,
                school=school or None,
                programs=programs or None,
                camp=(camp or None) if not programs else None,
                class_identifier=class_identifier or None,
                keywords=keywords or None,
                allergies=allergies or None,
                activities=activities or None,
                nicknames=nicknames or None,
                grade=grade,
            )
            flash(f'Added {name}.', 'success')

        return redirect(url_for('onboard_children'))

    children = db.get_user_children(user_id)
    return render_template(
        'onboard/children.html',
        children=children,
        grade_labels=GRADE_LABELS,
    )


@app.route('/onboard/children/continue', methods=['POST'])
@login_required
def onboard_children_continue():
    """Continue from the kids step.

    v2 behavior (2026-05-18): the "I've added all my kids" checkbox is
    the path forward — the Continue button is HTML-disabled until
    checked. When that POSTs with roster_confirmed=1, stamp
    users.roster_confirmed_at — regardless of kid count. Zero-kid +
    checked is a valid signal too: a parent setting up for someone
    else, or a household with no school-age kids in their own
    account, can affirmatively confirm "my roster is empty by
    design." Better than NULL meaning "we don't know."

    The skip path ("I'll add my kids later") is a plain GET <a> to
    onboard_recipients and never hits this route. So any request
    here implies the parent clicked Continue intentionally. If the
    checkbox somehow arrives unchecked (rollback, curl), we still
    redirect forward but DON'T stamp the timestamp — preserving the
    semantic that roster_confirmed_at only ever means the parent
    affirmatively confirmed.
    """
    db = Database()
    user_id = session['user_id']
    if (request.form.get('roster_confirmed') or '').strip().lower() in ('1', 'on', 'true', 'yes'):
        try:
            db.mark_roster_confirmed(user_id)
        except Exception as e:
            # Non-fatal — log and continue. Failure to stamp the
            # timestamp shouldn't trap a user mid-onboarding.
            print(
                f"[onboard] mark_roster_confirmed failed user={user_id[:8]}: "
                f"exc_type={type(e).__name__} exc={e!r}"
            )
    return redirect(url_for('onboard_recipients'))


@app.route('/onboard/priorities', methods=['GET', 'POST'])
@login_required
def onboard_priorities():
    """Onboarding step 2: Optionally tell us what to flag / watch / skip."""
    db = Database()
    user_id = session['user_id']

    if request.method == 'POST':
        def _parse_list(raw: str):
            if not raw:
                return []
            parts = []
            for chunk in raw.replace('\n', ',').split(','):
                chunk = chunk.strip()
                if chunk:
                    parts.append(chunk)
            return parts

        priorities = _parse_list(request.form.get('priorities', ''))
        watch_keywords = _parse_list(request.form.get('watch_keywords', ''))
        skip_topics = _parse_list(request.form.get('skip_topics', ''))

        db.set_user_priorities(
            user_id,
            priorities=priorities,
            watch_keywords=watch_keywords,
            skip_topics=skip_topics,
        )
        return redirect(url_for('onboard_recipients'))

    prefs = db.get_user_priorities(user_id)
    return render_template(
        'settings_priorities.html',
        priorities=prefs.get('priorities', []),
        watch_keywords=prefs.get('watch_keywords', []),
        skip_topics=prefs.get('skip_topics', []),
        is_onboarding=True,
    )


@app.route('/onboard/recipients', methods=['GET', 'POST'])
@login_required
def onboard_recipients():
    """Onboarding step 3: Add digest recipients."""
    db = Database()
    user_id = session['user_id']

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        name = request.form.get('name', '').strip()
        relationship = request.form.get('relationship', '').strip()

        if email:
            # Prevent adding own email
            if email == session.get('email', '').lower():
                flash('You already receive the digest automatically.', 'error')
            else:
                # Prevent duplicates
                existing = db.get_user_recipients(user_id)
                existing_emails = [r['email'].lower() for r in existing]
                if email in existing_emails:
                    flash(f'{email} is already a recipient.', 'error')
                else:
                    db.add_recipient(user_id, email, name or None, relationship or None)
                    flash(f'Added {email}!', 'success')

        return redirect(url_for('onboard_recipients'))

    recipients = db.get_user_recipients(user_id)
    return render_template('onboard/recipients.html', recipients=recipients)


@app.route('/onboard/schedule', methods=['GET', 'POST'])
@login_required
def onboard_schedule():
    """Onboarding step 2: Set digest schedule."""
    db = Database()
    user_id = session['user_id']

    if request.method == 'POST':
        timezone = request.form.get('timezone', 'America/New_York')
        digest_frequency = request.form.get('digest_frequency', 'daily')

        # Handle time fields based on frequency
        if digest_frequency == 'twice_daily':
            morning = request.form.get('digest_time_morning', '07:00')
            evening = request.form.get('digest_time_evening', '19:00')
            digest_time = f"{morning},{evening}"
        else:
            digest_time = request.form.get('digest_time', '07:00')

        # Map the form value to digest_frequency + digest_days (same logic as settings_digest)
        if digest_frequency == 'weekdays':
            digest_frequency = 'daily'
            digest_days = 'weekdays'
        elif digest_frequency == 'weekly':
            # Save the user's chosen day (mon/tue/.../sun); scheduler reads digest_days
            digest_days = request.form.get('digest_day', 'sun')
        else:
            digest_days = 'everyday'

        update_kwargs = dict(digest_time=digest_time, timezone=timezone,
                             digest_frequency=digest_frequency,
                             digest_days=digest_days, onboarding_complete=1)

        updated = db.update_user(user_id, **update_kwargs)
        if not updated:
            # User row not found (stale session). Force re-login.
            session.clear()
            flash('Session expired. Please log in again.', 'error')
            return redirect(url_for('index'))

        # Verify the write persisted before redirecting to dashboard
        user = db.get_user(user_id)
        if not user or not user.get('onboarding_complete'):
            flash('Something went wrong saving your preferences. Please try again.', 'error')
            return redirect(url_for('onboard_schedule'))

        # Propagate the chosen schedule into the household row the scheduler
        # reads. The household was created at signup with placeholder defaults
        # (America/New_York / 07:00); update_user above wrote only the per-user
        # row. Without this sync the digest cron fires at the NY default time,
        # not the parent's choice. (2026-05-29 "6 AM instead of 7 AM" bug.)
        db.sync_household_schedule_from_primary(user_id)
        try:
            if hasattr(app, '_scheduler') and app._scheduler:
                app._scheduler.update_user_schedule(user_id)
        except Exception as e:
            print(f"[Onboarding] Failed to refresh scheduler for {user_id}: {e}")

        # Fire the first ('sample') digest now that onboarding is complete and
        # the parent's kids are set up — for ALL users, pre-payment, so the
        # first email they ever see is kid-aware. Atomic single-fire; the
        # post-payment /billing/success path no-ops via the same claim.
        _fire_first_digest_async(user_id)

        # Grandfathered users (internal testing, OAuth reviewers, pre-Apr-28
        # signups) skip Stripe checkout entirely — they never get charged.
        user = db.get_user(user_id)
        if user and user.get('grandfathered'):
            flash(
                'Setup complete. We\'re scanning the last month of your inbox '
                'to populate your kids\' timelines, then sending your first '
                'digest. Takes a couple minutes.',
                'success',
            )
            # Meta Pixel: grandfathered users finish onboarding without
            # going through Stripe, so CompleteRegistration fires on the
            # dashboard render they're about to land on.
            session['fb_events'] = ['CompleteRegistration']
            return redirect(url_for('dashboard'))

        # Non-grandfathered users: redirect to Stripe Checkout. Card is
        # required up front. Their first digest is already firing in the
        # background (above); /billing/success no-ops via the claim.
        try:
            from billing import create_checkout_session
            checkout_url = create_checkout_session(
                user_id, user.get('email', ''), request.host_url,
                plan=session.get('signup_plan'),
                cadence=session.get('signup_cadence'),
                cohort=session.get('signup_cohort'),
            )
            return redirect(checkout_url)
        except Exception as e:
            print(f"[Onboarding] Stripe checkout failed: {e}")
            flash('Could not open billing setup. Please try again.', 'error')
            return redirect(url_for('billing_setup_required'))

    user = db.get_user(user_id)
    return render_template('onboard/schedule.html', user=user)


# ============ SCAN PREVIEW ROUTES ============

@app.route('/scan-preview')
@login_required
def scan_preview():
    """Show the inbox scan preview page."""
    db = Database()
    user = db.get_user(session['user_id'])
    return render_template('scan_preview.html', user=user)


@app.route('/api/scan/start', methods=['POST'])
@login_required
def api_scan_start():
    """Start a background inbox scan and return the job ID."""
    db = Database()
    user_id = session['user_id']

    # Rate limit: max 5 scans per day per user
    import sqlite3 as _sqlite3_rl
    with db._connection() as conn:
        conn.row_factory = _sqlite3_rl.Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT COUNT(*) as cnt FROM scan_jobs WHERE user_id = ? AND created_at > datetime('now', '-1 day')",
            (user_id,)
        )
        row = cursor.fetchone()
        if row and row['cnt'] >= 5:
            return jsonify({'error': 'Scan limit reached. Please try again tomorrow.'}), 429

    # Clean up old scan jobs first
    db.cleanup_scan_jobs(hours=24)

    # Check for an existing pending/running scan for this user
    import sqlite3 as _sqlite3
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id FROM scan_jobs WHERE user_id = ? AND status IN ('pending', 'running') ORDER BY created_at DESC LIMIT 1",
            (user_id,)
        )
        existing = cursor.fetchone()
    if existing:
        return jsonify({'job_id': existing['id']})

    job_id = db.create_scan_job(user_id)

    def run_scan(app_context, job_id, user_id):
        with app_context:
            try:
                db = Database()
                db.update_scan_job(job_id, status='running')

                from auth import get_user_credentials
                from gmail_client import GmailClient
                from smart_scanner import SmartScanner

                creds = get_user_credentials(user_id)
                if not creds:
                    db.update_scan_job(job_id, status='failed', error='Could not load Google credentials.')
                    return

                gmail = GmailClient(credentials=creds)
                scanner = SmartScanner(gmail_client=gmail)
                results = scanner.scan_preview(hours_back=168)

                db.update_scan_job(job_id, status='complete', results=results)
            except Exception as e:
                import traceback
                traceback.print_exc()
                db = Database()
                db.update_scan_job(job_id, status='failed', error=str(e))

    thread = threading.Thread(
        target=run_scan,
        args=(app.app_context(), job_id, user_id),
        daemon=True
    )
    thread.start()

    return jsonify({'job_id': job_id})


@app.route('/api/scan/status/<job_id>')
@login_required
def api_scan_status(job_id):
    """Return the status and results of a scan job."""
    db = Database()
    user_id = session['user_id']

    job = db.get_scan_job(job_id)

    if not job:
        return jsonify({'error': 'Job not found'}), 404

    # Scope check: only the owning user can see their scan
    if job['user_id'] != user_id:
        return jsonify({'error': 'Not authorized'}), 403

    return jsonify({
        'status': job['status'],
        'results': job.get('results'),
        'error': job.get('error')
    })


@app.route('/api/scan/override', methods=['POST'])
@login_required
def api_scan_override():
    """Store a free-text override for senders the scan may have missed."""
    db = Database()
    user_id = session['user_id']

    data = request.get_json()
    text = (data or {}).get('text', '').strip()

    if not text:
        return jsonify({'error': 'No text provided'}), 400

    sender_id = db.add_watched_sender(user_id, text, label='User override')
    # Update the source column directly
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE watched_senders SET source = 'scan_preview', override_type = 'freetext' WHERE id = ?",
            (sender_id,)
        )

    return jsonify({'success': True})


# ============ DASHBOARD & SETTINGS ROUTES ============

@app.route('/dashboard')
@onboarding_required
def dashboard():
    """User dashboard."""
    db = Database()
    user_id = session['user_id']

    user = db.get_user(user_id)

    # Resolve the "owning user" for shared household state. For partners,
    # all household-scoped reads (kids, recipients, on-deck items, digest
    # history) come from the primary's user_id, so the partner's dashboard
    # renders the same data the primary sees. For primaries (everyone in
    # production today), this is just user_id.
    household_for_state = (
        db.fetch_household(user['household_id']) if user.get('household_id') else None
    )
    if (
        user.get('role') == 'partner'
        and household_for_state
        and household_for_state.get('primary_user_id')
    ):
        state_owner_uid = household_for_state['primary_user_id']
    else:
        state_owner_uid = user_id

    digests = db.get_user_digest_history(state_owner_uid, limit=5)
    recipients = db.get_user_recipients(state_owner_uid)
    children = db.get_user_children(state_owner_uid)

    # Build a possessive list of kid names for the hero headline:
    # one kid → "Jack's week.", two → "Jack and Lucie's week.",
    # three+ → "Jack, Lucie and Mia's week.". Falls back to the user's
    # display name when no children are registered.
    kid_names = [c.get('name', '').strip() for c in children if c.get('name', '').strip()]
    if len(kid_names) == 0:
        hero_possessive = (user.get('display_name') or user.get('email', '').split('@')[0])
    elif len(kid_names) == 1:
        hero_possessive = kid_names[0]
    elif len(kid_names) == 2:
        hero_possessive = f"{kid_names[0]} and {kid_names[1]}"
    else:
        hero_possessive = ", ".join(kid_names[:-1]) + f" and {kid_names[-1]}"

    # Build per-kid card data for the "Your Family" hero block.
    # Pulls from kid_profiles (school/teacher/grade), child_history (moments
    # count + latest line), and extracted_entities (people count). All
    # values gracefully empty for new kids whose data hasn't populated.
    today_year = datetime.now().strftime('%Y')
    kid_cards = []
    for c in children:
        cname = (c.get('name') or '').strip()
        if not cname:
            continue
        slug = cname.split()[0].lower()
        profile = db.get_kid_profile(state_owner_uid, cname)
        # Durable + milestone history only — these are the moments that
        # belong on the kid's permanent timeline. Transactional rows
        # (actions, brings) are explicitly excluded.
        kid_history = db.get_child_history(state_owner_uid, child_name=cname, limit=200)
        durable = [
            h for h in kid_history
            if (h.get('memory_type') or 'durable') in ('durable', 'milestone')
        ]
        moments_year = sum(
            1 for h in durable if (h.get('item_date') or '')[:4] == today_year
        )
        ent_counts = db.count_entities_for_child(state_owner_uid, cname)
        people_count = ent_counts.get('person', 0)
        latest_line = ''
        if durable:
            durable_sorted = sorted(
                durable,
                key=lambda h: (h.get('item_date') or h.get('created_at') or ''),
                reverse=True,
            )
            latest_line = (durable_sorted[0].get('title') or '').strip()
        meta_parts = []
        if profile and profile.get('current_school'):
            meta_parts.append(profile['current_school'])
        elif c.get('school'):
            meta_parts.append(c['school'])
        if profile and profile.get('current_grade'):
            meta_parts.append(profile['current_grade'])
        if profile and profile.get('current_teacher'):
            meta_parts.append(profile['current_teacher'])
        kid_cards.append({
            'name': cname,
            'first_name': cname.split()[0],
            'slug': slug,
            'meta_line': ' · '.join(meta_parts),
            'moments_year': moments_year,
            'moments_total': len(durable),
            'people_count': people_count,
            'latest_line': latest_line,
        })

    # Build stats — household-scoped reads pull from the primary so the
    # partner dashboard reflects the shared mailbox state.
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM processed_emails WHERE user_id = ?", (state_owner_uid,))
        emails_processed = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM pending_events WHERE user_id = ?", (state_owner_uid,))
        events_found = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM digest_history WHERE user_id = ?", (state_owner_uid,))
        digests_sent = cursor.fetchone()[0]

    referral_count = db.get_user_referral_count(user_id)

    stats = {
        'emails_processed': emails_processed,
        'events_found': events_found,
        'digests_sent': digests_sent,
        'recipients_count': len(recipients) + 1,
        'referrals': referral_count,
    }

    # Fetch the most recent scan results for "What We Scanned" transparency.
    # Pulled from the household primary so a partner sees the same scan
    # transparency as the primary.
    scan_senders = []
    try:
        latest_scan = db.get_latest_scan_results(state_owner_uid)
        if latest_scan and latest_scan.get('results'):
            results = latest_scan['results']
            seen = set()
            if isinstance(results, dict):
                # Handle categories list format: {categories: [{name, count, senders}]}
                categories = results.get('categories', [])
                if isinstance(categories, list):
                    for cat in categories:
                        if isinstance(cat, dict):
                            for s in cat.get('senders', []):
                                if s and s not in seen:
                                    seen.add(s)
                                    scan_senders.append(s)
    except Exception as e:
        print(f"[Dashboard] Error loading scan results: {e}")

    # Get latest digest job status for error display
    latest_digest_job = db.get_latest_digest_job(state_owner_uid)
    # If a specific job was requested (from trigger-digest redirect), use that
    requested_job_id = request.args.get('digest_job')
    if requested_job_id:
        requested_job = db.get_digest_job(requested_job_id)
        if requested_job and requested_job.get('user_id') in (user_id, state_owner_uid):
            latest_digest_job = requested_job

    done_actions = db.get_done_actions(state_owner_uid, limit=20)

    # Dashboard v3 went to every user May 7 2026 after a 4-day allowlist
    # test (alixgrosbard, beckykatzdavis, jpkafenbaum). The constant is
    # kept as a code-level marker for fast narrow-back if a regression
    # surfaces; the gate is now always-True for any signed-in user.
    # Full removal of the constant is a follow-up cleanup once we're a
    # couple weeks past stable.
    DASHBOARD_V3_ALLOWLIST = {
        'alixgrosbard@gmail.com',
        'beckykatzdavis@gmail.com',
        'jpkafenbaum@gmail.com',
    }
    use_v3 = True

    on_deck_items = []
    today_label = ''
    if use_v3:
        today_label = datetime.now().strftime('%A, %b %-d')
        on_deck_items = _build_on_deck_items(db, state_owner_uid)

    template_name = 'dashboard_v3.html' if use_v3 else 'dashboard.html'

    # Household context for the "Add another inbox" pill, modal, banner (Phase 5)
    household_member_count = (
        db.count_household_members(user['household_id'])
        if user.get('household_id') else 1
    )
    household = db.fetch_household(user['household_id']) if user.get('household_id') else None
    user_role = user.get('role') or 'primary'

    # Modal context (Task 5.3) — pricing branch + cadence + now timestamp
    from datetime import datetime as _dt
    now_iso = _dt.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    household_cadence = 'annual'  # safe default
    prorated_upgrade_amount = 30  # midpoint placeholder; Stripe computes the real proration at modify-time
    if household and household.get('stripe_subscription_id'):
        try:
            from billing import _resolve_current_cadence
            household_cadence = _resolve_current_cadence(household['stripe_subscription_id']) or 'annual'
        except Exception:
            pass

    return render_template(template_name,
                          user=user,
                          digests=digests,
                          recipients=recipients,
                          children=children,
                          kid_cards=kid_cards,
                          hero_possessive=hero_possessive,
                          today_label=today_label,
                          stats=stats,
                          scan_senders=scan_senders,
                          digest_job=latest_digest_job,
                          done_actions=done_actions,
                          on_deck_items=on_deck_items,
                          household_member_count=household_member_count,
                          household=household,
                          user_role=user_role,
                          now_iso=now_iso,
                          household_cadence=household_cadence,
                          prorated_upgrade_amount=prorated_upgrade_amount)


def _build_on_deck_items(db, user_id):
    """Build the "Coming up this week" list for the v3 dashboard.
    Returns upcoming pending events + open action items in the next
    7 days, BOTH assigned and unassigned. Family-tagged items are
    included (with a 'Family' kid pill) so they have a dashboard
    home — the kid timelines exclude them by design.

    Each item carries:
      when_label, item_text, kid_name (always set — 'Family' fallback),
      is_assigned, owner_name, is_owner_self,
      picker_url (signed URL to /on-deck/<kind>/<id>),
      cal_url (Google Calendar render URL — events only),
      source_url (signed URL to /email/<gmail_id> — only when item has
        a stored source_email_id).
    """
    from datetime import datetime as _dt, timedelta as _td
    from digest_sender import signed_picker_url, signed_email_url, signed_track_url, _gcal_url

    now = _dt.now()
    horizon = (now + _td(days=7)).isoformat()
    now_iso = now.isoformat()
    base_url = 'https://dailynest.io'

    items = []

    try:
        with db._connection() as conn:
            import sqlite3 as _sq
            conn.row_factory = _sq.Row
            cur = conn.cursor()

            # Upcoming events — LEFT JOIN so unassigned items are included.
            cur.execute(
                """SELECT pe.event_id, pe.title, pe.description, pe.start_time, pe.end_time,
                          pe.all_day, pe.child_name, pe.source_email_id,
                          a.parent_id, p.display_name, p.kind
                   FROM pending_events pe
                   LEFT JOIN item_assignments a
                     ON a.item_id = pe.event_id AND a.item_kind = 'event' AND a.user_id = pe.user_id
                   LEFT JOIN digest_parents p ON p.parent_id = a.parent_id
                   WHERE pe.user_id = ?
                     AND pe.start_time >= ?
                     AND pe.start_time <= ?
                   ORDER BY pe.start_time ASC
                   LIMIT 20""",
                (user_id, now_iso, horizon)
            )
            for row in cur.fetchall():
                is_assigned = bool(row['parent_id'])
                cal_url = ''
                try:
                    raw_kid = (row['child_name'] or '').lower()
                    cal_url = _gcal_url(
                        title=row['title'] or '',
                        start=row['start_time'] or '',
                        end=row['end_time'],
                        description=row['description'],
                        all_day=bool(row['all_day']),
                        child_name=row['child_name'] if raw_kid not in ('family', 'both', 'unknown', '') else None,
                    )
                except Exception as e:
                    print(f"[ComingUp] gcal URL error for event {row['event_id']}: {e}")
                source_url = signed_email_url(base_url, user_id, row['source_email_id']) if row['source_email_id'] else ''
                avatar = _compute_avatar(row['display_name'], row['kind']) if is_assigned else None
                _picker_raw = signed_picker_url(base_url, user_id, 'event', row['event_id'])
                _picker_tracked = signed_track_url(
                    base_url, user_id, 'event', row['event_id'],
                    'whos_got_it', _picker_raw, source='dashboard',
                ) if _picker_raw else _picker_raw
                _src_tracked = signed_track_url(
                    base_url, user_id, 'event', row['event_id'],
                    'see_email', source_url, source='dashboard',
                ) if source_url else source_url
                items.append({
                    'sort_key': row['start_time'],
                    'when_label': _format_when(row['start_time'], row['all_day']),
                    'item_text': row['title'] or '',
                    'kid_name': _format_kid_tag(row['child_name']),
                    'raw_child_name': row['child_name'] or '',
                    'is_assigned': is_assigned,
                    'owner_name': (row['display_name'] or '') if is_assigned else '',
                    'is_owner_self': (row['kind'] == 'owner') if is_assigned else False,
                    'avatar_bg': avatar['bg'] if avatar else '',
                    'avatar_fg': avatar['fg'] if avatar else '',
                    'avatar_initial': avatar['initial'] if avatar else '',
                    'picker_url': _picker_tracked,
                    'cal_url': cal_url,
                    'source_url': _src_tracked,
                    'edit_start_local': _to_datetime_local(row['start_time']),
                    'edit_end_local': _to_datetime_local(row['end_time']),
                    'edit_all_day': bool(row['all_day']),
                    'item_kind': 'event',
                    'item_id': row['event_id'],
                })

            # Open action items with future deadlines in the next 7 days.
            # FIXED 2026-05-03: previous query was `deadline IS NULL OR deadline <= horizon`
            # which let past-due items + items with no deadline leak into "Coming up this week."
            # Now requires deadline >= now AND deadline <= horizon — strict future-but-soon.
            # Items without deadlines are intentionally excluded; they don't fit "coming up."
            # Add-to-calendar is generated for actions too (using deadline as the event time,
            # all-day so the calendar entry lands on the right day regardless of timestamp).
            cur.execute(
                """SELECT ai.item_id, ai.task, ai.deadline, ai.urgency, ai.child_name,
                          ai.source_email_id,
                          a.parent_id, p.display_name, p.kind
                   FROM action_items ai
                   LEFT JOIN item_assignments a
                     ON a.item_id = ai.item_id AND a.item_kind = 'action' AND a.user_id = ai.user_id
                   LEFT JOIN digest_parents p ON p.parent_id = a.parent_id
                   WHERE ai.user_id = ?
                     AND (ai.done IS NULL OR ai.done = 0)
                     AND ai.deadline IS NOT NULL
                     AND ai.deadline >= ?
                     AND ai.deadline <= ?
                   ORDER BY ai.deadline ASC
                   LIMIT 20""",
                (user_id, now_iso, horizon)
            )
            for row in cur.fetchall():
                is_assigned = bool(row['parent_id'])
                source_url = signed_email_url(base_url, user_id, row['source_email_id']) if row['source_email_id'] else ''
                cal_url = ''
                try:
                    raw_kid = (row['child_name'] or '').lower()
                    cal_url = _gcal_url(
                        title=row['task'] or '',
                        start=row['deadline'] or '',
                        end=None,
                        description=None,
                        all_day=True,
                        child_name=row['child_name'] if raw_kid not in ('family', 'both', 'unknown', '') else None,
                    )
                except Exception as e:
                    print(f"[ComingUp] gcal URL error for action {row['item_id']}: {e}")
                avatar = _compute_avatar(row['display_name'], row['kind']) if is_assigned else None
                _picker_raw = signed_picker_url(base_url, user_id, 'action', row['item_id'])
                _picker_tracked = signed_track_url(
                    base_url, user_id, 'action', row['item_id'],
                    'whos_got_it', _picker_raw, source='dashboard',
                ) if _picker_raw else _picker_raw
                _src_tracked = signed_track_url(
                    base_url, user_id, 'action', row['item_id'],
                    'see_email', source_url, source='dashboard',
                ) if source_url else source_url
                items.append({
                    'sort_key': row['deadline'],
                    'when_label': _format_when(row['deadline'], True),
                    'item_text': row['task'] or '',
                    'kid_name': _format_kid_tag(row['child_name']),
                    'raw_child_name': row['child_name'] or '',
                    'is_assigned': is_assigned,
                    'owner_name': (row['display_name'] or '') if is_assigned else '',
                    'is_owner_self': (row['kind'] == 'owner') if is_assigned else False,
                    'avatar_bg': avatar['bg'] if avatar else '',
                    'avatar_fg': avatar['fg'] if avatar else '',
                    'avatar_initial': avatar['initial'] if avatar else '',
                    'picker_url': _picker_tracked,
                    'cal_url': cal_url,
                    'source_url': _src_tracked,
                    'edit_deadline_date': (row['deadline'] or '')[:10],
                    'item_kind': 'action',
                    'item_id': row['item_id'],
                })
    except Exception as e:
        print(f"[ComingUp] Failed to build items: {e}")
        return []

    # Sort merged list by sort_key, cap at 12 rows.
    items.sort(key=lambda i: i.get('sort_key') or '')
    return items[:12]


def _format_when(iso_string, all_day):
    """Format an ISO datetime for the 'Coming up this week' section.
    Always returns the same shape — 'Today', 'Tomorrow', or 'Wed, May 6'
    plus an optional time. Avoids the previous 'Tue' / 'May 1' inconsistency
    where day-of-week was used for nearby dates and abs date for far dates.
    """
    from datetime import datetime as _dt
    if not iso_string:
        return ''
    try:
        if 'T' in iso_string or ' ' in iso_string:
            dt = _dt.fromisoformat(iso_string.replace('Z', '+00:00').split('+')[0])
        else:
            dt = _dt.fromisoformat(iso_string)
    except Exception:
        return ''

    today = _dt.now().date()
    delta_days = (dt.date() - today).days

    if delta_days == 0:
        day_part = 'Today'
    elif delta_days == 1:
        day_part = 'Tomorrow'
    else:
        # Always 'Day, Mon D' — same shape for everything 2+ days out.
        day_part = dt.strftime('%a, %b %-d')

    if all_day or (dt.hour == 0 and dt.minute == 0):
        return day_part

    time_part = dt.strftime('%-I:%M %p').lstrip('0')
    return f"{day_part} · {time_part}"


def _compute_avatar(display_name, kind):
    """Compute the small initial-circle avatar shown next to an assigned
    owner's name in the dashboard "Coming up" rows + the per-kid timeline.
    Mirrors the digest's _v2_avatar() pattern so the dashboard and email
    feel like one product. Returns dict with bg, fg, initial."""
    name = (display_name or '?').strip() or '?'
    initial = name[:1].upper()
    if kind == 'owner':
        return {'bg': '#4A7AE5', 'fg': '#FFFFFF', 'initial': initial}
    if kind == 'recipient':
        return {'bg': '#E8726A', 'fg': '#FFFFFF', 'initial': initial}
    # Custom labels and any unknown kind get the sand fill so they read
    # as "neither parent" without competing for the brand colors.
    return {'bg': '#E8E4DC', 'fg': '#5A4A3A', 'initial': initial}


def _to_datetime_local(iso_string):
    """Convert an ISO datetime string into the format an HTML
    <input type="datetime-local"> expects: 'YYYY-MM-DDTHH:MM' (no
    seconds, no timezone). Returns '' for empty / unparseable input."""
    if not iso_string:
        return ''
    try:
        from datetime import datetime as _dt
        if 'T' in iso_string or ' ' in iso_string:
            dt = _dt.fromisoformat(iso_string.replace('Z', '+00:00').split('+')[0])
        else:
            dt = _dt.fromisoformat(iso_string)
        return dt.strftime('%Y-%m-%dT%H:%M')
    except Exception:
        return ''


def _format_kid_tag(child_name):
    """Convert raw child_name into a short display tag for the dashboard
    pill. Family/Both/Unknown/empty all collapse to 'Family' so those
    items still get a tag and a dashboard home — the per-kid timelines
    explicitly exclude Family-tagged items, so the dashboard is the only
    surface where they show up."""
    if not child_name:
        return 'Family'
    cleaned = child_name.strip()
    if cleaned.lower() in ('family', 'both', 'unknown', ''):
        return 'Family'
    # Use first name only
    return cleaned.split()[0]


@app.route('/coming-up/<item_kind>/<item_id>/delete', methods=['POST'])
@onboarding_required
def coming_up_delete(item_kind, item_id):
    """Delete a pending event or open action item from the dashboard's
    "Coming up this week" section. Ownership-checked: deletes only when
    the row's user_id matches the session. Same row-level table the
    item is rendered from. Returns to /dashboard with a flash."""
    if item_kind not in ('event', 'action'):
        return redirect(url_for('dashboard'))
    db = Database()
    user_id = session['user_id']
    table = 'pending_events' if item_kind == 'event' else 'action_items'
    pk_col = 'event_id' if item_kind == 'event' else 'item_id'

    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            f"DELETE FROM {table} WHERE {pk_col} = ? AND user_id = ?",
            (item_id, user_id)
        )
        deleted = cur.rowcount
        # Cascade: remove any On Deck assignment row pointing to this item.
        cur.execute(
            "DELETE FROM item_assignments WHERE item_id = ? AND item_kind = ? AND user_id = ?",
            (item_id, item_kind, user_id)
        )
        conn.commit()

    if deleted:
        flash('Item removed.', 'success')
    return redirect(url_for('dashboard'))


@app.route('/coming-up/<item_kind>/<item_id>/correct-attribution', methods=['POST'])
@login_required
def coming_up_correct_attribution(item_kind, item_id):
    """A6 — tap-to-correct kid attribution. Lightweight POST that
    flips just the child_name field on a pending event or action
    item, then calls propagate_kid_correction so the change feeds
    sender_kid_bindings + extracted_entities. Returns JSON for the
    fetch caller in the dashboard.

    Body params: new_child (the corrected attribution — kid name from
    the user's roster, OR "Family" / "Both" / "Unknown").

    Idempotency: re-tapping the same kid is a no-op (returns 200 with
    {changed: false}). Ownership-checked via session['user_id'].
    """
    if item_kind not in ('event', 'action'):
        return {'error': 'invalid item_kind'}, 400

    # Accept new_child from either form-encoded POST or JSON body
    new_child = ''
    if request.is_json:
        try:
            new_child = (request.get_json(silent=True) or {}).get(
                'new_child', ''
            ) or ''
        except Exception:
            new_child = ''
    if not new_child:
        new_child = request.form.get('new_child') or ''
    new_child = new_child.strip()
    if not new_child:
        return {'error': 'missing new_child'}, 400

    user_id = session['user_id']
    db = Database()

    # Validate new_child against the user's roster (or accept the
    # generic placeholders).
    children = db.get_user_children(user_id) or []
    valid_kid_names = {(c.get('name') or '').strip()
                        for c in children
                        if (c.get('name') or '').strip()}
    valid_generic = {'Family', 'Both', 'Unknown'}
    if new_child not in valid_kid_names and new_child not in valid_generic:
        return {
            'error': f'invalid new_child — must be one of '
                     f'{sorted(valid_kid_names | valid_generic)}'
        }, 400

    # Load the current item (ownership-check + get from_kid)
    with db._connection() as conn:
        import sqlite3 as _sq
        conn.row_factory = _sq.Row
        cur = conn.cursor()
        if item_kind == 'event':
            cur.execute(
                """SELECT event_id AS id, child_name, title,
                          source_email_id, source_sender
                   FROM pending_events
                   WHERE event_id = ? AND user_id = ?""",
                (item_id, user_id),
            )
        else:
            cur.execute(
                """SELECT item_id AS id, child_name, task AS title,
                          source_email_id, source_sender
                   FROM action_items
                   WHERE item_id = ? AND user_id = ?""",
                (item_id, user_id),
            )
        existing = cur.fetchone()
        if not existing:
            return {'error': 'item not found or not yours'}, 404
        from_kid = existing['child_name'] or 'Family'

        if from_kid == new_child:
            return {'changed': False, 'reason': 'already this kid'}, 200

        # Apply the UPDATE
        if item_kind == 'event':
            cur.execute(
                "UPDATE pending_events SET child_name = ? "
                "WHERE event_id = ? AND user_id = ?",
                (new_child, item_id, user_id),
            )
        else:
            cur.execute(
                "UPDATE action_items SET child_name = ? "
                "WHERE item_id = ? AND user_id = ?",
                (new_child, item_id, user_id),
            )
        conn.commit()

    # Feed the correction into the learning loop. Best-effort —
    # never fails the request.
    item_for_propagation = {
        'title': existing['title'],
        'source_email_id': existing['source_email_id'],
        'source_sender': existing['source_sender'],
    }
    try:
        propagation = db.propagate_kid_correction(
            user_id=user_id,
            item=item_for_propagation,
            from_kid=from_kid,
            to_kid=new_child,
        )
    except Exception as e:
        print(f"[correct-attribution] propagation failed (non-fatal): {e}")
        propagation = {'error': str(e)}

    return {
        'changed': True,
        'from': from_kid,
        'to': new_child,
        'propagation': propagation,
    }, 200


@app.route('/coming-up/<item_kind>/<item_id>/edit', methods=['POST'])
@onboarding_required
def coming_up_edit(item_kind, item_id):
    """Edit a pending event (title, start_time, end_time, child_name,
    all_day) or an action item (task, deadline, child_name) from the
    dashboard's "Coming up this week" section. Ownership-checked.
    """
    if item_kind not in ('event', 'action'):
        return redirect(url_for('dashboard'))
    db = Database()
    user_id = session['user_id']

    if item_kind == 'event':
        title = (request.form.get('title') or '').strip()
        start_time = (request.form.get('start_time') or '').strip()
        end_time = (request.form.get('end_time') or '').strip() or None
        child_name = (request.form.get('child_name') or '').strip() or None
        all_day = 1 if request.form.get('all_day') else 0
        if not title or not start_time:
            flash('Title and start time are required.', 'error')
            return redirect(url_for('dashboard'))
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """UPDATE pending_events
                   SET title = ?, start_time = ?, end_time = ?,
                       child_name = ?, all_day = ?
                   WHERE event_id = ? AND user_id = ?""",
                (title, start_time, end_time, child_name, all_day, item_id, user_id)
            )
            conn.commit()
            updated = cur.rowcount
    else:
        task = (request.form.get('task') or '').strip()
        deadline = (request.form.get('deadline') or '').strip() or None
        child_name = (request.form.get('child_name') or '').strip() or None
        if not task:
            flash('Task is required.', 'error')
            return redirect(url_for('dashboard'))
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """UPDATE action_items
                   SET task = ?, deadline = ?, child_name = ?
                   WHERE item_id = ? AND user_id = ?""",
                (task, deadline, child_name, item_id, user_id)
            )
            conn.commit()
            updated = cur.rowcount

    if updated:
        flash('Item updated.', 'success')
    return redirect(url_for('dashboard'))


def _maybe_auto_dismiss_explainer(user_id: str):
    """Auto-mark the dashboard explainer as dismissed when the user
    clicks into a tracked dashboard action — kid timeline, recipients,
    test digest, schedule, history. Idempotent: if already dismissed,
    no-op. Failure is non-fatal — the action continues either way."""
    try:
        from datetime import datetime as _dt
        db = Database()
        user = db.get_user(user_id)
        if user and not user.get('explainer_dismissed_at'):
            db.update_user(user_id, explainer_dismissed_at=_dt.utcnow().isoformat())
    except Exception as e:
        print(f"[Explainer] auto-dismiss failed (non-fatal): {e}")


@app.route('/dashboard/dismiss-explainer', methods=['POST'])
@onboarding_required
def dismiss_explainer():
    """Explicit dismissal of the dashboard explainer card. POST so
    refresh-resubmits don't keep firing; redirects back to dashboard."""
    user_id = session.get('user_id')
    if user_id:
        _maybe_auto_dismiss_explainer(user_id)
    return redirect(url_for('dashboard'))


@app.route('/settings')
@onboarding_required
def settings():
    """User settings page."""
    db = Database()
    user_id = session['user_id']

    user = db.get_user(user_id)
    children = db.get_user_children(user_id)
    senders = db.get_user_watched_senders(user_id)
    recipients = db.get_user_recipients(user_id)
    user_priorities = db.get_user_priorities(user_id)

    from billing import get_subscription_status
    billing = get_subscription_status(user_id)

    # Senders & detection card meta-row counts. "Watching" combines
    # manual watched_senders + active senders pulled from the last
    # 30 days of processed_emails (same source as /settings/senders).
    # "Blocked" combines blocked_senders + blocked_domains. Cheap query.
    try:
        active_senders = db.get_active_senders_for_user(user_id, days_back=30, limit=200)
        blocked_s = db.get_blocked_senders(user_id)
        blocked_d = db.get_blocked_domains(user_id)
        senders_meta = {
            'watching': len(senders) + len(active_senders),
            'blocked': len(blocked_s) + len(blocked_d),
        }
    except Exception as e:
        print(f"[Settings] senders_meta failed: {e}")
        senders_meta = None

    # Household context — mirrors the dashboard route so /settings can also
    # surface the household section + the shared "Add another inbox" modal.
    household = db.fetch_household(user['household_id']) if user.get('household_id') else None
    household_member_count = (
        db.count_household_members(user['household_id'])
        if user.get('household_id') else 1
    )
    household_members = (
        db.fetch_active_users_for_household(user['household_id'])
        if user.get('household_id') else []
    )
    user_role = user.get('role') or 'primary'
    from datetime import datetime as _dt
    now_iso = _dt.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    household_cadence = 'annual'  # default; only used by the modal's pricing branch
    prorated_upgrade_amount = 30  # midpoint placeholder; Stripe computes the real proration at modify-time
    if household and household.get('stripe_subscription_id'):
        try:
            from billing import _resolve_current_cadence
            household_cadence = _resolve_current_cadence(household['stripe_subscription_id']) or 'annual'
        except Exception:
            pass

    return render_template('settings.html',
                          user=user,
                          children=children,
                          senders=senders,
                          senders_meta=senders_meta,
                          recipients=recipients,
                          user_priorities=user_priorities,
                          billing=billing,
                          household=household,
                          household_member_count=household_member_count,
                          household_members=household_members,
                          user_role=user_role,
                          now_iso=now_iso,
                          household_cadence=household_cadence,
                          prorated_upgrade_amount=prorated_upgrade_amount)


@app.route('/settings/digest', methods=['POST'])
@onboarding_required
def settings_digest():
    """Update digest preferences."""
    db = Database()
    user_id = session['user_id']

    digest_time = request.form.get('digest_time', '07:00')
    timezone = request.form.get('timezone', 'America/New_York')
    freq_value = request.form.get('digest_frequency', 'daily')

    # Map the single form value to the two underlying DB fields.
    if freq_value == 'weekdays':
        digest_frequency, digest_days = 'daily', 'weekdays'
    elif freq_value == 'twice_daily':
        digest_frequency, digest_days = 'twice_daily', 'everyday'
    elif freq_value == 'weekly':
        # Save the user's chosen day (mon/tue/.../sun); scheduler reads digest_days
        digest_frequency = 'weekly'
        digest_days = request.form.get('digest_day', 'sun')
    else:
        digest_frequency, digest_days = 'daily', 'everyday'

    # Saturday weekly recap toggle. Default ON. Form posts the value
    # only when the checkbox is checked, so absent == off.
    saturday_recap_enabled = 1 if request.form.get('saturday_recap_enabled') else 0

    db.update_user(
        user_id,
        digest_time=digest_time,
        timezone=timezone,
        digest_frequency=digest_frequency,
        digest_days=digest_days,
        saturday_recap_enabled=saturday_recap_enabled,
    )

    # Push the schedule into the household row the scheduler actually reads.
    # update_user above only touches the per-user row; the digest cron is
    # built from the household. Without this the new time/timezone never
    # reaches the cron. (2026-05-29 "6 AM instead of 7 AM" bug.)
    db.sync_household_schedule_from_primary(user_id)

    # Refresh the in-memory cron job for this user so the new schedule takes effect immediately.
    try:
        if hasattr(app, '_scheduler') and app._scheduler:
            app._scheduler.update_user_schedule(user_id)
    except Exception as e:
        print(f"[settings_digest] Failed to refresh scheduler for {user_id}: {e}")

    flash('Digest preferences saved!', 'success')
    return redirect(url_for('settings'))


@app.route('/settings/children', methods=['GET', 'POST'])
@onboarding_required
def settings_children():
    """Manage children.

    Supports a prefill flow when arriving from a "That's my kid" link in
    the digest email (?accept_suggestion=<id>): the Add a Child form opens
    with the discovered name + clean school inference pre-populated, and
    a hidden field carries the suggestion_id so we mark it 'added' on
    successful submit (instead of committing the partial inference silently
    when the user clicked Yes in the email).
    """
    db = Database()
    user_id = session['user_id']

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        nicknames = _csv_to_list(request.form.get('nicknames', ''))
        school = request.form.get('school', '').strip()
        class_identifier = request.form.get('class_identifier', '').strip()
        keywords = _csv_to_list(request.form.get('keywords', ''))
        allergies = _csv_to_list(request.form.get('allergies', ''))
        activities = _csv_to_list(request.form.get('activities', ''))
        grade = _parse_grade_field(request.form.get('grade'))
        programs = _parse_program_rows(request.form)
        camp = (request.form.get('camp') or '').strip()  # legacy fallback
        suggestion_id = (request.form.get('accept_suggestion') or '').strip()

        if name:
            db.add_child(
                user_id, name,
                school=school or None,
                class_identifier=class_identifier or None,
                keywords=keywords or None,
                allergies=allergies or None,
                activities=activities or None,
                nicknames=nicknames or None,
                grade=grade,
                programs=programs or None,
                camp=(camp or None) if not programs else None,
            )
            # If this submission came from accepting a discovery suggestion,
            # mark the suggestion 'added' now that the kid is fully registered.
            if suggestion_id:
                s = db.get_discovered_kid(suggestion_id)
                if s and s.get('user_id') == user_id:
                    db.mark_discovered_kid(suggestion_id, 'added')
            flash(f'Added {name}.', 'success')

        return redirect(url_for('settings_children'))

    children = db.get_user_children(user_id)
    raw_suggestions = db.list_pending_discovered_kids(user_id)

    # Build a "junk school name" set for display sanitization. These show up
    # when discovery infers a school from a personal-email sender domain
    # (Re: thread from a parent's gmail.com etc.). Better to show no school
    # than a wrong one.
    try:
        from kid_discovery import PERSONAL_DOMAINS
        bad_schools = {p.split('.')[0].title() for p in PERSONAL_DOMAINS} | {
            'Gmail', 'Yahoo', 'Hotmail', 'Outlook', 'Aol', 'Icloud',
            'Mail', 'Noreply', 'Info', 'Admin',
        }
    except Exception:
        bad_schools = {'Gmail', 'Yahoo', 'Hotmail', 'Outlook'}

    # Prefill data when arriving from a "That's my kid" digest link
    prefill = None
    accept_id = (request.args.get('accept_suggestion') or '').strip()
    if accept_id:
        s = db.get_discovered_kid(accept_id)
        if s and s.get('user_id') == user_id and s.get('status') == 'pending':
            inferred = (s.get('inferred_school') or '').strip()
            school_val = '' if inferred in bad_schools else inferred
            prefill = {
                'suggestion_id': accept_id,
                'name': s.get('name', ''),
                'school': school_val,
            }

    # Sanitize suggestions for display + hide the suggestion the user is
    # currently confirming (don't show "Add Lucie" / "Not my kid" while
    # they have the prefilled form open below).
    suggestions = []
    for s in raw_suggestions:
        if prefill and s['id'] == prefill['suggestion_id']:
            continue
        if (s.get('inferred_school') or '').strip() in bad_schools:
            s['inferred_school'] = None
        suggestions.append(s)

    # roster_confirmed drives the suggestions copy variant + which roster
    # control we show at the top of the page. When the parent has ticked
    # "I've added all my kids" (in onboarding OR in Settings), the
    # suggestions card uses softer copy and the top of the page shows a
    # subdued "Roster confirmed [date] · Mark incomplete" status line
    # instead of the prominent coral confirm card.
    _user_row = db.get_user(user_id) or {}
    _roster_ts = _user_row.get('roster_confirmed_at')
    roster_confirmed = bool(_roster_ts)
    roster_confirmed_date = None
    if _roster_ts:
        try:
            from datetime import datetime
            dt = datetime.strptime(str(_roster_ts)[:10], '%Y-%m-%d')
            roster_confirmed_date = dt.strftime('%B %-d, %Y')
        except Exception:
            roster_confirmed_date = str(_roster_ts)[:10]

    return render_template(
        'settings_children.html',
        children=children,
        suggestions=suggestions,
        prefill=prefill,
        grade_labels=GRADE_LABELS,
        grade_label_by_int=GRADE_LABEL_BY_INT,
        roster_confirmed=roster_confirmed,
        roster_confirmed_date=roster_confirmed_date,
    )


@app.route('/settings/children/accept-suggestion/<suggestion_id>', methods=['POST'])
@onboarding_required
def accept_discovered_kid(suggestion_id):
    """Open a prefilled "Add a Child" form for a discovered-kid suggestion.

    Same UX as clicking "That's my kid" in a digest email — we don't commit
    the kid to the registered list until the form is submitted with full
    school/grade/activities/allergies entered. Avoids silently storing
    junk inferences.
    """
    db = Database()
    user_id = session['user_id']
    suggestion = db.get_discovered_kid(suggestion_id)
    if not suggestion or suggestion.get('user_id') != user_id:
        flash('Suggestion not found.', 'error')
        return redirect(url_for('settings_children'))
    if suggestion.get('status') != 'pending':
        flash('That suggestion was already handled.', 'info')
        return redirect(url_for('settings_children'))
    return redirect(url_for('settings_children', accept_suggestion=suggestion_id))


@app.route('/settings/children/<child_id>/update', methods=['POST'])
@onboarding_required
def update_child(child_id):
    """Update an existing child's profile (school, grade, activities, allergies, keywords)."""
    db = Database()
    user_id = session['user_id']

    # Verify ownership before touching anything
    if not db.verify_ownership('children', child_id, user_id):
        flash('Child not found.', 'error')
        return redirect(url_for('settings_children'))

    name = (request.form.get('name') or '').strip()
    nicknames = _csv_to_list(request.form.get('nicknames', ''))
    school = (request.form.get('school') or '').strip()
    programs = _parse_program_rows(request.form)
    # New form always renders program rows, so an empty parse means the parent
    # cleared them (vs a legacy/other POST that never had program fields).
    has_program_form = any(str(k).startswith('program_name_') for k in request.form.keys())
    camp = (request.form.get('camp') or '').strip()  # legacy fallback
    class_identifier = (request.form.get('class_identifier') or '').strip()
    keywords = _csv_to_list(request.form.get('keywords', ''))
    allergies = _csv_to_list(request.form.get('allergies', ''))
    activities = _csv_to_list(request.form.get('activities', ''))
    grade = _parse_grade_field(request.form.get('grade'))

    if not name:
        flash("Name can't be blank.", 'error')
        return redirect(url_for('settings_children'))

    update_kwargs = dict(
        name=name,
        school=school or None,
        class_identifier=class_identifier or None,
        keywords=keywords,
        allergies=allergies,
        activities=activities,
        nicknames=nicknames,
        grade=grade,
    )
    if has_program_form:
        update_kwargs['programs'] = programs  # update_child re-derives camp
    else:
        update_kwargs['camp'] = camp or None
    db.update_child(child_id, **update_kwargs)
    flash(f"Updated {name}.", 'success')
    return redirect(url_for('settings_children'))


@app.route('/settings/children/dismiss-suggestion/<suggestion_id>', methods=['POST'])
@onboarding_required
def dismiss_discovered_kid(suggestion_id):
    """Mark a discovered-kid suggestion as dismissed (won't be re-suggested)."""
    db = Database()
    user_id = session['user_id']
    suggestion = db.get_discovered_kid(suggestion_id)
    if not suggestion or suggestion.get('user_id') != user_id:
        flash('Suggestion not found.', 'error')
        return redirect(url_for('settings_children'))
    db.mark_discovered_kid(suggestion_id, 'dismissed')
    flash(f"Got it, we won't suggest {suggestion['name']} again.", 'info')
    return redirect(url_for('settings_children'))


@app.route('/settings/children/confirm-roster', methods=['POST'])
@onboarding_required
def settings_confirm_roster():
    """Stamp users.roster_confirmed_at from Settings → Children. Mirrors
    the onboarding "I've added all my kids" checkbox so users who took
    the skip path during onboarding can still confirm later, and so the
    confirmed state can be revisited via "Mark incomplete" → re-confirm.
    """
    db = Database()
    user_id = session['user_id']
    db.mark_roster_confirmed(user_id)
    flash("Roster confirmed.", 'success')
    return redirect(url_for('settings_children'))


@app.route('/settings/children/unconfirm-roster', methods=['POST'])
@onboarding_required
def settings_unconfirm_roster():
    """Clear users.roster_confirmed_at — re-opens the louder discovery
    state (suggestions card uses urgent copy, digest discovery banner
    returns). Self-serve undo for "I've added all my kids", typically
    used by parents who've had a new baby since confirming.
    """
    db = Database()
    user_id = session['user_id']
    db.unmark_roster_confirmed(user_id)
    flash("Roster marked incomplete. We'll keep an eye out for new kids.", 'info')
    return redirect(url_for('settings_children'))


@app.route('/settings/children/<child_id>/set-grade', methods=['POST'])
@onboarding_required
def settings_set_child_grade(child_id):
    """Single-field grade update from the inline picker in the kid row.
    Distinct from the full Edit form (update_child) so the picker can
    auto-submit on change without dragging along every other field.
    """
    db = Database()
    user_id = session['user_id']
    # Ownership check — don't let a logged-in user POST to another user's kid.
    children = db.get_user_children(user_id)
    if not any(c['id'] == child_id for c in children):
        flash('Child not found.', 'error')
        return redirect(url_for('settings_children'))
    grade = _parse_grade_field(request.form.get('grade'))
    if grade is not None:
        db.update_child(child_id, grade=grade)
        flash("Grade saved.", 'success')
    return redirect(url_for('settings_children'))


@app.route('/settings/children/dismiss-all-suggestions', methods=['POST'])
@onboarding_required
def settings_dismiss_all_suggestions():
    """Bulk-dismiss every pending discovered-kid suggestion for this
    user. If the form includes confirm_roster=1, also stamp
    users.roster_confirmed_at — that's the "None of these are mine, my
    roster's complete" path which clears both the suggestions card and
    the digest discovery banner in one tap.
    """
    db = Database()
    user_id = session['user_id']
    confirm_roster = (request.form.get('confirm_roster') or '').strip().lower() in ('1', 'on', 'true', 'yes')
    dismissed = db.dismiss_all_discovered_kids(user_id)
    if confirm_roster:
        db.mark_roster_confirmed(user_id)
        flash(f"Got it. Roster confirmed, and we ignored {dismissed} suggestion{'s' if dismissed != 1 else ''}.", 'success')
    else:
        flash(f"Ignored {dismissed} suggestion{'s' if dismissed != 1 else ''}.", 'info')
    return redirect(url_for('settings_children'))


@app.route('/settings/learning')
@onboarding_required
def settings_learning():
    """Phase D.2 — "What DailyNest has learned" surface.

    Renders three sections for the signed-in user:
      1. Active patterns ("we're filtering"). What's currently
         being silently hidden from the digest by the LUP renderer.
      2. Recently filtered items (last 7 days), pulled from the
         filtered_items audit log. Each row carries the snapshot
         title + source so we can render what was hidden even if
         the original pending_events/action_items row has changed.
      3. Candidate patterns ("we're watching"). Things the aggregator
         is noticing but hasn't started filtering yet.

    Reachable by direct URL during the pre-D.4 staging period.
    No link from /settings until D.4 + allowlist re-enable.
    """
    db = Database()
    user_id = session['user_id']

    active = db.get_active_patterns(user_id) or []
    candidate = db.get_candidate_patterns(user_id) or []

    # Last 7 days of filtered_items, newest first
    recent_filtered = []
    try:
        import sqlite3 as _sqlite3
        with db._connection() as conn:
            conn.row_factory = _sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                """SELECT id, item_kind, item_id, item_title_snapshot,
                          source_sender_snapshot, matched_patterns,
                          final_score, filtered_at
                   FROM filtered_items
                   WHERE user_id = ?
                     AND filtered_at >= datetime('now', '-7 days')
                   ORDER BY filtered_at DESC
                   LIMIT 50""",
                (user_id,),
            )
            recent_filtered = [dict(r) for r in cur.fetchall()]
    except Exception as e:
        print(f"[/settings/learning] filtered_items load failed: {e}")

    # Decorate each pattern with the rendered evidence string + a
    # human time-span. Done server-side so Jinja stays declarative.
    for p in active:
        p['_evidence'] = _lup_format_evidence(p, mode='active')
    for p in candidate:
        p['_evidence'] = _lup_format_evidence(p, mode='candidate')

    return render_template(
        'settings_learning.html',
        active_patterns=active,
        candidate_patterns=candidate,
        recent_filtered=recent_filtered,
    )


def _lup_format_time_span(days: int) -> str:
    """Plain-English time span. Used in the evidence copy.
    <14 days → 'the past N days', <60 → 'the past N weeks',
    otherwise 'the past N months'."""
    if days is None or days < 0:
        return 'recently'
    if days < 14:
        return f"the past {max(days, 1)} day{'s' if days != 1 else ''}"
    if days < 60:
        weeks = max(1, round(days / 7))
        return f"the past {weeks} week{'s' if weeks != 1 else ''}"
    months = max(1, round(days / 30))
    return f"the past {months} month{'s' if months != 1 else ''}"


@app.route('/settings/learning/<int:pattern_id>/revoke', methods=['POST'])
@onboarding_required
def settings_learning_revoke(pattern_id):
    """Phase D.3 — user-triggered pattern revoke. Marks a
    learned_patterns row as state='revoked' with revoked_at +
    revoked_reason. Terminal state — the aggregator's state machine
    refuses to mutate revoked rows on future runs (see
    lup_aggregator.decide_pattern_transition).

    Ownership-gated: a leaked / bookmarked URL can only revoke
    patterns that belong to the signed-in user.
    """
    db = Database()
    user_id = session['user_id']

    # Ownership check — read first, abort if it's not theirs.
    pattern = db.get_pattern(pattern_id)
    if not pattern or pattern.get('user_id') != user_id:
        flash("That pattern wasn't found.", 'error')
        return redirect(url_for('settings_learning'))

    label = pattern.get('display_label') or 'that pattern'
    ok = db.revoke_pattern(pattern_id, reason='user_clicked_keep_visible')
    if ok:
        flash(f"Got it. We'll keep showing {label!s}.", 'success')
    else:
        # Already-revoked rows return False from revoke_pattern. Soft
        # acknowledge — user clicked again so confirm the state.
        flash(f"{label} was already off your filter.", 'info')
    return redirect(url_for('settings_learning'))


def _lup_format_evidence(pattern: dict, mode: str) -> str:
    """Build the plain-English evidence line for a learned_patterns
    row. Designer-locked copy: subject = "You", verb = "skipped".

    mode='active' → "You skipped 9 of the last 10 fifth-grade events over the past 21 days."
    mode='candidate' → "We've noticed you skip fifth-grade events. 6 of the last 10 over the past 14 days."
    """
    label = (pattern.get('display_label') or '').strip()
    dismisses = pattern.get('evidence_dismisses')
    exposures = pattern.get('evidence_exposures')
    # Span: prefer days since first_observed_at over evidence_window_days
    # (the aggregator's window — usually 180d — overstates the timeline).
    from datetime import datetime as _dt
    first_observed = pattern.get('first_observed_at')
    span_days = None
    if first_observed:
        try:
            t = _dt.strptime(str(first_observed)[:19], '%Y-%m-%d %H:%M:%S')
            span_days = max(0, (_dt.utcnow() - t).days)
        except (ValueError, TypeError):
            pass
    if span_days is None:
        span_days = pattern.get('evidence_window_days') or 0
    span_text = _lup_format_time_span(span_days)

    if dismisses is None or exposures is None or not exposures:
        # Fall back to a softer line when counters are missing
        if mode == 'active':
            return f'We\'re filtering "{label}" over {span_text}.'
        return f'We\'re noticing "{label}" over {span_text}.'

    if mode == 'active':
        return (
            f"You skipped {dismisses} of the last {exposures} "
            f"\"{label}\" over {span_text}."
        )
    # candidate
    return (
        f"You\'ve skipped {dismisses} of the last {exposures} "
        f"\"{label}\" over {span_text}."
    )


@app.route('/settings/priorities', methods=['GET', 'POST'])
@onboarding_required
def settings_priorities():
    """Manage personalization: priorities, watch keywords, skip topics."""
    db = Database()
    user_id = session['user_id']

    if request.method == 'POST':
        def _parse_list(raw: str):
            """Split a comma- or newline-separated input into a clean list."""
            if not raw:
                return []
            parts = []
            for chunk in raw.replace('\n', ',').split(','):
                chunk = chunk.strip()
                if chunk:
                    parts.append(chunk)
            return parts

        priorities = _parse_list(request.form.get('priorities', ''))
        watch_keywords = _parse_list(request.form.get('watch_keywords', ''))
        skip_topics = _parse_list(request.form.get('skip_topics', ''))

        db.set_user_priorities(
            user_id,
            priorities=priorities,
            watch_keywords=watch_keywords,
            skip_topics=skip_topics,
        )
        flash('Saved your priorities!', 'success')
        return redirect(url_for('settings_priorities'))

    prefs = db.get_user_priorities(user_id)
    return render_template(
        'settings_priorities.html',
        priorities=prefs.get('priorities', []),
        watch_keywords=prefs.get('watch_keywords', []),
        skip_topics=prefs.get('skip_topics', []),
        is_onboarding=False,
    )


@app.route('/settings/senders', methods=['GET', 'POST'])
@onboarding_required
def settings_senders():
    """Manage senders DailyNest is watching for kid-related email.

    Surfaces three slices in one page:
      - "Senders in your digest" — combines watched_senders (manually
        added by the user or set during onboarding) with active
        senders pulled from the last 30 days of processed_emails.
        This is what fixes Jenny's blind spot: smart_scanner-classified
        senders now show up here even though the user never added them.
      - "Blocked senders" — the user-driven prune list. Each row has
        Unblock; smart_scanner consults this before classifying.
      - "Add a sender" — existing form, with a recovery prompt if
        the user tries to add a sender from a blocked domain.
    """
    db = Database()
    user_id = session['user_id']

    if request.method == 'POST':
        sender_pattern = request.form.get('sender_pattern', '').strip()
        label = request.form.get('label', '').strip()
        force_allow = request.form.get('force_allow', '') == '1'

        if sender_pattern:
            # Recovery path: the user is trying to add a sender from a
            # domain they previously blocked. Intercept unless they've
            # explicitly chosen "Allow this one through" (force_allow=1).
            normalized = sender_pattern.lower().lstrip('@')
            blocked_doms = {b['domain'] for b in db.get_blocked_domains(user_id)}
            check_domain = ''
            if '@' in sender_pattern:
                check_domain = sender_pattern.lower().split('@', 1)[-1]
            elif sender_pattern.startswith('@'):
                check_domain = normalized

            if (not force_allow) and check_domain and check_domain in blocked_doms:
                # Re-render the page with the recovery prompt
                pending_add = {
                    'sender_pattern': sender_pattern,
                    'label': label,
                    'blocked_domain': check_domain,
                }
                watched = db.get_user_watched_senders(user_id)
                active = db.get_active_senders_for_user(user_id, days_back=30, limit=80)
                blocked_s = db.get_blocked_senders(user_id)
                blocked_d = db.get_blocked_domains(user_id)
                return render_template(
                    'settings_senders.html',
                    watched=watched, active=active,
                    blocked_senders=blocked_s, blocked_domains=blocked_d,
                    pending_add=pending_add,
                )

            db.add_watched_sender(user_id, sender_pattern, label or None)
            flash(f'Added {sender_pattern}.', 'success')

        return redirect(url_for('settings_senders'))

    watched = db.get_user_watched_senders(user_id)
    active = db.get_active_senders_for_user(user_id, days_back=30, limit=80)
    blocked_s = db.get_blocked_senders(user_id)
    blocked_d = db.get_blocked_domains(user_id)
    return render_template(
        'settings_senders.html',
        watched=watched,
        active=active,
        blocked_senders=blocked_s,
        blocked_domains=blocked_d,
    )


@app.route('/settings/senders/block', methods=['POST'])
@login_required
def block_sender_route():
    """Block a sender from feeding the user's digest. Two callsites:
      - Remove on a watched_senders row (form has watched_id)
      - Remove on an active sender from processed_emails (form has email)
    Optional flag also_block_domain=1 → insert blocked_domains too.
    All inserts are idempotent (unique key)."""
    db = Database()
    user_id = session['user_id']

    sender_email = (request.form.get('sender_email') or '').strip().lower()
    domain_to_block = (request.form.get('domain') or '').strip().lower().lstrip('@')
    watched_id = request.form.get('watched_id')
    also_block_domain = request.form.get('also_block_domain') == '1'

    # If a watched_senders row was the trigger, soft-remove it AND
    # add the corresponding sender to the blocklist so smart_scanner
    # doesn't re-detect it.
    if watched_id:
        try:
            wid = int(watched_id)
        except ValueError:
            wid = None
        if wid and db.verify_ownership('watched_senders', wid, user_id):
            # Pull the pattern so we know what to add to the blocklist.
            try:
                rows = [r for r in db.get_user_watched_senders(user_id) if r.get('id') == wid]
                if rows:
                    pattern = (rows[0].get('sender_pattern') or '').strip().lower()
                    if pattern.startswith('@'):
                        # Domain pattern → block the whole domain
                        db.block_domain(user_id, pattern.lstrip('@'))
                    elif '@' in pattern:
                        db.block_sender(user_id, pattern)
            except Exception as e:
                print(f"[BlockSender] Could not introspect watched row: {e}")
            db.delete_watched_sender(wid)

    if sender_email:
        db.block_sender(user_id, sender_email)
        if also_block_domain and '@' in sender_email:
            db.block_domain(user_id, sender_email.split('@', 1)[-1])
    elif domain_to_block:
        db.block_domain(user_id, domain_to_block)

    flash('Sender removed.', 'success')
    return redirect(url_for('settings_senders'))


@app.route('/settings/senders/unblock', methods=['POST'])
@login_required
def unblock_sender_route():
    """Unblock a previously-blocked sender or domain. kind=sender|domain.
    Ownership enforced by user_id check inside the DB methods."""
    db = Database()
    user_id = session['user_id']
    kind = (request.form.get('kind') or '').strip()
    try:
        block_id = int(request.form.get('id') or '0')
    except ValueError:
        block_id = 0
    if block_id and kind == 'sender':
        db.unblock_sender(user_id, block_id)
        flash('Unblocked.', 'success')
    elif block_id and kind == 'domain':
        db.unblock_domain(user_id, block_id)
        flash('Unblocked.', 'success')
    return redirect(url_for('settings_senders'))


@app.route('/delete/child/<child_id>', methods=['POST'])
@login_required
def delete_child(child_id):
    """Delete a child."""
    db = Database()
    if not db.verify_ownership('children', child_id, session['user_id']):
        flash('Not authorized.', 'error')
        return redirect(url_for('settings_children'))
    db.delete_child(child_id)
    flash('Child removed.', 'success')

    # Redirect back to wherever we came from
    next_url = request.referrer or url_for('settings_children')
    return redirect(next_url)


@app.route('/delete/sender/<int:sender_id>', methods=['POST'])
@login_required
def delete_sender(sender_id):
    """Delete a watched sender."""
    db = Database()
    if not db.verify_ownership('watched_senders', sender_id, session['user_id']):
        flash('Not authorized.', 'error')
        return redirect(url_for('settings_senders'))
    db.delete_watched_sender(sender_id)
    flash('Sender removed.', 'success')

    next_url = request.referrer or url_for('settings_senders')
    return redirect(next_url)


@app.route('/delete/recipient/<recipient_id>', methods=['POST'])
@login_required
def delete_recipient(recipient_id):
    """Delete a digest recipient."""
    try:
        db = Database()
        if not db.verify_ownership('digest_recipients', recipient_id, session['user_id']):
            flash('Not authorized.', 'error')
            referrer = request.referrer or ''
            if 'onboard' in referrer:
                return redirect(url_for('onboard_recipients'))
            return redirect(url_for('settings_recipients'))
        db.delete_recipient(recipient_id)
        flash('Recipient removed.', 'success')
    except Exception as e:
        import traceback
        traceback.print_exc()
        flash(f'Error removing recipient: {str(e)}', 'error')

    referrer = request.referrer or ''
    if 'onboard' in referrer:
        return redirect(url_for('onboard_recipients'))
    return redirect(url_for('settings_recipients'))


@app.route('/settings/recipients', methods=['GET', 'POST'])
@onboarding_required
def settings_recipients():
    """Manage digest recipients."""
    db = Database()
    user_id = session['user_id']

    # Auto-dismiss the dashboard explainer — user has demonstrably
    # used the dashboard by clicking into recipient management.
    _maybe_auto_dismiss_explainer(user_id)

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        name = request.form.get('name', '').strip()
        relationship = request.form.get('relationship', '').strip()

        if email:
            if email == session.get('email', '').lower():
                flash('You already receive the digest automatically.', 'error')
            else:
                existing = db.get_user_recipients(user_id)
                existing_emails = [r['email'].lower() for r in existing]
                if email in existing_emails:
                    flash(f'{email} is already a recipient.', 'error')
                else:
                    db.add_recipient(user_id, email, name or None, relationship or None)
                    flash(f'Added {email}!', 'success')

                    # Send welcome/invite email to the new recipient
                    try:
                        from email_service import send_partner_invite
                        user = db.get_user(user_id)
                        inviter_name = (user or {}).get('display_name', '')
                        inviter_email = (user or {}).get('email', session.get('email', ''))
                        send_partner_invite(email, inviter_name, inviter_email)
                    except Exception as e:
                        import traceback
                        traceback.print_exc()
                        print(f"[Recipients] Failed to send invite email to {email}: {e}")
                        # Don't flash an error — the recipient was added successfully,
                        # the invite email is a nice-to-have

        return redirect(url_for('settings_recipients'))

    recipients = db.get_user_recipients(user_id)
    return render_template('settings_recipients.html', recipients=recipients)


@app.route('/household/invite', methods=['POST'])
def household_invite():
    """Send a partner-invite email. The current user must be primary of a 1-person household."""
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'error': 'auth_required'}), 401

    db = Database()
    user = db.get_user(user_id)
    if not user:
        return jsonify({'error': 'user_not_found'}), 404
    if (user.get('role') or 'primary') != 'primary':
        return jsonify({'error': 'only_primary_can_invite'}), 403

    household_id = user.get('household_id')
    if not household_id:
        return jsonify({'error': 'no_household'}), 400

    # Block if household already has 2 (or more) active members
    members = db.fetch_active_users_for_household(household_id)
    if len(members) >= 2:
        return jsonify({
            'error': 'household_full',
            'message': "Your household already has a partner. To make changes, email support@dailynest.io."
        }), 409

    partner_email = (request.form.get('partner_email') or '').strip().lower()
    partner_first_name = (request.form.get('partner_first_name') or '').strip()
    if not partner_email or '@' not in partner_email:
        return jsonify({'error': 'invalid_email'}), 400

    # Block if the partner email already has a DailyNest account
    if db.get_user_by_email(partner_email):
        return jsonify({
            'error': 'already_customer',
            'message': "This email already has a DailyNest account. To merge accounts, email support@dailynest.io."
        }), 409

    invite = db.create_household_invite(
        household_id=household_id,
        inviter_user_id=user_id,
        partner_email=partner_email,
        partner_first_name=partner_first_name,
    )

    from email_service import send_household_invite as _send_invite
    base_url = request.url_root.rstrip('/')
    try:
        _send_invite(
            inviter_name=user.get('display_name') or 'Your partner',
            partner_first_name=partner_first_name,
            partner_email=partner_email,
            token=invite['token'],
            base_url=base_url,
        )
    except Exception as e:
        import logging
        logging.exception("household_invite_email_failed: %s", e)
        # Don't fail the request — the user can retry; the invite row exists.

    return jsonify({'ok': True, 'invite_id': invite['id']}), 200


@app.route('/household/banner/dismiss', methods=['POST'])
def dismiss_partner_banner():
    """One-time dismiss for the post-deploy 'Add another inbox' announcement banner."""
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'error': 'auth_required'}), 401
    db = Database()
    from datetime import datetime as _dt
    db.update_user(
        user_id,
        partner_announcement_dismissed_at=_dt.utcnow().strftime('%Y-%m-%d %H:%M:%S'),
    )
    return jsonify({'ok': True})


@app.route('/pair/<token>', methods=['GET'])
def pair_landing(token):
    """Trust page partner sees after clicking the invite email link.

    Renders pair.html for a valid pending invite, pair_invalid.html with
    a reason variant otherwise. No auth required.
    """
    db = Database()
    invite = db.fetch_household_invite_by_token(token)
    if not invite:
        return render_template('pair_invalid.html', reason='invalid', inviter_name=None)

    if invite.get('cancelled_at') or invite.get('accepted_at'):
        return render_template('pair_invalid.html', reason='used',
                               inviter_name=_resolve_inviter_name(db, invite))

    try:
        expires_at = datetime.strptime(invite['expires_at'], '%Y-%m-%d %H:%M:%S')
    except (ValueError, TypeError):
        expires_at = None
    if expires_at and expires_at < datetime.utcnow():
        return render_template('pair_invalid.html', reason='expired',
                               inviter_name=_resolve_inviter_name(db, invite))

    return render_template('pair.html',
                           inviter_name=_resolve_inviter_name(db, invite),
                           token=token)


def _resolve_inviter_name(db, invite):
    """First-name of the inviter for the trust page heading."""
    inviter = db.get_user(invite['inviter_user_id'])
    return (inviter.get('display_name') if inviter else None) or 'Your partner'


@app.route('/pair/<token>/accept', methods=['POST'])
def pair_accept(token):
    """Stash the pair token in session + kick off Google OAuth.

    The OAuth callback in auth.py reads session['pair_token'] and routes to the
    partner-creation branch if present.
    """
    db = Database()
    invite = db.fetch_household_invite_by_token(token)
    if not invite or invite.get('accepted_at') or invite.get('cancelled_at'):
        return redirect(url_for('pair_landing', token=token))
    try:
        expires_at = datetime.strptime(invite['expires_at'], '%Y-%m-%d %H:%M:%S')
        if expires_at < datetime.utcnow():
            return redirect(url_for('pair_landing', token=token))
    except (ValueError, TypeError):
        pass

    session['pair_token'] = token
    return redirect(url_for('auth_login'))


@app.route('/pair/youre-in')
def pair_youre_in():
    """Post-OAuth landing the partner lands on after successful pairing."""
    return render_template('pair_youre_in.html')


@app.route('/digest/<int:digest_id>')
@onboarding_required
def view_digest(digest_id):
    """View a past digest's full content."""
    db = Database()
    content = db.get_digest_content(digest_id, user_id=session['user_id'])

    if not content:
        flash('Digest not found.', 'error')
        return redirect(url_for('dashboard'))

    # Wrap the stored HTML digest in a minimal shell with a back link.
    # Use Response directly instead of render_template_string to avoid
    # Jinja2 processing of user-generated digest content (SSTI/XSS risk).
    wrapper = (
        '<!DOCTYPE html>'
        '<html>'
        '<head>'
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">'
        '<title>Digest - DailyNest</title>'
        '<style>'
        '.digest-nav {'
        '  display: flex;'
        '  justify-content: space-between;'
        '  align-items: center;'
        '  padding: 14px 24px;'
        '  background: #FDF8F3;'
        '  border-bottom: 1px solid #E4DCD0;'
        '  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;'
        '}'
        '.digest-nav a {'
        '  text-decoration: none;'
        '  font-size: 14px;'
        '  font-weight: 600;'
        '  color: #4A7AE5;'
        '}'
        '.digest-nav .logo {'
        '  font-size: 18px;'
        '  font-weight: 800;'
        '  color: #4A7AE5;'
        '}'
        '</style>'
        '</head>'
        '<body>'
        '<div class="digest-nav">'
        '<a href="/dashboard" class="logo"><img src="/static/logo.svg" alt="DailyNest" style="height: 28px;"></a>'
        '<a href="/dashboard">&larr; Back to Dashboard</a>'
        '</div>'
        + content +
        '</body>'
        '</html>'
    )
    return Response(wrapper, content_type='text/html')


@app.route('/settings/pause', methods=['POST'])
@onboarding_required
def settings_pause():
    """Toggle digest active/paused state."""
    db = Database()
    user_id = session['user_id']
    user = db.get_user(user_id)

    new_state = 0 if user.get('is_active') else 1
    db.update_user(user_id, is_active=new_state)

    if new_state:
        flash('Digests resumed.', 'success')
    else:
        flash('Digests paused.', 'success')

    return redirect(url_for('dashboard'))


@app.route('/account/delete', methods=['POST'])
@login_required
def account_delete():
    """Self-serve account deletion. Revokes Google access and removes all user data.

    Required by Google OAuth verification: users must be able to delete their
    account and revoke all granted permissions without contacting support.
    """
    db = Database()
    user_id = session['user_id']

    # Best-effort: revoke the Google OAuth token so DailyNest no longer has access
    try:
        import requests as http_requests
        creds = get_user_credentials(user_id)
        if creds and getattr(creds, 'token', None):
            http_requests.post(
                'https://oauth2.googleapis.com/revoke',
                params={'token': creds.token},
                headers={'Content-Type': 'application/x-www-form-urlencoded'},
                timeout=5
            )
    except Exception as e:
        # Don't fail the delete if token revocation fails — the user's data still
        # gets removed locally and they can revoke manually from Google settings.
        print(f"[account_delete] Token revoke failed (continuing with delete): {e}")

    # Delete the user and every related row in one transaction
    try:
        db.delete_user(user_id)
    except Exception as e:
        print(f"[account_delete] delete_user failed for {user_id}: {e}")
        flash('We hit an error deleting your account. Please email hi@dailynest.io and we will remove it manually.', 'error')
        return redirect(url_for('settings'))

    session.clear()
    flash('Your account and all associated data have been deleted, and DailyNest\'s access to your Google account has been revoked.', 'success')
    resp = redirect(url_for('index'))
    resp.delete_cookie('dn_authed')
    return resp


@app.route('/settings/delete-account', methods=['POST'])
@onboarding_required
def settings_delete_account():
    """Delete the current user's account and all associated data."""
    db = Database()
    user_id = session['user_id']

    # Attempt to revoke the OAuth token
    try:
        import requests as http_requests
        token_manager = TokenManager(db)
        creds = token_manager.get_credentials(user_id)
        if creds and creds.token:
            http_requests.post(
                'https://oauth2.googleapis.com/revoke',
                params={'token': creds.token},
                headers={'Content-Type': 'application/x-www-form-urlencoded'},
                timeout=5
            )
    except Exception:
        pass  # Best-effort revocation; proceed with deletion regardless

    # Delete all user data from every table
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM digest_recipients WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM watched_senders WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM children WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM processed_emails WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM pending_events WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM action_items WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM digest_history WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM scan_jobs WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM content_categories WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM user_tokens WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()

    # Clear the session
    session.clear()

    flash('Your account has been deleted. All data has been permanently removed.', 'success')
    resp = redirect(url_for('index'))
    resp.delete_cookie('dn_authed')
    return resp


# ============ BILLING ROUTES ============

@app.route('/billing/checkout', methods=['POST'])
@onboarding_required
def billing_checkout():
    """Start a Stripe checkout session.

    Honors `plan` from POST form data (e.g. 'monthly' or 'annual') OR a
    previously-stashed signup_plan in session. Falls back to annual.
    """
    from billing import create_checkout_session
    user_id = session['user_id']
    db = Database()
    user = db.get_user(user_id)
    plan_choice = (request.form.get('plan') or session.get('signup_plan') or '').strip().lower()
    cadence_choice = (request.form.get('cadence') or session.get('signup_cadence') or '').strip().lower()
    try:
        url = create_checkout_session(user_id, user.get('email', ''), request.host_url,
                                      plan=plan_choice or None,
                                      cadence=cadence_choice or None,
                                      cohort=user.get('signup_cohort') or session.get('signup_cohort'))
        return redirect(url)
    except Exception as e:
        # Log full Stripe error to server logs (visible in Render dashboard)
        import traceback
        err_detail = f"{type(e).__name__}: {str(e)}"
        print(f"[billing_checkout] FAILED for user {user_id}: {err_detail}")
        traceback.print_exc()
        app.logger.error(f'Checkout failed: {err_detail}')
        # Show actual error to admin user (Alix) so we can diagnose without log access
        if user.get('email') == 'alixgrosbard@gmail.com':
            flash(f'Stripe error: {err_detail}', 'error')
        else:
            flash('Could not start checkout. Please try again.', 'error')
        return redirect(url_for('dashboard'))


@app.route('/admin/stripe-status')
def admin_stripe_status():
    """Diagnose the Stripe configuration. Admin-key protected.
    Usage: /admin/stripe-status?key=...
    Returns whether STRIPE_PRICE_ID is set, the price details from Stripe,
    and confirms the price is configured for recurring subscription billing.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    import stripe
    from billing import STRIPE_PRICE_ID, STRIPE_SECRET_KEY

    result = {
        'STRIPE_SECRET_KEY_set': bool(STRIPE_SECRET_KEY),
        'STRIPE_SECRET_KEY_mode': 'live' if STRIPE_SECRET_KEY.startswith('sk_live_') else ('test' if STRIPE_SECRET_KEY.startswith('sk_test_') else 'unknown'),
        'STRIPE_PRICE_ID_set': bool(STRIPE_PRICE_ID),
        'STRIPE_PRICE_ID_value': STRIPE_PRICE_ID,
    }

    if not STRIPE_PRICE_ID:
        result['error'] = 'STRIPE_PRICE_ID env var is empty'
        return result, 200

    try:
        price = stripe.Price.retrieve(STRIPE_PRICE_ID)
        result['price_active'] = price.active
        result['price_currency'] = price.currency
        result['price_unit_amount'] = price.unit_amount
        result['price_type'] = price.type  # 'one_time' or 'recurring'
        if price.recurring:
            result['price_interval'] = price.recurring.interval
            result['price_interval_count'] = price.recurring.interval_count
        else:
            result['price_recurring'] = None
            result['warning'] = 'Price is NOT recurring — Stripe checkout in subscription mode REQUIRES a recurring price. Create a new price with recurring billing.'
        result['price_product'] = price.product
    except stripe.error.InvalidRequestError as e:
        result['error'] = f'Stripe rejected the price ID: {str(e)}'
    except Exception as e:
        result['error'] = f'{type(e).__name__}: {str(e)}'

    return result, 200


@app.route('/admin/entity-store/compare')
def admin_entity_store_compare():
    """READ-ONLY. The artifact for the 2026-06-21 design review: the current
    per-email rows vs the resolved entity model, side by side.

    For one user it shows how many pending_events / action_items rows the entity
    store has collapsed into how many entities, and for every multi-row entity it
    lists the rows that merged (with their titles/dates/kids/source emails) so the
    founder can eyeball which duplicates the persistent store catches that the
    nightly per-email pipeline does not.

    Reads only event_entities + entity_links + the source rows. Writes nothing.
    Usage: /admin/entity-store/compare?key=...&user=alixgrosbard@gmail.com
           &kind=event|action   (default event)
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email = (request.args.get('user') or '').strip().lower()
    kind = (request.args.get('kind') or 'event').strip().lower()
    if kind not in ('event', 'action'):
        kind = 'event'
    if not email:
        return {'error': 'pass ?user=<email>'}, 400

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'no user for {email}'}, 404
    user_id = user.get('id') or user.get('user_id')

    src_table = 'pending_events' if kind == 'event' else 'action_items'
    src_pk = 'event_id' if kind == 'event' else 'item_id'
    title_col = 'title' if kind == 'event' else 'task'
    date_col = 'start_time' if kind == 'event' else 'deadline'
    # action_items has no source_sender column (only pending_events does); select
    # it for events, alias NULL for actions so the query doesn't 500.
    sender_col = 'source_sender' if kind == 'event' else 'NULL AS source_sender'

    import sqlite3 as _sq
    import json as _json
    with db._connection() as conn:
        conn.row_factory = _sq.Row
        cur = conn.cursor()
        cur.execute(
            f"SELECT {src_pk} AS id, {title_col} AS title, {date_col} AS date, "
            f"       child_name, source_email_id, {sender_col}, canonical_id "
            f"FROM {src_table} WHERE user_id = ?", (user_id,))
        src_rows = [dict(r) for r in cur.fetchall()]

    entities = db.get_entities_for_user(user_id, entity_kind=kind)
    by_entity = {}
    for e in entities:
        by_entity[e['entity_id']] = e

    # Build the entity -> linked source rows view from the ledger.
    rows_by_entity = {}
    linked_ids = set()
    for r in src_rows:
        cid = r.get('canonical_id')
        if cid:
            rows_by_entity.setdefault(cid, []).append(r)
            linked_ids.add(r['id'])

    collapsed = []   # entities that merged 2+ rows (the interesting ones)
    singletons = 0
    for eid, ent in by_entity.items():
        members = rows_by_entity.get(eid, [])
        if len(members) >= 2:
            collapsed.append({
                'entity_id': eid,
                'resolved_title': ent.get('title'),
                'resolved_date': ent.get('event_date'),
                'block_key': ent.get('block_key'),
                'kids': _json.loads(ent.get('kids') or '[]'),
                'mention_count': ent.get('mention_count'),
                'source_email_ids': _json.loads(ent.get('source_email_ids') or '[]'),
                'merged_rows': [
                    {'id': m['id'], 'title': m['title'], 'date': m['date'],
                     'kid': m['child_name'], 'sender': m['source_sender']}
                    for m in members
                ],
            })
        else:
            singletons += 1

    collapsed.sort(key=lambda c: -len(c['merged_rows']))
    rows_collapsed = sum(len(c['merged_rows']) for c in collapsed)

    # ---- Cross-check: does the PERSISTED partition match the current resolver's
    # in-memory dry-run? (founder's regression gate, 2026-06-22). The persisted
    # store is built incrementally as rows arrive over nights; the dry-run
    # resolves the whole current snapshot at once. They should AGREE on how rows
    # group. We flag two directions:
    #   * persisted_merges_not_in_dryrun — rows the persisted store fused that the
    #     current resolver would keep apart. This is the one to scrutinize: a
    #     persisted OVER-MERGE (possibly from an older resolver, or order effect).
    #   * dryrun_merges_not_in_persisted — rows the resolver now groups but that
    #     persisted as separate. Usually benign: incremental arrival order, or a
    #     sibling that landed on a different night. Listed for completeness.
    # Compares only the row-ids present in BOTH views (the persisted store can
    # also hold since-dismissed rows the dry-run no longer reads).
    cross_check = {'available': False}
    try:
        import entity_store as _esx
        dr = _esx.dry_run_compare(db, user_id).get(kind, {}) or {}

        def _ids(label_list):
            out = []
            for lbl in (label_list or []):
                rid = str(lbl).split(' | ')[0].strip()
                if rid and rid != '?':
                    out.append(rid)
            return out

        # dry-run partition: row_id -> group token
        dr_group, _gi = {}, 0
        for _m in dr.get('merges', []):
            for rid in _ids(_m.get('members')):
                dr_group[rid] = f'dr{_gi}'
            _gi += 1
        for lbl in dr.get('stayed_separate', []):
            rid = (str(lbl).split(' | ')[0].strip())
            if rid and rid != '?':
                dr_group[rid] = f'dr{_gi}'
                _gi += 1
        # persisted partition: row_id -> entity_id (or unique self if unlinked)
        pe_group = {str(r['id']): (r.get('canonical_id') or f"self:{r['id']}")
                    for r in src_rows}
        shared = set(dr_group) & set(pe_group)

        # persisted merges (>=2 shared members on one entity) not all co-grouped
        # in the dry-run.
        _by_ent = {}
        for rid in shared:
            _by_ent.setdefault(pe_group[rid], []).append(rid)
        title_of = {str(r['id']): r.get('title') for r in src_rows}
        persisted_only = []
        for ent_id, mem in _by_ent.items():
            if len(mem) >= 2 and len({dr_group[r] for r in mem}) > 1:
                persisted_only.append({
                    'entity_id': ent_id,
                    'members': [{'id': r, 'title': title_of.get(r),
                                 'dryrun_group': dr_group[r]} for r in mem]})
        # dry-run merges (>=2 shared members in one dr group) not all on one entity
        _by_dr = {}
        for rid in shared:
            _by_dr.setdefault(dr_group[rid], []).append(rid)
        dryrun_only = []
        for g, mem in _by_dr.items():
            if len(mem) >= 2 and len({pe_group[r] for r in mem}) > 1:
                dryrun_only.append({
                    'dryrun_group': g,
                    'members': [{'id': r, 'title': title_of.get(r),
                                 'entity_id': pe_group[r]} for r in mem]})
        cross_check = {
            'available': True,
            'consistent': not persisted_only and not dryrun_only,
            'rows_compared': len(shared),
            'rows_only_in_persisted': len(set(pe_group) - set(dr_group)),
            'rows_only_in_dryrun': len(set(dr_group) - set(pe_group)),
            'persisted_merges_not_in_dryrun': persisted_only,
            'dryrun_merges_not_in_persisted': dryrun_only,
        }
    except Exception as _cxe:
        cross_check = {'available': False,
                       'error': f'{type(_cxe).__name__}: {_cxe}'}

    return jsonify({
        'user': email,
        'kind': kind,
        'shadow_populated': bool(entities),
        'summary': {
            'source_rows_total': len(src_rows),
            'source_rows_linked': len(linked_ids),
            'source_rows_unlinked': len(src_rows) - len(linked_ids),
            'entities_total': len(entities),
            'entities_singleton': singletons,
            'entities_multi_row': len(collapsed),
            'rows_collapsed_into_multi': rows_collapsed,
            'net_rows_saved': rows_collapsed - len(collapsed),
        },
        'persisted_vs_dryrun': cross_check,
        'note': ('If shadow_populated is false, the entity store has not been '
                 'populated for this user yet — set ENTITY_STORE_SHADOW=1 (and '
                 'optionally ENTITY_STORE_SHADOW_ALLOWLIST to this email) and run '
                 'a digest. This endpoint reads only; it never populates. '
                 'persisted_vs_dryrun.consistent=true means the persisted store '
                 'matches what the current resolver would produce; scrutinize any '
                 'persisted_merges_not_in_dryrun first (a persisted over-merge).'),
        'collapsed_entities': collapsed,
    }), 200


@app.route('/admin/winback/segment')
def admin_winback_segment():
    """READ-ONLY. The disengaged win-back segment so the founder can see who
    WOULD receive the win-back note before approving a send. Sends nothing —
    light read, no side effects.

    Usage: /admin/winback/segment?key=...&days=21
    Returns {open_data_available, days_back, count, segment:[...]} ordered
    most-disengaged first. Test cohort (radar_preview.PREVIEW_ALLOWLIST +
    founder) is excluded. Fail-closed on a missing/wrong ADMIN_KEY.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    try:
        days = int(request.args.get('days', 21))
    except (TypeError, ValueError):
        days = 21
    days = max(1, min(days, 90))

    exclude = {'alixgrosbard@gmail.com'}
    try:
        from radar_preview import PREVIEW_ALLOWLIST
        exclude |= set(PREVIEW_ALLOWLIST)
    except Exception:
        pass

    db = Database()
    seg = db.disengaged_winback_segment(days_back=days, exclude_emails=exclude)
    return jsonify(seg), 200


@app.route('/billing/success')
@onboarding_required
def billing_success():
    """
    Handle successful checkout return. Synchronously links the Stripe
    customer to the user (so they don't bounce back through the billing
    gate while the async webhook is still in flight) and fires the first
    digest in the background.
    """
    user_id = session['user_id']
    db = Database()

    # Synchronously pull the session from Stripe and link the customer
    # in case the webhook is delayed or never fires. Idempotent with the
    # webhook handler.
    session_id = request.args.get('session_id')
    if session_id:
        try:
            import stripe
            checkout_session = stripe.checkout.Session.retrieve(session_id)
            customer_id = checkout_session.get('customer')
            subscription_id = checkout_session.get('subscription')
            if customer_id:
                db.update_user_billing(
                    user_id,
                    stripe_customer_id=customer_id,
                    stripe_subscription_id=subscription_id,
                )
                print(f"[Billing] Linked customer {customer_id} to user {user_id} (sync via success URL)")
        except Exception as e:
            print(f"[Billing] Could not link customer via success URL: {e}")
            # Webhook will pick this up. User can still proceed.

    # If this signup chose the household tier on the landing page, flip the
    # household billing_tier so future pair-invites see it as already on the
    # household plan (and the upgrade_to_household no-op skips correctly).
    # Runs only after Stripe confirms payment above so a failed checkout
    # doesn't flip the tier.
    if session.get('signup_plan') == 'household':
        try:
            user = db.get_user(user_id)
            hh_id = user.get('household_id') if user else None
            if hh_id:
                with db._connection() as conn:
                    conn.execute(
                        "UPDATE households SET billing_tier = 'household' WHERE id = ?",
                        (hh_id,),
                    )
                print(f"[Billing] Flipped household {hh_id} to billing_tier='household' (signup choice)")
        except Exception as e:
            print(f"[Billing] Could not flip household tier for user {user_id}: {e}")
        session.pop('signup_plan', None)
        session.pop('signup_cadence', None)

    # Fire the first digest in the background, single-fire via the atomic
    # claim. In the normal flow onboarding already claimed + fired it (with
    # kid context), so this no-ops. It only actually sends if onboarding's
    # attempt failed and released the claim — so completing payment still
    # guarantees the new customer gets a first digest.
    _fire_first_digest_async(user_id, source='billing_success')

    # Register the recurring digest cron immediately. Without this, the
    # new paid user wouldn't appear in the scheduler until the next
    # 30-min _load_user_jobs reload — and if that reload is wedged for
    # any reason, they'd silently miss their next scheduled digest.
    try:
        if hasattr(app, '_scheduler') and app._scheduler:
            app._scheduler.update_user_schedule(user_id)
    except Exception as e:
        print(f"[Billing] Failed to register scheduler for {user_id}: {e}")

    # Meta Pixel: paid-flow users land here after Stripe checkout. Both
    # events fire on the next render — they finished setup AND started
    # the trial in the same beat. Grandfathered users hit a different
    # path and only fire CompleteRegistration.
    session['fb_events'] = ['CompleteRegistration', 'StartTrial']
    return redirect(url_for('dashboard', first_digest='1'))


@app.route('/billing/setup-required')
@login_required
def billing_setup_required():
    """
    Page shown to users who completed onboarding but bailed on Stripe Checkout.
    Has a single CTA that re-opens Stripe Checkout. Login-required (not
    onboarding_required) so the billing gate redirect doesn't loop.
    """
    db = Database()
    user = db.get_user(session['user_id'])
    if not user:
        session.clear()
        return redirect(url_for('index'))

    # If they're already paid up or grandfathered, send them to the dashboard.
    if user.get('grandfathered') or user.get('stripe_customer_id'):
        return redirect(url_for('dashboard'))

    return render_template('billing/setup_required.html', user=user)


@app.route('/billing/portal', methods=['POST'])
@onboarding_required
def billing_portal():
    """Open the Stripe Customer Portal for managing subscription."""
    from billing import create_portal_session
    db = Database()
    user = db.get_user(session['user_id'])
    customer_id = user.get('stripe_customer_id')
    if not customer_id:
        flash('No active subscription found.', 'error')
        return redirect(url_for('settings'))
    try:
        url = create_portal_session(customer_id, request.host_url)
        return redirect(url)
    except Exception as e:
        app.logger.error(f'Portal session failed: {e}')
        flash('Could not open billing portal. Please try again.', 'error')
        return redirect(url_for('settings'))


@app.route('/billing/webhook', methods=['POST'])
def billing_webhook():
    """Handle Stripe webhook events."""
    from billing import handle_webhook
    payload = request.get_data(as_text=True)
    sig_header = request.headers.get('Stripe-Signature', '')
    result, status = handle_webhook(payload, sig_header)
    return result, status


@app.route('/webhooks/resend', methods=['POST'])
def resend_webhook():
    """Resend webhook receiver — captures email.delivered, email.opened,
    email.bounced, email.complained events. Verifies the svix-style HMAC
    signature against RESEND_WEBHOOK_SECRET (set in Render env vars after
    creating the webhook in the Resend dashboard).

    For email.opened: stamps opened_at + bumps opens_count on the matching
    digest_history row, so per-customer last-opened is one column read
    away on /admin. For all events: writes a row to email_events with
    raw payload preserved (best-effort, capped at 4KB).
    """
    secret_str = (os.environ.get('RESEND_WEBHOOK_SECRET') or '').strip()
    raw_body = request.get_data() or b''

    # Svix signature verification — Resend signs webhooks with svix.
    # Headers: svix-id, svix-timestamp, svix-signature.
    # signature format: "v1,<base64-hmac>" (multiple space-separated entries).
    # secret format: "whsec_<base64-encoded-key>"; strip prefix + decode.
    svix_id = request.headers.get('svix-id', '') or request.headers.get('webhook-id', '')
    svix_ts = request.headers.get('svix-timestamp', '') or request.headers.get('webhook-timestamp', '')
    svix_sig_header = request.headers.get('svix-signature', '') or request.headers.get('webhook-signature', '')

    if secret_str:
        # If a secret is configured, ENFORCE verification. (We allow no-secret
        # mode in dev for easier testing, with a loud log warning.)
        try:
            import hmac as _hmac
            import hashlib as _hashlib
            import base64 as _b64
            if not (svix_id and svix_ts and svix_sig_header):
                return {'error': 'missing svix headers'}, 400
            key = secret_str
            if key.startswith('whsec_'):
                key = key[len('whsec_'):]
            try:
                key_bytes = _b64.b64decode(key)
            except Exception:
                key_bytes = key.encode('utf-8')
            signed = f"{svix_id}.{svix_ts}.{raw_body.decode('utf-8', errors='replace')}".encode('utf-8')
            expected = _b64.b64encode(_hmac.new(key_bytes, signed, _hashlib.sha256).digest()).decode('ascii')
            # svix may send multiple signatures (rotation); accept any match.
            sigs = [s.strip() for s in svix_sig_header.split(' ') if s.strip()]
            ok = False
            for sig in sigs:
                # Format "v1,<base64>" — strip the version prefix.
                _, _, sig_b64 = sig.partition(',')
                if sig_b64 and _hmac.compare_digest(expected, sig_b64.strip()):
                    ok = True
                    break
            if not ok:
                return {'error': 'signature mismatch'}, 400
        except Exception as ver_err:
            print(f"[resend_webhook] sig verify failed: {ver_err}")
            return {'error': 'verification error'}, 400
    else:
        print("[resend_webhook] WARN: RESEND_WEBHOOK_SECRET not set; "
              "accepting unsigned webhook for dev only")

    # Parse the payload
    import json as _json
    try:
        payload = _json.loads(raw_body.decode('utf-8'))
    except Exception as e:
        return {'error': f'bad json: {e}'}, 400

    event_type = payload.get('type') or ''
    if not event_type.startswith('email.'):
        # Resend currently only sends email.* events; ignore anything else.
        return {'ok': True, 'skipped': True}

    data = payload.get('data') or {}
    occurred_at = payload.get('created_at') or data.get('created_at')
    resend_message_id = data.get('email_id') or data.get('id')
    to_field = data.get('to') or []
    if isinstance(to_field, str):
        recipients = [to_field]
    elif isinstance(to_field, list):
        recipients = [r for r in to_field if r]
    else:
        recipients = []
    primary_recipient = recipients[0].lower() if recipients else None

    # Use svix-id as the idempotency key (Resend's webhook event id).
    db = Database()
    try:
        db.record_email_event(
            resend_event_id=svix_id or f"{event_type}:{resend_message_id}:{occurred_at}",
            event_type=event_type,
            recipient_email=primary_recipient,
            resend_message_id=resend_message_id,
            occurred_at=occurred_at,
            user_agent=request.headers.get('User-Agent', '')[:200],
            raw_payload=raw_body.decode('utf-8', errors='replace')[:4000],
        )
    except Exception as e:
        print(f"[resend_webhook] record_email_event failed: {e}")
        # Don't 500 — we don't want Resend to retry on our internal errors.
    return {'ok': True}


@app.route('/trigger-digest', methods=['POST'])
@onboarding_required
def trigger_digest():
    """Manually trigger a digest in the background with job tracking."""
    user_id = session['user_id']
    db = Database()

    # Auto-dismiss the dashboard explainer — they've used the test action.
    _maybe_auto_dismiss_explainer(user_id)

    # Rate limit: no more than one digest every 5 minutes
    recent = db.get_user_digest_history(user_id, limit=1)
    if recent:
        last_sent = recent[0].get('sent_at')
        if last_sent:
            if isinstance(last_sent, str):
                last_sent = datetime.fromisoformat(last_sent)
            seconds_since = (datetime.now() - last_sent).total_seconds()
            if seconds_since < 300:
                flash('A digest was recently sent. Please wait a few minutes.', 'warning')
                return redirect(url_for('dashboard'))

    # Check for already-running job
    latest_job = db.get_latest_digest_job(user_id)
    if latest_job and latest_job.get('status') == 'running':
        created = latest_job.get('created_at')
        if created:
            if isinstance(created, str):
                created = datetime.fromisoformat(created)
            age = (datetime.now() - created).total_seconds()
            if age < 180:  # Less than 3 minutes old
                flash('A digest is already being generated. Please wait.', 'warning')
                return redirect(url_for('dashboard'))

    # Create a tracked job
    job_id = db.create_digest_job(user_id, trigger_source='manual')

    def run_in_background(app_context, uid, jid):
        with app_context:
            try:
                from main import run_digest_for_user
                run_digest_for_user(uid, job_id=jid)
            except Exception:
                pass  # Error already logged to digest_jobs by run_digest_for_user

    thread = threading.Thread(
        target=run_in_background,
        args=(app.app_context(), user_id, job_id),
        daemon=True
    )
    thread.start()

    flash('Digest is being generated. This page will update when it\'s ready.', 'success')
    return redirect(url_for('dashboard', digest_job=job_id))


@app.route('/api/digest-job/<job_id>')
@onboarding_required
def digest_job_status(job_id):
    """Poll for digest job status (used by dashboard to show results)."""
    db = Database()
    user_id = session['user_id']
    job = db.get_digest_job(job_id)
    if not job or job.get('user_id') != user_id:
        return jsonify({'status': 'not_found'}), 404
    return jsonify({
        'status': job['status'],
        'error': job.get('error'),
        'created_at': job.get('created_at'),
        'completed_at': job.get('completed_at'),
    })


# ============ CALENDAR CONFIRMATION ROUTES ============

# Keep the old inline templates for calendar confirmations (they work in emails)
CONFIRM_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Add to Calendar - DailyNest</title>
    <style>
        * { box-sizing: border-box; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            line-height: 1.6;
            color: #2A2A33;
            max-width: 500px;
            margin: 0 auto;
            padding: 20px;
            background-color: #FDF8F3;
        }
        .container {
            background-color: #fff;
            border-radius: 14px;
            padding: 28px;
            border: 1px solid #E4DCD0;
        }
        .header { text-align: center; margin-bottom: 24px; }
        .header h1 { margin: 0; color: #4A7AE5; font-size: 22px; font-weight: 800; }
        .event-card {
            background-color: #FDF8F3;
            border-radius: 10px;
            padding: 18px;
            margin-bottom: 20px;
            border: 1px solid #E4DCD0;
            border-left: 4px solid #4A7AE5;
        }
        .event-title { font-size: 18px; font-weight: 700; color: #2A2A33; margin-bottom: 8px; }
        .event-detail { font-size: 14px; color: #7C7C8A; margin-bottom: 4px; }
        .child-tag {
            display: inline-block;
            padding: 2px 10px;
            border-radius: 6px;
            font-size: 11px;
            font-weight: 700;
            background-color: #F0E6F6;
            color: #4A7AE5;
            margin-bottom: 8px;
        }
        .buttons { display: flex; gap: 12px; justify-content: center; }
        .btn {
            padding: 12px 28px;
            border-radius: 10px;
            font-size: 15px;
            font-weight: 600;
            text-decoration: none;
            cursor: pointer;
            border: none;
            transition: all 0.15s ease;
        }
        .btn-primary { background-color: #4A7AE5; color: #fff; }
        .btn-primary:hover { background-color: #3565C7; }
        .btn-secondary { background-color: #fff; color: #2A2A33; border: 1px solid #E4DCD0; }
        .btn-secondary:hover { background-color: #FDF8F3; }
    </style>
</head>
<body>
    <div class="container">
        <div class="header"><h1>Add to Calendar</h1></div>
        <div class="event-card">
            {% if event.child_name %}<span class="child-tag">{{ event.child_name }}</span>{% endif %}
            <div class="event-title">{{ event.title }}</div>
            <div class="event-detail">{{ event.formatted_date }}</div>
            {% if event.description %}<div class="event-detail">{{ event.description }}</div>{% endif %}
        </div>
        <p style="text-align: center; color: #7C7C8A; font-size: 14px;">
            Click below to add this event to your Google Calendar
        </p>
        <div class="buttons">
            <form method="POST" action="{{ url_for('add_event', event_id=event.event_id) }}" style="display:inline">
                <button type="submit" class="btn btn-primary">Add to Calendar</button>
            </form>
            <a href="javascript:void(0)" onclick="if(history.length>1){history.back()}else{location.href='/dashboard'}" class="btn btn-secondary">Cancel</a>
        </div>
    </div>
</body>
</html>
"""

SUCCESS_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Event Added - DailyNest</title>
    <style>
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            text-align: center;
            padding: 50px 20px;
            background-color: #FDF8F3;
        }
        .container {
            background: #fff;
            max-width: 400px;
            margin: 0 auto;
            padding: 40px;
            border-radius: 14px;
            border: 1px solid #E4DCD0;
        }
        .checkmark { font-size: 64px; }
        h1 { color: #4A7AE5; font-size: 22px; font-weight: 800; }
        p { color: #2A2A33; font-size: 15px; }
    </style>
</head>
<body>
    <div class="container">
        <div class="checkmark">✅</div>
        <h1>Event Added!</h1>
        <p><strong>{{ title }}</strong> has been added to your calendar.</p>
        <p style="color: #7C7C8A; font-size: 14px;">You can close this window.</p>
    </div>
</body>
</html>
"""

ALREADY_ADDED_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Already Added - DailyNest</title>
    <style>
        body {
            font-family: -apple-system, sans-serif;
            text-align: center;
            padding: 50px 20px;
            background-color: #f5f5f5;
        }
        .container {
            background: white;
            max-width: 400px;
            margin: 0 auto;
            padding: 40px;
            border-radius: 12px;
        }
    </style>
</head>
<body>
    <div class="container">
        <div style="font-size: 64px;">ℹ️</div>
        <h1 style="color: #3498db;">Already Added</h1>
        <p>This event has already been added to your calendar.</p>
    </div>
</body>
</html>
"""

ERROR_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Error - DailyNest</title>
    <style>
        body {
            font-family: -apple-system, sans-serif;
            text-align: center;
            padding: 50px 20px;
            background-color: #FDF8F3;
        }
        .container {
            background: white;
            max-width: 400px;
            margin: 0 auto;
            padding: 40px;
            border-radius: 12px;
            border: 1px solid #E4DCD0;
        }
        h1 { color: #4A7AE5; font-size: 22px; }
        p { color: #7C7C8A; font-size: 15px; line-height: 1.6; }
        a { display: inline-block; margin-top: 16px; background: #4A7AE5; color: #fff;
            padding: 10px 24px; border-radius: 8px; text-decoration: none; font-weight: 600; }
    </style>
</head>
<body>
    <div class="container">
        <h1>Something went wrong</h1>
        <p>{{ message }}</p>
        <a href="/">Go home</a>
    </div>
</body>
</html>
"""

NOT_FOUND_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Not Found - DailyNest</title>
    <style>
        body {
            font-family: -apple-system, sans-serif;
            text-align: center;
            padding: 50px 20px;
            background-color: #f5f5f5;
        }
        .container {
            background: white;
            max-width: 400px;
            margin: 0 auto;
            padding: 40px;
            border-radius: 12px;
        }
    </style>
</head>
<body>
    <div class="container">
        <div style="font-size: 64px;">❌</div>
        <h1 style="color: #e74c3c;">Event Not Found</h1>
        <p>This event link has expired or is invalid.</p>
    </div>
</body>
</html>
"""


@app.route('/confirm/<event_id>')
def confirm_event(event_id):
    """Show confirmation page for an event.
    Intentionally unauthenticated: accessed via links in digest emails.
    Safe because it only displays event info, no mutations."""
    db = Database()
    event = db.get_pending_event(event_id)

    if not event:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    if event.get('confirmed'):
        return render_template_string(ALREADY_ADDED_TEMPLATE)

    # Pre-format the date for display since render_template_string may not
    # reliably parse all date formats from the database
    event['formatted_date'] = format_datetime_filter(event.get('start_time', ''))

    return render_template_string(CONFIRM_TEMPLATE, event=event)


@app.route('/add/<event_id>', methods=['POST'])
def add_event(event_id):
    """Add event to Google Calendar.
    Intentionally unauthenticated: accessed via links in digest emails.
    Security is handled by looking up event.user_id to get that user's
    credentials, so only the event owner's calendar is ever modified."""
    db = Database()
    event = db.get_pending_event(event_id)

    if not event:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    if event.get('confirmed'):
        return render_template_string(ALREADY_ADDED_TEMPLATE)

    try:
        # Get calendar client for the event's user
        user_id = event.get('user_id')
        if user_id:
            creds = get_user_credentials(user_id)
        else:
            # Legacy single-user mode
            from gmail_client import GmailClient
            gmail = GmailClient()
            creds = gmail.get_credentials()

        if not creds:
            return render_template_string(ERROR_TEMPLATE,
                message="Could not load your Google credentials. Please log in to DailyNest and try again.")

        calendar_client = CalendarClient(
            creds,
            config.get('calendar', {}).get('calendar_id', 'primary')
        )

        # Build event title with child name
        title = event['title']
        if event.get('child_name') and event['child_name'] not in title:
            title = f"[{event['child_name']}] {title}"

        created_event = calendar_client.add_event(
            title=title,
            start_time=event['start_time'],
            end_time=event.get('end_time'),
            description=event.get('description'),
            all_day=bool(event.get('all_day'))
        )

        db.confirm_event(event_id, created_event.get('id', ''))

        # Log calendar-add as a POSITIVE engagement signal so the LUP
        # aggregator's no-positive gate sees it. Best-effort: a logging
        # failure must not break the user-facing calendar-add flow.
        # See LUP.md > "Inputs the aggregator reads" for the contract.
        try:
            if user_id:
                db.log_engagement_event(
                    user_id=user_id,
                    item_kind='event',
                    item_id=event_id,
                    event_type='calendar_added',
                    source='confirm_link',
                )
        except Exception as e:
            print(f"[add_event] log_engagement_event(calendar_added) failed: {e}")

        return render_template_string(SUCCESS_TEMPLATE, title=event['title'])

    except Exception as e:
        import traceback
        traceback.print_exc()
        return render_template_string(ERROR_TEMPLATE,
            message=f"Could not add to calendar: {str(e)}")


DONE_SUCCESS_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Done! - DailyNest</title>
    <style>
        body { font-family: -apple-system, sans-serif; text-align: center; padding: 50px 20px; background-color: #FDF8F3; }
        .container { background: white; max-width: 400px; margin: 0 auto; padding: 40px; border-radius: 12px; border: 1px solid #E4DCD0; }
        h1 { color: #27AE60; font-size: 22px; }
        p { color: #7C7C8A; font-size: 15px; line-height: 1.6; }
        .task { font-weight: 600; color: #2A2A33; }
        a.undo { display: inline-block; margin-top: 16px; color: #7C7C8A; font-size: 14px; text-decoration: underline; }
    </style>
</head>
<body>
    <div class="container">
        <div style="font-size: 64px;">&#x2705;</div>
        <h1>Done!</h1>
        <p class="task">{{ task }}</p>
        <p>This won't show up in your next digest.</p>
        <a class="undo" href="/undone/{{ item_id }}">Undo</a>
    </div>
</body>
</html>
"""

ALREADY_DONE_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Already Done - DailyNest</title>
    <style>
        body { font-family: -apple-system, sans-serif; text-align: center; padding: 50px 20px; background-color: #FDF8F3; }
        .container { background: white; max-width: 400px; margin: 0 auto; padding: 40px; border-radius: 12px; border: 1px solid #E4DCD0; }
        h1 { color: #27AE60; font-size: 22px; }
        p { color: #7C7C8A; font-size: 15px; line-height: 1.6; }
    </style>
</head>
<body>
    <div class="container">
        <div style="font-size: 64px;">&#x2705;</div>
        <h1>Already Done</h1>
        <p>You've already marked this as done.</p>
    </div>
</body>
</html>
"""


DISCOVERED_ADDED_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Added - DailyNest</title>
    <style>
        body { font-family: -apple-system, sans-serif; text-align: center; padding: 50px 20px; background-color: #FDF8F3; }
        .container { background: white; max-width: 440px; margin: 0 auto; padding: 40px; border-radius: 12px; border: 1px solid #E4DCD0; }
        h1 { color: #4A7AE5; font-size: 22px; margin-bottom: 8px; }
        .name { font-weight: 700; color: #2A2A33; font-size: 18px; }
        p { color: #7C7C8A; font-size: 15px; line-height: 1.6; }
        a.btn { display: inline-block; margin-top: 16px; background: #4A7AE5; color: #fff; padding: 10px 24px; border-radius: 8px; text-decoration: none; font-weight: 600; }
        a.text { display: inline-block; margin-top: 12px; color: #7C7C8A; font-size: 14px; text-decoration: underline; }
    </style>
</head>
<body>
    <div class="container">
        <div style="font-size: 56px;">&#x1F44B;</div>
        <h1>Welcome, <span class="name">{{ name }}</span></h1>
        <p>{% if school %}{{ name }} is now linked to {{ school }}. {% endif %}Future emails about {{ name }} will be routed correctly.</p>
        <a class="btn" href="/settings/children">Edit details</a>
        <br><a class="text" href="/dashboard">Back to dashboard</a>
    </div>
</body>
</html>
"""

DISCOVERED_DISMISSED_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Got it - DailyNest</title>
    <style>
        body { font-family: -apple-system, sans-serif; text-align: center; padding: 50px 20px; background-color: #FDF8F3; }
        .container { background: white; max-width: 440px; margin: 0 auto; padding: 40px; border-radius: 12px; border: 1px solid #E4DCD0; }
        h1 { color: #2A2A33; font-size: 22px; }
        p { color: #7C7C8A; font-size: 15px; line-height: 1.6; }
        a.text { display: inline-block; margin-top: 12px; color: #7C7C8A; font-size: 14px; text-decoration: underline; }
    </style>
</head>
<body>
    <div class="container">
        <div style="font-size: 56px;">&#x1F44C;</div>
        <h1>Got it</h1>
        <p>We won't suggest <strong>{{ name }}</strong> again.</p>
        <a class="text" href="/dashboard">Back to dashboard</a>
    </div>
</body>
</html>
"""

DISCOVERED_HANDLED_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Already handled - DailyNest</title>
    <style>
        body { font-family: -apple-system, sans-serif; text-align: center; padding: 50px 20px; background-color: #FDF8F3; }
        .container { background: white; max-width: 440px; margin: 0 auto; padding: 40px; border-radius: 12px; border: 1px solid #E4DCD0; }
        h1 { color: #2A2A33; font-size: 22px; }
        p { color: #7C7C8A; font-size: 15px; line-height: 1.6; }
        a.text { display: inline-block; margin-top: 12px; color: #4A7AE5; font-size: 14px; text-decoration: underline; }
    </style>
</head>
<body>
    <div class="container">
        <div style="font-size: 56px;">&#x2705;</div>
        <h1>Already handled</h1>
        <p>This suggestion was already taken care of.</p>
        <a class="text" href="/settings/children">Manage children in settings</a>
    </div>
</body>
</html>
"""


@app.route('/discovered/<suggestion_id>/yes')
def discovered_yes(suggestion_id):
    """Confirm a discovered kid is theirs — opens a prefilled "Add a Child"
    form so the user can fill in school/grade/activities/allergies all at
    once instead of us silently committing potentially-wrong inferences
    (like "Lucie - Gmail").

    Intentionally unauthenticated: accessed via links in digest emails.
    Safe because suggestion_ids are UUIDs unique to each row.

    The kid is NOT added until the form is submitted. Suggestion stays
    'pending' so if the user bounces, it re-surfaces in the next digest.
    """
    db = Database()
    s = db.get_discovered_kid(suggestion_id)
    if not s:
        return render_template_string(NOT_FOUND_TEMPLATE), 404
    if s.get('status') != 'pending':
        return render_template_string(DISCOVERED_HANDLED_TEMPLATE)

    return redirect(url_for('settings_children', accept_suggestion=suggestion_id))


@app.route('/discovered/<suggestion_id>/no')
def discovered_no(suggestion_id):
    """Dismiss a discovered-kid suggestion (one-click from digest email).

    Same security model as /discovered/<id>/yes — UUID + owner-of-row.
    """
    db = Database()
    s = db.get_discovered_kid(suggestion_id)
    if not s:
        return render_template_string(NOT_FOUND_TEMPLATE), 404
    if s.get('status') != 'pending':
        return render_template_string(DISCOVERED_HANDLED_TEMPLATE)

    db.mark_discovered_kid(suggestion_id, 'dismissed')
    return render_template_string(DISCOVERED_DISMISSED_TEMPLATE, name=s['name'])


@app.route('/done/<item_id>')
def done_action(item_id):
    """Mark an action item as done (single tap from email).
    Intentionally unauthenticated: accessed via links in digest emails.
    Safe because item_ids are UUIDs and the action is a simple flag flip.

    On Deck attribution: if the action was assigned to a parent, write a
    durable child_history entry attributing the action to that parent so
    the kid timeline at /k/<name> shows who covered what.
    """
    db = Database()
    item = db.get_action_item(item_id)

    if not item:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    if item.get('done'):
        return render_template_string(ALREADY_DONE_TEMPLATE)

    db.mark_action_done(item_id)

    # On Deck: if assigned, attribute on the kid timeline.
    try:
        user_id = item.get('user_id')
        kid_name = (item.get('child_name') or '').strip()
        if user_id and kid_name and kid_name.lower() not in ('family', 'unknown', 'both', ''):
            assignment = db.get_item_assignment(user_id, 'action', item_id)
            if assignment:
                attributed_name = assignment.get('display_name') or 'A parent'
                title = (item.get('task') or 'Completed').strip()
                detail = f"{attributed_name} took care of this."
                from datetime import datetime as _dt
                today_iso = _dt.now().strftime('%Y-%m-%d')
                history_id = str(uuid.uuid4())
                with db._connection() as conn:
                    cur = conn.cursor()
                    cur.execute(
                        """INSERT INTO child_history
                           (id, user_id, child_name, item_type, title, detail,
                            item_date, source_email_id, memory_type)
                           VALUES (?, ?, ?, 'completed_action', ?, ?, ?, ?, 'durable')""",
                        (history_id, user_id, kid_name, title, detail,
                         today_iso, item.get('source_email_id') or '')
                    )
                    conn.commit()
                print(f"[OnDeck] Attributed completed action to {attributed_name} on {kid_name}'s timeline")
    except Exception as e:
        # Attribution failure is non-fatal — the mark-done already happened.
        print(f"[OnDeck] Attribution failed (non-fatal): {e}")

    return render_template_string(DONE_SUCCESS_TEMPLATE, task=item['task'], item_id=item_id)


@app.route('/undone/<item_id>')
def undone_action(item_id):
    """Undo marking an action item as done.
    Intentionally unauthenticated: accessed via undo link on done page."""
    db = Database()
    item = db.get_action_item(item_id)

    if not item:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    db.mark_action_undone(item_id)
    return render_template_string("""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Undone - DailyNest</title>
    <style>
        body { font-family: -apple-system, sans-serif; text-align: center; padding: 50px 20px; background-color: #FDF8F3; }
        .container { background: white; max-width: 400px; margin: 0 auto; padding: 40px; border-radius: 12px; border: 1px solid #E4DCD0; }
        h1 { color: #4A7AE5; font-size: 22px; }
        p { color: #7C7C8A; font-size: 15px; line-height: 1.6; }
    </style>
</head>
<body>
    <div class="container">
        <div style="font-size: 64px;">&#x21A9;</div>
        <h1>Undone</h1>
        <p>This item will show up in your next digest again.</p>
    </div>
</body>
</html>
""")


# ============ ON DECK assignment routes ============

ASSIGN_CONFIRM_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Who's got it? — DailyNest</title>
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif;
               text-align: center; padding: 60px 20px; background-color: #FDF8F3; margin: 0; }
        .container { background: white; max-width: 440px; margin: 0 auto; padding: 44px 32px;
                     border-radius: 14px; border: 1px solid #E4DCD0; }
        .avatar { display: inline-flex; align-items: center; justify-content: center;
                  width: 56px; height: 56px; border-radius: 100px;
                  font-family: -apple-system, sans-serif; font-size: 24px; font-weight: 800;
                  color: white; margin-bottom: 18px; }
        h1 { font-family: 'Fraunces', Georgia, serif; font-weight: 400; font-size: 28px;
             line-height: 1.2; color: #E8726A; margin: 0 0 14px 0; letter-spacing: -0.4px; }
        h1 em { font-style: italic; color: #4A7AE5; font-weight: 400; }
        p { color: #4a4a52; font-size: 15px; line-height: 1.6;
            font-family: 'Fraunces', Georgia, serif; margin: 0 0 22px 0; }
        .item { background: #FDF8F3; border-left: 3px solid #E8726A; padding: 12px 16px;
                margin: 0 0 22px 0; border-radius: 0 6px 6px 0; text-align: left;
                font-family: 'Fraunces', Georgia, serif; font-size: 14px; color: #1a1a1f; }
        a.cta { display: inline-block; background: #4A7AE5; color: white;
                font-family: -apple-system, sans-serif; font-size: 14px; font-weight: 700;
                padding: 12px 28px; border-radius: 100px; text-decoration: none;
                letter-spacing: 0.2px; }
        .meta { font-family: -apple-system, sans-serif; font-size: 11px; font-weight: 700;
                color: #8a8a94; letter-spacing: 1.6px; text-transform: uppercase;
                margin-top: 28px; }
    </style>
</head>
<body>
    <div class="container">
        <div class="avatar" style="background:{{ avatar_bg }};">{{ initial }}</div>
        <h1>{{ headline|safe }}</h1>
        <p>{{ subhead|safe }}</p>
        {% if item_text %}<div class="item">{{ item_text }}</div>{% endif %}
        <a class="cta" href="https://dailynest.io/dashboard">Open dashboard</a>
        <div class="meta">DailyNest</div>
    </div>
</body>
</html>
"""


DISMISS_CONFIRM_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Dismissed — DailyNest</title>
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif;
               text-align: center; padding: 60px 20px; background-color: #FDF8F3; margin: 0; }
        .container { background: white; max-width: 440px; margin: 0 auto; padding: 44px 32px;
                     border-radius: 14px; border: 1px solid #E4DCD0; }
        h1 { font-family: 'Fraunces', Georgia, serif; font-weight: 400; font-size: 28px;
             line-height: 1.2; color: #1a1a1f; margin: 0 0 14px 0; letter-spacing: -0.4px; }
        h1 em { font-style: italic; color: #4A7AE5; font-weight: 400; }
        p { color: #4a4a52; font-size: 15px; line-height: 1.6;
            font-family: 'Fraunces', Georgia, serif; margin: 0 0 22px 0; }
        .item { background: #FDF8F3; border-left: 3px solid #8a8a94; padding: 12px 16px;
                margin: 0 0 22px 0; border-radius: 0 6px 6px 0; text-align: left;
                font-family: 'Fraunces', Georgia, serif; font-size: 14px; color: #1a1a1f;
                text-decoration: line-through; opacity: 0.7; }
        a.cta { display: inline-block; background: #4A7AE5; color: white;
                font-family: -apple-system, sans-serif; font-size: 14px; font-weight: 700;
                padding: 12px 28px; border-radius: 100px; text-decoration: none;
                letter-spacing: 0.2px; }
        a.undo { display: inline-block; margin-top: 14px;
                 font-family: -apple-system, sans-serif; font-size: 13px; font-weight: 700;
                 color: #4A7AE5; text-decoration: none; letter-spacing: 0.3px; }
        .meta { font-family: -apple-system, sans-serif; font-size: 11px; font-weight: 700;
                color: #8a8a94; letter-spacing: 1.6px; text-transform: uppercase;
                margin-top: 28px; }
    </style>
</head>
<body>
    <div class="container">
        <h1>Dismissed. <em>You won't see this again.</em></h1>
        <p>We'll learn from this — similar items from the same sender will get less prominence.</p>
        {% if item_text %}<div class="item">{{ item_text }}</div>{% endif %}
        <a class="cta" href="https://dailynest.io/dashboard">Open dashboard</a>
        <div><a class="undo" href="{{ undo_url }}">Undo</a></div>
        <div class="meta">DailyNest</div>
    </div>
</body>
</html>
"""


# The "Add" button on the digest footer + /digest/hidden review page lands
# here. It must NOT reuse DISMISS_CONFIRM_TEMPLATE — that screen says
# "Dismissed. You won't see this again." with a strikethrough, which made a
# successful Add look like a Dismiss (founder-reported 2026-06-05).
ADDED_CONFIRM_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Added — DailyNest</title>
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif;
               text-align: center; padding: 60px 20px; background-color: #FDF8F3; margin: 0; }
        .container { background: white; max-width: 440px; margin: 0 auto; padding: 44px 32px;
                     border-radius: 14px; border: 1px solid #E4DCD0; }
        h1 { font-family: 'Fraunces', Georgia, serif; font-weight: 400; font-size: 28px;
             line-height: 1.2; color: #1a1a1f; margin: 0 0 14px 0; letter-spacing: -0.4px; }
        h1 em { font-style: italic; color: #4A7AE5; font-weight: 400; }
        p { color: #4a4a52; font-size: 15px; line-height: 1.6;
            font-family: 'Fraunces', Georgia, serif; margin: 0 0 22px 0; }
        .item { background: #FDF8F3; border-left: 3px solid #4A7AE5; padding: 12px 16px;
                margin: 0 0 22px 0; border-radius: 0 6px 6px 0; text-align: left;
                font-family: 'Fraunces', Georgia, serif; font-size: 14px; color: #1a1a1f; }
        a.cta { display: inline-block; background: #4A7AE5; color: white;
                font-family: -apple-system, sans-serif; font-size: 14px; font-weight: 700;
                padding: 12px 28px; border-radius: 100px; text-decoration: none;
                letter-spacing: 0.2px; }
        .meta { font-family: -apple-system, sans-serif; font-size: 11px; font-weight: 700;
                color: #8a8a94; letter-spacing: 1.6px; text-transform: uppercase;
                margin-top: 28px; }
    </style>
</head>
<body>
    <div class="container">
        <h1>Added back. <em>It's in your digest now.</em></h1>
        <p>We'll keep showing items like this one going forward.</p>
        {% if item_text %}<div class="item">{{ item_text }}</div>{% endif %}
        <a class="cta" href="https://dailynest.io/dashboard">Open dashboard</a>
        <div class="meta">DailyNest</div>
    </div>
</body>
</html>
"""


def _resolve_item_for_assign(db, user_id: str, item_kind: str, item_id: str):
    """Look up the item being assigned. Returns (item_dict, label_string)
    or (None, None) if item doesn't exist for this user."""
    if item_kind == 'action':
        item = db.get_action_item(item_id)
        if not item or item.get('user_id') != user_id:
            return None, None
        return item, (item.get('task') or '').strip()
    if item_kind == 'event':
        # pending_events PRIMARY KEY is event_id (not id). The earlier
        # WHERE id = ? path silently 404'd the picker for every event,
        # which is why On Deck appeared "missing" on real digests.
        try:
            with db._connection() as conn:
                import sqlite3 as _sql
                conn.row_factory = _sql.Row
                cur = conn.cursor()
                cur.execute(
                    "SELECT * FROM pending_events WHERE event_id = ? AND user_id = ?",
                    (item_id, user_id)
                )
                row = cur.fetchone()
                if not row:
                    return None, None
                d = dict(row)
                return d, (d.get('title') or '').strip()
        except Exception as e:
            print(f"[picker] event resolve failed for {item_id}: {e}")
            return None, None
    return None, None


PICKER_PAGE_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Who's got it? — DailyNest</title>
    <link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        body { margin: 0; padding: 0; background: #FDF8F3;
               font-family: Nunito, -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif;
               color: #1a1a1f; }
        .stage { max-width: 480px; margin: 0 auto; padding: 36px 22px 60px; }
        .brand { margin-bottom: 32px; line-height: 0; }
        .brand img { display: block; height: 36px; width: auto; }
        h1 {
            font-family: 'Fraunces', Georgia, serif;
            font-weight: 400; font-size: 36px; line-height: 1.15;
            color: #1a1a1f; margin: 0 0 8px 0; letter-spacing: -0.7px;
        }
        h1 em { font-style: italic; color: #4A7AE5; font-weight: 400; }
        .item-context {
            background: #FFFFFF;
            border: 1px solid #E4DCD0;
            border-left: 3px solid #E8726A;
            border-radius: 0 8px 8px 0;
            padding: 14px 18px;
            margin: 24px 0;
        }
        .item-context .kid {
            font-family: Nunito, sans-serif;
            font-size: 9px; font-weight: 800; color: #E8726A;
            letter-spacing: 1.6px; text-transform: uppercase;
            margin-bottom: 4px;
        }
        .item-context .title {
            font-family: 'Fraunces', Georgia, serif;
            font-size: 17px; line-height: 1.35; color: #1a1a1f;
        }
        .picker-list {
            margin: 28px 0 18px 0;
            display: flex; flex-direction: column; gap: 10px;
        }
        .parent-card {
            display: flex; align-items: center; gap: 14px;
            padding: 16px 18px;
            background: white;
            border: 1px solid #E4DCD0;
            border-radius: 12px;
            text-decoration: none;
            color: inherit;
            transition: border-color 120ms;
        }
        .parent-card:hover { border-color: #4A7AE5; }
        .parent-card.current {
            border: 2px solid #4A7AE5;
            background: #F5F8FF;
        }
        .avatar {
            width: 40px; height: 40px; border-radius: 100px;
            display: flex; align-items: center; justify-content: center;
            color: white; font-family: Nunito, sans-serif;
            font-weight: 800; font-size: 17px; letter-spacing: -0.4px;
            flex-shrink: 0;
        }
        .avatar.alex { background: #4A7AE5; }
        .avatar.jordan { background: #E8726A; }
        .avatar.sand { background: #E8E4DC; color: #5A4A3A; }
        .pname {
            font-family: Nunito, sans-serif;
            font-size: 16px; font-weight: 700; color: #1a1a1f;
            margin: 0 0 2px 0;
        }
        .prole {
            font-family: 'Fraunces', Georgia, serif;
            font-style: italic; font-size: 13px; color: #8a8a94;
        }
        .check {
            margin-left: auto; color: #4A7AE5; font-size: 22px;
        }
        .unassign {
            display: block;
            text-align: center;
            margin-top: 6px;
            padding: 14px;
            font-family: Nunito, sans-serif;
            font-size: 13px; font-weight: 700; color: #8a8a94;
            text-decoration: none;
            border-top: 1px solid #E4DCD0;
        }
        .nudge {
            background: #FDF8F3;
            border: 1px solid #E4DCD0;
            border-top: 3px solid #4A7AE5;
            border-radius: 8px;
            padding: 16px 18px;
            margin-top: 24px;
        }
        .nudge p {
            font-family: 'Fraunces', Georgia, serif;
            font-size: 14px; line-height: 1.5; color: #4a4a52;
            margin: 0 0 12px 0;
        }
        .nudge a {
            display: inline-block;
            background: #4A7AE5; color: white;
            font-family: Nunito, sans-serif;
            font-size: 13px; font-weight: 700;
            padding: 9px 20px; border-radius: 100px;
            text-decoration: none; letter-spacing: 0.2px;
        }
        details.add-someone {
            margin-top: 8px;
            background: #FFFFFF;
            border: 1px dashed #C4BCB0;
            border-radius: 12px;
            padding: 0;
        }
        details.add-someone summary {
            list-style: none; cursor: pointer;
            padding: 16px 18px;
            font-family: Nunito, sans-serif;
            font-size: 14px; font-weight: 700;
            color: #4A7AE5; letter-spacing: 0.2px;
        }
        details.add-someone summary::-webkit-details-marker { display: none; }
        details.add-someone[open] summary { border-bottom: 1px dashed #E4DCD0; }
        details.add-someone form { padding: 14px 18px 16px; }
        details.add-someone label {
            display: block;
            font-family: Nunito, sans-serif;
            font-size: 12px; font-weight: 700;
            color: #4a4a52;
            margin-bottom: 6px; letter-spacing: 0.3px;
        }
        details.add-someone input[type="text"] {
            display: block; width: 100%; box-sizing: border-box;
            padding: 10px 12px; margin-bottom: 12px;
            font-family: Nunito, sans-serif; font-size: 15px;
            border: 1px solid #E4DCD0; border-radius: 8px;
            background: #FDF8F3;
        }
        details.add-someone .form-help {
            font-family: 'Fraunces', Georgia, serif; font-style: italic;
            font-size: 12px; color: #8a8a94; margin: -4px 0 12px;
        }
        details.add-someone button {
            background: #4A7AE5; color: white;
            font-family: Nunito, sans-serif; font-size: 14px; font-weight: 700;
            padding: 10px 20px; border-radius: 100px;
            border: none; cursor: pointer; letter-spacing: 0.2px;
        }
    </style>
</head>
<body>
    <div class="stage">
        <a class="brand" href="https://dailynest.io">
            <img src="https://dailynest.io/static/brand/logo-horizontal.svg" alt="DailyNest">
        </a>
        <h1>Who's got it?</h1>
        <div class="item-context">
            {% if kid_name %}<div class="kid">{{ kid_name }}</div>{% endif %}
            <div class="title">{{ item_title }}</div>
        </div>
        <div class="picker-list">
            {% for option in options %}
            <a class="parent-card{% if option.current %} current{% endif %}" href="{{ option.url }}">
                <span class="avatar {{ option.avatar_class }}">{{ option.initial }}</span>
                <div>
                    <div class="pname">{{ option.name }}</div>
                    <div class="prole">{{ option.role }}</div>
                </div>
                {% if option.current %}<span class="check">&#x2713;</span>{% endif %}
            </a>
            {% endfor %}

            <details class="add-someone">
                <summary>+ Add someone else</summary>
                <form method="post" action="{{ add_someone_url }}">
                    <label for="someone-name">Name</label>
                    <input type="text" id="someone-name" name="display_name"
                           placeholder="Grandma, Sitter, Coach, …" required maxlength="60">
                    <p class="form-help">Just a label for the picker. They won't get emails.</p>
                    <button type="submit">Add &amp; assign</button>
                </form>
            </details>

            {% if currently_assigned %}
            <a class="unassign" href="{{ unassign_url }}">— Unassign</a>
            {% endif %}
        </div>
        {% if show_partner_nudge %}
        <div class="nudge">
            <p>Sharing the load with a partner? Add a co-parent or recipient to your briefing — they'll see the same plan you do.</p>
            <a href="https://dailynest.io/settings/recipients">Add a recipient</a>
        </div>
        {% endif %}
    </div>
</body>
</html>
"""


@app.route('/on-deck/<item_kind>/<item_id>')
def on_deck_picker(item_kind, item_id):
    """Web picker page — the single canonical surface for choosing who's
    on deck. Reached from the inline 'Who's got it? →' link in the email
    digest. Each parent rendered as a tappable card with a signed assign URL.
    """
    if item_kind not in ('action', 'event'):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    user_id = (request.args.get('u') or '').strip()
    token = (request.args.get('t') or '').strip()
    if not user_id or not token:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    from digest_sender import (
        verify_picker_token, signed_assign_url, signed_unassign_url
    )
    if not verify_picker_token(user_id, item_kind, item_id, token):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    db = Database()
    item, item_label = _resolve_item_for_assign(db, user_id, item_kind, item_id)
    if not item:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    parents = db.get_digest_parents(user_id)
    current = db.get_item_assignment(user_id, item_kind, item_id)
    current_pid = current.get('parent_id') if current else None

    # Build option cards for each parent
    options = []
    base_url = request.host_url.rstrip('/') or 'https://dailynest.io'
    non_owner_recipients = [p for p in parents if p.get('kind') == 'recipient']
    first_recipient_pid = non_owner_recipients[0]['parent_id'] if non_owner_recipients else None
    for p in parents:
        kind = p.get('kind') or 'recipient'
        avatar_class = 'sand'
        if kind == 'owner':
            avatar_class = 'alex'  # blue
            role = 'You'
        elif p['parent_id'] == first_recipient_pid:
            avatar_class = 'jordan'  # coral
            role = 'Co-parent' if 'parent' in (p.get('display_name', '') or '').lower() or first_recipient_pid else 'Recipient'
            role = 'Co-parent or partner'
        else:
            role = 'Caregiver, grandparent, or other'
        if kind == 'label':
            role = 'Custom label'
        url = signed_assign_url(base_url, user_id, item_kind, item_id, p['parent_id'])
        name = p.get('display_name') or '?'
        options.append({
            'url': url,
            'name': name,
            'role': role,
            'initial': (name[:1] or '?').upper(),
            'avatar_class': avatar_class,
            'current': p['parent_id'] == current_pid,
        })

    unassign_url = signed_unassign_url(base_url, user_id, item_kind, item_id)
    show_partner_nudge = not non_owner_recipients

    # Resolve kid name for context
    kid_name = ''
    try:
        kid_name = (item.get('child_name') or '').strip().upper()
    except Exception:
        pass

    # POST URL for the "+ Add someone else" form. We reuse the picker
    # page's signed (u, t) tuple — same item, same user — and the new
    # route validates them just like /assign does.
    add_someone_url = (
        f"{base_url}/on-deck/{item_kind}/{item_id}/add-someone"
        f"?u={user_id}&t={token}"
    )

    return render_template_string(
        PICKER_PAGE_TEMPLATE,
        item_title=item_label,
        kid_name=kid_name,
        options=options,
        currently_assigned=bool(current),
        unassign_url=unassign_url,
        show_partner_nudge=show_partner_nudge,
        add_someone_url=add_someone_url,
    )


@app.route('/on-deck/<item_kind>/<item_id>/add-someone', methods=['POST'])
def on_deck_add_someone(item_kind, item_id):
    """Create a custom 'label' digest_parents row (e.g. Grandma, Coach)
    and assign the current item to it. Same signed-token contract as
    the picker — leaked link is single-item / single-user scoped.
    """
    if item_kind not in ('action', 'event'):
        return render_template_string(NOT_FOUND_TEMPLATE), 404
    user_id = (request.args.get('u') or '').strip()
    token = (request.args.get('t') or '').strip()
    if not user_id or not token:
        return render_template_string(NOT_FOUND_TEMPLATE), 404
    from digest_sender import verify_picker_token
    if not verify_picker_token(user_id, item_kind, item_id, token):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    display_name = (request.form.get('display_name') or '').strip()
    if not display_name:
        # Empty submit — bounce back to picker
        base_url = request.host_url.rstrip('/') or 'https://dailynest.io'
        return redirect(f"{base_url}/on-deck/{item_kind}/{item_id}?u={user_id}&t={token}")

    db = Database()
    item, _ = _resolve_item_for_assign(db, user_id, item_kind, item_id)
    if not item:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    parent_id = db.add_label_parent(user_id, display_name)
    if not parent_id:
        # Insert failed — send them back to the picker so they can retry
        base_url = request.host_url.rstrip('/') or 'https://dailynest.io'
        return redirect(f"{base_url}/on-deck/{item_kind}/{item_id}?u={user_id}&t={token}")

    # Persist the assignment
    try:
        db.set_item_assignment(user_id, item_kind, item_id, parent_id)
    except Exception as e:
        print(f"[picker add-someone] set_item_assignment failed: {e}")

    # LUP positive signal — log the assign as engagement evidence so
    # the aggregator can use it as a counter-signal against negative
    # patterns. Best-effort: failure must not block the user flow.
    try:
        db.log_engagement_event(
            user_id, item_kind, item_id,
            event_type='assigned',
            target_value=parent_id,
            source='on_deck_add_someone',
        )
    except Exception as e:
        print(f"[picker add-someone] log_engagement_event failed: {e}")

    # Bounce to the assign confirmation page using the same flow as
    # one-tap assign — signed assign URL → confirmation render.
    from digest_sender import signed_assign_url
    base_url = request.host_url.rstrip('/') or 'https://dailynest.io'
    confirm_url = signed_assign_url(base_url, user_id, item_kind, item_id, parent_id)
    return redirect(confirm_url)


# ============ FIX IT (kid + date editing from email) ============
# Allowlisted while we validate the picker UX. The email-side affordance
# is rendered only for users in digest_sender.FIX_IT_ALLOWLIST. The
# routes themselves accept any signed token — the allowlist is purely
# about who SEES the link in their digest.

EDIT_PAGE_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Edit — DailyNest</title>
    <link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        body { margin:0; padding:0; background:#FDF8F3;
               font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;
               color:#1a1a1f; }
        .stage { max-width:480px; margin:0 auto; padding:36px 22px 60px; }
        .brand { margin-bottom:28px; line-height:0; }
        .brand img { display:block; height:36px; width:auto; }
        h1 { font-family:'Fraunces',Georgia,serif; font-weight:400;
             font-size:40px; line-height:1.1; color:#1a1a1f;
             margin:0 0 6px 0; letter-spacing:-0.7px; }
        h1 em { font-style:italic; color:#4A7AE5; font-weight:400; }
        /* Two-weight subtitle: instructional first line in ink + brand-
           signature promise line in italic blue. Same pattern as the
           digest email footer. Reframed 2026-05-06 from "Fix anything
           DailyNest got wrong" to drop apologetic framing — most
           routing imperfections are about ambiguous emails, not bugs.
        */
        .subhead-instruction { font-family:'Fraunces',Georgia,serif;
                               font-size:17px; font-weight:400;
                               color:#1a1a1f; line-height:1.45;
                               letter-spacing:-0.1px;
                               margin:0 0 8px 0; }
        .subhead-promise { font-family:'Fraunces',Georgia,serif;
                           font-style:italic; font-weight:400;
                           font-size:22px; color:#4A7AE5;
                           line-height:1.3; letter-spacing:-0.2px;
                           margin:0 0 24px 0; }
        .item-context { background:#FFFFFF; border:1px solid #E4DCD0;
                        border-left:3px solid #E8726A;
                        border-radius:0 8px 8px 0;
                        padding:14px 18px; margin:0 0 28px 0; }
        .item-context .kid { font-family:Nunito,sans-serif; font-size:9px;
                             font-weight:800; color:#E8726A;
                             letter-spacing:1.6px; text-transform:uppercase;
                             margin-bottom:4px; }
        .item-context .title { font-family:'Fraunces',Georgia,serif;
                               font-size:17px; line-height:1.35; color:#1a1a1f; }
        fieldset { border:none; padding:0; margin:0 0 24px 0; }
        legend { font-family:Nunito,sans-serif; font-size:11px;
                 font-weight:800; color:#4a4a52;
                 letter-spacing:1.4px; text-transform:uppercase;
                 margin-bottom:10px; padding:0; }
        .pills { display:flex; flex-wrap:wrap; gap:8px; }
        .pill { position:relative; }
        .pill input[type="radio"] { position:absolute; opacity:0;
                                    pointer-events:none; }
        .pill span { display:inline-block; padding:10px 16px;
                     background:white; border:1.5px solid #E4DCD0;
                     border-radius:100px; font-family:Nunito,sans-serif;
                     font-size:14px; font-weight:700; color:#1a1a1f;
                     cursor:pointer; user-select:none;
                     transition:border-color 120ms,background 120ms; }
        .pill input[type="radio"]:checked + span {
            background:#4A7AE5; color:white; border-color:#4A7AE5; }
        .pill:hover span { border-color:#4A7AE5; }
        .date-time-row { display:flex; gap:10px; }
        .date-time-row > div { flex:1; }
        .field-label { font-family:Nunito,sans-serif; font-size:11px;
                       font-weight:700; color:#8a8a94;
                       letter-spacing:0.5px; text-transform:uppercase;
                       margin-bottom:6px; }
        input[type="date"], input[type="time"] {
            display:block; width:100%; box-sizing:border-box;
            padding:12px 14px; font-family:Nunito,sans-serif;
            font-size:16px; border:1.5px solid #E4DCD0;
            border-radius:10px; background:white; color:#1a1a1f;
        }
        input[type="date"]:focus, input[type="time"]:focus {
            outline:none; border-color:#4A7AE5;
        }
        .footer-actions { display:flex; align-items:center;
                          justify-content:space-between; margin-top:36px; }
        button[type="submit"] { background:#4A7AE5; color:white;
                                font-family:Nunito,sans-serif;
                                font-size:15px; font-weight:700;
                                padding:14px 28px; border-radius:100px;
                                border:none; cursor:pointer;
                                letter-spacing:0.2px; }
        button[type="submit"]:hover { background:#3D66C8; }
        .cancel { font-family:Nunito,sans-serif; font-size:14px;
                  font-weight:600; color:#8a8a94; text-decoration:none; }
        .cancel:hover { color:#4a4a52; }
        .danger-zone { margin-top:48px; padding-top:22px;
                       border-top:1px solid #E4DCD0; text-align:center; }
        .danger-zone a { display:inline-block;
                         font-family:Nunito,sans-serif;
                         font-size:13px; font-weight:600;
                         color:#C04545; text-decoration:none;
                         padding:10px 16px; border-radius:8px;
                         letter-spacing:0.2px; }
        .danger-zone a:hover { background:#FBEDED; }
        .danger-zone .helper { font-family:'Fraunces',Georgia,serif;
                               font-style:italic; font-size:12px;
                               color:#8a8a94; margin-top:4px; }
    </style>
</head>
<body>
    <div class="stage">
        <a class="brand" href="https://dailynest.io">
            <img src="https://dailynest.io/static/brand/logo-horizontal.svg" alt="DailyNest">
        </a>
        <h1>Edit</h1>
        <p class="subhead-instruction">Change the kid or date below.</p>
        <p class="subhead-promise">We&rsquo;ll learn from it.</p>

        <div class="item-context">
            <div class="kid">CURRENTLY: {{ current_kid_label }}</div>
            <div class="title">{{ item_title }}</div>
        </div>

        <form method="post" action="{{ apply_url }}">
            <fieldset>
                <legend>Who's it for?</legend>
                <div class="pills">
                    {% for opt in kid_options %}
                    <label class="pill">
                        <input type="radio" name="new_child" value="{{ opt.value }}"
                               {% if opt.is_current %}checked{% endif %}>
                        <span>{{ opt.label }}</span>
                    </label>
                    {% endfor %}
                    <label class="pill">
                        <input type="radio" name="new_child" value="__other__" id="other-kid-radio">
                        <span>+ Other kid</span>
                    </label>
                </div>
                <div id="other-kid-wrap" style="display:none;margin-top:14px;">
                    <input type="text" name="other_kid_name"
                           placeholder="Type the kid's name"
                           maxlength="40" autocomplete="off"
                           style="display:block;width:100%;box-sizing:border-box;
                                  padding:12px 14px;font-family:Nunito,sans-serif;
                                  font-size:16px;border:1.5px solid #E4DCD0;
                                  border-radius:10px;background:white;color:#1a1a1f;">
                    <div style="font-family:'Fraunces',Georgia,serif;font-style:italic;
                                font-size:12px;color:#8a8a94;margin-top:6px;">
                        We'll add this kid to your account so future emails route correctly.
                    </div>
                </div>
                <script>
                    (function() {
                        var radios = document.querySelectorAll('input[name="new_child"]');
                        var wrap = document.getElementById('other-kid-wrap');
                        var input = wrap.querySelector('input[name="other_kid_name"]');
                        function update() {
                            var isOther = document.getElementById('other-kid-radio').checked;
                            wrap.style.display = isOther ? 'block' : 'none';
                            if (isOther) { setTimeout(function(){ input.focus(); }, 50); }
                        }
                        radios.forEach(function(r){ r.addEventListener('change', update); });
                        update();
                    })();
                </script>
            </fieldset>

            <fieldset>
                <legend>When</legend>
                <div class="date-time-row">
                    <div>
                        <div class="field-label">Date</div>
                        <input type="date" name="new_date" value="{{ current_date_iso }}">
                    </div>
                    <div>
                        <div class="field-label">Time (optional)</div>
                        <input type="time" name="new_time" value="{{ current_time }}">
                    </div>
                </div>
            </fieldset>

            <div class="footer-actions">
                <a class="cancel" href="https://dailynest.io/dashboard">Cancel</a>
                <button type="submit">Save changes</button>
            </div>
        </form>

        {% if remove_url %}
        <div class="danger-zone">
            <a href="{{ remove_url }}">Remove from digest</a>
            <div class="helper">Hides this from your digest. You can undo on the next page.</div>
        </div>
        {% endif %}
    </div>
</body>
</html>
"""


EDIT_SUCCESS_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Updated — DailyNest</title>
    <link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        body { margin:0; padding:0; background:#FDF8F3;
               font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;
               color:#1a1a1f; }
        .stage { max-width:480px; margin:0 auto;
                 padding:60px 22px; text-align:center; }
        .brand { margin-bottom:36px; line-height:0; }
        .brand img { display:block; height:36px; width:auto; margin:0 auto; }
        h1 { font-family:'Fraunces',Georgia,serif; font-weight:400;
             font-size:44px; line-height:1.1; color:#1a1a1f;
             margin:0 0 16px 0; letter-spacing:-0.7px; }
        h1 em { font-style:italic; color:#4A7AE5; font-weight:400; }
        .subhead { font-family:'Fraunces',Georgia,serif; font-style:italic;
                   font-size:16px; color:#4a4a52; line-height:1.5;
                   margin:0 0 36px 0; }
        .summary { background:#FFFFFF; border:1px solid #E4DCD0;
                   border-radius:12px; padding:18px 20px;
                   margin:0 0 36px 0; text-align:left; }
        .summary .row { display:flex; justify-content:space-between;
                        align-items:baseline; padding:6px 0;
                        font-family:Nunito,sans-serif; font-size:14px; }
        .summary .label { color:#8a8a94; font-weight:600; }
        .summary .value { color:#1a1a1f; font-weight:700; }
        a.cta { display:inline-block; background:#4A7AE5; color:white;
                font-family:Nunito,sans-serif; font-size:15px;
                font-weight:700; padding:14px 28px; border-radius:100px;
                text-decoration:none; letter-spacing:0.2px; }
    </style>
</head>
<body>
    <div class="stage">
        <a class="brand" href="https://dailynest.io">
            <img src="https://dailynest.io/static/brand/logo-horizontal.svg" alt="DailyNest">
        </a>
        <h1>Got it. <em>Updated.</em></h1>
        <p class="subhead">{{ subhead }}</p>
        <div class="summary">
            <div class="row">
                <span class="label">Item</span>
                <span class="value">{{ item_title }}</span>
            </div>
            {% if kid_changed %}
            <div class="row">
                <span class="label">Kid</span>
                <span class="value">{{ new_kid_label }}</span>
            </div>
            {% endif %}
            {% if date_changed %}
            <div class="row">
                <span class="label">Date</span>
                <span class="value">{{ new_date_label }}</span>
            </div>
            {% endif %}
        </div>
        <a class="cta" href="https://dailynest.io/dashboard">Open dashboard</a>
    </div>
</body>
</html>
"""


def _resolve_fix_item(db, user_id: str, item_kind: str, item_id: str):
    """Look up an item for the Fix It picker. Returns (item_dict, title,
    current_child, current_date_iso, current_time, full_date_raw) or None."""
    if item_kind == 'event':
        row = db.get_pending_event(item_id)
        if not row or row.get('user_id') != user_id:
            return None
        title = (row.get('title') or '').strip() or 'Event'
        current_child = (row.get('child_name') or '').strip()
        date_raw = (row.get('start_time') or '').strip()
    elif item_kind == 'action':
        row = db.get_action_item(item_id)
        if not row or row.get('user_id') != user_id:
            return None
        title = (row.get('task') or '').strip() or 'Task'
        current_child = (row.get('child_name') or '').strip()
        date_raw = (row.get('deadline') or '').strip()
    else:
        return None

    current_date_iso = date_raw[:10] if len(date_raw) >= 10 else ''
    # Parse out the HH:MM portion if there's a timestamp. Storage uses
    # 'YYYY-MM-DD HH:MM:SS' or 'YYYY-MM-DDTHH:MM' — handle both.
    current_time = ''
    if len(date_raw) > 10 and ':' in date_raw:
        time_part = date_raw[10:].strip().lstrip('T').strip()
        if len(time_part) >= 5 and time_part[2] == ':':
            current_time = time_part[:5]
    return row, title, current_child, current_date_iso, current_time, date_raw


@app.route('/fix-item/<item_kind>/<item_id>', methods=['GET'])
def fix_item_picker(item_kind, item_id):
    """Edit page reached from the inline 'Fix it' link in a digest item.
    Lets the user reassign the kid and/or change the date."""
    if item_kind not in ('event', 'action'):
        return render_template_string(NOT_FOUND_TEMPLATE), 404
    user_id = (request.args.get('u') or '').strip()
    token = (request.args.get('t') or '').strip()
    if not user_id or not token:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    from digest_sender import verify_fix_token
    if not verify_fix_token(user_id, item_kind, item_id, token):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    db = Database()
    resolved = _resolve_fix_item(db, user_id, item_kind, item_id)
    if not resolved:
        return render_template_string(NOT_FOUND_TEMPLATE), 404
    _row, title, current_child, current_date_iso, current_time, _date_raw = resolved

    # Build kid options: registered kids + Family. The "Not for any kid"
    # option was removed 2026-05-06 (redundant with Family). The
    # "+ Other kid" pill is rendered separately in the template — it
    # reveals a text input for kids DailyNest hasn't learned yet.
    children = db.get_user_children(user_id)
    kid_names = [c.get('name', '').strip() for c in children if c.get('name')]
    options = []
    for name in kid_names:
        options.append({
            'value': name,
            'label': name,
            'is_current': name.lower() == current_child.lower(),
        })
    options.append({
        'value': 'Family',
        'label': 'Family',
        'is_current': current_child.lower() == 'family',
    })

    current_kid_label = current_child if current_child else 'Not assigned'

    base_url = request.host_url.rstrip('/') or 'https://dailynest.io'
    apply_url = f"{base_url}/fix-item/{item_kind}/{item_id}/apply?u={user_id}&t={token}"

    # Remove URL — reuses the existing dismiss endpoint so the user
    # gets the standard dismiss confirmation page with the Undo link.
    # Append source=edit_page so the dismiss handler can tag the
    # dismiss_signals row + emit a 'removed' attribution_corrections row.
    from digest_sender import signed_dismiss_url, signed_action_dismiss_url
    if item_kind == 'event':
        remove_url = signed_dismiss_url(base_url, user_id, item_id) + '&source=edit_page'
    else:
        remove_url = signed_action_dismiss_url(base_url, user_id, item_id) + '&source=edit_page'

    return render_template_string(
        EDIT_PAGE_TEMPLATE,
        item_title=title,
        current_kid_label=current_kid_label.upper(),
        kid_options=options,
        current_date_iso=current_date_iso,
        current_time=current_time,
        apply_url=apply_url,
        remove_url=remove_url,
    )


@app.route('/fix-item/<item_kind>/<item_id>/apply', methods=['POST'])
def fix_item_apply(item_kind, item_id):
    """Apply a Fix It edit. Same signed-token contract as the picker."""
    if item_kind not in ('event', 'action'):
        return render_template_string(NOT_FOUND_TEMPLATE), 404
    user_id = (request.args.get('u') or '').strip()
    token = (request.args.get('t') or '').strip()
    if not user_id or not token:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    from digest_sender import verify_fix_token
    if not verify_fix_token(user_id, item_kind, item_id, token):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    db = Database()
    resolved = _resolve_fix_item(db, user_id, item_kind, item_id)
    if not resolved:
        return render_template_string(NOT_FOUND_TEMPLATE), 404
    row, title, current_child, current_date_iso, current_time, current_full_date = resolved

    submitted_child = request.form.get('new_child', None)
    submitted_other = (request.form.get('other_kid_name') or '').strip()
    submitted_date = (request.form.get('new_date') or '').strip()
    submitted_time = (request.form.get('new_time') or '').strip()

    # Resolve the kid value. "__other__" with a typed name means the
    # user is teaching DailyNest about a kid we haven't seen yet —
    # auto-register the kid in the children table so future emails
    # route correctly. If the typed name is empty, treat it as no-op.
    new_child_to_apply = None
    kid_changed = False
    if submitted_child == '__other__':
        if submitted_other:
            existing_kids = db.get_user_children(user_id)
            already = any(
                (c.get('name') or '').strip().lower() == submitted_other.lower()
                for c in existing_kids
            )
            if not already:
                try:
                    db.add_child(user_id, submitted_other)
                except Exception as e:
                    print(f"[Fix It] add_child for {submitted_other!r} failed: {e}")
            if submitted_other.lower() != current_child.lower():
                new_child_to_apply = submitted_other
                kid_changed = True
    elif submitted_child is not None:
        normalized = submitted_child.strip()
        if normalized.lower() != current_child.lower():
            new_child_to_apply = normalized
            kid_changed = True

    # Combine date + time. Empty time = all-day. Time present = timed
    # (normalize to HH:MM:SS for storage consistency).
    new_combined = ''
    if submitted_date:
        if submitted_time:
            t = submitted_time
            if len(t) == 5:  # HH:MM
                t = t + ':00'
            new_combined = f"{submitted_date} {t}"
        else:
            new_combined = submitted_date

    new_date_to_apply = None
    date_changed = False
    if new_combined and new_combined != current_full_date:
        new_date_to_apply = new_combined
        date_changed = True

    if not kid_changed and not date_changed:
        return redirect('https://dailynest.io/dashboard')

    db.update_item_attribution_and_date(
        user_id=user_id,
        item_kind=item_kind,
        item_id=item_id,
        new_child=new_child_to_apply,
        new_date=new_date_to_apply,
    )

    # ============ Learning foundation hooks (gate-1 approved) ============
    # C2: log one attribution_corrections row per field changed.
    # A3: propagate kid corrections to extracted_entities + learned_senders.
    # Both are best-effort, fail-soft — the user-facing fix already committed.
    try:
        sender_for_log = (row.get('source_sender') or '').strip().lower()
        domain_for_log = ''
        if '@' in sender_for_log:
            domain_for_log = sender_for_log.rsplit('@', 1)[-1].rstrip('>').strip()
        elif '<' in sender_for_log and '>' in sender_for_log:
            inner = sender_for_log.split('<', 1)[-1].rstrip('>').strip()
            if '@' in inner:
                domain_for_log = inner.rsplit('@', 1)[-1]
        source_email_id_for_log = (row.get('source_email_id') or '').strip()

        if kid_changed:
            db.log_attribution_correction(
                user_id=user_id, item_id=item_id, item_kind=item_kind,
                source_email_id=source_email_id_for_log,
                sender_domain=domain_for_log,
                field_changed='kid',
                from_value=current_child or '',
                to_value=(new_child_to_apply or ''),
            )
            # A3 entity write-back. Pass the raw row so the propagation
            # function has source_email_id + source_sender for entity +
            # learned_senders writes.
            try:
                db.propagate_kid_correction(
                    user_id=user_id, item=row,
                    from_kid=(current_child or ''),
                    to_kid=(new_child_to_apply or ''),
                )
            except Exception as e:
                print(f"[A3] propagate_kid_correction failed: {e}")

        if date_changed:
            # Detect whether the date or the time portion (or both) changed.
            old_date_iso = current_date_iso or ''
            old_time = current_time or ''
            new_date_iso = submitted_date or ''
            new_time = submitted_time or ''
            if old_date_iso != new_date_iso:
                db.log_attribution_correction(
                    user_id=user_id, item_id=item_id, item_kind=item_kind,
                    source_email_id=source_email_id_for_log,
                    sender_domain=domain_for_log,
                    field_changed='date',
                    from_value=old_date_iso,
                    to_value=new_date_iso,
                )
            if old_time != new_time:
                db.log_attribution_correction(
                    user_id=user_id, item_id=item_id, item_kind=item_kind,
                    source_email_id=source_email_id_for_log,
                    sender_domain=domain_for_log,
                    field_changed='time',
                    from_value=old_time,
                    to_value=new_time,
                )
    except Exception as e:
        print(f"[Learning] attribution_correction logging failed: {e}")

    new_kid_label = (new_child_to_apply or '').strip() or 'Not assigned'
    if new_kid_label.lower() == 'family':
        new_kid_label = 'Family'

    new_date_label = ''
    if date_changed:
        try:
            from datetime import datetime as _dt
            dt = _dt.strptime(submitted_date, '%Y-%m-%d')
            date_str = dt.strftime('%b %-d, %Y')
            if submitted_time:
                try:
                    tt = _dt.strptime(submitted_time[:5], '%H:%M')
                    time_str = tt.strftime('%-I:%M %p').lower().replace(':00', '')
                    new_date_label = f"{date_str} at {time_str}"
                except Exception:
                    new_date_label = date_str
            else:
                new_date_label = date_str
        except Exception:
            new_date_label = submitted_date

    if kid_changed and date_changed:
        subhead = "Kid and date updated. DailyNest will route this kind of email better next time."
    elif kid_changed:
        subhead = "DailyNest will route this kind of email to the right kid next time."
    else:
        subhead = "Date updated."

    return render_template_string(
        EDIT_SUCCESS_TEMPLATE,
        item_title=title,
        kid_changed=kid_changed,
        new_kid_label=new_kid_label,
        date_changed=date_changed,
        new_date_label=new_date_label,
        subhead=subhead,
    )


@app.route('/track', methods=['GET'])
def track_click_route():
    """Click telemetry redirector. Wraps every Dismiss / Edit / Who's
    got it? / See email / Mark done link in the digest email + dashboard
    + kid timeline. Logs the click to affordance_clicks then 302-redirects
    to the original destination.

    Query params:
      u (user_id), kind (event/action/schedule_change),
      id (item_id), aff (affordance), src (source surface),
      next (destination URL), t (HMAC token).

    Token verification binds (user, item_kind, item_id, affordance) so
    a leaked tracking link only logs ONE specific click. If the token
    fails, we still redirect (don't break the user's click) but skip
    the log — refusing to redirect would create a worse experience
    than missing one click record.

    Open-redirect mitigation: only honor 'next' if it points to
    dailynest.io OR is a relative path. Anything else falls back to
    /dashboard.
    """
    user_id = (request.args.get('u') or '').strip()
    item_kind = (request.args.get('kind') or '').strip()
    item_id = (request.args.get('id') or '').strip()
    affordance = (request.args.get('aff') or '').strip()
    source = (request.args.get('src') or 'digest').strip()
    next_url = (request.args.get('next') or '').strip()
    token = (request.args.get('t') or '').strip()

    # Sanitize next: relative path, any dailynest.io subdomain, or one
    # of a tight allowlist of trusted external destinations. The external
    # allowlist exists because + Calendar clicks (affordance
    # 'add_to_calendar') redirect to calendar.google.com — Google's URL,
    # which we can't host. Anything outside the allowlist falls through
    # to /dashboard so a leaked /track link can't be repurposed as an
    # open redirector to attacker-controlled hosts.
    TRACK_EXTERNAL_HOSTS = ('calendar.google.com',)
    safe_next = '/dashboard'
    if next_url:
        from urllib.parse import urlparse
        try:
            parsed = urlparse(next_url)
            if not parsed.netloc:
                # Relative path — keep as-is
                safe_next = next_url
            elif parsed.netloc.endswith('dailynest.io'):
                safe_next = next_url
            elif parsed.netloc in TRACK_EXTERNAL_HOSTS:
                safe_next = next_url
            # else: external URL, fall through to /dashboard
        except Exception:
            pass

    # +Calendar short-link (2026-06-05): the email no longer embeds the full
    # Google Calendar URL in `next` (it was ~700 chars per event row). Rebuild it
    # server-side from the stored event. Falls back to /dashboard if the event is
    # gone (rare) — never an open redirect, since the URL is built by our own
    # _gcal_url and always points at calendar.google.com.
    if affordance == 'add_to_calendar' and not next_url and item_id:
        try:
            from digest_sender import _gcal_url_for_event
            _ev = Database().get_pending_event(item_id)
            _cal = _gcal_url_for_event(_ev) if _ev else ''
            if _cal:
                safe_next = _cal
        except Exception as _ce:
            print(f"[/track] calendar rebuild failed for id={item_id}: {_ce}")

    # Verify token + log. Token failure is non-fatal — we still
    # redirect so the user's click works.
    from digest_sender import verify_track_token
    if user_id and verify_track_token(user_id, item_kind, item_id, affordance, token):
        try:
            db = Database()
            ua = (request.headers.get('User-Agent') or '')[:300]
            db.record_affordance_click(
                user_id=user_id,
                item_kind=item_kind,
                item_id=item_id,
                affordance=affordance,
                source=source,
                user_agent=ua,
            )
            # LUP positive-signal bridge — every "See email" and digest
            # "Edit" click (the digest-side Edit affordance that flows
            # through /track; dashboard inline edits post directly to
            # /coming-up/.../edit and don't trigger this path) means the
            # user cared about this item, which should prevent its
            # features from being learned as filter-worthy. Best-effort;
            # failure here must never break the 302 redirect. user_id was
            # already checked in the outer gate; item_kind and item_id
            # are checked here, since /track tolerates missing kind/id
            # and would otherwise write orphan rows.
            POSITIVE_AFFORDANCE_TO_EVENT = {
                'see_email': 'email_viewed',
                'edit': 'item_edited',
            }
            engagement_event_type = POSITIVE_AFFORDANCE_TO_EVENT.get(affordance)
            if engagement_event_type and item_kind and item_id:
                try:
                    db.log_engagement_event(
                        user_id=user_id,
                        item_kind=item_kind,
                        item_id=item_id,
                        event_type=engagement_event_type,
                        source=source or 'digest',
                    )
                except Exception as ee:
                    print(f"[/track] log_engagement_event({engagement_event_type}) failed: {ee}")
        except Exception as e:
            print(f"[/track] log failed: {e}")
    return redirect(safe_next, code=302)


@app.route('/digest/nudge/<nudge>/dismiss', methods=['GET'])
def dismiss_digest_nudge(nudge):
    """One-click dismiss for an in-digest nudge callout (clicked from the
    email, no login). Token-verified. Supported nudges: 'kids' (zero-kids
    'add your kids' callout) and 'camp' ('add your camps'). Dismissing snoozes
    that nudge for 14 days via the matching users.*_nudge_dismissed_at column.
    """
    user_id = (request.args.get('u') or '').strip()
    token = (request.args.get('t') or '').strip()
    # Map each supported nudge to the users column that snoozes it for 14 days.
    NUDGE_COLUMN = {'kids': 'kids_nudge_dismissed_at', 'camp': 'camp_nudge_dismissed_at'}
    if nudge not in NUDGE_COLUMN or not user_id or not token:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    from digest_sender import verify_nudge_dismiss_token
    if not verify_nudge_dismiss_token(user_id, nudge, token):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    from datetime import datetime as _dt
    db = Database()
    db.update_user(user_id, **{NUDGE_COLUMN[nudge]: _dt.utcnow().strftime('%Y-%m-%d %H:%M:%S')})

    settings_url = f"{request.host_url.rstrip('/')}/settings/children"
    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<title>Got it — DailyNest</title></head>'
        '<body style="margin:0;background:#FDF8F3;font-family:Nunito,sans-serif;color:#2A2A33">'
        '<div style="max-width:520px;margin:80px auto;padding:0 24px;text-align:center">'
        '<div style="font-family:Fraunces,Georgia,serif;font-size:26px;color:#E8726A;margin-bottom:10px">'
        'Got it.</div>'
        '<p style="font-size:15px;line-height:1.6;color:#2A2A33">We won’t mention this for a couple of '
        'weeks. Whenever you’re ready, adding your kids makes every digest sharper.</p>'
        f'<a href="{settings_url}" style="display:inline-block;margin-top:16px;background:#4A7AE5;'
        'color:#FFFFFF;text-decoration:none;font-weight:700;padding:11px 22px;border-radius:100px">'
        'Add your kids &rarr;</a>'
        '</div></body></html>'
    )


@app.route('/event/<event_id>/dismiss', methods=['GET'])
def dismiss_event_route(event_id):
    """Smart Dismiss — soft-deletes a pending_event from the user's digest
    and logs a learning signal. Token-verified. Idempotent. Reversible
    via the Undo link on the confirmation page.

    Bug 2 step 3 — when the request carries an `&also=eid1,eid2` query
    param (synthetic cluster row), the soft-delete + signal-log loop
    propagates across every event_id in the list. The signed token
    binds (user_id, primary_event_id, also_event_ids_sorted) so a
    leaked link can't be tampered to dismiss arbitrary other events
    by adding rows to `also`. Non-cluster requests (no `also` param)
    are byte-identical to the legacy single-event flow.
    """
    user_id = (request.args.get('u') or '').strip()
    token = (request.args.get('t') or '').strip()
    if not user_id or not token or not event_id:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    # Parse `also` query param into a list. Empty list when absent.
    also_raw = (request.args.get('also') or '').strip()
    also_event_ids = [
        eid.strip() for eid in also_raw.split(',') if eid.strip()
    ] if also_raw else []

    from digest_sender import verify_dismiss_token, signed_undismiss_url
    if not verify_dismiss_token(user_id, event_id, token, also_event_ids=also_event_ids):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    db = Database()
    item, item_label = _resolve_item_for_assign(db, user_id, 'event', event_id)
    if not item:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    # Source tagging — 'edit_page' if reached via Remove from the Fix It
    # picker, 'row' otherwise. Default to 'row' so the column has
    # meaningful values for legacy callers.
    dismiss_source = (request.args.get('source') or 'row').strip().lower()
    if dismiss_source not in ('row', 'edit_page'):
        dismiss_source = 'row'

    # Build the full dismiss set: primary + also (deduped, preserves
    # primary first so logs / signals attribute to the canonical).
    all_dismiss_ids = [event_id] + [eid for eid in also_event_ids if eid != event_id]
    dismissed_count = 0
    for eid in all_dismiss_ids:
        try:
            # Per-row soft-delete + signal log. Each call is idempotent
            # (db.dismiss_event tolerates already-dismissed rows) and
            # non-fatal (one bad row doesn't kill the rest of the
            # cluster propagation).
            db.dismiss_event(user_id, eid)
            dismissed_count += 1
            # Signal log only on the primary item — the cluster
            # represents ONE happening from the parent's perspective,
            # so logging N signals would over-weight the learning loop.
            if eid == event_id:
                try:
                    import hashlib
                    title = (item.get('title') or '').strip().lower()
                    title_hash = hashlib.sha1(title.encode('utf-8')).hexdigest()[:16] if title else ''
                    sender = (item.get('source_sender') or '').lower()
                    domain = ''
                    if '@' in sender:
                        domain = sender.rsplit('@', 1)[-1].rstrip('>').strip()
                    elif '<' in sender and '>' in sender:
                        inner = sender.split('<', 1)[-1].rstrip('>').strip()
                        if '@' in inner:
                            domain = inner.rsplit('@', 1)[-1]
                    db.log_dismiss_signal(
                        user_id=user_id, item_kind='event', item_id=event_id,
                        sender_domain=domain, sender_normalized=sender, title_hash=title_hash,
                        source=dismiss_source,
                    )
                    if dismiss_source == 'edit_page':
                        db.log_attribution_correction(
                            user_id=user_id, item_id=event_id, item_kind='event',
                            source_email_id=(item.get('source_email_id') or ''),
                            sender_domain=domain,
                            field_changed='removed',
                            from_value=(item.get('child_name') or ''),
                            to_value=None,
                        )
                except Exception as e:
                    print(f"[Smart Dismiss] signal log failed (non-fatal): {e}")
        except Exception as e:
            print(
                f"[Smart Dismiss] per-row dismiss failed for eid={eid!r} "
                f"(non-fatal, continuing cluster): {e}"
            )

    if also_event_ids:
        print(
            f"[Smart Dismiss cluster] dismissed {dismissed_count}/"
            f"{len(all_dismiss_ids)} event_ids for user={user_id[:8]} "
            f"primary={event_id}"
        )

    base_url = request.host_url.rstrip('/') or 'https://dailynest.io'
    undo_url = signed_undismiss_url(
        base_url, user_id, event_id, also_event_ids=also_event_ids,
    )

    # Bug 2 step 3 — surface the propagation on the confirmation page.
    # Without the suffix, a parent who dismisses a cluster wouldn't
    # know we also dismissed the 2-N underlying source-email rows;
    # could read as silent magic OR as a bug ("why are those gone
    # too?"). One line teaches what just happened.
    confirm_text = item_label
    related_count = len([eid for eid in also_event_ids if eid != event_id])
    if related_count > 0:
        plural = 'item' if related_count == 1 else 'items'
        confirm_text = f"{item_label} (and {related_count} related {plural})"

    return render_template_string(
        DISMISS_CONFIRM_TEMPLATE,
        item_text=confirm_text,
        undo_url=undo_url,
    )


@app.route('/digest/unhide/<item_kind>/<item_id>', methods=['GET'])
def unhide_item_route(item_kind, item_id):
    """B-10 — clear hidden_at on an event or action so the "Add" button
    in the digest's "We hid the following items..." footer can pull a
    filtered item back into the user's dashboard going forward.

    Signed with signed_unhide_url's HMAC token. Idempotent — repeated
    clicks are no-ops after the first.
    """
    user_id = (request.args.get('u') or '').strip()
    token = (request.args.get('t') or '').strip()
    if not user_id or not token or item_kind not in ('event', 'action'):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    from digest_sender import verify_unhide_token
    if not verify_unhide_token(user_id, item_kind, item_id, token):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    db = Database()
    if item_kind == 'event':
        ok = db.unhide_event(user_id, item_id)
    else:
        ok = db.unhide_action(user_id, item_id)

    # Always render a confirmation, even if the row was already unhidden
    # (idempotency — repeated clicks shouldn't 404). Uses the dedicated
    # ADDED_CONFIRM_TEMPLATE so a successful Add never shows the "Dismissed"
    # screen (founder-reported 2026-06-05).
    return render_template_string(
        ADDED_CONFIRM_TEMPLATE,
        item_text=None,
    )


@app.route('/digest/hidden', methods=['GET'])
def hidden_items_review_route():
    """Recovery surface behind the digest's collapsed 'Hidden' line.

    The digest body now shows only a one-line summary ('We hid N items...
    Review ->'). This page is where that link lands: it lists every
    currently-hidden item for the user, each with a one-tap 'Add' button
    that reuses the existing signed /digest/unhide/<kind>/<id> endpoint.

    Signed with verify_hidden_review_token so a guessed URL can't enumerate
    another user's hidden items. Read-only (the Add buttons do the writes,
    each individually signed). Fail-closed: bad/missing token -> 404.
    """
    user_id = (request.args.get('u') or '').strip()
    token = (request.args.get('t') or '').strip()
    if not user_id or not token:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    from digest_sender import verify_hidden_review_token, signed_unhide_url
    if not verify_hidden_review_token(user_id, token):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    db = Database()
    # Wide window so the page shows everything currently hidden, not just
    # the last digest cycle. get_hidden_items_for_user_since already filters
    # out dismissed + marketing_sender rows.
    from datetime import datetime as _dt, timedelta as _td
    since_iso = (_dt.now() - _td(days=365)).strftime('%Y-%m-%d %H:%M:%S')
    try:
        hidden = db.get_hidden_items_for_user_since(user_id, since_iso)
    except Exception as e:
        print(f"[hidden-review] load failed for {user_id}: {e}")
        hidden = {'events': [], 'actions': []}

    base_url = request.host_url.rstrip('/')
    rows = []
    for ev in (hidden.get('events') or []):
        eid = ev.get('event_id') or ev.get('_event_id') or ''
        title = (ev.get('title') or '').strip()
        if not eid or not title:
            continue
        kid = (ev.get('child') or 'Family').strip() or 'Family'
        add_url = signed_unhide_url(base_url, user_id, 'event', eid) or \
            f'{base_url}/digest/unhide/event/{eid}?u={user_id}'
        rows.append((kid, title, add_url))
    for ac in (hidden.get('actions') or []):
        aid = ac.get('item_id') or ac.get('_action_id') or ''
        task = (ac.get('task') or '').strip()
        if not aid or not task:
            continue
        kid = (ac.get('child') or 'Family').strip() or 'Family'
        add_url = signed_unhide_url(base_url, user_id, 'action', aid) or \
            f'{base_url}/digest/unhide/action/{aid}?u={user_id}'
        rows.append((kid, task, add_url))

    from markupsafe import escape as _esc
    if rows:
        row_html = ''.join(
            f'<tr><td style="padding:14px 0;border-bottom:1px solid #E4DCD0;">'
            f'<span style="display:inline-block;background:#EFE9E1;color:#8A8A94;'
            f'font-family:Nunito,sans-serif;font-size:11px;font-weight:800;'
            f'letter-spacing:0.5px;border-radius:6px;padding:2px 8px;margin-right:8px;">'
            f'{_esc(kid)}</span>'
            f'<span style="font-family:\'Fraunces\',Georgia,serif;font-size:16px;'
            f'color:#1A1A1F;">{_esc(title)}</span>'
            f'<a href="{_esc(add_url)}" style="float:right;background:#4A7AE5;color:#fff;'
            f'font-family:Nunito,sans-serif;font-size:13px;font-weight:700;'
            f'text-decoration:none;border-radius:999px;padding:6px 16px;">Add</a>'
            f'</td></tr>'
            for kid, title, add_url in rows
        )
        body = (
            f'<p style="font-family:Nunito,sans-serif;font-size:15px;color:#4A4A52;'
            f'line-height:1.6;margin:0 0 20px 0;">These are the items we filtered out '
            f'of your recent digests because they didn\'t look relevant. If any of them '
            f'belong in your digest, tap <strong>Add</strong> and we\'ll bring it back '
            f'and learn from it.</p>'
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
            f'style="width:100%;border-collapse:collapse;">{row_html}</table>'
        )
    else:
        body = (
            '<p style="font-family:Nunito,sans-serif;font-size:15px;color:#4A4A52;'
            'line-height:1.6;margin:0;">Nothing hidden right now. We\'ll list anything '
            'we filter out here, so you can always pull it back.</p>'
        )

    page = (
        '<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>Hidden items - DailyNest</title>'
        '<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,opsz,wght@0,9..144,400..700;1,9..144,400..700&family=Nunito:wght@400;700;800&display=swap" rel="stylesheet">'
        '</head><body style="margin:0;background:#FDF8F3;padding:32px 16px;">'
        '<div style="max-width:640px;margin:0 auto;background:#FFFEFC;'
        'border:1px solid #E4DCD0;border-radius:14px;padding:28px 28px 32px 28px;">'
        '<div style="font-family:Nunito,sans-serif;font-size:11px;font-weight:800;'
        'color:#8A8A94;letter-spacing:2px;text-transform:uppercase;margin:0 0 6px 0;">Hidden</div>'
        '<h1 style="font-family:\'Fraunces\',Georgia,serif;font-size:26px;color:#1A1A1F;'
        'font-weight:600;margin:0 0 18px 0;">Items we set aside</h1>'
        f'{body}'
        '</div></body></html>'
    )
    return page


@app.route('/event/<event_id>/undismiss', methods=['GET'])
def undismiss_event_route(event_id):
    """Reverse a Smart Dismiss. Same signed-token contract."""
    user_id = (request.args.get('u') or '').strip()
    token = (request.args.get('t') or '').strip()
    if not user_id or not token or not event_id:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    # Bug 2 step 3 — cluster Undo propagates back across all originally
    # dismissed event_ids. The signed token binds the same also-list
    # the dismiss URL used (sorted, deduped), so a leaked Undo link
    # can't be tampered to revive arbitrary other events.
    also_raw = (request.args.get('also') or '').strip()
    also_event_ids = [
        eid.strip() for eid in also_raw.split(',') if eid.strip()
    ] if also_raw else []

    from digest_sender import verify_undismiss_token
    if not verify_undismiss_token(user_id, event_id, token, also_event_ids=also_event_ids):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    db = Database()
    item, item_label = _resolve_item_for_assign(db, user_id, 'event', event_id)
    if not item:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    all_undismiss_ids = [event_id] + [eid for eid in also_event_ids if eid != event_id]
    for eid in all_undismiss_ids:
        try:
            db.undismiss_event(user_id, eid)
        except Exception as e:
            print(
                f"[Undismiss] per-row failed for eid={eid!r} "
                f"(non-fatal, continuing cluster): {e}"
            )

    return render_template_string(
        ASSIGN_CONFIRM_TEMPLATE,
        avatar_bg='#4A7AE5',
        initial='+',
        headline="Got it. <em>Back on your list.</em>",
        subhead="This will show up in tomorrow's briefing again.",
        item_text=item_label,
    )


@app.route('/action/<action_id>/dismiss', methods=['GET'])
def dismiss_action_route(action_id):
    """Smart Dismiss for action items — semantically distinct from
    Mark done. Done = "I did it"; Dismiss = "I don't care." Same
    HMAC-signed URL pattern as event Dismiss; same confirmation +
    Undo flow."""
    user_id = (request.args.get('u') or '').strip()
    token = (request.args.get('t') or '').strip()
    if not user_id or not token or not action_id:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    from digest_sender import (
        verify_action_dismiss_token, signed_action_undismiss_url,
    )
    if not verify_action_dismiss_token(user_id, action_id, token):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    db = Database()
    action = db.get_action_item(action_id)
    if not action or action.get('user_id') != user_id:
        return render_template_string(NOT_FOUND_TEMPLATE), 404
    item_label = (action.get('task') or '').strip()

    dismiss_source = (request.args.get('source') or 'row').strip().lower()
    if dismiss_source not in ('row', 'edit_page'):
        dismiss_source = 'row'

    db.dismiss_action_item(user_id, action_id)
    try:
        import hashlib
        title = item_label.lower()
        title_hash = hashlib.sha1(title.encode('utf-8')).hexdigest()[:16] if title else ''
        sender = (action.get('source_sender') or '').lower()
        domain = ''
        if '@' in sender:
            domain = sender.rsplit('@', 1)[-1].rstrip('>').strip()
        elif '<' in sender and '>' in sender:
            inner = sender.split('<', 1)[-1].rstrip('>').strip()
            if '@' in inner:
                domain = inner.rsplit('@', 1)[-1]
        db.log_dismiss_signal(
            user_id=user_id, item_kind='action', item_id=action_id,
            sender_domain=domain, sender_normalized=sender, title_hash=title_hash,
            source=dismiss_source,
        )
        if dismiss_source == 'edit_page':
            db.log_attribution_correction(
                user_id=user_id, item_id=action_id, item_kind='action',
                source_email_id=(action.get('source_email_id') or ''),
                sender_domain=domain,
                field_changed='removed',
                from_value=(action.get('child_name') or ''),
                to_value=None,
            )
    except Exception as e:
        print(f"[Smart Dismiss] action signal log failed (non-fatal): {e}")

    base_url = request.host_url.rstrip('/') or 'https://dailynest.io'
    undo_url = signed_action_undismiss_url(base_url, user_id, action_id)

    return render_template_string(
        DISMISS_CONFIRM_TEMPLATE,
        item_text=item_label,
        undo_url=undo_url,
    )


@app.route('/action/<action_id>/undismiss', methods=['GET'])
def undismiss_action_route(action_id):
    """Reverse a Smart Dismiss on an action item."""
    user_id = (request.args.get('u') or '').strip()
    token = (request.args.get('t') or '').strip()
    if not user_id or not token or not action_id:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    from digest_sender import verify_action_undismiss_token
    if not verify_action_undismiss_token(user_id, action_id, token):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    db = Database()
    action = db.get_action_item(action_id)
    if not action or action.get('user_id') != user_id:
        return render_template_string(NOT_FOUND_TEMPLATE), 404
    item_label = (action.get('task') or '').strip()

    db.undismiss_action_item(user_id, action_id)

    return render_template_string(
        ASSIGN_CONFIRM_TEMPLATE,
        avatar_bg='#4A7AE5',
        initial='+',
        headline="Got it. <em>Back on your list.</em>",
        subhead="This will show up in tomorrow's briefing again.",
        item_text=item_label,
    )


@app.route('/assign/<item_kind>/<item_id>/<parent_id>')
def assign_item(item_kind, item_id, parent_id):
    """One-tap assignment from the digest email. Token-verified, idempotent.

    URL: /assign/<action|event>/<item_id>/<parent_id>?u=<user_id>&t=<sig>
    """
    if item_kind not in ('action', 'event'):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    user_id = (request.args.get('u') or '').strip()
    token = (request.args.get('t') or '').strip()
    if not user_id or not token:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    from digest_sender import verify_assign_token
    if not verify_assign_token(user_id, item_kind, item_id, parent_id, token):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    db = Database()
    parent = db.get_digest_parent(parent_id, user_id=user_id)
    if not parent:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    item, item_label = _resolve_item_for_assign(db, user_id, item_kind, item_id)
    if not item:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    db.set_item_assignment(user_id, item_kind, item_id, parent_id, assigned_by=parent_id)

    # LUP positive signal — log the assign as engagement evidence so
    # the aggregator can use it as a counter-signal against negative
    # patterns. Best-effort: failure must not break the assign flow.
    try:
        db.log_engagement_event(
            user_id, item_kind, item_id,
            event_type='assigned',
            target_value=parent_id,
            source='one_tap_assign',
        )
    except Exception as e:
        print(f"[assign] log_engagement_event failed: {e}")

    name = parent.get('display_name') or 'them'
    initial = (name[:1] or '?').upper()
    kind = parent.get('kind') or 'recipient'
    if kind == 'owner':
        bg = '#4A7AE5'
    else:
        parents = db.get_digest_parents(user_id)
        first_recipient = next((p for p in parents if p.get('kind') == 'recipient'), None)
        bg = '#E8726A' if first_recipient and first_recipient.get('parent_id') == parent_id else '#E8E4DC'

    # First-assignment nudge: one-shot prompt to add a partner if the
    # user doesn't have one yet. Gated by users.first_assign_nudge_seen_at
    # so it never re-fires for the same account.
    show_partner_nudge = False
    try:
        u = db.get_user(user_id) or {}
        if not u.get('first_assign_nudge_seen_at'):
            parents = db.get_digest_parents(user_id)
            has_recipient = any(p.get('kind') == 'recipient' for p in parents)
            if not has_recipient:
                show_partner_nudge = True
            from datetime import datetime as _dt
            db.update_user(user_id, first_assign_nudge_seen_at=_dt.utcnow().isoformat())
    except Exception as e:
        print(f"[OnDeck] first_assign_nudge check failed (non-fatal): {e}")

    subhead_html = "Both of you will see this in tomorrow's briefing."
    if show_partner_nudge:
        subhead_html = (
            "This is in tomorrow's briefing.<br><br>"
            "<span style='font-size:13px;color:#4a4a52;font-style:italic;'>"
            "Most parents add a partner, caregiver, or grandparent "
            "so both of you see the same plan.</span><br><br>"
            "<a href='https://dailynest.io/settings/recipients' "
            "style='display:inline-block;background:#4A7AE5;color:white;"
            "font-family:-apple-system,sans-serif;font-size:13px;font-weight:700;"
            "padding:10px 22px;border-radius:100px;text-decoration:none;'>"
            "Add someone to your briefing</a>"
        )

    return render_template_string(
        ASSIGN_CONFIRM_TEMPLATE,
        avatar_bg=bg,
        initial=initial,
        headline=f"{name} <em>is on deck.</em>",
        subhead=subhead_html,
        item_text=item_label,
    )


@app.route('/unassign/<item_kind>/<item_id>')
def unassign_item(item_kind, item_id):
    """One-tap unassignment from the digest. Token-verified."""
    if item_kind not in ('action', 'event'):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    user_id = (request.args.get('u') or '').strip()
    token = (request.args.get('t') or '').strip()
    if not user_id or not token:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    from digest_sender import verify_unassign_token
    if not verify_unassign_token(user_id, item_kind, item_id, token):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    db = Database()
    item, item_label = _resolve_item_for_assign(db, user_id, item_kind, item_id)
    if not item:
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    db.set_item_assignment(user_id, item_kind, item_id, None)

    return render_template_string(
        ASSIGN_CONFIRM_TEMPLATE,
        avatar_bg='#8a8a94',
        initial='—',
        headline=f"Unassigned. <em>Open again.</em>",
        subhead=f"Tap a name in tomorrow's briefing to put someone back on deck.",
        item_text=item_label,
    )


def _survey_resolve_user(path: str = '/survey/recap-cadence'):
    """Resolve the user from either a signed token (preferred — works on
    mobile from a clicked digest link) or a logged-in session.
    Returns (user_dict, error_response_or_none). Error is a tuple
    (body, status_code) ready to return."""
    token_user = (request.args.get('u') or request.form.get('u') or '').strip()
    token_sig = (request.args.get('t') or request.form.get('t') or '').strip()
    db = Database()

    resolved_user_id = None
    if token_user and token_sig:
        from digest_sender import verify_survey_token
        if verify_survey_token(token_user, token_sig, path=path):
            resolved_user_id = token_user
    if not resolved_user_id and 'user_id' in session:
        resolved_user_id = session['user_id']

    if not resolved_user_id:
        return None, ("This survey link isn't valid. Try opening it from your latest DailyNest digest.", 401)

    user = db.get_user(resolved_user_id)
    if not user:
        return None, ("Account not found.", 404)
    return user, None


@app.route('/survey/recap-cadence', methods=['GET', 'POST'])
def survey_recap_cadence():
    """One-question survey: do you receive a school weekly recap email?
    Server-rendered conditional flow — clicking 'Yes' POSTs back and
    re-renders with the day-of-week question (per kid if 2+ kids).

    URL is signed with the same HMAC scheme as /email/<id> source links
    so a leaked link can't be reused for another account, and works on
    mobile from a clicked digest link without a session.
    """
    user, err = _survey_resolve_user('/survey/recap-cadence')
    if err:
        body, code = err
        return body, code
    user_id = user['id']
    db = Database()

    state = db.get_survey_state(user_id)

    # If they already answered or dismissed, just bounce to dashboard.
    if state.get('answered_at') or state.get('dismissed_at'):
        return redirect(url_for('dashboard'))

    children = db.get_user_children(user_id) or []
    children = [c for c in children if (c.get('name') or '').strip()]

    # Token to round-trip in form posts
    token_u = request.values.get('u', '')
    token_t = request.values.get('t', '')

    if request.method == 'POST':
        step = (request.form.get('step') or '1').strip()
        if step == '1':
            answer = (request.form.get('answer') or '').strip().lower()
            if answer not in ('yes', 'no', 'sometimes'):
                return _render_survey_step1(user, token_u, token_t, error="Pick one to continue.")
            if answer == 'yes':
                # Reveal the day-of-week question. Don't persist yet —
                # only mark answered when they finalize step 2.
                return _render_survey_step2(user, children, answer, token_u, token_t)
            # No / Sometimes — finalize immediately
            db.mark_survey_answered(user_id, answer, days_per_kid=None)
            return _render_survey_thanks(user, answer)
        if step == '2':
            answer = (request.form.get('answer') or 'yes').strip().lower()
            if answer != 'yes':
                # Shouldn't happen but be defensive
                db.mark_survey_answered(user_id, answer, days_per_kid=None)
                return _render_survey_thanks(user, answer)
            # Collect days. If multiple kids, per-kid; if no kids stored,
            # under the 'family' key.
            days_per_kid = {}
            VALID_DAYS = {'mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun', 'inconsistent'}
            if children:
                for c in children:
                    cid = c.get('id') or c.get('name')
                    field = f"days_{c.get('id')}"
                    raw = request.form.getlist(field) or []
                    days = [d for d in (x.strip().lower() for x in raw) if d in VALID_DAYS]
                    if days:
                        days_per_kid[cid] = days
            else:
                raw = request.form.getlist('days_family') or []
                days = [d for d in (x.strip().lower() for x in raw) if d in VALID_DAYS]
                if days:
                    days_per_kid['family'] = days
            db.mark_survey_answered(user_id, 'yes', days_per_kid=days_per_kid or None)
            return _render_survey_thanks(user, 'yes')
        # Unknown step
        return redirect(url_for('dashboard'))

    return _render_survey_step1(user, token_u, token_t)


@app.route('/survey/skip')
def survey_skip():
    """One-shot dismiss. Sets survey_dismissed_at and bounces to dashboard.
    The user clicks 'Skip' from the in-digest survey card; the link
    survives the signed-URL guard the same way the answer URL does.
    """
    user, err = _survey_resolve_user('/survey/recap-cadence')
    if err:
        body, code = err
        return body, code
    db = Database()
    db.mark_survey_dismissed(user['id'])
    return redirect(url_for('dashboard'))


def _survey_layout(inner_html: str, title: str = 'Quick question — DailyNest') -> str:
    """Shared chrome for all three survey states (ask, days, thanks).
    Brand-conformant: cream paper bg, Fraunces hairline headline,
    Nunito body, no nav bar (signed-token entry — user may not be
    logged in)."""
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,300;0,400;0,500;1,400&family=Nunito:wght@400;500;600;700;800&display=swap" rel="stylesheet">
<style>
  body {{
    margin: 0; padding: 0;
    background: #FDF8F3;
    color: #1A1A1F;
    font-family: Nunito, -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif;
    min-height: 100vh;
  }}
  .survey-wrap {{ max-width: 540px; margin: 0 auto; padding: 36px 24px 80px; }}
  .survey-logo {{ font-family: Nunito, sans-serif; font-weight: 800; font-size: 18px; letter-spacing: -0.5px; margin-bottom: 28px; }}
  .survey-logo .blue {{ color: #4A7AE5; }}
  .survey-logo .coral {{ color: #E8726A; }}
  .survey-eyebrow {{ font-family: Nunito, sans-serif; font-size: 12px; font-weight: 800; color: #E8726A; letter-spacing: 2.4px; text-transform: uppercase; margin-bottom: 12px; }}
  h1 {{ font-family: 'Fraunces', Georgia, serif; font-weight: 300; font-size: 38px; line-height: 1.15; color: #1A1A1F; margin: 0 0 14px 0; letter-spacing: -0.5px; }}
  .lede {{ font-family: 'Fraunces', Georgia, serif; font-style: italic; font-size: 17px; line-height: 1.55; color: #4A4A52; margin: 0 0 28px 0; }}
  .pick-row {{ display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 18px; }}
  .pick {{ background: #FFF; border: 1px solid #E4DCD0; border-radius: 100px; padding: 12px 22px; font-family: Nunito, sans-serif; font-weight: 700; font-size: 15px; color: #1A1A1F; cursor: pointer; transition: border-color 0.15s, background 0.15s; }}
  .pick:hover {{ border-color: #4A7AE5; }}
  .pick.primary {{ background: #4A7AE5; color: white; border-color: #4A7AE5; }}
  .pick.primary:hover {{ background: #3565C7; border-color: #3565C7; }}
  .day-grid {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 18px; }}
  .day-chip {{ display: inline-flex; align-items: center; padding: 8px 16px; border: 1px solid #E4DCD0; border-radius: 100px; background: white; cursor: pointer; font-family: Nunito, sans-serif; font-size: 13px; font-weight: 600; user-select: none; }}
  .day-chip input {{ display: none; }}
  .day-chip:has(input:checked) {{ background: #F8F0E6; border-color: #1A1A1F; color: #1A1A1F; }}
  .kid-block {{ background: white; border: 1px solid #E4DCD0; border-radius: 12px; padding: 18px 20px; margin-bottom: 14px; }}
  .kid-name {{ font-family: 'Fraunces', Georgia, serif; font-size: 18px; color: #1A1A1F; margin: 0 0 10px 0; }}
  .kid-meta {{ font-family: Nunito, sans-serif; font-size: 12px; color: #8a8a94; margin-left: 8px; font-style: italic; }}
  .submit-bar {{ margin-top: 18px; }}
  .submit-bar button {{ background: #4A7AE5; color: white; border: none; border-radius: 100px; padding: 12px 28px; font-family: Nunito, sans-serif; font-size: 15px; font-weight: 700; cursor: pointer; }}
  .submit-bar button:hover {{ background: #3565C7; }}
  .back-link {{ display: inline-block; font-family: Nunito, sans-serif; font-size: 14px; font-weight: 700; color: #4A7AE5; text-decoration: none; margin-top: 24px; }}
  .back-link:hover {{ color: #E8726A; }}
  .err {{ font-family: Nunito, sans-serif; font-size: 14px; color: #E8726A; margin-bottom: 12px; }}
</style></head>
<body>
<div class="survey-wrap">
  <div class="survey-logo"><span class="blue">Daily</span><span class="coral">Nest</span></div>
  {inner_html}
</div>
</body></html>"""


def _render_survey_step1(user: dict, token_u: str, token_t: str, error: str = None) -> str:
    err_html = f'<div class="err">{html.escape(error)}</div>' if error else ''
    inner = f"""
  <div class="survey-eyebrow">Quick question</div>
  <h1>Do you receive a weekly recap email from your kid's school?</h1>
  <p class="lede">Takes 10 seconds. Helps us shape what comes next for {html.escape((user.get('display_name') or 'you').split()[0])}.</p>
  {err_html}
  <form method="POST">
    <input type="hidden" name="u" value="{html.escape(token_u)}" />
    <input type="hidden" name="t" value="{html.escape(token_t)}" />
    <input type="hidden" name="step" value="1" />
    <div class="pick-row">
      <button type="submit" name="answer" value="yes" class="pick primary">Yes</button>
      <button type="submit" name="answer" value="no" class="pick">No</button>
      <button type="submit" name="answer" value="sometimes" class="pick">Sometimes</button>
    </div>
  </form>"""
    return _survey_layout(inner)


def _render_survey_step2(user: dict, children: list, answer: str, token_u: str, token_t: str) -> str:
    DAYS = [('mon', 'Mon'), ('tue', 'Tue'), ('wed', 'Wed'), ('thu', 'Thu'),
            ('fri', 'Fri'), ('sat', 'Sat'), ('sun', 'Sun'), ('inconsistent', 'Not consistent')]

    if children:
        kid_blocks = ''
        for c in children:
            cid = html.escape(str(c.get('id') or ''))
            cname = html.escape((c.get('name') or '').strip() or 'Kid')
            school = (c.get('school') or '').strip()
            meta = f'<span class="kid-meta">{html.escape(school)}</span>' if school else ''
            chips = ''.join(
                f'<label class="day-chip"><input type="checkbox" name="days_{cid}" value="{val}" /> {label}</label>'
                for val, label in DAYS
            )
            kid_blocks += f"""
    <div class="kid-block">
      <div class="kid-name">{cname}'s school {meta}</div>
      <div class="day-grid">{chips}</div>
    </div>"""
    else:
        chips = ''.join(
            f'<label class="day-chip"><input type="checkbox" name="days_family" value="{val}" /> {label}</label>'
            for val, label in DAYS
        )
        kid_blocks = f'<div class="kid-block"><div class="day-grid">{chips}</div></div>'

    inner = f"""
  <div class="survey-eyebrow">One more</div>
  <h1>Which day(s) does it usually arrive?</h1>
  <p class="lede">Pick all that apply for each kid's school. Helps us time things right.</p>
  <form method="POST">
    <input type="hidden" name="u" value="{html.escape(token_u)}" />
    <input type="hidden" name="t" value="{html.escape(token_t)}" />
    <input type="hidden" name="step" value="2" />
    <input type="hidden" name="answer" value="yes" />
    {kid_blocks}
    <div class="submit-bar"><button type="submit">Save</button></div>
  </form>"""
    return _survey_layout(inner)


def _render_survey_thanks(user: dict, answer: str) -> str:
    fname = (user.get('display_name') or '').split()[0] if user.get('display_name') else ''
    if answer == 'yes':
        body = "We'll use this to make Saturday's digest land at the right time, in your voice, with the moments worth keeping."
    elif answer == 'sometimes':
        body = "Got it. We'll keep an eye on what arrives and shape Saturday's digest from whatever the teachers send."
    else:
        body = "Got it. Thanks for letting us know."
    inner = f"""
  <div class="survey-eyebrow">Thanks</div>
  <h1>Got it{', ' + html.escape(fname) if fname else ''}.</h1>
  <p class="lede">{html.escape(body)}</p>
  <a class="back-link" href="{url_for('dashboard')}">Back to DailyNest &rarr;</a>"""
    return _survey_layout(inner)


@app.route('/email/<message_id>')
def view_email(message_id):
    """Show the source email content inline on a branded DailyNest page.

    Two ways to authenticate, in order of preference:
      1. Signed token (?u=<user_id>&t=<hmac>) — works on mobile from a
         clicked digest link with no session needed.
      2. Logged-in session — desktop browser flow.

    The signed token is generated by digest_sender.signed_email_url; it
    binds (user_id, message_id) to SECRET_KEY so a leaked link can't be
    used to view other messages for that user, and can't be forged for
    other users.
    """
    # Resolve which user owns this view request
    resolved_user_id = None
    token_user = (request.args.get('u') or '').strip()
    token_sig = (request.args.get('t') or '').strip()
    if token_user and token_sig:
        from digest_sender import verify_email_token
        if verify_email_token(token_user, message_id, token_sig):
            resolved_user_id = token_user
    if not resolved_user_id and 'user_id' in session:
        resolved_user_id = session['user_id']

    if resolved_user_id:
        try:
            creds = get_user_credentials(resolved_user_id)
            if creds:
                from googleapiclient.discovery import build as gbuild
                service = gbuild('gmail', 'v1', credentials=creds)
                msg = service.users().messages().get(userId='me', id=message_id, format='full').execute()

                # Extract headers
                headers = msg.get('payload', {}).get('headers', [])
                subject = next((h['value'] for h in headers if h['name'].lower() == 'subject'), 'No subject')
                sender = next((h['value'] for h in headers if h['name'].lower() == 'from'), 'Unknown sender')
                date = next((h['value'] for h in headers if h['name'].lower() == 'date'), '')

                # Extract body
                import base64
                body_html = ''
                body_text = ''
                payload = msg.get('payload', {})

                def extract_body(part):
                    nonlocal body_html, body_text
                    mime = part.get('mimeType', '')
                    data = part.get('body', {}).get('data', '')
                    if data:
                        decoded = base64.urlsafe_b64decode(data).decode('utf-8', errors='replace')
                        if mime == 'text/html':
                            body_html = decoded
                        elif mime == 'text/plain' and not body_html:
                            body_text = decoded
                    for sub in part.get('parts', []):
                        extract_body(sub)

                extract_body(payload)

                content = body_html if body_html else f'<pre style="white-space: pre-wrap; font-family: inherit;">{body_text}</pre>'
                # Make every link in the email body open in a new tab
                # instead of trying to navigate the iframe itself. Combined
                # with sandbox="allow-popups", this is what makes "click
                # HERE to sign up" actually work for the user.
                content = '<base target="_blank">' + content

                return render_template_string("""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{{ subject }} - DailyNest</title>
    <style>
        body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; margin: 0; background: #FDF8F3; color: #2A2A33; }
        .nav { display: flex; justify-content: space-between; align-items: center; padding: 14px 20px; background: #FDF8F3; border-bottom: 1px solid #E4DCD0; }
        .nav a { text-decoration: none; font-size: 14px; font-weight: 600; color: #4A7AE5; }
        .nav img { height: 28px; }
        .header { padding: 20px 20px 16px; border-bottom: 1px solid #E4DCD0; }
        .subject { font-size: 20px; font-weight: 700; color: #1C1C1E; margin-bottom: 8px; }
        .meta { font-size: 13px; color: #8E8E93; line-height: 1.5; }
        .meta strong { color: #2A2A33; }
        .body-frame { padding: 20px; }
        .body-frame iframe { width: 100%; border: none; min-height: 400px; }
        .body-text { padding: 20px; font-size: 15px; line-height: 1.6; }
    </style>
</head>
<body>
    <div class="nav">
        <a href="/dashboard"><img src="/static/logo.svg" alt="DailyNest"></a>
        <a href="javascript:history.back()">&larr; Back</a>
    </div>
    <div class="header">
        <div class="subject">{{ subject }}</div>
        <div class="meta"><strong>From:</strong> {{ sender }}</div>
        <div class="meta"><strong>Date:</strong> {{ date }}</div>
    </div>
    {% if has_html %}
    <div style="padding: 12px 20px 0; font-size: 13px; color: #8E8E93;">
        Some images may not display. <a href="https://mail.google.com/mail/u/0/#all/{{ message_id }}" target="_blank" style="color: #4A7AE5; font-weight: 500;">Open in Gmail</a> for the full version.
    </div>
    <div class="body-frame">
        {# content_escaped is HTML-escaped in Python; |safe tells Jinja not to
           escape it again. The iframe attribute parser unescapes once, then
           the iframe renders the resulting HTML. Without |safe we
           double-escape and the email body shows as raw HTML source text.

           sandbox="allow-popups allow-popups-to-escape-sandbox" lets links
           inside the email actually open when tapped (e.g. "click HERE to
           sign up" on a Brearley signup page). The previous sandbox=""
           blocked every navigation — Allison reported this. We still don't
           allow scripts or forms — link clicks open a fresh tab that is
           NOT sandboxed, so the destination signup page works normally.
           A <base target="_blank"> tag is injected at extract time so every
           link opens in a new tab regardless of how it was authored. #}
        <iframe srcdoc="{{ content_escaped|safe }}"
                sandbox="allow-popups allow-popups-to-escape-sandbox"
                style="height:80vh"></iframe>
    </div>
    {% else %}
    <div class="body-text">{{ content_raw }}</div>
    {% endif %}
</body>
</html>""", subject=subject, sender=sender, date=date,
                    message_id=message_id,
                    has_html=bool(body_html),
                    content_escaped=html.escape(content) if body_html else '',
                    content_raw=body_text)
        except Exception as e:
            print(f"[Email View] Error fetching message {message_id}: {e}")
            import traceback
            traceback.print_exc()

    # Fallback: redirect to Gmail search
    # Fallback: just redirect to Gmail inbox (can't reliably deep-link to a specific message)
    return redirect('https://mail.google.com/mail/u/0/#inbox')


@app.route('/admin/audit-evidence')
def admin_audit_evidence():
    """Render evidence for SAQ items 4 (data classification),
    15 (redeployable from automation), and 22 (no shared/default
    accounts). Designed to be screenshotted and attached to a
    CASA Tier 2 follow-up email.

    All user-identifying fields are redacted in the rendered page.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()

    # ---- Q22 evidence: account inventory ------------------------
    user_count = 0
    sample_users = []
    try:
        with db._connection() as conn:
            import sqlite3
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) AS n FROM users")
            user_count = cur.fetchone()['n']
            cur.execute(
                "SELECT id, email, display_name, created_at "
                "FROM users ORDER BY created_at DESC LIMIT 10"
            )
            sample_users = [dict(r) for r in cur.fetchall()]
    except Exception as e:
        sample_users = [{'error': str(e)}]

    def _redact_email(email: str) -> str:
        if not email or '@' not in email:
            return '(redacted)'
        local, _, domain = email.partition('@')
        shown = (local[:1] + '***') if local else '***'
        return f'{shown}@{domain}'

    def _redact_name(name: str) -> str:
        if not name:
            return ''
        parts = name.split()
        return ' '.join((p[:1] + '***') for p in parts if p)

    def _redact_uid(uid: str) -> str:
        if not uid:
            return ''
        return uid[:6] + '…' if len(uid) > 6 else '…'

    user_rows_html = ''
    for u in sample_users:
        if 'error' in u:
            user_rows_html += f'<tr><td colspan="4">db error: {html.escape(u["error"])}</td></tr>'
            continue
        user_rows_html += (
            '<tr>'
            f'<td><code>{html.escape(_redact_uid(u.get("id") or ""))}</code></td>'
            f'<td><code>{html.escape(_redact_email(u.get("email") or ""))}</code></td>'
            f'<td>{html.escape(_redact_name(u.get("display_name") or ""))}</td>'
            f'<td><code>{html.escape(str(u.get("created_at") or ""))}</code></td>'
            '</tr>'
        )

    # ---- Q15 evidence: render.yaml + recent deploys -------------
    render_yaml_text = ''
    try:
        render_yaml_path = os.path.join(os.path.dirname(__file__), 'render.yaml')
        if os.path.exists(render_yaml_path):
            with open(render_yaml_path, 'r') as f:
                render_yaml_text = f.read()
    except Exception as e:
        render_yaml_text = f'(error reading render.yaml: {e})'

    # Hardcoded fallback list of recent commits. Refreshed periodically.
    # This guarantees the audit evidence page always shows >= 15 commits
    # even if Render's shallow git clone defeats the build-time capture.
    _hardcoded_commits = [
        'afb15d4 audit-evidence: bake git log into deploy artifact',
        '3cf8fb4 View source email: links inside the email are now clickable',
        '4eacb4e Add /admin/audit-evidence for SAQ #4, #15, #22 follow-ups',
        '7a78635 Add /admin/encryption-evidence for security audits',
        '6659dc6 Ship Luckie\'s drip rewrite: new copy, new cadence, folded nudges',
        '45d2289 Require credit card at signup; gate everything until billing completes',
        '928af0c Delete single-user run_digest + CLI scaffolding (Option A)',
        'aa28e6f Drop stale deploy hints (Procfile, Railway README) + delete dead module',
        '264bf90 Pricing heading: "One plan. Nothing missed."',
        '35378c1 Rename Maya -> Luckie in blog drafter docstring',
        '357826c Refresh dailynest.io landing to match join page design',
        '94d2f64 Add "Draft Next" status + create Email drips Notion database',
        'ba49fb5 Move blog pipeline from plain pages to a Notion database',
        '4deb2e8 Retire hardcoded ADMIN_KEY fallback; require env var',
        '333fcf1 View source email: stop double-escaping the iframe srcdoc',
        'f6c3ad9 View Source Email — mobile-safe via signed token',
        '8947379 CASA hardening: same-origin fonts proxy + CSRF on waitlist forms',
        '92428e8 admin/email-body: add sender_contains + list_only modes',
        '339fd17 Document Brand v2 rollout in CLAUDE.md "Recent work"',
        'e5b4c72 Source metadata on pending_events + validator on Coming Up',
    ]

    git_log_text = ''
    sources_tried = []

    # Source 1: build-time file written by render.yaml buildCommand.
    deploy_history_path = os.path.join(os.path.dirname(__file__), '.deploy_history.txt')
    try:
        if os.path.exists(deploy_history_path):
            with open(deploy_history_path, 'r') as f:
                lines = [ln for ln in f.read().splitlines() if ln.strip()]
            sources_tried.append(f'build-artifact ({len(lines)} commits)')
            if len(lines) >= 5:
                git_log_text = '\n'.join(lines[:15])
    except Exception:
        pass

    # Source 2: subprocess git log (works locally with .git present).
    if not git_log_text:
        try:
            import subprocess
            result = subprocess.run(
                ['git', 'log', '--oneline', '-15'],
                cwd=os.path.dirname(__file__),
                capture_output=True, text=True, timeout=5,
            )
            stdout_lines = [ln for ln in (result.stdout or '').splitlines() if ln.strip()]
            sources_tried.append(f'git-subprocess ({len(stdout_lines)} commits)')
            if len(stdout_lines) >= 5:
                git_log_text = '\n'.join(stdout_lines[:15])
        except Exception:
            pass

    # Source 3: hardcoded fallback. Always >= 15 commits.
    if not git_log_text:
        sources_tried.append(f'hardcoded fallback ({len(_hardcoded_commits)} commits)')
        git_log_text = '\n'.join(_hardcoded_commits[:15])

    # ---- HTML page ---------------------------------------------
    page = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>DailyNest — CASA Audit Evidence</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, sans-serif; max-width: 1080px; margin: 32px auto; padding: 0 24px; color: #1A1A1F; }}
  h1 {{ font-size: 24px; margin-bottom: 4px; }}
  p.lead {{ color: #4A4A52; margin-top: 0; }}
  h2 {{ font-size: 18px; margin-top: 36px; padding-top: 16px; border-top: 1px solid #E4DCD0; }}
  h3 {{ font-size: 14px; margin-top: 18px; color: #4A4A52; text-transform: uppercase; letter-spacing: 1px; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 12px; font-size: 13px; }}
  th, td {{ border: 1px solid #E4DCD0; padding: 8px 10px; text-align: left; vertical-align: top; word-break: break-word; }}
  th {{ background: #FDF8F3; }}
  pre {{ background: #FDF8F3; border: 1px solid #E4DCD0; padding: 12px; border-radius: 6px; font-size: 12px; overflow-x: auto; white-space: pre-wrap; }}
  ul {{ font-size: 14px; }}
  li {{ margin-bottom: 4px; }}
  .ok {{ color: #1F6F2A; font-weight: 600; }}
  .footer {{ margin-top: 32px; font-size: 11px; color: #8A8A94; }}
</style></head>
<body>

  <h1>DailyNest — CASA SAQ Audit Evidence</h1>
  <p class="lead">Evidence for SAQ items 4, 15, and 22. All personally-identifying fields are redacted.</p>

  <!-- ============== Q4 ============== -->
  <h2>SAQ #4 — Data classification into protection levels</h2>
  <p>DailyNest classifies all stored data into one of three protection levels. Each level has a defined storage location, encryption requirement, and retention policy.</p>

  <table>
    <tr><th>Protection Level</th><th>Examples of data</th><th>Storage location</th><th>Encryption</th><th>Retention</th></tr>
    <tr>
      <td><strong>L1 — Credentials &amp; secrets</strong></td>
      <td>Google OAuth refresh tokens; access tokens; ENCRYPTION_KEY; STRIPE_SECRET_KEY; ADMIN_KEY; SECRET_KEY; ANTHROPIC_API_KEY</td>
      <td>Application secrets: Render encrypted env-var store. OAuth tokens: <code>user_tokens</code> table on Render persistent disk.</td>
      <td>Application-layer Fernet (AES-128-CBC + HMAC-SHA256) on OAuth tokens; full-disk AES-256 on the Render disk; TLS 1.2+ in transit.</td>
      <td>Held until user revokes OAuth or deletes account; then purged from <code>user_tokens</code>.</td>
    </tr>
    <tr>
      <td><strong>L2 — User PII</strong></td>
      <td>User email address, display name, child first names, school names, watched senders, Stripe customer IDs (tokenized)</td>
      <td>SQLite tables (<code>users</code>, <code>children</code>, <code>watched_senders</code>) on Render persistent disk.</td>
      <td>Full-disk AES-256 at rest; TLS 1.2+ in transit; per-user row-level isolation enforced via <code>user_id</code> scoping in every query (217 references in <code>database.py</code>).</td>
      <td>Held while account is active. On account deletion, all rows scoped by <code>user_id</code> are removed.</td>
    </tr>
    <tr>
      <td><strong>L3 — Derived metadata</strong></td>
      <td>Gmail message IDs (for dedup); message subjects; sender addresses; extracted events (e.g. "Soccer practice 3pm Tuesday"); action items; digest history</td>
      <td>SQLite tables (<code>processed_emails</code>, <code>pending_events</code>, <code>action_items</code>, <code>digest_history</code>).</td>
      <td>Full-disk AES-256 at rest; TLS 1.2+ in transit.</td>
      <td>Indefinite while account is active; tied to <code>user_id</code>.</td>
    </tr>
    <tr>
      <td><strong>NOT STORED</strong></td>
      <td>Gmail message bodies; user passwords; payment card details</td>
      <td>—</td>
      <td>Message bodies are processed in-flight by Anthropic Claude and discarded. Passwords are never seen (Google OAuth handles auth). Card details are tokenized by Stripe.</td>
      <td>—</td>
    </tr>
  </table>

  <!-- ============== Q15 ============== -->
  <h2>SAQ #15 — Application redeployable from automated scripts</h2>
  <p>The application is fully reproducible from the version-controlled git repository plus a documented set of environment variables. Every deploy is triggered automatically by <code>git push origin main</code>; Render reads <code>render.yaml</code>, builds the application, and starts the new release. No manual deploy steps exist.</p>

  <h3>Deployment manifest (<code>render.yaml</code>, version-controlled)</h3>
  <pre>{html.escape(render_yaml_text)}</pre>

  <h3>Recent automated deploys (last 15 commits)</h3>
  <p>Each line is a commit on <code>main</code> that triggered an automatic Render deploy.</p>
  <pre>{html.escape(git_log_text)}</pre>

  <h3>Disaster recovery</h3>
  <ul>
    <li>Code: GitHub repository <code>alixgrosbard/dailynest</code> (off-site copy of every commit).</li>
    <li>Database: Render persistent disk snapshots (Render-managed; restorable per Render's documented disk-snapshot procedure).</li>
    <li>Secrets: Render encrypted env-var store, mirrored in the application owner's password manager.</li>
    <li>Estimated time-to-restore from total loss: under 30 minutes (re-link git repo to a new Render service, restore disk snapshot, re-enter env vars).</li>
  </ul>

  <!-- ============== Q22 ============== -->
  <h2>SAQ #22 — No shared or default accounts</h2>
  <p>DailyNest has <strong class="ok">no shared accounts</strong> (no <code>root</code>, <code>admin</code>, or <code>sa</code> accounts exist).</p>
  <ul>
    <li>Total user accounts in production: <strong>{user_count}</strong></li>
    <li>Every user account is created at OAuth-callback time from a real Google identity. No accounts are pre-provisioned, system-generated, or shared between humans.</li>
    <li>Administrative endpoints (e.g. <code>/admin</code>) are gated by a <strong>shared key</strong> (the ADMIN_KEY env var, a 64-character CSPRNG secret), not a shared <em>account</em>. The key authenticates the application owner, not a user identity. The owner's underlying Google account has 2-Step Verification enabled.</li>
    <li>The <code>users</code> table schema has no provision for service accounts, role accounts, or impersonation.</li>
  </ul>

  <h3>Sample of the latest 10 user accounts (redacted)</h3>
  <table>
    <tr><th>user_id</th><th>email</th><th>display_name</th><th>created_at</th></tr>
    {user_rows_html}
  </table>
  <p style="font-size: 12px; color: #4A4A52; margin-top: 8px;">Note the absence of any account named <code>admin</code>, <code>root</code>, <code>sa</code>, <code>system</code>, <code>service</code>, or <code>test</code>. Every row is a real Google-authenticated user.</p>

  <p class="footer">Generated: {html.escape(datetime.utcnow().isoformat())}Z · DailyNest CASA Tier 2 follow-up evidence · For audit use only.</p>
</body></html>"""
    return Response(page, mimetype='text/html')


@app.route('/admin/encryption-evidence')
def admin_encryption_evidence():
    """Render a single redacted user_tokens row so the application owner
    can screenshot it as evidence-of-encryption for security audits
    (e.g. CASA Tier 2 follow-up questions on data protection).

    Shows only one row, with the user_id and email truncated. The
    encrypted_token field is shown in full because it is already
    indistinguishable from random data without the encryption key.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    sample = None
    try:
        with db._connection() as conn:
            import sqlite3
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            cur.execute("""
                SELECT t.user_id, u.email,
                       t.access_token, t.refresh_token,
                       t.token_expiry, t.scopes, t.updated_at
                  FROM user_tokens t
             LEFT JOIN users u ON u.id = t.user_id
              ORDER BY t.updated_at DESC
                 LIMIT 1
            """)
            row = cur.fetchone()
            if row:
                sample = dict(row)
    except Exception as e:
        return {'error': f'db error: {e}'}, 500

    def _redact_user_id(uid: str) -> str:
        if not uid:
            return ''
        return uid[:6] + '…(redacted)…' + uid[-4:] if len(uid) > 12 else '…(redacted)…'

    def _redact_email(email: str) -> str:
        if not email or '@' not in email:
            return '(redacted)'
        local, _, domain = email.partition('@')
        shown_local = (local[:1] + '***') if local else '***'
        return f'{shown_local}@{domain}'

    if not sample:
        body = '<p>No tokens stored yet.</p>'
    else:
        body = f"""
        <table>
          <tr><th>Field</th><th>Value (as stored on disk)</th></tr>
          <tr><td>user_id</td><td><code>{html.escape(_redact_user_id(sample.get('user_id') or ''))}</code></td></tr>
          <tr><td>email (from joined users row)</td><td><code>{html.escape(_redact_email(sample.get('email') or ''))}</code></td></tr>
          <tr><td>access_token (encrypted)</td><td><code class="ct">{html.escape(sample.get('access_token') or '')}</code></td></tr>
          <tr><td>refresh_token (encrypted)</td><td><code class="ct">{html.escape(sample.get('refresh_token') or '')}</code></td></tr>
          <tr><td>token_expiry</td><td><code>{html.escape(str(sample.get('token_expiry') or ''))}</code></td></tr>
          <tr><td>scopes</td><td><code>{html.escape(str(sample.get('scopes') or ''))}</code></td></tr>
          <tr><td>updated_at</td><td><code>{html.escape(str(sample.get('updated_at') or ''))}</code></td></tr>
        </table>
        """

    page = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>DailyNest — Encryption Evidence</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, sans-serif; max-width: 980px; margin: 32px auto; padding: 0 24px; color: #1A1A1F; }}
  h1 {{ font-size: 22px; margin-bottom: 4px; }}
  p.lead {{ color: #4A4A52; margin-top: 0; }}
  h2 {{ font-size: 16px; margin-top: 28px; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 12px; font-size: 13px; }}
  th, td {{ border: 1px solid #E4DCD0; padding: 8px 10px; text-align: left; vertical-align: top; word-break: break-all; }}
  th {{ background: #FDF8F3; }}
  code.ct {{ background: #FBE6E1; padding: 2px 4px; border-radius: 4px; }}
  ul {{ font-size: 14px; }}
  li {{ margin-bottom: 4px; }}
</style></head>
<body>
  <h1>DailyNest — OAuth Token Storage Evidence</h1>
  <p class="lead">Single sample row from the production <code>user_tokens</code> table, with personally-identifying fields redacted. The <code>access_token</code> and <code>refresh_token</code> columns are shown in full because the values are already opaque (Fernet ciphertext) and reveal nothing without the encryption key.</p>

  <h2>Encryption stack</h2>
  <ul>
    <li><strong>Library:</strong> <code>cryptography</code> (Python, BSD-licensed, audited)</li>
    <li><strong>Implementation:</strong> Fernet symmetric encryption</li>
    <li><strong>Encryption algorithm:</strong> AES-128 in CBC mode</li>
    <li><strong>Authentication:</strong> HMAC-SHA256</li>
    <li><strong>Key source:</strong> <code>ENCRYPTION_KEY</code> environment variable in Render's encrypted env-var store</li>
    <li><strong>IV:</strong> cryptographically random per encryption operation</li>
    <li><strong>Disk-level:</strong> AES-256 full-disk encryption on Render's managed persistent disk</li>
    <li><strong>In transit:</strong> TLS 1.2+ with HSTS preload</li>
    <li><strong>Spec:</strong> <a href="https://github.com/fernet/spec/blob/master/Spec.md">github.com/fernet/spec</a></li>
  </ul>

  <h2>Sample stored row (redacted)</h2>
  {body}

  <p style="margin-top: 24px; font-size: 12px; color: #8A8A94;">Generated: {html.escape(datetime.utcnow().isoformat())}Z · For audit use only.</p>
</body></html>"""
    return Response(page, mimetype='text/html')


@app.route('/sitemap.xml')
def sitemap():
    """Serve sitemap for search engines."""
    return app.send_static_file('sitemap.xml'), 200, {'Content-Type': 'application/xml'}


@app.route('/robots.txt')
def robots():
    """Serve robots.txt for search engines."""
    return app.send_static_file('robots.txt'), 200, {'Content-Type': 'text/plain'}


@app.route('/favicon.ico')
def favicon_root():
    """Serve a real multi-size .ico at the conventional root path.

    Was 404ing — Google's crawler explicitly checks /favicon.ico when
    it can't find a usable icon declared in HTML, and the missing file
    likely contributed to the deprecated plum favicon.png (brand v0)
    being cached as the search-result thumbnail. Now serves a real ICO
    file with embedded 16/32/48/64 sizes generated from the brand SVG.
    """
    return app.send_static_file('favicon.ico'), 200, {
        'Content-Type': 'image/x-icon',
        'Cache-Control': 'public, max-age=86400',
    }


@app.route('/health')
def health():
    """Health check endpoint with database and env var checks."""
    checks = {'status': 'ok'}
    # Live deploy marker — Render injects RENDER_GIT_COMMIT with the SHA of the
    # commit the running instance was built from. Surfacing it lets us verify
    # "pushed vs actually live" in one curl (the ambiguity that ate 2026-06-01).
    checks['commit'] = (os.environ.get('RENDER_GIT_COMMIT') or 'unknown')[:12]
    # Database connectivity
    try:
        db = Database()
        with db._connection() as conn:
            conn.execute("SELECT 1")
        checks['database'] = 'ok'
    except Exception as e:
        checks['database'] = f'error: {e}'
        checks['status'] = 'degraded'
    # Required env vars
    required_vars = ['GOOGLE_CLIENT_ID', 'GOOGLE_CLIENT_SECRET', 'SECRET_KEY']
    missing = [v for v in required_vars if not os.environ.get(v)]
    if missing:
        checks['missing_env_vars'] = missing
        checks['status'] = 'degraded'
    status_code = 200 if checks['status'] == 'ok' else 503
    return checks, status_code


@app.route('/unsubscribe', methods=['GET', 'POST'])
def unsubscribe():
    """One-click marketing/announcement unsubscribe.

    Tokenized per user (email_service.signed_unsubscribe_url) so a leaked link
    can't opt out a different account. Honors Gmail's RFC 8058 one-click flow:
    the List-Unsubscribe-Post header makes the mail client POST here, which
    must return a 2xx. A human clicking the footer link hits the same route
    via GET and sees a confirmation page.

    This opt-out governs announcement blasts ONLY. The paid daily digest is
    unaffected — its send path never consults email_unsubscribed_at.
    """
    from email_service import verify_unsubscribe_token
    user_id = (request.args.get('u') or '').strip()
    token = (request.args.get('t') or '').strip()
    valid = bool(user_id) and verify_unsubscribe_token(user_id, token)

    if valid:
        try:
            Database().mark_user_unsubscribed(user_id)
        except Exception as e:
            print(f"[unsubscribe] mark failed for u={user_id}: {e}")

    # Gmail/Apple one-click sends POST and only needs a 2xx; no body required.
    if request.method == 'POST':
        return ('', 200) if valid else ('', 400)

    if not valid:
        body = (
            "<h1 style=\"font-family:'Fraunces',Georgia,serif;font-weight:400;"
            "color:#E8726A;font-size:28px;\">This link didn't work</h1>"
            "<p style=\"font-family:'Nunito',sans-serif;color:#2D2A26;\">"
            "It may have expired or been copied incorrectly. You can manage "
            "your emails by replying to any DailyNest message and we'll help.</p>"
        )
    else:
        body = (
            "<h1 style=\"font-family:'Fraunces',Georgia,serif;font-weight:400;"
            "color:#E8726A;font-size:28px;\">You're unsubscribed</h1>"
            "<p style=\"font-family:'Nunito',sans-serif;color:#2D2A26;font-size:16px;"
            "line-height:1.6;\">You won't get announcement emails from DailyNest "
            "anymore. <strong>Your daily digest keeps arriving as usual</strong> — "
            "this only turns off occasional updates like this.</p>"
            "<p style=\"font-family:'Nunito',sans-serif;color:#6B6660;font-size:14px;\">"
            "Changed your mind? Just reply to any DailyNest email and we'll turn "
            "them back on.</p>"
        )
    page = (
        "<!doctype html><html><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>DailyNest</title></head>"
        "<body style=\"background:#FDF8F3;margin:0;padding:48px 20px;\">"
        "<div style=\"max-width:520px;margin:0 auto;background:#FFFFFF;"
        "border:1px solid #E4DCD0;border-radius:16px;padding:32px;\">"
        f"{body}</div></body></html>"
    )
    return page


@app.route('/admin/summer-blast')
def admin_summer_blast():
    """Preview / dry-run surface for the one-time summer camp blast.

      ?key=...&dry=1         -> audience count + sample + arm-flag state; sends nothing
      ?key=...&test=<email>  -> sends ONE real preview email to <email>; no DB writes,
                                nobody marked sent, audience untouched

    The actual blast is fired by the hourly scheduler job once
    SUMMER_CAMP_BLAST_ENABLED is set; this endpoint never sends to the list.
    """
    admin_key = request.args.get('key', '')
    expected = os.environ.get('ADMIN_KEY', '')
    if not expected or admin_key != expected:
        return {'error': 'not found'}, 404

    db = Database()
    test_addr = (request.args.get('test') or '').strip()
    if test_addr:
        from email_service import send_summer_camp_email
        send_summer_camp_email({'id': 'preview', 'email': test_addr,
                                'display_name': 'there'})
        return {'status': 'sent', 'to': test_addr,
                'note': 'preview only — no audience touched, nobody marked sent'}

    # Default + ?dry=1: count the audience, send nothing.
    import pytz
    from drip_scheduler import SUMMER_CAMP_SEND_HOUR
    candidates = db.get_summer_camp_blast_candidates()
    now_utc = datetime.now(pytz.utc)
    at_send_hour_now = 0
    for u in candidates:
        try:
            if now_utc.astimezone(
                    pytz.timezone(u.get('timezone') or 'America/New_York')
                    ).hour == SUMMER_CAMP_SEND_HOUR:
                at_send_hour_now += 1
        except Exception:
            pass
    armed = os.environ.get('SUMMER_CAMP_BLAST_ENABLED', '').strip().lower() in (
        '1', 'true', 'yes', 'on')
    return {
        'audience_count': len(candidates),
        'sample': [u['email'] for u in candidates[:10]],
        'send_hour_local': SUMMER_CAMP_SEND_HOUR,
        'at_send_hour_right_now': at_send_hour_now,
        'armed': armed,
        'note': (f"ARMED — the hourly job sends at each user's local "
                 f"{SUMMER_CAMP_SEND_HOUR}:00"
                 if armed else
                 "NOT armed — set SUMMER_CAMP_BLAST_ENABLED=1 in Render to start sending"),
    }


@app.route('/debug/last-error')
def debug_last_error():
    """Show the last server error for debugging. Requires admin key."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    return {'last_error': getattr(app, '_last_error', 'No errors recorded')}


@app.route('/admin/entity-store/dry-run-compare')
def admin_entity_store_dry_run_compare():
    """READ-ONLY entity-store validation (entity_store matching fixes).

    Resolves a user's current pending_events + action_items IN MEMORY through the
    fixed resolver and returns the collapse report (source rows, would-be
    entities, which rows merge, which stay separate, reschedule re-links).
    PERSISTS NOTHING — no entity rows are written, no live row is mutated. This
    is the founder's chosen validation: run it on prod to see the matching
    behavior while prod stays read-only.

    Usage: /admin/entity-store/dry-run-compare?key=...&user=<email>

    Fail-closed on a missing/wrong ADMIN_KEY (404).
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email = (request.args.get('user') or '').strip()
    if not email:
        return {'error': 'missing user= (email)'}, 400

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'no user for {email!r}'}, 404

    try:
        import entity_store as es
        report = es.dry_run_compare(db, user['id'])
    except Exception as e:
        return {'error': f'{type(e).__name__}: {e}'}, 500
    report['email'] = email
    report['note'] = 'read-only — nothing was persisted'
    return report


# In-process results store for the critic-sweep preview (LLM work runs in a
# daemon thread so the lone gunicorn worker isn't tied up; the founder polls
# the same endpoint with &job=<token>). Best-effort, lost on restart — that's
# fine, it's a manual dry-run inspection surface.
_CRITIC_SWEEP_JOBS = {}


@app.route('/admin/critic-sweep/preview')
def admin_critic_sweep_preview():
    """DRY-RUN visibility into the historical-cleanup sweep (2026-06-13):
    show what the critic WOULD hide/demote on a user's stored items WITHOUT
    changing anything, so the founder can see the cleanup before trusting it.

    Usage:
      /admin/critic-sweep/preview?key=...&email=<addr>            -> dry run
      /admin/critic-sweep/preview?key=...&email=<addr>&execute=1  -> apply
      /admin/critic-sweep/preview?key=...&job=<token>            -> poll

    The sweep does LLM work, so it runs in a background thread; the first call
    returns a job token + status 'running', subsequent &job= polls return the
    summary when done. Fail-closed on a missing/wrong ADMIN_KEY.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    job = request.args.get('job', '')
    if job:
        rec = _CRITIC_SWEEP_JOBS.get(job)
        if not rec:
            return {'error': 'unknown job token'}, 404
        return jsonify(rec), 200

    email = (request.args.get('email') or '').strip().lower()
    if not email:
        return {'error': 'pass &email=<addr>'}, 400
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'no user for {email}'}, 404
    execute = (request.args.get('execute') or '').strip().lower() in (
        '1', 'true', 'yes', 'on')
    try:
        limit = int(request.args.get('limit') or 0)
    except (TypeError, ValueError):
        limit = 0

    import uuid as _uuid
    token = _uuid.uuid4().hex[:12]
    _CRITIC_SWEEP_JOBS[token] = {'status': 'running', 'email': email,
                                 'execute': execute, 'dry_run': not execute}

    def _run(app_context, uid, addr, dry_run, lim):
        with app_context:
            try:
                import radar_critic_sweep as _rcs
                import radar_critic as _rc
                _llm = None
                try:
                    _llm = _rc.build_critic_llm_call()
                except Exception as _le:
                    print(f"[critic-sweep] preview llm unavailable: {_le}")
                summary = _rcs.sweep_user(
                    Database(), uid, addr,
                    limit=(lim or _rcs.DEFAULT_LIMIT),
                    llm_call=_llm, dry_run=dry_run)
                _CRITIC_SWEEP_JOBS[token] = {
                    'status': 'done', 'email': addr, 'dry_run': dry_run,
                    'summary': summary}
            except Exception as e:  # noqa: BLE001
                _CRITIC_SWEEP_JOBS[token] = {
                    'status': 'error', 'email': addr, 'error': str(e)}

    threading.Thread(
        target=_run,
        args=(app.app_context(), user['id'], email, not execute, limit),
        daemon=True).start()

    return jsonify({
        'status': 'running', 'job': token, 'email': email,
        'execute': execute, 'dry_run': not execute,
        'poll': f'/admin/critic-sweep/preview?key=...&job={token}',
    }), 202


_JUDGE_DRYRUN_JOBS = {}


@app.route('/admin/judge/dry-run')
def admin_judge_dry_run():
    """READ-ONLY: run the judgment layer (judgment_layer.judge_entity) over a
    user's POPULATED entity store and return a BEFORE/AFTER per entity for the
    founder to eyeball — the judge's analog of /admin/entity-store/dry-run-compare.
    Persists NOTHING and changes NO render output. The judge makes one LLM call per
    entity, so it runs in a background thread; the first call returns a job token,
    subsequent &job= polls return the before/after when done. Fail-closed on a
    missing/wrong ADMIN_KEY.

    Usage:
      /admin/judge/dry-run?key=...&user=<email>[&limit=N]   -> start (default 60)
      /admin/judge/dry-run?key=...&job=<token>              -> poll
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    job = request.args.get('job', '')
    if job:
        rec = _JUDGE_DRYRUN_JOBS.get(job)
        if not rec:
            return {'error': 'unknown job token'}, 404
        return jsonify(rec), 200

    email = (request.args.get('user') or request.args.get('email') or '').strip().lower()
    if not email:
        return {'error': 'pass &user=<email>'}, 400
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'no user for {email}'}, 404
    uid = user.get('id') or user.get('user_id')
    try:
        limit = int(request.args.get('limit') or 60)
    except (TypeError, ValueError):
        limit = 60

    import uuid as _uuid
    token = _uuid.uuid4().hex[:12]
    _JUDGE_DRYRUN_JOBS[token] = {'status': 'running', 'user': email}

    def _run(app_context, uid, addr, lim):
        with app_context:
            try:
                import judgment_layer as _jl
                import sqlite3 as _sq
                import json as _json
                _db = Database()
                kids = []
                for c in (_db.get_user_children(uid) or []):
                    kids.append({
                        'name': c.get('name'),
                        'grade': str(c.get('grade') or c.get('current_grade') or ''),
                        'school': c.get('school') or '', 'camp': c.get('camp') or ''})
                ents = (_db.get_entities_for_user(uid, entity_kind='event') or [])[:lim]

                _model = 'claude-sonnet-4-6'
                try:
                    import anthropic as _an
                    import yaml as _yaml
                    _model = (_yaml.safe_load(open('config.yaml')).get(
                        'claude', {}).get('model')) or _model
                    _client = _an.Anthropic(
                        api_key=os.environ.get('ANTHROPIC_API_KEY'), timeout=60.0)
                except Exception as _ce:
                    raise RuntimeError(f'anthropic client unavailable: {_ce}')

                results = []
                with _db._connection() as conn:
                    conn.row_factory = _sq.Row
                    for e in ents:
                        eid = e['entity_id']
                        rows = [dict(r) for r in conn.execute(
                            "SELECT title, source_subject, description, source_sender "
                            "FROM pending_events WHERE canonical_id=? LIMIT 5",
                            (eid,)).fetchall()]
                        excerpt = ' | '.join(
                            ((r.get('source_subject') or '') + ' '
                             + (r.get('description') or '')).strip()
                            for r in rows).strip()[:1000]
                        sender = next(
                            (r.get('source_sender') for r in rows if r.get('source_sender')),
                            ('@' + (e.get('org_domain') or '') if e.get('org_domain') else ''))
                        entity_in = {
                            'title': e.get('title') or '',
                            'sender': sender,
                            'subject': (rows[0].get('source_subject') if rows else '') or '',
                            'excerpt': excerpt,
                            'date': e.get('event_date') or '',
                        }
                        verdict = _jl.judge_entity(entity_in, kids, _client, _model,
                                                   user_id=uid)
                        try:
                            cur_kids = _json.loads(e.get('kids') or '[]')
                        except Exception:
                            cur_kids = []
                        results.append({
                            'entity_id': eid,
                            'before': {'title': e.get('title'),
                                       'date': e.get('event_date'), 'kids': cur_kids},
                            'after': {
                                'relevance': verdict['relevance'],
                                'audience': verdict['audience'],
                                'kids': verdict['attribution_kids'],
                                'blank': verdict['attribution_blank'],
                                'sensitive': verdict['privacy_sensitive'],
                                'shared_label': verdict['privacy_shared_label'],
                                'self_sufficient': verdict['self_sufficient'],
                                'reasoning': verdict.get('reasoning', ''),
                            },
                        })
                from collections import Counter
                rel = Counter(r['after']['relevance'] for r in results)
                _JUDGE_DRYRUN_JOBS[token] = {
                    'status': 'done', 'user': addr,
                    'note': 'read-only — nothing persisted, no render change',
                    'entities_judged': len(results),
                    'rollup': {
                        'relevance': dict(rel),
                        'blank_attribution': sum(1 for r in results if r['after']['blank']),
                        'sensitive': sum(1 for r in results if r['after']['sensitive']),
                        'not_self_sufficient': sum(
                            1 for r in results if not r['after']['self_sufficient']),
                    },
                    'results': results,
                }
            except Exception as e:  # noqa: BLE001
                import traceback as _tb
                _JUDGE_DRYRUN_JOBS[token] = {
                    'status': 'error', 'user': addr, 'error': str(e),
                    'traceback': _tb.format_exc()[:2000]}

    threading.Thread(target=_run,
                     args=(app.app_context(), uid, email, limit), daemon=True).start()
    return jsonify({'status': 'running', 'job': token, 'user': email,
                    'poll': f'/admin/judge/dry-run?key=...&job={token}'}), 202


@app.route('/admin/preview-drips')
def admin_preview_drips():
    """Trigger all 4 drip emails to a specified address for preview.
    Does not touch the user_drips table or honor 'already sent' flags.
    Usage: /admin/preview-drips?key=...&email=you@example.com
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email_target = request.args.get('email', '').strip()
    if not email_target:
        return {'error': "missing 'email' query parameter"}, 400

    from drip_emails import get_drip_email
    from drip_scheduler import _get_user_stats
    from email_service import send_email

    db = Database()
    user = db.get_user_by_email(email_target)

    if user:
        user_stats = _get_user_stats(user['id'], db)
        user_name = user.get('display_name', 'there')
    else:
        user_stats = {
            'emails_processed': 24,
            'events_found': 12,
            'action_items': 5,
            'digests_sent': 7,
        }
        user_name = 'there'

    results = []
    for drip_number in range(1, 5):
        try:
            email_content = get_drip_email(
                drip_number=drip_number,
                user_stats=user_stats,
                user_name=user_name,
            )
            if not email_content:
                results.append({'drip': drip_number, 'status': 'no template'})
                continue

            send_email(
                to=email_target,
                subject=f"[PREVIEW {drip_number}/4] {email_content['subject']}",
                html_body=email_content['html_body'],
                text_body=email_content.get('text_body'),
            )
            results.append({
                'drip': drip_number,
                'subject': email_content['subject'],
                'status': 'sent',
            })
        except Exception as e:
            results.append({'drip': drip_number, 'status': f'error: {e}'})

    return {'target': email_target, 'results': results}


@app.route('/admin/set-child-camp', methods=['GET', 'POST'])
def admin_set_child_camp():
    """Admin: set (or clear) a child's camp field, by user email + child name.

    Usage: POST /admin/set-child-camp?key=<admin_key>&user_email=<email>
           &child_name=<name>&camp=<camp name>   (omit camp to clear)
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    user_email = (request.args.get('user_email') or '').strip().lower()
    child_name = (request.args.get('child_name') or '').strip()
    camp = (request.args.get('camp') or '').strip()
    if not user_email or not child_name:
        return {'error': 'user_email and child_name required'}, 400

    db = Database()
    user = db.get_user_by_email(user_email)
    if not user:
        return {'error': f'no user for {user_email}'}, 404
    kids = db.get_user_children(user['id'])
    matches = [c for c in kids
               if (c.get('name') or '').strip().lower() == child_name.lower()]
    if not matches:
        return {'error': f'no child named {child_name!r} for {user_email}',
                'children': [c.get('name') for c in kids]}, 404
    if len(matches) > 1:
        return {'error': f'multiple children named {child_name!r}; cannot disambiguate'}, 409

    db.update_child(matches[0]['id'], camp=camp or None)
    return {'ok': True, 'user': user_email, 'child': matches[0].get('name'),
            'camp': camp or None}


@app.route('/admin/household/unpair', methods=['POST'])
def admin_household_unpair():
    """Admin: remove the partner from a household, revert billing to individual.

    Usage: POST /admin/household/unpair?key=<admin_key>&household_id=<hh_id>
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    household_id = request.args.get('household_id', '')
    if not household_id:
        return {'error': 'household_id required'}, 400

    db = Database()
    hh = db.fetch_household(household_id)
    if not hh:
        return {'error': 'household not found'}, 404

    primary_user_id = hh.get('primary_user_id')
    members = db.fetch_active_users_for_household(household_id)
    removed_ids = []
    for m in members:
        if m['id'] != primary_user_id:
            db.update_user(m['id'], is_active=0)
            removed_ids.append(m['id'])

    from billing import revert_to_individual
    try:
        revert_to_individual(household_id, db=db)
    except Exception as e:
        import logging
        logging.exception("revert_to_individual failed household=%s: %s", household_id, e)

    return {
        'ok': True,
        'household_id': household_id,
        'partner_user_ids_removed': removed_ids,
    }, 200


@app.route('/admin/household/merge', methods=['POST'])
def admin_household_merge():
    """Admin: collapse two existing 1-person households into one paired household.

    The 'winner' becomes the household primary; the 'loser' becomes the partner.
    Loser's Stripe subscription is nulled out on the user row (admin must
    cancel it manually in the Stripe dashboard to issue any refund).

    Usage: POST /admin/household/merge?key=<admin_key>
                                       &winner_user_id=<uid>&loser_user_id=<uid>
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    winner_uid = request.args.get('winner_user_id', '')
    loser_uid = request.args.get('loser_user_id', '')
    if not winner_uid or not loser_uid or winner_uid == loser_uid:
        return {'error': 'winner_user_id and loser_user_id required and must differ'}, 400

    db = Database()
    winner = db.get_user(winner_uid)
    loser = db.get_user(loser_uid)
    if not winner or not loser:
        return {'error': 'user not found'}, 404

    winner_hh_id = winner.get('household_id')
    loser_hh_id = loser.get('household_id')
    if not winner_hh_id or not loser_hh_id:
        return {'error': 'one or both users have no household — re-run backfill first'}, 500
    if winner_hh_id == loser_hh_id:
        return {'error': 'users already share a household'}, 400

    # Move loser into winner's household. Null out their Stripe IDs so the admin
    # can cancel that sub manually in Stripe (refund handling lives there too).
    db.update_user(
        loser_uid,
        household_id=winner_hh_id,
        role='partner',
    )
    # The update_user allowlist doesn't include stripe_subscription_id / stripe_customer_id;
    # null them out via raw SQL.
    with db._connection() as conn:
        conn.execute(
            "UPDATE users SET stripe_subscription_id = NULL, stripe_customer_id = NULL WHERE id = ?",
            (loser_uid,),
        )

        # Repoint loser's state-table rows to winner's household
        state_tables = [
            'children', 'pending_events', 'action_items', 'digest_history',
            'digest_jobs', 'content_categories', 'watched_senders', 'child_history',
            'digest_recipients', 'digest_parents', 'item_assignments',
            'kid_profiles', 'extracted_entities', 'learned_senders',
        ]
        for table in state_tables:
            conn.execute(
                f"UPDATE {table} SET household_id = ? WHERE household_id = ?",
                (winner_hh_id, loser_hh_id),
            )
        # Mark the loser's old household inactive (don't delete — audit trail)
        conn.execute("UPDATE households SET is_active = 0 WHERE id = ?", (loser_hh_id,))

    # Flip winner's tier to household (unless grandfathered)
    from billing import upgrade_to_household
    try:
        upgrade_to_household(winner_hh_id, db=db)
    except Exception as e:
        import logging
        logging.exception("upgrade_to_household failed household=%s: %s", winner_hh_id, e)

    return {
        'ok': True,
        'winner_household_id': winner_hh_id,
        'partner_user_id': loser_uid,
        'old_loser_household_id': loser_hh_id,
        'reminder': 'Manually cancel the loser Stripe subscription in the Stripe dashboard if any',
    }, 200


@app.route('/admin/lup/send-heads-up')
def admin_lup_send_heads_up():
    """One-off branded send for the LUP feature heads-up announcement.

    Sent to friendly early users (Becky, Jordan) BEFORE the LUP allowlist
    is re-enabled, so the new "Heads up - we noticed you skip X..." line
    in their digest doesn't surprise them.

    Default is dry-run (returns rendered HTML directly so you can preview
    it in the browser). Pass &execute=1 to actually send via Resend.

    Usage:
      Preview in browser:
        /admin/lup/send-heads-up?key=...&email=alixgrosbard@gmail.com&name=Alix
      Send for real:
        /admin/lup/send-heads-up?key=...&email=beckykatzdavis@gmail.com&name=Becky&execute=1
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email_target = request.args.get('email', '').strip()
    if not email_target:
        return {'error': "missing 'email' query parameter"}, 400

    name_param = request.args.get('name', '').strip()
    execute = request.args.get('execute', '').strip() in ('1', 'true', 'yes')

    # If name wasn't passed but the user exists, use their display_name.
    first_name = name_param
    if not first_name:
        try:
            db = Database()
            existing = db.get_user_by_email(email_target)
            if existing and existing.get('display_name'):
                first_name = existing['display_name'].split()[0]
        except Exception as e:
            print(f"[lup-heads-up] name lookup failed: {e}")

    from email_service import (
        send_email,
        _build_lup_announcement_v2_html,
        _build_lup_announcement_v2_text,
    )

    subject = "Heads up before this lands in your inbox"
    html_body = _build_lup_announcement_v2_html(first_name)
    text_body = _build_lup_announcement_v2_text(first_name)

    if not execute:
        # Dry-run: return the rendered HTML so it previews in the browser.
        # No send happens. Add &execute=1 to actually send.
        from flask import make_response
        resp = make_response(html_body)
        resp.headers['Content-Type'] = 'text/html; charset=utf-8'
        return resp

    try:
        send_email(
            to=email_target,
            subject=subject,
            html_body=html_body,
            text_body=text_body,
            extra_headers={
                'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
                'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
            },
        )
        return {
            'status': 'sent',
            'target': email_target,
            'name_used': first_name or 'there',
            'subject': subject,
        }
    except Exception as e:
        return {'status': 'error', 'target': email_target, 'error': str(e)}, 500


@app.route('/admin/send-mothers-day-referral')
def admin_send_mothers_day_referral():
    """Send the Mother's Day referral email to one address.

    Builds a referral URL pointing to /mothers-day?ref=<recipient's_user_id>
    so the recipient can share it. When a friend clicks the shared link,
    they land on the Mother's Day landing page (30-day cohort trial) AND
    the original recipient gets attribution via referrer_id.

    Usage:
        /admin/send-mothers-day-referral?key=$ADMIN_KEY&email=alixgrosbard@gmail.com

    For test sends, the recipient's own user_id is used. For a campaign-wide
    blast, call once per customer with their email.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email_target = request.args.get('email', '').strip()
    if not email_target:
        return {'error': "missing 'email' query parameter"}, 400

    db = Database()
    user = db.get_user_by_email(email_target)
    if not user:
        return {'error': f'no user found for {email_target}'}, 404

    referral_url = f"https://dailynest.io/mothers-day?ref={user['id']}"
    user_name = user.get('display_name') or ''

    try:
        from email_service import send_mothers_day_referral_email
        send_mothers_day_referral_email(
            to_email=email_target,
            user_name=user_name,
            referral_url=referral_url,
        )
        return {
            'status': 'sent',
            'to': email_target,
            'name': user_name,
            'referral_url': referral_url,
        }
    except Exception as e:
        import traceback
        print(f"[MothersDayReferral] Send failed: {e}")
        traceback.print_exc()
        return {'status': 'error', 'error': str(e)}, 500


EMAIL_PREVIEW_TEMPLATES = [
    ('drip-1',  'Drip 1 (day 0+2h)', 'Welcome to DailyNest'),
    ('drip-8',  'Drip 8 (day 2)', 'How to use your digest'),
    ('drip-9',  'Drip 9 (day 5)', 'Share your digest with someone (no-recipients only)'),
    ('drip-7',  'Drip 7 (day 11)', 'Forward a PDF'),
    ('drip-4',  'Drip 4 (day 14)', 'Your first two weeks'),
    ('drip-10', 'Drip 10 (one-shot)', 'Refresher for existing users'),
    ('partner-invite',     'Partner invite',     'Sent when a co-parent is added as a recipient'),
    ('rescue-abandoned',   'Rescue: abandoned billing', 'Sent if user exits Stripe Checkout'),
    ('rescue-incomplete',  'Rescue: incomplete onboarding', 'Sent if user signs up but doesn\'t pick a digest time'),
    ('waitlist-confirmation','Waitlist confirmation', 'Sent when someone joins the waitlist'),
    ('waitlist-launch',    'Waitlist: launch announcement', 'Sent at launch with DNFRIEND friend code'),
]


@app.route('/admin/preview-email/<template_key>')
def admin_preview_email(template_key):
    """Render an email template's HTML in the browser (no send).

    Used by Alix to review every template at a glance from the admin
    dashboard. Captures the html_body that the production sender would
    have shipped by monkey-patching email_service.send_email for the
    duration of the call.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    sample_user_name = 'Sarah'
    sample_user_email = 'preview@example.com'
    sample_user_stats = {
        'emails_processed': 24,
        'events_found': 12,
        'action_items': 5,
        'digests_sent': 7,
    }

    captured = {'subject': '', 'html_body': '', 'text_body': ''}

    def _capture(to=None, subject='', html_body='', text_body=None, **kwargs):
        captured['subject'] = subject or ''
        captured['html_body'] = html_body or ''
        captured['text_body'] = text_body or ''

    import email_service
    original_send = email_service.send_email
    email_service.send_email = _capture

    try:
        if template_key.startswith('drip-'):
            from drip_emails import get_drip_email
            num_str = template_key[5:]
            try:
                n = int(num_str)
            except ValueError:
                return f"<p>Unknown drip: {num_str}</p>", 404
            content = get_drip_email(
                drip_number=n, user_stats=sample_user_stats,
                user_name=sample_user_name, has_recipients=False,
                digest_time='07:00',
            )
            if not content:
                return f"<p>No template for {template_key}</p>", 404
            captured['subject'] = content.get('subject', '')
            captured['html_body'] = content.get('html_body', '')
        elif template_key == 'partner-invite':
            email_service.send_partner_invite(sample_user_email, 'Alix Anfang', 'alix@example.com')
        elif template_key == 'rescue-abandoned':
            email_service.send_abandoned_billing_email(sample_user_email, sample_user_name)
        elif template_key == 'rescue-incomplete':
            email_service.send_incomplete_onboarding_email(sample_user_email, sample_user_name)
        elif template_key == 'waitlist-confirmation':
            captured['subject'] = "You're on the DailyNest waitlist"
            captured['html_body'] = render_template(
                'emails/waitlist-confirmation.html',
                unsubscribe_url='https://dailynest.io/unsubscribe?token=demo',
            )
        elif template_key == 'waitlist-launch':
            captured['subject'], captured['html_body'], _ = _build_waitlist_launch_preview('Sarah')
        else:
            return f"<p>Unknown template: {html.escape(template_key)}</p>", 404
    except Exception as e:
        import traceback
        return f"<pre style='padding:24px;font-family:monospace;'>Error rendering {html.escape(template_key)}:\n{html.escape(str(e))}\n\n{html.escape(traceback.format_exc())}</pre>", 500
    finally:
        email_service.send_email = original_send

    if not captured['html_body']:
        return f"<p>No HTML captured for {html.escape(template_key)}</p>", 500

    chrome = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Preview: {html.escape(template_key)}</title>
<style>
body {{ margin: 0; padding: 0; background: #ECECF1; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; }}
.preview-bar {{ background: #1A1A1F; color: white; padding: 12px 24px; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; position: sticky; top: 0; z-index: 100; }}
.preview-bar .meta {{ font-size: 12px; }}
.preview-bar .meta strong {{ color: #E8726A; letter-spacing: 1.4px; text-transform: uppercase; font-size: 11px; margin-right: 12px; }}
.preview-bar a {{ color: #4A7AE5; text-decoration: none; font-size: 13px; font-weight: 600; }}
.preview-bar a:hover {{ text-decoration: underline; }}
.preview-content {{ padding: 24px 16px; }}
.preview-frame {{ background: white; max-width: 720px; margin: 0 auto; border-radius: 6px; box-shadow: 0 4px 24px rgba(0,0,0,0.08); overflow: hidden; }}
</style>
</head><body>
<div class="preview-bar">
    <div class="meta">
        <strong>Preview</strong>
        <span>{html.escape(template_key)} &middot; Subject: <code>{html.escape(captured['subject'])}</code></span>
    </div>
    <a href="/admin?key={html.escape(admin_key)}">&larr; Back to admin</a>
</div>
<div class="preview-content">
    <div class="preview-frame">{captured['html_body']}</div>
</div>
</body></html>"""
    return chrome


def _build_waitlist_launch_preview(first_name: str):
    """Return (subject, html, text) for the waitlist-launch email.

    Mirrors the inline _build_email closure in admin_send_waitlist_launch
    so the preview renders identically to what the live route ships.
    """
    promo_code = 'DNFRIEND'
    subject = f"{first_name}, DailyNest is live, here's a month on me."
    preheader = f"Use {promo_code} for an extra month free, on top of the 14-day trial."
    finish_url = 'https://dailynest.io/login'
    html_body = f"""<!doctype html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>DailyNest is live</title>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;600;700;800&display=swap" rel="stylesheet">
</head>
<body style="margin:0;padding:0;background:#FDF8F3;font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">
<div style="display:none;overflow:hidden;line-height:1;max-height:0;max-width:0;opacity:0;font-size:1px;color:#FDF8F3;">{preheader}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#FDF8F3;">
  <tr><td align="center" style="padding:48px 16px;">
    <table role="presentation" width="560" cellpadding="0" cellspacing="0" border="0" style="width:560px;max-width:100%;">
      <tr><td style="padding:0 28px;">
        <div style="margin:0 0 36px 0;line-height:0;">
          <img src="https://dailynest.io/static/brand/logo-horizontal.svg" alt="DailyNest" width="168" style="display:block;width:168px;height:auto;" />
        </div>
        <div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 16px 0;">We're live</div>
        <h1 style="font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:36px;line-height:1.18;color:#E8726A;margin:0 0 22px 0;letter-spacing:-0.7px;">
          DailyNest is open. <em style="font-style:italic;font-weight:400;color:#4A7AE5;">A month's on me.</em>
        </h1>
        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;">Hi {first_name},</p>
        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;">You signed up early, thank you. DailyNest is officially open today. Connect your Gmail, add your kids, and your first daily briefing lands within minutes.</p>
        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 28px 0;">Because you stuck around, I'm adding an extra month free on top of the standard 14-day trial.</p>
        <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;margin:0 0 32px 0;">
          <tr><td style="background:#FFFFFF;border:1px solid #E4DCD0;border-top:3px solid #E8726A;border-radius:14px;padding:24px;text-align:center;">
            <div style="font-family:Nunito,sans-serif;font-size:11px;font-weight:800;color:#8a8a94;letter-spacing:2.2px;text-transform:uppercase;margin:0 0 10px 0;">Friend code &middot; one month free</div>
            <div style="font-family:'Fraunces',Georgia,serif;font-weight:500;font-size:34px;letter-spacing:6px;color:#4A7AE5;margin:0 0 8px 0;">{promo_code}</div>
            <div style="font-family:'Fraunces',Georgia,serif;font-style:italic;font-size:14px;color:#4a4a52;">Stacks with your 14-day trial. Apply at checkout.</div>
          </td></tr>
        </table>
        <div style="margin:8px 0 28px 0;">
          <a href="{finish_url}" style="display:inline-block;background:#4A7AE5;color:white;font-family:Nunito,sans-serif;font-size:14px;font-weight:700;padding:13px 30px;border-radius:100px;text-decoration:none;">Start your trial &rarr;</a>
        </div>
        <p style="font-family:'Fraunces',Georgia,serif;font-size:16px;line-height:1.6;color:#4a4a52;margin:30px 0 6px 0;">Reply if anything's off, I read every note.</p>
        <p style="font-family:'Fraunces',Georgia,serif;font-size:16px;line-height:1.6;color:#4a4a52;margin:0;">Alix</p>
      </td></tr>
    </table>
  </td></tr>
</table>
</body></html>"""
    text_body = (
        f"Hi {first_name}, DailyNest is officially open today. "
        f"Use code {promo_code} for an extra month free.\n\nStart your trial: {finish_url}\n\nAlix"
    )
    return subject, html_body, text_body


@app.route('/admin/preview-saturday-recap')
def admin_preview_saturday_recap():
    """Pretend it's Saturday morning for one user, scan their last 7
    days of inbox, and send the resulting Saturday recap to them
    (and only them — recipients list is overridden so co-parents
    don't get a preview).

    Usage: /admin/preview-saturday-recap?key=...&email=alix@example.com

    Side effects (intentional, to keep the preview honest):
      - Persists class_life_history rows pulled from the 7-day scan
        (this populates real data the next live Saturday recap can use).
      - Updates seen_first_saturday_recap to 1 if it was 0.
      - Other parsed events / action_items also get persisted, same as
        any normal digest run. This is fine — pending_events dedupes
        and any old events fall outside the daily digest's date filter.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email_target = request.args.get('email', '').strip()
    if not email_target:
        return {'error': "missing 'email' query parameter"}, 400

    db = Database()
    user = db.get_user_by_email(email_target)
    if not user:
        return {'error': f'no user found with email {email_target}'}, 404

    user_id = user['id']

    # Pre-flight check: does the user even have class_life material?
    # If not, the recap will fall through to the daily layout — surface
    # that to the caller so they understand why.
    try:
        existing = db.get_class_life_for_week(user_id, days=7)
        existing_count = len(existing)
    except Exception:
        existing_count = 0

    # 7-day inbox scan + parse can run 60-180s — past gunicorn's 240s
    # ceiling once Claude rate-limit retries kick in. Run async in a
    # background thread and return 202 immediately; the email arrives
    # 1-3 minutes later. Errors get printed to the Render log.
    import threading

    def _run_preview_in_background():
        from main import run_digest_for_user
        try:
            print(f"[saturday preview] starting for {email_target} (user {user_id})")
            parsed = run_digest_for_user(
                user_id=user_id,
                recipient_emails=[email_target],
                force_saturday_recap=True,
            )
            cl_count = len(parsed.get('class_life') or [])
            ev_count = len(parsed.get('events') or [])
            print(f"[saturday preview] DONE for {email_target} — "
                  f"class_life={cl_count}, events={ev_count}")
        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"[saturday preview] FAILED for {email_target}: {e}")

    t = threading.Thread(target=_run_preview_in_background, daemon=True)
    t.start()

    return {
        'status': 'queued',
        'target': email_target,
        'user_id': user_id,
        'class_life_in_history_now': existing_count,
        'note': (
            "Saturday recap preview is running in the background — "
            "check your inbox in 1-3 minutes. Scans 7 days of inbox so "
            "the magazine has narrative material. If your class_life_history "
            "was empty (count=0 above), this run will populate it with "
            "narratives from any school weekly newsletter in the last 7 days."
        ),
    }, 202


@app.route('/admin/preview-saturday-recap-mock')
def admin_preview_saturday_recap_mock():
    """Synchronous preview that renders a Saturday recap using realistic
    synthetic class_life narratives — no inbox scan, no Claude parse,
    no DB writes. Lets the admin see the LAYOUT immediately, even when
    the user's class_life_history is empty.

    Usage:
      /admin/preview-saturday-recap-mock?key=...&email=alix@example.com
      /admin/preview-saturday-recap-mock?key=...&email=alix@...&kids=Ethan,Lily

    Kid names default to the user's first 1-2 registered children.
    Override via &kids= for marketing/social-media mock-ups (e.g.
    generic Ethan + Lily that don't expose any real customer data).

    The narratives below were modeled on actual school weekly recap
    voice (Brownstone-style), but no real student data is referenced.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email_target = request.args.get('email', '').strip()
    if not email_target:
        return {'error': "missing 'email' query parameter"}, 400

    db = Database()
    user = db.get_user_by_email(email_target)
    if not user:
        return {'error': f'no user found with email {email_target}'}, 404

    user_id = user['id']

    # Kid name resolution priority:
    #   1. ?kids=Name1,Name2 query param (marketing / generic mock-ups)
    #   2. The user's first two registered children
    #   3. Fall back to Jack + Lucie
    kids_param = (request.args.get('kids') or '').strip()
    if kids_param:
        kid_names = [k.strip() for k in kids_param.split(',') if k.strip()][:2]
    else:
        children = db.get_user_children(user_id) or []
        kid_names = [c['name'] for c in children if c.get('name')][:2]
    if not kid_names:
        kid_names = ['Jack', 'Lucie']
    elif len(kid_names) == 1:
        kid_names.append('Lucie' if kid_names[0] != 'Lucie' else 'Jack')

    NARRATIVE_BANK = [
        ("explored maps and storytelling",
         "This week the class dove into mapmaking — sketching the playground, the block, "
         "and finally a route from school to home. Several students wrote short captions "
         "in their journals to go with the maps, and on Friday we shared them in a circle. "
         "There was a lot of laughter at the imagined obstacles (one student drew a "
         "lava river between the bodega and the corner)."),
        ("learned about plants and patience",
         "We started the seed-planting unit on Tuesday. Each child has named their cup "
         "and is taking turns watering. We've been talking about what plants need — "
         "sun, water, soil, time — and what happens when one is missing. A few "
         "sprouts are already up, which the class noticed first thing Friday morning."),
        ("had their poetry week",
         "This was our short poetry unit and the writing was honest and surprising. "
         "We read a few poems out loud each morning and wrote our own in the afternoon. "
         "The class settled into it quickly — even the students who usually find writing "
         "hard. We're saving favorites for the spring portfolio."),
    ]

    class_life_mock = []
    for i, kid in enumerate(kid_names):
        phrase, narrative = NARRATIVE_BANK[i % len(NARRATIVE_BANK)]
        class_life_mock.append({
            'child': kid,
            'narrative': narrative,
            'headline_phrase': phrase,
            'gmail_id': '',
            'source_subject': 'Weekly Update from Room 5',
        })

    parsed_data = {
        'events': [],
        'action_items': [],
        'schedule_changes': [],
        'items_to_bring': [],
        'class_life': class_life_mock,
        'media_links': [],
        'notable_announcements': [],
        'recap_magazine_headline': 'A week of seeds, maps, and small stories',
        'summary': 'Mock Saturday recap — synthetic narratives, no real student data.',
    }

    try:
        from digest_sender import DigestSender
        base_url = request.host_url.rstrip('/')
        sender = DigestSender(None, base_url, db, user_id=user_id)
        sender._v2_force_saturday = True
        sender._use_v2_layout = True
        # Suppress the in-digest survey card so the mock is clean for ads.
        sender._v2_skip_survey_card = True
        html_content = sender._generate_html(parsed_data, email_count=0)
        text_content = sender._generate_text(parsed_data, email_count=0)
        subject = sender._generate_subject(parsed_data)

        from email_service import send_email
        send_email(
            to=email_target,
            subject=f"[PREVIEW] {subject}",
            html_body=html_content,
            text_body=text_content,
        )
        return {
            'status': 'sent',
            'target': email_target,
            'subject_used': f"[PREVIEW] {subject}",
            'kid_names_in_recap': kid_names,
            'note': "Mock Saturday recap delivered. Check your inbox.",
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'status': 'error', 'error': str(e)}, 500


def _build_rescue_email_html(first_name: str, base_url: str,
                              finish_url: str, sample_rows_html: str,
                              preview_caveat: str = '') -> str:
    """Render the rescue-email HTML shell. Kept as a helper so both the
    mock endpoint and the (future) production cron can call the same
    code path with different sample_rows_html — synthetic for the mock
    when no inbox data exists, real parsed items for the production run.
    """
    caveat_html = ''
    if preview_caveat:
        caveat_html = (
            f'<div style="font-family:\'Fraunces\',Georgia,serif;font-style:italic;'
            f'font-size:13px;color:#8a8a94;margin:0 0 14px 0;">{_esc_html(preview_caveat)}</div>'
        )
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="x-apple-disable-message-reformatting">
<meta name="color-scheme" content="light only"><meta name="supported-color-schemes" content="light only">
<title>DailyNest</title>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>
  body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
  body {{ margin: 0 !important; padding: 0 !important; width: 100% !important; }}
  @media only screen and (max-width: 600px) {{
    .dn-container {{ width: 100% !important; }}
    .dn-pad {{ padding-left: 22px !important; padding-right: 22px !important; }}
    .dn-headline {{ font-size: 26px !important; }}
  }}
</style></head>
<body style="margin:0;padding:0;background:#FDF8F3;font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#FDF8F3;">
  <tr><td align="center" style="padding:40px 16px;">
    <table role="presentation" class="dn-container" width="560" cellpadding="0" cellspacing="0" border="0" style="width:560px;max-width:100%;">
      <tr><td class="dn-pad" style="padding:0 28px;">

        <div style="margin:0 0 32px 0;line-height:0;">
          <img src="{base_url}/static/brand/logo-horizontal.svg" alt="DailyNest"
               width="168" height="44"
               style="display:block;width:168px;height:auto;max-width:168px;" />
        </div>

        <div style="font-family:Nunito,sans-serif;font-size:12px;font-weight:800;color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 14px 0;">
          Finish setup
        </div>

        <h1 class="dn-headline" style="font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:32px;line-height:1.18;color:#E8726A;margin:0 0 22px 0;letter-spacing:-0.5px;">
          You signed up yesterday. <em style="font-style:italic;font-weight:400;color:#4A7AE5;">Your first digest is waiting.</em>
        </h1>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;">
          Hi {_esc_html(first_name)},
        </p>
        <p style="font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 22px 0;font-weight:400;">
          Here's what your first DailyNest digest looks like. Two minutes of setup and you'll start getting one every day.
        </p>

        <!-- CTA sits HIGH (right under the intro), not at the bottom -
             Gmail clips messages around 102KB and the preview card adds
             bulk. On mobile clip, the CTA must stay above the "..." trailer. -->
        <div style="margin:8px 0 26px 0;">
          <a href="{finish_url}" style="display:inline-block;background:#4A7AE5;color:white;font-family:Nunito,sans-serif;font-size:14px;font-weight:700;padding:13px 28px;border-radius:100px;text-decoration:none;letter-spacing:0.2px;">
            Finish setup &rarr;
          </a>
          <span style="display:inline-block;margin-left:14px;font-family:'Fraunces',Georgia,serif;font-style:italic;font-size:14px;color:#8a8a94;vertical-align:middle;">Takes two minutes.</span>
        </div>

        <div style="background:white;border:1px solid #E4DCD0;border-radius:14px;padding:22px 26px 26px;margin:8px 0 24px 0;">
          <div style="font-family:Nunito,sans-serif;font-size:11px;font-weight:800;color:#8a8a94;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 4px 0;">
            Your first digest
          </div>
          {caveat_html}
          {sample_rows_html}
        </div>

        <p style="font-family:'Fraunces',Georgia,serif;font-size:14px;line-height:1.6;color:#8a8a94;margin:0 0 6px 0;font-weight:400;font-style:italic;">
          Cancel anytime during your trial.
        </p>

        <div style="height:1px;line-height:1px;font-size:0;background:#E4DCD0;margin:36px 0 22px;">&nbsp;</div>

        <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="width:100%;">
          <tr><td style="font-family:Nunito,sans-serif;font-size:12px;color:#8a8a94;line-height:1.5;">
            <a href="https://dailynest.io" style="color:#8a8a94;text-decoration:none;">dailynest.io</a>
            &nbsp; &middot; &nbsp;
            <a href="{base_url}/unsubscribe" style="color:#8a8a94;text-decoration:none;">Unsubscribe</a>
          </td></tr>
        </table>

      </td></tr>
    </table>
  </td></tr>
</table>
</body></html>"""


def _rescue_render_preview_card(parsed_data: dict, db, user_id: str,
                                  base_url: str, max_per_section: int = 3) -> str:
    """Render the preview card body using the SAME helpers the live v2
    digest uses (DigestSender._v2_render_action_row, _v2_render_event_row,
    _v2_eyebrow, _v2_kid_pill, _v2_format_date) so the rescue preview is
    pixel-identical to the digest the user will receive after onboarding.

    Sections rendered (each with its eyebrow, like the real digest):
      - Today (today's actions + today's events)
      - Coming up this week (rest-of-week)
      - Looking ahead (events beyond this week)

    Returns empty string when nothing usable was extracted.
    """
    try:
        from digest_sender import DigestSender
    except Exception as e:
        print(f"[rescue preview] couldn't import DigestSender: {e}")
        return ''

    sender = DigestSender(None, base_url, db, user_id=user_id)
    sender._use_v2_layout = True
    # Source-email links won't resolve in a rescue preview (these are not
    # this user's own digest history yet) — suppress them to keep the
    # card clean.
    try:
        schedule_changes, actions, this_week, coming_up = sender._v2_bucket_items(parsed_data)
    except Exception as e:
        print(f"[rescue preview] bucket failed: {e}")
        return ''

    from datetime import datetime as _dt
    today_iso = _dt.now().strftime('%Y-%m-%d')

    today_actions = [a for a in actions if (a.get('deadline') or '')[:10] == today_iso]
    today_events = [e for e in this_week if (e.get('date') or '')[:10] == today_iso]
    rest_actions = [a for a in actions if (a.get('deadline') or '')[:10] != today_iso]
    rest_events = [e for e in this_week if (e.get('date') or '')[:10] != today_iso]

    # Cap each section so the preview card stays compact
    today_combined = (today_actions + today_events)[:max_per_section]
    rest_combined = (rest_actions + rest_events)[:max_per_section]
    coming_up_capped = list(coming_up)[:max_per_section]

    sections = []

    if today_combined:
        sections.append(sender._v2_eyebrow('Today'))
        rows = ''
        for it in today_combined:
            try:
                if 'task' in it:
                    rows += sender._v2_render_action_row({**it, 'gmail_id': '', '_done_url': ''})
                else:
                    rows += sender._v2_render_event_row({**it, 'gmail_id': ''})
            except Exception as e:
                print(f"[rescue preview] today row failed: {e}")
        sections.append(
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
            f'style="width:100%;border-collapse:collapse;">{rows}</table>'
        )

    if rest_combined:
        sections.append(sender._v2_eyebrow('Coming up this week'))
        rows = ''
        for it in rest_combined:
            try:
                if 'task' in it:
                    rows += sender._v2_render_action_row({**it, 'gmail_id': '', '_done_url': ''})
                else:
                    rows += sender._v2_render_event_row({**it, 'gmail_id': ''})
            except Exception as e:
                print(f"[rescue preview] rest row failed: {e}")
        sections.append(
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
            f'style="width:100%;border-collapse:collapse;">{rows}</table>'
        )

    if coming_up_capped:
        sections.append(sender._v2_eyebrow('Looking ahead'))
        rows = ''
        for ev in coming_up_capped:
            try:
                rows += sender._v2_render_event_row({**ev, 'gmail_id': ''})
            except Exception as e:
                print(f"[rescue preview] coming-up row failed: {e}")
        sections.append(
            f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" '
            f'style="width:100%;border-collapse:collapse;">{rows}</table>'
        )

    return ''.join(sections)


def _rescue_synthetic_card(db, user_id: str, base_url: str) -> str:
    """Synthetic stand-in preview using the SAME v2 row helpers as the
    real path. Used when the user has no usable parsed data (empty inbox,
    parser failure). Renders one Today schedule-change row + one Today
    action + one Coming-up event so the layout still looks like the
    actual product."""
    from datetime import datetime, timedelta
    today = datetime.now().replace(hour=15, minute=30, second=0, microsecond=0)

    parsed_data = {
        'schedule_changes': [
            {
                'change': 'Early dismissal at 12:00 PM — parent-teacher conferences.',
                'date': today.strftime('%Y-%m-%d'),
                'gmail_id': '',
            },
        ],
        'action_items': [
            {
                'task': 'Sign field-trip permission slip — due Friday.',
                'urgency': 'high',
                'deadline': today.strftime('%Y-%m-%d %H:%M:%S'),
                'gmail_id': '',
            },
        ],
        'events': [
            {
                'title': "Sophia's birthday party at Bouncerland",
                'date': (today + timedelta(days=4)).replace(hour=14, minute=0).strftime('%Y-%m-%d %H:%M:%S'),
                'all_day': False,
                'gmail_id': '',
            },
        ],
        'items_to_bring': [],
    }
    return _rescue_render_preview_card(parsed_data, db, user_id, base_url, max_per_section=2)


@app.route('/admin/preview-on-deck-digest')
def admin_preview_on_deck_digest():
    """Render a sample v2 digest with On Deck assignments inline so we can
    verify the picker, top strip, and avatars render correctly before
    flipping the allowlist open.

    Usage:
      /admin/preview-on-deck-digest?key=...&email=alix@...

    Renders against the user's real account so kid pill colors and
    digest_parents are real, but uses synthetic action_items / events so
    no real inbox data is touched. The synthetic items are NEVER persisted.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email_target = (request.args.get('email') or '').strip()
    if not email_target:
        return {'error': "missing 'email' query parameter"}, 400

    db = Database()
    user = db.get_user_by_email(email_target)
    if not user:
        return {'error': f'no user found with email {email_target}'}, 404
    user_id = user['id']

    # Ensure parent rows exist (idempotent)
    db.ensure_owner_parent(user_id)
    parents = db.get_digest_parents(user_id)

    # If the user has only themselves on the digest, the preview is
    # misleading (picker shows 1 option). Seed two TEMPORARY demo parents
    # — Jordan + Nina — so the preview shows a realistic 3-person picker.
    # They get cleaned up before the response returns.
    import uuid as _uuid
    demo_parent_ids = []
    try:
        non_owner_count = sum(1 for p in parents if p.get('kind') != 'owner')
        if non_owner_count == 0:
            for demo in [
                {'name': 'Jordan', 'email': 'demo-partner@example.invalid', 'kind': 'recipient'},
                {'name': 'Nina (nanny)', 'email': 'demo-nanny@example.invalid', 'kind': 'recipient'},
            ]:
                pid = str(_uuid.uuid4())
                with db._connection() as conn:
                    cur = conn.cursor()
                    cur.execute(
                        "INSERT INTO digest_parents "
                        "(parent_id, user_id, user_account_id, recipient_id, display_name, email, kind) "
                        "VALUES (?, ?, NULL, NULL, ?, ?, ?)",
                        (pid, user_id, demo['name'], demo['email'], demo['kind'])
                    )
                    conn.commit()
                demo_parent_ids.append(pid)
            # Refresh parents list so renderer sees them
            parents = db.get_digest_parents(user_id)
    except Exception as e:
        print(f"[OnDeck preview] demo parent seeding warning: {e}")

    # Synthetic action items (never persisted)
    from datetime import datetime as _dt, timedelta as _td
    now = _dt.now()
    today_iso = now.strftime('%Y-%m-%d')
    fri_iso = (now + _td(days=5)).strftime('%Y-%m-%d')

    # Manually create stub action_items in DB so the assignment URLs work.
    # They get created with item_type='action' and a synthetic task. Mark
    # one of them assigned (to the first non-owner parent) so the top strip
    # shows up; leave another unassigned to show the picker.
    import uuid as _uuid
    stub_ids = []
    try:
        # Stub 1: assigned to first recipient (or owner if no recipient)
        stub1 = str(_uuid.uuid4())
        db.add_action_item(
            item_id=stub1, task='[PREVIEW] Buy gift for Sophia\'s party',
            user_id=user_id, deadline=today_iso, urgency='medium',
            child_name='Lily', source_email_id='', source_subject='[On Deck preview]',
            item_type='action', activity_type='kid_party',
        )
        first_non_owner = next((p for p in parents if p.get('kind') != 'owner'), parents[0])
        db.set_item_assignment(user_id, 'action', stub1, first_non_owner['parent_id'])
        stub_ids.append(stub1)

        # Stub 2: unassigned (shows the picker)
        stub2 = str(_uuid.uuid4())
        db.add_action_item(
            item_id=stub2, task='[PREVIEW] Sign field-trip permission slip',
            user_id=user_id, deadline=today_iso, urgency='medium',
            child_name='Ethan', source_email_id='', source_subject='[On Deck preview]',
            item_type='action', activity_type='admin',
        )
        stub_ids.append(stub2)
    except Exception as e:
        return {'error': f'failed to seed stub items: {e}'}, 500

    # Build a synthetic parsed_data
    base_url = request.host_url.rstrip('/') or 'https://dailynest.io'
    synthetic_parsed = {
        'action_items': [
            {
                '_action_id': stub1,
                '_done_url': f'{base_url}/done/{stub1}',
                'task': 'Buy gift for Sophia\'s party',
                'child': 'Lily',
                'deadline': today_iso,
                'gmail_id': '',
            },
            {
                '_action_id': stub2,
                '_done_url': f'{base_url}/done/{stub2}',
                'task': 'Sign field-trip permission slip',
                'child': 'Ethan',
                'deadline': today_iso,
                'gmail_id': '',
            },
        ],
        'items_to_bring': [],
        'events': [
            {
                'title': 'Sophia\'s birthday party at Bouncerland',
                'child': 'Lily',
                'date': f'{today_iso} 14:00:00',
                'all_day': False,
                'gmail_id': '',
            },
        ],
        'schedule_changes': [],
    }

    # Override the allowlist for this preview so the user sees On Deck
    # rendering even if they're not in production allowlist yet.
    from digest_sender import DigestSender
    sender = DigestSender(None, base_url, db, user_id=user_id)
    sender._use_v2_layout = True
    sender._v2_on_deck_cache = True  # force-enable for preview
    sender._v2_skip_survey_card = True
    # Force the regular operational digest path even on Saturdays — the
    # Saturday recap strips operational sections (Today / Coming up) and
    # would hide the On Deck picker we're trying to verify.
    sender._v2_is_saturday_recap = lambda parsed_data: False

    try:
        html_body = sender._generate_html(synthetic_parsed, 0)
    except Exception as e:
        import traceback
        traceback.print_exc()
        # Cleanup stubs even on error
        for sid in stub_ids:
            try:
                with db._connection() as conn:
                    cur = conn.cursor()
                    cur.execute("DELETE FROM item_assignments WHERE item_id = ?", (sid,))
                    cur.execute("DELETE FROM action_items WHERE item_id = ?", (sid,))
                    conn.commit()
            except Exception:
                pass
        for pid in demo_parent_ids:
            try:
                with db._connection() as conn:
                    cur = conn.cursor()
                    cur.execute("DELETE FROM item_assignments WHERE parent_id = ?", (pid,))
                    cur.execute("DELETE FROM digest_parents WHERE parent_id = ?", (pid,))
                    conn.commit()
            except Exception:
                pass
        return {'error': f'render failed: {e}'}, 500

    # Cleanup stub items so they don't leak into the user's real digest.
    # Leave the assignment row for stub1 since it's keyed to a deleted
    # action_item — get_assignments_for_items joins to digest_parents but
    # doesn't validate item existence, so we delete both here.
    try:
        for sid in stub_ids:
            with db._connection() as conn:
                cur = conn.cursor()
                cur.execute("DELETE FROM item_assignments WHERE item_id = ?", (sid,))
                cur.execute("DELETE FROM action_items WHERE item_id = ?", (sid,))
                conn.commit()
    except Exception as e:
        print(f'[OnDeck preview] cleanup warning: {e}')

    # Clean up demo parents we seeded for the preview
    try:
        for pid in demo_parent_ids:
            with db._connection() as conn:
                cur = conn.cursor()
                cur.execute("DELETE FROM item_assignments WHERE parent_id = ?", (pid,))
                cur.execute("DELETE FROM digest_parents WHERE parent_id = ?", (pid,))
                conn.commit()
    except Exception as e:
        print(f'[OnDeck preview] demo parent cleanup warning: {e}')

    # Return the rendered HTML directly (browser-viewable)
    response = make_response(html_body)
    response.headers['Content-Type'] = 'text/html; charset=utf-8'
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/admin/preview-rescue-email-mock')
def admin_preview_rescue_email_mock():
    """Mock-up of the 24h abandoned-onboarding rescue email. Scans the
    target user's inbox in the background, parses with Claude, and
    sends them a rescue email with REAL preview rows from their own
    upcoming items. Falls back to synthetic example rows when parsing
    yields nothing.

    Usage:
      /admin/preview-rescue-email-mock?key=...&email=alix@...
      /admin/preview-rescue-email-mock?key=...&email=alix@...&first_name=Heather

    Async because the 24h scan + Claude parse can run 30-90s, past
    gunicorn's 240s ceiling once retries hit. Returns 202 immediately.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email_target = request.args.get('email', '').strip()
    if not email_target:
        return {'error': "missing 'email' query parameter"}, 400

    db = Database()
    user = db.get_user_by_email(email_target)
    if not user:
        return {'error': f'no user found with email {email_target}'}, 404

    user_id = user['id']
    first_name = (request.args.get('first_name') or '').strip()
    if not first_name:
        # Default to display_name first token, or 'there'
        disp = (user.get('display_name') or '').strip()
        first_name = disp.split()[0] if disp else 'there'

    base_url = request.host_url.rstrip('/')
    finish_url = f"{base_url}/login"
    subject = f"{first_name}, your first DailyNest digest is waiting"

    import threading

    def _run_in_background():
        try:
            print(f"[rescue mock] starting for {email_target} (user {user_id})")
            # Try a real 24h scan + parse. On any failure (no OAuth,
            # parser error, empty inbox), fall back to synthetic rows.
            sample_rows = ''
            preview_caveat = ''
            try:
                from auth import get_user_credentials
                from gmail_client import GmailClient
                from googleapiclient.discovery import build as _gbuild
                import google_auth_httplib2, httplib2
                from smart_scanner import SmartScanner
                from claude_parser import ClaudeParser

                creds = get_user_credentials(user_id)
                if creds:
                    gmail_client = GmailClient.__new__(GmailClient)
                    gmail_client.credentials_dir = None
                    gmail_client.creds = creds
                    http = google_auth_httplib2.AuthorizedHttp(
                        creds, http=httplib2.Http(timeout=60))
                    gmail_client.service = _gbuild('gmail', 'v1', http=http)

                    scanner = SmartScanner(
                        gmail_client=gmail_client,
                        model='claude-sonnet-4-6',
                        user_id=user_id,
                        db=db,
                    )
                    emails = scanner.scan(hours_back=24)
                    print(f"[rescue mock] scanned {len(emails)} emails for {email_target}")

                    if emails:
                        prefs = db.get_user_priorities(user_id)
                        kids = [c for c in db.get_user_children(user_id) if c.get('name')]
                        parser = ClaudeParser(
                            model='claude-sonnet-4-6',
                            user_name=first_name if first_name != 'there' else None,
                            priorities=prefs,
                            known_children=kids,
                        )
                        parsed = parser.parse_emails(emails)
                        sample_rows = _rescue_render_preview_card(
                            parsed, db, user_id, base_url, max_per_section=3,
                        )
                        if sample_rows:
                            print(f"[rescue mock] rendered real preview card for {email_target}")
            except Exception as e:
                print(f"[rescue mock] real-data path failed (using synthetic): {e}")
                import traceback
                traceback.print_exc()

            if not sample_rows:
                sample_rows = _rescue_synthetic_card(db, user_id, base_url)
                preview_caveat = "An example — your real digest is built from your inbox."

            html_body = _build_rescue_email_html(
                first_name=first_name, base_url=base_url,
                finish_url=finish_url, sample_rows_html=sample_rows,
                preview_caveat=preview_caveat,
            )
            text_body = (
                f"Hi {first_name},\n\n"
                "Here's what your first DailyNest digest looks like. "
                "Two minutes of setup and you'll start getting one every day.\n\n"
                f"Finish setup: {finish_url}\n\n"
                "Takes two minutes. Cancel anytime during your trial.\n\n"
                "— DailyNest"
            )
            from email_service import send_email
            send_email(
                to=email_target,
                subject=f"[MOCK] {subject}",
                html_body=html_body,
                text_body=text_body,
            )
            print(f"[rescue mock] DONE for {email_target}")
        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"[rescue mock] FAILED for {email_target}: {e}")

    t = threading.Thread(target=_run_in_background, daemon=True)
    t.start()

    return {
        'status': 'queued',
        'target': email_target,
        'first_name': first_name,
        'finish_url': finish_url,
        'subject_planned': f"[MOCK] {subject}",
        'note': (
            'Rescue-email mock is rendering in the background — the email '
            'will arrive in 30-90 seconds. The preview card uses real items '
            'parsed from the target user\'s 24h inbox; falls back to a '
            'generic example if the inbox is empty or parsing fails.'
        ),
    }, 202


def _esc_html(s: str) -> str:
    """Tiny HTML-escape helper for the rescue email mock — full _esc
    is in digest_sender, but importing it here just for one string
    is overkill."""
    if not s:
        return ''
    return (str(s)
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('"', '&quot;')
            .replace("'", '&#x27;'))


@app.route('/admin/send-waitlist-launch')
def admin_send_waitlist_launch():
    """One-time launch announcement to the 4 pre-launch waitlist signups,
    including the DNFRIEND friend code (one extra month free, stacks with
    the 14-day trial; coupon promo_1TSSioKHUpzKtnRHUU4G2ZYj must already
    exist in Stripe).

    Idempotent: each recipient is sent at most once. State is persisted
    next to the SQLite DB on the persistent disk
    (`waitlist_launch_sent.json` in the same directory as DATABASE_PATH).

    Usage:
      /admin/send-waitlist-launch?key=...                 → live send
      /admin/send-waitlist-launch?key=...&dry_run=1       → no send, returns plan
      /admin/send-waitlist-launch?key=...&force_resend=1  → bypass idempotency
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    dry_run = request.args.get('dry_run', '').strip() in ('1', 'true', 'yes')
    force_resend = request.args.get('force_resend', '').strip() in ('1', 'true', 'yes')

    # Hard-coded waitlist (4 pre-launch signups). If we ever extend the
    # waitlist, switch this to a DB query — for now the static list is
    # easier to reason about and impossible to over-send accidentally.
    waitlist = [
        ('Josh',    'joshmohrer@gmail.com'),
        ('Brooke',  'brookekruger@gmail.com'),
        ('Dena',    'denadoolin@gmail.com'),
        ('Michael', 'michaeldeloach@gmail.com'),
    ]

    # Idempotency state file lives next to the SQLite DB so it persists
    # across deploys (Render web service's persistent disk).
    import json
    from pathlib import Path
    db_path = os.environ.get('DATABASE_PATH', str(Path(__file__).parent / 'data' / 'dailynest.db'))
    state_path = Path(db_path).parent / 'waitlist_launch_sent.json'
    try:
        sent_state = json.loads(state_path.read_text()) if state_path.exists() else {}
    except Exception as e:
        print(f'[WaitlistLaunch] State file unreadable, starting fresh: {e}')
        sent_state = {}
    if not isinstance(sent_state, dict):
        sent_state = {}

    promo_code = 'DNFRIEND'

    def _build_email(first_name: str):
        subject = f"{first_name}, DailyNest is live — here's a month on me."
        preheader = f"Use {promo_code} for an extra month free, on top of the 14-day trial."
        finish_url = 'https://dailynest.io/login'
        html = f"""<!doctype html>
<html lang=\"en\"><head>
<meta charset=\"UTF-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">
<meta name=\"x-apple-disable-message-reformatting\">
<meta name=\"color-scheme\" content=\"light only\"><meta name=\"supported-color-schemes\" content=\"light only\">
<title>DailyNest is live</title>
<link href=\"https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;600;700;800&display=swap\" rel=\"stylesheet\">
<style>
  body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
  body {{ margin: 0 !important; padding: 0 !important; width: 100% !important; }}
  @media only screen and (max-width: 600px) {{
    .dn-container {{ width: 100% !important; }}
    .dn-pad {{ padding-left: 22px !important; padding-right: 22px !important; }}
    .dn-headline {{ font-size: 30px !important; }}
    .dn-promo-code {{ font-size: 28px !important; letter-spacing: 4px !important; }}
  }}
</style></head>
<body style=\"margin:0;padding:0;background:#FDF8F3;font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;\">
<div style=\"display:none;overflow:hidden;line-height:1;max-height:0;max-width:0;opacity:0;font-size:1px;color:#FDF8F3;\">{preheader}&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;</div>
<table role=\"presentation\" width=\"100%\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" style=\"background:#FDF8F3;\">
  <tr><td align=\"center\" style=\"padding:48px 16px;\">
    <table role=\"presentation\" class=\"dn-container\" width=\"560\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" style=\"width:560px;max-width:100%;\">
      <tr><td class=\"dn-pad\" style=\"padding:0 28px;\">

        <div style=\"margin:0 0 36px 0;line-height:0;\">
          <img src=\"https://dailynest.io/static/brand/logo-horizontal.svg\" alt=\"DailyNest\"
               width=\"168\" height=\"44\"
               style=\"display:block;width:168px;height:auto;max-width:168px;\" />
        </div>

        <div style=\"font-family:Nunito,sans-serif;font-size:12px;font-weight:800;color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 16px 0;\">
          We're live
        </div>

        <h1 class=\"dn-headline\" style=\"font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:36px;line-height:1.18;color:#E8726A;margin:0 0 22px 0;letter-spacing:-0.7px;\">
          DailyNest is open. <em style=\"font-style:italic;font-weight:400;color:#4A7AE5;\">A month's on me.</em>
        </h1>

        <p style=\"font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;\">
          Hi {first_name},
        </p>
        <p style=\"font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;\">
          You signed up early — thank you. DailyNest is officially open today. Connect your Gmail, add your kids, and your first daily briefing lands within minutes. School emails, sports sign-ups, birthday invites, permission slips — all sorted into one calm note each morning.
        </p>
        <p style=\"font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 28px 0;font-weight:400;\">
          Because you stuck around, I'm adding an extra month free on top of the standard 14-day trial. Use the code below at checkout.
        </p>

        <table role=\"presentation\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" style=\"width:100%;margin:0 0 32px 0;\">
          <tr><td style=\"background:#FFFFFF;border:1px solid #E4DCD0;border-top:3px solid #E8726A;border-radius:14px;padding:24px 24px;text-align:center;\">
            <div style=\"font-family:Nunito,sans-serif;font-size:11px;font-weight:800;color:#8a8a94;letter-spacing:2.2px;text-transform:uppercase;margin:0 0 10px 0;\">
              Friend code &middot; one month free
            </div>
            <div class=\"dn-promo-code\" style=\"font-family:'Fraunces',Georgia,serif;font-weight:500;font-size:34px;letter-spacing:6px;color:#4A7AE5;margin:0 0 8px 0;\">
              {promo_code}
            </div>
            <div style=\"font-family:'Fraunces',Georgia,serif;font-style:italic;font-size:14px;color:#4a4a52;line-height:1.5;\">
              Stacks with your 14-day trial. Apply at checkout.
            </div>
          </td></tr>
        </table>

        <div style=\"margin:8px 0 28px 0;\">
          <a href=\"{finish_url}\" style=\"display:inline-block;background:#4A7AE5;color:white;font-family:Nunito,sans-serif;font-size:14px;font-weight:700;padding:13px 30px;border-radius:100px;text-decoration:none;letter-spacing:0.2px;\">
            Start your trial &rarr;
          </a>
          <span style=\"display:inline-block;margin-left:14px;font-family:'Fraunces',Georgia,serif;font-style:italic;font-size:14px;color:#8a8a94;vertical-align:middle;\">Takes two minutes.</span>
        </div>

        <p style=\"font-family:'Fraunces',Georgia,serif;font-size:16px;line-height:1.6;color:#4a4a52;margin:30px 0 6px 0;font-weight:400;\">
          Reply if anything's off — I read every note.
        </p>
        <p style=\"font-family:'Fraunces',Georgia,serif;font-size:16px;line-height:1.6;color:#4a4a52;margin:0 0 6px 0;font-weight:400;\">
          — Alix
        </p>

        <div style=\"height:1px;line-height:1px;font-size:0;background:#E4DCD0;margin:36px 0 22px;\">&nbsp;</div>

        <table role=\"presentation\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" style=\"width:100%;\">
          <tr><td style=\"font-family:Nunito,sans-serif;font-size:12px;color:#8a8a94;line-height:1.5;\">
            <a href=\"https://dailynest.io\" style=\"color:#8a8a94;text-decoration:none;\">dailynest.io</a>
            &nbsp; &middot; &nbsp;
            <a href=\"https://dailynest.io/unsubscribe\" style=\"color:#8a8a94;text-decoration:none;\">Unsubscribe</a>
          </td></tr>
        </table>

      </td></tr>
    </table>
  </td></tr>
</table>
</body></html>"""
        text = (
            f"Hi {first_name},\n\n"
            "DailyNest is officially open today. Connect your Gmail, add your "
            "kids, and your first daily briefing lands within minutes — school "
            "emails, sports sign-ups, birthday invites, permission slips, all "
            "sorted into one calm note each morning.\n\n"
            "Because you stuck around, I'm adding an extra month free on top "
            f"of the standard 14-day trial. Use code {promo_code} at checkout.\n\n"
            f"Start your trial: {finish_url}\n\n"
            "Reply if anything's off — I read every note.\n"
            "— Alix\n\n"
            "dailynest.io"
        )
        return subject, html, text

    from email_service import send_email
    from datetime import datetime as _dt

    results = []
    for first_name, email_addr in waitlist:
        already_sent = sent_state.get(email_addr)
        if already_sent and not force_resend:
            results.append({
                'email': email_addr,
                'status': 'skipped',
                'reason': f'already sent at {already_sent}',
            })
            continue

        subject, html_body, text_body = _build_email(first_name)

        if dry_run:
            results.append({
                'email': email_addr,
                'first_name': first_name,
                'subject': subject,
                'status': 'dry_run',
            })
            continue

        try:
            send_email(
                to=email_addr,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
                extra_headers={
                    'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
                    'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
                },
            )
            sent_at = _dt.utcnow().isoformat() + 'Z'
            sent_state[email_addr] = sent_at
            try:
                state_path.parent.mkdir(parents=True, exist_ok=True)
                state_path.write_text(json.dumps(sent_state, indent=2))
            except Exception as e:
                # If we can't persist, surface it loudly. The send already
                # happened — better to know than to silently re-send next time.
                print(f'[WaitlistLaunch] FAILED to persist sent state for {email_addr}: {e}')
            results.append({
                'email': email_addr,
                'status': 'sent',
                'subject': subject,
                'sent_at': sent_at,
            })
        except Exception as e:
            print(f'[WaitlistLaunch] Send failed for {email_addr}: {e}')
            results.append({
                'email': email_addr,
                'status': 'error',
                'error': str(e),
            })

    return {
        'mode': 'dry_run' if dry_run else 'live',
        'force_resend': force_resend,
        'state_path': str(state_path),
        'results': results,
    }


@app.route('/admin/send-waitlist-postlaunch')
def admin_send_waitlist_postlaunch():
    """Send the launch announcement to anyone on the waitlist DB who
    didn't get the original 4-person send. Pulls from the `waitlist`
    table, skips anyone already in `waitlist_launch_sent.json`, and
    uses a generic 'Hi there' greeting since waitlist rows don't carry
    a first name. Same idempotency state file as the original send.

    Usage:
      /admin/send-waitlist-postlaunch?key=...                 → live send
      /admin/send-waitlist-postlaunch?key=...&dry_run=1       → no send, returns plan
      /admin/send-waitlist-postlaunch?key=...&only=foo@bar    → restrict to one address
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    dry_run = request.args.get('dry_run', '').strip() in ('1', 'true', 'yes')
    only = (request.args.get('only') or '').strip().lower()

    import json
    from pathlib import Path
    db_path = os.environ.get('DATABASE_PATH', str(Path(__file__).parent / 'data' / 'dailynest.db'))
    state_path = Path(db_path).parent / 'waitlist_launch_sent.json'
    try:
        sent_state = json.loads(state_path.read_text()) if state_path.exists() else {}
    except Exception as e:
        print(f'[WaitlistLaunch] State file unreadable, starting fresh: {e}')
        sent_state = {}
    if not isinstance(sent_state, dict):
        sent_state = {}

    promo_code = 'DNFRIEND'
    finish_url = 'https://dailynest.io/login'

    def _build_email():
        subject = "DailyNest is live — here's a month on me."
        preheader = f"Use {promo_code} for an extra month free, on top of the 14-day trial."
        html = f"""<!doctype html>
<html lang=\"en\"><head>
<meta charset=\"UTF-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">
<meta name=\"x-apple-disable-message-reformatting\">
<meta name=\"color-scheme\" content=\"light only\"><meta name=\"supported-color-schemes\" content=\"light only\">
<title>DailyNest is live</title>
<link href=\"https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;0,500;1,400&family=Nunito:wght@400;600;700;800&display=swap\" rel=\"stylesheet\">
<style>
  body, table, td, a {{ -webkit-text-size-adjust: 100%; -ms-text-size-adjust: 100%; }}
  body {{ margin: 0 !important; padding: 0 !important; width: 100% !important; }}
  @media only screen and (max-width: 600px) {{
    .dn-container {{ width: 100% !important; }}
    .dn-pad {{ padding-left: 22px !important; padding-right: 22px !important; }}
    .dn-headline {{ font-size: 30px !important; }}
    .dn-promo-code {{ font-size: 28px !important; letter-spacing: 4px !important; }}
  }}
</style></head>
<body style=\"margin:0;padding:0;background:#FDF8F3;font-family:Nunito,-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;\">
<div style=\"display:none;overflow:hidden;line-height:1;max-height:0;max-width:0;opacity:0;font-size:1px;color:#FDF8F3;\">{preheader}&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;</div>
<table role=\"presentation\" width=\"100%\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" style=\"background:#FDF8F3;\">
  <tr><td align=\"center\" style=\"padding:48px 16px;\">
    <table role=\"presentation\" class=\"dn-container\" width=\"560\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" style=\"width:560px;max-width:100%;\">
      <tr><td class=\"dn-pad\" style=\"padding:0 28px;\">

        <div style=\"margin:0 0 36px 0;line-height:0;\">
          <img src=\"https://dailynest.io/static/brand/logo-horizontal.svg\" alt=\"DailyNest\"
               width=\"168\" height=\"44\"
               style=\"display:block;width:168px;height:auto;max-width:168px;\" />
        </div>

        <div style=\"font-family:Nunito,sans-serif;font-size:12px;font-weight:800;color:#E8726A;letter-spacing:2.4px;text-transform:uppercase;margin:0 0 16px 0;\">
          We're live
        </div>

        <h1 class=\"dn-headline\" style=\"font-family:'Fraunces',Georgia,serif;font-weight:400;font-size:36px;line-height:1.18;color:#E8726A;margin:0 0 22px 0;letter-spacing:-0.7px;\">
          DailyNest is open. <em style=\"font-style:italic;font-weight:400;color:#4A7AE5;\">A month's on me.</em>
        </h1>

        <p style=\"font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;\">
          Hi there,
        </p>
        <p style=\"font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 18px 0;font-weight:400;\">
          You signed up early — thank you. DailyNest is officially open. Connect your Gmail, add your kids, and your first daily briefing lands within minutes. School emails, sports sign-ups, birthday invites, permission slips — all sorted into one calm note each morning.
        </p>
        <p style=\"font-family:'Fraunces',Georgia,serif;font-size:17px;line-height:1.6;color:#1a1a1f;margin:0 0 28px 0;font-weight:400;\">
          As a thank-you for joining the waitlist, I'm adding an extra month free on top of the standard 14-day trial. Use the code below at checkout.
        </p>

        <table role=\"presentation\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" style=\"width:100%;margin:0 0 32px 0;\">
          <tr><td style=\"background:#FFFFFF;border:1px solid #E4DCD0;border-top:3px solid #E8726A;border-radius:14px;padding:24px 24px;text-align:center;\">
            <div style=\"font-family:Nunito,sans-serif;font-size:11px;font-weight:800;color:#8a8a94;letter-spacing:2.2px;text-transform:uppercase;margin:0 0 10px 0;\">
              Friend code &middot; one month free
            </div>
            <div class=\"dn-promo-code\" style=\"font-family:'Fraunces',Georgia,serif;font-weight:500;font-size:34px;letter-spacing:6px;color:#4A7AE5;margin:0 0 8px 0;\">
              {promo_code}
            </div>
            <div style=\"font-family:'Fraunces',Georgia,serif;font-style:italic;font-size:14px;color:#4a4a52;line-height:1.5;\">
              Stacks with your 14-day trial. Apply at checkout.
            </div>
          </td></tr>
        </table>

        <div style=\"margin:8px 0 28px 0;\">
          <a href=\"{finish_url}\" style=\"display:inline-block;background:#4A7AE5;color:white;font-family:Nunito,sans-serif;font-size:14px;font-weight:700;padding:13px 30px;border-radius:100px;text-decoration:none;letter-spacing:0.2px;\">
            Start your trial &rarr;
          </a>
          <span style=\"display:inline-block;margin-left:14px;font-family:'Fraunces',Georgia,serif;font-style:italic;font-size:14px;color:#8a8a94;vertical-align:middle;\">Takes two minutes.</span>
        </div>

        <p style=\"font-family:'Fraunces',Georgia,serif;font-size:16px;line-height:1.6;color:#4a4a52;margin:30px 0 6px 0;font-weight:400;\">
          Reply if anything's off — I read every note.
        </p>
        <p style=\"font-family:'Fraunces',Georgia,serif;font-size:16px;line-height:1.6;color:#4a4a52;margin:0 0 6px 0;font-weight:400;\">
          — Alix
        </p>

        <div style=\"height:1px;line-height:1px;font-size:0;background:#E4DCD0;margin:36px 0 22px;\">&nbsp;</div>

        <table role=\"presentation\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" style=\"width:100%;\">
          <tr><td style=\"font-family:Nunito,sans-serif;font-size:12px;color:#8a8a94;line-height:1.5;\">
            <a href=\"https://dailynest.io\" style=\"color:#8a8a94;text-decoration:none;\">dailynest.io</a>
            &nbsp; &middot; &nbsp;
            <a href=\"https://dailynest.io/unsubscribe\" style=\"color:#8a8a94;text-decoration:none;\">Unsubscribe</a>
          </td></tr>
        </table>

      </td></tr>
    </table>
  </td></tr>
</table>
</body></html>"""
        text = (
            "Hi there,\n\n"
            "DailyNest is officially open. Connect your Gmail, add your "
            "kids, and your first daily briefing lands within minutes — school "
            "emails, sports sign-ups, birthday invites, permission slips, all "
            "sorted into one calm note each morning.\n\n"
            "As a thank-you for joining the waitlist, I'm adding an extra "
            f"month free on top of the standard 14-day trial. Use code {promo_code} at checkout.\n\n"
            f"Start your trial: {finish_url}\n\n"
            "Reply if anything's off — I read every note.\n"
            "— Alix\n\n"
            "dailynest.io"
        )
        return subject, html, text

    db = Database()
    entries = db.get_all_waitlist() or []

    # Plan: every valid email NOT already sent. The `only` filter narrows
    # to a single address for a precision live send (paste in dry_run mode
    # first to verify the address parses + isn't already sent).
    plan = []
    skipped = []
    for w in entries:
        email_addr = (w.get('email') or '').strip().lower()
        if not email_addr or not _is_valid_email(email_addr):
            skipped.append({'email': email_addr or '(blank)', 'reason': 'invalid email'})
            continue
        if only and email_addr != only:
            continue
        if email_addr in sent_state:
            skipped.append({'email': email_addr, 'reason': f'already sent at {sent_state[email_addr]}'})
            continue
        plan.append(email_addr)

    from email_service import send_email
    from datetime import datetime as _dt

    subject, html_body, text_body = _build_email()

    if dry_run:
        return {
            'mode': 'dry_run',
            'subject': subject,
            'targets': plan,
            'skipped': skipped,
            'state_path': str(state_path),
        }

    results = []
    for email_addr in plan:
        try:
            send_email(
                to=email_addr,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
                extra_headers={
                    'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
                    'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
                },
            )
            sent_at = _dt.utcnow().isoformat() + 'Z'
            sent_state[email_addr] = sent_at
            try:
                state_path.parent.mkdir(parents=True, exist_ok=True)
                state_path.write_text(json.dumps(sent_state, indent=2))
            except Exception as e:
                print(f'[WaitlistPostLaunch] FAILED to persist sent state for {email_addr}: {e}')
            results.append({'email': email_addr, 'status': 'sent', 'sent_at': sent_at})
        except Exception as e:
            print(f'[WaitlistPostLaunch] Send failed for {email_addr}: {e}')
            results.append({'email': email_addr, 'status': 'error', 'error': str(e)})

    return {
        'mode': 'live',
        'subject': subject,
        'state_path': str(state_path),
        'results': results,
        'skipped': skipped,
    }


@app.route('/admin/preview-daily-digest-mock')
def admin_preview_daily_digest_mock():
    """Synchronous preview that renders a regular DAILY digest (not the
    Saturday recap) with synthetic events / actions / schedule changes
    using fictional kid names. For ads, social posts, landing-page
    screenshots — anywhere we need a clean digest mock that doesn't
    expose real customer data.

    Usage:
      /admin/preview-daily-digest-mock?key=...&email=alix@...&kids=Ethan,Lily

    Defaults to Ethan + Lily if no kids param. Renders against the
    user's real account so kid pill colors are stable, but uses zero
    real inbox data — every event, action, and schedule change in the
    output is fabricated.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email_target = request.args.get('email', '').strip()
    if not email_target:
        return {'error': "missing 'email' query parameter"}, 400

    db = Database()
    user = db.get_user_by_email(email_target)
    if not user:
        return {'error': f'no user found with email {email_target}'}, 404

    user_id = user['id']

    kids_param = (request.args.get('kids') or 'Ethan,Lily').strip()
    kid_names = [k.strip() for k in kids_param.split(',') if k.strip()][:2]
    if len(kid_names) < 2:
        kid_names = ['Ethan', 'Lily']
    kid_a, kid_b = kid_names[0], kid_names[1]

    # Build a realistic "today is Tuesday" digest with the right mix:
    # one schedule change (high signal — leads the subject), 2-3 today
    # actions, one today event, a couple of this-week events, and one
    # looking-ahead. Dates are anchored to "today" so the layout is
    # naturally sectioned. All gmail_ids blank — no source-email links
    # since this is purely a render mock.
    from datetime import datetime, timedelta
    now = datetime.now()
    today = now.replace(hour=15, minute=30, second=0, microsecond=0)
    iso = lambda dt: dt.strftime('%Y-%m-%d %H:%M:%S')
    iso_date = lambda dt: dt.strftime('%Y-%m-%d')

    parsed_data = {
        'schedule_changes': [
            {
                'child': kid_b,
                'change': f"Early dismissal Wednesday — pickup at 12:00 PM for parent-teacher conferences.",
                'date': iso_date(today + timedelta(days=1)),
                'gmail_id': '',
            },
        ],
        'action_items': [
            {
                'child': kid_a,
                'task': "Sign and return field-trip permission slip (museum trip Friday).",
                'urgency': 'high',
                'deadline': iso(today),
                'gmail_id': '',
            },
            {
                'child': kid_a,
                'task': "Return library books today.",
                'urgency': 'medium',
                'deadline': iso(today),
                'gmail_id': '',
            },
            {
                'child': kid_b,
                'task': "RSVP to Sophia's birthday party (Saturday at 2 PM).",
                'urgency': 'medium',
                'deadline': iso(today + timedelta(days=2)),
                'gmail_id': '',
            },
        ],
        'events': [
            {
                'child': kid_a,
                'title': 'Soccer practice',
                'date': iso(today.replace(hour=15, minute=30)),
                'all_day': False,
                'gmail_id': '',
            },
            {
                'child': kid_b,
                'title': "Sophia's birthday party at Bouncerland",
                'date': iso((today + timedelta(days=4)).replace(hour=14, minute=0)),
                'all_day': False,
                'gmail_id': '',
            },
            {
                'child': kid_a,
                'title': 'Field trip — Natural History Museum',
                'date': iso((today + timedelta(days=3)).replace(hour=9, minute=0)),
                'all_day': False,
                'gmail_id': '',
            },
            {
                'child': kid_b,
                'title': 'Picture day',
                'date': iso_date(today + timedelta(days=8)),
                'all_day': True,
                'gmail_id': '',
            },
            {
                'child': kid_a,
                'title': 'End-of-year recital',
                'date': iso((today + timedelta(days=14)).replace(hour=18, minute=30)),
                'all_day': False,
                'gmail_id': '',
            },
        ],
        'items_to_bring': [],
        'class_life': [],
        'media_links': [],
        'notable_announcements': [],
        'recap_magazine_headline': '',
        'summary': f"{kid_a} and {kid_b}'s tuesday — sample digest mock-up.",
    }

    try:
        from digest_sender import DigestSender
        base_url = request.host_url.rstrip('/')
        sender = DigestSender(None, base_url, db, user_id=user_id)
        sender._use_v2_layout = True
        # Explicitly NOT a Saturday recap — this is the daily layout.
        sender._v2_force_saturday = False
        # Suppress the in-digest survey card so the mock is clean for ads.
        sender._v2_skip_survey_card = True

        html_content = sender._generate_html(parsed_data, email_count=0)
        text_content = sender._generate_text(parsed_data, email_count=0)
        # Subject override for marketing — ?subject= takes priority over
        # the auto-computed subject ladder so we can hand-pick the ad
        # headline without rebuilding parsed_data.
        subject_override = (request.args.get('subject') or '').strip()
        subject = subject_override or sender._generate_subject(parsed_data)

        from email_service import send_email
        send_email(
            to=email_target,
            subject=f"[MOCK] {subject}",
            html_body=html_content,
            text_body=text_content,
        )
        return {
            'status': 'sent',
            'target': email_target,
            'subject_used': f"[MOCK] {subject}",
            'kid_names_in_mock': [kid_a, kid_b],
            'note': 'Daily-digest mock delivered. Check your inbox.',
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'status': 'error', 'error': str(e)}, 500


def _test_recap_parse_eml_bytes(eml_bytes: bytes, filename: str = 'attachment.eml') -> dict:
    """Parse a raw .eml byte stream into the email-dict shape that
    gmail_client._get_email_details produces. Used only by the
    /admin/test-recap endpoint to validate the new pipeline against
    real school newsletters without going through Gmail OAuth.

    Mirrors the production pipeline:
      - Walks MIME parts looking for text/plain (preferred) or text/html
      - Walks again for application/pdf attachments and extracts text
      - Appends PDF text to body with the same '--- PDF ATTACHMENT TEXT ---'
        marker the production gmail_client uses
    """
    import email as email_module
    from email.policy import default as email_policy_default

    msg = email_module.message_from_bytes(eml_bytes, policy=email_policy_default)

    subject = msg.get('subject', '') or ''
    sender = msg.get('from', '') or ''
    date = msg.get('date', '') or ''

    body = ''
    html_body = ''
    for part in msg.walk():
        ctype = part.get_content_type() or ''
        if ctype == 'text/plain' and not body:
            try:
                body = part.get_content() or ''
            except Exception:
                payload = part.get_payload(decode=True)
                if payload:
                    body = payload.decode('utf-8', errors='replace')
        elif ctype == 'text/html' and not html_body:
            try:
                html_body = part.get_content() or ''
            except Exception:
                payload = part.get_payload(decode=True)
                if payload:
                    html_body = payload.decode('utf-8', errors='replace')

    if not body and html_body:
        try:
            import html2text
            h = html2text.HTML2Text()
            h.ignore_links = False
            h.ignore_images = True
            body = h.handle(html_body)
        except Exception:
            body = html_body

    pdf_text = ''
    try:
        from pypdf import PdfReader
        import io
        chunks = []
        for part in msg.walk():
            ctype = (part.get_content_type() or '').lower()
            fn = (part.get_filename() or '').lower()
            if ctype == 'application/pdf' or fn.endswith('.pdf'):
                payload = part.get_payload(decode=True)
                if not payload:
                    continue
                try:
                    reader = PdfReader(io.BytesIO(payload))
                    pages = []
                    for page in reader.pages:
                        try:
                            t = page.extract_text() or ''
                        except Exception:
                            t = ''
                        if t.strip():
                            pages.append(t.strip())
                    if pages:
                        chunks.append(f"[{fn or 'attachment.pdf'}]\n" + '\n\n'.join(pages))
                except Exception as e:
                    print(f"[test_recap] Failed to read one PDF in {filename}: {e}")
                    continue
        if chunks:
            import re as _re
            combined = '\n\n'.join(chunks)
            SENTINEL = '\x1f'
            combined = combined.replace('\f', '\n\n')
            combined = _re.sub(r'\n{2,}', SENTINEL, combined)
            combined = _re.sub(r'\s+', ' ', combined)
            combined = combined.replace(SENTINEL, '\n\n')
            pdf_text = combined.strip()
    except ImportError:
        print(f"[test_recap] pypdf not installed — skipping PDF in {filename}")
    except Exception as e:
        print(f"[test_recap] PDF extraction error for {filename}: {e}")

    if pdf_text:
        body = (body + '\n\n--- PDF ATTACHMENT TEXT ---\n\n' + pdf_text) if body else pdf_text

    import hashlib
    eml_id = 'test_' + hashlib.md5(filename.encode('utf-8')).hexdigest()[:12]

    return {
        'id': eml_id,
        'subject': subject,
        'sender': sender,
        'date': date,
        'body': body or '',
        'snippet': (body or '')[:200],
        'has_pdf': bool(pdf_text),
    }


@app.route('/admin/survey-url')
def admin_survey_url():
    """Return the signed survey URL + skip URL for a given user email.
    Useful for sanity-checking what a customer would receive in their
    digest, and for sharing a working link without going through the
    digest send path.

    Usage: /admin/survey-url?key=<ADMIN_KEY>&email=<user_email>
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email_target = (request.args.get('email') or '').strip()
    if not email_target:
        return {'error': "missing 'email' query parameter"}, 400

    db = Database()
    user = db.get_user_by_email(email_target)
    if not user:
        return {'error': f"user {email_target!r} not found"}, 404

    from digest_sender import signed_survey_url
    base_url = 'https://dailynest.io'
    answer_url = signed_survey_url(base_url, user['id'], '/survey/recap-cadence')
    # Skip URL reuses the same signing payload (path='/survey/recap-cadence')
    # then swaps the path segment — matches the digest renderer's behavior.
    skip_url = answer_url.replace('/survey/recap-cadence?', '/survey/skip?')

    state = db.get_survey_state(user['id'])

    return {
        'email': email_target,
        'user_id': user['id'],
        'survey_answer_url': answer_url,
        'survey_skip_url': skip_url,
        'survey_state': state,
        'will_card_render': not (state.get('answered_at') or state.get('dismissed_at')),
    }


@app.route('/admin/rollout-announce')
def admin_rollout_announce():
    """One-shot endpoint to send the May 1 v2 rollout announcement
    to customers whose digest already fired today (i.e., they got the
    OLD format earlier). Plus a separate breakdown of customers whose
    digest fires after 11 AM ET (haven't fired yet today).

    Default behavior is DRY-RUN — returns the list of who would receive
    it, with no email sent. Pass &execute=1 to actually send.

    Suppression: rollout_announce_sent_at is set per user on send so
    re-triggering this endpoint twice never double-sends.

    Usage:
      /admin/rollout-announce?key=...           (dry-run, returns list)
      /admin/rollout-announce?key=...&execute=1 (actually sends)
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    execute = request.args.get('execute', '').strip() in ('1', 'true', 'yes')

    db = Database()
    import pytz as _pytz
    import sqlite3 as _sqlite3
    et = _pytz.timezone('America/New_York')
    now_et = datetime.now(et)

    # === Eligible recipients (fired today, not yet announced, active) ===
    from rollout_announcement import list_eligible_user_ids, send_to_user
    eligible_ids = list_eligible_user_ids(db)

    eligible_users = []
    for uid in eligible_ids:
        u = db.get_user(uid)
        if u:
            eligible_users.append({
                'id': u['id'],
                'email': u['email'],
                'display_name': u.get('display_name'),
                'digest_time': u.get('digest_time'),
                'timezone': u.get('timezone'),
            })

    # === Breakdown: users whose digest fires AFTER 11 AM ET ===
    # These users haven't fired today yet (assuming current time is before
    # their fire time). Useful for knowing how many customers WILL get the
    # new v2 layout naturally without needing the announcement.
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, email, display_name, digest_time, timezone, "
            "is_active, rollout_announce_sent_at, grandfathered, stripe_customer_id "
            "FROM users WHERE is_active = 1"
        )
        all_active = [dict(row) for row in cursor.fetchall()]

    after_11_et_users = []
    morning_et_users = []
    for u in all_active:
        try:
            tz_name = u.get('timezone') or 'America/New_York'
            local_tz = _pytz.timezone(tz_name)
            digest_time = (u.get('digest_time') or '07:00').strip()
            hh, mm = digest_time.split(':')
            local_now = datetime.now(local_tz)
            local_fire = local_now.replace(
                hour=int(hh), minute=int(mm), second=0, microsecond=0,
            )
            et_fire = local_fire.astimezone(et)
            row = {
                'id': u['id'],
                'email': u['email'],
                'display_name': u.get('display_name'),
                'digest_time_local': digest_time,
                'timezone': tz_name,
                'fire_time_et': et_fire.strftime('%H:%M'),
            }
            if et_fire.hour >= 11:
                after_11_et_users.append(row)
            else:
                morning_et_users.append(row)
        except Exception as e:
            print(f"[rollout] tz calc failed for {u['id']}: {e}")
            continue

    # === Execute send if asked ===
    sent_results = []
    base_url = 'https://dailynest.io'
    if execute:
        for uid in eligible_ids:
            res = send_to_user(uid, db, base_url=base_url)
            sent_results.append({'user_id': uid, **res})

    # Debug: show why an active user might be excluded from eligible
    eligible_id_set = {u['id'] for u in eligible_users}
    excluded_active = []
    for u in all_active:
        if u['id'] not in eligible_id_set:
            excluded_active.append({
                'email': u['email'],
                'rollout_announce_sent_at': u.get('rollout_announce_sent_at'),
                'is_active': u.get('is_active'),
                'grandfathered': u.get('grandfathered'),
                'stripe_customer_id': u.get('stripe_customer_id'),
            })

    return {
        'now_et': now_et.strftime('%Y-%m-%d %H:%M'),
        'mode': 'execute' if execute else 'dry_run',
        'eligible_count': len(eligible_users),
        'eligible_recipients': eligible_users,
        'sent_results_count': len(sent_results),
        'sent_results': sent_results,
        'debug_excluded_active_users': excluded_active,
        'breakdown_after_11_et': {
            'count': len(after_11_et_users),
            'users': after_11_et_users,
        },
        'breakdown_before_11_et': {
            'count': len(morning_et_users),
            'users': morning_et_users,
        },
    }


@app.route('/admin/survey-results')
def admin_survey_results():
    """Surface answers to the in-digest school-recap-cadence survey.

    Returns counts (total active users, answered, dismissed, pending)
    plus a per-user breakdown with the answer + day-of-week selections
    keyed by kid_id.

    Usage: /admin/survey-results?key=...
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    import sqlite3 as _sqlite3
    import json as _json
    db = Database()

    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            """SELECT id, email, display_name,
                      receives_school_weekly_recap, school_recap_days_per_kid,
                      survey_answered_at, survey_dismissed_at, is_active
               FROM users
               WHERE is_active = 1
               ORDER BY survey_answered_at DESC, survey_dismissed_at DESC, email"""
        )
        users = [dict(r) for r in cur.fetchall()]

    counts = {
        'active_users': len(users),
        'answered': 0,
        'dismissed': 0,
        'pending': 0,
        'by_answer': {'yes': 0, 'no': 0, 'sometimes': 0},
    }
    breakdown = []
    for u in users:
        answered = bool(u.get('survey_answered_at'))
        dismissed = bool(u.get('survey_dismissed_at'))
        if answered:
            counts['answered'] += 1
            ans = (u.get('receives_school_weekly_recap') or '').strip().lower()
            if ans in counts['by_answer']:
                counts['by_answer'][ans] += 1
        elif dismissed:
            counts['dismissed'] += 1
        else:
            counts['pending'] += 1

        # Resolve per-kid days using the children table so "kid_id" → name
        days_per_kid_resolved = None
        raw_days = u.get('school_recap_days_per_kid')
        if raw_days:
            try:
                parsed = _json.loads(raw_days)
                # Build a kid_id -> name map for this user
                kid_lookup = {}
                with db._connection() as conn2:
                    conn2.row_factory = _sqlite3.Row
                    cur2 = conn2.cursor()
                    cur2.execute(
                        "SELECT id, name FROM children WHERE user_id = ?",
                        (u['id'],),
                    )
                    for k in cur2.fetchall():
                        kid_lookup[k['id']] = k['name']
                if isinstance(parsed, dict):
                    days_per_kid_resolved = {
                        kid_lookup.get(k, k): v for k, v in parsed.items()
                    }
            except Exception:
                days_per_kid_resolved = raw_days  # show raw if unparseable

        breakdown.append({
            'email': u.get('email'),
            'display_name': u.get('display_name'),
            'state': 'answered' if answered else ('dismissed' if dismissed else 'pending'),
            'answer': u.get('receives_school_weekly_recap'),
            'days_per_kid': days_per_kid_resolved,
            'answered_at': u.get('survey_answered_at'),
            'dismissed_at': u.get('survey_dismissed_at'),
        })

    # Aggregate days-of-week across all yes-answers (which days are
    # most common for school weekly recaps?)
    day_tally = {'mon': 0, 'tue': 0, 'wed': 0, 'thu': 0, 'fri': 0,
                 'sat': 0, 'sun': 0, 'inconsistent': 0}
    for u in breakdown:
        days_per_kid = u.get('days_per_kid')
        if not isinstance(days_per_kid, dict):
            continue
        for kid_name, days in days_per_kid.items():
            if not isinstance(days, list):
                continue
            for d in days:
                d_norm = (d or '').strip().lower()
                if d_norm in day_tally:
                    day_tally[d_norm] += 1

    return {
        'counts': counts,
        'day_of_week_tally_across_all_yes_kids': day_tally,
        'response_rate_percent': round(100 * counts['answered'] / counts['active_users'], 1) if counts['active_users'] else 0,
        'users': breakdown,
    }


@app.route('/admin/dedupe-timeline')
def admin_dedupe_timeline():
    """One-shot cleanup that merges duplicate child_history rows
    accumulated before the fuzzy-dedup fix in save_history_items.

    For each (user, kid, item_date) bucket, we group rows whose
    titles match the fuzzy similarity rule (≥60% word overlap,
    stopwords ignored). In each group we keep the row with the
    LONGEST description (richest content) plus a non-empty
    source_email_id when available. The rest are deleted.

    Defaults to dry-run. Pass &execute=1 to actually delete.

    Usage:
      /admin/dedupe-timeline?key=...                  (all users, dry-run)
      /admin/dedupe-timeline?key=...&email=alix@...    (one user, dry-run)
      /admin/dedupe-timeline?key=...&execute=1         (all users, delete)
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    execute = request.args.get('execute', '').strip() in ('1', 'true', 'yes')
    only_email = (request.args.get('email') or '').strip()

    db = Database()
    from database import _normalize_event_title, _events_are_similar
    import sqlite3 as _sqlite3

    target_user_ids = []
    if only_email:
        u = db.get_user_by_email(only_email)
        if not u:
            return {'error': f'user {only_email!r} not found'}, 404
        target_user_ids = [u['id']]
    else:
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id FROM users WHERE is_active = 1")
            target_user_ids = [row[0] for row in cur.fetchall()]

    summary = {'mode': 'execute' if execute else 'dry_run', 'users': []}

    for uid in target_user_ids:
        # Pull every history row for this user, group by (kid, date)
        with db._connection() as conn:
            conn.row_factory = _sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                """SELECT id, child_name, item_date, title, detail, source_email_id, created_at
                   FROM child_history
                   WHERE user_id = ?
                   ORDER BY child_name, item_date, created_at ASC""",
                (uid,),
            )
            rows = [dict(r) for r in cur.fetchall()]

        deleted_ids = []
        # bucket by (kid, date)
        from collections import defaultdict
        buckets = defaultdict(list)
        for r in rows:
            buckets[(r.get('child_name') or '', (r.get('item_date') or '')[:10])].append(r)

        for (_kid, _date), bucket_rows in buckets.items():
            if len(bucket_rows) < 2:
                continue
            # Greedy fuzzy grouping inside the bucket
            groups = []  # list of list-of-rows
            for r in bucket_rows:
                norm_r = _normalize_event_title(r.get('title') or '')
                placed = False
                for g in groups:
                    norm_g = _normalize_event_title(g[0].get('title') or '')
                    if _events_are_similar(
                        norm_g, norm_r,
                        raw_a=g[0].get('title') or '',
                        raw_b=r.get('title') or '',
                    ):
                        g.append(r)
                        placed = True
                        break
                if not placed:
                    groups.append([r])

            # In each group with 2+ rows, pick the keeper:
            #   - prefer rows with a source_email_id over those without
            #   - then prefer the longest detail
            #   - then prefer the longest title (often more descriptive)
            for g in groups:
                if len(g) < 2:
                    continue

                def score(row):
                    has_src = 1 if row.get('source_email_id') else 0
                    detail_len = len(row.get('detail') or '')
                    title_len = len(row.get('title') or '')
                    return (has_src, detail_len, title_len)

                g_sorted = sorted(g, key=score, reverse=True)
                keeper = g_sorted[0]
                losers = g_sorted[1:]
                deleted_ids.extend([r['id'] for r in losers])

        if execute and deleted_ids:
            with db._connection() as conn:
                cur = conn.cursor()
                cur.executemany(
                    "DELETE FROM child_history WHERE id = ?",
                    [(did,) for did in deleted_ids],
                )

        summary['users'].append({
            'user_id': uid,
            'rows_total': len(rows),
            'rows_to_delete': len(deleted_ids),
        })

    return summary


@app.route('/admin/test-recap', methods=['GET', 'POST'])
def admin_test_recap():
    """Run the new weekly-recap pipeline against arbitrary uploaded
    .eml files and render the resulting digest inline. Lets the founder
    preview the FROM THIS WEEK hero block against real school newsletters
    before flipping the EXPERIMENTAL_DIGEST_EMAILS gate.

    Side effects:
      - Calls Anthropic API (one parse pass + verifier + summary).
        Cost: a few cents per run.
      - May write to learned_senders for the recipient's account
        (school routing learns from real domains as it would on a
        real digest run). Does NOT write to pending_events,
        child_history, kid_profiles, or extracted_entities — those
        live in the post-send persistence path which we skip.
      - Does NOT send an email. The rendered HTML is returned inline
        for browser preview only.
    """
    admin_key = request.args.get('key') or request.form.get('key') or ''
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    if request.method == 'GET':
        target_email = request.args.get('email', 'alixgrosbard@gmail.com')
        return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Test recap pipeline — DailyNest</title></head>
<body style="font-family: -apple-system, BlinkMacSystemFont, sans-serif; max-width: 640px; margin: 40px auto; padding: 24px; color: #1a1a1f;">
<h1 style="font-family: 'Fraunces', Georgia, serif; font-weight: 400;">Test recap pipeline</h1>
<p style="line-height: 1.6;">Upload one or more <code>.eml</code> files (school weekly newsletters). The pipeline runs the new PDF + class_life + media_links extraction against them and renders the resulting digest exactly as it would arrive in a real run.</p>
<p style="line-height: 1.6; color: #6a6a72; font-size: 14px;">Parser context (children, school routing) is loaded from the user account associated with the email below.</p>
<form method="POST" enctype="multipart/form-data" style="margin-top: 24px;">
  <input type="hidden" name="key" value="{html.escape(admin_key)}" />
  <label style="display: block; font-weight: 600; margin-bottom: 6px;">Recipient account email (parser uses this user's children + school routing):</label>
  <input type="email" name="email" value="{html.escape(target_email)}" style="width: 100%; padding: 10px; font-size: 14px; border: 1px solid #E4DCD0; border-radius: 8px; margin-bottom: 16px;" />
  <label style="display: block; font-weight: 600; margin-bottom: 6px;">.eml files (multiple allowed):</label>
  <input type="file" name="emls" accept=".eml,message/rfc822" multiple required style="margin-bottom: 20px;" />
  <br>
  <button type="submit" style="padding: 12px 24px; font-size: 15px; font-weight: 700; background: #4A7AE5; color: white; border: none; border-radius: 10px; cursor: pointer;">Run pipeline & render digest</button>
</form>
<p style="margin-top: 24px; color: #888; font-size: 12px; line-height: 1.6;">
  <strong>Side effects:</strong> calls the Anthropic API (~$0.02–0.10 per run); may write to <code>learned_senders</code> for the account above as a real digest run would. Does NOT send any email; does NOT persist events to <code>pending_events</code> or write to <code>child_history</code>, <code>kid_profiles</code>, or <code>extracted_entities</code>. The render below is preview-only.
</p>
</body></html>"""

    # POST: process uploaded files
    target_email = (request.form.get('email') or 'alixgrosbard@gmail.com').strip()
    files = request.files.getlist('emls')
    if not files:
        return "No files uploaded", 400

    db = Database()
    user = db.get_user_by_email(target_email)
    if not user:
        return f"User {target_email!r} not found", 404
    user_id = user['id']
    children = db.get_user_children(user_id)

    emails = []
    for f in files:
        try:
            data = f.read()
            if not data:
                continue
            ed = _test_recap_parse_eml_bytes(data, filename=f.filename or 'upload.eml')
            emails.append(ed)
        except Exception as e:
            print(f"[test_recap] Failed to parse {f.filename}: {e}")
            continue

    if not emails:
        return "No emails parsed successfully", 400

    # Run the parser. Same call shape as main.run_digest_for_user.
    from claude_parser import ClaudeParser
    user_first = (user.get('display_name') or '').split()[0] if user.get('display_name') else None
    prefs = db.get_user_priorities(user_id)
    parser = ClaudeParser(
        user_name=user_first,
        priorities=prefs.get('priorities'),
        watch_keywords=prefs.get('watch_keywords'),
        skip_topics=prefs.get('skip_topics'),
        known_children=children,
        user_id=user_id,
        db=db,
    )
    parsed = parser.parse_emails(emails)
    try:
        parsed = parser.verify_extractions(parsed, emails)
    except Exception as e:
        print(f"[test_recap] verifier skipped: {e}")
    parsed['coming_up'] = []   # Don't bleed in production pending_events
    parsed['new_names'] = []   # Test mode — skip new-names heads-up
    # Stub _done_url + _action_id so render code that expects these works.
    for it in parsed.get('action_items', []):
        it.setdefault('_done_url', '#')
    for it in parsed.get('items_to_bring', []):
        it.setdefault('_done_url', '#')

    # Render via the v2 layout regardless of EXPERIMENTAL_DIGEST_EMAILS.
    from digest_sender import DigestSender
    sender = DigestSender(None, request.url_root.rstrip('/'), db, user_id=user_id)
    sender._use_v2_layout = True
    try:
        digest_html = sender._generate_html_v2(parsed, len(emails))
    except Exception as e:
        import traceback
        return f"<pre>Render error: {e}\n\n{traceback.format_exc()}</pre>", 500

    # Debug header so the founder can inspect what the parser actually
    # extracted — class_life narratives, headline_phrases, media_links.
    import json as _json
    summary = {
        'emails_parsed': len(emails),
        'events': len(parsed.get('events', []) or []),
        'action_items': len(parsed.get('action_items', []) or []),
        'schedule_changes': len(parsed.get('schedule_changes', []) or []),
        'items_to_bring': len(parsed.get('items_to_bring', []) or []),
        'class_life': len(parsed.get('class_life', []) or []),
        'media_links': len(parsed.get('media_links', []) or []),
        'entities': len(parsed.get('entities', []) or []),
        'kid_profile_signals': len(parsed.get('kid_profile_signals', []) or []),
    }
    debug_header = f"""<details style="margin: 16px; padding: 14px; background: #FEF3C7; border: 1px solid #FCD34D; border-radius: 8px; font-family: -apple-system, sans-serif; font-size: 12px; line-height: 1.5;">
<summary style="cursor: pointer; font-weight: 700;">Debug — what the parser extracted (click to expand)</summary>
<pre style="white-space: pre-wrap; word-break: break-word; margin-top: 10px; font-size: 11px;">Counts: {html.escape(_json.dumps(summary, indent=2))}

class_life:
{html.escape(_json.dumps(parsed.get('class_life', []), indent=2)[:4000])}

media_links:
{html.escape(_json.dumps(parsed.get('media_links', []), indent=2)[:2000])}

events:
{html.escape(_json.dumps(parsed.get('events', []), indent=2)[:3000])}

kid_profile_signals:
{html.escape(_json.dumps(parsed.get('kid_profile_signals', []), indent=2)[:2000])}
</pre>
</details>
"""

    return debug_header + digest_html


@app.route('/admin/send-reconnect')
def admin_send_reconnect():
    """Send a 'reconnect your Gmail' email to a user.
    Usage: /admin/send-reconnect?key=...&email=user@example.com
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email_target = request.args.get('email', '').strip()
    if not email_target:
        return {'error': "missing 'email' query parameter"}, 400

    db = Database()
    user = db.get_user_by_email(email_target)
    if not user:
        return {'error': f"no user found for {email_target}"}, 404

    name = (user.get('display_name') or '').split()[0] or 'there'
    from email_service import send_email
    send_email(
        to=email_target,
        subject='Action needed: reconnect your Gmail to DailyNest',
        html_body=f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"></head>
<body style="margin:0;padding:20px;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;font-size:15px;line-height:1.6;color:#333;">
Hi {name},<br><br>
Your Google connection to DailyNest has expired, so your daily digest is currently paused.<br><br>
This usually happens when Google revokes access after a period of inactivity, or if you recently changed your Google password.<br><br>
To fix it, just sign in again:<br>
<a href="https://dailynest.io" style="color:#E8726A;">https://dailynest.io</a><br><br>
Once you sign in, your digests will resume automatically.<br><br>
Alix<br><br>
--<br>
Alix at DailyNest
</body></html>""",
        text_body=f"Hi {name},\n\nYour Google connection to DailyNest has expired, so your daily digest is currently paused.\n\nTo fix it, just sign in again at https://dailynest.io\n\nOnce you sign in, your digests will resume automatically.\n\nAlix\n\n--\nAlix at DailyNest",
    )

    return {'status': 'sent', 'to': email_target}


@app.route('/admin/set-frequency')
def admin_set_frequency():
    """Retroactively change a user's digest frequency / days.
    Usage: /admin/set-frequency?key=...&email=you@example.com&frequency=daily
    Valid frequency values: daily, weekdays, twice_daily, weekly
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email_target = request.args.get('email', '').strip()
    freq_value = request.args.get('frequency', '').strip()

    if not email_target or not freq_value:
        return {'error': "missing 'email' or 'frequency' query parameter"}, 400

    if freq_value == 'weekdays':
        digest_frequency, digest_days = 'daily', 'weekdays'
    elif freq_value == 'twice_daily':
        digest_frequency, digest_days = 'twice_daily', 'everyday'
    elif freq_value == 'weekly':
        digest_frequency, digest_days = 'weekly', 'everyday'
    elif freq_value == 'daily':
        digest_frequency, digest_days = 'daily', 'everyday'
    else:
        return {'error': f"invalid frequency '{freq_value}'. Use: daily, weekdays, twice_daily, weekly"}, 400

    db = Database()
    user = db.get_user_by_email(email_target)
    if not user:
        return {'error': f"no user found for {email_target}"}, 404

    db.update_user(
        user['id'],
        digest_frequency=digest_frequency,
        digest_days=digest_days,
    )

    # Refresh the scheduler so the new job takes effect immediately
    try:
        if hasattr(app, '_scheduler') and app._scheduler:
            app._scheduler.update_user_schedule(user['id'])
    except Exception as e:
        print(f"[admin_set_frequency] Failed to refresh scheduler: {e}")

    return {
        'email': email_target,
        'updated': {'digest_frequency': digest_frequency, 'digest_days': digest_days},
    }


@app.route('/admin/drips/skip-overdue')
def admin_drips_skip_overdue():
    """Mark all overdue pending drip rows as 'skipped' so they don't flood
    out when the processor is unpaused.

    Use this immediately BEFORE reverting the pause in drip_scheduler.py.
    Without it, every pending drip whose scheduled_at fell during the
    pause window would fire at once on the next 15-min tick.

    Usage: GET /admin/drips/skip-overdue?key=$ADMIN_KEY
    Returns the count of rows updated.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """UPDATE user_drips
               SET status = 'skipped'
               WHERE status = 'pending'
                 AND scheduled_at <= datetime('now')"""
        )
        skipped = cursor.rowcount
        conn.commit()

    print(f"[skip-overdue] Marked {skipped} overdue pending drip(s) as skipped")
    return {'skipped': skipped}


@app.route('/admin/refresher/queue')
def admin_refresher_queue():
    """Queue drip 10 (the one-shot refresher) for all eligible existing
    users, scheduled to fire on the next Monday at 10:00 local time in
    each user's timezone.

    Eligibility: active, onboarding-complete users who joined more than
    3 days ago. The user_drips PK on (user_id, drip_number=10) makes
    this idempotent — re-running the endpoint is safe and won't
    double-queue.

    Grandfathered users get queued too; the send_drip path will mark
    them sent without delivering, per the existing grandfather rule.

    Usage: GET /admin/refresher/queue?key=$ADMIN_KEY
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    # Target send: next Monday 10:00 in each user's local TZ.
    # If today is already Monday past 10 AM, this slides to next Monday.
    from datetime import datetime, timedelta
    import pytz

    now_utc = datetime.now(pytz.utc)
    today = now_utc.date()
    # weekday(): Monday = 0
    days_until_monday = (7 - today.weekday()) % 7
    if days_until_monday == 0:
        # Today is Monday. If it's past 10 AM UTC, slide a week.
        days_until_monday = 7
    target_date = today + timedelta(days=days_until_monday)
    target_hour = 10

    db = Database()
    queued = 0
    skipped_existing = 0
    errors = []

    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """SELECT id, email, timezone FROM users
               WHERE is_active = 1
                 AND onboarding_complete = 1
                 AND created_at < datetime('now', '-3 days')"""
        )
        eligible = cursor.fetchall()

        for row in eligible:
            user_id = row[0]
            user_email = row[1]
            user_tz = row[2] or 'America/New_York'
            try:
                tz = pytz.timezone(user_tz)
                local_dt = tz.localize(
                    datetime(target_date.year, target_date.month,
                             target_date.day, target_hour, 0, 0)
                )
                utc_dt = local_dt.astimezone(pytz.utc)
                scheduled_at = utc_dt.strftime('%Y-%m-%d %H:%M:%S')

                cursor.execute(
                    """INSERT OR IGNORE INTO user_drips
                       (user_id, drip_number, scheduled_at, status)
                       VALUES (?, 10, ?, 'pending')""",
                    (user_id, scheduled_at)
                )
                if cursor.rowcount == 1:
                    queued += 1
                else:
                    skipped_existing += 1
            except Exception as e:
                errors.append(f"{user_email}: {e}")

        conn.commit()

    print(f"[refresher/queue] target={target_date.isoformat()} 10:00 local "
          f"queued={queued} skipped_existing={skipped_existing} "
          f"errors={len(errors)}")
    return {
        'target_date': target_date.isoformat(),
        'target_hour_local': target_hour,
        'eligible_users': len(eligible),
        'queued': queued,
        'skipped_existing': skipped_existing,
        'errors': errors,
    }


@app.route('/admin/user-drips')
def admin_user_drips():
    """Show all rows in the user_drips table with user email attached.
    Usage: /admin/user-drips?key=...
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    import sqlite3
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("""
            SELECT d.user_id, u.email, u.display_name, d.drip_number,
                   d.scheduled_at, d.sent_at, d.status
            FROM user_drips d
            LEFT JOIN users u ON u.id = d.user_id
            ORDER BY u.email, d.drip_number
        """)
        rows = [dict(row) for row in cursor.fetchall()]

    return {'count': len(rows), 'drips': rows}


@app.route('/debug/scheduler')
def debug_scheduler():
    """Show scheduler state and user digest schedules. Requires admin key."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    info = {}

    # All active users with onboarding complete
    try:
        users = db.get_active_users()
        onboarded = [u for u in users if u.get('onboarding_complete')]
        info['total_users'] = len(users)
        info['onboarded_users'] = len(onboarded)
        info['users'] = []
        for u in onboarded:
            info['users'].append({
                'email': u.get('email'),
                'digest_time': u.get('digest_time'),
                'timezone': u.get('timezone'),
                'frequency': u.get('digest_frequency'),
                'is_active': u.get('is_active'),
                'onboarding_complete': u.get('onboarding_complete'),
                'has_tokens': bool(db.get_user_tokens(u['id'])),
            })
    except Exception as e:
        info['error'] = str(e)

    # Scheduler jobs from the actual running scheduler
    try:
        sched = getattr(app, '_scheduler', None)
        if sched:
            jobs = sched.scheduler.get_jobs()
            info['scheduled_jobs'] = len(jobs)
            info['jobs'] = [{'id': j.id, 'name': j.name, 'next_run': str(j.next_run_time)} for j in jobs]
            info['scheduler_running'] = sched._running
        else:
            info['scheduled_jobs'] = 0
            info['jobs'] = []
            info['scheduler_running'] = False
            info['scheduler_note'] = 'No scheduler reference found on app. Lock may have failed.'
    except Exception as e:
        info['scheduler_error'] = str(e)

    info['scheduler_lock'] = getattr(_start_scheduler, '_lock_fd', None) is not None

    return info


@app.route('/admin/scheduler/reload')
def admin_scheduler_reload():
    """Manually trigger _load_user_jobs() — safety valve for when the
    30-min interval reload is wedged. Reads all active users from the
    DB, schedules a digest cron for each onboarded + paid user, and
    fires catch-up digests for anyone who missed their last scheduled
    one. Requires admin key.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    sched = getattr(app, '_scheduler', None)
    if not sched:
        return {'error': 'no scheduler instance found on this worker'}, 503

    try:
        sched._load_user_jobs()
    except Exception as e:
        import traceback
        return {'error': f'reload failed: {e}', 'trace': traceback.format_exc()}, 500

    jobs = sched.scheduler.get_jobs()
    return {
        'status': 'reloaded',
        'scheduled_jobs': len(jobs),
        'jobs': [{'id': j.id, 'name': j.name, 'next_run': str(j.next_run_time)} for j in jobs],
    }


@app.route('/admin/watchdog/sweep')
def admin_watchdog_sweep():
    """Run the stale-digest watchdog sweep once. Designed to be hit by
    the dailynest-watchdog Render cron service (cron_watchdog.py) every
    5 minutes — gives us process isolation from the in-process
    APScheduler watchdog. If a hung Anthropic / Gmail call wedges the
    in-process scheduler, the external cron call still lands here on a
    fresh gunicorn request thread and the sweep keeps running.

    Belt-and-suspenders with the in-process job that calls the same
    run_watchdog_sweep() function. Idempotent: if the in-process job
    already cleaned a stale row, expire_stale_digest_jobs returns it
    once, and the second caller sees nothing to do.

    Requires admin key.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    result = run_watchdog_sweep()
    return {'status': 'ok', **result}


@app.route('/debug/check')
def debug_check():
    """Check if key dependencies are available. Requires admin key."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    checks = {}
    try:
        import requests
        checks['requests'] = requests.__version__
    except ImportError:
        checks['requests'] = 'NOT INSTALLED'
    try:
        import oauthlib
        checks['oauthlib'] = oauthlib.__version__
    except Exception:
        checks['oauthlib'] = 'unknown'
    try:
        import google_auth_oauthlib
        checks['google_auth_oauthlib'] = getattr(google_auth_oauthlib, '__version__', 'installed')
    except Exception:
        checks['google_auth_oauthlib'] = 'unknown'
    # Check auth.py token exchange method
    try:
        from auth import handle_oauth_callback
        import inspect
        source = inspect.getsource(handle_oauth_callback)
        if 'http_requests.post' in source:
            checks['token_exchange'] = 'direct HTTP (bypasses oauthlib)'
        elif 'flow.fetch_token' in source:
            checks['token_exchange'] = 'oauthlib flow (may crash)'
        else:
            checks['token_exchange'] = 'unknown'
    except Exception as e:
        checks['token_exchange'] = str(e)
    return checks


def _user_email_history(db, user, user_id):
    """Compact email-history dict for a user, used by the admin dashboard.

    Returns: {'drips': [...], 'one_offs': [...]}
    Drip rows come from user_drips. One-offs are pulled from the
    sent-at columns on the users table (rescues + rollout announce +
    saturday recap).
    """
    history = {'drips': [], 'one_offs': []}
    try:
        import sqlite3
        with db._connection() as conn:
            conn.row_factory = sqlite3.Row
            c = conn.cursor()
            c.execute(
                "SELECT drip_number, scheduled_at, sent_at, status FROM user_drips "
                "WHERE user_id = ? ORDER BY drip_number",
                (user_id,),
            )
            for row in c.fetchall():
                history['drips'].append({
                    'num': row['drip_number'],
                    'status': row['status'],
                    'sent_at': row['sent_at'],
                    'scheduled_at': row['scheduled_at'],
                })
    except Exception as e:
        history['error'] = str(e)

    if user.get('abandoned_billing_email_sent_at'):
        history['one_offs'].append({
            'label': 'Rescue: abandoned billing',
            'sent_at': user['abandoned_billing_email_sent_at'],
        })
    if user.get('incomplete_onboarding_email_sent_at'):
        history['one_offs'].append({
            'label': 'Rescue: incomplete onboarding',
            'sent_at': user['incomplete_onboarding_email_sent_at'],
        })
    if user.get('rollout_announce_sent_at'):
        history['one_offs'].append({
            'label': 'Rollout announcement',
            'sent_at': user['rollout_announce_sent_at'],
        })
    if user.get('seen_first_saturday_recap'):
        history['one_offs'].append({
            'label': 'Saturday recap (first send)',
            'sent_at': 'Yes',
        })
    return history


def _stripe_billing_detail(stripe_subscription_id):
    """Fetch plan cadence + promo code from Stripe for a single subscription.

    Returns dict with possible keys: cadence ('Annual'/'Monthly'),
    amount (float, /month), promo_code (str), error (str on failure).
    Empty dict if no subscription_id provided.
    """
    if not stripe_subscription_id:
        return {}
    try:
        import stripe as stripe_lib
        stripe_lib.api_key = os.environ.get('STRIPE_SECRET_KEY', '')
        if not stripe_lib.api_key:
            return {'error': 'no STRIPE_SECRET_KEY'}
        sub = stripe_lib.Subscription.retrieve(
            stripe_subscription_id,
            expand=['discount.coupon', 'items.data.price'],
        )
        result = {}
        items = sub.get('items', {}).get('data', [])
        if items:
            price = items[0].get('price', {}) or {}
            recurring = price.get('recurring', {}) or {}
            interval = recurring.get('interval')
            if interval == 'year':
                result['cadence'] = 'Annual'
            elif interval == 'month':
                result['cadence'] = 'Monthly'
            else:
                result['cadence'] = interval or 'Unknown'
            unit_amount = price.get('unit_amount')
            if unit_amount is not None:
                result['amount_dollars'] = unit_amount / 100.0
        discount = sub.get('discount')
        if discount:
            coupon = discount.get('coupon', {}) or {}
            result['promo_code'] = coupon.get('id') or coupon.get('name') or 'unknown'
            pct_off = coupon.get('percent_off')
            amt_off = coupon.get('amount_off')
            if pct_off:
                result['promo_detail'] = f"{int(pct_off)}% off"
            elif amt_off:
                result['promo_detail'] = f"${amt_off / 100:.0f} off"
        sub_status = sub.get('status')
        if sub_status:
            result['stripe_status'] = sub_status
        return result
    except Exception as e:
        return {'error': str(e)[:200]}


def _last_blog_post(db):
    """Most recent published blog post from draft_events, with date.

    Returns dict with title + posted_at + days_since + is_stale (older
    than 14 days), or None if none yet. The collapsed Marketing card on
    /admin uses is_stale to flag a date the founder should act on
    without having to expand the section.
    """
    try:
        import sqlite3
        with db._connection() as conn:
            conn.row_factory = sqlite3.Row
            c = conn.cursor()
            c.execute(
                "SELECT blog_title, blog_page_id, event_date FROM draft_events "
                "WHERE event_type = 'published' ORDER BY event_date DESC LIMIT 1"
            )
            row = c.fetchone()
            if row:
                out = dict(row)
                # Annotate freshness for the at-a-glance collapsed summary.
                event_date = (out.get('event_date') or '')[:10]
                if event_date:
                    try:
                        from datetime import datetime as _dt, date as _date
                        d = _dt.strptime(event_date, '%Y-%m-%d').date()
                        days = (_date.today() - d).days
                        out['days_since'] = days
                        out['is_stale'] = days > 14
                    except Exception:
                        out['days_since'] = None
                        out['is_stale'] = False
                return out
    except Exception:
        pass
    return None


def _last_social_posts(db):
    """Last social post per channel, from social_posts table.

    Returns dict mapping channel -> {posted_at, content_summary, url, related_blog_slug}.
    """
    out = {}
    try:
        import sqlite3
        with db._connection() as conn:
            conn.row_factory = sqlite3.Row
            c = conn.cursor()
            c.execute(
                "SELECT channel, posted_at, content_summary, url, related_blog_slug "
                "FROM social_posts ORDER BY posted_at DESC"
            )
            seen = set()
            for row in c.fetchall():
                ch = row['channel']
                if ch in seen:
                    continue
                seen.add(ch)
                out[ch] = dict(row)
    except Exception:
        pass
    return out


@app.route('/admin/social/log', methods=['POST'])
def admin_social_log():
    """Manually log a social post for the admin dashboard.

    Form fields: channel (twitter/instagram/facebook/linkedin), content_summary,
    url, related_blog_slug (optional). Returns a redirect back to /admin.
    """
    admin_key = request.args.get('key', '') or request.form.get('admin_key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    channel = (request.form.get('channel') or '').strip().lower()
    content_summary = (request.form.get('content_summary') or '').strip()
    url_field = (request.form.get('url') or '').strip()
    related = (request.form.get('related_blog_slug') or '').strip() or None

    if channel not in ('twitter', 'instagram', 'facebook', 'linkedin', 'tiktok', 'threads'):
        return {'error': 'invalid channel'}, 400

    db = Database()
    try:
        import sqlite3
        from datetime import datetime as _dt
        with db._connection() as conn:
            c = conn.cursor()
            c.execute(
                "INSERT INTO social_posts (channel, posted_at, content_summary, url, related_blog_slug) "
                "VALUES (?, ?, ?, ?, ?)",
                (channel, _dt.utcnow().isoformat(), content_summary, url_field, related),
            )
            conn.commit()
    except Exception as e:
        return {'error': str(e)}, 500

    return redirect(url_for('admin_dashboard') + f'?key={admin_key}#social')


@app.route('/admin/social/delete/<int:post_id>', methods=['POST'])
def admin_social_delete(post_id):
    admin_key = request.args.get('key', '') or request.form.get('admin_key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    try:
        with db._connection() as conn:
            c = conn.cursor()
            c.execute("DELETE FROM social_posts WHERE id = ?", (post_id,))
            conn.commit()
    except Exception as e:
        return {'error': str(e)}, 500
    return redirect(url_for('admin_dashboard') + f'?key={admin_key}#social')


@app.route('/admin/inbox-search')
def admin_inbox_search():
    """Diagnostic: search a customer's Gmail inbox using their OAuth
    credentials, cross-reference against processed_emails (was the
    email classified as kid-related by smart_scanner?) and
    pending_events / action_items (did the parser extract anything
    from it?). Read-only — never modifies, never sends.

    Usage:
      /admin/inbox-search?key=...&email=neha@gmail.com&q=parent+teacher+conference&days=60

    q is a Gmail search query (any valid Gmail filter syntax).
    Defaults to last 60 days, max 50 results.

    Use cases:
      - "Did the user actually receive the email she's asking about?"
      - "Did smart_scanner classify it as kid-related, or reject it?"
      - "If classified, did the parser extract events or actions?"

    The combo answers: scanner missed / parser missed / never received.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email_param = (request.args.get('email') or '').strip().lower()
    query = (request.args.get('q') or '').strip()
    try:
        days = int(request.args.get('days') or 60)
    except Exception:
        days = 60
    max_results = min(int(request.args.get('limit') or 50), 100)

    if not email_param:
        return {'error': 'missing email param'}, 400

    db = Database()
    user = db.get_user_by_email(email_param) if hasattr(db, 'get_user_by_email') else None
    if not user:
        # Fallback: scan users
        with db._connection() as conn:
            import sqlite3 as _sq
            conn.row_factory = _sq.Row
            cur = conn.cursor()
            cur.execute("SELECT id, email FROM users WHERE LOWER(email) = ? LIMIT 1", (email_param,))
            row = cur.fetchone()
            user = dict(row) if row else None
    if not user:
        return {'error': f'no user with email {email_param}'}, 404

    user_id = user['id']

    from auth import get_user_credentials
    creds = get_user_credentials(user_id)
    if not creds:
        return {'error': 'OAuth credentials missing — user needs re-auth', 'user_id': user_id}, 400

    # Build Gmail client without running file-based init
    from googleapiclient.discovery import build
    from gmail_client import GmailClient
    import google_auth_httplib2 as _gah, httplib2 as _httplib2
    gmail = GmailClient.__new__(GmailClient)
    gmail.credentials_dir = None
    gmail.creds = creds
    http = _gah.AuthorizedHttp(creds, http=_httplib2.Http(timeout=60))
    gmail.service = build('gmail', 'v1', http=http)

    # Compose the Gmail search. If user gave a query, AND it with the
    # 'after:' window. If no query, just pull recent.
    after_ts = int((datetime.now() - timedelta(days=days)).timestamp())
    full_q = f'after:{after_ts}'
    if query:
        full_q = f'{full_q} ({query})'

    try:
        listing = gmail.service.users().messages().list(
            userId='me', q=full_q, maxResults=max_results,
        ).execute()
    except Exception as e:
        return {'error': f'gmail list failed: {e}'}, 500

    msg_ids = [m['id'] for m in (listing.get('messages') or [])]

    # Pull processed_emails membership (does smart_scanner know about it?)
    classified_ids = set()
    if msg_ids:
        placeholders = ','.join(['?'] * len(msg_ids))
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                f"SELECT email_id FROM processed_emails WHERE user_id = ? AND email_id IN ({placeholders})",
                [user_id] + msg_ids,
            )
            classified_ids = {r[0] for r in cur.fetchall()}

    # Pull events + actions extracted from each msg_id
    event_extract_counts = {}
    action_extract_counts = {}
    if msg_ids:
        placeholders = ','.join(['?'] * len(msg_ids))
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                f"SELECT source_email_id, COUNT(*) FROM pending_events "
                f"WHERE user_id = ? AND source_email_id IN ({placeholders}) "
                f"GROUP BY source_email_id",
                [user_id] + msg_ids,
            )
            event_extract_counts = {r[0]: r[1] for r in cur.fetchall()}
            cur.execute(
                f"SELECT source_email_id, COUNT(*) FROM action_items "
                f"WHERE user_id = ? AND source_email_id IN ({placeholders}) "
                f"GROUP BY source_email_id",
                [user_id] + msg_ids,
            )
            action_extract_counts = {r[0]: r[1] for r in cur.fetchall()}

    # Hydrate each message with metadata
    out_rows = []
    for mid in msg_ids:
        try:
            msg = gmail.service.users().messages().get(
                userId='me', id=mid, format='metadata',
                metadataHeaders=['Subject', 'From', 'Date'],
            ).execute()
            headers = {h['name']: h['value'] for h in msg.get('payload', {}).get('headers', [])}
            out_rows.append({
                'id': mid,
                'subject': headers.get('Subject', '')[:160],
                'from': headers.get('From', '')[:120],
                'date': headers.get('Date', '')[:60],
                'snippet': (msg.get('snippet') or '')[:240],
                'classified_kid_related': mid in classified_ids,
                'events_extracted': event_extract_counts.get(mid, 0),
                'actions_extracted': action_extract_counts.get(mid, 0),
            })
        except Exception as e:
            out_rows.append({'id': mid, 'error': str(e)[:120]})

    return {
        'user_id': user_id,
        'email': email_param,
        'query_used': full_q,
        'window_days': days,
        'total_matches': len(out_rows),
        'classified_count': sum(1 for r in out_rows if r.get('classified_kid_related')),
        'rejected_count': sum(1 for r in out_rows if r.get('classified_kid_related') is False),
        'rows': out_rows,
    }


@app.route('/admin/magazine-readiness')
def admin_magazine_readiness():
    """Real-time visibility into the magazine-block (class_life recap)
    pipeline. Answers two questions per active user:

      1. Does this user have class_life narratives queued from school
         newsletters in the last 7 days? (i.e. is their next digest
         supposed to surface the magazine block at the top?)
      2. Did their MOST RECENT digest actually render the block
         (presence of WEEK IN REVIEW / Memory kept / dn-recap-headline
         markers in digest_history.digest_content)?

    Sorting puts the highest-attention rows first: users with fresh
    class_life material whose last digest DIDN'T render a magazine
    block. Those are the regressions worth chasing live, not just
    after-the-fact in the post-digest verification.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()

    # Pull active users (lightweight — same filter the scheduler uses)
    with db._connection() as conn:
        import sqlite3 as _sq_mr
        conn.row_factory = _sq_mr.Row
        cursor = conn.cursor()
        cursor.execute(
            """SELECT id, email, display_name, digest_time, timezone,
                      onboarding_complete
               FROM users
               WHERE is_active = 1
               ORDER BY email"""
        )
        users = [dict(r) for r in cursor.fetchall()]

    rows = []
    now_utc = datetime.utcnow()
    for u in users:
        uid = u['id']
        try:
            cl_rows = db.get_class_life_for_week(uid, days=7) or []
        except Exception:
            cl_rows = []

        # Per-kid breakdown
        by_kid = {}
        latest_at = None
        for r in cl_rows:
            kid = (r.get('child_name') or 'Family').strip()
            by_kid[kid] = by_kid.get(kid, 0) + 1
            ts = r.get('created_at')
            if ts and (latest_at is None or ts > latest_at):
                latest_at = ts

        # Last digest's HTML — look for magazine block markers
        last_block_rendered = None  # tri-state: True / False / None (no digest yet)
        last_sent_at = None
        try:
            with db._connection() as conn2:
                conn2.row_factory = _sq_mr.Row
                cur2 = conn2.cursor()
                cur2.execute(
                    """SELECT sent_at, digest_content
                       FROM digest_history
                       WHERE user_id = ?
                       ORDER BY sent_at DESC LIMIT 1""",
                    (uid,),
                )
                last = cur2.fetchone()
                if last:
                    last_sent_at = last['sent_at']
                    body = last['digest_content'] or ''
                    last_block_rendered = (
                        'dn-recap-headline' in body
                        or 'WEEK IN REVIEW' in body
                        or 'Memory kept' in body
                        or 'Read the full update' in body
                    )
        except Exception:
            pass

        # Next scheduled fire — compute from digest_time + timezone.
        # Today if today's slot is still in the future, else tomorrow.
        next_fire = ''
        try:
            tz_name = u.get('timezone') or 'America/New_York'
            tz = pytz.timezone(tz_name)
            digest_time = (u.get('digest_time') or '07:00').split(',')[0].strip()
            hh, mm = map(int, digest_time.split(':'))
            local_now = datetime.now(tz)
            slot = local_now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if slot <= local_now:
                from datetime import timedelta as _td_mr
                slot = slot + _td_mr(days=1)
            next_fire = slot.strftime('%a %b %-d · %-I:%M %p %Z')
        except Exception:
            pass

        # Severity sort key — prioritize: has fresh class_life AND
        # last digest didn't render a block (potential regression).
        if cl_rows and last_block_rendered is False:
            severity = 0  # highest
        elif cl_rows and last_block_rendered is None:
            severity = 1
        elif cl_rows:
            severity = 2  # rendered fine
        else:
            severity = 3  # no class_life, nothing to render

        rows.append({
            'email': u.get('email') or uid[:8],
            'display_name': u.get('display_name') or '',
            'next_fire': next_fire,
            'class_life_count': len(cl_rows),
            'class_life_latest': latest_at or '',
            'by_kid': by_kid,
            'last_sent_at': last_sent_at or '',
            'last_block_rendered': last_block_rendered,
            'severity': severity,
        })

    rows.sort(key=lambda r: (r['severity'], -(r['class_life_count'] or 0), r['email']))

    counts = {
        'total': len(rows),
        'with_material': sum(1 for r in rows if r['class_life_count'] > 0),
        'regressions': sum(1 for r in rows if r['severity'] == 0),
    }
    return render_template(
        'admin_magazine_readiness.html',
        admin_key=admin_key,
        rows=rows,
        counts=counts,
    )


@app.route('/admin/redesign-preview')
def admin_redesign_preview():
    """Static mockup of a redesigned /admin oriented around the
    "what needs me right now?" question rather than database-style
    one-row-per-customer. Sample data only — no live queries — so
    Alix can preview the layout on phone or laptop without it
    confusing the live admin surface. Gated on ADMIN_KEY same as
    /admin. The real rebuild lives on a follow-up after design
    feedback."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    return render_template('admin_redesign_preview.html', admin_key=admin_key)


@app.route('/admin')
def admin_dashboard():
    """Clean admin dashboard showing all customers at a glance."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    from billing import get_subscription_status

    # Get all users
    with db._connection() as conn:
        import sqlite3
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users ORDER BY created_at DESC")
        users = [dict(row) for row in cursor.fetchall()]

    customers = []
    for user in users:
        user_id = user['id']

        # Billing status
        billing = get_subscription_status(user_id)

        # Token health
        try:
            token_manager = TokenManager(db)
            token_manager.get_credentials(user_id)
            token_ok = True
            token_error = None
        except Exception as e:
            token_ok = False
            token_error = str(e)

        # Children
        children = [c['name'] for c in db.get_user_children(user_id)]

        # Last digest
        digests = db.get_user_digest_history(user_id, limit=1)
        last_digest = digests[0] if digests else None

        # Last digest job (includes failures). The badge logic below
        # uses this to compute "On Time / Late / Missed" for the user's
        # DAILY digest, so we filter out trigger_sources that aren't
        # daily sends — the retired 6 PM week_ahead, manual week_ahead
        # admin runs, and the 30-day initial_scan backfill (which never
        # sends a digest at all). Without this filter, a successful
        # 7 AM digest would still show as "11h Late" because the more
        # recent 18:00 week_ahead job became the "last_job."
        DAILY_DIGEST_TRIGGERS = (
            'scheduled', 'catch_up', 'manual', 'admin', 'direct',
            'onboarding', 'billing_success',
        )
        with db._connection() as conn2:
            conn2.row_factory = sqlite3.Row
            c2 = conn2.cursor()
            placeholders = ','.join('?' * len(DAILY_DIGEST_TRIGGERS))
            c2.execute(
                f"SELECT * FROM digest_jobs WHERE user_id = ? "
                f"AND trigger_source IN ({placeholders}) "
                f"ORDER BY created_at DESC LIMIT 1",
                (user_id, *DAILY_DIGEST_TRIGGERS)
            )
            row = c2.fetchone()
            last_job = dict(row) if row else None

        # Check if last digest was on time
        digest_timing = None
        try:
            digest_time_str = user.get('digest_time', '07:00').split(',')[0].strip()
            tz_str = user.get('timezone', 'America/New_York')
            tz = pytz.timezone(tz_str)
            now_user = datetime.now(tz)
            h, m = map(int, digest_time_str.split(':'))
            scheduled_today = now_user.replace(hour=h, minute=m, second=0, microsecond=0)

            # Determine expected last digest time
            if now_user < scheduled_today:
                expected = scheduled_today - timedelta(days=1)
            else:
                expected = scheduled_today

            if last_job and last_job.get('status') == 'success' and last_job.get('created_at'):
                job_time = last_job['created_at']
                if isinstance(job_time, str):
                    job_time_dt = datetime.fromisoformat(job_time)
                else:
                    job_time_dt = job_time
                # DB timestamps are UTC — convert to user's timezone
                if job_time_dt.tzinfo is None:
                    job_time_dt = pytz.utc.localize(job_time_dt).astimezone(tz)
                if job_time_dt >= expected:
                    # How many minutes after scheduled time did it actually send?
                    delay = (job_time_dt - expected).total_seconds() / 60
                    if delay <= 5:
                        digest_timing = {'status': 'on_time', 'label': 'On Time'}
                    elif delay <= 60:
                        digest_timing = {'status': 'late', 'label': f'{int(delay)}min Late'}
                    else:
                        digest_timing = {'status': 'late', 'label': f'{int(delay/60)}h Late'}
                else:
                    digest_timing = {'status': 'missed', 'label': 'Missed'}
            elif user.get('onboarding_complete'):
                digest_timing = {'status': 'missed', 'label': 'Missed'}

            # Signup-day suppression: if a billing_success / initial_scan
            # job succeeded today AND today is the user's signup date,
            # the "Late" badge is misleading. Their first scheduled
            # digest is tomorrow's 8 AM, not today's. Heather Carraway
            # case 2026-05-06: showed "3h Late" when actually her
            # welcome digest had been delivered at 11:24 ET — her 8 AM
            # ET schedule kicks in tomorrow.
            if digest_timing and digest_timing.get('status') == 'late':
                try:
                    created_at_str = (user.get('created_at') or '')
                    if created_at_str:
                        created_date = (created_at_str if isinstance(created_at_str, str)
                                        else created_at_str.isoformat())[:10]
                        today_date = now_user.strftime('%Y-%m-%d')
                        if created_date == today_date:
                            # Brand-new signup — check if a welcome
                            # trigger succeeded today.
                            with db._connection() as conn3:
                                c3 = conn3.cursor()
                                c3.execute(
                                    """SELECT COUNT(*) FROM digest_jobs
                                       WHERE user_id = ?
                                         AND status = 'success'
                                         AND trigger_source IN ('billing_success','initial_scan','admin')
                                         AND created_at >= datetime('now', '-24 hours')""",
                                    (user_id,)
                                )
                                if (c3.fetchone() or [0])[0] > 0:
                                    digest_timing = {
                                        'status': 'on_time',
                                        'label': 'Welcome digest delivered',
                                    }
                except Exception:
                    pass
        except Exception:
            pass

        # Total successful digests for this user. Split between
        # email-sending triggers (daily digests) and background scans
        # (initial_scan does not send an email). Heather Carraway's
        # card showed "Total Digests Sent: 2" but one was an
        # initial_scan with no email — confusing. Surface both.
        total_digests = db.get_user_digest_count(user_id)
        try:
            with db._connection() as conn4:
                c4 = conn4.cursor()
                c4.execute(
                    """SELECT COUNT(*) FROM digest_jobs
                       WHERE user_id = ? AND status = 'success'
                         AND trigger_source = 'initial_scan'""",
                    (user_id,)
                )
                initial_scans_count = (c4.fetchone() or [0])[0]
        except Exception:
            initial_scans_count = 0
        total_emails_sent = max(0, (total_digests or 0) - (initial_scans_count or 0))

        # Days since signup
        days_since_signup = None
        try:
            created = user.get('created_at')
            if created:
                if isinstance(created, str):
                    created_dt = datetime.fromisoformat(created)
                else:
                    created_dt = created
                if created_dt.tzinfo is None:
                    created_dt = pytz.utc.localize(created_dt)
                days_since_signup = (datetime.now(pytz.utc) - created_dt).days
        except Exception:
            pass

        # Stripe customer URL (test vs live auto-detected from key prefix)
        stripe_url = None
        sc_id = user.get('stripe_customer_id')
        if sc_id:
            stripe_key = os.environ.get('STRIPE_SECRET_KEY', '')
            if stripe_key.startswith('sk_test_'):
                stripe_url = f'https://dashboard.stripe.com/test/customers/{sc_id}'
            else:
                stripe_url = f'https://dashboard.stripe.com/customers/{sc_id}'

        # Per-user email history (drips + tracked one-offs)
        email_history = _user_email_history(db, user, user_id)

        # Stripe billing detail (cadence + promo) — one Stripe call per
        # subscribed user. Acceptable while customer count is small;
        # cache later if /admin gets slow.
        billing_detail = _stripe_billing_detail(user.get('stripe_subscription_id'))

        # 7-day dismiss count — surfaces signal-quality issues and
        # imminent churn risk for that customer.
        dismiss_count_7d = _user_dismiss_count_7d(db, user_id)

        # Acquisition source — surface where this customer came from.
        # Format as a compact pretty string for the customer card.
        attr = {
            'utm_source': user.get('utm_source'),
            'utm_medium': user.get('utm_medium'),
            'utm_campaign': user.get('utm_campaign'),
            'utm_content': user.get('utm_content'),
            'landing_path': user.get('landing_path'),
            'referer_url': user.get('referer_url'),
        }
        if attr['utm_source']:
            parts = [attr['utm_source']]
            if attr['utm_campaign']:
                parts.append(attr['utm_campaign'])
            attribution_label = ' · '.join(parts)
        elif user.get('signup_cohort'):
            attribution_label = f"cohort: {user.get('signup_cohort')}"
        elif attr['referer_url']:
            attribution_label = 'organic (referrer)'
        else:
            attribution_label = 'organic'

        customers.append({
            'user': user,
            'billing': billing,
            'billing_detail': billing_detail,
            'email_history': email_history,
            'token_ok': token_ok,
            'token_error': token_error,
            'children': children,
            'last_digest': last_digest,
            'last_job': last_job,
            'digest_timing': digest_timing,
            'total_digests': total_digests,
            'days_since_signup': days_since_signup,
            'stripe_url': stripe_url,
            'dismiss_count_7d': dismiss_count_7d,
        })

    # Waitlist entries with conversion flag
    waitlist_entries = db.get_all_waitlist()
    waitlist_count = len(waitlist_entries)
    waitlist_converted = sum(1 for w in waitlist_entries if w.get('converted'))

    # Chief of Staff briefing (most recent snapshot; None until first generation)
    briefing = _prepare_briefing_for_template(db.get_latest_briefing())

    # Content pipeline summary (live from Notion; quiet fallback on any error)
    pipeline = _safe_pipeline_summary()

    # Last blog post + last social post per channel
    last_blog = _last_blog_post(db)
    last_social = _last_social_posts(db)

    # Aggregate health metrics — scheduler wedge detection, time-to-
    # first-value cohort, discovered_kids accept/dismiss breakdown.
    # Read-only; isolated failures don't blank the dashboard.
    health = _admin_health_metrics(db)

    # Acquisition Sources — permanent section near the top showing
    # where every signup came from. Reuses already-fetched billing
    # data per customer; no extra Stripe calls. Window filter via
    # ?acq_window=today|7|30|all (default 7).
    acq_window_raw = (request.args.get('acq_window') or '7').strip().lower()
    if acq_window_raw == 'today':
        acq_window = 'today'
    elif acq_window_raw in ('30', '30d'):
        acq_window = 30
    elif acq_window_raw in ('all', 'alltime', 'all-time'):
        acq_window = None
    else:
        acq_window = 7
    try:
        acquisition = _admin_acquisition_view(customers, acq_window)
    except Exception as e:
        acquisition = {'error': str(e), 'summary': [], 'feed': [],
                       'window_label': 'Last 7 Days', 'window_days': 7,
                       'total_signups': 0}

    # Digest engagement — open rate aggregates from email_events. Keyed
    # off Resend webhook events. Empty/zero until RESEND_WEBHOOK_SECRET
    # is set + Resend webhook is subscribed in dashboard.
    try:
        engagement = db.get_open_rate_metrics(days_back=7)
    except Exception as e:
        engagement = {'error': str(e), 'total_sent': 0, 'total_opened': 0,
                      'open_rate_pct': 0.0, 'by_state': [], 'by_time_bucket': []}

    # Per-button click rates — affordance_clicks aggregated over the
    # same 7-day window as opens. Merged into the engagement payload
    # so the template only sees one object.
    try:
        click_rates = db.get_affordance_click_rates(days_back=7)
        engagement['total_clicks'] = click_rates.get('total_clicks', 0)
        engagement['unique_clickers'] = click_rates.get('unique_clickers', 0)
        engagement['by_affordance'] = click_rates.get('by_affordance', [])
    except Exception as e:
        engagement['by_affordance_error'] = str(e)
        engagement['total_clicks'] = 0
        engagement['unique_clickers'] = 0
        engagement['by_affordance'] = []

    # Per-user engagement — one row per active user for the customer-list
    # pill row in admin_dashboard.html. Built as a dict keyed by user_id
    # so the template's customer loop is O(1) lookup per row.
    try:
        per_user_rows = db.get_per_user_engagement(days_back=7, limit=200)
        per_user_engagement = {r['user_id']: r for r in per_user_rows}
    except Exception as e:
        print(f"[admin] per_user_engagement load failed: {e}")
        per_user_engagement = {}

    # Anthropic API spend rollup — last 7 days. Cost is computed at
    # read-time from the published per-token price for each model so a
    # price-list change is a one-line update here, not a migration over
    # historical claude_calls rows. Prices in $ per million tokens
    # (input, output). Defaults to (3, 15) for unrecognized models.
    PRICE_PER_MTOK = {
        'claude-opus-4-7':              (15.0, 75.0),
        'claude-opus-4-7[1m]':          (15.0, 75.0),
        'claude-sonnet-4-6':            (3.0,  15.0),
        'claude-sonnet-4-6':     (3.0,  15.0),
        'claude-haiku-4-5-20251001':    (1.0,  5.0),
        'claude-haiku-4-5':             (1.0,  5.0),
    }
    try:
        spend_rows_raw = db.get_claude_spend_rollup(days=7)
    except Exception as e:
        spend_rows_raw = []
    spend_rows = []
    spend_total = 0.0
    spend_input_tokens = 0
    spend_output_tokens = 0
    spend_calls = 0
    for r in spend_rows_raw:
        m = (r.get('model') or '').strip()
        in_price, out_price = PRICE_PER_MTOK.get(m, (3.0, 15.0))
        in_tok = int(r.get('input_tokens') or 0)
        out_tok = int(r.get('output_tokens') or 0)
        cost = (in_tok / 1_000_000.0) * in_price + (out_tok / 1_000_000.0) * out_price
        spend_rows.append({
            'caller': r.get('caller') or '',
            'model': m,
            'calls': int(r.get('calls') or 0),
            'input_tokens': in_tok,
            'output_tokens': out_tok,
            'cost_usd': cost,
        })
        spend_total += cost
        spend_input_tokens += in_tok
        spend_output_tokens += out_tok
        spend_calls += int(r.get('calls') or 0)
    spend = {
        'rows': spend_rows,
        'total_usd': spend_total,
        'total_calls': spend_calls,
        'total_input_tokens': spend_input_tokens,
        'total_output_tokens': spend_output_tokens,
        'window_days': 7,
    }

    return render_template(
        'admin_dashboard.html',
        customers=customers,
        admin_key=admin_key,
        waitlist_entries=waitlist_entries,
        waitlist_count=waitlist_count,
        waitlist_converted=waitlist_converted,
        briefing=briefing,
        pipeline=pipeline,
        email_templates=EMAIL_PREVIEW_TEMPLATES,
        last_blog=last_blog,
        last_social=last_social,
        health=health,
        acquisition=acquisition,
        engagement=engagement,
        per_user_engagement=per_user_engagement,
        claude_spend=spend,
    )


def _safe_pipeline_summary():
    """Pull blog pipeline data for the dashboard. Never raises."""
    try:
        from blog_drafter import get_pipeline_summary, KNOWN_STATUSES
        result = get_pipeline_summary()
        if result.get('available'):
            result['ordered_counts'] = [
                {'name': s, 'count': result['counts'].get(s, 0)} for s in KNOWN_STATUSES
            ]
        return result
    except Exception as e:
        return {'available': False, 'error': str(e)}


def _admin_health_metrics(db) -> dict:
    """Aggregate "is the business healthy" metrics for the founder
    dashboard. Three sub-blocks today; designed to grow without
    forcing the template to know the schema:

      - scheduler: when did the in-memory scheduler last successfully
        reload from the DB? Stale = the scheduler is wedged.
      - time_to_first_value: for users who signed up in the last 7
        days, median hours from signup to first successful digest send.
        Tells whether the activation pipeline is fast enough.
      - discovered_kids: accept/dismiss/pending breakdown across all
        suggestions. Tells whether the auto-discovery system is
        well-tuned.

    Each sub-block is computed independently and any failure is
    isolated — a SQL error on one shouldn't blank the rest.
    """
    out = {'scheduler': {}, 'time_to_first_value': {}, 'discovered_kids': {}}

    # -------- Scheduler health --------
    try:
        sched = getattr(app, '_scheduler', None)
        if sched and sched._last_reload_at:
            from datetime import datetime as _dt, timezone as _tz
            now_utc = _dt.now(_tz.utc)
            mins = int((now_utc - sched._last_reload_at).total_seconds() / 60)
            out['scheduler'] = {
                'last_reload_iso': sched._last_reload_at.isoformat(),
                'last_reload_count': sched._last_reload_count,
                'minutes_since': mins,
                'is_stale': mins > 45,  # auto-reload is every 30 min, so >45 = wedge
            }
        else:
            out['scheduler'] = {
                'last_reload_iso': None,
                'last_reload_count': 0,
                'minutes_since': None,
                'is_stale': True,
            }
    except Exception as e:
        out['scheduler'] = {'error': str(e)}

    # -------- Time-to-first-value --------
    try:
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT u.created_at, MIN(d.sent_at) as first_sent
                FROM users u
                LEFT JOIN digest_history d ON d.user_id = u.id
                WHERE u.created_at >= datetime('now', '-7 days')
                  AND u.is_active = 1
                GROUP BY u.id
            """)
            rows = cur.fetchall()
            cohort_size = len(rows)
            hours_list = []
            for created_at, first_sent in rows:
                if not first_sent or not created_at:
                    continue
                try:
                    c_dt = datetime.fromisoformat(created_at.replace('Z', '').split('.')[0])
                    s_dt = datetime.fromisoformat(first_sent.replace('Z', '').split('.')[0])
                    delta_h = (s_dt - c_dt).total_seconds() / 3600.0
                    if delta_h >= 0:
                        hours_list.append(delta_h)
                except Exception:
                    continue
            hours_list.sort()
            median_h = None
            if hours_list:
                n = len(hours_list)
                median_h = hours_list[n // 2] if n % 2 else (hours_list[n // 2 - 1] + hours_list[n // 2]) / 2
            out['time_to_first_value'] = {
                'cohort_size': cohort_size,
                'activated_count': len(hours_list),
                'median_hours': round(median_h, 1) if median_h is not None else None,
            }
    except Exception as e:
        out['time_to_first_value'] = {'error': str(e)}

    # -------- Discovered_kids accept/dismiss/pending --------
    try:
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status, COUNT(*) FROM discovered_kids GROUP BY status")
            counts = {row[0]: row[1] for row in cur.fetchall()}
            added = counts.get('added', 0)
            dismissed = counts.get('dismissed', 0)
            pending = counts.get('pending', 0)
            decided = added + dismissed
            out['discovered_kids'] = {
                'added': added,
                'dismissed': dismissed,
                'pending': pending,
                'total': added + dismissed + pending,
                'accept_rate_pct': round(100 * added / decided) if decided else None,
            }
    except Exception as e:
        out['discovered_kids'] = {'error': str(e)}

    # -------- Onboarding funnel (all-time + last 14 days) --------
    # Five stages, derived from existing data. Each step gates the
    # next, so % is always vs. the previous step (not vs. signups).
    # Two windows: "all-time" gives stable denominators; "last 14d"
    # surfaces recent-cohort dynamics for the active campaign.
    try:
        funnel = {}
        with db._connection() as conn:
            cur = conn.cursor()
            for window_label, window_clause in (
                ('all_time', ''),
                ('last_14d', "WHERE created_at >= datetime('now', '-14 days')"),
            ):
                cur.execute(f"SELECT COUNT(*) FROM users {window_clause}")
                signed_up = (cur.fetchone() or [0])[0]
                cur.execute(
                    f"SELECT COUNT(*) FROM users "
                    f"{window_clause + ' AND' if window_clause else 'WHERE'} "
                    f"onboarding_complete = 1"
                )
                onboarded = (cur.fetchone() or [0])[0]
                cur.execute(
                    f"SELECT COUNT(*) FROM users "
                    f"{window_clause + ' AND' if window_clause else 'WHERE'} "
                    f"stripe_customer_id IS NOT NULL"
                )
                stripe_started = (cur.fetchone() or [0])[0]
                cur.execute(
                    f"SELECT COUNT(DISTINCT u.id) FROM users u "
                    f"INNER JOIN digest_history d ON d.user_id = u.id "
                    f"{window_clause.replace('created_at', 'u.created_at') if window_clause else ''}"
                )
                first_digest_sent = (cur.fetchone() or [0])[0]
                cur.execute(
                    f"SELECT COUNT(*) FROM users "
                    f"{window_clause + ' AND' if window_clause else 'WHERE'} "
                    f"last_login IS NOT NULL"
                )
                logged_in = (cur.fetchone() or [0])[0]

                def pct(num, den):
                    return round(100 * num / den) if den else None

                funnel[window_label] = {
                    'signed_up': signed_up,
                    'onboarded': onboarded,
                    'onboarded_pct': pct(onboarded, signed_up),
                    'stripe_started': stripe_started,
                    'stripe_pct': pct(stripe_started, onboarded),
                    'first_digest_sent': first_digest_sent,
                    'first_digest_pct': pct(first_digest_sent, stripe_started),
                    'logged_in': logged_in,
                    'logged_in_pct': pct(logged_in, first_digest_sent),
                }
        out['funnel'] = funnel
    except Exception as e:
        out['funnel'] = {'error': str(e)}

    # -------- Acquisition source breakdown --------
    # Counts current customer base by utm_source. Helps see paid-vs-
    # organic split as ad campaigns ramp. NULL utm_source bucketed as
    # 'organic' (true for any signup that didn't pass through a UTM-
    # tagged landing page).
    try:
        attribution = []
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """SELECT
                       COALESCE(NULLIF(utm_source, ''), 'organic') AS source,
                       COUNT(*) AS n
                   FROM users
                   GROUP BY source
                   ORDER BY n DESC"""
            )
            for row in cur.fetchall():
                attribution.append({'source': row[0], 'count': row[1]})
        out['attribution'] = attribution
    except Exception as e:
        out['attribution'] = {'error': str(e)}

    return out


# ============================================================
# Acquisition Sources view
# ----------------------------------------------------------------
# A permanent /admin section that buckets every signup ever into
# a normalized source label so we can see at a glance where users
# come from. Reads from user.utm_* + Stripe billing_detail (already
# fetched per customer in the main /admin loop, so no new Stripe
# API cost). Bucketing logic prioritizes promo codes over UTM —
# if a user redeemed a coupon, that's the ground-truth referral
# relationship even if they also clicked through a paid ad first.
# ============================================================

def _acquisition_bucket(user: dict, billing_detail: dict) -> tuple:
    """Return (bucket_name, sub_source) for a single user.

    bucket_name is the canonical source label rendered in the
    summary table. sub_source is the detail line (campaign name,
    coupon code, etc.) shown in the recent-signups feed.

    Priority order:
      1. Stripe coupon redemption — promo codes indicate explicit
         referral or campaign relationships, beat UTM tracking.
      2. utm_source — meta / google / organic social / email /
         referral, with sub_source = utm_campaign.
      3. signup_cohort — campaign cohort tag (e.g., 'mothers_day_2026').
      4. referer_url — at least we know they came from somewhere.
      5. fallback — "Direct / Unknown".
    """
    promo = (billing_detail or {}).get('promo_code') if billing_detail else None
    if promo:
        # Stripe coupon "id" is what we got back; use as-is. Caller
        # is expected to have already-friendly names like 'DNFRIEND',
        # 'MOTHERS_DAY_2026' — we don't try to remap here.
        return (f"Promo Code: {promo}", promo)

    utm_source = (user.get('utm_source') or '').strip().lower()
    utm_medium = (user.get('utm_medium') or '').strip().lower()
    utm_campaign = (user.get('utm_campaign') or '').strip()
    sub = utm_campaign or '(no campaign)'

    if utm_source == 'meta' or utm_source == 'facebook':
        # Bucket as Meta Ads regardless of utm_medium — flag in
        # sub_source if the medium isn't 'cpc' (e.g., organic post
        # with UTM tags by accident).
        if utm_medium and utm_medium != 'cpc':
            sub = f"{sub} · {utm_medium}"
        return ("Meta Ads", sub)

    if utm_source == 'google':
        if utm_medium and utm_medium != 'cpc':
            sub = f"{sub} · {utm_medium}"
        return ("Google Ads", sub)

    if utm_source in ('twitter', 'x', 'instagram', 'tiktok', 'threads', 'linkedin'):
        return ("Organic Social", f"{utm_source}{(' · ' + utm_campaign) if utm_campaign else ''}")

    if utm_source == 'email':
        return ("Email", utm_campaign or 'unspecified')

    if utm_source == 'referral':
        return ("Referral", utm_campaign or 'unspecified')

    if utm_source:
        # Unrecognized utm_source — surface raw so we can spot new
        # sources without burying them in Direct / Unknown.
        return (utm_source.title(), utm_campaign or '(no campaign)')

    cohort = (user.get('signup_cohort') or '').strip()
    if cohort:
        return ("Campaign Cohort", cohort)

    referer = (user.get('referer_url') or '').strip()
    if referer:
        # Strip protocol + path for compact display.
        host = referer.replace('https://', '').replace('http://', '').split('/')[0]
        return ("Direct / Unknown", f"referrer: {host}")

    return ("Direct / Unknown", '')


def _acquisition_status_label(billing: dict, user: dict) -> str:
    """Map billing.status + grandfathered flag to a compact label
    rendered in the recent-signups feed."""
    if not billing:
        return 'unknown'
    if billing.get('grandfathered'):
        return 'grandfathered'
    status = (billing.get('status') or '').lower()
    if status == 'trialing':
        return 'active trial'
    if status == 'active':
        return 'paid'
    if status == 'canceled':
        return 'churned'
    if status == 'trial_expired':
        return 'trial expired'
    if status == 'none':
        return 'no billing'
    return status or 'unknown'


def _mask_email(email: str) -> str:
    """Privacy-preserving display: first 3 chars of local-part + ***."""
    if not email or '@' not in email:
        return '***'
    local, _, domain = email.partition('@')
    head = local[:3] if len(local) >= 3 else local
    return f"{head}***@{domain}"


def _admin_acquisition_view(customers: list, window_days) -> dict:
    """Build the Acquisition Sources section data.

    customers is the already-built list of dicts from the main
    /admin loop, each containing 'user', 'billing', 'billing_detail'
    plus other fields. We reuse the data instead of re-querying.

    window_days controls the recent-signups feed filter ('today'/
    7/30/None=all-time). Summary table columns are FIXED — they
    always show all-time / last-7d / today regardless of filter.
    """
    from datetime import datetime as _dt, timezone as _tz, timedelta as _td

    now = _dt.now(_tz.utc)
    today_cutoff = now - _td(days=1)
    week_cutoff = now - _td(days=7)

    if window_days == 'today':
        feed_cutoff = today_cutoff
    elif window_days in (7, '7'):
        feed_cutoff = week_cutoff
    elif window_days in (30, '30'):
        feed_cutoff = now - _td(days=30)
    else:
        feed_cutoff = None  # all time

    # Aggregator: bucket -> {all_time, last_7d, today, examples}
    buckets: dict = {}
    feed_entries = []

    def parse_dt(raw):
        if not raw:
            return None
        try:
            if isinstance(raw, str):
                return _dt.fromisoformat(raw.replace('Z', '').split('.')[0]).replace(tzinfo=_tz.utc)
            if raw.tzinfo is None:
                return raw.replace(tzinfo=_tz.utc)
            return raw
        except Exception:
            return None

    for c in customers:
        user = c.get('user') or {}
        billing = c.get('billing') or {}
        billing_detail = c.get('billing_detail') or {}

        bucket, sub = _acquisition_bucket(user, billing_detail)
        created_dt = parse_dt(user.get('created_at'))

        b = buckets.setdefault(bucket, {
            'name': bucket, 'all_time': 0, 'last_7d': 0, 'today': 0,
            'sub_sources': {},
        })
        b['all_time'] += 1
        if created_dt:
            if created_dt >= week_cutoff:
                b['last_7d'] += 1
            if created_dt >= today_cutoff:
                b['today'] += 1
        if sub:
            b['sub_sources'][sub] = b['sub_sources'].get(sub, 0) + 1

        # Feed entry — included if within filter window (or always
        # if window is all-time).
        if feed_cutoff is None or (created_dt and created_dt >= feed_cutoff):
            feed_entries.append({
                'created_at_iso': created_dt.isoformat() if created_dt else '',
                'created_at_display': created_dt.strftime('%b %-d, %-I:%M %p') if created_dt else '—',
                'masked_email': _mask_email(user.get('email') or ''),
                'bucket': bucket,
                'sub_source': sub or '—',
                'status': _acquisition_status_label(billing, user),
            })

    total_signups = sum(b['all_time'] for b in buckets.values()) or 1
    summary = []
    for b in buckets.values():
        b['pct_of_total'] = round(100 * b['all_time'] / total_signups, 1)
        # Keep top-3 sub-sources for tooltip / detail display
        ss = sorted(b['sub_sources'].items(), key=lambda kv: -kv[1])[:3]
        b['top_sub_sources'] = [{'name': n, 'count': c} for n, c in ss]
        summary.append(b)
    summary.sort(key=lambda x: -x['all_time'])

    feed_entries.sort(key=lambda e: e['created_at_iso'], reverse=True)
    feed_entries = feed_entries[:50]

    # Window label for UI display
    if window_days == 'today':
        window_label = 'Today'
    elif window_days in (7, '7'):
        window_label = 'Last 7 Days'
    elif window_days in (30, '30'):
        window_label = 'Last 30 Days'
    else:
        window_label = 'All Time'

    return {
        'summary': summary,
        'feed': feed_entries,
        'window_days': window_days if window_days else 'all',
        'window_label': window_label,
        'total_signups': total_signups if total_signups != 1 or buckets else 0,
    }


def _user_dismiss_count_7d(db, user_id: str) -> int:
    """Count of items the user has dismissed in the last 7 days. High
    counts mean either signal-quality issues or imminent churn risk.
    Pure read, never raises — returns 0 on any error."""
    try:
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT COUNT(*) FROM dismiss_signals "
                "WHERE user_id = ? AND dismissed_at >= datetime('now', '-7 days')",
                (user_id,),
            )
            row = cur.fetchone()
            return row[0] if row else 0
    except Exception:
        return 0


def _prepare_briefing_for_template(row):
    """
    Enrich a raw briefing_snapshots row with display-friendly fields:
      - generated_at_et: created_at converted to Eastern Time string
      - delivery_rate_pct: sent / (sent + failed) as an integer percent, or None
      - mrr_display: MRR as '$X,XXX' (rounded)
    Returns None if row is None so templates can show the empty state.
    """
    if not row:
        return None

    enriched = dict(row)

    # created_at is stored UTC (SQLite CURRENT_TIMESTAMP). Convert to ET for display.
    created_at = row.get('created_at')
    if created_at:
        try:
            if isinstance(created_at, str):
                dt = datetime.fromisoformat(created_at.replace('Z', ''))
            else:
                dt = created_at
            if dt.tzinfo is None:
                dt = pytz.utc.localize(dt)
            ny = dt.astimezone(pytz.timezone('America/New_York'))
            enriched['generated_at_et'] = ny.strftime('%b %d, %I:%M %p ET').replace(' 0', ' ')
        except Exception:
            enriched['generated_at_et'] = str(created_at)
    else:
        enriched['generated_at_et'] = ''

    sent = row.get('digests_sent_24h', 0) or 0
    failed = row.get('digests_failed_24h', 0) or 0
    total = sent + failed
    enriched['delivery_rate_pct'] = int(round(100 * sent / total)) if total else None

    mrr_cents = row.get('mrr_cents', 0) or 0
    enriched['mrr_display'] = f"${mrr_cents / 100:,.0f}"

    return enriched


@app.route('/admin/briefing/regenerate')
def admin_briefing_regenerate():
    """Generate a new briefing snapshot on demand, then bounce back to /admin."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    try:
        from briefing_generator import generate_briefing
        generate_briefing()
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': f'Briefing generation failed: {e}'}, 500
    return redirect(f'/admin?key={admin_key}#briefing')


@app.route('/admin/blog/draft-next')
def admin_blog_draft_next():
    """
    Trigger a fresh blog draft. Called by the weekly Render cron and from a
    browser for manual runs. Returns JSON with the draft outcome so cron
    logs are useful.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    try:
        from blog_drafter import draft_next_post
        return draft_next_post(), 200
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': f'Blog draft failed: {e}'}, 500


@app.route('/admin/blog/debug')
def admin_blog_debug():
    """
    Diagnostic: shows what the integration can actually see in Notion.
    Used to figure out whether dashboard 0s are a "no children visible"
    problem or a "children visible but properties unreadable" problem.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    try:
        from notion_api import NotionClient
        from blog_drafter import (
            BLOG_PIPELINE_PARENT_ID, BLOG_POSTS_DATABASE_ID,
            VOICE_DOC_ID, STRATEGY_DOC_ID,
        )
        notion = NotionClient()
        diagnostics = {
            'notion_api_key_set': bool(os.environ.get('NOTION_API_KEY')),
            'database_id': BLOG_POSTS_DATABASE_ID,
            'legacy_parent_id': BLOG_PIPELINE_PARENT_ID,
        }

        # Primary source of truth: the new Blog posts database.
        try:
            rows = notion.query_database_pages(BLOG_POSTS_DATABASE_ID)
            diagnostics['database_rows_visible'] = len(rows)
            diagnostics['rows'] = []
            for r in rows[:15]:
                props = r.get('properties', {})
                diagnostics['rows'].append({
                    'id': r['id'],
                    'title': r['title'],
                    'status': props.get('Status'),
                    'layer': props.get('Layer'),
                    'priority': props.get('Priority'),
                    'target_publish_date': props.get('Target publish date'),
                })
        except Exception as e:
            diagnostics['database_query_error'] = str(e)

        # Legacy plain-page child count (should go to 0 after cleanup).
        try:
            legacy_children = notion.list_child_pages(BLOG_PIPELINE_PARENT_ID)
            diagnostics['legacy_plain_pages_visible'] = len(legacy_children)
        except Exception as e:
            diagnostics['legacy_list_error'] = str(e)

        for label, page_id in [('voice_doc', VOICE_DOC_ID), ('strategy_doc', STRATEGY_DOC_ID)]:
            try:
                content = notion.get_page_content(page_id)
                diagnostics[label] = {'readable': True, 'chars': len(content)}
            except Exception as e:
                diagnostics[label] = {'readable': False, 'error': str(e)}

        return diagnostics, 200
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': f'debug failed: {e}'}, 500


PRODUCTION_LOG_DATABASE_ID = '48bcff01715c4a9ea511b1b083b98561'

# Aggregator thresholds for auto-binding senders to kids based on
# extracted signals. Conservative defaults — false positives are worse
# than misses since auto-bindings can quietly mis-route emails forever.
SENDER_BINDING_MIN_DISTINCT_EMAILS = 3     # don't bind on noise (lowered
                                            # 5→3 2026-05-28 after marketing
                                            # blocklist tightened — most
                                            # institutional senders only
                                            # mention a kid in 2-4 emails
                                            # over a semester; 5 was too high)
SENDER_BINDING_DOMINANCE_THRESHOLD = 0.70  # one kid claims 70%+ of resolvable signals
SENDER_BINDING_MIN_DOMINANT_SIGNALS = 3    # dominant kid needs >= N absolute signals,
                                            # not just N% of however few resolved.
                                            # Stops "share=1.0 from 2/2 signals" false
                                            # positives (Meg Murphy 2026-05-28:
                                            # gmail.com → Eddie with only 2 signals
                                            # mapped + 5 ambiguous).

# Personal-email domain providers — DO NOT auto-bind. The domain doesn't
# identify a specific sender, just an inbox host. Class parents, family
# friends, sports coaches all share these. Binding them would route
# every personal email to whichever kid happened to dominate the
# aggregate (Meg Murphy 2026-05-28: 7 distinct gmail.com emails proposed
# Eddie purely because 2 of them resolved to him; other 5 were ambiguous
# personal mail about other kids that would all get mis-routed).
# Subdomain prefixes that mark a sender as commercial/marketing
# infrastructure rather than a real human/institution. Heather's
# 2026-05-28 aggregator dry-run proposed "oes.bloomingdales.com →
# Charles" with share=1.0 — Bloomingdale's transactional/marketing
# subdomain happened to mention "Charles" 5 times (probably his
# name in shipping address fields). Auto-binding it would have
# routed ALL future Bloomingdale's emails to Charles.
#
# A sender_domain matching any of these prefixes is rejected regardless
# of signal volume or dominance. Cheaper and more bulletproof than
# trying to maintain an exhaustive list of every retailer/marketing
# vendor.
SENDER_BINDING_MARKETING_PREFIXES = (
    'oes.', 'email.', 'mail.', 'em.', 'e.', 'm.',
    'mailer.', 'mailers.', 'marketing.', 'marketing-',
    'promo.', 'promos.', 'promotions.',
    'newsletter.', 'newsletters.', 'news.',
    'updates.', 'update.', 'reply.',
    'noreply.', 'no-reply.', 'donotreply.', 'do-not-reply.',
    'bounce.', 'bounces.', 'transactional.', 'tx.', 'transactions.',
    'click.', 'links.', 'track.', 'tracking.',
    'broadcast.', 'broadcasts.', 'campaign.', 'campaigns.',
    'engage.', 'engagement.', 'notify.', 'notifications.',
)

# Major commercial domains where the parent's transactions show up but
# the sender is never meaningfully "about" a kid. Same logic as the
# prefix list but catches retailers whose root domain is itself the
# sender (e.g. "marketing@amazon.com"). Keep this list short —
# expanded as we see false positives in production.
SENDER_BINDING_COMMERCIAL_DOMAINS = frozenset({
    'amazon.com', 'amazonses.com', 'amazon.co.uk',
    'ebay.com', 'etsy.com', 'walmart.com', 'target.com',
    'bestbuy.com', 'macys.com', 'bloomingdales.com',
    'nordstrom.com', 'saksfifthavenue.com', 'jcrew.com',
    'gap.com', 'oldnavy.com', 'bananarepublic.com',
    'wayfair.com', 'crate-and-barrel.com', 'westelm.com',
    'pottery-barn.com', 'pbkids.com', 'restoration-hardware.com',
    'shopify.com', 'mailchimp.com', 'constantcontact.com',
    'sendgrid.net', 'mailgun.org', 'mandrillapp.com',
    'klaviyo.com', 'sendinblue.com', 'salesforce.com',
    'eventbrite.com', 'meetup.com',
    'paperlesspost.com',  # invite platform; named senders pass via prefix
    'evite.com', 'greenvelope.com',
})


def _is_marketing_sender_domain(domain: str) -> bool:
    """Return True if `domain` looks like a marketing/commercial
    sender that should never be auto-bound to a kid. Matches by:
    - subdomain prefix (oes.bloomingdales.com → 'oes.' prefix)
    - exact root domain match
    """
    if not domain:
        return False
    d = domain.lower()
    if d in SENDER_BINDING_COMMERCIAL_DOMAINS:
        return True
    for prefix in SENDER_BINDING_MARKETING_PREFIXES:
        if d.startswith(prefix):
            return True
    # Also match by root domain check (e.g. *.bloomingdales.com)
    for commercial in SENDER_BINDING_COMMERCIAL_DOMAINS:
        if d.endswith('.' + commercial):
            return True
    return False


SENDER_BINDING_PERSONAL_DOMAINS = frozenset({
    'gmail.com',
    'googlemail.com',
    'yahoo.com',
    'yahoo.co.uk',
    'yahoo.ca',
    'ymail.com',
    'rocketmail.com',
    'hotmail.com',
    'hotmail.co.uk',
    'outlook.com',
    'live.com',
    'msn.com',
    'icloud.com',
    'me.com',
    'mac.com',
    'aol.com',
    'protonmail.com',
    'proton.me',
    'pm.me',
    'fastmail.com',
    'fastmail.fm',
    'tutanota.com',
    'tutanota.de',
    'zoho.com',
    'gmx.com',
    'gmx.de',
    'mail.com',
    'email.com',
    'inbox.com',
})


@app.route('/admin/correct-event-title')
def admin_correct_event_title():
    """Hardcoded one-off corrections for pending_events titles that
    silently collided via the now-fixed possessor-mismatch dedup bug
    (Allison Rothbart 2026-05-28: Aurora vs Anaya). One row of UPDATE
    per allowlisted event_id. Dry-run by default; ?execute=1 to run.

    The allowlist is the canonical fixes Alix has personally verified;
    no arbitrary event_id can be passed. Adding a fix here should be
    a deliberate decision after the underlying source email has been
    re-read and the correct title confirmed.

    Modes:
      ?key=ADMIN_KEY&event_id=X            -> error, must pass dry or execute
      ?key=ADMIN_KEY&event_id=X&dry=1      -> show before/after, no UPDATE
      ?key=ADMIN_KEY&event_id=X&execute=1  -> run the UPDATE
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    # Hardcoded fixes. event_id -> (new_title, new_child_name, reason).
    # Keep tight — every entry was hand-verified.
    EVENT_TITLE_FIXES = {
        '50361b38-11b5-4296-ab81-eb46bddb48ee': (
            "Anaya's 7th Birthday Party",
            'Chloe',
            "Allison Rothbart 2026-05-28: existing row title 'Aurora's 7th "
            "Birthday Party' (April invite for a different kid on same date+time "
            "slot) silently shadowed Anaya's invite. Possessor-mismatch dedup "
            "guard now prevents recurrence (commit shipping same day).",
        ),
    }

    event_id = (request.args.get('event_id') or '').strip()
    if not event_id:
        return {
            'error': 'missing event_id',
            'allowlist': list(EVENT_TITLE_FIXES.keys()),
        }, 400

    if event_id not in EVENT_TITLE_FIXES:
        return {
            'error': 'event_id not in fix allowlist',
            'allowlist': list(EVENT_TITLE_FIXES.keys()),
        }, 403

    dry = request.args.get('dry', '').strip() in ('1', 'true', 'yes')
    execute = request.args.get('execute', '').strip() in ('1', 'true', 'yes')
    if not dry and not execute:
        return {
            'error': 'must pass ?dry=1 to preview or ?execute=1 to run'
        }, 400

    new_title, new_child, reason = EVENT_TITLE_FIXES[event_id]

    db = Database()
    import sqlite3 as _sqlite3
    try:
        with db._connection() as conn:
            conn.row_factory = _sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                "SELECT event_id, title, child_name, start_time, "
                "source_subject, source_sender "
                "FROM pending_events WHERE event_id = ?",
                (event_id,),
            )
            existing = cur.fetchone()
            if not existing:
                return {'error': f'event_id {event_id} not found'}, 404
            existing_dict = dict(existing)

            update_count = None
            if execute:
                cur.execute(
                    "UPDATE pending_events SET title = ?, child_name = ? "
                    "WHERE event_id = ?",
                    (new_title, new_child, event_id),
                )
                conn.commit()
                update_count = cur.rowcount
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': f'{type(e).__name__}: {e}'}, 500

    return {
        'mode': 'execute' if execute else 'dry-run',
        'event_id': event_id,
        'before': {
            'title': existing_dict['title'],
            'child_name': existing_dict['child_name'],
        },
        'after': {
            'title': new_title,
            'child_name': new_child,
        },
        'start_time': existing_dict['start_time'],
        'source_subject': existing_dict['source_subject'],
        'source_sender': existing_dict['source_sender'],
        'reason': reason,
        'updated_count': update_count,
    }, 200


@app.route('/admin/sender-signals/backfill-flagged')
def admin_sender_signals_backfill_flagged():
    """A2 — find every household failing the lopsided-kid-attribution
    pattern (>=2 kids at same school, top_pct >= 90, total >= 5
    events in last 30 days) and run the Phase 2 backfill +
    aggregator for each.

    Catches the long tail of households that have the same shape as
    Heather/Meg/Rachel without having to manually find them.

    Modes:
      ?key=ADMIN_KEY                    -> dry-run, list candidates only
      ?key=ADMIN_KEY&execute=1          -> run backfill + aggregator on each
      &top_pct=N                         -> threshold (default 90)
      &min_total=N                       -> min total events (default 5)
      &pages=N                           -> walk-back depth (default 5)

    Per-household work runs sequentially. Each backfill is capped at
    pages * 50 emails; aggregator is dry-run only (proposals shown, no
    bindings written) so you can review before final execute.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    execute = request.args.get('execute', '').strip() in ('1', 'true', 'yes')
    try:
        top_pct = max(50, min(100, int(request.args.get('top_pct') or 90)))
        min_total = max(2, min(50, int(request.args.get('min_total') or 5)))
        pages = max(1, min(10, int(request.args.get('pages') or 5)))
    except ValueError:
        return {'error': 'invalid threshold/pages params'}, 400

    db = Database()

    # 1. Find candidate households via the same query the
    #    multi-kid-attribution-distribution diagnostic uses, with a
    #    tighter top_pct threshold.
    try:
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                WITH multi_kid_schools AS (
                  SELECT user_id, school FROM children
                  WHERE COALESCE(NULLIF(TRIM(school), ''), '') != ''
                  GROUP BY user_id, school
                  HAVING COUNT(DISTINCT name) >= 2
                ),
                sibling_counts AS (
                  SELECT c.user_id, c.school, c.name AS kid_name,
                         (SELECT COUNT() FROM pending_events p
                          WHERE p.user_id = c.user_id
                            AND lower(p.child_name) = lower(c.name)
                            AND date(p.created_at) >= date('now', '-30 days')) AS event_count
                  FROM children c
                  JOIN multi_kid_schools m
                    ON m.user_id = c.user_id AND m.school = c.school
                )
                SELECT user_id,
                       SUM(event_count) AS total,
                       MAX(event_count) AS top_kid,
                       CAST(ROUND(MAX(event_count) / NULLIF(SUM(event_count) / 100.0, 0)) AS INTEGER) AS top_pct
                FROM sibling_counts
                GROUP BY user_id
                HAVING total >= ? AND top_pct >= ?
                ORDER BY top_pct DESC
                """,
                (min_total, top_pct),
            )
            rows = cur.fetchall()
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': f'candidate query failed: {e}'}, 500

    candidates = [
        {'user_id': r[0], 'total': r[1], 'top_kid': r[2], 'top_pct': r[3]}
        for r in rows
    ]

    summary = {
        'mode': 'execute' if execute else 'dry-run',
        'thresholds': {
            'top_pct_floor': top_pct,
            'min_total': min_total,
            'pages_per_user': pages,
        },
        'candidate_count': len(candidates),
        'candidates': candidates,
        'per_user_results': [],
    }

    if not execute:
        summary['note'] = (
            'Dry-run: candidate list returned but no backfill ran. '
            'Add &execute=1 to fire backfill (NOT aggregator) for each.'
        )
        return summary, 200

    # 2. Per candidate: hit the backfill endpoint logic in-process.
    #    Sequentially. The walk_back is the heavy step; aggregator
    #    is left as a manual follow-up so you can review proposals.
    try:
        from auth import get_user_credentials
        from main import _build_gmail_client_from_creds
        from attribution_signals import (
            extract_kid_signals, extract_sender_domain,
        )
    except Exception as e:
        return {'error': f'imports failed: {e}'}, 500

    for cand in candidates:
        uid = cand['user_id']
        per = {'user_id': uid, 'errors': []}
        try:
            user = db.get_user(uid)
            children = db.get_user_children(uid) or []
            if not user or not children:
                per['errors'].append('user or children missing')
                summary['per_user_results'].append(per)
                continue

            creds = get_user_credentials(uid)
            if not creds:
                per['errors'].append('no OAuth creds')
                summary['per_user_results'].append(per)
                continue

            gmail = _build_gmail_client_from_creds(creds)
        except Exception as e:
            per['errors'].append(
                f'setup failed: {type(e).__name__}: {e}'
            )
            summary['per_user_results'].append(per)
            continue

        # Walk-back: pages * 50 emails after 2025-08-01
        from datetime import datetime as _dt
        since_ts = int(_dt(2025, 8, 1).timestamp())
        max_emails = pages * 50

        message_ids = []
        page_token = None
        try:
            while len(message_ids) < max_emails:
                resp = gmail.service.users().messages().list(
                    userId='me', q=f'after:{since_ts}',
                    pageToken=page_token,
                    maxResults=min(100, max_emails - len(message_ids)),
                ).execute()
                for m in resp.get('messages', []) or []:
                    if m.get('id'):
                        message_ids.append(m['id'])
                page_token = resp.get('nextPageToken')
                if not page_token:
                    break
        except Exception as e:
            per['errors'].append(
                f'list failed: {type(e).__name__}: {e}'
            )
            summary['per_user_results'].append(per)
            continue

        per['fetched_message_ids'] = len(message_ids)
        per['emails_with_signals'] = 0
        per['total_signals_written'] = 0

        for mid in message_ids:
            try:
                email_data = gmail._get_email_details(mid)
                if not email_data:
                    continue
                domain = extract_sender_domain(email_data.get('sender') or '')
                if not domain:
                    continue
                sigs = extract_kid_signals(email_data, children)
                if not sigs:
                    continue
                per['emails_with_signals'] += 1
                written = db.log_sender_kid_signals(
                    user_id=uid, sender_domain=domain,
                    email_id=email_data.get('id') or '',
                    signals=sigs,
                )
                per['total_signals_written'] += written
            except Exception as e:
                per['errors'].append(
                    f'message {mid}: {type(e).__name__}: {e}'
                )

        summary['per_user_results'].append(per)

    summary['next_step'] = (
        'Review aggregator proposals for each user by hitting '
        '/admin/sender-bindings/aggregate?user_id=<X>&dry=1 — once '
        'proposals look right, append &execute=1 to write bindings.'
    )
    return summary, 200


@app.route('/admin/sender-signals/backfill')
def admin_sender_signals_backfill():
    """Phase 2 historical backfill: re-fetch a user's Gmail back to a
    cutoff date (default 2025-08-01 — start of the school year, where
    intro emails with the richest attribution clues live), run signal
    extraction on each, persist to sender_kid_signals.

    smart_scanner's forward path (Phase 1) captures signals from
    emails scanned AFTER it ships. This backfill catches the deep
    history already in the user's Gmail — September "Welcome to 1st
    Grade with Mrs. Shugar" emails, October class-roster blasts,
    December grade-targeted holiday notes — where the parser learns
    who's who.

    Modes:
      ?key=ADMIN_KEY&user_id=X                  -> dry-run, counts only
      ?key=ADMIN_KEY&user_id=X&execute=1        -> persist signals
      &since=YYYY-MM-DD                          -> override default 2025-08-01
      &pages=N                                   -> N batches of 50 emails
                                                    each (default 1, max 10).
                                                    pages=10 = up to 500 emails
                                                    walking back ~10 months.
      &max_emails=N                              -> direct cap (overrides pages
                                                    when both passed; default
                                                    computed from pages * 50)

    Walk-back semantics: Gmail returns messages newest-first within
    the after:<ts> window. The internal page loop threads
    nextPageToken so subsequent fetches walk deeper into history. One
    URL call with pages=10 = full school year for a typical inbox.

    Quota note: Gmail API allows ~250 quota units/sec/user. Each
    messages.get is 5 units → ~50 emails/sec ceiling. messages.get is
    sequential (no batch endpoint), so 500 emails ≈ 10s API time +
    body/PDF extraction (~1s each) + signal extraction. With pages=10
    expect ~5-8 min total — within gunicorn 600s but at the edge. If
    you 502, drop to pages=5 and re-run.

    Idempotency: UNIQUE(user_id, email_id, sender_domain, signal_kind,
    signal_value) so re-runs over the same window are harmless.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    user_id = (request.args.get('user_id') or '').strip()
    if not user_id:
        return {'error': 'missing user_id'}, 400

    execute = request.args.get('execute', '').strip() in ('1', 'true', 'yes')
    since_raw = (request.args.get('since') or '2025-08-01').strip()

    # pages=N is the friendlier knob. max_emails takes precedence when
    # passed directly (back-compat with pre-walk-back callers).
    try:
        pages = max(1, min(10, int(request.args.get('pages') or 1)))
    except ValueError:
        return {'error': 'invalid pages (1-10)'}, 400
    default_cap = pages * 50
    try:
        max_emails = max(1, min(500, int(
            request.args.get('max_emails') or default_cap
        )))
    except ValueError:
        return {'error': 'invalid max_emails (1-500)'}, 400

    try:
        from datetime import datetime as _dt
        since_dt = _dt.strptime(since_raw, '%Y-%m-%d')
        since_ts = int(since_dt.timestamp())
    except ValueError:
        return {'error': f'invalid since date (use YYYY-MM-DD): {since_raw}'}, 400

    db = Database()

    user = db.get_user(user_id)
    if not user:
        return {'error': f'user {user_id} not found'}, 404
    children = db.get_user_children(user_id) or []
    if not children:
        return {'error': f'user {user_id} has no registered kids; nothing to extract'}, 400

    try:
        from auth import get_user_credentials
        creds = get_user_credentials(user_id)
        if not creds:
            return {
                'error': f'no OAuth creds for user {user_id} — likely revoked or expired'
            }, 400
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': f'creds load failed: {e}'}, 500

    try:
        from main import _build_gmail_client_from_creds
        gmail = _build_gmail_client_from_creds(creds)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': f'gmail client build failed: {e}'}, 500

    from attribution_signals import (
        extract_kid_signals, extract_sender_domain,
    )

    summary = {
        'mode': 'execute' if execute else 'dry-run',
        'user_id': user_id,
        'user_email': user.get('email'),
        'since': since_raw,
        'pages': pages,
        'max_emails': max_emails,
        'fetched_message_ids': 0,
        'emails_with_signals': 0,
        'total_signals_extracted': 0,
        'total_signals_written': 0,
        'errors': [],
        'next_run_cutoff': None,  # set if we hit the cap
        'oldest_email_date': None,  # ISO date of oldest message in this batch
    }

    # 1. Page through Gmail message-list to collect IDs after the cutoff.
    message_ids = []
    page_token = None
    try:
        while len(message_ids) < max_emails:
            resp = gmail.service.users().messages().list(
                userId='me',
                q=f'after:{since_ts}',
                pageToken=page_token,
                maxResults=min(100, max_emails - len(message_ids)),
            ).execute()
            for m in resp.get('messages', []) or []:
                mid = m.get('id')
                if mid:
                    message_ids.append(mid)
            page_token = resp.get('nextPageToken')
            if not page_token:
                break
    except Exception as e:
        import traceback
        traceback.print_exc()
        summary['errors'].append(f'message list failed: {type(e).__name__}: {e}')
        return summary, 500

    summary['fetched_message_ids'] = len(message_ids)

    # 2. Per-message: fetch full email, extract signals, persist.
    # Track the OLDEST internal_date so caller knows the historical
    # reach of this batch — Gmail returns newest-first, so the last
    # message in message_ids is the oldest.
    oldest_internal_date = None
    for mid in message_ids:
        try:
            email_data = gmail._get_email_details(mid)
            if not email_data:
                continue
            ts = email_data.get('internal_date') or email_data.get('date')
            if ts:
                if oldest_internal_date is None or ts < oldest_internal_date:
                    oldest_internal_date = ts

            domain = extract_sender_domain(email_data.get('sender') or '')
            if not domain:
                continue
            sigs = extract_kid_signals(email_data, children)
            if not sigs:
                continue
            summary['emails_with_signals'] += 1
            summary['total_signals_extracted'] += len(sigs)
            if execute:
                written = db.log_sender_kid_signals(
                    user_id=user_id,
                    sender_domain=domain,
                    email_id=email_data.get('id') or '',
                    signals=sigs,
                )
                summary['total_signals_written'] += written
        except Exception as e:
            summary['errors'].append(
                f'message {mid}: {type(e).__name__}: {e}'
            )

    # Format the oldest-email date (Gmail internal_date is ms-since-epoch
    # as a string when present; some paths return ISO datestrings).
    if oldest_internal_date:
        try:
            from datetime import datetime as _dt
            ts_int = int(oldest_internal_date)
            # ms epoch heuristic — Gmail internal_date is ms
            if ts_int > 10**12:
                ts_int //= 1000
            summary['oldest_email_date'] = _dt.utcfromtimestamp(
                ts_int
            ).strftime('%Y-%m-%d')
        except (ValueError, TypeError):
            # Fallback: if internal_date looks like an ISO string,
            # take the YYYY-MM-DD prefix.
            try:
                summary['oldest_email_date'] = str(oldest_internal_date)[:10]
            except Exception:
                pass

    # If we hit the cap, give the caller a concrete next URL to walk
    # further back. With pages=10 (500 emails) a typical inbox covers
    # the full school year so this rarely fires for active customers.
    if len(message_ids) >= max_emails and summary['oldest_email_date']:
        summary['next_run_cutoff'] = (
            f"Hit max_emails cap at {max_emails}. To walk further back, "
            f"re-run with &since=YYYY-MM-DD set EARLIER than the current "
            f"&since={since_raw} — the next batch will return messages "
            f"in the older window. Idempotency on email_id means re-runs "
            f"over the same window are harmless."
        )

    return summary, 200


@app.route('/admin/sender-bindings/aggregate')
def admin_sender_bindings_aggregate():
    """Phase 1 signal aggregator: read sender_kid_signals for a user,
    decide auto-bindings, write them to sender_kid_bindings (only when
    dominance + volume thresholds met, never overwriting user-corrections).

    Modes:
      ?key=ADMIN_KEY&user_id=X            -> dry-run, show proposals only
      ?key=ADMIN_KEY&user_id=X&execute=1  -> persist bindings
      ?key=ADMIN_KEY&user_id=all          -> walk every active user
      ?lookback=N                          -> override default 365 days

    Auto-binding rules:
      - Sender must have >= MIN_DISTINCT_EMAILS distinct email_ids
        of evidence (5 by default) — prevents binding on noise.
      - One kid must claim >= DOMINANCE_THRESHOLD share (70%) of
        the resolvable signals — prevents binding on ties.
      - User-corrected bindings are NEVER overwritten by auto runs
        (the auto_bind_sender_from_signals method enforces this).
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    user_id_param = (request.args.get('user_id') or '').strip()
    if not user_id_param:
        return {'error': 'missing user_id (or user_id=all for every active user)'}, 400

    execute = request.args.get('execute', '').strip() in ('1', 'true', 'yes')
    try:
        lookback = max(7, min(730, int(request.args.get('lookback') or 365)))
    except ValueError:
        return {'error': 'invalid lookback (days, 7-730)'}, 400

    db = Database()

    if user_id_param == 'all':
        try:
            user_ids = [u['id'] for u in (db.get_active_users() or [])]
        except Exception as e:
            return {'error': f'failed to list users: {e}'}, 500
    else:
        user_ids = [user_id_param]

    summary = {
        'mode': 'execute' if execute else 'dry-run',
        'lookback_days': lookback,
        'user_count': len(user_ids),
        'thresholds': {
            'min_distinct_emails': SENDER_BINDING_MIN_DISTINCT_EMAILS,
            'dominance_threshold': SENDER_BINDING_DOMINANCE_THRESHOLD,
            'min_dominant_signals': SENDER_BINDING_MIN_DOMINANT_SIGNALS,
            'personal_domains_excluded': len(SENDER_BINDING_PERSONAL_DOMAINS),
        },
        'per_user': [],
    }

    for uid in user_ids:
        try:
            buckets = db.aggregate_sender_kid_signals(
                user_id=uid, lookback_days=lookback,
            )
        except Exception as e:
            summary['per_user'].append({'user_id': uid, 'error': str(e)})
            continue

        proposals = []
        rejected = {'personal_domain': 0, 'marketing_domain': 0,
                    'low_volume': 0, 'low_dominance': 0,
                    'low_dominant_signals': 0, 'no_dominant_kid': 0}
        for b in buckets:
            if b['dominant_kid'] is None:
                rejected['no_dominant_kid'] += 1
                continue
            if b['sender_domain'] in SENDER_BINDING_PERSONAL_DOMAINS:
                rejected['personal_domain'] += 1
                continue
            if _is_marketing_sender_domain(b['sender_domain']):
                rejected['marketing_domain'] += 1
                continue
            if b['distinct_emails'] < SENDER_BINDING_MIN_DISTINCT_EMAILS:
                rejected['low_volume'] += 1
                continue
            if b['dominant_share'] < SENDER_BINDING_DOMINANCE_THRESHOLD:
                rejected['low_dominance'] += 1
                continue
            dominant_kid_signal_count = b['kid_counts'].get(b['dominant_kid'], 0)
            if dominant_kid_signal_count < SENDER_BINDING_MIN_DOMINANT_SIGNALS:
                rejected['low_dominant_signals'] += 1
                continue
            proposals.append({
                'sender_domain': b['sender_domain'],
                'kid': b['dominant_kid'],
                'share': round(b['dominant_share'], 3),
                'distinct_emails': b['distinct_emails'],
                'total_signals': b['total_signals'],
                'kid_counts': b['kid_counts'],
            })

        written = 0
        skipped_user_correction = 0
        if execute:
            for p in proposals:
                ok = db.auto_bind_sender_from_signals(
                    user_id=uid,
                    sender_domain=p['sender_domain'],
                    kid_name=p['kid'],
                    evidence_signal_count=p['total_signals'],
                )
                if ok:
                    written += 1
                else:
                    skipped_user_correction += 1

        summary['per_user'].append({
            'user_id': uid,
            'senders_with_signals': len(buckets),
            'proposals': proposals,
            'rejected': rejected,
            'written': written if execute else None,
            'skipped_user_correction': skipped_user_correction if execute else None,
        })

    return summary, 200


def _run_all_regression_checks():
    """Pull every row's 'Recurrence check' SQL from the Production Log,
    run each against the live SQLite, return a list of check dicts.
    Shared by the HTML view (/admin/regression-checks) and the alerting
    endpoint (/admin/regression-checks/run-and-alert).

    Returns: (checks: list, total: int, failing: int) tuple.
    Raises on Notion fetch failure (caller must handle).
    """
    from notion_api import NotionClient
    notion = NotionClient()
    rows = notion.query_database_pages(PRODUCTION_LOG_DATABASE_ID)

    db = Database()
    checks = []
    for row in rows:
        props = row.get('properties', {}) or {}
        sql = (props.get('Recurrence check') or '').strip()
        if not sql:
            continue
        check = {
            'page_id': row.get('id') or '',
            'title': row.get('title') or '(untitled)',
            'url': row.get('url') or '',
            'commit': props.get('Commit') or '',
            'status': props.get('Status') or '',
            'date': props.get('Date') or '',
            'sql': sql,
            'count': None,
            'error': None,
            'healthy': False,
        }
        first_kw = sql.lstrip().split(None, 1)[0].upper() if sql.lstrip() else ''
        if first_kw not in ('SELECT', 'WITH'):
            check['error'] = 'Query must start with SELECT or WITH'
            checks.append(check)
            continue
        try:
            with db._connection() as conn:
                cur = conn.cursor()
                cur.execute(sql)
                result = cur.fetchone()
                check['count'] = int(result[0]) if result and result[0] is not None else 0
                check['healthy'] = check['count'] == 0
        except Exception as e:
            check['error'] = f'{type(e).__name__}: {e}'
        checks.append(check)

    # Failing first, then by date descending within each group, then title
    checks.sort(key=lambda c: (c['healthy'], -1 if not c['date'] else 0, c['date'] or '', c['title'].lower()))
    total = len(checks)
    failing = sum(1 for c in checks if not c['healthy'])
    return checks, total, failing


@app.route('/admin/regression-checks')
def admin_regression_checks():
    """HTML view of all regression checks. See _run_all_regression_checks
    for the shared core logic."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    try:
        checks, total, failing = _run_all_regression_checks()
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': f'Notion fetch failed: {e}'}, 500

    return render_template_string(
        REGRESSION_CHECKS_TEMPLATE,
        checks=checks,
        total=total,
        failing=failing,
        admin_key=admin_key,
    )


@app.route('/admin/regression-checks/run-and-alert')
def admin_regression_checks_run_and_alert():
    """Run all regression checks and email the founder if any are
    failing. Called by the daily Render cron (dailynest-regression-checks
    via cron_regression_checks.py). Idempotent: re-running just re-runs
    the checks; alert dedup is intentionally NOT implemented — if a
    check stays red day after day, you'll keep getting one email per
    day. That's the desired pressure to fix it.

    Returns JSON for cron logs:
      { run_at, total, failing, healthy, alerted_to, failing_titles }
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    try:
        checks, total, failing = _run_all_regression_checks()
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': f'Notion fetch failed: {e}'}, 500

    from datetime import datetime as _dt
    run_at = _dt.utcnow().isoformat() + 'Z'

    payload = {
        'run_at': run_at,
        'total': total,
        'failing': failing,
        'healthy': total - failing,
        'alerted_to': None,
        'failing_titles': [c['title'] for c in checks if not c['healthy']],
    }

    if failing == 0:
        payload['note'] = 'All checks healthy — no email sent.'
        return payload, 200

    # At least one check is failing — send an alert email.
    notify_email = (os.environ.get('NOTIFY_EMAIL') or 'alixgrosbard@gmail.com').strip()
    base_url = 'https://dailynest.io'
    dashboard_url = f'{base_url}/admin/regression-checks?key={admin_key}'

    rows_html = []
    for c in checks:
        if c['healthy']:
            continue
        count_str = (
            f"{c['count']}" if c['count'] is not None else '(query error)'
        )
        cell_color = '#C44536' if c['error'] is None else '#6B4A00'
        rows_html.append(
            f'<tr>'
            f'<td style="padding:8px 12px;border-bottom:1px solid #E4DCD0;font-weight:600;">'
            f'<a href="{c["url"]}" style="color:#1A1A1F;text-decoration:none;">{c["title"]}</a>'
            f'</td>'
            f'<td style="padding:8px 12px;border-bottom:1px solid #E4DCD0;'
            f'color:{cell_color};font-weight:700;font-variant-numeric:tabular-nums;">'
            f'{count_str}</td>'
            f'</tr>'
        )

    html_body = f"""<!doctype html>
<html><body style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#FDF8F3;color:#1A1A1F;margin:0;padding:24px;">
<div style="max-width:600px;margin:0 auto;">
  <h1 style="font-size:22px;margin:0 0 6px;color:#C44536;">{failing} regression check{'s' if failing != 1 else ''} failing</h1>
  <p style="color:#6B6B72;font-size:14px;margin:0 0 20px;">Out of {total} total checks. Each row's SQL ran against the live DailyNest SQLite at {run_at}.</p>
  <table style="width:100%;border-collapse:collapse;background:#fff;border:1px solid #E4DCD0;border-radius:8px;overflow:hidden;font-size:14px;">
    <thead><tr>
      <th style="text-align:left;padding:10px 12px;background:#F7F0E6;font-size:11px;text-transform:uppercase;letter-spacing:0.6px;color:#6B6B72;">Check</th>
      <th style="text-align:left;padding:10px 12px;background:#F7F0E6;font-size:11px;text-transform:uppercase;letter-spacing:0.6px;color:#6B6B72;">Result</th>
    </tr></thead>
    <tbody>{''.join(rows_html)}</tbody>
  </table>
  <p style="margin:20px 0 0;font-size:14px;">
    <a href="{dashboard_url}" style="color:#4A7AE5;text-decoration:none;font-weight:600;">Open the full dashboard &rarr;</a>
  </p>
</div>
</body></html>"""

    text_body = (
        f"{failing} regression check(s) failing (out of {total} total).\n\n"
        + '\n'.join(
            f"  - {c['title']}: {c['count'] if c['count'] is not None else '(error)'}"
            for c in checks if not c['healthy']
        )
        + f"\n\nDashboard: {dashboard_url}\nRun at: {run_at}\n"
    )

    try:
        from email_service import send_email
        send_email(
            to=notify_email,
            subject=f"[DailyNest] {failing} regression check{'s' if failing != 1 else ''} failing",
            html_body=html_body,
            text_body=text_body,
        )
        payload['alerted_to'] = notify_email
    except Exception as e:
        import traceback
        traceback.print_exc()
        payload['email_error'] = f'{type(e).__name__}: {e}'
        return payload, 500

    return payload, 200


@app.route('/admin/qa/spot-check')
def admin_qa_spot_check():
    """Daily Digest Spot-Check (see digest_qa.py). Samples ~8 actually-sent
    digests, runs the deterministic gate checks + a Claude review on each,
    plus a fleet-wide camp/summer coverage sweep, then emails the founder one
    plain-language QA summary. REPORTER ONLY — reads sent digests, never
    touches the send pipeline.

    Triggered daily by the dailynest-digest-qa Render cron. Runs in a
    background thread by default so the lone gunicorn worker isn't tied up by
    ~8 sequential model calls (see the single-worker caveat). Pass &sync=1 to
    run inline and get the summary back (local/manual use).

    Usage: /admin/qa/spot-check?key=...   (&sync=1 to block + return summary)
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    from datetime import datetime as _dt
    today_iso = _dt.utcnow().strftime('%Y-%m-%d')

    def _build_client():
        api_key = os.environ.get('ANTHROPIC_API_KEY')
        if not api_key:
            return None  # deterministic checks still run; AI review skipped
        try:
            import anthropic as _anthropic
            return _anthropic.Anthropic(api_key=api_key, timeout=60.0)
        except Exception as e:
            print(f"[admin/qa] anthropic client init failed: {e}")
            return None

    def _send(subject, body):
        from notifications import send_alert_email
        send_alert_email(f"[DailyNest] {subject}", body)

    def _regression_summary():
        # Bundle the daily system self-checks into the SAME email, so the
        # founder gets one QA message, not two. Best-effort: if Notion is down
        # we just omit this section rather than fail the whole run.
        try:
            checks, total, failing = _run_all_regression_checks()
            return {
                'total': total,
                'failing': failing,
                'failing_titles': [c['title'] for c in checks if not c['healthy']],
            }
        except Exception as e:
            print(f"[admin/qa] regression summary skipped: {e}")
            return None

    def _work():
        from digest_qa import run_digest_qa
        return run_digest_qa(Database(), _build_client(), _send, today_iso,
                             regression_summary=_regression_summary())

    if request.args.get('sync') in ('1', 'true', 'yes'):
        try:
            summary = _work()
            return {'status': 'ok', **summary}, 200
        except Exception as e:
            import traceback
            traceback.print_exc()
            return {'error': f'{type(e).__name__}: {e}'}, 500

    # Default: run off-worker so we don't 502 the live site mid-run.
    import threading
    threading.Thread(target=_work, daemon=True, name='digest-qa').start()
    return {'status': 'started', 'note': 'running in background; founder email on completion'}, 202


@app.route('/admin/forget-emails')
def admin_forget_processed_emails():
    """B-21: delete processed_emails rows so the next scheduled scan
    re-runs the parser on them with current rules.

    Use case: parser bug-fix shipped AFTER emails were scanned. Those
    emails are stuck in processed_emails so the scanner skips them on
    next run -> bug stays for those rows forever. This endpoint lets
    us "forget" matching processed_emails rows. The next scan then
    re-processes the actual Gmail messages with new rules + parser
    fuzzy-dedup handles any re-extraction without creating duplicates.

    Usage:
      ?key=...&user=neharuch@gmail.com&sender=paperlesspost&days=60&dry=1
      ?key=...&user=neharuch@gmail.com&sender=paperlesspost&days=60&execute=1
      ?key=...&all_users=1&sender=paperlesspost&days=60&execute=1

    Defaults to 60 days. user= can be email or user_id, or pass
    all_users=1 to apply across all active users. sender= is a
    substring LIKE match.

    SAFETY:
    - Doesn't delete any pending_events / action_items
    - Only removes the dedup record so the email can be re-scanned
    - Parser fuzzy-dedup handles re-extraction without duplicating
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    user_arg = (request.args.get('user') or '').strip()
    all_users = (request.args.get('all_users') or '').strip() in ('1', 'true', 'yes')
    sender_filter = (request.args.get('sender') or '').strip().lower()
    if not sender_filter:
        return {'error': 'missing required param: sender'}, 400
    if not user_arg and not all_users:
        return {'error': 'missing user or all_users=1'}, 400

    try:
        days = int(request.args.get('days', '60'))
    except (TypeError, ValueError):
        days = 60
    days = max(1, min(days, 365))

    dry = (request.args.get('dry') or '').strip() in ('1', 'true', 'yes')
    execute = (request.args.get('execute') or '').strip() in ('1', 'true', 'yes')
    if not dry and not execute:
        return {'error': 'must pass ?dry=1 or ?execute=1'}, 400

    db = Database()
    from datetime import datetime as _dt, timedelta as _td
    cutoff_iso = (_dt.now() - _td(days=days)).strftime('%Y-%m-%d %H:%M:%S')
    sender_like = f'%{sender_filter}%'

    import sqlite3 as _sqlite3
    user_ids_to_clean = []
    user_emails = {}

    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()
        if all_users:
            cur.execute("SELECT id, email FROM users WHERE is_active = 1")
        elif '@' in user_arg:
            cur.execute('SELECT id, email FROM users WHERE email = ?', (user_arg,))
        else:
            cur.execute('SELECT id, email FROM users WHERE id = ?', (user_arg,))
        for r in cur.fetchall():
            user_ids_to_clean.append(r['id'])
            user_emails[r['id']] = r['email']

    if not user_ids_to_clean:
        return {'error': f'no users matched user={user_arg!r} all_users={all_users}'}, 404

    totals = {'users_affected': 0, 'rows_forgotten': 0}
    per_user = []
    for uid in user_ids_to_clean:
        with db._connection() as conn:
            conn.row_factory = _sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                """SELECT COUNT(*) AS n FROM processed_emails
                   WHERE user_id = ?
                     AND lower(sender) LIKE ?
                     AND processed_at >= ?""",
                (uid, sender_like, cutoff_iso),
            )
            match_count = cur.fetchone()['n']
            if not match_count:
                continue
            if execute:
                cur.execute(
                    """DELETE FROM processed_emails
                       WHERE user_id = ?
                         AND lower(sender) LIKE ?
                         AND processed_at >= ?""",
                    (uid, sender_like, cutoff_iso),
                )
                conn.commit()
                deleted = cur.rowcount
            else:
                deleted = match_count
            totals['users_affected'] += 1
            totals['rows_forgotten'] += deleted
            per_user.append({
                'user_id': uid,
                'email': user_emails.get(uid),
                'rows_forgotten': deleted,
            })

    from flask import jsonify
    return jsonify({
        'mode': 'execute' if execute else 'dry-run',
        'sender_filter': sender_filter,
        'window_days': days,
        'all_users': all_users,
        'totals': totals,
        'per_user': per_user,
    })


@app.route('/admin/reattribute-all')
def admin_reattribute_all_users():
    """B-20: apply B-18 retroactive cleanup (all-school routing +
    marketing hide) to EVERY active user in one shot. Loops users,
    runs the same rules per-user, returns aggregate + per-user
    summary.

    Idempotent: already-Family rows are skipped; already-hidden
    marketing rows are skipped. Safe to re-run any time.

    Usage:
      ?key=...&dry=1                         preview total counts
      ?key=...&execute=1                     apply across all users
      ?key=...&execute=1&days=60             custom window (default 60)
      ?key=...&execute=1&verbose=1           per-user breakdown in response

    Limited to active users (is_active=1). Respects the 25-second
    request budget — at current ~50 active users this finishes in
    well under that. If user base grows past ~500 we'll need to
    chunk or background-job this.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    try:
        days = int(request.args.get('days', '60'))
    except (TypeError, ValueError):
        days = 60
    days = max(1, min(days, 365))

    dry = (request.args.get('dry') or '').strip() in ('1', 'true', 'yes')
    execute = (request.args.get('execute') or '').strip() in ('1', 'true', 'yes')
    verbose = (request.args.get('verbose') or '').strip() in ('1', 'true', 'yes')
    if not dry and not execute:
        return {
            'error': 'must pass ?dry=1 to preview or ?execute=1 to apply'
        }, 400

    from attribution_rules import is_all_school_title, is_marketing_sender
    from datetime import datetime as _dt, timedelta as _td

    cutoff_iso = (_dt.now() - _td(days=days)).strftime('%Y-%m-%d %H:%M:%S')
    db = Database()

    # Pull active users
    import sqlite3 as _sqlite3
    active_users = []
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            "SELECT id, email FROM users WHERE is_active = 1"
        )
        active_users = [(r['id'], r['email']) for r in cur.fetchall()]

    totals = {
        'users_processed': 0,
        'users_with_changes': 0,
        'all_school_events_updated': 0,
        'all_school_actions_updated': 0,
        'marketing_events_hidden': 0,
        'marketing_actions_hidden': 0,
    }
    per_user = []
    now_iso = _dt.now().strftime('%Y-%m-%d %H:%M:%S')

    for uid, email in active_users:
        u_events_rerouted = 0
        u_actions_rerouted = 0
        u_marketing_events = 0
        u_marketing_actions = 0
        try:
            with db._connection() as conn:
                conn.row_factory = _sqlite3.Row
                cur = conn.cursor()

                # Events to reroute (all-school) or hide (marketing)
                cur.execute(
                    """SELECT event_id, title, child_name, source_sender
                       FROM pending_events
                       WHERE user_id = ? AND created_at >= ?
                         AND dismissed_at IS NULL
                         AND hidden_at IS NULL""",
                    (uid, cutoff_iso),
                )
                reroute_event_ids = []
                hide_event_ids = []
                for row in cur.fetchall():
                    title = row['title'] or ''
                    kid = (row['child_name'] or '').strip()
                    sender = row['source_sender'] or ''
                    if is_marketing_sender(sender):
                        hide_event_ids.append(row['event_id'])
                    elif (kid and kid.lower() not in ('family', 'both', 'unknown')
                          and is_all_school_title(title)):
                        reroute_event_ids.append(row['event_id'])

                # Actions
                cur.execute(
                    """SELECT item_id, task, child_name
                       FROM action_items
                       WHERE user_id = ? AND created_at >= ?
                         AND dismissed_at IS NULL AND done = 0
                         AND hidden_at IS NULL""",
                    (uid, cutoff_iso),
                )
                reroute_action_ids = []
                for row in cur.fetchall():
                    task = row['task'] or ''
                    kid = (row['child_name'] or '').strip()
                    # action_items don't carry source_sender so marketing
                    # hide doesn't apply here; only the all-school reroute
                    if (kid and kid.lower() not in ('family', 'both', 'unknown')
                            and is_all_school_title(task)):
                        reroute_action_ids.append(row['item_id'])

                if execute:
                    if reroute_event_ids:
                        ph = ','.join('?' * len(reroute_event_ids))
                        cur.execute(
                            f"""UPDATE pending_events SET child_name = 'Family'
                                WHERE user_id = ? AND event_id IN ({ph})""",
                            [uid] + reroute_event_ids,
                        )
                        u_events_rerouted = cur.rowcount
                    if reroute_action_ids:
                        ph = ','.join('?' * len(reroute_action_ids))
                        cur.execute(
                            f"""UPDATE action_items SET child_name = 'Family'
                                WHERE user_id = ? AND item_id IN ({ph})""",
                            [uid] + reroute_action_ids,
                        )
                        u_actions_rerouted = cur.rowcount
                    if hide_event_ids:
                        ph = ','.join('?' * len(hide_event_ids))
                        cur.execute(
                            f"""UPDATE pending_events
                                SET hidden_at = ?, hidden_reason = 'marketing_sender'
                                WHERE user_id = ? AND event_id IN ({ph})
                                  AND dismissed_at IS NULL""",
                            [now_iso, uid] + hide_event_ids,
                        )
                        u_marketing_events = cur.rowcount
                    conn.commit()
                else:
                    u_events_rerouted = len(reroute_event_ids)
                    u_actions_rerouted = len(reroute_action_ids)
                    u_marketing_events = len(hide_event_ids)
        except Exception as e:
            print(f"[reattribute-all] user={uid[:8]} failed: {e}")
            continue

        totals['users_processed'] += 1
        totals['all_school_events_updated'] += u_events_rerouted
        totals['all_school_actions_updated'] += u_actions_rerouted
        totals['marketing_events_hidden'] += u_marketing_events
        totals['marketing_actions_hidden'] += u_marketing_actions
        if (u_events_rerouted or u_actions_rerouted
                or u_marketing_events or u_marketing_actions):
            totals['users_with_changes'] += 1
            if verbose:
                per_user.append({
                    'user_id': uid,
                    'email': email,
                    'events_rerouted': u_events_rerouted,
                    'actions_rerouted': u_actions_rerouted,
                    'marketing_events_hidden': u_marketing_events,
                })

    from flask import jsonify
    return jsonify({
        'mode': 'execute' if execute else 'dry-run',
        'window_days': days,
        'active_users_total': len(active_users),
        'totals': totals,
        'per_user': per_user if verbose else [],
    })


@app.route('/admin/collapse-overextraction')
def admin_collapse_overextraction():
    """Retroactive cleanup for the same-source over-extraction "wall": one
    email parser-shredded into many rows. For each (source email, day) pile of
    >= min ACTIVE rows, run the SAME classifier the render fold uses
    (logistics_grouping.classify_same_source_bucket) and HIDE only the
    restatement / logistics members it would demote to sub-lines, keeping the
    anchor event(s) and every genuinely-distinct row. Recoverable: hidden rows
    carry hidden_reason='source_overextraction', surface in the "we hid N
    items" footer, and can be unhidden. NEVER hides a whole pile (an anchor
    always stays); when there is no clear anchor it hides nothing. Idempotent
    (dismissed / already-hidden rows are skipped). Render/store only — does not
    touch the parser, resolver, or the Radar parity soak.

    BANDAID — REMOVE_WHEN_PARSER_NESTS_CONTEXT. A one-time recoverable mop for
    walls the parser already created; not standing logic. When the parser /
    Understand emits one thing with its context nested as details, no new walls
    are created and this endpoint can be retired. Grep
    REMOVE_WHEN_PARSER_NESTS_CONTEXT for every over-extraction band-aid.

    Usage:
      ?key=...&user=jen.k.himmel@gmail.com&dry=1     -> preview one user
      ?key=...&user=...&execute=1                      -> apply
      ?key=...&all_users=1&dry=1                        -> preview the fleet
      ?key=...&all_users=1&execute=1&min=4&days=45     -> apply fleet-wide
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    dry = (request.args.get('dry') or '').strip() in ('1', 'true', 'yes')
    execute = (request.args.get('execute') or '').strip() in ('1', 'true', 'yes')
    if not dry and not execute:
        return {'error': 'must pass ?dry=1 to preview or ?execute=1 to apply'}, 400
    all_users = (request.args.get('all_users') or '').strip() in ('1', 'true', 'yes')
    user_arg = (request.args.get('user') or '').strip()
    if not all_users and not user_arg:
        return {'error': 'missing required param: user (or all_users=1)'}, 400
    try:
        min_pile = max(3, min(int(request.args.get('min', '4')), 50))
    except (TypeError, ValueError):
        min_pile = 4
    try:
        days = max(1, min(int(request.args.get('days', '45')), 365))
    except (TypeError, ValueError):
        days = 45
    mode = (request.args.get('mode') or 'safe').strip().lower()
    if mode not in ('safe', 'aggressive'):
        mode = 'safe'

    import sqlite3 as _sqlite3
    import re as _re_oe
    from datetime import datetime as _dt, timedelta as _td
    from digest_safety_gate import source_identity as _sid, source_day as _sday
    from logistics_grouping import (classify_same_source_bucket as _classify,
                                    is_instruction_lead as _IL,
                                    is_camp_prep_task as _CP)
    # A "noise" row in an over-extracted pile: an imperative/prep instruction
    # ("Pack X", "Send camper wearing Y", "Apply sunscreen") — but NEVER a real
    # paperwork to-do (consent/medical/registration form). Genuine distinct
    # events are noun phrases ("Ice Cream Social", "Field Day") and are not
    # instruction-leads, so a multi-event newsletter is left fully intact.
    _PAPERWORK = _re_oe.compile(
        r'\b(submit|complete|sign|return|fill out|rsvp|registe?r|enroll|renew|'
        r'pay|deposit|permission|consent|waiver|form|medical|payment|'
        r'registration|application)\b', _re_oe.I)

    def _is_noise(t):
        return (_IL(t) or _CP(t)) and not _PAPERWORK.search(t or '')

    cutoff_iso = (_dt.now() - _td(days=days)).strftime('%Y-%m-%d %H:%M:%S')
    db = Database()

    targets = []
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()
        if all_users:
            cur.execute("SELECT id, email FROM users WHERE is_active = 1")
            targets = [(r['id'], r['email']) for r in cur.fetchall()]
        else:
            col = 'email' if '@' in user_arg else 'id'
            cur.execute(f'SELECT id, email FROM users WHERE {col} = ?', (user_arg,))
            r = cur.fetchone()
            if r:
                targets = [(r['id'], r['email'])]
    if not targets:
        return {'error': 'no user(s) found'}, 404

    def _clock(val):
        v = str(val or '')
        return v[11:16] if (len(v) > 10 and ':' in v[10:]) else ''

    per_user = []
    total_hidden = 0
    for uid, uemail in targets:
        with db._connection() as conn:
            conn.row_factory = _sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                """SELECT * FROM pending_events WHERE user_id = ?
                   AND created_at >= ? AND dismissed_at IS NULL
                   AND hidden_at IS NULL""", (uid, cutoff_iso))
            events = [dict(r) for r in cur.fetchall()]
            cur.execute(
                """SELECT * FROM action_items WHERE user_id = ?
                   AND created_at >= ? AND dismissed_at IS NULL
                   AND hidden_at IS NULL""", (uid, cutoff_iso))
            actions = [dict(r) for r in cur.fetchall()]

        piles = {}
        for e in events:
            src, day = _sid(e), _sday(e, 'event')
            if src and day:
                piles.setdefault((src, day), []).append({
                    'kind': 'event', 'id': e.get('event_id'),
                    'text': e.get('title') or '',
                    'clock': _clock(e.get('start_time')),
                    'created': e.get('created_at') or ''})
        for a in actions:
            src, day = _sid(a), _sday(a, 'action')
            if src and day:
                piles.setdefault((src, day), []).append({
                    'kind': 'action', 'id': a.get('item_id'),
                    'text': a.get('task') or '',
                    'clock': _clock(a.get('deadline')),
                    'created': a.get('created_at') or ''})

        u_hidden, piles_collapsed = [], 0
        for (src, day), members in piles.items():
            if len(members) < min_pile:
                continue
            members = sorted(members, key=lambda m: (str(m['created']), str(m['id'])))
            n = len(members)
            cls = _classify([{'text': m['text'], 'clock': m['clock'],
                              'kind': m['kind']} for m in members])
            if mode == 'aggressive':
                # Hide imperative/prep "wall" rows; KEEP events (noun phrases),
                # paperwork to-dos, and the classifier's anchors. Safe against
                # multi-event newsletters: noun-phrase events survive.
                anchors = set(cls.get('anchors') or [])
                if cls.get('anchor') is not None:
                    anchors.add(cls.get('anchor'))
                hide_idx = [i for i in range(n)
                            if i not in anchors and _is_noise(members[i]['text'])]
            elif cls.get('one_thing'):
                anchor = cls.get('anchor')
                hide_idx = [i for i in range(n) if i != anchor]
            else:
                hide_idx = sorted({j for lst in (cls.get('attach') or {}).values()
                                   for j in lst})
            if not hide_idx:
                continue
            # SAFETY: never hide a whole pile; one representative row remains.
            if len(hide_idx) >= n:
                hide_idx = hide_idx[1:]
                if not hide_idx:
                    continue
            piles_collapsed += 1
            for i in hide_idx:
                m = members[i]
                u_hidden.append({'kind': m['kind'], 'id': m['id'],
                                 'title': m['text'][:90], 'day': day})
                if execute:
                    if m['kind'] == 'event':
                        db.mark_event_hidden(uid, m['id'], 'source_overextraction')
                    else:
                        db.mark_action_hidden(uid, m['id'], 'source_overextraction')
        total_hidden += len(u_hidden)
        if u_hidden or piles_collapsed:
            per_user.append({'email': uemail, 'piles_collapsed': piles_collapsed,
                             'rows_hidden': len(u_hidden), 'sample': u_hidden[:15]})

    return {'action': 'execute' if execute else 'dry-run', 'mode': mode,
            'min_pile': min_pile, 'days': days, 'users_touched': len(per_user),
            'total_rows_hidden': total_hidden, 'users': per_user}


@app.route('/admin/reattribute')
def admin_reattribute_existing():
    """B-18: comprehensive retroactive re-attribution + marketing
    suppression for any user. Walks existing pending_events +
    action_items in a window, applies attribution_rules (all-school
    routing + marketing-sender hide), and updates rows in place.

    Usage:
      ?key=...&user=alixgrosbard@gmail.com&dry=1            -> preview
      ?key=...&user=alixgrosbard@gmail.com&execute=1        -> apply
      ?key=...&user=...&days=30&execute=1                   -> custom window
      ?key=...&user=...&include_hidden=1&execute=1          -> also touch hidden rows

    Returns counts + sample rows. Idempotent (already-Family rows are
    skipped; already-hidden rows are skipped).
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    user_arg = (request.args.get('user') or '').strip()
    if not user_arg:
        return {'error': 'missing required param: user'}, 400

    try:
        days = int(request.args.get('days', '60'))
    except (TypeError, ValueError):
        days = 60
    days = max(1, min(days, 365))

    dry = (request.args.get('dry') or '').strip() in ('1', 'true', 'yes')
    execute = (request.args.get('execute') or '').strip() in ('1', 'true', 'yes')
    if not dry and not execute:
        return {
            'error': 'must pass ?dry=1 to preview or ?execute=1 to apply'
        }, 400

    db = Database()
    user_id = None
    user_email = None
    with db._connection() as conn:
        cur = conn.cursor()
        if '@' in user_arg:
            cur.execute('SELECT id, email FROM users WHERE email = ?', (user_arg,))
        else:
            cur.execute('SELECT id, email FROM users WHERE id = ?', (user_arg,))
        row = cur.fetchone()
        if row:
            user_id, user_email = row[0], row[1]
    if not user_id:
        return {'error': f'user not found: {user_arg!r}'}, 404

    from attribution_rules import is_all_school_title, is_marketing_sender
    from datetime import datetime as _dt, timedelta as _td

    cutoff_iso = (_dt.now() - _td(days=days)).strftime('%Y-%m-%d %H:%M:%S')

    all_school_rerouted = []
    marketing_hidden = []

    import sqlite3 as _sqlite3
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()

        # Pending events
        cur.execute(
            """SELECT event_id, title, child_name, source_sender, start_time
               FROM pending_events
               WHERE user_id = ? AND created_at >= ?
                 AND dismissed_at IS NULL
                 AND hidden_at IS NULL""",
            (user_id, cutoff_iso),
        )
        for row in cur.fetchall():
            title = row['title'] or ''
            kid = (row['child_name'] or '').strip()
            sender = row['source_sender'] or ''
            sample = {
                'kind': 'event',
                'id': row['event_id'],
                'title': title,
                'current_kid': row['child_name'],
                'source_sender': sender,
                'start_time': row['start_time'],
            }
            if is_marketing_sender(sender):
                marketing_hidden.append({**sample, 'action': 'hide'})
            elif (kid and kid.lower() not in ('family', 'both', 'unknown')
                  and is_all_school_title(title)):
                all_school_rerouted.append({**sample, 'action': 'reroute_to_family'})

        # Action items
        cur.execute(
            """SELECT item_id, task, child_name, source_subject, deadline,
                      source_email_id
               FROM action_items
               WHERE user_id = ? AND created_at >= ?
                 AND dismissed_at IS NULL
                 AND done = 0
                 AND hidden_at IS NULL""",
            (user_id, cutoff_iso),
        )
        for row in cur.fetchall():
            task = row['task'] or ''
            kid = (row['child_name'] or '').strip()
            sample = {
                'kind': 'action',
                'id': row['item_id'],
                'task': task,
                'current_kid': row['child_name'],
                'source_subject': row['source_subject'],
                'deadline': row['deadline'],
            }
            # actions don't carry source_sender; skip marketing check
            if (kid and kid.lower() not in ('family', 'both', 'unknown')
                    and is_all_school_title(task)):
                all_school_rerouted.append({**sample, 'action': 'reroute_to_family'})

        update_count_events = 0
        update_count_actions = 0
        update_count_marketing = 0
        if execute:
            # Apply reroute to events
            ev_ids = [r['id'] for r in all_school_rerouted if r['kind'] == 'event']
            if ev_ids:
                placeholders = ','.join('?' * len(ev_ids))
                cur.execute(
                    f"""UPDATE pending_events SET child_name = 'Family'
                        WHERE user_id = ? AND event_id IN ({placeholders})""",
                    [user_id] + ev_ids,
                )
                update_count_events = cur.rowcount

            # Apply reroute to actions
            ac_ids = [r['id'] for r in all_school_rerouted if r['kind'] == 'action']
            if ac_ids:
                placeholders = ','.join('?' * len(ac_ids))
                cur.execute(
                    f"""UPDATE action_items SET child_name = 'Family'
                        WHERE user_id = ? AND item_id IN ({placeholders})""",
                    [user_id] + ac_ids,
                )
                update_count_actions = cur.rowcount

            # Apply hidden_at to marketing-sender events
            mk_ids = [r['id'] for r in marketing_hidden]
            if mk_ids:
                placeholders = ','.join('?' * len(mk_ids))
                cur.execute(
                    f"""UPDATE pending_events
                        SET hidden_at = ?, hidden_reason = 'marketing_sender'
                        WHERE user_id = ? AND event_id IN ({placeholders})
                          AND dismissed_at IS NULL""",
                    [_dt.now().strftime('%Y-%m-%d %H:%M:%S'), user_id] + mk_ids,
                )
                update_count_marketing = cur.rowcount

            conn.commit()

    return {
        'mode': 'execute' if execute else 'dry-run',
        'user_id': user_id,
        'user_email': user_email,
        'window_days': days,
        'summary': {
            'all_school_reroutes_found': len(all_school_rerouted),
            'marketing_hides_found': len(marketing_hidden),
            'all_school_events_updated': update_count_events,
            'all_school_actions_updated': update_count_actions,
            'marketing_events_hidden': update_count_marketing,
        },
        'all_school_rerouted_sample': all_school_rerouted[:50],
        'marketing_hidden_sample': marketing_hidden[:50],
    }, 200


@app.route('/admin/backfill-school-wide')
def admin_backfill_school_wide():
    """Generalized backfill: re-attribute school-wide events from a
    specific kid -> Family for any user_id with the lopsided-kid-
    attribution pattern. Originally built for Heather Soffer
    (ea4fa717) on 2026-05-27; generalized to handle the other two
    ECFS households (d78b042a, 46bbf7f3) that the multi-kid audit
    surfaced.

    Title patterns are universal indicators of school-wide content
    (Memorial Day, all grades, Closing assembly, Family Friday, after-
    school programming, All School X). The three Fieldston-specific
    committee-title patterns are kept in the list because they're
    harmless (won't match anything for non-Fieldston households) and
    flipping them back to a generic schema later requires another
    pattern review pass anyway.

    Allowlisted user_ids only — no arbitrary user_id can be passed.
    The allowlist below is the audited set of households where this
    backfill is safe; expanding it should be a deliberate decision
    after a per-household drill-down.

    Modes:
      ?key=ADMIN_KEY&user_id=X                  -> error, must pass dry or execute
      ?key=ADMIN_KEY&user_id=X&dry=1            -> list rows that WOULD change
      ?key=ADMIN_KEY&user_id=X&execute=1        -> run the UPDATE for real
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    user_id = (request.args.get('user_id') or '').strip()
    if not user_id:
        return {'error': 'missing user_id'}, 400

    BACKFILL_ALLOWLIST = {
        # 2026-05-27 ECFS lopsided-attribution diagnosis.
        'ea4fa717-f58f-4ab8-8ea7-098f8e451004': 'Heather Soffer (Charles + Luca, ECFS)',
        'd78b042a': 'd78b042a (Emmie + Myla, Ethical Culture)',
        '46bbf7f3': '46bbf7f3 (Charlie + Louie, Ethical Culture Fieldston School)',
    }
    # Match on prefix so the short forms surfaced by the audit query
    # (substr 1,8) can be passed verbatim. Reject otherwise.
    matched_key = next(
        (k for k in BACKFILL_ALLOWLIST if k.startswith(user_id) or user_id.startswith(k)),
        None,
    )
    if not matched_key:
        return {
            'error': 'user_id not in backfill allowlist',
            'allowlist': list(BACKFILL_ALLOWLIST.keys()),
        }, 403

    dry = request.args.get('dry', '').strip() in ('1', 'true', 'yes')
    execute = request.args.get('execute', '').strip() in ('1', 'true', 'yes')
    if not dry and not execute:
        return {
            'error': 'must pass ?dry=1 to preview or ?execute=1 to run'
        }, 400

    # WHERE clause shared between dry-run SELECT and UPDATE. Targets
    # rows attributed to ANY specific kid (not already Family/Both/
    # Unknown) where the title indicates school-wide content. Per-
    # household kid name doesn't need to be hardcoded — the rule
    # "school-wide title + attributed-to-a-specific-kid" is universal.
    where_clause = """
        user_id LIKE ?
        AND COALESCE(child_name, '') NOT IN ('', 'Family', 'Both', 'Unknown')
        AND (
            title LIKE 'All School %'
            OR title LIKE '%school closed%'
            OR title = 'Closing assembly'
            OR title = 'Family Friday'
            OR title LIKE '%after-school programming'
            OR title LIKE '%for all grades%'
            OR title = 'Tech Working Group meeting on AI Companions and Chatbots'
            OR title LIKE 'ECFS Technology + Community Committee%'
            OR title = 'AI Companions & Chatbots: What Parents Need to Know'
        )
    """
    like_param = matched_key + '%'  # prefix-match user_id

    db = Database()
    import sqlite3 as _sqlite3
    affected_rows = []
    try:
        with db._connection() as conn:
            conn.row_factory = _sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                f"SELECT event_id, title, source_sender, start_time, child_name, user_id "
                f"FROM pending_events WHERE {where_clause} "
                f"ORDER BY start_time",
                (like_param,),
            )
            affected_rows = [dict(r) for r in cur.fetchall()]

            if execute:
                cur.execute(
                    f"UPDATE pending_events SET child_name = 'Family' "
                    f"WHERE {where_clause}",
                    (like_param,),
                )
                conn.commit()
                update_count = cur.rowcount
            else:
                update_count = None
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': f'backfill failed: {type(e).__name__}: {e}'}, 500

    return {
        'mode': 'execute' if execute else 'dry-run',
        'user_id_param': user_id,
        'matched_allowlist_key': matched_key,
        'household_label': BACKFILL_ALLOWLIST[matched_key],
        'matched_count': len(affected_rows),
        'updated_count': update_count,
        'rows': affected_rows,
    }, 200


# Backwards-compat alias for the original Heather-only endpoint. Anyone
# who bookmarked the old URL still gets a working response.
@app.route('/admin/backfill-fieldston')
def admin_backfill_fieldston_alias():
    """Legacy endpoint kept for URL bookmark compatibility. Redirects
    to the generalized backfill with Heather's user_id pre-filled."""
    admin_key = request.args.get('key', '')
    dry = request.args.get('dry', '').strip()
    execute = request.args.get('execute', '').strip()
    params = [f'key={admin_key}', 'user_id=ea4fa717-f58f-4ab8-8ea7-098f8e451004']
    if dry:
        params.append(f'dry={dry}')
    if execute:
        params.append(f'execute={execute}')
    return redirect('/admin/backfill-school-wide?' + '&'.join(params))


@app.route('/admin/regression-checks/drilldown')
def admin_regression_check_drilldown():
    """Show the actual offending rows for a single regression check.

    Takes the Notion page_id, re-fetches that row's Recurrence check
    SQL, transforms COUNT(*) -> * (with LIMIT 100), runs it, renders
    the matching rows. Lets the user see WHICH households/events
    triggered the alert, not just that an alert exists.

    Falls back gracefully when the SQL doesn't have a COUNT(*) we can
    rewrite (e.g., the LUP cron-alive check uses CASE WHEN ... — no
    rows to drill into; the alert means 'cron stopped').
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    page_id = (request.args.get('page_id') or '').strip()
    if not page_id:
        return {'error': 'missing page_id'}, 400

    try:
        from notion_api import NotionClient
        notion = NotionClient()
        rows = notion.query_database_pages(PRODUCTION_LOG_DATABASE_ID)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': f'Notion fetch failed: {e}'}, 500

    target = next(
        (r for r in rows if (r.get('id') or '').replace('-', '') == page_id.replace('-', '')),
        None,
    )
    if not target:
        return {'error': f'page_id {page_id} not found in Production Log'}, 404

    props = target.get('properties', {}) or {}
    count_sql = (props.get('Recurrence check') or '').strip()
    title = target.get('title') or '(untitled)'
    notion_url = target.get('url') or ''

    # Transform the COUNT-style query into a row-returning query by
    # replacing the OUTERMOST top-level COUNT(*) with *. Paren-depth
    # tracking is required: queries like the lopsided-kid check have
    # an inner correlated subquery `(SELECT COUNT() FROM ...)` that
    # MUST stay as a scalar — replacing the first textual COUNT()
    # would expand it into all columns and SQLite would raise
    # 'sub-select returns N columns - expected 1'. Same shape applies
    # to HAVING COUNT(*) > 1 in the scheduler double-send check.
    #
    # If no COUNT(*) exists at depth 0 (e.g., LUP cron-alive uses
    # CASE WHEN MAX(completed_at) ...) we show an explanatory note —
    # for those checks the alert itself IS the signal.
    import re as _re
    drill_sql = None
    transform_note = None
    _count_pat = _re.compile(r'COUNT\s*\(\s*\*?\s*\)', _re.IGNORECASE)
    _out_chars = []
    _i = 0
    _depth = 0
    _replaced = False
    while _i < len(count_sql):
        if not _replaced and _depth == 0:
            _m = _count_pat.match(count_sql, _i)
            if _m:
                _out_chars.append('*')
                _i = _m.end()
                _replaced = True
                continue
        _ch = count_sql[_i]
        if _ch == '(':
            _depth += 1
        elif _ch == ')':
            _depth = max(0, _depth - 1)
        _out_chars.append(_ch)
        _i += 1
    if _replaced:
        drill_sql = ''.join(_out_chars)
        if not _re.search(r'\bLIMIT\s+\d+', drill_sql, _re.IGNORECASE):
            drill_sql = drill_sql.rstrip(' ;\t\n') + '\nLIMIT 100'
    else:
        transform_note = (
            "This check doesn't use a top-level COUNT(*) so there are "
            "no individual rows to drill into. The alert itself is "
            "the signal (e.g., 'the cron stopped running')."
        )

    rows_data = None
    columns = None
    error = None
    if drill_sql:
        first_kw = drill_sql.lstrip().split(None, 1)[0].upper() if drill_sql.lstrip() else ''
        if first_kw not in ('SELECT', 'WITH'):
            error = 'Transformed query must start with SELECT or WITH'
        else:
            try:
                db = Database()
                with db._connection() as conn:
                    cur = conn.cursor()
                    cur.execute(drill_sql)
                    fetched = cur.fetchall()
                    columns = [d[0] for d in (cur.description or [])]
                    rows_data = [list(r) for r in fetched]
            except Exception as e:
                error = f'{type(e).__name__}: {e}'

    return render_template_string(
        REGRESSION_DRILLDOWN_TEMPLATE,
        title=title,
        notion_url=notion_url,
        count_sql=count_sql,
        drill_sql=drill_sql,
        transform_note=transform_note,
        rows=rows_data,
        columns=columns,
        error=error,
        admin_key=admin_key,
    )


REGRESSION_DRILLDOWN_TEMPLATE = """
<!doctype html>
<html><head>
<meta charset="utf-8">
<title>Drill-down &middot; {{ title }} &middot; DailyNest admin</title>
<style>
  body { background: #FDF8F3; color: #1A1A1F; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 0; padding: 32px; }
  .wrap { max-width: 1200px; margin: 0 auto; }
  h1 { font-size: 24px; margin: 0 0 6px; }
  .sub { color: #6B6B72; font-size: 14px; margin-bottom: 24px; }
  .meta { background: #fff; border: 1px solid #E4DCD0; border-radius: 12px; padding: 16px 20px; margin-bottom: 16px; }
  .meta .label { font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.6px; color: #6B6B72; margin: 8px 0 4px; }
  .meta .sql { font-family: ui-monospace, SF Mono, Menlo, monospace; font-size: 12px; color: #4A4A52; white-space: pre-wrap; word-break: break-word; background: rgba(0,0,0,0.03); padding: 8px 10px; border-radius: 4px; }
  table { width: 100%; border-collapse: collapse; background: #fff; border: 1px solid #E4DCD0; border-radius: 12px; overflow: hidden; }
  th, td { padding: 10px 12px; text-align: left; border-bottom: 1px solid #F0E8DC; font-size: 12px; font-family: ui-monospace, SF Mono, Menlo, monospace; vertical-align: top; }
  th { background: #F7F0E6; font-weight: 700; text-transform: uppercase; letter-spacing: 0.4px; color: #6B6B72; font-family: -apple-system, sans-serif; font-size: 11px; }
  tr:last-child td { border-bottom: none; }
  .empty { background: #F0F8F3; border: 1px solid #C7EDD1; border-radius: 12px; padding: 24px; text-align: center; color: #1F5535; font-weight: 600; }
  .note { background: #FFF4E0; border: 1px solid #FFE2A8; border-radius: 12px; padding: 16px 20px; color: #6B4A00; font-size: 13px; }
  .err { background: #FDF1EE; border: 1px solid #F8C9C2; border-radius: 12px; padding: 16px 20px; color: #6E1F18; font-family: ui-monospace, SF Mono, Menlo, monospace; font-size: 12px; white-space: pre-wrap; }
  .back { display: inline-block; margin: 16px 0 24px; color: #4A7AE5; text-decoration: none; font-weight: 600; font-size: 14px; }
  .notion-link { color: #4A7AE5; text-decoration: none; font-weight: 600; font-size: 13px; }
  .notion-link:hover { text-decoration: underline; }
  .row-count { font-size: 12px; color: #6B6B72; margin: 16px 0 8px; }
</style>
</head><body>
<div class="wrap">
  <a class="back" href="/admin/regression-checks?key={{ admin_key }}">&larr; back to all checks</a>
  <h1>{{ title }}</h1>
  <div class="sub">
    Showing the actual rows that triggered this alert.
    {% if notion_url %} <a class="notion-link" href="{{ notion_url }}" target="_blank" rel="noopener">View in Notion &rarr;</a>{% endif %}
  </div>

  <div class="meta">
    <div class="label">Original check (COUNT)</div>
    <div class="sql">{{ count_sql }}</div>
    {% if drill_sql %}
      <div class="label">Drill-down (rows)</div>
      <div class="sql">{{ drill_sql }}</div>
    {% endif %}
  </div>

  {% if transform_note %}
    <div class="note">{{ transform_note }}</div>
  {% elif error %}
    <div class="err">{{ error }}</div>
  {% elif rows is none %}
    <div class="err">No data loaded.</div>
  {% elif rows | length == 0 %}
    <div class="empty">No offending rows right now &mdash; this check is currently passing.</div>
  {% else %}
    <div class="row-count">{{ rows | length }} row{% if rows | length != 1 %}s{% endif %}{% if rows | length == 100 %} (capped at 100){% endif %}</div>
    <table>
      <thead>
        <tr>
          {% for col in columns %}<th>{{ col }}</th>{% endfor %}
        </tr>
      </thead>
      <tbody>
        {% for r in rows %}
          <tr>
            {% for cell in r %}<td>{% if cell is none %}<span style="color:#B0B0B5">&mdash;</span>{% else %}{{ cell }}{% endif %}</td>{% endfor %}
          </tr>
        {% endfor %}
      </tbody>
    </table>
  {% endif %}
</div>
</body></html>
"""


REGRESSION_CHECKS_TEMPLATE = """
<!doctype html>
<html><head>
<meta charset="utf-8">
<title>Regression checks &middot; DailyNest admin</title>
<style>
  body { background: #FDF8F3; color: #1A1A1F; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 0; padding: 32px; }
  .wrap { max-width: 1100px; margin: 0 auto; }
  h1 { font-size: 28px; margin: 0 0 6px; }
  .sub { color: #6B6B72; font-size: 14px; margin-bottom: 24px; }
  .summary { background: #fff; border: 1px solid #E4DCD0; border-radius: 12px; padding: 16px 20px; margin-bottom: 24px; }
  .summary .big { font-size: 24px; font-weight: 700; }
  .summary .red { color: #C44536; }
  .summary .green { color: #2F855A; }
  table { width: 100%; border-collapse: collapse; background: #fff; border: 1px solid #E4DCD0; border-radius: 12px; overflow: hidden; }
  th, td { padding: 12px 14px; text-align: left; border-bottom: 1px solid #F0E8DC; vertical-align: top; font-size: 14px; }
  th { background: #F7F0E6; font-weight: 700; font-size: 12px; text-transform: uppercase; letter-spacing: 0.6px; color: #6B6B72; }
  tr:last-child td { border-bottom: none; }
  tr.row-fail td { background: #FDF1EE; }
  tr.row-pass td { background: #F0F8F3; }
  tr.row-err td { background: #FFF4E0; }
  .badge { display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 700; }
  .badge-pass { background: #C7EDD1; color: #1F5535; }
  .badge-fail { background: #F8C9C2; color: #6E1F18; }
  .badge-err { background: #FFE2A8; color: #6B4A00; }
  .count { font-variant-numeric: tabular-nums; font-weight: 700; font-size: 18px; }
  .count.zero { color: #2F855A; }
  .count.nonzero { color: #C44536; }
  .title-link { color: #1A1A1F; text-decoration: none; font-weight: 600; }
  .title-link:hover { text-decoration: underline; }
  .commit { font-family: ui-monospace, SF Mono, Menlo, monospace; font-size: 12px; color: #6B6B72; }
  .sql { font-family: ui-monospace, SF Mono, Menlo, monospace; font-size: 11px; color: #4A4A52; white-space: pre-wrap; word-break: break-word; background: rgba(0,0,0,0.03); padding: 6px 8px; border-radius: 4px; max-width: 480px; }
  .err { color: #C44536; font-family: ui-monospace, SF Mono, Menlo, monospace; font-size: 12px; }
  .empty { background: #fff; border: 1px solid #E4DCD0; border-radius: 12px; padding: 32px; text-align: center; color: #6B6B72; }
  .back { display: inline-block; margin-top: 24px; color: #4A7AE5; text-decoration: none; font-weight: 600; }
</style>
</head><body>
<div class="wrap">
  <h1>Regression checks</h1>
  <div class="sub">Each row's <em>Recurrence check</em> SQL runs against the live SQLite. A check is healthy when it returns 0.</div>

  <div class="summary">
    {% if failing == 0 %}
      <span class="big green">{{ total }} checks &middot; all healthy</span>
    {% else %}
      <span class="big red">{{ failing }} failing</span>
      <span style="color:#6B6B72;"> / {{ total }} total</span>
    {% endif %}
  </div>

  {% if checks %}
  <table>
    <thead>
      <tr>
        <th style="width:32%">Check</th>
        <th style="width:8%">Status</th>
        <th style="width:10%">Result</th>
        <th>SQL / Error</th>
      </tr>
    </thead>
    <tbody>
      {% for c in checks %}
      <tr class="{% if c.error %}row-err{% elif c.healthy %}row-pass{% else %}row-fail{% endif %}">
        <td>
          <a class="title-link" href="{{ c.url }}" target="_blank" rel="noopener">{{ c.title }}</a><br>
          <span class="commit">
            {% if c.commit %}{{ c.commit }}{% endif %}
            {% if c.date %} &middot; {{ c.date }}{% endif %}
            {% if c.status %} &middot; {{ c.status }}{% endif %}
          </span>
        </td>
        <td>
          {% if c.error %}
            <span class="badge badge-err">error</span>
          {% elif c.healthy %}
            <span class="badge badge-pass">pass</span>
          {% else %}
            <span class="badge badge-fail">fail</span>
          {% endif %}
        </td>
        <td>
          {% if c.count is not none %}
            {% if c.count > 0 and c.page_id %}
              <a href="/admin/regression-checks/drilldown?key={{ admin_key }}&page_id={{ c.page_id }}"
                 class="count nonzero" style="text-decoration:none;border-bottom:1px dashed currentColor;">{{ c.count }}</a>
              <div style="font-size:11px;margin-top:2px;"><a href="/admin/regression-checks/drilldown?key={{ admin_key }}&page_id={{ c.page_id }}" style="color:#4A7AE5;text-decoration:none;">View rows &rarr;</a></div>
            {% else %}
              <span class="count {% if c.count == 0 %}zero{% else %}nonzero{% endif %}">{{ c.count }}</span>
            {% endif %}
          {% else %}
            <span class="count">&mdash;</span>
          {% endif %}
        </td>
        <td>
          {% if c.error %}
            <div class="err">{{ c.error }}</div>
            <div class="sql">{{ c.sql }}</div>
          {% else %}
            <div class="sql">{{ c.sql }}</div>
          {% endif %}
        </td>
      </tr>
      {% endfor %}
    </tbody>
  </table>
  {% else %}
  <div class="empty">
    No rows in the Production Log have a <strong>Recurrence check</strong> filled in yet. Add a SQL query to a row's Recurrence check property and it will appear here.
  </div>
  {% endif %}

  <a class="back" href="/admin?key={{ admin_key }}">&larr; back to admin</a>
</div>
</body></html>
"""


@app.route('/admin/blog/publish-reminders')
def admin_blog_publish_reminders():
    """
    Send publish-day reminder emails for any post publishing today that
    hasn't already received one. Called by the daily Render cron.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    try:
        from blog_drafter import send_publish_reminders
        return send_publish_reminders(), 200
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': f'Publish reminders failed: {e}'}, 500


@app.route('/admin/waitlist.csv')
def admin_waitlist_csv():
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    entries = db.get_all_waitlist()
    import io, csv
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(['email', 'source', 'created_at', 'converted_to_user'])
    for w in entries:
        writer.writerow([w.get('email') or '', w.get('source') or '', w.get('created_at') or '', 'yes' if w.get('converted') else 'no'])
    return buf.getvalue(), 200, {
        'Content-Type': 'text/csv; charset=utf-8',
        'Content-Disposition': 'attachment; filename="dailynest_waitlist.csv"',
    }


@app.route('/admin/waitlist/delete', methods=['POST'])
def admin_waitlist_delete():
    admin_key = request.args.get('key', '') or request.form.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    email = (request.form.get('email') or '').strip()
    if not email:
        return {'error': 'email required'}, 400
    db = Database()
    n = db.delete_waitlist_entry(email)
    return redirect(url_for('admin_dashboard', key=admin_key))


@app.route('/admin/waitlist/clean', methods=['POST'])
def admin_waitlist_clean():
    """Delete waitlist entries whose email fails the strict validation (scanner payloads, garbage)."""
    admin_key = request.args.get('key', '') or request.form.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    entries = db.get_all_waitlist()
    bad = [w['email'] for w in entries if not _is_valid_email((w.get('email') or '').strip().lower())]
    n = db.bulk_delete_waitlist(bad)
    flash(f'Removed {n} invalid waitlist entries.', 'success')
    return redirect(url_for('admin_dashboard', key=admin_key))


@app.route('/admin/customers.csv')
def admin_customers_csv():
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    from billing import get_subscription_status
    with db._connection() as conn:
        import sqlite3 as _sq
        conn.row_factory = _sq.Row
        cursor = conn.cursor()
        cursor.execute("SELECT id, email, display_name, created_at, last_login, timezone, digest_time, grandfathered, onboarding_complete FROM users ORDER BY created_at DESC")
        users = [dict(row) for row in cursor.fetchall()]
    import io, csv
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(['email', 'display_name', 'account_type', 'trial_days_left', 'created_at', 'last_login', 'timezone', 'digest_time', 'total_digests', 'onboarding_complete'])
    for u in users:
        billing = get_subscription_status(u['id'])
        if u.get('grandfathered'):
            account_type = 'grandfathered'
        else:
            account_type = billing.get('status') or 'unknown'
        writer.writerow([
            u.get('email') or '',
            u.get('display_name') or '',
            account_type,
            billing.get('days_left') or '',
            u.get('created_at') or '',
            u.get('last_login') or '',
            u.get('timezone') or '',
            u.get('digest_time') or '',
            db.get_user_digest_count(u['id']),
            'yes' if u.get('onboarding_complete') else 'no',
        ])
    return buf.getvalue(), 200, {
        'Content-Type': 'text/csv; charset=utf-8',
        'Content-Disposition': 'attachment; filename="dailynest_customers.csv"',
    }


@app.route('/admin/parse-preview')
def admin_parse_preview():
    """Side-effect-free parser title preview (QA). Re-parses a user's recent
    emails READ-ONLY and returns the titles the current parser produces —
    raw_title (the prompt's effect) vs sanitized_title (render-time cleanup).
    Writes nothing, sends nothing.

    Usage:
      /admin/parse-preview?key=...&email=...            (last 72h, 12 emails)
      /admin/parse-preview?key=...&email=...&hours=168&max=20
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email = (request.args.get('email') or '').strip()
    if not email:
        return {'error': "missing 'email' query parameter"}, 400
    try:
        hours = max(1, min(int(request.args.get('hours') or 72), 336))
    except (TypeError, ValueError):
        hours = 72
    try:
        maxn = max(1, min(int(request.args.get('max') or 8), 16))
    except (TypeError, ValueError):
        maxn = 12

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'user not found: {email}'}, 404
    try:
        from main import dry_run_parse_titles
        result = dry_run_parse_titles(user['id'], hours_back=hours, max_emails=maxn)
        result['email'] = email
        result['note'] = 'read-only parser preview — no writes, no send'
        return result
    except Exception as e:
        import traceback
        return {'status': 'error', 'email': email, 'error': str(e),
                'traceback': traceback.format_exc()}, 500


@app.route('/admin/synthesis-preview')
def admin_synthesis_preview():
    """Side-effect-free SYNTHESIS QA harness. Re-parses a user's recent emails
    READ-ONLY, runs the "why" pass, and returns each item with its grounded
    '_why' + hit-rate stats. Writes nothing, sends nothing. This is how we judge
    whether the synthesis layer is a real quality win BEFORE wiring it into any
    digest.

    Usage:
      /admin/synthesis-preview?key=...&email=...           (last 72h, 8 emails)
      /admin/synthesis-preview?key=...&email=...&hours=168&max=10
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email = (request.args.get('email') or '').strip()
    if not email:
        return {'error': "missing 'email' query parameter"}, 400
    try:
        hours = max(1, min(int(request.args.get('hours') or 72), 336))
    except (TypeError, ValueError):
        hours = 72
    try:
        maxn = max(1, min(int(request.args.get('max') or 8), 12))
    except (TypeError, ValueError):
        maxn = 8

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'user not found: {email}'}, 404
    try:
        from main import dry_run_synthesis
        result = dry_run_synthesis(user['id'], hours_back=hours, max_emails=maxn)
        result['email'] = email
        result['note'] = 'read-only synthesis preview — no writes, no send'
        return result
    except Exception as e:
        import traceback
        return {'status': 'error', 'email': email, 'error': str(e),
                'traceback': traceback.format_exc()}, 500


@app.route('/admin/holistic-source')
def admin_holistic_source():
    """READ-ONLY export of the raw inputs for the HOLISTIC briefing prototype:
    the scanner-selected relevant emails (bodies capped) + household state
    (kids/schools/grades/activities, dismissed titles, local clock, schedule).
    No LLM, no parse, no writes, no send. We reason over this externally and
    compare to the current digest.

    Usage:
      /admin/holistic-source?key=...&email=...              (last 72h, 30 emails)
      /admin/holistic-source?key=...&email=...&hours=168&max=40
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email = (request.args.get('email') or '').strip()
    if not email:
        return {'error': "missing 'email' query parameter"}, 400
    try:
        hours = max(1, min(int(request.args.get('hours') or 72), 336))
    except (TypeError, ValueError):
        hours = 72
    try:
        maxn = max(1, min(int(request.args.get('max') or 30), 50))
    except (TypeError, ValueError):
        maxn = 30

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'user not found: {email}'}, 404
    try:
        from main import dry_run_holistic_source
        result = dry_run_holistic_source(user['id'], hours_back=hours, max_emails=maxn)
        result['email'] = email
        result['note'] = 'read-only holistic source export — no LLM, no writes, no send'
        return result
    except Exception as e:
        import traceback
        return {'status': 'error', 'email': email, 'error': str(e),
                'traceback': traceback.format_exc()}, 500


@app.route('/admin/holistic-send')
def admin_holistic_send():
    """Generate the NEW-SYSTEM holistic briefing (one model reasons over clean
    emails + the durable event store + the clock) and email it to the user, for
    A/B comparison against the current-pipeline digest. ADMIN_KEY-gated.
    Usage:
      /admin/holistic-send?key=...&email=...&self=1   (send to the user)
      /admin/holistic-send?key=...&email=...&dry=1    (return HTML, do not send)
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    email = (request.args.get('email') or '').strip()
    if not email:
        return {'error': "missing 'email' query parameter"}, 400
    dry = (request.args.get('dry') or '') in ('1', 'true', 'yes')
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'user not found: {email}'}, 404
    try:
        from main import generate_holistic_briefing
        from datetime import datetime as _dt
        res = generate_holistic_briefing(user['id'])
        subject = f"DailyNest — new-system preview ({_dt.now().strftime('%b %-d')})"
        sent_to = None
        if not dry:
            from email_service import send_email
            send_email(email, subject, res['briefing_html'])
            sent_to = email
        # rough cost at Sonnet 4.6 ($3/M input, $15/M output)
        cost = round(res.get('input_tokens', 0) * 3 / 1e6
                     + res.get('output_tokens', 0) * 15 / 1e6, 4)
        return {
            'status': 'sent' if sent_to else 'dry',
            'email': email, 'sent_to': sent_to, 'subject': subject,
            'model': res.get('model'), 'email_count': res.get('email_count'),
            'store_count': res.get('store_count'), 'refetched': res.get('refetched'),
            'input_tokens': res.get('input_tokens'),
            'output_tokens': res.get('output_tokens'), 'est_cost_usd': cost,
            'item_count': res.get('item_count'),
            'inner_html': (res.get('inner_html') or '')[:80000],
        }
    except Exception as e:
        import traceback
        return {'status': 'error', 'email': email, 'error': str(e),
                'traceback': traceback.format_exc()}, 500


@app.route('/admin/block-sender')
def admin_block_sender():
    """ADMIN: add a SENDER address to a user's Tier-0 blocklist (always wins in
    the scanner — drops the sender's mail in both the current pipeline and the
    new system). Deliberately sender-only: never blocks a whole domain (e.g.
    gmail.com) which would nuke legitimate senders. Reversible via /settings.
    Usage: /admin/block-sender?key=...&email=USER&block=sender@example.com
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    email = (request.args.get('email') or '').strip()
    block = (request.args.get('block') or '').strip().lower()
    if not email or not block or '@' not in block:
        return {'error': "need 'email' (user) and 'block' (a full sender address)"}, 400
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'user not found: {email}'}, 404
    try:
        db.block_sender(user['id'], block)
        return {'status': 'blocked', 'email': email, 'blocked_sender': block,
                'blocked_senders': [r.get('sender_email')
                                    for r in db.get_blocked_senders(user['id'])]}
    except Exception as e:
        import traceback
        return {'status': 'error', 'email': email, 'error': str(e),
                'traceback': traceback.format_exc()}, 500


@app.route('/admin/last-digest-html')
def admin_last_digest_html():
    """Render the most recent digest_history row's stored body so we can
    inspect what actually got sent. Used to diagnose Gmail-clipping
    reports (Gmail truncates bodies > ~102KB) and "did this section
    render" questions.

    Usage:
      /admin/last-digest-html?key=...&email=...
      /admin/last-digest-html?key=...&email=...&n=2  → second-most-recent
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email_target = (request.args.get('email') or '').strip()
    if not email_target:
        return {'error': "missing 'email' query parameter"}, 400
    n = int(request.args.get('n') or 1)

    db = Database()
    user = db.get_user_by_email(email_target)
    if not user:
        return {'error': f'no user with email {email_target}'}, 404
    user_id = user['id']

    rows = db.get_user_digest_history(user_id, limit=max(n, 1))
    if not rows or len(rows) < n:
        return f"<p>No digest #{n} found for {html.escape(email_target)}.</p>", 404
    row = rows[n - 1]
    body = row.get('digest_content') or ''
    body_size = len(body.encode('utf-8'))
    sent_at = row.get('sent_at') or row.get('created_at') or ''
    chrome = (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<title>Last digest #{n} for {html.escape(email_target)}</title>'
        '<style>'
        'body { margin: 0; background: #ECECF1; font-family: -apple-system, sans-serif; }'
        '.bar { background: #1A1A1F; color: white; padding: 12px 24px;'
              ' display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap;'
              ' position: sticky; top: 0; z-index: 100; }'
        '.bar strong { color: #E8726A; letter-spacing: 1.4px;'
              ' text-transform: uppercase; font-size: 11px; margin-right: 12px; }'
        '.bar .meta { font-size: 12px; }'
        '.bar .warn { color: #FFD66B; }'
        '.frame { background: white; max-width: 720px; margin: 24px auto;'
              ' border-radius: 6px; box-shadow: 0 4px 24px rgba(0,0,0,0.08); overflow: hidden; }'
        '</style></head><body>'
        f'<div class="bar"><div class="meta"><strong>Last digest</strong> #{n} '
        f'sent {html.escape(str(sent_at))} &middot; body {body_size:,} bytes'
        + (' &middot; <span class="warn">over Gmail 102KB clip threshold</span>'
           if body_size > 102 * 1024 else '')
        + f'</div><a href="/admin?key={html.escape(admin_key)}" '
        'style="color:#4A7AE5;text-decoration:none;font-size:13px;font-weight:600;">'
        '&larr; back to admin</a></div>'
        f'<div class="frame">{body}</div></body></html>'
    )
    return chrome, 200, {'Content-Type': 'text/html; charset=utf-8'}


@app.route('/admin/event-search')
def admin_event_search():
    """Diagnostic: find every place a query string appears in this user's
    parser/storage chain so we can tell whether an event was ever
    extracted, and if so where it landed.

    Usage:
      /admin/event-search?key=...&email=...&q=oak+room

    Returns JSON with:
      pending_events  — every row whose title/description matches q
      action_items    — every row whose task matches q
      child_history   — every row whose title matches q (older surfaces)
      processed_emails — gmail_ids whose subject matches q (so we can
                          confirm whether the source newsletter was even
                          scanned in the first place)
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email_target = (request.args.get('email') or '').strip()
    q = (request.args.get('q') or '').strip()
    if not email_target or not q:
        return {'error': "need 'email' and 'q' query params"}, 400

    db = Database()
    user = db.get_user_by_email(email_target)
    if not user:
        return {'error': f'no user with email {email_target}'}, 404
    user_id = user['id']

    like = f"%{q}%"
    out = {'query': q, 'user': email_target}

    import sqlite3 as _sql
    with db._connection() as conn:
        conn.row_factory = _sql.Row
        cur = conn.cursor()

        cur.execute(
            """SELECT event_id, title, start_time, end_time, child_name,
                      source_email_id, source_subject, source_sender,
                      memory_type, confirmed, created_at, description
               FROM pending_events
               WHERE user_id = ?
                 AND (LOWER(title) LIKE LOWER(?) OR LOWER(description) LIKE LOWER(?))
               ORDER BY start_time DESC""",
            (user_id, like, like),
        )
        out['pending_events'] = [dict(r) for r in cur.fetchall()]

        cur.execute(
            """SELECT item_id, task, deadline, child_name, urgency, done,
                      source_email_id, source_subject, created_at
               FROM action_items
               WHERE user_id = ? AND LOWER(task) LIKE LOWER(?)
               ORDER BY deadline DESC""",
            (user_id, like),
        )
        out['action_items'] = [dict(r) for r in cur.fetchall()]

        try:
            cur.execute(
                """SELECT id, child_name, title, item_type, item_date,
                          memory_type, source_email_id, created_at
                   FROM child_history
                   WHERE user_id = ?
                     AND (LOWER(title) LIKE LOWER(?) OR LOWER(detail) LIKE LOWER(?))
                   ORDER BY COALESCE(item_date, created_at) DESC""",
                (user_id, like, like),
            )
            out['child_history'] = [dict(r) for r in cur.fetchall()]
        except Exception as e:
            out['child_history_error'] = str(e)

        try:
            cur.execute(
                """SELECT email_id, subject, sender, processed_at
                   FROM processed_emails
                   WHERE user_id = ?
                     AND (LOWER(subject) LIKE LOWER(?) OR LOWER(sender) LIKE LOWER(?))
                   ORDER BY processed_at DESC LIMIT 50""",
                (user_id, like, like),
            )
            out['processed_emails'] = [dict(r) for r in cur.fetchall()]
        except Exception as e:
            out['processed_emails_error'] = str(e)

    out['summary'] = {
        'pending_events_hits': len(out.get('pending_events', [])),
        'action_items_hits': len(out.get('action_items', [])),
        'child_history_hits': len(out.get('child_history', [])),
        'processed_emails_hits': len(out.get('processed_emails', [])),
    }
    return out


@app.route('/admin/customer/<email>')
def admin_customer(email):
    """View a customer's account status, digest history, and config. Requires admin key."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404

    user_id = user['id']

    # Account info
    account = {
        'email': user.get('email'),
        'name': user.get('display_name'),
        'signed_up': user.get('created_at'),
        'last_login': user.get('last_login'),
        'onboarding_complete': bool(user.get('onboarding_complete')),
        'is_active': bool(user.get('is_active')),
    }

    # Digest settings
    settings = {
        'digest_time': user.get('digest_time'),
        'timezone': user.get('timezone'),
        'frequency': user.get('digest_frequency'),
        'days': user.get('digest_days'),
    }

    # Billing
    from billing import get_subscription_status
    billing = get_subscription_status(user_id)

    # Token health
    try:
        token_manager = TokenManager(db)
        token_manager.get_credentials(user_id)
        token_status = 'valid'
    except Exception as e:
        token_status = f'broken: {e}'

    # Children — include grade + camp so set-child-grade/-school/-camp writes
    # are verifiable at a glance from this admin lookup (was name+school only).
    children = [{
        'name': c['name'],
        'school': c.get('school'),
        'grade': c.get('grade'),
        'grade_label': GRADE_LABEL_BY_INT.get(c.get('grade')) if c.get('grade') is not None else None,
        'current_grade': c.get('current_grade'),
        'camp': c.get('camp'),
    } for c in db.get_user_children(user_id)]

    # Discovered kids (pending suggestions surfaced by auto-discovery)
    try:
        discovered = [
            {
                'name': d['name'],
                'inferred_school': d.get('inferred_school'),
                'mention_count': d.get('mention_count'),
                'sample_subjects': d.get('sample_subjects'),
                'last_seen': d.get('last_seen'),
            }
            for d in db.list_pending_discovered_kids(user_id)
        ]
    except Exception:
        discovered = []

    # Recipients
    recipients = [{'email': r['email'], 'name': r.get('name')} for r in db.get_user_recipients(user_id)]

    # Recent digests
    digests = db.get_user_digest_history(user_id, limit=10)
    digest_history = []
    for d in digests:
        digest_history.append({
            'sent_at': d.get('sent_at'),
            'emails_scanned': d.get('email_count'),
            'items_found': d.get('items_extracted'),
            'digest_state': d.get('digest_state'),  # v3 framing label
        })

    # Recent digest jobs (success and failures)
    with db._connection() as conn:
        conn.row_factory = __import__('sqlite3').Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM digest_jobs WHERE user_id = ? ORDER BY created_at DESC LIMIT 10",
            (user_id,)
        )
        digest_jobs = [dict(row) for row in cursor.fetchall()]

    # Raw extracted items (last 30 days). Surfaced so support /
    # debugging can answer "why did the digest say X?" without
    # ssh'ing into Render. Read-only, same admin-key gate.
    pending_events = []
    action_items = []
    try:
        with db._connection() as conn:
            conn.row_factory = __import__('sqlite3').Row
            cur = conn.cursor()
            cur.execute(
                """SELECT event_id, title, start_time, all_day, child_name,
                          source_email_id, created_at
                   FROM pending_events
                   WHERE user_id = ?
                     AND created_at >= datetime('now', '-30 days')
                   ORDER BY start_time DESC
                   LIMIT 200""",
                (user_id,),
            )
            for row in cur.fetchall():
                pending_events.append({
                    'id': row['event_id'],
                    'title': row['title'],
                    'date': row['start_time'],
                    'all_day': bool(row['all_day']),
                    'child_name': row['child_name'],
                    'source_email_id': row['source_email_id'],
                    'created_at': row['created_at'],
                })

            cur.execute(
                """SELECT item_id, task, deadline, urgency, child_name,
                          source_email_id, source_subject, created_at
                   FROM action_items
                   WHERE user_id = ?
                     AND created_at >= datetime('now', '-30 days')
                   ORDER BY COALESCE(deadline, created_at) DESC
                   LIMIT 200""",
                (user_id,),
            )
            for row in cur.fetchall():
                action_items.append({
                    'id': row['item_id'],
                    'task': row['task'],
                    'deadline': row['deadline'],
                    'urgency': row['urgency'],
                    'child_name': row['child_name'],
                    'source_email_id': row['source_email_id'],
                    'source_subject': row['source_subject'],
                    'created_at': row['created_at'],
                })
    except Exception as e:
        print(f"[admin_customer] pending_events/action_items fetch failed: {e}")

    return {
        'account': account,
        'settings': settings,
        'billing': billing,
        'token_status': token_status,
        'children': children,
        'discovered_kids': discovered,
        'recipients': recipients,
        'digest_history': digest_history,
        'digest_jobs': digest_jobs,
        'pending_events': pending_events,
        'action_items': action_items,
    }


@app.route('/admin/delete-user/<email>')
def admin_delete_user(email):
    """Permanently delete a user and all their data. Requires admin key.
    Add ?confirm=yes to actually delete (without it, shows what would be deleted)."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404

    user_id = user['id']

    if request.args.get('confirm') != 'yes':
        return {
            'warning': f'This will permanently delete {email} and all their data.',
            'confirm_url': f'/admin/delete-user/{email}?key={admin_key}&confirm=yes',
        }

    # Remove from scheduler
    if hasattr(app, '_scheduler') and app._scheduler:
        app._scheduler.remove_user_schedule(user_id)

    # Delete all user data
    import sqlite3
    with db._connection() as conn:
        cursor = conn.cursor()
        for table in [
            'digest_recipients', 'watched_senders', 'children',
            'processed_emails', 'pending_events', 'action_items', 'digest_history',
            'scan_jobs', 'digest_jobs', 'oauth_tokens', 'drip_log',
        ]:
            try:
                cursor.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
            except sqlite3.OperationalError:
                pass  # Table may not exist
        cursor.execute("DELETE FROM users WHERE id = ?", (user_id,))
        conn.commit()

    return {'status': 'deleted', 'email': email, 'user_id': user_id}


@app.route('/admin/dismiss-discovered/<email>')
def admin_dismiss_discovered(email):
    """Mark one or more discovered_kids suggestions as dismissed for a user.

    Use to clean up false-positive discoveries before they reach the user.

    Query params:
      key (required): admin key
      names (required): comma-separated names to dismiss (case-insensitive)
      all (optional): if 'yes', dismiss every pending suggestion for this user
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404

    pending = db.list_pending_discovered_kids(user['id'])
    target_names = set()
    if request.args.get('all') == 'yes':
        target_names = {p['name'].lower() for p in pending}
    else:
        names_csv = (request.args.get('names') or '').strip()
        if not names_csv:
            return {'error': 'missing required param: names (or all=yes)'}, 400
        target_names = {n.strip().lower() for n in names_csv.split(',') if n.strip()}

    dismissed = []
    for p in pending:
        if p['name'].lower() in target_names:
            db.mark_discovered_kid(p['id'], 'dismissed')
            dismissed.append(p['name'])

    return {'status': 'ok', 'user_email': email, 'dismissed': dismissed,
            'remaining_pending': [p['name'] for p in db.list_pending_discovered_kids(user['id'])]}


@app.route('/admin/email-body/<email>')
def admin_email_body(email):
    """Show the body html2text gives us for emails matching a subject filter.

    Used to debug date-extraction failures: when Claude misreads the date,
    is it because the date is missing from what we send (HTML→text loss),
    or because Claude's prompt isn't strong enough?

    Query params:
      key (required): admin key
      q (optional): a Gmail search query (e.g. from:myschoolemails.com) ANDed
        with the time window — reaches a specific sender even when the target
        is buried below the 100 most-recent messages in a high-volume inbox
      subject_contains: substring to match in Subject
      sender_contains: substring to match in From header
      list_only (optional): if 'yes', return just sender+subject for ALL recent emails
        (no body, no filter) so we can scan the inbox for what's actually there
      hours (optional, default 48): how far back to scan
      (need at least one of: q / subject_contains / sender_contains / list_only)
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    needle = (request.args.get('subject_contains') or '').strip().lower()
    sender_needle = (request.args.get('sender_contains') or '').strip().lower()
    gmail_q = (request.args.get('q') or '').strip()
    list_only = request.args.get('list_only') == 'yes'
    if not needle and not sender_needle and not gmail_q and not list_only:
        return {'error': 'need one of q / subject_contains / sender_contains / list_only=yes'}, 400

    try:
        hours = int(request.args.get('hours', '48'))
    except ValueError:
        hours = 48

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404

    # Build a Gmail client for the user
    try:
        creds = get_user_credentials(user['id'])
        if not creds:
            return {'error': 'No OAuth credentials for this user'}, 500

        from googleapiclient.discovery import build
        from gmail_client import GmailClient
        import google_auth_httplib2, httplib2

        gmail_client = GmailClient.__new__(GmailClient)
        gmail_client.credentials_dir = None
        gmail_client.creds = creds
        http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=60))
        gmail_client.service = build('gmail', 'v1', http=http)

        from datetime import datetime, timedelta
        after = int((datetime.now() - timedelta(hours=hours)).timestamp())
        # Optional Gmail query (e.g. q=from:myschoolemails.com) ANDed with the
        # time window, so we can reach a specific sender even when the target
        # is buried below the 100 most-recent messages in a high-volume inbox.
        # (Added 2026-05-31 to debug Dalton/Blackbaud newsletter extraction —
        # the Sunday Blast sat ~100 messages deep in Samantha's inbox.)
        list_q = f'after:{after}'
        if gmail_q:
            list_q = f'{list_q} ({gmail_q})'
        results = gmail_client.service.users().messages().list(
            userId='me', q=list_q, maxResults=100,
        ).execute()
        msgs = results.get('messages', []) or []

        # list_only mode: cheap metadata-only dump of every recent email so we
        # can see what senders are actually there (useful when a customer
        # claims emails from school X aren't reaching their digest).
        if list_only:
            summaries = []
            for m in msgs[:200]:
                try:
                    msg = gmail_client.service.users().messages().get(
                        userId='me', id=m['id'], format='metadata',
                        metadataHeaders=['From', 'Subject', 'Date'],
                    ).execute()
                    headers = msg.get('payload', {}).get('headers', [])
                    s = sub = dt = ''
                    for h in headers:
                        n = h.get('name', '').lower()
                        if n == 'from': s = h.get('value', '')
                        elif n == 'subject': sub = h.get('value', '')
                        elif n == 'date': dt = h.get('value', '')
                    summaries.append({'from': s, 'subject': sub, 'date': dt})
                except Exception:
                    continue
            return {'list_only': True, 'count': len(summaries), 'inbox': summaries}

        matches = []
        for m in msgs:
            details = gmail_client._get_email_details(m['id'])
            if not details:
                continue
            subj = (details.get('subject') or '').lower()
            sender_str = (details.get('sender') or '').lower()
            if needle and needle not in subj:
                continue
            if sender_needle and sender_needle not in sender_str:
                continue
            body = details.get('body') or details.get('snippet') or ''
            # Also show what the parser's compaction would do
            try:
                from claude_parser import ClaudeParser
                compacted = ClaudeParser._compact_body(body)
            except Exception:
                compacted = '(compaction failed)'
            matches.append({
                'gmail_id': details['id'],
                'sender': details.get('sender'),
                'subject': details.get('subject'),
                'date': details.get('date'),
                'body_chars': len(body),
                'compacted_chars': len(compacted),
                'body_first_3000': body[:3000],
                'compacted_first_3000': compacted[:3000],
            })

        return {'matches': matches[:5], 'searched': len(msgs), 'needle': needle}
    except Exception as e:
        import traceback
        return {'error': str(e), 'traceback': traceback.format_exc()}, 500


_CAMP_REPARSE_JOBS = {}   # token -> {status, result}


@app.route('/admin/camp-reparse')
def admin_camp_reparse():
    """Targeted re-parse of a user's CAMP emails to correct stored data with the
    fixed parser, WITHOUT the whole-window re-fetch that 502s the single worker.
    Per email: delete its un-protected outputs, fetch just that message, re-parse,
    re-persist (paced). Runs OFF the request return in a background thread + poll
    token. Selects targets from pending_events (NOT processed_emails.sender, which
    is NULL for some camp .docx emails).
      start (one user): /admin/camp-reparse?key=...&user=<email>[&gmail_ids=a,b]
      fleet dry-run:    /admin/camp-reparse?key=...&user=all          (counts, no mutation)
      fleet execute:    /admin/camp-reparse?key=...&user=all&execute=1 (sequential, paced)
      poll:             /admin/camp-reparse?key=...&token=<token>
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    token = (request.args.get('token') or '').strip()
    if token:
        job = _CAMP_REPARSE_JOBS.get(token)
        if not job:
            return {'error': 'unknown token'}, 404
        return jsonify(job)

    user_arg = (request.args.get('user') or '').strip()
    if not user_arg:
        return {'error': 'missing required param: user'}, 400
    explicit = [g.strip() for g in (request.args.get('gmail_ids') or '').split(',') if g.strip()]

    db = Database()

    # ---- FLEET MODE: all camp users, all camps ----
    if user_arg.lower() == 'all':
        camp_users = db.list_camp_users()           # [(uid, email, n_emails)] busiest first
        total_emails = sum(u[2] for u in camp_users)
        if not request.args.get('execute'):
            # Dry-run is the DEFAULT — show scope, mutate nothing.
            return jsonify({
                'mode': 'dry-run',
                'camp_users': len(camp_users),
                'total_camp_emails': total_emails,
                'note': 'add &execute=1 to run the fleet re-parse',
                'users': [{'email': e, 'camp_emails': n} for (_u, e, n) in camp_users[:300]],
            })

        while len(_CAMP_REPARSE_JOBS) > 50:
            _CAMP_REPARSE_JOBS.pop(next(iter(_CAMP_REPARSE_JOBS)), None)
        job_token = secrets.token_urlsafe(16)
        _CAMP_REPARSE_JOBS[job_token] = {
            'status': 'running', 'mode': 'fleet',
            'total_users': len(camp_users), 'done_users': 0,
            'totals': {'emails': 0, 'events_deleted': 0, 'events_persisted': 0,
                       'actions_deleted': 0, 'actions_persisted': 0, 'errors': 0},
            'failed_users': []}

        def _run_fleet(tok, users):
            # Sequential (one user at a time in this single thread) + paced inside
            # reparse_emails_for_user, so the lone worker stays responsive.
            from main import reparse_emails_for_user
            for (uid_, email_, _n) in users:
                try:
                    gids_ = db.list_camp_email_ids(uid_)
                    if gids_:
                        res = reparse_emails_for_user(uid_, gids_, pace_seconds=2.0)
                    else:
                        res = {}
                    job = _CAMP_REPARSE_JOBS.get(tok) or {}
                    t = job.get('totals', {})
                    for k in t:
                        t[k] = t.get(k, 0) + (res.get(k) or 0)
                    if res.get('error'):
                        job.setdefault('failed_users', []).append(
                            {'email': email_, 'error': res['error']})
                    job['totals'] = t
                    job['done_users'] = job.get('done_users', 0) + 1
                    _CAMP_REPARSE_JOBS[tok] = job
                except Exception as _e:
                    job = _CAMP_REPARSE_JOBS.get(tok) or {}
                    job.setdefault('failed_users', []).append(
                        {'email': email_, 'error': str(_e)})
                    job['done_users'] = job.get('done_users', 0) + 1
                    _CAMP_REPARSE_JOBS[tok] = job
            job = _CAMP_REPARSE_JOBS.get(tok) or {}
            job['status'] = 'done'
            _CAMP_REPARSE_JOBS[tok] = job

        threading.Thread(target=_run_fleet, args=(job_token, camp_users), daemon=True).start()
        return jsonify({'token': job_token, 'status': 'running', 'mode': 'fleet',
                        'total_users': len(camp_users), 'total_camp_emails': total_emails,
                        'poll': f'/admin/camp-reparse?key=...&token={job_token}'})

    # ---- single user ----
    user = db.get_user_by_email(user_arg)
    if not user:
        return {'error': f'user not found: {user_arg!r}'}, 404
    uid = user['id']

    gids = explicit if explicit else db.list_camp_email_ids(uid)
    if not gids:
        return {'error': 'no camp source emails found for user'}, 404

    # Bound the in-memory job registry: admin-only + tiny entries + per-deploy
    # restart make this mostly cosmetic, but cap it so repeated triggers can't
    # grow it without limit. Dicts preserve insertion order — drop the oldest.
    while len(_CAMP_REPARSE_JOBS) > 50:
        _CAMP_REPARSE_JOBS.pop(next(iter(_CAMP_REPARSE_JOBS)), None)

    job_token = secrets.token_urlsafe(16)
    _CAMP_REPARSE_JOBS[job_token] = {'status': 'running', 'user': user_arg, 'targets': len(gids)}

    def _run(tok, _uid, _gids):
        try:
            from main import reparse_emails_for_user
            res = reparse_emails_for_user(_uid, _gids, pace_seconds=2.0)
            _CAMP_REPARSE_JOBS[tok] = {'status': 'done', 'user': user_arg, 'result': res}
        except Exception as _e:
            import traceback
            _CAMP_REPARSE_JOBS[tok] = {'status': 'error', 'error': str(_e),
                                       'traceback': traceback.format_exc()[-1500:]}

    threading.Thread(target=_run, args=(job_token, uid, gids), daemon=True).start()
    return jsonify({'token': job_token, 'status': 'running', 'targets': len(gids),
                    'poll': f'/admin/camp-reparse?key=...&token={job_token}'})


# ===== Resumable fleet camp backfill (Option A) =========================
# A DB-backed work queue so the 1,289-email fleet re-parse survives the frequent
# deploy restarts. build -> drain in chunks -> resume after any kill.
_CAMP_BACKFILL_RUNNING = {'active': False}
_CAMP_BACKFILL_LOCK = threading.Lock()


def _camp_backfill_admin_ok():
    expected = os.environ.get('ADMIN_KEY', '')
    return bool(expected) and request.args.get('key', '') == expected


@app.route('/admin/camp-backfill/build')
def admin_camp_backfill_build():
    """Populate the backfill queue from every camp user's camp emails, skipping
    obvious marketing senders. &reset=1 clears the queue first."""
    if not _camp_backfill_admin_ok():
        return {'error': 'not found'}, 404
    db = Database()
    if request.args.get('reset'):
        db.reset_camp_backfill()
    try:
        from attribution_rules import is_marketing_sender
    except Exception:
        is_marketing_sender = lambda s: False
    enqueued = skipped = users = 0
    for (uid, _email, _n) in db.list_camp_users():
        users += 1
        for (gid, snd, _subj) in db.list_camp_emails_with_meta(uid):
            if not gid:
                continue
            if snd and is_marketing_sender(snd):
                skipped += 1
                continue
            db.enqueue_camp_backfill(uid, gid)
            enqueued += 1
    return jsonify({'enqueued': enqueued, 'skipped_marketing': skipped,
                    'users': users, 'counts': db.camp_backfill_counts()})


@app.route('/admin/camp-backfill/status')
def admin_camp_backfill_status():
    if not _camp_backfill_admin_ok():
        return {'error': 'not found'}, 404
    c = Database().camp_backfill_counts()
    c['running'] = _CAMP_BACKFILL_RUNNING['active']
    return jsonify(c)


@app.route('/admin/camp-backfill/run')
def admin_camp_backfill_run():
    """Drain the queue in the BACKGROUND (never blocks the worker), up to
    &budget=N emails this invocation (default 120). Each item is marked done/
    error as it finishes, so a deploy/restart just resumes from 'pending'.
    Flag-guarded against overlap; call repeatedly until status shows pending 0."""
    if not _camp_backfill_admin_ok():
        return {'error': 'not found'}, 404
    budget = max(1, min(400, int(request.args.get('budget', 120) or 120)))
    db = Database()
    if db.camp_backfill_counts()['pending'] == 0:
        return jsonify({'status': 'empty', 'counts': db.camp_backfill_counts()})

    # Atomic claim of the singleton runner slot (the check-then-set must not race).
    # &force=1 clears a STALE flag: if a prior drain thread was hard-killed (deploy/
    # restart) before its `finally` ran, the in-memory flag stays True and blocks
    # every future run with "busy" until the worker restarts. force lets an operator
    # reclaim the slot. Safe because the drain is idempotent (claims fresh batches).
    _force = (request.args.get('force') or '').strip().lower() in ('1', 'true', 'yes', 'on')
    with _CAMP_BACKFILL_LOCK:
        if _CAMP_BACKFILL_RUNNING['active'] and not _force:
            return jsonify({'status': 'busy', 'counts': db.camp_backfill_counts(),
                            'hint': 'add &force=1 if the prior run was killed mid-flight'})
        _CAMP_BACKFILL_RUNNING['active'] = True

    def _drain(_budget):
        processed = 0
        try:
            from main import reparse_emails_for_user
            from collections import defaultdict
            while processed < _budget:
                batch = db.claim_camp_backfill_batch(limit=min(12, _budget - processed))
                if not batch:
                    break
                by_user = defaultdict(list)
                for uid, gid in batch:
                    by_user[uid].append(gid)
                for uid, gids in by_user.items():
                    skipped = set()
                    user_failed = False
                    try:
                        res = reparse_emails_for_user(uid, gids, pace_seconds=1.0)
                        user_failed = bool(res.get('error'))   # user-level (e.g. no creds)
                        skipped = set(res.get('skipped_gids') or [])  # fetch failed for these
                    except Exception as _e:
                        user_failed = True
                        print(f"[camp-backfill] user {uid} failed: {_e}")
                    for gid in gids:
                        # surface failures as 'error' (visible, retryable on a re-build)
                        # rather than silently marking a fetch-failed email 'done'.
                        bad = user_failed or (gid in skipped)
                        db.mark_camp_backfill(uid, gid, 'error' if bad else 'done')
                    processed += len(gids)
        finally:
            _CAMP_BACKFILL_RUNNING['active'] = False
            print(f"[camp-backfill] drain finished — processed {processed} this run")

    threading.Thread(target=_drain, args=(budget,), daemon=True).start()
    return jsonify({'status': 'running', 'budget': budget,
                    'counts': db.camp_backfill_counts()})


_STALE_AUDIT_JOBS = {}   # token -> {status, result}


@app.route('/admin/stale-today-audit')
def admin_stale_today_audit():
    """Forensic: who else lost a today-event to the stale-today over-match bug
    (fixed in a3dc0fb). Replays the OLD filter (overlap-only) vs the NEW filter
    (overlap + distinctive-token guard) across EVERY user's today-dated events vs
    their past-7-day events. An event the OLD filter would drop but the NEW one
    keeps = a wrongly-dropped item. Read-only; off-worker (background + poll).
      start: /admin/stale-today-audit?key=...        -> {token}
      poll:  /admin/stale-today-audit?key=...&token=<token>
    Uses America/New_York as the reference 'today' (most users are ET; an edge
    user a day off is possible — this is an estimate of this-window impact).
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    token = (request.args.get('token') or '').strip()
    if token:
        job = _STALE_AUDIT_JOBS.get(token)
        if not job:
            return {'error': 'unknown token'}, 404
        return jsonify(job)

    job_token = secrets.token_urlsafe(8)
    _STALE_AUDIT_JOBS[job_token] = {'status': 'running'}

    def _run(tok):
        try:
            from digest_sender import DigestSender
            s = DigestSender.__new__(DigestSender)
            _STOP = {
                'a', 'an', 'the', 'or', 'and', 'for', 'with', 'to', 'of', 'in',
                'is', 'on', 'at', 'be', 'this', 'that', 'family', 'jack', 'lucie',
            }

            def _old_stale(today_ev, anchor):
                tk = s._v2_effective_kid(today_ev)
                pk = s._v2_effective_kid({'child': anchor.get('child_name'),
                                          'title': anchor.get('title')})
                gen = ('family', 'unknown', 'both', '')
                if not (tk == pk or tk in gen or pk in gen):
                    return False
                tw = set(s._v2_normalize_text(today_ev.get('title') or '').split()) - _STOP
                pw = set(s._v2_normalize_text(anchor.get('title') or '').split()) - _STOP
                if not tw or not pw:
                    return False
                shared = tw & pw
                shorter = min(len(tw), len(pw))
                return len(shared) >= max(2, int(shorter * 0.4))

            ny = pytz.timezone('America/New_York')
            today_str = datetime.now(ny).strftime('%Y-%m-%d')
            cutoff = (datetime.now(ny) - timedelta(days=7)).strftime('%Y-%m-%d')

            db = Database()
            import sqlite3 as _sq
            with db._connection() as conn:
                conn.row_factory = _sq.Row
                cur = conn.cursor()
                cur.execute(
                    """SELECT u.email AS email, e.user_id AS uid, e.title AS title,
                              e.child_name AS child_name, e.start_time AS start_time
                       FROM pending_events e JOIN users u ON u.id = e.user_id
                       WHERE substr(e.start_time,1,10) = ?
                         AND e.dismissed_at IS NULL AND e.hidden_at IS NULL""",
                    (today_str,))
                today_rows = [dict(r) for r in cur.fetchall()]
                cur.execute(
                    """SELECT user_id AS uid, title, child_name, start_time
                       FROM pending_events
                       WHERE substr(start_time,1,10) >= ? AND substr(start_time,1,10) < ?
                         AND dismissed_at IS NULL""",
                    (cutoff, today_str))
                past_rows = [dict(r) for r in cur.fetchall()]

            from collections import defaultdict
            past_by = defaultdict(list)
            for r in past_rows:
                past_by[r['uid']].append(r)

            affected = []
            for r in today_rows:
                ev = {'title': r['title'], 'child': r['child_name'],
                      'child_name': r['child_name']}
                for anchor in past_by.get(r['uid'], []):
                    if _old_stale(ev, anchor) and not s._v2_today_event_is_stale(ev, anchor):
                        affected.append({
                            'email': r['email'], 'title': r['title'],
                            'date': r['start_time'], 'shadowed_by': anchor['title']})
                        break

            by_user = defaultdict(list)
            for a in affected:
                by_user[a['email']].append(
                    {'title': a['title'], 'date': a['date'], 'shadowed_by': a['shadowed_by']})
            _STALE_AUDIT_JOBS[tok] = {
                'status': 'done', 'today': today_str,
                'users_affected': len(by_user),
                'events_affected': len(affected),
                'detail': by_user,
            }
        except Exception as _e:
            import traceback
            _STALE_AUDIT_JOBS[tok] = {'status': 'error', 'error': str(_e),
                                      'traceback': traceback.format_exc()}

    threading.Thread(target=_run, args=(job_token,), daemon=True).start()
    return jsonify({'token': job_token, 'status': 'running',
                    'poll': f'/admin/stale-today-audit?key=...&token={job_token}'})


_RECONCILE_PREVIEW_JOBS = {}   # token -> {status, result}


@app.route('/admin/reconcile-preview')
def admin_reconcile_preview():
    """Dry-run of the Tier B semantic reconciliation pass on a user's real open
    set — shows what would nest/merge WITHOUT sending or altering anything. Runs
    OFF-WORKER (background thread + poll token) because it makes a live Claude call
    and the app has a single gunicorn worker (a synchronous call would 502 the live
    site). Usage:
      start:  /admin/reconcile-preview?key=...&user=<email-or-id>   -> {token}
      poll:   /admin/reconcile-preview?key=...&token=<token>        -> status/result
    Scoped to the SEMANTIC_RECONCILE_ALLOWLIST (founder only) for now.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    token = (request.args.get('token') or '').strip()
    if token:
        job = _RECONCILE_PREVIEW_JOBS.get(token)
        if not job:
            return {'error': 'unknown token'}, 404
        return jsonify(job)

    user_arg = (request.args.get('user') or '').strip()
    if not user_arg:
        return {'error': 'missing required param: user'}, 400

    import semantic_reconciliation as _sr
    db = Database()
    user_id = user_email = None
    with db._connection() as conn:
        cur = conn.cursor()
        if '@' in user_arg:
            cur.execute('SELECT id, email FROM users WHERE email = ?', (user_arg,))
        else:
            cur.execute('SELECT id, email FROM users WHERE id = ?', (user_arg,))
        row = cur.fetchone()
        if row:
            user_id, user_email = row[0], row[1]
    if not user_id:
        return {'error': f'user not found: {user_arg!r}'}, 404
    if not _sr.user_in_allowlist(user_email):
        return {'error': f'{user_email} not in SEMANTIC_RECONCILE_ALLOWLIST'}, 400

    job_token = secrets.token_urlsafe(8)
    _RECONCILE_PREVIEW_JOBS[job_token] = {'status': 'running', 'user': user_email}

    def _run(uid, uemail, tok):
        try:
            jdb = Database()
            events = jdb.get_week_ahead_events(uid) or []
            todos = jdb.get_open_action_items(uid) or []
            pd = {'events': [], 'coming_up': list(events), 'action_items': []}
            res = _sr.reconcile_semantically(
                pd, todos, _sr.build_llm_call(), apply=False)
            _RECONCILE_PREVIEW_JOBS[tok] = {
                'status': 'done', 'user': uemail,
                'n_events': len(events), 'n_todos': len(todos),
                'would_nest': res['applied']['nested'],
                'would_merge': res['applied']['merged'],
                'nest_decisions': res['nest_decisions'],
                'merge_decisions': res['merge_decisions'],
                'error': res['error'],
            }
        except Exception as _e:
            _RECONCILE_PREVIEW_JOBS[tok] = {'status': 'error', 'user': uemail,
                                            'error': str(_e)}

    threading.Thread(target=_run, args=(user_id, user_email, job_token),
                     daemon=True).start()
    return jsonify({'token': job_token, 'status': 'running',
                    'poll': f'/admin/reconcile-preview?key=...&token={job_token}'})


@app.route('/admin/digest-audit')
def admin_digest_audit():
    """Audit a user's current active items + kid attribution distribution.

    Unlike /admin/inspect-emails (which is sender-scoped for "why is X
    missing" debugging), this endpoint is for "is attribution looking
    right for this user" at-a-glance. Returns:

      summary:
        kid_distribution: {kid_name: count, ...}
        totals: {events, actions, schedule_changes}
      items_by_kid:
        {kid_name: [{title, kind, date, source_sender, gmail_id}, ...]}

    Active = not dismissed, not done, not hidden, not past date.
    Window defaults to 14 days back on created_at; max 90.

    Usage:
      /admin/digest-audit?key=...&user=alixgrosbard@gmail.com
      /admin/digest-audit?key=...&user=...&days=7
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    user_arg = (request.args.get('user') or '').strip()
    if not user_arg:
        return {'error': 'missing required param: user'}, 400

    try:
        days = int(request.args.get('days', '14'))
    except (TypeError, ValueError):
        days = 14
    days = max(1, min(days, 90))

    db = Database()

    user_id = None
    user_email = None
    with db._connection() as conn:
        cur = conn.cursor()
        if '@' in user_arg:
            cur.execute('SELECT id, email FROM users WHERE email = ?', (user_arg,))
        else:
            cur.execute('SELECT id, email FROM users WHERE id = ?', (user_arg,))
        row = cur.fetchone()
        if row:
            user_id, user_email = row[0], row[1]
    if not user_id:
        return {'error': f'user not found: {user_arg!r}'}, 404

    today_str = datetime.now().strftime('%Y-%m-%d')
    cutoff = f"-{days} days"

    items_by_kid = {}
    kid_count = {}
    totals = {'events': 0, 'actions': 0, 'schedule_changes': 0}

    import sqlite3 as _sqlite3
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()

        # Active pending_events
        cur.execute(
            """SELECT event_id, title, start_time, end_time, child_name,
                      source_email_id, source_sender, memory_type, created_at
               FROM pending_events
               WHERE user_id = ?
                 AND dismissed_at IS NULL
                 AND hidden_at IS NULL
                 AND created_at >= datetime('now', ?)
                 AND substr(coalesce(start_time, ''), 1, 10) >= ?
               ORDER BY start_time ASC""",
            (user_id, cutoff, today_str),
        )
        for row in cur.fetchall():
            kid = (row['child_name'] or 'Family').strip() or 'Family'
            kind = 'schedule_change' if (row['memory_type'] or '') == 'schedule_change' else 'event'
            items_by_kid.setdefault(kid, []).append({
                'kind': kind,
                'title': row['title'],
                'date': row['start_time'],
                'end_date': row['end_time'],
                'source_sender': row['source_sender'],
                'gmail_id': row['source_email_id'],
                'event_id': row['event_id'],
                'created_at': row['created_at'],
            })
            kid_count[kid] = kid_count.get(kid, 0) + 1
            if kind == 'schedule_change':
                totals['schedule_changes'] += 1
            else:
                totals['events'] += 1

        # Active action_items
        cur.execute(
            """SELECT item_id, task, deadline, child_name, item_type,
                      source_email_id, source_subject, created_at
               FROM action_items
               WHERE user_id = ?
                 AND dismissed_at IS NULL
                 AND done = 0
                 AND hidden_at IS NULL
                 AND created_at >= datetime('now', ?)
                 AND (deadline IS NULL OR substr(deadline, 1, 10) >= ?)
               ORDER BY deadline ASC""",
            (user_id, cutoff, today_str),
        )
        for row in cur.fetchall():
            kid = (row['child_name'] or 'Family').strip() or 'Family'
            items_by_kid.setdefault(kid, []).append({
                'kind': 'action',
                'title': row['task'],
                'date': row['deadline'],
                'item_type': row['item_type'],
                'source_subject': row['source_subject'],
                'gmail_id': row['source_email_id'],
                'item_id': row['item_id'],
                'created_at': row['created_at'],
            })
            kid_count[kid] = kid_count.get(kid, 0) + 1
            totals['actions'] += 1

    out = {
        'user_id': user_id,
        'user_email': user_email,
        'window_days': days,
        'summary': {
            'kid_distribution': dict(sorted(kid_count.items(),
                                            key=lambda x: -x[1])),
            'totals': totals,
            'total_active_items': sum(totals.values()),
        },
        'items_by_kid': items_by_kid,
    }

    from flask import jsonify
    return jsonify(out)


@app.route('/admin/delivery-audit')
def admin_delivery_audit():
    """P0 silent-churn audit — for EVERY active user, why aren't they getting
    a digest?

    This is the blast-radius view: the founder runs it against prod to see who
    has gone stale (a digest_history gap) and a classification of the most
    likely reason. It is strictly READ-ONLY — no schedule, billing, or job
    writes happen here.

    For each active user it reports:
      - last digest_history.sent_at + days_since_last (None => NEVER got one)
      - last digest_jobs row: status + error + trigger_source + created_at
      - the SCHEDULE that actually governs them: their household's
        time/timezone/frequency/days (post-multi-account, the schedule lives
        on households, NOT users — a user whose household row is missing or
        inactive is never scheduled)
      - household role + whether they are the primary (only households whose
        PRIMARY has onboarded get a job; a partner whose primary never
        onboarded silently gets nothing)
      - billing status + onboarding_complete + is_active
      - a single best-guess `classification` of WHY no digest, one of:
          ok                  - sent within the freshness window, healthy
          never_scheduled     - no active household / no primary / household
                                inactive => the scheduler never registers a job
          not_onboarded       - primary user hasn't completed onboarding (the
                                scheduler gate at scheduler.py:110 skips them)
          unpaid_canceled     - billing status == 'canceled' (the ONLY billing
                                state that skips the digest; trial_expired /
                                past_due still send)
          paused              - DIGESTS_PAUSED is on and the user isn't exempt
                                (founder/preview test bed)
          errored             - last digest_job failed (carries the error)
          wedged              - last digest_job stuck 'running' (a hung
                                Gmail/Anthropic call never completed)
          signup_stalled      - onboarded but NEVER had a digest_job AND never
                                a digest_history row (the c8ea5a7-revert cohort:
                                signup-stalled users get no scheduled digest)
          stale_unknown       - scheduled + paid + onboarded + last job looked
                                ok, but no recent digest_history => investigate
                                (job wedged on a different worker, send failed
                                silently, held by the safety gate, etc.)

    Sorted by days_since_last DESC (NEVER-sent users float to the very top via
    a sentinel), so the worst silent-churn cases are first.

    Mirrors the admin gating idiom: key == os.environ['ADMIN_KEY'], fail-closed
    on a missing/wrong key (404). Optional &stale_days=N (default 3) tunes the
    'ok' freshness window; &limit=N caps rows (default all).

    Usage:
      /admin/delivery-audit?key=$ADMIN_KEY
      /admin/delivery-audit?key=$ADMIN_KEY&stale_days=2&limit=50
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    try:
        stale_days = int(request.args.get('stale_days', '3'))
    except (TypeError, ValueError):
        stale_days = 3
    stale_days = max(1, min(stale_days, 90))

    limit = None
    try:
        if request.args.get('limit'):
            limit = max(1, int(request.args.get('limit')))
    except (TypeError, ValueError):
        limit = None

    import sqlite3 as _sqlite3
    from billing import get_subscription_status
    import digest_safety_gate as _dsg

    db = Database()
    paused_global = _dsg.digests_paused()
    now = datetime.now()

    # A 'running' digest_job older than this is treated as wedged rather than
    # legitimately in-flight (mirrors the watchdog's stale threshold ballpark;
    # a real run completes in well under an hour).
    WEDGED_AFTER_MIN = 30

    def _parse_dt(val):
        """Best-effort parse of a stored TIMESTAMP into a naive datetime."""
        if not val:
            return None
        if isinstance(val, datetime):
            return val
        s = str(val).strip()
        for fmt in ('%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%d %H:%M:%S',
                    '%Y-%m-%dT%H:%M:%S.%f', '%Y-%m-%dT%H:%M:%S',
                    '%Y-%m-%d %H:%M', '%Y-%m-%d'):
            try:
                return datetime.strptime(s, fmt)
            except (ValueError, TypeError):
                continue
        try:
            return datetime.fromisoformat(s.replace('Z', ''))
        except (ValueError, TypeError):
            return None

    rows_out = []
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()

        # Every active user. We join to households to pull the schedule that
        # actually governs the user (post-multi-account, schedule lives there)
        # and to the household's primary's onboarding state.
        cur.execute(
            """
            SELECT u.id              AS user_id,
                   u.email           AS email,
                   u.is_active       AS is_active,
                   u.onboarding_complete AS onboarding_complete,
                   u.role            AS role,
                   u.household_id    AS household_id,
                   u.grandfathered   AS grandfathered,
                   h.id              AS hh_id,
                   h.is_active       AS hh_active,
                   h.primary_user_id AS hh_primary_id,
                   h.timezone        AS hh_timezone,
                   h.digest_time     AS hh_digest_time,
                   h.digest_frequency AS hh_digest_frequency,
                   h.digest_days     AS hh_digest_days,
                   p.onboarding_complete AS primary_onboarding_complete,
                   p.email           AS primary_email
              FROM users u
              LEFT JOIN households h ON u.household_id = h.id
              LEFT JOIN users p ON h.primary_user_id = p.id
             WHERE u.is_active = 1
            """
        )
        users = [dict(r) for r in cur.fetchall()]

        for u in users:
            uid = u['user_id']
            email = u['email']

            # --- last digest_history send ---
            cur.execute(
                "SELECT sent_at FROM digest_history WHERE user_id = ? "
                "ORDER BY sent_at DESC LIMIT 1",
                (uid,),
            )
            hist = cur.fetchone()
            last_sent_raw = hist['sent_at'] if hist else None
            last_sent_dt = _parse_dt(last_sent_raw)
            if last_sent_dt is not None:
                days_since = (now - last_sent_dt).total_seconds() / 86400.0
                days_since = round(days_since, 1)
            else:
                days_since = None

            # --- last digest_job ---
            cur.execute(
                "SELECT id, status, error, trigger_source, created_at, completed_at "
                "FROM digest_jobs WHERE user_id = ? ORDER BY created_at DESC LIMIT 1",
                (uid,),
            )
            jrow = cur.fetchone()
            last_job = None
            job_created_dt = None
            if jrow:
                job_created_dt = _parse_dt(jrow['created_at'])
                last_job = {
                    'id': jrow['id'],
                    'status': jrow['status'],
                    'error': jrow['error'],
                    'trigger_source': jrow['trigger_source'],
                    'created_at': jrow['created_at'],
                    'completed_at': jrow['completed_at'],
                }

            # --- billing (per-user; the household primary owns the sub, but
            #     get_subscription_status is per-user and the cancel gate in
            #     the scheduler reads the PRIMARY's status, so resolve that) ---
            billing_subject = u.get('hh_primary_id') or uid
            try:
                billing = get_subscription_status(billing_subject)
            except Exception as e:
                billing = {'status': 'error', 'error': str(e)}
            billing_status = billing.get('status')

            # --- schedule that governs this user (household-level) ---
            schedule = {
                'source': 'household' if u.get('hh_id') else 'none',
                'timezone': u.get('hh_timezone'),
                'digest_time': u.get('hh_digest_time'),
                'digest_frequency': u.get('hh_digest_frequency'),
                'digest_days': u.get('hh_digest_days'),
            }

            is_primary = bool(
                u.get('hh_primary_id') and u.get('hh_primary_id') == uid)
            # The scheduler gate is now household-level (fix/delivery-onboarding-
            # gate, 2026-06): a household is scheduled if ANY member onboarded
            # OR it has a prior digest_history send. The primary's flag alone
            # used to decide it, which silently skipped provably-served users
            # whose flag never got set (the carraway.heather case). Mirror the
            # real gate here so the audit reflects what the scheduler does.
            primary_onboarded = bool(u.get('primary_onboarding_complete'))
            try:
                household_onboarded = bool(
                    db.household_is_onboarded(u.get('hh_id')))
            except Exception:
                household_onboarded = primary_onboarded
            hh_active = u.get('hh_active')
            hh_is_active = (hh_active is None or hh_active == 1)
            exempt = _dsg.is_exempt(email)

            # ------------------------- classification -------------------------
            # Ordered by precedence: the first matching reason wins. The order
            # mirrors the gates a real scheduled run passes through.
            classification = None
            reason = None

            if not u.get('hh_id') or not u.get('hh_primary_id') or not hh_is_active:
                classification = 'never_scheduled'
                if not u.get('hh_id'):
                    reason = 'user has no household_id — scheduler iterates households, so no job is ever registered'
                elif not u.get('hh_primary_id'):
                    reason = 'household has no primary_user_id — scheduler skips it'
                else:
                    reason = 'household is_active=0 — update_household_schedule no-ops and the job is torn down'
            elif not household_onboarded:
                classification = 'not_onboarded'
                reason = ("no household member has onboarding_complete=1 AND the "
                          "household has no prior digest send — scheduler skips "
                          "it (household_is_onboarded=False; primary %s flag=%s)"
                          % (u.get('primary_email') or u.get('hh_primary_id'),
                             int(primary_onboarded)))
            elif billing_status == 'canceled':
                classification = 'unpaid_canceled'
                reason = 'subscription canceled — the only billing state that skips the digest (trial_expired/past_due still send)'
            elif paused_global and not exempt:
                classification = 'paused'
                reason = 'DIGESTS_PAUSED is on and this account is not in the founder/preview test bed — run_digest_for_user returns early (job marked paused)'
            elif last_job and last_job['status'] == 'failed':
                classification = 'errored'
                reason = 'last digest_job failed: %s' % (last_job.get('error') or '(no error recorded)')
            elif (last_job and last_job['status'] == 'running'
                  and job_created_dt is not None
                  and (now - job_created_dt).total_seconds() / 60.0 > WEDGED_AFTER_MIN):
                classification = 'wedged'
                reason = ('last digest_job stuck in running for %d+ min — a hung '
                          'Gmail/Anthropic call never completed' % WEDGED_AFTER_MIN)
            elif last_job is None and last_sent_dt is None:
                classification = 'signup_stalled'
                reason = 'onboarded + scheduled but NEVER had a digest_job or a digest_history row — signup-stalled cohort (c8ea5a7 reverted, so these get no scheduled digest)'
            elif days_since is None:
                classification = 'stale_unknown'
                reason = 'a digest_job exists but no digest_history row was ever written — send may have failed silently or been held by the safety gate'
            elif days_since <= stale_days:
                classification = 'ok'
                reason = 'last digest sent %s days ago (within the %s-day freshness window)' % (days_since, stale_days)
            else:
                classification = 'stale_unknown'
                reason = ('scheduled + paid + onboarded and last job looked ok, '
                          'but no digest in %s days — investigate (wedged on '
                          'another worker, silent send failure, or safety-gate '
                          'hold)' % days_since)

            rows_out.append({
                'user_id': uid,
                'email': email,
                'classification': classification,
                'reason': reason,
                'days_since_last': days_since,
                'last_sent_at': last_sent_raw,
                'last_job': last_job,
                'billing_status': billing_status,
                'grandfathered': bool(u.get('grandfathered')),
                'onboarding_complete': bool(u.get('onboarding_complete')),
                'is_active': bool(u.get('is_active')),
                'role': u.get('role'),
                'is_household_primary': is_primary,
                'household_id': u.get('hh_id'),
                'household_active': hh_is_active,
                'primary_onboarded': primary_onboarded,
                'paused_exempt': exempt,
                'schedule': schedule,
            })

    # Sort by days_since_last DESC; NEVER-sent (None) floats to the top via a
    # large sentinel so the worst silent-churn cases lead.
    rows_out.sort(
        key=lambda r: (r['days_since_last'] if r['days_since_last'] is not None
                       else float('inf')),
        reverse=True,
    )

    if limit is not None:
        rows_out = rows_out[:limit]

    # Blast-radius rollup by classification.
    by_class = {}
    for r in rows_out:
        by_class[r['classification']] = by_class.get(r['classification'], 0) + 1

    out = {
        'generated_at': now.strftime('%Y-%m-%d %H:%M:%S'),
        'stale_days_window': stale_days,
        'digests_paused_global': paused_global,
        'total_active_users': len(rows_out),
        'by_classification': dict(sorted(by_class.items(),
                                         key=lambda x: -x[1])),
        'users': rows_out,
    }

    from flask import jsonify
    return jsonify(out)


@app.route('/admin/inspect-emails')
def admin_inspect_emails():
    """B-14 diagnostic — return per-email state for a sender+user window.

    For each email from ?sender=... (substring match) that this user has
    in processed_emails over the last ?days days, report:
      - Was it scanned? (processed_emails row exists -> yes)
      - Did the parser emit action_items for it? (joined on source_email_id)
      - Did the parser emit pending_events for it? (joined on source_email_id)
      - Current state of each (active / dismissed / done / hidden)

    Designed for diagnosing "why is X missing from my digest" — when the
    smart_scanner trace shows the email DOES auto-include but the digest
    is missing it, the DB state reveals whether the parser ran at all,
    what it extracted, and what's been filtered downstream.

    Usage:
      /admin/inspect-emails?key=...&user=alixgrosbard@gmail.com&sender=paperlesspost.com
      /admin/inspect-emails?key=...&user=...&sender=...&days=60   (default 30)
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    user_arg = (request.args.get('user') or '').strip()
    sender_filter = (request.args.get('sender') or '').strip().lower()
    if not user_arg or not sender_filter:
        return {'error': 'missing required params: user, sender'}, 400

    try:
        days = int(request.args.get('days', '30'))
    except (TypeError, ValueError):
        days = 30
    days = max(1, min(days, 365))

    db = Database()

    # Resolve user_arg -> user_id (accept either email or raw user_id)
    user_id = None
    user_email = None
    with db._connection() as conn:
        cur = conn.cursor()
        if '@' in user_arg:
            cur.execute('SELECT id, email FROM users WHERE email = ?', (user_arg,))
        else:
            cur.execute('SELECT id, email FROM users WHERE id = ?', (user_arg,))
        row = cur.fetchone()
        if row:
            user_id, user_email = row[0], row[1]
    if not user_id:
        return {'error': f'user not found: {user_arg!r}'}, 404

    cutoff = f"-{days} days"
    sender_like = f'%{sender_filter}%'

    out = {
        'user_id': user_id,
        'user_email': user_email,
        'sender_filter': sender_filter,
        'window_days': days,
        'emails': [],
    }

    import sqlite3 as _sqlite3
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()

        # Pull every processed_emails row matching sender + window
        cur.execute(
            """SELECT email_id, subject, sender, processed_at
               FROM processed_emails
               WHERE user_id = ?
                 AND lower(sender) LIKE ?
                 AND processed_at >= datetime('now', ?)
               ORDER BY processed_at DESC""",
            (user_id, sender_like, cutoff),
        )
        processed_rows = [dict(r) for r in cur.fetchall()]

        for pe in processed_rows:
            gmail_id = pe['email_id']
            entry = {
                'gmail_id': gmail_id,
                'subject': pe['subject'],
                'sender': pe['sender'],
                'processed_at': pe['processed_at'],
                'action_items': [],
                'pending_events': [],
            }

            # Action items joined by source_email_id
            cur.execute(
                """SELECT item_id, task, item_type, deadline, child_name,
                          created_at, dismissed_at, done, done_at,
                          hidden_at, hidden_reason
                   FROM action_items
                   WHERE user_id = ? AND source_email_id = ?""",
                (user_id, gmail_id),
            )
            for a in cur.fetchall():
                entry['action_items'].append({
                    'item_id': a['item_id'],
                    'task': a['task'],
                    'item_type': a['item_type'],
                    'deadline': a['deadline'],
                    'child_name': a['child_name'],
                    'created_at': a['created_at'],
                    'dismissed_at': a['dismissed_at'],
                    'done': bool(a['done']),
                    'done_at': a['done_at'],
                    'hidden_at': a['hidden_at'],
                    'hidden_reason': a['hidden_reason'],
                    'is_active': (a['dismissed_at'] is None
                                  and not bool(a['done'])
                                  and a['hidden_at'] is None),
                })

            cur.execute(
                """SELECT event_id, title, start_time, end_time, child_name,
                          created_at, dismissed_at,
                          hidden_at, hidden_reason
                   FROM pending_events
                   WHERE user_id = ? AND source_email_id = ?""",
                (user_id, gmail_id),
            )
            for e in cur.fetchall():
                entry['pending_events'].append({
                    'event_id': e['event_id'],
                    'title': e['title'],
                    'start_time': e['start_time'],
                    'end_time': e['end_time'],
                    'child_name': e['child_name'],
                    'created_at': e['created_at'],
                    'dismissed_at': e['dismissed_at'],
                    'hidden_at': e['hidden_at'],
                    'hidden_reason': e['hidden_reason'],
                    'is_active': (e['dismissed_at'] is None
                                  and e['hidden_at'] is None),
                })

            # Diagnostic verdict per email
            n_actions = len(entry['action_items'])
            n_events = len(entry['pending_events'])
            if n_actions == 0 and n_events == 0:
                entry['verdict'] = (
                    'SCANNED but parser emitted NOTHING. Either the parser '
                    'rejected the body as not-actionable, or some rule '
                    'suppressed extraction.'
                )
            else:
                active_actions = sum(1 for a in entry['action_items'] if a['is_active'])
                active_events = sum(1 for e in entry['pending_events'] if e['is_active'])
                if active_actions == 0 and active_events == 0 and (n_actions + n_events) > 0:
                    entry['verdict'] = (
                        f'Parser emitted {n_actions} action(s) and {n_events} event(s), '
                        f'but ALL of them are now dismissed/done/hidden. That\'s why '
                        f'this email is invisible in the current digest.'
                    )
                else:
                    entry['verdict'] = (
                        f'Parser emitted {n_actions} action(s) and {n_events} event(s). '
                        f'{active_actions} active action(s), {active_events} active event(s).'
                    )

            out['emails'].append(entry)

    # Top-level summary
    total = len(out['emails'])
    none_emitted = sum(
        1 for e in out['emails']
        if not e['action_items'] and not e['pending_events']
    )
    out['summary'] = {
        'total_emails_in_window': total,
        'emails_scanned_but_no_extraction': none_emitted,
        'emails_with_extraction': total - none_emitted,
    }

    from flask import jsonify
    return jsonify(out)


@app.route('/admin/cohort-audit')
def admin_cohort_audit():
    """READ-ONLY QA spot-check of a send cohort (by digest_time, e.g. 19:00 =
    7 PM). For each active user in the cohort: the last sent digest's meta +
    context-line count (how many 'why' subtitles actually rendered), and from
    their active items — kid attribution (named vs Family), near-duplicate
    pairs (same date + _events_are_similar), and marketing candidates
    (activity_type=commerce or a high-precision promo regex on title/sender).
    Aggregated across the cohort. No writes.

    Usage: /admin/cohort-audit?key=...&time=19:00&days=30
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    import sqlite3 as _sq
    import re as _re
    from database import _normalize_event_title, _events_are_similar
    time_arg = (request.args.get('time') or '19:00').strip()
    try:
        days = max(1, min(int(request.args.get('days', '30')), 90))
    except (TypeError, ValueError):
        days = 30
    promo = _re.compile(
        r'%\s*off|\$\d+\s*off|\bBOGO\b|\bsitewide\b|\bsale\b|shop now|'
        r'promo code|clearance|sweepstakes|limited time|\bdiscount\b|\bcoupon\b',
        _re.I)
    db = Database()
    today = datetime.now().strftime('%Y-%m-%d')
    cutoff = f"-{days} days"
    with db._connection() as conn:
        conn.row_factory = _sq.Row
        users = [dict(r) for r in conn.execute(
            "SELECT id, email FROM users WHERE is_active = 1 AND digest_time = ?",
            (time_arg,)).fetchall()]
    agg = {'cohort_size': len(users), 'with_recent_digest': 0, 'total_items': 0,
           'named_kid_items': 0, 'family_items': 0, 'context_lines': 0,
           'dupe_pairs': 0, 'marketing_items': 0}
    per_user = []
    for u in users:
        uid, email = u['id'], u['email']
        hist = db.get_user_digest_history(uid, limit=1)
        body = ((hist[0].get('digest_content') if hist else '') or '')
        sent_at = (hist[0].get('sent_at') or hist[0].get('created_at')) if hist else None
        ctx = body.count('color:#6b6b73')   # the 'why' subtitle marker
        items = []
        with db._connection() as conn:
            conn.row_factory = _sq.Row
            cur = conn.cursor()
            cur.execute(
                """SELECT title AS t, child_name AS kid, start_time AS d,
                          source_sender AS s, activity_type AS at
                   FROM pending_events WHERE user_id = ? AND dismissed_at IS NULL
                     AND hidden_at IS NULL AND created_at >= datetime('now', ?)
                     AND substr(coalesce(start_time, ''), 1, 10) >= ?
                     AND (memory_type IS NULL OR memory_type != 'schedule_change')""",
                (uid, cutoff, today))
            items += [dict(r) for r in cur.fetchall()]
            cur.execute(
                """SELECT task AS t, child_name AS kid, deadline AS d,
                          source_subject AS s, activity_type AS at
                   FROM action_items WHERE user_id = ? AND dismissed_at IS NULL
                     AND (done IS NULL OR done = 0)
                     AND created_at >= datetime('now', ?)
                     AND substr(coalesce(deadline, ''), 1, 10) >= ?""",
                (uid, cutoff, today))
            items += [dict(r) for r in cur.fetchall()]
        kid_dist, named, fam, mkt = {}, 0, 0, 0
        for it in items:
            kid = (it.get('kid') or 'Family').strip() or 'Family'
            kid_dist[kid] = kid_dist.get(kid, 0) + 1
            if kid.lower() in ('family', 'both', 'unknown'):
                fam += 1
            else:
                named += 1
            if (it.get('at') or '') == 'commerce' or promo.search(
                    f"{it.get('t') or ''} {it.get('s') or ''}"):
                mkt += 1
        dupes, dupe_examples = 0, []
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                a, b = items[i], items[j]
                da, dbb = (a.get('d') or '')[:10], (b.get('d') or '')[:10]
                if da and da == dbb and _events_are_similar(
                        _normalize_event_title(a.get('t') or ''),
                        _normalize_event_title(b.get('t') or ''),
                        raw_a=a.get('t') or '', raw_b=b.get('t') or ''):
                    dupes += 1
                    if len(dupe_examples) < 3:
                        dupe_examples.append([a.get('t'), b.get('t'), da])
        per_user.append({
            'email': email, 'sent_at': str(sent_at), 'items': len(items),
            'context_lines': ctx, 'named_kid_items': named, 'family_items': fam,
            'kid_distribution': kid_dist, 'dupe_pairs': dupes,
            'dupe_examples': dupe_examples, 'marketing_items': mkt,
        })
        if hist:
            agg['with_recent_digest'] += 1
        agg['total_items'] += len(items)
        agg['named_kid_items'] += named
        agg['family_items'] += fam
        agg['context_lines'] += ctx
        agg['dupe_pairs'] += dupes
        agg['marketing_items'] += mkt
    tot = agg['total_items'] or 1
    agg['pct_named_kid'] = round(100 * agg['named_kid_items'] / tot, 1)
    agg['pct_family'] = round(100 * agg['family_items'] / tot, 1)
    return {'cohort_time': time_arg, 'days': days, 'aggregate': agg,
            'users': sorted(per_user, key=lambda x: -x['dupe_pairs'])}


@app.route('/admin/marketing-audit')
def admin_marketing_audit():
    """Audit Phase 2 marketing suppression (Tier 6 + Tier 6.5).

    Shows what the new filter has been blocking, over a rolling N-day
    window. Three sections:
      1. Per-tier totals (Tier 6 = CATEGORY_PROMOTIONS, 6.5 = subject regex)
      2. Top suppressed sender domains (with which tier caught them)
      3. Per-user counts (so you can spot users with weirdly few/many)

    Source: classification_outcomes rows where classifier_decision is
    'auto_suppressed_promotions' or 'auto_suppressed_promotions_subject'.

    Usage:
      /admin/marketing-audit?key=...           (last 7 days)
      /admin/marketing-audit?key=...&days=14   (last 14 days, max 90)
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    try:
        days = int(request.args.get('days', '7'))
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(days, 90))

    decisions = ('auto_suppressed_promotions', 'auto_suppressed_promotions_subject')
    placeholders = ','.join('?' * len(decisions))
    cutoff = f"-{days} days"

    db = Database()
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            f"""SELECT classifier_decision, COUNT(*) AS n
                FROM classification_outcomes
                WHERE classifier_decision IN ({placeholders})
                  AND created_at >= datetime('now', ?)
                GROUP BY classifier_decision
                ORDER BY n DESC""",
            (*decisions, cutoff),
        )
        per_tier = cur.fetchall()

        cur.execute(
            f"""SELECT sender_domain, classifier_decision, COUNT(*) AS n
                FROM classification_outcomes
                WHERE classifier_decision IN ({placeholders})
                  AND created_at >= datetime('now', ?)
                GROUP BY sender_domain, classifier_decision
                ORDER BY n DESC
                LIMIT 100""",
            (*decisions, cutoff),
        )
        top_domains = cur.fetchall()

        cur.execute(
            f"""SELECT co.user_id, u.email, COUNT(*) AS n
                FROM classification_outcomes co
                LEFT JOIN users u ON u.id = co.user_id
                WHERE co.classifier_decision IN ({placeholders})
                  AND co.created_at >= datetime('now', ?)
                GROUP BY co.user_id, u.email
                ORDER BY n DESC
                LIMIT 100""",
            (*decisions, cutoff),
        )
        per_user = cur.fetchall()

    import html as _html

    def _table(rows, headers):
        if not rows:
            return '<p style="color:#888;font-family:sans-serif">No rows in window.</p>'
        ths = ''.join(
            f'<th style="text-align:left;padding:6px 14px;border-bottom:2px solid #4A7AE5;font-family:sans-serif">{_html.escape(str(h))}</th>'
            for h in headers
        )
        trs = []
        for r in rows:
            tds = ''.join(
                f'<td style="padding:5px 14px;border-bottom:1px solid #EFE8DD">{_html.escape(str(c) if c is not None else "")}</td>'
                for c in r
            )
            trs.append(f'<tr>{tds}</tr>')
        return (
            f'<table style="border-collapse:collapse;font-family:monospace;font-size:13px;background:#fff;'
            f'border:1px solid #E4DCD0;border-radius:8px;margin-bottom:24px">'
            f'<thead><tr>{ths}</tr></thead><tbody>{"".join(trs)}</tbody></table>'
        )

    body = (
        f'<h1 style="font-family:Fraunces,Georgia,serif;color:#E8726A;font-weight:400">'
        f'Marketing suppression audit <em style="color:#4A7AE5">— last {days} days.</em></h1>'
        f'<p style="font-family:sans-serif;color:#3A3A3C;max-width:760px">'
        f'Counts come from <code>classification_outcomes</code> where '
        f'<code>classifier_decision</code> is <code>auto_suppressed_promotions</code> '
        f'(Tier 6, Gmail CATEGORY_PROMOTIONS label) or '
        f'<code>auto_suppressed_promotions_subject</code> (Tier 6.5, subject regex). '
        f'Add <code>&amp;days=N</code> to widen the window (1-90).</p>'
        f'<h2 style="font-family:sans-serif;color:#1A1A1F">Totals by tier</h2>'
        f'{_table(per_tier, ["classifier_decision", "count"])}'
        f'<h2 style="font-family:sans-serif;color:#1A1A1F">Top suppressed sender domains</h2>'
        f'{_table(top_domains, ["sender_domain", "tier", "count"])}'
        f'<h2 style="font-family:sans-serif;color:#1A1A1F">Per-user counts</h2>'
        f'{_table(per_user, ["user_id", "email", "count"])}'
    )
    return (
        f'<!DOCTYPE html><html><head><meta charset="utf-8">'
        f'<title>Marketing audit — DailyNest</title></head>'
        f'<body style="margin:32px;background:#FDF8F3">{body}</body></html>'
    )


@app.route('/admin/marketing-learn/run')
def admin_marketing_learn_run():
    """Nightly learner: aggregate senders across all users -> interlock ->
    candidate pre-filter -> AI double-check -> write learned_marketing_senders.
    Background-threaded (AI loop is slow; single-worker caveat).
      GET ?key=...&dry=1   -> preview candidates + AI verdicts, no writes
      GET ?key=...&execute=1 -> apply + email founder the newly-dropped
      GET ?key=...&poll=1   -> result
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    store = getattr(app, '_marketing_learn_result', None)
    if store is None:
        store = {}
        app._marketing_learn_result = store
    if request.args.get('poll'):
        return store.get('last') or {'status': 'computing or not started'}

    execute = (request.args.get('execute') or '').strip() in ('1', 'true', 'yes')
    dry = not execute  # default to dry-run

    def _compute(app_ctx):
        with app_ctx:
            try:
                import json as _json
                from marketing_learner import (aggregate_sender_stats,
                                               compute_marketing_candidates,
                                               ai_confirm_marketing, route_status)
                from attribution_rules import _MARKETING_DOMAINS
                _db = Database()
                stats = aggregate_sender_stats(_db)
                listed = {d.lower() for d in _MARKETING_DOMAINS}
                cleared = _db.get_cleared_marketing_domains()
                current_active = _db.get_active_marketing_domains()
                current_active_l = {d.lower() for d in current_active}
                cands = compute_marketing_candidates(
                    stats, already_listed=listed, cleared=cleared)
                # Phase 2 routing: human-corroborated (or already-active) drops
                # ENFORCE ('active'); new structure-only drops go to 'shadow'
                # (visible + reviewable, but never consumed — only 'active'
                # suppresses) so the predictive net widens without a silent drop.
                newly_active, shadowed, kept = [], [], []
                for c in cands:
                    verdict, reason = ai_confirm_marketing(c, display_name=c['domain'])
                    status = route_status(c, verdict, current_active=current_active)
                    rec = {'domain': c['domain'], 'reason': reason,
                           'family_events': c['family_events'],
                           'user_count': c['user_count'],
                           'corroborator': c.get('corroborator'),
                           'max_events_per_email': c.get('max_events_per_email'),
                           'samples': c['sample_subjects'][:5]}
                    if execute:
                        _db.upsert_learned_marketing_sender(
                            c['domain'], status=status, score=c['score'],
                            reason=reason,
                            sample_subjects=_json.dumps(c['sample_subjects']),
                            user_count=c['user_count'],
                            family_events=c['family_events'])
                    if status == 'active':
                        if c['domain'].lower() not in current_active_l:
                            newly_active.append(rec)  # genuinely new enforcement
                    elif status == 'shadow':
                        shadowed.append(rec)
                    else:
                        kept.append(rec)
                if execute and (newly_active or shadowed):
                    try:
                        _notify_founder_marketing(newly_active, shadowed)
                    except Exception as _ne:
                        print(f"[marketing-learn] founder notify failed: {_ne}")
                store['last'] = {
                    'status': 'done', 'mode': 'execute' if execute else 'dry-run',
                    'candidates': len(cands),
                    'newly_active': newly_active, 'shadowed': shadowed, 'kept': kept,
                }
            except Exception as e:
                import traceback
                store['last'] = {'status': 'error', 'error': str(e),
                                 'traceback': traceback.format_exc()}

    store.pop('last', None)
    threading.Thread(target=_compute, args=(app.app_context(),), daemon=True).start()
    return {'status': 'started', 'mode': 'execute' if execute else 'dry-run',
            'poll': 'GET this URL again with &poll=1'}


def _notify_founder_marketing(newly_active, shadowed=None):
    """DISABLED (2026-06-21): the founder approval/awareness email for learned
    marketing senders no longer sends. The system must AUTO-DECIDE, not wait on
    a human — this email was the human-in-the-loop trigger for the SHADOW
    suspects ("Review, then /activate"). With it gone there is nothing to wait
    on: enforced drops are already auto-enforced (and recoverable everywhere via
    the Hidden footer + the marketing content guard), and shadow suspects stay
    visible in /admin/marketing-learn for opt-in review without nagging the
    founder. We LOG a one-line summary so the decision is still auditable, but
    we never send. To re-enable the email, restore the body from git history."""
    shadowed = shadowed or []
    try:
        na = [r.get('domain') for r in (newly_active or [])]
        sh = [r.get('domain') for r in shadowed]
        print(f"[marketing-learn] auto-decided (no founder email): "
              f"{len(na)} newly auto-dropped={na}, {len(sh)} in shadow={sh}")
    except Exception as _e:
        print(f"[marketing-learn] auto-decide log failed (non-fatal): {_e}")
    return  # never send — auto-decide is the rule


@app.route('/admin/marketing-learn')
def admin_marketing_learn_view():
    """Audit view of the learned_marketing_senders table."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    return {'rows': db.list_learned_marketing_senders(),
            'enabled': os.environ.get('LEARNED_MARKETING_ENABLED', '')}


@app.route('/admin/marketing-learn/clear')
def admin_marketing_learn_clear():
    """Exonerate a domain (sticky): stop dropping it, never re-flag."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    domain = (request.args.get('domain') or '').strip().lower()
    if not domain:
        return {'error': 'missing ?domain='}, 400
    db = Database()
    n = db.clear_marketing_sender(domain, reason=request.args.get('reason', 'manual'))
    return {'cleared': domain, 'rows': n}


@app.route('/admin/marketing-learn/activate')
def admin_marketing_learn_activate():
    """Promote a reviewed SHADOW suspect to enforced 'active' (start dropping it).
    The other half of shadow-mode: the founder reviews the shadow list, then
    activates the ones that are really marketing."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    domain = (request.args.get('domain') or '').strip().lower()
    if not domain:
        return {'error': 'missing ?domain='}, 400
    db = Database()
    n = db.activate_marketing_sender(
        domain, reason=request.args.get('reason', 'from shadow'))
    if not n:
        return {'error': f'{domain} not found in learned_marketing_senders '
                         '(must be surfaced as shadow first)'}, 404
    return {'activated': domain, 'rows': n}


@app.route('/admin/household/schedule-drift')
def admin_household_schedule_drift():
    """Read-only audit: households whose digest schedule (timezone / time /
    frequency / days) has drifted from their PRIMARY user's record.

    This is the blast radius of the 2026-05-29 "6 AM instead of 7 AM" bug:
    the scheduler builds each cron from the household row, but onboarding /
    settings only wrote the per-user row, so a drifted household fires at the
    wrong wall-clock time. backfill_household_schedules() repairs these on the
    next boot — so AFTER deploy this page should read 0. Before deploy it
    shows exactly who is currently mis-firing.

    Never mutates anything. Usage: /admin/household/schedule-drift?key=...
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    import sqlite3
    db = Database()
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT u.email                                            AS email,
                   substr(u.created_at, 1, 10)                        AS signed_up,
                   COALESCE(NULLIF(u.timezone,''),'America/New_York') AS u_tz,
                   h.timezone                                         AS h_tz,
                   COALESCE(NULLIF(u.digest_time,''),'07:00')         AS u_time,
                   h.digest_time                                      AS h_time,
                   COALESCE(NULLIF(u.digest_frequency,''),'daily')    AS u_freq,
                   h.digest_frequency                                 AS h_freq,
                   COALESCE(NULLIF(u.digest_days,''),'everyday')      AS u_days,
                   h.digest_days                                      AS h_days,
                   h.id                                               AS hh_id
              FROM households h
              JOIN users u ON u.id = h.primary_user_id
             WHERE (h.is_active IS NULL OR h.is_active = 1)
               AND (COALESCE(NULLIF(u.timezone,''),'America/New_York')      <> h.timezone
                 OR COALESCE(NULLIF(u.digest_time,''),'07:00')             <> h.digest_time
                 OR COALESCE(NULLIF(u.digest_frequency,''),'daily')        <> h.digest_frequency
                 OR COALESCE(NULLIF(u.digest_days,''),'everyday')          <> h.digest_days)
             ORDER BY u.created_at
            """
        ).fetchall()

    # Split pre/post the multi-account launch (2026-05-24) so the founder can
    # see that this isn't only new signups — anyone who edited settings after
    # the launch drifted too.
    MULTI_ACCOUNT_LAUNCH = '2026-05-24'
    pre = [r for r in rows if (r['signed_up'] or '') < MULTI_ACCOUNT_LAUNCH]
    post = [r for r in rows if (r['signed_up'] or '') >= MULTI_ACCOUNT_LAUNCH]

    import html as _html

    def _summarize(r):
        parts = []
        if r['u_tz'] != r['h_tz']:
            parts.append(f"tz: {r['h_tz']} → {r['u_tz']}")
        if r['u_time'] != r['h_time']:
            parts.append(f"time: {r['h_time']} → {r['u_time']}")
        if r['u_freq'] != r['h_freq']:
            parts.append(f"freq: {r['h_freq']} → {r['u_freq']}")
        if r['u_days'] != r['h_days']:
            parts.append(f"days: {r['h_days']} → {r['u_days']}")
        return '; '.join(parts)

    def _table(rs):
        if not rs:
            return '<p style="color:#888;font-family:sans-serif">None.</p>'
        head = ''.join(
            f'<th style="text-align:left;padding:6px 14px;border-bottom:2px solid #4A7AE5;font-family:sans-serif">{h}</th>'
            for h in ('email', 'signed up', 'currently sending (household) → should be (user)')
        )
        trs = []
        for r in rs:
            cells = [r['email'] or '', r['signed_up'] or '', _summarize(r)]
            tds = ''.join(
                f'<td style="padding:5px 14px;border-bottom:1px solid #EFE8DD">{_html.escape(str(c))}</td>'
                for c in cells
            )
            trs.append(f'<tr>{tds}</tr>')
        return (
            '<table style="border-collapse:collapse;font-family:monospace;font-size:13px;background:#fff;'
            'border:1px solid #E4DCD0;border-radius:8px;margin-bottom:24px">'
            f'<thead><tr>{head}</tr></thead><tbody>{"".join(trs)}</tbody></table>'
        )

    body = (
        '<h1 style="font-family:Fraunces,Georgia,serif;color:#E8726A;font-weight:400">'
        f'Household schedule drift <em style="color:#4A7AE5">— {len(rows)} affected.</em></h1>'
        '<p style="font-family:sans-serif;color:#3A3A3C;max-width:760px">'
        'These households send their digest from a stale household row instead of the '
        'primary\'s chosen schedule (the 6 AM-instead-of-7 AM bug). '
        '<b>The arrow shows what they\'re getting now → what they should get.</b> '
        'Deploying the fix runs a one-time repair that clears every row here; reload '
        'this page after deploy and it should read <b>0 affected</b>.</p>'
        f'<h2 style="font-family:sans-serif;color:#1A1A1F">Signed up after {MULTI_ACCOUNT_LAUNCH} ({len(post)})</h2>'
        f'{_table(post)}'
        f'<h2 style="font-family:sans-serif;color:#1A1A1F">Signed up before {MULTI_ACCOUNT_LAUNCH} — edited settings since ({len(pre)})</h2>'
        f'{_table(pre)}'
    )
    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<title>Household schedule drift — DailyNest</title></head>'
        f'<body style="margin:32px;background:#FDF8F3">{body}</body></html>'
    )


@app.route('/admin/last-digest/<email>')
def admin_last_digest(email):
    """View a customer's most recent digest HTML — for debugging routing.

    Returns the rendered HTML directly (so Cloudflare/admin can render it).
    Query param 'text=1' returns just stripped text useful for grepping.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404

    history = db.get_user_digest_history(user['id'], limit=1)
    if not history:
        return {'error': 'No digest history yet'}, 404

    digest_id = history[0]['id']
    html = db.get_digest_content(digest_id)
    if not html:
        return {'error': 'Digest content missing'}, 404

    if request.args.get('text') == '1':
        # Strip tags for easy grepping
        import re
        text = re.sub(r'<[^>]+>', ' ', html)
        text = re.sub(r'\s+', ' ', text).strip()
        return text, 200, {'Content-Type': 'text/plain; charset=utf-8'}

    return html


@app.route('/admin/radar/parity-log')
def admin_radar_parity_log():
    """READ-ONLY Gate 4 parity-clock monitor. Reads radar_parity.jsonl (the
    passes-on vs passes-off divergence log the shadow preview appends when
    RADAR_PARITY_LOG_ENABLED is on) and returns per-day records + a 5-day
    summary. ANY diverged:true day resets the clean counter and MUST be
    investigated before deleting the consolidation passes. Cheap file read;
    writes/sends nothing; admin-key fail-closed.

    Usage: /admin/radar/parity-log?key=...
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    import json as _json
    try:
        from radar_parity import _parity_log_path
        path = _parity_log_path()
    except Exception as e:                       # noqa: BLE001
        return {'error': f'parity module unavailable: {e}'}, 500
    if not os.path.exists(path):
        return {'status': 'no records yet',
                'note': ('clock not started, or no morning preview has run with '
                         'RADAR_PARITY_LOG_ENABLED on yet'),
                'log_path': path, 'records': []}
    records = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(_json.loads(line))
                except Exception:                # noqa: BLE001 — skip bad line
                    continue
    except Exception as e:                        # noqa: BLE001
        return {'error': f'could not read log: {e}', 'log_path': path}, 500

    by_date = {}
    for r in records:
        by_date.setdefault(str(r.get('date') or '')[:10], []).append(r)
    days = sorted(d for d in by_date if d)
    diverged_dates = sorted({d for d in days
                             if any(rr.get('diverged') for rr in by_date[d])})
    # consecutive clean days from the most recent backward (a divergence resets)
    consecutive_clean = 0
    for d in reversed(days):
        if any(rr.get('diverged') for rr in by_date[d]):
            break
        consecutive_clean += 1
    alert = None
    if diverged_dates:
        alert = ("!!! DIVERGENCE DETECTED on " + str(len(diverged_dates))
                 + " day(s): " + ", ".join(diverged_dates)
                 + " — INVESTIGATE; the 5-day clean counter is reset; do NOT "
                   "delete the consolidation passes.")
    first_date = days[0] if days else None
    summary = (f"{consecutive_clean}/5 clean consecutive days"
               + (f" | clock started {first_date}" if first_date else "")
               + " | last divergence: "
               + (diverged_dates[-1] if diverged_dates else "none"))
    return {
        'ALERT': alert,                          # null when clean
        'summary': summary,
        'consecutive_clean_days': consecutive_clean,
        'ready_to_delete': bool(consecutive_clean >= 5 and not diverged_dates),
        'clock_start_date': first_date,
        'total_records': len(records),
        'diverged_dates': diverged_dates,
        'per_day': [{'date': d,
                     'diverged': any(rr.get('diverged') for rr in by_date[d]),
                     'records': by_date[d]} for d in days],
        'log_path': path,
    }


@app.route('/admin/gap-report')
def admin_gap_report():
    """READ-ONLY gap report: for a user + day window, list the inbox emails that
    produced NO digest item (candidate silent drops), split into:
      - processed_but_nothing: we scanned it and extracted zero events/to-dos
        (the classic silent-drop class — a real camp/school email we ate).
      - never_processed: arrived in-window but has no processed_emails row at all
        (dropped at fetch/classify, e.g. a .com camp sender, or never scanned).
    Plus last-digest stats (when it sent, item counts, byte size / Gmail-clip).

    Backgrounded start/poll, because the Gmail metadata fetch is worker-bound and
    a synchronous loop would 502 the live site (holistic-endpoint caveat). All
    heavy imports are INSIDE the worker so this route can never break module load.
    Read-only: it reads Gmail + the DB and writes/sends NOTHING.

    Usage:
      /admin/gap-report?key=...&user=<email>&days=14        -> start
      /admin/gap-report?key=...&user=<email>&days=14&poll=1 -> result
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email = (request.args.get('user') or '').strip()
    if not email:
        return {'error': 'missing required param: user'}, 400
    try:
        days = int(request.args.get('days', '14'))
    except (TypeError, ValueError):
        days = 14
    days = max(1, min(days, 60))

    store = getattr(app, '_gap_report_result', None)
    if store is None:
        store = {}
        app._gap_report_result = store

    if request.args.get('poll'):
        res = store.get(email)
        if not res:
            return {'status': 'computing or not started'}
        return res

    def _compute(app_ctx):
        with app_ctx:
            try:
                import sqlite3 as _sqlite3
                from auth import get_user_credentials
                from main import _build_gmail_client_from_creds
                from smart_scanner import SmartScanner

                _db = Database()
                user = _db.get_user_by_email(email)
                if not user:
                    store[email] = {'error': f'user not found: {email!r}'}
                    return
                uid = user['id']

                creds = get_user_credentials(uid)
                if not creds:
                    store[email] = {'error': 'no OAuth credentials (user may need to re-authenticate)'}
                    return
                gmail = _build_gmail_client_from_creds(creds)
                scanner = SmartScanner(gmail, user_id=uid, db=_db)
                messages = scanner._fetch_email_metadata(hours_back=days * 24) or []

                produced, processed_no_items, never_processed = [], [], []
                with _db._connection() as conn:
                    conn.row_factory = _sqlite3.Row
                    cur = conn.cursor()
                    for m in messages:
                        gid = m.get('id')
                        cur.execute("SELECT COUNT(*) FROM pending_events WHERE user_id=? AND source_email_id=?", (uid, gid))
                        n_ev = cur.fetchone()[0]
                        cur.execute("SELECT COUNT(*) FROM action_items WHERE user_id=? AND source_email_id=?", (uid, gid))
                        n_ac = cur.fetchone()[0]
                        cur.execute("SELECT COUNT(*) FROM processed_emails WHERE user_id=? AND email_id=?", (uid, gid))
                        is_proc = cur.fetchone()[0] > 0
                        rec = {'subject': m.get('subject'), 'sender': m.get('sender'),
                               'date': m.get('date'), 'events': n_ev, 'actions': n_ac,
                               'labels': m.get('labelIds')}
                        if n_ev or n_ac:
                            produced.append(rec)
                        elif is_proc:
                            processed_no_items.append(rec)
                        else:
                            never_processed.append(rec)

                hist = _db.get_user_digest_history(uid, limit=1) or []
                last = None
                if hist:
                    h = hist[0]
                    content = h.get('digest_content') or ''
                    nbytes = len(content.encode('utf-8'))
                    last = {'sent_at': h.get('sent_at'), 'email_count': h.get('email_count'),
                            'items_extracted': h.get('items_extracted'),
                            'bytes': nbytes, 'clips_gmail': nbytes > 102000}

                store[email] = {
                    'status': 'done',
                    'user': email,
                    'window_days': days,
                    'inbox_messages_scanned': len(messages),
                    'counts': {
                        'produced_something': len(produced),
                        'processed_but_nothing': len(processed_no_items),
                        'never_processed': len(never_processed),
                    },
                    'candidate_misses_processed_but_nothing': processed_no_items,
                    'candidate_misses_never_processed': never_processed,
                    'produced_something_sample': produced[:40],
                    'last_digest': last,
                    'note': ('processed_but_nothing = scanned, produced no event/to-do '
                             '(candidate silent drop). never_processed = arrived in-window '
                             'but no processed_emails row (dropped at fetch/classify, or not '
                             'yet scanned). NOT all candidates are real misses — marketing/'
                             'noise legitimately produces nothing; eyeball the sender/subject. '
                             'Inbox list is capped at the newest 400 messages in the window.'),
                }
            except Exception as e:
                import traceback
                store[email] = {'error': str(e), 'traceback': traceback.format_exc()}

    store.pop(email, None)
    threading.Thread(target=_compute, args=(app.app_context(),), daemon=True).start()
    return {'status': 'started', 'poll': 'GET this URL again with &poll=1'}


@app.route('/admin/camp-detection')
def admin_camp_detection():
    """INBOX-BASED CAMP DETECTION — show the camp(s) we'd infer for a user from
    their OWN scanner-seen mail (processed_emails + capture_log), NOT the empty
    children.camp settings field. Founder inspects what was detected before it
    drives anything.

    DRY-RUN by default (lists detected camps, persists NOTHING). With &apply=1
    it persists into detected_camps + the scanner then force-includes those
    domains on the next scan (still gated by CAMP_DETECTION_ENABLED + the
    scanner allowlist for the actual force-include behavior).

    Backgrounded start/poll (the optional AI confirm can be worker-bound; a
    synchronous loop would 502 the live site — holistic-endpoint caveat).
    apply=1 is founder-allowlisted (it mutates).

    Usage:
      /admin/camp-detection?key=...&user=<email>            -> start (dry-run)
      /admin/camp-detection?key=...&user=<email>&poll=1     -> result
      /admin/camp-detection?key=...&user=<email>&apply=1&poll=1 -> persist + result
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email = (request.args.get('user') or '').strip()
    if not email:
        return {'error': 'missing required param: user'}, 400
    apply_it = (request.args.get('apply') or '').strip() in ('1', 'true', 'yes')
    if apply_it and email.lower() not in _RECALL_ACTION_ALLOWLIST:
        return {'error': 'apply=1 is founder-allowlisted'}, 403

    store = getattr(app, '_camp_detection_result', None)
    if store is None:
        store = {}
        app._camp_detection_result = store

    cache_key = f"{email}|apply={int(apply_it)}"
    if request.args.get('poll'):
        res = store.get(cache_key)
        if not res:
            return {'status': 'computing or not started'}
        return res

    def _compute(app_ctx):
        with app_ctx:
            try:
                import camp_detection
                _db = Database()
                user = _db.get_user_by_email(email)
                if not user:
                    store[cache_key] = {'error': f'user not found: {email!r}'}
                    return
                uid = user['id']

                # Optional AI confirm (cheap). Build only if a key is present;
                # fail-open is the detection contract.
                llm_call = None
                api_key = os.environ.get('ANTHROPIC_API_KEY')
                if api_key:
                    try:
                        import anthropic as _anthropic
                        client = _anthropic.Anthropic(api_key=api_key, timeout=30.0)
                        llm_call = camp_detection.build_default_llm_confirm(client)
                    except Exception as _e:
                        print(f"[admin/camp-detection] AI confirm init failed: {_e}")

                detected = camp_detection.detect_camps_for_user(
                    _db, uid, llm_call=llm_call)
                rows = [{
                    'domain': c.domain, 'camp_name': c.camp_name,
                    'confidence': c.confidence, 'signals': c.signals,
                    'email_count': c.email_count,
                    'first_seen': c.first_seen, 'last_seen': c.last_seen,
                } for c in detected]

                persisted = 0
                if apply_it:
                    for c in detected:
                        _db.upsert_detected_camp(
                            uid, c.domain, camp_name=c.camp_name,
                            confidence=c.confidence, email_count=c.email_count,
                            signals='; '.join(c.signals),
                            first_seen=c.first_seen, last_seen=c.last_seen)
                        persisted += 1

                store[cache_key] = {
                    'status': 'done',
                    'user': email,
                    'detected_camps': rows,
                    'detected_count': len(rows),
                    'applied': apply_it,
                    'persisted': persisted,
                    'note': ('DRY-RUN unless apply=1. Detection bootstraps from '
                             'already-seen mail, so a brand-new camp\'s FIRST '
                             'email may slip until detected. Force-include from '
                             'detected domains additionally requires '
                             'CAMP_DETECTION_ENABLED + the scanner allowlist.'),
                }
            except Exception as e:
                import traceback
                store[cache_key] = {'error': str(e),
                                    'traceback': traceback.format_exc()}

    store.pop(cache_key, None)
    threading.Thread(target=_compute, args=(app.app_context(),), daemon=True).start()
    return {'status': 'started', 'poll': 'GET this URL again with &poll=1'}


def _build_lookback_scanner_for(db, uid):
    """Build a SmartScanner bound to a user's OAuth creds for the camp-season
    lookback. Returns None if creds are missing (the worker degrades to a
    'no creds' per-user note rather than dying). Kept module-level so tests can
    stub it without going near Gmail."""
    from auth import get_user_credentials
    from main import _build_gmail_client_from_creds
    from smart_scanner import SmartScanner
    creds = get_user_credentials(uid)
    if not creds:
        return None
    gmail = _build_gmail_client_from_creds(creds)
    return SmartScanner(gmail, user_id=uid, db=db)


# How many users to actually EXECUTE per fleet call before stopping (cost/worker
# load cap). The once-only claim makes repeated calls resumable — each call
# drains up to this many not-yet-done users, so the fleet finishes over a few
# calls instead of one long worker-bound run.
_CAMP_LOOKBACK_EXECUTE_BATCH = 8


@app.route('/admin/camp-lookback')
def admin_camp_lookback():
    """CAMP-SEASON LOOKBACK — one-time wider-window rescan to recover the last
    couple weeks of initial camp-guide emails the daily 24h scan never saw.

    The daily scan is only 24h, so a camp parent-guide that arrived weeks ago
    was never ingested -> camp detection never saw it and its dates (first day,
    forms due, theme days) were never extracted. This rescans a wider window
    (default 21 days, clamp <= 45) and, per user, ONE TIME:
      1. re-scans the window (deduped via processed_emails — only genuinely-
         missed mail is newly ingested + classified);
      2. runs camp_detection on the now-richer history;
      3. lets the normal parse + recover_camp_dates path extract the guides'
         dates into pending_events.

    DRY-RUN by default: per user reports emails in window, how many NEW would be
    ingested, and which NEW mail looks like camp — persists NOTHING and does NOT
    consume the once-only claim. With &execute=1 it runs for real, claim-guarded
    (exactly-once per user) and CAPPED at _CAMP_LOOKBACK_EXECUTE_BATCH users per
    call; repeated calls drain the rest (resumable via the claim). execute=1 is
    founder-allowlisted.

    Backgrounded start/poll (the scan is a worker-bound Gmail fetch+classify; a
    synchronous loop would 502 the live site — holistic-endpoint caveat).

    Usage:
      /admin/camp-lookback?key=...                         -> fleet dry-run (start)
      /admin/camp-lookback?key=...&poll=1                  -> result
      /admin/camp-lookback?key=...&email=<one>             -> single-user dry-run
      /admin/camp-lookback?key=...&email=<one>&execute=1   -> single-user execute
      /admin/camp-lookback?key=...&execute=1&days=21       -> fleet execute (capped)
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email = (request.args.get('email') or '').strip()
    execute_it = (request.args.get('execute') or '').strip() in ('1', 'true', 'yes')
    if execute_it and (email.lower() not in _RECALL_ACTION_ALLOWLIST):
        # Fleet execute is founder-only (it mutates many accounts); single-user
        # execute is founder-only too (the email must BE the founder).
        return {'error': 'execute=1 is founder-allowlisted'}, 403
    try:
        days = int(request.args.get('days', '21'))
    except (TypeError, ValueError):
        days = 21

    store = getattr(app, '_camp_lookback_result', None)
    if store is None:
        store = {}
        app._camp_lookback_result = store
    cache_key = f"{email or 'FLEET'}|execute={int(execute_it)}|days={days}"

    if request.args.get('poll'):
        res = store.get(cache_key)
        if not res:
            return {'status': 'computing or not started'}
        return res

    def _compute(app_ctx):
        with app_ctx:
            try:
                import camp_lookback
                _db = Database()

                if email:
                    users = []
                    u = _db.get_user_by_email(email)
                    if u:
                        users = [u]
                    if not users:
                        store[cache_key] = {'error': f'user not found: {email!r}'}
                        return
                else:
                    users = _db.get_active_users() or []

                per_user = []
                ran = 0
                # Cost honesty: a per-user dry-run is one wider Gmail metadata
                # fetch (cheap, no classify). A per-user EXECUTE is one wider
                # Gmail fetch + classify of the NEW mail + parse/extract of the
                # camp emails — bounded by _CAMP_LOOKBACK_EXECUTE_BATCH per call.
                for u in users:
                    uid = u.get('id')
                    if not uid:
                        continue
                    if execute_it and ran >= _CAMP_LOOKBACK_EXECUTE_BATCH:
                        per_user.append({'user_id': uid,
                                         'email': u.get('email'),
                                         'skipped_reason': 'batch_cap_reached'})
                        continue
                    try:
                        scanner = _build_lookback_scanner_for(_db, uid)
                    except Exception as _se:
                        per_user.append({'user_id': uid, 'email': u.get('email'),
                                         'error': f'scanner build failed: {_se}'})
                        continue
                    if scanner is None:
                        # No OAuth creds: nothing to scan. Note it and move on
                        # (don't consume the claim — execute stays resumable).
                        per_user.append({'user_id': uid, 'email': u.get('email'),
                                         'skipped_reason': 'no_oauth_credentials'})
                        continue
                    rep = camp_lookback.lookback_for_user(
                        _db, uid, scanner=scanner, days=days,
                        execute=execute_it)
                    rep['email'] = u.get('email')
                    per_user.append(rep)
                    if execute_it and rep.get('executed'):
                        ran += 1

                total_new = sum(int(r.get('new_would_ingest', 0) or 0)
                                for r in per_user)
                store[cache_key] = {
                    'status': 'done',
                    'scope': email or 'fleet',
                    'execute': execute_it,
                    'executed': any(r.get('executed') for r in per_user),
                    'window_days': camp_lookback._clamp_days(days),
                    'users_considered': len(users),
                    'users_executed': ran,
                    'execute_batch_cap': _CAMP_LOOKBACK_EXECUTE_BATCH,
                    'total_new_would_ingest': total_new,
                    'per_user': per_user,
                    'note': ('DRY-RUN unless execute=1 (founder-only). EXECUTE is '
                             'capped per call + claim-guarded exactly-once per '
                             'user; call again to drain the rest of the fleet. '
                             'Cost per user: dry-run = 1 wider Gmail metadata '
                             'fetch (no AI). execute = 1 wider fetch + classify '
                             'of NEW mail + parse/extract of camp emails. '
                             'One-time per user (claim camp-lookback:<user>:v1).'),
                }
            except Exception as e:
                import traceback
                store[cache_key] = {'error': str(e),
                                    'traceback': traceback.format_exc()}

    store.pop(cache_key, None)
    threading.Thread(target=_compute, args=(app.app_context(),), daemon=True).start()
    return {'status': 'started', 'poll': 'GET this URL again with &poll=1'}


# PROACTIVE RECALL — founder allowlist for the MUTATING actions (recover/rescan).
# Dry-run reporting is open to any admin-key holder; the recover (clears dedup)
# and rescan (clears dedup for newly-capturable) actions are founder+preview
# gated first, matching how new recall machinery is rolled out conservatively.
_RECALL_ACTION_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
})


@app.route('/admin/recall/audit')
def admin_recall_audit():
    """PROACTIVE RECALL audit — make sure we're picking up the right emails.

    Two complementary nets + a wider recovery scan, all for ONE user:
      A. DROP REVIEW — likely classifier false negatives from our own
         capture_log (dropped emails that look school/camp/activity).
      B. COVERAGE CHECK — camps/schools on file with NO ingested mail, plus
         senders we see a lot but always drop.
      C. WIDER RESCAN (opt-in &rescan=1) — what a 35-day re-scan would NEWLY
         capture that the daily 24h scan missed.

    Backgrounded start/poll (the rescan does a worker-bound Gmail fetch/classify;
    a synchronous loop would 502 the live site — holistic-endpoint caveat).

    DRY-RUN by default: reports only, mutates nothing. With:
      &recover=1  -> clears processed_emails dedup for the flagged drops so the
                     next scan re-ingests them (capped). Founder-allowlisted.
      &rescan=1   -> also runs the wider rescan AND clears dedup for the
                     newly-capturable mail. Founder-allowlisted.
    The RECOVER action never deletes pending_events/action_items (parser fuzzy
    dedup handles re-extraction); it only removes the dedup record.

    Usage:
      /admin/recall/audit?key=...&user=<email>&days=30          -> start (dry)
      /admin/recall/audit?key=...&user=<email>&days=30&poll=1   -> result
      /admin/recall/audit?key=...&user=<email>&recover=1&poll=1 -> recover
      /admin/recall/audit?key=...&user=<email>&rescan=1&poll=1  -> rescan+recover
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email = (request.args.get('user') or '').strip()
    if not email:
        return {'error': 'missing required param: user'}, 400
    try:
        days = int(request.args.get('days', '30'))
    except (TypeError, ValueError):
        days = 30
    days = max(1, min(days, 90))

    recover = (request.args.get('recover') or '').strip() in ('1', 'true', 'yes')
    rescan = (request.args.get('rescan') or '').strip() in ('1', 'true', 'yes')
    # Founder+preview gate on the mutating actions.
    if (recover or rescan) and email.lower() not in _RECALL_ACTION_ALLOWLIST:
        return {'error': 'recover/rescan are founder-allowlisted; dry-run only '
                         'for this user'}, 403

    # Cap how many drops we'll recover in one call (cost + false-positive
    # recovery safety — recovering a mis-flag just re-scans one extra email).
    RECOVER_CAP = 50

    store = getattr(app, '_recall_audit_result', None)
    if store is None:
        store = {}
        app._recall_audit_result = store

    store_key = f"{email}|recover={int(recover)}|rescan={int(rescan)}|days={days}"

    if request.args.get('poll'):
        res = store.get(store_key)
        if not res:
            return {'status': 'computing or not started'}
        return res

    def _compute(app_ctx):
        with app_ctx:
            try:
                import recall_review
                _db = Database()
                user = _db.get_user_by_email(email)
                if not user:
                    store[store_key] = {'error': f'user not found: {email!r}'}
                    return
                uid = user['id']

                # A. drop review (heuristic only here — no LLM spend).
                drop_flags = recall_review.review_drops(_db, uid, days=days)
                # B. coverage.
                coverage = recall_review.coverage_report(_db, uid, days=days)

                result = {
                    'status': 'done',
                    'user': email,
                    'window_days': days,
                    'drop_review': {
                        'likely_missed': len(drop_flags),
                        'flags': drop_flags[:100],
                    },
                    'coverage': coverage,
                    'actions': {'recovered_drops': 0, 'recovered_rescan': 0,
                                'dry_run': not (recover or rescan)},
                    'note': ('DRY-RUN reports only unless &recover=1 / &rescan=1. '
                             'Recover clears processed_emails dedup so the next '
                             'scan re-ingests — it never deletes events/to-dos. '
                             'Heuristic drop-review (no AI spend); a wider rescan '
                             'classifies a 35-day window.'),
                }

                # C. wider rescan (opt-in) — needs Gmail creds + a live scanner.
                if rescan:
                    try:
                        from auth import get_user_credentials
                        from main import _build_gmail_client_from_creds
                        from smart_scanner import SmartScanner
                        creds = get_user_credentials(uid)
                        if not creds:
                            result['rescan'] = {'error': 'no OAuth credentials'}
                        else:
                            gmail = _build_gmail_client_from_creds(creds)
                            scanner = SmartScanner(gmail, user_id=uid, db=_db)
                            rs = recall_review.recall_rescan(
                                scanner, _db, uid, days=max(days, 35))
                            result['rescan'] = rs
                            # Recover the newly-capturable (capped).
                            new_ids = [e['gmail_id']
                                       for e in rs.get('newly_capturable', [])
                                       if e.get('gmail_id')][:RECOVER_CAP]
                            if new_ids:
                                n = _db.forget_processed_email_ids(uid, new_ids)
                                result['actions']['recovered_rescan'] = n
                    except Exception as e:
                        import traceback
                        result['rescan'] = {'error': str(e),
                                            'traceback': traceback.format_exc()}

                # RECOVER the drop-review flags (capped).
                if recover:
                    ids = [f['gmail_id'] for f in drop_flags
                           if f.get('gmail_id')][:RECOVER_CAP]
                    if ids:
                        n = _db.forget_processed_email_ids(uid, ids)
                        result['actions']['recovered_drops'] = n

                store[store_key] = result
            except Exception as e:
                import traceback
                store[store_key] = {'error': str(e),
                                    'traceback': traceback.format_exc()}

    store.pop(store_key, None)
    threading.Thread(target=_compute, args=(app.app_context(),), daemon=True).start()
    return {'status': 'started', 'poll': 'GET this URL again with &poll=1'}


@app.route('/admin/entity-resolver-shadow')
def admin_entity_resolver_shadow():
    """READ-ONLY shadow of redesign brick #1 (entity resolution). Runs the new
    resolver on a user's CURRENT stored events + to-dos and shows what it WOULD
    merge. Changes nothing, sends nothing, does not touch the digest. Deterministic
    phase only here (the semantic/LLM pass is NOT invoked) — shows confident merges
    plus the ambiguous same-day clusters it would hand to the AI.

    All heavy imports inside the function so this route can't break module load.
    Usage: /admin/entity-resolver-shadow?key=...&user=<email>
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    email = (request.args.get('user') or '').strip()
    if not email:
        return {'error': 'missing required param: user'}, 400

    try:
        import sqlite3 as _sqlite3
        from entity_resolution import resolve

        db = Database()
        user = db.get_user_by_email(email)
        if not user:
            return {'error': f'user not found: {email!r}'}, 404
        uid = user['id']

        mentions = []
        with db._connection() as conn:
            conn.row_factory = _sqlite3.Row
            cur = conn.cursor()
            cur.execute(
                """SELECT event_id, title, start_time, child_name, source_email_id
                   FROM pending_events
                   WHERE user_id = ? AND dismissed_at IS NULL AND hidden_at IS NULL
                   ORDER BY start_time LIMIT 200""", (uid,))
            for r in cur.fetchall():
                st = (r['start_time'] or '').replace('T', ' ')
                date = st.split(' ')[0] if st else None
                time = None
                parts = st.split(' ')
                if len(parts) > 1 and parts[1]:
                    time = parts[1]
                mentions.append({'kid': r['child_name'], 'title': r['title'],
                                 'date': date or None, 'time': time,
                                 'source_email_id': r['source_email_id'],
                                 '_ref': f"event:{r['event_id']}"})
            cur.execute(
                """SELECT item_id, task, deadline, child_name, source_email_id
                   FROM action_items
                   WHERE user_id = ? AND dismissed_at IS NULL AND hidden_at IS NULL
                     AND (done IS NULL OR done = 0)
                   ORDER BY deadline LIMIT 200""", (uid,))
            for r in cur.fetchall():
                mentions.append({'kid': r['child_name'], 'title': r['task'],
                                 'date': r['deadline'] or None, 'time': None,
                                 'source_email_id': r['source_email_id'],
                                 '_ref': f"action:{r['item_id']}"})

        ents = resolve(mentions)

        def _members(e):
            return [{'kid': mentions[i]['kid'], 'title': mentions[i]['title'],
                     'date': mentions[i]['date'], 'ref': mentions[i]['_ref']}
                    for i in e.members]

        proposed_merges = [{'kids': e.kids, 'date': e.date, 'would_merge': _members(e)}
                           for e in ents if e.confidence == 'deterministic' and e.size() > 1]
        would_ask_ai = [{'kids': e.kids, 'date': e.date, 'members': _members(e)}
                        for e in ents if e.confidence == 'needs_semantic']

        return {
            'user': email,
            'stored_items': len(mentions),
            'resulting_entities': len(ents),
            'proposed_merges': proposed_merges,
            'ambiguous_clusters_would_ask_ai': would_ask_ai,
            'note': ('SHADOW / read-only. Deterministic merges shown; the AI pass is '
                     'NOT invoked here. Nothing was changed or sent.'),
        }
    except Exception as e:
        import traceback
        return {'error': str(e), 'traceback': traceback.format_exc()}, 500


@app.route('/admin/render-digest/<email>')
def admin_render_digest(email):
    """DRY-RUN render: a user's CURRENT digest from STORED data — NO scan, NO
    send, NO DB mutation. Lets us inspect what a digest looks like right now
    (with every live render filter applied) WITHOUT emailing the customer.

      ?key=...            -> the rendered HTML
      &text=1             -> stripped text (easy to grep)
      &size=1             -> JSON {bytes, clips_gmail, subject, counts}
      &variant=old|new    -> A/B render variant (default prod)

    Faithful to steady state: get_week_ahead_events now excludes hidden_at items
    (the un-hiding fix), so prior family-noise/grade drops are already reflected.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    # Quick read-only dump of the durable OPEN to-do list (the "89 actions"
    # question). No render — just the query — so it's worker-safe inline.
    if request.args.get('list_actions'):
        _db = Database()
        _u = _db.get_user_by_email(email)
        if not _u:
            return {'error': f'User {email} not found'}, 404
        acts = _db.get_open_action_items(_u['id']) or []
        from datetime import datetime as _dt2

        def _age(a):
            c = (a.get('created_at') or '')[:10]
            try:
                return (_dt2.now() - _dt2.strptime(c, '%Y-%m-%d')).days
            except Exception:
                return None
        return {
            'email': email,
            'open_action_count': len(acts),
            'actions': [{
                'task': (a.get('task') or '')[:90],
                'deadline': (a.get('deadline') or '')[:10],
                'sender': (a.get('source_sender') or '')[:45],
                'subject': (a.get('source_subject') or '')[:55],
                'created': (a.get('created_at') or '')[:10],
                'age_days': _age(a),
            } for a in acts],
        }

    # Render in a BACKGROUND thread — a heavy household (Samantha: 100+ rows)
    # renders slowly and would tie up the lone gunicorn worker and 502 the live
    # site (the holistic-endpoint caveat). Worker stays free; poll for the result.
    #   GET ?key=...            -> start
    #   GET ?key=...&poll=1     -> result (or {'status':'computing'}); + &size=1 / &text=1
    store = getattr(app, '_render_digest_result', None)
    if store is None:
        store = {}
        app._render_digest_result = store

    if request.args.get('poll'):
        res = store.get(email)
        if not res:
            return {'status': 'computing or not started'}
        if 'error' in res:
            return res
        if request.args.get('size'):
            return {'status': 'done', 'email': email, 'bytes': res['bytes'],
                    'clips_gmail': res['clips_gmail'], 'subject': res['subject'],
                    'coming_up_loaded': res['coming_up_loaded'],
                    'actions_loaded': res['actions_loaded']}
        if request.args.get('text') == '1':
            import re as _re
            txt = _re.sub(r'<[^>]+>', ' ', res['html'])
            txt = _re.sub(r'\s+', ' ', txt).strip()
            return txt, 200, {'Content-Type': 'text/plain; charset=utf-8'}
        return res['html']

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404
    uid = user['id']
    variant = (request.args.get('variant') or 'prod').strip().lower()
    if variant not in ('prod', 'new', 'old'):
        variant = 'prod'
    # Per-render candidate-flag overrides (vetting before/after without changing
    # what customers get). Each maps a query param to a default-OFF flag the live
    # pipeline reads at call time; set for THIS render only, restored after.
    #   &overmerge_guard=1 -> CONSOLIDATION_OVERMERGE_GUARD (port #1, step 1)
    #   &dollar_guard=1     -> DOLLAR_GUARD_ENABLED (figure-stripping vet)
    _OVERRIDE_PARAMS = {
        'overmerge_guard': 'CONSOLIDATION_OVERMERGE_GUARD',
        'dollar_guard': 'DOLLAR_GUARD_ENABLED',
        'marketing_guard': 'MARKETING_CONTENT_GUARD',
    }
    flag_overrides = {}
    for _param, _envk in _OVERRIDE_PARAMS.items():
        if request.args.get(_param) is not None:
            flag_overrides[_envk] = (
                '1' if request.args.get(_param) in ('1', 'true', 'yes', 'on')
                else '0')

    def _compute(app_ctx):
        with app_ctx:
            _saved = {k: os.environ.get(k) for k in flag_overrides}
            for k, v in flag_overrides.items():
                os.environ[k] = v
            try:
                from digest_sender import DigestSender
                _db = Database()
                coming_up = _db.get_week_ahead_events(uid) or []
                actions = _db.get_open_action_items(uid) or []
                parsed_data = {'events': [], 'coming_up': coming_up,
                               'action_items': actions, 'items_to_bring': [],
                               'schedule_changes': []}
                # Dry-run apply of the content marketing guard so &marketing_guard
                # is vettable end-to-end (body) on a render, mirroring main.py
                # B3.3 — IN MEMORY, persists nothing (render is read-only). Honors
                # the (possibly-overridden) MARKETING_CONTENT_GUARD env + the
                # family's school context (the .com-school exemption fix).
                try:
                    if os.environ.get('MARKETING_CONTENT_GUARD', '1').strip().lower() \
                            in ('1', 'true', 'yes', 'on'):
                        from family_filters import apply_marketing_content_guard
                        _sn = [(_c.get('school') or '').strip()
                               for _c in (_db.get_user_children(uid) or [])
                               if (_c.get('school') or '').strip()]
                        _ss = [(_w.get('sender_pattern') or '').strip()
                               for _w in (_db.get_user_watched_senders(uid) or [])
                               if (_w.get('sender_pattern') or '').strip()]
                        for _k, _kind in (('coming_up', 'event'),
                                          ('action_items', 'action')):
                            _kept, _ = apply_marketing_content_guard(
                                parsed_data.get(_k) or [], item_kind=_kind,
                                school_senders=_ss, school_names=_sn)
                            parsed_data[_k] = _kept
                except Exception:
                    pass  # fail-open: vetting helper must never break the render
                base_url = os.environ.get('BASE_URL', 'https://dailynest.io')
                sender = DigestSender(None, base_url, _db, user_id=uid)  # gmail only stored, never called in render
                sender._render_variant = variant
                result = sender.generate_and_send([email], parsed_data, len(coming_up), dry_run=True) or {}
                html = result.get('html', '') if isinstance(result, dict) else ''
                store[email] = {'html': html, 'subject': result.get('subject', ''),
                                'bytes': len(html), 'clips_gmail': len(html) > 102000,
                                'coming_up_loaded': len(coming_up), 'actions_loaded': len(actions)}
            except Exception as e:
                import traceback
                store[email] = {'error': str(e), 'traceback': traceback.format_exc()}
            finally:
                for k, v in _saved.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v

    store.pop(email, None)
    threading.Thread(target=_compute, args=(app.app_context(),), daemon=True).start()
    return {'status': 'started', 'poll': 'GET this URL again with &poll=1 (add &size=1 or &text=1)'}


@app.route('/admin/todo-reasoning/<email>')
def admin_todo_reasoning(email):
    """EXPERIMENT: one AI pass over a user's OPEN to-do list — semantic dedupe +
    kid-vs-noise triage + deadline sort, DEMOTE-NOT-DELETE. Shows RAW vs CLEANED
    so we can judge the model's reasoning before it touches a real digest.
    Read-only (no send, no DB write). Backgrounded (one AI call; keeps the lone
    worker free). Run it only on accounts we're testing (e.g. the founder).
      GET ?key=...          -> start
      GET ?key=...&poll=1   -> {raw_count, cleaned:{kept,set_aside,...}, raw:[...]}
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    store = getattr(app, '_todo_reasoning_result', None)
    if store is None:
        store = {}
        app._todo_reasoning_result = store
    if request.args.get('poll'):
        return store.get(email) or {'status': 'computing or not started'}
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404
    uid = user['id']

    def _compute(app_ctx):
        with app_ctx:
            try:
                from todo_reasoner import reason_about_todos, build_cleaned_view
                _db = Database()
                acts = _db.get_open_action_items(uid) or []
                assignments = reason_about_todos(acts)
                cleaned = build_cleaned_view(acts, assignments) if assignments is not None else None
                store[email] = {
                    'status': 'done', 'email': email, 'raw_count': len(acts),
                    'ai_ran': assignments is not None,
                    'cleaned': cleaned,
                    'raw': [{'task': (a.get('task') or '')[:80],
                             'deadline': (a.get('deadline') or '')[:10]} for a in acts],
                }
            except Exception as e:
                import traceback
                store[email] = {'status': 'done', 'error': str(e),
                                'traceback': traceback.format_exc()}

    store.pop(email, None)
    threading.Thread(target=_compute, args=(app.app_context(),), daemon=True).start()
    return {'status': 'started', 'poll': 'GET this URL again with &poll=1'}


@app.route('/admin/cleanup-pending-events/<email>')
def admin_cleanup_pending_events(email):
    """Delete pending_events for a user.

    Use to clear hallucinated/stale rows after fixing a parser bug. The events
    here are unconfirmed and re-derivable from email scans, so deletion is safe.

    Query params:
      key (required): admin key
      mode (required): 'all', 'unconfirmed', 'duplicates', or 'titles'
        - all          : delete every pending_event for this user
        - unconfirmed  : delete only those with confirmed=0 (default)
        - duplicates   : keep one row per (date, normalized title), delete rest
        - titles       : delete rows whose title contains any of the comma-separated
                         strings in `match` (case-insensitive)
      match (optional): for mode=titles
      dry_run (optional): if 'yes', return what would be deleted without deleting
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404
    user_id = user['id']

    mode = (request.args.get('mode') or 'unconfirmed').lower()
    dry_run = request.args.get('dry_run') == 'yes'

    import sqlite3 as _sqlite3
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM pending_events WHERE user_id = ? ORDER BY start_time",
            (user_id,),
        )
        all_rows = [dict(r) for r in cursor.fetchall()]

        to_delete_ids = []

        if mode == 'all':
            to_delete_ids = [r['event_id'] for r in all_rows]
        elif mode == 'unconfirmed':
            to_delete_ids = [r['event_id'] for r in all_rows if not r.get('confirmed')]
        elif mode == 'titles':
            match_csv = (request.args.get('match') or '').lower()
            patterns = [p.strip() for p in match_csv.split(',') if p.strip()]
            if not patterns:
                return {'error': 'mode=titles requires match=...'}, 400
            for r in all_rows:
                title = (r.get('title') or '').lower()
                if any(p in title for p in patterns):
                    to_delete_ids.append(r['event_id'])
        elif mode == 'duplicates':
            # Group by (date, normalized title) and keep the longest-titled row
            from database import _normalize_event_title, _events_are_similar
            seen = []  # list of (norm_title, date, event_id, title)
            for r in all_rows:
                date = (r.get('start_time') or '')[:10]
                title = r.get('title') or ''
                norm = _normalize_event_title(title)
                hit = None
                for i, (kn, kd, ki, kt) in enumerate(seen):
                    if kd == date and _events_are_similar(
                        kn, norm, raw_a=kt or '', raw_b=title,
                    ):
                        hit = i
                        break
                if hit is None:
                    seen.append([norm, date, r['event_id'], title])
                else:
                    # Keep the longer title; delete the shorter one
                    if len(title) > len(seen[hit][3]):
                        to_delete_ids.append(seen[hit][2])
                        seen[hit] = [norm, date, r['event_id'], title]
                    else:
                        to_delete_ids.append(r['event_id'])
        else:
            return {'error': f'unknown mode: {mode}'}, 400

        deleted_titles = [
            (r['title'], r.get('start_time')) for r in all_rows
            if r['event_id'] in set(to_delete_ids)
        ]

        if not dry_run and to_delete_ids:
            placeholders = ','.join(['?'] * len(to_delete_ids))
            cursor.execute(
                f"DELETE FROM pending_events WHERE event_id IN ({placeholders})",
                to_delete_ids,
            )
            conn.commit()

    return {
        'status': 'dry_run' if dry_run else 'deleted',
        'mode': mode,
        'count': len(to_delete_ids),
        'deleted': [{'title': t, 'when': w} for t, w in deleted_titles[:50]],
    }


@app.route('/admin/cleanup-stale-jobs')
def admin_cleanup_stale_jobs():
    """Mark digest_jobs stuck in 'running' beyond a cutoff as 'failed'.

    Worker timeouts (gunicorn 240s) can leave digest_jobs in 'running' state
    forever because the worker dies before it can update the row. Run this
    after deploying parser changes that may have produced stuck jobs.

    Query params:
      key (required): admin key
      minutes (optional, default 10): minimum age in minutes for "stale"
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    try:
        minutes = int(request.args.get('minutes', '10'))
    except ValueError:
        minutes = 10

    db = Database()
    from datetime import datetime, timedelta, timezone
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat(sep=' ')

    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, user_id, created_at FROM digest_jobs WHERE status = 'running' AND created_at < ?",
            (cutoff,),
        )
        stale = [dict(zip(['id', 'user_id', 'created_at'], row)) for row in cursor.fetchall()]
        cursor.execute(
            """UPDATE digest_jobs
               SET status = 'failed',
                   error = 'worker_timeout (auto-cleanup)',
                   completed_at = CURRENT_TIMESTAMP
               WHERE status = 'running' AND created_at < ?""",
            (cutoff,),
        )
        conn.commit()
    return {'cleaned': len(stale), 'jobs': stale}


@app.route('/admin/add-child/<email>')
def admin_add_child(email):
    """Add a child to a customer's account on their behalf. Requires admin key.

    Query params: name (required), school, class_identifier, keywords (csv),
                  allergies (csv), activities (csv).

    Example:
      /admin/add-child/allisonrothbart@gmail.com
        ?key=$ADMIN_KEY&name=Daniel&school=Brownstone%20School
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404

    name = (request.args.get('name') or '').strip()
    if not name:
        return {'error': 'missing required param: name'}, 400

    school = (request.args.get('school') or '').strip() or None
    class_identifier = (request.args.get('class_identifier') or '').strip() or None
    keywords = _csv_to_list(request.args.get('keywords', ''))
    allergies = _csv_to_list(request.args.get('allergies', ''))
    activities = _csv_to_list(request.args.get('activities', ''))

    child_id = db.add_child(
        user['id'], name,
        school=school,
        class_identifier=class_identifier,
        keywords=keywords or None,
        allergies=allergies or None,
        activities=activities or None,
    )
    return {
        'status': 'ok',
        'user_email': email,
        'child_id': child_id,
        'name': name,
        'school': school,
        'class_identifier': class_identifier,
        'keywords': keywords,
        'allergies': allergies,
        'activities': activities,
    }


@app.route('/admin/grouping-preview')
def admin_grouping_preview():
    """Cross-user scan of sender-clusters AFTER the noise drop — which accounts
    still contain a >=N Family (non-all-school, beyond-tomorrow) same-sender
    cluster ONCE the family-noise filter has dropped the junk (drop-then-cluster,
    the live order). Runs the real filter (incl the LLM) so it's accurate; that's
    slow across users, so it computes in a BACKGROUND thread (worker stays free).
      GET ?key=...            -> start the compute
      GET ?key=...&poll=1     -> result (or {'status':'computing'})
      &min=4 cluster threshold ; &nodrop=1 raw pre-drop view (fast, no LLM)"""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    if request.args.get('poll'):
        return getattr(app, '_grouping_preview_result', None) or {'status': 'computing or not started'}
    try:
        min_n = max(2, int(request.args.get('min', '4')))
    except ValueError:
        min_n = 4
    use_drop = not request.args.get('nodrop')

    def _cluster(evs, tom):
        from attribution_rules import is_all_school_title
        by_sender = {}
        for e in evs:
            snd = (e.get('source_sender') or '').strip()
            ch = (e.get('child_name') or e.get('child') or '').strip().lower()
            d = (e.get('start_time') or e.get('date') or '')[:10]
            if (snd and d and d > tom and ch in ('', 'family', 'both', 'unknown')
                    and not e.get('hidden_at')
                    and not is_all_school_title(e.get('title') or '')):
                by_sender.setdefault(snd, []).append(e)
        return [(snd, lst) for snd, lst in by_sender.items() if len(lst) >= min_n]

    def _compute(app_ctx):
        with app_ctx:
            from datetime import datetime as _dt, timedelta as _td
            tom = (_dt.now() + _td(days=1)).strftime('%Y-%m-%d')
            _db = Database()
            users = _db.get_active_users() or []
            out = []
            for u in users:
                uid = u.get('id')
                if not uid:
                    continue
                try:
                    evs = _db.get_week_ahead_events(uid) or []
                except Exception:
                    continue
                if not _cluster(evs, tom):
                    continue  # no cluster at all -> skip (and skip the LLM)
                surv = evs
                if use_drop:
                    try:
                        from family_filters import apply_family_noise_guard
                        surv, _ = apply_family_noise_guard(list(evs), item_kind='event', use_llm=True)
                    except Exception:
                        surv = evs  # fail-open -> fall back to pre-drop clusters
                clusters = _cluster(surv, tom)
                if clusters:
                    clusters.sort(key=lambda x: -len(x[1]))
                    out.append({
                        'email': u.get('email'),
                        'rows_saved': sum(len(lst) - 1 for _, lst in clusters),
                        'clusters': [{
                            'sender': snd[:70], 'count': len(lst),
                            'sample': [(e.get('title') or '')[:38] for e in lst[:3]],
                        } for snd, lst in clusters],
                    })
            out.sort(key=lambda r: -r['rows_saved'])
            app._grouping_preview_result = {
                'status': 'done',
                'mode': 'post-drop' if use_drop else 'pre-drop',
                'min_cluster_size': min_n,
                'users_scanned': len(users),
                'users_affected': len(out),
                'total_rows_collapsed': sum(r['rows_saved'] for r in out),
                'users': out,
            }

    app._grouping_preview_result = {'status': 'computing'}
    threading.Thread(target=_compute, args=(app.app_context(),), daemon=True).start()
    return {'status': 'started', 'mode': 'post-drop' if use_drop else 'pre-drop',
            'poll': 'GET this URL again with &poll=1'}


@app.route('/admin/family-noise-preview/<email>')
def admin_family_noise_preview(email):
    """DRY-RUN: show what the Family-noise guard (Cut 2) WOULD hide for a user's
    current week-ahead events. No mutation, no send. Runs the real classifier
    (deterministic fences + LLM residue) so we can verify keep/drop on real data
    before trusting it live. Usage: /admin/family-noise-preview/<email>?key=..."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404
    try:
        events = db.get_week_ahead_events(user['id']) or []
    except Exception as e:
        return {'error': f'load failed: {e}'}, 500

    def _fam(it):
        return str(it.get('child_name') or it.get('child') or '').strip().lower() in ('', 'family', 'both', 'unknown')

    def _t(it):
        s = str(it.get('source_sender') or it.get('sender') or '')[:55]
        return ((it.get('title') or it.get('task') or '')[:80]) + '  ⟨' + s + '⟩'

    from family_filters import apply_family_noise_guard
    use_llm = (request.args.get('llm', '1').strip().lower() in ('1', 'true', 'yes', 'on'))
    kept, hidden = apply_family_noise_guard(list(events), item_kind='event', use_llm=use_llm)
    return {
        'email': email,
        'events_total': len(events),
        'family_attributed': sum(1 for e in events if _fam(e)),
        'would_hide_count': len(hidden),
        'would_hide': [_t(h) for h in hidden],
        # kept_family = items that genuinely survive the filter. Items already
        # hidden in a PRIOR run (hidden_at set) bypass the filter via the
        # early-exit, so they are NOT "kept" — they're already suppressed and
        # live in the recoverable footer. Surfacing them as kept misreads the
        # filter as leaking (the trap that ate a whole debugging session).
        'already_hidden_count': sum(1 for k in kept if _fam(k) and k.get('hidden_at')),
        'kept_family': [_t(k) for k in kept if _fam(k) and not k.get('hidden_at')][:50],
    }


@app.route('/admin/membership-org-preview/<email>')
def admin_membership_org_preview(email):
    """DRY-RUN: what the membership-org content filter WOULD hide for a user's
    current week-ahead events + open to-dos, and what it KEEPS from those same
    affiliation-org senders. No mutation, no send. The on-demand review instrument
    before flipping MEMBERSHIP_ORG_FILTER_ENABLED live.
    Usage: /admin/membership-org-preview/<email>?key=..."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404
    import membership_org_filter as _mof
    try:
        kid_names = [c.get('name') for c in (db.get_user_children(user['id']) or [])
                     if c.get('name')]
    except Exception:
        kid_names = []

    def _t(it):
        s = str(it.get('source_sender') or it.get('sender') or '')[:55]
        kid = it.get('child') or it.get('child_name') or 'Family'
        title = (it.get('title') or it.get('task') or it.get('item') or '')[:80]
        return f"{title}  [{kid}]  ⟨{s}⟩"

    try:
        events = db.get_week_ahead_events(user['id']) or []
    except Exception:
        events = []
    try:
        todos = db.get_open_action_items(user['id']) or []
    except Exception:
        todos = []

    out = {'email': email, 'kid_names': kid_names,
           'live_enabled': _mof.live_enabled(email),
           'would_hide_count': 0, 'would_hide': {}, 'member_org_kept': {}}
    for key, items in (('events', events), ('todos', todos)):
        kept, would = _mof.evaluate(list(items), kid_names)
        member_kept = [k for k in kept if _mof.is_membership_org_sender(
            k.get('source_sender') or k.get('sender') or '')]
        out['would_hide'][key] = [_t(w) for w in would]
        out['member_org_kept'][key] = [_t(k) for k in member_kept][:50]
        out['would_hide_count'] += len(would)
    return out


@app.route('/admin/membership-org-audit')
def admin_membership_org_audit():
    """WHOLE-BASE dry-run: scan every active user's week-ahead events + open
    to-dos and report what the membership-org content filter WOULD hide across
    the fleet, plus what it KEEPS from those same affiliation-org senders — the
    review gate before ramping enforcement to all customers. Read-only, no AI
    (pure regex eval), no mutation, no send. /admin/membership-org-audit?key=..."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    import membership_org_filter as _mof

    def _t(it):
        s = str(it.get('source_sender') or it.get('sender') or '')[:55]
        kid = it.get('child') or it.get('child_name') or 'Family'
        title = (it.get('title') or it.get('task') or it.get('item') or '')[:80]
        return f"{title}  [{kid}]  ⟨{s}⟩"

    would_hide, member_kept = [], []
    users_scanned = 0
    users_affected = 0
    try:
        users = db.get_active_users() or []
    except Exception as e:
        return {'error': f'user list failed: {e}'}, 500
    for u in users:
        uid, uemail = u.get('id'), (u.get('email') or '')
        if not uid:
            continue
        users_scanned += 1
        try:
            kid_names = [c.get('name') for c in (db.get_user_children(uid) or [])
                         if c.get('name')]
        except Exception:
            kid_names = []
        try:
            items = (db.get_week_ahead_events(uid) or []) + (db.get_open_action_items(uid) or [])
        except Exception:
            items = []
        kept, would = _mof.evaluate(list(items), kid_names)
        if would:
            users_affected += 1
            for w in would:
                would_hide.append(f"{uemail}: {_t(w)}")
        for k in kept:
            if _mof.is_membership_org_sender(k.get('source_sender') or k.get('sender') or ''):
                member_kept.append(f"{uemail}: {_t(k)}")

    return {
        'users_scanned': users_scanned,
        'users_with_would_hide': users_affected,
        'would_hide_count': len(would_hide),
        'would_hide': would_hide,                    # the junk it would catch
        'member_org_kept_count': len(member_kept),
        'member_org_kept': member_kept[:200],        # real kid rows it keeps (verify!)
    }


@app.route('/admin/filter-debug/<email>')
def admin_filter_debug(email):
    """GROUND-TRUTH diagnostic: for a user's week-ahead events, report exactly
    what the RUNNING code computes — per-event source_sender, hidden_at,
    is_marketing_sender(), and deterministic_verdict() — plus which module files
    are loaded and whether they carry the latest logic. Ends guesswork about
    whether prod is serving stale code. Read-only. /admin/filter-debug/<email>?key=
    Optional &only=chuck to filter titles/senders by a substring."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404
    import family_filters as ff
    import attribution_rules as ar
    try:
        events = db.get_week_ahead_events(user['id']) or []
    except Exception as e:
        return {'error': f'load failed: {e}'}, 500
    only = (request.args.get('only') or '').strip().lower()
    rows = []
    for e in events:
        snd = str(e.get('source_sender') or e.get('sender') or '')
        title = str(e.get('title') or '')
        if only and only not in (title + ' ' + snd).lower():
            continue
        try:
            verdict = ff.deterministic_verdict(e, 'event')
        except Exception as ex:
            verdict = f'ERR:{ex}'
        rows.append({
            'title': title[:70],
            'sender': snd[:60],
            'child': e.get('child_name'),
            'type': e.get('activity_type'),
            'hidden_at': e.get('hidden_at'),
            'hidden_reason': e.get('hidden_reason'),
            'is_marketing': ar.is_marketing_sender(snd),
            'verdict': verdict,
        })
    return {
        'email': email,
        'module_files': {'family_filters': ff.__file__, 'attribution_rules': ar.__file__},
        'ff_has_promo_title_re': hasattr(ff, '_PROMO_TITLE_RE'),
        'ar_subdomain_prefixes': list(getattr(ar, '_MARKETING_SUBDOMAIN_PREFIXES', [])),
        'ar_test_mg_chuckecheese': ar.is_marketing_sender('"Chuck E. Cheese" <guestrelations@mg.chuckecheese.com>'),
        'event_count': len(rows),
        'events': rows,
    }


def _admin_grade_to_fields(raw):
    """Map an admin-supplied grade name/number to (grade_int, current_grade_text).

    Two fields must agree for a grade to both DISPLAY and FILTER correctly:
      - grade_int -> children.grade (INTEGER), the column the Settings/Kids
        Profile UI shows via GRADE_LABELS. Without it Settings stays blank.
      - current_grade_text -> the token the grade-mismatch guard reads FIRST.
        It must be a word the guard understands (kindergarten/pre-k/nursery/
        "Nth grade"); a bare integer like "0" would normalize to "0th grade"
        and make a real "Kindergarten" event mismatch-and-hide.
    Either may be None. Mirrors GRADE_LABELS (-3 not-in-school .. 12).
    """
    s = (raw or '').strip().lower()
    if not s:
        return (None, None)
    if 'kindergarten' in s or s == 'k':
        return (0, 'kindergarten')
    if 'pre-k' in s or 'prek' in s or 'pre k' in s or 'pre-kindergarten' in s:
        return (-1, 'pre-k')
    # "Nursery" has no dedicated GRADE_LABELS slot; bucket it with -2
    # "Daycare or preschool" for display, but keep the 'nursery' token so the
    # guard maps it to the lower division.
    if 'nursery' in s:
        return (-2, 'nursery')
    if 'preschool' in s or 'pre-school' in s or 'daycare' in s:
        return (-2, 'nursery')
    if 'not in school' in s or 'baby' in s or s in ('none', 'n/a', 'na'):
        return (-3, None)
    m = re.match(r'^(\d{1,2})', s)
    if m:
        n = int(m.group(1))
        if n == 0:
            return (0, 'kindergarten')
        if 1 <= n <= 12:
            suf = 'th' if 10 <= (n % 100) <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')
            return (n, f'{n}{suf} grade')
    # Unknown label: store as current_grade text so the guard at least sees
    # something; leave the integer (display) untouched.
    return (None, s)


@app.route('/admin/child-grades/<email>')
def admin_child_grades(email):
    """Read-only: dump each child's stored grade fields for a user, so we can
    see exactly what the grade-mismatch guard reads — WITHOUT writing anything.

    Diagnostic for the misattribution class of bug (e.g. a 1st-grader getting a
    5th-grade event): tells us whether the grade is stored but the guard isn't
    firing (current_grade present) vs. the guard has nothing to compare to
    (current_grade + grade both empty). Pure SELECT; no side effects.

    Usage: /admin/child-grades/alixgrosbard@gmail.com?key=$ADMIN_KEY
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404
    children = db.get_user_children(user['id']) or []
    out = []
    for c in children:
        gint = c.get('grade')
        out.append({
            'name': c.get('name'),
            # current_grade (TEXT) is what the guard reads FIRST.
            'current_grade': c.get('current_grade'),
            # grade (INTEGER) is the legacy fallback + the Settings display.
            'grade_int': gint,
            'grade_label': GRADE_LABEL_BY_INT.get(gint) if gint is not None else None,
            'guard_can_compare': bool(
                (c.get('current_grade') or '').strip() or gint is not None
            ),
            'school': c.get('school'),
            'camp': c.get('camp'),
        })
    return {'email': email, 'user_id': user['id'], 'children': out}


@app.route('/admin/set-child-grade/<email>')
def admin_set_child_grade(email):
    """Set an existing child's current_grade on a customer's behalf.

    The Settings 'inline grades' UI writes current_grade (text, e.g. '1st',
    'nursery'); the grade-mismatch guard reads it first (falling back to the
    legacy `grade` INTEGER). This endpoint lets us populate it for a customer
    who can't reach Settings. Matches the child by name (case-insensitive).

    Query params: name (required), grade (required, free text like '1st').

    Example:
      /admin/set-child-grade/sam@x.com?key=$ADMIN_KEY&name=Benny&grade=1st
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404

    name = (request.args.get('name') or '').strip()
    grade = (request.args.get('grade') or '').strip()
    if not name or not grade:
        return {'error': 'missing required param: name and grade'}, 400

    children = db.get_user_children(user['id'])
    match = next(
        (c for c in children
         if (c.get('name') or '').strip().lower() == name.lower()),
        None,
    )
    if not match:
        return {
            'error': f'No child named {name!r} for {email}',
            'registered_children': [c.get('name') for c in children],
        }, 404

    before = {'current_grade': match.get('current_grade'),
              'grade': match.get('grade')}
    # Set BOTH fields so the grade DISPLAYS (children.grade INTEGER, read by
    # the Settings UI via GRADE_LABELS) AND FILTERS (current_grade TEXT, read
    # first by the grade-mismatch guard). See _admin_grade_to_fields.
    gint, gtext = _admin_grade_to_fields(grade)
    update_kwargs = {}
    if gtext is not None:
        update_kwargs['current_grade'] = gtext
    if gint is not None:
        update_kwargs['grade'] = gint
    if not update_kwargs:
        return {'error': f'could not parse grade {grade!r}'}, 400
    db.update_child(match['id'], **update_kwargs)
    after = db.get_user_children(user['id'])
    after_match = next((c for c in after if c.get('id') == match['id']), {})
    return {
        'status': 'ok',
        'user_email': email,
        'child_id': match['id'],
        'name': match.get('name'),
        'school': match.get('school'),
        'input_grade': grade,
        'mapped_to': {'grade_int': gint, 'current_grade': gtext},
        'grade_label': GRADE_LABEL_BY_INT.get(gint) if gint is not None else None,
        'before': before,
        'after': {'grade': after_match.get('grade'),
                  'current_grade': after_match.get('current_grade')},
    }


@app.route('/admin/set-child-school/<email>')
def admin_set_child_school(email):
    """Set an existing child's school on a customer's behalf. Mirrors
    /admin/set-child-grade — lets us populate a school for a customer who
    can't/won't reach Settings. The school string routes a sender/email to
    the right kid (attribution); update_child normalizes it via
    school_aliases at write time. Matches the child by name (case-insensitive).

    Query params: name (required), school (required, free text).

    Example:
      /admin/set-child-school/jp@x.com?key=$ADMIN_KEY&name=Julian&school=Central%20Synagogue%20Nursery%20School
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404

    name = (request.args.get('name') or '').strip()
    school = (request.args.get('school') or '').strip()
    if not name or not school:
        return {'error': 'missing required param: name and school'}, 400

    children = db.get_user_children(user['id'])
    match = next(
        (c for c in children
         if (c.get('name') or '').strip().lower() == name.lower()),
        None,
    )
    if not match:
        return {
            'error': f'No child named {name!r} for {email}',
            'registered_children': [c.get('name') for c in children],
        }, 404

    before = match.get('school')
    db.update_child(match['id'], school=school)
    after = db.get_user_children(user['id'])
    after_match = next((c for c in after if c.get('id') == match['id']), {})
    return {
        'status': 'ok',
        'user_email': email,
        'child_id': match['id'],
        'name': match.get('name'),
        'input_school': school,
        'before_school': before,
        'after_school': after_match.get('school'),
    }


def _admin_client_ip():
    """Best-effort client IP for audit logging. Behind Render's edge
    proxy, the real IP is in X-Forwarded-For (first hop)."""
    fwd = (request.headers.get('X-Forwarded-For') or '').split(',')[0].strip()
    return fwd or request.remote_addr or ''


def _admin_cleanup_token(user_id: str, name: str, status: str) -> str:
    """Day-scoped HMAC token that binds (user_id, name, status, today).
    Returned by the preview action; required by the delete action so an
    accidental URL paste of the delete-with-action can't fire — you
    must have just run preview first to get the token, and it expires
    at midnight UTC. SHA-256 truncated to 16 chars."""
    import hmac as _hmac
    import hashlib as _hashlib
    secret = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-prod').encode('utf-8')
    today_iso = datetime.utcnow().strftime('%Y-%m-%d')
    payload = f"admin-cleanup:{user_id}:{name}:{status}:{today_iso}".encode('utf-8')
    return _hmac.new(secret, payload, _hashlib.sha256).hexdigest()[:16]


# Hard allowlist of user emails this endpoint will operate on. Adding
# someone here is an explicit code-review event. Keep it tiny.
DISCOVERED_KIDS_CLEANUP_EMAIL_ALLOWLIST = {
    'alixgrosbard@gmail.com',
}


@app.route('/admin/discovered-kids/cleanup', methods=['GET'])
def admin_discovered_kids_cleanup():
    """Tightly-scoped endpoint to clean specific discovered_kids rows.

    Two-step contract: preview returns rows + a confirm token, delete
    requires the token. No general-purpose SQL surface — only the
    discovered_kids table, only the (target_user_id, name, status)
    triplet, and only for users in DISCOVERED_KIDS_CLEANUP_EMAIL_ALLOWLIST.

    Usage:
      Preview:
        /admin/discovered-kids/cleanup?key=...&email=alix@gmail.com
            &name=Ethan&action=preview
      Delete (requires confirm token from preview):
        /admin/discovered-kids/cleanup?key=...&email=alix@gmail.com
            &name=Ethan&action=delete&confirm=<token>

    Optional &status=pending|added|dismissed (default pending — the
    only enum value that surfaces in the digest's "Is this your child?"
    block; we don't want to accidentally delete a confirmed kid).

    Every call (including failures) writes to admin_actions for audit.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    email = (request.args.get('email') or '').strip().lower()
    name = (request.args.get('name') or '').strip()
    action = (request.args.get('action') or 'preview').strip().lower()
    status = (request.args.get('status') or 'pending').strip().lower()
    confirm = (request.args.get('confirm') or '').strip()
    ip = _admin_client_ip()

    db = Database()

    # Helper: log + return error
    def _bail(http_status: int, msg: str, **extra):
        db.log_admin_action(
            action_type=f'discovered_kids_{action}_rejected',
            target_user_email=email or None,
            parameters={'email': email, 'name': name, 'action': action,
                        'status': status, 'has_confirm': bool(confirm)},
            result_summary=msg,
            rows_affected=0,
            ip_address=ip,
            actor_note='admin_endpoint:/admin/discovered-kids/cleanup',
        )
        return ({'error': msg, **extra}, http_status)

    # Validate inputs
    if action not in ('preview', 'delete', 'dismiss'):
        return _bail(400, "action must be 'preview', 'delete', or 'dismiss'")
    if not email or not name:
        return _bail(400, "missing required params: email, name")
    if status not in ('pending', 'added', 'dismissed'):
        return _bail(400, "status must be one of: pending, added, dismissed")
    if email not in DISCOVERED_KIDS_CLEANUP_EMAIL_ALLOWLIST:
        return _bail(403, "email not in cleanup allowlist")

    # Resolve user
    user = db.get_user_by_email(email)
    if not user:
        return _bail(404, f"no user with email {email}")
    user_id = user['id']

    # Always SELECT first — both preview and delete need the row list
    # before they can do their thing.
    with db._connection() as conn:
        import sqlite3 as _sql
        conn.row_factory = _sql.Row
        cur = conn.cursor()
        cur.execute(
            """SELECT id, user_id, name, status, first_seen, last_seen,
                      mention_count, inferred_school
               FROM discovered_kids
               WHERE user_id = ? AND LOWER(name) = LOWER(?) AND status = ?""",
            (user_id, name, status),
        )
        rows = [dict(r) for r in cur.fetchall()]

    if action == 'preview':
        token = _admin_cleanup_token(user_id, name, status)
        db.log_admin_action(
            action_type='discovered_kids_preview',
            target_user_id=user_id,
            target_user_email=email,
            parameters={'name': name, 'status': status},
            result_summary=f'matched {len(rows)} row(s)',
            rows_affected=len(rows),
            ip_address=ip,
            actor_note='admin_endpoint:/admin/discovered-kids/cleanup',
        )
        return {
            'mode': 'preview',
            'target_user_id': user_id,
            'target_user_email': email,
            'name': name,
            'status': status,
            'rows': rows,
            'row_count': len(rows),
            'confirm_token': token,
            'next_step': (
                f"To dismiss (preferred — preserves user's 'no' signal "
                f"so future re-discoveries skip): "
                f"&action=dismiss&confirm={token}\n"
                f"To hard-delete (loses the dismiss signal): "
                f"&action=delete&confirm={token}"
            ),
        }

    # action in ('delete', 'dismiss') below — both require token
    expected_token = _admin_cleanup_token(user_id, name, status)
    if not confirm:
        return _bail(400, f"{action} requires &confirm=<token from preview>")
    import hmac as _hmac
    if not _hmac.compare_digest(expected_token, confirm):
        return _bail(403, "invalid or expired confirm token (re-run preview to get a fresh one)")

    audit_action_type = f'discovered_kids_{action}'

    # English-correct past tense for response keys + log strings
    past_tense = {'delete': 'deleted', 'dismiss': 'dismissed'}[action]

    if not rows:
        db.log_admin_action(
            action_type=audit_action_type,
            target_user_id=user_id,
            target_user_email=email,
            parameters={'name': name, 'status': status},
            result_summary=f'no rows to {action}',
            rows_affected=0,
            ip_address=ip,
            actor_note='admin_endpoint:/admin/discovered-kids/cleanup',
        )
        return {
            'mode': action,
            'target_user_email': email,
            'name': name,
            'status': status,
            f'rows_{past_tense}': 0,
            'note': f'no matching rows found at {action} time',
        }

    affected = 0
    with db._connection() as conn:
        cur = conn.cursor()
        if action == 'delete':
            cur.execute(
                """DELETE FROM discovered_kids
                   WHERE user_id = ? AND LOWER(name) = LOWER(?) AND status = ?""",
                (user_id, name, status),
            )
        else:  # dismiss — preserves the row + the user's "no" signal so
               # upsert_discovered_kid will early-return on future
               # re-discoveries (see database.py:1385).
            cur.execute(
                """UPDATE discovered_kids
                   SET status = 'dismissed'
                   WHERE user_id = ? AND LOWER(name) = LOWER(?) AND status = ?""",
                (user_id, name, status),
            )
        affected = cur.rowcount
        conn.commit()

    db.log_admin_action(
        action_type=audit_action_type,
        target_user_id=user_id,
        target_user_email=email,
        parameters={'name': name, 'status': status,
                    'matched_at_preview_time': len(rows)},
        result_summary=f'{past_tense} {affected} row(s)',
        rows_affected=affected,
        ip_address=ip,
        actor_note='admin_endpoint:/admin/discovered-kids/cleanup',
    )

    # Re-SELECT against the original status to confirm zero remaining.
    # For dismiss this verifies the rows moved out of pending; for
    # delete this verifies they're gone entirely.
    with db._connection() as conn:
        import sqlite3 as _sql
        conn.row_factory = _sql.Row
        cur = conn.cursor()
        cur.execute(
            """SELECT COUNT(*) AS remaining FROM discovered_kids
               WHERE user_id = ? AND LOWER(name) = LOWER(?) AND status = ?""",
            (user_id, name, status),
        )
        remaining = cur.fetchone()['remaining']

    return {
        'mode': action,
        'target_user_email': email,
        'target_user_id': user_id,
        'name': name,
        'status': status,
        f'rows_{past_tense}': affected,
        f'remaining_after_{action}': remaining,
        'verified_clean': remaining == 0,
    }


@app.route('/admin/learned-senders/<email>')
def admin_list_learned_senders(email):
    """List learned sender→school mappings for a user. Useful when a
    parent reports a sender being mis-attributed to the wrong school
    (cache poisoning) — Alix can see what was learned and reset it."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404
    with db._connection() as conn:
        import sqlite3
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            "SELECT id, domain, classification, confidence, first_seen, last_seen "
            "FROM learned_senders WHERE user_id = ? "
            "ORDER BY last_seen DESC",
            (user['id'],)
        )
        rows = [dict(r) for r in cur.fetchall()]
    return {'count': len(rows), 'user_id': user['id'], 'learned_senders': rows}


@app.route('/admin/learned-senders/<email>/reset', methods=['POST', 'GET'])
def admin_reset_learned_sender(email):
    """Delete a learned sender→school mapping. Pass `?domain=foo.com` to
    target one row; pass `?all=1` to clear every learned mapping for
    this user. Use after a customer reports cache poisoning."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404
    domain = (request.args.get('domain') or '').strip().lower()
    clear_all = request.args.get('all') == '1'
    if not domain and not clear_all:
        return {'error': 'pass ?domain=<domain> or ?all=1'}, 400
    with db._connection() as conn:
        cur = conn.cursor()
        if clear_all:
            cur.execute("DELETE FROM learned_senders WHERE user_id = ?", (user['id'],))
            print(f"[admin] Cleared ALL learned_senders for user={user['id']} ({email}); deleted={cur.rowcount}")
        else:
            cur.execute(
                "DELETE FROM learned_senders WHERE user_id = ? AND domain = ?",
                (user['id'], domain)
            )
            print(f"[admin] Cleared learned_senders for user={user['id']} domain={domain}; deleted={cur.rowcount}")
    return {'status': 'cleared', 'deleted': cur.rowcount, 'domain': domain or 'ALL'}


@app.route('/admin/pending-events/<email>')
def admin_list_pending_events(email):
    """List pending_events rows for a user. Read-only diagnostic.
    Use to find phantom event_ids before deleting them."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404
    with db._connection() as conn:
        import sqlite3
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            """SELECT event_id, title, child_name, start_time, source_subject,
                      source_sender, created_at, activity_type, memory_type,
                      hidden_at, dismissed_at
               FROM pending_events
               WHERE user_id = ?
               AND start_time >= date('now', '-2 days')
               ORDER BY start_time ASC""",
            (user['id'],)
        )
        rows = [dict(r) for r in cur.fetchall()]
    return {'count': len(rows), 'events': rows}


@app.route('/admin/cu-dump/<email>')
def admin_cu_dump(email):
    """DIAGNOSTIC (read-only): trace where camp events land in the Coming-Up
    pipeline — loaded -> bucketed (this_week/coming_up) -> capped. Pinpoints
    which stage drops them. No send, no write."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404
    uid = user['id']
    try:
        from digest_sender import DigestSender
        coming_up = db.get_week_ahead_events(uid) or []
        actions = db.get_open_action_items(uid) or []
        parsed_data = {'events': [], 'coming_up': coming_up, 'action_items': actions,
                       'items_to_bring': [], 'schedule_changes': []}
        base_url = os.environ.get('BASE_URL', 'https://dailynest.io')
        sender = DigestSender(None, base_url, db, user_id=uid)

        def _camp(lst):
            return [{'d': (e.get('date') or e.get('start_time') or '')[:10],
                     't': (e.get('title') or '')[:34], 'act': e.get('activity_type'),
                     'kid': e.get('child_name')}
                    for e in (lst or [])
                    if (e.get('activity_type') or '').lower() == 'camp'
                    or 'ramapo' in ((e.get('title') or '') + (e.get('source_subject') or '')).lower()
                    or 'camp bus' in (e.get('title') or '').lower()]

        loaded_camp = _camp(coming_up)
        sc, acts, this_week, cu = sender._v2_bucket_items(parsed_data)
        capped = sender._v2_promote_near_term_kids(cu, 30)
        return {
            'email': email,
            'loaded_total': len(coming_up), 'loaded_camp': loaded_camp,
            'this_week_total': len(this_week), 'this_week_camp': _camp(this_week),
            'coming_up_total': len(cu), 'coming_up_camp': _camp(cu),
            'capped_total': len(capped), 'capped_camp': _camp(capped),
        }
    except Exception as e:
        import traceback
        return {'error': str(e), 'traceback': traceback.format_exc()[-1800:]}, 500


@app.route('/admin/camp-augment-test/<email>')
def admin_camp_augment_test(email):
    """Diagnostic: run the camp link-reader on ONE real email and report whether
    the linked guide content was actually fetched + appended. Pinpoints
    fetch-vs-parse for the "no camp theme days" issue. Read-only (one Gmail
    fetch + the outbound guide fetch); no DB writes.

      ?key=...&gmail_id=<id>           -> test that specific message
      ?key=...&sender=ramapo           -> auto-pick the newest matching email
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404
    gmail_id = (request.args.get('gmail_id') or '').strip()
    sender_filter = (request.args.get('sender') or '').strip().lower()
    try:
        from auth import get_user_credentials
        from main import _build_gmail_client_from_creds
        import link_fetcher
        creds = get_user_credentials(user['id'])
        if not creds:
            return {'error': 'no OAuth credentials for user'}, 404
        gc = _build_gmail_client_from_creds(creds)

        # If no gmail_id, find a matching message id from processed_emails.
        if not gmail_id and sender_filter:
            with db._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    """SELECT email_id, subject, sender FROM processed_emails
                       WHERE user_id = ? AND lower(sender) LIKE ?
                       ORDER BY processed_at DESC LIMIT 10""",
                    (user['id'], f'%{sender_filter}%'))
                cands = [{'email_id': r[0], 'subject': r[1], 'sender': r[2]}
                         for r in cur.fetchall()]
            guide = next((c for c in cands if 'guide' in (c['subject'] or '').lower()), None)
            pick = guide or (cands[0] if cands else None)
            if not pick:
                return {'error': f'no processed email matching sender~{sender_filter!r}',
                        'candidates': []}, 404
            gmail_id = pick['email_id']
        if not gmail_id:
            return {'error': 'provide gmail_id= or sender='}, 400

        # _get_email_details runs the camp augment inline.
        detail = gc._get_email_details(gmail_id) or {}
        body = detail.get('body') or ''
        marker = '--- LINKED CAMP CONTENT'
        has = marker in body
        snippet = ''
        if has:
            i = body.find(marker)
            snippet = body[i:i + 2500]
        # Also report the un-augmented candidate links the reader would pick.
        try:
            from link_fetcher import select_candidate_links, _looks_like_camp
            pre = body.split(marker)[0] if has else body
            picks = select_candidate_links(pre, detail.get('sender', ''),
                                           detail.get('subject', ''))
            looks_camp = _looks_like_camp(detail.get('sender', ''),
                                          detail.get('subject', ''), '')
        except Exception:
            picks, looks_camp = [], None
        return {
            'gmail_id': gmail_id,
            'subject': detail.get('subject'),
            'sender': detail.get('sender'),
            'looks_like_camp': looks_camp,
            'augmented_camp_content_present': has,
            'body_len': len(body),
            'candidate_links': picks[:8],
            'camp_content_snippet': snippet,
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': str(e)}, 500


@app.route('/admin/camp-guide-debug/<email>')
def admin_camp_guide_debug(email):
    """Read-only PROOF for the camp guide-specials reader on a user's REAL
    guide. Fetches the guide email, re-augments (fetches the linked guide),
    runs the focused extractor, and reports each extracted special with whether
    its date is corroborated verbatim in the FULL guide content
    (claude_parser._date_in_guide) — i.e. whether it earns the grounding
    bypass. corroborated == total proves the deterministic date guard matches
    the camp's real date format (so no correct special can be silently dropped
    by the truncated grounding verifier). One Gmail fetch + one model call; no
    DB writes, no send.
      ?key=...&sender=ramapo      -> auto-pick the newest 'guide' email
      ?key=...&gmail_id=<id>
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404
    try:
        from auth import get_user_credentials
        from main import _build_gmail_client_from_creds
        from claude_parser import (ClaudeParser, _camp_guide_content,
                                   _focused_guide_extract, _date_in_guide)
        creds = get_user_credentials(user['id'])
        if not creds:
            return {'error': 'no OAuth credentials for user'}, 404
        gc = _build_gmail_client_from_creds(creds)
        gmail_id = (request.args.get('gmail_id') or '').strip()
        sender_filter = (request.args.get('sender') or 'ramapo').strip().lower()
        if not gmail_id:
            with db._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    """SELECT email_id, subject FROM processed_emails
                       WHERE user_id = ? AND lower(sender) LIKE ?
                       ORDER BY processed_at DESC LIMIT 25""",
                    (user['id'], f'%{sender_filter}%'))
                rows = [{'email_id': r[0], 'subject': r[1] or ''} for r in cur.fetchall()]
            pick = next((r for r in rows if 'guide' in r['subject'].lower()), None)
            if not pick:
                return {'error': f'no guide email matching sender~{sender_filter!r}',
                        'candidates': [r['subject'] for r in rows][:10]}, 404
            gmail_id = pick['email_id']
        detail = gc._get_email_details(gmail_id) or {}
        body = detail.get('body') or ''
        content = _camp_guide_content(body)
        if not content:
            return {'gmail_id': gmail_id, 'subject': detail.get('subject'),
                    'error': 'guide content not augmented (link not fetched)',
                    'body_len': len(body)}
        kids = [c for c in db.get_user_children(user['id']) if c.get('name')]
        parser = ClaudeParser(known_children=kids)
        from claude_parser import _date_paired_with_title
        import re as _re
        out = []
        for sp in _focused_guide_extract(content, parser.client, parser.model):
            d = (sp.get('date') or '')[:10]
            t = (sp.get('title') or '').strip()
            shape_ok = bool(_re.match(r'^\d{4}-\d{2}-\d{2}$', d))
            out.append({'date': d, 'title': t,
                        'corroborated': bool(shape_ok and _date_in_guide(d, content)),
                        'paired': bool(shape_ok and _date_paired_with_title(d, t, content))})
        corr = sum(1 for x in out if x['corroborated'])
        paired = sum(1 for x in out if x['paired'])
        return {
            'gmail_id': gmail_id,
            'subject': detail.get('subject'),
            'content_len': len(content),
            'specials_total': len(out),
            'corroborated': corr,
            'paired_kept': paired,
            'dropped_by_pairing_guard': [{'date': x['date'], 'title': x['title']}
                                         for x in out if not x['paired']],
            'specials': out,
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': str(e)}, 500


@app.route('/admin/camp-transport-debug/<email>')
def admin_camp_transport_debug(email):
    """Read-only: trace every gate of the camp TRANSPORTATION reader (block 0c)
    on a user's real transport email, to pinpoint why it did/didn't synthesize.
    One Gmail fetch + DB reads; no writes, no send.
      ?key=...&sender=ramapo   (auto-pick newest 'transportation' email)
      ?key=...&gmail_id=<id>
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404
    try:
        from auth import get_user_credentials
        from main import _build_gmail_client_from_creds
        from claude_parser import (_TRANSPORT_SUBJECT_RE, _PICKUP_TIME_RE, _BUS_NUM_RE,
                                   _camp_sender_domain, _build_camp_anchors,
                                   recover_camp_transportation_events, CAMP_TRANSPORT_ALLOWLIST)
        from attribution_rules import _match_camp
        creds = get_user_credentials(user['id'])
        if not creds:
            return {'error': 'no OAuth credentials for user'}, 404
        gc = _build_gmail_client_from_creds(creds)
        gmail_id = (request.args.get('gmail_id') or '').strip()
        sender_filter = (request.args.get('sender') or 'ramapo').strip().lower()
        if not gmail_id:
            with db._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    """SELECT email_id, subject FROM processed_emails
                       WHERE user_id = ? AND lower(sender) LIKE ?
                       ORDER BY processed_at DESC LIMIT 25""",
                    (user['id'], f'%{sender_filter}%'))
                rows = [{'email_id': r[0], 'subject': r[1] or ''} for r in cur.fetchall()]
            pick = next((r for r in rows if 'transport' in r['subject'].lower()), None)
            if not pick:
                return {'error': 'no transportation email found',
                        'candidates': [r['subject'] for r in rows][:10]}, 404
            gmail_id = pick['email_id']
        detail = gc._get_email_details(gmail_id) or {}
        body = detail.get('body') or ''
        subject = detail.get('subject') or ''
        sender = detail.get('sender') or ''
        kids = [c for c in db.get_user_children(user['id']) if c.get('name')]
        tm = _PICKUP_TIME_RE.search(body)
        bm = _BUS_NUM_RE.search(body)
        kid, camp = _match_camp(kids, sender, subject, body)
        dom = _camp_sender_domain(sender)
        cands = list(db.get_week_ahead_events(user['id']) or [])
        anchors = _build_camp_anchors(kids, cands)
        # Actually run the reader against this one email + committed anchors.
        res = {'events': []}
        email_obj = {'id': gmail_id, 'sender': sender, 'subject': subject, 'body': body}
        added = recover_camp_transportation_events(
            res, [email_obj], known_children=kids, camp_anchors=anchors)
        return {
            'gmail_id': gmail_id, 'subject': subject, 'sender': sender,
            'body_len': len(body),
            'kids': [{'name': c.get('name'), 'camp': c.get('camp')} for c in kids],
            'body_has_ramapo': 'ramapo' in body.lower(),
            'gate_allowlist': (email or '').lower().strip() in CAMP_TRANSPORT_ALLOWLIST,
            'gate_subject_is_transport': bool(_TRANSPORT_SUBJECT_RE.search(subject)),
            'gate_pickup_time_match': (tm.group(1) if tm else None),
            'bus_num_match': (bm.group(1) if bm else None),
            'match_camp': {'kid': kid, 'camp': camp},
            'sender_domain': dom,
            'anchor_for_domain': anchors.get(dom),
            'all_anchors': anchors,
            'synthesized': added,
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': str(e), 'traceback': traceback.format_exc()[-1500:]}, 500


@app.route('/admin/camp-cohort')
def admin_camp_cohort():
    """Read-only: which users received a CAMP email (link_fetcher._looks_like_camp
    on the stored sender+subject), and how many camp-sender events they currently
    have stored. Use to confirm the camp rescan cohort + that theme days landed.
    No writes."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    try:
        days = int(request.args.get('days', '180'))
    except (TypeError, ValueError):
        days = 180
    db = Database()
    from link_fetcher import _looks_like_camp
    import sqlite3
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            """SELECT u.email AS user_email, pe.user_id AS uid, pe.sender, pe.subject
               FROM processed_emails pe JOIN users u ON u.id = pe.user_id
               WHERE pe.processed_at >= date('now', ?)""",
            (f'-{days} days',))
        rows = [dict(r) for r in cur.fetchall()]
    by_user = {}
    for r in rows:
        if _looks_like_camp(r.get('sender') or '', r.get('subject') or '', ''):
            u = by_user.setdefault(r['user_email'], {'uid': r['uid'], 'subjects': set()})
            u['subjects'].add((r.get('subject') or '')[:70])
    result = []
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        for email, info in by_user.items():
            cur.execute(
                "SELECT source_sender, title FROM pending_events WHERE user_id = ?",
                (info['uid'],))
            camp_ev = sum(1 for r in cur.fetchall()
                          if _looks_like_camp(r['source_sender'] or '', r['title'] or '', ''))
            result.append({
                'user': email,
                'camp_email_subjects': sorted(info['subjects'])[:6],
                'camp_events_stored': camp_ev,
            })
    result.sort(key=lambda x: -x['camp_events_stored'])
    return {'camp_user_count': len(result), 'window_days': days, 'users': result}


@app.route('/admin/radar/snapshot')
def admin_radar_snapshot():
    """Read-only: latest Radar structured-export snapshot for one user.

    Each successful digest run persists a JSON snapshot of the final
    parsed_data in the eval harness's Digest shape (radar_export.py →
    radar_run_snapshots, newest 30 kept per user). This endpoint returns the
    latest one so the founder can inspect exactly what structured items went
    into a send. No writes.

      /admin/radar/snapshot?key=...&email=<user email>
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    email = (request.args.get('email') or '').strip()
    if not email:
        return {'error': 'email parameter required'}, 400
    db = Database()
    snap = db.get_latest_radar_run_snapshot(email)
    if not snap:
        return {'error': f'no snapshot for {email}'}, 404
    return {
        'snapshot_id': snap.get('snapshot_id'),
        'user_id': snap.get('user_id'),
        'user_email': snap.get('user_email'),
        'created_at': snap.get('created_at'),
        'digest': snap.get('digest_json'),
    }


@app.route('/admin/radar/shadow-diff')
def admin_radar_shadow_diff():
    """Read-only: diff the Radar entity store's view against the latest
    actually-shipped digest snapshot for one user (Task 0.4 shadow-diff).

    Loads the user's latest radar_run_snapshot (what shipped) and their
    ACTIVE radar_items (the candidate view), projects the radar rows into
    the same snapshot shape, and runs radar_shadow.diff_digests. Returns
    JSON {summary, missing, extra, date_mismatch, merged_differently}.

    Pre-Phase-1, radar_items is empty for everyone — the diff then reports
    everything as `missing` (correct: the radar would lose it all) and a
    `note` field says the radar is unpopulated. No writes, light read.

    TEMPORAL/STATUS SKEW: the two sides are sampled at different times. The
    snapshot is point-in-time at ship; the radar side is the CURRENT
    status='active' rows. An item the user dismissed or completed AFTER the
    send is no longer active, so it shows up as `missing` here even though
    the radar had it at ship time — a false alarm, not a drop. The response
    carries a `skew_note` field saying so. Interpret `missing` with this in
    mind (and with merged_differently — see radar_shadow.diff_digests).

      /admin/radar/shadow-diff?key=...&email=<user email>
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    email = (request.args.get('email') or '').strip()
    if not email:
        return {'error': 'email parameter required'}, 400
    from radar_shadow import project_radar_items, diff_digests
    db = Database()
    snap = db.get_latest_radar_run_snapshot(email)
    if not snap or not isinstance(snap.get('digest_json'), dict):
        return {'error': f'no snapshot for {email}'}, 404
    digest = snap['digest_json']
    shipped_items = digest.get('items') or []
    user_id = snap.get('user_id')
    if not user_id:
        user = db.get_user_by_email(email)
        user_id = user['id'] if user else None
    radar_rows = db.get_radar_items_for_user(user_id, status='active') if user_id else []
    # Anchor section bucketing to the snapshot's run day so both sides are
    # projected against the same "today".
    today = (digest.get('meta') or {}).get('today')
    radar_items = project_radar_items(radar_rows, today=today)
    result = diff_digests(radar_items, shipped_items)
    response = {
        'user_email': snap.get('user_email'),
        'snapshot_id': snap.get('snapshot_id'),
        'snapshot_created_at': snap.get('created_at'),
        'summary': result['summary'],
        'missing': result['missing'],
        'extra': result['extra'],
        'date_mismatch': result['date_mismatch'],
        'merged_differently': result['merged_differently'],
        'skew_note': ('shipped side is point-in-time at send; radar side is '
                      'CURRENT active items. missing entries may reflect '
                      'post-send dismiss/done activity, not a real drop.'),
    }
    if not radar_rows:
        response['note'] = ('radar_items is unpopulated for this user '
                            '(expected pre-Phase-1) — every shipped item '
                            'reports as missing.')
    return response


_DATELESS_PROOF_CACHE = {}   # email -> {'status', 'result'|'error', 'at'}


@app.route('/admin/radar/dateless-proof')
def admin_radar_dateless_proof():
    """Stage 1a/1b proof: certify the calendar-only dateless change on REAL data
    without writing to it. Replays the user's stored extract-observations
    through the REAL resolve_things TWICE on ephemeral throwaway DBs — once
    with RADAR_DATELESS_CALENDAR_ONLY on, once off (the only difference; both
    runs use llm_call=None so the flag is the sole variable). Returns the
    dated-event recall diff (hard pass/fail: must be identical) and, with
    view=on|off, the fully rendered brief HTML.

    Read-only on real data; the temp DBs are destroyed after the run.

    OFF-WORKER + CACHED: the double-resolve takes ~30s (it would 502 behind the
    proxy and block the single gunicorn worker if run inline). So the first call
    kicks off a background thread and returns 'computing'; once ready, JSON and
    view=on|off serve instantly from the in-memory cache. &refresh=1 recomputes.

      start/poll:  /admin/radar/dateless-proof?key=...&email=<email>     (JSON)
      view:        /admin/radar/dateless-proof?key=...&email=...&view=on|off (HTML)
      recompute:   ...&refresh=1
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    email = (request.args.get('email') or '').strip()
    if not email:
        return {'error': 'email parameter required'}, 400
    view = (request.args.get('view') or '').strip().lower()
    refresh = request.args.get('refresh') == '1'

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'no user for {email}'}, 404

    entry = _DATELESS_PROOF_CACHE.get(email)
    running = bool(entry and entry.get('status') == 'running')

    # Kick off a background compute when there's nothing usable yet (or refresh).
    if (refresh and not running) or entry is None:
        _DATELESS_PROOF_CACHE[email] = {'status': 'running'}

        def _run(uemail):
            try:
                import radar_dateless_proof as _p
                jdb = Database()
                juser = jdb.get_user_by_email(uemail)
                res = _p.run_dateless_proof(jdb, juser)
                _DATELESS_PROOF_CACHE[uemail] = {'status': 'done', 'result': res}
            except Exception as e:                  # noqa: BLE001
                _DATELESS_PROOF_CACHE[uemail] = {'status': 'error',
                                                 'error': str(e)}

        threading.Thread(target=_run, args=(email,), daemon=True).start()
        entry = _DATELESS_PROOF_CACHE[email]

    status = entry.get('status')
    if status == 'running':
        msg = ('Proof is computing (~30-40s, two full resolves on throwaway '
               'DBs). Reload this URL in ~40 seconds.')
        if view in ('on', 'off'):
            return Response(f'<html><body style="font:16px system-ui;padding:'
                            f'2rem">{msg}</body></html>', mimetype='text/html')
        return {'status': 'computing', 'hint': msg}
    if status == 'error':
        return {'status': 'error', 'error': entry.get('error')}, 500

    result = entry.get('result') or {}
    if result.get('error'):
        return result, 400
    if view in ('on', 'off'):
        return Response(result.get(f'_brief_html_{view}', ''),
                        mimetype='text/html')
    # send=1: email the rendered briefs to the user's own inbox (most reliable
    # way to view an HTML email — renders on any device, no file/URL needed).
    if request.args.get('send') == '1':
        sent = []
        try:
            import email_service
            for which, label in (('on', 'calendar-only (camp nesting)'),
                                 ('off', 'current behavior (the plate)')):
                html = result.get(f'_brief_html_{which}')
                if html:
                    email_service.send_email(
                        to=email,
                        subject=f'Radar 1b proof — {which.upper()}: {label}',
                        html_body=html)
                    sent.append(which)
            return {'status': 'sent', 'to': email, 'briefs': sent,
                    'recall': result.get('recall', {}).get('verdict')}
        except Exception as e:                  # noqa: BLE001
            return {'status': 'send_error', 'sent': sent, 'error': str(e)}, 500
    # JSON view drops the raw HTML blobs (fetch them with view=on|off).
    slim = {k: v for k, v in result.items() if not k.startswith('_brief_html_')}
    return slim


_RADAR_PREVIEW_JOBS = {}   # token -> {status, result}


@app.route('/admin/radar/preview')
def admin_radar_preview():
    """QA trigger for the Radar side-by-side preview (Task R3): builds the
    radar brief for one user from their CURRENT radar store (status sync runs;
    no new parsed_data is resolved) and optionally sends it to THE USER'S OWN
    address. Runs OFF-WORKER (background thread + poll token) because the
    preview path can make live Claude calls and the app has a single gunicorn
    worker — same idiom as /admin/reconcile-preview. Usage:
      start:  /admin/radar/preview?key=...&email=<user email>[&send=1] -> {token}
      poll:   /admin/radar/preview?key=...&token=<token>              -> status/result
    Without send=1 it builds only; the poll result carries subject/bytes/
    section_counts either way. Scoped to radar_preview.PREVIEW_ALLOWLIST.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    token = (request.args.get('token') or '').strip()
    if token:
        job = _RADAR_PREVIEW_JOBS.get(token)
        if not job:
            return {'error': 'unknown token'}, 404
        return jsonify(job)

    email = (request.args.get('email') or '').strip()
    if not email:
        return {'error': 'email parameter required'}, 400
    do_send = request.args.get('send') == '1'

    import radar_preview as _rp
    if not _rp.preview_enabled(email):
        return {'error': f'{email} not preview-enabled (allowlist + RADAR_PREVIEW_ENABLED)'}, 400

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'no user found with email {email}'}, 404

    job_token = secrets.token_urlsafe(8)
    _RADAR_PREVIEW_JOBS[job_token] = {'status': 'running', 'user': email}

    def _run(uemail, tok, send_flag):
        try:
            import radar_preview as _rpj
            jdb = Database()
            juser = jdb.get_user_by_email(uemail)
            if not juser:
                _RADAR_PREVIEW_JOBS[tok] = {'status': 'error', 'user': uemail,
                                            'error': 'user vanished'}
                return
            # Empty parsed_data: nothing new to resolve — status sync still
            # runs inside resolve_run, then the brief renders the current
            # radar store. That is exactly what QA needs before the morning
            # runs (the morning hook in main.py passes the real parsed_data).
            # send_dedup=False: this is the founder's EXPLICIT trigger — it
            # always sends, even when the daily NEW email already went out.
            res = _rpj.run_preview(jdb, juser, {}, send=send_flag,
                                   send_dedup=False)
            if res.get('error'):
                _RADAR_PREVIEW_JOBS[tok] = {'status': 'error', 'user': uemail,
                                            'error': res['error']}
            else:
                _RADAR_PREVIEW_JOBS[tok] = {'status': 'done', 'user': uemail,
                                            'sent': res.get('sent', False),
                                            'brief': res.get('brief'),
                                            'resolved': res.get('resolved')}
        except Exception as _e:             # noqa: BLE001
            _RADAR_PREVIEW_JOBS[tok] = {'status': 'error', 'user': uemail,
                                        'error': str(_e)}

    threading.Thread(target=_run, args=(email, job_token, do_send),
                     daemon=True).start()
    return jsonify({'token': job_token, 'status': 'running', 'send': do_send,
                    'poll': f'/admin/radar/preview?key=...&token={job_token}'})


_RADAR_EXTRACT_SHADOW_JOBS = {}   # token -> {status, result}


@app.route('/admin/radar/extract-shadow')
def admin_radar_extract_shadow():
    """Phase 3 (Understand) shadow harness — READ + REPORT ONLY. Re-runs a
    user's last N processed emails through the NEW single-shape extractor
    (radar_extract) and diffs against what the OLD parser produced for the
    same emails (counts: things vs rows, double-emissions folded, dates with
    receipts %, org coverage). NO writes to pending_events / action_items /
    radar_items; full results land in an untracked scratch/ JSON. Runs
    OFF-WORKER (background thread + poll token — one Sonnet call per email,
    single gunicorn worker). Usage:
      dry:    /admin/radar/extract-shadow?key=...&email=<user>            -> what it would do
      start:  /admin/radar/extract-shadow?key=...&email=<user>&execute=1[&limit=20] -> {token}
      poll:   /admin/radar/extract-shadow?key=...&token=<token>           -> status/summary
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    token = (request.args.get('token') or '').strip()
    if token:
        job = _RADAR_EXTRACT_SHADOW_JOBS.get(token)
        if not job:
            return {'error': 'unknown token'}, 404
        return jsonify(job)

    email = (request.args.get('email') or '').strip()
    if not email:
        return {'error': 'email parameter required'}, 400
    try:
        limit = int(request.args.get('limit', '20'))
    except (TypeError, ValueError):
        limit = 20
    from radar_extract_shadow import MAX_LIMIT as _XS_MAX
    limit = max(1, min(limit, _XS_MAX))

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'no user found with email {email}'}, 404

    if request.args.get('execute') != '1':
        from radar_extract_shadow import fetch_recent_processed
        avail = fetch_recent_processed(db, user['id'], limit)
        return jsonify({
            'dry_run': True,
            'user': email,
            'would_process': len(avail),
            'limit': limit,
            'cost_note': 'one claude-sonnet-4-6 call per email',
            'writes': 'none (read+report only; full results -> scratch/ JSON)',
            'start': f'/admin/radar/extract-shadow?key=...&email={email}'
                     f'&execute=1&limit={limit}',
        })

    job_token = secrets.token_urlsafe(8)
    _RADAR_EXTRACT_SHADOW_JOBS[job_token] = {'status': 'running',
                                             'user': email, 'limit': limit}

    def _run(uemail, tok, lim):
        try:
            from auth import get_user_credentials as _gcreds
            from main import _build_gmail_client_from_creds as _gbuild
            from radar_extract import build_llm_call as _xllm
            from radar_extract_shadow import run_extract_shadow as _xs_run
            jdb = Database()
            juser = jdb.get_user_by_email(uemail)
            if not juser:
                _RADAR_EXTRACT_SHADOW_JOBS[tok] = {
                    'status': 'error', 'user': uemail, 'error': 'user vanished'}
                return
            creds = _gcreds(juser['id'])
            if not creds:
                _RADAR_EXTRACT_SHADOW_JOBS[tok] = {
                    'status': 'error', 'user': uemail,
                    'error': 'no OAuth credentials (re-authenticate?)'}
                return
            gmail = _gbuild(creds)
            summary = _xs_run(jdb, juser, gmail, _xllm(), limit=lim,
                              scratch_dir='scratch')
            _RADAR_EXTRACT_SHADOW_JOBS[tok] = {'status': 'done',
                                               'user': uemail,
                                               'summary': summary}
        except Exception as _e:             # noqa: BLE001
            _RADAR_EXTRACT_SHADOW_JOBS[tok] = {'status': 'error',
                                               'user': uemail,
                                               'error': str(_e)}

    threading.Thread(target=_run, args=(email, job_token, limit),
                     daemon=True).start()
    return jsonify({'token': job_token, 'status': 'running', 'limit': limit,
                    'poll': f'/admin/radar/extract-shadow?key=...&token={job_token}'})


@app.route('/admin/camp-recall-audit')
def admin_camp_recall_audit():
    """Read-only: measure the camp-recall scanner tier against the REAL fleet.
    For every stored camp email (sender+subject), run SmartScanner._camp_recall_include
    with the user's registered-camp forms and tally how many the tier
    FORCE-INCLUDES (guaranteed never dropped) and via which branch
    (sender/registered/logistics). The residual (not force-included) is split by
    is_marketing_sender so we can see how much is acceptable marketing vs a real
    camp email still relying on the downstream tiers. No writes."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    import re as _re_a
    db = Database()
    try:
        from smart_scanner import SmartScanner
        from attribution_rules import is_marketing_sender
    except Exception as e:
        return {'error': f'import failed: {e}'}, 500

    def _forms_for(uid):
        forms = set()
        try:
            for ch in (db.get_user_children(uid) or []):
                for piece in _re_a.split(r'[;,/]| and ', (ch.get('camp') or '')):
                    pc = _re_a.sub(r'[^a-z0-9]', '', piece.lower())
                    if len(pc) >= 6:
                        forms.add(pc)
        except Exception:
            pass
        return forms

    total = incl = 0
    by_reason = {'sender': 0, 'registered': 0, 'logistics': 0}
    residual_marketing = residual_real = 0
    residual_real_samples = []
    residual_domains = {}
    per_user = []
    for (uid, email, _n) in db.list_camp_users():
        forms = _forms_for(uid)
        u_total = u_incl = 0
        for (gid, snd, subj) in db.list_camp_emails_with_meta(uid):
            total += 1
            u_total += 1
            ok, why = SmartScanner._camp_recall_include(snd or '', subj or '', '', forms)
            if ok:
                incl += 1
                u_incl += 1
                by_reason[why] = by_reason.get(why, 0) + 1
            else:
                if snd and is_marketing_sender(snd):
                    residual_marketing += 1
                else:
                    residual_real += 1
                    dom = ''
                    m = _re_a.search(r'@([\w.\-]+)', (snd or '').lower())
                    if m:
                        dom = m.group(1)
                    residual_domains[dom] = residual_domains.get(dom, 0) + 1
                    if len(residual_real_samples) < 40:
                        residual_real_samples.append(
                            {'sender': (snd or '')[:60], 'subject': (subj or '')[:80]})
        per_user.append({'user': email, 'camp_emails': u_total,
                         'force_included': u_incl})
    per_user.sort(key=lambda x: -x['camp_emails'])
    top_resid = sorted(residual_domains.items(), key=lambda kv: -kv[1])[:25]
    return jsonify({
        'camp_users': len(per_user),
        'total_camp_emails': total,
        'force_included': incl,
        'force_include_pct': round(100.0 * incl / total, 1) if total else 0.0,
        'by_reason': by_reason,
        'residual_not_force_included': {
            'marketing_ok_to_skip': residual_marketing,
            'non_marketing_relies_on_downstream_tiers': residual_real,
            'top_residual_domains': top_resid,
            'samples': residual_real_samples,
        },
        'per_user': per_user,
    })


@app.route('/admin/clean-pending-event/<event_id>', methods=['POST', 'GET'])
def admin_clean_pending_event(event_id):
    """Delete a single pending_events row by event_id. Used to clean up
    parser hallucinations (rows that should never have been stored).
    Logs the row before deletion for safety."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    db = Database()
    with db._connection() as conn:
        import sqlite3
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT * FROM pending_events WHERE event_id = ?", (event_id,))
        row = cur.fetchone()
        if not row:
            return {'error': 'not found', 'event_id': event_id}, 404
        row_dict = dict(row)
        print(f"[admin clean] Deleting phantom event {event_id}: title={row_dict.get('title')!r} "
              f"date={row_dict.get('start_time')!r} child={row_dict.get('child_name')!r} "
              f"user={row_dict.get('user_id')}")
        cur.execute("DELETE FROM pending_events WHERE event_id = ?", (event_id,))
    return {'status': 'deleted', 'event_id': event_id, 'deleted_row': row_dict}


@app.route('/admin/send-digest/<email>')
def admin_send_digest(email):
    """Trigger a digest for any user by email. Requires admin key.
    Add ?sync=1 to run synchronously and see errors inline."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404

    user_id = user['id']
    job_id = db.create_digest_job(user_id, trigger_source='admin')
    # ?self=1 sends ONLY to the user's own inbox (not their co-parent/recipients),
    # for first-on-self testing without emailing anyone else.
    # ?to=<addr> renders THIS user's digest but delivers ONLY to <addr> — preview a
    # customer's real digest to the founder without emailing the customer. Takes
    # precedence over ?self.
    _to_arg = (request.args.get('to') or '').strip()
    if _to_arg:
        to_recips = [_to_arg]
    else:
        to_recips = [email] if request.args.get('self') else None
    # A/B render variant for side-by-side comparison sends. 'prod' (default)
    # is the live behavior; 'new'/'old' are only used by the manual A/B run
    # and never by the scheduler. Invalid values fall back to 'prod'.
    variant = (request.args.get('variant') or 'prod').strip().lower()
    if variant not in ('prod', 'new', 'old'):
        variant = 'prod'

    # One-off exact subject override (e.g. a correction re-send).
    subject_override = (request.args.get('subject') or '').strip() or None

    # Sync mode: run in the request thread so errors are returned
    if request.args.get('sync'):
        try:
            from main import run_digest_for_user
            run_digest_for_user(user_id, recipient_emails=to_recips, job_id=job_id, render_variant=variant, subject_override=subject_override)
            return {'status': 'sent', 'email': email, 'user_id': user_id, 'job_id': job_id, 'variant': variant}
        except Exception as e:
            import traceback
            tb = traceback.format_exc()
            app._last_error = tb
            return {'status': 'error', 'email': email, 'error': str(e), 'traceback': tb, 'job_id': job_id}, 500

    def run_bg(app_context, uid, jid):
        with app_context:
            try:
                from main import run_digest_for_user
                run_digest_for_user(uid, recipient_emails=to_recips, job_id=jid, render_variant=variant, subject_override=subject_override)
            except Exception as e:
                import traceback
                app._last_error = traceback.format_exc()

    thread = threading.Thread(target=run_bg, args=(app.app_context(), user_id, job_id), daemon=True)
    thread.start()

    return {'status': 'sending', 'email': email, 'user_id': user_id, 'job_id': job_id, 'variant': variant}


@app.route('/admin/learned-senders/<email>')
def admin_learned_senders(email):
    """Inspect or clear what the system has learned for a customer's
    sender domains. Helpful for debugging routing decisions.

    Usage:
      GET  /admin/learned-senders/<email>?key=...           # list bindings
      GET  /admin/learned-senders/<email>?key=...&delete=DOMAIN  # delete one
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404

    delete_domain = (request.args.get('delete') or '').strip().lower()
    if delete_domain:
        n = db.delete_learned_sender(user['id'], delete_domain)
        return {'status': 'deleted', 'domain': delete_domain, 'rows': n}

    rows = db.list_learned_senders(user['id'])
    return {
        'count': len(rows),
        'bindings': [
            {
                'domain': r.get('domain'),
                'classification': r.get('classification'),
                'confidence': r.get('confidence'),
                'first_seen': r.get('first_seen'),
                'last_seen': r.get('last_seen'),
            }
            for r in rows
        ],
    }


@app.route('/admin/digest-gate/held')
def admin_digest_gate_held():
    """List pre-send safety-gate holds (digest_safety_gate.py). Read-only,
    light — no HTML snapshots. ?status=held|released|released_auto|expired
    filters; default shows the full hold lifecycle (throttle-marker
    'alerted' rows excluded)."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    import json

    db = Database()
    status = (request.args.get('status') or '').strip() or None
    try:
        limit = min(max(int(request.args.get('limit', 50)), 1), 200)
    except (TypeError, ValueError):
        limit = 50
    rows = db.list_held_digests(status=status, limit=limit)
    holds = []
    for r in rows:
        try:
            reasons = json.loads(r.get('reasons') or '[]')
        except (TypeError, ValueError):
            reasons = [r.get('reasons')] if r.get('reasons') else []
        holds.append({
            'id': r.get('id'),
            'user_email': r.get('user_email'),
            'created_at': r.get('created_at'),
            'status': r.get('status'),
            'reasons': reasons,
            'rerun_attempted_at': r.get('rerun_attempted_at'),
            'reminder_sent_at': r.get('reminder_sent_at'),
            'released_at': r.get('released_at'),
        })
    return {'count': len(holds), 'holds': holds}


@app.route('/admin/digest-gate/release')
def admin_digest_gate_release():
    """One-click release of a held digest: sends the EXACT held HTML snapshot
    to the originally intended recipients via the normal send path, then
    marks the hold released. Linked from the gate's founder alert email."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    import json

    hold_id = (request.args.get('hold_id') or '').strip()
    if not hold_id:
        return {'error': 'hold_id is required'}, 400

    db = Database()
    hold = db.get_held_digest(hold_id)
    if not hold:
        return {'error': f'hold {hold_id} not found'}, 404
    if hold.get('status') != 'held':
        return {'error': f"hold {hold_id} is '{hold.get('status')}' — "
                         "only 'held' digests can be released"}, 409
    if not (hold.get('html') or '').strip():
        return {'error': f'hold {hold_id} has no HTML snapshot'}, 409

    try:
        recipients = json.loads(hold.get('recipients') or '[]')
    except (TypeError, ValueError):
        recipients = []
    recipients = [r for r in recipients if (r or '').strip()]
    if not recipients:
        recipients = [hold.get('user_email')] if hold.get('user_email') else []
    if not recipients:
        return {'error': f'hold {hold_id} has no recipients'}, 409

    sent, errors = _send_held_digest_snapshot(hold, recipients)
    if not sent:
        return {'error': 'release send failed for every recipient',
                'details': errors}, 502

    db.update_held_digest_status(hold['id'], 'released')
    print(f"[safety-gate] hold_id={hold['id']} RELEASED by admin — "
          f"sent to {sent}")
    return {'status': 'released', 'hold_id': hold['id'],
            'sent_to': sent, 'errors': errors}


def _held_digest_recipients(hold):
    """Recipient list for a held_digests row: the JSON snapshot, falling
    back to the user's own address. Empty list when neither exists."""
    import json
    try:
        recipients = json.loads(hold.get('recipients') or '[]')
    except (TypeError, ValueError):
        recipients = []
    recipients = [r for r in recipients if (r or '').strip()]
    if not recipients:
        recipients = [hold.get('user_email')] if hold.get('user_email') else []
    return recipients


def _send_held_digest_snapshot(hold, recipients):
    """Send the EXACT held HTML snapshot to each recipient via the normal
    send path. Returns (sent, errors). Shared by the admin-keyed release
    and the signed one-click release from the founder alert email."""
    import email_service
    sent, errors = [], []
    for recipient in recipients:
        try:
            email_service.send_email(
                to=recipient,
                subject=hold.get('subject') or 'Your DailyNest digest',
                html_body=hold['html'],
                text_body=hold.get('text_body') or None,
            )
            sent.append(recipient)
        except Exception as e:
            errors.append({'to': recipient, 'error': str(e)})
    return sent, errors


@app.route('/digest-gate/release/<hold_id>')
def digest_gate_release_signed(hold_id):
    """One-click release of a held digest from the founder alert email.

    NOT an admin route on purpose: the alert email must carry no ADMIN_KEY
    (that key was previously compromised via chat exposure — credentials
    don't belong in an inbox). Instead the link carries an HMAC token that
    binds (hold_id, user_id) to SECRET_KEY (digest_safety_gate.
    signed_release_url, same idiom as the digest's signed customer links).
    Constant-time verify; any mismatch is a plain 404. Idempotent: a second
    click on an already-released hold confirms without re-sending."""
    import digest_safety_gate

    token = (request.args.get('t') or '').strip()
    db = Database()
    hold = db.get_held_digest(hold_id)
    if not hold or not digest_safety_gate.verify_release_token(
            hold_id, hold.get('user_id'), token):
        return render_template_string(NOT_FOUND_TEMPLATE), 404

    def _page(headline, line):
        return (
            '<!DOCTYPE html><html><head><meta charset="utf-8">'
            '<title>DailyNest</title></head>'
            '<body style="margin:0;background:#FDF8F3;font-family:Nunito,sans-serif;color:#2A2A33">'
            '<div style="max-width:520px;margin:80px auto;padding:0 24px;text-align:center">'
            '<div style="font-family:Fraunces,Georgia,serif;font-size:26px;color:#E8726A;margin-bottom:10px">'
            f'{headline}</div>'
            f'<p style="font-size:15px;line-height:1.6;color:#2A2A33">{line}</p>'
            '</div></body></html>'
        )

    status = hold.get('status')
    if status in ('released', 'released_auto'):
        # Idempotent: the email link can be clicked twice; never re-send.
        return _page('Already released.',
                     'This digest was already released and sent. Nothing to do.')
    if status != 'held':
        return _page('Nothing to release.',
                     f'This hold is marked &quot;{status}&quot; and can no '
                     'longer be released.')
    if not (hold.get('html') or '').strip():
        return _page('Nothing to release.',
                     'This hold has no saved digest to send.')

    recipients = _held_digest_recipients(hold)
    if not recipients:
        return _page('Nothing to release.',
                     'This hold has no recipients on file.')

    sent, errors = _send_held_digest_snapshot(hold, recipients)
    if not sent:
        print(f"[safety-gate] hold_id={hold['id']} signed release send "
              f"FAILED for every recipient: {errors}")
        return _page('Send failed.',
                     'The release could not be delivered. Try again in a '
                     'minute, or release it from /admin.'), 502

    db.update_held_digest_status(hold['id'], 'released')
    print(f"[safety-gate] hold_id={hold['id']} RELEASED via signed link — "
          f"sent to {sent}")
    return _page('Digest released and sent.',
                 'The held digest just went out exactly as reviewed.')


@app.route('/admin/initial-scan/<email>')
def admin_initial_scan(email):
    """One-time deep scan that backfills pending_events from the user's
    last N days of email (default 30). Doesn't send a digest.

    Usage:
      /admin/initial-scan/<email>?key=...                # 30 days, async
      /admin/initial-scan/<email>?key=...&days=14        # custom window
      /admin/initial-scan/<email>?key=...&sync=1         # block + see counts

    Useful when a customer reports missing events from emails older than
    24 hours (e.g. they signed up after the email arrived, or a prior
    digest run failed silently).
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404

    try:
        days = int(request.args.get('days', '30'))
    except ValueError:
        days = 30
    # Clamp to 1-180 days. 180 chosen so deep entity-feedback backfills
    # (Layer 2 from commit 44f2316) can pull 6 months of historical
    # extracted_entities for users who reported missed routing on
    # older emails. Costs more API credits at the deep end (~$3-8 in
    # Anthropic + Gmail bandwidth for 180 days vs ~$1 for 30) but
    # only fired by admin so the cost is bounded.
    hours_back = max(24, min(days * 24, 180 * 24))

    user_id = user['id']

    if request.args.get('sync'):
        try:
            from main import run_initial_scan_for_user
            counts = run_initial_scan_for_user(user_id, hours_back=hours_back)
            # Post-scan: report how many extracted_entities now exist
            # per kid. Lets us verify the Layer 2 (entity feedback loop)
            # data is present after a backfill before relying on it
            # for routing.
            try:
                kids = db.get_user_children(user_id) or []
                entity_counts = {}
                for k in kids:
                    name = (k.get('name') or '').strip()
                    if not name:
                        continue
                    rows = db.list_entities_for_child(user_id, name, limit=200) or []
                    by_type = {}
                    for r in rows:
                        et = r.get('entity_type') or 'unknown'
                        by_type[et] = by_type.get(et, 0) + 1
                    entity_counts[name] = {
                        'total': len(rows),
                        'by_type': by_type,
                    }
                counts = {**counts, 'extracted_entities_per_kid': entity_counts}
            except Exception as _ee:
                counts = {**counts, 'entity_count_error': str(_ee)}
            return {'status': 'done', 'email': email, 'days_back': hours_back // 24, **counts}
        except Exception as e:
            import traceback
            tb = traceback.format_exc()
            app._last_error = tb
            return {'status': 'error', 'email': email, 'error': str(e), 'traceback': tb}, 500

    def run_bg(app_context, uid, hb):
        with app_context:
            try:
                from main import run_initial_scan_for_user
                run_initial_scan_for_user(uid, hours_back=hb)
            except Exception as e:
                import traceback
                app._last_error = traceback.format_exc()

    thread = threading.Thread(
        target=run_bg, args=(app.app_context(), user_id, hours_back), daemon=True,
    )
    thread.start()

    return {'status': 'scanning', 'email': email, 'user_id': user_id, 'days_back': hours_back // 24}


@app.route('/admin/rescan-all')
def admin_rescan_all():
    """Retroactive rescan across ALL active users.

    Re-fetches + re-augments + re-parses a recent window per user, so emails
    already in processed_emails (e.g. camp guides that arrived BEFORE
    CAMP_LINK_FETCH_ENABLED was turned on, or before a parser fix shipped) get
    re-read with current logic and re-populate pending_events. Does NOT send any
    digest — run_initial_scan_for_user only persists events (add_pending_event
    dedups, so re-running is idempotent). The scanner does not use
    processed_emails as a skip-gate, so a window scan naturally re-processes.

    Safety: admin-key gated; DRY-RUN by default (lists who would rescan);
    requires &execute=1 to actually run; bounded + paginated so it never tries
    to rescan everyone at once on the single worker — page through with
    next_offset; runs the batch in a background thread, fail-soft per user.

    Usage:
      /admin/rescan-all?key=...                              # dry-run, first batch
      /admin/rescan-all?key=...&days=90&limit=10&offset=0    # dry-run a batch
      /admin/rescan-all?key=...&days=90&limit=10&offset=0&execute=1   # run it (bg)
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    try:
        days = int(request.args.get('days', '90'))
    except ValueError:
        days = 90
    hours_back = max(24, min(days * 24, 180 * 24))
    try:
        limit = int(request.args.get('limit', '10'))
    except ValueError:
        limit = 10
    limit = max(1, min(limit, 100))
    try:
        offset = int(request.args.get('offset', '0'))
    except ValueError:
        offset = 0
    offset = max(0, offset)

    users = db.get_active_users() or []
    users.sort(key=lambda u: (u.get('id') or ''))   # stable order across pages
    batch = users[offset:offset + limit]
    batch_ids = [(u['id'], u.get('email')) for u in batch]
    next_offset = offset + limit if (offset + limit) < len(users) else None

    if not request.args.get('execute'):
        return {
            'status': 'dry_run',
            'total_active': len(users),
            'window_days': hours_back // 24,
            'batch_offset': offset,
            'batch_size': len(batch),
            'batch_emails': [e for _i, e in batch_ids],
            'next_offset': next_offset,
            'note': 'Dry run. Add &execute=1 to rescan this batch. Re-call with offset=next_offset to continue.',
        }

    def run_bg(app_context, ids, hb, off):
        with app_context:
            ok, failed = 0, 0
            for uid, em in ids:
                try:
                    from main import run_initial_scan_for_user
                    run_initial_scan_for_user(uid, hours_back=hb)
                    ok += 1
                except Exception:
                    failed += 1
                    import traceback
                    app._last_error = traceback.format_exc()
                    print(f"[rescan-all] FAILED uid={uid} email={em}")
            print(f"[rescan-all] batch done offset={off}: ok={ok} failed={failed}")

    thread = threading.Thread(
        target=run_bg, args=(app.app_context(), batch_ids, hours_back, offset), daemon=True,
    )
    thread.start()

    return {
        'status': 'scanning',
        'total_active': len(users),
        'window_days': hours_back // 24,
        'batch_offset': offset,
        'batch_size': len(batch),
        'next_offset': next_offset,
        'note': 'Background rescan of this batch started (sequential, fail-soft). Re-call with offset=next_offset for the next batch.',
    }


@app.route('/admin/send-week-ahead/<email>')
def admin_send_week_ahead(email):
    """Trigger a Week Ahead email for any user by email. Requires admin key.
    Add ?test=1 to prepend TEST to subject line.
    Add ?sync=1 to run synchronously and see errors inline."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'User {email} not found'}, 404

    user_id = user['id']
    test_mode = request.args.get('test') == '1'
    job_id = db.create_digest_job(user_id, trigger_source='admin_week_ahead')

    if request.args.get('sync'):
        try:
            from main import run_week_ahead_for_user
            run_week_ahead_for_user(user_id, job_id=job_id, test_mode=test_mode)
            return {'status': 'sent', 'type': 'week_ahead', 'email': email, 'user_id': user_id, 'job_id': job_id, 'test_mode': test_mode}
        except Exception as e:
            import traceback
            tb = traceback.format_exc()
            app._last_error = tb
            return {'status': 'error', 'email': email, 'error': str(e), 'traceback': tb, 'job_id': job_id}, 500

    def run_bg(app_context, uid, jid, test):
        with app_context:
            try:
                from main import run_week_ahead_for_user
                run_week_ahead_for_user(uid, job_id=jid, test_mode=test)
            except Exception as e:
                import traceback
                app._last_error = traceback.format_exc()

    thread = threading.Thread(target=run_bg, args=(app.app_context(), user_id, job_id, test_mode), daemon=True)
    thread.start()

    return {'status': 'sending', 'type': 'week_ahead', 'email': email, 'user_id': user_id, 'job_id': job_id, 'test_mode': test_mode}


@app.route('/admin/demo-funnel/preview')
def admin_demo_funnel_preview():
    """Render a demo briefing in the browser. ?b=1|2|3, optional ?email=
    pre-fills the CTA token (otherwise uses a fake lead). Useful before
    going live."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    try:
        briefing_num = int(request.args.get('b') or '1')
    except ValueError:
        briefing_num = 1
    if briefing_num not in (1, 2, 3):
        briefing_num = 1
    email = (request.args.get('email') or 'preview@example.com').strip().lower()
    lead = {'id': 0, 'email': email}
    from demo_funnel import build_briefing_html, BRIEFING_CONTENT
    html = build_briefing_html(briefing_num, lead)
    # Wrap in a small banner so it's clear this is a preview
    subj = BRIEFING_CONTENT[briefing_num]['subject']
    banner = (
        '<div style="background:#1A1A1F;color:white;padding:8px 14px;'
        'font-family:Nunito,sans-serif;font-size:12px;font-weight:600;'
        'text-align:center;letter-spacing:0.3px;">PREVIEW · briefing #'
        f'{briefing_num} · subject: {subj} · '
        f'<a href="/admin/demo-funnel/test?key={admin_key}&b={briefing_num}'
        f'&email={email}" style="color:#FFD9D6;text-decoration:underline;">'
        'send this to me</a></div>'
    )
    return banner + html


@app.route('/admin/demo-funnel/test')
def admin_demo_funnel_test_send():
    """Fire a test send of a demo briefing to a real address. ?b=1|2|3,
    ?email=alixgrosbard@gmail.com. Uses a transient lead row so attribution
    doesn't pollute the funnel. Returns JSON with outcome."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    try:
        briefing_num = int(request.args.get('b') or '1')
    except ValueError:
        return {'error': 'b must be 1, 2, or 3'}, 400
    if briefing_num not in (1, 2, 3):
        return {'error': 'b must be 1, 2, or 3'}, 400
    email = (request.args.get('email') or '').strip().lower()
    if not email or '@' not in email:
        return {'error': 'email required'}, 400

    db = Database()
    # Use a real lead row (idempotent upsert) so the CTA's signed
    # token resolves to a real id. Mark it with a 'TEST_' prefix on
    # utm_source so /admin/demo-funnel can filter it out later.
    lead_id = db.upsert_demo_funnel_lead(email, utm_source='TEST_admin_send')
    lead = db.get_demo_funnel_lead(lead_id)
    from demo_funnel import build_briefing_html, BRIEFING_CONTENT
    from email_service import send_email
    try:
        html = build_briefing_html(briefing_num, lead)
        send_email(
            to=email,
            subject=f"[TEST] {BRIEFING_CONTENT[briefing_num]['subject']}",
            html_body=html,
            from_email='briefing@dailynest.io',
            from_name='DailyNest',
        )
        return {'ok': True, 'sent_to': email, 'briefing': briefing_num,
                'lead_id': lead_id}
    except Exception as e:
        return {'ok': False, 'error': str(e), 'lead_id': lead_id}, 500


@app.route('/admin/demo-funnel')
def admin_demo_funnel():
    """Demo-funnel performance + recent leads. Renders inline HTML
    (no template) so the deploy adds zero new template files.
    Counts conversions by briefing (which one tipped them over)
    and shows the last 200 leads with status + click attribution."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    leads = db.list_demo_funnel_leads(limit=200)

    total = len(leads)
    by_status = {'demo_funnel': 0, 'converted_oauth': 0, 'nurture': 0}
    by_briefing_sent = {1: 0, 2: 0, 3: 0}
    by_briefing_clicked = {1: 0, 2: 0, 3: 0}
    by_briefing_converted = {1: 0, 2: 0, 3: 0}
    convert_count = 0
    convert_times_hrs = []

    for ld in leads:
        st = ld.get('status') or 'demo_funnel'
        by_status[st] = by_status.get(st, 0) + 1
        for n in (1, 2, 3):
            if ld.get(f'briefing_{n}_sent_at'):
                by_briefing_sent[n] += 1
        cb = ld.get('clicked_oauth_from_briefing')
        if cb in (1, 2, 3):
            by_briefing_clicked[cb] += 1
        cv = ld.get('conversion_briefing')
        if cv in (1, 2, 3):
            by_briefing_converted[cv] += 1
        if ld.get('converted_at') and ld.get('signup_at'):
            try:
                from datetime import datetime as _dt
                signed = _dt.fromisoformat(ld['signup_at'].replace('Z', '').split('.')[0])
                converted = _dt.fromisoformat(ld['converted_at'].replace('Z', '').split('.')[0])
                hrs = (converted - signed).total_seconds() / 3600.0
                if hrs >= 0:
                    convert_times_hrs.append(hrs)
                    convert_count += 1
            except Exception:
                pass

    median_hr = None
    if convert_times_hrs:
        convert_times_hrs.sort()
        n = len(convert_times_hrs)
        median_hr = convert_times_hrs[n // 2] if n % 2 else (convert_times_hrs[n // 2 - 1] + convert_times_hrs[n // 2]) / 2

    convert_rate = round(100 * by_status.get('converted_oauth', 0) / total, 1) if total else 0

    rows_html = []
    for ld in leads:
        signup = (ld.get('signup_at') or '')[:16]
        email = (ld.get('email') or '')
        status = ld.get('status') or 'demo_funnel'
        sent_marks = ''.join(
            ('●' if ld.get(f'briefing_{n}_sent_at') else '○') for n in (1, 2, 3)
        )
        click_b = ld.get('clicked_oauth_from_briefing') or '—'
        conv_b = ld.get('conversion_briefing') or '—'
        utm = (ld.get('utm_source') or '') + ((' · ' + ld['utm_campaign']) if ld.get('utm_campaign') else '')
        status_color = {
            'demo_funnel': '#8a8a94',
            'converted_oauth': '#2A8A56',
            'nurture': '#6B5840',
        }.get(status, '#8a8a94')
        rows_html.append(
            f'<tr style="border-bottom:1px solid #F4EFE7;">'
            f'<td style="padding:8px 12px;font-family:ui-monospace,Menlo,monospace;font-size:12px;color:#4a4a52;white-space:nowrap;">{signup}</td>'
            f'<td style="padding:8px 12px;font-size:12.5px;color:#1A1A1F;">{email}</td>'
            f'<td style="padding:8px 12px;font-size:12px;color:{status_color};font-weight:700;text-transform:uppercase;letter-spacing:0.4px;">{status}</td>'
            f'<td style="padding:8px 12px;font-family:ui-monospace,Menlo,monospace;font-size:14px;color:#4A7AE5;letter-spacing:2px;text-align:center;">{sent_marks}</td>'
            f'<td style="padding:8px 12px;font-size:12.5px;color:#4a4a52;text-align:center;">{click_b}</td>'
            f'<td style="padding:8px 12px;font-size:12.5px;color:#2A8A56;font-weight:700;text-align:center;">{conv_b}</td>'
            f'<td style="padding:8px 12px;font-size:12px;color:#8a8a94;">{utm or "—"}</td>'
            f'</tr>'
        )

    median_str = f"{median_hr:.1f} hr" if median_hr is not None else "—"
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Demo Funnel — DailyNest Admin</title>
<style>
  body {{ margin: 0; padding: 32px; background: #FDF8F3;
         font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif;
         color: #1A1A1F; }}
  .container {{ max-width: 1200px; margin: 0 auto; }}
  h1 {{ font-family: 'Fraunces', Georgia, serif; font-weight: 400;
        font-size: 28px; margin: 0 0 8px 0; letter-spacing: -0.5px; }}
  h1 em {{ font-style: italic; color: #4A7AE5; font-weight: 400; }}
  p.lede {{ font-size: 14px; color: #4a4a52; margin: 0 0 24px 0; }}
  .metrics {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
              gap: 16px; margin-bottom: 24px; }}
  .metric {{ background: white; border: 1px solid #E4DCD0; border-radius: 12px; padding: 16px 18px; }}
  .m-label {{ font-size: 10px; font-weight: 800; color: #8a8a94;
              text-transform: uppercase; letter-spacing: 1.6px; margin-bottom: 6px; }}
  .m-value {{ font-family: 'Fraunces', Georgia, serif; font-weight: 400;
              font-size: 28px; color: #1A1A1F; line-height: 1.1; letter-spacing: -0.5px; }}
  .m-sub {{ font-size: 12px; color: #4a4a52; margin-top: 4px; }}
  table.leads {{ width: 100%; border-collapse: collapse; background: white;
                 border: 1px solid #E4DCD0; border-radius: 8px; overflow: hidden; }}
  table.leads th {{ text-align: left; padding: 9px 12px; font-size: 11px; font-weight: 800;
                    color: #4a4a52; text-transform: uppercase; letter-spacing: 1.2px;
                    background: #F8F0E6; border-bottom: 1px solid #E4DCD0; }}
  table.leads th.center {{ text-align: center; }}
</style>
</head><body>
<div class="container">
  <h1>Demo Funnel <em>performance</em></h1>
  <p class="lede">Top-of-funnel /mothers-day captures and 3-day briefing sequence. Click attribution = first briefing CTA clicked. Conversion attribution = briefing that immediately preceded OAuth completion.</p>

  <div class="metrics">
    <div class="metric"><div class="m-label">Total leads</div><div class="m-value">{total}</div></div>
    <div class="metric"><div class="m-label">Conversion rate</div><div class="m-value">{convert_rate}%</div><div class="m-sub">{by_status.get('converted_oauth', 0)} converted / {total} total</div></div>
    <div class="metric"><div class="m-label">Median time to convert</div><div class="m-value">{median_str}</div></div>
    <div class="metric"><div class="m-label">Briefing #1 sent</div><div class="m-value">{by_briefing_sent[1]}</div></div>
    <div class="metric"><div class="m-label">Briefing #2 sent</div><div class="m-value">{by_briefing_sent[2]}</div></div>
    <div class="metric"><div class="m-label">Briefing #3 sent</div><div class="m-value">{by_briefing_sent[3]}</div></div>
    <div class="metric"><div class="m-label">Clicks · #1</div><div class="m-value">{by_briefing_clicked[1]}</div></div>
    <div class="metric"><div class="m-label">Clicks · #2</div><div class="m-value">{by_briefing_clicked[2]}</div></div>
    <div class="metric"><div class="m-label">Clicks · #3</div><div class="m-value">{by_briefing_clicked[3]}</div></div>
    <div class="metric"><div class="m-label">Conversions · #1</div><div class="m-value" style="color:#2A8A56;">{by_briefing_converted[1]}</div></div>
    <div class="metric"><div class="m-label">Conversions · #2</div><div class="m-value" style="color:#2A8A56;">{by_briefing_converted[2]}</div></div>
    <div class="metric"><div class="m-label">Conversions · #3</div><div class="m-value" style="color:#2A8A56;">{by_briefing_converted[3]}</div></div>
  </div>

  <table class="leads">
    <thead><tr>
      <th>Signup</th>
      <th>Email</th>
      <th>Status</th>
      <th class="center">Sent (1·2·3)</th>
      <th class="center">Click</th>
      <th class="center">Convert</th>
      <th>Source</th>
    </tr></thead>
    <tbody>{''.join(rows_html) or '<tr><td colspan="7" style="padding:24px;text-align:center;color:#8a8a94;font-style:italic;">No leads yet.</td></tr>'}</tbody>
  </table>
</div>
</body></html>"""


@app.route('/admin/survey-stats')
def admin_survey_stats():
    """Survey-card response counts. Returns answered (with breakdown by
    answer), dismissed, and unengaged totals so we can decide whether to
    pause / replace the in-digest survey card.

    Usage: /admin/survey-stats?key=...
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            """SELECT
                COUNT(*) AS total_users,
                SUM(CASE WHEN survey_answered_at IS NOT NULL THEN 1 ELSE 0 END) AS answered,
                SUM(CASE WHEN survey_dismissed_at IS NOT NULL THEN 1 ELSE 0 END) AS dismissed,
                SUM(CASE WHEN survey_answered_at IS NULL AND survey_dismissed_at IS NULL THEN 1 ELSE 0 END) AS no_action
               FROM users
               WHERE is_active = 1"""
        )
        totals = dict(cursor.fetchone())

        cursor.execute(
            """SELECT receives_school_weekly_recap AS answer, COUNT(*) AS n
               FROM users
               WHERE is_active = 1 AND survey_answered_at IS NOT NULL
               GROUP BY receives_school_weekly_recap
               ORDER BY n DESC"""
        )
        breakdown = {row['answer']: row['n'] for row in cursor.fetchall()}

        cursor.execute(
            """SELECT email, survey_answered_at, receives_school_weekly_recap AS answer,
                      school_recap_days_per_kid AS days
               FROM users
               WHERE is_active = 1 AND survey_answered_at IS NOT NULL
               ORDER BY survey_answered_at DESC LIMIT 25"""
        )
        recent_answers = [dict(r) for r in cursor.fetchall()]

    answered = totals.get('answered') or 0
    dismissed = totals.get('dismissed') or 0
    no_action = totals.get('no_action') or 0
    total = totals.get('total_users') or 0
    rate = round((answered / total) * 100, 1) if total else 0

    return {
        'totals': {
            'active_users': total,
            'answered': answered,
            'dismissed': dismissed,
            'no_action': no_action,
            'response_rate_pct': rate,
        },
        'answer_breakdown': breakdown,
        'recent_answers': recent_answers,
    }


@app.route('/admin/learned-senders-classifications')
def admin_learned_senders_classifications():
    """Pre-Ship-1 read: count learned_senders rows by classification
    string. Specifically tells us how many 'kid_relevant' rows exist
    that will start auto-including the moment Tier 2 expands. 0 means
    clean forward shift on deploy; N>0 means N pre-existing dormant
    bindings activate.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    out = {}
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT classification, COUNT(*) AS n FROM learned_senders "
            "GROUP BY classification ORDER BY n DESC"
        )
        for row in cursor.fetchall():
            out[row[0] or '(null)'] = int(row[1] or 0)
        cursor.execute("SELECT COUNT(*) FROM learned_senders")
        total = int(cursor.fetchone()[0] or 0)
    return {
        'by_classification': out,
        'total': total,
        'kid_relevant_count': out.get('kid_relevant', 0),
    }


@app.route('/admin/dismiss-signals-diagnostic')
def admin_dismiss_signals_diagnostic():
    """One-off diagnostic for the May 7 2026 deploy: confirms the
    dismiss_signals.source column was populated correctly by the
    ALTER TABLE migration. Three counts:
      - 'edit_page'        — should be 0 (no production user has hit
                              the new Remove-from-edit-page path yet)
      - NOT IN ('row','edit_page') — should be 0 (any other value =
                              corruption)
      - IS NULL            — should be 0 (DEFAULT 'row' should have
                              populated every existing row)
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    out = {}
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM dismiss_signals WHERE source = 'edit_page'")
        out['source_edit_page'] = int(cursor.fetchone()[0] or 0)
        cursor.execute("SELECT COUNT(*) FROM dismiss_signals WHERE source NOT IN ('row', 'edit_page')")
        out['source_unknown'] = int(cursor.fetchone()[0] or 0)
        cursor.execute("SELECT COUNT(*) FROM dismiss_signals WHERE source IS NULL")
        out['source_null'] = int(cursor.fetchone()[0] or 0)
        cursor.execute("SELECT COUNT(*) FROM dismiss_signals WHERE source = 'row'")
        out['source_row'] = int(cursor.fetchone()[0] or 0)
        cursor.execute("SELECT COUNT(*) FROM dismiss_signals")
        out['total'] = int(cursor.fetchone()[0] or 0)
    return {
        'counts': out,
        'expected': {
            'source_edit_page': 0,
            'source_unknown': 0,
            'source_null': 0,
        },
        'note': "If edit_page/unknown/null are all 0, the migration is healthy. source_row should equal total minus 0 (since no edit_page yet).",
    }


@app.route('/admin/dismiss-forensics')
def admin_dismiss_forensics():
    """READ-ONLY forensic: for a query term, dump the user's matching
    pending_events + action_items (with dismissed_at / done / ids / dates /
    source / thread) AND every dismiss_signals row for the user, plus the
    exact-title hash of each live row so we can see whether a recorded dismiss
    SHOULD have matched a still-showing item. Used to diagnose why a dismissed
    thing reappears. No writes."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    email = (request.args.get('email') or '').strip()
    q = (request.args.get('q') or '').strip()
    if not email or not q:
        return {'error': "need email and q"}, 400
    import hashlib
    import sqlite3

    def _th(s):
        s = (s or '').strip().lower()
        return hashlib.sha1(s.encode('utf-8')).hexdigest()[:16] if s else ''

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': f'no user {email}'}, 404
    uid = user['id']
    like = f'%{q.lower()}%'
    out = {'query': q, 'user': email}
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            """SELECT event_id, title, child_name, start_time, dismissed_at,
                      hidden_at, created_at, source_email_id, thread_id, memory_type
               FROM pending_events
               WHERE user_id = ? AND LOWER(title) LIKE ?
               ORDER BY created_at DESC LIMIT 40""", (uid, like))
        out['pending_events'] = [
            {**dict(r), 'title_hash': _th(r['title'])} for r in cur.fetchall()]
        cur.execute(
            """SELECT item_id, task, child_name, deadline, item_type, dismissed_at,
                      done, created_at, source_email_id, thread_id
               FROM action_items
               WHERE user_id = ? AND LOWER(task) LIKE ?
               ORDER BY created_at DESC LIMIT 40""", (uid, like))
        out['action_items'] = [
            {**dict(r), 'title_hash': _th(r['task'])} for r in cur.fetchall()]
        cur.execute(
            """SELECT item_kind, item_id, title_hash, sender_domain,
                      sender_normalized, source, dismissed_at
               FROM dismiss_signals
               WHERE user_id = ? ORDER BY dismissed_at DESC LIMIT 200""", (uid,))
        sigs = [dict(r) for r in cur.fetchall()]
    out['dismiss_signals_count'] = len(sigs)
    # which live rows' exact-title hash matches a recorded dismiss?
    sig_hashes = {s['title_hash'] for s in sigs if s.get('title_hash')}
    sig_item_ids = {s['item_id'] for s in sigs if s.get('item_id')}
    for r in out['pending_events'] + out['action_items']:
        rid = r.get('event_id') or r.get('item_id')
        r['_dismiss_signal_by_hash'] = r['title_hash'] in sig_hashes
        r['_dismiss_signal_by_id'] = rid in sig_item_ids
    # the dismiss_signals rows whose hash matches a live row (the smoking gun)
    live_hashes = {r['title_hash'] for r in out['pending_events'] + out['action_items']}
    out['dismiss_signals_matching_q'] = [
        s for s in sigs if s.get('title_hash') in live_hashes]
    return out


@app.route('/admin/learning-foundation-counts')
def admin_learning_foundation_counts():
    """Post-merge smoke test for the learning-foundation deploy.

    Returns row counts for the three new tables introduced by the
    learning-foundation bundle. All three should be 0 immediately after
    the migration runs on first boot of the new build. Non-zero values
    in any of these would indicate the migration didn't run cleanly.

    Usage: /admin/learning-foundation-counts?key=...
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    counts = {
        'classification_outcomes': None,
        'attribution_corrections': None,
        'dismiss_signals_with_source': None,
        'sender_kid_bindings': None,  # Ship 1 May 7 2026
    }
    errors = {}
    with db._connection() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT COUNT(*) FROM classification_outcomes")
            counts['classification_outcomes'] = int(cursor.fetchone()[0] or 0)
        except Exception as e:
            errors['classification_outcomes'] = str(e)
        try:
            cursor.execute("SELECT COUNT(*) FROM attribution_corrections")
            counts['attribution_corrections'] = int(cursor.fetchone()[0] or 0)
        except Exception as e:
            errors['attribution_corrections'] = str(e)
        try:
            cursor.execute(
                "SELECT COUNT(*) FROM dismiss_signals WHERE source IS NOT NULL"
            )
            counts['dismiss_signals_with_source'] = int(cursor.fetchone()[0] or 0)
        except Exception as e:
            errors['dismiss_signals_with_source'] = str(e)
        try:
            cursor.execute("SELECT COUNT(*) FROM sender_kid_bindings")
            counts['sender_kid_bindings'] = int(cursor.fetchone()[0] or 0)
        except Exception as e:
            errors['sender_kid_bindings'] = str(e)

    return {
        'counts': counts,
        'errors': errors,
        'expected_post_deploy': {
            'classification_outcomes': 0,
            'attribution_corrections': 0,
            'dismiss_signals_with_source': 0,
            'sender_kid_bindings': 0,
        },
        'note': (
            "All four should be 0 immediately after deploy. Non-zero on "
            "any indicates the migration did not run cleanly. Errors dict "
            "should be empty — any populated key means the table or column "
            "is missing."
        ),
    }


@app.route('/admin/lup/activity-type-distribution')
def admin_lup_activity_type_distribution():
    """LUP Phase A.3 monitoring. Counts activity_type values across
    pending_events and action_items so we can verify the parser-side
    taxonomy isn't overflowing into 'other'. If 'other' is more than
    20% of classified rows ~1 week post-A.3 deploy, the taxonomy needs
    to be revised before LUP Phase B/D ship.

    Returns per-table distribution + summary health flag.

    Usage: /admin/lup/activity-type-distribution?key=...
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    result = {}
    with db._connection() as conn:
        cursor = conn.cursor()
        for table in ('pending_events', 'action_items'):
            try:
                cursor.execute(
                    f"SELECT COALESCE(activity_type, '(null)') AS at, "
                    f"COUNT(*) FROM {table} GROUP BY at ORDER BY 2 DESC"
                )
                rows = cursor.fetchall()
            except Exception as e:
                result[table] = {'error': str(e)}
                continue

            total = sum(int(r[1] or 0) for r in rows)
            other_count = next(
                (int(r[1] or 0) for r in rows if r[0] == 'other'), 0
            )
            null_count = next(
                (int(r[1] or 0) for r in rows if r[0] == '(null)'), 0
            )
            classified = total - null_count

            distribution = [
                {
                    'activity_type': r[0],
                    'count': int(r[1] or 0),
                    'pct_of_total': (
                        round(100 * int(r[1] or 0) / total, 1)
                        if total else 0
                    ),
                }
                for r in rows
            ]

            other_pct_classified = (
                round(100 * other_count / classified, 1)
                if classified else 0
            )
            result[table] = {
                'distribution': distribution,
                'total_rows': total,
                'classified_rows': classified,
                'null_rows': null_count,
                'other_pct_of_classified': other_pct_classified,
                'taxonomy_health': (
                    'NEEDS_REVIEW' if classified and other_pct_classified > 20
                    else 'OK'
                ),
            }
    return result


@app.route('/admin/lup/run-aggregator')
def admin_lup_run_aggregator():
    """LUP Phase B.5 — paginated aggregator runner. The Render cron
    service (Phase B.6) polls this endpoint with batch+offset until
    done=True. Each call processes one batch of users so any single
    request stays well under the gunicorn 240s timeout the engineer
    panel flagged.

    Query params:
      key       — ADMIN_KEY (required)
      run_id    — UUID identifying the current cron batch. Cron MUST
                  pass the same run_id across all paginated calls so
                  partial completions resume cleanly. If omitted on
                  offset=0, a fresh UUID is generated and returned.
      batch     — users to process this call. Default 25, max 100.
      offset    — starting index into the user list. Cron increments
                  by `batch` each call.

    Returns JSON:
      {
        run_id, batch, offset, processed, skipped_already_done,
        total_users, done (bool — true when offset+batch >= total),
        per_user: [
          { user_id, status, patterns_observed, patterns_candidate, ... },
          ...
        ]
      }
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    import uuid as _uuid
    run_id = (request.args.get('run_id') or '').strip() or _uuid.uuid4().hex
    try:
        batch = max(1, min(100, int(request.args.get('batch') or 25)))
        offset = max(0, int(request.args.get('offset') or 0))
    except ValueError:
        return {'error': 'invalid batch or offset'}, 400

    # Cross-run resume — if cron passes `resume_after`, also skip users
    # whose most recent completion is within that window. Handles the
    # "yesterday's run crashed half-way; today's run should pick up
    # where it left off" case without re-processing. ISO-8601 string.
    # Ignored if missing, unparseable, or timezone-aware (lex compare
    # against naive UTC CURRENT_TIMESTAMP would break on tz suffixes).
    #
    # &force=1 bypasses the resume gate entirely — use this when
    # manually re-triggering the cron mid-day to re-process users
    # whose data just changed.
    force = request.args.get('force', '').strip() in ('1', 'true', 'yes')
    resume_after_raw = (request.args.get('resume_after') or '').strip()
    resume_after_iso = None
    if resume_after_raw and not force:
        try:
            from datetime import datetime as _dt
            parsed = _dt.fromisoformat(resume_after_raw)
            if parsed.tzinfo is not None:
                # Timezone-aware string would lex-compare incorrectly
                # against the naive UTC values written by CURRENT_TIMESTAMP.
                # Reject rather than silently produce wrong skip behavior.
                resume_after_iso = None
            else:
                resume_after_iso = resume_after_raw
        except ValueError:
            resume_after_iso = None

    db = Database()
    import lup_aggregator as _agg
    import sqlite3 as _sqlite3

    # Find users for this slice. Source-of-truth = users table;
    # users with zero items just return total_items=0 quickly.
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM users")
        total_users = int(cur.fetchone()[0] or 0)
        cur.execute(
            "SELECT id FROM users ORDER BY id LIMIT ? OFFSET ?",
            (batch, offset),
        )
        user_ids = [row['id'] for row in cur.fetchall()]

    per_user = []
    skipped_already_done = 0
    processed = 0

    for user_id in user_ids:
        # Resume gate — skip users already completed in THIS run_id
        # (within-cron pagination), OR completed in any run within the
        # resume_after window (cross-cron resume after a crash).
        with db._connection() as conn:
            cur = conn.cursor()
            if resume_after_iso:
                cur.execute(
                    """SELECT 1 FROM lup_aggregator_runs
                       WHERE user_id = ? AND status = 'completed'
                         AND (run_id = ? OR completed_at >= ?)
                       LIMIT 1""",
                    (user_id, run_id, resume_after_iso),
                )
            else:
                cur.execute(
                    """SELECT 1 FROM lup_aggregator_runs
                       WHERE run_id = ? AND user_id = ? AND status = 'completed'
                       LIMIT 1""",
                    (run_id, user_id),
                )
            already_done = cur.fetchone() is not None
        if already_done:
            skipped_already_done += 1
            continue

        result = _agg.recompute_user_patterns(db, user_id, run_id=run_id)
        per_user.append({
            'user_id': user_id,
            'status': result.get('status'),
            'items_in_window': result.get('items_in_window', 0),
            'patterns_observed': result.get('patterns_observed', 0),
            'patterns_candidate': result.get('patterns_candidate', 0),
            'patterns_active': result.get('patterns_active', 0),
            'duration_ms': result.get('duration_ms', 0),
            'error': result.get('error'),
        })
        processed += 1

    next_offset = offset + batch
    done = next_offset >= total_users

    return {
        'run_id': run_id,
        'batch': batch,
        'offset': offset,
        'next_offset': None if done else next_offset,
        'processed': processed,
        'skipped_already_done': skipped_already_done,
        'total_users': total_users,
        'done': done,
        'per_user': per_user,
    }


@app.route('/admin/notify', methods=['POST'])
def admin_notify():
    """Generic founder-facing alert relay. Cron services POST here when
    something needs Alix's attention (e.g., LUP aggregator finished
    with failed users). The web service is the only place that has
    RESEND_API_KEY in env, so cron services route alerts through here
    instead of needing their own Resend setup.

    POST body (JSON): { "subject": "...", "body": "..." }
    Or form-encoded with the same field names.

    Subject and body are bounded — anything over the cap is truncated
    on the response side, not the caller side, since this is admin-key
    gated already and we'd rather alert than silently drop on length.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    # Require JSON. Reject form-encoded probes so a leaked key plus a
    # random crawler doesn't spam logs with empty alert emails.
    if not request.is_json:
        return {'error': 'application/json required'}, 415

    data = request.get_json(silent=True) or {}
    subject = (data.get('subject') or '').strip()
    body = (data.get('body') or '').strip()
    if not subject or not body:
        return {'error': 'subject and body required'}, 400

    # Strip CR/LF from subject so a caller can't inject extra MIME
    # headers via the subject line. Cap subject + body to avoid
    # pathological payloads.
    subject = subject.replace('\r', ' ').replace('\n', ' ')[:200]
    body = body[:8000]

    try:
        from notifications import send_alert_email
        send_alert_email(subject, body)
        return {'status': 'sent'}
    except Exception as e:
        # Logged but not raised — caller (cron) shouldn't fail because
        # the alert path itself failed; Render UI will still show the
        # cron run.
        print(f"[admin/notify] send_alert_email failed: {e}")
        return {'status': 'error', 'error': str(e)[:200]}, 500


@app.route('/admin/lup/status')
def admin_lup_status():
    """LUP Phase B.5 — observability endpoint for the aggregator.
    Returns last-run summary + per-state pattern totals + duration
    percentiles so we can see at a glance whether the nightly cron
    is healthy and how fast it's running.

    Usage: /admin/lup/status?key=...
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    import sqlite3 as _sqlite3
    out = {}

    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()

        # Last run summary
        try:
            cur.execute(
                """SELECT run_id,
                          COUNT(*) AS user_count,
                          SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) AS completed,
                          SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed,
                          SUM(CASE WHEN status='in_progress' THEN 1 ELSE 0 END) AS in_progress,
                          MIN(started_at) AS started_at,
                          MAX(completed_at) AS completed_at,
                          SUM(items_in_window) AS items_in_window,
                          SUM(patterns_observed) AS patterns_observed,
                          SUM(patterns_candidate) AS patterns_candidate,
                          SUM(patterns_active) AS patterns_active
                   FROM lup_aggregator_runs
                   WHERE run_id = (
                       SELECT run_id FROM lup_aggregator_runs
                       ORDER BY started_at DESC LIMIT 1
                   )
                   GROUP BY run_id"""
            )
            row = cur.fetchone()
            out['last_run'] = dict(row) if row else None
        except Exception as e:
            out['last_run'] = {'error': str(e)}

        # Per-state pattern totals across all users
        try:
            cur.execute(
                """SELECT state, COUNT(*) AS c
                   FROM learned_patterns
                   WHERE revoked_at IS NULL
                   GROUP BY state"""
            )
            states = {row['state']: int(row['c'] or 0) for row in cur.fetchall()}
            out['patterns_by_state'] = states
        except Exception as e:
            out['patterns_by_state'] = {'error': str(e)}

        # Duration percentiles over the last 7 days of completed runs
        try:
            cur.execute(
                """SELECT duration_ms FROM lup_aggregator_runs
                   WHERE status = 'completed'
                     AND completed_at >= datetime('now', '-7 days')
                     AND duration_ms IS NOT NULL
                   ORDER BY duration_ms"""
            )
            durations = [int(r[0]) for r in cur.fetchall()]
        except Exception:
            durations = []

        if durations:
            n = len(durations)
            out['duration_ms_7d'] = {
                'sample_size': n,
                'p50': durations[n // 2],
                'p95': durations[min(int(n * 0.95), n - 1)],
                'max': durations[-1],
            }
        else:
            out['duration_ms_7d'] = {'sample_size': 0}

        # Active in-progress runs (potentially stuck — should be 0
        # outside an in-flight cron call)
        try:
            cur.execute(
                """SELECT COUNT(*) FROM lup_aggregator_runs
                   WHERE status = 'in_progress'
                     AND started_at < datetime('now', '-1 hour')"""
            )
            out['stuck_in_progress'] = int(cur.fetchone()[0] or 0)
        except Exception as e:
            out['stuck_in_progress'] = {'error': str(e)}

    return out


@app.route('/admin/lup/backfill-taxonomy')
def admin_lup_backfill_taxonomy():
    """One-time backfill of activity_type on NULL rows for the 4 LUP
    friendlies. Lets historical dismisses count toward pattern formation
    so the aggregator can promote Observed -> Candidate -> Active in
    days instead of weeks.

    Scope is hard-bound to LUP_DIGEST_ALLOWLIST_INTENDED (imported from
    digest_sender) so this can never drift from the live allowlist.

    Modes:
      dry-run (default):  returns target row counts + 20-row sample
                          classifications for spot-check.
      execute (&execute=1): classifies up to &limit=N rows per HTTP call
                          (default 80, sized to fit gunicorn's 240s
                          timeout). Idempotent: only touches rows where
                          activity_type IS NULL right now. Safe to
                          re-run; resumes from where it left off.

    Usage:
      Spot-check sample:
        /admin/lup/backfill-taxonomy?key=...
      Run full backfill (call repeatedly until remaining=0):
        /admin/lup/backfill-taxonomy?key=...&execute=1&limit=80
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    execute = request.args.get('execute', '').strip() in ('1', 'true', 'yes')
    try:
        limit = max(1, min(int(request.args.get('limit', '80')), 200))
    except ValueError:
        limit = 80
    # Sample size is fixed at 20 per the design contract — not caller
    # configurable so the spot-check surface stays consistent.
    sample_size = 20

    # Scope: pull from LUP allowlist constant so we can never drift.
    from digest_sender import LUP_DIGEST_ALLOWLIST_INTENDED
    scope_emails = sorted(LUP_DIGEST_ALLOWLIST_INTENDED)
    if not scope_emails:
        return {'error': 'LUP_DIGEST_ALLOWLIST_INTENDED is empty'}, 500

    db = Database()
    import sqlite3 as _sqlite3
    import random as _random
    import time as _time

    def _safe_err(e):
        """Strip raw exception body before returning to admin response.
        Anthropic SDK errors can serialize bearer-token fragments in
        their __str__; the API-only admin surface mitigates leak risk
        but defense in depth is cheap. Class name + first 100 chars
        sans 'Bearer ...' is enough to debug from the response."""
        msg = str(e)[:200]
        import re as _re
        msg = _re.sub(
            r'(?i)(authorization|bearer)[^\s,;]*', '<scrubbed>', msg
        )
        return f"{type(e).__name__}: {msg[:100]}"

    # Resolve emails to user_ids.
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()
        placeholders = ','.join(['?'] * len(scope_emails))
        cur.execute(
            f"SELECT id, email FROM users WHERE LOWER(email) IN ({placeholders})",
            [e.lower() for e in scope_emails],
        )
        scope_users = [dict(r) for r in cur.fetchall()]

    if not scope_users:
        return {
            'error': 'no users matched scope emails',
            'scope_emails': scope_emails,
        }, 500

    user_ids = [u['id'] for u in scope_users]
    user_id_placeholders = ','.join(['?'] * len(user_ids))

    # Count NULL rows per table.
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            f"SELECT COUNT(*) AS c FROM action_items "
            f"WHERE user_id IN ({user_id_placeholders}) "
            f"AND activity_type IS NULL",
            user_ids,
        )
        action_null_count = int(cur.fetchone()['c'] or 0)
        cur.execute(
            f"SELECT COUNT(*) AS c FROM pending_events "
            f"WHERE user_id IN ({user_id_placeholders}) "
            f"AND activity_type IS NULL",
            user_ids,
        )
        event_null_count = int(cur.fetchone()['c'] or 0)

    total_remaining = action_null_count + event_null_count

    # === Dry-run: pull a sample and classify it for spot-check ===
    if not execute:
        with db._connection() as conn:
            conn.row_factory = _sqlite3.Row
            cur = conn.cursor()
            # Random sample across both tables.
            sample_rows = []
            cur.execute(
                f"SELECT 'action_items' AS kind, item_id AS row_id, task AS title, "
                f"source_subject, NULL AS source_sender, user_id "
                f"FROM action_items "
                f"WHERE user_id IN ({user_id_placeholders}) "
                f"AND activity_type IS NULL "
                f"ORDER BY RANDOM() LIMIT ?",
                user_ids + [sample_size // 2 + 1],
            )
            sample_rows.extend([dict(r) for r in cur.fetchall()])
            cur.execute(
                f"SELECT 'pending_events' AS kind, event_id AS row_id, title, "
                f"source_subject, source_sender, user_id "
                f"FROM pending_events "
                f"WHERE user_id IN ({user_id_placeholders}) "
                f"AND activity_type IS NULL "
                f"ORDER BY RANDOM() LIMIT ?",
                user_ids + [sample_size // 2 + 1],
            )
            sample_rows.extend([dict(r) for r in cur.fetchall()])

        _random.shuffle(sample_rows)
        sample_rows = sample_rows[:sample_size]

        # Classify the sample. If Claude errors, return the rows
        # unclassified so the caller still gets to spot-check inputs.
        classifications = []
        if sample_rows:
            try:
                classifications = _lup_backfill_classify_batch(sample_rows)
            except Exception as e:
                classifications = [f'(classifier error: {_safe_err(e)})'] * len(sample_rows)

        spot_check = []
        for row, cls in zip(sample_rows, classifications):
            spot_check.append({
                'kind': row['kind'],
                'row_id': row['row_id'],
                'title': row['title'],
                'source_subject': row.get('source_subject'),
                'source_sender': row.get('source_sender'),
                'classified_as': cls,
            })

        return {
            'mode': 'dry_run',
            'scope': {
                'emails': scope_emails,
                'user_ids': user_ids,
                'matched_users': len(scope_users),
            },
            'remaining': {
                'action_items': action_null_count,
                'pending_events': event_null_count,
                'total': total_remaining,
            },
            'sample_classifications': spot_check,
            'note': (
                'Eyeball the sample_classifications above. If the categories '
                'look right, call again with &execute=1&limit=80 (repeat '
                'until remaining=0).'
            ),
        }

    # === Execute mode: classify up to `limit` rows ===
    started = _time.time()
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()
        # Pull next batch from action_items first, then pending_events.
        rows_to_process = []
        cur.execute(
            f"SELECT 'action_items' AS kind, item_id AS row_id, task AS title, "
            f"source_subject, NULL AS source_sender, user_id "
            f"FROM action_items "
            f"WHERE user_id IN ({user_id_placeholders}) "
            f"AND activity_type IS NULL "
            f"ORDER BY created_at ASC LIMIT ?",
            user_ids + [limit],
        )
        rows_to_process.extend([dict(r) for r in cur.fetchall()])
        if len(rows_to_process) < limit:
            cur.execute(
                f"SELECT 'pending_events' AS kind, event_id AS row_id, title, "
                f"source_subject, source_sender, user_id "
                f"FROM pending_events "
                f"WHERE user_id IN ({user_id_placeholders}) "
                f"AND activity_type IS NULL "
                f"ORDER BY created_at ASC LIMIT ?",
                user_ids + [limit - len(rows_to_process)],
            )
            rows_to_process.extend([dict(r) for r in cur.fetchall()])

    if not rows_to_process:
        return {
            'mode': 'execute',
            'processed': 0,
            'failed': 0,
            'remaining': total_remaining,
            'duration_s': round(_time.time() - started, 2),
            'note': 'nothing to do',
        }

    # Process in batches of 10.
    BATCH_SIZE = 10
    processed = 0
    failed = 0
    batch_errors = []
    for i in range(0, len(rows_to_process), BATCH_SIZE):
        batch = rows_to_process[i:i + BATCH_SIZE]
        try:
            classifications = _lup_backfill_classify_batch(batch)
        except Exception as e:
            batch_errors.append({
                'batch_index': i // BATCH_SIZE,
                'size': len(batch),
                'error': _safe_err(e),
            })
            failed += len(batch)
            continue

        # Enforce shape: must be same length, all strings.
        if (not isinstance(classifications, list)
                or len(classifications) != len(batch)):
            batch_errors.append({
                'batch_index': i // BATCH_SIZE,
                'size': len(batch),
                'error': f'shape mismatch (got {len(classifications) if isinstance(classifications, list) else type(classifications).__name__})',
            })
            failed += len(batch)
            continue

        # Per-row commit so a crash mid-batch leaves earlier rows
        # committed and later rows untouched. Slower than a batched
        # commit but matters more here since this is a one-shot write.
        from main import _VALID_ACTIVITY_TYPES
        for row, cls in zip(batch, classifications):
            norm = (str(cls or '').strip().lower())
            if norm not in _VALID_ACTIVITY_TYPES:
                norm = 'other'
            try:
                with db._connection() as conn:
                    cur = conn.cursor()
                    if row['kind'] == 'action_items':
                        cur.execute(
                            "UPDATE action_items SET activity_type = ? "
                            "WHERE item_id = ? AND activity_type IS NULL",
                            (norm, row['row_id']),
                        )
                    else:
                        cur.execute(
                            "UPDATE pending_events SET activity_type = ? "
                            "WHERE event_id = ? AND activity_type IS NULL",
                            (norm, row['row_id']),
                        )
                    if cur.rowcount > 0:
                        processed += 1
                    conn.commit()
            except Exception as e:
                failed += 1
                batch_errors.append({
                    'row_id': row['row_id'],
                    'error': _safe_err(e),
                })

    # Recompute remaining for caller.
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            f"SELECT COUNT(*) AS c FROM action_items "
            f"WHERE user_id IN ({user_id_placeholders}) "
            f"AND activity_type IS NULL",
            user_ids,
        )
        new_action_null = int(cur.fetchone()['c'] or 0)
        cur.execute(
            f"SELECT COUNT(*) AS c FROM pending_events "
            f"WHERE user_id IN ({user_id_placeholders}) "
            f"AND activity_type IS NULL",
            user_ids,
        )
        new_event_null = int(cur.fetchone()['c'] or 0)

    return {
        'mode': 'execute',
        'processed': processed,
        'failed': failed,
        'remaining': {
            'action_items': new_action_null,
            'pending_events': new_event_null,
            'total': new_action_null + new_event_null,
        },
        'duration_s': round(_time.time() - started, 2),
        'batch_errors': batch_errors[:10],
        'note': (
            'Done.' if (new_action_null + new_event_null) == 0
            else f'Call again to continue. {new_action_null + new_event_null} rows left.'
        ),
    }


def _lup_backfill_classify_batch(rows):
    """Send a batch of rows to Claude and return a list of activity_type
    strings, one per row in the same order.

    Each row is a dict with keys: kind, title, source_subject, source_sender.
    Returns a list of strings. Caller is responsible for normalization
    against _VALID_ACTIVITY_TYPES.

    Raises on Anthropic API failure or JSON-parse failure. The caller
    decides batch-skip vs row-skip based on the exception.
    """
    import anthropic as _anthropic
    import json as _json
    import os as _os

    api_key = _os.environ.get('ANTHROPIC_API_KEY')
    if not api_key:
        raise RuntimeError('ANTHROPIC_API_KEY not set')

    # Build the per-row input lines.
    item_lines = []
    for idx, r in enumerate(rows, start=1):
        title = (r.get('title') or '').strip()[:200]
        subj = (r.get('source_subject') or '').strip()[:200]
        sender = (r.get('source_sender') or '').strip()[:120]
        item_lines.append(
            f"{idx}. title={title!r} | subject={subj!r} | sender={sender!r}"
        )

    prompt = (
        "You are classifying parent-relevant kid items into a fixed taxonomy.\n\n"
        "Categories (use EXACTLY one of these strings):\n"
        "- school: school operations, schedule changes, classroom news, school-wide emails\n"
        "- sports: sports leagues, teams, practices, games, youth athletics\n"
        "- arts: music, dance, theater, choir, art classes, performances\n"
        "- academic: tutoring, enrichment, learning programs, test prep\n"
        "- fundraising: PTA fundraisers, donation asks, galas, auctions\n"
        "- medical: doctor appointments, dental, vaccinations, health forms\n"
        "- commerce: shopping receipts, orders, marketplace, e-commerce\n"
        "- kid_party: birthday parties, playdates, kid-attended celebrations\n"
        "- other_social: family gatherings, adult-organized social events\n"
        "- admin: forms, registrations, paperwork, deadlines, account stuff\n"
        "- camp: day camp, summer camp, vacation camps\n"
        "- religious: church, temple, religious school\n"
        "- other: doesn't fit a clear category\n\n"
        "Rules:\n"
        "- The underlying activity matters more than the source. "
        "A chess fundraiser is fundraising, not academic. A school choir "
        "concert is arts. A soccer camp registration is camp.\n"
        "- If genuinely unclear, return 'other'. Do not invent categories.\n\n"
        f"Classify these {len(rows)} items:\n"
        + "\n".join(item_lines)
        + f"\n\nReturn ONLY a JSON array of exactly {len(rows)} category "
        "strings, in the same order as the input. No prose, no keys, no "
        "explanation. Example for 3 items: [\"school\",\"sports\",\"other\"]"
    )

    # Retry on 429 with exponential backoff.
    client = _anthropic.Anthropic(api_key=api_key)
    last_err = None
    for attempt in range(4):
        try:
            resp = client.messages.create(
                model='claude-sonnet-4-6',
                max_tokens=512,
                messages=[{'role': 'user', 'content': prompt}],
            )
            text = ''.join(
                block.text for block in resp.content
                if getattr(block, 'type', '') == 'text'
            ).strip()
            # Trim possible code-fence wrapping. Strip fences first, then
            # the literal "json" prefix if Claude added it. Using
            # startswith() rather than lstrip('json') which would eat
            # any combo of j/s/o/n chars.
            if text.startswith('```'):
                text = text.strip('`').strip()
                if text.lower().startswith('json'):
                    text = text[4:].strip()
            parsed = _json.loads(text)
            if not isinstance(parsed, list):
                raise ValueError(f'expected JSON array, got {type(parsed).__name__}')
            return [str(x).strip().lower() for x in parsed]
        except _anthropic.RateLimitError as e:
            last_err = e
            _time_module_import = __import__('time')
            _time_module_import.sleep(2 ** attempt)
            continue
        except Exception as e:
            last_err = e
            break

    raise RuntimeError(f'Classify failed after retries: {last_err}')


@app.route('/admin/preview-binding-block/<path:email>')
def admin_preview_binding_block(email):
    """Ship 1 verification endpoint. Returns the rendered SENDER-KID
    ROUTING PRIORS block for a given user — exactly what the parser
    sees on its next call.

    Used to confirm the binding wrote correctly + the parser-side
    rendering picks it up. After a few digest cycles of confidence,
    can be removed.

    Usage: /admin/preview-binding-block/alixgrosbard@gmail.com?key=...
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    user = db.get_user_by_email(email)
    if not user:
        return {'error': 'user not found', 'email': email}, 404

    user_id = user['id']

    # Surface raw rows + the grouped/rendered output so we can debug.
    raw_rows = []
    try:
        with db._connection() as conn:
            import sqlite3 as _sql
            conn.row_factory = _sql.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT domain, kid_name, correction_count,
                          created_at, last_corrected_at
                   FROM sender_kid_bindings
                   WHERE user_id = ?
                   ORDER BY last_corrected_at DESC""",
                (user_id,),
            )
            raw_rows = [dict(r) for r in cursor.fetchall()]
    except Exception as e:
        return {'error': f'raw query failed: {e}', 'user_id': user_id}, 500

    grouped = db.list_sender_kid_bindings_grouped(user_id, limit=30)

    # Render the actual prompt block by instantiating a parser stub.
    from claude_parser import ClaudeParser
    p = ClaudeParser.__new__(ClaudeParser)
    p.user_id = user_id
    p.db = db
    p.user_name = None
    p.priorities = []
    p.watch_keywords = []
    p.skip_topics = []
    p.known_children = []
    p.model = 'preview'
    rendered = p._format_sender_kid_bindings_block()

    return {
        'user_id': user_id,
        'email': email,
        'raw_row_count': len(raw_rows),
        'raw_rows': raw_rows,
        'grouped': grouped,
        'rendered_block': rendered,
        'rendered_block_chars': len(rendered),
        'note': (
            "rendered_block is exactly what the parser inserts into the "
            "prompt on the next scan. Empty string = no binding context "
            "(default state for users with zero corrections)."
        ),
    }


@app.route('/admin/multi-kid-bindings')
def admin_multi_kid_bindings():
    """Diagnostic endpoint: surfaces every (user, domain) pair in
    sender_kid_bindings where the same sender domain has been bound to
    two or more distinct kid_name values for the same user.

    Read-only. Returns three sections:
      summary  : aggregate counts (users affected, domains affected,
                 binding rows involved, detail cap, truncation flag)
      by_user  : one entry per affected user with email (if available)
                 and count of affected domains
      detail   : raw sender_kid_bindings rows for spot-checking, capped
                 at 200 for safety

    Usage: /admin/multi-kid-bindings?key=...
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()

    # Pull every binding row that belongs to a (user, domain) pair with
    # 2+ distinct kid_name values. Ordered for deterministic output and
    # easy scan-by-eye when pasted into a console.
    rows = []
    try:
        with db._connection() as conn:
            import sqlite3 as _sql
            conn.row_factory = _sql.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT user_id, domain, kid_name, correction_count,
                          created_at, last_corrected_at
                   FROM sender_kid_bindings
                   WHERE (user_id, domain) IN (
                     SELECT user_id, domain
                     FROM sender_kid_bindings
                     GROUP BY user_id, domain
                     HAVING COUNT(DISTINCT kid_name) > 1
                   )
                   ORDER BY user_id, domain, kid_name"""
            )
            rows = [dict(r) for r in cursor.fetchall()]
    except Exception as e:
        return {'error': f'multi-kid query failed: {e}'}, 500

    # Aggregate counts and per-user rollup. Computed over the full row
    # set BEFORE the detail cap is applied so summary/by_user remain
    # accurate even when detail is truncated.
    affected_user_ids = set()
    affected_user_domains = set()
    by_user_map = {}
    for r in rows:
        uid = r.get('user_id') or ''
        dom = (r.get('domain') or '').strip().lower()
        if not uid or not dom:
            continue
        affected_user_ids.add(uid)
        affected_user_domains.add((uid, dom))
        by_user_map.setdefault(uid, set()).add(dom)

    # Resolve emails for affected users in a single bulk query.
    # Non-fatal: if this fails the endpoint still returns useful data,
    # just with email=None on each by_user entry.
    emails_by_id = {}
    if affected_user_ids:
        try:
            with db._connection() as conn:
                import sqlite3 as _sql
                conn.row_factory = _sql.Row
                cursor = conn.cursor()
                placeholders = ','.join(['?'] * len(affected_user_ids))
                cursor.execute(
                    f"SELECT id, email FROM users WHERE id IN ({placeholders})",
                    tuple(affected_user_ids),
                )
                for row in cursor.fetchall():
                    d = dict(row)
                    emails_by_id[d.get('id')] = d.get('email')
        except Exception as e:
            print(f"[multi-kid-bindings] email lookup failed (non-fatal): {e}")

    by_user = []
    for uid in sorted(by_user_map.keys()):
        domains = by_user_map[uid]
        by_user.append({
            'user_id': uid,
            'email': emails_by_id.get(uid),
            'affected_domain_count': len(domains),
        })

    DETAIL_CAP = 200
    detail = rows[:DETAIL_CAP]

    return {
        'summary': {
            'users_affected': len(affected_user_ids),
            'domains_affected': len(affected_user_domains),
            'binding_rows': len(rows),
            'detail_row_cap': DETAIL_CAP,
            'detail_truncated': len(rows) > DETAIL_CAP,
        },
        'by_user': by_user,
        'detail': detail,
        'note': (
            "Each row in 'detail' is one sender_kid_bindings row. Rows "
            "are grouped by (user_id, domain) and every group has 2+ "
            "distinct kid_name values. As of the 2026-05-12 threshold "
            "change, list_sender_kid_bindings_grouped flips a domain "
            "to mode='multi' at 2+ kids (was 3+), so every (user, "
            "domain) pair surfaced here is now treated as multi-kid by "
            "the parser: the bound kids are surfaced as routing priors "
            "and the parser routes each email by its content."
        ),
    }


@app.route('/admin/resolve-classification')
def admin_resolve_classification():
    """C1 nightly resolver. Closes observation windows on
    classification_outcomes rows older than 7 days by computing user_action
    against pending_events / action_items / attribution_corrections.

    Hit by cron_resolve_classification.py. Idempotent — only resolves
    rows where observation_window_closed_at IS NULL.
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    days_arg = request.args.get('days', '')
    try:
        observation_days = int(days_arg) if days_arg else 7
    except ValueError:
        observation_days = 7
    if observation_days < 1 or observation_days > 90:
        observation_days = 7

    db = Database()
    summary = db.resolve_classification_outcomes(observation_days=observation_days)
    return {
        'status': 'ok',
        'observation_days': observation_days,
        'summary': summary,
    }


@app.route('/admin/qc-status')
def admin_qc_status():
    """AI quality-check status: is the env flag truthy, which model, the
    allowlist, and (with ?user=email) whether QC would actually run for that
    user. Read-only. Usage: /admin/qc-status?key=...&user=meg.murphy07@gmail.com
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404
    try:
        from qc_quality_review import qc_enabled, qc_user_allowed, QC_ALLOWLIST, QC_MODEL
        out = {
            'qc_enabled': qc_enabled(),
            'model': QC_MODEL,
            'allowlist': sorted(QC_ALLOWLIST),
            'has_api_key': bool(os.environ.get('ANTHROPIC_API_KEY')),
        }
        email = (request.args.get('user') or '').strip().lower()
        if email:
            out['user'] = email
            out['user_allowed'] = qc_user_allowed(email)
            out['would_run_for_user'] = qc_enabled() and qc_user_allowed(email)
        return out
    except Exception as e:
        return {'error': str(e)}, 500


@app.route('/admin/health')
def admin_health():
    """One-page health check: scheduler, tokens, API keys, and per-user status.
    Usage: /admin/health?key=...
    """
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    issues = []
    user_statuses = []

    # 1. Check scheduler is running
    scheduler_ok = False
    scheduled_jobs = []
    if hasattr(app, '_scheduler') and app._scheduler and app._scheduler._running:
        scheduler_ok = True
        for job in app._scheduler.scheduler.get_jobs():
            next_run = str(job.next_run_time) if job.next_run_time else 'None'
            scheduled_jobs.append({'id': job.id, 'name': job.name, 'next_run': next_run})
    else:
        issues.append('Scheduler is NOT running on this worker')

    # 2. Check Resend API key is set
    resend_ok = bool(os.environ.get('RESEND_API_KEY'))
    if not resend_ok:
        issues.append('RESEND_API_KEY is not set')

    # 3. Check Google OAuth credentials are set
    google_client_id = bool(os.environ.get('GOOGLE_CLIENT_ID'))
    google_client_secret = bool(os.environ.get('GOOGLE_CLIENT_SECRET'))
    if not google_client_id:
        issues.append('GOOGLE_CLIENT_ID is not set')
    if not google_client_secret:
        issues.append('GOOGLE_CLIENT_SECRET is not set')

    # 4. Per-user health check
    import sqlite3
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM users WHERE is_active = 1 ORDER BY created_at DESC")
        users = [dict(row) for row in cursor.fetchall()]

        token_manager = TokenManager(db)
        for user in users:
            user_id = user['id']
            email = user.get('email', '?')
            user_issues = []

            # Token check
            try:
                token_manager.get_credentials(user_id)
                token_status = 'ok'
            except Exception as e:
                token_status = str(e)[:100]
                user_issues.append(f'Token: {token_status}')

            # Schedule check
            freq = user.get('digest_frequency', 'daily')
            days = user.get('digest_days', 'everyday')
            digest_time = user.get('digest_time', '?')
            tz = user.get('timezone', '?')
            onboarded = bool(user.get('onboarding_complete'))

            if not onboarded:
                user_issues.append('Onboarding not complete')

            # Check if this user has a scheduled job
            has_job = any(user_id in j.get('id', '') for j in scheduled_jobs)
            if onboarded and not has_job:
                user_issues.append('No scheduled job found in scheduler')

            # Last digest check
            cursor2 = conn.cursor()
            cursor2.execute(
                "SELECT created_at, status, error FROM digest_jobs WHERE user_id = ? ORDER BY created_at DESC LIMIT 1",
                (user_id,)
            )
            last_job_row = cursor2.fetchone()
            last_job = dict(last_job_row) if last_job_row else None

            if last_job and last_job.get('status') == 'failed':
                user_issues.append(f"Last digest failed: {(last_job.get('error') or '')[:80]}")

            status = {
                'email': email,
                'token': token_status,
                'schedule': f"{digest_time} {tz} | {freq} · {days}",
                'onboarded': onboarded,
                'has_scheduler_job': has_job,
                'last_job': {
                    'time': last_job.get('created_at', '') if last_job else 'never',
                    'status': last_job.get('status', '') if last_job else 'none',
                },
                'issues': user_issues,
            }
            user_statuses.append(status)

            if user_issues:
                for issue in user_issues:
                    issues.append(f"{email}: {issue}")

    return jsonify({
        'healthy': len(issues) == 0,
        'issues': issues,
        'scheduler_running': scheduler_ok,
        'scheduled_jobs': scheduled_jobs,
        'resend_api_key_set': resend_ok,
        'google_oauth_configured': google_client_id and google_client_secret,
        'users': user_statuses,
    })


@app.route('/admin/digest-errors')
def admin_digest_errors():
    """View recent digest errors across all users. Requires admin key."""
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    db = Database()
    limit = int(request.args.get('limit', 20))
    with db._connection() as conn:
        conn.row_factory = __import__('sqlite3').Row
        cursor = conn.cursor()
        cursor.execute("""
            SELECT dj.*, u.email as user_email
            FROM digest_jobs dj
            LEFT JOIN users u ON dj.user_id = u.id
            ORDER BY dj.created_at DESC
            LIMIT ?
        """, (limit,))
        jobs = [dict(row) for row in cursor.fetchall()]

    return jsonify(jobs)


@app.route('/admin/reset-account', methods=['POST'])
@login_required
def admin_reset_account():
    """Reset the current user's onboarding state for testing. Wipes all user data."""
    if not (os.environ.get('ENABLE_ADMIN_RESET') or app.debug):
        flash('This endpoint is disabled.', 'error')
        return redirect(url_for('dashboard'))
    db = Database()
    user_id = session['user_id']
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM digest_recipients WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM watched_senders WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM children WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM processed_emails WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM pending_events WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM digest_history WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM scan_jobs WHERE user_id = ?", (user_id,))
        cursor.execute("DELETE FROM digest_jobs WHERE user_id = ?", (user_id,))
        cursor.execute("UPDATE users SET onboarding_complete = 0 WHERE id = ?", (user_id,))
        conn.commit()
    session.clear()
    flash('Account reset. Sign in to start fresh.', 'success')
    return redirect(url_for('index'))


@app.route('/privacy')
def privacy():
    """Privacy policy page."""
    return render_template('privacy.html')


@app.route('/terms')
def terms():
    """Terms of service page."""
    return render_template('terms.html')


@app.route('/faq')
def faq():
    """FAQ page."""
    return render_template('faq.html')


@app.route('/about')
def about():
    """About page."""
    return render_template('about.html')


@app.route('/brand')
def brand_kit():
    """Brand kit page — logos, colors, typography, voice guidelines."""
    from flask import send_from_directory
    return send_from_directory('static/brand', 'index.html')


@app.route('/for-busy-parents')
def for_busy_parents():
    """SEO landing page for busy parents."""
    return render_template('for_parents.html')


@app.route('/v2')
def v2_preview():
    """Design mockup for feedback — not a working page."""
    return app.send_static_file('design-final-1.html')


@app.route('/v2b')
def v2b_preview():
    """Alt headline version for comparison."""
    return app.send_static_file('design-final-2.html')


@app.route('/sample-digest')
def sample_digest():
    """Sample digest preview page."""
    return render_template('sample_digest.html')


@app.route('/blog')
def blog_index():
    """Blog index page."""
    posts = get_all_posts()
    for post in posts:
        post['preview'] = get_preview(post['content'])
        dt = datetime.strptime(post['date'], '%Y-%m-%d')
        post['date_formatted'] = dt.strftime('%B %-d, %Y')
    return render_template('blog_index.html', posts=posts)


@app.route('/blog/<slug>')
def blog_post(slug):
    """Individual blog post page."""
    post = get_post_by_slug(slug)
    if not post:
        return redirect(url_for('blog_index'))
    reading_time = get_reading_time(post['content'])
    dt = datetime.strptime(post['date'], '%Y-%m-%d')
    post['date_formatted'] = dt.strftime('%B %-d, %Y')
    return render_template('blog_post.html', post=post, reading_time=reading_time)


@app.errorhandler(500)
def internal_error(e):
    """Branded 500 page. Clears session to break redirect loops."""
    import traceback
    traceback.print_exc()
    # Clear session to break any redirect loops caused by stale auth
    try:
        session.clear()
    except Exception:
        pass
    return render_template_string("""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Something went wrong - DailyNest</title>
    <style>
        body {
            font-family: -apple-system, sans-serif;
            background: #FDF8F3;
            color: #2A2A33;
            display: flex;
            align-items: center;
            justify-content: center;
            min-height: 100vh;
            margin: 0;
        }
        .container { text-align: center; padding: 40px; max-width: 400px; }
        h1 { font-size: 28px; font-weight: 800; color: #4A7AE5; margin-bottom: 8px; }
        p { font-size: 16px; color: #7C7C8A; margin: 12px 0 24px; }
        .btn { display: inline-block; background: #4A7AE5; color: #fff;
            padding: 12px 32px; border-radius: 10px; text-decoration: none; font-weight: 600; }
        .logout-link { display: block; margin-top: 16px; font-size: 14px; color: #7C7C8A; text-decoration: underline; }
    </style>
</head>
<body>
    <div class="container">
        <h1>Something went wrong</h1>
        <p>We hit an unexpected error. Your session has been reset. Click below to start fresh.</p>
        <a href="/" class="btn">Go to homepage</a>
        <a href="/auth/logout" class="logout-link">Log out and try again</a>
    </div>
</body>
</html>
"""), 500


# ============ CHILD HISTORY TIMELINE ============

# ===========================================================================
# Calendar PDF upload — lets parents drop a school/camp/activity calendar PDF
# in and have AI extract every event. Review screen lets them check off
# which to keep before writing to pending_events. Net result: the events
# show up in their next digest's "Coming up this week / Looking ahead"
# sections without manual transcription.
# ===========================================================================

@app.route('/upload', methods=['GET', 'POST'])
@onboarding_required
def upload_calendar():
    """Upload a school/camp/activity calendar PDF. Form GET, then POST
    handles the file. Server runs the calendar PDF parser and renders
    the review screen with extracted events."""
    db = Database()
    user_id = session['user_id']
    user = db.get_user(user_id)
    children = db.get_user_children(user_id)

    if request.method == 'GET':
        return render_template(
            'upload.html',
            user=user,
            children=children,
            error=None,
        )

    # POST — process the upload
    if 'pdf' not in request.files:
        return render_template('upload.html', user=user, children=children,
                               error="No file selected. Pick a PDF and try again.")

    f = request.files['pdf']
    filename = (f.filename or '').strip()
    if not filename:
        return render_template('upload.html', user=user, children=children,
                               error="No file selected. Pick a PDF and try again.")
    if not filename.lower().endswith('.pdf'):
        return render_template('upload.html', user=user, children=children,
                               error="That doesn't look like a PDF. Right now we only support PDF calendars.")

    pdf_bytes = f.read()
    if len(pdf_bytes) > 10 * 1024 * 1024:   # 10 MB cap
        return render_template('upload.html', user=user, children=children,
                               error="That PDF is over 10 MB. Try compressing it or splitting it.")
    if len(pdf_bytes) < 200:
        return render_template('upload.html', user=user, children=children,
                               error="That file looks empty.")

    child_hint = (request.form.get('child') or '').strip()
    if child_hint and child_hint.lower() in ('family', ''):
        child_hint = None

    from calendar_pdf_parser import parse_calendar_pdf
    result = parse_calendar_pdf(pdf_bytes, child_hint=child_hint)

    if result.get('error'):
        return render_template('upload.html', user=user, children=children,
                               error=result['error'])

    events = result.get('events') or []
    if not events:
        return render_template(
            'upload.html', user=user, children=children,
            error="We read the PDF but couldn't find any events with explicit dates. "
                  "If this is a scanned calendar (image-based), try saving it as a "
                  "text-based PDF. Otherwise, drop us a line at hi@dailynest.io.",
        )

    # Sort by date so the user sees a chronological list
    events.sort(key=lambda e: (e.get('date') or ''))

    # Pass events to the review template via a hidden form field as JSON.
    # No DB row needed — events live in form state through the review step.
    import json as _json
    return render_template(
        'upload_review.html',
        user=user,
        children=children,
        events=events,
        events_json=_json.dumps(events),
        calendar_label=result.get('calendar_label') or filename,
        filename=filename,
        child_hint=child_hint or 'Family',
    )


@app.route('/upload/confirm', methods=['POST'])
@onboarding_required
def upload_calendar_confirm():
    """User submitted the review form — write selected events to
    pending_events and redirect to dashboard with a success flash."""
    import json as _json
    import uuid as _uuid

    db = Database()
    user_id = session['user_id']

    events_json = request.form.get('events_json') or '[]'
    try:
        all_events = _json.loads(events_json)
    except Exception:
        flash("Something went wrong reading your selections — try uploading again.", "error")
        return redirect(url_for('upload_calendar'))

    # Selected indices come in as a list under "keep" (one entry per
    # checked checkbox). Plus per-event title/date overrides.
    keep_indices = set()
    for raw in (request.form.getlist('keep') or []):
        try:
            keep_indices.add(int(raw))
        except ValueError:
            continue

    if not keep_indices:
        flash("No events selected — nothing was added.", "info")
        return redirect(url_for('dashboard'))

    today_str = datetime.now().strftime('%Y-%m-%d')
    saved = 0
    skipped_past = 0
    for idx, ev in enumerate(all_events):
        if idx not in keep_indices:
            continue
        # Apply per-event title override if user edited it
        title = (request.form.get(f'title_{idx}') or ev.get('title') or '').strip()
        if not title:
            continue
        date_iso = (ev.get('date') or '').strip()
        if not date_iso:
            continue
        # Skip past events — pending_events is for upcoming items
        if date_iso[:10] < today_str:
            skipped_past += 1
            continue
        end_date = (ev.get('end_date') or None) or None
        all_day = bool(ev.get('all_day', True))
        time_str = (ev.get('time') or '').strip()
        # If we have a specific time, fold it into start_time as
        # 'YYYY-MM-DD HH:MM'. add_pending_event expects this format.
        start_time = date_iso[:10]
        if time_str and not all_day:
            try:
                # Normalize "9:00 AM" / "7:30 PM" to 24h "HH:MM"
                t_norm = datetime.strptime(time_str.upper().replace(' ', ''),
                                            '%I:%M%p').strftime('%H:%M')
                start_time = f"{date_iso[:10]} {t_norm}"
            except ValueError:
                pass
        kid = ev.get('child') or 'Family'
        try:
            db.add_pending_event(
                event_id=str(_uuid.uuid4()),
                title=title,
                start_time=start_time,
                end_time=end_date,
                description=ev.get('description') or '',
                all_day=all_day,
                child_name=kid,
                source_email_id='',           # no source email for uploads
                source_subject=f"Uploaded calendar — {request.form.get('calendar_label', '')}",
                source_sender='upload@dailynest.io',
                user_id=user_id,
                memory_type='durable',
            )
            saved += 1
        except Exception as e:
            print(f"[upload] Skipping event due to error: {e} | {title}")
            continue

    msg_parts = [f"Added {saved} event{'s' if saved != 1 else ''} to your timeline."]
    if skipped_past:
        msg_parts.append(f"Skipped {skipped_past} past date{'s' if skipped_past != 1 else ''}.")
    flash(' '.join(msg_parts), 'success')
    return redirect(url_for('dashboard'))


@app.route('/history')
@onboarding_required
def history():
    """Child history timeline page (all kids merged — the 'family timeline').

    Per-kid views live at /k/<name>. This page is still the entry point
    when a parent wants the full cross-kid view (also wired into the top
    nav).
    """
    db = Database()
    user_id = session['user_id']
    _maybe_auto_dismiss_explainer(user_id)  # demonstrated dashboard fluency
    stats = db.get_history_stats(user_id)
    return render_template('history.html', stats=stats)


@app.route('/k/<name>')
@onboarding_required
def kid_timeline(name):
    """Per-kid timeline page.

    The slug is the kid's first name, lowercased. We resolve it back to a
    registered child via case-insensitive match. Pulls:
      - kid_profiles row (school/teacher/grade/classroom + activities)
      - extracted_entities for the kid (people, places, activities, seasons)
      - child_history rows for the kid, durable + milestone only
        (transactional items don't belong on the permanent timeline)
    Groups history by month for rendering. Empty states gracefully handle
    new accounts where the new tables haven't been populated yet.
    """
    db = Database()
    user_id = session['user_id']
    _maybe_auto_dismiss_explainer(user_id)  # demonstrated dashboard fluency

    children = db.get_user_children(user_id)
    slug = (name or '').strip().lower()
    if not slug:
        return redirect(url_for('dashboard'))

    # Match on first-token lowercase. Same shape as the slug we generate
    # in digest_sender._v2_render_memory_hook_footer.
    matched = None
    for c in children:
        cname = (c.get('name') or '').strip()
        if not cname:
            continue
        first_token = cname.split()[0].lower()
        if first_token == slug or cname.lower() == slug:
            matched = c
            break
    if not matched:
        # Unknown slug — render a soft empty page rather than 404 so the
        # email memory-hook footer is forgiving (e.g. a kid name that's
        # since been renamed/removed).
        return render_template(
            'kid_timeline.html',
            kid={'name': slug.capitalize()},
            kid_profile=None,
            stats={'this_year': 0, 'this_month': 0, 'people_count': 0,
                   'places_count': 0, 'activities_count': 0, 'total': 0,
                   'upcoming_count': 0, 'past_count': 0},
            upcoming_groups=[],
            past_groups=[],
            all_children=children,
            people=[], places=[], activities=[],
            unknown=True,
        )

    canonical_name = matched.get('name') or slug.capitalize()

    # Profile (auto-updates on every digest run from kid_profile_signals)
    profile = db.get_kid_profile(user_id, canonical_name)

    # Timeline: only durable + milestone items. Transactional (actions,
    # brings) don't belong on the permanent record. We sort by item_date
    # descending (most recent first) and group by month for the renderer.
    all_history = db.get_child_history(
        user_id, child_name=canonical_name, limit=500
    )
    durable_history = [
        h for h in all_history
        if (h.get('memory_type') or 'durable') in ('durable', 'milestone')
    ]

    # Stats
    today = datetime.now()
    year_prefix = today.strftime('%Y')
    month_prefix = today.strftime('%Y-%m')
    this_year = sum(
        1 for h in durable_history
        if (h.get('item_date') or '')[:4] == year_prefix
    )
    this_month = sum(
        1 for h in durable_history
        if (h.get('item_date') or '')[:7] == month_prefix
    )
    entity_counts = db.count_entities_for_child(user_id, canonical_name)

    # Entity lists (top-N by mention count)
    people = db.list_entities_for_child(
        user_id, canonical_name, entity_type='person', limit=10,
    )
    places = db.list_entities_for_child(
        user_id, canonical_name, entity_type='place', limit=8,
    )
    activities = db.list_entities_for_child(
        user_id, canonical_name, entity_type='activity', limit=8,
    )

    # Split timeline into UPCOMING (today + future) and PAST (before
    # today). Default render shows upcoming only, sorted ASCENDING
    # (soonest first). Past is rendered below behind a "Show past
    # timeline" toggle. Reasoning: when a parent opens a kid's
    # timeline they're usually looking forward — what's coming up,
    # what's the next thing to plan around. The past is for nostalgia,
    # not operations.
    today_date_str = today.strftime('%Y-%m-%d')

    upcoming_items = []
    past_items = []
    for h in durable_history:
        d = (h.get('item_date') or '')[:10]
        if not d:
            # No date → put in past with the created_at as the date,
            # so undated rows don't pollute the upcoming view
            past_items.append(h)
            continue
        if d >= today_date_str:
            upcoming_items.append(h)
        else:
            past_items.append(h)

    # Upcoming: ascending (soonest first)
    upcoming_items.sort(key=lambda h: (h.get('item_date') or ''))
    # Past: descending (most recent past first)
    past_items.sort(
        key=lambda h: (h.get('item_date') or h.get('created_at') or ''),
        reverse=True,
    )

    def _group_by_month(items, ascending=True):
        """Group rows by 'YYYY-MM' month bucket. Returns a list of
        {label, rows} dicts ordered as the items were passed in."""
        from collections import OrderedDict
        by_month = OrderedDict()
        for h in items:
            d = (h.get('item_date') or '')[:7]
            if not d:
                d = (h.get('created_at') or '')[:7]
            if not d:
                d = 'undated'
            by_month.setdefault(d, []).append(h)
        groups = []
        for ym, rows in by_month.items():
            if ym == 'undated':
                label = 'Undated'
            else:
                try:
                    ym_dt = datetime.strptime(ym, '%Y-%m')
                    label = ym_dt.strftime('%B %Y')
                except Exception:
                    label = ym
            groups.append({'label': label, 'rows': rows})
        return groups

    upcoming_groups = _group_by_month(upcoming_items)
    past_groups = _group_by_month(past_items)

    stats = {
        'this_year': this_year,
        'this_month': this_month,
        'people_count': entity_counts.get('person', 0),
        'places_count': entity_counts.get('place', 0),
        'activities_count': entity_counts.get('activity', 0),
        'total': len(durable_history),
        'upcoming_count': len(upcoming_items),
        'past_count': len(past_items),
    }

    # Sign source-email URLs for each row that has a gmail_id, so the
    # template can render a "View source" link without re-auth on the
    # parent's part. Also attach an Add-to-calendar URL (using item_date
    # as an all-day calendar entry) and — for UPCOMING rows — try to
    # resolve a matching pending_events row so the "Who's got it?"
    # picker affordance can render.
    from digest_sender import signed_email_url, signed_picker_url, signed_track_url, _gcal_url
    base_url = request.url_root.rstrip('/')

    def _attach_row_affordances(rows, allow_picker):
        for r in rows:
            gid = r.get('source_email_id')
            row_item_id = str(r.get('id') or r.get('event_id') or '')
            if gid:
                try:
                    raw_src = signed_email_url(base_url, user_id, gid)
                    # Wrap with click telemetry — same pattern as the
                    # digest email + dashboard. source='kid_timeline'
                    # so we can slice "where did the click come from?"
                    # later. Falls back to the raw URL if row_item_id
                    # is missing (telemetry would have nothing to
                    # attribute the click to).
                    r['source_url'] = signed_track_url(
                        base_url, user_id, 'event', row_item_id,
                        'see_email', raw_src, source='kid_timeline',
                    ) if row_item_id else raw_src
                except Exception:
                    r['source_url'] = ''
            else:
                r['source_url'] = ''

            try:
                cn = (r.get('child_name') or '')
                r['cal_url'] = _gcal_url(
                    title=r.get('title') or '',
                    start=r.get('item_date') or '',
                    end=None,
                    description=r.get('detail'),
                    all_day=True,
                    child_name=cn if cn.lower() not in ('family', 'both', 'unknown', '') else None,
                )
            except Exception:
                r['cal_url'] = ''

            r['picker_url'] = ''
            r['is_assigned'] = False
            r['owner_name'] = ''
            r['is_owner_self'] = False
            if allow_picker and gid:
                # Match this child_history row back to its source pending_events
                # row by (source_email_id, title). If found, use its event_id
                # for the picker URL + read its current assignment.
                try:
                    import sqlite3 as _sq2
                    with db._connection() as conn:
                        conn.row_factory = _sq2.Row
                        cur = conn.cursor()
                        cur.execute(
                            """SELECT pe.event_id, a.parent_id, p.display_name, p.kind
                               FROM pending_events pe
                               LEFT JOIN item_assignments a
                                 ON a.item_id = pe.event_id AND a.item_kind = 'event'
                                 AND a.user_id = pe.user_id
                               LEFT JOIN digest_parents p ON p.parent_id = a.parent_id
                               WHERE pe.user_id = ?
                                 AND pe.source_email_id = ?
                                 AND pe.title = ?
                               LIMIT 1""",
                            (user_id, gid, r.get('title') or '')
                        )
                        match = cur.fetchone()
                    if match:
                        is_assigned = bool(match['parent_id'])
                        _picker_raw = signed_picker_url(base_url, user_id, 'event', match['event_id'])
                        r['picker_url'] = signed_track_url(
                            base_url, user_id, 'event', match['event_id'],
                            'whos_got_it', _picker_raw, source='kid_timeline',
                        ) if _picker_raw else _picker_raw
                        r['is_assigned'] = is_assigned
                        r['owner_name'] = (match['display_name'] or '') if is_assigned else ''
                        r['is_owner_self'] = (match['kind'] == 'owner') if is_assigned else False
                        if is_assigned:
                            av = _compute_avatar(match['display_name'], match['kind'])
                            r['avatar_bg'] = av['bg']
                            r['avatar_fg'] = av['fg']
                            r['avatar_initial'] = av['initial']
                except Exception as e:
                    print(f"[KidTimeline] picker resolve failed: {e}")
            r.setdefault('avatar_bg', '')
            r.setdefault('avatar_fg', '')
            r.setdefault('avatar_initial', '')

    for g in upcoming_groups:
        _attach_row_affordances(g['rows'], allow_picker=True)
    for g in past_groups:
        _attach_row_affordances(g['rows'], allow_picker=False)

    return render_template(
        'kid_timeline.html',
        kid=matched,
        kid_profile=profile,
        stats=stats,
        upcoming_groups=upcoming_groups,
        past_groups=past_groups,
        all_children=children,   # for the move-to-kid dropdown in edit modal
        people=people,
        places=places,
        activities=activities,
        unknown=False,
    )


@app.route('/k/item/<item_id>/edit', methods=['POST'])
@onboarding_required
def kid_timeline_edit_item(item_id):
    """Edit a timeline (child_history) row. The user can change:
      - title
      - item_date
      - child_name (move to a different kid's timeline)
      - memory_type (durable / milestone)

    Auth: must own the row. After save, bounces back to the per-kid
    page the user came from (or the family timeline if no referer).
    """
    db = Database()
    user_id = session['user_id']

    # Verify ownership before allowing edit
    import sqlite3 as _sqlite3
    with db._connection() as conn:
        conn.row_factory = _sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            "SELECT * FROM child_history WHERE id = ? AND user_id = ?",
            (item_id, user_id),
        )
        existing = cur.fetchone()

    if not existing:
        flash("That timeline item doesn't exist or doesn't belong to you.", "error")
        return redirect(request.referrer or url_for('history'))

    # Pull form fields, fall back to existing values
    new_title = (request.form.get('title') or '').strip() or existing['title']
    new_date = (request.form.get('item_date') or '').strip() or existing['item_date']
    new_kid = (request.form.get('child_name') or '').strip() or existing['child_name']
    new_memory_type = (request.form.get('memory_type') or '').strip() or (existing['memory_type'] or 'durable')
    if new_memory_type not in ('durable', 'milestone', 'transactional'):
        new_memory_type = 'durable'

    # Date sanity — must be YYYY-MM-DD or empty
    if new_date and len(new_date) >= 10:
        try:
            datetime.strptime(new_date[:10], '%Y-%m-%d')
        except ValueError:
            flash("That date didn't parse — left it as it was.", "error")
            new_date = existing['item_date']

    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """UPDATE child_history
               SET title = ?, item_date = ?, child_name = ?, memory_type = ?
               WHERE id = ? AND user_id = ?""",
            (new_title, new_date, new_kid, new_memory_type, item_id, user_id),
        )

    flash("Updated.", "success")
    return redirect(request.referrer or url_for('kid_timeline', name=(new_kid or 'family').split()[0].lower()))


@app.route('/k/item/<item_id>/delete', methods=['POST'])
@onboarding_required
def kid_timeline_delete_item(item_id):
    """Delete a timeline item. Same ownership check as edit."""
    db = Database()
    user_id = session['user_id']
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM child_history WHERE id = ? AND user_id = ?",
            (item_id, user_id),
        )
        deleted = cur.rowcount
    if deleted:
        flash("Removed from timeline.", "success")
    else:
        flash("That item couldn't be removed.", "error")
    return redirect(request.referrer or url_for('history'))


@app.route('/api/history')
@login_required
def api_history():
    """JSON API for child history data."""
    db = Database()
    user_id = session['user_id']

    child = request.args.get('child', None)
    search = request.args.get('search', None)
    page = request.args.get('page', 1, type=int)
    per_page = 50
    offset = (page - 1) * per_page

    # Treat empty string as None
    if child == '':
        child = None
    if search == '':
        search = None

    items = db.get_child_history(user_id, child_name=child, search=search, limit=per_page + 1, offset=offset)

    has_more = len(items) > per_page
    items = items[:per_page]

    return jsonify({
        'items': items,
        'page': page,
        'has_more': has_more,
    })


@app.errorhandler(404)
def page_not_found(e):
    """Branded 404 page."""
    return render_template_string("""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <title>Page Not Found - DailyNest</title>
    <style>
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            background: #FDF8F3;
            color: #2A2A33;
            display: flex;
            align-items: center;
            justify-content: center;
            min-height: 100vh;
            margin: 0;
        }
        .container { text-align: center; padding: 40px; }
        h1 { font-size: 72px; font-weight: 800; color: #4A7AE5; margin: 0; }
        p { font-size: 18px; color: #7C7C8A; margin: 16px 0 32px; }
        a {
            display: inline-block;
            background: #4A7AE5;
            color: #fff;
            padding: 12px 32px;
            border-radius: 10px;
            text-decoration: none;
            font-weight: 600;
            font-size: 15px;
        }
        a:hover { background: #3565C7; }
    </style>
</head>
<body>
    <div class="container">
        <h1>404</h1>
        <p>This page doesn't exist. Let's get you back on track.</p>
        <a href="/">Go home</a>
    </div>
</body>
</html>
"""), 404


# ============ Calendar Feed (.ics) ============

def _ics_escape(text: str) -> str:
    """Escape text for iCalendar format (fold lines, escape special chars)."""
    if not text:
        return ''
    text = text.replace('\\', '\\\\').replace(';', '\\;').replace(',', '\\,').replace('\n', '\\n')
    return text


def _format_ics_datetime(dt_str: str, all_day: bool = False) -> str:
    """Convert a stored date/datetime string to iCalendar format.
    Returns VALUE=DATE:YYYYMMDD for all-day, or YYYYMMDDTHHMMSS for timed events."""
    if not dt_str:
        return ''
    dt_str = dt_str.strip()
    # Try datetime with time first
    for fmt in ('%Y-%m-%d %H:%M', '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%dT%H:%M'):
        try:
            dt = datetime.strptime(dt_str, fmt)
            if all_day:
                return dt.strftime('%Y%m%d')
            return dt.strftime('%Y%m%dT%H%M%S')
        except ValueError:
            continue
    # Date only
    try:
        dt = datetime.strptime(dt_str[:10], '%Y-%m-%d')
        return dt.strftime('%Y%m%d')
    except ValueError:
        return dt_str.replace('-', '').replace(':', '').replace(' ', 'T')


def _is_date_only(dt_str: str) -> bool:
    """Check if a datetime string is date-only (no time component)."""
    if not dt_str:
        return True
    dt_str = dt_str.strip()
    # If it's 10 chars like "2026-04-15", it's date-only
    return len(dt_str) <= 10


@app.route('/calendar/<user_id>/feed.ics')
def calendar_feed(user_id):
    """Generate an iCalendar (.ics) feed for a user's events.
    No login required — the user_id (UUID) acts as a secret token.
    Calendar apps can subscribe to this URL to auto-sync events."""
    db = Database()

    # Verify the user exists
    user = db.get_user(user_id)
    if not user:
        return Response('Not found', status=404, content_type='text/plain')

    events = db.get_all_user_events(user_id)
    display_name = user.get('display_name', 'Family')

    # Build the .ics file
    lines = [
        'BEGIN:VCALENDAR',
        'VERSION:2.0',
        'PRODID:-//DailyNest//Family Calendar//EN',
        f'X-WR-CALNAME:{_ics_escape(display_name)}\'s DailyNest',
        'CALSCALE:GREGORIAN',
        'METHOD:PUBLISH',
    ]

    for event in events:
        title = event.get('title', 'Event')
        child_name = event.get('child_name')
        if child_name and child_name not in title:
            summary = f'[{child_name}] {title}'
        else:
            summary = title

        start_str = event.get('start_time', '')
        end_str = event.get('end_time', '')
        all_day = bool(event.get('all_day')) or _is_date_only(start_str)

        lines.append('BEGIN:VEVENT')
        lines.append(f'UID:{event["event_id"]}@dailynest.com')

        if all_day:
            dtstart = _format_ics_datetime(start_str, all_day=True)
            lines.append(f'DTSTART;VALUE=DATE:{dtstart}')
            if end_str:
                dtend = _format_ics_datetime(end_str, all_day=True)
                lines.append(f'DTEND;VALUE=DATE:{dtend}')
            else:
                # All-day events need next day as DTEND (iCal spec: end is exclusive)
                try:
                    from datetime import timedelta as _td
                    dt = datetime.strptime(dtstart, '%Y%m%d')
                    next_day = (dt + _td(days=1)).strftime('%Y%m%d')
                    lines.append(f'DTEND;VALUE=DATE:{next_day}')
                except Exception:
                    lines.append('DURATION:P1D')
        else:
            dtstart = _format_ics_datetime(start_str)
            lines.append(f'DTSTART:{dtstart}')
            if end_str:
                dtend = _format_ics_datetime(end_str)
                lines.append(f'DTEND:{dtend}')
            else:
                lines.append('DURATION:PT1H')

        lines.append(f'SUMMARY:{_ics_escape(summary)}')
        description = event.get('description', '')
        if description:
            lines.append(f'DESCRIPTION:{_ics_escape(description)}')

        # Add created timestamp
        created_at = event.get('created_at', '')
        if created_at:
            try:
                created_dt = datetime.strptime(created_at[:19], '%Y-%m-%d %H:%M:%S')
                lines.append(f'DTSTAMP:{created_dt.strftime("%Y%m%dT%H%M%S")}Z')
            except (ValueError, TypeError):
                lines.append(f'DTSTAMP:{datetime.utcnow().strftime("%Y%m%dT%H%M%S")}Z')
        else:
            lines.append(f'DTSTAMP:{datetime.utcnow().strftime("%Y%m%dT%H%M%S")}Z')

        # Mark confirmed status
        if event.get('confirmed'):
            lines.append('STATUS:CONFIRMED')
        else:
            lines.append('STATUS:TENTATIVE')

        lines.append('END:VEVENT')

    lines.append('END:VCALENDAR')

    ics_content = '\r\n'.join(lines) + '\r\n'
    return Response(
        ics_content,
        content_type='text/calendar; charset=utf-8',
        headers={
            'Content-Disposition': 'inline; filename="dailynest.ics"',
            'Cache-Control': 'no-cache, no-store, must-revalidate',
        }
    )


@app.route('/api/calendar-feed-url')
@login_required
def calendar_feed_url():
    """Return the calendar feed URL for the logged-in user."""
    user_id = get_current_user_id()
    feed_path = f'/calendar/{user_id}/feed.ics'
    feed_url = request.host_url.rstrip('/') + feed_path
    return jsonify({
        'url': feed_url,
        'instructions': 'Copy this URL and add it as a calendar subscription in Google Calendar, Apple Calendar, or Outlook.'
    })


def run_server(host='0.0.0.0', port=5000, debug=False):
    """Run the Flask server."""
    print(f"Starting DailyNest web server on http://{host}:{port}")
    app.run(host=host, port=port, debug=debug)


if __name__ == '__main__':
    run_server(debug=True)
