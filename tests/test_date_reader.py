"""Tests for date_reader.py — the general 'read all kinds of dates' layer.

The parser previously only reliably read month-name dates ("June 4"), and
dropped everything else (numeric "6/4", relative "this Thursday", ranges)
to a dateless action or skipped it. This is the executable spec for reading
dates the way a person does — generous about FORMAT, strict about never
inventing a date that isn't there.

Anchor convention: most cases anchor to Monday 2026-06-01 (the email's own
received date). Bare/relative dates resolve against that anchor.
"""
import datetime
import pytest

from date_reader import to_iso, find_first_date, parse_range

ANCHOR = datetime.date(2026, 6, 1)  # Monday


# ----------------------------------------------------------------------------
# to_iso: normalize a single date expression to 'YYYY-MM-DD' (+ ' HH:MM')
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    # ISO passthrough
    ("2026-06-04", "2026-06-04"),
    ("2026-06-04 17:00", "2026-06-04 17:00"),
    # Month-name
    ("June 4, 2026", "2026-06-04"),
    ("June 4", "2026-06-04"),
    ("June 4th", "2026-06-04"),
    ("Jun 4", "2026-06-04"),
    ("4 June 2026", "2026-06-04"),
    # Numeric M/D[/Y]
    ("6/4/2026", "2026-06-04"),
    ("6/4/26", "2026-06-04"),
    ("06/04/2026", "2026-06-04"),
    ("6-4-2026", "2026-06-04"),
    ("6/4", "2026-06-04"),
    # Weekday + date
    ("Thursday, June 4", "2026-06-04"),
    ("Thu 6/4", "2026-06-04"),
    ("this Thursday 6/4", "2026-06-04"),   # Russell's reminder
])
def test_to_iso_absolute_formats(text, expected):
    assert to_iso(text, anchor=ANCHOR) == expected


@pytest.mark.parametrize("text,expected", [
    ("today", "2026-06-01"),
    ("tomorrow", "2026-06-02"),
    ("this Thursday", "2026-06-04"),
    ("next Monday", "2026-06-08"),
    ("this weekend", "2026-06-06"),   # Saturday
])
def test_to_iso_relative_anchored(text, expected):
    assert to_iso(text, anchor=ANCHOR) == expected


@pytest.mark.parametrize("text,expected", [
    ("Thursday 6/4 at 5:00pm", "2026-06-04 17:00"),
    ("June 7 1:30PM", "2026-06-07 13:30"),
    ("June 4 at noon", "2026-06-04 12:00"),
])
def test_to_iso_with_time(text, expected):
    assert to_iso(text, anchor=ANCHOR) == expected


@pytest.mark.parametrize("text", [
    "25% off",
    "this summer",
    "Room 204",
    "see you soon",
    "BOGO sitewide",
    "",
    None,
])
def test_to_iso_never_invents(text):
    """The one strict rule: no resolvable date -> None, never a guess."""
    assert to_iso(text, anchor=ANCHOR) is None


def test_to_iso_year_inference_rolls_forward():
    """A bare M/D near year-end resolves to NEXT year, not a past date."""
    dec_anchor = datetime.date(2026, 12, 20)
    assert to_iso("1/5", anchor=dec_anchor) == "2027-01-05"


# ----------------------------------------------------------------------------
# find_first_date: scan free body text for the first real date (the backstop)
# ----------------------------------------------------------------------------
def test_find_first_date_russell_reminder():
    body = ("We are looking forward to celebrating Russell's 7th Birthday this "
            "Thursday 6/4! ... pick up your child ... at 5:00pm.")
    got = find_first_date(body, anchor=ANCHOR)
    assert got is not None
    assert got["date"] == "2026-06-04"
    # 5:00pm is a far-away pickup time in a later clause — must NOT bind here.
    assert got["time"] is None


def test_time_not_stapled_across_a_sentence():
    got = find_first_date("Drop-off 6/13. Pickup at 5pm.", anchor=ANCHOR)
    assert got["date"] == "2026-06-13"
    assert got["time"] is None


def test_time_binds_when_tight():
    got = find_first_date("The birthday party is June 13 at 2pm", anchor=ANCHOR)
    assert got["date"] == "2026-06-13"
    assert got["time"] == "14:00"


def test_downstream_date_does_not_steal_following_time():
    # June 10 must stay timeless; the 2pm belongs to June 13's sentence.
    got = find_first_date("Open house June 10. The party is June 13 at 2pm.", anchor=ANCHOR)
    assert got["date"] == "2026-06-10"
    assert got["time"] is None


def test_find_first_date_celina_plain():
    body = "Celina's 4th Birthday Party Sunday, June 7 1:30PM - 3:30PM EDT Chelsea Piers"
    got = find_first_date(body, anchor=ANCHOR)
    assert got is not None
    assert got["date"] == "2026-06-07"
    assert got["time"] == "13:30"


def test_find_first_date_none_when_no_date():
    body = "Please click the link below to open your invitation and RSVP."
    assert find_first_date(body, anchor=ANCHOR) is None


def test_find_first_date_ignores_promo_percentages():
    body = "Summer sale! 25% off sitewide. Use code SUMMER."
    assert find_first_date(body, anchor=ANCHOR) is None


# ----------------------------------------------------------------------------
# parse_range: camp sessions and other start–end ranges
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("text,start,end", [
    ("July 1–August 15", "2026-07-01", "2026-08-15"),
    ("July 1 - August 15, 2026", "2026-07-01", "2026-08-15"),
    ("Session 2: June 22–July 3", "2026-06-22", "2026-07-03"),
    ("June 7 to 9", "2026-06-07", "2026-06-09"),
    ("6/7-6/9", "2026-06-07", "2026-06-09"),
])
def test_parse_range(text, start, end):
    got = parse_range(text, anchor=ANCHOR)
    assert got is not None
    assert got == (start, end)


def test_parse_range_none_for_single_date():
    assert parse_range("June 7", anchor=ANCHOR) is None


@pytest.mark.parametrize("text", [
    "1/2 off everything",
    "Apt 4/2",
    "Order #6/4 confirmed",
    "8/10 kids confirmed",
    "Suite 12/5",
])
def test_find_first_date_skips_non_date_numerics(text):
    # Unit/order numbers and ratios/counts must not become event dates.
    assert find_first_date(text, anchor=ANCHOR) is None
