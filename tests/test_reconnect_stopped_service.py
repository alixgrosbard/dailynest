"""A stopped ordinary service must not restart automatic legacy reconnect mail."""
from contextlib import contextmanager
from datetime import datetime, timezone
import sqlite3
from types import SimpleNamespace

import pytest

import drip_scheduler
import email_service
import founder_notify
import lifecycle
import main


NOW = datetime(2026, 10, 31, 14, 8, tzinfo=timezone.utc)
ROUTES = ('direct_full', 'direct_partial', 'money_processor', 'pipeline_money',
          'pipeline_legacy', 'hourly_legacy')


@pytest.fixture
def send_recorder(monkeypatch):
    monkeypatch.setenv('GMAIL_RENEWAL_AUTO_SEND_ENABLED', '1')
    monkeypatch.setenv('REAUTH_RESCUE_ENABLED', '1')
    monkeypatch.delenv('REAUTH_RESCUE_ACCOUNTS', raising=False)
    monkeypatch.setenv('CRM_EMAILS_PAUSED', '1')
    calls = []
    def send(**kwargs):
        calls.append(kwargs)
        return {'id': 'synthetic-provider'}
    monkeypatch.setattr(lifecycle, '_resend_send', send)
    monkeypatch.setattr(email_service, 'send_reauth_reconnect_email',
                        lambda to, name='': send(to=to, name=name))
    monkeypatch.setattr(founder_notify, 'queue_recovery_alert', lambda *args, **kwargs: 'queued')
    return calls, send


def _paused(db, *, stopped, google='google-synthetic'):
    uid = db.create_user('synthetic@example.com', google, 'Synthetic Reader')
    with db._connection() as conn:
        conn.execute("UPDATE users SET is_active=1,onboarding_complete=1,timezone='America/New_York',trial_ends_at='2020-01-01',digests_stopped_at=? WHERE id=?",
                     (stopped, uid))
    db.mark_reauth_required(uid)
    return db.get_user(uid)


def _run(route, db, user, monkeypatch, sender):
    money = route not in ('pipeline_legacy', 'hourly_legacy')
    monkeypatch.setenv('CRM_MONEY_PROTECTION_ENABLED', '1' if money else '0')
    if route == 'direct_full':
        return lifecycle.send_reconnect_for_user(db, user, now=NOW, sender=sender)
    if route == 'direct_partial':
        partial = {key: value for key, value in user.items() if key != 'digests_stopped_at'}
        return lifecycle.send_reconnect_for_user(db, partial, now=NOW, sender=sender)
    if route == 'money_processor':
        return lifecycle.process_money_protection(db, now=NOW, sender=sender)
    if route in ('pipeline_money', 'pipeline_legacy'):
        return main._maybe_send_reauth_email(db, user['id'], now=NOW)
    return drip_scheduler.process_reauth_rescue(db, now_utc=NOW)


@pytest.mark.parametrize('route', ROUTES)
def test_stopped_active_gmail_account_gets_no_automatic_reconnect(temp_db, monkeypatch, send_recorder, route):
    calls, sender = send_recorder
    user = _paused(temp_db, stopped='2026-08-24T14:36:00Z')
    _run(route, temp_db, user, monkeypatch, sender)
    assert calls == []
    assert temp_db.get_user(user['id'])['reauth_email_sent_at'] is None
    with temp_db._connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lifecycle_sends WHERE user_id=? AND campaign='reconnect'", (user['id'],)).fetchone()[0] == 0


@pytest.mark.parametrize('route', ['direct_full', 'direct_partial', 'money_processor', 'hourly_legacy'])
def test_stale_candidate_cannot_mail_after_service_was_stopped(temp_db, monkeypatch, send_recorder, route):
    calls, sender = send_recorder
    stale = _paused(temp_db, stopped=None)
    with temp_db._connection() as conn:
        conn.execute("UPDATE users SET digests_stopped_at='2026-10-31T13:00:00Z' WHERE id=?", (stale['id'],))
    # Simulate a candidate captured before the later stop, bypassing SQL filtering.
    monkeypatch.setattr(temp_db, 'get_reauth_paused_users', lambda: [stale])
    monkeypatch.setattr(temp_db, 'get_reauth_email_eligible_users', lambda: [stale])
    _run(route, temp_db, stale, monkeypatch, sender)
    assert calls == []
    with temp_db._connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lifecycle_sends WHERE user_id=? AND campaign='reconnect'", (stale['id'],)).fetchone()[0] == 0


@pytest.mark.parametrize('route', ['direct_full', 'hourly_legacy'])
@pytest.mark.parametrize('failure', ['missing', 'read_error'])
def test_unverified_fresh_account_cannot_authorize_reconnect(temp_db, monkeypatch, send_recorder, route, failure):
    calls, sender = send_recorder
    stale = _paused(temp_db, stopped=None)
    monkeypatch.setattr(temp_db, 'get_reauth_email_eligible_users', lambda: [stale])
    def current_user(uid):
        if failure == 'read_error':
            raise RuntimeError('synthetic account read failed')
        return None
    monkeypatch.setattr(temp_db, 'get_user', current_user)
    _run(route, temp_db, stale, monkeypatch, sender)
    assert calls == []


@pytest.mark.parametrize('route', ROUTES)
@pytest.mark.parametrize('stopped', [None, ''])
@pytest.mark.parametrize('google', ['google-synthetic', 'pending:synthetic@example.com'])
def test_unstopped_legacy_gmail_and_pending_setup_still_send_in_existing_window(
        temp_db, monkeypatch, send_recorder, route, stopped, google):
    calls, sender = send_recorder
    user = _paused(temp_db, stopped=stopped, google=google)
    _run(route, temp_db, user, monkeypatch, sender)
    assert len(calls) == 1
    assert calls[0]['to'] == user['email']


@pytest.mark.sqlite_only('Execute each adapter candidate SQL against a controlled SQLite row fixture')
@pytest.mark.parametrize('adapter', ['sqlite', 'postgres'])
@pytest.mark.parametrize('method', ['get_reauth_email_eligible_users', 'get_reauth_paused_users'])
def test_both_adapter_candidate_queries_exclude_stopped_and_carry_stop_state(adapter, method):
    from database import Database
    from database_pg import PostgresDatabase
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.execute('''CREATE TABLE users(id TEXT,email TEXT,display_name TEXT,timezone TEXT,
        google_id TEXT,household_id TEXT,is_active INTEGER,reconnect_episode_id TEXT,
        reauth_required_at TEXT,reauth_email_sent_at TEXT,digests_stopped_at TEXT)''')
    conn.executemany("INSERT INTO users VALUES(?,?,?,'America/New_York','google-test',NULL,1,'episode','2026-10-31',NULL,?)", [
        ('null-stop', 'null@example.com', 'Null', None),
        ('empty-stop', 'empty@example.com', 'Empty', ''),
        ('stopped', 'stopped@example.com', 'Stopped', '2026-08-24'),
    ])
    @contextmanager
    def connection():
        yield conn
    db = SimpleNamespace(_connection=connection, _dict_cursor=lambda current: current.cursor())
    implementation = Database if adapter == 'sqlite' else PostgresDatabase
    try:
        rows = getattr(implementation, method)(db)
        assert {row['id'] for row in rows} == {'null-stop', 'empty-stop'}
        assert all('digests_stopped_at' in row for row in rows)
    finally:
        conn.close()
