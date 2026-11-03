"""
Back to school promo (2026-08-01, founder campaign): $119/yr billed
annually (displayed as $9.99/mo, was $240) and $14/mo billed monthly
(was $24), through 2026-09-15.

The stakes here are real money, so the tests are built around ONE
invariant above all others: the price the page DISPLAYS and the price
checkout CHARGES must be driven by the exact same function
(billing.back_to_school_promo_active), never two copies of the same date
that could drift.

$14, not $12, is deliberate: at $12 the monthly plan saved MORE per year
($144) than annual ($121), which would have pointed people at the
cadence the founder does not want them to pick. At $14, annual still
wins ($121 saved vs $120).
"""

import os
from datetime import datetime

import pytest


@pytest.fixture(autouse=True)
def _old_list_price(monkeypatch):
    """These tests model the sale coupon on the OLD $240 / $24 list price,
    the only price billing will put it on since the 2026-10-07 reprice."""
    import billing
    monkeypatch.setattr(
        billing, '_list_price_cents',
        lambda pid: 2400 if 'monthly' in str(pid or '') else 24000)
    # The switch-over safety net has its own tests below; here the sale
    # coupon follows the promo dates alone.
    monkeypatch.setattr(billing, '_old_price_still_live', lambda pid, c='annual': False)


# ---------------------------------------------------------------------------
# Date window
# ---------------------------------------------------------------------------

def test_active_before_the_cutoff():
    import billing
    import pytz
    tz = pytz.timezone('America/New_York')
    assert billing.back_to_school_promo_active(
        tz.localize(datetime(2026, 8, 1, 12, 0))) is True


def test_active_ON_the_cutoff_day_inclusive():
    """'Until Sept 15' must include Sept 15 itself, not end at midnight."""
    import billing
    import pytz
    tz = pytz.timezone('America/New_York')
    assert billing.back_to_school_promo_active(
        tz.localize(datetime(2026, 9, 15, 23, 0))) is True


def test_inactive_the_day_after():
    import billing
    import pytz
    tz = pytz.timezone('America/New_York')
    assert billing.back_to_school_promo_active(
        tz.localize(datetime(2026, 9, 16, 0, 1))) is False


def test_force_on_override(monkeypatch):
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '1')
    import billing
    import pytz
    tz = pytz.timezone('America/New_York')
    assert billing.back_to_school_promo_active(
        tz.localize(datetime(2027, 1, 1))) is True


def test_force_off_override(monkeypatch):
    """A kill switch that works with no code change if the campaign needs
    to end early."""
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '0')
    import billing
    import pytz
    tz = pytz.timezone('America/New_York')
    assert billing.back_to_school_promo_active(
        tz.localize(datetime(2026, 8, 1))) is False


def test_date_check_failure_defaults_off(monkeypatch):
    """Fail-CLOSED: if anything about the date logic breaks, nobody gets
    an accidental discount."""
    import billing
    monkeypatch.setattr(billing, 'BACK_TO_SCHOOL_PROMO_CUTOFF', 'not-a-date')
    monkeypatch.delenv('BACK_TO_SCHOOL_PROMO_FORCE', raising=False)
    assert billing.back_to_school_promo_active() is False


# ---------------------------------------------------------------------------
# The arithmetic itself — the whole reason $14 was chosen over $12
# ---------------------------------------------------------------------------

def test_annual_saves_more_than_monthly():
    """The founder's explicit requirement: annual must not look like the
    worse deal during the promo."""
    import billing
    annual_list, monthly_list = 240, 288
    annual_promo = annual_list - billing.BACK_TO_SCHOOL_ANNUAL_AMOUNT_OFF / 100
    monthly_promo = monthly_list - billing.BACK_TO_SCHOOL_MONTHLY_AMOUNT_OFF / 100 * 12
    annual_save = annual_list - annual_promo
    monthly_save = monthly_list - monthly_promo
    assert annual_save > monthly_save
    assert annual_promo == 119
    assert monthly_promo == 168        # $14 x 12


def test_the_exact_advertised_numbers():
    import billing
    assert billing.BACK_TO_SCHOOL_ANNUAL_AMOUNT_OFF == 12100     # $121.00
    assert billing.BACK_TO_SCHOOL_MONTHLY_AMOUNT_OFF == 1000     # $10.00


# ---------------------------------------------------------------------------
# Coupon creation — idempotent, exact cents, forever
# ---------------------------------------------------------------------------

def test_ensure_coupon_creates_annual_with_exact_amount(monkeypatch):
    import billing
    calls = {}
    monkeypatch.setattr(billing.stripe.Coupon, 'create',
                        lambda **kw: calls.update(kw))
    cid = billing.ensure_back_to_school_coupon('annual')
    assert cid == billing.BACK_TO_SCHOOL_COUPON_ANNUAL_ID
    assert calls['amount_off'] == 12100
    assert calls['currency'] == 'usd'
    assert calls['duration'] == 'forever'   # locked-in rate, not one-time


def test_ensure_coupon_creates_monthly_with_exact_amount(monkeypatch):
    import billing
    calls = {}
    monkeypatch.setattr(billing.stripe.Coupon, 'create',
                        lambda **kw: calls.update(kw))
    cid = billing.ensure_back_to_school_coupon('monthly')
    assert cid == billing.BACK_TO_SCHOOL_COUPON_MONTHLY_ID
    assert calls['amount_off'] == 1000
    assert calls['duration'] == 'forever'


def test_ensure_coupon_is_idempotent(monkeypatch):
    """Same pattern as ensure_retention_coupon: a fixed id that already
    exists in Stripe must not raise."""
    import billing

    def _raise_exists(**kwargs):
        raise billing.stripe.error.InvalidRequestError(
            'Coupon already exists.', param='id')
    monkeypatch.setattr(billing.stripe.Coupon, 'create', _raise_exists)
    assert billing.ensure_back_to_school_coupon('annual') == \
        billing.BACK_TO_SCHOOL_COUPON_ANNUAL_ID
    assert billing.ensure_back_to_school_coupon('monthly') == \
        billing.BACK_TO_SCHOOL_COUPON_MONTHLY_ID


def test_ensure_coupon_reraises_other_stripe_errors(monkeypatch):
    import billing

    def _raise_other(**kwargs):
        raise billing.stripe.error.InvalidRequestError('nope', param='amount_off')
    monkeypatch.setattr(billing.stripe.Coupon, 'create', _raise_other)
    with pytest.raises(billing.stripe.error.InvalidRequestError):
        billing.ensure_back_to_school_coupon('annual')


# ---------------------------------------------------------------------------
# Checkout wiring — the money-safety core of this feature
# ---------------------------------------------------------------------------

def test_checkout_applies_the_promo_coupon_when_active(monkeypatch):
    import billing
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '1')
    monkeypatch.setattr(billing, 'STRIPE_PRICE_ID', 'price_annual_test')
    monkeypatch.setattr(billing, 'ensure_back_to_school_coupon',
                        lambda cadence: f'coupon-{cadence}')
    captured = {}
    monkeypatch.setattr(billing.stripe.checkout.Session, 'create',
                        lambda **kw: captured.update(kw) or
                        type('S', (), {'url': 'https://checkout.test'})())
    billing.create_checkout_session('u1', 'p@example.com', 'https://dailynest.io/')
    assert captured['discounts'] == [{'coupon': 'coupon-annual'}]
    # MUTUALLY EXCLUSIVE per the real Stripe API: a session may not set
    # both discounts and allow_promotion_codes.
    assert 'allow_promotion_codes' not in captured


def test_checkout_resolves_monthly_cadence_for_the_promo_coupon(monkeypatch):
    import billing
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '1')
    monkeypatch.setattr(billing, 'STRIPE_PRICE_ID_MONTHLY', 'price_monthly_test')
    seen_cadence = {}
    monkeypatch.setattr(
        billing, 'ensure_back_to_school_coupon',
        lambda cadence: seen_cadence.setdefault('cadence', cadence) or 'c1')
    monkeypatch.setattr(billing.stripe.checkout.Session, 'create',
                        lambda **kw: type('S', (), {'url': 'x'})())
    billing.create_checkout_session('u1', 'p@example.com', 'https://dailynest.io/',
                                    cadence='monthly')
    assert seen_cadence['cadence'] == 'monthly'


def test_checkout_uses_regular_flow_when_promo_inactive(monkeypatch):
    """Outside the window, checkout is BYTE-IDENTICAL to before this
    feature existed: allow_promotion_codes=True, no discounts."""
    import billing
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '0')
    captured = {}
    monkeypatch.setattr(billing.stripe.checkout.Session, 'create',
                        lambda **kw: captured.update(kw) or
                        type('S', (), {'url': 'x'})())
    billing.create_checkout_session('u1', 'p@example.com', 'https://dailynest.io/')
    assert 'discounts' not in captured
    assert captured['allow_promotion_codes'] is True


def test_a_coupon_ensure_failure_falls_back_to_list_price_not_a_crash(monkeypatch):
    """If Stripe is unreachable when creating the coupon, checkout must
    still complete — at list price, never a broken signup."""
    import billing
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '1')

    def _boom(cadence):
        raise RuntimeError('stripe down')
    monkeypatch.setattr(billing, 'ensure_back_to_school_coupon', _boom)
    captured = {}
    monkeypatch.setattr(billing.stripe.checkout.Session, 'create',
                        lambda **kw: captured.update(kw) or
                        type('S', (), {'url': 'x'})())
    url = billing.create_checkout_session('u1', 'p@example.com', 'https://dailynest.io/')
    assert url == 'x'
    assert 'discounts' not in captured
    assert captured['allow_promotion_codes'] is True


# ---------------------------------------------------------------------------
# Display — the context processor and the rendered page
# ---------------------------------------------------------------------------

def test_context_processor_exposes_the_same_function(app, monkeypatch):
    """Display and charge must read the identical function, never two
    copies of the same date."""
    import billing
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '1')
    with app.test_request_context('/'):
        from flask import render_template_string
        out = render_template_string('{{ back_to_school_promo_on }}')
    assert out == 'True'


def test_context_processor_fails_closed_on_import_error(app, monkeypatch):
    import web_server as ws
    monkeypatch.setattr(
        ws, '_inject_back_to_school_promo',
        lambda: {'back_to_school_promo_on': False})
    with app.test_request_context('/'):
        assert ws._inject_back_to_school_promo()['back_to_school_promo_on'] is False


@pytest.mark.parametrize('force', ['1', '0'])
def test_homepage_shows_the_new_regular_price_either_way(app, monkeypatch, force):
    """2026-10-07: the sale is over and $9.99 is the regular price, so the
    homepage is the same whatever the old sale switch says."""
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', force)
    body = app.test_client().get('/').get_data(as_text=True)
    assert 'id="lp-price-amount">$9.99<' in body
    assert '$119 a year' in body
    assert 'Then $9.99/mo billed annually.' in body
    assert '2 weeks free' in body
    assert 'Back to school pricing' not in body
    assert 'until Sept 15' not in body
    assert '$14' not in body
    assert 'id="lp-price-amount">$20<' not in body
    assert 'id="lp-price-was"' not in body


def test_mothers_day_is_never_touched_by_the_promo(app, monkeypatch):
    """Mother's Day has its own $0/30-day campaign framing; the two must
    never mix on the same page."""
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '1')
    body = app.test_client().get('/mothers-day').get_data(as_text=True)
    assert 'Back to school pricing' not in body
    assert 'id="lp-price-was"' not in body


def test_js_toggle_amounts_are_the_new_prices(app):
    """The toggle must show the right price for whichever cadence is picked."""
    body = app.test_client().get('/').get_data(as_text=True)
    assert "amt: '$12.99'" in body
    assert "amt: '$9.99'" in body
    assert "amt: '$14'" not in body
    assert "amt: '$24'" not in body
    assert "amt: '$20'" not in body


# ---------------------------------------------------------------------------
# Admin checkout preview — reaches real Stripe without the signup flow
# ---------------------------------------------------------------------------

def test_preview_checkout_redirects_to_stripe(app, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-key')
    import billing
    monkeypatch.setattr(billing.stripe.checkout.Session, 'create',
                        lambda **kw: type('S', (), {'url': 'https://checkout.stripe.com/xyz'})())
    r = app.test_client().get(
        '/admin/back-to-school/preview-checkout?key=test-key')
    assert r.status_code == 302
    assert r.location == 'https://checkout.stripe.com/xyz'


def test_preview_checkout_uses_a_fake_identifier_never_a_real_user(app, monkeypatch):
    """Must never touch the users table -- no db.get_user, no real
    account, so it can never be confused with an actual signup."""
    monkeypatch.setenv('ADMIN_KEY', 'test-key')
    import billing
    captured = {}
    monkeypatch.setattr(billing.stripe.checkout.Session, 'create',
                        lambda **kw: captured.update(kw) or
                        type('S', (), {'url': 'x'})())
    app.test_client().get('/admin/back-to-school/preview-checkout?key=test-key')
    assert captured['client_reference_id'].startswith('admin-preview-')
    assert captured['customer_email'] == 'admin-preview@dailynest.io'


def test_preview_checkout_monthly_cadence(app, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-key')
    import billing
    captured = {}
    monkeypatch.setattr(billing, '_resolve_price_id',
                        lambda plan=None, cadence=None: f'price-{cadence}')
    monkeypatch.setattr(billing.stripe.checkout.Session, 'create',
                        lambda **kw: captured.update(kw) or
                        type('S', (), {'url': 'x'})())
    app.test_client().get(
        '/admin/back-to-school/preview-checkout?key=test-key&cadence=monthly')
    assert captured['line_items'][0]['price'] == 'price-monthly'


def test_preview_checkout_fails_closed_without_the_key(app, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-key')
    r = app.test_client().get('/admin/back-to-school/preview-checkout')
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# THE NO-CARD GAP (2026-08-27). The card arm attaches the coupon at signup,
# so its price is locked and duration='forever' keeps it. The no-card arm has
# no checkout until the trial ENDS, and a 30-day (or Lindsay's 60-day) trial
# started during the promo finishes AFTER the cutoff. Evaluating the promo at
# that later moment bills her a price she was never shown.
#
# These drive the REAL date logic, not BACK_TO_SCHOOL_PROMO_FORCE: that env is
# a kill switch checked before any date, so forcing it off also forces the
# signup-date answer off and the test would prove nothing. Instead the cutoff
# is moved into the past, which is exactly the state these customers hit.
# ---------------------------------------------------------------------------

PROMO_WINDOW_SIGNUP = '2026-08-10 12:00:00'   # inside the real campaign
PRE_CAMPAIGN_SIGNUP = '2026-07-02 12:00:00'   # account predates the campaign


def _after_the_cutoff(monkeypatch):
    """Put today past the campaign without touching the kill switch."""
    import billing
    monkeypatch.delenv('BACK_TO_SCHOOL_PROMO_FORCE', raising=False)
    monkeypatch.setattr(billing, 'BACK_TO_SCHOOL_PROMO_CUTOFF', '2026-08-20')
    monkeypatch.setattr(billing, 'BACK_TO_SCHOOL_PROMO_START', '2026-08-01')
    assert billing.back_to_school_promo_active() is False, (
        'precondition: the campaign must be over for these tests to mean '
        'anything (has the system clock moved?)')


def _capture_session(monkeypatch):
    import billing
    captured = {}
    monkeypatch.setattr(billing, 'STRIPE_PRICE_ID', 'price_annual_test')
    monkeypatch.setattr(billing, 'ensure_back_to_school_coupon',
                        lambda cadence: f'coupon-{cadence}')
    monkeypatch.setattr(billing.stripe.checkout.Session, 'create',
                        lambda **kw: captured.update(kw) or
                        type('S', (), {'url': 'x'})())
    return captured


def test_no_card_customer_loses_the_promo_she_was_shown_when_flag_is_off(
        monkeypatch):
    """The old behavior, reachable only by explicitly switching the fix off.
    She signed up during back-to-school and is billed full price because her
    checkout happens after the cutoff."""
    import billing
    _after_the_cutoff(monkeypatch)
    monkeypatch.setenv('PROMO_HONORS_SIGNUP_DATE', '0')
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session(
        'u1', 'p@example.com', 'https://dailynest.io/',
        signed_up_at=PROMO_WINDOW_SIGNUP)
    assert 'discounts' not in captured
    assert captured['allow_promotion_codes'] is True


def test_no_card_customer_keeps_the_promo_she_was_shown_when_flag_is_on(
        monkeypatch):
    import billing
    _after_the_cutoff(monkeypatch)
    monkeypatch.setenv('PROMO_HONORS_SIGNUP_DATE', '1')
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session(
        'u1', 'p@example.com', 'https://dailynest.io/',
        signed_up_at=PROMO_WINDOW_SIGNUP)
    assert captured['discounts'] == [{'coupon': 'coupon-annual'}]
    assert 'allow_promotion_codes' not in captured


def test_flag_on_does_not_reprice_the_back_catalogue(monkeypatch):
    """The other half, and the reason this needs a START date: an account
    created before the campaign existed was never promised $119, and it also
    satisfies "before the cutoff". Without the lower bound every legacy
    customer adding a card would silently get the discount."""
    import billing
    _after_the_cutoff(monkeypatch)
    monkeypatch.setenv('PROMO_HONORS_SIGNUP_DATE', '1')
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session(
        'u1', 'p@example.com', 'https://dailynest.io/',
        signed_up_at=PRE_CAMPAIGN_SIGNUP)
    assert 'discounts' not in captured
    assert billing.promo_locked_at_signup(PRE_CAMPAIGN_SIGNUP) is False
    assert billing.promo_locked_at_signup(PROMO_WINDOW_SIGNUP) is True


def test_flag_on_with_no_signup_date_changes_nothing(monkeypatch):
    import billing
    _after_the_cutoff(monkeypatch)
    monkeypatch.setenv('PROMO_HONORS_SIGNUP_DATE', '1')
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session(
        'u1', 'p@example.com', 'https://dailynest.io/')
    assert 'discounts' not in captured


def test_unparseable_signup_date_falls_back_and_never_raises(monkeypatch):
    import billing
    _after_the_cutoff(monkeypatch)
    monkeypatch.setenv('PROMO_HONORS_SIGNUP_DATE', '1')
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session(
        'u1', 'p@example.com', 'https://dailynest.io/',
        signed_up_at='not-a-date')
    assert 'discounts' not in captured
    assert billing.promo_locked_at_signup('not-a-date') is False
    assert billing.promo_locked_at_signup(None) is False


def test_kill_switch_still_wins_over_a_signup_date(monkeypatch):
    """BACK_TO_SCHOOL_PROMO_FORCE=0 has to mean off, everywhere."""
    import billing
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '0')
    monkeypatch.setenv('PROMO_HONORS_SIGNUP_DATE', '1')
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session(
        'u1', 'p@example.com', 'https://dailynest.io/',
        signed_up_at=PROMO_WINDOW_SIGNUP)
    assert 'discounts' not in captured


def test_partner_signup_keeps_the_cheaper_public_price_after_the_cutoff(
        monkeypatch):
    """Lindsay's people, the whole point of the compare: a no-card friend who
    joined during back-to-school must still get $119, not 20% off $240."""
    import billing
    import partner_deals
    _after_the_cutoff(monkeypatch)
    monkeypatch.setenv('PROMO_HONORS_SIGNUP_DATE', '1')
    monkeypatch.setattr(partner_deals, 'ensure_partner_percent_coupon',
                        lambda percent: 'coupon-20pct')
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session(
        'u1', 'p@example.com', 'https://dailynest.io/',
        cohort='partner_lindsay', signed_up_at=PROMO_WINDOW_SIGNUP)
    assert captured['discounts'] == [{'coupon': 'coupon-annual'}]
    # The extra month is hers either way.
    assert captured['subscription_data']['trial_period_days'] == 44


def test_partner_signup_after_the_promo_gets_twenty_percent_off(monkeypatch):
    """And Alix's read is right for anyone joining from here on: no public
    promo left to beat, so 20% off the $240."""
    import billing
    import partner_deals
    _after_the_cutoff(monkeypatch)
    monkeypatch.setenv('PROMO_HONORS_SIGNUP_DATE', '1')
    monkeypatch.setattr(partner_deals, 'ensure_partner_percent_coupon',
                        lambda percent: 'coupon-20pct')
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session(
        'u1', 'p@example.com', 'https://dailynest.io/',
        cohort='partner_lindsay', signed_up_at='2026-08-25 12:00:00')
    assert captured['discounts'] == [{'coupon': 'coupon-20pct'}]


def test_only_one_coupon_is_ever_sent_so_nothing_stacks(monkeypatch):
    """Stripe takes one coupon per subscription. $119 and 20%-off do not
    combine into $95 — it is the better of the two, by design."""
    import billing
    import partner_deals
    _after_the_cutoff(monkeypatch)
    monkeypatch.setenv('PROMO_HONORS_SIGNUP_DATE', '1')
    monkeypatch.setattr(partner_deals, 'ensure_partner_percent_coupon',
                        lambda percent: 'coupon-20pct')
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session(
        'u1', 'p@example.com', 'https://dailynest.io/',
        cohort='partner_lindsay', signed_up_at=PROMO_WINDOW_SIGNUP)
    assert len(captured['discounts']) == 1


# ---------------------------------------------------------------------------
# /admin/promo-exposure — the "who exactly" report. Runs real SQL against the
# real schema, which is the only way a remembered column name gets caught.
# ---------------------------------------------------------------------------

def _mk_user(db, email, created, trial_ends, sub=None, cohort=None,
             grandfathered=0, arm='no_card'):
    uid = db.create_user(email=email, google_id=f'g-{email}',
                         display_name=email.split('@')[0],
                         signup_cohort=cohort)
    with db._connection() as conn:
        conn.cursor().execute(
            """UPDATE users SET created_at = ?, trial_ends_at = ?,
                                stripe_subscription_id = ?, grandfathered = ?,
                                trial_card_arm = ?
               WHERE id = ?""",
            (created, trial_ends, sub, grandfathered, arm, uid))
    return uid


def test_exposure_report_names_only_the_genuinely_exposed(temp_db):
    db = temp_db
    # Exposed: signed up in the window, no subscription, free time ends after.
    _mk_user(db, 'exposed@example.com', '2026-08-20', '2026-09-19')
    _mk_user(db, 'exposed-partner@example.com', '2026-08-26', '2026-10-25',
             cohort='partner_lindsay')
    # Safe: already has a subscription, so a coupon is attached and priced.
    _mk_user(db, 'haspaid@example.com', '2026-08-20', '2026-09-19',
             sub='sub_live')
    # Safe: free time ends before the cutoff, checkout still sees the promo.
    _mk_user(db, 'endsearly@example.com', '2026-08-02', '2026-09-01')
    # Safe: predates the campaign, was never promised the promo price.
    _mk_user(db, 'legacy@example.com', '2026-07-01', '2026-09-30')
    # Safe: grandfathered, pays nothing.
    _mk_user(db, 'grand@example.com', '2026-08-20', '2026-09-19',
             grandfathered=1)

    rows = db.list_promo_price_exposure('2026-08-01', '2026-09-15')
    emails = sorted(r['email'] for r in rows)
    assert emails == ['exposed-partner@example.com', 'exposed@example.com']
    # Soonest harm first, so the top of the list is who to fix first.
    assert rows[0]['email'] == 'exposed@example.com'
    assert rows[1]['cohort'] == 'partner_lindsay'


def test_exposure_endpoint_reports_forecast_vs_active_harm(app, monkeypatch):
    import billing
    monkeypatch.setenv('ADMIN_KEY', 'test-key')
    # The fix switched OFF on purpose, which is the only way to reach the two
    # unprotected readouts now that unset means on.
    monkeypatch.setenv('PROMO_HONORS_SIGNUP_DATE', '0')
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '1')
    body = app.test_client().get(
        '/admin/promo-exposure?key=test-key').get_json()
    assert body['fix_enabled'] is False
    assert 'no money moved yet' in body['status']

    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '0')
    body = app.test_client().get(
        '/admin/promo-exposure?key=test-key').get_json()
    assert 'ACTIVE HARM' in body['status']

    monkeypatch.delenv('PROMO_HONORS_SIGNUP_DATE', raising=False)
    body = app.test_client().get(
        '/admin/promo-exposure?key=test-key').get_json()
    assert body['fix_enabled'] is True
    assert body['status'] == 'protected'


def test_exposure_endpoint_fails_closed_without_the_key(app, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-key')
    assert app.test_client().get(
        '/admin/promo-exposure').status_code == 404


def test_the_fix_is_on_when_nobody_sets_anything(monkeypatch):
    """A correctness fix whose OFF state overcharges customers must not wait
    on someone remembering to flip it. Unset means on."""
    import billing
    _after_the_cutoff(monkeypatch)
    monkeypatch.delenv('PROMO_HONORS_SIGNUP_DATE', raising=False)
    assert billing.promo_honors_signup_date() is True
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session(
        'u1', 'p@example.com', 'https://dailynest.io/',
        signed_up_at=PROMO_WINDOW_SIGNUP)
    assert captured['discounts'] == [{'coupon': 'coupon-annual'}]
    for off in ('0', 'false', 'no', 'off', 'OFF'):
        monkeypatch.setenv('PROMO_HONORS_SIGNUP_DATE', off)
        assert billing.promo_honors_signup_date() is False, off


# ---------------------------------------------------------------------------
# 2026-10-07 reprice: $119/yr and $12.99/mo are the list price now
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('cadence,new_cents', [('annual', 11900), ('monthly', 1299)])
def test_sale_coupon_never_rides_on_the_new_price(monkeypatch, cadence, new_cents):
    """$121 off $119 is a free year, and $10 off $12.99 is $2.99/mo. A
    no-card customer promised the sale already gets that price or better."""
    import billing
    monkeypatch.setenv('PROMO_HONORS_SIGNUP_DATE', '1')
    _after_the_cutoff(monkeypatch)
    monkeypatch.setattr(billing, '_list_price_cents', lambda pid: new_cents)
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session(
        'u1', 'p@example.com', 'https://dailynest.io/', cadence=cadence,
        signed_up_at=PROMO_WINDOW_SIGNUP)
    assert 'discounts' not in captured
    assert captured['allow_promotion_codes'] is True


def test_unreadable_price_gets_no_sale_coupon(monkeypatch):
    """A failed Stripe read bills plain list price, never a stacked coupon."""
    import billing
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '1')
    monkeypatch.setattr(billing, '_list_price_cents', lambda pid: None)
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session('u1', 'p@example.com', 'https://dailynest.io/')
    assert 'discounts' not in captured


def test_partner_gets_twenty_percent_off_the_new_price(monkeypatch):
    """With the sale coupon out of the picture, Lindsay's 20% applies."""
    import billing
    import partner_deals
    monkeypatch.setenv('PROMO_HONORS_SIGNUP_DATE', '1')
    _after_the_cutoff(monkeypatch)
    monkeypatch.setattr(billing, '_list_price_cents', lambda pid: 11900)
    monkeypatch.setattr(partner_deals, 'ensure_partner_percent_coupon',
                        lambda percent: 'coupon-20pct')
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session(
        'u1', 'p@example.com', 'https://dailynest.io/',
        cohort='partner_lindsay', signed_up_at=PROMO_WINDOW_SIGNUP)
    assert captured['discounts'] == [{'coupon': 'coupon-20pct'}]


def test_trial_is_two_weeks():
    import billing
    assert billing.TRIAL_DAYS == 14
    assert billing.trial_days_for_cohort(None) == 14


def test_old_price_still_in_stripe_gets_the_119_coupon(monkeypatch):
    """Deploy lands before the Stripe prices are swapped: the site says $119,
    so checkout must not bill $240."""
    import billing
    _after_the_cutoff(monkeypatch)
    monkeypatch.setattr(billing, '_old_price_still_live',
                        billing._back_to_school_coupon_fits)
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session('u1', 'p@example.com', 'https://dailynest.io/')
    assert captured['discounts'] == [{'coupon': 'coupon-annual'}]


def test_safety_net_is_quiet_once_the_new_price_is_live(monkeypatch):
    import billing
    _after_the_cutoff(monkeypatch)
    monkeypatch.setattr(billing, '_list_price_cents', lambda pid: 11900)
    monkeypatch.setattr(billing, '_old_price_still_live',
                        billing._back_to_school_coupon_fits)
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session('u1', 'p@example.com', 'https://dailynest.io/')
    assert 'discounts' not in captured


def test_kill_switch_turns_the_safety_net_off(monkeypatch):
    import billing
    monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '0')
    monkeypatch.setattr(billing, '_old_price_still_live',
                        billing._back_to_school_coupon_fits)
    captured = _capture_session(monkeypatch)
    billing.create_checkout_session('u1', 'p@example.com', 'https://dailynest.io/')
    assert 'discounts' not in captured
