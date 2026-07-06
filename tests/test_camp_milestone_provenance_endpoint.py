"""Tests for /admin/camp-milestone-provenance (task #15 class check).

READ-ONLY endpoint: for milestone-looking camp events created in the last N
days it re-fetches the source email and asserts the event's date is EXPLICIT in
subject+body (i.e. strip_guessed_dates would leave it alone). A FAIL means a
fabricated milestone date the phantom-date net should catch. Healthy = zero
failures. Confirms key-gating (fail-closed), the milestone scoping, and that a
fabricated date is flagged while a grounded one passes.
"""


class _FakeGmail:
    def __init__(self, by_id):
        self._by_id = by_id

    def _get_email_details(self, gid):
        return self._by_id.get(gid)


class _FakeConn:
    def __init__(self, rows):
        self._rows = rows

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, sql, params):
        return self

    def fetchall(self):
        return self._rows


def _wire(monkeypatch, rows, emails_by_id):
    import web_server

    class _FakeDB:
        def get_user_by_email(self, email):
            return {"id": "u1", "email": email}

        def get_active_users(self):
            return [{"id": "u1", "email": "a@e.com"}]

        def _connection(self):
            return _FakeConn(rows)

    monkeypatch.setattr(web_server, "Database", lambda *a, **k: _FakeDB())

    import auth
    monkeypatch.setattr(auth, "get_user_credentials", lambda uid: object())

    import gmail_client
    monkeypatch.setattr(
        gmail_client, "GmailClient",
        lambda *a, **k: _FakeGmail(emails_by_id))


class TestCampMilestoneProvenanceEndpoint:
    def test_requires_admin_key(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        resp = client.get(
            "/admin/camp-milestone-provenance?key=wrong&user=a@e.com")
        assert resp.status_code == 404

    def test_fails_closed_when_admin_key_unset(self, client, monkeypatch):
        monkeypatch.delenv("ADMIN_KEY", raising=False)
        resp = client.get(
            "/admin/camp-milestone-provenance?key=&user=a@e.com")
        assert resp.status_code == 404

    def test_missing_user_is_400(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        resp = client.get("/admin/camp-milestone-provenance?key=secret")
        assert resp.status_code == 400

    def test_grounded_milestone_passes(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        rows = [{"event_id": "e1", "title": "Visiting Day - Camp Walden",
                 "start_time": "2026-07-19", "source_email_id": "gA"}]
        emails = {"gA": {"subject": "Camp Walden",
                         "body": "Visiting day is July 19. See you there."}}
        _wire(monkeypatch, rows, emails)
        data = client.get(
            "/admin/camp-milestone-provenance?key=secret&user=a@e.com"
        ).get_json()
        assert data["checked"] == 1
        assert data["failed"] == 0
        assert data["healthy"] is True

    def test_fabricated_milestone_is_flagged(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        # Event dated July 19 but the source email (sent ~7 weeks earlier) has
        # NO such date and no relative reference that could reach it.
        rows = [{"event_id": "e2", "title": "Visiting Day - Camp Walden",
                 "start_time": "2026-07-19", "source_email_id": "gB"}]
        emails = {"gB": {"subject": "Camp logistics",
                         "date": "Mon, 1 Jun 2026 09:00:00 -0400",
                         "body": "Bus 13 leaves at 8am. Pack a lunch."}}
        _wire(monkeypatch, rows, emails)
        data = client.get(
            "/admin/camp-milestone-provenance?key=secret&user=a@e.com"
        ).get_json()
        assert data["checked"] == 1
        assert data["failed"] == 1
        assert data["healthy"] is False
        assert data["failures"][0]["event_id"] == "e2"

    def test_non_milestone_events_ignored(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        # A plain event that isn't a camp milestone -> not scoped in, no fetch.
        rows = [{"event_id": "e3", "title": "Soccer practice",
                 "start_time": "2026-07-19", "source_email_id": "gC"}]
        _wire(monkeypatch, rows, {})
        data = client.get(
            "/admin/camp-milestone-provenance?key=secret&user=a@e.com"
        ).get_json()
        assert data["milestone_events_found"] == 0
        assert data["checked"] == 0
        assert data["healthy"] is True
