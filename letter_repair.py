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


def plan_repairs(findings) -> list:
    """Turn findings into concrete, safe repairs.

    Returns a list of dicts:
      {action: 'fold'|'hide'|'relabel', kind, id, reason, title, why}
    Findings we cannot act on safely are skipped, and the caller reports
    them as found-but-not-fixable.
    """
    plan = []
    seen = set()
    # Never fold a row we are also keeping as somebody else's survivor.
    survivors = {
        (f['keep'].get('kind'), f['keep'].get('id'))
        for f in findings or []
        if f.get('check') in FOLD_CHECKS and f.get('keep')
    }

    for f in findings or []:
        check = f.get('check')
        if check in FOLD_CHECKS:
            fold = f.get('fold') or {}
            keep = f.get('keep') or {}
            # Rule 2: a fold needs a named survivor AND a named victim.
            if not (fold.get('id') and keep.get('id')):
                continue
            # Rule 4, added 2026-08-26 after the first real report card:
            # only a high-confidence twin folds itself. A loose match is
            # reported and left in the letter, because a wrong fold hides
            # a real event and a missed one is merely a duplicate.
            if check == 'duplicate_rows' and not f.get('confident'):
                continue
            key = ('fold', fold['kind'], fold['id'])
            if key in seen or (fold['kind'], fold['id']) in survivors:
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
    return plan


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
    """Clear the child label. Never writes a different child."""
    table = 'pending_events' if kind == 'event' else 'action_items'
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            f"UPDATE {table} SET child_name = NULL "
            f"WHERE id = ? AND user_id = ?", (item_id, user_id))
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


def repair_letter(db, user_id, findings, execute=None):
    """Plan + apply in one call. `execute` defaults to the flag."""
    if execute is None:
        execute = letter_repair_enabled()
    plan = plan_repairs(findings)
    return {
        'plan': plan,
        'results': apply_repairs(db, user_id, plan, execute=execute),
        'executed': bool(execute),
        'not_fixable_here': unfixable(findings),
    }
