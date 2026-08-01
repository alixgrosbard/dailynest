"""The nightly QA email's repair-queue sentence must distinguish backlog
growth from a stuck, chronic subset.

Founder, 2026-07-31: "the spot check email still flags problems with no
solution, causing me anxiety." One concrete instance: "287 repairs are
still waiting. The oldest has waited 12 days." That single sentence answers
"how big is the pile" but not the question that actually matters: is this
GROWING (a real, worsening problem) or is it the SAME known backlog sitting
still (worth a look, not a crisis)?

stats['repeat_count'] (items seen 3+ nights running) already existed --
digest_qa.py computed it and showed it in the technical detail line further
down the email -- but the plain-English headline sentence, the one a
worried reader actually reads first, never mentioned it. This surfaces it
there too, so the headline itself splits "moving through the normal queue"
from "actually stuck," which is closer to an answer than a bare count.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_qa import _plain_repair_sentence, build_qa_report  # noqa: E402


class TestRepeatContextAppendedWhenPresent:
    def test_founder_anchor_numbers(self):
        stats = {'open_count': 287, 'oldest_days': 12,
                 'oldest_since': '2026-07-18', 'repeat_count': 6,
                 'lookback_days': 14}
        out = _plain_repair_sentence(stats)
        assert '287 repairs are still waiting.' in out
        assert 'The oldest has waited 12 days.' in out
        assert '6 of those have been open 3 or more nights running.' in out
        assert 'still moving through the normal queue' in out

    def test_singular_repeat_count_grammar(self):
        stats = {'open_count': 5, 'oldest_days': 2,
                 'oldest_since': '2026-07-29', 'repeat_count': 1,
                 'lookback_days': 14}
        out = _plain_repair_sentence(stats)
        # "1 of those" reads fine either way; just confirm it renders and
        # doesn't crash on the singular count.
        assert '1 of those have been open 3 or more nights running.' in out


class TestNoRepeatsRendersExactlyAsBefore:
    """The common case (a fresh queue, no chronic repeats) must be
    byte-identical to the pre-existing sentence -- confirmed against the
    exact fixture another session's test already pins."""

    def test_zero_repeat_count_omits_the_new_clause(self):
        stats = {'open_count': 2, 'oldest_days': 3,
                 'oldest_since': '2026-07-20', 'repeat_count': 0,
                 'lookback_days': 14}
        out = _plain_repair_sentence(stats)
        assert out == "2 repairs are still waiting. The oldest has waited 3 days."
        assert 'nights running' not in out

    def test_existing_full_report_fixture_still_matches(self):
        # Same fixture as tests/test_qa_repair_queue.py's
        # test_report_renders_repair_line_in_both_branches -- confirms my
        # change doesn't regress the exact string that test pins.
        stats = {'open_count': 2, 'oldest_days': 3,
                 'oldest_since': '2026-07-20', 'repeat_count': 0,
                 'lookback_days': 14}
        _, body = build_qa_report('2026-07-29', [], [], 0,
                                  {'input_tokens': 0, 'output_tokens': 0},
                                  repair_stats=stats)
        assert '2 repairs are still waiting' in body
        assert 'nights running' not in body


class TestEmptyAndMissingStats:
    def test_no_stats_returns_none(self):
        assert _plain_repair_sentence(None) is None

    def test_empty_queue_unaffected(self):
        stats = {'open_count': 0, 'oldest_days': None, 'oldest_since': None,
                 'repeat_count': 0, 'lookback_days': 14}
        assert _plain_repair_sentence(stats) == "No repairs waiting."
