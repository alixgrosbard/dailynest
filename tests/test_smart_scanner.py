"""
Tests for the SmartScanner module.
Gmail API and Claude API are fully mocked so no real API calls are made.

NOTE (audit 2026-05-29): this file was resurrected. Its fixture had drifted
to a removed constructor signature `SmartScanner(gmail_client=, children=)`
(the `children` kwarg was dropped in e9426e4 and per-user context now comes
from the DB via `_build_user_context_block`/`_load_user_context`). The drift
meant the scanner — the subsystem with the largest silent-drop surface — had
ZERO live unit coverage. Fixed to the real signature and extended to pin the
classify fail-OPEN contract (see TestClassifyEmails).
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from smart_scanner import SmartScanner


@pytest.fixture
def mock_gmail():
    """Mocked GmailClient with a fake service attribute."""
    gmail = MagicMock()
    gmail.service = MagicMock()
    return gmail


@pytest.fixture
def scanner(mock_gmail):
    """SmartScanner with mocked Gmail and a patched Anthropic client.

    Real constructor signature: (gmail_client, model=, user_id=None, db=None).
    user_id/db left None so the auto-learn skip-binding side effects (guarded
    by `if self.user_id and self.db`) stay inert for these unit tests.
    """
    with patch("smart_scanner.anthropic") as mock_anthropic_module:
        mock_client = MagicMock()
        mock_anthropic_module.Anthropic.return_value = mock_client
        s = SmartScanner(gmail_client=mock_gmail)
        s.client = mock_client
        return s


class TestFormatClassification:
    def test_format_for_classification(self, scanner):
        emails = [
            {"id": "1", "sender": "school@x.com", "subject": "Field trip", "snippet": "Dear parents"},
            {"id": "2", "sender": "shop@y.com", "subject": "Sale!", "snippet": "50% off"},
        ]
        text = scanner._format_for_classification(emails)
        assert "ID: 1" in text
        assert "ID: 2" in text
        assert "Field trip" in text
        assert "Sale!" in text


class TestUserContextBlock:
    """Replaces the obsolete TestChildrenInfoFormatting (which tested the
    removed _format_children_info). Pins the live _build_user_context_block."""

    def test_no_context_returns_empty(self, scanner):
        scanner._load_user_context = lambda: {}
        assert scanner._build_user_context_block() == ""

    def test_context_includes_kid_and_school(self, scanner):
        scanner._load_user_context = lambda: {
            "kid_first_names": ["Jack"],
            "school_strings_raw": ["Lincoln Elementary"],
            "activities": [],
        }
        block = scanner._build_user_context_block()
        assert "Jack" in block
        assert "Lincoln Elementary" in block


class TestClassifyEmails:
    def test_classify_returns_kid_related_ids(self, scanner):
        emails = [
            {"id": "msg-1", "sender": "school@x.com", "subject": "Jack homework", "snippet": "Please review"},
            {"id": "msg-2", "sender": "promo@shop.com", "subject": "Big sale", "snippet": "Buy now"},
        ]

        mock_response = MagicMock()
        mock_content = MagicMock()
        mock_content.text = json.dumps({
            "kid_related": ["msg-1"],
            "reasoning": "msg-1 mentions Jack and homework"
        })
        mock_response.content = [mock_content]
        scanner.client.messages.create.return_value = mock_response

        ids = scanner._classify_emails(emails)
        assert "msg-1" in ids
        assert "msg-2" not in ids

    def test_classify_handles_markdown_code_block(self, scanner):
        emails = [{"id": "a", "sender": "s", "subject": "sub", "snippet": "snip"}]

        mock_response = MagicMock()
        mock_content = MagicMock()
        mock_content.text = '```json\n{"kid_related": ["a"], "reasoning": "test"}\n```'
        mock_response.content = [mock_content]
        scanner.client.messages.create.return_value = mock_response

        ids = scanner._classify_emails(emails)
        assert "a" in ids

    def test_classify_fails_open_on_api_error(self, scanner):
        """V2 regression: a classify-batch error must FAIL OPEN (include the
        whole batch so it still reaches the parser), NOT fail closed (drop the
        batch from the digest). The parser is the precision layer; silently
        dropping up to batch_size real school emails violates the module's
        stated bias ("Missing a school email is worse than including an
        irrelevant one"). Pre-fix this returned [] (silent data loss)."""
        emails = [{"id": "x", "sender": "s", "subject": "sub", "snippet": "snip"}]
        scanner.client.messages.create.side_effect = Exception("API error")
        ids = scanner._classify_emails(emails)
        assert set(ids) == {"x"}

    def test_classify_failopen_includes_entire_failed_batch(self, scanner):
        """A multi-email batch that errors must surface EVERY id, not none."""
        emails = [
            {"id": "a", "sender": "s1", "subject": "x", "snippet": "y"},
            {"id": "b", "sender": "s2", "subject": "x", "snippet": "y"},
            {"id": "c", "sender": "s3", "subject": "x", "snippet": "y"},
        ]
        scanner.client.messages.create.side_effect = Exception("529 overloaded")
        ids = scanner._classify_emails(emails)
        assert set(ids) == {"a", "b", "c"}


class TestFetchFullEmails:
    def test_fetch_full_emails(self, scanner):
        scanner.gmail._get_email_details.return_value = {
            "id": "msg-1",
            "subject": "Field trip",
            "body": "full content here",
        }
        results = scanner._fetch_full_emails(["msg-1"])
        assert len(results) == 1
        assert results[0]["subject"] == "Field trip"

    def test_fetch_handles_error(self, scanner):
        scanner.gmail._get_email_details.side_effect = Exception("fail")
        results = scanner._fetch_full_emails(["msg-bad"])
        assert results == []


class TestScan:
    def test_scan_returns_empty_for_no_emails(self, scanner):
        scanner.service.users.return_value.messages.return_value.list.return_value.execute.return_value = {
            "messages": []
        }
        result = scanner.scan(hours_back=24)
        assert result == []


class TestFetchMetadataPagination:
    def test_paginates_beyond_first_page(self, scanner):
        """A firehose inbox spans multiple 200-message pages; _fetch_email_metadata
        must follow nextPageToken, not stop at page 1 — else a Sunday newsletter
        buried past the first page is never scanned (Samantha R. / Dalton)."""
        msgs = scanner.service.users.return_value.messages.return_value
        pages = [
            {"messages": [{"id": "a"}], "nextPageToken": "tok"},
            {"messages": [{"id": "b"}]},  # no token -> last page
        ]
        state = {"i": 0}

        def _list(userId, q, maxResults, pageToken=None):
            # The Social-exclusion telemetry count issues its own one-shot
            # 'category:social' list (positive, not the '-category:social'
            # exclusion the fetch query uses); it must not consume a page.
            resp = MagicMock()
            if 'category:social' in q and '-category:social' not in q:
                resp.execute.return_value = {'resultSizeEstimate': 0}
                return resp
            resp.execute.return_value = pages[state["i"]]
            state["i"] += 1
            return resp
        msgs.list.side_effect = _list

        def _meta(**kw):
            m = MagicMock()
            m.execute.return_value = {
                "payload": {"headers": [
                    {"name": "From", "value": "school@x.org"},
                    {"name": "Subject", "value": "Blast"},
                    {"name": "Date", "value": "Sun, 31 May 2026 06:01:00 -0400"},
                ]},
                "snippet": "snip",
            }
            return m

        msgs.get.side_effect = _meta
        out = scanner._fetch_email_metadata(24)
        ids = {m["id"] for m in out}
        assert ids == {"a", "b"}, f"expected both pages (pagination), got {ids}"
