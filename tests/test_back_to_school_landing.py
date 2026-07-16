"""
Tests for the /back-to-school September landing variant.

The route is dark by default: BACK_TO_SCHOOL_ENABLED gates it, read at call
time. Flag off -> redirect to /. Flag on -> render the variant hero.
"""

import pytest


class TestBackToSchoolFlagOff:
    def test_redirects_to_root_when_flag_unset(self, client, app, monkeypatch):
        monkeypatch.delenv("BACK_TO_SCHOOL_ENABLED", raising=False)
        resp = client.get("/back-to-school")
        assert resp.status_code == 302
        assert resp.headers["Location"] == "/"

    def test_redirects_to_root_when_flag_falsey(self, client, app, monkeypatch):
        monkeypatch.setenv("BACK_TO_SCHOOL_ENABLED", "0")
        resp = client.get("/back-to-school")
        assert resp.status_code == 302
        assert resp.headers["Location"] == "/"


class TestBackToSchoolFlagOn:
    def test_renders_variant_when_flag_on(self, client, app, monkeypatch):
        monkeypatch.setenv("BACK_TO_SCHOOL_ENABLED", "1")
        resp = client.get("/back-to-school")
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        # Headline (coral upright + blue italic em)
        assert "The first week of school." in body
        assert "Already handled." in body
        # CTA button text
        assert "Start before the first bell" in body

    def test_true_string_also_enables(self, client, app, monkeypatch):
        monkeypatch.setenv("BACK_TO_SCHOOL_ENABLED", "true")
        resp = client.get("/back-to-school")
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert "The first week of school." in body

    def test_captures_ref_param_into_session(self, client, app, monkeypatch):
        # Read the session the server wrote via flask.session inside a
        # `with client:` block — session_transaction after a GET reads a
        # fresh session and won't see server-set keys (same behavior as the
        # existing /picture-day route).
        from flask import session
        monkeypatch.setenv("BACK_TO_SCHOOL_ENABLED", "on")
        with client:
            resp = client.get("/back-to-school?ref=abc123")
            assert resp.status_code == 200
            assert session.get("referrer_id") == "abc123"
