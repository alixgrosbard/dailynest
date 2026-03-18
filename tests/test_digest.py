"""
Tests for the DigestSender module.
Gmail and Database are mocked so no real API calls are made.
"""

import tempfile
import shutil
from unittest.mock import MagicMock

import pytest

from database import Database
from digest_sender import DigestSender


@pytest.fixture
def digest_db():
    """Isolated database for digest tests."""
    d = tempfile.mkdtemp()
    db = Database(db_path=d + "/digest_test.db")
    uid = db.create_user("digest@example.com", "g-digest", "Digest User")
    yield db, uid
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def sender(digest_db):
    """DigestSender with a mock Gmail client and real temp database."""
    db, uid = digest_db
    mock_gmail = MagicMock()
    return DigestSender(
        gmail_client=mock_gmail,
        base_url="http://localhost:5000",
        database=db,
        user_id=uid,
    )


class TestHTMLGeneration:
    def test_html_contains_summary(self, sender, sample_parsed_data):
        html = sender._generate_html(sample_parsed_data, email_count=3)
        assert "Two events and one action item" in html

    def test_html_contains_event_title(self, sender, sample_parsed_data):
        html = sender._generate_html(sample_parsed_data, email_count=3)
        assert "Spring Concert" in html

    def test_html_contains_action_item(self, sender, sample_parsed_data):
        html = sender._generate_html(sample_parsed_data, email_count=3)
        assert "Sign permission slip" in html

    def test_html_contains_schedule_change(self, sender, sample_parsed_data):
        html = sender._generate_html(sample_parsed_data, email_count=3)
        assert "Early dismissal" in html

    def test_html_contains_items_to_bring(self, sender, sample_parsed_data):
        html = sender._generate_html(sample_parsed_data, email_count=3)
        assert "Sunscreen and hat" in html

    def test_html_contains_calendar_link(self, sender, sample_parsed_data):
        html = sender._generate_html(sample_parsed_data, email_count=3)
        assert "Add to Calendar" in html
        assert "http://localhost:5000/confirm/" in html

    def test_html_empty_state(self, sender):
        html = sender._generate_html({"summary": "Nothing today."}, email_count=0)
        assert "No action items or events found today" in html


class TestTextGeneration:
    def test_text_contains_summary(self, sender, sample_parsed_data):
        text = sender._generate_text(sample_parsed_data, email_count=3)
        assert "Two events and one action item" in text

    def test_text_contains_event(self, sender, sample_parsed_data):
        text = sender._generate_text(sample_parsed_data, email_count=3)
        assert "Spring Concert" in text

    def test_text_contains_action_item(self, sender, sample_parsed_data):
        text = sender._generate_text(sample_parsed_data, email_count=3)
        assert "Sign permission slip" in text

    def test_text_contains_schedule_change(self, sender, sample_parsed_data):
        text = sender._generate_text(sample_parsed_data, email_count=3)
        assert "SCHEDULE CHANGES" in text

    def test_text_contains_items_to_bring(self, sender, sample_parsed_data):
        text = sender._generate_text(sample_parsed_data, email_count=3)
        assert "Sunscreen and hat" in text


class TestSubjectLines:
    def test_schedule_change_subject(self, sender, sample_parsed_data):
        subject = sender._generate_subject(sample_parsed_data)
        assert "Schedule Change" in subject

    def test_urgent_subject(self, sender):
        data = {
            "action_items": [{"urgency": "high", "task": "x"}],
            "schedule_changes": [],
        }
        subject = sender._generate_subject(data)
        assert "Urgent" in subject

    def test_normal_subject(self, sender):
        data = {
            "events": [{"title": "x"}],
            "action_items": [{"urgency": "low", "task": "y"}],
            "schedule_changes": [],
        }
        subject = sender._generate_subject(data)
        assert "Event(s)" in subject

    def test_empty_subject(self, sender):
        data = {"events": [], "action_items": [], "schedule_changes": []}
        subject = sender._generate_subject(data)
        assert "All Quiet" in subject


class TestChildTagCSS:
    def test_named_child_returns_inline_style(self, sender):
        result = sender._get_child_class("Jack")
        assert result.startswith('style="')
        assert "background-color: hsl(" in result

    def test_different_children_get_different_colors(self, sender):
        jack_style = sender._get_child_class("Jack")
        lucie_style = sender._get_child_class("Lucie")
        assert jack_style != lucie_style

    def test_same_child_same_color(self, sender):
        first = sender._get_child_class("Jack")
        second = sender._get_child_class("Jack")
        assert first == second

    def test_case_insensitive(self, sender):
        assert sender._get_child_class("Jack") == sender._get_child_class("jack")

    def test_empty_class(self, sender):
        assert sender._get_child_class("") == ""

    def test_none_class(self, sender):
        assert sender._get_child_class(None) == ""


class TestGenerateAndSend:
    def test_send_calls_gmail(self, sender, sample_parsed_data):
        result = sender.generate_and_send("parent@example.com", sample_parsed_data, 3)
        assert result is True
        sender.gmail.send_email.assert_called_once()
