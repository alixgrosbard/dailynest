"""Tests for the "Needs you" pinned open-decisions block (2026-05-30).

Covers the new database getter get_open_decisions (dated + undated buckets,
state filters, cap/order) and the digest_sender gating + render plumbing.
"""
import tempfile
from datetime import datetime, timedelta

from database import Database
import digest_sender
from digest_sender import DigestSender


def _mk_db():
    d = tempfile.mkdtemp()
    return Database(db_path=d + "/needs_you_test.db")


def _iso(days):
    return (datetime.now() + timedelta(days=days)).strftime('%Y-%m-%d')


# ---------------------------------------------------------------------------
# get_open_decisions
# ---------------------------------------------------------------------------

def test_open_decisions_dated_and_undated_buckets():
    db = _mk_db()
    uid = "u1"
    db.add_action_item("a_soon", "RSVP for class party", uid,
                        deadline=_iso(3), source_email_id="e1")
    db.add_action_item("a_far", "Far-future thing", uid,
                        deadline=_iso(60), source_email_id="e2")
    db.add_action_item("a_overdue_ok", "Overdue but recent", uid,
                        deadline=_iso(-2), source_email_id="e3")
    db.add_action_item("a_overdue_old", "Overdue long ago", uid,
                        deadline=_iso(-30), source_email_id="e4")
    db.add_action_item("a_undated", "RSVP with no deadline", uid,
                        deadline=None, source_email_id="e5")

    ids = {r["item_id"] for r in db.get_open_decisions(uid)}
    assert "a_soon" in ids          # dated, in window
    assert "a_overdue_ok" in ids    # overdue within grace
    assert "a_undated" in ids       # undated but recently created (orphan class)
    assert "a_far" not in ids       # dated, beyond window
    assert "a_overdue_old" not in ids  # overdue beyond grace


def test_open_decisions_excludes_done_dismissed_hidden():
    db = _mk_db()
    uid = "u2"
    for iid, src in (("d1", "e1"), ("d2", "e2"), ("d3", "e3"), ("d4", "e4")):
        db.add_action_item(iid, f"task {iid}", uid, deadline=_iso(2),
                           source_email_id=src)
    with db._connection() as conn:
        c = conn.cursor()
        c.execute("UPDATE action_items SET done=1, done_at=CURRENT_TIMESTAMP WHERE item_id='d1'")
        c.execute("UPDATE action_items SET dismissed_at=CURRENT_TIMESTAMP WHERE item_id='d2'")
        c.execute("UPDATE action_items SET hidden_at=CURRENT_TIMESTAMP WHERE item_id='d3'")
        conn.commit()

    ids = {r["item_id"] for r in db.get_open_decisions(uid)}
    assert ids == {"d4"}


def test_open_decisions_caps_at_five_and_sorts_soonest_first():
    db = _mk_db()
    uid = "u3"
    for i in range(7):
        db.add_action_item(f"c{i}", f"task {i}", uid,
                           deadline=_iso(i + 1), source_email_id=f"e{i}")
    out = db.get_open_decisions(uid)
    assert len(out) == 5  # capped
    deadlines = [r["deadline"] for r in out]
    assert deadlines == sorted(deadlines)  # soonest first


def test_open_decisions_empty_for_unknown_user():
    db = _mk_db()
    assert db.get_open_decisions("nobody") == []


def test_open_decisions_dedupes_repeat_tasks():
    db = _mk_db()
    uid = "u4"
    # One invitation email often produces several identical RSVP rows.
    db.add_action_item("r1", "RSVP for Franny & Roma's 7th Birthday", uid,
                       deadline=None, source_email_id="e1")
    db.add_action_item("r2", "RSVP for Franny & Roma's 7th Birthday", uid,
                       deadline=None, source_email_id="e2")
    db.add_action_item("r3", "RSVP for Franny & Roma's 7th Birthday", uid,
                       deadline=None, source_email_id="e3")
    out = db.get_open_decisions(uid)
    tasks = [r["task"] for r in out]
    assert tasks.count("RSVP for Franny & Roma's 7th Birthday") == 1


# ---------------------------------------------------------------------------
# DigestSender gating + render
# ---------------------------------------------------------------------------

def test_needs_you_gate_requires_flag_and_allowlist(monkeypatch):
    db = _mk_db()
    uid_a = db.create_user("alixgrosbard@gmail.com", "g-alix", "Alix")
    uid_b = db.create_user("someone.else@gmail.com", "g-else", "Someone")

    # Flag ON: only an allowlisted email is enabled; everyone else unchanged.
    monkeypatch.setattr(digest_sender, "NEEDS_YOU_ENABLED", True)
    monkeypatch.setattr(digest_sender, "NEEDS_YOU_ALLOWLIST", {"alixgrosbard@gmail.com"})
    on = DigestSender(None, "https://dailynest.io", db, user_id=uid_a)
    off = DigestSender(None, "https://dailynest.io", db, user_id=uid_b)
    assert on._needs_you_enabled is True
    assert off._needs_you_enabled is False

    # Flag OFF (current shipped state): nobody is enabled, even allowlisted.
    monkeypatch.setattr(digest_sender, "NEEDS_YOU_ENABLED", False)
    disabled = DigestSender(None, "https://dailynest.io", db, user_id=uid_a)
    assert disabled._needs_you_enabled is False


def test_needs_you_block_renders_open_items_for_allowlisted_user():
    db = _mk_db()
    uid = db.create_user("alixgrosbard@gmail.com", "g-alix", "Alix")
    db.add_action_item("x1", "RSVP for Field Day picnic", uid,
                       deadline=_iso(2), source_email_id="e1", child_name="Jack")
    sender = DigestSender(gmail_client=None, base_url="https://dailynest.io",
                          database=db, user_id=uid)
    html = sender._v2_render_needs_you_block()
    assert "Needs you" in html
    assert "Field Day picnic" in html


def test_needs_you_block_empty_when_no_open_items():
    db = _mk_db()
    uid = db.create_user("alixgrosbard@gmail.com", "g-alix", "Alix")
    sender = DigestSender(gmail_client=None, base_url="https://dailynest.io",
                          database=db, user_id=uid)
    assert sender._v2_render_needs_you_block() == ""
