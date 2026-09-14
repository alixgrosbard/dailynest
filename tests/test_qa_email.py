"""
Tests for build_qa_report — the plain-text founder email.

Design constraints (busy, non-technical reader):
- NEW/unrecognized findings sit ABOVE known ones ("look here first").
- Camp coverage is its own block; "no camp on file" is a single aggregate count.
- Findings are severity-ordered and volume-capped so it stays scannable.
- Clean days produce a review-summary subject (no wall of text).
- A cost line is always present; the engineer-facing promotion note is separate.
"""

from digest_qa_checks import Finding
from digest_qa import build_qa_report


def _rev(user, item_count, findings):
    return {"user": user, "item_count": item_count, "findings": findings}


def _f(message, severity="medium", bucket="known", layer="review", user="u@e.com"):
    return Finding(check_id="x", layer=layer, severity=severity,
                   message=message, user=user, bucket=bucket)


USAGE = {"input_tokens": 40000, "output_tokens": 6000}


class TestBuildQaReport:
    def test_all_clear_day_is_a_one_liner(self):
        # The verdict stays short while the full evidence remains under
        # DETAILS.
        subject, body = build_qa_report(
            "2026-06-06", reviewed=[_rev("a@e.com", 5, []), _rev("b@e.com", 3, [])],
            coverage_findings=[], kids_without_camp_count=0, token_usage=USAGE)
        assert subject == "Digest check: review summary"
        assert "Checked: 2 recent digests." in body
        verdict = body.split("DETAILS", 1)[0]
        assert len(verdict) <= 550  # concise, with the safety context intact

    def test_novel_section_appears_above_known(self):
        reviewed = [_rev("becky@e.com", 9, [
            _f("Wednesday row is blank in Spirit Week", "high", bucket="novel"),
            _f("Ramapo brings have no camp label", "high", bucket="known"),
        ])]
        subject, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE)
        assert "Wednesday row is blank" in body
        assert "Ramapo brings" in body
        assert body.index("Wednesday row is blank") < body.index("Ramapo brings")

    def test_camp_coverage_block_and_no_camp_count(self):
        cov = [Finding("camp_coverage_missing", "coverage", "high",
                       "Jack is signed up for \"Ramapo\" but no emails came through",
                       user="alix@e.com")]
        subject, body = build_qa_report(
            "2026-06-06", reviewed=[_rev("alix@e.com", 4, [])],
            coverage_findings=cov, kids_without_camp_count=3, token_usage=USAGE)
        assert "camp" in body.lower()
        assert "Jack" in body
        assert "3" in body  # the aggregate no-camp count

    def test_findings_are_severity_ordered(self):
        reviewed = [_rev("u@e.com", 9, [
            _f("low thing", "low", bucket="known"),
            _f("high thing", "high", bucket="known"),
        ])]
        _, body = build_qa_report("2026-06-06", reviewed, [], 0, USAGE)
        assert body.index("high thing") < body.index("low thing")

    def test_volume_cap_collapses_overflow(self):
        many = [_f(f"known issue number {i}", "low", bucket="known") for i in range(20)]
        reviewed = [_rev("u@e.com", 30, many)]
        _, body = build_qa_report("2026-06-06", reviewed, [], 0, USAGE)
        assert "more" in body.lower()  # "+N more" signpost
        assert body.count("known issue number") < 20  # not all 20 dumped

    def test_recall_one_liner_rides_in_when_misses_present(self):
        # PROACTIVE RECALL one-liner: "recall: N likely-missed emails,
        # M camps with no mail" so it's monitored daily.
        recall = {"likely_missed": 4, "camps_no_mail": 2}
        _, body = build_qa_report(
            "2026-06-06", reviewed=[_rev("a@e.com", 5, [])],
            coverage_findings=[], kids_without_camp_count=0,
            token_usage=USAGE, recall_summary=recall)
        assert "recall" in body.lower()
        assert "4" in body and "2" in body

    def test_recall_one_liner_silent_when_nothing_missed(self):
        recall = {"likely_missed": 0, "camps_no_mail": 0}
        subject, body = build_qa_report(
            "2026-06-06", reviewed=[_rev("a@e.com", 5, [])],
            coverage_findings=[], kids_without_camp_count=0,
            token_usage=USAGE, recall_summary=recall)
        # A clean recall does not force the email to send / show a recall line.
        assert subject == "Digest check: review summary"
        assert "recall:" not in body.lower()

    def test_footer_is_plain_no_engineer_jargon(self):
        _, body = build_qa_report("2026-06-06",
                                  reviewed=[_rev("u@e.com", 9, [_f("x", bucket="novel")])],
                                  coverage_findings=[], kids_without_camp_count=0,
                                  token_usage=USAGE)
        assert "$" in body                       # friendly cost stays
        assert "claude-sonnet-4-6" not in body   # model name is engineer noise
        assert "k in" not in body and "tokens" not in body  # no token counts
        assert "maintainer" not in body.lower()  # engineer note removed from her view

    def test_leads_with_most_important_item(self):
        reviewed = [_rev("becky@e.com", 9, [
            _f("a low-severity nitpick", "low", bucket="known"),
            _f("the digest is getting cut off", "high", bucket="known"),
        ])]
        _, body = build_qa_report("2026-06-06", reviewed, [], 0, USAGE)
        assert "Top flag to check" in body
        # The high-severity item leads, above the section lists.
        assert body.index("Top flag to check") < body.index("a low-severity nitpick")
        assert "cut off" in body[:body.index("a low-severity nitpick")]

    def test_scale_reassurance_line_present(self):
        _, body = build_qa_report("2026-06-06",
                                  reviewed=[_rev("u@e.com", 9, [_f("x", bucket="novel")])],
                                  coverage_findings=[], kids_without_camp_count=0,
                                  token_usage=USAGE)
        assert "Sampling rotates across active recipients" in body
        assert "bounded sample" in body

    def test_findings_day_subject_is_not_all_clear(self):
        subject, _ = build_qa_report(
            "2026-06-06",
            reviewed=[_rev("u@e.com", 9, [_f("a fresh problem", bucket="novel")])],
            coverage_findings=[], kids_without_camp_count=0, token_usage=USAGE)
        assert "all clear" not in subject.lower()


class TestQualityTopline:
    """Pre-send alert metrics are reported without calling them content quality."""

    GATE = {"sent": 5, "alerted": 2, "held": 2, "released": 1}

    def test_topline_math_on_findings_day(self):
        reviewed = [_rev("u@e.com", 9, [_f("a fresh problem", bucket="novel")])]
        _, body = build_qa_report(
            "2026-06-12", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE,
            gate_stats=self.GATE)
        assert ("Pre-send checks: 3 of 5 sent digests had no automated alert "
                "yesterday; 2 held, 1 released.") in body

    def test_topline_present_on_all_clear_day(self):
        # The certification ("this line reads 100% for a stretch") must be
        # visible on clean days too, whenever the email goes out.
        _, body = build_qa_report(
            "2026-06-12", reviewed=[_rev("a@e.com", 5, [])],
            coverage_findings=[], kids_without_camp_count=0,
            token_usage=USAGE, gate_stats=self.GATE)
        assert "Pre-send checks:" in body

    def test_no_gate_stats_no_topline(self):
        _, body = build_qa_report(
            "2026-06-12",
            reviewed=[_rev("u@e.com", 9, [_f("a problem", bucket="novel")])],
            coverage_findings=[], kids_without_camp_count=0,
            token_usage=USAGE)
        assert "Pre-send checks" not in body

    def test_clean_never_negative_when_alerts_exceed_sends(self):
        # alerted markers can outnumber history rows on a weird day (e.g.
        # exempt-account alert with the send later failing) — clamp at 0.
        _, body = build_qa_report(
            "2026-06-12", reviewed=[],
            coverage_findings=[], kids_without_camp_count=0,
            token_usage=USAGE,
            gate_stats={"sent": 1, "alerted": 3, "held": 0, "released": 0})
        assert "Pre-send checks: 0 of 1" in body
