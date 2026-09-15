"""Writer normalization to the real context apply API on both backends."""

from copy import deepcopy

from briefing_memory import (
    normalize_context_memory_updates,
    normalize_new_context_proposals,
)

from tests.test_briefing_memory_persistence import memory_db


def _source(source_id, mailbox, stamp, body):
    return {
        "gmail_id": source_id,
        "source_mailbox_user_id": mailbox,
        "source_timestamp": stamp,
        "subject": "Pickup policy",
        "body": body,
    }


def test_normalized_context_create_update_roundtrip_preserves_old_evidence(
        memory_db):
    owner = memory_db.create_user(
        "normalized-writer@example.com", "normalized-writer-google")
    create_source = _source(
        "writer-create-mail", "co-parent-mailbox", "2026-09-12 09:00:00",
        "Pickup policy: Aunt Maya may pick up Jack after school. Contact: "
        "555-0100.")
    empty_snapshot = {"owner_id": owner, "facts": [], "manifest": {}}
    proposal = {
        "_memory_response_scope": "writer-scope",
        "response_ref": "pickup-context",
        "reason": "remember the current pickup policy",
        "fields": {
            "context_type": "pickup_policy",
            "description": "Aunt Maya may pick up Jack after school.",
            "contact": "555-0100",
        },
        "source_email_id": create_source["gmail_id"],
        "source_mailbox_user_id": create_source["source_mailbox_user_id"],
        "source_timestamp": create_source["source_timestamp"],
        "evidence_quote": create_source["body"],
        "field_quotes": {
            "description": "Pickup policy: Aunt Maya may pick up Jack after school.",
            "contact": "Contact: 555-0100.",
        },
    }
    create_mapping = {
        "writer-scope": {
            "pickup-context": {
                "owner_id": owner,
                "kind": "context",
                "context_id": "ctx-normalized-writer",
                "decision_key": "writer-create-key",
            }
        }
    }
    normalized_create = normalize_new_context_proposals(
        empty_snapshot, [proposal], create_mapping,
        build_id="writer-create-build", acceptance_time="2026-09-15 03:00:00",
        current_sources=[create_source])
    assert normalized_create["rejected"] == []
    assert not normalized_create["pending"]
    create_result = memory_db.apply_memory_decisions(
        owner, empty_snapshot, normalized_create["validated"],
        [create_source], "writer-create-build",
        acceptance_time="2026-09-15 03:00:00")
    assert create_result["applied"][0]["context_id"] == "ctx-normalized-writer"

    before = memory_db.get_briefing_memory_snapshot(owner, "2026-09-15")
    fact = next(item for item in before["facts"] if item["kind"] == "context")
    old_contact_evidence = deepcopy(fact["evidence_records"]["contact"])
    update_source = {
        "source_email_id": "writer-update-mail",
        "source_mailbox_id": "other-parent-mailbox",
        "source_timestamp": "2026-09-13T09:00:00+00:00",
        "subject": "Pickup policy",
        "body": "Updated pickup policy: Uncle Jordan may pick up Jack after "
        "school. "
        "Contact remains 555-0100.",
    }
    original_update_source = deepcopy(update_source)
    update = {
        "kind": "context", "memory_ref": fact["memory_ref"],
        "item_id": fact["item_id"], "context_id": fact["item_id"],
        "revision": fact["revision"], "action": "update",
        "reason": "the co-parent source updates the instructions",
        "fields": {
            "description": "Uncle Jordan may pick up Jack after school.",
        },
        "email_id": update_source["source_email_id"],
        "source_mailbox_id": update_source["source_mailbox_id"],
        "source_timestamp": update_source["source_timestamp"],
        "evidence_quote": update_source["body"],
        "field_quotes": {
            "description": "Uncle Jordan may pick up Jack after school.",
        },
    }
    original_update = deepcopy(update)
    update_mapping = {
        fact["memory_ref"]: {
            "owner_id": owner, "kind": "context",
            "context_id": fact["item_id"],
            "decision_key": "writer-update-key", "revision": fact["revision"],
        }
    }
    normalized_update = normalize_context_memory_updates(
        before, [update], update_mapping, build_id="writer-update-build",
        acceptance_time="2026-09-15 03:01:00",
        current_sources=[update_source])
    assert update == original_update
    assert update_source == original_update_source
    assert normalized_update == normalize_context_memory_updates(
        before, [update], update_mapping, build_id="writer-update-build",
        acceptance_time="2026-09-15 03:01:00",
        current_sources=[update_source])
    assert normalized_update["rejected"] == []
    assert normalized_update["validated"][0]["fields"] == {
        "description": "Uncle Jordan may pick up Jack after school."
    }
    assert "values" not in normalized_update["validated"][0]
    application_input = deepcopy(normalized_update["validated"])
    update_result = memory_db.apply_memory_decisions(
        owner, before, application_input, [update_source],
        "writer-update-build", acceptance_time="2026-09-15 03:01:00")
    assert application_input == normalized_update["validated"]
    assert update_source == original_update_source
    assert update_result["applied"][0]["revision"] == fact["revision"] + 1

    after = memory_db.get_briefing_memory_snapshot(owner, "2026-09-15")
    updated_fact = next(item for item in after["facts"] if item["kind"] == "context")
    assert updated_fact["fields"]["contact"] == "555-0100"
    assert updated_fact["fields"]["description"] == (
        "Uncle Jordan may pick up Jack after school.")
    assert updated_fact["evidence_records"]["contact"] == old_contact_evidence
    assert updated_fact["evidence_records"]["description"]["source_email_id"] == (
        "writer-update-mail")
    assert updated_fact["evidence_records"]["description"][
        "source_mailbox_user_id"] == "other-parent-mailbox"

    retry = memory_db.apply_memory_decisions(
        owner, before, normalized_update["validated"], [update_source],
        "writer-update-build", acceptance_time="2026-09-15 03:01:00")
    assert retry["applied"] == []
    assert retry["reused"]
