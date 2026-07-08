"""SECTION_DATE_COHERENCE — render-time backstop that guarantees every digest
row renders in the section its effective date belongs to.

Real case (Jul 6, beckykatzdavis): a GYFL item labeled "Tomorrow Oliver"
rendered inside the TODAY list — a tomorrow-dated row leaked into the today
sub-bucket (a fold/injection path adopted the wrong section). A parent scanning
the "Today" header trusts every row under it is today; a mislabeled row erodes
that trust.

This module is the CLASS-LEVEL backstop: it does not try to enumerate every
path that could mis-place a row. It re-derives each row's correct section from
its own effective date and RELOCATES mismatched rows to the right section. It
never drops a row (relocate-only), so it cannot cost a parent a real item.

Sections (v3 sub-buckets):
  today      — effective date == today
  tomorrow   — effective date == tomorrow
  this_week  — tomorrow < date <= end-of-week
  later      — date > end-of-week (Coming Up)

An in-progress multi-day range (start < today <= end) belongs in TODAY — it is
happening now — and is treated as today regardless of its start date.

Pure + dependency-free so it is unit-testable and fail-open. The caller reads
the env flag; when OFF, the caller skips this pass entirely (byte-identical).
"""

import os

_FLAG = 'SECTION_DATE_COHERENCE'


def section_coherence_enabled() -> bool:
    """DEFAULT OFF. Read at call time so a Render flip takes effect on the next
    send with no redeploy. Fail-open to OFF."""
    try:
        return (os.environ.get(_FLAG) or '').strip().lower() in (
            '1', 'true', 'yes', 'on')
    except Exception:
        return False


def _row_date(row: dict, date_field: str) -> str:
    """The effective YYYY-MM-DD for a row. Events carry 'date' (or 'start_time'
    for store rows); actions carry 'deadline'."""
    if not isinstance(row, dict):
        return ''
    if date_field == 'deadline':
        return (row.get('deadline') or '')[:10]
    return (row.get('date') or row.get('start_time') or '')[:10]


def correct_section(row: dict, date_field: str, today_str: str,
                    tomorrow_str: str, eow_str: str) -> str:
    """Which section a row's effective date belongs to.

    Returns one of: 'today' | 'tomorrow' | 'this_week' | 'later' | 'undated'.
    A row whose date is in the PAST relative to today, but whose range is still
    in progress (end_date >= today), is 'today'. A genuinely past, non-ranged
    row returns 'past' — the caller relocates it OUT of any forward section
    (conservatively: to today, never dropped)."""
    d = _row_date(row, date_field)
    if not d:
        return 'undated'
    end = ''
    if isinstance(row, dict):
        end = (row.get('end_date') or row.get('end_time') or '')[:10]
    if d < today_str:
        # In-progress range spanning today -> it's happening now.
        if end and end >= today_str:
            return 'today'
        return 'past'
    if d == today_str:
        return 'today'
    if d == tomorrow_str:
        return 'tomorrow'
    if d <= eow_str:
        return 'this_week'
    return 'later'


def reconcile_sections(buckets: dict, date_fields: dict, today_str: str,
                       tomorrow_str: str, eow_str: str) -> dict:
    """Relocate every row into the bucket its effective date maps to.

    `buckets` maps a section name -> list of rows currently assigned there.
    `date_fields` maps the same section names -> the row list's date field
    ('date' or 'deadline'), so events and actions are read correctly.

    Only sections present in BOTH maps are reconciled; unknown keys pass
    through untouched. Rows are moved by identity (never duplicated, never
    dropped):
      - a row in the wrong section moves to its correct section IF that section
        exists in `buckets`; otherwise it stays put (never dropped).
      - a 'past' row in any forward section relocates to 'today' (conservative:
        surface it, never remove it) when 'today' exists; else stays put.
      - an 'undated' row stays where it is (undated rows are placed by other
        logic; date-coherence has nothing to assert about them).

    Returns a NEW dict of section -> new row list. Fail-open: on any error the
    original buckets are returned unchanged.
    """
    try:
        sections = [s for s in buckets.keys() if s in date_fields]
        # Target section -> chosen destination bucket key. 'past' rows fold to
        # 'today' (surface, don't drop); everything else targets its own name.
        out = {s: [] for s in buckets.keys()}

        def _dest(correct: str, source_section: str) -> str:
            if correct == 'undated':
                return source_section  # leave undated rows alone
            if correct == 'past':
                target = 'today'
            else:
                target = correct
            # Only relocate into a section we actually render; otherwise keep
            # the row in its current section (never drop it).
            if target in out:
                return target
            return source_section

        for section in buckets.keys():
            rows = buckets.get(section) or []
            if section not in date_fields:
                out[section].extend(rows)
                continue
            df = date_fields[section]
            for row in rows:
                correct = correct_section(
                    row, df, today_str, tomorrow_str, eow_str)
                dest = _dest(correct, section)
                out[dest].append(row)
        return out
    except Exception:
        return buckets
