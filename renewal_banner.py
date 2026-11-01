"""The Google six-month check-in, said inside the briefing itself.

Alix, 2026-11-01, taking the project over from Codex: 30 families got the
separate warning emails and 6 renewed through the button. The one email a
parent opens every day is the briefing, and it said nothing. So from
LEAD_DAYS before a family's deadline every one-brain letter opens with one
short block: what Google is asking, the date, and the family's own one-tap
button. The last URGENT_DAYS turn it red and count the days. The co-parent's
copy carries the same block, because a co-parent can nudge.

Two things this module never does. It never writes a date it does not
have: an exact date comes only from Google's own notice or from the
lifetime Google reported after a real consent; a signup or consent estimate
is printed as "around". And it never guesses that a family renewed: the one
thing it may record is the plain fact that the deadline has passed and this
very letter was built from a successful Gmail read, which is what a renewal
through Google's own email looks like from here (`observed_working`). The
outreach code reads that mark and stops the reminders.

Deterministic, no model call, fail-open to no block. Kill switch
RENEWAL_BANNER (unset = ON, '0' = off, byte-identical letter).
"""

import html as _html
import os
from datetime import date, datetime, timedelta, timezone

FLAG = 'RENEWAL_BANNER'
MARKER = '<!--dn-renewal-->'
LEAD_DAYS = 21
URGENT_DAYS = 5
# A deadline is "passed" only a full day after Google's date, so a
# timezone's worth of slack cannot read a still-live grant as renewed.
OBSERVED_GRACE_DAYS = 1
ESTIMATED_SOURCES = ('signup_estimate', 'consent_estimate')
BUTTON = 'Reauthorize Gmail'


def enabled():
    value = (os.environ.get(FLAG) or '').strip().lower()
    return value not in ('0', 'false', 'no', 'off')


def observed_key(user_id, expiry):
    return f'gmail_renewal:observed_working:{user_id}:{expiry}'


def observed_working(db, user_id, expiry):
    """True when a letter was built from a working inbox after the deadline."""
    try:
        reader = getattr(db, 'get_app_state', None)
        return bool(callable(reader) and reader(observed_key(user_id, str(expiry))))
    except Exception:
        return False


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _completed(db, user_id, expiry):
    iso = expiry.isoformat()
    for reader in ('get_gmail_renewal_cycle', 'get_gmail_renewal_outreach'):
        fn = getattr(db, reader, None)
        if not callable(fn):
            continue
        try:
            row = fn(user_id, iso)
        except Exception:
            row = None
        if row and row.get('consent_completed_at'):
            return True
    return False


def deadline_for(db, user, today):
    """(date, source) through the outreach code's own rule, or (None, None)."""
    import gmail_renewal_outreach as outreach
    from gmail_renewal_tracking import grant_tracking_rows
    cycles = [c for c in (db.list_gmail_renewal_cycles() or [])
              if str(c.get('user_id')) == str(user.get('id'))]
    grants = [g for g in (grant_tracking_rows(db) or [])
              if str(g.get('user_id')) == str(user.get('id'))]
    return outreach._deadline_for(user, cycles, today, grants)


def _day_phrase(expiry, today, estimated):
    """Alix 2026-11-01: simple and to the point, and never claim a date we
    only guessed. An exact day comes only from Google's own email to the
    family (or the lifetime Google reported at a real consent)."""
    pretty = expiry.strftime('%A, %b %-d')
    days = (expiry - today).days
    if estimated:
        return ("Google asks for this from time to time. We can't see your "
                "exact date, so please do it now.")
    if days <= 0:
        return f"Google cuts off DailyNest's access to your school emails today ({pretty})."
    if days == 1:
        return f"Google cuts off DailyNest's access to your school emails tomorrow ({pretty})."
    if days <= URGENT_DAYS:
        return (f"Google cuts off DailyNest's access to your school emails in "
                f"{days} days ({pretty}).")
    return f"Google will cut off DailyNest's access to your school emails on {pretty}."


def evaluate(db, user, today, *, base_url='https://dailynest.io',
             allow_write=False):
    """The block for one letter, or None.

    ``allow_write`` is True only on a live build that just read the inbox:
    that is the one moment a passed deadline proves the family renewed.
    A preview, a parked re-render or a strict shadow never records it.
    """
    if not enabled() or not db or not user or not user.get('id'):
        return None
    user_id = str(user['id'])
    try:
        if user.get('reauth_required_at'):
            return None          # a lapsed inbox is the never-silent letter's job
        today = _as_date(today) or datetime.now(timezone.utc).date()
        expiry, source = deadline_for(db, user, today)
        if not expiry:
            return None
        iso = expiry.isoformat()
        if _completed(db, user_id, expiry) or observed_working(db, user_id, iso):
            return None
        if today > expiry + timedelta(days=OBSERVED_GRACE_DAYS):
            if allow_write:
                try:
                    db.set_app_state(observed_key(user_id, iso),
                                     datetime.now(timezone.utc).isoformat())
                    print(f'[renewal-banner] {user.get("email") or user_id}: '
                          f'deadline {iso} passed and the inbox still reads; '
                          f'marked renewed (observed), reminders stop')
                except Exception as exc:        # noqa: BLE001
                    print(f'[renewal-banner] observed mark failed (non-fatal): {exc}')
            return None
        if (expiry - today).days > LEAD_DAYS:
            return None
        from email_service import gmail_renewal_link
        url = gmail_renewal_link(user_id, expiry_date=iso, base_url=base_url)
        estimated = source in ESTIMATED_SOURCES
        days = (expiry - today).days
        return {
            'expiry': iso,
            'source': source,
            'estimated': estimated,
            'urgent': (not estimated) and days <= URGENT_DAYS,
            'days': days,
            'lead': 'You need to reauthorize Gmail access.',
            'body': _day_phrase(expiry, today, estimated),
            'button': BUTTON,
            'url': url,
            'account': user.get('email') or '',
            'allset': "Already done it? You're all set.",
        }
    except Exception as exc:                    # noqa: BLE001
        print(f'[renewal-banner] skipped (non-fatal): {exc}')
        return None


_CARD = ('font-family:Nunito,Arial,sans-serif;font-size:15px;line-height:1.5;'
         'color:#1A1A1F;background:{bg};border:1px solid {line};'
         'border-radius:12px;padding:14px 16px;margin:18px 0 0 0;')
_BTN = ('display:inline-block;background:{bg};color:#ffffff;padding:11px 20px;'
        'border-radius:999px;text-decoration:none;font-weight:700;'
        'font-size:15px;margin:10px 0 2px 0;')


def render_html(banner):
    if not banner:
        return ''
    urgent = banner.get('urgent')
    card = _CARD.format(bg='#FFF4F3' if urgent else '#FDF8F3',
                        line='#E8726A' if urgent else '#E4DCD0')
    button = _BTN.format(bg='#E8726A' if urgent else '#4A7AE5')
    account = banner.get('account') or ''
    hint = (f'<div style="font-size:12px;color:#8A8A94;margin-top:6px;">'
            f'Tap, then confirm with Google as {_html.escape(account)}. '
            f'{_html.escape(banner["allset"])}</div>') if account else (
            f'<div style="font-size:12px;color:#8A8A94;margin-top:6px;">'
            f'{_html.escape(banner["allset"])}</div>')
    return (MARKER + f'<div style="{card}">'
            f'<strong style="font-weight:800;color:'
            f'{"#E8726A" if urgent else "#4A7AE5"};">'
            f'{_html.escape(banner["lead"])}</strong> '
            f'{_html.escape(banner["body"])}<br>'
            f'<a href="{_html.escape(banner["url"], quote=True)}" style="{button}">'
            f'{_html.escape(banner["button"])} &rarr;</a>'
            f'{hint}</div>')


def render_text(banner):
    if not banner:
        return []
    lines = [f'{banner["lead"]} {banner["body"]}',
             f'{banner["button"]}: {banner["url"]}']
    if banner.get('account'):
        lines.append(f'Tap, then confirm with Google as {banner["account"]}. '
                     f'{banner["allset"]}')
    else:
        lines.append(banner['allset'])
    lines.append('')
    return lines
