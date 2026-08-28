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

    def test_strongest_source_wins_over_a_weaker_title_twin(self):
        # Two yesterday rows could claim today's "Soccer practice Saturday".
        # One only shares the title; the other shares the source email.
        # Greedy pairing must take the source (tier 1), not the title.
        y = [
            _r('Soccer practice', 'Jack'),
            _r('Soccer practice', 'Jack', source='mail-1'),
        ]
        t = [_r('Soccer practice Saturday', 'Jack', source='mail-1')]
        r = ll.match_letters(y, t)
        self.assertEqual(r['matched'], [(1, 0, 1)])
        self.assertEqual(r['vanished'], [0])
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


class TestStableRowIds(unittest.TestCase):
    """A row keeps one name across weeks, so hides stick and history is
    one row's history instead of a fresh stranger every morning."""

    def test_a_new_row_gets_an_id(self):
        led, ids = ll.carry_ids({}, [_r('Chess lessons begin', 'Jack')],
                                '2026-08-26')
        self.assertEqual(len(ids), 1)
        self.assertIn(ids[0], led)

    def test_a_reworded_row_keeps_its_id(self):
        led, ids = ll.carry_ids({}, [_r('Hoops 101: Week 9 Ends', 'Graham')],
                                '2026-08-26')
        led2, ids2 = ll.carry_ids(
            led, [_r('Hoops 101 Summer Camp: Week 9 Ends', 'Graham')],
            '2026-08-27')
        self.assertEqual(ids2, ids)

    def test_an_id_survives_a_long_chain_of_mornings(self):
        led, ids = ll.carry_ids({}, [_r('First day of school', 'Casey')],
                                '2026-08-26')
        for day in ('2026-08-27', '2026-08-28', '2026-08-29', '2026-08-30'):
            led, again = ll.carry_ids(
                led, [_r('First day of school', 'Casey')], day)
            self.assertEqual(again, ids)
        self.assertEqual(led[ids[0]]['first_seen'], '2026-08-26')
        self.assertEqual(led[ids[0]]['last_seen'], '2026-08-30')

    def test_a_row_that_merely_vanished_reclaims_its_own_id(self):
        # The 27% bug: absent one morning is not the same as settled.
        led, ids = ll.carry_ids({}, [_r('Soccer registration', 'Ben')],
                                '2026-08-26')
        led, gone = ll.carry_ids(led, [], '2026-08-27')
        self.assertEqual(gone, [])
        led, back = ll.carry_ids(
            led, [_r('Soccer registration', 'Ben')], '2026-08-28')
        self.assertEqual(back, ids)

    def test_two_different_kids_never_share_an_id(self):
        t = 'Submit overdue health enrollment to Breck School'
        led, ids = ll.carry_ids(
            {}, [_r(t, 'Anne'), _r(t, 'John'), _r(t, 'Mary')], '2026-08-26')
        self.assertEqual(len(set(ids)), 3)

    def test_an_id_is_never_reused_after_its_row_is_gone(self):
        led, first = ll.carry_ids({}, [_r('Old thing', 'Jack')], '2026-08-26')
        led = ll.settle(led, first[0], 'done', day='2026-08-26')
        led, second = ll.carry_ids(
            led, [_r('A completely different thing', 'Jack')], '2026-08-27')
        self.assertNotEqual(second[0], first[0])

    def test_ids_do_not_depend_on_row_order(self):
        rows = [_r('Chess', 'Jack'), _r('Swim', 'Lucie')]
        led, _ = ll.carry_ids({}, rows, '2026-08-26')
        _, a = ll.carry_ids(led, rows, '2026-08-27')
        _, b = ll.carry_ids(led, list(reversed(rows)), '2026-08-27')
        self.assertEqual(a, list(reversed(b)))

    def test_next_id_never_fills_a_gap(self):
        # Recycled ids graft one row's history onto another.
        self.assertEqual(ll.next_id({}), 'r1')
        self.assertEqual(ll.next_id({
            'r1': {'id': 'r1'},
            'r3': {'id': 'r3'},
        }), 'r4')


class TestHerTapOutranksOurGuess(unittest.TestCase):
    """Founder, 2026-08-27: "What if we lock in a row where there's a
    mistake?" Randomness is accidentally a safety net today; a ledger has
    to replace that deliberately."""

    def _dismissed_yesterday(self, title='Nordstrom Nordy Club offer',
                             kid='Lucie', day='2026-08-26'):
        led, ids = ll.carry_ids({}, [_r(title, kid)], day)
        return ll.settle(led, ids[0], 'dismissed', day=day), ids[0]

    def test_a_dismissed_row_does_not_come_back(self):
        led, _ = self._dismissed_yesterday()
        led2, ids = ll.carry_ids(
            led, [_r('Nordstrom Nordy Club offer', 'Lucie')], '2026-08-27')
        self.assertEqual(ids, [None])

    def test_a_dismissed_row_does_not_return_wearing_a_new_id(self):
        led, old = self._dismissed_yesterday()
        led2, ids = ll.carry_ids(
            led, [_r('Nordstrom Nordy Club offer', 'Lucie')], '2026-08-27')
        # It is suppressed, AND no second entry was minted for it. The
        # first version of this compared None against a list of string
        # keys, so it could never fail.
        self.assertEqual(ids, [None])
        self.assertEqual(set(led2), set(led))
        self.assertEqual(led2[old]['status'], 'dismissed')

    def test_a_completed_row_is_settled_too(self):
        led, ids = ll.carry_ids({}, [_r('Submit the form', 'Jack')],
                                '2026-08-26')
        led = ll.settle(led, ids[0], 'done', day='2026-08-26')
        _, again = ll.carry_ids(
            led, [_r('Submit the form', 'Jack')], '2026-08-27')
        self.assertEqual(again, [None])

    def test_next_season_is_a_new_row_not_last_year_s_tap(self):
        # A tombstone must not silence the same task a year later.
        led, ids = ll.carry_ids({}, [_r('Submit the health form', 'Anne')],
                                '2025-08-26')
        led = ll.settle(led, ids[0], 'dismissed', day='2025-08-26')
        _, again = ll.carry_ids(
            led, [_r('Submit the health form', 'Anne')], '2026-08-26')
        self.assertNotIn(None, again)
        self.assertNotEqual(again, ids)

    def test_a_dismissal_does_not_silence_a_different_kid(self):
        t = 'Submit overdue health enrollment to Breck School'
        led, ids = ll.carry_ids({}, [_r(t, 'Anne')], '2026-08-26')
        led = ll.settle(led, ids[0], 'dismissed', day='2026-08-26')
        _, again = ll.carry_ids(led, [_r(t, 'John')], '2026-08-27')
        self.assertNotIn(None, again)

    def test_open_rows_excludes_settled_ones(self):
        led, ids = ll.carry_ids(
            {}, [_r('Keep me', 'Jack'), _r('Settle me', 'Jack')],
            '2026-08-26')
        led = ll.settle(led, ids[1], 'dismissed', day='2026-08-26')
        titles = [e['title'] for e in ll.open_rows(led)]
        self.assertEqual(titles, ['Keep me'])

    def test_tombstone_is_live_on_day_120_not_121(self):
        entry = {'status': 'dismissed', 'last_seen': '2026-04-30'}
        self.assertTrue(ll.tombstone_is_live(entry, '2026-08-28'))
        self.assertFalse(ll.tombstone_is_live(entry, '2026-08-29'))

    def test_unreadable_last_seen_still_respects_the_tap(self):
        self.assertTrue(ll.tombstone_is_live(
            {'status': 'dismissed', 'last_seen': 'sometime'}, '2026-08-28'))
        self.assertTrue(ll.tombstone_is_live(
            {'status': 'dismissed', 'last_seen': None}, '2026-08-28'))
        self.assertFalse(ll.tombstone_is_live(
            {'status': 'open', 'last_seen': '2026-04-30'}, '2026-08-28'))

    def test_an_expired_dismiss_mints_a_fresh_visible_id(self):
        led, old = ll.carry_ids(
            {}, [_r('Health form', 'Anne')], '2025-04-01')
        led = ll.settle(led, old[0], 'dismissed', day='2025-04-01')
        led2, new = ll.carry_ids(
            led, [_r('Health form', 'Anne')], '2026-08-28')
        self.assertNotIn(None, new)
        self.assertNotEqual(new[0], old[0])
        self.assertEqual(ll.open_rows(led2)[-1]['title'], 'Health form')


class TestATombstoneNeverDeletesADifferentRow(unittest.TestCase):
    """Suppression must be STRICTER than matching.

    The matcher is deliberately loose in two directions -- an unknown kid
    is compatible with any name, an undated row may match a dated one --
    because a missed match only shows a duplicate. Reused as a suppression
    rule that looseness deletes real rows with no way back. Every case
    here was reproduced against the module before the guard existed.
    """

    def _dismissed(self, title, kid='', date=None, source='', day='2026-08-26'):
        led, ids = ll.carry_ids(
            {}, [_r(title, kid, date, source=source)], day)
        return ll.settle(led, ids[0], 'dismissed', day=day), ids[0]

    def test_a_family_dismissal_does_not_delete_a_named_kid_s_form(self):
        # One dismissed Family row was deleting Anne's real Breck form,
        # chosen only because she came first in row order.
        t = 'Submit overdue health enrollment to Breck School'
        led, _ = self._dismissed(t, 'Family')
        _, ids = ll.carry_ids(
            led, [_r(t, 'Anne'), _r(t, 'John'), _r(t, 'Mary')], '2026-08-27')
        self.assertNotIn(None, ids)
        self.assertEqual(len(set(ids)), 3)

    def test_an_unknown_pill_dismissal_does_not_delete_a_named_row(self):
        led, _ = self._dismissed('Picture day', '')
        _, ids = ll.carry_ids(led, [_r('Picture day', 'Jack')], '2026-08-27')
        self.assertNotIn(None, ids)

    def test_an_undated_dismissal_does_not_delete_a_dated_row(self):
        led, _ = self._dismissed('Picture day', 'Jack')
        _, ids = ll.carry_ids(
            led, [_r('Picture day', 'Jack', '2026-11-04')], '2026-08-27')
        self.assertNotIn(None, ids)

    def test_a_dated_dismissal_does_not_delete_a_different_date(self):
        led, _ = self._dismissed('Bake sale', 'Jack', '2026-09-01')
        _, ids = ll.carry_ids(
            led, [_r('Bake sale', 'Jack', '2026-09-08')], '2026-08-27')
        self.assertNotIn(None, ids)

    def test_a_shared_source_email_alone_never_suppresses(self):
        # Marking "Register Jack for camp" done was silencing "Pay the
        # camp deposit" from the same message.
        led, _ = self._dismissed('Register Jack for camp', 'Jack',
                                 source='m1')
        _, ids = ll.carry_ids(
            led, [_r('Pay the camp deposit', 'Jack', source='m1')],
            '2026-08-27')
        self.assertNotIn(None, ids)

    def test_a_longer_title_containing_the_dismissed_one_is_not_suppressed(self):
        led, _ = self._dismissed('Soccer practice', 'Ben')
        _, ids = ll.carry_ids(
            led, [_r('Soccer practice cancelled — pick up at 4', 'Ben')],
            '2026-08-27')
        self.assertNotIn(None, ids)

    def test_the_genuine_repeat_is_still_suppressed(self):
        led, _ = self._dismissed('Nordstrom Nordy Club offer', 'Lucie')
        _, ids = ll.carry_ids(
            led, [_r('Nordstrom Nordy Club offer', 'Lucie')], '2026-08-27')
        self.assertEqual(ids, [None])

    def test_two_generic_rows_still_suppress_each_other(self):
        led, _ = self._dismissed('Weekly newsletter', 'Family')
        _, ids = ll.carry_ids(
            led, [_r('Weekly newsletter', 'Family')], '2026-08-27')
        self.assertEqual(ids, [None])

    def test_settled_blocks_is_the_predicate_and_is_exact(self):
        e = {'title': 'Bake sale', 'child': 'Jack', 'date': '2026-09-01'}
        self.assertTrue(ll.settled_blocks(e, _r('Bake sale', 'Jack',
                                                '2026-09-01')))
        self.assertFalse(ll.settled_blocks(e, _r('Bake sale', 'Lucie',
                                                 '2026-09-01')))
        self.assertFalse(ll.settled_blocks(e, _r('Bake sale', 'Jack', None)))
        self.assertFalse(ll.settled_blocks(e, _r('Bake sale!', 'Jack',
                                                 '2026-09-02')))


if __name__ == '__main__':
    unittest.main()
