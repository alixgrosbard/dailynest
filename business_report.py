"""Founder-facing morning business report assembly and delivery."""

from __future__ import annotations

import hashlib
import html
import inspect
import json
import os
import uuid
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from typing import Any, Mapping
from zoneinfo import ZoneInfo

from business_report_data import collect_business_data


ET = ZoneInfo("America/New_York")
BOARD_URL = "https://app.notion.com/p/3d64f2f99ec581a1b799c52836d7e65d"
FOUNDER_WORK_RECORD_URL = "https://app.notion.com/p/3d94f2f99ec581a7a7e0c199a26c41e4"
CAMPAIGN = "founder_business_report"
STEP = "daily_report"
FOUNDER_LEDGER_ID = "__founder_business_report__"


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _safe(value: Any) -> str:
    return html.escape(_text(value), quote=True)


def _cap(items, limit=5):
    values = list(items or [])
    return values[:limit], max(0, len(values) - limit)


def _problem_text(value: Any) -> str:
    """Keep customer-impact wording while dropping implementation detail."""
    text = _text(value)
    lowered = text.lower()
    if any(token in lowered for token in ("exception", "traceback", "sql", "stripe")):
        return "A delivery result needs review."
    return text


def _quality_summary(quality: Mapping[str, Any], delivered: Any) -> str:
    if not isinstance(quality, Mapping) or quality.get("status") == "unavailable":
        return "Not fully checked: we couldn't review the delivered Digests."
    total = int(quality.get("total") or 0)
    reviewed = int(quality.get("reviewed") or 0)
    if not total:
        return "Not fully checked: we couldn't review the delivered Digests."
    attention = int(quality.get("needs_attention") or 0)
    checked_no_issue = quality.get("checked_no_issue")
    if checked_no_issue is None:
        checked_no_issue = max(0, reviewed - attention)
    checked_no_issue = int(checked_no_issue or 0)
    coverage = " Some supporting material was unavailable." if quality.get("source_scope_complete") is False else ""
    if reviewed < total or quality.get("status") != "complete":
        return (f"Not fully checked. We checked parts of {reviewed} of {total} delivered Digests; "
                f"{attention} had a confirmed problem. {checked_no_issue} had no problem in the parts checked."
                f"{coverage}")
    return (f"We checked all {total} delivered Digests. {attention} had a confirmed problem "
            f"and {checked_no_issue} had no problem.{coverage}")


_CURRENCY_DECIMALS = {"jpy": 0, "krw": 0, "vnd": 0, "clp": 0,
                      "usd": 2, "eur": 2, "gbp": 2, "cad": 2,
                      "aud": 2, "nzd": 2, "chf": 2, "sgd": 2,
                      "hkd": 2, "sek": 2, "nok": 2, "dkk": 2,
                      "pln": 2, "czk": 2, "ils": 2, "mxn": 2,
                      "inr": 2, "brl": 2, "try": 2, "zar": 2,
                      "kwd": 3, "bhd": 3, "jod": 3, "omr": 3, "tnd": 3}
_CURRENCY_SYMBOLS = {"usd": "$", "eur": "€", "gbp": "£", "jpy": "¥", "inr": "₹"}


def _paid_amount_lines(amounts):
    lines = []
    for currency, minor in (amounts or {}).items():
        code = str(currency or "").lower()
        decimals = _CURRENCY_DECIMALS.get(code)
        if decimals is None:
            lines.append(f"Paid amount in {code.upper()} is unavailable because its unit is unknown.")
            continue
        try:
            value = Decimal(str(minor)) / (Decimal(10) ** decimals)
        except (InvalidOperation, ValueError, TypeError):
            lines.append(f"Paid amount in {code.upper()} is unavailable.")
            continue
        formatted = f"{value:.{decimals}f}"
        symbol = _CURRENCY_SYMBOLS.get(code)
        lines.append(f"Paid amount: {symbol + formatted if symbol else formatted + ' ' + code.upper()}.")
    return lines


def _read_decisions(notion_client):
    if notion_client is None:
        return {"status": "unavailable", "items": [], "unresolved_board_count": None}
    try:
        pages = notion_client.query_database_pages(database_id="3bd4f2f9-9ec5-80d9-aa98-e9b886d68761") or []
    except Exception:
        return {"status": "unavailable", "items": [], "unresolved_board_count": None}
    items = []
    unresolved = 0
    for page in pages:
        if not isinstance(page, Mapping):
            continue
        props = page.get("properties") or page
        def prop(name):
            value = props.get(name) or props.get(name.lower().replace(" ", "_"))
            if isinstance(value, Mapping):
                value = value.get("select") or value.get("title") or value.get("rich_text") or value.get("url") or value.get("name")
                if isinstance(value, list):
                    value = " ".join(_text(item.get("plain_text") or item.get("text") or item.get("name")) if isinstance(item, Mapping) else _text(item) for item in value)
                elif isinstance(value, Mapping):
                    value = value.get("name") or value.get("plain_text") or value.get("content") or value.get("url")
            return _text(value)
        status = prop("Status")
        where = prop("Where it is")
        if status.lower() == "done" or where.lower().replace(" ", "") in {"practice/how-to", "practice", "how-to"}:
            continue
        select = prop("Column") or prop("Select")
        if select.lower() != "waiting on you":
            continue
        unresolved += 1
        title = prop("Name") or prop("Title") or _text(page.get("title"))
        url = _text(page.get("url") or prop("URL"))
        request_text = prop("Request") or prop("Description")
        if title and url and request_text:
            items.append({"title": title, "url": url, "request_text": request_text})
    if unresolved and not items:
        return {"status": "needs_review", "items": [], "unresolved_board_count": unresolved}
    return {"status": "available", "items": items, "unresolved_board_count": unresolved}


def _decision_lines(decisions):
    status = str((decisions or {}).get("status") or "unavailable")
    if status != "available":
        return ["We couldn't confirm any decisions for you from the work list.", BOARD_URL]
    items, omitted = _cap((decisions or {}).get("items"))
    lines = [f"{item.get('title')}: {item.get('request_text')} ({item.get('url')})" for item in items]
    if omitted:
        lines.append(f"{omitted} more decision(s) are on the board.")
    return lines or [f"Your decision list needs review: {BOARD_URL}"]


def _letter_standard_lines(report_date, db):
    """The one fleet number from docs/LETTER_STANDARD.md, read from what
    the nightly grader stored. Never grades or fetches anything here."""
    from datetime import date as _date
    import letter_standard_nightly as _lsn
    day = _date.fromisoformat(str(report_date)[:10])
    return _lsn.report_lines(_lsn.summary_for_day(db, day))


def _render(data, quality, decisions, repair=None, db=None):
    report_date = _text(data.get("report_date"))
    delivery = data.get("delivery") or {}
    engagement = data.get("engagement") or {}
    activation = data.get("activation") or {}
    alert_health = data.get("alert_health") or {}
    finances = data.get("finances") or {}
    sections = []
    text_sections = []

    if delivery.get("status") == "unavailable":
        delivery_lines = ["We couldn't check yesterday's deliveries."]
    else:
        delivered = delivery.get("delivered")
        submitted = delivery.get("submitted")
        delivered_line = (f"{delivered} delivered out of {submitted} attempted. "
                          f"{_quality_summary(quality, delivered)}")
        delivery_lines = [delivered_line]
        delivery_problems, omitted_problems = _cap(delivery.get("problems"))
        if delivery.get("failed"):
            delivery_lines.append(f"{delivery['failed']} Digest delivery attempt(s) failed.")
        for problem in delivery_problems:
            delivery_lines.append(_problem_text(problem))
        if omitted_problems:
            delivery_lines.append(f"{omitted_problems} additional delivery problem(s) omitted here.")
    if isinstance(repair, Mapping) and repair.get("status") in ("complete", "partial"):
        delivery_lines.extend((
            f"Your OK needed: {repair.get('needs_ok', 0)} proposed fix(es); "
            f"{repair.get('correction_pending', 0)} possible parent correction(s) to review.",
            f"Repair work: {repair.get('new', 0)} new problem group(s), "
            f"{repair.get('active', 0)} underway.",
            f"Repeat problems: {repair.get('repeated', 0)}.",
            f"Fixed and proven: {repair.get('proven', 0)}.",
        ))
        if repair["status"] == "partial":
            delivery_lines.append("Repair tracking is incomplete for some confirmed findings.")
    else:
        delivery_lines.append("Repair tracking could not be checked.")
    if db is not None:
        try:
            delivery_lines.extend(_letter_standard_lines(data.get("report_date"), db))
        except Exception:
            delivery_lines.append("Letter standard: not graded.")
    sections.append(("Yesterday's Digests", delivery_lines))
    text_sections.append(("Yesterday's Digests", delivery_lines))

    if engagement.get("status") == "unavailable":
        engagement_lines = ["We couldn't check recorded opens."]
    elif engagement.get("status") == "partial":
        engagement_lines = ["Some accounts couldn't be checked."]
        flagged, omitted = _cap(engagement.get("flagged"))
        for item in flagged:
            engagement_lines.append(
                f"{item.get('email')}: {item.get('current_opened')} of {item.get('current_sent')} Digests recorded an open "
                f"in the recent two-week period, compared with {item.get('previous_opened')} of {item.get('previous_sent')} "
                "in the previous two weeks."
            )
        if omitted:
            engagement_lines.append(f"{omitted} more recorded-open trend(s) omitted here.")
        if flagged:
            engagement_lines.append("Each Digest had two days to record an open. An unrecorded open does not prove it went unread.")
    else:
        flagged, omitted = _cap(engagement.get("flagged"))
        engagement_lines = []
        for item in flagged:
            engagement_lines.append(
                f"{item.get('email')}: {item.get('current_opened')} of {item.get('current_sent')} Digests recorded an open "
                f"in the recent two-week period, compared with {item.get('previous_opened')} of {item.get('previous_sent')} "
                "in the previous two weeks."
            )
        if omitted:
            engagement_lines.append(f"{omitted} more recorded-open trend(s) omitted here.")
        if not engagement_lines:
            engagement_lines = ["No low or falling reading pattern was found among the accounts we could check."]
        elif flagged:
            engagement_lines.append("Each Digest had two days to record an open. An unrecorded open does not prove it went unread.")
    sections.append(("Reading trends (recent two weeks compared with previous two weeks)", engagement_lines))
    text_sections.append(("Reading trends (recent two weeks compared with previous two weeks)", engagement_lines))

    change_lines = []
    if activation.get("status") == "unavailable":
        change_lines.append("We couldn't check new households or first delivered Digests.")
    else:
        if activation.get("status") == "partial":
            change_lines.append("We could only check some new households or first delivered Digests; these counts may be incomplete.")
        if activation.get("new_households") is not None:
            change_lines.append(f"New households: {activation['new_households']}.")
        if activation.get("first_deliveries") is not None:
            change_lines.append(f"First delivered Digests: {activation['first_deliveries']}.")
        for item in (activation.get("stuck") or [])[:5]:
            change_lines.append(f"Setup needing attention: {_text(item.get('email'))}. {_problem_text(item.get('reason'))}")
    if finances.get("status") == "unavailable":
        change_lines.append("We couldn't check payments or cancellations.")
    else:
        if finances.get("status") == "partial":
            change_lines.append("We could only check some payment records; these totals may be incomplete.")
        if finances.get("payments") is not None:
            change_lines.append(f"Payments: {finances['payments']}.")
        if finances.get("failed_payments") is not None:
            change_lines.append(f"Payments that failed without a successful payment recorded that day: {finances['failed_payments']}.")
        currencies = finances.get("amount_by_currency") or {}
        change_lines.extend(_paid_amount_lines(currencies))
        if finances.get("cancellations_scheduled") is not None:
            change_lines.append(f"Cancellations scheduled: {finances['cancellations_scheduled']}; effective: {finances.get('cancellations_effective', 0)}.")
    if not change_lines:
        change_lines = ["We couldn't check business changes."]
    change_lines.append("Counts use confirmed records unless marked incomplete. Digest reviews cover only the parts checked.")
    sections.append(("Business changes", change_lines))
    text_sections.append(("Business changes", change_lines))

    alert_lines = []
    if alert_health.get("status") == "unavailable":
        alert_lines = ["We couldn't check founder alerts."]
    else:
        alert_issues, omitted_alerts = _cap(alert_health.get("issues"))
        if alert_health.get("truncated"):
            alert_lines.append("Some older founder alerts were not checked.")
        if alert_issues:
            alert_lines.append(f"{len(alert_health.get('issues') or [])} founder alert(s) need attention.")
            grouped = {}
            for issue in alert_issues:
                key = (issue.get("status"), issue.get("label") or "founder notice")
                grouped[key] = grouped.get(key, 0) + 1
            for (status, label), count in grouped.items():
                status = str(status or "needs attention")
                if status == "unknown":
                    message = "We could not confirm whether a founder notice went out."
                elif status == "suppressed":
                    message = "The email service blocked a founder notice."
                elif status == "expired":
                    message = "A founder notice passed its retry window without being sent."
                elif status == "bounced":
                    message = "The email service reported that a founder notice did not reach its recipient."
                else:
                    message = "A founder notice needs attention before it can be sent."
                alert_lines.append(f"{count} alert(s) for {_text(label)}: {message}")
            if omitted_alerts:
                alert_lines.append(f"{omitted_alerts} more founder alert(s) omitted here.")
            alert_lines.append(f"Work record: {FOUNDER_WORK_RECORD_URL}")
    if alert_lines:
        sections.append(("Founder alerts", alert_lines))
        text_sections.append(("Founder alerts", alert_lines))

    decision_lines = _decision_lines(decisions)
    sections.append(("Your decisions", decision_lines))
    text_sections.append(("Your decisions", decision_lines))

    subject = f"DailyNest business report for {report_date}"
    html_parts = ["<html><body style=\"font-family:Arial,Helvetica,sans-serif;color:#222;\">"]
    html_parts.append(f"<h1>{_safe(subject)}</h1>")
    for title, lines in sections:
        html_parts.append(f"<h2>{_safe(title)}</h2><ul>")
        for line in lines:
            safe_line = _safe(line)
            safe_board = _safe(BOARD_URL)
            if safe_board in safe_line:
                safe_line = safe_line.replace(
                    safe_board, f'<a href="{safe_board}">Open the work list</a>')
            safe_work = _safe(FOUNDER_WORK_RECORD_URL)
            if safe_work in safe_line:
                safe_line = safe_line.replace(
                    safe_work, f'<a href="{safe_work}">Open the work record</a>')
            html_parts.append(f"<li>{safe_line}</li>")
        html_parts.append("</ul>")
    html_parts.append("</body></html>")
    text = "\n\n".join(title + "\n" + "\n".join(f"• {line}" for line in lines) for title, lines in text_sections)
    return subject, "".join(html_parts), text


def build_business_report(db, notion_client=None, now=None, data=None, quality=None, decisions=None):
    """Build a founder report from injected or read-only evidence."""
    data = data if data is not None else collect_business_data(db, now=now)
    if quality is None:
        try:
            from business_report_quality import read_quality_reviews
            rows = (data.get("delivery") or {}).get("rows") or []
            rows = [row for row in rows if row.get("delivery_status") in
                    {"delivered", "opened", "clicked", "complained"}]
            quality = read_quality_reviews(db, rows)
        except Exception:
            quality = {"status": "unavailable", "findings": [], "reviewed": 0, "total": 0}
    decisions = decisions if decisions is not None else _read_decisions(notion_client)
    try:
        from business_report_repairs import repair_snapshot
        repair = repair_snapshot(db, quality)
    except Exception:
        repair = {"status": "unavailable"}
    return _render(data, quality, decisions, repair, db=db)


def _payload_hash(subject, html_body, text_body, report_date, recipient="", from_email=""):
    raw = "\0".join((subject, html_body, text_body, report_date, recipient, from_email))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def send_business_report(db, notion_client=None, now=None, data=None, quality=None,
                         decisions=None, sender=None, recipient=None,
                         allow_manual=False):
    """Send one frozen report through the existing durable lifecycle ledger."""
    observed = now or datetime.now(ET)
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=ET)
    local_observed = observed.astimezone(ET)
    if not allow_manual and not ((local_observed.hour, local_observed.minute) >= (6, 45)
                                 and (local_observed.hour, local_observed.minute) < (9, 0)):
        return {"status": "outside_window", "report_date": local_observed.date().isoformat()}
    from business_report_data import previous_et_day_bounds
    expected_report_date = previous_et_day_bounds(observed)[0].astimezone(ET).date().isoformat()
    requested_report_date = (data or {}).get("report_date") if isinstance(data, Mapping) else None
    if requested_report_date and requested_report_date != expected_report_date:
        return {"status": "stale_report", "report_date": requested_report_date,
                "expected_report_date": expected_report_date}
    report_date = expected_report_date
    recipient = (recipient or os.environ.get("NOTIFY_EMAIL") or "alixgrosbard@gmail.com").strip()
    # The founder's destination may change between a failed attempt and its
    # retry. The ledger identity stays fixed so the first frozen destination
    # and body remain authoritative for this report day.
    key = FOUNDER_LEDGER_ID
    prior = db.get_lifecycle_send(key, CAMPAIGN, STEP, report_date)
    if prior and prior.get("send_status") == "sent":
        try:
            prior_payload = json.loads(prior.get("eligibility") or "{}")
        except Exception:
            prior_payload = {}
        return {"status": "duplicate", "subject": prior_payload.get("subject", ""),
                "report_date": report_date}

    def parse_frozen(row):
        if not row or not row.get("eligibility"):
            return None
        try:
            candidate = json.loads(row["eligibility"])
            required = ("recipient", "subject", "html", "text", "report_date", "idempotency_key",
                        "from_email", "from_name")
            if (all(name in candidate and candidate.get(name) is not None for name in required)
                    and candidate.get("report_date") == report_date):
                return candidate
        except Exception:
            return None
        return None

    frozen = parse_frozen(prior)
    if frozen is None:
        subject, html_body, text_body = build_business_report(
            db, notion_client=notion_client, now=observed, data=data,
            quality=quality, decisions=decisions)
        try:
            import email_service
            default_from = getattr(email_service, "FROM_EMAIL", None)
            default_name = getattr(email_service, "FROM_NAME", None)
        except Exception:
            default_from, default_name = None, None
        from_email = (os.environ.get("FROM_EMAIL") or default_from or "digest@dailynest.io").strip()
        from_name = (os.environ.get("FROM_NAME") or default_name or "DailyNest").strip()
        idem = _payload_hash(subject, html_body, text_body, report_date, recipient, from_email)
        frozen = {"recipient": recipient, "subject": subject, "html": html_body,
                  "text": text_body, "report_date": report_date, "idempotency_key": idem,
                  "from_email": from_email, "from_name": from_name}
    recipient = frozen["recipient"]
    subject, html_body, text_body = frozen["subject"], frozen["html"], frozen["text"]
    idem = frozen["idempotency_key"]
    frozen_json = json.dumps(frozen, sort_keys=True)
    claim_args = dict(
        # The row id must be unique per first-writer attempt. The DB helper
        # returns true only for the row id it inserted; reusing a deterministic
        # id could make an ignored INSERT look like ownership of an existing
        # claim.
        id=f"founder-report-{uuid.uuid4().hex}", user_id=key, campaign=CAMPAIGN,
        step=STEP, trigger="morning_business_report", eligibility=frozen_json,
        send_status="claimed", episode_id=report_date,
        # lifecycle_sends uses naive UTC strings for its 15-minute lease.
        created_at=observed.astimezone(timezone.utc).replace(tzinfo=None).isoformat())
    initial_claim = getattr(db, "insert_lifecycle_send_if_absent", None)
    queue_args = dict(claim_args)
    queue_args["send_status"] = "queued"
    queued = initial_claim(**queue_args) if callable(initial_claim) else False
    current = db.get_lifecycle_send(key, CAMPAIGN, STEP, report_date)
    if current and current.get("send_status") == "sent":
        return {"status": "duplicate", "subject": subject, "report_date": report_date}
    persisted = parse_frozen(current)
    if persisted is None:
        return {"status": "not_claimed", "subject": subject, "report_date": report_date}
    # Freeze first, then acquire the short send lease with the normal CAS
    # helper. This closes the race between two first writers and preserves
    # the winner's exact body, recipient, sender, and idempotency key.
    claim_args["eligibility"] = json.dumps(persisted, sort_keys=True)
    claim_args["id"] = f"founder-report-{uuid.uuid4().hex}"
    claimed = db.insert_lifecycle_send(**claim_args)
    if not claimed:
        return {"status": "not_claimed", "subject": persisted["subject"],
                "report_date": report_date}

    # Always reread after claiming. This is the winner's immutable payload,
    # even if another builder produced a different candidate concurrently.
    current = db.get_lifecycle_send(key, CAMPAIGN, STEP, report_date)
    frozen = parse_frozen(current)
    if not frozen or current.get("send_status") != "claimed":
        if current and current.get("send_status") == "sent":
            return {"status": "duplicate", "subject": (frozen or {}).get("subject", subject),
                    "report_date": report_date}
        return {"status": "unconfirmed", "subject": subject, "report_date": report_date}
    recipient = frozen["recipient"]
    subject, html_body, text_body = frozen["subject"], frozen["html"], frozen["text"]
    idem = frozen["idempotency_key"]
    try:
        if sender is None:
            from email_service import send_email as sender
        kwargs = {"text_body": text_body, "idempotency_key": idem}
        try:
            parameters = inspect.signature(sender).parameters
        except (TypeError, ValueError):
            parameters = {}
        accepts_kwargs = any(parameter.kind == inspect.Parameter.VAR_KEYWORD
                             for parameter in parameters.values())
        if "from_email" in parameters or accepts_kwargs:
            kwargs["from_email"] = frozen["from_email"]
        if "from_name" in parameters or accepts_kwargs:
            kwargs["from_name"] = frozen["from_name"]
        result = sender(recipient, subject, html_body, **kwargs)
        provider_id = result.get("id") if isinstance(result, Mapping) else None
        if not str(provider_id or "").strip():
            db.update_lifecycle_send_status(key, CAMPAIGN, STEP, report_date, "failed")
            return {"status": "failed", "subject": subject, "report_date": report_date,
                    "reason": "provider_receipt_missing"}
        db.update_lifecycle_send_status(key, CAMPAIGN, STEP, report_date,
                                        "sent", provider_message_id=provider_id)
        persisted = db.get_lifecycle_send(key, CAMPAIGN, STEP, report_date)
        if not persisted or persisted.get("send_status") != "sent":
            return {"status": "unconfirmed", "subject": subject, "report_date": report_date}
        return {"status": "sent", "subject": subject, "report_date": report_date,
                "provider_message_id": provider_id}
    except Exception as exc:
        db.update_lifecycle_send_status(key, CAMPAIGN, STEP, report_date, "failed")
        return {"status": "failed", "subject": subject, "report_date": report_date}


__all__ = ["build_business_report", "send_business_report"]
