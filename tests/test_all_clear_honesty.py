"""Item 4b (founder, 2026-08-14): STOP SAYING "ALL CLEAR" WHEN IT ISN'T TRUE.

The all-clear subject/opening may only be chosen when the final rendered
list truly has nothing due today or tomorrow, and never with phantom
"next up" items pulled from pre-filter data. Anchor incident: subject
"All clear today. Next up: Your U-Haul Quote Saturday" over a body whose
plain text carried a today event the HTML never rendered.

Pins:
  - compose_subject_voice can never emit "All clear" (founder 2026-08-14:
    the quiet next-up headline is deleted, empty today or not);
  - with TRUTH_LIST_TEXT_ENABLED on and an EMPTY survivor set, subject
    candidates are empty: no bucket fallback can resurrect a phantom
    "next up" item (the exact U-Haul shape);
  - with a today item in the survivor set, that item IS a candidate, so
    the quiet voice branch is structurally unreachable.
"""
import datetime
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_sender import DigestSender
from subject_voice import compose_subject_voice

NOW = datetime.datetime(2026, 8, 13, 7, 0, 0)
TODAY = '2026-08-13'
FUTURE = '2026-08-15'


def _sender():
    return DigestSender(None, "https://dailynest.io", None, user_id=None)


TODAY_EVENT = {'kind': 'event', 'text': 'Tie-dye Day at camp',
               'date': TODAY, 'child_name': 'Emmie', 'item_type': ''}
FUTURE_JUNK = {'kind': 'event', 'text': 'Your U-Haul Quote',
               'date': FUTURE, 'child_name': '', 'item_type': ''}


class ComposeVoiceNeverLies(unittest.TestCase):
    def test_all_clear_never_fires_with_a_today_candidate(self):
        subj = compose_subject_voice([TODAY_EVENT, FUTURE_JUNK],
                                     ['Emmie'], NOW)
        self.assertIsNotNone(subj)
        self.assertFalse(subj.lower().startswith('all clear'), subj)

    def test_all_clear_never_fires_with_a_today_deadline(self):
        cand = {'kind': 'action', 'text': 'Sign the permission slip',
                'date': TODAY, 'child_name': 'Jack', 'item_type': ''}
        subj = compose_subject_voice([cand, FUTURE_JUNK], ['Jack'], NOW)
        if subj is not None:
            self.assertFalse(subj.lower().startswith('all clear'), subj)

    def test_empty_today_never_says_all_clear_either(self):
        # Founder 2026-08-14: the phrase is gone even on a quiet day.
        subj = compose_subject_voice([FUTURE_JUNK], ['Emmie'], NOW)
        self.assertTrue(subj is None or 'all clear' not in subj.lower(), subj)

    def test_no_candidates_yields_no_voice_subject_at_all(self):
        # An empty candidate list must return None (caller uses non-item
        # copy), never a fabricated "next up".
        self.assertIsNone(compose_subject_voice([], ['Emmie'], NOW))


class EmptyTruthMeansNoPhantomNextUp(unittest.TestCase):
    """The exact U-Haul shape: survivor set empty, pre-filter buckets full
    of junk. With the truth flag on, the subject candidates must be empty —
    the junk can never be named in the subject line."""

    def _rigged_sender(self):
        s = _sender()
        s._v2_rendered_op_items = []          # body rendered zero op rows
        s._v2_truth_items = []
        s._v2_last_buckets = {
            'today_events': [], 'today_actions': [],
            'rest_events': [dict(FUTURE_JUNK)], 'rest_actions': [],
            'coming_up': [dict(FUTURE_JUNK)],
        }
        return s

    def test_flag_on_empty_truth_no_bucket_fallback(self):
        with mock.patch.dict(os.environ,
                             {'TRUTH_LIST_TEXT_ENABLED': '1'}):
            cands = self._rigged_sender()._v2_subject_voice_candidates(
                {'schedule_changes': []})
        titles = [c.get('text') or '' for c in (cands or [])]
        self.assertNotIn('Your U-Haul Quote', titles)
        self.assertEqual([], [t for t in titles if t], titles)

    def test_today_survivor_is_a_candidate(self):
        s = _sender()
        s._v2_rendered_op_items = [
            ('event', {'title': 'Tie-dye Day at camp', 'date': TODAY,
                       'child_name': 'Emmie'})]
        s._v2_truth_items = list(s._v2_rendered_op_items)
        with mock.patch.dict(os.environ,
                             {'TRUTH_LIST_TEXT_ENABLED': '1'}):
            cands = s._v2_subject_voice_candidates({'schedule_changes': []})
        titles = [c.get('text') or '' for c in (cands or [])]
        self.assertIn('Tie-dye Day at camp', titles)


if __name__ == '__main__':
    unittest.main()
