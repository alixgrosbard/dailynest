"""Two founder alarms for things that used to fail with no sound at all.

1. A customer letter that BOUNCES after Resend accepted it. The send job stays
   "success", so nothing paged and the morning note only said "1 failed"
   without naming the family. ``note_delivery_event`` is called from the
   Resend webhook and emails the founder once per address per day.

2. A connected inbox that suddenly reads ZERO emails. If Gmail returns
   nothing (a filter change, a broken search, a silent Gmail error) the
   letter is rebuilt from saved rows and mails normally, so nobody notices.
   ``run_quiet_inbox_tick`` reads ``digest_history.email_count`` (emails read
   for each sent letter) and emails the founder once per episode.

Nothing here ever emails a customer, changes a letter, or may slow the
webhook: every public function swallows its own errors and says so in the log.

Kill switch SAFETY_NET_ALARMS (unset = ON, ``0`` stops both emails). SUNSET:
permanent kill switch; these are tripwires, not a rollout.
"""
import os
from datetime import datetime, timedelta, timezone
from statistics import median
from zoneinfo import ZoneInfo

ET = ZoneInfo('America/New_York')
FAILURE_EVENTS = ('email.bounced', 'email.failed', 'email.suppressed',
                  'email.complained')
LETTER_SUBJECT_STARTS = ('dailynest:', 'the week ahead',
                         'reconnect gmail to keep your dailynest briefing')
QUIET_MIN_ZEROS = 3
QUIET_MIN_BASELINE = 5
QUIET_BASELINE_MEDIAN = 5
QUIET_NEWEST_HOURS = 48
HISTORY_DAYS = 21
BOUNCE_LOOKBACK_DAYS = 7
MAX_BOUNCE_EMAILS_PER_DAY = 10


def enabled():
    """Kill switch, read at call time. Unset = ON."""
    raw = (os.environ.get('SAFETY_NET_ALARMS') or '').strip().lower()
    return raw not in ('0', 'false', 'no', 'off')


def _founder_email():
    return (os.environ.get('NOTIFY_EMAIL') or 'alixgrosbard@gmail.com').strip().lower()


def _now(now):
    now = now or datetime.now(timezone.utc)
    return now if now.tzinfo else now.replace(tzinfo=timezone.utc)


def _clock(dt):
    """'7:05 am' in ET."""
    local = dt.astimezone(ET)
    hour = local.hour % 12 or 12
    return f'{hour}:{local.minute:02d} {"am" if local.hour < 12 else "pm"}'


# ---------------------------------------------------------------------------
# 1. A letter that bounced
# ---------------------------------------------------------------------------

def _is_customer_letter(subject, recipient):
    subject = (subject or '').strip()
    if not subject or subject.startswith('['):
        return False
    if (recipient or '').strip().lower() == _founder_email():
        return False
    return subject.lower().startswith(LETTER_SUBJECT_STARTS)


def _days_with_failures(db, recipient, now):
    """Distinct ET days in the last week this address has a failure event,
    today included. None when the events cannot be read."""
    try:
        import business_report_data as brd
        rows = brd._read_events(db, now - timedelta(days=BOUNCE_LOOKBACK_DAYS + 1),
                                now + timedelta(minutes=5))
    except Exception as exc:  # noqa: BLE001
        print(f'[safety-net] could not count earlier bounce days: {type(exc).__name__}')
        return None
    days = {now.astimezone(ET).date()}
    for row in rows:
        if str(row.get('recipient_email') or '').strip().lower() != recipient:
            continue
        if str(row.get('event_type') or '').strip().lower() not in FAILURE_EVENTS:
            continue
        stamp = brd._row_timestamp(row, 'occurred_at', 'received_at')
        if stamp is not None:
            days.add(stamp.astimezone(ET).date())
    cutoff = now.astimezone(ET).date() - timedelta(days=BOUNCE_LOOKBACK_DAYS - 1)
    return len([d for d in days if d >= cutoff])


def _reason(payload):
    data = (payload or {}).get('data') or {}
    bounce = data.get('bounce') or {}
    if not isinstance(bounce, dict):
        bounce = {}
    parts = [str(bounce.get(k)).strip() for k in ('message', 'type', 'subType')
             if bounce.get(k)]
    text = ' / '.join(parts)
    return text[:200] if text else 'none given'


def note_delivery_event(db, event_type, recipient, resend_message_id,
                        payload=None, now=None):
    """Called by the Resend webhook after an event is saved. Never raises."""
    try:
        if not enabled():
            return {'status': 'disabled'}
        kind = (event_type or '').strip().lower()
        if kind not in FAILURE_EVENTS:
            return {'status': 'ignored'}
        recipient = (recipient or '').strip().lower()
        subject = ((payload or {}).get('data') or {}).get('subject')
        if not recipient or not _is_customer_letter(subject, recipient):
            return {'status': 'skipped', 'why': 'not a letter'}
        now = _now(now)
        et_date = now.astimezone(ET).date().isoformat()
        key = f'safety_net:not_delivered:{recipient}:{et_date}'
        if not db.claim_app_state(key, 'sent'):
            return {'status': 'already_sent'}
        # A provider outage (or a forged webhook) could bounce every letter
        # at once. Ten named emails a day is a signal; seventy is noise that
        # buries it. Past the cap the morning note still lists every family.
        # (claim_app_state is True for an absent key OR a different value,
        # so every slot stores the same word.)
        if not any(db.claim_app_state(
                f'safety_net:not_delivered:slot:{et_date}:{n}', 'used')
                for n in range(MAX_BOUNCE_EMAILS_PER_DAY)):
            print(f'[safety-net] not delivered: {recipient} {kind} '
                  f'(daily cap reached, log only)')
            return {'status': 'capped'}
        day_count = _days_with_failures(db, recipient, now)
        word = kind.split('.')[-1]
        lines = [f"{recipient}'s DailyNest email did not arrive. Resend reported it "
                 f'as {word} at {_clock(now)} ET.', '',
                 f'Email: "{subject}"', f'Reason given: {_reason(payload)}', '']
        if day_count is None:
            lines += ['I could not count earlier days.', '']
        elif day_count >= 2:
            lines += [f'This is day {day_count} of the last 7 for this address.', '']
        lines += ["If it is one day, it is usually a full or briefly unavailable "
                  "mailbox and tomorrow's letter will try again.",
                  'If it repeats, the address needs a person: ask the family for a '
                  'working address, or check whether Resend has put it on its '
                  'do-not-send list.', '',
                  'To stop these alerts: set SAFETY_NET_ALARMS=0.']
        try:
            from notifications import send_alert_email
            send_alert_email(f'[DailyNest] A letter did not arrive: {recipient}',
                             '\n'.join(lines), db=db, kind='incident',
                             incident_key=key)
        except Exception as exc:  # noqa: BLE001
            print(f'[safety-net] bounce email failed: {type(exc).__name__}')
            return {'status': 'send_failed'}
        print(f'[safety-net] not delivered: {recipient} {kind} day={day_count}')
        return {'status': 'sent', 'days': day_count}
    except Exception as exc:  # noqa: BLE001
        print(f'[safety-net] delivery alarm skipped: {type(exc).__name__}')
        return {'status': 'error'}


# ---------------------------------------------------------------------------
# 2. A connected inbox that went quiet
# ---------------------------------------------------------------------------

def _history_rows(db, now):
    """(user_id, sent_at datetime, email_count) for the last HISTORY_DAYS,
    through the same portable bounded read the business report uses."""
    import business_report_data as brd
    import db_portable
    start = now - timedelta(days=HISTORY_DAYS)
    col, lo, hi = (db_portable.ts('sent_at', db), db_portable.ts('?', db),
                   db_portable.ts('?', db))
    rows = brd._read_table(
        db, 'digest_history', columns='user_id,sent_at,email_count',
        where=f'{col} >= {lo} AND {col} < {hi}',
        params=(brd._bound_text(start), brd._bound_text(now + timedelta(minutes=5))))
    out = []
    for row in rows:
        stamp = brd._as_datetime(row.get('sent_at'))
        if stamp is not None and row.get('user_id') is not None:
            out.append((str(row['user_id']), stamp, row.get('email_count')))
    return out


def _skip_user(user):
    """Cut off, deactivated or stopped families read zero by design."""
    if not user:
        return True
    if user.get('reauth_required_at') or user.get('digests_stopped_at'):
        return True
    return user.get('is_active') in (0, False, '0')


def quiet_inboxes(db, now=None):
    """Families whose last letters all read zero emails. Fail-open: any
    error is an empty list."""
    try:
        now = _now(now)
        by_user = {}
        for uid, stamp, count in _history_rows(db, now):
            by_user.setdefault(uid, []).append((stamp, count))
        out = []
        for uid, rows in by_user.items():
            rows.sort(key=lambda r: r[0], reverse=True)
            newest = rows[:QUIET_MIN_ZEROS]
            if len(newest) < QUIET_MIN_ZEROS:
                continue
            # None is unknown, not zero: it can never help a user be quiet.
            if any(c is None or int(c) != 0 for _, c in newest):
                continue
            if len({s.date() for s, _ in newest}) < 2:
                continue
            if now - rows[0][0] > timedelta(hours=QUIET_NEWEST_HOURS):
                continue
            zero_run = 0
            for _, c in rows:
                if c is not None and int(c) == 0:
                    zero_run += 1
                else:
                    break
            baseline = [int(c) for _, c in rows[zero_run:] if c is not None]
            if len(baseline) < QUIET_MIN_BASELINE:
                continue
            usual = median(baseline)
            if usual < QUIET_BASELINE_MEDIAN:
                continue
            try:
                user = db.get_user(uid)
            except Exception:  # noqa: BLE001
                continue
            if _skip_user(user):
                continue
            out.append({'user_id': uid, 'email': (user.get('email') or ''),
                        'zero_letters': zero_run,
                        'since': rows[zero_run - 1][0].date().isoformat(),
                        'usual': int(usual)})
        return out
    except Exception as exc:  # noqa: BLE001
        print(f'[safety-net] quiet inbox read failed: {type(exc).__name__}')
        return []


def _pretty_day(iso):
    try:
        d = datetime.strptime(iso, '%Y-%m-%d')
        return f'{d.strftime("%b")} {d.day}'
    except ValueError:
        return iso


def run_quiet_inbox_tick(db, now=None):
    """Hourly tick: one founder email per quiet inbox per episode."""
    try:
        if not enabled():
            return {'status': 'disabled'}
        quiet = quiet_inboxes(db, now)
        sent = 0
        for q in quiet:
            key = f'safety_net:quiet_inbox:{q["user_id"]}:{q["since"]}'
            try:
                if not db.claim_app_state(key, 'sent'):
                    continue
            except Exception as exc:  # noqa: BLE001
                print(f'[safety-net] claim failed, not sending: {type(exc).__name__}')
                continue
            body = '\n'.join([
                f"{q['email']}'s last {q['zero_letters']} letters read 0 emails from "
                f'her inbox. She usually has about {q["usual"]}. Google still says we '
                'are connected, so this is not the six-month Gmail check-in.', '',
                'Her letters are still going out, built only from items we saved '
                f'earlier, so anything new since {_pretty_day(q["since"])} is not in them.',
                '',
                'Likely causes: a Gmail filter or forwarding change on her side, a '
                'search that stopped matching her mail, or a school break with no '
                'mail at all. If her school is on break, ignore this.', '',
                'To stop these alerts: set SAFETY_NET_ALARMS=0.'])
            try:
                from notifications import send_alert_email
                send_alert_email(
                    f'[DailyNest] A connected inbox has gone quiet: {q["email"]}',
                    body, db=db, kind='incident', incident_key=key)
                sent += 1
                print(f'[safety-net] quiet inbox: {q["email"]} zeros={q["zero_letters"]}')
            except Exception as exc:  # noqa: BLE001
                print(f'[safety-net] quiet inbox email failed: {type(exc).__name__}')
        return {'status': 'complete', 'quiet': len(quiet), 'sent': sent}
    except Exception as exc:  # noqa: BLE001
        print(f'[safety-net] quiet inbox tick failed: {type(exc).__name__}')
        return {'status': 'error'}


def report_lines(db, day=None):
    """For the morning note: family labels of inboxes that are quiet now."""
    try:
        labels = []
        for q in quiet_inboxes(db):
            email = (q.get('email') or '').strip().lower()
            labels.append(email.split('@')[0] if '@' in email else email)
        return {'quiet_inboxes': labels, 'status': 'complete'}
    except Exception as exc:  # noqa: BLE001
        print(f'[safety-net] report lines failed: {type(exc).__name__}')
        return {'quiet_inboxes': [], 'status': 'unavailable'}
