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
        assert "Start free trial" in body
        assert "Start before the first bell" not in body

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


class TestBackToSchoolR2Layout:
    """BTS keeps its own campaign hero/proof-points/CTA (checked before the
    shared preview_r2 branches in every block) but inherits the current
    homepage design system for the shared middle sections: capture cards,
    security block, texting demo, share-the-load, and their new order."""

    def test_hero_keeps_campaign_copy_and_try_it_free(self, client, app, monkeypatch):
        monkeypatch.setenv("BACK_TO_SCHOOL_ENABLED", "1")
        body = client.get("/back-to-school").get_data(as_text=True)
        assert "The first week of school." in body
        assert "Already handled." in body
        assert "Start free trial" in body
        assert "Start before the first bell" not in body

    def test_does_not_use_homepage_kid_inbox_copy(self, client, app, monkeypatch):
        # BTS's own hero_variant branch is checked before preview_r2 in every
        # title/hero/meta block, so it must never show the homepage's copy.
        monkeypatch.setenv("BACK_TO_SCHOOL_ENABLED", "1")
        body = client.get("/back-to-school").get_data(as_text=True)
        assert "kid inbox" not in body
        assert "<title>The first week of school, already handled. DailyNest.</title>" in body

    def test_shared_sections_use_r2_layout(self, client, app, monkeypatch):
        monkeypatch.setenv("BACK_TO_SCHOOL_ENABLED", "1")
        body = client.get("/back-to-school").get_data(as_text=True)
        assert "Reminder: early pick up tomorrow for Ethan" in body
        # Texting cut to one mockup 2026-07-29 (founder), so no reply
        # bubble renders on any page sharing the R2 template.
        assert "on API terms that keep it out of their training by default" in body
        assert "Read-only by design" in body
        assert "<h3>Text it to us" not in body  # old third capture card dropped
        assert "timeline of their year" not in body  # replaced by texting demo

    def test_shared_section_order_matches_homepage(self, client, app, monkeypatch):
        monkeypatch.setenv("BACK_TO_SCHOOL_ENABLED", "1")
        body = client.get("/back-to-school").get_data(as_text=True)
        # 2026-07-29: capture section cut. 2026-07-31: texting PROMOTED
        # above pricing (founder). BTS shares the homepage's blocks, so
        # its order must track the homepage's.
        order = ['How it works', 'The night before, we text you.',
                 'CASA VERIFIED', 'Share the load', 'One membership.']
        positions = [body.find(s) for s in order]
        for s, p in zip(order, positions):
            assert p != -1, f"missing on /back-to-school: {s!r}"
        assert positions == sorted(positions)

    def test_uses_generic_share_image_not_homepage_image(self, client, app, monkeypatch):
        # BTS doesn't have its own OG image yet; it must fall back to the
        # generic v2 image, never the homepage's kid-inbox-specific one.
        monkeypatch.setenv("BACK_TO_SCHOOL_ENABLED", "1")
        body = client.get("/back-to-school").get_data(as_text=True)
        assert "og-image-v2.png" in body
        assert "og-image-r2.png" not in body

    def test_ignores_homepage_kill_switch(self, client, app, monkeypatch):
        # /back-to-school sets preview_r2=True unconditionally (like /preview),
        # independent of HOMEPAGE_R2, so rolling back the homepage doesn't
        # also roll back the campaign page.
        monkeypatch.setenv("BACK_TO_SCHOOL_ENABLED", "1")
        monkeypatch.setenv("HOMEPAGE_R2", "0")
        body = client.get("/back-to-school").get_data(as_text=True)
        assert "Reminder: early pick up tomorrow for Ethan" in body
