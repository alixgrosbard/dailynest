"""Out-of-season guard (date_sanity).

Samantha R. / Dalton: once the Sunday Blast finally flowed in, the parser
stamped a whole-year school calendar onto a single date — so "Presidents'
Day", "Lunar New Year", and "No DOE Bus Service During Winter Break" all
landed in JUNE. This guard flags an event whose title names a fixed-season
holiday/break that can't fall in the event's month, so it can be routed to
the recoverable hidden footer instead of cluttering the digest. Deliberately
high-precision: only a small list of unambiguous fixed-season names.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from date_sanity import out_of_season, apply_out_of_season_guard


def test_presidents_day_in_june_is_out_of_season():
    assert out_of_season("School Closed for Presidents' Day", "2026-06-07") is True


def test_winter_break_in_june_is_out_of_season():
    assert out_of_season("No DOE Bus Service During Winter Break", "2026-06-07 09:00") is True


def test_lunar_new_year_in_june_is_out_of_season():
    assert out_of_season("Lunar New Year Celebration", "2026-06-07") is True


def test_presidents_day_in_february_is_fine():
    assert out_of_season("Presidents' Day - No School", "2026-02-16") is False


def test_winter_break_in_december_is_fine():
    assert out_of_season("Winter Break begins", "2026-12-22") is False


def test_non_seasonal_title_is_never_flagged():
    assert out_of_season("FP Arch Day - 2nd Grade Dismissal", "2026-06-07") is False
    assert out_of_season("Pop Up Concert #3 sign-up deadline", "2026-06-07") is False


def test_missing_or_unparseable_date_is_conservative():
    # No date -> can't judge -> not flagged (don't drop on uncertainty).
    assert out_of_season("Presidents' Day", "") is False
    assert out_of_season("Presidents' Day", None) is False
    assert out_of_season("Presidents' Day", "sometime") is False


def test_guard_splits_kept_and_filtered():
    items = [
        {"title": "School Closed for Presidents' Day and Lunar New Year", "date": "2026-06-07"},
        {"title": "Last Day of After-School", "date": "2026-06-07"},
        {"title": "Winter Break begins", "date": "2026-12-22"},  # in-season, kept
    ]
    kept, filtered = apply_out_of_season_guard(items, date_field='date', item_kind='event')
    kept_titles = [i["title"] for i in kept]
    filt_titles = [i["title"] for i in filtered]
    assert "School Closed for Presidents' Day and Lunar New Year" in filt_titles
    assert "Last Day of After-School" in kept_titles
    assert "Winter Break begins" in kept_titles
    assert filtered[0]["_filter_reason"] == "out_of_season"


def test_guard_actions_use_task_field_and_start_time_fallback():
    items = [{"task": "Sign up before Winter Break", "start_time": "2026-06-07"}]
    kept, filtered = apply_out_of_season_guard(items, date_field='deadline', item_kind='action')
    assert [i["task"] for i in filtered] == ["Sign up before Winter Break"]


def test_empty_input_is_noop():
    assert apply_out_of_season_guard([], item_kind='event') == ([], [])
    assert apply_out_of_season_guard(None, item_kind='event') == ([], [])
