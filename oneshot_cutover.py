"""Digest 2.0 fleet cutover — grade, then move, then maybe fleet.

The 9 friendlies are already on 2.0 via LIVE_ALLOWLIST. This module is
how everyone else gets there without:

- editing a Python list and deploying for each family
- flipping the whole fleet overnight
- losing a real kid item (the Meg / Lucie bar)
- shipping junk (the U-Haul bar)

How it works, in plain words:

1. The big switch `ONESHOT_DIGEST_ENABLED` still wins. Off = nobody on 2.0.
2. A family you park (`oneshot_blocked_at`) stays on the old briefing,
   even if the fleet switch is on.
3. A family you promote (`oneshot_live_at`) is on 2.0 tomorrow, no deploy.
4. Before a wave promotes anyone, we grade a 2.0 copy against the
   still-true named-kid items we already stored. A miss or a wrong-kid
   finding does not auto-move them.
5. New signups can start on 2.0 (`ONESHOT_NEW_SIGNUPS_ENABLED`) so we
   stop adding old-engine debt.
6. The last step is `ONESHOT_FLEET_ENABLED` — everyone left, except
   parked families. Do not flip that until the board is mostly green.

Admin: /admin/oneshot-cutover
Sunset: retire these flags when 2.0 is the only path. The park column
can stay as the one-person undo.
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timezone

import oneshot_digest

DEFAULT_WAVE_SIZE = 8
HIDE_HOLD_THRESHOLD = 4

GENERIC_LABELS = frozenset({
    '', 'family', 'unknown', 'both', 'all', 'none', 'n/a', 'na',
})

_WAVE_LOCK = threading.Lock()
_WAVE_STATUS = {'running': False, 'last': None}


def _truthy(val):
    return oneshot_digest._truthy(val)


def oneshot_fleet_enabled():
    """Everyone except parked families uses 2.0. Chained in /admin/flags
    to ONESHOT_DIGEST_ENABLED. Default OFF. Sunset: delete when 2.0 is
    the only path (user_on_live_path becomes 'enabled and not parked')."""
    return _truthy(os.environ.get('ONESHOT_FLEET_ENABLED'))


def oneshot_new_signups_enabled():
    """Families who have never been sent a digest start on 2.0. Default
    OFF. Chained to ONESHOT_DIGEST_ENABLED. Sunset: redundant once fleet
    is on — delete with the fleet flag."""
    return _truthy(os.environ.get('ONESHOT_NEW_SIGNUPS_ENABLED'))


def oneshot_cutover_waves_enabled():
    """Daily auto-wave (grade + promote passes). Default OFF. Chained to
    ONESHOT_DIGEST_ENABLED. Sunset: delete after fleet, or keep as a
    never-auto-promote kill switch."""
    return _truthy(os.environ.get('ONESHOT_CUTOVER_WAVES_ENABLED'))


def wave_size():
    raw = (os.environ.get('ONESHOT_CUTOVER_WAVE_SIZE') or '').strip()
    if not raw:
        return DEFAULT_WAVE_SIZE
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_WAVE_SIZE
    return max(1, min(n, 25))


def _now_iso():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def _today_iso():
    return datetime.now().strftime('%Y-%m-%d')


def _roster_names(children):
    names = set()
    for child in children or []:
        raw = (child.get('name') or '').strip().lower()
        first = raw.split()[0] if raw else ''
        if first and first not in GENERIC_LABELS and len(first) >= 2:
            names.add(first)
    return names


def _item_title(item):
    return (item.get('title') or item.get('task') or '').strip()


def _item_child(item):
    return (item.get('child') or item.get('child_name') or '').strip()


def _item_date(item):
    raw = (item.get('date') or item.get('deadline') or item.get('start_time')
           or '')
    return str(raw)[:10]


def is_named_kid_item(item, roster_names):
    """True when this row is about a real registered kid, not Family."""
    label = _item_child(item).lower()
    title = _item_title(item).lower()
    if label and label not in GENERIC_LABELS:
        if not roster_names:
            return True
        return any(n == label or n in label.split(',') or n in label.split()
                   for n in roster_names)
    if not roster_names:
        return False
    title_tokens = set(re.findall(r'[a-z][a-z]+', title))
    return bool(title_tokens & roster_names)


def _is_skippable_title(title):
    if oneshot_digest._conserve_is_catalog_noise(title):
        return True
    try:
        if oneshot_digest._CONGREGATION_ADULT_RE.search(title or ''):
            if not oneshot_digest._CONGREGATION_KID_HOOK_RE.search(title or ''):
                return True
    except Exception:
        pass
    return False


def _in_event_horizon(day, as_of):
    return oneshot_digest._date_within_horizon(
        day, as_of, oneshot_digest.REMEMBER_EVENT_HORIZON_DAYS)


def _in_action_horizon(day, as_of):
    if not day:
        return True
    return oneshot_digest._action_in_conserve_horizon(
        day, as_of, oneshot_digest.CONSERVE_ACTION_HORIZON_DAYS)


def score_cutover(pipeline_parsed, oneshot_result, children=None,
                  flags=None, as_of=None):
    """Pure grader. No I/O. Verdict: pass | hold | fail.

    FAIL — 2.0 crashed, or a still-true named-kid item is missing, or
    the check called the whole briefing systemic.
    HOLD — a wrong-kid finding, or the check had to hide a pile of junk.
    PASS — safe to move this family tomorrow.
    """
    as_of = as_of or _today_iso()
    roster = _roster_names(children)
    reasons = []
    missed = []
    flags = list(flags or [])
    if oneshot_result and oneshot_result.get('_check_flags') and not flags:
        flags = list(oneshot_result.get('_check_flags') or [])

    result = {
        'verdict': 'pass',
        'reasons': reasons,
        'missed': missed,
        'pipeline_events': 0,
        'oneshot_events': 0,
        'pipeline_actions': 0,
        'oneshot_actions': 0,
        'check_classes': {},
        'error': None,
        'as_of': as_of,
    }

    if not oneshot_result or oneshot_result.get('error'):
        err = (oneshot_result or {}).get('error') or 'empty 2.0 result'
        result['verdict'] = 'fail'
        result['error'] = err
        reasons.append('2.0 did not finish: %s' % err)
        return result

    pipeline_parsed = pipeline_parsed or {}
    oneshot_events = list(oneshot_result.get('events') or [])
    oneshot_actions = list(oneshot_result.get('action_items') or [])
    pipe_events = list(pipeline_parsed.get('events') or [])
    pipe_actions = list(pipeline_parsed.get('action_items') or [])
    result['pipeline_events'] = len(pipe_events)
    result['oneshot_events'] = len(oneshot_events)
    result['pipeline_actions'] = len(pipe_actions)
    result['oneshot_actions'] = len(oneshot_actions)

    compared = oneshot_digest.compare(
        {'events': oneshot_events, 'action_items': oneshot_actions},
        {'events': pipe_events, 'action_items': pipe_actions},
    )

    def _pipeline_item_for_title(kind, title):
        rows = pipe_events if kind == 'events' else pipe_actions
        for row in rows:
            if oneshot_digest._titles_match(_item_title(row), title):
                return row
        return {'title': title, 'task': title}

    for kind, horizon_fn in (
            ('events', _in_event_horizon),
            ('action_items', _in_action_horizon)):
        for title in (compared.get(kind) or {}).get('only_in_pipeline') or []:
            if _is_skippable_title(title):
                continue
            item = _pipeline_item_for_title(kind, title)
            if not is_named_kid_item(item, roster):
                continue
            day = _item_date(item)
            if kind == 'events' and not horizon_fn(day, as_of):
                continue
            if kind == 'action_items' and not horizon_fn(day, as_of):
                continue
            missed.append({
                'kind': 'event' if kind == 'events' else 'action',
                'title': title,
                'child': _item_child(item),
                'date': day,
            })

    class_counts = {}
    for flag in flags:
        cls = (flag.get('cls') or '').strip().lower() or 'legacy'
        class_counts[cls] = class_counts.get(cls, 0) + 1
    result['check_classes'] = class_counts

    hide_n = sum(1 for f in flags if (f.get('action') or '') == 'hide')
    if not hide_n:
        hide_n = sum(1 for f in flags if not f.get('cls'))

    named_pipeline = []
    for kind, rows, horizon_fn in (
            ('events', pipe_events, _in_event_horizon),
            ('action_items', pipe_actions, _in_action_horizon)):
        for item in rows:
            if not is_named_kid_item(item, roster):
                continue
            if _is_skippable_title(_item_title(item)):
                continue
            if not horizon_fn(_item_date(item), as_of):
                continue
            named_pipeline.append(item)
    oneshot_empty = (not oneshot_events) and (not oneshot_actions)

    if class_counts.get('systemic'):
        result['verdict'] = 'fail'
        reasons.append('The 2.0 check said the whole briefing looked wrong.')
    if missed:
        result['verdict'] = 'fail'
        reasons.append(
            '2.0 dropped %d real kid item%s we already had stored.'
            % (len(missed), '' if len(missed) == 1 else 's'))
    if oneshot_empty and named_pipeline:
        result['verdict'] = 'fail'
        reasons.append(
            '2.0 wrote an empty briefing but the old engine still had '
            'real kid items.')

    if result['verdict'] != 'fail':
        if class_counts.get('wrong_kid'):
            result['verdict'] = 'hold'
            reasons.append(
                'A kid name looked wrong. 2.0 would blank the pill and '
                'keep the row — you look before we move them.')
        elif hide_n >= HIDE_HOLD_THRESHOLD:
            result['verdict'] = 'hold'
            reasons.append(
                'The check hid %d junk rows. Fine to send, not fine to '
                'auto-move.' % hide_n)

    if result['verdict'] == 'pass':
        reasons.append('Safe to move. No dropped kid item, no wrong kid.')
    result['missed'] = missed
    return result


def _never_sent_digest(db, user):
    uid = (user or {}).get('id')
    if not uid or db is None:
        return False
    try:
        rows = db.get_user_digest_history(uid, limit=1) or []
        return not rows
    except Exception:
        return False


def _row_blocked(user):
    return bool((user or {}).get('oneshot_blocked_at'))


def _row_promoted(user):
    return bool((user or {}).get('oneshot_live_at'))


def _lookup_user(email, user=None, db=None):
    if user is not None:
        return user
    addr = oneshot_digest._norm_email(email)
    if db is not None:
        try:
            return db.get_user_by_email(addr)
        except Exception:
            return None
    try:
        from database import Database
        return Database().get_user_by_email(addr)
    except Exception:
        return None


def cutover_live_for(email, user=None, db=None):
    """Would this account's next send use 2.0? Master-off short-circuits.

    Order: parked beats everything; then allowlist, then a promote write,
    then fleet, then never-sent new signups.
    """
    if not oneshot_digest.oneshot_digest_enabled():
        return False
    addr = oneshot_digest._norm_email(email)
    row = _lookup_user(addr, user=user, db=db)
    if _row_blocked(row):
        return False
    allow = oneshot_digest._narrow_allowlist(
        oneshot_digest.LIVE_ALLOWLIST, 'ONESHOT_DIGEST_ACCOUNTS')
    if addr in allow:
        return True
    if _row_promoted(row):
        return True
    if row is None:
        return False
    if oneshot_fleet_enabled():
        return True
    if oneshot_new_signups_enabled():
        hist_db = db
        if hist_db is None and row is not None:
            try:
                from database import Database
                hist_db = Database()
            except Exception:
                hist_db = None
        if _never_sent_digest(hist_db, row):
            return True
    return False


def live_emails(db=None):
    """Who the 2.0 scoreboard / deep-scan 'all' should cover."""
    allow = set(oneshot_digest._narrow_allowlist(
        oneshot_digest.LIVE_ALLOWLIST, 'ONESHOT_DIGEST_ACCOUNTS'))
    if db is None or not hasattr(db, 'get_active_users'):
        return sorted(allow)
    try:
        users = db.get_active_users() or []
    except Exception:
        return sorted(allow)
    out = set(allow)
    blocked = set()
    for user in users:
        email = oneshot_digest._norm_email(user.get('email'))
        if not email:
            continue
        if _row_blocked(user):
            blocked.add(email)
            continue
        if cutover_live_for(email, user=user, db=db):
            out.add(email)
    return sorted(e for e in out if e not in blocked)


def _gradeable(user):
    if not user or not user.get('is_active', 1):
        return False
    if _row_blocked(user):
        return False
    if user.get('reauth_required_at') or user.get('digests_stopped_at'):
        return False
    return True


def plan_wave(db, limit=None):
    """Active families not already on 2.0, not parked, oldest first."""
    limit = int(limit or wave_size())
    users = []
    try:
        users = db.get_active_users() or []
    except Exception:
        users = []
    planned = []
    for user in sorted(users, key=lambda u: (
            u.get('created_at') or '', u.get('email') or '')):
        email = oneshot_digest._norm_email(user.get('email'))
        if not email or not _gradeable(user):
            continue
        if cutover_live_for(email, user=user, db=db):
            continue
        planned.append({
            'email': email,
            'user_id': user.get('id'),
            'name': (user.get('display_name') or '').strip()
                    or email.split('@')[0],
            'grade': (user.get('oneshot_grade') or '').strip() or None,
            'graded_at': user.get('oneshot_graded_at'),
        })
        if len(planned) >= limit:
            break
    return planned


def pipeline_window_parsed(db, user_id, as_of=None, days=14):
    """Visible stored rows for the grader — not dismissed, not hidden."""
    as_of = as_of or _today_iso()
    events, actions = [], []
    try:
        events = list(db.get_week_ahead_events(user_id, as_of=as_of) or [])
    except Exception as e:
        print(f'[cutover] week-ahead read failed (non-fatal): {e}')
    try:
        actions = list(db.get_open_action_items(user_id, as_of=as_of) or [])
    except Exception as e:
        print(f'[cutover] open-actions read failed (non-fatal): {e}')
    out_events = []
    for ev in events:
        title = (ev.get('title') or '').strip()
        if not title:
            continue
        out_events.append({
            'title': title,
            'date': (ev.get('start_time') or '')[:10] or None,
            'child': ev.get('child_name') or '',
        })
    out_actions = []
    for act in actions:
        task = (act.get('task') or '').strip()
        if not task:
            continue
        out_actions.append({
            'task': task,
            'deadline': (act.get('deadline') or '')[:10] or None,
            'child': act.get('child_name') or '',
        })
    return {
        'events': out_events,
        'action_items': out_actions,
        '_window_days': days,
        '_as_of': as_of,
    }


def grade_user(db, user, client=None, emails=None, persist_grade=True,
               as_of=None, oneshot_result=None, pipeline_parsed=None):
    """Grade one family. Inject oneshot_result to stay offline in tests."""
    as_of = as_of or _today_iso()
    uid = user['id']
    email = oneshot_digest._norm_email(user.get('email'))
    children = []
    try:
        children = list(db.get_user_children(uid) or [])
    except Exception:
        children = []
    if pipeline_parsed is None:
        pipeline_parsed = pipeline_window_parsed(db, uid, as_of=as_of)
    if oneshot_result is None:
        oneshot_result = oneshot_digest.run_oneshot_digest(
            db, uid, days=2, client=client, emails=emails,
            persist=False, check=True, as_of=as_of)
    grade = score_cutover(
        pipeline_parsed, oneshot_result, children=children,
        flags=(oneshot_result or {}).get('_check_flags'), as_of=as_of)
    grade['email'] = email
    grade['user_id'] = uid
    if persist_grade and hasattr(db, 'record_oneshot_grade'):
        try:
            db.record_oneshot_grade(
                uid, email, grade['verdict'], grade)
        except Exception as e:
            print(f'[cutover] grade persist failed for {email}: {e}')
    return grade


def promote_user(db, user, reason='wave', spawn_scan=True):
    """Write oneshot_live_at. Next send is 2.0. Spawns the May 1 sweep."""
    uid = user['id']
    email = oneshot_digest._norm_email(user.get('email'))
    if _row_blocked(user):
        return {'ok': False, 'email': email, 'error': 'parked'}
    db.set_oneshot_live(uid)
    print(f'[cutover] promoted {email} reason={reason}')
    if spawn_scan:
        try:
            oneshot_digest.spawn_cutover_deep_scan(
                uid, email, persist=True)
        except Exception as e:
            print(f'[cutover] deep-scan spawn failed for {email}: {e}')
    return {'ok': True, 'email': email, 'reason': reason}


def park_user(db, user, reason=''):
    """Instant per-person undo. Beats allowlist and fleet."""
    uid = user['id']
    email = oneshot_digest._norm_email(user.get('email'))
    db.set_oneshot_blocked(uid, reason or 'parked by founder')
    print(f'[cutover] parked {email} reason={reason!r}')
    return {'ok': True, 'email': email, 'parked': True}


def unpark_user(db, user):
    """Clears the park. Does not auto-promote."""
    uid = user['id']
    email = oneshot_digest._norm_email(user.get('email'))
    db.clear_oneshot_blocked(uid)
    print(f'[cutover] unparked {email}')
    return {'ok': True, 'email': email, 'parked': False}


def execute_wave(db, limit=None, promote_passes=True, grade_fn=None,
                 notify=False, spawn_scan=True):
    """Grade the next cohort. Promote only PASSes unless promote_passes=False."""
    planned = plan_wave(db, limit=limit)
    results = []
    grader = grade_fn or (lambda user: grade_user(db, user))
    for row in planned:
        user = db.get_user_by_email(row['email']) or row
        try:
            grade = grader(user)
        except Exception as e:
            grade = {
                'verdict': 'fail',
                'email': row['email'],
                'user_id': row.get('user_id'),
                'error': '%s: %s' % (type(e).__name__, e),
                'reasons': ['Grader crashed: %s' % e],
                'missed': [],
            }
        promoted = False
        if (promote_passes and grade.get('verdict') == 'pass'
                and hasattr(db, 'set_oneshot_live')):
            promote_user(db, user, reason='wave', spawn_scan=spawn_scan)
            promoted = True
            if hasattr(db, 'mark_oneshot_grade_promoted'):
                try:
                    db.mark_oneshot_grade_promoted(user['id'])
                except Exception:
                    pass
        results.append({
            'email': row['email'],
            'verdict': grade.get('verdict'),
            'reasons': grade.get('reasons') or [],
            'missed': grade.get('missed') or [],
            'promoted': promoted,
            'error': grade.get('error'),
        })
    summary = {
        'n': len(results),
        'passed': sum(1 for r in results if r['verdict'] == 'pass'),
        'held': sum(1 for r in results if r['verdict'] == 'hold'),
        'failed': sum(1 for r in results if r['verdict'] == 'fail'),
        'promoted': sum(1 for r in results if r['promoted']),
        'results': results,
    }
    _WAVE_STATUS['last'] = {
        'at': _now_iso(),
        'promoted': summary['promoted'],
        'held': summary['held'],
        'failed': summary['failed'],
    }
    if notify:
        _notify_wave(summary)
    return summary


def spawn_wave(db, limit=None, promote_passes=True):
    """Background so the admin click does not hold the one web worker."""
    if not _WAVE_LOCK.acquire(blocking=False):
        return {'ok': False, 'error': 'a wave is already running'}
    _WAVE_STATUS['running'] = True

    def _run():
        try:
            execute_wave(
                db, limit=limit, promote_passes=promote_passes, notify=True)
        except Exception as e:
            print(f'[cutover] wave thread failed: {e}')
            _WAVE_STATUS['last'] = {'at': _now_iso(), 'error': str(e)}
        finally:
            _WAVE_STATUS['running'] = False
            _WAVE_LOCK.release()

    threading.Thread(
        target=_run, name='oneshot-cutover-wave', daemon=True).start()
    return {'ok': True, 'running': True, 'limit': int(limit or wave_size())}


def wave_status():
    return dict(_WAVE_STATUS)


def process_cutover_waves():
    """Hourly/daily scheduler entry. No-op unless the waves flag is on."""
    if not oneshot_digest.oneshot_digest_enabled():
        return {'skipped': 'engine_off'}
    if not oneshot_cutover_waves_enabled():
        return {'skipped': 'waves_off'}
    from database import Database
    return execute_wave(Database(), promote_passes=True, notify=True)


def _notify_wave(summary):
    n = summary.get('promoted') or 0
    held = summary.get('held') or 0
    failed = summary.get('failed') or 0
    if n + held + failed == 0:
        return
    lines = [
        'Moved %d famil%s to Digest 2.0.'
        % (n, 'y' if n == 1 else 'ies'),
    ]
    if held:
        lines.append('%d waiting on you (a kid name looked wrong).' % held)
    if failed:
        lines.append('%d failed the check (a real kid item was missing).' % failed)
    lines.append('Board: https://dailynest.io/admin/oneshot-cutover')
    body = '\n'.join(lines)
    try:
        from notifications import send_alert_email
        send_alert_email('DailyNest: 2.0 cutover wave', body)
    except Exception as e:
        print(f'[cutover] wave notify failed: {e}')


def board_rows(db):
    """One row per active family for the admin board."""
    users = []
    try:
        users = db.get_active_users() or []
    except Exception:
        users = []
    rows = []
    for user in users:
        email = oneshot_digest._norm_email(user.get('email'))
        if not email:
            continue
        live = cutover_live_for(email, user=user, db=db)
        parked = _row_blocked(user)
        if parked:
            status = 'parked'
        elif live and _row_promoted(user):
            status = 'live_promoted'
        elif live:
            status = 'live_allowlist' if email in oneshot_digest.LIVE_ALLOWLIST else 'live_fleet'
        elif (user.get('oneshot_grade') or '') == 'hold':
            status = 'hold'
        elif (user.get('oneshot_grade') or '') == 'fail':
            status = 'fail'
        elif (user.get('oneshot_grade') or '') == 'pass':
            status = 'ready'
        else:
            status = 'pending'
        rows.append({
            'email': email,
            'user_id': user.get('id'),
            'name': (user.get('display_name') or '').strip()
                    or email.split('@')[0],
            'status': status,
            'live': live,
            'parked': parked,
            'grade': user.get('oneshot_grade'),
            'graded_at': user.get('oneshot_graded_at'),
            'blocked_reason': user.get('oneshot_blocked_reason'),
            'digest_time': user.get('digest_time'),
            'timezone': user.get('timezone'),
        })
    rows.sort(key=lambda r: (
        {'fail': 0, 'hold': 1, 'ready': 2, 'pending': 3,
         'parked': 4, 'live_promoted': 5, 'live_allowlist': 6,
         'live_fleet': 7}.get(r['status'], 9),
        r['email'],
    ))
    return rows


def board_counts(rows):
    counts = {
        'n': len(rows),
        'live': 0,
        'ready': 0,
        'hold': 0,
        'fail': 0,
        'pending': 0,
        'parked': 0,
    }
    for row in rows:
        if row['live']:
            counts['live'] += 1
        elif row['status'] in counts:
            counts[row['status']] += 1
    return counts
