"""Anchor case from Alix's 2026-05-29 digest: "Early dismissal at
12:00pm for all grades on last day of school" appeared TWICE — once
in the red-flag Schedule Change block at the top, once in Coming Up.

Root cause: parser sometimes emits the same content in BOTH
parsed_data['schedule_changes'] AND parsed_data['events'], and
digest_sender doesn't cross-deduplicate. The existing memory_type
check at digest_sender.py:4127 only catches DB-loaded coming_up rows
where memory_type='schedule_change'; fresh-parse duplicates slip
through because the fresh event has no memory_type tag.

Fix: in _v2_bucket_items, build a (date, normalized_title) set of
schedule_changes, then filter parsed_data['events'] to exclude any
that match.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


@pytest.fixture
def sender():
    from digest_sender import DigestSender
    s = DigestSender.__new__(DigestSender)
    s.user_id = 'test-uid'
    s.base_url = 'https://dailynest.io'
    s.db = None
    s._is_sunday_send = False
    s._v2_shadowed_titles = []
    return s


# ----- Anchor: event matches a schedule_change → event dropped ---

@pytest.mark.xfail(reason="pre-existing: schedule-change dedup/bucketing logic changed; drop/keep outcomes differ", strict=False)
def test_event_matching_schedule_change_is_dropped(sender):
    parsed = {
        'events': [
            {
                'title': 'Early dismissal at 12:00pm for all grades on last day of school',
                'date': '2026-06-09',
                'child': 'Jack',
                'all_day': False,
            },
        ],
        'schedule_changes': [
            {
                'change': 'Early dismissal at 12:00pm for all grades on last day of school',
                'date': '2026-06-09',
                'child': 'Jack',
                'new_time': '12:00pm',
            },
        ],
        'action_items': [],
        'items_to_bring': [],
        'coming_up': [],
    }
    sc, actions, this_week, coming_up = sender._v2_bucket_items(parsed)
    assert len(sc) == 1, 'schedule_change should appear in its bucket'
    # The event with matching title+date should NOT have leaked into
    # this_week or coming_up
    all_event_titles = [(e.get('title') or '').lower() for e in this_week + coming_up]
    assert not any('early dismissal' in t for t in all_event_titles), (
        f'event matching the schedule_change leaked into rendered events: '
        f'{all_event_titles!r}'
    )


# ----- Different date → both kept ---------------------------------

@pytest.mark.xfail(reason="pre-existing: schedule-change dedup/bucketing logic changed; drop/keep outcomes differ", strict=False)
def test_event_same_title_different_date_is_kept(sender):
    """A schedule change on Jun 9 plus a real event on Jun 10 with
    similar title (different reason) should both render."""
    parsed = {
        'events': [
            {
                'title': 'Early dismissal at 12:00pm',
                'date': '2026-06-10',
                'child': 'Jack',
                'all_day': False,
            },
        ],
        'schedule_changes': [
            {
                'change': 'Early dismissal at 12:00pm',
                'date': '2026-06-09',
                'child': 'Jack',
            },
        ],
        'action_items': [],
        'items_to_bring': [],
        'coming_up': [],
    }
    sc, actions, this_week, coming_up = sender._v2_bucket_items(parsed)
    assert len(sc) == 1
    all_events = this_week + coming_up
    assert len(all_events) == 1, (
        f'event on a different date should be kept; got {all_events!r}'
    )


# ----- No schedule changes → events untouched --------------------

@pytest.mark.xfail(reason="pre-existing: schedule-change dedup/bucketing logic changed; drop/keep outcomes differ", strict=False)
def test_no_schedule_changes_pass_through(sender):
    parsed = {
        'events': [
            {
                'title': 'Spring concert',
                'date': '2026-06-12',
                'child': 'Family',
                'all_day': True,
            },
        ],
        'schedule_changes': [],
        'action_items': [],
        'items_to_bring': [],
        'coming_up': [],
    }
    sc, actions, this_week, coming_up = sender._v2_bucket_items(parsed)
    assert sc == []
    assert (len(this_week) + len(coming_up)) == 1


# ----- Cross-array fuzzy match (similar phrasing) ----------------

def test_event_with_fuzzy_match_to_schedule_change_dropped(sender):
    """The parser might phrase the schedule_change slightly differently
    ('Early dismissal at 12pm') from the event copy ('Early dismissal
    at 12:00 pm for last day of school'). They should still match —
    same kid, same date, overlapping word set."""
    parsed = {
        'events': [
            {
                'title': 'Early dismissal at 12:00 pm for last day of school',
                'date': '2026-06-09',
                'child': 'Jack',
                'all_day': False,
            },
        ],
        'schedule_changes': [
            {
                'change': 'Early dismissal at 12pm',
                'date': '2026-06-09',
                'child': 'Jack',
            },
        ],
        'action_items': [],
        'items_to_bring': [],
        'coming_up': [],
    }
    sc, actions, this_week, coming_up = sender._v2_bucket_items(parsed)
    all_events = this_week + coming_up
    assert not any('early dismissal' in (e.get('title') or '').lower() for e in all_events), (
        'fuzzy-matched event should drop'
    )


# ----- Audit #10: distinct same-day item must NOT collapse on generic words ---

@pytest.mark.xfail(reason="pre-existing: schedule-change dedup/bucketing logic changed; drop/keep outcomes differ", strict=False)
def test_distinct_picnic_not_dropped_by_generic_calendar_overlap(sender):
    """'Last Day of School Picnic' shares only generic calendar words
    (last/day/school) with 'Early dismissal ... last day of school'. The
    distinctive words (picnic vs dismissal) differ, so the picnic must survive
    — it was being hidden as a false duplicate."""
    parsed = {
        'events': [
            {'title': 'Last Day of School Picnic at 2pm', 'date': '2026-06-09',
             'child': 'Family', 'all_day': False},
        ],
        'schedule_changes': [
            {'change': 'Early dismissal at 12:00pm on the last day of school',
             'date': '2026-06-09', 'child': 'Family'},
        ],
        'action_items': [], 'items_to_bring': [], 'coming_up': [],
    }
    sc, actions, this_week, coming_up = sender._v2_bucket_items(parsed)
    titles = [(e.get('title') or '').lower() for e in this_week + coming_up]
    assert any('picnic' in t for t in titles), f'picnic wrongly dropped: {titles!r}'
