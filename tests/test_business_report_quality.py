import base64
import sqlite3
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import business_report_quality as quality
from source_email_links import signed_item_email_url


class FakeDB:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(
            """
            CREATE TABLE users (id TEXT PRIMARY KEY, email TEXT, is_active INTEGER,
                                household_id TEXT);
            CREATE TABLE households (id TEXT PRIMARY KEY, primary_user_id TEXT);
            CREATE TABLE pending_events (
                event_id TEXT PRIMARY KEY, user_id TEXT, source_email_id TEXT,
                source_mailbox_user_id TEXT, title TEXT, start_time TEXT);
            CREATE TABLE action_items (
                item_id TEXT PRIMARY KEY, user_id TEXT, source_email_id TEXT,
                source_mailbox_user_id TEXT, task TEXT, deadline TEXT);
            CREATE TABLE email_events (
                resend_message_id TEXT, event_type TEXT, recipient_email TEXT);
            """
        )
        self.native = {}
        self.conn.execute("INSERT INTO users VALUES ('u1','parent@example.com',1,'h1')")
        self.conn.execute("INSERT INTO households VALUES ('h1','u1')")
        self.conn.commit()

    @contextmanager
    def _connection(self):
        yield self.conn

    def get_user(self, user_id):
        row = self.conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return dict(row) if row else None

    def fetch_household(self, household_id):
        row = self.conn.execute("SELECT * FROM households WHERE id=?", (household_id,)).fetchone()
        return dict(row) if row else None

    def get_pending_event(self, item_id):
        row = self.conn.execute("SELECT * FROM pending_events WHERE event_id=?", (item_id,)).fetchone()
        return dict(row) if row else None

    def get_action_item(self, item_id):
        row = self.conn.execute("SELECT * FROM action_items WHERE item_id=?", (item_id,)).fetchone()
        return dict(row) if row else None

    def get_native_source(self, user_id, source_id, mailbox):
        return self.native.get((user_id, source_id, mailbox))


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret")


def _row(email="parent@example.com", rid="re-1", **extra):
    row = {
        "id": "h-1", "user_id": "u1", "email": email,
        "sent_at": "2026-09-17T12:00:00+00:00", "resend_message_id": rid,
        "delivery_status": "delivered", "source_scope_complete": True,
    }
    row.update(extra)
    return row


def _fixture(db, html, source_body="The field trip is Friday at 9 AM.", source_id="gmail-1"):
    link = signed_item_email_url("https://dailynest.io", "u1", "event", "ev-1", source_id)
    db.conn.execute(
        "INSERT INTO pending_events VALUES ('ev-1','u1',?,?,?,?)",
        (source_id, "u1", "Field trip", "2026-09-18 09:00"),
    )
    db.native[("u1", source_id, "u1")] = {
        "id": source_id, "subject": "Trip", "sender": "school@example.com",
        "body": source_body, "truncated": False,
        "internalDate": "1789646400000",
    }
    db.conn.commit()
    return html.replace("{{LINK}}", link)


def _fetch(html, email="parent@example.com", event="delivered"):
    def fetch(receipt_id):
        return {"id": receipt_id, "to": [email], "last_event": event,
                "subject": "Your Digest", "html": html}
    return fetch


def test_material_finding_requires_exact_delivered_and_source_quotes():
    db = FakeDB()
    html = _fixture(db, '<a href="{{LINK}}">Field trip Friday at 10 AM</a>')
    def reviewer(visible, sources, row):
        return {"findings": [{
            "category": "wrong_time", "summary": "The trip time is wrong.",
            "delivered_quote": "Field trip Friday at 10 AM", "source_id": "gmail-1",
            "source_quote": "Friday at 9 AM",
        }]}
    out = quality.review_delivered_digests(
        db, [_row()], fetch_email=_fetch(html), reviewer=reviewer)
    assert out["needs_attention"] == 1
    assert out["findings"][0]["evidence"]["source_id"] == "gmail-1"


def test_a_date_wiped_to_date_to_confirm_is_a_finding():
    # 2026-10-05: the date check wiped real dates to "date to confirm" for
    # days and this review never flagged one, because its prompt said to
    # ignore omissions. A missing date whose source states the day is a
    # material error, proven by exact quotes like any other.
    db = FakeDB()
    html = _fixture(db, '<a href="{{LINK}}">Breck fall break: date to confirm</a>')
    def reviewer(visible, sources, row):
        assert "MISSING date" in quality._review_prompt(visible, "s", sources)
        return {"findings": [{
            "category": "missing_date",
            "summary": "The letter shows no date but the school gave one.",
            "delivered_quote": "Breck fall break: date to confirm",
            "source_id": "gmail-1", "source_quote": "Friday at 9 AM",
        }]}
    out = quality.review_delivered_digests(
        db, [_row()], fetch_email=_fetch(html), reviewer=reviewer)
    assert out["needs_attention"] == 1
    assert out["findings"][0]["category"] == "missing_date"


def test_cosmetic_or_unproven_finding_is_rejected():
    db = FakeDB()
    html = _fixture(db, '<div>Field trip Friday at 9 AM</div><a href="{{LINK}}">Source</a>')
    def reviewer(visible, sources, row):
        return {"findings": [
            {"category": "voice", "summary": "Tone is plain."},
            {"category": "wrong_date", "summary": "Maybe wrong", "delivered_quote": "Friday", "source_id": "gmail-1", "source_quote": "not present"},
        ]}
    out = quality.review_delivered_digests(
        db, [_row()], fetch_email=_fetch(html), reviewer=reviewer)
    assert out["findings"] == []
    assert out["needs_attention"] == 0
    assert any("exact" in note for note in out["notes"])


def test_wrong_recipient_is_unreviewed_and_never_grades_html():
    db = FakeDB()
    calls = []
    def reviewer(*args):
        calls.append(args)
        return {"findings": []}
    html = _fixture(db, "<p>Field trip Friday</p>")
    out = quality.review_delivered_digests(
        db, [_row()], fetch_email=_fetch(html, email="other@example.com"), reviewer=reviewer)
    assert out["reviewed"] == 0
    assert out["unreviewed"] == 1
    assert not calls


def test_unsupported_source_link_does_not_rebind_or_fetch_arbitrary_href():
    db = FakeDB()
    html = _fixture(db, '<a href="https://evil.example/email/item/event/ev-1?s=gmail-1">text</a>')
    fetched = []
    def fetch(receipt_id):
        fetched.append(receipt_id)
        return {"id": receipt_id, "to": ["parent@example.com"], "last_event": "delivered", "html": html}
    out = quality.review_delivered_digests(
        db, [_row()], fetch_email=fetch, reviewer=lambda *args: {"findings": []})
    assert fetched == ["re-1"]
    assert out["reviewed"] == 0
    assert out["unreviewed"] == 1
    assert out["status"] == "unavailable"
    assert any("untrusted host" in note for note in out["notes"])


def test_source_gap_can_check_shown_details_but_cannot_be_clean_whole_digest():
    db = FakeDB()
    html = '<p>There is no source button in this Digest.</p>'
    out = quality.review_delivered_digests(
        db, [_row(source_scope_complete=False)], fetch_email=_fetch(html),
        reviewer=lambda *args: {"findings": []})
    assert out["reviewed"] == 0
    assert out["unreviewed"] == 1
    assert out["good"] == 0
    assert out["status"] == "unavailable"


def test_receipt_cache_deduplicates_provider_and_reviewer_calls():
    db = FakeDB()
    html = _fixture(db, '<p>Field trip Friday at 9 AM</p><a href="{{LINK}}">Source</a>')
    calls = {"fetch": 0, "review": 0}
    def fetch(receipt_id):
        calls["fetch"] += 1
        return {"id": receipt_id, "to": ["parent@example.com"], "last_event": "delivered", "html": html}
    def reviewer(*args):
        calls["review"] += 1
        return {"findings": []}
    rows = [_row(), _row(id="duplicate")]
    first = quality.review_delivered_digests(db, rows, fetch_email=fetch, reviewer=reviewer)
    second = quality.review_delivered_digests(db, rows, fetch_email=fetch, reviewer=reviewer)
    assert first["total"] == second["total"] == 1
    assert calls == {"fetch": 1, "review": 1}


def test_bounded_partial_progress_marks_remaining_unreviewed():
    db = FakeDB()
    html = _fixture(db, '<p>Field trip Friday at 9 AM</p><a href="{{LINK}}">Source</a>')
    rows = [_row(rid="re-1"), _row(rid="re-2"), _row(rid="re-3")]
    out = quality.review_delivered_digests(
        db, rows, fetch_email=_fetch(html), reviewer=lambda *args: {"findings": []},
        max_reviews=1)
    assert out["reviewed"] == 1
    assert out["unreviewed"] == 2
    assert out["status"] == "partial"


def test_read_quality_reviews_never_creates_missing_table():
    db = FakeDB()
    out = quality.read_quality_reviews(db, [_row()])
    assert out["status"] == "unavailable"
    assert not db.conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name='business_report_quality_reviews'"
    ).fetchone()


def test_unavailable_receipt_is_retryable_but_successful_partial_is_cached():
    db = FakeDB()
    html = _fixture(db, '<p>Field trip Friday at 9 AM</p><a href="{{LINK}}">Source</a>')
    calls = []
    def fetch(receipt_id):
        calls.append(receipt_id)
        if len(calls) <= 2:
            return None
        return {"id": receipt_id, "to": ["parent@example.com"], "last_event": "delivered", "html": html}
    first = quality.review_delivered_digests(db, [_row()], fetch_email=fetch, reviewer=lambda *a: {"findings": []})
    second = quality.review_delivered_digests(db, [_row()], fetch_email=fetch, reviewer=lambda *a: {"findings": []})
    third = quality.review_delivered_digests(db, [_row()], fetch_email=fetch, reviewer=lambda *a: {"findings": [{"category": "voice"}]})
    assert first["reviewed"] == 0
    assert second["reviewed"] == 1
    assert third["reviewed"] == 1
    assert calls == ["re-1", "re-1", "re-1"]


def test_persisted_findings_keep_hashes_without_source_or_quote_bodies():
    db = FakeDB()
    html = _fixture(db, '<a href="{{LINK}}">Field trip Friday at 10 AM</a>')
    reviewer = lambda *a: {"findings": [{
        "category": "wrong_time", "summary": "The trip time is wrong.",
        "delivered_quote": "Field trip Friday at 10 AM", "source_id": "gmail-1",
        "source_quote": "Friday at 9 AM",
    }]}
    quality.review_delivered_digests(db, [_row()], fetch_email=_fetch(html), reviewer=reviewer)
    raw = db.conn.execute("SELECT findings_json FROM business_report_quality_reviews").fetchone()[0]
    assert "Friday at 9 AM" not in raw
    assert "source_quote_sha256" in raw


def test_read_quality_reviews_handles_tuple_cursors_and_owner_identity():
    db = FakeDB()
    html = _fixture(db, '<p>Field trip Friday at 9 AM</p><a href="{{LINK}}">Source</a>')
    quality.review_delivered_digests(db, [_row()], fetch_email=_fetch(html), reviewer=lambda *a: {"findings": []})
    db.conn.row_factory = None
    out = quality.read_quality_reviews(db, [_row()])
    assert out["reviewed"] == 1
    assert out["status"] == "partial"


def test_aware_google_expiry_is_normalized_for_real_google_auth(monkeypatch):
    import token_manager
    monkeypatch.setattr(token_manager, "decrypt_token", lambda value: value)
    import google.oauth2.credentials as credentials_module

    class CredentialsShape:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)
            self.expired = False

    monkeypatch.setattr(credentials_module, "Credentials", CredentialsShape)

    class TokenDB:
        def get_user_tokens(self, mailbox):
            return {
                "access_token": "access",
                "refresh_token": "refresh",
                "token_expiry": datetime.now(timezone.utc) + timedelta(hours=1),
            }

    credentials = quality._readonly_credentials(TokenDB(), "u1", timeout=1)
    assert credentials is not None
    # The implementation must preserve a future expiry instead of triggering
    # a refresh that would discard the expiry.
    assert credentials.expiry is not None
    assert credentials.expiry.tzinfo is None
    assert credentials.expired is False


def test_refresh_failure_is_read_only_and_does_not_delete_tokens(monkeypatch):
    import token_manager
    import google.oauth2.credentials as credentials_module
    monkeypatch.setattr(token_manager, "decrypt_token", lambda value: value)

    class FailingCredentials:
        def __init__(self, **kwargs):
            self.token = kwargs.get("token")
            self.refresh_token = kwargs.get("refresh_token")
            self.expired = True

        def refresh(self, request):
            raise RuntimeError("invalid_grant")

    monkeypatch.setattr(credentials_module, "Credentials", FailingCredentials)

    class TokenDB:
        writes = 0
        def get_user_tokens(self, mailbox):
            return {"access_token": "access", "refresh_token": "refresh", "token_expiry": None}
        def delete_user_tokens(self, mailbox):
            self.writes += 1

    db = TokenDB()
    assert quality._readonly_credentials(db, "u1", timeout=1) is None
    assert db.writes == 0


def test_native_archive_without_timestamp_requires_exact_live_timestamp(monkeypatch):
    db = FakeDB()
    html = _fixture(db, '<p>Field trip Friday at 9 AM</p><a href="{{LINK}}">Source</a>')
    db.native[("u1", "gmail-1", "u1")].pop("internalDate")
    live_calls = []

    def live(db_arg, owner, source_id, mailbox, timeout=15.0):
        live_calls.append((owner, source_id, mailbox, timeout))
        return {"id": source_id, "internalDate": "1789646400000"}

    monkeypatch.setattr(quality, "_live_source", live)
    out = quality.review_delivered_digests(
        db, [_row()], fetch_email=_fetch(html), reviewer=lambda *a: {"findings": []})
    assert out["reviewed"] == 1
    assert live_calls and live_calls[0][1] == "gmail-1"


def test_live_source_fetches_exact_message_once_and_ignores_attachments(monkeypatch):
    class TokenDB:
        def get_user_tokens(self, mailbox):
            return None

    monkeypatch.setattr(quality, "_readonly_credentials", lambda *a, **k: SimpleNamespace(token="access"))
    import requests
    calls = []
    encoded = base64.urlsafe_b64encode(b"Visible source").decode().rstrip("=")
    attachment = base64.urlsafe_b64encode(b"private attachment").decode().rstrip("=")

    class Response:
        status_code = 200
        def json(self):
            return {
                "id": "gmail-1", "internalDate": "1789646400000",
                "payload": {"headers": [], "mimeType": "multipart/mixed", "parts": [
                    {"mimeType": "text/plain", "body": {"data": encoded}},
                    {"mimeType": "application/pdf", "filename": "x.pdf", "body": {"data": attachment}},
                ]},
            }

    def get(url, **kwargs):
        calls.append((url, kwargs))
        return Response()

    monkeypatch.setattr(requests, "get", get)
    source = quality._live_source(TokenDB(), "u1", "gmail-1", "u1", timeout=2)
    assert source["body"] == "Visible source"
    assert "private attachment" not in source["body"]
    assert len(calls) == 1
    assert calls[0][0].endswith("/messages/gmail-1")
    assert calls[0][1]["params"] == {"format": "full"}


def test_missing_source_timestamp_is_not_trusted(monkeypatch):
    db = FakeDB()
    html = _fixture(db, '<p>Field trip Friday at 9 AM</p><a href="{{LINK}}">Source</a>')
    db.native[("u1", "gmail-1", "u1")].pop("internalDate")
    monkeypatch.setattr(quality, "_live_source", lambda *a, **k: None)
    out = quality.review_delivered_digests(
        db, [_row()], fetch_email=_fetch(html), reviewer=lambda *a: {"findings": []})
    assert out["reviewed"] == 0
    assert out["unreviewed"] == 1


def test_db_delivery_evidence_requires_exact_nonempty_recipient():
    db = FakeDB()
    assert quality._db_delivery_evidence(
        db, _row(email=None, delivery_status="delivered")) is False
    db.conn.execute(
        "INSERT INTO email_events VALUES ('re-1','email.delivered','parent@example.com')")
    db.conn.commit()
    assert quality._db_delivery_evidence(db, _row()) is True


def test_malformed_reviewer_findings_are_unreviewed():
    db = FakeDB()
    html = _fixture(db, '<p>Field trip Friday at 9 AM</p><a href="{{LINK}}">Source</a>')
    out = quality.review_delivered_digests(
        db, [_row()], fetch_email=_fetch(html), reviewer=lambda *a: {"findings": ["not-json-proof"]})
    assert out["reviewed"] == 0
    assert out["unreviewed"] == 1


def test_default_reviewer_uses_check_route_zero_retries_and_system_guard(monkeypatch):
    calls = {}

    class Messages:
        def create(self, **kwargs):
            calls["kwargs"] = kwargs
            return object()

    client = SimpleNamespace(messages=Messages())
    def make_check_client(**kwargs):
        calls["client"] = kwargs
        return client

    fake_llm = SimpleNamespace(
        make_check_client=make_check_client,
        response_text=lambda response: '{"findings": []}',
    )
    fake_digest = SimpleNamespace(check_model_name=lambda: "approved-check-model")
    monkeypatch.setitem(__import__("sys").modules, "llm_client", fake_llm)
    monkeypatch.setitem(__import__("sys").modules, "oneshot_digest", fake_digest)
    result = quality._default_reviewer("visible", "subject", {}, {"sent_at": ""}, 5)
    assert result == {"findings": []}
    assert calls["client"]["max_retries"] == 0
    assert calls["kwargs"]["system"] == quality.REVIEW_SYSTEM_PROMPT
