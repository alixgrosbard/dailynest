"""MAINTENANCE_MODE: the pause switch for a planned database move.

See docs/postgres/CUTOVER_PLAN.md item 5. With the switch on, nothing new
starts writing:

* customer-facing requests get a short 503 "back in a few minutes" page
  (`request_gate`, registered as the first `before_request` hook in
  web_server.py);
* every APScheduler job skips its run (`MaintenanceAwareExecutor`, the one
  choke point every job in scheduler.py and web_server._start_scheduler goes
  through) with one log line `[maintenance] skip <job>`;
* cron-triggered admin endpoints that do work refuse with a 503 JSON body, so
  the Render cron logs show why nothing ran;
* /health stays 200 and says `"maintenance": true`; /deploy-safety says so too.

A digest already being written when the switch flips is NOT killed. The
operator waits for /deploy-safety to show zero briefings in flight before
starting the copy.

Read at call time, never at import. Unset / 0 / anything not truthy = today's
behaviour, byte for byte (every function here returns "not in maintenance"
without touching a request or a job).

SUNSET: permanent kill switch, used for planned database moves.
"""

import os

from apscheduler.executors.pool import ThreadPoolExecutor

_TRUTHY = ('1', 'true', 'yes', 'on')

RETRY_AFTER_SECONDS = 600

# Cron-triggered admin endpoints that DO work. They refuse during maintenance
# even with a valid key (a cron holds the key), with a JSON message so the
# Render cron log says why. Source: render.yaml cron trigger URLs plus the
# watchdog / digest-qa / alert relay.
CRON_WORK_PATHS = frozenset({
    '/admin/briefing/regenerate',
    '/admin/blog/draft-next',
    '/admin/blog/publish-reminders',
    '/admin/lup/run-aggregator',
    '/admin/regression-checks/run-and-alert',
    '/admin/production-log-audit',
    '/admin/sender-bindings/aggregate',
    '/admin/marketing-learn/run',
    '/admin/watchdog/sweep',
    '/admin/qa/spot-check',
    '/admin/notify',
})

# A read-only admin GET that carries one of these (truthy) is a request to
# act, not to look. Refused like a write.
_ACTING_ARGS = ('execute', 'send', 'apply_pages', 'rescan')

# Operator escape hatch for an admin request that must work during the pause
# (for example the database copy itself, if it is run over HTTP). Needs the
# admin key. Crons never send it.
OVERRIDE_ARG = 'maintenance_override'

_MESSAGE = 'DailyNest is getting a quick tune-up. Back in a few minutes.'


# The pause can also be turned on and off WITHOUT a restart, through one
# `app_state` row the admin route below writes. Saving a Render env var
# restarts the box (and deploys the branch tip), so an env-only switch would
# cost three restarts on cutover night: pause, flip the database, unpause.
# With the row, the night is one restart: pause on (row in SQLite), the copy
# carries the row into Postgres, flip the database (the box comes up still
# paused because the copied row says so), check, pause off (row in Postgres).
STATE_KEY = 'maintenance:on'
_CACHE_SECONDS = 5.0
_cache = {'at': 0.0, 'value': False}


def _env_on():
    return (os.environ.get('MAINTENANCE_MODE') or '').strip().lower() in _TRUTHY


def _row_on():
    """The stored pause row, cached a few seconds so a busy page does not hit
    the database on every request. An unreadable database answers with the
    last known value (False at boot)."""
    import time
    now = time.monotonic()
    if now - _cache['at'] < _CACHE_SECONDS:
        return _cache['value']
    try:
        import app_state
        value = (app_state.get(STATE_KEY) or '') == '1'
    except Exception as e:                              # noqa: BLE001
        print(f'[maintenance] pause row unreadable, keeping last value: {e}')
        value = _cache['value']
    _cache['at'] = now
    _cache['value'] = value
    return value


def is_on():
    """True when MAINTENANCE_MODE is set truthy in the environment, or the
    pause row says on. Read at call time."""
    return _env_on() or _row_on()


def set_row(on):
    """Turn the no-restart pause on or off. Raises if it cannot be written
    (the operator must know the pause did not take)."""
    import app_state
    if on:
        app_state.set(STATE_KEY, '1')
    else:
        app_state.delete(STATE_KEY)
    _cache['at'] = 0.0
    return is_on()


def skip(label):
    """Job-side check: log and return True when a job should not run."""
    if not is_on():
        return False
    print(f"[maintenance] skip {label}")
    return True


class MaintenanceAwareExecutor(ThreadPoolExecutor):
    """The scheduler's default executor, with the pause check in front.

    Every APScheduler job (per-household digest crons, the interval jobs
    wrapped by `_threaded`, the 30-minute schedule reload) is submitted
    through `submit_job`, so this is the single place a pause can stop them.
    A skipped run is simply not started; the trigger still computes its next
    fire time, so jobs resume by themselves when the switch is off.
    """

    def submit_job(self, job, run_times):
        if skip(job.id):
            return None
        return super().submit_job(job, run_times)


# ---------------------------------------------------------------- requests

def _admin_key_ok(request):
    expected = os.environ.get('ADMIN_KEY', '')
    given = request.headers.get('X-Admin-Key') or request.args.get('key', '')
    import hmac
    return bool(expected) and hmac.compare_digest(
        str(given).encode('utf-8'), expected.encode('utf-8'))


def _truthy(value):
    return (value or '').strip().lower() in _TRUTHY


def request_gate(request):
    """Return None to let the request through, or a (body, status, headers)
    tuple / reason string for web_server to turn into a 503.

    Returns ('page' | 'json', detail) when the request must be refused.
    """
    if not is_on():
        return None
    path = request.path or ''
    if path in ('/health', '/deploy-safety'):
        return None
    if path.rstrip('/') == '/admin/maintenance' and _admin_key_ok(request):
        return None
    if path.startswith('/static/') or (request.endpoint or '').startswith('static'):
        return None
    if path.startswith('/admin') and _admin_key_ok(request):
        if _truthy(request.args.get(OVERRIDE_ARG)):
            return None
        if path.rstrip('/') in CRON_WORK_PATHS:
            return ('json', 'cron work endpoint refused during maintenance')
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            return ('json', 'admin writes refused during maintenance')
        if any(_truthy(request.args.get(a)) for a in _ACTING_ARGS):
            return ('json', 'admin action refused during maintenance')
        return None
    # Machines (Stripe / Resend / Twilio webhooks, crons, XHR) read the status
    # code and a JSON body; browsers get the page. Both are 503 + Retry-After.
    if (path.startswith(('/admin', '/billing/webhook', '/webhooks/'))
            or request.is_json
            or (request.accept_mimetypes.best == 'application/json'
                and request.accept_mimetypes['text/html'] == 0)):
        return ('json', 'maintenance')
    return ('page', 'maintenance')


_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Back in a few minutes</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Fraunces:ital,wght@0,400;1,400&family=Nunito:wght@400;700;800&display=swap" rel="stylesheet">
<style>
:root{--cream:#FDF8F3;--paper:#FFFFFF;--line:#E4DCD0;--coral:#E8726A;--blue:#4A7AE5;--ink:#1A1A1F;--text-dim:#5C564E}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--cream:#17140F;--paper:#201C16;--line:#3A332A;--ink:#F5EFE6;--text-dim:#B9AFA0}}
body{margin:0;background:var(--cream);color:var(--ink);font-family:'Nunito',system-ui,sans-serif;display:flex;min-height:100vh;align-items:center;justify-content:center;padding:24px 16px;box-sizing:border-box}
.card{max-width:480px;background:var(--paper);border:1px solid var(--line);border-radius:16px;padding:32px 28px}
.mark{font-family:'Fraunces',Georgia,serif;font-size:22px;margin:0 0 20px}
.mark .d{color:var(--blue)}.mark .n{color:var(--coral)}
h1{font-family:'Fraunces',Georgia,serif;font-weight:400;color:var(--coral);font-size:30px;line-height:1.2;margin:0 0 12px}
h1 em{color:var(--blue)}
p{color:var(--text-dim);font-size:16px;line-height:1.55;margin:0}
</style></head><body>
<div class="card">
<p class="mark"><span class="d">Daily</span><span class="n">Nest</span></p>
<h1>DailyNest is getting a <em>quick tune-up.</em></h1>
<p>Back in a few minutes. Your briefings and your list are safe, and nothing you've done is lost.</p>
</div></body></html>
"""


def refusal_response(kind, detail):
    """Build the 503 for web_server (kept here so the module owns the copy)."""
    from flask import Response, jsonify
    if kind == 'json':
        resp = jsonify({
            'status': 'maintenance',
            'maintenance': True,
            'message': _MESSAGE,
            'detail': detail,
            'retry_after_seconds': RETRY_AFTER_SECONDS,
        })
        resp.status_code = 503
    else:
        resp = Response(_PAGE, status=503, mimetype='text/html')
    resp.headers['Retry-After'] = str(RETRY_AFTER_SECONDS)
    resp.headers['Cache-Control'] = 'no-store'
    return resp
