"""A family whose letter never went out today gets it anyway.

2026-08-26. Three deploys landed at 11:05, 11:23 and 11:31 UTC, inside
the 7am ET send wave. Each restart killed whatever digest was being
written. The founder's 11:00 UTC job was orphaned, the watchdog took 29
minutes to notice, the retry it spawned was killed 2.5 minutes later by
the third deploy — and then nothing tried again and nobody was told. She
got no letter.

Two separate holes, both live here:

1. NOBODY FINISHES THE JOB. The stale-job watchdog only ever looks at
   rows still marked 'running', and it gives up after ONE retry
   (`database.expire_stale_digest_jobs` step 3). Once that second
   attempt was marked failed there was no row left in a state anything
   watches, so the letter was simply abandoned. The scheduler's own
   catch-up would eventually have looked, but it runs on a 30-minute
   interval and refuses while any job is 'running' — which the doomed
   retry was, for its whole 25-minute staleness clock.

2. NOBODY IS TOLD. `ONESHOT_FAILCLOSED_ALERTS` is OFF (deliberately —
   per-failure mail storms, jenna.p.wood 2026-08-24) and
   `MISSED_DIGEST_ALERT_ENABLED` is OFF (shadow). So the loudest
   possible failure was silent.

What this module adds: a recovery pass that runs inside the EXISTING
watchdog sweep (every 10 minutes via the `dailynest-watchdog` cron, plus
the in-process backup), asks one question per named family — "is it past
your send time and do you have no letter today?" — and if so writes and
sends the real one. When the attempts run out it says so, once, in a
mail the founder cannot miss.

Deliberately NOT fleet-wide. `DIGEST_RECOVERY_ACCOUNTS` names who may be
recovered; an empty list recovers nobody. A recovery send is a real
customer email, so the blast radius is a list somebody typed.

Safe to run over and over. Before anything is dispatched we check, in
order: the flag, the named list, a letter already in `digest_history`
today (their local day), a success job today, a job still running, and
how many recovery attempts today. A same-day letter is the authoritative
stop — she cannot get two.

Flags (both default OFF, read at call time, one-flip rollback):
- DIGEST_RECOVERY_ENABLED — the pass runs at all.
- DIGEST_RETRY_LADDER — an orphaned job that is itself interrupted gets
  retried again instead of being abandoned after one try.

SUNSET: `DIGEST_RETRY_LADDER` is a correctness floor, not a rollout —
retire it (make the ladder unconditional, delete the flag and the
give-up-after-one branch in both database backends) once it has been ON
two clean weeks with no rise in duplicate-send reports. `DIGEST_RECOVERY_
ENABLED` retires when digest work moves off the web worker (convergence
plan B7) and a restart can no longer kill a letter — or keep it as the
never-recover kill switch.
"""

from __future__ import annotations

import os
import threading
from datetime import datetime, timedelta, timezone

# One recovery attempt is a full model run and a real customer email, so
# the day is capped. Three is "the deploy storm killed two of them and
# the third got through", which is exactly what happened today.
MAX_ATTEMPTS_PER_DAY = 3

# How long after their scheduled time we wait before calling a letter
# missing. Shorter than the watchdog's 30 because by the time this runs
# the stale-job sweep has already had its say.
GRACE_MINUTES = 20

# The trigger_source stamped on a recovery job, so these are countable
# and never confused with a scheduled send or a watchdog retry.
TRIGGER = 'recovery'

# Dedup marker kind for the one "we gave up" mail per family per day.
EXHAUSTED_KIND = 'digest_recovery_exhausted'

# How many times an orphaned job may be respawned before we give up.
# 2 = the original run plus two more attempts. Today needed two.
DEFAULT_MAX_ORPHAN_RETRIES = 2

_TRUTHY = ('1', 'true', 'yes', 'on')

# Same process, one gunicorn worker: the cron sweep arrives on a request
# thread and the in-process sweep on a scheduler thread, and both can be
# inside this pass at the same moment. The claim is taken before the job
# row is written so two ticks cannot both dispatch for one family.
_claim_lock = threading.Lock()
_in_flight: set = set()


def recovery_enabled() -> bool:
    return (os.environ.get('DIGEST_RECOVERY_ENABLED') or '').strip().lower() \
        in _TRUTHY


def retry_ladder_enabled() -> bool:
    return (os.environ.get('DIGEST_RETRY_LADDER') or '').strip().lower() \
        in _TRUTHY


def max_orphan_retries() -> int:
    try:
        n = int((os.environ.get('DIGEST_MAX_ORPHAN_RETRIES') or '').strip())
    except (TypeError, ValueError):
        return DEFAULT_MAX_ORPHAN_RETRIES
    return max(1, min(n, 4))


def should_retry_orphan(retry_count) -> bool:
    """May the stale-job watchdog respawn this orphan?

    The ONE predicate both database backends ask, so SQLite and Postgres
    cannot drift on how many second chances a killed letter gets.

    With the ladder OFF this is byte-identical to the behaviour that
    shipped before today: the first orphan retries, anything already
    carrying a retry is given up on. With it ON, a retry that is itself
    killed is retried again, up to `max_orphan_retries()`.
    """
    try:
        retry_count = int(retry_count or 0)
    except (TypeError, ValueError):
        retry_count = 0
    if retry_count <= 0:
        return True
    if not retry_ladder_enabled():
        return False
    return retry_count < max_orphan_retries()


def recovery_accounts() -> list:
    """Exactly who may be recovered. Empty means nobody."""
    raw = (os.environ.get('DIGEST_RECOVERY_ACCOUNTS') or '').strip()
    return sorted({e.strip().lower() for e in raw.split(',') if e.strip()})


def _marker_dir():
    folder = '/tmp'
    try:
        import oneshot_digest
        folder = oneshot_digest.shadow_artifact_dir()
    except Exception:
        pass
    try:
        os.makedirs(folder, exist_ok=True)
    except Exception:
        folder = '/tmp'
    return folder


def _token_marker_path():
    """The pre-app_state dot-file. Read once, only to carry an old value
    into the table; nothing writes it any more."""
    return os.path.join(_marker_dir(), '.digest_recovery_run_now')


_RUN_NOW_KEY = 'run_now:digest_recovery'


def run_now_requested() -> bool:
    """Did someone ask for a recovery run right now, clock be damned?

    DIGEST_RECOVERY_RUN_NOW is a free-text token, the same idiom as
    DRESS_REHEARSAL_RUN_NOW: change it to any new value in the Render
    dashboard and the next sweep ignores the "has their send time
    passed" test. The token we honoured is remembered in the database
    (app_state), so the SAME value never fires twice and a restart cannot
    spend a second run.

    It relaxes the CLOCK test only. Every other guard — the named list,
    a letter already sent today, a job still running, the daily attempt
    cap — still applies, so this can never produce a second letter.
    """
    token = (os.environ.get('DIGEST_RECOVERY_RUN_NOW') or '').strip()
    if not token:
        return False
    try:
        import app_state
        # A token honoured before this lived in the database is carried in
        # from the old dot-file, or it would fire a second time.
        app_state.migrate_legacy_file(_RUN_NOW_KEY, _token_marker_path())
        if app_state.get(_RUN_NOW_KEY) == token:
            return False
        # Atomic: of two sweeps asking at once, only one is handed True.
        return bool(app_state.claim(_RUN_NOW_KEY, token))
    except Exception:
        # Cannot remember it, so cannot promise it fires once. Refusing
        # beats looping on every sweep.
        return False


# --------------------------------------------------------------------- #
# Clock                                                                  #
# --------------------------------------------------------------------- #

def _tz(user):
    import pytz
    try:
        return pytz.timezone((user or {}).get('timezone') or 'America/New_York')
    except Exception:
        return pytz.timezone('America/New_York')


def first_slot_hm(user):
    """The customer's configured FIRST slot as (hour, minute); 07:00 when
    unset or unreadable. One parse for every slot calculation, so a day
    whose slot was shifted by a clock change (02:30 -> 03:30 on spring
    forward) never leaks that shifted hour into the following day."""
    raw = ((user or {}).get('digest_time') or '07:00').split(',')[0].strip()
    try:
        hour, minute = (int(p) for p in raw.split(':')[:2])
    except (TypeError, ValueError):
        hour, minute = 7, 0
    return hour, minute


def scheduled_send_local(user, now):
    """Today's expected FIRST send, as an aware datetime in their tz."""
    tz = _tz(user)
    hour, minute = first_slot_hm(user)
    local = now.astimezone(tz)
    return localize_wall(tz, local.date(), hour, minute)


def localize_wall(tz, day, hour, minute=0):
    """The wall-clock time `hour:minute` on `day` in `tz`, with the offset
    that applies ON THAT DAY.

    pytz's ``datetime.replace`` / ``+ timedelta(days=1)`` keep the offset of
    the datetime they start from, so on a clock-change day a slot built off
    an earlier moment is an hour out (07:00-04:00 is 06:00 EST). Localizing
    the naive wall time picks the right offset. A time that does not exist
    (spring forward) lands an hour later, a time that happens twice (fall
    back) takes the second, standard-time pass."""
    naive = datetime(day.year, day.month, day.day, hour, minute)
    try:
        return tz.localize(naive, is_dst=None)
    except Exception:
        # pytz.AmbiguousTimeError / NonExistentTimeError: is_dst=False is
        # the standard-time reading; normalize() moves a nonexistent time
        # forward onto the real clock.
        return tz.normalize(tz.localize(naive, is_dst=False))


def next_day_slot_local(user, slot):
    """The customer's first slot on the next local day, re-localized so a
    clock change between the two days moves the offset, not the hour.
    `slot` is an aware datetime (normally from scheduled_send_local); only
    its DATE is used. The hour and minute come from the configured slot,
    not from `slot`, because on a spring-forward day a nonexistent 02:30
    is normalized to 03:30 and the next day must still be 02:30."""
    tz = _tz(user)
    local = slot.astimezone(tz)
    hour, minute = first_slot_hm(user)
    return localize_wall(tz, local.date() + timedelta(days=1), hour, minute)


def owed_a_letter_today(db, user, now):
    """False only when today is provably one of the family's days off
    (weekdays family on a weekend, weekly family on another day). Reads
    the household's schedule, falling back to the user's own; any error
    answers True, which is the rule before this check existed."""
    try:
        import missed_digest_watchdog
        sched = None
        hh_id = (user or {}).get('household_id')
        if hh_id:
            sched = db.fetch_household(hh_id)
        sched = sched or user or {}
        return missed_digest_watchdog.expected_send_local(
            sched, now) is not None
    except Exception:                             # noqa: BLE001 — fail-open
        return True


def send_time_passed(user, now):
    """True once their scheduled time plus grace is behind us."""
    try:
        target = scheduled_send_local(user, now)
        return now.astimezone(target.tzinfo) >= target + timedelta(
            minutes=GRACE_MINUTES)
    except Exception:
        return False


def local_day_start_utc(user, now):
    """Their local midnight, as the 'YYYY-MM-DD HH:MM:SS' UTC string that
    digest_jobs.created_at / digest_history.sent_at are stored in."""
    import pytz
    tz = _tz(user)
    local = now.astimezone(tz)
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(pytz.utc).strftime('%Y-%m-%d %H:%M:%S')


# A letter released a little BEFORE its slot (the first-letter freeze
# mails at the slot, but a hand release or an early tick can land ahead
# of it) must still count as that slot's letter. 60 minutes covers every
# early-release path in the codebase today; the freeze's own build lead
# (3h) is not a send, so it does not need covering.
SLOT_GRACE_MINUTES = 180


def slot_times(user):
    """Every scheduled send slot on this account as (hour, minute), in
    the order written. `digest_time` may be a comma list ('07:00,19:00').
    Unparseable or empty falls back to the 07:00 default the scheduler
    itself uses."""
    raw = str((user or {}).get('digest_time') or '07:00')
    out = []
    for part in raw.split(','):
        part = part.strip()
        if not part:
            continue
        try:
            hour, minute = (int(p) for p in part.split(':')[:2])
        except (TypeError, ValueError):
            continue
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            out.append((hour, minute))
    return out or [(7, 0)]


def slot_window_start_utc(user, now, upcoming=False):
    """The instant from which a digest_history row counts as THIS slot's
    letter, as the 'YYYY-MM-DD HH:MM:SS' UTC string sent_at is stored in.

    Two steps:
      1. The CURRENT slot is the most recent scheduled send (today's or
         yesterday's, every comma-listed time) whose (slot - grace) is
         already behind `now`, so a letter released up to
         SLOT_GRACE_MINUTES early is judged against the slot it was
         written for, not the one before it.
      2. The window opens HALFWAY back to the previous slot. A letter is
         attributed to whichever slot it is nearer: for a 7pm family that
         is 07:00 the same day, so a retried letter that lands at 00:46
         belongs to LAST night; for a 7am family it is 19:00 the night
         before, so a hand release at 05:00 is still this morning's letter
         and recovery / the 7am send do not mail a second one.

    Why not local midnight (2026-09-01, Meg Roth): a 7pm family's late or
    retried letter that lands after midnight (hers at 00:46 local) sits on
    the NEXT calendar day, so "any letter since local midnight" said she
    already had that day's letter and the evening send, the catch-up and
    the freeze release all skipped. The question every caller actually
    means is "has this family had a letter for THIS slot," and that
    window does not start at midnight.
    """
    import pytz
    from datetime import datetime as _dt
    tz = _tz(user)
    local_now = now.astimezone(tz)
    grace = timedelta(minutes=SLOT_GRACE_MINUTES)
    slots = []
    for day_offset in (-2, -1, 0, 1):
        day = (local_now + timedelta(days=day_offset)).date()
        for hour, minute in slot_times(user):
            naive = _dt(day.year, day.month, day.day, hour, minute)
            try:
                slots.append(tz.localize(naive))
            except AttributeError:
                slots.append(naive.replace(tzinfo=tz))
    slots.sort()
    # A letter belongs to the slot it FOLLOWS: it is sent at the slot or
    # after it (retries, catch-up, recovery), never much before it
    # (a hand or freeze release up to SLOT_GRACE_MINUTES early). So the
    # window for slot S opens at S - grace and a late letter from the
    # previous slot, however late, never counts for S. The earlier
    # "halfway back" rule attributed a 7am family's 8:45pm recovery
    # letter to the NEXT morning and starved it.
    #
    # upcoming=False: S is the latest slot already open (send-time and
    # catch-up guards, the releaser). upcoming=True: S is the NEXT slot
    # (the pre-builder asks hours ahead whether the letter it is about to
    # build already exists).
    current = None
    if upcoming:
        for slot in slots:
            if slot - grace > local_now:
                current = slot
                break
    else:
        for slot in slots:
            if slot - grace <= local_now:
                current = slot
    if current is None:
        return local_day_start_utc(user, now)
    start = current - grace
    return start.astimezone(pytz.utc).strftime('%Y-%m-%d %H:%M:%S')


def slot_identity_utc(user, now, upcoming=False):
    """Canonical UTC ISO identity of the slot whose window is in scope."""
    start = slot_window_start_utc(user, now, upcoming=upcoming)
    opened = datetime.strptime(start, '%Y-%m-%d %H:%M:%S').replace(
        tzinfo=timezone.utc)
    return (opened + timedelta(minutes=SLOT_GRACE_MINUTES)).isoformat()


def _parse_stamp(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    s = str(value or '').strip().replace('T', ' ')
    if not s:
        return None
    if '.' in s:
        s = s.split('.', 1)[0]
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M'):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


# --------------------------------------------------------------------- #
# The one question: does this family have a letter today?                #
# --------------------------------------------------------------------- #

# Job kinds that CANNOT put a letter in a parent's inbox, so a successful
# one is not evidence that a letter went out.
#
#   initial_scan  the signup inbox backfill. Its own docstring: "Does NOT
#                 send a digest email." It populates the store so the
#                 first real letter has something in it.
#   freeze_build  builds the letter and PARKS the bytes for review; the
#                 releaser sends them later under 'freeze_release'.
#
# Found 2026-08-31 on Patricia Ryfa, a new signup. Her signup scan
# succeeded at 03:00 UTC, and from that moment every same-day guard in
# this module believed she had already been sent a letter. So the
# first-letter freeze skipped her with "already has a letter today" and
# digest recovery would have skipped her too -- on her FIRST MORNING, the
# one population both features exist for. A new signup's scan succeeding
# is the normal case, so this was not an edge.
#
# Excluding these is safe in the direction that matters (never mail a
# parent twice) because `has_letter_today` reads digest_history FIRST, and
# anything that actually calls Resend writes a history row. That includes
# the freeze's own fail-open path, where a lost park marker sends the
# letter at build time rather than parking it.
#
# Scoped to THIS question on purpose. The missed-digest watchdog asks a
# different one -- "should I raise an alarm that nothing went out" -- and
# for a brand-new account a successful signup scan is good reason NOT to
# alarm on signup day. So the watchdog keeps counting every job kind, and
# only the build-her-a-letter callers pass this list.
NON_SENDING_TRIGGERS = ('initial_scan', 'freeze_build', 'horizon_empty')


def history_has_letter_today(db, user, now, upcoming=False):
    """True only when digest_history has a row since the START OF THEIR
    CURRENT SEND SLOT (minus grace) — see slot_window_start_utc. The name
    is kept because every caller (dup-send guard, catch-up, freeze
    release, freeze tick, recovery) asks this one question.

    That row means Resend was called. A success digest_jobs row without
    one is a hold, a quiet-start, or a parked freeze — not a mailed
    letter. Raises on an unreadable DB so callers pick fail-open
    (send path) or fail-closed (recovery).
    """
    since = slot_window_start_utc(user, now, upcoming=upcoming)
    floor = _parse_stamp(since)
    for row in db.get_user_digest_history(user['id'], limit=10) or []:
        stamp = _parse_stamp(row.get('sent_at'))
        if stamp is not None and floor is not None and stamp >= floor:
            return True
    return False


def has_letter_today(db, user, now, upcoming=False):
    """Authoritative same-slot stop. True when the slot was served.

    Reads digest_history first (a row there means Resend was called) and
    falls back to a success/duplicate_blocked digest_jobs row. A
    ``horizon_empty`` success is an explicit served-without-email result:
    every known row starts beyond the 90-day maximum, so recovery must not
    retry the same intentional no-send. Fails CLOSED — an unreadable answer
    counts as served, because the cost of a wrong False is a duplicate or
    retry loop and the cost of a wrong True is one more quiet sweep.

    Both reads use the same slot window (slot_window_start_utc), so a
    letter that landed after midnight for LAST NIGHT's slot never blocks
    tonight's.
    """
    since = slot_window_start_utc(user, now, upcoming=upcoming)
    try:
        if history_has_letter_today(db, user, now, upcoming=upcoming):
            return True
    except Exception as e:                        # noqa: BLE001 — fail-closed
        print(f"[digest-recovery] history read failed for "
              f"{user.get('email')}, treating as sent: {e}")
        return True
    try:
        exact_no_send = db.has_horizon_empty_proof_for_slot(
            user['id'], slot_identity_utc(user, now, upcoming=upcoming))
        if exact_no_send is None:
            print(f"[digest-recovery] exact no-send proof read failed for "
                  f"{user.get('email')}, treating as served")
            return True
        if exact_no_send:
            return True
        sent = db.has_digest_job_since(
            user['id'], since, exclude_triggers=NON_SENDING_TRIGGERS)
        if sent is None:
            print(f"[digest-recovery] jobs read failed for "
                  f"{user.get('email')}, treating as sent")
            return True
        return bool(sent)
    except Exception as e:                        # noqa: BLE001 — fail-closed
        print(f"[digest-recovery] jobs read failed for "
              f"{user.get('email')}, treating as sent: {e}")
        return True


def attempts_today(db, user, now):
    """How many recovery jobs we already spent on this family today.

    2026-09-09: was raw SQL inline here (SQLite-only placeholders, which
    raised on the dark Postgres twin and fell through to the except below).
    Now calls `db.count_digest_jobs_since`, a real method on both backends,
    so a real count comes back on either one; the except below still fails
    CLOSED (the cap, so no recovery) on a genuine read failure, and also
    when the method itself returns None (fail-soft, same convention as
    `has_digest_job_since`) rather than treating None as zero attempts.
    """
    since = local_day_start_utc(user, now)
    try:
        count = db.count_digest_jobs_since(user['id'], TRIGGER, since)
        if count is None:
            print(f"[digest-recovery] attempt count unreadable for "
                  f"{user.get('email')}")
            return MAX_ATTEMPTS_PER_DAY
        return count
    except Exception as e:                        # noqa: BLE001 — fail-closed
        print(f"[digest-recovery] attempt count failed for "
              f"{user.get('email')}: {e}")
        return MAX_ATTEMPTS_PER_DAY


def _job_running(db, user):
    """A digest attempt still in flight. Let it finish rather than race it."""
    try:
        job = db.get_latest_digest_job(user['id']) or {}
    except Exception:
        return True                               # unreadable -> do not race
    return (job.get('status') or '').lower() == 'running'


def _intentionally_quiet(db, user):
    """A reason this family is SUPPOSED to have no letter today.

    Every check fails open: an error keeps the recovery rather than
    silencing it, because a named account with no letter is the thing
    this module exists for.
    """
    email = (user.get('email') or '').strip()
    if not user.get('is_active', 1):
        return 'account off'
    try:
        import digest_safety_gate as _dsg
        if _dsg.digests_paused() and not _dsg.is_exempt(email):
            return 'digests paused'
    except Exception:
        pass
    try:
        today = datetime.now(_tz(user)).strftime('%Y-%m-%d')
        if db.is_paused(user['id'], today_iso=today):
            return 'vacation pause'
    except Exception:
        pass
    try:
        if db.digests_stopped(user['id']):
            return 'holder stopped digests'
    except Exception:
        pass
    try:
        if db.is_reauth_required(user['id']):
            return 'needs to reconnect Gmail'
    except Exception:
        pass
    return ''


def assess(db, email, now=None, force=False):
    """Read-only verdict for one named account. Never raises."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    out = {'email': (email or '').strip().lower(), 'recover': False,
           'skip': '', 'attempts': 0, 'user_id': None, 'exhausted': False}
    try:
        user = db.get_user_by_email(out['email'])
    except Exception as e:                        # noqa: BLE001 — fail-soft
        out['skip'] = f'lookup failed: {e}'
        return out
    if not user:
        out['skip'] = 'no account'
        return out
    out['user_id'] = user.get('id')

    quiet = _intentionally_quiet(db, user)
    if quiet:
        out['skip'] = quiet
        return out
    # A day off is not a missed letter (2026-11-12, Nov 3 code review): a
    # weekdays family on a Saturday, or a weekly family on another day, is
    # owed nothing. Same day rule as the scheduler's catch-up and the
    # missed-letter watchdog. Applies with the run-now token too: that only
    # relaxes the send-time test.
    if not owed_a_letter_today(db, user, now):
        out['skip'] = 'not one of their send days'
        return out
    if not force and not send_time_passed(user, now):
        out['skip'] = 'not their send time yet'
        return out
    if has_letter_today(db, user, now):
        out['skip'] = 'already has today\'s letter'
        return out
    if _job_running(db, user):
        out['skip'] = 'a digest is running right now'
        return out

    out['attempts'] = attempts_today(db, user, now)
    if out['attempts'] >= MAX_ATTEMPTS_PER_DAY:
        out['skip'] = (f"{out['attempts']} recovery attempts today already, "
                       f"still no letter")
        out['exhausted'] = True
        return out

    out['recover'] = True
    return out


# --------------------------------------------------------------------- #
# Doing it                                                               #
# --------------------------------------------------------------------- #

def _dispatch(db, user_id, job_id):
    """Run the real pipeline for this family, in a daemon thread.

    Household path when they are the primary of their own household, so
    a paired family's letter still reaches both inboxes — the same
    choice the scheduler's catch-up makes. Solo households (everyone
    today) shortcut back to the per-user run inside
    run_digest_for_household, so the letter is byte-identical.
    """
    hh_id = None
    try:
        user = db.get_user(user_id) or {}
        candidate = user.get('household_id')
        if candidate:
            hh = db.fetch_household(candidate) or {}
            if hh.get('primary_user_id') == user_id:
                hh_id = candidate
    except Exception:
        hh_id = None

    def _run():
        try:
            if hh_id:
                from main import run_digest_for_household
                run_digest_for_household(
                    hh_id, job_id=job_id, _job_trigger_source=TRIGGER)
            else:
                from main import run_digest_for_user
                run_digest_for_user(
                    user_id, job_id=job_id, _job_trigger_source=TRIGGER)
        except Exception as e:                    # noqa: BLE001 — fail-soft
            print(f"[digest-recovery] run {job_id} failed: {e}")
        finally:
            with _claim_lock:
                _in_flight.discard(user_id)

    threading.Thread(target=_run, daemon=True).start()


def recover_one(db, email, now=None, force=False, dispatch=None):
    """Assess one named account and, if it is owed a letter, send it."""
    verdict = assess(db, email, now=now, force=force)
    if not verdict['recover']:
        return verdict
    user_id = verdict['user_id']

    # Same shared limit the scheduler's catch-up uses (2026-11-12, Nov 3
    # code review): recovery starts its build on a thread of its own, so it
    # waits while this process is already writing that many letters. The
    # next watchdog sweep asks again.
    import send_window
    _wait, _live = send_window.extra_builds_must_wait()
    if _wait:
        verdict['recover'] = False
        verdict['skip'] = (f'{_live} letters already being written; next '
                           f'sweep asks again')
        return verdict

    with _claim_lock:
        if user_id in _in_flight:
            verdict['recover'] = False
            verdict['skip'] = 'recovery already running'
            return verdict
        _in_flight.add(user_id)
        try:
            job_id = db.create_digest_job(user_id, trigger_source=TRIGGER)
        except Exception as e:                    # noqa: BLE001 — fail-soft
            _in_flight.discard(user_id)
            verdict['recover'] = False
            verdict['skip'] = f'could not open a job row: {e}'
            return verdict

    verdict['job_id'] = job_id
    verdict['attempts'] += 1
    print(f"[digest-recovery] sending today's missing letter to "
          f"{verdict['email']} (job {job_id}, attempt {verdict['attempts']})")
    try:
        (dispatch or _dispatch)(db, user_id, job_id)
    except Exception as e:                        # noqa: BLE001 — fail-soft
        with _claim_lock:
            _in_flight.discard(user_id)
        verdict['recover'] = False
        verdict['skip'] = f'dispatch failed: {e}'
    return verdict


def _alert_exhausted(db, rows, now, send_alert_fn=None):
    """One mail, once a day, for a family that ends up with nothing.

    This is the loudest failure the product has, so it does not ride on
    ONESHOT_FAILCLOSED_ALERTS — that flag is OFF on purpose because it
    fires per failed attempt and storms. This fires per FAMILY per DAY,
    after every attempt is spent, which is the thing worth waking up for.
    """
    if not rows:
        return 0
    if send_alert_fn is None:
        from notifications import send_alert_email as send_alert_fn
    fresh = []
    for r in rows:
        try:
            user = db.get_user(r['user_id']) or {}
            since = local_day_start_utc(user, now)
            already = db.has_quality_event_since(
                r['user_id'], EXHAUSTED_KIND, since)
            if already:
                continue
        except Exception:                         # noqa: BLE001 — fail-open
            pass
        fresh.append(r)
    if not fresh:
        return 0
    n = len(fresh)
    subject = (f"Action needed: {n} famil"
               f"{'y' if n == 1 else 'ies'} still "
               f"{'has' if n == 1 else 'have'} no briefing today")
    lines = [
        "Automatic recovery is finished. These accounts are past their "
        "send time, have no briefing today, and have used every automatic "
        "retry.",
        "",
    ]
    for r in fresh:
        lines.append(f"- {r['email']}: {r['skip']}")
    lines += [
        "",
        "What to do: review the work record, inspect the latest failure, and "
        "rerun the briefing only after the cause is fixed.",
        "Work record: https://app.notion.com/p/3d94f2f99ec581a7a7e0c199a26c41e4",
    ]
    try:
        send_alert_fn(subject, "\n".join(lines))
    except Exception as e:                        # noqa: BLE001 — fail-soft
        print(f"[digest-recovery] gave-up alert failed to send: {e}")
        return 0
    for r in fresh:
        try:
            db.log_quality_event(
                user_id=r['user_id'], user_email=r['email'],
                kind=EXHAUSTED_KIND,
                detail=f"no letter today after {r['attempts']} recovery "
                       f"attempts")
        except Exception as e:                    # noqa: BLE001 — fail-soft
            print(f"[digest-recovery] gave-up marker write failed: {e}")
    return n


def run_recovery(db, now=None, force=False, emails=None, dispatch=None,
                 send_alert_fn=None):
    """One recovery pass over the named accounts. Never raises."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    out = {'enabled': recovery_enabled(), 'forced': bool(force),
           'accounts': [], 'recovered': [], 'skipped': {}, 'exhausted': 0,
           'errors': []}
    try:
        roster = emails if emails is not None else recovery_accounts()
        out['accounts'] = list(roster)
        exhausted = []
        for em in roster:
            try:
                verdict = recover_one(db, em, now=now, force=force,
                                      dispatch=dispatch)
            except Exception as e:                # noqa: BLE001 — fail-soft
                out['errors'].append(f'{em}: {e}')
                continue
            if verdict.get('recover'):
                out['recovered'].append({
                    'email': verdict['email'],
                    'job_id': verdict.get('job_id'),
                    'attempt': verdict['attempts'],
                })
                continue
            reason = verdict.get('skip') or 'no reason given'
            out['skipped'][verdict['email']] = reason
            if verdict.get('exhausted'):
                exhausted.append(verdict)
        out['exhausted'] = _alert_exhausted(db, exhausted, now,
                                            send_alert_fn=send_alert_fn)
    except Exception as e:                        # noqa: BLE001 — fail-soft
        out['errors'].append(f'recovery error: {e}')
    return out


def recovery_tick(db, now=None):
    """What the watchdog sweep calls every 10 minutes.

    Flag OFF: nothing runs and nothing sends — the returned dict says so
    and names who WOULD have been recovered, so the pass can be watched
    before it is switched on.
    """
    # A busy box waits for the next sweep BEFORE the run-now token is
    # read: reading it spends it, and a token spent on a pass that sends
    # nothing can only be re-armed with a new value (a restart).
    if recovery_enabled():
        import send_window
        _wait, _live = send_window.extra_builds_must_wait()
        if _wait:
            print(f"[digest-recovery] waiting for the next sweep: {_live} "
                  f"letters already being written")
            return {'enabled': True, 'forced': False, 'accounts': [],
                    'recovered': [], 'skipped': {}, 'exhausted': 0,
                    'errors': [], 'waiting': f'{_live} letters already '
                                             f'being written'}
    forced = False
    try:
        forced = run_now_requested()
    except Exception:                             # noqa: BLE001 — fail-soft
        forced = False
    if not recovery_enabled():
        shadow = {'enabled': False, 'forced': forced, 'accounts': [],
                  'would_recover': [], 'skipped': {}, 'errors': []}
        try:
            for em in recovery_accounts():
                shadow['accounts'].append(em)
                verdict = assess(db, em, now=now, force=forced)
                if verdict['recover']:
                    shadow['would_recover'].append(em)
                else:
                    shadow['skipped'][verdict['email']] = verdict['skip']
        except Exception as e:                    # noqa: BLE001 — fail-soft
            shadow['errors'].append(str(e))
        if shadow['would_recover']:
            print(f"[digest-recovery] SHADOW — would send today's missing "
                  f"letter to {', '.join(shadow['would_recover'])} "
                  f"(DIGEST_RECOVERY_ENABLED is off)")
        return shadow
    return run_recovery(db, now=now, force=forced)
