from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
import sqlite3
from tests.neutral_db import connect as neutral_connect
import threading
import time
from unittest.mock import MagicMock

import pytest

import main
import oneshot_digest
from briefing_checkpoints import CheckpointContext, Checkpoints
from database import Database


def real_gmail_client_class():
    path = Path(__file__).parents[1] / "gmail_client.py"
    spec = importlib.util.spec_from_file_location("checkpoint_real_gmail_client", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.GmailClient


NOW = datetime(2026, 9, 11, 12, 0, tzinfo=timezone.utc)


class Execute:
    def __init__(self, value=None, error=None):
        self.value = value
        self.error = error

    def execute(self):
        if self.error:
            raise self.error
        return self.value


class Messages:
    def __init__(self, gmail):
        self.gmail = gmail

    def list(self, **kwargs):
        token = kwargs.get("pageToken")
        self.gmail.list_calls.append(token)
        value = self.gmail.pages[token]
        return Execute(error=value if isinstance(value, Exception) else None,
                       value=None if isinstance(value, Exception) else value)


class Users:
    def __init__(self, gmail):
        self.gmail = gmail

    def messages(self):
        return Messages(self.gmail)


class Service:
    def __init__(self, gmail):
        self.gmail = gmail

    def users(self):
        return Users(self.gmail)


class FakeGmail:
    def __init__(self, pages, details, fail_once=(), delays=None):
        self.pages = pages
        self.details = details
        self.fail_once = set(fail_once)
        self.list_calls = []
        self.detail_calls = []
        self.completed_calls = []
        self.delays = delays or {}
        self.service = Service(self)

    def _get_email_details(self, message_id):
        self.detail_calls.append(message_id)
        if self.delays.get(message_id):
            time.sleep(self.delays[message_id])
        if message_id in self.fail_once:
            self.fail_once.remove(message_id)
            raise RuntimeError("attachment interrupted")
        self.completed_calls.append(message_id)
        return self.details[message_id]


def details(message_id):
    return {
        "id": message_id, "threadId": "t-" + message_id,
        "sender": "school@example.org", "subject": message_id,
        "date": "Thu, 11 Sep 2026 08:00:00 -0400",
        "body": "body " + message_id, "raw_html": "",
    }


def context(tmp_path, owner="family-a", slot="2026-09-11T11:00:00-04:00",
            manifest=None):
    path = tmp_path / "resume.db"
    Database(str(path))
    store = Checkpoints(str(path), enabled=True, lease_seconds=3600)
    claim = store.claim(owner, slot, "daily", 1, "worker",
                        input_manifest=manifest or {"mailbox": owner},
                        pipeline_version="source-test-v1")
    assert claim.acquired
    return CheckpointContext(store, claim.build_id, claim.lease_token)


def reopen(ctx):
    return CheckpointContext(
        Checkpoints(str(ctx.store.db_path), enabled=True, lease_seconds=3600),
        ctx.build_id, ctx.lease_token)


def fetch(gmail, ctx, cap=10, now=NOW):
    return oneshot_digest._fetch_window_emails(
        "user-a", 2, cap=cap, checkpoint_context=ctx,
        gmail_client=gmail, now=now)


def test_restart_after_source_commit_skips_completed_provider_call_and_keeps_order(tmp_path):
    ctx = context(tmp_path)
    first = FakeGmail(
        {None: {"messages": [{"id": "new", "version": "1"},
                              {"id": "old", "version": "1"},
                              {"id": "oldest", "version": "1"}]}},
        {"new": details("new"), "old": details("old"),
         "oldest": details("oldest")}, fail_once={"old"})
    with pytest.raises(RuntimeError, match="attachment interrupted"):
        fetch(first, ctx)
    assert set(first.detail_calls) == {"new", "old", "oldest"}
    with neutral_connect(ctx.store) as conn:
        statuses = {
            row[0].removeprefix("gmail-source-status:"): json.loads(row[1])["status"]
            for row in conn.execute(
                "SELECT stage_key, payload FROM briefing_checkpoints "
                "WHERE stage_key LIKE 'gmail-source-status:%'")
        }
    assert statuses == {"new": "complete", "old": "failed", "oldest": "complete"}

    second = FakeGmail({}, {"new": details("new"), "old": details("old"),
                            "oldest": details("oldest")})
    result = fetch(second, reopen(ctx),
                   now=datetime(2026, 9, 11, 12, 30, tzinfo=timezone.utc))

    assert second.list_calls == []
    assert second.detail_calls == ["old"]
    assert [item["gmail_id"] for item in result] == ["new", "old", "oldest"]
    with neutral_connect(ctx.store) as conn:
        failed_status = json.loads(conn.execute(
            "SELECT payload FROM briefing_checkpoints "
            "WHERE stage_key = 'gmail-source-status:old'").fetchone()[0])
    assert failed_status == {"status": "complete"}


def test_restart_after_page_commit_resumes_at_saved_cursor(tmp_path):
    ctx = context(tmp_path)
    first = FakeGmail(
        {None: {"messages": [{"id": "a", "version": "1"}],
                "nextPageToken": "p2"},
         "p2": RuntimeError("list interrupted")},
        {"a": details("a")})
    with pytest.raises(RuntimeError, match="list interrupted"):
        fetch(first, ctx)

    second = FakeGmail(
        {"p2": {"messages": [{"id": "b", "version": "1"}]}},
        {"a": details("a"), "b": details("b")})
    result = fetch(second, reopen(ctx))

    assert second.list_calls == ["p2"]
    assert second.detail_calls == ["b"]
    assert [item["gmail_id"] for item in result] == ["a", "b"]


def test_source_version_change_invalidates_only_that_result(tmp_path):
    ctx = context(tmp_path)
    first = FakeGmail(
        {None: {"messages": [{"id": "a", "version": "1"}]}},
        {"a": details("a")})
    assert fetch(first, ctx)[0]["body"] == "body a"

    # A different query scope creates a fresh manifest. The source cache sees
    # the new provider version and must refetch the message.
    second = FakeGmail(
        {None: {"messages": [{"id": "a", "version": "2"}]}},
        {"a": {**details("a"), "body": "updated"}})
    result = oneshot_digest._fetch_window_emails(
        "user-a", 3, cap=10, checkpoint_context=reopen(ctx),
        gmail_client=second, now=NOW)
    assert second.detail_calls == ["a"]
    assert result[0]["body"] == "updated"


def test_pre_ancestry_detail_checkpoint_is_refetched_on_resume(tmp_path):
    ctx = context(tmp_path)
    # Simulate a completed pre-change detail checkpoint.  It has no ancestry
    # headers and must not be reused by the new source binder.
    ctx.save('gmail-source:a', {
        'provider': 'gmail', 'source_id': 'a', 'source_version': {'version': '1'},
        'details_version': 1,
    }, details('a'))
    gmail = FakeGmail(
        {None: {'messages': [{'id': 'a', 'version': '1'}]}},
        {'a': {**details('a'), 'message_id': '<a@example.org>',
               'in_reply_to': '<root@example.org>'}})
    result = fetch(gmail, ctx)
    assert gmail.detail_calls == ['a']
    assert result[0]['message_id'] == '<a@example.org>'


def test_concurrent_source_completion_reassembles_gmail_order(tmp_path):
    ctx = context(tmp_path)
    fast_finished = threading.Event()
    gmail = FakeGmail(
        {None: {"messages": [{"id": "slow", "version": "1"},
                              {"id": "fast", "version": "1"}]}},
        {"slow": details("slow"), "fast": details("fast")})
    real_details = gmail._get_email_details

    def gated_details(message_id):
        # A short sleep loses the race when the worker is busy: the slow
        # call finishes before the other thread has even started. Hold the
        # slow call until its sibling has finished, which only happens if
        # the two fetches actually overlap.
        if message_id == "slow":
            assert fast_finished.wait(2), "the other fetch never finished"
        result = real_details(message_id)
        if message_id == "fast":
            fast_finished.set()
        return result

    gmail._get_email_details = gated_details

    result = fetch(gmail, ctx)

    assert gmail.completed_calls == ["fast", "slow"]
    assert [item["gmail_id"] for item in result] == ["slow", "fast"]


def test_build_identity_isolates_family_and_slot_source_results(tmp_path):
    first_ctx = context(tmp_path, owner="family-a")
    gmail = FakeGmail(
        {None: {"messages": [{"id": "same", "version": "1"}]}},
        {"same": details("same")})
    fetch(gmail, first_ctx)

    other_family = context(tmp_path, owner="family-b")
    other = FakeGmail(
        {None: {"messages": [{"id": "same", "version": "1"}]}},
        {"same": details("same")})
    fetch(other, other_family)
    assert other.detail_calls == ["same"]

    other_slot = context(tmp_path, owner="family-a",
                         slot="2026-09-12T11:00:00-04:00")
    later = FakeGmail(
        {None: {"messages": [{"id": "same", "version": "1"}]}},
        {"same": details("same")})
    fetch(later, other_slot)
    assert later.detail_calls == ["same"]


def test_attachment_failure_is_not_committed_and_retries(tmp_path):
    ctx = context(tmp_path)
    failed = FakeGmail(
        {None: {"messages": [{"id": "attachment", "version": "7"}]}},
        {"attachment": details("attachment")}, fail_once={"attachment"})
    with pytest.raises(RuntimeError):
        fetch(failed, ctx)

    retry = FakeGmail({}, {"attachment": details("attachment")})
    assert fetch(retry, reopen(ctx))[0]["gmail_id"] == "attachment"
    assert retry.detail_calls == ["attachment"]


def test_each_attachment_payload_commits_independently(tmp_path):
    ctx = context(tmp_path)
    GmailClient = real_gmail_client_class()
    client = GmailClient.__new__(GmailClient)
    client._PDF_FETCH_MAX_ATTEMPTS = 1
    client._briefing_checkpoint_context = ctx
    client.service = MagicMock()
    execute = client.service.users.return_value.messages.return_value \
        .attachments.return_value.get.return_value.execute
    execute.side_effect = [{"data": "saved-data"}, RuntimeError("offline")]

    assert client._fetch_attachment_data("mail", "good") == "saved-data"
    with pytest.raises(RuntimeError, match="offline"):
        client._fetch_attachment_data("mail", "bad")

    restarted = GmailClient.__new__(GmailClient)
    restarted._PDF_FETCH_MAX_ATTEMPTS = 1
    restarted._briefing_checkpoint_context = reopen(ctx)
    restarted.service = MagicMock()
    retry_execute = restarted.service.users.return_value.messages.return_value \
        .attachments.return_value.get.return_value.execute
    retry_execute.return_value = {"data": "retried-data"}

    assert restarted._fetch_attachment_data("mail", "good") == "saved-data"
    assert restarted._fetch_attachment_data("mail", "bad") == "retried-data"
    assert retry_execute.call_count == 1


def test_completed_attachment_extraction_is_reused_after_sibling_failure(tmp_path):
    ctx = context(tmp_path)
    GmailClient = real_gmail_client_class()
    client = GmailClient.__new__(GmailClient)
    client._briefing_checkpoint_context = ctx
    calls = []
    part = {"filename": "dates.pdf",
            "body": {"attachmentId": "attachment-one"}}

    value, completed = client._checkpoint_attachment_part(
        "pdf", "mail", part, 0, "extractor-v1",
        lambda _part: calls.append("pdf") or {"text": "dates", "errored": 0},
        lambda result: result.get("errored") == 0)
    assert completed is True
    assert value["text"] == "dates"

    restarted = GmailClient.__new__(GmailClient)
    restarted._briefing_checkpoint_context = reopen(ctx)
    value, completed = restarted._checkpoint_attachment_part(
        "pdf", "mail", part, 0, "extractor-v1",
        lambda _part: calls.append("repeated") or {"text": "wrong"},
        lambda result: result.get("errored") == 0)

    assert completed is True
    assert value["text"] == "dates"
    assert calls == ["pdf"]


def test_errored_pdf_extraction_is_never_cached(tmp_path):
    ctx = context(tmp_path)
    GmailClient = real_gmail_client_class()
    client = GmailClient.__new__(GmailClient)
    client._briefing_checkpoint_context = ctx
    part = {"mimeType": "application/pdf", "filename": "bad.pdf",
            "body": {"attachmentId": "bad", "size": 12}}
    calls = []

    def producer(_part):
        calls.append("called")
        return {"text": "", "parts": 1, "errored": 1, "empty": 0,
                "ocred": 0, "empty_filenames": []}

    for _ in range(2):
        value, completed = client._checkpoint_attachment_part(
            "pdf", "mail", part, 0, "extractor-v1", producer,
            lambda result: result.get("errored") == 0)
        assert completed is False
        assert value["errored"] == 1
    assert calls == ["called", "called"]


def test_empty_attachment_provider_response_is_retried(tmp_path):
    ctx = context(tmp_path)
    GmailClient = real_gmail_client_class()
    client = GmailClient.__new__(GmailClient)
    client._PDF_FETCH_MAX_ATTEMPTS = 1
    client._briefing_checkpoint_context = ctx
    client.service = MagicMock()
    execute = client.service.users.return_value.messages.return_value \
        .attachments.return_value.get.return_value.execute
    execute.side_effect = [{"data": ""}, {"data": "later-data"}]

    assert client._fetch_attachment_data("mail", "empty") is None
    assert client._fetch_attachment_data("mail", "empty") == "later-data"
    assert execute.call_count == 2


def test_attachment_parts_checkpoint_by_identity_and_keep_mime_order(tmp_path):
    ctx = context(tmp_path)
    GmailClient = real_gmail_client_class()
    client = GmailClient.__new__(GmailClient)
    client._briefing_checkpoint_context = ctx
    parts = [
        {"filename": "first.docx", "body": {"attachmentId": "one"}},
        {"filename": "second.docx", "body": {"attachmentId": "two"}},
    ]
    calls = []

    def first_run(part):
        attachment_id = part["body"]["attachmentId"]
        calls.append(attachment_id)
        if attachment_id == "two":
            return "", False
        return "FIRST", True

    values, complete = client._checkpoint_attachment_parts(
        "docx", "mail", parts, "extractor-v1", first_run)
    assert values == ["FIRST", ""]
    assert complete is False

    def retry(part):
        attachment_id = part["body"]["attachmentId"]
        calls.append(attachment_id)
        return "SECOND", True

    values, complete = client._checkpoint_attachment_parts(
        "docx", "mail", parts, "extractor-v1", retry)
    assert values == ["FIRST", "SECOND"]
    assert complete is True
    assert calls == ["one", "two", "two"]


def test_filtered_cap_stops_before_unneeded_failing_source(tmp_path):
    ctx = context(tmp_path)
    gmail = FakeGmail(
        {None: {"messages": [{"id": "roundup", "version": "1"},
                              {"id": "wanted", "version": "1"},
                              {"id": "unneeded", "version": "1"}]}},
        {"roundup": details("roundup"), "wanted": details("wanted"),
         "unneeded": details("unneeded")}, fail_once={"unneeded"})

    result = oneshot_digest._fetch_window_emails(
        "user-a", 2, cap=1, checkpoint_context=ctx,
        gmail_client=gmail, now=NOW,
        exclude_email=lambda email: email["gmail_id"] == "roundup")

    assert [item["gmail_id"] for item in result] == ["wanted"]
    assert gmail.detail_calls == ["roundup", "wanted"]


def test_legitimate_empty_attachment_extraction_is_completed_and_reused(tmp_path):
    ctx = context(tmp_path)
    GmailClient = real_gmail_client_class()
    client = GmailClient.__new__(GmailClient)
    client._briefing_checkpoint_context = ctx
    part = {"filename": "empty.docx", "body": {"data": ""}}
    calls = []

    def collector(_payload, out):
        out.append(part)

    def extractor(_part, _message_id):
        calls.append("extract")
        return ""

    assert client._extract_text_parts_checkpointed(
        "docx", {}, "mail", "v1", collector, extractor) == ("", True)
    assert client._extract_text_parts_checkpointed(
        "docx", {}, "mail", "v1", collector, extractor) == ("", True)
    assert calls == ["extract"]


def test_inline_image_checkpointing_respects_gate_and_attachment_order(tmp_path):
    ctx = context(tmp_path)
    GmailClient = real_gmail_client_class()
    client = GmailClient.__new__(GmailClient)
    client._briefing_checkpoint_context = ctx
    attached = {"mimeType": "image/png", "filename": "flyer.png",
                "body": {"data": "YQ==", "size": 1}}
    inline = {"mimeType": "image/png", "filename": "",
              "body": {"data": "Yg==", "size": 40 * 1024}}
    payload = {"parts": [inline, attached]}
    import sms_media

    def outcome(part, _mid, inline=False, attempts_used=0,
                on_attempt=None, max_tokens=None):
        label = "[inline image]" if inline else "[flyer.png]"
        return label, sms_media.OcrOutcome(
            sms_media.STATUS_TEXT,
            text="INLINE" if inline else "ATTACHED", attempts=1)

    client._image_part_outcome = outcome
    client._inline_image_ocr_enabled = lambda: True

    assert client._extract_image_parts_checkpointed(payload, "mail") == (
        "[flyer.png]\nATTACHED\n\n[inline image]\nINLINE", True)

    off = GmailClient.__new__(GmailClient)
    off._briefing_checkpoint_context = context(tmp_path, owner="other")
    off._image_part_outcome = outcome
    off._inline_image_ocr_enabled = lambda: False
    assert off._extract_image_parts_checkpointed(payload, "mail") == (
        "[flyer.png]\nATTACHED", True)


def test_source_cache_hit_repairs_missing_complete_status(tmp_path):
    ctx = context(tmp_path)
    gmail = FakeGmail(
        {None: {"messages": [{"id": "source", "version": "1"}]}},
        {"source": details("source")})
    fetch(gmail, ctx)
    with neutral_connect(ctx.store) as conn:
        conn.execute(
            "DELETE FROM briefing_checkpoints WHERE stage_key = ?",
            ("gmail-source-status:source",))

    restarted = FakeGmail({}, {"source": details("source")})
    fetch(restarted, reopen(ctx))

    assert restarted.detail_calls == []
    with neutral_connect(ctx.store) as conn:
        payload = json.loads(conn.execute(
            "SELECT payload FROM briefing_checkpoints WHERE stage_key = ?",
            ("gmail-source-status:source",)).fetchone()[0])
    assert payload == {"status": "complete"}


def test_related_source_records_do_not_partially_commit(tmp_path):
    ctx = context(tmp_path)
    with pytest.raises(ValueError):
        ctx.save_many([
            ("source", {"id": "one"}, {"body": "safe"}, 1),
            ("status", {"id": "one"}, {"bad": float("nan")}, 1),
        ])
    assert ctx.load("source", {"id": "one"}) is None


def test_explicit_attachment_fetch_failure_stays_pending(tmp_path):
    ctx = context(tmp_path)
    GmailClient = real_gmail_client_class()
    client = GmailClient.__new__(GmailClient)
    client._briefing_checkpoint_context = ctx
    part = {"filename": "form.docx", "body": {"attachmentId": "missing"}}
    client._fetch_part_attachment_data = lambda *_args: (_ for _ in ()).throw(
        RuntimeError("provider failed"))
    calls = []

    def collector(_payload, out):
        out.append(part)

    for _ in range(2):
        value, completed = client._extract_text_parts_checkpointed(
            "docx", {}, "mail", "v1", collector,
            lambda *_args: calls.append("extract") or "")
        assert value == ""
        assert completed is False
    assert calls == []


def test_shadow_does_not_receive_checkpoint_context(monkeypatch):
    seen = []
    monkeypatch.setattr(
        oneshot_digest, "_fetch_window_emails",
        lambda *args, **kwargs: seen.append(kwargs.get("checkpoint_context")) or [])
    monkeypatch.setattr(
        oneshot_digest, "_one_brain_enabled_for_run", lambda *args, **kwargs: False)
    db = MagicMock()
    db.get_user.return_value = {"id": "user-a", "email": "parent@example.com"}
    db.get_user_children.return_value = []
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = []

    result = oneshot_digest.run_oneshot_digest(
        db, "user-a", persist=False, check=False,
        checkpoint_context=object(), as_of="2026-09-11")

    assert result.get("error") is None
    assert seen == [None]


def test_live_oneshot_receives_lease_bound_context(monkeypatch):
    checkpoint = object()
    captured = {}
    monkeypatch.setattr("auth.get_user_credentials", lambda _user_id: object())
    monkeypatch.setattr(main, "_build_gmail_client_from_creds", lambda _creds: object())
    monkeypatch.setattr(main, "_already_sent_recently", lambda *args, **kwargs: False)
    monkeypatch.setattr(oneshot_digest, "first_letter_may1_enabled", lambda: False)
    monkeypatch.setattr(oneshot_digest, "maybe_spawn_cutover_deep_scan", lambda *args: None)
    monkeypatch.setattr(
        oneshot_digest, "maybe_alert_failclosed", lambda *args, **kwargs: None)

    def run(*args, **kwargs):
        captured.update(kwargs)
        return {"error": "stop before delivery"}

    monkeypatch.setattr(oneshot_digest, "run_oneshot_digest", run)
    db = MagicMock()

    result = main._run_oneshot_live_digest(
        db, {"id": "user-a", "email": "parent@example.com"},
        "user-a", "parent@example.com", "job-a",
        ["parent@example.com"], {}, checkpoint_context=checkpoint)

    assert result is None
    assert captured["persist"] is True
    assert captured["checkpoint_context"] is checkpoint
