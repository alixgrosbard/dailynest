"""/admin/radar/parity-log — read-only Gate 4 clock monitor (admin-gated,
fail-closed). Surfaces per-day records + a 5-day summary; a divergence resets
the clean counter and raises an impossible-to-miss ALERT."""
import os
import json
import tempfile
import pytest


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'testkey123')
    import web_server
    return web_server.app.test_client()


def _seed(monkeypatch, recs):
    p = os.path.join(tempfile.mkdtemp(), 'parity.jsonl')
    with open(p, 'w') as f:
        for r in recs:
            f.write(json.dumps(r) + '\n')
    import radar_parity
    monkeypatch.setattr(radar_parity, '_parity_log_path', lambda *a, **k: p)
    return p


def _rec(date, diverged=False):
    return {'date': date, 'user': 'a@x', 'diverged': diverged,
            'n_on': 5, 'n_off': (6 if diverged else 5),
            'only_with_passes': [], 'only_without_passes': []}


def test_fail_closed_on_bad_or_missing_key(client, monkeypatch):
    _seed(monkeypatch, [_rec('2026-06-15')])
    assert client.get('/admin/radar/parity-log?key=wrong').status_code == 404
    assert client.get('/admin/radar/parity-log').status_code == 404


def test_all_clean_five_days_ready_to_delete(client, monkeypatch):
    _seed(monkeypatch, [_rec(f'2026-06-1{d}') for d in range(5, 10)])  # 5 clean days
    d = client.get('/admin/radar/parity-log?key=testkey123').get_json()
    assert d['consecutive_clean_days'] == 5
    assert d['ready_to_delete'] is True
    assert d['ALERT'] is None
    assert 'last divergence: none' in d['summary']


def test_divergence_alerts_and_resets_counter(client, monkeypatch):
    _seed(monkeypatch, [_rec('2026-06-15'), _rec('2026-06-16'),
                        _rec('2026-06-17', diverged=True), _rec('2026-06-18')])
    d = client.get('/admin/radar/parity-log?key=testkey123').get_json()
    assert d['consecutive_clean_days'] == 1          # reset by the 6-17 divergence
    assert d['ready_to_delete'] is False
    assert d['ALERT'] and '2026-06-17' in d['ALERT']
    assert d['diverged_dates'] == ['2026-06-17']


def test_no_records_yet(client, monkeypatch):
    import radar_parity
    monkeypatch.setattr(radar_parity, '_parity_log_path',
                        lambda *a, **k: '/tmp/does-not-exist-parity.jsonl')
    d = client.get('/admin/radar/parity-log?key=testkey123').get_json()
    assert d['status'] == 'no records yet'
