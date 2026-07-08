"""FIX 4 — duplicate-sentence dedup.

description_hygiene.dedup_repeated_sentences is pure-additive-safe (runs with no
flag): it can only remove an EXACT normalized repeated sentence.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from description_hygiene import dedup_repeated_sentences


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
