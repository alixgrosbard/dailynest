"""Regression coverage for truthful Digest Spot-Check reporting.

All inputs are synthetic. These tests cover the reporter's boundaries only:
delivered HTML extraction, recipient-local labels, and founder wording.
"""

import digest_qa
from datetime import datetime, timedelta
from digest_qa import (
    _founder_action_items,
    _html_to_text,
    _plain_repair_sentence,
    build_qa_report,
    digest_date_label,
)


USAGE = {"input_tokens": 0, "output_tokens": 0}


def _summary(total, failing, checks, titles=None, error=None):
    return {
        "total": total,
        "failing": failing,
        "failing_titles": list(titles or []),
        "failing_checks": list(checks),
        "error": error,
    }


class TestDeliveredHtmlExtraction:
    def test_skips_head_and_hidden_preheader_but_keeps_visible_blocks(self):
        html = (
            "<html><head><title>Document title</title></head>"
            "<body><div style='display:none'>Hidden preview</div>"
            "<h1>Sign Sam&#x27;s report</h1>"
            "<p>Visible detail &amp; &amp;#x27;</p></body></html>"
        )

        text = _html_to_text(html)

        assert "Document title" not in text
        assert "Hidden preview" not in text
        assert "Sign Sam's report" in text
        assert "Visible detail & &#x27;" in text
        assert "Sign Sam's report\nVisible detail" in text

    def test_nested_hidden_markup_does_not_hide_following_visible_content(self):
        text = _html_to_text(
            "<div hidden><span>secret</span><div>still secret</div></div>"
            "<div>Visible after hidden</div>"
        )

        assert "secret" not in text
        assert "Visible after hidden" in text

    def test_malformed_head_and_invalid_hidden_css_keep_visible_text(self):
        text = _html_to_text(
            "<head><title>Hidden</title><body><p>Visible</p>"
            "<div style='display:hidden'>Also visible</div>"
            "<div style='visibility:none'>Still visible</div>"
            "<div style='visibility: collapse'>Actually hidden</div>"
            "<span aria-hidden='true'>Accessible text</span>"
            "<a>Calendar</a><a>See email</a>"
        )

        assert "Visible" in text
        assert "Also visible" in text
        assert "Still visible" in text
        assert "Actually hidden" not in text
        assert "Accessible text" in text
        assert "Calendar See email" in text

    def test_inline_style_and_self_closing_hidden_tag_are_conservative(self):
        text = _html_to_text(
            "<p>re<strong>turn</strong>ed</p>"
            "<span hidden/>Visible after self-close"
        )

        assert "returned" in text
        assert "Visible after self-close" in text


class _ReviewDb:
    def __init__(self, sent_at, timezone):
        self.user = {
            "id": "u1",
            "email": "synthetic@example.test",
            "timezone": timezone,
            "created_at": "2020-01-01",
        }
        self.row = {"sent_at": sent_at, "digest_content": "<p>Visible</p>"}

    def get_active_users(self):
        return [self.user]

    def get_user_digest_history(self, user_id, n):
        return [self.row]

    def get_user_children(self, user_id):
        return []

    def get_week_ahead_events(self, user_id):
        return []

    def get_open_action_items(self, user_id):
        return []


def _reviewed(sent_at, timezone, monkeypatch):
    seen = {}

    def fake_review(client, text, user=None, today=None):
        seen["today"] = today
        return [], {"input_tokens": 0, "output_tokens": 0}

    monkeypatch.setattr(digest_qa, "review_digest", fake_review)
    original_build = digest_qa.build_qa_report

    def capture_build(*args, **kwargs):
        seen["reviewed"] = args[1]
        return original_build(*args, **kwargs)

    monkeypatch.setattr(digest_qa, "build_qa_report", capture_build)
    db = _ReviewDb(sent_at, timezone)
    sent_utc = datetime.strptime(sent_at[:19], "%Y-%m-%dT%H:%M:%S")
    summary = digest_qa.run_digest_qa(
        db, object(), lambda subject, body: None,
        today_iso="2026-11-02",
        now_utc=sent_utc + timedelta(hours=1),
    )
    return summary, seen


class TestRecipientLocalDate:
    def test_saturday_evening_utc_is_saturday_for_new_york_review(self, monkeypatch):
        summary, seen = _reviewed(
            "2026-09-13T01:30:00Z", "America/New_York", monkeypatch)

        assert seen["today"] == "2026-09-12"
        assert seen["reviewed"][0]["sent_label"] == "Sep 12"

    def test_dst_boundary_uses_offset_and_local_day(self, monkeypatch):
        summary, seen = _reviewed(
            "2026-11-02T04:30:00Z", "America/New_York", monkeypatch)

        assert seen["today"] == "2026-11-01"
        assert seen["reviewed"][0]["sent_label"] == "Nov 1"

    def test_date_only_stamp_is_never_shifted(self):
        assert digest_date_label("2026-09-13", "Pacific/Honolulu") == "Sep 13"

    def test_missing_or_invalid_timezone_uses_renderer_eastern_fallback(
            self, monkeypatch):
        for timezone in (None, "Mars/Olympus"):
            summary, seen = _reviewed(
                "2026-09-13T01:30:00Z", timezone, monkeypatch)

            assert seen["today"] == "2026-09-12"
            assert seen["reviewed"][0]["sent_label"] == "Sep 12"


class TestFounderActionWording:
    def test_mixed_failed_and_unrun_checks_are_investigation_not_proof(self,
                                                                        monkeypatch):
        monkeypatch.setenv("QA_SELFCHECK_REPORTING_FIX", "1")
        summary = _summary(
            10,
            2,
            [
                {"title": "database check", "count": None,
                 "error": "OperationalError: no such column: x"},
                {"title": "duplicate check", "count": 3, "error": None},
            ],
            titles=["database check", "duplicate check"],
        )

        subject, body = build_qa_report(
            "2026-09-14", [], [], 0, USAGE, regression_summary=summary)

        assert "1 thing needs you" in subject
        assert "2 system checks need investigation" in body
        assert "1 could not run" in body
        assert "1 returned matches" in body
        assert "actually broken" not in body
        assert "Something's down" not in body

    def test_legacy_summary_is_explicitly_unclassified(self, monkeypatch):
        monkeypatch.setenv("QA_SELFCHECK_REPORTING_FIX", "1")
        summary = {"total": 10, "failing": 1,
                   "failing_titles": ["old shape"]}

        _, body = build_qa_report(
            "2026-09-14", [], [], 0, USAGE, regression_summary=summary)

        assert "system check needs investigation" in body
        assert "unclassified" in body
        assert "actually broken" not in body

    def test_malformed_check_details_do_not_suppress_positive_count(self,
                                                                     monkeypatch):
        monkeypatch.setenv("QA_SELFCHECK_REPORTING_FIX", "1")
        summary = _summary(10, 1, [None], titles=["malformed"])

        _, body = build_qa_report(
            "2026-09-14", [], [], 0, USAGE, regression_summary=summary)

        assert "1 system check needs investigation" in body
        assert "unclassified" in body

    def test_stale_repair_queue_uses_open_count_and_age(self):
        stats = {"open_count": 4, "oldest_days": 21,
                 "oldest_since": "2026-08-24", "repeat_count": 0,
                 "lookback_days": 14}

        items = _founder_action_items(0, [], [], [], [], stats)
        text = next(i["text"] for i in items if i["kind"] == "repair_stalled")

        assert "4 open" in text
        assert "21 days" in text
        assert "hasn't moved" not in text
        assert "stopped" not in text
        assert "moving" not in text

    def test_repeat_queue_context_does_not_claim_progress(self):
        text = _plain_repair_sentence({
            "open_count": 8, "oldest_days": 4,
            "oldest_since": "2026-09-10", "repeat_count": 2,
            "lookback_days": 14,
        })

        assert "2 were recorded on 3 or more nights" in text
        assert "These counts do not show repair progress" in text
        assert "moving" not in text
