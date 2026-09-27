"""Tests for the landing-page tier toggle (Phase 6.1)."""

import os

import pytest


class TestLandingTierToggle:
    def test_tier_toggle_hidden_on_live_homepage(self, client, app):
        """2026-07-29 (founder): "get rid of 2nd plan for 2 inboxes. Include
        it in the 20/month plan. So we have just one toggle." The live R2
        homepage shows cadence only. The markup survives for the rollback
        page, asserted below."""
        body = client.get('/').get_data(as_text=True)
        assert 'Scan one inbox' not in body
        assert "Scan both parents' inboxes" not in body

    def test_tier_toggle_is_gone_from_every_variant(self, client, app, monkeypatch):
        """The household tier is retired in billing, so no page may offer a
        choice we cannot charge for — including the rollback page, which would
        otherwise display $25 for a plan that bills $20. Asserts the dead
        getElementById strings are gone too: leaving them let this test pass
        while the buttons themselves were already deleted."""
        monkeypatch.setenv('HOMEPAGE_R2', '0')
        body = client.get('/').get_data(as_text=True)
        assert 'lp-tier-individual' not in body
        assert 'lp-tier-household' not in body
        assert '$25' not in body
        assert '$28' not in body

    def test_household_features_present_but_hidden_initially(self, client, app, monkeypatch):
        # Old-page bullet markup — pinned to the kill-switch path now that
        # landing v3 (different bullet set) is the default. HOMEPAGE_R2 must
        # also be off: since 2026-07-29 the tier toggle is hidden whenever the
        # R2 homepage renders, so this test has to ask for the genuine old page.
        monkeypatch.setenv('LANDING_V3_ENABLED', '0')
        monkeypatch.setenv('HOMEPAGE_R2', '0')
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        # 3 household-only features exist in the markup as hidden <li>s
        assert body.count('lp-feature-household') >= 3
        assert 'Both parents get their own DailyNest account' in body
        assert 'Shared events, action items, and calendar adds' in body
        assert 'One household digest' in body
        # Hidden by default — JS reveals when household tier selected
        assert 'display:none' in body or 'display: none' in body

    def test_existing_cadence_toggle_still_present(self, client, app):
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        assert 'lp-toggle-annual' in body
        assert 'lp-toggle-monthly' in body

    def test_default_price_is_still_20(self, client, app, monkeypatch):
        """Default selection is one-inbox annual — list price reads $20.

        Force the promo off so this pins the regular price. During the
        back-to-school window the same span reads $9.99, and the old
        struck-through $20 is gone on purpose (it was not a plan anyone
        could buy). Promo copy is pinned in test_back_to_school_promo.
        """
        monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '0')
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        assert 'id="lp-price-amount">$20<' in body


class TestLandingV3Flag:
    """The reworked homepage SHIPPED default-ON (founder go, 2026-07-14).
    LANDING_V3_ENABLED is now a kill switch: 0/false/no/off restores the old
    page fleet-wide; unset means the new page. ?landing_v3=1 always forces
    the new page."""

    def test_default_serves_new_page(self, client, app, monkeypatch):
        # This suite validates the LANDING_V3 gate (v3 vs old page). R2 is a
        # newer layer that ships default-ON over v3 and rewrites the hero /
        # reorders sections / drops the timeline; pin it OFF so these assertions
        # keep testing the v3 layer in isolation.
        monkeypatch.setenv('HOMEPAGE_R2', '0')
        monkeypatch.delenv('LANDING_V3_ENABLED', raising=False)
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert 'Everything for your kids.' in body
        # Capture section cut 2026-07-29; /remember shares the R2 template.
        assert "Who's got it?" not in body

    def test_kill_switch_restores_old_page(self, client, app, monkeypatch):
        monkeypatch.setenv('LANDING_V3_ENABLED', '0')
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        assert resp.status_code == 200
        # Old headline present, new headline absent
        assert 'Every kid email.' in body
        assert 'Everything for your kids.' not in body
        # Old share-the-load section untouched
        assert "Who's got it?" in body
        # New v3-only surfaces absent
        assert 'it lands in the plan' not in body
        assert 'Wait, you read my email?' not in body

    def test_preview_param_renders_new_page(self, client, app, monkeypatch):
        monkeypatch.setenv('HOMEPAGE_R2', '0')  # test the v3 layer, not R2 (see above)
        monkeypatch.delenv('LANDING_V3_ENABLED', raising=False)
        resp = client.get('/?landing_v3=1')
        body = resp.get_data(as_text=True)
        assert resp.status_code == 200
        # New headline present, old headline absent
        assert 'Everything for your kids.' in body
        # Scoped to the H1: the page <title> legitimately contains this
        # phrase, and once italics were removed (2026-08-01) a bare
        # substring check started matching the title instead of the
        # headline it was written to guard.
        assert '<h1>Every kid email. One daily briefing.</h1>' not in body
        # Capture section present
        # Capture section cut 2026-07-29; /remember shares the R2 template.
        assert 'The inbox, read for you' in body
        assert 'Upload the packet' in body
        assert 'Text it to us' in body
        # Texting card pill is now "In Beta", not "Coming soon"
        assert 'In Beta' in body
        assert 'Coming soon' not in body
        # The "Wait, you read my email?" FAQ was REMOVED 2026-07-29
        # (founder: "its too defensive"). Inverted rather than deleted, so the
        # question cannot quietly return: voicing the objection for her, at
        # the top of the FAQ, raised the alarm it meant to settle.
        assert 'Wait, you read my email?' not in body
        # Share-the-load rewrite removed the "Who's got it?" claim
        assert "Who's got it?" not in body
        # New pricing bullets. The bullet used to open "Nothing slips:", a
        # completeness claim removed fleet-wide 2026-07-29 (founder-approved,
        # customer-journey audit item 7) against measured recall as low as 56%.
        # Inverted rather than retargeted: this now fails if the claim returns.
        assert 'permission slips, camp deadlines, picture day' in body.lower()
        assert 'Nothing slips' not in body
        assert 'One missed camp deposit' in body
        # Texting card: it captures what you send and nudges you the night
        # before. It does NOT answer questions -- sms_inbound.REPLY_QUESTION
        # is "I can't answer questions quite yet". These asserts used to pin
        # the Q&A claim in place; they now guard against it coming back.
        # "Snap the flyer" (a competitor lift) must be gone everywhere.
        assert 'texts you first' in body
        assert 'lands on the right kid' in body
        assert 'soccer practice this weekend' not in body
        assert 'answers from your family' not in body
        assert 'answers what you ask' not in body
        assert 'Snap the flyer' not in body
        # De-Sense pass: none of the echoed competitor phrasings survive in v3.
        assert 'Nothing to type' not in body
        assert 'lands in the plan' not in body
        # Capture section cut 2026-07-29; /remember shares the R2 template.
        # New hero lede + pricing heading copy. Option A (founder 2026-07-16):
        # the lede's closing triplet became the bold hero kicker.
        assert 'No new app. No new device. No extra work.' in body
        assert "You don't type a thing" not in body
        assert 'One membership.' in body
        assert 'One plan.' not in body
        # Round-2 section reorder: capture ("However it arrives") lands BEFORE
        # the share-the-load beat ("Two parents, one briefing"), and the demoted
        # timeline eyebrow ("Remember the moments") lands AFTER pricing.
        assert body.index('However it arrives') < body.index('Share the load')
        assert body.index('Share the load') < body.index('One membership.')
        assert body.index('One membership.') < body.rindex('Remember the moments')

    def test_remember_route_kill_switch_redirects_home(self, client, app, monkeypatch):
        monkeypatch.setenv('LANDING_V3_ENABLED', '0')
        resp = client.get('/remember')
        assert resp.status_code == 302
        assert resp.headers['Location'].rstrip('/') in ('', 'http://localhost', '/')

    def test_remember_route_preview_serves_e_headline(self, client, app, monkeypatch):
        monkeypatch.delenv('LANDING_V3_ENABLED', raising=False)
        resp = client.get('/remember?landing_v3=1')
        body = resp.get_data(as_text=True)
        assert resp.status_code == 200
        # E headline present, D headline absent
        assert "the family's memory" in body
        assert 'Everything for your kids.' not in body
        # Rest of the v3 page identical: capture section. The privacy FAQ
        # was removed 2026-07-29 (see above); assert it stays gone here too,
        # since /remember shares the template.
        # Capture section cut 2026-07-29; /remember shares the R2 template.
        assert 'Wait, you read my email?' not in body
        # Its own canonical, ad-ready
        assert 'https://dailynest.io/remember' in body

    def test_main_route_serves_d_headline_not_e(self, client, app, monkeypatch):
        monkeypatch.setenv('HOMEPAGE_R2', '0')  # test the v3 layer, not R2 (see above)
        monkeypatch.delenv('LANDING_V3_ENABLED', raising=False)
        resp = client.get('/?landing_v3=1')
        body = resp.get_data(as_text=True)
        assert 'Everything for your kids.' in body
        assert "the family's memory" not in body

    def test_env_flag_on_renders_new_page(self, client, app, monkeypatch):
        monkeypatch.setenv('HOMEPAGE_R2', '0')  # test the v3 layer, not R2 (see above)
        monkeypatch.setenv('LANDING_V3_ENABLED', '1')
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        assert 'Everything for your kids.' in body
        assert "Who's got it?" not in body

    def test_funnel_button_copy_updated(self, client, app):
        """The onboarding plan step's button is NOT flag-gated (it ships
        in the base template). 'Continue to payment' is gone; the trial CTA
        is present. The day count is now cohort-driven (see
        TestOnboardingTrialCopy) so it must NOT be hardcoded in the source.

        The plan/payment step moved off onboard/schedule.html onto its own
        onboard/plan.html screen 2026-08-03; this button lives there now."""
        src = open('templates/onboard/plan.html').read()
        assert 'Continue to payment' not in src
        assert 'Start my free trial' in src
        # The old hardcoded "14-day" / "day 15" literals must be gone — the
        # number now comes from trial_days_for_cohort so it can't contradict
        # the Stripe grant for 30-day cohorts.
        assert '14-day free trial' not in src
        assert 'day 15' not in src
        assert '{{ trial_days }}' in src
        assert '{{ charge_day }}' in src


class TestApprovedHomepageIntegration:
    """The approved September homepage renders through the real `/` route."""

    @pytest.mark.parametrize('signup_v2', ('0', '1'))
    def test_default_home_uses_approved_hero_and_real_routes(
            self, client, monkeypatch, signup_v2):
        monkeypatch.delenv('LANDING_V3_ENABLED', raising=False)
        monkeypatch.delenv('HOMEPAGE_R2', raising=False)
        monkeypatch.setenv('SIGNUP_V2', signup_v2)
        monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '0')
        response = client.get('/')
        body = response.get_data(as_text=True)

        assert response.status_code == 200
        assert '<span>All the kid chaos.</span>' in body
        assert '<em>One daily summary.</em>' in body
        assert ('DailyNest turns school, camp, and activity emails into one '
                'daily briefing with the dates, deadlines, and to-dos you need.') in body
        assert 'Delivered by email. No new app.' in body
        assert 'Stop being the only one who remembers' not in body
        assert '<p class="lp-hero-offer">' not in body
        assert 'href="/onboard/kids" class="lp-cta-btn"' in body
        assert 'href="/sample-digest" class="lp-cta-secondary"' in body
        assert 'index.html#family' not in body
        assert 'current-home.html' not in body
        assert 'id="lp-price-amount">$20<' in body
        assert "if (cadence === 'monthly') return {amt: '$24'" in body

    def test_default_home_has_single_phone_direct_inbox_to_digest_demo(
            self, client, monkeypatch):
        monkeypatch.delenv('LANDING_V3_ENABLED', raising=False)
        monkeypatch.delenv('HOMEPAGE_R2', raising=False)
        body = client.get('/').get_data(as_text=True)

        assert body.count('class="lp-phone current-phone') == 1
        assert 'class="current-mobile-gmail"' in body
        assert 'class="dnd-screen current-digest-stage"' in body
        assert 'Practice email' not in body
        assert 'practice spotlight' not in body.lower()
        assert 'Pause animation' in body
        assert '>Replay</button>' in body
        css_response = client.get('/static/homepage-hero-demo.css')
        css = css_response.get_data(as_text=True)
        assert css_response.status_code == 200
        assert '@keyframes cmg-inbox-stage' in css
        assert '10s infinite' in css
        assert '@media (prefers-reduced-motion: reduce)' in css
        assert '.current-mobile-gmail { display: none;' in css
        assert '.current-animation-controls { display: none;' in css

    def test_default_home_has_approved_sections_and_copy(
            self, client, monkeypatch):
        monkeypatch.delenv('LANDING_V3_ENABLED', raising=False)
        monkeypatch.delenv('HOMEPAGE_R2', raising=False)
        body = client.get('/').get_data(as_text=True)

        assert 'What makes the cut' in body
        assert 'Events &amp; schedule changes' in body
        assert 'Forms, fees &amp; deadlines' in body
        assert 'What to bring &amp; know' in body
        assert 'Capture from anywhere' in body
        assert ('Text DailyNest the details from a group chat, a flyer, or '
                'another parent. They&rsquo;ll be included in your next briefing.') in body
        assert ('Add your partner to the briefing so you both get the same '
                'updates. No separate account needed.') in body
        assert ('Other parenting apps needed me to type everything in. This is '
                'the first tool where I literally do nothing, and it still knows '
                'everything.') in body
        assert 'lp-testi-single current-homepage-testimonial' in body
        assert 'lp-closer current-homepage-closer' in body
        css = client.get('/static/homepage-hero-demo.css').get_data(as_text=True)
        assert ('.lp-testi-single.current-homepage-testimonial p' in css
                and 'font-style: normal' in css and 'font-weight: 800' in css)
        assert ('.lp-closer.current-homepage-closer {' in css
                and 'background: var(--ink)' in css)


class TestTrialDaysForCohort:
    """billing.trial_days_for_cohort is the single source of truth shared by
    the Stripe grant (billing.create_checkout_session), the trial_ends_at
    column (auth), and the onboarding screen copy. All three must agree, so
    all three call this."""

    def test_default_cohort_is_30(self):
        """14 -> 30 for everyone, 2026-07-30 (founder). The dedicated drift
        guard lives in tests/test_trial_length_consistency.py."""
        from billing import trial_days_for_cohort
        assert trial_days_for_cohort(None) == 30
        assert trial_days_for_cohort('') == 30
        assert trial_days_for_cohort('organic') == 30

    def test_extended_cohorts_are_30(self):
        from billing import trial_days_for_cohort
        assert trial_days_for_cohort('demo_funnel') == 30
        assert trial_days_for_cohort('mothersday_2026') == 30


class TestOnboardingTrialCopy:
    """The payment-setup copy on the final onboarding screen must state the
    real trial length for the customer's cohort. A demo_funnel lead promised
    '30 days free' must not read a 14-day claim here (the bug this fixes).

    That screen is onboard/plan.html as of the 2026-08-03 two-screen split."""

    def _render(self, app, cohort):
        from flask import render_template
        from billing import trial_days_for_cohort
        with app.test_request_context('/'):
            td = trial_days_for_cohort(cohort)
            return render_template(
                'onboard/plan.html',
                user={'email': 'p@example.com', 'display_name': 'P'},
                trial_days=td, charge_day=td + 1,
            )

    def test_default_cohort_renders_30_and_day_31(self, app):
        """Trial went 14 -> 30 days for everyone on 2026-07-30 (founder), so
        the default cohort now renders the same numbers the extended cohorts
        always did. The point of the test is unchanged: the screen's numbers
        come from trial_days_for_cohort and must match the Stripe grant."""
        html = self._render(app, None)
        assert '30-day free trial' in html
        assert 'until day 31' in html
        assert '14-day' not in html

    def test_demo_funnel_renders_30_and_day_31(self, app):
        html = self._render(app, 'demo_funnel')
        assert '30-day free trial' in html
        assert 'until day 31' in html
        assert '$0 until day 31' in html
        assert '14-day' not in html

    def test_mothersday_renders_30_and_day_31(self, app):
        html = self._render(app, 'mothersday_2026')
        assert '30-day free trial' in html
        assert 'until day 31' in html


class TestRememberHeadlineVariant:
    """/remember serves the same v3 page with the E headline. Same dark gating
    as /: 302 to / when v3 is off, E-headline page when on. Own canonical +
    title so it's ad-landing ready."""

    D_HEADLINE = 'Everything for your kids. Finally in one place.'
    E_HEADLINE = "You don't have to be the family's memory."

    def test_remember_kill_switch_redirects_home(self, client, app, monkeypatch):
        monkeypatch.setenv('LANDING_V3_ENABLED', '0')
        resp = client.get('/remember')
        assert resp.status_code == 302
        assert resp.headers['Location'].endswith('/')

    def test_remember_default_serves_e_headline(self, client, app, monkeypatch):
        monkeypatch.delenv('LANDING_V3_ENABLED', raising=False)
        resp = client.get('/remember')
        assert resp.status_code == 200
        assert self.E_HEADLINE in resp.get_data(as_text=True)

    def test_remember_preview_serves_e_headline(self, client, app, monkeypatch):
        monkeypatch.delenv('LANDING_V3_ENABLED', raising=False)
        resp = client.get('/remember?landing_v3=1')
        body = resp.get_data(as_text=True)
        assert resp.status_code == 200
        # E headline present, D headline absent
        assert self.E_HEADLINE in body
        assert self.D_HEADLINE not in body
        # Same page otherwise: capture section present
        # Capture section cut 2026-07-29; /remember shares the R2 template.
        # Own canonical + title
        assert 'https://dailynest.io/remember' in body
        assert "You don't have to be the family's memory. DailyNest" in body

    def test_remember_env_flag_serves_e_headline(self, client, app, monkeypatch):
        monkeypatch.setenv('LANDING_V3_ENABLED', '1')
        resp = client.get('/remember')
        body = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert self.E_HEADLINE in body
        assert self.D_HEADLINE not in body

    def test_slash_preview_serves_d_headline_not_e(self, client, app, monkeypatch):
        """/ with the flag on stays headline D. The amendment must not bleed
        the E headline onto the homepage."""
        monkeypatch.setenv('HOMEPAGE_R2', '0')  # test the v3 layer, not R2
        monkeypatch.delenv('LANDING_V3_ENABLED', raising=False)
        resp = client.get('/?landing_v3=1')
        body = resp.get_data(as_text=True)
        assert self.D_HEADLINE in body
        assert self.E_HEADLINE not in body


class TestSecurityTrustBlock:
    """The founder-approved SECURITY TRUST BLOCK is v3-only, sitting between
    pricing and the demoted timeline. Every claim is verified-true. The badge
    is our own honest naming — the word 'certified' must never appear, and no
    Google/TAC logos are used. The one-line footer credential is shared with
    the old page (true regardless of layout), so it's allowed either way."""

    # Reworded 2026-07-30: the original heading read too close to Ollie AI's
    # security copy. The founder wanted it simpler than my first replacement.
    HEADING = "Secure, read-only, and verified by Google."
    CLAIMS = [
        'Your data is never shared or sold. Ever.',
        'Your email is never used to train AI models.',
        # Google sign-in + delete-anytime moved to the FAQ 2026-07-29
        # (founder: "Six bullets reads like protesting too much; three reads
        # like confidence"). Their absence here is asserted below.
        'We passed the independent security assessment Google requires for any app that reads Gmail (CASA), run by TAC Security, an outside lab we hired to check our work.',
    ]
    FOOTER_LINE = "Security: DailyNest passed Google's CASA security assessment for Gmail apps, reviewed independently by TAC Security."

    def test_moved_claims_are_gone_from_the_homepage(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert "We connect through Google's own sign-in" not in body
        assert 'Delete your account anytime' not in body

    def test_v3_renders_security_block(self, client, app, monkeypatch):
        monkeypatch.delenv('LANDING_V3_ENABLED', raising=False)
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert self.HEADING in body
        for claim in self.CLAIMS:
            assert claim in body, claim
        assert 'CASA VERIFIED' in body
        assert self.FOOTER_LINE in body

    def test_security_block_sits_between_pricing_and_timeline(self, client, app, monkeypatch):
        # v3-layout test: R2 reorders security above pricing and drops the
        # timeline, so pin R2 OFF to assert the v3 ordering.
        monkeypatch.setenv('HOMEPAGE_R2', '0')
        monkeypatch.delenv('LANDING_V3_ENABLED', raising=False)
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        # After pricing ("One membership."), before the demoted timeline eyebrow.
        assert body.index('One membership.') < body.index(self.HEADING)
        assert body.index(self.HEADING) < body.rindex('Remember the moments')

    def test_kill_switch_old_page_has_no_security_section(self, client, app, monkeypatch):
        # Pure old page = both newer layers off. R2 (default-ON) emits the
        # security block regardless of the v3 gate, so pin it OFF too.
        monkeypatch.setenv('HOMEPAGE_R2', '0')
        monkeypatch.setenv('LANDING_V3_ENABLED', '0')
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        assert resp.status_code == 200
        # The section itself and its badge are v3-only.
        assert self.HEADING not in body
        assert 'CASA VERIFIED' not in body
        for claim in self.CLAIMS:
            assert claim not in body, claim
        # Footer line is shared and true regardless of layout — allowed.
        assert self.FOOTER_LINE in body

    def test_certified_absent_from_v3_page(self, client, app, monkeypatch):
        monkeypatch.delenv('LANDING_V3_ENABLED', raising=False)
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        assert 'certified' not in body.lower()

    def test_certified_absent_from_old_page(self, client, app, monkeypatch):
        monkeypatch.setenv('LANDING_V3_ENABLED', '0')
        resp = client.get('/')
        body = resp.get_data(as_text=True)
        assert 'certified' not in body.lower()


class TestLandingCompanyLine:
    """Company marks under the hero. Looping scroll, not "trusted by
    Google." Founder confirmed the names 2026-08-24 (Sotheby's,
    StubHub, Barclays, UnitedHealthcare) and asked for logos after
    a type-only preview read too small. 2026-08-25: Barclays 10%
    bigger, and the still row became a repeating horizontal banner."""

    NAMES = (
        'Uber',
        'Google',
        "Sotheby's",
        'StubHub',
        'Ralph Lauren',
        'Barclays',
        'UnitedHealthcare',
    )
    LOGO_FILES = (
        'uber.svg',
        'google.svg',
        'sothebys.svg',
        'stubhub.svg',
        'ralph-lauren.svg',
        'barclays.svg',
        'unitedhealthcare.svg',
    )

    def test_logo_files_are_real_svgs(self):
        from xml.etree import ElementTree as ET
        for name in self.LOGO_FILES:
            path = os.path.join('static', 'brand', 'companies', name)
            assert os.path.isfile(path), path
            with open(path, encoding='utf-8') as fh:
                body = fh.read()
            assert '<svg' in body.lower(), name
            ET.fromstring(body)

    def test_homepage_renders_the_working_parents_logos(self, client, app):
        body = client.get('/').get_data(as_text=True)
        assert 'Working parents at' in body
        assert 'lp-companies-logos' in body
        assert 'lp-companies-marquee' in body
        assert 'lp-companies-track' in body
        assert 'animation: lp-co-scroll' in body
        assert '@keyframes lp-co-scroll' in body
        assert 'translate3d(-50%' in body
        assert 'aria-hidden="true"' in body
        for name in self.NAMES:
            # Apostrophes in alt text are HTML-escaped (Sotheby&#39;s).
            assert name in body or name.replace("'", '&#39;') in body, name
        for filename in self.LOGO_FILES:
            src = '/static/brand/companies/' + filename
            # 4 copies in each of the two loop halves, so a wide screen
            # never shows a hole after the last mark.
            assert body.count(src) == 8, filename
        assert 'lp-co-repeat' in body
        assert 'flex: 0 0 auto' in body
        assert 'gap: 96px' in body
        assert 'max-width: 56rem' in body
        assert 'transparent 0%' in body
        assert '#000 22%' in body
        assert 'trusted by' not in body.lower()
        assert 'height: 28px' in body
        assert 'lp-co-sothebys' in body
        assert 'lp-co-barclays' in body
        # Ralph Lauren 10% smaller than the quiet-row first pass (18px).
        assert 'height: 16.2px' in body
        # Mobile: all marks 20% smaller than that pass.
        assert 'height: 19.2px' in body
        # Sotheby's 10% smaller than the quiet-row bump (32px / 22.4px).
        assert 'height: 28.8px' in body
        assert 'height: 20.16px' in body
        # Founder 2026-08-25: Barclays 10% bigger (28px / 19.2px).
        assert 'height: 30.8px' in body
        assert 'height: 21.12px' in body

    def test_mothers_day_v2_renders_the_same_logos(self, client, app):
        body = client.get('/mothers-day-v2').get_data(as_text=True)
        assert 'Working parents at' in body
        assert 'lp-companies-marquee' in body
        for filename in self.LOGO_FILES:
            src = '/static/brand/companies/' + filename
            assert body.count(src) == 8, filename
        assert 'trusted by' not in body.lower()

    def test_class_chat_renders_the_same_logos(self, client, app):
        body = client.get('/class-chat').get_data(as_text=True)
        assert 'Working parents at' in body
        assert 'lp-companies-marquee' in body
        for filename in self.LOGO_FILES:
            src = '/static/brand/companies/' + filename
            assert body.count(src) == 8, filename
        assert 'trusted by' not in body.lower()

    def test_line_sits_after_the_hero_not_inside_it(self):
        """A company bar nested in .lp-hero would land in the phone column
        on desktop (same class of bug as the 2026-07-29 unclosed hero)."""
        with open('templates/landing.html', encoding='utf-8') as fh:
            html = fh.read()
        hero = html.index('<section class="lp-hero')
        close = html.index('</section>', hero)
        include = html.index('{% include "_trusted_companies.html" %}')
        assert include > close

    def test_class_chat_line_sits_after_the_hero_not_inside_it(self):
        with open('templates/class_chat.html', encoding='utf-8') as fh:
            html = fh.read()
        hero = html.index('<section class="lp-hero">')
        close = html.index('</section>', hero)
        include = html.index('{% include "_trusted_companies.html" %}')
        assert include > close

    def test_logged_in_home_does_not_include_the_line(self):
        with open('templates/home_v4.html', encoding='utf-8') as fh:
            html = fh.read()
        assert '_trusted_companies' not in html
        assert 'lp-companies' not in html
        assert 'Working parents at' not in html

    def test_marketing_footers_include_instagram_then_x(self, client, app):
        for path in ('/', '/class-chat', '/mothers-day-v2'):
            body = client.get(path).get_data(as_text=True)
            ig = body.find('instagram.com/dailynest_ai')
            tw = body.find('x.com/DailyNestDigest')
            assert ig != -1 and tw != -1 and ig < tw, path
            assert 'DailyNest on Instagram' in body
            assert 'DailyNest on X' in body
