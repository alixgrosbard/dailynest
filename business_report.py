"""Founder-facing morning business report assembly and delivery."""

from __future__ import annotations

import hashlib
import html
import inspect
import json
import os
import uuid
from decimal import Decimal, InvalidOperation
from datetime import datetime, timedelta, timezone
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


def _read_task_pages(notion_client):
    if notion_client is None:
        return None
    try:
        return notion_client.query_database_pages(database_id="3bd4f2f9-9ec5-80d9-aa98-e9b886d68761") or []
    except Exception:
        return None


def _read_decisions(notion_client, pages=None):
    if pages is None:
        pages = _read_task_pages(notion_client)
    if pages is None:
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
        if title and url:
            items.append({"title": title, "url": url, "request_text": request_text})
    if unresolved and not items:
        return {"status": "needs_review", "items": [], "unresolved_board_count": unresolved}
    return {"status": "available", "items": items, "unresolved_board_count": unresolved}


def _decision_lines(decisions):
    """Only what is really waiting on the founder; nothing when nothing is."""
    status = str((decisions or {}).get("status") or "unavailable")
    if status == "unavailable":
        return [f"We couldn't read the work list. {BOARD_URL}"]
    if status == "needs_review":
        count = (decisions or {}).get("unresolved_board_count") or 0
        return [f"{count} card(s) are waiting on you. {BOARD_URL}"]
    items, omitted = _cap((decisions or {}).get("items"))
    lines = []
    for item in items:
        ask = _text(item.get("request_text"))
        lines.append(f"{item.get('title')}{': ' + ask if ask else ''} ({item.get('url')})")
    if omitted:
        lines.append(f"{omitted} more are on the work list. {BOARD_URL}")
    return lines


def _avg_text(value):
    return "no earlier days to compare" if value is None else f"{value:.0f} a day the week before"


def _trend_text(now, before):
    if before is None:
        return "no earlier days to compare"
    rounded = round(before)
    if now > before + 0.5:
        return f"up from {rounded} a day"
    if now < before - 0.5:
        return f"down from {rounded} a day"
    return f"about the same as the week before ({rounded} a day)"


def _day_label(report_date):
    try:
        from datetime import date as _date
        day = _date.fromisoformat(str(report_date)[:10])
        return day.strftime("%a %b ") + str(day.day)
    except Exception:
        return _text(report_date)


def _quality_lines(trends, delivery, quality):
    lines = []
    if delivery.get("status") == "unavailable":
        lines.append("We couldn't check yesterday's deliveries.")
    else:
        line = f"{delivery.get('delivered')} of {delivery.get('submitted')} letters were delivered."
        if delivery.get("failed"):
            line += f" {delivery['failed']} failed."
        lines.append(line)
    if isinstance(quality, Mapping) and quality.get("status") == "unavailable":
        lines.append("We couldn't confirm a fact-check result for yesterday's letters.")
    elif isinstance(quality, Mapping) and quality.get("total"):
        reviewed, total = int(quality.get("reviewed") or 0), int(quality.get("total") or 0)
        if reviewed < total:
            lines.append(f"{reviewed} of {total} delivered letters had some fact-checking; "
                         "the rest were not checked. Checked letters may still have unchecked parts.")
        elif quality.get("status") == "partial":
            lines.append(f"All {total} delivered letters had some fact-checking, "
                         "but some parts were not checked.")
    if not isinstance(trends, Mapping) or trends.get("status") != "complete":
        lines.append("We couldn't grade yesterday's letters, so there's no quality number today.")
        return lines
    lines.append(
        f"{trends['with_mistake']} of {trends['checked']} families with graded letters had a mistake "
        f"a parent would notice ({_avg_text(trends.get('week_avg_with_mistake'))}). "
        "This counts families, not every letter sent.")
    if trends.get("unread"):
        lines.append("Not counted, because it couldn't be read: " + ", ".join(trends["unread"]) + ".")
    return lines


def _trend_lines(trends):
    if not isinstance(trends, Mapping) or trends.get("status") != "complete":
        return ["No trend today: the letters weren't graded."]
    lines = []
    for kind in (trends.get("kinds") or [])[:7]:
        now = int(kind.get("families") or 0)
        unit = "family" if now == 1 else "families"
        lines.append(f"{kind['label']}: {now} {unit}, {_trend_text(now, kind.get('week_avg'))}.")
    return lines or ["No mistakes found in the letters we graded."]


def _work_lines(work, repair):
    fixed, nxt = [], []
    if not isinstance(work, Mapping) or work.get("status") == "unavailable":
        fixed.append("We couldn't read the Production Log.")
        nxt.append(f"We couldn't read the work list. {BOARD_URL}")
    else:
        if work.get("shipped_unavailable"):
            fixed.append("We couldn't read the Production Log.")
        shipped = work.get("shipped") or []
        for item in shipped[:3]:
            where = "Live" if item.get("live") else "Merged, goes live at the next deploy"
            fixed.append(f"{where}: {item['title']}")
        shipped_more = max(0, len(shipped) - 3) + int(work.get("shipped_more") or 0)
        if shipped_more:
            fixed.append(f"And {shipped_more} more on the Production Log.")
        if not fixed:
            fixed.append("Nothing new merged or went live this week.")
        if work.get("next_unavailable"):
            nxt.append(f"We couldn't read the work list. {BOARD_URL}")
        next_items = work.get("next") or []
        for item in next_items[:3]:
            nxt.append(f"{item['title']} ({item['where']})")
        next_more = max(0, len(next_items) - 3) + int(work.get("next_more") or 0)
        if next_more:
            nxt.append(f"And {next_more} more in progress.")
        if not nxt:
            nxt.append("Nothing is being worked on right now.")
        nxt.append(f"Full list: {BOARD_URL}")
    if isinstance(repair, Mapping) and repair.get("status") in ("complete", "partial"):
        corrections = int(repair.get("correction_pending") or 0)
        if corrections:
            nxt.append(f"{corrections} possible parent correction(s) need separate review. "
                       "No parent email will be sent without approval.")
        nxt.append(
            f"Mistake groups tracked: {repair.get('new', 0)} new, {repair.get('active', 0)} being fixed, "
            f"{repair.get('proven', 0)} fixed and proven, {repair.get('repeated', 0)} came back.")
    return fixed, nxt


def _plural(n, one, many):
    return f"{n} {one if n == 1 else many}"


def _fix_check_lines(fix_check):
    """Are the fixes we shipped still working? Never a zero or an all-fine
    when the check did not run."""
    unavailable = ["We couldn't check whether fixes are holding."]
    if not isinstance(fix_check, Mapping) or fix_check.get("status") not in ("complete", "partial"):
        return unavailable
    checked = int(fix_check.get("letters_checked") or 0)
    total = int(fix_check.get("letters_total") or 0)
    if checked <= 0:
        return unavailable
    lines = []
    came_back = [item for item in (fix_check.get("came_back") or []) if isinstance(item, Mapping)]
    shown, extra = _cap(came_back, 5)
    for item in shown:
        families = int(item.get("families") or 0)
        examples = "; ".join(
            f'{_text(ex.get("family"))}: "{_quote_text(ex.get("quote"))}"'
            for ex in (item.get("examples") or [])[:2] if isinstance(ex, Mapping))
        lines.append(
            f"Came back: {_text(item.get('fix'))}. Seen in "
            f"{_plural(families, 'family', 'families')} yesterday"
            + (f", e.g. {examples}" if examples else "") + ".")
    if extra:
        lines.append(f"And {extra} more.")
    checklist = fix_check.get("checklist") or {}
    back_new = sum(1 for item in came_back if item.get("new"))
    back_old = len(came_back) - back_new
    holding_new = max(0, int(checklist.get("new") or 0) - back_new)
    holding_old = max(0, int(checklist.get("older") or 0) - back_old)
    parts = []
    if holding_new and holding_old:
        parts.append(f"{_plural(holding_new, 'fix', 'fixes')} from this week and "
                     f"{_plural(holding_old, 'older one', 'older ones')}")
    elif holding_new:
        parts.append(f"{_plural(holding_new, 'fix', 'fixes')} from this week")
    elif holding_old:
        parts.append(_plural(holding_old, "older fix", "older fixes"))
    if parts:
        lines.append(f"{parts[0]} still holding in {_plural(checked, 'letter', 'letters')}.")
    if fix_check.get("status") == "partial" or checked < total:
        lines.append(f"Not every letter was checked ({checked} of {total}).")
    return lines


def _quote_text(value, limit=140):
    text = _text(value).replace('"', "'")
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "\u2026"


def _alert_lines(alert_health):
    lines = []
    if alert_health.get("status") == "unavailable":
        return ["We couldn't check founder alerts."]
    issues = alert_health.get("issues") or []
    if alert_health.get("truncated"):
        lines.append("Some older founder alerts were not checked.")
    if issues:
        grouped = {}
        for issue in issues:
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
            lines.append(f"{count} alert(s) for {_text(label)}: {message}")
        lines.append(f"Work record: {FOUNDER_WORK_RECORD_URL}")
    return lines


def _decision_summary_lines(decisions, repair):
    lines = _decision_lines(decisions)
    repair_unavailable = (not isinstance(repair, Mapping)
                          or repair.get("status") not in ("complete", "partial"))
    needs_ok = (int(repair.get("needs_ok") or 0) if isinstance(repair, Mapping)
                and repair.get("status") in ("complete", "partial") else 0)
    correction_ok = (int(repair.get("correction_approval_pending") or 0)
                     if isinstance(repair, Mapping)
                     and repair.get("status") in ("complete", "partial") else 0)
    if needs_ok:
        proposal_word = "proposal" if needs_ok == 1 else "proposals"
        verb = "awaits" if needs_ok == 1 else "await"
        lines.insert(0, f"{needs_ok} specific repair {proposal_word} {verb} your OK. "
                     "Each request comes in a separate email; approval starts the repair, not a parent send.")
    if correction_ok:
        draft_word = "draft" if correction_ok == 1 else "drafts"
        verb = "awaits" if correction_ok == 1 else "await"
        mail_word = "an email" if correction_ok == 1 else "separate emails"
        lines.insert(0, f"{correction_ok} parent correction {draft_word} {verb} your OK in {mail_word}. "
                     "No parent message sends automatically.")
    if repair_unavailable:
        lines.insert(0, "We couldn't check repair approvals today.")
    if not lines:
        lines = ["No decision needed in this report.",
                 "A specific repair request will arrive in a separate email."]
    return lines


def _proof_lines(repair, fix_check):
    if not isinstance(repair, Mapping) or repair.get("status") not in ("complete", "partial"):
        lines = ["We couldn't confirm which repairs were proven in later delivered letters."]
    else:
        proven = int(repair.get("proven") or 0)
        if proven:
            group_word = "group is" if proven == 1 else "groups are"
            lines = [f"{proven} mistake {group_word} fixed and proven in later delivered letters."]
        else:
            lines = ["No repair from this queue has been proven in a later delivered letter yet."]
    if isinstance(fix_check, Mapping) and fix_check.get("status") in ("complete", "partial"):
        checked = int(fix_check.get("letters_checked") or 0)
        total = int(fix_check.get("letters_total") or 0)
        checklist = fix_check.get("checklist") or {}
        if checked and (int(checklist.get("new") or 0) + int(checklist.get("older") or 0)):
            recurring = len(fix_check.get("came_back") or [])
            fix_word = "fix" if recurring == 1 else "fixes"
            lines.append(f"{recurring} earlier {fix_word} showed up again in {checked} checked letters."
                         if recurring else f"No earlier fix showed up again in {checked} checked letters.")
            if fix_check.get("status") == "partial" or checked < total:
                lines.append("Not every letter was checked.")
    return lines


def _business_lines(engagement, activation, finances):
    lines = []
    totals = (engagement or {}).get("totals") or {}
    if engagement.get("status") == "unavailable" or not totals.get("current_sent"):
        lines.append("Opens: we couldn't measure them this time.")
    else:
        now = round(100 * totals["current_opened"] / totals["current_sent"])
        line = f"Opens: {now}% of letters in the last two weeks had a recorded open"
        if totals.get("previous_sent"):
            before = round(100 * totals["previous_opened"] / totals["previous_sent"])
            line += f", compared with {before}% the two weeks before"
        flagged = len(engagement.get("flagged") or [])
        line += "." + (f" {flagged} families are opening much less than before." if flagged else "")
        lines.append(line)
    if activation.get("status") == "unavailable":
        lines.append("Signups: we couldn't check them.")
    else:
        parts = []
        if activation.get("new_households") is not None:
            parts.append(f"{activation['new_households']} new households")
        if activation.get("first_deliveries") is not None:
            parts.append(f"{activation['first_deliveries']} first letters")
        stuck = activation.get("stuck") or []
        if stuck:
            names = ", ".join(_text(item.get("email")) for item in stuck[:5])
            more = f" and {len(stuck) - 5} more" if len(stuck) > 5 else ""
            parts.append(f"{len(stuck)} started but never connected Gmail ({names}{more})")
        suffix = " (may be incomplete)" if activation.get("status") == "partial" else ""
        lines.append("Signups: " + ("; ".join(parts) or "nothing to report") + "." + suffix)
    if finances.get("status") == "unavailable":
        lines.append("Money: we couldn't check payments or cancellations.")
    else:
        parts = []
        if finances.get("payments") is not None:
            parts.append(f"{finances['payments']} payments")
        if finances.get("failed_payments"):
            parts.append(f"{finances['failed_payments']} failed with no later success")
        if finances.get("cancellations_scheduled") is not None:
            parts.append(f"{finances['cancellations_scheduled']} cancellations scheduled, "
                         f"{finances.get('cancellations_effective', 0)} took effect")
        suffix = " (may be incomplete)" if finances.get("status") == "partial" else ""
        lines.append("Money: " + ("; ".join(parts) or "nothing to report") + "." + suffix)
        lines.extend(_paid_amount_lines(finances.get("amount_by_currency") or {}))
    return lines


def _subject(report_date, decisions, repair):
    label = _day_label(report_date)
    needs_ok = (int(repair.get("needs_ok") or 0) if isinstance(repair, Mapping)
                and repair.get("status") in ("complete", "partial") else 0)
    correction_ok = (int(repair.get("correction_approval_pending") or 0)
                     if isinstance(repair, Mapping)
                     and repair.get("status") in ("complete", "partial") else 0)
    status = (decisions or {}).get("status") if isinstance(decisions, Mapping) else None
    if needs_ok or correction_ok or (decisions or {}).get("items"):
        state = "decision needed"
    elif status != "available" or not isinstance(repair, Mapping) or repair.get("status") not in ("complete", "partial"):
        state = "decisions need checking"
    else:
        state = "no decision needed"
    return f"DailyNest report, {label}: {state}"


_LINK_NAMES = ((BOARD_URL, "Open the work list"), (FOUNDER_WORK_RECORD_URL, "Open the work record"))


def _html_line(line):
    safe_line = _safe(line)
    for url, name in _LINK_NAMES:
        safe_url = _safe(url)
        if safe_url in safe_line:
            safe_line = safe_line.replace(safe_url, f'<a href="{safe_url}" style="color:#4A7AE5;">{name}</a>')
    return safe_line


def _editor_lines(editor):
    """The open-ended read of the whole day (editor_read.py). Alix
    2026-10-05: the check "can't be so prescriptive, it has to be smart"."""
    try:
        from editor_read import section_lines
        return section_lines(editor)
    except Exception as exc:  # noqa: BLE001
        return [f"The editor's read could not be rendered ({exc}). Not a clean bill."]


def _standard_lines(standard, coverage):
    """The letter standard's nightly number and how much mail the writer
    read, side by side. Each half says so when it cannot be read."""
    lines = []
    try:
        import letter_standard_nightly as _lsn
        lines += _lsn.report_lines(standard if isinstance(standard, Mapping) else None)
    except Exception:
        lines.append("We couldn't read the letter standard's grades for yesterday.")
    try:
        import writer_plan_report as _wpr
        lines += _wpr.report_lines(coverage)
    except Exception:
        lines.append("We couldn't tell how much of yesterday's mail the writer read.")
    return lines


def _letter_change_lines(letter_changes):
    try:
        from letter_change_alarm import lines
        return lines(letter_changes)
    except Exception:
        return ["We couldn't count the automatic changes to letters this time."]


def _renewal_plan_for_day(db, target_day, observed):
    """Read a customer-local send plan without scheduling or sending mail."""
    try:
        from gmail_renewal_outreach import preview_renewal_sends
        rows = preview_renewal_sends(db, target_day, now=observed)
        return {"status": "available", "target_day": target_day.isoformat(),
                "items": list(rows)}
    except Exception:
        return {"status": "unavailable", "target_day": target_day.isoformat(),
                "items": []}


def _renewal_risk_roster(db, now):
    """Read every continuing account, including problems with no due send."""
    observed = now or datetime.now(ET)
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=ET)
    observed_date = observed.astimezone(ET).date().isoformat()
    try:
        from gmail_renewal_outreach import renewal_risk_roster
        return {"status": "available", "observed_date": observed_date,
                "items": list(renewal_risk_roster(db, now=observed))}
    except Exception:
        return {"status": "unavailable", "observed_date": observed_date, "items": []}


def _renewal_customer_help(db, now):
    """Small persistent help queue from the full account census, never a send."""
    try:
        from gmail_renewal_customer_tracker import build_customer_tracker
        tracker = build_customer_tracker(db, now=now)
        items = []
        for row in tracker["rows"]:
            service = row.get("service") or {}
            help_item = row.get("help") or {}
            reason = (row.get("next_plan") or {}).get("hold_reason")
            if help_item.get("reason") in ("personal_help_needed", "access_reservation_needs_review"):
                reason = help_item["reason"]
            coverage_case = bool(service.get("billing_entitled_in_app") and not service.get("active"))
            continuing = service.get("eligible_for_outreach")
            if not (continuing or coverage_case):
                continue
            if not (coverage_case or help_item.get("priority") == "urgent" or reason in
                    ("personal_help_needed", "send_needs_review", "first_send_time_unknown", "access_reservation_needs_review")):
                continue
            state = (row.get("connection") or {}).get("state")
            if reason == "access_reservation_needs_review":
                action = "An access-email reservation has an unconfirmed outcome; review before any retry."
            elif coverage_case:
                action = "Stored service entitlement exists, but the app account is inactive; verify coverage."
                if state == "reauth_required":
                    action += " Gmail also requires reconnection."
            elif state == "reauth_required":
                action = "Gmail requires reconnection; offer personal help now."
            elif help_item.get("priority") == "urgent":
                action = "No saved Gmail connection; verify the account and offer personal help."
            elif reason == "personal_help_needed":
                action = "Reminder sequence is finished; offer personal help."
            else:
                action = "An earlier send has no clear receipt or send time; review before retrying."
            items.append({"customer_name": row.get("customer_name") or "", "email": row.get("email") or "",
                          "priority": help_item.get("priority") or "review",
                          "due_at": help_item.get("due_at"), "action": action,
                          "coverage_case": coverage_case})
        return {"status": "available", "items": items}
    except Exception:
        return {"status": "unavailable", "items": []}


def _renewal_customer_help_lines(queue):
    if not queue:
        return []
    if queue.get("status") != "available":
        return ["Personal Gmail help: we couldn't check the full account list; coverage is unverified."]
    items = queue.get("items") or []
    if not items:
        return []
    lines = [f"Personal Gmail help: {len(items)} account(s) need action, based on saved app evidence. "
             "An estimated date does not prove Gmail stopped."]
    shown, omitted = _cap(items, limit=6)
    for item in shown:
        who = _text(item.get("customer_name")) or _text(item.get("email")) or "Customer unknown"
        email = _text(item.get("email"))
        identity = f"{who} ({email})" if email and who.lower() != email.lower() else who
        action = _text(item.get("action"))
        if not action:
            action = "Gmail connection or reminder outcome needs personal review."
        lines.append(f"{identity}: {action}")
    if omitted:
        lines.append(f"{omitted} more actionable accounts are listed in the private customer renewal table.")
    return lines


def _renewal_risk_lines(roster):
    """The Gmail access roster, grouped so a person can read it (2026-11-01).

    Four groups, each only when it has rows: deadline inside two weeks, cut
    off from Gmail now, needs a person (held, with the reason in words), and
    deadline 15 to 30 days out. Every listed family carries which reminders
    actually went and whether the reminder block is in their briefing. Rows
    further out are counted, not listed.
    """
    help_lines = _renewal_customer_help_lines((roster or {}).get("customer_help"))
    if (roster or {}).get("status") != "available":
        return ["We couldn't check all continuing accounts for Gmail renewal risk."] + help_lines
    items = [row for row in ((roster or {}).get("items") or []) if isinstance(row, Mapping)]
    unresolved = [row for row in items if row.get("fresh_google_consent") is not True]
    lines = [f"Gmail access watch: {len(items)} continuing account(s); "
             f"{len(unresolved)} with no new Google connection observed for this cycle. "
             "A new connection does not confirm that ongoing access was selected."]
    monitors = [row for row in items if row.get("hold_reason") == "grant_duration_unknown"
                and row.get("fresh_google_consent") is True]
    if monitors:
        lines.append(f"{len(monitors)} new Google connection(s) seen with no end date reported. "
                     "We keep monitoring these accounts.")
    try:
        observed_day = datetime.fromisoformat(_text(roster.get("observed_date"))).date()
    except (TypeError, ValueError):
        observed_day = None
    try:
        from renewal_banner import LEAD_DAYS as _lead_days
    except Exception:                       # noqa: BLE001
        _lead_days = 21
    groups = {"soon": [], "cut_off": [], "held": [], "later": []}
    for item in items:
        if item in monitors:
            continue
        days_left = None
        try:
            deadline_day = datetime.fromisoformat(_text(item.get("deadline"))).date()
            if observed_day:
                days_left = (deadline_day - observed_day).days
            approaching = bool(observed_day and 0 <= days_left <= 30)
        except (TypeError, ValueError):
            approaching = False
        if not (item.get("status") in ("needs_attention", "planned")
                or item.get("local_send_at") or approaching):
            continue
        who = _text(item.get("customer_name")) or _text(item.get("email")) or "Customer unknown"
        email = _text(item.get("email"))
        identity = f"{who} ({email})" if email and email.lower() != who.lower() else who
        deadline = _text(item.get("deadline"))
        source = _text(item.get("deadline_source"))
        deadline_label = (f"Gmail disconnected on {deadline}" if source == "recovery"
                          else f"Google deadline {deadline}" if source == "google_notice"
                          else f"deadline from Google's grant {deadline}" if source == "google_grant"
                          else f"estimated deadline {deadline}") if deadline else "deadline unknown"
        status = _text(item.get("status"))
        hold_key = _text(item.get("hold_reason"))
        if hold_key == "deadline_passed" and source in ("signup_estimate", "consent_estimate"):
            hold_key = "expired_estimate"
        reason = _RENEWAL_HOLD_REASONS.get(hold_key)
        if status == "consent_observed":
            action = "new Google connection seen"
        elif reason:
            action = f"needs attention: {reason}"
        elif status == "needs_attention":
            action = "needs attention: connection or send checks need review"
        else:
            action = "waiting for the next reminder date"
        if item.get("local_send_at"):
            action += f"; {_renewal_stage_label(item)} target {_text(item.get('local_send_at'))[:10]} at {_renewal_time_label(item)}"
        line = f"{identity}: {deadline_label}; {action}; {_renewal_evidence(item)}"
        if source != "recovery":
            line += f"; {_renewal_sent_history(item)}"
            if (days_left is not None and -1 <= days_left <= _lead_days
                    and status != "consent_observed"):
                line += "; reminder in every briefing"
        line += "."
        if source == "recovery":
            groups["cut_off"].append(line)
        elif status == "needs_attention":
            groups["held"].append(line)
        elif days_left is not None and days_left <= 14:
            groups["soon"].append(line)
        else:
            groups["later"].append(line)
    for key, heading in (("soon", "Deadline inside two weeks"),
                         ("cut_off", "Cut off from Gmail now"),
                         ("held", "Needs a person"),
                         ("later", "Deadline 15 to 30 days out")):
        if groups[key]:
            lines.append(f"{heading} ({len(groups[key])}):")
            lines.extend(groups[key])
    return lines + help_lines


def _renewal_sent_history(item):
    """'emails sent: 1 on Oct 8, 2 on Oct 22' or 'no reminder email sent yet'."""
    sent = item.get("sent_days")
    if not isinstance(sent, Mapping) or not sent:
        return "no reminder email sent yet"
    def _pretty(day):
        day = _text(day)
        try:
            return datetime.fromisoformat(day).strftime("%b %-d")
        except (TypeError, ValueError):
            return day or "day unknown"
    stages = [s for s in sent if str(s).isdigit()]
    parts = [f"{stage} on {_pretty(sent[stage])}" for stage in sorted(stages, key=int)]
    out = ("emails sent: " + ", ".join(parts)) if parts else "no reminder email sent yet"
    if sent.get("text"):
        out += f"; text sent {_pretty(sent['text'])}"
    return out

def _tomorrow_renewal_plan(db, now):
    observed = now or datetime.now(ET)
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=ET)
    target_day = observed.astimezone(ET).date() + timedelta(days=1)
    return _renewal_plan_for_day(db, target_day, observed)


def _yesterday_renewal_plan(db, now):
    observed = now or datetime.now(ET)
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=ET)
    target_day = observed.astimezone(ET).date() - timedelta(days=1)
    # Historical totals come from the durable send ledger and provider events.
    # The live planner is retained only as a hint about sends that may need review.
    return _renewal_history_for_day(db, target_day, observed)


def _renewal_history_for_day(db, target_day, observed):
    from business_report_data import _read_query, _as_datetime, _email
    import db_portable

    start = datetime.combine(target_day, datetime.min.time(), tzinfo=timezone.utc) - timedelta(days=1)
    end = start + timedelta(days=4)
    lo, hi = (start.replace(tzinfo=None).isoformat(timespec="seconds"),
              end.replace(tzinfo=None).isoformat(timespec="seconds"))
    try:
        sends = _read_query(db, """SELECT s.id, s.user_id, s.campaign, s.step,
                    s.episode_id, s.send_status, s.provider_message_id, s.created_at,
                    u.email, u.timezone
                FROM lifecycle_sends s LEFT JOIN users u ON u.id=s.user_id
                WHERE s.campaign IN ('gmail_renewal','gmail_renewal_recovery','gmail_renewal_personal_help')
                  AND s.created_at >= {lo} AND s.created_at < {hi}
                ORDER BY s.created_at""".format(
                    lo=db_portable.ts("?", db), hi=db_portable.ts("?", db)), (lo, hi))
        event_stamp = db_portable.ts("COALESCE(occurred_at,received_at)", db)
        events = _read_query(db, f"""SELECT resend_message_id,event_type,recipient_email,user_id,
                    occurred_at,received_at FROM email_events
                WHERE {event_stamp} >= {db_portable.ts('?', db)}
                  AND {event_stamp} < {db_portable.ts('?', db)}""", (lo, hi))
        cycles = _read_query(db, """SELECT user_id,expiry_date,link_opened_at,consent_completed_at
                FROM gmail_renewal_cycles WHERE link_opened_at IS NOT NULL OR consent_completed_at IS NOT NULL""")
        outreach = _read_query(db, """SELECT user_id,expiry_date,link_opened_at,consent_completed_at
                FROM gmail_renewal_outreach WHERE link_opened_at IS NOT NULL OR consent_completed_at IS NOT NULL""")
    except Exception:
        return {"status": "unavailable", "target_day": target_day.isoformat(), "items": []}

    by_message = {}
    for event in events:
        key = (str(event.get("resend_message_id") or "").strip(), _email(event.get("recipient_email")))
        by_message.setdefault(key, []).append(event)
    consent_rows = cycles + outreach
    observed_utc = observed.astimezone(timezone.utc) if observed.tzinfo else observed.replace(tzinfo=ET).astimezone(timezone.utc)
    counts = {"accepted": 0, "delivered": 0, "opened": 0, "clicked": 0,
              "bounced": 0, "provider_failed": 0, "provider_unknown": 0,
              "send_failed": 0, "send_unknown": 0, "unclassified": 0,
              "button_visits": 0, "consent_completed": 0}
    seen_buttons, seen_completions = set(), set()
    classified_sends = 0
    has_recovery = False
    for send in sends:
        try:
            if not send.get("email") or not send.get("timezone"):
                counts["unclassified"] += 1
                continue
            zone = ZoneInfo(_text(send.get("timezone")))
            sent_candidates = [e for e in by_message.get((str(send.get("provider_message_id") or "").strip(),
                _email(send.get("email"))), []) if not e.get("user_id") or str(e.get("user_id")) == str(send.get("user_id"))]
            sent_events = [e for e in sent_candidates if str(e.get("event_type") or "").lower() == "email.sent"
                           and (stamp := _as_datetime(e.get("occurred_at") or e.get("received_at")))
                           and stamp <= observed_utc]
            # created_at is the durable claim time; provider sent time is more exact when present.
            sent_at = max((_as_datetime(e.get("occurred_at")) for e in sent_events
                           if _as_datetime(e.get("occurred_at"))), default=None)
            sent_at = sent_at or _as_datetime(send.get("created_at"))
            if not sent_at or sent_at.astimezone(zone).date() != target_day:
                continue
        except Exception:
            counts["unclassified"] += 1
            continue
        classified_sends += 1
        provider_id = str(send.get("provider_message_id") or "").strip()
        accepted = str(send.get("send_status") or "").lower() == "sent" and bool(provider_id)
        if not accepted:
            status = str(send.get("send_status") or "").lower()
            if status in ("failed", "suppressed"):
                counts["send_failed"] += 1
            elif status in ("unknown", "claimed", "needs_attention") or not provider_id:
                counts["send_unknown"] += 1
            continue
        counts["accepted"] += 1
        events_for_send = [e for e in by_message.get((provider_id, _email(send.get("email"))), [])
                           if not e.get("user_id") or str(e.get("user_id")) == str(send.get("user_id"))]
        kinds = {str(e.get("event_type") or "").lower() for e in events_for_send
                 if (event_at := _as_datetime(e.get("occurred_at") or e.get("received_at")))
                 and sent_at <= event_at <= observed_utc}
        if kinds & {"email.delivered", "delivered"}:
            counts["delivered"] += 1
        if kinds & {"email.opened", "opened"}:
            counts["opened"] += 1
        if kinds & {"email.clicked", "clicked"}:
            counts["clicked"] += 1
        if kinds & {"email.bounced", "bounced"}:
            counts["bounced"] += 1
        if kinds & {"email.failed", "failed", "email.suppressed", "suppressed"}:
            counts["provider_failed"] += 1
        if not kinds & {"email.delivered", "delivered", "email.bounced", "bounced",
                        "email.failed", "failed", "email.suppressed", "suppressed"}:
            counts["provider_unknown"] += 1
        episode = str(send.get("episode_id") or "")
        expiry = episode
        recovery_send = (send.get("campaign") == "gmail_renewal_recovery" or
                         send.get("campaign") == "gmail_renewal_personal_help" and len(episode) > 10)
        if recovery_send:
            has_recovery = True
            event_at = _as_datetime(episode)
            if not event_at:
                continue
            expiry = event_at.astimezone(zone).date().isoformat()
        cycle_key = (str(send.get("user_id")), expiry)
        matched_proofs = []
        for proof in consent_rows:
            if str(proof.get("user_id")) != str(send.get("user_id")):
                continue
            if str(proof.get("expiry_date")) != expiry:
                continue
            opened_at = _as_datetime(proof.get("link_opened_at"))
            completed_at = _as_datetime(proof.get("consent_completed_at"))
            matched_proofs.append((opened_at, completed_at))
        # Recovery visits carry only a date, so the exact disconnect episode
        # cannot be proven even when that marker was saved after this send.
        if not recovery_send and any(
                opened_at and sent_at <= opened_at <= observed_utc for opened_at, _ in matched_proofs):
            if cycle_key not in seen_buttons:
                counts["button_visits"] += 1
                seen_buttons.add(cycle_key)
        if any(completed_at and sent_at <= completed_at <= observed_utc
               for _, completed_at in matched_proofs) and cycle_key not in seen_completions:
            counts["consent_completed"] += 1
            seen_completions.add(cycle_key)
    # A planner row is not evidence of a historical send. Use it only for a cautious follow-up warning.
    projection = _renewal_plan_for_day(db, target_day, observed)
    return {"status": "partial" if counts["unclassified"] else "available",
            "target_day": target_day.isoformat(), "items": [], "historical_rows": classified_sends,
            "projection_status": projection.get("status"),
            "projection_items": projection.get("items", []) if projection.get("status") == "available" else [],
            "button_visit_scope": "preventive_only" if has_recovery else "recorded_cycles",
            "recovery_button_visits": None if has_recovery else 0,
            **counts}


def _renewal_stage_label(item):
    kind = "Reconnect" if item.get("deadline_source") == "recovery" else "Email"
    return f"{kind} {_text(item.get('stage'))}"


def _renewal_time_label(item):
    stamp = item.get("local_send_at")
    zone = _text(item.get("timezone"))
    try:
        local = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        if not local.tzinfo or not zone:
            return "local time unavailable"
        local = local.astimezone(ZoneInfo(zone))
        return f"{local.strftime('%I:%M %p').lstrip('0')} {local.strftime('%Z')}"
    except (ValueError, TypeError, KeyError):
        return "local time unavailable"


def _renewal_evidence(item):
    """Email tracking is a report, not evidence that Google access renewed."""
    bits = []
    for field, label in (("opened", "open"), ("clicked", "button click")):
        if item.get(field) is True:
            bits.append(f"{label} reported")
        elif item.get(field) is False:
            bits.append(f"no {label} reported")
        else:
            bits.append(f"{label} unknown")
    renewed = item.get("fresh_google_consent")
    if renewed is True:
        bits.append("new Google connection seen")
    elif renewed is False:
        bits.append("no new Google connection seen")
    else:
        bits.append("Google connection result unknown")
    return "; ".join(bits)


_RENEWAL_HOLD_REASONS = {
    "copy_not_approved": "email wording awaits approval",
    "automation_disabled": "automatic sending is off",
    "send_needs_review": "earlier send needs review",
    "missing_email_or_timezone": "customer email or time zone is missing",
    "invalid_timezone": "customer time zone is invalid",
    "inactive_or_not_onboarded": "account is inactive or setup is incomplete",
    "opted_out_or_suppressed": "customer opted out or email is suppressed",
    "gmail_disconnected_or_service_stopped": "Gmail is disconnected or service is stopped",
    "gmail_not_connected": "Gmail is not connected",
    "service_not_active": "not a current customer (no briefing in two weeks and no active plan)",
    "renewal_observed": "renewed through Google's own email; nothing more to send",
    "no_delivered_briefing": "no delivered briefing is recorded",
    "no_recent_delivered_briefing": "no recent delivered briefing is recorded",
    "unreadable_briefing_time": "briefing delivery time could not be checked",
    "renewal_completed": "new Google connection already seen",
    "first_email_not_sent": "first email is not recorded as sent",
    "timezone_unknown": "customer time zone is unknown",
    "time_zone_unknown": "customer time zone is unknown",
    "gmail_disconnected": "Gmail is disconnected",
    "opted_out": "customer opted out",
    "suppressed": "customer email is suppressed",
    "already_renewed": "new Google connection already seen",
    "deadline_passed": "the deadline passed with no final reminder sent; the reconnect letter and personal help take over",
    "expiry_unknown": "Gmail deadline is unknown",
    "deadline_unknown": "Gmail deadline is unknown",
    "expired_estimate": "estimated Gmail deadline has passed",
    "deadline_needs_review": "Gmail deadline needs review before another reminder",
    "first_send_time_unknown": "first reminder send time needs review",
    "already_sent": "this reminder was already sent",
    "non_gmail_waitlist": "account is not connected through Gmail",
    "reconnect_history_unavailable": "previous reconnect sends could not be checked",
    "personal_help_needed": "reconnect reminders are complete; personal help is needed",
    "recovery_followup_sent": "both reconnect reminders were sent; waiting for a new connection",
    "grant_duration_unknown": "new Google connection seen; Google did not report when access ends",
    "no_active_service": "service is not active",
}


def _renewal_lines(plan):
    target_day = _text((plan or {}).get("target_day"))
    if (plan or {}).get("status") != "available":
        return [f"We couldn't confirm the Gmail renewal plan for {target_day or 'tomorrow'}. No send is confirmed by this report."]
    rows = [row for row in ((plan or {}).get("items") or []) if isinstance(row, Mapping)]
    planned = [row for row in rows if row.get("status") == "planned"]
    held = [row for row in rows if row.get("status") == "held"]
    already_sent = [row for row in rows if row.get("status") == "sent"]
    lines = [f"Tomorrow ({target_day}): {len(planned)} Gmail renewal email(s) planned. Each will be checked again before sending."]
    for item in planned:
        who = _text(item.get("customer_name")) or _text(item.get("email")) or "Customer unknown"
        email = _text(item.get("email"))
        identity = f"{who} ({email})" if email and email.lower() != who.lower() else who
        lines.append(f"{_renewal_stage_label(item)} to {identity} at {_renewal_time_label(item)}: {_renewal_evidence(item)}.")
    if held:
        lines.append(f"Held, not set to send: {len(held)} email(s).")
        for item in held:
            who = _text(item.get("customer_name")) or _text(item.get("email")) or "Customer unknown"
            email = _text(item.get("email"))
            identity = f"{who} ({email})" if email and email.lower() != who.lower() else who
            reason = _RENEWAL_HOLD_REASONS.get(_text(item.get("hold_reason")),
                                               "send checks did not pass")
            lines.append(f"{_renewal_stage_label(item)} for {identity}: {reason}. "
                         f"Target {_renewal_time_label(item)}; {_renewal_evidence(item)}.")
    if already_sent:
        lines.append(f"Already sent: {len(already_sent)} email(s), so they are not in tomorrow's plan.")
    return lines


def _renewal_yesterday_lines(plan):
    """Warn about due mail without a provider receipt, using a read-only plan.

    This is a projection using today's safeguards; it cannot reconstruct a
    past flag or account state. A provider receipt does not prove delivery.
    """
    day = _text((plan or {}).get("target_day"))
    if (plan or {}).get("status") not in ("available", "partial"):
        return [f"We couldn't check yesterday's Gmail renewal sends ({day or 'date unknown'})."]
    if "accepted" in plan:
        projection_items = [row for row in (plan.get("projection_items") or []) if isinstance(row, Mapping)]
        projection_unavailable = plan.get("projection_status") != "available"
        if (not plan.get("historical_rows") and not plan.get("unclassified") and
                not projection_items and not projection_unavailable):
            return []
        button_label = ("newly recorded preventive renewal-button visits" if
                        plan.get("button_visit_scope") == "preventive_only" else
                        "newly recorded first renewal-button visits")
        lines = [f"Yesterday ({day}): {plan.get('accepted', 0)} accepted by the email provider; "
                 f"{plan.get('delivered', 0)} delivered, {plan.get('opened', 0)} opened, "
                 f"{plan.get('clicked', 0)} reported email link clicks, {plan.get('button_visits', 0)} {button_label}, "
                 f"and {plan.get('consent_completed', 0)} completed Google consent(s). "
                 "Opens and clicks are provider reports, not proof that someone read or renewed. These cohort results are current as of this report. Acceptance means a provider message ID was saved; delivery and consent are separate records."]
        if plan.get("button_visit_scope") == "preventive_only":
            lines.append("Recovery renewal-button visits are unmeasured: saved visits identify only a date, not the disconnect episode.")
        if plan.get("bounced"):
            lines.append(f"{plan['bounced']} bounced at the provider.")
        if plan.get("provider_failed"):
            lines.append(f"{plan['provider_failed']} provider failed or suppressed.")
        if plan.get("provider_unknown"):
            lines.append(f"{plan['provider_unknown']} accepted message(s) have no provider delivery result recorded.")
        if plan.get("send_failed"):
            lines.append(f"{plan['send_failed']} send attempt(s) failed before provider acceptance.")
        if plan.get("send_unknown"):
            lines.append(f"{plan['send_unknown']} send attempt(s) have an unknown or incomplete result.")
        if plan.get("unclassified"):
            lines.append(f"We could not place {plan['unclassified']} send attempt(s) on a local calendar day because account details were missing.")
        if plan.get("status") == "partial":
            lines.append("Some historical sends could not be classified, so these totals may be incomplete.")
        if projection_unavailable:
            lines.append("We couldn't check whether any renewal emails were due but missed yesterday.")
        # Keep projection warnings separate from the historical totals.
        rows = projection_items
        possible = [row for row in rows if row.get("status") == "planned"]
        needs_review = [row for row in rows if row.get("status") == "held" and
                        (_text(row.get("hold_reason")) == "send_needs_review" or
                         _text(row.get("hold_reason")).startswith("eligibility_error:"))]
        held = [row for row in rows if row.get("status") == "held" and row not in needs_review]
        if held:
            lines.append(f"Held by current checks: {len(held)} possible renewal email(s); the old reason may have differed.")
        for item in possible:
            who = _text(item.get("customer_name")) or _text(item.get("email")) or "Customer unknown"
            lines.append(f"Possible missed send: {_renewal_stage_label(item)} for {who} has no accepted send in the historical ledger.")
        for item in needs_review:
            who = _text(item.get("customer_name")) or _text(item.get("email")) or "Customer unknown"
            lines.append(f"Send result needs review: {_renewal_stage_label(item)} for {who} has no confirmed provider receipt.")
        return lines
    rows = [row for row in ((plan or {}).get("items") or []) if isinstance(row, Mapping)]
    if not rows:
        return []
    accepted = [row for row in rows if row.get("status") == "sent"]
    possible_missed = [row for row in rows if row.get("status") == "planned"]
    needs_review = [row for row in rows if row.get("status") == "held" and
                    (_text(row.get("hold_reason")) == "send_needs_review" or
                     _text(row.get("hold_reason")).startswith("eligibility_error:"))]
    held = [row for row in rows if row.get("status") == "held" and row not in needs_review]
    lines = [f"Yesterday ({day}): {len(accepted)} accepted by the email provider; "
             f"{len(held)} held by current checks. Provider acceptance does not confirm delivery."]
    if held:
        reason_counts = {}
        for item in held:
            reason = _RENEWAL_HOLD_REASONS.get(_text(item.get("hold_reason")),
                                               "send checks did not pass")
            reason_counts[reason] = reason_counts.get(reason, 0) + 1
        lines.append("Held now: " + "; ".join(f"{count} {reason}" for reason, count in
                                             sorted(reason_counts.items())) + ".")
    for item in possible_missed:
        who = _text(item.get("customer_name")) or _text(item.get("email")) or "Customer unknown"
        email = _text(item.get("email"))
        identity = f"{who} ({email})" if email and email.lower() != who.lower() else who
        lines.append(f"Possible missed send: {_renewal_stage_label(item)} for {identity} "
                     f"was due at {_renewal_time_label(item)}, but no provider-accepted send is recorded. Review before retrying.")
    for item in needs_review:
        who = _text(item.get("customer_name")) or _text(item.get("email")) or "Customer unknown"
        lines.append(f"Send result needs review: {_renewal_stage_label(item)} for {who} has no confirmed provider receipt.")
    if possible_missed or needs_review or held:
        lines.append("These checks use the account's current state; yesterday's hold reason may have differed.")
    return lines


def _render(data, quality, decisions, repair=None, db=None, trends=None, work=None,
            fix_check=None, letter_changes=None, editor=None, standard=None,
            coverage=None, renewal_plan=None, renewal_yesterday=None, renewal_risk=None):
    report_date = _text(data.get("report_date"))
    delivery = data.get("delivery") or {}
    engagement = data.get("engagement") or {}
    activation = data.get("activation") or {}
    alert_health = data.get("alert_health") or {}
    finances = data.get("finances") or {}

    fixed, nxt = _work_lines(work, repair)
    sections = [
        ("Your decision today", _decision_summary_lines(decisions, repair)),
        ("Gmail renewal emails", _renewal_yesterday_lines(renewal_yesterday) +
         _renewal_lines(renewal_plan) + _renewal_risk_lines(renewal_risk)),
        ("Letter quality yesterday", _quality_lines(trends, delivery, quality)),
        ("The letter standard yesterday", _standard_lines(standard, coverage)),
        ("Automatic changes to letters", _letter_change_lines(letter_changes)),
        ("What an editor would notice", _editor_lines(editor)),
        ("Proof of fixes", _proof_lines(repair, fix_check)),
        ("Trends: kinds of mistakes, families affected", _trend_lines(trends)),
        ("Changes shipped this week", fixed),
        ("Are our fixes holding?", _fix_check_lines(fix_check)),
        ("Work underway", nxt),
    ]
    alerts = _alert_lines(alert_health)
    if alerts:
        sections.append(("Founder alerts", alerts))
    sections.append(("Business", _business_lines(engagement, activation, finances)))

    subject = _subject(report_date, decisions, repair)
    alarms = (letter_changes or {}).get("alarms") if isinstance(letter_changes, Mapping) else None
    if alarms:
        subject = f"DailyNest report, {_day_label(report_date)}: ALARM, dates changed in letters"
    html_parts = ['<html lang="en" dir="ltr"><body style="margin:0;background:#FDF8F3;">'
                  '<div style="max-width:640px;margin:0 auto;padding:20px 16px;'
                  'font-family:Nunito,Arial,Helvetica,sans-serif;color:#1A1A1F;font-size:15px;line-height:1.5;">']
    html_parts.append(f'<h1 style="font-family:Georgia,serif;font-size:22px;margin:0 0 12px;">{_safe(subject)}</h1>')
    for title, lines in sections:
        html_parts.append(f'<h2 style="font-size:13px;letter-spacing:1.5px;text-transform:uppercase;'
                          f'color:#E8726A;margin:20px 0 6px;">{_safe(title)}</h2><ul style="margin:0;padding-left:20px;">')
        for line in lines:
            html_parts.append(f'<li style="margin:3px 0;">{_html_line(line)}</li>')
        html_parts.append("</ul>")
    html_parts.append("</div></body></html>")
    text = "\n\n".join(title + "\n" + "\n".join(f"• {line}" for line in lines) for title, lines in sections)
    return subject, "".join(html_parts), text


def gather_report_evidence(db, notion_client=None, now=None, data=None, quality=None, decisions=None,
                           trends=None, work=None, fix_check=None, letter_changes=None,
                           editor=None, standard=None, coverage=None, renewal_plan=None,
                           renewal_yesterday=None, renewal_risk=None):
    """Read the same facts for the sectioned report and the morning note."""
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
    task_pages = None
    if decisions is None or work is None:
        task_pages = _read_task_pages(notion_client)
    decisions = decisions if decisions is not None else _read_decisions(notion_client, task_pages)
    try:
        from business_report_repairs import repair_snapshot
        repair = repair_snapshot(db, quality)
    except Exception:
        repair = {"status": "unavailable"}
    if trends is None or work is None:
        from datetime import date as _date
        import business_report_trends as _trends
        try:
            day = _date.fromisoformat(_text(data.get("report_date"))[:10])
        except ValueError:
            day = None
        if trends is None:
            delivered = (data.get("delivery") or {}).get("delivered")
            trends = (_trends.problem_trends(db, day, delivered=delivered)
                      if day else {"status": "unavailable"})
        if work is None:
            work = (_trends.work_status(notion_client, day, task_pages=task_pages)
                    if day else {"status": "unavailable"})
    if fix_check is None:
        try:
            from fix_check import read_fix_check
            fix_check = read_fix_check(db, _text(data.get("report_date"))[:10], notion_client)
        except Exception:
            fix_check = {"status": "unavailable"}
    if standard is None or coverage is None:
        from datetime import date as _date
        try:
            day = _date.fromisoformat(_text(data.get("report_date"))[:10])
        except ValueError:
            day = None
        if standard is None:
            try:
                import letter_standard_nightly as _lsn
                standard = _lsn.summary_for_day(db, day) if day else None
            except Exception:
                standard = None
        if coverage is None:
            try:
                import writer_plan_report as _wpr
                coverage = (_wpr.summary_for_day(db, day) if day
                            else {"status": "unavailable"})
            except Exception:
                coverage = {"status": "unavailable"}
    if letter_changes is None:
        letter_changes = _read_letter_changes(db, _text(data.get("report_date"))[:10])
    if editor is None:
        try:
            from editor_read import read_or_build
            shipped = []
            try:
                shipped = [str(x) for x in (fixed_titles(work) or [])]
            except Exception:  # noqa: BLE001
                shipped = []
            editor = read_or_build(db, _text(data.get("report_date"))[:10], shipped=shipped)
        except Exception as exc:  # noqa: BLE001
            editor = {"status": "unavailable", "notes": [str(exc)]}
    if renewal_plan is None:
        renewal_plan = _tomorrow_renewal_plan(db, now)
    if renewal_yesterday is None:
        renewal_yesterday = _yesterday_renewal_plan(db, now)
    if renewal_risk is None:
        renewal_risk = dict(_renewal_risk_roster(db, now))
        renewal_risk["customer_help"] = _renewal_customer_help(db, now)
    return {"data": data, "quality": quality, "decisions": decisions, "repair": repair,
            "trends": trends, "work": work, "fix_check": fix_check,
            "letter_changes": letter_changes, "editor": editor, "standard": standard,
            "coverage": coverage, "renewal_plan": renewal_plan,
            "renewal_yesterday": renewal_yesterday, "renewal_risk": renewal_risk}


def build_business_report(db, notion_client=None, now=None, data=None, quality=None, decisions=None,
                          trends=None, work=None, fix_check=None, letter_changes=None,
                          editor=None, standard=None, coverage=None, renewal_plan=None,
                          renewal_yesterday=None, renewal_risk=None):
    """Build a founder report from injected or read-only evidence."""
    ev = gather_report_evidence(
        db, notion_client=notion_client, now=now, data=data, quality=quality,
        decisions=decisions, trends=trends, work=work, fix_check=fix_check,
        letter_changes=letter_changes, editor=editor, standard=standard, coverage=coverage,
        renewal_plan=renewal_plan, renewal_yesterday=renewal_yesterday, renewal_risk=renewal_risk)
    return _render(ev["data"], ev["quality"], ev["decisions"], ev["repair"], db=db,
                   trends=ev["trends"], work=ev["work"], fix_check=ev["fix_check"],
                   letter_changes=ev["letter_changes"], editor=ev["editor"],
                   standard=ev["standard"], coverage=ev["coverage"],
                   renewal_plan=ev["renewal_plan"], renewal_yesterday=ev["renewal_yesterday"],
                   renewal_risk=ev["renewal_risk"])


def _build_founder_email(db, **kwargs):
    """Use the morning note, falling back to the sectioned report on failure."""
    try:
        import morning_note
        if morning_note.enabled():
            return morning_note.build_morning_note(db, **kwargs)
    except Exception as exc:  # noqa: BLE001
        print(f"[morning-note] build failed, sending the old report: {type(exc).__name__}: {exc}")
    return build_business_report(db, **kwargs)


def fixed_titles(work):
    """Plain titles of the changes that shipped this week, for the editor's
    context. Empty when the work status is unavailable."""
    if not isinstance(work, Mapping):
        return []
    out = []
    for item in (work.get("fixed") or work.get("shipped") or []):
        if isinstance(item, Mapping):
            t = item.get("title") or item.get("what") or ""
        else:
            t = item
        t = str(t or "").strip()
        if t:
            out.append(t)
    return out


def _read_letter_changes(db, report_date):
    """Automatic date changes across the report's ET day."""
    try:
        from datetime import date as _date, time as _time, timedelta as _td
        import letter_change_alarm
        day = _date.fromisoformat(report_date)
        start = datetime.combine(day, _time(), tzinfo=ET).astimezone(timezone.utc)
        end = datetime.combine(day + _td(days=1), _time(), tzinfo=ET).astimezone(timezone.utc)
        return letter_change_alarm.evaluate(db, start, end)
    except Exception:
        return {"status": "unavailable"}


def _payload_hash(subject, html_body, text_body, report_date, recipient="", from_email=""):
    raw = "\0".join((subject, html_body, text_body, report_date, recipient, from_email))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def send_business_report(db, notion_client=None, now=None, data=None, quality=None,
                         decisions=None, sender=None, recipient=None,
                         allow_manual=False, trends=None, work=None, fix_check=None):
    """Send one frozen report through the existing durable lifecycle ledger."""
    observed = now or datetime.now(ET)
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=ET)
    local_observed = observed.astimezone(ET)
    # Primary send 9:30am ET; 15-minute retries through 11:45am ET.
    if not allow_manual and not ((9, 30) <= (local_observed.hour, local_observed.minute) <= (11, 45)):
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
        subject, html_body, text_body = _build_founder_email(
            db, notion_client=notion_client, now=observed, data=data,
            quality=quality, decisions=decisions, trends=trends, work=work,
            fix_check=fix_check)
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


__all__ = ["build_business_report", "gather_report_evidence", "send_business_report"]
