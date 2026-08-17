"""swap_invented_name_in_title — undo a fabricated kid name in a title/task.

When the grade-level veto (or the admin sweep) moves an item from kid A to kid B
because A's name was PROVEN absent from the source, the title still carries the
invented name ("Gather Spencer's 3K documents") — a Julian pill over a Spencer
title is the Charles/Luca visible contradiction. This helper swaps the invented
possessive/name token A -> B (case-preserving, whole-word), or strips it to
neutral wording when a mechanical swap would be ambiguous.
"""
import attribution_rules as ar


swap = ar.swap_invented_name_in_title


# ---- clean swap ----

def test_possessive_swap():
    assert swap("Gather Spencer's 3K registration documents", "Spencer",
                "Julian") == "Gather Julian's 3K registration documents"


def test_bare_name_swap():
    assert swap("3K packet for Spencer", "Spencer", "Julian") == \
        "3K packet for Julian"


def test_case_preserving_upper():
    assert swap("SPENCER'S 3K FORM", "Spencer", "Julian") == "JULIAN'S 3K FORM"


def test_case_preserving_title():
    # Already title-cased -> stays title-cased.
    assert swap("Spencer's form", "spencer", "julian") == "Julian's form"


def test_curly_apostrophe_possessive():
    assert swap("Complete Spencer’s packet", "Spencer", "Julian") == \
        "Complete Julian’s packet"


def test_two_occurrences_both_swapped():
    # 2 occurrences is still a clean swap (all are the same invented name).
    assert swap("Spencer's form and Spencer's card", "Spencer", "Julian") == \
        "Julian's form and Julian's card"


# ---- neutral strip on ambiguity ----

def test_three_occurrences_strip_to_neutral():
    out = swap("Spencer's Spencer's Spencer 3K", "Spencer", "Julian")
    assert "Spencer" not in out
    assert "Julian" not in out  # neutral: no new name asserted
    assert "3K" in out


def test_quoted_name_strips_to_neutral():
    out = swap('Complete "Spencer\'s" 3K packet', "Spencer", "Julian")
    assert "Spencer" not in out
    assert "Julian" not in out


def test_neutral_strip_leaves_readable_the_phrase():
    # Single possessive, but forced neutral via 3+ — the possessive becomes "the".
    out = swap("Spencer's Spencer's Spencer's 3K registration packet",
               "Spencer", "Julian")
    assert out.startswith("the 3K registration packet") or "3K registration packet" in out
    assert "Spencer" not in out


# ---- no-op cases ----

def test_name_absent_returns_original():
    t = "Gather the 3K registration documents"
    assert swap(t, "Spencer", "Julian") == t


def test_empty_inputs_return_original():
    assert swap("", "Spencer", "Julian") == ""
    assert swap("x", "", "Julian") == "x"
    assert swap("x", "Spencer", "") == "x"


def test_does_not_touch_other_names():
    # Only the from-name is swapped; a different registered name is left alone.
    assert swap("Mason and Spencer's 3K", "Spencer", "Julian") == \
        "Mason and Julian's 3K"


def test_word_boundary_no_partial_match():
    # 'Spencer' must not match inside 'Spencers' or 'Spencerville'.
    assert swap("Spencerville school fair", "Spencer", "Julian") == \
        "Spencerville school fair"


# ---- honorific / place names (St. John the Divine) ----

def test_does_not_paste_kid_over_saint_church_name():
    # tyrrellandmichael 2026-08-17: grade-level veto moved John -> Caroline
    # and the whole-word swap turned the cathedral into "St. Caroline".
    t = "St. John the Divine"
    assert swap(t, "John", "Caroline") == t


def test_does_not_swap_saint_without_period():
    t = "Concert at Saint John the Divine"
    assert swap(t, "John", "Caroline") == t


def test_does_not_swap_st_johns_cathedral_possessive():
    t = "Evensong at St. John's Cathedral"
    assert swap(t, "John", "Caroline") == t


def test_swaps_kid_possessive_but_keeps_church_name():
    # Invented "John's" is the kid; "St. John" is the place.
    assert swap("John's 3rd Grade concert at St. John the Divine",
                "John", "Caroline") == \
        "Caroline's 3rd Grade concert at St. John the Divine"


def test_does_not_swap_ms_honorific():
    t = "Ms. John conference Thursday"
    assert swap(t, "John", "Caroline") == t


def test_camp_title_rewrite_skips_saint_place_name():
    assert ar._rewrite_camp_title(
        "Picnic at St. John the Divine", "John", "John & Caroline") is None
