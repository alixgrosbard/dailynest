"""One text, two days before a REAL Gmail deadline, for families who asked
to be texted. Never a second one.

Alix 2026-11-02 (the renewal campaign plan): the separate emails keep
going, the briefing carries the block, and a family who opted into
texting gets ONE text two days before the deadline so the day does not
pass unseen in an inbox. Rules, each pinned by test:

- Only a deadline Google itself gave us (its notice, or the lifetime it
  reported after a real consent). A guessed deadline (signup + six
  months, consent + six months) never earns a text, because a text that
  names a wrong day is worse than no text.
- Only a family with a phone on file AND a texting opt-in stamp; the
  per-phone STOP list is honoured by the sender as well.
- The text day is two days before the deadline, moved EARLIER to a
  weekday when that lands on a weekend (the same rule as the final
  email). A missed day still sends once, on a later weekday, up to the
  last weekday before the deadline; never on or after it.
- Never before the first warning email has gone (the text is a nudge on
  something she has already read, never the first word), and never when
  the email campaign itself holds (renewed, observed working, inbox
  dead, suppressed, not served).
- Exactly one per cycle: the send is claimed in `lifecycle_sends`
  (campaign `gmail_renewal`, step `text_final`, episode = the deadline)
  before Twilio is called, and a sent or ambiguous row is never retried.
- Sends inside the family's own 10:10-10:19 local window, ten minutes
  after the email window, so the email lands first.

Switch RENEWAL_TEXT (unset = OFF since 2026-11-03; '1' = on). The global SMS_ENABLED
switch and Twilio credentials still govern the actual send.
"""

import os
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FLAG = 'RENEWAL_TEXT'
STEP = 'text_final'
TEXT_DAYS_BEFORE = 2
WINDOW_START_MINUTE = 10
WINDOW_END_MINUTE = 20          # exclusive
REAL_SOURCES = ('google_notice', 'google_grant')
BODY = ('DailyNest: You need to reauthorize Gmail access by {day} to keep '
        'your briefings coming. One tap: {link} Reply STOP to opt out.')


def enabled():
    """OFF unless RENEWAL_TEXT is set to 1/true/yes/on.

    Alix 2026-11-03, the night it went live: "no more texts to customers
    re: reconnecting please." The default lives in code because Render's
    env list is full; set the variable to turn the text back on.
    """
    value = (os.environ.get(FLAG) or '').strip().lower()
    return value in ('1', 'true', 'yes', 'on')


def text_day(expiry):
    """Two days before the deadline, moved earlier off a weekend."""
    from gmail_renewal_outreach import previous_business_day
    return previous_business_day(expiry - timedelta(days=TEXT_DAYS_BEFORE))


def latest_day(expiry):
    """The last weekday strictly before the deadline."""
    from gmail_renewal_outreach import previous_business_day
    return previous_business_day(expiry - timedelta(days=1))


def opted_in(user):
    return bool((user.get('phone') or '').strip() and user.get('sms_opted_in_at'))


def _record(db, user_id, expiry):
    from gmail_renewal_outreach import CAMPAIGN
    if hasattr(db, 'find_gmail_renewal_send'):
        return db.find_gmail_renewal_send(user_id, STEP, expiry.isoformat())
    return db.get_lifecycle_send(user_id, CAMPAIGN, STEP, expiry.isoformat())


def hold_reason(db, user, expiry, source, local_today, now):
    """'' when the text is due today, else the one-word reason it is not."""
    from gmail_renewal_outreach import _reason, next_business_day
    import sms_service
    if not enabled():
        return 'switch_off'
    if not sms_service.sms_enabled():
        return 'sms_off'
    if source not in REAL_SOURCES:
        return 'deadline_not_from_google'
    if not opted_in(user):
        return 'not_opted_in'
    record = _record(db, user['id'], expiry)
    if record and record.get('send_status') == 'sent':
        return 'already_texted'
    if record and record.get('send_status') in ('claimed', 'unknown', 'suppressed'):
        return 'text_needs_review'
    if local_today < text_day(expiry):
        return 'not_yet'
    if local_today > latest_day(expiry):
        return 'deadline_passed'
    if next_business_day(local_today) != local_today:
        return 'weekend'
    email_reason = _reason(db, user, expiry, 1, now)
    if email_reason == '':
        return 'first_email_not_sent'
    if email_reason != 'already_sent':
        return email_reason
    try:
        if db.is_phone_opted_out(user['phone']):
            return 'opted_out'
    except Exception:                           # noqa: BLE001
        return 'opted_out'
    return ''


def build_body(user, expiry, base_url='https://dailynest.io'):
    from email_service import gmail_renewal_link
    link = gmail_renewal_link(str(user['id']), expiry_date=expiry.isoformat(),
                              base_url=base_url)
    return BODY.format(day=expiry.strftime('%a %b %-d'), link=link)


def preview_due_texts(db, target_day, *, now=None):
    """Read-only: who would get the text on this local day, and who is held."""
    from gmail_renewal_outreach import _deadline_for
    from gmail_renewal_tracking import grant_tracking_rows
    if isinstance(target_day, str):
        target_day = date.fromisoformat(target_day)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cycles = db.list_gmail_renewal_cycles()
    grants = grant_tracking_rows(db)
    rows = []
    for user in db.get_active_users():
        if not opted_in(user) or user.get('reauth_required_at'):
            continue
        try:
            expiry, source = _deadline_for(user, cycles, target_day, grants)
            if not expiry or source not in REAL_SOURCES:
                continue
            if target_day > latest_day(expiry) or target_day < text_day(expiry):
                continue
            reason = hold_reason(db, user, expiry, source, target_day, now)
            rows.append({'user_id': user['id'], 'email': user.get('email') or '',
                         'customer_name': user.get('display_name') or '',
                         'timezone': user.get('timezone'), 'deadline': expiry.isoformat(),
                         'deadline_source': source, 'channel': 'text',
                         'status': ('sent' if reason == 'already_texted'
                                    else 'planned' if not reason else 'held'),
                         'hold_reason': reason or None})
        except Exception as exc:                # noqa: BLE001
            rows.append({'user_id': user.get('id'), 'email': user.get('email') or '',
                         'customer_name': user.get('display_name') or '',
                         'timezone': user.get('timezone'), 'deadline': None,
                         'deadline_source': None, 'channel': 'text', 'status': 'held',
                         'hold_reason': f'eligibility_error:{type(exc).__name__}'})
    return sorted(rows, key=lambda r: (r['deadline'] or '', r['email']))


def send_due_texts(db=None, *, now=None, base_url='https://dailynest.io'):
    """Inside each family's local 10:10-10:19 window, one text per cycle."""
    from gmail_renewal_outreach import CAMPAIGN, _deadline_for
    from gmail_renewal_tracking import grant_tracking_rows
    import sms_service
    result = {'sent': 0, 'held': 0, 'enabled': enabled() and sms_service.sms_enabled()}
    if not result['enabled']:
        return result
    if db is None:
        from database import Database
        db = Database()
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cycles = None
    grants = None
    for user in db.get_active_users():
        if not opted_in(user) or user.get('reauth_required_at'):
            continue
        try:
            zone = ZoneInfo(user['timezone'])
        except (KeyError, TypeError, ZoneInfoNotFoundError):
            continue
        local_now = now.astimezone(zone)
        if (local_now.hour != 10 or local_now.minute < WINDOW_START_MINUTE
                or local_now.minute >= WINDOW_END_MINUTE):
            continue
        claim_time = None
        expiry = None
        try:
            if cycles is None:
                cycles = db.list_gmail_renewal_cycles()
                grants = grant_tracking_rows(db)
            today = local_now.date()
            expiry, source = _deadline_for(user, cycles, today, grants)
            if not expiry:
                continue
            reason = hold_reason(db, user, expiry, source, today, now)
            if reason:
                if reason not in ('not_yet', 'deadline_not_from_google', 'already_texted',
                                  'deadline_passed', 'weekend'):
                    result['held'] += 1
                continue
            episode = expiry.isoformat()
            claim_time = now.astimezone(timezone.utc).replace(tzinfo=None).isoformat()
            if not db.insert_lifecycle_send(
                    id=str(uuid.uuid4()), user_id=user['id'], campaign=CAMPAIGN,
                    step=STEP, episode_id=episode, trigger='automatic_10am_local_text',
                    template_version='nov3_v1', eligibility=source,
                    send_status='claimed', created_at=claim_time):
                result['held'] += 1
                continue
            body = build_body(user, expiry, base_url=base_url)
            outcome = sms_service.send_sms(user['phone'], body, db=db,
                                           user_tz=user.get('timezone'))
            if outcome.get('sent'):
                status = 'sent'
            elif outcome.get('skipped') == 'send_error' and not outcome.get('status_code'):
                status = 'unknown'      # the request may have reached Twilio
            else:
                status = 'failed'       # never reached Twilio, or Twilio said no
            db.update_lifecycle_send_status(
                user['id'], CAMPAIGN, STEP, episode, status,
                provider_message_id=outcome.get('message_sid'),
                expected_created_at=claim_time)
            if status == 'sent':
                result['sent'] += 1
                print(f"[GmailRenewal] text sent to {user.get('email')} for the "
                      f"{episode} deadline")
            else:
                result['held'] += 1
                print(f"[GmailRenewal] text {status} for {user.get('email')}: "
                      f"{outcome.get('skipped')}")
        except Exception as exc:                # noqa: BLE001
            if claim_time and expiry:
                try:
                    db.update_lifecycle_send_status(
                        user['id'], CAMPAIGN, STEP, expiry.isoformat(), 'unknown',
                        expected_created_at=claim_time)
                except Exception:               # noqa: BLE001
                    pass
            result['held'] += 1
            print(f"[GmailRenewal] text unknown for {user.get('id')}: {type(exc).__name__}")
    return result
