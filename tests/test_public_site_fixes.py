"""Regression tests for the public-site mechanical fix batch.

Covers: blog 404 for unknown slug, robots.txt Sitemap line, dynamic sitemap
generation, /v2 + /v2b admin gating, FAQ FAQPage JSON-LD, and orphan-page
footer links on the landing page.
"""

import pytest


class TestBlog404:
    def test_unknown_slug_returns_404(self, client, app):
        resp = client.get('/blog/this-slug-does-not-exist')
        assert resp.status_code == 404

    def test_known_slug_still_renders(self, client, app):
        # A real slug from blog_posts.py must still return 200.
        resp = client.get('/blog/missed-permission-slip')
        assert resp.status_code == 200


class TestRobotsAndSitemap:
    def test_robots_points_at_dynamic_sitemap(self, client, app):
        resp = client.get('/robots.txt')
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert 'Sitemap: https://dailynest.io/sitemap.xml' in body
        # The old /static/ path must be gone.
        assert '/static/sitemap.xml' not in body

    def test_sitemap_generated_dynamically(self, client, app):
        resp = client.get('/sitemap.xml')
        assert resp.status_code == 200
        assert resp.mimetype == 'application/xml'
        body = resp.get_data(as_text=True)
        assert '<urlset' in body
        assert 'https://dailynest.io/' in body
        assert 'https://dailynest.io/faq' in body
        assert 'https://dailynest.io/pricing' in body
        assert 'https://dailynest.io/family-calendar' in body
        assert 'https://dailynest.io/kids-schedule' in body
        assert 'https://dailynest.io/skylight' in body
        assert 'https://dailynest.io/class-chat' in body

    def test_sitemap_includes_blog_posts(self, client, app):
        resp = client.get('/sitemap.xml')
        body = resp.get_data(as_text=True)
        # Blog posts come from blog_posts.py, not a hand-maintained file.
        assert 'https://dailynest.io/blog/missed-permission-slip' in body


class TestDesignMockupsGated:
    def test_v2_404_without_admin_key(self, client, app):
        resp = client.get('/v2')
        assert resp.status_code == 404

    def test_v2b_404_without_admin_key(self, client, app):
        resp = client.get('/v2b')
        assert resp.status_code == 404

    def test_v2_accessible_with_admin_key(self, client, app, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-value')
        resp = client.get('/v2?key=test-admin-key-value')
        assert resp.status_code == 200

    def test_v2_404_with_wrong_key(self, client, app, monkeypatch):
        monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-value')
        resp = client.get('/v2?key=wrong')
        assert resp.status_code == 404


class TestFaqSeo:
    def test_faq_has_canonical_and_faqpage_schema(self, client, app):
        resp = client.get('/faq')
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert 'https://dailynest.io/faq' in body
        assert '"@type": "FAQPage"' in body
        assert '"@type": "Question"' in body


class TestAboutSeo:
    def test_about_has_canonical(self, client, app):
        resp = client.get('/about')
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert '<link rel="canonical" href="https://dailynest.io/about"' in body


class TestLandingOrphanLinks:
    def test_footer_links_to_orphan_pages(self, client, app):
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        assert '/for-busy-parents' in body
        assert '/sample-digest' in body

    def test_nav_logo_has_alt_text(self, client, app):
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        assert 'logo-horizontal.svg' in body
        assert 'alt="DailyNest"' in body

    def test_homepage_click_is_not_a_checkout(self, client, app):
        """2026-10-09: InitiateCheckout fires once on the plan screen
        (funnel_events.py), never on a homepage button click."""
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        assert "fbq('track', 'InitiateCheckout')" not in body
