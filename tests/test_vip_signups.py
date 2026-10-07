"""VIP signups (2026-09-02): a named friend's signup never hits the
trial-card coin flip, and her promo code is applied at checkout even while
the public sale would otherwise hide the code box. Unset = byte-identical.
"""
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import billing
import trial_experiment
import vip_signups

VIP = 'Baron.Genna@gmail.com'


@pytest.fixture
def vip_env(monkeypatch):
    monkeypatch.setenv('VIP_SIGNUP_EMAILS', ' baron.genna@gmail.com , other@x.com')
    monkeypatch.setenv('VIP_PROMO_CODE', 'DAILYNEST-FRIENDS')
    monkeypatch.setenv('TRIAL_CARD_EXPERIMENT_ENABLED', '1')


@pytest.fixture
def plain_env(monkeypatch):
    monkeypatch.delenv('VIP_SIGNUP_EMAILS', raising=False)
    monkeypatch.delenv('VIP_PROMO_CODE', raising=False)
    monkeypatch.setenv('TRIAL_CARD_EXPERIMENT_ENABLED', '1')


class TestList:
    def test_case_and_whitespace_insensitive(self, vip_env):
        assert vip_signups.is_vip(VIP)
        assert vip_signups.is_vip('OTHER@X.COM')
        assert not vip_signups.is_vip('stranger@gmail.com')
        assert not vip_signups.is_vip('')
        assert not vip_signups.is_vip(None)

    def test_unset_means_nobody(self, plain_env):
        assert not vip_signups.is_vip(VIP)
        assert vip_signups.vip_scope() == 'off'
        assert vip_signups.vip_promo_scope() == 'unset'

    def test_scopes_when_set(self, vip_env):
        assert vip_signups.vip_scope() == 'named'
        assert vip_signups.vip_promo_scope() == 'set'


class TestExperimentExclusion:
    def _db(self, email):
        db = MagicMock()
        db.get_user.return_value = {'id': 'u1', 'email': email,
                                    'grandfathered': 0,
                                    'stripe_customer_id': None}
        db.assign_trial_card_arm.return_value = ('no_card', False)
        return db

    def test_vip_is_never_assigned_an_arm(self, vip_env):
        db = self._db(VIP)
        assert trial_experiment.assign_on_gmail_connect(db, 'u1') is None
        db.assign_trial_card_arm.assert_not_called()

    def test_stranger_still_assigned(self, vip_env):
        db = self._db('stranger@gmail.com')
        assert trial_experiment.assign_on_gmail_connect(db, 'u1') == 'no_card'
        db.assign_trial_card_arm.assert_called_once()

    def test_vip_never_predicted_to_skip_card(self, vip_env):
        # Even when the force-next burst has slots, a VIP meets the card.
        db = MagicMock()
        db.get_trial_force_remaining.return_value = 5
        user = {'id': 'u1', 'email': VIP}
        assert trial_experiment.will_skip_card(user, db) is False
        assert trial_experiment.will_skip_card(
            {'id': 'u1', 'email': 'stranger@gmail.com'}, db) is True

    def test_unset_list_changes_nothing(self, plain_env):
        db = self._db(VIP)
        assert trial_experiment.assign_on_gmail_connect(db, 'u1') == 'no_card'


class TestCheckout:
    def _run(self, monkeypatch, email, sale_on=True, promo_id='promo_123'):
        monkeypatch.setattr(billing, 'STRIPE_PRICE_ID', 'price_annual')
        monkeypatch.setattr(billing, 'STRIPE_PRICE_ID_MONTHLY', 'price_monthly')
        monkeypatch.setenv('BACK_TO_SCHOOL_PROMO_FORCE', '1' if sale_on else '0')
        # The sale coupon only rides on the old $240 list price.
        monkeypatch.setattr(billing, '_list_price_cents', lambda pid: 24000)
        captured = {}

        def _create(**kwargs):
            captured.update(kwargs)
            return MagicMock(url='https://checkout.test/s')
        with patch.object(billing.stripe.checkout.Session, 'create', side_effect=_create), \
             patch.object(billing, 'ensure_back_to_school_coupon', return_value='coupon_bts'), \
             patch.object(vip_signups, 'resolve_promotion_code_id', return_value=promo_id) as res:
            billing.create_checkout_session('u1', email, 'https://dailynest.io/')
        return captured, res

    def test_vip_gets_promo_code_applied_not_the_sale(self, vip_env, monkeypatch):
        kw, res = self._run(monkeypatch, VIP)
        assert kw['discounts'] == [{'promotion_code': 'promo_123'}]
        assert 'allow_promotion_codes' not in kw
        res.assert_called_once_with('DAILYNEST-FRIENDS')

    def test_vip_gets_the_box_when_code_cannot_resolve(self, vip_env, monkeypatch):
        kw, _ = self._run(monkeypatch, VIP, promo_id=None)
        assert kw.get('allow_promotion_codes') is True
        assert 'discounts' not in kw        # never the sale coupon for a VIP

    def test_stranger_still_gets_the_sale(self, vip_env, monkeypatch):
        kw, res = self._run(monkeypatch, 'stranger@gmail.com')
        assert kw['discounts'] == [{'coupon': 'coupon_bts'}]
        res.assert_not_called()

    def test_unset_is_byte_identical(self, plain_env, monkeypatch):
        kw, res = self._run(monkeypatch, VIP)
        assert kw['discounts'] == [{'coupon': 'coupon_bts'}]
        res.assert_not_called()
        kw, _ = self._run(monkeypatch, VIP, sale_on=False)
        assert kw.get('allow_promotion_codes') is True


class TestResolver:
    def test_missing_code_is_none(self, vip_env):
        fake = MagicMock(data=[])
        with patch('stripe.PromotionCode.list', return_value=fake):
            assert vip_signups.resolve_promotion_code_id('NOPE') is None

    def test_found_code_returns_id(self, vip_env):
        fake = MagicMock(data=[MagicMock(id='promo_abc')])
        with patch('stripe.PromotionCode.list', return_value=fake) as lst:
            assert vip_signups.resolve_promotion_code_id('DAILYNEST-FRIENDS') == 'promo_abc'
        lst.assert_called_once_with(code='DAILYNEST-FRIENDS', active=True, limit=1)

    def test_stripe_error_is_none_not_raise(self, vip_env):
        with patch('stripe.PromotionCode.list', side_effect=RuntimeError('down')):
            assert vip_signups.resolve_promotion_code_id('X') is None
        assert vip_signups.resolve_promotion_code_id('') is None
