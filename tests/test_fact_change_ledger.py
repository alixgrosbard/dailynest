"""The fact change ledger records what each step changed and never changes
the letter.

Pins three promises from ``fact_change_ledger.py``:

* OFF (the default) is a no-op: nothing is copied, nothing is saved.
* ON or OFF, the finished letter is byte-identical: same HTML, same rows,
  same stored records. The recorder only reads.
* The record itself is right: a changed field, an added row, a dropped row
  and a hidden row each show up under the step that did it.
"""
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import fact_change_ledger as fl  # noqa: E402

_UUID = re.compile(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-'
                   r'[0-9a-f]{12}')
_HEX = re.compile(r'\b[0-9a-f]{12}\b')
_TOKEN = re.compile(r'\b(t|sig|token|k)=[A-Za-z0-9_\-]{8,}')


def _quiet(fn, *a, **k):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **k)


class TestOffIsNothing(unittest.TestCase):
    def test_default_is_off(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(fl.FLAG, None)
            self.assertFalse(fl.enabled())
            self.assertIsNone(fl.start('a@example.com', '2026-10-20'))

    def test_observe_off_reads_nothing(self):
        os.environ.pop(fl.FLAG, None)
        fl.start('a@example.com', '2026-10-20')
        parsed = {'events': [{'title': 'x'}]}
        with patch.object(fl, '_snapshot', side_effect=AssertionError('read')):
            self.assertIs(fl.observe('step', parsed), parsed)
        with patch('oneshot_digest.save_shadow_artifact',
                   side_effect=AssertionError('saved')):
            self.assertIsNone(fl.finish(parsed))

    def test_registered_on_admin_flags(self):
        src = open(os.path.join(os.path.dirname(__file__), '..',
                                'web_server.py'), errors='ignore').read()
        self.assertIn("('FACT_CHANGE_LEDGER', 'bool', None)", src)


class TestRecord(unittest.TestCase):
    def setUp(self):
        self._env = patch.dict(os.environ, {fl.FLAG: '1'})
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_changes_adds_drops_hides(self):
        led = fl.start('a@example.com', '2026-10-20')
        a = {'title': 'Picture day', 'date': '2026-10-21', 'child': 'Maya'}
        b = {'task': 'Return the slip', 'deadline': '2026-10-22'}
        parsed = {'events': [a], 'action_items': [b]}
        fl.observe('writer', parsed)
        a['child'] = ''
        fl.observe('kid_tags', parsed)
        parsed['events'].append({'title': 'Fall carnival', 'date': '2026-10-24'})
        fl.observe('calendar', parsed)
        parsed['action_items'] = []
        fl.observe('fold', parsed)
        a['_check_hidden'] = True
        fl.observe('floor', parsed)
        by = {s['step']: s['changes'] for s in led.steps}
        self.assertEqual(len(by['writer']), 2)
        self.assertEqual([(c['row'], c['label'], c['change'], c['fields'])
                          for c in by['kid_tags']],
                         [('r1', 'event "Picture day"', 'changed',
                           {'child': ['Maya', '']})])
        self.assertEqual([c['change'] for c in by['calendar']], ['added'])
        self.assertEqual([(c['row'], c['change']) for c in by['fold']],
                         [('r2', 'dropped')])
        self.assertEqual([(c['row'], c['change']) for c in by['floor']],
                         [('r1', 'hidden')])
        fl._current.set(None)

    def test_a_copied_row_is_followed_by_id_then_words(self):
        led = fl.start('a@example.com', '2026-10-20')
        row = {'title': 'Game', 'date': '2026-10-21', '_state_item_id': 'e7'}
        fl.observe('one', {'events': [row]})
        moved = dict(row, title='Soccer game')   # a copy, retitled
        fl.observe('two', {'events': [moved]})
        moved2 = dict(moved, date='2026-10-22')
        moved2.pop('_state_item_id')
        fl.observe('three', {'events': [moved2]})
        changes = led.steps[1]['changes'] + led.steps[2]['changes']
        self.assertEqual([(c['row'], c['change'], c['fields']) for c in changes],
                         [('r1', 'changed', {'title': ['Game', 'Soccer game']}),
                          ('r1', 'changed', {'date': ['2026-10-21',
                                                      '2026-10-22']})])
        fl._current.set(None)

    def test_a_change_past_a_long_prefix_is_still_a_change(self):
        # Astra, PR 688: values were shortened BEFORE comparison, so a
        # deadline that changed after a long description looked unchanged.
        led = fl.start('a@example.com', '2026-10-20')
        prefix = 'Please read all of this carefully. ' * 20
        row = {'task': 'Pay the trip fee',
               'description': prefix + 'Payment due Friday'}
        fl.observe('one', {'action_items': [row]})
        row['description'] = prefix + 'Payment due Monday'
        fl.observe('two', {'action_items': [row]})
        changes = led.steps[1]['changes']
        self.assertEqual([c['change'] for c in changes], ['changed'])
        before, after = changes[0]['fields']['description']
        self.assertIn('Friday', before)
        self.assertIn('Monday', after)
        a, b = changes[0]['full_hash']['description']
        self.assertNotEqual(a, b)
        fl._current.set(None)

    def test_same_words_from_another_email_is_a_replacement(self):
        # Astra, PR 688: matching by title alone is not proof of identity.
        led = fl.start('a@example.com', '2026-10-20')
        fl.observe('one', {'events': [{'title': 'Game', 'date': '2026-10-21',
                                       'gmail_id': 'm1'}]})
        fl.observe('two', {'events': [{'title': 'Game', 'date': '2026-10-24',
                                       'gmail_id': 'm2'}]})
        [ch] = led.steps[1]['changes']
        self.assertEqual(ch['change'], 'replaced')
        self.assertEqual(ch['replaces'], 'r1')
        self.assertNotEqual(ch['row'], 'r1')
        fl._current.set(None)

    def test_the_record_says_it_is_partial(self):
        led = fl.start('a@example.com', '2026-10-20')
        fl.observe('one', {'events': [{'title': 'x'}]})
        self.assertFalse(led.as_dict()['complete'])
        self.assertTrue(led.lines()[0].startswith('PARTIAL RECORD'))
        self.assertIn('letter_standard.repair', fl.PARTIAL_NOTE)
        fl._current.set(None)

    def test_a_broken_row_never_raises(self):
        class Bad(dict):
            def get(self, *a, **k):
                raise RuntimeError('boom')
        fl.start('a@example.com', '2026-10-20')
        parsed = {'events': [Bad(title='x')]}
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertIs(fl.observe('step', parsed), parsed)
        fl._current.set(None)

    def test_finish_saves_one_shadow_artifact(self):
        fl.start('a@example.com', '2026-10-20')
        parsed = {'events': [{'title': 'x'}]}
        fl.observe('writer', parsed)
        with tempfile.TemporaryDirectory() as tmp, \
                patch('report_store.configured', lambda: False), \
                patch('oneshot_digest.shadow_artifact_dir', lambda: tmp):
            led = _quiet(fl.finish, parsed)
            self.assertEqual(len(led.saved), 1)
            names = os.listdir(tmp + '/oneshot_shadows') if os.path.isdir(
                tmp + '/oneshot_shadows') else os.listdir(tmp)
            self.assertTrue(any(n.endswith('.html') for n in names), names)
        self.assertIs(fl.last(), led)


class TestALedgerNeverOutlivesItsBuild(unittest.TestCase):
    """Coordinator review, PR 688: a build that returns early (or raises)
    between ``start`` and ``finish`` must not leave its ledger open, or a
    later finalize for another family records into the first family's
    ledger."""

    def setUp(self):
        self._env = patch.dict(os.environ, {fl.FLAG: '1'})
        self._env.start()
        self.addCleanup(self._env.stop)
        fl._current.set(None)

    def _second_family_finalize(self, first):
        import oneshot_digest as od
        before = len(first.steps)
        other = {'events': [{'title': 'Other family picnic',
                             'date': '2026-10-24', 'child': 'Ben'}],
                 'action_items': []}
        _quiet(od.finalize_one_brain_letter, other, [{'name': 'Ben'}],
               today_iso='2026-10-20')
        self.assertEqual(len(first.steps), before)
        self.assertIsNone(fl.open_ledger())

    def test_early_return_closes_the_ledger(self):
        import oneshot_digest as od
        seen = {}

        def body(*_a, **_k):
            seen['led'] = fl.start('first@example.com', '2026-10-20')
            fl.observe('writer', {'events': [{'title': 'Ours'}]})
            return {'error': 'returned early'}
        with patch.object(od, '_run_oneshot_digest_impl', body):
            self.assertEqual(od.run_oneshot_digest(None, 'u1'),
                             {'error': 'returned early'})
        self.assertIsNone(fl.open_ledger())
        self._second_family_finalize(seen['led'])

    def test_raise_closes_the_ledger(self):
        import oneshot_digest as od
        seen = {}

        def body(*_a, **_k):
            seen['led'] = fl.start('first@example.com', '2026-10-20')
            raise RuntimeError('boom')
        with patch.object(od, '_run_oneshot_digest_impl', body):
            with self.assertRaises(RuntimeError):
                od.run_oneshot_digest(None, 'u1')
        self._second_family_finalize(seen['led'])


class TestTheLetterNeverMoves(unittest.TestCase):
    """The same fixture cases built with the ledger off and on give the
    same HTML, the same rows and the same stored records."""


    def _build(self, case, flag):
        import letter_facts_eval
        env = {fl.FLAG: flag} if flag else {}
        with tempfile.TemporaryDirectory() as tmp, \
                patch.dict(os.environ, env), \
                patch('report_store.configured', lambda: False), \
                patch('oneshot_digest.shadow_artifact_dir', lambda: tmp):
            if not flag:
                os.environ.pop(fl.FLAG, None)
            out = _quiet(letter_facts_eval.build_case, case)
        parsed = out.get('parsed') or {}
        rows = {k: parsed.get(k) for k in fl.BUCKETS}
        # Each build makes a fresh temp account, so account ids, row ids
        # and the signed-link tokens built from them differ run to run.
        # Everything else must match byte for byte.
        def same(text):
            text = _UUID.sub('<id>', text)
            text = _HEX.sub('<hex>', text)
            return _TOKEN.sub(r'\1=<tok>', text)
        # Stored rows come back in database order, which ties on a
        # same-second created_at; only THAT order is normalized. The
        # letter's own HTML and row order are compared exactly (Astra).
        stored = sorted(same(json.dumps(r, sort_keys=True, default=str))
                        for r in (out.get('stored') or []))
        return (same(out.get('html') or ''),
                same(json.dumps(rows, sort_keys=True, default=str)),
                stored,
                out.get('error') or '')

    def test_on_and_off_are_byte_identical(self):
        import letter_facts_eval
        cases = [c for c in letter_facts_eval.load_cases()
                 if not c.get('needs_model')]
        self.assertGreater(len(cases), 20)
        for case in cases:
            with self.subTest(case=case['id']):
                off = self._build(case, '')
                on = self._build(case, '1')
                self.assertEqual(off, on)

    def test_off_saves_nothing(self):
        import letter_facts_eval
        case = letter_facts_eval.load_cases()[0]
        os.environ.pop(fl.FLAG, None)
        with patch.object(fl, '_snapshot',
                          side_effect=AssertionError('read while off')), \
                patch.object(fl, '_save',
                             side_effect=AssertionError('saved while off')):
            self._build(case, '')


if __name__ == '__main__':
    unittest.main()
