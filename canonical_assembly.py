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

from database import _normalize_event_title, _leading_possessor

# Durable dismiss ("dismiss the recurring thing"): the action VERB and the
# DATE/YEAR are exactly what the parser re-words across a recurring sender's
# weekly re-sends ("Complete"->"Submit", deadline 5/29 -> 6/5 extended). Strip
# them — plus filler — and what's left is the stable TOPIC CORE. Two items are
# "the same recurring thing" iff their cores are EQUAL (not merely overlapping —
# equality is what keeps 'Pizza Lunch' and 'Pizza Party' apart).
_DISMISS_ACTION_VERBS = {
    'complete', 'submit', 'sign', 'return', 'bring', 'pay', 'rsvp', 'register',
    'fill', 'finish', 'send', 'order', 'buy', 'purchase', 'review', 'read',
    'enroll', 'renew', 'add', 'join', 'check', 'update', 'confirm', 'reply',
    # Added 2026-05-30: alternate command verbs the parser drifts to on weekly
    # re-sends of the SAME recurring ask (the survey/transportation reword
    # pattern). The LEADING-verb-only strip (see _topic_core) means a mid-title
    # occurrence stays content, and EQUALITY (not subset) keeps distinct longer
    # asks un-suppressed — so widening here can only catch more re-wordings of a
    # thing already dismissed, never merge two genuinely different items.
    'respond', 'take', 'provide', 'give', 'share', 'answer', 'request', 'vote',
}
# NOTE: directional particles ('up'/'out'/'down') are deliberately NOT filler —
# they flip meaning ('sign up' vs 'sign in', 'check out' vs 'check in'). Do NOT
# add them to _DISMISS_CORE_STOP even to absorb 'fill out' — it would equate
# 'check out X' with 'check in X' and over-suppress.
_DISMISS_CORE_STOP = {
    'the', 'a', 'an', 'and', 'or', 'of', 'in', 'on', 'at', 'to', 'for', 'with',
    'is', 'your', 'please', 'by', 'this', 'our', 'all',
}


def _topic_core(title):
    """The stable topic core of a title: normalized words minus the LEADING
    action verb (the re-worded action prefix) and filler. Used to recognize a
    re-worded weekly re-send of the same recurring thing.

    NUMBERS ARE KEPT — they are usually the discriminator between distinct
    items in a SERIES (Camp Week 1 vs Week 2, Slot 1 vs Slot 2, Size 6 vs 10,
    Grade 3 vs 5 trip), and stripping them would let one dismiss bury the whole
    series. Only the LEADING verb is dropped, never a mid-title word, so
    'Book Review Club' (review = content) is not equated to 'Book Club'."""
    toks = _normalize_event_title(title or '').split()
    # drop leading filler, then a single leading action verb, so both
    # 'Complete X' and 'Please complete X' reduce to the same core as 'Submit X'
    i = 0
    while i < len(toks) and toks[i] in _DISMISS_CORE_STOP:
        i += 1
    if i < len(toks) and toks[i] in _DISMISS_ACTION_VERBS:
        toks = toks[:i] + toks[i + 1:]
    return {w for w in toks if w not in _DISMISS_CORE_STOP}


def matches_dismissed_topic(title, dismissed_titles):
    """True when `title` is the SAME recurring thing as a previously-dismissed
    item — its topic core EXACTLY equals a dismissed item's core. Requires a
    core of >=2 meaningful tokens so a one-word dismissal ('Assembly') can't
    blanket-suppress everything. Equality (not overlap/substring) keeps
    'Pizza Lunch' from matching 'Pizza Party'."""
    core = _topic_core(title)
    if len(core) < 2:
        return False
    for dt in (dismissed_titles or []):
        if _topic_core(dt) == core:
            return True
    return False


def matches_dismissed_scoped(title, kid, item_kind, dismissed_items, registered):
    """Kid-scoped, type-aware durable-dismiss match (fixes the over-reach where
    dismissing one kid's 'Soccer Practice' buried a DIFFERENT kid's, and where
    an action dismiss buried a different trip's event).

    Suppress only when topic cores are EQUAL AND:
      - kids are compatible — a shared/Family dismiss applies broadly, but a
        kid-specific dismiss only suppresses that SAME kid (never a sibling);
      - if the dismiss and the candidate are different TYPES (action vs event),
        require FULL-title equality (so 'Submit Permission Slip' doesn't bury a
        different trip's 'Permission Slip' event).

    `dismissed_items` are dicts {title, kid, kind}; a bare string is treated as
    shared/unknown-kind (backward-compatible with the old recurring-dismiss
    behavior — no recency window, so a dismissed weekly re-send stays dismissed,
    preserving the 'dismiss the recurring thing' feature)."""
    core = _topic_core(title)
    if len(core) < 2:
        return False
    # Normalize `registered` to a lowercased name-set (accept the DB's
    # list-of-dicts or a plain set/list of names) — _kid_slug needs that form.
    reg = set()
    for c in (registered or []):
        nm = (c.get('name') if isinstance(c, dict) else c) or ''
        nm = str(nm).strip().lower()
        if nm:
            reg.add(nm)
    cand_slug = _kid_slug(kid, reg)
    norm_title = _normalize_event_title(title or '')
    for di in (dismissed_items or []):
        if isinstance(di, str):
            d_title, d_kid, d_kind = di, None, None
        else:
            d_title, d_kid, d_kind = di.get('title'), di.get('kid'), di.get('kind')
        if _topic_core(d_title) != core:
            continue
        d_slug = _kid_slug(d_kid, reg)
        # Kid compatibility: shared dismiss applies to all; a kid-specific
        # dismiss only to that same kid — never bury a sibling's same-named item.
        if d_slug != 'shared' and d_slug != cand_slug:
            continue
        # Cross-type guard: only a full-title match crosses action<->event.
        if d_kind and item_kind and d_kind != item_kind:
            if _normalize_event_title(d_title or '') != norm_title:
                continue
        return True
    return False

def matches_hidden_topic_strict(title, kid, item_kind, hidden_items, registered):
    """STRICT-kid-scope topic match for the durable-judgment content-following
    hides (red-team F1/F2/F3). Unlike matches_dismissed_scoped — where a
    shared/Family dismiss applies BROADLY — a born-hide must be far more
    conservative:

      * F2: a shared/Family hidden topic must NEVER bury a kid-scoped candidate,
        and a kid-scoped hidden topic must never bury a shared candidate. Match
        only when the hidden topic's kid-slug EXACTLY equals the candidate's
        (both a specific registered kid, or BOTH shared/Family).
      * F3: never cross KIND — a hidden EVENT topic never buries an ACTION
        candidate (and vice versa). The `kind` carried on each hidden topic
        gates this.

    Kid-slug + kind filtering happens HERE; topic-core equality + the cross-type
    full-title guard are delegated to matches_dismissed_scoped over the filtered
    subset, so the two matchers share one core-equality implementation. Pure;
    the dismiss callers of matches_dismissed_scoped are untouched."""
    reg = set()
    for c in (registered or []):
        nm = (c.get('name') if isinstance(c, dict) else c) or ''
        nm = str(nm).strip().lower()
        if nm:
            reg.add(nm)
    cand_slug = _kid_slug(kid, reg)
    scoped = []
    for di in (hidden_items or []):
        if isinstance(di, str):
            d_kid, d_kind = None, None
        else:
            d_kid, d_kind = di.get('kid'), di.get('kind')
        if _kid_slug(d_kid, reg) != cand_slug:
            continue                       # F2: exact kid-slug scope only
        if d_kind and item_kind and d_kind != item_kind:
            continue                       # F3: never cross kind for a born-hide
        scoped.append(di)
    if not scoped:
        return False
    return matches_dismissed_scoped(title, kid, item_kind, scoped, registered)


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


def _same_event_title(fa, fb):
    """Strict 'same real thing' title test for MERGES. Precision-biased: the #1
    fear is a wrong merge that LOSES an item, so a visible duplicate is the
    accepted failure. True only when the normalized word-sets are EQUAL, or one
    is a >=2-word subset of the other (a bare 1-word title never swallows a
    longer one), and the leading possessor matches.

    Deliberately NOT the 60%-word-overlap heuristic _events_are_similar uses:
    'Grade 3 Trip' vs 'Grade 5 Trip' (normalize strips 'grade' -> '3 trip' /
    '5 trip') and 'Boys Soccer Tryouts' vs 'Girls Soccer Tryouts' MUST split —
    the single differing word is exactly the discriminator between two real
    things, and overlap-with-a-floor erases it."""
    ta = fa.get('title') or ''
    tb = fb.get('title') or ''
    na, nb = _normalize_event_title(ta), _normalize_event_title(tb)
    if not na or not nb:
        return False
    pa, pb = _leading_possessor(ta), _leading_possessor(tb)
    if pa and pb and pa != pb:
        return False
    wa, wb = set(na.split()), set(nb.split())
    if not wa or not wb:
        return False
    if wa == wb:
        return True
    smaller, larger = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
    return len(smaller) >= 2 and smaller <= larger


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
            # One event in the thread. Attach a non-event facet to it ONLY when
            # it is actually about that event — NEVER blanket-attach, or a weekly
            # newsletter thread (one event + unrelated housekeeping to-dos) would
            # swallow the to-dos and lose them. A schedule_change is about the
            # event by definition (it moves the event's date); a bring/action
            # must match by title, and a bring also counts on a shared date
            # (e.g. "bring pajamas" for the pajama party — same day, unrelated
            # wording).
            evt = events[0]
            for i in idxs:
                if i == evt or not kid_compatible(i, evt):
                    continue
                ft = facets[i].get('facet_type')
                if ft == 'schedule_change':
                    union(i, evt)
                elif _same_event_title(facets[i], facets[evt]):
                    union(i, evt)
                elif ft == 'bring' and facets[i].get('date') and \
                        facets[i].get('date') == facets[evt].get('date'):
                    union(i, evt)
        else:
            # Zero or multiple events: never blanket-merge. Only merge facets
            # whose titles are the SAME thing (a re-send of the same task/event).
            for a in range(len(idxs)):
                for b in range(a + 1, len(idxs)):
                    i, j = idxs[a], idxs[b]
                    if kid_compatible(i, j) and _same_event_title(facets[i], facets[j]):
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
            # Cross-thread is the riskiest merge (no thread signal), so be
            # strict: identical kid_slug — NOT merely compatible — so an
            # unregistered third child's same-titled event ("Theo's Field Day")
            # is never absorbed into a registered kid's; same date; same-thing
            # title (word-set equal/subset, not 60%-overlap).
            if slug[i] != slug[j]:
                continue
            di = (facets[i].get('date') or '')[:10]
            dj = (facets[j].get('date') or '')[:10]
            if not di or di != dj:
                continue
            if _same_event_title(facets[i], facets[j]):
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


# ---------------------------------------------------------------------------
# Assembly: collect facets from a parsed_data dict (this-run lists + the
# DB-resurfaced "coming_up" list), group them, and return bundles that carry
# everything the render/collapse + context-laddering steps need. Each facet
# keeps a back-reference (_src = (list_key, index)) so a collapse step can find
# and drop the non-representative members from the exact right list.
# ---------------------------------------------------------------------------

# (parsed_data key, facet_type, text field, date field)
_FACET_SPECS = (
    ('events',           'event',            'title',  'date'),
    ('action_items',     'action',           'task',   'deadline'),
    ('items_to_bring',   'bring',            'item',   'date_needed'),
    ('schedule_changes', 'schedule_change',  'change', 'date'),
    ('coming_up',        'event',            'title',  'start_time'),
)


def collect_facets(parsed_data, dismissed_fn=None):
    """Map every item across parsed_data's lists to a normalized facet for the
    matcher. facet_id is a back-reference 'list:index' (always unique within one
    parsed_data, so the matcher can never collide two items). The real persisted
    id and the source-email id ride alongside for the dismiss fan-out and the
    context-laddering steps. dismissed_fn(item)->bool optionally marks a facet
    dismissed (read-time aggregate; a thing is dismissed if ANY facet is)."""
    facets = []
    for key, ftype, tfield, dfield in _FACET_SPECS:
        for idx, item in enumerate(parsed_data.get(key) or []):
            if not isinstance(item, dict):
                continue
            title = (item.get(tfield) or item.get('title') or '').strip()
            date = item.get(dfield) or item.get('date') or ''
            persisted_id = (item.get('event_id') or item.get('_action_id')
                            or item.get('item_id') or '')
            facets.append({
                'facet_id': f'{key}:{idx}',
                'facet_type': ftype,
                'title': title,
                'date': (date or '')[:10],
                'kid': item.get('child') or item.get('child_name') or '',
                'thread_id': item.get('thread_id') or '',
                'event_group_id': item.get('event_group_id'),
                'dismissed': bool(dismissed_fn(item)) if dismissed_fn else False,
                'persisted_id': str(persisted_id or ''),
                'source_email_id': item.get('gmail_id') or '',
                '_src': (key, idx),
            })
    return facets


def build_canonical_bundles(parsed_data, registered_kids=frozenset(),
                            dismissed_fn=None):
    """Collect facets, group them into canonical items, and return bundles.

    Each bundle:
      {member_facets, member_ids, src_refs (list of (key,index)),
       persisted_ids, source_email_ids, dismissed, anchor_date, kid_slug,
       representative (the member facet that should render — prefer the event)}

    Pure (no DB / no I/O). The collapse + context-laddering steps consume this.
    """
    facets = collect_facets(parsed_data, dismissed_fn=dismissed_fn)
    by_id = {f['facet_id']: f for f in facets}
    groups = group_facets_into_canonical(facets, registered_kids=registered_kids)

    bundles = []
    for g in groups:
        members = [by_id[mid] for mid in g['member_ids'] if mid in by_id]
        if not members:
            continue
        # Representative: prefer an event facet (it owns the date + calendar
        # affordance), else the first member by id (deterministic).
        rep = next((m for m in members if m['facet_type'] == 'event'), members[0])
        bundles.append({
            'member_facets': members,
            'member_ids': g['member_ids'],
            'src_refs': [m['_src'] for m in members],
            'persisted_ids': sorted({m['persisted_id'] for m in members if m['persisted_id']}),
            'source_email_ids': sorted({m['source_email_id'] for m in members if m['source_email_id']}),
            'dismissed': g['dismissed'],
            'anchor_date': g['anchor_date'],
            'kid_slug': g['kid_slug'],
            'representative': rep,
        })
    return bundles


def should_resurface_dismissed(event, activity_keywords):
    """Imminence override: an IMMINENT (today/tomorrow) dismissed event is
    significant enough to resurface (un-hide) when it's a MILESTONE (recital,
    performance, celebration) OR its title names a REGISTERED ACTIVITY keyword
    (e.g. 'ballet' / 'dance' in the child's activities). An old dismiss — often
    of a noisy sender's promos — must not bury the real event happening
    tomorrow. Caller restricts to imminent + dismissed; this is the
    significance test. Un-hide only, so a false positive is a visible extra
    row, never a loss."""
    if (event.get('memory_type') or '').strip().lower() == 'milestone':
        return True
    toks = set(_normalize_event_title(event.get('title') or '').split())
    if not toks:
        return False
    for kw in (activity_keywords or []):
        nk = _normalize_event_title(str(kw or '')).strip()
        if nk and all(w in toks for w in nk.split()):
            return True
    return False


def apply_canonical_collapse(parsed_data, bundles):
    """Mutate parsed_data so each real thing renders ONCE.

    For each bundle with more than one member, keep the representative item in
    its list and remove the other members from theirs; stash on the
    representative the laddered source-email ids (so the "why" can draw on
    EVERY email about the thing, not just the last follow-up) and the member
    persisted-ids (so one Dismiss click fans out to all of them). A fully
    DISMISSED bundle removes ALL its members (dismiss the thing, in every form).

    Returns {collapsed, suppressed, members_removed, dropped_event_ids,
    dropped_action_ids}. The dropped_* lists are the persisted ids of every
    member REMOVED from parsed_data (collapsed-away non-representatives +
    every member of a suppressed thing), split by where they live in the DB so
    the caller can feed them to digest_sender's TODAY SAFETY NET — which
    re-queries pending_events / action_items for today and would otherwise
    re-inject (and thus un-collapse / un-dismiss) the very rows we removed.
    Pure dict manipulation — no DB, no I/O.
    """
    from collections import defaultdict as _dd
    to_remove = _dd(set)   # list_key -> set(indices)
    dropped_event_ids = set()    # pending_events ids (events + schedule_changes)
    dropped_action_ids = set()   # action_items ids (actions + brings)
    collapsed = suppressed = 0

    def _record_dropped(m):
        pid = m.get('persisted_id')
        if not pid:
            return
        if m.get('facet_type') in ('event', 'schedule_change'):
            dropped_event_ids.add(pid)
        else:
            dropped_action_ids.add(pid)

    for b in bundles:
        members = b['member_facets']
        if b['dismissed']:
            for m in members:
                k, i = m['_src']
                to_remove[k].add(i)
                _record_dropped(m)
            suppressed += 1
            continue
        if len(members) <= 1:
            continue
        rep = b['representative']
        rk, ri = rep['_src']
        try:
            rep_item = parsed_data[rk][ri]
        except (KeyError, IndexError, TypeError):
            continue
        rep_item['_canonical_source_email_ids'] = list(b['source_email_ids'])
        rep_item['_canonical_also_ids'] = list(b['persisted_ids'])
        rep_item['_canonical_member_count'] = len(members)
        for m in members:
            k, i = m['_src']
            if (k, i) != (rk, ri):
                to_remove[k].add(i)
                _record_dropped(m)
        collapsed += 1

    members_removed = 0
    for k, idxs in to_remove.items():
        lst = parsed_data.get(k)
        if not isinstance(lst, list):
            continue
        members_removed += sum(1 for j in range(len(lst)) if j in idxs)
        parsed_data[k] = [it for j, it in enumerate(lst) if j not in idxs]

    return {'collapsed': collapsed, 'suppressed': suppressed,
            'members_removed': members_removed,
            'dropped_event_ids': sorted(dropped_event_ids),
            'dropped_action_ids': sorted(dropped_action_ids)}
