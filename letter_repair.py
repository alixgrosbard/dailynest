"""Fix what the report card found, before the letter goes out.

Founder, 2026-08-26: "We need to build a way for it to fix items so they
don't persist into the next Digest. Better yet, it should be fixed before
the Digest goes out."

So the rehearsal no longer just reports. It writes the letter early,
grades it, and then repairs the STORED rows the findings point at — the
same rows the real send an hour later will read. The morning letter is
built from a fixed store instead of the same broken one.

Three rules, and they are the whole safety story:

1. **Nothing is ever deleted.** Every repair is a recoverable hide
   (`hidden_at` + `hidden_reason`), which puts the row in the letter's
   "Left out" footer with a one-tap Add. The existing dismiss-refusal
   and user-kept guards in `mark_event_hidden` / `mark_action_hidden`
   still apply, so a row a parent explicitly kept cannot be re-hidden.
2. **A survivor always remains.** A duplicate fold hides exactly one
   copy and only when the copy we are keeping is a real, identified row.
   If we cannot name the survivor, we do nothing and say so. Losing the
   last copy of a real kid item is the cardinal sin
   (`north-star-never-filter-plausible-kid-content`).
3. **We never guess a kid.** A wrong-kid finding blanks the label. Blank
   beats the wrong name; nothing here ever writes a different child.

Findings that are render-time, not store-time — a lying subject line, a
truncated title, a bullet echoing its title — are NOT repaired here.
Their fix is code, and pretending to fix them by hiding a row would
delete a real item to cover a formatting bug.

Flag: LETTER_REPAIR_ENABLED (default OFF). OFF, `plan_repairs` still
runs and the report says what it WOULD fix, so the founder sees the
proposed repairs for a while before anything moves.
SUNSET: retire once ON two clean weeks with no repaired row recovered
from a Left-out footer — a parent tapping "add it back" means the repair
was wrong, not that the flag should stay.
"""

from __future__ import annotations

import os

# Which findings can be fixed in the store, and how. Anything not named
# here is report-only on purpose.
FOLD_CHECKS = ('duplicate_rows', 'date_contradiction')
HIDE_CHECKS = ('adult_content',)
RELABEL_CHECKS = ('wrong_kid_pill',)

# Hide reasons. Existing vocabulary so these land in the same Left-out
# footer and the same audits as every other recoverable hide.
REASON_DUPLICATE = 'duplicate_fold'
REASON_ADULT = 'adult_errand'


def letter_repair_enabled() -> bool:
    v = (os.environ.get('LETTER_REPAIR_ENABLED') or '').strip().lower()
    return v in ('1', 'true', 'yes', 'on')


def _title_key(title):
    """Two titles that say the same significant words. Case, punctuation
    and a trailing date differ between the stored row and the rendered
    one; the words do not."""
    try:
        from letter_grader import _tokens
        return _tokens(title or '')
    except Exception:
        return frozenset()


def _stored_rows(db, user_id):
    """Every row the next letter can still read: open, not dismissed,
    not already hidden. Read-only, fail-open to nothing."""
    out = []
    for method, kind, keys in (
            ('get_week_ahead_events', 'event', ('title', 'event_title')),
            ('get_open_action_items', 'action', ('task', 'title'))):
        fn = getattr(db, method, None)
        if fn is None:
            continue
        try:
            rows = fn(user_id) or []
        except Exception:
            continue
        for row in rows:
            try:
                row = dict(row)
            except Exception:
                continue
            rid = row.get('id') or row.get('event_id') or row.get('item_id')
            title = next((row.get(k) for k in keys if row.get(k)), '')
            if rid and title:
                out.append((kind, str(rid), str(title)))
    return out


def resolve_refs(db, user_id, findings) -> int:
    """Give each finding the stored row it is really about.

    The rehearsal writes its practice letter with `persist=False`, and
    that render deliberately strips every Done/Dismiss/Edit id so a
    practice letter can never mutate a real account. The consequence
    nobody saw: the graded rows carry no identity, so every repair was
    skipped for want of an id and the report card said nothing at all —
    on every run since the fixer shipped (proved 2026-08-26 against the
    letters Resend actually sent: 19/19 rows carry an id, the same
    letter as rehearsed carries 0).

    So we look the row up by its words instead. Deliberately strict: the
    significant words must match exactly and exactly ONE stored row may
    match, across events and to-dos together. A title that matches two
    rows resolves to nothing, because hiding the wrong one hides a real
    event.
    """
    refs = []
    for f in findings or []:
        for slot in ('fold', 'keep', 'relabel'):
            ref = f.get(slot)
            if isinstance(ref, dict) and not ref.get('id') and ref.get('title'):
                refs.append(ref)
    if not refs:
        return 0
    try:
        stored = _stored_rows(db, user_id)
    except Exception:
        return 0

    by_words = {}
    for kind, rid, title in stored:
        key = _title_key(title)
        if not key:
            continue
        by_words.setdefault(key, []).append((kind, rid))

    filled = 0
    for ref in refs:
        hits = by_words.get(_title_key(ref.get('title')), [])
        if len(hits) != 1:
            continue
        ref['kind'], ref['id'] = hits[0]
        filled += 1
    return filled


# Why an actionable finding produced no repair, in words Alix would use.
_NO_ID = ('we could not work out which saved row this is, so there was '
          'nothing safe to move')
_NOT_SURE = ('not certain enough that it is the same thing, so it was '
             'left in the letter')
_IS_SURVIVOR = ('the copy it would move is the one we are keeping for '
                'another pair')
_ONE_ROW = ('both copies come from one saved row, so moving it would '
            'take the real one too')


def plan_repairs(findings) -> list:
    """Turn findings into concrete, safe repairs.

    Returns a list of dicts:
      {action: 'fold'|'hide'|'relabel', kind, id, reason, title, why}
    Findings we cannot act on safely are skipped; `plan_with_reasons`
    gives the caller the same plan plus a plain-English line per skip,
    so a run that fixes nothing can still say why.
    """
    return plan_with_reasons(findings)[0]


def plan_with_reasons(findings):
    """(plan, skipped). `skipped` is one {check, title, why} per
    actionable finding we refused, so silence is never the report."""
    plan = []
    skipped = []
    seen = set()
    # Never fold a row we are also keeping as somebody else's survivor.
    survivors = {
        (f['keep'].get('kind'), f['keep'].get('id'))
        for f in findings or []
        if f.get('check') in FOLD_CHECKS and f.get('keep')
    }

    def _skip(f, ref, why):
        skipped.append({
            'check': f.get('check', ''),
            'title': (ref or {}).get('title', '') or f.get('detail', '')[:60],
            'why': why,
        })

    for f in findings or []:
        check = f.get('check')
        if check in FOLD_CHECKS:
            fold = f.get('fold') or {}
            keep = f.get('keep') or {}
            # Rule 2: a fold needs a named survivor AND a named victim.
            if not (fold.get('id') and keep.get('id')):
                _skip(f, fold or keep, _NO_ID)
                continue
            # Rule 2 again, the case the first draft missed: when both
            # copies resolve to the SAME saved row, hiding it does not
            # leave a survivor, it deletes the event. Refuse.
            if (fold['kind'], fold['id']) == (keep['kind'], keep['id']):
                _skip(f, fold, _ONE_ROW)
                continue
            # Rule 4, added 2026-08-26 after the first real report card:
            # only a high-confidence twin folds itself. A loose match is
            # reported and left in the letter, because a wrong fold hides
            # a real event and a missed one is merely a duplicate.
            if check == 'duplicate_rows' and not f.get('confident'):
                _skip(f, fold, _NOT_SURE)
                continue
            key = ('fold', fold['kind'], fold['id'])
            if key in seen:
                continue
            if (fold['kind'], fold['id']) in survivors:
                _skip(f, fold, _IS_SURVIVOR)
                continue
            seen.add(key)
            plan.append({
                'action': 'fold',
                'kind': fold['kind'],
                'id': fold['id'],
                'title': fold.get('title', ''),
                'reason': REASON_DUPLICATE,
                'why': f"the same thing is listed twice; keeping "
                       f"'{keep.get('title', '')[:60]}'",
            })
        elif check in HIDE_CHECKS:
            tgt = f.get('fold') or {}
            if not tgt.get('id'):
                _skip(f, tgt, _NO_ID)
                continue
            key = ('hide', tgt['kind'], tgt['id'])
            if key in seen:
                continue
            seen.add(key)
            plan.append({
                'action': 'hide',
                'kind': tgt['kind'],
                'id': tgt['id'],
                'title': tgt.get('title', ''),
                'reason': REASON_ADULT,
                'why': 'a grown-up item, not kid mail',
            })
        elif check in RELABEL_CHECKS:
            tgt = f.get('relabel') or {}
            if not tgt.get('id'):
                _skip(f, tgt, _NO_ID)
                continue
            key = ('relabel', tgt['kind'], tgt['id'])
            if key in seen:
                continue
            seen.add(key)
            plan.append({
                'action': 'relabel',
                'kind': tgt['kind'],
                'id': tgt['id'],
                'title': tgt.get('title', ''),
                'reason': '',
                'why': 'tagged with the wrong kid; clearing the name '
                       'rather than guessing another',
            })
    return plan, skipped


def unfixable(findings) -> list:
    """Findings whose real fix is code, not the store. Reported, never
    'repaired' — hiding a row to cover a formatting bug would delete a
    real item."""
    actionable = set(FOLD_CHECKS) | set(HIDE_CHECKS) | set(RELABEL_CHECKS)
    out = []
    for f in findings or []:
        if f.get('check') in actionable:
            continue
        if f.get('severity') != 'fail':
            continue
        out.append(f)
    return out


def _blank_kid(db, kind, item_id, user_id):
    """Clear the child label. Never writes a different child.

    Neither table keys on `id`: `pending_events` keys on `event_id` and
    `action_items` on `item_id`. The 2026-08-26 first cut said `id` and
    so raised `no such column: id` on every single call — the wrong name
    stayed on the row all day, and the failure was invisible because
    `apply_repairs` catches the exception into a note nobody reads.
    """
    table, key = (('pending_events', 'event_id') if kind == 'event'
                  else ('action_items', 'item_id'))
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            f"UPDATE {table} SET child_name = NULL "
            f"WHERE {key} = ? AND user_id = ?", (item_id, user_id))
        conn.commit()
        return cur.rowcount > 0


def apply_repairs(db, user_id, plan, execute=False):
    """Carry out the plan. Returns a per-repair result list.

    `execute=False` (the default) changes nothing and reports what would
    happen, so the founder can read a week of proposed repairs before any
    row moves.
    """
    results = []
    for step in plan or []:
        row = dict(step)
        row['done'] = False
        row['note'] = ''
        if not execute:
            row['note'] = 'dry run'
            results.append(row)
            continue
        try:
            if step['action'] in ('fold', 'hide'):
                if step['kind'] == 'event':
                    ok = db.mark_event_hidden(
                        user_id, step['id'], step['reason'])
                else:
                    ok = db.mark_action_hidden(
                        user_id, step['id'], step['reason'])
                row['done'] = bool(ok)
                if not ok:
                    # The store refused — already dismissed, or a row the
                    # parent explicitly kept. That refusal is correct.
                    row['note'] = 'store refused (kept or dismissed)'
            elif step['action'] == 'relabel':
                row['done'] = bool(
                    _blank_kid(db, step['kind'], step['id'], user_id))
                if not row['done']:
                    row['note'] = 'no row updated'
        except Exception as e:
            row['note'] = f'failed: {str(e)[:120]}'
        results.append(row)
    return results


def repair_letter(db, user_id, findings, execute=None, resolve=True):
    """Plan + apply in one call. `execute` defaults to the flag.

    `resolve` looks any id-less finding up in the store first, because a
    rehearsal letter never carries ids. Off for callers that already
    have real ids, or for a test that wants no DB reads.
    """
    if execute is None:
        execute = letter_repair_enabled()
    if resolve:
        try:
            resolve_refs(db, user_id, findings)
        except Exception:
            pass
    plan, skipped = plan_with_reasons(findings)
    return {
        'plan': plan,
        'skipped': skipped,
        'results': apply_repairs(db, user_id, plan, execute=execute),
        'executed': bool(execute),
        'not_fixable_here': unfixable(findings),
    }
