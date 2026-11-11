"""Same-origin guard for form posts (request_origin.py, SAME_ORIGIN_FORMS).

A stranger's page must not be able to add a briefing recipient or delete an
account by getting the parent's browser to POST to us (directly, or by having
the sign-in bounce replay the stranger's form). Also: /fix-account and the
signed digest release link change state only on POST.
"""
import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import request_origin as ro  # noqa: E402

HOST = 'dailynest.io'


def ok(headers, host=HOST, method='POST'):
    return ro.request_is_same_site(headers, host, method)[0]


# ------------------------------------------------------------ pure function

def test_cross_site_origin_refused():
    assert not ok({'Origin': 'https://evil.example'})


def test_origin_null_refused():
    assert not ok({'Origin': 'null'})


def test_foreign_referer_without_origin_refused():
    assert not ok({'Referer': 'https://evil.example/page'})


def test_own_hosts_allowed():
    assert ok({'Origin': 'https://dailynest.io'})
    assert ok({'Origin': 'https://join.dailynest.io'})
    assert ok({'Origin': 'https://www.dailynest.io'})
    assert ok({'Referer': 'https://dailynest.io/settings'})


def test_request_own_host_allowed_port_stripped():
    assert ok({'Origin': 'http://localhost:5050'}, host='localhost:5050')
    assert not ok({'Origin': 'http://localhost:5050'}, host='dailynest.io')


def test_lookalike_host_refused():
    assert not ok({'Origin': 'https://dailynest.io.evil.example'})
    assert not ok({'Origin': 'https://evildailynest.io'})


def test_no_headers_allowed():
    assert ok({})


def test_origin_wins_over_referer():
    assert not ok({'Origin': 'https://evil.example',
                   'Referer': 'https://dailynest.io/x'})


def test_safe_methods_never_checked():
    assert ok({'Origin': 'https://evil.example'}, method='GET')


@pytest.mark.parametrize('path', [
    '/billing/webhook', '/webhooks/stripe', '/email/inbound', '/sms/inbound',
    '/unsubscribe', '/unsubscribe/recipient', '/admin/flags', '/health'])
def test_exempt_paths(path):
    assert ro.is_exempt_path(path)


def test_customer_paths_not_exempt():
    for path in ('/settings/recipients', '/account/delete', '/fix-account'):
        assert not ro.is_exempt_path(path)


@pytest.mark.parametrize('v,expected', [
    (None, True), ('1', True), ('0', False), ('false', False),
    ('No', False), ('OFF', False)])
def test_kill_switch_values(monkeypatch, v, expected):
    if v is None:
        monkeypatch.delenv('SAME_ORIGIN_FORMS', raising=False)
    else:
        monkeypatch.setenv('SAME_ORIGIN_FORMS', v)
    assert ro.enabled() is expected


# ------------------------------------------------------------ the hook

@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv('SAME_ORIGIN_FORMS', raising=False)
    import web_server
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


EVIL = {'Origin': 'https://evil.example'}


def test_hook_refuses_cross_site_post(client):
    r = client.post('/settings/recipients', data={'email': 'a@b.com'}, headers=EVIL)
    assert r.status_code == 403
    assert "didn't accept it" in r.get_data(as_text=True)


def test_hook_refuses_origin_null_and_foreign_referer(client):
    assert client.post('/account/delete', headers={'Origin': 'null'}).status_code == 403
    assert client.post('/account/delete',
                       headers={'Referer': 'https://evil.example/'}).status_code == 403


def test_hook_lets_own_origin_through(client):
    for origin in ('https://dailynest.io', 'https://join.dailynest.io'):
        r = client.post('/settings/recipients', headers={'Origin': origin})
        assert r.status_code != 403


def test_hook_lets_header_less_post_through(client):
    assert client.post('/settings/recipients').status_code != 403


@pytest.mark.parametrize('path', [
    '/billing/webhook', '/webhooks/anything', '/webhooks/twilio/sms',
    '/email/inbound', '/sms/inbound', '/unsubscribe', '/unsubscribe/recipient', '/admin/nothing-here'])
def test_hook_exempt_paths_not_refused(client, path):
    # The route may answer 403 for its own reasons (bad signature); what must
    # not happen is OUR same-origin refusal.
    r = client.post(path, headers=EVIL)
    assert ro.REFUSAL_TEXT not in r.get_data(as_text=True)


def test_hook_kill_switch_off_allows(client, monkeypatch):
    monkeypatch.setenv('SAME_ORIGIN_FORMS', '0')
    r = client.post('/settings/recipients', headers=EVIL)
    assert r.status_code != 403


def test_hook_log_line_has_no_query_or_body(client, capsys):
    client.post('/settings/recipients?secret=abc', data={'email': 'x@y.com'},
                headers={'Origin': 'https://evil.example',
                         'Referer': 'https://evil.example/p?token=zzz'})
    out = capsys.readouterr().out
    line = [l for l in out.splitlines() if '[same-origin]' in l][0]
    assert 'origin_host=evil.example' in line
    assert 'secret' not in line and 'token' not in line and 'x@y.com' not in line


# ------------------------------------------------------------ replay stash

def _stash_with(monkeypatch, headers):
    """Run auth._stash_post_for_replay in a POST request with `headers`."""
    import auth
    import web_server

    saved = []

    class FakeDb:
        def cleanup_expired_pending_forms(self):
            pass

        def stash_pending_form(self, token, url, data):
            saved.append((token, url, data))
            return True

    monkeypatch.setattr(auth, 'Database', lambda *a, **k: FakeDb())
    with web_server.app.test_request_context(
            '/settings/recipients', method='POST',
            data={'email': 'evil@example.com'}, headers=headers,
            base_url='https://dailynest.io'):
        auth._stash_post_for_replay()
    return saved


def test_stash_refuses_cross_site(monkeypatch):
    assert _stash_with(monkeypatch, EVIL) == []


def test_stash_refuses_when_no_origin_or_referer(monkeypatch):
    assert _stash_with(monkeypatch, {}) == []


def test_stash_accepts_same_site(monkeypatch):
    saved = _stash_with(monkeypatch, {'Origin': 'https://dailynest.io'})
    assert len(saved) == 1 and saved[0][2] == {'email': 'evil@example.com'}
    saved = _stash_with(monkeypatch,
                        {'Referer': 'https://dailynest.io/settings'})
    assert len(saved) == 1


# ------------------------------------------------------------ /fix-account

SITE = 'https://dailynest.io'


class _Site:
    """Test client that always talks to https://dailynest.io."""

    def __init__(self, c):
        self._c = c

    def get(self, *a, **k):
        return self._c.get(*a, base_url=SITE, **k)

    def post(self, *a, **k):
        return self._c.post(*a, base_url=SITE, **k)

    def session_transaction(self):
        return self._c.session_transaction(base_url=SITE)


@pytest.fixture
def fix_client(monkeypatch):
    monkeypatch.delenv('SAME_ORIGIN_FORMS', raising=False)
    import web_server
    web_server.app.config['TESTING'] = True
    calls = {'revoke': 0, 'delete': 0}

    class FakeCreds:
        token = 'tok'

    class FakeTM:
        def __init__(self, db):
            pass

        def get_credentials(self, uid):
            return FakeCreds()

        def delete_tokens(self, uid):
            calls['delete'] += 1

    import requests
    monkeypatch.setattr(web_server, 'TokenManager', FakeTM)
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: object())
    monkeypatch.setattr(requests, 'post',
                        lambda *a, **k: calls.__setitem__('revoke', calls['revoke'] + 1))
    # SESSION_COOKIE_SECURE + a .dailynest.io cookie domain: talk https.
    c = web_server.app.test_client()
    with c.session_transaction(base_url=SITE) as sess:
        sess['user_id'] = 'u1'
    return _Site(c), calls


def test_fix_account_get_does_not_revoke_or_delete(fix_client):
    c, calls = fix_client
    r = c.get('/fix-account')
    assert r.status_code == 200
    assert 'method="POST"' in r.get_data(as_text=True)
    assert calls == {'revoke': 0, 'delete': 0}
    with c.session_transaction() as sess:
        assert sess.get('user_id') == 'u1'


def test_fix_account_post_still_resets(fix_client):
    c, calls = fix_client
    r = c.post('/fix-account')
    assert r.status_code == 302
    assert calls == {'revoke': 1, 'delete': 1}
    with c.session_transaction() as sess:
        assert 'user_id' not in sess


def test_fix_account_cross_site_post_refused(fix_client):
    c, calls = fix_client
    assert c.post('/fix-account', headers=EVIL).status_code == 403
    assert calls == {'revoke': 0, 'delete': 0}


def test_fix_account_get_without_session_still_redirects(monkeypatch):
    import web_server
    web_server.app.config['TESTING'] = True
    r = web_server.app.test_client().get('/fix-account')
    assert r.status_code == 302


# ------------------------------------------------------------ digest-gate
# GET-does-not-release and POST-does-release are pinned in
# tests/test_digest_safety_gate.py::test_signed_release_link_sends_held_html_once
# (real DB, real send path); here we pin the cross-site refusal.

def test_digest_gate_release_cross_site_post_refused(client):
    r = client.post('/digest-gate/release/1?t=abc', headers=EVIL)
    assert r.status_code == 403
