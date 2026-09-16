"""Coordinator integration tests for frozen existing-context chains."""

import copy
import hashlib
import json
import sqlite3
from unittest.mock import MagicMock

import pytest

from briefing_checkpoints import (CheckpointContext, Checkpoints, FrozenCheckpointError,
                                   LeaseLostError)
from briefing_memory_restart import run_memory_stage
from briefing_memory_composition import _digest
from database import Database


def _source(source_id, stamp, body):
    return {"gmail_id": source_id, "source_mailbox_user_id": "mailbox-a",
            "source_timestamp": stamp, "subject": "Family context", "body": body}


def _stage(tmp_path):
    db = Database(str(tmp_path / "composition-restart.db"))
    owner = db.create_user("composition-restart@example.com", "composition-restart-google")
    original = _source("mail-0", "2026-09-12 09:00:00",
                       "Pickup policy: Maya may pick up Jack. Contact: 555-0100.")
    seed = {"kind": "context", "action": "create", "context_id": "ctx-pickup",
            "decision_key": "seed", "revision": 0,
            "fields": {"context_type": "pickup", "description": "Maya may pick up Jack.",
                        "contact": "555-0100"},
            "source_email_id": original["gmail_id"],
            "source_mailbox_user_id": original["source_mailbox_user_id"],
            "source_timestamp": original["source_timestamp"],
            "evidence_quote": original["body"],
            "field_quotes": {"description": original["body"], "contact": original["body"]}}
    assert db.apply_memory_decisions(
        owner, {"owner_id": owner, "facts": [], "manifest": {}}, [seed], [original],
        "seed-build", acceptance_time="2026-09-12 12:00:00")["applied"]
    user = db.get_user(owner)
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = store.claim(user["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
                        "composition-worker", input_manifest={"source": "context"},
                        pipeline_version="briefing-pipeline-v1")
    assert claim.acquired
    return db, owner, CheckpointContext(store, claim.build_id, claim.lease_token)


def _writer_two(snapshot, sources, *, invalid=False, calls=None):
    ref = snapshot["facts"][0]["memory_ref"]
    mutation_by_source = {
        "mail-1": ("title from source", {"title": "Pickup plan"}, "title"),
        "mail-2": ("contact from source", {"contact": "555-0199"}, "contact"),
    }
    mutations = []
    for source in sources:
        reason, fields, field = mutation_by_source[source["gmail_id"]]
        mutations.append({
            "kind": "context", "action": "update", "memory_ref": ref, "revision": 0,
            "reason": reason, "fields": fields,
            "source_email_id": source["gmail_id"],
            "source_mailbox_user_id": source["source_mailbox_user_id"],
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"], "field_quotes": {field: source["body"]},
        })
    if invalid:
        mutations[1]["fields"] = {"contact": 123}
    result = {"summary": "Pickup is covered.", "events": [], "action_items": [],
              "_memory_decisions": {"reviewed_refs": [], "mutations": mutations}}
    if calls is not None:
        calls.append(copy.deepcopy(result))
    return result


def _sources():
    return [
        _source("mail-1", "2026-09-13 09:00:00", "Title: Pickup plan."),
        _source("mail-2", "2026-09-14 09:00:00", "Contact: 555-0199."),
    ]


def _writer_three(snapshot, sources):
    ref = snapshot["facts"][0]["memory_ref"]
    values = [(sources[0], {"title": "Pickup plan"}, "title"),
              (sources[1], {"contact": "555-0199"}, "contact"),
              (sources[2], {"policy": "Pickup ends at six"}, "policy")]
    mutations = []
    for source, fields, label in values:
        mutations.append({
            "kind": "context", "action": "update", "memory_ref": ref,
            "revision": 0, "reason": f"{label} from source", "fields": fields,
            "source_email_id": source["gmail_id"],
            "source_mailbox_user_id": source["source_mailbox_user_id"],
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"],
            "field_quotes": {label: source["body"]},
        })
    return {"summary": "Pickup is covered.", "events": [], "action_items": [],
            "_memory_decisions": {"reviewed_refs": [], "mutations": mutations}}


def test_real_brief_daily_provider_double_freezes_reversed_two_step_chain(tmp_path):
    db, owner, context = _stage(tmp_path)
    sources = _sources()
    import oneshot_digest
    user = db.get_user(owner)
    client = MagicMock()

    class Response:
        def __init__(self, text):
            self.content = [type("Block", (), {"text": text})()]

    def actual_writer(snapshot, frozen_sources):
        # The provider receives the deliberately reversed source order and
        # emits mutations in that same order. The helper must re-order by clock.
        raw = _writer_two(snapshot, frozen_sources)
        raw["memory_decisions"] = raw.pop("_memory_decisions")
        client.messages.create.return_value = Response(json.dumps(raw))
        parsed, _response, _data, used_lean = oneshot_digest._brief_daily(
            user, [], frozen_sources, "2026-09-15", client, "model", owner, "",
            "composition.restart", one_brain=True, memory_snapshot=snapshot)
        assert used_lean is False
        return parsed
    result = run_memory_stage(
        db, context, owner, "2026-09-15", list(reversed(sources)), {"provider": "test"},
        actual_writer,
        acceptance_time="2026-09-15 12:00:00")
    assert client.messages.create.call_count == 1
    assert result["memory"]["incomplete"] is False
    assert len(result["memory"]["applied"]) == 2
    fact = db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    assert fact["revision"] == 2
    assert fact["fields"]["title"] == "Pickup plan"
    assert fact["fields"]["contact"] == "555-0199"
    assert fact["evidence_records"]["description"]["source_email_id"] == "mail-0"


def test_invalid_sibling_is_frozen_as_incomplete_and_good_subset_is_not_applied(tmp_path):
    db, owner, context = _stage(tmp_path)
    sources = _sources()
    result = run_memory_stage(
        db, context, owner, "2026-09-15", sources, {"provider": "test"},
        lambda snapshot, frozen: _writer_two(snapshot, frozen, invalid=True),
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["incomplete"] is True
    assert result["memory"]["applied"] == []
    assert db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["revision"] == 0
    assert any(item.get("reason") == "invalid_field_type" for item in result["memory"]["rejected"])
    assert sum(item.get("reason") == "invalid_field_type"
               for item in result["memory"]["rejected"]) == 1
    assert all("Contact: 555-0199." not in json.dumps(item)
               for item in result["memory"]["rejected"])


def test_three_step_chain_applies_in_source_clock_order(tmp_path):
    db, owner, context = _stage(tmp_path)
    sources = _sources() + [_source("mail-3", "2026-09-15 09:00:00",
                                     "Policy: Pickup ends at six.")]
    result = run_memory_stage(
        db, context, owner, "2026-09-15", list(reversed(sources)), {"provider": "test"},
        lambda snapshot, frozen: _writer_three(snapshot, list(reversed(frozen))),
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["incomplete"] is False
    assert len(result["memory"]["composition"]["applied"]) == 3
    fact = db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    assert fact["revision"] == 3
    assert fact["fields"]["policy"] == "Pickup ends at six"


def test_composition_and_source_admission_apply_as_separate_frozen_units(tmp_path):
    db, owner, context = _stage(tmp_path)
    sources = _sources()
    def writer(snapshot, frozen):
        result = _writer_two(snapshot, frozen)
        source = frozen[0]
        result["_memory_new_context_proposals"] = [{
            "response_ref": "new-pickup", "reason": "Remember this pickup note.",
            "fields": {"context_type": "pickup", "instructions": source["body"]},
            "source_email_id": source["gmail_id"],
            "source_mailbox_user_id": source["source_mailbox_user_id"],
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"],
            "field_quotes": {"instructions": source["body"]},
        }]
        return result
    result = run_memory_stage(
        db, context, owner, "2026-09-15", sources, {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["incomplete"] is False
    assert len(result["memory"]["composition"]["applied"]) == 2
    assert len(result["memory"]["applied"]) == 3
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM briefing_context_facts WHERE user_id=?",
                            (owner,)).fetchone()[0] == 2


def test_known_target_wrong_kind_or_action_blocks_valid_sibling(tmp_path):
    db, owner, context = _stage(tmp_path)
    def writer(snapshot, frozen):
        result = _writer_two(snapshot, frozen)
        result["_memory_decisions"]["mutations"][1]["kind"] = "event"
        result["_memory_decisions"]["mutations"][1]["action"] = "bogus"
        return result
    result = run_memory_stage(
        db, context, owner, "2026-09-15", _sources(), {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["incomplete"] is True
    assert result["memory"]["applied"] == []
    assert db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["revision"] == 0
    assert any(item.get("reason") == "memory_identity_mismatch"
               for item in result["memory"]["rejected"])


def test_unknown_nested_target_is_explicit_and_never_certifies_response(tmp_path):
    db, owner, context = _stage(tmp_path)
    def writer(snapshot, frozen):
        result = _writer_two(snapshot, frozen)
        result["_memory_decisions"]["mutations"] = [
            result["_memory_decisions"]["mutations"][0],
            {"memory_ref": {"secret": "provider body"}, "kind": "context",
             "action": "update", "fields": {"title": "bad"}},
        ]
        result["_memory_proposal_errors"] = [{
            "reason": "invalid_field_type",
            "source_status": {"secret": "provider body"},
            "proposal_index": [], "response_ref": {"raw": "payload"},
        }]
        return result
    result = run_memory_stage(
        db, context, owner, "2026-09-15", _sources(), {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["incomplete"] is True
    assert any(item.get("reason") == "malformed_memory_target" and
               item.get("source_status") == "unknown"
               for item in result["memory"]["rejected"])
    assert db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["revision"] == 0
    assert all("provider body" not in json.dumps(item)
               for item in result["memory"]["rejected"])
    assert any(item.get("source_status") == "unknown"
               for item in result["memory"]["rejected"])


@pytest.mark.parametrize("unknown_target", [
    "unknown-memory-ref", {"nested": "provider body"},
])
def test_unknown_target_appended_to_intact_chain_blocks_every_context_write(
        tmp_path, unknown_target):
    db, owner, context = _stage(tmp_path)
    sources = _sources()
    def writer(snapshot, frozen):
        result = _writer_two(snapshot, frozen)
        result["_memory_decisions"]["mutations"].append({
            "memory_ref": unknown_target, "kind": "context", "action": "update",
            "fields": {"title": "untrusted"},
        })
        return result
    result = run_memory_stage(
        db, context, owner, "2026-09-15", sources, {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["incomplete"] is True
    assert result["memory"]["applied"] == []
    assert result["memory"]["composition"]["applied"] == []
    assert db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["revision"] == 0
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id=?",
                            (context.build_id,)).fetchone()[0] == 0


def test_compact_proposal_marker_keeps_bounded_source_diagnostics_once(tmp_path):
    db, owner, context = _stage(tmp_path)
    source = _sources()[0]
    def writer(_snapshot, _frozen):
        return {"summary": "Covered", "events": [], "action_items": [],
                "_memory_proposal_errors": [{
                    "reason": "invalid_field_type", "source_status": "unknown",
                    "proposal_index": 2, "response_ref": "proposal-2",
                    "response_scope": "daily", "source_email_id": source["gmail_id"],
                    "source_mailbox_user_id": source["source_mailbox_user_id"],
                    "source_timestamp": source["source_timestamp"],
                    "source_version": "version-2",
                }]}
    result = run_memory_stage(
        db, context, owner, "2026-09-15", [source], {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    matches = [item for item in result["memory"]["rejected"]
               if item.get("proposal_index") == 2]
    assert matches == [{
        "reason": "invalid_field_type", "source_status": "unknown",
        "proposal_index": 2, "response_ref": "proposal-2", "response_scope": "daily",
        "source_email_id": source["gmail_id"],
        "source_mailbox_user_id": source["source_mailbox_user_id"],
        "source_timestamp": source["source_timestamp"], "source_version": "version-2",
    }]


def test_chain_crash_after_step_one_resumes_without_writer(tmp_path, monkeypatch):
    db, owner, context = _stage(tmp_path)
    sources = _sources() + [_source("mail-3", "2026-09-15 09:00:00",
                                     "Policy: Pickup ends at six.")]
    import briefing_memory_restart as restart
    original_apply = restart._apply_composition_step
    calls = []
    def crash(store, stage_context, stage_owner, chain, step_index, current_sources):
        if step_index == 1:
            raise RuntimeError("crash after first composition step")
        return original_apply(store, stage_context, stage_owner, chain, step_index,
                              current_sources)
    monkeypatch.setattr(restart, "_apply_composition_step", crash)
    with pytest.raises(RuntimeError, match="crash after first"):
        run_memory_stage(
            db, context, owner, "2026-09-15", sources, {"provider": "test"},
            lambda snapshot, frozen: _writer_three(snapshot, frozen),
            acceptance_time="2026-09-15 12:00:00")
    fact = db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    assert fact["revision"] == 1
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id=?",
                            (context.build_id,)).fetchone()[0] == 1
    monkeypatch.setattr(restart, "_apply_composition_step", original_apply)
    resumed_context = CheckpointContext(
        Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600),
        context.build_id, context.lease_token)
    result = run_memory_stage(
        db, resumed_context, owner, "2026-09-15", sources, {"provider": "test"},
        lambda snapshot, frozen: calls.append(True),
        acceptance_time="2026-09-15 13:00:00")
    assert calls == []
    assert len(result["memory"]["reused"]) == 1
    assert len(result["memory"]["applied"]) == 2
    assert db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["revision"] == 3


def test_chain_lease_loss_after_step_one_preserves_partial_commit(tmp_path, monkeypatch):
    db, owner, context = _stage(tmp_path)
    sources = _sources() + [_source("mail-3", "2026-09-15 09:00:00",
                                     "Policy: Pickup ends at six.")]
    import briefing_memory_restart as restart
    original_apply = restart._apply_composition_step
    def lose_lease(store, stage_context, stage_owner, chain, step_index, current_sources):
        result = original_apply(store, stage_context, stage_owner, chain, step_index,
                                current_sources)
        if step_index == 0:
            with sqlite3.connect(db.db_path) as conn:
                conn.execute("UPDATE briefing_builds SET lease_expires_at=? WHERE build_id=?",
                             ("2000-01-01T00:00:00+00:00", context.build_id))
        return result
    monkeypatch.setattr(restart, "_apply_composition_step", lose_lease)
    with pytest.raises(LeaseLostError):
        run_memory_stage(
            db, context, owner, "2026-09-15", sources, {"provider": "test"},
            _writer_three, acceptance_time="2026-09-15 12:00:00")
    assert db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["revision"] == 1


def test_chain_parent_hide_undo_then_newer_state_stops_remaining_without_writer(tmp_path):
    db, owner, context = _stage(tmp_path)
    sources = _sources() + [_source("mail-3", "2026-09-15 09:00:00",
                                     "Policy: Pickup ends at six.")]
    import briefing_memory_restart as restart
    original_apply = restart._apply_composition_step
    def stop_before_second(store, stage_context, stage_owner, chain, step_index, current_sources):
        if step_index == 1:
            raise RuntimeError("stop after first")
        return original_apply(store, stage_context, stage_owner, chain, step_index,
                              current_sources)
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(restart, "_apply_composition_step", stop_before_second)
    with pytest.raises(RuntimeError, match="stop after first"):
        run_memory_stage(db, context, owner, "2026-09-15", sources, {"provider": "test"},
                         _writer_three, acceptance_time="2026-09-15 12:00:00")
    monkeypatch.undo()
    newest = _source("mail-new", "2026-09-14 12:00:00", "Contact: 555-0111.")
    fact = db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]
    external = {"kind": "context", "action": "update", "memory_ref": fact["memory_ref"],
                "context_id": "ctx-pickup", "item_id": "ctx-pickup", "revision": 1,
                "decision_key": "external-newer", "reason": "new contact",
                "fields": {"contact": "555-0111"}, "source_email_id": newest["gmail_id"],
                "source_mailbox_user_id": newest["source_mailbox_user_id"],
                "source_timestamp": newest["source_timestamp"], "evidence_quote": newest["body"],
                "field_quotes": {"contact": newest["body"]}}
    assert db.apply_memory_decisions(owner, fact and {"owner_id": owner, "facts": [fact],
                                                       "manifest": {"supplied_refs": [fact["memory_ref"]]}},
                                     [external], [newest], "external-build",
                                     acceptance_time="2026-09-15 12:40:00")["applied"]
    assert db.hide_briefing_context(owner, "ctx-pickup", decision_id="hide-between",
                                    applied_at="2026-09-15 12:41:00")["applied"]
    assert db.undo_briefing_context_hide(owner, "ctx-pickup", "hide-between",
                                         applied_at="2026-09-15 12:42:00")["applied"]
    resumed = CheckpointContext(Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600),
                                context.build_id, context.lease_token)
    calls = []
    result = run_memory_stage(db, resumed, owner, "2026-09-15", sources,
                              {"provider": "test"}, lambda *_: calls.append(True),
                              acceptance_time="2026-09-15 13:00:00")
    assert calls == []
    assert result["memory"]["incomplete"] is True
    assert result["memory"]["composition"]["rejected"][0]["reason"] == "context_state_changed"


def test_saved_chain_tampering_fails_before_second_writer_call(tmp_path):
    db, owner, context = _stage(tmp_path)
    sources = _sources()
    run_memory_stage(db, context, owner, "2026-09-15", sources, {"provider": "test"},
                     lambda snapshot, frozen: _writer_two(snapshot, frozen),
                     acceptance_time="2026-09-15 12:00:00")
    with sqlite3.connect(db.db_path) as conn:
        row = conn.execute(
            "SELECT payload FROM briefing_checkpoints WHERE build_id=? AND stage_key=?",
            (context.build_id, "memory-stage-response-v1"),
        ).fetchone()
        payload = json.loads(row[0])
        payload["application"]["composition_chains"][0]["owner_id"] = "other-owner"
        chain = payload["application"]["composition_chains"][0]
        chain.pop("digest")
        chain["digest"] = _digest(chain)
        payload_text = json.dumps(payload, sort_keys=True)
        conn.execute("UPDATE briefing_checkpoints SET payload=? WHERE build_id=? AND stage_key=?",
                     (payload_text, context.build_id,
                      "memory-stage-response-v1"))
        conn.execute("UPDATE briefing_checkpoints SET checksum=? WHERE build_id=? AND stage_key=?",
                     (hashlib.sha256(payload_text.encode()).hexdigest(), context.build_id,
                      "memory-stage-response-v1"))
    calls = []
    with pytest.raises(FrozenCheckpointError):
        run_memory_stage(db, context, owner, "2026-09-15", sources, {"provider": "test"},
                         lambda snapshot, frozen: _writer_two(snapshot, frozen, calls=calls),
                         acceptance_time="2026-09-15 13:00:00")
    assert calls == []


def test_explicit_null_composition_container_is_not_legacy_absence(tmp_path):
    db, owner, context = _stage(tmp_path)
    sources = _sources()
    run_memory_stage(db, context, owner, "2026-09-15", sources, {"provider": "test"},
                     lambda snapshot, frozen: _writer_two(snapshot, frozen),
                     acceptance_time="2026-09-15 12:00:00")
    with sqlite3.connect(db.db_path) as conn:
        row = conn.execute("SELECT payload FROM briefing_checkpoints WHERE build_id=? AND stage_key=?",
                           (context.build_id, "memory-stage-response-v1")).fetchone()
        payload = json.loads(row[0])
        payload["application"]["composition_chains"] = None
        payload_text = json.dumps(payload, sort_keys=True)
        conn.execute("UPDATE briefing_checkpoints SET payload=?, checksum=? WHERE build_id=? AND stage_key=?",
                     (payload_text, hashlib.sha256(payload_text.encode()).hexdigest(),
                      context.build_id, "memory-stage-response-v1"))
    with pytest.raises(FrozenCheckpointError, match="composition chains"):
        run_memory_stage(db, context, owner, "2026-09-15", sources, {"provider": "test"},
                         lambda *_: pytest.fail("writer must not run"),
                         acceptance_time="2026-09-15 13:00:00")


@pytest.mark.parametrize("application_version", [1, 2])
def test_genuine_legacy_saved_rejected_multiupdate_replays_without_writer(
        tmp_path, application_version):
    db, owner, context = _stage(tmp_path)
    sources = _sources()
    run_memory_stage(db, context, owner, "2026-09-15", sources, {"provider": "test"},
                     lambda snapshot, frozen: _writer_two(snapshot, frozen),
                     acceptance_time="2026-09-15 12:00:00")
    with sqlite3.connect(db.db_path) as conn:
        row = conn.execute("SELECT payload FROM briefing_checkpoints WHERE build_id=? AND stage_key=?",
                           (context.build_id, "memory-stage-response-v1")).fetchone()
        payload = json.loads(row[0])
        application = payload["application"]
        application.pop("composition_chains", None)
        application["application_version"] = application_version
        application["decisions"] = []
        application["admission_refs"] = []
        application["recovery_refs"] = []
        application["rejected"] = [{
            "memory_ref": payload["parsed"]["_memory_decisions"]["mutations"][0]["memory_ref"],
            "reason": "multiple_updates_require_composition",
        }]
        application["incomplete"] = True
        payload_text = json.dumps(payload, sort_keys=True)
        conn.execute("UPDATE briefing_checkpoints SET payload=?, checksum=? WHERE build_id=? AND stage_key=?",
                     (payload_text, hashlib.sha256(payload_text.encode()).hexdigest(),
                      context.build_id, "memory-stage-response-v1"))
    calls = []
    result = run_memory_stage(
        db, context, owner, "2026-09-15", sources, {"provider": "test"},
        lambda *_: calls.append(True), acceptance_time="2026-09-15 13:00:00")
    assert calls == []
    assert result["memory"]["incomplete"] is True
    assert result["memory"]["applied"] == []
    assert any(item.get("reason") == "multiple_updates_require_composition"
               for item in result["memory"]["rejected"])


def test_duplicate_event_updates_remain_rejected_without_partial_application(tmp_path):
    db = Database(str(tmp_path / "event-duplicate.db"))
    owner = db.create_user("event-composition@example.com", "event-composition-google")
    db.add_pending_event("practice", "Practice", "2026-09-24 18:00:00",
                         end_time="2026-09-24 20:00:00", user_id=owner,
                         source_email_id="old-mail")
    with db._connection() as conn:
        conn.execute("UPDATE pending_events SET source_mailbox_user_id=? WHERE event_id=?",
                     ("mailbox-a", "practice"))
    old = _source("old-mail", "2026-09-04 12:00:00",
                   "Practice is September 24 from 6 PM to 8 PM.")
    assert db.register_briefing_item_source(owner, "event", "practice", old)
    user = db.get_user(owner)
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = store.claim(user["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
                        "event-composition-worker", input_manifest={"source": "event"},
                        pipeline_version="briefing-pipeline-v1")
    context = CheckpointContext(store, claim.build_id, claim.lease_token)
    source = _source("new-mail", "2026-09-08 12:00:00",
                     "Practice is September 24 from 6:30 PM to 8:30 PM.")
    def writer(snapshot, frozen):
        fact = next(item for item in snapshot["facts"] if item["kind"] == "event")
        mutation = {"kind": "event", "action": "update", "memory_ref": fact["memory_ref"],
                    "item_id": "practice", "revision": fact["revision"],
                    "reason": "New schedule confirmed", "values": {
                        "start_time": "2026-09-24 18:30:00",
                        "end_time": "2026-09-24 20:30:00"},
                    "source_email_id": source["gmail_id"],
                    "source_mailbox_user_id": source["source_mailbox_user_id"],
                    "source_timestamp": source["source_timestamp"],
                    "evidence_quote": source["body"],
                    "field_quotes": {"start_time": source["body"],
                                     "end_time": source["body"]}}
        return {"summary": "Moved", "events": [], "action_items": [],
                "_memory_decisions": {"mutations": [dict(mutation), dict(mutation)]}}
    result = run_memory_stage(db, context, owner, "2026-09-15", [source],
                              {"provider": "test"}, writer,
                              acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["applied"] == []
    assert any(item.get("reason") == "multiple_updates_require_composition"
               for item in result["memory"]["rejected"])
    assert db.get_pending_event("practice")["start_time"] == "2026-09-24 18:00:00"


def test_saved_chain_rejects_ordinary_decision_same_context_id_without_ref(tmp_path):
    db, owner, context = _stage(tmp_path)
    sources = _sources()
    run_memory_stage(db, context, owner, "2026-09-15", sources, {"provider": "test"},
                     lambda snapshot, frozen: _writer_two(snapshot, frozen),
                     acceptance_time="2026-09-15 12:00:00")
    with sqlite3.connect(db.db_path) as conn:
        row = conn.execute("SELECT payload FROM briefing_checkpoints WHERE build_id=? AND stage_key=?",
                           (context.build_id, "memory-stage-response-v1")).fetchone()
        payload = json.loads(row[0])
        payload["application"]["decisions"].append({
            "kind": "context", "action": "update", "context_id": "ctx-pickup",
            "item_id": "ctx-pickup", "decision_key": "ordinary-overlap"})
        payload_text = json.dumps(payload, sort_keys=True)
        conn.execute("UPDATE briefing_checkpoints SET payload=?, checksum=? WHERE build_id=? AND stage_key=?",
                     (payload_text, hashlib.sha256(payload_text.encode()).hexdigest(),
                      context.build_id, "memory-stage-response-v1"))
    with pytest.raises(FrozenCheckpointError, match="composition target"):
        run_memory_stage(db, context, owner, "2026-09-15", sources, {"provider": "test"},
                         lambda *_: pytest.fail("writer must not run"),
                         acceptance_time="2026-09-15 13:00:00")


@pytest.mark.parametrize("tamper", ["owner", "build", "acceptance", "snapshot", "duplicate"])
def test_saved_chain_binding_matrix_rejects_checksum_valid_tampering(tmp_path, tamper):
    db, owner, context = _stage(tmp_path)
    sources = _sources()
    run_memory_stage(db, context, owner, "2026-09-15", sources, {"provider": "test"},
                     lambda snapshot, frozen: _writer_two(snapshot, frozen),
                     acceptance_time="2026-09-15 12:00:00")
    with sqlite3.connect(db.db_path) as conn:
        row = conn.execute("SELECT payload FROM briefing_checkpoints WHERE build_id=? AND stage_key=?",
                           (context.build_id, "memory-stage-response-v1")).fetchone()
        payload = json.loads(row[0])
        chain = payload["application"]["composition_chains"][0]
        if tamper == "owner":
            chain["owner_id"] = "other-owner"
            chain.pop("digest")
            chain["digest"] = _digest(chain)
        elif tamper == "build":
            chain["build_id"] = "other-build"
            chain.pop("digest")
            chain["digest"] = _digest(chain)
        elif tamper == "acceptance":
            chain["acceptance_time"] = "2026-09-16 12:00:00"
            chain.pop("digest")
            chain["digest"] = _digest(chain)
        elif tamper == "snapshot":
            chain["target"]["snapshot"]["fields"]["title"] = "forged"
            chain.pop("digest")
            chain["digest"] = _digest(chain)
        else:
            payload["application"]["composition_chains"].append(copy.deepcopy(chain))
        payload_text = json.dumps(payload, sort_keys=True)
        conn.execute("UPDATE briefing_checkpoints SET payload=?, checksum=? WHERE build_id=? AND stage_key=?",
                     (payload_text, hashlib.sha256(payload_text.encode()).hexdigest(),
                      context.build_id, "memory-stage-response-v1"))
    with pytest.raises(FrozenCheckpointError):
        run_memory_stage(db, context, owner, "2026-09-15", sources, {"provider": "test"},
                         lambda *_: pytest.fail("writer must not run"),
                         acceptance_time="2026-09-15 13:00:00")


def test_legacy_response_without_composition_chains_keeps_old_semantics(tmp_path):
    db, owner, context = _stage(tmp_path)
    source = _sources()[0]
    result = run_memory_stage(
        db, context, owner, "2026-09-15", [source], {"provider": "test"},
        lambda snapshot, frozen: {"summary": "Covered", "events": [], "action_items": [],
                                  "_memory_decisions": {"mutations": [{
                                      "kind": "context", "action": "update",
                                      "memory_ref": snapshot["facts"][0]["memory_ref"],
                                      "revision": 0, "reason": "one update",
                                      "fields": {"title": "Pickup plan"},
                                      "source_email_id": source["gmail_id"],
                                      "source_mailbox_user_id": source["source_mailbox_user_id"],
                                      "source_timestamp": source["source_timestamp"],
                                      "evidence_quote": source["body"],
                                      "field_quotes": {"title": source["body"]},
                                  }]}},
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["applied"]
    calls = []
    resumed = run_memory_stage(
        db, context, owner, "2026-09-15", [source], {"provider": "test"},
        lambda snapshot, frozen: calls.append(True),
        acceptance_time="2026-09-15 13:00:00")
    assert resumed["memory"]["reused"]
    assert calls == []
