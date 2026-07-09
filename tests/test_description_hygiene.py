"""FIX 4 — duplicate-sentence dedup.

description_hygiene.dedup_repeated_sentences is pure-additive-safe (runs with no
flag): it can only remove an EXACT normalized repeated sentence.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from description_hygiene import (
    dedup_repeated_sentences,
    suppress_sentences_present_in,
)


class TestDedupRepeatedSentences:
    def test_exact_repeat_deduped(self):
        s = ("Bring necessary documents if new patient or have updates. "
             "Bring necessary documents if new patient or have updates.")
        out = dedup_repeated_sentences(s)
        assert out == "Bring necessary documents if new patient or have updates."

    def test_real_audiology_shape_with_lead_sentence(self):
        # A distinct lead sentence + the repeated instruction twice.
        s = ("Audiology appointment on July 14 at 9am. "
             "Bring necessary documents if new patient or have updates. "
             "Bring necessary documents if new patient or have updates.")
        out = dedup_repeated_sentences(s)
        assert out.count("Bring necessary documents") == 1
        assert "Audiology appointment on July 14 at 9am." in out

    def test_distinct_sentences_kept(self):
        s = ("Bring a signed permission slip. "
             "Bring a packed lunch and water bottle.")
        out = dedup_repeated_sentences(s)
        assert out == s  # byte-identical: no repeat

    def test_no_repeat_is_byte_identical(self):
        s = "One single sentence with no repeats at all."
        assert dedup_repeated_sentences(s) == s

    def test_case_and_whitespace_insensitive_repeat(self):
        s = "Please RSVP by Friday.  please rsvp by friday."
        out = dedup_repeated_sentences(s)
        assert out == "Please RSVP by Friday."

    def test_trailing_punctuation_variance_still_deduped(self):
        s = "Register online. Register online"
        out = dedup_repeated_sentences(s)
        # Both normalize equal; first occurrence (with period) is kept.
        assert out == "Register online."

    def test_empty_and_none_safe(self):
        assert dedup_repeated_sentences('') == ''
        assert dedup_repeated_sentences(None) is None

    def test_non_string_returned_unchanged(self):
        assert dedup_repeated_sentences(42) == 42

    def test_triple_repeat_collapses_to_one(self):
        s = "Wear closed-toe shoes. Wear closed-toe shoes. Wear closed-toe shoes."
        out = dedup_repeated_sentences(s)
        assert out.count("Wear closed-toe shoes") == 1


class TestSuppressSentencesPresentIn:
    """CASE 1 (2026-07-08): cross-field near-repeat kill. A sentence rendered in
    the why-subtitle must not render again inside the folded description line,
    even when it differs by a trivial trailing variant."""

    # anne.s.bruder's real audiology row: the why-subtitle and the folded
    # location block carried the same instruction, differing only in the tail
    # ("have updates" vs "have updated info") — a NEAR repeat across two fields.
    WHY = "Bring necessary documents if new patient or have updates."
    FOLDED = (
        "Location: West Side, 620 Columbus Avenue, 2nd Floor, New York, NY 10024. "
        "Arrive 15 minutes early to complete paperwork. "
        "Bring necessary documents if new patient or have updated info. "
        "Copays, co-insurance, deductibles, and balances due at time of appointment. "
        "If seeing an allergist, avoid antihistamines for 5 days before visit; "
        "allergy testing may take up to 90 minutes."
    )

    def test_audiology_cross_field_near_repeat_removed(self):
        out = suppress_sentences_present_in(self.FOLDED, [self.WHY])
        assert "Bring necessary documents" not in out
        # Distinct sentences on the same line are all kept.
        assert "Location: West Side" in out
        assert "Arrive 15 minutes early" in out
        assert "antihistamines" in out
        assert "allergy testing" in out

    def test_exact_cross_field_repeat_removed(self):
        why = "Please RSVP by Friday."
        folded = "Please RSVP by Friday. Doors open at 6pm."
        out = suppress_sentences_present_in(folded, [why])
        assert out == "Doors open at 6pm."

    def test_unrelated_sentences_untouched(self):
        why = "Bring a permission slip for the museum trip."
        folded = "Bring a swimsuit and towel for swim day. Pack a lunch."
        out = suppress_sentences_present_in(folded, [why])
        # Shares the leading word "Bring" but diverges immediately — not a repeat.
        assert out == folded

    def test_would_empty_keeps_original(self):
        why = "Bring necessary documents if new patient or have updates."
        folded = "Bring necessary documents if new patient or have updated info."
        out = suppress_sentences_present_in(folded, [why])
        # Removing the only sentence would blank the field; keep it instead.
        assert out == folded

    def test_no_others_is_identity(self):
        s = "Bring necessary documents if new patient."
        assert suppress_sentences_present_in(s, []) == s
        assert suppress_sentences_present_in(s, None) == s

    def test_empty_and_none_safe(self):
        assert suppress_sentences_present_in('', ["x"]) == ''
        assert suppress_sentences_present_in(None, ["x"]) is None

    def test_non_string_returned_unchanged(self):
        assert suppress_sentences_present_in(42, ["x"]) == 42

    def test_short_generic_fragment_not_over_matched(self):
        # A short (<=3 token) sentence must match EXACTLY, so a generic fragment
        # in the why can't wipe a longer folded sentence that merely contains it.
        why = "Bring gear."
        folded = "Bring gear for the whole team and a labeled water bottle."
        out = suppress_sentences_present_in(folded, [why])
        assert out == folded
