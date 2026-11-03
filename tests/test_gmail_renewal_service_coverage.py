"""Protect actual current readers without reviving historical accounts."""
from datetime import datetime, timedelta, timezone

import pytest

from database import Database


def _reader(tmp_path, *, event=True, recipient='reader@example.com'):
    db = Database(str(tmp_path / 'reader.db'))
    uid = db.create_user('reader@example.com', 'google-reader')
    delivered = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    with db._connection() as conn:
        conn.execute("UPDATE users SET onboarding_complete=1,trial_ends_at='2026-05-01' WHERE id=?", (uid,))
        cur = conn.execute('INSERT INTO digest_history(user_id,sent_at,resend_message_id) VALUES(?,?,?)',
                           (uid, delivered, 'ordinary-receipt'))
        if event:
            conn.execute('INSERT INTO email_events(event_type,resend_message_id,user_id,recipient_email,digest_history_id,occurred_at) VALUES(?,?,?,?,?,?)',
                         ('email.delivered', 'ordinary-receipt', uid, recipient, cur.lastrowid, delivered))
    return db, uid


def test_expired_trial_actual_reader_remains_covered_while_ordinary_service_continues(tmp_path, monkeypatch):
    import entitlement
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)
    db, uid = _reader(tmp_path)
    assert entitlement.should_skip_send(db, uid) is False
    assert db.has_continuing_service_for_outreach(uid) is True
    # A newly disconnected reader needs recovery using the same service policy.
    with db._connection() as conn:
        conn.execute("UPDATE users SET reauth_required_at='2026-10-30T11:00:00Z' WHERE id=?", (uid,))
    assert db.has_continuing_service_for_outreach(uid) is True


def test_marketing_opt_out_does_not_make_a_reader_a_non_reader(tmp_path, monkeypatch):
    # Alix 2026-11-01: the access warning is a service notice; a family who
    # unsubscribed from marketing mail still loses their briefing on the deadline.
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)
    db, uid = _reader(tmp_path)
    with db._connection() as conn:
        conn.execute("UPDATE users SET email_unsubscribed_at='2026-10-01' WHERE id=?", (uid,))
    assert db.has_continuing_service_for_outreach(uid) is True


def test_a_family_we_mailed_a_briefing_to_this_fortnight_is_served(tmp_path, monkeypatch):
    # Eleven families getting a letter every morning read as "service is not
    # active" on 2026-10-31 because their trial row had lapsed. The letters we
    # actually sent are the proof, and no provider webhook is required.
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)
    db, uid = _reader(tmp_path, event=False)
    assert db.has_continuing_service_for_outreach(uid) is False
    assert db.has_recent_ordinary_briefing(uid) is True
    with db._connection() as conn:
        conn.execute("UPDATE digest_history SET digest_state='preview' WHERE user_id=?", (uid,))
    assert db.has_recent_ordinary_briefing(uid) is False
    with db._connection() as conn:
        conn.execute("UPDATE digest_history SET digest_state='today_populated', sent_at=? WHERE user_id=?",
                     ((datetime.now(timezone.utc) - timedelta(days=20)).isoformat(), uid))
    assert db.has_recent_ordinary_briefing(uid) is False
    assert db.has_recent_ordinary_briefing(uid, days=30) is True


@pytest.mark.parametrize('change', ['inactive', 'not_onboarded', 'non_google', 'suppressed', 'stopped', 'stale', 'future', 'enforcement'])
def test_actual_reader_fallback_does_not_revive_excluded_accounts(tmp_path, monkeypatch, change):
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)
    db, uid = _reader(tmp_path)
    sql = {'inactive': 'is_active=0', 'not_onboarded': 'onboarding_complete=0',
           'non_google': "google_id='pending:reader'", 'opted_out': "email_unsubscribed_at='2026-10-01'",
           'stopped': "digests_stopped_at='2026-10-01'"}
    with db._connection() as conn:
        if change in sql:
            conn.execute(f'UPDATE users SET {sql[change]} WHERE id=?', (uid,))
        elif change == 'suppressed':
            conn.execute("INSERT INTO email_suppressions(email,source) VALUES('reader@example.com','test')")
        elif change in ('stale', 'future'):
            stamp = datetime.now(timezone.utc) + timedelta(days=1 if change == 'future' else -31)
            conn.execute('UPDATE digest_history SET sent_at=? WHERE user_id=?', (stamp.isoformat(), uid))
    if change == 'enforcement':
        monkeypatch.setenv('ENTITLEMENT_ENFORCEMENT_ENABLED', '1')
    assert db.has_continuing_service_for_outreach(uid) is False


@pytest.mark.parametrize('event,recipient', [(False, 'reader@example.com'), (True, 'other@example.com')])
def test_provider_acceptance_or_other_recipient_is_not_delivered_service(tmp_path, monkeypatch, event, recipient):
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)
    db, uid = _reader(tmp_path, event=event, recipient=recipient)
    assert db.has_continuing_service_for_outreach(uid) is False


def test_tracker_uses_the_same_actual_reader_policy(tmp_path, monkeypatch):
    from gmail_renewal_customer_tracker import load_customer_tracker_source
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)
    db, uid = _reader(tmp_path)
    user = next(u for u in load_customer_tracker_source(db)['users'] if u['id'] == uid)
    assert user['billing_entitled'] is False
    assert user['service_eligible'] is True
    assert user['service_basis'] == 'recent_delivered_briefing'


@pytest.mark.parametrize('field,value', [('user_id', 'other-account'), ('digest_history_id', 99999)])
def test_conflicting_provider_binding_does_not_expand_service(tmp_path, monkeypatch, field, value):
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)
    db, uid = _reader(tmp_path)
    with db._connection() as conn:
        conn.execute(f'UPDATE email_events SET {field}=?', (value,))
    assert db.has_continuing_service_for_outreach(uid) is False


def test_delivery_evidence_database_failure_propagates_instead_of_admitting_reader(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)
    db, uid = _reader(tmp_path)
    with db._connection() as conn:
        conn.execute('DROP TABLE email_events')
    with pytest.raises(sqlite3.OperationalError):
        db.has_continuing_service_for_outreach(uid)


def test_shared_reader_query_supports_postgres_binding_and_preserves_strict_errors(monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from outreach_service import read_current_reader_service
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)
    user = dict(id='synthetic', email='reader@example.com', google_id='google-reader',
                is_active=1, onboarding_complete=1)
    seen = []
    class Cursor:
        def execute(self, sql, args):
            seen.append((sql, args))
        def fetchall(self):
            stamp = datetime.now(timezone.utc).isoformat()
            return [(False, stamp, 'legacy', stamp)]
    @contextmanager
    def connection():
        yield SimpleNamespace(cursor=Cursor)
    assert read_current_reader_service(SimpleNamespace(dsn='test-only', _connection=connection), user)
    assert seen[0][0].count('%s') == 2 and '?' not in seen[0][0]
    assert seen[0][1] == ('reader@example.com', 'synthetic')


def test_tracker_labels_unmeasured_current_service_as_review_needed(tmp_path, monkeypatch):
    from gmail_renewal_customer_tracker import load_customer_tracker_source
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)
    db, uid = _reader(tmp_path, event=False)
    user = next(u for u in load_customer_tracker_source(db)['users'] if u['id'] == uid)
    assert user['service_eligible'] is False
    assert user['service_basis'] == 'no_current_service_evidence'


@pytest.mark.parametrize('problem', ['shadow', 'future_event', 'malformed_event', 'missing_event'])
def test_nonordinary_or_unusable_delivery_time_is_not_current_service(tmp_path, monkeypatch, problem):
    from gmail_renewal_customer_tracker import load_customer_tracker_source
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)
    db, uid = _reader(tmp_path)
    with db._connection() as conn:
        if problem == 'shadow':
            conn.execute("UPDATE digest_history SET digest_state='shadow'")
        else:
            stamp = ((datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
                     if problem == 'future_event' else None if problem == 'missing_event' else 'not-a-time')
            conn.execute('UPDATE email_events SET occurred_at=?', (stamp,))
    assert db.has_continuing_service_for_outreach(uid) is False
    user = next(u for u in load_customer_tracker_source(db)['users'] if u['id'] == uid)
    assert user['service_eligible'] is False


@pytest.mark.parametrize('problem', ['shadow', 'future_history', 'malformed_history', 'future_event', 'malformed_event'])
def test_newer_invalid_evidence_does_not_hide_older_valid_current_delivery(tmp_path, monkeypatch, problem):
    from gmail_renewal_customer_tracker import load_customer_tracker_source
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)
    db, uid = _reader(tmp_path)
    now = datetime.now(timezone.utc)
    with db._connection() as conn:
        sent = (now - timedelta(hours=1)).isoformat()
        if problem == 'future_history':
            sent = (now + timedelta(days=1)).isoformat()
        elif problem == 'malformed_history':
            sent = 'not-a-time'
        event_at = (now + timedelta(days=1)).isoformat() if problem == 'future_event' else (
            'not-a-time' if problem == 'malformed_event' else (now - timedelta(minutes=59)).isoformat())
        cur = conn.execute('INSERT INTO digest_history(user_id,sent_at,resend_message_id,digest_state) VALUES(?,?,?,?)',
                           (uid, sent, 'invalid-newer', 'shadow' if problem == 'shadow' else 'legacy'))
        conn.execute('INSERT INTO email_events(event_type,resend_message_id,user_id,recipient_email,digest_history_id,occurred_at) VALUES(?,?,?,?,?,?)',
                     ('email.delivered', 'invalid-newer', uid, 'reader@example.com', cur.lastrowid, event_at))
    assert db.has_continuing_service_for_outreach(uid) is True
    assert next(u for u in load_customer_tracker_source(db)['users'] if u['id'] == uid)['service_eligible'] is True


@pytest.mark.parametrize('state', [None, 'legacy', 'today_populated', 'today_empty_with_tomorrow',
    'today_empty_no_tomorrow', 'tomorrow_populated', 'tomorrow_populated_with_later_tonight', 'tomorrow_empty'])
def test_known_ordinary_and_legacy_states_preserve_confirmed_current_readers(state):
    from outreach_service import confirmed_ordinary_delivery
    now = datetime.now(timezone.utc)
    assert confirmed_ordinary_delivery({'digest_state': state,
        'sent_at': (now - timedelta(hours=2)).isoformat(),
        'delivered_at': (now - timedelta(hours=1)).isoformat()}, now=now)


def test_paid_historical_delivery_remains_visible_beyond_current_reader_window(tmp_path, monkeypatch):
    from gmail_renewal_customer_tracker import load_customer_tracker_source, build_customer_tracker
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)
    db, uid = _reader(tmp_path)
    past = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
    with db._connection() as conn:
        conn.execute("UPDATE users SET stripe_subscription_id='sub_synthetic' WHERE id=?", (uid,))
        conn.execute('UPDATE digest_history SET sent_at=?', (past,))
        conn.execute('UPDATE email_events SET occurred_at=?', (past,))
    source = load_customer_tracker_source(db)
    assert source['deliveries'][0]['sent_at'] == past
    row = next(r for r in build_customer_tracker(source)['rows'] if r['user_id'] == uid)
    assert row['last_briefing_delivery']['sent_at'] == past
    assert row['last_briefing_delivery']['evidence'] == 'email.delivered'
    assert db.has_continuing_service_for_outreach(uid)
