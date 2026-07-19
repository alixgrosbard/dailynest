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
    'You do nothing.',
    'One step for you',
    'the half day nobody told you about',
    'never has to sign up, install anything, or remember a login',
    'Claude, built by Anthropic',
    'Read-only by design',
    'Delete your account anytime. Your data goes with it.',
    "Claude, Anthropic's AI, and your email is never used to train it",
    'Lauren, mom of 2',
    'even if only one of you ever signs up',
    'Reminder: early pick up tomorrow for Ethan',
    'Got it. Will add these dates to your Digest.',
    'It texts you first.',
    'You text it anything.',
    'Text with DailyNest',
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

    def test_preview_lauren_quote_has_no_coral_rule(self, client, app):
        # Lauren's quote moved to the hero testimonial band and dropped the
        # coral left-rule .lp-pullquote treatment. The preview page should carry
        # strictly fewer .lp-pullquote blocks than the two-quote homepage band.
        preview = client.get('/preview').get_data(as_text=True)
        home = client.get('/').get_data(as_text=True)
        assert preview.count('lp-pullquote') < home.count('lp-pullquote')
        assert 'lp-testi-single' in preview

    def test_preview_texting_demo(self, client, app):
        body = client.get('/preview').get_data(as_text=True)
        assert 'Reminder: early pick up tomorrow for Ethan' in body
        assert 'Got it. Will add these dates to your Digest.' in body
        assert 'It texts you first.' in body
        assert 'You text it anything.' in body
        assert 'No app to download' in body

    def test_preview_texting_section_sits_above_pricing(self, client, app):
        # Founder call: the texting demo moved above the pricing card.
        body = client.get('/preview').get_data(as_text=True)
        assert body.find('It texts you first.') < body.find('One membership.')

    def test_preview_section_order(self, client, app):
        # Competitor-research reorder: hero band -> How it works -> Capture ->
        # SECURITY -> TEXTING -> SHARE THE LOAD -> Pricing -> FAQ.
        body = client.get('/preview').get_data(as_text=True)
        order = [
            'Lauren, mom of 2',   # testimonial band
            'One step for you',   # How it works
            'However it arrives', # Capture cards
            'CASA VERIFIED',      # Security block
            'It texts you first.',# Texting demo
            'Two parents,',       # Share the load
            'One membership.',    # Pricing
            'A few <em>questions.', # FAQ
        ]
        positions = [body.find(s) for s in order]
        for s, p in zip(order, positions):
            assert p != -1, f"missing on /preview: {s!r}"
        assert positions == sorted(positions), (
            f"preview sections out of order: {list(zip(order, positions))}"
        )

    def test_preview_drops_beta_framing(self, client, app):
        # Texting is live now: no beta pill in the texting section and no beta
        # footnote. The "Text it to us" capture card also drops its pill on preview.
        body = client.get('/preview').get_data(as_text=True)
        assert 'In Beta' not in body
        assert 'rolling out this fall' not in body

    def test_preview_drops_timeline_section(self, client, app):
        body = client.get('/preview').get_data(as_text=True)
        assert 'timeline of their year' not in body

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

    def test_homepage_keeps_timeline_section(self, client, app):
        # The timeline section is only replaced on /preview; the live homepage
        # must still render it.
        body = client.get('/').get_data(as_text=True)
        assert 'timeline of their year' in body

    def test_homepage_section_order_unchanged(self, client, app):
        # The preview reorder must not touch the live homepage: share-the-load
        # stays above pricing, and security stays below pricing.
        body = client.get('/').get_data(as_text=True)
        p_share = body.find('Two parents,')
        p_price = body.find('One membership.')
        p_sec = body.find('CASA VERIFIED')
        assert -1 < p_share < p_price < p_sec
