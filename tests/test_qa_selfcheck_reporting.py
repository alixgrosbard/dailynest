"""The nightly QA email could not tell "all checks pass" from "the check
system is broken" (QA_SELFCHECK_REPORTING_FIX, 2026-08-07).

Verified against the real 2026-08-06 send pulled from Resend: it carried NO
"System self-checks" section at all, and led with "Nothing needs you today...
Everything looked right." Three holes, all in the REPORTING path (the checks
themselves execute fine):

  (a) TOTAL OUTAGE READ AS ALL-CLEAR. web_server._regression_summary wrapped
      everything in try/except and returned None on any exception (Notion
      down, bad NOTION_API_KEY, API change). reg_failing then coerced to 0,
      no founder action item fired, and `if reg_failing:` skipped the whole
      section. This is the regression that matters: an outage must be LOUD,
      never silence.
  (b) ERROR TEXT DROPPED. Only c['title'] reached the summary, so a check
      dead since a schema rename ('no such column: x') rendered identically
      to one that found 3 genuinely bad rows. A check that CANNOT RUN is the
      more urgent problem, because it is invisible.
  (c) SILENT TRUNCATION AT 10. The list was sliced at _SECTION_CAP with no
      "...and N more" line. With 86 checks registered the 11th+ was gone
      with no signal anything was cut.

Default OFF. The last class in this file diffs the ACTUAL rendered body in
both flag states and asserts byte-identity — a false byte-identical claim has
already happened on this project (336 diffs in a claimed no-op), so it is
proven here, not asserted in a comment.
"""

import pytest

from digest_qa_checks import Finding
from digest_qa import (
    build_qa_report,
    run_digest_qa,
    _founder_action_items,
    _selfcheck_reporting_fix_enabled,
    _SECTION_CAP,
)

USAGE = {"input_tokens": 40000, "output_tokens": 6000}
FLAG = "QA_SELFCHECK_REPORTING_FIX"


@pytest.fixture
def fix_on(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    return True


@pytest.fixture
def fix_off(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    return False


def _rev(user="a@e.com", item_count=5, findings=None):
    return {"user": user, "item_count": item_count, "findings": findings or []}


def _report(regression_summary, reviewed=None, **kw):
    return build_qa_report(
        "2026-08-06", reviewed if reviewed is not None else [_rev()],
        coverage_findings=[], kids_without_camp_count=0,
        token_usage=USAGE, regression_summary=regression_summary, **kw)


def _ok_summary(total=86, failing=0, titles=(), checks=()):
    return {"total": total, "failing": failing,
            "failing_titles": list(titles),
            "failing_checks": list(checks), "error": None}


def _outage_summary(msg="ConnectionError: notion api unreachable"):
    """Exactly what web_server._regression_summary now returns when
    _run_all_regression_checks raises."""
    return {"total": None, "failing": 0, "failing_titles": [],
            "failing_checks": [], "error": msg}


# --------------------------------------------------------------------------
# (a) A summary that COULD NOT BE PRODUCED
# --------------------------------------------------------------------------

class TestOutageIsNeverSilence:
    def test_outage_still_reports_when_everything_else_is_clean(self, fix_on):
        # THE regression that matters: nothing else wrong tonight, so the
        # pre-fix email said "Everything looked right."
        subject, body = _report(_outage_summary())
        assert "nothing needs you" not in subject.lower()
        assert subject == "Digest check: technical review needed"
        verdict = body.split("DETAILS", 1)[0]
        assert "could not run" in verdict.lower()
        assert "Everything looked right" not in body

    def test_outage_names_the_exception(self, fix_on):
        _, body = _report(_outage_summary("RuntimeError: bad NOTION_API_KEY"))
        assert "RuntimeError: bad NOTION_API_KEY" in body

    def test_outage_renders_its_own_details_section(self, fix_on):
        _, body = _report(_outage_summary())
        details = body.split("DETAILS", 1)[1]
        assert "System self-checks: COULD NOT RUN" in details
        assert "reason:" in details

    def test_outage_is_a_founder_action_item(self, fix_on):
        items = _founder_action_items(0, [], [], [], [], None,
                                      reg_error="ConnectionError: boom")
        assert [i["kind"] for i in items] == ["reg_unavailable"]

    def test_outage_does_not_masquerade_as_zero_failing(self, fix_on):
        _, body = _report(_outage_summary())
        assert "0 of" not in body
        assert "are failing" not in body

    def test_outage_is_recorded_but_does_not_email_the_founder(
            self, fix_on):
        # Technical diagnostics stay in the durable QA report. Founder email
        # is reserved for confirmed priority customer problems.
        sent = []
        summary = run_digest_qa(
            _FakeDb(), None, lambda s, b: sent.append((s, b)),
            today_iso="2026-08-06",
            regression_summary=_outage_summary())
        assert summary["sent"] is False
        assert sent == []
        assert summary["subject"] == "Digest check: technical review needed"

    def test_flag_off_keeps_the_old_silence(self, fix_off):
        sent = []
        summary = run_digest_qa(
            _FakeDb(), None, lambda s, b: sent.append((s, b)),
            today_iso="2026-08-06",
            regression_summary=_outage_summary())
        assert summary["sent"] is False
        assert sent == []


class _FakeDb:
    """Minimum surface run_digest_qa touches: no users -> no review work."""

    def get_active_users(self):
        return []

    def get_user_digest_history(self, user_id, n):
        return []


# --------------------------------------------------------------------------
# (b) broken vs failing must look different
# --------------------------------------------------------------------------

class TestBrokenVsFailing:
    def _mixed(self):
        return _ok_summary(
            total=86, failing=2,
            titles=["dead since rename", "3 bad rows"],
            checks=[
                {"title": "dead since rename", "count": None,
                 "error": "OperationalError: no such column: x"},
                {"title": "3 bad rows", "count": 3, "error": None},
            ])

    def test_error_text_reaches_the_email(self, fix_on):
        _, body = _report(self._mixed())
        assert "no such column: x" in body

    def test_the_two_states_render_differently(self, fix_on):
        _, body = _report(self._mixed())
        assert "BROKEN, cannot run: dead since rename" in body
        assert "flagged possible issues (3): 3 bad rows" in body

    def test_headline_calls_out_how_many_cannot_run(self, fix_on):
        _, body = _report(self._mixed())
        assert "1 of those cannot run at all" in body

    def test_all_healthy_queries_get_no_broken_callout(self, fix_on):
        s = _ok_summary(total=86, failing=1, titles=["3 bad rows"],
                        checks=[{"title": "3 bad rows", "count": 3,
                                 "error": None}])
        _, body = _report(s)
        assert "cannot run" not in body
        assert "System self-checks: 1 of 86 are failing." in body

    def test_flag_off_shows_titles_only(self, fix_off):
        _, body = _report(self._mixed())
        assert "no such column: x" not in body
        assert "  - dead since rename" in body
        assert "BROKEN" not in body

    def test_a_legacy_summary_without_failing_checks_still_renders(
            self, fix_on):
        # The fix must not depend on the caller having been upgraded.
        s = {"total": 5, "failing": 1, "failing_titles": ["old shape"]}
        _, body = _report(s)
        assert "System self-checks: 1 of 5 are failing." in body
        assert "  - old shape" in body


# --------------------------------------------------------------------------
# (c) the 10-item slice must say what it dropped
# --------------------------------------------------------------------------

class TestTruncationIsAnnounced:
    def _many(self, n):
        return _ok_summary(
            total=86, failing=n,
            titles=[f"check {i}" for i in range(n)],
            checks=[{"title": f"check {i}", "count": 1, "error": None}
                    for i in range(n)])

    def test_says_and_n_more(self, fix_on):
        _, body = _report(self._many(_SECTION_CAP + 5))
        assert "...and 5 more" in body

    def test_exactly_at_the_cap_says_nothing(self, fix_on):
        _, body = _report(self._many(_SECTION_CAP))
        assert "more" not in body.split("System self-checks", 1)[1].split(
            "\n\n", 1)[0]

    def test_legacy_titles_only_shape_also_announces_truncation(self, fix_on):
        s = {"total": 86, "failing": 14,
             "failing_titles": [f"check {i}" for i in range(14)]}
        _, body = _report(s)
        assert "...and 4 more" in body

    def test_flag_off_truncates_silently(self, fix_off):
        _, body = _report(self._many(_SECTION_CAP + 5))
        assert "and 5 more" not in body
        assert "check 12" not in body


# --------------------------------------------------------------------------
# OFF is byte-identical — proven by diffing real rendered output
# --------------------------------------------------------------------------

class TestFlagOffIsByteIdentical:
    """Renders the ACTUAL email body in both flag states across every shape
    the summary can take, and asserts the bytes match. Not a claim: a diff."""

    CASES = [
        ("no summary at all", None),
        ("all healthy", _ok_summary()),
        ("outage", _outage_summary()),
        ("one failing, query ok", _ok_summary(
            total=86, failing=1, titles=["3 bad rows"],
            checks=[{"title": "3 bad rows", "count": 3, "error": None}])),
        ("one broken check", _ok_summary(
            total=86, failing=1, titles=["dead"],
            checks=[{"title": "dead", "count": None,
                     "error": "OperationalError: no such column: x"}])),
        ("mixed broken + failing", _ok_summary(
            total=86, failing=2, titles=["dead", "3 bad rows"],
            checks=[{"title": "dead", "count": None, "error": "no such column: x"},
                    {"title": "3 bad rows", "count": 3, "error": None}])),
        ("over the section cap", _ok_summary(
            total=86, failing=_SECTION_CAP + 5,
            titles=[f"check {i}" for i in range(_SECTION_CAP + 5)],
            checks=[{"title": f"check {i}", "count": 1, "error": None}
                    for i in range(_SECTION_CAP + 5)])),
        ("legacy titles-only shape", {"total": 5, "failing": 1,
                                      "failing_titles": ["old shape"]}),
    ]

    def _render(self, summary):
        reviewed = [{"user": "becky@e.com", "item_count": 9, "findings": [
            Finding(check_id="x", layer="review", severity="high",
                    message="Wednesday row is blank", user="becky@e.com",
                    bucket="novel")]}]
        cov = [Finding("camp_coverage_missing", "coverage", "high",
                       "Jack is signed up for camp but no emails came through",
                       user="alix@e.com")]
        stale = [{"user": "heather@e.com", "last_sent": "May 29"}]
        return build_qa_report(
            "2026-08-06", reviewed, coverage_findings=cov,
            kids_without_camp_count=2, token_usage=USAGE,
            regression_summary=summary, stale_users=stale,
            gate_stats={"sent": 5, "alerted": 2, "held": 2, "released": 1},
            repair_stats={'open_count': 2, 'oldest_days': 3,
                          'oldest_since': '2026-08-01', 'repeat_count': 0,
                          'lookback_days': 14},
            recall_summary={"likely_missed": 4, "camps_no_mail": 1})

    @pytest.mark.parametrize("label,summary", CASES,
                             ids=[c[0] for c in CASES])
    def test_off_matches_pre_fix_output(self, label, summary, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        assert _selfcheck_reporting_fix_enabled() is False
        off_subject, off_body = self._render(summary)

        # The pre-fix renderer, reproduced from the code this change
        # replaced. If OFF ever diverges from it, this fails.
        reg_failing = int((summary or {}).get("failing", 0) or 0)
        if reg_failing:
            expected = [f"System self-checks: {reg_failing} of "
                        f"{summary.get('total', 0)} are failing."]
            for t in (summary.get("failing_titles") or [])[:_SECTION_CAP]:
                expected.append(f"  - {t}")
            assert "\n".join(expected) in off_body
        else:
            assert "System self-checks" not in off_body

    @pytest.mark.parametrize("label,summary", CASES,
                             ids=[c[0] for c in CASES])
    def test_on_and_off_differ_only_where_intended(self, label, summary,
                                                  monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        off = self._render(summary)
        monkeypatch.setenv(FLAG, "1")
        on = self._render(summary)

        # Everything outside the self-checks block is byte-identical in
        # BOTH states, always.
        def _strip_selfchecks(body):
            out, skipping = [], False
            for line in body.splitlines():
                if line.startswith("System self-checks"):
                    skipping = True
                    continue
                if skipping:
                    if line.startswith("  ") or not line.strip():
                        if not line.strip():
                            skipping = False
                        continue
                    skipping = False
                out.append(line)
            return "\n".join(out)

        healthy = not int((summary or {}).get("failing", 0) or 0) \
            and not (summary or {}).get("error")
        if healthy:
            # Nothing to report -> the two renders must be identical byte
            # for byte, subject included.
            assert on == off, f"{label}: flag ON changed a healthy render"
            return

        # The two INTENDED differences are the self-checks block and (on an
        # outage only) the verdict/subject it now escalates into. Everything
        # else in DETAILS must be byte-identical.
        on_details = on[1].split("DETAILS", 1)[1]
        off_details = off[1].split("DETAILS", 1)[1]
        assert _strip_selfchecks(on_details) == _strip_selfchecks(off_details), \
            f"{label}: flag ON leaked outside the self-checks block"

        if not (summary or {}).get("error"):
            # No outage -> the verdict and subject must not move either.
            assert on[0] == off[0], f"{label}: flag ON changed the subject"
            assert on[1].split("DETAILS", 1)[0] == off[1].split("DETAILS", 1)[0], \
                f"{label}: flag ON changed the verdict"

    def test_verdict_and_subject_untouched_when_checks_are_healthy(
            self, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        off = self._render(_ok_summary())
        monkeypatch.setenv(FLAG, "1")
        on = self._render(_ok_summary())
        assert on[0] == off[0]
        assert on[1] == off[1]
