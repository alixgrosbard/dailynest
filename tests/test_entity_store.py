"""Persistent entity store — foundation slice (SHADOW) tests.

Covers the two halves:
  * Pure resolution logic (entity_store.resolve_link / block_key) — no DB.
  * DB CRUD + the write-time linkage round trip + shadow inertness — temp_db.

The hard invariants (a wrong merge drops a real event):
  - two emails about the SAME event link to ONE entity;
  - two DISTINCT events stay two entities;
  - distinctive_conflict (different honoree/week/session/activity) BLOCKS a wrong merge;
  - the migration is idempotent;
  - shadow-populate writes ONLY to the new tables (never mutates the live row's
    rendered fields — only the dead canonical_id back-pointer).
"""

import os
import importlib

import entity_store as es
from entity_store import resolve_link, block_key


# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
def _row(title, date='2026-06-29', kid='Family', sender='office@ramapocamp.com',
         src='msg-1', activity_type='', event_id=None, item_id=None):
    r = {'title': title, 'date': date, 'start_time': date,
         'child': kid, 'child_name': kid,
         'source_sender': sender, 'source_email_id': src,
         'activity_type': activity_type}
    if event_id:
        r['event_id'] = event_id
    if item_id:
        r['item_id'] = item_id
    return r


def _ent(entity_id, title, date='2026-06-29', kids=None, org='ramapocamp.com',
         activity_type=''):
    import json
    return {'entity_id': entity_id, 'title': title, 'event_date': date,
            'org_domain': org, 'kids': json.dumps(kids or []),
            'activity_type': activity_type}


# ----------------------------------------------------------------------------
# block_key — the candidate narrower
# ----------------------------------------------------------------------------
def test_block_key_same_for_same_day_org_ignores_kid():
    """Kids are intentionally NOT in the block key, so per-kid mentions of one
    event share a block."""
    a = _row('Camp first day', kid='Jack')
    b = _row('First day reminder', kid='Lucie')
    assert block_key(a, 'event') == block_key(b, 'event')


def test_block_key_differs_on_date():
    a = _row('Camp day', date='2026-06-29')
    b = _row('Camp day', date='2026-07-01')
    assert block_key(a, 'event') != block_key(b, 'event')


def test_block_key_differs_on_org():
    a = _row('Camp day', sender='office@ramapocamp.com')
    b = _row('Camp day', sender='info@hamptoncamp.com')
    assert block_key(a, 'event') != block_key(b, 'event')


def test_block_key_undated_rows_share_a_block():
    a = _row('Field trip', date='')
    b = _row('Field trip', date='')
    assert 'undated' in block_key(a, 'event')
    assert block_key(a, 'event') == block_key(b, 'event')


# ----------------------------------------------------------------------------
# resolve_link — same event links, distinct events don't, conflicts block
# ----------------------------------------------------------------------------
def test_two_mentions_of_same_event_link_to_one_entity():
    """Two emails about the same camp first day resolve to the existing entity."""
    existing = _ent('ent-1', 'Camp first day', kids=['Jack'])
    incoming = _row("Jack's first day at camp", kid='Jack')
    assert resolve_link(incoming, [existing], 'event') == 'ent-1'


def test_two_distinct_events_stay_two_entities():
    """A different real event on the SAME day/org does NOT link — returns None
    (caller creates a new entity)."""
    existing = _ent('ent-1', 'Parent orientation', kids=['Jack'])
    incoming = _row('Pizza lunch fundraiser', kid='Jack')
    # Different distinctive tokens, no title overlap -> not the same event.
    assert resolve_link(incoming, [existing], 'event') is None


def test_distinctive_conflict_blocks_wrong_merge_honoree():
    """Two different birthday parties same day, same family label, must NOT
    merge — the Gabe/Celina drop the guard exists to prevent."""
    existing = _ent('ent-1', "Gabe's Birthday Party", kids=[])
    incoming = _row("Celina's Birthday Party", kid='Family')
    assert resolve_link(incoming, [existing], 'event') is None


def test_distinctive_conflict_blocks_week_number_mismatch():
    existing = _ent('ent-1', 'Camp Week 1 Red White Blue Day')
    incoming = _row('Camp Week 8 Green Out Day')
    assert resolve_link(incoming, [existing], 'event') is None


def test_distinctive_conflict_blocks_different_activity_camp():
    existing = _ent('ent-1', 'Summer Art Camp')
    incoming = _row('Summer Sports Camp')
    assert resolve_link(incoming, [existing], 'event') is None


def test_per_kid_rows_of_one_camp_first_day_link():
    """'Jack's first day' (entity) + a 'Lucie' first-day mention at the same camp
    on the same day are the SAME event (kid-stripped). Kids are not a block
    dimension and not a hard veto, so the camp branch's kid-stripped match links
    them onto one entity."""
    existing = _ent('ent-1', 'Camp first day', kids=['Jack'])
    incoming = _row("Camp first day", kid='Lucie')
    assert resolve_link(incoming, [existing], 'event') == 'ent-1'


def test_no_candidates_returns_none():
    assert resolve_link(_row('Anything'), [], 'event') is None


def test_store_is_stricter_than_legacy_camp_branch():
    """Three different same-day camp facets (bus / lunch / cookout) share only
    the camp NAME, which is stripped. The legacy camp same-day branch merges them
    all; the entity store must keep them distinct (no shared identity token), so
    none links to the others."""
    bus = _ent('ent-bus', 'Ramapo bus pickup schedule')
    lunch = _row('Ramapo lunch menu posted', kid='Lucie')
    cookout = _row('Ramapo final cookout', kid='Jack')
    assert resolve_link(lunch, [bus], 'event') is None
    assert resolve_link(cookout, [bus], 'event') is None


# ----------------------------------------------------------------------------
# Shadow gate
# ----------------------------------------------------------------------------
def test_shadow_disabled_by_default(monkeypatch):
    monkeypatch.delenv('ENTITY_STORE_SHADOW', raising=False)
    assert es.shadow_enabled('alixgrosbard@gmail.com') is False


def test_shadow_enabled_when_flag_on(monkeypatch):
    monkeypatch.setenv('ENTITY_STORE_SHADOW', '1')
    monkeypatch.delenv('ENTITY_STORE_SHADOW_ALLOWLIST', raising=False)
    assert es.shadow_enabled('anyone@example.com') is True


def test_shadow_allowlist_scopes_to_one_inbox(monkeypatch):
    monkeypatch.setenv('ENTITY_STORE_SHADOW', '1')
    monkeypatch.setenv('ENTITY_STORE_SHADOW_ALLOWLIST', 'alixgrosbard@gmail.com')
    assert es.shadow_enabled('alixgrosbard@gmail.com') is True
    assert es.shadow_enabled('someone.else@example.com') is False


# ----------------------------------------------------------------------------
# DB CRUD + migration idempotence + write-time round trip
# ----------------------------------------------------------------------------
def test_migration_is_idempotent(temp_dir):
    """Re-initializing the DB twice must not error and must keep one table."""
    from database import Database
    path = os.path.join(temp_dir, 'idem.db')
    db1 = Database(db_path=path)
    db1._init_db()   # run the inline migration a second time on the same file
    db2 = Database(db_path=path)   # third init via a fresh handle
    import sqlite3
    with sqlite3.connect(path) as conn:
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name IN ('event_entities','entity_links')")
        names = sorted(r[0] for r in cur.fetchall())
    assert names == ['entity_links', 'event_entities']


def test_create_and_accumulate_entity(temp_db):
    eid = temp_db.create_entity(
        user_id='u1', title='Camp first day', entity_kind='event',
        event_date='2026-06-29', org_domain='ramapocamp.com', kids=['Jack'],
        block_key='event|2026-06-29|ramapocamp.com|jack',
        source_email_ids=['m1'])
    temp_db.accumulate_entity(
        eid, title="Jack's first day at Ramapo Camp",
        kids=['Lucie'], source_email_ids=['m2'])
    ents = temp_db.get_entities_for_user('u1', entity_kind='event')
    assert len(ents) == 1
    e = ents[0]
    import json
    assert e['mention_count'] == 2
    assert sorted(json.loads(e['kids'])) == ['Jack', 'Lucie']
    assert sorted(json.loads(e['source_email_ids'])) == ['m1', 'm2']
    # Richest title kept.
    assert e['title'] == "Jack's first day at Ramapo Camp"


def test_link_writes_only_new_tables_and_canonical_id(temp_db):
    """Shadow inertness: linking writes entity_links + canonical_id, and leaves
    every RENDERED field of the source row untouched."""
    # Seed a real pending_events row through the normal write path.
    ev_id = temp_db.add_pending_event(
        event_id='ev-shadow-1', title='Camp first day',
        start_time='2026-06-29', child_name='Jack',
        source_email_id='m1', source_sender='office@ramapocamp.com',
        user_id='u1')
    eid = temp_db.create_entity(
        user_id='u1', title='Camp first day', entity_kind='event',
        event_date='2026-06-29', org_domain='ramapocamp.com', kids=['Jack'],
        block_key='bk', source_email_ids=['m1'])

    import sqlite3
    with sqlite3.connect(temp_db.db_path) as conn:
        conn.row_factory = sqlite3.Row
        before = dict(conn.execute(
            "SELECT * FROM pending_events WHERE event_id=?", (ev_id,)).fetchone())

    created = temp_db.link_item_to_entity(eid, 'u1', 'event', ev_id)
    assert created is True
    # Idempotent: linking again returns False (already linked).
    assert temp_db.link_item_to_entity(eid, 'u1', 'event', ev_id) is False

    with sqlite3.connect(temp_db.db_path) as conn:
        conn.row_factory = sqlite3.Row
        after = dict(conn.execute(
            "SELECT * FROM pending_events WHERE event_id=?", (ev_id,)).fetchone())
        link = conn.execute(
            "SELECT * FROM entity_links WHERE item_id=?", (ev_id,)).fetchone()

    assert link is not None and link['entity_id'] == eid
    # canonical_id is the ONLY column that changed.
    assert after['canonical_id'] == eid
    for col in before.keys():
        if col == 'canonical_id':
            continue
        assert before[col] == after[col], f"shadow mutated live column {col!r}"


def test_link_run_creates_then_merges(temp_db):
    """End to end: two persisted DB rows the live add_pending_event dedup KEEPS
    separate (same camp + same day + a SHARED identity token but low overall
    overlap, so the same-date fuzzy dedup never fires) link to ONE entity, while a
    genuinely different same-day camp event stays its own entity. This is the
    persistent store's value over the per-row dedup, and it demonstrates the
    store is STRICTER than the legacy camp same-day branch (which would have
    collapsed all three)."""
    # Two per-kid emails about Pajama Day at one camp on one day. Low overall
    # title overlap (DB dedup misses), but both name "Pajama Day costume" -> same
    # facet (containment of the shorter identity is high).
    same_a = temp_db.add_pending_event(
        event_id='e1', title='Pajama Day costume details', start_time='2026-06-29',
        child_name='Jack', source_email_id='m1',
        source_sender='office@ramapocamp.com', user_id='u1', activity_type='camp')
    same_b = temp_db.add_pending_event(
        event_id='e2', title='Pajama costume parade for campers', start_time='2026-06-29',
        child_name='Lucie', source_email_id='m2',
        source_sender='office@ramapocamp.com', user_id='u1', activity_type='camp')
    # A genuinely different camp event same day -> must NOT merge (the legacy
    # camp branch would have swallowed it; the store's positive-identity rule
    # keeps it separate).
    diff = temp_db.add_pending_event(
        event_id='e3', title='Pizza lunch fundraiser', start_time='2026-06-29',
        child_name='Jack', source_email_id='m3',
        source_sender='office@ramapocamp.com', user_id='u1', activity_type='camp')
    assert len({same_a, same_b, diff}) == 3

    rows = [
        _row('Pajama Day costume details', kid='Jack', src='m1', event_id=same_a,
             activity_type='camp'),
        _row('Pajama costume parade for campers', kid='Lucie', src='m2',
             event_id=same_b, activity_type='camp'),
        _row('Pizza lunch fundraiser', kid='Jack', src='m3', event_id=diff,
             activity_type='camp'),
    ]
    summary = es.link_run_to_entities(temp_db, 'u1', rows, kind='event')
    assert summary['rows_seen'] == 3
    assert summary['rows_linked'] == 3
    ents = temp_db.get_entities_for_user('u1', entity_kind='event')
    # 2 entities: {pajama day x2 per-kid}, {pizza lunch}.
    assert summary['entities_created'] == 2
    assert len(ents) == 2
    sizes = sorted(len(temp_db.get_links_for_entity(e['entity_id'])) for e in ents)
    assert sizes == [1, 2]


# ============================================================================
# FIX 1 — KID-OVERLAP CHECK
# Different specific kids + NO shared distinctive token -> two entities.
# Per-kid mentions of ONE shared event -> still merge.
# ============================================================================
def test_kid_overlap_different_kids_generic_title_do_not_merge():
    """Jack's dentist vs Lucie's dentist, same day, same org, GENERIC title (the
    only shared token, 'dentist', is a weak-identity activity noun) -> DIFFERENT
    per-kid events -> must NOT merge. The cardinal negative case: two kids each
    have their own dentist appointment, not one shared event."""
    existing = _ent('ent-1', "Jack's dentist appointment", kids=['Jack'],
                    org='dentaloffice.com')
    incoming = _row("Lucie's dentist appointment", kid='Lucie',
                    sender='hi@dentaloffice.com')
    assert resolve_link(incoming, [existing], 'event') is None


def test_kid_overlap_per_kid_first_day_shared_token_merges():
    """Jack's Camp Ramapo first day vs Lucie's Camp Ramapo first day -> the
    kid-stripped titles share the distinctive token 'first' (and 'ramapo' is the
    org name, stripped) -> ONE entity (union kids). Different kids do NOT block
    when a shared distinctive token confirms a shared event."""
    existing = _ent('ent-1', "Jack's Ramapo first day", kids=['Jack'])
    incoming = _row("Lucie's Ramapo first day", kid='Lucie')
    assert resolve_link(incoming, [existing], 'event') == 'ent-1'


def test_kid_overlap_family_side_never_blocks_per_kid_merge():
    """A Family-labeled entity + a per-kid row of the same event still merge:
    _kid_compatible treats Family as compatible, so the kid gate never fires."""
    existing = _ent('ent-1', 'Camp first day', kids=[])  # Family
    incoming = _row('Camp first day', kid='Jack')
    assert resolve_link(incoming, [existing], 'event') == 'ent-1'


def test_kid_overlap_same_kid_generic_title_still_merges():
    """Same kid both sides, generic title -> the kid gate does not fire (kids
    overlap), so _same_event's own same-slot logic decides -> merge."""
    existing = _ent('ent-1', 'Dentist appointment', kids=['Jack'],
                    org='dentaloffice.com')
    incoming = _row('Dentist appointment', kid='Jack', sender='hi@dentaloffice.com')
    assert resolve_link(incoming, [existing], 'event') == 'ent-1'


def test_kid_overlap_different_kids_distinct_activities_do_not_merge():
    """Jack's soccer vs Lucie's piano, same day/org, different kids AND different
    distinctive tokens -> two entities (both the kid gate and the disjoint-token
    gate would block; either is sufficient)."""
    existing = _ent('ent-1', 'Soccer practice', kids=['Jack'], org='ymca.org')
    incoming = _row('Piano lesson', kid='Lucie', sender='info@ymca.org')
    assert resolve_link(incoming, [existing], 'event') is None


# ============================================================================
# FIX 2 — RESCHEDULE MOVED-TO RE-LINK
# A reschedule row (new date) re-links to the original entity + updates the date;
# a non-reschedule new-date row spawns a new entity.
# ============================================================================
def test_resolve_moved_to_relinks_on_reschedule_signal():
    """An entity dated 6/29; an incoming row dated 7/02 whose SUBJECT says
    'Rescheduled' + same org + shared distinctive token -> re-links to it."""
    existing = _ent('ent-1', 'Spring Recital', date='2026-06-29', kids=['Jack'],
                    org='dancestudio.com')
    incoming = _row('Spring Recital', date='2026-07-02', kid='Jack',
                    sender='info@dancestudio.com')
    incoming['source_subject'] = 'Rescheduled: Spring Recital moved to July 2'
    assert es.resolve_moved_to(incoming, [existing]) == 'ent-1'


def test_resolve_moved_to_none_without_reschedule_signal():
    """SAME row but NO reschedule signal -> no cross-block re-link (returns None
    -> the caller creates a new entity on the new date, the safe default)."""
    existing = _ent('ent-1', 'Spring Recital', date='2026-06-29', kids=['Jack'],
                    org='dancestudio.com')
    incoming = _row('Spring Recital', date='2026-07-02', kid='Jack',
                    sender='info@dancestudio.com')
    incoming['source_subject'] = 'Reminder: Spring Recital'
    assert es.resolve_moved_to(incoming, [existing]) is None


def test_resolve_moved_to_ambiguous_match_returns_none():
    """Two candidate entities share the org + distinctive token -> ambiguous ->
    None (never guess which one moved)."""
    e1 = _ent('ent-1', 'Spring Recital', date='2026-06-20', org='dancestudio.com')
    e2 = _ent('ent-2', 'Spring Recital', date='2026-06-29', org='dancestudio.com')
    incoming = _row('Spring Recital', date='2026-07-02',
                    sender='info@dancestudio.com')
    incoming['source_subject'] = 'Rescheduled: new date'
    assert es.resolve_moved_to(incoming, [e1, e2]) is None


def test_resolve_moved_to_distinct_activity_does_not_relink():
    """A reschedule signal does NOT let a moved 'Piano lesson' re-link onto a
    'Soccer practice' entity — no shared distinctive token -> None."""
    existing = _ent('ent-1', 'Soccer practice', date='2026-06-29',
                    org='ymca.org')
    incoming = _row('Piano lesson', date='2026-07-02', sender='info@ymca.org')
    incoming['source_subject'] = 'Rescheduled to July 2'
    assert es.resolve_moved_to(incoming, [existing]) is None


def test_resolve_moved_to_honoree_conflict_blocks_relink():
    """A reschedule of Gabe's party never re-links onto Celina's party entity
    (distinctive_conflict honoree veto applies in the moved-to path too)."""
    existing = _ent('ent-1', "Celina's Birthday Party", date='2026-06-29',
                    org='evite.com')
    incoming = _row("Gabe's Birthday Party", date='2026-07-02',
                    sender='party@evite.com')
    incoming['source_subject'] = 'Rescheduled: new date'
    assert es.resolve_moved_to(incoming, [existing]) is None


def test_link_run_reschedule_updates_entity_date(temp_db):
    """End to end through the DB: an original event entity is created, then a
    reschedule row on a NEW date re-links to it (no duplicate) and the entity's
    event_date is UPDATED to the new day with provenance."""
    orig_id = temp_db.add_pending_event(
        event_id='e1', title='Spring Recital', start_time='2026-06-29',
        child_name='Jack', source_email_id='m1',
        source_sender='info@dancestudio.com', user_id='u1')
    moved_id = temp_db.add_pending_event(
        event_id='e2', title='Spring Recital', start_time='2026-07-02',
        child_name='Jack', source_email_id='m2',
        source_sender='info@dancestudio.com', user_id='u1')
    assert orig_id != moved_id

    # First pass: the original.
    es.link_run_to_entities(
        temp_db, 'u1',
        [_row('Spring Recital', date='2026-06-29', kid='Jack',
              sender='info@dancestudio.com', src='m1', event_id=orig_id)],
        kind='event')
    # Second pass: the reschedule row (new date, moved-to subject).
    moved_row = _row('Spring Recital', date='2026-07-02', kid='Jack',
                     sender='info@dancestudio.com', src='m2', event_id=moved_id)
    moved_row['source_subject'] = 'Rescheduled: Spring Recital moved to July 2'
    summary = es.link_run_to_entities(temp_db, 'u1', [moved_row], kind='event')

    ents = temp_db.get_entities_for_user('u1', entity_kind='event')
    assert len(ents) == 1, 'reschedule must re-link, not spawn a duplicate'
    assert summary['rows_moved'] == 1
    e = ents[0]
    assert (e['event_date'] or '')[:10] == '2026-07-02', 'date moved forward'
    import json
    assert 'm2' in json.loads(e['source_email_ids'])  # provenance recorded
    # The new date is now in the entity's block_key so future rows land on it.
    assert '2026-07-02' in (e['block_key'] or '')


def test_link_run_non_reschedule_new_date_spawns_new_entity(temp_db):
    """A new-date row WITHOUT a reschedule signal must create a SECOND entity
    (two genuine events) — the conservative default."""
    a = temp_db.add_pending_event(
        event_id='e1', title='Spring Recital', start_time='2026-06-29',
        child_name='Jack', source_email_id='m1',
        source_sender='info@dancestudio.com', user_id='u1')
    b = temp_db.add_pending_event(
        event_id='e2', title='Spring Recital', start_time='2026-07-02',
        child_name='Jack', source_email_id='m2',
        source_sender='info@dancestudio.com', user_id='u1')
    es.link_run_to_entities(
        temp_db, 'u1',
        [_row('Spring Recital', date='2026-06-29', kid='Jack',
              sender='info@dancestudio.com', src='m1', event_id=a)],
        kind='event')
    # No source_subject reschedule signal on the second row.
    es.link_run_to_entities(
        temp_db, 'u1',
        [_row('Spring Recital', date='2026-07-02', kid='Jack',
              sender='info@dancestudio.com', src='m2', event_id=b)],
        kind='event')
    ents = temp_db.get_entities_for_user('u1', entity_kind='event')
    assert len(ents) == 2


# ============================================================================
# FIX 3 — SAME-ORG-DIFFERENT-DOMAIN
# One camp on two domains -> one identity (one block). Different camps stay two.
# ============================================================================
def test_org_identity_same_camp_two_domains_collapse():
    """office@ramapocamp.com and noreply@ramapo.campminder.com both -> the same
    org identity (campminder is a generic platform word, not the org name)."""
    a = es.org_identity({'source_sender': 'office@ramapocamp.com'})
    b = es.org_identity({'source_sender': 'noreply@ramapo.campminder.com'})
    assert a == b == 'org:ramapo'


def test_org_identity_different_camps_stay_separate():
    """Camp Ramapo vs Camp Ramaquois must NOT collapse — a shared GENERIC token
    ('camp') is not enough; the distinctive tokens differ."""
    a = es.org_identity({'source_sender': 'office@ramapocamp.com'})
    b = es.org_identity({'source_sender': 'info@ramaquois.com'})
    assert a != b


def test_org_identity_generic_only_domain_falls_back_to_raw_domain():
    """A domain whose only tokens are generic ('summercamp.com' -> camp/summer)
    has no distinctive token, so it falls back to the raw domain — two different
    generic-named orgs never collapse."""
    assert es.org_identity({'source_sender': 'x@summercamp.com'}) == \
        'dom:summercamp.com'


def test_org_identity_uses_registered_camp_name():
    """When the family registered 'Ramapo Day Camp', the distinctive token
    'ramapo' anchors both domains even though one is a bare campminder subdomain."""
    kids = [{'camp': 'Ramapo Day Camp', 'school': 'Brownstone School'}]
    a = es.org_identity({'source_sender': 'office@ramapocamp.com'}, kids)
    b = es.org_identity({'source_sender': 'noreply@ramapo.campminder.com'}, kids)
    assert a == b == 'org:ramapo'


def test_block_key_collapses_same_camp_two_domains():
    """Two same-day rows from the one camp's two domains share a block_key."""
    a = _row('Camp first day', sender='office@ramapocamp.com')
    b = _row('Camp first day', sender='noreply@ramapo.campminder.com')
    assert block_key(a, 'event') == block_key(b, 'event')


def test_block_key_keeps_ramaquois_separate_from_ramapo():
    """Guard: Ramapo and Ramaquois same-day rows do NOT share a block_key."""
    a = _row('Camp first day', sender='office@ramapocamp.com')
    b = _row('Camp first day', sender='info@ramaquois.com')
    assert block_key(a, 'event') != block_key(b, 'event')


def test_link_run_same_camp_two_domains_one_entity(temp_db):
    """End to end: two same-event rows from one camp's two domains link to ONE
    entity (domain-only blocking would have split them)."""
    a = temp_db.add_pending_event(
        event_id='e1', title='Camp first day', start_time='2026-06-29',
        child_name='Jack', source_email_id='m1',
        source_sender='office@ramapocamp.com', user_id='u1', activity_type='camp')
    b = temp_db.add_pending_event(
        event_id='e2', title='Camp first day', start_time='2026-06-29',
        child_name='Lucie', source_email_id='m2',
        source_sender='noreply@ramapo.campminder.com', user_id='u1',
        activity_type='camp')
    rows = [
        _row('Camp first day', kid='Jack', src='m1', event_id=a,
             sender='office@ramapocamp.com', activity_type='camp'),
        _row('Camp first day', kid='Lucie', src='m2', event_id=b,
             sender='noreply@ramapo.campminder.com', activity_type='camp'),
    ]
    es.link_run_to_entities(temp_db, 'u1', rows, kind='event')
    ents = temp_db.get_entities_for_user('u1', entity_kind='event')
    assert len(ents) == 1


def test_link_run_different_camps_two_entities(temp_db):
    """Guard: Ramapo and Ramaquois same-day rows stay TWO entities."""
    a = temp_db.add_pending_event(
        event_id='e1', title='Camp first day', start_time='2026-06-29',
        child_name='Jack', source_email_id='m1',
        source_sender='office@ramapocamp.com', user_id='u1', activity_type='camp')
    b = temp_db.add_pending_event(
        event_id='e2', title='Camp first day', start_time='2026-06-29',
        child_name='Jack', source_email_id='m2',
        source_sender='info@ramaquois.com', user_id='u1', activity_type='camp')
    rows = [
        _row('Camp first day', kid='Jack', src='m1', event_id=a,
             sender='office@ramapocamp.com', activity_type='camp'),
        _row('Camp first day', kid='Jack', src='m2', event_id=b,
             sender='info@ramaquois.com', activity_type='camp'),
    ]
    es.link_run_to_entities(temp_db, 'u1', rows, kind='event')
    ents = temp_db.get_entities_for_user('u1', entity_kind='event')
    assert len(ents) == 2


# ============================================================================
# READ-ONLY DRY-RUN VALIDATOR — must PERSIST NOTHING.
# ============================================================================
def test_dry_run_compare_persists_nothing(temp_db):
    """dry_run_compare reads rows and resolves them in memory but writes no
    entity rows and no entity_links, and mutates no live row (canonical_id stays
    NULL). Uses two rows the LIVE add_pending_event dedup keeps separate (low
    title overlap) but the entity resolver merges (shared 'Pajama Day costume'
    facet, same camp across two domains)."""
    ev = temp_db.add_pending_event(
        event_id='e1', title='Pajama Day costume details', start_time='2026-06-29',
        child_name='Jack', source_email_id='m1',
        source_sender='office@ramapocamp.com', user_id='u1', activity_type='camp')
    temp_db.add_pending_event(
        event_id='e2', title='Pajama costume parade for campers', start_time='2026-06-29',
        child_name='Lucie', source_email_id='m2',
        source_sender='noreply@ramapo.campminder.com', user_id='u1',
        activity_type='camp')

    report = es.dry_run_compare(temp_db, 'u1')

    # Report shape + the merge is visible.
    assert report['event']['source_rows'] == 2
    assert report['event']['would_be_entities'] == 1
    assert report['event']['rows_collapsed'] == 1
    assert len(report['event']['merges']) == 1

    # NOTHING persisted.
    assert temp_db.get_entities_for_user('u1', entity_kind='event') == []
    import sqlite3
    with sqlite3.connect(temp_db.db_path) as conn:
        n_links = conn.execute('SELECT COUNT(*) FROM entity_links').fetchone()[0]
        canon = conn.execute(
            'SELECT canonical_id FROM pending_events WHERE event_id=?',
            (ev,)).fetchone()[0]
    assert n_links == 0
    assert canon is None


def test_dry_run_compare_reports_separate_rows(temp_db):
    """Two genuinely different events show up as two would-be entities, both in
    'stayed_separate' (no merge proposed)."""
    temp_db.add_pending_event(
        event_id='e1', title='Parent orientation', start_time='2026-06-29',
        child_name='Jack', source_email_id='m1',
        source_sender='office@ramapocamp.com', user_id='u1')
    temp_db.add_pending_event(
        event_id='e2', title='Pizza lunch fundraiser', start_time='2026-06-29',
        child_name='Jack', source_email_id='m2',
        source_sender='office@ramapocamp.com', user_id='u1')
    report = es.dry_run_compare(temp_db, 'u1')
    assert report['event']['would_be_entities'] == 2
    assert report['event']['merges'] == []
    assert len(report['event']['stayed_separate']) == 2


# ============================================================================
# FIX 4 — ACTIONS over-merge on action|undated|noorg
# A task is its own thing unless essentially the same sentence (founder
# 2026-06-22). The dry-run caught a dozen unrelated to-dos with no resolvable
# org collapsing onto ONE entity via a loose title overlap.
# ============================================================================
def _act(title, kid='Family', sender='', date='', item_id=None, src='msg-a'):
    r = {'title': title, 'task': title, 'date': date, 'start_time': date,
         'child': kid, 'child_name': kid, 'source_sender': sender,
         'source_email_id': src, 'activity_type': ''}
    if item_id:
        r['item_id'] = item_id
    return r


def _act_ent(entity_id, title, kids=None, org='', date=None):
    import json
    return {'entity_id': entity_id, 'title': title, 'event_date': date,
            'org_domain': org, 'kids': json.dumps(kids or []),
            'activity_type': ''}


def test_actions_undated_noorg_distinct_tasks_do_not_merge():
    """The cardinal action over-merge: two unrelated to-dos with no date and no
    resolvable org must NOT collapse just because they share a generic block."""
    existing = _act_ent('a-1', 'Submit the medical form')
    incoming = _act('Pay the camp deposit')
    assert resolve_link(incoming, [existing], 'action') is None


def test_actions_same_org_different_tasks_do_not_merge():
    """Even WITHIN one camp (a real shared org), two DIFFERENT tasks stay two
    tasks — org identity narrows the block but never licenses a merge alone."""
    existing = _act_ent('a-1', 'Submit medical form', org='ramapocamp.com')
    incoming = _act('Pay tuition balance', sender='office@ramapocamp.com')
    assert resolve_link(incoming, [existing], 'action') is None


def test_actions_identical_task_resent_merges():
    """A literal duplicate to-do (the same sentence, re-sent) collapses to one."""
    existing = _act_ent('a-1', 'Sign the permission slip', org='ramapocamp.com')
    incoming = _act('Sign the permission slip', sender='office@ramapocamp.com')
    assert resolve_link(incoming, [existing], 'action') == 'a-1'


def test_actions_near_identical_wording_merges():
    """Near-identical wording (>=2 shared distinctive tokens, high overlap) is the
    same task — a reworded follow-up about the SAME to-do."""
    existing = _act_ent('a-1', 'Return the field trip permission slip',
                        org='ramapocamp.com')
    incoming = _act('Return field trip permission slip',
                    sender='office@ramapocamp.com')
    assert resolve_link(incoming, [existing], 'action') == 'a-1'


def test_actions_single_shared_generic_word_does_not_merge():
    """One shared distinctive token is not enough unless the identities are
    identical — 'Carpool signup' and 'Carpool schedule' are two tasks."""
    existing = _act_ent('a-1', 'Carpool signup', org='ramapocamp.com')
    incoming = _act('Carpool schedule', sender='office@ramapocamp.com')
    assert resolve_link(incoming, [existing], 'action') is None


def test_actions_chain_does_not_form_megaentity():
    """Regression for the dry-run catastrophe: a pile of distinct undated/no-org
    tasks resolved in sequence yields one entity EACH, never a single fused
    entity. Mirrors the NYC Elite / Ramaquois / Vega / Ramapo collapse."""
    titles = [
        'Submit the Magnus medical forms',
        'Send medication to camp',
        'Pay the Ramaquois deposit',
        'Order new cleats',
        'RSVP to the end of season party',
        'Complete the NYC Elite tryout registration',
    ]
    rows = [_act(t, item_id=f'i{n}') for n, t in enumerate(titles)]
    entities = es._resolve_in_memory(rows, 'action', None, None)
    assert len(entities) == len(titles), \
        'every distinct task must be its own entity (no mega-merge)'


# ============================================================================
# PHASE 1 — WRITE-HOOK / PERSISTED == DRY-RUN invariant
# The /admin/entity-store/compare cross-check rests on this: the persisted
# partition (built by link_run_to_entities) matches the in-memory dry-run when
# rows are resolved in the same batch.
# ============================================================================
def test_persisted_partition_matches_dry_run(temp_db):
    """Persist a batch via the write path, then the read-only dry-run over the
    same live rows must produce the SAME grouping: same entity count, and the
    persisted canonical_id partition equals the dry-run partition."""
    specs = [
        ('e1', 'Pajama Day costume details', 'Jack', 'office@ramapocamp.com'),
        ('e2', 'Pajama costume parade for campers', 'Lucie',
         'noreply@ramapo.campminder.com'),
        ('e3', 'Pizza lunch fundraiser', 'Jack', 'office@ramapocamp.com'),
        ('e4', 'Parent orientation night', 'Jack', 'office@ramapocamp.com'),
    ]
    rows = []
    for eid, title, kid, sender in specs:
        temp_db.add_pending_event(
            event_id=eid, title=title, start_time='2026-06-29', child_name=kid,
            source_email_id='m' + eid, source_sender=sender, user_id='u1',
            activity_type='camp')
        rows.append(_row(title, kid=kid, src='m' + eid, event_id=eid,
                         sender=sender, activity_type='camp'))

    # WRITE PATH: persist the batch.
    es.link_run_to_entities(temp_db, 'u1', rows, kind='event')

    # Persisted partition: row event_id -> canonical_id.
    import sqlite3
    with sqlite3.connect(temp_db.db_path) as conn:
        conn.row_factory = sqlite3.Row
        persisted = {r['event_id']: r['canonical_id'] for r in conn.execute(
            "SELECT event_id, canonical_id FROM pending_events WHERE user_id='u1'")}

    # DRY-RUN partition over the same live rows.
    report = es.dry_run_compare(temp_db, 'u1')['event']

    # Same number of entities both ways.
    n_persisted = len(set(persisted.values()))
    assert n_persisted == report['would_be_entities']

    # Build the dry-run partition (event_id -> group) from member labels.
    dr_group, gi = {}, 0
    for m in report['merges']:
        for lbl in m['members']:
            dr_group[lbl.split(' | ')[0].strip()] = f'g{gi}'
        gi += 1
    for lbl in report['stayed_separate']:
        dr_group[lbl.split(' | ')[0].strip()] = f'g{gi}'
        gi += 1

    # The two partitions must induce the same grouping: two rows share a
    # canonical_id iff they share a dry-run group.
    ids = list(persisted)
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = ids[i], ids[j]
            same_persisted = persisted[a] == persisted[b]
            same_dryrun = dr_group.get(a) == dr_group.get(b)
            assert same_persisted == same_dryrun, (
                f'partition mismatch for {a},{b}: '
                f'persisted={same_persisted} dryrun={same_dryrun}')
    # And the Pajama pair specifically collapsed; the two distinct events did not.
    assert persisted['e1'] == persisted['e2']
    assert persisted['e3'] != persisted['e1']
    assert persisted['e4'] != persisted['e1']


# ============================================================================
# FIX 5 — CAMP CLUSTER PREDICTABILITY
# A bare "first day" placeholder must never swallow a distinct-logistics row;
# distinct same-day-same-camp facets each stay their own entity (predictable).
# ============================================================================
def test_camp_placeholder_never_swallows_logistics_row():
    """The 6/29 non-determinism (founder 2026-06-22): a 'First day of camp'
    placeholder (no instance identity) must NOT absorb a distinct-logistics row
    ('bus pickup', 'packing list'). They are different entities, predictably."""
    first_day = _ent('ent-1', 'First day of camp')
    bus = _row('Bus pickup 8am at the JCC')
    packing = _row('Packing list: 2 towels, sunscreen, water bottle')
    assert resolve_link(bus, [first_day], 'event') is None
    assert resolve_link(packing, [first_day], 'event') is None


def test_camp_distinct_logistics_stay_separate():
    """Two distinct same-day same-camp logistics rows (bus vs packing) never
    fold — the generic word 'camp' is stripped, so they share no instance token."""
    bus = _ent('ent-1', 'Camp bus pickup schedule')
    packing = _row('Camp packing list and what to bring')
    assert resolve_link(packing, [bus], 'event') is None


def test_camp_first_day_prefixed_logistics_do_not_fold():
    """The exact founder case (2026-06-22): the parser prefixes SOME logistics
    rows with 'First day of camp - ...' and not others. A prefixed
    'First day of camp - Ziploc bag, change of clothes' must NOT fold into the
    bare 'First day of camp' event just because both say 'first day' — the
    sequence markers carry no instance identity. The Ziploc row keeps its own
    logistics identity and stays a separate entity, the SAME outcome as the
    un-prefixed '2 towels packing list' and 'bus pickup' rows. Consistency."""
    first_day = _ent('ent-1', 'First day of camp', kids=['Jack'])
    ziploc = _row('First day of camp - Ziploc bag, change of clothes', kid='Jack')
    bus = _row('First day of camp - bus pickup at 8am', kid='Jack')
    assert resolve_link(ziploc, [first_day], 'event') is None
    assert resolve_link(bus, [first_day], 'event') is None
    # And the two prefixed-but-distinct logistics rows don't fold into each other.
    assert resolve_link(bus, [_ent('ent-2',
                                   'First day of camp - Ziploc bag')], 'event') is None


_KIDS = [{'name': 'Jack'}, {'name': 'Lucie'}]


def test_camp_multikid_title_not_welded_by_unstripped_kid_name():
    """The real dry-run bug (2026-06-22): a bus-stop row tagged Jack and a
    label-belongings row tagged Family both literally mention 'Jack and Lucie' in
    the title. With only the two rows' kids stripped, 'lucie' survived as a FALSE
    shared-identity token and welded the two unrelated rows. Passing the full kid
    roster strips every kid name, so the identities are disjoint and they split."""
    bus = _ent('ent-1',
               "Be at 79th St. & Columbus 8:00 AM for Jack and Lucie's bus pickup (Bus #13)",
               kids=['Jack'])
    label = _row("Label all of Jack's and Lucie's camp belongings before first day",
                 kid='Family')
    assert resolve_link(label, [bus], 'event', _KIDS, None) is None


def test_camp_long_instructions_sharing_filler_do_not_weld():
    """Two distinct long first-day instructions that share only incidental common
    words ('send', 'clothes') must NOT weld — containment of the shorter identity
    is below the threshold. Predictable: bring-a-Ziploc and wear-a-bathing-suit
    are two facets, not one."""
    ziploc = _ent('ent-1',
                  'Send child to camp on first day with 1 large labeled Ziploc bag filled with a full change of clothes',
                  kids=['Lucie'])
    swim = _row('Send child to camp wearing a bathing suit under their clothes ready for their first swim on the first day',
                kid='Lucie')
    assert resolve_link(swim, [ziploc], 'event', _KIDS, None) is None


def test_camp_two_facets_sharing_quantifier_plus_one_word_do_not_weld():
    """A terse 'Label ALL belongings before first day' and a long 'carry
    belongings ALL summer in the backpack' must NOT weld: their only common
    tokens are the quantifier 'all' (pure filler) and the content word
    'belongings'. Stripping the quantifier drops containment below the floor —
    two distinct first-day prep facets, predictably separate."""
    label = _ent('ent-1', "Label all of Jack's and Lucie's camp belongings before first day",
                 kids=['Lucie'])
    backpack = _row("Ensure child's backpack (provided by Ramapo) is used all summer to carry belongings to and from camp",
                    kid='Lucie')
    assert resolve_link(backpack, [label], 'event', _KIDS, None) is None


def test_camp_approved_realdata_merges_preserved():
    """The merges the founder approved on real data stay merged under the
    containment rule: per-kid 'Camp Closed', a Magic Show described twice, and the
    prescription-med restatements (which chain through the richest phrasing)."""
    closed_ent = _ent('ent-1', 'Camp Closed (July 4th observed)',
                       date='2026-07-03', kids=['Lucie'])
    closed_row = _row('Camp Closed (No Camp Day)', date='2026-07-03', kid='Jack')
    assert resolve_link(closed_row, [closed_ent], 'event', _KIDS, None) == 'ent-1'

    magic_ent = _ent('ent-2', 'Magic Show (Week 5)', date='2026-07-29',
                      kids=['Lucie'])
    magic_row = _row('Ramapo Camp Magic Show', date='2026-07-29', kid='Lucie')
    assert resolve_link(magic_row, [magic_ent], 'event', _KIDS, None) == 'ent-2'

    rx_ent = _ent('ent-3',
                  'Send any prescription medication needed during camp day to Ramapo Camp Office before deadline',
                  date='2026-06-23', kids=['Lucie'])
    rx_row = _row('Send prescription medication to Ramapo Camp Office for Jack or Lucie if needed prior to camp start',
                  date='2026-06-23', kid='Family')
    assert resolve_link(rx_row, [rx_ent], 'event', _KIDS, None) == 'ent-3'


def test_camp_per_kid_first_day_still_merges_after_tightening():
    """The tightening must NOT break the legitimate per-kid first-day merge:
    two 'First day of camp' rows for different kids are one event."""
    existing = _ent('ent-1', 'First day of camp', kids=['Jack'])
    incoming = _row('First day of camp', kid='Lucie')
    assert resolve_link(incoming, [existing], 'event') == 'ent-1'


def test_camp_same_logistics_facet_per_kid_merges():
    """Two per-kid mentions of the SAME logistics facet (both 'bus pickup') DO
    merge — a shared instance token confirms one real thing."""
    existing = _ent('ent-1', 'Ramapo bus pickup info', kids=['Jack'])
    incoming = _row('Ramapo bus pickup time', kid='Lucie')
    assert resolve_link(incoming, [existing], 'event') == 'ent-1'


def test_camp_cluster_predictable_in_resolve_order_independence():
    """Predictability: a first-day placeholder plus three distinct logistics rows
    resolve to FOUR entities regardless of which order they arrive — no row is
    randomly absorbed depending on parser title prefixing."""
    rows = [
        _row('First day of camp', kid='Jack', event_id='e1'),
        _row('Ziploc bag with a change of clothes', kid='Jack', event_id='e2'),
        _row('Packing list: 2 towels and sunscreen', kid='Jack', event_id='e3'),
        _row('Bus pickup at 8am', kid='Jack', event_id='e4'),
    ]
    ents = es._resolve_in_memory(rows, 'event', None, None)
    assert len(ents) == 4, 'each distinct camp facet is its own entity'
    # Reverse order yields the same partition count (no order-dependent swallow).
    ents_rev = es._resolve_in_memory(list(reversed(rows)), 'event', None, None)
    assert len(ents_rev) == 4


# ============================================================================
# DATE RECONCILIATION — a guide-grounded date wins over a drifted original; two
# un-grounded copies on different dates are NEVER reconciled (founder 2026-06-22).
# ============================================================================
import entity_store as _es


def _gent(entity_id, title, date, kids=None, authority=3, org='ramapocamp.com'):
    import json
    return {'entity_id': entity_id, 'title': title, 'event_date': date,
            'org_domain': org, 'kids': json.dumps(kids or []),
            'activity_type': 'camp', 'date_authority': authority}


def test_date_authority_tiers():
    assert _es._date_authority({'_recovered_from': 'camp_guide'}) == 3
    assert _es._date_authority({'_theme_day_date_recovered': {'to': '2026-07-15'}}) == 3
    assert _es._date_authority({'source_subject': 'Rescheduled: moved to July 2'}) == 2
    assert _es._date_authority({'title': 'Water Day'}) == 1


def test_reconcile_drifted_date_to_guide_authority():
    """A guide entity on 7/15 + an incoming drifted (original-authority) copy on
    7/16 -> reconcile to 7/15 (the guide date wins)."""
    guide = _gent('e1', 'Ramapo Water Day', '2026-07-15', kids=['Lucie'], authority=3)
    drift = _row('Ramapo Water Day (Week 3)', date='2026-07-16', kid='Jack')
    res = _es.resolve_date_conflict(drift, [guide])
    assert res == ('e1', '2026-07-15')


def test_reconcile_works_when_guide_is_the_incoming_row():
    """Symmetric: an incoming GUIDE row vs an existing drifted original entity ->
    reconcile to the guide (incoming) date."""
    drift_ent = _gent('e1', 'Ramapo Water Day (Week 3)', '2026-07-16',
                      kids=['Jack'], authority=1)
    guide_row = _row('Ramapo Water Day', date='2026-07-15', kid='Lucie')
    guide_row['_recovered_from'] = 'camp_guide'
    res = _es.resolve_date_conflict(guide_row, [drift_ent])
    assert res == ('e1', '2026-07-15')


def test_two_ungrounded_dates_are_not_reconciled():
    """No authority asymmetry (both original) -> NOT reconciled; they may be two
    genuinely different-date events."""
    a = _gent('e1', 'Ramapo Water Day', '2026-07-15', kids=['Lucie'], authority=1)
    b = _row('Ramapo Water Day', date='2026-07-16', kid='Jack')
    assert _es.resolve_date_conflict(b, [a]) is None


def test_distinctive_conflict_blocks_reconcile():
    """Different week numbers are different events -> never reconciled even with a
    guide authority on one side."""
    guide = _gent('e1', 'Ramapo Water Day Week 3', '2026-07-15', authority=3)
    other = _row('Ramapo Water Day Week 6', date='2026-08-05', kid='Jack')
    assert _es.resolve_date_conflict(other, [guide]) is None


def test_different_org_not_reconciled():
    guide = _gent('e1', 'Water Day', '2026-07-15', authority=3, org='ramapocamp.com')
    other = _row('Water Day', date='2026-07-16', kid='Jack', sender='info@pinecove.com')
    assert _es.resolve_date_conflict(other, [guide]) is None


def test_ambiguous_two_matches_returns_none():
    g1 = _gent('e1', 'Ramapo Water Day', '2026-07-15', authority=3)
    g2 = _gent('e2', 'Ramapo Water Day', '2026-07-14', authority=3)
    drift = _row('Ramapo Water Day', date='2026-07-16', kid='Jack')
    # both are guide-authority (3) vs drift (1): asymmetry holds for BOTH -> 2
    # candidate entities -> ambiguous -> None (never guess which one).
    assert _es.resolve_date_conflict(drift, [g1, g2]) is None


def test_same_date_is_not_a_conflict():
    """Same date is the normal-block path, not reconciliation."""
    guide = _gent('e1', 'Ramapo Water Day', '2026-07-15', authority=3)
    same = _row('Ramapo Water Day', date='2026-07-15', kid='Jack')
    assert _es.resolve_date_conflict(same, [guide]) is None


def test_in_memory_reconciliation_collapses_split_water_day():
    """End to end through the dry-run resolver: Lucie's guide 7/15 + Jack's drifted
    7/16 Water Day collapse to ONE entity on 7/15 with both kids, flagged as a date
    reconciliation."""
    import json
    lucie = _row('Ramapo Water Day', date='2026-07-15', kid='Lucie',
                 src='m1', event_id='e1', activity_type='camp')
    lucie['_recovered_from'] = 'camp_guide'                       # guide authority
    jack = _row('Ramapo Water Day (Week 3)', date='2026-07-16', kid='Jack',
                src='m2', event_id='e2', activity_type='camp')    # drifted original
    ents = _es._resolve_in_memory([lucie, jack], 'event', None, None)
    assert len(ents) == 1
    e = ents[0]
    assert e['event_date'] == '2026-07-15'
    assert sorted(json.loads(e['kids'])) == ['Jack', 'Lucie']
    assert e.get('_date_reconciled', {}).get('to') == '2026-07-15'


def test_in_memory_two_ungrounded_water_days_stay_split():
    """Without a guide authority, two different-date Water Days stay two entities
    (the safe under-reconcile)."""
    a = _row('Ramapo Water Day', date='2026-07-15', kid='Lucie', src='m1',
             event_id='e1', activity_type='camp')
    b = _row('Ramapo Water Day', date='2026-07-16', kid='Jack', src='m2',
             event_id='e2', activity_type='camp')
    ents = _es._resolve_in_memory([a, b], 'event', None, None)
    assert len(ents) == 2


def test_date_authority_column_round_trip_and_reconcile(temp_db):
    """Full DB path: persist a guide-authority event (date_authority=3) and a
    drifted original (1) on different dates; the dry-run reads the persisted
    column and reconciles the drift to the guide date. Existing-style rows with a
    NULL column read as original (never mis-tagged as guide)."""
    import json, sqlite3
    temp_db.add_pending_event(
        event_id='g1', title='Ramapo Water Day', start_time='2026-07-15',
        child_name='Lucie', source_email_id='m1',
        source_sender='office@ramapocamp.com', user_id='u1',
        activity_type='camp', date_authority=3)          # guide-grounded
    temp_db.add_pending_event(
        event_id='d1', title='Ramapo Water Day (Week 3)', start_time='2026-07-16',
        child_name='Jack', source_email_id='m2',
        source_sender='office@ramapocamp.com', user_id='u1',
        activity_type='camp', date_authority=None)        # original (NULL)

    # The column persisted and reads back.
    with sqlite3.connect(temp_db.db_path) as conn:
        rows = {r[0]: r[1] for r in conn.execute(
            "SELECT event_id, date_authority FROM pending_events WHERE user_id='u1'")}
    assert rows['g1'] == 3
    assert rows['d1'] is None                              # NULL, not mis-tagged

    report = es.dry_run_compare(temp_db, 'u1')['event']
    assert report['would_be_entities'] == 1               # the split collapsed
    assert len(report['date_reconciliations']) == 1
    rec = report['date_reconciliations'][0]
    assert rec['to_date'] == '2026-07-15'                 # guide date won
    assert rec['from_date'] == '2026-07-16'


def test_dedup_upgrades_date_authority_on_guide_rementions(temp_db):
    """A guide-grounded re-mention of an already-stored event upgrades that row's
    date_authority (monotonic) — so a row first stored before the column existed,
    or as an original, becomes guide-authority when the guide is re-parsed. This is
    what lets the dry-run see the authoritative tier after a forced re-parse."""
    import sqlite3
    eid = temp_db.add_pending_event(
        event_id='w1', title='Water Day (Week 3)', start_time='2026-07-15',
        child_name='Lucie', source_email_id='m1',
        source_sender='office@ramapocamp.com', user_id='u1',
        activity_type='camp', date_authority=None)            # original / NULL
    # Guide re-mention: same date, similar title, authority 3.
    temp_db.add_pending_event(
        event_id='w1b', title='Water Day', start_time='2026-07-15',
        child_name='Lucie', source_email_id='m2',
        source_sender='office@ramapocamp.com', user_id='u1',
        activity_type='camp', date_authority=3)               # guide-grounded
    with sqlite3.connect(temp_db.db_path) as conn:
        auth = conn.execute(
            "SELECT date_authority FROM pending_events WHERE event_id=?",
            (eid,)).fetchone()[0]
    assert auth == 3                                          # upgraded in place
    # And never lowered: a later original re-mention does not drop it.
    temp_db.add_pending_event(
        event_id='w1c', title='Water Day reminder', start_time='2026-07-15',
        child_name='Lucie', source_email_id='m3',
        source_sender='office@ramapocamp.com', user_id='u1',
        activity_type='camp', date_authority=1)
    with sqlite3.connect(temp_db.db_path) as conn:
        auth = conn.execute(
            "SELECT date_authority FROM pending_events WHERE event_id=?",
            (eid,)).fetchone()[0]
    assert auth == 3                                          # monotonic
