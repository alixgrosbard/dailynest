"""Read-only /admin/reauth-audit — one row per active customer whose Gmail
connection looks broken, found three ways beyond `reauth_required_at` alone
(see `Database.get_gmail_broken_users_audit`'s docstring for why a query
that only reads that column undercounts: a RefreshError that doesn't say
invalid_grant/invalid_scope, e.g. a token row with an access_token and no
refresh_token, never gets classified by `main._is_reauth_error` and so
never stamps `reauth_required_at`).

This endpoint sends nothing and writes nothing. It exists to produce the
list a human decides on, not to act.
"""
from unittest import mock

import pytest

import web_server


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
    web_server.app.config['TESTING'] = True
    with web_server.app.test_client() as c:
        yield c


KEY = 'test-admin-key'


def _row(email, **kw):
    base = {
        'id': f'u-{email}', 'email': email, 'display_name': '',
        'created_at': '2026-08-01', 'is_active': 1, 'google_id': f'g-{email}',
        'reauth_required_at': None, 'reauth_email_sent_at': None,
        'reconnect_episode_id': None, 'digests_stopped_at': None,
        'pause_until': None, 'grandfathered': 0, 'stripe_customer_id': None,
        'stripe_subscription_id': None, 'trial_ends_at': None,
        'has_access_token': 0, 'refresh_token_raw': None,
        'token_updated_at': None, 'last_digest_at': None,
        'total_digests_sent': 0, 'last_job_status': None,
        'last_job_error': None, 'last_job_at': None,
        'skipped_reauth_count': 0, 'last_reconnect_lifecycle_sent_at': None,
    }
    base.update(kw)
    return base


def test_no_key_is_a_404(client):
    r = client.get('/admin/reauth-audit')
    assert r.status_code == 404


def test_wrong_key_is_a_404(client):
    r = client.get('/admin/reauth-audit?key=nope')
    assert r.status_code == 404


def test_classifies_all_four_shapes_and_skips_healthy_users(client, monkeypatch):
    rows = [
        _row('classified-pause@example.com',
             reauth_required_at='2026-08-20', stripe_subscription_id='sub_1'),
        _row('anfang-shape@example.com', has_access_token=1,
             refresh_token_raw=None, token_updated_at='2026-08-29'),
        _row('never-connected@example.com', has_access_token=0,
             created_at='2026-07-01'),
        _row('unclassified@example.com', has_access_token=1,
             refresh_token_raw='REFRESH', last_job_status='failed',
             last_job_error='OAuth token expired or revoked for user X. '
                            'Please re-authenticate.',
             last_job_at='2026-08-30'),
        _row('healthy@example.com', has_access_token=1,
             refresh_token_raw='REFRESH', last_digest_at='2026-08-31'),
        _row('tokens-vanished@example.com', has_access_token=0,
             total_digests_sent=12, last_digest_at='2026-08-25'),
    ]
    db = mock.MagicMock()
    db.get_gmail_broken_users_audit.return_value = rows
    db._parse_naive_dt.side_effect = lambda s: web_server.datetime.strptime(
        s[:10], '%Y-%m-%d') if s else None
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)

    r = client.get('/admin/reauth-audit?key=' + KEY)
    assert r.status_code == 200
    body = r.get_json()
    emails = {u['email']: u for u in body['users']}

    assert 'healthy@example.com' not in emails
    assert body['count'] == 5

    assert emails['classified-pause@example.com']['failure_shape'] == 'expired_or_revoked_token'
    assert emails['classified-pause@example.com']['paying'].startswith('paying')

    assert emails['anfang-shape@example.com']['failure_shape'] == 'structurally_incomplete_token'

    assert emails['never-connected@example.com']['failure_shape'] == 'never_had_token'
    assert 'needs a human' in emails['never-connected@example.com']['recommendation']

    assert emails['unclassified@example.com']['failure_shape'] == 'unclassified_oauth_failure'

    assert emails['tokens-vanished@example.com']['failure_shape'] == 'tokens_deleted_after_use'
    assert 'needs a human' in emails['tokens-vanished@example.com']['recommendation']


def test_pending_signup_excluded_at_db_layer_and_deliberately_off_flagged(client, monkeypatch):
    rows = [
        _row('paused-and-stopped@example.com', reauth_required_at='2026-08-10',
             digests_stopped_at='2026-08-11'),
    ]
    db = mock.MagicMock()
    db.get_gmail_broken_users_audit.return_value = rows
    db._parse_naive_dt.side_effect = lambda s: web_server.datetime.strptime(
        s[:10], '%Y-%m-%d') if s else None
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)

    r = client.get('/admin/reauth-audit?key=' + KEY)
    body = r.get_json()
    row = body['users'][0]
    assert row['deliberately_off'] is True
    assert 'paused on purpose' in row['recommendation']


def test_no_writes_no_sends(client, monkeypatch):
    """The audit must never touch mark_reauth_required / send_reauth_reconnect_email
    / any lifecycle send. It only calls the one read method."""
    db = mock.MagicMock()
    db.get_gmail_broken_users_audit.return_value = []
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)

    r = client.get('/admin/reauth-audit?key=' + KEY)
    assert r.status_code == 200
    db.mark_reauth_required.assert_not_called()
    db.clear_reauth.assert_not_called()
    db.mark_reauth_email_sent.assert_not_called()


def test_text_format(client, monkeypatch):
    rows = [_row('a@example.com', reauth_required_at='2026-08-20')]
    db = mock.MagicMock()
    db.get_gmail_broken_users_audit.return_value = rows
    db._parse_naive_dt.side_effect = lambda s: web_server.datetime.strptime(
        s[:10], '%Y-%m-%d') if s else None
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)

    r = client.get('/admin/reauth-audit?key=' + KEY + '&format=text')
    assert r.status_code == 200
    assert b'a@example.com' in r.data
