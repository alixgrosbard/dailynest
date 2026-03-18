"""
Tests for the Flask web server routes.
All external services (Google OAuth, Database internals) are mocked.
"""

import pytest
from unittest.mock import patch, MagicMock


class TestHealthEndpoint:
    def test_health_returns_200(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.get_json()["status"] == "ok"


class TestLandingPage:
    def test_landing_loads_when_logged_out(self, client):
        resp = client.get("/")
        assert resp.status_code == 200

    def test_landing_redirects_when_logged_in(self, client, app):
        with client.session_transaction() as sess:
            sess["user_id"] = "uid-1"
        resp = client.get("/")
        assert resp.status_code == 302
        assert "/dashboard" in resp.headers["Location"]


class TestAuthRoutes:
    def test_login_redirects_to_google(self, client, app):
        with patch("web_server.get_authorization_url", return_value=("https://accounts.google.com/o/oauth2/auth?test=1", "state-token")):
            resp = client.get("/auth/login")
            assert resp.status_code == 302
            assert "accounts.google.com" in resp.headers["Location"]

    def test_logout_clears_session(self, client, app):
        with client.session_transaction() as sess:
            sess["user_id"] = "uid-1"
        resp = client.get("/auth/logout")
        assert resp.status_code == 302
        with client.session_transaction() as sess:
            assert "user_id" not in sess

    def test_callback_handles_error(self, client, app):
        with patch("web_server.handle_oauth_callback", side_effect=Exception("OAuth failed")):
            resp = client.get("/auth/callback?code=bad&state=x")
            assert resp.status_code == 302
            assert "/" in resp.headers["Location"]


class TestOnboardingRequiresLogin:
    def test_onboard_redirects_when_not_logged_in(self, client, app):
        resp = client.get("/onboard")
        assert resp.status_code == 302
        assert "/auth/login" in resp.headers["Location"]

    def test_onboard_accessible_when_logged_in(self, client, app, temp_db, mock_user):
        # Create user in the temp DB so the lookup succeeds
        uid = temp_db.create_user(mock_user["email"], mock_user["google_id"], mock_user["display_name"])
        with client.session_transaction() as sess:
            sess["user_id"] = uid
        resp = client.get("/onboard")
        assert resp.status_code == 200


class TestDashboardRequiresLoginAndOnboarding:
    def test_dashboard_redirects_when_not_logged_in(self, client, app):
        resp = client.get("/dashboard")
        assert resp.status_code == 302
        assert "/auth/login" in resp.headers["Location"]

    def test_dashboard_redirects_to_onboard_when_not_onboarded(self, client, app, temp_db, mock_user):
        uid = temp_db.create_user(mock_user["email"], mock_user["google_id"], mock_user["display_name"])
        # onboarding_complete is 0 by default
        with client.session_transaction() as sess:
            sess["user_id"] = uid
        resp = client.get("/dashboard")
        assert resp.status_code == 302
        assert "/onboard" in resp.headers["Location"]

    def test_dashboard_loads_when_onboarded(self, client, app, temp_db, mock_user):
        uid = temp_db.create_user(mock_user["email"], mock_user["google_id"], mock_user["display_name"])
        temp_db.update_user(uid, onboarding_complete=1)
        with client.session_transaction() as sess:
            sess["user_id"] = uid
        resp = client.get("/dashboard")
        assert resp.status_code == 200


class TestSettingsRequireAuth:
    def test_settings_redirects_when_not_logged_in(self, client, app):
        resp = client.get("/settings")
        assert resp.status_code == 302
        assert "/auth/login" in resp.headers["Location"]

    def test_settings_redirects_when_not_onboarded(self, client, app, temp_db, mock_user):
        uid = temp_db.create_user(mock_user["email"], mock_user["google_id"], mock_user["display_name"])
        with client.session_transaction() as sess:
            sess["user_id"] = uid
        resp = client.get("/settings")
        assert resp.status_code == 302
        assert "/onboard" in resp.headers["Location"]

    def test_settings_loads_when_onboarded(self, client, app, temp_db, mock_user):
        uid = temp_db.create_user(mock_user["email"], mock_user["google_id"], mock_user["display_name"])
        temp_db.update_user(uid, onboarding_complete=1)
        with client.session_transaction() as sess:
            sess["user_id"] = uid
        resp = client.get("/settings")
        assert resp.status_code == 200
