from datetime import datetime, timezone
import json
import sqlite3
from pathlib import Path

from letter_ledger_shadow import (
    _fit_writer_batch, _household_children, _processing_complete,
    _source_body_budget, _source_coverage_issues,
)
import letter_ledger_shadow as shadow
from letter_ledger_journal import Journal
from letter_ledger_sources import SourceEnvelope, stable_source_id
from letter_ledger_writer import OP_SCHEMA_VERSION, PROMPT_VERSION, build_writer_prompt


NOW = datetime(2026, 9, 8, tzinfo=timezone.utc)


def source(body):
    return SourceEnvelope(
        source_id=stable_source_id("family", "gmail", "revision", body),
        source_family_id="family", parent_source_id=None, household_id="hh",
        account_user_id="u", kind="gmail", observed_at=NOW, source_date=None,
        title="Source", body=body, gmail_id="message", thread_id="thread",
        source_url=None, content_digest="", extraction_status="extracted",
        extractor_version="test", metadata={})


def test_single_oversized_source_is_not_returned_as_invalid_writer_batch():
    item = source("x" * 200_000)
    assert _fit_writer_batch([item], {"facts": []}) == []
    assert _source_body_budget(item, {"facts": []}) > 0


def test_graph_capacity_exhaustion_is_explicit():
    assert _source_body_budget(
        source("small"), {"facts": [{"fact_id": "huge", "visibility": "show",
                                      "title": "x" * 200_000}]}) == 0


def test_source_budget_accounts_for_json_escaped_unicode():
    item = source("☃" * 200_000)
    budget = _source_body_budget(item, {"facts": []})
    assert 0 < budget < 50_000
    assert _fit_writer_batch([source(item.body[:budget])], {"facts": []})


def test_unfetched_link_inventory_is_not_writer_context():
    item = SourceEnvelope(**{**source("Field Day September 10").__dict__, "metadata": {
        "source_link_inventory": {"unfetched_count": 2, "unfetched_urls": [
            "https://tracking.example/one", "https://tracking.example/two"]}}})

    prompt = build_writer_prompt([item], {"facts": []},
                                 PROMPT_VERSION, OP_SCHEMA_VERSION)

    assert "https://tracking.example/one" not in prompt


def test_household_roster_deduplicates_coparent_child_and_keeps_zero_grade():
    class Reader:
        def household_members(self, household_id):
            return [{"id": "one"}, {"id": "two"}]
        def children(self, user_id):
            return [{"id": "kid", "name": "Sam", "grade": 0,
                     "current_grade": "K", "school": "PS 1",
                     "school_year": "2026-27"}]
    assert _household_children(Reader(), "hh") == [{
        "id": "kid", "name": "Sam", "grade": 0, "current_grade": "K",
        "school": "PS 1", "school_year": "2026-27"}]


def test_empty_queue_with_unavailable_provider_is_processing_incomplete():
    progress = {"pending": 0, "claimed": 0, "failed": 0, "unsupported": 0}
    assert _processing_complete(
        progress, [{"kind": "gmail", "reason": "RuntimeError"}], []) is False


def test_generic_partial_source_metadata_becomes_inspectable_coverage_issue(tmp_path):
    journal = Journal(tmp_path / "journal.sqlite")
    item = source("body")
    item = SourceEnvelope(**{**item.__dict__, "metadata": {
        "coverage": "unknown", "original_source_archived": False}})
    journal.journal_sources([item])
    assert _source_coverage_issues(journal) == [{
        "source_id": item.source_id,
        "reasons": ["coverage_unknown", "original_source_not_archived"]}]


def test_failed_journal_open_releases_household_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "customer.sqlite"))
    class Reader:
        def __init__(self, path): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def user(self, user_id): return {"id": user_id, "household_id": "hh"}
    monkeypatch.setattr(shadow.Journal, "open_checked",
                        classmethod(lambda cls, *args, **kwargs: (_ for _ in ()).throw(
                            RuntimeError("open failed"))))
    first = shadow.run_application_shadow("u", "p@example.com", reader_factory=Reader)
    second = shadow.run_application_shadow("u", "p@example.com", reader_factory=Reader)
    assert first["status"] == second["status"] == "failed"
    assert second.get("stop_reason") != "household_writer_active"


def test_failed_rebuild_releases_household_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "customer.sqlite"))
    class Reader:
        def __init__(self, path): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def user(self, user_id): return {"id": user_id, "household_id": "hh"}
    journal_path = (tmp_path / "letter_ledger" / "journal" /
                    f"{shadow._household_key('hh')}.sqlite")
    Journal(journal_path, household_id="hh").close()
    monkeypatch.setattr(Journal, "preserve_for_rebuild",
                        lambda self, now: (_ for _ in ()).throw(
                            RuntimeError("rebuild failed")))
    first = shadow.run_application_shadow(
        "u", "p@example.com", rebuild=True, reader_factory=Reader)
    second = shadow.run_application_shadow(
        "u", "p@example.com", rebuild=True, reader_factory=Reader)
    assert first["status"] == second["status"] == "failed"
    assert second.get("stop_reason") != "household_writer_active"


def test_artifacts_for_same_local_part_never_overwrite(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "customer.sqlite"))
    first = shadow._artifact("parent@one.example", "2026-09-08", "json", "one")
    second = shadow._artifact("parent@two.example", "2026-09-08", "json", "two")
    assert first != second
    assert open(first, encoding="utf-8").read() == "one"
    assert open(second, encoding="utf-8").read() == "two"
    assert first.endswith(".plain.json") and second.endswith(".plain.json")


def test_writer_response_is_audited_before_application_failure(tmp_path, monkeypatch):
    customer = tmp_path / "customer.sqlite"
    connection = sqlite3.connect(customer)
    connection.execute("CREATE TABLE users (id TEXT, email TEXT, household_id TEXT)")
    connection.execute("INSERT INTO users VALUES ('u', 'p@example.com', 'hh')")
    connection.commit(); connection.close()
    monkeypatch.setenv("DATABASE_PATH", str(customer))
    class Mailbox:
        def iter_email_details(self, **kwargs):
            yield {"id": "m", "threadId": "t", "subject": "Field Day",
                   "body": "Field Day September 10", "source_parts": []}
    raw = '{"decisions":[{"operation":"no_relevant_kid_fact"}]}'
    def writer(batch, graph):
        return ([{"operation": "no_relevant_kid_fact",
                  "source_ids": [batch[0].source_id],
                  "evidence_quotes": {"reason": "Field Day"}}],
                {"model": "fixture", "prompt_version": "p",
                 "schema_version": "s", "_audit_prompt": "exact prompt",
                 "_audit_response": raw})
    monkeypatch.setattr(shadow, "apply_writer_response",
                        lambda *args, **kwargs: (_ for _ in ()).throw(
                            RuntimeError("simulated apply crash")))
    report = shadow.run_application_shadow(
        "u", "p@example.com", day="2026-09-08", now=NOW,
        gmail_factory=lambda member: Mailbox(),
        calendar_factory=lambda member: None, writer=writer)
    assert report["ok"] is False
    path = (tmp_path / "letter_ledger" / "journal" /
            f"{shadow._household_key('hh')}.sqlite")
    journal = Journal(path)
    attempt = journal.writer_attempt_rows()[0]
    assert attempt["prompt"] == "exact prompt"
    assert attempt["raw_response"] == raw
    assert json.loads(attempt["rejected_ops"]) == [{"reason": "application_pending"}]


def test_plain_timeout_without_audit_is_durably_recorded(tmp_path, monkeypatch):
    customer = tmp_path / "customer.sqlite"
    connection = sqlite3.connect(customer)
    connection.execute("CREATE TABLE users (id TEXT, email TEXT, household_id TEXT)")
    connection.execute("INSERT INTO users VALUES ('u', 'p@example.com', 'hh')")
    connection.commit(); connection.close()
    monkeypatch.setenv("DATABASE_PATH", str(customer))
    class Mailbox:
        def iter_email_details(self, **kwargs):
            yield {"id": "m", "threadId": "t", "subject": "Field Day",
                   "body": "Field Day September 10", "source_parts": []}
    def writer(batch, graph): raise TimeoutError("SDK timed out")
    report = shadow.run_application_shadow(
        "u", "p@example.com", day="2026-09-08", now=NOW,
        gmail_factory=lambda member: Mailbox(),
        calendar_factory=lambda member: None, writer=writer)
    assert report["status"] == "incomplete"
    path = tmp_path / "letter_ledger" / "journal" / f"{shadow._household_key('hh')}.sqlite"
    journal = Journal(path)
    attempt = journal.writer_attempt_rows()[0]
    assert json.loads(attempt["source_ids"])
    assert "Field Day" in attempt["prompt"]
    assert "TimeoutError" in attempt["rejected_ops"]
    assert journal.queue_status(json.loads(attempt["source_ids"])[0]) == "pending"
    assert report.get("json_path") and Path(report["json_path"]).exists()


def test_same_second_incomplete_application_run_resumes_without_id_collision(
        tmp_path, monkeypatch):
    customer = tmp_path / "customer.sqlite"
    connection = sqlite3.connect(customer)
    connection.execute("CREATE TABLE users (id TEXT, email TEXT, household_id TEXT)")
    connection.execute("INSERT INTO users VALUES ('u', 'p@example.com', 'hh')")
    connection.commit(); connection.close()
    monkeypatch.setenv("DATABASE_PATH", str(customer))

    class Reader:
        def __init__(self, path): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def user(self, user_id): return {"id": user_id, "household_id": "hh"}
        def household_members(self, household_id): return [{"id": "u"}]
        def children(self, user_id): return []
    class Mailbox:
        def iter_email_details(self, **kwargs):
            yield {"id": "m", "threadId": "t", "subject": "Field Day",
                   "body": "Field Day September 10", "source_parts": []}

    now = datetime(2026, 9, 8, 12, tzinfo=timezone.utc)
    kwargs = {"day": "2026-09-08", "now": now, "reader_factory": Reader,
              "gmail_factory": lambda member: Mailbox(),
              "calendar_factory": lambda member: None,
              "budget": shadow.ShadowRunBudget(max_batches=0)}
    first = shadow.run_application_shadow("u", "p@example.com", **kwargs)
    second = shadow.run_application_shadow("u", "p@example.com", **kwargs)

    assert first.get("status") == "incomplete", first
    assert second.get("status") == "incomplete", second
