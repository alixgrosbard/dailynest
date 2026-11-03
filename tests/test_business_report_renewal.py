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
    assert "Target 10:00 AM EDT; open reported; no button click reported" in lines[3]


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


def test_yesterday_recap_uses_provider_history_and_account_bound_consent(temp_db):
    import business_report as br
    from datetime import timedelta

    now = datetime(2026, 10, 21, 13, 0, tzinfo=timezone.utc)
    sends = []
    with temp_db._connection() as conn:
        cur = conn.cursor()
        for index in range(19):
            zone = "America/Los_Angeles" if index % 2 else "America/New_York"
            email = f"parent{index}@example.com"
            uid = f"user-{index}"
            sent_at = datetime(2026, 10, 20, 17, 0, tzinfo=timezone.utc) + timedelta(minutes=index)
            cur.execute("INSERT INTO users (id,email,google_id,timezone) VALUES (?,?,?,?)",
                        (uid, email, f"google-{index}", zone))
            provider_id = f"msg-{index}"
            cur.execute("""INSERT INTO lifecycle_sends
                (id,user_id,campaign,step,eligibility,send_status,provider_message_id,episode_id,created_at)
                VALUES (?,?,?,?,?,?,?,?,?)""", (f"send-{index}", uid, "gmail_renewal",
                "email_1", "2026-10-31", "sent", provider_id, "2026-10-31", sent_at.isoformat()))
            cur.execute("INSERT INTO email_events (resend_message_id,event_type,recipient_email,user_id,occurred_at) VALUES (?,?,?,?,?)",
                        (provider_id, "email.delivered", email, uid, (sent_at + timedelta(seconds=5)).isoformat()))
            sends.append((uid, email, provider_id, sent_at))
        cur.execute("""INSERT INTO gmail_renewal_outreach
            (user_id,expiry_date,link_opened_at,consent_completed_at) VALUES (?,?,?,?)""",
            ("user-0", "2026-10-31", "2026-10-20T18:00:00+00:00", "2026-10-20T18:05:00+00:00"))
        cur.execute("INSERT INTO user_tokens (user_id,access_token,refresh_token,token_expiry,updated_at) VALUES (?,?,?,?,?)",
                    ("user-1", "a", "r", "2026-11-01", "2026-10-20T18:00:00+00:00"))
        cur.execute("""INSERT INTO gmail_renewal_cycles
            (user_id,expiry_date,notice_message_id,notice_received_at,detected_at,link_opened_at,consent_completed_at)
            VALUES (?,?,?,?,?,?,?)""", ("user-2", "2026-10-31", "notice", "2026-10-01",
            "2026-10-01", "2026-10-19T18:00:00+00:00", "2026-10-19T18:05:00+00:00"))
        cur.execute("INSERT INTO email_events (resend_message_id,event_type,recipient_email,user_id,occurred_at) VALUES (?,?,?,?,?)",
                    ("msg-0", "email.opened", "parent0@example.com", "user-0", "2026-10-20T18:02:00+00:00"))
        cur.execute("INSERT INTO email_events (resend_message_id,event_type,recipient_email,user_id,occurred_at) VALUES (?,?,?,?,?)",
                    ("msg-1", "email.clicked", "parent1@example.com", "user-1", "2026-10-20T18:03:00+00:00"))
        # Same ID with the wrong recipient and same recipient with wrong ID are ignored.
        cur.execute("INSERT INTO email_events (resend_message_id,event_type,recipient_email,user_id,occurred_at) VALUES (?,?,?,?,?)",
                    ("msg-2", "email.opened", "someone-else@example.com", "user-2", "2026-10-20T18:02:00+00:00"))
        # A Pacific claim after local midnight UTC is still the prior local day.
        cur.execute("INSERT INTO users (id,email,google_id,timezone) VALUES (?,?,?,?)",
                    ("old-local-day", "old@example.com", "google-old", "America/Los_Angeles"))
        cur.execute("""INSERT INTO lifecycle_sends
            (id,user_id,campaign,step,send_status,provider_message_id,episode_id,created_at)
            VALUES (?,?,?,?,?,?,?,?)""", ("old-send", "old-local-day", "gmail_renewal", "email_1",
            "sent", "old-msg", "2026-10-31", "2026-10-20T06:30:00+00:00"))
        conn.commit()

    report = br._yesterday_renewal_plan(temp_db, now)
    assert report["status"] == "available"
    assert report["accepted"] == 19
    assert report["delivered"] == 19
    assert report["opened"] == 1
    assert report["clicked"] == 1
    assert report["button_visits"] == 1
    assert report["consent_completed"] == 1
    assert report["items"] == []
    lines = " ".join(_renewal_yesterday_lines(report))
    assert "19 accepted" in lines and "19 delivered" in lines
    assert "1 completed Google consent" in lines


def test_notice_callback_after_followup_counts_without_a_new_first_button_visit(temp_db):
    import business_report as br
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute("INSERT INTO users (id,email,google_id,timezone) VALUES (?,?,?,?)",
                    ("notice-user", "notice@example.com", "google-notice", "America/New_York"))
        cur.execute("""INSERT INTO lifecycle_sends
            (id,user_id,campaign,step,send_status,provider_message_id,episode_id,created_at)
            VALUES (?,?,?,?,?,?,?,?)""", ("notice-send", "notice-user", "gmail_renewal", "email_2",
            "sent", "notice-msg", "2026-11-01", "2026-10-20T14:00:00+00:00"))
        cur.execute("""INSERT INTO gmail_renewal_cycles
            (user_id,expiry_date,notice_message_id,notice_received_at,detected_at,link_opened_at,consent_completed_at)
            VALUES (?,?,?,?,?,?,?)""", ("notice-user", "2026-11-01", "google-notice", "2026-10-01",
            "2026-10-01", "2026-10-06T14:00:00+00:00", "2026-10-20T14:10:00+00:00"))
        cur.execute("""INSERT INTO gmail_renewal_outreach
            (user_id,expiry_date,link_opened_at,consent_completed_at) VALUES (?,?,?,?)""",
            ("notice-user", "2026-12-01", None, "2026-10-20T14:11:00+00:00"))
        conn.commit()
    report = br._yesterday_renewal_plan(temp_db, datetime(2026, 10, 21, 13, tzinfo=timezone.utc))
    assert report["accepted"] == 1
    assert report["button_visits"] == 0
    assert report["consent_completed"] == 1


def test_yesterday_recap_counts_recovery_campaign_and_never_claims_zero_when_accepted(temp_db):
    import business_report as br
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute("INSERT INTO users (id,email,google_id,timezone) VALUES (?,?,?,?)",
                    ("recovery-user", "recover@example.com", "google-recovery", "America/Los_Angeles"))
        cur.execute("""INSERT INTO lifecycle_sends
            (id,user_id,campaign,step,eligibility,send_status,provider_message_id,episode_id,created_at)
            VALUES (?,?,?,?,?,?,?,?,?)""", ("recovery-send", "recovery-user", "gmail_renewal_recovery",
            "recovery_1", "recovery", "sent", "recovery-msg", "2026-10-20T17:30:00+00:00", "2026-10-20T17:30:00+00:00"))
        cur.execute("INSERT INTO email_events (resend_message_id,event_type,recipient_email,user_id,occurred_at) VALUES (?,?,?,?,?)",
                    ("recovery-msg", "email.delivered", "recover@example.com", "recovery-user", "2026-10-20T17:31:00+00:00"))
        cur.execute("""INSERT INTO gmail_renewal_outreach
            (user_id,expiry_date,link_opened_at,consent_completed_at) VALUES (?,?,?,?)""",
            ("recovery-user", "2026-10-19", "2026-10-20T17:32:00+00:00", "2026-10-20T17:35:00+00:00"))
        # The exact recovery cycle has completion without a separately recorded button visit.
        cur.execute("""INSERT INTO gmail_renewal_outreach
            (user_id,expiry_date,link_opened_at,consent_completed_at) VALUES (?,?,?,?)""",
            ("recovery-user", "2026-10-20", None, "2026-10-20T17:40:00+00:00"))
        cur.execute("INSERT INTO users (id,email,google_id,timezone) VALUES (?,?,?,?)",
                    ("uncertain-user", "uncertain@example.com", "google-uncertain", "America/New_York"))
        cur.execute("""INSERT INTO lifecycle_sends
            (id,user_id,campaign,step,send_status,provider_message_id,episode_id,created_at)
            VALUES (?,?,?,?,?,?,?,?)""", ("uncertain-send", "uncertain-user", "gmail_renewal",
            "email_1", "unknown", "uncertain-msg", "2026-10-30", "2026-10-20T17:00:00+00:00"))
        conn.commit()
    report = br._yesterday_renewal_plan(temp_db, datetime(2026, 10, 21, 13, 0, tzinfo=timezone.utc))
    assert report["accepted"] == 1
    assert report["delivered"] == 1
    assert report["consent_completed"] == 1
    assert report["button_visits"] == 0
    assert report["items"] == []
    assert "0 accepted" not in " ".join(_renewal_yesterday_lines(report))


def test_yesterday_recap_counts_provider_failure_states_and_suppresses_empty_day(temp_db):
    import business_report as br
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute("INSERT INTO users (id,email,google_id,timezone) VALUES (?,?,?,?)",
                    ("sent-user", "sent@example.com", "google-sent", "America/New_York"))
        cur.execute("""INSERT INTO lifecycle_sends
            (id,user_id,campaign,step,send_status,provider_message_id,episode_id,created_at)
            VALUES (?,?,?,?,?,?,?,?)""", ("sent-bounce", "sent-user", "gmail_renewal", "email_1",
            "sent", "bounce-msg", "2026-10-30", "2026-10-20T14:00:00+00:00"))
        cur.execute("INSERT INTO email_events (resend_message_id,event_type,recipient_email,user_id,occurred_at) VALUES (?,?,?,?,?)",
                    ("bounce-msg", "email.bounced", "sent@example.com", "sent-user", "2026-10-20T14:01:00+00:00"))
        cur.execute("INSERT INTO users (id,email,google_id,timezone) VALUES (?,?,?,?)",
                    ("failed-user", "failed@example.com", "google-failed", "America/New_York"))
        cur.execute("""INSERT INTO lifecycle_sends
            (id,user_id,campaign,step,send_status,provider_message_id,episode_id,created_at)
            VALUES (?,?,?,?,?,?,?,?)""", ("failed-send", "failed-user", "gmail_renewal", "email_1",
            "sent", "failed-msg", "2026-10-30", "2026-10-20T15:00:00+00:00"))
        cur.execute("INSERT INTO email_events (resend_message_id,event_type,recipient_email,user_id,occurred_at) VALUES (?,?,?,?,?)",
                    ("failed-msg", "email.failed", "failed@example.com", "failed-user", "2026-10-20T15:01:00+00:00"))
        cur.execute("INSERT INTO users (id,email,google_id,timezone) VALUES (?,?,?,?)",
                    ("tracking-user", "tracking@example.com", "google-tracking", "America/New_York"))
        cur.execute("""INSERT INTO lifecycle_sends
            (id,user_id,campaign,step,send_status,provider_message_id,episode_id,created_at)
            VALUES (?,?,?,?,?,?,?,?)""", ("tracking-send", "tracking-user", "gmail_renewal", "email_1",
            "sent", "tracking-msg", "2026-10-30", "2026-10-20T16:00:00+00:00"))
        cur.execute("INSERT INTO email_events (resend_message_id,event_type,recipient_email,user_id,occurred_at) VALUES (?,?,?,?,?)",
                    ("tracking-msg", "email.opened", "tracking@example.com", "tracking-user", "2026-10-20T16:01:00+00:00"))
        cur.execute("INSERT INTO email_events (resend_message_id,event_type,recipient_email,user_id,occurred_at) VALUES (?,?,?,?,?)",
                    ("tracking-msg", "email.clicked", "tracking@example.com", "tracking-user", "2026-10-20T16:02:00+00:00"))
        conn.commit()
    report = br._yesterday_renewal_plan(temp_db, datetime(2026, 10, 21, 13, 0, tzinfo=timezone.utc))
    assert report["bounced"] == 1
    assert report["provider_failed"] == 1
    assert report["provider_unknown"] == 1
    assert "1 bounced" in " ".join(_renewal_yesterday_lines(report))
    assert "1 provider failed" in " ".join(_renewal_yesterday_lines(report))

    empty = br._yesterday_renewal_plan(temp_db, datetime(2026, 10, 23, 13, 0, tzinfo=timezone.utc))
    assert _renewal_yesterday_lines(empty) == []


def test_yesterday_recap_marks_missing_timezone_uncertain_and_ignores_future_sent_event(temp_db):
    import business_report as br
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute("INSERT INTO users (id,email,google_id,timezone) VALUES (?,?,?,?)",
                    ("local-user", "local@example.com", "google-local", "America/New_York"))
        cur.execute("""INSERT INTO lifecycle_sends
            (id,user_id,campaign,step,send_status,provider_message_id,episode_id,created_at)
            VALUES (?,?,?,?,?,?,?,?)""", ("local-send", "local-user", "gmail_renewal", "email_1",
            "sent", "local-msg", "2026-10-30", "2026-10-20T15:00:00+00:00"))
        cur.execute("INSERT INTO email_events (resend_message_id,event_type,recipient_email,user_id,occurred_at,received_at) VALUES (?,?,?,?,?,?)",
                    ("local-msg", "email.sent", "local@example.com", "local-user",
                     "2026-10-21T14:00:00+00:00", "2026-10-21T14:00:00+00:00"))
        cur.execute("""INSERT INTO lifecycle_sends
            (id,user_id,campaign,step,send_status,provider_message_id,episode_id,created_at)
            VALUES (?,?,?,?,?,?,?,?)""", ("orphan-send", "missing-user", "gmail_renewal", "email_1",
            "sent", "orphan-msg", "2026-10-30", "2026-10-20T15:00:00+00:00"))
        conn.commit()
    report = br._yesterday_renewal_plan(temp_db, datetime(2026, 10, 21, 13, 0, tzinfo=timezone.utc))
    assert report["status"] == "partial"
    assert report["accepted"] == 1
    assert report["unclassified"] == 1
    assert report["delivered"] == 0
    assert "could not place 1 send attempt" in " ".join(_renewal_yesterday_lines(report))


def test_yesterday_recap_does_not_hide_a_failed_missed_send_check(temp_db, monkeypatch):
    import business_report as br
    monkeypatch.setattr(br, "_renewal_plan_for_day", lambda *a, **kw:
                        {"status": "unavailable", "items": []})
    report = br._yesterday_renewal_plan(temp_db, datetime(2026, 10, 21, 13, tzinfo=timezone.utc))
    assert report["accepted"] == 0
    assert report["projection_status"] == "unavailable"
    assert "couldn't check whether any renewal emails were due but missed" in " ".join(
        _renewal_yesterday_lines(report)).lower()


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


def _morning_evidence(plan):
    return {
        "data": {"report_date": "2026-10-19", "delivery": {},
                 "engagement": {}, "activation": {}, "finances": {}},
        "quality": {"status": "unavailable", "findings": []},
        "decisions": {"status": "available", "items": []}, "repair": {},
        "trends": {}, "work": {}, "fix_check": {}, "letter_changes": {},
        "editor": {}, "standard": {}, "coverage": {}, "renewal_plan": plan,
        "renewal_yesterday": {"status": "available", "target_day": "2026-10-19", "items": []},
        "renewal_risk": {"status": "available", "items": [
            {"customer_name": "Expired account", "email": "expired@example.com",
             "status": "needs_attention", "hold_reason": "deadline_passed",
             "deadline": "2026-10-18", "deadline_source": "signup_estimate",
             "opened": True, "clicked": True, "fresh_google_consent": False},
            {"customer_name": "Connected account", "email": "connected@example.com",
             "status": "consent_observed", "deadline": "2026-10-30",
             "deadline_source": "google_notice", "opened": True, "clicked": True,
             "fresh_google_consent": True},
        ]},
    }


def _three_stage_plan():
    return {"status": "available", "target_day": "2026-10-21", "items": [
        {"customer_name": "Jane <Parent>", "email": "jane@example.com", "stage": 1,
         "status": "planned", "local_send_at": "2026-10-21T10:00:00-07:00",
         "timezone": "America/Los_Angeles", "opened": None, "clicked": None,
         "fresh_google_consent": None},
        {"customer_name": "Alex", "email": "alex@example.com", "stage": 2,
         "status": "planned", "local_send_at": "2026-10-21T10:00:00-04:00",
         "timezone": "America/New_York", "opened": True, "clicked": True,
         "fresh_google_consent": False},
        {"customer_name": "Sam", "email": "sam@example.com", "stage": 3,
         "status": "held", "hold_reason": "renewal_completed",
         "local_send_at": "2026-10-21T10:00:00-05:00", "timezone": "America/Chicago",
         "opened": True, "clicked": True, "fresh_google_consent": True},
    ]}


def test_actual_morning_note_includes_every_stage_even_when_writer_omits_renewals(temp_db, monkeypatch):
    import app_state
    import business_report as br
    import morning_note as mn
    ev = _morning_evidence(_three_stage_plan())
    monkeypatch.setattr(br, "gather_report_evidence", lambda *a, **kw: ev)
    monkeypatch.setattr(app_state, "get_json", lambda *a, **kw: None)
    monkeypatch.setattr(app_state, "claim", lambda *a, **kw: True)
    monkeypatch.setattr(app_state, "set_json", lambda *a, **kw: None)
    _, html, text = mn.build_morning_note(temp_db, writer=lambda prompt: '{"opening":"Quiet day."}')
    for content in ("Gmail renewal emails", "Tomorrow (2026-10-21): 2", "10:00 AM PDT",
                    "Email 2 to Alex (alex@example.com)", "10:00 AM EDT",
                    "open reported; button click reported; no new Google connection seen",
                    "Email 3 for Sam (sam@example.com): new Google connection already seen",
                    "Target 10:00 AM CDT", "Gmail access watch: 2 continuing account(s); 1",
                    "Expired account (expired@example.com): estimated deadline 2026-10-18",
                    "needs attention: estimated Gmail deadline has passed",
                    "A new connection does not confirm that ongoing access was selected."):
        assert content in html and content in text
    assert "Jane &lt;Parent&gt;" in html and "Jane <Parent>" in text
    assert "Jane <Parent>" not in html


def test_founder_sender_freezes_current_renewal_roster_even_with_cached_old_note(temp_db, monkeypatch):
    import json
    import app_state
    import business_report as br
    import morning_note as mn
    monkeypatch.setenv("MORNING_NOTE", "1")
    ev = _morning_evidence(_three_stage_plan())
    monkeypatch.setattr(br, "gather_report_evidence", lambda *a, **kw: ev)
    cached = {"report_date": "2026-10-19", "subject": "Saved note", "opening": "Saved prose.",
              "renewal_lines": ["Stale roster"], "problems": []}
    monkeypatch.setattr(app_state, "get_json", lambda key, default=None:
                        cached if key == mn.NOTE_KEY % "2026-10-19" else default)
    calls = []
    def sender(to, subject, html, **kwargs):
        calls.append((to, subject, html, kwargs["text_body"]))
        return {"id": "founder-receipt"}
    result = br.send_business_report(temp_db, now=datetime(2026, 10, 20, 13, 30,
                                    tzinfo=timezone.utc), data=ev["data"], sender=sender,
                                    recipient="founder@example.com", allow_manual=True)
    assert result["status"] == "sent"
    assert result["provider_message_id"] == "founder-receipt"
    row = temp_db.get_lifecycle_send(br.FOUNDER_LEDGER_ID, br.CAMPAIGN, br.STEP, "2026-10-19")
    payload = json.loads(row["eligibility"])
    assert payload["html"] == calls[0][2] and payload["text"] == calls[0][3]
    assert "Saved prose." in payload["html"]
    assert "Stale roster" not in payload["html"]
    assert "Email 1 to Jane &lt;Parent&gt;" in payload["html"]
    assert "Email 2 to Alex" in payload["html"]
    assert "Email 3 for Sam" in payload["html"]
    assert "no new Google connection seen" in payload["html"]


def test_risk_read_failure_is_visible_instead_of_all_clear(monkeypatch):
    from business_report import _renewal_risk_roster, _renewal_risk_lines
    def broken(*args, **kwargs):
        raise RuntimeError("not available")
    monkeypatch.setitem(sys.modules, "gmail_renewal_outreach",
                        SimpleNamespace(renewal_risk_roster=broken))
    roster = _renewal_risk_roster(object(), datetime(2026, 10, 20, tzinfo=timezone.utc))
    assert roster == {"status": "unavailable", "observed_date": "2026-10-19", "items": []}
    assert "couldn't check all continuing accounts" in _renewal_risk_lines(roster)[0]


def test_recovery_report_labels_disconnection_date_and_reconnect_stage():
    from business_report import _renewal_risk_lines
    item = {"customer_name": "Parent", "email": "parent@example.com", "stage": 1,
            "status": "planned", "deadline_source": "recovery", "deadline": "2026-07-01",
            "local_send_at": "2026-10-21T10:00:00-04:00", "timezone": "America/New_York",
            "opened": True, "clicked": False, "fresh_google_consent": False}
    planned = _renewal_lines({"status": "available", "target_day": "2026-10-21", "items": [item]})
    assert "Reconnect 1 to Parent" in planned[1]
    assert "Email 1" not in planned[1]
    risk = " ".join(_renewal_risk_lines({"status": "available", "items": [item]}))
    assert "Gmail disconnected on 2026-07-01" in risk
    assert "Reconnect 1 target 2026-10-21 at 10:00 AM EDT" in risk
    assert "deadline 2026-07-01" not in risk


def test_unknown_google_grant_duration_keeps_observed_connection_and_unknown_end_separate():
    from business_report import _renewal_risk_lines
    risk = " ".join(_renewal_risk_lines({"status": "available", "items": [{
        "customer_name": "Parent", "email": "parent@example.com", "status": "needs_attention",
        "hold_reason": "grant_duration_unknown", "deadline_source": "grant_duration_unknown",
        "fresh_google_consent": True,
    }]}))
    assert "1 continuing account(s); 0 with no new Google connection observed" in risk
    assert "1 new Google connection(s) seen with no end date reported" in risk
    assert "parent@example.com" not in risk
    assert "needs attention" not in risk
    assert "ongoing access was selected" in risk


def test_access_watch_counts_all_accounts_but_lists_only_near_term_or_actionable():
    from business_report import _renewal_risk_lines
    roster = {"status": "available", "observed_date": "2026-10-20", "items": [
        {"email": "future@example.com", "status": "awaiting_check_in", "deadline": "2027-02-01"},
        {"email": "soon@example.com", "status": "awaiting_check_in", "deadline": "2026-11-19"},
        {"email": "attention@example.com", "status": "needs_attention", "hold_reason": "deadline_unknown"},
        {"email": "planned@example.com", "status": "planned", "stage": 1},
        {"email": "observed@example.com", "status": "consent_observed", "fresh_google_consent": True},
    ]}
    lines = " ".join(_renewal_risk_lines(roster))
    assert "5 continuing account(s)" in lines
    assert "future@example.com" not in lines and "observed@example.com" not in lines
    assert "soon@example.com" in lines and "attention@example.com" in lines
    assert "planned@example.com" in lines


def test_access_watch_snapshot_date_is_the_run_day_in_eastern_time(monkeypatch):
    from business_report import _renewal_risk_roster
    monkeypatch.setitem(sys.modules, "gmail_renewal_outreach",
                        SimpleNamespace(renewal_risk_roster=lambda *a, **kw: []))
    roster = _renewal_risk_roster(object(), datetime(2026, 10, 21, 1, tzinfo=timezone.utc))
    assert roster["observed_date"] == "2026-10-20"


def test_roster_reads_in_groups_with_send_history_and_letter_reminder():
    """Shaped like the Oct 31, 2026 note: sixty flat lines nobody could read."""
    from business_report import _renewal_risk_lines
    roster = {"status": "available", "observed_date": "2026-11-01", "items": [
        {"customer_name": "Neha", "email": "neha@example.com", "status": "planned", "stage": 3,
         "deadline": "2026-11-02", "deadline_source": "google_notice",
         "local_send_at": "2026-11-01T10:00:00-05:00", "timezone": "America/New_York",
         "opened": True, "clicked": False, "fresh_google_consent": False,
         "sent_days": {1: "2026-10-06", 2: "2026-10-20"}},
        {"customer_name": "Dani", "email": "dani@example.com", "status": "needs_attention",
         "deadline": "2026-10-29", "deadline_source": "recovery", "stage": 1,
         "hold_reason": "service_not_active", "opened": None, "clicked": None,
         "fresh_google_consent": False},
        {"customer_name": "Alix", "email": "alix@example.com", "status": "needs_attention",
         "deadline": "2026-10-31", "deadline_source": "google_notice", "stage": 3,
         "hold_reason": "deadline_passed", "opened": True, "clicked": True,
         "fresh_google_consent": False, "sent_days": {1: "2026-10-05", 2: "2026-10-19"}},
        {"customer_name": "Marisa", "email": "marisa@example.com", "status": "awaiting_check_in",
         "deadline": "2026-11-22", "deadline_source": "google_notice",
         "opened": False, "clicked": False, "fresh_google_consent": False, "sent_days": {}},
        {"customer_name": "Far", "email": "far@example.com", "status": "awaiting_check_in",
         "deadline": "2027-04-09", "deadline_source": "consent_estimate", "sent_days": {}},
    ]}
    lines = _renewal_risk_lines(roster)
    text = "\n".join(lines)
    assert lines.index("Deadline inside two weeks (1):") < lines.index("Cut off from Gmail now (1):") \
        < lines.index("Needs a person (1):") < lines.index("Deadline 15 to 30 days out (1):")
    assert "Neha (neha@example.com): Google deadline 2026-11-02" in text
    assert "emails sent: 1 on Oct 6, 2 on Oct 20; reminder in every briefing." in text
    assert "Dani (dani@example.com): Gmail disconnected on 2026-10-29" in text
    assert "not a current customer" in text
    assert ("Alix (alix@example.com): Google deadline 2026-10-31; needs attention: the deadline passed "
            "with no final reminder sent; the reconnect letter and personal help take over") in text
    assert "Marisa (marisa@example.com): Google deadline 2026-11-22" in text
    assert "no reminder email sent yet" in text
    assert "far@example.com" not in text
