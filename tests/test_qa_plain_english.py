"""ELI5 rewrite of the nightly Digest Spot-Check email (2026-07-29).

The founder asked, in plain terms, whether the nightly QA email itself
followed the "explain like I'm 5" bar the digest tries to hit for parents.
It didn't: it opened with engineer vocabulary ("Quality pass rate: X of Y
digests sent clean yesterday; H held (strict), R released") and a bare
admin URL, with the plain-language summary buried or absent. This adds a
short plain-English headline that opens EVERY email (both branches) before
any technical line, and an overdue-repair escalation that promotes a stale
repair queue into the subject itself so a lapsed fixing habit (like the one
that let ~Jul 22-29 findings pile up unworked) can't hide in a body nobody
opens.
"""
from digest_qa_checks import Finding
from digest_qa import build_qa_report, OVERDUE_REPAIR_DAYS


def _rev(user, item_count, findings):
    return {"user": user, "item_count": item_count, "findings": findings}


def _f(message, severity="medium", bucket="known", layer="review", user="u@e.com"):
    return Finding(check_id="x", layer=layer, severity=severity,
                   message=message, user=user, bucket=bucket)


USAGE = {"input_tokens": 40000, "output_tokens": 6000}


def _repair_stats(open_count, oldest_days):
    return {'open_count': open_count, 'oldest_days': oldest_days,
            'oldest_since': '2026-07-20', 'repeat_count': 0,
            'lookback_days': 14}


class TestPlainEnglishHeadline:
    def test_all_clear_headline_says_everything_in_one_sentence(self):
        _, body = build_qa_report(
            "2026-06-06", reviewed=[_rev("a@e.com", 5, []), _rev("b@e.com", 3, [])],
            coverage_findings=[], kids_without_camp_count=0, token_usage=USAGE)
        first_content_line = [ln for ln in body.splitlines() if ln][1]
        assert "checked 2 digest" in first_content_line
        assert "Everything looked right" in first_content_line

    def test_findings_day_headline_leads_before_technical_lines(self):
        reviewed = [_rev("becky@e.com", 9, [
            _f("Wednesday row is blank", "high", bucket="novel"),
        ])]
        _, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE,
            gate_stats={"sent": 5, "alerted": 2, "held": 2, "released": 1})
        headline_idx = body.index("We checked")
        topline_idx = body.index("Quality pass rate")
        assert headline_idx < topline_idx
        assert "1 new problem" in body

    def test_headline_names_stale_accounts_in_plain_words(self):
        reviewed = [_rev("a@e.com", 5, [])]
        stale = [{"user": "heather@e.com", "last_sent": "May 29"},
                 {"user": "jsedlis@e.com", "last_sent": "Jul 5"}]
        _, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, stale_users=stale)
        headline = body.splitlines()[2]
        assert "2 accounts haven't gotten a digest recently" in headline

    def test_headline_singular_stale_account_uses_hasnt(self):
        # Grammar regression: "1 account haven't" is wrong; must read "hasn't".
        reviewed = [_rev("a@e.com", 5, [])]
        stale = [{"user": "jsedlis@e.com", "last_sent": "Jul 5"}]
        _, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, stale_users=stale)
        assert "1 account hasn't gotten a digest recently" in body
        assert "1 account haven't" not in body

    def test_headline_mentions_open_repairs(self):
        reviewed = [_rev("a@e.com", 5, [_f("x", bucket="novel")])]
        stats = _repair_stats(open_count=3, oldest_days=2)
        _, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=stats)
        assert "3 repairs are still waiting" in body
        assert "waited 2 days" in body

    def test_headline_silent_on_repairs_when_stats_none(self):
        reviewed = [_rev("a@e.com", 5, [_f("x", bucket="novel")])]
        _, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=None)
        assert "repair" not in body.lower()

    def test_all_clear_still_short(self):
        # ELI5 rewrite must not turn a clean day into a wall of text.
        subject, body = build_qa_report(
            "2026-06-06", reviewed=[_rev("a@e.com", 5, [])],
            coverage_findings=[], kids_without_camp_count=0, token_usage=USAGE)
        assert "all clear" in subject.lower()
        assert len(body.splitlines()) <= 6


class TestOverdueRepairEscalation:
    def test_old_repair_promotes_into_subject(self):
        reviewed = [_rev("a@e.com", 5, [])]
        stats = _repair_stats(open_count=4, oldest_days=OVERDUE_REPAIR_DAYS)
        subject, _ = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=stats)
        assert subject.startswith("[4 repairs overdue")
        assert f"{OVERDUE_REPAIR_DAYS}d]" in subject

    def test_young_repair_does_not_escalate_subject(self):
        reviewed = [_rev("a@e.com", 5, [])]
        stats = _repair_stats(open_count=4, oldest_days=OVERDUE_REPAIR_DAYS - 1)
        subject, _ = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=stats)
        assert "overdue" not in subject.lower()

    def test_empty_queue_never_escalates(self):
        reviewed = [_rev("a@e.com", 5, [])]
        stats = _repair_stats(open_count=0, oldest_days=None)
        subject, _ = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=stats)
        assert "overdue" not in subject.lower()

    def test_overdue_prefix_preserves_original_subject_content(self):
        reviewed = [_rev("a@e.com", 5, [_f("x", bucket="novel")])]
        stats = _repair_stats(open_count=1, oldest_days=30)
        subject, _ = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=stats)
        assert "overdue" in subject.lower()
        assert "new to look at" in subject

    def test_none_repair_stats_never_escalates(self):
        reviewed = [_rev("a@e.com", 5, [])]
        subject, _ = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=None)
        assert "overdue" not in subject.lower()
