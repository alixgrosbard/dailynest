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


def _connect_inbox(db, user_id):
    """Give a user a user_tokens row, i.e. a connected Gmail. Every user who
    exists today has one (OAuth was the first step of signup), so this is what
    'a real account' looks like — see the module docstring."""
    db.upsert_user_tokens(user_id, "access-tok", "refresh-tok")


class TestHouseholdIsOnboarded:
    def test_solo_onboarded_member_is_onboarded(self, temp_db):
        """The normal happy path: primary completed /onboard/schedule."""
        uid = temp_db.create_user("primary@example.com", "g-p", "Primary")
        temp_db.update_user(uid, onboarding_complete=1)
        _connect_inbox(temp_db, uid)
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
        _connect_inbox(temp_db, partner)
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
        # Tokens present, so this can only fail on the is_active check — the
        # thing this test is actually about.
        _connect_inbox(temp_db, uid)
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


class TestConnectedInboxHalf:
    """The tokens half of clause (a), added 2026-07-31 for email-first signup.

    Before this, `onboarding_complete = 1` was taken as proof an inbox existed,
    because OAuth was step one of signup and there was no way to reach the
    onboarding form without it. Once an account can be created at email-entry
    time, that stops being true, and a half-finished account would be scheduled,
    fail on missing tokens, and be misread as a re-auth episode.
    """

    def test_shape_of_every_user_who_exists_today_is_unchanged(self, temp_db):
        """Byte-identity pin. Everyone in production today reached
        onboarding_complete THROUGH OAuth, so they all have a user_tokens row
        and this change moves nothing for any of them.
        """
        shapes = [
            # (onboarding_complete, has_tokens, has_history) -> expected
            ((1, True, False), True),    # ordinary onboarded customer
            ((1, True, True), True),     # onboarded + has been sent digests
            ((0, True, True), True),     # stale flag, provably served
            ((0, True, False), False),   # connected but never onboarded
            ((0, False, False), False),  # signup stall
        ]
        for i, ((flag, tokens, history), expected) in enumerate(shapes):
            uid = temp_db.create_user(f"shape{i}@example.com", f"g-{i}", "S")
            temp_db.update_user(uid, onboarding_complete=flag)
            if tokens:
                _connect_inbox(temp_db, uid)
            if history:
                temp_db.log_digest(email_count=1, items_extracted=1,
                                   content="<html>x</html>", user_id=uid)
            temp_db.backfill_households()
            hh_id = temp_db.get_user(uid)['household_id']
            assert temp_db.household_is_onboarded(hh_id) is expected, (
                f"shape {(flag, tokens, history)} should be {expected}")

    def test_onboarded_without_inbox_is_not_scheduled(self, temp_db):
        """The new case this exists for: kids + schedule saved, Gmail never
        connected. Must NOT be scheduled."""
        uid = temp_db.create_user("halfway@example.com", "g-half", "Halfway")
        temp_db.update_user(uid, onboarding_complete=1)
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        assert temp_db.household_is_onboarded(hh_id) is False

    def test_revoked_customer_with_history_still_scheduled(self, temp_db):
        """The clause that must survive: a real customer whose tokens were
        DELETED (revoke / fix-account) keeps her schedule, so she hits the
        re-auth pause and gets the rescue email instead of silently
        disappearing from the scheduler."""
        uid = temp_db.create_user("real@example.com", "g-real", "Real")
        temp_db.update_user(uid, onboarding_complete=1)
        _connect_inbox(temp_db, uid)
        temp_db.log_digest(email_count=4, items_extracted=2,
                           content="<html>x</html>", user_id=uid)
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        assert temp_db.household_is_onboarded(hh_id) is True
        temp_db.delete_user_tokens(uid)
        assert temp_db.get_user_tokens(uid) is None
        assert temp_db.household_is_onboarded(hh_id) is True

    def test_dead_but_present_tokens_still_count(self, temp_db):
        """A revoked-at-Google token row is still a row. The predicate is
        'was an inbox ever connected', not 'do the tokens work' — deciding
        that is the pipeline's job, and it pauses rather than un-schedules."""
        uid = temp_db.create_user("dead@example.com", "g-dead", "Dead")
        temp_db.update_user(uid, onboarding_complete=1)
        _connect_inbox(temp_db, uid)
        temp_db.mark_reauth_required(uid)
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        assert temp_db.household_is_onboarded(hh_id) is True

    def test_either_member_of_a_pair_can_supply_the_inbox(self, temp_db):
        """The tokens check spans the household, same as the flag check: one
        onboarded member plus ANY member's connected inbox is enough."""
        primary = temp_db.create_user("pp@example.com", "g-pp", "PP")
        partner = temp_db.create_user("qq@example.com", "g-qq", "QQ")
        temp_db.update_user(primary, onboarding_complete=1)
        temp_db.backfill_households()
        hh_id = temp_db.get_user(primary)['household_id']
        temp_db.update_user(partner, household_id=hh_id, role='partner')
        assert temp_db.household_is_onboarded(hh_id) is False
        # Only the PARTNER connects an inbox. The household is now scannable.
        _connect_inbox(temp_db, partner)
        assert temp_db.household_is_onboarded(hh_id) is True
