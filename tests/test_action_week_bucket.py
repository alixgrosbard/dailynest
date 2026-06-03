"""_v2_action_bucket: which section a to-do belongs in, by deadline.

Live bug (2026-06-02, two users): far-future to-dos (Charlie/Eddie "Complete
Magnus Health forms", deadline Jun 30) rendered in "This Week" ABOVE the
"Coming Up" events dated Jun 8 -- a chronological inversion. Root: the v3
"this week" action bucket was `deadline > tomorrow` with no end-of-week bound,
so a Jun-30 to-do fell into This Week. This helper bounds it: anything past
end-of-week is 'later' and routes into Coming Up (sorted with the events),
never above nearer items.
"""
from digest_sender import DigestSender

B = DigestSender._v2_action_bucket
TODAY, TOM, EOW = '2026-06-02', '2026-06-03', '2026-06-08'


def test_today():
    assert B('2026-06-02', TODAY, TOM, EOW) == 'today'


def test_tomorrow():
    assert B('2026-06-03', TODAY, TOM, EOW) == 'tomorrow'


def test_this_week():
    assert B('2026-06-05', TODAY, TOM, EOW) == 'this_week'


def test_end_of_week_inclusive():
    assert B('2026-06-08', TODAY, TOM, EOW) == 'this_week'


def test_far_future_is_later():
    # The exact bug: a Jun-30 deadline must NOT be 'this_week'.
    assert B('2026-06-30', TODAY, TOM, EOW) == 'later'
    assert B('2026-08-07', TODAY, TOM, EOW) == 'later'


def test_just_past_eow_is_later():
    assert B('2026-06-09', TODAY, TOM, EOW) == 'later'


def test_undated():
    assert B('', TODAY, TOM, EOW) == 'undated'
    assert B(None, TODAY, TOM, EOW) == 'undated'


def test_datetime_string_truncates():
    assert B('2026-06-30 14:00', TODAY, TOM, EOW) == 'later'
