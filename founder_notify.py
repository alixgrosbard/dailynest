"""Whether a founder ops email should actually send.

Quiet is the new default. Unknown kinds still email — a brand-new alarm
must never be swallowed because nobody added it to a list.

Rollback = revert this module and the call sites. There is no flag.
"""

import html
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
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
ADMIN_URL = 'https://app.notion.com/p/3d94f2f99ec581a7a7e0c199a26c41e4'
# Leave a 15-minute safety margin before the provider's 24-hour idempotency
# horizon, matching the founder-ops queue.
ACCOUNT_ALERT_RETRY_HOURS = 23.75
# A lifecycle 'sent' result records provider acceptance, not delivery.
_RECOVERY_SUBMITTED_ACTION = (
    'DailyNest requested the customer reminder. Delivery is unconfirmed.')
_RECOVERY_SUBMITTED_NEXT = (
    'Delivery has not been confirmed. This notice does not establish '
    'that the customer needs a follow-up.')
_RECOVERY_UNKNOWN_ACTION = (
    'We could not confirm whether the reminder went out. DailyNest kept the '
    'customer reminder closed so it would not send twice.')
_RECOVERY_SUPPRESSED_ACTION = (
    'The email service blocked the customer reminder. DailyNest kept it closed '
    'and will not send it again automatically.')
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


def _account_access_evidence(db, user):
    """Account-only metadata SELECTs; no token values, URLs or provider calls."""
    from gmail_renewal_customer_tracker import _begin_consistent_read
    uid = user['id']
    def read(conn, sql):
        cursor = conn.execute(sql, (uid,))
        keys = [column[0] for column in cursor.description]
        return [dict(zip(keys, row)) for row in cursor.fetchall()]
    with db._connection() as conn:
        _begin_consistent_read(conn, 'postgres' if getattr(db, 'dsn', None) else 'sqlite')
        sends = read(conn, """SELECT campaign,step,episode_id,send_status,
            provider_message_id,created_at FROM lifecycle_sends WHERE user_id=?
            AND campaign IN ('gmail_renewal','gmail_renewal_recovery',
            'gmail_renewal_personal_help','reconnect','gmail_access_reservation')
            ORDER BY created_at, campaign, step""")
        events = read(conn, """SELECT e.resend_message_id,e.user_id,e.recipient_email,
            e.event_type,e.occurred_at FROM email_events e WHERE EXISTS
            (SELECT 1 FROM lifecycle_sends s WHERE s.user_id=?
             AND s.provider_message_id=e.resend_message_id)""")
        completed = read(conn, """SELECT expiry_date,consent_completed_at
            FROM gmail_renewal_outreach WHERE user_id=?""")
        # Keep the two completion tables independent, with the same account bind.
        cursor = conn.execute('SELECT expiry_date,consent_completed_at FROM gmail_renewal_cycles WHERE user_id=?', (uid,))
        completed += [dict(zip(('expiry_date','consent_completed_at'), row)) for row in cursor.fetchall()]
    return sends, events, completed


def _established_recovery_plan(db, user, now):
    """Explain this account's actual writers without executing their send paths."""
    import lifecycle
    import gmail_access_delivery as delivery
    import gmail_renewal_outreach as renewal
    from gmail_renewal_customer_tracker import _event_matches_account
    user = db.get_user(user['id'])
    if not user:
        raise ValueError('account unavailable')
    sends, events, completed = _account_access_evidence(db, user)
    event = delivery.timestamp(user.get('reauth_required_at'))
    episode = str(user.get('reauth_required_at') or '')
    if not event:
        return ('Current disconnect episode is unverified. DailyNest operations must '
                'review the account before any recovery action; no send is promised.')
    try:
        zone = ZoneInfo(user.get('timezone') or '')
        zone_note = ''
    except (ValueError, KeyError):
        # These legacy writers explicitly use New York for absent/invalid zones.
        zone = _ET
        zone_note = ' Legacy timing uses its New York fallback; the account timezone needs review.'
    local = now.astimezone(zone)
    lines = []
    mail = [s for s in sends if s['campaign'] != delivery.CAMPAIGN]
    if not mail:
        lines.append('No prior access-email receipt recorded.')
    labels = {'gmail_renewal':'preventive renewal', 'gmail_renewal_recovery':'renewal recovery',
              'gmail_renewal_personal_help':'personal help', 'reconnect':'legacy reconnect'}
    for row in mail:
        accepted = row.get('send_status') == 'sent' and bool(row.get('provider_message_id'))
        matched = [e for e in events if e.get('resend_message_id') == row.get('provider_message_id')
                   and row.get('provider_message_id') and _event_matches_account(e,user['id'],user.get('email'))
                   and delivery.timestamp(e.get('occurred_at')) is not None
                   and delivery.timestamp(e['occurred_at']) <= now]
        delivered = any(e.get('event_type') == 'email.delivered' for e in matched)
        failed = sorted({str(e['event_type']) for e in matched if e.get('event_type') in ('email.failed','email.bounced','email.complained')})
        opened = sum(e.get('event_type') == 'email.opened' for e in matched)
        clicked = sum(e.get('event_type') == 'email.clicked' for e in matched)
        at = delivery.timestamp(row.get('created_at'))
        when = _et_stamp(at) if at else 'time unverified'
        proof = 'provider accepted' if accepted else f"{row.get('send_status') or 'unknown'} record; provider acceptance unconfirmed"
        lines.append(f"Previous access message: {labels[row['campaign']]} {row['step']} at {when}; {proof}; "
                     f"{'delivery confirmed' if delivered else 'delivery unmeasured'}; "
                     f"reported opens: {opened or 'unmeasured'}; reported link clicks: {clicked or 'unmeasured'}."
                     + (f" Failure evidence: {', '.join(failed)}." if failed else ''))
    if any(s['campaign']=='reconnect' and s.get('send_status')=='sent' and not s.get('provider_message_id') for s in mail):
        lines.append('A Gmail reconnect reminder was submitted according to the legacy record; delivery is unconfirmed.')
    current = [s for s in mail if s['campaign'] in ('gmail_renewal_recovery','gmail_renewal_personal_help','reconnect')
               and str(s.get('episode_id') or '') == (str(user.get('reconnect_episode_id') or episode) if s['campaign']=='reconnect' else episode)
               and delivery.timestamp(s.get('created_at')) and event <= delivery.timestamp(s['created_at']) <= now]
    accepted = sum(s.get('send_status') == 'sent' and bool(s.get('provider_message_id')) for s in current)
    lines.append(f'Provider-accepted reconnect messages for this disconnect episode: {accepted}.' if accepted else
                 'No provider-accepted reconnect for this disconnect episode.')
    expiry = event.astimezone(zone).date().isoformat()
    callbacks = [delivery.timestamp(c.get('consent_completed_at')) for c in completed if str(c.get('expiry_date'))==expiry]
    callbacks = [c for c in callbacks if c and event <= c <= now]
    lines.append('Bound completion recorded for this disconnect episode at '+_et_stamp(max(callbacks))+'.' if callbacks else
                 'No bound completion recorded for this disconnect episode. Opens and clicks do not prove completion.')
    owned = renewal.owns_recovery(db,user)
    if owned:
        lines.append('Renewal recovery owns this account; legacy automatic reconnect is suppressed.')
        base = local.date() + timedelta(days=bool(local.hour > 10 or local.hour==10 and local.minute >= renewal.SEND_MINUTE_LIMIT))
        state = renewal._recovery_state(db,user,base,now)
        holds = [state['hold_reason']] if state['hold_reason'] else []
        shared = next((s for s in sends if s['campaign']==delivery.CAMPAIGN),None)
        if shared and shared['send_status'] in ('claimed','unknown'):
            holds.append('access_reservation_needs_review')
        # The real writer claims this same account-wide slot after its preview.
        with db._connection() as conn:
            guard = delivery.history_hold(delivery.access_history(conn,user['id']),now)
        if guard:
            holds.append(guard)
        if holds:
            lines.append('Next recovery held: '+', '.join(dict.fromkeys(holds))+'.')
        elif state['stage']:
            day = renewal.next_business_day(max(base,state['due']))
            at = datetime.combine(day,datetime.min.time().replace(hour=10),zone)
            lines.append(f"Next conditional renewal recovery {state['stage']}: {_et_stamp(at)}, "
                         '10:00 through 10:09 recipient local time on an allowed business day; not a scheduled send. Fresh checks run at send time.')
        else:
            lines.append('No further automatic recovery stage is currently due.')
    else:
        reason = 'service_not_active' if not db.has_continuing_service_for_outreach(user['id']) else 'automation_disabled_or_identity_not_owned'
        lines.append('Renewal recovery does not own this account: '+reason+'.')
        money = lifecycle.money_protection_enabled()
        from email_service import reauth_rescue_enabled, reauth_rescue_allows
        enabled = money or reauth_rescue_enabled() and reauth_rescue_allows(user.get('email'))
        legacy_stamp = delivery.timestamp(user.get('reauth_email_sent_at'))
        if legacy_stamp and legacy_stamp >= event and not money:
            lines.append('A Gmail reconnect reminder was submitted according to the legacy timestamp; delivery is unconfirmed. Automatic reminders have stopped.')
        elif not enabled:
            lines.append('Legacy reconnect route held: disabled or this account is outside its named list.')
        elif lifecycle._inactive(user) or lifecycle._non_gmail_waitlist_opt_out(db,user):
            lines.append('Legacy reconnect route held: inactive account or non-Gmail opt-out.')
        elif any(s.get('send_status') in ('claimed','unknown','suppressed') or s.get('send_status')=='sent' and not s.get('provider_message_id') for s in current):
            lines.append('A Gmail reconnect reminder was submitted or claimed; delivery is unconfirmed. Legacy reconnect route needs receipt review.')
        else:
            step = lifecycle.next_reconnect_step(db,user,now=now.replace(tzinfo=None)) if money else 1
            if step is None:
                lines.append('Legacy reconnect route is waiting on its existing sequence delay or has stopped; no immediate send is promised.')
            else:
                day = local.date()+timedelta(days=local.hour>=12)
                at = datetime.combine(day,datetime.min.time().replace(hour=10),zone)
                lines.append(f"Legacy reconnect route: conditional reminder {step}, earliest eligible window {_et_stamp(at)}; "
                             '10:00 through 11:59 recipient local time, including weekends; not a scheduled send. Fresh route and suppression checks still apply.'+zone_note)
    lines.append('DailyNest operations owns internal follow-up: verify the next allowed attempt and its delivery, or review the stated hold. This alert requests no founder action.')
    return ' '.join(lines)


def recovery_plan(db, user, status, *, now=None):
    """Snapshot the recovery history and the currently enabled next action."""
    uid = user.get('id')
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)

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
            history = ('The first and second Gmail setup reminders were submitted; '
                       'automatic setup reminders have stopped.')
        elif history is None and sent[0]:
            history = 'The first Gmail setup reminder was submitted.'
        if history:
            if enabled and sent[0] and not sent[1]:
                history += ' The second reminder remains due if Gmail is still not connected.'
            elif not enabled and sent[0] and not sent[1]:
                history += ' Further Gmail setup reminders are disabled.'
            elif history.endswith('needs attention.'):
                history += (' DailyNest will retry it.' if enabled else
                            ' Further Gmail setup reminders are disabled.')
            if any(sent):
                history += ' Delivery is unconfirmed for submitted reminders.'
            return history
        if enabled:
            return ('Gmail setup reminders are enabled. The first reminder is '
                    'due after two hours; no reminder has been submitted yet.')
        return 'Gmail setup reminders are disabled. No recovery email has been submitted.'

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
            history = f'A {label.lower()} reminder was submitted.'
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
            history = f'The first, second, and final {label.lower()} reminders were submitted.'
        elif history is None and sent[1]:
            history = f'The first and second {label.lower()} reminders were submitted.'
        elif history is None and sent[0]:
            history = f'The first {label.lower()} reminder was submitted.'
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
            if any(sent) or (not money_on and user.get('reauth_email_sent_at')):
                history += ' Delivery is unconfirmed for submitted reminders.'
            return history if terminal else history + ' ' + policy
        return policy + f' No {label.lower()} reminder has been submitted yet.'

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
            return _established_recovery_plan(db, user, now)
        except Exception:
            return ('DailyNest could not verify this account recovery history or eligibility. '
                    'DailyNest operations must review it; no automatic send is promised.')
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
        # The lifecycle ledger calls provider acceptance 'sent'. Keep that
        # storage contract and the existing dedup identity, but do not present
        # it as delivery evidence to the founder. Frozen queued bodies remain
        # unchanged in _deliver.
        label = {'sent': 'submitted', 'unknown': 'not confirmed',
                 'suppressed': 'blocked'}.get(
                     result,
                     'could not be delivered' if p.get('delivery_status') else 'failed')
        subject = f"DailyNest: {step} {label} for {email}"
        reported_result = 'submitted' if result == 'sent' else label
        happened = f"The {step} for {email} was {reported_result}."
        if p.get('customer_subject'):
            happened += f" Customer subject: {p['customer_subject']}."
        did = (_RECOVERY_SUBMITTED_ACTION if result == 'sent' else
               _RECOVERY_UNKNOWN_ACTION if result == 'unknown' else
               _RECOVERY_SUPPRESSED_ACTION if result == 'suppressed' else
               p.get('action') or 'DailyNest kept the customer recovery record unchanged.')
        next_step = (_RECOVERY_SUBMITTED_NEXT if result == 'sent' else
                     'Review the email result before taking any customer action.'
                     if result in ('unknown', 'suppressed') else
                     p.get('next_step') or 'Review the account in Admin.')
        title = 'Gmail recovery'
        extra = [('Customer subject', p.get('customer_subject') or 'unknown')]
        if p.get('delivery_status'):
            extra.append(('Email status', {
                'unknown': 'We could not confirm whether it went out.',
                'suppressed': 'The email service blocked it.',
                'bounced': 'The email service reported that it did not reach the customer.',
                'failed': 'The email service reported that it did not reach the customer.',
            }.get(p.get('delivery_status'), 'Needs review.')))
    followup_label = 'Internal follow-up' if p.get('followup_owner') else 'What you need to do'
    lines = [
        f"What happened: {happened}",
        f"What DailyNest did: {did}",
        f"Gmail status: {status_label}",
        f"Customer email: {email}",
        f"When: {when}",
        f"{followup_label}: {next_step}",
        f"Work record: {ADMIN_URL}",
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
            ('When', when), (followup_label, next_step),
        ) + tuple(extra))
    html_body = (
        '<div style="font-family:-apple-system,Segoe UI,sans-serif;padding:20px;max-width:560px">'
        f'<p style="font-size:12px;font-weight:800;letter-spacing:2px;text-transform:uppercase;'
        f'color:#E8726A;margin:0 0 10px">{_safe(title)}</p>'
        f'<h2 style="margin:0 0 18px;font-size:22px;color:#1A1A1F">{_safe(subject)}</h2>'
        f'<table style="font-size:15px;color:#2A2A33;border-collapse:collapse">{rows}</table>'
        f'<p style="margin-top:20px"><a href="{_safe(ADMIN_URL)}">Open work record</a></p></div>'
    )
    return subject, html_body, text


def _payload_json(payload):
    return json.dumps(payload or {}, sort_keys=True, separators=(',', ':'))


def _parse_utc(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except Exception:
        return None
    if parsed.tzinfo is not None:
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _mark_retry_expired(db, row, payload, now):
    retry_until = _parse_utc(payload.get('retry_until'))
    marker = str(row.get('suppression_reason') or '')
    if retry_until is None:
        if marker.startswith('retry_until:'):
            retry_until = _parse_utc(marker.split(':', 1)[1])
    status = row.get('send_status') or ''
    if status == 'claimed':
        claimed_at = _parse_utc(row.get('created_at'))
        if claimed_at and (now - claimed_at).total_seconds() < 15 * 60:
            return False
    if retry_until is None and not marker.startswith('retry_until:') and not all(
            payload.get(key) for key in ('_recipient', '_subject', '_html_body', '_text_body')):
        if status in {'queued', 'failed', 'claimed'}:
            with db._connection() as conn:
                cursor = conn.execute(
                    "UPDATE lifecycle_sends SET send_status = ?, suppression_reason = ? "
                    "WHERE user_id = ? AND campaign = ? AND step = ? AND episode_id = ? "
                    "AND send_status = ? AND COALESCE(created_at, '') = ?",
                    ('needs_attention', 'retry_window_unverified', row.get('user_id'),
                     ACCOUNT_ALERT_CAMPAIGN, row.get('step'), row.get('episode_id') or '',
                     status, row.get('created_at') or ''))
                conn.commit()
                return cursor.rowcount == 1
        return status == 'needs_attention'
    if retry_until is None:
        # A legacy row without a persisted deadline cannot establish the age
        # of the original request from mutable created_at. Stop safely.
        if status in {'queued', 'failed', 'claimed'}:
            with db._connection() as conn:
                cursor = conn.execute(
                    "UPDATE lifecycle_sends SET send_status = ?, suppression_reason = ? "
                    "WHERE user_id = ? AND campaign = ? AND step = ? AND episode_id = ? "
                    "AND send_status = ? AND COALESCE(created_at, '') = ?",
                    ('needs_attention', 'retry_window_unverified', row.get('user_id'),
                     ACCOUNT_ALERT_CAMPAIGN, row.get('step'), row.get('episode_id') or '',
                     status, row.get('created_at') or ''))
                conn.commit()
                return cursor.rowcount == 1
        return status == 'needs_attention'
    if now < retry_until:
        return False
    if status not in {'queued', 'failed', 'claimed'}:
        return status == 'needs_attention'
    with db._connection() as conn:
        cursor = conn.execute(
            "UPDATE lifecycle_sends SET send_status = ?, suppression_reason = ? "
            "WHERE user_id = ? AND campaign = ? AND step = ? AND episode_id = ? "
            "AND send_status = ? AND COALESCE(created_at, '') = ?",
            ('needs_attention', 'retry_window_expired', row.get('user_id'),
             ACCOUNT_ALERT_CAMPAIGN, row.get('step'), row.get('episode_id') or '',
             status, row.get('created_at') or ''))
        conn.commit()
        return cursor.rowcount == 1


def _deliver(db, row, sender=None):
    from recovery_delivery import (persist_send_status, provider_message_id,
                                   send_exception_status, send_result_status)
    try:
        payload = json.loads(row.get('eligibility') or '{}')
    except Exception:
        payload = {}
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
    now_dt = _parse_utc(now)
    if _mark_retry_expired(db, row, payload, now_dt):
        return 'needs_attention'
    claim_marker = row.get('suppression_reason') or None
    # Reclaim queued/failed rows atomically through the existing CAS ledger.
    claimed = db.insert_lifecycle_send(
        id=str(uuid.uuid4()), user_id=row['user_id'], campaign=ACCOUNT_ALERT_CAMPAIGN,
        step=row['step'], trigger=row.get('trigger'),
        template_version='account-alerts-1', eligibility=row.get('eligibility'),
        suppression_reason=claim_marker,
        send_status='claimed', episode_id=row.get('episode_id') or '', created_at=now)
    if not claimed:
        return 'duplicate'
    subject, html_body, text_body = build_account_alert(payload)
    subject = payload.get('_subject') or subject
    html_body = payload.get('_html_body') or html_body
    text_body = payload.get('_text_body') or text_body
    sender = sender or _default_sender
    try:
        send_kwargs = {
            'to': payload.get('_recipient') or
                  os.environ.get('ADMIN_ALERT_EMAIL', 'alixgrosbard@gmail.com'),
            'subject': subject, 'html_body': html_body, 'text_body': text_body,
            'idempotency_key':
                f"founder:{row['user_id']}:{row['step']}:{row.get('episode_id') or ''}",
        }
        if payload.get('_from_email'):
            send_kwargs['from_email'] = payload['_from_email']
        if payload.get('_from_name'):
            send_kwargs['from_name'] = payload['_from_name']
        if payload.get('_reply_to'):
            send_kwargs['reply_to'] = payload['_reply_to']
        result = sender(**send_kwargs)
        provider_id = provider_message_id(result)
        if send_result_status(result) == 'suppressed':
            persist_send_status(
                db, user_id=row['user_id'], campaign=ACCOUNT_ALERT_CAMPAIGN,
                step=row['step'], episode_id=row.get('episode_id') or '',
                send_status='suppressed', provider_message_id=provider_id,
                expected_created_at=now)
            return 'suppressed'
        if not provider_id:
            persist_send_status(
                db, user_id=row['user_id'], campaign=ACCOUNT_ALERT_CAMPAIGN,
                step=row['step'], episode_id=row.get('episode_id') or '',
                send_status='unknown', expected_created_at=now)
            return 'unknown'
        persisted = persist_send_status(
            db, user_id=row['user_id'], campaign=ACCOUNT_ALERT_CAMPAIGN,
            step=row['step'], episode_id=row.get('episode_id') or '',
            send_status='sent', provider_message_id=provider_id,
            expected_created_at=now)
        return 'sent' if persisted else 'unknown'
    except Exception as exc:
        status = send_exception_status(exc, ambiguous_unknown=False)
        persist_send_status(
            db, user_id=row['user_id'], campaign=ACCOUNT_ALERT_CAMPAIGN,
            step=row['step'], episode_id=row.get('episode_id') or '',
            send_status=status, expected_created_at=now)
        print(f'[founder-notify] account alert failed: {exc}')
        return status


def _default_sender(**kwargs):
    from email_service import send_email
    kwargs.setdefault('retry_max_wait_seconds', 10)
    return send_email(**kwargs)


def enqueue_account_alert(db, payload, *, step, episode_id, trigger, sender=None,
                          deliver=True):
    """Persist one frozen founder alert and optionally deliver it now."""
    payload = dict(payload or {})
    payload.setdefault('occurred_at_et', _et_stamp())
    payload.setdefault(
        'retry_until',
        (datetime.now(timezone.utc) + timedelta(hours=ACCOUNT_ALERT_RETRY_HOURS)).isoformat(),
    )
    subject, html_body, text_body = build_account_alert(payload)
    payload.setdefault('_recipient', os.environ.get('ADMIN_ALERT_EMAIL',
                                                    'alixgrosbard@gmail.com'))
    payload.setdefault('_from_email', os.environ.get('FROM_EMAIL',
                                                     'digest@dailynest.io'))
    payload.setdefault('_from_name', os.environ.get('FROM_NAME', 'DailyNest'))
    payload.setdefault('_reply_to', os.environ.get('FOUNDER_REPLY_TO', 'hi@dailynest.io'))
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
    if not deliver:
        return 'queued'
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
        'action': action or recovery_plan(db, user, status),
        'next_step': ('DailyNest operations: ' + (next_step or 'Review account-specific holds and verify the next allowed recovery attempt and delivery.') + ' No founder action is requested.' if status == 'established_disconnected' else next_step),
        'followup_owner': 'DailyNest operations' if status == 'established_disconnected' else None,
    }
    return enqueue_account_alert(db, payload, step='gmail_status',
                                 episode_id=str(episode_id), trigger='gmail_status',
                                 sender=sender)


def queue_recovery_alert(db, user, *, recovery_step, subject, result='sent',
                         next_step=None, now=None, sender=None, event_step=None,
                         delivery_status=None, provider_message_id=None,
                         delivery_event_type=None, delivery_event_key=None,
                         action=None, deliver=True):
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
        'action': (action or (_RECOVERY_SUBMITTED_ACTION if result == 'sent'
                   else 'The customer recovery email failed; it remains eligible for retry.')),
        'next_step': (_RECOVERY_SUBMITTED_NEXT if result == 'sent' else
                      next_step or 'Check the provider error and retry the customer send.'),
        'occurred_at_et': _et_stamp(now),
    }
    if delivery_status:
        payload.update({
            'delivery_status': delivery_status,
            'provider_message_id': provider_message_id,
            'delivery_event_type': delivery_event_type,
            'delivery_event_key': delivery_event_key,
        })
    suffix = {'sent': 'sent', 'unknown': 'unknown',
              'suppressed': 'suppressed'}.get(result, 'failed')
    return enqueue_account_alert(db, payload, step=f'recovery_{event_step}_{suffix}',
                                 episode_id=str(user.get('reconnect_episode_id') or 'signup'),
                                 trigger='customer_recovery_result', sender=sender,
                                 deliver=deliver)


def queue_delivery_failure_alert(db, row, evidence, event_key):
    """Queue one founder notice for one confirmed provider terminal failure."""
    user = dict(db.get_user(row.get('user_id')) or {
        'id': row.get('user_id'), 'email': evidence.get('recipient_email') or ''})
    # Keep the material notice tied to the address that the provider actually
    # reported, even if the account email changed after this send.
    if evidence.get('recipient_email'):
        user['email'] = evidence['recipient_email']
    status = evidence.get('status') or 'failed'
    campaign = row.get('campaign') or 'recovery'
    raw_step = str(row.get('step') or 'reminder')
    number = raw_step.rsplit('_', 1)[-1] if raw_step.rsplit('_', 1)[-1].isdigit() else ''
    family = 'Gmail reconnect' if campaign == 'reconnect' else 'Gmail setup'
    step = f"{family} reminder {number}".strip()
    result = status if status in ('unknown', 'suppressed') else 'failed'
    return queue_recovery_alert(
        db, user, recovery_step=f'{step} email',
        subject=f'{step} email', result=result,
        next_step=('Review the email result before deciding whether the '
                   'customer needs personal help.'),
        action=({
            'unknown': 'We could not confirm whether the reminder went out. '
                       'DailyNest did not send it again automatically.',
            'suppressed': 'The email service blocked the reminder. DailyNest '
                          'did not send it again automatically.',
        }.get(status) or
                'The email service reported that this reminder did not reach '
                'the customer. DailyNest did not send it again automatically.'),
        event_step=(f"{row.get('campaign')}_{row.get('step')}_delivery_"
                    f"{status}_{event_key}"),
        delivery_status=status,
        provider_message_id=evidence.get('provider_message_id'),
        delivery_event_type=evidence.get('event_type'),
        delivery_event_key=event_key, deliver=False)


def process_account_alert_retries(db, sender=None):
    try:
        from recovery_delivery import reconcile_customer_deliveries
        reconcile_customer_deliveries(db, queue_failure=True)
    except Exception as exc:
        # A missing webhook read must remain unknown; it must not block
        # retries for founder notices already queued.
        print(f'[founder-notify] delivery reconciliation unavailable: {exc}')
    rows = db.list_lifecycle_sends_for_campaign(
        ACCOUNT_ALERT_CAMPAIGN, statuses=('queued', 'failed', 'claimed'))
    counts = {}
    for row in rows:
        out = _deliver(db, row, sender=sender)
        counts[out] = counts.get(out, 0) + 1
    return counts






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
