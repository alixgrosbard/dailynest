"""Daily, account-local Gmail renewal outreach and read-only send preview.

All new customer sends are dark by default. Stage switches support the
October 20 authorized release. Opens or button visits never prove renewal.
"""

import os
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from gmail_renewal_tracking import six_month_date


CAMPAIGN = 'gmail_renewal'
# Alix 2026-11-01 ("please fix the email 2 14-day rule"): the second
# warning used to wait 14 days after the first, so a family whose first
# warning went out late (the campaign only switched on Oct 20) never got
# the second at all and jumped to the two-day final. Now the second goes
# about two weeks before the deadline and never sooner than SECOND_GAP_DAYS
# after the first; an overdue estimate's follow-ups are a week apart.
SECOND_GAP_DAYS = 3
ESTIMATE_FOLLOWUP_GAP_DAYS = 7
RECOVERY_CAMPAIGN = 'gmail_renewal_recovery'
SEND_MINUTE_LIMIT = 10


def _enabled(name):
    return (os.environ.get(name) or '').strip().lower() in ('1', 'true', 'yes', 'on')


def auto_send_enabled():
    """Founder-owned kill switch, default off. Sunset after pilot sign-off."""
    return _enabled('GMAIL_RENEWAL_AUTO_SEND_ENABLED')


def owns_recovery(db, user):
    """One sender owns continuing-service Gmail recovery at a time."""
    if not auto_send_enabled() or not user:
        return False
    if 'google_id' not in user:
        user = db.get_user(user['id']) or user
    google_id = user.get('google_id')
    return bool(google_id and not str(google_id).startswith('pending:')
                and db.has_continuing_service_for_outreach(user['id']))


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


def next_business_day(day):
    while previous_business_day(day) != day:
        day += timedelta(days=1)
    return day


def _timestamp(value):
    if not value:
        return None
    stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp


def _local_sent_day(record, zone):
    stamp = _timestamp((record or {}).get('created_at'))
    return stamp.astimezone(zone).date() if stamp else None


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


def _deadline_for(user, cycles, target_day, grants=None):
    user_cycles = [c for c in cycles if c['user_id'] == user['id']]
    grant = next((g for g in (grants or []) if str(g['user_id']) == str(user['id'])), None)
    if grant and grant.get('consent_completed_at'):
        granted_at = _timestamp(grant.get('consent_completed_at'))
        # A notice received after this callback is newer evidence. Notices
        # received before renewed consent refer to the superseded grant.
        later_notices = [c for c in user_cycles if c.get('notice_received_at') and
                         (not granted_at or _timestamp(c['notice_received_at']) > granted_at)]
        if not later_notices:
            if grant.get('google_lifetime_status') == 'reported' and grant.get('estimated_next_deadline'):
                reported = _timestamp(grant['estimated_next_deadline'])
                zone = ZoneInfo(user['timezone']) if user.get('timezone') else timezone.utc
                return reported.astimezone(zone).date(), 'google_grant'
            # Google can omit the lifetime even after genuine consent. Use
            # that verified callback as an explicit next-check-in estimate;
            # never restart the clock from login or ordinary token refresh.
            return six_month_date(grant['consent_completed_at']), 'consent_estimate'
        user_cycles = later_notices
    relevant = [c for c in user_cycles
                if date.fromisoformat(str(c['expiry_date'])) >= target_day]
    if relevant:
        return date.fromisoformat(min(relevant, key=lambda c: c['expiry_date'])['expiry_date']), 'google_notice'
    if user_cycles:
        latest = max(user_cycles, key=lambda c: str(c['expiry_date']))
        return date.fromisoformat(str(latest['expiry_date'])), 'google_notice'
    # An overdue estimate remains visible and receives a first check-in.
    # It is never turned into a new, invented six-month deadline.
    if not user.get('created_at'):
        return None, None
    projected = six_month_date(user['created_at'])
    return projected, 'signup_estimate'


def _renewal_send(db, user_id, stage, expiry):
    """A verified notice can correct an estimate without restarting outreach."""
    if hasattr(db, 'find_gmail_renewal_send'):
        return db.find_gmail_renewal_send(user_id, f'email_{stage}', expiry.isoformat())
    return db.get_lifecycle_send(user_id, CAMPAIGN, f'email_{stage}', expiry.isoformat())


SERVED_WINDOW_DAYS = 14
FINAL_DAYS_BEFORE = 2


def _served(db, user):
    """Do we serve this family? The billing row says yes, or we mailed them
    an ordinary briefing in the last two weeks (Alix 2026-11-01: eleven
    families getting a letter every day were held as "service is not
    active" because their trial row had lapsed while enforcement is off).
    A family we send letters to is a family whose Gmail dying matters."""
    if db.has_continuing_service_for_outreach(user['id']):
        return True
    recent = getattr(db, 'has_recent_ordinary_briefing', None)
    if recent is None:
        return False
    try:
        return bool(recent(user['id'], SERVED_WINDOW_DAYS))
    except Exception as exc:                    # noqa: BLE001
        print(f'[GmailRenewal] recent-briefing read failed for {user.get("id")}: {exc}')
        return False


def _stage_for_day(db, user, expiry, source, target_day):
    """One outstanding stage, with gaps measured from actual sends.

    Weekdays only (Alix 2026-11-01: "it shouldn't send on a weekend; these
    emails should've sent on Thursday or Friday"). Before this the final
    was computed as deadline-2 and then pushed LATER to the next weekday,
    so a Sunday deadline (Nov 1) got Monday, after the deadline, which then
    read as "needs review" and never went. Now a final that lands on a
    weekend moves EARLIER, to the last weekday on or before it, and never
    later than the last weekday on or before the deadline. A deadline that
    passed with no final sent is reported as such; the reconnect letter and
    personal help take over from there."""
    if next_business_day(target_day) != target_day:
        return None, None
    first = _renewal_send(db, user['id'], 1, expiry)
    if not first or first.get('send_status') != 'sent' or not first.get('provider_message_id'):
        return (1, None) if _send_day(expiry, 1) <= target_day else (None, None)
    zone = ZoneInfo(user['timezone'])
    first_day = _local_sent_day(first, zone)
    if first_day is None:
        return 2, 'first_send_time_unknown'
    records = {stage: _renewal_send(db, user['id'], stage, expiry) for stage in (2, 3)}
    # No account receives two reminders on one local day, including retries.
    for record in [first, *records.values()]:
        if record and record.get('send_status') == 'sent' and _local_sent_day(record, zone) == target_day:
            return None, None
    second = records[2]
    third = records[3]
    second_sent = bool(second and second.get('send_status') == 'sent' and second.get('provider_message_id'))
    third_sent = bool(third and third.get('send_status') == 'sent')
    if expiry < target_day:
        if source in ('signup_estimate', 'consent_estimate'):
            if third_sent:
                return None, 'personal_help_needed'
            if second_sent:
                second_day = _local_sent_day(second, zone)
                if second_day is None:
                    return 3, 'first_send_time_unknown'
                final_day = next_business_day(second_day + timedelta(days=ESTIMATE_FOLLOWUP_GAP_DAYS))
                return (3, None) if target_day >= final_day else (None, None)
            followup_day = next_business_day(first_day + timedelta(days=ESTIMATE_FOLLOWUP_GAP_DAYS))
            return (2, None) if target_day >= followup_day else (None, None)
        if third_sent:
            return None, None
        if second_sent:
            second_day = _local_sent_day(second, zone)
            if second_day and second_day >= previous_business_day(expiry - timedelta(days=FINAL_DAYS_BEFORE)):
                # The second went inside the final window: it was the final word.
                return None, None
        return 3, 'deadline_passed'
    if third_sent:
        return None, None
    # The last weekday on or before the deadline is the latest a final may go;
    # the planned final is two days before the deadline, moved earlier to a
    # weekday when it lands on one.
    latest_final = previous_business_day(expiry)
    planned_final = previous_business_day(expiry - timedelta(days=FINAL_DAYS_BEFORE))
    second_day = next_business_day(max(_send_day(expiry, 2), first_day + timedelta(days=SECOND_GAP_DAYS)))
    # If there is no room for two spaced reminders, go straight to the final.
    if not second_sent and target_day < planned_final and second_day <= planned_final - timedelta(days=2):
        return (2, None) if target_day >= second_day else (None, None)
    last_day = _local_sent_day(second, zone) if second_sent else first_day
    if last_day is None:
        return 3, 'first_send_time_unknown'
    # Two clear days after the last reminder when the deadline allows; else
    # the next weekday after it, as long as that is still before the deadline.
    final_day = max(planned_final, next_business_day(last_day + timedelta(days=2)))
    if final_day > latest_final:
        if source in ('signup_estimate', 'consent_estimate'):
            # A guessed deadline earns no squeeze; the unhurried week-apart
            # follow-ups take over once the guess has passed.
            return None, None
        final_day = next_business_day(last_day + timedelta(days=1))
    if final_day > latest_final:
        # The last reminder went on the last weekday before the deadline:
        # it was the final word. Nothing else to send this cycle.
        return None, None
    if target_day >= final_day:
        return 3, None
    return None, None


def _reason(db, user, expiry, stage, now):
    from lifecycle import _non_gmail_waitlist_opt_out
    if _non_gmail_waitlist_opt_out(db, user):
        return 'non_gmail_waitlist'
    for other_stage in (1, 2, 3):
        other = _renewal_send(db, user['id'], other_stage, expiry)
        if other and other.get('send_status') in ('unknown', 'claimed', 'suppressed'):
            return 'send_needs_review'
    record = _renewal_send(db, user['id'], stage, expiry)
    if record and record.get('send_status') in ('unknown', 'claimed', 'suppressed'):
        return 'send_needs_review'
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
    # A marketing opt-out does not stop this mail (Alix 2026-11-01): the
    # access warning is a service notice about the briefing she pays for,
    # the same class as a billing notice. A suppressed ADDRESS (bounce,
    # complaint, explicit address opt-out) still holds.
    if db.is_email_suppressed(user['email']):
        return 'opted_out_or_suppressed'
    if user.get('reauth_required_at') or user.get('digests_stopped_at'):
        return 'gmail_disconnected_or_service_stopped'
    tokens = db.get_user_tokens(user['id'])
    if not tokens or not tokens.get('refresh_token'):
        return 'gmail_not_connected'
    if not _served(db, user):
        return 'service_not_active'
    # A family with no briefing ever delivered has nothing to lose yet. A
    # family whose last briefing is older than 30 days (a vacation pause)
    # used to be skipped too; Alix 2026-11-01: a paused family still owns
    # a working connection and still loses it on the deadline, so warn her.
    last = db.get_last_delivered_digest_snapshot(user['id'])
    if not last or not last.get('sent_at'):
        return 'no_delivered_briefing'
    notice = db.get_gmail_renewal_cycle(user['id'], expiry.isoformat())
    outreach = db.get_gmail_renewal_outreach(user['id'], expiry.isoformat())
    if (notice and notice.get('consent_completed_at') or
            outreach and outreach.get('consent_completed_at')):
        return 'renewal_completed'
    # The deadline passed and a live letter was still built from the inbox:
    # that is what a renewal through Google's own email looks like from
    # here (renewal_banner.py). No more reminders for this cycle.
    from renewal_banner import observed_working
    if observed_working(db, user['id'], expiry.isoformat()):
        return 'renewal_observed'
    if record and record.get('send_status') == 'sent':
        return ('already_sent' if record.get('provider_message_id')
                else 'send_needs_review')
    if not stage_approved(stage):
        return 'copy_not_approved'
    if not auto_send_enabled():
        return 'automation_disabled'
    if stage > 1:
        first = _renewal_send(db, user['id'], 1, expiry)
        if not first or first.get('send_status') != 'sent':
            return 'first_email_not_sent'
    return ''


def _recovery_state(db, user, target_day, now):
    """A separate two-email rescue, without changing the old reconnect episode."""
    from lifecycle import _non_gmail_waitlist_opt_out
    event = _timestamp(user['reauth_required_at'])
    episode = str(user['reauth_required_at'])
    zone = ZoneInfo(user['timezone']) if user.get('timezone') else None
    event_day = event.astimezone(zone or timezone.utc).date()
    stage, reason = 1, ''
    if _non_gmail_waitlist_opt_out(db, user):
        reason = 'non_gmail_waitlist'
    elif not user.get('email') or not zone:
        reason = 'missing_email_or_timezone'
    elif (not user.get('is_active') or not user.get('onboarding_complete') or
          not user.get('google_id') or str(user.get('google_id')).startswith('pending:')):
        reason = 'inactive_or_not_onboarded'
    elif db.is_email_suppressed(user['email']):
        # Service notice: a marketing opt-out does not hold it (2026-11-01).
        reason = 'opted_out_or_suppressed'
    elif not _served(db, user):
        reason = 'service_not_active'
    elif not auto_send_enabled():
        reason = 'automation_disabled'
    evidence = db.get_gmail_renewal_outreach(user['id'], event_day.isoformat()) or {}
    engagement = db.gmail_renewal_engagement(
        user['id'], event_day.isoformat(), campaign=RECOVERY_CAMPAIGN, episode_id=episode)
    completed = _timestamp(evidence.get('consent_completed_at'))
    if completed and completed >= event:
        reason = 'renewal_completed'
    first = db.get_lifecycle_send(user['id'], RECOVERY_CAMPAIGN, 'recovery_1', episode)
    second = db.get_lifecycle_send(user['id'], RECOVERY_CAMPAIGN, 'recovery_2', episode)
    for record in (first, second):
        if record and record.get('send_status') in ('unknown', 'claimed', 'suppressed'):
            reason = reason or 'send_needs_review'
    due = next_business_day(event_day)
    if first and first.get('send_status') == 'sent':
        first_at = _timestamp(first.get('created_at'))
        if not first_at or not first.get('provider_message_id'):
            reason = reason or 'send_needs_review'
        else:
            stage = 2
            due = next_business_day(first_at.astimezone(zone or timezone.utc).date() + timedelta(days=14))
    if second and second.get('send_status') == 'sent':
        stage = None
        second_at = _timestamp(second.get('created_at'))
        reason = reason or ('personal_help_needed' if not second_at or now >= second_at + timedelta(days=14)
                            else 'recovery_followup_sent')
    # A different sender may still own the earlier reconnect sequence.
    # Never overlap it or reinterpret its uncertain provider result.
    if not hasattr(db, 'get_latest_reconnect_send'):
        reason = reason or 'reconnect_history_unavailable'
    else:
        prior = db.get_latest_reconnect_send(user['id']) or {}
        if (prior.get('send_status') in ('unknown', 'claimed', 'suppressed') or
                prior.get('send_status') == 'sent' and not prior.get('provider_message_id')):
            reason = reason or 'send_needs_review'
        latest = max([stamp for stamp in (_timestamp(prior.get('created_at')),
                      _timestamp(user.get('reauth_email_sent_at'))) if stamp], default=None)
        if latest:
            due = max(due, next_business_day(latest.astimezone(zone or timezone.utc).date() + timedelta(days=14)))
    return {'stage': stage, 'due': due, 'hold_reason': reason,
            'deadline': event_day.isoformat(), 'episode_id': episode,
            'fresh_google_consent': bool(completed and completed >= event),
            'opened': engagement['opened'],
            'clicked': engagement['clicked'],
            'due_today': bool(stage and target_day >= due and next_business_day(target_day) == target_day)}


def _recovery_preview(db, user, target_day, now, *, include_waiting=False):
    state = _recovery_state(db, user, target_day, now)
    if not state['due_today'] and not include_waiting:
        return None
    zone = ZoneInfo(user['timezone']) if user.get('timezone') else None
    local_day = target_day if state['due_today'] else state['due']
    local_at = (datetime(local_day.year, local_day.month, local_day.day,
                         10, tzinfo=zone).isoformat() if zone and state['stage'] else None)
    reason = state['hold_reason']
    return {'user_id': user['id'], 'customer_name': user.get('display_name') or '',
            'email': user.get('email') or '', 'timezone': user.get('timezone'),
            'campaign': RECOVERY_CAMPAIGN, 'episode_id': state['episode_id'],
            'stage': state['stage'], 'local_send_at': local_at,
            'status': ('held' if reason else 'planned'), 'hold_reason': reason or None,
            'deadline': state['deadline'], 'deadline_source': 'recovery',
            'opened': state['opened'], 'clicked': state['clicked'],
            'fresh_google_consent': state['fresh_google_consent']}


def preview_renewal_sends(db, target_day, *, now=None):
    """Read-only local-date preview for the founder report. No signed URLs."""
    if isinstance(target_day, str):
        target_day = date.fromisoformat(target_day)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cycles = db.list_gmail_renewal_cycles()
    from gmail_renewal_tracking import grant_tracking_rows
    grants = grant_tracking_rows(db)
    rows = []
    for user in db.get_active_users():
        try:
            if user.get('reauth_required_at'):
                recovery = _recovery_preview(db, user, target_day, now)
                if recovery:
                    rows.append(recovery)
                continue
            expiry, source = _deadline_for(user, cycles, target_day, grants)
            if not expiry:
                continue
            tz = ZoneInfo(user['timezone']) if user.get('timezone') else None
            stage, timing_hold = _stage_for_day(db, user, expiry, source, target_day)
            if stage:
                local_at = datetime(target_day.year, target_day.month, target_day.day,
                                    10, 0, tzinfo=tz).isoformat() if tz else None
                reason = timing_hold or _reason(db, user, expiry, stage, now)
                engagement = db.gmail_renewal_engagement(user['id'], expiry.isoformat())
                notice = db.get_gmail_renewal_cycle(user['id'], expiry.isoformat())
                outreach = db.get_gmail_renewal_outreach(user['id'], expiry.isoformat())
                send_record = _renewal_send(db, user['id'], stage, expiry)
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


def _sent_days(db, user, expiry, zone):
    """Which reminders this cycle actually went, by local day: {1: 'YYYY-MM-DD'}."""
    out = {}
    for stage in (1, 2, 3):
        try:
            record = _renewal_send(db, user['id'], stage, expiry)
        except Exception:                       # noqa: BLE001
            record = None
        if record and record.get('send_status') == 'sent' and record.get('provider_message_id'):
            day = _local_sent_day(record, zone or timezone.utc)
            out[stage] = day.isoformat() if day else 'day unknown'
    try:
        from gmail_renewal_text import _record as _text_record
        text = _text_record(db, user['id'], expiry)
    except Exception:                           # noqa: BLE001
        text = None
    if text and text.get('send_status') == 'sent':
        day = _local_sent_day(text, zone or timezone.utc)
        out['text'] = day.isoformat() if day else 'day unknown'
    return out


def renewal_risk_roster(db, *, now=None):
    """Persistent coverage view, including accounts whose due day has passed.

    Connection observed means a bound callback, never proof of the optional
    ongoing-access choice. No signed URLs are returned.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cycles = db.list_gmail_renewal_cycles()
    from gmail_renewal_tracking import grant_tracking_rows
    grants = grant_tracking_rows(db)
    rows = []
    for user in db.get_active_users():
        if (not user.get('onboarding_complete') or not user.get('google_id') or
                str(user.get('google_id')).startswith('pending:')):
            continue
        row = {'user_id': user['id'], 'customer_name': user.get('display_name') or '',
               'email': user.get('email') or '', 'timezone': user.get('timezone'),
               'deadline': None, 'deadline_source': None, 'stage': None,
               'local_send_at': None, 'opened': None, 'clicked': None,
               'fresh_google_consent': False, 'status': 'needs_attention',
               'hold_reason': None}
        try:
            if user.get('reauth_required_at'):
                zone = ZoneInfo(user['timezone']) if user.get('timezone') else None
                local = now.astimezone(zone or timezone.utc)
                next_day = next_business_day(local.date() + timedelta(days=local.hour >= 10))
                recovery = _recovery_preview(db, user, next_day, now, include_waiting=True)
                recovery['status'] = ('consent_observed' if recovery['fresh_google_consent'] else
                                      'needs_attention' if recovery['hold_reason'] else 'planned')
                rows.append(recovery)
                continue
            zone = ZoneInfo(user['timezone']) if user.get('timezone') else None
            day = now.astimezone(zone).date() if zone else now.date()
            expiry, source = _deadline_for(user, cycles, day, grants)
            if expiry:
                row.update(deadline=expiry.isoformat(), deadline_source=source,
                           sent_days=_sent_days(db, user, expiry, zone))
            if not _served(db, user):
                row['hold_reason'] = 'service_not_active'
                rows.append(row)
                continue
            if not expiry:
                row['deadline_source'] = source
                row['hold_reason'] = source if source == 'grant_duration_unknown' else 'deadline_unknown'
                row['fresh_google_consent'] = bool(source == 'grant_duration_unknown')
                rows.append(row)
                continue
            notice = db.get_gmail_renewal_cycle(user['id'], expiry.isoformat()) or {}
            outreach = db.get_gmail_renewal_outreach(user['id'], expiry.isoformat()) or {}
            engagement = db.gmail_renewal_engagement(user['id'], expiry.isoformat())
            completed = bool(notice.get('consent_completed_at') or outreach.get('consent_completed_at'))
            row.update(opened=engagement['opened'], clicked=engagement['clicked'],
                       fresh_google_consent=completed)
            from renewal_banner import observed_working
            if completed:
                row.update(status='consent_observed', hold_reason='renewal_completed')
            elif observed_working(db, user['id'], expiry.isoformat()):
                # Deadline passed, inbox still reads: renewed through
                # Google's own email. Not a bound callback, so the consent
                # column stays False; the case is closed, not open.
                row.update(status='consent_observed', hold_reason='renewal_observed')
            elif not zone:
                row['hold_reason'] = 'missing_email_or_timezone'
            else:
                next_day = day + timedelta(days=now.astimezone(zone).hour >= 10)
                next_day = next_business_day(next_day)
                stage, timing_hold = _stage_for_day(db, user, expiry, source, next_day)
                reason = _reason(db, user, expiry, stage or 1, now)
                if reason == 'already_sent':
                    reason = None
                # Connection and suppression failures take precedence over
                # uncertain estimated timing in the operational queue.
                reason = reason or timing_hold
                if not reason and expiry < day:
                    reason = ('expired_estimate' if source in ('signup_estimate', 'consent_estimate')
                              else 'deadline_passed')
                if not reason and source == 'consent_estimate':
                    reason = 'grant_duration_unknown'
                row.update(stage=stage, hold_reason=reason,
                           status=('needs_attention' if reason else
                                   'planned' if stage else 'awaiting_check_in'),
                           local_send_at=(datetime(next_day.year, next_day.month,
                               next_day.day, 10, tzinfo=zone).isoformat() if stage else None))
        except Exception as exc:
            row['hold_reason'] = f'eligibility_error:{type(exc).__name__}'
        rows.append(row)
    return sorted(rows, key=lambda row: (row['status'], row['deadline'] or '', row['email']))


def send_due_renewals(db=None, *, now=None):
    """Send only inside each customer's local 10:00-10:09 window.

    This is called by the minute scheduler. Every account is rechecked just
    before send; missed work moves to the next business-day local window.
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
        recovery = row.get('deadline_source') == 'recovery'
        campaign = RECOVERY_CAMPAIGN if recovery else CAMPAIGN
        episode = row.get('episode_id') if recovery else row['deadline']
        step = f"recovery_{row['stage']}" if recovery else f"email_{row['stage']}"
        claim_time = None
        reservation = None
        try:
            current_user = db.get_user(user['id'])
            if recovery:
                if not current_user.get('reauth_required_at'):
                    held += 1
                    continue
                current = _recovery_state(db, current_user, local_now.date(), now)
                reason = current['hold_reason']
                if (not current['due_today'] or current['stage'] != row['stage'] or
                        current['episode_id'] != episode):
                    held += 1
                    continue
            else:
                reason = _reason(db, current_user, expiry, row['stage'], now)
            if reason:
                held += 1
                continue
            from gmail_access_delivery import claim_access_send, finish_access_send
            reservation = claim_access_send(db, user_id=user['id'], episode_id=episode,
                attempt_id=f"{campaign}:{user['id']}:{episode}:{step}", now=now)
            if not reservation:
                held += 1
                continue
            if not db.create_gmail_renewal_outreach(user['id'], row['deadline']):
                finish_access_send(db, reservation, 'cancelled')
                held += 1
                continue
            claim_time = now.astimezone(timezone.utc).replace(tzinfo=None).isoformat()
            claimed = db.insert_lifecycle_send(
                id=str(uuid.uuid4()), user_id=user['id'], campaign=campaign,
                step=step, episode_id=episode,
                trigger='automatic_10am_local', template_version='oct9_v1',
                eligibility=row['deadline_source'], send_status='claimed',
                created_at=claim_time)
            if not claimed:
                finish_access_send(db, reservation, 'cancelled')
                held += 1
                continue
            from email_service import (build_gmail_renewal_outreach_email,
                                       build_gmail_recovery_email,
                                       send_customer_email, signed_unsubscribe_url)
            if recovery:
                message = build_gmail_recovery_email(
                    user['id'], row['stage'], _first_name(user), row['deadline'])
            else:
                message = build_gmail_renewal_outreach_email(
                    user['id'], row['stage'], _first_name(user),
                    _child_name(db, user['id']), row['deadline'],
                    deadline_unknown=(row['deadline_source'] in ('signup_estimate', 'consent_estimate')
                                      and expiry < local_now.date()))
            receipt = send_customer_email(
                to=user['email'], subject=message['subject'],
                html_body=message['html'], text_body=message['text'],
                unsubscribe_url=signed_unsubscribe_url(user['id']),
                user_id=user['id'], suppressible=True,
                from_email='digest@dailynest.io', from_name='DailyNest',
                reply_to='hi@dailynest.io',
                idempotency_key=f"{campaign}:{user['id']}:{episode}:{step}")
            message_id = receipt.get('id') if isinstance(receipt, dict) else None
            status = 'sent' if message_id else 'unknown'
            if receipt and isinstance(receipt, dict) and receipt.get('skipped'):
                status = 'suppressed'
            saved = db.update_lifecycle_send_status(user['id'], campaign,
                step, episode, status,
                provider_message_id=message_id, expected_created_at=claim_time)
            readback = db.get_lifecycle_send(user['id'], campaign, step, episode)
            confirmed = bool(saved and readback and
                             readback.get('send_status') == status and
                             (not message_id or
                              readback.get('provider_message_id') == message_id))
            shared_saved = finish_access_send(db, reservation, status if confirmed else 'unknown',
                provider_message_id=message_id)
            confirmed = confirmed and shared_saved
            sent += status == 'sent' and confirmed
            held += status != 'sent' or not confirmed
            if not confirmed:
                print(f"[GmailRenewal] receipt not durably saved for {user['id']}")
        except Exception as exc:
            if reservation:
                from gmail_access_delivery import finish_access_send
                finish_access_send(db, reservation, 'unknown')
            # Resend may have accepted a request before the exception.
            # Never retry blindly; surface the ambiguous claim for review.
            if claim_time:
                db.update_lifecycle_send_status(user['id'], campaign,
                    step, episode, 'unknown',
                    expected_created_at=claim_time)
            print(f"[GmailRenewal] send unknown for {user['id']}: {type(exc).__name__}")
            held += 1
    return {'sent': sent, 'held': held, 'enabled': True}


def scheduled_send():
    result = send_due_renewals()
    if result['sent'] or result['held']:
        print(f"[GmailRenewal] sent={result['sent']} held={result['held']}")
    try:
        from gmail_renewal_text import send_due_texts
        texts = send_due_texts()
        if texts['sent'] or texts['held']:
            print(f"[GmailRenewal] texts sent={texts['sent']} held={texts['held']}")
    except Exception as exc:                    # noqa: BLE001
        print(f"[GmailRenewal] text pass failed open: {type(exc).__name__}: {exc}")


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
    if receipt.get('subject') not in ('Keep your DailyNest emails coming',
                                      'Keep your daily briefing coming'):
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
