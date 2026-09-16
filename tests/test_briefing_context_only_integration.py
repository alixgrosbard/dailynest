"""Private 4G3C integration tests for bound context-only normal letters."""

import copy
import json
import types

import pytest

from briefing_checkpoints import CheckpointContext, Checkpoints
from briefing_memory_restart import run_memory_stage
from database import Database
import oneshot_digest as od


DAY = "2026-09-15"
DAY2 = "2026-09-16"


def _source(gmail_id="pickup-mail", body="Pickup plan: Aunt Maya picks up Jack"):
    return {
        "gmail_id": gmail_id,
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-14 09:00:00",
        "subject": "Pickup policy",
        "body": body,
    }


def _seed_context(db, owner, source):
    result = db.apply_memory_decisions(
        owner,
        {"owner_id": owner, "facts": [], "manifest": {}},
        [{
            "kind": "context", "action": "create", "context_id": "ctx-pickup",
            "decision_key": "seed-pickup", "revision": 0,
            "fields": {"context_type": "pickup", "title": "Pickup plan",
                       "description": source["body"]},
            "source_email_id": source["gmail_id"],
            "source_mailbox_user_id": source["source_mailbox_user_id"],
            "source_timestamp": source["source_timestamp"],
            "evidence_quote": source["body"],
            "field_quotes": {"title": source["body"],
                             "description": source["body"]},
        }], [source], "seed-pickup", acceptance_time="2026-09-14 12:00:00")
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


def _gathered_bound_result(db, owner, source, *, day=DAY, emails=None):
    snapshot = db.get_briefing_memory_snapshot(owner, day)
    memory_ref = snapshot["facts"][0]["memory_ref"]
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
                    payload = {
                        "summary": "",
                        "events": [],
                        "action_items": [],
                        "context_display_requests": [{
                            "section": "Today", "memory_ref": memory_ref,
                            "revision": 0, "title": "Pickup plan",
                            "fields": {"description": source["body"]},
                        }],
                    }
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
    monkeypatch.setattr(
        db, "apply_memory_decisions",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("normal route attempted a database write")))
    result = od.run_oneshot_digest(
        db, owner, parsed=bound, persist=False, strict_shadow=True,
        as_of=DAY, school_retry_may1_emails=[])
    assert "error" not in result
    assert result["_memory_context_rows"][0]["item_id"] == "ctx-pickup"
    assert rescue_calls == []
    artifact = od.render_oneshot_artifact(
        db, owner, result, strict_shadow=True,
        now=od.datetime(2026, 9, 15, 10, 0, 0))
    assert "Pickup plan" in artifact["html"]
    assert "Pickup plan" in artifact["text"]
    assert artifact["accounting"]["context_visible_count"] == 1
    assert artifact["accounting"]["text_visible_row_count"] == 1
    assert db.get_briefing_memory_snapshot(owner, DAY) == before

    # A later no-new-mail build rebinds through the real coordinator.
    day2_bound = _gathered_bound_result(
        db, owner, source, day=DAY2, emails=[])["parsed"]
    day2 = od.run_oneshot_digest(
        db, owner, parsed=day2_bound, persist=False, strict_shadow=True,
        as_of=DAY2, school_retry_may1_emails=[])
    assert "error" not in day2
    assert day2["_memory_context_rows"][0]["memory_ref"] == \
        bound["_memory_context_rows"][0]["memory_ref"]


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
