"""Keep-stamp provenance — the guard that stops the forged-credential class.

The root cause of the 2026-08-03 forgery: a bulk admin un-hide stamps the SAME
column (`user_unhidden_at`) a real parent's footer Add click does, so after the
write the two are indistinguishable forever. `user_unhidden_source` records
which one wrote it, and `get_user_unhidden_topics` — the RECOVERED-VETO for the
born-hide pass, which permanently instructs the pipeline never to bury anything
resembling those titles again — counts only parent provenance.

What is pinned here:
  - a parent un-hide records 'user'; every admin/sweep caller records 'machine'
  - the flag OFF is today's behaviour exactly (a machine keep still vetoes)
  - the flag ON drops machine keeps from the veto and keeps parent keeps
  - a pre-existing row (source NULL) keeps today's behaviour under BOTH flag
    states — the guard never re-judges history
  - provenance changes NOTHING about the hide/keep lock itself: mark_*_hidden
    still refuses a machine-kept row either way
  - an unrecognised source value records as 'machine' (fail-conservative)
"""
import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


UID = 'uid-prov'


@pytest.fixture
def db(monkeypatch):
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    monkeypatch.setenv('DATABASE_PATH', path)
    monkeypatch.delenv('KEEP_PROVENANCE_VETO_ENABLED', raising=False)
    from database import Database
    d = Database(path)
    d._test_path = path
    yield d
    try:
        os.unlink(path)
    except OSError:
        pass


def _ensure_user(conn):
    # Postgres enforces pending_events.user_id -> users; SQLite never did.
    conn.execute("INSERT INTO users (id, email, google_id) VALUES (?,?,?) "
                 "ON CONFLICT DO NOTHING",
                 (UID, 'prov@example.com', 'g-prov'))


def _seed_event(db, eid, title, hidden=True):
    with db._connection() as conn:
        _ensure_user(conn)
        conn.execute(
            """INSERT INTO pending_events
               (event_id, user_id, title, child_name, description, start_time,
                hidden_at, hidden_reason)
               VALUES (?,?,?,?,?,?,?,?)""",
            (eid, UID, title, 'Rosie', '', '2099-12-08 00:00:00',
             '2026-08-01 09:00:00' if hidden else None,
             'judge_relevance' if hidden else None))
        conn.commit()


def _seed_action(db, iid, task, hidden=True):
    with db._connection() as conn:
        _ensure_user(conn)
        conn.execute(
            """INSERT INTO action_items
               (item_id, user_id, task, child_name, deadline, hidden_at,
                hidden_reason)
               VALUES (?,?,?,?,?,?,?)""",
            (iid, UID, task, 'Rosie', '2099-12-08',
             '2026-08-01 09:00:00' if hidden else None,
             'judge_relevance' if hidden else None))
        conn.commit()


def _source(db, table, idcol, rid):
    with db._connection() as conn:
        row = conn.execute(
            f"SELECT user_unhidden_at, user_unhidden_source FROM {table} "
            f"WHERE {idcol} = ?", (rid,)).fetchone()
    return row[0], row[1]


def _titles(db):
    return {t['title'] for t in db.get_user_unhidden_topics(UID)}


# --- the column exists and records who wrote the stamp ----------------------

def test_migration_adds_the_column_to_both_tables(db):
    for table in ('pending_events', 'action_items'):
        import db_backend
        with db._connection() as conn:
            if db_backend.is_postgres():
                cols = {r[0] for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = ?", (table,)).fetchall()}
            else:
                cols = {r[1] for r in conn.execute(
                    f"PRAGMA table_info({table})").fetchall()}
        assert 'user_unhidden_source' in cols, table


def test_parent_unhide_records_user_provenance(db):
    _seed_event(db, 'e-user', 'Parent tapped Add')
    _seed_action(db, 'a-user', 'Parent tapped Add on a todo')
    assert db.unhide_event(UID, 'e-user') is True
    assert db.unhide_action(UID, 'a-user') is True
    at, src = _source(db, 'pending_events', 'event_id', 'e-user')
    assert at is not None and src == 'user'
    at, src = _source(db, 'action_items', 'item_id', 'a-user')
    assert at is not None and src == 'user'


def test_machine_unhide_records_machine_provenance(db):
    _seed_event(db, 'e-mach', 'Admin sweep un-hid this')
    _seed_action(db, 'a-mach', 'Admin sweep un-hid this todo')
    assert db.unhide_event(UID, 'e-mach', source='machine') is True
    assert db.unhide_action(UID, 'a-mach', source='machine') is True
    assert _source(db, 'pending_events', 'event_id', 'e-mach')[1] == 'machine'
    assert _source(db, 'action_items', 'item_id', 'a-mach')[1] == 'machine'


def test_an_unrecognised_source_records_as_machine(db):
    """Fail-conservative: the failure this column exists to stop is a
    non-parent write being read as a parent's keep."""
    _seed_event(db, 'e-odd', 'Odd source')
    db.unhide_event(UID, 'e-odd', source='cron')
    assert _source(db, 'pending_events', 'event_id', 'e-odd')[1] == 'machine'
    _seed_event(db, 'e-empty', 'Empty source')
    db.unhide_event(UID, 'e-empty', source='')
    assert _source(db, 'pending_events', 'event_id', 'e-empty')[1] == 'machine'


def test_the_bulk_judge_remediation_writers_record_machine(db):
    _seed_event(db, 'e-jr', 'Judge remediation event')
    _seed_action(db, 'a-jr', 'Judge remediation action')
    _seed_action(db, 'a-replay', 'Judge replay action')
    db.unhide_judge_relevance_rows([
        {'kind': 'event', 'id': 'e-jr', 'user_id': UID},
        {'kind': 'action', 'id': 'a-jr', 'user_id': UID},
    ])
    db.unhide_judge_replay_actions([{'id': 'a-replay', 'user_id': UID}])
    assert _source(db, 'pending_events', 'event_id', 'e-jr')[1] == 'machine'
    assert _source(db, 'action_items', 'item_id', 'a-jr')[1] == 'machine'
    assert _source(db, 'action_items', 'item_id', 'a-replay')[1] == 'machine'


# --- the veto reads provenance only when the flag is on ---------------------

def test_flag_off_is_todays_behaviour(db, monkeypatch):
    monkeypatch.delenv('KEEP_PROVENANCE_VETO_ENABLED', raising=False)
    _seed_event(db, 'e-user', 'A parent keep')
    _seed_event(db, 'e-mach', 'A forged keep')
    db.unhide_event(UID, 'e-user')
    db.unhide_event(UID, 'e-mach', source='machine')
    assert _titles(db) == {'A parent keep', 'A forged keep'}


def test_flag_on_drops_machine_keeps_and_holds_parent_keeps(db, monkeypatch):
    _seed_event(db, 'e-user', 'A parent keep')
    _seed_event(db, 'e-mach', 'A forged keep')
    _seed_action(db, 'a-user', 'A parent todo keep')
    _seed_action(db, 'a-mach', 'A forged todo keep')
    db.unhide_event(UID, 'e-user')
    db.unhide_event(UID, 'e-mach', source='machine')
    db.unhide_action(UID, 'a-user')
    db.unhide_action(UID, 'a-mach', source='machine')
    monkeypatch.setenv('KEEP_PROVENANCE_VETO_ENABLED', '1')
    assert _titles(db) == {'A parent keep', 'A parent todo keep'}


def test_a_pre_existing_null_source_row_is_unchanged_by_either_state(
        db, monkeypatch):
    """Rows stamped before the column existed carry a NULL source. They must
    read as 'user' under both flag states, so shipping the guard is not a
    silent behaviour change on the rows already in the table."""
    _seed_event(db, 'e-legacy', 'Stamped before the column existed')
    _seed_action(db, 'a-legacy', 'Legacy todo keep')
    with db._connection() as conn:
        conn.execute("UPDATE pending_events SET hidden_at = NULL, "
                     "hidden_reason = NULL, user_unhidden_at = ?, "
                     "user_unhidden_source = NULL WHERE event_id = ?",
                     ('2026-05-01 12:00:00', 'e-legacy'))
        conn.execute("UPDATE action_items SET hidden_at = NULL, "
                     "hidden_reason = NULL, user_unhidden_at = ?, "
                     "user_unhidden_source = NULL WHERE item_id = ?",
                     ('2026-05-01 12:00:00', 'a-legacy'))
        conn.commit()
    monkeypatch.delenv('KEEP_PROVENANCE_VETO_ENABLED', raising=False)
    off = _titles(db)
    monkeypatch.setenv('KEEP_PROVENANCE_VETO_ENABLED', '1')
    on = _titles(db)
    assert off == on == {'Stamped before the column existed',
                         'Legacy todo keep'}


def test_the_veto_still_carries_kid_and_kind(db, monkeypatch):
    monkeypatch.setenv('KEEP_PROVENANCE_VETO_ENABLED', '1')
    _seed_event(db, 'e-user', 'A parent keep')
    _seed_action(db, 'a-user', 'A parent todo keep')
    db.unhide_event(UID, 'e-user')
    db.unhide_action(UID, 'a-user')
    got = sorted(db.get_user_unhidden_topics(UID), key=lambda t: t['kind'])
    assert got == [
        {'title': 'A parent todo keep', 'kid': 'Rosie', 'kind': 'action'},
        {'title': 'A parent keep', 'kid': 'Rosie', 'kind': 'event'},
    ]


# --- provenance does not touch the hide/keep lock ---------------------------

@pytest.mark.parametrize('flag', [None, '1'])
def test_a_machine_keep_still_blocks_a_re_hide(db, monkeypatch, flag):
    """The five OTHER readers of user_unhidden_at are deliberately untouched:
    this change narrows the born-hide veto only."""
    if flag is None:
        monkeypatch.delenv('KEEP_PROVENANCE_VETO_ENABLED', raising=False)
    else:
        monkeypatch.setenv('KEEP_PROVENANCE_VETO_ENABLED', flag)
    _seed_event(db, 'e-mach', 'Machine kept')
    _seed_action(db, 'a-mach', 'Machine kept todo')
    db.unhide_event(UID, 'e-mach', source='machine')
    db.unhide_action(UID, 'a-mach', source='machine')
    assert db.mark_event_hidden(UID, 'e-mach', 'judge_relevance') is False
    assert db.mark_action_hidden(UID, 'a-mach', 'judge_relevance') is False


def test_unhide_still_clears_hidden_at_and_reason(db):
    _seed_event(db, 'e-mach', 'Machine kept')
    db.unhide_event(UID, 'e-mach', source='machine')
    with db._connection() as conn:
        row = conn.execute(
            "SELECT hidden_at, hidden_reason FROM pending_events "
            "WHERE event_id='e-mach'").fetchone()
    assert row[0] is None and row[1] is None
