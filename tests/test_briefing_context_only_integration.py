"""Private 4G3C integration tests for bound context-only normal letters."""

import copy
import json
import socket
import sqlite3
import types
import urllib.request
from contextlib import contextmanager

import pytest

from briefing_checkpoints import CheckpointContext, Checkpoints
from briefing_memory_restart import run_memory_stage
from database import Database
import oneshot_digest as od
from tests.test_briefing_context_normal_render import _ReadOnlyConnection


DAY = "2026-09-15"
DAY2 = "2026-09-16"


def _source(gmail_id="pickup-mail", body="Pickup plan: Aunt Maya picks up Jack",
            timestamp="2026-09-14 09:00:00"):
    return {
        "gmail_id": gmail_id,
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": timestamp,
        "subject": "Pickup policy",
        "body": body,
    }


def _seed_context(db, owner, source, *, context_id="ctx-pickup",
                  decision_key="seed-pickup"):
    result = db.apply_memory_decisions(
        owner,
        {"owner_id": owner, "facts": [], "manifest": {}},
        [{
            "kind": "context", "action": "create", "context_id": context_id,
            "decision_key": decision_key, "revision": 0,
            "fields": {"context_type": "pickup", "title": "Pickup plan",
                       "description": source["body"]},
            "source_email_id": source["gmail_id"],
            "source_mailbox_user_id": source["source_mailbox_user_id"],
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"],
            "field_quotes": {"title": source["body"],
                             "description": source["body"]},
        }], [source], decision_key, acceptance_time="2026-09-14 12:00:00")
    assert result["applied"]


def _checkpoint(db, owner, slot):
    user = db.get_user(owner)
    checkpoints = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = checkpoints.claim(
        user["household_id"], slot, "daily", 1, "context-only-test",
        input_manifest={"source": "pickup-mail"},
        pipeline_version="briefing-pipeline-v1")
    assert claim.acquired
    return CheckpointContext(checkpoints, claim.build_id, claim.lease_token)


def _empty_parsed():
    return {"summary": "", "events": [], "action_items": [],
            "schedule_changes": [], "items_to_bring": [], "coming_up": [],
            "_one_brain_two_layer": True}


def _gathered_bound_result(db, owner, source, *, day=DAY, emails=None,
                           new_admission=False):
    snapshot = db.get_briefing_memory_snapshot(owner, day)
    memory_ref = (snapshot["facts"][0]["memory_ref"]
                  if snapshot.get("facts") else None)
    user = db.get_user(owner)
    emails = [source] if emails is None else list(emails)

    class Client:
        def __init__(self):
            self.calls = 0

            outer = self

            class Messages:
                def create(self, **kwargs):
                    del kwargs
                    outer.calls += 1
                    request = {
                        "section": "Today", "title": "Pickup plan",
                        "fields": {"description": source["body"]},
                    }
                    if new_admission:
                        request.update({"response_ref": "pickup-local"})
                    else:
                        request.update({"memory_ref": memory_ref,
                                        "revision": 0})
                    payload = {
                        "summary": "",
                        "events": [],
                        "action_items": [],
                        "context_display_requests": [request],
                    }
                    if new_admission:
                        payload["new_context_proposals"] = [{
                            "response_ref": "pickup-local",
                            "reason": "Remember this pickup policy.",
                            "fields": {"context_type": "pickup",
                                       "title": "Pickup plan",
                                       "description": source["body"]},
                            "source_email_id": source["gmail_id"],
                            "source_mailbox_user_id": source["source_mailbox_user_id"],
                            "source_timestamp": source["source_timestamp"],
                            "evidence_quote": source["body"],
                            "field_quotes": {"title": source["body"],
                                             "description": source["body"]},
                        }]
                    return types.SimpleNamespace(
                        content=[types.SimpleNamespace(
                            type="text", text=json.dumps(payload))],
                        usage=None)

            self.messages = Messages()

    client = Client()

    def writer(stage_snapshot, current_sources):
        return od._brief_gathered(
            user, [], current_sources, day, client, "test-model", owner,
            caller="test.context-only.gathered", one_brain=True,
            chunk_size=1, require_all=True, memory_snapshot=stage_snapshot)

    result = run_memory_stage(
        db, _checkpoint(db, owner, f"{day}T07:00:00-04:00"), owner, day,
        emails, {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["display"]["errors"] == []
    assert result["memory"]["display"]["rows"]
    assert client.calls >= 1
    result["_test_provider_calls"] = client.calls
    return result


def test_gathered_sqlite_binding_reaches_context_only_normal_route_and_next_day(
        tmp_path, monkeypatch):
    monkeypatch.setenv("ONESHOT_ONE_BRAIN_TWO_LAYER", "1")
    db = Database(str(tmp_path / "context-only.db"))
    owner = db.create_user("context-only@example.com", "context-only-google")
    source = _source()
    _seed_context(db, owner, source)
    bound = _gathered_bound_result(db, owner, source)["parsed"]
    before = copy.deepcopy(db.get_briefing_memory_snapshot(owner, DAY))
    rescue_calls = []

    def no_rescue(*args, **kwargs):
        rescue_calls.append(True)
        raise AssertionError("valid bound context reached empty-letter rescue")

    monkeypatch.setattr(od, "rescue_empty_letter", no_rescue)
    monkeypatch.setattr(
        od, "_oneshot_client",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("normal parsed route made a provider call")))
    original_apply = db.apply_memory_decisions
    monkeypatch.setattr(
        db, "apply_memory_decisions",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("normal route attempted a database write")))
    sqlite_attempts = []
    original_connection = db._connection

    @contextmanager
    def read_only_connection():
        with original_connection() as connection:
            connection.row_factory = sqlite3.Row
            yield _ReadOnlyConnection(connection, sqlite_attempts)

    monkeypatch.setattr(db, "_connection", read_only_connection)
    transport_attempts = []

    def deny_transport(name):
        def blocked(*args, **kwargs):
            del args, kwargs
            transport_attempts.append(name)
            raise AssertionError(f"normal route attempted transport: {name}")
        return blocked

    monkeypatch.setattr(socket, "create_connection",
                        deny_transport("socket.create_connection"))
    monkeypatch.setattr(socket.socket, "connect",
                        deny_transport("socket.socket.connect"))
    monkeypatch.setattr(socket.socket, "connect_ex",
                        deny_transport("socket.socket.connect_ex"))
    monkeypatch.setattr(socket.socket, "sendto",
                        deny_transport("socket.socket.sendto"))
    monkeypatch.setattr(socket.socket, "send",
                        deny_transport("socket.socket.send"))
    monkeypatch.setattr(socket.socket, "sendall",
                        deny_transport("socket.socket.sendall"))
    monkeypatch.setattr(urllib.request, "urlopen",
                        deny_transport("urllib.request.urlopen"))
    try:
        import requests
    except ImportError:
        requests = None
    if requests is not None:
        monkeypatch.setattr(
            requests.sessions.Session, "request",
            deny_transport("requests.sessions.Session.request"))
    result = od.run_oneshot_digest(
        db, owner, parsed=bound, persist=False, strict_shadow=True,
        as_of=DAY, school_retry_may1_emails=[])
    assert "error" not in result
    assert result["_memory_context_rows"][0]["item_id"] == "ctx-pickup"
    assert rescue_calls == []
    artifact = od.render_oneshot_artifact(
        db, owner, result, strict_shadow=True,
        now=od.datetime(2026, 9, 15, 10, 0, 0))
    assert "Pickup plan: Aunt Maya picks up Jack" in artifact["html"]
    assert "Pickup plan: Aunt Maya picks up Jack" in artifact["text"]
    assert artifact["accounting"]["context_visible_count"] == 1
    assert artifact["accounting"]["text_visible_row_count"] == 1
    assert sqlite_attempts == []
    assert transport_attempts == []
    assert db.get_briefing_memory_snapshot(owner, DAY) == before

    # A later no-new-mail build rebinds through the real coordinator.
    monkeypatch.setattr(db, "_connection", original_connection)
    monkeypatch.setattr(db, "apply_memory_decisions", original_apply)
    day2_result = _gathered_bound_result(
        db, owner, source, day=DAY2, emails=[])
    day2_bound = day2_result["parsed"]
    assert day2_result["_test_provider_calls"] == 1
    day2 = od.run_oneshot_digest(
        db, owner, parsed=day2_bound, persist=False, strict_shadow=True,
        as_of=DAY2, school_retry_may1_emails=[])
    assert "error" not in day2
    assert day2["_memory_context_rows"][0]["item_id"] == \
        bound["_memory_context_rows"][0]["item_id"]
    assert day2["_memory_context_rows"][0]["memory_ref"] == \
        bound["_memory_context_rows"][0]["memory_ref"]
    day2_artifact = od.render_oneshot_artifact(
        db, owner, day2, strict_shadow=True,
        now=od.datetime(2026, 9, 16, 10, 0, 0))
    assert "Pickup plan: Aunt Maya picks up Jack" in day2_artifact["html"]
    assert "Pickup plan: Aunt Maya picks up Jack" in day2_artifact["text"]
    assert day2_artifact["accounting"]["context_visible_count"] == 1
    assert day2_artifact["accounting"]["text_visible_row_count"] == 1


def test_new_admission_binding_survives_current_snapshot_change_into_normal_route(
        tmp_path, monkeypatch):
    monkeypatch.setenv("ONESHOT_ONE_BRAIN_TWO_LAYER", "1")
    db = Database(str(tmp_path / "context-new-admission.db"))
    owner = db.create_user(
        "context-new-admission@example.com", "context-new-admission-google")
    source = _source()
    result = _gathered_bound_result(
        db, owner, source, new_admission=True)
    assert result["memory"]["display"]["errors"] == []
    assert result["memory"]["display"]["rows"]
    parsed = result["parsed"]
    assert parsed["_memory_context_binding"]["snapshot_digest"]
    assert db.get_briefing_memory_snapshot(owner, DAY)["facts"]
    monkeypatch.setattr(
        od, "rescue_empty_letter",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("new bound context reached empty-letter rescue")))
    monkeypatch.setattr(
        od, "_oneshot_client",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("new bound context made a provider call")))
    normal = od.run_oneshot_digest(
        db, owner, parsed=parsed, persist=False, strict_shadow=True,
        as_of=DAY, school_retry_may1_emails=[])
    assert "error" not in normal
    assert normal["_memory_context_rows"][0]["item_id"] == \
        result["memory"]["display"]["rows"][0]["item_id"]
    artifact = od.render_oneshot_artifact(db, owner, normal, strict_shadow=True)
    assert "Pickup plan: Aunt Maya picks up Jack" in artifact["html"]
    assert "Pickup plan: Aunt Maya picks up Jack" in artifact["text"]
    assert artifact["accounting"]["context_visible_count"] == 1


def test_successful_context_update_rebinds_new_revision_for_normal_route(
        tmp_path, monkeypatch):
    monkeypatch.setenv("ONESHOT_ONE_BRAIN_TWO_LAYER", "1")
    db = Database(str(tmp_path / "context-update-route.db"))
    owner = db.create_user(
        "context-update-route@example.com", "context-update-route-google")
    initial_source = _source()
    source = _source(
        gmail_id="pickup-update-mail",
        body="Updated pickup plan. Aunt Maya picks up Jack",
        timestamp="2026-09-15 09:00:00")
    _seed_context(db, owner, initial_source)
    fact = db.get_briefing_memory_snapshot(owner, DAY)["facts"][0]

    def writer(_snapshot, sources):
        return {"summary": "", "events": [], "action_items": [],
                "_memory_context_display_requests": [{
                    "section": "Today", "memory_ref": fact["memory_ref"],
                    "revision": fact["revision"], "title": "Pickup plan",
                    "fields": {"description": "Updated pickup plan."},
                }], "_memory_decisions": {
                    "reviewed_refs": [fact["memory_ref"]], "mutations": [{
                        "kind": "context", "action": "update",
                        "memory_ref": fact["memory_ref"],
                        "context_id": fact["item_id"], "revision": fact["revision"],
                        "decision_key": "update-pickup",
                        "reason": "Updated pickup wording.",
                        "fields": {"description": "Updated pickup plan."},
                        "source_email_id": sources[0]["gmail_id"],
                        "source_mailbox_user_id": sources[0]["source_mailbox_user_id"],
                        "source_timestamp": sources[0]["source_timestamp"],
                        "evidence_quote": sources[0]["body"],
                        "field_quotes": {"description": sources[0]["body"]},
                    }],
                }}

    result = run_memory_stage(
        db, _checkpoint(db, owner, "2026-09-15T07:00:00-04:00"), owner, DAY,
        [source], {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["applied"], json.dumps(result["memory"], sort_keys=True)
    parsed = result["parsed"]
    assert parsed["_memory_context_rows"][0]["revision"] == 1
    assert parsed["_memory_context_binding"]["rows"][0]["expected_revision"] == 1
    monkeypatch.setattr(
        od, "rescue_empty_letter",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("updated bound context reached empty-letter rescue")))
    normal = od.run_oneshot_digest(
        db, owner, parsed=parsed, persist=False, strict_shadow=True,
        as_of=DAY, school_retry_may1_emails=[])
    assert "error" not in normal
    assert normal["_memory_context_rows"][0]["revision"] == 1
    assert "Updated pickup plan." in json.dumps(normal)
    artifact = od.render_oneshot_artifact(db, owner, normal, strict_shadow=True)
    assert "Updated pickup plan." in artifact["html"]
    assert "Updated pickup plan." in artifact["text"]
    assert "Pickup plan: Aunt Maya picks up Jack" not in artifact["html"]
    assert "Pickup plan: Aunt Maya picks up Jack" not in artifact["text"]
    assert artifact["accounting"]["context_visible_count"] == 1


def test_one_of_two_bound_context_rows_hidden_does_not_trigger_empty_rescue(
        tmp_path, monkeypatch):
    monkeypatch.setenv("ONESHOT_ONE_BRAIN_TWO_LAYER", "1")
    db = Database(str(tmp_path / "context-two-row-hide.db"))
    owner = db.create_user(
        "context-two-row-hide@example.com", "context-two-row-hide-google")
    first = _source()
    second = _source(
        gmail_id="school-pickup-mail",
        body="School pickup plan: Uncle Leo picks up Jack")
    _seed_context(db, owner, first, context_id="ctx-home-pickup")
    _seed_context(db, owner, second, context_id="ctx-school-pickup",
                  decision_key="seed-school-pickup")
    snapshot = db.get_briefing_memory_snapshot(owner, DAY)
    facts = sorted(snapshot["facts"], key=lambda fact: fact["item_id"])

    def writer(_snapshot, _sources):
        return {
            "summary": "", "events": [], "action_items": [],
            "_memory_context_display_requests": [
                {"section": "Today", "memory_ref": fact["memory_ref"],
                 "revision": fact["revision"],
                 "title": fact["fields"]["title"],
                 "fields": {"description": fact["fields"]["description"]}}
                for fact in facts
            ],
            "_memory_decisions": {
                "reviewed_refs": [fact["memory_ref"] for fact in facts],
                "mutations": [],
            },
        }

    bound_result = run_memory_stage(
        db, _checkpoint(db, owner, "2026-09-15T07:00:00-04:00"), owner, DAY,
        [first, second], {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    bound = bound_result["parsed"]
    assert len(bound["_memory_context_rows"]) == 2
    hidden_id = facts[0]["item_id"]
    visible_id = facts[1]["item_id"]
    hidden = db.hide_briefing_context(
        owner, hidden_id, decision_id="hide-one-bound-row",
        applied_at="2026-09-15 13:00:00")
    assert hidden["applied"]

    rescue_calls = []

    def rescue(*args, **kwargs):
        rescue_calls.append(True)
        current = args[1]
        current["_empty_rescue"] = "nothing_found"
        current["_empty_proven"] = True
        return current, list(args[3] or [])

    monkeypatch.setattr(od, "rescue_empty_letter", rescue)
    monkeypatch.setattr(
        od, "_oneshot_client",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("bound rows made a provider call")))
    normal = od.run_oneshot_digest(
        db, owner, parsed=bound, persist=False, strict_shadow=True,
        as_of=DAY, school_retry_may1_emails=[])
    assert rescue_calls == []
    artifact = od.render_oneshot_artifact(db, owner, normal, strict_shadow=True)
    assert "School pickup plan: Uncle Leo picks up Jack" in artifact["html"]
    assert "School pickup plan: Uncle Leo picks up Jack" in artifact["text"]
    assert "Pickup plan: Aunt Maya picks up Jack" not in artifact["html"]
    assert "Pickup plan: Aunt Maya picks up Jack" not in artifact["text"]
    assert artifact["accounting"]["context_visible_count"] == 1
    assert artifact["accounting"]["text_visible_row_count"] == 1
    assert normal["_memory_context_rows"]

    hidden_again = db.hide_briefing_context(
        owner, visible_id, decision_id="hide-both-bound-rows",
        applied_at="2026-09-15 14:00:00")
    assert hidden_again["applied"]
    rescue_result = od.run_oneshot_digest(
        db, owner, parsed=bound, persist=False, strict_shadow=True,
        as_of=DAY, school_retry_may1_emails=[])
    assert rescue_calls == [True]
    assert rescue_result.get("_memory_context_rows")


@pytest.mark.parametrize("change", ["hide", "revision"])
def test_parent_hide_or_revision_change_after_binding_requires_rescue(
        tmp_path, monkeypatch, change):
    monkeypatch.setenv("ONESHOT_ONE_BRAIN_TWO_LAYER", "1")
    db = Database(str(tmp_path / f"context-{change}.db"))
    owner = db.create_user(f"context-{change}@example.com", f"context-{change}-google")
    source = _source()
    _seed_context(db, owner, source)
    parsed = _gathered_bound_result(db, owner, source)["parsed"]
    fact = db.get_briefing_memory_snapshot(owner, DAY)["facts"][0]
    if change == "hide":
        changed = db.hide_briefing_context(
            owner, fact["item_id"], decision_id="hide-after-bind",
            applied_at="2026-09-15 12:00:00")
        assert changed["applied"], changed
    else:
        # This is an explicit setup mutation, not a normal-route write.  It
        # models a committed newer revision after the bound response froze.
        with db._connection() as conn:
            conn.execute(
                "UPDATE briefing_context_facts SET revision=revision+1 "
                "WHERE user_id=? AND context_id=?",
                (owner, fact["item_id"]))
        assert db.get_briefing_memory_snapshot(owner, DAY)["facts"][0]["revision"] > fact["revision"]

    rescue_calls = []

    def rescue(*args, **kwargs):
        rescue_calls.append(True)
        current = args[1]
        current["_empty_rescue"] = "nothing_found"
        current["_empty_proven"] = True
        return current, list(args[3] or [])

    monkeypatch.setattr(od, "rescue_empty_letter", rescue)
    result = od.run_oneshot_digest(
        db, owner, parsed=parsed, persist=False, strict_shadow=True,
        as_of=DAY, school_retry_may1_emails=[])
    assert rescue_calls == [True]
    assert result.get("_memory_context_binding") is not None
    assert result.get("_memory_context_rows")


@pytest.mark.parametrize("tamper", [
    lambda parsed: parsed["_memory_context_binding"]["rows"][0].update(
        {"expected_revision": 99}),
    lambda parsed: parsed["_memory_context_binding"].update(
        {"owner_id": "forged-owner"}),
    lambda parsed: parsed.update({"_memory_context_rows": [{
        "section": "Today", "item_id": "forged", "memory_ref": "forged",
        "revision": 0, "title": "Provider-only row",
        "fields": {"description": "Must not suppress rescue"},
    }]}),
    lambda parsed: parsed["_memory_context_rows"][0].update(
        {"title": {"untrusted": "nested"}}),
    lambda parsed: parsed["_memory_context_binding"].update(
        {"binding_digest": "0" * 64}),
    lambda parsed: parsed["_memory_context_rows"][0].update(
        {"title": "Tampered after binding"}),
    lambda parsed: parsed["_memory_context_binding"]["rows"][0].update(
        {"section": "Later"}),
])
def test_mismatched_or_forged_context_binding_cannot_suppress_existing_rescue(
        tmp_path, monkeypatch, tamper):
    monkeypatch.setenv("ONESHOT_ONE_BRAIN_TWO_LAYER", "1")
    db = Database(str(tmp_path / "context-invalid.db"))
    owner = db.create_user("context-invalid@example.com", "context-invalid-google")
    source = _source()
    _seed_context(db, owner, source)
    parsed = _gathered_bound_result(db, owner, source)["parsed"]
    tamper(parsed)
    rescue_calls = []

    def rescue(*args, **kwargs):
        rescue_calls.append(True)
        current = args[1]
        current["_empty_rescue"] = "nothing_found"
        current["_empty_proven"] = True
        return current, list(args[3] or [])

    monkeypatch.setattr(od, "rescue_empty_letter", rescue)
    result = od.run_oneshot_digest(
        db, owner, parsed=parsed, persist=False, strict_shadow=True,
        as_of=DAY, school_retry_may1_emails=[])
    assert rescue_calls == [True]
    assert result.get("_memory_context_binding") is not None
    assert result.get("_memory_context_rows")


def test_invalid_context_does_not_delete_an_ordinary_event_row(
        tmp_path, monkeypatch):
    monkeypatch.setenv("ONESHOT_ONE_BRAIN_TWO_LAYER", "1")
    db = Database(str(tmp_path / "context-mixed-invalid.db"))
    owner = db.create_user(
        "context-mixed-invalid@example.com", "context-mixed-invalid-google")
    source = _source()
    _seed_context(db, owner, source)
    parsed = _gathered_bound_result(db, owner, source)["parsed"]
    parsed["events"] = [{"title": "Real event", "date": DAY}]
    parsed["_memory_context_binding"]["owner_id"] = "forged-owner"
    rescue_calls = []

    def no_rescue(*args, **kwargs):
        rescue_calls.append(True)
        return args[1], list(args[3] or [])

    monkeypatch.setattr(od, "rescue_empty_letter", no_rescue)
    result = od.run_oneshot_digest(
        db, owner, parsed=parsed, persist=False, strict_shadow=True,
        as_of=DAY, school_retry_may1_emails=[])
    assert result["events"][0]["title"] == "Real event"
    assert rescue_calls == []
    assert result.get("_memory_context_rows")
