from datetime import datetime, timezone
import threading

from business_report import build_business_report, send_business_report


def _report_date_for(now):
    from business_report_data import previous_et_day_bounds
    return previous_et_day_bounds(now)[0].astimezone(timezone.utc).date().isoformat()


def _data(**overrides):
    value = {
        "report_date": "2026-09-17",
        "delivery": {"status": "complete", "submitted": 4, "delivered": 3,
                     "failed": 0, "unknown": 1, "rows": [],
                     "problems": ["1 submitted Digest receipt(s) have no matching provider delivery event."]},
        "engagement": {"status": "partial", "flagged": [], "excluded": 2},
        "activation": {"status": "complete", "new_households": 1,
                       "first_deliveries": 1, "stuck": [], "recovered": []},
        "finances": {"status": "unavailable", "payments": None,
                     "amount_by_currency": None, "failed_payments": None,
                     "cancellations_scheduled": None,
                     "cancellations_effective": None, "notes": []},
    }
    value.update(overrides)
    return value


def test_report_keeps_partial_evidence_unmeasured_and_escapes_content():
    subject, html, text = build_business_report(
        object(),
        data=_data(),
        quality={"status": "partial", "total": 3, "reviewed": 1,
                 "needs_attention": 1,
                 "findings": [{"message": "Wrong <location>"}]},
        decisions={"status": "available", "items": [{
            "title": "Choose <scope>", "request_text": "Pick A & B",
            "url": "https://example.com/decision?x=1&y=2"}]},
    )
    assert subject == "DailyNest report, Thu Sep 17: decision needed"
    # No graded letters means no quality number, never a zero.
    assert "couldn't grade yesterday's letters" in text
    assert "Opens: we couldn't measure them" in text
    assert "Wrong &lt;location&gt;" not in html
    assert "Choose &lt;scope&gt;" in html
    assert "Pick A &amp; B" in html


def test_report_does_not_turn_unavailable_sections_into_zero_or_all_clear():
    data = _data(
        delivery={"status": "unavailable", "rows": [], "problems": []},
        engagement={"status": "unavailable", "flagged": [], "excluded": None},
        activation={"status": "unavailable", "new_households": None,
                    "first_deliveries": None, "stuck": [], "recovered": []},
    )
    _, html, text = build_business_report(
        object(), data=data,
        quality={"status": "unavailable", "total": 0, "reviewed": 0,
                 "findings": []},
        decisions={"status": "needs_review", "items": []},
    )
    assert "couldn't check" in text
    assert "0 delivered" not in text
    assert "couldn't read the work list" in text
    assert 'href="https://app.notion.com/p/3d64f2f99ec581a1b799c52836d7e65d"' in html


def test_report_surfaces_only_real_founder_alert_problems():
    _, html, text = build_business_report(
        object(),
        data=_data(alert_health={"status": "complete", "issues": [
            {"campaign": "founder_account_alert", "step": "recovery", "status": "unknown"},
            {"campaign": "founder_ops", "step": "incident", "status": "expired"},
        ]}),
        quality={"status": "complete", "total": 3, "reviewed": 3,
                 "needs_attention": 0, "findings": []},
        decisions={"status": "needs_review", "items": []},
    )
    assert "Founder alerts" in text
    assert "could not confirm whether a founder notice went out" in text
    assert "passed its retry window" in text
    assert "Founder alerts" in html


class LifecycleDB:
    def __init__(self):
        self.rows = {}

    def get_lifecycle_send(self, user_id, campaign, step, episode_id):
        return self.rows.get((user_id, campaign, step, episode_id))

    def insert_lifecycle_send(self, **kwargs):
        key = (kwargs["user_id"], kwargs["campaign"], kwargs["step"], kwargs["episode_id"])
        row = self.rows.get(key)
        if row and row["send_status"] == "sent":
            return False
        self.rows[key] = dict(kwargs)
        return True

    def insert_lifecycle_send_if_absent(self, **kwargs):
        key = (kwargs["user_id"], kwargs["campaign"], kwargs["step"], kwargs["episode_id"])
        if key in self.rows:
            return False
        self.rows[key] = dict(kwargs)
        return True

    def update_lifecycle_send_status(self, user_id, campaign, step, episode_id, send_status, provider_message_id=None, expected_created_at=None):
        row = self.rows[(user_id, campaign, step, episode_id)]
        if expected_created_at is not None and row.get('created_at') != expected_created_at:
            return False
        row["send_status"] = send_status
        row["provider_message_id"] = provider_message_id
        return True


def test_sender_freezes_payload_and_duplicate_guard():
    db = LifecycleDB()
    sent = []

    def fail_once(to, subject, html_body, text_body=None, idempotency_key=None):
        sent.append((to, subject, html_body, idempotency_key))
        if len(sent) == 1:
            raise RuntimeError("temporary")
        return {"id": "provider-1"}

    # 15:00 UTC = 11:00am ET, inside the 9:30-11:45am ET send window.
    now = datetime(2026, 9, 18, 15, tzinfo=timezone.utc)
    first = send_business_report(db, now=now, data=_data(), quality={"status": "unavailable", "findings": []},
                                 decisions={"status": "needs_review"}, sender=fail_once,
                                 recipient="founder@example.com")
    second = send_business_report(db, now=now, data=_data(report_date="2026-09-17"),
                                  quality={"status": "complete", "total": 1, "reviewed": 1, "findings": []},
                                  decisions={"status": "available", "items": []}, sender=fail_once,
                                  recipient="changed@example.com")
    third = send_business_report(db, now=now, sender=fail_once, recipient="changed@example.com")
    assert first["status"] == "failed"
    assert second["status"] == "sent"
    assert third["status"] == "duplicate"
    assert sent[0][1:] == sent[1][1:]
    assert sent[0][0] == "founder@example.com"


def test_sender_real_database_keeps_first_payload_on_retry(temp_db):
    calls = []

    def first_fails(to, subject, html_body, text_body=None, idempotency_key=None, **kwargs):
        calls.append((to, subject, idempotency_key))
        if len(calls) == 1:
            raise RuntimeError("temporary")
        return {"id": "real-provider-id"}

    now = datetime.now(timezone.utc)
    report_date = _report_date_for(now)
    first = send_business_report(temp_db, now=now, data=_data(report_date=report_date),
                                 quality={"status": "unavailable", "findings": []},
                                 decisions={"status": "needs_review"}, sender=first_fails,
                                 recipient="first@example.com", allow_manual=True)
    second = send_business_report(temp_db, now=now, data=_data(report_date=report_date),
                                  quality={"status": "complete", "total": 1, "reviewed": 1,
                                           "findings": []}, decisions={"status": "available", "items": []},
                                  sender=first_fails, recipient="changed@example.com", allow_manual=True)
    assert first["status"] == "failed"
    assert second["status"] == "sent"
    assert calls[0][0] == calls[1][0] == "first@example.com"
    row = temp_db.get_lifecycle_send("__founder_business_report__", "founder_business_report",
                                      "daily_report", report_date)
    assert row["send_status"] == "sent"
    assert row["provider_message_id"] == "real-provider-id"


def test_sender_rejects_empty_provider_receipt(temp_db):
    def no_receipt(*args, **kwargs):
        return {}

    now = datetime.now(timezone.utc)
    report_date = _report_date_for(now)
    result = send_business_report(
        temp_db, now=now, data=_data(report_date=report_date),
        sender=no_receipt, recipient="founder@example.com", allow_manual=True
    )
    assert result["status"] == "failed"
    row = temp_db.get_lifecycle_send("__founder_business_report__", "founder_business_report",
                                      "daily_report", report_date)
    assert row["send_status"] == "failed"
    assert not row.get("provider_message_id")


def test_real_database_fresh_claim_allows_one_sender(temp_db):
    first_claimed = threading.Event()
    release_first = threading.Event()
    calls = []
    lock = threading.Lock()

    def blocked_sender(to, subject, html_body, text_body=None, idempotency_key=None, **kwargs):
        with lock:
            calls.append(to)
            first = len(calls) == 1
        if first:
            first_claimed.set()
            release_first.wait(3)
        return {"id": f"provider-{len(calls)}"}

    now = datetime.now(timezone.utc)
    report_date = _report_date_for(now)
    results = []

    def run():
        results.append(send_business_report(
            temp_db, now=now, data=_data(report_date=report_date), sender=blocked_sender,
            recipient="founder@example.com", allow_manual=True
        ))

    first = threading.Thread(target=run)
    first.start()
    assert first_claimed.wait(3)
    second = threading.Thread(target=run)
    second.start()
    second.join(3)
    release_first.set()
    first.join(3)
    assert len(calls) == 1
    assert {result["status"] for result in results} == {"sent", "not_claimed"}


def test_report_carries_the_editors_read_and_never_calls_it_fine_when_it_did_not_run():
    editor = {"status": "complete", "headline": "Dozens of dates vanished yesterday.",
              "systemic": True, "jumps": ["rows with no date: 31% yesterday vs 4.0% the week before (19 letters)"],
              "concerns": [{"severity": "high", "what": "Real school days lost their dates.",
                            "evidence": "Breck fall break Date to confirm", "letter": 1}],
              "sampled": ["fam1"], "notes": []}
    subject, html, text = build_business_report(
        None, notion_client=None, now=datetime(2026, 10, 5, 13, 30, tzinfo=timezone.utc),
        data=_data(), quality={"status": "unavailable", "findings": [], "reviewed": 0, "total": 0},
        decisions=[], trends={"status": "unavailable"}, work={"status": "unavailable"},
        fix_check={"status": "unavailable"}, editor=editor)
    assert "What an editor would notice" in text
    assert "Dozens of dates vanished yesterday." in text
    assert "[high] Real school days lost their dates." in text
    assert "systemic" in text
    _s, _h, text2 = build_business_report(
        None, notion_client=None, now=datetime(2026, 10, 5, 13, 30, tzinfo=timezone.utc),
        data=_data(), quality={"status": "unavailable", "findings": [], "reviewed": 0, "total": 0},
        decisions=[], trends={"status": "unavailable"}, work={"status": "unavailable"},
        fix_check={"status": "unavailable"}, editor={"status": "unavailable", "notes": ["model down"]})
    assert "Not a clean bill" in text2
