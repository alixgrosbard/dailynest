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
    # title overlap (DB dedup misses), but both name "Pajama Day" -> same event.
    same_a = temp_db.add_pending_event(
        event_id='e1', title='Pajama Day costume details', start_time='2026-06-29',
        child_name='Jack', source_email_id='m1',
        source_sender='office@ramapocamp.com', user_id='u1', activity_type='camp')
    same_b = temp_db.add_pending_event(
        event_id='e2', title='What to wear for Pajama Day', start_time='2026-06-29',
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
        _row('What to wear for Pajama Day', kid='Lucie', src='m2',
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
