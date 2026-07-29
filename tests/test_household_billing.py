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

    def test_pairing_never_touches_stripe(self, temp_db, monkeypatch):
        """HOUSEHOLD TIER RETIRED 2026-07-29. Pairing a second parent used to
        move the subscription onto a more expensive price ($25/$28). It must
        now be free: no Stripe modification, no tier change."""
        uid = temp_db.create_user("a@example.com", "g-a", "A")
        with temp_db._connection() as conn:
            conn.execute("UPDATE users SET stripe_subscription_id = ? WHERE id = ?",
                         ('sub_paid_annual', uid))
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']

        called = []
        import billing
        monkeypatch.setattr(billing, "_stripe_subscription_modify",
                            lambda *a, **kw: called.append((a, kw)))
        monkeypatch.setattr(billing, "_resolve_current_cadence", lambda *a, **kw: 'annual')
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID", 'price_test_household_annual')
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID", 'price_test_household_monthly')

        billing.upgrade_to_household(hh_id, db=temp_db)
        assert called == [], 'pairing repriced a subscription; the tier is retired'
        assert temp_db.fetch_household(hh_id)['billing_tier'] == 'individual'

    def test_pairing_a_monthly_customer_is_also_free(self, temp_db, monkeypatch):
        uid = temp_db.create_user("m@example.com", "g-m", "M")
        with temp_db._connection() as conn:
            conn.execute("UPDATE users SET stripe_subscription_id = ? WHERE id = ?",
                         ('sub_paid_monthly', uid))
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']

        called = []
        import billing
        monkeypatch.setattr(billing, "_stripe_subscription_modify",
                            lambda *a, **kw: called.append((a, kw)))
        monkeypatch.setattr(billing, "_resolve_current_cadence", lambda *a, **kw: 'monthly')
        billing.upgrade_to_household(hh_id, db=temp_db)
        assert called == []

    def test_pairing_a_trial_user_does_not_crash_or_reprice(self, temp_db, monkeypatch):
        uid = temp_db.create_user("t@example.com", "g-t", "T")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        called = []
        import billing
        monkeypatch.setattr(billing, "_stripe_subscription_modify",
                            lambda *a, **kw: called.append((a, kw)))
        billing.upgrade_to_household(hh_id, db=temp_db)
        assert called == []
        assert temp_db.fetch_household(hh_id)['billing_tier'] == 'individual'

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
        """Defensive: pre-migration users (with no household_id) should still work.

        create_user now auto-creates a household, so the "no household" state
        only happens for legacy rows that pre-date the multi-account deploy.
        We strip the household state manually here to exercise that branch.
        """
        uid = temp_db.create_user("legacy@example.com", "g-legacy", "Legacy")
        with temp_db._connection() as conn:
            conn.execute(
                "UPDATE users SET stripe_subscription_id = ?, stripe_customer_id = ? WHERE id = ?",
                ('sub_legacy', 'cus_legacy', uid),
            )
            # Simulate the pre-migration stale state: clear the household row +
            # null out household_id / role on the user.
            conn.execute("DELETE FROM households")
            conn.execute("UPDATE users SET household_id = NULL, role = NULL WHERE id = ?", (uid,))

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

    def test_household_plan_folds_onto_the_single_price(self, monkeypatch):
        """A stale ?plan=household link, a bookmarked checkout, or the rollback
        page's tier toggle must never charge the retired household rate."""
        import billing
        monkeypatch.setattr(billing, 'STRIPE_PRICE_ID', 'price_single_annual')
        monkeypatch.setattr(billing, 'STRIPE_PRICE_ID_MONTHLY', 'price_single_monthly')
        monkeypatch.setattr(billing, 'STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID', 'price_hh_annual')
        monkeypatch.setattr(billing, 'STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID', 'price_hh_monthly')
        assert billing._resolve_price_id('household', None) == 'price_single_annual'
        assert billing._resolve_price_id('household', 'annual') == 'price_single_annual'
        # Cadence still honored: clearing plan alone would bill a monthly
        # chooser annually, the same class as the 2026-07-28 cadence bug.
        assert billing._resolve_price_id('household', 'monthly') == 'price_single_monthly'

    def test_household_falls_back_to_individual_annual_when_env_unset(self, monkeypatch):
        import billing
        monkeypatch.setattr(billing, "STRIPE_PRICE_ID", "price_ind_annual")
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID", "")
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID", "")
        # Misconfigured deploy: don't 500, fall back to known-good price
        assert billing._resolve_price_id(plan='household') == "price_ind_annual"


class TestAdminUnpair:
    def test_unpair_removes_partner_and_reverts_billing(self, client, app, monkeypatch):
        import os
        os.environ['ADMIN_KEY'] = 'test-admin-key'

        from database import Database
        d = Database()
        primary = d.create_user("p@example.com", "g-p", "P")
        with d._connection() as conn:
            conn.execute("UPDATE users SET stripe_subscription_id = ? WHERE id = ?",
                         ('sub_p', primary))
        d.backfill_households()
        hh_id = d.get_user(primary)['household_id']
        # Force the household into household tier (simulate a real paired state)
        with d._connection() as conn:
            conn.execute("UPDATE households SET billing_tier = 'household' WHERE id = ?", (hh_id,))
        partner = d.create_user("partner@example.com", "g-partner", "Partner")
        d.update_user(partner, household_id=hh_id, role='partner', is_active=1)

        # Stub the Stripe call so we don't hit real Stripe in the test
        import billing
        modify_calls = []
        monkeypatch.setattr(billing, "_stripe_subscription_modify",
                            lambda sub_id, price_id, proration_behavior=None: modify_calls.append(sub_id))
        monkeypatch.setattr(billing, "_resolve_current_cadence", lambda sub_id: 'annual')
        monkeypatch.setattr(billing, "STRIPE_PRICE_ID", "price_ind_annual")

        resp = client.post(f'/admin/household/unpair?key=test-admin-key&household_id={hh_id}')
        assert resp.status_code == 200

        partner_after = d.get_user(partner)
        assert partner_after['is_active'] == 0
        hh_after = d.fetch_household(hh_id)
        assert hh_after['billing_tier'] == 'individual'
        # Stripe sub modified to revert to the individual price
        assert modify_calls == ['sub_p']

    def test_unpair_requires_admin_key(self, client, app):
        import os
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        resp = client.post('/admin/household/unpair?key=wrong-key&household_id=anything')
        assert resp.status_code == 404


class TestAdminMerge:
    def test_merge_collapses_two_individual_households(self, client, app, monkeypatch):
        import os
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        from database import Database
        d = Database()
        winner = d.create_user("w@example.com", "g-w", "Winner")
        loser = d.create_user("l@example.com", "g-l", "Loser")
        with d._connection() as conn:
            conn.execute("UPDATE users SET stripe_subscription_id = 'sub_w' WHERE id = ?", (winner,))
            conn.execute("UPDATE users SET stripe_subscription_id = 'sub_l' WHERE id = ?", (loser,))
        d.backfill_households()

        # Stub Stripe so upgrade_to_household doesn't blow up
        import billing
        monkeypatch.setattr(billing, "_stripe_subscription_modify",
                            lambda *a, **kw: None)
        monkeypatch.setattr(billing, "_resolve_current_cadence", lambda sub_id: 'annual')
        monkeypatch.setattr(billing, "STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID", "price_hh_annual")

        resp = client.post(
            f'/admin/household/merge?key=test-admin-key'
            f'&winner_user_id={winner}&loser_user_id={loser}'
        )
        assert resp.status_code == 200

        winner_after = d.get_user(winner)
        loser_after = d.get_user(loser)
        winner_hh_id = winner_after['household_id']
        # Both users now share the winner's household
        assert loser_after['household_id'] == winner_hh_id
        assert loser_after['role'] == 'partner'
        # Loser's Stripe sub was nulled out (admin cancels it manually in Stripe)
        assert loser_after['stripe_subscription_id'] is None
        # HOUSEHOLD TIER RETIRED 2026-07-29: merging two accounts no longer
        # reprices anyone, so the winner keeps the tier it had. What the merge
        # must still do is collapse the two households, asserted above.
        hh = d.fetch_household(winner_hh_id)
        assert hh['billing_tier'] in ('individual', 'grandfathered')

    def test_merge_rejects_same_user(self, client, app):
        import os
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        resp = client.post(
            '/admin/household/merge?key=test-admin-key'
            '&winner_user_id=same&loser_user_id=same'
        )
        assert resp.status_code == 400
