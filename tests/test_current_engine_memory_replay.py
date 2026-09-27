import json
import copy
import re
import shutil
import tempfile
import uuid
from pathlib import Path

import pytest
import oneshot_digest

from current_engine_memory_rehearsal import isolated_rehearsal
from current_engine_memory_replay import (
    _arm_initial_parity_view,
    _missing_operational_rows,
    _restore_replay_source_proofs,
    _semantic_initial_state,
    _source_coverage,
    _trusted_source_receipts,
    _typed_event_updates,
    run_offline_replay,
)
from oneshot_digest import _persisted_writer_row_if_exact
from oneshot_source_binding import build_registry


def _proof_row(source, source_ref, *, quote, mailbox=None, date="2026-09-15",
               evidence_date="2026-09-15"):
    return {
        "title": "Synthetic event",
        "date": date,
        "source_kind": "email",
        "source_ref": source_ref,
        "_source_binding_ref": source_ref,
        "source_quote": quote,
        "source_evidence": {
            "identity": "Synthetic event",
            "date": evidence_date,
        },
        "source_mailbox_user_id": mailbox or source["source_mailbox_user_id"],
    }


def _task_root():
    """Use the host's system temp base while retaining task-root validation."""
    return (Path(tempfile.gettempdir()).resolve() /
            f"dailynest-5a-test-{uuid.uuid4().hex}")


def _semantic_operational(snapshot):
    details = {}
    for table, rows in snapshot["rows"].items():
        details[table] = [
            {key: value for key, value in row.items()
             if key not in {"event_id", "item_id", "id"}}
            for row in rows
        ]
    return {"counts": snapshot["counts"], "rows": details}


def _cleanup_replay(root):
    """Remove only this replay's explicit task-owned roots."""
    for suffix in ("-baseline", "-memory"):
        shutil.rmtree(root.with_name(root.name + suffix), ignore_errors=True)
    shutil.rmtree(root, ignore_errors=True)


@pytest.mark.parametrize("body, quote", [
    ("Synthetic **event** at the main door on Tuesday 2026-09-15.",
     "Synthetic event at the main door."),
    ("Synthetic event pickup\n> quoted detail for Tuesday on 2026-09-15.",
     "event pickup quoted detail for Tuesday"),
    ("Synthetic event RSVP https://example.test/rsvp?x=1 event on 2026-09-15.",
     "event RSVP event"),
])
def test_replay_proof_restoration_matches_normal_source_quote_formatting(
        body, quote):
    source = _source("synthetic-mail", body)
    registry = build_registry([source], "synthetic@example.com",
                              mailbox_user_id="mailbox-a")
    source_ref = registry.entries[0].source_ref
    parsed = {"events": [_proof_row(source, source_ref, quote=quote)],
              "action_items": []}

    _restore_replay_source_proofs(
        parsed, [source], account_scope="synthetic@example.com",
        mailbox_user_id="mailbox-a")

    assert oneshot_digest.verified_source_update(parsed["events"][0])


@pytest.mark.parametrize("patch", [
    {"source_quote": "words not in source"},
    {"source_ref": "unknown-source-ref"},
    {"source_mailbox_user_id": "other-mailbox"},
    {"date": "2026-09-17", "source_evidence": {
        "identity": "Synthetic event", "date": "2026-09-15",
    }},
    {"source_quote": "words not in source",
     "_source_quote_proof": "verified-source-quote"},
])
def test_replay_proof_restoration_rejects_tampered_source_metadata(patch):
    source = _source(
        "synthetic-mail",
        "Synthetic event: Tuesday at the main door on 2026-09-15.",
    )
    registry = build_registry([source], "synthetic@example.com",
                              mailbox_user_id="mailbox-a")
    row = _proof_row(
        source, registry.entries[0].source_ref,
        quote="Synthetic event: Tuesday at the main door.")
    baseline = {"events": [row.copy()], "action_items": []}
    _restore_replay_source_proofs(
        baseline, [source], account_scope="synthetic@example.com",
        mailbox_user_id="mailbox-a")
    assert oneshot_digest.verified_source_update(baseline["events"][0])
    row.update(patch)
    parsed = {"events": [row], "action_items": []}

    _restore_replay_source_proofs(
        parsed, [source], account_scope="synthetic@example.com",
        mailbox_user_id="mailbox-a")

    assert "_source_quote_proof" not in parsed["events"][0]


def _source(message_id, body, day="2026-09-15"):
    return {
        "gmail_id": message_id,
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": f"{day} 08:00:00",
        "subject": "School update",
        "body": body,
    }


def _fixture(*, day2_sources=None, writer_payloads=None):
    return {
        "user": {
            "email": "offline-replay@example.com",
            "google_id": "offline-replay-google",
            "display_name": "Offline Parent",
            "timezone": "America/New_York",
        },
        "children": [{"name": "Maya", "school": "Example School"}],
        "days": [
            {"as_of": "2026-09-15", "sources": [
                _source("mail-1", "Maya soccer practice is Tuesday at 4 PM.")
            ]},
            {"as_of": "2026-09-16", "sources":
             [] if day2_sources is None else day2_sources},
        ],
        "writer_payloads": writer_payloads or {},
    }


def _payload(day="2026-09-15", *, typed_event=False):
    payload = {
        "summary": "Maya has soccer practice.",
        "events": [{
            "title": "Soccer practice", "date": day, "time": "4:00 PM",
            "child": "Maya", "source_email_num": 1,
            "source_quote": "Maya soccer practice is Tuesday at 4 PM.",
        }],
        "action_items": [], "schedule_changes": [], "items_to_bring": [],
        "coming_up": [],
    }
    if typed_event:
        payload["memory_decisions"] = {
            "mutations": [{
                "kind": "event", "action": "update",
                "memory_ref": "memory-event", "fields": {"title": "bad"},
            }]
        }
    return payload


def _response(payload):
    return type("Response", (), {
        "content": [type("Block", (), {
            "type": "text", "text": json.dumps(payload),
        })()],
    })()


class _Client:
    def __init__(self, payload_factory):
        self.payload_factory = payload_factory
        self.calls = []
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return _response(self.payload_factory(len(self.calls)))


def test_two_arm_offline_replay_persists_operational_state_and_artifacts(
        tmp_path, monkeypatch):
    import current_engine_memory_rehearsal as rehearsal

    portable_base = tmp_path.resolve()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(portable_base))
    monkeypatch.setattr(
        rehearsal, "_SYSTEM_TMP_BASES",
        rehearsal._SYSTEM_TMP_BASES | {portable_base},
    )
    root = _task_root()
    assert root.parent == portable_base
    fixture = _fixture()
    try:
        result = run_offline_replay(
            fixture, task_root=root, model="test-model", _portable_root=True)
        assert result["mode"] == "offline_provider_double"
        assert result["quality_grade"] == "not_measured"
        assert result["integration"]["context_only"] == "accepted_4g3c"
        assert result["integration"]["normal_parsed_route"] == "exercised_4g3c"
        assert set(result["arms"]) == {"baseline", "memory"}
        assert set(result["days"]) == {"2026-09-15", "2026-09-16"}
        for arm in result["arms"].values():
            assert len(arm["days"]) == 2
            assert all(day["artifact_files"] for day in arm["days"].values())
            assert arm["days"]["2026-09-15"]["persistence"]["attempted"]
            assert all(day["persistence"]["customer_db"] is False
                       for day in arm["days"].values())
        assert result["arms"]["baseline"]["provider_calls"]
        assert result["arms"]["memory"]["provider_calls"]
        baseline_days = result["arms"]["baseline"]["days"]
        memory_days = result["arms"]["memory"]["days"]
        assert [_semantic_operational(baseline_days[day]["persistence"]["after"])
                for day in baseline_days] == [
                    _semantic_operational(memory_days[day]["persistence"]["after"])
                    for day in memory_days]
        for arm in result["arms"].values():
            for day in arm["days"].values():
                evidence = day["evidence"]
                assert len(evidence["source_hash"]) == 64
                assert len(evidence["input_hash"]) == 64
                assert evidence["provider_mode"] == "offline_provider_double"
                assert evidence["quality_grade"] == "not_measured"
                assert evidence["phase"]["render"] == "completed"
        for arm_name in ("baseline", "memory"):
            arm_root = Path(result["arms"][arm_name]["task_root"])
            assert arm_root.stat().st_mode & 0o777 == 0o700
            output = arm_root / "artifacts"
            assert output.stat().st_mode & 0o777 == 0o700
            assert all(path.stat().st_mode & 0o777 == 0o600
                       for path in output.iterdir())
            assert result["arms"][arm_name]["external_effects"] == {
                "customer_db": False, "provider": False, "delivery": False,
            }
    finally:
        _cleanup_replay(root)


def test_typed_event_update_is_rejected_before_operational_persistence(monkeypatch):
    import briefing_memory_restart

    applied = []
    original_apply = briefing_memory_restart.apply_memory_decisions

    def observed_apply(*args, **kwargs):
        applied.append(True)
        return original_apply(*args, **kwargs)

    monkeypatch.setattr(briefing_memory_restart, "apply_memory_decisions",
                        observed_apply)
    root = _task_root()
    fixture = _fixture(writer_payloads={"memory": {"2026-09-15": _payload(typed_event=True)}})
    try:
        result = run_offline_replay(
            fixture, task_root=root, model="test-model", _portable_root=True)
        day = result["arms"]["memory"]["days"]["2026-09-15"]
        assert day["persistence"]["attempted"] is False
        assert day["memory"]["incomplete"] is True
        assert any(item["reason"] == "unsupported_ownership"
                   for item in day["memory"]["rejected"])
        assert applied == []
        assert day["persistence"]["attempted"] is False
    finally:
        _cleanup_replay(root)


def test_keep_event_review_is_not_mistaken_for_typed_event_mutation():
    keep = {"memory_decisions": {"mutations": [{
        "kind": "event", "action": "keep", "memory_ref": "event-1"}]}}
    update = {"memory_decisions": {"mutations": [{
        "kind": "event", "action": "update", "memory_ref": "event-1"}]}}
    assert _typed_event_updates(keep) == []
    assert _typed_event_updates(update) == [update["memory_decisions"]["mutations"][0]]


def test_initial_state_parity_ignores_generated_ids_but_tracks_user_and_roster():
    first = {
        "user": {"email": "parent@example.com", "google_id": "generated-a",
                 "timezone": "America/New_York"},
        "children": [{"id": "child-a", "name": "Maya", "school": "Example"}],
    }
    second = {
        "user": {"email": "parent@example.com", "google_id": "generated-b",
                 "timezone": "America/New_York"},
        "children": [{"id": "child-b", "name": "Maya", "school": "Example"}],
    }

    assert _semantic_initial_state(first) == _semantic_initial_state(second)
    changed = copy.deepcopy(second)
    changed["user"]["timezone"] = "America/Los_Angeles"
    assert _semantic_initial_state(first) != _semantic_initial_state(changed)


def test_initial_parity_view_includes_source_day_and_effective_config():
    arm = {
        "initial_state": {"user": {"email": "parent@example.com"},
                           "children": []},
        "initial_operational": {"counts": {}, "rows": {}},
        "days": {"2026-09-15": {"evidence": {
            "as_of": "2026-09-15", "source_hash": "source-a",
            "effective_timezone": "America/New_York",
            "effective_config": {"FLAG": "1"}}}},
    }
    view = _arm_initial_parity_view(arm)
    assert view["days"]["2026-09-15"] == {
        "as_of": "2026-09-15", "source_hash": "source-a",
        "effective_timezone": "America/New_York",
        "effective_config": {"FLAG": "1"},
    }


class _WriterRowStore:
    def __init__(self, *, event=None, action=None):
        self.event = event
        self.action = action

    def get_pending_event(self, _row_id):
        return self.event

    def get_action_item(self, _row_id):
        return self.action


def test_persisted_writer_verifier_checks_new_and_deduplicated_event_and_action():
    event = {"title": "Soccer practice", "start_time": "2026-09-15 16:00",
             "child_name": "Maya", "source_email_id": "mail-1", "confirmed": 0}
    action = {"task": "Pack cleats", "deadline": "2026-09-15",
              "child_name": "Maya"}
    event_writer = {"title": "Soccer practice", "date": "2026-09-15",
                    "time": "4:00 PM", "child": "Maya", "gmail_id": "mail-1"}
    action_writer = {"task": "Pack cleats", "deadline": "2026-09-15",
                     "child": "Maya"}
    store = _WriterRowStore(event=event, action=action)

    assert _persisted_writer_row_if_exact(
        store, "event-1", "event-1", event_writer, "event") == event
    assert _persisted_writer_row_if_exact(
        store, "existing-event", "new-event", event_writer, "event") == event
    assert _persisted_writer_row_if_exact(
        store, "action-1", "action-1", action_writer, "action") == action


def test_persisted_writer_verifier_preserves_same_id_adapter_compatibility():
    class UnavailableStore:
        def get_pending_event(self, _row_id):
            raise RuntimeError("adapter has no read-after-write row")

        def get_action_item(self, _row_id):
            raise RuntimeError("adapter has no read-after-write row")

    writer = {"title": "Soccer practice", "date": "2026-09-15",
              "time": "4:00 PM", "child": "Maya", "gmail_id": "mail-1"}
    store = UnavailableStore()

    assert _persisted_writer_row_if_exact(
        store, "same-id", "same-id", writer, "event") == {}
    assert _persisted_writer_row_if_exact(
        store, "stored-id", "new-id", writer, "event") is None


def test_safe_kid_pill_downgrade_does_not_hide_persisted_memory_event():
    event = {
        "event_id": "stored-event", "title": "School meeting",
        "date": "2026-09-20", "time": "09:00", "child": "Unknown",
        "_kid_tag_was": "Maya", "_stored_memory_identity": True,
        "source_email_id": "mail-1",
    }
    after = {"rows": {
        "pending_events": [{
            "event_id": "stored-event", "title": "School meeting",
            "start_time": "2026-09-20 09:00", "child_name": "Maya",
            "source_email_id": "mail-1",
        }],
        "action_items": [],
    }}
    assert _missing_operational_rows(
        {"events": [event], "action_items": []}, after) == []

    # A model-controlled kid label cannot excuse a mismatch on an ordinary
    # row or with any other stored child.
    ordinary = dict(event, _stored_memory_identity=False)
    wrong_child = dict(event, _kid_tag_was="Other child")
    assert len(_missing_operational_rows(
        {"events": [ordinary], "action_items": []}, after)) == 1
    assert len(_missing_operational_rows(
        {"events": [wrong_child], "action_items": []}, after)) == 1


def test_authoritative_bound_source_proof_counts_without_quote_text():
    import oneshot_digest

    parsed = {"events": [{
        "title": "Soccer practice",
        "source_kind": "email",
        "source_ref": "bound-ref",
        "_source_binding_ref": "bound-ref",
        "source_email_id": "mail-1",
        "source_subject": "School update",
        "source_sender": "school@example.com",
        "source_mailbox_user_id": "mailbox-a",
        "_source_quote_proof": oneshot_digest._SOURCE_QUOTE_PROOF,
        "_source_quote_proof_source": (
            "mail-1", "School update", "school@example.com", "mailbox-a"),
    }], "action_items": []}

    coverage = _source_coverage(parsed, [_source(
        "mail-1", "Maya soccer practice is Tuesday at 4 PM.")])

    assert coverage == {
        "status": "complete", "missing": [], "unmeasured": [],
        "row_count": 1,
    }


def test_deepcopied_bound_source_proof_survives_normal_route():
    import copy
    import oneshot_digest

    row = _bound_source_row(oneshot_digest._SOURCE_QUOTE_PROOF)
    copied = copy.deepcopy(row)

    assert oneshot_digest.verified_source_update(copied) is None
    restored = oneshot_digest._restore_source_quote_proof_identity(
        {'events': [copied], 'action_items': []})['events'][0]
    assert oneshot_digest.verified_source_update(restored) is not None


def _bound_source_row(proof):
    import oneshot_digest

    return {
        "title": "Soccer practice",
        "source_kind": "email",
        "source_ref": "bound-ref",
        "_source_binding_ref": "bound-ref",
        "source_email_id": "mail-1",
        "source_subject": "School update",
        "source_sender": "school@example.com",
        "source_mailbox_user_id": "mailbox-a",
        "_source_quote_proof": proof,
        "_source_quote_proof_source": (
            "mail-1", "School update", "school@example.com", "mailbox-a"),
    }


def test_serialized_source_proof_requires_trusted_receipt():
    row = _bound_source_row("verified-source-quote")
    sources = [_source("mail-1", "Maya soccer practice is Tuesday at 4 PM.")]

    coverage = _source_coverage(
        {"events": [row], "action_items": []}, sources)

    assert coverage["status"] == "incomplete"
    assert coverage["missing"][0]["reason"] == "unresolved_source_proof"


@pytest.mark.parametrize("proof", [None, "verified-source-quote"])
def test_source_metadata_and_quote_do_not_replace_trusted_receipt(proof):
    row = _bound_source_row(proof)
    row["source_quote"] = "Maya soccer practice is Tuesday at 4 PM."
    sources = [_source("mail-1", row["source_quote"])]

    coverage = _source_coverage(
        {"events": [row], "action_items": []}, sources)

    assert coverage["status"] == "unmeasured"
    assert coverage["unmeasured"][0]["reason"] == (
        "writer_source_validation_not_exposed")


@pytest.mark.parametrize("mutation", ["quote", "body", "end_time"])
def test_trusted_source_receipt_rejects_post_proof_mutation(mutation):
    import oneshot_digest

    row = _bound_source_row(oneshot_digest._SOURCE_QUOTE_PROOF)
    row['source_quote'] = 'Maya soccer practice is Tuesday at 4 PM.'
    sources = [_source("mail-1", "Maya soccer practice is Tuesday at 4 PM.")]
    receipts = _trusted_source_receipts(
        {"events": [row], "action_items": []}, sources)
    row["_source_quote_proof"] = "verified-source-quote"
    if mutation == "quote":
        row["source_quote"] = "A different source quote."
    elif mutation == "body":
        sources[0]["body"] = "A different source body."
    else:
        row["end_time"] = "2026-09-15T18:00:00"

    coverage = _source_coverage(
        {"events": [row], "action_items": []}, sources, receipts)

    assert coverage["status"] == "incomplete"
    assert coverage["missing"][0]["reason"] == "source_proof_changed"


def test_trusted_source_receipt_requires_quote_in_original_email_body():
    import oneshot_digest

    row = _bound_source_row(oneshot_digest._SOURCE_QUOTE_PROOF)
    row['source_quote'] = 'Practice is on a different day.'
    sources = [_source('mail-1', 'Maya soccer practice is Tuesday at 4 PM.')]

    receipts = _trusted_source_receipts(
        {'events': [row], 'action_items': []}, sources)

    assert receipts == []


def test_memory_identity_does_not_fake_or_claim_changed_source_receipt():
    row = {
        "title": "Stored event", "source_kind": "memory",
        "source_email_id": "mail-1", "source_mailbox_user_id": "mailbox-a",
        "_stored_memory_identity": True,
    }
    receipts = [{
        "kind": "event", "source_id": "mail-1",
        "row_fingerprint": "old-fingerprint", "source_body_digest": "old-body",
    }]

    coverage = _source_coverage(
        {"events": [row], "action_items": []},
        [_source("mail-1", "Current source body")], receipts)

    assert coverage["status"] == "incomplete"
    assert coverage["missing"][0]["reason"] == "source_proof_changed"


def test_other_item_receipt_does_not_make_missing_receipt_look_changed():
    row = {
        "task": "Stored task", "source_kind": "memory",
        "source_email_id": "mail-1", "source_mailbox_user_id": "mailbox-a",
        "_state_item_id": "item-without-receipt",
        "_stored_memory_identity": True,
    }
    receipts = [{
        "kind": "action", "source_id": "mail-1",
        "item_id": "different-item",
        "row_fingerprint": "different-fingerprint",
        "source_body_digest": "old-body",
    }]

    coverage = _source_coverage(
        {"events": [], "action_items": [row]},
        [_source("mail-1", "Current source body")], receipts)

    assert coverage["status"] == "unmeasured"
    assert coverage["unmeasured"][0]["reason"] == (
        "stored_memory_source_receipt_not_replayed")


def test_rehearsal_records_blocked_attempts_even_when_inner_caller_swallows():
    root = _task_root()
    db_path = root / "run.db"
    output = root / "artifacts"
    try:
        with isolated_rehearsal(root, db_path, output) as boundary:
            import email_service
            result = None
            try:
                result = email_service.send_email(
                    "offline@example.invalid", "subject", "<p>body</p>")
            except RuntimeError:
                result = "raised"
            assert result == "raised"
            assert boundary.attempt_count >= 1
        import current_engine_memory_rehearsal as safety
        assert safety._ACTIVE_BOUNDARY is None
    finally:
        _cleanup_replay(root)


def test_rejected_source_loader_records_blocked_attempt():
    root = _task_root()
    db_path = root / "run.db"
    output = root / "artifacts"
    try:
        with isolated_rehearsal(root, db_path, output) as boundary:
            loader = boundary.reject_source_loader(None)
            with pytest.raises(RuntimeError, match="source loader rejected"):
                loader()
            assert boundary.attempt_count == 1
    finally:
        _cleanup_replay(root)


def test_replay_rejects_non_task_owned_root():
    with pytest.raises(ValueError, match="task-owned"):
        run_offline_replay(_fixture(), task_root=Path("/tmp/not-dailynest"))


@pytest.mark.parametrize("mutator, message", [
    (lambda fixture: fixture["days"][0].update(sources={}), "sources"),
    (lambda fixture: fixture["days"].append(dict(fixture["days"][0])), "duplicate"),
    (lambda fixture: fixture["days"][1].update(as_of="2026-09-18"), "consecutive"),
])
def test_fixture_days_are_strictly_explicit_and_consecutive(mutator, message):
    fixture = _fixture()
    mutator(fixture)
    with pytest.raises(ValueError, match=message):
        run_offline_replay(fixture)


def test_fixture_rejects_unapplied_initial_state_fields():
    root = _task_root()
    fixture = _fixture()
    fixture["user"]["secret_runtime_switch"] = True
    try:
        with pytest.raises(ValueError, match="unsupported fixture user fields"):
            run_offline_replay(
                fixture, task_root=root, _portable_root=True)
    finally:
        _cleanup_replay(root)


def test_fixture_timezone_and_effective_initial_state_are_recorded():
    root = _task_root()
    fixture = _fixture()
    fixture["user"]["timezone"] = "America/Los_Angeles"
    try:
        result = run_offline_replay(fixture, task_root=root, _portable_root=True)
        for arm in result["arms"].values():
            assert arm["initial_state"]["user"]["timezone"] == "America/Los_Angeles"
            assert len(arm["initial_state_hash"]) == 64
            assert len(arm["roster_hash"]) == 64
            for day in arm["days"].values():
                assert day["evidence"]["effective_timezone"] == "America/Los_Angeles"
                assert day["evidence"]["initial_state_hash"] == arm["initial_state_hash"]
                assert day["evidence"]["roster_hash"] == arm["roster_hash"]
                assert day["evidence"]["effective_config"][
                    "ONESHOT_ONE_BRAIN_TWO_LAYER"] == "1"
    finally:
        _cleanup_replay(root)


def test_injected_provider_factory_selects_public_json_from_actual_prompt(
        monkeypatch):
    root = _task_root()
    import oneshot_digest
    display_accounting_snapshots = []
    original_source_accounting = (
        oneshot_digest._validate_memory_source_accounting)

    def capture_display_snapshot(parsed, sources, snapshot=None):
        if parsed.get("_memory_context_display_requests"):
            display_accounting_snapshots.append(snapshot)
        return original_source_accounting(parsed, sources, snapshot=snapshot)

    monkeypatch.setattr(
        oneshot_digest, "_validate_memory_source_accounting",
        capture_display_snapshot)
    fixture = _fixture()
    fixture["days"][0]["sources"][0]["body"] = (
        "Maya soccer practice is Tuesday at 4 PM. Pickup policy: Aunt Maya "
        "may pick up Maya at the side door.")
    first = _payload()
    first["events"][0]["source_quote"] = fixture["days"][0]["sources"][0]["body"]
    first["events"][0].update({
        "gmail_id": "mail-1", "source_kind": "email", "source_ref": "mail-1",
    })
    first["source_groups"] = [{
        "source_ref": "mail-1",
            "events": [{
                "title": "Soccer practice", "date": "2026-09-15",
                "time": "4:00 PM", "child": "Maya",
                "source_kind": "email",
                "source_evidence": {
                "identity": "Maya soccer practice",
                "date": "Tuesday", "time": "4 PM",
            },
        }],
        "action_items": [],
    }]
    first.pop("events")
    first["new_context_proposals"] = [{
        "response_ref": "pickup",
        "reason": "Remember this pickup policy.",
        "fields": {"instructions":
                    "Aunt Maya may pick up Maya at the side door."},
        "source_email_id": "mail-1",
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-15 08:00:00",
        "evidence_quote": fixture["days"][0]["sources"][0]["body"],
        "field_quotes": {"instructions": fixture["days"][0]["sources"][0]["body"]},
    }]
    calls = []

    def provider_factory(**request):
        calls.append(request)
        messages = request["call"].get("messages") or []
        prompt = "\n".join(str(message.get("content") or "")
                              for message in messages
                              if isinstance(message, dict))
        source_refs = re.findall(r'Source ref: (osrc_[A-Za-z0-9]+)', prompt)
        if request["day"] == "2026-09-16" and request["arm"] == "memory":
            page_refs = re.findall(
                r'"kind"\s*:\s*"(?:context|event)".{0,500}?'
                r'"memory_ref"\s*:\s*"(mem_[^"]+)"',
                prompt)
            refs = re.findall(
                r'"kind"\s*:\s*"context".{0,500}?'
                r'"memory_ref"\s*:\s*"(mem_[^"]+)"',
                prompt)
            if "Aunt Maya" in prompt and refs:
                return {
                    "summary": "The pickup policy is still active.",
                    "events": [], "action_items": [], "schedule_changes": [],
                    "items_to_bring": [], "coming_up": [],
                    "memory_decisions": {
                        "reviewed_refs": list(dict.fromkeys(page_refs)),
                        "context_display_requests": [{
                            "section": "Today", "memory_ref": refs[-1],
                            "revision": 0, "title": "Pickup policy",
                            "fields": {"instructions":
                                       "Aunt Maya may pick up Maya at the side door."},
                        }],
                    },
                }
        if request["day"] == "2026-09-16":
            return {"summary": "", "events": [], "action_items": [],
                    "schedule_changes": [], "items_to_bring": [],
                    "coming_up": []}
        if request["day"] == "2026-09-15":
            response = copy.deepcopy(first)
            if source_refs:
                response["source_groups"][0]["source_ref"] = source_refs[0]
            return response
        return _payload(request["day"])

    try:
        result = run_offline_replay(
            fixture, task_root=root, provider_factory=provider_factory,
            _portable_root=True)
        memory_calls = [item for item in calls if item["arm"] == "memory"]
        assert memory_calls
        day2 = [item for item in memory_calls if item["day"] == "2026-09-16"]
        assert day2 and any(
            "Aunt Maya" in json.dumps(item["call"].get("messages") or [])
            for item in day2)
        assert set(day2[0]) == {"arm", "day", "attempt", "call"}
        day1_memory = result["arms"]["memory"]["days"]["2026-09-15"]["memory"]
        assert any(item["action"] == "create" for item in day1_memory["applied"])
        day2_result = result["arms"]["memory"]["days"]["2026-09-16"]
        day1 = result["arms"]["memory"]["days"]["2026-09-15"]
        assert day1["evidence"]["source_coverage"]["status"] == "complete"
        assert day2_result["evidence"]["normal_route"]["status"] == "completed"
        assert day2_result["memory"]["incomplete"] is False
        assert day2_result["parsed"]["_memory_context_rows"]
        assert "Aunt Maya may pick up Maya" in day2_result[
            "parsed"]["_memory_context_rows"][0]["fields"]["instructions"]
        assert display_accounting_snapshots
        assert all(snapshot is not None
                   for snapshot in display_accounting_snapshots)
        assert result["mode"] == "offline_provider_double"
    finally:
        _cleanup_replay(root)


def test_replay_holds_memory_when_a_current_source_is_unaccounted():
    root = _task_root()
    fixture = _fixture()
    fixture['days'][0]['sources'] = [
        _source('mail-1', 'Maya soccer practice is Tuesday at 4 PM.'),
        _source('mail-2', 'The office is closed Friday.'),
    ]

    def provider_factory(**request):
        if request['day'] == '2026-09-16':
            return {'summary': '', 'events': [], 'action_items': [],
                    'schedule_changes': [], 'items_to_bring': [],
                    'coming_up': []}
        return {
            'summary': 'Maya has soccer practice.',
            'events': [{
                'title': 'Soccer practice', 'date': '2026-09-15',
                'time': '4:00 PM', 'child': 'Maya',
                'source_email_num': 1,
                'source_kind': 'email',
                'source_quote': 'Maya soccer practice is Tuesday at 4 PM.',
            }],
            'action_items': [], 'schedule_changes': [],
            'items_to_bring': [], 'coming_up': [],
        }

    try:
        result = run_offline_replay(
            fixture, task_root=root, provider_factory=provider_factory,
            _portable_root=True)
        memory_day = result['arms']['memory']['days']['2026-09-15']

        assert memory_day['memory']['incomplete'] is True
        assert memory_day['evidence']['writer_failure_kind'] == (
            'source_accounting_incomplete')
        assert memory_day['persistence']['completed'] is False
        assert all(value == 0 for value in
                   memory_day['persistence']['after']['counts'].values())
        assert memory_day['parsed']['_memory_source_accounting']['missing']
    finally:
        _cleanup_replay(root)


def test_replay_accepts_explicitly_ignored_current_source():
    root = _task_root()
    fixture = _fixture()
    fixture['days'][0]['sources'] = [
        _source('mail-1', 'Maya soccer practice is Tuesday at 4 PM.'),
        _source('mail-2', 'The office is closed Friday.'),
    ]

    def provider_factory(**request):
        if request['day'] == '2026-09-16':
            return {'summary': '', 'events': [], 'action_items': [],
                    'schedule_changes': [], 'items_to_bring': [],
                    'coming_up': []}
        prompt = '\n'.join(
            str(message.get('content') or '')
            for message in (request['call'].get('messages') or [])
            if isinstance(message, dict))
        source_refs = re.findall(
            r'Source ref: (osrc_[A-Za-z0-9]+)', prompt)
        return {
            'summary': 'Maya has soccer practice.',
            'events': [],
            'action_items': [], 'schedule_changes': [],
            'items_to_bring': [], 'coming_up': [],
            'ignored_email_nums': [2],
            'source_groups': [{
                'source_ref': source_refs[0],
                    'events': [{
                        'title': 'Soccer practice', 'date': '2026-09-15',
                        'time': '4:00 PM', 'child': 'Maya',
                        'source_evidence': {
                            'identity': 'Maya soccer practice',
                            'date': 'Tuesday', 'time': '4 PM',
                        },
                    }],
                'action_items': [],
            }, {
                'source_ref': source_refs[1],
                'events': [], 'action_items': [],
            }],
        }

    try:
        result = run_offline_replay(
            fixture, task_root=root, provider_factory=provider_factory,
            _portable_root=True)
        memory_day = result['arms']['memory']['days']['2026-09-15']

        assert memory_day['memory']['incomplete'] is False
        assert memory_day['parsed']['_memory_source_accounting'] == {
            'incomplete': False, 'missing': [], 'accounted': [1, 2],
            'ignored_email_nums': [2],
        }
    finally:
        _cleanup_replay(root)


def test_synthetic_bundle_replay_has_auditable_bplus_quality_gate():
    """Exercise the local writer seam with analogous event/action/context facts.

    The score is deliberately hand-derived from this synthetic fixture. It is
    not a production quality claim and contains no founder fixture facts.
    """
    root = _task_root()
    fixture = _fixture()
    fixture["days"][0]["sources"] = [
        _source("mail-event", "Maya soccer practice is Tuesday at 4 PM."),
        _source("mail-action", "Return the library book by Friday."),
        _source("mail-context", "Aunt May picks up Maya at side door."),
    ]

    expected = {
        "event_persisted": False,
        "action_persisted": False,
        "context_admitted": False,
        "event_source_bound": False,
        "action_source_bound": False,
        "context_source_bound": False,
        "source_accounting_complete": False,
        "no_unaccounted": False,
        "no_duplicate_operational_rows": False,
        "deadline_exact": False,
    }

    def provider_factory(**request):
        prompt = "\n".join(
            str(message.get("content") or "")
            for message in (request["call"].get("messages") or [])
            if isinstance(message, dict))
        source_refs = re.findall(
            r"Source ref: (osrc_[A-Za-z0-9]+)", prompt)
        if request["day"] == "2026-09-16":
            memory_refs = list(dict.fromkeys(re.findall(
                r'"memory_ref"\s*:\s*"(mem_[^"]+)', prompt)))
            display_ref = memory_refs[0] if memory_refs else ""
            return {
                "summary": "The pickup policy remains active.",
                "events": [], "action_items": [],
                "schedule_changes": [], "items_to_bring": [],
                "coming_up": [],
                "memory_decisions": {
                    "reviewed_refs": memory_refs,
                    "context_display_requests": ([{
                        "section": "Today", "memory_ref": display_ref,
                        "revision": 0, "title": "Pickup policy",
                        "fields": {"instructions":
                                   "Aunt May picks up Maya at side door."},
                    }] if display_ref else []),
                },
            }
        return {
            "summary": "Soccer and library reminders.",
            "events": [], "action_items": [],
            "schedule_changes": [], "items_to_bring": [],
            "coming_up": [],
            "source_groups": [{
                "source_ref": source_refs[0],
                "events": [{
                    "title": "Soccer practice", "date": "2026-09-15",
                    "time": "4:00 PM", "child": "Maya",
                    "source_evidence": {"identity": "soccer practice",
                                        "date": "Tuesday", "time": "4 PM"},
                }], "action_items": [],
            }, {
                "source_ref": source_refs[1], "events": [],
                "action_items": [{
                    "task": "Return library book", "deadline": "2026-09-18",
                    "child": "Maya",
                    "source_evidence": {"identity": "library book",
                                        "date": "Friday"},
                }],
            }, {
                "source_ref": source_refs[2], "events": [], "action_items": [],
            }],
            "new_context_proposals": [{
                "response_ref": "pickup-policy",
                "reason": "Remember this pickup policy.",
                "fields": {"instructions":
                           "Aunt May picks up Maya at side door."},
                "source_email_id": "mail-context",
                "source_mailbox_user_id": "mailbox-a",
                "source_timestamp": "2026-09-15 08:00:00",
                "evidence_quote": "Aunt May picks up Maya at side door.",
                "field_quotes": {"instructions":
                                 "Aunt May picks up Maya at side door."},
            }],
        }

    try:
        result = run_offline_replay(
            fixture, task_root=root, provider_factory=provider_factory,
            _portable_root=True)
        day1 = result["arms"]["memory"]["days"]["2026-09-15"]
        day2 = result["arms"]["memory"]["days"]["2026-09-16"]
        rows = day1["persistence"]["after"]["rows"]
        event = rows["pending_events"][0]
        action = rows["action_items"][0]
        applied = day1["memory"]["applied"]
        expected.update({
            "event_persisted": len(rows["pending_events"]) == 1,
            "action_persisted": len(rows["action_items"]) == 1,
            "context_admitted": any(item.get("action") == "create"
                                     for item in applied),
            "event_source_bound": event.get("source_email_id") == "mail-event",
            "action_source_bound": action.get("source_email_id") == "mail-action",
            "context_source_bound": any(item.get("source_email_id") ==
                                         "mail-context" for item in applied),
            "source_accounting_complete": (
                day1["parsed"]["_memory_source_accounting"]["incomplete"]
                is False),
            "no_unaccounted": not day1["memory"].get("unaccounted") and
                              not day2["memory"].get("unaccounted"),
            "no_duplicate_operational_rows": (
                day2["persistence"]["after"]["counts"]["pending_events"] == 1
                and day2["persistence"]["after"]["counts"]["action_items"] == 1),
            "deadline_exact": action.get("deadline", "")[:10] == "2026-09-18",
        })
        score = sum(expected.values()) / len(expected)
        assert score >= 0.90, {"score": score, "facts": expected}
        assert result["arms"]["memory"]["external_effects"] == {
            "customer_db": False, "provider": False, "delivery": False,
        }
    finally:
        _cleanup_replay(root)


def test_replay_has_aggregate_incomplete_verdict_for_missing_day_coverage():
    root = _task_root()
    try:
        result = run_offline_replay(
            _fixture(), task_root=root, _portable_root=True)
        assert result["complete"] is False
        assert result["arms"]["baseline"]["complete"] is False
        assert result["incomplete_reasons"]
    finally:
        _cleanup_replay(root)


def test_fail_soft_missing_operational_row_is_not_reported_complete(monkeypatch):
    import database

    original = database.Database.add_pending_event
    original_control = getattr(database.Database, "persist_digest_control_row", None)

    def drop_event(self, *args, **kwargs):
        raise RuntimeError("injected row failure")

    monkeypatch.setattr(database.Database, "add_pending_event", drop_event)
    if original_control is not None:
        monkeypatch.setattr(database.Database, "persist_digest_control_row",
                             lambda *_args, **_kwargs: None)
    root = _task_root()
    try:
        result = run_offline_replay(
            _fixture(), task_root=root, _portable_root=True)
        day = result["arms"]["baseline"]["days"]["2026-09-15"]
        assert day["persistence"]["completed"] is False
        assert day["persistence"]["missing_rows"]
        assert day["memory"]["incomplete"] is True
    finally:
        monkeypatch.setattr(database.Database, "add_pending_event", original)
        if original_control is not None:
            monkeypatch.setattr(database.Database, "persist_digest_control_row",
                                 original_control)
        _cleanup_replay(root)


def test_day_two_memory_prompt_carries_a_valid_remembered_context():
    root = _task_root()
    fixture = _fixture()
    fixture["days"][0]["sources"][0]["body"] = (
        "Pickup policy: Aunt Maya may pick up Maya at the side door.")
    day1 = _payload()
    day1["events"][0]["source_quote"] = fixture["days"][0]["sources"][0]["body"]
    day1["new_context_proposals"] = [{
        "response_ref": "pickup",
        "reason": "Remember this pickup policy.",
        "fields": {"context_type": "pickup",
                    "instructions": "Aunt Maya may pick up Maya at the side door."},
        "source_email_id": "mail-1",
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-15 08:00:00",
        "evidence_quote": fixture["days"][0]["sources"][0]["body"],
        "field_quotes": {"instructions": fixture["days"][0]["sources"][0]["body"]},
    }]
    fixture["writer_payloads"] = {"memory": {"2026-09-15": day1,
                                               "2026-09-16": _payload("2026-09-16")}}
    try:
        result = run_offline_replay(
            fixture, task_root=root, _portable_root=True)
        memory = result["arms"]["memory"]
        day1_memory = memory["days"]["2026-09-15"]["memory"]
        assert any(item["action"] == "create" for item in day1_memory["applied"])
        assert not any(item["reason"] == "unsupported_ownership"
                       for item in day1_memory["rejected"])
        day2_calls = [call for call in memory["provider_calls"]
                      if "Wednesday, September 16" in call["messages"][0]["content"]]
        assert day2_calls
        assert "Aunt Maya may pick up Maya" in day2_calls[0]["messages"][0]["content"]
    finally:
        _cleanup_replay(root)


def test_persistence_failure_keeps_evidence_artifacts_and_marks_incomplete(monkeypatch):
    import oneshot_digest

    def fail_persist(*_args, **_kwargs):
        raise RuntimeError("injected local persistence failure")

    monkeypatch.setattr(oneshot_digest, "persist_one_brain_letter", fail_persist)
    root = _task_root()
    try:
        result = run_offline_replay(
            _fixture(), task_root=root, _portable_root=True)
        day = result["arms"]["baseline"]["days"]["2026-09-15"]
        assert day["persistence"]["attempted"] is True
        assert day["persistence"]["completed"] is False
        assert "injected local persistence failure" in day["persistence"]["error"]
        assert day["memory"]["incomplete"] is True
        assert "2026-09-15-parsed.json" in day["artifact_files"]
        assert "2026-09-15-persistence.json" in day["artifact_files"]
        assert "2026-09-15-evidence.json" in day["artifact_files"]
        assert day["evidence"]["phase"]["persistence"] == "failed"
    finally:
        _cleanup_replay(root)


def test_replaying_same_frozen_fixture_in_fresh_arms_is_deterministic():
    first_root = _task_root()
    second_root = _task_root()
    fixture = _fixture()
    try:
        first = run_offline_replay(
            fixture, task_root=first_root, _portable_root=True)
        second = run_offline_replay(
            fixture, task_root=second_root, _portable_root=True)
        for arm_name in ("baseline", "memory"):
            first_arm = first["arms"][arm_name]
            second_arm = second["arms"][arm_name]
            assert len(first_arm["provider_calls"]) == len(second_arm["provider_calls"])
            for day in first["days"]:
                first_day = first_arm["days"][day]
                second_day = second_arm["days"][day]
                assert first_day["evidence"]["source_hash"] == second_day["evidence"]["source_hash"]
                assert _semantic_operational(first_day["persistence"]["after"]) == \
                    _semantic_operational(second_day["persistence"]["after"])
                assert first_day["memory"]["incomplete"] == second_day["memory"]["incomplete"]
    finally:
        _cleanup_replay(first_root)
        _cleanup_replay(second_root)
