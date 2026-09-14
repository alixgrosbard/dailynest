import json
import hashlib
import os
import re
from pathlib import Path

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
    class _Messages:
        def create(self, **kwargs):
            prompt = kwargs["messages"][0]["content"]
            source_id = [value for value in re.findall(
                r'"source_id":\s*"([^"]+)"', prompt)
                if value.startswith("src_")][-1]
            return _ModelResponse(json.dumps({"decisions": [{
                "operation": "no_relevant_kid_fact", "source_ids": [source_id],
                "source_complete": True,
            }]}))
    messages = _Messages()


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


def test_offline_replay_applies_frozen_operations_and_writes_evidence(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    config = ReplayConfig(corpus=corpus, output=tmp_path / "run",
                          repo=Path.cwd(), household_id="house-1")
    import scripts.ledger_recovery_replay as harness
    harness.verify_fixture = lambda _: {"verified": True, "message_count": 1}
    harness._run_manifest = lambda _: {"verified": True}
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
    config = ReplayConfig(tmp_path / "corpus", tmp_path / "out", repo=Path.cwd())
    config.corpus.mkdir()
    monkeypatch.setattr(harness, "verify_fixture", lambda _: {"verified": True})
    monkeypatch.setattr(harness, "_run_manifest", lambda _: {"verified": True})
    old = "before.sqlite"
    monkeypatch.setenv("DATABASE_PATH", old)
    try:
        run_fresh(config, day="2026-09-14")
    except RuntimeError:
        pass
    assert called.get("yes")
    assert __import__("os").environ["DATABASE_PATH"] == old


def test_fresh_lane_runs_real_coordinator_and_exports_no_send_evidence(tmp_path, monkeypatch):
    import importlib
    import scripts.ledger_recovery_replay as harness
    import letter_ledger_shadow
    import llm_client
    importlib.reload(harness)
    importlib.reload(letter_ledger_shadow)
    corpus = _fresh_fixture(tmp_path)
    output = tmp_path / "out"
    monkeypatch.setattr(llm_client, "active_vendor_key_present", lambda: True)
    monkeypatch.setattr(llm_client, "make_client", lambda **_: _FakeModel())
    old = "production.sqlite"
    monkeypatch.setenv("DATABASE_PATH", old)
    result = harness.run_fresh(harness.ReplayConfig(corpus, output, repo=Path.cwd(),
                                    email="founder-fixture@invalid.local",
                                    max_model_calls=2, batch_size=2),
                       day="2026-09-14")
    assert result["mode"] == "fresh-coordinator"
    assert result["proof"] == {"email_sent": False, "customer_tables_written": False}
    assert result["sources_discovered"] == 1
    assert os.environ["DATABASE_PATH"] == old
    attempt = next((output / "attempts").iterdir())
    assert (attempt / "source-snapshots.json").exists()
    assert (attempt / "attempts.json").exists()
    assert (attempt / "graph.json").exists()
    assert (attempt / "writer-audit" / "01-response.txt").read_text()
    assert (attempt / "report.json").exists()
    assert (output / "letter_ledger").exists()
    assert not (output / "sent").exists()


def test_fresh_lane_refuses_tampered_manifest_before_model_call(tmp_path, monkeypatch):
    import importlib
    import scripts.ledger_recovery_replay as harness
    import llm_client
    importlib.reload(harness)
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


def test_fresh_resume_requires_matching_manifest_and_preserves_first_attempt(tmp_path,
                                                                              monkeypatch):
    import importlib
    import scripts.ledger_recovery_replay as harness
    import llm_client
    importlib.reload(harness)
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
