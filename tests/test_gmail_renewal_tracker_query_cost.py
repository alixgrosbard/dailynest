"""Keep private coverage reads tied to relevant receipts without dropping evidence."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import sqlite3
from types import SimpleNamespace

import pytest

import gmail_renewal_customer_tracker as tracker


pytestmark = pytest.mark.sqlite_only('SQLite VM instruction counts, existing index plans, and SQLite lastrowid binding fixtures')


BASELINE_EVENTS = """SELECT e.resend_message_id, e.user_id, e.recipient_email,
    e.event_type, e.occurred_at FROM email_events e
    WHERE EXISTS (SELECT 1 FROM lifecycle_sends s
      WHERE s.provider_message_id=e.resend_message_id
        AND s.campaign IN ('gmail_renewal','gmail_renewal_recovery','gmail_renewal_personal_help','reconnect'))"""
BASELINE_DELIVERIES = """SELECT h.user_id,h.sent_at,h.resend_message_id,
    h.digest_state,e.occurred_at AS delivered_at
    FROM digest_history h JOIN users owner ON owner.id=h.user_id
    JOIN email_events e ON e.resend_message_id=h.resend_message_id
    WHERE h.resend_message_id IS NOT NULL AND e.event_type='email.delivered'
      AND (e.user_id IS NULL OR e.user_id=h.user_id)
      AND (LOWER(TRIM(e.recipient_email))=LOWER(TRIM(owner.email))
        OR (NULLIF(TRIM(e.recipient_email),'') IS NULL AND e.user_id=h.user_id))
      AND (e.digest_history_id IS NULL OR CAST(e.digest_history_id AS TEXT)=CAST(h.id AS TEXT))"""


@pytest.fixture
def actual_queries(monkeypatch):
    """Capture the statements the real loader uses, without duplicating the fix."""
    statements = []
    conn = sqlite3.connect(':memory:')
    @contextmanager
    def connection():
        yield conn
    with monkeypatch.context() as local:
        local.setattr(tracker, '_read', lambda conn, sql: statements.append(sql) or [])
        tracker.load_customer_tracker_source(SimpleNamespace(_connection=connection))
    conn.close()
    assert len(statements) == 8
    return {'events': statements[5], 'deliveries': statements[6]}


def _cost_database():
    conn = sqlite3.connect(':memory:')
    # These indexes already exist in the application schema. No new index is proposed.
    conn.executescript("""
        CREATE TABLE users(id TEXT PRIMARY KEY,email TEXT);
        CREATE TABLE lifecycle_sends(provider_message_id TEXT,campaign TEXT);
        CREATE TABLE digest_history(id INTEGER PRIMARY KEY,user_id TEXT,sent_at TEXT,
                                    resend_message_id TEXT,digest_state TEXT);
        CREATE INDEX idx_digest_history_resend ON digest_history(resend_message_id);
        CREATE TABLE email_events(resend_message_id TEXT,user_id TEXT,recipient_email TEXT,
                                  event_type TEXT,occurred_at TEXT,digest_history_id TEXT);
        CREATE INDEX idx_email_events_message ON email_events(resend_message_id);
        CREATE INDEX idx_email_events_user ON email_events(user_id,event_type,occurred_at);
        CREATE INDEX idx_email_events_recipient ON email_events(recipient_email,event_type,occurred_at);
        INSERT INTO users VALUES('reader','reader@example.com');
        INSERT INTO lifecycle_sends VALUES('access-receipt','gmail_renewal');
        INSERT INTO digest_history VALUES(1,'reader','2020-01-01','ordinary-receipt','legacy');
        INSERT INTO email_events VALUES('access-receipt','reader','reader@example.com','email.opened','2020-01-01',NULL);
        INSERT INTO email_events VALUES('ordinary-receipt','reader','reader@example.com','email.delivered','2020-01-01','1');
    """)
    return conn


def _vm_work(conn, sql):
    steps = 0
    def instruction():
        nonlocal steps
        steps += 1
        return 0
    conn.set_progress_handler(instruction, 1)
    try:
        rows = conn.execute(sql).fetchall()
    finally:
        conn.set_progress_handler(None, 0)
    return steps, rows


@pytest.mark.parametrize('query', ['events', 'deliveries'])
def test_unrelated_events_do_not_multiply_tracker_query_work(actual_queries, query):
    conn = _cost_database()
    try:
        small_work, expected = _vm_work(conn, actual_queries[query])
        conn.executemany('INSERT INTO lifecycle_sends VALUES(?,?)',
                         [(f'unrelated-send-{i}', 'ordinary_customer_mail') for i in range(1000)])
        conn.executemany('INSERT INTO email_events VALUES(?,NULL,NULL,?,?,NULL)',
                         [(f'unrelated-event-{i}', 'email.delivered', '2020-01-01') for i in range(4000)])
        large_work, actual = _vm_work(conn, actual_queries[query])
        assert actual == expected
        # A single pass through lifecycle IDs is allowed. A scan through all
        # provider events, or a lifecycle scan per event, exceeds this budget.
        assert large_work <= small_work + 12000, (query, small_work, large_work)
    finally:
        conn.close()


def _canonical(source):
    return {key: sorted(json.dumps(row, sort_keys=True) for row in value)
            if isinstance(value, list) else value for key, value in source.items()}


def test_receipt_query_rewrite_preserves_complete_source_and_binding_edges(temp_db, monkeypatch, actual_queries):
    uid = temp_db.create_user('reader@example.com', 'google-reader')
    other = temp_db.create_user('other@example.com', 'google-other')
    stopped = temp_db.create_user('stopped@example.com', 'google-stopped')
    with temp_db._connection() as conn:
        conn.execute('UPDATE users SET onboarding_complete=1')
        conn.execute("UPDATE users SET digests_stopped_at='2020-01-01' WHERE id=?", (stopped,))
    for number, (owner, campaign, provider) in enumerate([
            (uid, 'gmail_renewal', 'duplicate-id'), (other, 'reconnect', 'duplicate-id'),
            (uid, 'gmail_renewal_recovery', None), (uid, 'gmail_renewal_personal_help', 'help-id'),
            (uid, 'ordinary_customer_mail', 'excluded-id')]):
        temp_db.insert_lifecycle_send(id=f'receipt-{number}', user_id=owner, campaign=campaign,
            step=f'step-{number}', episode_id=f'episode-{number}', send_status='sent',
            provider_message_id=provider, created_at='2020-01-01T12:00:00Z')
    with temp_db._connection() as conn:
        history = []
        for owner, at, provider, state in [
                (uid, '2020-01-01T12:00:00Z', 'shared-digest', None),
                (other, '2020-02-01T12:00:00Z', 'shared-digest', 'legacy'),
                (stopped, '2020-03-01T12:00:00Z', 'stopped-digest', 'legacy'),
                (uid, '2020-04-01T12:00:00Z', 'shadow-digest', 'shadow'),
                (uid, '2999-01-01T12:00:00Z', 'future-digest', 'legacy'),
                (uid, 'malformed', 'malformed-digest', 'legacy'),
                (uid, '2020-05-01T12:00:00Z', None, 'legacy')]:
            cursor = conn.execute('INSERT INTO digest_history(user_id,sent_at,resend_message_id,digest_state) VALUES(?,?,?,?)',
                                  (owner, at, provider, state))
            history.append(cursor.lastrowid)
        events = [
            ('duplicate-id', uid, 'reader@example.com', 'email.opened', '2020-01-01', None),
            ('duplicate-id', other, 'other@example.com', 'email.clicked', '2020-01-02', None),
            ('duplicate-id', None, None, 'email.delivered', '2020-01-03', None),
            ('help-id', uid, 'wrong@example.com', 'email.delivered', '2020-01-04', None),
            ('excluded-id', uid, 'reader@example.com', 'email.delivered', '2020-01-01', None),
            (None, None, None, 'email.delivered', '2020-01-01', None),
            ('shared-digest', uid, ' READER@example.com ', 'email.delivered', '2020-01-01T12:01:00Z', str(history[0])),
            ('shared-digest', uid, None, 'email.delivered', '2020-01-01T12:02:00Z', None),
            ('shared-digest', None, 'other@example.com', 'email.delivered', '2020-02-01T12:01:00Z', str(history[1])),
            ('shared-digest', uid, 'wrong@example.com', 'email.delivered', '2020-01-01T12:03:00Z', None),
            ('shared-digest', other, 'reader@example.com', 'email.delivered', '2020-01-01T12:04:00Z', None),
            ('shared-digest', uid, 'reader@example.com', 'email.delivered', '2020-01-01T12:05:00Z', '999999'),
            ('shared-digest', None, None, 'email.delivered', '2020-01-01T12:06:00Z', None),
            ('stopped-digest', stopped, None, 'email.delivered', '2020-03-01T12:01:00Z', None),
            ('shadow-digest', uid, None, 'email.delivered', '2020-04-01T12:01:00Z', None),
            ('future-digest', uid, None, 'email.delivered', '2999-01-01T12:01:00Z', None),
            ('malformed-digest', uid, None, 'email.delivered', '2020-05-01T12:01:00Z', None),
        ]
        conn.executemany('INSERT INTO email_events(resend_message_id,user_id,recipient_email,event_type,occurred_at,digest_history_id) VALUES(?,?,?,?,?,?)', events)
    current = tracker.load_customer_tracker_source(temp_db)
    original_read = tracker._read
    replacements = {actual_queries['events']: BASELINE_EVENTS, actual_queries['deliveries']: BASELINE_DELIVERIES}
    with monkeypatch.context() as local:
        local.setattr(tracker, '_read', lambda conn, sql: original_read(conn, replacements.get(sql, sql)))
        baseline = tracker.load_customer_tracker_source(temp_db)
    assert _canonical(current) == _canonical(baseline)
    assert len(current['users']) == 3 and len(current['sends']) == 4
    assert len(current['events']) == 4  # Duplicate receipt IDs do not multiply events; NULL stays unmatched.
    deliveries = {row['user_id']: row for row in current['deliveries']}
    assert set(deliveries) == {uid, other, stopped}
    assert deliveries[uid]['resend_message_id'] == 'shared-digest'
    assert deliveries[other]['delivered_at'] == '2020-02-01T12:01:00Z'
    assert deliveries[stopped]['resend_message_id'] == 'stopped-digest'
    at = datetime(2026, 10, 31, 14, tzinfo=timezone.utc)
    assert tracker.build_customer_tracker(current, now=at) == tracker.build_customer_tracker(baseline, now=at)
