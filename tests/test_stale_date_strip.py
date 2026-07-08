"""Tests for stale_date_strip (STALE_DATE_TEXT_STRIP, FIX B).

A future event's description that references an already-passed deadline
("RSVP by June 28" on a July 26 event) must drop ONLY that deadline sentence,
never a non-deadline past date, never a future deadline. Recoverable via
See email (full text preserved outside the rendered digest)."""

import os
import unittest
from datetime import date

from stale_date_strip import (
    stale_date_strip_enabled,
    strip_stale_deadline_sentences,
)

SEND = date(2026, 7, 5)


class TestStaleDeadlineStrip(unittest.TestCase):
    def test_temple_sholom_shape_strips_past_rsvp_sentence(self):
        # Future event, one past RSVP-by deadline sentence in the middle.
        txt = ('Join us July 26 for the picnic. Please RSVP by June 28 to '
               'reserve your spot. Bring a side dish.')
        out = strip_stale_deadline_sentences(txt, SEND)
        self.assertNotIn('June 28', out)
        self.assertIn('July 26', out)
        self.assertIn('Bring a side dish', out)

    def test_non_deadline_past_date_kept(self):
        # "sent June 28" is a factual reference, not a deadline — never touched.
        txt = 'This was sent June 28 with the details.'
        self.assertEqual(strip_stale_deadline_sentences(txt, SEND), txt)

    def test_since_past_date_kept(self):
        txt = 'We have been planning since June 28.'
        self.assertEqual(strip_stale_deadline_sentences(txt, SEND), txt)

    def test_authorship_by_with_past_date_kept(self):
        # "hosted by ... was June 28" — authorship "by", not a deadline object.
        txt = 'The concert hosted by the school choir was June 28.'
        self.assertEqual(strip_stale_deadline_sentences(txt, SEND), txt)

    def test_causal_due_to_not_stripped(self):
        # "due to" is causal, not "due <date>".
        txt = 'Cancelled due to rain on June 28.'
        self.assertEqual(strip_stale_deadline_sentences(txt, SEND), txt)

    def test_future_deadline_kept(self):
        txt = 'Please RSVP by July 20 to attend.'
        self.assertEqual(strip_stale_deadline_sentences(txt, SEND), txt)

    def test_future_deadline_next_year_kept(self):
        # Explicit next-year date — future, never stripped.
        txt = 'RSVP by June 28, 2027 to hold your place.'
        self.assertEqual(strip_stale_deadline_sentences(txt, SEND), txt)

    def test_only_content_stale_deadline_renders_empty(self):
        # Whole description IS the stale deadline -> title-only (empty string).
        self.assertEqual(strip_stale_deadline_sentences('RSVP by June 28.', SEND), '')

    def test_bare_by_deadline_stripped(self):
        txt = 'Return the form by June 28. See you July 26.'
        out = strip_stale_deadline_sentences(txt, SEND)
        self.assertEqual(out, 'See you July 26.')

    def test_numeric_date_deadline_stripped(self):
        txt = 'Register by 6/28 for the trip.'
        self.assertEqual(strip_stale_deadline_sentences(txt, SEND), '')

    def test_iso_date_deadline_stripped(self):
        txt = 'Deadline 2026-06-28 for the signup.'
        self.assertEqual(strip_stale_deadline_sentences(txt, SEND), '')

    def test_multiple_stale_deadlines_all_stripped(self):
        txt = 'Due June 28. Also submit by June 30. See you July 26.'
        self.assertEqual(strip_stale_deadline_sentences(txt, SEND), 'See you July 26.')

    def test_deadline_dated_today_kept(self):
        # A deadline on the send date itself is still live (not past).
        txt = 'RSVP by July 5 to attend.'
        self.assertEqual(strip_stale_deadline_sentences(txt, SEND), txt)

    def test_send_date_accepts_iso_string(self):
        txt = 'RSVP by June 28.'
        self.assertEqual(strip_stale_deadline_sentences(txt, '2026-07-05'), '')

    def test_empty_and_none_pass_through(self):
        self.assertEqual(strip_stale_deadline_sentences('', SEND), '')
        self.assertIsNone(strip_stale_deadline_sentences(None, SEND))

    def test_bad_send_date_type_keeps_everything(self):
        txt = 'RSVP by June 28.'
        self.assertEqual(strip_stale_deadline_sentences(txt, 12345), txt)

    def test_no_change_returns_identical_string(self):
        # Nothing stale -> return the ORIGINAL object (byte-identical render).
        txt = 'Bring a water bottle. Wear sneakers.'
        self.assertIs(strip_stale_deadline_sentences(txt, SEND), txt)


class TestFlagGate(unittest.TestCase):
    def setUp(self):
        self._prev = os.environ.get('STALE_DATE_TEXT_STRIP')

    def tearDown(self):
        if self._prev is None:
            os.environ.pop('STALE_DATE_TEXT_STRIP', None)
        else:
            os.environ['STALE_DATE_TEXT_STRIP'] = self._prev

    def test_default_off(self):
        os.environ.pop('STALE_DATE_TEXT_STRIP', None)
        self.assertFalse(stale_date_strip_enabled())

    def test_falsy_off(self):
        for v in ('0', 'false', 'no', 'off', ''):
            os.environ['STALE_DATE_TEXT_STRIP'] = v
            self.assertFalse(stale_date_strip_enabled())

    def test_truthy_on(self):
        for v in ('1', 'true', 'yes', 'on', 'ON', 'True'):
            os.environ['STALE_DATE_TEXT_STRIP'] = v
            self.assertTrue(stale_date_strip_enabled())


if __name__ == '__main__':
    unittest.main()
