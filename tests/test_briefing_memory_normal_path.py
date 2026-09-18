import briefing_memory_live as memory_live
import inspect
import pytest
import oneshot_digest
from briefing_checkpoints import CheckpointContext, Checkpoints
from briefing_memory_restart import run_memory_stage
from database import Database


FOUNDER = "alixgrosbard@gmail.com"
OTHER = "other@example.com"


def test_normal_path_is_default_off(monkeypatch):
    monkeypatch.delenv(memory_live.ENABLED_ENV, raising=False)
    monkeypatch.delenv(memory_live.ACCOUNTS_ENV, raising=False)
    assert memory_live.normal_path_enabled_for(FOUNDER) is False


def test_normal_path_global_flag_is_narrowed_to_founder(monkeypatch):
    monkeypatch.setenv(memory_live.ENABLED_ENV, "1")
    monkeypatch.delenv(memory_live.ACCOUNTS_ENV, raising=False)
    assert memory_live.normal_path_enabled_for(FOUNDER) is True
    assert memory_live.normal_path_enabled_for(OTHER) is False


def test_normal_path_account_override_can_only_narrow_allowlist(monkeypatch):
    monkeypatch.setenv(memory_live.ENABLED_ENV, "1")
    monkeypatch.setenv(memory_live.ACCOUNTS_ENV, f"{FOUNDER},{OTHER}")
    assert memory_live.normal_path_enabled_for(FOUNDER) is True
    assert memory_live.normal_path_enabled_for(OTHER) is False


def test_oneshot_runner_exposes_opt_in_memory_stage_seam():
    assert "memory_normal_path" in inspect.signature(
        oneshot_digest.run_oneshot_digest).parameters


def test_memory_normal_path_switch_is_registered_in_flag_registry(monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "test-admin-key-only")
    from web_server import _KNOWN_FLAGS
    names = {name for name, _kind, _chain in _KNOWN_FLAGS}
    assert memory_live.ENABLED_ENV in names
    assert memory_live.ACCOUNTS_ENV in names


def test_context_only_stage_rejects_typed_event_mutation_before_receipt(tmp_path):
    db = Database(str(tmp_path / "normal-path.db"))
    user_id = db.create_user("parent@example.com", "google-parent")
    db.add_pending_event(
        "practice", "Practice", "2026-09-24 18:00:00",
        user_id=user_id, source_email_id="old-mail",
    )
    source = {
        "gmail_id": "new-mail",
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-15 09:00:00",
        "body": "Practice moved to 6:30 PM",
    }
    with db._connection() as conn:
        conn.execute(
            "UPDATE pending_events SET source_mailbox_user_id=? WHERE event_id=?",
            ("mailbox-a", "practice"),
        )
    assert db.register_briefing_item_source(user_id, "event", "practice", {
        "gmail_id": "old-mail", "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-10 09:00:00",
        "body": "Practice is September 24",
    })
    user = db.get_user(user_id)
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = store.claim(
        user["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
        "normal-path-test", input_manifest={"source": "new-mail"},
        pipeline_version="briefing-pipeline-v1",
    )
    context = CheckpointContext(store, claim.build_id, claim.lease_token)

    def writer(snapshot, frozen_sources):
        event = next(fact for fact in snapshot["facts"] if fact["kind"] == "event")
        return {
            "summary": "Practice moved.", "events": [], "action_items": [],
            "_memory_decisions": {"mutations": [{
                "memory_ref": event["memory_ref"], "item_id": "practice",
                "kind": "event", "revision": event["revision"],
                "action": "update", "values": {"start_time": "2026-09-24 18:30:00"},
                "source_email_id": frozen_sources[0]["gmail_id"],
                "source_mailbox_user_id": frozen_sources[0]["source_mailbox_user_id"],
                "source_timestamp": frozen_sources[0]["source_timestamp"],
                "evidence_quote": frozen_sources[0]["body"],
                "field_quotes": {"start_time": frozen_sources[0]["body"]},
            }]},
        }

    try:
        run_memory_stage(
            db, context, user_id, "2026-09-15", [source], {"provider": "test"},
            writer, acceptance_time="2026-09-15 12:00:00", context_only=True,
        )
    except ValueError as exc:
        assert "unsupported typed event/action" in str(exc)
    else:
        raise AssertionError("context-only stage accepted event mutation")


def test_context_only_stage_fails_closed_on_malformed_mutation(tmp_path):
    db = Database(str(tmp_path / "malformed-normal-path.db"))
    user_id = db.create_user("parent@example.com", "google-parent")
    user = db.get_user(user_id)
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = store.claim(
        user["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
        "malformed-normal-path-test", input_manifest={"source": "none"},
        pipeline_version="briefing-pipeline-v1",
    )
    context = CheckpointContext(store, claim.build_id, claim.lease_token)

    def writer(_snapshot, _sources):
        return {"summary": "", "events": [], "action_items": [],
                "_memory_decisions": {"mutations": ["bad"]}}

    with pytest.raises(ValueError, match="unsupported typed event/action"):
        run_memory_stage(
            db, context, user_id, "2026-09-15", [], {"provider": "test"},
            writer, acceptance_time="2026-09-15 12:00:00", context_only=True,
        )


def test_enabled_normal_path_runs_stage_writer_once_and_persists_once(
        tmp_path, monkeypatch):
    monkeypatch.setenv("ONESHOT_ONE_BRAIN_TWO_LAYER", "1")
    db = Database(str(tmp_path / "normal-route.db"))
    user_id = db.create_user("parent@example.com", "google-parent")
    user = db.get_user(user_id)
    source = {
        "gmail_id": "mail-1", "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-15 09:00:00", "body": "School update",
    }
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = store.claim(
        user["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
        "normal-route-test", input_manifest={"source": "mail-1"},
        pipeline_version="briefing-pipeline-v1",
    )
    context = CheckpointContext(store, claim.build_id, claim.lease_token)
    stage_calls = []
    writer_calls = []
    persistence_calls = []

    def fake_gathered(*args, **kwargs):
        del args
        writer_calls.append(kwargs.get("memory_snapshot"))
        return {"summary": "A retained note.", "events": [], "action_items": [],
                "schedule_changes": [], "items_to_bring": [], "coming_up": [],
                }

    def fake_stage(db_arg, context_arg, owner, day, sources, settings, write_fn,
                   *, acceptance_time, context_only):
        del db_arg, context_arg, settings, acceptance_time
        assert owner == user_id
        assert sources == [source]
        assert context_only is True
        stage_calls.append(True)
        parsed = write_fn({"schema_version": 1, "owner_id": owner,
                           "as_of": day, "facts": [],
                           "manifest": {"input_digest": "empty"}}, sources)
        return {"parsed": parsed, "memory": {"incomplete": False}}

    monkeypatch.setattr(oneshot_digest, "_brief_gathered", fake_gathered)
    monkeypatch.setattr("briefing_memory_restart.run_memory_stage", fake_stage)
    monkeypatch.setattr(
        oneshot_digest, "ensure_one_brain_letter_has_row",
        lambda _db, _uid, _email, parsed, emails, *_args, **_kwargs:
        (parsed, emails),
    )
    for name in (
            "recover_published_school_days", "attach_source_from_store",
            "attach_source_from_emails", "_gate_source_links",
            "validate_source_series_metadata", "finalize_one_brain_letter"):
        monkeypatch.setattr(oneshot_digest, name, lambda parsed, *args, **kwargs: parsed)
    monkeypatch.setattr(
        oneshot_digest, "apply_writer_state_updates",
        lambda _db, _uid, parsed, _sources, apply_updates=True: parsed,
    )
    monkeypatch.setattr(
        oneshot_digest, "persist_one_brain_letter",
        lambda _db, _uid, parsed, _base_url: (
            persistence_calls.append(True) or parsed),
    )
    result = oneshot_digest.run_oneshot_digest(
        db, user_id, emails=[source], persist=True, as_of="2026-09-15",
        check=False, checkpoint_context=context, memory_normal_path=True,
    )
    assert not result.get("error")
    assert len(stage_calls) == 1
    assert len(writer_calls) == 1
    assert len(persistence_calls) == 1
