"""A Google notice must be authenticated and addressed to this parent."""

import base64
from datetime import date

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
