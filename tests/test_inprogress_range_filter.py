"""B-32 — an in-progress multi-day event (start date already passed, but
end_date still today/future) must NOT be filtered out as 'past', in
either the parser's post-extraction filter or the digest render's
past-event cut.

This is the second half of the "camp vanishes mid-session" fix:
B-31 fixed the DB read (get_week_ahead_events); B-32 fixes the two
in-memory filters that would otherwise re-drop the same event.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import ClaudeParser
from digest_sender import DigestSender

TODAY = '2026-07-15'


# ----- parser-side post-extraction filter -------------------------

def test_parser_keeps_in_progress_range():
    """date < today <= end_date — the camp is in session, keep it."""
    items = [{'title': 'Camp Walden', 'date': '2026-06-25', 'end_date': '2026-08-14'}]
    assert len(ClaudeParser._keep_current_or_future(items, TODAY)) == 1


def test_parser_drops_fully_past_range():
    """Both start and end are before today — over, drop it."""
    items = [{'title': 'Old camp', 'date': '2026-06-01', 'end_date': '2026-06-10'}]
    assert ClaudeParser._keep_current_or_future(items, TODAY) == []


def test_parser_keeps_future():
    items = [{'title': 'Soon', 'date': '2026-08-01'}]
    assert len(ClaudeParser._keep_current_or_future(items, TODAY)) == 1


def test_parser_keeps_undated():
    items = [{'title': 'No date'}]
    assert len(ClaudeParser._keep_current_or_future(items, TODAY)) == 1


def test_parser_drops_past_single_day():
    items = [{'title': 'Yesterday', 'date': '2026-07-14'}]
    assert ClaudeParser._keep_current_or_future(items, TODAY) == []


# ----- digest-render past-event predicate -------------------------

def test_digest_in_progress_not_fully_past():
    ev = {'date': '2026-06-25', 'end_date': '2026-08-14'}
    assert DigestSender._event_is_fully_past(ev, TODAY) is False


def test_digest_fully_past_range_is_past():
    ev = {'date': '2026-06-01', 'end_date': '2026-06-10'}
    assert DigestSender._event_is_fully_past(ev, TODAY) is True


def test_digest_single_past_day_is_past():
    ev = {'date': '2026-07-14'}
    assert DigestSender._event_is_fully_past(ev, TODAY) is True


def test_digest_future_not_past():
    ev = {'date': '2026-08-01'}
    assert DigestSender._event_is_fully_past(ev, TODAY) is False


def test_digest_undated_not_past():
    assert DigestSender._event_is_fully_past({}, TODAY) is False
