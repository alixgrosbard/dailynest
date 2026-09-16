import json
import os
import sqlite3
import subprocess
import sys

import pytest

from briefing_checkpoints import CheckpointContext, Checkpoints, FrozenCheckpointError
from briefing_memory_restart import run_memory_stage
from database import Database


def _source(stamp="2026-09-13 09:00:00", body="Pickup policy: Aunt Maya may pick up Jack at side door"):
    return {
        "gmail_id": "pickup-mail",
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": stamp,
        "subject": "Pickup policy",
        "body": body,
    }


def _create_context(db, user_id):
    source = _source("2026-09-12 09:00:00")
    return db.apply_memory_decisions(
        user_id,
        {"owner_id": user_id, "facts": [], "manifest": {}},
        [{
            "kind": "context", "action": "create", "context_id": "ctx-pickup",
            "decision_key": "seed-context", "revision": 0,
            "fields": {"context_type": "pickup", "instructions": "Aunt Maya may pick up Jack",
                        "contact": "Aunt Maya"},
            "source_email_id": source["gmail_id"],
            "source_mailbox_user_id": source["source_mailbox_user_id"],
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"],
            "field_quotes": {"instructions": source["body"],
                             "contact": source["body"]},
        }],
        [source], "seed-build", acceptance_time="2026-09-12 12:00:00",
    )


def _stage(tmp_path):
    db = Database(db_path=str(tmp_path / "memory.db"))
    user_id = db.create_user("parent@example.com", "google-parent")
    _create_context(db, user_id)
    user = db.get_user(user_id)
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = store.claim(
        user["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
        "worker-a", input_manifest={"source": "pickup-mail"},
        pipeline_version="briefing-pipeline-v1",
    )
    assert claim.acquired
    return db, user_id, CheckpointContext(store, claim.build_id, claim.lease_token)


def _writer(sources, *, called=None):
    def write(snapshot, frozen_sources):
        if called is not None:
            called.append(True)
        ref = snapshot["facts"][0]["memory_ref"]
        return {
            "summary": "Pickup is covered.", "events": [], "action_items": [],
            "_memory_decisions": {"reviewed_refs": [], "mutations": [{
                "kind": "context", "memory_ref": ref, "action": "update",
                "revision": snapshot["facts"][0]["revision"],
                "reason": "The policy is updated.",
                    "fields": {"instructions": "Aunt Maya may pick up Jack at side door"},
                "source_email_id": "pickup-mail",
                "source_mailbox_user_id": "mailbox-a",
                "source_timestamp": frozen_sources[0]["source_timestamp"],
                "evidence_quote": frozen_sources[0]["body"],
                "field_quotes": {"instructions": frozen_sources[0]["body"]},
            }]},
        }
    return write


def test_private_restart_stage_freezes_writer_and_applies_real_context_update(tmp_path):
    db, user_id, context = _stage(tmp_path)
    sources = [_source()]
    before = db.get_briefing_memory_snapshot(user_id, "2026-09-15")
    before_fact = next(item for item in before["facts"] if item["kind"] == "context")
    original_contact_evidence = before_fact["evidence_records"]["contact"].copy()
    calls = []

    def writer(snapshot, frozen_sources):
        calls.append((snapshot, frozen_sources))
        return _writer(sources)(snapshot, frozen_sources)

    result = run_memory_stage(
        db, context, user_id, "2026-09-15", sources,
        {"provider": "test", "roster": ["Jack"]}, writer,
        acceptance_time="2026-09-15 12:00:00",
    )

    assert len(calls) == 1
    assert result["build_id"] == context.build_id
    assert result["parsed"]["summary"] == "Pickup is covered."
    assert result["memory"]["applied"][0]["action"] == "update"
    snapshot = db.get_briefing_memory_snapshot(user_id, "2026-09-15")
    fact = next(item for item in snapshot["facts"] if item["kind"] == "context")
    assert fact["fields"]["instructions"] == "Aunt Maya may pick up Jack at side door"
    assert fact["fields"]["context_type"] == "pickup"
    assert fact["fields"]["contact"] == "Aunt Maya"
    assert fact["evidence_records"]["contact"] == original_contact_evidence


def test_resume_reuses_frozen_response_and_receipt_without_writer(tmp_path):
    db, user_id, context = _stage(tmp_path)
    sources = [_source()]
    first = run_memory_stage(
        db, context, user_id, "2026-09-15", sources, {"provider": "test"},
        _writer(sources), acceptance_time="2026-09-15 12:00:00")
    calls = []
    resumed_context = CheckpointContext(
        Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600),
        context.build_id, context.lease_token)
    second = run_memory_stage(
        db, resumed_context, user_id, "2026-09-15", sources, {"provider": "test"},
        _writer(sources, called=calls), acceptance_time="2026-09-15 13:00:00")
    assert calls == []
    assert second["parsed"] == first["parsed"]
    assert second["memory"]["reused"][0]["decision_key"] == \
        first["memory"]["applied"][0]["decision_key"]
    assert second["memory"]["reused"][0]["acceptance_time"] == \
        "2026-09-15 12:00:00"
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id = ?",
            (context.build_id,)).fetchone()[0] == 1


def test_crash_after_real_application_before_summary_resumes_without_writer(
        tmp_path, monkeypatch):
    db, user_id, context = _stage(tmp_path)
    sources = [_source()]
    original_save = CheckpointContext.save

    def crash_before_summary(self, stage_key, inputs, payload, schema_version=1):
        if stage_key == "memory-stage-summary-v1":
            raise RuntimeError("simulated crash after application")
        return original_save(self, stage_key, inputs, payload, schema_version)

    monkeypatch.setattr(CheckpointContext, "save", crash_before_summary)
    with pytest.raises(RuntimeError, match="simulated crash"):
        run_memory_stage(db, context, user_id, "2026-09-15", sources,
                         {"provider": "test"}, _writer(sources),
                         acceptance_time="2026-09-15 12:00:00")
    monkeypatch.setattr(CheckpointContext, "save", original_save)
    calls = []
    resumed_context = CheckpointContext(
        Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600),
        context.build_id, context.lease_token)
    result = run_memory_stage(
        db, resumed_context, user_id, "2026-09-15", sources, {"provider": "test"},
        _writer(sources, called=calls), acceptance_time="2026-09-15 13:00:00")
    assert calls == []
    assert result["memory"]["applied"] == []
    assert len(result["memory"]["reused"]) == 1
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_context_facts WHERE user_id = ?",
            (user_id,)).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id = ?",
            (context.build_id,)).fetchone()[0] == 1


def test_sql_failure_before_receipt_leaves_frozen_response_retryable(tmp_path):
    db, user_id, context = _stage(tmp_path)
    sources = [_source()]
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("""
            CREATE TRIGGER fail_memory_receipt
            BEFORE INSERT ON briefing_memory_receipts
            WHEN NEW.build_id = '%s'
            BEGIN SELECT RAISE(ABORT, 'simulated receipt failure'); END
        """ % context.build_id)
    with pytest.raises(sqlite3.IntegrityError, match="simulated receipt failure"):
        run_memory_stage(db, context, user_id, "2026-09-15", sources,
                         {"provider": "test"}, _writer(sources),
                         acceptance_time="2026-09-15 12:00:00")
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("DROP TRIGGER fail_memory_receipt")
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id = ?",
            (context.build_id,)).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_context_facts WHERE user_id = ?",
            (user_id,)).fetchone()[0] == 1
    calls = []
    result = run_memory_stage(
        db, context, user_id, "2026-09-15", sources, {"provider": "test"},
        _writer(sources, called=calls), acceptance_time="2026-09-15 13:00:00")
    assert calls == []
    assert len(result["memory"]["applied"]) == 1


def test_subprocess_termination_after_response_freeze_reopens_and_applies(
        tmp_path):
    db, user_id, context = _stage(tmp_path)
    sources = [_source()]
    script = r'''
import os, sys
from briefing_checkpoints import CheckpointContext, Checkpoints
from database import Database
import briefing_memory_restart as restart

db = Database(db_path=sys.argv[1])
store = Checkpoints(sys.argv[1], enabled=True, lease_seconds=3600)
context = CheckpointContext(store, sys.argv[2], sys.argv[3])
source = {"gmail_id": "pickup-mail", "source_mailbox_user_id": "mailbox-a",
          "source_timestamp": "2026-09-13 09:00:00", "subject": "Pickup policy",
          "body": "Pickup policy: Aunt Maya may pick up Jack at side door"}
def writer(snapshot, frozen_sources):
    ref = snapshot["facts"][0]["memory_ref"]
    return {"summary": "Pickup is covered.", "events": [], "action_items": [],
            "_memory_decisions": {"mutations": [{
                "kind": "context", "memory_ref": ref, "action": "update",
                "revision": snapshot["facts"][0]["revision"],
                "reason": "The policy is updated.",
                "fields": {"instructions": "Aunt Maya may pick up Jack at side door"},
                "source_email_id": "pickup-mail", "source_mailbox_user_id": "mailbox-a",
                "source_timestamp": source["source_timestamp"],
                "evidence_quote": source["body"],
                "field_quotes": {"instructions": source["body"]},
            }]}}
restart._apply_one = lambda *args, **kwargs: os._exit(23)
restart.run_memory_stage(db, context, sys.argv[4], "2026-09-15", [source],
                         {"provider": "test"}, writer,
                         acceptance_time="2026-09-15 12:00:00")
'''
    completed = subprocess.run(
        [sys.executable, "-c", script, str(db.db_path), context.build_id,
         context.lease_token, user_id], cwd=str(tmp_path.parents[2]),
        env={**os.environ, "DATABASE_URL": "", "PG_TEST_URL": "",
             "PYTHONPATH": os.path.dirname(os.path.dirname(__file__))}, check=False)
    assert completed.returncode == 23
    calls = []
    resumed = CheckpointContext(
        Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600),
        context.build_id, context.lease_token)
    result = run_memory_stage(
        db, resumed, user_id, "2026-09-15", sources, {"provider": "test"},
        _writer(sources, called=calls), acceptance_time="2026-09-15 13:00:00")
    assert calls == []
    assert len(result["memory"]["applied"]) == 1
    assert result["memory"]["applied"][0]["acceptance_time"] == \
        "2026-09-15 12:00:00"


def test_parent_hide_after_successful_receipt_wins_on_retry(tmp_path):
    db, user_id, context = _stage(tmp_path)
    sources = [_source()]
    first = run_memory_stage(
        db, context, user_id, "2026-09-15", sources, {"provider": "test"},
        _writer(sources), acceptance_time="2026-09-15 12:00:00")
    assert first["memory"]["applied"]
    assert db.hide_briefing_context(
        user_id, "ctx-pickup", decision_id="parent-hide",
        applied_at="2026-09-15 12:30:00")["applied"]
    resumed = CheckpointContext(
        Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600),
        context.build_id, context.lease_token)
    calls = []
    second = run_memory_stage(
        db, resumed, user_id, "2026-09-15", sources, {"provider": "test"},
        _writer(sources, called=calls), acceptance_time="2026-09-15 13:00:00")
    assert calls == []
    assert len(second["memory"]["reused"]) == 1
    snapshot = db.get_briefing_memory_snapshot(user_id, "2026-09-15")
    assert next(item for item in snapshot["facts"] if item["item_id"] == "ctx-pickup")["status"] == "hidden"


def test_valid_new_context_gets_server_ids_and_invalid_proposal_is_visible(tmp_path):
    db = Database(db_path=str(tmp_path / "new-context.db"))
    user_id = db.create_user("new@example.com", "google-new")
    user = db.get_user(user_id)
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = store.claim(user["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
                        "worker-a", input_manifest={"source": "pickup-mail"},
                        pipeline_version="briefing-pipeline-v1")
    context = CheckpointContext(store, claim.build_id, claim.lease_token)
    source = _source()
    invalid_source = dict(source, gmail_id="other-mail",
                          body="Other pickup policy")

    def writer(snapshot, frozen_sources):
        return {"summary": "Remembered.", "events": [], "action_items": [],
                "_memory_new_context_proposals": [
                    {"response_ref": "pickup", "reason": "Remember this.",
                     "fields": {"context_type": "pickup", "instructions": "Aunt Maya may pick up Jack"},
                     "source_email_id": source["gmail_id"],
                     "source_mailbox_user_id": source["source_mailbox_user_id"],
                     "source_timestamp": source["source_timestamp"],
                     "evidence_quote": source["body"],
                     "field_quotes": {"instructions": source["body"]}},
                    {"response_ref": "pickup-copy", "reason": "Remember this too.",
                     "fields": {"context_type": "pickup", "instructions": "Aunt Maya may pick up Jack"},
                     "source_email_id": source["gmail_id"],
                     "source_mailbox_user_id": source["source_mailbox_user_id"],
                     "source_timestamp": source["source_timestamp"],
                     "evidence_quote": source["body"],
                     "field_quotes": {"instructions": source["body"]}},
                    {"response_ref": "bad", "reason": "No proof.",
                     # This is a known source with bad proof. The valid
                     # source group may proceed, but the malformed group may
                     # not be certified as part of it.
                     "fields": {"context_type": "pickup",
                                "instructions": "Call Jordan"},
                     "source_email_id": invalid_source["gmail_id"],
                     "source_mailbox_user_id": invalid_source["source_mailbox_user_id"],
                     "source_timestamp": source["source_timestamp"],
                     "evidence_quote": "not present",
                     "field_quotes": {"instructions": "not present"}},
                ]}

    result = run_memory_stage(
        db, context, user_id, "2026-09-15", [source, invalid_source],
        {"provider": "test"},
        writer, acceptance_time="2026-09-15 12:00:00")
    assert len(result["memory"]["applied"]) == 2
    assert any(item.get("response_ref") == "bad" for item in result["memory"]["rejected"])
    applied_id = result["memory"]["applied"][0]["context_id"]
    assert applied_id and applied_id != "pickup"
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_context_facts WHERE user_id = ?",
            (user_id,)).fetchone()[0] == 2


def test_multiple_updates_to_one_target_are_deferred_and_incomplete(tmp_path):
    db, user_id, context = _stage(tmp_path)
    sources = [_source()]

    def writer(snapshot, frozen_sources):
        parsed = _writer(sources)(snapshot, frozen_sources)
        mutation = parsed["_memory_decisions"]["mutations"][0]
        parsed["_memory_decisions"]["mutations"].append(dict(
            mutation, fields={"instructions": "Aunt Maya may pick up Jack"}))
        return parsed

    result = run_memory_stage(
        db, context, user_id, "2026-09-15", sources, {"provider": "test"},
        writer, acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["incomplete"] is True
    assert result["memory"]["applied"] == []
    assert any(item.get("reason") == "multiple_updates_require_composition"
               for item in result["memory"]["rejected"])
    assert db.get_briefing_memory_snapshot(user_id, "2026-09-15")["facts"][0]["revision"] == 0


@pytest.mark.parametrize("change", [
    {"source_timestamp": "2026-09-14 09:00:00"},
    {"source_mailbox_user_id": "mailbox-b"},
    {"body": "Pickup policy: Aunt Maya may pick up Jack at front door"},
])
def test_source_fingerprint_rejects_changed_clock_mailbox_or_body(tmp_path, change):
    db, user_id, context = _stage(tmp_path)
    sources = [_source()]
    run_memory_stage(db, context, user_id, "2026-09-15", sources,
                     {"provider": "test"}, _writer(sources),
                     acceptance_time="2026-09-15 12:00:00")
    changed = [_source()]
    changed[0].update(change)
    calls = []
    with pytest.raises(FrozenCheckpointError):
        run_memory_stage(db, context, user_id, "2026-09-15", changed,
                         {"provider": "test"}, _writer(changed, called=calls),
                         acceptance_time="2026-09-15 13:00:00")
    assert calls == []


def test_event_parent_change_after_response_freeze_rejects_without_overwrite(
        tmp_path, monkeypatch):
    db = Database(db_path=str(tmp_path / "event.db"))
    user_id = db.create_user("event@example.com", "google-event")
    db.add_pending_event("practice", "Practice", "2026-09-24 18:00:00",
                         end_time="2026-09-24 20:00:00", user_id=user_id,
                         source_email_id="old-mail")
    with db._connection() as conn:
        conn.execute("UPDATE pending_events SET source_mailbox_user_id=? "
                     "WHERE event_id=? AND user_id=?",
                     ("mailbox-a", "practice", user_id))
    old = {"gmail_id": "old-mail", "source_mailbox_user_id": "mailbox-a",
           "source_timestamp": "2026-09-04 12:00:00",
           "body": "Practice is September 24 from 6 PM to 8 PM"}
    assert db.register_briefing_item_source(user_id, "event", "practice", old)
    user = db.get_user(user_id)
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = store.claim(user["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
                        "worker-a", input_manifest={"source": "new-mail"},
                        pipeline_version="briefing-pipeline-v1")
    context = CheckpointContext(store, claim.build_id, claim.lease_token)
    source = {"gmail_id": "new-mail", "source_mailbox_user_id": "mailbox-a",
              "source_timestamp": "2026-09-08 12:00:00",
              "body": "Practice is September 24 from 6:30 PM to 8:30 PM"}

    expected_parsed = []

    def writer(frozen_snapshot, frozen_sources):
        fact = frozen_snapshot["facts"][0]
        result = {"summary": "Practice moved.", "events": [], "action_items": [],
                "_memory_decisions": {"mutations": [{
                    "memory_ref": fact["memory_ref"], "item_id": "practice",
                    "kind": "event", "revision": fact["revision"], "action": "update",
                    "reason": "New schedule confirmed", "values": {
                        "start_time": "2026-09-24 18:30:00",
                        "end_time": "2026-09-24 20:30:00"},
                    "source_email_id": source["gmail_id"],
                    "source_mailbox_user_id": source["source_mailbox_user_id"],
                    "source_timestamp": source["source_timestamp"],
                    "evidence_quote": source["body"],
                    "field_quotes": {"start_time": source["body"],
                                     "end_time": source["body"]},
                }]}}
        expected_parsed.append(result)
        return result

    original_freeze = CheckpointContext.freeze_many

    def freeze_then_parent_change(self, entries):
        values = original_freeze(self, entries)
        if entries[0][0] == "memory-stage-response-v1":
            assert db.dismiss_event(user_id, "practice")
        return values

    monkeypatch.setattr(CheckpointContext, "freeze_many", freeze_then_parent_change)
    result = run_memory_stage(db, context, user_id, "2026-09-15", [source],
                              {"provider": "test"}, writer,
                              acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["applied"] == []
    assert result["parsed"] == expected_parsed[0]
    assert any(item.get("reason") == "parent_state_changed"
               for item in result["memory"]["rejected"])
    assert db.get_pending_event("practice")["start_time"] == "2026-09-24 18:00:00"
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id = ?",
            (context.build_id,)).fetchone()[0] == 0


def test_changed_source_fails_before_writer_or_new_memory_mutation(tmp_path):
    db, user_id, context = _stage(tmp_path)
    sources = [_source()]
    run_memory_stage(db, context, user_id, "2026-09-15", sources,
                     {"provider": "test"}, _writer(sources),
                     acceptance_time="2026-09-15 12:00:00")
    calls = []
    changed = [_source(body="Pickup policy: Call Jordan at side door")]
    with pytest.raises(FrozenCheckpointError, match="frozen .* input changed"):
        run_memory_stage(db, context, user_id, "2026-09-15", changed,
                         {"provider": "test"}, _writer(changed, called=calls),
                         acceptance_time="2026-09-15 14:00:00")
    assert calls == []
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id = ?",
            (context.build_id,)).fetchone()[0] == 1


def test_corrupt_saved_response_fails_without_writer(tmp_path):
    db, user_id, context = _stage(tmp_path)
    sources = [_source()]
    run_memory_stage(db, context, user_id, "2026-09-15", sources,
                     {"provider": "test"}, _writer(sources),
                     acceptance_time="2026-09-15 12:00:00")
    with sqlite3.connect(db.db_path) as conn:
        conn.execute(
            "UPDATE briefing_checkpoints SET payload = ? WHERE build_id = ? "
            "AND stage_key = ?", ("not-json", context.build_id,
                                    "memory-stage-response-v1"))
        conn.execute(
            "UPDATE briefing_checkpoints SET checksum = ? WHERE build_id = ? "
            "AND stage_key = ?", ("bad", context.build_id,
                                    "memory-stage-response-v1"))
    calls = []
    with pytest.raises(FrozenCheckpointError):
        run_memory_stage(db, context, user_id, "2026-09-15", sources,
                         {"provider": "test"}, _writer(sources, called=calls),
                         acceptance_time="2026-09-15 15:00:00")
    assert calls == []


def test_orphan_response_without_frozen_input_is_corrupt(tmp_path):
    db, user_id, context = _stage(tmp_path)
    sources = [_source()]
    run_memory_stage(db, context, user_id, "2026-09-15", sources,
                     {"provider": "test"}, _writer(sources),
                     acceptance_time="2026-09-15 12:00:00")
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("DELETE FROM briefing_checkpoints WHERE build_id = ? "
                     "AND stage_key = ?", (context.build_id,
                                             "memory-stage-input-v1"))
    calls = []
    with pytest.raises(FrozenCheckpointError, match="partial frozen"):
        run_memory_stage(db, context, user_id, "2026-09-15", sources,
                         {"provider": "test"}, _writer(sources, called=calls),
                         acceptance_time="2026-09-15 13:00:00")
    assert calls == []


def test_database_and_checkpoint_path_mismatch_refuses_before_writer(tmp_path):
    db, user_id, context = _stage(tmp_path)
    other = Database(db_path=str(tmp_path / "other.db"))
    calls = []
    with pytest.raises(ValueError, match="same SQLite file"):
        run_memory_stage(other, context, user_id, "2026-09-15", [_source()],
                         {"provider": "test"}, _writer([_source()], called=calls),
                         acceptance_time="2026-09-15 12:00:00")
    assert calls == []
