"""The simple letter, emailed to the founder each morning as a test.

Founder 2026-10-26: "Let's run it for me for a couple days, then i'll ask 3
volunteers."

The simple letter (simple_letter.py: one AI call reads the family's emails
and writes the whole letter, code only checks every date, time and place
against an exact quote) was reachable only from the admin writer bake-off
and was never emailed. This module runs it by itself, once a day, so the
founder can lay it beside her real 7am letter and compare.

What it is, and what it refuses to be:

* Written by Claude (`WRITER_MODEL`, sent straight to Anthropic), not by the
  live writer, which is Grok. If the Claude account is off the morning brings
  a short note saying so, never a letter written by someone else.
* Founder only (`ALLOWLIST`). Volunteers need a code change to the list and
  a decision on who receives their copy: today every copy goes to the
  founder's own address (`oneshot_digest.shadow_recipient()`), never to the
  family it was built from.
* Once per family per LOCAL day, and only in the quiet hours before the real
  letter: the family's clock must read 04:00 to 05:59 and the bake-off quiet
  window (`oneshot_digest.bakeoff_quiet_now`) must be open.
* Customer letters come first, all the way through. It skips a tick while
  any real letter is being written, takes the bake-off lock without waiting
  (one family at a time, never beside the admin bake-off), and looks again
  after the inbox read, right before the expensive model call: if a real
  letter started meanwhile it gives way ("yielded") and a later tick starts
  over without spending an attempt.
* Nothing is saved to the family's tables. The letter is built from the
  inbox read, printed with the letter's own renderer and mailed. The only
  things kept are the simple letter's own run file (its memory for the next
  day), a small per-day run state, and the built letter's bytes until they
  are confirmed sent.
* Started today is not finished today. One small state per family per local
  day (`simple_letter_daily:<user_id>:<local date>`) says where the run is:
  `started:N` / `built:N` (N = attempt number), `yielded:N`, and the
  terminal `sent`, `noted`, `gave_up`, `missed`. The values hold no
  timestamps, so `app_state.claim` stays an atomic guard. A run that died
  is retried (at most MAX_ATTEMPTS). A built letter whose send did not
  confirm is re-sent from the stashed bytes with the same Resend
  idempotency key, never rebuilt, so it can never arrive twice. A send
  that raised is UNCERTAIN, never "could not be built". Anything not
  finished by 06:00 on the family's clock gets one short "missed" note.
* Tomorrow's memory is verified. If the run file did not save it is saved
  once more; if that fails too the letter says so and a recovery copy is
  kept in app_state, restored by the next run.

Kill switch `SIMPLE_LETTER_DAILY` (unset = ON, `0/false/no/off` = off),
read at call time. `SIMPLE_LETTER_DAILY_ACCOUNTS` (comma list) may only
narrow the allowlist. Every failure is logged as `[simple-letter-daily]`
and swallowed: nothing here may ever raise into the scheduler.
"""
import html as _html
import json
import os
import re
from datetime import date as _date, datetime, time as _time, timedelta, timezone
from zoneinfo import ZoneInfo

import app_state

ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})

# The family's own clock must read inside this window (start inclusive, end
# exclusive): after the overnight work, well before the real letter.
LOCAL_START_HOUR = 4
LOCAL_END_HOUR = 6

# Founder 2026-10-26: "yes change it to claude". A direct Claude trial model
# (oneshot_digest.DIRECT_CLAUDE_TRIAL_MODELS), so the Grok switch does not
# remap it to Grok.
WRITER_MODEL = 'claude-opus-5-5'

# Builds that may be started, and sends of a built letter that may be
# tried, for one family on one local day.
MAX_ATTEMPTS = 3
# A recovery copy of the run file is looked for this many days back.
RECOVERY_DAYS = 7
# States that end the day's work.
TERMINAL = frozenset({'sent', 'noted', 'gave_up', 'missed'})

SUBJECT_PREFIX = '[Test: simple letter] '
FAILURE_SUBJECT = SUBJECT_PREFIX + 'could not be built today'
UNSURE_SUBJECT = SUBJECT_PREFIX + 'built, but may not have arrived'
MISSED_SUBJECT = SUBJECT_PREFIX + 'none made it this morning'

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
BANNER_BODY = ('This is the simple letter, written by Claude from your '
               'inbox this morning. Your real DailyNest letter still comes '
               'at its usual time, unchanged. Compare the two.')
MEMORY_WARNING = ("Tomorrow's memory did not save, so tomorrow's test "
                  "letter may forget older items.")


def _banner_html(reasons=None, memory_lost=False):
    extra = ''
    if reasons:
        extra += (
            '<p style="margin:8px 0 0 0;font-size:14px;line-height:1.5;">'
            'The checker flagged this one: '
            + _html.escape(', '.join(str(r) for r in reasons)) + '</p>')
    if memory_lost:
        extra += (
            '<p style="margin:8px 0 0 0;font-size:14px;line-height:1.5;">'
            + _html.escape(MEMORY_WARNING) + '</p>')
    return (
        '<div style="background:#FDF8F3;border:1px solid #E4DCD0;'
        'border-left:4px solid #E8726A;border-radius:12px;'
        'padding:14px 16px;margin:0 0 16px 0;color:#1A1A1F;'
        'font-family:Nunito,Arial,sans-serif;font-size:15px;'
        'line-height:1.5;">'
        '<p style="margin:0;"><strong>' + _html.escape(BANNER_TITLE)
        + '</strong> ' + _html.escape(BANNER_BODY) + '</p>'
        + extra + '</div>')


def _banner_text(reasons=None, memory_lost=False):
    lines = [f'{BANNER_TITLE} {BANNER_BODY}']
    if reasons:
        lines.append('The checker flagged this one: '
                     + ', '.join(str(r) for r in reasons))
    if memory_lost:
        lines.append(MEMORY_WARNING)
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


def _send_to_founder(subject, html, text, idempotency_key=None):
    """The one place this module mails. `idempotency_key` is stable per
    family per day per kind of mail, so a retry of the same bytes can never
    deliver twice."""
    import oneshot_digest
    from email_service import send_email
    to = oneshot_digest.shadow_recipient()
    send_email(to, subject, html, text_body=text or None,
               idempotency_key=idempotency_key)
    return to


def _send_note(user_email, subject, sentence, idempotency_key):
    """One short plain note, so a day with no letter is never silent.
    Returns True when it went out."""
    html = ('<div style="font-family:Nunito,Arial,sans-serif;font-size:15px;'
            'line-height:1.5;color:#1A1A1F;"><p>'
            + _html.escape(sentence) + '</p></div>')
    try:
        to = _send_to_founder(subject, html, sentence,
                              idempotency_key=idempotency_key)
        _log(f'note sent for {user_email} -> {to}: {subject} | {sentence}')
        return True
    except Exception as e:
        _log(f'note could not be sent for {user_email}: '
             f'{type(e).__name__}: {e}')
        return False


# ---------------------------------------------------------------------------
# One small state per family per local day
# ---------------------------------------------------------------------------

def _key(user_id, local_date):
    return f'simple_letter_daily:{user_id}:{local_date}'


def _artifact_key(user_id, local_date):
    return f'simple_letter_daily:artifact:{user_id}:{local_date}'


def _parse_state(value):
    """'started:2' -> ('started', 2); 'sent' -> ('sent', 0);
    None -> (None, 0)."""
    if value is None:
        return None, 0
    kind, _sep, num = str(value).partition(':')
    try:
        return kind, int(num) if num else 0
    except ValueError:
        return kind, 0


def _move(key, value):
    """Atomically move the day's state to `value`. True only when it
    changed. Never raises: a state that could not be written is logged and
    reads as not moved."""
    try:
        return bool(app_state.claim(key, value))
    except Exception as e:
        _log(f'state {key} -> {value} not written: {type(e).__name__}: {e}')
        return False


def _close(key, state):
    """Move to a terminal state and drop the stashed letter, which is only
    needed to re-send."""
    moved = _move(key, state)
    try:
        app_state.delete(key + ':letter')
    except Exception as e:
        _log(f'stash {key} not removed: {type(e).__name__}: {e}')
    return moved


def _describe(kind, n):
    if kind == 'started':
        return f'a build started (try {n}) but never finished'
    if kind == 'built':
        return (f'the letter was built (try {n}) but sending it never '
                'confirmed, so it may not have arrived')
    if kind == 'yielded':
        return ('it stepped aside for a customer letter being written and '
                'did not get another turn')
    return str(kind)


# ---------------------------------------------------------------------------
# Tomorrow's memory
# ---------------------------------------------------------------------------

def _restore_memory(user_id, user_email, local_date):
    """If an earlier day's run file never saved but its recovery copy is in
    app_state, save it now so the builder loads it as yesterday's memory.
    Only a copy newer than the run already on file is restored. Never
    raises."""
    try:
        import simple_letter
        prev = simple_letter.load_previous_run(
            user_email, local_date, user_id=user_id)
        prev_day = str((prev or {}).get('today') or '')
        today = _date.fromisoformat(local_date)
        for back in range(1, RECOVERY_DAYS + 1):
            day = (today - timedelta(days=back)).isoformat()
            if day <= prev_day:
                return
            key = _artifact_key(user_id, day)
            raw = app_state.get(key)
            if raw is None:
                continue
            artifact = json.loads(raw)
            when = datetime.combine(
                _date.fromisoformat(str(artifact.get('today') or day)[:10]),
                _time(6, 0))
            if simple_letter.save_run(user_email, artifact, now=when):
                app_state.delete(key)
                _log(f'restored the run file for {user_email} from {day}')
            else:
                _log(f'recovery copy for {user_email} from {day} could not '
                     'be saved yet')
            return
    except Exception as e:
        _log(f'memory restore skipped for {user_email}: '
             f'{type(e).__name__}: {e}')


def _memory_saved(parsed, user_id, user_email, local_date):
    """Did tomorrow's memory (the run file) save? Retries the save once,
    and if it still fails keeps a recovery copy in app_state for the next
    run to restore. Returns True when saved. Never raises."""
    if parsed.get('_run_saved'):
        return True
    try:
        import simple_letter
        artifact = simple_letter.build_artifact(
            parsed, parsed.get('_shadow_html') or '',
            parsed.get('_shadow_subject') or '')
        if simple_letter.save_run(user_email, artifact):
            return True
        _log(f'LOUD: the run file for {user_email} did not save twice; '
             "tomorrow's test letter may forget older items. Keeping a "
             'recovery copy.')
        app_state.set(_artifact_key(user_id, local_date),
                      json.dumps(artifact, default=str))
    except Exception as e:
        _log(f'LOUD: the run file for {user_email} could not be saved or '
             f'kept: {type(e).__name__}: {e}')
    return False


# ---------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------

CLAUDE_OFF_SENTENCE = ("Claude couldn't write it this morning: our Claude "
                       'account looks switched off, or its key was refused.')
# The judge's list minus its bare 'unauthorized', which a Gmail token
# failure says too.
_CLAUDE_OFF_PHRASES = (
    'organization has been disabled', 'organization is disabled',
    'authenticationerror', 'permissiondeniederror', 'invalid x-api-key',
    'invalid api key', 'invalid_api_key', 'credit balance is too low',
    'needs anthropic_api_key')


def _claude_unavailable(reason):
    """Does this failure read like the Claude account being off: disabled,
    key missing or refused, credit too low? `reason` is the failure text."""
    text = str(reason or '').lower()
    return any(phrase in text for phrase in _CLAUDE_OFF_PHRASES)


def _could_not_build(key, user_email, attempt, reason):
    """The build failed (not the send): one short note. If the note itself
    fails the state is left at started:N, so a later tick retries."""
    why = str(reason or 'unknown error')[:300]
    _log(f'build failed for {user_email}: {why}')
    sentence = 'The simple test letter could not be built this morning: ' + why
    if _claude_unavailable(reason):
        sentence = CLAUDE_OFF_SENTENCE + ' ' + sentence
    if _send_note(user_email, FAILURE_SUBJECT, sentence, key + ':note'):
        _close(key, 'noted')
        return 'noted'
    return 'failed'


def run_for(db, user_id, user_email, local_date, attempt=1):
    """One attempt for one family. The caller has already moved the day's
    state to started:`attempt` and holds the bake-off lock. Builds today's
    simple letter from the inbox the way the writer bake-off reads it,
    stashes it, and emails it to the founder with a test banner. Nothing is
    written to the family's tables. Never raises. Returns 'sent', 'noted'
    (a could-not-build note went out), 'yielded' (a customer letter started
    first), 'send_uncertain' (built, send did not confirm) or 'failed'."""
    key = _key(user_id, local_date)
    try:
        import oneshot_digest as od
        import simple_letter
        _restore_memory(user_id, user_email, local_date)
        emails = od._fetch_window_emails(
            user_id, 2,
            exclude_email=lambda email: od._is_roundup_email(
                email, user_email))
        children = [c for c in (db.get_user_children(user_id) or [])
                    if c.get('name')]
        emails = od._augment_gathered_emails(
            emails, children=children, one_brain=True)
        # Customer letters come first. The scheduler does not honor the
        # bake-off lock, so one can start while the inbox was being read.
        # Look again before the expensive model call; give way if so.
        if od.bakeoff_letters_in_flight():
            _log(f'yielding for {user_email}: a real letter started '
                 'during the inbox read; a later tick starts over')
            _move(key, f'yielded:{attempt}')
            return 'yielded'
        _log(f'building for {user_email} emails={len(emails or [])} '
             f'attempt={attempt}')
        parsed = od._simple_letter_shadow(
            db, user_id, user_email, emails, children, local_date,
            model=WRITER_MODEL) or {}
        if parsed.get('error'):
            raise RuntimeError(str(parsed['error']))
        shadow_html = parsed.get('_shadow_html')
        if not shadow_html:
            raise RuntimeError('the letter came back empty')
        eligibility = parsed.get('_simple_eligibility') or {}
        reasons = []
        if eligibility.get('eligible') is False:
            reasons = list(eligibility.get('reasons') or [])
        memory_lost = not _memory_saved(
            parsed, user_id, user_email, local_date)
        html = _with_banner(shadow_html, _banner_html(reasons, memory_lost))
        text = _banner_text(reasons, memory_lost) + (
            simple_letter.render_simple_text(
                parsed.get('_simple_items') or [], local_date))
        subject = _test_subject(parsed.get('_shadow_subject'))
    except Exception as e:
        return _could_not_build(
            key, user_email, attempt, f'{type(e).__name__}: {e}')
    # Built. Stash the exact bytes FIRST, then mark built, then send: a
    # send that does not confirm is re-sent from the stash, never rebuilt.
    try:
        app_state.set(key + ':letter', json.dumps(
            {'subject': subject, 'html': html, 'text': text}))
    except Exception as e:
        _log(f'letter for {user_email} could not be stashed, not sent: '
             f'{type(e).__name__}: {e}')
        return 'failed'
    if not _move(key, f'built:{attempt}'):
        return 'failed'
    try:
        to = _send_to_founder(subject, html, text, idempotency_key=key)
    except Exception as e:
        # Uncertain, not a failed build: the request may have reached
        # Resend. Never say "could not be built"; the next tick re-sends
        # the same bytes under the same key.
        _log(f'send for {user_email} did not confirm (built:{attempt}); '
             f'will re-send the stashed letter: {type(e).__name__}: {e}')
        return 'send_uncertain'
    _close(key, 'sent')
    _log(f'sent {user_email} -> {to} subject={subject!r} '
         f'eligible={eligibility.get("eligible")}')
    return 'sent'


def _resend(key, user_email, n):
    """built:N and the send never confirmed: send the stashed bytes again
    under the same idempotency key. No rebuild."""
    try:
        stash = app_state.get_json(key + ':letter')
    except Exception as e:
        _log(f'stash {key} unreadable: {type(e).__name__}: {e}')
        stash = None
    if not isinstance(stash, dict) or not stash.get('html'):
        _log(f'stash {key} is gone; cannot re-send for {user_email}')
        return _give_up(key, user_email, 'built', n)
    try:
        to = _send_to_founder(stash.get('subject') or FAILURE_SUBJECT,
                              stash['html'], stash.get('text'),
                              idempotency_key=key)
    except Exception as e:
        _log(f're-send for {user_email} did not confirm (built:{n}): '
             f'{type(e).__name__}: {e}')
        _move(key, f'built:{n + 1}')
        return 'send_uncertain'
    _close(key, 'sent')
    _log(f're-sent the stashed letter for {user_email} -> {to}')
    return 'sent'


def _give_up(key, user_email, kind, n):
    """Out of attempts. Terminal; one best-effort note."""
    if not _move(key, 'gave_up'):
        return 'already_claimed'
    if kind == 'built':
        subject = UNSURE_SUBJECT
        sentence = (f'The simple test letter was built this morning, but '
                    f'sending it never confirmed after {n} tries, so it '
                    'may not have arrived.')
    else:
        subject = FAILURE_SUBJECT
        sentence = (f'The simple test letter could not be built this '
                    f'morning after {n} tries.')
    _send_note(user_email, subject, sentence, key + ':gaveup')
    try:
        app_state.delete(key + ':letter')
    except Exception:
        pass
    return 'gave_up'


def _missed(key, user_email):
    """After the family's 05:59: a day that began but did not finish gets
    one short note. Cheap: never builds."""
    state = app_state.get(key)
    kind, n = _parse_state(state)
    if kind is None or kind in TERMINAL:
        return 'window_over'
    if not _move(key, 'missed'):
        return 'already_claimed'
    _send_note(
        user_email, MISSED_SUBJECT,
        'No simple test letter made it to you this morning. Last state: '
        f'{state} ({_describe(kind, n)}).', key + ':missed')
    try:
        app_state.delete(key + ':letter')
    except Exception:
        pass
    return 'missed'


# ---------------------------------------------------------------------------
# The scheduled tick
# ---------------------------------------------------------------------------

def _advance(db, user_id, user_email, local_date):
    """Read the day's state (under the bake-off lock, so nothing else is
    running) and do the one thing it calls for."""
    key = _key(user_id, local_date)
    kind, n = _parse_state(app_state.get(key))
    if kind is None:
        attempt = 1
    elif kind == 'yielded':
        attempt = max(n, 1)            # a yield spends no attempt
    elif kind == 'started':
        # The lock is held and nothing is running, so that run died.
        if n >= MAX_ATTEMPTS:
            return _give_up(key, user_email, kind, n)
        attempt = n + 1
    elif kind == 'built':
        if n >= MAX_ATTEMPTS:
            return _give_up(key, user_email, kind, n)
        return _resend(key, user_email, n)
    else:
        return 'already_done'          # sent, noted, gave_up or missed
    if not _move(key, f'started:{attempt}'):
        return 'already_claimed'
    return run_for(db, user_id, user_email, local_date, attempt)


def run_scheduled(now_utc=None, db=None):
    """One scheduler tick (every 15 minutes). For each allowed family:
    inside the window (and the quiet hours) it builds and emails today's
    test letter, recovering a run that died or a send that did not
    confirm; after the window it sends one short note for a day that did
    not finish. One family after another. Returns a small dict for tests
    and logs: {'status': ..., 'results': {email: outcome}}. Never
    raises."""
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
        local = local_now(user, now_utc)
        after_window = local.hour >= LOCAL_END_HOUR
        if not after_window:
            if not in_local_window(user, now_utc) or (
                    not od.bakeoff_quiet_now(now_utc)):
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
        local_date = local.date().isoformat()
        if after_window:
            return _missed(_key(user_id, local_date), email)
        return _advance(db, user_id, email, local_date)
    except Exception as e:
        _log(f'{email} failed: {type(e).__name__}: {e}')
        return 'error'
    finally:
        if lock_held:
            od._BAKEOFF_LOCK.release()
