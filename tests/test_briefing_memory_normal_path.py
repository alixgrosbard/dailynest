import briefing_memory_live as memory_live
import inspect
import pytest
import oneshot_digest
import main
from tests.test_first_letter_may1 import live_path
from tests.test_briefing_memory_restart import _create_context, _source, _writer
from briefing_checkpoints import CheckpointContext, Checkpoints
from briefing_memory_restart import run_memory_stage
from database import Database
from briefing_memory_display import memory_context_binding_digest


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


def test_enabled_gate_evaluation_failure_fails_closed(monkeypatch):
    monkeypatch.setenv(memory_live.ENABLED_ENV, "1")
    monkeypatch.setattr(
        oneshot_digest, "one_brain_two_layer_enabled_for",
        lambda _email: (_ for _ in ()).throw(RuntimeError("gate boom")),
    )
    with pytest.raises(RuntimeError, match="memory normal path gate failed"):
        main._memory_normal_path_gate(FOUNDER)


def test_flag_off_keeps_legacy_live_call_graph(live_path, monkeypatch):
    monkeypatch.delenv(memory_live.ENABLED_ENV, raising=False)
    out = main._run_oneshot_live_digest(
        object(), {'id': 'u1', 'email': 'x@y.com'}, 'u1', 'x@y.com',
        'job1', ['x@y.com'], {'web_server': {}})
    assert out is not None
    brief = next(item[1] for item in live_path
                 if isinstance(item, tuple) and item[0] == 'brief')
    assert 'memory_normal_path' not in brief
    assert 'send' in live_path


def test_enabled_nonallowlisted_account_keeps_legacy_live_call_graph(
        live_path, monkeypatch):
    monkeypatch.setenv(memory_live.ENABLED_ENV, '1')
    monkeypatch.delenv(memory_live.ACCOUNTS_ENV, raising=False)
    out = main._run_oneshot_live_digest(
        object(), {'id': 'u1', 'email': 'x@y.com'}, 'u1', 'x@y.com',
        'job1', ['x@y.com'], {'web_server': {}})
    assert out is not None
    brief = next(item[1] for item in live_path
                 if isinstance(item, tuple) and item[0] == 'brief')
    assert 'memory_normal_path' not in brief
    assert 'send' in live_path


def test_retained_context_only_result_reaches_sender_without_operational_rows(
        live_path, monkeypatch):
    parsed = {
        'summary': 'Remembered pickup instructions.',
        'events': [], 'action_items': [], 'schedule_changes': [],
        'items_to_bring': [], 'coming_up': [], '_email_count': 0,
        '_memory_context_rows': [{'section': 'Today', 'item_id': 'ctx-1'}],
    }
    calls = []
    monkeypatch.setattr(main, '_memory_normal_path_gate', lambda _email: True)
    monkeypatch.setattr(
        oneshot_digest, 'run_oneshot_digest',
        lambda *args, **kwargs: calls.append(kwargs) or parsed,
    )
    out = main._run_oneshot_live_digest(
        object(), {'id': 'u1', 'email': 'alixgrosbard@gmail.com'}, 'u1',
        'alixgrosbard@gmail.com', 'job1', ['alixgrosbard@gmail.com'],
        {'web_server': {}})
    assert out is parsed
    assert calls and calls[0]['memory_normal_path'] is True
    assert 'send' in live_path
    assert parsed['events'] == []
    assert parsed['action_items'] == []


@pytest.mark.parametrize('error', [
    'memory display binding changed before persistence: parent Hide',
    'memory display binding changed before persistence: revision changed',
])
def test_post_writer_context_race_reaches_main_zero_send(
        live_path, monkeypatch, error):
    monkeypatch.setattr(main, '_memory_normal_path_gate', lambda _email: True)
    monkeypatch.setattr(
        oneshot_digest, 'run_oneshot_digest',
        lambda *args, **kwargs: {'error': error},
    )
    out = main._run_oneshot_live_digest(
        object(), {'id': 'u1', 'email': 'alixgrosbard@gmail.com'}, 'u1',
        'alixgrosbard@gmail.com', 'job1', ['alixgrosbard@gmail.com'],
        {'web_server': {}})
    assert out is None
    assert 'send' not in live_path


def test_daily_chunk_mode_and_explicit_remember_override_are_frozen(
        tmp_path, monkeypatch):
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.setattr(oneshot_digest, 'should_run_school_start_lookback',
                        lambda *args, **kwargs: False)
    db = Database(str(tmp_path / 'daily-chunk.db'))
    user_id = db.create_user('parent@example.com', 'google-parent')
    user = db.get_user(user_id)
    sources = [{
        'gmail_id': f'mail-{index}', 'source_mailbox_user_id': 'mailbox-a',
        'source_timestamp': '2026-09-15 09:00:00', 'body': f'Note {index}',
    } for index in range(41)]
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = store.claim(
        user['household_id'], '2026-09-15T07:00:00-04:00', 'daily', 1,
        'daily-chunk-test', input_manifest={'source': 'mail-0'},
        pipeline_version='briefing-pipeline-v1')
    context = CheckpointContext(store, claim.build_id, claim.lease_token)
    writer = []

    def fake_gathered(*args, **kwargs):
        del args
        writer.append(kwargs)
        return {'summary': 'chunked', 'events': [], 'action_items': [],
                'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}

    def fake_stage(_db, _context, owner, day, frozen_sources, _settings,
                   write_fn, *, acceptance_time, context_only):
        del acceptance_time, context_only
        return {'parsed': write_fn({'schema_version': 1, 'owner_id': owner,
                                    'as_of': day, 'facts': [],
                                    'manifest': {'input_digest': 'chunk'}},
                                   frozen_sources),
                'memory': {'incomplete': False}}

    monkeypatch.setattr(oneshot_digest, '_brief_gathered', fake_gathered)
    monkeypatch.setattr(oneshot_digest, 'build_remember_block',
                        lambda *args, **kwargs: (_ for _ in ()).throw(
                            AssertionError('explicit override was rebuilt')))
    monkeypatch.setattr('briefing_memory_restart.run_memory_stage', fake_stage)
    monkeypatch.setattr(
        oneshot_digest, 'ensure_one_brain_letter_has_row',
        lambda _db, _uid, _email, parsed, emails, *_args, **_kwargs:
        (parsed, emails))
    for name in ('recover_published_school_days', 'attach_source_from_store',
                 'attach_source_from_emails', '_gate_source_links',
                 'validate_source_series_metadata', 'finalize_one_brain_letter'):
        monkeypatch.setattr(oneshot_digest, name,
                            lambda parsed, *args, **kwargs: parsed)
    monkeypatch.setattr(oneshot_digest, 'apply_writer_state_updates',
                        lambda *args, **kwargs: args[2])
    monkeypatch.setattr(oneshot_digest, 'persist_one_brain_letter',
                        lambda *args, **kwargs: args[2])
    result = oneshot_digest.run_oneshot_digest(
        db, user_id, emails=sources, persist=True, as_of='2026-09-15',
        check=False, checkpoint_context=context, memory_normal_path=True,
        remember_override='EXPLICIT REMEMBER')
    assert not result.get('error')
    assert writer[0]['caller'] == 'oneshot_digest.brief_chunks'
    assert writer[0]['chunk_size'] == oneshot_digest.ONE_BRAIN_DAILY_CHUNK
    assert writer[0]['remember_block'] == 'EXPLICIT REMEMBER'


def test_typed_memory_facts_are_not_repeated_in_remember_prose(monkeypatch):
    class DB:
        def get_dismissed_titles(self, _user_id, limit):
            return []

        def get_open_action_items(self, _user_id, as_of):
            return []

        def get_week_ahead_events(self, _user_id, as_of):
            return []

    block = oneshot_digest.build_remember_block(
        DB(), 'owner', 'parent@example.com', '2026-09-15',
        memory_snapshot={'owner_id': 'owner', 'facts': [{
            'kind': 'context', 'item_id': 'ctx-1', 'memory_ref': 'mem-1',
            'fields': {'instructions': 'Aunt Maya may pick up Jack'},
        }]})
    assert 'Aunt Maya may pick up Jack' not in block


def test_saved_writer_response_retries_without_duplicate_rows_or_writer_calls(
        tmp_path, monkeypatch):
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.setattr(oneshot_digest, 'should_run_school_start_lookback',
                        lambda *args, **kwargs: False)
    db = Database(str(tmp_path / 'resume-normal-path.db'))
    user_id = db.create_user('parent@example.com', 'google-parent')
    user = db.get_user(user_id)
    source = _source()
    _create_context(db, user_id)
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = store.claim(
        user['household_id'], '2026-09-15T07:00:00-04:00', 'daily', 1,
        'resume-normal-path', input_manifest={'source': 'mail-1'},
        pipeline_version='briefing-pipeline-v1')
    context = CheckpointContext(store, claim.build_id, claim.lease_token)
    writer_calls = []

    def writer(*args, **kwargs):
        frozen_sources = args[2]
        snapshot = kwargs['memory_snapshot']
        writer_calls.append(True)
        result = _writer(frozen_sources)(snapshot, frozen_sources)
        result['action_items'] = [{
            'task': 'Pack the folder', 'gmail_id': frozen_sources[0]['gmail_id'],
            'source_mailbox_user_id': frozen_sources[0]['source_mailbox_user_id'],
        }]
        return result

    monkeypatch.setattr(oneshot_digest, '_brief_gathered', writer)
    monkeypatch.setattr(
        oneshot_digest, 'ensure_one_brain_letter_has_row',
        lambda _db, _uid, _email, parsed, emails, *_args, **_kwargs:
        (parsed, emails))
    for name in ('recover_published_school_days', 'attach_source_from_store',
                 'attach_source_from_emails', '_gate_source_links',
                 'validate_source_series_metadata', 'finalize_one_brain_letter'):
        monkeypatch.setattr(oneshot_digest, name,
                            lambda parsed, *args, **kwargs: parsed)
    first = oneshot_digest.run_oneshot_digest(
        db, user_id, emails=[source], persist=True, as_of='2026-09-15',
        check=False, checkpoint_context=context, memory_normal_path=True)
    second = oneshot_digest.run_oneshot_digest(
        db, user_id, emails=[source], persist=True, as_of='2026-09-15',
        check=False, checkpoint_context=context, memory_normal_path=True)
    assert not first.get('error')
    assert not second.get('error')
    assert len(writer_calls) == 1
    with db._connection() as conn:
        assert conn.execute(
            'SELECT COUNT(*) FROM action_items WHERE user_id=?',
            (user_id,)).fetchone()[0] == 1
    with db._connection() as conn:
        assert conn.execute(
            'SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id=?',
            (claim.build_id,)).fetchone()[0] == 1
        assert conn.execute(
            'SELECT COUNT(*) FROM briefing_checkpoints '
            'WHERE build_id=? AND stage_key=?',
            (claim.build_id, 'memory-stage-response-v1')).fetchone()[0] == 1


def test_strict_persistence_failure_is_zero_send_then_retry_sends_once(
        live_path, monkeypatch):
    retained = {
        'summary': 'Retained context.', 'events': [], 'action_items': [],
        '_memory_stage': {'applied': [], 'reused': []}, '_email_count': 0,
    }
    responses = [
        {'error': 'strict action persistence failed',
         '_memory_stage': retained['_memory_stage']}, retained,
    ]
    calls = []
    monkeypatch.setattr(main, '_memory_normal_path_gate', lambda _email: True)
    monkeypatch.setattr(
        oneshot_digest, 'run_oneshot_digest',
        lambda *args, **kwargs: calls.append(kwargs) or responses.pop(0),
    )
    kwargs = {
        'db': object(), 'user': {'id': 'u1',
                                     'email': 'alixgrosbard@gmail.com'},
        'user_id': 'u1', 'user_email': 'alixgrosbard@gmail.com',
        'job_id': 'job1', 'recipient_emails': ['alixgrosbard@gmail.com'],
        'config': {'web_server': {}},
    }
    assert main._run_oneshot_live_digest(**kwargs) is None
    assert 'send' not in live_path
    assert main._run_oneshot_live_digest(**kwargs) is retained
    assert live_path.count('send') == 1
    assert len(calls) == 2


def test_oneshot_runner_exposes_opt_in_memory_stage_seam():
    assert "memory_normal_path" in inspect.signature(
        oneshot_digest.run_oneshot_digest).parameters


def test_memory_normal_path_switch_is_registered_in_flag_registry(monkeypatch):
    monkeypatch.setenv("ADMIN_KEY", "test-admin-key-only")
    from web_server import _KNOWN_FLAGS
    names = {name for name, _kind, _chain in _KNOWN_FLAGS}
    assert memory_live.ENABLED_ENV in names
    assert memory_live.ACCOUNTS_ENV in names


def _bound_rows_case(statuses=("active", "active"), revisions=(0, 0),
                     fact_revisions=None, content=True):
    owner = "owner"
    facts = []
    rows = []
    bound = []
    fact_revisions = fact_revisions or revisions
    for index, (status, revision, fact_revision) in enumerate(
            zip(statuses, revisions, fact_revisions), 1):
        item_id = f"ctx-{index}"
        memory_ref = f"mem-{index}"
        facts.append({"kind": "context", "owner_id": owner,
                      "item_id": item_id, "memory_ref": memory_ref,
                      "revision": fact_revision, "status": status,
                      "fields": {"description": f"note {index}"},
                      "parent_decision": []})
        row = {"section": "Today", "item_id": item_id,
               "memory_ref": memory_ref, "revision": revision,
               "title": f"Note {index}"}
        if content:
            row["fields"] = {"description": f"note {index}"}
        rows.append(row)
        bound.append({"row_index": index - 1, "section": "Today",
                      "item_id": item_id, "memory_ref": memory_ref,
                      "expected_revision": revision})
    marker = {"schema_version": 1, "owner_id": owner,
              "snapshot_digest": "snapshot", "rows": bound,
              "error_count": 0, "incomplete": False}
    marker["binding_digest"] = memory_context_binding_digest(marker, rows)
    return owner, facts, {"_memory_context_rows": rows,
                          "_memory_context_binding": marker}


@pytest.mark.parametrize("case", [
    {"statuses": ("active", "hidden")},
    {"revision_changed": True},
    {"missing": True},
    {"content": False},
])
def test_pre_persist_memory_binding_requires_every_displayed_row(monkeypatch, case):
    import oneshot_digest as od

    owner, facts, parsed = _bound_rows_case(
        statuses=case.get("statuses", ("active", "active")),
        revisions=(0, 0),
        fact_revisions=((0, 1) if case.get("revision_changed") else None),
        content=case.get("content", True),
    )
    if case.get("missing"):
        facts.pop()

    class FakeDB:
        def get_briefing_memory_snapshot(self, _owner, _day):
            return {"owner_id": owner, "facts": facts}

    monkeypatch.setattr(od, "_bound_context_row_has_content",
                        lambda row: bool(row.get("fields")))
    assert od._valid_memory_display_before_persist(
        FakeDB(), owner, parsed, "2026-09-15") is False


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


@pytest.mark.parametrize(
    "may1_first, expected_caller",
    [(False, "oneshot_digest.brief_memory"),
     (True, "oneshot_digest.may1")],
)
def test_enabled_normal_path_runs_stage_writer_once_and_persists_once(
        tmp_path, monkeypatch, may1_first, expected_caller):
    monkeypatch.setenv("ONESHOT_ONE_BRAIN_TWO_LAYER", "1")
    monkeypatch.setattr(oneshot_digest, "should_run_school_start_lookback",
                        lambda *args, **kwargs: False)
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
        writer_calls.append({
            "snapshot": kwargs.get("memory_snapshot"),
            "remember": kwargs.get("remember_block"),
            "caller": kwargs.get("caller"),
        })
        return {"summary": "A retained note.", "events": [], "action_items": [],
                "schedule_changes": [], "items_to_bring": [], "coming_up": [],
                }

    stage_settings = []

    def fake_stage(db_arg, context_arg, owner, day, sources, settings, write_fn,
                   *, acceptance_time, context_only):
        del db_arg, context_arg, acceptance_time
        stage_settings.append(settings)
        assert owner == user_id
        assert sources == [source]
        assert context_only is True
        stage_calls.append(True)
        parsed = write_fn({"schema_version": 1, "owner_id": owner,
                           "as_of": day, "facts": [],
                           "manifest": {"input_digest": "empty"}}, sources)
        return {"parsed": parsed, "memory": {"incomplete": False}}

    monkeypatch.setattr(oneshot_digest, "_brief_gathered", fake_gathered)
    monkeypatch.setattr(
        oneshot_digest, "build_remember_block",
        lambda *args, **kwargs: (
            "typed snapshot" if kwargs.get("memory_snapshot") else "initial"),
    )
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
        lambda _db, _uid, parsed, _sources, apply_updates=True, **kwargs: parsed,
    )
    monkeypatch.setattr(
        oneshot_digest, "persist_one_brain_letter",
        lambda _db, _uid, parsed, _base_url, **kwargs: (
            persistence_calls.append(True) or parsed),
    )
    result = oneshot_digest.run_oneshot_digest(
        db, user_id, emails=[source], persist=True, as_of="2026-09-15",
        check=False, checkpoint_context=context, memory_normal_path=True,
        may1_first=may1_first,
    )
    assert not result.get("error")
    assert len(stage_calls) == 1
    assert len(writer_calls) == 1
    if may1_first:
        assert writer_calls[0]["remember"].endswith("typed snapshot")
    else:
        assert writer_calls[0]["remember"] == "typed snapshot"
    assert writer_calls[0]["caller"] == expected_caller
    assert stage_settings[0]["memory_mode"]["gathered_via_may1"] is may1_first
    assert len(persistence_calls) == 1


def test_strict_persistence_propagates_action_failure_before_send(tmp_path,
                                                                  monkeypatch):
    db = Database(str(tmp_path / "strict-action.db"))
    user_id = db.create_user("parent@example.com", "google-parent")
    original = db.add_action_item
    original_exact = db.persist_digest_control_row

    def fail(*args, **kwargs):
        raise RuntimeError("injected action persistence failure")

    monkeypatch.setattr(db, "add_action_item", fail)
    monkeypatch.setattr(db, "persist_digest_control_row", fail)
    letter = {"events": [], "action_items": [{
        "task": "Pack the folder", "gmail_id": "mail-1",
    }]}
    with pytest.raises(RuntimeError, match="injected action persistence failure"):
        oneshot_digest.persist_one_brain_letter(
            db, user_id, letter, "https://dailynest.io", strict=True)

    monkeypatch.setattr(db, "add_action_item", original)
    monkeypatch.setattr(db, "persist_digest_control_row", original_exact)
    saved = oneshot_digest.persist_one_brain_letter(
        db, user_id, letter, "https://dailynest.io", strict=True)
    assert saved["action_items"][0]["_action_id"]
    assert db.get_action_item(saved["action_items"][0]["_action_id"])


def test_strict_control_store_mismatch_does_not_fallback_to_legacy_action(
        tmp_path, monkeypatch):
    db = Database(str(tmp_path / "strict-control-mismatch.db"))
    user_id = db.create_user("parent@example.com", "google-parent")
    monkeypatch.setattr("digest_controls_config.enabled", lambda: True)
    monkeypatch.setattr(db, "persist_digest_control_row",
                        lambda *args, **kwargs: None)
    legacy_calls = []
    monkeypatch.setattr(db, "add_action_item",
                        lambda *args, **kwargs: (legacy_calls.append(True)
                                                  or "legacy-row"))
    with pytest.raises(RuntimeError, match="strict action persistence exact-store mismatch"):
        oneshot_digest.persist_one_brain_letter(
            db, user_id,
            {"events": [], "action_items": [{"task": "Pack folder"}]},
            "https://dailynest.io", strict=True)
    assert legacy_calls == []


def test_strict_state_baseline_mismatch_raises(tmp_path, monkeypatch):
    db = Database(str(tmp_path / "strict-baseline.db"))
    user_id = db.create_user("parent@example.com", "google-parent")
    monkeypatch.setattr("briefing_upgrades.enabled_for_user",
                        lambda _db, _uid: True)
    monkeypatch.setattr("briefing_upgrades.changes_enabled_for_user",
                        lambda _db, _uid: False)
    monkeypatch.setattr(db, "register_briefing_item_source",
                        lambda *args, **kwargs: False)
    parsed = {"events": [{"event_id": "event-1", "gmail_id": "mail-1"}],
              "action_items": []}
    sources = [{"gmail_id": "mail-1", "source_mailbox_user_id": user_id}]
    with pytest.raises(RuntimeError, match="strict source baseline mismatch"):
        oneshot_digest.apply_writer_state_updates(
            db, user_id, parsed, sources, strict=True)


def test_strict_hidden_persistence_false_return_raises(tmp_path, monkeypatch):
    db = Database(str(tmp_path / "strict-hidden.db"))
    user_id = db.create_user("parent@example.com", "google-parent")
    monkeypatch.setattr(db, "mark_action_hidden",
                        lambda *args, **kwargs: False)
    parsed = {
        "action_items": [{"_check_hidden": True, "_check_cls": "parent_life",
                           "_action_id": "action-1", "task": "Noise"}],
        "events": [], "_one_brain_hidden": [{"kind": "action",
                                               "title": "Noise"}],
    }
    with pytest.raises(RuntimeError, match="strict hidden persistence mismatch"):
        oneshot_digest._persist_one_brain_hidden(db, user_id, parsed, strict=True)


def test_memory_path_empty_letter_does_not_rescue_with_second_writer(
        tmp_path, monkeypatch):
    db = Database(str(tmp_path / "no-rescue.db"))
    user_id = db.create_user("parent@example.com", "google-parent")

    def unexpected_rescue(*args, **kwargs):
        raise AssertionError("memory normal path called empty-letter rescue")

    monkeypatch.setattr(oneshot_digest, "rescue_empty_letter",
                        unexpected_rescue)
    parsed, emails = oneshot_digest.ensure_one_brain_letter_has_row(
        db, user_id, "parent@example.com", {"events": [], "action_items": []},
        [{"gmail_id": "mail-1"}], [], "2026-09-15", None, "model",
        emails_injected=True, memory_normal_path=True)
    assert emails == [{"gmail_id": "mail-1"}]
    assert parsed.get("error")


def test_memory_path_fails_before_secondary_school_lookback(tmp_path, monkeypatch):
    monkeypatch.setenv("ONESHOT_ONE_BRAIN_TWO_LAYER", "1")
    db = Database(str(tmp_path / "no-lookback.db"))
    user_id = db.create_user("parent@example.com", "google-parent")
    user = db.get_user(user_id)
    source = {"gmail_id": "mail-1", "body": "School update"}
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = store.claim(
        user["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
        "no-lookback-test", input_manifest={"source": "mail-1"},
        pipeline_version="briefing-pipeline-v1")
    context = CheckpointContext(store, claim.build_id, claim.lease_token)

    def unexpected_lookback(*args, **kwargs):
        raise AssertionError("memory normal path called school lookback")

    monkeypatch.setattr(oneshot_digest, "should_run_school_start_lookback",
                        lambda *args, **kwargs: True)
    monkeypatch.setattr(oneshot_digest, "maybe_school_item_lookback",
                        unexpected_lookback)
    monkeypatch.setattr(
        oneshot_digest, "_brief_gathered",
        lambda *args, **kwargs: {"summary": "School update", "events": [],
                                 "action_items": [], "schedule_changes": [],
                                 "items_to_bring": [], "coming_up": []})

    def fake_stage(_db, _context, owner, day, sources, _settings, write_fn,
                   *, acceptance_time, context_only):
        del acceptance_time, context_only
        return {"parsed": write_fn({"schema_version": 1, "owner_id": owner,
                                     "as_of": day, "facts": [],
                                     "manifest": {"input_digest": "empty"}},
                                    sources),
                "memory": {"incomplete": False}}

    monkeypatch.setattr("briefing_memory_restart.run_memory_stage", fake_stage)
    result = oneshot_digest.run_oneshot_digest(
        db, user_id, emails=[source], persist=True, as_of="2026-09-15",
        check=False, checkpoint_context=context, memory_normal_path=True)
    assert "secondary school lookback" in result.get("error", "")


@pytest.mark.parametrize("failure_key", ["incomplete", "rejected",
                                          "unaccounted", "unresolved"])
def test_memory_path_accounting_failure_stops_before_persistence(
        tmp_path, monkeypatch, failure_key):
    monkeypatch.setenv("ONESHOT_ONE_BRAIN_TWO_LAYER", "1")
    db = Database(str(tmp_path / f"accounting-{failure_key}.db"))
    user_id = db.create_user("parent@example.com", "google-parent")
    user = db.get_user(user_id)
    source = {"gmail_id": "mail-1", "body": "source"}
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = store.claim(
        user["household_id"], "2026-09-15T07:00:00-04:00", "daily", 1,
        f"accounting-{failure_key}", input_manifest={"source": "mail-1"},
        pipeline_version="briefing-pipeline-v1")
    context = CheckpointContext(store, claim.build_id, claim.lease_token)
    persistence_calls = []

    def fake_stage(*args, **kwargs):
        del args, kwargs
        parsed = {"events": [], "action_items": [], "summary": "source"}
        memory = {failure_key: True if failure_key == "incomplete" else [{
            "reason": failure_key}]}
        return {"parsed": parsed, "memory": memory}

    monkeypatch.setattr("briefing_memory_restart.run_memory_stage", fake_stage)
    monkeypatch.setattr(
        oneshot_digest, "persist_one_brain_letter",
        lambda *args, **kwargs: persistence_calls.append(True),
    )
    result = oneshot_digest.run_oneshot_digest(
        db, user_id, emails=[source], persist=True, as_of="2026-09-15",
        check=False, checkpoint_context=context, memory_normal_path=True)
    assert "accounting incomplete" in result.get("error", "")
    assert persistence_calls == []


def test_memory_path_checkpoint_failure_stops_before_persistence(tmp_path,
                                                                 monkeypatch):
    monkeypatch.setenv("ONESHOT_ONE_BRAIN_TWO_LAYER", "1")
    db = Database(str(tmp_path / "checkpoint-required.db"))
    user_id = db.create_user("parent@example.com", "google-parent")
    persistence_calls = []
    monkeypatch.setattr(
        oneshot_digest, "persist_one_brain_letter",
        lambda *args, **kwargs: persistence_calls.append(True),
    )
    result = oneshot_digest.run_oneshot_digest(
        db, user_id, emails=[{"gmail_id": "mail-1", "body": "source"}],
        persist=True, as_of="2026-09-15", check=False,
        memory_normal_path=True)
    assert "checkpoint ownership" in result.get("error", "")
    assert persistence_calls == []
