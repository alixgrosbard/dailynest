"""TRUTH_LIST_TEXT_ENABLED (rec 2 of the 2026-08-14 U-Haul incident).

A production digest shipped with subject "All clear today. Next up: Your
U-Haul Quote Saturday" while its PLAIN-TEXT body said "Today's digest
includes: 1 upcoming event(s). EVENT: First day of science" and the HTML
showed neither. Root cause: subject, preheader, plain text and HTML derived
from DIFFERENT data. Founder's rule: subject, opening sentence, item count
and body must all come from the exact same FINAL rendered list.

Pins:
  - flag OFF = byte-identical text output, even with the truth snapshot set;
  - flag ON  = text renders exactly the truth items and none of the dropped
    raw ones (First day of science must not appear when the HTML dropped it);
  - empty truth list -> quiet copy and count 0;
  - subject candidates with an EMPTY truth list -> no pre-filter bucket
    fallback; None (tracker unavailable) keeps today's fallback;
  - the survivor-pairs scan stays consistent with the survivor count
    (shared marker-stripping comparator).
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest_sender as ds
from digest_sender import DigestSender


def _sender():
    return DigestSender(None, "https://dailynest.io", None, user_id=None)


def _parsed(events=None, actions=None, changes=None, summary="x"):
    return {
        'summary': summary,
        'events': list(events or []),
        'action_items': list(actions or []),
        'schedule_changes': list(changes or []),
        'items_to_bring': [],
        'reminders': [],
        'coming_up': [],
    }


# The U-Haul shape: raw parsed_data carries an event the HTML dropped.
RAW_EVENT = {'title': 'First day of science', 'date': '2026-08-20',
             'child': 'Jack'}
KEPT_EVENT = {'title': 'Swim meet at Central', 'date': '2026-08-21',
              'child': 'Lucie'}
KEPT_ACTION = {'task': 'Sign the permission slip', 'deadline': '2026-08-19',
               'child': 'Jack', 'urgency': 'high'}


class FlagHelper(unittest.TestCase):
    def test_default_on(self):
        """Kill switch, not opt-in (2026-08-31). The opt-in default is what
        let the U-Haul incident recur on Allison, Heather and Felicia."""
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('TRUTH_LIST_TEXT_ENABLED', None)
            self.assertTrue(ds._truth_list_text_enabled())

    def test_truthy_values(self):
        for v in ('1', 'true', 'yes', 'on', '', 'anything'):
            with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': v}):
                self.assertTrue(ds._truth_list_text_enabled())

    def test_off_values(self):
        for v in ('0', 'false', 'no', 'off', ' OFF '):
            with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': v}):
                self.assertFalse(ds._truth_list_text_enabled())


class SurvivingPairsScan(unittest.TestCase):
    """_surviving_op_item_pairs must agree with _distinct_surviving_row_count
    (same dedup, same marker-stripped presence-in-html matching)."""

    ROWS = ['<tr>alpha</tr>', '<tr>beta</tr>', '<tr>gamma</tr>',
            '<tr>alpha</tr>']  # duplicate recording of alpha
    ITEMS = [('event', {'title': 'alpha'}), ('action', {'task': 'beta'}),
             ('event', {'title': 'gamma'}), ('event', {'title': 'alpha'})]

    def test_pairs_match_count_when_some_rows_dropped(self):
        html = '<html><tr>alpha</tr><tr>gamma</tr></html>'  # beta trimmed
        pairs = DigestSender._surviving_op_item_pairs(
            self.ROWS, self.ITEMS, html)
        count = DigestSender._distinct_surviving_row_count(self.ROWS, html)
        self.assertEqual(len(pairs), count)
        self.assertEqual(pairs, [('event', {'title': 'alpha'}),
                                 ('event', {'title': 'gamma'})])

    def test_all_survive(self):
        html = '<html><tr>alpha</tr><tr>beta</tr><tr>gamma</tr></html>'
        pairs = DigestSender._surviving_op_item_pairs(
            self.ROWS, self.ITEMS, html)
        self.assertEqual(
            len(pairs), DigestSender._distinct_surviving_row_count(
                self.ROWS, html))
        self.assertEqual(len(pairs), 3)

    def test_none_survive(self):
        pairs = DigestSender._surviving_op_item_pairs(
            self.ROWS, self.ITEMS, '<html></html>')
        self.assertEqual(pairs, [])

    def test_empty_ledgers(self):
        self.assertEqual(
            DigestSender._surviving_op_item_pairs([], [], '<html>x</html>'),
            [])


class TextFlagOffByteIdentical(unittest.TestCase):
    def test_off_ignores_truth_snapshot(self):
        parsed = _parsed(events=[RAW_EVENT, KEPT_EVENT],
                         actions=[KEPT_ACTION],
                         summary="Today's digest includes: 2 upcoming event(s).")
        with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': '0'}):
            baseline = _sender()._generate_text(dict(parsed), 3)
            s = _sender()
            # A populated post-render state that would change the output
            # if the flag leaked.
            s._v2_truth_items = [('event', KEPT_EVENT)]
            s._v2_rendered_op_items = [('event', KEPT_EVENT)]
            with_state = s._generate_text(dict(parsed), 3)
        self.assertEqual(baseline, with_state)
        self.assertIn('First day of science', baseline)

    def test_off_explicit_zero_ignores_truth_snapshot(self):
        parsed = _parsed(events=[RAW_EVENT])
        with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': '0'}):
            s = _sender()
            s._v2_truth_items = []
            text = s._generate_text(parsed, 1)
        self.assertIn('First day of science', text)


class TextTruthMode(unittest.TestCase):
    def test_uhaul_case_dropped_event_never_reaches_text(self):
        """Raw events contain 'First day of science' but the truth list is
        empty (HTML dropped it): the text must not mention it, must use the
        quiet copy, and must count 0."""
        parsed = _parsed(
            events=[RAW_EVENT],
            summary="Today's digest includes: 1 upcoming event(s).")
        s = _sender()
        s._v2_truth_items = []
        with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': '1'}):
            os.environ.pop('QUIET_SUMMARY_COHERENCE', None)
            text = s._generate_text(parsed, 1)
        self.assertNotIn('First day of science', text)
        self.assertNotIn("Today's digest includes", text)
        self.assertIn('No updates today.', text)
        self.assertIn('DailyNest found 0 things', text)

    def test_empty_truth_with_quiet_coherence_uses_quiet_line(self):
        parsed = _parsed(events=[RAW_EVENT], summary='stale pitch')
        s = _sender()
        s._v2_truth_items = []
        with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': '1',
                                          'QUIET_SUMMARY_COHERENCE': '1'}):
            text = s._generate_text(parsed, 1)
        self.assertIn(ds.QUIET_SUMMARY_LINE, text)
        self.assertNotIn('First day of science', text)

    def test_truth_subset_renders_only_survivors(self):
        parsed = _parsed(events=[RAW_EVENT, KEPT_EVENT],
                         actions=[KEPT_ACTION,
                                  {'task': 'Dropped todo',
                                   'deadline': '2026-08-22', 'child': ''}])
        s = _sender()
        s._v2_truth_items = [('event', KEPT_EVENT), ('action', KEPT_ACTION)]
        with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': '1'}):
            text = s._generate_text(parsed, 2)
        self.assertIn('Swim meet at Central', text)
        self.assertIn('Sign the permission slip', text)
        self.assertIn('[!]', text)                      # urgency marker kept
        self.assertIn('Lucie | EVENT:', text)           # kid prefix kept
        self.assertNotIn('First day of science', text)  # dropped by HTML
        self.assertNotIn('Dropped todo', text)
        self.assertIn('DailyNest found 2 things', text)

    def test_intro_rebuilt_from_truth_count(self):
        parsed = _parsed(
            events=[RAW_EVENT, KEPT_EVENT],
            summary="Today's digest includes: 2 upcoming event(s).")
        s = _sender()
        s._v2_truth_items = [('event', KEPT_EVENT)]
        with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': '1'}):
            text = s._generate_text(parsed, 2)
        self.assertIn("Today's digest includes: 1 upcoming event(s).", text)
        self.assertNotIn('2 upcoming event(s)', text)
        self.assertIn('DailyNest found 1 thing for you today', text)

    def test_schedule_changes_still_render_and_count(self):
        change = {'change': 'Early dismissal Friday', 'date': '2026-08-21',
                  'child': 'Jack'}
        parsed = _parsed(events=[RAW_EVENT], changes=[change],
                         summary='summary line')
        s = _sender()
        s._v2_truth_items = []
        with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': '1'}):
            text = s._generate_text(parsed, 1)
        self.assertIn('SCHEDULE CHANGES', text)
        self.assertIn('Early dismissal Friday', text)
        self.assertNotIn('First day of science', text)
        # A rendered schedule change means the digest is not quiet.
        self.assertNotIn('No updates today.', text)
        self.assertIn('DailyNest found 1 thing for you today', text)

    def test_none_snapshot_keeps_legacy_behavior(self):
        parsed = _parsed(events=[RAW_EVENT])
        s = _sender()
        s._v2_truth_items = None
        with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': '1'}):
            text = s._generate_text(parsed, 1)
        self.assertIn('First day of science', text)
        self.assertIn('DailyNest found 1 thing for you today', text)

    def test_no_snapshot_attribute_keeps_legacy_behavior(self):
        parsed = _parsed(events=[RAW_EVENT])
        s = _sender()  # never rendered: attribute may not exist
        if hasattr(s, '_v2_truth_items'):
            del s._v2_truth_items
        with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': '1'}):
            text = s._generate_text(parsed, 1)
        self.assertIn('First day of science', text)


class SubjectEmptyTruthGuard(unittest.TestCase):
    """_v2_subject_voice_candidates: an EMPTY truth list must not fall back
    to the pre-filter buckets; None keeps today's fallback."""

    BUCKET_EVENT = {'title': 'Your U-Haul Quote', 'date': '2026-08-15',
                    'child': ''}
    BUCKET_ACTION = {'task': 'Confirm the reservation',
                     'deadline': '2026-08-15', 'child': ''}

    def _sender_with_buckets(self):
        s = _sender()
        # Cached buckets: (schedule_changes, actions, this_week, coming_up)
        s._v2_last_buckets = ([], [self.BUCKET_ACTION],
                              [self.BUCKET_EVENT], [])
        return s

    def test_empty_truth_skips_bucket_fallback(self):
        s = self._sender_with_buckets()
        s._v2_rendered_op_items = []
        s._v2_truth_items = []
        with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': '1'}):
            cands = s._v2_subject_voice_candidates(_parsed())
        texts = [c.get('text') for c in cands]
        self.assertNotIn('Your U-Haul Quote', texts)
        self.assertNotIn('Confirm the reservation', texts)

    def test_empty_op_items_with_none_truth_also_guards(self):
        s = self._sender_with_buckets()
        s._v2_rendered_op_items = []
        s._v2_truth_items = None
        with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': '1'}):
            cands = s._v2_subject_voice_candidates(_parsed())
        texts = [c.get('text') for c in cands]
        self.assertNotIn('Your U-Haul Quote', texts)

    def test_none_trackers_keep_todays_fallback(self):
        s = self._sender_with_buckets()
        s._v2_rendered_op_items = None
        s._v2_truth_items = None
        with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': '1'}):
            cands = s._v2_subject_voice_candidates(_parsed())
        texts = [c.get('text') for c in cands]
        self.assertIn('Your U-Haul Quote', texts)
        self.assertIn('Confirm the reservation', texts)

    def test_flag_off_keeps_todays_fallback_on_empty_lists(self):
        s = self._sender_with_buckets()
        s._v2_rendered_op_items = []
        s._v2_truth_items = []
        with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': '0'}):
            cands = s._v2_subject_voice_candidates(_parsed())
        texts = [c.get('text') for c in cands]
        self.assertIn('Your U-Haul Quote', texts)

    def test_nonempty_survivors_unaffected(self):
        s = self._sender_with_buckets()
        s._v2_rendered_op_items = [('event', KEPT_EVENT)]
        s._v2_truth_items = [('event', KEPT_EVENT)]
        with mock.patch.dict(os.environ, {'TRUTH_LIST_TEXT_ENABLED': '1'}):
            cands = s._v2_subject_voice_candidates(_parsed())
        texts = [c.get('text') for c in cands]
        self.assertIn('Swim meet at Central', texts)
        self.assertNotIn('Your U-Haul Quote', texts)


class TruthSnapshotFinalize(unittest.TestCase):
    """The finalize-time snapshot rules, exercised through the same helper
    the finalize block calls plus the inconsistency conditions it checks."""

    def test_parallel_ledgers_yield_pairs(self):
        rows = ['<tr>one</tr>', '<tr>two</tr>']
        items = [('event', {'title': 'one'}), ('action', {'task': 'two'})]
        html = '<html><tr>one</tr></html>'
        pairs = DigestSender._surviving_op_item_pairs(rows, items, html)
        self.assertEqual(pairs, [('event', {'title': 'one'})])

    def test_manifest_markers_do_not_break_matching(self):
        try:
            import render_manifest as rm
        except Exception:
            self.skipTest('render_manifest unavailable')
        marked = rm.marker('k_0001') + '<tr>one</tr>'
        rows = [marked]
        items = [('event', {'title': 'one'})]
        # Final html carries the row WITHOUT its marker (stripped downstream).
        html = '<html><tr>one</tr></html>'
        pairs = DigestSender._surviving_op_item_pairs(rows, items, html)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(
            DigestSender._distinct_surviving_row_count(rows, rm.strip_markers(html)),
            len(DigestSender._surviving_op_item_pairs(rows, items, rm.strip_markers(html))))


class EndToEndTruthSnapshot(unittest.TestCase):
    """Integration through the REAL _generate_html_v2 pipeline: the truth
    snapshot must be populated at finalize, agree with the rendered row
    count, and the flag-ON text part must contain exactly the truth items
    and none of the raw items the HTML dropped (e.g. far-future items held
    out of the body by the looking-ahead horizon — the incident shape)."""

    def _run(self, days_out):
        import tempfile
        import shutil
        from datetime import date, timedelta
        from database import Database
        d = tempfile.mkdtemp()
        try:
            db = Database(db_path=d + '/t.db')
            uid = db.create_user('parent@example.com', 'g-x', 'Pat')
            s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
            d1 = (date.today() + timedelta(days=days_out)).isoformat()
            d2 = (date.today() + timedelta(days=days_out + 1)).isoformat()
            parsed = _parsed(
                events=[{'title': 'Field Day', 'date': d1, 'child': 'Jack',
                         'source_email_id': 'g2'},
                        {'title': 'Swim meet at Central', 'date': d2,
                         'child': 'Lucie', 'source_email_id': 'g3'}],
                actions=[{'task': 'Sign the permission slip', 'deadline': d1,
                          'urgency': 'high', 'child': 'Jack',
                          'source_email_id': 'g4', 'parent_actionable': 1}],
                summary="Today's digest includes: 2 upcoming event(s).")
            html = s._generate_html_v2(dict(parsed), email_count=3)
            truth = getattr(s, '_v2_truth_items', 'MISSING')
            self.assertIsInstance(truth, list)
            self.assertEqual(len(truth), s._v2_rendered_op_row_count)
            with mock.patch.dict(os.environ,
                                 {'TRUTH_LIST_TEXT_ENABLED': '1'}):
                text = s._generate_text(dict(parsed), 3)
            truth_texts = [(it.get('title') or it.get('task') or '')
                           for _k, it in truth]
            for t in truth_texts:
                self.assertIn(t, text)
            # A raw item the HTML dropped may not be LISTED. Scoped to the
            # indented item lines on purpose: since BODY_TRUTH_SURFACES the
            # intro is a copy of the HTML's own narrative, and that narrative
            # legitimately names a far-future item ("Next up: Jack's Sign the
            # permission slip on March 19. Nothing needs you before then.").
            # The intro echoing the HTML is the fix, not a leak; the list
            # dumping rows the reader cannot see is the defect.
            item_lines = '\n'.join(
                ln for ln in text.splitlines() if ln.startswith('  '))
            for raw in ('Field Day', 'Swim meet at Central',
                        'Sign the permission slip'):
                if raw not in truth_texts:
                    self.assertNotIn(raw, item_lines)
            self.assertIn(
                f"DailyNest found {len(truth)} thing"
                f"{'s' if len(truth) != 1 else ''}", text)
            return truth
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_near_term_items_all_survive_and_all_print(self):
        truth = self._run(days_out=1)
        self.assertEqual(len(truth), 3)

    def test_far_future_items_held_from_html_never_reach_text(self):
        # 200 days out is beyond every looking-ahead horizon: the HTML holds
        # the items, so the truth list is empty and the text goes quiet
        # instead of dumping the raw lists (the U-Haul incident shape).
        truth = self._run(days_out=200)
        self.assertEqual(truth, [])


if __name__ == '__main__':
    unittest.main()
