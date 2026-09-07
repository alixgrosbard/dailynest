"""A stale email must not be walked into the current week.

Every case here came off production logs for 2026-09-07, which was Labor
Day -- so every row the old code rolled onto that Monday landed on a day
with no school at all.

Two separate defects in `_enforce_weekday_sanity`, both live fleet-wide:

1. The roll-forward loop (`while new_date < today: += 7`) had no bound.
   A brand new customer's 24 July "Monday's field trip" email became a
   to-do dated 7 September -- the one dated item in her first ever
   briefing. Another family's fourteen August "Family worship" readings
   all landed on that same Monday.

2. The weekday was read out of `source_subject`, which every row from
   one email shares. On a school's calendar dump a single "Monday"
   re-dated Picture Day (Wed), Lower School Picture Day (Thu) and Noon
   Dismissal (Fri) onto one Monday.
"""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import datetime as dt_mod
from datetime import datetime as real_dt

import claude_parser


TODAY = real_dt(2026, 9, 6, 10, 0, 0)


def make_parser():
    from claude_parser import ClaudeParser
    return ClaudeParser(user_name='Carly Braathen', known_children=[])


class _Frozen(real_dt):
    @classmethod
    def now(cls, tz=None):
        return TODAY


def run(items, date_field='deadline'):
    """Run the validator with 'today' frozen to 2026-09-06."""
    original = dt_mod.datetime
    original_parser = claude_parser.datetime
    dt_mod.datetime = _Frozen
    claude_parser.datetime = _Frozen
    try:
        return make_parser()._enforce_weekday_sanity(items, date_field)
    finally:
        dt_mod.datetime = original
        claude_parser.datetime = original_parser


# ---------- defect 1: the unbounded roll-forward ---------------------

def test_carly_july_field_trip_does_not_become_due_on_labor_day():
    """The row that would have led a new customer's first briefing.

    Received 24 July (a Friday), about "Monday's field trip" -- so the
    real date was Monday 27 July. The old code nudged to 27 July then
    rolled +7 six times onto 7 September, which was Labor Day.
    """
    items = [{
        'task': "Let school know if Bodey will not attend Monday's field trip",
        'deadline': '2026-07-24',
        'gmail_id': 'e1',
    }]
    out = run(items)
    assert out[0]['deadline'][:10] == '2026-07-24', (
        'a six-week-old email must keep its stale date so the '
        'past-deadline filter can drop it'
    )
    assert out[0].get('_routing_source') != 'weekday_sanity'


def test_a_stale_row_left_alone_is_then_dropped_as_past():
    """Leaving the date stale is only safe because the next validator
    drops it. Pin the two halves together."""
    items = [{
        'task': "Let school know if Bodey will not attend Monday's field trip",
        'deadline': '2026-07-24',
        'gmail_id': 'e1',
    }]
    kept = run(items)
    original = dt_mod.datetime
    dt_mod.datetime = _Frozen
    try:
        survivors = make_parser()._filter_past_deadlines(kept, 'deadline')
    finally:
        dt_mod.datetime = original
    assert survivors == [], 'the stale field trip must not reach the letter'


AUGUST_DEVOTIONALS = [
    '2026-08-12', '2026-08-13', '2026-08-14', '2026-08-18', '2026-08-19',
    '2026-08-20', '2026-08-21', '2026-08-25', '2026-08-26', '2026-08-27',
    '2026-08-28',
]


def test_a_reading_plan_from_one_email_does_not_stack_onto_one_monday():
    """The shape this actually shipped in on 2026-09-01: one reading-plan
    email whose subject says Monday once, and a row per August day. Every
    row was rolled onto Monday 7 September, so a single briefing would
    have carried the whole month. The subject cannot re-date them."""
    items = [
        {'task': f'Family worship: John reading {i}', 'deadline': d,
         'source_subject': 'Family worship plan — starts Monday',
         'gmail_id': 'devo-plan'}
        for i, d in enumerate(AUGUST_DEVOTIONALS)
    ]
    out = run(items)
    assert [it['deadline'][:10] for it in out] == AUGUST_DEVOTIONALS
    assert not any(it['deadline'][:10] == '2026-09-07' for it in out)


def test_stale_readings_are_refused_even_arriving_one_per_email():
    """Same rows, but each its own single-reminder email, so the subject
    is fair evidence and only the drift cap stands between them and
    today. Everything older than a week keeps its date; the one sent last
    Friday takes the designed one-week roll."""
    items = [
        {'task': f'Family worship: John reading {i}', 'deadline': d,
         'source_subject': 'Family worship — Monday reading',
         'gmail_id': f'devo-{i}'}
        for i, d in enumerate(AUGUST_DEVOTIONALS)
    ]
    out = run(items)
    moved = [it['deadline'][:10] for it in out
             if it['deadline'][:10] == '2026-09-07']
    assert len(moved) == 1, (
        'only the 28 August row is within one week of its own Monday; '
        'the other ten are stale and must keep their dates'
    )
    assert [it['deadline'][:10] for it in out[:10]] == AUGUST_DEVOTIONALS[:10]


def test_the_cap_is_exactly_a_nudge_plus_one_week():
    """The cap bounds the two things the override is for: a weekday-math
    slip (at most 3 days) and one roll to next week's occurrence."""
    assert claude_parser.ClaudeParser._WEEKDAY_SANITY_MAX_DRIFT_DAYS == 10


def test_next_weeks_occurrence_still_rolls_forward():
    """The behaviour the roll-forward was built for survives. Email
    parsed Tue 1 Sep saying Monday; nearest Monday is 31 Aug which is
    past, so next Monday (7 Sep) is right and the drift is 6 days."""
    items = [{'task': 'Practice', 'deadline': '2026-09-01',
              'source_subject': 'Practice moved to Monday', 'gmail_id': 'e1'}]
    out = run(items)
    assert out[0]['deadline'][:10] == '2026-09-07'
    assert out[0]['_routing_source'] == 'weekday_sanity'


def test_the_ordinary_one_day_slip_is_still_corrected():
    """Parser said Wed 9 Sep, sender said Tuesday -> Tue 8 Sep."""
    items = [{'task': 'Return permission slip', 'deadline': '2026-09-09',
              'source_subject': 'Battle of the Books — due Tuesday',
              'gmail_id': 'e1'}]
    out = run(items)
    assert out[0]['deadline'][:10] == '2026-09-08'


def test_a_far_future_row_is_still_nudged():
    """The cap is on drift, not on distance. A February 2027 book fair
    listed as Thursday when the sender said Monday still moves."""
    items = [{'title': 'HPS Book Fair Ends', 'date': '2027-02-04',
              'source_subject': 'Book fair week — ends Monday',
              'gmail_id': 'e1'}]
    out = run(items, 'date')
    assert out[0]['date'][:10] == '2027-02-01'


def test_drift_is_measured_from_the_parsed_date_not_from_today():
    """A row already 10 days out that only needs a 1-day nudge is not
    refused for being far from today."""
    items = [{'task': 'Chess club', 'deadline': '2026-09-30',
              'source_subject': 'Chess club Tuesday', 'gmail_id': 'e1'}]
    out = run(items)
    assert out[0]['deadline'][:10] == '2026-09-29'


# ---------- defect 2: one subject, many rows -------------------------

def test_one_monday_in_a_calendar_dump_does_not_redate_every_row():
    """Real rows from 2026-09-01. Picture Day was genuinely Wed 9 Sep,
    Lower School Picture Day Thu 10 Sep, Noon Dismissal Fri 4 Sep. The
    shared subject's single "Monday" moved all three onto 7 September --
    Labor Day, when there is no school and no picture day."""
    subject = 'Week ahead — starts Monday'
    items = [
        {'title': 'Upper School Picture Day', 'date': '2026-09-09',
         'source_subject': subject, 'gmail_id': 'cal-1'},
        {'title': 'Lower School Picture Day', 'date': '2026-09-10',
         'source_subject': subject, 'gmail_id': 'cal-1'},
        {'title': 'Noon Dismissal', 'date': '2026-09-11',
         'source_subject': subject, 'gmail_id': 'cal-1'},
    ]
    out = run(items, 'date')
    assert [it['date'][:10] for it in out] == [
        '2026-09-09', '2026-09-10', '2026-09-11']
    assert not any(it['date'][:10] == '2026-09-07' for it in out)


def test_a_row_naming_its_own_weekday_is_still_corrected_in_a_dump():
    """The subject is distrusted, the row's own words are not. Only the
    chapel row says Monday, so only it moves."""
    subject = 'Week ahead — starts Monday'
    items = [
        {'title': 'Lower School Picture Day', 'date': '2026-09-10',
         'source_subject': subject, 'gmail_id': 'cal-1'},
        {'title': 'Monday chapel', 'date': '2026-09-09',
         'source_subject': subject, 'gmail_id': 'cal-1'},
    ]
    out = run(items, 'date')
    assert out[0]['date'][:10] == '2026-09-10'
    assert out[1]['date'][:10] == '2026-09-07'


def test_a_single_reminder_still_trusts_its_subject():
    """One email, one dated row: the case the validator was written for.
    The subject stays evidence."""
    items = [
        {'task': 'Bring cleats', 'deadline': '2026-09-09',
         'source_subject': 'Soccer practice Monday', 'gmail_id': 'one'},
        {'task': 'Unrelated, other email', 'deadline': '2026-09-15',
         'source_subject': 'Nothing here', 'gmail_id': 'two'},
    ]
    out = run(items)
    assert out[0]['deadline'][:10] == '2026-09-07'


def test_two_rows_from_different_emails_each_keep_their_subject():
    """The count is per source email, not per batch. Two one-row emails
    are two single reminders."""
    items = [
        {'task': 'Bring cleats', 'deadline': '2026-09-09',
         'source_subject': 'Soccer practice Monday', 'gmail_id': 'a'},
        {'task': 'Bring goggles', 'deadline': '2026-09-10',
         'source_subject': 'Swim lesson Tuesday', 'gmail_id': 'b'},
    ]
    out = run(items)
    assert out[0]['deadline'][:10] == '2026-09-07'
    assert out[1]['deadline'][:10] == '2026-09-08'


def test_multi_weekday_subject_is_still_ignored():
    """The original guard is untouched."""
    items = [{'task': 'X', 'deadline': '2026-09-09',
              'source_subject': 'Monday and Tuesday sessions',
              'gmail_id': 'e1'}]
    out = run(items)
    assert out[0]['deadline'][:10] == '2026-09-09'


def test_no_date_and_unparseable_date_are_left_alone():
    items = [
        {'task': 'No date', 'deadline': '',
         'source_subject': 'Monday thing', 'gmail_id': 'e1'},
        {'task': 'Junk date', 'deadline': 'next monday',
         'source_subject': 'Monday thing', 'gmail_id': 'e2'},
    ]
    out = run(items)
    assert out[0]['deadline'] == ''
    assert out[1]['deadline'] == 'next monday'


def test_time_of_day_survives_a_correction():
    items = [{'task': 'Pickup', 'deadline': '2026-09-09 15:30',
              'source_subject': 'Pickup Tuesday', 'gmail_id': 'e1'}]
    out = run(items)
    assert out[0]['deadline'] == '2026-09-08 15:30'
