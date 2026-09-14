import hashlib
import json
import sqlite3

from briefing_memory import memory_prompt, read_memory_snapshot
from database import Database


def db():
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
      CREATE TABLE pending_events (id TEXT, user_id TEXT, title TEXT,
        child_name TEXT, start_time TEXT, source_email_id TEXT,
        source_timestamp TEXT, revision INTEGER, dismissed_at TEXT, hidden_at TEXT);
      CREATE TABLE action_items (id TEXT, user_id TEXT, task TEXT,
        child_name TEXT, deadline TEXT, source_email_id TEXT,
        source_timestamp TEXT, revision INTEGER, done INTEGER, dismissed_at TEXT,
        hidden_at TEXT, created_at TEXT);
      CREATE TABLE briefing_item_state (user_id TEXT, item_kind TEXT, item_id TEXT,
        source_email_id TEXT, source_timestamp TEXT, revision INTEGER,
        canceled INTEGER, provenance_json TEXT);
      CREATE TABLE parent_item_decisions (sequence_id INTEGER, decision_id TEXT,
        user_id TEXT, item_kind TEXT, item_id TEXT, decision_action TEXT,
        title_normalized TEXT, undone_at TEXT);
    """)
    return conn


def test_snapshot_keeps_same_title_siblings_and_scope():
    conn = db()
    conn.executemany("INSERT INTO action_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [
        ("child_a_form", "owner", "Return form", "A", "2026-09-16", "a", "2026-09-10", 2, 0, None, None, "2026-09-10"),
        ("child_b_form", "owner", "Return form", "B", "2026-09-16", "b", "2026-09-10", 1, 0, None, None, "2026-09-10"),
        ("other_form", "other", "Return form", "C", "2026-09-16", "c", "2026-09-10", 1, 0, None, None, "2026-09-10")])
    snapshot = read_memory_snapshot(conn, "owner", "2026-09-14")
    assert {fact["item_id"] for fact in snapshot["facts"]} == {"child_a_form", "child_b_form"}
    assert len(snapshot["manifest"]["supplied_refs"]) == 2


def test_snapshot_preserves_missing_time_and_parent_decision_and_digest():
    conn = db()
    conn.execute("INSERT INTO pending_events VALUES (?,?,?,?,?,?,?,?,?,?)",
                 ("date_only", "owner", "School closed", None, "2026-09-20", "m1",
                  "2026-09-10", 3, None, None))
    conn.execute("INSERT INTO parent_item_decisions VALUES (?,?,?,?,?,?,?,?)",
                 (1, "d1", "owner", "event", "date_only", "correct", "school closed", None))
    snapshot = read_memory_snapshot(conn, "owner", "2026-09-14")
    fact = snapshot["facts"][0]
    assert fact["time"] is None
    assert fact["parent_decision"][0]["decision_id"] == "d1"
    assert snapshot["manifest"]["eligible_refs"] == snapshot["manifest"]["supplied_refs"]
    assert len(snapshot["manifest"]["input_digest"]) == 64
    assert "access_token" not in memory_prompt(snapshot)


def test_manifest_has_no_silent_cap():
    conn = db()
    for index in range(45):
        conn.execute("INSERT INTO action_items VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     (f"item-{index}", "owner", f"Task {index}", None, None, None,
                      None, 1, 0, None, None, "2026-09-10"))
    snapshot = read_memory_snapshot(conn, "owner", "2026-09-14")
    manifest = snapshot["manifest"]
    assert len(snapshot["facts"]) == 45
    assert set(manifest["eligible_refs"]) == set(manifest["supplied_refs"]) | set(manifest["pending_refs"])


def test_database_wrapper_is_read_only(tmp_path):
    path = tmp_path / "memory.sqlite"
    conn = db()
    conn.backup(sqlite3.connect(path))
    before = conn.total_changes
    wrapper = Database.__new__(Database)
    wrapper.db_path = path
    snapshot = wrapper.get_briefing_memory_snapshot("owner", "2026-09-14")
    assert snapshot["owner_id"] == "owner"
    assert conn.total_changes == before
    conn.close()
