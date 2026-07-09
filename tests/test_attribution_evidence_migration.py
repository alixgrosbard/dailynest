"""PILL_EVIDENCE_BAR — the attribution_evidence column: migration idempotence
+ persistence round-trip through add_pending_event / add_action_item.
"""
import os
import sys
import tempfile
import shutil

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from database import Database


@pytest.fixture
def temp_dir():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _column_names(db, table):
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(f"PRAGMA table_info({table})")
        return {r[1] for r in cur.fetchall()}


def test_column_exists_on_both_tables(temp_dir):
    db = Database(db_path=os.path.join(temp_dir, 'col.db'))
    assert 'attribution_evidence' in _column_names(db, 'pending_events')
    assert 'attribution_evidence' in _column_names(db, 'action_items')


def test_migration_idempotent(temp_dir):
    path = os.path.join(temp_dir, 'idem.db')
    Database(db_path=path)
    db2 = Database(db_path=path)  # second init must not raise
    assert 'attribution_evidence' in _column_names(db2, 'pending_events')
    assert 'attribution_evidence' in _column_names(db2, 'action_items')


def test_pending_event_persists_evidence(temp_dir):
    db = Database(db_path=os.path.join(temp_dir, 'ev.db'))
    uid = db.create_user('a@x.com', 'g1', 'A')
    eid = db.add_pending_event(
        event_id='e1', title='Swim', start_time='2026-08-01',
        child_name='Jack', user_id=uid,
        source_sender='Camp <c@camp.org>',
        attribution_evidence='named_in_source')
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT attribution_evidence FROM pending_events "
                    "WHERE event_id = ?", (eid,))
        assert cur.fetchone()[0] == 'named_in_source'


def test_pending_event_defaults_null_when_absent(temp_dir):
    db = Database(db_path=os.path.join(temp_dir, 'ev2.db'))
    uid = db.create_user('b@x.com', 'g2', 'B')
    eid = db.add_pending_event(
        event_id='e2', title='Picnic', start_time='2026-08-02',
        child_name='Family', user_id=uid)
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT attribution_evidence FROM pending_events "
                    "WHERE event_id = ?", (eid,))
        assert cur.fetchone()[0] is None


def test_action_item_persists_evidence(temp_dir):
    db = Database(db_path=os.path.join(temp_dir, 'act.db'))
    uid = db.create_user('c@x.com', 'g3', 'C')
    aid = db.add_action_item(
        item_id='a1', task='Register', user_id=uid,
        child_name='Lucie', deadline='2026-08-05',
        attribution_evidence='enrolled_program')
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT attribution_evidence FROM action_items "
                    "WHERE item_id = ?", (aid,))
        assert cur.fetchone()[0] == 'enrolled_program'


def test_get_user_corrected_bindings_excludes_auto(temp_dir):
    db = Database(db_path=os.path.join(temp_dir, 'bind.db'))
    uid = db.create_user('d@x.com', 'g4', 'D')
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO sender_kid_bindings (user_id, domain, kid_name, source) "
            "VALUES (?, ?, ?, ?)", (uid, 'ballet.com', 'Jack', 'correction'))
        cur.execute(
            "INSERT INTO sender_kid_bindings (user_id, domain, kid_name, source) "
            "VALUES (?, ?, ?, ?)", (uid, 'guessed.com', 'Lucie', 'auto'))
        conn.commit()
    out = db.get_user_corrected_bindings(uid)
    assert out.get('ballet.com') == {'Jack'}
    assert 'guessed.com' not in out  # auto excluded


def test_get_user_corrected_bindings_fail_open(temp_dir):
    db = Database(db_path=os.path.join(temp_dir, 'be.db'))
    # No user, no rows -> empty dict, never raises.
    assert db.get_user_corrected_bindings('') == {}
    assert db.get_user_corrected_bindings('nonexistent') == {}
