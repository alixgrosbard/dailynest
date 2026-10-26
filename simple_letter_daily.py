"""The simple letter, emailed to the founder each morning as a test.

Founder 2026-10-26: "Let's run it for me for a couple days, then i'll ask 3
volunteers."

The simple letter (simple_letter.py: one AI call reads the family's emails
and writes the whole letter, code only checks every date, time and place
against an exact quote) was reachable only from the admin writer bake-off
and was never emailed. This module runs it by itself, once a day, so the
founder can lay it beside her real 7am letter and compare.

What it is, and what it refuses to be:

* Founder only (`ALLOWLIST`). Volunteers need a code change to the list and
  a decision on who receives their copy: today every copy goes to the
  founder's own address (`oneshot_digest.shadow_recipient()`), never to the
  family it was built from.
* Once per family per LOCAL day, and only in the quiet hours before the real
  letter: the family's clock must read 04:00 to 05:59 and the bake-off quiet
  window (`oneshot_digest.bakeoff_quiet_now`) must be open.
* Never beside a real letter or a bake-off. It skips the tick while any
  real letter is being written, takes the bake-off lock without waiting, and
  gives it back when done, so it is one family at a time and never in
  parallel with the admin bake-off.
* Nothing is saved to the family's tables. The letter is built from the
  inbox read, printed with the letter's own renderer and mailed. The only
  thing kept is the simple letter's own run file (the shadow HTML and the
  `.simple.json` ledger of the emails behind it), which is its memory for
  the next day.
* A day that cannot be built sends the founder one short plain note, so
  silence is never ambiguous.

Kill switch `SIMPLE_LETTER_DAILY` (unset = ON, `0/false/no/off` = off),
read at call time. `SIMPLE_LETTER_DAILY_ACCOUNTS` (comma list) may only
narrow the allowlist. Every failure is logged as `[simple-letter-daily]`
and swallowed: nothing here may ever raise into the scheduler.
"""
import html as _html
import os
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})

# The family's own clock must read inside this window (start inclusive, end
# exclusive): after the overnight work, well before the real letter.
LOCAL_START_HOUR = 4
LOCAL_END_HOUR = 6

SUBJECT_PREFIX = '[Test: simple letter] '
FAILURE_SUBJECT = SUBJECT_PREFIX + 'could not be built today'

_OFF_VALUES = ('0', 'false', 'no', 'off')
_DEFAULT_ZONE = 'America/New_York'


def enabled():
    """Kill switch: unset = ON; 0/false/no/off turns it off. Read at call
    time."""
    raw = (os.environ.get('SIMPLE_LETTER_DAILY') or '').strip().lower()
    return raw not in _OFF_VALUES


def allowed_emails():
    """The allowlist, narrowed by SIMPLE_LETTER_DAILY_ACCOUNTS when that is
    set. The env list can only subtract: an address that is not on the
    allowlist is ignored there, never admitted."""
    allowed = {e.strip().lower() for e in ALLOWLIST}
    raw = (os.environ.get('SIMPLE_LETTER_DAILY_ACCOUNTS') or '').strip()
    if not raw:
        return frozenset(allowed)
    wanted = {e.strip().lower() for e in raw.split(',') if e.strip()}
    return frozenset(e for e in wanted if e in allowed)


def _log(message):
    print(f'[simple-letter-daily] {message}')


def _zone_for(user):
    name = str((user or {}).get('timezone') or _DEFAULT_ZONE)
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo(_DEFAULT_ZONE)


def local_now(user, now_utc):
    """The family's own wall clock for the instant `now_utc`."""
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    return now_utc.astimezone(_zone_for(user))


def in_local_window(user, now_utc):
    """True only when the family's clock reads 04:00 to 05:59."""
    return LOCAL_START_HOUR <= local_now(user, now_utc).hour < LOCAL_END_HOUR


def _is_inactive(user):
    """users.is_active: 0 means the account was switched off. A missing or
    NULL value counts as active, the same reading the rest of the code
    uses."""
    value = (user or {}).get('is_active')
    if value is None:
        return False
    return str(value).strip().lower() in ('0', 'false', 'no', 'off')


# ---------------------------------------------------------------------------
# The email itself
# ---------------------------------------------------------------------------

BANNER_TITLE = 'Test letter, just for you.'
BANNER_BODY = ('This is the simple letter built from your inbox this '
               'morning. Your real DailyNest letter still comes at its '
               'usual time, unchanged. Compare the two.')


def _banner_html(reasons=None):
    flagged = ''
    if reasons:
        flagged = (
            '<p style="margin:8px 0 0 0;font-size:14px;line-height:1.5;">'
            'The checker flagged this one: '
            + _html.escape(', '.join(str(r) for r in reasons)) + '</p>')
    return (
        '<div style="background:#FDF8F3;border:1px solid #E4DCD0;'
        'border-left:4px solid #E8726A;border-radius:12px;'
        'padding:14px 16px;margin:0 0 16px 0;color:#1A1A1F;'
        'font-family:Nunito,Arial,sans-serif;font-size:15px;'
        'line-height:1.5;">'
        '<p style="margin:0;"><strong>' + _html.escape(BANNER_TITLE)
        + '</strong> ' + _html.escape(BANNER_BODY) + '</p>'
        + flagged + '</div>')


def _banner_text(reasons=None):
    lines = [f'{BANNER_TITLE} {BANNER_BODY}']
    if reasons:
        lines.append('The checker flagged this one: '
                     + ', '.join(str(r) for r in reasons))
    return '\n'.join(lines) + '\n\n'


def _with_banner(html, banner):
    """Put the banner right after <body ...> when the letter has one, else
    in front of everything."""
    html = html or ''
    match = re.search(r'<body[^>]*>', html, re.IGNORECASE)
    if match:
        return html[:match.end()] + banner + html[match.end():]
    return banner + html


def _test_subject(shadow_subject):
    """The simple letter's own subject under the test label. The renderer
    hands it back as '[simple letter] <subject>'; that prefix is replaced."""
    subject = str(shadow_subject or '').strip()
    if subject.lower().startswith('[simple letter]'):
        subject = subject[len('[simple letter]'):].strip()
    return SUBJECT_PREFIX + (subject or 'DailyNest')


def _send_to_founder(subject, html, text):
    import oneshot_digest
    from email_service import send_email
    to = oneshot_digest.shadow_recipient()
    send_email(to, subject, html, text_body=text or None)
    return to


def _send_failure_note(user_email, reason):
    """One short plain note so a day with no letter is never silent."""
    why = str(reason or 'unknown error')[:300]
    sentence = ('The simple test letter could not be built this morning: '
                + why)
    html = ('<div style="font-family:Nunito,Arial,sans-serif;font-size:15px;'
            'line-height:1.5;color:#1A1A1F;"><p>'
            + _html.escape(sentence) + '</p></div>')
    try:
        to = _send_to_founder(FAILURE_SUBJECT, html, sentence)
        _log(f'failure note sent for {user_email} -> {to}: {why}')
        return True
    except Exception as e:
        _log(f'failure note could not be sent for {user_email}: '
             f'{type(e).__name__}: {e}')
        return False


def run_for(db, user_id, user_email):
    """Build today's simple letter for one family and email it to the
    founder with a test banner. The inbox is read the way the writer
    bake-off reads it. Nothing is written to the family's tables. Never
    raises. Returns 'sent', 'failure_note' or 'failed'."""
    try:
        import oneshot_digest as od
        import simple_letter
        emails = od._fetch_window_emails(
            user_id, 2,
            exclude_email=lambda email: od._is_roundup_email(
                email, user_email))
        children = [c for c in (db.get_user_children(user_id) or [])
                    if c.get('name')]
        emails = od._augment_gathered_emails(
            emails, children=children, one_brain=True)
        today_iso = od._family_today_iso(db.get_user(user_id))
        _log(f'building for {user_email} emails={len(emails or [])}')
        parsed = od._simple_letter_shadow(
            db, user_id, user_email, emails, children, today_iso)
        parsed = parsed or {}
        if parsed.get('error'):
            raise RuntimeError(str(parsed['error']))
        shadow_html = parsed.get('_shadow_html')
        if not shadow_html:
            raise RuntimeError('the letter came back empty')
        eligibility = parsed.get('_simple_eligibility') or {}
        reasons = []
        if eligibility.get('eligible') is False:
            reasons = list(eligibility.get('reasons') or [])
        html = _with_banner(shadow_html, _banner_html(reasons))
        text = _banner_text(reasons) + simple_letter.render_simple_text(
            parsed.get('_simple_items') or [], today_iso)
        subject = _test_subject(parsed.get('_shadow_subject'))
        to = _send_to_founder(subject, html, text)
        _log(f'sent {user_email} -> {to} subject={subject!r} '
             f'eligible={eligibility.get("eligible")}')
        return 'sent'
    except Exception as e:
        reason = f'{type(e).__name__}: {e}'[:300]
        _log(f'build failed for {user_email}: {reason}')
        sent = _send_failure_note(user_email, reason)
        return 'failure_note' if sent else 'failed'


# ---------------------------------------------------------------------------
# The scheduled tick
# ---------------------------------------------------------------------------

def _claim_key(user_id, local_date_iso):
    return f'simple_letter_daily:{user_id}:{local_date_iso}'


def _claim_today(user_id, local_date_iso):
    """Spend the family's one run for this local day. True only for the
    first caller. The value is the date itself (not a clock stamp): the
    claim is True only when the stored value differs, so a stamp that
    changes on every call would let a second tick win again."""
    import app_state
    return bool(app_state.claim(_claim_key(user_id, local_date_iso),
                                local_date_iso))


def run_scheduled(now_utc=None, db=None):
    """One scheduler tick (every 15 minutes). Builds and emails today's test
    letter for each allowed family whose clock is inside the window, at
    most once per local day, one family after another. Returns a small
    dict for tests and logs: {'status': ..., 'results': {email: outcome}}.
    Never raises."""
    summary = {'status': 'off', 'results': {}}
    try:
        if not enabled():
            return summary
        import oneshot_digest as od
        now_utc = now_utc or datetime.now(timezone.utc)
        if now_utc.tzinfo is None:
            now_utc = now_utc.replace(tzinfo=timezone.utc)
        if od.bakeoff_running():
            summary['status'] = 'bakeoff_running'
            _log('skipped this tick: a bake-off is running')
            return summary
        summary['status'] = 'done'
        if db is None:
            from database import Database
            db = Database()
        for email in sorted(allowed_emails()):
            summary['results'][email] = _tick_one(
                od, db, email, now_utc)
    except Exception as e:
        summary['status'] = 'error'
        _log(f'tick failed: {type(e).__name__}: {e}')
    return summary


def _tick_one(od, db, email, now_utc):
    """One family on one tick. Returns the outcome word. Never raises."""
    lock_held = False
    try:
        user = db.get_user_by_email(email)
        if not user:
            return 'no_user'
        if _is_inactive(user):
            return 'inactive'
        if not in_local_window(user, now_utc) or not od.bakeoff_quiet_now(
                now_utc):
            return 'outside_window'
        if od.bakeoff_letters_in_flight():
            _log(f'skipped {email}: a real letter is being written; '
                 'will try again next tick')
            return 'letters_in_flight'
        if not od._BAKEOFF_LOCK.acquire(blocking=False):
            _log(f'skipped {email}: the bake-off lock is held; '
                 'will try again next tick')
            return 'lock_busy'
        lock_held = True
        user_id = user.get('id') or user.get('user_id')
        local_date = local_now(user, now_utc).date().isoformat()
        if not _claim_today(user_id, local_date):
            return 'already_claimed'
        return run_for(db, user_id, email)
    except Exception as e:
        _log(f'{email} failed: {type(e).__name__}: {e}')
        return 'error'
    finally:
        if lock_held:
            od._BAKEOFF_LOCK.release()
