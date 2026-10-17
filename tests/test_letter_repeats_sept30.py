"""One fact, one row: the repeats in the letters delivered 2026-09-30.

Every positive case is a pair (or trio) of rows read off that morning's
Resend HTML. Every negative case is the nearest thing that must stay two
rows, because dropping a real item is worse than showing one twice.
"""

import copy
from datetime import datetime

import letter_standard as ls
import row_hygiene as rh


def _ev(title, date, time='', kid='', desc='', end='', **kw):
    row = {'title': title, 'date': date, 'time': time, 'child': kid,
           'description': desc}
    if end:
        row['end_date'] = end
    row.update(kw)
    return row


def _ac(task, deadline, kid='', desc=''):
    return {'task': task, 'deadline': deadline, 'child': kid,
            'description': desc}


def _same(a, b, kind, kids=(), orgs=()):
    """What the renderer asks: the comparator, then the confirmer."""
    return (rh.are_duplicates(a, b, kind, kids, orgs)
            and ls._html_twins(a, b, kids, orgs))


MEG_KIDS = ['Eddie', 'Louie', 'Charlie']
MEG_ORGS = ['Fieldston Middle', 'ECFS', 'Ethical Culture Fieldston School']


class TestSameFactTwoWordings:
    def test_psat_with_and_without_its_clock(self):
        # Mark Anfang
        assert _same(_ev('GCDS: PSAT', '2026-10-07', '8:30 AM', 'Taylor'),
                     _ev('GCDS: PSAT (Grades 10-11)', '2026-10-07', '', 'Taylor'),
                     'event', ['Taylor'], ['Greenwich Country Day School'])

    def test_school_name_on_one_side_only(self):
        # Marisa Rose
        assert _same(_ev("St. Paul's: Columbus Day (No School)", '2026-10-12', kid='Stevie Rose'),
                     _ev('Columbus Day (school closed)', '2026-10-12', kid='Stevie Rose',
                         desc='Published school calendar', location="St Paul's Day School",
                         school_calendar_key='spds'),
                     'event', ['Stevie Rose'], ["St. Paul's Day School"])

    def test_studio_initials_closed(self):
        # Emily Schiller
        assert _same(_ev('New England Dance Academy: closed', '2026-10-12'),
                     _ev('NEDA: closed', '2026-10-12'), 'event', ['Leo'])

    def test_make_up_and_makeup(self):
        # Emily Schiller
        assert _same(_ev('Attleboro Youth Soccer: make-up game', '2026-10-06', '5:15 PM'),
                     _ev('AYS Soccer: makeup game', '2026-10-06', '5:15 PM'),
                     'event', ['Leo'])

    def test_credit_card_and_payment_card(self):
        # Emily Schiller
        assert _same(_ac('Confirm NEDA credit card on file', '2026-10-01'),
                     _ac('Confirm NEDA payment card is on file', '2026-10-01'),
                     'action', ['Leo'])

    def test_first_grade_and_1st_grade(self):
        # Meg Vlasto
        assert _same(_ev('Ethical Culture: 1st Grade Open School Night', '2026-10-01',
                         '6:00 PM', 'Louie'),
                     _ev('Fieldston First Grade: Open School Night', '2026-10-01', '', 'Louie'),
                     'event', MEG_KIDS, MEG_ORGS)

    def test_kid_name_before_the_colon_is_not_an_organisation(self):
        # Meg Vlasto
        assert _same(_ev('Dr. Joshua Korth: meeting with Charlie', '2026-10-02',
                         '6:45 PM', 'Charlie'),
                     _ev('Charlie: meeting with Dr. Korth', '2026-10-02', '6:45 PM', 'Charlie'),
                     'event', MEG_KIDS, MEG_ORGS)

    def test_capital_initials_that_begin_the_other_name(self):
        # Meg Vlasto: SWFS is Stephen Wise Free Synagogue
        assert _same(_ev('SWFS: 6th-7th Grade Bnai Mitzvah Parent Meeting', '2026-10-14', '6:00 PM'),
                     _ev('Stephen Wise: 6th-7th Grade Bnai Mitzvah Parent Meeting',
                         '2026-10-14', '6:00 PM'),
                     'event', MEG_KIDS, MEG_ORGS)


class TestStillTwoRows:
    def test_two_organisations_closed_the_same_day(self):
        assert not rh.are_duplicates(_ev('Riverdale: closed', '2026-10-12'),
                                     _ev('NEDA: closed', '2026-10-12'), 'event')

    def test_one_word_on_two_days(self):
        assert not rh.are_duplicates(_ev('GCDS: PSAT', '2026-10-07', '8:30 AM'),
                                     _ev('GCDS: PSAT', '2026-10-14'), 'event')

    def test_one_word_with_clocks_that_disagree(self):
        assert not rh.are_duplicates(_ev('GCDS: PSAT', '2026-10-07', '8:30 AM'),
                                     _ev('GCDS: PSAT', '2026-10-07', '1:00 PM'), 'event')

    def test_school_name_on_one_side_and_more_words_on_the_other(self):
        assert not rh.are_duplicates(
            _ev("St. Paul's: Columbus Day parade", '2026-10-12'),
            _ev('Columbus Day (school closed)', '2026-10-12'), 'event',
            [], ["St. Paul's Day School"])

    def test_initials_that_only_start_like_the_other_name(self):
        # Only named aliases count, never "starts with the same letters".
        assert rh.org_prefixes_conflict("SAR Academy: Open House", "Saint Ann's: Open House")
        assert rh.org_prefixes_conflict('USTA: tournament', 'Upper School: tournament')
        assert rh.org_prefixes_conflict('SWFS: parent meeting', 'Temple Emanu: parent meeting')

    def test_one_shared_word_needs_something_else_tying_the_rows(self):
        # Opus review: "Soccer: practice" / a bare "Practice" and two
        # schools' closures sharing a first word stayed two rows on main.
        for a, b in [(_ev('Soccer: practice', '2026-10-01'), _ev('Practice', '2026-10-01')),
                     (_ev('Hockey: practice', '2026-10-01', kid='Jack'), _ev('Practice', '2026-10-01')),
                     (_ev('Jack: game', '2026-10-01', '9:00 AM', 'Jack'), _ev('Soccer: game', '2026-10-01')),
                     (_ev('Pediatrician: appointment', '2026-10-01', kid='Jack'),
                      _ev('Appointment', '2026-10-01')),
                     (_ev('Lincoln Elementary: closed', '2026-10-01'),
                      _ev('Lincoln Middle: closed', '2026-10-01')),
                     (_ev('Dance Studio: closed', '2026-10-01'), _ev('Closed', '2026-10-01'))]:
            assert not rh.are_duplicates(a, b, 'event', ['Jack', 'Lucie']), (a, b)
        rows = [_ev('Soccer: practice', '2026-10-01', '4:00 PM'), _ev('Practice', '2026-10-01'),
                _ev('Hockey: practice', '2026-10-01', '6:00 PM')]
        assert len(rh.fold_duplicates(rows, 'event', ['Jack'])[0]) == 3

    def test_minutes_apart_still_fold_in_a_group(self):
        # The 2026-09-20 near-clock fold (Jen Himmel) must survive the group guard.
        rows = [_ev('Riverdale: All School Shabbat and Friday Classroom Drop-Off', '2026-09-25', '8:15 AM'),
                _ev('Riverdale: All School Shabbat', '2026-09-25', '8:25 AM')]
        assert rh.are_duplicates(rows[0], rows[1], 'event')
        assert len(rh.fold_duplicates(rows, 'event')[0]) == 1

    def test_the_same_kid_is_not_enough_for_one_word(self):
        # Second review: one kid has many practices, lessons and tests.
        for a, b in [(_ev('Soccer: practice', '2026-10-01', '4:00 PM', 'Jack'),
                      _ev('Practice', '2026-10-01', kid='Jack')),
                     (_ev('Piano: lesson', '2026-10-01', kid='Jack'),
                      _ev('Lesson', '2026-10-01', '5:00 PM', 'Jack')),
                     (_ev('Math: test', '2026-10-01', kid='Jack'), _ev('Test', '2026-10-01', kid='Jack'))]:
            assert not rh.are_duplicates(a, b, 'event', ['Jack']), (a, b)
        for rows in ([_ev('Soccer: practice', '2026-10-01', '4:00 PM', 'Jack'),
                      _ev('Practice', '2026-10-01', kid='Jack'),
                      _ev('Hockey: practice', '2026-10-01', '6:00 PM', 'Jack')],
                     [_ev('Math: test', '2026-10-01', kid='Jack'), _ev('Test', '2026-10-01', kid='Jack'),
                      _ev('Spelling: test', '2026-10-01', kid='Jack')]):
            assert len(rh.fold_duplicates(rows, 'event', ['Jack'])[0]) == 3

    def test_a_school_calendar_row_only_vouches_for_its_own_school(self):
        cal = _ev('Picture Day', '2026-10-01', desc='Published school calendar',
                  location='Riverside Elementary', school_calendar_key='riverside')
        for other in (_ev('Dance Academy: Picture day', '2026-10-01', kid='Lucie'),
                      _ev('Soccer: Picture day', '2026-10-01')):
            assert not rh.are_duplicates(other, dict(cal), 'event', ['Lucie']), other['title']
        assert rh.are_duplicates(_ev('Riverside: Picture day', '2026-10-01'), dict(cal),
                                 'event', ['Lucie'], ['Riverside Elementary'])

    def test_numbered_schools_are_not_initials(self):
        for a, b in [('PS 321: Picture day', 'Packer School: Picture day'),
                     ('MS 51: closed', 'Montessori School: closed')]:
            assert not rh.are_duplicates(_ev(a, '2026-10-01'), _ev(b, '2026-10-01'), 'event'), a

    def test_different_kids_before_the_colon(self):
        assert not rh.are_duplicates(
            _ev('Charlie: meeting with Dr. Korth', '2026-10-02', '6:45 PM', 'Charlie'),
            _ev('Eddie: meeting with Dr. Korth', '2026-10-02', '6:45 PM', 'Eddie'),
            'event', MEG_KIDS)

    def test_a_different_card_word_elsewhere_is_left_alone(self):
        a, b = rh.spelled_alike('Pay tuition by credit card', 'Send the gift card')
        assert (a, b) == ('Pay tuition by credit card', 'Send the gift card')

    def test_a_hyphen_is_only_joined_when_the_other_title_spells_it_joined(self):
        assert rh.spelled_alike('Pre-K picnic', 'Pre-K picnic') == ('Pre-K picnic', 'Pre-K picnic')
        assert rh.spelled_alike('make-up game', 'rain date')[0] == 'make-up game'


HAMILTON_KIDS = ['Carter', 'Quinn']
HAMILTON_ORGS = ['First Baptist Cumming Weekday Preschool', 'Whitlow Elementary']


def _fbcwp_span():
    return _ev('Fall Break - no school', '2026-09-28', kid='Carter',
               desc='Published school calendar', end='2026-10-02',
               location='First Baptist Cumming Weekday Preschool',
               school_calendar_key='fbcwp')


def _whitlow_span():
    return _ev('Fall break - no school', '2026-09-28', kid='Quinn',
               desc='Published school calendar', end='2026-10-02',
               location='Whitlow Elementary (Forsyth County Schools)',
               school_calendar_key='whitlow')


class TestADayOfAPublishedBreak:
    def test_hamilton_both_schools(self):
        rows = [_fbcwp_span(),
                _ev('FBCWP: Fall Break - no school', '2026-09-30',
                    desc='No school through October 2.',
                    location='First Baptist Cumming Weekday Preschool'),
                _whitlow_span(),
                _ev('Whitlow Elementary: Fall break - no school', '2026-09-30', kid='Quinn',
                    location='Whitlow Elementary')]
        kept, dropped = rh.drop_days_inside_published_span(rows, HAMILTON_KIDS, HAMILTON_ORGS)
        assert [r.get('end_date') for r in kept] == ['2026-10-02', '2026-10-02']
        assert len(dropped) == 2

    def test_ayres_two_days_and_the_span(self):
        span = _ev('Parent conferences - no school', '2026-10-22', kid='Rosemary,William',
                   end='2026-10-23', location='The Shelton School (Dallas)',
                   school_calendar_key='shelton')
        day1 = _ev('Shelton: Parent conferences - no school', '2026-10-22', kid='Rosemary,William')
        day2 = dict(day1, date='2026-10-23')
        kept, _ = rh.drop_days_inside_published_span([day1, span, day2],
                                                     ['Rosemary', 'William'],
                                                     ['The June Shelton School'])
        assert kept == [span]

    def test_arsenault_school_and_district_calendar(self):
        span = _ev('MEA break (no school)', '2026-10-15', kid='August', end='2026-10-16',
                   location='Minneapolis Public Schools', school_calendar_key='mps')
        day1 = _ev('Keewaydin: MEA break - no school', '2026-10-15', kid='August',
                   location='Keewaydin Elementary')
        day2 = dict(day1, date='2026-10-16')
        kept, _ = rh.drop_days_inside_published_span([day1, span, day2], ['August'],
                                                     ['Keewaydin Elementary'])
        assert kept == [span]

    def test_another_schools_break_stays(self):
        other = _ev('Riverdale: Fall Break - no school', '2026-09-30',
                    location='Riverdale Country School')
        kept, _ = rh.drop_days_inside_published_span([_fbcwp_span(), other],
                                                     HAMILTON_KIDS, HAMILTON_ORGS)
        assert len(kept) == 2

    def test_a_different_thing_during_the_break_stays(self):
        camp = _ev('FBCWP: Fall Break camp', '2026-09-30',
                   location='First Baptist Cumming Weekday Preschool')
        kept, _ = rh.drop_days_inside_published_span([_fbcwp_span(), camp],
                                                     HAMILTON_KIDS, HAMILTON_ORGS)
        assert len(kept) == 2

    def test_a_day_outside_the_break_stays(self):
        after = _ev('FBCWP: Fall Break - no school', '2026-10-05',
                    location='First Baptist Cumming Weekday Preschool')
        kept, _ = rh.drop_days_inside_published_span([_fbcwp_span(), after],
                                                     HAMILTON_KIDS, HAMILTON_ORGS)
        assert len(kept) == 2

    def test_a_row_with_its_own_clock_stays(self):
        noon = _ev('FBCWP: Fall Break - no school', '2026-09-30', '12:00 PM',
                   location='First Baptist Cumming Weekday Preschool')
        kept, _ = rh.drop_days_inside_published_span([_fbcwp_span(), noon],
                                                     HAMILTON_KIDS, HAMILTON_ORGS)
        assert len(kept) == 2

    def test_real_things_during_a_break_stay(self):
        # Opus review: each of these was dropped by the first cut.
        winter = _ev('Winter Break', '2026-12-21', kid='Jack', end='2027-01-01',
                     school_calendar_key='x')
        conf = _ev('Parent-Teacher Conferences', '2026-10-22', end='2026-10-23',
                   school_calendar_key='x')
        fair = _ev('Book Fair', '2026-10-05', end='2026-10-09', school_calendar_key='x')
        for span, day in [(winter, _ev('Winter Break Camp', '2026-12-22', '9:00 AM', 'Jack')),
                          (winter, _ev('Winter Break basketball camp', '2026-12-22')),
                          (conf, _ev('Parent-teacher conferences', '2026-10-22', '3:30 PM', 'Jack')),
                          (fair, _ev('Book Fair: family night', '2026-10-06', '6:00 PM')),
                          (fair, _ev('Book Fair volunteer shift', '2026-10-06'))]:
            kept, _ = rh.drop_days_inside_published_span([span, day], ['Jack'])
            assert len(kept) == 2, day['title']

    def test_a_religious_school_break_does_not_swallow_the_day_school(self):
        temple = _ev('Sukkot - no school', '2026-10-05', kid='Jack', end='2026-10-06',
                     location='Temple Beth El', school_calendar_key='tbe')
        day = _ev('Riverside: Sukkot - no school', '2026-10-05', kid='Jack',
                  location='Riverside Elementary')
        kept, _ = rh.drop_days_inside_published_span([temple, day], ['Jack'])
        assert len(kept) == 2

    def test_two_different_districts_stay(self):
        span = _ev('Fall Break', '2026-10-05', kid='Jack', end='2026-10-06',
                   location='Minneapolis Public Schools', school_calendar_key='mps')
        day = _ev('Fall Break', '2026-10-05', kid='Jack',
                  location='Southwest High (Bloomington Public Schools)')
        kept, _ = rh.drop_days_inside_published_span([span, day], ['Jack'])
        assert len(kept) == 2

    def test_place_names_match_on_whole_words(self):
        span = _ev('Fall Break - no school', '2026-10-05', end='2026-10-06',
                   location='PS 123', school_calendar_key='ps123')
        day = _ev('Fall Break - no school', '2026-10-05', location='PS 12')
        kept, _ = rh.drop_days_inside_published_span([span, day], [])
        assert len(kept) == 2

    def test_a_writers_span_absorbs_a_day_only_when_both_are_days_off(self):
        # Widened 2026-10-04 (Alix, 14-family audit): a multi-day row from an
        # email is a span too. It absorbs a day of the same school only when
        # both say school is closed (or share the same clock). Before, a span
        # not from the calendar never did, and Walnut Acres' day row printed
        # beside its own "Fall Break - No School Oct 5-12".
        writer_span = _fbcwp_span()
        writer_span.pop('school_calendar_key')
        day = _ev('FBCWP: Fall Break - no school', '2026-09-30',
                  location='First Baptist Cumming Weekday Preschool')
        kept, dropped = rh.drop_days_inside_published_span(
            [writer_span, day], HAMILTON_KIDS, HAMILTON_ORGS)
        assert kept == [writer_span] and dropped == [(day, writer_span)]

    def test_a_writers_span_that_is_not_a_day_off_absorbs_nothing(self):
        camp = _ev('Fall Break Camp', '2026-09-28', kid='Carter',
                   end='2026-10-02',
                   location='First Baptist Cumming Weekday Preschool')
        day = _ev('FBCWP: Fall Break Camp', '2026-09-30',
                  location='First Baptist Cumming Weekday Preschool')
        kept, _ = rh.drop_days_inside_published_span(
            [camp, day], HAMILTON_KIDS, HAMILTON_ORGS)
        assert len(kept) == 2


class TestATimeTheLetterItselfSaysChanged:
    ZARETSKY_KIDS = ['Noa', 'Blake']

    def _rows(self):
        return [_ev("ColorPop Workshop: Noa's weekday party", '2026-10-16', '10:30 AM', 'Noa',
                    'Deposit received. Blake confirmed a 3:30 start rather than 10:30.'),
                _ev("ColorPop Workshop: Noa's party", '2026-10-16', '3:30 PM', 'Noa',
                    'Private 1.5-hour weekday party for about 15 children.')]

    def test_the_old_time_leaves(self):
        kept, dropped = rh.drop_superseded_times(self._rows(), self.ZARETSKY_KIDS)
        assert [r['time'] for r in kept] == ['3:30 PM']
        assert dropped[0][0]['time'] == '10:30 AM'

    def test_no_mention_of_the_other_time_keeps_both(self):
        rows = self._rows()
        rows[0]['description'] = 'Deposit received.'
        kept, _ = rh.drop_superseded_times(rows, self.ZARETSKY_KIDS)
        assert len(kept) == 2

    def test_two_sessions_that_mention_each_other_keep_both(self):
        rows = self._rows()
        rows[0]['description'] = 'Sessions at 10:30 and 3:30.'
        rows[1]['description'] = 'Sessions at 10:30 and 3:30.'
        kept, _ = rh.drop_superseded_times(rows, self.ZARETSKY_KIDS)
        assert len(kept) == 2

    def test_confirmed_alone_is_not_a_change(self):
        # Opus review: real second events whose detail says "confirmed".
        for stale_time, detail, other_time in [
                ('9:00 AM', 'Confirmed. Warmups at 8:30, second game at 11:00.', '11:00 AM'),
                ('3:00 PM', "Confirmed. Lucie's conference is right after at 3:30.", '3:30 PM')]:
            rows = [_ev('Soccer game', '2026-10-03', stale_time, desc=detail),
                    _ev('Soccer game', '2026-10-03', other_time)]
            kept, _ = rh.drop_superseded_times(rows, ['Lucie'])
            assert len(kept) == 2, detail

    def test_a_row_stating_its_own_length_keeps_both(self):
        # Third review: "from 9:00 to 10:00" is a duration, not a change.
        for t1, detail, t2 in [('9:00 AM', 'Class runs from 9:00 to 10:00; second group follows.', '10:00 AM'),
                               ('3:00 PM', 'Runs from 3:00 to 4:30.', '4:30 PM')]:
            rows = [_ev('Swim lesson', '2026-10-01', t1, desc=detail),
                    _ev('Swim lesson', '2026-10-01', t2)]
            kept, _ = rh.drop_superseded_times(rows, [])
            assert len(kept) == 2, detail

    def test_a_rain_plan_is_not_a_change(self):
        rows = [_ev('Soccer game', '2026-10-03', '9:00 AM', desc='In case of rain, 11:00 instead of 9:00.'),
                _ev('Soccer game', '2026-10-03', '11:00 AM', desc='Rain time.')]
        kept, _ = rh.drop_superseded_times(rows, [])
        assert len(kept) == 2

    def test_a_change_about_the_other_kid_keeps_both(self):
        rows = [_ev('Swim lesson', '2026-10-01', '9:00 AM',
                    desc="Jack's 9:00 lesson stays; Lucie's moved to 10:00."),
                _ev('Swim lesson', '2026-10-01', '10:00 AM')]
        kept, _ = rh.drop_superseded_times(rows, ['Jack', 'Lucie'])
        assert len(kept) == 2

    def test_the_detail_must_name_its_own_time_too(self):
        rows = [_ev('Tennis clinic', '2026-10-01', '4:00 PM',
                    desc='Clinic moved to 5:00 on Thursdays only.'),
                _ev('Tennis clinic', '2026-10-01', '5:00 PM')]
        kept, _ = rh.drop_superseded_times(rows, [])
        assert len(kept) == 2

    def test_a_different_event_at_the_named_time_stays(self):
        rows = self._rows()
        rows[1]['title'] = 'Soccer practice'
        kept, _ = rh.drop_superseded_times(rows, self.ZARETSKY_KIDS)
        assert len(kept) == 2


class _Roster:
    def __init__(self, kids):
        self.kids = kids

    def get_user_children(self, _uid):
        return self.kids


def _sections(parsed, kids, now):
    from digest_sender import DigestSender
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender.db = _Roster(kids)
    sender._v2_local_now_cache = now
    out = []
    for title, rows in sender._one_brain_chronological_sections(parsed):
        for _kind, item in rows:
            out.append((title, item.get('title') or item.get('task')))
    return out


class TestTheLetterPrintsTheBreakOnceUnderToday:
    def test_hamilton_letter(self):
        kids = [{'name': 'Carter', 'school': 'First Baptist Cumming Weekday Preschool'},
                {'name': 'Quinn', 'school': 'Whitlow Elementary'}]
        parsed = {'events': [copy.deepcopy(_fbcwp_span()),
                             _ev('FBCWP: Fall Break - no school', '2026-09-30',
                                 desc='No school through October 2.',
                                 location='First Baptist Cumming Weekday Preschool')],
                  'action_items': []}
        out = _sections(parsed, kids, datetime(2026, 9, 30, 7, 0))
        # Once, never under Earlier. A break already under way stays under
        # Today; it led the letter on its first day (schedule_change_lead).
        assert out == [('Today', 'Fall Break - no school')]


class TestADayThatSaysMoreThanTheBreakStays:
    """Replay of 102 delivered letters (Sept 28-30) through the live fold:
    these rows were the ones it hid that a parent would miss."""

    def test_a_second_school_named_only_in_the_detail(self):
        # Meg Roth: the span covers Grassland Middle; Walnut Grove is only here.
        span = _ev('Fall Break - no school', '2026-10-12', kid='Hadley', end='2026-10-16',
                   location='Grassland Middle School', school_calendar_key='g')
        day = _ev('Fall Break - no school', '2026-10-12',
                  desc='No school Oct 12–16 at Walnut Grove Elementary and Grassland Middle.')
        kept, _ = rh.drop_days_inside_published_span([span, day],
                                                     ['Hadley', 'Brant', 'Gretchen', 'Silas'])
        assert len(kept) == 2

    def test_conference_hours_stay(self):
        # Nora Murphy
        span = _ev('Conferences, no school E-5', '2026-10-13', kid='Malachi,Mecca',
                   end='2026-10-14', location='Eisenhower', school_calendar_key='e')
        for day, desc in [('2026-10-13', 'No school E-5; conferences Tue 11:30am-7:30pm. '
                                         'Kid Zone is not on the closed list, so likely open.'),
                          ('2026-10-14', 'No school E-5; conferences Wed 8:00am–4:00pm.')]:
            row = _ev('Eisenhower: no school — conferences', day, kid='Malachi,Mecca',
                      desc=desc, location='Eisenhower')
            kept, _ = rh.drop_days_inside_published_span([span, row], ['Malachi', 'Mecca'])
            assert len(kept) == 2, desc

    def test_a_center_that_stays_open(self):
        # patryfa
        span = _ev('Fall Break - No School', '2026-10-05', kid='Ellie', end='2026-10-12',
                   location='Walnut Acres Elementary', school_calendar_key='wa')
        row = _ev('Walnut Acres: Fall Break - No School', '2026-10-05', kid='Ellie',
                  location='Walnut Acres Elementary',
                  desc="Elementary is out through October 12; children's center stays open "
                       'October 5–9 and is closed October 12.')
        kept, _ = rh.drop_days_inside_published_span([span, row], ['Ellie'])
        assert len(kept) == 2

    def test_a_plain_restatement_still_folds(self):
        span = _fbcwp_span()
        for desc in ('No school through October 2.', 'Students off through the break.', ''):
            row = _ev('FBCWP: Fall Break - no school', '2026-09-30', desc=desc,
                      location='First Baptist Cumming Weekday Preschool')
            kept, _ = rh.drop_days_inside_published_span([span, row], HAMILTON_KIDS,
                                                         HAMILTON_ORGS)
            assert len(kept) == 1, desc
