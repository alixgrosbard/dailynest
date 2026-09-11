"""PR #374 follow-up: the retired html-link-inventory-v1 backlog and writer timeouts."""

from datetime import datetime, timezone
import json
import sqlite3

import letter_ledger_shadow as shadow
from letter_ledger_journal import Journal
from letter_ledger_sources import SourceEnvelope, stable_source_id
from letter_ledger_writer import OP_SCHEMA_VERSION, PROMPT_VERSION


NOW = datetime(2026, 9, 8, tzinfo=timezone.utc)


def _customer_db(tmp_path):
    path = tmp_path / "customer.sqlite"
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE users (id TEXT, email TEXT, household_id TEXT)")
    connection.execute("INSERT INTO users VALUES ('u', 'p@example.com', 'hh')")
    connection.commit()
    connection.close()
    return path


def _journal_path(tmp_path):
    return (tmp_path / "letter_ledger" / "journal" /
            f"{shadow._household_key('hh')}.sqlite")


class _Reader:
    def __init__(self, path):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def user(self, user_id):
        return {"id": user_id, "household_id": "hh"}

    def household_members(self, household_id):
        return [{"id": "u"}]

    def children(self, user_id):
        return []


class _EmptyMailbox:
    def iter_email_details(self, **kwargs):
        return iter(())


def _gmail_parent():
    family = "gmail:u:thread-1"
    body = "Field Day September 10"
    return SourceEnvelope(
        source_id=stable_source_id(family, "gmail", "message-1", body),
        source_family_id=family, parent_source_id=None,
        household_id="hh", account_user_id="u", kind="gmail",
        observed_at=NOW, source_date=None, title="Field Day September 10",
        body=body, gmail_id="message-1", thread_id="thread-1",
        source_url=None, content_digest="", extraction_status="extracted",
        extractor_version="gmail-body-v1", metadata={})


def _legacy_link_child(parent, index):
    family = f"{parent.source_family_id}:{parent.source_id}:linked_page:legacy-{index}"
    url = f"https://legacy.example/link-{index}"
    return SourceEnvelope(
        source_id=stable_source_id(family, "linked_page", url, ""),
        source_family_id=family, parent_source_id=parent.source_id,
        household_id=parent.household_id, account_user_id=parent.account_user_id,
        kind="linked_page", observed_at=parent.observed_at, source_date=None,
        title=url, body="", gmail_id=parent.gmail_id, thread_id=parent.thread_id,
        source_url=url, content_digest="", extraction_status="unsupported",
        extractor_version="html-link-inventory-v1", metadata={})


def _camp_link_child(parent):
    family = f"{parent.source_family_id}:{parent.source_id}:linked_page:camp"
    url = "https://camp.example/schedule"
    return SourceEnvelope(
        source_id=stable_source_id(family, "linked_page", url, ""),
        source_family_id=family, parent_source_id=parent.source_id,
        household_id=parent.household_id, account_user_id=parent.account_user_id,
        kind="linked_page", observed_at=parent.observed_at, source_date=None,
        title=url, body="", gmail_id=parent.gmail_id, thread_id=parent.thread_id,
        source_url=url, content_digest="", extraction_status="unsupported",
        extractor_version="camp-link-fetcher-v1", metadata={})


def _gmail_source(index):
    family = f"gmail:u:thread-{index}"
    body = f"Field Day session {index}"
    return SourceEnvelope(
        source_id=stable_source_id(family, "gmail", f"message-{index}", body),
        source_family_id=family, parent_source_id=None,
        household_id="hh", account_user_id="u", kind="gmail",
        observed_at=NOW, source_date=None, title=f"Message {index}",
        body=body, gmail_id=f"message-{index}", thread_id=f"thread-{index}",
        source_url=None, content_digest="", extraction_status="extracted",
        extractor_version="gmail-body-v1", metadata={})


def _no_fact_writer(batch, graph):
    return ([{"operation": "no_relevant_kid_fact",
              "source_ids": [source.source_id for source in batch],
              "evidence_quotes": {}}],
            {"model": "fixture", "prompt_version": PROMPT_VERSION,
             "schema_version": OP_SCHEMA_VERSION})


def test_leftover_legacy_links_do_not_starve_the_writer(tmp_path, monkeypatch):
    customer = _customer_db(tmp_path)
    monkeypatch.setenv("DATABASE_PATH", str(customer))

    journal_path = _journal_path(tmp_path)
    journal = Journal(journal_path, household_id="hh")
    parent = _gmail_parent()
    journal.journal_sources([parent])
    leftovers = [_legacy_link_child(parent, index) for index in range(85)]
    journal.journal_sources(leftovers)
    camp_child = _camp_link_child(parent)
    journal.journal_sources([camp_child])
    journal.close()

    received_batches = []

    def writer(batch, graph):
        received_batches.append([source.source_id for source in batch])
        return _no_fact_writer(batch, graph)

    report = shadow.run_application_shadow(
        "u", "p@example.com", day="2026-09-08", now=NOW,
        reader_factory=_Reader,
        gmail_factory=lambda member: _EmptyMailbox(),
        calendar_factory=lambda member: None,
        writer=writer)

    result_journal = Journal(journal_path, household_id="hh")
    rows_by_id = {row["source_id"]: row for row in result_journal.source_rows()}

    for child in leftovers:
        assert child.source_id not in rows_by_id
    assert camp_child.source_id in rows_by_id

    parent_row = rows_by_id[parent.source_id]
    metadata = json.loads(parent_row["metadata"])
    inventory = metadata["source_link_inventory"]
    assert inventory["unfetched_count"] == len(leftovers)
    assert set(inventory["unfetched_urls"]) == {child.source_url for child in leftovers}
    result_journal.close()

    assert received_batches == [[parent.source_id]]

    assert report["proof"]["email_sent"] is False
    assert report["proof"]["customer_tables_written"] is False
    assert report["legacy_link_inventory"] == {
        "migrated": len(leftovers), "excluded_orphans": 0, "parents_updated": 1}


def test_orphaned_legacy_link_is_excluded_not_deleted(tmp_path, monkeypatch):
    customer = _customer_db(tmp_path)
    monkeypatch.setenv("DATABASE_PATH", str(customer))

    journal_path = _journal_path(tmp_path)
    journal = Journal(journal_path, household_id="hh")
    orphan = SourceEnvelope(
        source_id=stable_source_id("orphan-family", "linked_page",
                                   "https://legacy.example/orphan", ""),
        source_family_id="orphan-family", parent_source_id=None,
        household_id="hh", account_user_id="u", kind="linked_page",
        observed_at=NOW, source_date=None,
        title="https://legacy.example/orphan", body="", gmail_id=None,
        thread_id=None, source_url="https://legacy.example/orphan",
        content_digest="", extraction_status="unsupported",
        extractor_version="html-link-inventory-v1", metadata={})
    journal.journal_sources([orphan])

    result = journal.migrate_legacy_link_inventory()
    assert result == {"migrated": 0, "excluded_orphans": 1, "parents_updated": 0}
    assert journal.queue_status(orphan.source_id) == "excluded"
    assert any(row["source_id"] == orphan.source_id
               for row in journal.source_rows())

    again = journal.migrate_legacy_link_inventory()
    assert again["migrated"] == 0
    journal.close()


def test_timed_out_writer_batch_retries_smaller_inside_the_run(tmp_path, monkeypatch):
    customer = _customer_db(tmp_path)
    monkeypatch.setenv("DATABASE_PATH", str(customer))

    journal_path = _journal_path(tmp_path)
    journal = Journal(journal_path, household_id="hh")
    sources = [_gmail_source(index) for index in range(4)]
    journal.journal_sources(sources)
    journal.close()

    calls = []

    def writer(batch, graph):
        calls.append([source.source_id for source in batch])
        if len(calls) == 1 and len(batch) >= 2:
            raise TimeoutError("writer timed out")
        return _no_fact_writer(batch, graph)

    report = shadow.run_application_shadow(
        "u", "p@example.com", day="2026-09-08", now=NOW,
        reader_factory=_Reader,
        gmail_factory=lambda member: _EmptyMailbox(),
        calendar_factory=lambda member: None,
        writer=writer)

    assert len(calls) > 1
    assert len(calls[-1]) < len(calls[0])
    applied_total = sum(entry.get("applied", 0) for entry in report["batches"])
    assert applied_total >= 1
    assert report["proof"]["email_sent"] is False
    assert report["proof"]["customer_tables_written"] is False


def test_non_timeout_writer_exception_does_not_cancel_later_batches(tmp_path, monkeypatch):
    customer = _customer_db(tmp_path)
    monkeypatch.setenv("DATABASE_PATH", str(customer))

    journal_path = _journal_path(tmp_path)
    journal = Journal(journal_path, household_id="hh")
    sources = [_gmail_source(index) for index in range(2)]
    journal.journal_sources(sources)
    journal.close()

    calls = []

    def writer(batch, graph):
        calls.append([source.source_id for source in batch])
        if len(calls) == 1:
            raise RuntimeError("writer exploded")
        return _no_fact_writer(batch, graph)

    report = shadow.run_application_shadow(
        "u", "p@example.com", day="2026-09-08", now=NOW,
        reader_factory=_Reader,
        gmail_factory=lambda member: _EmptyMailbox(),
        calendar_factory=lambda member: None,
        writer=writer,
        budget=shadow.ShadowRunBudget(batch_size=1))

    assert len(calls) > 1
    applied_total = sum(entry.get("applied", 0) for entry in report["batches"])
    assert applied_total >= 1
    assert report["proof"]["email_sent"] is False
    assert report["proof"]["customer_tables_written"] is False
