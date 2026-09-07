"""Softer signup (founder 2026-09-02).

One switch, SIGNUP_V2, default OFF, read at call time. When on:

  - the public kid form needs only a first name (school and grade stay on
    the page, optional; nickname and camp stay collapsed);
  - the Connect Gmail page swaps its static example for the animated
    inbox-to-briefing card and three trust tiles;
  - the schedule screen is folded into the plan screen ("Last step"):
    the send time is a shown default with a Change control, the timezone is
    read from the phone, and new signups are SPREAD across 6:30 / 7:00 /
    7:30 instead of every account landing on 07:00 (the 7am pile: 26 of 64
    families on the same cron minute, see send_window.SEND_CENSUS_UTC);
  - after payment (or the no-card finish) the parent lands on /welcome,
    a dashboard walkthrough plus the texting opt-in, before the dashboard;
  - the homepage phone animates from an inbox to the real digest mock.

`?signup_v2=1` on any signup page turns it on for that browser session
(founder preview while the fleet switch is off). OFF is byte-identical.

Rollback = unset. SUNSET: retire (delete the flag and the old schedule
screen) once ON two clean weeks with the pre-account funnel step counts
showing no drop at the kid form or the Gmail page.
"""
import hashlib
import os

FLAG = 'SIGNUP_V2'
PREVIEW_KEY = 'signup_v2_preview'

# The spread. Three morning slots, deterministic per user so a reload never
# moves the default under her.
TIME_SPREAD = ('06:30', '07:00', '07:30')

TZ_LABELS = {
    'America/New_York': 'Eastern',
    'America/Chicago': 'Central',
    'America/Denver': 'Mountain',
    'America/Phoenix': 'Arizona',
    'America/Los_Angeles': 'Pacific',
    'America/Anchorage': 'Alaska',
    'Pacific/Honolulu': 'Hawaii',
}


def enabled() -> bool:
    return str(os.environ.get(FLAG, '')).strip().lower() in (
        '1', 'true', 'yes', 'on')


def preview_requested(args) -> bool:
    try:
        return str(args.get('signup_v2') or '').strip().lower() in (
            '1', 'true', 'yes', 'on')
    except Exception:
        return False


def active(request=None, session=None) -> bool:
    """Fleet switch, or a per-session preview. Fail-closed to the switch."""
    if enabled():
        return True
    try:
        if request is not None and preview_requested(request.args):
            if session is not None:
                session[PREVIEW_KEY] = True
            return True
        if session is not None and session.get(PREVIEW_KEY):
            return True
    except Exception:
        pass
    return False


def default_digest_time(seed) -> str:
    """One of TIME_SPREAD, stable for a given user id."""
    try:
        h = hashlib.sha256(str(seed or '').encode('utf-8')).hexdigest()
        return TIME_SPREAD[int(h, 16) % len(TIME_SPREAD)]
    except Exception:
        return '07:00'


def time_label(hhmm: str) -> str:
    """'06:30' -> '6:30 AM'. Falls back to the raw value."""
    try:
        h, m = str(hhmm).split(':')
        h = int(h)
        suffix = 'AM' if h < 12 else 'PM'
        h12 = h % 12 or 12
        return f'{h12}:{int(m):02d} {suffix}'
    except Exception:
        return str(hhmm)


def tz_label(tz: str) -> str:
    return TZ_LABELS.get(tz or '', (tz or 'Eastern').split('/')[-1].replace('_', ' '))
