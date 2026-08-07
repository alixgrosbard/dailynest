"""
Smoke tests for the /admin/qa/spot-check admin endpoint — confirms the route
is wired to run_digest_qa end-to-end through Flask and is key-gated.
"""

import pytest


@pytest.fixture
def open_window(monkeypatch):
    """Hold the quiet-window guard open (2026-08-07).

    QA_QUIET_WINDOW_GUARD refuses to grade outside 02:00-08:00 UTC. Without
    this, the two tests below pass or fail depending on the WALL CLOCK of
    whoever runs the suite once that flag is set — they were written before
    the guard existed and assert 200/202 unconditionally. Patching the
    window (rather than unsetting the flag) means they exercise the
    flag-ON path too, which is the state we're trying to prove is safe.
    """
    import digest_qa
    monkeypatch.setattr(digest_qa, "quiet_window_state",
                        lambda now=None: (True, "test: window held open."))


class TestQaSpotCheckEndpoint:
    def test_requires_admin_key(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        resp = client.get("/admin/qa/spot-check?key=wrong")
        assert resp.status_code == 404

    def test_fails_closed_when_admin_key_unset(self, client, monkeypatch):
        monkeypatch.delenv("ADMIN_KEY", raising=False)
        resp = client.get("/admin/qa/spot-check?key=")
        assert resp.status_code == 404

    def test_sync_run_returns_summary(self, client, monkeypatch, open_window):
        # Fresh temp DB has no users -> all-clear, but the route must wire up
        # and return a summary without error.
        monkeypatch.setenv("ADMIN_KEY", "secret")
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)  # deterministic-only
        resp = client.get("/admin/qa/spot-check?key=secret&sync=1")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["status"] == "ok"
        assert data["reviewed"] == 0

    def test_async_default_returns_started(self, client, monkeypatch,
                                           open_window):
        monkeypatch.setenv("ADMIN_KEY", "secret")
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        # Keep the background thread from touching a torn-down temp DB: stub
        # both the DB constructor and the worker so the thread is a no-op.
        from unittest.mock import MagicMock
        import web_server, digest_qa
        monkeypatch.setattr(web_server, "Database", lambda *a, **k: MagicMock())
        monkeypatch.setattr(digest_qa, "run_digest_qa", lambda *a, **k: {"reviewed": 0})
        resp = client.get("/admin/qa/spot-check?key=secret")
        assert resp.status_code == 202
        assert resp.get_json()["status"] == "started"
