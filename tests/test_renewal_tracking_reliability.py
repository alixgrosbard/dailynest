"""Durable provider receipts and account-bound Google renewal evidence."""

import base64
import hashlib
import hmac
import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

import gmail_renewal_tracking as tracking


def _notice(body, *, subject=tracking.SUBJECT, mime='text/plain', sender=None,
            recipient='parent@example.com', authenticated=True):
    return {'id': 'notice-1', 'internalDate': '1791028800000', 'payload': {
        'mimeType': mime, 'body': {'data': base64.urlsafe_b64encode(body.encode()).decode()},
        'headers': [
            {'name': 'Subject', 'value': subject},
            {'name': 'From', 'value': sender or 'Google <no-reply@accounts.google.com>'},
            {'name': 'To', 'value': recipient},
            {'name': 'Authentication-Results', 'value': (
                'mx.google.com; dkim=pass header.i=@accounts.google.com; '
                'dmarc=pass header.from=accounts.google.com' if authenticated else 'dkim=fail')},
        ]}}


@pytest.mark.parametrize('subject,body,mime', [
    (tracking.SUBJECT, "DailyNest's access to your Google Account data expires on October 30, 2026.", 'text/plain'),
    ("DailyNest’s access to your Google Account data expires soon",
     '<p>DailyNest’s access to your Google Account data expires on <b>October&nbsp;30, 2026</b>.</p>', 'text/html'),
    ("DailyNest's access to your Google Account data will expire soon",
     '<p>Your access will expire on</p><strong>October 30, 2026</strong>', 'text/html'),
])
def test_authenticated_google_notice_accepts_plain_and_html_variants(subject, body, mime):
    message = _notice(body, subject=subject, mime=mime)
    assert tracking.parse_verified_notice(message, 'parent@example.com', date(2026, 10, 5)) == '2026-10-30'


@pytest.mark.parametrize('changes', [
    {'subject': 'DailyNest special offer'},
    {'subject': "AnotherApp's access to your Google Account data expires soon"},
    {'sender': 'Google <no-reply@accounts.google.com.attacker.example>'},
    {'recipient': 'someoneelse@example.com'},
    {'authenticated': False},
])
def test_notice_variants_keep_sender_account_authentication_and_subject_checks(changes):
    message = _notice('<p>Your access expires on <b>October 30, 2026</b></p>',
                      mime='text/html', **changes)
    assert tracking.parse_verified_notice(message, 'parent@example.com', date(2026, 10, 5)) is None


def test_html_date_can_follow_a_plain_text_part_without_a_date():
    plain = _notice('View your Google account notice')['payload']
    html = _notice('<p>Access expires on October <b>30</b>, 2026.</p>', mime='text/html')['payload']
    message = _notice('')
    message['payload'].update(mimeType='multipart/alternative', body={}, parts=[plain, html])
    assert tracking.parse_verified_notice(message, 'parent@example.com', date(2026, 10, 5)) == '2026-10-30'


@pytest.mark.parametrize('html_date,expected', [('October 30, 2026', '2026-10-30'),
                                               ('October 31, 2026', None)])
def test_conflicting_authenticated_expiry_dates_are_unknown(html_date, expected):
    plain = _notice('Access will expire on October 30, 2026.')['payload']
    html = _notice(f'<p>Access expires on <b>{html_date}</b>.</p>', mime='text/html')['payload']
    message = _notice('')
    message['payload'].update(mimeType='multipart/alternative', body={}, parts=[plain, html])
    assert tracking.parse_verified_notice(message, 'parent@example.com', date(2026, 10, 5)) == expected


def test_scanner_includes_spam_and_trash_without_following_notice_links(monkeypatch):
    message = _notice('<p>Access expires on <b>October 30, 2026</b></p>', mime='text/html')
    calls, writes = [], []
    def listing(**kwargs):
        calls.append(kwargs)
        return {'messages': [{'id': message['id']}]}
    messages = SimpleNamespace(list=listing, get=lambda **kw: message)
    service = SimpleNamespace(users=lambda: SimpleNamespace(messages=lambda: messages))
    monkeypatch.setattr(tracking, 'TokenManager', lambda db: SimpleNamespace(get_credentials=lambda uid: object()))
    monkeypatch.setattr(tracking, 'GmailClient', lambda **kw: SimpleNamespace(service=service))
    monkeypatch.setattr(tracking, '_execute_read', lambda req: req)
    db = SimpleNamespace(upsert_gmail_renewal_notice=lambda *a, **kw: writes.append(a) or True)
    found = tracking.scan_account(db, {'id': 'u', 'email': 'parent@example.com'},
                                  now=datetime(2026, 10, 5, 12, tzinfo=timezone.utc))
    assert calls[0].get('includeSpamTrash') is True
    assert found == 1 and len(writes) == 1


def _signed_request(client, payload, event_id='event-1'):
    body = json.dumps(payload).encode()
    timestamp = '1791201600'
    key = b'fake-test-signing-key'
    signature = base64.b64encode(hmac.new(key, event_id.encode() + b'.' + timestamp.encode() + b'.' + body,
                                        hashlib.sha256).digest()).decode()
    return client.post('/webhooks/resend', data=body, content_type='application/json', headers={
        'svix-id': event_id, 'svix-timestamp': timestamp, 'svix-signature': 'v1,' + signature})


def test_webhook_save_failure_is_retried_and_duplicate_open_counts_once(client, temp_db, monkeypatch, capsys):
    import web_server
    monkeypatch.setenv('RESEND_WEBHOOK_SECRET', 'whsec_' + base64.b64encode(b'fake-test-signing-key').decode())
    uid = temp_db.create_user('parent@example.com', 'google-parent')
    temp_db.log_digest(email_count=1, items_extracted=1, content='test', user_id=uid,
                       resend_message_id='provider-1')
    monkeypatch.setattr(web_server, 'Database', lambda: temp_db)
    real_connection = temp_db._connection
    @contextmanager
    def unavailable():
        raise sqlite3.OperationalError('private payload must never be logged')
        yield
    monkeypatch.setattr(temp_db, '_connection', unavailable)
    payload = {'type': 'email.opened', 'created_at': '2026-10-05T12:00:00Z',
               'data': {'email_id': 'provider-1', 'to': ['parent@example.com']}}
    assert _signed_request(client, payload).status_code == 503
    assert 'private payload must never be logged' not in capsys.readouterr().out
    monkeypatch.setattr(temp_db, '_connection', real_connection)
    assert _signed_request(client, payload).status_code == 200
    assert _signed_request(client, payload).status_code == 200
    assert temp_db.get_user_digest_history(uid)[0]['opens_count'] == 1
    with temp_db._connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM email_events').fetchone()[0] == 1


def test_email_event_reports_confirmed_duplicate_and_save_failure(temp_db, monkeypatch, capsys):
    first = temp_db.record_email_event('event-1', 'email.opened')
    duplicate = temp_db.record_email_event('event-1', 'email.opened')
    assert first['saved'] is True and first['inserted'] is True
    assert duplicate['saved'] is True and duplicate['inserted'] is False
    @contextmanager
    def unavailable():
        raise sqlite3.OperationalError('private payload must never be logged')
        yield
    monkeypatch.setattr(temp_db, '_connection', unavailable)
    failed = temp_db.record_email_event('event-2', 'email.opened')
    assert failed['saved'] is False and failed['inserted'] is False
    assert 'private payload must never be logged' not in capsys.readouterr().out


def test_event_insert_failure_does_not_acknowledge_unsaved_event(temp_db):
    with temp_db._connection() as conn:
        conn.execute("CREATE TRIGGER fail_event BEFORE INSERT ON email_events "
                     "BEGIN SELECT RAISE(FAIL, 'temporary failure'); END")
    failed = temp_db.record_email_event('event-1', 'email.opened')
    assert failed['saved'] is False and failed['inserted'] is False
    with temp_db._connection() as conn:
        conn.execute('DROP TRIGGER fail_event')
    assert temp_db.record_email_event('event-1', 'email.opened')['saved'] is True


def test_open_update_failure_rolls_back_receipt_so_retry_can_count_once(temp_db):
    uid = temp_db.create_user('parent@example.com', 'google-parent')
    temp_db.log_digest(email_count=1, items_extracted=1, content='test', user_id=uid,
                       resend_message_id='provider-1')
    with temp_db._connection() as conn:
        conn.execute("CREATE TRIGGER fail_open BEFORE UPDATE OF opens_count ON digest_history "
                     "BEGIN SELECT RAISE(FAIL, 'temporary failure'); END")
    failed = temp_db.record_email_event('event-1', 'email.opened', resend_message_id='provider-1')
    assert failed['inserted'] is False and failed['saved'] is False
    with temp_db._connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM email_events').fetchone()[0] == 0
        conn.execute('DROP TRIGGER fail_open')
    assert temp_db.record_email_event('event-1', 'email.opened', resend_message_id='provider-1')['saved'] is True
    assert temp_db.record_email_event('event-1', 'email.opened', resend_message_id='provider-1')['inserted'] is False
    assert temp_db.get_user_digest_history(uid)[0]['opens_count'] == 1


def test_recovery_open_matches_campaign_and_full_episode_only(temp_db):
    uid = temp_db.create_user('parent@example.com', 'google-parent')
    episode = '2026-10-01T12:00:00+00:00'
    for index, (campaign, key) in enumerate([
        ('gmail_renewal', '2026-10-01'),
        ('gmail_renewal_recovery', '2026-10-01T08:00:00+00:00'),
        ('gmail_renewal_recovery', episode),
    ]):
        temp_db.insert_lifecycle_send(id=f'send-{index}', user_id=uid, campaign=campaign,
            step='recovery_1', episode_id=key, send_status='sent', provider_message_id=f'provider-{index}')
    temp_db.record_email_event('wrong-campaign', 'email.opened', resend_message_id='provider-0')
    temp_db.record_email_event('wrong-episode', 'email.opened', resend_message_id='provider-1')
    temp_db.record_email_event('generic-click', 'email.clicked', resend_message_id='provider-2')
    kwargs = {'campaign': 'gmail_renewal_recovery', 'episode_id': episode}
    assert temp_db.gmail_renewal_engagement(uid, '2026-10-01', **kwargs) == {'opened': False, 'clicked': None}
    temp_db.record_email_event('right-episode', 'email.opened', resend_message_id='provider-2')
    assert temp_db.gmail_renewal_engagement(uid, '2026-10-01', **kwargs) == {'opened': True, 'clicked': None}


def test_recovery_state_requests_exact_episode_without_date_only_click_attribution(monkeypatch):
    import gmail_renewal_outreach as outreach
    import lifecycle
    monkeypatch.setattr(lifecycle, '_non_gmail_waitlist_opt_out', lambda *a: False)
    monkeypatch.setattr(outreach, 'auto_send_enabled', lambda: True)
    calls = []
    def engagement(*args, **kwargs):
        calls.append((args, kwargs))
        return {'opened': True, 'clicked': None}
    db = SimpleNamespace(is_email_suppressed=lambda email: False,
        has_continuing_service_for_outreach=lambda uid: True,
        get_gmail_renewal_outreach=lambda *args: {'link_opened_at': '2026-10-01T08:00:00'},
        gmail_renewal_engagement=engagement, get_lifecycle_send=lambda *args: None,
        get_latest_reconnect_send=lambda uid: None)
    episode = '2026-10-01T12:00:00+00:00'
    user = {'id': 'u', 'email': 'parent@example.com', 'timezone': 'America/New_York',
        'reauth_required_at': episode, 'is_active': 1, 'onboarding_complete': 1, 'google_id': 'google-u'}
    state = outreach._recovery_state(db, user, date(2026, 10, 5),
                                     datetime(2026, 10, 5, 12, tzinfo=timezone.utc))
    assert calls == [(('u', '2026-10-01'), {'campaign': outreach.RECOVERY_CAMPAIGN, 'episode_id': episode})]
    assert state['opened'] is True and state['clicked'] is None


def test_invalid_webhook_signature_never_persists(client, temp_db, monkeypatch):
    import web_server
    monkeypatch.setenv('RESEND_WEBHOOK_SECRET', 'whsec_' + base64.b64encode(b'fake-test-signing-key').decode())
    monkeypatch.setattr(web_server, 'Database', lambda: temp_db)
    response = client.post('/webhooks/resend', json={'type': 'email.opened'}, headers={
        'svix-id': 'bad', 'svix-timestamp': '1791201600', 'svix-signature': 'v1,bad'})
    assert response.status_code == 400
    with temp_db._connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM email_events').fetchone()[0] == 0
