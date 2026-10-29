"""Verified reader, shadow runner (phase 1): one step per family per tick.

The verified reader (verified_reader.py) keeps a family's item list from
their inbox and prints the same letter the family knows from only
code-checked items. Phase 1 is SHADOW ONLY: it builds that letter in the
quiet hours and keeps it as a shadow artifact. It emails nobody and writes
nothing to any customer table; the only things it writes are the family's
own verified-reader store, the encrypted originals behind its open items,
a small per-day run state, and the artifacts (HTML, run report, store
snapshot) under /admin/oneshot-shadows.

What this module decides, and what it refuses to be:

* Allowlisted families only (`ALLOWLIST`: the founder and two friendlies),
  and with ``VERIFIED_READER_ACCOUNTS`` unset only the FOUNDER
  (`DEFAULT_ACCOUNTS`). The env list can only pick families FROM the
  allowlist; an address outside it is ignored there, never admitted.
* Flag ``VERIFIED_READER_SHADOW`` (default OFF, read at call time). OFF =
  the tick does nothing and nothing imports the reader.
* One step per family per tick, and one model call at most. (The initial
  read-back is several such steps, one batch per tick, so "one AI read per
  day" is true of the daily read only.) The first
  nights are the cold read-back (older kid mail, 120 days; the first tick
  only plans it, then one batch per tick); once that is done a tick makes
  the day's read. A tick stops starting families after TICK_BUDGET_SECONDS
  and re-reads the quiet windows at the time it has reached. The family's own
  clock must read 00:00 to 05:59, the bake-off quiet window
  (`oneshot_digest.bakeoff_quiet_now`) must be open, and so must the nightly
  grader's quiet window (`digest_qa.quiet_window_state`: 02:00-08:00 UTC,
  minus the 07:15-07:50 database backup), the one clock the other
  overnight jobs share. In practice that is about midnight to 3am ET.
* Customer letters come first, all the way through: the tick skips while
  any real letter is being written, takes the bake-off lock without
  waiting (one family at a time, never beside the admin bake-off), and
  looks again right before the model call; if a real letter started
  meanwhile it gives way ("yielded") and a later tick starts over without
  spending an attempt.
* The day's read is claimed per family per local day in ``app_state``
  (`started:N` / `yielded:N`, terminal `done` / `gave_up`), so a run that
  died is retried (at most MAX_ATTEMPTS) and a finished day is never run
  twice. The values hold no timestamps, so `app_state.claim` stays an
  atomic guard. The day is `done` only after a readable letter AND the run
  report are saved; the paid read itself is kept first, so a retry prints
  the letter again from the saved store with no new model call.

Every failure is logged as `[verified-reader-daily]` and swallowed:
nothing here may ever raise into the scheduler.
"""
import json
import os
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import app_state

FLAG = 'VERIFIED_READER_SHADOW'
ACCOUNTS_ENV = 'VERIFIED_READER_ACCOUNTS'

ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
    'jpkafenbaum@gmail.com',
    'beckykatzdavis@gmail.com',
})
# Who runs when VERIFIED_READER_ACCOUNTS is unset: the founder alone
# (founder 2026-10-26: run it for me first, then ask volunteers).
DEFAULT_ACCOUNTS = frozenset({'alixgrosbard@gmail.com'})

# The family's own clock must read inside this window (start inclusive, end
# exclusive): after the overnight work, well before the real letter.
LOCAL_START_HOUR = 0
LOCAL_END_HOUR = 6

# One tick may keep going this long; no family is started after that, so a
# slow family cannot push the next one past the end of the quiet hours.
TICK_BUDGET_SECONDS = 600

# Daily-read builds that may be started for one family on one local day.
MAX_ATTEMPTS = 3
TERMINAL = frozenset({'done', 'gave_up'})

_ON_VALUES = ('1', 'true', 'yes', 'on')
_DEFAULT_ZONE = 'America/New_York'


def _log(message):
    print(f'[verified-reader-daily] {message}')


def _mono():
    return time.monotonic()


def enabled():
    """The shadow flag. Default OFF; 1/true/yes/on turns it on. Read at call
    time."""
    return (os.environ.get(FLAG) or '').strip().lower() in _ON_VALUES


def allowed_emails():
    """Who may run: the founder alone when VERIFIED_READER_ACCOUNTS is
    unset; when it is set, the addresses on it that are also on the
    allowlist. The env list can never admit an address the allowlist does
    not name."""
    allowed = {e.strip().lower() for e in ALLOWLIST}
    raw = (os.environ.get(ACCOUNTS_ENV) or '').strip()
    if not raw:
        return frozenset(e.strip().lower() for e in DEFAULT_ACCOUNTS if e.strip().lower() in allowed)
    wanted = {e.strip().lower() for e in raw.split(',') if e.strip()}
    return frozenset(e for e in wanted if e in allowed)


def _zone_for(user):
    try:
        return ZoneInfo(str((user or {}).get('timezone') or _DEFAULT_ZONE))
    except Exception:
        return ZoneInfo(_DEFAULT_ZONE)


def local_now(user, now_utc):
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    return now_utc.astimezone(_zone_for(user))


def in_local_window(user, now_utc):
    """True only when the family's clock reads 00:00 to 05:59."""
    return LOCAL_START_HOUR <= local_now(user, now_utc).hour < LOCAL_END_HOUR


def _quiet_clock(now_utc):
    """The overnight clock the other nightly jobs share (digest_qa's quiet
    window, which also blacks out the database backup). An unreadable answer
    is not quiet."""
    try:
        import digest_qa
        allowed, _reason = digest_qa.quiet_window_state(now_utc.replace(tzinfo=None))
        return bool(allowed)
    except Exception as e:
        _log(f'quiet clock unreadable, treating as busy: {type(e).__name__}')
        return False


def _is_inactive(user):
    value = (user or {}).get('is_active')
    if value is None:
        return False
    return str(value).strip().lower() in ('0', 'false', 'no', 'off')


# ---------------------------------------------------------------------------
# The day's read: one small state per family per local day
# ---------------------------------------------------------------------------

def _key(user_id, local_date):
    return f'verified_reader:day:{user_id}:{local_date}'


def _parse_state(value):
    """'started:2' -> ('started', 2); 'done' -> ('done', 0); None -> (None, 0)."""
    if value is None:
        return None, 0
    kind, _sep, num = str(value).partition(':')
    try:
        return kind, int(num) if num else 0
    except ValueError:
        return kind, 0


def _move(key, value):
    """Atomically move the day's state. True only when it changed. Never
    raises."""
    try:
        return bool(app_state.claim(key, value))
    except Exception as e:
        _log(f'state {key} -> {value} not written: {type(e).__name__}: {e}')
        return False


class _Yield(Exception):
    """A real customer letter started: give way before spending anything."""


def _guarded_reader(od, user_email, model, user_id):
    """The model call, behind one last look for a real letter in flight."""
    import verified_reader as vr

    def reader(text):
        if od.bakeoff_letters_in_flight():
            raise _Yield('a real letter started during the inbox read')
        return vr.call_reader(text, model=model, user_id=user_id)
    return reader


def _step(od, db, user_id, user_email, now_utc, force=False):
    """Run one step. Returns (report, yielded)."""
    import verified_reader as vr
    reader = _guarded_reader(od, user_email, vr.reader_model(), user_id)
    report = vr.run_step(db, user_id, user_email, now_utc=now_utc, execute=True,
                         force=force, reader=reader)
    yielded = str(report.get('error') or '').startswith('_Yield')
    return report, yielded


def _save(vr, user_email, report, user_id):
    """Keep the run: HTML (when a letter was printed), report, store
    snapshot, each read back. Returns the artifact record; its `ok` is True
    only when the letter (if there was one) and the report are saved and
    readable. Never raises."""
    try:
        store = vr.load_store(user_id, user_email)
    except Exception:
        store = None
    try:
        return vr.save_artifacts(user_email, report, store)
    except Exception as e:
        _log(f'artifacts not saved: {type(e).__name__}')
        return {'errors': [f'{type(e).__name__}'], 'ok': False}


def run_for(db, user_id, user_email, local_date, now_utc=None):
    """One step for one family. The caller holds the bake-off lock. Cold
    read-back batches and the day's read share this entry; only the day's
    read uses the per-day state. Never raises. Returns an outcome word:
    'cold', 'done', 'already_done', 'yielded', 'failed', 'gave_up' or
    'error'."""
    try:
        import oneshot_digest as od
        import verified_reader as vr
        now_utc = now_utc or datetime.now(timezone.utc)
        store = vr.load_store(user_id, user_email)
        cold = (store.get('cold') or {}).get('status') != 'done'
        if cold:
            report, yielded = _step(od, db, user_id, user_email, now_utc)
            if yielded:
                _log(f'yielding cold step for {user_email}: a real letter started')
                return 'yielded'
            saved = _save(vr, user_email, report, user_id)
            _log(f'cold step for {user_email}: ok={report.get("ok")} saved={saved.get("ok")} '
                 f'batch={report.get("cold_batch")} err={report.get("error")}')
            return 'cold' if (report.get('ok') and saved.get('ok')) else 'failed'
        key = _key(user_id, local_date)
        kind, n = _parse_state(app_state.get(key))
        if kind in TERMINAL:
            return 'already_done'
        if kind == 'started':
            # The lock is held and nothing is running, so that run died.
            if n >= MAX_ATTEMPTS:
                _move(key, 'gave_up')
                _log(f'gave up on {user_email} for {local_date} after {n} tries')
                return 'gave_up'
            attempt = n + 1
        else:
            attempt = max(n, 1) if kind == 'yielded' else 1
        if not _move(key, f'started:{attempt}'):
            return 'failed'
        report, yielded = _step(od, db, user_id, user_email, now_utc)
        if yielded:
            _move(key, f'yielded:{attempt}')          # a yield spends no attempt
            return 'yielded'
        saved = _save(vr, user_email, report, user_id)
        if report.get('ok') and saved.get('ok'):
            try:
                vr.mark_rendered(user_id, user_email, local_date)
            except Exception as e:
                _log(f'could not mark the letter saved for {user_email}: {type(e).__name__}')
                return 'failed'
            _move(key, 'done')
            _log(f'daily read for {user_email}: rows={report.get("rows")} '
                 f'new={report.get("new")} blanked={len(report.get("blanked") or [])} '
                 f'usd={(report.get("usage") or {}).get("estimated_usd")}')
            return 'done'
        _log(f'daily read for {user_email} failed (try {attempt}): {report.get("error")} '
             f'saved={saved.get("errors") or "ok"}')
        return 'failed'
    except Exception as e:
        _log(f'run_for {user_email} failed: {type(e).__name__}: {e}')
        return 'error'


# ---------------------------------------------------------------------------
# The scheduled tick
# ---------------------------------------------------------------------------

def run_scheduled(now_utc=None, db=None):
    """One scheduler tick (every 15 minutes). For each allowed family inside
    the window and the quiet hours it advances the family by one step, one
    family after another. Returns {'status': ..., 'results': {email:
    outcome}} for tests and logs. Never raises."""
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
        started = _mono()
        for email in sorted(allowed_emails()):
            elapsed = _mono() - started
            if elapsed >= TICK_BUDGET_SECONDS:
                summary['results'][email] = 'out_of_time'
                _log(f'skipped {email}: this tick has used its {TICK_BUDGET_SECONDS}s; next tick')
                continue
            # A family is started only if the quiet hours are still open NOW
            # (the windows are re-read at the time the tick has reached).
            summary['results'][email] = _tick_one(
                od, db, email, now_utc + timedelta(seconds=elapsed))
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
        if not in_local_window(user, now_utc) or not od.bakeoff_quiet_now(now_utc) \
                or not _quiet_clock(now_utc):
            return 'outside_window'
        if od.bakeoff_letters_in_flight():
            _log(f'skipped {email}: a real letter is being written; will try again next tick')
            return 'letters_in_flight'
        if not od._BAKEOFF_LOCK.acquire(blocking=False):
            _log(f'skipped {email}: the bake-off lock is held; will try again next tick')
            return 'lock_busy'
        lock_held = True
        user_id = user.get('id') or user.get('user_id')
        local_date = local_now(user, now_utc).date().isoformat()
        return run_for(db, user_id, email, local_date, now_utc=now_utc)
    except Exception as e:
        _log(f'{email} failed: {type(e).__name__}: {e}')
        return 'error'
    finally:
        if lock_held:
            od._BAKEOFF_LOCK.release()


# ---------------------------------------------------------------------------
# The admin hatch: status, and one step on demand
# ---------------------------------------------------------------------------

def status(db, email):
    """What the admin page shows for one family."""
    import verified_reader as vr
    email = (email or '').strip().lower()
    out = {'email': email, 'flag_on': enabled(), 'allowed': email in allowed_emails(),
           'allowlisted': email in ALLOWLIST, 'window': f'{LOCAL_START_HOUR:02d}:00-{LOCAL_END_HOUR - 1:02d}:59 local',
           'model': vr.reader_model()}
    user = db.get_user_by_email(email) if db is not None else None
    if not user:
        out['user'] = None
        return out
    user_id = user.get('id') or user.get('user_id')
    out['user'] = {'id': str(user_id), 'timezone': user.get('timezone')}
    try:
        out['store'] = vr.store_summary(vr.load_store(user_id, email))
    except Exception as e:
        out['store'] = {'error': f'{type(e).__name__}: {e}'[:200]}
    last = vr.latest_report(email)
    if last:
        rep = (last.get('data') or {}).get('report') or {}
        out['last_report'] = {
            'file': last['key'].split('/', 1)[-1],
            **{k: rep.get(k) for k in ('stage', 'at', 'ok', 'error', 'rows', 'new', 'updated', 'closed',
                                       'cold_batch', 'usage', 'conservation', 'subject', 'seconds')}}
    try:
        import oneshot_digest as od
        recent = [a for a in od.list_shadow_artifacts(limit=60)
                  if (a.get('subject') or '').startswith('[verified reader]')
                  and (a.get('source') or '').lower() == email]
        out['letters'] = [a['name'] for a in recent[:5]]
    except Exception:
        out['letters'] = []
    return out


def manual_run_refusal(now_utc=None, force_hours=False):
    """Why an admin run may not start right now, or None. A manual run reads
    a family's Gmail and calls the model on the one web worker, so it keeps
    to the same hours as the tick: the flag must be on and the overnight
    quiet clock open. `force_hours` is the explicit override."""
    if force_hours:
        return None
    if not enabled():
        return 'the verified-reader flag is off (add &force_hours=1 to run anyway)'
    try:
        import oneshot_digest as od
        now_utc = now_utc or datetime.now(timezone.utc)
        if not od.bakeoff_quiet_now(now_utc) or not _quiet_clock(now_utc):
            return 'outside the overnight quiet hours (add &force_hours=1 to run anyway)'
    except Exception as e:
        return f'the quiet hours could not be read ({type(e).__name__}); add &force_hours=1 to run anyway'
    return None


def run_now(db, email, force=False, ignore_letters=False, force_hours=False):
    """One step for one allowlisted family, right now, on the calling thread
    (the admin route runs it on a background thread). Respects the bake-off
    lock (never beside a bake-off or another run) and refuses while a real
    letter is being written unless `ignore_letters`. Returns the step's
    report with the heavy parts removed."""
    import oneshot_digest as od
    import verified_reader as vr
    email = (email or '').strip().lower()
    if email not in allowed_emails():
        return {'ok': False, 'error': 'not on the verified-reader allowlist'}
    refusal = manual_run_refusal(force_hours=force_hours)
    if refusal:
        return {'ok': False, 'error': refusal}
    user = db.get_user_by_email(email)
    if not user:
        return {'ok': False, 'error': 'no such family'}
    if not ignore_letters and od.bakeoff_letters_in_flight():
        return {'ok': False, 'error': 'a real letter is being written; try again in a few minutes'}
    if not od._BAKEOFF_LOCK.acquire(blocking=False):
        return {'ok': False, 'error': 'another shadow run holds the lock'}
    try:
        user_id = user.get('id') or user.get('user_id')
        report, _yielded = _step(od, db, user_id, email, datetime.now(timezone.utc), force=force)
        where = _save(vr, email, report, user_id)
        report = {k: v for k, v in report.items() if not k.startswith('_')}
        report['saved'] = where
        if not where.get('ok'):
            report['ok'] = False
            report['error'] = report.get('error') or 'the letter or the run report could not be saved'
        elif report.get('stage') == 'daily' and not report.get('skipped'):
            try:
                import verified_reader as _vr
                local = (report.get('local_date') or '')
                if local and report.get('ok'):
                    _vr.mark_rendered(user_id, email, local)
            except Exception as e:
                _log(f'could not mark the letter saved for {email}: {type(e).__name__}')
        try:
            # The full report holds titles and quotes: stored encrypted only.
            app_state.set(f'verified_reader:last_admin_run:{user_id}',
                          vr._encrypt(json.dumps(report, default=str)[:20000]))
        except Exception:
            pass
        return report
    except Exception as e:
        _log(f'run_now {email} failed: {type(e).__name__}: {e}')
        return {'ok': False, 'error': f'{type(e).__name__}: {e}'[:300]}
    finally:
        od._BAKEOFF_LOCK.release()
