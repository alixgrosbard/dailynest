"""Smoke tests for /admin/recall/audit — the PROACTIVE RECALL surfacing
endpoint. Confirms key-gating (fail-closed), founder-gating on the mutating
recover/rescan actions, and the dry-run start/poll wiring.
"""


class TestRecallAuditEndpoint:
    def test_requires_admin_key(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        resp = client.get("/admin/recall/audit?key=wrong&user=a@e.com")
        assert resp.status_code == 404

    def test_fails_closed_when_admin_key_unset(self, client, monkeypatch):
        monkeypatch.delenv("ADMIN_KEY", raising=False)
        resp = client.get("/admin/recall/audit?key=&user=a@e.com")
        assert resp.status_code == 404

    def test_missing_user_is_400(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        resp = client.get("/admin/recall/audit?key=secret")
        assert resp.status_code == 400

    def test_recover_is_founder_gated(self, client, monkeypatch):
        # A non-founder user cannot trigger the mutating recover action.
        monkeypatch.setenv("ADMIN_KEY", "secret")
        resp = client.get(
            "/admin/recall/audit?key=secret&user=someone@else.com&recover=1")
        assert resp.status_code == 403

    def test_rescan_is_founder_gated(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        resp = client.get(
            "/admin/recall/audit?key=secret&user=someone@else.com&rescan=1")
        assert resp.status_code == 403

    def test_dry_run_start_then_poll(self, client, monkeypatch):
        # Dry-run is open to any admin-key holder. Stub Database + recall_review
        # so the background worker is deterministic and never touches a real DB.
        monkeypatch.setenv("ADMIN_KEY", "secret")
        import web_server
        import recall_review

        class _U(dict):
            pass

        class _FakeDB:
            def get_user_by_email(self, email):
                return {"id": "u1", "email": email}

        monkeypatch.setattr(web_server, "Database", lambda *a, **k: _FakeDB())
        monkeypatch.setattr(recall_review, "review_drops",
                            lambda db, uid, days=30, **k: [
                                {"gmail_id": "g1", "sender": "office@ramapocamp.com",
                                 "subject": "schedule", "tier": "marketing",
                                 "reason": "promo", "why": "camp sender"}])
        monkeypatch.setattr(recall_review, "coverage_report",
                            lambda db, uid, days=60: {
                                "camp_coverage_gaps": [], "always_dropped_senders": []})

        start = client.get("/admin/recall/audit?key=secret&user=alix@e.com&days=30")
        assert start.status_code == 200
        assert start.get_json()["status"] == "started"

        # Poll until the background thread fills the store (bounded).
        import time
        data = None
        for _ in range(50):
            poll = client.get(
                "/admin/recall/audit?key=secret&user=alix@e.com&days=30&poll=1")
            data = poll.get_json()
            if data.get("status") == "done":
                break
            time.sleep(0.02)
        assert data["status"] == "done"
        assert data["drop_review"]["likely_missed"] == 1
        assert data["actions"]["dry_run"] is True
        assert data["actions"]["recovered_drops"] == 0
