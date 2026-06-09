"""Permanent guard for the bare-weekday date fix (the Sarah Shugar '1S Update' miss).

A class email sent Thursday saying "on Monday, do X" must resolve "Monday" to the
actual next Monday — not leave it undated (which renders nowhere). date_reader only
handled "this/next/coming Monday" before; bare "Monday" returned no date.
"""

import datetime
import date_reader


def test_bare_weekday_resolves_to_next_occurrence():
    thu = datetime.date(2026, 6, 4)  # a Thursday
    assert date_reader.to_iso("please send the form back on Monday", anchor=thu) == "2026-06-08"


def test_bare_weekday_is_same_day_when_anchor_is_that_day():
    mon = datetime.date(2026, 6, 8)  # a Monday
    assert date_reader.to_iso("reminder for Monday", anchor=mon) == "2026-06-08"


def test_next_weekday_still_jumps_a_full_week():
    thu = datetime.date(2026, 6, 4)
    assert date_reader.to_iso("next Friday", anchor=thu) == "2026-06-12"


def test_plain_text_stays_undated():
    assert date_reader.to_iso("just a normal sentence, no date here",
                              anchor=datetime.date(2026, 6, 4)) is None
