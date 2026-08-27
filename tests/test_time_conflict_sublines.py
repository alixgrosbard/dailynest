"""One row must never ship two different clock times for the same thing.

J Korver's first letter (2026-08-27) rendered, under one heading:
    JV Volleyball practice - Kyra
    Practice 4:00-6:00 PM in Boyd.
    Practice 4:00-5:30 PM in Boyd.
A fold kept an email and its later correction, so a brand-new customer could
not tell when to collect their kid. Offline, no network.
"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from description_hygiene import contradicts_on_time


class TestTheKorverRow:
    def test_the_shipped_pair_is_a_contradiction(self):
        assert contradicts_on_time(
            'Practice 4:00-6:00 PM in Boyd.',
            'Practice 4:00-5:30 PM in Boyd.')

    def test_en_dash_and_unicode_dashes_match_too(self):
        assert contradicts_on_time(
            'Practice 4:00–6:00 PM in Boyd.',
            'Practice 4:00–5:30 PM in Boyd.')

    def test_symmetric(self):
        a, b = 'Doors open 6:00 pm at the gym', 'Doors open 6:30 pm at the gym'
        assert contradicts_on_time(a, b) and contradicts_on_time(b, a)


class TestWhatMustSurvive:
    """Dropping a line deletes information, so the guard stays narrow."""

    def test_numbered_sessions_are_not_a_contradiction(self):
        # The whole reason bare integers are never folded out.
        assert not contradicts_on_time('Session 1', 'Session 2')
        assert not contradicts_on_time(
            'Bus 3 leaves at 8:00 am', 'Bus 4 leaves at 8:00 am')

    def test_different_sentences_that_share_a_time(self):
        assert not contradicts_on_time(
            'Practice 4:00 PM in Boyd.', 'Pickup 4:00 PM at the gate.')

    def test_a_line_with_no_time_is_never_dropped(self):
        assert not contradicts_on_time(
            'Bring water and athletic shoes', 'Bring a packed lunch')
        assert not contradicts_on_time(
            'Practice in Boyd.', 'Practice 4:00 PM in Boyd.')

    def test_identical_lines_are_left_to_the_exact_dupe_pass(self):
        assert not contradicts_on_time(
            'Practice 4:00 PM in Boyd.', 'Practice 4:00 PM in Boyd.')

    def test_bare_times_alone_never_collapse(self):
        assert not contradicts_on_time('4:00 PM', '5:30 PM')
        assert not contradicts_on_time('4:00-6:00 PM', '4:00-5:30 PM')

    def test_fails_open_on_junk(self):
        assert not contradicts_on_time(None, 'Practice 4:00 PM in Boyd.')
        assert not contradicts_on_time('', '')
        assert not contradicts_on_time('Practice 4:00 PM', None)
