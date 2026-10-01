"""Read-only data collection for the DailyNest founder business report.

This module deliberately does not use ``digest_history.opened_at`` or any
convenience open-rate columns.  A delivery or open is evidence only when a
raw ``email_events`` row has both the exact Resend message id and the expected
recipient address.
"""

from __future__ import annotations

import os
import re
import time
import json
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

import db_portable


ET = ZoneInfo("America/New_York")
UTC = timezone.utc
OBSERVATION_HOURS = 48
ENGAGEMENT_DAYS = 14
MIN_ENGAGEMENT_DELIVERIES = 5
DECLINE_POINTS = 0.30
LOW_OPEN_RATE = 0.20
MAX_ALERT_HEALTH_ROWS = 500
MAX_STRIPE_PAGES = 5
STRIPE_HTTP_TIMEOUT_SECONDS = 8
STRIPE_DEADLINE_SECONDS = 20


def _as_datetime(value: Any, *, default_tz=UTC) -> Optional[datetime]:
    """Parse the timestamp forms used by SQLite, Stripe, and test fixtures."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime(value.year, value.month, value.day)
    elif isinstance(value, (int, float)):
        try:
            parsed = datetime.fromtimestamp(value, UTC)
        except (OverflowError, OSError, ValueError):
            return None
    else:
        text = str(value).strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f",
                        "%Y-%m-%d"):
                try:
                    parsed = datetime.strptime(text, fmt)
                    break
                except ValueError:
                    parsed = None
            if parsed is None:
                return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=default_tz)
    return parsed.astimezone(UTC)


def _now_utc(now: Any = None) -> datetime:
    parsed = _as_datetime(now, default_tz=ET) if now is not None else datetime.now(UTC)
    return parsed or datetime.now(UTC)


def previous_et_day_bounds(now: Any = None) -> Tuple[datetime, datetime]:
    """Return the previous New York calendar day as UTC-aware datetimes."""
    local_now = _now_utc(now).astimezone(ET)
    today = local_now.date()
    start_local = datetime.combine(today - timedelta(days=1), datetime.min.time(), ET)
    end_local = datetime.combine(today, datetime.min.time(), ET)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def previous_day_bounds(now: Any = None) -> Tuple[datetime, datetime]:
    """Public alias used by callers that do not need to name the timezone."""
    return previous_et_day_bounds(now)


def utc_bounds_for_previous_et_day(now: Any = None) -> Tuple[str, str]:
    """Return previous-day bounds in the ISO form used in the report contract."""
    start, end = previous_et_day_bounds(now)
    return start.isoformat(), end.isoformat()


def previous_et_day_utc_bounds(now: Any = None) -> Tuple[datetime, datetime]:
    """Explicitly named alias for integrations that want datetime bounds."""
    return previous_et_day_bounds(now)


def report_day_bounds(now: Any = None) -> Tuple[datetime, datetime]:
    """Alias for the report's previous-New-York-day interval."""
    return previous_et_day_bounds(now)


def engagement_window_bounds(now: Any = None) -> Tuple[Tuple[datetime, datetime], Tuple[datetime, datetime]]:
    """Return adjacent mature 14-day send windows.

    Both windows end 48 hours before ``now``.  This gives every letter in the
    current window the same first-48-hours observation period as the baseline.
    """
    end = _now_utc(now) - timedelta(hours=OBSERVATION_HOURS)
    current_start = end - timedelta(days=ENGAGEMENT_DAYS)
    previous_start = current_start - timedelta(days=ENGAGEMENT_DAYS)
    return (current_start, end), (previous_start, current_start)


def _as_dict(row: Any) -> Dict[str, Any]:
    if isinstance(row, Mapping):
        return dict(row)
    if hasattr(row, "keys"):
        return {key: row[key] for key in row.keys()}
    try:
        return dict(row)
    except (TypeError, ValueError):
        return {}


@contextmanager
def _db_connection(db):
    if hasattr(db, "_connection"):
        with db._connection() as conn:
            yield conn
        return
    if hasattr(db, "get_connection"):
        conn = db.get_connection()
        try:
            yield conn
        finally:
            close = getattr(conn, "close", None)
            if close:
                close()
        return
    conn = getattr(db, "connection", None)
    if conn is not None:
        yield conn
        return
    raise RuntimeError("database connection is unavailable")


def _read_table(db, table: str, *, columns: str = "*", where: str = "",
                params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    """Read rows without requiring a particular DB wrapper implementation."""
    sql = f"SELECT {columns} FROM {table}"
    if where:
        sql += " WHERE " + where
    with _db_connection(db) as conn:
        cursor = conn.cursor() if hasattr(conn, "cursor") else conn
        cursor.execute(sql, tuple(params))
        rows = cursor.fetchall()
        description = getattr(cursor, "description", None) or []
    names = [column[0] for column in description]
    result = []
    for row in rows:
        if isinstance(row, Mapping) or hasattr(row, "keys"):
            result.append(_as_dict(row))
        else:
            result.append(dict(zip(names, row)))
    return result


def _read_query(db, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    """Execute a read-only parameterized query and map tuple rows by name."""
    with _db_connection(db) as conn:
        cursor = conn.cursor() if hasattr(conn, "cursor") else conn
        cursor.execute(sql, tuple(params))
        rows = cursor.fetchall()
        names = [column[0] for column in (getattr(cursor, "description", None) or [])]
    return [_as_dict(row) if (isinstance(row, Mapping) or hasattr(row, "keys"))
            else dict(zip(names, row)) for row in rows]


def _bound_text(value: datetime) -> str:
    """A UTC, offset-free 'YYYY-MM-DD HH:MM:SS' bound. SQLite's datetime() and
    Postgres's CAST both read it the same way; an offset suffix would be
    honoured by one and silently dropped by the other."""
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value.strftime(db_portable.STAMP_FORMAT)


def _read_table_bounded(db, table: str, column: str, start: datetime, end: datetime) -> List[Dict[str, Any]]:
    """Use a bounded SQL read, with a safe fallback for old test schemas."""
    try:
        columns = {
            "digest_history": "id,user_id,sent_at,resend_message_id,subject",
            "email_events": "id,resend_event_id,resend_message_id,event_type,recipient_email,occurred_at,received_at",
        }.get(table, "*")
        # The timestamp normalizer (SQLite datetime() / Postgres CAST) reads
        # both the deployed legacy format and ISO fixture values, while
        # keeping the query bounded on large tables.
        col, lo, hi = (db_portable.ts(column, db), db_portable.ts("?", db),
                       db_portable.ts("?", db))
        rows = _read_table(
            db, table, columns=columns,
            where=f"{col} >= {lo} AND {col} < {hi}",
            params=(_bound_text(start), _bound_text(end)),
        )
        return [row for row in rows
                if (stamp := _as_datetime(row.get(column))) is not None and start <= stamp < end]
    except Exception:
        raise


def _row_timestamp(row: Mapping[str, Any], *names: str) -> Optional[datetime]:
    for name in names:
        if row.get(name) is not None:
            parsed = _as_datetime(row.get(name))
            if parsed:
                return parsed
    return None


def _email(value: Any) -> str:
    return str(value or "").strip().lower()


def _explicit_test(row: Mapping[str, Any]) -> bool:
    for key in ("is_preview", "preview", "is_test", "test_user", "synthetic"):
        value = row.get(key)
        if value in (True, 1, "1", "true", "True", "yes"):
            return True
    subject = str(row.get("subject") or "").strip().lower()
    if re.match(r"^(?:\[\s*(?:test|preview)\s*\]|(?:test|preview)\s*[:\-])", subject):
        return True
    # These are explicit fixture/admin addresses, not a broad domain rule.
    return _email(row.get("email")) in {"test@example.com", "preview@example.com"}


def _user_index(db) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    users = _read_table(db, "users")
    by_id = {str(row.get("id")): row for row in users if row.get("id") is not None}
    households = {
        str(row.get("id")): row for row in _read_table(db, "households")
        if row.get("id") is not None
    }
    return by_id, households


def _household_key(user: Mapping[str, Any], households: Mapping[str, Mapping[str, Any]]) -> str:
    value = user.get("household_id")
    return f"household:{value}" if value else f"user:{user.get('id')}"


def _is_primary(user: Mapping[str, Any], households: Mapping[str, Mapping[str, Any]]) -> bool:
    role = str(user.get("role") or "").strip().lower()
    if role in {"partner", "member", "invited", "co_parent", "coparent"}:
        return False
    household_id = user.get("household_id")
    household = households.get(str(household_id)) if household_id else None
    owner = household.get("primary_user_id") if household else None
    if owner is not None:
        return str(owner) == str(user.get("id"))
    return role in {"", "primary", "owner"}


def _receipt_candidates(db, start: datetime, end: datetime, users, households) -> List[Dict[str, Any]]:
    histories = _read_table_bounded(db, "digest_history", "sent_at", start, end)
    out: List[Dict[str, Any]] = []
    seen = set()
    for history in histories:
        uid = str(history.get("user_id") or "")
        user = users.get(uid)
        if not user or not _is_primary(user, households) or _explicit_test({**history, **user}):
            continue
        email = _email(user.get("email"))
        message_id = str(history.get("resend_message_id") or "").strip() or None
        household_key = _household_key(user, households)
        identity = (message_id or f"history:{history.get('id')}", email, household_key)
        if identity in seen:
            continue
        seen.add(identity)
        out.append({
            "id": history.get("id"),
            "user_id": user.get("id"),
            "email": user.get("email") or "",
            "expected_email": email,
            "household_key": household_key,
            "sent_at": _row_timestamp(history, "sent_at", "created_at"),
            "resend_message_id": message_id,
            "history": history,
        })
    return out


def _event_matches(event: Mapping[str, Any], receipt: Mapping[str, Any]) -> bool:
    message_id = str(event.get("resend_message_id") or "").strip()
    expected_id = str(receipt.get("resend_message_id") or "").strip()
    recipient = _email(event.get("recipient_email"))
    return bool(expected_id and message_id == expected_id and recipient == receipt.get("expected_email"))


def _event_status(events: Iterable[Mapping[str, Any]]) -> Tuple[str, bool, Optional[datetime]]:
    matching = list(events)
    if not matching:
        return "unknown", False, None
    normalized = [str(e.get("event_type") or "").strip().lower() for e in matching]
    terminal_failures = {"email.bounced", "email.suppressed", "email.failed", "email.complained",
                         "bounced", "suppressed", "failed", "complained"}
    if any(kind in terminal_failures for kind in normalized):
        status = next((kind.split(".")[-1] for kind in normalized if kind in terminal_failures), "failed")
    elif any(kind in {"email.delivered", "delivered"} for kind in normalized):
        status = "delivered"
    elif any(kind in {"email.opened", "opened"} for kind in normalized):
        status = "opened"
    elif any(kind in {"email.clicked", "clicked"} for kind in normalized):
        status = "clicked"
    elif any(kind in {"email.complained", "complained"} for kind in normalized):
        status = "complained"
    else:
        status = "unknown"
    timestamps = [_row_timestamp(e, "occurred_at", "received_at") for e in matching]
    timestamps = [stamp for stamp in timestamps if stamp is not None]
    latest = max(timestamps) if timestamps else None
    return status, status in {"delivered", "opened", "clicked", "complained"}, latest


def _read_events(db, start: datetime, end: datetime) -> List[Dict[str, Any]]:
    # A 48-hour observation period is part of engagement, so callers pass an
    # end wide enough to include opens after the send day.
    return _read_table_bounded(db, "email_events", "occurred_at", start, end)


def _delivery(db, start: datetime, end: datetime, now: Any = None) -> Dict[str, Any]:
    users, households = _user_index(db)
    receipts = _receipt_candidates(db, start, end, users, households)
    observed_end = min(end + timedelta(hours=OBSERVATION_HOURS), _now_utc(now))
    events = _read_events(db, start, observed_end)
    by_key: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for event in events:
        by_key[(str(event.get("resend_message_id") or "").strip(),
                _email(event.get("recipient_email")))].append(event)

    rows = []
    for receipt in receipts:
        matching = by_key.get((receipt["resend_message_id"] or "", receipt["expected_email"]), [])
        status, delivered, _ = _event_status(matching)
        rows.append({
            "id": receipt.get("id"),
            "user_id": receipt.get("user_id"),
            "email": receipt.get("email"),
            "household_key": receipt.get("household_key"),
            "sent_at": receipt["sent_at"].isoformat() if receipt.get("sent_at") else None,
            "resend_message_id": receipt.get("resend_message_id"),
            "delivery_status": status,
        })
    submitted = len(rows)
    delivered_count = sum(1 for row in rows if row["delivery_status"] in {"delivered", "opened", "clicked", "complained"})
    failed = sum(1 for row in rows if row["delivery_status"] in {"bounced", "suppressed", "failed"})
    unknown = sum(1 for row in rows if row["delivery_status"] == "unknown")
    problems = []
    if unknown:
        problems.append(f"{unknown} Digest(s) have no confirmed delivery record.")
    complaints = sum(1 for row in rows if row["delivery_status"] == "complained")
    if complaints:
        problems.append(f"{complaints} delivered Digest(s) were reported as unwanted.")
    for row in rows:
        if row["delivery_status"] in {"bounced", "suppressed", "failed"}:
            problems.append(
                f"{row.get('email') or 'A recipient'}: this Digest was not delivered "
                f"({row['delivery_status']})."
            )
    status = "partial" if unknown else "complete"
    return {"status": status, "submitted": submitted, "delivered": delivered_count,
            "failed": failed, "unknown": unknown, "rows": rows, "problems": problems,
            "_receipts": receipts, "_events": events, "_users": users, "_households": households}


def _alert_health(db, now: Any = None) -> Dict[str, Any]:
    """Read recent founder outbox rows that need attention.

    Queued and actively claimed rows are ordinary retry work. They appear here
    only after their frozen retry deadline has passed. The query is bounded so
    a report cannot turn into a history scan, and a missing or unreadable
    ledger stays explicitly unavailable.
    """
    observed = _now_utc(now).replace(tzinfo=None)
    upper_bound = observed.isoformat(timespec="seconds")
    lower_bound = (observed - timedelta(days=30)).isoformat(timespec="seconds")
    try:
        rows = _read_query(
            db,
            """SELECT id, campaign, step, send_status, eligibility,
                      provider_message_id, episode_id, created_at
               FROM lifecycle_sends
               WHERE campaign IN ('founder_account_alert', 'founder_ops',
                                  'founder_business_report')
                 AND send_status IN ('failed', 'unknown', 'suppressed',
                                     'needs_attention', 'queued', 'claimed', 'sent')
                 AND {created} >= {lo}
                 AND {created} < {hi}
               ORDER BY CASE WHEN send_status IN
                                      ('failed', 'unknown', 'suppressed', 'needs_attention')
                                  THEN 0 ELSE 1 END,
                        {created} DESC
               LIMIT ?""".format(created=db_portable.ts("created_at", db),
                                 lo=db_portable.ts("?", db),
                                 hi=db_portable.ts("?", db)),
            (lower_bound, upper_bound, MAX_ALERT_HEALTH_ROWS + 1),
        )
    except Exception:
        return {"status": "unavailable", "issues": []}

    truncated = len(rows) > MAX_ALERT_HEALTH_ROWS
    rows = rows[:MAX_ALERT_HEALTH_ROWS]
    issues = []
    for row in rows:
        ledger_status = str(row.get("send_status") or "").lower()
        status = ledger_status
        payload = {}
        try:
            value = json.loads(row.get("eligibility") or "{}")
            if isinstance(value, dict):
                payload = value
        except Exception:
            payload = {}
        if status == "sent":
            # A founder send is only a submission until an exact provider
            # event confirms its outcome. Ordinary missing events stay quiet;
            # confirmed bounce or suppression is a real alert-health problem.
            try:
                from recovery_delivery import reconcile_row
                evidence = reconcile_row(db, row)
            except Exception:
                evidence = {"status": "unknown"}
            if evidence.get("status") not in {"bounced", "suppressed", "failed"}:
                continue
            status = evidence["status"]
        retry_until = _row_timestamp(payload, "retry_until")
        if retry_until is not None and retry_until.tzinfo is not None:
            retry_until = retry_until.astimezone(UTC).replace(tzinfo=None)
        expired = status in {"queued", "claimed"} and retry_until and retry_until <= observed
        failed_still_retryable = (ledger_status == "failed" and
                                  retry_until and retry_until > observed)
        if failed_still_retryable:
            continue
        if status not in {"failed", "bounced", "unknown", "suppressed", "needs_attention"} and not expired:
            continue
        issues.append({
            "campaign": row.get("campaign"), "step": row.get("step"),
            "status": "expired" if expired else status,
            "label": payload.get("_subject") or payload.get("subject") or
                     payload.get("email") or row.get("step"),
        })
    return {"status": "partial" if truncated else "complete",
            "issues": issues, "truncated": truncated}


def _engagement(db, now: Any = None) -> Dict[str, Any]:
    (current_start, current_end), (previous_start, previous_end) = engagement_window_bounds(now)
    users, households = _user_index(db)
    histories = _read_table_bounded(db, "digest_history", "sent_at", previous_start,
                                    current_end)
    events = _read_events(db, previous_start, current_end + timedelta(hours=OBSERVATION_HOURS))
    by_event: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for event in events:
        by_event[(str(event.get("resend_message_id") or "").strip(),
                  _email(event.get("recipient_email")))].append(event)

    accounts: Dict[str, Dict[str, Any]] = {}
    seen = set()
    exact_open_events = 0
    unknown_receipts = 0
    for history in histories:
        uid = str(history.get("user_id") or "")
        user = users.get(uid)
        if not user or not _is_primary(user, households) or _explicit_test({**history, **user}):
            continue
        sent = _row_timestamp(history, "sent_at", "created_at")
        if not sent:
            continue
        message_id = str(history.get("resend_message_id") or "").strip()
        email = _email(user.get("email"))
        identity = (message_id, email, _household_key(user, households))
        if not message_id:
            # A submission without a provider id cannot be joined to raw
            # provider events. Keep it in the uncertainty denominator rather
            # than silently dropping it when other accounts have opens.
            unknown_receipts += 1
            continue
        if identity in seen:
            continue
        seen.add(identity)
        matching = by_event.get((message_id, email), [])
        _, delivered, _ = _event_status(matching)
        if not delivered:
            unknown_receipts += 1
            continue
        period = "current" if current_start <= sent < current_end else "previous"
        account = accounts.setdefault(email, {"email": user.get("email") or email,
                                              "current_sent": 0, "current_opened": 0,
                                              "previous_sent": 0, "previous_opened": 0})
        account[f"{period}_sent"] += 1
        observation_end = sent + timedelta(hours=OBSERVATION_HOURS)
        opened_in_observation = [
            event for event in matching
            if str(event.get("event_type") or "").lower() in {"email.opened", "opened", "email.clicked", "clicked"}
            and (occurred := _row_timestamp(event, "occurred_at", "received_at"))
            and sent <= occurred <= observation_end
        ]
        exact_open_events += len(opened_in_observation)
        if opened_in_observation:
            account[f"{period}_opened"] += 1

    flagged = []
    excluded = 0
    if exact_open_events == 0:
        # An all-zero raw event stream cannot distinguish low engagement from
        # disabled/late provider tracking. Preserve the denominator while
        # refusing to turn a tracking outage into an account alarm.
        return {"status": "partial", "flagged": [], "excluded": len(accounts) + unknown_receipts}
    for account in accounts.values():
        cur_sent, prev_sent = account["current_sent"], account["previous_sent"]
        cur_open, prev_open = account["current_opened"], account["previous_opened"]
        if cur_sent >= MIN_ENGAGEMENT_DELIVERIES and cur_open / cur_sent <= LOW_OPEN_RATE:
            account["reason"] = "Only a small share of current Digests has a recorded open. This is a tracking signal, not proof the letters were not read."
            flagged.append(account)
        elif cur_sent >= MIN_ENGAGEMENT_DELIVERIES and prev_sent >= MIN_ENGAGEMENT_DELIVERIES:
            current_rate, previous_rate = cur_open / cur_sent, prev_open / prev_sent
            if previous_rate - current_rate >= DECLINE_POINTS:
                account["reason"] = "Recorded opens declined by at least 30 percentage points across comparable mature windows."
                flagged.append(account)
        else:
            excluded += 1
    # Fleet-wide share of letters with a recorded open, for the one trend
    # line in the report (founder 2026-09-29: trends, not account lists).
    totals = {key: sum(a[key] for a in accounts.values())
              for key in ("current_sent", "current_opened",
                          "previous_sent", "previous_opened")}
    return {"status": "partial" if unknown_receipts else "complete",
            "flagged": flagged, "excluded": excluded + unknown_receipts,
            "totals": totals}


def delivered_digest_rows(db, start: datetime, end: datetime, now: Any = None) -> List[Dict[str, Any]]:
    """Return exact provider-delivered Digest rows for the overnight reviewer."""
    delivery = _delivery(db, start, end, now)
    return [row for row in delivery.get("rows", [])
            if row.get("delivery_status") in {"delivered", "opened", "clicked", "complained"}]


def _activation(db, report_start: datetime, report_end: datetime,
                delivery: Mapping[str, Any], now: Any = None) -> Dict[str, Any]:
    observed_now = _now_utc(now)
    # Re-read the account index here so a delivery fallback cannot turn a
    # failed household read into a clean activation count.
    users, households = _user_index(db)
    new_keys = set()
    for key, household in households.items():
        created = _row_timestamp(household, "created_at")
        owner = users.get(str(household.get("primary_user_id") or ""))
        if created and report_start <= created < report_end and owner and _is_primary(owner, households) and not _explicit_test({**household, **owner}):
            new_keys.add(f"household:{key}")
    # Legacy solo accounts have no households row. Count them alongside new
    # household rows even when the database also contains modern households.
    for user in users.values():
        if user.get("household_id"):
            continue
        created = _row_timestamp(user, "created_at")
        if created and report_start <= created < report_end and _is_primary(user, households) and not _explicit_test(user):
            new_keys.add(_household_key(user, households))

    first_delivered_keys = set()
    earliest_by_household = {}
    prior_delivered_users = set()
    out_of_scope_first = False
    try:
        first_rows = _read_query(db, """
            SELECT h.user_id, h.sent_at, h.subject,
                   e.event_type, e.occurred_at, e.received_at
              FROM digest_history h
              JOIN users u ON u.id = h.user_id
              JOIN email_events e
                ON e.resend_message_id = h.resend_message_id
               AND lower(e.recipient_email) = lower(u.email)
             WHERE h.resend_message_id IS NOT NULL
               AND e.event_type IN ('email.delivered','email.opened','email.clicked','email.complained',
                                    'delivered','opened','clicked','complained')
               AND {sent} < {hi}
        """.format(sent=db_portable.ts("h.sent_at", db),
                   hi=db_portable.ts("?", db)), (_bound_text(report_end),))
    except Exception:
        return {"status": "unavailable", "new_households": None,
                "first_deliveries": None, "stuck": [], "recovered": []}
    for first_row in first_rows:
        user = users.get(str(first_row.get("user_id") or ""))
        sent = _as_datetime(first_row.get("sent_at"))
        event_at = _row_timestamp(first_row, "occurred_at", "received_at")
        if (not user or not sent or not event_at or event_at < sent
                or event_at > observed_now or not _is_primary(user, households)
                or _explicit_test({**first_row, **user})):
            continue
        key = _household_key(user, households)
        prior_delivered_users.add(str(user.get("id")))
        if key not in earliest_by_household or sent < earliest_by_household[key]:
            earliest_by_household[key] = sent
    retention_cutoff = observed_now - timedelta(days=30)
    for key, sent in earliest_by_household.items():
        owner = next((u for u in users.values() if _household_key(u, households) == key
                      and _is_primary(u, households)), None)
        created = _row_timestamp(owner or {}, "created_at")
        if report_start <= sent < report_end:
            if created and created >= retention_cutoff:
                first_delivered_keys.add(key)
            else:
                out_of_scope_first = True

    stuck = []
    try:
        token_rows = _read_table(db, "user_tokens", columns="user_id")
        token_ids = {str(row.get("user_id")) for row in token_rows}
        for user in users.values():
            if not _is_primary(user, households) or _explicit_test(user):
                continue
            created = _row_timestamp(user, "created_at")
            google_id = str(user.get("google_id") or "")
            if (not created or created > observed_now - timedelta(hours=24)
                    or str(user.get("id")) in token_ids
                    or str(user.get("id")) in prior_delivered_users
                    or not google_id.startswith("pending:")
                    or user.get("is_active") in (0, False)):
                continue
            if not user.get("onboarding_complete"):
                stuck.append({"email": user.get("email") or "", "reason": "Unfinished setup: Gmail has not been connected after 24 hours."})
    except Exception:
        return {"status": "partial", "new_households": len(new_keys),
                "first_deliveries": len(first_delivered_keys), "stuck": [], "recovered": []}
    return {"status": "partial" if out_of_scope_first else "complete", "new_households": len(new_keys),
            "first_deliveries": len(first_delivered_keys), "stuck": stuck, "recovered": []}


def _stripe_value(obj: Any, key: str, default=None):
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _stripe_events(stripe_client: Any, start: datetime, end: datetime) -> Tuple[List[Any], bool, List[str]]:
    list_method = None
    if stripe_client is None:
        api_key = os.environ.get("STRIPE_SECRET_KEY", "")
        if not api_key:
            return [], False, ["Stripe access is not configured."]
        try:
            import stripe
            # Keep Stripe configuration local to this read. Mutating the
            # module-level client would change checkout/payment requests made
            # by concurrent web workers.
            scoped = stripe.StripeClient(
                api_key,
                http_client=stripe.RequestsClient(timeout=STRIPE_HTTP_TIMEOUT_SECONDS),
                max_network_retries=0,
            )
            event_api = scoped.events
            list_method = lambda **kwargs: event_api.list(params=kwargs)
        except Exception:
            return [], False, ["Stripe access is unavailable."]
    events: List[Any] = []
    try:
        deadline = time.monotonic() + STRIPE_DEADLINE_SECONDS
        if list_method is None:
            event_api = _stripe_value(stripe_client, "Event") or _stripe_value(stripe_client, "events")
            list_method = _stripe_value(event_api, "list") if event_api is not None else None
            if not callable(list_method) and callable(getattr(stripe_client, "list_events", None)):
                list_method = stripe_client.list_events
        if not callable(list_method):
            raise RuntimeError("Stripe event listing is unavailable")
        if time.monotonic() >= deadline:
            raise TimeoutError("Stripe report read deadline reached")
        result = list_method(limit=100, created={"gte": int(start.timestamp()), "lt": int(end.timestamp())})
        complete = True
        pages = 0
        while True:
            pages += 1
            data = _stripe_value(result, "data", None)
            if data is None and isinstance(result, (list, tuple)):
                data = result
            events.extend(list(data or []))
            has_more = bool(_stripe_value(result, "has_more", False))
            if not has_more:
                break
            if pages >= MAX_STRIPE_PAGES:
                complete = False
                break
            last = events[-1] if events else None
            last_id = _stripe_value(last, "id") if last is not None else None
            if not last_id:
                complete = False
                break
            if time.monotonic() >= deadline:
                complete = False
                break
            result = list_method(limit=100, created={"gte": int(start.timestamp()), "lt": int(end.timestamp())}, starting_after=last_id)
        return events, complete, [] if complete else ["Stripe returned more pages than the bounded report read could complete."]
    except Exception:
        if events:
            return events, False, ["Stripe returned only part of the requested event pages."]
        return [], False, ["Stripe data could not be read."]


def _finances(start: datetime, end: datetime, stripe_client: Any = None) -> Dict[str, Any]:
    events, complete, problems = _stripe_events(stripe_client, start, end)
    if not complete and not events:
        return {"status": "unavailable", "payments": None, "amount_by_currency": None,
                "failed_payments": None, "cancellations_scheduled": None,
                "cancellations_effective": None, "notes": problems}
    paid_invoices = set()
    failed_invoices = set()
    failed_events_without_invoice = set()
    scheduled_subscriptions = set()
    effective_subscriptions = set()
    amounts = defaultdict(int)
    failed = scheduled = effective = 0
    for event in events:
        kind = str(_stripe_value(event, "type", ""))
        obj = _stripe_value(_stripe_value(event, "data", {}) or {}, "object", {}) or {}
        if kind == "invoice.paid":
            amount = _stripe_value(obj, "amount_paid", _stripe_value(obj, "amount", 0)) or 0
            if amount > 0:
                invoice_id = _stripe_value(obj, "id")
                dedupe_key = str(invoice_id or _stripe_value(event, "id") or "")
                if dedupe_key and dedupe_key not in paid_invoices:
                    paid_invoices.add(dedupe_key)
                    currency = str(_stripe_value(obj, "currency", "unknown") or "unknown").lower()
                    amounts[currency] += int(amount)
        elif kind == "invoice.payment_failed":
            invoice_id = _stripe_value(obj, "id")
            if invoice_id:
                failed_invoices.add(str(invoice_id))
            else:
                event_id = str(_stripe_value(event, "id") or "")
                if event_id:
                    failed_events_without_invoice.add(event_id)
        elif kind == "customer.subscription.deleted":
            subscription_id = str(_stripe_value(obj, "id") or _stripe_value(event, "id") or "")
            if subscription_id:
                effective_subscriptions.add(subscription_id)
        elif kind in {"customer.subscription.updated", "subscription.updated"}:
            current = bool(_stripe_value(obj, "cancel_at_period_end", False))
            previous = _stripe_value(_stripe_value(event, "data", {}) or {}, "previous_attributes", {}) or {}
            if current and _stripe_value(previous, "cancel_at_period_end", None) is False:
                subscription_id = str(_stripe_value(obj, "id") or _stripe_value(event, "id") or "")
                if subscription_id:
                    scheduled_subscriptions.add(subscription_id)
    paid_keys = {str(key) for key in paid_invoices}
    failed = len(failed_invoices - paid_keys) + len(failed_events_without_invoice)
    scheduled = len(scheduled_subscriptions)
    effective = len(effective_subscriptions)
    notes = list(problems)
    if failed_invoices:
        notes.append("Failed payment count is distinct by invoice and removes invoices also paid in this report window.")
        notes.append("Payment failures are previous-day provider events; later outcomes outside this read are not observed.")
    payments = len(paid_invoices)
    return {"status": "complete" if complete else "partial", "payments": payments, "amount_by_currency": dict(amounts),
            "failed_payments": failed, "cancellations_scheduled": scheduled,
            "cancellations_effective": effective, "notes": notes}


def collect_business_data(db, now: Any = None, stripe_client: Any = None) -> Dict[str, Any]:
    """Collect a read-only, evidence-qualified previous-day business report."""
    current_now = _now_utc(now)
    report_start, report_end = previous_et_day_bounds(current_now)
    report_date = report_start.astimezone(ET).date().isoformat()
    try:
        delivery = _delivery(db, report_start, report_end, current_now)
        delivery_public = {key: value for key, value in delivery.items() if not key.startswith("_")}
    except Exception:
        delivery_public = {"status": "unavailable", "submitted": None, "delivered": None,
                           "failed": None, "unknown": None, "rows": [],
                           "problems": ["Digest delivery records could not be read."]}
        delivery = {"_users": {}, "_households": {}}
    try:
        engagement = _engagement(db, current_now)
    except Exception:
        engagement = {"status": "unavailable", "flagged": [], "excluded": None}
    try:
        activation = _activation(db, report_start, report_end, delivery, current_now)
    except Exception:
        activation = {"status": "unavailable", "new_households": None,
                      "first_deliveries": None, "stuck": [], "recovered": []}
    alert_health = _alert_health(db, current_now)
    finances = _finances(report_start, report_end, stripe_client)
    return {
        "report_date": report_date,
        "start": report_start.isoformat(),
        "end": report_end.isoformat(),
        "delivery": delivery_public,
        "engagement": engagement,
        "activation": activation,
        "alert_health": alert_health,
        "finances": finances,
    }


__all__ = [
    "collect_business_data", "delivered_digest_rows", "previous_et_day_bounds", "previous_day_bounds",
    "utc_bounds_for_previous_et_day", "previous_et_day_utc_bounds",
    "report_day_bounds", "engagement_window_bounds",
]
