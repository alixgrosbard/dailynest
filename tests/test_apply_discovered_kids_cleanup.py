"""Tests for scripts/apply_discovered_kids_cleanup.py.

Three things to prove:
  1. The compute_flips algorithm matches the dryrun on a fixture that
     mirrors tonight's production state — same 21 rows would be flipped.
  2. apply_and_verify writes status='added' (not 'dismissed') to every
     target row, and only to target rows.
  3. Caller-controlled rollback: if the script does NOT commit, no row
     state persists, even after apply_and_verify returns.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import uuid

# Allow `from scripts.apply_discovered_kids_cleanup import ...`
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from scripts.apply_discovered_kids_cleanup import (
    compute_flips,
    apply_and_verify,
    first_token,
    hard_stop_check,
)


# ---------------------------------------------------------------------------
# Schema setup. Minimal slices of users / children / discovered_kids — only
# the columns the algorithm actually touches.
# ---------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE users (
    id TEXT PRIMARY KEY,
    email TEXT
);
CREATE TABLE children (
    id TEXT PRIMARY KEY,
    user_id TEXT,
    name TEXT
);
CREATE TABLE discovered_kids (
    id TEXT PRIMARY KEY,
    user_id TEXT,
    name TEXT,
    mention_count INTEGER DEFAULT 1,
    status TEXT DEFAULT 'pending'
);
"""


def _seed(conn, users, children, suggestions):
    """users:       [(uid, email), ...]
       children:    [(uid, name), ...]
       suggestions: [(uid, name, mention_count, status), ...]
    Returns dict of suggestion_id -> (uid, name) for assertions."""
    cur = conn.cursor()
    for uid, email in users:
        cur.execute("INSERT INTO users (id, email) VALUES (?, ?)", (uid, email))
    for uid, name in children:
        cur.execute("INSERT INTO children (id, user_id, name) VALUES (?, ?, ?)",
                    (str(uuid.uuid4()), uid, name))
    sug_ids = {}
    for uid, name, mc, status in suggestions:
        sid = str(uuid.uuid4())
        cur.execute(
            "INSERT INTO discovered_kids (id, user_id, name, mention_count, status) "
            "VALUES (?, ?, ?, ?, ?)",
            (sid, uid, name, mc, status),
        )
        sug_ids[sid] = (uid, name)
    conn.commit()
    return sug_ids


def _open_memory_db():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


# ---------------------------------------------------------------------------
# 1) Algorithm parity with dryrun on a production-shaped fixture.
# ---------------------------------------------------------------------------
def test_compute_flips_matches_dryrun_on_production_fixture():
    """Mirrors tonight's Query C result: 11 users, 23 unique pending
    suggestions (after Samantha's 2 manual cleanups: 21). compute_flips
    should identify all 21 as would-flip."""
    conn = _open_memory_db()

    # 11 users. Becky / Laura / Josh / Sarah are the duplicate-children-table
    # users; the rest have clean children rows. Samantha excluded
    # (manually cleaned before tonight's dryrun).
    users = [
        ('u1', 'becky@example.com'),
        ('u2', 'laura@example.com'),
        ('u3', 'josh@example.com'),
        ('u4', 'sarah@example.com'),
        ('u5', 'grace@example.com'),
        ('u6', 'zach@example.com'),
        ('u7', 'lc@example.com'),
        ('u8', 'dlever@example.com'),
        ('u9', 'bf@example.com'),
        ('u10', 'ashley@example.com'),
    ]

    # children: registered kids per user
    children = [
        # Becky (3 kids)
        ('u1', 'Oliver'), ('u1', 'Millie'), ('u1', 'Vivienne'),
        # Laura (5 rows for 3 kids)
        ('u2', 'Eleanor'), ('u2', 'Eleanor Fleck'),
        ('u2', 'Sawyer'), ('u2', 'Sawyer Fleck'), ('u2', 'Tatum'),
        # Josh (5 rows for 2 kids)
        ('u3', 'Benjamin'), ('u3', 'Benjamin Gold'), ('u3', 'Benji'),
        ('u3', 'Jonah'), ('u3', 'Jonah Gold'),
        # Sarah (3 kids)
        ('u4', 'Bodie'), ('u4', 'Hayes'), ('u4', 'Nash'),
        # Grace
        ('u5', 'Riley'),
        # Zach
        ('u6', 'Andreas'),
        # LC
        ('u7', 'Charlie'),
        # dlever
        ('u8', 'Jasper'),
        # bf
        ('u9', 'Romy'),
        # ashley
        ('u10', 'Jaxon'),
    ]

    # 23 pending suggestions per Query C, minus Samantha's 2 = 21
    suggestions = [
        # Becky 5
        ('u1', 'Oliver', 16, 'pending'),
        ('u1', 'Millie', 16, 'pending'),
        ('u1', 'Vivienne Davis', 10, 'pending'),
        ('u1', 'Vivienne', 8, 'pending'),
        ('u1', 'Oliver Davis', 7, 'pending'),
        # Laura 3 unique
        ('u2', 'Eleanor', 15, 'pending'),
        ('u2', 'Sawyer', 10, 'pending'),
        ('u2', 'Sawyer Fleck', 1, 'pending'),
        # Josh 3 unique
        ('u3', 'Benji', 14, 'pending'),
        ('u3', 'Jonah', 14, 'pending'),
        ('u3', 'Jonah Gold', 5, 'pending'),
        # Sarah 4
        ('u4', 'Bodie', 1, 'pending'),
        ('u4', 'Nash', 1, 'pending'),
        ('u4', 'Bodie Pennington', 1, 'pending'),
        ('u4', 'Hayes Pennington', 1, 'pending'),
        # Singletons
        ('u5', 'Riley', 10, 'pending'),
        ('u6', 'Andreas', 10, 'pending'),
        ('u7', 'Charlie', 6, 'pending'),
        ('u8', 'Jasper', 2, 'pending'),
        ('u9', 'Romy', 1, 'pending'),
        ('u10', 'Jaxon', 1, 'pending'),
        # Plus a few KEEP rows (no first-token match) for negative coverage.
        ('u1', 'Aspen', 1, 'pending'),  # unknown name, no match in u1's children
        ('u4', 'Charlotte', 1, 'pending'),  # different first_token from Charlie (u7); also not in u4
    ]
    _seed(conn, users, children, suggestions)

    flips = compute_flips(conn)

    assert len(flips) == 21, (
        f"expected 21 flips, got {len(flips)}: "
        f"{[(f['email'], f['suggested']) for f in flips]}"
    )
    assert len({f['email'] for f in flips}) == 10

    # Spot-check the bidirectional case for Laura: Sawyer + Sawyer Fleck
    # are BOTH flipped because both share first_token 'sawyer' with
    # children rows.
    laura_flips = [f for f in flips if f['email'] == 'laura@example.com']
    laura_suggested = sorted(f['suggested'] for f in laura_flips)
    assert laura_suggested == ['Eleanor', 'Sawyer', 'Sawyer Fleck']

    # Negative spot-check: Aspen and Charlotte are NOT in the flip set.
    flipped_names = {(f['email'], f['suggested']) for f in flips}
    assert ('becky@example.com', 'Aspen') not in flipped_names
    assert ('sarah@example.com', 'Charlotte') not in flipped_names


# ---------------------------------------------------------------------------
# 2) apply_and_verify writes 'added', not 'dismissed', and only to targets.
# ---------------------------------------------------------------------------
def test_apply_writes_added_not_dismissed_and_scoped_to_targets():
    conn = _open_memory_db()
    users = [('u1', 'a@x.com')]
    children = [('u1', 'Oliver')]
    suggestions = [
        ('u1', 'Oliver', 5, 'pending'),       # target — should flip
        ('u1', 'Aspen', 1, 'pending'),        # untouched — no first-token match
        ('u1', 'Mason', 1, 'dismissed'),      # untouched — already not pending
    ]
    _seed(conn, users, children, suggestions)

    flips = compute_flips(conn)
    assert len(flips) == 1
    apply_and_verify(conn, flips)
    conn.commit()  # commit so we can assert end state

    cur = conn.cursor()
    cur.execute("SELECT name, status FROM discovered_kids ORDER BY name")
    final = {r['name']: r['status'] for r in cur.fetchall()}
    assert final == {
        'Oliver': 'added',       # flipped, NOT 'dismissed'
        'Aspen': 'pending',      # untouched
        'Mason': 'dismissed',    # untouched
    }


# ---------------------------------------------------------------------------
# 3) Caller-controlled rollback: if we don't commit, nothing persists.
# ---------------------------------------------------------------------------
def test_rollback_undoes_apply_writes():
    conn = _open_memory_db()
    users = [('u1', 'a@x.com')]
    children = [('u1', 'Oliver')]
    suggestions = [('u1', 'Oliver', 5, 'pending')]
    _seed(conn, users, children, suggestions)

    flips = compute_flips(conn)
    apply_and_verify(conn, flips)
    # Mid-transaction: status looks 'added' inside this connection.
    cur = conn.cursor()
    cur.execute("SELECT status FROM discovered_kids WHERE name='Oliver'")
    assert cur.fetchone()['status'] == 'added'

    conn.rollback()

    # After rollback: back to 'pending'.
    cur.execute("SELECT status FROM discovered_kids WHERE name='Oliver'")
    assert cur.fetchone()['status'] == 'pending'


# ---------------------------------------------------------------------------
# Algorithm sanity: first_token helper mirrors the dryrun.
# ---------------------------------------------------------------------------
def test_first_token_matches_dryrun_semantics():
    assert first_token('Vivienne Davis') == 'vivienne'
    assert first_token('Bodie') == 'bodie'
    assert first_token('  Eleanor   Fleck  ') == 'eleanor'
    assert first_token('') == ''
    assert first_token(None) == ''


# ---------------------------------------------------------------------------
# hard_stop_check exits with code 1 on count mismatch.
# ---------------------------------------------------------------------------
def test_hard_stop_aborts_on_count_mismatch():
    flips = [{'id': 'x', 'email': 'a@x.com'}] * 5  # only 5 flips, 1 user
    try:
        hard_stop_check(flips, expected_count=21, expected_users=10)
    except SystemExit as e:
        assert e.code == 1
    else:
        assert False, "hard_stop_check should have aborted with SystemExit(1)"


def test_hard_stop_passes_when_counts_match():
    flips = [{'id': str(i), 'email': f'u{i}@x.com'} for i in range(21)]
    # 21 flips, 21 distinct users — passes if expected_users=21
    hard_stop_check(flips, expected_count=21, expected_users=21)
    # Returns None (no exception) on success.
