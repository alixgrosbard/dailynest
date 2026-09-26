"""Keep source-backed saved items visible in Digest 2.0.

This is the small customer-safety part that survived the retired 1.0 to 2.0
cutover.  It compares the current 2.0 letter with still-open items already in
the database and copies back a real kid item when the writer omitted it.

The module has no fleet migration, promotion, rollback, grading persistence,
or notification behavior.
"""

from __future__ import annotations

import os
from datetime import datetime

import oneshot_digest


HIDE_HOLD_THRESHOLD = 4
GRADER_VERSION = 5
GENERIC_LABELS = frozenset({
    '', 'family', 'unknown', 'both', 'all', 'none', 'n/a', 'na',
})


def repair_visible_coverage_enabled():
    """Preserve the current visible-row repair behavior at deployment."""
    return oneshot_digest._truthy(
        os.environ.get('CUTOVER_REPAIR_VISIBLE_COVERAGE'))


def grader_hidden_not_covered_enabled():
    """Preserve the current hidden-row coverage behavior at deployment."""
    return (
        oneshot_digest._truthy(os.environ.get('GRADER_HIDDEN_NOT_COVERED'))
        and repair_visible_coverage_enabled()
    )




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
