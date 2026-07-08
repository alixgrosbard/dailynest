"""FIX 2 (host-planning strip) + FIX 4 (duplicate-sentence dedup).

description_hygiene.dedup_repeated_sentences is pure-additive-safe (runs with no
flag); strip_host_planning is gated on CONTENT_QUALITY_FIXES in the caller but
the function itself is deterministic and tested directly here.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from description_hygiene import dedup_repeated_sentences, strip_host_planning


# ---------------- FIX 4: dedup_repeated_sentences ----------------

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


# ---------------- FIX 2: strip_host_planning ----------------

class TestStripHostPlanning:
    def test_guest_count_dropped(self):
        s = ("Birthday party at the trampoline park. "
             "25 guests attending.")
        out = strip_host_planning(s)
        assert "25 guests attending" not in out
        assert "Birthday party at the trampoline park." in out

    def test_guests_invited_dropped(self):
        assert strip_host_planning("30 guests invited.") == ''

    def test_rsvp_tally_dropped(self):
        s = "Please RSVP by Friday. 18 have RSVP'd."
        out = strip_host_planning(s)
        assert "18 have RSVP" not in out
        assert "Please RSVP by Friday." in out

    def test_we_are_expecting_dropped(self):
        s = "Pizza party in the gym. We are expecting 30 guests."
        out = strip_host_planning(s)
        assert "expecting 30" not in out
        assert "Pizza party in the gym." in out

    def test_expecting_about_variant_dropped(self):
        assert strip_host_planning("We're expecting about 25 guests.") == ''

    def test_headcount_colon_dropped(self):
        assert strip_host_planning("Headcount: 40.") == ''

    def test_legitimate_bring_n_items_kept(self):
        s = "Bring 2 snacks to share and a water bottle."
        assert strip_host_planning(s) == s

    def test_actionable_arrive_by_kept(self):
        s = "Arrive by 3pm. Drop-off is at the side entrance."
        assert strip_host_planning(s) == s

    def test_chaperones_needed_kept(self):
        # Names a count but is a real ask of the recipient, not a host tally.
        s = "2 chaperones needed from each family for the field trip."
        assert strip_host_planning(s) == s

    def test_no_match_is_byte_identical(self):
        s = "Field day is Friday. Wear the class color."
        assert strip_host_planning(s) == s

    def test_empty_and_none_safe(self):
        assert strip_host_planning('') == ''
        assert strip_host_planning(None) is None

    def test_mixed_keeps_action_drops_tally(self):
        s = ("Bring a signed permission slip. "
             "22 kids attending. "
             "Drop-off at 8am.")
        out = strip_host_planning(s)
        assert "22 kids attending" not in out
        assert "Bring a signed permission slip." in out
        assert "Drop-off at 8am." in out
