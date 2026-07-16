"""Deepshikha incident 2026-07-15: self-serve account deletion never cancelled
the Stripe subscription, so a deleted customer kept getting charged with no
account left to map the charge to. Class rule pinned here: cancellation runs
BEFORE the user row is deleted, is household-aware, and fails open into
deletion with a founder alert.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import billing


def _make_user(temp_db, email='del@example.com', gid='g-del-1', sub_id=None):
    uid = temp_db.create_user(email, gid, 'Del')
    temp_db.update_user(uid, onboarding_complete=1, is_active=1)
    if sub_id:
        with temp_db._connection() as conn:
            conn.cursor().execute(
                "UPDATE users SET stripe_subscription_id = ? WHERE id = ?",
                (sub_id, uid))
            conn.commit()
    return uid


def test_solo_user_subscription_cancelled(temp_db, monkeypatch):
    uid = _make_user(temp_db, sub_id='sub_solo_123')
    cancelled = []
    monkeypatch.setattr(billing.stripe.Subscription, 'cancel',
                        staticmethod(lambda sid: cancelled.append(sid)))
    result = billing.cancel_subscription_on_account_delete(temp_db, uid)
    assert result['cancelled'] is True
    assert cancelled == ['sub_solo_123']


def test_no_subscription_is_a_clean_noop(temp_db, monkeypatch):
    uid = _make_user(temp_db, email='free@example.com', gid='g-del-2')
    monkeypatch.setattr(
        billing.stripe.Subscription, 'cancel',
        staticmethod(lambda sid: (_ for _ in ()).throw(AssertionError('must not call'))))
    result = billing.cancel_subscription_on_account_delete(temp_db, uid)
    assert result['cancelled'] is False
    assert result['reason'] == 'no subscription on file'


def test_paired_household_subscription_survives(temp_db, monkeypatch):
    """Deleting a partner must NOT cancel the household sub the other parent
    still uses; the founder gets a review alert instead."""
    primary = _make_user(temp_db, email='prim@example.com', gid='g-del-3')
    partner = _make_user(temp_db, email='part@example.com', gid='g-del-4')
    hh_id = temp_db.insert_household(primary, 'household', 'sub_house_1',
                                     'America/New_York', '07:00', 'daily', '')
    for u in (primary, partner):
        temp_db.update_user(u, household_id=hh_id)
    cancelled, alerts = [], []
    monkeypatch.setattr(billing.stripe.Subscription, 'cancel',
                        staticmethod(lambda sid: cancelled.append(sid)))
    import notifications
    monkeypatch.setattr(notifications, 'send_alert_email',
                        lambda subject, body, recipient=None: alerts.append(subject))
    result = billing.cancel_subscription_on_account_delete(temp_db, partner)
    assert result['cancelled'] is False
    assert cancelled == []
    assert 'another active member' in result['reason']
    assert alerts, 'founder must be alerted to review the tier'


def test_stripe_failure_fails_open_with_alert(temp_db, monkeypatch):
    uid = _make_user(temp_db, email='fail@example.com', gid='g-del-5',
                     sub_id='sub_fail_9')
    def _boom(sid):
        raise RuntimeError('stripe down')
    monkeypatch.setattr(billing.stripe.Subscription, 'cancel',
                        staticmethod(_boom))
    alerts = []
    import notifications
    monkeypatch.setattr(notifications, 'send_alert_email',
                        lambda subject, body, recipient=None: alerts.append(subject))
    result = billing.cancel_subscription_on_account_delete(temp_db, uid)
    assert result['cancelled'] is False
    assert 'stripe cancel failed' in result['reason']
    assert any('URGENT' in a for a in alerts)
