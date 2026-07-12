"""QUIET_SUMMARY_COHERENCE — an empty (post-filter) digest must not render the
stale pre-hide AI summary in the preheader or the text/plain intro.

Anchor (2026-07-11): zrousou's 'All quiet' digest hid its only item (a Vrbo
promo, family_noise) AFTER the summary was generated, so the Gmail snippet +
plain-text intro pitched the hidden promo ('one low-priority item to keep on
your radar') under an 'All quiet' hero.

Also covers the TODO_SURFACE preview force (&force_todo_surface=1) and the
undated parent_actionable durable re-load filter.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest_sender as ds


class QuietSummaryHelpers(unittest.TestCase):
    def test_flag_default_off(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('QUIET_SUMMARY_COHERENCE', None)
            self.assertFalse(ds._quiet_summary_coherence_enabled())

    def test_flag_truthy_values(self):
        for v in ('1', 'true', 'yes', 'on'):
            with mock.patch.dict(os.environ, {'QUIET_SUMMARY_COHERENCE': v}):
                self.assertTrue(ds._quiet_summary_coherence_enabled())

    def test_flag_off_values(self):
        for v in ('0', 'false', 'off', ''):
            with mock.patch.dict(os.environ, {'QUIET_SUMMARY_COHERENCE': v}):
                self.assertFalse(ds._quiet_summary_coherence_enabled())

    def test_digest_is_empty_true(self):
        self.assertTrue(ds._digest_is_empty(
            {'events': [], 'action_items': [], 'schedule_changes': [],
             'items_to_bring': [], 'summary': 'Vrbo pitch here'}))

    def test_digest_is_empty_false_with_any_list(self):
        for k in ('events', 'action_items', 'schedule_changes',
                  'items_to_bring'):
            d = {'events': [], 'action_items': [], 'schedule_changes': [],
                 'items_to_bring': []}
            d[k] = [{'task': 'x'}]
            self.assertFalse(ds._digest_is_empty(d))

    def test_digest_is_empty_fail_closed(self):
        self.assertFalse(ds._digest_is_empty(None))


class QuietSummaryTextPart(unittest.TestCase):
    def _sender(self):
        s = ds.DigestSender.__new__(ds.DigestSender)
        s.user_id = None
        s.db = None
        s.base_url = 'https://dailynest.io'
        return s

    def _empty_parsed(self, summary):
        return {'events': [], 'action_items': [], 'schedule_changes': [],
                'items_to_bring': [], 'reminders': [], 'coming_up': [],
                'summary': summary}

    def test_empty_digest_flag_on_uses_quiet_line(self):
        s = self._sender()
        with mock.patch.dict(os.environ, {'QUIET_SUMMARY_COHERENCE': '1'}):
            text = s._generate_text(
                self._empty_parsed('One low-priority item: Vrbo savings!'), 0)
        self.assertNotIn('Vrbo', text)
        self.assertIn(ds.QUIET_SUMMARY_LINE, text)

    def test_empty_digest_flag_off_keeps_summary(self):
        s = self._sender()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('QUIET_SUMMARY_COHERENCE', None)
            text = s._generate_text(
                self._empty_parsed('One low-priority item: Vrbo savings!'), 0)
        self.assertIn('Vrbo', text)

    def test_nonempty_digest_flag_on_keeps_summary(self):
        s = self._sender()
        parsed = self._empty_parsed('Ari has swim at 3.')
        parsed['action_items'] = [{'task': 'Sign the form', 'child': 'Ari'}]
        with mock.patch.dict(os.environ, {'QUIET_SUMMARY_COHERENCE': '1'}):
            text = s._generate_text(parsed, 1)
        self.assertIn('Ari has swim at 3.', text)


class ForceTodoSurfacePlumbing(unittest.TestCase):
    def test_run_digest_signature_has_force_todo_surface(self):
        import inspect
        import main
        sig = inspect.signature(main.run_digest_for_user)
        self.assertIn('force_todo_surface', sig.parameters)
        self.assertFalse(sig.parameters['force_todo_surface'].default)


if __name__ == '__main__':
    unittest.main()


class JudgeActionableFloor(unittest.TestCase):
    def test_flag_default_off(self):
        import judge_consumer as jc
        os.environ.pop('JUDGE_ACTIONABLE_FLOOR', None)
        self.assertFalse(jc._judge_actionable_floor_enabled())

    def test_flag_truthy(self):
        import judge_consumer as jc
        for v in ('1', 'true', 'yes', 'on'):
            with mock.patch.dict(os.environ, {'JUDGE_ACTIONABLE_FLOOR': v}):
                self.assertTrue(jc._judge_actionable_floor_enabled())

    def test_flag_off_values(self):
        import judge_consumer as jc
        for v in ('0', 'false', ''):
            with mock.patch.dict(os.environ, {'JUDGE_ACTIONABLE_FLOOR': v}):
                self.assertFalse(jc._judge_actionable_floor_enabled())


class MergeDurableCarriesRenderFields(unittest.TestCase):
    """2026-07-12: 'On your list' never rendered in any REAL send because
    _merge_durable_open_actions dropped parent_actionable, so the renderer's
    pa==1 filter discarded every resurfaced row. Lock the full field contract."""

    def test_resurfaced_row_carries_renderer_fields(self):
        from main import _merge_durable_open_actions
        rows = [{'task': 'RSVP to the party', 'deadline': None,
                 'child_name': 'Jack', 'urgency': 'high',
                 'source_email_id': 'g123', 'source_subject': 'Party!',
                 'item_id': 'id-1', 'related_event_title': None,
                 'parent_actionable': 1, 'activity_type': 'SOCIAL',
                 'priority': 1}]
        out = _merge_durable_open_actions([], rows)
        self.assertEqual(len(out), 1)
        r = out[0]
        self.assertEqual(str(r.get('parent_actionable')), '1')
        self.assertEqual(r.get('_action_id'), 'id-1')
        self.assertEqual(r.get('gmail_id'), 'g123')
        self.assertEqual(r.get('activity_type'), 'SOCIAL')
