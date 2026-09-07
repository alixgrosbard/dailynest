import os
import sqlite3
from datetime import datetime, timedelta, timezone

from letter_ledger_sources import (
    ExtractedSource, SourceEnvelope, collect_household_sources,
    GoogleCalendarMailbox, html_link_inventory, mime_source_inventory, split_extracted_chunks,
    stable_source_id,
)
from letter_ledger_journal import Journal


NOW = datetime(2026, 9, 7, 12, 0, tzinfo=timezone.utc)


def source(index, *, source_date=None, parent=None, kind="gmail"):
    family = f"thread-{index}"
    body = f"source body {index}"
    return SourceEnvelope(
        source_id=stable_source_id(family, kind, str(index), body),
        source_family_id=family,
        parent_source_id=parent,
        household_id="hh-1",
        account_user_id="u-1",
        kind=kind,
        observed_at=NOW - timedelta(days=index),
        source_date=source_date,
        title=f"Source {index}",
        body=body,
        gmail_id=f"gmail-{index}" if kind == "gmail" else None,
        thread_id=family,
        source_url=None,
        content_digest="",
        extraction_status="extracted",
        extractor_version="fixture-v1",
        metadata={},
    )


def test_journal_is_idempotent_and_keeps_child_lineage(tmp_path):
    journal = Journal(tmp_path / "journal.sqlite")
    root = source(1)
    assert journal.journal_sources([root]) == 1
    assert journal.journal_sources([root]) == 0

    children = [
        source(10 + i, parent=root.source_id, kind=kind)
        for i, kind in enumerate(("attachment", "ics", "invitation_card", "linked_page"))
    ]
    assert journal.journal_sources(children) == 4
    rows = journal.source_rows()
    assert len(rows) == 5
    for row in rows[1:]:
        assert row["parent_source_id"] == root.source_id
        assert row["extraction_status"] == "extracted"
        assert row["extractor_version"] == "fixture-v1"


def test_failed_extraction_is_visible_but_never_offered_to_writer(tmp_path):
    journal = Journal(tmp_path / "journal.sqlite")
    failed = source(8, kind="attachment")
    failed = SourceEnvelope(**{
        **failed.__dict__, "extraction_status": "failed", "body": ""})
    journal.journal_sources([failed])
    assert journal.queue_status(failed.source_id) == "failed"
    assert journal.claim_batch(40, NOW) == []


def test_batch_is_half_urgent_and_half_oldest_and_reports_backlog(tmp_path):
    journal = Journal(tmp_path / "journal.sqlite")
    old = [source(i) for i in range(1, 21)]
    urgent = [
        source(100 + i, source_date=NOW + timedelta(days=i % 14))
        for i in range(20)
    ]
    journal.journal_sources(old + urgent)
    claimed = journal.claim_batch(40, NOW)
    assert len(claimed) == 40
    assert sum(item.source_date is not None for item in claimed) == 20
    progress = journal.queue_progress(NOW)
    assert progress["claimed"] == 40
    assert progress["pending"] == 0
    assert progress["oldest_pending_age_seconds"] is None


def test_369_sources_are_all_journaled_and_drain_in_twelve_batches(tmp_path):
    journal = Journal(tmp_path / "journal.sqlite")
    journal.journal_sources([source(i) for i in range(369)])
    processed = 0
    for _ in range(12):
        batch = journal.claim_batch(40, NOW)
        processed += len(batch)
        for item in batch:
            journal.finish_source(item.source_id, f"decision-{item.source_id}")
    assert processed == 369
    assert journal.queue_progress(NOW)["pending"] == 0


def test_corrupt_database_is_quarantined_without_blank_rebuild(tmp_path):
    path = tmp_path / "journal.sqlite"
    path.write_bytes(b"not sqlite")
    result = Journal.open_checked(path, now=NOW)
    assert result.journal is None
    assert result.failure["code"] == "corrupt_shadow_journal"
    assert not path.exists()
    corrupt = list(tmp_path.glob("journal.sqlite.corrupt-20260907T120000Z"))
    assert len(corrupt) == 1
    assert not list(tmp_path.glob("*.sqlite-wal"))


def test_old_plain_json_is_artifact_and_never_a_seed(tmp_path):
    old = tmp_path / "family.plain.json"
    old.write_text('{"rows":{"old":{"title":"unverified"}}}')
    journal = Journal(tmp_path / "journal.sqlite")
    moved = journal.preserve_plain_artifact(old, NOW)
    assert moved and os.path.exists(moved)
    assert not old.exists()
    assert journal.fact_rows() == []
    assert journal.preserve_plain_artifact(old, NOW) is None


def test_structured_extraction_splits_each_attachment_without_changing_body():
    text = "[calendar.pdf]\nFirst day Sep 10\n\n[forms.pdf]\nWaiver due Sep 8"
    assert split_extracted_chunks(text, "attachment.pdf") == [
        ("calendar.pdf", "First day Sep 10"),
        ("forms.pdf", "Waiver due Sep 8"),
    ]


def test_mime_inventory_keeps_failed_attachments_and_invitation_cards():
    payload = {"parts": [
        {"mimeType": "application/pdf", "filename": "calendar.pdf",
         "body": {"attachmentId": "a1"}},
        {"mimeType": "text/calendar", "filename": "",
         "body": {"attachmentId": "a2"}},
    ]}
    assert mime_source_inventory(payload) == [
        {"kind": "attachment", "locator": "a1", "title": "calendar.pdf",
         "mime_type": "application/pdf"},
        {"kind": "invitation_card", "locator": "a2",
         "title": "invitation card", "mime_type": "text/calendar"},
    ]


def test_html_link_inventory_records_every_reachable_page_without_interpreting():
    html = ('<a href="https://school.example/calendar">Calendar</a>'
            '<a href="mailto:teacher@example.com">Email</a>'
            '<a href="https://app.example/family">Family app</a>')
    assert html_link_inventory(html) == [
        "https://school.example/calendar", "https://app.example/family"]


def test_household_intake_reads_every_member_and_paginates():
    class Reader:
        def household_members(self, household_id):
            return [
                {"id": "u1", "email": "one@example.com", "household_id": household_id},
                {"id": "u2", "email": "two@example.com", "household_id": household_id},
            ]

    class Mailbox:
        def __init__(self, user_id):
            self.user_id = user_id

        def iter_email_details(self, since, include_source_parts):
            assert include_source_parts is True
            for number in range(205):
                yield {
                    "id": f"{self.user_id}-{number}",
                    "threadId": f"thread-{number}",
                    "subject": f"School item {number}",
                    "date": "Sun, 07 Sep 2026 12:00:00 +0000",
                    "source_body": "Body",
                    "body": "Body",
                    "source_parts": [],
                }

    result = collect_household_sources(
        Reader(), "hh", NOW - timedelta(days=10),
        gmail_factory=lambda member: Mailbox(member["id"]), now=NOW)
    assert len(result.sources) == 410
    assert result.accounts_attempted == ["u1", "u2"]


def test_google_summary_email_is_excluded_as_evidence():
    class Reader:
        def household_members(self, household_id):
            return [{"id": "u", "email": "p@example.com",
                     "household_id": household_id}]

    class Mailbox:
        def iter_email_details(self, since, include_source_parts):
            yield {"id": "summary", "threadId": "s", "subject": "Your daily agenda summary",
                   "sender": "Google Calendar <calendar-notification@google.com>",
                   "date": "Sun, 07 Sep 2026 12:00:00 +0000", "body": "Events",
                   "source_body": "Events", "source_parts": []}

    result = collect_household_sources(
        Reader(), "hh", NOW - timedelta(days=1),
        gmail_factory=lambda member: Mailbox(), now=NOW)
    assert result.sources == []
    assert result.excluded == [{"user_id": "u", "kind": "google_summary",
                                "source_id": "summary"}]


def test_calendar_json_scopes_are_read_as_existing_permission():
    mailbox = GoogleCalendarMailbox(
        object(), '["https://www.googleapis.com/auth/calendar.events"]')
    assert mailbox.can_read_events() is True
    assert not hasattr(mailbox, "insert")
    assert not hasattr(mailbox, "update")
    assert not hasattr(mailbox, "delete")
