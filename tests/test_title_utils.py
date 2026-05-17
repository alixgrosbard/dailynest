"""Tests for title_utils — the pure helpers that strip "Name -- " from
event titles. Used at write-time inside database.add_pending_event AND
at render-time inside digest_sender._v2_strip_kid_prefix; the helper
is the single source of truth so the two callers can't drift.

Every case here is a real or near-real title from prod (mostly Rachel
Senio's 2026-05 data). Don't tighten the regex without first adding a
test that justifies the tightening.
"""

import pytest

from title_utils import (
    strip_known_name_prefix,
    strip_generic_label_prefix,
    clean_event_title,
)


class TestStripKnownNamePrefix:
    def test_simple_name_prefix(self):
        out, matched = strip_known_name_prefix(
            "Emmie -- Pre-K Picnic", ["Emmie"]
        )
        assert out == "Pre-K Picnic"
        assert matched == "Emmie"

    def test_pre_k_hyphen_must_not_be_eaten_as_separator(self):
        # Regression: under the IGNORECASE-only regex without the
        # case-sensitive (?-i:[A-Z]) guard on intermediate tokens, the
        # \S+ inside the {0,N} group could backtrack to leave the
        # hyphen in "Pre-K" as the separator, stripping to "K Picnic".
        out, matched = strip_known_name_prefix(
            "Emmie -- Pre-K Picnic", ["Emmie"]
        )
        assert out == "Pre-K Picnic"

    def test_multi_word_name_prefix(self):
        out, matched = strip_known_name_prefix(
            "Emmie Senio -- Field Day Dismissal", ["Emmie"]
        )
        assert out == "Field Day Dismissal"
        assert matched == "Emmie"

    def test_matches_via_roster_when_attribution_is_wrong(self):
        # Rachel's "Myla -- Field Day & Family Picnic" was filed under
        # kid_name=Emmie. Passing both kids as candidates lets the
        # helper still strip "Myla -- " even when caller's primary
        # candidate doesn't match.
        out, matched = strip_known_name_prefix(
            "Myla -- Field Day & Family Picnic",
            ["Emmie", "Myla"],
        )
        assert out == "Field Day & Family Picnic"
        assert matched == "Myla"

    def test_word_boundary_protects_similar_name(self):
        out, matched = strip_known_name_prefix(
            "Emmietta -- Birthday", ["Emmie"]
        )
        assert out == "Emmietta -- Birthday"
        assert matched is None

    def test_possessive_form(self):
        out, matched = strip_known_name_prefix(
            "Emmie's -- recital", ["Emmie"]
        )
        assert out == "recital"
        assert matched == "Emmie"

    def test_no_separator_passes_through(self):
        out, matched = strip_known_name_prefix(
            "Emmie went to the playground", ["Emmie"]
        )
        assert out == "Emmie went to the playground"
        assert matched is None

    def test_lowercase_words_do_not_count_as_name_tokens(self):
        # The intermediate-token requirement is (?-i:[A-Z]), so a
        # lowercase mid-sentence dash can't trick the regex into
        # eating content words.
        title = "Emmie went to the - playground"
        out, matched = strip_known_name_prefix(title, ["Emmie"])
        assert out == title
        assert matched is None

    def test_token_cap_at_four(self):
        # {0,4} allows "Mary Jane Watson Smith --" to strip. Real
        # names rarely exceed 4 tokens.
        out, matched = strip_known_name_prefix(
            "Emmie Marie Beth Catherine -- recital", ["Emmie"]
        )
        assert out == "recital"
        assert matched == "Emmie"

    def test_first_token_candidate_matches_full_name_title(self):
        # Roster might store first tokens too. "Emmie" candidate
        # matches "Emmie Senio --" title via the multi-word group.
        out, matched = strip_known_name_prefix(
            "Emmie Senio -- Concert", ["Emmie"]
        )
        assert out == "Concert"

    def test_skips_empty_and_none_candidates(self):
        out, matched = strip_known_name_prefix(
            "Emmie -- Picnic", ["", None, "Emmie"]
        )
        assert out == "Picnic"
        assert matched == "Emmie"

    def test_returns_unchanged_when_no_candidates(self):
        out, matched = strip_known_name_prefix("Emmie -- Picnic", [])
        assert out == "Emmie -- Picnic"
        assert matched is None

    def test_handles_em_dash_and_en_dash_and_colon(self):
        for sep in (" — ", " – ", " : ", "-", " - "):
            title = f"Emmie{sep}Recital"
            out, _ = strip_known_name_prefix(title, ["Emmie"])
            assert out == "Recital", f"failed on separator {sep!r}"


class TestStripGenericLabelPrefix:
    def test_strips_family_prefix(self):
        out, label = strip_generic_label_prefix("Family -- Closing Assembly")
        assert out == "Closing Assembly"
        assert label == "family"

    def test_strips_unknown_prefix(self):
        out, label = strip_generic_label_prefix("Unknown -- Event")
        assert out == "Event"
        assert label == "unknown"

    def test_case_insensitive(self):
        out, label = strip_generic_label_prefix("FAMILY -- Picnic")
        assert out == "Picnic"
        assert label == "family"

    def test_passes_through_family_bbq(self):
        # No separator → must not strip just "Family"
        out, label = strip_generic_label_prefix("Family BBQ")
        assert out == "Family BBQ"
        assert label is None

    def test_passes_through_unrelated_title(self):
        out, label = strip_generic_label_prefix("Pre-K Picnic")
        assert out == "Pre-K Picnic"
        assert label is None


class TestCleanEventTitle:
    def test_strips_name_then_generic_in_sequence(self):
        # Unlikely but possible: "Emmie -- Family -- party"
        out, matched_name, matched_generic = clean_event_title(
            "Emmie -- Family -- party", ["Emmie"]
        )
        assert out == "party"
        assert matched_name == "Emmie"
        assert matched_generic == "family"

    def test_strips_only_name_when_no_generic(self):
        out, matched_name, matched_generic = clean_event_title(
            "Emmie -- Pre-K Picnic", ["Emmie"]
        )
        assert out == "Pre-K Picnic"
        assert matched_name == "Emmie"
        assert matched_generic is None

    def test_strips_only_generic_when_no_name_match(self):
        out, matched_name, matched_generic = clean_event_title(
            "Family -- Closing Assembly", ["Emmie", "Myla"]
        )
        assert out == "Closing Assembly"
        assert matched_name is None
        assert matched_generic == "family"

    def test_passes_through_when_neither_matches(self):
        out, matched_name, matched_generic = clean_event_title(
            "Pre-K Picnic", ["Emmie"]
        )
        assert out == "Pre-K Picnic"
        assert matched_name is None
        assert matched_generic is None
