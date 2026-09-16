import copy
import base64
import json
import re
import socket
import urllib.request
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import pytest

from digest_sender import DigestSender
from oneshot_digest import render_oneshot_artifact, render_oneshot_html
from tests.test_briefing_context_normal_render import _ReadOnlyConnection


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


def test_readable_context_without_item_id_still_counts_as_final_survivor(temp_db):
    owner = temp_db.create_user(
        "accounting-missing-id@example.com", "accounting-missing-id-google")
    result = _artifact(temp_db, owner, _parsed([{
        "section": "Today", "memory_ref": "mem-readable",
        "revision": 0, "title": "Readable without canonical ID",
        "fields": {"description": "Still visible."},
    }]))

    assert 'data-dn-context-row="' in result["html"]
    assert "Readable without canonical ID" in result["text"]
    assert result["accounting"]["context_visible_count"] == 1
    assert result["accounting"]["context_truth"] == [{
        "item_id": None, "memory_ref": "mem-readable", "revision": 0,
        "section": "Today",
    }]


def test_duplicate_context_ids_use_distinct_emitted_occurrences_for_survivors(
        temp_db, monkeypatch):
    owner = temp_db.create_user(
        "accounting-duplicate-id@example.com", "accounting-duplicate-id-google")
    _context(temp_db, owner, "ctx-duplicate", "mail-duplicate", "First copy.")
    fact = _fact(temp_db, owner, "ctx-duplicate")
    rows = [
        _row(fact, "Today", fields={**fact["fields"], "description": "First copy."}),
        _row(fact, "Today", fields={**fact["fields"], "description": "Second copy."}),
    ]
    original_finalize = DigestSender._briefing_changes_finalize

    def remove_one_context(self, html, letter_text=None):
        marker = 'data-dn-context-id="ctx-duplicate"'
        start = html.index("<table", html.index(marker) - 200)
        end = html.index("</table>", start) + len("</table>")
        html = html[:start] + html[end:]
        return html, letter_text

    monkeypatch.setattr(DigestSender, "_briefing_changes_finalize",
                        remove_one_context)
    try:
        result = _artifact(temp_db, owner, _parsed(rows))
    finally:
        monkeypatch.setattr(DigestSender, "_briefing_changes_finalize",
                            original_finalize)

    assert result["html"].count('data-dn-context-id="ctx-duplicate"') == 1
    assert result["accounting"]["context_visible_count"] == 1
    assert result["accounting"]["text_visible_row_count"] == 2
    assert result["accounting"]["context_text_parity"] == "mismatch"
    assert result["accounting"]["visible_counts_coherent"] is False


@pytest.mark.parametrize("claim", ["item_id", "memory_ref"])
def test_overlong_identity_claim_cannot_gain_canonical_context_authority(
        temp_db, claim):
    owner = temp_db.create_user(
        f"accounting-overlong-{claim}@example.com",
        f"accounting-overlong-{claim}-google")
    context_id = "c" * 128 if claim == "item_id" else "ctx-overlong"
    _context(temp_db, owner, context_id, "mail-overlong", "Stay readable.")
    fact = _fact(temp_db, owner, context_id)
    overlong = (fact["item_id"] if claim == "item_id"
                else fact["memory_ref"]) + "x"
    prepared = _row(fact, "Today", **{claim: overlong})

    result = _artifact(temp_db, owner, _parsed([prepared]))

    assert "Stay readable." in result["html"] + result["text"]
    assert result["accounting"]["context_visible_count"] == 1
    assert result["accounting"]["context_rejections"] == [{
        "item_id": overlong[:128] if claim == "item_id" else context_id,
        "memory_ref": overlong[:128] if claim == "memory_ref" else fact["memory_ref"],
        "reason": "unknown_identity",
    }]
    assert f"/briefing/context/{context_id}/hide?" not in result["html"]


@pytest.mark.parametrize("claim", ["item_id", "memory_ref"])
def test_control_character_identity_claim_is_readable_but_unbound(
        temp_db, claim):
    owner = temp_db.create_user(
        f"accounting-control-{claim}@example.com",
        f"accounting-control-{claim}-google")
    _context(temp_db, owner, "ctx-control", "mail-control", "Control-safe wording.")
    fact = _fact(temp_db, owner, "ctx-control")
    prepared = _row(fact, "Today", **{claim: fact[claim] + "\x00"})

    result = _artifact(temp_db, owner, _parsed([prepared]))

    assert "Control-safe wording." in result["html"] + result["text"]
    assert result["accounting"]["context_visible_count"] == 1
    assert f"/briefing/context/{fact['item_id']}/hide?" not in result["html"]


@pytest.mark.parametrize("bad_value", [{"nested": "id"}, ["id"], True])
def test_accounting_diagnostics_never_stringify_nested_identity_or_revision(
        temp_db, bad_value):
    owner = temp_db.create_user(
        "accounting-diagnostics@example.com", "accounting-diagnostics-google")
    result = _artifact(temp_db, owner, _parsed([{
        "section": "Today", "item_id": bad_value,
        "memory_ref": {"secret": "do-not-leak"},
        "revision": {"raw": "revision-payload"},
        "title": "Readable malformed identity", "fields": {},
    }]))

    accounting = result["accounting"]
    assert accounting["context_input_status"] == "supplied"
    assert accounting["context_truth"][0]["item_id"] is None
    assert accounting["context_truth"][0]["memory_ref"] is None
    assert accounting["context_truth"][0]["revision"] is None
    assert accounting["context_rejections"][0]["item_id"] is None
    assert accounting["context_rejections"][0]["memory_ref"] is None
    assert "do-not-leak" not in json.dumps(accounting)
    assert "revision-payload" not in json.dumps(accounting)


def test_malformed_context_container_is_invalid_not_empty_input(temp_db):
    owner = temp_db.create_user(
        "accounting-invalid-container@example.com",
        "accounting-invalid-container-google")
    result = _artifact(temp_db, owner, _parsed(
        {"section": "Today", "title": "Not a row list"}))

    accounting = result["accounting"]
    assert accounting["context_input_status"] == "invalid"
    assert accounting["context_rejections"] == [{
        "item_id": None, "memory_ref": None,
        "reason": "invalid_input_container",
    }]


def test_unavailable_accounting_counts_are_explicitly_unavailable(temp_db):
    owner = temp_db.create_user(
        "accounting-unavailable@example.com", "accounting-unavailable-google")
    sender = DigestSender(None, "https://dailynest.io", temp_db, user_id=owner)
    sender._v2_renderer_accounting({"_memory_context_rows": []})
    accounting = sender._v2_renderer_accounting({"_memory_context_rows": []})

    assert accounting["context_count_available"] is False
    assert accounting["operational_count_available"] is False
    assert accounting["visible_count_available"] is False
    assert accounting["context_visible_count"] is None
    assert accounting["operational_visible_count"] is None
    assert accounting["visible_row_count"] is None


def test_context_recursive_keep_restores_outer_emission_ledger(temp_db, monkeypatch):
    owner = temp_db.create_user(
        "accounting-recursive-keep@example.com", "accounting-recursive-keep-google")
    sender = DigestSender(None, "https://dailynest.io", temp_db, user_id=owner)
    sender._v2_rendered_context_rows = ["outer-row"]
    sender._v2_rendered_context_items = [{"item_id": "outer-id"}]
    sender._v2_rendered_context_markers = ["outer-marker"]
    sender._v2_context_rejection_records = [{"reason": "outer"}]
    sender._memory_context_rejections = [{"reason": "outer"}]
    sender._v2_context_occurrence_next = 1
    sender.FINAL_BYTE_BUDGET = 1
    monkeypatch.setattr(sender, "_generate_html_v2", lambda *_args: (
        setattr(sender, "_v2_rendered_context_rows", ["inner-row"]) or
        setattr(sender, "_v2_rendered_context_items", [{"item_id": "inner-id"}]) or
        setattr(sender, "_v2_rendered_context_markers", ["inner-marker"]) or
        setattr(sender, "_memory_context_rejections", [{"reason": "inner"}]) or
        "inner"))
    monkeypatch.setattr(sender, "_is_oneshot_render", lambda: False)

    kept = sender._v2_compact_rerender_if_needed("outer", {}, 0)

    assert kept == "outer"
    assert sender._v2_rendered_context_rows == ["outer-row"]
    assert sender._v2_rendered_context_items == [{"item_id": "outer-id"}]
    assert sender._v2_rendered_context_markers == ["outer-marker"]
    assert sender._memory_context_rejections == [{"reason": "outer"}]


def test_context_recursive_discarded_outer_uses_inner_emission_ledger(
        temp_db, monkeypatch):
    owner = temp_db.create_user(
        "accounting-recursive-discard@example.com",
        "accounting-recursive-discard-google")
    sender = DigestSender(None, "https://dailynest.io", temp_db, user_id=owner)
    sender._v2_rendered_context_rows = ["outer-row"]
    sender._v2_rendered_context_items = [{"item_id": "outer-id"}]
    sender._v2_rendered_context_markers = ["outer-marker"]
    sender._memory_context_rejections = [{"reason": "outer"}]
    sender._v2_context_occurrence_next = 1
    sender.FINAL_BYTE_BUDGET = 10

    def inner_render(*_args):
        sender._v2_rendered_context_rows = ["inner-row"]
        sender._v2_rendered_context_items = [{"item_id": "inner-id"}]
        sender._v2_rendered_context_markers = ["inner-marker"]
        sender._memory_context_rejections = [{"reason": "inner"}]
        return "i"

    monkeypatch.setattr(sender, "_generate_html_v2", inner_render)
    monkeypatch.setattr(sender, "_is_oneshot_render", lambda: False)

    kept = sender._v2_compact_rerender_if_needed("outer-too-large", {}, 0)

    assert kept == "i"
    assert sender._v2_rendered_context_rows == ["inner-row"]
    assert sender._v2_rendered_context_items == [{"item_id": "inner-id"}]
    assert sender._v2_rendered_context_markers == ["inner-marker"]
    assert sender._memory_context_rejections == [{"reason": "inner"}]


@pytest.mark.parametrize("tier", ["compact", "hard_fit"])
def test_context_recursive_exception_restores_outer_ledger_and_rejections(
        temp_db, monkeypatch, tier):
    owner = temp_db.create_user(
        f"accounting-recursive-error-{tier}@example.com",
        f"accounting-recursive-error-{tier}-google")
    sender = DigestSender(None, "https://dailynest.io", temp_db, user_id=owner)
    sender._v2_rendered_context_rows = ["outer-row"]
    sender._v2_rendered_context_items = [{"item_id": "outer-id"}]
    sender._v2_rendered_context_markers = ["outer-marker"]
    sender._memory_context_rejections = [{"reason": "outer"}]
    sender._v2_context_occurrence_next = 1
    sender.FINAL_BYTE_BUDGET = 1
    sender.HARD_FIT_CEILING = 1
    monkeypatch.setattr(sender, "_generate_html_v2",
                        lambda *_args: (_ for _ in ()).throw(
                            RuntimeError("discarded recursive render")))
    monkeypatch.setattr(sender, "_is_oneshot_render", lambda: False)

    if tier == "compact":
        kept = sender._v2_compact_rerender_if_needed("outer", {}, 0)
    else:
        kept = sender._v2_hard_fit_rerender_if_needed("outer", {}, 0)

    assert kept == "outer"
    assert sender._v2_rendered_context_rows == ["outer-row"]
    assert sender._v2_rendered_context_items == [{"item_id": "outer-id"}]
    assert sender._v2_rendered_context_markers == ["outer-marker"]
    assert sender._memory_context_rejections == [{"reason": "outer"}]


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
    original_connection = temp_db._connection
    sqlite_attempts = []

    @contextmanager
    def read_only_connection():
        with original_connection() as connection:
            yield _ReadOnlyConnection(connection, sqlite_attempts)

    monkeypatch.setattr(temp_db, "_connection", read_only_connection)
    transport_attempts = []

    def deny_transport(name):
        def blocked(*args, **kwargs):
            transport_attempts.append(name)
            raise AssertionError(name)
        return blocked

    monkeypatch.setattr(socket, "create_connection",
                        deny_transport("socket.create_connection"))
    monkeypatch.setattr(socket.socket, "connect",
                        deny_transport("socket.socket.connect"))
    monkeypatch.setattr(socket.socket, "connect_ex",
                        deny_transport("socket.socket.connect_ex"))
    monkeypatch.setattr(socket.socket, "sendto",
                        deny_transport("socket.socket.sendto"))
    monkeypatch.setattr(socket.socket, "send",
                        deny_transport("socket.socket.send"))
    monkeypatch.setattr(socket.socket, "sendall",
                        deny_transport("socket.socket.sendall"))
    monkeypatch.setattr(urllib.request, "urlopen",
                        deny_transport("urllib.request.urlopen"))
    try:
        import requests
    except ImportError:
        requests = None
    if requests is not None:
        monkeypatch.setattr(
            requests.sessions.Session, "request",
            deny_transport("requests.sessions.Session.request"))

    result = _artifact(temp_db, owner, _parsed([_row(fact, "Today")]))

    assert result["accounting"]["visible_row_count"] == 1
    assert sqlite_attempts == []
    assert transport_attempts == []
    temp_db._connection = original_connection
    assert temp_db.get_briefing_memory_snapshot(owner, "2026-09-15") == state_before
    assert Path(temp_db.db_path).read_bytes() == bytes_before
