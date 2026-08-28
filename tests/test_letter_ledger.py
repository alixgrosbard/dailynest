"""Letter ledger row identity — the matcher the whole ledger rests on.

Every case here is from real delivered mail on 2026-08-26 / 2026-08-27.
The asymmetry is the point: a MISSED match shows a duplicate (a human
glance fixes it), a WRONG match deletes a real row (nothing fixes it).
So the cross-kid and multi-day cases are blocking defects, not tuning.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import letter_ledger as ll  # noqa: E402


def _r(title, child='', date=None, source=''):
    return {'title': title, 'child': child, 'date': date, 'gmail_id': source}


class TestNeverCrossesChildren(unittest.TestCase):
    """The Betty guard. A title-only comparison called her three
    children's Breck health forms 'one duplicate' -- they are three
    separate forms for Anne, John and Mary."""

    def test_betty_three_health_forms_stay_three(self):
        t = 'Submit overdue health enrollment to Breck School'
        for a, b in (('Anne', 'John'), ('John', 'Mary'), ('Anne', 'Mary')):
            self.assertEqual(ll.same_row(_r(t, a), _r(t, b)), 0,
                             f'{a} vs {b} must never merge')

    def test_allison_carter_and_quinn_awana_forms_stay_two(self):
        t = 'Complete Awana 2026-2027 Attendee Info Form online'
        self.assertEqual(ll.same_row(_r(t, 'Carter'), _r(t, 'Quinn')), 0)

    def test_andrea_keza_and_zoe_setup_steps_stay_two(self):
        self.assertEqual(
            ll.same_row(_r('Setup steps', 'Keza'), _r('Setup steps', 'Zoe')), 0)

    def test_unknown_kid_may_match_named_kid(self):
        # A row can gain or lose attribution between mornings; that is
        # not a contradiction.
        self.assertTrue(
            ll.same_row(_r('Chess lessons begin', ''),
                        _r('Chess lessons begin', 'Jack')))


class TestNeverMergesDistinctDays(unittest.TestCase):
    """Alix's Pre-K Whole Group ramp: identical title, same kid, four
    real school days (Sep 14/16/17/18)."""

    TITLE = 'Ethical Culture Fieldston School: Pre-K Transition, Whole Group'
    DAYS = ('2026-09-14', '2026-09-16', '2026-09-17', '2026-09-18')

    def test_four_days_never_merge(self):
        for i, d1 in enumerate(self.DAYS):
            for d2 in self.DAYS[i + 1:]:
                self.assertEqual(
                    ll.same_row(_r(self.TITLE, 'Lucie', d1),
                                _r(self.TITLE, 'Lucie', d2)), 0,
                    f'{d1} vs {d2} are different school days')

    def test_same_day_does_match(self):
        self.assertTrue(ll.same_row(
            _r(self.TITLE, 'Lucie', '2026-09-16'),
            _r(self.TITLE, 'Lucie', '2026-09-16')))

    def test_undated_may_gain_a_date(self):
        # Repair working: a row that had no date acquires one.
        self.assertTrue(ll.same_row(
            _r('Rally & Pep: Tumbling first class', 'Austyn', None),
            _r('Rally & Pep: Tumbling first class', 'Austyn', '2026-09-14')))


class TestTaskIsNotItsSubject(unittest.TestCase):
    """A to-do ABOUT a thing is not the thing. Both of these were
    mis-paired on the real corpus before the guard existed; folding them
    would delete the reminder while leaving the event, or vice versa."""

    def test_preregister_vs_the_appointment(self):
        self.assertEqual(ll.same_row(
            _r('Pre-register online for the East River Medical Imaging '
               'appointment', 'Family'),
            _r('East River Medical Imaging Appointment', 'Jay')), 0)

    def test_confirm_lunch_vs_the_orientation(self):
        self.assertEqual(ll.same_row(
            _r('Confirm lunch plan for 9th Grade Orientation', 'Jay'),
            _r('9th Grade Orientation', 'Jay')), 0)

    def test_two_imperatives_still_match(self):
        # Both sides are to-dos: same row, one reworded.
        self.assertTrue(ll.same_row(
            _r("Register for tonight's Youth T&F session with Coach Steiner"),
            _r("Register for tonight's Youth T&F session")))


class TestCatchesRealRewordings(unittest.TestCase):
    """The misses that made the amnesia number look worse than it is."""

    def test_hoops_101_prefix_grew(self):
        self.assertTrue(ll.same_row(
            _r('Hoops 101: Week 9 Ends', 'Graham'),
            _r('Hoops 101 Summer Camp: Week 9 Ends', 'Graham')))

    def test_danceworks_title_shortened(self):
        self.assertTrue(ll.same_row(
            _r('Danceworks NY: Studio Opens / Fall Classes Begin', 'Austyn'),
            _r('Danceworks NY: Fall Classes Begin', 'Austyn')))

    def test_a_clock_time_appearing_is_the_same_row(self):
        self.assertTrue(ll.same_row(
            _r('MS Agenda Sales', 'Jay'),
            _r('MS Agenda Sales · 10:45 am', 'Jay')))


class TestDifferentNumbersAreDifferentThings(unittest.TestCase):
    def test_week_9_is_not_week_11(self):
        self.assertEqual(ll.same_row(
            _r('Summer camp: Week 9 ends', 'Ben'),
            _r('Summer camp: Week 11 ends', 'Ben')), 0)

    def test_session_5_is_not_session_13(self):
        self.assertEqual(ll.same_row(
            _r('Session 5 / Multi Sports Camp', 'Luca'),
            _r('Session 13 / Basketball Camp', 'Luca')), 0)


class TestSameSourceEmailIsStrongest(unittest.TestCase):
    def test_same_source_and_kid_matches_despite_reword(self):
        tier = ll.same_row(
            _r('First day of school', 'Meyer', source='abc123'),
            _r('South Salem Elementary: First Day of School', 'Meyer',
               source='abc123'))
        self.assertEqual(tier, 1)

    def test_same_source_different_kids_still_refuses(self):
        self.assertEqual(ll.same_row(
            _r('Health form', 'Anne', source='abc123'),
            _r('Health form', 'John', source='abc123')), 0)


class TestMatchLetters(unittest.TestCase):
    def test_vanished_carried_appeared(self):
        y = [_r('Munsey Park Elementary: First Day of School', 'Casey'),
             _r('Hoops 101: Week 9 Ends', 'Graham'),
             _r('Field Hockey PlayDay at Adelphi', 'Della')]
        t = [_r('Hoops 101 Summer Camp: Week 9 Ends', 'Graham'),
             _r('Check Team 91 Girls Lacrosse email', 'Della')]
        r = ll.match_letters(y, t)
        self.assertEqual(len(r['matched']), 1)
        self.assertEqual(sorted(r['vanished']), [0, 2])
        self.assertEqual(r['appeared'], [1])

    def test_a_row_is_used_at_most_once(self):
        y = [_r('Chess lessons begin', 'Jack')]
        t = [_r('Chess lessons begin', 'Jack'),
             _r('Chess lessons begin', 'Jack')]
        r = ll.match_letters(y, t)
        self.assertEqual(len(r['matched']), 1)
        self.assertEqual(len(r['appeared']), 1)

    def test_empty_inputs_are_safe(self):
        r = ll.match_letters([], [])
        self.assertEqual(r['matched'], [])
        self.assertEqual(r['vanished'], [])
        self.assertEqual(r['appeared'], [])


class TestSameSourceIsNotALicence(unittest.TestCase):
    """Tier 1 used to return before the date and task guards ran, so a
    shared source email folded rows the module exists to keep apart.
    One school mail really does announce four separate Pre-K days, and
    one invitation mail really does produce an event and its RSVP."""

    def test_one_email_announcing_four_days_still_yields_four_rows(self):
        t = 'Ethical Culture Fieldston School: Pre-K Transition, Whole Group'
        days = ('2026-09-14', '2026-09-16', '2026-09-17', '2026-09-18')
        for i, d1 in enumerate(days):
            for d2 in days[i + 1:]:
                self.assertEqual(
                    ll.same_row(_r(t, 'Lucie', d1, source='mail-1'),
                                _r(t, 'Lucie', d2, source='mail-1')), 0,
                    f'{d1} vs {d2} came from one mail but are two days')

    def test_one_email_yielding_an_event_and_its_rsvp_keeps_both(self):
        self.assertEqual(ll.same_row(
            _r('Welcome Picnic', 'Lucie', '2026-09-08', source='mail-2'),
            _r('RSVP for the Welcome Picnic', 'Lucie', '2026-09-08',
               source='mail-2')), 0)

    def test_same_source_still_matches_a_genuine_reword(self):
        self.assertEqual(ll.same_row(
            _r('First day of school', 'Meyer', '2026-09-03', source='m3'),
            _r('South Salem Elementary: First Day of School', 'Meyer',
               '2026-09-03', source='m3')), 1)

    def test_match_letters_does_not_fold_four_days_from_one_mail(self):
        t = 'Pre-K Transition, Whole Group'
        y = [_r(t, 'Lucie', d, source='mail-1')
             for d in ('2026-09-14', '2026-09-16', '2026-09-17')]
        r = ll.match_letters(y, list(y))
        self.assertEqual(len(r['matched']), 3)
        self.assertEqual(r['vanished'], [])
        self.assertEqual(r['appeared'], [])


if __name__ == '__main__':
    unittest.main()
