"""Business Report findings become durable, approval-gated repair work."""

import json
import hashlib
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import business_report_quality as quality
from database import Database


@pytest.fixture
def db(tmp_path):
    return Database(str(tmp_path / "repairs.db"))


def _review(db, receipt, user, category="wrong_time", summary="The trip time is wrong.",
            sent_at="2026-09-26T12:00:00+00:00"):
    quality._ensure_schema(db)
    assert quality._persist_review(db, {
        "receipt_id": receipt,
        "user_id": user,
        "email": f"{user}@example.com",
        "sent_at": sent_at,
        "html_sha256": "a" * 64,
        "delivery_facts": {"last_event": "delivered"},
        "source_ids": ["mail-1"],
        "source_hashes": {"mail-1": "b" * 64},
        "source_scope_complete": False,
        "review_status": "partial",
        "grade": "needs_attention",
        "findings": [{
            "email": f"{user}@example.com",
            "receipt_id": receipt,
            "category": category,
            "summary": summary,
            "evidence": {
                "delivered_quote": "Trip at 10 AM",
                "source_id": "mail-1",
                "source_quote": "Trip at 9 AM",
            },
        }],
        "notes": ["source coverage is incomplete"],
        "reviewed_at": "2026-09-26T13:00:00+00:00",
    })


def test_sync_copies_proven_finding_once_without_private_quotes(db):
    from business_report_repairs import sync_quality_reviews

    _review(db, "receipt-1", "parent1")
    assert sync_quality_reviews(db)["inserted"] == 0
    with db._connection() as conn:
        conn.row_factory = __import__("sqlite3").Row
        rows = conn.execute(
            "SELECT * FROM qa_findings WHERE origin='business_report'"
        ).fetchall()
    assert len(rows) == 1
    row = dict(rows[0])
    assert row["receipt_id"] == "receipt-1"
    assert row["category"] == "wrong_time"
    evidence = json.loads(row["evidence_json"])
    assert evidence["source_id"] == "mail-1"
    assert len(evidence["source_quote_sha256"]) == 64
    assert "Trip at 10 AM" not in row["evidence_json"]
    assert "Trip at 9 AM" not in row["evidence_json"]


def test_matching_symptoms_share_provisional_class_but_category_stays_separate(db):
    from business_report_repairs import list_business_repair_classes, sync_quality_reviews

    _review(db, "receipt-1", "parent1")
    _review(db, "receipt-2", "parent2")
    _review(db, "receipt-3", "parent3", category="wrong_date")
    assert sync_quality_reviews(db)["inserted"] == 0
    groups = list_business_repair_classes(db)
    assert len(groups) == 2
    time_group = next(g for g in groups if g["category"] == "wrong_time")
    assert time_group["affected_count"] == 2
    assert time_group["finding_count"] == 2
    assert time_group["status"] == "new"


def test_persisted_review_is_auto_queued_without_manual_sync(db):
    _review(db, "receipt-auto", "parent1")
    with db._connection() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM qa_findings WHERE origin='business_report'"
        ).fetchone()[0]
    assert count == 1


def test_business_group_appears_in_existing_repair_queue(db):
    from digest_qa import build_repair_queue

    _review(db, "receipt-queue", "parent1")
    queue = build_repair_queue(db)
    assert len(queue) == 1
    assert queue[0]["origin"] == "business_report"
    assert queue[0]["affected_count"] == 1
    assert queue[0]["correction_recommended"] == 1


def test_overnight_preparation_retries_a_missed_queue_write(db, monkeypatch):
    import business_report_prepare as prepare

    _review(db, "receipt-backfill", "parent1")
    with db._connection() as conn:
        conn.execute("DELETE FROM qa_findings WHERE origin='business_report'")
        conn.execute("DELETE FROM business_repair_classes")
    monkeypatch.setenv("MORNING_REPORT_ENABLED", "1")
    monkeypatch.setattr(prepare, "_collect_rows", lambda *args: [])
    monkeypatch.setattr(prepare.quality, "review_delivered_digests", lambda *args, **kwargs: {
        "status": "complete", "total": 0, "reviewed": 0,
        "needs_attention": 0, "findings": [], "notes": [],
    })
    prepare.run_business_quality_tick(db, now=datetime(2026, 9, 27, 0, 30,
                                                      tzinfo=ZoneInfo("America/New_York")))
    with db._connection() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM qa_findings WHERE origin='business_report'"
        ).fetchone()[0]
    assert count == 1


def test_shared_cause_can_combine_provisional_groups_without_losing_findings(db):
    from business_report_repairs import combine_classes, list_business_repair_classes

    _review(db, "receipt-time", "parent1", category="wrong_time")
    _review(db, "receipt-date", "parent2", category="wrong_date")
    groups = list_business_repair_classes(db)
    time_key = next(g["class_key"] for g in groups if g["category"] == "wrong_time")
    date_key = next(g["class_key"] for g in groups if g["category"] == "wrong_date")
    combine_classes(db, date_key, time_key)
    combined = list_business_repair_classes(db)
    assert len(combined) == 1
    assert combined[0]["finding_count"] == 2
    assert combined[0]["affected_count"] == 2


def test_later_finding_follows_combined_group(db):
    from business_report_repairs import combine_classes, list_business_repair_classes

    _review(db, "receipt-time-first", "parent1", category="wrong_time")
    _review(db, "receipt-date-first", "parent2", category="wrong_date")
    groups = list_business_repair_classes(db)
    time_key = next(g["class_key"] for g in groups if g["category"] == "wrong_time")
    date_key = next(g["class_key"] for g in groups if g["category"] == "wrong_date")
    combine_classes(db, date_key, time_key)
    _review(db, "receipt-date-later", "parent3", category="wrong_date")
    combined = list_business_repair_classes(db)
    assert len(combined) == 1
    assert combined[0]["class_key"] == time_key
    assert combined[0]["finding_count"] == 3
    assert combined[0]["affected_count"] == 3


def test_combining_classes_cannot_discard_a_parent_correction_draft(db):
    from business_report_repairs import (combine_classes,
                                         list_business_repair_classes,
                                         record_correction_review)

    _review(db, "receipt-merge-time", "parent1", category="wrong_time")
    _review(db, "receipt-merge-date", "parent2", category="wrong_date")
    groups = list_business_repair_classes(db)
    time_key = next(g["class_key"] for g in groups if g["category"] == "wrong_time")
    date_key = next(g["class_key"] for g in groups if g["category"] == "wrong_date")
    record_correction_review(db, date_key, needed=True,
                             reason="Deadline still ahead", draft="Correct deadline is Friday.")
    with pytest.raises(ValueError, match="correction draft"):
        combine_classes(db, date_key, time_key)


def test_proposal_email_must_send_before_approval_and_is_idempotent(db):
    from business_report_repairs import (approve_fix, list_business_repair_classes,
                                         propose_fix)

    _review(db, "receipt-proposal", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]
    sent = []

    def failing_sender(**kwargs):
        sent.append(kwargs)
        raise RuntimeError("provider down")

    with pytest.raises(RuntimeError, match="provider down"):
        propose_fix(db, key, "Time changed during writing", "Keep the source time", sender=failing_sender)
    with pytest.raises(ValueError, match="email"):
        approve_fix(db, key, "reply-1")

    def sender(**kwargs):
        sent.append(kwargs)
        return {"id": "founder-email-1"}

    first = propose_fix(db, key, "Time changed during writing", "Keep the source time", sender=sender)
    second = propose_fix(db, key, "Time changed during writing", "Keep the source time", sender=sender)
    assert first["email_id"] == second["email_id"] == "founder-email-1"
    assert len(sent) == 2  # failed attempt, then one successful send
    assert sent[0]["idempotency_key"] == sent[1]["idempotency_key"]
    assert "Keep the source time" in sent[1]["text_body"]
    assert "parent1@example.com" not in sent[1]["text_body"]
    with pytest.raises(ValueError, match="approval reference"):
        approve_fix(db, key, "")
    assert approve_fix(db, key, "reply-1")["status"] == "approved"


def test_new_family_during_proposal_email_requires_fresh_proposal(db):
    from business_report_repairs import (approve_fix, list_business_repair_classes,
                                         propose_fix)

    _review(db, "receipt-proposal-first", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]

    def sender(**kwargs):
        _review(db, "receipt-proposal-new-family", "parent2")
        return {"id": "stale-founder-email"}

    with pytest.raises(ValueError, match="scope changed"):
        propose_fix(db, key, "Writer changed a time", "Keep source time", sender=sender)
    with pytest.raises(ValueError, match="email"):
        approve_fix(db, key, "reply-to-stale-email")
    assert list_business_repair_classes(db)[0]["status"] == "new"


def test_fix_approval_email_leads_with_decision_and_separates_parent_contact(db):
    from business_report_repairs import list_business_repair_classes, propose_fix

    _review(db, "receipt-clear-fix", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]
    sent = []

    def sender(**kwargs):
        sent.append(kwargs)
        return {"id": "clear-fix-email"}

    propose_fix(db, key, "Writer changed the source time", "Keep the source time",
                sender=sender)
    message = sent[0]["text_body"]
    assert message.startswith("Decision needed: Reply OK to approve work on this shared Digest fix.")
    assert message.index("Mistake:") < message.index("Cause:")
    assert message.index("Cause:") < message.index("Proposed shared fix:")
    assert message.index("Proposed shared fix:") < message.index("Affected so far:")
    assert "1 household" in message
    assert "1 finding" in message
    assert "Your OK lets work start" in message
    assert "does not send anything to parents" in message
    assert "separate OK" in message
    assert "parent1@example.com" not in message
    assert "Decision needed" in sent[0]["html_body"]
    assert sent[0]["subject"].startswith("DailyNest decision needed:")


def test_new_family_before_approval_requires_fresh_proposal(db):
    from business_report_repairs import (approve_fix, list_business_repair_classes,
                                         propose_fix)

    _review(db, "receipt-proposal-approval-first", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]
    propose_fix(db, key, "Writer changed a time", "Keep source time",
                sender=lambda **kwargs: {"id": "proposal-before-new-family"})
    _review(db, "receipt-proposal-approval-new", "parent2")
    with pytest.raises(ValueError, match="scope changed"):
        approve_fix(db, key, "reply-to-old-scope")
    assert list_business_repair_classes(db)[0]["status"] == "awaiting_approval"


def test_repair_cannot_start_before_explicit_ok(db):
    from business_report_repairs import (advance_repair, approve_fix,
                                         list_business_repair_classes, propose_fix)

    _review(db, "receipt-gate", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]
    with pytest.raises(ValueError, match="approved"):
        advance_repair(db, key, "building")
    propose_fix(db, key, "Writing changed the time", "Preserve source time",
                sender=lambda **kwargs: {"id": "founder-email-2"})
    with pytest.raises(ValueError, match="approved"):
        advance_repair(db, key, "building")
    approve_fix(db, key, "reply-2")
    with pytest.raises(ValueError, match="task link"):
        advance_repair(db, key, "building")
    assert advance_repair(db, key, "building", {"task_url": "https://app.notion.com/p/0123456789abcdef0123456789abcdef"})["status"] == "building"


def test_merge_and_live_need_ordered_evidence(db, monkeypatch):
    from business_report_repairs import (advance_repair, approve_fix,
                                         list_business_repair_classes, propose_fix)

    _review(db, "receipt-stages", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]
    propose_fix(db, key, "Writing changed the time", "Preserve source time",
                sender=lambda **kwargs: {"id": "founder-email-3"})
    approve_fix(db, key, "reply-3")
    with pytest.raises(ValueError):
        advance_repair(db, key, "merged", {"sha": "a" * 40})
    advance_repair(db, key, "building", {"task_url": "https://app.notion.com/p/0123456789abcdef0123456789abcdef"})
    with pytest.raises(ValueError, match="test"):
        advance_repair(db, key, "tested")
    assert advance_repair(db, key, "tested", {"tests": "time regression passed"})["status"] == "tested"
    with pytest.raises(ValueError, match="SHA"):
        advance_repair(db, key, "merged", {"sha": "short"})
    assert advance_repair(db, key, "merged", {"sha": "a" * 40})["status"] == "merged"
    monkeypatch.setenv("RENDER_GIT_COMMIT", "c" * 40)
    with pytest.raises(ValueError, match="live commit"):
        advance_repair(db, key, "live", {"sha": "b" * 40})
    monkeypatch.setenv("RENDER_GIT_COMMIT", "b" * 40)
    with pytest.raises(ValueError, match="merged repair commit"):
        advance_repair(db, key, "live", {"sha": "b" * 40})
    monkeypatch.setenv("RENDER_GIT_COMMIT", "a" * 40)
    assert advance_repair(db, key, "live", {"sha": "a" * 40})["status"] == "awaiting_proof"


def test_batched_release_needs_verified_ancestry(db, monkeypatch):
    from business_report_repairs import (advance_repair, approve_fix,
                                         list_business_repair_classes, propose_fix)

    _review(db, "receipt-batched-release", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]
    propose_fix(db, key, "Writing changed the time", "Preserve source time",
                sender=lambda **kwargs: {"id": "founder-email-batch"})
    approve_fix(db, key, "reply-batch")
    advance_repair(db, key, "building", {
        "task_url": "https://app.notion.com/p/0123456789abcdef0123456789abcdef"})
    advance_repair(db, key, "tested", {"tests": "source-time regression passed"})
    advance_repair(db, key, "merged", {"sha": "a" * 40})
    monkeypatch.setenv("RENDER_GIT_COMMIT", "b" * 40)
    with pytest.raises(ValueError, match="merged repair commit"):
        advance_repair(db, key, "live", {"sha": "b" * 40},
                       ancestry_checker=lambda base, head: False)
    with pytest.raises(ValueError, match="merged repair commit"):
        advance_repair(db, key, "live", {"sha": "b" * 40},
                       ancestry_checker=lambda base, head: None)
    checks = []

    def checked_ancestor(base, head):
        checks.append((base, head))
        return True

    assert advance_repair(db, key, "live", {"sha": "b" * 40},
                          ancestry_checker=checked_ancestor)["status"] == "awaiting_proof"
    assert checks == [("a" * 40, "b" * 40)]


def _live_class(db, monkeypatch):
    from business_report_repairs import (advance_repair, approve_fix,
                                         list_business_repair_classes, propose_fix)

    _review(db, "receipt-original", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]
    propose_fix(db, key, "Writing changed the time", "Preserve source time",
                sender=lambda **kwargs: {"id": "founder-email-proof"})
    approve_fix(db, key, "reply-proof")
    advance_repair(db, key, "building", {"task_url": "https://app.notion.com/p/0123456789abcdef0123456789abcdef"})
    advance_repair(db, key, "tested", {"tests": "source-time regression passed"})
    advance_repair(db, key, "merged", {"sha": "a" * 40})
    monkeypatch.setenv("RENDER_GIT_COMMIT", "a" * 40)
    # Pin the release time so the fixed Sep 28 proof dates stay "later".
    import business_report_repairs as repairs
    real_now = repairs._now
    repairs._now = lambda: "2026-09-27T12:00:00+00:00"
    try:
        advance_repair(db, key, "live", {"sha": "a" * 40})
    finally:
        repairs._now = real_now
    return key


def _clean_review(db, receipt, sent_at, source_id="mail-1"):
    html_body = "<p>Field trip at 9 AM</p>"
    assert quality._persist_review(db, {
        "receipt_id": receipt, "user_id": "parent1", "email": "parent1@example.com",
        "sent_at": sent_at,
        "html_sha256": hashlib.sha256(html_body.encode()).hexdigest(),
        "delivery_facts": {"id": receipt, "to": ["parent1@example.com"],
                           "last_event": "delivered"},
        "source_ids": [source_id], "source_hashes": {source_id: "b" * 64},
        "source_scope_complete": False, "review_status": "partial",
        "grade": "checked_shown_details", "findings": [], "notes": [],
        "reviewed_at": sent_at,
    })
    return {"id": receipt, "to": ["parent1@example.com"],
            "last_event": "delivered", "html": html_body}


def test_later_exact_delivery_and_source_prove_repair(db, monkeypatch):
    from business_report_repairs import list_business_repair_classes, verify_repair

    key = _live_class(db, monkeypatch)
    provider = _clean_review(db, "receipt-later", "2026-09-28T12:00:00+00:00")
    source = {"mail-1": {"source_id": "mail-1", "mailbox_user_id": "parent1",
                         "quote_text": "Field trip at 9 AM", "hash": "b" * 64}}
    result = verify_repair(
        db, key, "receipt-later", "mail-1", "Field trip at 9 AM",
        "Field trip at 9 AM", "9 AM", "Compared the delivered trip time to its source",
        fetch_email=lambda rid: provider, source_loader=lambda *args, **kwargs: (source, []),
    )
    assert result["status"] == "verified"
    repair = list_business_repair_classes(db)[0]
    assert repair["verified_receipt_id"] == "receipt-later"
    assert repair["verified_html_sha256"] == hashlib.sha256(provider["html"].encode()).hexdigest()


def test_new_finding_during_proof_fetch_cannot_be_overwritten(db, monkeypatch):
    from business_report_repairs import list_business_repair_classes, verify_repair

    key = _live_class(db, monkeypatch)
    provider = _clean_review(db, "receipt-later-race", "2026-09-28T12:00:00+00:00")
    source = {"mail-1": {"source_id": "mail-1", "mailbox_user_id": "parent1",
                         "quote_text": "Field trip at 9 AM", "hash": "b" * 64}}

    def fetch_after_new_finding(receipt_id):
        _review(db, "receipt-new-during-proof", "parent1",
                sent_at="2026-09-29T12:00:00+00:00")
        return provider

    with pytest.raises(ValueError, match="reopened"):
        verify_repair(
            db, key, "receipt-later-race", "mail-1", "Field trip at 9 AM",
            "Field trip at 9 AM", "9 AM", "Compared",
            fetch_email=fetch_after_new_finding,
            source_loader=lambda *args, **kwargs: (source, []),
        )
    assert list_business_repair_classes(db)[0]["status"] == "reopened"


def test_new_same_source_finding_during_proof_fetch_blocks_closure(db, monkeypatch):
    from business_report_repairs import list_business_repair_classes, verify_repair

    key = _live_class(db, monkeypatch)
    provider = _clean_review(db, "receipt-later-source-race", "2026-09-28T12:00:00+00:00")
    source = {"mail-1": {"source_id": "mail-1", "mailbox_user_id": "parent1",
                         "quote_text": "Field trip at 9 AM", "hash": "b" * 64}}

    def fetch_after_other_problem(receipt_id):
        with db._connection() as conn:
            conn.execute("""INSERT INTO qa_findings
                (run_date,origin,finding_key,receipt_id,user_id,category,
                 evidence_json,class_key,delivered_at)
                VALUES (?,?,?,?,?,?,?,?,?)""",
                ("2026-09-28", "business_report", "new-source-problem",
                 receipt_id, "parent1", "wrong_date", json.dumps({"source_id": "mail-1"}),
                 "other-class", "2026-09-28T12:00:00+00:00"))
        return provider

    with pytest.raises(ValueError, match="source still has a finding"):
        verify_repair(
            db, key, "receipt-later-source-race", "mail-1", "Field trip at 9 AM",
            "Field trip at 9 AM", "9 AM", "Compared",
            fetch_email=fetch_after_other_problem,
            source_loader=lambda *args, **kwargs: (source, []),
        )
    assert list_business_repair_classes(db)[0]["status"] == "awaiting_proof"


def test_old_or_unsupported_delivery_cannot_close_repair(db, monkeypatch):
    from business_report_repairs import verify_repair

    key = _live_class(db, monkeypatch)
    old = _clean_review(db, "receipt-old", "2026-09-25T12:00:00+00:00")
    source = {"mail-1": {"source_id": "mail-1", "mailbox_user_id": "parent1",
                         "quote_text": "Field trip at 9 AM", "hash": "b" * 64}}
    with pytest.raises(ValueError, match="later"):
        verify_repair(db, key, "receipt-old", "mail-1", "Field trip at 9 AM",
                      "Field trip at 9 AM", "9 AM", "Compared", fetch_email=lambda rid: old,
                      source_loader=lambda *args, **kwargs: (source, []))
    later = _clean_review(db, "receipt-unsupported", "2026-09-28T12:00:00+00:00")
    with pytest.raises(ValueError, match="source"):
        verify_repair(db, key, "receipt-unsupported", "other-mail", "Field trip at 9 AM",
                      "Field trip at 9 AM", "9 AM", "Compared", fetch_email=lambda rid: later,
                      source_loader=lambda *args, **kwargs: (source, []))


def test_new_problem_on_same_source_blocks_false_closure(db, monkeypatch):
    from business_report_repairs import verify_repair

    key = _live_class(db, monkeypatch)
    _review(db, "receipt-other-error", "parent1", category="wrong_date",
            sent_at="2026-09-28T12:00:00+00:00")
    with pytest.raises(ValueError, match="source still has a finding"):
        verify_repair(db, key, "receipt-other-error", "mail-1", "Field trip at 9 AM",
                      "Field trip at 9 AM", "9 AM", "Compared")


def test_business_report_shows_short_repair_scoreboard_and_partial_coverage(db):
    from business_report import build_business_report

    _review(db, "receipt-report", "parent1")
    cached = quality._cached_review(db, "receipt-report")
    finding = json.loads(cached["findings_json"])[0]
    _, html_body, text_body = build_business_report(
        db,
        data={"report_date": "2026-09-26", "delivery": {
            "status": "complete", "submitted": 2, "delivered": 2,
            "failed": 0, "rows": [], "problems": [],
        }},
        quality={"status": "partial", "total": 2, "reviewed": 1,
                 "needs_attention": 1, "findings": [finding]},
        decisions={"status": "available", "items": []},
    )
    assert "Your decision today" in text_body
    assert "No decision needed in this report" in text_body
    assert "1 possible parent correction" in text_body
    assert "Mistake groups tracked:" in text_body
    assert "fixed and proven" in text_body
    assert "came back" in text_body
    assert "Review finding:" not in text_body
    assert "parent1@example.com" not in html_body


def test_admin_cannot_instant_close_business_repair(db, monkeypatch):
    import web_server
    from business_report_repairs import list_business_repair_classes

    _review(db, "receipt-admin", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]
    monkeypatch.setenv("ADMIN_KEY", "test-admin-key")
    monkeypatch.setattr(web_server, "Database", lambda: db)
    client = web_server.app.test_client()
    assert client.get(f"/admin/qa/findings?key=bad&repaired={key}").status_code == 404
    response = client.get(f"/admin/qa/findings?key=test-admin-key&repaired={key}")
    assert response.status_code == 400
    assert "later delivered" in response.get_json()["error"]


def test_admin_proposal_requires_key_and_returns_email_receipt(db, monkeypatch):
    import web_server
    import email_service
    from business_report_repairs import list_business_repair_classes

    _review(db, "receipt-admin-proposal", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]
    monkeypatch.setenv("ADMIN_KEY", "test-admin-key")
    monkeypatch.setattr(web_server, "Database", lambda: db)
    monkeypatch.setattr(email_service, "send_email", lambda **kwargs: {"id": "proposal-1"})
    client = web_server.app.test_client()
    payload = {"action": "propose", "class_key": key,
               "cause": "Writing changed source time", "change": "Keep source time"}
    assert client.post("/admin/qa/repair?key=bad", json=payload).status_code == 404
    response = client.post("/admin/qa/repair?key=test-admin-key", json=payload)
    assert response.status_code == 200
    assert response.get_json()["email_id"] == "proposal-1"


def test_admin_queue_exposes_receipt_proof_for_one_class(db, monkeypatch):
    import web_server
    from business_report_repairs import list_business_repair_classes

    _review(db, "receipt-evidence", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]
    monkeypatch.setenv("ADMIN_KEY", "test-admin-key")
    monkeypatch.setattr(web_server, "Database", lambda: db)
    response = web_server.app.test_client().get(
        f"/admin/qa/findings?key=test-admin-key&class_key={key}")
    assert response.status_code == 200
    rows = response.get_json()["findings"]
    assert len(rows) == 1
    assert rows[0]["receipt_id"] == "receipt-evidence"
    assert rows[0]["evidence"]["source_id"] == "mail-1"
    assert "Trip at 10 AM" not in response.get_data(as_text=True)


def test_recurrence_uses_delivery_time_across_timezones(db, monkeypatch):
    from business_report_repairs import list_business_repair_classes

    key = _live_class(db, monkeypatch)
    with db._connection() as conn:
        conn.execute("UPDATE business_repair_classes SET live_at=? WHERE class_key=?",
                     ("2026-09-27T03:00:00+00:00", key))
    _review(db, "receipt-late-review-old-send", "parent1",
            sent_at="2026-09-26T22:55:00-04:00")
    assert list_business_repair_classes(db)[0]["status"] == "awaiting_proof"
    _review(db, "receipt-new-after-live", "parent1",
            sent_at="2026-09-26T23:05:00-04:00")
    assert list_business_repair_classes(db)[0]["status"] == "reopened"


def test_reworded_same_source_recurrence_reopens_original_class(db, monkeypatch):
    from business_report_repairs import list_business_repair_classes

    key = _live_class(db, monkeypatch)
    _review(db, "receipt-reworded", "parent1", summary="Now it ends at the wrong time",
            sent_at="2026-09-28T12:00:00+00:00")
    classes = list_business_repair_classes(db)
    assert len(classes) == 1
    assert classes[0]["class_key"] == key
    assert classes[0]["status"] == "reopened"


def test_possible_customer_correction_stays_visible_until_reviewed(db):
    from business_report_repairs import (list_business_repair_classes,
                                         record_correction_review, repair_snapshot)

    _review(db, "receipt-correction", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]
    assert repair_snapshot(db)["correction_pending"] == 1
    with pytest.raises(ValueError, match="boolean"):
        record_correction_review(db, key, needed="false", reason="not needed")
    with pytest.raises(ValueError, match="reason"):
        record_correction_review(db, key, needed=False, reason="")
    record_correction_review(db, key, needed=False,
                             reason="The event already passed; no action remains")
    assert repair_snapshot(db)["correction_pending"] == 0


def test_new_household_reopens_parent_correction_review_and_keeps_prior_decision(db):
    from business_report_repairs import (list_business_repair_classes,
                                         record_correction_review, repair_snapshot)

    _review(db, "receipt-correction-original", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]
    record_correction_review(db, key, needed=False,
                             reason="The original event already passed")
    assert repair_snapshot(db)["correction_pending"] == 0
    _review(db, "receipt-correction-new-family", "parent2")
    repair = list_business_repair_classes(db)[0]
    assert repair["correction_status"] == "needs_review"
    assert repair_snapshot(db)["correction_pending"] == 1
    history = json.loads(repair["correction_history_json"])
    assert history[-1]["status"] == "not_needed"
    assert history[-1]["reason"] == "The original event already passed"


def test_parent_correction_draft_gets_separate_founder_approval_email(db):
    from business_report_repairs import (approve_correction_draft,
                                         list_business_repair_classes,
                                         record_correction_review,
                                         request_correction_approval)

    _review(db, "receipt-parent-draft", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]
    record_correction_review(db, key, needed=True,
                             reason="The event is still ahead",
                             draft="The field trip ends at 9 AM.")
    sent = []

    def sender(**kwargs):
        sent.append(kwargs)
        return {"id": "correction-proposal-1"}

    assert request_correction_approval(db, key, sender=sender)["email_id"] == "correction-proposal-1"
    assert request_correction_approval(db, key, sender=sender)["email_id"] == "correction-proposal-1"
    assert len(sent) == 1
    assert "The field trip ends at 9 AM." in sent[0]["text_body"]
    assert "Reply OK" in sent[0]["text_body"]
    assert approve_correction_draft(db, key, "reply-correction-1")["status"] == "approved"


def test_parent_correction_email_asks_for_draft_approval_without_sending(db):
    from business_report_repairs import (list_business_repair_classes,
                                         record_correction_review,
                                         request_correction_approval)

    _review(db, "receipt-clear-correction", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]
    record_correction_review(db, key, needed=True,
                             reason="The event is still ahead",
                             draft="The field trip ends at 9 AM.")
    sent = []

    def sender(**kwargs):
        sent.append(kwargs)
        return {"id": "clear-correction-email"}

    request_correction_approval(db, key, sender=sender)
    from business_report_repairs import repair_snapshot
    assert repair_snapshot(db)["correction_approval_pending"] == 1
    message = sent[0]["text_body"]
    assert message.startswith("Decision needed: Reply OK to approve this parent correction draft.")
    assert message.index("Mistake:") < message.index("Why a correction is needed:")
    assert message.index("Why a correction is needed:") < message.index("Affected so far:")
    assert message.index("Affected so far:") < message.index("Proposed message to parents:")
    assert "1 household" in message
    assert "The field trip ends at 9 AM." in message
    assert "Your OK approves the draft only" in message
    assert "No parent email will be sent automatically" in message
    assert "separate OK before sending" in message
    assert "parent1@example.com" not in message
    assert sent[0]["subject"].startswith("DailyNest decision needed:")


def test_new_family_during_correction_email_requires_fresh_review(db):
    from business_report_repairs import (list_business_repair_classes,
                                         record_correction_review,
                                         request_correction_approval)

    _review(db, "receipt-correction-send-first", "parent1")
    key = list_business_repair_classes(db)[0]["class_key"]
    record_correction_review(db, key, needed=True,
                             reason="The event is ahead", draft="Correct time is 9 AM.")

    def sender(**kwargs):
        _review(db, "receipt-correction-send-new", "parent2")
        return {"id": "stale-correction-email"}

    with pytest.raises(ValueError, match="scope changed"):
        request_correction_approval(db, key, sender=sender)
    assert list_business_repair_classes(db)[0]["correction_status"] == "needs_review"
