"""The scoreboard must be able to see emails we threw away.

Found 2026-07-26 while running the fleet scoreboard. The grader is only ever
shown `kid_emails`, which is fetch_full(captured_ids) -- the emails the
scanner decided to KEEP. Everything it dropped never reaches the grader, and
`scanner_dropped` is a reported count that never enters hit_rate_v2.

So the headline number answers "of the mail we kept, how much did we extract
correctly?" and cannot answer "did we throw away a school email?" On
bettyojones that night: 200 emails in window, 34 captured, 166 dropped, and
the score saw none of the 166. A scanner that dropped everything except one
easy email would post a perfect hit rate.

The capture audit grades a deterministic sample of the dropped pile with the
SAME grader and reports what was lost, alongside the existing metric rather
than folded into it.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sim_september as sim  # noqa: E402


class TestStrideSample:
    def test_returns_everything_when_under_the_cap(self):
        assert sim._stride_sample([1, 2, 3], 40) == [1, 2, 3]

    def test_caps_at_k(self):
        assert len(sim._stride_sample(list(range(500)), 40)) == 40

    def test_is_deterministic(self):
        a = sim._stride_sample(list(range(500)), 40)
        b = sim._stride_sample(list(range(500)), 40)
        assert a == b

    def test_spans_the_whole_range_not_just_the_start(self):
        # Clustering at one end would sample only early September.
        out = sim._stride_sample(list(range(1000)), 10)
        assert out[0] < 100 and out[-1] > 800

    def test_no_duplicates(self):
        out = sim._stride_sample(list(range(97)), 40)
        assert len(out) == len(set(out))

    def test_degenerate_inputs(self):
        assert sim._stride_sample([], 10) == []
        assert sim._stride_sample([1, 2, 3], 0) == []
        assert sim._stride_sample([1, 2, 3], -1) == []


class TestAuditIsReportedNotFoldedIn:
    """hit_rate_v2 must keep its exact meaning. The audit is a companion
    number, so a session reading the report cannot mistake one for the
    other, and last week's number stays comparable to this week's."""

    def _src(self):
        here = os.path.dirname(os.path.abspath(__file__))
        return open(os.path.join(here, '..', 'sim_september.py')).read()

    def test_audit_is_attached_to_summary_after_aggregate(self):
        src = self._src()
        assert "summary['capture_audit'] = capture_audit" in src

    def test_aggregate_signature_unchanged(self):
        src = self._src()
        assert 'def _aggregate(graded_emails, scanner_verdicts):' in src

    def test_audit_grades_only_dropped_emails(self):
        src = self._src()
        assert "v.get('verdict') == 'dropped'" in src

    def test_audit_passes_empty_extraction_to_the_grader(self):
        # The grader must score what SHOULD have been found, against nothing.
        src = self._src()
        assert "'extracted': {'events': [], 'action_items': []}" in src

    def test_audit_uses_the_same_independent_grader_model(self):
        src = self._src()
        assert 'grade_batch(chunk, grader_model)' in src

    def test_extrapolation_is_labelled_an_estimate(self):
        src = self._src()
        assert "'estimated_dropped_emails_with_items'" in src

    def test_audit_is_fail_open(self):
        src = self._src()
        assert 'capture audit skipped (non-fatal)' in src
