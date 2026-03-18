"""
Tests for the SmartScanner module.
Gmail API and Claude API are fully mocked so no real API calls are made.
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
def children():
    return [
        {"name": "Jack", "school": "Lincoln Elementary", "class_identifier": "3A"},
        {"name": "Lucie", "school": "Brownstone Preschool", "class_identifier": "Oak Room"},
    ]


@pytest.fixture
def scanner(mock_gmail, children):
    """SmartScanner with mocked Gmail and a patched Anthropic client."""
    with patch("smart_scanner.anthropic") as mock_anthropic_module:
        mock_client = MagicMock()
        mock_anthropic_module.Anthropic.return_value = mock_client
        s = SmartScanner(gmail_client=mock_gmail, children=children)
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


class TestChildrenInfoFormatting:
    def test_format_children_info(self, scanner):
        info = scanner._format_children_info()
        assert "Jack" in info
        assert "Lincoln Elementary" in info
        assert "Lucie" in info
        assert "Oak Room" in info

    def test_format_no_children(self, mock_gmail):
        with patch("smart_scanner.anthropic") as mock_mod:
            mock_mod.Anthropic.return_value = MagicMock()
            s = SmartScanner(gmail_client=mock_gmail, children=[])
        assert "No children configured" in s._format_children_info()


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

    def test_classify_handles_api_error(self, scanner):
        emails = [{"id": "x", "sender": "s", "subject": "sub", "snippet": "snip"}]
        scanner.client.messages.create.side_effect = Exception("API error")
        ids = scanner._classify_emails(emails)
        assert ids == []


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
