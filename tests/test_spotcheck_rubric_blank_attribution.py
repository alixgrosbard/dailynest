"""The nightly QA grader must not flag blank attribution as a defect.

Founder, 2026-07-31, re: the nightly spot-check email: "still flags problems
with no solution, causing me anxiety." One of that night's "new" findings
was beckykatzdavis's fencing-camp item having "no child's name attached, so
there's no way to tell which kid this belongs to."

Traced live: that row is stale data from 2026-06-08 whose stored label was
"Family" -- a wrong claim (it asserted the fencing camp was a whole-household
event). The render-time fix shipped 2026-07-29 correctly demotes that to a
blank pill, per the founder's own standing decision: blank beats a guessed
label. Re-rendering her digest fresh confirmed the row IS blank today.

So the finding wasn't describing a bug. It was the grader flagging CORRECT,
decided behavior as a problem, because the rubric's only guidance on missing
attribution was "labelled Family when it's clearly one kid's" -- nothing told
it that a blank pill is the intended outcome, not a defect. Every night this
stays unfixed, every deliberately-blank item in the fleet is a false "problem
worth a look" inflating the count Alix reads first thing in the morning.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_spotcheck import RUBRIC  # noqa: E402


class TestRubricNowExcusesDeliberatelyBlankAttribution:
    def test_rubric_states_blank_is_not_a_defect(self):
        low = RUBRIC.lower()
        assert 'not a defect' in low or 'blank' in low

    def test_rubric_explains_it_is_a_decided_policy(self):
        low = RUBRIC.lower()
        assert 'deliberately' in low or 'decided policy' in low

    def test_rubric_still_allows_flagging_a_real_dropped_name(self):
        # The carve-out must not blanket-suppress every missing-name
        # finding -- an item that DOES name a specific kid in its own text,
        # but shows no label, is still a real bug and must stay flaggable.
        low = RUBRIC.lower()
        assert 'own text actually names' in low or 'own text names' in low


class TestRubricGainsAContradictionCategory:
    """A second, related class from the same night: two claims about the
    same item disagreeing with each other (a task saying a deadline "has
    already passed" beside a date that is still in the future). Distinct
    from the existing "Missing dates" rule, which is about a date
    disappearing, not two dates disagreeing."""

    def test_contradiction_category_exists(self):
        low = RUBRIC.lower()
        assert 'contradicting itself' in low or 'contradict' in low

    def test_distinguished_from_missing_dates(self):
        # Both categories must coexist and be distinguishable, not merged
        # into one vaguer rule.
        assert 'Missing dates' in RUBRIC
        assert ('Contradicting itself' in RUBRIC
               or 'contradicting itself' in RUBRIC.lower())


class TestExistingCoverageUnaffected:
    """The prior rubric content survives -- this is an addition, not a
    rewrite that could silently drop coverage for a class already caught."""

    def test_all_nine_original_categories_still_present(self):
        for marker in (
            'Wrong kid', 'Wrong balance', 'Wrong section', 'Garbled output',
            'Missing dates', 'Lost context', 'Embarrassing leakage',
            'Mismatch', 'Voice',
        ):
            assert marker in RUBRIC

    def test_json_output_contract_unchanged(self):
        assert '{"findings": []}' in RUBRIC
        assert '"severity": "low|medium|high"' in RUBRIC
