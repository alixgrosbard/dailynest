"""Radar shadow-diff tool (Task 0.4 of the Radar rebuild).

The "comparison camera" for the strangler migration: in Phase 1 the new
entity store (radar_items, populated by a resolver) runs in shadow, and this
module mechanically answers "would the radar's view of the day differ from
what we actually shipped?" before any cutover.

Two pure functions:

  * ``project_radar_items(radar_rows, today)`` — radar_items DB rows →
    snapshot-shaped item dicts (title, date, kid, kind, section), using the
    SAME section-bucketing helpers as ``radar_export`` so the two sides are
    directly comparable.
  * ``diff_digests(radar_items, shipped_items)`` — the differ. Matching is
    delegated to ``eval/align.py`` (exact kid+date pass, then content-token
    title similarity with generic-token filtering) — deliberately NOT
    reimplemented here.

Diff vocabulary (radar = candidate view, shipped = what actually went out):

  * ``missing``            — in shipped but not radar. Items the radar would
                             LOSE. This is the never-drop alarm.
  * ``extra``              — in radar but not shipped.
  * ``date_mismatch``      — matched pair whose dates differ (including one
                             side losing the date entirely).
  * ``merged_differently`` — two+ shipped items plausibly explained by one
                             radar item (radar merged), or one shipped item
                             plausibly explained by two+ radar items (radar
                             split). Members of a merge group are accounted
                             for and excluded from missing/extra. CAVEAT:
                             merge absorption can hide a true drop — see
                             diff_digests' docstring; alarm on
                             missing + merged_differently, never missing
                             alone.

Generic-token lesson (stale-today incident, 2026-06-07): merge-multiplicity
on a shared kid+date additionally requires at least one shared CONTENT token
between the titles — two unrelated same-day items must surface as a real
drop, never get silently folded into a "merge".

Read-only consumers: the GET /admin/radar/shadow-diff endpoint in
web_server.py. This module never writes anywhere (DB, disk, network).
"""

from eval.align import align, title_similarity, TITLE_SIM_THRESHOLD
from eval.schema import DigestItem
from radar_export import _coerce_today, _iso_date, _section_for

# radar_items.kind → eval DigestItem.kind
_KIND_MAP = {'dated': 'event', 'deadline': 'todo', 'dateless': 'todo'}


def project_radar_items(radar_rows, today=None):
    """Map radar_items rows (post DB deserialization, kids already a list)
    to snapshot-shaped item dicts so they can be diffed against a
    radar_export snapshot. Malformed rows are skipped, never raised on.

    kid is the FIRST entry of the row's kids list, or None (DigestItem
    normalizes None to 'Family', matching the snapshot default)."""
    run_day = _coerce_today(today)
    items = []
    for row in (radar_rows or []):
        if not isinstance(row, dict):
            continue
        title = str(row.get('title') or '').strip()
        if not title:
            continue
        kids = row.get('kids')
        kid = None
        if isinstance(kids, (list, tuple)) and kids:
            kid = str(kids[0]).strip() or None
        iso = _iso_date(row.get('date'))
        items.append({
            'kid': kid,
            'title': title,
            'section': _section_for(iso, run_day),
            'kind': _KIND_MAP.get(row.get('kind'), 'event'),
            'date': iso,
            'time': row.get('time'),
            'item_id': row.get('item_id'),
        })
    return items


def _same_kid(a, b):
    return (a.kid or '').strip().lower() == (b.kid or '').strip().lower()


def _plausible_pair(shipped_obj, radar_obj):
    """Could these two items describe the same real-world thing? Mirrors
    eval/align.py semantics (kid gate, date key, damped title similarity)
    with one tightening: a shared kid+date alone is NOT enough — the titles
    must share at least one content token (generic-token over-match guard)."""
    if not _same_kid(shipped_obj, radar_obj):
        return False
    sim = title_similarity(shipped_obj.title, radar_obj.title)
    if shipped_obj.is_dated() and radar_obj.is_dated():
        if shipped_obj.date == radar_obj.date:
            return sim > 0
        sim *= 0.5  # same damping as align pass 2
    return sim >= TITLE_SIM_THRESHOLD


def diff_digests(radar_items, shipped_items):
    """Diff the radar's projected view against the actually-shipped snapshot
    items. Both inputs are lists of snapshot-shaped dicts. Returns a
    JSON-serializable dict: {summary, missing, extra, date_mismatch,
    merged_differently}. Output lists carry the ORIGINAL input dicts so
    extra fields (item_id, source_email_id, ...) survive.

    NEVER-DROP ALARMING MUST WATCH missing + merged_differently, NEVER
    missing ALONE. A shipped item absorbed into a merge group is removed
    from ``missing`` even though, from titles alone, "the radar merged two
    related rows into one" and "the radar dropped one of two related-title
    same-kid same-day siblings" are indistinguishable. Example: shipped
    ['Field Day morning', 'Field Day picnic'] vs radar ['Field Day morning']
    reports missing == [] — the dropped picnic lives only inside a
    radar_merged_shipped group. Any automated alarm on this diff must treat
    a non-empty merged_differently as "needs eyes", not as "accounted for".
    """
    radar_dicts = [d for d in (radar_items or []) if isinstance(d, dict)]
    shipped_dicts = [d for d in (shipped_items or []) if isinstance(d, dict)]
    radar_objs = [DigestItem.from_dict(d) for d in radar_dicts]
    shipped_objs = [DigestItem.from_dict(d) for d in shipped_dicts]
    radar_by_id = {id(o): d for o, d in zip(radar_objs, radar_dicts)}
    shipped_by_id = {id(o): d for o, d in zip(shipped_objs, shipped_dicts)}

    # The matching itself is eval/align.py's job: expected=shipped (the bar),
    # actual=radar (the candidate). missed -> missing, extra -> extra.
    alignment = align(shipped_objs, radar_objs)

    date_mismatch = []
    for shipped_obj, radar_obj, score in alignment.matched:
        if (shipped_obj.date or None) != (radar_obj.date or None):
            date_mismatch.append({
                'shipped': shipped_by_id[id(shipped_obj)],
                'radar': radar_by_id[id(radar_obj)],
                'shipped_date': shipped_obj.date,
                'radar_date': radar_obj.date,
                'score': score,
            })

    # Merge multiplicity. align() is strictly 1:1, so a radar item that
    # consolidated two shipped rows leaves one of them in `missed`. Detect
    # those by counting plausible counterparts on each side.
    #
    # False-positive guard: a group is only worth reporting if at least one
    # of its members is UNMATCHED (in alignment.missed/extra). Plausibility
    # alone over-fires on clean digests — two related-title same-kid same-day
    # siblings present on BOTH sides (e.g. 'Swim meet heats' + 'Swim meet
    # finals') are each plausible counterparts of each other even though
    # align already paired every item 1:1. A fully-matched group needs no
    # merge explanation.
    missed_ids = {id(o) for o in alignment.missed}
    extra_ids = {id(o) for o in alignment.extra}
    merged = []
    merged_shipped_ids = set()
    merged_radar_ids = set()
    for radar_obj in radar_objs:
        hits = [s for s in shipped_objs if _plausible_pair(s, radar_obj)]
        if len(hits) >= 2:
            if (id(radar_obj) not in extra_ids
                    and not any(id(s) in missed_ids for s in hits)):
                continue  # every member 1:1 matched — nothing to explain
            merged.append({
                'direction': 'radar_merged_shipped',
                'radar': radar_by_id[id(radar_obj)],
                'shipped': [shipped_by_id[id(s)] for s in hits],
            })
            merged_radar_ids.add(id(radar_obj))
            merged_shipped_ids.update(id(s) for s in hits)
    for shipped_obj in shipped_objs:
        hits = [r for r in radar_objs if _plausible_pair(shipped_obj, r)]
        if len(hits) >= 2:
            if (id(shipped_obj) not in missed_ids
                    and not any(id(r) in extra_ids for r in hits)):
                continue  # every member 1:1 matched — nothing to explain
            merged.append({
                'direction': 'radar_split_shipped',
                'shipped': shipped_by_id[id(shipped_obj)],
                'radar': [radar_by_id[id(r)] for r in hits],
            })
            merged_shipped_ids.add(id(shipped_obj))
            merged_radar_ids.update(id(r) for r in hits)

    # Items explained by a merge group are accounted for, not lost/phantom.
    missing = [shipped_by_id[id(o)] for o in alignment.missed
               if id(o) not in merged_shipped_ids]
    extra = [radar_by_id[id(o)] for o in alignment.extra
             if id(o) not in merged_radar_ids]

    summary = {
        'radar_count': len(radar_dicts),
        'shipped_count': len(shipped_dicts),
        'matched': len(alignment.matched),
        'missing': len(missing),
        'extra': len(extra),
        'date_mismatch': len(date_mismatch),
        'merged_differently': len(merged),
    }
    return {
        'summary': summary,
        'missing': missing,
        'extra': extra,
        'date_mismatch': date_mismatch,
        'merged_differently': merged,
    }
