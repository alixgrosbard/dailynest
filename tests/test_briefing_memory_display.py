"""Server-owned binding of explicitly requested context display rows."""

import copy

import pytest

from briefing_checkpoints import CheckpointContext, Checkpoints
from briefing_memory_display import bind_memory_context_display
from briefing_memory_restart import run_memory_stage
from database import Database


def _fact(*, revision=0, memory_ref="mem-pickup", context_id="ctx-pickup",
          status="active"):
    return {
        "memory_ref": memory_ref, "kind": "context", "owner_id": "owner-a",
        "item_id": context_id, "revision": revision, "status": status,
        "fields": {"context_type": "pickup", "description": "Aunt Maya picks up Jack."},
        "evidence_records": {"description": {"value": "Aunt Maya picks up Jack.",
                                                 "evidence_status": "verified",
                                                 "source_email_id": "mail-1",
                                                 "source_mailbox_user_id": "mailbox-a",
                                                 "source_timestamp": "2026-09-15 09:00:00",
                                                 "source_version": "version-1",
                                                 "evidence_quote": "Aunt Maya picks up Jack."}},
        "source": {"source_email_id": "mail-1", "source_mailbox_user_id": "mailbox-a",
                    "source_timestamp": "2026-09-15 09:00:00", "source_version": "version-1"},
        "parent_decision": [],
    }


def _snap(fact=None):
    fact = fact or _fact()
    return {"owner_id": "owner-a", "as_of": "2026-09-15", "facts": [fact],
            "manifest": {"supplied_refs": [fact["memory_ref"]]}}


def _app(**overrides):
    value = {"application_version": 2, "decisions": [], "admission_refs": [],
             "recovery_refs": [], "composition_chains": [], "rejected": [],
             "unaccounted": [], "reviewed_refs": [], "incomplete": False}
    value.update(overrides)
    return value


def _memory(*, applied=None, reused=None, composition=None):
    return {"applied": applied or [], "reused": reused or [],
            "composition": composition or {"applied": [], "reused": [],
                                             "rejected": [], "remaining": []},
            "rejected": [], "unaccounted": [], "incomplete": False}


def _request(**values):
    result = {"section": "Today", "memory_ref": "mem-pickup", "revision": 0,
              "title": "Pickup plan", "fields": {"description": "Aunt Maya picks up Jack."}}
    result.update(values)
    return result


def test_existing_request_binds_exact_frozen_identity_and_writer_words():
    fact = _fact()
    result = bind_memory_context_display(
        [_request()], _snap(fact), _app(), _memory(), _snap(fact), "owner-a")
    assert result["errors"] == []
    assert result["incomplete"] is False
    assert result["rows"] == [{
        "section": "Today", "item_id": "ctx-pickup", "memory_ref": "mem-pickup",
        "revision": 0, "title": "Pickup plan",
        "fields": {"description": "Aunt Maya picks up Jack."},
        "source": fact["source"],
    }]


def test_new_request_requires_successfully_applied_admission_and_preserves_identity():
    fact = _fact(memory_ref="mem-new", context_id="ctx-new")
    request = _request(memory_ref=None, revision=None, response_ref="pickup-local")
    app = _app(admission_refs=[{"decision_key": "admit-key", "context_id": "ctx-new",
                               "response_ref": "pickup-local", "response_scope": "scope-a"}])
    bindings = {"scope-a": {"pickup-local": {"context_id": "ctx-new",
                                                "decision_key": "admit-key",
                                                "owner_id": "owner-a", "kind": "context",
                                                "revision": 0}}}
    result = bind_memory_context_display(
        [request], _snap(), app, _memory(applied=[{"decision_key": "admit-key",
                                                   "context_id": "ctx-new", "revision": 0,
                                                   "action": "create"}]),
        _snap(fact), "owner-a", bindings=bindings, response_scope="scope-a")
    assert result["errors"] == []
    assert result["rows"][0]["item_id"] == "ctx-new"
    assert result["rows"][0]["memory_ref"] == "mem-new"
    assert result["rows"][0]["revision"] == 0


def test_partial_chain_and_current_parent_state_are_explicit_stale_rejections():
    original = _fact()
    current = _fact(revision=1)
    chain = {"target": {"memory_ref": "mem-pickup", "context_id": "ctx-pickup"},
             "steps": [{"result_revision": 1}], "chain_key": "chain-1"}
    app = _app(composition_chains=[chain])
    memory = _memory(composition={"applied": [], "reused": [],
                                  "rejected": [{"memory_ref": "mem-pickup",
                                                "reason": "context_state_changed"}],
                                  "remaining": [{"memory_ref": "mem-pickup"}]})
    result = bind_memory_context_display(
        [_request()], _snap(original), app, memory, _snap(current), "owner-a")
    assert result["rows"] == []
    assert result["incomplete"] is True
    assert result["errors"][0]["reason"] in {"partial_application", "stale_revision"}


def test_complete_composition_chain_binds_only_its_final_receipt_revision():
    original = _fact()
    current = _fact(revision=2)
    chain = {"target": {"memory_ref": "mem-pickup", "context_id": "ctx-pickup"},
             "steps": [{"decision_key": "step-1"}, {"decision_key": "step-2"}],
             "chain_key": "chain-1"}
    app = _app(composition_chains=[chain])
    memory = _memory(composition={
        "applied": [{"decision_key": "step-1", "memory_ref": "mem-pickup", "revision": 1},
                    {"decision_key": "step-2", "memory_ref": "mem-pickup", "revision": 2}],
        "reused": [], "rejected": [], "remaining": []})
    result = bind_memory_context_display(
        [_request()], _snap(original), app, memory, _snap(current), "owner-a")
    assert result["errors"] == []
    assert result["rows"][0]["revision"] == 2


@pytest.mark.parametrize("bad", [
    {"memory_ref": {"nested": "payload"}},
    {"memory_ref": "mem-pickup", "revision": True},
    {"memory_ref": "mem-pickup", "owner_id": "forged"},
])
def test_malformed_or_forged_requests_are_bounded_and_replace_untrusted_rows(bad):
    request = _request(**bad)
    result = bind_memory_context_display(
        [request], _snap(), _app(), _memory(), _snap(), "owner-a",
        untrusted_rows=[{"item_id": "forged", "title": "Do not accept"}])
    assert result["rows"] == [] or result["rows"][0].get("item_id") == "ctx-pickup"
    assert result["incomplete"] is True
    assert result["errors"]
    assert "payload" not in repr(result["errors"])


def test_hidden_current_fact_never_overridden_by_display_request():
    result = bind_memory_context_display(
        [_request()], _snap(), _app(), _memory(), _snap(_fact(status="hidden")), "owner-a")
    assert result["rows"] == []
    assert result["errors"][0]["reason"] == "inactive_parent_state"


def test_existing_request_allows_coordinator_scope_stamp_and_child_is_not_content():
    fact = _fact()
    result = bind_memory_context_display(
        [_request()], _snap(fact), _app(), _memory(), _snap(fact), "owner-a",
        response_scope="server-scope")
    assert result["errors"] == []
    assert result["rows"][0]["memory_ref"] == "mem-pickup"
    child_only = bind_memory_context_display(
        [{"section": "Today", "memory_ref": "mem-pickup", "revision": 0,
          "child": "Jack"}], _snap(fact), _app(), _memory(), _snap(fact), "owner-a")
    assert child_only["rows"] == []
    assert child_only["errors"][0]["reason"] == "display_words_required"


def test_conflicting_repeat_identity_is_explicit_and_not_selected():
    fact = _fact()
    first = _request(title="First wording")
    second = _request(title="Second wording")
    result = bind_memory_context_display(
        [first, second], _snap(fact), _app(), _memory(), _snap(fact), "owner-a")
    assert result["rows"] == []
    assert [item["request_index"] for item in result["errors"]] == [0, 1]
    assert all(item["reason"] == "conflicting_repeat" for item in result["errors"])


def test_run_memory_stage_binds_after_sqlite_application_and_replaces_writer_rows(tmp_path):
    db = Database(str(tmp_path / "display-stage.db"))
    owner = db.create_user("display@example.com", "display-google")
    source = {"gmail_id": "mail-1", "source_mailbox_user_id": "mailbox-a",
              "source_timestamp": "2026-09-13 09:00:00",
              "subject": "Pickup", "body": "Old wording. Aunt Maya picks up Jack."}
    seed = {"kind": "context", "action": "create", "context_id": "ctx-pickup",
            "decision_key": "seed-display", "revision": 0,
            "fields": {"context_type": "pickup", "description": "Aunt Maya picks up Jack."},
            "source_email_id": source["gmail_id"],
            "source_mailbox_user_id": source["source_mailbox_user_id"],
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"],
            "field_quotes": {"description": source["body"]}}
    assert db.apply_memory_decisions(
        owner, {"owner_id": owner, "facts": [], "manifest": {}}, [seed], [source],
        "seed-display-build", acceptance_time="2026-09-13 12:00:00")["applied"]
    user = db.get_user(owner)
    checkpoints = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = checkpoints.claim(user["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
                             "display-worker", input_manifest={"source": "mail-1"},
                             pipeline_version="briefing-pipeline-v1")
    assert claim.acquired
    context = CheckpointContext(checkpoints, claim.build_id, claim.lease_token)
    ref = db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["memory_ref"]
    calls = []

    def writer(snapshot, sources):
        calls.append(True)
        return {"summary": "bound", "events": [], "action_items": [],
                "_memory_response_scope": "server-scope",
                "_memory_context_rows": [{"item_id": "forged", "title": "bad"}],
                "_memory_context_display_requests": [{
                    "section": "Today", "memory_ref": ref, "revision": 0,
                    "title": "Pickup plan",
                    "fields": {"description": "Aunt Maya picks up Jack."},
                }],
                "_memory_decisions": {"reviewed_refs": [ref], "mutations": []}}

    result = run_memory_stage(
        db, context, owner, "2026-09-15", [source], {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert calls == [True]
    assert result["memory"]["display"]["errors"] == []
    assert result["parsed"]["_memory_context_rows"][0]["item_id"] == "ctx-pickup"
    assert result["parsed"]["_memory_context_rows"][0]["title"] == "Pickup plan"
    assert result["memory"]["incomplete"] is False, (
        result["memory"]["rejected"], result["memory"]["unaccounted"])


def test_run_memory_stage_binds_the_receipted_revision_after_an_update(tmp_path):
    db = Database(str(tmp_path / "display-update.db"))
    owner = db.create_user("display-update@example.com", "display-update-google")
    seed_source = {"gmail_id": "mail-0", "source_mailbox_user_id": "mailbox-a",
                   "source_timestamp": "2026-09-13 09:00:00",
                   "subject": "Pickup", "body": "Old wording."}
    source = {"gmail_id": "mail-1", "source_mailbox_user_id": "mailbox-a",
              "source_timestamp": "2026-09-14 09:00:00",
              "subject": "Pickup", "body": "Aunt Maya picks up Jack."}
    seed = {"kind": "context", "action": "create", "context_id": "ctx-pickup",
            "decision_key": "seed-display-update", "revision": 0,
            "fields": {"context_type": "pickup", "description": "Old wording."},
            "source_email_id": seed_source["gmail_id"],
            "source_mailbox_user_id": seed_source["source_mailbox_user_id"],
            "source_timestamp": seed_source["source_timestamp"],
            "evidence_quote": seed_source["body"],
            "field_quotes": {"description": seed_source["body"]}}
    assert db.apply_memory_decisions(
        owner, {"owner_id": owner, "facts": [], "manifest": {}}, [seed], [seed_source],
        "seed-display-update-build", acceptance_time="2026-09-13 12:00:00")["applied"]
    user = db.get_user(owner)
    checkpoints = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = checkpoints.claim(user["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
                             "display-update-worker", input_manifest={"source": "mail-1"},
                             pipeline_version="briefing-pipeline-v1")
    assert claim.acquired
    context = CheckpointContext(checkpoints, claim.build_id, claim.lease_token)
    ref = db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["memory_ref"]

    def writer(snapshot, sources):
        return {"summary": "updated", "events": [], "action_items": [],
                "_memory_response_scope": "server-scope",
                "_memory_context_display_requests": [{
                    "section": "Later", "memory_ref": ref, "revision": 0,
                    "title": "Pickup plan", "fields": {
                        "description": "Aunt Maya picks up Jack.",
                    },
                }], "_memory_decisions": {"reviewed_refs": [], "mutations": [{
                    "kind": "context", "action": "update", "memory_ref": ref,
                    "revision": 0, "reason": "new pickup wording",
                    "fields": {"description": "Aunt Maya picks up Jack."},
                    "source_email_id": sources[0]["gmail_id"],
                    "source_mailbox_user_id": sources[0]["source_mailbox_user_id"],
                    "source_timestamp": sources[0]["source_timestamp"],
                    "evidence_quote": sources[0]["body"],
                    "field_quotes": {"description": sources[0]["body"]},
                }]}}

    result = run_memory_stage(
        db, context, owner, "2026-09-15", [source], {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["applied"], (result["memory"]["rejected"],
                                             result["memory"]["unaccounted"])
    assert result["memory"]["display"]["errors"] == []
    assert result["parsed"]["_memory_context_rows"][0]["revision"] == 1
    assert result["parsed"]["_memory_context_rows"][0]["section"] == "Later"
