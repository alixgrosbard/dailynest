"""Test letters, emailed to the founder each morning.

Founder 2026-10-26: "Let's run it for me for a couple days, then i'll ask 3
volunteers." Each morning she lays three letters side by side:

1. Her real 7am letter, written by the live writer. Not touched here.
2. Today's regular letter code, written by Claude (the `current` lane). Built
   exactly as the writer bake-off builds a non-simple writer's letter:
   `oneshot_digest.send_shadow_digest(..., send=False)`.
3. The simple letter, written by Claude (the `simple` lane). The simple
   letter (simple_letter.py: one AI call reads the family's emails and
   writes the whole letter, code only checks every date, time and place
   against an exact quote) was reachable only from the admin writer
   bake-off and was never emailed.

What it is, and what it refuses to be:

* Written by Claude (`WRITER_MODEL`, sent straight to Anthropic), not by the
  live writer, which is Grok. If the Claude account is off the morning brings
  a short note saying so, never a letter written by someone else.
* Founder only (`ALLOWLIST`). Volunteers need a code change to the list and
  a decision on who receives their copy: today every copy goes to the
  founder's own address (`oneshot_digest.shadow_recipient()`), never to the
  family it was built from.
* Once per family per LOCAL day per lane, and only in the quiet hours before
  the real letter: the family's clock must read 04:00 to 05:59 and the
  bake-off quiet window (`oneshot_digest.bakeoff_quiet_now`) must be open.
* One build per tick. Each 15-minute tick advances the FIRST lane (`LANES`:
  simple, then current) that is not finished: build it, re-send it, give up,
  or step aside. The next tick takes the next lane, so one tick never makes
  two model calls. After the window every unfinished lane gets its note in
  one tick (notes are cheap).
* Customer letters come first, all the way through. It skips a tick while
  any real letter is being written, takes the bake-off lock without waiting
  (one family at a time, never beside the admin bake-off), and looks again
  after the inbox read, right before the expensive model call: if a real
  letter started meanwhile it gives way ("yielded") and a later tick starts
  over without spending an attempt.
* Nothing is saved to the family's tables. The letter is built from the
  inbox read, printed with the letter's own renderer and mailed. The only
  things kept are the simple letter's own run file (its memory for the next
  day), a small per-day run state per lane, and the built letter's bytes
  until they are confirmed sent.
* Started today is not finished today. One small state per lane per family
  per local day says where the run is: `started:N` / `built:N` (N = attempt
  number), `yielded:N`, and the terminal `sent`, `noted`, `gave_up`,
  `missed`. The state key (`_key`) is simple_letter_daily:<user_id>:<date>
  for the simple lane, exactly as it always was, and
  simple_letter_daily:current:<user_id>:<date> for the current lane. Each
  lane's stash, notes and Resend idempotency keys hang off its own key.
  The values hold no timestamps, so `app_state.claim` stays an atomic
  guard. A run that died is retried (at most MAX_ATTEMPTS). A built
  letter whose send did not confirm is re-sent from the stashed bytes with
  the same Resend idempotency key, never rebuilt, so it can never arrive
  twice. A send that raised is UNCERTAIN, never "could not be built".
  Anything not finished by 06:00 on the family's clock gets one short
  "missed" note, and so does a lane that never got a turn because the other
  one used the whole window.
* Tomorrow's memory is verified (simple lane only: the current lane has no
  run file). If the run file did not save it is saved once more; if that
  fails too the letter says so and a recovery copy is kept in app_state,
  restored by the next run.

Switch `SIMPLE_LETTER_DAILY` (unset = OFF since 2026-11-03; set `1` to
run), read at call time. It ran unset = ON from 2026-10-26 to 2026-11-03;
the Nov 3 CEO review paused both test lanes so the verified reader is the
one test letter the founder grades. `SIMPLE_LETTER_DAILY_ACCOUNTS` (comma list) may only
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

CURRENT_SUBJECT_PREFIX = "[Test: today's letter by Claude] "

# What oneshot_digest.send_shadow_digest puts on the front of a bake-off
# letter's HTML (`_shadow_banner_html`): a div that says it is a shadow of
# the family's letter. The current lane swaps it for its own banner.
_SHADOW_BANNER_RE = re.compile(
    r'^\s*<div[^>]*>2\.0 shadow of [^<]*</div>', re.IGNORECASE)
BASE_URL = 'https://dailynest.io'


class _Lane:
    """One of the letters sent each morning. `name` is the lane's word in
    state keys and tick results. `shadow_prefix` matches the label the
    builder puts on the front of its subject, replaced by `prefix`.
    `has_run_file` is True for the lane that keeps tomorrow's memory."""

    def __init__(self, name, prefix, label, banner_body, shadow_prefix,
                 has_run_file):
        self.name = name
        self.prefix = prefix
        self.label = label
        self.banner_body = banner_body
        self.shadow_prefix = re.compile(shadow_prefix, re.IGNORECASE)
        self.has_run_file = has_run_file
        self.failure_subject = prefix + 'could not be built today'
        self.unsure_subject = prefix + 'built, but may not have arrived'
        self.missed_subject = prefix + 'none made it this morning'


BANNER_TITLE = 'Test letter, just for you.'
BANNER_BODY = ('This is the simple letter, written by Claude from your '
               'inbox this morning. Your real DailyNest letter still comes '
               'at its usual time, unchanged. Compare the two.')
CURRENT_BANNER_BODY = (
    "This is today's regular DailyNest letter, written by Claude instead of "
    'Grok, from your inbox this morning. Your real letter still comes at '
    'its usual time, unchanged. Compare them.')

SIMPLE = _Lane('simple', SUBJECT_PREFIX, 'simple test letter', BANNER_BODY,
               r'^\[simple letter\]\s*', has_run_file=True)
CURRENT = _Lane('current', CURRENT_SUBJECT_PREFIX,
                "test copy of today's letter", CURRENT_BANNER_BODY,
                r'^\[2\.0 shadow[^\]]*\]\s*', has_run_file=False)
# Fixed order: the simple letter is the main ask and goes first.
LANES = (SIMPLE, CURRENT)

_OFF_VALUES = ('0', 'false', 'no', 'off')
_ON_VALUES = ('1', 'true', 'yes', 'on')
_DEFAULT_ZONE = 'America/New_York'


def enabled():
    """Unset = OFF (paused 2026-11-03); 1/true/yes/on turns it on. Read at
    call time."""
    raw = (os.environ.get('SIMPLE_LETTER_DAILY') or '').strip().lower()
    return raw in _ON_VALUES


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

MEMORY_WARNING = ("Tomorrow's memory did not save, so tomorrow's test "
                  "letter may forget older items.")


def _banner_html(reasons=None, memory_lost=False, lane=SIMPLE):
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
        + '</strong> ' + _html.escape(lane.banner_body) + '</p>'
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


def _test_subject(shadow_subject, lane=SIMPLE):
    """A letter's own subject under the lane's test label. The builder
    hands it back as '[simple letter] <subject>' or '[2.0 shadow ...]
    <subject>'; that prefix is replaced."""
    subject = str(shadow_subject or '').strip()
    subject = lane.shadow_prefix.sub('', subject, count=1).strip()
    return lane.prefix + (subject or 'DailyNest')


def _without_shadow_banner(html):
    """Drop the '2.0 shadow of ...' strip send_shadow_digest puts in front
    of the letter: it says the family's own letter already went out, which
    is not what this email is. Anything that does not match stays."""
    return _SHADOW_BANNER_RE.sub('', html or '', count=1)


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

def _key(user_id, local_date, lane=SIMPLE):
    """The lane's day state. The simple lane keeps the key it always had;
    every other lane gets its name in the key."""
    if lane.name == SIMPLE.name:
        return f'simple_letter_daily:{user_id}:{local_date}'
    return f'simple_letter_daily:{lane.name}:{user_id}:{local_date}'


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
    if kind is None:
        return ('it never got a turn: the other test letter used the whole '
                'window')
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


def _could_not_build(key, user_email, attempt, reason, lane=SIMPLE):
    """The build failed (not the send): one short note. If the note itself
    fails the state is left at started:N, so a later tick retries."""
    why = str(reason or 'unknown error')[:300]
    _log(f'{lane.name} build failed for {user_email}: {why}')
    sentence = f'The {lane.label} could not be built this morning: ' + why
    if _claude_unavailable(reason):
        sentence = CLAUDE_OFF_SENTENCE + ' ' + sentence
    if _send_note(user_email, lane.failure_subject, sentence, key + ':note'):
        _close(key, 'noted')
        return 'noted'
    return 'failed'


def _compose_simple(od, db, user_id, user_email, emails, children,
                    local_date):
    """The simple letter: built by the simple-letter method, banner on top,
    tomorrow's memory checked. Returns (subject, html, text, eligibility).
    Raises when it cannot be built."""
    import simple_letter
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
    return subject, html, text, eligibility


def _compose_current(od, db, user_id, user_email, emails):
    """Today's regular letter code, written by Claude, built the way the
    writer bake-off builds a non-simple writer's letter: nothing mailed
    and nothing persisted by the builder. send_shadow_digest hands back
    only the HTML and the subject, so this lane sends HTML alone.
    Returns (subject, html, text, eligibility). Raises when it cannot be
    built."""
    parsed = od.send_shadow_digest(
        db, user_id, user_email, emails=list(emails or []), days=2,
        base_url=BASE_URL, model=WRITER_MODEL, send=False) or {}
    if parsed.get('error'):
        raise RuntimeError(str(parsed['error']))
    shadow_html = parsed.get('_shadow_html')
    if not shadow_html:
        raise RuntimeError('the letter came back empty')
    html = _with_banner(_without_shadow_banner(shadow_html),
                        _banner_html(lane=CURRENT))
    subject = _test_subject(parsed.get('_shadow_subject'), CURRENT)
    return subject, html, None, {}


def run_for(db, user_id, user_email, local_date, attempt=1, lane=SIMPLE):
    """One attempt for one family and one lane. The caller has already
    moved the lane's state to started:`attempt` and holds the bake-off
    lock. Builds today's letter for the lane from the inbox the way the
    writer bake-off reads it, stashes it, and emails it to the founder
    with a test banner. Nothing is written to the family's tables. Never
    raises. Returns 'sent', 'noted' (a could-not-build note went out),
    'yielded' (a customer letter started first), 'send_uncertain' (built,
    send did not confirm) or 'failed'."""
    key = _key(user_id, local_date, lane)
    eligibility = {}
    try:
        import oneshot_digest as od
        if lane.has_run_file:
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
            _log(f'yielding {lane.name} for {user_email}: a real letter '
                 'started during the inbox read; a later tick starts over')
            _move(key, f'yielded:{attempt}')
            return 'yielded'
        _log(f'building {lane.name} for {user_email} '
             f'emails={len(emails or [])} attempt={attempt}')
        if lane.has_run_file:
            subject, html, text, eligibility = _compose_simple(
                od, db, user_id, user_email, emails, children, local_date)
        else:
            subject, html, text, eligibility = _compose_current(
                od, db, user_id, user_email, emails)
    except Exception as e:
        return _could_not_build(
            key, user_email, attempt, f'{type(e).__name__}: {e}', lane)
    # Built. Stash the exact bytes FIRST, then mark built, then send: a
    # send that does not confirm is re-sent from the stash, never rebuilt.
    try:
        app_state.set(key + ':letter', json.dumps(
            {'subject': subject, 'html': html, 'text': text}))
    except Exception as e:
        _log(f'{lane.name} letter for {user_email} could not be stashed, '
             f'not sent: {type(e).__name__}: {e}')
        return 'failed'
    if not _move(key, f'built:{attempt}'):
        return 'failed'
    try:
        to = _send_to_founder(subject, html, text, idempotency_key=key)
    except Exception as e:
        # Uncertain, not a failed build: the request may have reached
        # Resend. Never say "could not be built"; the next tick re-sends
        # the same bytes under the same key.
        _log(f'{lane.name} send for {user_email} did not confirm '
             f'(built:{attempt}); will re-send the stashed letter: '
             f'{type(e).__name__}: {e}')
        return 'send_uncertain'
    _close(key, 'sent')
    _log(f'sent {lane.name} {user_email} -> {to} subject={subject!r} '
         f'eligible={eligibility.get("eligible")}')
    return 'sent'


def _resend(key, user_email, n, lane=SIMPLE):
    """built:N and the send never confirmed: send the stashed bytes again
    under the same idempotency key. No rebuild."""
    try:
        stash = app_state.get_json(key + ':letter')
    except Exception as e:
        _log(f'stash {key} unreadable: {type(e).__name__}: {e}')
        stash = None
    if not isinstance(stash, dict) or not stash.get('html'):
        _log(f'stash {key} is gone; cannot re-send for {user_email}')
        return _give_up(key, user_email, 'built', n, lane)
    try:
        to = _send_to_founder(stash.get('subject') or lane.failure_subject,
                              stash['html'], stash.get('text'),
                              idempotency_key=key)
    except Exception as e:
        _log(f're-send for {user_email} did not confirm (built:{n}): '
             f'{type(e).__name__}: {e}')
        _move(key, f'built:{n + 1}')
        return 'send_uncertain'
    _close(key, 'sent')
    _log(f're-sent the stashed {lane.name} letter for {user_email} -> {to}')
    return 'sent'


def _give_up(key, user_email, kind, n, lane=SIMPLE):
    """Out of attempts. Terminal; one best-effort note."""
    if not _move(key, 'gave_up'):
        return 'already_claimed'
    if kind == 'built':
        subject = lane.unsure_subject
        sentence = (f'The {lane.label} was built this morning, but '
                    f'sending it never confirmed after {n} tries, so it '
                    'may not have arrived.')
    else:
        subject = lane.failure_subject
        sentence = (f'The {lane.label} could not be built this '
                    f'morning after {n} tries.')
    _send_note(user_email, subject, sentence, key + ':gaveup')
    try:
        app_state.delete(key + ':letter')
    except Exception:
        pass
    return 'gave_up'


def _missed(key, user_email, lane=SIMPLE, others_began=False):
    """After the family's 05:59: a lane that began but did not finish gets
    one short note, and so does one that never began when another lane did
    (it never got a turn). Cheap: never builds."""
    state = app_state.get(key)
    kind, n = _parse_state(state)
    if kind in TERMINAL or (kind is None and not others_began):
        return 'window_over'
    if not _move(key, 'missed'):
        return 'already_claimed'
    _send_note(
        user_email, lane.missed_subject,
        f'No {lane.label} made it to you this morning. Last state: '
        f'{state if state is not None else "not started"} '
        f'({_describe(kind, n)}).', key + ':missed')
    try:
        app_state.delete(key + ':letter')
    except Exception:
        pass
    return 'missed'


def _tag(lane, outcome):
    """A lane's outcome as the tick reports it: the simple lane's word as
    it always was, every other lane's with its name in front."""
    if lane.name == SIMPLE.name:
        return outcome
    return f'{lane.name}:{outcome}'


# ---------------------------------------------------------------------------
# The scheduled tick
# ---------------------------------------------------------------------------

def _advance(db, user_id, user_email, local_date, lane=SIMPLE):
    """Read the lane's state (under the bake-off lock, so nothing else is
    running) and do the one thing it calls for."""
    key = _key(user_id, local_date, lane)
    kind, n = _parse_state(app_state.get(key))
    if kind is None:
        attempt = 1
    elif kind == 'yielded':
        attempt = max(n, 1)            # a yield spends no attempt
    elif kind == 'started':
        # The lock is held and nothing is running, so that run died.
        if n >= MAX_ATTEMPTS:
            return _give_up(key, user_email, kind, n, lane)
        attempt = n + 1
    elif kind == 'built':
        if n >= MAX_ATTEMPTS:
            return _give_up(key, user_email, kind, n, lane)
        return _resend(key, user_email, n, lane)
    else:
        return 'already_done'          # sent, noted, gave_up or missed
    if not _move(key, f'started:{attempt}'):
        return 'already_claimed'
    return run_for(db, user_id, user_email, local_date, attempt, lane)


def _advance_next(db, user_id, user_email, local_date):
    """The first lane that is not finished gets this tick, and only that
    lane: one tick never makes two model calls. The next tick takes the
    next lane. Returns the lane's tagged outcome, or 'already_done' when
    every lane is finished."""
    for lane in LANES:
        key = _key(user_id, local_date, lane)
        kind, _n = _parse_state(app_state.get(key))
        if kind in TERMINAL:
            continue
        return _tag(lane, _advance(db, user_id, user_email, local_date, lane))
    return 'already_done'


def _missed_all(user_id, user_email, local_date):
    """After the window: every unfinished lane gets its note in this one
    tick (notes are cheap). Returns the tagged outcomes of the lanes that
    did something, joined by commas, or 'window_over'."""
    states = {lane.name: app_state.get(_key(user_id, local_date, lane))
              for lane in LANES}
    outcomes = []
    for lane in LANES:
        others_began = any(
            value is not None for name, value in states.items()
            if name != lane.name)
        outcome = _missed(_key(user_id, local_date, lane), user_email,
                          lane, others_began)
        if outcome != 'window_over':
            outcomes.append(_tag(lane, outcome))
    return ','.join(outcomes) or 'window_over'


def run_scheduled(now_utc=None, db=None):
    """One scheduler tick (every 15 minutes). For each allowed family:
    inside the window (and the quiet hours) it advances the first
    unfinished lane (the simple letter, then today's letter by Claude):
    builds and emails it, recovering a run that died or a send that did
    not confirm; after the window it sends one short note for each lane
    that did not finish. One family after another. Returns a small dict
    for tests and logs: {'status': ..., 'results': {email: outcome}}, the
    outcome being the lane acted on (the current lane's prefixed with
    `current:`). Never raises."""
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
            return _missed_all(user_id, email, local_date)
        return _advance_next(db, user_id, email, local_date)
    except Exception as e:
        _log(f'{email} failed: {type(e).__name__}: {e}')
        return 'error'
    finally:
        if lock_held:
            od._BAKEOFF_LOCK.release()
