"""A family whose Gmail access died still gets a briefing.

Alix, 2026-11-01 ("yes" to the never-go-silent rule). Until now a dead
Google token meant the scheduler skipped the household entirely: no job,
no letter, no word to the co-parent. The family's first signal that
anything was wrong was silence, which reads as "DailyNest broke", and the
only thing that could bring them back was a separate reconnect email.

Now the scheduled slot still runs. When the inbox cannot be read, the
letter is built from what we already have (the family's saved open events
and real to-dos, the published school days, anything they texted or
uploaded) and opens with one block: we can't see your inbox right now,
when the check-in ended, and the family's own one-tap button. The
co-parent's copy carries the same block. Nothing is invented: every row
is a stored row in the store's own words, through the same filters the
empty-letter rescue uses.

Guards, all fail-closed to "no letter": the switch, an account that is
stopped, paused or has never had a letter, a family with nothing saved
(a blank briefing is never mailed; the recovery emails still go), and a
letter already sent today. Fail-open on any error: the lapse is still
recorded and the reconnect email still goes, exactly as before.

Kill switch RECONNECT_LETTER (unset = ON, '0' = the old skip).
"""

import html as _html
import os
from datetime import date, datetime, timezone

FLAG = 'RECONNECT_LETTER'
MARKER = '<!--dn-reconnect-->'
BUTTON = 'Reauthorize Gmail'
HORIZON_DAYS = 60


def enabled():
    value = (os.environ.get(FLAG) or '').strip().lower()
    return value not in ('0', 'false', 'no', 'off')


def _local_today(user):
    try:
        from zoneinfo import ZoneInfo
        zone = ZoneInfo(user.get('timezone') or 'America/New_York')
    except Exception:
        zone = timezone.utc
    return datetime.now(zone).date().isoformat()


def eligibility(db, user, today_iso=None):
    """'' when a letter may be built, else the one-word reason it may not."""
    if not enabled():
        return 'switch_off'
    if not user or not user.get('id'):
        return 'no_user'
    if not user.get('is_active', 1):
        return 'inactive'
    if user.get('digests_stopped_at'):
        return 'service_stopped'
    if not user.get('reauth_required_at'):
        return 'inbox_readable'
    uid = user['id']
    today_iso = today_iso or _local_today(user)
    try:
        if db.is_paused(uid, today_iso=today_iso):
            return 'paused'
    except Exception:
        return 'pause_unknown'
    try:
        if not db.get_user_digest_history(uid, limit=1):
            return 'never_had_a_letter'
    except Exception:
        return 'history_unknown'
    try:
        if not db.has_continuing_service_for_outreach(uid):
            return 'service_not_active'
    except Exception:
        return 'service_unknown'
    return ''


def lapse_day(user):
    raw = str(user.get('reauth_required_at') or '')[:10]
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


# Alix 2026-11-02: the letter keeps going however long the lapse lasts
# ("dont do it after a week"), and the block on top gets firmer with time.
# Three wordings, picked by how many days the inbox has been unreadable;
# the day named is the lapse day on the record, never a guess.
WEEK_TWO_DAYS = 7
WEEK_THREE_DAYS = 14


def stage(user, today_iso=None):
    """0 (first week), 1 (second week) or 2 (third week on) since the lapse."""
    lapsed = lapse_day(user)
    if not lapsed:
        return 0
    try:
        today = date.fromisoformat(str(today_iso or _local_today(user))[:10])
    except ValueError:
        return 0
    days = (today - lapsed).days
    if days >= WEEK_THREE_DAYS:
        return 2
    if days >= WEEK_TWO_DAYS:
        return 1
    return 0


def _wording(stage_no, lapsed):
    day = lapsed.strftime('%b %-d') if lapsed else ''
    if stage_no == 2 and day:
        return ('This briefing is running on old information.',
                f"We haven't been able to read your inbox since {day}, so "
                'new events and to-dos are missing. Reauthorize Gmail to '
                'get them back.')
    if stage_no >= 1 and day:
        return ("Still can't see your inbox.",
                f'This briefing only has what we saved before {day}. '
                "Anything new since then isn't in it.")
    return ("We can't see your inbox to include new events & to-dos.",
            'Reauthorize Gmail access to keep DailyNest emails coming.')


def notice(user, base_url='https://dailynest.io', today_iso=None):
    """The block at the top of the letter. Dates only from the record."""
    from email_service import gmail_renewal_link
    url = gmail_renewal_link(str(user['id']), base_url=base_url)
    lapsed = lapse_day(user)
    stage_no = stage(user, today_iso)
    lead, body = _wording(stage_no, lapsed)
    return {
        'lead': lead,
        'body': body,
        'stage': stage_no,
        'lapsed': lapsed.isoformat() if lapsed else '',
        'button': BUTTON,
        'url': url,
        'account': user.get('email') or '',
    }


def build(db, user, today_iso=None, children=None):
    """The letter's rows, from the store only. None when there is nothing."""
    import oneshot_digest as od
    uid = str(user['id'])
    today_iso = today_iso or _local_today(user)
    if children is None:
        try:
            children = db.get_user_children(uid) or []
        except Exception:
            children = []
    parsed = {'_one_brain_two_layer': True, 'events': [], 'action_items': [],
              '_reconnect_letter': True, '_email_count': 0}
    try:
        open_events = db.get_week_ahead_events(
            uid, as_of=today_iso, horizon_days=HORIZON_DAYS) or []
    except Exception as exc:
        print(f'[reconnect-letter] events unreadable (non-fatal): {exc}')
        open_events = []
    try:
        open_actions = db.get_open_action_items(uid, as_of=today_iso) or []
    except Exception as exc:
        print(f'[reconnect-letter] to-dos unreadable (non-fatal): {exc}')
        open_actions = []
    parsed = od.fill_empty_letter_from_store(
        parsed, open_actions, open_events, children=children,
        today_iso=today_iso)
    try:
        parsed = od.stamp_stored_school_days(
            db, uid, user.get('email'), parsed, today_iso)
    except Exception as exc:
        print(f'[reconnect-letter] school days skipped (non-fatal): {exc}')
    if not od.letter_has_any_row(parsed):
        try:
            parsed = od.recover_published_school_days(
                parsed, children, today_iso, db=db, user_id=uid,
                user_email=user.get('email'))
        except Exception as exc:
            print(f'[reconnect-letter] published days skipped (non-fatal): {exc}')
    if not od.letter_has_any_row(parsed):
        return None
    for key in ('events', 'action_items'):
        for row in parsed.get(key) or []:
            if isinstance(row, dict):
                row['_from_store'] = True
    return parsed


def send_after_pause(db, user_id, job_id=None, recipient_emails=None,
                     base_url=None, trigger_source=None):
    """Called from the re-auth pause handler. Never raises. True = sent."""
    try:
        user = db.get_user(user_id)
        reason = eligibility(db, user)
        if reason:
            print(f'[reconnect-letter] no letter for {user_id}: {reason}')
            return False
        base_url = base_url or 'https://dailynest.io'
        email = (user.get('email') or '').strip()
        if not recipient_emails:
            try:
                recipient_emails = [r['email'] for r in
                                    (db.get_user_recipients(user_id) or [])
                                    if r.get('email')]
            except Exception:
                recipient_emails = []
            if email and email not in recipient_emails:
                recipient_emails.insert(0, email)
        if not recipient_emails:
            print(f'[reconnect-letter] no recipients for {email or user_id}')
            return False
        from main import _already_sent_recently
        if job_id and _already_sent_recently(db, user_id, job_id, email):
            print(f'[reconnect-letter] {email}: a letter already went out today')
            return False
        today_iso = _local_today(user)
        parsed = build(db, user, today_iso)
        if not parsed:
            print(f'[reconnect-letter] {email}: nothing saved to send; the '
                  f'reconnect email is the only word today')
            return False
        # Every row came from this family's own store. The send path's
        # account screen refuses any row that names no owner, and on
        # 2026-11-02 that refused all five reconnect letters ("blocked 45
        # item(s) from another account"). Stamp the owner the way the live
        # path does, right before the sender sees the rows.
        from account_boundary import carry_source_owner
        parsed = carry_source_owner(str(user_id), parsed)
        from digest_sender import DigestSender
        sender = DigestSender(None, base_url, db, user_id=user_id)
        sender._oneshot_path = True
        sender._cached_user_email = email
        sender._reconnect_notice = notice(user, base_url, today_iso)
        try:
            lapsed = lapse_day(user)
            stamp = datetime.now(timezone.utc)
            sender._subject_override = (
                'Reconnect Gmail to keep your DailyNest briefing · '
                + (lapsed or stamp.date()).strftime('%b %-d'))
        except Exception:
            pass
        try:
            import overnight_hold as _onh
            _onh.maybe_park(sender, db, user, job_id,
                            trigger_source=trigger_source)
        except Exception as exc:  # noqa: BLE001
            print(f'[reconnect-letter] overnight hold skipped (non-fatal): {exc}')
        rows = len(parsed.get('events') or []) + len(parsed.get('action_items') or [])
        ok = sender.generate_and_send(recipient_emails, parsed, 0)
        print(f'[reconnect-letter] {email}: {"sent" if ok else "not sent"} '
              f'({rows} saved rows, {len(recipient_emails)} recipient(s))')
        return bool(ok)
    except Exception as exc:  # noqa: BLE001
        print(f'[reconnect-letter] failed open (no letter): {exc}')
        return False


_CARD = ('font-family:Nunito,Arial,sans-serif;font-size:15px;line-height:1.5;'
         'color:#1A1A1F;background:#FFF4F3;border:1px solid #E8726A;'
         'border-radius:12px;padding:14px 16px;margin:18px 0 0 0;')
_BTN = ('display:inline-block;background:#E8726A;color:#ffffff;padding:11px 20px;'
        'border-radius:999px;text-decoration:none;font-weight:700;'
        'font-size:15px;margin:10px 0 2px 0;')


def render_html(block):
    if not block:
        return ''
    account = block.get('account') or ''
    hint = (f'<div style="font-size:12px;color:#8A8A94;margin-top:6px;">'
            f'Tap, then confirm with Google as {_html.escape(account)}.</div>'
            if account else '')
    return (MARKER + f'<div style="{_CARD}">'
            f'<strong style="font-weight:800;color:#E8726A;">'
            f'{_html.escape(block["lead"])}</strong> '
            f'{_html.escape(block["body"])}<br>'
            f'<a href="{_html.escape(block["url"], quote=True)}" style="{_BTN}">'
            f'{_html.escape(block["button"])} &rarr;</a>{hint}</div>')


def render_text(block):
    if not block:
        return []
    lines = [f'{block["lead"]} {block["body"]}',
             f'{block["button"]}: {block["url"]}']
    if block.get('account'):
        lines.append(f'Tap, then confirm with Google as {block["account"]}.')
    lines.append('')
    return lines
