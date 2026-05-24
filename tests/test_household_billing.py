"""Tests for the household billing transition (Phase 4)."""

import pytest


class TestUpgradeToHousehold:
    def test_grandfathered_household_skips_stripe_call(self, temp_db, monkeypatch):
        uid = temp_db.create_user("g@example.com", "g-g", "G")
        temp_db.update_user(uid, grandfathered=1)
        # Use raw SQL to set the stripe_subscription_id since update_user
        # doesn't allow that field (see prior tasks' notes)
        with temp_db._connection() as conn:
            conn.execute("UPDATE users SET stripe_subscription_id = ? WHERE id = ?",
                         ('sub_g', uid))
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']

        called = []
        import billing
        monkeypatch.setattr(billing, "_stripe_subscription_modify",
                            lambda *a, **kw: called.append((a, kw)))
        monkeypatch.setattr(billing, "_resolve_current_cadence",
                            lambda *a, **kw: 'annual')
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID", 'price_test_annual')

        billing.upgrade_to_household(hh_id, db=temp_db)
        assert called == []  # Stripe never touched
        # billing_tier preserved for grandfathered
        hh = temp_db.fetch_household(hh_id)
        assert hh['billing_tier'] == 'grandfathered'

    def test_non_grandfathered_annual_household_modifies_stripe_with_proration(self, temp_db, monkeypatch):
        uid = temp_db.create_user("paid@example.com", "g-p", "Paid")
        with temp_db._connection() as conn:
            conn.execute("UPDATE users SET stripe_subscription_id = ? WHERE id = ?",
                         ('sub_paid_annual', uid))
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']

        called = []
        import billing
        monkeypatch.setattr(billing, "_stripe_subscription_modify",
                            lambda sub_id, price_id, proration_behavior=None: called.append((sub_id, price_id, proration_behavior)))
        monkeypatch.setattr(billing, "_resolve_current_cadence",
                            lambda sub_id: 'annual')
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID", 'price_test_household_annual')

        billing.upgrade_to_household(hh_id, db=temp_db)
        assert len(called) == 1
        sub_id, price_id, proration = called[0]
        assert sub_id == 'sub_paid_annual'
        assert price_id == 'price_test_household_annual'
        assert proration == 'create_prorations'
        hh = temp_db.fetch_household(hh_id)
        assert hh['billing_tier'] == 'household'

    def test_non_grandfathered_monthly_household_modifies_stripe_no_proration(self, temp_db, monkeypatch):
        uid = temp_db.create_user("paid@example.com", "g-p", "Paid")
        with temp_db._connection() as conn:
            conn.execute("UPDATE users SET stripe_subscription_id = ? WHERE id = ?",
                         ('sub_paid_monthly', uid))
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']

        called = []
        import billing
        monkeypatch.setattr(billing, "_stripe_subscription_modify",
                            lambda sub_id, price_id, proration_behavior=None: called.append((sub_id, price_id, proration_behavior)))
        monkeypatch.setattr(billing, "_resolve_current_cadence",
                            lambda sub_id: 'monthly')
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID", 'price_test_household_monthly')

        billing.upgrade_to_household(hh_id, db=temp_db)
        assert len(called) == 1
        sub_id, price_id, proration = called[0]
        assert price_id == 'price_test_household_monthly'
        assert proration == 'none'

    def test_household_without_stripe_sub_does_not_crash(self, temp_db, monkeypatch):
        """Trial user (no Stripe sub yet) — tier flips but Stripe untouched."""
        uid = temp_db.create_user("trial@example.com", "g-t", "Trial")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        # No stripe_subscription_id

        called = []
        import billing
        monkeypatch.setattr(billing, "_stripe_subscription_modify",
                            lambda *a, **kw: called.append(a))

        billing.upgrade_to_household(hh_id, db=temp_db)
        assert called == []
        # Tier still flipped
        hh = temp_db.fetch_household(hh_id)
        assert hh['billing_tier'] == 'household'

    def test_missing_household_is_noop(self, temp_db, monkeypatch):
        """If the household_id doesn't exist (shouldn't normally happen post-migration),
        the function returns silently without touching Stripe."""
        called = []
        import billing
        monkeypatch.setattr(billing, "_stripe_subscription_modify",
                            lambda *a, **kw: called.append(a))
        billing.upgrade_to_household("nonexistent-household-id", db=temp_db)
        assert called == []
