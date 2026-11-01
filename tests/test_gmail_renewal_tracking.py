"""A Google notice must be authenticated and addressed to this parent."""

import base64
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from gmail_renewal_tracking import (
    SUBJECT, build_renewal_roster, parse_verified_notice, six_month_date,
)


def _notice(*, recipient='parent@example.com', auth=True, body=None):
    body = body or 'DailyNest’s access to your Gmail will expire on October 31, 2026.'
    headers = [
        {'name': 'Subject', 'value': SUBJECT},
        {'name': 'From', 'value': 'Google <no-reply@accounts.google.com>'},
        {'name': 'To', 'value': recipient},
        {'name': 'Authentication-Results', 'value': (
            'mx.google.com; dkim=pass header.i=@accounts.google.com; '
            'dmarc=pass header.from=accounts.google.com' if auth else 'dkim=fail')},
    ]
    encoded = base64.urlsafe_b64encode(body.encode()).decode().rstrip('=')
    return {'payload': {'headers': headers, 'mimeType': 'text/plain',
                        'body': {'data': encoded}}}


def test_verified_notice_extracts_expiry():
    assert parse_verified_notice(_notice(), 'parent@example.com',
                                 date(2026, 10, 5)) == '2026-10-31'


def test_spoof_or_wrong_account_does_not_create_tracking():
    assert parse_verified_notice(_notice(auth=False), 'parent@example.com',
                                 date(2026, 10, 5)) is None
    assert parse_verified_notice(_notice(), 'other@example.com',
                                 date(2026, 10, 5)) is None


def test_implausible_deadline_is_ignored():
    assert parse_verified_notice(_notice(), 'parent@example.com',
                                 date(2026, 8, 1)) is None


def test_six_month_projection_clamps_end_of_month():
    assert six_month_date('2026-08-31 09:00:00') == date(2027, 2, 28)


def test_roster_uses_signup_until_google_notice_corrects_deadline():
    class DB:
        def list_gmail_renewal_scan_candidates(self, *, limit, after_user_id):
            if after_user_id:
                return []
            return [
                {'id': 'a', 'email': 'a@example.com', 'created_at': '2026-04-30'},
                {'id': 'b', 'email': 'b@example.com', 'created_at': '2026-05-01'},
                {'id': 'c', 'email': 'c@example.com', 'created_at': '2026-07-01'},
            ]

        def list_gmail_renewal_cycles(self):
            return [{'user_id': 'b', 'expiry_date': '2026-10-31',
                     'consent_completed_at': None}]

    rows = build_renewal_roster(DB(), today=date(2026, 10, 5))
    assert [(r['user_id'], r['deadline'], r['deadline_source']) for r in rows] == [
        ('a', '2026-10-30', 'signup_estimate'),
        ('b', '2026-10-31', 'google_notice'),
    ]
    assert all(r['outreach_window_open'] for r in rows)


def test_verified_google_plain_text_accepts_emphasized_expiry_date():
    # Google's original text/plain version surrounds the date with stars.
    body = "DailyNest's access to your Google Account data will expire on *October 30, 2026*.\r\n"
    notice = _notice(body=body)
    assert parse_verified_notice(notice, 'parent@example.com', date(2026, 10, 5)) == '2026-10-30'
    assert parse_verified_notice(notice, 'other@example.com', date(2026, 10, 5)) is None
    assert parse_verified_notice(_notice(body=body, auth=False), 'parent@example.com',
                                 date(2026, 10, 5)) is None


@pytest.mark.parametrize('date_header,accepted', [
    ('Sat, 3 Oct 2026 08:44:00 -0400', True),
    ('Sat, 1 Aug 2026 08:44:00 -0400', False),
    ('Fri, 23 Oct 2026 08:44:00 -0400', False),
    ('invalid', False), ('', False),
])
def test_negative_internal_date_uses_only_recent_date_header(date_header, accepted):
    from gmail_renewal_tracking import _notice_received_at
    message = _notice()
    message['internalDate'] = '-1000'
    message['payload']['headers'].append({'name': 'Date', 'value': date_header})
    received = _notice_received_at(message, datetime(2026, 10, 20, 12, tzinfo=timezone.utc))
    assert bool(received) is accepted
    if accepted:
        assert received == datetime(2026, 10, 3, 12, 44, tzinfo=timezone.utc)


@pytest.mark.parametrize('authenticated,recipient,accepted', [
    (True, 'parent@example.com', True),
    (False, 'parent@example.com', False),
    (True, 'other@example.com', False),
])
def test_scan_fallback_keeps_notice_authentication_account_and_injected_clock(
        monkeypatch, authenticated, recipient, accepted):
    import gmail_renewal_tracking as tracking
    message = _notice(auth=authenticated, recipient=recipient,
                      body="Google Account data will expire on *October 30, 2026*.\r")
    message['id'] = 'notice1'
    message['internalDate'] = '-1000'
    message['payload']['headers'].append({'name': 'Date', 'value': 'Sat, 3 Oct 2026 08:44:00 -0400'})
    messages = SimpleNamespace(list=lambda **kw: {'messages': [{'id': 'notice1'}]},
                               get=lambda **kw: message)
    service = SimpleNamespace(users=lambda: SimpleNamespace(messages=lambda: messages))
    monkeypatch.setattr(tracking, 'TokenManager', lambda db: SimpleNamespace(get_credentials=lambda uid: object()))
    monkeypatch.setattr(tracking, 'GmailClient', lambda **kw: SimpleNamespace(service=service))
    monkeypatch.setattr(tracking, '_execute_read', lambda request: request)
    writes = []
    db = SimpleNamespace(upsert_gmail_renewal_notice=lambda *args, **kw: writes.append((args, kw)) or True)
    assert tracking.scan_account(db, {'id': 'u', 'email': 'parent@example.com'},
                                 now=datetime(2026, 10, 20, 12, tzinfo=timezone.utc)) == int(accepted)
    assert bool(writes) is accepted
    if accepted:
        assert writes[0][0] == ('u', '2026-10-30', 'notice1', '2026-10-03T12:44:00+00:00')
        assert writes[0][1] == {'detected_at': '2026-10-20T12:00:00+00:00'}


@pytest.mark.parametrize('date_header,authenticated,recipient,accepted', [
    ('Wed, 3 Oct 2612 08:44:00 -0400', True, 'parent@example.com', True),
    ('Wed, 3 Oct 2612 08:44:00 -0400', False, 'parent@example.com', False),
    ('Wed, 3 Oct 2612 08:44:00 -0400', True, 'other@example.com', False),
    ('Sat, 1 Aug 2026 08:44:00 -0400', True, 'parent@example.com', False),
    ('Fri, 23 Oct 2026 08:44:00 -0400', True, 'parent@example.com', False),
])
def test_scan_bad_date_sentinels_record_unknown_only_after_strict_verification(
        monkeypatch, date_header, authenticated, recipient, accepted):
    import gmail_renewal_tracking as tracking
    message = _notice(auth=authenticated, recipient=recipient,
                      body="Google Account data will expire on *October 30, 2026*.\r")
    message.update(id='notice1', internalDate='-1000')
    message['payload']['headers'].append({'name': 'Date', 'value': date_header})
    queries = []
    def list_messages(**kwargs):
        queries.append(kwargs['q'])
        return {'messages': [{'id': 'notice1'}]}
    messages = SimpleNamespace(list=list_messages, get=lambda **kw: message)
    service = SimpleNamespace(users=lambda: SimpleNamespace(messages=lambda: messages))
    monkeypatch.setattr(tracking, 'TokenManager', lambda db: SimpleNamespace(get_credentials=lambda uid: object()))
    monkeypatch.setattr(tracking, 'GmailClient', lambda **kw: SimpleNamespace(service=service))
    monkeypatch.setattr(tracking, '_execute_read', lambda request: request)
    writes = []
    db = SimpleNamespace(upsert_gmail_renewal_notice=lambda *args, **kw:
                         writes.append((args, kw)) or True)
    assert tracking.scan_account(db, {'id': 'u', 'email': 'parent@example.com'},
                                 now=datetime(2026, 10, 20, 12, tzinfo=timezone.utc)) == int(accepted)
    assert queries == ['from:no-reply@accounts.google.com subject:"DailyNest" newer_than:45d']
    assert bool(writes) is accepted
    if accepted:
        assert writes[0][0] == ('u', '2026-10-30', 'notice1', '')
        assert writes[0][1] == {'detected_at': '2026-10-20T12:00:00+00:00'}


def test_hourly_scan_cursor_advances_past_a_page_with_one_error(monkeypatch):
    """One erroring inbox used to restart the walk from the top every hour,
    so accounts late in id order were never reached (found 2026-11-01)."""
    import gmail_renewal_tracking as tracking

    monkeypatch.setenv('GMAIL_RENEWAL_TRACKING_ENABLED', '1')
    monkeypatch.setattr(tracking, '_cursor', '')
    monkeypatch.setattr('database.Database', lambda: object())
    pages = iter([
        {'scanned': 24, 'notices': 3, 'errors': 1, 'next_user_id': 'user-025'},
        {'scanned': 10, 'notices': 1, 'errors': 0, 'next_user_id': 'user-035'},
    ])
    seen = []

    def fake_scan(db, *, limit, after_user_id):
        seen.append(after_user_id)
        return next(pages)

    monkeypatch.setattr(tracking, 'scan_due_accounts', fake_scan)
    tracking.scheduled_scan()
    assert tracking._cursor == 'user-025'       # a full page, one errored
    tracking.scheduled_scan()
    assert seen == ['', 'user-025']
    assert tracking._cursor == ''               # a short page wraps around
