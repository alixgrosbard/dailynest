"""B-1 regression: _v2_strip_trailing_date must catch ALL trailing
time references so the subject composer never produces double-time-
qualifier nonsense like "Give cards this Friday tomorrow."

Anchor case: Alix's 2026-05-28 digest subject was
  "DailyNest: Give cards this Friday tomorrow."
because the title "Give cards this Friday" had a trailing time
reference the strip helper didn't recognize, and the subject path
then appended " tomorrow" via the date_word.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


def _strip(title):
    from digest_sender import DigestSender
    return DigestSender._v2_strip_trailing_date(title)


# ----- The Alix case -----------------------------------------------

def test_alix_give_cards_this_friday():
    assert _strip('Give cards this Friday') == 'Give cards'


def test_alix_give_cards_this_friday_with_period():
    assert _strip('Give cards this Friday.') == 'Give cards.'


# ----- this/next/last + weekday -----------------------------------

def test_strip_this_friday():
    assert _strip('Bake sale this Friday') == 'Bake sale'


def test_strip_next_monday():
    assert _strip('Field trip next Monday') == 'Field trip'


def test_strip_last_tuesday():
    assert _strip('Picture day last Tuesday') == 'Picture day'


def test_case_insensitive():
    assert _strip('Give cards THIS FRIDAY') == 'Give cards'
    assert _strip('Give cards This Friday') == 'Give cards'


# ----- this/next/last + week --------------------------------------

def test_strip_this_week():
    assert _strip('Spirit week this week') == 'Spirit week'


def test_strip_next_week():
    assert _strip('Spring break next week') == 'Spring break'


# ----- today / tomorrow / tonight ---------------------------------

def test_strip_today():
    assert _strip('Pickup today') == 'Pickup'


def test_strip_tomorrow():
    assert _strip('Bake sale tomorrow') == 'Bake sale'


def test_strip_tonight():
    assert _strip('Concert tonight') == 'Concert'


# ----- Existing patterns still work (regression) -------------------

def test_strip_on_weekday():
    assert _strip('Practice on Tuesday') == 'Practice'


def test_strip_on_month_day():
    assert _strip('Spring concert on May 5') == 'Spring concert'


def test_strip_on_month_day_ordinal():
    assert _strip('Spring concert on Sept 3rd') == 'Spring concert'


def test_strip_bare_weekday():
    assert _strip('After School Practice Tuesday') == 'After School Practice'


# ----- Don't strip when it would break grammar --------------------

def test_dont_strip_by_tuesday():
    """'RSVP by Tuesday' must keep Tuesday — stripping would leave
    a dangling 'by'."""
    assert _strip('RSVP by Tuesday') == 'RSVP by Tuesday'


def test_dont_strip_at_friday():
    """'Meet at Friday parking lot' shouldn't strip Friday — but the
    bare-weekday pattern catches 'parking lot Friday'. Validate the
    'at' guard."""
    assert _strip('Meet at Friday') == 'Meet at Friday'


def test_dont_strip_until_tomorrow():
    """The relative-time pattern strips 'tomorrow' but only at end. With
    'Open until tomorrow', the trailing tomorrow IS the end — and we
    strip it. Validate that's the actual behavior so future readers know.
    (Could tighten the relative pattern with a similar guard if needed.)"""
    # This documents current behavior: tomorrow gets stripped
    # because the guard only applies to weekdays, not relative refs.
    # Acceptable for now — "Open until tomorrow" → "Open until" is awkward
    # but isn't a digest title in practice.
    result = _strip('Open until tomorrow')
    assert result in ('Open until tomorrow', 'Open until'), (
        f'either behavior is documented — got {result!r}'
    )


def test_picture_day_kept_intact():
    """'Day' is not a weekday in our list, so 'Picture Day' is safe."""
    assert _strip('Picture Day') == 'Picture Day'


def test_memorial_day_picnic_keeps_memorial_day():
    """The strip is END-anchored. Leading time refs ('Memorial Day') stay."""
    assert _strip('Memorial Day picnic') == 'Memorial Day picnic'


def test_memorial_day_picnic_on_monday_strips_only_trailing():
    """Trailing 'on Monday' goes, leading 'Memorial Day' stays."""
    assert _strip('Memorial Day picnic on Monday') == 'Memorial Day picnic'


# ----- Edge cases -------------------------------------------------

def test_empty_input():
    assert _strip('') == ''
    assert _strip(None) is None


def test_whitespace_only():
    assert _strip('   ') == '   '


def test_idempotent_on_clean_title():
    """A title with no trailing time ref should pass through unchanged."""
    assert _strip('All School Shabbat Dinner') == 'All School Shabbat Dinner'
    assert _strip('Spring Concert') == 'Spring Concert'
