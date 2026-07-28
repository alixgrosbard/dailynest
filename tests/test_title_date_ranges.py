"""A day RANGE in a title must never become a single fabricated date.

Found 2026-07-28 while scoping the retroactive title-date correction endpoint.
The corrector shipped in 533ca35 was run against a real customer title before
anything was built on top of it:

    _title_date_contradiction(
        'Register for Conservatory: Scene into Song (July 6-10)', '2027-03-01')
    -> ('2027-06-10', 'md_num')

The title says JULY 6-10. The corrector returns JUNE 10 -- wrong month, wrong
day -- and stamps _date_corrected_from so it reads as audited.

Root cause: date_resolver._MD_NUM_RE accepts '-' as a separator, and
resolve_reference tries md_num BEFORE md_name. So in "July 6-10" the fragment
"6-10" matches as month=6/day=10 and the function returns before the word
"July" is ever looked at.

Two rules pinned here:

1. RESOLVER PRECEDENCE. A bare hyphenated pair must not win as month/day when
   the same string names a month. "Book fair Oct 12-16" is October, not
   December.

2. TITLE ABSTAIN. _title_date_contradiction corrects a single explicit date.
   When the title carries a RANGE it returns (None, '') and the row is left
   alone. Taking the range start is a positive claim that needs its own
   evidence; the founder's standing rule is that a wrong date is worse than an
   unverified one.

Titles below are real customer shapes (laurajill.altman's drama-conservatory
cluster, heather.n.soffer's camp) or the founder-cited camp range.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import claude_parser as cp  # noqa: E402
import date_resolver as dr  # noqa: E402

C = cp._title_date_contradiction


class TestResolverPrefersTheMonthNameOverARangeTail:
    """date_resolver.resolve_reference, the shared primitive. A month name in
    the string beats a hyphenated numeric pair that is really a day range."""

    def test_july_6_10_is_july_not_june(self):
        got, cue = dr.resolve_reference('Vacation week July 6-10', '2026-08-01')
        assert (got.month, got.day) == (7, 6)
        assert cue == 'md_name'

    def test_oct_12_16_is_october_not_december(self):
        got, cue = dr.resolve_reference('Book fair Oct 12-16', '2026-08-01')
        assert (got.month, got.day) == (10, 12)
        assert cue == 'md_name'

    def test_august_3_7_is_august_not_march(self):
        got, cue = dr.resolve_reference('Session 2 (August 3-7)', '2026-08-01')
        assert (got.month, got.day) == (8, 3)
        assert cue == 'md_name'

    def test_march_3_7_keeps_the_range_start(self):
        got, cue = dr.resolve_reference('Spirit Week March 3-7', '2026-08-01')
        assert (got.month, got.day) == (3, 3)
        assert cue == 'md_name'

    def test_cross_month_range_takes_the_start(self):
        got, cue = dr.resolve_reference('Camp Walden June 25 - August 14',
                                        '2026-08-01')
        assert (got.month, got.day) == (6, 25)
        assert cue == 'md_name'


class TestGenuineNumericDatesStillResolve:
    """The precedence fix must not cost us real m/d dates. No month name in the
    string means nothing changed."""

    def test_slash_date_is_untouched(self):
        got, cue = dr.resolve_reference('Field trip on 10/14', '2026-08-01')
        assert (got.month, got.day) == (10, 14)
        assert cue == 'md_num'

    def test_hyphen_date_without_a_month_name_is_untouched(self):
        got, cue = dr.resolve_reference('Field trip on 10-14', '2026-08-01')
        assert (got.month, got.day) == (10, 14)
        assert cue == 'md_num'

    def test_dotted_date_with_year_is_untouched(self):
        got, cue = dr.resolve_reference('Deposit due 6.20.26', '2026-08-01')
        assert (got.year, got.month, got.day) == (2026, 6, 20)
        assert cue == 'md_num'

    def test_iso_still_wins_outright(self):
        got, cue = dr.resolve_reference('Trip on 2026-10-14 in October',
                                        '2026-08-01')
        assert (got.month, got.day) == (10, 14)
        assert cue == 'iso'


class TestTitleCorrectorAbstainsOnRanges:
    """The customer-visible half. A range title is left exactly as stored."""

    def test_the_laurajill_conservatory_title(self):
        # The fixture that caught this. Stored 2027-03-01, minted 2026-06-08.
        assert C('Register for Conservatory: Scene into Song (July 6-10)',
                 '2027-03-01') == (None, '')

    def test_hyphen_range(self):
        assert C('Vacation week July 6-10', '2026-08-01') == (None, '')

    def test_en_dash_range(self):
        # En-dashes occur in real titles; the numeric matcher never sees them,
        # so only the abstain rule catches this shape.
        assert C('Vacation week July 6–9', '2026-08-01') == (None, '')

    def test_em_dash_range(self):
        assert C('Vacation week July 6—10', '2026-08-01') == (None, '')

    def test_spaced_range(self):
        assert C('Spirit Week March 3 - 7', '2026-08-01') == (None, '')

    def test_cross_month_range(self):
        assert C('Camp Walden June 25 - August 14', '2026-08-01') == (None, '')

    def test_abbreviated_month_range(self):
        assert C('Book fair Oct 12-16', '2026-08-01') == (None, '')

    def test_parenthesised_range(self):
        assert C('Session 2 (August 3-7)', '2026-08-01') == (None, '')

    def test_ordinal_range(self):
        assert C('Camp week July 6th-10th', '2026-08-01') == (None, '')


class TestSingleDateTitlesStillCorrect:
    """The abstain must not swallow the class 533ca35 exists to fix."""

    def test_the_founder_pajama_anchor_still_corrects(self):
        got, cue = C('Plan and pack pajamas for camper for Friday July 10th '
                     "(Jammin' in our Jammies dress-up day)", '2026-08-13')
        assert got == '2026-07-10'
        assert cue == 'md_name'

    def test_a_hyphenated_word_is_not_a_date_range(self):
        # 'dress-up' sits in the anchor title; it must not trip the abstain.
        assert C('Dress-up day July 10th', '2026-08-13')[0] == '2026-07-10'

    def test_a_time_range_is_not_a_date_range(self):
        assert C('Meet the teacher 6-7pm September 3', '2026-08-01')[0] \
            == '2026-09-03'

    def test_plain_month_day_still_corrects(self):
        assert C('Picture day October 14', '2026-08-01')[0] == '2026-10-14'

    def test_heather_gold_rush_single_date_still_corrects(self):
        assert C('Gold Rush Day February 4', '2026-07-30')[0] == '2026-02-04'

    def test_undated_title_is_still_left_alone(self):
        assert C('Gold Rush', '2026-07-30') == (None, '')


class TestAbstainIsFailOpen:
    def test_garbage_does_not_raise(self):
        assert C('July 6-10', 'not-a-date') == (None, '')
        assert C(None, '2026-08-01') == (None, '')
        assert C('', '') == (None, '')


class TestBareHyphenPairIsNotADate:
    """A hyphenated number pair with NO month name is almost never a date in a
    real customer title.

    EVIDENCE (2026-07-28, scan of 889 stored titles across 9 accounts): 38
    titles contain a bare hyphenated pair and ZERO of them are dates. They are
    ages, grades and clock times. Read as month/day they produce a date derived
    from a CHILD'S AGE — "All-Sports Summer Camp ends (Ages 6-13)" resolved to
    June 13, and "Week 6 Session End (Grades 4-6)" to April 6.

    THE COST, accepted deliberately: a title writing Oct 14 as a bare "10-14",
    with no month named, is no longer correctable. Slash/dot forms ("10/14")
    and year-bearing dates are unaffected. If you are here because you want
    that case back, you need evidence that bare hyphen DATES occur in real
    titles often enough to outweigh re-dating items off age ranges.

    Scope note: the abstain lives in the CORRECTOR, not in resolve_reference,
    so the shadow admission points and the QUOTE_STRIP date probe are
    unchanged (see test_hyphen_date_without_a_month_name_is_untouched).
    """

    # The real titles, verbatim from customer data.
    def test_age_range_does_not_become_a_date(self):
        assert C('Downtown Wolves Basketball Summer Camp ends (Ages 7-14)',
                 '2026-08-01') == (None, '')

    def test_age_range_six_to_thirteen_is_not_june_13(self):
        assert C('All-Sports Summer Camp ends (Ages 6-13)',
                 '2026-08-01') == (None, '')

    def test_grade_range_is_not_april_6(self):
        assert C("9 Up's Week 6 Session End (Grades 4-6)",
                 '2026-08-01') == (None, '')

    def test_age_range_with_a_clock_range_abstains(self):
        assert C('Nike Tennis Camp - Recreational (Ages 6-14, 9am-12pm)',
                 '2026-08-01') == (None, '')

    def test_clock_time_range_abstains(self):
        assert C('Recreational Camp Check-in (daily, 8:45-9:00am)',
                 '2026-08-01') == (None, '')

    def test_control_pair_that_cannot_be_a_month_already_abstained(self):
        # 15 is not a month, so this abstained before the fix too. Present so a
        # regression that breaks the OTHER cases doesn't hide behind this one.
        assert C('Metro United Academy Camp ends (Ages 15-17)',
                 '2026-08-01') == (None, '')

    # Guardrails: the abstain must be narrow.
    def test_slash_date_still_corrects(self):
        assert C('Field trip on 10/14', '2026-08-01')[0] == '2026-10-14'

    def test_month_name_beside_a_number_pair_still_corrects(self):
        # A month name is present, so this is not the bare-pair class.
        assert C('Half day Nov 5 (grades 4-6)', '2026-08-01')[0] == '2026-11-05'

    def test_founder_pajama_anchor_still_corrects(self):
        assert C('Plan and pack pajamas for camper for Friday July 10th',
                 '2026-08-13')[0] == '2026-07-10'
