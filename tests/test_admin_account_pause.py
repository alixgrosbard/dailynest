"""/admin/account/pause — the missing support lever (2026-07-29).

A customer (rjbrummer@gmail.com) emailed the founder personally asking to
stop his digests. There was no admin path to honor it: the recipient
unsubscribe endpoint covers co-parents only, and the in-digest footer link
is broken for account holders (bare /unsubscribe, no token -> "This link
didn't work"; and even tokenized it governs announcement blasts only, never
the digest). This endpoint is the lever, and these tests pin its safety
properties: read-only by default, reversible, key-gated, billing untouched.
"""
import pytest

import web_server


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
    web_server.app.config['TESTING'] = True
    with web_server.app.test_client() as c:
        yield c


class _FakeDB:
    def __init__(self, user=None):
        self._user = user
        self.updates = []

    def get_user_by_email(self, email):
        return self._user

    def update_user(self, user_id, **kw):
        self.updates.append((user_id, kw))
        if self._user is not None:
            self._user.update(kw)
        return True


ACTIVE_USER = {'id': 'u1', 'email': 'rjbrummer@gmail.com', 'is_active': 1}


def _install(monkeypatch, db):
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)


def test_requires_admin_key(client):
    r = client.get('/admin/account/pause?email=a@x.com')
    assert r.status_code == 404


def test_preview_is_read_only(client, monkeypatch):
    db = _FakeDB(dict(ACTIVE_USER))
    _install(monkeypatch, db)
    r = client.get('/admin/account/pause?key=test-admin-key&email=rjbrummer@gmail.com')
    assert r.status_code == 200
    body = r.get_json()
    assert body['was_active'] is True
    assert body['changed'] is False
    assert db.updates == []          # nothing written on a preview


def test_execute_stops_the_digest(client, monkeypatch):
    db = _FakeDB(dict(ACTIVE_USER))
    _install(monkeypatch, db)
    r = client.get('/admin/account/pause?key=test-admin-key'
                   '&email=rjbrummer@gmail.com&execute=1')
    body = r.get_json()
    assert body['changed'] is True
    assert body['is_active_now'] == 0
    assert db.updates == [('u1', {'is_active': 0})]


def test_resume_is_the_one_switch_back(client, monkeypatch):
    paused = dict(ACTIVE_USER, is_active=0)
    db = _FakeDB(paused)
    _install(monkeypatch, db)
    r = client.get('/admin/account/pause?key=test-admin-key'
                   '&email=rjbrummer@gmail.com&resume=1&execute=1')
    body = r.get_json()
    assert body['action'] == 'resume'
    assert body['changed'] is True
    assert db.updates == [('u1', {'is_active': 1})]


def test_execute_is_idempotent(client, monkeypatch):
    db = _FakeDB(dict(ACTIVE_USER, is_active=0))
    _install(monkeypatch, db)
    r = client.get('/admin/account/pause?key=test-admin-key'
                   '&email=rjbrummer@gmail.com&execute=1')
    body = r.get_json()
    assert body['changed'] is False       # already paused
    assert db.updates == []


def test_unknown_account_404s(client, monkeypatch):
    _install(monkeypatch, _FakeDB(None))
    r = client.get('/admin/account/pause?key=test-admin-key&email=nobody@x.com')
    assert r.status_code == 404


def test_email_required(client, monkeypatch):
    _install(monkeypatch, _FakeDB(None))
    r = client.get('/admin/account/pause?key=test-admin-key')
    assert r.status_code == 400


def test_billing_fields_are_never_touched(client, monkeypatch):
    """Pausing sends must not cancel a subscription — Stripe is separate."""
    db = _FakeDB(dict(ACTIVE_USER, stripe_subscription_id='sub_123'))
    _install(monkeypatch, db)
    client.get('/admin/account/pause?key=test-admin-key'
               '&email=rjbrummer@gmail.com&execute=1')
    for _uid, kw in db.updates:
        assert set(kw) == {'is_active'}
