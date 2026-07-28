"""Tests for the R2 homepage promotion + the /preview staging view.

The R2 copy/layout (formerly the unlinked /preview proposal) was promoted to
the live `/` homepage, default-ON, gated by the HOMEPAGE_R2 kill switch
(set HOMEPAGE_R2=0 in Render to restore the prior homepage). /preview stays
live as the founder's iteration surface: it forces the R2 copy on
unconditionally (even when the kill switch is flipped) and is noindex so it
never competes with the real homepage in search.
"""

# Anchors that identify the R2 copy/layout.
R2_STRINGS = [
    'You do nothing',
    'The kid inbox, handled',
    'No new app. No forwarding. Nothing to type in. Ever.',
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
    'Got it. Added:',
    'It texts you first.',
    'You text it anything.',
    'Text with DailyNest',
]

# R2 reorders the middle: hero band -> How it works -> Capture -> SECURITY ->
# TEXTING -> SHARE THE LOAD -> Pricing -> FAQ.
R2_SECTION_ORDER = [
    'Lauren, mom of 2',      # testimonial band
    'One step for you',      # How it works
    'However it arrives',    # Capture cards
    'CASA VERIFIED',         # Security block (now above pricing)
    'It texts you first.',   # Texting demo
    'Two parents,',          # Share the load
    'One membership.',       # Pricing
    'A few <em>questions.',  # FAQ
]


class TestHomepageR2:
    """The homepage `/` now serves the R2 experience by default (kill switch
    unset)."""

    def test_homepage_returns_200(self, client, app):
        assert client.get('/').status_code == 200

    def test_homepage_shows_r2_copy(self, client, app):
        body = client.get('/').get_data(as_text=True)
        for s in R2_STRINGS:
            assert s in body, f"R2 string missing from `/`: {s!r}"

    def test_homepage_hero_headline(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert 'You do nothing' in body
        assert 'The kid inbox, handled' in body

    def test_homepage_section_order(self, client, app):
        body = client.get('/').get_data(as_text=True)
        positions = [body.find(s) for s in R2_SECTION_ORDER]
        for s, p in zip(R2_SECTION_ORDER, positions):
            assert p != -1, f"missing on `/`: {s!r}"
        assert positions == sorted(positions), (
            f"homepage sections out of order: {list(zip(R2_SECTION_ORDER, positions))}"
        )

    def test_homepage_texting_sits_above_pricing(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert body.find('It texts you first.') < body.find('One membership.')

    def test_homepage_is_not_noindex(self, client, app):
        # The live homepage must stay indexable; noindex is /preview-only.
        body = client.get('/').get_data(as_text=True)
        assert 'noindex' not in body

    def test_homepage_drops_beta_framing(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert 'In Beta' not in body
        assert 'rolling out this fall' not in body

    def test_homepage_drops_timeline_section(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert 'timeline of their year' not in body

    def test_homepage_names_the_ai_vendor(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert 'Claude, built by Anthropic' in body

    def test_homepage_texting_demo(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert 'Reminder: early pick up tomorrow for Ethan' in body
        # Flyer mock replaced with a typed reminder. The reply must keep
        # matching sms_inbound.REPLY_ADDED; see
        # test_no_false_capability_claims.py for the binding assertion.
        assert 'Got it. Added:' in body
        assert 'Text on the go' in body
        assert 'Snap the flyer' not in body
        assert 'It texts you first.' in body
        assert 'You text it anything.' in body
        assert 'No app to download' in body

    def test_homepage_pricing_wedge(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert 'even if only one of you ever signs up' in body

    def test_homepage_canonical_stays_on_homepage(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert 'href="https://dailynest.io"' in body
        assert 'https://dailynest.io/preview' not in body


class TestHomepageKillSwitch:
    """HOMEPAGE_R2=0 restores the prior (pre-R2) homepage on the next request."""

    def test_kill_switch_restores_old_hero(self, client, app, monkeypatch):
        monkeypatch.setenv('HOMEPAGE_R2', '0')
        body = client.get('/').get_data(as_text=True)
        assert 'Everything for your kids.' in body
        assert 'You do nothing' not in body

    def test_kill_switch_restores_timeline(self, client, app, monkeypatch):
        monkeypatch.setenv('HOMEPAGE_R2', '0')
        body = client.get('/').get_data(as_text=True)
        assert 'timeline of their year' in body

    def test_kill_switch_restores_texting_card(self, client, app, monkeypatch):
        monkeypatch.setenv('HOMEPAGE_R2', '0')
        body = client.get('/').get_data(as_text=True)
        assert 'Text it to us' in body

    def test_kill_switch_restores_old_section_order(self, client, app, monkeypatch):
        # Pre-R2 order: share-the-load above pricing, security below pricing.
        monkeypatch.setenv('HOMEPAGE_R2', '0')
        body = client.get('/').get_data(as_text=True)
        p_share = body.find('Two parents,')
        p_price = body.find('One membership.')
        p_sec = body.find('CASA VERIFIED')
        assert -1 < p_share < p_price < p_sec

    def test_kill_switch_page_not_noindex(self, client, app, monkeypatch):
        monkeypatch.setenv('HOMEPAGE_R2', '0')
        body = client.get('/').get_data(as_text=True)
        assert 'noindex' not in body


class TestPreviewPage:
    """/preview forces the R2 copy on (even if the kill switch is flipped) and
    is always noindex."""

    def test_preview_returns_200(self, client, app):
        assert client.get('/preview').status_code == 200

    def test_preview_is_noindex(self, client, app):
        body = client.get('/preview').get_data(as_text=True)
        assert 'noindex, nofollow' in body

    def test_preview_shows_r2_copy(self, client, app):
        body = client.get('/preview').get_data(as_text=True)
        for s in R2_STRINGS:
            assert s in body, f"R2 string missing from /preview: {s!r}"

    def test_preview_forces_r2_even_with_kill_switch_off(self, client, app, monkeypatch):
        # /preview is the founder's iteration surface: it must keep showing R2
        # even when HOMEPAGE_R2 is flipped off for the fleet.
        monkeypatch.setenv('HOMEPAGE_R2', '0')
        body = client.get('/preview').get_data(as_text=True)
        assert 'You do nothing' in body
        assert 'noindex, nofollow' in body

    def test_preview_section_order(self, client, app):
        body = client.get('/preview').get_data(as_text=True)
        positions = [body.find(s) for s in R2_SECTION_ORDER]
        for s, p in zip(R2_SECTION_ORDER, positions):
            assert p != -1, f"missing on /preview: {s!r}"
        assert positions == sorted(positions), (
            f"preview sections out of order: {list(zip(R2_SECTION_ORDER, positions))}"
        )

    def test_preview_canonical_stays_on_homepage(self, client, app):
        body = client.get('/preview').get_data(as_text=True)
        assert 'href="https://dailynest.io"' in body
        assert 'https://dailynest.io/preview' not in body


class TestSharePreviewMetadata:
    """The link-preview card (iMessage/Slack/social) is driven by <title>,
    og:*, and twitter:* tags plus a static og-image PNG, none of which the
    body-copy tests above touch. Regression for a real bug: the homepage
    promotion shipped new visible copy but the share-preview tags still said
    "Every kid email. One daily briefing." until this was caught."""

    def test_homepage_title_matches_r2_hero(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert '<title>The kid inbox, handled. You do nothing. DailyNest.</title>' in body

    def test_homepage_og_tags_match_r2(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert 'The kid inbox, handled. You do nothing.' in body
        assert 'og-image-r2.png' in body
        assert 'og-image-v2.png' not in body

    def test_homepage_og_image_alt_has_no_em_dash(self, client, app):
        body = client.get('/').get_data(as_text=True)
        i = body.find('og:image:alt')
        assert i != -1
        assert '—' not in body[i:i + 200]

    def test_kill_switch_restores_old_share_preview(self, client, app, monkeypatch):
        monkeypatch.setenv('HOMEPAGE_R2', '0')
        body = client.get('/').get_data(as_text=True)
        assert '<title>DailyNest. Every kid email. One daily briefing.</title>' in body
        assert 'og-image-v2.png' in body
        assert 'og-image-r2.png' not in body

    def test_preview_page_shares_the_new_card(self, client, app):
        # /preview should preview its own share card too.
        body = client.get('/preview').get_data(as_text=True)
        assert 'og-image-r2.png' in body

    def test_other_variants_keep_old_share_card(self, client, app):
        # /remember and /launch don't set preview_r2; their share cards must
        # be untouched by the homepage promotion.
        for path in ('/remember', '/launch'):
            body = client.get(path).get_data(as_text=True)
            assert 'og-image-v2.png' in body
            assert 'og-image-r2.png' not in body


class TestRememberR2Layout:
    """/remember keeps its own headline + share-card identity but inherits the
    R2 shared sections (same promotion pattern as /back-to-school). Independent
    of the HOMEPAGE_R2 kill switch."""

    def test_headline_kept(self, client, app):
        body = client.get('/remember').get_data(as_text=True)
        assert "the family's memory" in body
        assert 'kid inbox' not in body
        assert "<title>You don't have to be the family's memory. DailyNest.</title>" in body

    def test_shared_sections_use_r2_layout(self, client, app):
        body = client.get('/remember').get_data(as_text=True)
        assert 'Reminder: early pick up tomorrow for Ethan' in body
        assert 'Claude, built by Anthropic' in body
        assert '<h3>Text it to us' not in body
        order = ['One step for you', 'However it arrives', 'CASA VERIFIED',
                 'It texts you first.', 'Two parents,', 'One membership.']
        positions = [body.find(s) for s in order]
        assert -1 not in positions and positions == sorted(positions)

    def test_share_card_identity_kept(self, client, app):
        # og/twitter blocks guard preview_r2 with `not headline_variant`, so
        # /remember keeps the generic og title/description + v2 image.
        body = client.get('/remember').get_data(as_text=True)
        assert 'og-image-v2.png' in body
        assert 'og-image-r2.png' not in body
        assert 'The kid inbox, handled. You do nothing.' not in body

    def test_ignores_homepage_kill_switch(self, client, app, monkeypatch):
        monkeypatch.setenv('HOMEPAGE_R2', '0')
        body = client.get('/remember').get_data(as_text=True)
        assert 'Reminder: early pick up tomorrow for Ethan' in body
