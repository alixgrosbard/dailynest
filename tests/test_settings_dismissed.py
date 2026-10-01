"""Tests for the "Dismissed items" restore page (/settings/dismissed)
and its restore endpoint (/settings/dismissed/restore/<kind>/<id>).

The dismiss modal has always promised "you can restore it from your
dismissed items in settings"; this page is the thing behind that promise.

Route auth in this suite is exercised via app.test_request_context + a
pre-populated session, calling the view function directly. That's the
established workaround for the test env's SESSION_COOKIE_DOMAIN /
SESSION_COOKIE_SECURE constraint (see TestOnboardChildrenContinue in
test_web.py) which stops the test client's cookie from reaching the server
on http://localhost.
"""

import pytest
from tests.neutral_db import session as neutral_session
from flask import session


def _as_text(rv):
    """A view can return a str (render_template) or a Response (when a
    decorator wraps it). Normalize to text for assertions."""
    if isinstance(rv, str):
        return rv
    return rv.get_data(as_text=True)


def _make_onboarded_user(db, email="parent@example.com"):
    # grandfathered=1 clears the onboarding_required billing gate (no Stripe
    # customer in tests) so the view runs instead of redirecting to
    # /billing/setup-required.
    uid = db.create_user(email, "google-" + email, "Test Parent")
    db.update_user(uid, onboarding_complete=1, grandfathered=1)
    return uid


def _seed_dismissed_event(db, user_id, title, kid=None, start="2026-08-01",
                          event_id=None):
    import uuid
    eid = event_id or f"evt-{uuid.uuid4().hex[:8]}"
    db.add_pending_event(
        event_id=eid, title=title, start_time=start,
        child_name=kid, user_id=user_id,
    )
    db.dismiss_event(user_id, eid)
    return eid


def _seed_dismissed_action(db, user_id, task, kid=None, deadline="2026-08-01",
                           item_id=None):
    import uuid
    aid = item_id or f"act-{uuid.uuid4().hex[:8]}"
    db.add_action_item(
        item_id=aid, task=task, user_id=user_id,
        deadline=deadline, child_name=kid,
    )
    db.dismiss_action_item(user_id, aid)
    return aid


# ============ DB layer: get_dismissed_items_detailed ============

class TestGetDismissedItemsDetailed:
    def test_returns_events_and_actions(self, temp_db):
        uid = _make_onboarded_user(temp_db)
        _seed_dismissed_event(temp_db, uid, "Spring Concert", kid="Jack")
        _seed_dismissed_action(temp_db, uid, "Sign permission slip", kid="Lucie")

        items = temp_db.get_dismissed_items_detailed(uid)
        kinds = {i["kind"] for i in items}
        titles = {i["title"] for i in items}
        assert kinds == {"event", "action"}
        assert "Spring Concert" in titles
        assert "Sign permission slip" in titles

    def test_carries_id_kid_date_and_dismissed_at(self, temp_db):
        uid = _make_onboarded_user(temp_db)
        eid = _seed_dismissed_event(temp_db, uid, "Field Day", kid="Jack",
                                    start="2026-08-15")
        items = temp_db.get_dismissed_items_detailed(uid)
        row = next(i for i in items if i["title"] == "Field Day")
        assert row["id"] == eid
        assert row["kid"] == "Jack"
        assert row["item_date"] == "2026-08-15"
        assert row["dismissed_at"]  # populated

    def test_only_returns_dismissed_rows(self, temp_db):
        uid = _make_onboarded_user(temp_db)
        # A live (non-dismissed) event must not appear.
        temp_db.add_pending_event(
            event_id="evt-live", title="Live Event",
            start_time="2026-08-01", user_id=uid,
        )
        _seed_dismissed_event(temp_db, uid, "Dismissed Event")
        items = temp_db.get_dismissed_items_detailed(uid)
        titles = {i["title"] for i in items}
        assert "Dismissed Event" in titles
        assert "Live Event" not in titles

    def test_scoped_to_user(self, temp_db):
        uid_a = _make_onboarded_user(temp_db, "a@example.com")
        uid_b = _make_onboarded_user(temp_db, "b@example.com")
        _seed_dismissed_event(temp_db, uid_a, "A's Event")
        _seed_dismissed_event(temp_db, uid_b, "B's Event")
        items_a = temp_db.get_dismissed_items_detailed(uid_a)
        titles_a = {i["title"] for i in items_a}
        assert "A's Event" in titles_a
        assert "B's Event" not in titles_a

    def test_sixty_day_window_respected(self, temp_db):
        uid = _make_onboarded_user(temp_db)
        eid = _seed_dismissed_event(temp_db, uid, "Old Dismiss")
        # Backdate the dismiss to 90 days ago — outside the 60-day window.
        with neutral_session(temp_db) as conn:
            conn.execute(
                "UPDATE pending_events SET dismissed_at = datetime('now', '-90 days') "
                "WHERE event_id = ?", (eid,))
            conn.commit()
        items = temp_db.get_dismissed_items_detailed(uid, days=60)
        assert all(i["title"] != "Old Dismiss" for i in items)
        # Widening the window brings it back.
        items_wide = temp_db.get_dismissed_items_detailed(uid, days=120)
        assert any(i["title"] == "Old Dismiss" for i in items_wide)


# ============ Route: GET /settings/dismissed ============

class TestDismissedPageAuth:
    def test_requires_login(self, client, app):
        resp = client.get("/settings/dismissed")
        assert resp.status_code == 302
        assert "/auth/login" in resp.headers["Location"]

    def test_renders_when_authed(self, app, temp_db):
        from web_server import settings_dismissed
        uid = _make_onboarded_user(temp_db)
        _seed_dismissed_event(temp_db, uid, "Spring Concert", kid="Jack")
        with app.test_request_context("/settings/dismissed"):
            session["user_id"] = uid
            html = _as_text(settings_dismissed())
        assert "Spring Concert" in html
        assert "Jack" in html
        assert "Restore" in html

    def test_lists_only_own_items(self, app, temp_db):
        from web_server import settings_dismissed
        uid_a = _make_onboarded_user(temp_db, "a@example.com")
        uid_b = _make_onboarded_user(temp_db, "b@example.com")
        _seed_dismissed_event(temp_db, uid_a, "A Only Event")
        _seed_dismissed_event(temp_db, uid_b, "B Only Event")
        with app.test_request_context("/settings/dismissed"):
            session["user_id"] = uid_a
            html = _as_text(settings_dismissed())
        assert "A Only Event" in html
        assert "B Only Event" not in html

    def test_empty_state(self, app, temp_db):
        from web_server import settings_dismissed
        uid = _make_onboarded_user(temp_db)
        with app.test_request_context("/settings/dismissed"):
            session["user_id"] = uid
            html = _as_text(settings_dismissed())
        assert "Nothing here." in html
        assert "60 days" in html


# ============ Route: POST /settings/dismissed/restore/<kind>/<id> ============

class TestRestore:
    def test_restore_event_round_trip(self, app, temp_db):
        from web_server import settings_dismissed, settings_dismissed_restore
        uid = _make_onboarded_user(temp_db)
        eid = _seed_dismissed_event(temp_db, uid, "Recital", kid="Jack")

        # Appears in the list first.
        with app.test_request_context("/settings/dismissed"):
            session["user_id"] = uid
            html = _as_text(settings_dismissed())
        assert "Recital" in html

        # Restore it.
        with app.test_request_context(
            f"/settings/dismissed/restore/event/{eid}", method="POST"
        ):
            session["user_id"] = uid
            resp = settings_dismissed_restore("event", eid)
        assert resp.status_code == 302
        assert "/settings/dismissed" in resp.headers["Location"]

        # Row is undismissed in the DB.
        with neutral_session(temp_db) as conn:
            cur = conn.execute(
                "SELECT dismissed_at FROM pending_events WHERE event_id = ?", (eid,))
            assert cur.fetchone()[0] is None

        # Gone from the dismissed list.
        with app.test_request_context("/settings/dismissed"):
            session["user_id"] = uid
            html2 = _as_text(settings_dismissed())
        assert "Recital" not in html2

    def test_restore_action_round_trip(self, app, temp_db):
        from web_server import settings_dismissed_restore
        uid = _make_onboarded_user(temp_db)
        aid = _seed_dismissed_action(temp_db, uid, "RSVP to party")
        with app.test_request_context(
            f"/settings/dismissed/restore/action/{aid}", method="POST"
        ):
            session["user_id"] = uid
            resp = settings_dismissed_restore("action", aid)
        assert resp.status_code == 302
        with neutral_session(temp_db) as conn:
            cur = conn.execute(
                "SELECT dismissed_at FROM action_items WHERE item_id = ?", (aid,))
            assert cur.fetchone()[0] is None

    def test_restore_rejects_other_users_item(self, app, temp_db):
        from web_server import settings_dismissed_restore
        uid_a = _make_onboarded_user(temp_db, "a@example.com")
        uid_b = _make_onboarded_user(temp_db, "b@example.com")
        eid = _seed_dismissed_event(temp_db, uid_b, "B's Event")

        # User A tries to restore B's event id.
        with app.test_request_context(
            f"/settings/dismissed/restore/event/{eid}", method="POST"
        ):
            session["user_id"] = uid_a
            resp = settings_dismissed_restore("event", eid)
        assert resp.status_code == 302
        # B's event stays dismissed.
        with neutral_session(temp_db) as conn:
            cur = conn.execute(
                "SELECT dismissed_at FROM pending_events WHERE event_id = ?", (eid,))
            assert cur.fetchone()[0] is not None

    def test_restore_logs_engagement_event(self, app, temp_db):
        from web_server import settings_dismissed_restore
        uid = _make_onboarded_user(temp_db)
        eid = _seed_dismissed_event(temp_db, uid, "Concert")
        with app.test_request_context(
            f"/settings/dismissed/restore/event/{eid}", method="POST"
        ):
            session["user_id"] = uid
            settings_dismissed_restore("event", eid)
        with neutral_session(temp_db) as conn:
            cur = conn.execute(
                "SELECT event_type, item_kind, item_id FROM engagement_events "
                "WHERE user_id = ? AND event_type = 'restored'", (uid,))
            row = cur.fetchone()
        assert row is not None
        assert row[0] == "restored"
        assert row[1] == "event"
        assert row[2] == eid

    def test_bad_kind_redirects_without_error(self, app, temp_db):
        from web_server import settings_dismissed_restore
        uid = _make_onboarded_user(temp_db)
        with app.test_request_context(
            "/settings/dismissed/restore/bogus/xyz", method="POST"
        ):
            session["user_id"] = uid
            resp = settings_dismissed_restore("bogus", "xyz")
        assert resp.status_code == 302
        assert "/settings/dismissed" in resp.headers["Location"]


class TestRestoredIsPositiveSignalForLup:
    """'restored' must be in the aggregator's positive-signal whitelist so a
    restore counts as a keep-visible counter to the prior dismiss."""

    def test_restored_in_aggregator_positive_events(self):
        import inspect
        import lup_aggregator
        src = inspect.getsource(lup_aggregator)
        assert "'restored'" in src

    def test_log_engagement_event_accepts_restored(self, temp_db):
        uid = _make_onboarded_user(temp_db)
        rid = temp_db.log_engagement_event(
            user_id=uid, item_kind="event", item_id="evt-x",
            event_type="restored", source="settings_dismissed",
        )
        assert rid is not None
