"""Founder guinea pig: add Google Calendar in one extra tap.

Connect Gmail is unchanged. This is a SECOND Google ask, only for
addresses in GUINEA_PIG_ALLOWLIST (Alix). After she says the Google
screen is okay, we can put Calendar on the new-customer screen.

Google Cloud (not in this repo) before the tap works in production:
enable Calendar API on the OAuth project, and add calendar.events to
the consent screen. Until Google verifies that scope, she may see
"Google hasn't verified this app." That screen is the test.

SUNSET: delete this module (or widen the allowlist) once she picks
new-signup vs keep-optional. Kill switch: CALENDAR_CONNECT_ENABLED=0.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

CALENDAR_EVENTS_SCOPE = 'https://www.googleapis.com/auth/calendar.events'

# Existing customers who may see the extra Google screen. New signups
# do not get Calendar on Connect Gmail until she says so.
GUINEA_PIG_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
})

CONNECT_PATH = '/calendar/connect'
CONNECT_URL = 'https://dailynest.io/calendar/connect'
TEST_EVENT_TITLE = 'DailyNest test - you can delete this'


def _offish(name):
    return (os.environ.get(name) or '').strip().lower() in (
        '0', 'false', 'no', 'off')


def calendar_connect_enabled(email=None):
    """Allowlisted addresses only. Unset kill switch = on for them."""
    if _offish('CALENDAR_CONNECT_ENABLED'):
        return False
    email = (email or '').strip().lower()
    return email in GUINEA_PIG_ALLOWLIST


def calendar_connect_scopes(base_scopes):
    """Gmail + profile we already have, plus Calendar write.

    Always request the union. A Calendar-only token would wipe Gmail
    if we saved it as the refresh token.
    """
    out = list(base_scopes)
    if CALENDAR_EVENTS_SCOPE not in out:
        out.append(CALENDAR_EVENTS_SCOPE)
    return out


def parse_granted_scopes(raw):
    if not raw:
        return []
    if isinstance(raw, (list, tuple)):
        return [str(s).strip() for s in raw if str(s).strip()]
    text = str(raw).strip()
    if text.startswith('['):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [str(s).strip() for s in parsed if str(s).strip()]
        except Exception:
            pass
    return [s for s in text.replace(',', ' ').split() if s]


def has_calendar_grant(scopes):
    """True if Google already let us write events."""
    for s in parse_granted_scopes(scopes):
        low = s.lower()
        if low.endswith('/auth/calendar.events') or low.endswith('/auth/calendar'):
            return True
        if 'calendar.app.created' in low:
            return True
    return False


def grant_includes_gmail(scopes):
    return any(
        'gmail.readonly' in (s or '').lower()
        for s in parse_granted_scopes(scopes)
    )


def should_persist_calendar_tokens(granted):
    """Only save a Calendar hop if Gmail read is still on the grant.

    A Calendar-only access token would overwrite the stored Gmail
    token and the next digest could not read mail until it expired.
    """
    return has_calendar_grant(granted) and grant_includes_gmail(granted)


def google_account_matches_login(google_email, account_email):
    """Both addresses must be present and the same. Missing is a no.

    The Calendar hop is already logged in. If Google does not name
    the account (she unchecked email on the consent screen), we
    cannot tell this grant belongs to her DailyNest login.
    """
    google = (google_email or '').strip().lower()
    account = (account_email or '').strip().lower()
    return bool(google and account and google == account)


def place_guinea_pig_event(credentials, timezone='America/New_York'):
    """Drop one all-day test event on primary, tomorrow, so she can
    find it, drag it, and delete it. Returns the Google event dict.
    """
    from calendar_client import CalendarClient

    tz_name = (timezone or 'America/New_York').strip() or 'America/New_York'
    try:
        import pytz
        now = datetime.now(pytz.timezone(tz_name))
    except Exception:
        now = datetime.now()
    tomorrow = (now + timedelta(days=1)).strftime('%Y-%m-%d')
    client = CalendarClient(credentials, calendar_id='primary', timezone=tz_name)
    return client.add_event(
        title=TEST_EVENT_TITLE,
        start_time=tomorrow,
        all_day=True,
        description='A test from DailyNest. Delete this whenever you want.',
    )


def build_guinea_pig_email(first_name='Alix', connect_url=CONNECT_URL):
    """The letter she asked for. One tap. Google Calendar, not Gmail."""
    from drip_emails import (
        _branded_shell, _brand_headline, _cta_button, _para, _signoff_alix,
    )

    safe = (first_name or 'there').strip() or 'there'
    headline = _brand_headline(
        'Add your school calendar to Google Calendar. '
        '<em style="font-style:italic;font-weight:400;color:#4A7AE5;">One tap.</em>'
    )
    content = (
        headline
        + _para(f'Hi {safe},')
        + _para(
            'This is a test, just for you. Tap below. Google will ask if '
            'DailyNest can put events on your calendar. Say yes. We will '
            'drop one test day you can delete.'
        )
        + _para(
            'You might see a screen that says Google has not verified this '
            'yet. That is the thing we are testing. Look at it. Then tell '
            'me if a parent would tap through.'
        )
        + _cta_button(connect_url, 'Add to Google Calendar')
        + _signoff_alix()
    )
    html_body = _branded_shell(content)
    text_body = (
        f"Hi {safe},\n\n"
        "Add your school calendar to Google Calendar. One tap.\n\n"
        "This is a test, just for you. Open this link. Google will ask if "
        "DailyNest can put events on your calendar. Say yes. We will drop "
        "one test day you can delete.\n\n"
        "You might see a screen that says Google has not verified this yet. "
        "That is the thing we are testing. Look at it. Then tell me if a "
        f"parent would tap through.\n\n"
        f"{connect_url}\n\n"
        "Alix\n"
    )
    return {
        'subject': 'Add your school calendar to Google Calendar in one tap',
        'html_body': html_body,
        'text_body': text_body,
    }


def first_name_from_user(user, fallback='Alix'):
    bits = ((user or {}).get('display_name') or '').strip().split()
    return bits[0] if bits else fallback


def send_guinea_pig_email(to_email, first_name='Alix', connect_url=CONNECT_URL,
                          sender=None, skip_idempotency=False):
    """Send the guinea-pig letter. Refuses addresses outside the allowlist."""
    email = (to_email or '').strip().lower()
    if not calendar_connect_enabled(email):
        raise ValueError(f'calendar connect is not on for {email}')
    built = build_guinea_pig_email(first_name=first_name, connect_url=connect_url)
    send = sender
    if send is None:
        from email_service import send_customer_email
        send = send_customer_email
    kwargs = dict(
        to=email,
        subject=built['subject'],
        html_body=built['html_body'],
        text_body=built['text_body'],
        from_name='Alix at DailyNest',
        extra_headers={
            'List-Unsubscribe': '<https://dailynest.io/unsubscribe>',
            'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
        },
    )
    if not skip_idempotency:
        kwargs['idempotency_key'] = (
            f'calendar-connect-guinea-pig/{email}/'
            f'{datetime.now(timezone.utc).strftime("%Y-%m-%d")}'
        )
    return send(**kwargs)
