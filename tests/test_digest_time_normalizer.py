"""normalize_digest_time: the only thing between a free-text time field and
the cron.

The nine-option <select> used to be the validation. Replacing it with
<input type="time"> so a parent can pick 6:15 removes that, and there was never
any server-side check -- both write paths did
`request.form.get('digest_time', '07:00')` and stored whatever arrived.

Downstream contract, which is what these tests are really pinning:
`map(int, t.split(':'))` per comma-separated part, in scheduler.py.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_schedule import normalize_digest_time as norm


# ---------------- the happy path ----------------

def test_a_plain_time_passes_through():
    assert norm('07:00') == '07:00'


def test_arbitrary_minutes_are_the_point():
    for t in ('06:15', '08:45', '17:32', '21:07'):
        assert norm(t) == t


def test_boundaries():
    assert norm('00:00') == '00:00'
    assert norm('23:59') == '23:59'


def test_single_digit_hour_is_zero_padded():
    assert norm('7:00') == '07:00'
    assert norm('9:5') == '09:05'


def test_whitespace_is_stripped():
    assert norm('  19:30  ') == '19:30'
    assert norm('\t07:00\n') == '07:00'


# ---------------- out of range ----------------

def test_hour_out_of_range_falls_back():
    for t in ('24:00', '25:30', '99:00'):
        assert norm(t) == '07:00'


def test_minute_out_of_range_falls_back():
    for t in ('07:60', '07:99'):
        assert norm(t) == '07:00'


def test_negative_falls_back():
    assert norm('-1:00') == '07:00'


# ---------------- junk ----------------

def test_junk_falls_back():
    for junk in ('lunchtime', 'abc', '::', '7', '0700', 'DROP TABLE users',
                 '07:00:00', '7.30', '<script>', 'null'):
        assert norm(junk) == '07:00', junk


def test_empty_and_none_fall_back():
    assert norm('') == '07:00'
    assert norm(None) == '07:00'
    assert norm('   ') == '07:00'


def test_non_string_input_does_not_raise():
    """A validator that throws inside a settings POST is a 500 on her save."""
    assert norm(700) == '07:00'
    assert norm(['07:00']) == '07:00'
    assert norm({'a': 1}) == '07:00'


# ---------------- 12-hour input ----------------

def test_twelve_hour_pm_becomes_evening():
    """Reading '7:00 PM' as 07:00 would move her digest half a day."""
    assert norm('7:00 PM') == '19:00'
    assert norm('7:00pm') == '19:00'
    assert norm('7 PM') == '19:00'
    assert norm('7:30 p.m.') == '19:30'


def test_twelve_hour_am_stays_morning():
    assert norm('7:00 AM') == '07:00'
    assert norm('7:00am') == '07:00'


def test_noon_and_midnight():
    assert norm('12:00 PM') == '12:00'
    assert norm('12:00 AM') == '00:00'
    assert norm('12:30 AM') == '00:30'


def test_thirteen_pm_is_not_a_time():
    assert norm('13:00 PM') == '07:00'


# ---------------- the comma pair must survive ----------------

def test_a_twice_daily_pair_is_not_collapsed():
    """Collapsing this to '07:00' is the live bug: the scheduler then derives
    the second send as hour+8, turning 7 AM / 7 PM into 7 AM / 3 PM."""
    assert norm('07:00,19:00') == '07:00,19:00'


def test_pair_with_spaces_around_the_comma():
    assert norm('07:00, 19:00') == '07:00,19:00'


def test_pair_is_normalized_part_by_part():
    assert norm('7:00,7:00 PM') == '07:00,19:00'


def test_pair_order_is_preserved():
    assert norm('19:00,07:00') == '19:00,07:00'


def test_identical_pair_collapses_to_one_send():
    """Two twins would schedule the same digest twice."""
    assert norm('07:00,07:00') == '07:00'


def test_pair_keeps_the_half_that_parses():
    assert norm('07:00,garbage') == '07:00'
    assert norm('garbage,19:00') == '19:00'


def test_fully_junk_pair_falls_back():
    assert norm('a,b') == '07:00'


# ---------------- the fallback is her current time ----------------

def test_junk_falls_back_to_her_stored_time_not_to_seven():
    """Resetting her to 07:00 because a form posted junk is itself the silent
    reschedule this whole session is about."""
    assert norm('lunchtime', fallback='19:00') == '19:00'
    assert norm('', fallback='06:15') == '06:15'


def test_fallback_preserves_a_pair():
    assert norm('nonsense', fallback='07:00,19:00') == '07:00,19:00'


def test_a_corrupt_fallback_lands_on_the_default():
    assert norm('junk', fallback='also junk') == '07:00'
    assert norm('junk', fallback=None) == '07:00'


def test_fallback_is_itself_normalized():
    assert norm('junk', fallback='7:00 PM') == '19:00'


# ---------------- the output is always schedulable ----------------

def test_every_output_parses_the_way_the_scheduler_parses_it():
    candidates = ['07:00', '6:15', '', None, 'junk', '24:00', '7:00 PM',
                  '07:00,19:00', '   ', 700, '07:60', '0700', '12:00 AM',
                  'DROP TABLE users', '07:00,garbage', ['x']]
    for c in candidates:
        result = norm(c)
        for part in result.split(','):
            hour, minute = map(int, part.split(':'))   # scheduler.py
            assert 0 <= hour <= 23 and 0 <= minute <= 59
            assert len(part) == 5
