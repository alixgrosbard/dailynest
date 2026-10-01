"""Cache-only overnight preparation for delivered Digest quality reviews.

The morning report reads the immutable receipt review cache.  This tick never
sends customer mail, builds a Digest, reads Notion, or computes unrelated
business metrics.
"""

from __future__ import annotations

import os
import threading
import uuid
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import business_report_quality as quality
import db_portable


ET = ZoneInfo("America/New_York")
PREP_START = time(0, 15)
PREP_END = time(1, 45)
LEASE_SECONDS = 360
_PROCESS_LOCK = threading.Lock()


def _empty(status, report_date=None, notes=None):
    return {
        "status": status,
        "report_date": report_date,
        "total": 0,
        "reviewed": 0,
        "good": 0,
        "needs_attention": 0,
        "checked_no_issue": 0,
        "unreviewed": 0,
        "findings": [],
        "notes": list(notes or []),
    }


def _as_et(now):
    if now is None:
        return datetime.now(ET)
    if not isinstance(now, datetime):
        raise TypeError("now must be a datetime")
    if now.tzinfo is None:
        return now.replace(tzinfo=ET)
    return now.astimezone(ET)


def _day_bounds(now):
    local = _as_et(now)
    yesterday = local.date() - timedelta(days=1)
    start = datetime.combine(yesterday, time.min, tzinfo=ET)
    end = start + timedelta(days=1)
    return yesterday.isoformat(), start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def _prep_window(now):
    local = _as_et(now)
    return PREP_START <= local.timetz().replace(tzinfo=None) <= PREP_END


def _ensure_lease_schema(db):
    with db._connection() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS business_report_quality_leases (
                report_date TEXT PRIMARY KEY,
                owner TEXT NOT NULL,
                expires_at TEXT NOT NULL
            )"""
        )
        conn.commit()


def _claim_lease(db, report_date, owner, now):
    expires = now + timedelta(seconds=LEASE_SECONDS)
    now_s, expiry_s = now.isoformat(), expires.isoformat()
    try:
        with db._connection() as conn:
            db_portable.begin_write(conn, "business_report_quality_leases")
            row = conn.execute(
                "SELECT expires_at FROM business_report_quality_leases "
                "WHERE report_date=?", (report_date,)
            ).fetchone()
            if row:
                try:
                    old_expiry = datetime.fromisoformat(str(row[0]).replace("Z", "+00:00"))
                    if old_expiry.tzinfo is None:
                        old_expiry = old_expiry.replace(tzinfo=timezone.utc)
                    if old_expiry > now:
                        conn.rollback()
                        return False
                except Exception:
                    pass
            if row:
                conn.execute(
                    "UPDATE business_report_quality_leases SET owner=?, expires_at=? "
                    "WHERE report_date=?",
                    (owner, expiry_s, report_date),
                )
            else:
                conn.execute(
                    "INSERT INTO business_report_quality_leases(report_date,owner,expires_at) VALUES(?,?,?)",
                    (report_date, owner, expiry_s),
                )
            conn.commit()
            return True
    except Exception:
        return False


def _release_lease(db, report_date, owner):
    try:
        with db._connection() as conn:
            conn.execute(
                "DELETE FROM business_report_quality_leases WHERE report_date=? AND owner=?",
                (report_date, owner),
            )
            conn.commit()
    except Exception:
        pass


def _collect_rows(db, start, end, now):
    """Use the data module's explicit previous-day delivery export only."""
    try:
        import business_report_data
        fn = getattr(business_report_data, "delivered_digest_rows", None)
        if not fn:
            return None
        return list(fn(db, start, end, now))
    except Exception:
        return None


def _sort_unreviewed_first(db, rows):
    def key(row):
        rid = str(row.get("resend_message_id") or "") if isinstance(row, dict) else ""
        cached = quality._cached_review(db, rid) if rid else None
        successful = bool(cached and cached.get("review_status") in ("complete", "partial"))
        return (1 if successful else 0, str(row.get("sent_at") or "") if isinstance(row, dict) else "")
    return sorted(rows, key=key)


def run_business_quality_tick(db, now=None):
    """Review yesterday's exact delivery rows during the overnight prep window."""
    local = _as_et(now)
    report_date, start, end = _day_bounds(local)
    if not _prep_window(local):
        return _empty("outside_window", report_date, ["quality preparation runs only from 12:15am to 1:45am ET"])
    enabled = (os.environ.get("MORNING_REPORT_ENABLED") or "").strip().lower()
    if enabled not in ("1", "true", "yes", "on"):
        return _empty("disabled", report_date, ["morning report is disabled"])
    if not _PROCESS_LOCK.acquire(blocking=False):
        return _empty("busy", report_date, ["another quality preparation tick is running"])
    owner = uuid.uuid4().hex
    try:
        _ensure_lease_schema(db)
        if not _claim_lease(db, report_date, owner, local):
            return _empty("busy", report_date, ["another process owns this quality preparation window"])
        rows = _collect_rows(db, start, end, local)
        if rows is None:
            return _empty("unavailable", report_date, ["yesterday's delivery rows were unavailable"])
        rows = _sort_unreviewed_first(db, rows)
        out = quality.review_delivered_digests(
            db, rows, now=local, max_reviews=30, budget_seconds=300)
        out["report_date"] = report_date
        try:
            from business_report_repairs import sync_quality_reviews
            sync = sync_quality_reviews(db)
            out["repair_queue_status"] = sync["status"]
            if sync["status"] != "complete":
                out["notes"].append("repair worklist could not be updated")
        except Exception:
            out["repair_queue_status"] = "unavailable"
            out["notes"].append("repair worklist could not be updated")
        # A checked receipt with no material finding is useful even when the
        # overall result remains partial because source scope is incomplete.
        out["checked_no_issue"] = max(0, int(out.get("reviewed", 0)) - int(out.get("needs_attention", 0)))
        return out
    finally:
        try:
            _release_lease(db, report_date, owner)
        finally:
            _PROCESS_LOCK.release()


__all__ = ["run_business_quality_tick"]
