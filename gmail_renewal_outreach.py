"""Daily, account-local Gmail renewal outreach and read-only send preview.

All new customer sends are dark by default. Email 2 and Email 3 require their
own copy approvals. A reported open or button visit never proves renewal.
"""

import os
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from gmail_renewal_tracking import six_month_date


CAMPAIGN = 'gmail_renewal'
SEND_MINUTE_LIMIT = 10


def _enabled(name):
    return (os.environ.get(name) or '').strip().lower() in ('1', 'true', 'yes', 'on')


def auto_send_enabled():
    """Founder-owned kill switch, default off. Sunset after pilot sign-off."""
    return _enabled('GMAIL_RENEWAL_AUTO_SEND_ENABLED')


def stage_approved(stage):
    if stage == 1:
        return True  # Alix approved the Oct 9 copy.
    # Email 2/3 copy approval gates. Sunset after Alix approves both drafts
    # and the first follow-up cohort is verified in Resend and Gmail.
    names = {2: 'GMAIL_RENEWAL_EMAIL_2_APPROVED',
             3: 'GMAIL_RENEWAL_EMAIL_3_APPROVED'}
    return _enabled(names[stage])


def _nth_weekday(year, month, weekday, number):
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (number - 1))


def _last_weekday(year, month, weekday):
    following = date(year + (month == 12), month % 12 + 1, 1)
    last = following - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def _observed(day):
    if day.weekday() == 5:
        return day - timedelta(days=1)
    if day.weekday() == 6:
        return day + timedelta(days=1)
    return day


def _us_holidays(year):
    # Federal holidays, including observed days crossing a year boundary.
    days = set()
    for y in (year - 1, year, year + 1):
        days.update((_observed(date(y, 1, 1)),
                     _nth_weekday(y, 1, 0, 3),
                     _nth_weekday(y, 2, 0, 3),
                     _last_weekday(y, 5, 0),
                     _observed(date(y, 6, 19)),
                     _observed(date(y, 7, 4)),
                     _nth_weekday(y, 9, 0, 1),
                     _nth_weekday(y, 10, 0, 2),
                     _observed(date(y, 11, 11)),
                     _nth_weekday(y, 11, 3, 4),
                     _observed(date(y, 12, 25))))
    return {day for day in days if day.year == year}


def previous_business_day(day):
    extra = set()
    # Founder-managed additions for local school and customer-region holidays.
    # Invalid configuration holds the whole campaign rather than mailing on
    # a date that may be a holiday. Keep this list current before enabling.
    for raw in (os.environ.get('GMAIL_RENEWAL_NO_SEND_DATES') or '').split(','):
        if raw.strip():
            extra.add(date.fromisoformat(raw.strip()))
    while day.weekday() >= 5 or day in _us_holidays(day.year) or day in extra:
        day -= timedelta(days=1)
    return day


def _send_day(expiry, stage):
    return previous_business_day(expiry - timedelta(days={1: 27, 2: 14, 3: 2}[stage]))


def _first_name(user):
    raw = (user.get('display_name') or '').strip()
    first = raw.split()[0] if raw else ''
    local = (user.get('email') or '').split('@')[0]
    return first if first and first.lower() != local.lower() and not any(
        c.isdigit() or c in '._' for c in first) else 'there'


def _child_name(db, user_id):
    children = [str(c.get('name') or '').strip() for c in db.get_user_children(user_id)]
    children = [c for c in children if c]
    return children[0] if len(children) == 1 else ''


def _deadline_for(user, cycles, target_day):
    user_cycles = [c for c in cycles if c['user_id'] == user['id']]
    relevant = [c for c in user_cycles
                if date.fromisoformat(str(c['expiry_date'])) >= target_day]
    if relevant:
        return date.fromisoformat(min(relevant, key=lambda c: c['expiry_date'])['expiry_date']), 'google_notice'
    # Signup is only a first-cycle estimate. Once that date has passed, wait
    # for a verified Google notice rather than guessing about ongoing access.
    if user_cycles or not user.get('created_at'):
        return None, None
    projected = six_month_date(user['created_at'])
    return (projected, 'signup_estimate') if projected >= target_day else (None, None)


def _reason(db, user, expiry, stage, now):
    record = db.get_lifecycle_send(user['id'], CAMPAIGN,
                                   f'email_{stage}', expiry.isoformat())
    if record and record.get('send_status') == 'sent':
        return ('already_sent' if record.get('provider_message_id')
                else 'send_needs_review')
    if record and record.get('send_status') in ('unknown', 'claimed', 'suppressed'):
        return 'send_needs_review'
    if not stage_approved(stage):
        return 'copy_not_approved'
    if not auto_send_enabled():
        return 'automation_disabled'
    if not user.get('email') or not user.get('timezone'):
        return 'missing_email_or_timezone'
    try:
        ZoneInfo(user['timezone'])
    except ZoneInfoNotFoundError:
        return 'invalid_timezone'
    if (not user.get('is_active') or not user.get('onboarding_complete')
            or not user.get('google_id') or
            str(user.get('google_id')).startswith('pending:')):
        return 'inactive_or_not_onboarded'
    if user.get('email_unsubscribed_at') or db.is_email_suppressed(user['email']):
        return 'opted_out_or_suppressed'
    if user.get('reauth_required_at') or user.get('digests_stopped_at'):
        return 'gmail_disconnected_or_service_stopped'
    tokens = db.get_user_tokens(user['id'])
    if not tokens or not tokens.get('refresh_token'):
        return 'gmail_not_connected'
    if not db.has_continuing_service_for_outreach(user['id']):
        return 'service_not_active'
    last = db.get_last_delivered_digest_snapshot(user['id'])
    if not last or not last.get('sent_at'):
        return 'no_delivered_briefing'
    try:
        sent_at = datetime.fromisoformat(str(last['sent_at']).replace('Z', '+00:00'))
        if sent_at.tzinfo is None:
            sent_at = sent_at.replace(tzinfo=timezone.utc)
        if now - sent_at.astimezone(timezone.utc) > timedelta(days=30):
            return 'no_recent_delivered_briefing'
    except (TypeError, ValueError):
        return 'unreadable_briefing_time'
    notice = db.get_gmail_renewal_cycle(user['id'], expiry.isoformat())
    outreach = db.get_gmail_renewal_outreach(user['id'], expiry.isoformat())
    if (notice and notice.get('consent_completed_at') or
            outreach and outreach.get('consent_completed_at')):
        return 'renewal_completed'
    if stage > 1:
        first = db.get_lifecycle_send(user['id'], CAMPAIGN, 'email_1', expiry.isoformat())
        if not first or first.get('send_status') != 'sent':
            return 'first_email_not_sent'
    return ''


def preview_renewal_sends(db, target_day, *, now=None):
    """Read-only local-date preview for the founder report. No signed URLs."""
    if isinstance(target_day, str):
        target_day = date.fromisoformat(target_day)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cycles = db.list_gmail_renewal_cycles()
    rows = []
    for user in db.get_active_users():
        try:
            expiry, source = _deadline_for(user, cycles, target_day)
            if not expiry:
                continue
            tz = ZoneInfo(user['timezone']) if user.get('timezone') else None
            for stage in (1, 2, 3):
                if _send_day(expiry, stage) != target_day:
                    continue
                local_at = datetime(target_day.year, target_day.month, target_day.day,
                                    10, 0, tzinfo=tz).isoformat() if tz else None
                reason = _reason(db, user, expiry, stage, now)
                engagement = db.gmail_renewal_engagement(user['id'], expiry.isoformat())
                notice = db.get_gmail_renewal_cycle(user['id'], expiry.isoformat())
                outreach = db.get_gmail_renewal_outreach(user['id'], expiry.isoformat())
                send_record = db.get_lifecycle_send(user['id'], CAMPAIGN,
                    f'email_{stage}', expiry.isoformat())
                completed = bool((notice or {}).get('consent_completed_at') or
                                 (outreach or {}).get('consent_completed_at'))
                rows.append({
                    'user_id': user['id'], 'customer_name': user.get('display_name') or '',
                    'email': user.get('email') or '', 'stage': stage,
                    'local_send_at': local_at, 'timezone': user.get('timezone'),
                    'status': 'planned' if not reason else ('sent' if reason == 'already_sent' else 'held'),
                    'hold_reason': reason or None, 'deadline': expiry.isoformat(),
                    'deadline_source': source,
                    'send_recorded_at': (send_record or {}).get('created_at'),
                    'opened': engagement['opened'] if outreach or notice else None,
                    'clicked': engagement['clicked'] if outreach or notice else None,
                    'fresh_google_consent': completed if outreach or notice else None,
                })
        except Exception as exc:
            # Fail closed. The report keeps the affected account visible.
            rows.append({'user_id': user.get('id'), 'customer_name': user.get('display_name') or '',
                         'email': user.get('email') or '', 'stage': None,
                         'local_send_at': None, 'timezone': user.get('timezone'),
                         'status': 'held', 'hold_reason': f'eligibility_error:{type(exc).__name__}',
                         'opened': None, 'clicked': None, 'fresh_google_consent': None})
    return sorted(rows, key=lambda row: (row['local_send_at'] or '', row['email']))


def send_due_renewals(db=None, *, now=None):
    """Send only inside each customer's local 10:00-10:09 window.

    This is called by the minute scheduler. Every account is rechecked just
    before send; a missed window is skipped, never made up later.
    """
    if not auto_send_enabled():
        return {'sent': 0, 'held': 0, 'enabled': False}
    if db is None:
        from database import Database
        db = Database()
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    sent = held = 0
    # A UTC instant can be yesterday/tomorrow in the customer's own zone.
    local_dates = set()
    for candidate in db.get_active_users():
        try:
            local_dates.add(now.astimezone(ZoneInfo(candidate['timezone'])).date())
        except (KeyError, TypeError, ZoneInfoNotFoundError):
            continue
    planned = [row for day in local_dates
               for row in preview_renewal_sends(db, day, now=now)]
    for row in planned:
        tz_name = row.get('timezone')
        try:
            if not tz_name:
                continue
            local_now = now.astimezone(ZoneInfo(tz_name))
        except ZoneInfoNotFoundError:
            continue
        if (local_now.date().isoformat() != (row.get('local_send_at') or '')[:10]
                or local_now.hour != 10 or local_now.minute >= SEND_MINUTE_LIMIT):
            continue
        user = db.get_user(row['user_id'])
        if not user:
            held += 1
            continue
        if row['status'] != 'planned':
            held += 1
            continue
        # Recheck at the call site so report and send share the gate.
        expiry = date.fromisoformat(row['deadline'])
        claim_time = None
        try:
            reason = _reason(db, db.get_user(user['id']), expiry, row['stage'], now)
            if reason:
                held += 1
                continue
            if not db.create_gmail_renewal_outreach(user['id'], row['deadline']):
                held += 1
                continue
            claim_time = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
            claimed = db.insert_lifecycle_send(
                id=str(uuid.uuid4()), user_id=user['id'], campaign=CAMPAIGN,
                step=f"email_{row['stage']}", episode_id=row['deadline'],
                trigger='automatic_10am_local', template_version='oct9_v1',
                eligibility=row['deadline_source'], send_status='claimed',
                created_at=claim_time)
            if not claimed:
                held += 1
                continue
            from email_service import (build_gmail_renewal_outreach_email,
                                       send_customer_email, signed_unsubscribe_url)
            message = build_gmail_renewal_outreach_email(
                user['id'], row['stage'], _first_name(user),
                _child_name(db, user['id']), row['deadline'])
            receipt = send_customer_email(
                to=user['email'], subject=message['subject'],
                html_body=message['html'], text_body=message['text'],
                unsubscribe_url=signed_unsubscribe_url(user['id']),
                user_id=user['id'], suppressible=True,
                from_email='digest@dailynest.io', from_name='DailyNest',
                reply_to='hi@dailynest.io',
                idempotency_key=f"gmail-renewal:{user['id']}:{row['deadline']}:email-{row['stage']}")
            message_id = receipt.get('id') if isinstance(receipt, dict) else None
            status = 'sent' if message_id else 'unknown'
            if receipt and isinstance(receipt, dict) and receipt.get('skipped'):
                status = 'suppressed'
            saved = db.update_lifecycle_send_status(user['id'], CAMPAIGN,
                f"email_{row['stage']}", row['deadline'], status,
                provider_message_id=message_id, expected_created_at=claim_time)
            readback = db.get_lifecycle_send(user['id'], CAMPAIGN,
                f"email_{row['stage']}", row['deadline'])
            confirmed = bool(saved and readback and
                             readback.get('send_status') == status and
                             (not message_id or
                              readback.get('provider_message_id') == message_id))
            sent += status == 'sent' and confirmed
            held += status != 'sent' or not confirmed
            if not confirmed:
                print(f"[GmailRenewal] receipt not durably saved for {user['id']}")
        except Exception as exc:
            # Resend may have accepted a request before the exception.
            # Never retry blindly; surface the ambiguous claim for review.
            if claim_time:
                db.update_lifecycle_send_status(user['id'], CAMPAIGN,
                    f"email_{row['stage']}", row['deadline'], 'unknown',
                    expected_created_at=claim_time)
            print(f"[GmailRenewal] send unknown for {user['id']}: {type(exc).__name__}")
            held += 1
    return {'sent': sent, 'held': held, 'enabled': True}


def scheduled_send():
    result = send_due_renewals()
    if result['sent'] or result['held']:
        print(f"[GmailRenewal] sent={result['sent']} held={result['held']}")


def reconcile_prior_email_1(db, *, user_id, expiry_date, provider_message_id,
                            execute=False):
    """Read back and optionally ledger a manually scheduled first email.

    Dry-run by default. This exists for the first cohort sent before the
    automatic ledger existed. It never sends mail. Provider recipient, sender,
    subject, delivery state, account-bound link, and timing must all match.
    """
    import html
    import requests
    from itsdangerous import URLSafeTimedSerializer
    from urllib.parse import unquote

    user = db.get_user(user_id)
    if not user or not user.get('email') or not user.get('timezone'):
        raise ValueError('existing customer email and timezone required')
    expiry = date.fromisoformat(expiry_date)
    tz = ZoneInfo(user['timezone'])
    key = os.environ.get('RESEND_API_KEY')
    secret = os.environ.get('SECRET_KEY')
    if not key or not secret:
        raise RuntimeError('Resend and signed-link credentials required')
    response = requests.get(
        f'https://api.resend.com/emails/{provider_message_id}',
        headers={'Authorization': f'Bearer {key}'}, timeout=20)
    response.raise_for_status()
    receipt = response.json()
    if receipt.get('id') != provider_message_id:
        raise ValueError('provider ID mismatch')
    recipients = receipt.get('to') or []
    if (len(recipients) != 1 or recipients[0].strip().lower() !=
            user['email'].strip().lower()):
        raise ValueError('provider recipient mismatch')
    if 'digest@dailynest.io' not in (receipt.get('from') or '').lower():
        raise ValueError('provider sender mismatch')
    if receipt.get('subject') != 'Keep your DailyNest emails coming':
        raise ValueError('provider subject mismatch')
    if receipt.get('last_event') not in ('delivered', 'opened', 'clicked'):
        raise ValueError('provider delivery not confirmed')
    raw_body = html.unescape((receipt.get('html') or '') + '\n' +
                             (receipt.get('text') or ''))
    tokens = re.findall(r'https://dailynest\.io/renew-gmail/([A-Za-z0-9._%\-]+)',
                        raw_body)
    serializer = URLSafeTimedSerializer(secret, salt='gmail-renewal-v1')
    account_bound = False
    for token in tokens:
        try:
            payload = serializer.loads(unquote(token))
        except Exception:
            continue
        token_user = payload.get('user_id') if isinstance(payload, dict) else payload
        token_expiry = payload.get('expiry_date') if isinstance(payload, dict) else None
        if str(token_user) == str(user_id) and (not token_expiry or token_expiry == expiry_date):
            account_bound = True
            break
    if not account_bound:
        raise ValueError('provider email lacks the intended account link')
    send_timestamp = receipt.get('scheduled_at') or receipt.get('created_at')
    if not send_timestamp:
        raise ValueError('provider send time missing')
    sent_at = datetime.fromisoformat(str(send_timestamp).replace('Z', '+00:00'))
    if sent_at.tzinfo is None:
        sent_at = sent_at.replace(tzinfo=timezone.utc)
    local_sent = sent_at.astimezone(tz)
    local_day = local_sent.date()
    if not expiry - timedelta(days=30) <= local_day <= expiry:
        raise ValueError('provider send falls outside first check-in window')
    if local_sent.hour != 10 or previous_business_day(local_day) != local_day:
        raise ValueError('provider send was not a business-day local 10am send')
    existing = db.get_lifecycle_send(user_id, CAMPAIGN, 'email_1', expiry_date)
    if existing:
        if (existing.get('send_status') == 'sent' and
                existing.get('provider_message_id') == provider_message_id):
            return {'status': 'already_recorded', 'execute': execute}
        raise ValueError('a different first-email record already exists')
    if not execute:
        return {'status': 'verified_dry_run', 'execute': False}
    if not db.create_gmail_renewal_outreach(user_id, expiry_date):
        raise RuntimeError('outreach cycle could not be saved')
    inserted = db.insert_lifecycle_send(
        id=str(uuid.uuid4()), user_id=user_id, campaign=CAMPAIGN,
        step='email_1', episode_id=expiry_date, trigger='prior_verified_send',
        template_version='oct9_v1', eligibility='manual_provider_readback',
        send_status='sent', provider_message_id=provider_message_id,
        created_at=sent_at.astimezone(timezone.utc).replace(tzinfo=None).isoformat())
    saved = db.get_lifecycle_send(user_id, CAMPAIGN, 'email_1', expiry_date)
    if (not inserted or not saved or saved.get('send_status') != 'sent' or
            saved.get('provider_message_id') != provider_message_id):
        raise RuntimeError('provider receipt was not durably recorded')
    return {'status': 'recorded', 'execute': True}
