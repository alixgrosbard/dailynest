"""S3 — within-day importance ordering (lead with important, sink vague).

Founder direction: prioritize important/actionable items, deprioritize vague
ones. This must NEVER drop or reorder across days — only order within a day.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from item_quality import (
    is_vague_title, importance_rank, day_importance_sort_key)


def test_vague_titles():
    assert is_vague_title('Reminder')
    assert is_vague_title('Important Update')
    assert is_vague_title('FYI')
    assert is_vague_title('')
    assert is_vague_title('   ')


def test_concrete_titles_not_vague():
    assert not is_vague_title('Spring Concert')
    assert not is_vague_title('Return the Take-Home Folder')
    assert not is_vague_title('Picture Day')
    # a generic word + a concrete word is NOT vague
    assert not is_vague_title('Important: Field Day')


def test_importance_rank_ordering():
    assert importance_rank({'title': 'Reminder'}) == 2                  # vague sinks
    assert importance_rank({'title': 'Field Day', 'priority': True}) == 0  # priority leads
    assert importance_rank({'title': 'Bring a bag', '_promoted_from_todo': True}) == 0
    assert importance_rank({'title': 'Spring Concert'}) == 1             # normal


def test_sort_leads_important_and_sinks_vague_within_day():
    events = [
        {'title': 'Reminder', 'date': '2026-06-08'},                    # vague
        {'title': 'Class Trip', 'date': '2026-06-08 09:00'},            # normal, AM
        {'title': 'Permission Slip Due', 'date': '2026-06-08',
         '_promoted_from_todo': True},                                  # must-do
    ]
    ordered = sorted(events, key=day_importance_sort_key)
    titles = [e['title'] for e in ordered]
    assert titles[0] == 'Permission Slip Due'   # important leads its day
    assert titles[-1] == 'Reminder'             # vague sinks


def test_days_never_reorder():
    """A vague item on an EARLIER day still comes before an important later
    item — chronology across days is preserved."""
    events = [
        {'title': 'Spring Concert', 'date': '2026-06-10', 'priority': True},
        {'title': 'Reminder', 'date': '2026-06-08'},
    ]
    ordered = sorted(events, key=day_importance_sort_key)
    assert [e['date'][:10] for e in ordered] == ['2026-06-08', '2026-06-10']


def test_start_time_fallback_field():
    e = {'title': 'X', 'start_time': '2026-06-09'}
    assert day_importance_sort_key(e)[0] == '2026-06-09'
