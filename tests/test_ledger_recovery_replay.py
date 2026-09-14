import copy
import json
import hashlib
import importlib.util
import os
import re
import sys
from pathlib import Path

import pytest

from scripts.ledger_recovery_replay import (
    ReplayConfig,
    replay_operations,
    run_fresh,
    safe_output_path,
)


class _TextBlock:
    type = "text"
    def __init__(self, text): self.text = text


class _ModelResponse:
    def __init__(self, text): self.content = [_TextBlock(text)]


class _FakeModel:
    def __init__(self, *, decisions=None, on_create=None):
        self.decisions = decisions
        self.on_create = on_create
        self.messages = self._Messages(self)

    class _Messages:
        def __init__(self, model):
            self.model = model

        def create(self, **kwargs):
            prompt = kwargs["messages"][0]["content"]
            source_id = [value for value in re.findall(
                r'"source_id":\s*"([^"]+)"', prompt)
                if value.startswith("src_")][-1]
            if self.model.on_create:
                self.model.on_create()
            decisions = (self.model.decisions(source_id)
                         if self.model.decisions else [{
                             "operation": "no_relevant_kid_fact",
                             "source_ids": [source_id],
                             "source_complete": True,
                         }])
            return _ModelResponse(json.dumps({"decisions": [{
                **decision,
            } for decision in decisions]}))


def _fresh_fixture(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    roster = {"rows": [{"id": "child-1", "user_id": "u-1",
                         "household_id": "h-1", "name": "Kid",
                         "grade": "3", "school": "School"}]}
    (corpus / "roster.json").write_text(json.dumps(roster))
    message = {
        "id": "m-1", "thread_id": "t-1", "date": "1789387200000",
        "snippet": "A routine note", "payload": {"headers": [
            {"name": "Subject", "value": "Routine note"},
            {"name": "From", "value": "school@example.invalid"},
            {"name": "Date", "value": "Mon, 14 Sep 2026 08:00:00 -0400"},
        ], "mime_type": "text/plain", "body": {"content": "Routine note"}},
    }
    (corpus / "message-001.json").write_text(json.dumps(message))
    manifest = {"roster": {"file": "roster.json",
                            "sha256": hashlib.sha256(
                                (corpus / "roster.json").read_bytes()).hexdigest()},
                "messages": [{"file": "message-001.json",
                               "sha256": hashlib.sha256(
                                   (corpus / "message-001.json").read_bytes()).hexdigest()}]}
    (corpus / "fixture-manifest.json").write_text(json.dumps(manifest))
    return corpus


def _use_real_gmail_client(monkeypatch):
    import gmail_client
    path = Path(__file__).parent.parent / "gmail_client.py"
    spec = importlib.util.spec_from_file_location("replay_real_gmail_client", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(gmail_client, "GmailClient",
                        module.GmailClient)


def test_safe_output_path_rejects_corpus_overwrite(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    target = corpus / "message.json"
    target.write_text("{}")
    try:
        safe_output_path(target, corpus)
    except ValueError as error:
        assert "corpus" in str(error)
    else:
        raise AssertionError("corpus fixture must never be an output target")


def test_offline_replay_applies_frozen_operations_and_writes_evidence(tmp_path, monkeypatch):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    config = ReplayConfig(corpus=corpus, output=tmp_path / "run",
                          repo=Path.cwd(), household_id="house-1")
    import scripts.ledger_recovery_replay as harness
    monkeypatch.setattr(harness, "verify_fixture", lambda _: {"verified": True, "message_count": 1})
    monkeypatch.setattr(harness, "_run_manifest", lambda _: {"verified": True})
    operations = [{
        "source_ids": ["source-1"],
        "writer_model": "offline-frozen",
        "prompt_version": "test-prompt",
        "schema_version": "test-schema",
        "prompt": "frozen prompt",
        "raw_response": json.dumps({"decisions": [{
            "operation": "no_relevant_kid_fact", "source_ids": ["source-1"],
            "source_complete": True
        }]}),
        "operations": [{
            "operation": "no_relevant_kid_fact", "source_ids": ["source-1"],
            "source_complete": True
        }],
    }]
    source = {
        "source_id": "source-1", "source_family_id": "family-1",
        "household_id": "house-1", "account_user_id": "user-1",
        "kind": "gmail", "observed_at": "2026-09-14T00:00:00+00:00",
        "source_date": "2026-09-14", "title": "A note", "body": "A note",
        "gmail_id": "gmail-1", "thread_id": "thread-1", "source_url": "",
        "content_digest": "digest", "extraction_status": "extracted",
        "extractor_version": "test", "metadata": {},
    }
    result = replay_operations(config, [source], operations, day="2026-09-14")
    assert result["mode"] == "offline-replay"
    assert result["proof"] == {"email_sent": False, "customer_tables_written": False}
    assert Path(result["html_path"]).exists()
    assert Path(result["graph_path"]).exists()
    assert Path(result["writer_audit_path"], "01-prompt.txt").read_text() == "frozen prompt"
    assert "A note" not in Path(result["html_path"]).read_text()


def test_fresh_lane_uses_coordinator_and_restores_database_path_on_failure(tmp_path, monkeypatch):
    """The fresh lane must delegate to the real coordinator and clean its env."""
    import scripts.ledger_recovery_replay as harness
    import llm_client
    _use_real_gmail_client(monkeypatch)
    called = {}
    monkeypatch.setattr(llm_client, "active_vendor_key_present", lambda: True)
    monkeypatch.setattr(llm_client, "make_client", lambda **kwargs: object())
    monkeypatch.setattr(harness, "_FixtureReader", lambda *args, **kwargs: type("R", (), {
        "user_id": "u", "household_id": "h", "email": "x@example.invalid"})())
    def coordinator(*args, **kwargs):
        called["yes"] = True
        raise RuntimeError("synthetic coordinator failure")
    import letter_ledger_shadow
    monkeypatch.setattr(letter_ledger_shadow, "run_application_shadow", coordinator)
    config = ReplayConfig(_fresh_fixture(tmp_path), tmp_path / "out", repo=Path.cwd())
    old = "before.sqlite"
    monkeypatch.setenv("DATABASE_PATH", old)
    try:
        run_fresh(config, day="2026-09-14")
    except RuntimeError:
        pass
    assert called.get("yes")
    assert __import__("os").environ["DATABASE_PATH"] == old


def test_fresh_lane_runs_real_coordinator_and_exports_no_send_evidence(tmp_path, monkeypatch):
    import scripts.ledger_recovery_replay as harness
    import llm_client
    _use_real_gmail_client(monkeypatch)
    corpus = _fresh_fixture(tmp_path)
    output = tmp_path / "out"
    monkeypatch.setattr(llm_client, "active_vendor_key_present", lambda: True)
    monkeypatch.setattr(llm_client, "make_client", lambda **_: _FakeModel())
    monkeypatch.setenv("CAMP_LINK_FETCH_ENABLED", "0")
    old = "production.sqlite"
    monkeypatch.setenv("DATABASE_PATH", old)
    result = harness.run_fresh(harness.ReplayConfig(corpus, output, repo=Path.cwd(),
                                    email="founder-fixture@invalid.local",
                                    max_model_calls=2, batch_size=2),
                       day="2026-09-14")
    assert result["mode"] == "fresh-coordinator"
    assert result["status"] == "incomplete"
    assert result["proof"] == {"email_sent": False, "customer_tables_written": False}
    assert result["model_calls"] == 1
    assert result["sources_discovered"] == 1
    assert result["pending"] == result["claimed"] == result["failed"] == 0
    # The coordinator exposes unsupported intake items as a count in this
    # report; the frozen calendar adapter is intentionally unavailable.
    assert result["unsupported"] == 0
    assert result["intake"]["complete"] is True
    assert result["source_completeness_verified"] is False
    assert result["batches"][0]["applied"] == 1
    assert os.environ["DATABASE_PATH"] == old
    attempt = next((output / "attempts").iterdir())
    assert (attempt / "source-snapshots.json").exists()
    assert (attempt / "attempts.json").exists()
    assert (attempt / "graph.json").exists()
    assert (attempt / "writer-audit" / "01-response.txt").read_text()
    snapshots = json.loads((attempt / "source-snapshots.json").read_text())
    assert not any(row.get("kind") == "linked_page" for row in snapshots)
    assert (attempt / "report.json").exists()
    assert (output / "letter_ledger").exists()
    assert not (output / "sent").exists()


def test_fresh_lane_refuses_tampered_manifest_before_model_call(tmp_path, monkeypatch):
    import scripts.ledger_recovery_replay as harness
    import llm_client
    corpus = _fresh_fixture(tmp_path)
    (corpus / "message-001.json").write_text("tampered")
    calls = []
    monkeypatch.setattr(llm_client, "make_client", lambda **_: calls.append(1))
    config = harness.ReplayConfig(corpus, tmp_path / "out", repo=Path.cwd())
    try:
        harness.run_fresh(config, day="2026-09-14")
    except RuntimeError as error:
        assert "manifest" in str(error)
    else:
        raise AssertionError("tampered fixture must refuse replay")
    assert calls == []


def test_fresh_lane_refuses_missing_manifest_before_model_call(tmp_path, monkeypatch):
    import scripts.ledger_recovery_replay as harness
    import llm_client

    _use_real_gmail_client(monkeypatch)
    corpus = _fresh_fixture(tmp_path)
    (corpus / "fixture-manifest.json").unlink()
    calls = []
    monkeypatch.setattr(llm_client, "make_client", lambda **_: calls.append(True))
    config = harness.ReplayConfig(corpus, tmp_path / "out", repo=Path.cwd())

    with pytest.raises(RuntimeError, match="manifest"):
        harness.run_fresh(config, day="2026-09-14")
    assert calls == []


def test_fresh_run_manifest_uses_fixture_reader_household_id(tmp_path, monkeypatch):
    import scripts.ledger_recovery_replay as harness
    import llm_client

    _use_real_gmail_client(monkeypatch)
    corpus = _fresh_fixture(tmp_path)
    output = tmp_path / "out"
    config = harness.ReplayConfig(corpus, output, repo=Path.cwd())
    reader_household_id = harness._FixtureReader(
        output / "private.sqlite", corpus).household_id
    monkeypatch.setattr(llm_client, "active_vendor_key_present", lambda: True)
    monkeypatch.setattr(llm_client, "make_client", lambda **_: _FakeModel())

    harness.run_fresh(config, day="2026-09-14")

    run_manifest = json.loads((output / "run-manifest.json").read_text())
    assert run_manifest["household_id"] == reader_household_id
    assert run_manifest["household_id"] != config.household_id


def test_fresh_report_preserves_repo_identity_snapshots_when_provider_mutates_it(
        tmp_path, monkeypatch):
    import scripts.ledger_recovery_replay as harness
    import llm_client

    _use_real_gmail_client(monkeypatch)
    corpus = _fresh_fixture(tmp_path)
    mocked_repo_identity = {
        "path": str(Path.cwd()),
        "head": "before-provider",
        "dirty": False,
        "tracked_module_sha256": {"letter_ledger_writer.py": "before-hash"},
    }

    def fake_repo_identity(_repo):
        return copy.deepcopy(mocked_repo_identity)

    def mutate_repo_identity():
        mocked_repo_identity["head"] = "after-provider"
        mocked_repo_identity["tracked_module_sha256"][
            "letter_ledger_writer.py"] = "after-hash"

    monkeypatch.setattr(harness, "_repo_identity", fake_repo_identity)
    monkeypatch.setattr(llm_client, "active_vendor_key_present", lambda: True)
    monkeypatch.setattr(llm_client, "make_client",
                        lambda **_: _FakeModel(on_create=mutate_repo_identity))
    config = harness.ReplayConfig(corpus, tmp_path / "out", repo=Path.cwd())

    report = harness.run_fresh(config, day="2026-09-14")

    assert report["repo"]["start"]["head"] == "before-provider"
    assert report["repo"]["end"]["head"] == "after-provider"
    assert report["repo"]["start"]["tracked_module_sha256"] == {
        "letter_ledger_writer.py": "before-hash"}
    assert report["repo"]["end"]["tracked_module_sha256"] == {
        "letter_ledger_writer.py": "after-hash"}
    assert report["repo"]["reproducible"] is False


def test_fresh_attempts_export_original_decisions_including_rejected_operation(
        tmp_path, monkeypatch):
    import scripts.ledger_recovery_replay as harness
    import llm_client

    _use_real_gmail_client(monkeypatch)
    corpus = _fresh_fixture(tmp_path)
    output = tmp_path / "out"
    monkeypatch.setattr(llm_client, "active_vendor_key_present", lambda: True)

    def decisions(source_id):
        return [
            {"operation": "no_relevant_kid_fact", "source_ids": [source_id],
             "source_complete": True},
            {"operation": "validator_rejected_operation",
             "source_ids": [source_id], "marker": "keep-this-raw-decision"},
        ]

    monkeypatch.setattr(llm_client, "make_client",
                        lambda **_: _FakeModel(decisions=decisions))
    config = harness.ReplayConfig(corpus, output, repo=Path.cwd())

    report = harness.run_fresh(config, day="2026-09-14")

    attempt_dir = next((output / "attempts").iterdir())
    attempts = json.loads((attempt_dir / "attempts.json").read_text())
    raw_decisions = attempts[0]["operations"]
    assert {decision["operation"] for decision in raw_decisions} == {
        "no_relevant_kid_fact", "validator_rejected_operation"}
    assert any(decision.get("marker") == "keep-this-raw-decision"
               for decision in raw_decisions)
    assert report["batches"][0]["rejected"] == 1


def test_fresh_resume_requires_matching_manifest_and_preserves_first_attempt(tmp_path,
                                                                              monkeypatch):
    import scripts.ledger_recovery_replay as harness
    import llm_client
    _use_real_gmail_client(monkeypatch)
    corpus = _fresh_fixture(tmp_path)
    output = tmp_path / "out"
    monkeypatch.setattr(llm_client, "active_vendor_key_present", lambda: True)
    monkeypatch.setattr(llm_client, "make_client", lambda **_: _FakeModel())
    config = harness.ReplayConfig(corpus, output, repo=Path.cwd(), max_model_calls=2)
    harness.run_fresh(config, day="2026-09-14")
    first_attempts = sorted((output / "attempts").iterdir())
    assert first_attempts
    config = harness.ReplayConfig(corpus, output, repo=Path.cwd(), max_model_calls=2,
                          resume=True)
    harness.run_fresh(config, day="2026-09-14")
    assert set(first_attempts) <= set((output / "attempts").iterdir())
