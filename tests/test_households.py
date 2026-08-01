"""Tests for the household model (Phase 1: schema)."""

import sqlite3

import pytest


class TestHouseholdsTable:
    def test_create_household_inserts_row(self, temp_db):
        user_id = temp_db.create_user("solo@example.com", "g-solo", "Solo Parent")
        hh_id = temp_db.insert_household(
            primary_user_id=user_id,
            billing_tier='individual',
            stripe_subscription_id='sub_test_123',
            timezone='America/New_York',
            digest_time='07:00',
            digest_frequency='daily',
            digest_days='everyday',
        )
        assert hh_id is not None
        hh = temp_db.fetch_household(hh_id)
        assert hh['primary_user_id'] == user_id
        assert hh['billing_tier'] == 'individual'
        assert hh['stripe_subscription_id'] == 'sub_test_123'
        assert hh['digest_time'] == '07:00'
        assert hh['is_active'] == 1

    def test_fetch_household_returns_none_for_missing(self, temp_db):
        assert temp_db.fetch_household('no-such-id') is None

    def test_household_id_is_uuid_hex(self, temp_db):
        user_id = temp_db.create_user("a@b.com", "g-1", "A")
        hh_id = temp_db.insert_household(
            primary_user_id=user_id, billing_tier='individual',
            stripe_subscription_id=None, timezone='America/New_York',
            digest_time='07:00', digest_frequency='daily', digest_days='everyday',
        )
        assert len(hh_id) == 32
        assert all(c in '0123456789abcdef' for c in hh_id)
        # Lock in the nullable-stripe contract
        hh = temp_db.fetch_household(hh_id)
        assert hh['stripe_subscription_id'] is None


class TestHouseholdInvites:
    def _make_household(self, temp_db, email="primary@example.com"):
        user_id = temp_db.create_user(email, "g-" + email, "Primary")
        hh_id = temp_db.insert_household(
            primary_user_id=user_id, billing_tier='individual',
            stripe_subscription_id=None, timezone='America/New_York',
            digest_time='07:00', digest_frequency='daily', digest_days='everyday',
        )
        return user_id, hh_id

    def test_create_invite_returns_id_and_token(self, temp_db):
        user_id, hh_id = self._make_household(temp_db)
        invite = temp_db.create_household_invite(
            household_id=hh_id, inviter_user_id=user_id,
            partner_email="partner@example.com", partner_first_name="Jeff",
        )
        assert invite['id']
        assert invite['token']
        assert len(invite['token']) >= 32
        assert invite['household_id'] == hh_id
        assert invite['partner_email'] == "partner@example.com"
        assert invite['expires_at']
        assert invite['accepted_at'] is None
        assert invite['cancelled_at'] is None

    def test_fetch_invite_by_token(self, temp_db):
        user_id, hh_id = self._make_household(temp_db)
        invite = temp_db.create_household_invite(
            household_id=hh_id, inviter_user_id=user_id,
            partner_email="p@example.com", partner_first_name="P",
        )
        found = temp_db.fetch_household_invite_by_token(invite['token'])
        assert found is not None
        assert found['id'] == invite['id']

    def test_fetch_invite_by_token_returns_none_for_bad_token(self, temp_db):
        assert temp_db.fetch_household_invite_by_token("not-a-real-token") is None

    def test_creating_second_invite_cancels_first(self, temp_db):
        user_id, hh_id = self._make_household(temp_db)
        first = temp_db.create_household_invite(
            household_id=hh_id, inviter_user_id=user_id,
            partner_email="a@example.com", partner_first_name="A",
        )
        second = temp_db.create_household_invite(
            household_id=hh_id, inviter_user_id=user_id,
            partner_email="b@example.com", partner_first_name="B",
        )
        refreshed_first = temp_db.fetch_household_invite_by_token(first['token'])
        assert refreshed_first['cancelled_at'] is not None
        refreshed_second = temp_db.fetch_household_invite_by_token(second['token'])
        assert refreshed_second['cancelled_at'] is None

    def test_mark_invite_accepted(self, temp_db):
        user_id, hh_id = self._make_household(temp_db)
        invite = temp_db.create_household_invite(
            household_id=hh_id, inviter_user_id=user_id,
            partner_email="p@example.com", partner_first_name="P",
        )
        partner_user_id = temp_db.create_user("p@example.com", "g-p", "P")
        ok = temp_db.mark_household_invite_accepted(invite['id'], partner_user_id)
        assert ok is True
        refreshed = temp_db.fetch_household_invite_by_token(invite['token'])
        assert refreshed['accepted_at'] is not None
        assert refreshed['accepted_user_id'] == partner_user_id

    def test_mark_invite_accepted_returns_false_for_missing(self, temp_db):
        partner_user_id = "phantom-user"
        ok = temp_db.mark_household_invite_accepted("no-such-invite", partner_user_id)
        assert ok is False

    def test_mark_invite_accepted_refuses_cancelled_invite(self, temp_db):
        # Closes a race: a partner clicks an old invite link after the inviter
        # already sent a replacement (which cancels the prior). The old link
        # must NOT be redeemable.
        user_id, hh_id = self._make_household(temp_db)
        first = temp_db.create_household_invite(
            household_id=hh_id, inviter_user_id=user_id,
            partner_email="a@example.com", partner_first_name="A",
        )
        # Sending a second invite cancels the first
        temp_db.create_household_invite(
            household_id=hh_id, inviter_user_id=user_id,
            partner_email="b@example.com", partner_first_name="B",
        )
        partner_user_id = temp_db.create_user("partner@example.com", "g-pp", "PP")
        ok = temp_db.mark_household_invite_accepted(first['id'], partner_user_id)
        assert ok is False
        refreshed = temp_db.fetch_household_invite_by_token(first['token'])
        assert refreshed['accepted_at'] is None
        assert refreshed['accepted_user_id'] is None
        assert refreshed['cancelled_at'] is not None

    def test_creating_new_invite_cancels_all_prior_pending(self, temp_db):
        # Stress the cancel-prior semantic: 5 in a row, only the last is pending.
        user_id, hh_id = self._make_household(temp_db)
        invites = []
        for i in range(5):
            invites.append(temp_db.create_household_invite(
                household_id=hh_id, inviter_user_id=user_id,
                partner_email=f"p{i}@example.com", partner_first_name=f"P{i}",
            ))
        for prior in invites[:-1]:
            refreshed = temp_db.fetch_household_invite_by_token(prior['token'])
            assert refreshed['cancelled_at'] is not None, f"invite {prior['id']} should be cancelled"
        latest = temp_db.fetch_household_invite_by_token(invites[-1]['token'])
        assert latest['cancelled_at'] is None
        assert latest['accepted_at'] is None


class TestUserHouseholdColumns:
    def test_user_has_household_columns_after_init(self, temp_db):
        uid = temp_db.create_user("a@b.com", "g-1", "A")
        user = temp_db.get_user(uid)
        # Newly-created users start with NULL household_id (filled by migration or pair-accept)
        assert 'household_id' in user
        assert 'role' in user
        assert 'invited_by_user_id' in user
        assert 'invite_accepted_at' in user

    def test_update_user_can_set_household_id(self, temp_db):
        uid = temp_db.create_user("a@b.com", "g-1", "A")
        hh_id = temp_db.insert_household(
            primary_user_id=uid, billing_tier='individual',
            stripe_subscription_id=None, timezone='America/New_York',
            digest_time='07:00', digest_frequency='daily', digest_days='everyday',
        )
        temp_db.update_user(uid, household_id=hh_id, role='primary')
        user = temp_db.get_user(uid)
        assert user['household_id'] == hh_id
        assert user['role'] == 'primary'


class TestStateTableHouseholdColumn:
    STATE_TABLES = [
        'children', 'pending_events', 'action_items', 'digest_history',
        'digest_jobs', 'content_categories', 'watched_senders', 'child_history',
        'digest_recipients', 'digest_parents', 'item_assignments',
        'kid_profiles', 'extracted_entities', 'learned_senders',
    ]

    def test_all_state_tables_have_household_id_column(self, temp_db):
        import sqlite3 as _sqlite3
        with temp_db._connection() as conn:
            conn.row_factory = _sqlite3.Row
            for table in self.STATE_TABLES:
                cols = [row['name'] for row in conn.execute(f"PRAGMA table_info({table})")]
                assert 'household_id' in cols, f"{table} missing household_id"


class TestBackfill:
    def test_existing_users_get_one_person_households(self, temp_db):
        # Simulate pre-deploy users (no household_id) by creating users then
        # stripping the household state, so we can exercise backfill_households
        # the way it ran on the live deploy. New signups get households via
        # create_user (see TestCreateUserAutoCreatesHousehold) — this test
        # covers the backfill path that ran for everyone already in the DB.
        u1 = temp_db.create_user("alice@example.com", "g-alice", "Alice")
        u2 = temp_db.create_user("bob@example.com", "g-bob", "Bob")
        temp_db.update_user(u1, grandfathered=1)
        with temp_db._connection() as conn:
            conn.execute(
                "UPDATE users SET stripe_subscription_id = ? WHERE id = ?",
                ("sub_alice", u1),
            )
            conn.execute(
                "UPDATE users SET stripe_subscription_id = ? WHERE id = ?",
                ("sub_bob", u2),
            )
            # Wipe the auto-created households so backfill has work to do
            conn.execute("DELETE FROM households")
            conn.execute("UPDATE users SET household_id = NULL, role = NULL")

        # Run the backfill explicitly (it's also called from _init_db)
        temp_db.backfill_households()

        u1_after = temp_db.get_user(u1)
        u2_after = temp_db.get_user(u2)
        assert u1_after['household_id']
        assert u2_after['household_id']
        assert u1_after['household_id'] != u2_after['household_id']
        assert u1_after['role'] == 'primary'
        assert u2_after['role'] == 'primary'

        hh1 = temp_db.fetch_household(u1_after['household_id'])
        assert hh1['primary_user_id'] == u1
        assert hh1['billing_tier'] == 'grandfathered'
        assert hh1['stripe_subscription_id'] == 'sub_alice'

        hh2 = temp_db.fetch_household(u2_after['household_id'])
        assert hh2['billing_tier'] == 'individual'

    def test_backfill_is_idempotent(self, temp_db):
        uid = temp_db.create_user("a@b.com", "g-a", "A")
        temp_db.backfill_households()
        hh_id_first = temp_db.get_user(uid)['household_id']
        # Run again — household should not change
        temp_db.backfill_households()
        hh_id_second = temp_db.get_user(uid)['household_id']
        assert hh_id_first == hh_id_second

    def test_backfill_populates_state_table_household_ids(self, temp_db):
        uid = temp_db.create_user("c@d.com", "g-c", "C")
        temp_db.add_child(uid, name="Kiddo", school="ABC", class_identifier="1")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        # Verify the child row picked up the household_id
        with temp_db._connection() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT household_id FROM children WHERE user_id = ?", (uid,)
            ).fetchone()
            assert row['household_id'] == hh_id


class TestHouseholdQueries:
    def test_fetch_active_users_for_household_returns_one_for_solo(self, temp_db):
        uid = temp_db.create_user("solo@example.com", "g-s", "Solo")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        members = temp_db.fetch_active_users_for_household(hh_id)
        assert len(members) == 1
        assert members[0]['id'] == uid

    def test_fetch_active_users_for_household_excludes_inactive(self, temp_db):
        u1 = temp_db.create_user("active@example.com", "g-a", "A")
        u2 = temp_db.create_user("inactive@example.com", "g-i", "I")
        temp_db.backfill_households()
        # Force both into one household to simulate a pair
        hh_id = temp_db.get_user(u1)['household_id']
        temp_db.update_user(u2, household_id=hh_id, role='partner', is_active=0)
        members = temp_db.fetch_active_users_for_household(hh_id)
        ids = [m['id'] for m in members]
        assert u1 in ids
        assert u2 not in ids

    def test_fetch_household_recipients_returns_member_emails(self, temp_db):
        u1 = temp_db.create_user("a@example.com", "g-a", "A")
        u2 = temp_db.create_user("b@example.com", "g-b", "B")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(u1)['household_id']
        temp_db.update_user(u2, household_id=hh_id, role='partner')
        # Plus an existing digest_recipient on that household.
        # NOTE: real method on Database is add_recipient(user_id, email, name, ...)
        # not add_digest_recipient — column is `name`, not `display_name`.
        temp_db.add_recipient(u1, "grandma@example.com", "Grandma")
        # Re-run backfill so the new digest_recipient row picks up household_id
        temp_db.backfill_households()

        recipients = temp_db.fetch_household_recipients(hh_id)
        emails = sorted([r['email'] for r in recipients])
        assert "a@example.com" in emails
        assert "b@example.com" in emails
        assert "grandma@example.com" in emails
        # No duplicates
        assert len(emails) == len(set(emails))

    def test_fetch_household_recipients_excludes_inactive_recipients(self, temp_db):
        # Closes a bug where an unsubscribed/soft-deleted digest_recipients row
        # would still get household digests sent to it.
        uid = temp_db.create_user("primary@example.com", "g-p", "Primary")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        temp_db.add_recipient(uid, "active-grandma@example.com", "Active Grandma")
        temp_db.add_recipient(uid, "unsubbed@example.com", "Unsubbed")
        temp_db.backfill_households()
        # Soft-delete the second recipient (matches the existing unsubscribe pattern)
        with temp_db._connection() as conn:
            conn.execute(
                "UPDATE digest_recipients SET is_active = 0 WHERE email = ?",
                ("unsubbed@example.com",),
            )

        recipients = temp_db.fetch_household_recipients(hh_id)
        emails = [r['email'] for r in recipients]
        assert "active-grandma@example.com" in emails
        assert "unsubbed@example.com" not in emails


class TestSchedulerPerHousehold:
    """Scheduler iterates by household, not by user — one digest job per household.

    For 1-person households (everyone today, post-backfill), the new
    `digest_household_<id>` job replaces the legacy `digest_<user_id>` job
    and calls run_digest_for_household, which shortcuts internally to
    run_digest_for_user for solo households — byte-identical output.
    """

    def _make_fake_scheduler(self, monkeypatch, calls):
        import scheduler as scheduler_mod

        class _FakeScheduler:
            def __init__(self):
                self._jobs = {}
            def get_job(self, job_id): return self._jobs.get(job_id)
            def remove_job(self, job_id):
                calls.append(('remove_job', job_id))
                self._jobs.pop(job_id, None)
            def add_job(self, *a, **kw):
                jid = kw.get('id') or (a[0] if a else None)
                calls.append(('add_job', jid))
                self._jobs[jid] = object()
            def get_jobs(self): return list(self._jobs.values())
            def start(self): pass
            def shutdown(self, *a, **kw): pass

        fake = _FakeScheduler()
        monkeypatch.setattr(scheduler_mod, "BackgroundScheduler", lambda *a, **kw: fake)
        return scheduler_mod, fake

    def test_solo_household_schedules_one_household_job(self, temp_db, monkeypatch):
        uid = temp_db.create_user("primary@example.com", "g-p", "Primary")
        temp_db.update_user(uid, onboarding_complete=1)
        # A connected inbox, required alongside the flag by
        # household_is_onboarded since 2026-07-31 (email-first signup).
        temp_db.upsert_user_tokens(uid, "access-tok", "refresh-tok")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']

        calls = []
        scheduler_mod, _ = self._make_fake_scheduler(monkeypatch, calls)
        sched = scheduler_mod.MultiUserScheduler(db=temp_db)
        sched.update_household_schedule(hh_id)

        added = [jid for action, jid in calls if action == 'add_job']
        # Exactly one digest_household_<hh_id> job; no legacy per-user job
        assert f"digest_household_{hh_id}" in added
        assert not any(jid == f"digest_{uid}" for jid in added)

    def test_household_schedule_noop_for_missing_household(self, temp_db, monkeypatch):
        calls = []
        scheduler_mod, _ = self._make_fake_scheduler(monkeypatch, calls)
        sched = scheduler_mod.MultiUserScheduler(db=temp_db)
        sched.update_household_schedule("nonexistent-household-id")
        added = [jid for action, jid in calls if action == 'add_job']
        assert added == []

    def test_update_user_schedule_delegates_to_household(self, temp_db, monkeypatch):
        """The legacy entry point (called from web routes) resolves to household."""
        uid = temp_db.create_user("primary@example.com", "g-p", "Primary")
        temp_db.update_user(uid, onboarding_complete=1)
        temp_db.upsert_user_tokens(uid, "access-tok", "refresh-tok")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']

        calls = []
        scheduler_mod, _ = self._make_fake_scheduler(monkeypatch, calls)
        sched = scheduler_mod.MultiUserScheduler(db=temp_db)
        sched.update_user_schedule(uid)
        added = [jid for action, jid in calls if action == 'add_job']
        # Compat shim should schedule the household-level job, not a per-user one
        assert f"digest_household_{hh_id}" in added
        assert not any(jid == f"digest_{uid}" for jid in added)


class TestHouseholdMemberCount:
    def test_count_is_one_for_solo_household(self, temp_db):
        uid = temp_db.create_user("solo@example.com", "g-s", "Solo")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        assert temp_db.count_household_members(hh_id) == 1

    def test_count_is_two_after_pair(self, temp_db):
        u1 = temp_db.create_user("a@b.com", "g-a", "A")
        u2 = temp_db.create_user("c@d.com", "g-c", "C")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(u1)['household_id']
        temp_db.update_user(u2, household_id=hh_id, role='partner')
        assert temp_db.count_household_members(hh_id) == 2

    def test_count_excludes_inactive_members(self, temp_db):
        u1 = temp_db.create_user("a@b.com", "g-a", "A")
        u2 = temp_db.create_user("c@d.com", "g-c", "C")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(u1)['household_id']
        temp_db.update_user(u2, household_id=hh_id, role='partner', is_active=0)
        assert temp_db.count_household_members(hh_id) == 1

    def test_count_for_missing_household_is_zero(self, temp_db):
        assert temp_db.count_household_members("nonexistent-id") == 0


class TestCreateUserAutoCreatesHousehold:
    def test_new_user_gets_household_immediately(self, temp_db):
        # Don't call backfill_households — verify create_user itself does it
        uid = temp_db.create_user("newsignup@example.com", "g-new", "New Signup")
        user = temp_db.get_user(uid)
        assert user['household_id'] is not None
        assert user['role'] == 'primary'

        hh = temp_db.fetch_household(user['household_id'])
        assert hh is not None
        assert hh['primary_user_id'] == uid
        assert hh['billing_tier'] == 'individual'
        assert hh['is_active'] == 1

    def test_subsequent_users_get_distinct_households(self, temp_db):
        u1 = temp_db.create_user("a@example.com", "g-a", "A")
        u2 = temp_db.create_user("b@example.com", "g-b", "B")
        hh1 = temp_db.get_user(u1)['household_id']
        hh2 = temp_db.get_user(u2)['household_id']
        assert hh1 != hh2


class TestHouseholdScheduleSync:
    """The scheduler builds each household's digest cron from the HOUSEHOLD
    row, but onboarding/settings only write the per-user row. Without a sync,
    a primary's chosen timezone/time never reaches the cron and the digest
    fires at the household's stale 'America/New_York' default. (2026-05-29
    "6 AM instead of 7 AM" bug — Rachel Watkins, America/Chicago.)
    """

    def test_sync_copies_primary_timezone_to_household(self, temp_db):
        uid = temp_db.create_user("rachel@example.com", "g-rachel", "Rachel")
        # Reproduce the bug shape: onboarding writes the USER row only.
        temp_db.update_user(
            uid, timezone='America/Chicago', digest_time='07:00',
            digest_frequency='daily', digest_days='everyday',
            onboarding_complete=1,
        )
        hh_id = temp_db.get_user(uid)['household_id']
        # Pre-condition: household still stuck on the NY placeholder default.
        assert temp_db.fetch_household(hh_id)['timezone'] == 'America/New_York'

        synced = temp_db.sync_household_schedule_from_primary(uid)

        assert synced is True
        assert temp_db.fetch_household(hh_id)['timezone'] == 'America/Chicago'

    def test_sync_copies_all_schedule_fields(self, temp_db):
        uid = temp_db.create_user("pat@example.com", "g-pat", "Pat")
        temp_db.update_user(
            uid, timezone='America/Los_Angeles', digest_time='20:00',
            digest_frequency='weekly', digest_days='sun',
        )
        temp_db.sync_household_schedule_from_primary(uid)
        hh = temp_db.fetch_household(temp_db.get_user(uid)['household_id'])
        assert hh['timezone'] == 'America/Los_Angeles'
        assert hh['digest_time'] == '20:00'
        assert hh['digest_frequency'] == 'weekly'
        assert hh['digest_days'] == 'sun'

    def test_sync_noop_for_non_primary_member(self, temp_db):
        # A partner's record must not override the household schedule —
        # only the primary's schedule governs.
        primary = temp_db.create_user("primary@example.com", "g-p", "Primary")
        hh_id = temp_db.get_user(primary)['household_id']
        partner = temp_db.create_user("partner@example.com", "g-pt", "Partner")
        temp_db.update_user(
            partner, household_id=hh_id, role='partner',
            timezone='America/Los_Angeles',
        )

        synced = temp_db.sync_household_schedule_from_primary(partner)

        assert synced is False
        assert temp_db.fetch_household(hh_id)['timezone'] == 'America/New_York'

    def test_sync_returns_false_for_unknown_user(self, temp_db):
        assert temp_db.sync_household_schedule_from_primary("no-such-user") is False

    def test_backfill_repairs_existing_drift(self, temp_db):
        # Simulate an already-affected pre-fix signup: the user picked
        # Chicago but the household stayed on the NY default.
        uid = temp_db.create_user("drift@example.com", "g-drift", "Drift")
        hh_id = temp_db.get_user(uid)['household_id']
        with temp_db._connection() as conn:
            conn.execute(
                "UPDATE users SET timezone='America/Chicago', digest_time='08:30' WHERE id=?",
                (uid,),
            )
        assert temp_db.fetch_household(hh_id)['timezone'] == 'America/New_York'

        temp_db.backfill_household_schedules()

        hh = temp_db.fetch_household(hh_id)
        assert hh['timezone'] == 'America/Chicago'
        assert hh['digest_time'] == '08:30'

    def test_backfill_only_syncs_from_primary_not_partner(self, temp_db):
        primary = temp_db.create_user("ph@example.com", "g-ph", "PH")
        hh_id = temp_db.get_user(primary)['household_id']
        partner = temp_db.create_user("pt2@example.com", "g-pt2", "PT2")
        temp_db.update_user(partner, household_id=hh_id, role='partner')
        with temp_db._connection() as conn:
            # Primary wants Denver; partner's stray value must be ignored.
            conn.execute("UPDATE users SET timezone='America/Denver' WHERE id=?", (primary,))
            conn.execute("UPDATE users SET timezone='Asia/Tokyo' WHERE id=?", (partner,))

        temp_db.backfill_household_schedules()

        assert temp_db.fetch_household(hh_id)['timezone'] == 'America/Denver'

    def test_backfill_idempotent_on_synced_rows(self, temp_db):
        uid = temp_db.create_user("ok@example.com", "g-ok", "OK")
        temp_db.backfill_household_schedules()
        temp_db.backfill_household_schedules()
        hh = temp_db.fetch_household(temp_db.get_user(uid)['household_id'])
        assert hh['timezone'] == 'America/New_York'
