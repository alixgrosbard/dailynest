"""
Tests for the household onboarding-gate fix (fix/delivery-onboarding-gate).

Root cause being guarded against: the digest scheduler gated the WHOLE
household on the PRIMARY user's `onboarding_complete` flag. But that flag is
only ever set by the /onboard/schedule POST. A user can be delivered a real
digest via a non-form path ('direct'/admin/code-test send) that never touches
the flag — so a provably-served user sat at onboarding_complete=0 and the
scheduler skipped them forever (the carraway.heather case, 2026-06 audit).

The fix introduces `Database.household_is_onboarded(household_id)`, which the
four scheduler gates now consult instead of the primary's flag alone. It
returns True when EITHER any active member is onboarded OR the household has
any prior digest_history row (a digest was provably sent).

These tests exercise the DB helper directly — they do NOT import `scheduler`
(which needs apscheduler, not installed in CI). The scheduler wiring is a
one-line substitution of this helper for the old primary-flag check.
"""

import pytest


class TestHouseholdIsOnboarded:
    def test_solo_onboarded_member_is_onboarded(self, temp_db):
        """The normal happy path: primary completed /onboard/schedule."""
        uid = temp_db.create_user("primary@example.com", "g-p", "Primary")
        temp_db.update_user(uid, onboarding_complete=1)
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        assert temp_db.household_is_onboarded(hh_id) is True

    def test_never_onboarded_no_send_is_not_onboarded(self, temp_db):
        """The genuine signup-stall (jhonpatterson): flag off, never any
        digest. Must NOT be scheduled — we don't spam users who never set up.
        """
        uid = temp_db.create_user("stalled@example.com", "g-s", "Stalled")
        # flag stays 0 (the create_user default); no digest_history rows
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        assert temp_db.household_is_onboarded(hh_id) is False

    def test_stale_flag_with_prior_send_is_onboarded(self, temp_db):
        """The carraway.heather case: onboarding_complete=0 (form POST never
        landed) but a digest was provably DELIVERED. A prior send is
        irrefutable proof the account is set up, so the household must be
        scheduled despite the stale flag.
        """
        uid = temp_db.create_user("heather@example.com", "g-h", "Heather")
        # NOTE: deliberately do NOT set onboarding_complete — it stays 0,
        # exactly like the live row.
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        # Sanity: still classified not-onboarded by the legacy flag-only view
        assert not temp_db.get_user(uid).get('onboarding_complete')
        # A real digest was sent at some point (user_id-keyed history row,
        # household_id NULL — the pre-multi-account shape).
        temp_db.log_digest(email_count=5, items_extracted=3,
                           content="<html>digest</html>", user_id=uid)
        assert temp_db.household_is_onboarded(hh_id) is True

    def test_household_keyed_history_counts(self, temp_db):
        """A digest_history row keyed by household_id (multi-account era)
        also proves the household is set up.
        """
        uid = temp_db.create_user("hh@example.com", "g-hh", "HH")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        assert temp_db.household_is_onboarded(hh_id) is False
        with temp_db._connection() as conn:
            conn.execute(
                "INSERT INTO digest_history (user_id, household_id, email_count, "
                "items_extracted, digest_content) VALUES (?, ?, ?, ?, ?)",
                (uid, hh_id, 2, 1, "<html>x</html>"),
            )
            conn.commit()
        assert temp_db.household_is_onboarded(hh_id) is True

    def test_partner_onboarded_behind_stale_primary_is_onboarded(self, temp_db):
        """A paired household where the PRIMARY's flag is stale (0) but the
        PARTNER onboarded. The legacy primary-only gate skipped the whole
        household — wrong. ANY onboarded member means the household is real.
        """
        primary = temp_db.create_user("p@example.com", "g-p", "P")
        partner = temp_db.create_user("q@example.com", "g-q", "Q")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(primary)['household_id']
        # Pair the partner into the primary's household
        temp_db.update_user(partner, household_id=hh_id, role='partner',
                            onboarding_complete=1)
        # Primary stays at the default flag value (0)
        assert not temp_db.get_user(primary).get('onboarding_complete')
        assert temp_db.household_is_onboarded(hh_id) is True

    def test_inactive_member_onboarding_does_not_count(self, temp_db):
        """An onboarded but INACTIVE (soft-deleted) member should not, on its
        own, keep an otherwise-empty household scheduled. fetch_active_users_
        for_household excludes is_active=0, so the flag check skips them.
        """
        uid = temp_db.create_user("gone@example.com", "g-g", "Gone")
        temp_db.update_user(uid, onboarding_complete=1, is_active=0)
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        # No active onboarded members and no digest_history → not onboarded.
        assert temp_db.household_is_onboarded(hh_id) is False

    def test_churned_member_with_prior_digest_is_not_rescheduled(self, temp_db):
        """Founder guard (2026-06-22): a CHURNED household (no active members)
        with a prior household-keyed digest must NOT be re-scheduled off old
        history. The prior-digest clause must respect is_active."""
        uid = temp_db.create_user("churned@example.com", "g-c", "Churned")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        with temp_db._connection() as conn:
            conn.execute(
                "INSERT INTO digest_history (user_id, household_id, email_count, "
                "items_extracted, digest_content) VALUES (?, ?, ?, ?, ?)",
                (uid, hh_id, 2, 1, "<html>x</html>"),
            )
            conn.commit()
        # Active member + prior digest -> onboarded (sanity).
        assert temp_db.household_is_onboarded(hh_id) is True
        # Now the member churns (is_active=0). Despite the prior digest, the
        # household has no active member and must NOT be re-scheduled.
        temp_db.update_user(uid, is_active=0)
        assert temp_db.household_is_onboarded(hh_id) is False

    def test_none_household_id_is_false(self, temp_db):
        assert temp_db.household_is_onboarded(None) is False
        assert temp_db.household_is_onboarded("") is False
