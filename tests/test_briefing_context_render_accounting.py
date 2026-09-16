import copy
import base64
import json
import re
from datetime import datetime
from pathlib import Path

import pytest

from oneshot_digest import render_oneshot_artifact, render_oneshot_html


def _source(source_id, mailbox, body):
    return {
        "gmail_id": source_id,
        "source_mailbox_user_id": mailbox,
        "source_timestamp": "2026-09-12 09:00:00",
        "subject": "Pickup policy",
        "body": body,
    }


def _context(db, owner, context_id, source_id, description):
    source = _source(source_id, owner, f"Pickup policy: {description}")
    result = db.apply_memory_decisions(
        owner,
        {"owner_id": owner, "facts": [], "manifest": {}},
        [{
            "decision_key": context_id,
            "action": "create",
            "kind": "context",
            "context_id": context_id,
            "revision": 0,
            "fields": {"title": "Pickup policy", "description": description},
            "source_email_id": source_id,
            "source_mailbox_user_id": owner,
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"],
        }],
        [source],
        f"build-{context_id}",
        acceptance_time="2026-09-14 03:00:00",
    )
    assert result["applied"]


def _row(fact, section, **overrides):
    row = copy.deepcopy(fact)
    row["section"] = section
    row.update(overrides)
    return row


def _parsed(rows_marker=None, *, one_brain=True, include_event=False):
    parsed = {
        "summary": "",
        "events": ([{
            "title": "Soccer practice", "date": "2026-09-15",
            "time": "4:00 PM", "child": "Jack", "location": "Field",
            "description": "Practice", "gmail_id": "event-mail",
        }] if include_event else []),
        "action_items": [],
        "schedule_changes": [],
        "items_to_bring": [],
        "coming_up": [],
    }
    if rows_marker is not None:
        parsed["_memory_context_rows"] = rows_marker
    if one_brain:
        parsed["_one_brain_two_layer"] = True
    return parsed


def _render(db, owner, parsed, *, one_brain=True):
    return render_oneshot_html(
        db, owner, parsed, base_url="https://dailynest.io",
        now=datetime(2026, 9, 15, 10, 0, 0),
    )


def _artifact(db, owner, parsed):
    return render_oneshot_artifact(
        db, owner, parsed, base_url="https://dailynest.io",
        now=datetime(2026, 9, 15, 10, 0, 0),
    )


def _fact(db, owner, context_id):
    return next(f for f in db.get_briefing_memory_snapshot(
        owner, "2026-09-15")["facts"]
                if f.get("item_id") == context_id)


def _update_context(db, owner, original, context_id, description):
    source_id = f"mail-{context_id}-new"
    source = _source(source_id, owner, f"Pickup policy: {description}")
    source["source_timestamp"] = "2026-09-15 09:00:00"
    result = db.apply_memory_decisions(
        owner,
        db.get_briefing_memory_snapshot(owner, "2026-09-15"),
        [{
            "decision_key": f"update-{context_id}",
            "action": "update",
            "kind": "context",
            "context_id": context_id,
            "memory_ref": original["memory_ref"],
            "revision": original["revision"],
            "fields": {"context_type": "pickup_policy",
                        "description": description},
            "source_email_id": source_id,
            "source_mailbox_user_id": owner,
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"],
        }],
        [source],
        f"build-update-{context_id}",
        acceptance_time="2026-09-15 12:00:00",
    )
    assert result["applied"]
    assert result["applied"][0]["revision"] > original["revision"]


def _stable(value):
    value = re.sub(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
        "<uuid>", value)
    return re.sub(r"((?:\?|&|&amp;)(?:t|d)=)[^&\" ]+", r"\1<token>", value)


def test_opt_in_accounting_counts_context_without_contaminating_operational_ledger(
        temp_db, monkeypatch):
    owner = temp_db.create_user("accounting-mixed@example.com", "accounting-mixed-google")
    _context(temp_db, owner, "ctx-mixed", "mail-mixed", "Call the school office.")
    fact = _fact(temp_db, owner, "ctx-mixed")
    result = _artifact(temp_db, owner, _parsed(
        [_row(fact, "Today")], include_event=True))

    assert result["html"].count('data-dn-context-id="ctx-mixed"') == 1
    assert "Call the school office." in result["text"]
    accounting = result["accounting"]
    assert accounting["operational_visible_count"] == 1
    assert accounting["context_visible_count"] == 1
    assert accounting["visible_row_count"] == 2
    assert accounting["context_rejections"] == []
    assert all(kind != "context" for kind, _item in accounting["operational_truth"])
    assert "dn-briefing-snapshot" not in result["html"]


def test_context_is_not_added_to_enabled_operational_change_snapshot(
        temp_db, monkeypatch):
    owner = temp_db.create_user(
        "accounting-snapshot@example.com", "accounting-snapshot-google")
    _context(temp_db, owner, "ctx-snapshot", "mail-snapshot",
             "Snapshot must exclude this context.")
    fact = _fact(temp_db, owner, "ctx-snapshot")
    parsed = _parsed([_row(fact, "Today")], include_event=True)
    parsed["events"][0]["event_id"] = "event-snapshot"
    monkeypatch.setenv("BRIEFING_CHANGES_ENABLED", "1")
    monkeypatch.setenv("BRIEFING_CHANGES_ALLOWLIST", "accounting-snapshot@example.com")

    result = _artifact(temp_db, owner, parsed)
    match = re.search(r"<!--dn-briefing-snapshot:([A-Za-z0-9_-]+)-->",
                      result["html"])
    assert match
    snapshot = json.loads(base64.urlsafe_b64decode(
        match.group(1) + "=" * (-len(match.group(1)) % 4)))
    assert [item["identity"] for item in snapshot["items"]] == [
        "event:event-snapshot"]
    assert "ctx-snapshot" not in json.dumps(snapshot)
    assert result["accounting"]["operational_visible_count"] == 1
    assert result["accounting"]["context_visible_count"] == 1


@pytest.mark.parametrize("one_brain", [True, False])
def test_context_only_accounting_is_coherent_across_html_and_text(
        temp_db, one_brain):
    owner = temp_db.create_user(
        f"accounting-only-{one_brain}@example.com",
        f"accounting-only-{one_brain}-google")
    _context(temp_db, owner, "ctx-only", "mail-only", "Keep this context.")
    fact = _fact(temp_db, owner, "ctx-only")
    result = _artifact(temp_db, owner, _parsed(
        [_row(fact, "Today")], one_brain=one_brain))

    assert result["html"].count('data-dn-context-id="ctx-only"') == 1
    assert result["text"].count("Keep this context.") == 1
    accounting = result["accounting"]
    assert accounting["operational_visible_count"] == 0
    assert accounting["context_visible_count"] == 1
    assert accounting["visible_row_count"] == 1
    assert accounting["text_visible_row_count"] == 1
    assert accounting["context_rejections"] == []


def test_context_survivor_counts_distinct_identical_text_rows_by_identity(temp_db):
    owner = temp_db.create_user("accounting-siblings@example.com", "accounting-siblings-google")
    _context(temp_db, owner, "ctx-a", "mail-a", "Same wording.")
    _context(temp_db, owner, "ctx-b", "mail-b", "Same wording.")
    facts = {f["item_id"]: f for f in temp_db.get_briefing_memory_snapshot(
        owner, "2026-09-15")["facts"] if f.get("kind") == "context"}
    result = _artifact(temp_db, owner, _parsed([
        _row(facts["ctx-a"], "Today"),
        _row(facts["ctx-b"], "Today"),
    ]))

    assert result["html"].count("Same wording.") == 2
    assert result["accounting"]["context_visible_count"] == 2
    assert result["accounting"]["visible_row_count"] == 2
    assert {row["item_id"] for row in
            result["accounting"]["context_truth"]} == {"ctx-a", "ctx-b"}


def test_empty_context_helper_output_is_not_a_visible_survivor(temp_db):
    owner = temp_db.create_user(
        "accounting-empty-row@example.com", "accounting-empty-row-google")
    result = _artifact(temp_db, owner, _parsed([{
        "section": "Today", "item_id": "ctx-empty", "memory_ref": "mem-empty",
        "revision": 0, "fields": {},
    }]))

    assert 'data-dn-context-id="ctx-empty"' not in result["html"]
    assert "ctx-empty" not in result["text"]
    assert result["accounting"]["context_input_count"] == 1
    assert result["accounting"]["context_visible_count"] == 0
    assert result["accounting"]["visible_row_count"] == 0


def test_readable_unknown_context_is_visible_but_rejection_is_bounded_and_stable(
        temp_db):
    owner = temp_db.create_user("accounting-unknown@example.com", "accounting-unknown-google")
    row = {
        "section": "Today", "item_id": "ctx-missing", "memory_ref": "mem-missing",
        "revision": 0, "title": "Approved wording", "fields": {
            "description": "Keep this readable.",
        },
        "source_quote": "SECRET RAW SOURCE SHOULD NOT ESCAPE",
    }
    result = _artifact(temp_db, owner, _parsed([row]))
    accounting = result["accounting"]

    assert "Keep this readable." in result["html"] + result["text"]
    assert accounting["context_visible_count"] == 1
    assert accounting["context_rejections"] == [{
        "item_id": "ctx-missing", "memory_ref": "mem-missing",
        "reason": "unknown_identity",
    }]
    assert "SECRET RAW SOURCE SHOULD NOT ESCAPE" not in result["html"] + result["text"]
    assert "SECRET RAW SOURCE SHOULD NOT ESCAPE" not in json.dumps(accounting)
    assert "/briefing/context/ctx-missing/hide?" not in result["html"]


@pytest.mark.parametrize("one_brain", [True, False])
@pytest.mark.parametrize("state", ["hidden", "stale"])
def test_accounting_omits_hidden_and_stale_rows_after_sqlite_state_changes(
        temp_db, one_brain, state):
    owner = temp_db.create_user(
        f"accounting-{state}-{one_brain}@example.com",
        f"accounting-{state}-{one_brain}-google")
    _context(temp_db, owner, "ctx-state", "mail-state", "Original wording.")
    original = _fact(temp_db, owner, "ctx-state")
    if state == "hidden":
        assert temp_db.hide_briefing_context(
            owner, "ctx-state", decision_id="hide-accounting",
            applied_at="2026-09-15 12:00:00")["applied"]
    else:
        _update_context(temp_db, owner, original, "ctx-state", "Updated wording.")

    result = _artifact(temp_db, owner, _parsed(
        [_row(original, "Today")], one_brain=one_brain))

    assert "Original wording." not in result["html"] + result["text"]
    assert result["accounting"]["context_visible_count"] == 0
    assert result["accounting"]["visible_row_count"] == 0
    assert result["accounting"]["context_rejections"]
    assert result["accounting"]["context_rejections"][0]["item_id"] == "ctx-state"
    assert result["accounting"]["context_rejections"][0]["reason"] in {
        "active_parent_hide", "inactive_parent_state", "stale_revision",
    }


@pytest.mark.parametrize("one_brain", [True, False])
def test_accounting_keeps_paraphrased_context_as_visible_survivor(
        temp_db, one_brain):
    owner = temp_db.create_user(
        f"accounting-paraphrase-{one_brain}@example.com",
        f"accounting-paraphrase-{one_brain}-google")
    _context(temp_db, owner, "ctx-paraphrase", "mail-paraphrase",
             "Original wording.")
    fact = _fact(temp_db, owner, "ctx-paraphrase")
    prepared = _row(
        fact, "Today",
        fields={**fact["fields"], "description": "Paraphrased wording."},
    )

    result = _artifact(temp_db, owner, _parsed(
        [prepared], one_brain=one_brain))

    assert "Paraphrased wording." in result["html"] + result["text"]
    assert "Original wording." not in result["html"] + result["text"]
    assert result["accounting"]["context_visible_count"] == 1
    assert result["accounting"]["context_truth"][0]["item_id"] == "ctx-paraphrase"


@pytest.mark.parametrize("parsed, expected_status", [
    (_parsed(), "absent"),
    (_parsed([], one_brain=True), "empty"),
])
def test_accounting_distinguishes_no_context_input_from_empty_context_input(
        temp_db, parsed, expected_status):
    owner = temp_db.create_user("accounting-input-state@example.com", "accounting-input-state-google")
    result = _artifact(temp_db, owner, parsed)

    accounting = result["accounting"]
    assert accounting["context_input_status"] == expected_status
    assert accounting["context_visible_count"] == 0
    assert accounting["context_rejections"] == []


def test_existing_render_tuple_remains_compatible_and_uses_same_artifact_pass(
        temp_db):
    owner = temp_db.create_user("accounting-compat@example.com", "accounting-compat-google")
    _context(temp_db, owner, "ctx-compat", "mail-compat", "Compatibility wording.")
    fact = _fact(temp_db, owner, "ctx-compat")
    parsed = _parsed([_row(fact, "Today")])

    legacy = _render(temp_db, owner, copy.deepcopy(parsed))
    opt_in = _artifact(temp_db, owner, copy.deepcopy(parsed))

    assert _stable(legacy[0]) == _stable(opt_in["html"])
    assert _stable(legacy[1]) == _stable(opt_in["text"])
    assert legacy[2] == opt_in["subject"]


def test_accounting_render_is_sql_read_only(temp_db, monkeypatch):
    owner = temp_db.create_user("accounting-read-only@example.com", "accounting-read-only-google")
    _context(temp_db, owner, "ctx-read-only", "mail-read-only", "Read only.")
    fact = _fact(temp_db, owner, "ctx-read-only")
    state_before = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")
    bytes_before = Path(temp_db.db_path).read_bytes()
    result = _artifact(temp_db, owner, _parsed([_row(fact, "Today")]))

    assert result["accounting"]["visible_row_count"] == 1
    assert temp_db.get_briefing_memory_snapshot(owner, "2026-09-15") == state_before
    assert Path(temp_db.db_path).read_bytes() == bytes_before
