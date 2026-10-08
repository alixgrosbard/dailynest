from datetime import datetime

from alembic.config import Config
from alembic.script import ScriptDirectory

import auth
from database import Database
from gmail_renewal_tracking import grant_tracking_rows


def test_google_grant_lifetime_parsing_is_explicit():
    assert auth._gmail_grant_metadata({'refresh_token_expires_in': 1800}) == (1800, 'reported')
    assert auth._gmail_grant_metadata({}) == (None, 'not_reported')
    assert auth._gmail_grant_metadata({'refresh_token_expires_in': '1800'}) == (
        None, 'invalid_duration')
    assert auth._gmail_grant_metadata({'refresh_token_expires_in': 0}) == (
        None, 'invalid_duration')


def test_grant_metadata_requires_matching_google_account(tmp_path):
    db = Database(str(tmp_path / 'grant.sqlite'))
    uid = db.create_user('parent@example.com', 'google-1')
    db.upsert_user_tokens(uid, 'encrypted-access', 'encrypted-refresh')
    consent_at = datetime(2026, 10, 7, 12, 0)

    assert not db.record_gmail_grant_metadata(
        uid, 'google-2', 1800, 'reported', consent_at)
    row = db.get_user_tokens(uid)
    assert row['gmail_grant_status'] is None

    assert db.record_gmail_grant_metadata(
        uid, 'google-1', None, 'not_reported', consent_at)
    row = db.get_user_tokens(uid)
    assert row['gmail_grant_expires_in_seconds'] is None
    assert row['gmail_grant_status'] == 'not_reported'
    assert str(row['gmail_consent_completed_at']) == str(consent_at)
    assert row['refresh_token'] == 'encrypted-refresh'

    tracking = grant_tracking_rows(db)
    assert tracking == [{
        'user_id': uid,
        'email': 'parent@example.com',
        'consent_completed_at': '2026-10-07 12:00:00',
        'google_lifetime_status': 'not_reported',
        'estimated_next_deadline': None,
    }]

    assert db.record_gmail_grant_metadata(
        uid, 'google-1', 1800, 'reported', consent_at)
    assert grant_tracking_rows(db)[0]['estimated_next_deadline'] == (
        '2026-10-07T12:30:00+00:00')


def test_legacy_required_refresh_token_table_migrates_safely(tmp_path):
    path = tmp_path / 'legacy.sqlite'
    db = Database(str(path))
    uid = db.create_user('p@example.com', 'g1')
    db.upsert_user_tokens(uid, 'a', 'r')
    with db._connection() as conn:
        conn.execute('ALTER TABLE user_tokens RENAME TO tokens_new')
        conn.execute("""CREATE TABLE user_tokens (
            user_id TEXT PRIMARY KEY REFERENCES users(id), access_token TEXT NOT NULL,
            refresh_token TEXT NOT NULL, token_expiry TIMESTAMP, scopes TEXT,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""INSERT INTO user_tokens
            (user_id, access_token, refresh_token, token_expiry, scopes, updated_at)
            SELECT user_id, access_token, 'r', token_expiry, scopes, updated_at
              FROM tokens_new WHERE user_id = ?""", (uid,))
        conn.execute('DROP TABLE tokens_new')
    db._init_db()
    row = db.get_user_tokens(uid)
    assert row['refresh_token'] == 'r'
    assert row['gmail_grant_status'] is None


def test_postgres_migration_chain_includes_grant_metadata():
    config = Config('alembic.ini')
    script = ScriptDirectory.from_config(config)
    assert script.get_heads() == ['0063']
    assert script.get_revision('0063').down_revision == '0062'
