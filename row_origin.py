"""Where did this row come from? (measurement only, 2026-10-05)

Every row of a one-brain letter carries one invisible tag, ``_origin``,
set by the code that created the row. It exists so we can measure which
PAIRS of sources produce repeats (a writer row beside a carried row, a
calendar row beside a second-read row, and so on). It never changes which
rows are in a letter, what they say, or how they are ordered:

- the renderer writes it as ``data-dn-origin`` on the row table (an HTML
  attribute, invisible to the reader, absent from the plain-text twin);
- one log line per persisted live letter counts the origins, no titles.

Origins:

    writer_new          writer row with no memory id
    writer_memory_id    writer row that echoes a stored item id (REMEMBER)
    writer_memory_noid  writer row that matches a stored row by title and
                        date without echoing its id (best effort)
    carry_forward       carry_forward.py brought back last letter's row
    reminder_memory     reminder_memory.py restored a to-do it asked again
    calendar_alert      calendar_alert.py minted a kid calendar notice row
    published_calendar  school_calendar.py injected a published school day
    second_read         first_letter_read.py added a row the writer missed
    amendment           a source-backed time amendment touched the row
                        (never mints a row; recorded in _origin_merged)
    empty_fill          fill_empty_letter_from_store minted the row
    curated             a hand-checked /admin/add-event row
    other               nothing above claimed it

Rules: the producer sets ``_origin`` once and nobody overwrites it. A fold
keeps the survivor's origin and appends the twin's origin (and anything the
twin had already absorbed) to the survivor's ``_origin_merged`` list.
"""
from collections import Counter

WRITER_NEW = 'writer_new'
WRITER_MEMORY_ID = 'writer_memory_id'
WRITER_MEMORY_NOID = 'writer_memory_noid'
CARRY_FORWARD = 'carry_forward'
REMINDER_MEMORY = 'reminder_memory'
CALENDAR_ALERT = 'calendar_alert'
PUBLISHED_CALENDAR = 'published_calendar'
SECOND_READ = 'second_read'
AMENDMENT = 'amendment'
EMPTY_FILL = 'empty_fill'
CURATED = 'curated'
OTHER = 'other'

ORIGINS = (WRITER_NEW, WRITER_MEMORY_ID, WRITER_MEMORY_NOID, CARRY_FORWARD,
           REMINDER_MEMORY, CALENDAR_ALERT, PUBLISHED_CALENDAR, SECOND_READ,
           AMENDMENT, EMPTY_FILL, CURATED, OTHER)

KEY = '_origin'
MERGED_KEY = '_origin_merged'


def stamp(row, origin):
    """Set the origin once. An existing origin is never overwritten."""
    if isinstance(row, dict) and origin and not row.get(KEY):
        row[KEY] = origin
    return row


def infer(row):
    """Best guess for a row whose producer set no tag, from the marks the
    producers already leave. Used by the safety net and the renderer so
    every row prints a tag."""
    if not isinstance(row, dict):
        return OTHER
    if row.get('_empty_fill'):
        return EMPTY_FILL
    if row.get('_second_read_added'):
        return SECOND_READ
    if row.get('_school_calendar') and row.get('source') == 'school_calendar':
        return PUBLISHED_CALENDAR
    if row.get('_calendar_alert'):
        return CALENDAR_ALERT
    if row.get('_carried'):
        return CARRY_FORWARD
    try:
        from curated_events import is_curated_row
        if is_curated_row(row):
            return CURATED
    except Exception:
        pass
    return OTHER


def origin_of(row):
    """The row's origin tag, inferred when the producer set none."""
    if isinstance(row, dict) and row.get(KEY):
        return str(row[KEY])
    return infer(row)


def merged_of(row):
    """The origins a row absorbed in folds, in the order they arrived."""
    if not isinstance(row, dict):
        return []
    raw = row.get(MERGED_KEY)
    if not isinstance(raw, (list, tuple)):
        return []
    return [str(v) for v in raw if v]


def merge_origin(survivor, twin):
    """A fold: the survivor keeps its own origin and records the twin's
    origin (plus whatever the twin had already absorbed) in
    ``_origin_merged``. Idempotent, never raises, always assigns a fresh
    list so two rows never share one."""
    try:
        if not isinstance(survivor, dict) or not isinstance(twin, dict):
            return survivor
        if survivor is twin:
            return survivor
        own = origin_of(survivor)
        if not survivor.get(KEY):
            survivor[KEY] = own
        merged = merged_of(survivor)
        for value in [origin_of(twin)] + merged_of(twin):
            if value != own and value not in merged:
                merged.append(value)
        if merged:
            survivor[MERGED_KEY] = merged
    except Exception:
        pass
    return survivor


def note(row, origin):
    """Record that another source touched this row (an amendment, say)
    without changing where the row came from."""
    try:
        if not isinstance(row, dict) or not origin:
            return row
        own = origin_of(row)
        if not row.get(KEY):
            row[KEY] = own
        merged = merged_of(row)
        if origin != own and origin not in merged:
            merged.append(origin)
        if merged:
            row[MERGED_KEY] = merged
    except Exception:
        pass
    return row


def stamp_unset(parsed):
    """Safety net: any row still untagged gets the best inferred origin.
    Never overwrites. Returns parsed."""
    try:
        for key in ('events', 'action_items'):
            for row in (parsed or {}).get(key) or []:
                if isinstance(row, dict) and not row.get(KEY):
                    row[KEY] = infer(row)
    except Exception:
        pass
    return parsed


def attrs_html(row):
    """The HTML attributes for a row table, leading space included. Origin
    names are fixed lowercase words, so nothing needs escaping."""
    value = origin_of(row)
    out = ' data-dn-origin="%s"' % value
    merged = merged_of(row)
    if merged:
        out += ' data-dn-origin-merged="%s"' % ','.join(merged)
    return out


def counts(parsed, visible=None):
    """Origin counts over the letter's event and to-do rows. ``visible``
    is an optional predicate; rows it rejects are not counted."""
    tally = Counter()
    for key in ('events', 'action_items'):
        for row in (parsed or {}).get(key) or []:
            if not isinstance(row, dict):
                continue
            if visible is not None and not visible(row):
                continue
            tally[origin_of(row)] += 1
    return dict(sorted(tally.items()))


def log_counts(user_id, parsed):
    """One line per persisted live letter: no titles, no emails."""
    try:
        def _visible(row):
            return not (row.get('_check_hidden') or row.get('dismissed_at')
                        or row.get('hidden_at'))
        print('[row-origin] user=%s counts=%s' % (
            user_id, counts(parsed, _visible)))
    except Exception as exc:  # noqa: BLE001
        print('[row-origin] skipped (non-fatal): %s' % exc)
