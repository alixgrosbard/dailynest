"""A human-verified row is the most reliable data in the system.

Born 2026-08-31 out of Patricia Ryfa's first letter: twelve hand-checked
rows lived only in the parked HTML and would have vanished by Tuesday —
the overnight-amnesia class, self-inflicted, on the best data in the
account. Founder: the events must not get dropped; we know they're right
because a person picked, wrote, and reviewed them.

Reuse existing provenance rather than a new column:

- ``source_sender = 'admin manual add'`` — what ``/admin/add-event``
  already stamps. This is the only store mark. A Gmail subject that
  starts ``Hand-curated`` is not enough: that field is also the inbound
  subject, so a mailed prefix would skip every hide.
- ``_curated`` on a parsed/render row copied from one of those

``kid_write_source='user'`` alone is NOT enough: a parent retagging a
junk row must not make that junk immortal. Admin add also stamps
``kid_write_source='user'`` so door-kid restamp cannot undo the pill.
``CURATED_SUBJECT_PREFIX`` is still written on admin add so the rows
are easy to find in SQL; it is not a floor by itself.

The floor is unconditional (correctness, not a rollout). Non-curated
rows are byte-identical. SUNSET: this is the standing mark until the
letter ledger is the only memory path; then keep the helper as the
adapter that recognizes these rows.
"""

from __future__ import annotations

CURATED_SENDER = 'admin manual add'
CURATED_SUBJECT_PREFIX = 'Hand-curated'

# Hides that still mean "not relevant anymore." A past Picture Day may
# leave. A parent who tapped Dismiss is still the parent. Everything
# else — junk vocabulary, adult, civic, classless — is a checker
# arguing with a person, and the person wins.
CURATED_HIDE_OK_CLASSES = frozenset({
    'stale',
    'dismissed_returning',
})


def is_curated_row(row) -> bool:
    """True when a person wrote this row into the store (or a copy of
    one). Fail-open to False so a broken row never gains immortality."""
    if not isinstance(row, dict):
        return False
    try:
        if row.get('_curated'):
            return True
        sender = (row.get('source_sender') or '').strip().lower()
        if sender == CURATED_SENDER:
            return True
    except Exception:
        return False
    return False


def curated_hide_allowed(flag, row, as_of=None) -> bool:
    """True when a hide on a curated row should still apply.

    Only a past stale date, or a parent who already tapped Dismiss.
    Fail-closed to False so a broken flag never unlocks a junk hide.
    """
    if not isinstance(flag, dict):
        return False
    cls = (flag.get('cls') or '').strip().lower()
    if cls not in CURATED_HIDE_OK_CLASSES:
        return False
    if cls == 'dismissed_returning':
        return True
    as_of = (as_of or '')[:10]
    if not as_of:
        from datetime import datetime
        as_of = datetime.now().strftime('%Y-%m-%d')
    date = _row_date(row)
    return bool(date and date < as_of)


def stamp_curated(row: dict) -> dict:
    """Mark a copied-into-the-letter row so later passes see the floor
    without re-reading sender/subject. Mutates and returns the same dict."""
    if isinstance(row, dict):
        row['_curated'] = True
    return row


def _flag_row(parsed, flag):
    """Resolve a check flag onto its row. Mirrors oneshot_digest._flag_row
    enough for the guard; imported by name there so the two cannot drift
    on idx+kind vs title match when that helper is available."""
    try:
        from oneshot_digest import _flag_row as _od_flag_row
        return _od_flag_row(parsed, flag)
    except Exception:
        return None


def _item_title(row, kind):
    try:
        from oneshot_digest import _item_title as _od_item_title
        return _od_item_title(row, kind)
    except Exception:
        if not isinstance(row, dict):
            return ''
        if kind == 'action':
            return (row.get('task') or row.get('title') or '').strip()
        return (row.get('title') or row.get('task') or '').strip()


def _row_date(row) -> str:
    if not isinstance(row, dict):
        return ''
    return str(row.get('date') or row.get('deadline')
               or row.get('start_time') or '')[:10]


def curated_guard_flags(flags, parsed, as_of=None, label='curated-guard'):
    """Downgrade a hide aimed at a human-verified row to report-only.

    Always on. Returns the input list object unchanged when nothing in it
    is a hide against a curated row (so a letter with no curated rows is
    byte-identical, including identity of the flags list). Stale / already
    dismissed still hide when the date is past or the parent tapped away.
    """
    if not flags:
        return flags
    as_of = (as_of or '')[:10]
    if not as_of:
        from datetime import datetime
        as_of = datetime.now().strftime('%Y-%m-%d')
    out = []
    downgraded = 0
    changed = False
    for f in flags:
        if not isinstance(f, dict) or f.get('action') not in (None, 'hide'):
            out.append(f)
            continue
        row = _flag_row(parsed, f)
        curated = is_curated_row(row)
        if not curated:
            title = (f.get('title') or '')
            # A title-only legacy hide that never resolved still has to
            # be caught: the renderer hides by title. If the flag title
            # matches a curated row in the parsed letter, treat it as
            # aimed at that row.
            for kind, key in (('event', 'events'), ('action', 'action_items')):
                for item in (parsed or {}).get(key) or []:
                    if is_curated_row(item) and title and (
                            _item_title(item, kind) == title
                            or (item.get('title') or '') == title
                            or (item.get('task') or '') == title):
                        row = item
                        curated = True
                        break
                if curated:
                    break
        if not curated:
            out.append(f)
            continue
        cls = (f.get('cls') or '').strip().lower()
        if curated_hide_allowed(f, row, as_of=as_of):
            out.append(f)
            continue
        g = dict(f)
        g['action'] = 'report'
        g['curated_guard'] = True
        out.append(g)
        downgraded += 1
        changed = True
        title = ''
        if isinstance(row, dict):
            title = _item_title(
                row, 'event' if row.get('title') else 'action')
        title = title or (f.get('title') or '')
        print(f'[{label}] hide -> report on curated row '
              f'cls={cls or "none"!r} title={str(title)[:80]!r}')
    if not changed:
        return flags
    if downgraded:
        print(f'[{label}] kept {downgraded} curated row(s) a hide would '
              f'have removed')
    return out
