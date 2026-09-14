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
        # 2026-07-31 rewrite (founder: "me getting an email of problems is
        # not helpful"): a clean night's verdict is now two lines - the
        # explicit "Nothing needs you today." line, then one reassurance
        # sentence with the real numbers.
        _, body = build_qa_report(
            "2026-06-06", reviewed=[_rev("a@e.com", 5, []), _rev("b@e.com", 3, [])],
            coverage_findings=[], kids_without_camp_count=0, token_usage=USAGE)
        non_empty = [ln for ln in body.splitlines() if ln]
        assert non_empty[1] == "Nothing needs you today."
        assert "checked 2 digest" in non_empty[2]
        assert "Everything looked right" in non_empty[2]

    def test_findings_day_headline_leads_before_technical_lines(self):
        # A single high-severity (non-catastrophic) finding is routine under
        # the 2026-07-31 needs-you split - it does NOT need Alix personally,
        # so the verdict still reads "Nothing needs you today." The finding
        # itself still renders in full under Details, before any technical
        # topline text disappears from the reader's view.
        reviewed = [_rev("becky@e.com", 9, [
            _f("Wednesday row is blank", "high", bucket="novel"),
        ])]
        _, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE,
            gate_stats={"sent": 5, "alerted": 2, "held": 2, "released": 1})
        assert "Nothing needs you today." in body
        headline_idx = body.index("We checked")
        topline_idx = body.index("Quality pass rate")
        assert headline_idx < topline_idx
        assert "Wednesday row is blank" in body

    def test_headline_omits_routine_stale_accounts_with_a_real_last_sent(self):
        # 2026-07-31 rewrite: a stale account that HAS a last_sent date is
        # routine (an account that stopped, not one that never started) and
        # no longer belongs in the founder's verdict - only in Details. (A
        # never-sent account, last_sent=None, DOES belong in the verdict -
        # see tests/test_qa_needs_you_split.py.)
        reviewed = [_rev("a@e.com", 5, [])]
        stale = [{"user": "heather@e.com", "last_sent": "May 29"},
                 {"user": "jsedlis@e.com", "last_sent": "Jul 5"}]
        subject, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, stale_users=stale)
        assert "nothing needs you" in subject.lower()
        verdict = body.split("DETAILS", 1)[0]
        assert "heather" not in verdict.lower()
        assert "jsedlis" not in verdict.lower()
        details = body.split("DETAILS", 1)[1]
        assert "heather" in details.lower()
        assert "jsedlis" in details.lower()

    def test_headline_mentions_open_repairs(self):
        reviewed = [_rev("a@e.com", 5, [_f("x", bucket="novel")])]
        stats = _repair_stats(open_count=3, oldest_days=2)
        _, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=stats)
        assert "3 findings remain open" in body
        assert "first recorded 2 days ago" in body

    def test_headline_silent_on_repairs_when_stats_none(self):
        reviewed = [_rev("a@e.com", 5, [_f("x", bucket="novel")])]
        _, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=None)
        assert "repair" not in body.lower()

    def test_all_clear_still_short(self):
        # 2026-07-31 rewrite: subject changed from "all clear" to the
        # need-you/nothing-needs-you split. The VERDICT itself (everything
        # before the DETAILS header) must still be short even though the
        # full email now always carries a Details section underneath.
        subject, body = build_qa_report(
            "2026-06-06", reviewed=[_rev("a@e.com", 5, [])],
            coverage_findings=[], kids_without_camp_count=0, token_usage=USAGE)
        assert "nothing needs you" in subject.lower()
        verdict = body.split("DETAILS", 1)[0]
        assert len(verdict.splitlines()) <= 5


class TestOverdueRepairEscalation:
    """2026-07-31: the old '[N repairs overdue, Dd]' subject-bracket prefix
    is retired, superseded by the founder-action-item split (a stalled
    repair queue is now ONE of the four things that can make the subject say
    "N things need you", only once it clears OVERDUE_REPAIR_DAYS * 3 days -
    see tests/test_qa_needs_you_split.py for the full needs-you matrix).
    These confirm the old bracket mechanism is gone."""

    def test_bracket_prefix_no_longer_used(self):
        reviewed = [_rev("a@e.com", 5, [])]
        stats = _repair_stats(open_count=4, oldest_days=OVERDUE_REPAIR_DAYS)
        subject, _ = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=stats)
        assert not subject.startswith("[")
        assert "overdue" not in subject.lower()
        assert "nothing needs you" in subject.lower()

    def test_young_repair_does_not_escalate_subject(self):
        reviewed = [_rev("a@e.com", 5, [])]
        stats = _repair_stats(open_count=4, oldest_days=OVERDUE_REPAIR_DAYS - 1)
        subject, _ = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=stats)
        assert "overdue" not in subject.lower()
        assert "nothing needs you" in subject.lower()

    def test_repair_under_new_threshold_stays_routine(self):
        reviewed = [_rev("a@e.com", 5, [_f("x", bucket="novel")])]
        stats = _repair_stats(open_count=1, oldest_days=OVERDUE_REPAIR_DAYS * 3 - 1)
        subject, _ = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=stats)
        assert "nothing needs you" in subject.lower()

    def test_repair_at_new_threshold_needs_you(self):
        reviewed = [_rev("a@e.com", 5, [])]
        stats = _repair_stats(open_count=1, oldest_days=OVERDUE_REPAIR_DAYS * 3)
        subject, _ = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=stats)
        assert "need" in subject.lower() and "nothing needs you" not in subject.lower()

    def test_empty_queue_never_escalates(self):
        reviewed = [_rev("a@e.com", 5, [])]
        stats = _repair_stats(open_count=0, oldest_days=None)
        subject, _ = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=stats)
        assert "overdue" not in subject.lower()

    def test_none_repair_stats_never_escalates(self):
        reviewed = [_rev("a@e.com", 5, [])]
        subject, _ = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=None)
        assert "overdue" not in subject.lower()
