"""Network-free tests for /admin/september-class-audit (brief B8).

Key gate (fail-closed), argument validation, and the 202 + result-file +
poll flow with the audit engine stubbed — nothing touches Gmail or the AI.
"""

import importlib
import json
import os

import pytest


@pytest.fixture
def admin_key(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'audit-admin-key')
    return 'audit-admin-key'


@pytest.fixture
def wired(monkeypatch, tmp_path, admin_key):
    path = str(tmp_path / 'app.db')
    monkeypatch.setenv('DATABASE_PATH', path)
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True

    from database import Database
    db = Database(path)
    db.create_user(email='founder@example.com', google_id='g-f',
                   display_name='Founder')
    return web_server, web_server.app.test_client()


def test_missing_key_404(wired):
    _ws, client = wired
    r = client.get('/admin/september-class-audit?user=founder@example.com'
                   '&start=2025-09-01&end=2025-10-01')
    assert r.status_code == 404


def test_empty_env_key_fails_closed(wired, monkeypatch):
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    _ws, client = wired
    r = client.get('/admin/september-class-audit?key=&status=1')
    assert r.status_code == 404


def test_missing_user_400(wired, admin_key):
    _ws, client = wired
    r = client.get(f'/admin/september-class-audit?key={admin_key}'
                   '&start=2025-09-01&end=2025-10-01')
    assert r.status_code == 400


def test_bad_window_400(wired, admin_key):
    _ws, client = wired
    r = client.get(f'/admin/september-class-audit?key={admin_key}'
                   '&user=founder@example.com'
                   '&start=2025-10-01&end=2025-09-01')
    assert r.status_code == 400


def test_unknown_user_404(wired, admin_key):
    _ws, client = wired
    r = client.get(f'/admin/september-class-audit?key={admin_key}'
                   '&user=nobody@example.com'
                   '&start=2025-09-01&end=2025-10-01')
    assert r.status_code == 404


def test_trigger_202_and_poll_reads_result(wired, admin_key, monkeypatch):
    ws, client = wired

    # Stub the engine so the daemon thread completes instantly offline.
    import september_class_audit as sca

    def _fake_run(user_id, start_date, end_date, max_emails=200, **kw):
        return {'user_id': user_id,
                'window': {'start': start_date, 'end_exclusive': end_date},
                'audit_status': 'ok',
                'counts': {'in_window': 0, 'captured': 0, 'tagged': 0},
                'scorecard': {}, 'emails': [],
                'safety': {'state_untouched': True}}
    monkeypatch.setattr(sca, 'run_class_audit', _fake_run)

    r = client.get(f'/admin/september-class-audit?key={admin_key}'
                   '&user=founder@example.com'
                   '&start=2025-09-01&end=2025-10-01&max=50')
    assert r.status_code == 202
    body = r.get_json()
    assert body['status'] == 'accepted'
    assert body['max_emails'] == 50
    result_file = body['result_file']
    assert result_file.startswith('classaudit_')

    # The daemon thread is fast with the stub; wait for the done payload.
    import time
    results_dir = ws._sim_results_dir()
    payload = None
    for _ in range(50):
        with open(os.path.join(results_dir, result_file)) as f:
            payload = json.load(f)
        if payload.get('status') != 'running':
            break
        time.sleep(0.05)
    assert payload['status'] == 'done'

    # Poll mode returns the scorecard summary by default.
    r2 = client.get(f'/admin/september-class-audit?key={admin_key}&status=1')
    assert r2.status_code == 200
    polled = r2.get_json()
    assert polled['status'] == 'done'
    assert polled['audit_status'] == 'ok'
    assert 'scorecard' in polled
    # Dry poll omits the per-email detail.
    assert 'emails' not in polled


def test_poll_full_returns_everything(wired, admin_key, monkeypatch):
    ws, client = wired
    import september_class_audit as sca

    def _fake_run(user_id, start_date, end_date, max_emails=200, **kw):
        return {'user_id': user_id, 'audit_status': 'ok',
                'counts': {}, 'scorecard': {},
                'emails': [{'id': 'x'}], 'safety': {}}
    monkeypatch.setattr(sca, 'run_class_audit', _fake_run)

    r = client.get(f'/admin/september-class-audit?key={admin_key}'
                   '&user=founder@example.com'
                   '&start=2025-09-01&end=2025-10-01')
    assert r.status_code == 202
    import time
    results_dir = ws._sim_results_dir()
    rf = r.get_json()['result_file']
    for _ in range(50):
        with open(os.path.join(results_dir, rf)) as f:
            if json.load(f).get('status') != 'running':
                break
        time.sleep(0.05)
    r2 = client.get(f'/admin/september-class-audit?key={admin_key}'
                    '&status=1&full=1')
    assert r2.status_code == 200
    payload = r2.get_json()
    assert payload['status'] == 'done'
    assert payload['result']['emails'] == [{'id': 'x'}]
