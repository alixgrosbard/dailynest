"""Tests for the cross-inbox raw-email dedup pass added for households."""

from claude_parser import dedup_raw_emails


def _email(subject, sender, sent_date, message_id, body="hello"):
    return {
        'subject': subject,
        'sender': sender,
        'sent_date': sent_date,
        'message_id': message_id,
        'body': body,
    }


class TestDedupRawEmails:
    def test_passes_through_unique_emails(self):
        a = _email("Picture Day", "school@abc.edu", "2026-05-20", "msg-1")
        b = _email("Soccer Practice", "coach@xyz.org", "2026-05-20", "msg-2")
        out = dedup_raw_emails([a, b])
        assert len(out) == 2

    def test_collapses_same_subject_sender_date(self):
        a = _email("Picture Day Reminder!", "school@abc.edu", "2026-05-20", "msg-mom")
        b = _email("Picture Day Reminder!", "school@abc.edu", "2026-05-20", "msg-dad")
        out = dedup_raw_emails([a, b])
        assert len(out) == 1

    def test_normalizes_whitespace_and_case_in_subject(self):
        a = _email("  Picture Day  ", "school@abc.edu", "2026-05-20", "m1")
        b = _email("picture day",       "school@abc.edu", "2026-05-20", "m2")
        out = dedup_raw_emails([a, b])
        assert len(out) == 1

    def test_different_dates_are_not_dedup(self):
        a = _email("Picture Day", "school@abc.edu", "2026-05-20", "m1")
        b = _email("Picture Day", "school@abc.edu", "2026-05-21", "m2")
        out = dedup_raw_emails([a, b])
        assert len(out) == 2

    def test_handles_empty_input(self):
        assert dedup_raw_emails([]) == []
