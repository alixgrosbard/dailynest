import sqlite3
from datetime import datetime, timedelta, timezone

from business_report_data import (
    collect_business_data,
    engagement_window_bounds,
    previous_et_day_bounds,
)


class ReadDB:
    # An in-memory SQLite fake. `db_path` is how db_portable.is_postgres tells a
    # SQLite database from a Postgres one; without it the dialect would follow
    # DATABASE_BACKEND, which the Postgres suite forces to postgres.
    db_path = ":memory:"

    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.executescript(
            """
            CREATE TABLE users (
                id TEXT PRIMARY KEY, email TEXT, google_id TEXT, created_at TEXT,
                household_id TEXT, role TEXT, onboarding_complete INTEGER,
                is_preview INTEGER DEFAULT 0
            );
            CREATE TABLE households (
                id TEXT PRIMARY KEY, created_at TEXT, primary_user_id TEXT
            );
            CREATE TABLE user_tokens (user_id TEXT PRIMARY KEY, access_token TEXT);
            CREATE TABLE digest_history (
                id INTEGER PRIMARY KEY, user_id TEXT, sent_at TEXT,
                resend_message_id TEXT, opened_at TEXT, subject TEXT
            );
            CREATE TABLE email_events (
                id INTEGER PRIMARY KEY, resend_event_id TEXT,
                resend_message_id TEXT, event_type TEXT,
                recipient_email TEXT, occurred_at TEXT, received_at TEXT
            );
            """
        )

    def _connection(self):
        class Ctx:
            def __enter__(_self):
                return self.conn
            def __exit__(_self, *_args):
                return False
        return Ctx()

    def add_user(self, uid, email, hh, role="primary", created="2026-09-16T12:00:00+00:00", onboarded=1, google_id="g-user"):
        self.conn.execute(
            "INSERT INTO users VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
            (uid, email, google_id, created, hh, role, onboarded),
        )

    def add_receipt(self, rid, uid, sent, message, subject="Daily Digest"):
        self.conn.execute(
            "INSERT INTO digest_history VALUES (?, ?, ?, ?, NULL, ?)",
            (rid, uid, sent, message, subject),
        )

    def add_event(self, eid, message, kind, recipient, occurred):
        self.conn.execute(
            "INSERT INTO email_events VALUES (?, ?, ?, ?, ?, ?, ?)",
            (eid, eid, message, kind, recipient, occurred, occurred),
        )


def test_delivery_requires_exact_id_and_expected_recipient_and_ignores_opened_at():
    db = ReadDB()
    db.conn.execute("INSERT INTO households VALUES ('h1', '2026-09-16T12:00:00Z', 'u1')")
    db.add_user("u1", "parent@example.com", "h1")
    db.add_user("u2", "partner@example.com", "h1", role="partner")
    db.add_receipt(1, "u1", "2026-09-17T13:00:00Z", "msg-1")
    db.add_receipt(2, "u1", "2026-09-17T13:00:00Z", "msg-1")
    db.conn.execute("UPDATE digest_history SET opened_at = '2026-09-17T14:00:00Z'")
    db.add_event(1, "msg-1", "email.opened", "other@example.com", "2026-09-17T14:00:00Z")
    db.add_event(2, "msg-1", "email.delivered", "parent@example.com", "2026-09-17T14:00:00Z")
    db.conn.commit()

    report = collect_business_data(db, datetime(2026, 9, 18, 10, tzinfo=timezone.utc))
    delivery = report["delivery"]
    assert delivery["submitted"] == 1
    assert delivery["delivered"] == 1
    assert delivery["unknown"] == 0
    assert delivery["rows"][0]["delivery_status"] == "delivered"


def test_only_explicit_test_marker_is_excluded():
    db = ReadDB()
    db.conn.execute("INSERT INTO households VALUES ('h1', '2026-09-16T12:00:00Z', 'u1')")
    db.add_user("u1", "parent@example.com", "h1")
    db.add_receipt(1, "u1", "2026-09-17T13:00:00Z", "math-test")
    db.conn.execute("UPDATE digest_history SET subject = 'Math test results'")
    db.add_event(1, "math-test", "email.delivered", "parent@example.com", "2026-09-17T14:00:00Z")
    db.add_receipt(2, "u1", "2026-09-17T15:00:00Z", "preview")
    db.conn.execute("UPDATE digest_history SET subject = '[TEST] preview' WHERE id = 2")
    db.add_event(2, "preview", "email.delivered", "parent@example.com", "2026-09-17T16:00:00Z")
    db.conn.commit()
    report = collect_business_data(db, datetime(2026, 9, 18, 10, tzinfo=timezone.utc))
    assert report["delivery"]["submitted"] == 1


def test_stuck_requires_pending_identity_and_no_prior_delivered_digest():
    db = ReadDB()
    db.conn.execute("INSERT INTO households VALUES ('h1', '2026-09-10T12:00:00Z', 'u1')")
    db.add_user("u1", "unfinished@example.com", "h1", created="2026-09-16T12:00:00Z", onboarded=0, google_id="pending:u1")
    db.add_user("u2", "reconnect@example.com", None, created="2026-09-16T12:00:00Z", onboarded=0, google_id="g-real")
    db.conn.commit()
    report = collect_business_data(db, datetime(2026, 9, 18, 15, tzinfo=timezone.utc))
    assert [row["email"] for row in report["activation"]["stuck"]] == ["unfinished@example.com"]


def test_prior_confirmed_delivery_excludes_pending_account_from_stuck():
    db = ReadDB()
    db.conn.execute("INSERT INTO households VALUES ('h1', '2026-09-10T12:00:00Z', 'u1')")
    db.add_user("u1", "unfinished@example.com", "h1", created="2026-09-10T12:00:00Z",
                onboarded=0, google_id="pending:u1")
    db.add_receipt(1, "u1", "2026-09-16T12:00:00Z", "old-real")
    db.add_event(1, "old-real", "email.delivered", "unfinished@example.com", "2026-09-16T12:01:00Z")
    db.conn.commit()
    report = collect_business_data(db, datetime(2026, 9, 18, 15, tzinfo=timezone.utc))
    assert report["activation"]["stuck"] == []


def test_missing_provider_id_keeps_engagement_partial_with_other_open_evidence():
    db = ReadDB()
    db.conn.execute("INSERT INTO households VALUES ('h1', '2026-08-01T12:00:00Z', 'u1')")
    db.add_user("u1", "parent@example.com", "h1", created="2026-08-01T12:00:00Z")
    (cur_start, _), (prev_start, _) = engagement_window_bounds(
        datetime(2026, 9, 18, 10, tzinfo=timezone.utc)
    )
    for idx in range(5):
        sent = (cur_start + timedelta(hours=idx + 1)).isoformat()
        db.add_receipt(100 + idx, "u1", sent, f"cur-{idx}")
        db.add_event(100 + idx, f"cur-{idx}", "email.delivered", "parent@example.com", sent)
        db.add_event(200 + idx, f"cur-{idx}", "email.opened", "parent@example.com",
                     (datetime.fromisoformat(sent) + timedelta(hours=1)).isoformat())
    db.add_receipt(999, "u1", (prev_start + timedelta(hours=1)).isoformat(), None)
    db.conn.commit()
    report = collect_business_data(db, datetime(2026, 9, 18, 10, tzinfo=timezone.utc))
    assert report["engagement"]["status"] == "partial"
    assert report["engagement"]["excluded"] >= 1


def test_future_delivery_event_cannot_create_first_delivery():
    db = ReadDB()
    db.conn.execute("INSERT INTO households VALUES ('h1', '2026-09-17T12:00:00Z', 'u1')")
    db.add_user("u1", "new@example.com", "h1", created="2026-09-17T12:00:00Z")
    db.add_receipt(1, "u1", "2026-09-17T13:00:00Z", "future-msg")
    db.add_event(1, "future-msg", "email.delivered", "new@example.com", "2026-09-18T16:00:00Z")
    db.conn.commit()
    report = collect_business_data(db, datetime(2026, 9, 18, 15, tzinfo=timezone.utc))
    assert report["delivery"]["delivered"] == 0
    assert report["activation"]["first_deliveries"] == 0


def test_alert_health_missing_ledger_is_explicitly_unavailable():
    db = ReadDB()
    report = collect_business_data(db, datetime(2026, 9, 18, 10, tzinfo=timezone.utc))
    assert report["alert_health"] == {"status": "unavailable", "issues": []}


def test_alert_health_healthy_ledger_has_no_noise():
    db = ReadDB()
    db.conn.execute("""
        CREATE TABLE lifecycle_sends (
            id TEXT, campaign TEXT, step TEXT, send_status TEXT,
            eligibility TEXT, provider_message_id TEXT, episode_id TEXT,
            created_at TEXT
        )
    """)
    db.conn.commit()
    report = collect_business_data(db, datetime(2026, 9, 18, 10, tzinfo=timezone.utc))
    assert report["alert_health"] == {
        "status": "complete", "issues": [], "truncated": False,
    }


def test_alert_health_reports_expired_unsent_row():
    db = ReadDB()
    db.conn.execute("""
        CREATE TABLE lifecycle_sends (
            id TEXT, campaign TEXT, step TEXT, send_status TEXT,
            eligibility TEXT, provider_message_id TEXT, episode_id TEXT,
            created_at TEXT
        )
    """)
    db.conn.execute(
        "INSERT INTO lifecycle_sends VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("a1", "founder_ops", "incident", "queued",
         '{"retry_until":"2026-09-18T09:00:00+00:00"}',
         None, "incident", "2026-09-18T08:00:00"),
    )
    db.conn.commit()
    report = collect_business_data(db, datetime(2026, 9, 18, 10, tzinfo=timezone.utc))
    assert report["alert_health"]["issues"] == [{
        "campaign": "founder_ops", "step": "incident", "status": "expired",
        "label": "incident",
    }]


def test_alert_health_includes_confirmed_founder_bounce_only():
    db = ReadDB()
    db.conn.execute("""
        CREATE TABLE lifecycle_sends (
            id TEXT, campaign TEXT, step TEXT, send_status TEXT,
            eligibility TEXT, provider_message_id TEXT, episode_id TEXT,
            created_at TEXT
        )
    """)
    payload = ('{"_recipient":"founder@example.com","_subject":"Signup",'
               '"retry_until":"2026-09-19T08:00:00+00:00"}')
    db.conn.execute(
        "INSERT INTO lifecycle_sends VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("a1", "founder_account_alert", "signup", "sent", payload,
         "founder-provider", "signup", "2026-09-18T08:00:00"),
    )
    db.add_event(5, "founder-provider", "email.bounced", "founder@example.com",
                 "2026-09-18T08:01:00Z")
    db.conn.commit()
    report = collect_business_data(db, datetime(2026, 9, 18, 10, tzinfo=timezone.utc))
    assert report["alert_health"]["issues"][0]["status"] == "bounced"


def test_dst_bounds_are_previous_new_york_calendar_day():
    start, end = previous_et_day_bounds(datetime(2026, 11, 2, 15, tzinfo=timezone.utc))
    assert (end - start).total_seconds() == 25 * 3600
    assert start.isoformat() == "2026-11-01T04:00:00+00:00"
    assert end.isoformat() == "2026-11-02T05:00:00+00:00"


def test_engagement_uses_equal_mature_observation_and_minimum_sample():
    db = ReadDB()
    db.conn.execute("INSERT INTO households VALUES ('h1', '2026-08-01T12:00:00Z', 'u1')")
    db.add_user("u1", "parent@example.com", "h1")
    (cur_start, cur_end), (prev_start, prev_end) = engagement_window_bounds(
        datetime(2026, 9, 18, 10, tzinfo=timezone.utc)
    )
    for idx in range(5):
        sent = (cur_start + timedelta(hours=idx + 1)).isoformat()
        db.add_receipt(100 + idx, "u1", sent, f"cur-{idx}")
        db.add_event(100 + idx, f"cur-{idx}", "email.delivered", "parent@example.com", sent)
    for idx in range(5):
        sent = (prev_start + timedelta(hours=idx + 1)).isoformat()
        db.add_receipt(200 + idx, "u1", sent, f"prev-{idx}")
        db.add_event(200 + idx, f"prev-{idx}", "email.delivered", "parent@example.com", sent)
        db.add_event(300 + idx, f"prev-{idx}", "email.opened", "parent@example.com", (datetime.fromisoformat(sent) + timedelta(hours=12)).isoformat())
    db.conn.commit()
    report = collect_business_data(db, datetime(2026, 9, 18, 10, tzinfo=timezone.utc))
    assert report["engagement"]["flagged"][0]["current_sent"] == 5
    assert report["engagement"]["flagged"][0]["current_opened"] == 0


class StripePage:
    def __init__(self, data, has_more=False):
        self.data = data
        self.has_more = has_more


class StripeEvents:
    def __init__(self):
        self.calls = []
        self.pages = [StripePage([
            {"id": "e1", "type": "invoice.paid", "data": {"object": {"amount_paid": 2400, "currency": "usd"}}},
            {"id": "e2", "type": "invoice.paid", "data": {"object": {"amount_paid": 0, "currency": "usd"}}},
        ], has_more=True), StripePage([
            {"id": "e3", "type": "invoice.payment_failed", "data": {"object": {}}},
            {"id": "e4", "type": "customer.subscription.updated", "data": {"object": {"cancel_at_period_end": True}, "previous_attributes": {"cancel_at_period_end": False}}},
        ])]

    def list(self, **kwargs):
        self.calls.append(kwargs)
        return self.pages.pop(0)


class FakeStripe:
    def __init__(self):
        self.Event = StripeEvents()


def test_finances_counts_nonzero_paid_and_requires_cancel_transition():
    db = ReadDB()
    fake = FakeStripe()
    report = collect_business_data(db, datetime(2026, 9, 18, 10, tzinfo=timezone.utc), stripe_client=fake)
    finances = report["finances"]
    assert finances["status"] == "complete"
    assert finances["payments"] == 1
    assert finances["amount_by_currency"] == {"usd": 2400}
    assert finances["failed_payments"] == 1
    assert finances["cancellations_scheduled"] == 1


class PartialStripeEvents:
    def __init__(self):
        self.calls = 0

    def list(self, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return StripePage([{"id": "e1", "type": "invoice.paid", "data": {"object": {"id": "in-1", "amount_paid": 100, "currency": "usd"}}}], has_more=True)
        raise TimeoutError("provider page timed out")


class PartialStripe:
    def __init__(self):
        self.Event = PartialStripeEvents()


def test_partial_stripe_page_preserves_observed_counts_and_status():
    db = ReadDB()
    finances = collect_business_data(
        db, datetime(2026, 9, 18, 10, tzinfo=timezone.utc), stripe_client=PartialStripe()
    )["finances"]
    assert finances["status"] == "partial"
    assert finances["payments"] == 1
    assert finances["notes"]
