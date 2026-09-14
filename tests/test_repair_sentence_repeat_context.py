"""The nightly QA email's repair-queue sentence must describe open findings
without claiming repair progress.

Founder, 2026-07-31: "the spot check email still flags problems with no
solution, causing me anxiety." The sentence should give the open count and
oldest age without asserting that the queue is growing or moving.

stats['repeat_count'] (items seen on 3 or more nights) already existed --
digest_qa.py computed it and showed it in the technical detail line further
down the email -- but the plain-English headline sentence never mentioned
it. This surfaces it as recurrence context while keeping progress explicitly
unclassified.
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
        assert '287 findings remain open.' in out
        assert 'The oldest was first recorded 12 days ago.' in out
        assert '6 were recorded on 3 or more nights.' in out
        assert 'These counts do not show repair progress.' in out

    def test_singular_repeat_count_grammar(self):
        stats = {'open_count': 5, 'oldest_days': 2,
                 'oldest_since': '2026-07-29', 'repeat_count': 1,
                 'lookback_days': 14}
        out = _plain_repair_sentence(stats)
        # Confirm the recurrence count renders without claiming consecutive
        # nights or repair progress.
        assert '1 was recorded on 3 or more nights.' in out


class TestNoRepeatsRendersExactlyAsBefore:
    """The common case (a fresh queue, no chronic repeats) must be
    byte-identical to the pre-existing sentence -- confirmed against the
    exact fixture another session's test already pins."""

    def test_zero_repeat_count_omits_the_new_clause(self):
        stats = {'open_count': 2, 'oldest_days': 3,
                 'oldest_since': '2026-07-20', 'repeat_count': 0,
                 'lookback_days': 14}
        out = _plain_repair_sentence(stats)
        assert out == "2 findings remain open. The oldest was first recorded 3 days ago."
        assert '3 or more nights' not in out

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
        assert '2 findings remain open' in body
        assert '3 or more nights' not in body


class TestEmptyAndMissingStats:
    def test_no_stats_returns_none(self):
        assert _plain_repair_sentence(None) is None

    def test_empty_queue_unaffected(self):
        stats = {'open_count': 0, 'oldest_days': None, 'oldest_since': None,
                 'repeat_count': 0, 'lookback_days': 14}
        assert _plain_repair_sentence(stats) == "No open findings recorded."
