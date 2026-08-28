"""Two floors on the second reader's `undate` action (2026-08-28).

Anchor: the 2026-08-27 live shadow of alixgrosbard. ChatGPT read the
letter and applied 17 `date_suspect` undates to a 27-row briefing. One
of them left "Mattheo's 8th Birthday Party" sitting under Ongoing with
"12 pm" and no day — a clock a parent cannot act on.

Floor 1: an undate that fires takes the row's clock with the day.
Floor 2: a reader that wants to strip most of the letter's dates is
malfunctioning, not right, so the whole batch is refused and reported.

Both are unconditional. They can only prevent output that is already
wrong, and a flag would mean broken letters ship until someone flips it.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest


def _flag(idx, kind='event', title=''):
    return {
        'kind': kind, 'idx': idx, 'title': title,
        'cls': 'date_suspect', 'action': 'undate',
        'severity': 'fixable', 'reason': 'date not supported',
    }


def _letter(n_dated, n_undated=0):
    events = [
        {'title': 'Event %d' % i, 'date': '2026-09-%02d' % (i + 1),
         'time': '9:00 AM'}
        for i in range(n_dated)
    ]
    events += [{'title': 'Undated %d' % i, 'date': None, 'time': ''}
               for i in range(n_undated)]
    return {'events': events, 'action_items': []}


# ---- Floor 1: the clock leaves with the day ------------------------

def test_undate_clears_the_clock_too():
    parsed = {'events': [{'title': "Mattheo's 8th Birthday Party",
                          'date': '2026-09-12', 'time': '12:00 PM'}],
              'action_items': []}
    oneshot_digest.apply_check_actions(parsed, [_flag(0)])
    row = parsed['events'][0]
    assert row['date'] is None
    assert not row['time'], 'a clock with no day is worse than either answer'
    assert row['_check_undated']
    assert row['title'] == "Mattheo's 8th Birthday Party", 'row survives'


def test_undate_on_a_row_with_no_clock_is_unchanged_otherwise():
    parsed = {'events': [{'title': 'Fall programming begins',
                          'date': '2026-09-12', 'time': ''}],
              'action_items': []}
    oneshot_digest.apply_check_actions(parsed, [_flag(0)])
    assert parsed['events'][0]['date'] is None
    assert parsed['events'][0]['time'] == ''


def test_action_deadline_and_clock_both_clear():
    parsed = {'events': [],
              'action_items': [{'task': 'Submit form',
                                'deadline': '2026-09-12', 'time': '3:45 PM'}]}
    oneshot_digest.apply_check_actions(parsed, [_flag(0, kind='action')])
    row = parsed['action_items'][0]
    assert row['deadline'] is None
    assert not row['time']


# ---- Floor 2: the bulk brake ---------------------------------------

def test_limit_is_at_least_three_on_a_small_letter():
    assert oneshot_digest.undate_bulk_limit(_letter(2)) == 3
    assert oneshot_digest.undate_bulk_limit(_letter(0)) == 3


def test_limit_is_a_quarter_of_the_dated_rows_when_that_is_larger():
    assert oneshot_digest.undate_bulk_limit(_letter(40)) == 10


def test_undated_rows_do_not_raise_the_limit():
    assert oneshot_digest.undate_bulk_limit(_letter(8, n_undated=40)) == 3


def test_a_handful_of_undates_still_applies():
    parsed = _letter(12)
    flags = [_flag(i) for i in range(3)]
    oneshot_digest.apply_check_actions(parsed, flags)
    assert [e['date'] for e in parsed['events'][:3]] == [None, None, None]
    assert parsed['events'][3]['date'], 'unflagged rows keep their date'
    assert all(f['action'] == 'undate' for f in flags)


def test_the_alix_letter_refuses_every_undate():
    """17 undates on a 27-row letter: no date is removed."""
    parsed = _letter(27)
    before = [e['date'] for e in parsed['events']]
    flags = [_flag(i) for i in range(17)]
    oneshot_digest.apply_check_actions(parsed, flags)
    assert [e['date'] for e in parsed['events']] == before
    assert not any(e.get('_check_undated') for e in parsed['events'])
    assert all(e['time'] for e in parsed['events']), 'clocks kept too'


def test_a_refused_undate_is_booked_report_only_not_applied():
    """The quality ledger must never read a refused undate as a date we
    removed — that is how this class stayed invisible for a fortnight."""
    parsed = _letter(27)
    flags = [_flag(i) for i in range(17)]
    n = oneshot_digest.refuse_bulk_undates(parsed, flags)
    assert n == 17
    assert all(f['action'] == 'report' for f in flags)
    assert all(f['_undate_refused'] for f in flags)
    assert all('refused' in f['reason'] for f in flags)


def test_the_brake_leaves_other_actions_alone():
    """A wild undate batch must not cancel a legitimate relabel."""
    parsed = _letter(27)
    relabel = {'kind': 'event', 'idx': 0, 'title': '', 'cls': 'wrong_kid',
               'action': 'relabel', 'severity': 'fixable', 'reason': 'wrong kid'}
    parsed['events'][0]['child'] = 'Jack'
    flags = [_flag(i) for i in range(1, 18)] + [relabel]
    oneshot_digest.apply_check_actions(parsed, flags)
    assert parsed['events'][0]['child'] == '', 'relabel still applies'
    assert parsed['events'][1]['date'], 'undates still refused'


def test_exactly_at_the_limit_still_applies():
    parsed = _letter(40)          # limit 10
    flags = [_flag(i) for i in range(10)]
    oneshot_digest.apply_check_actions(parsed, flags)
    assert all(e['date'] is None for e in parsed['events'][:10])


def test_one_over_the_limit_refuses_all():
    parsed = _letter(40)          # limit 10
    before = [e['date'] for e in parsed['events']]
    flags = [_flag(i) for i in range(11)]
    oneshot_digest.apply_check_actions(parsed, flags)
    assert [e['date'] for e in parsed['events']] == before


# ---- The brake is for model judgement, not code floors ---------------

def _det_flag(idx, cls):
    f = _flag(idx)
    f['cls'] = cls
    return f


def test_code_floors_are_never_refused_by_the_brake():
    """weekday_mismatch / titled_date_stale / camp_week_stale read the
    row's own words. A wild model batch must not cancel them."""
    for cls in oneshot_digest.UNDATE_DETERMINISTIC_CLASSES:
        parsed = _letter(27)
        flags = [_flag(i) for i in range(1, 18)] + [_det_flag(0, cls)]
        oneshot_digest.apply_check_actions(parsed, flags)
        assert parsed['events'][0]['date'] is None, cls
        assert parsed['events'][1]['date'], 'model undates still refused'


def test_code_floors_do_not_count_toward_the_limit():
    parsed = _letter(12)          # limit 3
    flags = [_det_flag(i, 'camp_week_stale') for i in range(9)]
    flags += [_flag(9), _flag(10), _flag(11)]
    oneshot_digest.apply_check_actions(parsed, flags)
    assert all(e['date'] is None for e in parsed['events'][:12])
    assert all(f['action'] == 'undate' for f in flags), 'nothing refused'
