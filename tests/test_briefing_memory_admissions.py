import copy
import sqlite3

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
    assert first["source_complete"] is False
    assert first["remaining_decision_keys"] == ["decision-lucie"]
    second = memory_db.apply_briefing_context_admission(
        owner, source, [source], decision_key="decision-lucie")
    assert second["source_complete"] is True
    assert second["remaining_decision_keys"] == []
    assert memory_db.get_briefing_context_admission(owner, source)["state"] == "complete"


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
