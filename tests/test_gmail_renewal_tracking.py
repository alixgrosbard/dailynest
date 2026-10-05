"""A Google notice must be authenticated and addressed to this parent."""

import base64
from datetime import date

from gmail_renewal_tracking import SUBJECT, parse_verified_notice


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
