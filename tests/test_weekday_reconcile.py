"""Weekday-vs-date reconciliation (founder spot-check 2026-07-25, joshgold).

An item for July 29 was labelled "Tuesday" in the subject line and the body.
July 29, 2026 is a Wednesday. The word came verbatim out of the sender's
email, so we republished their mistake as our own fact -- the exact failure
that makes a parent miss a day.

A weekday printed next to an explicit month/day is checkable: the date
decides. This pass rewrites the WORD when the two disagree, never the date,
and leaves bare weekdays alone (they may name a different day than the row,
or be part of an event's name).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_sender import DigestSender  # noqa: E402

R = DigestSender._reconcile_weekday_with_date


class TestCorrectsWrongWeekday:
    def test_founder_anchor_july_29_is_wednesday(self):
        out = R('Benji therapy call Tuesday, July 29', '2026-07-29')
        assert out == 'Benji therapy call Wednesday, July 29'

    def test_no_comma(self):
        assert R('Theme Day Tuesday July 29', '2026-07-29') == \
            'Theme Day Wednesday July 29'

    def test_ordinal_suffix(self):
        # Aug 13, 2026 is a Thursday.
        assert R('Pack pajamas Monday August 13th', '2026-08-13') == \
            'Pack pajamas Thursday August 13th'

    def test_abbreviated_month(self):
        assert R('Dropoff Tuesday, Jul 29', '2026-07-29') == \
            'Dropoff Wednesday, Jul 29'

    def test_month_with_period(self):
        assert R('Picnic Tuesday, Jul. 29', '2026-07-29') == \
            'Picnic Wednesday, Jul. 29'

    def test_date_then_weekday_parenthesised(self):
        assert R('Last day July 29 (Tuesday)', '2026-07-29') == \
            'Last day July 29 (Wednesday)'

    def test_date_then_weekday_comma(self):
        assert R('Closes July 29, Tuesday', '2026-07-29') == \
            'Closes July 29, Wednesday'

    def test_lowercase_input_still_matched(self):
        # Prose case: the replacement is the properly-cased weekday name.
        assert 'Wednesday' in R('due tuesday, july 29', '2026-07-29')

    def test_corrects_a_date_other_than_the_row_date(self):
        # The reconciler checks the weekday against the date printed beside
        # it, not against the row -- an item dated Jul 29 may legitimately
        # reference Jul 31, and that reference must still be right.
        out = R('RSVP by Tuesday, July 31 for the Jul 29 trip', '2026-07-29')
        assert 'Friday, July 31' in out


class TestLeavesCorrectTextAlone:
    def test_already_correct_is_untouched(self):
        s = 'Magic Show Wednesday, July 29'
        assert R(s, '2026-07-29') == s

    def test_bare_weekday_untouched(self):
        # No date beside it -> not checkable, and it may name a different day.
        s = 'Permission slip due Friday'
        assert R(s, '2026-07-29') == s

    def test_event_name_weekday_untouched(self):
        s = 'Family Friday assembly'
        assert R(s, '2026-07-29') == s

    def test_quoted_span_untouched(self):
        s = 'Theme is "Tuesday, July 29" per the flyer'
        assert R(s, '2026-07-29') == s

    def test_impossible_date_untouched(self):
        s = 'Tuesday, February 30'
        assert R(s, '2026-07-29') == s

    def test_date_only_untouched(self):
        s = 'Field trip July 29'
        assert R(s, '2026-07-29') == s


class TestYearSelection:
    def test_nearest_year_wins_across_new_year(self):
        # A late-December item mentioning January 3 means the NEXT January.
        # Jan 3 2027 is a Sunday; Jan 3 2026 is a Saturday.
        out = R('Return Monday, January 3', '2026-12-28')
        assert 'Sunday, January 3' in out

    def test_leap_day_resolves_to_a_leap_year(self):
        # Feb 29 exists only in 2028 among 2027/2028/2029 -> Tuesday.
        out = R('Leap party Monday, February 29', '2028-03-01')
        assert 'Tuesday, February 29' in out


class TestFailOpen:
    def test_empty_and_missing_inputs(self):
        assert R('', '2026-07-29') == ''
        assert R(None, '2026-07-29') is None
        assert R('Tuesday, July 29', '') == 'Tuesday, July 29'
        assert R('Tuesday, July 29', None) == 'Tuesday, July 29'

    def test_unparseable_row_date(self):
        s = 'Tuesday, July 29'
        assert R(s, 'not-a-date') == s


class TestWiredIntoTheRenderChokepoint:
    """The reconciler must run for text with no relative day-word at all --
    that text used to fall straight through the early return."""

    def test_pure_resolver_applies_reconciliation(self):
        out = DigestSender._resolve_relative_daywords_pure(
            'Benji therapy call Tuesday, July 29', '2026-07-29', '2026-07-25')
        assert out == 'Benji therapy call Wednesday, July 29'

    def test_both_passes_compose(self):
        # "tomorrow" resolves against the render day AND the weekday is fixed.
        out = DigestSender._resolve_relative_daywords_pure(
            'Wear white tomorrow, Tuesday, July 29', '2026-07-29',
            '2026-07-20')
        assert 'Wednesday' in out
        assert 'tomorrow' not in out.lower()
