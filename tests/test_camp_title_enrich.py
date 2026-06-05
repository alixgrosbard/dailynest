"""Part 3 (2026-06-05): put the camp's NAME in a bare theme-day title so a parent
with kids at multiple camps knows which camp it's for.
"World Cup Jersey Day" -> "Hampton Country Day World Cup Jersey Day".
Render-time only; never touches non-camp rows or rows that already name the camp.
"""
from activity_normalize import enrich_camp_title as e


def test_prefixes_camp_name_for_bare_theme_day():
    assert e("World Cup Jersey Day", "Hampton Country Day Camp <fun@hamptoncountrydaycamp.com>") \
        == "Hampton Country Day World Cup Jersey Day"
    assert e("Water Day (Week 3)", "Ramapo Country Day Camp <office@ramapocamp.com>") \
        == "Ramapo Country Day Water Day (Week 3)"


def test_skips_when_title_already_names_the_camp():
    # distinctive token already present -> no double-naming
    assert e("Ramapo Spirit Day", "Ramapo Country Day Camp <office@ramapocamp.com>") \
        == "Ramapo Spirit Day"
    assert e("Ramapo Country Day Camp", "Ramapo Country Day Camp <office@ramapocamp.com>") \
        == "Ramapo Country Day Camp"
    assert e("Camp Vega luggage pickup", "Camp Vega <mayu@campvega.com>") \
        == "Camp Vega luggage pickup"


def test_non_camp_sender_unchanged():
    # school sender -> not a camp name -> never prefixed
    assert e("Submit transportation form", "PS 9 Parents <news@ps9school.org>") \
        == "Submit transportation form"
    # camp by TITLE but the sender display has no camp NAME -> no clean label -> unchanged
    assert e("Flag Football Summer Camp", "Ayah Harfouch <dash@dashplatform.com>") \
        == "Flag Football Summer Camp"


def test_strips_only_trailing_camp_word():
    # 'Camp' (leading) is kept; only a TRAILING 'Camp' is stripped from the label
    assert e("Welcome Day", "Mohawk Day Camp via CampSite <services@mail.campsite.com>") \
        == "Mohawk Day Welcome Day"


def test_empty_and_missing_safe():
    assert e("", "Hampton Country Day Camp <fun@x.com>") == ""
    assert e("Some Day", "") == "Some Day"
    assert e("Some Day", None) == "Some Day"
