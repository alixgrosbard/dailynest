"""Tests for the 2026-08-03 delete_user completeness fix (bug found live in
prod): database.py:delete_user's user_id_tables list covered 18 of the ~90
tables with a genuine user-reference column, leaving real orphan rows behind
after every account deletion (20 stale user_tokens rows, 6 stale households
rows, and freshly-reproduced digest_quality_events + digest_parents orphans
from a live /admin/delete-user run were all found in prod the same night).

Three things are pinned here:

1. A schema-introspection guard so this can't silently drift again: every
   table with a literal `user_id` column must be either in
   Database.USER_ID_CLEANUP_TABLES or in the small, explicitly-named set of
   tables handled specially (non-blind delete, e.g. because a `kind` value
   must survive deletion). A new table added later with neither trips this
   test immediately instead of waiting for the next manual audit.
2. delete_user() actually removes/nulls rows across a representative sample
   of every table this pass added, including the non-standard-column cases
   (referrals, sms_pending_confirms, admin_actions, demo_funnel_leads,
   users.invited_by_user_id) and the one deliberate exception
   (digest_quality_events preserves 'deletion_reason' /
   'retention_offer_accepted' rows — see tests/test_deletion_flow.py).
3. The existing household special-case behavior (solo delete / paired
   promote) is unchanged, plus the new /admin/cleanup-orphaned-user-refs
   backfill tool: dry-run reports accurately with zero writes, execute
   removes exactly the orphaned rows and leaves real users' data alone.
"""
import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from database import Database


# Tables that have a literal `user_id` column but are DELIBERATELY handled
# outside the blind USER_ID_CLEANUP_TABLES sweep in delete_user():
#   - referrals doesn't actually have a plain `user_id` column (it's
#     referrer_user_id/referred_user_id), so it never appears in the
#     introspection scan below — not listed here.
#   - sms_pending_confirms: TWO user columns (user_id, owner_uid); handled
#     with its own OR-delete.
#   - digest_quality_events: shared multi-purpose log; two `kind` values are
#     deliberately preserved past account deletion (deletion_flow.py).
_SPECIALLY_HANDLED_USER_ID_TABLES = frozenset({
    'sms_pending_confirms',
    'digest_quality_events',
})


# Tables with a user_id column that SQLite creates lazily (the module that owns
# them runs CREATE TABLE IF NOT EXISTS on first use), so this guard never saw
# them on SQLite, but the Alembic schema has them from day one. delete_user()
# does not sweep them on EITHER backend today. Neither has a foreign key, so
# nothing is refused; the rows just outlive the account. Whether QA findings
# and Business Report reviews should leave with the account is a retention
# call, not a Postgres fix: decide it, then move them into
# Database.USER_ID_CLEANUP_TABLES and delete this set.
_KNOWN_UNSWEPT_LAZY_TABLES = frozenset({
    'qa_findings',
    'business_report_quality_reviews',
})


def _tables_with_user_id_column(db) -> set:
    import db_backend
    with db._connection() as conn:
        cur = conn.cursor()
        if db_backend.is_postgres():
            cur.execute(
                "SELECT table_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND column_name = 'user_id'")
            return {r[0] for r in cur.fetchall()} - _KNOWN_UNSWEPT_LAZY_TABLES
        tables = [r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        found = set()
        for t in tables:
            cols = [r[1] for r in cur.execute(f"PRAGMA table_info({t})").fetchall()]
            if 'user_id' in cols:
                found.add(t)
    return found


# ------------------------------------------------------------ drift guard

def test_every_user_id_table_is_covered_or_explicitly_special(temp_db):
    """The regression this whole fix targets: a table with a `user_id`
    column must be swept by delete_user() one way or another. Fails loudly
    the moment a new table is added with neither."""
    present = _tables_with_user_id_column(temp_db)
    covered = set(Database.USER_ID_CLEANUP_TABLES) | _SPECIALLY_HANDLED_USER_ID_TABLES
    uncovered = present - covered
    assert uncovered == set(), (
        f"Tables with a user_id column not covered by delete_user(): {uncovered}. "
        "Add them to Database.USER_ID_CLEANUP_TABLES (or, if they need "
        "non-blind handling, to delete_user() explicitly and to "
        "_SPECIALLY_HANDLED_USER_ID_TABLES in this test)."
    )


def test_cleanup_tables_list_has_no_stale_entries(temp_db):
    """The inverse check: everything in USER_ID_CLEANUP_TABLES actually has
    a user_id column on the current schema (catches a rename/drop of a
    tracked table going unnoticed)."""
    present = _tables_with_user_id_column(temp_db)
    for table in Database.USER_ID_CLEANUP_TABLES:
        if table in Database.HISTORICAL_USER_ID_CLEANUP_TABLES:
            continue
        assert table in present, f"{table} is in USER_ID_CLEANUP_TABLES but has no user_id column"


def test_delete_user_removes_only_own_briefing_change_rows(temp_db):
    removed = temp_db.create_user('schedule-removed@example.test',
                                  'g-schedule-removed', 'Removed')
    kept = temp_db.create_user('schedule-kept@example.test',
                               'g-schedule-kept', 'Kept')
    with temp_db._connection() as conn:
        for uid, suffix in ((removed, 'removed'), (kept, 'kept')):
            conn.execute('''INSERT INTO briefing_schedule_changes
                (change_id,user_id,event_id,field,old_value,new_value,
                 source_email_id,source_timestamp,evidence_quote,accepted_at)
                VALUES (?,?,?,'start_time','old','new','mail','clock','quote','now')''',
                         ('change-' + suffix, uid, 'event-' + suffix))
            conn.execute('''INSERT INTO briefing_change_claims
                (change_id,user_id,owner_id,claimed_at) VALUES (?,?,?,'now')''',
                         ('claim-' + suffix, uid, 'owner-' + suffix))
    assert temp_db.delete_user(removed)
    with temp_db._connection() as conn:
        assert conn.execute(
            'SELECT user_id FROM briefing_schedule_changes').fetchall() == [(kept,)]
        assert conn.execute(
            'SELECT user_id FROM briefing_change_claims').fetchall() == [(kept,)]


# ------------------------------------------------------- delete_user sweep

def _insert(conn, sql, params=()):
    conn.cursor().execute(sql, params)


def test_deleting_pilot_removes_decisions_targets_and_state_only_for_that_user(temp_db):
    removed = temp_db.create_user('removed@example.test', 'g-removed', 'Removed')
    kept = temp_db.create_user('kept@example.test', 'g-kept', 'Kept')
    with temp_db._connection() as conn:
        for uid in (removed, kept):
            conn.execute(
                "INSERT INTO parent_item_decisions "
                "(decision_id,user_id,item_kind,item_id,title_normalized) "
                "VALUES (?,?,'event',?,'practice')", (uid, uid, uid))
            conn.execute(
                "INSERT INTO parent_decision_targets (decision_id,item_kind,item_id) "
                "VALUES (?,'event',?)", (uid, uid))
            conn.execute(
                "INSERT INTO briefing_item_state "
                "(user_id,item_kind,item_id,source_email_id,source_timestamp,provenance_json) "
                "VALUES (?,'event',?,'source','2026-09-09','{}')", (uid, uid))
    assert temp_db.delete_user(removed)
    with temp_db._connection() as conn:
        for table in ('parent_item_decisions', 'briefing_item_state'):
            assert [row[0] for row in conn.execute(
                f'SELECT user_id FROM {table}').fetchall()] == [kept]
        assert [row[0] for row in conn.execute(
            'SELECT decision_id FROM parent_decision_targets').fetchall()] == [kept]


class TestDeleteUserSweepsEveryNewTable:
    """One user, one row inserted (by hand, via raw SQL) into every table
    this pass added to the cleanup list, plus the non-standard-column
    special cases. delete_user() must leave zero rows referencing the
    deleted user_id anywhere, except the one deliberately-preserved
    digest_quality_events kind."""

    def _seed(self, temp_db, uid):
        # create_user() opens its own connection — must happen BEFORE we
        # open the long-lived raw connection below, or SQLite's
        # single-writer lock deadlocks the two.
        other_uid = temp_db.create_user('other-ref@example.com', 'g-other-ref', 'Other')
        with temp_db._connection() as conn:
            now = 'CURRENT_TIMESTAMP'
            # Representative sample of the standard user_id_tables added
            # 2026-08-03 (not exhaustive of all 35 — that would be a lot of
            # near-duplicate inserts for no extra signal; the drift-guard
            # test above already proves the LIST is complete, so this test
            # only needs to prove the SWEEP mechanism works).
            _insert(conn, "INSERT INTO blocked_senders (user_id, sender_email) VALUES (?, ?)",
                    (uid, 'spam@example.com'))
            _insert(conn, "INSERT INTO blocked_domains (user_id, domain) VALUES (?, ?)",
                    (uid, 'spam.example.com'))
            _insert(conn, "INSERT INTO pdf_retry_queue (user_id, gmail_id) VALUES (?, ?)",
                    (uid, 'gmail-1'))
            _insert(conn, "INSERT INTO camp_backfill_queue (user_id, gmail_id) VALUES (?, ?)",
                    (uid, 'gmail-2'))
            _insert(conn, "INSERT INTO discovery_telemetry (id, user_id, path) VALUES (?, ?, ?)",
                    (str(uuid.uuid4()), uid, 'test-path'))
            _insert(conn, "INSERT INTO email_events (resend_event_id, event_type, user_id) VALUES (?, ?, ?)",
                    (str(uuid.uuid4()), 'delivered', uid))
            _insert(conn, "INSERT INTO affordance_clicks (user_id, item_kind, item_id, affordance) VALUES (?, ?, ?, ?)",
                    (uid, 'event', 'ev-1', 'dismiss'))
            _insert(conn, "INSERT INTO claude_calls (caller, model, user_id) VALUES (?, ?, ?)",
                    ('test', 'test-model', uid))
            _insert(conn, "INSERT INTO digest_parents (parent_id, user_id, display_name, kind) VALUES (?, ?, ?, ?)",
                    (str(uuid.uuid4()), uid, 'Test Parent', 'owner'))
            _insert(conn, "INSERT INTO item_assignments (item_id, item_kind, user_id) VALUES (?, ?, ?)",
                    ('item-1', 'event', uid))
            _insert(conn, "INSERT INTO onboarding_step_events (user_id, step) VALUES (?, ?)",
                    (uid, 'children'))
            _insert(conn, "INSERT INTO dismiss_signals (user_id, item_kind, item_id) VALUES (?, ?, ?)",
                    (uid, 'event', 'ev-1'))
            _insert(conn, "INSERT INTO editor_actions (user_id, action) VALUES (?, ?)",
                    (uid, 'edit'))
            _insert(conn, "INSERT INTO attribution_corrections (user_id, item_id, item_kind, field_changed) VALUES (?, ?, ?, ?)",
                    (uid, 'item-1', 'event', 'child_name'))
            _insert(conn, "INSERT INTO classification_outcomes (user_id, source_email_id, classifier_decision) VALUES (?, ?, ?)",
                    (uid, 'email-1', 'kept'))
            _insert(conn, "INSERT INTO sender_kid_bindings (user_id, domain, kid_name) VALUES (?, ?, ?)",
                    (uid, 'school.example.com', 'Jack'))
            _insert(conn, "INSERT INTO sender_kid_signals (user_id, sender_domain, email_id, signal_kind, signal_value) VALUES (?, ?, ?, ?, ?)",
                    (uid, 'school.example.com', 'email-1', 'kid_name', 'Jack'))
            _insert(conn, "INSERT INTO family_ledger (user_id, org_key, evidence_kind) VALUES (?, ?, ?)",
                    (uid, 'org-1', 'payment'))
            _insert(conn, "INSERT INTO learned_patterns (user_id, feature_type, feature_value) VALUES (?, ?, ?)",
                    (uid, 'sender', 'test@example.com'))
            _insert(conn, "INSERT INTO lup_aggregator_runs (run_id, user_id) VALUES (?, ?)",
                    ('run-1', uid))
            _insert(conn, "INSERT INTO engagement_events (user_id, item_kind, item_id, event_type) VALUES (?, ?, ?, ?)",
                    (uid, 'event', 'ev-1', 'assigned'))
            _insert(conn, "INSERT INTO filtered_items (user_id, item_kind, item_id) VALUES (?, ?, ?)",
                    (uid, 'event', 'ev-1'))
            _insert(conn, "INSERT INTO radar_items (item_id, user_id, kind, title) VALUES (?, ?, ?, ?)",
                    ('radar-1', uid, 'dated', 'Test item'))
            _insert(conn, "INSERT INTO observations (obs_id, user_id) VALUES (?, ?)",
                    ('obs-1', uid))
            _insert(conn, "INSERT INTO capture_log (log_id, user_id, verdict) VALUES (?, ?, ?)",
                    ('log-1', uid, 'captured'))
            _insert(conn, "INSERT INTO detected_camps (user_id, domain) VALUES (?, ?)",
                    (uid, 'camp.example.com'))
            _insert(conn, "INSERT INTO radar_run_snapshots (snapshot_id, user_id) VALUES (?, ?)",
                    ('snap-1', uid))
            _insert(conn, "INSERT INTO held_digests (user_id) VALUES (?)", (uid,))
            _insert(conn, "INSERT INTO event_entities (entity_id, user_id, entity_kind) VALUES (?, ?, ?)",
                    ('ent-1', uid, 'event'))
            _insert(conn, "INSERT INTO entity_links (entity_id, user_id, item_kind, item_id) VALUES (?, ?, ?, ?)",
                    ('ent-1', uid, 'event', 'ev-1'))
            _insert(conn, "INSERT INTO sms_optouts (phone, user_id) VALUES (?, ?)",
                    ('+15550001111', uid))
            _insert(conn, "INSERT INTO sms_moments (user_id, local_date, purpose) VALUES (?, ?, ?)",
                    (uid, '2026-08-03', 'right_moment'))
            _insert(conn, "INSERT INTO connect_tokens (user_id, token_hash) VALUES (?, ?)",
                    (uid, 'hash-1'))
            _insert(conn, "INSERT INTO judge_shadow_results (input_hash, user_id) VALUES (?, ?)",
                    ('hash-1', uid))

            # Non-standard-column special cases.
            _insert(conn, "INSERT INTO referrals (id, referrer_user_id, referred_user_id) VALUES (?, ?, ?)",
                    (str(uuid.uuid4()), uid, other_uid))
            _insert(conn, "INSERT INTO sms_pending_confirms (message_sid, user_id, owner_uid, payload) VALUES (?, ?, ?, ?)",
                    ('sid-as-user', other_uid, uid, '{}'))
            _insert(conn, "INSERT INTO sms_pending_confirms (message_sid, user_id, owner_uid, payload) VALUES (?, ?, ?, ?)",
                    ('sid-as-owner', uid, other_uid, '{}'))
            _insert(conn, "INSERT INTO admin_actions (target_user_id, action_type) VALUES (?, ?)",
                    (uid, 'hide_item'))
            _insert(conn, "INSERT INTO demo_funnel_leads (email, converted_user_id) VALUES (?, ?)",
                    ('lead@example.com', uid))
            # digest_quality_events: one preserved kind, one ordinary kind.
            _insert(conn, "INSERT INTO digest_quality_events (user_id, kind, detail) VALUES (?, ?, ?)",
                    (uid, 'deletion_reason', '{"reason": "too_expensive"}'))
            _insert(conn, "INSERT INTO digest_quality_events (user_id, kind, detail) VALUES (?, ?, ?)",
                    (uid, 'held', 'some quality event'))
            conn.commit()
        return other_uid

    def test_delete_user_leaves_zero_orphan_rows_and_preserves_deletion_reason(self, temp_db):
        uid = temp_db.create_user('sweep@example.com', 'g-sweep', 'Sweep')
        other_uid = self._seed(temp_db, uid)

        deleted = temp_db.delete_user(uid)
        assert deleted is True

        with temp_db._connection() as conn:
            cur = conn.cursor()

            for table in [
                'blocked_senders', 'blocked_domains', 'pdf_retry_queue',
                'camp_backfill_queue', 'discovery_telemetry', 'email_events',
                'affordance_clicks', 'claude_calls', 'digest_parents',
                'item_assignments', 'onboarding_step_events', 'dismiss_signals',
                'editor_actions', 'attribution_corrections',
                'classification_outcomes', 'sender_kid_bindings',
                'sender_kid_signals', 'family_ledger', 'learned_patterns',
                'lup_aggregator_runs', 'engagement_events', 'filtered_items',
                'radar_items', 'observations', 'capture_log', 'detected_camps',
                'radar_run_snapshots', 'held_digests', 'event_entities',
                'entity_links', 'sms_optouts', 'sms_moments', 'connect_tokens',
                'judge_shadow_results',
            ]:
                row = cur.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", (uid,)).fetchone()
                assert row[0] == 0, f"{table} still has a row for the deleted user"

            # referrals — dual column.
            row = cur.execute(
                "SELECT COUNT(*) FROM referrals WHERE referrer_user_id = ? OR referred_user_id = ?",
                (uid, uid)).fetchone()
            assert row[0] == 0

            # sms_pending_confirms — dual column, both directions.
            row = cur.execute(
                "SELECT COUNT(*) FROM sms_pending_confirms WHERE user_id = ? OR owner_uid = ?",
                (uid, uid)).fetchone()
            assert row[0] == 0

            # admin_actions — target_user_id.
            row = cur.execute(
                "SELECT COUNT(*) FROM admin_actions WHERE target_user_id = ?", (uid,)).fetchone()
            assert row[0] == 0

            # demo_funnel_leads — the lead row SURVIVES, only the FK is nulled.
            lead = cur.execute(
                "SELECT converted_user_id FROM demo_funnel_leads WHERE email = ?",
                ('lead@example.com',)).fetchone()
            assert lead is not None, "the lead row itself must not be deleted"
            assert lead[0] is None

            # digest_quality_events — the ORDINARY kind is gone...
            row = cur.execute(
                "SELECT COUNT(*) FROM digest_quality_events WHERE user_id = ? AND kind = 'held'",
                (uid,)).fetchone()
            assert row[0] == 0
            # ...but the deletion-reason row SURVIVES (deletion_flow.py's
            # whole point — see tests/test_deletion_flow.py).
            row = cur.execute(
                "SELECT COUNT(*) FROM digest_quality_events WHERE user_id = ? AND kind = 'deletion_reason'",
                (uid,)).fetchone()
            assert row[0] == 1

            # The OTHER user (unaffected referral/sms_pending_confirms
            # counterpart) still exists and is untouched.
            assert temp_db.get_user(other_uid) is not None

    def test_delete_user_nulls_self_referencing_invited_by_user_id(self, temp_db):
        """A surviving invited partner's invited_by_user_id must not dangle
        once the inviter is deleted."""
        inviter_id = temp_db.create_user('inviter2@example.com', 'g-inv2', 'Inviter')
        partner_id = temp_db.create_user('partner2@example.com', 'g-part2', 'Partner')
        temp_db.update_user(partner_id, invited_by_user_id=inviter_id)

        temp_db.delete_user(inviter_id)

        partner = temp_db.get_user(partner_id)
        assert partner is not None
        assert partner['invited_by_user_id'] is None


# --------------------------------------------------- household regression

class TestHouseholdBehaviorUnchanged:
    def test_solo_delete_removes_household(self, temp_db):
        uid = temp_db.create_user('solo2@example.com', 'g-solo2', 'Solo')
        household_id = temp_db.get_user(uid)['household_id']
        temp_db.delete_user(uid)
        assert temp_db.fetch_household(household_id) is None

    def test_paired_delete_promotes_partner(self, temp_db):
        primary_id = temp_db.create_user('primary3@example.com', 'g-pri3', 'Primary')
        household_id = temp_db.get_user(primary_id)['household_id']
        partner_id = temp_db.create_user('partner3@example.com', 'g-part3', 'Partner')
        temp_db.update_user(partner_id, household_id=household_id, role='partner')

        temp_db.delete_user(primary_id)

        hh = temp_db.fetch_household(household_id)
        assert hh is not None
        assert hh['primary_user_id'] == partner_id
        assert temp_db.get_user(partner_id)['role'] == 'primary'


# --------------------------------------- /admin/cleanup-orphaned-user-refs

def _make_orphan_rows(temp_db):
    """Create a user, seed a row in a couple of cleanup-list tables, then
    delete the `users` row DIRECTLY (bypassing delete_user) to simulate the
    exact prod state this tool repairs: rows left behind by the OLD,
    incomplete delete_user."""
    import db_backend
    if db_backend.is_postgres():
        # Postgres enforces blocked_senders.user_id -> users(id) (and the
        # other user_id foreign keys), so a row left behind by a deleted user
        # cannot exist. This tool repairs a SQLite-only state.
        pytest.skip('Postgres foreign keys make orphaned user rows impossible')
    uid = temp_db.create_user('ghost@example.com', 'g-ghost', 'Ghost')
    with temp_db._connection() as conn:
        c = conn.cursor()
        c.execute("INSERT INTO blocked_senders (user_id, sender_email) VALUES (?, ?)",
                  (uid, 'spam@example.com'))
        c.execute("INSERT INTO admin_actions (target_user_id, action_type) VALUES (?, ?)",
                  (uid, 'hide_item'))
        c.execute("INSERT INTO digest_quality_events (user_id, kind, detail) VALUES (?, ?, ?)",
                  (uid, 'held', 'quality event'))
        c.execute("INSERT INTO digest_quality_events (user_id, kind, detail) VALUES (?, ?, ?)",
                  (uid, 'deletion_reason', '{"reason": "too_expensive"}'))
        c.execute("DELETE FROM users WHERE id = ?", (uid,))
        conn.commit()
    return uid


class TestCleanupOrphanedUserRefsEndpoint:
    def test_requires_admin_key(self, client, app):
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        resp = client.get('/admin/cleanup-orphaned-user-refs?key=wrong')
        assert resp.status_code == 404

    def test_dry_run_reports_without_deleting(self, client, app):
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        d = Database()
        uid = _make_orphan_rows(d)

        resp = client.get('/admin/cleanup-orphaned-user-refs?key=test-admin-key')
        assert resp.status_code == 200
        body = resp.get_json()
        assert body['execute'] is False
        assert body['tables']['blocked_senders']['count'] == 1
        assert body['tables']['admin_actions']['count'] == 1
        # digest_quality_events: only the ORDINARY kind counts as orphaned —
        # the deletion_reason row is excluded from the scan entirely.
        assert body['tables']['digest_quality_events']['count'] == 1

        # Zero writes — the rows are all still there.
        with d._connection() as conn:
            c = conn.cursor()
            assert c.execute(
                "SELECT COUNT(*) FROM blocked_senders WHERE user_id = ?", (uid,)
            ).fetchone()[0] == 1
            assert c.execute(
                "SELECT COUNT(*) FROM admin_actions WHERE target_user_id = ?", (uid,)
            ).fetchone()[0] == 1
            assert c.execute(
                "SELECT COUNT(*) FROM digest_quality_events WHERE user_id = ?", (uid,)
            ).fetchone()[0] == 2

    def test_execute_removes_only_the_orphans(self, client, app):
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        d = Database()
        uid = _make_orphan_rows(d)
        # A real, still-existing user with rows in the same tables must
        # survive untouched.
        real_uid = d.create_user('real@example.com', 'g-real', 'Real')
        with d._connection() as conn:
            conn.cursor().execute(
                "INSERT INTO blocked_senders (user_id, sender_email) VALUES (?, ?)",
                (real_uid, 'notspam@example.com'))
            conn.commit()

        resp = client.get('/admin/cleanup-orphaned-user-refs?key=test-admin-key&execute=1')
        assert resp.status_code == 200
        body = resp.get_json()
        assert body['execute'] is True
        assert body['results']['blocked_senders'] == 1
        assert body['results']['admin_actions'] == 1
        assert body['results']['digest_quality_events'] == 1

        with d._connection() as conn:
            c = conn.cursor()
            assert c.execute(
                "SELECT COUNT(*) FROM blocked_senders WHERE user_id = ?", (uid,)
            ).fetchone()[0] == 0
            assert c.execute(
                "SELECT COUNT(*) FROM admin_actions WHERE target_user_id = ?", (uid,)
            ).fetchone()[0] == 0
            # deletion_reason row survives even in the orphan-cleanup tool.
            assert c.execute(
                "SELECT COUNT(*) FROM digest_quality_events WHERE user_id = ? AND kind = 'deletion_reason'",
                (uid,)
            ).fetchone()[0] == 1
            # The real user's row in the same table is untouched.
            assert c.execute(
                "SELECT COUNT(*) FROM blocked_senders WHERE user_id = ?", (real_uid,)
            ).fetchone()[0] == 1

    def test_rerun_after_execute_finds_nothing_left(self, client, app):
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        d = Database()
        _make_orphan_rows(d)
        client.get('/admin/cleanup-orphaned-user-refs?key=test-admin-key&execute=1')

        resp = client.get('/admin/cleanup-orphaned-user-refs?key=test-admin-key')
        body = resp.get_json()
        assert body['orphaned_table_count'] == 0
        assert body['total_orphaned_rows'] == 0
