"""Independent current-engine source-admission/restart regressions.

These tests deliberately use the real SQLite ``Database`` and ``Checkpoints``
APIs.  The writer callback is the only normal seam, except for the provider
mock used by the real ``oneshot_digest._brief_daily`` normalization boundary.
"""

import copy
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

import briefing_memory_restart as restart
from briefing_checkpoints import (
    CheckpointContext,
    Checkpoints,
    FrozenCheckpointError,
    LeaseLostError,
)
from database import Database


DAY = "2026-09-15"
DAY2 = "2026-09-16"


def _source(*, gmail_id="pickup-mail", mailbox="mailbox-a",
            stamp="2026-09-13 09:00:00",
            body="Pickup policy: Aunt Maya may pick up Jack at side door"):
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
        "fields": {
            "context_type": "pickup",
            "instructions": instruction or source["body"],
        },
        "source_email_id": source["gmail_id"],
        "source_mailbox_user_id": source["source_mailbox_user_id"],
        "source_timestamp": source["source_timestamp"],
        "evidence_quote": source["body"],
        "field_quotes": {"instructions": source["body"]},
    }


def _claim(db, user_id, slot, *, store=None, worker="worker"):
    user = db.get_user(user_id)
    store = store or Checkpoints(str(db.db_path), enabled=True,
                                 lease_seconds=3600)
    claim = store.claim(
        user["household_id"], slot, "daily", 1, worker,
        input_manifest={"source": "pickup-mail"},
        pipeline_version="briefing-pipeline-v1",
    )
    assert claim.acquired
    return store, CheckpointContext(store, claim.build_id, claim.lease_token)


def _fixture(tmp_path, *, store=None):
    db = Database(db_path=str(tmp_path / "memory.db"))
    user_id = db.create_user("source-regressions@example.com",
                             "source-regressions-google")
    store, context = _claim(
        db, user_id, f"{DAY}T07:00:00-04:00", store=store)
    return db, user_id, store, context


def _writer_for(source, proposals, *, calls=None):
    def writer(_snapshot, _sources):
        if calls is not None:
            calls.append(True)
        return {
            "summary": "Pickup is covered.",
            "events": [],
            "action_items": [],
            "_memory_new_context_proposals": copy.deepcopy(proposals),
        }
    return writer


def _count(db_path, table, user_id):
    with sqlite3.connect(db_path) as conn:
        return conn.execute(
            f"SELECT COUNT(*) FROM {table} WHERE user_id=?", (user_id,)
        ).fetchone()[0]


def _checkpoint(db_path, stage_key, build_id=None):
    with sqlite3.connect(db_path) as conn:
        if build_id is None:
            row = conn.execute(
                "SELECT input_digest, schema_version, payload, checksum "
                "FROM briefing_checkpoints WHERE stage_key=?", (stage_key,)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT input_digest, schema_version, payload, checksum "
                "FROM briefing_checkpoints WHERE build_id=? AND stage_key=?",
                (build_id, stage_key),
            ).fetchone()
    assert row is not None
    return row


def _rewrite_checkpoint(db_path, stage_key, mutate):
    old_digest, old_schema, payload_text, _old_checksum = _checkpoint(
        db_path, stage_key)
    payload = json.loads(payload_text)
    updated = mutate(payload)
    updated_text = json.dumps(updated, sort_keys=True, separators=(",", ":"),
                              ensure_ascii=False)
    checksum = hashlib.sha256(updated_text.encode("utf-8")).hexdigest()
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "UPDATE briefing_checkpoints SET payload=?, checksum=? "
            "WHERE stage_key=?",
            (updated_text, checksum, stage_key),
        )
    return old_digest, old_schema


def _forbidden_writer(*_args):
    raise AssertionError("writer/provider was called after durable state existed")


def test_known_source_malformed_sibling_does_not_block_valid_sibling(tmp_path):
    db, user_id, _store, context = _fixture(tmp_path)
    source = _source()
    malformed = _proposal(source, ref="malformed", instruction="Call Jordan")
    malformed["evidence_quote"] = "not present"
    malformed["field_quotes"] = {"instructions": "not present"}
    result = restart.run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"},
        _writer_for(source, [_proposal(source, ref="valid"), malformed]),
        acceptance_time="2026-09-15 12:00:00",
    )
    assert len(result["memory"]["applied"]) == 1
    assert result["memory"]["incomplete"] is True
    assert any(item.get("reason") == "source_quote_not_found"
               for item in result["memory"]["rejected"])
    assert _count(db.db_path, "briefing_context_facts", user_id) == 1


def test_partial_source_evidence_preserves_verified_fragment_and_warns(tmp_path):
    db, user_id, _store, context = _fixture(tmp_path)
    source = _source(
        body=("Morgan Vale picks up Casey every Tuesday. Route attendance "
              "questions to the main office and health questions to the nurse."))
    proposal = _proposal(source, ref="partial", instruction=(
        "Morgan Vale picks up Casey every Tuesday; route attendance questions "
        "to the main office and health questions to the nurse."))
    proposal["field_quotes"] = {
        "instructions": "picks up Casey every Tuesday."
    }
    valid = _proposal(source, ref="valid", instruction=source["body"])
    result = restart.run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"},
        _writer_for(source, [proposal, valid]),
        acceptance_time="2026-09-15 12:00:00",
    )
    assert result["memory"]["incomplete"] is True
    assert len(result["memory"]["applied"]) == 2
    assert result["memory"]["evidence_complete"] is False
    assert result["memory"]["evidence_partial"][0]["response_ref"] == "partial"
    assert any(item.get("reason") == "partial_source_evidence"
               for item in result["memory"]["rejected"])
    assert _count(db.db_path, "briefing_context_facts", user_id) == 2
    assert _count(db.db_path, "briefing_memory_source_admissions", user_id) == 1
    with sqlite3.connect(db.db_path) as conn:
        fields = [row[0] for row in conn.execute(
            "SELECT accepted_fields_json FROM briefing_context_facts WHERE user_id=?",
            (user_id,)).fetchall()]
        instruction_values = sorted(
            json.loads(value)["instructions"] for value in fields)
        assert instruction_values == sorted([
            source["body"], "picks up Casey every Tuesday."])
        assert conn.execute(
            "SELECT state FROM briefing_memory_source_admissions WHERE user_id=?",
            (user_id,)).fetchone()[0] == "complete"
    retry = restart.run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"},
        _writer_for(source, [proposal, valid]),
        acceptance_time="2026-09-15 12:00:00",
    )
    assert len(retry["memory"]["applied"]) == 0
    assert len(retry["memory"]["reused"]) == 2
    assert retry["memory"]["evidence_complete"] is False
    assert retry["memory"]["evidence_partial"]
    assert retry["memory"]["incomplete"] is True
    assert _count(db.db_path, "briefing_context_facts", user_id) == 2


def test_saved_evidence_flags_reject_contradiction_and_allow_legacy_payload():
    from briefing_memory_restart import _validate_saved_application

    base = {"decisions": [], "rejected": [], "unaccounted": [],
            "reviewed_refs": [], "incomplete": False}
    _validate_saved_application(dict(base))
    _validate_saved_application(dict(base, evidence_partial=[], evidence_complete=True))
    with pytest.raises(restart.FrozenCheckpointError, match="evidence accounting"):
        _validate_saved_application(dict(
            base, evidence_partial=[{"response_ref": "synthetic"}],
            evidence_complete=True))
    with pytest.raises(restart.FrozenCheckpointError, match="evidence accounting"):
        _validate_saved_application(dict(
            base, evidence_partial=[{"response_ref": "synthetic"}]))
    with pytest.raises(restart.FrozenCheckpointError, match="evidence accounting"):
        _validate_saved_application(dict(
            base, evidence_complete=False))
    with pytest.raises(restart.FrozenCheckpointError, match="evidence accounting"):
        _validate_saved_application(dict(
            base, evidence_partial="bad", evidence_complete=False))


def test_crash_after_source_freeze_reuses_canonical_ids_when_writer_changes(
        tmp_path, monkeypatch):
    db, user_id, _store, context = _fixture(tmp_path)
    source = _source(body=(
        "Pickup policy: Aunt Maya may pick up Jack at side door. "
        "Maya is authorized."))
    canonical = _proposal(source, ref="pickup",
                          instruction=source["body"])
    calls = []
    original_freeze = CheckpointContext.freeze_many

    def crash_before_response(self, entries):
        if entries[0][0] == restart.RESPONSE_STAGE:
            raise RuntimeError("crash after source admission freeze")
        return original_freeze(self, entries)

    monkeypatch.setattr(CheckpointContext, "freeze_many", crash_before_response)
    with pytest.raises(RuntimeError, match="source admission freeze"):
        restart.run_memory_stage(
            db, context, user_id, DAY, [source], {"provider": "test"},
            _writer_for(source, [canonical], calls=calls),
            acceptance_time="2026-09-15 12:00:00",
        )
    monkeypatch.setattr(CheckpointContext, "freeze_many", original_freeze)

    with sqlite3.connect(db.db_path) as conn:
        frozen_row = conn.execute(
            "SELECT manifest_json, accepted_at "
            "FROM briefing_memory_source_admissions WHERE user_id=?",
            (user_id,),
        ).fetchone()
        frozen_manifest = json.loads(frozen_row[0])
        frozen_decision = frozen_manifest["decisions"][0]
        assert frozen_decision["context_id"]
        assert frozen_decision["decision_key"]
        assert frozen_row[1] == "2026-09-15 12:00:00"
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_source_admissions "
            "WHERE user_id=?", (user_id,)
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_checkpoints WHERE build_id=? "
            "AND stage_key=?", (context.build_id, restart.RESPONSE_STAGE)
        ).fetchone()[0] == 0

    changed = _proposal(
        source, ref="new-candidate", instruction="Maya is authorized.")
    result = restart.run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"},
        _writer_for(source, [changed], calls=calls),
        acceptance_time="2026-09-15 13:00:00",
    )
    assert len(calls) == 2
    assert len(result["memory"]["applied"]) == 1
    applied = result["memory"]["applied"][0]
    assert applied["context_id"] == frozen_decision["context_id"]
    assert applied["decision_key"] == frozen_decision["decision_key"]
    assert any(item.get("reason") == "source_admission_candidate_differs"
               for item in result["memory"]["rejected"])
    assert _count(db.db_path, "briefing_context_facts", user_id) == 1
    with sqlite3.connect(db.db_path) as conn:
        row = conn.execute(
            "SELECT original_build_id, accepted_at, state "
            "FROM briefing_memory_source_admissions WHERE user_id=?",
            (user_id,),
        ).fetchone()
    assert row == (context.build_id, "2026-09-15 12:00:00", "complete")


def test_terminal_checkpoint_cleanup_preserves_pending_sibling_recovery(
        tmp_path, monkeypatch):
    db, user_id, store, context = _fixture(tmp_path)
    source = _source()
    proposals = [_proposal(source, ref="first"),
                 _proposal(source, scope="scope-b", ref="second")]
    original_apply = restart._apply_admission_one
    calls = []

    def fail_second(*args, **kwargs):
        calls.append(True)
        if len(calls) == 2:
            raise RuntimeError("crash after first sibling receipt")
        return original_apply(*args, **kwargs)

    monkeypatch.setattr(restart, "_apply_admission_one", fail_second)
    with pytest.raises(RuntimeError, match="first sibling"):
        restart.run_memory_stage(
            db, context, user_id, DAY, [source], {"provider": "test"},
            _writer_for(source, proposals),
            acceptance_time="2026-09-15 12:00:00",
        )
    monkeypatch.setattr(restart, "_apply_admission_one", original_apply)

    # A real summary checkpoint is included so cleanup proves all three
    # private stages disappear, while the admission table is independent.
    context.save(restart.SUMMARY_STAGE, {"cleanup": True}, {"partial": True})
    store.finish(context.build_id, context.lease_token, "failed")
    assert store.cleanup_terminal(older_than_seconds=0) == 1
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_checkpoints WHERE build_id=?",
            (context.build_id,),
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE build_id=?",
            (context.build_id,),
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT state FROM briefing_memory_source_admissions "
            "WHERE user_id=?", (user_id,)
        ).fetchone()[0] == "pending"

    _next_store, next_context = _claim(
        db, user_id, "2026-09-16T07:00:00-04:00", worker="recovery-worker")
    result = restart.run_memory_stage(
        db, next_context, user_id, DAY2, [source], {"provider": "test"},
        _writer_for(source, []), acceptance_time="2026-09-16 12:00:00")
    assert len(result["memory"]["recovery"]["reused"]) == 1
    assert len(result["memory"]["recovery"]["applied"]) == 1
    assert _count(db.db_path, "briefing_context_facts", user_id) == 2
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT state FROM briefing_memory_source_admissions "
            "WHERE user_id=?", (user_id,)
        ).fetchone()[0] == "complete"
    assert result["memory"]["incomplete"] is True


def test_completed_historic_admission_absent_on_no_mail_day_is_not_recovery(
        tmp_path):
    db, user_id, _store, context = _fixture(tmp_path)
    source = _source()
    first = restart.run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"},
        _writer_for(source, [_proposal(source)]),
        acceptance_time="2026-09-15 12:00:00")
    assert first["memory"]["incomplete"] is False

    _next_store, next_context = _claim(
        db, user_id, "2026-09-16T07:00:00-04:00", worker="next-worker")
    calls = []
    result = restart.run_memory_stage(
        db, next_context, user_id, DAY2, [], {"provider": "test"},
        _writer_for(source, [], calls=calls),
        acceptance_time="2026-09-16 12:00:00")
    assert calls == [True]
    assert result["memory"]["recovery"]["applied"] == []
    assert result["memory"]["recovery"]["reused"] == []
    assert result["memory"]["recovery"]["unresolved"] == []
    # The writer did not review the existing fact, so an incomplete build is
    # acceptable and visible.  The completed historic admission itself must
    # not be mislabeled as unresolved recovery.
    assert result["memory"]["incomplete"] is True
    assert not any(item.get("reason") == "source_not_current"
                   for item in result["memory"]["recovery"]["unresolved"])


def test_parent_hide_and_newer_update_survive_old_admission_replay(tmp_path):
    db, user_id, _store, context = _fixture(tmp_path)
    source = _source()
    first = restart.run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"},
        _writer_for(source, [_proposal(source)]),
        acceptance_time="2026-09-15 12:00:00")
    old_fact = db.get_briefing_memory_snapshot(user_id, DAY)["facts"][0]
    context_id = old_fact["item_id"]
    newer = _source(
        stamp="2026-09-14 09:00:00",
        body="Pickup policy: Aunt Maya may pick up Jack at front door")
    latest_snapshot = db.get_briefing_memory_snapshot(user_id, DAY)
    latest = latest_snapshot["facts"][0]
    update = {
        "kind": "context", "action": "update", "memory_ref": latest["memory_ref"],
        "item_id": context_id, "revision": latest["revision"],
        "decision_key": "legitimate-newer-update",
        "reason": "A newer policy is confirmed.",
        "fields": {"instructions": newer["body"]},
        "source_email_id": newer["gmail_id"],
        "source_mailbox_user_id": newer["source_mailbox_user_id"],
        "source_timestamp": newer["source_timestamp"],
        "evidence_quote": newer["body"],
        "field_quotes": {"instructions": newer["body"]},
    }
    update_result = db.apply_memory_decisions(
        user_id, latest_snapshot, [update], [newer], "newer-build",
        acceptance_time="2026-09-15 13:00:00")
    assert update_result["applied"]
    assert db.hide_briefing_context(
        user_id, context_id, decision_id="parent-hide",
        applied_at="2026-09-15 13:30:00")["applied"]

    result = restart.run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"},
        _forbidden_writer, acceptance_time="2026-09-16 12:00:00")
    assert result["memory"]["recovery"]["unresolved"] == []
    fact = next(item for item in db.get_briefing_memory_snapshot(
        user_id, DAY)["facts"] if item["item_id"] == context_id)
    assert fact["fields"]["instructions"] == newer["body"]
    assert fact["revision"] == 2
    assert fact["status"] == "hidden"


def test_checksum_valid_admission_corruption_rejects_before_writer(tmp_path):
    db, user_id, _store, context = _fixture(tmp_path)
    source = _source()
    restart.run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"},
        _writer_for(source, [_proposal(source)]),
        acceptance_time="2026-09-15 12:00:00")
    with sqlite3.connect(db.db_path) as conn:
        row = conn.execute(
            "SELECT manifest_json FROM briefing_memory_source_admissions "
            "WHERE user_id=?", (user_id,)).fetchone()
        manifest = json.loads(row[0])
        manifest["decisions"][0]["context_id"] = "forged-context"
        manifest_text = json.dumps(manifest, sort_keys=True,
                                   separators=(",", ":"))
        digest = hashlib.sha256(manifest_text.encode("utf-8")).hexdigest()
        conn.execute(
            "UPDATE briefing_memory_source_admissions SET manifest_json=?, "
            "manifest_checksum=?, manifest_digest=? WHERE user_id=?",
            (manifest_text, digest, digest, user_id),
        )
    calls = []
    _next_store, next_context = _claim(
        db, user_id, "2026-09-16T07:00:00-04:00", worker="guard-worker")
    with pytest.raises((FrozenCheckpointError, ValueError), match="receipt|admission|invalid"):
        restart.run_memory_stage(
            db, next_context, user_id, DAY2, [source], {"provider": "test"},
            _writer_for(source, [], calls=calls),
            acceptance_time="2026-09-16 12:00:00")
    assert calls == []
    assert _count(db.db_path, "briefing_context_facts", user_id) == 1


def test_incompatible_legacy_saved_response_rejects_before_writer(tmp_path,
                                                                   monkeypatch):
    db, user_id, _store, context = _fixture(tmp_path)
    source = _source()
    original_apply = restart._apply_admission_one

    def stop_after_response(*_args, **_kwargs):
        raise RuntimeError("stop after response freeze")

    monkeypatch.setattr(restart, "_apply_admission_one", stop_after_response)
    with pytest.raises(RuntimeError, match="response freeze"):
        restart.run_memory_stage(
            db, context, user_id, DAY, [source], {"provider": "test"},
            _writer_for(source, [_proposal(source)]),
            acceptance_time="2026-09-15 12:00:00")
    monkeypatch.setattr(restart, "_apply_admission_one", original_apply)
    _rewrite_checkpoint(
        db.db_path, restart.RESPONSE_STAGE,
        lambda payload: dict(
            payload,
            application=dict(payload["application"],
                             application_version=1),
        ),
    )
    calls = []
    with pytest.raises(FrozenCheckpointError, match="predates|admission"):
        restart.run_memory_stage(
            db, context, user_id, DAY, [source], {"provider": "test"},
            _writer_for(source, [], calls=calls),
            acceptance_time="2026-09-15 13:00:00")
    assert calls == []
    assert _count(db.db_path, "briefing_context_facts", user_id) == 0


@pytest.mark.parametrize("change", [
    {"source_timestamp": "2026-09-14 09:00:00"},
    {"source_mailbox_user_id": "mailbox-b"},
    {"body": "Pickup policy: Aunt Maya may pick up Jack at front door"},
])
def test_source_clock_body_or_mailbox_change_never_text_merges(change, tmp_path):
    db, user_id, _store, context = _fixture(tmp_path)
    original = _source()
    first = restart.run_memory_stage(
        db, context, user_id, DAY, [original], {"provider": "test"},
        _writer_for(original, [_proposal(original)]),
        acceptance_time="2026-09-15 12:00:00")
    original_id = first["memory"]["applied"][0]["context_id"]
    changed = _source()
    changed.update(change)
    _next_store, next_context = _claim(
        db, user_id, "2026-09-16T07:00:00-04:00", worker="new-source-worker")
    result = restart.run_memory_stage(
        db, next_context, user_id, DAY2, [changed], {"provider": "test"},
        _writer_for(changed, [_proposal(changed)]),
        acceptance_time="2026-09-16 12:00:00")
    assert len(result["memory"]["applied"]) == 1
    assert result["memory"]["applied"][0]["context_id"] != original_id
    assert _count(db.db_path, "briefing_context_facts", user_id) == 2


def test_ambiguous_current_source_identity_rejects_before_writer(tmp_path):
    db, user_id, _store, context = _fixture(tmp_path)
    sources = [_source(stamp="2026-09-13 09:00:00"),
               _source(stamp="2026-09-14 09:00:00")]
    calls = []
    with pytest.raises(FrozenCheckpointError, match="ambiguous"):
        restart.run_memory_stage(
            db, context, user_id, DAY, sources, {"provider": "test"},
            _writer_for(sources[0], [_proposal(sources[0])], calls=calls),
            acceptance_time="2026-09-15 12:00:00",
        )
    assert calls == []
    assert _count(db.db_path, "briefing_memory_source_admissions", user_id) == 0
    assert _count(db.db_path, "briefing_context_facts", user_id) == 0


def test_real_brief_daily_unknown_malformed_sibling_blocks_valid_admission(
        tmp_path):
    import oneshot_digest

    db, user_id, _store, context = _fixture(tmp_path)
    source = _source()
    user = db.get_user(user_id)
    client = MagicMock()

    class Response:
        def __init__(self, text):
            self.content = [type("Block", (), {"text": text})()]

    client.messages.create.return_value = Response(json.dumps({
        "summary": "Pickup is covered.", "events": [], "action_items": [],
        "new_context_proposals": [
            {
                "response_ref": "valid",
                "reason": "Remember pickup.",
                "fields": {"context_type": "pickup",
                           "instructions": source["body"]},
                "source_email_id": source["gmail_id"],
                "source_mailbox_user_id": source["source_mailbox_user_id"],
                "source_timestamp": source["source_timestamp"],
                "evidence_quote": source["body"],
                "field_quotes": {"instructions": source["body"]},
            },
            {
                "response_ref": "malformed-unknown",
                "reason": "Malformed unknown proposal.",
                # This is a malformed source admission, but not a malformed
                # provider container.  It must still block the valid sibling
                # because its exact source identity is not current.
                "fields": {"context_type": "pickup",
                           "instructions": "Call Jordan"},
                "source_email_id": "unknown-mail",
                "source_mailbox_user_id": source["source_mailbox_user_id"],
                "source_timestamp": source["source_timestamp"],
                "evidence_quote": "not present",
                "field_quotes": {"instructions": "not present"},
            },
        ],
    }))

    def actual_writer(snapshot, frozen_sources):
        parsed, _response, _data, used_lean = oneshot_digest._brief_daily(
            user, [], frozen_sources, DAY, client, "model", user_id, "",
            "source-restart.regression", one_brain=True,
            memory_snapshot=snapshot)
        assert used_lean is False
        return parsed

    result = restart.run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"},
        actual_writer, acceptance_time="2026-09-15 12:00:00")
    assert client.messages.create.call_count == 1
    assert result["parsed"]["summary"] == "Pickup is covered."
    assert result["memory"]["applied"] == []
    assert result["memory"]["incomplete"] is True
    assert any(item.get("source_status") == "unknown" for item in
               result["memory"]["rejected"])
    assert _count(db.db_path, "briefing_context_facts", user_id) == 0
    assert _count(db.db_path, "briefing_memory_source_admissions", user_id) == 0


class _ExpireAfterSecondInsertCheckpoints(Checkpoints):
    def __init__(self, db_path, clock):
        super().__init__(db_path, enabled=True, lease_seconds=30, clock=clock)
        self.clock = clock
        self.inserts = 0

    def _connect(self):
        conn = super()._connect()

        def expire_after_second_insert():
            self.inserts += 1
            if self.inserts == 2:
                self.clock.value += timedelta(seconds=60)
            return 0

        conn.create_function("dn_expire_after_second_insert", 0,
                             expire_after_second_insert)
        return conn


class _MutableClock:
    def __init__(self):
        self.value = datetime(2026, 9, 15, 16, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.value


def test_lease_expiry_after_second_mutation_rolls_back_only_second_sibling(
        tmp_path):
    clock = _MutableClock()
    store = _ExpireAfterSecondInsertCheckpoints(str(tmp_path / "memory.db"),
                                                clock)
    db, user_id, _ignored_store, context = _fixture(tmp_path, store=store)
    source = _source()
    with sqlite3.connect(db.db_path) as conn:
        conn.execute(
            "CREATE TRIGGER expire_after_second_context_insert "
            "AFTER INSERT ON briefing_context_facts BEGIN "
            "SELECT dn_expire_after_second_insert(); END"
        )
    with pytest.raises(LeaseLostError):
        restart.run_memory_stage(
            db, context, user_id, DAY, [source], {"provider": "test"},
            _writer_for(source, [
                _proposal(source, ref="first"),
                _proposal(source, scope="scope-b", ref="second"),
            ]),
            acceptance_time="2026-09-15 12:00:00")
    assert _count(db.db_path, "briefing_context_facts", user_id) == 1
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts "
            "WHERE build_id=?", (context.build_id,)
        ).fetchone()[0] == 1
        admission = conn.execute(
            "SELECT state FROM briefing_memory_source_admissions "
            "WHERE user_id=?", (user_id,)
        ).fetchone()
    assert admission == ("pending",)
