"""Whether a founder ops email should actually send.

Quiet is the new default. Unknown kinds still email — a brand-new alarm
must never be swallowed because nobody added it to a list.

Rollback = revert this module and the call sites. There is no flag.
"""

import html
import json
import os
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

WHY_PREFIX = 'Why this emailed you: '

# Nice-to-know, duplicates, and dead product. Real alarms are NOT here.
# new_signup and the SMS tonight recap stay loud — she asked for both.
QUIET = frozenset({
    'blog_ideas',
    'blog_published',
    'blog_live',
    'blog_weekly_pick',
    'blog_draft_ready',
    'blog_publish_reminder',
    'blog_schedule_nudge',
    'waitlist_signup',
    'oneshot_new_user',
    'cutover_progress',
    'dress_rehearsal_clean',
    'headline_review',
})


def should_email(kind):
    """Unknown / blank kinds send. Only named noise is quiet."""
    return (kind or '').strip() not in QUIET


def note_quiet(kind, subject=''):
    print(f'[founder-notify] quiet kind={kind} subject={subject!r}')


def with_why(body, reason):
    """Put the reason she had to open this at the top. Once."""
    reason = (reason or '').strip()
    body = body or ''
    if not reason:
        return body
    if body.lstrip().startswith(WHY_PREFIX):
        return body
    return '%s%s\n\n%s' % (WHY_PREFIX, reason, body)


# Account alerts are durable founder-only lifecycle events. They deliberately
# use a separate campaign from customer lifecycle mail: no customer
# unsubscribe footer, no customer flags, and no customer resend on retry.
ACCOUNT_ALERT_CAMPAIGN = 'founder_account_alert'
ADMIN_URL = 'https://dailynest.io/admin'
from zoneinfo import ZoneInfo
_ET = ZoneInfo('America/New_York')


def _et_stamp(value=None):
    value = value or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(_ET).strftime('%b %-d, %Y at %-I:%M %p ET')


def gmail_state(db, user):
    """Classify Gmail using positive evidence, with an explicit unknown."""
    user = user or {}
    gid = str(user.get('google_id') or '').strip()
    try:
        has_tokens = bool(db.get_user_tokens(user.get('id')))
    except Exception:
        return 'unknown'
    if gid.startswith('pending:') and not has_tokens:
        return 'pending_never_connected'
    if gid and not gid.startswith('pending:'):
        return 'established_disconnected' if user.get('reauth_required_at') else ('connected' if has_tokens else 'established_disconnected')
    return 'unknown'


def _source_label(user):
    """Describe acquisition without treating every UTM-tagged visit as paid."""
    user = user or {}
    source = (user.get('utm_source') or '').strip().lower()
    medium = (user.get('utm_medium') or '').strip().lower()
    campaign = (user.get('utm_campaign') or '').strip()
    content = (user.get('utm_content') or '').strip()
    referer = (user.get('referer_url') or '').strip()
    host = (urlparse(referer).hostname or '').lower()
    paid = medium in {'cpc', 'ppc', 'paid', 'paid_social', 'display', 'ads', 'ad'}
    if host == 'instagram.com' or host.endswith('.instagram.com'):
        label = 'Instagram'
    elif source in ('instagram', 'facebook', 'meta'):
        label = 'Instagram' if source == 'instagram' else source.title()
    elif source:
        label = source.title()
    elif host:
        label = host
    else:
        label = 'Organic / direct'
    if paid:
        label = 'Paid ' + label
    extras = [x for x in (campaign, content) if x]
    return label + (f" ({', '.join(extras)})" if extras else '')


def _safe(value):
    return html.escape(str(value or ''), quote=True)


def recovery_plan(db, user, status):
    """Snapshot the recovery history and the currently enabled next action."""
    uid = user.get('id')

    def _history(campaign, steps, episode):
        rows = []
        for step in steps:
            try:
                rows.append((step, db.get_lifecycle_send(uid, campaign, step,
                                                          episode or '')))
            except Exception:
                return None
        return rows

    def _status(row):
        return (row or {}).get('send_status') or ''

    def _signup_plan():
        import lifecycle
        rows = _history('signup', ('signup_10', 'signup_11'),
                        lifecycle.SIGNUP_EPISODE)
        if rows is None:
            return 'DailyNest could not verify the Gmail setup reminder history.'
        enabled = lifecycle.onboarding_lifecycle_enabled()
        history = None
        for step, row in rows:
            state = _status(row)
            if state in ('failed', 'claimed', 'queued'):
                number = 'first' if step.endswith('_10') else 'second'
                history = (f'The {number} Gmail setup reminder needs attention.'
                           if state == 'failed' else
                           f'The {number} Gmail setup reminder is in progress.'
                           if state == 'claimed' else
                           f'The {number} Gmail setup reminder is waiting to send.')
                break
        sent = [_status(row) == 'sent' for _, row in rows]
        if history is None and sent[1]:
            history = ('The first and second Gmail setup reminders were sent; '
                       'automatic setup reminders have stopped.')
        elif history is None and sent[0]:
            history = 'The first Gmail setup reminder was sent.'
        if history:
            if enabled and sent[0] and not sent[1]:
                history += ' The second reminder remains due if Gmail is still not connected.'
            elif not enabled and sent[0] and not sent[1]:
                history += ' Further Gmail setup reminders are disabled.'
            elif history.endswith('needs attention.'):
                history += (' DailyNest will retry it.' if enabled else
                            ' Further Gmail setup reminders are disabled.')
            return history
        if enabled:
            return ('Gmail setup reminders are enabled. The first reminder is '
                    'due after two hours; no reminder has been sent yet.')
        return 'Gmail setup reminders are disabled. No recovery email has been sent.'

    def _reconnect_plan(setup=False):
        import lifecycle
        label = 'Gmail setup' if setup else 'Gmail reconnect'
        automatic = 'automatic Gmail setup' if setup else 'automatic Gmail reconnect'
        still = 'still not connected' if setup else 'still disconnected'
        episode = (user.get('reconnect_episode_id') or
                   user.get('reauth_required_at') or '')
        rows = _history('reconnect', ('reconnect_1', 'reconnect_2',
                                      'reconnect_3'), episode)
        if rows is None:
            return 'DailyNest could not verify the Gmail reconnect reminder history.'
        money_on = lifecycle.money_protection_enabled()
        legacy_on = False
        legacy_allowed = True
        if not money_on:
            from email_service import reauth_rescue_enabled, reauth_rescue_allows
            legacy_on = reauth_rescue_enabled()
            legacy_allowed = reauth_rescue_allows(user.get('email'))
        enabled = money_on or (legacy_on and legacy_allowed)
        if not enabled:
            policy = ('Automatic Gmail reminders are enabled only for named '
                      'accounts; this address is not on the list.'
                      if legacy_on and not legacy_allowed else
                      f'{automatic.capitalize()} reminders are disabled.')
        elif money_on:
            policy = f'{automatic.capitalize()} reminders remain enabled.'
        else:
            policy = f'{automatic.capitalize()} reminders are enabled for this account.'
        history = None
        if not money_on and user.get('reauth_email_sent_at'):
            history = f'A {label.lower()} reminder was sent.'
        for step, row in rows:
            state = _status(row)
            if history is None and state in ('failed', 'claimed', 'queued'):
                number = step.rsplit('_', 1)[-1]
                history = (f'{label} reminder {number} needs attention.'
                           if state == 'failed' else
                           f'{label} reminder {number} is in progress.'
                           if state == 'claimed' else
                           f'{label} reminder {number} is waiting to send.')
                break
        sent = [_status(row) == 'sent' for _, row in rows]
        if history is None and sent[2]:
            history = f'The first, second, and final {label.lower()} reminders were sent.'
        elif history is None and sent[1]:
            history = f'The first and second {label.lower()} reminders were sent.'
        elif history is None and sent[0]:
            history = f'The first {label.lower()} reminder was sent.'
        if history:
            terminal = sent[2] or (not money_on and user.get('reauth_email_sent_at'))
            if history.endswith('needs attention.'):
                history += (' DailyNest will retry it.' if enabled else
                            f' Further {automatic} reminders are disabled.')
            elif terminal:
                history += ' Automatic reminders have stopped.'
            elif sent[0] and not sent[1] and enabled and money_on:
                history += f' The second {label.lower()} reminder will follow if Gmail is {still}.'
            elif sent[1] and not sent[2] and enabled and money_on:
                history += f' The final {label.lower()} reminder will follow if Gmail is {still}.'
            elif not enabled:
                history += f' Further {automatic} reminders are disabled.'
            return history if terminal else history + ' ' + policy
        return policy + f' No {label.lower()} reminder has been sent yet.'

    if status == 'pending_never_connected':
        # A paused account keeps its reconnect episode, even if its original
        # Google identity is still the email-first pending placeholder.
        if user.get('reauth_required_at'):
            return _reconnect_plan(setup=True)
        try:
            return _signup_plan()
        except Exception:
            return 'DailyNest could not verify the Gmail setup reminder history.'
    if status == 'established_disconnected':
        try:
            return _reconnect_plan()
        except Exception:
            return 'DailyNest could not verify the Gmail reconnect reminder history.'
    return 'DailyNest could not confirm the recovery configuration.'

def build_account_alert(payload):
    """Render one frozen account-alert payload as matching HTML and text."""
    p = payload or {}
    kind = p.get('kind') or 'account'
    status = p.get('gmail_status') or 'unknown'
    status_label = {
        'pending_never_connected': 'Gmail not connected yet',
        'established_disconnected': 'Gmail disconnected',
        'connected': 'Gmail connected',
        'unknown': 'Gmail status unknown',
    }.get(status, 'Gmail status unknown')
    when = p.get('occurred_at_et') or 'time unavailable'
    who = p.get('display_name') or p.get('email') or 'customer'
    email = p.get('email') or 'unknown email'
    if kind == 'signup':
        subject = f"New signup: {who}"
        happened = f"{who} ({email}) created a DailyNest account."
        did = (f"Saved the account and recorded the signup source: {p.get('source') or 'Organic / direct'}."
                f" {p.get('recovery_plan') or ''}").strip()
        next_step = {
            'pending_never_connected': 'Watch for Gmail setup; no manual action is needed yet.',
            'connected': ('Watch for the first digest; no manual action is needed yet.'
                          if p.get('onboarding_complete') else
                          'Setup is incomplete; the first digest will follow after setup.'),
            'established_disconnected': 'Review Admin if the customer needs a Gmail reconnect.',
        }.get(status, 'Review Admin because Gmail status is unknown.')
        title = 'New signup'
        extra = [('Signup source', p.get('source') or 'Organic / direct'),
                 ('Kids', p.get('kids') or 'none recorded')]
    elif kind == 'gmail_status':
        subject = {
            'pending_never_connected': 'Signup unfinished: Gmail not connected',
            'established_disconnected': f"Gmail disconnected: {email}",
            'connected': f"Gmail connected: {email}",
            'unknown': f"Gmail status unknown: {email}",
        }.get(status, f"Gmail status unknown: {email}")
        happened = (f"{email} signed up but has not connected Gmail."
                    if status == 'pending_never_connected'
                    else f"DailyNest lost access to {email}'s Gmail."
                    if status == 'established_disconnected'
                    else f"DailyNest could not confirm Gmail status for {email}.")
        did = p.get('action') or 'DailyNest recorded the Gmail status.'
        next_step = p.get('next_step') or 'Review the account in Admin if the customer needs help.'
        title = 'Gmail status'
        extra = []
    else:
        step = p.get('recovery_step') or 'recovery email'
        result = p.get('result') or 'unknown'
        subject = f"DailyNest: {step} {'sent' if result == 'sent' else 'failed'} for {email}"
        happened = f"The {step} for {email} was {result}."
        if p.get('customer_subject'):
            happened += f" Customer subject: {p['customer_subject']}."
        did = p.get('action') or 'DailyNest kept the customer recovery record unchanged.'
        next_step = p.get('next_step') or 'Review the account in Admin.'
        title = 'Gmail recovery'
        extra = [('Customer subject', p.get('customer_subject') or 'unknown')]
    lines = [
        f"What happened: {happened}",
        f"What DailyNest did: {did}",
        f"Gmail status: {status_label}",
        f"Customer email: {email}",
        f"When: {when}",
        f"What you need to do: {next_step}",
        f"Admin: {ADMIN_URL}",
    ]
    if kind == 'signup':
        lines.insert(3, f"Kids: {p.get('kids') or 'none recorded'}")
    text = subject + '\n\n' + '\n'.join(lines)
    rows = ''.join(
        f'<tr><td style="padding:4px 14px 4px 0;color:#8A8A94;white-space:nowrap">'
        f'{_safe(label)}</td><td>{_safe(value)}</td></tr>'
        for label, value in (
            ('What happened', happened), ('What DailyNest did', did),
            ('Gmail status', status_label), ('Customer email', email),
            ('When', when), ('What you need to do', next_step),
        ) + tuple(extra))
    html_body = (
        '<div style="font-family:-apple-system,Segoe UI,sans-serif;padding:20px;max-width:560px">'
        f'<p style="font-size:12px;font-weight:800;letter-spacing:2px;text-transform:uppercase;'
        f'color:#E8726A;margin:0 0 10px">{_safe(title)}</p>'
        f'<h2 style="margin:0 0 18px;font-size:22px;color:#1A1A1F">{_safe(subject)}</h2>'
        f'<table style="font-size:15px;color:#2A2A33;border-collapse:collapse">{rows}</table>'
        f'<p style="margin-top:20px"><a href="{_safe(ADMIN_URL)}">Open Admin</a></p></div>'
    )
    return subject, html_body, text


def _payload_json(payload):
    return json.dumps(payload or {}, sort_keys=True, separators=(',', ':'))


def _deliver(db, row, sender=None):
    try:
        payload = json.loads(row.get('eligibility') or '{}')
    except Exception:
        payload = {}
    now = datetime.now(timezone.utc).isoformat()
    # Reclaim queued/failed rows atomically through the existing CAS ledger.
    claimed = db.insert_lifecycle_send(
        id=str(uuid.uuid4()), user_id=row['user_id'], campaign=ACCOUNT_ALERT_CAMPAIGN,
        step=row['step'], trigger=row.get('trigger'),
        template_version='account-alerts-1', eligibility=row.get('eligibility'),
        send_status='claimed', episode_id=row.get('episode_id') or '', created_at=now)
    if not claimed:
        return 'duplicate'
    subject, html_body, text_body = build_account_alert(payload)
    subject = payload.get('_subject') or subject
    html_body = payload.get('_html_body') or html_body
    text_body = payload.get('_text_body') or text_body
    sender = sender or _default_sender
    try:
        result = sender(to=payload.get('_recipient') or
                           os.environ.get('ADMIN_ALERT_EMAIL', 'alixgrosbard@gmail.com'),
                        subject=subject, html_body=html_body, text_body=text_body,
                        idempotency_key=f"founder:{row['user_id']}:{row['step']}:{row.get('episode_id') or ''}")
        provider_id = result.get('id') if isinstance(result, dict) else None
        db.update_lifecycle_send_status(row['user_id'], ACCOUNT_ALERT_CAMPAIGN,
                                         row['step'], row.get('episode_id') or '',
                                         'sent', provider_id)
        return 'sent'
    except Exception as exc:
        db.update_lifecycle_send_status(row['user_id'], ACCOUNT_ALERT_CAMPAIGN,
                                         row['step'], row.get('episode_id') or '', 'failed')
        print(f'[founder-notify] account alert failed: {exc}')
        return 'failed'


def _default_sender(**kwargs):
    from email_service import send_email
    return send_email(**kwargs)


def enqueue_account_alert(db, payload, *, step, episode_id, trigger, sender=None):
    """Persist, then best-effort deliver one frozen founder alert."""
    payload = dict(payload or {})
    payload.setdefault('occurred_at_et', _et_stamp())
    subject, html_body, text_body = build_account_alert(payload)
    payload.setdefault('_recipient', os.environ.get('ADMIN_ALERT_EMAIL',
                                                    'alixgrosbard@gmail.com'))
    payload.setdefault('_subject', subject)
    payload.setdefault('_html_body', html_body)
    payload.setdefault('_text_body', text_body)
    encoded = _payload_json(payload)
    uid = payload.get('user_id') or 'unknown'
    row = db.get_lifecycle_send(uid, ACCOUNT_ALERT_CAMPAIGN, step, episode_id or '')
    inserted = False
    if not row:
        # Read before insert. A concurrent first writer can win the unique
        # index, but a retry never overwrites the frozen payload.
        inserted = db.insert_lifecycle_send_if_absent(
            id=str(uuid.uuid4()), user_id=uid,
            campaign=ACCOUNT_ALERT_CAMPAIGN, step=step, trigger=trigger,
            template_version='account-alerts-1', eligibility=encoded,
            send_status='queued', episode_id=episode_id or '',
            created_at=datetime.now(timezone.utc).replace(tzinfo=None).isoformat())
        row = db.get_lifecycle_send(uid, ACCOUNT_ALERT_CAMPAIGN, step, episode_id or '')
    if not row:
        return 'queued' if inserted else 'failed'
    return _deliver(db, row, sender=sender)


def queue_signup_alert(db, user_id, sender=None):
    user = db.get_user(user_id) or {'id': user_id}
    try:
        kids = db.get_user_children(user_id) or []
    except Exception:
        kids = []
    kid_bits = []
    for kid in kids:
        name = str(kid.get('name') or '').strip()
        school = str(kid.get('school') or '').strip()
        if name and school:
            kid_bits.append(f'{name} at {school}')
        elif name or school:
            kid_bits.append(name or school)
    payload = {
        'user_id': user_id, 'kind': 'signup',
        'email': user.get('email') or user_id,
        'display_name': user.get('display_name') or user.get('name') or '',
        'source': _source_label(user),
        'kids': '; '.join(kid_bits) or 'none recorded',
        'gmail_status': gmail_state(db, user),
        'onboarding_complete': bool(user.get('onboarding_complete')),
    }
    if payload['gmail_status'] in ('pending_never_connected', 'established_disconnected'):
        payload['recovery_plan'] = recovery_plan(db, user, payload['gmail_status'])
    elif payload['gmail_status'] == 'connected' and not payload['onboarding_complete']:
        payload['recovery_plan'] = ('Gmail is connected, but setup is incomplete; '
                                    'the first briefing is not ready yet.')
    return enqueue_account_alert(db, payload, step='signup', episode_id='signup',
                                 trigger='account_created', sender=sender)


def queue_gmail_status_alert(db, user, *, status=None, action=None,
                             next_step=None, episode_id=None, sender=None):
    user = user or {}
    status = status or gmail_state(db, user)
    episode_id = episode_id or user.get('reconnect_episode_id') or user.get('reauth_required_at') or status
    payload = {
        'user_id': user.get('id') or user.get('email') or 'unknown',
        'kind': 'gmail_status', 'email': user.get('email') or '',
        'display_name': user.get('display_name') or '', 'gmail_status': status,
        'action': action or recovery_plan(db, user, status), 'next_step': next_step,
    }
    return enqueue_account_alert(db, payload, step='gmail_status',
                                 episode_id=str(episode_id), trigger='gmail_status',
                                 sender=sender)


def queue_recovery_alert(db, user, *, recovery_step, subject, result='sent',
                         next_step=None, now=None, sender=None, event_step=None):
    user = user or {}
    status = gmail_state(db, user)
    event_step = event_step or recovery_step
    if status == 'pending_never_connected' and recovery_step.startswith('Gmail reconnect'):
        number = ''.join(ch for ch in event_step if ch.isdigit()) or '1'
        recovery_step = {
            '1': 'First Gmail setup reminder',
            '2': 'Second Gmail setup reminder',
            '3': 'Final Gmail setup reminder',
        }.get(number, 'Gmail setup reminder')
    payload = {
        'user_id': user.get('id') or user.get('email') or 'unknown',
        'kind': 'recovery', 'email': user.get('email') or '',
        'display_name': user.get('display_name') or '', 'gmail_status': status,
        'recovery_step': recovery_step, 'customer_subject': subject,
        'result': result,
        'action': ('DailyNest sent the customer recovery email.' if result == 'sent'
                   else 'The customer recovery email failed; it remains eligible for retry.'),
        'next_step': next_step or ('Wait for the next recovery step.' if result == 'sent'
                                   else 'Check the provider error and retry the customer send.'),
        'occurred_at_et': _et_stamp(now),
    }
    suffix = 'sent' if result == 'sent' else 'failed'
    return enqueue_account_alert(db, payload, step=f'recovery_{event_step}_{suffix}',
                                 episode_id=str(user.get('reconnect_episode_id') or 'signup'),
                                 trigger='customer_recovery_result', sender=sender)


def process_account_alert_retries(db, sender=None):
    rows = db.list_lifecycle_sends_for_campaign(
        ACCOUNT_ALERT_CAMPAIGN, statuses=('queued', 'failed', 'claimed'))
    counts = {}
    for row in rows:
        out = _deliver(db, row, sender=sender)
        counts[out] = counts.get(out, 0) + 1
    return counts


def cutover_wave_needs_email(summary):
    """Halt, crash, a halt that did not save, or a family stuck twice."""
    summary = summary or {}
    skipped = summary.get('skipped')
    if skipped in ('halted', 'crashed'):
        return True
    if summary.get('halted') and skipped != 'caught_up':
        return True
    if summary.get('halt_persist_failed'):
        return True
    if summary.get('sticky_misses'):
        return True
    return False


def cutover_why(summary):
    summary = summary or {}
    skipped = summary.get('skipped')
    if skipped == 'crashed':
        return ('The overnight move crashed. Families who should have '
                'switched did not.')
    if summary.get('halt_persist_failed') and not summary.get('halted'):
        return ('The overnight move should have stopped, but that did '
                'not save. It will try again tomorrow unless you look.')
    sticky = summary.get('sticky_misses') or []
    if sticky and not summary.get('halted') and skipped != 'halted':
        n = len(sticky)
        return ('%d %s stuck on the same miss twice. Re-checking will '
                'not fix it — they need a call.'
                % (n, 'family is' if n == 1 else 'families are'))
    return ('The overnight move stopped. Nobody else switches until '
            'you say go. Board: https://dailynest.io/admin/oneshot-cutover')


def _fixer_crashed(result):
    cards = (result or {}).get('cards') or []
    return any((c or {}).get('fix_error') for c in cards)


def dress_rehearsal_needs_email(result):
    """A clean practice run is a log line. A broken tomorrow is not."""
    result = result or {}
    subject = (result.get('subject') or '').lower()
    if 'nobody double-checked' in subject:
        return True
    if 'would not write' in subject:
        return True
    if 'need a look' in subject:
        return True
    if _fixer_crashed(result):
        return True
    return False


def dress_rehearsal_why(result):
    result = result or {}
    subject = (result.get('subject') or '').lower()
    if 'nobody double-checked' in subject:
        return ('Nobody re-read tomorrow\'s letters, so a bad one could '
                'ship.')
    if 'would not write' in subject:
        return 'A family would get nothing tomorrow.'
    if 'need a look' in subject:
        return 'A tomorrow letter would go out with a real problem.'
    if _fixer_crashed(result):
        return ('The fixer that cleans tomorrow\'s letters crashed. '
                'That is a bug, not a quiet night.')
    return 'Tomorrow\'s practice run found something that needs you.'
