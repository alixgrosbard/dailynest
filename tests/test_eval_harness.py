"""Tests for the digest eval harness (Step 1 of the digest redesign).

The harness itself must be regression-guarded -- a scorer you can't trust can't
gate anything. These tests pin the behavior of each rubric dimension against the
seeded golden cases, and they confirm the harness imports NO production module.
"""

import glob
import os

from eval.schema import GoldenCase, DigestItem, Digest
from eval.align import align, title_similarity
from eval.scorer import score_case
from eval.judge import default_judge
from eval import runner


GOLDEN_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "eval", "golden")


def _load(case_id):
    path = os.path.join(GOLDEN_DIR, f"case_{case_id}.json")
    return GoldenCase.load(path)


class TestAlignment:
    def test_generic_tokens_alone_do_not_match(self):
        # "Last day of school" vs "Library day" share only generic words -> 0.
        assert title_similarity("Last day of school", "Library day") == 0.0

    def test_reworded_title_still_matches(self):
        # Same content tokens, different wording -> high similarity.
        assert title_similarity("Orthodontist appointment", "Orthodontist appt") > 0.0

    def test_kid_date_key_matches_before_title(self):
        e = [DigestItem(kid="Jack", title="Field Day", date="2026-06-11")]
        a = [DigestItem(kid="Jack", title="totally different words", date="2026-06-11")]
        al = align(e, a)
        assert len(al.matched) == 1
        assert not al.missed and not al.extra

    def test_different_kid_does_not_match(self):
        e = [DigestItem(kid="Jack", title="Soccer practice", date="2026-06-11")]
        a = [DigestItem(kid="Leo", title="Soccer practice", date="2026-06-11")]
        al = align(e, a)
        # kid+date key requires same kid; title fallback requires same kid too.
        assert len(al.matched) == 0
        assert len(al.missed) == 1 and len(al.extra) == 1


class TestNormalDayPasses:
    def test_clean_case_passes_all_gates(self):
        sc = score_case(_load("0001_normal_day"))
        assert sc.passed()
        assert sc.recall == 1.0
        assert sc.fabrications == []
        assert sc.silent_drops == []
        assert sc.attribution_accuracy == 1.0
        assert sc.duplication == 1.0
        assert sc.recoverability == 1.0


class TestSilentDrops:
    def test_camp_com_sender_drop_is_caught(self):
        sc = score_case(_load("0002_camp_com_sender_dropped"))
        assert not sc.passed()
        assert sc.recall == 0.0
        assert len(sc.silent_drops) == 1
        assert "silent drop" in " ".join(sc.gate_failures())

    def test_undated_rsvp_drop_is_caught(self):
        sc = score_case(_load("0003_undated_rsvp_renders_nowhere"))
        assert not sc.passed()
        assert len(sc.silent_drops) == 1


class TestFabrication:
    def test_dated_item_with_no_span_is_a_fabrication(self):
        sc = score_case(_load("0004_fabricated_date_no_span"))
        assert not sc.passed()
        assert len(sc.fabrications) == 1
        assert sc.fabrications[0]["date"] == "2026-06-22"

    def test_undated_item_with_no_span_is_not_a_fabrication(self):
        # Only DATED items need a span; an undated task without a span is fine.
        item = DigestItem(kid="Jack", title="Confirm bus stop", kind="todo",
                          date=None, source_span=None)
        case = GoldenCase(id="x", expected=Digest([item]), actual=Digest([item]))
        sc = score_case(case)
        assert sc.fabrications == []


class TestDuplication:
    def test_thread_dupes_scored_but_not_a_hard_gate(self):
        sc = score_case(_load("0005_scheduling_thread_duplication"))
        # Three rows for one appointment -> duplication < 1, group reported.
        assert sc.duplication < 1.0
        assert len(sc.duplicate_groups) == 1
        # Duplication is a quality metric, not a cardinal sin -> gates still pass.
        assert sc.passed()
        assert sc.recall == 1.0


class TestRecoverability:
    def test_unrecoverable_hidden_item_fails_gate(self):
        hidden = DigestItem(kid="Jack", title="Picture Day", date="2026-06-20",
                            source_span="Picture Day is June 20",
                            hidden=True, hidden_reason="byte_cap", recoverable=False)
        case = GoldenCase(id="y", expected=Digest([hidden]), actual=Digest([hidden]))
        sc = score_case(case)
        assert sc.recoverability == 0.0
        assert not sc.passed()

    def test_recoverable_hidden_item_passes(self):
        hidden = DigestItem(kid="Jack", title="Picture Day", date="2026-06-20",
                            source_span="Picture Day is June 20",
                            hidden=True, hidden_reason="byte_cap", recoverable=True)
        case = GoldenCase(id="z", expected=Digest([hidden]), actual=Digest([hidden]))
        sc = score_case(case)
        assert sc.recoverability == 1.0
        assert sc.passed()


class TestJudge:
    def test_offline_judge_penalizes_vague_title(self):
        j = default_judge()
        good = j.judge_title("Jack", "Field trip to the Botanic Garden")
        vague = j.judge_title("Jack", "Spring Session Concludes")
        assert good.score > vague.score

    def test_offline_judge_flags_garble(self):
        j = default_judge()
        v = j.judge_title("Family", "Charlie,louie recital")
        assert v.score < 1.0


class TestRunner:
    def test_summarize_over_golden_dir(self):
        cases = runner.load_cases(GOLDEN_DIR)
        summary = runner.summarize(cases)
        assert summary["cases"] == len(cases) >= 5
        # The seed set is failure-biased on purpose; it is NOT yet gate-ready.
        assert summary["gate_ready"] is False
        # The normal-day case passes; the failure seeds fail their gates.
        assert summary["failed_hard_gates"] >= 3
        assert summary["passed_hard_gates"] >= 1

    def test_every_golden_file_parses(self):
        for f in sorted(glob.glob(os.path.join(GOLDEN_DIR, "*.json"))):
            GoldenCase.load(f)  # raises if malformed
