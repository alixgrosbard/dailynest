"""Search funnel: kids first, then Gmail. Email-link is not the homepage door.

PR 77 (2026-08-20) sent Search straight to Google so ads would not wait
on an inbox. That also skipped the kid form. These tests pin the intended
order: Start → kid info (school + grade) → Connect Gmail. Purchase still
fires only after Stripe confirms. Instagram keeps Open in Safari; the
email-link /start door is a fallback, not the homepage CTA.
"""
import os
import re

import pytest


INSTAGRAM_IOS = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5_1 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
    "Instagram 334.0.0.32.98 (iPhone14,3; iOS 17_5_1; en_US)"
)
FACEBOOK_IOS = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
    "[FBAN/FBIOS;FBAV/435.0.0.30.109;FBBV/123;]"
)
INSTAGRAM_ANDROID = (
    "Mozilla/5.0 (Linux; Android 13; SM-S918B; wv) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Version/4.0 Chrome/119.0.6045.163 Mobile "
    "Safari/537.36 Instagram 309.1.0.41.113 Android"
)
CHROME = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
CARD_LINE = "2 weeks free. Card required. You won't be charged until the trial ends."
HERO_OFFER = "2 weeks free. Card required. Then $9.99/mo billed annually."
# The back-to-school special is over (2026-10-07); class-chat uses the same line.
CLASS_CHAT_OFFER = HERO_OFFER


@pytest.fixture(autouse=True)
def _session_cookie_on_localhost(app, monkeypatch):
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '1')
    monkeypatch.delenv('CARD_FREE_TRIAL_ENABLED', raising=False)


def _body(resp):
    return resp.get_data(as_text=True)


class TestHomepageCta:
    def test_chrome_get_started_goes_to_kids(self, client, monkeypatch):
        monkeypatch.setenv('SIGNUP_LINK_CONNECT', '1')
        html = _body(client.get('/', headers={'User-Agent': CHROME}))
        assert 'href="/onboard/kids"' in html
        assert 'href="/auth/google"' not in html
        assert 'href="/start"' not in html
        # Sign in stays on the login screen for returning customers.
        assert 'href="/auth/login"' in html

    def test_chrome_pricing_card_keeps_card_and_price_offer(self, client):
        html = _body(client.get('/', headers={'User-Agent': CHROME}))
        hero_start = html.find('<section class="lp-hero')
        hero_end = html.find('</section>', hero_start)
        hero = html[hero_start:hero_end]
        pricing_start = html.find('class="lp-pricing-card"')
        assert HERO_OFFER in html
        assert pricing_start != -1
        assert html.index(HERO_OFFER, pricing_start) > pricing_start
        # 2026-10-09 (signup card): the approved hero showed no price on a
        # phone's first screen. The same offer line now sits once, quietly,
        # under the hero buttons, never above them.
        assert hero.count(HERO_OFFER) == 1
        assert 'class="lp-hero-price"' in hero
        assert hero.index('Start free trial') < hero.index(HERO_OFFER)

    def test_chrome_hero_says_start_free_trial(self, client):
        """Founder 2026-10-07: every main button just says "Start free trial"."""
        html = _body(client.get('/', headers={'User-Agent': CHROME}))
        hero_start = html.find('<section class="lp-hero')
        hero_end = html.find('</section>', hero_start)
        hero = html[hero_start:hero_end]
        assert hero_start != -1 and hero_end != -1
        assert 'Start free trial' in hero
        assert 'Try it free' not in hero
        assert 'Start before the first bell' not in hero
        assert 'Read-only Gmail access.' in hero
        assert 'Takes about a minute. No new app.' not in hero

    def test_instagram_get_started_goes_to_kids_not_email(self, client):
        html = _body(client.get('/', headers={'User-Agent': INSTAGRAM_IOS}))
        assert 'href="/onboard/kids"' in html
        assert 'href="/start"' not in html

    def test_facebook_get_started_goes_to_kids_not_email(self, client):
        html = _body(client.get('/', headers={'User-Agent': FACEBOOK_IOS}))
        assert 'href="/onboard/kids"' in html
        assert 'href="/start"' not in html


class TestStartDoor:
    def test_chrome_start_redirects_to_kids(self, client):
        resp = client.get('/start', headers={'User-Agent': CHROME})
        assert resp.status_code == 302
        assert '/onboard/kids' in resp.headers['Location']
        assert '/auth/google' not in resp.headers['Location']
        assert 'name="email"' not in _body(resp)

    def test_chrome_start_carries_plan_params(self, client):
        resp = client.get('/start?plan=monthly&cohort=backtoschool',
                          headers={'User-Agent': CHROME})
        loc = resp.headers['Location']
        assert '/onboard/kids' in loc
        assert 'plan=monthly' in loc
        assert 'cohort=backtoschool' in loc

    def test_instagram_start_shows_the_email_form(self, client):
        resp = client.get('/start', headers={'User-Agent': INSTAGRAM_IOS})
        assert resp.status_code == 200
        html = _body(resp)
        assert 'name="email"' in html
        assert CARD_LINE in html

    def test_half_finished_email_signup_can_still_open_start(self, client):
        """The connect-fork 'fix this address' link is /start. A desktop
        session that already typed an email must not be bounced to Google."""
        client.post('/start', data={'email': 'mom@example.com'},
                    headers={'User-Agent': CHROME})
        resp = client.get('/start', headers={'User-Agent': CHROME})
        assert resp.status_code == 200
        assert 'name="email"' in _body(resp)


class TestGoogleAuthFallback:
    def test_instagram_auth_google_falls_back_to_kids(self, client):
        resp = client.get('/auth/google', headers={'User-Agent': INSTAGRAM_IOS})
        assert resp.status_code == 302
        assert '/onboard/kids' in resp.headers['Location']

    def test_chrome_auth_google_falls_back_to_kids(self, client):
        resp = client.get('/auth/google', headers={'User-Agent': CHROME})
        assert resp.status_code == 302
        assert '/onboard/kids' in resp.headers['Location']
        assert 'accounts.google.com' not in resp.headers['Location']

    def test_instagram_sign_in_still_opens_the_login_screen(self, client):
        """Sign in must not become the new-signup entrance. Returning
        customers in Instagram still need /auth/login. Google in this
        webview is clunky, so that button is hidden until she already
        typed kids; the email link is the fallback."""
        resp = client.get('/auth/login', headers={'User-Agent': INSTAGRAM_IOS})
        assert resp.status_code == 200
        html = _body(resp)
        assert 'Continue with Google' not in html
        assert 'Email me a link instead' in html
        assert 'href="/start"' in html

    def test_login_screen_states_card_required(self, client, monkeypatch):
        monkeypatch.delenv('CARD_FREE_TRIAL_ENABLED', raising=False)
        html = _body(client.get('/auth/login', headers={'User-Agent': CHROME}))
        assert 'Continue with Google' in html
        assert CARD_LINE in html
        assert 'name="email"' not in html
        assert 'Email me a link instead' not in html

    def test_card_free_flag_does_not_claim_a_card_is_required(
            self, client, monkeypatch):
        """Skip if billing cannot load (no stripe in this env). CI has it."""
        pytest.importorskip('stripe')
        monkeypatch.setenv('CARD_FREE_TRIAL_ENABLED', '1')
        html = _body(client.get('/auth/login', headers={'User-Agent': CHROME}))
        assert '2 weeks free.' in html
        assert 'Card required' not in html


class TestPricingPage:
    def test_pricing_returns_200(self, client):
        resp = client.get('/pricing')
        assert resp.status_code == 200
        html = _body(resp)
        assert 'Start free trial' in html
        assert CARD_LINE in html

    def test_pricing_matches_the_homepage_offer(self, client):
        """Same numbers as the homepage card. Not a made-up $9.99/mo
        without the annual qualifier."""
        home = _body(client.get('/'))
        pricing = _body(client.get('/pricing'))
        for needle in ('$9.99', '$12.99', '$119',
                       'when billed annually'):
            if needle in home:
                assert needle in pricing, needle

    def test_pricing_annual_save_is_vs_monthly_not_list(self, client):
        html = _body(client.get('/pricing'))
        assert 'Save over 20% vs. paying monthly' in html
        assert 'Save $49' not in html
        assert 'Save $121' not in html
        assert 'Save $120' not in html
        # Monthly JS must not advertise a savings line.
        monthly = html.split("if (cadence === 'monthly')")[1].split('return')[1].split('};')[0]
        assert "save: ''" in monthly
        assert 'Save' not in monthly

    def test_pricing_cta_is_the_same_door_as_the_homepage(self, client):
        html = _body(client.get('/pricing', headers={'User-Agent': CHROME}))
        assert 'href="/onboard/kids"' in html
        assert 'href="/auth/google"' not in html
        assert 'href="/start"' not in html

    def test_sitemap_lists_pricing(self, client):
        xml = _body(client.get('/sitemap.xml'))
        assert 'https://dailynest.io/pricing' in xml


class TestAdsConversionsStayOnSuccess:
    def test_purchase_fires_on_trial_start_never_on_gmail_connect(self):
        """trial_card_required experiment (2026-08-21): purchase = "a trial
        actually started", both arms, once per subject (atomic
        trial_started_at claim). The line that must never move: a bare
        Gmail connect is a LEAD, not a purchase — optimizing Search on
        "she connected Gmail" would train ads on people who never started
        a trial."""
        root = os.path.join(os.path.dirname(__file__), '..')
        with open(os.path.join(root, 'web_server.py'), encoding='utf-8') as fh:
            src = fh.read()
        assert "_queue_gads_event('purchase')" in src.split(
            "def billing_success")[1].split("def billing_index")[0]
        # The new-user OAuth landing (Gmail just connected, no trial yet)
        # still fires lead only.
        oauth = src.split("elif result['is_new_user']:")[1].split(
            "elif not result['onboarding_complete']:")[0]
        assert "_queue_gads_event('lead')" in oauth
        assert "_queue_gads_event('purchase')" not in oauth
        # Per-site claim gating is pinned in
        # test_google_ads_tag.py::TestCallSites.


class TestAdLandings:
    """Calendar shoppers and 'kids schedule' clicks need their own pages.
    Homepage scent is 'all the kid chaos. one daily summary.'"""

    def test_family_calendar_leads_with_shared_calendar_not_skylight(self, client):
        html = _body(client.get('/family-calendar', headers={'User-Agent': CHROME}))
        assert "You're still typing every event" in html
        assert 'Cozi' in html
        assert 'shared Google Calendar' in html
        assert 'Skylight' in html
        assert '$299' not in html
        assert 'Every school email' not in html
        assert HERO_OFFER in html
        assert html.index(HERO_OFFER) < html.index('class="adlp-cta"')
        assert 'href="/onboard/kids"' in html
        assert 'href="/pricing"' in html
        assert 'href="/start"' not in html
        assert 'https://dailynest.io/family-calendar' in html
        assert 'https://dailynest.io/skylight' not in html

    def test_skylight_is_its_own_page(self, client):
        html = _body(client.get('/skylight', headers={'User-Agent': CHROME}))
        assert 'Skylight' in html
        assert '$299' in html
        assert "You're still the one typing" in html
        assert HERO_OFFER in html
        assert html.index(HERO_OFFER) < html.index('class="adlp-cta"')
        assert 'https://dailynest.io/skylight' in html
        assert 'https://dailynest.io/family-calendar' not in html
        assert 'href="/onboard/kids"' in html

    def test_kids_schedule_is_not_a_calendar_app_pitch(self, client):
        html = _body(client.get('/kids-schedule', headers={'User-Agent': CHROME}))
        assert 'One daily schedule' in html
        assert 'Not another family calendar app' in html
        assert 'Skylight' not in html
        assert 'Every school email' not in html
        assert HERO_OFFER in html
        assert html.index(HERO_OFFER) < html.index('class="adlp-cta"')
        assert 'href="/onboard/kids"' in html
        assert 'href="/pricing"' in html
        assert 'href="/start"' not in html

    def test_class_chat_sells_photo_to_digest_not_gmail_or_skylight(self, client):
        """Paid Search: flyers / class WhatsApp / parent texts.

        Distinct from /skylight and /family-calendar (device/calendar
        conquest) and from the homepage (Gmail-first). Same Start path.
        """
        html = _body(client.get('/class-chat', headers={'User-Agent': CHROME}))
        assert 'Capture from anywhere' in html
        # Hero: the full snap/text line is ON the page, not only the tab title.
        hero_start = html.find('<section class="lp-hero">')
        hero_end = html.find('</section>', hero_start)
        hero = html[hero_start:hero_end]
        assert "Screenshot it. Snap it. Text it." in hero
        assert "Consider it remembered." in hero
        assert 'Gmail' not in hero
        assert 'class WhatsApp' in html
        assert "flyer taped to the door" in html
        assert "another parent's text" in html
        assert 'A flyer taped to the door' in html
        assert 'The class WhatsApp' in html
        assert html.index('3rd Grade Parents') < html.index('A flyer taped to the door')
        # Night-before text is a SECONDARY feature, framed as super-important only.
        assert "you can't miss," in html
        assert 'super important' in html
        assert 'one short email' in html.lower()
        assert 'Library books are due Friday. I always forget this one.' in html
        assert 'Screenshotting' not in html
        assert 'class="dnx-shot"' in html
        assert 'shot-whatsapp.png' in html
        assert 'shot-imessage.png' in html
        assert 'shot-flyer.png' in html
        assert 'dnx-ph--send' in html
        # DailyNest reply type: SF on Apple, self-hosted Inter everywhere else.
        # Nunito (the site font) in the bubble is the rounded fake tell.
        assert 'Inter-latin.woff2' in html
        assert 'font-family: "SF Pro Text", -apple-system, BlinkMacSystemFont, Inter' in html
        assert 'dnx-wa' in html
        assert 'dnx-im' in html
        assert 'dnx-im-out' in html
        assert 'dnx-photo' in html
        assert 'Are you doing Thursday pickup?' in html
        assert 'dnx-flyer-tape' not in html
        assert 'Fall Soccer League Schedule' in html
        assert 'Riverside Park, Field 3' in html
        assert 'Prospect Park, Parade Ground 4' in html
        assert 'Van Cortlandt Park, Field 7' in html
        assert 'Central Park, North Meadow 2' in html
        assert 'Inwood Hill Park, Field A' in html
        # Outer thread is DailyNest. Nested card is the screenshot she sent.
        import sms_inbound
        empty = {'events': [], 'action_items': [], 'schedule_changes': [],
                 'items_to_bring': []}
        pic = sms_inbound._added_reply(
            dict(empty, action_items=[{
                'task': 'Picture day forms due', 'deadline': '2026-08-27'}]),
            'America/New_York')
        lib = sms_inbound._added_reply(
            dict(empty, action_items=[{
                'task': "Return Ethan's library books",
                'deadline': '2026-08-07'}]),
            'America/New_York')
        soc = sms_inbound._added_reply(
            dict(empty, events=[
                {'title': 'Fall soccer at Riverside Park', 'date': '2026-09-05'},
                {'title': 'Fall soccer at Prospect Park', 'date': '2026-09-12'},
                {'title': 'Fall soccer at Van Cortlandt Park',
                 'date': '2026-09-19'},
                {'title': 'Fall soccer at Central Park', 'date': '2026-09-26'},
                {'title': 'Fall soccer at Inwood Hill Park',
                 'date': '2026-10-03'},
            ]),
            'America/New_York')
        for reply in (pic, lib, soc):
            assert reply in html or reply.replace("'", '&#39;') in html, reply
        assert 'Reminder: early pick up tomorrow for Ethan' in html
        assert 'Skylight' not in html
        assert 'Cozi' not in html
        assert '$299' not in html
        assert 'Every school email' not in html
        assert 'CASA' not in html
        assert 'Connect Gmail' not in html.split('class="lp-how-grid"')[0]
        assert 'googletagmanager.com/gtag/js?id=AW-17802871319' in html
        assert "fbq('init', '1418138310069619')" in html
        assert CLASS_CHAT_OFFER in html
        assert html.index(CLASS_CHAT_OFFER) < html.index('class="lp-closer"')
        assert 'href="/onboard/kids"' in html
        assert 'href="/pricing"' in html
        assert 'href="/start"' not in html
        assert 'class="lp-cta-btn">Start free trial</a>' in html
        assert 'https://dailynest.io/class-chat' in html
        assert 'https://dailynest.io/skylight' not in html
        assert 'https://dailynest.io/family-calendar' not in html
        # Same company marks as the homepage, after the hero (not in it).
        assert 'Working parents at' in html
        assert 'lp-companies-marquee' in html
        assert html.find('Working parents at') > hero_end
        assert 'trusted by' not in html.lower()

    def test_class_chat_stashes_its_own_landing_path(self, client):
        with client:
            client.get('/class-chat')
            from flask import session
            assert session.get('landing_path') == '/class-chat'

    def test_instagram_still_gets_kids_then_gmail(self, client):
        for path in ('/family-calendar', '/kids-schedule', '/skylight', '/class-chat'):
            html = _body(client.get(path, headers={'User-Agent': INSTAGRAM_IOS}))
            assert 'href="/onboard/kids"' in html, path
            assert 'href="/start"' not in html, path
            if path == '/class-chat':
                assert CLASS_CHAT_OFFER in html, path
            else:
                assert HERO_OFFER in html, path

    def test_skylight_stashes_its_own_landing_path(self, client):
        with client:
            client.get('/skylight')
            from flask import session
            assert session.get('landing_path') == '/skylight'

    def test_sitemap_lists_canonical_ad_pages(self, client):
        xml = _body(client.get('/sitemap.xml'))
        assert 'https://dailynest.io/family-calendar' in xml
        assert 'https://dailynest.io/kids-schedule' in xml
        assert 'https://dailynest.io/skylight' in xml
        assert 'https://dailynest.io/class-chat' in xml


class TestBillingBareUrl:
    def test_logged_out_billing_redirects_to_setup_required(self, client):
        resp = client.get('/billing')
        assert resp.status_code == 302
        assert '/billing/setup-required' in resp.headers['Location']
        assert resp.status_code != 404

    def test_billing_trailing_slash_also_redirects(self, client):
        resp = client.get('/billing/')
        assert resp.status_code == 302
        assert '/billing/setup-required' in resp.headers['Location']


class TestWelcomeBackIsReturningOnly:
    def test_logged_out_onboard_is_the_kid_form(self, client):
        html = _body(client.get('/onboard', follow_redirects=True))
        assert "You've been signed out" not in html
        assert 'Welcome back' not in html
        assert 'Your kid\'s first name' in html or "Your kid&#39;s first name" in html
        assert 'name="school"' in html
        assert 'name="grade"' in html

    def test_logged_out_dashboard_settings_and_billing_are_first_time_copy(
            self, client):
        for path in ('/dashboard', '/settings', '/billing/setup-required'):
            html = _body(client.get(path, follow_redirects=True))
            assert "You've been signed out" not in html, path
            assert 'Welcome back' not in html, path
            assert 'Connect your Gmail to get started' in html, path

    def test_stashed_next_url_is_not_a_returning_user(self, client):
        """login_required always sets session['next']. That is not an account."""
        with client.session_transaction() as sess:
            sess['next'] = 'http://localhost/onboard'
        html = _body(client.get('/auth/login', headers={'User-Agent': CHROME}))
        assert 'Welcome back' not in html
        assert 'Connect your Gmail to get started' in html
        assert 'Continue with Google' in html

    def test_inapp_returning_hint_still_gets_welcome_back(self, client):
        html = _body(client.get(
            '/auth/login?dnh=1&hg=Instagram&hz=1&show_login=1',
            headers={'User-Agent': CHROME}))
        assert 'Welcome back' in html
        assert 'Connect your Gmail to get started' not in html


class TestAndroidStartEscape:
    def test_android_inapp_start_opens_start_not_login(self, client, monkeypatch):
        monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
        html = _body(client.get('/start', headers={'User-Agent': INSTAGRAM_ANDROID}))
        assert 'name="email"' in html
        assert 'id="inapp-escape-btn"' in html
        m = re.search(r'href="(intent://[^"]+)"', html)
        assert m, 'Android /start must render the external-browser intent'
        href = m.group(1).replace('&amp;', '&')
        assert '/start' in href
        assert '/auth/login' not in href

    def test_android_inapp_login_escape_still_targets_login(
            self, client, monkeypatch):
        """Sign-in screen escape stays on /auth/login. Only /start's
        button must reopen /start."""
        monkeypatch.setenv('INAPP_BROWSER_HANDOFF', '1')
        html = _body(client.get(
            '/auth/login', headers={'User-Agent': INSTAGRAM_ANDROID}))
        assert 'id="inapp-escape-btn"' in html
        m = re.search(r'href="(intent://[^"]+)"', html)
        assert m, 'Android /auth/login must still render the escape intent'
        href = m.group(1).replace('&amp;', '&')
        assert '/auth/login' in href
        assert 'Continue with Google' not in html
        assert 'Email me a link instead' in html


class TestTermsMatchAutomaticScan:
    def test_terms_do_not_claim_a_user_built_watchlist(self, client):
        html = _body(client.get('/terms'))
        assert 'watchlist' not in html.lower()
        assert 'automatically scan' in html.lower()
        assert 'school, camp, and activity' in html.lower()
        assert 'your Google Calendar' not in html

    def test_landings_do_not_say_watchlist_either(self, client):
        for path in ('/', '/family-calendar', '/kids-schedule', '/skylight', '/class-chat'):
            html = _body(client.get(path)).lower()
            assert 'watchlist' not in html, path
