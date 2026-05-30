"""Canonical-item layer — the "one real-world thing" matcher.

The digest assembles items from three sources (this-run scan, DB-resurfaced
Coming Up/Looking Ahead, schedule-changes) with no shared identity, so one real
thing (a party, a deadline) splits into several rows and a dismiss attaches to
only one copy. This module gives every real thing ONE identity by grouping its
"facets" (the event + its to-dos + its bring + its schedule-change + its
re-sends) into a single canonical item.

`group_facets_into_canonical` is the pure, deterministic core (no DB, no I/O) so
the merge-vs-split behavior — the #1-risk decision — is fully unit-testable. The
DB-aware assembly stage that feeds it from the three sources is built on top.

Identity rules (deliberately default-to-SPLIT; a visible duplicate is acceptable,
a wrong merge that loses a real item is the #1 fear and is engineered out):

  - A facet is keyed by (kid_slug, anchor_date, title). kid_slug collapses
    Family/Both/Unknown/any unregistered name to 'shared' so an all-school item
    attributed to a stray name still lines up with its 'Family' twin.
  - WITHIN one email thread (the strongest real cross-facet signal — "a reply
    chain is the same event"): if the thread has exactly ONE event, its
    to-dos/brings/schedule-changes attach to it. If it has zero or many events,
    only TITLE-SIMILAR facets merge — we never blanket-merge a multi-event
    newsletter thread (that would over-merge two distinct things).
  - ACROSS threads: only two EVENTS merge, and only when same kid_slug + same
    date + titles pass the existing `_events_are_similar` possessor/word-overlap
    guard. Actions/brings never merge across threads on title alone.
  - event_group_id (an LLM-emitted "these items are one happening" tag, wired in
    a later phase) tightens within-thread grouping when present; it is dormant
    (None) until then.

There is NO title-only fallback for identity and NO cross-thread action merge —
absent a referential signal we mint a singleton.
"""
from collections import defaultdict

from database import _normalize_event_title, _events_are_similar

_GENERIC_KIDS = {'', 'family', 'both', 'unknown'}


def _kid_slug(kid, registered):
    """Family/Both/Unknown/any non-registered name -> 'shared'; a confidently
    registered child -> that child's lowercased name."""
    k = (kid or '').strip().lower()
    if k in _GENERIC_KIDS:
        return 'shared'
    if registered and k not in registered:
        return 'shared'
    return k


def _titles_similar(facet_a, facet_b):
    ta = facet_a.get('title') or ''
    tb = facet_b.get('title') or ''
    return _events_are_similar(
        _normalize_event_title(ta), _normalize_event_title(tb),
        raw_a=ta, raw_b=tb,
    )


def group_facets_into_canonical(facets, registered_kids=frozenset()):
    """Group facets into canonical items. Pure + deterministic.

    facets: list of dicts, each {facet_id, facet_type, title, date, kid,
            thread_id, event_group_id, dismissed}. facet_type is one of
            'event' | 'action' | 'bring' | 'schedule_change'; title holds the
            comparable text for that facet (event title / task / item / change).
    registered_kids: the household's registered child names (any case).

    Returns a list of canonical items, each:
        {member_ids: [sorted facet_id], dismissed: bool (any member dismissed),
         anchor_date: 'YYYY-MM-DD', kid_slug: str}
    sorted deterministically by (anchor_date, kid_slug, first member_id).
    """
    reg = {(r or '').strip().lower() for r in (registered_kids or set())}
    n = len(facets)
    if n == 0:
        return []

    slug = [_kid_slug(f.get('kid'), reg) for f in facets]

    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(i, j):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[max(ri, rj)] = min(ri, rj)  # min-root keeps order deterministic

    def kid_compatible(i, j):
        si, sj = slug[i], slug[j]
        return si == sj or si == 'shared' or sj == 'shared'

    # ---- Path A: within a thread ----
    by_thread = defaultdict(list)
    for i, f in enumerate(facets):
        th = (f.get('thread_id') or '').strip()
        if th:
            by_thread[th].append(i)

    for _th, idxs in by_thread.items():
        events = [i for i in idxs if facets[i].get('facet_type') == 'event']
        if len(events) == 1:
            # One happening in the thread: attach every kid-compatible facet
            # (to-dos, brings, schedule-changes, re-sends) to the event.
            evt = events[0]
            for i in idxs:
                if i != evt and kid_compatible(i, evt):
                    union(i, evt)
        else:
            # Zero or multiple events: do NOT blanket-merge (a multi-event
            # newsletter thread). Only merge title-similar, kid-compatible pairs
            # (catches a re-sent action/event with no single anchor event).
            for a in range(len(idxs)):
                for b in range(a + 1, len(idxs)):
                    i, j = idxs[a], idxs[b]
                    if kid_compatible(i, j) and _titles_similar(facets[i], facets[j]):
                        union(i, j)

    # ---- event_group_id: tighten within (thread, group) when the LLM tags a
    # happening explicitly. Dormant until the prompt field ships (group None). ----
    by_group = defaultdict(list)
    for i, f in enumerate(facets):
        g = f.get('event_group_id')
        if g is not None:
            by_group[((f.get('thread_id') or '').strip(), g)].append(i)
    for _key, idxs in by_group.items():
        for a in range(len(idxs)):
            for b in range(a + 1, len(idxs)):
                i, j = idxs[a], idxs[b]
                if kid_compatible(i, j):
                    union(i, j)

    # ---- Path B: cross-thread EVENT<->EVENT merge (same kid_slug + same date +
    # similar title, with the possessor/word-overlap guard). Never actions. ----
    event_idxs = [i for i, f in enumerate(facets) if f.get('facet_type') == 'event']
    for a in range(len(event_idxs)):
        for b in range(a + 1, len(event_idxs)):
            i, j = event_idxs[a], event_idxs[b]
            if not kid_compatible(i, j):
                continue
            di = (facets[i].get('date') or '')[:10]
            dj = (facets[j].get('date') or '')[:10]
            if not di or di != dj:
                continue
            if _titles_similar(facets[i], facets[j]):
                union(i, j)

    # ---- Build canonical items ----
    groups = defaultdict(list)
    for i in range(n):
        groups[find(i)].append(i)

    result = []
    for _root, idxs in groups.items():
        members = [facets[i] for i in idxs]
        member_ids = sorted(str(f.get('facet_id')) for f in members)
        dismissed = any(bool(f.get('dismissed')) for f in members)

        slugs = {slug[i] for i in idxs}
        non_shared = sorted(s for s in slugs if s != 'shared')
        kid_slug = non_shared[0] if non_shared else 'shared'

        # anchor_date: a schedule-change MOVES the date (latest move wins);
        # else the event's date; else the earliest facet date.
        sc_dates = sorted(
            (f.get('date') or '')[:10] for f in members
            if f.get('facet_type') == 'schedule_change' and (f.get('date') or '')
        )
        ev_dates = sorted(
            (f.get('date') or '')[:10] for f in members
            if f.get('facet_type') == 'event' and (f.get('date') or '')
        )
        all_dates = sorted(
            (f.get('date') or '')[:10] for f in members if (f.get('date') or '')
        )
        if sc_dates:
            anchor_date = sc_dates[-1]
        elif ev_dates:
            anchor_date = ev_dates[0]
        elif all_dates:
            anchor_date = all_dates[0]
        else:
            anchor_date = ''

        result.append({
            'member_ids': member_ids,
            'dismissed': dismissed,
            'anchor_date': anchor_date,
            'kid_slug': kid_slug,
        })

    result.sort(key=lambda g: (g['anchor_date'], g['kid_slug'],
                               g['member_ids'][0] if g['member_ids'] else ''))
    return result
