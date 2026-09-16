"""Additional contract tests for the private restart-safe memory stage.

These tests deliberately use the real SQLite database, checkpoint store, and
memory adapter.  The only injected boundary is the writer callback (or the
provider behind the real ``oneshot_digest._brief_daily`` call).
"""

import copy
import hashlib
import json
import sqlite3
from unittest.mock import MagicMock

import pytest

from briefing_checkpoints import CheckpointContext, Checkpoints, FrozenCheckpointError
from briefing_memory_restart import run_memory_stage
from database import Database
from dual_write import DualWriteDatabase


DAY = "2026-09-15"


def _source(body="Pickup policy: Aunt Maya may pick up Jack at side door",
            stamp="2026-09-13 09:00:00", mailbox="mailbox-a",
            gmail_id="pickup-mail"):
    return {
        "gmail_id": gmail_id,
        "source_mailbox_user_id": mailbox,
        "source_timestamp": stamp,
        "subject": "Pickup policy",
        "body": body,
    }


def _proposal(source, *, scope="scope-a", ref="pickup", instruction=None):
    return {
        "_memory_response_scope": scope,
        "response_ref": ref,
        "reason": "Remember this source-backed pickup instruction.",
        "fields": {"context_type": "pickup",
                    "instructions": instruction or source["body"]},
        "source_email_id": source["gmail_id"],
        "source_mailbox_user_id": source["source_mailbox_user_id"],
        "source_timestamp": source["source_timestamp"],
        "evidence_quote": source["body"],
        "field_quotes": {"instructions": source["body"]},
    }


def _stage(tmp_path, *, seed_context=False, owner_override=None):
    db = Database(db_path=str(tmp_path / "memory.db"))
    user_id = db.create_user("parent@example.com", "google-parent")
    seed = _source(stamp="2026-09-12 09:00:00")
    if seed_context:
        db.apply_memory_decisions(
            user_id,
            {"owner_id": user_id, "facts": [], "manifest": {}},
            [{"kind": "context", "action": "create", "context_id": "ctx-pickup",
              "decision_key": "seed-context", "revision": 0,
              "fields": {"context_type": "pickup", "instructions": seed["body"]},
              "source_email_id": seed["gmail_id"],
              "source_mailbox_user_id": seed["source_mailbox_user_id"],
              "source_timestamp": seed["source_timestamp"],
              "evidence_quote": seed["body"],
              "field_quotes": {"instructions": seed["body"]}}],
            [seed], "seed-build", acceptance_time="2026-09-12 12:00:00")
    user = db.get_user(user_id)
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim_owner = owner_override or user["household_id"]
    claim = store.claim(
        claim_owner, f"{DAY}T07:00:00-04:00", "daily", 1, "worker-a",
        input_manifest={"source": "pickup-mail"},
        pipeline_version="briefing-pipeline-v1")
    assert claim.acquired
    return db, user_id, CheckpointContext(store, claim.build_id, claim.lease_token)


def _create_writer(source, *, called=None, proposals=None):
    proposals = proposals if proposals is not None else [_proposal(source)]

    def writer(_snapshot, _sources):
        if called is not None:
            called.append(True)
        return {"summary": "Pickup is covered.", "events": [], "action_items": [],
                "_memory_new_context_proposals": copy.deepcopy(proposals)}

    return writer


def _checkpoint(path, stage):
    with sqlite3.connect(path) as conn:
        row = conn.execute(
            "SELECT input_digest, schema_version, payload, checksum "
            "FROM briefing_checkpoints WHERE stage_key=?", (stage,)).fetchone()
    assert row is not None
    return row


def _rewrite_checkpoint(path, stage, mutate, *, input_digest=None,
                        schema_version=None):
    old_digest, old_schema, payload_text, _checksum = _checkpoint(path, stage)
    payload = json.loads(payload_text)
    updated = mutate(payload) if mutate is not None else payload
    updated_text = json.dumps(updated, sort_keys=True, separators=(",", ":"),
                              ensure_ascii=False)
    checksum = hashlib.sha256(updated_text.encode("utf-8")).hexdigest()
    with sqlite3.connect(path) as conn:
        conn.execute(
            "UPDATE briefing_checkpoints SET input_digest=?, schema_version=?, "
            "payload=?, checksum=? WHERE stage_key=?",
            (input_digest if input_digest is not None else old_digest,
             schema_version if schema_version is not None else old_schema,
             updated_text, checksum, stage))


def _forbidden_writer(*_args):
    raise AssertionError("writer was called after a frozen response existed")


def test_new_context_sql_failure_reuses_exact_frozen_identity_and_proof(tmp_path):
    db, user_id, context = _stage(tmp_path)
    source = _source()
    calls = []
    with sqlite3.connect(db.db_path) as conn:
        conn.execute(
            f"CREATE TRIGGER fail_context_receipt BEFORE INSERT ON "
            f"briefing_memory_receipts WHEN NEW.build_id = '{context.build_id}' "
            "BEGIN SELECT RAISE(ABORT, 'simulated context receipt failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="simulated context receipt failure"):
        run_memory_stage(db, context, user_id, DAY, [source], {"provider": "test"},
                         _create_writer(source, called=calls),
                         acceptance_time="2026-09-15 12:00:00")
    assert calls == [True]
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("DROP TRIGGER fail_context_receipt")
    input_payload = json.loads(_checkpoint(db.db_path, "memory-stage-input-v1")[2])
    manifest = input_payload["snapshot"]["manifest"]
    refs = [fact["memory_ref"] for fact in input_payload["snapshot"]["facts"]]
    assert manifest["eligible_refs"] == refs
    assert manifest["supplied_refs"] == refs
    assert manifest["pending_refs"] == []
    response = json.loads(_checkpoint(db.db_path, "memory-stage-response-v1")[2])
    frozen_decision = response["application"]["decisions"][0]
    frozen_binding = response["bindings"]["scope-a"]["pickup"]
    assert frozen_decision["decision_key"] == frozen_binding["decision_key"]
    assert frozen_decision["acceptance_time"] == "2026-09-15 12:00:00"
    assert frozen_decision["evidence_quote"] == source["body"]

    resumed = CheckpointContext(
        Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600),
        context.build_id, context.lease_token)
    reopened_db = Database(db_path=str(db.db_path))
    result = run_memory_stage(
        reopened_db, resumed, user_id, DAY, [source], {"provider": "test"},
        _forbidden_writer, acceptance_time="2026-09-15 13:00:00")
    applied = result["memory"]["applied"]
    assert len(applied) == 1
    assert applied[0]["context_id"] == frozen_binding["context_id"]
    assert applied[0]["decision_key"] == frozen_decision["decision_key"]
    assert applied[0]["acceptance_time"] == "2026-09-15 12:00:00"
    snapshot = db.get_briefing_memory_snapshot(user_id, DAY)
    fact = snapshot["facts"][0]
    assert fact["evidence_records"]["instructions"]["value"] == source["body"]
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_context_facts WHERE user_id=?",
            (user_id,)).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id=?",
            (context.build_id,)).fetchone()[0] == 1


def test_second_new_context_receipt_failure_keeps_first_progress_and_replays_it(
        tmp_path):
    db, user_id, context = _stage(tmp_path)
    source = _source()
    proposals = [_proposal(source, ref="first"),
                 _proposal(source, scope="scope-b", ref="second")]
    with sqlite3.connect(db.db_path) as conn:
        conn.execute(
            f"CREATE TRIGGER fail_second_context_receipt BEFORE INSERT ON "
            f"briefing_memory_receipts WHEN (SELECT COUNT(*) FROM "
            f"briefing_memory_receipts WHERE build_id = '{context.build_id}') >= 1 "
            "BEGIN SELECT RAISE(ABORT, 'simulated second receipt failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="simulated second receipt failure"):
        run_memory_stage(db, context, user_id, DAY, [source], {"provider": "test"},
                         _create_writer(source, proposals=proposals),
                         acceptance_time="2026-09-15 12:00:00")
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("DROP TRIGGER fail_second_context_receipt")
        rows = conn.execute(
            "SELECT decision_key, result_json FROM briefing_memory_receipts "
            "WHERE build_id=?", (context.build_id,)).fetchall()
        assert len(rows) == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_context_facts WHERE user_id=?",
            (user_id,)).fetchone()[0] == 1
    frozen = json.loads(_checkpoint(db.db_path, "memory-stage-response-v1")[2])
    frozen_ids = {(item["context_id"], item["decision_key"])
                  for item in frozen["application"]["decisions"]}
    resumed = CheckpointContext(
        Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600),
        context.build_id, context.lease_token)
    result = run_memory_stage(
        Database(db_path=str(db.db_path)), resumed, user_id, DAY, [source],
        {"provider": "test"}, _forbidden_writer,
        acceptance_time="2026-09-15 13:00:00")
    assert len(result["memory"]["reused"]) == 1
    assert len(result["memory"]["applied"]) == 1
    assert result["memory"]["reused"][0]["decision_key"] == rows[0][0]
    assert result["memory"]["reused"][0]["acceptance_time"] == "2026-09-15 12:00:00"
    assert result["memory"]["applied"][0]["acceptance_time"] == "2026-09-15 12:00:00"
    actual_ids = {(item["context_id"], item["decision_key"])
                  for bucket in (result["memory"]["reused"],
                                 result["memory"]["applied"])
                  for item in bucket}
    assert actual_ids == frozen_ids
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_context_facts WHERE user_id=?",
            (user_id,)).fetchone()[0] == 2
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id=?",
            (context.build_id,)).fetchone()[0] == 2


def test_same_local_ref_in_distinct_scopes_creates_distinct_server_rows(tmp_path):
    db, user_id, context = _stage(tmp_path)
    source = _source()
    sibling = _proposal(source, scope="scope-b", ref="pickup")
    invalid = _proposal(source, scope="scope-c", ref="invalid")
    invalid.update(source_email_id="not-in-current-sources",
                   evidence_quote="not present",
                   field_quotes={"instructions": "not present"})
    result = run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"},
        _create_writer(source, proposals=[_proposal(source), sibling, invalid]),
        acceptance_time="2026-09-15 12:00:00")
    assert len(result["memory"]["applied"]) == 2
    assert len({item["context_id"] for item in result["memory"]["applied"]}) == 2
    assert len({item["decision_key"] for item in result["memory"]["applied"]}) == 2
    assert any(item.get("response_ref") == "invalid" for item in
               result["memory"]["rejected"])
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_context_facts WHERE user_id=?",
            (user_id,)).fetchone()[0] == 2


@pytest.mark.parametrize("instruction,reason", [
    (None, "duplicate_response_ref"),
    ("Aunt Maya may pick up Jack at the front door", "conflicting_duplicate_response_ref"),
])
def test_duplicate_or_conflicting_same_scoped_ref_applies_neither(
        tmp_path, instruction, reason):
    db, user_id, context = _stage(tmp_path)
    source = _source()
    second = _proposal(source, instruction=instruction or source["body"])
    if instruction is not None:
        second["field_quotes"]["instructions"] = source["body"]
    result = run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"},
        _create_writer(source, proposals=[_proposal(source), second]),
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["applied"] == []
    assert result["memory"]["incomplete"] is True
    assert any(item.get("reason") == reason for item in result["memory"]["rejected"])
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_context_facts WHERE user_id=?",
            (user_id,)).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id=?",
            (context.build_id,)).fetchone()[0] == 0


def test_context_parent_hide_after_response_freeze_blocks_first_apply(tmp_path,
                                                                        monkeypatch):
    db, user_id, context = _stage(tmp_path, seed_context=True)
    source = _source(body="Pickup policy: Aunt Maya may pick up Jack at front door")
    original_freeze = CheckpointContext.freeze_many

    def freeze_then_hide(self, entries):
        saved = original_freeze(self, entries)
        if entries[0][0] == "memory-stage-response-v1":
            assert db.hide_briefing_context(
                user_id, "ctx-pickup", decision_id="parent-hide",
                applied_at="2026-09-15 12:30:00")["applied"]
        return saved

    def update_writer(snapshot, frozen_sources):
        fact = snapshot["facts"][0]
        source = frozen_sources[0]
        return {"summary": "Pickup changed.", "events": [], "action_items": [],
                "_memory_decisions": {"mutations": [{
                    "kind": "context", "memory_ref": fact["memory_ref"],
                    "item_id": fact["item_id"], "action": "update",
                    "revision": fact["revision"], "reason": "New policy is confirmed.",
                    "fields": {"instructions": source["body"]},
                    "source_email_id": source["gmail_id"],
                    "source_mailbox_user_id": source["source_mailbox_user_id"],
                    "source_timestamp": source["source_timestamp"],
                    "evidence_quote": source["body"],
                    "field_quotes": {"instructions": source["body"]},
                }]}}

    monkeypatch.setattr(CheckpointContext, "freeze_many", freeze_then_hide)
    result = run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"},
        update_writer, acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["applied"] == []
    assert any(item.get("reason") in {
        "parent_state_protected", "parent_state_changed", "inactive_context",
    } for item in result["memory"]["rejected"])
    frozen = json.loads(_checkpoint(db.db_path, "memory-stage-response-v1")[2])
    assert result["parsed"] == frozen["parsed"]
    snapshot = db.get_briefing_memory_snapshot(user_id, DAY)
    fact = next(item for item in snapshot["facts"] if item["item_id"] == "ctx-pickup")
    assert fact["fields"]["instructions"] == _source(
        stamp="2026-09-12 09:00:00")["body"]
    assert fact["status"] == "hidden"
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id=?",
            (context.build_id,)).fetchone()[0] == 0


def test_keep_is_accounted_but_action_update_is_explicitly_unsupported(tmp_path):
    db, user_id, context = _stage(tmp_path)
    source = _source(body="Submit the pickup form by Friday", gmail_id="action-mail",
                     stamp="2026-09-30 09:00:00")
    db.add_action_item("action-1", "Submit pickup form", user_id,
                       deadline="2026-09-19", source_email_id="action-mail",
                       source_subject=source["subject"],
                       source_mailbox_user_id=source["source_mailbox_user_id"])
    stored_source = dict(source, source_timestamp="2026-09-10 09:00:00")
    assert db.register_briefing_item_source(user_id, "action", "action-1", stored_source)
    def writer(snapshot, frozen_sources):
        action = next(fact for fact in snapshot["facts"] if fact["kind"] == "action")
        src = frozen_sources[0]
        keep = {"kind": "action", "memory_ref": action["memory_ref"],
                "revision": action["revision"], "action": "keep",
                "reason": "Keep this open."}
        update = dict(keep, action="update", values={"title": "Submit the pickup form"},
                      source_email_id=src["gmail_id"],
                      source_mailbox_user_id=src["source_mailbox_user_id"],
                      source_timestamp=src["source_timestamp"],
                      evidence_quote=src["body"],
                      field_quotes={"title": src["body"]})
        return {"summary": "Action reviewed.", "events": [], "action_items": [],
                "_memory_decisions": {"mutations": [keep, update]}}
    result = run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["applied"] == []
    assert result["memory"]["unaccounted"] == []
    assert result["memory"]["incomplete"] is True
    assert any(item.get("reason") == "unsupported_mutation_shape"
               for item in result["memory"]["rejected"])
    assert db.get_briefing_memory_snapshot(user_id, DAY)["facts"][-1]["status"] == "active"
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id=?",
            (context.build_id,)).fetchone()[0] == 0


def test_action_keep_is_valid_accounting_and_does_not_write(tmp_path):
    db, user_id, context = _stage(tmp_path)
    source = _source(body="Submit the pickup form by Friday", gmail_id="action-mail",
                     stamp="2026-09-30 09:00:00")
    stored_source = dict(source, source_timestamp="2026-09-10 09:00:00")
    db.add_action_item("action-1", "Submit pickup form", user_id,
                       deadline="2026-09-19", source_email_id="action-mail",
                       source_subject=source["subject"],
                       source_mailbox_user_id=source["source_mailbox_user_id"])
    assert db.register_briefing_item_source(user_id, "action", "action-1", stored_source)

    def writer(snapshot, _sources):
        action = next(fact for fact in snapshot["facts"] if fact["kind"] == "action")
        return {"summary": "Action reviewed.", "events": [], "action_items": [],
                "_memory_decisions": {"mutations": [{
                    "kind": "action", "memory_ref": action["memory_ref"],
                    "revision": action["revision"], "action": "keep",
                    "reason": "Keep this open."}]}}

    result = run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["rejected"] == []
    assert result["memory"]["unaccounted"] == []
    assert result["memory"]["incomplete"] is False
    assert result["memory"]["applied"] == []
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id=?",
            (context.build_id,)).fetchone()[0] == 0


@pytest.mark.parametrize("writer_value,expected", [
    ({"_memory_decisions": {"mutations": []}}, "unaccounted"),
    ({"_memory_decisions": {"mutations": [{"memory_ref": "foreign",
                                               "action": "keep", "revision": 1,
                                               "reason": "not ours"}]}},
     "unknown_memory_ref"),
])
def test_omission_or_unknown_memory_ref_never_erases_readable_context(
        tmp_path, writer_value, expected):
    db, user_id, context = _stage(tmp_path, seed_context=True)
    source = _source(body="Pickup policy: Aunt Maya may pick up Jack at side door")
    parsed = {"summary": "Readable.", "events": [], "action_items": []}
    parsed.update(copy.deepcopy(writer_value))
    result = run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"},
        lambda _snapshot, _sources: parsed,
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["applied"] == []
    assert result["memory"]["incomplete"] is True
    if expected == "unaccounted":
        assert result["memory"]["unaccounted"]
    else:
        assert any(item.get("reason") == expected
                   for item in result["memory"]["rejected"])
    fact = db.get_briefing_memory_snapshot(user_id, DAY)["facts"][0]
    assert fact["fields"]["instructions"] == source["body"]


@pytest.mark.parametrize("field,value,reason", [
    ("_memory_decisions", False, "malformed_memory_decisions"),
    ("_memory_decisions", {"mutations": None}, "malformed_memory_mutations"),
    ("_memory_decisions", {"mutations": [None]}, "malformed_memory_decision"),
    ("_memory_new_context_proposals", False, "malformed_new_context_proposals"),
    ("_memory_new_context_proposals", "not-a-list", "malformed_new_context_proposals"),
])
def test_malformed_memory_containers_are_visible_incomplete_errors(
        tmp_path, field, value, reason):
    db, user_id, context = _stage(tmp_path)
    source = _source()
    def writer(_snapshot, _sources):
        return {"summary": "Readable.", "events": [], "action_items": [],
                field: value}
    result = run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["incomplete"] is True
    assert any(item.get("reason") == reason for item in result["memory"]["rejected"])


@pytest.mark.parametrize("changed", [
    {"roster": ["Jack", "Lucie"]},
    {"provider_settings": {"temperature": 0}},
])
def test_changed_roster_or_writer_settings_refuses_frozen_response(
        tmp_path, changed):
    db, user_id, context = _stage(tmp_path)
    source = _source()
    initial = {"provider": "test", "roster": ["Jack"],
               "provider_settings": {"temperature": 1}}
    run_memory_stage(db, context, user_id, DAY, [source], initial,
                     _create_writer(source), acceptance_time="2026-09-15 12:00:00")
    changed_inputs = dict(initial, **changed)
    with pytest.raises(FrozenCheckpointError):
        run_memory_stage(db, context, user_id, DAY, [source], changed_inputs,
                         _forbidden_writer, acceptance_time="2026-09-15 13:00:00")


@pytest.mark.parametrize("kind,mutate,kwargs", [
    ("owner", lambda p: dict(p, user_id="wrong-user"), {}),
    ("day", lambda p: dict(p, as_of="2026-09-14"), {}),
    ("source-fingerprint", lambda p: dict(p, source_config_fingerprint="wrong"), {}),
    ("snapshot-owner", lambda p: dict(p, snapshot=dict(p["snapshot"], owner_id="wrong-user")), {}),
    ("snapshot-day", lambda p: dict(p, snapshot=dict(p["snapshot"], as_of="2026-09-14")), {}),
    ("snapshot-digest", lambda p: dict(
        p, snapshot=dict(p["snapshot"], manifest=dict(
            p["snapshot"]["manifest"], input_digest="wrong"))), {}),
    ("schema", lambda p: p, {"schema_version": 99}),
    ("row-input-digest", lambda p: p, {"input_digest": "wrong"}),
])
def test_checksum_valid_saved_input_corruption_refuses_before_writer(
        tmp_path, kind, mutate, kwargs):
    db, user_id, context = _stage(tmp_path)
    source = _source()

    def stop_after_input(*_args):
        raise RuntimeError("stop after input freeze")

    with pytest.raises(RuntimeError, match="stop after input freeze"):
        run_memory_stage(db, context, user_id, DAY, [source], {"provider": "test"},
                         stop_after_input, acceptance_time="2026-09-15 12:00:00")
    _rewrite_checkpoint(db.db_path, "memory-stage-input-v1", mutate, **kwargs)
    calls = []
    with pytest.raises(FrozenCheckpointError):
        run_memory_stage(db, context, user_id, DAY, [source], {"provider": "test"},
                         _create_writer(source, called=calls),
                         acceptance_time="2026-09-15 13:00:00")
    assert calls == []
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id=?",
            (context.build_id,)).fetchone()[0] == 0


@pytest.mark.parametrize("kind,mutate", [
    ("owner", lambda p: dict(p, user_id="wrong-user")),
    ("day", lambda p: dict(p, as_of="2026-09-14")),
    ("snapshot-digest", lambda p: dict(p, snapshot_manifest_digest="wrong")),
    ("parsed-shape", lambda p: dict(p, parsed=[])),
    ("application-shape", lambda p: dict(p, application=None)),
])
def test_checksum_valid_saved_response_corruption_refuses_before_writer(
        tmp_path, kind, mutate):
    db, user_id, context = _stage(tmp_path)
    source = _source()
    run_memory_stage(db, context, user_id, DAY, [source], {"provider": "test"},
                     _create_writer(source), acceptance_time="2026-09-15 12:00:00")
    _rewrite_checkpoint(db.db_path, "memory-stage-response-v1", mutate)
    calls = []
    with pytest.raises(FrozenCheckpointError):
        run_memory_stage(db, context, user_id, DAY, [source], {"provider": "test"},
                         _create_writer(source, called=calls),
                         acceptance_time="2026-09-15 13:00:00")
    assert calls == []


def test_missing_user_and_household_mismatch_refuse_before_writer(tmp_path):
    db, user_id, context = _stage(tmp_path)
    source = _source()
    calls = []
    with pytest.raises(ValueError, match="user is missing"):
        run_memory_stage(db, context, "missing-user", DAY, [source], {"provider": "test"},
                         _create_writer(source, called=calls),
                         acceptance_time="2026-09-15 12:00:00")
    assert calls == []
    other_id = db.create_user("other@example.com", "google-other")
    with pytest.raises(ValueError, match="owner"):
        run_memory_stage(db, context, other_id, DAY, [source], {"provider": "test"},
                         _create_writer(source, called=calls),
                         acceptance_time="2026-09-15 12:00:00")
    assert calls == []


def test_user_id_is_valid_fallback_owner_when_household_id_is_missing(tmp_path):
    db = Database(db_path=str(tmp_path / "fallback.db"))
    user_id = db.create_user("fallback@example.com", "google-fallback")
    with db._connection() as conn:
        conn.execute("UPDATE users SET household_id=NULL WHERE id=?", (user_id,))
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = store.claim(user_id, f"{DAY}T07:00:00-04:00", "daily", 1, "worker-a",
                        input_manifest={}, pipeline_version="briefing-pipeline-v1")
    context = CheckpointContext(store, claim.build_id, claim.lease_token)
    source = _source()
    result = run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"},
        _create_writer(source), acceptance_time="2026-09-15 12:00:00")
    assert len(result["memory"]["applied"]) == 1


def test_dual_write_wrapper_is_refused_before_writer(tmp_path):
    db, user_id, context = _stage(tmp_path)
    source = _source()
    calls = []
    wrapped = DualWriteDatabase(db)
    with pytest.raises(ValueError, match="SQLite"):
        run_memory_stage(wrapped, context, user_id, DAY, [source], {"provider": "test"},
                         _create_writer(source, called=calls),
                         acceptance_time="2026-09-15 12:00:00")
    assert calls == []
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id=?",
            (context.build_id,)).fetchone()[0] == 0


def test_actual_brief_daily_writer_supplies_new_context_to_real_apply(tmp_path):
    import oneshot_digest

    db, user_id, context = _stage(tmp_path)
    source = _source()
    user = db.get_user(user_id)
    client = MagicMock()

    class Response:
        def __init__(self, text):
            self.content = [type("Block", (), {"text": text})()]

    client.messages.create.return_value = Response(json.dumps({
        "summary": "Pickup is covered.", "events": [], "action_items": [],
        "new_context_proposals": [{
            "response_ref": "pickup-from-real-writer",
            "reason": "Remember the pickup policy.",
            "fields": {"context_type": "pickup", "instructions": source["body"]},
            "source_email_id": source["gmail_id"],
            "source_mailbox_user_id": source["source_mailbox_user_id"],
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"],
            "field_quotes": {"instructions": source["body"]},
        }],
    }))

    def actual_writer(snapshot, frozen_sources):
        parsed, _resp, _data, used_lean = oneshot_digest._brief_daily(
            user, [], frozen_sources, DAY, client, "model", user_id, "",
            "restart.contract", one_brain=True, memory_snapshot=snapshot)
        assert used_lean is False
        return parsed

    result = run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"}, actual_writer,
        acceptance_time="2026-09-15 12:00:00")
    assert client.messages.create.call_count == 1
    assert result["parsed"]["summary"] == "Pickup is covered."
    assert len(result["memory"]["applied"]) == 1
    assert result["memory"]["incomplete"] is False
    snapshot = db.get_briefing_memory_snapshot(user_id, DAY)
    assert snapshot["facts"][0]["fields"]["instructions"] == source["body"]
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM digest_history WHERE user_id=?", (user_id,)).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM pending_events WHERE user_id=?", (user_id,)).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM action_items WHERE user_id=?", (user_id,)).fetchone()[0] == 0
