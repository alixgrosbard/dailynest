import json
import shutil
import uuid
from pathlib import Path

import pytest

from current_engine_memory_rehearsal import isolated_rehearsal
from current_engine_memory_replay import run_offline_replay


def _semantic_operational(snapshot):
    details = {}
    for table, rows in snapshot["rows"].items():
        details[table] = [
            {key: value for key, value in row.items()
             if key not in {"event_id", "item_id", "id"}}
            for row in rows
        ]
    return {"counts": snapshot["counts"], "rows": details}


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
            {"as_of": "2026-09-16", "sources": day2_sources or []},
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


def test_two_arm_offline_replay_persists_operational_state_and_artifacts():
    root = Path("/private/tmp") / f"dailynest-5a-test-{uuid.uuid4().hex}"
    fixture = _fixture()
    try:
        result = run_offline_replay(fixture, task_root=root, model="test-model")
        assert result["mode"] == "offline_provider_double"
        assert result["quality_grade"] == "not_measured"
        assert result["integration"]["context_only"] == "pending_4g3"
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
        shutil.rmtree(root, ignore_errors=True)


def test_typed_event_update_is_rejected_before_operational_persistence():
    root = Path("/private/tmp") / f"dailynest-5a-test-{uuid.uuid4().hex}"
    fixture = _fixture(writer_payloads={"memory": {"2026-09-15": _payload(typed_event=True)}})
    try:
        result = run_offline_replay(fixture, task_root=root, model="test-model")
        day = result["arms"]["memory"]["days"]["2026-09-15"]
        assert day["persistence"]["attempted"] is False
        assert day["memory"]["incomplete"] is True
        assert any(item["reason"] == "unsupported_ownership"
                   for item in day["memory"]["rejected"])
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_rehearsal_records_blocked_attempts_even_when_inner_caller_swallows():
    root = Path("/private/tmp") / f"dailynest-5a-test-{uuid.uuid4().hex}"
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
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_replay_rejects_non_task_owned_root():
    with pytest.raises(ValueError, match="task-owned"):
        run_offline_replay(_fixture(), task_root=Path("/tmp/not-dailynest"))


def test_day_two_memory_prompt_carries_a_valid_remembered_context():
    root = Path("/private/tmp") / f"dailynest-5a-test-{uuid.uuid4().hex}"
    fixture = _fixture()
    fixture["days"][0]["sources"][0]["body"] = (
        "Pickup policy: Aunt Maya may pick up Maya at the side door.")
    day1 = _payload()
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
        result = run_offline_replay(fixture, task_root=root)
        memory = result["arms"]["memory"]
        assert memory["days"]["2026-09-15"]["memory"]["incomplete"] is False
        day2_calls = [call for call in memory["provider_calls"]
                      if "Wednesday, September 16" in call["messages"][0]["content"]]
        assert day2_calls
        assert "Aunt Maya may pick up Maya" in day2_calls[0]["messages"][0]["content"]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_persistence_failure_keeps_evidence_artifacts_and_marks_incomplete(monkeypatch):
    import oneshot_digest

    def fail_persist(*_args, **_kwargs):
        raise RuntimeError("injected local persistence failure")

    monkeypatch.setattr(oneshot_digest, "persist_one_brain_letter", fail_persist)
    root = Path("/private/tmp") / f"dailynest-5a-test-{uuid.uuid4().hex}"
    try:
        result = run_offline_replay(_fixture(), task_root=root)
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
        shutil.rmtree(root, ignore_errors=True)


def test_replaying_same_frozen_fixture_in_fresh_arms_is_deterministic():
    first_root = Path("/private/tmp") / f"dailynest-5a-test-{uuid.uuid4().hex}"
    second_root = Path("/private/tmp") / f"dailynest-5a-test-{uuid.uuid4().hex}"
    fixture = _fixture()
    try:
        first = run_offline_replay(fixture, task_root=first_root)
        second = run_offline_replay(fixture, task_root=second_root)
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
        shutil.rmtree(first_root, ignore_errors=True)
        shutil.rmtree(second_root, ignore_errors=True)
