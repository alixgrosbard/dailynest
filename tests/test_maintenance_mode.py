"""MAINTENANCE_MODE: the pause switch for a planned database move.

docs/postgres/CUTOVER_PLAN.md item 5. OFF (unset / 0) must change nothing;
ON must stop customer requests, scheduler jobs, boot tasks and cron work
endpoints from starting anything, while /health, /deploy-safety, static files
and key-authenticated read-only admin pages stay up.
"""
import json
import time

import pytest
from apscheduler.schedulers.background import BackgroundScheduler

import maintenance_mode as mm

ADMIN_KEY = 'test-admin-key-maintenance'


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'maintenance.db'))
    monkeypatch.setitem(mm._cache, 'at', 0.0)
    monkeypatch.setitem(mm._cache, 'value', False)
    monkeypatch.setenv('ADMIN_KEY', ADMIN_KEY)
    monkeypatch.setenv('GOOGLE_CLIENT_ID', 'x')
    monkeypatch.setenv('GOOGLE_CLIENT_SECRET', 'x')
    monkeypatch.setenv('SECRET_KEY', 'x')
    monkeypatch.delenv('MAINTENANCE_MODE', raising=False)
    return monkeypatch


@pytest.fixture
def paused(env):
    env.setenv('MAINTENANCE_MODE', '1')
    return env


# ---------------------------------------------------------------- switch

@pytest.mark.parametrize('value,expected', [
    (None, False), ('', False), ('0', False), ('false', False), ('no', False),
    ('1', True), ('true', True), ('YES', True), (' on ', True),
])
def test_switch_is_read_at_call_time(env, value, expected):
    if value is None:
        env.delenv('MAINTENANCE_MODE', raising=False)
    else:
        env.setenv('MAINTENANCE_MODE', value)
    assert mm.is_on() is expected


def test_registered_on_admin_flags_with_sunset_note():
    import re
    import web_server
    src = open(web_server.__file__, errors='ignore').read()
    m = re.search(r"_KNOWN_FLAGS = \((.*?)\n\)\n", src, re.S)
    assert "('MAINTENANCE_MODE', 'bool', None)" in m.group(1)
    assert 'permanent kill switch, used for planned database moves' in m.group(1)


# ------------------------------------------------------------------ OFF

def test_off_customer_route_unchanged(client, env):
    r = client.get('/')
    assert r.status_code != 503
    assert 'Retry-After' not in r.headers


def test_off_cron_endpoint_not_refused(client, env):
    # /admin/notify is POST-only; with the switch off the gate must not
    # answer, so the route's own 405 (not a maintenance 503) comes back.
    r = client.get('/admin/notify?key=' + ADMIN_KEY)
    assert r.status_code == 405


def test_off_health_has_no_maintenance_key(client, env):
    r = client.get('/health')
    assert r.status_code == 200
    assert 'maintenance' not in r.get_json()


def test_off_deploy_safety_has_no_maintenance_key(client, env):
    r = client.get('/deploy-safety')
    assert r.status_code == 200
    assert 'maintenance' not in r.get_json()


def test_off_scheduler_job_runs(env):
    ran = []
    sched = BackgroundScheduler(
        executors={'default': mm.MaintenanceAwareExecutor(2)})
    sched.start()
    try:
        sched.add_job(lambda: ran.append(1), 'interval', seconds=60,
                      next_run_time=_now(), id='j')
        _wait(lambda: ran)
    finally:
        sched.shutdown(wait=False)
    assert ran == [1]


# ------------------------------------------------------------------- ON

def test_on_customer_route_is_503_with_retry_after(client, paused):
    r = client.get('/')
    assert r.status_code == 503
    assert r.headers['Retry-After'] == '600'
    assert 'no-store' in r.headers['Cache-Control']
    body = r.get_data(as_text=True)
    assert 'quick tune-up' in body
    assert 'Back in a few minutes' in body
    assert '#FDF8F3' in body  # brand cream


@pytest.mark.parametrize('path', [
    '/track?x=1',
    '/digest/unhide/event/123?sig=abc',
    '/freeze/discard/5?t=abc',
    '/freeze/rows/5?t=abc',
    '/unsubscribe',
    '/dashboard',
    '/auth/login',
])
def test_on_signed_and_customer_links_are_503(client, paused, path):
    r = client.get(path)
    assert r.status_code == 503, path
    assert r.headers['Retry-After'] == '600'


def test_on_post_to_unsubscribe_is_503(client, paused):
    r = client.post('/unsubscribe', data={'email': 'a@b.co'})
    assert r.status_code == 503


def test_on_stripe_webhook_is_not_2xx(client, paused, monkeypatch):
    called = []
    import billing
    monkeypatch.setattr(billing, 'handle_webhook',
                        lambda *a, **k: called.append(1) or ({'ok': 1}, 200))
    r = client.post('/billing/webhook', data=b'{}',
                    headers={'Stripe-Signature': 't=1,v1=x'})
    assert r.status_code == 503
    assert r.headers['Retry-After'] == '600'
    assert r.get_json()['maintenance'] is True
    assert called == []  # the handler never ran: Stripe will retry


def test_on_other_webhooks_are_503(client, paused):
    assert client.post('/webhooks/resend', data=b'{}').status_code == 503
    assert client.post('/webhooks/twilio/sms', data={}).status_code == 503


def test_on_health_is_200_and_says_maintenance(client, paused):
    r = client.get('/health')
    assert r.status_code == 200
    assert r.get_json()['maintenance'] is True


def test_on_deploy_safety_reports_maintenance(client, paused):
    r = client.get('/deploy-safety')
    assert r.status_code == 200
    body = r.get_json()
    assert body['maintenance'] is True
    assert 'digests_in_flight' in body  # operator waits for zero


def test_on_static_files_still_served(client, paused):
    r = client.get('/static/favicon.ico')
    assert r.status_code != 503


def test_on_admin_read_page_with_key_is_200(client, paused):
    r = client.get('/admin/flags?key=' + ADMIN_KEY)
    assert r.status_code == 200
    rows = json.dumps(r.get_json())
    assert 'MAINTENANCE_MODE' in rows


def test_on_admin_read_page_with_header_key_is_200(client, paused):
    # /admin/flags itself only reads ?key=, so a 404 from the route proves
    # the gate let a header-authenticated admin request through.
    r = client.get('/admin/flags', headers={'X-Admin-Key': ADMIN_KEY})
    assert r.status_code != 503


def test_on_admin_without_key_is_503_not_404(client, paused):
    assert client.get('/admin/flags').status_code == 503
    assert client.get('/admin/flags?key=wrong').status_code == 503


@pytest.mark.parametrize('path', sorted(mm.CRON_WORK_PATHS))
def test_on_every_cron_work_endpoint_refuses_with_json(client, paused, path):
    r = client.get(path + '?key=' + ADMIN_KEY)
    assert r.status_code == 503, path
    body = r.get_json()
    assert body['status'] == 'maintenance'
    assert 'maintenance' in body['message'].lower() or 'tune-up' in body['message']
    assert r.headers['Retry-After'] == '600'


def test_cron_paths_cover_every_render_yaml_trigger():
    import re
    yaml = open('render.yaml').read()
    urls = re.findall(r'https://dailynest\.io(/admin/[\w/\-]+)', yaml)
    assert urls, 'render.yaml has no cron trigger URLs?'
    missing = [u for u in urls if u not in mm.CRON_WORK_PATHS]
    assert missing == [], ('cron endpoints that would still do work during '
                           'maintenance: %s' % missing)


def test_on_admin_execute_and_posts_refused_but_override_works(client, paused):
    r = client.get('/admin/flags?key=%s&execute=1' % ADMIN_KEY)
    assert r.status_code == 503
    r = client.post('/admin/send-letter?key=' + ADMIN_KEY, json={})
    assert r.status_code == 503
    r = client.get('/admin/flags?key=%s&execute=1&maintenance_override=1'
                   % ADMIN_KEY)
    assert r.status_code == 200


def test_on_json_clients_get_json(client, paused):
    r = client.get('/', headers={'Accept': 'application/json'})
    assert r.status_code == 503
    assert r.get_json()['maintenance'] is True


def test_gate_is_the_first_real_before_request_hook():
    import web_server
    names = [f.__name__ for f in
             web_server.app.before_request_funcs.get(None, [])]
    assert names.index('_maintenance_mode_gate') < names.index(
        '_restore_session_from_remember_cookie')


# ------------------------------------------------------------- scheduler

def _now():
    from datetime import datetime
    return datetime.now()


def _wait(pred, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def test_on_scheduler_choke_point_skips_and_logs(paused, capsys):
    ran = []
    sched = BackgroundScheduler(
        executors={'default': mm.MaintenanceAwareExecutor(2)})
    sched.start()
    seen = ''
    try:
        sched.add_job(lambda: ran.append(1), 'interval', seconds=60,
                      next_run_time=_now(), id='some_job')
        end = time.time() + 3
        while time.time() < end and '[maintenance] skip some_job' not in seen:
            time.sleep(0.05)
            seen += capsys.readouterr().out
    finally:
        sched.shutdown(wait=False)
    assert '[maintenance] skip some_job' in seen
    assert ran == []


def test_on_skip_prints_one_line(paused, capsys):
    assert mm.skip('thing') is True
    assert capsys.readouterr().out.strip() == '[maintenance] skip thing'


def test_off_skip_is_silent(env, capsys):
    mm.is_on()                 # first read opens the scratch database
    capsys.readouterr()
    assert mm.skip('thing') is False
    assert capsys.readouterr().out == ''


def test_multiuser_scheduler_uses_the_choke_point_executor(env, tmp_path):
    from database import Database
    from scheduler import MultiUserScheduler
    s = MultiUserScheduler(db=Database(db_path=str(tmp_path / 't.db')))
    assert isinstance(s.scheduler._lookup_executor('default'),
                      mm.MaintenanceAwareExecutor)


def test_on_catch_up_does_not_dispatch(paused, tmp_path, capsys):
    from database import Database
    from scheduler import MultiUserScheduler

    class Boom(list):
        def __iter__(self):
            raise AssertionError('catch-up walked households while paused')

    s = MultiUserScheduler(db=Database(db_path=str(tmp_path / 't.db')))
    s._catch_up_missed_household_digests(Boom([{'id': 'h'}]))
    assert '[maintenance] skip catch_up_missed_household_digests' in \
        capsys.readouterr().out


def test_on_boot_lane_skips(paused, capsys):
    import web_server
    web_server._run_boot_lane_queues(label='interval')
    out = capsys.readouterr().out
    assert '[maintenance] skip boot-lane:interval' in out
    assert 'queue run START' not in out


# ---------------------------------------------------- no-restart pause row

def test_row_pauses_and_unpauses_without_env(env):
    assert mm.is_on() is False
    assert mm.set_row(True) is True
    assert mm.is_on() is True
    assert mm.set_row(False) is False
    assert mm.is_on() is False


def test_env_still_wins_when_row_is_off(paused):
    mm.set_row(False)
    assert mm.is_on() is True


def test_unreadable_row_keeps_last_known_value(env, monkeypatch):
    import app_state
    mm.set_row(True)

    def boom(*a, **k):
        raise RuntimeError('database is locked')
    monkeypatch.setattr(app_state, 'get', boom)
    mm._cache['at'] = 0.0
    assert mm.is_on() is True


def test_admin_route_toggles_the_pause_and_passes_the_gate(client, env):
    r = client.get(f'/admin/maintenance?key={ADMIN_KEY}')
    assert r.status_code == 200 and r.get_json()['maintenance'] is False
    r = client.post(f'/admin/maintenance?key={ADMIN_KEY}&on=1')
    assert r.status_code == 200 and r.get_json()['maintenance'] is True
    assert client.get('/').status_code == 503
    # Lifting the pause works while paused (the route passes the gate).
    r = client.post(f'/admin/maintenance?key={ADMIN_KEY}&on=0')
    assert r.status_code == 200 and r.get_json()['maintenance'] is False
    assert client.get('/').status_code != 503


def test_admin_route_needs_the_key(client, env):
    assert client.post('/admin/maintenance?on=1').status_code in (404, 503)
    assert mm.is_on() is False
