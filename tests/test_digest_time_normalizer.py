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

from digest_schedule import is_same_time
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
        for snap in (False, True):
            result = norm(c, half_hour=snap)
            for part in result.split(','):
                hour, minute = map(int, part.split(':'))   # scheduler.py
                assert 0 <= hour <= 23 and 0 <= minute <= 59
                assert len(part) == 5


# ---------------- half hours only ----------------
#
# Founder 2026-07-31. We don't deliver minute precision: the cron fires, then we
# scan the inbox and run the model, so the email lands several minutes after the
# chosen time. Offering 7:03 claims an accuracy we don't have. step="1800" on
# the input constrains the native picker, but that is a client hint and a
# crafted POST ignores it, so the rule has to hold here too.

def test_half_hour_is_off_by_default():
    """Off by default so it can never touch a stored value by accident."""
    assert norm('07:12') == '07:12'


def test_a_choice_snaps_to_the_hour_or_half_hour():
    assert norm('07:12', half_hour=True) == '07:00'
    assert norm('07:20', half_hour=True) == '07:30'
    assert norm('07:40', half_hour=True) == '07:30'
    assert norm('07:50', half_hour=True) == '08:00'


def test_values_already_on_the_grid_are_untouched():
    for t in ('00:00', '06:30', '07:00', '12:30', '19:00', '23:30'):
        assert norm(t, half_hour=True) == t


def test_ties_round_down_deliberately():
    """:15 and :45 go DOWN. The scan-and-model latency already pushes actual
    arrival later than the time she picked, so rounding up compounds a delay
    she can't see. Earlier is harmless; later can mean she reads about the
    jersey after drop-off."""
    assert norm('07:15', half_hour=True) == '07:00'
    assert norm('07:45', half_hour=True) == '07:30'
    assert norm('00:15', half_hour=True) == '00:00'


def test_the_end_of_the_day_clamps_instead_of_wrapping():
    """Rounding 23:50 up would land on 00:00, a different DAY, not a nudge."""
    assert norm('23:50', half_hour=True) == '23:30'
    assert norm('23:59', half_hour=True) == '23:30'
    assert norm('23:45', half_hour=True) == '23:30'


def test_start_of_day_rounds_normally():
    assert norm('00:10', half_hour=True) == '00:00'
    assert norm('00:20', half_hour=True) == '00:30'


def test_snapping_never_leaves_the_valid_range():
    for hour in range(24):
        for minute in range(60):
            out = norm(f'{hour:02d}:{minute:02d}', half_hour=True)
            h, m = map(int, out.split(':'))
            assert 0 <= h <= 23
            assert m in (0, 30)


def test_snapping_never_moves_her_more_than_fifteen_minutes():
    for hour in range(23):          # the 23:xx clamp has its own test
        for minute in range(60):
            before = hour * 60 + minute
            h, m = map(int, norm(f'{hour:02d}:{minute:02d}',
                                 half_hour=True).split(':'))
            assert abs((h * 60 + m) - before) <= 15


def test_twelve_hour_input_snaps_too():
    assert norm('7:12 PM', half_hour=True) == '19:00'


def test_a_pair_snaps_part_by_part():
    assert norm('07:12,19:20', half_hour=True) == '07:00,19:30'


def test_a_pair_that_snaps_onto_itself_collapses():
    """07:05 and 07:12 both land on 07:00; two twins would send twice.

    Note 07:20 does NOT collide with 07:05 -- it rounds UP to 07:30. Snapping
    only merges times that were already inside the same half hour."""
    assert norm('07:05,07:12', half_hour=True) == '07:00'
    assert norm('07:05,07:20', half_hour=True) == '07:00,07:30'


def test_the_fallback_is_never_snapped():
    """Her stored 07:12 must survive junk being posted -- snapping the fallback
    would move her time on a save she never made."""
    assert norm('garbage', fallback='07:12', half_hour=True) == '07:12'
    assert norm('', fallback='07:12', half_hour=True) == '07:12'


# ---------------- did she actually change it ----------------

def test_same_time_recognises_an_untouched_field():
    assert is_same_time('07:12', '07:12') is True
    assert is_same_time('07:00,19:00', '07:00,19:00') is True


def test_same_time_compares_times_not_strings():
    """A stored '7:12' renders back as '07:12'. That is still untouched."""
    assert is_same_time('07:12', '7:12') is True
    assert is_same_time(' 07:12 ', '07:12') is True


def test_same_time_sees_a_real_edit():
    assert is_same_time('07:30', '07:12') is False
    assert is_same_time('07:00', '07:00,19:00') is False


def test_same_time_never_raises():
    for a, b in ((None, '07:00'), ('07:00', None), (123, '07:00'),
                 ({}, []), ('', '07:00')):
        assert is_same_time(a, b) in (True, False)
