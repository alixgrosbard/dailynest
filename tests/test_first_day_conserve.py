"""First/last day of school gets the same conserve horizon as Lucie's
Pre-K phase-in schedule and Jordan's enrolled after-school programs.

Anchors are the two measured losses (founder, 2026-08-27, six families,
delivered Aug 26 -> Aug 27, nothing tapped): Jenna's "Munsey Park
Elementary: First Day of School" and Betty's "Breck School: First Day of
School" -- both events, both present one morning, absent the next.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import oneshot_digest as od  # noqa: E402


class TestFirstLastDayRegex(unittest.TestCase):
    def test_matches_the_two_real_losses(self):
        self.assertTrue(od._is_first_last_day_of_school(
            'Munsey Park Elementary: First Day of School'))
        self.assertTrue(od._is_first_last_day_of_school(
            'Breck School: First Day of School 2026-27'))

    def test_matches_common_phrasings(self):
        for t in (
            'Ethical Culture Fieldston School: First day of school',
            'Last day of school',
            'PS 9: First day of kindergarten',
            'First day of classes',
            'Last day of kindergarten',
            'Last day of Pre-K',
            'First day of 5th grade',
            'Last day of 5th grade',
            'First day of 10th grade',
            'First day of 11th grade',
            'First day of 12th grade',
            "Eisenhower: Mecca's first day of first grade",
            'First day of second grade',
            'Last day of twelfth grade',
        ):
            self.assertTrue(od._is_first_last_day_of_school(t), t)

    def test_never_matches_camp(self):
        # Camp's own first/last-day class belongs to camp_week_authority.py
        # (session numbering, per-kid session drift) and must not be
        # re-litigated here.
        for t in (
            'First Day of Camp Ramapo',
            'Camp Laurel: intro call',
            'Ramapo Country Day Camp: last day',
            'Summer camp: Week 11 ends',
            'First day of Camp Illahee',
            # Exact camp_week_authority.py anchor shape.
            'First Day of Hampton Country Day Camp',
            'Last day of session',
            'Session 13 ends',
            'First day of camp',
        ):
            self.assertFalse(od._is_first_last_day_of_school(t), t)

    def test_never_matches_unrelated_first_day_phrasing(self):
        for t in (
            "Mattheo's 8th birthday party",
            'Session 13 / Basketball Camp',
            'First day of the tournament',
            'Register for the first available slot',
        ):
            self.assertFalse(od._is_first_last_day_of_school(t), t)


class TestFirstDayConserveFlag(unittest.TestCase):
    def setUp(self):
        os.environ.pop('FIRST_DAY_CONSERVE', None)

    def tearDown(self):
        os.environ.pop('FIRST_DAY_CONSERVE', None)

    def test_default_off(self):
        self.assertFalse(od.first_day_conserve_enabled())

    def test_on_variants(self):
        for v in ('1', 'true', 'yes', 'on', 'ON', 'True'):
            os.environ['FIRST_DAY_CONSERVE'] = v
            self.assertTrue(od.first_day_conserve_enabled(), v)


class TestSeedConservesFirstDay(unittest.TestCase):
    """End-to-end: exercise conserve_open_items the way the real
    pipeline does -- a stored row from yesterday, nothing in today's
    fresh `events`, flag on vs off."""

    CHILDREN = [{'name': 'Jenna Kid'}]  # unused; real name below
    STORED_ROW = {
        'title': 'Munsey Park Elementary: First Day of School',
        'child_name': 'Casey',
        'start_time': '2026-09-10',
    }

    def _run(self, flag_on):
        if flag_on:
            os.environ['FIRST_DAY_CONSERVE'] = '1'
        else:
            os.environ.pop('FIRST_DAY_CONSERVE', None)
        try:
            parsed = {'events': [], 'action_items': []}
            od.conserve_open_items(
                parsed, open_events=[self.STORED_ROW],
                children=[{'name': 'Casey'}], as_of='2026-08-27')
            return parsed
        finally:
            os.environ.pop('FIRST_DAY_CONSERVE', None)

    def test_flag_off_row_stays_lost(self):
        parsed = self._run(flag_on=False)
        titles = [e.get('title', '') for e in parsed['events']]
        self.assertFalse(
            any('First Day of School' in t for t in titles),
            'flag off must be byte-identical to today\'s behavior')

    def test_flag_on_row_survives(self):
        parsed = self._run(flag_on=True)
        titles = [e.get('title', '') for e in parsed['events']]
        self.assertTrue(
            any('First Day of School' in t for t in titles),
            f'expected the conserved first-day row, got {titles}')
        conserved = [e for e in parsed['events']
                     if 'First Day of School' in e.get('title', '')][0]
        self.assertTrue(conserved.get('_conserved'))
        self.assertEqual(conserved.get('child'), 'Casey')

    def test_flag_on_unregistered_kid_does_not_conserve(self):
        # Only a REGISTERED kid's first day qualifies -- an unregistered
        # name should not silently start conserving arbitrary rows.
        os.environ['FIRST_DAY_CONSERVE'] = '1'
        try:
            parsed = {'events': [], 'action_items': []}
            row = dict(self.STORED_ROW)
            row['child_name'] = 'NotRegistered'
            od.conserve_open_items(
                parsed, open_events=[row],
                children=[{'name': 'Casey'}], as_of='2026-08-27')
            titles = [e.get('title', '') for e in parsed['events']]
            self.assertFalse(any('First Day of School' in t for t in titles))
        finally:
            os.environ.pop('FIRST_DAY_CONSERVE', None)

    def test_flag_on_camp_first_day_does_not_conserve(self):
        # Camp stays camp_week_authority.py's territory.
        os.environ['FIRST_DAY_CONSERVE'] = '1'
        try:
            parsed = {'events': [], 'action_items': []}
            row = {'title': 'First Day of Camp Ramapo',
                   'child_name': 'Casey', 'start_time': '2026-06-25'}
            od.conserve_open_items(
                parsed, open_events=[row],
                children=[{'name': 'Casey'}], as_of='2026-08-27')
            titles = [e.get('title', '') for e in parsed['events']]
            self.assertFalse(any('Camp Ramapo' in t for t in titles))
        finally:
            os.environ.pop('FIRST_DAY_CONSERVE', None)

    def test_flag_on_family_pill_does_not_conserve(self):
        # Registered kid only. A Family-tagged first day stays on the
        # events-are-not-conserved default (phase-in is the carve-out
        # that may keep a Family pill).
        os.environ['FIRST_DAY_CONSERVE'] = '1'
        try:
            parsed = {'events': [], 'action_items': []}
            row = dict(self.STORED_ROW)
            row['child_name'] = 'Family'
            od.conserve_open_items(
                parsed, open_events=[row],
                children=[{'name': 'Casey'}], as_of='2026-08-27')
            titles = [e.get('title', '') for e in parsed['events']]
            self.assertFalse(any('First Day of School' in t for t in titles))
        finally:
            os.environ.pop('FIRST_DAY_CONSERVE', None)

    def test_flag_is_registered_as_a_default_off_bool(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, 'web_server.py'), encoding='utf-8') as f:
            src = f.read()
        self.assertIn("('FIRST_DAY_CONSERVE', 'bool', None)", src)

    def test_flag_on_does_not_duplicate_an_already_rendered_first_day(self):
        # If the model DID re-derive it fresh today, conserve must not
        # add a second copy.
        os.environ['FIRST_DAY_CONSERVE'] = '1'
        try:
            parsed = {'events': [{
                'title': 'Munsey Park Elementary: First Day of School',
                'child': 'Casey', 'date': '2026-09-10',
            }], 'action_items': []}
            od.conserve_open_items(
                parsed, open_events=[self.STORED_ROW],
                children=[{'name': 'Casey'}], as_of='2026-08-27')
            matches = [e for e in parsed['events']
                       if 'First Day of School' in e.get('title', '')]
            self.assertEqual(len(matches), 1,
                             'flag must not duplicate an already-rendered row')
        finally:
            os.environ.pop('FIRST_DAY_CONSERVE', None)


if __name__ == '__main__':
    unittest.main()
