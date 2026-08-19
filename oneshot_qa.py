"""Digest 2.0 daily scoreboard — reporter only.

Alix's complaint (2026-08-19): she cannot tell how 2.0 mornings went,
the nightly spot-check dumps findings she does not know how to tap, and
the AI layer held Betty Jones for a fat/duplicate letter.

This module is the opposite of that email. It reads the last 24 hours
for the 2.0 roster and writes one short scoreboard:

  9 on 2.0. 8 sent. 1 held (broken letter).
  Hid 3 junk rows on its own. You don't need to look at those.

  NEEDS YOU (1):
  Betty: the letter was empty so we didn't send. Tap to send it.

It NEVER holds a send. It NEVER dumps Mac-trash / NEEDS_FOUNDER.md.
Hides that already happened are a count, not a to-do.

Flag: ONESHOT_QA_REPORT_ENABLED (default OFF). Preview always works at
/admin/oneshot-qa. Scheduled send is 12:15 UTC (after the 7am ET wave).
Sunset: retire when 2.0 is the only path and this is the morning email.
"""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone

# Same Betty-class check ids the safety gate now sends through on 2.0.
_BETTY_IDS = frozenset({'title_explosion', 'title_repeat', 'size_warn'})
_BROKEN_IDS = frozenset({
    'gmail_clip', 'hero_truncated', 'render_swallowed', 'visible_entities',
})
_BETTY_TEXT = (
    'unfolded duplicate', 'duplicate slipped', 'appears twice',
    'appears 3 times', 'byte budget', 'final trim pass',
)
_BROKEN_TEXT = (
    'hard-fit ceiling', 'never-clip ladder failed', 'ends mid-thought',
    'broken email', 'swallowed', 'past the hard-fit',
)

_NICKNAMES = {
    'alixgrosbard@gmail.com': 'Alix',
    'jpkafenbaum@gmail.com': 'Jordan',
    'beckykatzdavis@gmail.com': 'Becky',
    'samanthasrappaport@gmail.com': 'Samantha',
    'lcfreeman@gmail.com': 'Lauren',
    'francesmfontaine@gmail.com': 'Frances',
    'andrea.mana2@gmail.com': 'Andrea',
    'bettyojones@gmail.com': 'Betty',
    'meg.murphy07@gmail.com': 'Meg',
}

WINDOW_HOURS = 24
_GRACE_MINUTES = 45


def oneshot_qa_report_enabled():
    """ONESHOT_QA_REPORT_ENABLED — send the daily 2.0 scoreboard.
    Default OFF. Read at call time. Rollback = unset.
    ONESHOT_QA_REPORT_ENABLED=1/true/yes/on."""
    v = (os.environ.get('ONESHOT_QA_REPORT_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _norm_email(email):
    return (email or '').lower().strip()


def _first_name(user):
    email = _norm_email((user or {}).get('email'))
    if email in _NICKNAMES:
        return _NICKNAMES[email]
    display = ((user or {}).get('display_name') or '').strip()
    if display:
        return display.split()[0]
    local = email.split('@')[0] if email else 'Someone'
    return local.replace('.', ' ').replace('_', ' ').split()[0].title() or 'Someone'


def live_roster_emails():
    """The 2.0 roster the scoreboard covers (env may only narrow)."""
    try:
        import oneshot_digest
        return sorted(oneshot_digest._narrow_allowlist(
            oneshot_digest.LIVE_ALLOWLIST, 'ONESHOT_DIGEST_ACCOUNTS'))
    except Exception:
        return []


def _since_iso(now):
    return (now - timedelta(hours=WINDOW_HOURS)).strftime('%Y-%m-%d %H:%M:%S')


def _parse_dt(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
    text = str(value).strip()
    if not text:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S',
                '%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%dT%H:%M:%S.%f'):
        try:
            return datetime.strptime(text[:26], fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return None


def _hold_kind(reasons):
    """Classify a held_digests.reasons blob without needing check_ids."""
    blob = (reasons or '').lower()
    if 'manual_review_hold' in blob:
        return 'waiting_room'
    if any(token in blob for token in _BROKEN_IDS) or any(
            needle in blob for needle in _BROKEN_TEXT):
        return 'broken'
    if any(token in blob for token in _BETTY_IDS) or any(
            needle in blob for needle in _BETTY_TEXT):
        return 'betty'
    return 'other'


def _digests_paused():
    v = (os.environ.get('DIGESTS_PAUSED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _window_passed(user, now):
    """True when this family's scheduled send time + grace has passed today."""
    try:
        import pytz
    except Exception:
        pytz = None
    tz_name = (user or {}).get('timezone') or 'America/New_York'
    raw = ((user or {}).get('digest_time') or '07:00').strip()
    try:
        hour, minute = [int(p) for p in raw.split(':')[:2]]
    except (TypeError, ValueError):
        hour, minute = 7, 0
    if pytz is not None:
        try:
            tz = pytz.timezone(tz_name)
            local = now.astimezone(tz)
            send_local = local.replace(
                hour=hour, minute=minute, second=0, microsecond=0)
            return local >= (send_local + timedelta(minutes=_GRACE_MINUTES))
        except Exception:
            pass
    send_utc = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return now >= (send_utc + timedelta(minutes=_GRACE_MINUTES))


def _in_window(ts, since, now):
    dt = _parse_dt(ts)
    if dt is None:
        return False
    return since <= dt <= now


def classify_account(db, email, now=None, base_url='https://dailynest.io'):
    """One roster row. Never raises."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    since = now - timedelta(hours=WINDOW_HOURS)
    since_iso = _since_iso(now)
    email = _norm_email(email)
    row = {
        'email': email,
        'name': _NICKNAMES.get(email) or email.split('@')[0],
        'status': 'missing',
        'needs_you': False,
        'action': '',
        'action_url': '',
        'hid': 0,
        'hold_id': None,
        'subject': '',
    }
    try:
        user = db.get_user_by_email(email) if hasattr(db, 'get_user_by_email') else None
    except Exception:
        user = None
    if not user:
        row['action'] = 'No account in the database.'
        row['needs_you'] = True
        return row
    row['name'] = _first_name(user)
    row['user_id'] = user.get('id')
    if not user.get('is_active', 1):
        row['status'] = 'inactive'
        return row
    if _digests_paused():
        row['status'] = 'paused'
        return row

    try:
        hidden = db.get_hidden_items_for_user_since(user['id'], since_iso) or {}
        row['hid'] = len(hidden.get('events') or []) + len(hidden.get('actions') or [])
    except Exception:
        row['hid'] = 0

    history = []
    try:
        history = db.get_user_digest_history(user['id'], limit=5) or []
    except Exception:
        history = []
    sent = None
    for h in history:
        if _in_window(h.get('sent_at'), since, now):
            sent = h
            break
    if sent:
        row['status'] = 'sent'
        row['subject'] = (sent.get('subject') or '').strip()
        return row

    hold = None
    try:
        if hasattr(db, 'get_open_hold_for_user'):
            hold = db.get_open_hold_for_user(user['id'])
    except Exception:
        hold = None
    if hold and _in_window(hold.get('created_at'), since, now):
        kind = _hold_kind(hold.get('reasons'))
        row['hold_id'] = hold.get('id')
        row['status'] = 'held_' + kind
        row['needs_you'] = True
        try:
            from digest_safety_gate import signed_release_url
            row['action_url'] = signed_release_url(
                base_url, hold.get('id'), user['id'])
        except Exception:
            row['action_url'] = ''
        if kind == 'broken':
            row['action'] = 'The letter was broken so we did not send it. Tap to send it anyway.'
        elif kind == 'betty':
            row['action'] = 'We held this for a duplicate or a slightly fat letter. That was the Betty bug — tap to send it.'
        elif kind == 'waiting_room':
            row['action'] = 'Still sitting in the waiting room. Tap to send it.'
        else:
            row['action'] = 'We held this briefing. Tap to send it.'
        return row

    job = None
    try:
        job = db.get_latest_digest_job(user['id']) if hasattr(db, 'get_latest_digest_job') else None
    except Exception:
        job = None
    if job and _in_window(job.get('created_at') or job.get('completed_at'), since, now):
        status = (job.get('status') or '').lower()
        if status == 'failed':
            row['status'] = 'failed'
            row['needs_you'] = True
            err = (job.get('error') or '').strip()
            row['action'] = 'The briefing failed to send.' + (
                ' ' + err[:120] if err else ' Trigger a send from /admin.')
            return row
        if status == 'paused':
            row['status'] = 'paused'
            return row
        if status in ('success', 'duplicate_blocked'):
            row['status'] = 'sent'
            return row

    if not _window_passed(user, now):
        row['status'] = 'waiting'
        row['action'] = 'Not their send time yet.'
        return row

    row['status'] = 'missing_send'
    row['needs_you'] = True
    row['action'] = 'No briefing went out after their send time. Trigger a send from /admin.'
    return row


def assemble_report(rows, today_label, engine_on=True):
    """Pure function: roster rows -> (subject, text, html, needs_you)."""
    rows = list(rows or [])
    n = len(rows)
    sent = [r for r in rows if r.get('status') == 'sent']
    waiting = [r for r in rows if r.get('status') == 'waiting']
    paused = [r for r in rows if r.get('status') == 'paused']
    inactive = [r for r in rows if r.get('status') == 'inactive']
    needs = [r for r in rows if r.get('needs_you')]
    hid_total = sum(int(r.get('hid') or 0) for r in rows)
    hid_people = [r for r in rows if int(r.get('hid') or 0) > 0]

    if not engine_on:
        subject = f'Digest 2.0 — engine is off ({today_label})'
        text = (
            f'Digest 2.0 — {today_label}\n'
            '\n'
            'The new briefing engine is off. Nobody got a 2.0 digest today.\n'
            'Nothing needs you.\n'
        )
        return subject, text, _render_html(text), 0

    n_needs = len(needs)
    if n_needs:
        verb = 'needs' if n_needs == 1 else 'need'
        subject = f'Digest 2.0 — {n_needs} {verb} you ({today_label})'
    else:
        subject = f'Digest 2.0 — {len(sent)} of {n} sent ({today_label})'

    lines = [f'Digest 2.0 — {today_label}', '']
    lines.append(
        f'{n} on 2.0. {len(sent)} sent.'
        + (f' {n_needs} need you.' if n_needs else ' Nothing needs you.')
    )
    if waiting:
        names = ', '.join(r['name'] for r in waiting)
        lines.append(f'Not their send time yet: {names}.')
    if paused:
        names = ', '.join(r['name'] for r in paused)
        lines.append(f'Paused on purpose: {names}.')
    if inactive:
        names = ', '.join(r['name'] for r in inactive)
        lines.append(f'Account off: {names}.')
    if hid_total:
        bits = ', '.join(f"{r['name']} {r['hid']}" for r in hid_people)
        lines.append(
            f'Hid {hid_total} junk row'
            f"{'' if hid_total == 1 else 's'} on its own"
            f' ({bits}). You do not need to look at those.'
        )
    lines.append('')
    if needs:
        lines.append(f'NEEDS YOU ({n_needs}):')
        for r in needs:
            action = (r.get('action') or 'Look at this one.').rstrip('.')
            url = r.get('action_url') or ''
            line = f"{r['name']}: {action}."
            if url:
                line += f' Send it: {url}'
            lines.append(line)
        lines.append('')
        lines.append('That is the whole list. Everything else already sent or hid itself.')
    else:
        lines.append('Nothing needs you.')

    text = '\n'.join(lines).rstrip() + '\n'
    return subject, text, _render_html(text), n_needs


def _today_label(now):
    try:
        import pytz
        local = now.astimezone(pytz.timezone('America/New_York'))
    except Exception:
        local = now
    return local.strftime('%A %b ') + str(local.day)


def build_oneshot_qa_report(db, now=None, roster=None,
                            base_url='https://dailynest.io'):
    """Assemble the daily 2.0 scoreboard. Returns (subject, html, text).

    Every read fails open. This never touches a send pipeline.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    engine_on = False
    try:
        import oneshot_digest
        engine_on = oneshot_digest.oneshot_digest_enabled()
    except Exception:
        engine_on = False
    emails = roster if roster is not None else live_roster_emails()
    rows = [classify_account(db, em, now=now, base_url=base_url)
            for em in emails]
    subject, text, html, _n = assemble_report(
        rows, _today_label(now), engine_on=engine_on)
    return subject, html, text


def send_oneshot_qa_report(db, now=None):
    """Build + email NOTIFY_EMAIL. Returns the payload dict. Fail-open."""
    subject, html, text = build_oneshot_qa_report(db, now=now)
    from email_service import send_email
    to = (os.environ.get('NOTIFY_EMAIL')
          or 'alixgrosbard@gmail.com').strip() or 'alixgrosbard@gmail.com'
    send_email(to, subject, html, text_body=text)
    return {'status': 'sent', 'to': to, 'subject': subject}


def _render_html(text):
    """Same cream ops shell as morning_report — short, not a novel."""
    import html as _html

    lines = text.split('\n')
    rendered = []
    for line in lines:
        stripped = line.strip()
        esc = _html.escape(line)
        is_header = (stripped.startswith('NEEDS YOU')
                     or stripped.startswith('Digest 2.0'))
        if is_header:
            rendered.append(
                f'<div style="font-weight:800;color:#1A1A1F;'
                f'margin-top:16px;">{esc}</div>')
        elif not stripped:
            rendered.append('<div style="height:8px;"></div>')
        else:
            # Turn a trailing "Send it: URL" into a real link.
            m = re.match(r'^(.* Send it: )(https://\S+)$', stripped)
            if m:
                lead = _html.escape(m.group(1))
                url = _html.escape(m.group(2))
                rendered.append(
                    f'<div style="color:#33322E;margin-top:8px;">{lead}'
                    f'<a href="{url}" style="color:#4A7AE5;font-weight:700;">'
                    f'send it</a></div>')
            else:
                rendered.append(
                    f'<div style="color:#33322E;white-space:pre-wrap;">{esc}</div>')
    body = '\n'.join(rendered)
    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1.0">'
        '</head>'
        '<body style="margin:0;padding:0;background:#FDF8F3;">'
        '<div style="max-width:640px;margin:0 auto;padding:24px;">'
        '<div style="background:#FFFFFF;border:1px solid #E4DCD0;'
        'border-radius:14px;padding:24px 28px;'
        'font-family:\'Nunito\',-apple-system,BlinkMacSystemFont,sans-serif;'
        'font-size:15px;line-height:1.55;color:#33322E;">'
        f'{body}'
        '</div></div></body></html>'
    )
