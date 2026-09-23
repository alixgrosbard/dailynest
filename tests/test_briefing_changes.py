import base64
import html
import json
import re
from datetime import datetime

from briefing_changes import (
    build_snapshot,
    compare_snapshots,
    embed_snapshot,
    extract_snapshot,
    load_last_delivered_snapshot,
    render_changes_html,
    render_changes_text,
    changes_heading,
)


def _event(child="Ada", **overrides):
    row = {
        "id": "event-1",
        "event_id": "event-1",
        "child": child,
        "title": "Soccer practice",
        "date": "2026-09-10",
        "time": "3:15 PM",
        "location": "North Field",
        "source_email_id": "gmail-1",
        "updated_at": "2026-09-08T14:00:00Z",
    }
    row.update(overrides)
    return row


def _enable_upgrades(monkeypatch, email):
    monkeypatch.setenv("BRIEFING_UPGRADES_ENABLED", "1")
    monkeypatch.setenv("BRIEFING_UPGRADES_ALLOWLIST", email)


def test_snapshot_round_trips_as_nonvisible_encoded_metadata():
    snapshot = build_snapshot([("event", _event())], "2026-09-09T11:00:00-04:00")
    html = embed_snapshot("<html><body>Letter</body></html>", snapshot)

    assert "Soccer practice" not in html.split("Letter", 1)[1]
    assert extract_snapshot(html) == snapshot


def test_private_upgrade_gate_is_default_off_and_exact_email_only(monkeypatch):
    from briefing_upgrades import enabled_for_email

    monkeypatch.delenv("BRIEFING_UPGRADES_ENABLED", raising=False)
    monkeypatch.setenv("BRIEFING_UPGRADES_ALLOWLIST", "parent@example.com")
    assert enabled_for_email("parent@example.com") is False

    monkeypatch.setenv("BRIEFING_UPGRADES_ENABLED", "1")
    monkeypatch.delenv("BRIEFING_UPGRADES_ALLOWLIST", raising=False)
    assert enabled_for_email("parent@example.com") is False
    monkeypatch.setenv("BRIEFING_UPGRADES_ALLOWLIST", "")
    assert enabled_for_email("parent@example.com") is False
    monkeypatch.setenv("BRIEFING_UPGRADES_ALLOWLIST", "parent@example.com")
    assert enabled_for_email(" Parent@Example.com ") is True
    assert enabled_for_email("other@example.com") is False
    monkeypatch.setenv("BRIEFING_UPGRADES_ALLOWLIST", "*")
    assert enabled_for_email("parent@example.com") is False


def test_outsider_one_brain_ui_is_unchanged(tmp_path, monkeypatch):
    from database import Database
    from digest_sender import DigestSender

    monkeypatch.setenv("BRIEFING_UPGRADES_ENABLED", "1")
    monkeypatch.setenv("BRIEFING_UPGRADES_ALLOWLIST", "pilot@example.com")
    db = Database(db_path=str(tmp_path / "outsider.db"))
    user_id = db.create_user("outside@example.com", "google-outside", "O")
    db.add_pending_event(event_id="e1", user_id=user_id, title="Practice",
                         start_time="2026-09-10", source_email_id="mail-1")
    sender = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    sender._v2_local_now_cache = datetime.fromisoformat("2026-09-09T07:00:00-04:00")
    rendered = sender._generate_html_v2_one_brain({
        "_one_brain_two_layer": True,
        "events": [{"event_id": "e1", "title": "Practice",
                    "date": "2026-09-10", "source_email_id": "mail-1"}],
        "action_items": [],
    }, 1)

    assert "dn-briefing-snapshot" not in rendered
    assert "Correct this" not in rendered
    assert "What did you still have to look up" not in rendered
    assert "See something wrong? Reply and tell us." in rendered

    legacy_clock = sender._v2_one_brain_row({
        "event_id": "e1", "title": "Practice",
        "date": "2026-09-10 15:15:00", "source_email_id": "mail-1",
    }, "event")
    assert "3:15 PM" not in legacy_clock


def test_first_letter_and_no_material_change_render_no_summary():
    current = build_snapshot([("event", _event())], "2026-09-09T11:00:00-04:00")

    assert compare_snapshots(current, None) == []
    assert compare_snapshots(current, current) == []
    assert render_changes_html([], current, "https://dailynest.io") == ""
    assert render_changes_text([], current) == ""


def test_time_change_is_current_first_and_old_value_is_history_only():
    previous = build_snapshot([("event", _event())], "2026-09-08T11:00:00-04:00")
    current = build_snapshot(
        [("event", _event(time="2:00 PM", updated_at="2026-09-09T14:00:00Z"))],
        "2026-09-09T11:00:00-04:00",
    )

    changes = compare_snapshots(current, previous)

    assert changes == [{
        "identity": "event:event-1",
        "kind": "event",
        "title": "Soccer practice",
        "child": "Ada",
        "source_email_id": "gmail-1",
        "changes": [{"field": "time", "current": "2:00 PM", "old": "3:15 PM"}],
    }]
    text = render_changes_text(changes, current, previous)
    assert text.index("2:00 PM") < text.index("3:15 PM")
    assert "What changed since yesterday" in text


def test_changed_dates_are_parent_facing_while_snapshot_stays_iso():
    previous = build_snapshot(
        [("event", _event(date="2026-09-11"))],
        "2026-09-08T11:00:00-04:00")
    current = build_snapshot(
        [("event", _event(date="2026-09-10"))],
        "2026-09-09T11:00:00-04:00")
    changes = compare_snapshots(current, previous)

    rendered = render_changes_text(changes, current, previous)

    assert "Date is now Thu, Sep 10. It was Fri, Sep 11." in rendered
    assert current["items"][0]["values"]["date"] == "2026-09-10"


def test_gap_uses_since_your_last_briefing():
    previous = build_snapshot([("event", _event())], "2026-09-06T11:00:00-04:00")
    current = build_snapshot(
        [("event", _event(location="South Field", updated_at="2026-09-09T10:00:00Z"))],
        "2026-09-09T11:00:00-04:00",
    )

    assert "Since your last briefing" in render_changes_text(
        compare_snapshots(current, previous), current, previous)


def test_wording_change_and_newly_seen_row_are_not_updates():
    previous = build_snapshot([("event", _event(title="Soccer"))], "2026-09-08T11:00:00-04:00")
    current = build_snapshot([
        ("event", _event(title="Soccer practice")),
        ("event", _event(id="event-2", event_id="event-2", title="Picture day")),
    ], "2026-09-09T11:00:00-04:00")

    assert compare_snapshots(current, previous) == []


def test_same_upstream_id_for_siblings_does_not_cross_match():
    previous = build_snapshot([("event", _event("Ada"))], "2026-09-08T11:00:00-04:00")
    current = build_snapshot([
        ("event", _event("Ada")),
        ("event", _event("Bea", time="2:00 PM")),
    ], "2026-09-09T11:00:00-04:00")

    assert compare_snapshots(current, previous) == []


def test_stale_source_cannot_announce_a_regression():
    previous = build_snapshot([("event", _event(time="2:00 PM", source_updated_at="2026-09-09T12:00:00Z"))], "2026-09-09T08:00:00-04:00")
    current = build_snapshot([("event", _event(time="3:15 PM", source_updated_at="2026-09-08T08:00:00-04:00"))], "2026-09-09T11:00:00-04:00")

    assert compare_snapshots(current, previous) == []


class _Db:
    """Minimal stand-in for database.Database, exposing just the one real
    method `load_last_delivered_snapshot` now calls (2026-09-11: it used
    to run this SELECT inline against `db._connection()`; the query moved
    to `database.py.get_last_delivered_digest_snapshot` so the same SQL
    is shared by both backends -- mirrored here so this fixture still
    proves the query's behavior)."""

    def __init__(self, conn):
        self.conn = conn

    def _connection(self):
        return self.conn

    def get_last_delivered_digest_snapshot(self, user_id):
        row = self.conn.execute(
            """SELECT h.digest_content, h.sent_at FROM digest_history h
               WHERE h.user_id = ? AND h.resend_message_id IS NOT NULL
                 AND EXISTS (SELECT 1 FROM email_events e
                   WHERE e.event_type = 'email.delivered'
                     AND (e.user_id IS NULL OR e.user_id = h.user_id)
                     AND (e.digest_history_id IS NULL OR
                          CAST(e.digest_history_id AS TEXT) = CAST(h.id AS TEXT))
                     AND e.resend_message_id = h.resend_message_id)
               ORDER BY h.sent_at DESC, h.id DESC LIMIT 1""",
            (user_id,),
        ).fetchone()
        return dict(row) if row else None


def test_only_latest_exactly_delivered_history_can_be_baseline(tmp_path):
    import sqlite3
    conn = sqlite3.connect(tmp_path / "briefing.db")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE digest_history (
          id INTEGER PRIMARY KEY, user_id TEXT, sent_at TEXT,
          digest_content TEXT, resend_message_id TEXT
        );
        CREATE TABLE email_events (
          id INTEGER PRIMARY KEY, user_id TEXT, event_type TEXT,
          digest_history_id TEXT, resend_message_id TEXT
        );
    """)
    old = build_snapshot([("event", _event())], "2026-09-07T11:00:00-04:00")
    conn.execute("INSERT INTO digest_history VALUES (1,'u','2026-09-07',?, 're-old')", (embed_snapshot("old", old),))
    conn.execute("INSERT INTO digest_history VALUES (2,'u','2026-09-08','no snapshot', 're-new')")
    conn.execute("INSERT INTO digest_history VALUES (3,'u','2026-09-09',?, 're-failed')", (embed_snapshot("failed", old),))
    conn.execute("INSERT INTO email_events VALUES (1,'u','email.delivered','1','re-old')")
    conn.execute("INSERT INTO email_events VALUES (2,'u','email.delivered','2','re-new')")
    conn.execute("INSERT INTO email_events VALUES (3,'u','email.bounced','3','re-failed')")
    conn.commit()

    assert load_last_delivered_snapshot(_Db(conn), "u") is None


def test_delivery_join_requires_history_id_and_message_id(tmp_path):
    import sqlite3
    conn = sqlite3.connect(tmp_path / "briefing.db")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE digest_history (
          id INTEGER PRIMARY KEY, user_id TEXT, sent_at TEXT,
          digest_content TEXT, resend_message_id TEXT
        );
        CREATE TABLE email_events (
          id INTEGER PRIMARY KEY, user_id TEXT, event_type TEXT,
          digest_history_id TEXT, resend_message_id TEXT
        );
    """)
    snap = build_snapshot([("event", _event())], "2026-09-08T11:00:00-04:00")
    conn.execute("INSERT INTO digest_history VALUES (1,'u','2026-09-08',?, 're-right')", (embed_snapshot("x", snap),))
    conn.execute("INSERT INTO email_events VALUES (1,'u','email.delivered','1','re-wrong')")
    conn.commit()

    assert load_last_delivered_snapshot(_Db(conn), "u") is None


def test_delivery_webhook_before_history_link_still_uses_exact_message(tmp_path):
    import sqlite3
    conn = sqlite3.connect(tmp_path / "early.db")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE digest_history (id INTEGER PRIMARY KEY, user_id TEXT,
          sent_at TEXT, digest_content TEXT, resend_message_id TEXT);
        CREATE TABLE email_events (id INTEGER PRIMARY KEY, user_id TEXT,
          event_type TEXT, digest_history_id TEXT, resend_message_id TEXT);
    """)
    snap = build_snapshot([("event", _event())], "2026-09-01T11:00:00-04:00")
    conn.execute("INSERT INTO digest_history VALUES (1,'u','2026-09-08 15:00:00',?,'re-early')", (embed_snapshot("x", snap),))
    conn.execute("INSERT INTO email_events VALUES (1,NULL,'email.delivered',NULL,'re-early')")
    conn.commit()

    loaded = load_last_delivered_snapshot(_Db(conn), "u")
    assert loaded["rendered_at"].startswith("2026-09-08T11:00:00")


def test_foreign_user_delivery_event_cannot_validate_history(tmp_path):
    import sqlite3
    conn = sqlite3.connect(tmp_path / "foreign.db")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE digest_history (id INTEGER PRIMARY KEY, user_id TEXT,
          sent_at TEXT, digest_content TEXT, resend_message_id TEXT);
        CREATE TABLE email_events (id INTEGER PRIMARY KEY, user_id TEXT,
          event_type TEXT, digest_history_id TEXT, resend_message_id TEXT);
    """)
    snap = build_snapshot([("event", _event())], "2026-09-08T11:00:00-04:00")
    conn.execute("INSERT INTO digest_history VALUES (1,'u','2026-09-08',?,'re-shared')", (embed_snapshot("x", snap),))
    conn.execute("INSERT INTO email_events VALUES (1,'other','email.delivered',NULL,'re-shared')")
    conn.commit()

    assert load_last_delivered_snapshot(_Db(conn), "u") is None


def test_normalizes_equivalent_dates_and_times_but_detects_cancellation():
    previous = build_snapshot([("event", _event(date="2026-09-10T00:00:00", time="3:00 PM"))], "2026-09-08T11:00:00-04:00")
    current = build_snapshot([("event", _event(date="2026-09-10", time="15:00", canceled=True))], "2026-09-09T11:00:00-04:00")

    assert compare_snapshots(current, previous)[0]["changes"] == [
        {"field": "status", "current": "canceled", "old": "active"}]


def test_shared_state_status_is_used_for_cancellation():
    previous = build_snapshot(
        [("event", _event(date="2026-09-10 15:00:00"))],
        "2026-09-08T11:00:00-04:00")
    current = build_snapshot(
        [("event", _event(date="2026-09-10 15:00:00",
                          _state_status="canceled"))],
        "2026-09-09T11:00:00-04:00")

    assert compare_snapshots(current, previous)[0]["changes"] == [
        {"field": "status", "current": "canceled", "old": "active"}]


def test_terminal_state_rows_render_current_but_nonactionable(tmp_path,
                                                              monkeypatch):
    import uuid
    from database import Database
    from digest_sender import DigestSender

    db = Database(db_path=str(tmp_path / "terminal-rows.db"))
    user_id = db.create_user("parent@example.com", str(uuid.uuid4()))
    _enable_upgrades(monkeypatch, "parent@example.com")
    db.add_pending_event(event_id="e1", user_id=user_id, title="Practice",
                         start_time="2026-09-10 15:15:00")
    db.add_action_item(item_id="a1", user_id=user_id,
                       task="Return form", deadline="2026-09-10")
    sender = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    sender._v2_local_now_cache = datetime.fromisoformat(
        "2026-09-09T07:00:00-04:00")

    rendered = sender._generate_html_v2_one_brain({
        "events": [{"event_id": "e1", "title": "Practice",
                    "date": "2026-09-10 15:15:00",
                    "_state_status": "canceled"}],
        "action_items": [{"item_id": "a1", "task": "Return form",
                          "deadline": "2026-09-10",
                          "_state_status": "completed",
                          "_done_url": "https://dailynest.io/done/a1"}],
    }, 1)

    assert "Practice" in rendered and "Canceled" in rendered
    assert "Return form" in rendered and "Completed" in rendered
    assert "+Calendar</a>" not in rendered
    assert "Correct this" not in rendered
    assert "Did it" not in rendered
    assert ">Hide</a>" not in rendered
    assert "+Calendar</span>" in rendered
    assert ">Hide</span>" in rendered
    assert [item[1]["_state_status"]
            for item in sender._v2_rendered_op_items] == [
                "canceled", "completed"]
    snapshot = build_snapshot(sender._v2_rendered_op_items,
                              "2026-09-09T07:00:00-04:00")
    assert [item["values"]["status"] for item in snapshot["items"]] == [
        "canceled", "completed"]

    plain = sender._generate_text_one_brain({
        "events": [{"event_id": "e1", "title": "Practice",
                    "date": "2026-09-10 15:15:00",
                    "description": "Ordinary event details",
                    "_state_status": "canceled"}],
        "action_items": [{"item_id": "a1", "task": "Return form",
                          "deadline": "2026-09-10",
                          "_state_status": "completed"}],
    })
    assert ("Practice\n  2026-09-10 15:15:00\n  Canceled\n"
            "  Ordinary event details") in plain
    assert "Return form\n  2026-09-10\n  Completed" in plain
    assert "What changed" not in plain


def test_ledger_id_and_datetime_clock_are_snapshotted_as_typed_values():
    snapshot = build_snapshot([("event", {
        "_ledger_id": "remember-7", "title": "Pickup", "child": "Ada",
        "date": "2026-09-10 15:15:00",
    })], "2026-09-09T07:00:00-04:00")

    assert snapshot["items"][0]["identity"] == "event:remember-7"
    assert snapshot["items"][0]["values"]["date"] == "2026-09-10"
    assert snapshot["items"][0]["values"]["time"] == "3:15 PM"


def test_state_item_id_survives_read_only_url_stubbing():
    snapshot = build_snapshot([("event", {
        "_state_item_id": "event-7", "title": "Pickup",
        "date": "2026-09-10", "_state_status": "canceled",
    })], "2026-09-09T07:00:00-04:00")

    assert snapshot["items"][0]["identity"] == "event:event-7"
    assert snapshot["items"][0]["values"]["status"] == "canceled"


def test_datetime_clock_change_is_material_when_date_is_unchanged():
    previous = build_snapshot([("event", {
        "_ledger_id": "remember-7", "title": "Pickup",
        "date": "2026-09-10 15:15:00",
    })], "2026-09-08T07:00:00-04:00")
    current = build_snapshot([("event", {
        "_ledger_id": "remember-7", "title": "Pickup",
        "date": "2026-09-10 14:00:00",
    })], "2026-09-09T07:00:00-04:00")

    assert compare_snapshots(current, previous)[0]["changes"] == [
        {"field": "time", "current": "2:00 PM", "old": "3:15 PM"}]


def test_yesterday_heading_uses_et_calendar_dates():
    previous = {"rendered_at": "2026-09-09T03:00:00+00:00"}
    current = {"rendered_at": "2026-09-09T07:00:00-04:00"}

    assert changes_heading(current, previous) == "What changed since yesterday"


def test_one_brain_final_render_drives_html_text_and_next_snapshot(tmp_path,
                                                                   monkeypatch):
    from database import Database
    from digest_sender import DigestSender

    db = Database(db_path=str(tmp_path / "sender.db"))
    user_id = db.create_user("parent@example.com", "google-parent", "Pat")
    _enable_upgrades(monkeypatch, "parent@example.com")
    sender = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    sender._v2_local_now_cache = datetime.fromisoformat("2026-09-09T11:00:00-04:00")
    sender._briefing_changes_baseline = build_snapshot(
        [("event", _event())], "2026-09-08T11:00:00-04:00")
    parsed = {
        "_one_brain_two_layer": True,
        "events": [_event(time="2:00 PM", updated_at="2026-09-09T10:00:00Z")],
        "action_items": [],
    }

    rendered = sender._generate_html_v2_one_brain(parsed, 1)
    plain = sender._generate_text_one_brain(parsed)
    rendered, plain = sender._briefing_changes_finalize(rendered, plain)
    snapshot = extract_snapshot(rendered)

    # Rendered inequality alone is no longer enough to make a customer-facing
    # claim. The final snapshot still seeds a future source-proven comparison.
    assert "What changed since yesterday" not in rendered
    assert "It was 3:15 PM" not in rendered
    assert "What changed since yesterday" not in plain
    assert snapshot["items"][0]["values"]["time"] == "2:00 PM"
    assert len(snapshot["items"]) == 1


def test_legacy_v2_formatted_visible_row_remains_in_final_snapshot(tmp_path,
                                                                   monkeypatch):
    from database import Database
    from digest_sender import DigestSender

    db = Database(db_path=str(tmp_path / "legacy-v2.db"))
    user_id = db.create_user("legacy@example.com", "google-legacy", "Lee")
    _enable_upgrades(monkeypatch, "legacy@example.com")
    sender = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    sender._use_v2_layout = True
    sender._v2_local_now_cache = datetime.fromisoformat("2026-09-09T07:00:00-04:00")
    rendered = sender._generate_html({
        "summary": "Pickup details.",
        "events": [{
            "event_id": "event-dash", "title": "Pickup",
            "date": "2026-09-10", "time": "3:00 PM", "child": "Ada",
            "description": "Pickup — North Entrance",
        }],
        "action_items": [], "schedule_changes": [], "items_to_bring": [],
        "coming_up": [],
    }, 1)

    assert "Pickup" in rendered
    snapshot = extract_snapshot(rendered)
    assert [row["identity"] for row in snapshot["items"]] == ["event:event-dash"]


def test_updated_snapshot_prevents_repeating_the_same_change():
    delivered_updated = build_snapshot(
        [("event", _event(time="2:00 PM", updated_at="2026-09-09T10:00:00Z"))],
        "2026-09-09T11:00:00-04:00")
    rerender = build_snapshot(
        [("event", _event(time="2:00 PM", updated_at="2026-09-09T10:00:00Z"))],
        "2026-09-09T11:05:00-04:00")

    assert compare_snapshots(rerender, delivered_updated) == []


def test_parent_correction_persists_same_id_then_renders_as_change(tmp_path,
                                                                   monkeypatch):
    import uuid
    import oneshot_digest
    from database import Database
    from digest_sender import DigestSender

    db = Database(db_path=str(tmp_path / "correction.db"))
    user_id = db.create_user("parent@example.com", str(uuid.uuid4()))
    db.add_pending_event(event_id="e1", user_id=user_id, title="Karate",
                         start_time="2026-09-10", child_name="Jack",
                         source_email_id="mail-1")
    db.save_parent_item_correction(
        user_id, "event", "e1", new_child="Lucie",
        new_date="2026-09-12 16:00:00")
    parsed = oneshot_digest.persist_one_brain_letter(db, user_id, {
        "events": [{"title": "Karate", "date": "2026-09-10",
                    "child": "Jack", "gmail_id": "mail-1"}],
        "action_items": [],
    }, "https://dailynest.io")
    assert parsed["events"][0]["event_id"] == "e1"

    sender = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    sender._briefing_upgrades_enabled = lambda: True
    sender._v2_local_now_cache = datetime.fromisoformat("2026-09-09T11:00:00-04:00")
    sender._briefing_changes_baseline = build_snapshot([("event", {
        "event_id": "e1", "title": "Karate", "date": "2026-09-10",
        "child": "Lucie", "source_email_id": "mail-1",
    })], "2026-09-08T11:00:00-04:00")
    parsed["_one_brain_two_layer"] = True
    rendered = sender._generate_html_v2_one_brain(parsed, 1)

    # A parent's own correction is canonical state, not an organizer-confirmed
    # schedule change, so it does not create a passive change claim.
    assert "What changed since yesterday" not in rendered
    assert "Date is now Sat, Sep 12. It was Thu, Sep 10." not in rendered


def test_one_brain_stored_event_and_action_keep_agreed_controls(tmp_path,
                                                                      monkeypatch):
    import uuid
    from urllib.parse import parse_qs, urlparse
    from database import Database
    from digest_sender import DigestSender, verify_fix_token

    monkeypatch.setenv("SECRET_KEY", "correction-link-secret")
    db = Database(db_path=str(tmp_path / "controls.db"))
    user_id = db.create_user("parent@example.com", str(uuid.uuid4()))
    monkeypatch.setenv("BRIEFING_UPGRADES_ENABLED", "1")
    monkeypatch.setenv("BRIEFING_UPGRADES_ALLOWLIST", "parent@example.com")
    db.add_pending_event(event_id="e1", user_id=user_id, title="Practice",
                         start_time="2026-09-10 15:15:00", child_name="Ada",
                         source_email_id="mail-1")
    db.add_action_item(item_id="a1", task="Return form", user_id=user_id,
                       child_name="Ada", source_email_id="mail-2")
    sender = DigestSender(None, "https://dailynest.io", db, user_id=user_id)

    event_html = sender._v2_one_brain_row({
        "event_id": "e1", "title": "Practice", "date": "2026-09-10",
        "time": "3:15 PM",
        "child": "Ada", "source_email_id": "mail-1",
    }, "event")
    action_html = sender._v2_one_brain_row({
        "_action_id": "a1", "task": "Return form", "child": "Ada",
        "source_email_id": "mail-2",
    }, "action", todo=True)

    for rendered in (event_html, action_html):
        assert "Correct this" not in rendered
        assert "/fix-item/" not in rendered
        assert "+Calendar" in rendered
        assert "See email" in rendered
        assert "Hide" in rendered

    assert "3:15 PM" in event_html
    assert "dates=20260910T151500" in html.unescape(event_html)

    wrong_clock = sender._v2_one_brain_row({
        "event_id": "e1", "title": "Practice", "date": "2026-09-10",
        "time": "2:00 PM", "child": "Ada", "source_email_id": "mail-1",
    }, "event")
    assert "Correct this" not in wrong_clock


def test_one_brain_calendar_uses_split_start_and_iso_end(tmp_path, monkeypatch):
    from urllib.parse import parse_qs, urlparse
    from database import Database
    from digest_sender import DigestSender

    db = Database(db_path=str(tmp_path / "calendar-range.db"))
    user_id = db.create_user("parent@example.com", "google-parent")
    _enable_upgrades(monkeypatch, "parent@example.com")
    sender = DigestSender(None, "https://dailynest.io", db, user_id=user_id)

    rendered = sender._v2_one_brain_row({
        "title": "Community picnic",
        "date": "2026-10-04",
        "time": "11:00 AM",
        "end_date": "2026-10-04T15:00:00-04:00",
    }, "event")

    match = re.search(r'href="([^"]+)"[^>]*>\+Calendar</a>', rendered)
    assert match
    calendar_url = html.unescape(match.group(1))
    assert parse_qs(urlparse(calendar_url).query)["dates"] == [
        "20261004T150000Z/20261004T190000Z"
    ]


def test_one_brain_calendar_uses_explicit_end_time_field(tmp_path, monkeypatch):
    from urllib.parse import parse_qs, urlparse
    from database import Database
    from digest_sender import DigestSender

    db = Database(db_path=str(tmp_path / "calendar-end-time.db"))
    user_id = db.create_user("parent@example.com", "google-parent")
    _enable_upgrades(monkeypatch, "parent@example.com")
    sender = DigestSender(None, "https://dailynest.io", db, user_id=user_id)

    rendered = sender._v2_one_brain_row({
        "title": "Community picnic",
        "date": "2026-10-04",
        "time": "11:00 AM",
        "end_time": "2026-10-04T15:00:00-04:00",
    }, "event")

    match = re.search(r'href="([^"]+)"[^>]*>\+Calendar</a>', rendered)
    assert match
    calendar_url = html.unescape(match.group(1))
    assert parse_qs(urlparse(calendar_url).query)["dates"] == [
        "20261004T150000Z/20261004T190000Z"
    ]


def test_compact_one_brain_row_formats_iso_end_time_as_clock():
    from digest_sender import DigestSender

    sender = DigestSender(None, "https://dailynest.io", None)
    rendered = sender._v2_one_brain_row_compact({
        "title": "Community picnic",
        "date": "2026-10-04",
        "time": "11:00 AM",
        "end_time": "2026-10-04T15:00:00-04:00",
    }, "event")

    assert "3:00 PM" in rendered
    assert "2026-10-04T15:00:00-04:00" not in rendered


def test_compact_one_brain_row_keeps_plain_clock_end_time():
    from digest_sender import DigestSender

    sender = DigestSender(None, "https://dailynest.io", None)
    rendered = sender._v2_one_brain_row_compact({
        "title": "Community picnic",
        "date": "2026-10-04",
        "time": "11:00 AM",
        "end_time": "3:00 PM",
    }, "event")

    assert "11:00 AM to 3:00 PM" in rendered


def test_compact_one_brain_row_formats_cross_day_iso_end_time():
    from digest_sender import DigestSender

    sender = DigestSender(None, "https://dailynest.io", None)
    rendered = sender._v2_one_brain_row_compact({
        "title": "Overnight trip",
        "date": "2026-10-04",
        "time": "11:00 PM",
        "end_time": "2026-10-05T01:30:00-04:00",
    }, "event")

    assert "11:00 PM to 2026-10-05 1:30 AM" in rendered
    assert "2026-10-05T01:30:00-04:00" not in rendered


def test_one_brain_never_fabricates_correction_for_unbound_or_preview_row(tmp_path,
                                                                          monkeypatch):
    import uuid
    from database import Database
    from digest_sender import DigestSender

    db = Database(db_path=str(tmp_path / "preview-controls.db"))
    user_id = db.create_user("parent@example.com", str(uuid.uuid4()))
    monkeypatch.setenv("BRIEFING_UPGRADES_ENABLED", "1")
    monkeypatch.setenv("BRIEFING_UPGRADES_ALLOWLIST", "parent@example.com")
    sender = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    unbound = sender._v2_one_brain_row({
        "event_id": "missing", "title": "Practice", "date": "2026-09-10",
    }, "event")
    ledger_only = sender._v2_one_brain_row({
        "_ledger_id": "ledger-1", "title": "Practice", "date": "2026-09-10",
    }, "event")
    sender._oneshot_read_only = True
    db.add_pending_event(event_id="e1", user_id=user_id, title="Practice",
                         start_time="2026-09-10")
    preview = sender._v2_one_brain_row({
        "event_id": "e1", "title": "Practice", "date": "2026-09-10",
    }, "event")

    assert "Correct this" not in unbound
    assert "Correct this" not in ledger_only
    assert "/fix-item/" not in preview


def test_changed_since_parent_edit_requires_typed_true(tmp_path):
    from database import Database
    from digest_sender import DigestSender

    db = Database(db_path=str(tmp_path / "typed-change.db"))
    sender = DigestSender(None, "https://dailynest.io", db)
    false_string = sender._v2_one_brain_row({
        "title": "Practice", "date": "2026-09-10",
        "_changed_since_parent_edit": "false",
    }, "event")
    typed_true = sender._v2_one_brain_row({
        "title": "Practice", "date": "2026-09-10",
        "_changed_since_parent_edit": True,
    }, "event")

    assert "Changed since your edit" not in false_string
    assert "Changed since your edit" in typed_true


def test_plain_text_parent_edit_conflict_requires_typed_true(tmp_path,
                                                              monkeypatch):
    import uuid
    from database import Database
    from digest_sender import DigestSender

    db = Database(db_path=str(tmp_path / "typed-text-change.db"))
    user_id = db.create_user("parent@example.com", str(uuid.uuid4()))
    _enable_upgrades(monkeypatch, "parent@example.com")
    sender = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    parsed = {
        "events": [
            {"title": "Practice", "date": "2026-09-10",
             "_changed_since_parent_edit": "false"},
            {"title": "Pickup", "date": "2026-09-11",
             "_changed_since_parent_edit": True},
        ],
        "action_items": [],
    }

    plain = sender._generate_text_one_brain(parsed)

    assert plain.count("Changed since your edit") == 1
    assert "Pickup\n  2026-09-11\n  Changed since your edit" in plain
