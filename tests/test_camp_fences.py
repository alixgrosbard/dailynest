"""Camp fences must not silently drop a real camp milestone (2026-06-07).

Allison's "New Camper Orientation" (June 20) was extracted then dropped by the
family-noise guard, because two camp checks both fail on the word "Camp-ER":
  - activity_normalize._CAMP_WORD = \\bcamps?\\b doesn't match "Camper".
  - family_filters passes an EMPTY subject to _looks_like_camp, discarding the
    "Things to Know About Camp" signal.
Both are tightened here. The promo exclusion + camp+milestone conjunction keep it
safe (a "Camper sale" can't sneak a keep).
"""
from activity_normalize import is_camp_title


def test_camper_orientation_is_a_camp_title():
    assert is_camp_title("New Camper Orientation") is True


def test_camp_word_still_matches_plain_camp():
    assert is_camp_title("Camp Opens Monday") is True
    assert is_camp_title("East Hampton Camp Ends Friday") is True


def test_camper_marketing_is_not_kept():
    # 'camper' + commerce, no operational milestone -> still excluded.
    assert is_camp_title("Camper gear sale this weekend") is False
    assert is_camp_title("Camper sign-ups now open") is False  # 'open' (bare) is not a milestone


def test_non_camp_title_unaffected():
    assert is_camp_title("Spring concert at 6pm") is False
    assert is_camp_title("PTA meeting") is False
