import copy
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import pytest

from tests.test_briefing_memory_persistence import memory_db


def _source(source_id="mail-a", mailbox="mailbox-a", stamp="2026-09-14 09:00:00"):
    return {
        "gmail_id": source_id,
        "source_mailbox_user_id": mailbox,
        "source_timestamp": stamp,
        "subject": "Pickup policy",
        "body": "Pickup policy: Aunt Maya may pick up Jack after school.",
    }


def _proposal(ref="proposal-a", *, source_id="mail-a", mailbox="mailbox-a",
              stamp="2026-09-14 09:00:00", description=None):
    return {
        "response_ref": ref,
        "reason": "This is a durable family instruction.",
        "fields": {
            "context_type": "pickup_policy",
            "description": description or "Aunt Maya may pick up Jack after school.",
        },
        "source_email_id": source_id,
        "source_mailbox_user_id": mailbox,
        "source_timestamp": stamp,
        "evidence_quote": "Pickup policy: Aunt Maya may pick up Jack after school.",
    }


def _mapping(ref="proposal-a", context_id="ctx-a", decision_key="decision-a"):
    return {ref: {"context_id": context_id, "decision_key": decision_key,
                  "owner_id": "owner-a", "kind": "context", "revision": 0,
                  "status": "active"}}


def _run_concurrently(functions):
    """Run real independent database connections at the same time."""
    with ThreadPoolExecutor(max_workers=len(functions)) as executor:
        return [future.result() for future in
                [executor.submit(function) for function in functions]]


def test_freeze_source_admission_returns_canonical_record_and_reuses_it(memory_db):
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission@example.com", "admission-google")
    snapshot = {"owner_id": owner, "facts": [], "manifest": {}}
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    with memory_db._connection() as conn:
        first = freeze_briefing_context_admission(
            conn, owner, snapshot, [_proposal()], [_source()],
            source_id="mail-a", source_mailbox_user_id="mailbox-a",
            frozen_mapping=mapping, build_id="build-1",
            acceptance_time="2026-09-15 03:00:00")

    assert first["outcome"] == "created"
    record = first["record"]
    assert record["build_id"] == "build-1"
    assert record["acceptance_time"] == "2026-09-15 03:00:00"
    assert record["state"] == "pending"
    assert record["normalized_decisions"][0]["context_id"] == "ctx-a"

    second_mapping = _mapping(context_id="ctx-other", decision_key="decision-other")
    second_mapping["proposal-a"]["owner_id"] = owner
    with memory_db._connection() as conn:
        reused = freeze_briefing_context_admission(
            conn, owner, snapshot, [_proposal()],
            [_source()], source_id="mail-a", source_mailbox_user_id="mailbox-a",
            frozen_mapping=second_mapping, build_id="build-2",
            acceptance_time="2026-09-16 03:00:00")
    assert reused["outcome"] == "reused"
    assert reused["record"] == record


def test_freeze_rejects_one_bad_sibling_without_writing(memory_db):
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-bad@example.com", "admission-bad-google")
    snapshot = {"owner_id": owner, "facts": [], "manifest": {}}
    mapping = {
        "good": {"context_id": "ctx-good", "decision_key": "decision-good",
                  "owner_id": owner, "kind": "context", "revision": 0,
                  "status": "active"},
        "bad": {"context_id": "ctx-bad", "decision_key": "decision-bad",
                "owner_id": owner, "kind": "context", "revision": 0,
                "status": "active"},
    }
    with memory_db._connection() as conn:
        with pytest.raises(ValueError, match="complete proposal group"):
            freeze_briefing_context_admission(
                conn, owner, snapshot,
                [_proposal("good"), dict(_proposal("bad"), source_email_id="wrong")],
                [_source()], source_id="mail-a", source_mailbox_user_id="mailbox-a",
                frozen_mapping=mapping, build_id="build-bad",
                acceptance_time="2026-09-15 03:00:00")
        from briefing_memory import _execute
        count = _execute(
            conn, "SELECT COUNT(*) AS count FROM briefing_memory_source_admissions").fetchone()
        count = count["count"] if isinstance(count, dict) else count[0]
        assert count == 0


def test_apply_one_canonical_decision_and_complete_only_after_all_siblings(memory_db):
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-apply@example.com", "admission-apply-google")
    source = _source()
    proposals = [_proposal("jack"), _proposal("lucie")]
    mapping = {
        "jack": {"context_id": "ctx-jack", "decision_key": "decision-jack",
                  "owner_id": owner, "kind": "context", "revision": 0,
                  "status": "active"},
        "lucie": {"context_id": "ctx-lucie", "decision_key": "decision-lucie",
                   "owner_id": owner, "kind": "context", "revision": 0,
                   "status": "active"},
    }
    with memory_db._connection() as conn:
        frozen = freeze_briefing_context_admission(
                conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
                proposals, [source], source_id="mail-a",
                source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
                build_id="build-apply", acceptance_time="2026-09-15 03:00:00")
    assert frozen["record"]["state"] == "pending"
    first = memory_db.apply_briefing_context_admission(
        owner, source, [source], decision_key="decision-jack")
    assert first["applied"]
    assert first["applied"][0]["context_id"] == "ctx-jack"
    assert first["applied"][0]["decision_key"] == "decision-jack"
    assert first["applied"][0]["action"] == "create"
    assert first["applied"][0]["revision"] == 0
    assert first["source_complete"] is False
    assert first["remaining_decision_keys"] == ["decision-lucie"]
    unknown_pending = memory_db.apply_briefing_context_admission(
        owner, source, [source], decision_key="not-in-admission")
    assert unknown_pending["source_complete"] is False
    assert unknown_pending["remaining_decision_keys"] == ["decision-lucie"]
    second = memory_db.apply_briefing_context_admission(
        owner, source, [source], decision_key="decision-lucie")
    assert second["source_complete"] is True
    assert second["remaining_decision_keys"] == []
    assert memory_db.get_briefing_context_admission(owner, source)["state"] == "complete"
    unknown = memory_db.apply_briefing_context_admission(
        owner, source, [source], decision_key="not-in-admission")
    assert unknown["source_complete"] is True
    assert unknown["remaining_decision_keys"] == []


def test_get_rejects_corrupt_canonical_json_instead_of_treating_it_as_missing(memory_db):
    owner = memory_db.create_user("admission-corrupt@example.com", "admission-corrupt-google")
    source = _source()
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    with memory_db._connection() as conn:
        from briefing_memory_admissions import freeze_briefing_context_admission
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal()], [source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id="build-corrupt", acceptance_time="2026-09-15 03:00:00")
    with memory_db._connection() as conn:
        from briefing_memory import _execute
        _execute(conn, "UPDATE briefing_memory_source_admissions SET manifest_json=? "
                      "WHERE user_id=?", ("{bad", owner))
    with pytest.raises(ValueError, match="manifest"):
        memory_db.get_briefing_context_admission(owner, source)


def test_second_receipt_sql_failure_keeps_first_sibling_and_retry_completes(memory_db):
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-failure@example.com", "admission-failure-google")
    source = _source()
    mapping = {
        "one": {"context_id": "ctx-one", "decision_key": "decision-one",
                "owner_id": owner, "kind": "context", "revision": 0,
                "status": "active"},
        "two": {"context_id": "ctx-two", "decision_key": "decision-two",
                "owner_id": owner, "kind": "context", "revision": 0,
                "status": "active"},
    }
    with memory_db._connection() as conn:
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal("one"), _proposal("two")], [source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id="build-failure", acceptance_time="2026-09-15 03:00:00")
    first = memory_db.apply_briefing_context_admission(owner, source, [source],
                                                       decision_key="decision-one")
    assert first["source_complete"] is False
    with memory_db._connection() as conn:
        from briefing_memory import _execute
        if isinstance(conn, sqlite3.Connection):
            _execute(conn, """CREATE TRIGGER fail_admission_receipt
                BEFORE INSERT ON briefing_memory_receipts
                WHEN NEW.decision_key = 'decision-two'
                BEGIN SELECT RAISE(ABORT, 'receipt failure'); END""")
        else:
            _execute(conn, """CREATE FUNCTION fail_admission_receipt_fn()
                RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN
                    IF NEW.decision_key = 'decision-two' THEN
                        RAISE EXCEPTION 'receipt failure';
                    END IF;
                    RETURN NEW;
                END $$""")
            _execute(conn, """CREATE TRIGGER fail_admission_receipt
                BEFORE INSERT ON briefing_memory_receipts
                FOR EACH ROW EXECUTE FUNCTION fail_admission_receipt_fn()""")
    with pytest.raises(Exception, match="receipt failure"):
        memory_db.apply_briefing_context_admission(owner, source, [source],
                                                   decision_key="decision-two")
    assert memory_db.get_briefing_context_admission(owner, source)["state"] == "pending"
    with memory_db._connection() as conn:
        from briefing_memory import _execute
        if isinstance(conn, sqlite3.Connection):
            _execute(conn, "DROP TRIGGER fail_admission_receipt")
        else:
            _execute(conn, "DROP TRIGGER fail_admission_receipt ON briefing_memory_receipts")
            _execute(conn, "DROP FUNCTION fail_admission_receipt_fn()")
    retried = memory_db.apply_briefing_context_admission(owner, source, [source],
                                                         decision_key="decision-two")
    assert retried["source_complete"] is True
    snap = memory_db.get_briefing_memory_snapshot(owner, "2026-09-15")
    assert {fact["item_id"] for fact in snap["facts"]} == {"ctx-one", "ctx-two"}


def test_receipt_reuse_after_parent_hide_does_not_resurrect_or_overwrite(memory_db):
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-hide@example.com", "admission-hide-google")
    source = _source()
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    with memory_db._connection() as conn:
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal()], [source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id="build-hide", acceptance_time="2026-09-15 03:00:00")
    memory_db.apply_briefing_context_admission(owner, source, [source],
                                               decision_key="decision-a")
    before = memory_db.get_briefing_memory_snapshot(owner, "2026-09-15")
    memory_db.hide_briefing_context(owner, "ctx-a", decision_id="hide-a",
                                    applied_at="2026-09-15 04:00:00")
    reused = memory_db.apply_briefing_context_admission(owner, source, [source],
                                                         decision_key="decision-a")
    assert reused["reused"]
    after = memory_db.get_briefing_memory_snapshot(owner, "2026-09-15")
    fact = next(item for item in after["facts"] if item["item_id"] == "ctx-a")
    assert fact["status"] == "hidden"
    assert fact["fields"] == next(item for item in before["facts"]
                                   if item["item_id"] == "ctx-a")["fields"]


def test_apply_uses_actual_current_source_content_not_caller_copy(memory_db):
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-source-version@example.com", "admission-source-google")
    source = _source()
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    with memory_db._connection() as conn:
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal()], [source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id="build-source", acceptance_time="2026-09-15 03:00:00")
    forged = dict(source, body="A changed body with the same ID and clock.")
    with pytest.raises(ValueError, match="version or clock"):
        memory_db.apply_briefing_context_admission(owner, forged, [source],
                                                   decision_key="decision-a")


def test_get_rejects_checksum_valid_manifest_with_unsupported_fields(memory_db):
    import json
    from briefing_memory import _execute
    from briefing_memory_admissions import _digest
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-fields@example.com", "admission-fields-google")
    source = _source()
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    with memory_db._connection() as conn:
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal()], [source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id="build-fields", acceptance_time="2026-09-15 03:00:00")
        row = conn.execute(
            "SELECT manifest_json FROM briefing_memory_source_admissions WHERE user_id=?",
            (owner,)).fetchone()
        manifest = json.loads(row[0])
        manifest["decisions"][0]["fields"]["not_allowed"] = "must reject"
        checksum = _digest(manifest)
        _execute(conn, "UPDATE briefing_memory_source_admissions "
                      "SET manifest_json=?, manifest_checksum=?, manifest_digest=? "
                      "WHERE user_id=?", (json.dumps(
                          manifest, sort_keys=True, separators=(",", ":")),
                          checksum, checksum, owner))
    with pytest.raises(ValueError, match="unsupported|field"):
        memory_db.get_briefing_context_admission(owner, source)


def test_get_rejects_checksum_valid_boolean_manifest_schema(memory_db):
    import json
    from briefing_memory import _execute
    from briefing_memory_admissions import _digest
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-schema@example.com", "admission-schema-google")
    source = _source()
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    with memory_db._connection() as conn:
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal()], [source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id="build-schema", acceptance_time="2026-09-15 03:00:00")
        manifest = json.loads(conn.execute(
            "SELECT manifest_json FROM briefing_memory_source_admissions WHERE user_id=?",
            (owner,)).fetchone()[0])
        manifest["schema_version"] = True
        checksum = _digest(manifest)
        _execute(conn, "UPDATE briefing_memory_source_admissions "
                      "SET manifest_json=?, manifest_checksum=?, manifest_digest=? "
                      "WHERE user_id=?", (json.dumps(manifest, sort_keys=True,
                          separators=(",", ":")), checksum, checksum, owner))
    with pytest.raises(ValueError, match="schema"):
        memory_db.get_briefing_context_admission(owner, source)


def test_get_rejects_complete_admission_with_missing_receipt(memory_db):
    from briefing_memory import _execute
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-missing-receipt@example.com", "admission-missing-receipt-google")
    source = _source()
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    with memory_db._connection() as conn:
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal()], [source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id="build-missing-receipt", acceptance_time="2026-09-15 03:00:00")
    memory_db.apply_briefing_context_admission(owner, source, [source],
                                               decision_key="decision-a")
    with memory_db._connection() as conn:
        _execute(conn, "DELETE FROM briefing_memory_receipts WHERE user_id=?",
                 (owner,))
    with pytest.raises(ValueError, match="receipt"):
        memory_db.get_briefing_context_admission(owner, source)


def test_get_rejects_pending_admission_with_conflicting_existing_receipt(memory_db):
    import json
    from briefing_memory import _execute, _memory_fingerprint
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-pending-receipt@example.com", "admission-pending-receipt-google")
    source = _source()
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    with memory_db._connection() as conn:
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal()], [source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id="build-pending-receipt", acceptance_time="2026-09-15 03:00:00")
        row = conn.execute(
            "SELECT manifest_json FROM briefing_memory_source_admissions WHERE user_id=?",
            (owner,)).fetchone()
        admission = json.loads(row[0])
        decision = admission["decisions"][0]
        checked_source = (source, decision["source_timestamp"],
                          decision["evidence_quote"], decision["source_version"])
        fingerprint = _memory_fingerprint(
            decision, checked_source, decision["acceptance_time"])
        _execute(conn, "INSERT INTO briefing_memory_receipts "
                      "(user_id,build_id,decision_key,input_fingerprint,result_json,created_at) "
                      "VALUES (?,?,?,?,?,?)", (
                          owner, "build-pending-receipt", "decision-a", fingerprint,
                          json.dumps({"context_id": "wrong", "decision_key": "decision-a",
                                      "action": "create", "revision": 0,
                                      "acceptance_time": decision["acceptance_time"]}),
                          decision["acceptance_time"]))
    with pytest.raises(ValueError, match="receipt|context"):
        memory_db.get_briefing_context_admission(owner, source)


def test_replaying_admission_after_newer_context_update_keeps_new_revision(memory_db):
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-newer-update@example.com", "admission-newer-update-google")
    source = _source()
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    with memory_db._connection() as conn:
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal()], [source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id="build-newer", acceptance_time="2026-09-15 03:00:00")
    memory_db.apply_briefing_context_admission(owner, source, [source],
                                               decision_key="decision-a")
    snapshot = memory_db.get_briefing_memory_snapshot(owner, "2026-09-15")
    ref = snapshot["facts"][0]["memory_ref"]
    newer = _source("mail-b", "mailbox-a", "2026-09-15 09:00:00")
    newer["body"] = "Updated pickup policy: Aunt Maya may pick up Jack after school."
    update = {
        "kind": "context", "action": "update", "context_id": "ctx-a",
        "memory_ref": ref, "decision_key": "newer-update", "revision": 0,
        "fields": {"description": "Updated pickup policy: Aunt Maya may pick up Jack after school."},
        "source_email_id": "mail-b", "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-15 09:00:00",
        "evidence_quote": newer["body"],
    }
    memory_db.apply_memory_decisions(
        owner, snapshot, [update], [newer], "build-update",
        acceptance_time="2026-09-15 10:00:00")
    replay = memory_db.apply_briefing_context_admission(
        owner, source, [source], decision_key="decision-a")
    assert replay["reused"][0]["revision"] == 0
    fact = next(item for item in memory_db.get_briefing_memory_snapshot(
        owner, "2026-09-15")["facts"] if item["item_id"] == "ctx-a")
    assert fact["revision"] == 1
    assert fact["fields"]["description"].startswith("Updated pickup policy")


def test_admission_sql_failure_preserves_caller_transaction(memory_db):
    from briefing_memory import _execute
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-outer-tx@example.com", "admission-outer-tx-google")
    source = _source()
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    with memory_db._connection() as conn:
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal()], [source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id="build-outer", acceptance_time="2026-09-15 03:00:00")
    with memory_db._connection() as setup:
        _execute(setup, """CREATE TRIGGER fail_admission_outer
            BEFORE INSERT ON briefing_memory_receipts
            WHEN NEW.decision_key='decision-a'
            BEGIN SELECT RAISE(ABORT, 'admission receipt abort'); END""")
    conn = memory_db._get_connection()
    event_id = "unrelated-admission-event"
    try:
        conn.execute(
            "INSERT INTO pending_events (event_id,user_id,title,start_time) VALUES (?,?,?,?)",
            (event_id, owner, "Unrelated", "2026-09-15 08:00:00"))
        with pytest.raises(Exception, match="admission receipt abort"):
            from briefing_memory_admissions import apply_briefing_context_admission
            apply_briefing_context_admission(
                conn, owner, source, [source], decision_key="decision-a")
        assert conn.in_transaction
        assert conn.execute(
            "SELECT title FROM pending_events WHERE event_id=?", (event_id,)
        ).fetchone()[0] == "Unrelated"
        conn.execute(
            "INSERT INTO pending_events (event_id,user_id,title,start_time) VALUES (?,?,?,?)",
            ("unrelated-admission-event-2", owner, "Still usable", "2026-09-15 09:00:00"))
    finally:
        conn.rollback()
        conn.close()
        with memory_db._connection() as cleanup:
            _execute(cleanup, "DROP TRIGGER fail_admission_outer")
    assert memory_db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"] == []


def test_deferred_snapshot_conflict_is_retryable_and_fresh_retry_reuses_winner(memory_db):
    from briefing_memory import _execute
    from briefing_memory_admissions import RetryableSQLiteConflict
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-deferred@example.com", "admission-deferred-google")
    source = _source()
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    stale = memory_db._get_connection()
    try:
        stale.execute("BEGIN")
        stale.execute("SELECT COUNT(*) FROM briefing_memory_source_admissions").fetchone()
        with memory_db._connection() as winner:
            freeze_briefing_context_admission(
                winner, owner, {"owner_id": owner, "facts": [], "manifest": {}},
                [_proposal()], [source], source_id="mail-a",
                source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
                build_id="winner-build", acceptance_time="2026-09-15 03:00:00")
        with pytest.raises(RetryableSQLiteConflict):
            freeze_briefing_context_admission(
                stale, owner, {"owner_id": owner, "facts": [], "manifest": {}},
                [_proposal()], [source], source_id="mail-a",
                source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
                build_id="loser-build", acceptance_time="2026-09-16 03:00:00")
        assert stale.in_transaction
        stale.rollback()
    finally:
        stale.close()
    assert memory_db.get_briefing_context_admission(owner, source)["build_id"] == "winner-build"


def test_supported_source_aliases_and_ambiguous_current_source_are_explicit(memory_db):
    owner = memory_db.create_user("admission-alias@example.com", "admission-alias-google")
    source = _source()
    alias_source = {
        "id": source["gmail_id"],
        "source_mailbox_id": source["source_mailbox_user_id"],
        "received_at": source["source_timestamp"],
        "subject": source["subject"], "body": source["body"],
    }
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    with memory_db._connection() as conn:
        from briefing_memory_admissions import freeze_briefing_context_admission
        frozen = freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal()], [alias_source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id="alias-build", acceptance_time="2026-09-15 03:00:00")
    assert frozen["outcome"] == "created"
    with pytest.raises(ValueError, match="ambiguous"):
        memory_db.apply_briefing_context_admission(
            owner, source, [source, alias_source], decision_key="decision-a")


def test_admission_manifest_keeps_source_bodies_out_of_storage(memory_db):
    import json
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-private@example.com", "admission-private-google")
    source = _source()
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    with memory_db._connection() as conn:
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal()], [source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id="private-build", acceptance_time="2026-09-15 03:00:00")
        stored = conn.execute(
            "SELECT manifest_json FROM briefing_memory_source_admissions WHERE user_id=?",
            (owner,)).fetchone()[0]
    manifest = json.loads(stored)
    assert "body" not in manifest
    assert "source_body" not in manifest
    assert "provider_payload" not in manifest


def test_account_deletion_removes_only_that_owners_admission(memory_db):
    from briefing_memory_admissions import freeze_briefing_context_admission

    first = memory_db.create_user("admission-delete@example.com", "admission-delete-google")
    second = memory_db.create_user("admission-keep@example.com", "admission-keep-google")
    source = _source()
    for owner, suffix in ((first, "first"), (second, "second")):
        mapping = _mapping(context_id=f"ctx-{suffix}", decision_key=f"decision-{suffix}")
        mapping["proposal-a"]["owner_id"] = owner
        with memory_db._connection() as conn:
            freeze_briefing_context_admission(
                conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
                [_proposal()], [source], source_id="mail-a",
                source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
                build_id=f"build-{suffix}", acceptance_time="2026-09-15 03:00:00")
    assert memory_db.delete_user(first)
    with memory_db._connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_source_admissions WHERE user_id=?",
            (first,)).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_source_admissions WHERE user_id=?",
            (second,)).fetchone()[0] == 1


def test_opposing_freezes_have_one_real_source_group_winner(memory_db):
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-race-freeze@example.com", "admission-race-freeze-google")
    source = _source()

    def freeze(candidate):
        ref, build_id, acceptance_time = candidate
        mapping = _mapping(ref=ref, context_id=f"ctx-{ref}", decision_key=f"decision-{ref}")
        mapping[ref]["owner_id"] = owner
        with memory_db._connection() as conn:
            return freeze_briefing_context_admission(
                conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
                [_proposal(ref)], [source], source_id="mail-a",
                source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
                build_id=build_id, acceptance_time=acceptance_time)

    results = _run_concurrently([
        lambda: freeze(("candidate-a", "build-race-a", "2026-09-15 03:00:00")),
        lambda: freeze(("candidate-b", "build-race-b", "2026-09-16 03:00:00")),
    ])
    assert sorted(result["outcome"] for result in results) == ["created", "reused"]
    records = [result["record"] for result in results]
    assert records[0] == records[1]
    assert records[0]["build_id"] in {"build-race-a", "build-race-b"}
    with memory_db._connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_source_admissions WHERE user_id=?",
            (owner,)).fetchone()[0] == 1


def test_competing_applies_commit_each_sibling_once(memory_db):
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-race-apply@example.com", "admission-race-apply-google")
    source = _source()
    proposals = [_proposal("one"), _proposal("two")]
    mapping = {
        "one": {"context_id": "ctx-race-one", "decision_key": "decision-race-one",
                 "owner_id": owner, "kind": "context", "revision": 0, "status": "active"},
        "two": {"context_id": "ctx-race-two", "decision_key": "decision-race-two",
                 "owner_id": owner, "kind": "context", "revision": 0, "status": "active"},
    }
    with memory_db._connection() as conn:
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            proposals, [source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id="build-race-apply", acceptance_time="2026-09-15 03:00:00")

    results = _run_concurrently([
        lambda: memory_db.apply_briefing_context_admission(
            owner, source, [source], decision_key="decision-race-one"),
        lambda: memory_db.apply_briefing_context_admission(
            owner, source, [source], decision_key="decision-race-two"),
    ])
    assert all(result["applied"] or result["reused"] for result in results)
    assert {item["decision_key"] for result in results
            for item in result["applied"] + result["reused"]} == {
                "decision-race-one", "decision-race-two"}
    assert memory_db.get_briefing_context_admission(owner, source)["state"] == "complete"
    snapshot = memory_db.get_briefing_memory_snapshot(owner, "2026-09-15")
    assert {fact["item_id"] for fact in snapshot["facts"]} == {
        "ctx-race-one", "ctx-race-two"}


def test_same_build_source_groups_and_regular_receipt_stay_isolated(memory_db):
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-shared-build@example.com", "admission-shared-build-google")
    source_a = _source()
    source_b = _source("mail-b", "mailbox-b", "2026-09-14 10:00:00")
    mapping_a = _mapping(context_id="ctx-shared-a", decision_key="decision-shared-a")
    mapping_a["proposal-a"]["owner_id"] = owner
    mapping_b = _mapping(ref="proposal-b", context_id="ctx-shared-b", decision_key="decision-shared-b")
    mapping_b["proposal-b"]["owner_id"] = owner
    with memory_db._connection() as conn:
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal()], [source_a], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping_a,
            build_id="build-shared", acceptance_time="2026-09-15 03:00:00")
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal("proposal-b", source_id="mail-b", mailbox="mailbox-b",
                       stamp="2026-09-14 10:00:00")], [source_b], source_id="mail-b",
            source_mailbox_user_id="mailbox-b", frozen_mapping=mapping_b,
            build_id="build-shared", acceptance_time="2026-09-15 03:00:00")

    regular_source = _source("mail-regular", "mailbox-regular", "2026-09-14 11:00:00")
    regular = {
        "kind": "context", "action": "create", "context_id": "ctx-regular",
        "decision_key": "decision-regular", "revision": 0,
        "fields": {"context_type": "pickup_policy",
                    "description": "Aunt Maya may pick up Jack after school."},
        "source_email_id": "mail-regular",
        "source_mailbox_user_id": "mailbox-regular",
        "source_timestamp": "2026-09-14 11:00:00",
        "evidence_quote": regular_source["body"],
    }
    ordinary = memory_db.apply_memory_decisions(
        owner, {"owner_id": owner, "facts": [], "manifest": {}},
        [regular], [regular_source], "build-shared",
        acceptance_time="2026-09-15 03:00:00")
    assert ordinary["applied"][0]["context_id"] == "ctx-regular"

    assert memory_db.get_briefing_context_admission(owner, source_a)["build_id"] == "build-shared"
    assert memory_db.get_briefing_context_admission(owner, source_b)["build_id"] == "build-shared"
    applied_a = memory_db.apply_briefing_context_admission(
        owner, source_a, [source_a], decision_key="decision-shared-a")
    applied_b = memory_db.apply_briefing_context_admission(
        owner, source_b, [source_b], decision_key="decision-shared-b")
    assert applied_a["applied"][0]["context_id"] == "ctx-shared-a"
    assert applied_b["applied"][0]["context_id"] == "ctx-shared-b"


def test_checkpoint_cleanup_does_not_delete_original_admission(memory_db):
    from briefing_checkpoints import Checkpoints
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-checkpoint-cleanup@example.com", "admission-checkpoint-cleanup-google")
    source = _source()
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    checkpoint_now = datetime(2026, 9, 15, 3, 0, tzinfo=timezone.utc)
    checkpoints = Checkpoints(str(memory_db.db_path), enabled=True, clock=lambda: checkpoint_now)
    claim = checkpoints.claim(
        owner, "2026-09-15T03:00:00+00:00", "memory", 1, "worker",
        input_manifest={"source": "mail-a"}, pipeline_version="test")
    assert claim.acquired
    with memory_db._connection() as conn:
        frozen = freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal()], [source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id=claim.build_id, acceptance_time="2026-09-15 03:00:00")
    checkpoints.save(claim.build_id, claim.lease_token, "memory", "input-digest", 1,
                     {"private": "checkpoint"})
    checkpoints.finish(claim.build_id, claim.lease_token, "completed")
    assert checkpoints.cleanup_terminal(
        older_than_seconds=0,
        now=checkpoint_now + timedelta(seconds=1)) == 1

    with memory_db._connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_builds WHERE build_id=?",
            (claim.build_id,)).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_checkpoints WHERE build_id=?",
            (claim.build_id,)).fetchone()[0] == 0
    record = memory_db.get_briefing_context_admission(owner, source)
    assert record["build_id"] == claim.build_id
    assert record["acceptance_time"] == "2026-09-15 03:00:00"
    assert frozen["record"]["build_id"] == claim.build_id
    applied = memory_db.apply_briefing_context_admission(
        owner, source, [source], decision_key="decision-a")
    assert applied["applied"][0]["context_id"] == "ctx-a"


def test_populated_sqlite_reinitialization_retains_admission_and_rows(memory_db):
    from database import Database
    from briefing_memory_admissions import freeze_briefing_context_admission

    owner = memory_db.create_user("admission-reinit@example.com", "admission-reinit-google")
    source = _source()
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    with memory_db._connection() as conn:
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal()], [source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id="build-reinit", acceptance_time="2026-09-15 03:00:00")
        conn.execute(
            "INSERT INTO pending_events (event_id,user_id,title,start_time) VALUES (?,?,?,?)",
            ("reinit-event", owner, "Retained row", "2026-09-15 08:00:00"))

    db_key = str(memory_db.db_path.resolve())
    Database._initialized_dbs.discard(db_key)
    reinitialized = Database(db_path=str(memory_db.db_path))
    assert reinitialized.get_briefing_context_admission(owner, source)["build_id"] == "build-reinit"
    assert reinitialized.get_pending_event("reinit-event")["title"] == "Retained row"


def test_admission_get_read_transaction_does_not_commit_outer_work(memory_db):
    from briefing_memory_admissions import freeze_briefing_context_admission, get_briefing_context_admission

    owner = memory_db.create_user("admission-read-tx@example.com", "admission-read-tx-google")
    source = _source()
    mapping = _mapping()
    mapping["proposal-a"]["owner_id"] = owner
    with memory_db._connection() as conn:
        freeze_briefing_context_admission(
            conn, owner, {"owner_id": owner, "facts": [], "manifest": {}},
            [_proposal()], [source], source_id="mail-a",
            source_mailbox_user_id="mailbox-a", frozen_mapping=mapping,
            build_id="build-read-tx", acceptance_time="2026-09-15 03:00:00")

    fresh = memory_db._get_connection()
    try:
        assert get_briefing_context_admission(fresh, owner, source)["build_id"] == "build-read-tx"
        assert fresh.in_transaction is False
        fresh.execute("BEGIN")
        fresh.execute(
            "INSERT INTO pending_events (event_id,user_id,title,start_time) VALUES (?,?,?,?)",
            ("read-tx-event", owner, "Caller work", "2026-09-15 08:00:00"))
        assert get_briefing_context_admission(fresh, owner, source)["build_id"] == "build-read-tx"
        assert fresh.in_transaction is True
        assert fresh.execute(
            "SELECT title FROM pending_events WHERE event_id=?", ("read-tx-event",)
        ).fetchone()[0] == "Caller work"
    finally:
        fresh.rollback()
        fresh.close()
