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
    # Hero history: "The kid inbox, handled. You do nothing." ->
    # "Never miss another school deadline." (2026-07-29, because "kid
    # inbox" is a coined phrase, not a category a visitor arriving from an
    # Instagram ad already has a name for) -> "The mental load, lifted."
    # (founder, 2026-08-01) -> "Every school email, one daily summary."
    # (2026-08-01) -> "All the kid chaos. One daily summary." (2026-08-27).
    'All the kid chaos. One daily summary.',
    ('DailyNest turns school, camp, and activity emails into one daily briefing '
     'with the dates, deadlines, and to-dos you need.'),
    'Start my 14-day free trial',
    'Secure, read-only, and verified by Google.',
    'The chaos, handled.',
    'Never forward another email. 2 weeks free, cancel in two clicks.',
    'Pay nothing for 2 weeks.',
    'Delivered by email. No new app.',
    'Do nothing. <em>Miss nothing.</em>',
    'School, camp, and activity updates, organized by day.',
    # 'However it arrives' removed 2026-07-29 (section cut by the founder).
    # 'Text on the go' removed: the second texting mockup was cut to one.
    'Add your partner to the briefing so you both get the same updates.',
    # 2026-09-15: the letter is no longer written by one vendor (Grok writes,
    # Claude/ChatGPT check), so the page names the API terms, not Anthropic.
    'on API terms that keep it out of their training by default',
    'Read-only by design',
    # 'Delete your account anytime' + the Google sign-in line moved to the FAQ
    # on 2026-07-29 (founder: six trust bullets is three too many).
    # Reworded 2026-07-29: this sentence used to live in the "Wait, you read
    # my email?" FAQ, which the founder removed as too defensive. The claim
    # itself survives verbatim in the Security section, so pin THAT copy —
    # the assurance must still be on the page, just not in her voice.
    "Your email is never used to train AI models",
    'Lauren, mom of 2',
    'No separate account needed.',
    'even if only one of you ever signs up',
    'Reminder: early pick up tomorrow for Ethan',
    # 'Got it. Added:' removed 2026-07-29: it lived in the second texting
    # mockup, which the founder cut. test_no_false_capability_claims keeps a
    # conditional guard so it must be the REAL reply if it ever returns.
    'Capture from anywhere',
    'They&rsquo;ll be included in your next briefing.',
]

# R2 reorders the middle: hero band -> How it works -> Capture -> SECURITY ->
# TEXTING -> SHARE THE LOAD -> Pricing -> FAQ.
# Reordered 2026-07-29 (founder). The "However it arrives" capture section was
# cut entirely, and texting moved BELOW pricing: "it's dessert, not the meal."
R2_SECTION_ORDER = [
    'Lauren, mom of 2',      # testimonial band
    'How it works',          # section eyebrow: stable across copy edits
    # Texting sits directly after How It Works as of 2026-08-01
    # (founder's explicit section order). How It Works ends on "we read
    # and sort"; texting answers "but some of it never reaches my inbox".
    'What makes the cut',      # briefing contents
    'Capture from anywhere',   # Texting demo
    'CASA VERIFIED',         # Security block
    'Share the load',        # section eyebrow: stable across copy edits
    'One membership.',       # Pricing
    # FAQ section removed from the homepage 2026-07-29 (founder: "Remove the
    # question section"). The full FAQ lives at /faq, linked from the footer.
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
        assert '<h1><span>All the kid chaos.</span><em>One daily summary.</em></h1>' in body
        # The accent phrase is a COLOUR change, not italics (removed
        # site-wide 2026-08-01), so the two-tone headline survives.
        assert '<span>All the kid chaos.</span><em>One daily summary.</em>' in body
        # No previous hero may linger anywhere on the page.
        assert 'The kid inbox, handled' not in body
        assert 'Never miss another school deadline' not in body
        assert 'The mental load, lifted' not in body
        assert 'Every school email, one daily summary' not in body
        assert "Google's own audit" not in body

    def test_homepage_section_order(self, client, app):
        body = client.get('/').get_data(as_text=True)
        positions = [body.find(s) for s in R2_SECTION_ORDER]
        for s, p in zip(R2_SECTION_ORDER, positions):
            assert p != -1, f"missing on `/`: {s!r}"
        assert positions == sorted(positions), (
            f"homepage sections out of order: {list(zip(R2_SECTION_ORDER, positions))}"
        )

    def test_homepage_texting_sits_above_pricing(self, client, app):
        """SUPERSEDES the 2026-07-29 "texting is dessert" placement.
        Founder 2026-07-31: prioritize it. Capture-from-anywhere is the
        differentiator, and it was landing after the price, i.e. after the
        buy decision had already been made."""
        body = client.get('/').get_data(as_text=True)
        assert 0 <= body.find('Capture from anywhere') < body.find('One membership.')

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

    def test_homepage_is_vendor_neutral_about_the_ai(self, client, app):
        body = client.get('/').get_data(as_text=True)
        # Grok writes the letter and Claude / ChatGPT check it; naming one
        # vendor here would be false, so the page pins the API terms instead.
        assert 'Claude, built by Anthropic' not in body
        assert 'on API terms that keep it out of their training by default' in body

    def test_homepage_texting_demo(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert 'Reminder: early pick up tomorrow for Ethan' in body
        # Both mockups stay present: DailyNest texts her, and she texts it.
        # The inbound reply remains bound to the real product response in
        # test_no_false_capability_claims.py.
        assert 'Snap the flyer' not in body
        assert 'Capture from anywhere' in body
        assert 'They&rsquo;ll be included in your next briefing.' in body
        assert '8:00 PM, the night before' in body   # we text her
        assert 'Any time, from anywhere' in body     # she texts us
        assert "Got it. Added: Return Ethan's library books Fri Aug 7." in body

    def test_homepage_pricing_wedge(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert 'even if only one of you ever signs up' in body

    def test_homepage_canonical_stays_on_homepage(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert 'href="https://dailynest.io"' in body
        assert 'https://dailynest.io/preview' not in body

    def test_homepage_footer_social_icons(self, client, app):
        """Quiet icon-only links in the footer — Instagram first, then X.
        Handles live in the URLs, not as visible @text."""
        body = client.get('/').get_data(as_text=True)
        ig = body.find('instagram.com/dailynest_ai')
        tw = body.find('x.com/DailyNestDigest')
        assert ig != -1
        assert tw != -1
        assert ig < tw
        assert 'DailyNest on Instagram' in body
        assert 'DailyNest on X' in body
        assert 'class="lp-social"' in body
        assert '@dailynest_ai' not in body
        assert '@DailyNestDigest' not in body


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
        p_share = body.find('Share the load')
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
        assert 'All the kid chaos. One daily summary.' in body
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
        # The title is the SEARCH RESULT, and it is the only element that
        # had no keywords: the subhead and meta description already carry
        # "school, camp, sports and activity". og:title stays the pure hook
        # (social is emotional, not search) — different channel, different
        # job (2026-08-01).
        assert '<title>All the kid chaos. One daily summary. ' \
               'DailyNest.</title>' in body
        assert 'All the kid chaos. One daily summary.' in body   # and the H1 itself

    def test_homepage_og_tags_match_r2(self, client, app):
        body = client.get('/').get_data(as_text=True)
        # Share cards must carry the same promise as the page. A link pasted
        # into a group chat is often the first thing a parent sees.
        assert 'All the kid chaos. One daily summary.' in body
        assert 'content="DailyNest, all the kid chaos, one daily summary"' in body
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
        assert 'on API terms that keep it out of their training by default' in body
        assert '<h3>Text it to us' not in body
        # 2026-07-29: capture section cut. 2026-07-31: texting PROMOTED
        # back above pricing (founder) so the differentiator lands before
        # the buy decision, not after it.
        order = ['How it works', 'The night before, we text you.',
                 'CASA VERIFIED', 'Share the load', 'One membership.']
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
