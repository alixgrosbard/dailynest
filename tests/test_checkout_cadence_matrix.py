"""Cadence -> Stripe price. The full matrix, plus both real call sites.

2026-07-30: the founder clicked the $24/month option and landed on the $240
ANNUAL Stripe page. Third time this class has shipped (2026-07-28 cadence fix,
then the household fold), so it gets pinned properly here.

Two rules this file enforces, and they matter separately:

1. billing._resolve_price_id must key the monthly branch off CADENCE, for
   every plan value. Every earlier version keyed it off `plan` and treated
   cadence as a household-only modifier, which meant each caller had to
   remember to mirror cadence into plan first.

2. The tests must drive the REAL routes, not a re-implementation of their
   logic. tests/test_signup_cadence.py has a `resolve()` helper that mirrors
   web_server.onboard_plan; a mirror passes while production is broken,
   which is exactly what happened here.

Every test patches the four price constants to distinct sentinels. Without
that these assertions are vacuous: with no Stripe env vars set (the normal
test environment) all four constants are '', so '' == '' passes no matter
what the function does.
"""
import pytest

import billing


ANNUAL = 'price_TEST_annual_240'
MONTHLY = 'price_TEST_monthly_24'


@pytest.fixture
def logged_in_app(app):
    """The shared `app` fixture can't hold a session: web_server pins
    SESSION_COOKIE_DOMAIN='.dailynest.io' and SESSION_COOKIE_SECURE=True for
    production, so Werkzeug drops the cookie on http://localhost and every
    @login_required route bounces to /auth/login. (This is the documented
    "session_transaction not sticking" flake in tests/test_web.py.) Relaxing
    the two cookie settings for the test client is what lets these tests drive
    the real routes instead of a re-implementation of them.
    """
    prev_domain = app.config.get('SESSION_COOKIE_DOMAIN')
    prev_secure = app.config.get('SESSION_COOKIE_SECURE')
    app.config['SESSION_COOKIE_DOMAIN'] = None
    app.config['SESSION_COOKIE_SECURE'] = False
    yield app
    app.config['SESSION_COOKIE_DOMAIN'] = prev_domain
    app.config['SESSION_COOKIE_SECURE'] = prev_secure


@pytest.fixture
def logged_in_client(logged_in_app):
    return logged_in_app.test_client()


@pytest.fixture
def prices(monkeypatch):
    """Distinct sentinel price ids so a wrong answer cannot look right."""
    monkeypatch.setattr(billing, 'STRIPE_PRICE_ID', ANNUAL)
    monkeypatch.setattr(billing, 'STRIPE_PRICE_ID_MONTHLY', MONTHLY)
    monkeypatch.setattr(billing, 'STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID', 'price_TEST_hh_annual')
    monkeypatch.setattr(billing, 'STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID', 'price_TEST_hh_monthly')


class TestTheMatrix:
    """Every (plan, cadence) pair a live request can actually carry."""

    @pytest.mark.parametrize('plan', [None, '', 'individual', 'annual', 'household', 'monthly'])
    def test_cadence_monthly_always_wins(self, prices, plan):
        assert billing._resolve_price_id(plan, 'monthly') == MONTHLY, \
            f'plan={plan!r} + cadence=monthly must bill monthly'

    @pytest.mark.parametrize('plan', [None, '', 'individual', 'annual', 'household'])
    def test_cadence_annual_bills_annual(self, prices, plan):
        assert billing._resolve_price_id(plan, 'annual') == ANNUAL

    @pytest.mark.parametrize('plan', [None, '', 'individual', 'annual', 'household'])
    def test_no_cadence_defaults_to_annual(self, prices, plan):
        assert billing._resolve_price_id(plan, None) == ANNUAL
        assert billing._resolve_price_id(plan, '') == ANNUAL

    def test_legacy_plan_monthly_without_cadence(self, prices):
        """?plan=monthly stashes session['signup_plan'] and POPS signup_cadence,
        so this pair reaches checkout with no cadence at all. It must still
        bill monthly."""
        assert billing._resolve_price_id('monthly', None) == MONTHLY
        assert billing._resolve_price_id('monthly', '') == MONTHLY

    def test_explicit_annual_cadence_overrides_stale_monthly_plan(self, prices):
        """Chose monthly on the landing page, switched to Annual on the last
        screen. The form is the newer signal and must win."""
        assert billing._resolve_price_id('monthly', 'annual') == ANNUAL

    def test_garbage_cadence_falls_back_to_plan_then_annual(self, prices):
        assert billing._resolve_price_id(None, '../../etc/passwd') == ANNUAL
        assert billing._resolve_price_id('monthly', '../../etc/passwd') == MONTHLY

    def test_whitespace_and_case_tolerated(self, prices):
        assert billing._resolve_price_id(None, '  MONTHLY ') == MONTHLY
        assert billing._resolve_price_id(' Household ', ' Monthly ') == MONTHLY

    def test_missing_monthly_env_falls_back_to_annual_not_a_500(self, monkeypatch, capsys):
        """A misconfigured deploy must not 500 checkout. It must also not be
        silent: this fallback bills a monthly chooser at the annual rate, and
        an unset STRIPE_PRICE_ID_MONTHLY in Render produces the exact symptom
        the founder reported with no code defect in sight."""
        monkeypatch.setattr(billing, 'STRIPE_PRICE_ID', ANNUAL)
        monkeypatch.setattr(billing, 'STRIPE_PRICE_ID_MONTHLY', '')
        assert billing._resolve_price_id(None, 'monthly') == ANNUAL
        assert 'STRIPE_PRICE_ID_MONTHLY' in capsys.readouterr().out


class TestBillingCheckoutRoute:
    """POST /billing/checkout — the 'add a card' path off /billing/setup-required.

    That form posts NO plan and NO cadence, so both come from the session.
    This is the call site where nothing mirrors cadence into plan.
    """

    def _user(self, client):
        from database import Database
        d = Database()
        u = d.create_user('cadence@example.com', 'g-cadence', 'Cadence Parent')
        d.update_user(u, onboarding_complete=1)
        with client.session_transaction() as s:
            s['user_id'] = u
        return u

    @pytest.fixture
    def captured(self, monkeypatch):
        seen = {}

        # **kwargs on purpose: this stub stands in for a real signature that
        # grows, and a rigid copy of it turns "a new argument was added at the
        # call site" into three failures about cadence, which is not what
        # broke. Capture the extras instead so they can be asserted.
        def _fake(user_id, email, base_url, plan=None, cadence=None,
                  cohort=None, existing_trial_ends_at=None, **kwargs):
            seen['plan'] = plan
            seen['cadence'] = cadence
            seen['price'] = billing._resolve_price_id(plan, cadence)
            seen['existing_trial_ends_at'] = existing_trial_ends_at
            seen.update(kwargs)
            return 'https://checkout.stripe.test/session'

        monkeypatch.setattr(billing, 'create_checkout_session', _fake)
        return seen

    def test_add_card_route_forwards_the_signup_date(
            self, logged_in_client, prices, captured):
        """The promo-price fix is only as good as the call site: honoring the
        price she was shown needs users.created_at to actually reach billing.
        Nothing covered that, so adding the argument broke this file instead."""
        self._user(logged_in_client)
        resp = logged_in_client.post('/billing/checkout')
        assert resp.status_code in (302, 303)
        assert 'signed_up_at' in captured, (
            '/billing/checkout must pass the signup date or a no-card '
            'customer silently loses the promo price she was shown')
        assert captured['signed_up_at'], 'signup date was passed but empty'

    def test_monthly_in_session_reaches_the_monthly_price(
            self, logged_in_client, prices, captured):
        self._user(logged_in_client)
        with logged_in_client.session_transaction() as s:
            s['signup_cadence'] = 'monthly'
        resp = logged_in_client.post('/billing/checkout')
        assert resp.status_code == 302
        assert captured['price'] == MONTHLY, \
            'a monthly chooser who came back through setup-required got the annual price'

    def test_monthly_posted_on_the_form_reaches_the_monthly_price(
            self, logged_in_client, prices, captured):
        self._user(logged_in_client)
        resp = logged_in_client.post('/billing/checkout', data={'cadence': 'monthly'})
        assert resp.status_code == 302
        assert captured['price'] == MONTHLY

    def test_default_is_annual(self, logged_in_client, prices, captured):
        self._user(logged_in_client)
        resp = logged_in_client.post('/billing/checkout')
        assert resp.status_code == 302
        assert captured['price'] == ANNUAL


class TestOnboardPlanRoute:
    """POST /onboard/plan — the screen with the two radio buttons the founder
    actually clicked. Two-screen split (2026-08-03) moved the pricing radios
    off /onboard/schedule onto this screen; drives both real routes end to
    end since /onboard/plan requires the schedule step to have run first."""

    @pytest.fixture
    def captured(self, monkeypatch):
        seen = {}

        def _fake(user_id, email, base_url, plan=None, cadence=None,
                  cohort=None, existing_trial_ends_at=None, **kwargs):
            seen['plan'] = plan
            seen['cadence'] = cadence
            seen['price'] = billing._resolve_price_id(plan, cadence)
            seen.update(kwargs)
            return 'https://checkout.stripe.test/session'

        monkeypatch.setattr(billing, 'create_checkout_session', _fake)
        import web_server
        monkeypatch.setattr(web_server, '_fire_first_digest_async', lambda *a, **k: None)
        monkeypatch.setenv('CARD_FREE_TRIAL_ENABLED', '0')
        return seen

    def _post(self, client, cadence):
        from database import Database
        d = Database()
        u = d.create_user(f'sched-{cadence}@example.com', f'g-{cadence}', 'Sched Parent')
        with client.session_transaction() as s:
            s['user_id'] = u
        sched_resp = client.post('/onboard/schedule', data={
            'timezone': 'America/New_York',
            'digest_frequency': 'daily',
            'digest_time': '07:00',
        })
        assert sched_resp.status_code == 302
        assert '/onboard/plan' in sched_resp.location
        return client.post('/onboard/plan', data={'billing_cadence': cadence})

    def test_picking_monthly_bills_monthly(self, logged_in_client, prices, captured):
        resp = self._post(logged_in_client, 'monthly')
        assert resp.status_code == 302
        assert captured['price'] == MONTHLY, \
            'the $24/month radio sent the parent to the $240 annual page'

    def test_picking_annual_bills_annual(self, logged_in_client, prices, captured):
        resp = self._post(logged_in_client, 'annual')
        assert resp.status_code == 302
        assert captured['price'] == ANNUAL
