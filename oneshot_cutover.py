"""Digest 2.0 fleet cutover — runs on its own until everyone is on 2.0.

The 9 friendlies are already on 2.0 via LIVE_ALLOWLIST. Everyone else
moves without you clicking, unless a quality check says stop.

How it works, in plain words:

1. The big switch `ONESHOT_DIGEST_ENABLED` still wins. Off = nobody on 2.0.
2. A family you block (`oneshot_blocked_at`) stays on the old briefing —
   or, with `BLOCK_MEANS_NO_SEND` on, gets no letter at all until you
   unblock them. See `block_means_no_send_enabled()`.
3. Every day at 05:00 UTC we grade the next group against their real
   kid items. 2.0 must be at least as good as 1.0 or they stay put.
4. Pace is set to finish by 2 September 2026 unless a quality halt fires
   (the engine crashed or wrote empty letters). Leftover 1.0 to-dos do
   not freeze the line. A stale halt from an older grader clears itself.
5. New families get both briefings in the background on their first
   letter. They start on 2.0 unless 1.0 is clearly better. The letter
   that ships is the 2.0 we already graded.
6. You get a plain-language email every day: who moved, why, when,
   and whether 2.0 is actually beating 1.0.
7. `ONESHOT_FLEET_ENABLED` is the last-resort everyone-left switch.
   Daily waves are the 2-week path — do not flip fleet to skip the check.

Admin: /admin/oneshot-cutover
Kill switches: set `ONESHOT_CUTOVER_WAVES_ENABLED=0` or
`ONESHOT_NEW_SIGNUPS_ENABLED=0`. Unset means ON once the engine is on.
Sunset: delete these flags when 2.0 is the only path. Park stays as
the one-person undo.
"""

from __future__ import annotations

import json
import math
import os
import threading
from datetime import date, datetime, timezone

import oneshot_digest

DEFAULT_WAVE_SIZE = 8
HIDE_HOLD_THRESHOLD = 4
SIGNIFICANT_JUNK = 8
MAX_DAILY_QUOTA = 12
HALT_FAIL_RATE = 0.40
HALT_MIN_N = 3
HOLD_RETRY_DAYS = 2
FLEET_DEADLINE = date(2026, 9, 2)
# Bump when the grader's miss rules change so last night's freeze and
# 2-day skip do not keep using the old score. v3 = 1am ET 2026-08-21
# died on a temperature TypeError; that halt must not stick.
# v4 = Family-pill "grace period" is not a kid named Grace.
# v5 = honest scoring (checker hides are not wins over 1.0; a stored
# twin a visible 2.0 row already covers is not a miss) + wave hygiene
# (no double-grading, sticky misses stop re-rolling). Bumping is also
# the retro fix: every v4 fail/hold re-grades at the next wave under
# the corrected rules instead of sitting stuck.
# Sunset: delete the stale-halt clear once v1/v2 rows are gone.
GRADER_VERSION = 5
_OFFISH = ('0', 'false', 'no', 'off')

GENERIC_LABELS = frozenset({
    '', 'family', 'unknown', 'both', 'all', 'none', 'n/a', 'na',
})

_WAVE_LOCK = threading.Lock()
_WAVE_STATUS = {'running': False, 'last': None}


def _truthy(val):
    return oneshot_digest._truthy(val)


def _kill_default_on(name):
    """Unset/empty = ON. 0/false/no/off = off. Matches /admin/flags killsw."""
    raw = (os.environ.get(name) or '').strip().lower()
    return raw not in _OFFISH


def oneshot_fleet_enabled():
    """Everyone except blocked families uses 2.0. Chained in /admin/flags
    to ONESHOT_DIGEST_ENABLED. Default OFF. Daily waves are the 2-week
    path — do not flip this to skip the grade. Sunset: delete when 2.0
    is the only path."""
    return _truthy(os.environ.get('ONESHOT_FLEET_ENABLED'))


def oneshot_new_signups_enabled():
    """First digest dual-renders 1.0 and 2.0, then starts them on 2.0
    unless 1.0 is clearly better. Kill switch: unset = ON. Set to 0 to
    leave new families on 1.0 until a daily wave picks them up. Sunset:
    redundant once fleet is on — delete with the fleet flag."""
    return _kill_default_on('ONESHOT_NEW_SIGNUPS_ENABLED')


def oneshot_cutover_waves_enabled():
    """Daily auto-wave. Kill switch: unset = ON. Set to 0 to stop the
    overnight move. Still no-ops if the live engine is off. Sunset:
    delete after fleet, or keep as a never-auto-promote kill switch."""
    return _kill_default_on('ONESHOT_CUTOVER_WAVES_ENABLED')


def repair_visible_coverage_enabled():
    """Repair counts only rows the parent will SEE as coverage, matching
    the grader (score_cutover's visible-only coverage). Default OFF =
    the old all-rows coverage, byte-identical. Sunset: pure correctness
    fix — once ON two clean weeks, make visible-only unconditional and
    delete this flag with the all-rows branch."""
    return _truthy(os.environ.get('CUTOVER_REPAIR_VISIBLE_COVERAGE'))


def grader_hidden_not_covered_enabled():
    """A row the pre-send checker hid does not satisfy a stored kid item
    at the compare() step, so the miss is seen instead of swallowed and
    repair copies the row back. CHAINED to the repair fix: without
    visible-only repair coverage this turns a silent pass into an
    un-fixable fail. Default OFF = byte-identical. Sunset: retire with
    CUTOVER_REPAIR_VISIBLE_COVERAGE — when that becomes unconditional,
    make this unconditional in the same change and delete both flags."""
    return (_truthy(os.environ.get('GRADER_HIDDEN_NOT_COVERED'))
            and repair_visible_coverage_enabled())


def wave_size():
    raw = (os.environ.get('ONESHOT_CUTOVER_WAVE_SIZE') or '').strip()
    if not raw:
        return DEFAULT_WAVE_SIZE
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_WAVE_SIZE
    return max(1, min(n, 25))


def clamp_admin_wave_limit(limit):
    """Admin `limit=` cannot ask the one web worker to grade the fleet."""
    if limit is None or limit == '':
        return wave_size()
    try:
        n = int(limit)
    except (TypeError, ValueError):
        return wave_size()
    return max(1, min(n, MAX_DAILY_QUOTA))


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


def is_named_kid_item(item, roster_names, children=None):
    """True when this row is about a real registered kid, not Family.

    A Family pill only counts when the headline names a roster kid as a
    person. Token overlap is too loose: "grace period" is not Grace.
    """
    label = _item_child(item).lower()
    title = _item_title(item)
    if label and label not in GENERIC_LABELS:
        if not roster_names:
            return True
        return any(n == label or n in label.split(',') or n in label.split()
                   for n in roster_names)
    kids = children if children is not None else [
        {'name': n} for n in (roster_names or [])]
    return oneshot_digest._title_names_roster_kid(title, kids)


def _is_skippable_title(title, children=None, as_of=None):
    if oneshot_digest._conserve_is_catalog_noise(
            title, children=children, as_of=as_of):
        return True
    try:
        if oneshot_digest._CONGREGATION_ADULT_RE.search(title or ''):
            if not oneshot_digest._CONGREGATION_KID_HOOK_RE.search(title or ''):
                return True
    except Exception:
        pass
    return False


def _collapse_duplicate_misses(missed):
    """1.0 often stored the same homework three times. One miss is enough.

    Same headline + two roster kids is two forms (Allison Hamilton
    2026-08-23 Awana), not a duplicate.
    """
    kept = []
    for row in missed or []:
        title = row.get('title') or ''
        child = (row.get('child') or '').strip().lower()
        if any(
                oneshot_digest._titles_match(title, k.get('title') or '')
                and (k.get('child') or '').strip().lower() == child
                for k in kept):
            continue
        kept.append(row)
    return kept


def _undated_homework_is_a_miss(task, children=None, child_name=None,
                                as_of=None):
    """Allison Hamilton 2026-08-23: every still-true 1.0 to-do was
    undated. Skipping all undated rows let 2.0 drop both Awana forms,
    cafeteria, portraits, the leotard, and the PTO reply and still
    pass. Leftover votes / belt-testing are not a miss. Open-ended
    "share the schedule / coordinate therapy" leftovers stay not-a-miss
    (Josh 2026-08-21)."""
    t = (task or '').strip()
    if not t or oneshot_digest._conserve_is_catalog_noise(
            t, children=children, as_of=as_of):
        return False
    low = t.lower()
    if 'share ' in low or 'coordinat' in low:
        return False
    if oneshot_digest._NAMED_PILL_TODO_RE.search(t):
        return True
    if oneshot_digest._OPEN_HOMEWORK_RE.search(t):
        return True
    return oneshot_digest._looks_like_open_homework(
        t, children=children, child_name=child_name, as_of=as_of)


def _in_event_horizon(day, as_of):
    return oneshot_digest._date_within_horizon(
        day, as_of, oneshot_digest.REMEMBER_EVENT_HORIZON_DAYS)


def _in_action_horizon(day, as_of, task=None, children=None, child_name=None):
    if not day:
        return True
    return oneshot_digest._action_in_conserve_horizon(
        day, as_of, oneshot_digest.CONSERVE_ACTION_HORIZON_DAYS,
        task=task, children=children, child_name=child_name)


def score_cutover(pipeline_parsed, oneshot_result, children=None,
                  flags=None, as_of=None):
    """Pure grader. No I/O. Verdict: pass | hold | fail.

    FAIL — 2.0 crashed, or a still-true named-kid item is missing, or
    the check called the whole briefing systemic, or 2.0 is a junk pile.
    HOLD — a wrong-kid finding, or the check had to hide a pile of junk.
    PASS — 2.0 is at least as good as 1.0.

    Winner: 2.0_better | tie | 1.0_better | 1.0_significantly_better.
    Existing families auto-move only on pass. New families auto-move
    unless the winner is 1.0_significantly_better.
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
        'grader_version': GRADER_VERSION,
    }

    if not oneshot_result or oneshot_result.get('error'):
        err = (oneshot_result or {}).get('error') or 'empty 2.0 result'
        result['verdict'] = 'fail'
        result['error'] = err
        result['winner'] = '1.0_significantly_better'
        result['oneshot_better'] = False
        result['pipeline_significantly_better'] = True
        result['extras'] = []
        result['hide_n'] = 0
        reasons.append('2.0 did not finish: %s' % err)
        return result

    pipeline_parsed = pipeline_parsed or {}
    pipe_err = (pipeline_parsed.get('_unavailable')
                or pipeline_parsed.get('error'))
    if pipe_err:
        result['verdict'] = 'hold'
        result['error'] = str(pipe_err)[:500]
        result['winner'] = 'inconclusive'
        result['oneshot_better'] = False
        result['pipeline_significantly_better'] = False
        result['extras'] = []
        result['hide_n'] = 0
        reasons.append(
            'I could not finish the old briefing to compare, so I '
            'did not treat this as a win for either side.')
        return result

    oneshot_events = list(oneshot_result.get('events') or [])
    oneshot_coming = list(oneshot_result.get('coming_up') or [])
    oneshot_actions = list(oneshot_result.get('action_items') or [])
    pipe_events = list(pipeline_parsed.get('events') or [])
    pipe_actions = list(pipeline_parsed.get('action_items') or [])
    result['pipeline_events'] = len(pipe_events)
    result['oneshot_events'] = len(oneshot_events)
    result['pipeline_actions'] = len(pipe_actions)
    result['oneshot_actions'] = len(oneshot_actions)

    _os_events = oneshot_events + oneshot_coming
    _os_actions = oneshot_actions
    if grader_hidden_not_covered_enabled():
        _os_events = [r for r in _os_events
                      if not oneshot_digest._row_is_hidden(r, 'event', flags)]
        _os_actions = [r for r in _os_actions
                       if not oneshot_digest._row_is_hidden(r, 'action', flags)]
    compared = oneshot_digest.compare(
        {'events': _os_events, 'action_items': _os_actions},
        {'events': pipe_events, 'action_items': pipe_actions},
    )

    def _pipeline_item_for_title(kind, title):
        rows = pipe_events if kind == 'events' else pipe_actions
        for row in rows:
            if oneshot_digest._titles_match(_item_title(row), title):
                return row
        return {'title': title, 'task': title}

    # 1.0 often stored near-duplicate twins ("(start)"/"(end)" series
    # rows, triple-stored homework). compare() matches greedily one-to-
    # one, so a single 2.0 row consumes one twin and the leftover twin
    # reads as a "miss" no letter can ever satisfy — Julie was graded
    # fail 4x in one day (2026-08-21) on a camp row 2.0 actually had,
    # and repair refused to copy it for the same coverage reason. A
    # stored title a visible 2.0 row already covers is not a miss.
    # Visible only: a check-hidden junk row must not "cover" a real
    # stored item (that is how Josh's Friday to-do vanished once).
    visible_titles = {
        'events': oneshot_digest._visible_titles(
            oneshot_events + oneshot_coming, 'event', flags),
        'action_items': oneshot_digest._visible_titles(
            oneshot_actions, 'action', flags),
    }
    visible_kids = {
        'events': oneshot_digest._visible_kids(
            oneshot_events + oneshot_coming, 'event', flags),
        'action_items': oneshot_digest._visible_kids(
            oneshot_actions, 'action', flags),
    }

    for kind, horizon_fn in (
            ('events', _in_event_horizon),
            ('action_items', _in_action_horizon)):
        claimed_ids = set()
        for title in (compared.get(kind) or {}).get('only_in_pipeline') or []:
            if _is_skippable_title(title, children=children, as_of=as_of):
                continue
            conserved_kind = 'action' if kind == 'action_items' else 'event'
            if any(
                    oneshot_digest._titles_match(title, c.get('title') or '')
                    for c in (oneshot_result.get('_conserved') or [])
                    if (c.get('kind') or 'event') == conserved_kind):
                continue
            already_kids = [
                m.get('child') or ''
                for m in missed
                if oneshot_digest._titles_match(m.get('title') or '', title)
            ]
            item = None
            rows = pipe_events if kind == 'events' else pipe_actions
            for row in rows:
                if id(row) in claimed_ids:
                    continue
                if not oneshot_digest._titles_match(_item_title(row), title):
                    continue
                if oneshot_digest._store_already_covers(
                        title, visible_titles[kind], children=children,
                        stored_child=_item_child(row),
                        existing_children=(visible_kids[kind] or []) + already_kids):
                    continue
                item = row
                break
            if item is None:
                continue
            if not is_named_kid_item(item, roster, children=children):
                continue
            day = _item_date(item)
            if kind == 'events' and not horizon_fn(day, as_of):
                continue
            if kind == 'action_items' and not _in_action_horizon(
                    day, as_of, task=title, children=children,
                    child_name=_item_child(item)):
                continue
            # Extra leftover dump is not a miss. Real undated homework
            # (forms, cafeteria, portraits, a school reply) is.
            if kind == 'action_items' and not day:
                if not _undated_homework_is_a_miss(
                        title, children=children,
                        child_name=_item_child(item), as_of=as_of):
                    continue
            claimed_ids.add(id(item))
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

    def _oneshot_item_for_title(kind, title):
        rows = (oneshot_events + oneshot_coming) if kind == 'events' else oneshot_actions
        for row in rows:
            if oneshot_digest._titles_match(_item_title(row), title):
                return row
        return {'title': title, 'task': title}

    extras = []
    for kind, horizon_fn in (
            ('events', _in_event_horizon),
            ('action_items', _in_action_horizon)):
        for title in (compared.get(kind) or {}).get('only_in_oneshot') or []:
            if _is_skippable_title(title, children=children, as_of=as_of):
                continue
            item = _oneshot_item_for_title(kind, title)
            if not is_named_kid_item(item, roster, children=children):
                continue
            day = _item_date(item)
            if kind == 'events' and not horizon_fn(day, as_of):
                continue
            if kind == 'action_items' and not _in_action_horizon(
                    day, as_of, task=title, children=children,
                    child_name=_item_child(item)):
                continue
            extras.append({
                'kind': 'event' if kind == 'events' else 'action',
                'title': title,
                'child': _item_child(item),
                'date': day,
            })

    named_pipeline = []
    for kind, rows, horizon_fn in (
            ('events', pipe_events, _in_event_horizon),
            ('action_items', pipe_actions, _in_action_horizon)):
        for item in rows:
            if not is_named_kid_item(item, roster, children=children):
                continue
            if _is_skippable_title(
                    _item_title(item), children=children, as_of=as_of):
                continue
            if kind == 'events' and not horizon_fn(_item_date(item), as_of):
                continue
            if kind == 'action_items' and not _in_action_horizon(
                    _item_date(item), as_of, task=_item_title(item),
                    children=children, child_name=_item_child(item)):
                continue
            if kind == 'action_items' and not _item_date(item):
                continue
            named_pipeline.append(item)
    oneshot_empty = (
        (not oneshot_events) and (not oneshot_actions) and (not oneshot_coming)
        and not any((c.get('title') or '').strip()
                    for c in (oneshot_result.get('_conserved') or [])))
    missed = _collapse_duplicate_misses(missed)

    if class_counts.get('systemic'):
        result['verdict'] = 'fail'
        reasons.append('The 2.0 check said the whole briefing looked wrong.')
    if missed:
        result['verdict'] = 'fail'
        reasons.append(
            '2.0 dropped %d real kid item%s the old briefing had.'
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

    if result['verdict'] == 'fail':
        winner = '1.0_significantly_better'
    elif result['verdict'] == 'hold':
        winner = '1.0_better'
    elif extras:
        winner = '2.0_better'
        reasons.append(
            'Safe to move. 2.0 kept every kid item and found %d '
            'the old briefing did not.' % len(extras))
    elif hide_n > 0:
        # A hide is junk 2.0 itself wrote and its own checker caught.
        # That is the safety net working, not a win over 1.0 — scoring
        # it "2.0_better" flattered the daily scoreboard the founder
        # decides from. Still safe to move: the letter that sends is
        # clean either way.
        winner = 'tie'
        reasons.append(
            'Safe to move. 2.0 kept every kid item; its own checker '
            'hid %d junk row%s it wrote before send.'
            % (hide_n, '' if hide_n == 1 else 's'))
    else:
        winner = 'tie'
        reasons.append('Safe to move. Same kid items on both briefings.')

    result['missed'] = missed
    result['extras'] = extras
    result['winner'] = winner
    result['oneshot_better'] = winner == '2.0_better'
    result['pipeline_significantly_better'] = (
        winner == '1.0_significantly_better')
    result['hide_n'] = hide_n
    return result


def _has_sent_digest(db, user):
    """True when this family has already received a briefing.

    New families (never sent) belong to the first-digest dual trial,
    not the daily wave. Missing helpers fail open to "has sent" so a
    wave still covers them rather than skipping the whole list.
    """
    uid = (user or {}).get('id')
    if not uid or db is None:
        return False
    if hasattr(db, 'get_last_digest_sent_at'):
        try:
            return bool(db.get_last_digest_sent_at(uid))
        except Exception:
            pass
    try:
        rows = db.get_user_digest_history(uid, limit=1) or []
        return bool(rows)
    except Exception:
        return True


def _never_sent_digest(db, user):
    return not _has_sent_digest(db, user)


def _row_blocked(user):
    """True when this account is blocked (users.oneshot_blocked_at set).

    Historically this only decided 2.0-vs-1.0 for the family's next send
    (see cutover_live_for / user_on_live_path — a blocked row always fell
    through to the legacy 1.0 pipeline). BLOCK_MEANS_NO_SEND changes what
    a True here means for the send itself, not what this predicate reads:
    see block_means_no_send_enabled().
    """
    return bool((user or {}).get('oneshot_blocked_at'))


def block_means_no_send_enabled() -> bool:
    """BLOCK_MEANS_NO_SEND (default OFF, 2026-09-09; renamed from
    PARK_MEANS_NO_SEND the same day so this admin switch — keeping one
    family off the 2.0 pipeline — stops sharing the word "park" with the
    unrelated pre-write-and-hold-until-release-time mechanism
    (first_letter_freeze.py / overnight_hold.py), which is what "park"
    means in Alix's own working vocabulary). Founder decision: a blocked
    family (`_row_blocked`) should get NO letter at all — not a 2.0
    letter, not a 1.0 fallback — until someone unblocks them. Today,
    without this flag, blocking only decides which ENGINE writes the
    letter: `cutover_live_for` returns False for a blocked row and
    `run_digest_for_user` falls through to the legacy 1.0 pipeline, which
    still scans, parses and sends. That fallthrough is what this flag
    closes: `run_digest_for_user` (and `run_digest_for_household`, which
    delegates into it) checks this flag plus `_row_blocked` BEFORE any
    Gmail scan or parser call and, if both are true, skips the whole run
    — a `digest_jobs` row is still written (status='paused', mirroring
    the `digests_stopped` guard's shape) so the skip is never silent.
    Applies uniformly, including an admin's manual "send now" click —
    deliberately no bypass, so "no letter at all" means literally none.
    Read at call time so a Render flip takes effect on the next run with
    no redeploy. OFF = byte-identical to today (a blocked family still
    gets a 1.0 letter). SUNSET: retire once ON two clean weeks with no
    complaint from a blocked family expecting the old fallback, then
    delete the flag and the OFF branch. See tests/test_block_means_no_send.py.
    """
    v = (os.environ.get('BLOCK_MEANS_NO_SEND') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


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

    Order: blocked beats everything; then allowlist, then a promote write,
    then fleet. New signups are NOT automatically live — their first
    digest dual-renders and promotes only when 2.0 is at least as good.

    A False here does NOT by itself mean "will send on 1.0" — a blocked
    row (the reason this returns False for a blocked account) may instead
    get no letter at all; see block_means_no_send_enabled().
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


def _grade_row_version(row):
    """Grader version off a stored grade row. Dedicated column first;
    the detail JSON is truncated at 8,000 chars, so a big grade used to
    make json.loads throw and the caller's fail-open re-graded that
    family every single day."""
    row = row or {}
    version = row.get('grader_version')
    if version is not None:
        try:
            return int(version)
        except (TypeError, ValueError):
            pass
    try:
        detail = json.loads(row.get('detail') or '{}')
        return int(detail.get('grader_version') or 0)
    except Exception:
        return 0


def _grade_row_missed_titles(row):
    """Normalized missed-title set from a stored grade row, or None when
    unreadable. Reads the dedicated 4,000-char column, never the
    truncatable detail blob."""
    try:
        titles = json.loads((row or {}).get('missed_kid_titles') or '[]')
    except Exception:
        return None
    out = frozenset(
        (t or '').strip().lower() for t in titles if (t or '').strip())
    return out or None


def _sticky_missed(db, user):
    """Last two grades: same grader, both fails, identical missed titles.

    Re-grading cannot change that outcome — Julie was graded 4x in one
    day (2026-08-21) on the same camp row, a fresh model run each time.
    Sticky families come out of the same-day recovery queue and go on
    the founder letter as "needs your call" instead."""
    if db is None or not hasattr(db, 'get_oneshot_grades'):
        return False
    try:
        rows = db.get_oneshot_grades(user.get('id'), limit=2) or []
    except Exception:
        return False
    if len(rows) < 2:
        return False
    latest, prior = rows[0], rows[1]
    for row in (latest, prior):
        if (row.get('verdict') or '').strip().lower() != 'fail':
            return False
        if _grade_row_version(row) != GRADER_VERSION:
            return False
    t_latest = _grade_row_missed_titles(latest)
    t_prior = _grade_row_missed_titles(prior)
    return bool(t_latest) and t_latest == t_prior


def _recently_failed_grade(user, today=None, db=None):
    """A hold/fail in the last HOLD_RETRY_DAYS must not eat the daily slot.

    An older grader's fail does not skip — we re-check with the new rules
    so last night's leftover-todo freeze cannot stall a family for 2 days.
    """
    grade = (user.get('oneshot_grade') or '').strip().lower()
    if grade not in ('hold', 'fail'):
        return False
    if db is not None and hasattr(db, 'get_latest_oneshot_grade'):
        try:
            row = db.get_latest_oneshot_grade(user.get('id')) or {}
            if int(_grade_row_version(row) or 0) != GRADER_VERSION:
                return False
        except Exception:
            return False
    raw = str(user.get('oneshot_graded_at') or '')[:10]
    today = today or date.today()
    if not raw:
        return True
    try:
        graded = date.fromisoformat(raw)
    except ValueError:
        return False
    return (today - graded).days < HOLD_RETRY_DAYS


def _gradeable(user, today=None):
    if not user or not user.get('is_active', 1):
        return False
    if _row_blocked(user):
        return False
    if user.get('reauth_required_at') or user.get('digests_stopped_at'):
        return False
    pause = user.get('pause_until')
    if pause:
        try:
            if isinstance(today, date):
                today_s = today.isoformat()
            else:
                today_s = today or _today_iso()
            if str(pause)[:10] >= str(today_s)[:10]:
                return False
        except Exception:
            pass
    return True


def local_digest_hour(user):
    """Local send hour from digest_time. Missing/junk counts as 7 (the default)."""
    raw = str((user or {}).get('digest_time') or '07:00')
    first = raw.split(',')[0].strip()
    try:
        hour = int(first.split(':')[0])
    except (TypeError, ValueError, IndexError):
        return 7
    if hour < 0 or hour > 23:
        return 7
    return hour


def parse_digest_hour(raw):
    """Admin `hour=` query. None if blank or not 0–23."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        hour = int(text)
    except (TypeError, ValueError):
        return None
    if hour < 0 or hour > 23:
        return None
    return hour


def plan_wave(db, limit=None, today=None, skip_recent=True, hour=None):
    """Active families not already on 2.0, not blocked, oldest first.

    Recently held/failed families stay on the waiting list but do not
    consume today's slot, so one stuck family cannot freeze the line.

    Pass hour=7 to only pick families whose local letter time is 7am.
    A pass still has to keep every still-true named-kid item before
    they move. Overnight auto-waves stay unfiltered; this is the
    paid-morning cohort, on purpose, not everyone at once.
    """
    limit = int(limit or wave_size())
    today = today or date.today()
    want_hour = parse_digest_hour(hour) if hour is not None else None
    users = []
    try:
        users = db.get_active_users() or []
    except Exception:
        users = []
    planned = []
    for user in sorted(users, key=lambda u: (
            u.get('created_at') or '', u.get('email') or '')):
        email = oneshot_digest._norm_email(user.get('email'))
        if not email or not _gradeable(user, today=today):
            continue
        if cutover_live_for(email, user=user, db=db):
            continue
        if not _has_sent_digest(db, user):
            continue
        if skip_recent and _recently_failed_grade(user, today=today, db=db):
            continue
        digest_hour = local_digest_hour(user)
        if want_hour is not None and digest_hour != want_hour:
            continue
        planned.append({
            'email': email,
            'user_id': user.get('id'),
            'name': (user.get('display_name') or '').strip()
                    or email.split('@')[0],
            'grade': (user.get('oneshot_grade') or '').strip() or None,
            'graded_at': user.get('oneshot_graded_at'),
            'digest_hour': digest_hour,
            'digest_time': (user.get('digest_time') or '07:00'),
        })
        if len(planned) >= limit:
            break
    return planned


def plan_recovery_wave(db, limit=None, today=None, sticky_out=None):
    """Families who failed because 2.0 missed a real kid item.

    The daily wave skips them for 2 days so they cannot eat the next
    group's slot. This queue re-checks them the same day, once the
    letter actually keeps those saved items.

    A family whose last two grades under THIS grader fail on the
    identical missed titles is sticky: re-rolling the same dice cannot
    fix them. They are left out of the queue and appended to
    `sticky_out` (when given) so the founder letter can ask for a call.
    """
    limit = int(limit or MAX_DAILY_QUOTA)
    today = today or date.today()
    users = []
    try:
        users = db.get_active_users() or []
    except Exception:
        users = []
    planned = []
    for user in sorted(users, key=lambda u: (
            u.get('oneshot_graded_at') or '', u.get('email') or '')):
        email = oneshot_digest._norm_email(user.get('email'))
        if not email or not _gradeable(user, today=today):
            continue
        if cutover_live_for(email, user=user, db=db):
            continue
        if not _has_sent_digest(db, user):
            continue
        if (user.get('oneshot_grade') or '').strip().lower() != 'fail':
            continue
        missed = []
        missed_titles = []
        if db is not None and hasattr(db, 'get_latest_oneshot_grade'):
            try:
                row = db.get_latest_oneshot_grade(user.get('id')) or {}
                detail = json.loads(row.get('detail') or '{}')
                missed = list(detail.get('missed') or [])
                missed_titles = [
                    (m.get('title') or '').strip() for m in missed
                    if isinstance(m, dict) and (m.get('title') or '').strip()]
            except Exception:
                missed = []
        if not missed:
            continue
        if _sticky_missed(db, user):
            if sticky_out is not None:
                sticky_out.append({
                    'email': email,
                    'name': (user.get('display_name') or '').strip()
                            or email.split('@')[0],
                    'missed': missed_titles,
                })
            continue
        planned.append({
            'email': email,
            'user_id': user.get('id'),
            'name': (user.get('display_name') or '').strip()
                    or email.split('@')[0],
            'grade': 'fail',
            'graded_at': user.get('oneshot_graded_at'),
        })
        if len(planned) >= limit:
            break
    return planned


def _merge_wave_summaries(first, second):
    """One founder letter for the daily group plus the same-day retry."""
    if not second or not int(second.get('n') or 0):
        return first
    if not first or not int(first.get('n') or 0):
        return second
    out = dict(first)
    for key in (
            'n', 'passed', 'held', 'failed', 'promoted', 'oneshot_better',
            'tied', 'pipeline_better', 'pipeline_significantly_better',
            'inconclusive'):
        out[key] = int(first.get(key) or 0) + int(second.get(key) or 0)
    out['results'] = list(first.get('results') or []) + list(
        second.get('results') or [])
    return out


def pipeline_window_parsed(db, user_id, as_of=None, days=14):
    """Visible stored rows for the grader — not dismissed, not hidden.

    A read error is stamped `_unavailable` so the grader will NOT treat
    an empty result as a clean pass.
    """
    as_of = as_of or _today_iso()
    events, actions = [], []
    unavailable = []
    try:
        events = list(db.get_week_ahead_events(user_id, as_of=as_of) or [])
    except Exception as e:
        unavailable.append('events: %s' % e)
        print(f'[cutover] week-ahead read failed: {e}')
    try:
        actions = list(db.get_open_action_items(user_id, as_of=as_of) or [])
    except Exception as e:
        unavailable.append('actions: %s' % e)
        print(f'[cutover] open-actions read failed: {e}')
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
    out = {
        'events': out_events,
        'action_items': out_actions,
        '_window_days': days,
        '_as_of': as_of,
    }
    if unavailable:
        out['_unavailable'] = '; '.join(unavailable)
    return out


def repair_cutover_misses(oneshot_result, pipeline_parsed, missed,
                          children=None, as_of=None, flags=None):
    """If 2.0 dropped a still-true saved kid line, copy it back in.

    One pass. Does not invent. Does not touch a crashed letter.
    A Family pill only copies when the headline names a roster kid
    as a person — "grace period" is not Grace.
    """
    parsed = oneshot_result or {}
    if parsed.get('error') or not missed:
        return parsed, []
    if flags is None:
        flags = list(parsed.get('_check_flags') or [])
    events = list(parsed.get('events') or [])
    coming = list(parsed.get('coming_up') or [])
    actions = list(parsed.get('action_items') or [])
    conserved = list(parsed.get('_conserved') or [])
    if repair_visible_coverage_enabled():
        existing_e = oneshot_digest._visible_titles(
            events + coming, 'event', flags)
        existing_e_kids = oneshot_digest._visible_kids(
            events + coming, 'event', flags)
        existing_a = oneshot_digest._visible_titles(
            actions, 'action', flags)
        existing_a_kids = oneshot_digest._visible_kids(
            actions, 'action', flags)
    else:
        existing_e = [
            oneshot_digest._item_title(row, 'event')
            for row in events + coming]
        existing_e_kids = [
            _item_child(row) for row in events + coming]
        existing_a = [
            oneshot_digest._item_title(row, 'action') for row in actions]
        existing_a_kids = [_item_child(row) for row in actions]
    pipe_events = list((pipeline_parsed or {}).get('events') or [])
    pipe_actions = list((pipeline_parsed or {}).get('action_items') or [])
    added = []

    used_ids = set()

    def _find(rows, title, want_child=''):
        want = (want_child or '').strip().lower()
        fallback = None
        for row in rows:
            if id(row) in used_ids:
                continue
            if not oneshot_digest._titles_match(_item_title(row), title):
                continue
            kid = _item_child(row).strip().lower()
            if want and kid == want:
                return row
            if fallback is None:
                fallback = row
        return fallback

    def _family_pill_without_named_kid(row):
        kid = _item_child(row).lower()
        if kid and kid not in GENERIC_LABELS:
            return False
        return not oneshot_digest._title_names_roster_kid(
            _item_title(row), children)

    for miss in missed:
        title = (miss.get('title') or '').strip()
        if not title or _is_skippable_title(
                title, children=children, as_of=as_of):
            continue
        kind = (miss.get('kind') or 'event').strip().lower()
        if kind == 'action':
            miss_child = miss.get('child') or ''
            if oneshot_digest._store_already_covers(
                    title, existing_a, children=children,
                    stored_child=miss_child,
                    existing_children=existing_a_kids):
                continue
            row = _find(pipe_actions, title, miss_child)
            if row is None:
                continue
            if _family_pill_without_named_kid(row):
                continue
            shown = _item_title(row)
            kid = _item_child(row) or miss_child or ''
            actions.append({
                'task': shown,
                'deadline': _item_date(row) or None,
                'child': kid,
                '_conserved': True,
                '_store_title': shown,
            })
            existing_a.append(shown)
            existing_a_kids.append(kid)
            conserved.append({'kind': 'action', 'title': shown})
            added.append(shown)
            used_ids.add(id(row))
            continue
        miss_child = miss.get('child') or ''
        if oneshot_digest._store_already_covers(
                title, existing_e, children=children,
                stored_child=miss_child,
                existing_children=existing_e_kids):
            continue
        row = _find(pipe_events, title, miss_child)
        if row is None:
            continue
        if _family_pill_without_named_kid(row):
            continue
        shown = _item_title(row)
        coming.append({
            'title': shown,
            'date': _item_date(row) or None,
            'start_time': _item_date(row) or None,
            'child': _item_child(row) or '',
            'child_name': _item_child(row) or '',
            '_from_store': True,
            '_store_title': shown,
        })
        existing_e.append(shown)
        existing_e_kids.append(_item_child(row) or miss_child or '')
        conserved.append({'kind': 'event', 'title': shown})
        added.append(shown)
        used_ids.add(id(row))
    if not added:
        return parsed, []
    capped = oneshot_digest._cap_action_items({'action_items': actions})
    parsed = dict(parsed)
    parsed['events'] = events
    parsed['coming_up'] = coming
    parsed['action_items'] = capped.get('action_items') or actions
    parsed['_conserved'] = conserved
    parsed['_repaired'] = added
    return parsed, added


def _pipeline_from_open_store(open_events, open_actions):
    """Shape the live store the same way the grader reads 1.0."""
    events = []
    for ev in open_events or []:
        title = (ev.get('title') or '').strip()
        if not title:
            continue
        events.append({
            'title': title,
            'date': (ev.get('start_time') or ev.get('date') or '')[:10] or None,
            'child': ev.get('child_name') or ev.get('child') or '',
        })
    actions = []
    for act in open_actions or []:
        task = (act.get('task') or '').strip()
        if not task:
            continue
        actions.append({
            'task': task,
            'deadline': (act.get('deadline') or '')[:10] or None,
            'child': act.get('child_name') or act.get('child') or '',
        })
    return {'events': events, 'action_items': actions}


def copy_back_store_misses(parsed, open_events=None, open_actions=None,
                           children=None, as_of=None, flags=None):
    """Copy a still-true saved kid line into the letter we send.

    The overnight check used to patch a preview, then throw that
    preview away. Next morning's real letter missed the same line.
    This is that copy, on the live path. Does not invent. HOLD
    stays HOLD. Crashed letters stay crashed.
    """
    parsed = parsed or {}
    if parsed.get('error'):
        return parsed
    pipe = _pipeline_from_open_store(open_events, open_actions)
    if not pipe['events'] and not pipe['action_items']:
        return parsed
    if flags is not None and parsed.get('_check_flags') is None:
        parsed = dict(parsed)
        parsed['_check_flags'] = flags
    grade = score_cutover(
        pipe, parsed, children=children, flags=flags, as_of=as_of)
    missed = grade.get('missed') or []
    if not missed:
        return parsed
    repaired, added = repair_cutover_misses(
        parsed, pipe, missed, children=children, as_of=as_of, flags=flags)
    if not added:
        return parsed
    print('[oneshot] copied %d saved kid item%s back into the letter' % (
        len(added), '' if len(added) == 1 else 's'))
    return repaired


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
    if (grade.get('verdict') == 'fail'
            and grade.get('missed')
            and not (oneshot_result or {}).get('error')):
        oneshot_result, added = repair_cutover_misses(
            oneshot_result, pipeline_parsed, grade['missed'],
            children=children, as_of=as_of,
            flags=(oneshot_result or {}).get('_check_flags'))
        if added:
            grade = score_cutover(
                pipeline_parsed, oneshot_result, children=children,
                flags=(oneshot_result or {}).get('_check_flags'),
                as_of=as_of)
            grade['repaired'] = added
            if grade.get('verdict') == 'pass':
                reasons = list(grade.get('reasons') or [])
                reasons.append(
                    'I copied %d saved kid item%s back in, then it kept them.'
                    % (len(added), '' if len(added) == 1 else 's'))
                grade['reasons'] = reasons
            print('[cutover] repaired %s n=%d verdict=%s' % (
                email, len(added), grade.get('verdict')))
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
        return {'ok': False, 'email': email, 'error': 'blocked'}
    db.set_oneshot_live(uid)
    print(f'[cutover] promoted {email} reason={reason}')
    if spawn_scan:
        try:
            oneshot_digest.spawn_cutover_deep_scan(
                uid, email, persist=True)
        except Exception as e:
            print(f'[cutover] deep-scan spawn failed for {email}: {e}')
    return {'ok': True, 'email': email, 'reason': reason}


def block_user(db, user, reason=''):
    """Instant per-person undo. Beats allowlist and fleet. Falls back to
    a 1.0 letter by default; with BLOCK_MEANS_NO_SEND on, no letter sends
    at all until unblock_user is called — see block_means_no_send_enabled.
    Named block/unblock, not park/unpark: "park" already means something
    else in this codebase (a letter built early and held for its release
    time — first_letter_freeze.py / overnight_hold.py)."""
    uid = user['id']
    email = oneshot_digest._norm_email(user.get('email'))
    db.set_oneshot_blocked(uid, reason or 'blocked by founder')
    print(f'[cutover] blocked {email} reason={reason!r}')
    return {'ok': True, 'email': email, 'blocked': True}


def unblock_user(db, user):
    """Clears the block. Does not auto-promote."""
    uid = user['id']
    email = oneshot_digest._norm_email(user.get('email'))
    db.clear_oneshot_blocked(uid)
    print(f'[cutover] unblocked {email}')
    return {'ok': True, 'email': email, 'blocked': False}


def execute_wave(db, limit=None, promote_passes=True, grade_fn=None,
                 notify=False, spawn_scan=True, today=None, planned=None,
                 skip_recent=True, promote_reason='wave', hour=None):
    """Grade a cohort. Promote only PASSes unless promote_passes=False.

    Pass `planned` to grade a specific list (the miss-fail recovery
    queue) instead of the next never-tried families.
    Pass hour=7 to grade only the 7am local-time families.
    """
    planned = (list(planned) if planned is not None
               else plan_wave(db, limit=limit, today=today,
                              skip_recent=skip_recent, hour=hour))
    results = []
    grader = grade_fn or (lambda user: grade_user(db, user))
    seen_emails = set()
    for row in planned:
        # One grade per family per wave. Grace Ormond was promoted twice
        # in one merged report (2026-08-21) because the daily and
        # recovery queues overlapped; Julie failed twice the same way.
        addr = oneshot_digest._norm_email(row.get('email'))
        if addr in seen_emails:
            continue
        seen_emails.add(addr)
        user = db.get_user_by_email(row['email']) or {}
        if user.get('id') and cutover_live_for(
                row['email'], user=user, db=db):
            # Already on 2.0 (promoted earlier this run, or by hand).
            # A second grade would double-promote and double-count.
            continue
        if not user.get('id'):
            user = dict(row)
            user['id'] = row.get('user_id') or row.get('id')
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
                'winner': '1.0_significantly_better',
                'pipeline_significantly_better': True,
            }
        promoted = False
        winner = grade.get('winner') or ''
        if (promote_passes and grade.get('verdict') == 'pass'
                and winner != '1.0_significantly_better'
                and hasattr(db, 'set_oneshot_live')):
            promote_user(db, user, reason=promote_reason, spawn_scan=spawn_scan)
            promoted = True
            if hasattr(db, 'mark_oneshot_grade_promoted'):
                try:
                    db.mark_oneshot_grade_promoted(user['id'])
                except Exception:
                    pass
        results.append({
            'email': row['email'],
            'name': row.get('name') or row['email'].split('@')[0],
            'verdict': grade.get('verdict'),
            'winner': winner,
            'reasons': grade.get('reasons') or [],
            'missed': grade.get('missed') or [],
            'repaired': grade.get('repaired') or [],
            'promoted': promoted,
            'error': grade.get('error'),
        })
    summary = {
        'n': len(results),
        'passed': sum(1 for r in results if r['verdict'] == 'pass'),
        'held': sum(1 for r in results if r['verdict'] == 'hold'),
        'failed': sum(1 for r in results if r['verdict'] == 'fail'),
        'promoted': sum(1 for r in results if r['promoted']),
        'oneshot_better': sum(1 for r in results if r.get('winner') == '2.0_better'),
        'tied': sum(1 for r in results if r.get('winner') == 'tie'),
        'pipeline_better': sum(1 for r in results if r.get('winner') == '1.0_better'),
        'pipeline_significantly_better': sum(
            1 for r in results
            if r.get('winner') == '1.0_significantly_better'),
        'inconclusive': sum(
            1 for r in results if r.get('winner') == 'inconclusive'),
        'results': results,
    }
    _WAVE_STATUS['last'] = {
        'at': _now_iso(),
        'promoted': summary['promoted'],
        'held': summary['held'],
        'failed': summary['failed'],
        'winner': _day_winner_label(summary),
    }
    if notify:
        _notify_wave(summary, db=db)
    return summary


def spawn_wave(db, limit=None, promote_passes=True, planned=None,
               promote_reason='wave', hour=None):
    """Background so the admin click does not hold the one web worker."""
    if not _WAVE_LOCK.acquire(blocking=False):
        return {'ok': False, 'error': 'a wave is already running'}
    _WAVE_STATUS['running'] = True

    def _run():
        try:
            execute_wave(
                db, limit=limit, promote_passes=promote_passes, notify=True,
                planned=planned, promote_reason=promote_reason, hour=hour)
        except Exception as e:
            print(f'[cutover] wave thread failed: {e}')
            _WAVE_STATUS['last'] = {'at': _now_iso(), 'error': str(e)}
        finally:
            _WAVE_STATUS['running'] = False
            _WAVE_LOCK.release()

    threading.Thread(
        target=_run, name='oneshot-cutover-wave', daemon=True).start()
    return {
        'ok': True, 'running': True,
        'limit': int(limit or (len(planned) if planned is not None
                               else wave_size())),
    }


def wave_status():
    return dict(_WAVE_STATUS)


def days_until_deadline(today=None):
    today = today or date.today()
    return max(0, (FLEET_DEADLINE - today).days)


def pending_count(db, hour=None):
    """Everyone still waiting, including recently held/failed.

    Pass hour=7 for the 7am local-time cohort only.
    """
    return len(plan_wave(db, limit=10000, skip_recent=False, hour=hour))


def daily_quota(db, today=None, n=None):
    """How many families to grade today so we finish by 2 September.

    At least 1 if anyone is waiting. Cap so one web worker does not melt.
    After the deadline, keep grinding at the cap until the list is empty
    or a quality halt fires. Pass `n=` when the caller already counted
    so we do not walk every active user twice.
    """
    if n is None:
        n = pending_count(db)
    if n == 0:
        return 0
    left = days_until_deadline(today)
    if left <= 0:
        return min(n, MAX_DAILY_QUOTA)
    return max(1, min(int(math.ceil(n / float(left))), MAX_DAILY_QUOTA))


def cutover_halted(db):
    if db is None or not hasattr(db, 'get_oneshot_cutover_state'):
        return False
    try:
        state = db.get_oneshot_cutover_state() or {}
    except Exception:
        return False
    if not state.get('halted_at'):
        return False
    reason = (state.get('halt_reason') or '')
    if ('grader_v%d' % GRADER_VERSION) not in reason:
        try:
            if hasattr(db, 'clear_oneshot_cutover_halt'):
                db.clear_oneshot_cutover_halt()
                print('[cutover] cleared stale halt from an older grader')
        except Exception as e:
            print(f'[cutover] stale-halt clear failed: {e}')
        return False
    return True


def halt_reason(db):
    if db is None or not hasattr(db, 'get_oneshot_cutover_state'):
        return ''
    try:
        state = db.get_oneshot_cutover_state() or {}
    except Exception:
        return ''
    return (state.get('halt_reason') or '').strip()


def _row_is_engine_broken(row):
    """True when 2.0 itself failed, not when it dropped 1.0 leftover to-dos."""
    if row.get('error'):
        return True
    reasons = ' '.join(row.get('reasons') or []).lower()
    return (
        'did not finish' in reasons
        or 'empty briefing' in reasons
        or 'whole briefing looked wrong' in reasons
        or 'grader crashed' in reasons
    )


def should_halt_wave(summary):
    """Stop auto-move when 2.0 is broken on real mail today.

    Per-family leftover-todo misses stay on 1.0. They do not freeze
    everyone else.
    """
    n = int(summary.get('n') or 0)
    if n < HALT_MIN_N:
        return False, ''
    results = summary.get('results') or []
    broken = sum(1 for r in results if _row_is_engine_broken(r))
    if broken / float(n) >= HALT_FAIL_RATE:
        return True, (
            'grader_v%d: Too many families had a broken 2.0 letter today '
            '(%d of %d). I stopped moving people so we can look.'
            % (GRADER_VERSION, broken, n))
    return False, ''


def process_cutover_waves(db=None, today=None, notify=True, spawn_scan=True,
                          grade_fn=None):
    """Daily scheduler entry. Runs on its own once the engine is on.

    Kill with ONESHOT_CUTOVER_WAVES_ENABLED=0. Always emails when it
    actually runs (including a 0-move day and a halt day).
    """
    if not oneshot_digest.oneshot_digest_enabled():
        return {'skipped': 'engine_off'}
    if not oneshot_cutover_waves_enabled():
        return {'skipped': 'waves_off'}
    if db is None:
        from database import Database
        db = Database()
    today = today or date.today()
    remaining_before = pending_count(db)
    quota = daily_quota(db, today=today, n=remaining_before)
    halted = cutover_halted(db)
    summary = {
        'n': 0, 'passed': 0, 'held': 0, 'failed': 0, 'promoted': 0,
        'oneshot_better': 0, 'tied': 0, 'pipeline_better': 0,
        'pipeline_significantly_better': 0, 'inconclusive': 0, 'results': [],
    }
    if halted:
        summary['skipped'] = 'halted'
        summary['halt_reason'] = halt_reason(db)
    elif quota <= 0:
        summary['skipped'] = 'caught_up'
    else:
        try:
            # Plan both queues before either runs. Recovery used to
            # snapshot before the daily wave, then re-grade the same
            # family after they had already moved (Grace twice in one
            # letter, Julie failed twice, 2026-08-21). Filter recovery
            # against the daily list so the overlap cannot fire; the
            # live re-check inside execute_wave is the backstop.
            daily_planned = plan_wave(db, limit=quota, today=today)
            sticky_out = []
            recovery_planned = plan_recovery_wave(
                db, limit=MAX_DAILY_QUOTA, today=today,
                sticky_out=sticky_out)
            daily_emails = {
                oneshot_digest._norm_email(p.get('email'))
                for p in daily_planned}
            recovery_planned = [
                p for p in recovery_planned
                if oneshot_digest._norm_email(p.get('email'))
                not in daily_emails]
            summary = execute_wave(
                db, planned=daily_planned, promote_passes=True,
                grade_fn=grade_fn, notify=False, spawn_scan=spawn_scan,
                today=today)
            recovery = execute_wave(
                db, planned=recovery_planned,
                promote_passes=True, grade_fn=grade_fn,
                notify=False, spawn_scan=spawn_scan, today=today,
                promote_reason='recovery')
            if int(recovery.get('n') or 0):
                print('[cutover] recovery wave n=%s promoted=%s' % (
                    recovery.get('n'), recovery.get('promoted')))
            summary = _merge_wave_summaries(summary, recovery)
            summary['sticky_misses'] = sticky_out
            halt, why = should_halt_wave(summary)
            if halt and hasattr(db, 'set_oneshot_cutover_halt'):
                persisted = False
                try:
                    persisted = bool(db.set_oneshot_cutover_halt(why))
                except Exception as e:
                    print(f'[cutover] halt persist failed: {e}')
                if persisted:
                    halted = True
                    summary['halted'] = True
                    summary['halt_reason'] = why
                else:
                    summary['halt_persist_failed'] = True
                    print('[cutover] halt did not persist; tomorrow will still run')
        except Exception as e:
            print(f'[cutover] wave crashed: {e}')
            summary = {
                'n': 0, 'passed': 0, 'held': 0, 'failed': 0, 'promoted': 0,
                'oneshot_better': 0, 'tied': 0, 'pipeline_better': 0,
                'pipeline_significantly_better': 0, 'inconclusive': 0,
                'results': [],
                'skipped': 'crashed',
                'error': '%s: %s' % (type(e).__name__, e),
            }
    remaining = pending_count(db)
    summary['quota'] = quota
    summary['remaining'] = remaining
    summary['remaining_before'] = remaining_before
    summary['days_left'] = days_until_deadline(today)
    summary['halted'] = halted
    if hasattr(db, 'stamp_oneshot_cutover_wave'):
        try:
            db.stamp_oneshot_cutover_wave()
        except Exception:
            pass
    if notify and summary.get('skipped') != 'caught_up':
        _notify_wave(summary, db=db, today=today)
    return summary


def _day_winner_label(summary):
    ob = int(summary.get('oneshot_better') or 0)
    tie = int(summary.get('tied') or 0)
    sig = int(summary.get('pipeline_significantly_better') or 0)
    better = int(summary.get('pipeline_better') or 0)
    if sig and sig >= ob + tie:
        return '1.0 was clearly better today'
    if ob > sig + better:
        return '2.0 was better today'
    if ob + tie >= better + sig:
        return '2.0 was at least as good today'
    return 'mixed — 1.0 won some checks'


def _plain_why(row):
    reasons = row.get('reasons') or []
    missed = row.get('missed') or []
    if row.get('promoted'):
        if reasons:
            return reasons[-1]
        return 'The new briefing kept every kid item.'
    if missed:
        titles = ', '.join(
            '"%s"' % (m.get('title') or '') for m in missed[:3]
            if (m.get('title') or ''))
        return 'The new briefing missed %s. They stay on the old one.' % (
            titles or 'a real kid item')
    if reasons:
        return reasons[0]
    return 'They stay on the old briefing for now.'


def compose_daily_report(summary, today=None, remaining=None, days_left=None,
                         halted=None, halt_reason_text=None):
    """Plain-language founder letter. Pure. No I/O."""
    today = today or date.today()
    date_label = today.strftime('%A %B ') + str(today.day)
    remaining = remaining if remaining is not None else int(
        summary.get('remaining') or 0)
    days_left = days_left if days_left is not None else int(
        summary.get('days_left') if summary.get('days_left') is not None
        else days_until_deadline(today))
    halted = bool(halted if halted is not None else summary.get('halted'))
    halt_reason_text = halt_reason_text if halt_reason_text is not None else (
        summary.get('halt_reason') or '')
    moved = int(summary.get('promoted') or 0)
    n = int(summary.get('n') or 0)
    quota = int(summary.get('quota') or 0)

    if halted and summary.get('skipped') == 'halted':
        subject = 'Digest 2.0 today: I stopped. %d families still waiting' % remaining
    elif summary.get('skipped') == 'caught_up':
        subject = 'Digest 2.0 today: everyone who can move, has'
    elif summary.get('skipped') == 'crashed':
        subject = 'Digest 2.0 today: the overnight check crashed'
    elif moved:
        subject = 'Digest 2.0 today: %d %s moved, %d to go' % (
            moved, 'family' if moved == 1 else 'families', remaining)
    else:
        subject = 'Digest 2.0 today: nobody moved, %d to go' % remaining

    lines = [
        'Digest 2.0 today — %s' % date_label,
        '',
    ]
    if summary.get('skipped') == 'crashed':
        lines.extend([
            'The overnight check crashed before it finished. Nobody moved.',
            (summary.get('error') or 'unknown error'),
            '',
        ])
    results = summary.get('results') or []
    moved_rows = [r for r in results if r.get('promoted')]
    stayed = [r for r in results if not r.get('promoted')]

    if moved_rows:
        lines.append('Moved onto the new briefing (%d)' % len(moved_rows))
        for row in moved_rows:
            name = row.get('name') or row.get('email') or 'a family'
            email = row.get('email') or ''
            lines.append('- %s (%s) — %s' % (name, email, _plain_why(row)))
        lines.append('')
    else:
        lines.append('Nobody moved onto the new briefing today.')
        lines.append('')

    if stayed:
        lines.append('Stayed on the old briefing for now (%d)' % len(stayed))
        for row in stayed:
            name = row.get('name') or row.get('email') or 'a family'
            lines.append('- %s — %s' % (name, _plain_why(row)))
        lines.append('')

    sticky = list(summary.get('sticky_misses') or [])
    if sticky:
        if len(sticky) > 5:
            lines.append(
                'Same miss twice — %d families stuck on the same kind of '
                'miss. That is a rule problem, not %d separate calls.'
                % (len(sticky), len(sticky)))
        else:
            lines.append('Same miss twice — needs your call')
        for row in sticky[:5]:
            name = row.get('name') or row.get('email') or 'a family'
            titles = ', '.join(
                '"%s"' % t for t in (row.get('missed') or [])[:2] if t)
            lines.append('- %s — %s' % (name, titles or 'the same item'))
        if len(sticky) > 5:
            lines.append('- and %d more' % (len(sticky) - 5))
        lines.append('')

    ob = int(summary.get('oneshot_better') or 0)
    tie = int(summary.get('tied') or 0)
    pb = int(summary.get('pipeline_better') or 0)
    sig = int(summary.get('pipeline_significantly_better') or 0)
    inc = int(summary.get('inconclusive') or 0)
    score_line = (
        'On real mail today: 2.0 won %d, tied %d, the old briefing was '
        'a bit better %d, the old briefing was clearly better %d.'
        % (ob, tie, pb, sig)
    )
    if inc:
        score_line += (
            ' I could not compare %d (missing data, not a win for either).'
            % inc)
    lines.extend([
        'Is 2.0 actually better than 1.0?',
        'The new briefing is one look at the inbox. The old one is a pile '
        'of filters stacked over years. That is cleaner code.',
        score_line,
        'Hides 2.0 itself wrote are not a win over 1.0. Same kid items '
        'is a tie. I only move a family when 2.0 is at least as good.',
        '',
        'Pace: %d families still on the old briefing. %s until September 2. '
        'Today\'s target was %d. I checked %d.'
        % (remaining,
           ('%d day%s' % (days_left, '' if days_left == 1 else 's'))
           if days_left else 'the two-week date has passed',
           quota, n),
    ])
    if halted:
        lines.extend([
            '',
            'I stopped. Nobody else moves until you say go.',
        ])
        if halt_reason_text:
            lines.append(halt_reason_text)
        lines.append(
            'Board: https://dailynest.io/admin/oneshot-cutover '
            '(add &unhalt=1&execute=1 when you want me to start again)')
    else:
        lines.extend([
            '',
            'I did not stop the daily move.',
            'Board: https://dailynest.io/admin/oneshot-cutover',
        ])
    return subject, '\n'.join(lines)


def _notify_wave(summary, db=None, today=None):
    import founder_notify
    remaining = summary.get('remaining')
    if remaining is None and db is not None:
        try:
            remaining = pending_count(db)
        except Exception:
            remaining = 0
    subject, body = compose_daily_report(
        summary, today=today, remaining=remaining,
        days_left=summary.get('days_left'),
        halted=summary.get('halted'),
        halt_reason_text=summary.get('halt_reason'))
    if not founder_notify.cutover_wave_needs_email(summary):
        founder_notify.note_quiet('cutover_progress', subject)
        print('[cutover] quiet skipped=%s halted=%s promoted=%s remaining=%s'
              % (summary.get('skipped'), summary.get('halted'),
                 summary.get('promoted'), remaining))
        return
    body = founder_notify.with_why(body, founder_notify.cutover_why(summary))
    try:
        from notifications import send_alert_email
        send_alert_email(subject, body)
    except Exception as e:
        print(f'[cutover] wave notify failed: {e}')


def should_dual_trial_new_user(user, db=None):
    """First digest for a never-sent family: run both engines."""
    if not oneshot_digest.oneshot_digest_enabled():
        return False
    if not oneshot_new_signups_enabled():
        return False
    if not user:
        return False
    if _row_blocked(user) or _row_promoted(user):
        return False
    email = oneshot_digest._norm_email(user.get('email'))
    if email in oneshot_digest._narrow_allowlist(
            oneshot_digest.LIVE_ALLOWLIST, 'ONESHOT_DIGEST_ACCOUNTS'):
        return False
    if _has_sent_digest(db, user):
        return False
    return True


def decide_new_user_engine(grade):
    """New families start on 2.0 unless 1.0 is clearly better."""
    winner = (grade or {}).get('winner') or ''
    return winner != '1.0_significantly_better'


def _parse_pipeline_for_trial(user, emails, children, db):
    from claude_parser import ClaudeParser
    if not emails:
        return {
            'events': [], 'action_items': [], 'schedule_changes': [],
            'items_to_bring': [], 'summary': '',
        }
    prefs = {}
    try:
        if db is not None and hasattr(db, 'get_user_priorities'):
            prefs = db.get_user_priorities(user.get('id')) or {}
    except Exception:
        prefs = {}
    parser = ClaudeParser(
        user_name=((user.get('display_name') or '').split() or [None])[0],
        known_children=children or [],
        user_id=user.get('id'),
        db=db,
        timezone=user.get('timezone'),
        user_email=user.get('email'),
        priorities=prefs.get('priorities'),
        watch_keywords=prefs.get('watch_keywords'),
        skip_topics=prefs.get('skip_topics'),
    )
    return parser.parse_emails(emails)


def run_new_user_dual_trial(db, user, emails=None, children=None,
                            oneshot_result=None, pipeline_parsed=None,
                            persist_grade=True, notify=True, spawn_scan=True,
                            client=None, as_of=None):
    """Render 1.0 and 2.0 on the same first-digest mail, then pick.

    Inject oneshot_result / pipeline_parsed to stay offline in tests.
    """
    as_of = as_of or _today_iso()
    uid = user['id']
    email = oneshot_digest._norm_email(user.get('email'))
    children = list(children or [])
    if not children:
        try:
            children = list(db.get_user_children(uid) or [])
        except Exception:
            children = []
    pipeline_emails = list(emails or [])
    emails = pipeline_emails
    if oneshot_result is None:
        use_may1 = oneshot_digest.first_letter_may1_enabled()
        oneshot_result = oneshot_digest.run_oneshot_digest(
            db, uid, days=2, client=client,
            emails=None if use_may1 else pipeline_emails,
            persist=False, check=True, as_of=as_of,
            may1_first=use_may1)
    if pipeline_parsed is None:
        try:
            pipeline_parsed = _parse_pipeline_for_trial(
                user, emails, children, db)
        except Exception as e:
            pipeline_parsed = {
                'events': [], 'action_items': [],
                'error': '%s: %s' % (type(e).__name__, e),
            }
            print(f'[cutover] new-user 1.0 parse failed for {email}: {e}')
    grade = score_cutover(
        pipeline_parsed, oneshot_result, children=children,
        flags=(oneshot_result or {}).get('_check_flags'), as_of=as_of)
    grade['email'] = email
    grade['user_id'] = uid
    grade['source'] = 'new_user_dual'
    if persist_grade and hasattr(db, 'record_oneshot_grade'):
        try:
            db.record_oneshot_grade(uid, email, grade['verdict'], grade)
        except Exception as e:
            print(f'[cutover] new-user grade persist failed for {email}: {e}')
    use_oneshot = decide_new_user_engine(grade)
    promoted = False
    if use_oneshot:
        try:
            promote_user(db, user, reason='new_user_dual',
                         spawn_scan=spawn_scan)
            promoted = True
            if hasattr(db, 'mark_oneshot_grade_promoted'):
                db.mark_oneshot_grade_promoted(uid)
        except Exception as e:
            print(f'[cutover] new-user promote failed for {email}: {e}')
            use_oneshot = False
    decision = {
        'use_oneshot': use_oneshot,
        'promoted': promoted,
        'grade': grade,
        'pipeline_parsed': pipeline_parsed,
        'oneshot_result': oneshot_result,
        'email': email,
    }
    if notify:
        _notify_new_user(decision, user)
    return decision


def compose_new_user_note(decision, user=None):
    name = ((user or {}).get('display_name') or '').strip()
    email = decision.get('email') or (user or {}).get('email') or ''
    who = name or (email.split('@')[0] if email else 'A new family')
    grade = decision.get('grade') or {}
    winner = grade.get('winner') or 'tie'
    reasons = grade.get('reasons') or []
    why = reasons[-1] if reasons else ''
    if decision.get('use_oneshot'):
        subject = 'Digest 2.0: %s starts on the new briefing' % who
        if winner == '2.0_better':
            how = 'better'
        elif winner == 'inconclusive':
            how = 'the one I could finish'
        elif winner == '1.0_better':
            how = 'good enough (a kid name looked off — I kept the row)'
        else:
            how = 'at least as good'
        body = (
            '%s just signed up (%s).\n\n'
            'I wrote both briefings in the background. 2.0 was %s, so '
            'their first letter is the new briefing.\n\n%s\n'
            % (who, email, how, why)
        )
    else:
        subject = 'Digest 2.0: %s stays on the old briefing for now' % who
        missed = grade.get('missed') or []
        miss_line = ''
        if missed:
            miss_line = ' Missing: %s.' % ', '.join(
                '"%s"' % (m.get('title') or '') for m in missed[:3])
        body = (
            '%s just signed up (%s).\n\n'
            'I wrote both briefings in the background. The old one was '
            'clearly better, so their first letter is the old briefing.%s\n\n%s\n'
            % (who, email, miss_line, why)
        )
    return subject, body


def _notify_new_user(decision, user):
    subject, _body = compose_new_user_note(decision, user)
    from founder_notify import note_quiet
    note_quiet('oneshot_new_user', subject)
    print('[cutover] quiet new-user %s' % (subject,))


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
        blocked = _row_blocked(user)
        if blocked:
            status = 'blocked'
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
            'blocked': blocked,
            'grade': user.get('oneshot_grade'),
            'graded_at': user.get('oneshot_graded_at'),
            'blocked_reason': user.get('oneshot_blocked_reason'),
            'digest_time': user.get('digest_time'),
            'timezone': user.get('timezone'),
        })
    rows.sort(key=lambda r: (
        {'fail': 0, 'hold': 1, 'ready': 2, 'pending': 3,
         'blocked': 4, 'live_promoted': 5, 'live_allowlist': 6,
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
        'blocked': 0,
    }
    for row in rows:
        if row['live']:
            counts['live'] += 1
        elif row['status'] in counts:
            counts[row['status']] += 1
    return counts
