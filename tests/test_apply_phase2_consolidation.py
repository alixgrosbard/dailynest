"""Tests for scripts/apply_phase2_consolidation.py.

Three things to prove:
  1. The full apply cycle produces the correct end-state on a fixture
     mirroring Josh's Benjamin cluster shape (3 children, 3 profiles,
     keeper Benji with first-token differing from losers, extracted_entities
     collisions to drop).
  2. apply_cluster writes are caller-controlled — rollback fully undoes.
  3. hard_stop aborts with exit 1 when the plan's shape diverges from
     expected counts.

The fixture uses a synthetic Josh-shaped user (one cluster only) to
keep the test focused. The dryrun script already validated the plan
shape against all 6 production clusters; tests here cover the apply
mutation logic, not the planning logic per cluster.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from scripts.apply_phase2_consolidation import (
    USER_CLUSTERS,
    apply_cluster,
    apply_tatum,
    apply_user_plan,
    compute_full_plan,
    hard_stop,
    plan_user,
    plan_tatum,
    summarize_plans,
    verify,
)


# Minimal schema slices — only the columns the apply touches.
SCHEMA = """
CREATE TABLE users (
    id TEXT PRIMARY KEY,
    email TEXT
);
CREATE TABLE children (
    id TEXT PRIMARY KEY,
    user_id TEXT,
    name TEXT,
    school TEXT,
    class_identifier TEXT,
    keywords TEXT,
    allergies TEXT,
    activities TEXT,
    created_at TEXT
);
CREATE TABLE kid_profiles (
    id TEXT PRIMARY KEY,
    user_id TEXT,
    child_name TEXT,
    current_school TEXT,
    current_teacher TEXT,
    current_grade TEXT,
    current_classroom TEXT,
    current_activities TEXT,
    updated_at TEXT,
    last_source_email_id TEXT,
    UNIQUE(user_id, child_name)
);
CREATE TABLE pending_events (
    id TEXT PRIMARY KEY,
    user_id TEXT,
    child_name TEXT
);
CREATE TABLE action_items (
    id TEXT PRIMARY KEY,
    user_id TEXT,
    child_name TEXT
);
CREATE TABLE child_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT,
    child_name TEXT
);
CREATE TABLE extracted_entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT,
    child_name TEXT,
    entity_type TEXT,
    name_normalized TEXT,
    UNIQUE(user_id, child_name, entity_type, name_normalized)
);
CREATE TABLE class_life_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT,
    child_name TEXT,
    source_email_id TEXT,
    UNIQUE(user_id, child_name, source_email_id)
);
CREATE TABLE sender_kid_bindings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT,
    domain TEXT,
    kid_name TEXT,
    UNIQUE(user_id, domain, kid_name)
);
"""

JOSH_EMAIL = 'joshgold@gmail.com'
JOSH_USER_ID = 'josh-uid'


def _open_memory_db():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def _seed_josh_benjamin_fixture(conn):
    """Mirrors Josh's Benjamin cluster only. Single cluster keeps tests
    focused; the dryrun validates whole-fixture plan shape."""
    cur = conn.cursor()
    cur.execute("INSERT INTO users (id, email) VALUES (?, ?)",
                (JOSH_USER_ID, JOSH_EMAIL))

    # children: 3 rows, all with the bulk-migration timestamp
    cur.execute("INSERT INTO children (id, user_id, name, created_at) VALUES (?, ?, ?, ?)",
                ('cid-Benjamin', JOSH_USER_ID, 'Benjamin', '2026-05-11 01:59:01'))
    cur.execute("INSERT INTO children (id, user_id, name, created_at) VALUES (?, ?, ?, ?)",
                ('cid-BenjaminGold', JOSH_USER_ID, 'Benjamin Gold', '2026-05-11 01:59:01'))
    cur.execute("INSERT INTO children (id, user_id, name, created_at) VALUES (?, ?, ?, ?)",
                ('cid-Benji', JOSH_USER_ID, 'Benji', '2026-05-11 01:59:01'))

    # kid_profiles: Benji is most-populated -> algorithmic + preferred keeper
    cur.execute(
        "INSERT INTO kid_profiles (id, user_id, child_name, updated_at) "
        "VALUES (?, ?, ?, ?)",
        ('kp-Benjamin', JOSH_USER_ID, 'Benjamin', '2026-05-02 23:21:49'),
    )
    cur.execute(
        "INSERT INTO kid_profiles (id, user_id, child_name, current_school, updated_at) "
        "VALUES (?, ?, ?, ?, ?)",
        ('kp-BenjaminGold', JOSH_USER_ID, 'Benjamin Gold',
         'Hannah Senesh Community Day School', '2026-05-08 23:01:13'),
    )
    cur.execute(
        "INSERT INTO kid_profiles (id, user_id, child_name, current_school, current_teacher, current_grade, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ('kp-Benji', JOSH_USER_ID, 'Benji',
         'Hannah Senesh School', 'Tracey Schreier', 'middle school',
         '2026-05-11 23:01:22'),
    )

    # extracted_entities: 1 Benjamin, 2 Benjamin Gold, 4 Benji.
    # Set up a deliberate collision between Benjamin Gold and Benji:
    # both have a (teacher, tracey schreier) entity.
    cur.executemany(
        "INSERT INTO extracted_entities (user_id, child_name, entity_type, name_normalized) VALUES (?, ?, ?, ?)",
        [
            (JOSH_USER_ID, 'Benjamin',      'classmate', 'sam'),
            (JOSH_USER_ID, 'Benjamin Gold', 'teacher',   'tracey schreier'),  # collides with Benji
            (JOSH_USER_ID, 'Benjamin Gold', 'classmate', 'mia'),               # no collision
            (JOSH_USER_ID, 'Benji',         'teacher',   'tracey schreier'),  # collision target
            (JOSH_USER_ID, 'Benji',         'classmate', 'jane'),
            (JOSH_USER_ID, 'Benji',         'classmate', 'maya'),
            (JOSH_USER_ID, 'Benji',         'place',     'classroom 4b'),
        ],
    )

    # action_items: a few rows under Benjamin Gold; rename target.
    cur.executemany(
        "INSERT INTO action_items (id, user_id, child_name) VALUES (?, ?, ?)",
        [
            ('ai-1', JOSH_USER_ID, 'Benjamin Gold'),
            ('ai-2', JOSH_USER_ID, 'Benjamin Gold'),
        ],
    )
    conn.commit()


# ---------------------------------------------------------------------------
# 1) Full apply cycle — Josh's Benjamin cluster shape
# ---------------------------------------------------------------------------
def test_apply_writes_correct_end_state():
    conn = _open_memory_db()
    _seed_josh_benjamin_fixture(conn)

    plan = plan_user(conn, JOSH_EMAIL, JOSH_USER_ID)
    # Fixture only seeds the Benjamin cluster; Jonah cluster's children
    # rows aren't present so plan_cluster returns an error dict for it.
    # apply_user_plan tolerates errored clusters (skips them).
    actionable_clusters = [c for c in plan['clusters'] if not c.get('error')]
    assert len(actionable_clusters) == 1
    cluster = actionable_clusters[0]
    assert cluster['preferred_keeper'] == 'Benji'
    assert cluster['algo_keeper_name'] == 'Benji'
    assert cluster['algo_warning'] is None

    apply_user_plan(conn, plan)
    conn.commit()

    cur = conn.cursor()

    # children: only Benji remains.
    cur.execute("SELECT name FROM children WHERE user_id = ?", (JOSH_USER_ID,))
    remaining = sorted(r['name'] for r in cur.fetchall())
    assert remaining == ['Benji']

    # kid_profiles: only Benji's profile remains, with merged fields.
    cur.execute("SELECT * FROM kid_profiles WHERE user_id = ?", (JOSH_USER_ID,))
    rows = cur.fetchall()
    assert len(rows) == 1
    benji_profile = rows[0]
    assert benji_profile['child_name'] == 'Benji'
    # longest-wins: Benjamin Gold's longer school overwrites Benji's.
    assert benji_profile['current_school'] == 'Hannah Senesh Community Day School'
    # teacher + grade preserved from Benji.
    assert benji_profile['current_teacher'] == 'Tracey Schreier'
    assert benji_profile['current_grade'] == 'middle school'

    # children.keywords on Benji updated with loser names whose
    # first-token differs.
    cur.execute("SELECT keywords FROM children WHERE id = ?", ('cid-Benji',))
    kws = json.loads(cur.fetchone()['keywords'])
    assert sorted(k.lower() for k in kws) == ['benjamin', 'benjamin gold']

    # extracted_entities:
    #   - 1 Benjamin row -> renamed to Benji (no collision)
    #   - 2 Benjamin Gold rows: 1 collision dropped, 1 renamed
    #   - 4 original Benji rows preserved
    # Final: 4 + 1 + 1 = 6 rows under 'Benji', 0 under loser names.
    cur.execute(
        "SELECT child_name, COUNT(*) AS c FROM extracted_entities "
        "WHERE user_id = ? GROUP BY child_name", (JOSH_USER_ID,)
    )
    counts = {r['child_name']: r['c'] for r in cur.fetchall()}
    assert counts == {'Benji': 6}, f"unexpected: {counts}"

    # The collision row is gone (Benjamin Gold + teacher + tracey schreier).
    cur.execute(
        "SELECT COUNT(*) AS c FROM extracted_entities "
        "WHERE child_name = 'Benji' AND entity_type = 'teacher' "
        "AND name_normalized = 'tracey schreier'"
    )
    assert cur.fetchone()['c'] == 1, "Benji's teacher entity should still exist (the keeper, not the loser)"

    # action_items: both Benjamin Gold rows renamed to Benji.
    cur.execute(
        "SELECT child_name FROM action_items WHERE user_id = ? ORDER BY id",
        (JOSH_USER_ID,)
    )
    names = [r['child_name'] for r in cur.fetchall()]
    assert names == ['Benji', 'Benji']


# ---------------------------------------------------------------------------
# 2) Verification reports the correct shape
# ---------------------------------------------------------------------------
def test_verify_reports_clean_state_after_apply():
    conn = _open_memory_db()
    _seed_josh_benjamin_fixture(conn)

    plan = plan_user(conn, JOSH_EMAIL, JOSH_USER_ID)
    apply_user_plan(conn, plan)
    # Don't commit — verify operates inside the transaction.

    v = verify(conn, [plan], {'skip': True})
    assert v['keepers_ok'] == v['expected_keepers'] == 1
    assert v['losers_gone'] == v['expected_losers'] == 2
    assert v['references_remaining_to_loser_names'] == 0
    assert v['tatum_source_remaining'] == 0


# ---------------------------------------------------------------------------
# 3) Rollback undoes apply writes
# ---------------------------------------------------------------------------
def test_rollback_undoes_apply():
    conn = _open_memory_db()
    _seed_josh_benjamin_fixture(conn)

    plan = plan_user(conn, JOSH_EMAIL, JOSH_USER_ID)
    cur = conn.cursor()
    cur.execute('BEGIN')
    apply_user_plan(conn, plan)

    # Mid-transaction: Benji is keeper, losers gone.
    cur.execute("SELECT COUNT(*) AS c FROM children WHERE user_id = ?", (JOSH_USER_ID,))
    assert cur.fetchone()['c'] == 1

    conn.rollback()

    # After rollback: all 3 children rows back.
    cur.execute("SELECT COUNT(*) AS c FROM children WHERE user_id = ?", (JOSH_USER_ID,))
    assert cur.fetchone()['c'] == 3
    cur.execute("SELECT COUNT(*) AS c FROM kid_profiles WHERE user_id = ?", (JOSH_USER_ID,))
    assert cur.fetchone()['c'] == 3
    cur.execute("SELECT COUNT(*) AS c FROM extracted_entities WHERE user_id = ?", (JOSH_USER_ID,))
    assert cur.fetchone()['c'] == 7


# ---------------------------------------------------------------------------
# 4) hard_stop fires on shape divergence
# ---------------------------------------------------------------------------
def test_hard_stop_fires_on_cluster_count_mismatch():
    class Args:
        expected_clusters = 6  # production
        expected_loser_children = 7
        expected_extracted_drops = 12
        expected_keyword_populations = 1
        expected_tatum_rows = 4

    summary = {
        'total_clusters': 1,  # only one cluster (the test fixture)
        'total_loser_children': 2,
        'total_loser_kid_profiles': 2,
        'total_extracted_drops': 1,
        'keyword_populations': 1,
        'tatum_rows': 0,
    }
    try:
        hard_stop(summary, Args())
    except SystemExit as e:
        assert e.code == 1
    else:
        assert False, "hard_stop should have aborted with SystemExit(1)"


def test_hard_stop_passes_when_shape_matches():
    class Args:
        expected_clusters = 1
        expected_loser_children = 2
        expected_extracted_drops = 1
        expected_keyword_populations = 1
        expected_tatum_rows = 0

    summary = {
        'total_clusters': 1,
        'total_loser_children': 2,
        'total_loser_kid_profiles': 2,
        'total_extracted_drops': 1,
        'keyword_populations': 1,
        'tatum_rows': 0,
    }
    # Returns None on success; doesn't raise.
    hard_stop(summary, Args())


# ---------------------------------------------------------------------------
# 5) apply_tatum normalizes case
# ---------------------------------------------------------------------------
def test_apply_tatum_normalizes_case():
    conn = _open_memory_db()
    cur = conn.cursor()
    cur.execute("INSERT INTO users (id, email) VALUES (?, ?)",
                ('laura-uid', 'laurajill.altman@gmail.com'))
    cur.executemany(
        "INSERT INTO action_items (id, user_id, child_name) VALUES (?, ?, ?)",
        [
            ('a1', 'laura-uid', 'TATUM'),
            ('a2', 'laura-uid', 'Tatum'),
        ]
    )
    cur.executemany(
        "INSERT INTO child_history (user_id, child_name) VALUES (?, ?)",
        [
            ('laura-uid', 'TATUM'),
            ('laura-uid', 'TATUM'),
            ('laura-uid', 'TATUM'),
            ('laura-uid', 'Tatum'),
        ]
    )
    conn.commit()

    apply_tatum(conn, {
        'email': 'laurajill.altman@gmail.com',
        'user_id': 'laura-uid',
        'from': 'TATUM', 'to': 'Tatum',
        'tables': [
            {'table': 'action_items',  'col': 'child_name', 'rows_to_rename': 1},
            {'table': 'child_history', 'col': 'child_name', 'rows_to_rename': 3},
        ],
    })
    conn.commit()

    cur.execute("SELECT child_name, COUNT(*) AS c FROM action_items GROUP BY child_name")
    counts = {r['child_name']: r['c'] for r in cur.fetchall()}
    assert counts == {'Tatum': 2}, f"unexpected: {counts}"

    cur.execute("SELECT child_name, COUNT(*) AS c FROM child_history GROUP BY child_name")
    counts = {r['child_name']: r['c'] for r in cur.fetchall()}
    assert counts == {'Tatum': 4}, f"unexpected: {counts}"
