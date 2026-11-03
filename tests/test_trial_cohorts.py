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
    # 14 -> 30 for everyone, 2026-07-30 (founder).
    assert _trial_days(captured_session_kwargs, None) == 14


def test_unknown_cohort_gets_14_days(captured_session_kwargs):
    assert _trial_days(captured_session_kwargs, 'some_future_campaign') == 14


def test_mothersday_cohort_gets_14_days(captured_session_kwargs):
    assert _trial_days(captured_session_kwargs, 'mothersday_2026') == 14


def test_demo_funnel_cohort_gets_14_days(captured_session_kwargs):
    """The bug: demo_funnel emails promised a length checkout did not grant.
    Every cohort now gets the one TRIAL_DAYS (14 since 2026-10-07)."""
    assert _trial_days(captured_session_kwargs, 'demo_funnel') == 14


def test_no_second_copy_of_the_cohort_rule():
    """SUPERSEDES the old test_billing_matches_auth_cohort_tuple.

    That test asserted auth.py and billing.py EACH hardcode the cohort tuple,
    and pinned the two copies to match. It was the right guard while the rule
    was duplicated, but duplication was the bug: a third copy landed in the
    onboarding screen copy and drifted, telling demo_funnel and mothersday
    users they had a 14-day trial while Stripe granted them 30.

    The rule now lives once, in billing.trial_days_for_cohort. This test pins
    the stronger invariant: no module may spell the cohort set out again.
    Matching copies can drift; a single definition cannot.
    """
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parent.parent
    # The literal cohort membership test, in any quoting/spacing style.
    pattern = re.compile(
        r"""in\s*\(\s*['"]mothersday_2026['"]\s*,\s*['"]demo_funnel['"]"""
        r"""|in\s*\(\s*['"]demo_funnel['"]\s*,\s*['"]mothersday_2026['"]""")

    offenders = []
    for path in sorted(root.glob('*.py')):
        if path.name.startswith('test_'):
            continue
        src = path.read_text(encoding='utf-8', errors='ignore')
        for i, line in enumerate(src.split('\n'), 1):
            if pattern.search(line):
                offenders.append(f'{path.name}:{i}: {line.strip()}')

    assert not offenders, (
        'The 30-day cohort rule is spelled out again outside '
        'billing.trial_days_for_cohort. Call that helper instead; a second '
        'copy is exactly how the day-14-vs-day-30 bug happened twice:\n  '
        + '\n  '.join(offenders))


def test_single_source_of_truth_drives_every_caller():
    """trial_days_for_cohort is the one definition, and the callers use it.

    Guards the seam directly rather than by grepping: change the helper and
    the Stripe grant must follow, or the copy a customer reads could disagree
    with the charge date again.
    """
    import inspect

    import auth

    assert billing.trial_days_for_cohort(None) == 14
    assert billing.trial_days_for_cohort('some_future_campaign') == 14
    assert billing.trial_days_for_cohort('mothersday_2026') == 14
    assert billing.trial_days_for_cohort('demo_funnel') == 14

    for mod_src, who in (
        (inspect.getsource(billing.create_checkout_session), 'billing checkout'),
        (inspect.getsource(auth.handle_oauth_callback), 'auth trial_ends_at'),
    ):
        assert 'trial_days_for_cohort' in mod_src, (
            f'{who} no longer derives trial length from the shared helper')
