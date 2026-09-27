"""/admin/lifecycle/send-welcome — one named customer, not a sweep.

Shipped 2026-09-07 without tests. maybe_send_welcome stamps
onboarding_completed_at, which would enrol a six-month customer in Emails
3/4 off today — the age guard and dry-run default must hold.
"""
from datetime import date, timedelta

import lifecycle
import pytest

import web_server

KEY = 'test-admin-key'


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', KEY)
    web_server.app.config['TESTING'] = True
    with web_server.app.test_client() as c:
        yield c


class _FakeDB:
    def __init__(self, user=None):
        self._user = user
        self.lookups = []

    def get_user_by_email_ci(self, email):
        self.lookups.append(('ci', email))
        if self._user and (self._user.get('email') or '').lower() == (email or '').lower():
            return self._user
        return None

    def get_user_by_email(self, email):
        self.lookups.append(('exact', email))
        return self.get_user_by_email_ci(email)


def _user(age_days=2, email='new@example.com', name='Sarah Jones', created_at=None):
    if created_at is None and age_days is not None:
        created_at = (date.today() - timedelta(days=age_days)).isoformat()
    return {'id': 'u1', 'email': email, 'display_name': name, 'created_at': created_at}


def _install(monkeypatch, db, sent=False, send_result='sent'):
    calls = []
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)
    monkeypatch.setattr(lifecycle, 'already_sent', lambda *a, **k: sent)

    def _send(db, user, sender=None, now=None):
        calls.append(user)
        return send_result

    monkeypatch.setattr(lifecycle, 'maybe_send_welcome', _send)
    return calls


def _url(email='new@example.com', **params):
    q = f'/admin/lifecycle/send-welcome?key={KEY}&email={email}'
    for k, v in params.items():
        q += f'&{k}={v}'
    return q


# ------------------------------------------------------------------ #
# Auth — fail closed, never touch lifecycle or the customer table     #
# ------------------------------------------------------------------ #


def test_no_key_is_404_without_lookup(client, monkeypatch):
    db = _FakeDB(_user())
    calls = _install(monkeypatch, db)
    r = client.get('/admin/lifecycle/send-welcome?email=new@example.com')
    assert r.status_code == 404
    assert r.get_json() == {'error': 'not found'}
    assert db.lookups == []
    assert calls == []


def test_wrong_key_is_404_without_lookup(client, monkeypatch):
    db = _FakeDB(_user())
    calls = _install(monkeypatch, db)
    r = client.get('/admin/lifecycle/send-welcome?key=wrong&email=new@example.com')
    assert r.status_code == 404
    assert db.lookups == []
    assert calls == []


def test_unset_admin_key_fails_closed(client, monkeypatch):
    """An empty ADMIN_KEY must not make key=anything valid."""
    db = _FakeDB(_user())
    calls = _install(monkeypatch, db)
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    r = client.get(f'/admin/lifecycle/send-welcome?key={KEY}&email=new@example.com')
    assert r.status_code == 404
    assert db.lookups == []
    assert calls == []


# ------------------------------------------------------------------ #
# Input validation                                                    #
# ------------------------------------------------------------------ #


def test_missing_email_is_400(client, monkeypatch):
    db = _FakeDB(None)
    calls = _install(monkeypatch, db)
    r = client.get(f'/admin/lifecycle/send-welcome?key={KEY}')
    assert r.status_code == 400
    assert r.get_json()['error'] == 'email required'
    assert calls == []


def test_blank_email_is_400(client, monkeypatch):
    db = _FakeDB(None)
    calls = _install(monkeypatch, db)
    r = client.get(f'/admin/lifecycle/send-welcome?key={KEY}&email=%20')
    assert r.status_code == 400
    assert calls == []


def test_unknown_email_is_404(client, monkeypatch):
    db = _FakeDB(None)
    calls = _install(monkeypatch, db)
    r = client.get(_url('nobody@example.com'))
    assert r.status_code == 404
    assert r.get_json()['error'] == 'no customer with that address'
    assert calls == []


def test_lookup_is_case_insensitive(client, monkeypatch):
    db = _FakeDB(_user(email='New@Example.COM'))
    calls = _install(monkeypatch, db)
    r = client.get(_url('new@example.com'))
    assert r.status_code == 200
    assert db.lookups and db.lookups[0] == ('ci', 'new@example.com')
    assert calls == []


# ------------------------------------------------------------------ #
# Age guard — refuse old signups unless force                           #
# ------------------------------------------------------------------ #


def test_old_account_refused_without_force(client, monkeypatch):
    """Six months in, a welcome would enrol them in Emails 3/4 off today."""
    db = _FakeDB(_user(age_days=60))
    calls = _install(monkeypatch, db)
    r = client.get(_url())
    assert r.status_code == 400
    body = r.get_json()
    assert body['account_age_days'] == 60
    assert 'recent signup' in body['error']
    assert calls == []


@pytest.mark.parametrize('created_at', [None, '', 'not-a-date'])
def test_unreadable_created_at_refused(client, monkeypatch, created_at):
    """Unreadable age is treated as too old — never guess and send."""
    db = _FakeDB(_user(age_days=None, created_at=created_at))
    calls = _install(monkeypatch, db)
    r = client.get(_url())
    assert r.status_code == 400
    assert r.get_json()['account_age_days'] is None
    assert calls == []


def test_exactly_thirty_days_is_allowed(client, monkeypatch):
    """Boundary: > 30 refuses, == 30 is fine."""
    db = _FakeDB(_user(age_days=30))
    calls = _install(monkeypatch, db)
    r = client.get(_url())
    assert r.status_code == 200
    assert r.get_json()['account_age_days'] == 30
    assert calls == []


def test_force_overrides_age_on_dry_run(client, monkeypatch):
    db = _FakeDB(_user(age_days=90))
    calls = _install(monkeypatch, db)
    r = client.get(_url(force='1'))
    assert r.status_code == 200
    body = r.get_json()
    assert body['dry_run'] is True
    assert calls == []


# ------------------------------------------------------------------ #
# Dry-run default                                                     #
# ------------------------------------------------------------------ #


def test_dry_run_is_default(client, monkeypatch):
    db = _FakeDB(_user(age_days=2))
    calls = _install(monkeypatch, db)
    r = client.get(_url())
    assert r.status_code == 200
    body = r.get_json()
    assert body['dry_run'] is True
    assert body['subject'] == lifecycle.build_welcome_email('Sarah')['subject']
    assert body['greeting_name'] == 'Sarah'
    assert body['already_sent'] is False
    assert 'execute=1' in body['note']
    assert calls == []


def test_dry_run_catches_mail_merge_greeting(client, monkeypatch):
    """Display name == email localpart must read 'there', not the handle."""
    db = _FakeDB(_user(
        age_days=2,
        email='savannahdboyd@gmail.com',
        name='savannahdboyd',
    ))
    calls = _install(monkeypatch, db)
    r = client.get(_url('savannahdboyd@gmail.com'))
    body = r.get_json()
    assert body['greeting_name'] == 'there'
    assert calls == []


def test_already_sent_dry_run_note_says_no_op(client, monkeypatch):
    db = _FakeDB(_user(age_days=2))
    calls = _install(monkeypatch, db, sent=True)
    r = client.get(_url())
    body = r.get_json()
    assert body['already_sent'] is True
    assert 'no-op' in body['note']
    assert calls == []


# ------------------------------------------------------------------ #
# Execute                                                           #
# ------------------------------------------------------------------ #


def test_execute_calls_maybe_send_welcome_once(client, monkeypatch):
    db = _FakeDB(_user(age_days=2))
    calls = _install(monkeypatch, db, send_result='sent')
    r = client.get(_url(execute='1'))
    assert r.status_code == 200
    body = r.get_json()
    assert body['dry_run'] is False
    assert body['result'] == 'sent'
    assert len(calls) == 1
    assert calls[0]['id'] == 'u1'


def test_force_and_execute_on_old_account_sends(client, monkeypatch):
    """force=1 is a real override, not just a preview escape hatch."""
    db = _FakeDB(_user(age_days=120))
    calls = _install(monkeypatch, db, send_result='sent')
    r = client.get(_url(force='1', execute='1'))
    assert r.status_code == 200
    assert r.get_json()['dry_run'] is False
    assert len(calls) == 1
