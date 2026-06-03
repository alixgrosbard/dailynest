"""Audit #8/#9: _dedupe_events used a loose 60%-overlap that merged DISTINCT
same-day items (hiding one). It now uses the precision-biased same-event test:
distinct groups / honorees / grade-numbers on the same day must split; true
duplicates still merge.
"""
from claude_parser import ClaudeParser


def _dedupe(events):
    p = ClaudeParser.__new__(ClaudeParser)
    p.timezone = 'America/New_York'
    return p._dedupe_events(events)


def test_distinct_groups_same_day_do_not_merge():
    evs = [
        {'title': "Library Day — Orange Group", 'date': '2026-06-13', 'gmail_id': 'a'},
        {'title': "Library Day — Blue Group", 'date': '2026-06-13', 'gmail_id': 'b'},
    ]
    assert len(_dedupe(evs)) == 2


def test_distinct_honorees_same_day_do_not_merge():
    evs = [
        {'title': "Mia's Birthday Party", 'date': '2026-06-07', 'gmail_id': 'a'},
        {'title': "Jack's Birthday Party", 'date': '2026-06-07', 'gmail_id': 'b'},
    ]
    assert len(_dedupe(evs)) == 2


def test_distinct_grade_trips_same_day_do_not_merge():
    evs = [
        {'title': "Grade 3 Field Trip", 'date': '2026-06-10', 'gmail_id': 'a'},
        {'title': "Grade 5 Field Trip", 'date': '2026-06-10', 'gmail_id': 'b'},
    ]
    assert len(_dedupe(evs)) == 2


def test_true_duplicate_same_day_still_merges():
    evs = [
        {'title': "Spring Concert", 'date': '2026-06-12', 'gmail_id': 'a'},
        {'title': "Spring Concert", 'date': '2026-06-12', 'gmail_id': 'b'},
    ]
    assert len(_dedupe(evs)) == 1
