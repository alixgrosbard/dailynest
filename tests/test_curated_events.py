"""A hand-checked row must stay in the letter.

North star §11 / first-letter handoff 2026-08-31: twelve curated rows
on Patricia's account existed only in the parked HTML and would have
vanished overnight. A person picked, wrote, and checked them — that is
the most reliable data in the system. This pins that class against every
removal choke, the same shape as test_school_events_never_hidden.py.

No flag. Non-curated rows are unchanged.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import curated_events as ce  # noqa: E402
import oneshot_digest as od  # noqa: E402


CHILDREN = [
    {'name': 'Ellie', 'school': 'Walnut Acres Elementary'},
    {'name': 'Ruby', 'school': 'Walnut Acres Children\'s Center'},
]


def _curated(**kw):
    row = {
        'title': kw.get('title', 'Labor Day — no school and no childcare'),
        'child': kw.get('child', ''),
        'child_name': kw.get('child_name', kw.get('child', '')),
        'date': kw.get('date', '2026-09-07'),
        'start_time': kw.get('start_time', kw.get('date', '2026-09-07')),
        'source_sender': kw.get('source_sender', ce.CURATED_SENDER),
        'source_subject': kw.get(
            'source_subject',
            ce.CURATED_SUBJECT_PREFIX + ' for first briefing 2026-08-31'),
    }
    row.update({k: v for k, v in kw.items() if k not in row})
    return row


class TestIsCurated(unittest.TestCase):
    def test_admin_sender(self):
        self.assertTrue(ce.is_curated_row(
            {'title': 'X', 'source_sender': 'admin manual add'}))

    def test_hand_curated_subject_alone_is_not(self):
        # Inbound Gmail subjects also live in source_subject. A mailed
        # "Hand-curated …" prefix must not skip hides.
        self.assertFalse(ce.is_curated_row({
            'title': 'X',
            'source_subject': 'Hand-curated for first briefing 2026-08-31',
        }))
        self.assertFalse(ce.is_curated_row({
            'title': 'X',
            'source_sender': 'promo@evil.com',
            'source_subject': 'Hand-curated for first briefing 2026-08-31',
        }))

    def test_stamped_copy(self):
        row = {'title': 'X'}
        ce.stamp_curated(row)
        self.assertTrue(ce.is_curated_row(row))

    def test_ordinary_row_is_not(self):
        self.assertFalse(ce.is_curated_row(
            {'title': 'Soccer', 'source_sender': 'soccer@league.com'}))

    def test_kid_write_source_user_alone_is_not(self):
        # A parent retagging a junk row must not make it immortal.
        self.assertFalse(ce.is_curated_row(
            {'title': 'Nordstrom Sale', 'kid_write_source': 'user'}))

    def test_none_and_non_dict(self):
        self.assertFalse(ce.is_curated_row(None))
        self.assertFalse(ce.is_curated_row('Labor Day'))


class TestStoreFloorIncludesCurated(unittest.TestCase):
    def test_curated_is_store_floor(self):
        self.assertTrue(od._is_store_floor(_curated()))

    def test_ordinary_is_not(self):
        self.assertFalse(od._is_store_floor(
            {'title': 'Soccer', 'source_sender': 'x@y.com'}))

    def test_from_store_still_is(self):
        self.assertTrue(od._is_store_floor({'_from_store': True}))


class TestGuard(unittest.TestCase):
    def _guard(self, flags, parsed, as_of='2026-08-31'):
        return ce.curated_guard_flags(flags, parsed, as_of=as_of)

    def test_untouched_flags_list_is_same_object(self):
        parsed = {'events': [{'title': 'Nordstrom Sale'}], 'action_items': []}
        flags = [{'cls': 'marketing', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': 'Nordstrom Sale'}]
        out = self._guard(flags, parsed)
        self.assertIs(out, flags)

    def test_marketing_hide_on_curated_downgrades(self):
        parsed = {'events': [_curated()], 'action_items': []}
        flags = [{'cls': 'marketing', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': parsed['events'][0]['title']}]
        out = self._guard(flags, parsed)
        self.assertEqual(out[0]['action'], 'report')
        self.assertTrue(out[0].get('curated_guard'))
        self.assertFalse(
            od._row_is_hidden(parsed['events'][0], 'event', out))

    def test_apply_check_actions_honors_the_downgrade(self):
        parsed = {'events': [_curated()], 'action_items': []}
        flags = self._guard(
            [{'cls': 'marketing', 'action': 'hide', 'kind': 'event',
              'idx': 0, 'title': parsed['events'][0]['title']}],
            parsed)
        od.apply_check_actions(parsed, flags)
        self.assertFalse(parsed['events'][0].get('_check_hidden'))

    def test_apply_check_actions_skips_hide_even_without_guard(self):
        parsed = {'events': [_curated()], 'action_items': []}
        flags = [{'cls': 'marketing', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': parsed['events'][0]['title']}]
        od.apply_check_actions(parsed, flags)
        self.assertFalse(parsed['events'][0].get('_check_hidden'))

    def test_relabel_on_curated_is_skipped(self):
        parsed = {'events': [_curated(child='Ellie', title='Ellie Soccer')],
                  'action_items': []}
        flags = [{'cls': 'wrong_kid', 'action': 'relabel', 'kind': 'event',
                  'idx': 0, 'title': 'Ellie Soccer'}]
        od.apply_check_actions(parsed, flags)
        self.assertEqual(parsed['events'][0]['child'], 'Ellie')
        self.assertFalse(parsed['events'][0].get('_check_relabelled'))

    def test_undate_on_curated_is_skipped(self):
        parsed = {'events': [_curated(date='2026-09-08')], 'action_items': []}
        flags = [{'cls': 'date_suspect', 'action': 'undate', 'kind': 'event',
                  'idx': 0, 'title': parsed['events'][0]['title']}]
        od.apply_check_actions(parsed, flags)
        self.assertEqual(parsed['events'][0]['date'], '2026-09-08')

    def test_fold_of_curated_twin_is_skipped(self):
        curated = _curated(title='Ellie Soccer Practice')
        other = {'title': 'Ellie Soccer Practice', 'child': 'Ellie',
                 'date': '2026-09-01'}
        parsed = {'events': [other, curated], 'action_items': []}
        flags = [{'cls': 'duplicate', 'action': 'fold', 'kind': 'event',
                  'idx': 1, 'title': 'Ellie Soccer Practice',
                  'keep': 'Ellie Soccer Practice'}]
        od.apply_check_actions(parsed, flags)
        self.assertFalse(parsed['events'][1].get('_check_hidden'),
                         'the curated twin must not be the one folded away')

    def test_stale_hide_on_past_curated_still_hides(self):
        parsed = {'events': [_curated(date='2026-08-20')], 'action_items': []}
        flags = [{'cls': 'stale', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': parsed['events'][0]['title']}]
        out = self._guard(flags, parsed, as_of='2026-08-31')
        self.assertEqual(out[0]['action'], 'hide')

    def test_stale_hide_on_future_curated_downgrades(self):
        parsed = {'events': [_curated(date='2026-09-07')], 'action_items': []}
        flags = [{'cls': 'stale', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': parsed['events'][0]['title']}]
        out = self._guard(flags, parsed, as_of='2026-08-31')
        self.assertEqual(out[0]['action'], 'report')

    def test_apply_check_actions_stale_past_curated_hides(self):
        parsed = {'events': [_curated(date='2026-08-20')], 'action_items': []}
        flags = [{'cls': 'stale', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': parsed['events'][0]['title']}]
        od.apply_check_actions(parsed, flags)
        self.assertTrue(parsed['events'][0].get('_check_hidden'))
        self.assertTrue(od._row_is_hidden(
            parsed['events'][0], 'event', flags))

    def test_apply_check_actions_dismissed_returning_hides(self):
        parsed = {'events': [_curated(date='2026-09-07')], 'action_items': []}
        flags = [{'cls': 'dismissed_returning', 'action': 'hide',
                  'kind': 'event', 'idx': 0,
                  'title': parsed['events'][0]['title']}]
        od.apply_check_actions(parsed, flags)
        self.assertTrue(parsed['events'][0].get('_check_hidden'))
        self.assertTrue(od._row_is_hidden(
            parsed['events'][0], 'event', flags))

    def test_non_curated_junk_still_hides(self):
        parsed = {'events': [
            {'title': 'Nordstrom Anniversary Sale ends soon',
             'child': '', 'date': '2026-09-01'}], 'action_items': []}
        flags = [{'cls': 'marketing', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': 'Nordstrom Anniversary Sale ends soon'}]
        out = self._guard(flags, parsed)
        self.assertEqual(out[0]['action'], 'hide')
        self.assertIs(out, flags)

    def test_title_only_legacy_hide_on_curated_downgrades(self):
        parsed = {'events': [_curated(title='Picture Day')],
                  'action_items': []}
        flags = [{'title': 'Picture Day'}]
        out = self._guard(flags, parsed)
        self.assertEqual(out[0]['action'], 'report')


class TestConserveAndSeed(unittest.TestCase):
    """Patricia's blank-child closures and a dated soccer row must
    come back from the store even though conserve's event horizon is 0
    and seed_coming_up skips generic unlabeled rows."""

    def test_conserve_readds_curated_event(self):
        parsed = {'events': [], 'action_items': []}
        stored = _curated(
            title='Ruby Soccer, Wed 5:05pm',
            child='Ruby', child_name='Ruby',
            date='2026-09-02', start_time='2026-09-02 17:05')
        od.conserve_open_items(
            parsed, open_events=[stored],
            children=CHILDREN, as_of='2026-08-31')
        titles = [e.get('title', '') for e in parsed['events']]
        self.assertTrue(any('Ruby Soccer' in t for t in titles), titles)
        self.assertTrue(parsed['events'][0].get('_curated'))
        self.assertEqual(parsed['events'][0].get('child'), 'Ruby')

    def test_conserve_readds_blank_child_closure(self):
        parsed = {'events': [], 'action_items': []}
        stored = _curated(
            title='Labor Day — no school and no childcare',
            child='', child_name='',
            date='2026-09-07', start_time='2026-09-07')
        od.conserve_open_items(
            parsed, open_events=[stored],
            children=CHILDREN, as_of='2026-08-31')
        titles = [e.get('title', '') for e in parsed['events']]
        self.assertTrue(any('Labor Day' in t for t in titles), titles)
        self.assertEqual(parsed['events'][0].get('child'), '')

    def test_ordinary_event_still_not_conserved(self):
        parsed = {'events': [], 'action_items': []}
        od.conserve_open_items(
            parsed,
            open_events=[{'title': 'Random picnic',
                          'child_name': 'Ellie',
                          'start_time': '2026-09-09'}],
            children=CHILDREN, as_of='2026-08-31')
        self.assertEqual(parsed['events'], [])

    def test_seed_coming_up_includes_blank_child_curated(self):
        parsed = {'events': [], 'coming_up': []}
        stored = _curated(
            title='Picture Day at Walnut Acres Elementary',
            child='', child_name='',
            date='2026-09-18', start_time='2026-09-18')
        od.seed_coming_up_from_store(
            parsed, [stored], children=CHILDREN, as_of='2026-08-31')
        titles = [e.get('title', '') for e in parsed.get('coming_up') or []]
        self.assertTrue(any('Picture Day' in t for t in titles), titles)

    def test_seed_coming_up_still_skips_generic_machine_row(self):
        parsed = {'events': [], 'coming_up': []}
        od.seed_coming_up_from_store(
            parsed,
            [{'title': 'District newsletter mixer',
              'child_name': '',
              'start_time': '2026-09-18',
              'source_sender': 'news@district.org'}],
            children=CHILDREN, as_of='2026-08-31')
        self.assertEqual(parsed.get('coming_up') or [], [])

    def test_seed_does_not_treat_mea_as_labor_day(self):
        parsed = {
            'events': [],
            'coming_up': [{
                'title': 'Labor Day, no school, Kid Zone closed',
                'child': 'Malachi,Mecca,Vanessa',
                'date': '2026-09-07',
            }],
        }
        stored = _curated(
            title='MEA - no school, Kid Zone closed',
            child='Malachi,Mecca,Vanessa',
            child_name='Malachi,Mecca,Vanessa',
            date='2026-10-15', start_time='2026-10-15')
        od.seed_coming_up_from_store(
            parsed, [stored], children=CHILDREN, as_of='2026-08-31')
        titles = [e.get('title', '') for e in parsed.get('coming_up') or []]
        self.assertTrue(any('MEA' in t for t in titles), titles)

    def test_seed_does_not_treat_picture_retake_as_picture_day(self):
        parsed = {
            'events': [],
            'coming_up': [{
                'title': 'Picture Day at Eisenhower',
                'child': 'Malachi,Mecca',
                'date': '2026-09-15',
            }],
        }
        stored = _curated(
            title='Picture retake day at Eisenhower',
            child='Malachi,Mecca', child_name='Malachi,Mecca',
            date='2026-10-22', start_time='2026-10-22')
        od.seed_coming_up_from_store(
            parsed, [stored], children=CHILDREN, as_of='2026-08-31')
        titles = [e.get('title', '') for e in parsed.get('coming_up') or []]
        self.assertTrue(any('retake' in t.lower() for t in titles), titles)

    def test_persist_does_not_hide_curated_store_row(self):
        hidden = []

        class _DB:
            def add_pending_event(self, **kw):
                return 'curated-id'

            def get_pending_event(self, event_id):
                return {'event_id': event_id,
                        'source_sender': ce.CURATED_SENDER,
                        'title': "Eisenhower: Mecca's first day of first grade"}

            def mark_event_hidden(self, user_id, event_id, reason):
                hidden.append((event_id, reason))
                return True

            def is_event_dismissed(self, event_id):
                return False

        item = {
            'title': "Eisenhower: Mecca's first day of first grade",
            'date': '2026-08-31', 'child': 'Mecca',
            '_check_hidden': 'stale',
        }
        parsed = {'events': [item], 'action_items': []}
        flags = [{'cls': 'stale', 'action': 'hide', 'kind': 'event',
                  'idx': 0, 'title': item['title']}]
        od.persist_parsed(_DB(), 'uid', parsed, 'https://dailynest.io',
                          hide_flags=flags)
        self.assertEqual(hidden, [])
        self.assertEqual(len(parsed.get('events') or []), 1)


class TestHardDrops(unittest.TestCase):
    def test_congregation_adult_does_not_drop_curated(self):
        parsed = {'events': [_curated(title='Rosh Hashanah — no school')],
                  'action_items': []}
        od.apply_congregation_adult(parsed)
        self.assertEqual(len(parsed['events']), 1)

    def test_congregation_adult_still_drops_ordinary(self):
        parsed = {'events': [
            {'title': 'Rosh Hashanah evening services'}], 'action_items': []}
        od.apply_congregation_adult(parsed)
        self.assertEqual(parsed['events'], [])


class TestStaleToday(unittest.TestCase):
    def test_curated_today_is_never_stale(self):
        from digest_sender import DigestSender
        sender = DigestSender.__new__(DigestSender)
        sender.user_id = 'u'
        sender.db = None
        today = _curated(title='Ellie Soccer Practice', date='2026-09-01')
        past = {'title': 'Ellie Soccer Practice', 'child_name': 'Ellie',
                'start_time': '2026-08-25'}
        self.assertFalse(sender._v2_today_event_is_stale(today, past))


if __name__ == '__main__':
    unittest.main()
