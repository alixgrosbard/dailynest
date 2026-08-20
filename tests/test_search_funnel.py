"""Search funnel: Google on web, email-link only inside Instagram/Facebook.

Ads spent two days sending Chrome clicks into the Instagram email-first
door. These tests pin the door that should have been open: Continue with
Google, card-required visible before OAuth, /pricing is a real page, and
the purchase conversion still fires only after Stripe confirms.
"""
import os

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
CHROME = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
CARD_LINE = "30 days free. Card required. You won't be charged until the trial ends."


@pytest.fixture(autouse=True)
def _session_cookie_on_localhost(app, monkeypatch):
    monkeypatch.setitem(app.config, 'SESSION_COOKIE_DOMAIN', None)


def _body(resp):
    return resp.get_data(as_text=True)


class TestHomepageCta:
    def test_chrome_get_started_goes_to_google_login(self, client, monkeypatch):
        monkeypatch.setenv('SIGNUP_LINK_CONNECT', '1')
        html = _body(client.get('/', headers={'User-Agent': CHROME}))
        assert 'href="/auth/login"' in html
        assert 'href="/start"' not in html

    def test_instagram_get_started_goes_to_email_start(self, client):
        html = _body(client.get('/', headers={'User-Agent': INSTAGRAM_IOS}))
        assert 'href="/start"' in html

    def test_facebook_get_started_goes_to_email_start(self, client):
        html = _body(client.get('/', headers={'User-Agent': FACEBOOK_IOS}))
        assert 'href="/start"' in html


class TestStartDoor:
    def test_chrome_start_redirects_to_google_login(self, client):
        resp = client.get('/start', headers={'User-Agent': CHROME})
        assert resp.status_code == 302
        assert '/auth/login' in resp.headers['Location']
        assert 'name="email"' not in _body(resp)

    def test_chrome_start_carries_plan_params(self, client):
        resp = client.get('/start?plan=monthly&cohort=backtoschool',
                          headers={'User-Agent': CHROME})
        loc = resp.headers['Location']
        assert '/auth/login' in loc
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
    def test_instagram_auth_google_falls_back_to_start(self, client):
        resp = client.get('/auth/google', headers={'User-Agent': INSTAGRAM_IOS})
        assert resp.status_code == 302
        assert '/start' in resp.headers['Location']

    def test_instagram_sign_in_still_opens_the_login_screen(self, client):
        """Sign in must not become the email-first signup door. Returning
        customers in Instagram still need /auth/login."""
        resp = client.get('/auth/login', headers={'User-Agent': INSTAGRAM_IOS})
        assert resp.status_code == 200
        assert 'Continue with Google' in _body(resp)

    def test_login_screen_states_card_required(self, client, monkeypatch):
        monkeypatch.delenv('CARD_FREE_TRIAL_ENABLED', raising=False)
        html = _body(client.get('/auth/login', headers={'User-Agent': CHROME}))
        assert 'Continue with Google' in html
        assert CARD_LINE in html
        assert 'name="email"' not in html

    def test_card_free_flag_does_not_claim_a_card_is_required(
            self, client, monkeypatch):
        """Skip if billing cannot load (no stripe in this env). CI has it."""
        pytest.importorskip('stripe')
        monkeypatch.setenv('CARD_FREE_TRIAL_ENABLED', '1')
        html = _body(client.get('/auth/login', headers={'User-Agent': CHROME}))
        assert '30 days free.' in html
        assert 'Card required' not in html


class TestPricingPage:
    def test_pricing_returns_200(self, client):
        resp = client.get('/pricing')
        assert resp.status_code == 200
        html = _body(resp)
        assert 'Start your 30-day free trial' in html
        assert CARD_LINE in html

    def test_pricing_matches_the_homepage_offer(self, client):
        """Same numbers as the homepage card. Not a made-up $9.99/mo
        without the annual qualifier."""
        home = _body(client.get('/'))
        pricing = _body(client.get('/pricing'))
        for needle in ('$9.99', '$119 billed annually', '$20',
                       'when billed annually'):
            if needle in home:
                assert needle in pricing, needle

    def test_pricing_cta_is_the_same_door_as_the_homepage(self, client):
        html = _body(client.get('/pricing', headers={'User-Agent': CHROME}))
        assert 'href="/auth/login"' in html
        assert 'href="/start"' not in html

    def test_sitemap_lists_pricing(self, client):
        xml = _body(client.get('/sitemap.xml'))
        assert 'https://dailynest.io/pricing' in xml


class TestAdsConversionsStayOnSuccess:
    def test_purchase_is_still_only_queued_from_billing_success(self):
        root = os.path.join(os.path.dirname(__file__), '..')
        with open(os.path.join(root, 'web_server.py'), encoding='utf-8') as fh:
            src = fh.read()
        assert src.count("_queue_gads_event('purchase')") == 1
        assert "_queue_gads_event('purchase')" in src.split(
            "def billing_success")[1].split("def billing_setup_required")[0]
        # Gmail connect is a lead, not a purchase. Optimizing Search on
        # "she connected Gmail" would train ads on people who never put
        # a card down.
        oauth = src.split("elif result['is_new_user']:")[1].split(
            "elif not result['onboarding_complete']:")[0]
        assert "_queue_gads_event('lead')" in oauth
        assert "_queue_gads_event('purchase')" not in oauth


class TestAdLandings:
    """Calendar shoppers and 'kids schedule' clicks need their own pages.
    Homepage scent is 'every school email, one daily summary.'"""

    def test_family_calendar_leads_with_the_wall_calendar(self, client):
        html = _body(client.get('/family-calendar', headers={'User-Agent': CHROME}))
        assert 'Skylight' in html
        assert '$299' in html
        assert "You're still the one typing" in html
        assert 'Every school email' not in html
        assert CARD_LINE in html
        assert 'href="/auth/login"' in html
        assert 'href="/pricing"' in html
        assert 'href="/start"' not in html

    def test_skylight_url_is_the_same_page(self, client):
        html = _body(client.get('/skylight', headers={'User-Agent': CHROME}))
        assert 'Skylight' in html
        assert '$299' in html
        assert CARD_LINE in html
        assert 'https://dailynest.io/family-calendar' in html

    def test_kids_schedule_is_not_a_calendar_app_pitch(self, client):
        html = _body(client.get('/kids-schedule', headers={'User-Agent': CHROME}))
        assert 'One daily schedule' in html
        assert 'Not another family calendar app' in html
        assert 'Skylight' not in html
        assert 'Every school email' not in html
        assert CARD_LINE in html
        assert 'href="/auth/login"' in html
        assert 'href="/pricing"' in html
        assert 'href="/start"' not in html

    def test_instagram_still_gets_the_email_door(self, client):
        for path in ('/family-calendar', '/kids-schedule'):
            html = _body(client.get(path, headers={'User-Agent': INSTAGRAM_IOS}))
            assert 'href="/start"' in html, path
            assert CARD_LINE in html, path

    def test_skylight_stashes_its_own_landing_path(self, client):
        with client:
            client.get('/skylight')
            from flask import session
            assert session.get('landing_path') == '/skylight'

    def test_sitemap_lists_canonical_ad_pages_not_the_alias(self, client):
        xml = _body(client.get('/sitemap.xml'))
        assert 'https://dailynest.io/family-calendar' in xml
        assert 'https://dailynest.io/kids-schedule' in xml
        assert 'https://dailynest.io/skylight' not in xml
