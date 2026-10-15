"""Founder report must distinguish tomorrow's planned Gmail mail from held drafts."""

import sys
from datetime import date, datetime, timezone
from types import SimpleNamespace

from business_report import (_renewal_lines, _renewal_yesterday_lines,
                             _tomorrow_renewal_plan, build_business_report)


def test_tomorrow_uses_report_run_day_not_yesterdays_report_date(monkeypatch):
    seen = []

    def preview(db, target_day, *, now):
        seen.append((target_day, now))
        return []

    monkeypatch.setitem(sys.modules, "gmail_renewal_outreach",
                        SimpleNamespace(preview_renewal_sends=preview))
    now = datetime(2026, 10, 14, 13, 30, tzinfo=timezone.utc)
    plan = _tomorrow_renewal_plan(object(), now)
    assert plan == {"status": "available", "target_day": "2026-10-15", "items": []}
    assert seen[0][0] == date(2026, 10, 15)


def test_report_names_exact_planned_emails_and_keeps_unapproved_followup_held():
    plan = {"status": "available", "target_day": "2026-10-15", "items": [
        {"customer_name": "Jane <Parent>", "email": "jane@example.com", "stage": 1,
         "status": "planned", "local_send_at": "2026-10-15T10:00:00-07:00",
         "timezone": "America/Los_Angeles", "opened": None, "clicked": None,
         "fresh_google_consent": None},
        {"customer_name": "Becky", "email": "becky@example.com", "stage": 2,
         "status": "held", "hold_reason": "copy_not_approved",
         "local_send_at": "2026-10-15T10:00:00-04:00",
         "timezone": "America/New_York", "opened": True, "clicked": False,
         "fresh_google_consent": False},
    ]}
    lines = _renewal_lines(plan)
    assert lines[0].startswith("Tomorrow (2026-10-15): 1 Gmail renewal email(s) planned")
    assert "Email 1 to Jane <Parent> (jane@example.com) at 10:00 AM PDT" in lines[1]
    assert "open unknown; button click unknown; Google connection result unknown" in lines[1]
    assert "Held, not set to send: 1 email(s)." in lines[2]
    assert "Email 2 for Becky (becky@example.com): email wording awaits approval." in lines[3]


def test_report_does_not_call_click_or_open_a_google_renewal():
    lines = _renewal_lines({"status": "available", "target_day": "2026-10-15", "items": [
        {"customer_name": "Parent", "email": "parent@example.com", "stage": 3,
         "status": "planned", "local_send_at": "2026-10-15T10:00:00-04:00",
         "timezone": "America/New_York", "opened": True, "clicked": True,
         "fresh_google_consent": False},
    ]})
    assert "open reported; button click reported; no new Google connection seen" in lines[1]
    assert "renewed" not in lines[1]


def test_unrecorded_first_send_keeps_followup_out_of_tomorrows_plan():
    lines = _renewal_lines({"status": "available", "target_day": "2026-10-15", "items": [
        {"customer_name": "Parent", "email": "parent@example.com", "stage": 2,
         "status": "held", "hold_reason": "first_email_not_sent"},
    ]})
    assert lines[0].startswith("Tomorrow (2026-10-15): 0 Gmail renewal email(s) planned")
    assert "Held, not set to send: 1 email(s)." in lines
    assert "first email is not recorded as sent" in lines[-1]


def test_yesterday_warns_when_due_message_has_no_provider_confirmed_send():
    lines = _renewal_yesterday_lines({"status": "available", "target_day": "2026-10-14", "items": [
        {"customer_name": "Jane", "email": "jane@example.com", "stage": 1,
         "status": "planned", "local_send_at": "2026-10-14T10:00:00-07:00",
         "timezone": "America/Los_Angeles"},
        {"customer_name": "Becky", "email": "becky@example.com", "stage": 2,
         "status": "held", "hold_reason": "copy_not_approved"},
        {"customer_name": "Jordan", "email": "jordan@example.com", "stage": 1,
         "status": "sent", "hold_reason": "already_sent"},
    ]})
    assert "1 accepted by the email provider; 1 held by current checks" in lines[0]
    assert "Held now: 1 email wording awaits approval" in lines[1]
    assert "Possible missed send: Email 1 for Jane (jane@example.com)" in lines[2]
    assert "no provider-accepted send is recorded" in lines[2]
    assert "Review before retrying" in lines[2]
    assert "Becky" not in " ".join(lines)
    assert "yesterday's hold reason may have differed" in lines[-1]


def test_ambiguous_send_record_gets_review_warning_not_held_count():
    lines = _renewal_yesterday_lines({"status": "available", "target_day": "2026-10-14", "items": [
        {"customer_name": "Jane", "email": "jane@example.com", "stage": 3,
         "status": "held", "hold_reason": "send_needs_review"},
    ]})
    assert "0 held by current checks" in lines[0]
    assert "Send result needs review: Email 3 for Jane" in lines[1]


def test_yesterday_with_nothing_due_adds_no_noise():
    assert _renewal_yesterday_lines({"status": "available", "target_day": "2026-10-14",
                                    "items": []}) == []


def test_report_fails_closed_when_preview_cannot_be_read(monkeypatch):
    def broken(db, target_day, *, now):
        raise RuntimeError("database unavailable")

    monkeypatch.setitem(sys.modules, "gmail_renewal_outreach",
                        SimpleNamespace(preview_renewal_sends=broken))
    plan = _tomorrow_renewal_plan(object(), datetime(2026, 10, 14, 13, 30, tzinfo=timezone.utc))
    assert plan["status"] == "unavailable"
    assert "No send is confirmed" in _renewal_lines(plan)[0]


def test_founder_html_escapes_customer_name():
    data = {"report_date": "2026-10-14", "delivery": {"status": "unavailable"},
            "engagement": {"status": "unavailable"},
            "activation": {"status": "unavailable"},
            "finances": {"status": "unavailable"}}
    plan = {"status": "available", "target_day": "2026-10-15", "items": [
        {"customer_name": "<script>alert(1)</script>", "email": "parent@example.com",
         "stage": 1, "status": "planned", "local_send_at": "2026-10-15T10:00:00-04:00",
         "timezone": "America/New_York"},
    ]}
    _, html, text = build_business_report(
        object(), data=data, quality={"status": "unavailable", "findings": []},
        decisions={"status": "available", "items": []},
        trends={"status": "unavailable"}, work={"status": "unavailable"},
        fix_check={"status": "unavailable"}, letter_changes={"status": "available"},
        editor={"status": "unavailable"}, standard={}, coverage={},
        renewal_plan=plan)
    assert "Gmail renewal emails" in text
    assert "<script>alert(1)</script>" in text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>alert(1)</script>" not in html
