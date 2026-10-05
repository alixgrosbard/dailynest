"""Detect Google's Gmail renewal notice and record only its deadline.

The scanner never follows links in a message and never sends customer mail.
"""

import base64
import os
import re
from datetime import date, datetime, timedelta, timezone
from email.utils import getaddresses

from gmail_client import GmailClient, _execute_read
from token_manager import TokenManager


SUBJECT = "DailyNest's access to your Google Account data will expire soon"
QUERY = 'from:no-reply@accounts.google.com subject:"DailyNest" newer_than:45d'
EXPIRY = re.compile(r'\bwill expire on\s+([A-Z][a-z]+\s+\d{1,2},\s+\d{4})\b')


def tracking_enabled():
    """Default off until the notice scanner has been checked on a pilot account.

    Sunset: remove after a real Google notice is detected correctly in production.
    """
    return os.environ.get('GMAIL_RENEWAL_TRACKING_ENABLED', '').lower() in ('1', 'true', 'yes', 'on')


def _body_text(payload):
    parts = [payload]
    while parts:
        part = parts.pop()
        if part.get('mimeType') == 'text/plain' and part.get('body', {}).get('data'):
            raw = part['body']['data']
            return base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4)).decode('utf-8', 'replace')
        parts.extend(reversed(part.get('parts') or []))
    return ''


def parse_verified_notice(message, account_email, today=None):
    """Return the expiry date only for an authenticated, account-matched notice."""
    headers = {h['name'].lower(): h['value'] for h in message.get('payload', {}).get('headers', [])}
    sender = getaddresses([headers.get('from', '')])
    recipients = {addr.lower() for _, addr in getaddresses([headers.get('to', '')])}
    auth = headers.get('authentication-results', '').lower()
    if (headers.get('subject') != SUBJECT or len(sender) != 1
            or sender[0][1].lower() != 'no-reply@accounts.google.com'
            or account_email.lower() not in recipients
            or not re.search(r'\bdkim=pass\b[^;]*\bheader\.i=@accounts\.google\.com\b', auth)
            or not re.search(r'\bdmarc=pass\b[^;]*\bheader\.from=accounts\.google\.com\b', auth)):
        return None
    match = EXPIRY.search(_body_text(message.get('payload') or {}))
    if not match:
        return None
    try:
        expiry = datetime.strptime(match.group(1), '%B %d, %Y').date()
    except ValueError:
        return None
    today = today or date.today()
    if not today <= expiry <= today + timedelta(days=60):
        return None
    return expiry.isoformat()


def scan_account(db, user):
    """Inspect only likely Google notices for one connected parent."""
    credentials = TokenManager(db).get_credentials(user['id'])
    if not credentials:
        return 0
    service = GmailClient(credentials=credentials).service
    found = 0
    page = None
    while True:
        kwargs = {'userId': 'me', 'q': QUERY, 'maxResults': 50}
        if page:
            kwargs['pageToken'] = page
        response = _execute_read(service.users().messages().list(**kwargs))
        for ref in response.get('messages', []):
            message = _execute_read(service.users().messages().get(
                userId='me', id=ref['id'], format='full'))
            expiry = parse_verified_notice(message, user['email'])
            if expiry:
                received_ms = int(message.get('internalDate', '0') or '0')
                received = datetime.fromtimestamp(received_ms / 1000, timezone.utc)
                now = datetime.now(timezone.utc)
                if not now - timedelta(days=45) <= received <= now + timedelta(days=1):
                    continue
                if db.upsert_gmail_renewal_notice(
                        user['id'], expiry, message['id'], received.isoformat()):
                    found += 1
        page = response.get('nextPageToken')
        if not page:
            return found


def scan_due_accounts(db, *, limit=100, after_user_id=''):
    """Bounded scan for the scheduler or an operator; returns counts and cursor."""
    result = {'scanned': 0, 'notices': 0, 'errors': 0, 'next_user_id': ''}
    for user in db.list_gmail_renewal_scan_candidates(limit=limit, after_user_id=after_user_id):
        result['next_user_id'] = user['id']
        try:
            result['notices'] += scan_account(db, user)
            result['scanned'] += 1
        except Exception:
            result['errors'] += 1
    return result


_cursor = ''


def scheduled_scan():
    """Scan a small page each hour while the rollout flag is enabled."""
    global _cursor
    if not tracking_enabled():
        return
    from database import Database
    result = scan_due_accounts(Database(), limit=25, after_user_id=_cursor)
    _cursor = result['next_user_id'] if result['scanned'] == 25 else ''
    print(f"[GmailRenewal] scanned={result['scanned']} notices={result['notices']} errors={result['errors']}")
