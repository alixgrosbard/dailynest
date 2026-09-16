import hashlib
import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from briefing_checkpoints import CheckpointContext, Checkpoints, FrozenCheckpointError
from briefing_memory_restart import run_memory_stage
from database import Database


DAY = "2026-09-15"
DAY2 = "2026-09-16"


def _source(stamp="2026-09-13 09:00:00", gmail_id="pickup-mail",
            mailbox="mailbox-a", body="Pickup policy: Aunt Maya may pick up Jack at side door"):
    return {
        "gmail_id": gmail_id,
        "source_mailbox_user_id": mailbox,
        "source_timestamp": stamp,
        "subject": "Pickup policy",
        "body": body,
    }


def _proposal(source, ref="pickup", scope="scope-a"):
    return {
        "_memory_response_scope": scope,
        "response_ref": ref,
        "reason": "Remember this source-backed pickup instruction.",
        "fields": {"context_type": "pickup", "instructions": source["body"]},
        "source_email_id": source["gmail_id"],
        "source_mailbox_user_id": source["source_mailbox_user_id"],
        "source_timestamp": source["source_timestamp"],
        "evidence_quote": source["body"],
        "field_quotes": {"instructions": source["body"]},
    }


def _build(tmp_path, user_id, slot):
    db = Database(db_path=str(tmp_path / "memory.db"))
    user = db.get_user(user_id)
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    claim = store.claim(
        user["household_id"], slot, "daily", 1, "worker",
        input_manifest={"source": "pickup-mail"},
        pipeline_version="briefing-pipeline-v1")
    assert claim.acquired
    return db, CheckpointContext(store, claim.build_id, claim.lease_token)


def _writer(source, called=None):
    def write(_snapshot, _sources):
        if called is not None:
            called.append(True)
        return {
            "summary": "Pickup is covered.", "events": [], "action_items": [],
            "_memory_new_context_proposals": [_proposal(source)],
        }
    return write


def _writer_for(source, proposals):
    def write(_snapshot, _sources):
        return {
            "summary": "Pickup is covered.", "events": [], "action_items": [],
            "_memory_new_context_proposals": [
                _proposal(source, ref=ref) for ref in proposals
            ],
        }
    return write


def test_identical_source_across_daily_builds_reuses_original_admission(tmp_path):
    db = Database(db_path=str(tmp_path / "memory.db"))
    user_id = db.create_user("source-restart@example.com", "source-restart-google")
    source = _source()
    first_db, first = _build(tmp_path, user_id, "2026-09-15T07:00:00-04:00")
    first_result = run_memory_stage(
        first_db, first, user_id, DAY, [source], {"provider": "test"},
        _writer(source), acceptance_time="2026-09-15 12:00:00")
    original_id = first_result["memory"]["applied"][0]["context_id"]
    with sqlite3.connect(db.db_path) as conn:
        original_receipt = conn.execute(
            "SELECT build_id, decision_key, created_at FROM briefing_memory_receipts "
            "WHERE user_id=?", (user_id,)).fetchone()
    second_db, second = _build(tmp_path, user_id, "2026-09-16T07:00:00-04:00")
    snapshots = []

    def second_writer(snapshot, sources):
        snapshots.append(snapshot["as_of"])
        return _writer(source)(snapshot, sources)

    second_result = run_memory_stage(
        second_db, second, user_id, DAY2, [source], {"provider": "test"},
        second_writer, acceptance_time="2026-09-16 12:00:00")
    assert snapshots == [DAY2]
    assert second_result["memory"]["reused"][0]["context_id"] == original_id
    assert second_result["memory"]["reused"][0]["decision_key"] == original_receipt[1]
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_context_facts WHERE user_id=?", (user_id,)
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT build_id, created_at FROM briefing_memory_receipts WHERE user_id=?",
            (user_id,)).fetchone() == (original_receipt[0], original_receipt[2])


def test_identical_sibling_proposals_keep_distinct_canonical_facts(tmp_path):
    db = Database(db_path=str(tmp_path / "memory.db"))
    user_id = db.create_user("sibling@example.com", "sibling-google")
    db, context = _build(tmp_path, user_id, "2026-09-15T07:00:00-04:00")
    source = _source()
    result = run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"},
        _writer_for(source, ["pickup-a", "pickup-b"]),
        acceptance_time="2026-09-15 12:00:00")
    applied = result["memory"]["applied"]
    assert len(applied) == 2
    assert len({item["context_id"] for item in applied}) == 2
    assert len({item["decision_key"] for item in applied}) == 2
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_source_admissions WHERE user_id=?",
            (user_id,)).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_context_facts WHERE user_id=?",
            (user_id,)).fetchone()[0] == 2


def test_reordered_equivalent_siblings_reuse_canonical_ids(tmp_path):
    source = _source()
    db = Database(db_path=str(tmp_path / "memory.db"))
    user_id = db.create_user("reorder@example.com", "reorder-google")
    db, first = _build(tmp_path, user_id, "2026-09-15T07:00:00-04:00")
    first_result = run_memory_stage(
        db, first, user_id, DAY, [source], {"provider": "test"},
        _writer_for(source, ["pickup-a", "pickup-b"]),
        acceptance_time="2026-09-15 12:00:00")
    canonical_ids = {
        item["context_id"] for item in first_result["memory"]["applied"]
    }
    second_db, second = _build(tmp_path, user_id, "2026-09-16T07:00:00-04:00")
    second_result = run_memory_stage(
        second_db, second, user_id, DAY2, [source], {"provider": "test"},
        _writer_for(source, ["pickup-b", "pickup-a"]),
        acceptance_time="2026-09-16 12:00:00")
    assert {item["context_id"] for item in second_result["memory"]["reused"]} == canonical_ids
    assert second_result["memory"]["rejected"] == []
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_context_facts WHERE user_id=?",
            (user_id,)).fetchone()[0] == 2
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_receipts WHERE user_id=?",
            (user_id,)).fetchone()[0] == 2


def test_two_source_groups_in_one_build_reuse_each_group_next_day(tmp_path):
    source_a = _source(gmail_id="pickup-a", mailbox="mailbox-a",
                       body="Aunt Maya may pick up Jack")
    source_b = _source(gmail_id="pickup-b", mailbox="mailbox-b",
                       body="Uncle Theo may pick up Jack")

    def writer(_snapshot, sources):
        return {
            "summary": "Pickup is covered.", "events": [], "action_items": [],
            "_memory_new_context_proposals": [
                _proposal(sources[0], ref="pickup-a"),
                _proposal(sources[1], ref="pickup-b"),
            ],
        }

    db = Database(db_path=str(tmp_path / "memory.db"))
    user_id = db.create_user("groups@example.com", "groups-google")
    db, first = _build(tmp_path, user_id, "2026-09-15T07:00:00-04:00")
    first_result = run_memory_stage(
        db, first, user_id, DAY, [source_a, source_b], {"provider": "test"},
        writer, acceptance_time="2026-09-15 12:00:00")
    original_ids = {
        item["context_id"] for item in first_result["memory"]["applied"]
    }
    second_db, second = _build(tmp_path, user_id, "2026-09-16T07:00:00-04:00")
    second_result = run_memory_stage(
        second_db, second, user_id, DAY2, [source_a, source_b], {"provider": "test"},
        writer, acceptance_time="2026-09-16 12:00:00")
    assert {item["context_id"] for item in second_result["memory"]["reused"]} == original_ids
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_source_admissions WHERE user_id=?",
            (user_id,)).fetchone()[0] == 2
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_context_facts WHERE user_id=?",
            (user_id,)).fetchone()[0] == 2


def test_unknown_admission_marker_blocks_other_new_groups(tmp_path):
    db = Database(db_path=str(tmp_path / "memory.db"))
    user_id = db.create_user("marker@example.com", "marker-google")
    db, context = _build(tmp_path, user_id, "2026-09-15T07:00:00-04:00")
    source = _source()

    def writer(_snapshot, _sources):
        return {
            "summary": "Pickup is covered.", "events": [], "action_items": [],
            "_memory_new_context_proposals": [_proposal(source)],
            "_memory_proposal_errors": [{
                "reason": "invalid_field_type", "source_status": "unknown",
                "proposal_index": 1, "response_ref": "bad",
                "response_scope": "scope-a",
            }],
        }

    result = run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["applied"] == []
    assert result["memory"]["incomplete"] is True
    assert any(item.get("source_status") == "unknown"
               for item in result["memory"]["rejected"])
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_source_admissions WHERE user_id=?",
            (user_id,)).fetchone()[0] == 0


def test_unknown_source_proposal_blocks_valid_group(tmp_path):
    db = Database(db_path=str(tmp_path / "memory.db"))
    user_id = db.create_user("unknown-source@example.com", "unknown-source-google")
    db, context = _build(tmp_path, user_id, "2026-09-15T07:00:00-04:00")
    source = _source()
    valid = _proposal(source, ref="valid")
    unknown = _proposal(source, ref="unknown")
    unknown.update(source_email_id="missing-mail", evidence_quote="not present",
                   field_quotes={"instructions": "not present"})

    def writer(_snapshot, _sources):
        return {
            "summary": "Pickup is covered.", "events": [], "action_items": [],
            "_memory_new_context_proposals": [valid, unknown],
        }

    result = run_memory_stage(
        db, context, user_id, DAY, [source], {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert result["memory"]["applied"] == []
    assert result["memory"]["incomplete"] is True
    assert any(item.get("source_status") == "unknown"
               for item in result["memory"]["rejected"])
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_source_admissions WHERE user_id=?",
            (user_id,)).fetchone()[0] == 0


def test_duplicate_ref_across_sources_blocks_both_but_not_third_source(tmp_path):
    db = Database(db_path=str(tmp_path / "memory.db"))
    user_id = db.create_user("duplicate-sources@example.com", "duplicate-sources-google")
    db, context = _build(tmp_path, user_id, "2026-09-15T07:00:00-04:00")
    source_a = _source(gmail_id="source-a", mailbox="mailbox-a",
                       body="Aunt Maya may pick up Jack")
    source_b = _source(gmail_id="source-b", mailbox="mailbox-b",
                       body="Uncle Theo may pick up Jack")
    source_c = _source(gmail_id="source-c", mailbox="mailbox-c",
                       body="Grandma Lee may pick up Jack")
    proposals = [
        _proposal(source_a, ref="conflict"),
        _proposal(source_b, ref="conflict"),
        _proposal(source_a, ref="valid-a"),
        _proposal(source_c, ref="valid-c"),
    ]

    def writer(_snapshot, _sources):
        return {
            "summary": "Pickup is covered.", "events": [], "action_items": [],
            "_memory_new_context_proposals": proposals,
        }

    result = run_memory_stage(
        db, context, user_id, DAY,
        [source_a, source_b, source_c], {"provider": "test"}, writer,
        acceptance_time="2026-09-15 12:00:00")
    assert len(result["memory"]["applied"]) == 1
    assert result["memory"]["applied"][0]["source_email_id"] == "source-c"
    assert result["memory"]["incomplete"] is True
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_memory_source_admissions WHERE user_id=?",
            (user_id,)).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_context_facts WHERE user_id=?",
            (user_id,)).fetchone()[0] == 1


def test_competing_daily_builds_keep_one_canonical_source_manifest(
        tmp_path, monkeypatch):
    """Two real coordinator runs choose one manifest under a freeze race."""
    import briefing_memory_restart as restart

    db = Database(db_path=str(tmp_path / "memory.db"))
    user_id = db.create_user("coordinator-race@example.com",
                             "coordinator-race-google")
    source = _source()
    store = Checkpoints(str(db.db_path), enabled=True, lease_seconds=3600)
    _first_store, first = _build(tmp_path, user_id,
                                 "2026-09-15T07:00:00-04:00")
    # _build creates a store wrapper for the first claim.  Use the same real
    # database with a second independent Checkpoints claim for the race.
    user = db.get_user(user_id)
    second_claim = store.claim(
        user["household_id"], "2026-09-15T08:00:00-04:00", "daily", 1,
        "race-worker-2", input_manifest={"source": "pickup-mail"},
        pipeline_version="briefing-pipeline-v1")
    assert second_claim.acquired
    second = CheckpointContext(store, second_claim.build_id,
                               second_claim.lease_token)

    one = [_proposal(source, ref="winner-one")]
    two = [
        _proposal(source, ref="winner-one"),
        _proposal(source, scope="scope-b", ref="winner-two"),
    ]
    barrier = threading.Barrier(2)
    original_discover = restart._discover_source_admissions

    def discover_then_barrier(*args, **kwargs):
        discovered = original_discover(*args, **kwargs)
        barrier.wait(timeout=10)
        return discovered

    monkeypatch.setattr(restart, "_discover_source_admissions",
                        discover_then_barrier)

    def run(context, proposals):
        return restart.run_memory_stage(
            db, context, user_id, DAY, [source], {"provider": "test"},
            _writer_for(source, [item for item in proposals]),
            acceptance_time="2026-09-15 12:00:00")

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(run, first, one),
                   executor.submit(run, second, two)]
        results = [future.result(timeout=30) for future in futures]

    with sqlite3.connect(db.db_path) as conn:
        admissions = conn.execute(
            "SELECT original_build_id, accepted_at, state, manifest_json "
            "FROM briefing_memory_source_admissions WHERE user_id=?",
            (user_id,)).fetchall()
        facts = conn.execute(
            "SELECT context_id FROM briefing_context_facts WHERE user_id=?",
            (user_id,)).fetchall()
        receipts = conn.execute(
            "SELECT user_id, build_id, decision_key "
            "FROM briefing_memory_receipts WHERE user_id=?",
            (user_id,)).fetchall()

    assert len(admissions) == 1
    original_build_id, accepted_at, state, manifest_text = admissions[0]
    manifest = json.loads(manifest_text)
    assert original_build_id in {first.build_id, second.build_id}
    winner = first if original_build_id == first.build_id else second
    loser = second if winner is first else first
    assert original_build_id == winner.build_id
    assert accepted_at == "2026-09-15 12:00:00"
    assert state == "complete"
    manifest_context_ids = {
        decision["context_id"] for decision in manifest["decisions"]
    }
    manifest_decision_keys = {
        decision["decision_key"] for decision in manifest["decisions"]
    }
    assert len(manifest["decisions"]) == (1 if winner is first else 2)
    assert {row[0] for row in facts} == manifest_context_ids
    assert len({row[0] for row in facts}) == len(facts)
    assert len(receipts) == len(manifest_decision_keys)
    assert all(row[0] == user_id and row[1] == winner.build_id
               for row in receipts)
    assert {row[2] for row in receipts} == manifest_decision_keys
    loser_result = results[0] if loser is first else results[1]
    assert loser_result["memory"]["incomplete"] is True
    assert any(item.get("reason") == "source_admission_candidate_differs"
               for item in loser_result["memory"]["rejected"])


@pytest.mark.parametrize("change", [
    ("ref", "frozen source admission decision changed"),
    ("version", "application version is incompatible"),
])
def test_saved_admission_reference_and_version_tampering_fails_before_writer(
        tmp_path, monkeypatch, change):
    import briefing_memory_restart as restart

    db = Database(db_path=str(tmp_path / "memory.db"))
    user_id = db.create_user("tamper@example.com", "tamper-google")
    db, context = _build(tmp_path, user_id, "2026-09-15T07:00:00-04:00")
    source = _source()

    def stop_after_response(*_args, **_kwargs):
        raise RuntimeError("stop after response freeze")

    original_apply = restart._apply_admission_one
    monkeypatch.setattr(restart, "_apply_admission_one", stop_after_response)
    with pytest.raises(RuntimeError, match="response freeze"):
        run_memory_stage(
            db, context, user_id, DAY, [source], {"provider": "test"},
            _writer(source), acceptance_time="2026-09-15 12:00:00")
    monkeypatch.setattr(restart, "_apply_admission_one", original_apply)

    with sqlite3.connect(db.db_path) as conn:
        row = conn.execute(
            "SELECT payload FROM briefing_checkpoints WHERE build_id=? AND stage_key=?",
            (context.build_id, restart.RESPONSE_STAGE)).fetchone()
        payload = json.loads(row[0])
        if change[0] == "ref":
            payload["application"]["admission_refs"][0]["response_ref"] = "forged-ref"
        else:
            payload["application"]["application_version"] = 2.0
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        checksum = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
        conn.execute(
            "UPDATE briefing_checkpoints SET payload=?, checksum=? "
            "WHERE build_id=? AND stage_key=?",
            (encoded, checksum, context.build_id, restart.RESPONSE_STAGE))

    calls = []
    with pytest.raises(FrozenCheckpointError, match=change[1]):
        run_memory_stage(
            db, context, user_id, DAY, [source], {"provider": "test"},
            _writer(source, called=calls), acceptance_time="2026-09-15 13:00:00")
    assert calls == []
    with sqlite3.connect(db.db_path) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM briefing_context_facts WHERE user_id=?",
            (user_id,)).fetchone()[0] == 0
