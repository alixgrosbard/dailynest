"""A paid customer given free months is not on a trial.

Stripe has no "extend a paid plan" switch: support pushes the next renewal
later with trial_end, and Stripe then reports the subscription as 'trialing'.
2026-09-24: a paid annual customer got six free months after two missed
letters and immediately read as "Trial (530d left)" on the admin dashboard.

get_subscription_status now asks Stripe whether this subscription ever took
real money. If it did, the status is 'active', marked as a paid extension,
with the next charge date in her own timezone. A real trial (only a $0
opening invoice) keeps its trial label, and an unreadable answer keeps the
old label rather than calling a trial paid.
"""
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

import billing


RENEW_TS = int(datetime(2028, 3, 8, 16, 0, tzinfo=timezone.utc).timestamp())


class _FakeDB:
    def __init__(self, user):
        self._user = user

    def get_user(self, _uid):
        return self._user


def _user(**over):
    u = {
        'id': 'u1',
        'email': 'parent@example.com',
        'stripe_customer_id': 'cus_1',
        'stripe_subscription_id': 'sub_1',
        'trial_ends_at': None,
        'grandfathered': 0,
        'timezone': 'America/Los_Angeles',
    }
    u.update(over)
    return u


def _sub(status='trialing', trial_end=RENEW_TS):
    return SimpleNamespace(status=status, trial_end=trial_end,
                           current_period_end=trial_end)


@pytest.fixture
def wire(monkeypatch):
    def _wire(user, sub, invoices=None, invoice_error=None):
        monkeypatch.setattr(billing, 'Database', lambda: _FakeDB(user))
        monkeypatch.setattr(billing.stripe.Subscription, 'retrieve',
                            lambda _sid: sub)
        calls = []

        def _list(**kw):
            calls.append(kw)
            if invoice_error:
                raise invoice_error
            return {'data': invoices or []}

        monkeypatch.setattr(billing.stripe.Invoice, 'list', _list)
        return calls
    return _wire


def test_paid_customer_with_free_months_reads_as_paid(wire):
    wire(_user(), _sub(), invoices=[{'amount_paid': 0}, {'amount_paid': 24000}])
    out = billing.get_subscription_status('u1')
    assert out['status'] == 'active'
    assert out['paid_extension'] is True
    # 16:00 UTC is 9am Pacific the same day.
    assert out['renews_on'] == 'March 08, 2028'
    assert 'days_left' not in out
    assert 'trial_end' not in out


def test_real_trial_keeps_its_trial_label(wire):
    # Card-arm checkout: the only invoice is the $0 opening one.
    wire(_user(), _sub(), invoices=[{'amount_paid': 0}])
    out = billing.get_subscription_status('u1')
    assert out['status'] == 'trialing'
    assert 'paid_extension' not in out
    assert 'days_left' in out


def test_unreadable_invoices_keep_the_old_label(wire):
    wire(_user(), _sub(), invoice_error=RuntimeError('stripe down'))
    out = billing.get_subscription_status('u1')
    assert out['status'] == 'trialing'
    assert 'paid_extension' not in out


def test_active_subscription_makes_no_extra_stripe_call(wire):
    calls = wire(_user(), _sub(status='active'))
    out = billing.get_subscription_status('u1')
    assert out['status'] == 'active'
    assert 'paid_extension' not in out
    assert calls == []


def test_only_this_subscriptions_paid_invoices_are_asked_for(wire):
    calls = wire(_user(), _sub(), invoices=[{'amount_paid': 24000}])
    billing.get_subscription_status('u1')
    assert calls and calls[0]['subscription'] == 'sub_1'
    assert calls[0]['status'] == 'paid'


def test_renewal_date_uses_her_timezone_not_utc(wire):
    # 02:00 UTC on March 9 is still March 8 in Los Angeles.
    ts = int(datetime(2028, 3, 9, 2, 0, tzinfo=timezone.utc).timestamp())
    wire(_user(), _sub(trial_end=ts), invoices=[{'amount_paid': 24000}])
    assert billing.get_subscription_status('u1')['renews_on'] == 'March 08, 2028'


def test_acquisition_feed_says_paid(wire):
    import web_server
    wire(_user(), _sub(), invoices=[{'amount_paid': 24000}])
    out = billing.get_subscription_status('u1')
    assert web_server._acquisition_status_label(out, _user()) == 'paid'
