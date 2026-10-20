"""Reversible item-state migration plan. Invented data only."""

from item_state_migration import (
    RECORD, TABLES, apply_schema, backfill, plan_backfill, rollback_all,
    rollback_family)
from tests.test_item_state_shadow import FakeDb, U


def _db():
    db = FakeDb()
    db.ev('e1', 'Harvest Fair', '2026-11-07', '2026-10-01 09:00:00',
          source_email_id='m1')
    db.ev('e2', 'Reminder: Harvest Fair', '2026-11-07', '2026-10-05 09:00:00',
          source_email_id='m2')
    db.ac('a1', 'Register for the Harvest Fair', '2026-10-30',
          '2026-10-01 09:00:00', source_email_id='m1', done=1,
          done_at='2026-10-03 08:00:00')
    db.ac('a2', 'Pay the Harvest Fair fee', '2026-10-30',
          '2026-10-01 09:00:00', source_email_id='m1',
          dismissed_at='2026-10-04 08:00:00')
    return db


def _snapshot(db, table):
    cur = db._conn.execute(f'SELECT * FROM {table} ORDER BY 1')
    return cur.fetchall()


def _count(db, table, where='1=1'):
    return db._conn.execute(f'SELECT COUNT(*) FROM {table} WHERE {where}'
                            ).fetchone()[0]


def test_dry_run_writes_nothing_and_reports_the_plan():
    db = _db()
    before = db._conn.total_changes
    plan = plan_backfill(db, U, now='2026-10-20T00:00:00')
    assert db._conn.total_changes == before
    assert plan['dry_run'] and plan['records'] == 3     # fair, signup, fee
    assert plan['records_with_several_rows'] == 1       # fair + reminder
    assert plan['would_write']['family_item_parent_actions'] == 2
    out = backfill(db, U, now='2026-10-20T00:00:00')    # no execute, no conn
    assert out['dry_run'] and db._conn.total_changes == before


def test_backfill_adds_tables_and_never_touches_old_rows():
    db = _db()
    old_ev, old_ac = _snapshot(db, 'pending_events'), _snapshot(db,
                                                               'action_items')
    out = backfill(db, U, conn=db._conn, execute=True,
                   now='2026-10-20T00:00:00')
    assert not out['dry_run']
    assert _count(db, 'family_items') == 3
    assert _count(db, 'family_item_sources',
                  "source_kind = 'legacy'") == 4
    assert _snapshot(db, 'pending_events') == old_ev
    assert _snapshot(db, 'action_items') == old_ac


def test_backfill_is_idempotent_per_family():
    db = _db()
    backfill(db, U, conn=db._conn, execute=True, now='t')
    first = {t: _count(db, t) for t in TABLES}
    backfill(db, U, conn=db._conn, execute=True, now='t')
    assert {t: _count(db, t) for t in TABLES} == first


def test_backfill_keeps_parent_actions_taken_on_the_new_records():
    db = _db()
    backfill(db, U, conn=db._conn, execute=True, now='t')
    db._conn.execute(
        "INSERT INTO family_item_parent_actions (action_id, user_id, "
        "legacy_ref, action, at, origin) VALUES ('p1', ?, 'event:e1', "
        "'hide', '2026-10-21T08:00:00', ?)", (U, RECORD))
    backfill(db, U, conn=db._conn, execute=True, now='t')
    assert _count(db, 'family_item_parent_actions', f"origin = '{RECORD}'") == 1


def test_rollback_copies_parent_actions_back_and_keeps_them():
    db = _db()
    backfill(db, U, conn=db._conn, execute=True, now='t')
    db._conn.execute(
        "INSERT INTO family_item_parent_actions (action_id, user_id, "
        "legacy_ref, action, at, origin) VALUES ('p1', ?, 'event:e1', "
        "'hide', '2026-10-21T08:00:00', ?)", (U, RECORD))
    db._conn.execute(
        "INSERT INTO family_item_parent_actions (action_id, user_id, "
        "legacy_ref, action, role, value, at, origin) VALUES ('p2', ?, "
        "'action:a2', 'correct', 'kid', 'Mira', '2026-10-21T09:00:00', ?)",
        (U, RECORD))
    out = rollback_family(db._conn, U)
    assert out['mirrored_parent_actions'] == 2
    assert db.get_pending_event('e1')['dismissed_at'] == '2026-10-21T08:00:00'
    assert db.get_action_item('a2')['child_name'] == 'Mira'
    assert _count(db, 'family_items') == 0
    assert _count(db, 'family_item_parent_actions', f"origin = '{RECORD}'") == 2


def test_rollback_never_writes_another_familys_rows():
    db = _db()
    db.ev('x1', 'Other family fair', '2026-11-07', '2026-10-01 09:00:00',
          user_id='other')
    apply_schema(db._conn)
    db._conn.execute(
        "INSERT INTO family_item_parent_actions (action_id, user_id, "
        "legacy_ref, action, at, origin) VALUES ('p1', ?, 'event:x1', "
        "'hide', '2026-10-21T08:00:00', ?)", (U, RECORD))
    assert rollback_family(db._conn, U)['mirrored_parent_actions'] == 0
    assert db.get_pending_event('x1')['dismissed_at'] is None


def test_rollback_all_sets_tables_aside_instead_of_dropping():
    db = _db()
    backfill(db, U, conn=db._conn, execute=True, now='t')
    rollback_all(db._conn, stamp='20261020')
    names = {r[0] for r in db._conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert 'family_items_rolled_back_20261020' in names
    assert 'family_items' not in names
    apply_schema(db._conn)       # can be added again cleanly


def test_schema_is_text_only_portable_ddl():
    from item_state_migration import SCHEMA
    text = ' '.join(SCHEMA).upper()
    for bad in ('AUTOINCREMENT', 'INSERT OR', 'PRAGMA', 'DATETIME(',
                'WITHOUT ROWID'):
        assert bad not in text
