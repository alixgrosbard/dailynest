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
