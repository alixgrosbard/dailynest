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
    import pytest
    from item_state_migration import RollbackIncomplete
    with pytest.raises(RollbackIncomplete):
        rollback_family(db._conn, U)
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


def test_a_done_on_a_record_built_from_two_rows_closes_both_on_rollback():
    db = _db()                                  # e1 + e2 are one fair
    backfill(db, U, conn=db._conn, execute=True, now='t')
    item_id = db._conn.execute(
        "SELECT item_id FROM family_item_sources WHERE source_key = "
        "'event:e1'").fetchone()[0]
    db._conn.execute(
        "INSERT INTO family_item_parent_actions (action_id, user_id, item_id, "
        "legacy_ref, action, at, origin) VALUES ('p1', ?, ?, 'event:e1', "
        "'done', '2026-10-21T08:00:00', ?)", (U, item_id, RECORD))
    rollback_family(db._conn, U)
    assert db.get_pending_event('e1')['dismissed_at'] == '2026-10-21T08:00:00'
    assert db.get_pending_event('e2')['dismissed_at'] == '2026-10-21T08:00:00'


def test_a_day_correction_on_rollback_keeps_the_clock():
    db = FakeDb()
    db.ev('e1', 'Book fair', '2026-10-14 09:30:00', '2026-10-01 09:00:00')
    apply_schema(db._conn)
    db._conn.execute(
        "INSERT INTO family_item_parent_actions (action_id, user_id, "
        "legacy_ref, action, role, value, at, origin) VALUES ('p1', ?, "
        "'event:e1', 'correct', 'event_day', '2026-10-15', 't', ?)",
        (U, RECORD))
    rollback_family(db._conn, U)
    assert db.get_pending_event('e1')['start_time'] == '2026-10-15 09:30:00'


def test_a_read_error_never_looks_like_an_empty_family():
    import pytest

    class Broken(FakeDb):
        def _connection(self):
            raise RuntimeError('database is down')
    with pytest.raises(RuntimeError):
        plan_backfill(Broken(), U)


# --- rollback hardening (Astra review, PR 687) ---

from item_state_migration import record_parent_action  # noqa: E402


def test_a_second_rollback_never_replays_an_action():
    db = _db()
    apply_schema(db._conn)
    record_parent_action(db._conn, U, 'hide', legacy_ref='event:e1',
                         at='2026-10-21T08:00:00')
    rollback_family(db._conn, U)
    # The parent un-hides it on the old path; a later rollback must not
    # hide it again.
    db._conn.execute("UPDATE pending_events SET dismissed_at = NULL "
                     "WHERE event_id = 'e1'")
    out = rollback_family(db._conn, U)
    assert out['outcomes'] == {}
    assert db.get_pending_event('e1')['dismissed_at'] is None


def test_rollback_reads_the_row_first_and_keeps_an_earlier_hide():
    db = _db()                          # a2 was dismissed 2026-10-04
    apply_schema(db._conn)
    record_parent_action(db._conn, U, 'hide', legacy_ref='action:a2',
                         at='2026-10-21T08:00:00')
    out = rollback_family(db._conn, U)
    assert out['outcomes'] == {'already': 1}
    assert db.get_action_item('a2')['dismissed_at'] == '2026-10-04 08:00:00'


def test_an_undo_never_clears_a_newer_old_path_tap():
    db = _db()
    apply_schema(db._conn)
    record_parent_action(db._conn, U, 'undo', legacy_ref='action:a2',
                         at='2026-10-01T08:00:00')
    out = rollback_family(db._conn, U)
    assert 'mirrored' not in out['outcomes']
    assert db.get_action_item('a2')['dismissed_at'] == '2026-10-04 08:00:00'


def test_same_second_taps_replay_in_the_order_they_were_made():
    db = _db()
    apply_schema(db._conn)
    for action in ('hide', 'undo', 'hide', 'undo'):
        record_parent_action(db._conn, U, action, legacy_ref='event:e1',
                             at='2026-10-21T08:00:00')
    rollback_family(db._conn, U)
    assert db.get_pending_event('e1')['dismissed_at'] is None


def test_a_start_time_and_an_end_day_correction_are_carried_back():
    db = FakeDb()
    db.ev('e1', 'Book fair', '2026-10-14 09:30:00', '2026-10-01 09:00:00',
          end_time='2026-10-14 11:00:00')
    apply_schema(db._conn)
    record_parent_action(db._conn, U, 'correct', legacy_ref='event:e1',
                         role='start_time', value='10:15', at='t1')
    record_parent_action(db._conn, U, 'correct', legacy_ref='event:e1',
                         role='end_day', value='2026-10-15', at='t2')
    record_parent_action(db._conn, U, 'correct', legacy_ref='event:e1',
                         role='place', value='Gym', at='t3')
    out = rollback_family(db._conn, U)
    row = db.get_pending_event('e1')
    assert row['start_time'] == '2026-10-14 10:15:00'
    assert row['end_time'] == '2026-10-15 11:00:00'
    assert out['outcomes'] == {'mirrored': 1, 'not_mirrorable': 1}
    # The place fix has no old column; it is kept, not lost.
    assert _count(db, 'family_item_parent_actions', "role = 'place'") == 1


def test_a_household_partners_row_is_mirrored_only_with_the_household():
    db = _db()
    db.ev('p1', 'Partner row', '2026-11-07', '2026-10-01 09:00:00',
          user_id='partner', household_id='hh-1')
    apply_schema(db._conn)
    record_parent_action(db._conn, U, 'hide', legacy_ref='event:p1',
                         at='2026-10-21T08:00:00')
    import pytest
    from item_state_migration import RollbackIncomplete
    with pytest.raises(RollbackIncomplete):
        rollback_family(db._conn, U)
    out = rollback_family(db._conn, U, household_id='hh-1')
    assert out['outcomes'] == {'mirrored': 1}
    assert db.get_pending_event('p1')['dismissed_at'] == '2026-10-21T08:00:00'


def test_a_hide_is_never_reapplied_after_the_old_path_touched_the_row():
    db = _db()
    apply_schema(db._conn)
    db._conn.execute("CREATE TABLE dismiss_signals (user_id TEXT, "
                     "item_kind TEXT, item_id TEXT, dismissed_at TEXT)")
    record_parent_action(db._conn, U, 'hide', legacy_ref='event:e1',
                         at='2026-10-21T08:00:00')
    # Old path: hidden again later and then un-hidden (Undo clears it).
    db._conn.execute("INSERT INTO dismiss_signals VALUES (?, 'event', 'e1', "
                     "'2026-10-22 09:00:00')", (U,))
    out = rollback_family(db._conn, U)
    assert out['outcomes'] == {'later_change': 1}
    assert db.get_pending_event('e1')['dismissed_at'] is None


def test_an_old_path_edit_after_the_tap_wins():
    db = _db()
    apply_schema(db._conn)
    record_parent_action(db._conn, U, 'correct', legacy_ref='event:e1',
                         role='kid', value='Mira', at='2026-10-21T08:00:00')
    db._conn.execute("UPDATE pending_events SET child_name = 'Theo' "
                     "WHERE event_id = 'e1'")
    assert rollback_family(db._conn, U)['outcomes'] == {'later_change': 1}
    assert db.get_pending_event('e1')['child_name'] == 'Theo'


def test_a_missing_or_uncopyable_action_is_never_marked_copied():
    db = _db()
    apply_schema(db._conn)
    record_parent_action(db._conn, U, 'hide', legacy_ref='event:gone',
                         at='t1')
    record_parent_action(db._conn, U, 'correct', legacy_ref='event:e1',
                         role='place', value='Gym', at='t2')
    import pytest
    from item_state_migration import RollbackIncomplete
    with pytest.raises(RollbackIncomplete):
        rollback_family(db._conn, U)
    assert _count(db, 'family_item_parent_actions',
                  'mirrored_at IS NOT NULL') == 0
    db._conn.execute("DELETE FROM family_item_parent_actions "
                     "WHERE legacy_ref = 'event:gone'")
    rollback_family(db._conn, U)
    assert _count(db, 'family_item_parent_actions',
                  'mirrored_at IS NOT NULL') == 0     # the place fix


def test_a_mapping_read_failure_stops_rollback_and_keeps_mappings():
    import pytest
    db = _db()
    backfill(db, U, conn=db._conn, execute=True, now='t')
    item_id = db._conn.execute(
        "SELECT item_id FROM family_items LIMIT 1").fetchone()[0]
    record_parent_action(db._conn, U, 'done', item_id=item_id, at='t1')
    db._conn.execute('ALTER TABLE family_item_sources RENAME TO broken')
    with pytest.raises(Exception):
        rollback_family(db._conn, U)
    assert _count(db, 'family_items') == 3


def test_undo_on_the_new_path_puts_the_old_date_back_on_rollback():
    db = FakeDb()
    db.ev('e1', 'Book fair', '2026-10-14 09:30:00', '2026-10-01 09:00:00')
    apply_schema(db._conn)
    record_parent_action(db._conn, U, 'correct', legacy_ref='event:e1',
                         role='event_day', value='2026-10-15', at='t1')
    record_parent_action(db._conn, U, 'undo', legacy_ref='event:e1', at='t2')
    rollback_family(db._conn, U)
    assert db.get_pending_event('e1')['start_time'] == '2026-10-14 09:30:00'


def test_an_undo_after_an_uncopyable_fix_never_eats_the_kid_fix():
    db = _db()
    apply_schema(db._conn)
    record_parent_action(db._conn, U, 'correct', legacy_ref='event:e1',
                         role='kid', value='Mira', at='2026-10-21T08:00:00')
    record_parent_action(db._conn, U, 'correct', legacy_ref='event:e1',
                         role='place', value='Gym', at='2026-10-21T08:01:00')
    record_parent_action(db._conn, U, 'undo', legacy_ref='event:e1',
                         at='2026-10-21T08:02:00')
    rollback_family(db._conn, U)
    assert db.get_pending_event('e1')['child_name'] == 'Mira'
    marked = {r[0] for r in db._conn.execute(
        'SELECT action FROM family_item_parent_actions '
        'WHERE mirrored_at IS NOT NULL')}
    assert marked == {'correct'}                  # the kid fix only
    assert _count(db, 'family_item_parent_actions',
                  'mirrored_at IS NULL') == 2     # the place fix and its undo


def test_a_hide_on_a_two_row_record_is_held_back_on_both_rows():
    db = _db()                                    # e1 + e2 are one fair
    backfill(db, U, conn=db._conn, execute=True, now='t')
    item_id = db._conn.execute(
        "SELECT item_id FROM family_item_sources WHERE source_key = "
        "'event:e1'").fetchone()[0]
    record_parent_action(db._conn, U, 'hide', item_id=item_id,
                         at='2026-10-21T08:00:00')
    db._conn.execute("CREATE TABLE dismiss_signals (user_id TEXT, "
                     "item_kind TEXT, item_id TEXT, dismissed_at TEXT)")
    # Old path on e1 only: dismissed, then Undo (row visible again).
    db._conn.execute("INSERT INTO dismiss_signals VALUES (?, 'event', 'e1', "
                     "'2026-10-22 09:00:00')", (U,))
    rollback_family(db._conn, U)
    assert db.get_pending_event('e1')['dismissed_at'] is None
    assert db.get_pending_event('e2')['dismissed_at'] is None


def test_rollback_orders_taps_by_real_time():
    db = _db()
    apply_schema(db._conn)
    # 10:00+02:00 is 08:00Z, BEFORE 09:00Z, though it sorts after as text.
    record_parent_action(db._conn, U, 'undo', legacy_ref='event:e1',
                         at='2026-10-21T09:00:00Z')
    record_parent_action(db._conn, U, 'hide', legacy_ref='event:e1',
                         at='2026-10-21T10:00:00+02:00')
    rollback_family(db._conn, U)
    assert db.get_pending_event('e1')['dismissed_at'] is None


def test_a_hide_survives_rollback_when_the_mappings_were_rewritten():
    db = _db()
    backfill(db, U, conn=db._conn, execute=True, now='t')
    item_id = db._conn.execute(
        "SELECT item_id FROM family_item_sources WHERE source_key = "
        "'event:e1'").fetchone()[0]
    record_parent_action(db._conn, U, 'hide', item_id=item_id,
                         at='2026-10-21T08:00:00')
    # A later re-derive drops the mappings the tap was made against.
    db._conn.execute('DELETE FROM family_item_sources')
    rollback_family(db._conn, U)
    assert db.get_pending_event('e1')['dismissed_at'] == '2026-10-21T08:00:00'
    assert db.get_pending_event('e2')['dismissed_at'] == '2026-10-21T08:00:00'


def test_rollback_all_halts_only_the_family_with_a_lost_tap():
    db = _db()
    db.ev('o1', 'Other family fair', '2026-11-07', '2026-10-01 09:00:00',
          user_id='other')
    apply_schema(db._conn)
    record_parent_action(db._conn, U, 'hide', legacy_ref='event:gone',
                         at='2026-10-21T08:00:00')
    record_parent_action(db._conn, 'other', 'hide', legacy_ref='event:o1',
                         at='2026-10-21T08:00:00')
    out = rollback_all(db._conn, stamp='x')
    assert list(out['halted_families']) == [U]
    assert db.get_pending_event('o1')['dismissed_at'] == '2026-10-21T08:00:00'
    names = {r[0] for r in db._conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert 'family_items' in names              # not set aside: U is halted


def test_every_parent_action_is_kept_in_order_through_rollback():
    db = _db()
    apply_schema(db._conn)
    for action, at in (('hide', '2026-10-21T08:00:00'),
                       ('undo', '2026-10-21T08:01:00'),
                       ('hide', '2026-10-21T08:02:00')):
        record_parent_action(db._conn, U, action, legacy_ref='event:e1', at=at)
    rollback_family(db._conn, U)
    assert db.get_pending_event('e1')['dismissed_at'] == '2026-10-21T08:02:00'
    assert _count(db, 'family_item_parent_actions',
                  f"origin = '{RECORD}'") == 3


def test_a_hide_on_a_moved_event_reaches_both_rows_and_retry_is_idempotent():
    db = FakeDb()
    db.ev('e1', 'Book fair', '2026-10-14', '2026-10-01 09:00:00',
          source_email_id='m1')
    db.ev('e2', 'Book fair moved to Oct 21', '2026-10-21',
          '2026-10-08 09:00:00', source_email_id='m2')
    backfill(db, U, conn=db._conn, execute=True, now='t')
    item_id = db._conn.execute(
        "SELECT item_id FROM family_item_sources WHERE source_key = "
        "'event:e1'").fetchone()[0]
    assert db._conn.execute(
        "SELECT item_id FROM family_item_sources WHERE source_key = "
        "'event:e2'").fetchone()[0] == item_id      # one moved event
    # The parent tapped Hide on the original row; the record holds both.
    record_parent_action(db._conn, U, 'hide', legacy_ref='event:e1',
                         item_id=item_id, at='2026-10-21T08:00:00')
    rollback_family(db._conn, U)
    assert db.get_pending_event('e1')['dismissed_at'] == '2026-10-21T08:00:00'
    assert db.get_pending_event('e2')['dismissed_at'] == '2026-10-21T08:00:00'
    # A retry changes nothing and replays nothing.
    out = rollback_family(db._conn, U)
    assert out['outcomes'] == {}


def test_an_older_single_row_baseline_is_still_read():
    import json
    db = _db()
    apply_schema(db._conn)
    record_parent_action(db._conn, U, 'hide', legacy_ref='event:e1',
                         at='2026-10-21T08:00:00')
    # Rewrite it in the older single-row shape, with the old path having
    # changed the row since (a different kid): the old path must win.
    old = {'dismissed_at': '', 'child_name': 'Mira', 'start_time':
           '2026-11-07', 'end_time': ''}
    db._conn.execute('UPDATE family_item_parent_actions SET baseline = ?',
                     (json.dumps(old),))
    assert rollback_family(db._conn, U)['outcomes'] == {'later_change': 1}
    assert db.get_pending_event('e1')['dismissed_at'] is None


def test_an_earlier_draft_actions_table_gets_the_new_columns():
    db = _db()
    db._conn.execute("""CREATE TABLE family_item_parent_actions (
        action_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, item_id TEXT,
        legacy_ref TEXT, action TEXT NOT NULL, role TEXT, value TEXT,
        at TEXT, origin TEXT NOT NULL)""")
    db._conn.execute(
        "INSERT INTO family_item_parent_actions (action_id, user_id, "
        "legacy_ref, action, at, origin) VALUES ('p1', ?, 'event:e1', "
        "'hide', '2026-10-21T08:00:00', ?)", (U, RECORD))
    apply_schema(db._conn)
    rollback_family(db._conn, U)
    assert db.get_pending_event('e1')['dismissed_at'] == '2026-10-21T08:00:00'
