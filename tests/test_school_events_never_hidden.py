"""School rows never vanish unless they're not relevant or wrong.

Founder 2026-08-29, the morning after Frances's two first-day-of-school
rows ("First Day at Sacred Heart (SH91)" and "first day of school
(PS 198)") were in Thursday's delivered letter and gone from Friday
evening's copy with no Hidden footer.

"Wrong" was already a FIX, not a removal: wrong_kid relabels,
date_suspect undates, duplicate folds to a survivor. "Not relevant"
keeps its hides (stale / dismissed_returning / adult / civic). The
guard blocks the third thing: a checker calling a school row JUNK
(marketing / newsletter_prose / parent_admin / classless legacy hides).
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import oneshot_digest as od  # noqa: E402

CHILDREN = [
    {'name': 'Vivi', 'school': 'Sacred Heart'},
    {'name': 'Reese', 'school': 'PS 198'},
]


def _flag_on():
    os.environ['SCHOOL_EVENTS_NEVER_HIDDEN'] = '1'


def _flag_off():
    os.environ.pop('SCHOOL_EVENTS_NEVER_HIDDEN', None)


class TestFlagPlumbing(unittest.TestCase):
    def setUp(self):
        _flag_off()

    def tearDown(self):
        _flag_off()

    def test_default_off(self):
        self.assertFalse(od.school_events_never_hidden_enabled())

    def test_on_variants(self):
        for v in ('1', 'true', 'yes', 'on', 'ON', 'True'):
            os.environ['SCHOOL_EVENTS_NEVER_HIDDEN'] = v
            self.assertTrue(od.school_events_never_hidden_enabled(), v)

    def test_registered_on_admin_flags(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, 'web_server.py'), encoding='utf-8') as f:
            src = f.read()
        self.assertIn("('SCHOOL_EVENTS_NEVER_HIDDEN', 'bool', None)", src)


class TestOffIsByteIdentical(unittest.TestCase):
    def setUp(self):
        _flag_off()

    def test_off_returns_the_same_list_object(self):
        flags = [{'cls': 'marketing', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': 'First Day at Sacred Heart (SH91)'}]
        parsed = {'events': [
            {'title': 'First Day at Sacred Heart (SH91)', 'child': 'Vivi',
             'date': '2026-09-09'}], 'action_items': []}
        out = od.school_guard_flags(flags, parsed, CHILDREN,
                                    as_of='2026-08-29')
        self.assertIs(out, flags, 'OFF must not touch the flags at all')


class TestGuard(unittest.TestCase):
    """The Frances class: a junk-vocabulary hide aimed at a school row."""

    def setUp(self):
        _flag_on()

    def tearDown(self):
        _flag_off()

    def _guard(self, flags, parsed, children=CHILDREN, as_of='2026-08-29'):
        return od.school_guard_flags(flags, parsed, children, as_of=as_of)

    def test_marketing_hide_on_first_day_at_school_downgrades(self):
        parsed = {'events': [
            {'title': 'First Day at Sacred Heart (SH91)', 'child': 'Vivi',
             'date': '2026-09-09'}], 'action_items': []}
        flags = [{'cls': 'marketing', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': 'First Day at Sacred Heart (SH91)'}]
        out = self._guard(flags, parsed)
        self.assertEqual(out[0]['action'], 'report')
        self.assertTrue(out[0].get('school_guard'))
        self.assertFalse(
            od._row_is_hidden(parsed['events'][0], 'event', out),
            'the downgraded flag must not hide the row at render')

    def test_marketing_hide_on_first_day_of_school_ps198_downgrades(self):
        parsed = {'events': [
            {'title': 'first day of school (PS 198)', 'child': 'Reese',
             'date': '2026-09-09'}], 'action_items': []}
        flags = [{'cls': 'newsletter_prose', 'action': 'hide',
                  'kind': 'event', 'idx': 0,
                  'title': 'first day of school (PS 198)'}]
        out = self._guard(flags, parsed)
        self.assertEqual(out[0]['action'], 'report')

    def test_apply_check_actions_honors_the_downgrade(self):
        parsed = {'events': [
            {'title': 'First Day at Sacred Heart (SH91)', 'child': 'Vivi',
             'date': '2026-09-09'}], 'action_items': []}
        flags = self._guard(
            [{'cls': 'marketing', 'action': 'hide', 'kind': 'event',
              'idx': 0, 'title': 'First Day at Sacred Heart (SH91)'}],
            parsed)
        od.apply_check_actions(parsed, flags)
        self.assertFalse(parsed['events'][0].get('_check_hidden'),
                         'a downgraded hide must never mark the row hidden')

    def test_legacy_classless_hide_on_school_row_downgrades(self):
        # action None = the legacy title-matched hide the renderer honors.
        parsed = {'events': [
            {'title': 'PS 198: Curriculum Night', 'child': 'Reese',
             'date': '2026-09-15'}], 'action_items': []}
        flags = [{'title': 'PS 198: Curriculum Night'}]
        out = self._guard(flags, parsed)
        self.assertEqual(out[0]['action'], 'report')
        self.assertFalse(
            od._row_is_hidden(parsed['events'][0], 'event', out))

    def test_stale_hide_on_past_school_event_still_hides(self):
        # "Not relevant" keeps its hides. A passed curriculum night may go.
        parsed = {'events': [
            {'title': 'PS 198: Curriculum Night', 'child': 'Reese',
             'date': '2026-08-20'}], 'action_items': []}
        flags = [{'cls': 'stale', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': 'PS 198: Curriculum Night'}]
        out = self._guard(flags, parsed)
        self.assertEqual(out[0]['action'], 'hide',
                         'stale means not relevant — the hide stands')

    def test_stale_hide_on_future_first_day_downgrades(self):
        # The seatbelt: a first day that has not happened is relevant by
        # definition, whatever class the checker chose.
        parsed = {'events': [
            {'title': 'first day of school (PS 198)', 'child': 'Reese',
             'date': '2026-09-09'}], 'action_items': []}
        flags = [{'cls': 'stale', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': 'first day of school (PS 198)'}]
        out = self._guard(flags, parsed)
        self.assertEqual(out[0]['action'], 'report')

    def test_stale_hide_on_first_day_of_first_grade_downgrades(self):
        # Nora 2026-08-31: "first day of first grade" is a first day.
        # The digit-ordinal arm wants "1st grade"; without the spelled
        # form the lock treated Mecca's row as stale junk.
        parsed = {'events': [
            {'title': "Eisenhower: Mecca's first day of first grade",
             'child': 'Mecca', 'date': '2026-08-31'}], 'action_items': []}
        flags = [{'cls': 'stale', 'action': 'hide', 'kind': 'event',
                  'idx': 0,
                  'title': "Eisenhower: Mecca's first day of first grade"}]
        kids = [{'name': 'Mecca', 'school': 'Eisenhower'}]
        out = self._guard(flags, parsed, children=kids, as_of='2026-08-31')
        self.assertEqual(out[0]['action'], 'report')
        self.assertFalse(
            od._row_is_hidden(parsed['events'][0], 'event', out))

    def test_stale_hide_on_undated_first_day_downgrades(self):
        parsed = {'events': [
            {'title': 'First Day at Sacred Heart (SH91)', 'child': 'Vivi',
             'date': ''}], 'action_items': []}
        flags = [{'cls': 'stale', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': 'First Day at Sacred Heart (SH91)'}]
        out = self._guard(flags, parsed)
        self.assertEqual(out[0]['action'], 'report')

    def test_stale_hide_on_past_first_day_still_hides(self):
        parsed = {'events': [
            {'title': 'first day of school (PS 198)', 'child': 'Reese',
             'date': '2026-08-20'}], 'action_items': []}
        flags = [{'cls': 'stale', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': 'first day of school (PS 198)'}]
        out = self._guard(flags, parsed)
        self.assertEqual(out[0]['action'], 'hide')

    def test_adults_only_school_event_still_hides(self):
        # "Grown-ups only" is not relevant to kid-week whoever hosts it —
        # the deterministic adult_only detector keeps its hide even on a
        # school-named row.
        parsed = {'events': [
            {'title': 'Sacred Heart Parents Gala (adults only)',
             'child': '', 'date': '2026-09-20'}], 'action_items': []}
        flags = [{'cls': 'adult_only', 'action': 'hide', 'kind': 'event',
                  'idx': 0,
                  'title': 'Sacred Heart Parents Gala (adults only)'}]
        out = self._guard(flags, parsed)
        self.assertEqual(out[0]['action'], 'hide')

    def test_adult_errand_on_school_row_downgrades(self):
        # adult_errand needles are parent-life vocabulary; on a row that
        # reads school-shaped a match is more likely a misfire than a
        # real errand, so the row stays and is flagged instead.
        parsed = {'action_items': [
            {'task': 'Complete Sacred Heart medical form for Vivi',
             'child': 'Vivi', 'deadline': '2026-09-05'}], 'events': []}
        flags = [{'cls': 'adult_errand', 'action': 'hide', 'kind': 'action',
                  'idx': 0,
                  'title': 'Complete Sacred Heart medical form for Vivi'}]
        out = self._guard(flags, parsed)
        self.assertEqual(out[0]['action'], 'report')

    def test_non_school_junk_still_hides(self):
        parsed = {'events': [
            {'title': 'Nordstrom Anniversary Sale ends soon',
             'child': '', 'date': '2026-09-01'}], 'action_items': []}
        flags = [{'cls': 'marketing', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': 'Nordstrom Anniversary Sale ends soon'}]
        out = self._guard(flags, parsed)
        self.assertEqual(out[0]['action'], 'hide',
                         'real junk must keep hiding')

    def test_fold_relabel_undate_demote_pass_through(self):
        parsed = {'events': [
            {'title': 'First Day at Sacred Heart (SH91)', 'child': 'Vivi',
             'date': '2026-09-09'},
            {'title': 'First Day at Sacred Heart (SH91)', 'child': 'Vivi',
             'date': '2026-09-09'}], 'action_items': []}
        flags = [
            {'cls': 'duplicate', 'action': 'fold', 'kind': 'event',
             'idx': 1, 'title': 'First Day at Sacred Heart (SH91)'},
            {'cls': 'wrong_kid', 'action': 'relabel', 'kind': 'event',
             'idx': 0, 'title': 'First Day at Sacred Heart (SH91)'},
        ]
        out = self._guard(flags, parsed)
        self.assertEqual([f['action'] for f in out], ['fold', 'relabel'],
                         'row-keeping actions are untouched')

    def test_school_name_in_subject_counts(self):
        # A cleaned title can drop the school name the sender's subject
        # still carries.
        parsed = {'events': [
            {'title': 'Welcome Picnic', 'child': 'Vivi',
             'date': '2026-09-08',
             'source_subject': 'Sacred Heart: Welcome Picnic'}],
            'action_items': []}
        flags = [{'cls': 'marketing', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': 'Welcome Picnic'}]
        out = self._guard(flags, parsed)
        self.assertEqual(out[0]['action'], 'report')

    def test_unresolvable_flag_guarded_by_its_own_title(self):
        # A title-only legacy hide that resolves to no row still hides
        # by title at render, so the guard must read the flag's title.
        parsed = {'events': [], 'action_items': []}
        flags = [{'action': 'hide', 'cls': 'marketing',
                  'title': 'PS 198: first day of school'}]
        out = self._guard(flags, parsed)
        self.assertEqual(out[0]['action'], 'report')


class TestFirstDayAtNamedSchool(unittest.TestCase):
    def setUp(self):
        _flag_on()

    def tearDown(self):
        _flag_off()

    def test_matches_frances_title(self):
        self.assertTrue(od._is_first_last_day_at_named_school(
            'First Day at Sacred Heart (SH91)', CHILDREN))

    def test_camp_does_not_match(self):
        self.assertFalse(od._is_first_last_day_at_named_school(
            'First day at Camp Birchwood', CHILDREN))

    def test_no_school_on_file_does_not_match(self):
        self.assertFalse(od._is_first_last_day_at_named_school(
            'First Day at Sacred Heart (SH91)', [{'name': 'Vivi'}]))

    def test_school_name_without_first_day_does_not_match(self):
        self.assertFalse(od._is_first_last_day_at_named_school(
            'Sacred Heart: Welcome Picnic', CHILDREN))


class TestConserveWidening(unittest.TestCase):
    """"First Day at <registered school>" rides the same 60-day conserve
    horizon as "first day of school" — but only with BOTH flags on."""

    STORED_ROW = {
        'title': 'First Day at Sacred Heart (SH91)',
        'child_name': 'Vivi',
        'start_time': '2026-09-09',
    }

    def tearDown(self):
        os.environ.pop('FIRST_DAY_CONSERVE', None)
        _flag_off()

    def _run(self, school_flag_on):
        os.environ['FIRST_DAY_CONSERVE'] = '1'
        if school_flag_on:
            _flag_on()
        else:
            _flag_off()
        parsed = {'events': [], 'action_items': []}
        od.conserve_open_items(
            parsed, open_events=[self.STORED_ROW],
            children=CHILDREN, as_of='2026-08-29')
        return parsed

    def test_school_flag_off_is_byte_identical(self):
        parsed = self._run(school_flag_on=False)
        titles = [e.get('title', '') for e in parsed['events']]
        self.assertFalse(any('Sacred Heart' in t for t in titles),
                         'off must match today\'s behavior exactly')

    def test_school_flag_on_conserves_first_day_at_school(self):
        parsed = self._run(school_flag_on=True)
        titles = [e.get('title', '') for e in parsed['events']]
        self.assertTrue(any('Sacred Heart' in t for t in titles),
                        f'expected the conserved row, got {titles}')

    def test_camp_row_never_conserved_by_the_widening(self):
        os.environ['FIRST_DAY_CONSERVE'] = '1'
        _flag_on()
        parsed = {'events': [], 'action_items': []}
        od.conserve_open_items(
            parsed,
            open_events=[{'title': 'First day at Camp Birchwood',
                          'child_name': 'Vivi',
                          'start_time': '2026-09-09'}],
            children=CHILDREN, as_of='2026-08-29')
        titles = [e.get('title', '') for e in parsed['events']]
        self.assertFalse(any('Birchwood' in t for t in titles))


if __name__ == '__main__':
    unittest.main()
