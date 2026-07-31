"""Where we TELL a customer to go to cancel or change her plan.

Founder, 2026-07-30: "It's all in Dashboard (not settings)." That is a fact
about the product, not a preference. On the live customer home (home_v4.html)
Billing is a row on the dashboard itself that POSTs straight to the Stripe
portal (url_for('billing_portal')), and Recipients / Arrives at / Senders sit
next to it. There is no settings page that owns cancellation, so "cancel
anytime from Settings" sent her looking for a screen that does not exist.

Scope note: this guards the words we use to DIRECT someone, not links. A real
<a href="/settings/..."> is untouched by this file, and several legitimately
remain.
"""
import os
import re

import pytest

ROOT = os.path.join(os.path.dirname(__file__), '..')

# The surfaces that talk about cancelling or switching a plan.
_SURFACES = [
    'templates/landing.html',
    'templates/billing/setup_required.html',
    'templates/onboard/schedule.html',
    'templates/onboard/start.html',
    'templates/pair.html',
    'templates/faq.html',
]

# "from Settings", "in Settings", "from your Settings page" ... as a
# destination for a billing action. Case-insensitive: the lowercase form is
# what shipped on the landing page.
_MISDIRECT = re.compile(
    r'(cancel|switch|manage|change)[^.<>]{0,40}\b(from|in)\s+(your\s+)?settings\b',
    re.IGNORECASE)


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


@pytest.mark.parametrize('surface', _SURFACES)
def test_no_surface_sends_a_customer_to_settings_to_cancel(surface):
    hits = _MISDIRECT.findall(_read(surface))
    assert hits == [], (
        f'{surface} tells a customer to cancel/switch from Settings. '
        f'Billing lives on the dashboard: {hits}')


@pytest.mark.parametrize('surface', _SURFACES)
def test_no_hardcoded_campaign_charge_date(surface):
    """A charge date baked into a pricing line is a promise that goes stale on
    a schedule. "$0 charged until June 9" sat on the landing page's closer for
    the whole summer after the May Mother's Day cohort. State a duration."""
    src = _read(surface)
    found = re.findall(
        r'(?:charged|charge|free)\s+(?:until|through|before)\s+'
        r'(January|February|March|April|May|June|July|August|September|'
        r'October|November|December)\s+\d', src, re.IGNORECASE)
    assert found == [], f'{surface} hardcodes a charge date: {found}'


class TestOnboardStartPromisesNothingItCannotKeep:
    """The kids step requires name, school and grade (see
    test_onboard_required_fields.py). The welcome screen immediately before it
    used to say the rest was optional and that kids could be added later."""

    def test_does_not_call_the_rest_optional(self):
        src = _read('templates/onboard/start.html').lower()
        assert 'the rest is optional' not in src
        assert 'you can add your kids and preferences later' not in src

    def test_does_not_claim_a_single_form(self):
        src = _read('templates/onboard/start.html').lower()
        assert 'one quick form' not in src


class TestBillingIsReachableFromTheDashboard:
    """The copy above is only true because of this. If the Billing row ever
    leaves home_v4, the copy has to change with it."""

    def test_home_v4_has_a_billing_row_posting_to_the_stripe_portal(self):
        src = _read('templates/home_v4.html')
        assert "url_for('billing_portal')" in src
        i = src.index("url_for('billing_portal')")
        assert 'Billing' in src[i:i + 400]
