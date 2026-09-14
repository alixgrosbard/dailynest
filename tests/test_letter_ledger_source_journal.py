import os
import sqlite3
import base64
import importlib.util
import pytest
from pathlib import Path
from datetime import datetime, timedelta, timezone

from letter_ledger_sources import (
    ExtractedSource, GmailMailbox, SourceEnvelope, child_envelopes,
    collect_household_sources,
    GoogleCalendarMailbox, html_link_inventory, ics_event_inventory,
    mime_source_inventory, split_extracted_chunks,
    stable_source_id, segment_source,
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
    assert progress["oldest_pending_age_seconds"] is not None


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


def test_quarantine_blocks_every_later_open_until_explicit_rebuild(tmp_path):
    path = tmp_path / "journal.sqlite"
    path.write_bytes(b"not sqlite")
    first = Journal.open_checked(path, now=NOW)
    second = Journal.open_checked(path, now=NOW + timedelta(days=1))
    assert first.journal is None
    assert second.journal is None
    assert second.failure["code"] == "quarantined_shadow_journal"
    rebuilt = Journal.open_checked(path, now=NOW + timedelta(days=1),
                                   allow_rebuild=True)
    assert rebuilt.journal is not None
    rebuilt.journal.close()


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


def test_ics_event_headers_stay_inside_the_ics_source():
    text = ("[schedule.ics]\n[Calendar invite: Soccer]\nWhen: September 8\n"
            "[Calendar invite: Piano]\nWhen: September 9")
    assert split_extracted_chunks(text, "invite.ics") == [
        ("schedule.ics", "[Calendar invite: Soccer]\nWhen: September 8\n"
                         "[Calendar invite: Piano]\nWhen: September 9")]


def test_ics_event_inventory_preserves_cancellation_and_parent_lineage():
    raw = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:soccer-1\n"
           "RECURRENCE-ID:20260915T210000Z\nSTATUS:CANCELLED\n"
           "SUMMARY:Soccer practice\nEND:VEVENT\nEND:VCALENDAR")
    events = ics_event_inventory(raw, "ics:invite")
    assert events[0]["status"] == "CANCELLED"
    parts = [ExtractedSource(kind="ics", locator="ics:invite",
                             title="invite.ics", body=raw,
                             metadata={"locator": "ics:invite"}),
             ExtractedSource(kind="ics_event", locator="ics:invite:event:0",
                             title="Soccer practice", body=events[0]["raw"],
                             metadata={"parent_locator": "ics:invite",
                                       **events[0]})]
    children = child_envelopes(source(0), parts)
    raw_child = next(row for row in children if row.kind == "ics")
    event_child = next(row for row in children if row.kind == "ics_event")
    assert event_child.parent_source_id == raw_child.source_id


def test_gmail_ics_extraction_keeps_raw_cancelled_event(monkeypatch):
    path = Path(__file__).parent.parent / "gmail_client.py"
    spec = importlib.util.spec_from_file_location("gmail_client_ics_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    raw = ("BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:soccer-1\n"
           "STATUS:CANCELLED\nSUMMARY:Soccer practice\n"
           "END:VEVENT\nEND:VCALENDAR")
    payload = {"mimeType": "multipart/mixed", "parts": [{
        "mimeType": "text/calendar", "filename": "soccer.ics",
        "body": {"data": base64.urlsafe_b64encode(raw.encode()).decode()}}]}
    client = object.__new__(module.GmailClient)
    monkeypatch.setenv("ICS_HARDENING_ENABLED", "1")
    client._extract_ics_attachments(payload, "message-1")
    assert client._last_ics_raw_parts[0]["body"] == raw
    assert ics_event_inventory(
        client._last_ics_raw_parts[0]["body"], "ics")[0]["status"] == "CANCELLED"


def test_provider_checkpoint_is_not_derived_from_email_date(tmp_path):
    journal = Journal(tmp_path / "journal.sqlite")
    future = source(1)
    future = SourceEnvelope(**{**future.__dict__,
        "observed_at": datetime(2035, 1, 1, tzinfo=timezone.utc)})
    journal.journal_sources([future])
    assert journal.source_cursor("u-1", "gmail") is None
    journal.set_source_checkpoint("u-1", "gmail", NOW)
    assert journal.source_cursor("u-1", "gmail") == NOW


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


def test_mime_inventory_keeps_unnamed_images_for_failed_extraction_rows():
    payload = {"mimeType": "multipart/related", "parts": [{
        "mimeType": "image/png", "filename": "", "body": {"attachmentId": "img1"}}]}
    assert mime_source_inventory(payload) == [{
        "kind": "attachment", "locator": "img1", "title": "image/png",
        "mime_type": "image/png"}]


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
    assert len(result.sources) == 1
    assert result.sources[0].extraction_status == "excluded"
    assert result.sources[0].metadata["excluded_reason"] == "google_summary"
    assert result.excluded == [{"user_id": "u", "kind": "google_summary",
                                "source_id": "summary"}]


def test_dailynest_letter_is_preserved_as_excluded_observation():
    class Reader:
        def household_members(self, household_id):
            return [{"id": "u", "email": "p@example.com",
                     "household_id": household_id}]

    class Mailbox:
        def iter_email_details(self, since, include_source_parts):
            yield {"id": "ours", "threadId": "ours", "subject": "Your DailyNest",
                   "sender": "DailyNest <hello@dailynest.io>",
                   "date": "Sun, 07 Sep 2026 12:00:00 +0000",
                   "body": "Your week, handled. dailynest.io/email/1",
                   "source_body": "Your week, handled. dailynest.io/email/1",
                   "source_parts": []}

    result = collect_household_sources(
        Reader(), "hh", NOW - timedelta(days=1),
        gmail_factory=lambda member: Mailbox(), now=NOW)
    assert len(result.sources) == 1
    assert result.sources[0].extraction_status == "excluded"
    assert result.sources[0].metadata["excluded_reason"] == "dailynest_letter"


def test_child_observation_identity_keeps_each_parent_revision():
    first = source(1)
    second = SourceEnvelope(**{**first.__dict__,
        "source_id": "src_second", "observed_at": NOW + timedelta(hours=1)})
    part = ExtractedSource(kind="linked_page", locator="https://school.example",
                           title="Calendar", body="Field Day Sep 10",
                           extractor_version="web-v1")
    first_child = child_envelopes(first, [part])[0]
    second_child = child_envelopes(second, [part])[0]
    assert first_child.source_id != second_child.source_id
    assert first_child.parent_source_id == first.source_id
    assert second_child.parent_source_id == second.source_id


def test_source_segments_are_bounded_lossless_and_revision_specific():
    parent = SourceEnvelope(**{**source(1).__dict__,
        "body": "first paragraph\n\n" + "x" * 31 + "\n\nlast paragraph",
        "content_digest": ""})
    segments = segment_source(parent, 20)
    assert segments
    assert all(len(item.body) <= 20 for item in segments)
    assert "".join(item.body for item in segments) == parent.body
    assert [(item.metadata["core_start"], item.metadata["core_end"])
            for item in segments] == [(0, len(segments[0].body)),
                                      *[(sum(len(x.body) for x in segments[:i]),
                                         sum(len(x.body) for x in segments[:i + 1]))
                                        for i in range(1, len(segments))]]
    assert all(item.parent_source_id == parent.source_id for item in segments)
    changed = SourceEnvelope(**{**parent.__dict__, "source_id": "revision-2"})
    assert [x.source_id for x in segment_source(changed, 20)] != [
        x.source_id for x in segments]


def test_parent_completes_only_after_every_segment_and_retry_survives_restart(tmp_path):
    path = tmp_path / "journal.sqlite"
    journal = Journal(path)
    parent = SourceEnvelope(**{**source(1).__dict__, "body": "a" * 45,
                               "content_digest": ""})
    journal.journal_sources([parent])
    segments = journal.segment_pending_source(parent.source_id, 20)
    assert journal.queue_status(parent.source_id) == "segmented"
    journal.finish_source(segments[0].source_id, "d1")
    journal.release_source(segments[1].source_id, "invalid decision")
    journal.close()
    journal = Journal(path)
    assert journal.queue_status(parent.source_id) == "segmented"
    assert journal.queue_status(segments[1].source_id) == "pending"
    for index, item in enumerate(segments[1:], 2):
        journal.finish_source(item.source_id, f"d{index}")
    assert journal.queue_status(parent.source_id) == "completed"


def test_segmentation_parent_and_manifest_are_one_transaction(tmp_path):
    journal = Journal(tmp_path / "journal.sqlite")
    parent = SourceEnvelope(**{**source(1).__dict__, "body": "a" * 45,
                               "content_digest": ""})
    journal.journal_sources([parent])
    journal.connection.execute("""
        CREATE TRIGGER fail_second_segment BEFORE INSERT ON source_records
        WHEN json_extract(NEW.metadata, '$.segment_index') = 1
        BEGIN SELECT RAISE(ABORT, 'simulated crash'); END
    """)
    with pytest.raises(sqlite3.IntegrityError):
        journal.segment_pending_source(parent.source_id, 20)
    assert journal.queue_status(parent.source_id) == "pending"
    assert [row for row in journal.source_rows()
            if row["parent_source_id"] == parent.source_id] == []


def test_nested_segment_parents_reconcile_to_fixed_point(tmp_path):
    journal = Journal(tmp_path / "journal.sqlite")
    parent = SourceEnvelope(**{**source(1).__dict__, "body": "a" * 100,
                               "content_digest": ""})
    journal.journal_sources([parent])
    children = journal.segment_pending_source(parent.source_id, 40)
    leaves = journal.segment_pending_source(children[0].source_id, 15)
    for item in leaves + children[1:]:
        journal.finish_source(item.source_id, "valid")
    assert journal.queue_status(children[0].source_id) == "completed"
    assert journal.queue_status(parent.source_id) == "completed"


def test_html_link_inventory_does_not_silently_cap_sources():
    html = "".join(f'<a href="https://example.com/{i}">{i}</a>' for i in range(75))
    assert len(html_link_inventory(html)) == 75


def test_gmail_link_targets_the_owning_mailbox_and_exact_internal_id():
    class Reader:
        def household_members(self, household_id):
            return [{"id": "u", "email": "parent+school@example.com"}]
    class Mailbox:
        def iter_email_details(self, **kwargs):
            yield {"id": "id/with?chars", "subject": "School", "body": "Body"}
    result = collect_household_sources(
        Reader(), "hh", NOW, lambda member: Mailbox(), now=NOW)
    assert result.sources[0].source_url == (
        "https://mail.google.com/mail/u/?authuser=parent%2Bschool%40example.com"
        "#all/id%2Fwith%3Fchars")


def test_calendar_survives_gmail_failure_and_calendar_identity_includes_calendar():
    class Reader:
        def household_members(self, household_id):
            return [{"id": "u", "email": "p@example.com"}]
    class Calendar:
        def can_read_events(self): return True
        def iter_events(self, **kwargs):
            for calendar_id in ("one", "two"):
                yield {"id": "same", "calendar_id": calendar_id,
                       "updated": "2026-09-01T10:00:00Z", "summary": "Event"}
    result = collect_household_sources(
        Reader(), "hh", NOW, lambda member: (_ for _ in ()).throw(RuntimeError()),
        now=NOW, calendar_factory=lambda member: Calendar())
    calendars = [x for x in result.sources if x.kind == "google_calendar"]
    assert len({x.source_id for x in calendars}) == 2
    assert all(x.observed_at == datetime(2026, 9, 1, 10, tzinfo=timezone.utc)
               for x in calendars)


def test_missing_gmail_message_id_marks_account_incomplete():
    class Reader:
        def household_members(self, household_id): return [{"id": "u"}]
    class Mailbox:
        def iter_email_details(self, **kwargs): yield {"subject": "lost"}
    result = collect_household_sources(Reader(), "hh", NOW,
                                       lambda member: Mailbox(), now=NOW)
    assert result.completed_gmail_accounts == []
    assert result.unsupported[-1]["reason"] == "missing_message_id"


def test_failed_gmail_detail_does_not_collide_with_later_empty_body_recovery(tmp_path):
    class Reader:
        def household_members(self, household_id):
            return [{"id": "u", "email": "p@example.com"}]
    class Mailbox:
        def __init__(self, failed): self.failed = failed
        def iter_email_details(self, **kwargs):
            if self.failed:
                yield {"id": "same", "_detail_error": "detail_fetch_failed"}
            else:
                yield {"id": "same", "threadId": "same", "subject": "Field Day",
                       "date": "Tue, 08 Sep 2026 12:00:00 +0000", "body": "",
                       "source_body": "", "source_parts": []}
    journal = Journal(tmp_path / "journal.sqlite")
    failed = collect_household_sources(
        Reader(), "hh", NOW, lambda member: Mailbox(True), now=NOW).sources[0]
    recovered = collect_household_sources(
        Reader(), "hh", NOW, lambda member: Mailbox(False), now=NOW).sources[0]
    assert failed.source_id != recovered.source_id
    journal.journal_sources([failed])
    journal.journal_sources([recovered])
    assert journal.queue_status(failed.source_id) == "superseded"
    assert journal.queue_status(recovered.source_id) == "pending"
    assert len(journal.source_rows()) == 2


def test_recovered_gmail_root_does_not_supersede_failed_attachment(tmp_path):
    journal = Journal(tmp_path / "journal.sqlite")
    failed_root = SourceEnvelope(**{**source(1).__dict__,
        "gmail_id": "same", "extraction_status": "failed",
        "metadata": {"retry_reason": "detail_fetch_failed"}})
    failed_pdf = SourceEnvelope(**{**source(2, parent=failed_root.source_id,
                                                kind="attachment").__dict__,
        "gmail_id": "same", "extraction_status": "failed"})
    recovered = SourceEnvelope(**{**failed_root.__dict__,
        "source_id": "recovered-root", "body": "Recovered body",
        "content_digest": "", "extraction_status": "extracted", "metadata": {}})
    journal.journal_sources([failed_root, failed_pdf])
    journal.journal_sources([recovered])
    assert journal.queue_status(failed_root.source_id) == "superseded"
    assert journal.queue_status(failed_pdf.source_id) == "failed"
    assert journal.queue_status(recovered.source_id) == "pending"


def test_reobserved_existing_success_supersedes_later_failure(tmp_path):
    journal = Journal(tmp_path / "journal.sqlite")
    success = SourceEnvelope(**{**source(1).__dict__, "gmail_id": "same"})
    failed = SourceEnvelope(**{**success.__dict__, "source_id": "failed-revision",
        "extraction_status": "failed", "metadata": {
            "retry_reason": "detail_fetch_ValueError"}})
    journal.journal_sources([success])
    journal.journal_sources([failed])
    assert journal.queue_status(failed.source_id) == "failed"
    assert journal.journal_sources([success]) == 0
    assert journal.queue_status(failed.source_id) == "superseded"


def test_expired_claim_is_recovered_and_not_reported_as_empty(tmp_path):
    journal = Journal(tmp_path / "journal.sqlite")
    item = source(1)
    journal.journal_sources([item])
    journal.claim_batch(1, NOW)
    assert journal.queue_progress(NOW + timedelta(hours=2))["claimed"] == 1
    recovered = journal.claim_batch(1, NOW + timedelta(hours=2), lease_seconds=60)
    assert [row.source_id for row in recovered] == [item.source_id]


def test_event_only_calendar_scope_reads_primary_without_calendar_list(monkeypatch):
    calls = []

    class Execute:
        def __init__(self, payload): self.payload = payload
        def execute(self): return self.payload
    class Events:
        def list(self, **kwargs):
            calls.append(("events", kwargs["calendarId"]))
            return Execute({"items": []})
    class CalendarList:
        def list(self, **kwargs):
            calls.append(("calendarList", None))
            return Execute({"items": []})
    class Service:
        def events(self): return Events()
        def calendarList(self): return CalendarList()

    import googleapiclient.discovery
    monkeypatch.setattr(googleapiclient.discovery, "build", lambda *a, **k: Service())
    mailbox = GoogleCalendarMailbox(
        object(), ["https://www.googleapis.com/auth/calendar.events.readonly"])
    assert list(mailbox.iter_events(NOW, NOW + timedelta(days=1))) == []
    assert calls == [("events", "primary")]


def test_gmail_detail_failure_is_returned_as_durable_retry_work():
    class Messages:
        def list(self, **kwargs):
            class Call:
                def execute(self): return {"messages": [{"id": "lost"}]}
            return Call()
    class Users:
        def messages(self): return Messages()
    class Service:
        def users(self): return Users()
    class Client:
        service = Service()
        def _get_email_details(self, message_id, include_source_parts):
            return None
    rows = list(GmailMailbox(Client()).iter_email_details(NOW, True))
    assert rows == [{"id": "lost", "_detail_error": "detail_fetch_failed"}]


def test_gmail_detail_exception_keeps_failed_id_and_continues_later_messages():
    class Messages:
        def list(self, **kwargs):
            class Call:
                def execute(self): return {"messages": [{"id": "bad"}, {"id": "good"}]}
            return Call()
    class Users:
        def messages(self): return Messages()
    class Service:
        def users(self): return Users()
    class Client:
        service = Service()
        def _get_email_details(self, message_id, include_source_parts):
            if message_id == "bad": raise ValueError("private parser detail")
            return {"id": "good", "body": "School"}
    rows = list(GmailMailbox(Client()).iter_email_details(NOW, True))
    assert rows == [
        {"id": "bad", "_detail_error": "detail_fetch_ValueError"},
        {"id": "good", "body": "School"},
    ]


def test_intake_persists_each_account_before_a_later_account_fails():
    persisted = []
    class Reader:
        def household_members(self, household_id):
            return [{"id": "u1"}, {"id": "u2"}]
    class Mailbox:
        def __init__(self, user_id): self.user_id = user_id
        def iter_email_details(self, since, include_source_parts):
            if self.user_id == "u2":
                raise RuntimeError("disconnected")
            yield {"id": "m1", "threadId": "t1", "subject": "Field Day",
                   "date": "Sun, 07 Sep 2026 12:00:00 +0000",
                   "body": "Field Day Sep 10", "source_parts": []}
    result = collect_household_sources(
        Reader(), "hh", NOW - timedelta(days=1),
        gmail_factory=lambda member: Mailbox(member["id"]), now=NOW,
        on_sources=lambda rows: persisted.extend(rows))
    assert [row.gmail_id for row in persisted] == ["m1"]
    assert result.unsupported[-1]["reason"] == "RuntimeError"


def test_intake_budget_stops_after_persisting_admitted_sources():
    class Reader:
        def household_members(self, household_id): return [{"id": "u"}]
    class Mailbox:
        def iter_email_details(self, since, include_source_parts):
            yield {"id": "first", "threadId": "first", "subject": "Field Day",
                   "body": "Field Day Sep 10", "source_parts": [],
                   "source_link_inventory": {
                       "unfetched_count": 500,
                       "unfetched_sample": ["https://tracking.example/0"]}}
            yield {"id": "second", "threadId": "second", "subject": "Picture Day",
                   "body": "Picture Day Sep 11", "source_parts": []}

    checks = iter([False, False, True])
    persisted = []
    result = collect_household_sources(
        Reader(), "hh", NOW, lambda member: Mailbox(), now=NOW,
        should_stop=lambda: next(checks), on_sources=persisted.extend)

    assert [source.gmail_id for source in persisted] == ["first"]
    assert persisted[0].metadata["source_link_inventory"] == {
        "unfetched_count": 500,
        "unfetched_sample": ["https://tracking.example/0"]}
    assert result.intake_complete is False
    assert result.stop_reason == "intake_budget"


def test_intake_budget_stops_before_calendar_enumeration():
    class Reader:
        def household_members(self, household_id): return [{"id": "u"}]
    class Mailbox:
        def iter_email_details(self, since, include_source_parts): return iter(())
    class Calendar:
        def can_read_events(self): return True
        def iter_events(self, since, until):
            yield {"id": "event", "updated": "2026-09-08T00:00:00Z",
                   "summary": "Field Day"}

    checks = iter([False, False, False, False, True])
    result = collect_household_sources(
        Reader(), "hh", NOW, lambda member: Mailbox(), now=NOW,
        calendar_factory=lambda member: Calendar(), should_stop=lambda: next(checks))

    assert result.sources == []
    assert result.intake_complete is False
    assert result.stop_reason == "intake_budget"


def test_intake_budget_stops_before_starting_any_provider_work():
    calls = []

    class Reader:
        def household_members(self, household_id): return [{"id": "u"}]

        def published_calendars(self, household_id):
            calls.append("published_calendars")
            return []

    def unexpected_gmail_factory(member):
        calls.append("gmail")
        return None

    def unexpected_calendar_factory(member):
        calls.append("calendar")
        return None

    result = collect_household_sources(
        Reader(), "hh", NOW, unexpected_gmail_factory, now=NOW,
        calendar_factory=unexpected_calendar_factory, should_stop=lambda: True)

    assert result.sources == []
    assert calls == []
    assert result.intake_complete is False
    assert result.stop_reason == "intake_budget"


def test_calendar_json_scopes_are_read_as_existing_permission():
    mailbox = GoogleCalendarMailbox(
        object(), '["https://www.googleapis.com/auth/calendar.events"]')
    assert mailbox.can_read_events() is True
    assert not hasattr(mailbox, "insert")
    assert not hasattr(mailbox, "update")
    assert not hasattr(mailbox, "delete")


def test_gmail_checkpoint_resumes_mid_page_without_skipping_messages():
    class Messages:
        def __init__(self): self.calls = []
        def list(self, **kwargs):
            self.calls.append(kwargs)
            class Call:
                def execute(self):
                    return {"messages": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}
            return Call()
    class Users:
        def __init__(self, messages): self._messages = messages
        def messages(self): return self._messages
    class Service:
        def __init__(self, messages): self._users = Users(messages)
        def users(self): return self._users
    class Client:
        def __init__(self, messages): self.service = Service(messages)
        def _get_email_details(self, message_id, include_source_parts):
            return {"id": message_id, "body": message_id}
    messages = Messages()
    mailbox = GmailMailbox(Client(messages))
    first = list(mailbox.iter_email_details(NOW, True, until=NOW,
                                             emit_checkpoint=True))
    state = first[1]["_scan_checkpoint"]
    resumed = list(mailbox.iter_email_details(NOW, True, until=NOW,
                                               checkpoint=state,
                                               emit_checkpoint=True))
    assert [row["id"] for row in resumed] == ["c"]
    assert len(messages.calls) == 2


def test_gmail_checkpoint_replays_when_page_membership_changes():
    class Messages:
        def __init__(self): self.calls = 0
        def list(self, **kwargs):
            self.calls += 1
            ids = (["a", "b", "c"] if self.calls == 1 else
                   ["a", "new", "b", "c"])
            class Call:
                def execute(self): return {"messages": [{"id": value} for value in ids]}
            return Call()
    class Users:
        def __init__(self, messages): self.messages_obj = messages
        def messages(self): return self.messages_obj
    class Service:
        def __init__(self, messages): self.users_obj = Users(messages)
        def users(self): return self.users_obj
    class Client:
        def __init__(self, messages): self.service = Service(messages)
        def _get_email_details(self, message_id, include_source_parts):
            return {"id": message_id, "body": message_id}
    messages = Messages()
    mailbox = GmailMailbox(Client(messages))
    first = next(mailbox.iter_email_details(NOW, True, until=NOW,
                                              emit_checkpoint=True))
    resumed = list(mailbox.iter_email_details(
        NOW, True, until=NOW, checkpoint=first["_scan_checkpoint"],
        emit_checkpoint=True))
    assert [row["id"] for row in resumed] == ["a", "new", "b", "c"]


def test_checkpoint_callback_runs_after_source_callback():
    class Reader:
        def household_members(self, household_id): return [{"id": "u"}]
    class Mailbox:
        def iter_email_details(self, since, include_source_parts, until=None,
                               checkpoint=None, emit_checkpoint=False):
            yield {"id": "m", "threadId": "t", "subject": "School",
                   "body": "School", "source_parts": [],
                   "_scan_checkpoint": {"item_index": 1}}
    order = []
    result = collect_household_sources(
        Reader(), "hh", NOW, lambda member: Mailbox(), now=NOW,
        on_sources=lambda rows: order.append("sources"),
        on_checkpoint=lambda account, state: order.append("checkpoint"))
    assert result.sources and order == ["sources", "checkpoint"]


def test_provider_timeout_is_applied_to_native_transport_boundary():
    class Reader:
        def household_members(self, household_id): return [{"id": "u"}]
    class Mailbox:
        timeout = None
        def set_request_timeout(self, seconds): self.timeout = seconds
        def iter_email_details(self, since, include_source_parts, until=None,
                               checkpoint=None, emit_checkpoint=False):
            yield {"id": "late", "body": "School", "source_parts": []}
    mailbox = Mailbox()
    result = collect_household_sources(
        Reader(), "hh", NOW, lambda member: mailbox, now=NOW,
        provider_timeout_seconds=0.005)
    assert mailbox.timeout == 0.005
    assert result.intake_complete is True


def test_failed_detail_is_retried_before_scan_high_water(tmp_path):
    class Reader:
        def household_members(self, household_id): return [{"id": "u"}]
    class Mailbox:
        attempts = 0
        def iter_email_details(self, since, include_source_parts, until=None,
                               checkpoint=None, emit_checkpoint=False,
                               retry_ids=None):
            if retry_ids:
                Mailbox.attempts += 1
                yield {"id": retry_ids[0], "body": "Recovered", "source_parts": [],
                       "_retry_message_id": retry_ids[0]}
                return
            yield {"id": "m", "threadId": "t", "subject": "School",
                   "body": "", "source_parts": [],
                   "_detail_error": "detail_fetch_failed",
                   "_scan_checkpoint": {"item_index": 1, "scan_since": utc_iso(NOW),
                                         "scan_until": utc_iso(NOW)}}
    from letter_ledger_sources import utc_iso
    state = {"item_index": 1, "scan_since": utc_iso(NOW),
             "scan_until": utc_iso(NOW), "retry_message_ids": []}
    saved = []
    first = collect_household_sources(
        Reader(), "hh", NOW, lambda member: Mailbox(), now=NOW,
        scan_state_for_account=lambda account: state,
        on_sources=lambda rows: None,
        on_checkpoint=lambda account, value: (saved.append(value), state.update(value)))
    assert first.completed_gmail_accounts == []
    assert state["retry_message_ids"] == ["m"]
    second = collect_household_sources(
        Reader(), "hh", NOW, lambda member: Mailbox(), now=NOW,
        scan_state_for_account=lambda account: state,
        on_sources=lambda rows: None,
        on_checkpoint=lambda account, value: state.update(value))
    assert second.intake_complete is True
    assert Mailbox.attempts == 1
    assert state["retry_message_ids"] == []
