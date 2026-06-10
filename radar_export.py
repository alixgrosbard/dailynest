"""Radar structured-export seam (Task 0.3 of the Radar rebuild).

Pure mapper from the digest pipeline's final ``parsed_data`` to the eval
harness's Digest/DigestItem shape (see ``eval/schema.py``). Today the pipeline
only emits HTML, so nothing can mechanically compare "what we extracted" vs
"what shipped" — this module records, per digest run, a structured JSON of the
items that went into the send. The eval harness and the forthcoming
shadow-diff tool consume these snapshots.

Contract:
  * PURE — no DB, no network, no imports of the live pipeline.
  * NEVER raises — a snapshot failure must never break a digest send.
    Malformed entries land in the ``unmapped`` list instead of being dropped.
  * Output is ``Digest.from_dict``-loadable: ``{"items": [...]}`` plus extra
    top-level keys (``unmapped``, ``meta``) the eval loader ignores.

Section bucketing (relative to the run-date ``today``):
  * date <= today        -> "today"   (overdue todos count as needs-attention-now)
  * today < date <= +7d  -> "this_week"
  * date > today + 7d    -> "coming_up"
  * no date              -> "ongoing"
"""

from datetime import date as _date, datetime, timedelta

EXPORT_VERSION = 1
THIS_WEEK_DAYS = 7

# Mirrors eval/schema.py SECTION_ORDER (deliberately NOT imported — this module
# stays import-free of the harness; the round-trip is locked by tests).
_SECTION_ORDER = ['today', 'this_week', 'coming_up', 'ongoing', 'set_aside']


def _coerce_today(today):
    """Best-effort run date. Accepts date/datetime/ISO string; defaults to now."""
    if isinstance(today, datetime):
        return today.date()
    if isinstance(today, _date):
        return today
    if isinstance(today, str):
        try:
            return datetime.strptime(today.strip()[:10], '%Y-%m-%d').date()
        except (ValueError, AttributeError):
            pass
    return datetime.now().date()


def _iso_date(value):
    """Best-effort 'YYYY-MM-DD' from a date-ish value ('2026-06-12',
    '2026-06-12 18:30', date/datetime objects). None when unparseable."""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, _date):
        return value.isoformat()
    s = str(value).strip()[:10]
    try:
        datetime.strptime(s, '%Y-%m-%d')
        return s
    except ValueError:
        return None


def _time_part(value):
    """Extract 'HH:MM' from a 'YYYY-MM-DD HH:MM'-style string, else None."""
    if not isinstance(value, str):
        return None
    s = value.strip()
    if len(s) >= 16:
        candidate = s[11:16]
        try:
            datetime.strptime(candidate, '%H:%M')
            return candidate
        except ValueError:
            return None
    return None


def _section_for(iso, today):
    """Section name for an ISO date relative to the run date."""
    if not iso:
        return 'ongoing'
    try:
        d = datetime.strptime(iso, '%Y-%m-%d').date()
    except ValueError:
        return 'ongoing'
    if d <= today:
        return 'today'
    if d <= today + timedelta(days=THIS_WEEK_DAYS):
        return 'this_week'
    return 'coming_up'


def _kid_of(entry):
    """Read kid from either field name found in the wild: 'child' (parser
    items) or 'child_name' (DB rows)."""
    kid = entry.get('child') or entry.get('child_name')
    kid = (str(kid).strip() if kid is not None else '') or 'Family'
    return kid


def _source_id_of(entry):
    sid = entry.get('source_email_id') or entry.get('gmail_id')
    return str(sid) if sid else None


# Per-source-key mapping recipe: (kind, title keys, date keys, marker).
# Events use 'date'; coming_up rows use 'start_time' — both lists read both,
# defensively, per the known shape drift between parser items and DB rows.
_RECIPES = (
    ('events', 'event', ('title',), ('date', 'start_time'), None),
    ('coming_up', 'event', ('title',), ('start_time', 'date'), None),
    ('action_items', 'todo', ('task', 'title'), ('deadline', 'date'), None),
    ('schedule_changes', 'event', ('change', 'title'), ('date',), 'schedule_change'),
    ('items_to_bring', 'todo', ('item', 'title'), ('date_needed', 'date'), 'items_to_bring'),
)


def _map_entry(entry, kind, title_keys, date_keys, marker, today):
    """Map one parsed_data entry to a DigestItem-shaped dict.
    Returns (item, None) on success, (None, reason) on failure."""
    if not isinstance(entry, dict):
        return None, 'not_a_dict'
    title = None
    for k in title_keys:
        v = entry.get(k)
        if v and str(v).strip():
            title = str(v).strip()
            break
    if not title:
        return None, 'no_title'
    raw_date = None
    for k in date_keys:
        if entry.get(k):
            raw_date = entry.get(k)
            break
    iso = _iso_date(raw_date)
    time = entry.get('time') or entry.get('new_time') or _time_part(raw_date)
    item = {
        'kid': _kid_of(entry),
        'title': title,
        'section': _section_for(iso, today),
        'kind': kind,
        'date': iso,
        'time': str(time) if time else None,
        'place': (str(entry.get('location') or entry.get('place') or '').strip()
                  or None),
        'action': title if kind == 'todo' else None,
        'source_email_id': _source_id_of(entry),
    }
    if marker:
        item['marker'] = marker
    return item, None


def export_digest_snapshot(parsed_data, user_email, run_meta=None, today=None):
    """Convert final parsed_data into the eval harness's Digest shape.

    Returns ``{'items': [...], 'unmapped': [...], 'meta': {...}}``. The
    ``items`` list is in render-priority order (today first). Never raises.

    ``today`` (date / datetime / 'YYYY-MM-DD' string) anchors the section
    bucketing; defaults to the local run date.
    """
    run_day = _coerce_today(today)
    items, unmapped = [], []
    try:
        if not isinstance(parsed_data, dict):
            unmapped.append({'reason': 'parsed_data_not_dict',
                             'entry': repr(parsed_data)[:200]})
            parsed_data = {}
        for source_key, kind, title_keys, date_keys, marker in _RECIPES:
            entries = parsed_data.get(source_key)
            if entries is None:
                continue
            if not isinstance(entries, (list, tuple)):
                unmapped.append({'reason': 'source_not_a_list',
                                 'source_key': source_key,
                                 'entry': repr(entries)[:200]})
                continue
            for entry in entries:
                try:
                    item, reason = _map_entry(
                        entry, kind, title_keys, date_keys, marker, run_day)
                except Exception as e:           # noqa: BLE001 — never raise
                    item, reason = None, f'error: {type(e).__name__}: {e}'
                if item is not None:
                    item['_source_key'] = source_key
                    items.append(item)
                else:
                    unmapped.append({'reason': reason,
                                     'source_key': source_key,
                                     'entry': repr(entry)[:200]})
        # Render-priority order: stable sort by section, preserving the
        # original order within each section.
        items.sort(key=lambda i: _SECTION_ORDER.index(i.get('section'))
                   if i.get('section') in _SECTION_ORDER else len(_SECTION_ORDER))
    except Exception as e:                       # noqa: BLE001 — never raise
        unmapped.append({'reason': f'export_error: {type(e).__name__}: {e}'})

    meta = {
        'export_version': EXPORT_VERSION,
        'user_email': user_email or '',
        'today': run_day.isoformat(),
        'generated_at': datetime.now().isoformat(timespec='seconds'),
        'item_count': len(items),
        'unmapped_count': len(unmapped),
    }
    try:
        if isinstance(run_meta, dict):
            for k, v in run_meta.items():
                meta.setdefault(k, v)
    except Exception:                            # noqa: BLE001 — never raise
        pass
    return {'items': items, 'unmapped': unmapped, 'meta': meta}
