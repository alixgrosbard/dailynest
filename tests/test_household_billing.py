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


class TestSubscriptionCancellationDeactivatesHousehold:
    def test_primary_cancel_deactivates_both_household_members(self, temp_db, monkeypatch):
        # Create primary + partner sharing one household
        primary_uid = temp_db.create_user("p@example.com", "g-p", "P")
        with temp_db._connection() as conn:
            conn.execute(
                "UPDATE users SET stripe_subscription_id = ?, stripe_customer_id = ? WHERE id = ?",
                ('sub_p', 'cus_p', primary_uid),
            )
        temp_db.backfill_households()
        hh_id = temp_db.get_user(primary_uid)['household_id']
        partner_uid = temp_db.create_user("partner@example.com", "g-partner", "Partner")
        temp_db.update_user(partner_uid, household_id=hh_id, role='partner', is_active=1)

        # Patch Database() inside the webhook handler to return our temp_db
        import billing
        monkeypatch.setattr(billing, "Database", lambda: temp_db)

        # Simulate the webhook payload shape Stripe sends
        billing._on_subscription_cancelled({'customer': 'cus_p', 'id': 'sub_p'})

        primary_after = temp_db.get_user(primary_uid)
        partner_after = temp_db.get_user(partner_uid)
        assert primary_after['is_active'] == 0
        assert partner_after['is_active'] == 0
        hh_after = temp_db.fetch_household(hh_id)
        assert hh_after['is_active'] == 0
        # Existing stripe_subscription_id clear behavior is preserved
        assert primary_after['stripe_subscription_id'] is None

    def test_cancel_for_user_without_household_doesnt_crash(self, temp_db, monkeypatch):
        """Defensive: pre-migration users (with no household_id) should still work."""
        uid = temp_db.create_user("legacy@example.com", "g-legacy", "Legacy")
        with temp_db._connection() as conn:
            conn.execute(
                "UPDATE users SET stripe_subscription_id = ?, stripe_customer_id = ? WHERE id = ?",
                ('sub_legacy', 'cus_legacy', uid),
            )
        # Do NOT call backfill_households — simulate a stale row with no household_id
        # (paranoid case; backfill runs on every _init_db so this shouldn't happen in prod)

        import billing
        monkeypatch.setattr(billing, "Database", lambda: temp_db)

        # Should not raise
        billing._on_subscription_cancelled({'customer': 'cus_legacy', 'id': 'sub_legacy'})

        user_after = temp_db.get_user(uid)
        assert user_after['stripe_subscription_id'] is None
        # is_active untouched because there's no household to deactivate
        assert user_after['is_active'] == 1

    def test_cancel_for_unknown_customer_id_is_noop(self, temp_db, monkeypatch):
        import billing
        monkeypatch.setattr(billing, "Database", lambda: temp_db)
        # Should not raise; just logs
        billing._on_subscription_cancelled({'customer': 'cus_does_not_exist'})


class TestCheckoutPriceResolver:
    """billing._resolve_price_id with the new household + cadence matrix."""

    def test_individual_annual_default(self, monkeypatch):
        import billing
        monkeypatch.setattr(billing, "STRIPE_PRICE_ID", "price_ind_annual")
        monkeypatch.setattr(billing, "STRIPE_PRICE_ID_MONTHLY", "price_ind_monthly")
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID", "price_hh_annual")
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID", "price_hh_monthly")
        assert billing._resolve_price_id() == "price_ind_annual"
        assert billing._resolve_price_id(plan='annual') == "price_ind_annual"

    def test_individual_monthly(self, monkeypatch):
        import billing
        monkeypatch.setattr(billing, "STRIPE_PRICE_ID", "price_ind_annual")
        monkeypatch.setattr(billing, "STRIPE_PRICE_ID_MONTHLY", "price_ind_monthly")
        assert billing._resolve_price_id(plan='monthly') == "price_ind_monthly"

    def test_household_annual(self, monkeypatch):
        import billing
        monkeypatch.setattr(billing, "STRIPE_PRICE_ID", "price_ind_annual")
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID", "price_hh_annual")
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID", "price_hh_monthly")
        assert billing._resolve_price_id(plan='household') == "price_hh_annual"
        assert billing._resolve_price_id(plan='household', cadence='annual') == "price_hh_annual"

    def test_household_monthly(self, monkeypatch):
        import billing
        monkeypatch.setattr(billing, "STRIPE_PRICE_ID", "price_ind_annual")
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID", "price_hh_annual")
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID", "price_hh_monthly")
        assert billing._resolve_price_id(plan='household', cadence='monthly') == "price_hh_monthly"

    def test_household_falls_back_to_individual_annual_when_env_unset(self, monkeypatch):
        import billing
        monkeypatch.setattr(billing, "STRIPE_PRICE_ID", "price_ind_annual")
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID", "")
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID", "")
        # Misconfigured deploy: don't 500, fall back to known-good price
        assert billing._resolve_price_id(plan='household') == "price_ind_annual"
