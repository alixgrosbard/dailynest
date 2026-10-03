import json
import threading
from datetime import datetime, timedelta, timezone

import business_report as report


def _data(**overrides):
    value = {
        "report_date": "2026-09-17",
        "delivery": {"status": "complete", "submitted": 1, "delivered": 1,
                     "failed": 0, "unknown": 0, "rows": [], "problems": []},
        "engagement": {"status": "complete", "flagged": [], "excluded": 0},
        "activation": {"status": "complete", "new_households": 0,
                       "first_deliveries": 0, "stuck": [], "recovered": []},
        "finances": {"status": "unavailable", "payments": None,
                     "amount_by_currency": None, "failed_payments": None,
                     "cancellations_scheduled": None, "cancellations_effective": None,
                     "notes": []},
    }
    value.update(overrides)
    return value


def test_real_database_competing_builders_send_only_first_frozen_payload(temp_db):
    first_claimed = threading.Event()
    release_first = threading.Event()
    calls = []
    lock = threading.Lock()

    def blocked_sender(to, subject, html_body, text_body=None, idempotency_key=None, **kwargs):
        with lock:
            calls.append({"to": to, "subject": subject, "html": html_body,
                          "idempotency_key": idempotency_key})
            first = len(calls) == 1
        if first:
            first_claimed.set()
            release_first.wait(3)
        return {"id": "provider-winner"}

    now = datetime.now(timezone.utc)
    report_date = _previous_report_date(now)
    results = []

    def run(candidate_quality):
        results.append(report.send_business_report(
            temp_db, now=now, data=_data(report_date=report_date), quality=candidate_quality,
            sender=blocked_sender, recipient="founder@example.com", allow_manual=True))

    first = threading.Thread(target=run, args=({"status": "unavailable", "findings": []},))
    first.start()
    assert first_claimed.wait(3)
    second = threading.Thread(target=run, args=({
        "status": "partial", "total": 1, "reviewed": 1,
        "needs_attention": 1, "findings": [{"email": "x@example.com", "summary": "changed"}],
    },))
    second.start()
    second.join(3)
    release_first.set()
    first.join(3)
    assert len(calls) == 1
    assert {result["status"] for result in results} == {"sent", "not_claimed"}
    assert "couldn&#x27;t confirm a fact-check result" in calls[0]["html"]
    assert "changed" not in calls[0]["html"]


def test_sender_does_not_claim_sent_when_status_write_cannot_be_read_back(temp_db, monkeypatch):
    calls = []
    original_update = temp_db.update_lifecycle_send_status

    def drop_sent_write(*args, **kwargs):
        if args and len(args) >= 5 and args[4] == "sent":
            return None
        return original_update(*args, **kwargs)

    monkeypatch.setattr(temp_db, "update_lifecycle_send_status", drop_sent_write)
    now = datetime.now(timezone.utc)
    report_date = _previous_report_date(now)
    result = report.send_business_report(
        temp_db, now=now, data=_data(report_date=report_date),
        sender=lambda *args, **kwargs: (calls.append(args) or {"id": "provider-1"}),
        recipient="founder@example.com", allow_manual=True)
    assert result["status"] == "unconfirmed"
    assert len(calls) == 1
    row = temp_db.get_lifecycle_send(report.FOUNDER_LEDGER_ID, report.CAMPAIGN,
                                     report.STEP, report_date)
    assert row["send_status"] == "claimed"
    assert not row.get("provider_message_id")


def test_failed_retry_freezes_from_and_body_across_environment_changes(temp_db, monkeypatch):
    calls = []

    def sender(to, subject, html_body, text_body=None, idempotency_key=None,
               from_email=None, from_name=None):
        calls.append({"to": to, "subject": subject, "html": html_body,
                      "text": text_body, "key": idempotency_key,
                      "from_email": from_email, "from_name": from_name})
        if len(calls) == 1:
            raise RuntimeError("temporary")
        return {"id": "provider-1"}

    monkeypatch.setenv("FROM_EMAIL", "old@example.com")
    monkeypatch.setenv("FROM_NAME", "Old Sender")
    now = datetime.now(timezone.utc)
    report_date = _previous_report_date(now)
    first = report.send_business_report(
        temp_db, now=now, data=_data(report_date=report_date),
        quality={"status": "unavailable", "findings": []}, sender=sender,
        recipient="founder@example.com", allow_manual=True)
    monkeypatch.setenv("FROM_EMAIL", "new@example.com")
    monkeypatch.setenv("FROM_NAME", "New Sender")
    second = report.send_business_report(
        temp_db, now=now, data=_data(report_date=report_date),
        quality={"status": "partial", "total": 1, "reviewed": 1,
                 "needs_attention": 1, "findings": [{"summary": "new candidate"}]},
        sender=sender, recipient="changed@example.com", allow_manual=True)
    assert first["status"] == "failed"
    assert second["status"] == "sent"
    assert len(calls) == 2
    assert calls[1]["to"] == calls[0]["to"] == "founder@example.com"
    assert calls[1]["html"] == calls[0]["html"]
    assert calls[1]["text"] == calls[0]["text"]
    assert calls[1]["key"] == calls[0]["key"]
    assert calls[1]["from_email"] == calls[0]["from_email"] == "old@example.com"
    assert calls[1]["from_name"] == calls[0]["from_name"] == "Old Sender"


def test_stale_claim_without_provider_receipt_is_retryable(temp_db):
    now = datetime.now(timezone.utc)
    report_date = _previous_report_date(now)
    subject, html_body, text_body = report.build_business_report(
        temp_db, now=now, data=_data(report_date=report_date),
        quality={"status": "unavailable", "findings": []}, decisions={"status": "needs_review"})
    frozen = {
        "recipient": "founder@example.com", "subject": subject, "html": html_body,
        "text": text_body, "report_date": report_date, "idempotency_key": "old-key",
        "from_email": "old@example.com", "from_name": "Old Sender",
    }
    temp_db.insert_lifecycle_send(
        id="old-claim", user_id=report.FOUNDER_LEDGER_ID,
        campaign=report.CAMPAIGN, step=report.STEP,
        trigger="morning_business_report", eligibility=json.dumps(frozen),
        send_status="claimed", episode_id=report_date,
        created_at=(datetime.utcnow() - timedelta(minutes=16)).isoformat())
    calls = []
    result = report.send_business_report(
        temp_db, now=now, data=_data(report_date=report_date),
        sender=lambda *args, **kwargs: (calls.append(args) or {"id": "provider-retry"}),
        recipient="changed@example.com", allow_manual=True)
    assert result["status"] == "sent"
    assert len(calls) == 1
    assert calls[0][0] == "founder@example.com"


def test_sender_rejects_stale_report_date_and_outside_morning_window(temp_db):
    calls = []
    sender = lambda *args, **kwargs: (calls.append(args) or {"id": "provider"})
    now = datetime.now(timezone.utc)
    stale = report.send_business_report(
        temp_db, now=now, data=_data(report_date="2000-01-01"), sender=sender,
        recipient="founder@example.com", allow_manual=True)
    outside = report.send_business_report(
        temp_db, now=now.replace(hour=2, minute=0), data=_data(report_date=_previous_report_date(now)),
        sender=sender, recipient="founder@example.com")
    assert stale["status"] == "stale_report"
    assert outside["status"] == "outside_window"
    assert calls == []


def _previous_report_date(now):
    from business_report_data import previous_et_day_bounds
    return previous_et_day_bounds(now)[0].astimezone(timezone.utc).date().isoformat()
