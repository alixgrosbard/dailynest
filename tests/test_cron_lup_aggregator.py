"""LUP aggregator cron: retry a deploy-window 502, never print ADMIN_KEY.

Anchor (2026-08-21): the 03:00 UTC run hit dailynest.io during an
overnight deploy, got a 502 in 506ms, and exited 1 without waiting.
Yesterday's run (89 users, 0 failed, 26s) was fine. Also the notify
path printed `...?key=<ADMIN_KEY>` into Render logs via HTTPError.
"""

import sys

import cron_lup_aggregator as cron


class _Resp:
    def __init__(self, status_code, payload=None, text=''):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = text if text else str(payload)

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise Exception(f'{self.status_code} Server Error')


def _ok_done():
    return _Resp(200, {
        'done': True,
        'processed': 2,
        'skipped_already_done': 0,
        'next_offset': None,
        'per_user': [],
    })


def test_redact_secrets_strips_admin_key():
    leaked = (
        '502 Server Error: Bad Gateway for url: '
        'https://dailynest.io/admin/notify?key=SUPER_SECRET_ADMIN_KEY'
    )
    out = cron._redact_secrets(leaked)
    assert 'SUPER_SECRET_ADMIN_KEY' not in out
    assert 'key=REDACTED' in out
    assert 'dailynest.io/admin/notify' in out


def test_response_preview_does_not_dump_html_502_page():
    html = '<!DOCTYPE html>\n<html lang="en"><head><title>502</title>' + ('x' * 400)
    preview = cron._response_preview(_Resp(502, text=html))
    assert 'DOCTYPE' not in preview
    assert 'HTML error page' in preview
    assert 'SECRET' not in preview


def test_retries_502_then_succeeds(monkeypatch):
    hits = {'n': 0}
    sleeps = []

    def fake_get(url, params=None, timeout=None):
        hits['n'] += 1
        if hits['n'] < 3:
            return _Resp(502, text='<!DOCTYPE html><title>502</title>')
        return _ok_done()

    monkeypatch.setitem(sys.modules, 'requests', type('R', (), {'get': staticmethod(fake_get)}))
    monkeypatch.setattr(cron.time, 'sleep', lambda s: sleeps.append(s))

    code = cron._run_via_http('https://dailynest.io/admin/lup/run-aggregator', 'k')
    assert code == 0
    assert hits['n'] == 3
    assert sleeps == [15, 30]


def test_404_does_not_retry(monkeypatch):
    hits = {'n': 0}
    sleeps = []

    def fake_get(url, params=None, timeout=None):
        hits['n'] += 1
        return _Resp(404, {'error': 'not found'}, text='{"error":"not found"}')

    def fake_post(*args, **kwargs):
        return _Resp(200, {})

    monkeypatch.setitem(
        sys.modules, 'requests',
        type('R', (), {
            'get': staticmethod(fake_get),
            'post': staticmethod(fake_post),
        }),
    )
    monkeypatch.setattr(cron.time, 'sleep', lambda s: sleeps.append(s))

    code = cron._run_via_http('https://dailynest.io/admin/lup/run-aggregator', 'k')
    assert code == 1
    assert hits['n'] == 1
    assert sleeps == []


def test_exhausted_502_exits_1(monkeypatch):
    hits = {'n': 0}
    sleeps = []

    def fake_get(url, params=None, timeout=None):
        hits['n'] += 1
        return _Resp(502, text='<!DOCTYPE html><title>502</title>')

    def fake_post(*args, **kwargs):
        class _Ok:
            def raise_for_status(self):
                return None
        return _Ok()

    monkeypatch.setitem(
        sys.modules, 'requests',
        type('R', (), {
            'get': staticmethod(fake_get),
            'post': staticmethod(fake_post),
        }),
    )
    monkeypatch.setattr(cron.time, 'sleep', lambda s: sleeps.append(s))

    code = cron._run_via_http('https://dailynest.io/admin/lup/run-aggregator', 'k')
    assert code == 1
    assert hits['n'] == 1 + len(cron.RETRY_BACKOFF_SECONDS)
    assert sleeps == list(cron.RETRY_BACKOFF_SECONDS)


def test_notify_failure_does_not_print_admin_key(monkeypatch, capsys):
    class _HTTPError(Exception):
        pass

    def fake_post(url, params=None, json=None, timeout=None):
        class _Bad:
            status_code = 502
            text = '<!DOCTYPE html>'

            def raise_for_status(self):
                raise _HTTPError(
                    '502 Server Error: Bad Gateway for url: '
                    f'{url}?key={params["key"]}'
                )
        return _Bad()

    monkeypatch.setitem(
        sys.modules, 'requests',
        type('R', (), {'post': staticmethod(fake_post)}),
    )
    cron._notify_alert(
        'https://dailynest.io/admin/lup/run-aggregator',
        'SUPER_SECRET_ADMIN_KEY',
        'subj',
        'body',
    )
    out = capsys.readouterr().out
    assert 'SUPER_SECRET_ADMIN_KEY' not in out
    assert 'key=REDACTED' in out
    assert '_notify_alert failed' in out
