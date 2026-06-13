"""Smoke tests for /admin/camp-lookback — the one-time CAMP-SEASON LOOKBACK
fleet endpoint. Confirms key-gating (fail-closed), founder-gating on the
mutating execute=1 action, single-&email dry-run wiring, and the start/poll
shape. The heavy scan/detect side is unit-tested in test_camp_lookback.py;
here we only prove the route plumbing + gates.
"""
import time


class TestCampLookbackEndpoint:
    def test_requires_admin_key(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        resp = client.get("/admin/camp-lookback?key=wrong")
        assert resp.status_code == 404

    def test_fails_closed_when_admin_key_unset(self, client, monkeypatch):
        monkeypatch.delenv("ADMIN_KEY", raising=False)
        resp = client.get("/admin/camp-lookback?key=")
        assert resp.status_code == 404

    def test_execute_is_founder_gated(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        resp = client.get(
            "/admin/camp-lookback?key=secret&email=someone@else.com&execute=1")
        assert resp.status_code == 403

    def _poll(self, client, url):
        data = None
        for _ in range(80):
            data = client.get(url + "&poll=1").get_json()
            if data and (data.get("status") == "done" or data.get("error")):
                break
            time.sleep(0.02)
        return data

    def test_single_email_dry_run(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        import web_server
        import camp_lookback

        class _FakeDB:
            def get_user_by_email(self, email):
                return {"id": "u1", "email": email}

        monkeypatch.setattr(web_server, "Database", lambda *a, **k: _FakeDB())
        # Stub the scanner build to a non-None sentinel (no Gmail/Anthropic),
        # and stub lookback_for_user so nothing real runs.
        monkeypatch.setattr(
            web_server, "_build_lookback_scanner_for",
            lambda db, uid: object())
        monkeypatch.setattr(
            camp_lookback, "lookback_for_user",
            lambda db, uid, scanner=None, days=21, execute=False, **k: {
                "user_id": uid, "window_days": days,
                "emails_in_window": 4, "new_would_ingest": 2,
                "candidate_camp_emails": [{"gmail_id": "c1"}],
                "executed": execute, "events_persisted": 0,
                "camps_detected": 0})

        url = "/admin/camp-lookback?key=secret&email=alix@e.com&days=14"
        start = client.get(url)
        assert start.status_code == 200
        assert start.get_json()["status"] == "started"

        data = self._poll(client, url)
        assert data["status"] == "done"
        assert data["per_user"][0]["new_would_ingest"] == 2
        assert data["executed"] is False
