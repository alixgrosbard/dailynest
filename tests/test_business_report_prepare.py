from datetime import datetime

import business_report_prepare as prepare


class DB:
    def __init__(self):
        import sqlite3
        from contextlib import contextmanager
        self.conn = sqlite3.connect(":memory:")
        self._connection = lambda: _Ctx(self.conn)


class _Ctx:
    def __init__(self, conn):
        self.conn = conn
    def __enter__(self):
        return self.conn
    def __exit__(self, *args):
        return False


def _et(hour, minute=0):
    return datetime(2026, 9, 18, hour, minute, tzinfo=prepare.ET)


def test_tick_rejects_outside_et_prep_window_without_collecting(monkeypatch):
    db = DB()
    called = []
    monkeypatch.setattr(prepare, "_collect_rows", lambda *args: called.append(args))
    out = prepare.run_business_quality_tick(db, _et(2))
    assert out["status"] == "outside_window"
    assert called == []


def test_tick_uses_previous_et_day_and_only_cache_review(monkeypatch):
    db = DB()
    seen = {}
    rows = [{"user_id": "u1", "email": "p@example.com", "sent_at": "2026-09-17 12:00:00", "resend_message_id": "r1", "delivery_status": "delivered"}]
    def collect(db_arg, start, end, now):
        seen["bounds"] = (start, end, now)
        return rows
    monkeypatch.setenv("MORNING_REPORT_ENABLED", "1")
    monkeypatch.setattr(prepare, "_collect_rows", collect)
    monkeypatch.setattr(prepare.quality, "review_delivered_digests", lambda *args, **kwargs: {
        "status": "partial", "total": 1, "reviewed": 1, "good": 0,
        "needs_attention": 0, "unreviewed": 0, "findings": [], "notes": [],
    })
    out = prepare.run_business_quality_tick(db, _et(0, 30))
    assert out["report_date"] == "2026-09-17"
    assert seen["bounds"][0].date().isoformat() == "2026-09-17"
    assert seen["bounds"][1].date().isoformat() == "2026-09-18"
    assert out["checked_no_issue"] == 1


def test_tick_does_not_run_when_morning_report_is_disabled(monkeypatch):
    db = DB()
    monkeypatch.delenv("MORNING_REPORT_ENABLED", raising=False)
    out = prepare.run_business_quality_tick(db, _et(1, 0))
    assert out["status"] == "disabled"


def test_durable_lease_blocks_same_window(monkeypatch):
    db = DB()
    monkeypatch.setenv("MORNING_REPORT_ENABLED", "1")
    monkeypatch.setattr(prepare, "_collect_rows", lambda *args: [])
    local = _et(1, 15)
    report_date, _, _ = prepare._day_bounds(local)
    prepare._ensure_lease_schema(db)
    assert prepare._claim_lease(db, report_date, "other", local)
    assert prepare._claim_lease(db, report_date, "mine", local) is False
    # The durable key is the report date, so a later scheduler minute cannot
    # overlap the still-live lease.
    assert prepare._claim_lease(db, report_date, "later-minute", _et(1, 16)) is False
