"""An age range, a grade range or a clock time is not a date.

Second half of the range class (the first is tests/test_title_date_ranges.py).
That fix taught the resolver to prefer a month NAME over a range tail, which
left the case where there is no month name to prefer.

Measured over the 889 stored customer titles on 2026-07-28: a bare hyphenated
number pair with no month name occurs 38 times and NONE of them is a date. Run
against the corrector as it stood, 4 of 6 sampled real titles were given a
fabricated date derived from a child's AGE:

    'Downtown Wolves Basketball Summer Camp ends (Ages 7-14)' -> 2026-07-14
    'All-Sports Summer Camp ends (Ages 6-13)'                 -> 2026-06-13
    "9 Up's Week 6 Session End (Grades 4-6)"                  -> 2026-04-06
    'Nike Tennis Camp - Recreational (Ages 6-14, 9am-12pm)'   -> 2026-06-14

So the corrector abstains on that shape.

THE COST, deliberately accepted: a title writing Oct 14 as a bare "10-14" with
no month named is no longer correctable. Zero of 38 real occurrences were that,
and the standing founder rule is that a wrong date is worse than an uncorrected
one. Slash and dot forms and anything carrying its own YEAR are unaffected and
must keep working -- see TestFormsThatMustKeepWorking, which is the guard on
that boundary.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import claude_parser as cp  # noqa: E402

C = cp._title_date_contradiction

ANCHOR = '2026-08-01'


class TestRealCustomerTitlesThatWereBeingRedatedOffAnAgeRange:
    """All four are verbatim stored titles. Each was returning a date."""

    def test_ages_7_14_is_not_july_14(self):
        assert C('Downtown Wolves Basketball Summer Camp ends (Ages 7-14)',
                 ANCHOR) == (None, '')

    def test_ages_6_13_is_not_june_13(self):
        assert C('All-Sports Summer Camp ends (Ages 6-13)',
                 ANCHOR) == (None, '')

    def test_grades_4_6_is_not_april_6(self):
        assert C("9 Up's Week 6 Session End (Grades 4-6)",
                 ANCHOR) == (None, '')

    def test_ages_6_14_with_a_clock_range_is_not_june_14(self):
        assert C('Nike Tennis Camp - Recreational (Ages 6-14, 9am-12pm)',
                 ANCHOR) == (None, '')


class TestShapesThatAlreadyAbstained:
    """Controls. These never produced a date, because the leading number is not
    a valid month. They are here so a future widening cannot quietly start
    resolving them."""

    def test_ages_15_17_has_no_valid_month_number(self):
        assert C('Metro United Academy Camp ends (Ages 15-17)',
                 ANCHOR) == (None, '')

    def test_a_clock_time_range(self):
        assert C('Recreational Camp Check-in (daily, 8:45-9:00am)',
                 ANCHOR) == (None, '')


class TestTheAcceptedCost:
    def test_a_bare_hyphen_pair_meaning_a_date_is_no_longer_corrected(self):
        """"Field trip on 10-14" almost certainly means Oct 14, and we give that
        up on purpose. It is indistinguishable from "Ages 10-14" without a month
        name, 0 of 38 real occurrences were dates, and a wrong date is worse
        than an uncorrected one. Change this test only with new evidence."""
        assert C('Field trip on 10-14', ANCHOR) == (None, '')


class TestFormsThatMustKeepWorking:
    """The boundary of the abstain. Breaking any of these means the abstain got
    too greedy and is eating real dates."""

    def test_slash_form(self):
        assert C('Field trip on 10/14', ANCHOR)[0] == '2026-10-14'

    def test_dotted_form_with_year(self):
        assert C('Deposit due 6.20.26', ANCHOR)[0] == '2026-06-20'

    def test_hyphenated_form_carrying_a_four_digit_year(self):
        # A date that names its own year is not a bare pair. "06-20-2026"
        # cannot be an age range.
        assert C('Deposit due 06-20-2026', ANCHOR)[0] == '2026-06-20'

    def test_hyphenated_form_carrying_a_two_digit_year(self):
        assert C('Deposit due 10-14-26', ANCHOR)[0] == '2026-10-14'

    def test_a_month_name_is_untouched_by_this_rule(self):
        assert C('Picture day October 14', ANCHOR)[0] == '2026-10-14'

    def test_the_founder_pajama_anchor_still_corrects(self):
        assert C('Plan and pack pajamas for camper for Friday July 10th',
                 '2026-08-13')[0] == '2026-07-10'


class TestFailOpen:
    def test_no_raise_on_junk(self):
        assert C('Ages 6-13', 'not-a-date') == (None, '')
        assert C(None, ANCHOR) == (None, '')
