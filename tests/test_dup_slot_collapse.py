"""Collapse duplicate rows of ONE recurring-class thread that the existing
date+kid+fuzzy-title dedup misses, without merging genuinely different events.

Reproduces the allisonrothbart spot-check: one Multi-Sport class thread (same
subject, same date, same 1pm time) rendered as two rows — "Class" (Family) and
"Class - June" (Chloe) — because effective_kid differs and the titles are too
short to clear the >=3-shared-word floor.

Safety: only merges within the SAME (date + concrete time + subject) slot, and
only when one title's significant words are a SUBSET of the other's.
"""
from digest_sender import DigestSender


def _ds():
    return DigestSender(None, "https://dailynest.io", None, user_id=None)


def test_collapses_same_slot_subset_titles_prefers_named_kid():
    events = [
        {'title': 'Class', 'child': 'Family', 'date': '2026-06-12 13:00',
         'source_subject': "Re: Spr' 26 - Multi Sport (3-4yo) - Fri 1:00pm",
         'source_sender': 'Lisa Sabbiondo <lisa.sabbiondo@gmail.com>'},
        {'title': 'Class - June', 'child': 'Chloe', 'date': '2026-06-12 13:00',
         'source_subject': "Re: Spr' 26 - Multi Sport (3-4yo) - Fri 1:00pm",
         'source_sender': 'Castelli Laflotte <momentumsportsnyc@gmail.com>'},
    ]
    out = _ds()._v2_dedup_events(events)
    assert len(out) == 1, "the two copies of one class must collapse to one row"
    assert _ds()._v2_effective_kid(out[0]) == 'chloe', "keep the named-kid attribution"


def test_picks_most_specific_title_in_slot():
    events = [
        {'title': 'Class', 'child': 'Chloe', 'date': '2026-06-12 13:00',
         'source_subject': 'Multi Sport Fri 1pm'},
        {'title': 'Multi-Sport Class', 'child': 'Family', 'date': '2026-06-12 13:00',
         'source_subject': 'Multi Sport Fri 1pm'},
    ]
    out = _ds()._v2_dedup_events(events)
    assert len(out) == 1
    assert out[0]['title'] == 'Multi-Sport Class', "survivor keeps the most specific title"


def test_does_not_merge_two_different_events_in_one_newsletter():
    # Same date + same newsletter subject, all-day (no concrete time), DIFFERENT
    # events. Must both survive (the standing 'never silently drop' bar).
    events = [
        {'title': 'Field Day', 'child': 'Family', 'date': '2026-06-10',
         'source_subject': 'Week Ahead Newsletter'},
        {'title': 'Spring Assembly', 'child': 'Family', 'date': '2026-06-10',
         'source_subject': 'Week Ahead Newsletter'},
    ]
    out = _ds()._v2_dedup_events(events)
    assert len(out) == 2, "two distinct newsletter events must not collapse"


def test_does_not_merge_same_word_different_timed_classes():
    # Same subject + date but DIFFERENT times and non-subset titles -> keep both.
    events = [
        {'title': 'Yoga Class', 'child': 'Family', 'date': '2026-06-12 13:00',
         'source_subject': 'Studio schedule'},
        {'title': 'Art Class', 'child': 'Family', 'date': '2026-06-12 15:00',
         'source_subject': 'Studio schedule'},
    ]
    out = _ds()._v2_dedup_events(events)
    assert len(out) == 2, "different real classes at different times must not collapse"


def test_does_not_merge_same_class_on_different_dates():
    # Two real weekly instances on different dates must both survive.
    events = [
        {'title': 'Multi-Sport Class', 'child': 'Chloe', 'date': '2026-06-05 13:00',
         'source_subject': 'Multi Sport Fri 1pm'},
        {'title': 'Multi-Sport Class', 'child': 'Chloe', 'date': '2026-06-12 13:00',
         'source_subject': 'Multi Sport Fri 1pm'},
    ]
    out = _ds()._v2_dedup_events(events)
    assert len(out) == 2, "different weekly dates are different occurrences"
