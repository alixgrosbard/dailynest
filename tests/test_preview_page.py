"""Tests for the unlinked /preview homepage (R2/R3 copy proposal).

/preview renders landing.html with the same context as the default `/`
homepage plus preview_r2=True, flipping the landing_v3 branches to the
proposed copy. The route is live but unlinked, noindex, and must not leak
any of its new strings onto the real homepage.
"""

# Strings that exist ONLY on the preview page and must never appear on `/`.
PREVIEW_ONLY_STRINGS = [
    'You do nothing',
    'The school inbox, handled',
    'No new app. No forwarding. Nothing to type in. Ever.',
    'You never forward a thing',
    'One step for you',
    'the half day nobody told you about',
    'never has to sign up, install anything, or remember a login',
    'Claude, built by Anthropic',
    'Read-only by design',
    'Delete your account anytime. Your data goes with it.',
    "Claude, Anthropic's AI, and your email is never used to train it",
    'Lauren, mom of 2',
    'even if only one of you ever signs up',
]


class TestPreviewPage:
    def test_preview_returns_200(self, client, app):
        resp = client.get('/preview')
        assert resp.status_code == 200

    def test_preview_hero_headline(self, client, app):
        body = client.get('/preview').get_data(as_text=True)
        assert 'You do nothing' in body
        assert 'The school inbox, handled' in body

    def test_preview_names_the_ai_vendor(self, client, app):
        body = client.get('/preview').get_data(as_text=True)
        assert 'Claude, built by Anthropic' in body

    def test_preview_customer_pullquote(self, client, app):
        body = client.get('/preview').get_data(as_text=True)
        assert 'Lauren, mom of 2' in body

    def test_preview_pricing_wedge(self, client, app):
        body = client.get('/preview').get_data(as_text=True)
        assert 'even if only one of you ever signs up' in body

    def test_preview_is_noindex(self, client, app):
        body = client.get('/preview').get_data(as_text=True)
        assert 'noindex, nofollow' in body

    def test_preview_canonical_stays_on_homepage(self, client, app):
        body = client.get('/preview').get_data(as_text=True)
        # canonical points at the real homepage, not /preview
        assert 'href="https://dailynest.io"' in body
        assert 'https://dailynest.io/preview' not in body


class TestNoLeakToHomepage:
    def test_homepage_returns_200(self, client, app):
        assert client.get('/').status_code == 200

    def test_homepage_has_none_of_the_new_strings(self, client, app):
        body = client.get('/').get_data(as_text=True)
        for s in PREVIEW_ONLY_STRINGS:
            assert s not in body, f"preview-only string leaked to `/`: {s!r}"

    def test_homepage_not_noindex(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert 'noindex' not in body
