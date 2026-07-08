"""Tests for section_coherence (SECTION_DATE_COHERENCE, FIX A).

A digest row must render in the section its effective date belongs to. The
render-time coherence pass relocates a mismatched row (the GYFL 'Tomorrow
Oliver' that leaked into the TODAY list) to the correct section — never drops
it. Correctly-placed rows are untouched; the flag defaults OFF."""

import os
import unittest

from section_coherence import (
    section_coherence_enabled,
    correct_section,
    reconcile_sections,
)

TODAY = '2026-07-05'
TOMORROW = '2026-07-06'
EOW = '2026-07-11'

DATE_FIELDS_E = {'today': 'date', 'tomorrow': 'date', 'this_week': 'date'}
DATE_FIELDS_A = {'today': 'deadline', 'tomorrow': 'deadline', 'this_week': 'deadline'}


def _dates(buckets):
    return {k: [(r.get('date') or r.get('deadline') or '')[:10] for r in v]
            for k, v in buckets.items()}


class TestCorrectSection(unittest.TestCase):
    def test_today(self):
        self.assertEqual(
            correct_section({'date': TODAY}, 'date', TODAY, TOMORROW, EOW),
            'today')

    def test_tomorrow(self):
        self.assertEqual(
            correct_section({'date': TOMORROW}, 'date', TODAY, TOMORROW, EOW),
            'tomorrow')

    def test_this_week(self):
        self.assertEqual(
            correct_section({'date': '2026-07-09'}, 'date', TODAY, TOMORROW, EOW),
            'this_week')

    def test_later(self):
        self.assertEqual(
            correct_section({'date': '2026-07-26'}, 'date', TODAY, TOMORROW, EOW),
            'later')

    def test_undated(self):
        self.assertEqual(
            correct_section({'deadline': ''}, 'deadline', TODAY, TOMORROW, EOW),
            'undated')

    def test_past(self):
        self.assertEqual(
            correct_section({'date': '2026-07-01'}, 'date', TODAY, TOMORROW, EOW),
            'past')

    def test_in_progress_range_is_today(self):
        # Started before today, ends after -> happening now -> today.
        row = {'date': '2026-07-03', 'end_date': '2026-07-08'}
        self.assertEqual(
            correct_section(row, 'date', TODAY, TOMORROW, EOW), 'today')


class TestReconcileEvents(unittest.TestCase):
    def test_gyfl_tomorrow_row_relocated_out_of_today(self):
        # The real failure: a tomorrow-dated event sitting in the today bucket.
        buckets = {
            'today': [{'date': TODAY, 'title': 'Camp'},
                      {'date': TOMORROW, 'title': 'GYFL'}],
            'tomorrow': [],
            'this_week': [],
        }
        out = reconcile_sections(buckets, DATE_FIELDS_E, TODAY, TOMORROW, EOW)
        self.assertEqual(_dates(out)['today'], [TODAY])
        self.assertEqual(_dates(out)['tomorrow'], [TOMORROW])
        # Nothing dropped: total count preserved.
        self.assertEqual(sum(len(v) for v in out.values()), 2)

    def test_correct_rows_untouched(self):
        buckets = {
            'today': [{'date': TODAY}],
            'tomorrow': [{'date': TOMORROW}],
            'this_week': [{'date': '2026-07-09'}],
        }
        out = reconcile_sections(buckets, DATE_FIELDS_E, TODAY, TOMORROW, EOW)
        self.assertEqual(_dates(out), _dates(buckets))

    def test_this_week_row_in_tomorrow_relocated(self):
        buckets = {
            'today': [],
            'tomorrow': [{'date': '2026-07-09', 'title': 'misfiled'}],
            'this_week': [],
        }
        out = reconcile_sections(buckets, DATE_FIELDS_E, TODAY, TOMORROW, EOW)
        self.assertEqual(_dates(out)['tomorrow'], [])
        self.assertEqual(_dates(out)['this_week'], ['2026-07-09'])

    def test_past_row_in_forward_section_relocated_to_today_not_dropped(self):
        # Conservative: a past row in a forward section moves to today, never
        # removed (the coherence pass never drops).
        buckets = {
            'today': [],
            'tomorrow': [{'date': '2026-07-01', 'title': 'stale'}],
            'this_week': [],
        }
        out = reconcile_sections(buckets, DATE_FIELDS_E, TODAY, TOMORROW, EOW)
        self.assertEqual(len(out['today']), 1)
        self.assertEqual(sum(len(v) for v in out.values()), 1)

    def test_later_row_stays_put_when_no_later_bucket(self):
        # A 'later' row with no 'later' bucket in the map stays where it is
        # (never dropped) — the Coming Up section is reconciled elsewhere.
        buckets = {
            'today': [{'date': '2026-07-26', 'title': 'far'}],
            'tomorrow': [],
            'this_week': [],
        }
        out = reconcile_sections(buckets, DATE_FIELDS_E, TODAY, TOMORROW, EOW)
        self.assertEqual(sum(len(v) for v in out.values()), 1)
        # No 'later' key exists to receive it -> it remains in today (kept).
        self.assertEqual(len(out['today']), 1)

    def test_in_progress_range_relocated_to_today(self):
        buckets = {
            'today': [],
            'tomorrow': [],
            'this_week': [{'date': '2026-07-03', 'end_date': '2026-07-09'}],
        }
        out = reconcile_sections(buckets, DATE_FIELDS_E, TODAY, TOMORROW, EOW)
        self.assertEqual(len(out['today']), 1)


class TestReconcileActions(unittest.TestCase):
    def test_action_deadline_field_read_correctly(self):
        buckets = {
            'today': [{'deadline': TOMORROW, 'task': 'misfiled to-do'}],
            'tomorrow': [],
            'this_week': [],
        }
        out = reconcile_sections(buckets, DATE_FIELDS_A, TODAY, TOMORROW, EOW)
        self.assertEqual(len(out['today']), 0)
        self.assertEqual(len(out['tomorrow']), 1)


class TestFailOpen(unittest.TestCase):
    def test_bad_input_returns_original(self):
        # A row that raises inside correct_section shouldn't blow up the pass;
        # reconcile is wrapped and returns the original buckets on any error.
        buckets = {'today': [None], 'tomorrow': [], 'this_week': []}
        out = reconcile_sections(buckets, DATE_FIELDS_E, TODAY, TOMORROW, EOW)
        # None row has no date -> 'undated' -> stays in today; no crash.
        self.assertEqual(len(out['today']), 1)


class TestFlagGate(unittest.TestCase):
    def setUp(self):
        self._prev = os.environ.get('SECTION_DATE_COHERENCE')

    def tearDown(self):
        if self._prev is None:
            os.environ.pop('SECTION_DATE_COHERENCE', None)
        else:
            os.environ['SECTION_DATE_COHERENCE'] = self._prev

    def test_default_off(self):
        os.environ.pop('SECTION_DATE_COHERENCE', None)
        self.assertFalse(section_coherence_enabled())

    def test_falsy_off(self):
        for v in ('0', 'false', 'no', 'off', ''):
            os.environ['SECTION_DATE_COHERENCE'] = v
            self.assertFalse(section_coherence_enabled())

    def test_truthy_on(self):
        for v in ('1', 'true', 'yes', 'on', 'ON'):
            os.environ['SECTION_DATE_COHERENCE'] = v
            self.assertTrue(section_coherence_enabled())


if __name__ == '__main__':
    unittest.main()
