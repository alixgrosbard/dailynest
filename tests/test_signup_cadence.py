"""Cadence selection on the last onboarding screen.

Regression guard for the July 2026 finding that every visitor arriving from a
paid ad was committed to the $240 annual plan with no chance to choose monthly:
the landing toggle only rewrote the pricing-card button, and the choice lived
only in the Flask session, so it could also be lost before Stripe.
"""
import os
import re
import unittest

import billing

# Distinct sentinels, INSTALLED onto the module in setUp. Reading the real
# constants here (what this file did until 2026-07-30) made every assertion
# below vacuous: no Stripe env vars are set in a test run, so all four were ''
# and every `assertEqual(resolve(...), MONTHLY_IND)` was '' == ''. The file
# passed green through the entire life of the cadence bug it was written to
# catch. See tests/test_checkout_cadence_matrix.py for the primary guard.
ANNUAL_IND = 'price_TEST_ind_annual'
MONTHLY_IND = 'price_TEST_ind_monthly'
ANNUAL_HH = 'price_TEST_hh_annual'
MONTHLY_HH = 'price_TEST_hh_monthly'


class _PatchedPrices(unittest.TestCase):
    """Install the sentinels for the duration of each test."""

    def setUp(self):
        self._saved = (billing.STRIPE_PRICE_ID, billing.STRIPE_PRICE_ID_MONTHLY,
                       billing.STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID,
                       billing.STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID)
        billing.STRIPE_PRICE_ID = ANNUAL_IND
        billing.STRIPE_PRICE_ID_MONTHLY = MONTHLY_IND
        billing.STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID = ANNUAL_HH
        billing.STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID = MONTHLY_HH

    def tearDown(self):
        (billing.STRIPE_PRICE_ID, billing.STRIPE_PRICE_ID_MONTHLY,
         billing.STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID,
         billing.STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID) = self._saved


def resolve(form_cadence, session_plan=None, session_cadence=None):
    """Mirror of the cadence resolution in web_server.onboard_plan (the
    pricing screen -- split out of onboard_schedule 2026-08-03).

    A MIRROR, and therefore weak evidence: it can pass while the route it
    imitates is broken, which is what happened for the 2026-07-30 monthly bug.
    Kept for the input-sanitizing cases it covers cheaply. The route itself is
    driven for real in tests/test_checkout_cadence_matrix.py.
    """
    cadence = (form_cadence or '').strip().lower()
    if cadence not in ('monthly', 'annual'):
        cadence = session_cadence or 'annual'
    plan = session_plan
    if plan != 'household':
        plan = 'monthly' if cadence == 'monthly' else None
    return billing._resolve_price_id(plan, cadence)


class TestCadenceResolution(_PatchedPrices):
    def test_ad_visitor_can_choose_monthly(self):
        # The whole point: no session state, chose monthly on the form.
        self.assertEqual(resolve('monthly'), MONTHLY_IND)

    def test_ad_visitor_choosing_annual(self):
        self.assertEqual(resolve('annual'), ANNUAL_IND)

    def test_default_is_annual(self):
        self.assertEqual(resolve(''), ANNUAL_IND)

    def test_form_overrides_stale_monthly_session(self):
        # Picked Monthly on the landing page, switched to Annual at checkout.
        self.assertEqual(resolve('annual', 'monthly', 'monthly'), ANNUAL_IND)

    def test_form_overrides_stale_annual_session(self):
        self.assertEqual(resolve('monthly', None, 'annual'), MONTHLY_IND)

    def test_session_loss_does_not_downgrade_to_annual(self):
        # Safari ITP evicting the session must not silently rebill a
        # monthly chooser as annual; the value rides the form POST.
        self.assertEqual(resolve('monthly', None, None), MONTHLY_IND)

    def test_household_cadences_fold_onto_the_single_price(self):
        # HOUSEHOLD TIER RETIRED 2026-07-29. A stale ?plan=household link must
        # land on the individual price at the chosen cadence, never the
        # retired household rate. (This assertion said MONTHLY_HH/ANNUAL_HH
        # until 2026-07-30 and passed anyway, because every constant was ''.)
        self.assertEqual(resolve('monthly', 'household', 'monthly'), MONTHLY_IND)
        self.assertEqual(resolve('annual', 'household', 'annual'), ANNUAL_IND)

    def test_garbage_form_value_falls_back_not_crashes(self):
        self.assertEqual(resolve('../../etc/passwd', None, 'monthly'), MONTHLY_IND)
        self.assertEqual(resolve(None, None, None), ANNUAL_IND)


class TestPlanPageOffersTheChoice(unittest.TestCase):
    """The cadence radios moved off onboard/schedule.html onto
    onboard/plan.html in the 2026-08-03 two-screen split."""

    def setUp(self):
        with open('templates/onboard/plan.html') as f:
            self.html = f.read()

    def test_both_cadence_radios_present(self):
        self.assertIn('name="billing_cadence"', self.html)
        self.assertIn('value="monthly"', self.html)
        self.assertIn('value="annual"', self.html)

    def test_radios_are_inside_the_form_that_posts_to_checkout(self):
        form = self.html[self.html.index('<form'):self.html.index('</form>')]
        self.assertIn('billing_cadence', form,
                      "cadence must POST with the schedule form, not sit outside it")

    def test_prices_are_rendered_not_hardcoded(self):
        self.assertIn('{{ price_annual_monthly }}', self.html)
        self.assertIn('{{ price_monthly }}', self.html)

    def test_annual_total_is_not_shown_at_checkout(self):
        # Founder rule 2026-07-31: lead with the monthly figure, never
        # headline the annual total. This is the last screen before Stripe,
        # so it's the highest-stakes place for that rule to hold.
        self.assertNotIn('{{ price_annual_total }}', self.html)
        self.assertNotIn('$240', self.html)
        self.assertNotIn('$300', self.html)

    def test_no_emdashes(self):
        self.assertNotIn('—', self.html)
        self.assertNotIn('&mdash;', self.html)


class TestLandingCtasHonorToggle(unittest.TestCase):
    def setUp(self):
        with open('templates/landing.html') as f:
            self.html = f.read()

    def test_hero_and_nav_ctas_are_collected(self):
        self.assertIn('.lp-cta-btn, .lp-nav-cta', self.html,
                      "hero/nav CTAs must be rewritten by the pricing toggle")

    def test_toggle_applies_to_all_ctas(self):
        self.assertIn('applyPlanParams', self.html)
        self.assertIn('otherCtaBases', self.html)

    def test_cohort_param_preserved(self):
        # Mother's Day links carry ?cohort=...; the toggle must not eat it.
        self.assertIn("name !== 'plan' && name !== 'cadence'", self.html)


if __name__ == '__main__':
    unittest.main()
