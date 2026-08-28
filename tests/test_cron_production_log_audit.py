"""Production Log audit cron: skip is green, an unknown answer is red.

An auditor whose outage looks like a clean board is worse than no
auditor. The cron must exit 1 when it cannot establish the answer, and
exit 0 when the flag is off or every shipping day already has a row.
"""

import os
import sys

import cron_production_log_audit as cron


class _Resp:
    def __init__(self, status_code, payload=None, text=''):
        self.status_code = status_code
        self._payload = payload
        self.text = text if text else ('' if payload is None else str(payload))

    def json(self):
        if self._payload is None:
            raise ValueError('not json')
        return self._payload


def _patch_get(monkeypatch, fake_get):
    monkeypatch.setitem(
        sys.modules, 'requests',
        type('R', (), {'get': staticmethod(fake_get)}))


def test_skipped_flag_exits_0_even_on_non_200(monkeypatch):
    seen = {}

    def fake_get(url, params=None, timeout=None, allow_redirects=None):
        seen['params'] = params
        return _Resp(503, {'skipped': True, 'why': 'flag off'})

    _patch_get(monkeypatch, fake_get)
    code = cron._run_via_http('https://dailynest.io/admin/x', 'k', '7')
    assert code == 0
    assert seen['params']['scheduled'] == '1'
    assert seen['params']['execute'] == '1'
    assert seen['params']['days'] == '7'


def test_could_not_establish_the_answer_exits_1(monkeypatch):
    def fake_get(url, params=None, timeout=None, allow_redirects=None):
        return _Resp(200, {'ok': False, 'reason': 'Notion down'})

    _patch_get(monkeypatch, fake_get)
    assert cron._run_via_http('https://dailynest.io/admin/x', 'k', '') == 1


def test_non_json_exits_1(monkeypatch):
    def fake_get(url, params=None, timeout=None, allow_redirects=None):
        return _Resp(502, payload=None, text='<!DOCTYPE html>502')

    _patch_get(monkeypatch, fake_get)
    assert cron._run_via_http('https://dailynest.io/admin/x', 'k', '') == 1


def test_http_failure_exits_1(monkeypatch):
    def fake_get(url, params=None, timeout=None, allow_redirects=None):
        raise RuntimeError('connection reset')

    _patch_get(monkeypatch, fake_get)
    assert cron._run_via_http('https://dailynest.io/admin/x', 'k', '') == 1


def test_clean_board_exits_0(monkeypatch):
    def fake_get(url, params=None, timeout=None, allow_redirects=None):
        return _Resp(200, {'ok': True, 'missing': 0, 'checked': 4,
                           'unmatched': []})

    _patch_get(monkeypatch, fake_get)
    assert cron._run_via_http('https://dailynest.io/admin/x', 'k', '') == 0


def test_missing_days_still_exit_0_after_writing_the_card(monkeypatch, capsys):
    """A found gap is a card, not a red cron. Red is reserved for
    'we could not tell'."""
    def fake_get(url, params=None, timeout=None, allow_redirects=None):
        return _Resp(200, {
            'ok': True, 'missing': 2, 'checked': 9,
            'missed_days': [{'day': '2026-08-26'}, {'day': '2026-08-27'}],
            'wrote': {'action': 'created', 'url': 'https://notion.so/card'},
        })

    _patch_get(monkeypatch, fake_get)
    assert cron._run_via_http('https://dailynest.io/admin/x', 'k', '') == 0
    out = capsys.readouterr().out
    assert '2026-08-26' in out
    assert 'created' in out


def test_local_unset_env_is_a_noop(monkeypatch):
    monkeypatch.delenv('PRODUCTION_LOG_AUDIT_TRIGGER_URL', raising=False)
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    monkeypatch.delenv('PRODUCTION_LOG_AUDIT_DAYS', raising=False)
    assert cron.main() == 0
