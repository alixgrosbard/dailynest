"""Synthetic SQLite contract tests for ordered context composition."""

import copy
import hashlib
import json
import sqlite3

import pytest

from briefing_memory_composition import (
    ContextCompositionError,
    apply_context_update_chain,
    compose_context_update_chain,
    RetryableSQLiteConflict,
    _digest,
    validate_frozen_context_update_chain,
)
from database import Database


def _source(source_id, stamp, body):
    return {
        "gmail_id": source_id,
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": stamp,
        "subject": "Family context",
        "body": body,
    }


def _update(ref, source, fields, *, reason="writer update", response_scope=None,
            quote=None):
    result = {
        "kind": "context",
        "action": "update",
        "memory_ref": ref,
        "revision": 0,
        "fields": fields,
        "source_email_id": source["gmail_id"],
        "source_mailbox_user_id": source["source_mailbox_user_id"],
        "source_timestamp": source["source_timestamp"],
        "evidence_quote": quote or source["body"],
        "reason": reason,
    }
    if response_scope is not None:
        result["response_scope"] = response_scope
    return result


@pytest.fixture
def memory_case(tmp_path):
    database = Database(str(tmp_path / "composition.db"))
    owner = database.create_user("composition@example.com", "composition-google")
    original = _source(
        "mail-0", "2026-09-12 09:00:00",
        "Pickup policy: Aunt Maya may pick up Jack. Contact: 555-0100.",
    )
    create = {
        "decision_key": "initial-context",
        "kind": "context",
        "action": "create",
        "context_id": "ctx-pickup",
        "revision": 0,
        "fields": {
            "context_type": "pickup_policy",
            "description": "Aunt Maya may pick up Jack.",
            "contact": "555-0100",
        },
        "source_email_id": original["gmail_id"],
        "source_mailbox_user_id": original["source_mailbox_user_id"],
        "source_timestamp": original["source_timestamp"],
        "evidence_quote": original["body"],
        "reason": "initial context",
    }
    database.apply_memory_decisions(
        owner, {"owner_id": owner, "facts": [], "manifest": {}},
        [create], [original], "initial-build", acceptance_time="2026-09-13 03:00:00",
    )
    snapshot = database.get_briefing_memory_snapshot(owner, "2026-09-14")
    return database, owner, snapshot, original


def _chain(case, updates, sources):
    database, owner, snapshot, _ = case
    return compose_context_update_chain(
        snapshot, updates, sources, owner_id=owner, build_id="composition-build",
        acceptance_time="2026-09-14 03:00:00",
    )


def _three_step(case):
    snapshot = case[2]
    ref = snapshot["facts"][0]["memory_ref"]
    sources = [
        _source("mail-1", "2026-09-13 09:00:00", "Title: One."),
        _source("mail-2", "2026-09-14 09:00:00", "Contact: 555-0199."),
        _source("mail-3", "2026-09-15 09:00:00", "Policy: Pickup ends at six."),
    ]
    updates = [_update(ref, sources[0], {"title": "One"}),
               _update(ref, sources[1], {"contact": "555-0199"}),
               _update(ref, sources[2], {"policy": "Pickup ends at six."})]
    result = _chain(case, updates, sources)
    assert result["complete"] and len(result["chain"]["steps"]) == 3
    return result["chain"], sources, ref


def test_two_sparse_updates_are_source_clock_ordered_and_apply_one_step_at_a_time(memory_case):
    database, owner, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    later = _source("mail-2", "2026-09-14 09:00:00", "Contact: 555-0199.")
    earlier = _source("mail-1", "2026-09-13 09:00:00", "Title: Pickup plan.")
    updates = [
        _update(ref, later, {"contact": "555-0199"}),
        _update(ref, earlier, {"title": "Pickup plan"}),
    ]
    result = _chain(memory_case, updates, [later, earlier])
    assert result["complete"] is True
    chain = result["chain"]
    assert [step["source"]["source_email_id"] for step in chain["steps"]] == ["mail-1", "mail-2"]
    assert [step["expected_revision"] for step in chain["steps"]] == [0, 1]
    with database._connection() as conn:
        conn.execute("BEGIN")
        first = apply_context_update_chain(conn, chain, [later, earlier], owner_id=owner)
        assert first["complete"] is False and first["remaining"]
        conn.commit()
    with database._connection() as conn:
        conn.execute("BEGIN")
        second = apply_context_update_chain(conn, chain, [later, earlier], step_index=1, owner_id=owner)
        assert second["complete"] is True and second["applied"][0]["revision"] == 2
        conn.commit()
    fact = database.get_briefing_memory_snapshot(owner, "2026-09-14")["facts"][0]
    assert fact["fields"]["title"] == "Pickup plan"
    assert fact["fields"]["contact"] == "555-0199"
    assert fact["evidence_records"]["description"]["source_email_id"] == "mail-0"


def test_sequential_same_field_uses_original_revision_and_proof(memory_case):
    database, owner, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    first_source = _source("mail-1", "2026-09-13 09:00:00", "Description: Pickup is after school.")
    second_source = _source("mail-2", "2026-09-14 09:00:00", "Description: Pickup is before school.")
    result = _chain(memory_case, [
        _update(ref, second_source, {"description": "Pickup is before school."}),
        _update(ref, first_source, {"description": "Pickup is after school."}),
    ], [first_source, second_source])
    assert result["complete"] is True
    assert [step["fields"]["description"] for step in result["chain"]["steps"]] == [
        "Pickup is after school.", "Pickup is before school."
    ]
    assert result["chain"]["steps"][1]["expected_revision"] == 1
    for index in range(2):
        with database._connection() as conn:
            conn.execute("BEGIN")
            applied = apply_context_update_chain(
                conn, result["chain"], [first_source, second_source],
                step_index=index, owner_id=owner)
            assert applied["applied"]
            conn.commit()
    fact = database.get_briefing_memory_snapshot(owner, "2026-09-14")["facts"][0]
    assert fact["fields"]["description"] == "Pickup is before school."
    assert fact["evidence_records"]["description"]["source_email_id"] == "mail-2"


def test_equal_source_clock_is_ambiguous_and_not_certified(memory_case):
    _, _, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    one = _source("mail-1", "2026-09-13 09:00:00", "Title: One.")
    two = _source("mail-2", "2026-09-13 09:00:00", "Contact: 555-0199.")
    result = _chain(memory_case, [_update(ref, one, {"title": "One"}),
                                  _update(ref, two, {"contact": "555-0199"})], [one, two])
    assert result["complete"] is False and result["chain"] is None
    assert any("clocks" in item.get("reason", "") for item in result["rejected"])


def test_invalid_sibling_blocks_valid_subset(memory_case):
    _, _, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    valid_source = _source("mail-1", "2026-09-13 09:00:00", "Title: One.")
    invalid_source = _source("mail-2", "2026-09-14 09:00:00", "Contact: 555-0199.")
    result = _chain(memory_case, [
        _update(ref, valid_source, {"title": "One"}),
        _update(ref, invalid_source, {"contact": 123}),
    ], [valid_source, invalid_source])
    assert result["complete"] is False and result["chain"] is None
    assert result["remaining"]


def test_distinct_context_targets_cannot_share_a_chain(memory_case):
    database, owner, snapshot, original = memory_case
    second_source = _source("mail-second", "2026-09-13 08:00:00", "Second policy.")
    create = {
        "decision_key": "second-context",
        "kind": "context",
        "action": "create",
        "context_id": "ctx-second",
        "revision": 0,
        "fields": {"context_type": "other", "description": "Second policy."},
        "source_email_id": second_source["gmail_id"],
        "source_mailbox_user_id": second_source["source_mailbox_user_id"],
        "source_timestamp": second_source["source_timestamp"],
        "evidence_quote": second_source["body"],
        "reason": "second context",
    }
    database.apply_memory_decisions(owner, {"owner_id": owner, "facts": [], "manifest": {}},
                                    [create], [second_source], "second-build",
                                    acceptance_time="2026-09-13 10:00:00")
    snapshot = database.get_briefing_memory_snapshot(owner, "2026-09-09")
    facts = {fact["item_id"]: fact for fact in snapshot["facts"]}
    first_ref = facts["ctx-pickup"]["memory_ref"]
    second_ref = facts["ctx-second"]["memory_ref"]
    one = _source("mail-3", "2026-09-14 08:00:00", "Title: One.")
    two = _source("mail-4", "2026-09-14 09:00:00", "Title: One.")
    result = compose_context_update_chain(
        snapshot, [_update(first_ref, one, {"title": "One"}),
                   _update(second_ref, two, {"title": "One"})], [one, two],
        owner_id=owner, build_id="composition-build", acceptance_time="2026-09-15 03:00:00")
    assert result["complete"] is False and result["chain"] is None
    assert any(item.get("reason") == "single_target_required" for item in result["rejected"])


def test_chain_contains_no_source_body_and_rejects_checksum_valid_malformed_types(memory_case):
    _, _, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    source = _source("mail-1", "2026-09-13 09:00:00", "Title: One. Private provider payload.")
    chain = _chain(memory_case, [_update(ref, source, {"title": "One"}, quote="Title: One.")], [source])["chain"]
    encoded = json.dumps(chain, sort_keys=True)
    assert "Private provider payload" not in encoded
    malformed = copy.deepcopy(chain)
    malformed["steps"][0]["step_index"] = True
    malformed["digest"] = hashlib.sha256(json.dumps(
        {key: value for key, value in malformed.items() if key != "digest"},
        sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()).hexdigest()
    with pytest.raises(ContextCompositionError, match="step_index"):
        validate_frozen_context_update_chain(malformed)


@pytest.mark.parametrize("field, value", [
    ("source_email_id", "other-mail"),
    ("source_version", "0" * 64),
    ("evidence_quote", "Title: Other."),
])
def test_checksum_valid_evidence_binding_mismatch_is_rejected_before_apply(memory_case, field, value):
    database, owner, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    source = _source("mail-1", "2026-09-13 09:00:00", "Title: One.")
    chain = _chain(memory_case, [_update(ref, source, {"title": "One"})], [source])["chain"]
    malformed = copy.deepcopy(chain)
    malformed["steps"][0]["evidence_records"]["title"][field] = value
    malformed["steps"][0]["decision"]["evidence_records"]["title"][field] = value
    malformed["digest"] = _digest({key: value for key, value in malformed.items() if key != "digest"})
    with pytest.raises(ContextCompositionError, match="(?:evidence binding|source proof)"):
        validate_frozen_context_update_chain(malformed)
    with database._connection() as conn:
        conn.execute("BEGIN")
        with pytest.raises(ContextCompositionError, match="(?:evidence binding|source proof)"):
            apply_context_update_chain(conn, malformed, [source], owner_id=owner)
        assert conn.execute(
            "SELECT revision FROM briefing_context_facts WHERE context_id='ctx-pickup'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT count(*) FROM briefing_memory_receipts WHERE user_id=? AND build_id=?",
            (owner, "composition-build"),
        ).fetchone()[0] == 0
        conn.rollback()


@pytest.mark.parametrize("container, field, value", [
    ("source_evidence", "source_email_id", "other-mail"),
    ("source_quotes", "title", "Title: Other."),
])
def test_checksum_valid_duplicate_source_proof_cannot_disagree(memory_case, container, field, value):
    _, _, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    source = _source("mail-1", "2026-09-13 09:00:00", "Title: One.")
    chain = _chain(memory_case, [_update(ref, source, {"title": "One"})], [source])["chain"]
    malformed = copy.deepcopy(chain)
    if container == "source_evidence":
        malformed["steps"][0]["source"]["evidence_records"]["title"][field] = value
    else:
        malformed["steps"][0]["source"]["field_quotes"][field] = value
    malformed["digest"] = _digest({key: value for key, value in malformed.items() if key != "digest"})
    with pytest.raises(ContextCompositionError, match="(?:source proof|evidence binding)"):
        validate_frozen_context_update_chain(malformed)


def test_caller_transaction_survives_and_unrelated_writes_commit(memory_case):
    database, owner, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    source = _source("mail-1", "2026-09-13 09:00:00", "Title: One.")
    chain = _chain(memory_case, [_update(ref, source, {"title": "One"})], [source])["chain"]
    with database._connection() as conn:
        conn.execute("BEGIN")
        conn.execute("UPDATE users SET display_name=? WHERE id=?", ("before", owner))
        result = apply_context_update_chain(conn, chain, [source], owner_id=owner)
        conn.execute("UPDATE users SET display_name=? WHERE id=?", ("after", owner))
        assert result["complete"] is True
        assert conn.in_transaction
        conn.commit()
    with database._connection() as conn:
        assert conn.execute("SELECT display_name FROM users WHERE id=?", (owner,)).fetchone()[0] == "after"


def test_missing_prefix_cannot_apply_later_step(memory_case):
    database, owner, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    one = _source("mail-1", "2026-09-13 09:00:00", "Title: One.")
    two = _source("mail-2", "2026-09-14 09:00:00", "Contact: 555-0199.")
    chain = _chain(memory_case, [_update(ref, one, {"title": "One"}),
                                 _update(ref, two, {"contact": "555-0199"})], [one, two])["chain"]
    with database._connection() as conn:
        conn.execute("BEGIN")
        result = apply_context_update_chain(conn, chain, [one, two], step_index=1, owner_id=owner)
        assert result["rejected"][0]["reason"] == "missing_prefix_receipt"
        conn.rollback()


def test_three_steps_apply_as_individual_transactions_and_preserve_all_proof(memory_case):
    database, owner, _, _ = memory_case
    chain, sources, _ = _three_step(memory_case)
    for index in range(3):
        with database._connection() as conn:
            conn.execute("BEGIN")
            result = apply_context_update_chain(conn, chain, sources, step_index=index, owner_id=owner)
            assert result["applied"] and result["complete"] is (index == 2)
            conn.commit()
    fact = database.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    assert fact["revision"] == 3
    assert fact["fields"]["policy"] == "Pickup ends at six."
    assert fact["evidence_records"]["description"]["source_email_id"] == "mail-0"
    assert fact["evidence_records"]["title"]["source_email_id"] == "mail-1"
    assert fact["evidence_records"]["contact"]["source_email_id"] == "mail-2"
    assert fact["evidence_records"]["policy"]["source_email_id"] == "mail-3"


def test_newer_accepted_update_between_steps_blocks_remaining_chain(memory_case):
    database, owner, snapshot, _ = memory_case
    chain, sources, ref = _three_step(memory_case)
    with database._connection() as conn:
        conn.execute("BEGIN")
        first = apply_context_update_chain(conn, chain, sources, owner_id=owner)
        assert first["applied"]
        conn.commit()
    newest = _source("mail-newest", "2026-09-14 12:00:00", "Contact: 555-0111.")
    current = database.get_briefing_memory_snapshot(owner, "2026-09-14")
    external = _update(ref, newest, {"contact": "555-0111"})
    external["revision"] = 1
    external["decision_key"] = "external-newer"
    external["context_id"] = "ctx-pickup"
    external["item_id"] = "ctx-pickup"
    persisted = database.apply_memory_decisions(
        owner, current, [external], [newest], "external-build",
        acceptance_time="2026-09-15 03:00:00")
    assert persisted["applied"], persisted
    with database._connection() as conn:
        conn.execute("BEGIN")
        result = apply_context_update_chain(conn, chain, sources, step_index=1, owner_id=owner)
        assert result["rejected"][0]["reason"] == "context_state_changed"
        conn.rollback()


def test_hide_and_undo_between_steps_remains_a_parent_authority_conflict(memory_case):
    database, owner, _, _ = memory_case
    chain, sources, _ = _three_step(memory_case)
    with database._connection() as conn:
        conn.execute("BEGIN")
        assert apply_context_update_chain(conn, chain, sources, owner_id=owner)["applied"]
        conn.commit()
    assert database.hide_briefing_context(owner, "ctx-pickup", decision_id="between-hide",
                                          applied_at="2026-09-15 03:00:00")["applied"]
    assert database.undo_briefing_context_hide(owner, "ctx-pickup", "between-hide",
                                               applied_at="2026-09-15 03:01:00")["applied"]
    with database._connection() as conn:
        conn.execute("BEGIN")
        result = apply_context_update_chain(conn, chain, sources, step_index=1, owner_id=owner)
        assert result["rejected"][0]["reason"] == "context_state_changed"
        conn.rollback()


def test_partial_commit_then_trigger_failure_preserves_caller_write_and_retries(memory_case):
    database, owner, _, _ = memory_case
    chain, sources, _ = _three_step(memory_case)
    with database._connection() as conn:
        conn.execute("BEGIN")
        assert apply_context_update_chain(conn, chain, sources, owner_id=owner)["applied"]
        conn.commit()
    with database._connection() as conn:
        conn.execute("CREATE TRIGGER deny_second_step BEFORE UPDATE ON briefing_context_facts "
                     "WHEN NEW.revision=2 BEGIN SELECT RAISE(ABORT, 'deny second step'); END")
        conn.execute("BEGIN")
        conn.execute("UPDATE users SET display_name=? WHERE id=?", ("survives", owner))
        with pytest.raises(Exception, match="deny second step"):
            apply_context_update_chain(conn, chain, sources, step_index=1, owner_id=owner)
        assert conn.execute(
            "SELECT revision FROM briefing_context_facts WHERE context_id='ctx-pickup'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT count(*) FROM briefing_memory_receipts WHERE user_id=? AND build_id=?",
            (owner, "composition-build"),
        ).fetchone()[0] == 1
        conn.execute("UPDATE users SET display_name=? WHERE id=?", ("survives-after", owner))
        conn.commit()
    with database._connection() as conn:
        conn.execute("BEGIN")
        conn.execute("DROP TRIGGER deny_second_step")
        retry = apply_context_update_chain(conn, chain, sources, step_index=1, owner_id=owner)
        assert retry["applied"] and retry["complete"] is False
        conn.commit()
    with database._connection() as conn:
        conn.execute("BEGIN")
        final = apply_context_update_chain(conn, chain, sources, step_index=2, owner_id=owner)
        assert final["complete"] is True
        conn.commit()
        assert conn.execute("SELECT display_name FROM users WHERE id=?", (owner,)).fetchone()[0] == "survives-after"


def test_corrupt_prefix_fingerprint_or_native_result_cannot_be_replayed(memory_case):
    database, owner, _, _ = memory_case
    chain, sources, _ = _three_step(memory_case)
    with database._connection() as conn:
        conn.execute("BEGIN")
        assert apply_context_update_chain(conn, chain, sources, owner_id=owner)["applied"]
        conn.commit()
    with database._connection() as conn:
        conn.execute("UPDATE briefing_memory_receipts SET input_fingerprint='bad' WHERE user_id=? AND build_id=?",
                     (owner, "composition-build"))
        conn.commit()
    with database._connection() as conn:
        conn.execute("BEGIN")
        with pytest.raises(ContextCompositionError, match="receipt"):
            apply_context_update_chain(conn, chain, sources, step_index=1, owner_id=owner)
        conn.rollback()


def test_corrupt_prefix_native_result_cannot_be_replayed(memory_case):
    database, owner, _, _ = memory_case
    chain, sources, _ = _three_step(memory_case)
    with database._connection() as conn:
        conn.execute("BEGIN")
        assert apply_context_update_chain(conn, chain, sources, owner_id=owner)["applied"]
        conn.commit()
    with database._connection() as conn:
        row = conn.execute(
            "SELECT result_json FROM briefing_memory_receipts WHERE user_id=? AND build_id=?",
            (owner, "composition-build"),
        ).fetchone()
        payload = json.loads(row[0])
        payload["revision"] = True
        conn.execute("UPDATE briefing_memory_receipts SET result_json=? WHERE user_id=? AND build_id=?",
                     (json.dumps(payload, sort_keys=True), owner, "composition-build"))
        conn.commit()
    with database._connection() as conn:
        conn.execute("BEGIN")
        with pytest.raises(ContextCompositionError, match="receipt"):
            apply_context_update_chain(conn, chain, sources, step_index=1, owner_id=owner)
        conn.rollback()


def test_committed_prefix_replays_after_hide_without_overwrite(memory_case):
    database, owner, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    source = _source("mail-1", "2026-09-13 09:00:00", "Title: One.")
    chain = _chain(memory_case, [_update(ref, source, {"title": "One"})], [source])["chain"]
    with database._connection() as conn:
        conn.execute("BEGIN")
        first = apply_context_update_chain(conn, chain, [source], owner_id=owner)
        conn.commit()
    assert first["complete"] is True
    hidden = database.hide_briefing_context(owner, "ctx-pickup", decision_id="hide-1",
                                            applied_at="2026-09-15 03:00:00")
    assert hidden["applied"]
    with database._connection() as conn:
        conn.execute("BEGIN")
        replay = apply_context_update_chain(conn, chain, [source], owner_id=owner)
        conn.rollback()
    assert replay["reused"] and replay["complete"] is True
    assert database.get_briefing_memory_snapshot(owner, "2026-09-14")["facts"][0]["status"] == "hidden"


def test_parent_hide_or_newer_update_rejects_unreceipted_step(memory_case):
    database, owner, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    source = _source("mail-1", "2026-09-13 09:00:00", "Title: One.")
    chain = _chain(memory_case, [_update(ref, source, {"title": "One"})], [source])["chain"]
    assert database.hide_briefing_context(owner, "ctx-pickup", decision_id="hide-2",
                                          applied_at="2026-09-14 03:00:00")["applied"]
    with database._connection() as conn:
        conn.execute("BEGIN")
        result = apply_context_update_chain(conn, chain, [source], owner_id=owner)
        assert result["rejected"][0]["reason"] == "context_state_changed"
        conn.rollback()


def test_source_content_change_is_visible_as_version_conflict(memory_case):
    _, owner, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    source = _source("mail-1", "2026-09-13 09:00:00", "Title: One.")
    chain = _chain(memory_case, [_update(ref, source, {"title": "One"})], [source])["chain"]
    changed = dict(source, body="Title: One. Tampered.")
    database = memory_case[0]
    with database._connection() as conn:
        conn.execute("BEGIN")
        result = apply_context_update_chain(conn, chain, [changed], owner_id=owner)
        assert result["rejected"][0]["reason"] == "source_version_mismatch"
        conn.rollback()


def test_sql_trigger_failure_rolls_back_only_helper_savepoint(memory_case):
    database, owner, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    source = _source("mail-1", "2026-09-13 09:00:00", "Title: One.")
    chain = _chain(memory_case, [_update(ref, source, {"title": "One"})], [source])["chain"]
    with database._connection() as conn:
        conn.execute("CREATE TRIGGER deny_context_mutation BEFORE UPDATE ON briefing_context_facts "
                     "WHEN NEW.revision=1 BEGIN SELECT RAISE(ABORT, 'deny mutation'); END")
        conn.execute("BEGIN")
        conn.execute("UPDATE users SET display_name=? WHERE id=?", ("safe", owner))
        with pytest.raises(Exception, match="deny mutation"):
            apply_context_update_chain(conn, chain, [source], owner_id=owner)
        assert conn.in_transaction
        conn.commit()
    with database._connection() as conn:
        assert conn.execute("SELECT display_name FROM users WHERE id=?", (owner,)).fetchone()[0] == "safe"
        assert conn.execute("SELECT revision FROM briefing_context_facts WHERE context_id='ctx-pickup'").fetchone()[0] == 0


def test_apply_requires_caller_owned_transaction(memory_case):
    database, owner, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    source = _source("mail-1", "2026-09-13 09:00:00", "Title: One.")
    chain = _chain(memory_case, [_update(ref, source, {"title": "One"})], [source])["chain"]
    with database._connection() as conn:
        with pytest.raises(ContextCompositionError, match="transaction"):
            apply_context_update_chain(conn, chain, [source], owner_id=owner)


def test_real_sqlite_write_conflict_is_retryable_and_does_not_commit_partial_state(memory_case):
    database, owner, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    source = _source("mail-1", "2026-09-13 09:00:00", "Title: One.")
    chain = _chain(memory_case, [_update(ref, source, {"title": "One"})], [source])["chain"]
    first = sqlite3.connect(database.db_path, timeout=0.05)
    second = sqlite3.connect(database.db_path, timeout=0.05)
    try:
        first.execute("BEGIN IMMEDIATE")
        first.execute("UPDATE users SET display_name=? WHERE id=?", ("writer-one", owner))
        second.execute("BEGIN")
        with pytest.raises(RetryableSQLiteConflict, match="busy"):
            apply_context_update_chain(second, chain, [source], owner_id=owner)
        assert second.in_transaction
        second.rollback()
        first.rollback()
    finally:
        first.close()
        second.close()


def test_real_wal_deferred_snapshot_conflict_is_retryable_then_fresh_retry_succeeds(memory_case):
    database, owner, snapshot, _ = memory_case
    ref = snapshot["facts"][0]["memory_ref"]
    source = _source("mail-1", "2026-09-13 09:00:00", "Title: One.")
    chain = _chain(memory_case, [_update(ref, source, {"title": "One"})], [source])["chain"]
    reader = sqlite3.connect(database.db_path, timeout=0.05)
    writer = sqlite3.connect(database.db_path, timeout=0.05)
    try:
        reader.execute("PRAGMA journal_mode=WAL")
        reader.execute("BEGIN")
        reader.execute(
            "SELECT revision FROM briefing_context_facts WHERE user_id=? AND context_id=?",
            (owner, "ctx-pickup"),
        ).fetchone()
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE users SET display_name=? WHERE id=?", ("snapshot-writer", owner))
        writer.commit()
        with pytest.raises(RetryableSQLiteConflict, match="busy"):
            apply_context_update_chain(reader, chain, [source], owner_id=owner)
        assert reader.in_transaction
        assert reader.execute(
            "SELECT count(*) FROM briefing_memory_receipts WHERE user_id=? AND build_id=?",
            (owner, "composition-build"),
        ).fetchone()[0] == 0
        reader.rollback()
    finally:
        reader.close()
        writer.close()
    with database._connection() as conn:
        conn.execute("BEGIN")
        retried = apply_context_update_chain(conn, chain, [source], owner_id=owner)
        assert retried["complete"] is True and retried["applied"]
        conn.commit()
