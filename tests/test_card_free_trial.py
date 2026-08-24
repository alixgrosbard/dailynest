"""CARD_FREE_TRIAL_ENABLED (default OFF) — founder 2026-07-30: "Ok we can try
not requiring a credit card."

The contract: flag ON means onboarding ends at the schedule step with no
Stripe, the first digest fires, and the trial runs on users.trial_ends_at.
The entitlement gate (shipped dark 2026-07-29) is what stops digests when a
no-card trial lapses, which makes it a flip precondition, not an optional
extra.
"""
import os
import re

import pytest

ROOT = os.path.join(os.path.dirname(__file__), '..')


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding='utf-8') as fh:
        return fh.read()


class TestFlagDefaultsOff:
    def test_default_off(self, monkeypatch):
        monkeypatch.delenv('CARD_FREE_TRIAL_ENABLED', raising=False)
        import billing
        assert billing.card_free_trial_enabled() is False

    def test_reads_at_call_time(self, monkeypatch):
        import billing
        monkeypatch.setenv('CARD_FREE_TRIAL_ENABLED', '1')
        assert billing.card_free_trial_enabled() is True
        monkeypatch.setenv('CARD_FREE_TRIAL_ENABLED', '0')
        assert billing.card_free_trial_enabled() is False


# Anchor on the ROUTE's branch, not the first textual mention. The flag is now
# also read by the _inject_card_free context processor (which sits earlier in
# the file and drives the customer-facing copy), so `.index('card_free_trial_
# enabled()')` silently slid onto that instead and these tests started asserting
# about the wrong function. The `if card_free_trial_enabled()` condition is
# unique to the onboarding route (since 2026-08-21 the same branch also serves
# the trial_card_required no_card arm, so the condition continues `or trial_
# experiment.user_skips_card(user)` — anchor on the stable prefix).
_ROUTE_ANCHOR = 'if card_free_trial_enabled()'


class TestOnboardingBranch:
    def test_no_card_branch_exists_and_skips_stripe(self):
        src = _read('web_server.py')
        i = src.index(_ROUTE_ANCHOR)
        window = src[i:i + 2600]
        assert '_fire_first_digest_async' in window, \
            'the no-card path must still fire the first digest'
        assert "redirect(url_for('dashboard', first_digest='1'))" in window, \
            'the no-card path must land on the dashboard like billing_success does'
        # The Stripe call must come AFTER the branch, not inside it.
        assert 'create_checkout_session' not in window.split('return redirect')[0]

    def test_the_branch_also_serves_the_experiment_no_card_arm(self):
        """trial_card_required (2026-08-21): the no_card arm IS the card-free
        trial, scoped to half of new signups. One branch, not a second copy
        of the finalize that could drift."""
        src = _read('web_server.py')
        i = src.index(_ROUTE_ANCHOR)
        head = src[i:i + 120]
        assert 'trial_experiment.user_skips_card(user)' in head

    def test_the_branch_checks_the_entitlement_precondition(self):
        """With a no-card path on and the entitlement gate off, every no-card
        signup receives digests forever, free. The route must at least warn
        loudly per signup rather than leak silently."""
        src = _read('web_server.py')
        i = src.index(_ROUTE_ANCHOR)
        window = src[i:i + 2600]
        assert 'enforcement_enabled()' in window
        assert 'WARNING' in window

    def test_entitlement_treats_an_in_trial_no_card_user_as_entitled(self):
        """The gate must not cut off the trial it is guarding. The predicate's
        trial arm is what makes the whole design work."""
        import entitlement
        sql = entitlement.entitled_sql('u')
        assert 'trial_ends_at' in sql
        assert 'IS NOT NULL' in sql


class TestDashboardBanner:
    def test_banner_renders_from_trial_no_card_state(self):
        html = _read('templates/home_v4.html')
        assert '{% if trial_no_card %}' in html
        assert 'left in your free trial' in html
        assert "url_for('billing_setup_required')" in html

    def test_state_helper_returns_none_for_card_on_file(self):
        import web_server
        assert web_server._trial_no_card_state(
            {'stripe_subscription_id': 'sub_x',
             'trial_ends_at': '2099-01-01 00:00:00'}) is None

    def test_state_helper_returns_none_for_grandfathered(self):
        import web_server
        assert web_server._trial_no_card_state(
            {'grandfathered': 1, 'trial_ends_at': '2099-01-01 00:00:00'}) is None

    def test_state_helper_counts_days_for_a_no_card_trial(self):
        import web_server
        out = web_server._trial_no_card_state(
            {'trial_ends_at': '2099-01-01 00:00:00'})
        assert out and out['days_left'] > 0

    def test_state_helper_returns_none_when_the_trial_is_over(self):
        """The banner prevents; it does not nag the already-expired. That
        state belongs to the entitlement gate and a louder treatment."""
        import web_server
        assert web_server._trial_no_card_state(
            {'trial_ends_at': '2020-01-01 00:00:00'}) is None


class TestDay30WallCopy:
    """/billing/setup-required is the day-30 wall. The prevention
    banner hides an expired trial; this page must say it expired so
    she is not told to start a free month she already used."""

    def test_expired_clock_is_its_own_state(self):
        import web_server
        view = web_server._setup_required_trial_view(
            {'trial_ends_at': '2020-01-01 00:00:00'})
        assert view['state'] == 'expired'
        assert view['days_left'] == 0
        assert view['ends']

    def test_no_stamp_keeps_todays_copy(self):
        import web_server
        view = web_server._setup_required_trial_view({})
        assert view == {'state': 'none', 'days_left': 0, 'ends': ''}

    def test_bad_date_fails_to_todays_copy(self):
        import web_server
        view = web_server._setup_required_trial_view(
            {'trial_ends_at': 'not-a-date'})
        assert view['state'] == 'none'
