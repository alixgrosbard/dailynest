import copy
import json
import re
from datetime import datetime

import pytest

from oneshot_digest import render_oneshot_html


def _source(source_id, mailbox, body):
    return {
        "gmail_id": source_id,
        "source_mailbox_user_id": mailbox,
        "source_timestamp": "2026-09-12 09:00:00",
        "subject": "Pickup policy",
        "body": body,
    }


def _context(db, owner, context_id, source_id, description):
    source = _source(
        source_id, owner,
        f"Pickup policy: {description}",
    )
    result = db.apply_memory_decisions(
        owner,
        {"owner_id": owner, "facts": [], "manifest": {}},
        [{
            "decision_key": context_id,
            "action": "create",
            "kind": "context",
            "context_id": context_id,
            "revision": 0,
            "fields": {
                "title": "Pickup policy",
                "description": description,
            },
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


def _parsed(rows, one_brain=True):
    return {
        "summary": "",
        "events": [],
        "action_items": [],
        "schedule_changes": [],
        "items_to_bring": [],
        "coming_up": [],
        "_memory_context_rows": rows,
        **({"_one_brain_two_layer": True} if one_brain else {}),
    }


def _render(db, owner, parsed):
    return render_oneshot_html(
        db,
        owner,
        parsed,
        base_url="https://dailynest.io",
        now=datetime(2026, 9, 15, 10, 0, 0),
    )


def _context_db_state(db, owner):
    with db._connection() as conn:
        return tuple(conn.execute(
            "SELECT count(*), coalesce(sum(revision), 0) "
            "FROM briefing_context_facts WHERE user_id=?", (owner,)
        ).fetchone()) + (conn.execute(
            "SELECT count(*) FROM briefing_context_parent_decisions "
            "WHERE user_id=?", (owner,)
        ).fetchone()[0],)


def _stable_render(value):
    value = re.sub(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
        "<uuid>", value)
    return re.sub(r"([?&](?:t|d)=)[^&\" ]+", r"\1<token>", value)


def test_public_one_brain_dispatch_renders_bound_contexts_in_writer_order(temp_db):
    owner = temp_db.create_user("normal-context@example.com", "normal-context-google")
    _context(temp_db, owner, "ctx-first", "mail-first", "Maya may pick up Jack.")
    _context(temp_db, owner, "ctx-second", "mail-second", "Maya may pick up Jack.")
    facts = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"]
    by_id = {fact["item_id"]: fact for fact in facts if fact["kind"] == "context"}
    state_before = _context_db_state(temp_db, owner)

    html, text, _ = _render(temp_db, owner, _parsed([
        _row(by_id["ctx-first"], "Today"),
        _row(by_id["ctx-second"], "Later"),
    ]))

    assert html.count('data-dn-context-id="ctx-first"') == 1
    assert html.count('data-dn-context-id="ctx-second"') == 1
    assert html.index("ctx-first") < html.index("ctx-second")
    assert text.count("Pickup policy") == 2
    assert "See email" in html and "Hide" in html
    assert "See email: https://dailynest.io/email/" in text
    assert "Hide: https://dailynest.io/briefing/context/" in text
    assert "+Calendar" not in html + text
    assert "Did it" not in html + text
    assert _context_db_state(temp_db, owner) == state_before


def test_public_legacy_dispatch_renders_explicit_context_without_event_layout_change(temp_db):
    owner = temp_db.create_user("normal-legacy-context@example.com", "normal-legacy-context-google")
    _context(temp_db, owner, "ctx-legacy", "mail-legacy", "Call the school office.")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]

    html, text, _ = _render(temp_db, owner, _parsed(
        [_row(fact, "Tomorrow")], one_brain=False))

    assert 'data-dn-context-id="ctx-legacy"' in html
    assert "Pickup policy" in html and "Call the school office." in html
    assert "TOMORROW" in text
    assert "Pickup policy" in text and "Call the school office." in text
    assert "+Calendar" not in html + text
    assert "Did it" not in html + text


def test_bound_context_does_not_change_event_and_action_controls(temp_db):
    owner = temp_db.create_user("normal-controls-context@example.com", "normal-controls-context-google")
    _context(temp_db, owner, "ctx-controls", "mail-controls", "Keep this context.")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    parsed = _parsed([_row(fact, "Today")])
    from oneshot_digest import persist_one_brain_letter
    persisted = persist_one_brain_letter(
        temp_db, owner, {
            "events": [{
                "title": "Soccer practice", "date": "2026-09-15",
                "time": "4:00 PM", "child": "Jack", "location": "Field",
                "description": "Practice", "gmail_id": "controls-mail",
            }],
            "action_items": [{
                "task": "Pack cleats", "deadline": "2026-09-15",
                "child": "Jack", "gmail_id": "controls-mail",
            }],
            "_one_brain_two_layer": True,
        },
        "https://dailynest.io",
    )
    parsed["events"] = persisted["events"]
    parsed["action_items"] = persisted["action_items"]

    html, text, _ = _render(temp_db, owner, parsed)

    assert "+Calendar" in html
    assert html.count("+Calendar") == 2
    assert html.index("+Calendar") < html.index("See email") < html.index("Hide")
    assert "Soccer practice" in text and "Pack cleats" in text
    context_html = html[html.index('data-dn-context-id="ctx-controls"'):]
    assert "Did it" not in context_html


def test_context_source_proof_failure_preserves_wording_but_only_disables_see_email(temp_db):
    owner = temp_db.create_user("normal-proof-context@example.com", "normal-proof-context-google")
    _context(temp_db, owner, "ctx-proof", "mail-proof", "Maya may pick up Jack.")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    prepared = _row(
        fact,
        "Today",
        fields={
            **fact["fields"],
            "description": "Maya may pick up Jill.",
        },
    )

    html, text, _ = _render(temp_db, owner, _parsed([prepared]))

    assert "Maya may pick up Jill." in html + text
    assert 'aria-disabled="true"' in html
    assert 'href="https://dailynest.io/email/mail-proof?' not in html
    assert "/briefing/context/ctx-proof/hide?" in html


def test_mixed_source_context_proof_preserves_wording_and_disables_see_email(temp_db):
    owner = temp_db.create_user("normal-mixed-context@example.com", "normal-mixed-context-google")
    _context(temp_db, owner, "ctx-mixed", "mail-mixed", "Maya may pick up Jack.")
    with temp_db._connection() as conn:
        row = conn.execute(
            "SELECT evidence_records_json FROM briefing_context_facts "
            "WHERE user_id=? AND context_id=?", (owner, "ctx-mixed"),
        ).fetchone()
        evidence = json.loads(row[0])
        evidence["description"]["source_email_id"] = "other-source"
        conn.execute(
            "UPDATE briefing_context_facts SET evidence_records_json=? "
            "WHERE user_id=? AND context_id=?",
            (json.dumps(evidence), owner, "ctx-mixed"),
        )
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]

    html, text, _ = _render(temp_db, owner, _parsed([_row(fact, "Today")]))

    assert "Maya may pick up Jack." in html + text
    assert 'href="https://dailynest.io/email/mail-mixed?' not in html
    assert 'aria-disabled="true"' in html
    assert "/briefing/context/ctx-mixed/hide?" in html


@pytest.mark.parametrize(
    "claim, value",
    [
        ("owner_id", "wrong-owner"),
        ("kind", "event"),
        ("memory_ref", "mem-wrong"),
        ("context_id", "ctx-wrong"),
    ],
)
def test_tampered_context_identity_keeps_readable_text_without_signed_controls(
        temp_db, claim, value):
    owner = temp_db.create_user("normal-tamper-context@example.com", "normal-tamper-context-google")
    _context(temp_db, owner, "ctx-tamper", "mail-tamper", "Keep this approved wording.")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    prepared = _row(fact, "Today", title="Approved wording survives", **{claim: value})

    html, text, _ = _render(temp_db, owner, _parsed([prepared]))

    assert "Approved wording survives" in html + text
    assert "Keep this approved wording." in html + text
    assert 'aria-disabled="true"' in html
    assert "/briefing/context/ctx-tamper/hide?" not in html
    assert "/briefing/context/ctx-wrong/hide?" not in html


@pytest.mark.parametrize("revision", [False, 0.0, "0"])
def test_non_integer_context_revision_is_not_a_bound_row(temp_db, revision):
    owner = temp_db.create_user("normal-revision-context@example.com", "normal-revision-context-google")
    _context(temp_db, owner, "ctx-revision", "mail-revision", "Keep this readable.")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    prepared = _row(fact, "Today", revision=revision)

    html, text, _ = _render(temp_db, owner, _parsed([prepared]))

    assert "Keep this readable." not in html + text
    assert 'data-dn-context-id="ctx-revision"' not in html
    assert "/briefing/context/ctx-revision/hide?" not in html
    assert "Hide: https://dailynest.io/briefing/context/" not in text


@pytest.mark.parametrize("missing", ["item_id", "memory_ref"])
def test_missing_bound_context_identity_keeps_wording_without_capability(
        temp_db, missing):
    owner = temp_db.create_user("normal-missing-context@example.com", "normal-missing-context-google")
    _context(temp_db, owner, "ctx-missing", "mail-missing", "Readable without capability.")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    prepared = _row(fact, "Today")
    prepared.pop(missing)

    html, text, _ = _render(temp_db, owner, _parsed([prepared]))

    assert "Readable without capability." in html + text
    assert "/briefing/context/ctx-missing/hide?" not in html
    assert "Hide: https://dailynest.io/briefing/context/" not in text


def test_hidden_context_with_forged_memory_ref_is_not_resurrected(temp_db):
    owner = temp_db.create_user("normal-hidden-ref-context@example.com", "normal-hidden-ref-context-google")
    _context(temp_db, owner, "ctx-hidden-ref", "mail-hidden-ref", "Do not resurrect this.")
    fact = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    temp_db.hide_briefing_context(
        owner, "ctx-hidden-ref", decision_id="hide-hidden-ref",
        applied_at="2026-09-15 12:00:00")
    prepared = _row(fact, "Today", memory_ref="mem-forged")

    html, text, _ = _render(temp_db, owner, _parsed([prepared]))

    assert "Do not resurrect this." not in html + text
    assert 'data-dn-context-id="ctx-hidden-ref"' not in html


@pytest.mark.parametrize("state", ["hidden", "stale"])
@pytest.mark.parametrize("claim, value", [
    ("owner_id", "forged-owner"),
    ("memory_ref", "forged-ref"),
    ("kind", "event"),
])
def test_known_context_state_wins_over_forged_identity_claims(
        temp_db, state, claim, value):
    owner = temp_db.create_user(
        f"normal-matrix-{state}-{claim}@example.com",
        f"normal-matrix-{state}-{claim}-google")
    _context(temp_db, owner, "ctx-matrix", "mail-matrix", "Never resurrect this.")
    before = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")
    original = next(f for f in before["facts"] if f["kind"] == "context")
    if state == "hidden":
        temp_db.hide_briefing_context(
            owner, "ctx-matrix", decision_id="hide-matrix",
            applied_at="2026-09-15 12:00:00")
    else:
        source = _source("mail-matrix-new", owner, "Pickup policy: New wording.")
        source["source_timestamp"] = "2026-09-15 09:00:00"
        updated = temp_db.apply_memory_decisions(
            owner, before, [{
                "decision_key": "update-matrix", "action": "update",
                "kind": "context", "context_id": "ctx-matrix",
                "memory_ref": original["memory_ref"],
                "revision": original["revision"],
                "fields": {"context_type": "pickup_policy",
                            "description": "New wording."},
                "source_email_id": source["gmail_id"],
                "source_mailbox_user_id": owner,
                "source_timestamp": source["source_timestamp"],
                "evidence_quote": source["body"],
            }], [source], "update-matrix",
            acceptance_time="2026-09-15 12:00:00")
        assert updated["applied"]
        assert updated["applied"][0]["revision"] > original["revision"]
    prepared = _row(original, "Today", **{claim: value})

    html, text, _ = _render(temp_db, owner, _parsed([prepared]))

    assert "Never resurrect this." not in html + text
    assert 'data-dn-context-id="ctx-matrix"' not in html


@pytest.mark.parametrize("state", ["stale", "hidden", "undone"])
def test_prepared_context_is_not_resurrected_after_newer_parent_state(temp_db, state):
    owner = temp_db.create_user(f"normal-state-{state}@example.com", f"normal-state-{state}-google")
    _context(temp_db, owner, "ctx-state", "mail-state", "Original approved wording.")
    before = temp_db.get_briefing_memory_snapshot(owner, "2026-09-15")
    original = next(f for f in before["facts"] if f["kind"] == "context")
    prepared = _row(original, "Today")

    if state == "stale":
        source = _source("mail-state-new", owner, "Pickup policy: Updated approved wording.")
        source["source_timestamp"] = "2026-09-15 09:00:00"
        updated = temp_db.apply_memory_decisions(
            owner, before, [{
                "decision_key": "ctx-state-update",
                "action": "update",
                "kind": "context",
                "context_id": "ctx-state",
                "memory_ref": original["memory_ref"],
                "revision": original["revision"],
                "fields": {"context_type": "pickup_policy",
                            "description": "Updated approved wording."},
                "source_email_id": source["gmail_id"],
                "source_mailbox_user_id": owner,
                "source_timestamp": source["source_timestamp"],
                "evidence_quote": source["body"],
            }],
            [source],
            "ctx-state-update",
            acceptance_time="2026-09-15 12:00:00",
        )
        assert updated["applied"]
        assert updated["applied"][0]["revision"] > original["revision"]
    elif state == "hidden":
        temp_db.hide_briefing_context(
            owner, "ctx-state", decision_id="hide-state",
            applied_at="2026-09-15 12:00:00")
    else:
        temp_db.hide_briefing_context(
            owner, "ctx-state", decision_id="hide-state",
            applied_at="2026-09-15 12:00:00")
        temp_db.undo_briefing_context_hide(
            owner, "ctx-state", "hide-state",
            applied_at="2026-09-15 13:00:00")

    html, text, _ = _render(temp_db, owner, _parsed([prepared]))

    assert "Original approved wording." not in html + text
    assert 'data-dn-context-id="ctx-state"' not in html


def test_no_context_key_keeps_existing_public_render_shape(temp_db):
    owner = temp_db.create_user("normal-empty-context@example.com", "normal-empty-context-google")
    parsed = {
        "summary": "",
        "events": [],
        "action_items": [],
        "schedule_changes": [],
        "items_to_bring": [],
        "coming_up": [],
        "_one_brain_two_layer": True,
    }

    baseline_html, baseline_text, baseline_subject = _render(
        temp_db, owner, copy.deepcopy(parsed))
    with_context_key_html, with_context_key_text, with_context_key_subject = _render(
        temp_db, owner, {**parsed, "_memory_context_rows": []})

    assert _stable_render(baseline_html) == _stable_render(with_context_key_html)
    assert _stable_render(baseline_text) == _stable_render(with_context_key_text)
    assert baseline_subject == with_context_key_subject
    assert "data-dn-context-id" not in baseline_html
    assert "memory_context" not in baseline_html + baseline_text
