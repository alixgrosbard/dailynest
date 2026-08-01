"""A sender's own stale urgency claim must not contradict our own date.

Founder spot-check 2026-07-31, two independent families (anne.s.bruder,
heather.n.soffer). Both got an item that read, verbatim from the digest:

    "Complete ... Seizure Action Plan Form for Sam ... next action date
     has already passed" ... Wed, Aug 5

Aug 5 was five days in the future when this shipped. The contradiction
alarms a parent for no reason, or worse, teaches them to ignore the NEXT
time this phrase appears next to a deadline that really has passed.

Root cause, found live: both items came from Magnus Health's automated
portal reminder emails, which stamp "next action date has (already)
passed" onto their own notification regardless of the actual deadline in
that email. The parser copied the sender's boilerplate into the title
verbatim, right beside our own correctly-computed future date. Two
different senders' claims about the same date can't both be right; ours
is the one actually grounded in the digest's logic, so the sender's
contradicting phrase is stripped as noise.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_sender import DigestSender  # noqa: E402

_CLEAN = DigestSender._v2_sanitize_title


class TestFounderAnchors:
    """The exact strings observed live, from two different families."""

    def test_anne_s_bruder_seizure_plan_item(self):
        out = _CLEAN(
            "Upload physician-signed Seizure Action Plan Form for Sam to "
            "Magnus Health, next action date has already passed")
        assert 'passed' not in out.lower()
        assert 'overdue' not in out.lower()
        assert out == ("Upload physician-signed Seizure Action Plan Form "
                       "for Sam to Magnus Health")

    def test_heather_soffer_charles_item_with_overdue_tag(self):
        out = _CLEAN(
            "Log into Magnus Health and review/update the Vital Health "
            "Record for Charles (next action date has passed, overdue)")
        assert 'passed' not in out.lower()
        assert 'overdue' not in out.lower()
        assert out == ("Log into Magnus Health and review/update the "
                       "Vital Health Record for Charles")

    def test_heather_soffer_luca_item(self):
        out = _CLEAN(
            "Log into Magnus Health and update Vital Health Record for "
            "Luca, next action date has already passed")
        assert out == ("Log into Magnus Health and update Vital Health "
                       "Record for Luca")


class TestNoDanglingPunctuation:
    def test_no_trailing_comma_left_behind(self):
        out = _CLEAN("Do the thing, next action date has already passed")
        assert not out.endswith(',')
        assert out == "Do the thing"

    def test_no_orphan_parenthesis_left_behind(self):
        out = _CLEAN("Do the thing (next action date has passed, overdue)")
        assert '(' not in out
        assert ')' not in out


class TestLegitimateProseIsUntouched:
    """Only the specific sender-boilerplate construction is matched -- a
    title that happens to mention a passed date in ordinary language must
    render unchanged."""

    def test_ordinary_past_tense_sentence_survives(self):
        out = _CLEAN("The registration deadline passed last week")
        assert out == "The registration deadline passed last week"

    def test_word_overdue_alone_survives(self):
        out = _CLEAN("Library book is overdue")
        assert out == "Library book is overdue"

    def test_unrelated_title_is_untouched(self):
        out = _CLEAN("Field trip permission slip due Friday")
        assert out == "Field trip permission slip due Friday"


class TestCaseInsensitive:
    def test_matches_regardless_of_case(self):
        out = _CLEAN("Do the thing, NEXT ACTION DATE HAS ALREADY PASSED")
        assert 'passed' not in out.lower()
