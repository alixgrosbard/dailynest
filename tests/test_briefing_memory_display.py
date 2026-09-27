"""Server-owned binding of explicitly requested context display rows."""

import copy
import json
import types

import pytest

from briefing_checkpoints import CheckpointContext, Checkpoints
from briefing_memory_display import (bind_memory_context_display,
                                      memory_context_binding_digest)
from briefing_memory_restart import run_memory_stage
from database import Database
from oneshot_digest import render_oneshot_artifact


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


def _composition_source_for_display(source_id, timestamp, body):
    return {"gmail_id": source_id, "source_mailbox_user_id": "mailbox-a",
            "source_timestamp": timestamp, "subject": "Family context",
            "body": body}


def _composition_sources_for_display():
    return [
        _composition_source_for_display(
            "mail-1", "2026-09-13 09:00:00", "Title: Pickup plan."),
        _composition_source_for_display(
            "mail-2", "2026-09-14 09:00:00", "Contact: 555-0199."),
        _composition_source_for_display(
            "mail-3", "2026-09-15 09:00:00", "Policy: Pickup ends at six."),
    ]


def _composition_stage_for_display(tmp_path):
    db = Database(str(tmp_path / "display-composition.db"))
    owner = db.create_user("display-composition@example.com",
                           "display-composition-google")
    original = _composition_source_for_display(
        "mail-0", "2026-09-12 09:00:00",
        "Pickup policy: Maya may pick up Jack. Contact: 555-0100.")
    seed = {"kind": "context", "action": "create", "context_id": "ctx-pickup",
            "decision_key": "seed-display-composition", "revision": 0,
            "fields": {"context_type": "pickup",
                        "description": "Maya may pick up Jack.",
                        "contact": "555-0100"},
            "source_email_id": original["gmail_id"],
            "source_mailbox_user_id": original["source_mailbox_user_id"],
            "source_timestamp": original["source_timestamp"],
            "evidence_quote": original["body"],
            "field_quotes": {"description": original["body"],
                             "contact": original["body"]}}
    assert db.apply_memory_decisions(
        owner, {"owner_id": owner, "facts": [], "manifest": {}}, [seed], [original],
        "seed-display-composition-build", acceptance_time="2026-09-12 12:00:00")["applied"]
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = store.claim(
        db.get_user(owner)["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
        "display-composition-worker", input_manifest={"source": "context"},
        pipeline_version="briefing-pipeline-v1")
    assert claim.acquired
    return db, owner, CheckpointContext(store, claim.build_id, claim.lease_token)


def _composition_writer_for_display(snapshot, sources):
    ref = snapshot["facts"][0]["memory_ref"]
    values = {
        "mail-1": ({"title": "Pickup plan"}, "title from source"),
        "mail-2": ({"contact": "555-0199"}, "contact from source"),
        "mail-3": ({"policy": "Pickup ends at six"}, "policy from source"),
    }
    mutations = []
    for source in sources:
        fields, reason = values[source["gmail_id"]]
        field = next(iter(fields))
        mutations.append({
            "kind": "context", "action": "update", "memory_ref": ref,
            "revision": 0, "reason": reason, "fields": fields,
            "source_email_id": source["gmail_id"],
            "source_mailbox_user_id": source["source_mailbox_user_id"],
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"],
            "field_quotes": {field: source["body"]},
        })
    return {"summary": "Pickup is covered.", "events": [], "action_items": [],
            "_memory_decisions": {"reviewed_refs": [], "mutations": mutations}}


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


def test_old_source_day_word_is_not_displayed_as_current_instruction():
    fact = _fact()
    request = _request(fields={"description": "Aunt Maya picks up Jack today."})

    fresh = bind_memory_context_display(
        [request], _snap(fact), _app(), _memory(), _snap(fact), "owner-a",
        display_day="2026-09-15")
    stale = bind_memory_context_display(
        [request], _snap(fact), _app(), _memory(), _snap(fact), "owner-a",
        display_day="2026-09-17")

    assert len(fresh["rows"]) == 1
    assert stale["rows"] == []
    assert stale["errors"][0]["reason"] == "stale_source_day_wording"


@pytest.mark.parametrize("change", [
    lambda rows, marker: rows[0].update({"title": "Changed wording"}),
    lambda rows, marker: rows[0]["source"].update({"source_id": "other-source"}),
    lambda rows, marker: marker["rows"][0].update({"expected_revision": 99}),
    lambda rows, marker: marker.update({"error_count": 1}),
])
def test_binding_digest_covers_words_identity_and_completeness(change):
    fact = _fact()
    result = bind_memory_context_display(
        [_request()], _snap(fact), _app(), _memory(), _snap(fact), "owner-a")
    marker = result["binding"]
    assert marker["binding_digest"] == memory_context_binding_digest(
        marker, result["rows"])
    rows = copy.deepcopy(result["rows"])
    changed_marker = copy.deepcopy(marker)
    change(rows, changed_marker)
    assert memory_context_binding_digest(changed_marker, rows) != marker["binding_digest"]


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
        [dict(request, response_scope="scope-a")], _snap(), app, _memory(applied=[{"decision_key": "admit-key",
                                                   "context_id": "ctx-new", "revision": 0,
                                                   "action": "create"}]),
        _snap(fact), "owner-a", bindings=bindings)
    assert result["errors"] == []
    assert result["rows"][0]["item_id"] == "ctx-new"
    assert result["rows"][0]["memory_ref"] == "mem-new"
    assert result["rows"][0]["revision"] == 0


def test_hidden_known_new_admission_is_rejected_before_missing_receipt_fallback():
    app = _app(admission_refs=[{"decision_key": "admit-key", "context_id": "ctx-new",
                               "response_ref": "pickup-local", "response_scope": "scope-a"}])
    bindings = {"scope-a": {"pickup-local": {"context_id": "ctx-new",
                                                "decision_key": "admit-key",
                                                "owner_id": "owner-a", "kind": "context",
                                                "revision": 0}}}
    result = bind_memory_context_display(
        [{"section": "Today", "response_ref": "pickup-local",
          "response_scope": "scope-a", "title": "Pickup plan"}], _snap(), app,
        _memory(), _snap(_fact(memory_ref="mem-new", context_id="ctx-new",
                               status="hidden")), "owner-a", bindings=bindings)
    assert result["rows"] == []
    assert result["errors"][0]["reason"] == "inactive_parent_state"


def test_unhashable_section_is_a_bounded_transport_error():
    result = bind_memory_context_display(
        [{"section": {}, "memory_ref": "mem-pickup", "revision": 0,
          "title": "Pickup plan"}], _snap(), _app(), _memory(), _snap(), "owner-a")
    assert result["rows"] == []
    assert result["errors"][0]["reason"] == "invalid_section"


def test_reused_admission_allows_current_scope_alias_for_original_receipt_binding():
    fact = _fact(memory_ref="mem-new", context_id="ctx-new")
    app = _app(admission_refs=[{
        "decision_key": "admit-key", "context_id": "ctx-new",
        "response_ref": "old-local", "response_scope": "old-build-scope",
    }])
    bindings = {"current-build-scope": {"current-local": {
        "context_id": "ctx-new", "decision_key": "admit-key",
        "owner_id": "owner-a", "kind": "context", "revision": 0,
    }}}
    result = bind_memory_context_display(
        [_request(memory_ref=None, revision=None, response_ref="current-local")],
        _snap(), app, _memory(reused=[{"decision_key": "admit-key",
                                      "context_id": "ctx-new", "revision": 0,
                                      "action": "create"}]), _snap(fact), "owner-a",
        bindings=bindings, response_scope="current-build-scope")
    assert result["errors"] == []
    assert result["rows"][0]["item_id"] == "ctx-new"


def test_existing_and_new_aliases_for_one_context_are_explicitly_deduplicated():
    fact = _fact(memory_ref="mem-new", context_id="ctx-new")
    app = _app(admission_refs=[{"decision_key": "admit-key", "context_id": "ctx-new",
                               "response_ref": "pickup-local", "response_scope": "scope-a"}])
    bindings = {"scope-a": {"pickup-local": {"context_id": "ctx-new",
                                                "decision_key": "admit-key",
                                                "owner_id": "owner-a", "kind": "context",
                                                "revision": 0}}}
    requests = [_request(memory_ref="mem-new"),
                _request(memory_ref=None, revision=None, response_ref="pickup-local",
                         response_scope="scope-a")]
    result = bind_memory_context_display(
        requests, _snap(fact), app,
        _memory(applied=[{"decision_key": "admit-key", "context_id": "ctx-new",
                           "revision": 0, "action": "create"}]),
        _snap(fact), "owner-a", bindings=bindings)
    assert len(result["rows"]) == 1
    assert result["errors"][0]["reason"] == "duplicate_display_request"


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
        "applied": [{"decision_key": "step-1", "memory_ref": "mem-pickup",
                     "context_id": "ctx-pickup", "revision": 1},
                    {"decision_key": "step-2", "memory_ref": "mem-pickup",
                     "context_id": "ctx-pickup", "revision": 2}],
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
    assert not any("item_id" in row for row in result["rows"])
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
        [_request(response_scope="server-scope")], _snap(fact), _app(), _memory(),
        _snap(fact), "owner-a")
    assert result["errors"] == []
    assert result["rows"][0]["memory_ref"] == "mem-pickup"
    child_only = bind_memory_context_display(
        [{"section": "Today", "memory_ref": "mem-pickup", "revision": 0,
          "child": "Jack"}], _snap(fact), _app(), _memory(), _snap(fact), "owner-a")
    assert child_only["rows"] == []
    assert child_only["errors"][0]["reason"] == "display_words_required"


def test_blank_optional_title_keeps_verified_context_fields():
    request = _request(title="  ")
    result = bind_memory_context_display(
        [request], _snap(), _app(), _memory(), _snap(), "owner-a")

    assert result["errors"] == []
    assert len(result["rows"]) == 1
    assert "title" not in result["rows"][0]
    assert result["rows"][0]["fields"] == request["fields"]
    assert result["rows"][0]["memory_ref"] == "mem-pickup"


def test_conflicting_repeat_identity_is_explicit_and_not_selected():
    fact = _fact()
    first = _request(title="First wording")
    second = _request(title="Second wording")
    third = _request(title="Third wording")
    result = bind_memory_context_display(
        [first, second, third], _snap(fact), _app(), _memory(), _snap(fact), "owner-a")
    assert result["rows"] == []
    assert [item["request_index"] for item in result["errors"]] == [0, 1, 2]
    assert all(item["reason"] == "conflicting_repeat" for item in result["errors"])


def test_exact_repeat_is_canonicalized_with_explicit_accounting():
    fact = _fact()
    result = bind_memory_context_display(
        [_request(), _request()], _snap(fact), _app(), _memory(), _snap(fact), "owner-a")
    assert len(result["rows"]) == 1
    assert result["errors"][0]["reason"] == "duplicate_display_request"


def test_transport_errors_and_conflicts_survive_server_binding_without_payloads():
    result = bind_memory_context_display(
        [], _snap(), _app(), _memory(), _snap(), "owner-a",
        transport_errors=[{"reason": "invalid_memory_ref", "request_index": 3,
                           "response_ref": "bad", "body": "private"}],
        transport_conflicts=[{"reason": "conflicting_duplicate_display_request",
                              "request_index": 4, "response_scope": "scope-a"}])
    assert [item["reason"] for item in result["errors"]] == [
        "invalid_memory_ref", "conflicting_duplicate_display_request"]
    assert result["incomplete"] is True
    assert "private" not in repr(result["errors"])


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


def test_actual_gathered_provider_union_binds_and_renders_artifact(tmp_path):
    import oneshot_digest as od

    db = Database(str(tmp_path / "display-gathered.db"))
    owner = db.create_user("display-gathered@example.com", "display-gathered-google")
    seed_source = {"gmail_id": "mail-seed", "source_mailbox_user_id": "mailbox-a",
                   "source_timestamp": "2026-09-12 09:00:00",
                   "subject": "Pickup", "body": "Pickup plan."}
    db.apply_memory_decisions(
        owner, {"owner_id": owner, "facts": [], "manifest": {}}, [{
            "kind": "context", "action": "create", "context_id": "ctx-gathered",
            "decision_key": "seed-gathered", "revision": 0,
            "fields": {"context_type": "pickup", "title": "Pickup plan",
                       "description": "Pickup plan."},
            "source_email_id": seed_source["gmail_id"],
            "source_mailbox_user_id": seed_source["source_mailbox_user_id"],
            "source_timestamp": seed_source["source_timestamp"],
            "evidence_quote": seed_source["body"],
            "field_quotes": {"title": seed_source["body"],
                             "description": seed_source["body"]},
        }], [seed_source], "seed-gathered-build", acceptance_time="2026-09-12 12:00:00")
    snapshot = db.get_briefing_memory_snapshot(owner, "2026-09-15")
    ref = snapshot["facts"][0]["memory_ref"]
    user = {"id": owner, "email": "display-gathered@example.com",
            "display_name": "Pat"}
    emails = [{"gmail_id": "mail-1", "source_mailbox_user_id": "mailbox-a",
               "source_timestamp": "2026-09-13 09:00:00", "subject": "One",
               "body": "First note."},
              {"gmail_id": "mail-2", "source_mailbox_user_id": "mailbox-a",
               "source_timestamp": "2026-09-14 09:00:00", "subject": "Two",
               "body": "Second note."}]

    class Client:
        def __init__(self):
            self.calls = 0

            outer = self
            class Messages:
                def create(self, **kwargs):
                    del kwargs
                    outer.calls += 1
                    request = {"section": "Today", "memory_ref": ref,
                               "revision": 0, "title": "Pickup plan",
                               "fields": {"description": "Pickup plan."}}
                    if outer.calls == 1:
                        request["owner_id"] = "provider-payload-must-not-survive"
                    payload = {"summary": "Pickup is covered.", "events": [],
                               "action_items": [], "context_display_requests": [request],
                               "ignored_email_nums": [1],
                               "memory_decisions": {
                                   "reviewed_refs": [ref], "mutations": []}}
                    return types.SimpleNamespace(content=[types.SimpleNamespace(
                        type="text", text=json.dumps(payload))], usage=None)
            self.messages = Messages()

    client = Client()

    def writer(stage_snapshot, current_sources):
        return od._brief_gathered(
            user, [{"name": "Sam"}], current_sources, "2026-09-15", client,
            "test-model", owner, caller="test.display.gathered", one_brain=True,
            chunk_size=1, memory_snapshot=stage_snapshot)

    checkpoints = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    user_row = db.get_user(owner)
    claim = checkpoints.claim(user_row["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
                             "display-gathered-worker", input_manifest={"source": "mail-1"},
                             pipeline_version="briefing-pipeline-v1")
    assert claim.acquired
    result = run_memory_stage(
        db, CheckpointContext(checkpoints, claim.build_id, claim.lease_token), owner,
        "2026-09-15", emails, {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert client.calls == 2
    assert result["memory"]["display"]["errors"][0]["reason"] == \
        "forbidden_metadata"
    assert len(result["parsed"]["_memory_context_rows"]) == 1
    marker = result["parsed"]["_memory_context_binding"]
    assert marker["schema_version"] == 1
    assert marker["owner_id"] == owner
    assert marker["snapshot_digest"]
    assert marker["binding_digest"]
    assert marker["rows"] == [{"row_index": 0, "section": "Today",
                               "item_id": "ctx-gathered", "memory_ref": ref,
                               "expected_revision": 0}]
    assert marker["error_count"] == 1
    assert marker["incomplete"] is True
    artifact = render_oneshot_artifact(
        db, owner, result["parsed"], base_url="https://dailynest.io",
        strict_shadow=True)
    assert "Pickup plan" in artifact["html"]
    assert "Pickup plan" in artifact["text"]


def test_cross_build_admission_reuse_binds_current_scope_alias(tmp_path):
    db = Database(str(tmp_path / "display-cross-build.db"))
    owner = db.create_user("display-cross@example.com", "display-cross-google")
    source = {"gmail_id": "pickup-mail", "source_mailbox_user_id": "mailbox-a",
              "source_timestamp": "2026-09-13 09:00:00", "subject": "Pickup",
              "body": "Pickup policy: Aunt Maya may pick up Jack."}
    def build(slot):
        user = db.get_user(owner)
        checkpoints = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
        claim = checkpoints.claim(user["household_id"], slot, "daily", 1, "worker",
                                  input_manifest={"source": "pickup-mail"},
                                  pipeline_version="briefing-pipeline-v1")
        assert claim.acquired
        return CheckpointContext(checkpoints, claim.build_id, claim.lease_token)
    def proposal(scope="scope-a"):
        return {"_memory_response_scope": scope, "response_ref": "pickup",
                "reason": "Remember pickup.",
                "fields": {"context_type": "pickup", "instructions": source["body"]},
                "source_email_id": source["gmail_id"],
                "source_mailbox_user_id": source["source_mailbox_user_id"],
                "source_timestamp": source["source_timestamp"],
                "evidence_quote": source["body"],
                "field_quotes": {"instructions": source["body"]}}
    first_context = build("2026-09-15T07:00:00-04:00")

    def first_writer(snapshot, sources):
        return {"summary": "Pickup", "events": [], "action_items": [],
                "_memory_context_display_requests": [{
                    "section": "Today", "response_ref": "pickup",
                    "response_scope": "scope-a", "title": "Pickup plan",
                    "fields": {"description": source["body"]},
                }], "_memory_new_context_proposals": [proposal()]}

    first = run_memory_stage(
        db, first_context, owner, "2026-09-15", [source], {"provider": "test"},
        first_writer, acceptance_time="2026-09-15 12:00:00")
    assert first["memory"]["display"]["rows"]
    context_id = first["memory"]["display"]["rows"][0]["item_id"]

    second_context = build("2026-09-16T07:00:00-04:00")

    def second_writer(snapshot, sources):
        return {"summary": "Pickup", "events": [], "action_items": [],
                "_memory_context_display_requests": [{
                    "section": "Tomorrow", "response_ref": "pickup",
                    "response_scope": "scope-new-build", "title": "Pickup plan",
                    "fields": {"description": source["body"]},
                }], "_memory_new_context_proposals": [proposal("scope-new-build")]}

    second = run_memory_stage(
        db, second_context, owner, "2026-09-16", [source], {"provider": "test"},
        second_writer, acceptance_time="2026-09-16 12:00:00")
    assert second["memory"]["display"]["rows"], second["memory"]["display"]
    assert any("item_id" in row for row in second["memory"]["display"]["rows"]), \
        second["memory"]["display"]["errors"]
    assert next(row for row in second["memory"]["display"]["rows"]
                if "item_id" in row)["item_id"] == context_id
    assert second["memory"]["display"]["rows"][0]["section"] == "Tomorrow"


def test_actual_gathered_provider_double_admits_and_displays_new_context(tmp_path):
    """The new-context path must work through the real gathered transport."""
    import oneshot_digest as od

    db = Database(str(tmp_path / "display-gathered-admission.db"))
    owner = db.create_user("display-admission@example.com", "display-admission-google")
    sources = [
        {"gmail_id": "mail-admit-1", "source_mailbox_user_id": "mailbox-a",
         "source_timestamp": "2026-09-13 09:00:00", "subject": "Pickup",
         "body": "Aunt Maya picks up Jack at dismissal."},
        {"gmail_id": "mail-admit-2", "source_mailbox_user_id": "mailbox-a",
         "source_timestamp": "2026-09-14 09:00:00", "subject": "Reminder",
         "body": "Please keep the pickup note on file."},
    ]
    user = {"id": owner, "email": "display-admission@example.com",
            "display_name": "Pat"}
    proposal = {
        "response_ref": "pickup-local",
        "reason": "Remember pickup.",
        "fields": {"context_type": "pickup", "instructions": sources[0]["body"]},
        "source_email_id": sources[0]["gmail_id"],
        "source_mailbox_user_id": sources[0]["source_mailbox_user_id"],
        "source_timestamp": sources[0]["source_timestamp"],
        "evidence_quote": sources[0]["body"],
        "field_quotes": {"instructions": sources[0]["body"]},
    }

    class Client:
        def __init__(self):
            self.calls = 0

            outer = self
            class Messages:
                def create(self, **kwargs):
                    del kwargs
                    outer.calls += 1
                    payload = {
                        "summary": "Pickup is covered.", "events": [],
                        "action_items": [],
                        "ignored_email_nums": [1],
                        "memory_decisions": {"reviewed_refs": [], "mutations": []},
                    }
                    if outer.calls == 1:
                        payload["new_context_proposals"] = [proposal]
                        payload["context_display_requests"] = [{
                            "section": "Today", "response_ref": "pickup-local",
                            "title": "Pickup plan",
                            "fields": {"description": sources[0]["body"]},
                        }]
                    return types.SimpleNamespace(content=[types.SimpleNamespace(
                        type="text", text=json.dumps(payload))], usage=None)
            self.messages = Messages()

    client = Client()

    def writer(stage_snapshot, current_sources):
        return od._brief_gathered(
            user, [{"name": "Sam"}], current_sources, "2026-09-15", client,
            "test-model", owner, caller="test.display.admission", one_brain=True,
            chunk_size=1, memory_snapshot=stage_snapshot)

    checkpoints = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = checkpoints.claim(
        db.get_user(owner)["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
        "display-admission-worker", input_manifest={"source": "mail-admit-1"},
        pipeline_version="briefing-pipeline-v1")
    assert claim.acquired
    context = CheckpointContext(checkpoints, claim.build_id, claim.lease_token)
    empty_snapshot = db.get_briefing_memory_snapshot(owner, "2026-09-15")
    assert empty_snapshot["facts"] == []
    result = run_memory_stage(
        db, context, owner, "2026-09-15", sources, {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")

    assert client.calls == 2
    assert result["memory"]["incomplete"] is False, result["memory"]
    rows = result["memory"]["display"]["rows"]
    assert len(rows) == 1
    assert rows[0]["section"] == "Today"
    assert rows[0]["title"] == "Pickup plan"
    assert rows[0]["memory_ref"]
    assert rows[0]["revision"] == 0
    assert result["memory"]["display"]["errors"] == []
    artifact = render_oneshot_artifact(
        db, owner, result["parsed"], base_url="https://dailynest.io",
        strict_shadow=True)
    assert "Pickup plan" in artifact["html"]
    assert "Pickup plan" in artifact["text"]


def test_display_binds_after_composition_crash_and_resume(tmp_path, monkeypatch):
    """A frozen display request appears only after every chain step resumes."""
    db, owner, context = _composition_stage_for_display(tmp_path)
    sources = _composition_sources_for_display()
    import briefing_memory_restart as restart

    ref = db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["memory_ref"]

    def writer(snapshot, frozen_sources):
        payload = _composition_writer_for_display(snapshot, frozen_sources)
        payload["_memory_context_display_requests"] = [{
            "section": "Today", "memory_ref": ref, "revision": 0,
            "title": "Pickup plan", "fields": {
                "description": "Pickup plan is covered.",
            },
        }]
        return payload

    original_apply = restart._apply_composition_step

    def crash_after_first(store, stage_context, stage_owner, chain, step_index,
                          current_sources):
        if step_index == 1:
            raise RuntimeError("display crash after first composition step")
        return original_apply(store, stage_context, stage_owner, chain, step_index,
                              current_sources)

    monkeypatch.setattr(restart, "_apply_composition_step", crash_after_first)
    with pytest.raises(RuntimeError, match="display crash after first"):
        run_memory_stage(
            db, context, owner, "2026-09-15", sources, {"provider": "test"},
            writer, acceptance_time="2026-09-15 12:00:00")
    assert db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["revision"] == 1
    with db._connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id=?",
            (context.build_id,)).fetchone()[0] == 1

    monkeypatch.setattr(restart, "_apply_composition_step", original_apply)
    resumed = CheckpointContext(
        Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600),
        context.build_id, context.lease_token)
    result = run_memory_stage(
        db, resumed, owner, "2026-09-15", sources, {"provider": "test"},
        lambda *_: pytest.fail("writer must not run during display resume"),
        acceptance_time="2026-09-15 13:00:00")

    rows = result["memory"]["display"]["rows"]
    assert len(rows) == 1
    assert rows[0]["memory_ref"] == ref
    assert rows[0]["revision"] == 3
    assert result["memory"]["display"]["errors"] == []
    assert result["memory"]["incomplete"] is False


def test_hide_written_after_response_freeze_blocks_display_binding(tmp_path, monkeypatch):
    """Parent Hide wins if it lands after the response is frozen."""
    db, owner, context = _composition_stage_for_display(tmp_path)
    source = _composition_sources_for_display()[0]
    ref = db.get_briefing_memory_snapshot(owner, "2026-09-15")["facts"][0]["memory_ref"]
    original_freeze = CheckpointContext.freeze_many
    hidden = []

    def freeze_then_hide(checkpoint_context, entries):
        result = original_freeze(checkpoint_context, entries)
        if entries and entries[0][0] == "memory-stage-response-v1" and not hidden:
            hidden.append(True)
            assert db.hide_briefing_context(
                owner, "ctx-pickup", decision_id="hide-after-freeze",
                applied_at="2026-09-15 12:01:00")["applied"]
        return result

    monkeypatch.setattr(CheckpointContext, "freeze_many", freeze_then_hide)

    def writer(_snapshot, _sources):
        return {
            "summary": "Pickup is covered.", "events": [], "action_items": [],
            "_memory_context_display_requests": [{
                "section": "Today", "memory_ref": ref, "revision": 0,
                "title": "Pickup plan", "fields": {"description": source["body"]},
            }],
            "_memory_decisions": {"reviewed_refs": [ref], "mutations": []},
        }

    result = run_memory_stage(
        db, context, owner, "2026-09-15", [source], {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert hidden == [True]
    assert result["memory"]["display"]["rows"] == []
    assert result["memory"]["display"]["errors"][0]["reason"] == \
        "inactive_parent_state"
    assert result["memory"]["incomplete"] is True
