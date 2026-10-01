"""Tests for the 2026-07-31 orphaned-household fix (bug found live in prod):

1. /admin/delete-user/<email> now reuses database.py:delete_user instead of
   its own hand-rolled, independently-stale deletion block — closing the
   gap that left `households.primary_user_id` pointing at a deleted user
   forever (6 such rows found live in prod).
2. /admin/repair-orphaned-households — the one-time, dry-run-first repair
   tool for the rows that already exist from before the fix.
3. scheduler.py's catch-up loop skips an orphaned household silently
   (belt-and-suspenders), instead of dispatching a doomed digest thread
   that fails and alerts every 30-minute reload.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from database import Database


# ------------------------------------------------------- admin_delete_user

class TestAdminDeleteUser:
    def test_requires_admin_key(self, client, app):
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        resp = client.get('/admin/delete-user/nobody@example.com?key=wrong')
        assert resp.status_code == 404

    def test_solo_household_user_cleans_up_household(self, client, app):
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        d = Database()
        uid = d.create_user('solo@example.com', 'g-solo', 'Solo')
        household_id = d.get_user(uid)['household_id']

        resp = client.get(
            f'/admin/delete-user/solo@example.com?key=test-admin-key&confirm=yes')
        assert resp.status_code == 200
        body = resp.get_json()
        assert body['status'] == 'deleted'

        assert d.get_user(uid) is None
        # Solo household is an empty container once the user is gone —
        # delete_user removes it outright (not the orphan class; nothing
        # left pointing at a dead user).
        assert d.fetch_household(household_id) is None

    def test_paired_primary_deletion_promotes_remaining_member(self, client, app):
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        d = Database()
        primary_id = d.create_user('primary@example.com', 'g-primary', 'Primary')
        household_id = d.get_user(primary_id)['household_id']
        partner_id = d.create_user('partner@example.com', 'g-partner', 'Partner')
        d.update_user(partner_id, household_id=household_id, role='partner')
        d.add_child(partner_id, name='Jack')

        resp = client.get(
            '/admin/delete-user/primary@example.com?key=test-admin-key&confirm=yes')
        assert resp.status_code == 200
        assert resp.get_json()['status'] == 'deleted'

        # The paired household survives with NO row pointing at a deleted
        # user — the exact bug class this closes.
        hh = d.fetch_household(household_id)
        assert hh is not None
        assert hh['primary_user_id'] == partner_id
        partner_row = d.get_user(partner_id)
        assert partner_row['role'] == 'primary'
        assert len(d.get_user_children(partner_id)) == 1

    def test_cancels_open_household_invite_sent_by_deleted_user(self, client, app):
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        d = Database()
        uid = d.create_user('inviter@example.com', 'g-inv', 'Inviter')
        household_id = d.get_user(uid)['household_id']
        invite = d.create_household_invite(household_id, uid,
                                           'friend@example.com', 'Friend')

        resp = client.get(
            '/admin/delete-user/inviter@example.com?key=test-admin-key&confirm=yes')
        assert resp.status_code == 200

        after = d.fetch_household_invite_by_token(invite['token'])
        import db_backend
        if db_backend.is_postgres():
            # inviter_user_id is an enforced FK: the invite cannot outlive
            # its inviter, so it is removed rather than left open.
            assert after is None or after['cancelled_at'] is not None
        else:
            assert after is not None
            assert after['cancelled_at'] is not None

    def test_unknown_email_404s(self, client, app):
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        resp = client.get(
            '/admin/delete-user/nobody@example.com?key=test-admin-key')
        assert resp.status_code == 404


# ---------------------------------------------- /admin/repair-orphaned-households

def _orphan_household(d, with_other_member=False):
    import db_backend
    if db_backend.is_postgres():
        # households.primary_user_id REFERENCES users(id) is enforced on
        # Postgres: an orphaned household cannot be created, so there is
        # nothing for the repair endpoint to find. SQLite-only scenario.
        pytest.skip('Postgres enforces households.primary_user_id')
    primary_id = d.create_user('deadprimary@example.com', 'g-dead', 'Dead')
    household_id = d.get_user(primary_id)['household_id']
    other_id = None
    if with_other_member:
        other_id = d.create_user('survivor@example.com', 'g-surv', 'Survivor')
        d.update_user(other_id, household_id=household_id, role='partner')
    with d._connection() as conn:
        conn.cursor().execute("DELETE FROM users WHERE id = ?", (primary_id,))
    return household_id, primary_id, other_id


class TestRepairOrphanedHouseholdsEndpoint:
    def test_requires_admin_key(self, client, app):
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        resp = client.get('/admin/repair-orphaned-households?key=wrong')
        assert resp.status_code == 404

    def test_dry_run_reports_solo_orphan_zero_writes(self, client, app):
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        d = Database()
        household_id, primary_id, _ = _orphan_household(d)

        resp = client.get('/admin/repair-orphaned-households?key=test-admin-key')
        assert resp.status_code == 200
        body = resp.get_json()
        assert body['execute'] is False
        assert body['orphaned_household_count'] == 1
        rec = body['households'][0]
        assert rec['household_id'] == household_id
        assert rec['primary_user_id'] == primary_id
        assert rec['other_members'] == []
        assert rec['planned_action'] == 'deactivate'

        # Zero writes: household row is untouched.
        hh = d.fetch_household(household_id)
        assert hh['primary_user_id'] == primary_id
        assert (hh['is_active'] is None) or (hh['is_active'] == 1)

    def test_dry_run_reports_paired_orphan_plans_promote(self, client, app):
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        d = Database()
        household_id, primary_id, other_id = _orphan_household(d, with_other_member=True)

        resp = client.get('/admin/repair-orphaned-households?key=test-admin-key')
        body = resp.get_json()
        rec = body['households'][0]
        assert [m['id'] for m in rec['other_members']] == [other_id]
        assert rec['planned_action'] == 'promote_member'

    def test_execute_deactivates_solo_orphan_never_hard_deletes(self, client, app):
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        d = Database()
        household_id, primary_id, _ = _orphan_household(d)

        resp = client.get(
            '/admin/repair-orphaned-households?key=test-admin-key&execute=1')
        assert resp.status_code == 200
        body = resp.get_json()
        assert body['execute'] is True
        assert body['repaired_count'] == 1
        assert body['results'][0] == {'household_id': household_id, 'action': 'deactivate'}

        hh = d.fetch_household(household_id)
        assert hh is not None, "must never hard-delete — repair must stay reversible"
        assert hh['is_active'] == 0

    def test_execute_promotes_remaining_member(self, client, app):
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        d = Database()
        household_id, primary_id, other_id = _orphan_household(d, with_other_member=True)

        resp = client.get(
            '/admin/repair-orphaned-households?key=test-admin-key&execute=1')
        body = resp.get_json()
        assert body['results'][0] == {
            'household_id': household_id, 'action': 'promote_member',
            'new_primary_user_id': other_id,
        }

        hh = d.fetch_household(household_id)
        assert hh['primary_user_id'] == other_id
        assert d.get_user(other_id)['role'] == 'primary'

    def test_healthy_household_never_touched(self, client, app):
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        d = Database()
        uid = d.create_user('healthy@example.com', 'g-healthy', 'Healthy')
        household_id = d.get_user(uid)['household_id']

        resp = client.get(
            '/admin/repair-orphaned-households?key=test-admin-key&execute=1')
        body = resp.get_json()
        assert body['repaired_count'] == 0

        hh = d.fetch_household(household_id)
        assert hh['primary_user_id'] == uid
        assert (hh['is_active'] is None) or (hh['is_active'] == 1)


# ---------------------------------------------------- scheduler defensive skip

def test_catchup_skips_orphaned_household_silently_no_dispatch():
    """Belt-and-suspenders: if primary_user_id doesn't resolve to a real
    user, catch-up skips the household with no digest_jobs row created (so
    no catch-up thread is ever dispatched, and — since the admin alert only
    fires from inside a dispatched run_digest_for_user call — no alert
    either), rather than repeatedly failing loud on every 30-minute reload."""
    pytest.importorskip('apscheduler')
    from scheduler import MultiUserScheduler

    class _FakeDB:
        def __init__(self):
            self.created_jobs = 0
            self.onboarded_called = False

        def get_user(self, uid):
            return None   # the deleted primary — the whole point of the test

        def household_is_onboarded(self, hh_id):
            self.onboarded_called = True
            return True

        def create_digest_job(self, uid, trigger_source='catch_up'):
            self.created_jobs += 1
            return 'job-x'

    fake = _FakeDB()
    s = MultiUserScheduler.__new__(MultiUserScheduler)
    s.db = fake

    households = [{'id': 'hh-orphan', 'primary_user_id': 'deleted-user-1'}]
    s._catch_up_missed_household_digests(households)

    assert fake.created_jobs == 0, "must never dispatch a catch-up thread for an orphan"
    assert fake.onboarded_called is False, "must skip BEFORE reaching later gates"


def test_run_household_digest_skips_orphaned_household_silently_no_dispatch():
    """Same guard, same class, the OTHER dispatch path: the daily APScheduler
    cron callback (_run_household_digest) has its own `if not primary_uid`
    check for a NULL primary, but until this fix nothing caught the sibling
    case — primary_uid SET but pointing at a deleted user. Without the guard
    this would sail past into get_subscription_status/create_digest_job and
    fail deep inside run_digest_for_household, firing a spurious admin
    alert on every scheduled fire. Mirrors
    test_catchup_skips_orphaned_household_silently_no_dispatch."""
    pytest.importorskip('apscheduler')
    from scheduler import MultiUserScheduler

    class _FakeDB:
        def __init__(self):
            self.created_jobs = 0

        def fetch_household(self, hh_id):
            return {'id': hh_id, 'primary_user_id': 'deleted-user-1',
                    'timezone': 'America/New_York'}

        def get_user(self, uid):
            return None   # the deleted primary — the whole point of the test

        def create_digest_job(self, uid, trigger_source='scheduled'):
            self.created_jobs += 1
            return 'job-x'

    fake = _FakeDB()
    s = MultiUserScheduler.__new__(MultiUserScheduler)
    s.db = fake

    s._run_household_digest('hh-orphan')

    assert fake.created_jobs == 0, "must never create a digest job for an orphan"


def test_catchup_skips_household_with_no_primary_id_at_all():
    """A household row with a NULL/blank primary_user_id (a different but
    adjacent malformed-row shape) is also skipped, not just the 'points at
    a deleted user' case."""
    pytest.importorskip('apscheduler')
    from scheduler import MultiUserScheduler

    class _FakeDB:
        def __init__(self):
            self.get_user_called = False

        def get_user(self, uid):
            self.get_user_called = True
            return {'id': uid, 'email': 'x@example.com'}

    fake = _FakeDB()
    s = MultiUserScheduler.__new__(MultiUserScheduler)
    s.db = fake

    households = [{'id': 'hh-no-primary', 'primary_user_id': None}]
    s._catch_up_missed_household_digests(households)

    assert fake.get_user_called is False
