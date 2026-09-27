"""The "needs you / nothing needs you" split (2026-07-31).

Founder, verbatim: "the spot check email still flags problems with no
solution, causing me anxiety." Then, after a summary of fixes: "I thought we
had just redesigned the spot check email... that was too long and
confusing... me getting an email of problems is not helpful." A prior pass
(2026-07-28/29) made the body OPEN with a plain-English paragraph instead of
engineer vocabulary, but that paragraph still just restated the same raw
problem counts in nicer prose, with no distinction between "you personally
need to look at this" and "this is routine, already being worked through by
an engineering session reading the same email."

This tests _founder_action_items (the one place that draws the line) and the
subject/verdict split it drives. A founder action item is ONLY:
  (a) reg_failing > 0 (a system self-check is itself broken)
  (b) any finding with severity == 'catastrophic'
  (c) a stale user who NEVER got a digest (last_sent is None)
  (d) the repair queue's oldest item at OVERDUE_REPAIR_DAYS * 3+ days

Everything else - ordinary findings, camp coverage, recall misses, digest
health deltas, an ordinary stale account with a real last_sent, a repair
queue under the 3x threshold - is real and tracked, but renders under
DETAILS only, never in the top verdict.
"""

from digest_qa_checks import Finding
from digest_qa import build_qa_report, OVERDUE_REPAIR_DAYS, _founder_action_items


def _rev(user, item_count, findings):
    return {"user": user, "item_count": item_count, "findings": findings}


def _f(message, severity="medium", bucket="known", layer="review", user="u@e.com"):
    return Finding(check_id="x", layer=layer, severity=severity,
                   message=message, user=user, bucket=bucket)


USAGE = {"input_tokens": 40000, "output_tokens": 6000}


def _repair_stats(open_count, oldest_days, repeat_count=0):
    return {'open_count': open_count, 'oldest_days': oldest_days,
            'oldest_since': '2026-07-01', 'repeat_count': repeat_count,
            'lookback_days': 14}


class TestRoutineNightNeedsNobody:
    def test_clean_routine_night_with_real_findings_says_nothing_needs_you(self):
        # Real novel + known findings, nothing catastrophic, no reg
        # failures, no never-onboarded stale users, repair queue well under
        # 21 days. Subject says "nothing needs you"; the verdict's first
        # line is the "Nothing needs you today." line; none of the routine
        # findings appear before the DETAILS header.
        reviewed = [_rev("becky@e.com", 9, [
            _f("Wednesday row is blank", "high", bucket="novel"),
            _f("Ramapo brings have no camp label", "medium", bucket="known"),
        ])]
        cov = [Finding("camp_coverage_missing", "coverage", "high",
                       "Jack is signed up for camp but no emails came through",
                       user="alix@e.com")]
        stats = _repair_stats(open_count=5, oldest_days=10)
        subject, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=cov,
            kids_without_camp_count=1, token_usage=USAGE, repair_stats=stats)

        assert subject == "Digest check: review summary"
        non_empty = [ln for ln in body.splitlines() if ln]
        assert non_empty[1] == "For you: No decision is requested in this report."

        verdict = body.split("DETAILS", 1)[0]
        assert "Wednesday row is blank" not in verdict
        assert "Ramapo brings" not in verdict
        assert "camp" not in verdict.lower()

        details = body.split("DETAILS", 1)[1]
        assert "Wednesday row is blank" in details
        assert "Ramapo brings" in details
        assert "Jack" in details


class TestRegFailingIsAFounderItem:
    def test_reg_failing_becomes_a_founder_action_item(self):
        reviewed = [_rev("a@e.com", 5, [])]
        subject, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE,
            regression_summary={"total": 5, "failing": 3,
                                "failing_titles": ["dupe events check"]})
        # One system-self-check failure group is ONE founder action item
        # (it's one signal - "something's down" - not one per failing check).
        assert subject == "Digest check: technical review needed"
        assert "Needs review" in body
        verdict = body.split("DETAILS", 1)[0]
        assert "3 system checks" in verdict
        assert "need investigation" in verdict.lower()
        assert "unclassified" in verdict.lower()


class TestCatastrophicFindingIsAFounderItem:
    def test_catastrophic_severity_becomes_a_founder_action_item(self):
        reviewed = [_rev("becky@e.com", 9, [
            _f("Digest sent to the wrong family entirely", "catastrophic",
               bucket="novel", user="becky@e.com"),
        ])]
        subject, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE)
        assert subject == "Digest check: priority review needed"
        verdict = body.split("DETAILS", 1)[0]
        assert "Priority finding to verify for becky" in verdict
        assert "wrong family" in verdict.lower()

    def test_high_severity_alone_does_not_qualify(self):
        reviewed = [_rev("becky@e.com", 9, [
            _f("Wednesday row is blank", "high", bucket="novel"),
        ])]
        subject, _ = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE)
        assert subject == "Digest check: review summary"


class TestNeverOnboardedVsOrdinaryStale:
    def test_never_sent_is_a_founder_item_real_last_sent_is_not(self):
        reviewed = [_rev("a@e.com", 5, [])]
        stale = [
            {"user": "newbie@e.com", "last_sent": None},
            {"user": "heather@e.com", "last_sent": "May 29"},
        ]
        subject, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, stale_users=stale)
        assert subject == "Digest check: priority review needed"
        verdict = body.split("DETAILS", 1)[0]
        assert "newbie" in verdict.lower()
        assert "No digest is recorded for newbie" in verdict
        assert "heather" not in verdict.lower()
        details = body.split("DETAILS", 1)[1]
        assert "heather" in details.lower()


class TestRepairQueueStalledHabit:
    def test_oldest_25_days_is_a_founder_item(self):
        reviewed = [_rev("a@e.com", 5, [])]
        stats = _repair_stats(open_count=12, oldest_days=25)
        subject, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=stats)
        assert subject == "Digest check: technical review needed"
        verdict = body.split("DETAILS", 1)[0]
        assert "12 open" in verdict.lower()
        assert "25 days" in verdict.lower()

    def test_oldest_10_days_is_not_a_founder_item(self):
        reviewed = [_rev("a@e.com", 5, [])]
        stats = _repair_stats(open_count=12, oldest_days=10)
        subject, _ = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=stats)
        assert subject == "Digest check: review summary"

    def test_repeat_count_alone_does_not_qualify(self):
        # repeat_count >= 3 nights is NOT enough on its own - only the
        # 21-day (OVERDUE_REPAIR_DAYS * 3) staleness counts.
        reviewed = [_rev("a@e.com", 5, [])]
        stats = _repair_stats(open_count=12, oldest_days=5, repeat_count=8)
        subject, _ = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=stats)
        assert subject == "Digest check: review summary"

    def test_threshold_is_exactly_3x_overdue_repair_days(self):
        just_under = _founder_action_items(
            0, [], [], [], [],
            _repair_stats(1, OVERDUE_REPAIR_DAYS * 3 - 1))
        at_threshold = _founder_action_items(
            0, [], [], [], [],
            _repair_stats(1, OVERDUE_REPAIR_DAYS * 3))
        assert just_under == []
        assert len(at_threshold) == 1
        assert at_threshold[0]['kind'] == 'repair_stalled'


class TestMultipleFounderItemsAtOnce:
    def test_all_four_kinds_at_once_are_all_listed(self):
        reviewed = [_rev("becky@e.com", 9, [
            _f("Digest sent to the wrong family entirely", "catastrophic",
               bucket="novel", user="becky@e.com"),
        ])]
        stale = [{"user": "newbie@e.com", "last_sent": None}]
        stats = _repair_stats(open_count=4, oldest_days=OVERDUE_REPAIR_DAYS * 3)
        subject, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE,
            regression_summary={"total": 5, "failing": 2,
                                "failing_titles": ["dupe events check"]},
            stale_users=stale, repair_stats=stats)
        assert subject == "Digest check: priority review needed"
        verdict = body.split("DETAILS", 1)[0]
        assert "2 system checks" in verdict
        assert verdict.index("Priority finding to verify for becky") < verdict.index("system checks")
        assert "wrong family" in verdict.lower()
        assert "newbie" in verdict.lower()
        assert "4 open" in verdict.lower()
        assert "21 days" in verdict.lower()


class TestFounderActionItemsHelperDirectly:
    def test_empty_inputs_yield_no_items(self):
        assert _founder_action_items(0, [], [], [], [], None) == []

    def test_zero_reg_failing_is_not_an_item(self):
        assert _founder_action_items(0, [], [], [], [], None) == []

    def test_medium_and_low_severity_never_qualify(self):
        findings = [_f("a", "low"), _f("b", "medium"), _f("c", "high")]
        assert _founder_action_items(0, findings, [], [], [], None) == []

    def test_fail_soft_on_garbage_repair_stats(self):
        # A malformed repair_stats dict must not raise.
        items = _founder_action_items(0, [], [], [], [], {'oldest_days': 'oops'})
        assert isinstance(items, list)


class TestDetailsSectionKeepsEverything:
    """Nothing from the old body is deleted - it's relocated under DETAILS,
    in the same order, whether or not a founder action item exists."""

    def test_all_old_sections_render_under_details_when_present(self):
        reviewed = [_rev("becky@e.com", 9, [
            _f("Wednesday row is blank", "high", bucket="novel"),
            _f("Ramapo brings have no camp label", "medium", bucket="known"),
        ])]
        cov = [Finding("camp_coverage_missing", "coverage", "high",
                       "Jack is signed up for camp but no emails came through",
                       user="alix@e.com")]
        stale = [{"user": "heather@e.com", "last_sent": "May 29"}]
        stats = _repair_stats(open_count=2, oldest_days=3)
        recall = {"likely_missed": 4, "camps_no_mail": 1}
        _, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=cov,
            kids_without_camp_count=2, token_usage=USAGE,
            gate_stats={"sent": 5, "alerted": 2, "held": 2, "released": 1},
            regression_summary={"total": 5, "failing": 0, "failing_titles": []},
            stale_users=stale, repair_stats=stats, recall_summary=recall)

        details = body.split("DETAILS", 1)[1]
        assert "Pre-send checks" in details                     # quality_topline
        assert "Repair queue: 2 open" in details            # repair technical line
        assert "2 findings remain open" in details          # plain repair sentence
        assert "Top flag to check" in details                # spotlight
        assert "Wednesday row is blank" in details          # novel section
        assert "Ramapo brings" in details                   # known section
        assert "camp" in details.lower()                    # camp coverage
        assert "heather" in details.lower()                 # stale accounts list
        assert "recall" in details.lower()                  # recall line

    def test_details_render_even_on_a_nothing_needs_you_night(self):
        # A repair queue + health data can ride along even when nothing is
        # a founder action item - it all still belongs to whoever triages.
        reviewed = [_rev("a@e.com", 5, [])]
        stats = _repair_stats(open_count=2, oldest_days=3)
        subject, body = build_qa_report(
            "2026-06-06", reviewed, coverage_findings=[],
            kids_without_camp_count=0, token_usage=USAGE, repair_stats=stats)
        assert subject == "Digest check: review summary"
        details = body.split("DETAILS", 1)[1]
        assert "Repair queue: 2 open" in details
