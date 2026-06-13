"""Smoke tests for /admin/camp-detection — the INBOX-BASED camp-detection
surfacing endpoint. Confirms key-gating (fail-closed), founder-gating on the
mutating apply=1 action, dry-run-persists-nothing, and the start/poll wiring.
"""
import time


class TestCampDetectionEndpoint:
    def test_requires_admin_key(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        resp = client.get("/admin/camp-detection?key=wrong&user=a@e.com")
        assert resp.status_code == 404

    def test_fails_closed_when_admin_key_unset(self, client, monkeypatch):
        monkeypatch.delenv("ADMIN_KEY", raising=False)
        resp = client.get("/admin/camp-detection?key=&user=a@e.com")
        assert resp.status_code == 404

    def test_missing_user_is_400(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        resp = client.get("/admin/camp-detection?key=secret")
        assert resp.status_code == 400

    def test_apply_is_founder_gated(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        resp = client.get(
            "/admin/camp-detection?key=secret&user=someone@else.com&apply=1")
        assert resp.status_code == 403

    def _wire_fake(self, monkeypatch, persisted_calls):
        import web_server
        import camp_detection

        class _FakeDB:
            def get_user_by_email(self, email):
                return {"id": "u1", "email": email}

            def upsert_detected_camp(self, *a, **k):
                persisted_calls.append((a, k))

        monkeypatch.setattr(web_server, "Database", lambda *a, **k: _FakeDB())
        monkeypatch.setattr(
            camp_detection, "detect_camps_for_user",
            lambda db, uid, llm_call=None: [
                camp_detection.DetectedCamp(
                    domain="mail.campminder.com",
                    camp_name="Ramapo Country Day Camp",
                    confidence=0.9, signals=["camp-platform sender"],
                    email_count=3)])
        # No ANTHROPIC_API_KEY -> no AI confirm path.
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    def _poll(self, client, url):
        data = None
        for _ in range(50):
            data = client.get(url + "&poll=1").get_json()
            if data.get("status") == "done" or data.get("error"):
                break
            time.sleep(0.02)
        return data

    def test_dry_run_persists_nothing(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        persisted = []
        self._wire_fake(monkeypatch, persisted)

        url = "/admin/camp-detection?key=secret&user=alix@e.com"
        start = client.get(url)
        assert start.status_code == 200
        assert start.get_json()["status"] == "started"

        data = self._poll(client, url)
        assert data["status"] == "done"
        assert data["detected_count"] == 1
        assert data["detected_camps"][0]["domain"] == "mail.campminder.com"
        assert data["applied"] is False
        assert data["persisted"] == 0
        assert persisted == []  # dry-run wrote NOTHING

    def test_apply_persists_for_founder(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        persisted = []
        self._wire_fake(monkeypatch, persisted)

        url = "/admin/camp-detection?key=secret&user=alixgrosbard@gmail.com&apply=1"
        start = client.get(url)
        assert start.status_code == 200

        data = self._poll(client, url)
        assert data["status"] == "done"
        assert data["applied"] is True
        assert data["persisted"] == 1
        assert len(persisted) == 1  # upsert was called once
