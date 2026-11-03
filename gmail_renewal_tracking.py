"""Detect Google's Gmail renewal notice and record only its deadline.

The scanner never follows links in a message and never sends customer mail.
"""

import base64
import calendar
import os
import re
from datetime import date, datetime, timedelta, timezone
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser

from gmail_client import GmailClient, _execute_read
from token_manager import TokenManager


SUBJECT = "DailyNest's access to your Google Account data will expire soon"
QUERY = 'from:no-reply@accounts.google.com subject:"DailyNest" newer_than:45d'
NOTICE_SUBJECT = re.compile(r"DailyNest's access to your Google Account data (?:will expire|expires) soon", re.I)
EXPIRY = re.compile(r'\b(?:will expire|expires) on\s+\*?([A-Z][a-z]+\s+\d{1,2},\s+\d{4})\b\*?', re.I)


def tracking_enabled():
    """Default off until the notice scanner has been checked on a pilot account.

    Sunset: remove after a real Google notice is detected correctly in production.
    """
    return os.environ.get('GMAIL_RENEWAL_TRACKING_ENABLED', '').lower() in ('1', 'true', 'yes', 'on')


def six_month_date(created_at):
    """First expected check-in from the day Gmail was connected at signup."""
    started = date.fromisoformat(str(created_at)[:10])
    month_index = started.year * 12 + started.month - 1 + 6
    year, month_index = divmod(month_index, 12)
    month = month_index + 1
    return date(year, month, min(started.day, calendar.monthrange(year, month)[1]))


def grant_tracking_rows(db):
    """Show Google's reported next deadline after a verified grant response."""
    results = []
    reader = getattr(db, "list_gmail_grant_metadata", None)
    for row in reader() if callable(reader) else []:
        completed = row['gmail_consent_completed_at']
        seconds = row['gmail_grant_expires_in_seconds']
        estimated = None
        if row['gmail_grant_status'] == 'reported' and completed and seconds:
            try:
                started = datetime.fromisoformat(str(completed).replace('Z', '+00:00'))
                if started.tzinfo is None:
                    started = started.replace(tzinfo=timezone.utc)
                estimated = (started + timedelta(seconds=int(seconds))).isoformat()
            except (ValueError, TypeError, OverflowError):
                estimated = None
        results.append({
            'user_id': row['user_id'], 'email': row['email'],
            'consent_completed_at': str(completed) if completed else None,
            'google_lifetime_status': row['gmail_grant_status'],
            'estimated_next_deadline': estimated,
        })
    return results


def build_renewal_roster(db, *, today=None):
    """Read-only outreach list, using signup as estimate and Google as truth.

    This is for private review. A projected date alone does not authorize a
    customer send; Google can have a different date after prior renewal.
    """
    today = today or date.today()
    cycles_by_user = {}
    for cycle in db.list_gmail_renewal_cycles():
        cycles_by_user.setdefault(str(cycle['user_id']), []).append(cycle)
    roster = []
    cursor = ''
    while True:
        users = db.list_gmail_renewal_scan_candidates(limit=500, after_user_id=cursor)
        for user in users:
            cursor = user['id']
            if not user.get('created_at'):
                continue
            projected = six_month_date(user['created_at'])
            cycles = cycles_by_user.get(str(user['id']), [])
            upcoming = [c for c in cycles if
                        today <= date.fromisoformat(str(c['expiry_date'])) <= today + timedelta(days=45)]
            cycle = min(upcoming, key=lambda c: str(c['expiry_date'])) if upcoming else None
            if cycle:
                deadline = date.fromisoformat(str(cycle['expiry_date']))
            else:
                deadline = projected
            if not today <= deadline <= today + timedelta(days=45):
                continue
            if cycle and cycle.get('consent_completed_at'):
                continue
            roster.append({
                'user_id': user['id'], 'email': user['email'],
                'signup_date': str(user['created_at'])[:10],
                'projected_deadline': projected.isoformat(),
                'deadline': deadline.isoformat(),
                'deadline_source': 'google_notice' if cycle else 'signup_estimate',
                'outreach_window_open': today >= deadline - timedelta(days=30),
                'consent_completed_in_dailynest': bool(cycle and cycle.get('consent_completed_at')),
            })
        if len(users) < 500:
            break
    return sorted(roster, key=lambda row: (row['deadline'], row['user_id']))


class _NoticeHTMLText(HTMLParser):
    """Read visible notice text without loading links, images, or scripts."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag in ('script', 'style'):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.text.append(data)


def _body_text(payload):
    parts = [payload]
    plain, html = [], []
    while parts:
        part = parts.pop()
        mime = part.get('mimeType')
        if mime in ('text/plain', 'text/html') and part.get('body', {}).get('data'):
            raw = part['body']['data']
            text = base64.urlsafe_b64decode(raw + '=' * (-len(raw) % 4)).decode('utf-8', 'replace')
            if mime == 'text/html':
                parser = _NoticeHTMLText()
                parser.feed(text)
                html.append(' '.join(parser.text))
            elif text.strip():
                plain.append(text)
        parts.extend(reversed(part.get('parts') or []))
    text = re.sub(r'\s+', ' ', '\n'.join(plain + html))
    return re.sub(r'\s+,', ',', text)


def parse_verified_notice(message, account_email, today=None):
    """Return the expiry date only for an authenticated, account-matched notice."""
    headers = {h['name'].lower(): h['value'] for h in message.get('payload', {}).get('headers', [])}
    sender = getaddresses([headers.get('from', '')])
    recipients = {addr.lower() for _, addr in getaddresses([headers.get('to', '')])}
    auth = headers.get('authentication-results', '').lower()
    subject = ' '.join(headers.get('subject', '').replace('’', "'").split())
    if (not NOTICE_SUBJECT.fullmatch(subject) or len(sender) != 1
            or sender[0][1].lower() != 'no-reply@accounts.google.com'
            or account_email.lower() not in recipients
            or not re.search(r'\bdkim=pass\b[^;]*\bheader\.i=@accounts\.google\.com\b', auth)
            or not re.search(r'\bdmarc=pass\b[^;]*\bheader\.from=accounts\.google\.com\b', auth)):
        return None
    matches = EXPIRY.findall(_body_text(message.get('payload') or {}))
    if not matches:
        return None
    try:
        expiries = {datetime.strptime(value, '%B %d, %Y').date() for value in matches}
    except ValueError:
        return None
    if len(expiries) != 1:
        return None
    expiry = expiries.pop()
    today = today or date.today()
    if not today <= expiry <= today + timedelta(days=60):
        return None
    return expiry.isoformat()



def _notice_received_at(message, now):
    """Return a recent timestamp, None for stale, or '' for unusable metadata.

    Only the exact recent Gmail query and an authenticated account-matched
    notice may use the unknown-date result. Never invent a received date.
    """
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    earliest, latest = now - timedelta(days=45), now + timedelta(days=1)
    plausible_outside_window = False
    try:
        received = datetime.fromtimestamp(int(message.get('internalDate')) / 1000, timezone.utc)
        if earliest <= received <= latest:
            return received
        plausible_outside_window = 2004 <= received.year <= now.year + 1
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    headers = {h['name'].lower(): h['value'] for h in message.get('payload', {}).get('headers', [])}
    try:
        received = parsedate_to_datetime(headers.get('date', ''))
        if received.tzinfo is None:
            received = received.replace(tzinfo=timezone.utc)
        received = received.astimezone(timezone.utc)
        if earliest <= received <= latest:
            return received
        plausible_outside_window |= 2004 <= received.year <= now.year + 1
    except (ValueError, TypeError, OverflowError):
        pass
    return None if plausible_outside_window else ''


def scan_account(db, user, *, now=None):
    """Inspect only likely Google notices for one connected parent."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    credentials = TokenManager(db).get_credentials(user['id'])
    if not credentials:
        return 0
    service = GmailClient(credentials=credentials).service
    found = 0
    page = None
    while True:
        kwargs = {'userId': 'me', 'q': QUERY, 'maxResults': 50, 'includeSpamTrash': True}
        if page:
            kwargs['pageToken'] = page
        response = _execute_read(service.users().messages().list(**kwargs))
        for ref in response.get('messages', []):
            message = _execute_read(service.users().messages().get(
                userId='me', id=ref['id'], format='full'))
            expiry = parse_verified_notice(message, user['email'], now.date())
            if expiry:
                received = _notice_received_at(message, now)
                if received is None:
                    continue
                if db.upsert_gmail_renewal_notice(
                        user['id'], expiry, message['id'],
                        received.isoformat() if received else '',
                        detected_at=now.isoformat()):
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
    # A full page (scanned plus errored) moves the cursor on; only a short
    # page wraps to the start. Counting scanned alone restarted the walk
    # whenever one inbox errored, so accounts late in id order could go
    # unscanned for days (found 2026-11-01).
    full_page = (result['scanned'] + result['errors']) >= 25
    _cursor = result['next_user_id'] if full_page else ''
    print(f"[GmailRenewal] scanned={result['scanned']} notices={result['notices']} errors={result['errors']}")
