"""Regression: cohort trial lengths in Stripe checkout must match what the
marketing funnels promise (and what auth.py grants as trial_ends_at).

The demo_funnel emails promise "30 days free." Until 2026-07-16,
billing.create_checkout_session granted 30 days only to mothersday_2026 and
silently gave demo_funnel signups 14 — a broken promise discovered in the
Meta ads post-mortem.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

import billing


@pytest.fixture
def captured_session_kwargs(monkeypatch):
    captured = {}

    def fake_create(**kwargs):
        captured.update(kwargs)

        class _S:
            url = 'https://checkout.stripe.test/session'

        return _S()

    monkeypatch.setattr(billing.stripe.checkout.Session, 'create', fake_create)
    return captured


def _trial_days(captured, cohort):
    billing.create_checkout_session(
        'user-1', 'test@example.com', 'https://dailynest.io/', cohort=cohort)
    return captured['subscription_data']['trial_period_days']


def test_default_cohort_gets_14_days(captured_session_kwargs):
    assert _trial_days(captured_session_kwargs, None) == 14


def test_unknown_cohort_gets_14_days(captured_session_kwargs):
    assert _trial_days(captured_session_kwargs, 'some_future_campaign') == 14


def test_mothersday_cohort_gets_30_days(captured_session_kwargs):
    assert _trial_days(captured_session_kwargs, 'mothersday_2026') == 30


def test_demo_funnel_cohort_gets_30_days(captured_session_kwargs):
    """The bug: demo_funnel emails promise 30 days; checkout must honor it."""
    assert _trial_days(captured_session_kwargs, 'demo_funnel') == 30


def test_billing_matches_auth_cohort_tuple():
    """auth.py and billing.py each hardcode the 30-day cohort set. If one
    is edited without the other, promise and charge date drift apart again.
    This pins the billing side to the exact set auth.py uses."""
    import inspect
    import auth
    auth_src = inspect.getsource(auth.handle_oauth_callback)
    assert "('mothersday_2026', 'demo_funnel')" in auth_src, (
        "auth.py's 30-day cohort tuple changed; update billing.py's "
        "create_checkout_session to match and fix this test's expectation")
    billing_src = inspect.getsource(billing.create_checkout_session)
    assert "('mothersday_2026', 'demo_funnel')" in billing_src
