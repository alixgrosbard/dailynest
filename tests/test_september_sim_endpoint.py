"""Network-free tests for the /admin/september-sim endpoint.

Covers the key gate, argument validation, the 202 + result-file + poll flow
(dry vs full), and that the poller reads the newest result. The sim engine
itself is stubbed so nothing here touches Gmail or the AI.
"""

import importlib
import json
import os
import tempfile
import time

import pytest


@pytest.fixture
def admin_key(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'sim-admin-key')
    return 'sim-admin-key'


@pytest.fixture
def db_path(monkeypatch, tmp_path):
    # DATABASE_PATH also drives where sim_results/ lands, so point it at a
    # temp dir under tmp_path.
    path = str(tmp_path / 'app.db')
    monkeypatch.setenv('DATABASE_PATH', path)
    return path


@pytest.fixture
def wired(db_path, admin_key, monkeypatch):
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True

    # Seed one user so the endpoint's email lookup succeeds.
    from database import Database
    db = Database(db_path)
    db.create_user(email='founder@example.com', google_id='g-f',
                   display_name='Founder')

    return web_server, web_server.app.test_client()


# ---------------------------------------------------------------------------
# Key gate (fail-closed)
# ---------------------------------------------------------------------------
def test_missing_key_404(wired):
    _ws, client = wired
    r = client.get('/admin/september-sim?user=founder@example.com'
                   '&start=2025-08-15&end=2025-10-01')
    assert r.status_code == 404


def test_wrong_key_404(wired):
    _ws, client = wired
    r = client.get('/admin/september-sim?key=nope&status=1')
    assert r.status_code == 404


def test_empty_env_key_fails_closed(wired, monkeypatch):
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    _ws, client = wired
    r = client.get('/admin/september-sim?key=&status=1')
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# Argument validation
# ---------------------------------------------------------------------------
def test_missing_user_400(wired, admin_key):
    _ws, client = wired
    r = client.get(f'/admin/september-sim?key={admin_key}'
                   '&start=2025-08-15&end=2025-10-01')
    assert r.status_code == 400
    assert 'user' in r.get_json()['error']


def test_missing_dates_400(wired, admin_key):
    _ws, client = wired
    r = client.get(f'/admin/september-sim?key={admin_key}'
                   '&user=founder@example.com')
    assert r.status_code == 400


def test_inverted_window_400(wired, admin_key):
    _ws, client = wired
    r = client.get(f'/admin/september-sim?key={admin_key}'
                   '&user=founder@example.com&start=2025-10-01&end=2025-08-15')
    assert r.status_code == 400
    assert 'window' in r.get_json()['error']


def test_unknown_user_404(wired, admin_key):
    _ws, client = wired
    r = client.get(f'/admin/september-sim?key={admin_key}'
                   '&user=nobody@example.com&start=2025-08-15&end=2025-10-01')
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# 202 + result-file + poll flow
# ---------------------------------------------------------------------------
def test_trigger_returns_202_and_writes_result(wired, admin_key, monkeypatch):
    ws, client = wired

    # Stub the engine so the daemon thread finishes fast + deterministically.
    import sim_september
    stub_result = {
        'user_id': 'u1', 'window': {'start': '2025-08-15',
                                     'end_exclusive': '2025-10-01'},
        'counts': {'captured': 3, 'graded_emails': 3},
        'summary': {'hit_rate': 1.0, 'wrong_date_count': 0,
                    'by_class': {'OK': 3}},
        'safety': {'real_db_untouched': True},
        'graded_emails': [{'id': 'm1', 'subject': 'x'}],
        'scanner_verdicts': [],
    }
    monkeypatch.setattr(sim_september, 'run_september_sim',
                        lambda **kw: stub_result)

    r = client.get(f'/admin/september-sim?key={admin_key}'
                   '&user=founder@example.com&start=2025-08-15&end=2025-10-01')
    assert r.status_code == 202
    body = r.get_json()
    assert body['status'] == 'accepted'
    assert body['result_file']

    # Wait for the daemon thread to write the 'done' result.
    deadline = time.time() + 5
    payload = None
    while time.time() < deadline:
        pr = client.get(f'/admin/september-sim?key={admin_key}&status=1')
        payload = pr.get_json()
        if payload.get('status') == 'done':
            break
        time.sleep(0.05)
    assert payload['status'] == 'done'
    # Dry (default) poll: counts + summary, NO per-email detail.
    assert 'counts' in payload
    assert 'summary' in payload
    assert 'graded_emails' not in payload


def test_full_poll_returns_detail(wired, admin_key, monkeypatch):
    ws, client = wired
    import sim_september
    stub_result = {
        'user_id': 'u1', 'window': {}, 'counts': {}, 'summary': {},
        'safety': {}, 'scanner_verdicts': [{'id': 'm1', 'verdict': 'dropped'}],
        'graded_emails': [{'id': 'm1', 'subject': 'x', 'findings': []}],
    }
    monkeypatch.setattr(sim_september, 'run_september_sim',
                        lambda **kw: stub_result)

    r = client.get(f'/admin/september-sim?key={admin_key}'
                   '&user=founder@example.com&start=2025-08-15&end=2025-10-01')
    assert r.status_code == 202

    deadline = time.time() + 5
    payload = None
    while time.time() < deadline:
        pr = client.get(f'/admin/september-sim?key={admin_key}&status=1&full=1')
        payload = pr.get_json()
        if payload.get('status') == 'done':
            break
        time.sleep(0.05)
    assert payload['status'] == 'done'
    # Full poll: the whole result including per-email detail.
    assert 'graded_emails' in payload['result']
    assert payload['result']['graded_emails'][0]['id'] == 'm1'


def test_poll_none_when_no_runs(wired, admin_key):
    _ws, client = wired
    r = client.get(f'/admin/september-sim?key={admin_key}&status=1')
    assert r.status_code == 200
    assert r.get_json()['status'] == 'none'


def test_engine_error_surfaces_in_poll(wired, admin_key, monkeypatch):
    ws, client = wired
    import sim_september

    def _boom(**kw):
        raise RuntimeError('gmail exploded')

    monkeypatch.setattr(sim_september, 'run_september_sim', _boom)

    r = client.get(f'/admin/september-sim?key={admin_key}'
                   '&user=founder@example.com&start=2025-08-15&end=2025-10-01')
    assert r.status_code == 202

    deadline = time.time() + 5
    payload = None
    while time.time() < deadline:
        pr = client.get(f'/admin/september-sim?key={admin_key}&status=1')
        payload = pr.get_json()
        if payload.get('status') in ('done', 'error'):
            break
        time.sleep(0.05)
    assert payload['status'] == 'error'
    assert 'gmail exploded' in payload['error']
