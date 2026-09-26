"""Digest 2.0 daily scoreboard — reporter only.

Quality OS cockpit. Reads the last 24 hours for the 2.0 roster and
writes one short scoreboard:

    9 on 2.0. 8 sent. 1 retrying on its own. Nothing needs you.
  Hid 3 rows on its own (Jordan 2, Meg 1). You do not need to look.

It NEVER holds a send. It NEVER dumps Mac-trash / NEEDS_FOUNDER.md.
It NEVER asks her to tap Send. Machine hides are a count. Hand hides
(`admin_manual`) are called out as work the team should have done.
Silent drops (never minted) stay unknown until the left-out audit.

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

# One-number letter scoreboard. Grade the sent HTML / subject, never
# Gmail plaintext. Do not grow this into a hide list — it only COUNTS.
_LETTER_DIRT_RE = re.compile(
    r'sign[- ]?up confirmation|signup confirmation|'
    r'registration confirmation|'
    r'school closed today|no school today',
    re.I,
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


def letter_is_dirty(subject='', html=''):
    """True when the sent letter still leads with leftover mail or a
    closed-day lie. Counts only — never hides a row."""
    blob = f'{subject or ""}\n{html or ""}'
    return bool(_LETTER_DIRT_RE.search(blob))


def cleanliness_line(rows):
    """One number: N of M letters clean. Names leftover Today, not a pile."""
    sent = [r for r in (rows or []) if r.get('status') == 'sent']
    if not sent:
        return None
    dirty = [r for r in sent if r.get('dirty')]
    clean = len(sent) - len(dirty)
    if not dirty:
        return f'{clean} of {len(sent)} letters clean.'
    names = ', '.join(r.get('name') or r.get('email') or 'someone'
                      for r in dirty)
    return (f'{clean} of {len(sent)} letters clean. '
            f'Still leftover in Today: {names}.')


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


def live_roster_emails(db=None):
    """All active customer accounts, which now all use Digest 2.0."""
    if db is None:
        return []
    try:
        return sorted({
            _norm_email(user.get('email'))
            for user in (db.get_active_users() or [])
            if _norm_email(user.get('email'))
        })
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


def retry_is_coming(db, user, job=None, now=None):
    """Is anything actually going to try again for this family?

    2026-08-26. Two rows in this report said "we retry. You do not tap."
    whether or not a retry existed. On the morning the founder got no
    briefing at all, both would have said it: her last job was 'failed',
    the watchdog had already spent its one retry, and nothing was coming.
    A scoreboard that says "retrying on its own" over an empty inbox is
    worse than no scoreboard, so the claim now has to be true.

    True when a digest is running right now, or when the recovery pass
    is switched on for this family with attempts left. Fails open to
    True — an unreadable answer must not manufacture a NEEDS YOU.
    """
    try:
        if (str((job or {}).get('status') or '').lower()) == 'running':
            return True
        latest = db.get_latest_digest_job(user['id']) or {}
        if (str(latest.get('status') or '').lower()) == 'running':
            return True
    except Exception:
        return True
    try:
        import digest_recovery
        if not digest_recovery.recovery_enabled():
            return False
        email = (user.get('email') or '').strip().lower()
        if email not in digest_recovery.recovery_accounts():
            return False
        spent = digest_recovery.attempts_today(
            db, user, now or datetime.now(timezone.utc))
        return spent < digest_recovery.MAX_ATTEMPTS_PER_DAY
    except Exception:
        return True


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
        'hid_hand': 0,
        'hid_summary': None,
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
        try:
            import quality_os
            summary = quality_os.summarize_hides(hidden)
            row['hid_summary'] = summary
            row['hid'] = int(summary.get('machine') or 0)
            row['hid_hand'] = int(summary.get('hand') or 0)
        except Exception:
            row['hid'] = (len(hidden.get('events') or [])
                          + len(hidden.get('actions') or []))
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
        html = (sent.get('digest_content') or sent.get('html')
                or sent.get('body') or '')
        row['html'] = html
        row['dirty'] = letter_is_dirty(row['subject'], html)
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
        row['needs_you'] = False
        row['action_url'] = ''
        if kind == 'broken':
            row['action'] = 'Broken letter — we retry. You do not tap.'
        elif kind == 'betty':
            row['action'] = 'Fat or duplicate letter — we shrink and send. You do not tap.'
        elif kind == 'waiting_room':
            row['action'] = 'Waiting-room leftover — we send through. You do not tap.'
        else:
            row['action'] = 'Held leftover — we retry. You do not tap.'
        return row

    job = None
    try:
        job = db.get_latest_digest_job(user['id']) if hasattr(db, 'get_latest_digest_job') else None
    except Exception:
        job = None
    if job and _in_window(job.get('created_at') or job.get('completed_at'), since, now):
        status = (job.get('status') or '').lower()
        if status == 'failed':
            err = (job.get('error') or '').strip()
            if retry_is_coming(db, user, job=job, now=now):
                row['status'] = 'failed'
                row['needs_you'] = False
                row['action'] = 'Send failed — we retry. You do not tap.' + (
                    ' ' + err[:120] if err else '')
                return row
            row['status'] = 'no_letter'
            row['needs_you'] = True
            row['action'] = (
                'GOT NO BRIEFING TODAY. The send failed and nothing is '
                'going to try again.' + (' ' + err[:120] if err else ''))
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

    if retry_is_coming(db, user, job=job, now=now):
        row['status'] = 'missing_send'
        row['needs_you'] = False
        row['action'] = 'No briefing after send time — we retry. You do not tap.'
        return row

    row['status'] = 'no_letter'
    row['needs_you'] = True
    row['action'] = ('GOT NO BRIEFING TODAY. Their send time has passed and '
                     'nothing is going to try again.')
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
    retrying = [r for r in rows if (
        str(r.get('status') or '').startswith('held_')
        or r.get('status') in ('failed', 'missing_send'))]

    if not engine_on:
        subject = f'Digest 2.0 — engine is off ({today_label})'
        text = (
            f'Digest 2.0 — {today_label}\n'
            '\n'
            'The new briefing engine is off. Nobody got a 2.0 digest today.\n'
            'Nothing needs you.\n'
        )
        return subject, text, _render_html(text), 0

    # A family who ended up with nothing and has nothing coming is the
    # loudest failure this product has. It owns the subject line — the
    # founder should never have to open the mail to find that out.
    nothing = [r for r in rows if r.get('status') == 'no_letter']

    n_needs = len(needs)
    if nothing:
        n_none = len(nothing)
        subject = (f"Digest 2.0 — {n_none} famil"
                   f"{'y' if n_none == 1 else 'ies'} got no briefing "
                   f"({today_label})")
    elif n_needs:
        verb = 'needs' if n_needs == 1 else 'need'
        subject = f'Digest 2.0 — {n_needs} {verb} you ({today_label})'
    elif retrying:
        subject = f'Digest 2.0 — {len(retrying)} retrying ({today_label})'
    else:
        subject = f'Digest 2.0 — {len(sent)} of {n} sent ({today_label})'

    lines = [f'Digest 2.0 — {today_label}', '']
    if nothing:
        names = ', '.join(r['name'] for r in nothing)
        lines.append(f'{names} got no briefing today and nothing is '
                     f'going to try again.')
        lines.append('')
    head = f'{n} on 2.0. {len(sent)} sent.'
    if nothing:
        head += (f" {len(nothing)} got nothing at all."
                 if len(nothing) != 1 else ' 1 got nothing at all.')
    if retrying:
        head += f' {len(retrying)} retrying on its own.' if len(retrying) == 1 \
            else f' {len(retrying)} retrying on their own.'
    if n_needs:
        head += f' {n_needs} need you.'
    else:
        head += ' Nothing needs you.'
    lines.append(head)
    if waiting:
        names = ', '.join(r['name'] for r in waiting)
        lines.append(f'Not their send time yet: {names}.')
    if paused:
        names = ', '.join(r['name'] for r in paused)
        lines.append(f'Paused on purpose: {names}.')
    if inactive:
        names = ', '.join(r['name'] for r in inactive)
        lines.append(f'Account off: {names}.')
    try:
        import quality_os
        pairs = []
        for r in rows:
            summary = r.get('hid_summary')
            if not summary:
                summary = {
                    'machine': int(r.get('hid') or 0),
                    'hand': int(r.get('hid_hand') or 0),
                }
            pairs.append((r['name'], summary))
        for line in quality_os.hid_scoreboard_line(pairs):
            lines.append(line)
    except Exception:
        hid_total = sum(int(r.get('hid') or 0) for r in rows)
        hid_people = [r for r in rows if int(r.get('hid') or 0) > 0]
        if hid_total:
            bits = ', '.join(f"{r['name']} {r['hid']}" for r in hid_people)
            lines.append(
                f'Hid {hid_total} row'
                f"{'' if hid_total == 1 else 's'} on its own"
                f' ({bits}). You do not need to look at those.'
            )
    clean_line = cleanliness_line(rows)
    if clean_line:
        lines.append(clean_line)
    lines.append('')
    if retrying:
        lines.append(f'RETRYING ({len(retrying)}):')
        for r in retrying:
            action = (r.get('action') or 'We retry.').rstrip('.')
            lines.append(f"{r['name']}: {action}.")
        lines.append('')
    if needs:
        lines.append(f'NEEDS YOU ({n_needs}):')
        for r in needs:
            action = (r.get('action') or 'Look at this one.').rstrip('.')
            lines.append(f"{r['name']}: {action}.")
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
    engine_on = True
    emails = roster if roster is not None else live_roster_emails(db)
    rows = [classify_account(db, em, now=now, base_url=base_url)
            for em in emails]
    subject, text, html, _n = assemble_report(
        rows, _today_label(now), engine_on=engine_on)
    return subject, html, text


def send_oneshot_qa_report(db, now=None, *, explicit=False, sender=None):
    """Build the legacy scoreboard and optionally send it.

    The scheduled scoreboard is a routine receipt that is now represented in
    the previous-day business report.  Keep the builder and explicit admin
    hatch available, but require ``explicit=True`` before this helper sends.
    ``sender`` remains injectable for manual and focused-test callers.
    """
    subject, html, text = build_oneshot_qa_report(db, now=now)
    if not explicit:
        return {'status': 'recorded', 'sent': False, 'subject': subject,
                'reason': 'routine scoreboard folded into morning report'}
    to = (os.environ.get('NOTIFY_EMAIL')
          or 'alixgrosbard@gmail.com').strip() or 'alixgrosbard@gmail.com'
    try:
        from founder_ops import send_founder_alert
        result = send_founder_alert(
            subject, text, recipient=to, db=db, html_body=html,
            kind='manual_scoreboard',
            incident_key='manual-scoreboard:' + str(subject),
            sender=sender, now=now)
        return {**(result if isinstance(result, dict) else {}),
                'to': to, 'subject': subject}
    except Exception:
        # The durable route is required in production.  Keep the exception
        # visible to the explicit caller instead of silently falling back to
        # an untracked founder send.
        raise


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
