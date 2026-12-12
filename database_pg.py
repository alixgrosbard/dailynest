"""Postgres-backed Database class — Phase 1 of the SQLite -> Postgres
migration (see docs/handoffs/POSTGRES_MIGRATION_PLAN.md).

This is a PARALLEL implementation, not a drop-in replacement yet. `database.py`
(SQLite) stays authoritative through Phase 3 (dual-write) per the migration
brief — nothing in production imports this module today. It exists so:

  (a) the driver-swap approach (connection pooling, `?` -> `%s`, the upsert/
      INSERT-OR-IGNORE/INSERT-OR-REPLACE translations, psycopg2's native
      datetime adapter) can be proven correct against a real Postgres before
      it's scaled to the rest of database.py's 364 methods, and
  (b) Phase 3's dual-write layer has something concrete to call once it's
      built.

`PostgresDatabase` mirrors `Database`'s public method signatures exactly for
every method it implements, per the migration brief's explicit instruction
not to let this become a rewrite. Only a small vertical slice is translated
so far — see the bottom of this file for exactly which methods and why they
were chosen, and what's still pending.

Schema is NOT created here. Per the brief, inline `CREATE TABLE IF NOT
EXISTS` is retired in favor of real migrations — run
`alembic upgrade head` (with `DATABASE_URL` set) before using this class.
"""

import json
import os
import re
import secrets
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Dict, List, Optional

import complimentary
import job_liveness as _job_liveness

# Pure-Python helpers with no DB dependency — reused directly from
# database.py rather than duplicated. Translating a helper function that
# never touches sqlite3 would just be copy-pasting Python for no reason.
# The SQLite class itself, for class-level constants (caps, budgets,
# column lists) that must be ONE definition across both backends.
from database import Database as _SQLiteDatabase
from grade_utils import coerce_stored_grade
from database import (
    _normalize_digest_history_sent_at,
    _normalize_event_title,
    _events_are_similar,
    _named_kid_hide_floor_enabled,
    _reason_is_floored,
    _names_exactly_one_registered_kid,
    _refuse_honoree_mismatch_updates,
    _pending_events_date_sql,
    _pending_events_occurrence_sql,
    _pending_events_child_sql,
    _pending_events_title_sql,
    _kid_scope_set,
    _valid_source_series_key,
    # 2026-09-01: the watchdog's patience is a knob, not a constant, and
    # both backends must read the SAME one (measurement-parity rule).
    stale_job_minutes,
    # 2026-09-01: the slow-job trigger list drifted (Postgres was three
    # triggers short). One tuple, imported by name, same rule as above.
    SLOW_DIGEST_JOB_TRIGGERS,
    # 2026-09-02: a family's first two letters get FIRST_LETTERS_JOB_MINUTES
    # of patience whatever the trigger. Same helper, same constant, both
    # backends (Kristin Pinnell).
    FIRST_LETTERS_JOB_MINUTES,
    _inside_first_letters,
    _job_age_minutes,
    _is_ready_scheduled_freeze_hold,
    # DEDUP_SCOPE_ASYMMETRY_GUARD (2026-08-09): one predicate for both
    # backends, so SQLite and Postgres cannot drift on an invariant whose
    # entire failure mode is invisibility.
    _dedup_scope_asymmetry_blocks,
    # horizon-empty proof marker (2026-08-16-ish): one slot-normalizer, both
    # backends -- a proof key and a lookup key must agree byte-for-byte.
    _normalize_utc_slot_iso,
    # DEDUP_REVIVE_BLANK_VISIBLE (2026-08-16): same one-predicate rule for
    # the visible-twin unconfirm — imported by name, never re-implemented.
    # The orchestrator is placeholder-parameterized (pass '%s' here).
    _dedup_revive_blank_unconfirms,
    _maybe_unconfirm_blank_survivor,
    _extract_payment_amount,
    _action_tasks_are_similar,
    _derive_camp_from_programs,
    _title_is_raw_dump,
    _title_is_catalog_option,
    _history_action_too_far_future,
    _grade_int_to_current_grade_text,
    _grade_int_to_current_grade_text_full,
    grade_label_for,
    _row_signals,
    _camp_row_protected,
    undated_event_persist_enabled,
    _hidden_footer_marketing_sql,
    # Keep-stamp provenance (2026-08-07): one definition of the two values,
    # the normaliser and the veto flag, shared with the SQLite side so the
    # two backends can never disagree about what a keep means.
    KEEP_SOURCE_USER,
    KEEP_SOURCE_MACHINE,
    _keep_source,
    _keep_provenance_veto_enabled,
    # Stale-job cutoff (2026-08-24): one default for both backends so a
    # dashboard poll cannot expire a slow 2.0 brief at 10 minutes while
    # the watchdog waits 25.
    STALE_DIGEST_JOB_MINUTES,
    _held_release_requeue_status,
)
import database as _database_module
# The entitlement predicate is dialect-parameterized in ONE place so the
# SQLite and Postgres backends can't drift on "who is entitled".
from entitlement import entitled_sql as _entitled_sql

import psycopg2
import psycopg2.extras
import psycopg2.pool

from pg_compat import CompatConnection as _CompatConnection

# One pool per process, keyed by DSN, shared across every PostgresDatabase()
# instance — mirrors how web_server.py instantiates `Database()` fresh per
# route today (database.py:196 etc.). A fresh psycopg2 connection per call
# would reintroduce the TCP-handshake-per-request cost flagged in the plan
# doc §2.12; pooling here is what makes the driver swap not a regression.
_POOLS = {}


def _get_pool(dsn: str):
    pool = _POOLS.get(dsn)
    if pool is None:
        minconn = int(os.environ.get('PG_POOL_MIN', '1'))
        maxconn = int(os.environ.get('PG_POOL_MAX', '10'))
        pool = psycopg2.pool.ThreadedConnectionPool(minconn, maxconn, dsn)
        _POOLS[dsn] = pool
    return pool


def _maybe_resurrect_hidden_row(cursor, table: str, id_col: str, row_id) -> bool:
    """Postgres twin of database._maybe_resurrect_hidden_row (the tombstone
    fix): at a storage-time dedup hit, a MACHINE-hidden survivor under a
    resurrectable reason is made visible again because the re-arrival is
    evidence the hide was wrong. Same gate (DEDUP_RESURRECT_MACHINE_HIDES,
    default OFF) and the same two predicates, imported from database.py so the
    backends cannot disagree on what is resurrectable. Fully fail-open; the
    work runs in a SAVEPOINT so a failed statement cannot poison the caller's
    transaction (SQLite had no such hazard)."""
    if not _database_module._dedup_resurrect_machine_hides_enabled():
        return False
    try:
        cursor.execute('SAVEPOINT dedup_resurrect')
        try:
            cursor.execute(
                f"SELECT hidden_at, hidden_reason, dismissed_at, user_unhidden_at "
                f"FROM {table} WHERE {id_col} = %s", (row_id,))
            r = cursor.fetchone()
            if not r:
                cursor.execute('RELEASE SAVEPOINT dedup_resurrect')
                return False
            hidden_at, hidden_reason, dismissed_at, user_unhidden_at = (
                list(r.values()) if hasattr(r, 'values') else list(r))
            if (hidden_at is None or dismissed_at is not None
                    or user_unhidden_at is not None
                    or not _database_module._hide_reason_is_resurrectable(hidden_reason)):
                cursor.execute('RELEASE SAVEPOINT dedup_resurrect')
                return False
            cursor.execute(
                f"UPDATE {table} SET hidden_at = NULL, hidden_reason = NULL, "
                f"resurrected_from = %s WHERE {id_col} = %s",
                (hidden_reason, row_id))
            cursor.execute('RELEASE SAVEPOINT dedup_resurrect')
        except Exception:
            cursor.execute('ROLLBACK TO SAVEPOINT dedup_resurrect')
            raise
        print(f"[dedup] resurrected hidden row {row_id} "
              f"(was hidden_reason={hidden_reason}) on re-arrival")
        return True
    except Exception as e:
        print(f"[dedup] resurrect check failed for {table}.{row_id} "
              f"(non-fatal, keeping current state): "
              f"exc_type={type(e).__name__} exc={e!r}")
        return False


class PostgresDatabase:
    """Postgres-backed counterpart to `database.py`'s `Database` class.

    Same public method names/signatures/return shapes as `Database` for
    every method implemented here — callers (once Phase 3 wires this in)
    should not need to know which engine they're talking to.
    """

    # Same class constant as database.py's Database.HISTORICAL_USER_ID_
    # CLEANUP_TABLES (retired Digest 1.0 cutover tables that upgraded
    # databases may still contain, swept by user_id until a production
    # migration drops them). No Postgres caller reads this today, but it's
    # a documented single source of truth, not a method to translate --
    # kept identical rather than left drifted.
    HISTORICAL_USER_ID_CLEANUP_TABLES = frozenset({
        'oneshot_cutover_grades',
    })

    def __init__(self, dsn: str = None):
        self.dsn = dsn or os.environ.get('DATABASE_URL')
        if not self.dsn:
            raise ValueError(
                "PostgresDatabase requires a DSN — pass dsn= or set DATABASE_URL"
            )
        if self.dsn.startswith('postgres://'):
            self.dsn = 'postgresql://' + self.dsn[len('postgres://'):]
        self._pool = _get_pool(self.dsn)

    @contextmanager
    def _connection(self):
        """Context manager that commits on success, rolls back on error, and
        always returns the connection to the pool (never closes it — that's
        the pool's job, and is the whole point of pooling)."""
        conn = self._pool.getconn()
        try:
            # Compatibility wrapper (pg_compat.py): proxies everything to the
            # pooled psycopg2 connection, so this file's own `conn.cursor(...)`
            # / `commit()` / `rollback()` use is unchanged, and adds the
            # sqlite3-style `conn.execute(...)` / `?` placeholders / row access
            # that the ~50 modules outside the two backends are written in.
            yield _CompatConnection(conn)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            self._pool.putconn(conn)

    def save_uploaded_source(self, user_id, submitting_user_id, source_id,
                             filename, content_type, data):
        from uploaded_sources import save_uploaded_source
        return save_uploaded_source(self, user_id, submitting_user_id, source_id,
                                    filename, content_type, data)

    def get_uploaded_source(self, user_id, source_id, requester_id=None):
        from uploaded_sources import get_uploaded_source
        return get_uploaded_source(self, user_id, source_id, requester_id)

    def save_submitted_source(self, user_id, source_id, submitting_user_id,
                              subject, sender, body, truncated=False):
        from submitted_sources import save_submitted_source
        return save_submitted_source(self, user_id, source_id, submitting_user_id,
                                     subject, sender, body, truncated)

    def get_submitted_source(self, user_id, source_id):
        from submitted_sources import get_submitted_source
        return get_submitted_source(self, user_id, source_id)

    def save_native_source(self, user_id, source_id, mailbox_user_id, subject,
                           sender, body, raw_html='', truncated=False):
        from native_sources import save_native_source
        return save_native_source(self, user_id, source_id, mailbox_user_id,
                                  subject, sender, body, raw_html, truncated)

    def get_native_source(self, user_id, source_id, mailbox_user_id):
        from native_sources import get_native_source
        return get_native_source(self, user_id, source_id, mailbox_user_id)

    @staticmethod
    def _dict_cursor(conn):
        """Equivalent of sqlite3's `conn.row_factory = sqlite3.Row` + `dict(row)`
        pattern used throughout database.py — a cursor that returns dict-like
        rows directly."""
        return conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)

    # ============ USERS ============
    # Translated as-is from database.py:3292-3390 — plain parameterized
    # CRUD, `?` -> `%s`, no other gotchas apply.

    def create_user(self, email: str, google_id: str, display_name: str = None,
                     signup_cohort: str = None,
                     utm_source: str = None, utm_medium: str = None,
                     utm_campaign: str = None, utm_content: str = None,
                     landing_path: str = None, referer_url: str = None,
                     utm_term: str = None, fbclid: str = None,
                     gclid: str = None) -> str:
        """Create a new user and return their ID. Also creates their
        1-person household, matching database.py's create_user side effect."""
        user_id = str(uuid.uuid4())
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO users
                   (id, email, google_id, display_name, signup_cohort,
                    utm_source, utm_medium, utm_campaign, utm_content,
                    landing_path, referer_url, utm_term, fbclid, gclid)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                           %s, %s, %s)""",
                (user_id, email, google_id, display_name, signup_cohort,
                 utm_source, utm_medium, utm_campaign, utm_content,
                 landing_path, referer_url, utm_term, fbclid, gclid)
            )

        try:
            hh_id = self.insert_household(
                primary_user_id=user_id,
                billing_tier='individual',
                stripe_subscription_id=None,
                timezone='America/New_York',
                digest_time='07:00',
                digest_frequency='daily',
                digest_days='everyday',
            )
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET household_id = %s, role = 'primary' WHERE id = %s",
                    (hh_id, user_id),
                )
        except Exception:
            import logging
            logging.exception(
                "create_user: failed to auto-create household for %s", user_id,
            )

        return user_id

    def get_user(self, user_id: str) -> Optional[Dict]:
        """Get a user by ID."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))
            row = cursor.fetchone()
            return complimentary.apply_to_user(dict(row) if row else None)

    def get_user_by_email(self, email: str) -> Optional[Dict]:
        """Get a user by email."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM users WHERE email = %s", (email,))
            row = cursor.fetchone()
            return complimentary.apply_to_user(dict(row) if row else None)

    def get_user_by_email_ci(self, email: str) -> Optional[Dict]:
        """Get a user by email, ignoring case. SQLite parity."""
        email = (email or '').strip().lower()
        if not email:
            return None
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM users WHERE lower(email) = %s", (email,)
            )
            row = cursor.fetchone()
            return complimentary.apply_to_user(dict(row) if row else None)

    def get_user_by_phone(self, phone: str) -> Optional[Dict]:
        phone = (phone or '').strip()
        if not phone:
            return None
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM users WHERE phone = %s "
                "ORDER BY (sms_opted_in_at IS NULL), sms_opted_in_at DESC, id "
                "LIMIT 1", (phone,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def phone_in_use_by_other_user(self, phone: str, user_id: str) -> bool:
        """True when a different users row already stores this phone."""
        phone = (phone or '').strip()
        if not phone:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM users WHERE phone = %s AND id != %s "
                "AND COALESCE(is_active, 1) = 1 LIMIT 1",
                (phone, user_id))
            return cursor.fetchone() is not None

    def get_user_by_google_id(self, google_id: str) -> Optional[Dict]:
        """Get a user by Google ID."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM users WHERE google_id = %s", (google_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def update_user(self, user_id: str, **kwargs) -> bool:
        """Update user fields. Returns True if a row was actually updated."""
        allowed_fields = ['display_name', 'digest_time', 'timezone', 'onboarding_complete',
                           'is_active', 'last_login', 'digest_frequency', 'digest_days',
                           'grandfathered', 'trial_ends_at', 'saturday_recap_enabled',
                           'seen_first_saturday_recap', 'first_assign_nudge_seen_at',
                           'partner_nudge_dismissed_at', 'explainer_dismissed_at',
                           'household_id', 'role', 'invited_by_user_id', 'invite_accepted_at',
                           'partner_announcement_dismissed_at', 'kids_nudge_dismissed_at',
                           'camp_nudge_dismissed_at', 'phone', 'sms_opted_in_at',
                           'onboarding_completed_at', 'zip_code', 'zip_code_source']
        updates = {k: v for k, v in kwargs.items() if k in allowed_fields}
        if not updates:
            return False

        set_clause = ', '.join(f'{k} = %s' for k in updates.keys())
        values = list(updates.values()) + [user_id]

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f"UPDATE users SET {set_clause} WHERE id = %s", values)
            return cursor.rowcount > 0

    def update_user_billing(self, user_id: str, **kwargs):
        """Update billing-related fields on a user."""
        allowed = ['stripe_customer_id', 'stripe_subscription_id', 'trial_ends_at']
        updates = {k: v for k, v in kwargs.items() if k in allowed}
        if not updates:
            return
        set_clause = ', '.join(f'{k} = %s' for k in updates.keys())
        values = list(updates.values()) + [user_id]
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f"UPDATE users SET {set_clause} WHERE id = %s", values)

    def get_user_by_stripe_customer(self, stripe_customer_id: str) -> Optional[Dict]:
        """Find a user by their Stripe customer ID."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM users WHERE stripe_customer_id = %s",
                           (stripe_customer_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def claim_first_digest(self, user_id: str) -> bool:
        """Atomically claim the one-time post-onboarding first digest.
        Returns True for exactly ONE caller per user — a single UPDATE
        matching only a NULL first_digest_started_at is atomic under
        Postgres too (row-level locking serializes concurrent UPDATEs),
        same guarantee as SQLite's single-writer model."""
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET first_digest_started_at = CURRENT_TIMESTAMP "
                "WHERE id = %s AND first_digest_started_at IS NULL",
                (user_id,),
            )
            return cursor.rowcount == 1

    def release_first_digest(self, user_id: str) -> bool:
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET first_digest_started_at = NULL WHERE id = %s",
                (user_id,),
            )
            return cursor.rowcount > 0

    def mark_roster_confirmed(self, user_id: str) -> bool:
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET roster_confirmed_at = CURRENT_TIMESTAMP WHERE id = %s",
                (user_id,),
            )
            return cursor.rowcount > 0

    def unmark_roster_confirmed(self, user_id: str) -> bool:
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET roster_confirmed_at = NULL WHERE id = %s",
                (user_id,),
            )
            return cursor.rowcount > 0

    def _promote_household_member(self, cursor, household_id: str,
                                   new_primary_user_id: str):
        """Mirrors database.py's _promote_household_member exactly (%s
        placeholders instead of ?). One code path for "a household's
        primary changes hands," shared by delete_user and
        repair_orphaned_household."""
        cursor.execute(
            "UPDATE households SET primary_user_id = %s WHERE id = %s",
            (new_primary_user_id, household_id))
        cursor.execute(
            "UPDATE users SET role = 'primary' WHERE id = %s",
            (new_primary_user_id,))

    def delete_user(self, user_id: str) -> bool:
        """Delete a user and all associated data across every table, in a
        single transaction. §2.11-adjacent: SQLite's sqlite_master table
        existence check becomes information_schema.tables (Postgres's
        standard-SQL catalog view) — pg_tables would also work but
        information_schema is the portable choice already used by
        test_schema_drift.py elsewhere in this project.

        Household handling (2026-07-26 fix, mirrors database.py exactly —
        see docs/handoffs/POSTGRES_MIGRATION_PLAN.md's
        MUST-FIX-BEFORE-CUTOVER writeup): handles every household row
        where THIS user is the recorded primary, not just their current
        household_id — _handle_pair_callback (auth.py) auto-creates a solo
        household for every new partner via create_user(), then
        immediately repoints them into the inviter's shared household,
        abandoning that solo household as a still-extant row. Every
        invited partner in production carries one of these. Per household:
        another active member still pointing at it means a live paired
        household — never delete it, promote that member to primary.
        Otherwise (solo, or an abandoned orphan) — delete the household
        row. Billing is deliberately untouched — cancel_subscription_on_
        account_delete (billing.py) already alerts the founder to review
        the tier by hand.

        ORPHAN-CLEANUP COMPLETENESS (2026-08-03): mirrors database.py's
        same-day fix exactly (%s placeholders instead of ?) so the two
        backends don't drift — see database.py:delete_user's docstring for
        the full rationale, including why digest_quality_events,
        sms_pending_confirms, admin_actions, demo_funnel_leads, and
        users.invited_by_user_id each need non-blind handling. The table
        list is READ FROM Database.USER_ID_CLEANUP_TABLES (not copied) so
        the two backends literally cannot diverge on it."""
        from database import Database as _SqliteDatabase
        user_id_tables = _SqliteDatabase.USER_ID_CLEANUP_TABLES
        with self._connection() as conn:
            cursor = conn.cursor()

            cursor.execute(
                "SELECT id FROM households WHERE primary_user_id = %s", (user_id,))
            owned_household_ids = [row[0] for row in cursor.fetchall()]
            for household_id in owned_household_ids:
                cursor.execute(
                    "SELECT id FROM users WHERE household_id = %s AND id != %s "
                    "AND (is_active IS NULL OR is_active = 1)",
                    (household_id, user_id))
                other_member = cursor.fetchone()
                if other_member:
                    self._promote_household_member(cursor, household_id, other_member[0])
                else:
                    # POSTGRES ONLY: household_invites.household_id is a real
                    # foreign key here (SQLite never enforced it), so the
                    # household's invites have to go before the household.
                    cursor.execute(
                        "DELETE FROM household_invites WHERE household_id = %s",
                        (household_id,))
                    cursor.execute(
                        "DELETE FROM households WHERE id = %s", (household_id,))

            # database.py cancels this user's open invites (cancelled_at)
            # and keeps every invite row as an audit trail with a dangling
            # inviter_user_id. On Postgres household_invites.inviter_user_id
            # is NOT NULL REFERENCES users(id), so a row that names a deleted
            # inviter cannot exist: the user DELETE below would be refused.
            # Delete the invites this user sent (open, cancelled or accepted;
            # an accepted invite's partner keeps their account and household
            # membership, which never depended on the invite row). The end
            # state differs from SQLite only by those invite rows being gone.
            cursor.execute(
                "DELETE FROM household_invites WHERE inviter_user_id = %s",
                (user_id,))

            cursor.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public'"
            )
            existing = {row[0] for row in cursor.fetchall()}

            if {'parent_decision_targets', 'parent_item_decisions'} <= existing:
                cursor.execute(
                    "DELETE FROM parent_decision_targets WHERE decision_id IN "
                    "(SELECT decision_id FROM parent_item_decisions WHERE user_id = %s)",
                    (user_id,))

            # POSTGRES ONLY: rows that point at this user's rows through a
            # foreign key SQLite never enforced. Cleared before the generic
            # per-table sweep, because that sweep deletes digest_parents ahead
            # of item_assignments and observations/radar_items ahead of
            # obs_links, and obs_links / item_assignments carry no user_id of
            # their own to be swept.
            if {'item_assignments', 'digest_parents'} <= existing:
                cursor.execute(
                    "DELETE FROM item_assignments WHERE user_id = %s", (user_id,))
                # Another account's assignment may name one of this user's
                # parent rows; unassign it rather than leave it dangling.
                cursor.execute(
                    "UPDATE item_assignments SET parent_id = NULL WHERE parent_id IN "
                    "(SELECT parent_id FROM digest_parents WHERE user_id = %s)",
                    (user_id,))
                cursor.execute(
                    "UPDATE item_assignments SET assigned_by = NULL WHERE assigned_by IN "
                    "(SELECT parent_id FROM digest_parents WHERE user_id = %s)",
                    (user_id,))
                # A co-parent row in someone else's list that was linked to
                # this account: keep the recipient, drop the link.
                cursor.execute(
                    "UPDATE digest_parents SET user_account_id = NULL "
                    "WHERE user_account_id = %s AND user_id <> %s",
                    (user_id, user_id))
            if {'obs_links', 'observations', 'radar_items'} <= existing:
                cursor.execute(
                    "DELETE FROM obs_links WHERE obs_id IN "
                    "(SELECT obs_id FROM observations WHERE user_id = %s) "
                    "OR item_id IN (SELECT item_id FROM radar_items WHERE user_id = %s)",
                    (user_id, user_id))

            for table in user_id_tables:
                if table not in existing:
                    print(f"[delete_user] Warning: table '{table}' does not exist, skipping")
                    continue
                cursor.execute(f"DELETE FROM {table} WHERE user_id = %s", (user_id,))

            if 'uploaded_sources' in existing:
                cursor.execute('DELETE FROM uploaded_sources WHERE submitting_user_id = %s',
                               (user_id,))
            if 'partner_rewards' in existing:
                cursor.execute(
                    "DELETE FROM partner_rewards WHERE referred_user_id = %s",
                    (user_id,))

            if 'referrals' in existing:
                cursor.execute(
                    "DELETE FROM referrals WHERE referrer_user_id = %s OR referred_user_id = %s",
                    (user_id, user_id)
                )

            if 'submitted_sources' in existing:
                cursor.execute('DELETE FROM submitted_sources WHERE submitting_user_id = %s',
                               (user_id,))
            if 'native_email_sources' in existing:
                cursor.execute('DELETE FROM native_email_sources WHERE mailbox_user_id = %s',
                               (user_id,))

            # Mirrors database.py: sms_pending_confirms has two user columns
            # (whoever texted vs. the household's resolved state-owner).
            if 'sms_pending_confirms' in existing:
                cursor.execute(
                    "DELETE FROM sms_pending_confirms WHERE user_id = %s OR owner_uid = %s",
                    (user_id, user_id)
                )

            # Mirrors database.py: admin_actions.target_user_id, included
            # for privacy completeness (flagged for founder sign-off there).
            if 'admin_actions' in existing:
                cursor.execute(
                    "DELETE FROM admin_actions WHERE target_user_id = %s",
                    (user_id,)
                )

            # Mirrors database.py: digest_quality_events is NOT a blind
            # sweep — 'deletion_reason' / 'retention_offer_accepted' rows
            # are deliberately written to survive account deletion by
            # deletion_flow.py's churn-reason capture.
            if 'digest_quality_events' in existing:
                cursor.execute(
                    "DELETE FROM digest_quality_events WHERE user_id = %s "
                    "AND kind NOT IN ('deletion_reason', 'retention_offer_accepted')",
                    (user_id,)
                )

            # Mirrors database.py: sever the dangling pointer, keep the lead.
            if 'demo_funnel_leads' in existing:
                cursor.execute(
                    "UPDATE demo_funnel_leads SET converted_user_id = NULL "
                    "WHERE converted_user_id = %s",
                    (user_id,)
                )

            # Mirrors database.py: null the self-reference on the invited
            # partner's still-existing row.
            cursor.execute(
                "UPDATE users SET invited_by_user_id = NULL "
                "WHERE invited_by_user_id = %s",
                (user_id,)
            )

            cursor.execute("DELETE FROM users WHERE id = %s", (user_id,))
            deleted = cursor.rowcount > 0

        return deleted

    def get_active_users(self) -> List[Dict]:
        """Get all active users."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM users WHERE is_active = 1")
            return [dict(row) for row in cursor.fetchall()]

    # set_oneshot_live / clear_oneshot_live / set_oneshot_blocked /
    # clear_oneshot_blocked / record_oneshot_grade / mark_oneshot_grade_
    # promoted / get_latest_oneshot_grade / get_oneshot_grades /
    # get_oneshot_cutover_state / _upsert_oneshot_cutover_state /
    # set_oneshot_cutover_halt / clear_oneshot_cutover_halt /
    # stamp_oneshot_cutover_wave -- the whole Digest 1.0 cutover-grading
    # board -- were removed from database.py 2026-09-16 ("Delete the
    # retired Digest 1.0 cutover path", `1fd15ca9`, which deleted
    # oneshot_cutover.py outright: Digest 2.0 is the only customer letter
    # engine now). Removed here to match (2026-09-19, Postgres-twin
    # restore session); oneshot_cutover_grades / oneshot_cutover_state
    # stay as historical Alembic record (migration 0036), same as every
    # other retired table's migration -- see tests/test_schema_drift.py's
    # _KNOWN_RETIRED_MIGRATION_TABLES.

    def get_active_households(self) -> List[Dict]:
        """Return all active households (is_active=1 or NULL)."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("""
                SELECT * FROM households
                 WHERE (is_active IS NULL OR is_active = 1)
            """)
            return [dict(row) for row in cursor.fetchall()]

    def legacy_active_user_ids_without_household(self) -> List[str]:
        """Mirror of database.py's legacy_active_user_ids_without_household."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id FROM users WHERE is_active = 1 "
                "AND (household_id IS NULL OR household_id = '')")
            return [row[0] for row in cursor.fetchall()]

    def find_orphaned_households(self, cap: int = None) -> List[Dict]:
        """Mirrors database.py's find_orphaned_households exactly (%s
        placeholders instead of ?, and Postgres enforces this FK for real so
        this scan should always come back empty here — kept for parity and
        so the repair tool works identically against either backend)."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            query = """
                SELECT id, primary_user_id
                  FROM households
                 WHERE (is_active IS NULL OR is_active = 1)
                   AND primary_user_id NOT IN (SELECT id FROM users)
                 ORDER BY id
            """
            if cap:
                cursor.execute(query + " LIMIT %s", (int(cap),))
            else:
                cursor.execute(query)
            rows = cursor.fetchall()

            out = []
            for row in rows:
                hh_id = row['id']
                cursor.execute(
                    "SELECT id, email FROM users WHERE household_id = %s "
                    "AND (is_active IS NULL OR is_active = 1)",
                    (hh_id,))
                members = cursor.fetchall()
                other_members = [{'id': m['id'], 'email': m['email']} for m in members]
                out.append({
                    'household_id': hh_id,
                    'primary_user_id': row['primary_user_id'],
                    'other_members': other_members,
                    'planned_action': 'promote_member' if other_members else 'deactivate',
                })
        return out

    def repair_orphaned_household(self, household_id: str) -> Optional[Dict]:
        """Mirrors database.py's repair_orphaned_household exactly (%s
        placeholders instead of ?). Never hard-deletes."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT id, primary_user_id, is_active FROM households WHERE id = %s",
                (household_id,))
            hh = cursor.fetchone()
            if not hh:
                return None
            if hh['is_active'] is not None and not hh['is_active']:
                return None

            cursor.execute(
                "SELECT 1 FROM users WHERE id = %s", (hh['primary_user_id'],))
            if cursor.fetchone():
                return None

            cursor.execute(
                "SELECT id FROM users WHERE household_id = %s AND id != %s "
                "AND (is_active IS NULL OR is_active = 1)",
                (household_id, hh['primary_user_id']))
            other = cursor.fetchone()
            if other:
                self._promote_household_member(cursor, household_id, other['id'])
                return {'household_id': household_id, 'action': 'promote_member',
                        'new_primary_user_id': other['id']}
            else:
                cursor.execute(
                    "UPDATE households SET is_active = 0 WHERE id = %s",
                    (household_id,))
                return {'household_id': household_id, 'action': 'deactivate'}

    # ============ HOUSEHOLDS ============

    def insert_household(self, primary_user_id, billing_tier, stripe_subscription_id,
                          timezone, digest_time, digest_frequency, digest_days):
        """Create a new household row. Returns the household id (uuid hex)."""
        hh_id = uuid.uuid4().hex
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO households (id, primary_user_id, billing_tier,
                                        stripe_subscription_id, timezone, digest_time,
                                        digest_frequency, digest_days)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, (hh_id, primary_user_id, billing_tier, stripe_subscription_id,
                  timezone, digest_time, digest_frequency, digest_days))
        return hh_id

    def fetch_household(self, household_id):
        """Return household row as dict, or None if missing."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM households WHERE id = %s", (household_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def set_household_billing_tier(self, household_id: str, tier: str) -> None:
        """Mirror of database.py's set_household_billing_tier."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE households SET billing_tier = %s WHERE id = %s",
                (tier, household_id),
            )

    def deactivate_household_and_members(self, household_id: str) -> None:
        """Mirror of database.py's deactivate_household_and_members."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET is_active = 0 WHERE household_id = %s",
                (household_id,),
            )
            cursor.execute(
                "UPDATE households SET is_active = 0 WHERE id = %s",
                (household_id,),
            )

    def sync_household_schedule_from_primary(self, user_id: str) -> bool:
        """Copy a user's schedule fields into their household row, but only
        when that user is the household's PRIMARY. See database.py's
        docstring for the "6 AM instead of 7 AM" bug this exists to
        prevent. Returns True if a household row was updated."""
        user = self.get_user(user_id)
        if not user:
            return False
        hh_id = user.get('household_id')
        if not hh_id:
            return False
        hh = self.fetch_household(hh_id)
        if not hh or hh.get('primary_user_id') != user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE households
                      SET timezone = %s, digest_time = %s,
                          digest_frequency = %s, digest_days = %s
                    WHERE id = %s""",
                (
                    user.get('timezone') or 'America/New_York',
                    user.get('digest_time') or '07:00',
                    user.get('digest_frequency') or 'daily',
                    user.get('digest_days') or 'everyday',
                    hh_id,
                ),
            )
            return cursor.rowcount > 0

    def create_household_invite(self, household_id, inviter_user_id, partner_email,
                                partner_first_name):
        """Create an invite, auto-cancelling any prior pending invite for
        the same household. The UPDATE (cancel-prior) + INSERT (new
        invite) share a single `_connection()` block on purpose — same
        single-transaction reasoning as the SQLite original: a crash
        between them can't leave a household with all invites cancelled
        but no replacement.

        expires_at is computed in Python (naive UTC, formatted
        'YYYY-MM-DD HH:MM:SS') exactly as database.py does — engine-
        agnostic, no relative-date SQL involved."""
        invite_id = uuid.uuid4().hex
        token = secrets.token_urlsafe(32)
        expires_at = (datetime.utcnow() + timedelta(days=7)).strftime('%Y-%m-%d %H:%M:%S')

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE household_invites
                   SET cancelled_at = CURRENT_TIMESTAMP
                 WHERE household_id = %s
                   AND accepted_at IS NULL
                   AND cancelled_at IS NULL
            """, (household_id,))

            cursor.execute("""
                INSERT INTO household_invites (id, household_id, inviter_user_id,
                                               partner_email, partner_first_name,
                                               token, expires_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (invite_id, household_id, inviter_user_id, partner_email,
                  partner_first_name, token, expires_at))

        return self.fetch_household_invite_by_token(token)

    def count_recent_household_invites(self, inviter_user_id, hours=24):
        """Invites this user created in the last `hours` hours (mirrors database.py)."""
        cutoff = (datetime.utcnow() - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM household_invites "
                "WHERE inviter_user_id = %s AND created_at >= %s",
                (inviter_user_id, cutoff))
            row = cursor.fetchone()
        return int(row[0]) if row else 0

    def fetch_household_invite_by_token(self, token):
        """Return invite row by token, or None."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM household_invites WHERE token = %s", (token,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def mark_household_invite_accepted(self, invite_id, accepted_user_id):
        """Mark invite as accepted. Returns False if the invite doesn't
        exist, is already accepted, or has been cancelled."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                UPDATE household_invites
                   SET accepted_at = CURRENT_TIMESTAMP,
                       accepted_user_id = %s
                 WHERE id = %s
                   AND accepted_at IS NULL
                   AND cancelled_at IS NULL
            """, (accepted_user_id, invite_id))
            return cursor.rowcount > 0

    def count_household_members(self, household_id):
        """Count active members of a household."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT COUNT(*) AS c FROM users
                 WHERE household_id = %s
                   AND (is_active IS NULL OR is_active = 1)
            """, (household_id,))
            row = cursor.fetchone()
            return row[0] if row else 0

    def fetch_active_users_for_household(self, household_id):
        """Return all active users belonging to a household, primary
        first then by creation time, so the inviter is always [0]."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("""
                SELECT * FROM users
                 WHERE household_id = %s
                   AND (is_active IS NULL OR is_active = 1)
                 ORDER BY (role = 'primary') DESC, created_at ASC
            """, (household_id,))
            rows = cursor.fetchall()
            return [dict(r) for r in rows]

    def household_is_onboarded(self, household_id) -> bool:
        """True if a household is provably set up and should be scheduled.
        See database.py's docstring for the full (a)/(b) rationale
        ((onboarding_complete AND a connected inbox) OR a prior
        digest_history send, keyed by household_id or any active member's
        user_id). Pure read.

        The dynamic `IN (?, ?, ...)` placeholder-count building for
        member_ids becomes `= ANY(%s)` over the Python list — same
        simplification already applied elsewhere (forget_processed_
        email_ids, expire_stale_digest_jobs's trigger-source check)."""
        if not household_id:
            return False
        members = self.fetch_active_users_for_household(household_id)
        if not members:
            return False
        member_ids = [m['id'] for m in members if m.get('id')]
        if (any(m.get('onboarding_complete') for m in members)
                and self._any_member_has_tokens(member_ids)):
            return True
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM digest_history WHERE household_id = %s LIMIT 1",
                (household_id,),
            )
            if cursor.fetchone():
                return True
            if member_ids:
                cursor.execute(
                    "SELECT 1 FROM digest_history WHERE user_id = ANY(%s) LIMIT 1",
                    (member_ids,),
                )
                if cursor.fetchone():
                    return True
        return False

    def _any_member_has_tokens(self, member_ids) -> bool:
        """True if any of these user_ids has a user_tokens row. See
        database.py's counterpart for why a present-but-dead token row still
        counts. `IN (?, ?, ...)` becomes `= ANY(%s)` over the Python list,
        same as household_is_onboarded's own member-keyed lookup."""
        if not member_ids:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM user_tokens WHERE user_id = ANY(%s) LIMIT 1",
                (member_ids,),
            )
            return cursor.fetchone() is not None

    def fetch_household_recipients(self, household_id):
        """Return all delivery targets for a household digest: household
        members' own emails + every digest_recipients row keyed to this
        household, deduplicated by email (case-insensitive)."""
        seen = {}
        members = self.fetch_active_users_for_household(household_id)
        for m in members:
            key = (m['email'] or '').strip().lower()
            if key and key not in seen:
                seen[key] = {'email': m['email'], 'display_name': m.get('display_name') or ''}
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("""
                SELECT email, name AS display_name
                  FROM digest_recipients
                 WHERE household_id = %s
                   AND (is_active IS NULL OR is_active = 1)
            """, (household_id,))
            rows = cursor.fetchall()
        for r in rows:
            key = (r['email'] or '').strip().lower()
            if key and key not in seen:
                seen[key] = {'email': r['email'], 'display_name': r['display_name'] or ''}
        return list(seen.values())

    # ============ USER_DRIPS ============

    def schedule_user_drips(self, user_id: str, signup_date: datetime = None):
        """Schedule all drip emails for a new trial user.

        §2.3: INSERT OR IGNORE -> ON CONFLICT (user_id, drip_number) DO
        NOTHING, targeting the table's composite PK (both columns
        NOT NULL, so §2.16 doesn't apply)."""
        from drip_emails import DRIP_SCHEDULE
        if signup_date is None:
            signup_date = datetime.now()

        with self._connection() as conn:
            cursor = conn.cursor()
            for drip_number, timing in DRIP_SCHEDULE.items():
                scheduled_at = signup_date + timedelta(
                    days=timing['day_offset'],
                    hours=timing.get('hour_offset', 0)
                )
                cursor.execute(
                    """INSERT INTO user_drips
                       (user_id, drip_number, scheduled_at, status)
                       VALUES (%s, %s, %s, 'pending')
                       ON CONFLICT (user_id, drip_number) DO NOTHING""",
                    (user_id, drip_number, scheduled_at)
                )

    def get_pending_drips(self, current_time: datetime = None) -> List[Dict]:
        """Get all drip emails that are due to be sent.

        Behavior note, found translating this method (2026-07-21): the
        SQLite original compares `scheduled_at <= ?` where the bound
        parameter is `current_time.isoformat()` (a 'T'-separated string).
        SQLite's own datetime adapter stores `scheduled_at` SPACE-
        separated ('2026-07-21 10:30:00', not '...T10:30:00'), so this is
        actually a lexicographic TEXT comparison between two DIFFERENT
        formats — and since ' ' (0x20) sorts before 'T' (0x54), any
        same-calendar-day row satisfies the '<=' comparison regardless of
        its actual time-of-day, a pre-existing latent bug in database.py
        (confirmed directly, not assumed). This does NOT reproduce in
        Postgres: `scheduled_at` is a real TIMESTAMP column, and passing
        `current_time` as a native Python datetime (rather than a
        pre-formatted string) makes this a genuine chronological
        comparison — Postgres will correctly withhold a same-day drip
        until its actual scheduled hour. Worth knowing for Phase 3's
        dual-write validation: the two backends can legitimately return
        different rows for this narrow same-day edge case, and that's the
        Postgres side being MORE correct, not a translation bug."""
        if current_time is None:
            current_time = datetime.now()
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT * FROM user_drips
                   WHERE status = 'pending'
                   AND scheduled_at <= %s
                   ORDER BY scheduled_at ASC""",
                (current_time,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def mark_drip_sent(self, user_id: str, drip_number: int):
        """Mark a drip email as sent."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE user_drips
                   SET status = 'sent', sent_at = %s
                   WHERE user_id = %s AND drip_number = %s""",
                (datetime.now(), user_id, drip_number)
            )

    def get_all_user_events(self, user_id: str, days_back: int = 90, days_forward: int = 90) -> List[Dict]:
        """Get all pending_events for a user within a date range (for the
        calendar feed). Both confirmed and unconfirmed. start_date/
        end_date are plain 'YYYY-MM-DD' strings compared against
        start_time (a TEXT column) — a direct text-to-text comparison, no
        casting needed (unlike §2.17's case, which compared against a
        computed date/timestamp expression, not another plain string)."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            now = datetime.now()
            start_date = (now - timedelta(days=days_back)).strftime('%Y-%m-%d')
            end_date = (now + timedelta(days=days_forward)).strftime('%Y-%m-%d')
            cursor.execute(
                """SELECT * FROM pending_events
                   WHERE user_id = %s
                   AND start_time >= %s
                   AND start_time <= %s
                   AND dismissed_at IS NULL
                   ORDER BY start_time ASC""",
                (user_id, start_date, end_date)
            )
            return [dict(row) for row in cursor.fetchall()]

    # ============ TOKEN MANAGEMENT ============
    # upsert_user_tokens is gotcha §2.3's easy case: SQLite's
    # `ON CONFLICT(user_id) DO UPDATE ... excluded.col` syntax is already
    # Postgres-compatible almost verbatim (Postgres wants EXCLUDED, but
    # unquoted identifiers are case-insensitive in both, so `excluded.col`
    # parses fine unchanged). Only the placeholder style needed to change.

    def upsert_gmail_renewal_notice(
            self, user_id: str, expiry_date: str, notice_message_id: str,
            notice_received_at: str, detected_at: str = None,
            deadline_verified_at: str = None) -> bool:
        """Save a verified Google notice without reopening a completed cycle."""
        # Empty text records an unknown arrival time, never an invented one.
        if not all((user_id, expiry_date, notice_message_id)) or notice_received_at is None:
            return False
        try:
            if datetime.strptime(expiry_date, '%Y-%m-%d').strftime(
                    '%Y-%m-%d') != expiry_date:
                return False
        except (TypeError, ValueError):
            return False
        detected_at = detected_at or datetime.utcnow().isoformat()
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO gmail_renewal_cycles (
                    user_id, expiry_date, notice_message_id,
                    notice_received_at, detected_at, deadline_verified_at
                ) VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT(user_id, expiry_date) DO UPDATE SET
                    notice_message_id = excluded.notice_message_id,
                    notice_received_at = excluded.notice_received_at,
                    deadline_verified_at = COALESCE(
                        excluded.deadline_verified_at,
                        gmail_renewal_cycles.deadline_verified_at)
            """, (user_id, expiry_date, notice_message_id,
                  notice_received_at, detected_at, deadline_verified_at))
            return True

    def list_gmail_renewal_scan_candidates(
            self, *, limit: int = 100,
            after_user_id: str = '') -> List[Dict]:
        """Page through established active Gmail accounts, without tokens."""
        limit = max(1, min(int(limit), 500))
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("""
                SELECT u.id, u.email, u.display_name, u.timezone, u.created_at
                FROM users u
                WHERE u.id > %s AND u.is_active = 1
                  AND u.google_id IS NOT NULL AND u.google_id != ''
                  AND u.google_id NOT LIKE 'pending:%%'
                  AND u.reauth_required_at IS NULL
                  AND u.digests_stopped_at IS NULL
                  AND EXISTS (
                      SELECT 1 FROM user_tokens t
                      WHERE t.user_id = u.id
                        AND t.refresh_token IS NOT NULL
                        AND t.refresh_token != '')
                ORDER BY u.id LIMIT %s
            """, (after_user_id, limit))
            return [dict(row) for row in cursor.fetchall()]

    def get_gmail_renewal_cycle(self, user_id: str,
                                expiry_date: str) -> Optional[Dict]:
        """Return one account-bound renewal cycle, if recorded."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM gmail_renewal_cycles "
                "WHERE user_id = %s AND expiry_date = %s",
                (user_id, expiry_date))
            row = cursor.fetchone()
            return dict(row) if row else None

    def list_gmail_renewal_cycles(self, *, due_before: str = None,
                                  open_only: bool = False) -> List[Dict]:
        """List renewal cycles; optional deadline and incomplete filters."""
        clauses = []
        params = []
        if due_before is not None:
            clauses.append('expiry_date <= %s')
            params.append(due_before)
        if open_only:
            clauses.append('consent_completed_at IS NULL')
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                'SELECT * FROM gmail_renewal_cycles' + where +
                ' ORDER BY expiry_date, user_id', tuple(params))
            return [dict(row) for row in cursor.fetchall()]

    def mark_gmail_renewal_completed(
            self, user_id: str, expiry_date: str,
            completed_at: str = None) -> bool:
        """Close one account's verified cycle after its OAuth callback."""
        if not user_id or not expiry_date:
            return False
        completed_at = completed_at or datetime.utcnow().isoformat()
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE gmail_renewal_cycles "
                "SET consent_completed_at = %s "
                "WHERE user_id = %s AND expiry_date = %s "
                "AND consent_completed_at IS NULL",
                (completed_at, user_id, expiry_date))
            return cursor.rowcount == 1

    def mark_gmail_renewal_link_opened(
            self, user_id: str, expiry_date: str,
            opened_at: str = None) -> bool:
        """Record first link click. A click does not prove Google consent."""
        if not user_id or not expiry_date:
            return False
        opened_at = opened_at or datetime.utcnow().isoformat()
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE gmail_renewal_cycles "
                "SET link_opened_at = COALESCE(link_opened_at, %s) "
                "WHERE user_id = %s AND expiry_date = %s",
                (opened_at, user_id, expiry_date))
            return cursor.rowcount == 1

    def get_gmail_renewal_outreach(self, user_id: str, expiry_date: str) -> Optional[Dict]:
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM gmail_renewal_outreach WHERE user_id = %s AND expiry_date = %s",
                (user_id, expiry_date))
            row = cursor.fetchone()
            return dict(row) if row else None

    def list_open_gmail_renewal_outreach(self, user_id: str) -> List[Dict]:
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM gmail_renewal_outreach "
                "WHERE user_id = %s AND consent_completed_at IS NULL",
                (user_id,))
            return [dict(row) for row in cursor.fetchall()]

    def has_continuing_service_for_outreach(self, user_id: str) -> bool:
        from entitlement import entitled_sql
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"""SELECT CASE WHEN ({entitled_sql('u', 'postgres')}
                     OR EXISTS (SELECT 1 FROM households h
                                WHERE h.id = u.household_id
                                  AND h.stripe_subscription_id IS NOT NULL)
                     OR EXISTS (SELECT 1 FROM users m
                                WHERE m.household_id = u.household_id
                                  AND m.is_active = 1
                                  AND {entitled_sql('m', 'postgres')}))
                     THEN 1 ELSE 0 END
                     FROM users u WHERE u.id = %s AND u.is_active = 1""",
                (user_id,))
            row = cursor.fetchone()
        if row is None:
            return False
        if bool(row[0]):
            return True
        user = self.get_user(user_id)
        if user and complimentary.is_complimentary(user.get('email')):
            return True
        from outreach_service import read_current_reader_service
        return read_current_reader_service(self, user)

    def has_recent_ordinary_briefing(self, user_id: str, days: int = 14) -> bool:
        """See database.Database.has_recent_ordinary_briefing (same rule)."""
        from outreach_service import ORDINARY_DIGEST_STATES
        since = datetime.utcnow() - timedelta(days=max(1, int(days)))
        states = tuple(sorted(ORDINARY_DIGEST_STATES))
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT 1 FROM digest_history
                     WHERE user_id = %s AND resend_message_id IS NOT NULL
                       AND sent_at >= %s AND sent_at <= NOW() + INTERVAL '1 day'
                       AND (digest_state IS NULL OR digest_state = ANY(%s))
                     LIMIT 1""", (user_id, since, list(states)))
            row = cursor.fetchone()
        return row is not None

    def find_gmail_renewal_send(self, user_id: str, step: str,
                              expiry_date: str) -> Optional[Dict]:
        """Reuse the current receipt if Google's notice corrects an estimate."""
        exact = self.get_lifecycle_send(user_id, 'gmail_renewal', step, expiry_date)
        if exact:
            return exact
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM lifecycle_sends WHERE user_id = %s "
                "AND campaign = 'gmail_renewal' AND step = %s "
                "AND created_at::timestamp >= %s::date - INTERVAL '60 days' "
                "AND created_at::timestamp >= COALESCE((SELECT gmail_consent_completed_at "
                "FROM user_tokens WHERE user_id = %s), TIMESTAMP '1900-01-01') "
                "ORDER BY created_at::timestamp DESC LIMIT 1",
                (user_id, step, expiry_date, user_id))
            row = cursor.fetchone()
        return dict(row) if row else None

    def get_latest_reconnect_send(self, user_id: str) -> Optional[Dict]:
        """Latest recovery attempt across episodes; uncertain receipts hold outreach."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT created_at, send_status, provider_message_id FROM lifecycle_sends "
                "WHERE user_id = %s AND campaign = 'reconnect' "
                "AND send_status IN ('sent', 'claimed', 'unknown', 'suppressed') "
                "ORDER BY created_at DESC LIMIT 1", (user_id,))
            row = cursor.fetchone()
        return dict(row) if row else None

    def gmail_renewal_engagement(self, user_id: str, expiry_date: str, *,
                               campaign: str = 'gmail_renewal', episode_id: str = None) -> Dict:
        """Exact receipt episode; recovery button visits have no episode proof."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                SELECT EXISTS (
                    SELECT 1 FROM lifecycle_sends s JOIN email_events e
                      ON e.resend_message_id = s.provider_message_id
                    WHERE s.user_id = %s AND s.campaign = %s
                      AND s.episode_id = %s AND e.event_type = 'email.opened'
                )
            """, (user_id, campaign, episode_id if episode_id is not None else expiry_date))
            row = cursor.fetchone()
        if campaign != 'gmail_renewal':
            return {'opened': bool(row[0]), 'clicked': None}
        outreach = self.get_gmail_renewal_outreach(user_id, expiry_date)
        notice = self.get_gmail_renewal_cycle(user_id, expiry_date)
        return {'opened': bool(row[0]),
                'clicked': bool((outreach or {}).get('link_opened_at') or
                                (notice or {}).get('link_opened_at'))}

    def create_gmail_renewal_outreach(self, user_id: str, expiry_date: str) -> bool:
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO gmail_renewal_outreach (user_id, expiry_date) "
                "VALUES (%s, %s) ON CONFLICT DO NOTHING", (user_id, expiry_date))
        return bool(self.get_gmail_renewal_outreach(user_id, expiry_date))

    def mark_gmail_renewal_outreach_link_opened(self, user_id: str,
                                                expiry_date: str) -> bool:
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE gmail_renewal_outreach SET link_opened_at = "
                "COALESCE(link_opened_at, %s) WHERE user_id = %s AND expiry_date = %s",
                (datetime.utcnow().isoformat(), user_id, expiry_date))
            return cursor.rowcount == 1

    def mark_gmail_renewal_outreach_completed(self, user_id: str,
                                               expiry_date: str) -> bool:
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE gmail_renewal_outreach SET consent_completed_at = "
                "COALESCE(consent_completed_at, %s) WHERE user_id = %s AND expiry_date = %s",
                (datetime.utcnow().isoformat(), user_id, expiry_date))
            return cursor.rowcount == 1

    def upsert_user_tokens(self, user_id: str, access_token: str, refresh_token: str,
                            token_expiry: datetime = None, scopes: str = None):
        """Store or update OAuth tokens for a user."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO user_tokens (user_id, access_token, refresh_token, token_expiry, scopes, updated_at)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   ON CONFLICT(user_id) DO UPDATE SET
                   access_token = excluded.access_token,
                   refresh_token = COALESCE(excluded.refresh_token, user_tokens.refresh_token),
                   token_expiry = excluded.token_expiry,
                   scopes = COALESCE(excluded.scopes, user_tokens.scopes),
                   updated_at = excluded.updated_at""",
                (user_id, access_token, refresh_token, token_expiry, scopes, datetime.now())
            )

    def get_user_tokens(self, user_id: str) -> Optional[Dict]:
        """Get OAuth tokens for a user."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM user_tokens WHERE user_id = %s", (user_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def record_gmail_grant_metadata(self, user_id: str, google_id: str,
                                    expires_in_seconds: Optional[int],
                                    status: str, consent_completed_at) -> bool:
        """Record grant metadata only if the account still owns this Google identity."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE user_tokens
                      SET gmail_grant_expires_in_seconds = %s,
                          gmail_grant_status = %s,
                          gmail_consent_completed_at = %s
                    WHERE user_id = %s
                      AND EXISTS (SELECT 1 FROM users u
                                   WHERE u.id = user_tokens.user_id
                                     AND u.google_id = %s)""",
                (expires_in_seconds, status, consent_completed_at, user_id, google_id))
            return cursor.rowcount == 1

    def list_gmail_grant_metadata(self) -> List[Dict]:
        """Read-only renewal results without exposing token values."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("""
                SELECT u.id AS user_id, u.email,
                       t.gmail_consent_completed_at,
                       t.gmail_grant_status,
                       t.gmail_grant_expires_in_seconds
                  FROM user_tokens t JOIN users u ON u.id = t.user_id
                 WHERE t.gmail_grant_status IS NOT NULL
              ORDER BY t.gmail_consent_completed_at DESC
            """)
            return [dict(row) for row in cursor.fetchall()]

    def delete_user_tokens(self, user_id: str):
        """Delete OAuth tokens for a user."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM user_tokens WHERE user_id = %s", (user_id,))

    # _token_snapshot_values is a pure-Python staticmethod (field order for
    # the compare-and-swap below) -- read off the SQLite class by name
    # rather than re-implemented (measurement-parity rule).

    def upsert_user_tokens_if_matches(
            self, user_id: str, access_token: str, refresh_token: str,
            token_expiry: datetime, scopes: str, expected: dict) -> bool:
        """Update tokens only when the stored row is the caller's snapshot.

        SQLite's `col IS ?` is null-safe equality against a bound param;
        Postgres has no bindable `IS`, so this is `IS NOT DISTINCT FROM %s`
        (the standard SQL null-safe comparator, verified against a real
        Postgres 16)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE user_tokens SET
                       access_token = %s,
                       refresh_token = COALESCE(%s, refresh_token),
                       token_expiry = %s,
                       scopes = COALESCE(%s, scopes),
                       updated_at = %s
                   WHERE user_id = %s
                     AND access_token IS NOT DISTINCT FROM %s
                     AND refresh_token IS NOT DISTINCT FROM %s
                     AND token_expiry IS NOT DISTINCT FROM %s
                     AND scopes IS NOT DISTINCT FROM %s
                     AND updated_at IS NOT DISTINCT FROM %s""",
                (access_token, refresh_token, token_expiry, scopes,
                 datetime.now(), user_id,
                 *_SQLiteDatabase._token_snapshot_values(expected)))
            return cursor.rowcount == 1

    def delete_user_tokens_if_matches(self, user_id: str,
                                      expected: dict) -> bool:
        """Delete only the exact token row a failed refresh attempted."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """DELETE FROM user_tokens
                   WHERE user_id = %s
                     AND access_token IS NOT DISTINCT FROM %s
                     AND refresh_token IS NOT DISTINCT FROM %s
                     AND token_expiry IS NOT DISTINCT FROM %s
                     AND scopes IS NOT DISTINCT FROM %s
                     AND updated_at IS NOT DISTINCT FROM %s""",
                (user_id, *_SQLiteDatabase._token_snapshot_values(expected)))
            return cursor.rowcount == 1

    def mark_reauth_required_if_no_tokens(self, user_id: str) -> bool:
        """Pause only while the account still has no stored credentials.
        Mirrors database.py's SQLite version (2026-09-14, `169e0937`)
        exactly, including minting reconnect_episode_id -- that commit
        never touched this file, so this twin (and mark_reauth_required's
        episode stamp below) had drifted since before the Postgres twin was
        deleted; fixed here rather than left drifted. Fail-safe -> False."""
        try:
            episode = str(uuid.uuid4())
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET reauth_required_at = %s, "
                    "reconnect_episode_id = COALESCE("
                    "NULLIF(reconnect_episode_id, ''), %s) "
                    "WHERE id = %s AND reauth_required_at IS NULL "
                    "AND NOT EXISTS (SELECT 1 FROM user_tokens "
                    "WHERE user_tokens.user_id = users.id)",
                    (datetime.now().isoformat(), episode, user_id))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] mark_reauth_required_if_no_tokens failed: {e}")
            return False

    # ============ STRIPE WEBHOOK IDEMPOTENCY ============
    # mark_stripe_event_processed is gotcha §2.3's `INSERT OR IGNORE` case:
    # translates directly to `ON CONFLICT (<pk>) DO NOTHING`, conflict
    # target = event_id (the table's declared PRIMARY KEY).

    def is_stripe_event_processed(self, event_id: str) -> bool:
        """True if we've already processed this Stripe event_id."""
        if not event_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM processed_stripe_events WHERE event_id = %s",
                (event_id,)
            )
            return cursor.fetchone() is not None

    def mark_stripe_event_processed(self, event_id: str, event_type: str = None):
        """Record that we processed this Stripe event_id so retries can
        be detected and skipped."""
        if not event_id:
            return
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO processed_stripe_events (event_id, event_type) "
                "VALUES (%s, %s) ON CONFLICT (event_id) DO NOTHING",
                (event_id, event_type or '')
            )

    # ============ PROCESSED EMAILS (dedupe ledger) ============
    # mark_email_processed is gotcha §2.3's `INSERT OR REPLACE` case — the
    # trickiest of the three upsert gotchas, translated to
    # `ON CONFLICT (email_id, user_id) DO UPDATE`. Note the same edge case
    # applies in both engines: `processed_emails`' PK is composite
    # (email_id, user_id), and when user_id is NULL ("legacy single-user
    # mode", see is_email_processed below), a NULL PK column never matches
    # an existing NULL for conflict-detection purposes in SQLite OR
    # Postgres — so this ON CONFLICT clause preserves the exact same
    # (pre-existing, not introduced by this migration) behavior: a NULL
    # user_id always inserts a fresh row rather than truly "replacing."

    def is_email_processed(self, email_id: str, user_id: str = None) -> bool:
        """Check if an email has already been processed."""
        with self._connection() as conn:
            cursor = conn.cursor()
            if user_id:
                cursor.execute(
                    "SELECT 1 FROM processed_emails WHERE email_id = %s AND user_id = %s",
                    (email_id, user_id)
                )
            else:
                cursor.execute(
                    "SELECT 1 FROM processed_emails WHERE email_id = %s",
                    (email_id,)
                )
            return cursor.fetchone() is not None

    def mark_email_processed(self, email_id: str, subject: str, sender: str,
                             user_id: str = None, disposition: str = None,
                             disposition_reason: str = None):
        """Mark an email as processed (i.e. CAPTURED into the digest pipeline).

        C1 source disposition ledger (Amendment C1): mirrors the SQLite
        Database.mark_email_processed. When `disposition` is passed, also record
        the terminal disposition + reason + timestamp; when None, the ledger
        columns are LEFT AS THEY WERE on a re-mark (the DO UPDATE SET list omits
        them), so a disposition written on an earlier scan survives a later
        no-disposition re-mark. Pure annotation of a captured row — never
        changes which emails get a row, so dedupe is unaffected."""
        with self._connection() as conn:
            cursor = conn.cursor()
            _now = datetime.now()
            if disposition is None:
                cursor.execute(
                    """INSERT INTO processed_emails
                       (email_id, user_id, subject, sender, processed_at)
                       VALUES (%s, %s, %s, %s, %s)
                       ON CONFLICT (email_id, user_id) DO UPDATE SET
                       subject = EXCLUDED.subject,
                       sender = EXCLUDED.sender,
                       processed_at = EXCLUDED.processed_at""",
                    (email_id, user_id, subject, sender, _now)
                )
            else:
                cursor.execute(
                    """INSERT INTO processed_emails
                       (email_id, user_id, subject, sender, processed_at,
                        disposition, disposition_reason, disposition_at)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (email_id, user_id) DO UPDATE SET
                       subject = EXCLUDED.subject,
                       sender = EXCLUDED.sender,
                       processed_at = EXCLUDED.processed_at,
                       disposition = EXCLUDED.disposition,
                       disposition_reason = EXCLUDED.disposition_reason,
                       disposition_at = EXCLUDED.disposition_at""",
                    (email_id, user_id, subject, sender, _now,
                     disposition, disposition_reason, _now)
                )

    def forget_processed_email_ids(self, user_id: str, gmail_ids) -> int:
        """RECOVER action for PROACTIVE RECALL: delete specific processed_emails
        dedup rows by gmail_id so the next scan re-ingests those exact emails.

        SQLite chunks to 400 ids per DELETE to stay under its bound-variable
        limit (one `?` per id). Postgres has no such per-statement placeholder
        cap here since the whole list travels as a single array parameter
        (`= ANY(%s)`), so one query covers any list size — not a behavior
        change, just no chunking needed for this driver.
        """
        ids = [g for g in (gmail_ids or []) if g]
        if not user_id or not ids:
            return 0
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM processed_emails "
                "WHERE user_id = %s AND email_id = ANY(%s)",
                (user_id, ids),
            )
            return cursor.rowcount

    # ============ CHILDREN ============

    def get_user_children(self, user_id: str) -> List[Dict]:
        """Get all children for a user.

        Exercises §2.8 for real: keywords/allergies/activities/nicknames/
        programs are JSON-encoded TEXT columns, decoded here exactly as
        database.py does — no schema change, same json.loads() on read.
        """
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM children WHERE user_id = %s ORDER BY name", (user_id,))
            children = []
            for row in cursor.fetchall():
                child = dict(row)
                # children.grade is TEXT here (migration 0059); SQLite's
                # INTEGER affinity handed readers an int for a digit grade.
                child['grade'] = coerce_stored_grade(child.get('grade'))
                for json_field in ('keywords', 'allergies', 'activities', 'nicknames', 'programs'):
                    if child.get(json_field):
                        try:
                            child[json_field] = json.loads(child[json_field])
                        except (TypeError, ValueError):
                            child[json_field] = []
                children.append(child)
            return children

    def add_child(self, user_id: str, name: str, school: str = None,
                  class_identifier: str = None, keywords: List[str] = None,
                  allergies: List[str] = None, activities: List[str] = None,
                  nicknames: List[str] = None, grade: int = None,
                  camp: str = None, programs: List[Dict] = None) -> str:
        """Add a child for a user. Write-time dedup via
        _resolve_to_existing_child (already translated — this method is
        defined later in this class body, which is fine; Python resolves
        self.method() at call time, not definition order). Also
        auto-dismisses any matching pending discovered_kids suggestion."""
        existing = self._resolve_to_existing_child(user_id, name)
        if existing:
            print(f"[add_child] dedup: incoming name={name!r} maps to "
                  f"existing child id={existing['id']} "
                  f"name={existing.get('name')!r}; returning existing id "
                  f"without insert")
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """UPDATE discovered_kids
                       SET status = 'added'
                       WHERE user_id = %s AND status = 'pending' AND LOWER(name) = LOWER(%s)""",
                    (user_id, name),
                )
            return existing['id']

        child_id = str(uuid.uuid4())
        try:
            from school_aliases import normalize_school_name
            school = normalize_school_name(school) if school else school
        except Exception as _e:
            print(f"[add_child] school normalize failed (non-fatal): {_e}")
        keywords_json = json.dumps(keywords) if keywords else None
        allergies_json = json.dumps(allergies) if allergies else None
        activities_json = json.dumps(activities) if activities else None
        nicknames_json = json.dumps(nicknames) if nicknames else None
        programs_json = json.dumps(programs) if programs else None
        programs_updated_at = datetime.now() if programs else None
        if programs:
            camp = _derive_camp_from_programs(programs)
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO children
                       (id, user_id, name, school, class_identifier,
                        keywords, allergies, activities, nicknames, grade,
                        camp, programs, programs_updated_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (child_id, user_id, name, school, class_identifier,
                 keywords_json, allergies_json, activities_json,
                 nicknames_json, grade, camp, programs_json, programs_updated_at)
            )
            cursor.execute(
                """UPDATE discovered_kids
                   SET status = 'added'
                   WHERE user_id = %s AND status = 'pending' AND LOWER(name) = LOWER(%s)""",
                (user_id, name),
            )
        return child_id

    def update_child(self, child_id: str, stamp_grade_confirmed: bool = False,
                     **kwargs):
        """Update a child's information. stamp_grade_confirmed: when True
        AND the update actually changes grade/current_grade, also stamps
        grade_confirmed_at — the double-advance guard (see database.py's
        docstring for the full rationale)."""
        allowed_fields = ['name', 'school', 'class_identifier', 'keywords',
                          'allergies', 'activities', 'nicknames', 'grade',
                          'current_grade', 'camp', 'programs', 'programs_updated_at']
        list_fields = {'keywords', 'allergies', 'activities', 'nicknames', 'programs'}
        if 'programs' in kwargs and isinstance(kwargs['programs'], list):
            kwargs['camp'] = _derive_camp_from_programs(kwargs['programs'])
            kwargs['programs_updated_at'] = datetime.now()
        if 'school' in kwargs and kwargs['school']:
            try:
                from school_aliases import normalize_school_name
                kwargs['school'] = normalize_school_name(kwargs['school'])
            except Exception as _e:
                print(f"[update_child] school normalize failed (non-fatal): {_e}")
        updates = {}
        for k, v in kwargs.items():
            if k in allowed_fields:
                if k in list_fields and isinstance(v, list):
                    updates[k] = json.dumps(v)
                else:
                    updates[k] = v
        if not updates:
            return

        with self._connection() as conn:
            cursor = self._dict_cursor(conn)

            stamp = False
            if stamp_grade_confirmed and (
                    'grade' in updates or 'current_grade' in updates):
                cursor.execute(
                    "SELECT grade, current_grade FROM children WHERE id = %s",
                    (child_id,),
                )
                row = cursor.fetchone()
                if row is not None:
                    if ('grade' in updates and updates['grade']
                            != coerce_stored_grade(row['grade'])):
                        stamp = True
                    if ('current_grade' in updates
                            and updates['current_grade'] != row['current_grade']):
                        stamp = True

            set_clause = ', '.join(f'{k} = %s' for k in updates.keys())
            values = list(updates.values())
            if stamp:
                set_clause += ', grade_confirmed_at = CURRENT_TIMESTAMP'
            values.append(child_id)
            cursor.execute(f"UPDATE children SET {set_clause} WHERE id = %s", values)

    def delete_child(self, child_id: str):
        """Delete a child."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM children WHERE id = %s", (child_id,))

    def get_sender_history_entities(self, user_id: str, days: int = 180) -> List[Dict]:
        """§2.4 catalog: datetime('now', '-N days') (inlined interval) ->
        (NOW() AT TIME ZONE 'UTC') + INTERVAL '-N days'."""
        if not user_id:
            return []
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                f"""SELECT pe.sender       AS sender,
                           ee.child_name   AS child_name,
                           ee.last_seen    AS last_seen
                    FROM extracted_entities ee
                    JOIN processed_emails pe
                      ON pe.email_id = ee.source_email_id
                     AND pe.user_id  = ee.user_id
                    WHERE ee.user_id = %s
                      AND ee.source_email_id IS NOT NULL
                      AND ee.source_email_id != ''
                      AND ee.last_seen >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days)} days'""",
                (user_id,),
            )
            return [dict(row) for row in cursor.fetchall()]

    # ============ KID_PROFILES ============

    def update_kid_profile(self, user_id: str, child_name: str,
                           school: str = None, teacher: str = None,
                           grade: str = None, classroom: str = None,
                           activities: list = None,
                           source_email_id: str = None,
                           resolution_source: str = None,
                           resolution_detail: str = None) -> str:
        """Upsert a kid_profiles row. Latest non-empty signal wins;
        activities MERGE with the existing JSON list (deduped, case-
        insensitive) instead of replacing. Routes child_name through
        _resolve_canonical_kid_name (already translated) so parser
        variants upsert the registered kid's existing profile. Multi-kid
        comma values recurse per kid — unchanged from database.py.

        resolution_source/resolution_detail record HOW this write's kid was
        determined (audit-only, never read to make a decision) — mirrors the
        SQLite side, migration 0009."""
        kid = (child_name or '').strip()
        if not kid:
            return ''
        if ',' in kid:
            _last = ''
            _seen = set()
            for _part in kid.split(','):
                _toks = _part.strip().split()
                if not _toks:
                    continue
                _first = _toks[0]
                if _first.lower() in _seen:
                    continue
                _seen.add(_first.lower())
                _last = self.update_kid_profile(
                    user_id, _first, school=school, teacher=teacher,
                    grade=grade, classroom=classroom, activities=activities,
                    source_email_id=source_email_id,
                    resolution_source=resolution_source,
                    resolution_detail=resolution_detail)
            return _last
        canonical = self._resolve_canonical_kid_name(user_id, kid)
        if canonical and canonical != kid:
            print(f"[update_kid_profile] canonicalize: raw={kid!r} -> "
                  f"{canonical!r} (user={user_id})")
            kid = canonical
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM kid_profiles WHERE user_id = %s AND child_name = %s",
                (user_id, kid),
            )
            row = cursor.fetchone()
            if row:
                existing_activities = []
                if row['current_activities']:
                    try:
                        existing_activities = json.loads(row['current_activities']) or []
                    except Exception:
                        existing_activities = []
                merged_activities = list(existing_activities)
                if activities:
                    seen = {a.lower() for a in merged_activities}
                    for a in activities:
                        a_clean = (a or '').strip()
                        if a_clean and a_clean.lower() not in seen:
                            merged_activities.append(a_clean)
                            seen.add(a_clean.lower())
                updates = {}
                if school and school.strip():
                    updates['current_school'] = school.strip()
                if teacher and teacher.strip():
                    updates['current_teacher'] = teacher.strip()
                if grade and grade.strip():
                    updates['current_grade'] = grade.strip()
                if classroom and classroom.strip():
                    updates['current_classroom'] = classroom.strip()
                if merged_activities != existing_activities:
                    updates['current_activities'] = json.dumps(merged_activities)
                if source_email_id:
                    updates['last_source_email_id'] = source_email_id
                if updates and resolution_source:
                    updates['last_resolution_source'] = resolution_source
                    updates['last_resolution_detail'] = resolution_detail
                if updates:
                    set_parts = []
                    values = []
                    for k, v in updates.items():
                        set_parts.append(f"{k} = %s")
                        values.append(v)
                    set_parts.append("updated_at = CURRENT_TIMESTAMP")
                    cursor.execute(
                        f"UPDATE kid_profiles SET {', '.join(set_parts)} WHERE id = %s",
                        values + [row['id']],
                    )
                return row['id']
            new_id = str(uuid.uuid4())
            cursor.execute(
                """INSERT INTO kid_profiles
                   (id, user_id, child_name, current_school, current_teacher,
                    current_grade, current_classroom, current_activities,
                    last_source_email_id, last_resolution_source,
                    last_resolution_detail)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (new_id, user_id, kid,
                 (school or '').strip() or None,
                 (teacher or '').strip() or None,
                 (grade or '').strip() or None,
                 (classroom or '').strip() or None,
                 json.dumps(activities or []) if activities else None,
                 source_email_id, resolution_source, resolution_detail),
            )
            return new_id

    def get_kid_profile(self, user_id: str, child_name: str) -> Optional[Dict]:
        """Return the kid_profiles row for a kid, or None if not yet built."""
        kid = (child_name or '').strip()
        if not kid:
            return None
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM kid_profiles WHERE user_id = %s AND child_name = %s",
                (user_id, kid),
            )
            row = cursor.fetchone()
            if not row:
                return None
            d = dict(row)
            if d.get('current_activities'):
                try:
                    d['current_activities'] = json.loads(d['current_activities']) or []
                except Exception:
                    d['current_activities'] = []
            else:
                d['current_activities'] = []
            return d

    def get_pending_or_dismissed_discovered_kid_names(self, user_id: str) -> List[str]:
        """Return lowercased names of this user's discovered_kids whose
        status is pending OR dismissed. Used by _resolve_to_existing_child's
        tier 4 (nickname dictionary) guard 2."""
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT name FROM discovered_kids
                       WHERE user_id = %s
                         AND status IN ('pending', 'dismissed')
                         AND name IS NOT NULL
                         AND TRIM(name) != ''""",
                    (user_id,),
                )
                return [
                    (r[0] or '').strip().lower()
                    for r in cursor.fetchall()
                    if r[0] and r[0].strip()
                ]
        except Exception as e:
            print(f"[DB] get_pending_or_dismissed_discovered_kid_names "
                  f"failed for user_id={user_id!r}: {e}")
            return []

    def _resolve_to_existing_child(self, user_id: str, raw_name: str):
        """Find the existing children row that should represent an incoming
        kid name, or None if no row matches. Four-tier resolution — see
        database.py's docstring for the full rationale (exact match,
        first-token match, keyword/nickname-column match, nickname
        dictionary with the pending/dismissed guard). Pure Python logic
        over already-translated get_user_children /
        get_pending_or_dismissed_discovered_kid_names — no new SQL here."""
        if not user_id or not raw_name:
            return None
        raw = raw_name.strip()
        if not raw:
            return None
        raw_lower = raw.lower()
        raw_tokens = raw_lower.split()
        raw_first_token = raw_tokens[0] if raw_tokens else ''

        children = self.get_user_children(user_id)
        if not children:
            return None

        for c in children:
            if (c.get('name') or '').strip().lower() == raw_lower:
                return c

        ft_matches = []
        for c in children:
            n = (c.get('name') or '').strip().lower()
            n_first = n.split()[0] if n else ''
            if n_first and raw_first_token and n_first == raw_first_token:
                ft_matches.append(c)
        if ft_matches:
            ft_matches.sort(key=lambda c: (c.get('name') or '').lower())
            ft_matches.sort(key=lambda c: -(len(c.get('name') or '')))
            ft_matches.sort(key=lambda c: c.get('created_at') or '', reverse=True)
            return ft_matches[0]

        for c in children:
            for column in ('keywords', 'nicknames'):
                kws = c.get(column) or []
                if isinstance(kws, list):
                    for k in kws:
                        if isinstance(k, str) and k.strip().lower() == raw_lower:
                            return c
                elif isinstance(kws, str):
                    for k in kws.split(','):
                        if k.strip().lower() == raw_lower:
                            return c

        try:
            from kid_nicknames import find_class
            equiv_class = find_class(raw_lower)
        except Exception as e:
            print(f"[resolver] dictionary lookup failed (continuing): {e}")
            equiv_class = None
        if equiv_class:
            matched_children = []
            for c in children:
                n = (c.get('name') or '').strip().lower()
                if not n:
                    continue
                n_first = n.split()[0] if n else ''
                if n in equiv_class or n_first in equiv_class:
                    matched_children.append(c)
            if len(matched_children) == 1:
                pending_or_dismissed = self.get_pending_or_dismissed_discovered_kid_names(user_id)
                pending_lower_set = set(pending_or_dismissed)
                if not (equiv_class & pending_lower_set):
                    return matched_children[0]

        return None

    def _resolve_canonical_kid_name(self, user_id: str, raw_name: str) -> str:
        """Map an incoming kid name to the canonical name registered for
        that kid in the children table. Passthrough when no children row
        matches."""
        matched = self._resolve_to_existing_child(user_id, raw_name)
        if matched and matched.get('name'):
            return matched['name']
        return raw_name

    def _canonicalize_for_write(self, user_id: str, raw_name: str,
                                 log_prefix: str = 'resolver') -> str:
        """Thin wrapper around _resolve_canonical_kid_name for batch write
        paths. Short-circuits on sentinel attributions and handles
        multi-kid comma values by canonicalizing each name and rejoining."""
        if not raw_name:
            return raw_name
        if raw_name.strip().lower() in ('family', 'both', 'unknown', ''):
            return raw_name
        if ',' in raw_name:
            seen = []
            for p in (x.strip() for x in raw_name.split(',') if x.strip()):
                c = self._resolve_canonical_kid_name(user_id, p) or p
                if c and c not in seen:
                    seen.append(c)
            return ','.join(seen) if seen else raw_name
        canonical = self._resolve_canonical_kid_name(user_id, raw_name)
        if canonical and canonical != raw_name:
            print(f"[{log_prefix}] canonicalize: raw={raw_name!r} -> "
                  f"{canonical!r} (user={user_id})")
        return canonical

    # ============ PENDING_EVENTS ============

    def add_pending_event(self, event_id: str, title: str, start_time: str,
                          end_time: str = None, description: str = None,
                          all_day: bool = False, child_name: str = None,
                          source_email_id: str = None, user_id: str = None,
                          source_subject: str = None, source_sender: str = None,
                          memory_type: str = 'durable',
                          activity_type: str = None,
                          priority: bool = False,
                          thread_id: str = '',
                          event_group_id: int = None,
                          date_authority: int = None,
                          attribution_evidence: str = None,
                          date_stripped: bool = False,
                          door_kid_source: str = None,
                          date_resolved: str = None,
                          date_span_ok: int = None,
                          source_series_key: str = None,
                          series_key_evidence: str = None,
                          source_mailbox_user_id: str = None,
                          school_calendar_key: str = None,
                          school_calendar_audience: str = None) -> str:
        """Add a calendar event pending user confirmation. Deliberately
        deferred out of the first pending_events batch (see this file's
        bottom-of-file note) because of this dependency chain — now
        translated: child-name canonicalization
        (_canonicalize_for_write -> _resolve_to_existing_child), the
        title-cleaner (title_utils, pure Python, imported as-is), the
        re-scan drift-dedup pass (§2.4 catalog: datetime('now', '-5
        minutes') -> (NOW() AT TIME ZONE 'UTC') + INTERVAL), and the
        INSERT OR IGNORE -> ON CONFLICT translation against the
        idx_pending_events_dedup EXPRESSION index (verified directly
        against real Postgres before writing this — Postgres's ON
        CONFLICT target must list the same expressions the index was
        built on, not just a constraint name)."""
        if user_id and child_name:
            child_name = self._canonicalize_for_write(
                user_id, child_name, log_prefix='add_pending_event'
            )
        school_calendar_key = str(school_calendar_key or '').strip() or None
        if school_calendar_key and (not user_id or source_email_id
                or (source_subject or '').strip().lower() != 'published school calendar'):
            raise ValueError('school calendar scope requires a synthetic calendar source')
        if source_series_key and not _valid_source_series_key(
                source_series_key, series_key_evidence):
            source_series_key = series_key_evidence = None
        try:
            from briefing_upgrades import enabled_for_user
            _briefing_pilot=enabled_for_user(self,user_id)
        except Exception:
            _briefing_pilot=False
        _series_dismissed_at = None
        _series_stop_id = _series_correction_id = None
        _series_original_child = child_name
        if user_id and source_series_key and series_key_evidence:
            with self._connection() as conn:
                cur = self._dict_cursor(conn)
                cur.execute("""SELECT decision_id,decision_action,new_child
                    FROM parent_item_decisions WHERE user_id=%s AND scope='series'
                      AND source_series_key=%s AND undone_at IS NULL
                      AND COALESCE(lower(trim(series_subject_child)),'')=COALESCE(lower(trim(%s)),'')
                    ORDER BY sequence_id DESC LIMIT 1""",
                    (user_id,source_series_key,child_name))
                d = cur.fetchone()
                if d and d['decision_action']=='stop':
                    _series_stop_id=d['decision_id']; _series_dismissed_at=datetime.now()
                elif d and d['decision_action']=='correct':
                    _series_correction_id=d['decision_id']; child_name=d['new_child']

        # A reparse of the exact source occurrence cannot mint a second row
        # merely because the parser repeated the old date or kid. The saved
        # parent decision owns that row until undone (mirror of
        # database.py's add_pending_event).
        if user_id and source_email_id and title:
            with self._connection() as conn:
                cur = self._dict_cursor(conn)
                cur.execute(
                    """SELECT d.item_id FROM parent_item_decisions d
                       JOIN pending_events e ON e.event_id=d.item_id
                       WHERE d.user_id=%s AND d.item_kind='event'
                         AND d.source_email_id=%s AND d.title_normalized=%s
                         AND ((COALESCE(lower(trim(d.old_child)), '') = COALESCE(lower(trim(%s)), '')
                               AND substr(COALESCE(d.old_date,''),1,10)=substr(COALESCE(%s,''),1,10))
                              OR (COALESCE(lower(trim(d.new_child)), '') = COALESCE(lower(trim(%s)), '')
                                  AND substr(COALESCE(d.new_date,''),1,10)=substr(COALESCE(%s,''),1,10)))
                         AND d.undone_at IS NULL
                       ORDER BY d.sequence_id DESC LIMIT 1""",
                    (user_id, source_email_id, _normalize_event_title(title),
                     child_name, start_time, child_name, start_time))
                decided = cur.fetchone()
                if decided:
                    return decided['item_id']

        if user_id and source_email_id and (not source_subject or not source_sender):
            try:
                with self._connection() as conn:
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT subject, sender FROM processed_emails "
                        "WHERE email_id = %s AND user_id = %s LIMIT 1",
                        (source_email_id, source_mailbox_user_id or user_id)
                    )
                    row = cur.fetchone()
                if row:
                    fetched_subject, fetched_sender = row[0], row[1]
                    if not source_subject and fetched_subject:
                        source_subject = fetched_subject
                    if not source_sender and fetched_sender:
                        source_sender = fetched_sender
            except Exception as e:
                print(
                    f"[add_pending_event source-stitcher] lookup failed "
                    f"for email_id={source_email_id!r} user={user_id!r}: "
                    f"exc_type={type(e).__name__} exc={e!r}"
                )

        if user_id and title:
            try:
                from title_utils import clean_event_title
                children = self.get_user_children(user_id) or []
                roster: list = []
                seen_lower: set = set()
                for c in children:
                    n = (c.get('name') or '').strip()
                    if not n:
                        continue
                    if n.lower() not in seen_lower:
                        seen_lower.add(n.lower())
                        roster.append(n)
                    first = n.split()[0]
                    if first and first.lower() not in seen_lower:
                        seen_lower.add(first.lower())
                        roster.append(first)
                new_title, matched_name, matched_generic = clean_event_title(
                    title, roster
                )
                if new_title != title:
                    print(
                        f"[add_pending_event title-cleaner] "
                        f"matched_name={matched_name!r} "
                        f"matched_generic={matched_generic!r} "
                        f"old_title={title!r} new_title={new_title!r}"
                    )
                    title = new_title
                if matched_name:
                    matched_first = matched_name.split()[0].lower()
                    canonical_matches: list = []
                    for c in children:
                        cname = (c.get('name') or '').strip()
                        if not cname:
                            continue
                        if (cname.lower() == matched_name.lower()
                                or cname.split()[0].lower() == matched_first):
                            if cname not in canonical_matches:
                                canonical_matches.append(cname)
                    if len(canonical_matches) > 1:
                        print(
                            f"[add_pending_event kid-resolver WARN] "
                            f"prefix {matched_name!r} matches multiple "
                            f"registered kids {canonical_matches!r} — "
                            f"keeping title-strip but skipping child_name "
                            f"override (was={child_name!r})"
                        )
                    elif canonical_matches:
                        canonical = canonical_matches[0]
                        kid_first = ((child_name or '').strip().split() or [''])[0].lower()
                        if kid_first != canonical.split()[0].lower():
                            print(
                                f"[add_pending_event kid-resolver] "
                                f"override child_name {child_name!r} -> "
                                f"{canonical!r} (title prefix said "
                                f"{matched_name!r})"
                            )
                            child_name = canonical
            except Exception as e:
                print(
                    f"[add_pending_event title-cleaner] failed for "
                    f"user={user_id!r} title={title!r}: "
                    f"exc_type={type(e).__name__} exc={e!r}"
                )

        date_part = (start_time or '')[:10]
        if school_calendar_key:
            school_calendar_audience = school_calendar_audience or json.dumps([child_name or ''])
            identity = json.dumps([str(user_id), school_calendar_key, date_part,
                                   title or '', school_calendar_audience])
            event_id = str(uuid.uuid5(uuid.NAMESPACE_URL,
                                     'dailynest:school-calendar:' + identity))

        # Re-scan drift dedup. §2.4 catalog: datetime('now', '-5 minutes')
        # -> (NOW() AT TIME ZONE 'UTC') + INTERVAL '-5 minutes'.
        if user_id and source_email_id and date_part:
            normalized_new = _normalize_event_title(title)
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    """SELECT event_id, title, description, start_time,
                              source_subject, source_sender
                       FROM pending_events
                       WHERE user_id = %s AND source_email_id = %s
                         AND substr(start_time, 1, 10) != %s
                         AND created_at < (NOW() AT TIME ZONE 'UTC') + INTERVAL '-5 minutes'
                       ORDER BY created_at ASC""",
                    (user_id, source_email_id, date_part),
                )
                for row in cursor.fetchall():
                    if _events_are_similar(
                        _normalize_event_title(row['title']),
                        normalized_new,
                        raw_a=row['title'] or '',
                        raw_b=title or '',
                    ):
                        updates = {}
                        if len(description or '') > len(row['description'] or ''):
                            updates['description'] = description
                        if len(title or '') > len(row['title'] or ''):
                            updates['title'] = title
                        if source_subject and not row['source_subject']:
                            updates['source_subject'] = source_subject
                        if source_sender and not row['source_sender']:
                            updates['source_sender'] = source_sender
                        updates = _refuse_honoree_mismatch_updates(
                            updates, row['title'], row['description'],
                            event_id=row['event_id'])
                        if updates:
                            set_clause = ', '.join(f'{k} = %s' for k in updates.keys())
                            cursor.execute(
                                f"UPDATE pending_events SET {set_clause} WHERE event_id = %s",
                                list(updates.values()) + [row['event_id']],
                            )
                        print(
                            f"[add_pending_event rescan-drift] kept first-seen "
                            f"{(row['start_time'] or '')[:10]} title={row['title']!r}; "
                            f"dropped drifted copy dated {date_part} "
                            f"(email={source_email_id})"
                        )
                        _maybe_resurrect_hidden_row(
                            cursor, 'pending_events', 'event_id',
                            row['event_id'])
                        # DEDUP_REVIVE_BLANK_VISIBLE — shared helper, see
                        # database.py's rescan-drift fold.
                        _maybe_unconfirm_blank_survivor(
                            cursor, 'pending_events', 'event_id',
                            row['event_id'], _kid_scope_set(child_name),
                            door_kid_source, placeholder='%s')
                        return row['event_id']

        # Dedupe: fuzzy-similar event already exists for this user/date.
        if user_id and date_part and not school_calendar_key:
            normalized_new = _normalize_event_title(title)
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                if _briefing_pilot:
                    cursor.execute(
                        """SELECT event_id, title, description, date_authority, source_subject, source_sender
                           FROM pending_events
                           WHERE user_id = %s AND substr(start_time, 1, 10) = %s
                             AND school_calendar_key IS NULL
                             AND COALESCE(lower(trim(child_name)),'')=COALESCE(lower(trim(%s)),'')""",
                        (user_id, date_part, child_name)
                    )
                else:
                    cursor.execute(
                        """SELECT event_id, title, description, date_authority, source_subject, source_sender
                           FROM pending_events
                           WHERE user_id = %s AND substr(start_time, 1, 10) = %s
                             AND school_calendar_key IS NULL""",
                        (user_id, date_part)
                    )
                for row in cursor.fetchall():
                    if _events_are_similar(
                        _normalize_event_title(row['title']),
                        normalized_new,
                        raw_a=row['title'] or '',
                        raw_b=title or '',
                    ):
                        existing_desc = row['description'] or ''
                        new_desc = description or ''
                        updates = {}
                        if len(new_desc) > len(existing_desc):
                            updates['description'] = new_desc
                        if len(title or '') > len(row['title'] or ''):
                            updates['title'] = title
                        if source_subject and not row['source_subject']:
                            updates['source_subject'] = source_subject
                        if source_sender and not row['source_sender']:
                            updates['source_sender'] = source_sender
                        _ex_auth = row.get('date_authority')
                        if date_authority is not None and (
                                _ex_auth is None or date_authority > _ex_auth):
                            updates['date_authority'] = date_authority
                        updates = _refuse_honoree_mismatch_updates(
                            updates, row['title'], row['description'],
                            event_id=row['event_id'])
                        if updates:
                            set_clause = ', '.join(f'{k} = %s' for k in updates.keys())
                            cursor.execute(
                                f"UPDATE pending_events SET {set_clause} WHERE event_id = %s",
                                list(updates.values()) + [row['event_id']]
                            )
                        _maybe_resurrect_hidden_row(
                            cursor, 'pending_events', 'event_id',
                            row['event_id'])
                        # DEDUP_REVIVE_BLANK_VISIBLE — shared helper, see
                        # database.py's same-date fold.
                        _maybe_unconfirm_blank_survivor(
                            cursor, 'pending_events', 'event_id',
                            row['event_id'], _kid_scope_set(child_name),
                            door_kid_source, placeholder='%s')
                        return row['event_id']

        try:
            from activity_normalize import demote_overtagged_camp
            activity_type = demote_overtagged_camp(title, activity_type, source_sender)
        except Exception:
            pass

        with self._connection() as conn:
            cursor = conn.cursor()
            # Both the normal email index and the school-scoped partial index
            # may reject a duplicate. Recover through the matching scope below;
            # email identity includes child/clock, published dates use school/day.
            date_expr = _pending_events_occurrence_sql('%s')
            title_expr = _pending_events_title_sql('%s')
            date_col_expr = _pending_events_occurrence_sql('start_time')
            child_col_expr = _pending_events_child_sql('child_name')
            title_col_expr = _pending_events_title_sql('title')
            _door = (door_kid_source or '').strip() or None
            _date_res = (date_resolved or '').strip() or None
            _span = None if date_span_ok is None else (1 if date_span_ok else 0)
            cursor.execute(
                f"""INSERT INTO pending_events
                   (event_id, user_id, title, description, start_time, end_time,
                    all_day, child_name, source_email_id, source_subject,
                    source_sender, memory_type, activity_type, priority,
                    thread_id, event_group_id, date_authority,
                    attribution_evidence, date_stripped,
                    door_kid_source, date_resolved, date_span_ok,
                    source_series_key, series_key_evidence, dismissed_at, source_mailbox_user_id,
                    school_calendar_key, school_calendar_audience)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   ON CONFLICT
                   DO NOTHING""",
                (event_id, user_id, title, description, start_time, end_time,
                 1 if all_day else 0, child_name, source_email_id,
                 source_subject, source_sender,
                 memory_type if memory_type in ('transactional', 'durable', 'milestone', 'schedule_change') else 'durable',
                 activity_type, 1 if priority else 0,
                 thread_id, event_group_id, date_authority,
                 attribution_evidence, 1 if date_stripped else 0,
                 _door, _date_res, _span, source_series_key, series_key_evidence,
                 _series_dismissed_at, source_mailbox_user_id, school_calendar_key,
                 school_calendar_audience)
            )
            _inserted = cursor.rowcount > 0
            if _inserted and _series_stop_id:
                cursor.execute("""INSERT INTO parent_decision_targets
                    (decision_id,item_kind,item_id,old_dismissed_at,applied_dismissed_at)
                    VALUES (%s,'event',%s,NULL,%s) ON CONFLICT DO NOTHING""",
                    (_series_stop_id,event_id,_series_dismissed_at))
            if _inserted and _series_correction_id:
                cursor.execute("""INSERT INTO parent_decision_targets
                    (decision_id,item_kind,item_id,old_child,applied_child)
                    VALUES (%s,'event',%s,%s,%s) ON CONFLICT DO NOTHING""",
                    (_series_correction_id,event_id,_series_original_child,child_name))
            if not _inserted:
                if school_calendar_key:
                    cursor.execute(
                        "SELECT event_id FROM pending_events WHERE user_id=%s "
                        "AND school_calendar_key=%s AND "
                        f"{_pending_events_date_sql('start_time')}=%s AND {title_col_expr}={title_expr} "
                        "AND coalesce(school_calendar_audience,'')=coalesce(%s,'') LIMIT 1",
                        (user_id, school_calendar_key, date_part, title, school_calendar_audience))
                    existing = cursor.fetchone()
                    return existing[0] if existing else None
                recovery_sql = (
                    "SELECT event_id FROM pending_events "
                    "WHERE user_id = %s AND school_calendar_key IS NULL "
                    f"  AND {date_col_expr} = {date_expr} "
                    f"  AND {child_col_expr} = {_pending_events_child_sql('%s')} "
                    f"  AND {title_col_expr} = {title_expr} "
                    "LIMIT 1"
                )
                cursor.execute(recovery_sql, (user_id, start_time, child_name, title))
                existing = cursor.fetchone()
                print(
                    f"[add_pending_event] dedup recovery: user={user_id} "
                    f"date={(start_time or '')[:10]} title={(title or '')!r}"
                )
                if existing and existing[0]:
                    _maybe_resurrect_hidden_row(
                        cursor, 'pending_events', 'event_id', existing[0])
                    return existing[0]
            return event_id

    def persist_digest_control_row(self, user_id, kind, row, proposed_id):
        from digest_control_rows import persist_control_row
        return persist_control_row(self, user_id, kind, row, proposed_id, postgres=True)

    def upsert_discovered_kid(self, user_id: str, name: str,
                              inferred_school: str = None,
                              sample_subjects: List[str] = None) -> str:
        name = (name or '').strip()
        if not name:
            return ''
        norm_name = name.lower()
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM discovered_kids WHERE user_id = %s AND LOWER(name) = %s",
                (user_id, norm_name),
            )
            row = cursor.fetchone()
            if row:
                row = dict(row)
                if row['status'] != 'pending':
                    return row['id']
                existing_samples = []
                if row.get('sample_subjects'):
                    try:
                        existing_samples = json.loads(row['sample_subjects'])
                    except (TypeError, ValueError):
                        existing_samples = []
                merged = list(dict.fromkeys(existing_samples + (sample_subjects or [])))[:5]
                new_school = row.get('inferred_school')
                if not new_school and inferred_school:
                    new_school = inferred_school
                cursor.execute(
                    """UPDATE discovered_kids
                       SET mention_count = mention_count + 1,
                           last_seen = CURRENT_TIMESTAMP,
                           sample_subjects = %s,
                           inferred_school = %s
                       WHERE id = %s""",
                    (json.dumps(merged) if merged else None, new_school, row['id']),
                )
                return row['id']
            else:
                new_id = str(uuid.uuid4())
                cursor.execute(
                    """INSERT INTO discovered_kids
                          (id, user_id, name, inferred_school, mention_count, sample_subjects)
                       VALUES (%s, %s, %s, %s, 1, %s)""",
                    (new_id, user_id, name, inferred_school,
                     json.dumps(sample_subjects[:5]) if sample_subjects else None),
                )
                return new_id

    def count_pending_events_per_child(self, user_id: str) -> Dict[str, int]:
        """Return {lowercased_name: event_count} for distinct kid names in
        pending_events for this user."""
        out: Dict[str, int] = {}
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT LOWER(TRIM(child_name)) AS name_lower,
                              COUNT(*) AS cnt
                       FROM pending_events
                       WHERE user_id = %s
                         AND child_name IS NOT NULL
                         AND TRIM(child_name) != ''
                         AND LOWER(TRIM(child_name)) NOT IN ('family','unknown','both')
                       GROUP BY LOWER(TRIM(child_name))""",
                    (user_id,),
                )
                for row in cursor.fetchall():
                    nl, cnt = row[0], row[1]
                    if nl and cnt:
                        out[nl] = int(cnt)
        except Exception as e:
            print(f"[DB] count_pending_events_per_child failed: {e}")
        return out

    def find_pending_event_id(self, user_id: str, title: str, date_iso: str) -> Optional[str]:
        """Reverse lookup an event_id by (user_id, fuzzy title, date)."""
        if not user_id or not title or not date_iso:
            return None
        date_part = (date_iso or '')[:10]
        normalized_new = _normalize_event_title(title)
        if not normalized_new or not date_part:
            return None
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT event_id, title FROM pending_events
                   WHERE user_id = %s AND substr(start_time, 1, 10) = %s""",
                (user_id, date_part),
            )
            for row in cursor.fetchall():
                if _events_are_similar(
                    _normalize_event_title(row['title']),
                    normalized_new,
                    raw_a=row['title'] or '',
                    raw_b=title or '',
                ):
                    return row['event_id']
        return None

    def get_pending_event(self, event_id: str) -> Optional[Dict]:
        """Get a pending event by ID."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM pending_events WHERE event_id = %s", (event_id,)
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_unconfirmed_events(self, user_id: str, limit: int = 10) -> List[Dict]:
        """Get pending events that haven't been added to calendar yet.

        §2.4 catalog: date('now') -> (NOW() AT TIME ZONE 'UTC')::date. Then
        an EXTRA cast to ::text: start_time is a TEXT column (not a real
        date/timestamp — see §1's schema), and Postgres refuses to compare
        text to date directly ("operator does not exist: text >= date"),
        unlike SQLite's dynamic typing which happily does the comparison as
        plain strings. Casting the computed side to ::text reproduces
        SQLite's actual lexicographic-string-comparison behavior exactly,
        rather than switching to a real date comparison that behaves
        differently at the edges. Found by this test failing, not by
        inspection — see §2.4's catalog update.
        """
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT * FROM pending_events
                   WHERE user_id = %s AND confirmed = 0
                   AND start_time >= (NOW() AT TIME ZONE 'UTC')::date::text
                   AND dismissed_at IS NULL
                   ORDER BY start_time ASC LIMIT %s""",
                (user_id, limit)
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_dismissed_titles(self, user_id: str, limit: int = 400) -> list:
        """Durable-dismiss support: titles/tasks of the user's recently
        DISMISSED items from BOTH pending_events and action_items."""
        out = []
        with self._connection() as conn:
            cur = self._dict_cursor(conn)
            cur.execute(
                """SELECT title FROM pending_events
                   WHERE user_id = %s AND dismissed_at IS NOT NULL
                   ORDER BY dismissed_at DESC LIMIT %s""", (user_id, limit))
            out.extend((r['title'] or '') for r in cur.fetchall())
            cur.execute(
                """SELECT task FROM action_items
                   WHERE user_id = %s AND dismissed_at IS NOT NULL
                   ORDER BY dismissed_at DESC LIMIT %s""", (user_id, limit))
            out.extend((r['task'] or '') for r in cur.fetchall())
        return [t for t in out if t]

    def get_dismissed_items(self, user_id: str, limit: int = 400) -> list:
        """Like get_dismissed_titles but carries kid + kind so the
        durable-dismiss match can be KID-SCOPED and TYPE-AWARE."""
        out = []
        with self._connection() as conn:
            cur = self._dict_cursor(conn)
            cur.execute(
                """SELECT title, child_name FROM pending_events
                   WHERE user_id = %s AND dismissed_at IS NOT NULL
                   ORDER BY dismissed_at DESC LIMIT %s""", (user_id, limit))
            out.extend({'title': r['title'] or '', 'kid': r['child_name'], 'kind': 'event'}
                       for r in cur.fetchall())
            cur.execute(
                """SELECT task, child_name FROM action_items
                   WHERE user_id = %s AND dismissed_at IS NOT NULL
                   ORDER BY dismissed_at DESC LIMIT %s""", (user_id, limit))
            out.extend({'title': r['task'] or '', 'kid': r['child_name'], 'kind': 'action'}
                       for r in cur.fetchall())
        return [d for d in out if d['title']]

    def get_dismissed_items_detailed(self, user_id: str, days: int = 60,
                                     limit: int = 400) -> list:
        """Dismissed events + action items for the "Dismissed items" restore
        page.

        §2.4 catalog: datetime('now', ?) -> (NOW() AT TIME ZONE 'UTC') +
        %s::interval, reusing SQLite's exact signed-interval string.
        """
        out = []
        with self._connection() as conn:
            cur = self._dict_cursor(conn)
            cur.execute(
                """SELECT event_id AS id, title, child_name, start_time,
                          dismissed_at
                   FROM pending_events
                   WHERE user_id = %s AND dismissed_at IS NOT NULL
                     AND dismissed_at >= (NOW() AT TIME ZONE 'UTC') + %s::interval
                   ORDER BY dismissed_at DESC LIMIT %s""",
                (user_id, f'-{int(days)} days', limit))
            for r in cur.fetchall():
                out.append({
                    'id': r['id'], 'kind': 'event',
                    'title': (r['title'] or '').strip(),
                    'kid': r['child_name'],
                    'item_date': (r['start_time'] or '')[:10] or None,
                    'dismissed_at': r['dismissed_at'],
                })
            cur.execute(
                """SELECT item_id AS id, task, child_name, deadline,
                          dismissed_at
                   FROM action_items
                   WHERE user_id = %s AND dismissed_at IS NOT NULL
                     AND dismissed_at >= (NOW() AT TIME ZONE 'UTC') + %s::interval
                   ORDER BY dismissed_at DESC LIMIT %s""",
                (user_id, f'-{int(days)} days', limit))
            for r in cur.fetchall():
                out.append({
                    'id': r['id'], 'kind': 'action',
                    'title': (r['task'] or '').strip(),
                    'kid': r['child_name'],
                    'item_date': (r['deadline'] or '')[:10] or None,
                    'dismissed_at': r['dismissed_at'],
                })
        out = [d for d in out if d['title']]
        out.sort(key=lambda d: d.get('dismissed_at') or '', reverse=True)
        return out

    def get_imminent_dismissed_events(self, user_id: str,
                                      start_date: str, end_date: str) -> list:
        """Imminence override: DISMISSED pending_events whose date falls in
        [start_date, end_date]."""
        with self._connection() as conn:
            cur = self._dict_cursor(conn)
            cur.execute(
                """SELECT * FROM pending_events
                   WHERE user_id = %s AND dismissed_at IS NOT NULL
                     AND substr(start_time, 1, 10) >= %s
                     AND substr(start_time, 1, 10) <= %s""",
                (user_id, start_date, end_date))
            return [dict(r) for r in cur.fetchall()]

    def get_pipeline_stored_since(self, user_id: str, since_utc_iso: str) -> Dict:
        """Mirror of database.py's get_pipeline_stored_since. `start_time`
        and `deadline` are TEXT columns on both backends, so the [:10]
        slicing behaves identically."""
        events, actions = [], []
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "SELECT title, start_time, child_name FROM pending_events "
                    "WHERE user_id = %s AND created_at >= %s "
                    "AND dismissed_at IS NULL", (user_id, since_utc_iso))
                for title, start_time, child in cur.fetchall():
                    events.append({'title': title or '',
                                   'date': (start_time or '')[:10] or None,
                                   'child': child or ''})
                cur.execute(
                    "SELECT task, deadline, child_name FROM action_items "
                    "WHERE user_id = %s AND created_at >= %s "
                    "AND dismissed_at IS NULL", (user_id, since_utc_iso))
                for task, deadline, child in cur.fetchall():
                    actions.append({'task': task or '',
                                    'deadline': (deadline or '')[:10] or None,
                                    'child': child or ''})
        except Exception as e:
            print(f'[DB] get_pipeline_stored_since failed (non-fatal): {e}')
        return {'events': events, 'action_items': actions}

    def get_today_safety_net_events(self, user_id: str, today_str: str,
                                     hide_authority: bool = False):
        """Mirror of database.py's get_today_safety_net_events."""
        with self._connection() as conn:
            plain = conn.cursor()
            hidden_count = 0
            if hide_authority:
                plain.execute(
                    """SELECT count(*) FROM pending_events
                       WHERE user_id = %s
                         AND substr(start_time, 1, 10) = %s
                         AND dismissed_at IS NULL
                         AND (memory_type IS NULL OR memory_type != 'schedule_change')
                         AND hidden_at IS NOT NULL
                         AND user_unhidden_at IS NULL""",
                    (user_id, today_str))
                hidden_count = (plain.fetchone() or [0])[0] or 0
            hide_pred = (
                " AND (hidden_at IS NULL OR user_unhidden_at IS NOT NULL)"
                if hide_authority else "")
            cur = self._dict_cursor(conn)
            cur.execute(
                """SELECT * FROM pending_events
                   WHERE user_id = %s
                     AND substr(start_time, 1, 10) = %s
                     AND dismissed_at IS NULL
                     AND (memory_type IS NULL OR memory_type != 'schedule_change')"""
                + hide_pred,
                (user_id, today_str))
            rows = [dict(r) for r in cur.fetchall()]
        return hidden_count, rows

    def get_today_safety_net_actions(self, user_id: str, today_str: str,
                                      hide_authority: bool = False):
        """Mirror of database.py's get_today_safety_net_actions."""
        with self._connection() as conn:
            plain = conn.cursor()
            hidden_count = 0
            if hide_authority:
                plain.execute(
                    """SELECT count(*) FROM action_items
                       WHERE user_id = %s
                         AND substr(deadline, 1, 10) = %s
                         AND (done IS NULL OR done = 0)
                         AND dismissed_at IS NULL
                         AND hidden_at IS NOT NULL
                         AND user_unhidden_at IS NULL""",
                    (user_id, today_str))
                hidden_count = (plain.fetchone() or [0])[0] or 0
            hide_pred = (
                " AND (hidden_at IS NULL OR user_unhidden_at IS NOT NULL)"
                if hide_authority else "")
            cur = self._dict_cursor(conn)
            cur.execute(
                """SELECT * FROM action_items
                   WHERE user_id = %s
                     AND substr(deadline, 1, 10) = %s
                     AND (done IS NULL OR done = 0)
                     AND dismissed_at IS NULL"""
                + hide_pred,
                (user_id, today_str))
            rows = [dict(r) for r in cur.fetchall()]
        return hidden_count, rows

    def get_pending_events_sender_cohort_raw(self, user_id: str,
                                              lookback_days: int) -> list:
        """Mirror of database.py's get_pending_events_sender_cohort_raw.
        §2.4 catalog: date('now', ?) -> (NOW() AT TIME ZONE 'UTC')::date +
        %s::interval."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT child_name, source_sender
                   FROM pending_events
                   WHERE user_id = %s
                     AND COALESCE(source_sender, '') != ''
                     AND COALESCE(child_name, '') != ''
                     AND created_at >= (NOW() AT TIME ZONE 'UTC')::date + %s::interval""",
                (user_id, f'-{int(lookback_days)} days'))
            return [(r[0], r[1]) for r in cursor.fetchall()]

    def get_past_event_anchors(self, user_id: str, cutoff_str: str,
                                today_str: str) -> list:
        """Mirror of database.py's get_past_event_anchors."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT title, child_name, start_time, source_email_id
                   FROM pending_events
                   WHERE user_id = %s
                     AND substr(start_time, 1, 10) >= %s
                     AND substr(start_time, 1, 10) < %s
                     AND dismissed_at IS NULL""",
                (user_id, cutoff_str, today_str))
            return [dict(r) for r in cursor.fetchall()]

    def get_week_ahead_events(self, user_id: str, as_of: str = None,
                              horizon_days: int = None) -> list:
        """Get all upcoming pending events for a user (next 60 days by
        default; `horizon_days` mirrors database.py — the adaptive Coming Up
        window passes 90, None keeps the legacy 60-day window).
        Deduplicates events with similar titles on the same date, and
        filters out events for children the user has not added.

        §2.4 catalog: date('now') -> (NOW() AT TIME ZONE 'UTC')::date;
        date('now', '+61 days') -> whole-day integer offset, not +INTERVAL
        (interval addition promotes date to timestamp — confirmed gotcha).
        Plus the ::text cast from get_unconfirmed_events above — start_time
        and end_time are both TEXT columns, and Postgres won't compare text
        to date/timestamp without an explicit cast (unlike SQLite's dynamic
        typing, which does the comparison as plain strings either way).

        `as_of` mirrors database.py's parameter of the same name (the
        parent-local anchor day; NULL = the UTC server day, byte-identical to
        the pre-parameter behavior). Kept in signature parity deliberately:
        the digest call sites pass `as_of=`, so a backend cutover with only
        the SQLite side updated would raise TypeError on every digest.

        UNDATED_EVENT_PERSIST arm mirrors database.get_week_ahead_events: a
        guard-stripped row (start_time='' AND date_stripped=1) keeps coming
        back for 30 days -- the same cutoff cleanup_old_records tombstones it
        at, matching the SQLite side exactly so the two backends never
        disagree on this window. date_stripped=1 is load-bearing —
        demote_event_dateless also writes start_time='' and those rows stay
        out of this set. A confirmed (calendar-added) row is excluded too.
        """
        from time_utils import normalize_as_of as _norm_as_of
        _as_of = _norm_as_of(as_of)
        _undated_arm = ''
        if undated_event_persist_enabled():
            _undated_arm = (
                " OR (COALESCE(start_time, '') = ''"
                "     AND COALESCE(date_stripped, 0) = 1"
                "     AND COALESCE(confirmed, 0) = 0"
                "     AND created_at >= (NOW() AT TIME ZONE 'UTC') - INTERVAL '30 days')")
        # Window width: legacy + 61 (60-day horizon) unless a caller passes
        # horizon_days. Code-validated int, same rule as the SQLite twin.
        _days = 61
        try:
            if horizon_days:
                _days = max(1, int(horizon_days)) + 1
        except (TypeError, ValueError):
            _days = 61
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                f"""SELECT * FROM pending_events
                   WHERE user_id = %s
                   AND ((start_time >= COALESCE(%s::date, (NOW() AT TIME ZONE 'UTC')::date)::text
                         OR end_time >= COALESCE(%s::date, (NOW() AT TIME ZONE 'UTC')::date)::text){_undated_arm})
                   AND (start_time IS NULL
                        OR start_time < (COALESCE(%s::date, (NOW() AT TIME ZONE 'UTC')::date) + {_days})::text)
                   AND dismissed_at IS NULL
                   AND hidden_at IS NULL
                   ORDER BY start_time ASC""",
                (user_id, _as_of, _as_of, _as_of)
            )
            rows = [dict(row) for row in cursor.fetchall()]

        grouped = {}
        for row in rows:
            date_part = (row.get('start_time') or '')[:10]
            key = (date_part, _normalize_event_title(row.get('title', '')),
                   row.get('school_calendar_key') or '',
                   row.get('school_calendar_audience') or '')
            existing = grouped.get(key)
            if existing is None:
                grouped[key] = row
            else:
                existing_desc_len = len(existing.get('description') or '')
                new_desc_len = len(row.get('description') or '')
                if new_desc_len > existing_desc_len:
                    grouped[key] = row

        deduped = sorted(grouped.values(), key=lambda r: r.get('start_time') or '')

        known_children = self.get_user_children(user_id)
        if known_children:
            known_names = {c['name'].strip().lower() for c in known_children if c.get('name')}

            def _name_known(one: str) -> bool:
                one = (one or '').strip()
                if not one:
                    return False
                if one in known_names:
                    return True
                first = (one.split() or [''])[0]
                return bool(first) and first in known_names

            def keep_event(event):
                child = (event.get('child_name') or '').strip().lower()
                if not child or child in ('family', 'both', 'unknown'):
                    return True
                return any(_name_known(p) for p in child.split(','))

            deduped = [e for e in deduped if keep_event(e)]

        try:
            from family_filters import is_legal_boilerplate_task as _legal
            deduped = [e for e in deduped
                       if e.get('user_unhidden_at')
                       or not _legal(e.get('title') or '')]
        except Exception as _le:
            print(f"[DB] legal-boilerplate event filter skipped: {_le}")

        return deduped

    def confirm_event(self, event_id: str, calendar_event_id: str):
        """Mark an event as confirmed and store the Google Calendar event ID."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE pending_events
                   SET confirmed = 1, confirmed_at = %s, calendar_event_id = %s
                   WHERE event_id = %s""",
                (datetime.now(), calendar_event_id, event_id)
            )

    def is_event_confirmed(self, event_id: str) -> bool:
        """Check if an event has already been confirmed."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT confirmed FROM pending_events WHERE event_id = %s",
                (event_id,)
            )
            row = cursor.fetchone()
            return row is not None and row[0] == 1

    def delete_reparse_targets(self, user_id: str, source_email_id: str):
        if not user_id or not source_email_id:
            return (0, 0)
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    """DELETE FROM pending_events
                       WHERE user_id = %s AND source_email_id = %s
                         AND (confirmed IS NULL OR confirmed = 0)
                         AND (calendar_event_id IS NULL OR calendar_event_id = '')
                         AND dismissed_at IS NULL""",
                    (user_id, source_email_id))
                ev = cur.rowcount
                cur.execute(
                    """DELETE FROM action_items
                       WHERE user_id = %s AND source_email_id = %s
                         AND (done IS NULL OR done = 0)
                         AND dismissed_at IS NULL""",
                    (user_id, source_email_id))
                ac = cur.rowcount
                return (ev, ac)
        except Exception as e:
            print(f"[DB] delete_reparse_targets failed: {e}")
            return (0, 0)

    def is_event_dismissed(self, event_id: str) -> bool:
        """True if the event has been dismissed (dismissed_at IS NOT NULL)."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT dismissed_at FROM pending_events WHERE event_id = %s",
                    (event_id,),
                )
                row = cursor.fetchone()
                return row is not None and row[0] is not None
        except Exception as e:
            print(f"[DB] is_event_dismissed failed for {event_id}: {e}")
            return False

    def dismiss_event(self, user_id: str, event_id: str) -> bool:
        """Soft-delete an event from the user's digest by setting
        dismissed_at = now(). Idempotent."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE pending_events
                       SET dismissed_at = %s
                       WHERE event_id = %s AND user_id = %s
                         AND dismissed_at IS NULL""",
                    (datetime.now(), event_id, user_id),
                )
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] dismiss_event failed: {e}")
                return False

    def undismiss_event(self, user_id: str, event_id: str) -> bool:
        """Reverse a dismiss. Returns True if a row was un-dismissed."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE pending_events
                       SET dismissed_at = NULL
                       WHERE event_id = %s AND user_id = %s""",
                    (event_id, user_id),
                )
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] undismiss_event failed: {e}")
                return False

    def is_item_hidden_and_not_recovered(self, user_id: str, key: str) -> bool:
        """Mirror of database.py's is_item_hidden_and_not_recovered."""
        if not key or not user_id:
            return False
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                for tbl, idcol in (('pending_events', 'event_id'),
                                   ('action_items', 'item_id')):
                    cur.execute(
                        f"SELECT hidden_at, user_unhidden_at FROM {tbl} "
                        f"WHERE {idcol} = %s AND user_id = %s",
                        (key, user_id))
                    r = cur.fetchone()
                    if r and r[0] and not r[1]:
                        return True
        except Exception:
            return False
        return False

    def mark_event_hidden(self, user_id: str, event_id: str, reason: str) -> bool:
        """Set hidden_at + hidden_reason on a pending_event. Idempotent.
        Refuses rows that are dismissed or user-kept. Named-kid floor:
        when enabled and reason is floored, refuses to hide an event whose
        title names exactly one registered kid."""
        if _named_kid_hide_floor_enabled() and _reason_is_floored(reason):
            try:
                with self._connection() as conn:
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT title FROM pending_events WHERE event_id = %s AND user_id = %s",
                        (event_id, user_id))
                    row = cur.fetchone()
                title = (row[0] if row else '') or ''
                if title and _names_exactly_one_registered_kid(
                        title, self.get_user_children(user_id)):
                    print(f"[named-kid-floor] refused {reason} hide "
                          f"uid={user_id} id={event_id} title={title!r}")
                    return False
            except Exception as _floor_e:
                print(f"[named-kid-floor] event floor check skipped (non-fatal): {_floor_e}")
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE pending_events
                       SET hidden_at = %s, hidden_reason = %s
                       WHERE event_id = %s AND user_id = %s
                         AND dismissed_at IS NULL
                         AND user_unhidden_at IS NULL""",
                    (datetime.now(), reason, event_id, user_id),
                )
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] mark_event_hidden failed: {e}")
                return False

    def unhide_event(self, user_id: str, event_id: str,
                     source: str = KEEP_SOURCE_USER) -> bool:
        """Clear hidden_at/reason on an event.

        `source` mirrors database.Database.unhide_event: 'user' (a parent
        tapped Add in the Hidden footer) or 'machine' (an admin sweep). The
        signature must match, because the dual-write shim forwards
        *args/**kwargs verbatim and a missing kwarg would TypeError into a
        divergence, leaving the Postgres row hidden. Column added by alembic
        revision 0026."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE pending_events
                       SET hidden_at = NULL, hidden_reason = NULL,
                           user_unhidden_at = %s, user_unhidden_source = %s
                       WHERE event_id = %s AND user_id = %s""",
                    (datetime.now(), _keep_source(source), event_id, user_id),
                )
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] unhide_event failed: {e}")
                return False

    def is_event_hidden(self, event_id: str) -> bool:
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT hidden_at FROM pending_events WHERE event_id = %s",
                    (event_id,),
                )
                row = cursor.fetchone()
                return row is not None and row[0] is not None
        except Exception:
            return False

    # ============ ACTION_ITEMS ============

    def add_action_item(self, item_id: str, task: str, user_id: str,
                        deadline: str = None, urgency: str = 'low',
                        child_name: str = None, source_email_id: str = None,
                        source_subject: str = None, item_type: str = 'action',
                        activity_type: str = None,
                        priority: bool = False,
                        thread_id: str = '', event_group_id: int = None,
                        parent_actionable: int = None,
                        attribution_evidence: str = None,
                        door_kid_source: str = None,
                        date_resolved: str = None,
                        date_span_ok: int = None,
                        source_series_key: str = None,
                        series_key_evidence: str = None,
                          source_mailbox_user_id: str = None) -> str:
        """Persist an action item. Four-stage dedup pipeline (exact-email,
        exact-twin, amount-signature, fuzzy word-overlap) then INSERT — all
        pure Python/SQL-read logic over already-translated helpers, no new
        gotchas beyond the ones §2.4/§2.17/§2.18 already catalog. Unlike
        add_pending_event, this table has no expression unique index —
        dedup here is entirely application-level (the four stages below),
        so no ON CONFLICT translation is needed for the INSERT itself."""
        if user_id and child_name:
            child_name = self._canonicalize_for_write(
                user_id, child_name, log_prefix='add_action_item'
            )
        if source_series_key and not _valid_source_series_key(
                source_series_key, series_key_evidence):
            source_series_key = series_key_evidence = None
        try:
            from briefing_upgrades import enabled_for_user
            _briefing_pilot = enabled_for_user(self, user_id)
        except Exception:
            _briefing_pilot = False
        _series_dismissed_at = None
        _series_stop_id = _series_correction_id = None
        _series_original_child = child_name
        if user_id and source_series_key and series_key_evidence:
            with self._connection() as conn:
                cur = self._dict_cursor(conn)
                cur.execute("""SELECT decision_id,decision_action,new_child
                    FROM parent_item_decisions WHERE user_id=%s AND scope='series'
                      AND source_series_key=%s AND undone_at IS NULL
                      AND COALESCE(lower(trim(series_subject_child)),'')=COALESCE(lower(trim(%s)),'')
                    ORDER BY sequence_id DESC LIMIT 1""",
                    (user_id,source_series_key,child_name))
                d=cur.fetchone()
                if d and d['decision_action']=='stop':
                    _series_stop_id=d['decision_id']; _series_dismissed_at=datetime.now()
                elif d and d['decision_action']=='correct':
                    _series_correction_id=d['decision_id']; child_name=d['new_child']

        with self._connection() as conn:
            cursor = self._dict_cursor(conn)

            # Stage 1 — exact email dedup, scoped to the same normalized
            # task text (database.py, 2026-07-27): a second DIFFERENT task from
            # one email is a real second item. A re-parse of the same email
            # still dedupes; reworded drift is caught by the later stages.
            if source_email_id:
                _stage1_norm = _normalize_event_title(task or '')
                if _briefing_pilot:
                    cursor.execute("""SELECT item_id, task FROM action_items
                       WHERE user_id = %s AND source_email_id = %s AND item_type = %s
                         AND COALESCE(lower(trim(child_name)),'')=COALESCE(lower(trim(%s)),'')
                         AND COALESCE(deadline,'')=COALESCE(%s,'')""",
                        (user_id,source_email_id,item_type,child_name,deadline))
                else:
                    cursor.execute("""SELECT item_id, task FROM action_items
                        WHERE user_id=%s AND source_email_id=%s AND item_type=%s""",
                        (user_id,source_email_id,item_type))
                for _row in cursor.fetchall():
                    if _normalize_event_title(_row['task'] or '') == _stage1_norm:
                        _maybe_resurrect_hidden_row(
                            cursor, 'action_items', 'item_id', _row['item_id'])
                        return _row['item_id']

            # Stage 2b — exact-text twin dedup across source emails.
            if user_id and task:
                normalized_exact = _normalize_event_title(task)
                if normalized_exact:
                    date_part = (deadline or '')[:10]
                    _new_set = _kid_scope_set(child_name)
                    cursor.execute(
                        """SELECT item_id, task, child_name, dismissed_at
                             FROM action_items
                           WHERE user_id = %s
                             AND substr(coalesce(deadline, ''), 1, 10) = %s""",
                        (user_id, date_part),
                    )
                    for row in cursor.fetchall():
                        if _normalize_event_title(row['task'] or '') != normalized_exact:
                            continue
                        _row_set = _kid_scope_set(row['child_name'])
                        if _new_set and _row_set and _new_set.isdisjoint(_row_set):
                            continue
                        # DEDUP_SCOPE_ASYMMETRY_GUARD (default OFF) — SQLite
                        # twin. An unattributed incoming row must never inherit
                        # a specific kid's dismissal: the fold returns the
                        # existing id, so the row is never stored, never
                        # hidden, and never reaches the Hidden footer.
                        if _dedup_scope_asymmetry_blocks(
                                _new_set, _row_set, row['dismissed_at']):
                            print(
                                f"[add_action_item] scope-asymmetry guard: "
                                f"NOT folding unattributed task={task!r} into "
                                f"DISMISSED kid-named item_id={row['item_id']} "
                                f"(kid_scope={sorted(_row_set)!r}) - storing "
                                f"separately (exact-twin stage)"
                            )
                            continue
                        print(
                            f"[add_action_item] exact-twin dedup: "
                            f"new task={task!r} (kid_scope={sorted(_new_set)!r}, "
                            f"deadline={date_part!r}) -> existing "
                            f"item_id={row['item_id']} - returning "
                            f"existing to prevent reminder-spam dups"
                        )
                        _maybe_resurrect_hidden_row(
                            cursor, 'action_items', 'item_id', row['item_id'])
                        # DEDUP_REVIVE_BLANK_VISIBLE — shared helper, see
                        # database.py's exact-twin stage.
                        _maybe_unconfirm_blank_survivor(
                            cursor, 'action_items', 'item_id',
                            row['item_id'], _new_set, door_kid_source,
                            placeholder='%s')
                        return row['item_id']

            # Stage 2c — amount-signature dedup.
            if user_id and task and deadline:
                _amt = _extract_payment_amount(task)
                if _amt is not None:
                    date_part = (deadline or '')[:10]
                    _new_set = _kid_scope_set(child_name)
                    if date_part:
                        cursor.execute(
                            """SELECT item_id, task, child_name, dismissed_at
                                 FROM action_items
                               WHERE user_id = %s
                                 AND substr(coalesce(deadline, ''), 1, 10) = %s""",
                            (user_id, date_part),
                        )
                        for row in cursor.fetchall():
                            if _extract_payment_amount(row['task'] or '') != _amt:
                                continue
                            _row_set = _kid_scope_set(row['child_name'])
                            if _new_set and _row_set and _new_set.isdisjoint(_row_set):
                                continue
                            # DEDUP_SCOPE_ASYMMETRY_GUARD (default OFF) — see
                            # the exact-twin stage above.
                            if _dedup_scope_asymmetry_blocks(
                                    _new_set, _row_set, row['dismissed_at']):
                                print(
                                    f"[add_action_item] scope-asymmetry guard: "
                                    f"NOT folding unattributed task={task!r} "
                                    f"into DISMISSED kid-named item_id="
                                    f"{row['item_id']} "
                                    f"(kid_scope={sorted(_row_set)!r}) - "
                                    f"storing separately (amount stage)"
                                )
                                continue
                            print(
                                f"[add_action_item] amount-signature dedup: "
                                f"new task={task!r} (amount={_amt}, kid_scope="
                                f"{sorted(_new_set)!r}, deadline={date_part!r}) -> "
                                f"existing item_id={row['item_id']} "
                                f"(task={row['task']!r}) - returning existing"
                            )
                            _maybe_resurrect_hidden_row(
                                cursor, 'action_items', 'item_id', row['item_id'])
                            # DEDUP_REVIVE_BLANK_VISIBLE — shared helper, see
                            # database.py's exact-twin stage.
                            _maybe_unconfirm_blank_survivor(
                                cursor, 'action_items', 'item_id',
                                row['item_id'], _new_set, door_kid_source,
                                placeholder='%s')
                            return row['item_id']

            # Stage 2 — fuzzy word-overlap dedup.
            if user_id and task and deadline:
                normalized_new = _normalize_event_title(task)
                date_part = (deadline or '')[:10]
                if date_part and normalized_new:
                    cursor.execute(
                        """SELECT item_id, task, child_name, dismissed_at
                             FROM action_items
                           WHERE user_id = %s
                             AND substr(coalesce(deadline, ''), 1, 10) = %s
                             AND item_type = %s""",
                        (user_id, date_part, item_type),
                    )
                    _new_set = _kid_scope_set(child_name)
                    for row in cursor.fetchall():
                        existing_task = row['task'] or ''
                        _row_set = _kid_scope_set(row['child_name'])
                        if _new_set and _row_set and _new_set.isdisjoint(_row_set):
                            continue
                        # DEDUP_SCOPE_ASYMMETRY_GUARD (default OFF) — see the
                        # exact-twin stage above.
                        if _dedup_scope_asymmetry_blocks(
                                _new_set, _row_set, row['dismissed_at']):
                            print(
                                f"[add_action_item] scope-asymmetry guard: "
                                f"NOT folding unattributed task={task!r} into "
                                f"DISMISSED kid-named item_id={row['item_id']} "
                                f"(kid_scope={sorted(_row_set)!r}) - storing "
                                f"separately (fuzzy stage)"
                            )
                            continue
                        if _action_tasks_are_similar(
                            _normalize_event_title(existing_task),
                            normalized_new,
                            raw_a=existing_task,
                            raw_b=task,
                        ):
                            print(
                                f"[add_action_item] fuzzy-dedup match: "
                                f"new task={task!r} -> existing item_id="
                                f"{row['item_id']} (existing task="
                                f"{existing_task!r}, deadline={date_part}) "
                                f"- returning existing to preserve dismiss"
                            )
                            _maybe_resurrect_hidden_row(
                                cursor, 'action_items', 'item_id', row['item_id'])
                            # DEDUP_REVIVE_BLANK_VISIBLE — shared helper, see
                            # database.py's exact-twin stage.
                            _maybe_unconfirm_blank_survivor(
                                cursor, 'action_items', 'item_id',
                                row['item_id'], _new_set, door_kid_source,
                                placeholder='%s')
                            return row['item_id']

            # THE UNDATED-MINT INVARIANT, durable half — the Postgres twin of
            # the block in database.add_action_item. Same helper, same rule, so
            # the two backends cannot drift on an invariant whose entire failure
            # mode is invisibility. Gate-checked + fail-open inside the helper
            # (UNDATED_ACTION_MINT_INVARIANT, default OFF = byte-identical).
            try:
                from todo_promotion import resolve_minted_parent_actionable
                parent_actionable = resolve_minted_parent_actionable(
                    deadline, parent_actionable)
            except Exception as _mint_e:      # noqa: BLE001
                print(f"[DB] undated-mint invariant skipped (non-fatal): "
                      f"{_mint_e}")

            # INSERT — same connection/transaction as the dedup SELECTs
            # above (psycopg2 autocommits at _connection()'s exit, matching
            # database.py's single-connection-per-call atomicity here).
            _door = (door_kid_source or '').strip() or None
            _date_res = (date_resolved or '').strip() or None
            _span = None if date_span_ok is None else (1 if date_span_ok else 0)
            cursor.execute(
                """INSERT INTO action_items
                   (item_id, user_id, task, deadline, urgency, child_name,
                    source_email_id, source_subject, item_type, activity_type,
                    priority, thread_id, event_group_id, parent_actionable,
                    attribution_evidence,
                    door_kid_source, date_resolved, date_span_ok,
                    source_series_key, series_key_evidence, dismissed_at, source_mailbox_user_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (item_id, user_id, task, deadline, urgency, child_name,
                 source_email_id, source_subject, item_type, activity_type,
                 1 if priority else 0, thread_id, event_group_id,
                 (1 if str(parent_actionable).strip() == '1'
                  else (0 if str(parent_actionable).strip() == '0' else None)),
                 attribution_evidence,
                 _door, _date_res, _span, source_series_key, series_key_evidence,
                 _series_dismissed_at, source_mailbox_user_id)
            )
            if _series_stop_id:
                cursor.execute("""INSERT INTO parent_decision_targets
                    (decision_id,item_kind,item_id,old_dismissed_at,applied_dismissed_at)
                    VALUES (%s,'action',%s,NULL,%s) ON CONFLICT DO NOTHING""",
                    (_series_stop_id,item_id,_series_dismissed_at))
            if _series_correction_id:
                cursor.execute("""INSERT INTO parent_decision_targets
                    (decision_id,item_kind,item_id,old_child,applied_child)
                    VALUES (%s,'action',%s,%s,%s) ON CONFLICT DO NOTHING""",
                    (_series_correction_id,item_id,_series_original_child,child_name))
            return item_id

    def get_action_first_seen(self, user_id: str, item_ids=(),
                              source_ids=()) -> Dict:
        """When each to-do, and each source email, was first saved
        (action_items.created_at, UTC text). Read-only, scoped to the user,
        any status. {'items': {item_id: created_at}, 'sources':
        {source_email_id: earliest created_at}, 'ok': True}; 'ok' is False
        when the read failed, so a caller can tell failure from none."""
        out = {'items': {}, 'sources': {}, 'ok': True}
        item_ids = [str(i) for i in item_ids or () if i][:500]
        source_ids = [str(i) for i in source_ids or () if i][:500]
        if not user_id or not (item_ids or source_ids):
            return out
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                if item_ids:
                    marks = ','.join(['%s'] * len(item_ids))
                    cursor.execute(
                        f"SELECT item_id, created_at FROM action_items "
                        f"WHERE user_id = %s AND item_id IN ({marks})",
                        [user_id] + item_ids)
                    out['items'] = {str(r[0]): str(r[1] or '')
                                    for r in cursor.fetchall()}
                if source_ids:
                    marks = ','.join(['%s'] * len(source_ids))
                    cursor.execute(
                        f"SELECT source_email_id, MIN(created_at) "
                        f"FROM action_items WHERE user_id = %s "
                        f"AND source_email_id IN ({marks}) "
                        f"GROUP BY source_email_id",
                        [user_id] + source_ids)
                    out['sources'] = {str(r[0]): str(r[1] or '')
                                      for r in cursor.fetchall()}
        except Exception as e:
            print(f'[todo-cap] first-seen read failed (non-fatal): {e}')
            return {'items': {}, 'sources': {}, 'ok': False}
        return out

    def get_action_item(self, item_id: str) -> Optional[Dict]:
        """Get an action item by ID."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM action_items WHERE item_id = %s", (item_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def update_item_attribution_and_date(self, user_id: str, item_kind: str,
                                        item_id: str, new_child: str = None,
                                        new_date: str = None) -> bool:
        """Apply Fix It edits to an event or action item, scoped to user_id."""
        if item_kind not in ('event', 'action'):
            return False

        updates = {}
        if new_child is not None:
            normalized = (new_child or '').strip()
            updates['child_name'] = normalized or None

        if new_date is not None:
            normalized_date = (new_date or '').strip()
            if normalized_date:
                date_col = 'start_time' if item_kind == 'event' else 'deadline'
                updates[date_col] = normalized_date

        if not updates:
            return False

        set_clause = ', '.join(f'{col} = %s' for col in updates.keys())
        values = list(updates.values())
        with self._connection() as conn:
            cursor = conn.cursor()
            if item_kind == 'event':
                cursor.execute(
                    f"UPDATE pending_events SET {set_clause} "
                    "WHERE event_id = %s AND user_id = %s",
                    values + [item_id, user_id],
                )
            else:
                cursor.execute(
                    f"UPDATE action_items SET {set_clause} "
                    "WHERE item_id = %s AND user_id = %s",
                    values + [item_id, user_id],
                )
            return cursor.rowcount > 0

    def save_parent_item_correction(self, user_id: str, item_kind: str,
                                    item_id: str, new_child: str = None,
                                    new_date: str = None,
                                    scope: str = 'occurrence') -> Optional[str]:
        """Postgres parity for atomic occurrence or proven-series correction."""
        import uuid
        if item_kind not in ('event','action') or scope not in ('occurrence','series'):
            return None
        if scope == 'series' and (new_date is not None or new_child is None):
            return None
        table = 'pending_events' if item_kind == 'event' else 'action_items'
        id_col = 'event_id' if item_kind == 'event' else 'item_id'
        title_col = 'title' if item_kind == 'event' else 'task'
        date_col = 'start_time' if item_kind == 'event' else 'deadline'
        with self._connection() as conn:
            cur = self._dict_cursor(conn)
            cur.execute(f"SELECT * FROM {table} WHERE {id_col}=%s AND user_id=%s FOR UPDATE",
                        (item_id, user_id))
            row = cur.fetchone()
            if not row:
                return None
            row = dict(row)
            if scope == 'series' and (not row.get('source_series_key') or
                                      not row.get('series_key_evidence')):
                return None
            child = None if new_child is None else (new_child or '').strip() or None
            date = None if new_date is None else (new_date or '').strip()
            if child is None and new_child is None and date is None:
                return None
            decision_id = str(uuid.uuid4())
            from database import _normalize_event_title
            series_subject=row.get('child_name')
            if scope=='series':
                cur.execute("""SELECT series_subject_child FROM parent_item_decisions
                    WHERE user_id=%s AND scope='series' AND source_series_key=%s
                      AND undone_at IS NULL
                      AND COALESCE(lower(trim(new_child)),'')=COALESCE(lower(trim(%s)),'')
                    ORDER BY sequence_id DESC LIMIT 1""",
                    (user_id,row.get('source_series_key'),row.get('child_name')))
                prior=cur.fetchone()
                if prior and prior['series_subject_child']:
                    series_subject=prior['series_subject_child']
            cur.execute(
                """INSERT INTO parent_item_decisions
                   (decision_id,user_id,item_kind,item_id,scope,source_email_id,
                    event_group_id,source_series_key,series_subject_child,
                    title_normalized,old_child,new_child,old_date,new_date)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (decision_id,user_id,item_kind,item_id,scope,row.get('source_email_id'),
                 row.get('event_group_id'),row.get('source_series_key'),series_subject,
                 _normalize_event_title(row.get(title_col) or ''),
                 row.get('child_name'),child if new_child is not None else row.get('child_name'),
                 row.get(date_col),date if date is not None else row.get(date_col)))
            if scope == 'series':
                for tt,kind,pk in (('pending_events','event','event_id'),
                                   ('action_items','action','item_id')):
                    cur.execute(f"""SELECT {pk},child_name FROM {tt} WHERE user_id=%s
                        AND source_series_key=%s AND COALESCE(lower(trim(child_name)),'')=
                        COALESCE(lower(trim(%s)),'') FOR UPDATE""",
                        (user_id,row['source_series_key'],row.get('child_name')))
                    for target in cur.fetchall():
                        cur.execute("""INSERT INTO parent_decision_targets
                            (decision_id,item_kind,item_id,old_child,applied_child)
                            VALUES (%s,%s,%s,%s,%s)""",
                            (decision_id,kind,target[pk],target['child_name'],child))
                    cur.execute(f"""UPDATE {tt} SET child_name=%s WHERE user_id=%s
                        AND source_series_key=%s AND COALESCE(lower(trim(child_name)),'')=
                        COALESCE(lower(trim(%s)),'')""",
                        (child,user_id,row['source_series_key'],row.get('child_name')))
                return decision_id
            sets, values = [], []
            if new_child is not None:
                sets.append('child_name=%s'); values.append(child)
            if date is not None:
                sets.append(f'{date_col}=%s'); values.append(date)
            cur.execute(f"UPDATE {table} SET {', '.join(sets)} WHERE {id_col}=%s AND user_id=%s",
                        values + [item_id, user_id])
            if cur.rowcount != 1:
                raise RuntimeError('correction target changed before save')
            return decision_id

    def undo_parent_decision(self, user_id: str, decision_id: str,
                             item_kind: str = None, item_id: str = None) -> bool:
        with self._connection() as conn:
            cur = self._dict_cursor(conn)
            cur.execute("""SELECT d.* FROM parent_item_decisions d
                WHERE d.decision_id=%s AND d.user_id=%s AND d.undone_at IS NULL
                  AND (%s IS NULL OR d.item_kind=%s) AND (%s IS NULL OR d.item_id=%s)
                  AND NOT EXISTS (SELECT 1 FROM parent_item_decisions newer
                    WHERE newer.user_id=d.user_id AND newer.item_kind=d.item_kind
                      AND newer.item_id=d.item_id AND newer.undone_at IS NULL
                      AND newer.sequence_id>d.sequence_id) FOR UPDATE""",
                (decision_id,user_id,item_kind,item_kind,item_id,item_id))
            raw = cur.fetchone()
            if not raw:
                return False
            row = dict(raw)
            table = 'pending_events' if row['item_kind'] == 'event' else 'action_items'
            id_col = 'event_id' if row['item_kind'] == 'event' else 'item_id'
            date_col = 'start_time' if row['item_kind'] == 'event' else 'deadline'
            cur.execute(f"""UPDATE {table} SET child_name=%s,{date_col}=%s
                WHERE {id_col}=%s AND user_id=%s
                  AND COALESCE(child_name,'')=COALESCE(%s,'')
                  AND COALESCE({date_col},'')=COALESCE(%s,'')""",
                (row['old_child'],row['old_date'],row['item_id'],user_id,
                 row['new_child'],row['new_date']))
            if cur.rowcount != 1:
                return False
            cur.execute("UPDATE parent_item_decisions SET undone_at=CURRENT_TIMESTAMP WHERE decision_id=%s AND undone_at IS NULL",
                        (decision_id,))
            return cur.rowcount == 1

    def save_parent_series_stop(self, user_id: str, item_kind: str,
                                item_id: str) -> Optional[str]:
        import uuid
        if item_kind not in ('event','action'):
            return None
        table = 'pending_events' if item_kind=='event' else 'action_items'
        pk = 'event_id' if item_kind=='event' else 'item_id'
        title_col = 'title' if item_kind=='event' else 'task'
        with self._connection() as conn:
            cur=self._dict_cursor(conn)
            cur.execute(f"SELECT * FROM {table} WHERE {pk}=%s AND user_id=%s FOR UPDATE",
                        (item_id,user_id))
            raw=cur.fetchone()
            if not raw:
                return None
            source=dict(raw)
            if not source.get('source_series_key') or not source.get('series_key_evidence'):
                return None
            from database import _normalize_event_title
            decision_id=str(uuid.uuid4()); applied_at=datetime.now()
            cur.execute("""SELECT series_subject_child FROM parent_item_decisions
                WHERE user_id=%s AND scope='series' AND source_series_key=%s
                  AND undone_at IS NULL
                  AND COALESCE(lower(trim(new_child)),'')=COALESCE(lower(trim(%s)),'')
                ORDER BY sequence_id DESC LIMIT 1""",
                (user_id,source['source_series_key'],source.get('child_name')))
            prior=cur.fetchone()
            subject=(prior['series_subject_child'] if prior and prior['series_subject_child']
                     else source.get('child_name'))
            cur.execute("""INSERT INTO parent_item_decisions
                (decision_id,user_id,item_kind,item_id,scope,source_email_id,
                 event_group_id,source_series_key,series_subject_child,
                 decision_action,title_normalized,
                 old_child,new_child,old_date,new_date)
                VALUES (%s,%s,%s,%s,'series',%s,%s,%s,%s,'stop',%s,%s,%s,NULL,NULL)""",
                (decision_id,user_id,item_kind,item_id,source.get('source_email_id'),
                 source.get('event_group_id'),source['source_series_key'],subject,
                 _normalize_event_title(source.get(title_col) or ''),
                 source.get('child_name'),source.get('child_name')))
            for tt,kind,target_pk in (('pending_events','event','event_id'),
                                      ('action_items','action','item_id')):
                cur.execute(f"""SELECT {target_pk},dismissed_at FROM {tt}
                    WHERE user_id=%s AND source_series_key=%s
                      AND COALESCE(lower(trim(child_name)),'')=COALESCE(lower(trim(%s)),'')
                    FOR UPDATE""",(user_id,source['source_series_key'],source.get('child_name')))
                for target in cur.fetchall():
                    cur.execute("""SELECT COALESCE(MAX(id),0) AS max_id FROM dismiss_signals
                        WHERE user_id=%s AND item_kind=%s AND item_id=%s""",
                        (user_id,kind,target[target_pk]))
                    signal=cur.fetchone()['max_id']
                    cur.execute("""INSERT INTO parent_decision_targets
                        (decision_id,item_kind,item_id,old_dismissed_at,
                         applied_dismissed_at,baseline_dismiss_signal_id)
                        VALUES (%s,%s,%s,%s,%s,%s)""",
                        (decision_id,kind,target[target_pk],target['dismissed_at'],applied_at,signal))
                cur.execute(f"""UPDATE {tt} SET dismissed_at=%s WHERE user_id=%s
                    AND source_series_key=%s AND COALESCE(lower(trim(child_name)),'')=
                    COALESCE(lower(trim(%s)),'')""",
                    (applied_at,user_id,source['source_series_key'],source.get('child_name')))
            return decision_id

    def undo_parent_series_stop(self, user_id: str, decision_id: str,
                                item_kind: str, item_id: str) -> bool:
        with self._connection() as conn:
            cur=self._dict_cursor(conn)
            cur.execute("""SELECT d.* FROM parent_item_decisions d
                WHERE d.decision_id=%s AND d.user_id=%s AND d.scope='series'
                  AND d.item_kind=%s AND d.item_id=%s AND d.undone_at IS NULL
                  AND NOT EXISTS (SELECT 1 FROM parent_item_decisions newer
                    WHERE newer.user_id=d.user_id AND newer.scope='series'
                      AND newer.source_series_key=d.source_series_key
                      AND COALESCE(lower(trim(newer.series_subject_child)),'')=
                          COALESCE(lower(trim(d.series_subject_child)),'')
                      AND newer.undone_at IS NULL AND newer.sequence_id>d.sequence_id)
                FOR UPDATE""",(decision_id,user_id,item_kind,item_id))
            raw=cur.fetchone()
            if not raw:
                return False
            decision=dict(raw)
            cur.execute("SELECT * FROM parent_decision_targets WHERE decision_id=%s",
                        (decision_id,))
            for target in cur.fetchall():
                tt='pending_events' if target['item_kind']=='event' else 'action_items'
                pk='event_id' if target['item_kind']=='event' else 'item_id'
                if decision['decision_action']=='stop':
                    cur.execute("""SELECT COALESCE(MAX(id),0) AS max_id FROM dismiss_signals
                        WHERE user_id=%s AND item_kind=%s AND item_id=%s""",
                        (user_id,target['item_kind'],target['item_id']))
                    if cur.fetchone()['max_id'] > (target['baseline_dismiss_signal_id'] or 0):
                        continue
                    cur.execute(f"""UPDATE {tt} SET dismissed_at=%s WHERE {pk}=%s
                        AND user_id=%s AND dismissed_at=%s""",
                        (target['old_dismissed_at'],target['item_id'],user_id,
                         target['applied_dismissed_at']))
                else:
                    cur.execute(f"""UPDATE {tt} SET child_name=%s WHERE {pk}=%s
                        AND user_id=%s AND COALESCE(lower(trim(child_name)),'')=
                        COALESCE(lower(trim(%s)),'')""",
                        (target['old_child'],target['item_id'],user_id,target['applied_child']))
            cur.execute("UPDATE parent_item_decisions SET undone_at=CURRENT_TIMESTAMP WHERE decision_id=%s AND undone_at IS NULL",
                        (decision_id,))
            return cur.rowcount==1

    def get_parent_decisions_for_facts(self, user_id: str, facts: list) -> list:
        """Postgres parity for exact occurrence-bound parent authority."""
        from database import _normalize_event_title, _parent_fact_date_variants
        out = []
        with self._connection() as conn:
            cur = self._dict_cursor(conn)
            for fact_index, fact in enumerate(facts or []):
                kind = fact.get('kind')
                source = (fact.get('gmail_id') or fact.get('source_email_id') or '').strip()
                title = fact.get('title') if kind == 'event' else fact.get('task',fact.get('title'))
                if kind not in ('event','action') or not source or not title:
                    continue
                child = fact.get('child_name',fact.get('child'))
                date = fact.get('date') if kind == 'event' else fact.get('deadline')
                dates = _parent_fact_date_variants(kind, date)
                date_placeholders = ','.join('%s' for _ in dates)
                cur.execute(f"""SELECT d.* FROM parent_item_decisions d
                    WHERE d.user_id=%s AND d.item_kind=%s AND d.source_email_id=%s
                      AND d.title_normalized=%s AND d.undone_at IS NULL
                      AND d.sequence_id=(SELECT MAX(x.sequence_id) FROM parent_item_decisions x
                        WHERE x.user_id=d.user_id AND x.item_kind=d.item_kind
                          AND x.item_id=d.item_id AND x.undone_at IS NULL)
                      AND EXISTS (SELECT 1 FROM parent_item_decisions a
                        WHERE a.user_id=d.user_id AND a.item_kind=d.item_kind
                          AND a.item_id=d.item_id AND a.undone_at IS NULL
                          AND ((COALESCE(lower(trim(a.old_child)),'')=COALESCE(lower(trim(%s)),'')
                                AND COALESCE(a.old_date,'') IN ({date_placeholders}))
                               OR (COALESCE(lower(trim(a.new_child)),'')=COALESCE(lower(trim(%s)),'')
                                   AND COALESCE(a.new_date,'') IN ({date_placeholders}))))
                    ORDER BY d.sequence_id DESC LIMIT 1""",
                    (user_id,kind,source,_normalize_event_title(title),child,*dates,child,*dates))
                raw = cur.fetchone()
                if raw:
                    row = dict(raw)
                    out.append({'fact_index':fact_index,'kind':kind,'item_id':row['item_id'],
                                'source_email_id':source,'title':title,
                                'decision_id':row['decision_id'],'scope':row['scope'],
                                'values':{'child_name':row['new_child'],'date':row['new_date']}})
        return out

    def mark_action_done(self, item_id: str):
        """Mark an action item as done."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE action_items SET done = 1, done_at = %s WHERE item_id = %s",
                (datetime.now(), item_id)
            )

    def mark_action_undone(self, item_id: str):
        """Undo marking an action item as done."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE action_items SET done = 0, done_at = NULL WHERE item_id = %s",
                (item_id,)
            )

    def is_action_done(self, item_id: str) -> bool:
        """Check if an action item has been marked done."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT done FROM action_items WHERE item_id = %s", (item_id,))
            row = cursor.fetchone()
            return row is not None and row[0] == 1

    def is_action_dismissed(self, item_id: str) -> bool:
        """Check if an action item has been dismissed (distinct from done)."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT dismissed_at FROM action_items WHERE item_id = %s",
                    (item_id,),
                )
                row = cursor.fetchone()
                return row is not None and row[0] is not None
        except Exception as e:
            print(f"[DB] is_action_dismissed failed for {item_id}: {e}")
            return False

    def dismiss_action_item(self, user_id: str, item_id: str) -> bool:
        """Soft-delete an action item by setting dismissed_at = now().
        Idempotent."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE action_items
                       SET dismissed_at = %s
                       WHERE item_id = %s AND user_id = %s
                         AND dismissed_at IS NULL""",
                    (datetime.now(), item_id, user_id),
                )
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] dismiss_action_item failed: {e}")
                return False

    def undismiss_action_item(self, user_id: str, item_id: str) -> bool:
        """Reverse a dismiss. Returns True if a row was un-dismissed."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE action_items
                       SET dismissed_at = NULL
                       WHERE item_id = %s AND user_id = %s""",
                    (item_id, user_id),
                )
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] undismiss_action_item failed: {e}")
                return False

    def get_done_actions(self, user_id: str, limit: int = 20) -> List[Dict]:
        """Get recently completed action items for a user."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT * FROM action_items
                   WHERE user_id = %s AND done = 1
                   ORDER BY done_at DESC LIMIT %s""",
                (user_id, limit)
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_open_decisions(self, user_id: str, within_days: int = 10,
                           overdue_grace_days: int = 3,
                           undated_recent_days: int = 21,
                           limit: int = 5) -> List[Dict]:
        """Standing open decisions for the "Needs you" block.

        §2.4 catalog: date('now', ?) with a parametrized signed-days string
        -> (NOW() AT TIME ZONE 'UTC')::date + %s::interval, the SAME
        parameter string SQLite already used. Verified the mixed date/
        interval comparison casts correctly (date implicitly promotes to
        timestamp for the comparison — confirmed against real Postgres,
        not assumed).

        One more cast needed beyond the catalog's original entry:
        substr(created_at, 1, 10) fails in Postgres with "function
        substr(timestamp without time zone, integer, integer) does not
        exist" — created_at is a real TIMESTAMP column here (unlike
        deadline, which is TEXT and needs no cast), and Postgres's substr()
        only accepts text. Fixed with substr(created_at::text, 1, 10).
        Found by this test failing against real Postgres, not by reading
        the original SQLite query and assuming substr() ports unchanged —
        §2.9's "no translation needed" finding was true for TEXT columns
        specifically, not a blanket statement about substr() itself.
        """
        out: List[Dict] = []
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    """SELECT * FROM action_items
                       WHERE user_id = %s
                         AND (done IS NULL OR done = 0)
                         AND dismissed_at IS NULL
                         AND hidden_at IS NULL
                         AND (
                           (deadline IS NOT NULL AND deadline != ''
                            AND date(substr(deadline, 1, 10)) IS NOT NULL
                            AND date(substr(deadline, 1, 10)) >= (NOW() AT TIME ZONE 'UTC')::date + %s::interval
                            AND date(substr(deadline, 1, 10)) <= (NOW() AT TIME ZONE 'UTC')::date + %s::interval)
                           OR
                           ((deadline IS NULL OR deadline = ''
                             OR date(substr(deadline, 1, 10)) IS NULL)
                            AND date(substr(created_at::text, 1, 10)) >= (NOW() AT TIME ZONE 'UTC')::date + %s::interval)
                         )
                       ORDER BY
                         CASE WHEN deadline IS NOT NULL
                                   AND date(substr(deadline, 1, 10)) IS NOT NULL
                              THEN 0 ELSE 1 END ASC,
                         date(substr(deadline, 1, 10)) ASC,
                         created_at DESC
                       LIMIT %s""",
                    (user_id,
                     f'-{int(overdue_grace_days)} days',
                     f'+{int(within_days)} days',
                     f'-{int(undated_recent_days)} days',
                     max(int(limit) * 4, 25))
                )
                rows = [dict(row) for row in cursor.fetchall()]
            seen = set()
            for r in rows:
                key = ' '.join((r.get('task') or '').lower().split())
                if not key or key in seen:
                    continue
                seen.add(key)
                out.append(r)
                if len(out) >= int(limit):
                    break
        except Exception as e:
            print(f"[DB] get_open_decisions failed: {e}")
        return out

    def get_open_action_items(self, user_id: str, horizon_days: int = 61,
                              overdue_grace_days: int = 0,
                              undated_recent_days: int = 30,
                              as_of: str = None) -> List[Dict]:
        """Durable OPEN action items for the holistic briefing, analogous to
        get_week_ahead_events (events). Same §2.4 UTC-anchored translation
        as get_open_decisions.

        `as_of` mirrors database.py's parameter of the same name — parent-local
        anchor day, NULL = the UTC server day (byte-identical to before)."""
        from time_utils import normalize_as_of as _norm_as_of
        _as_of = _norm_as_of(as_of)
        rows: List[Dict] = []
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    """SELECT * FROM action_items
                       WHERE user_id = %s
                         AND (done IS NULL OR done = 0)
                         AND dismissed_at IS NULL
                         AND hidden_at IS NULL
                         AND (
                           (deadline IS NOT NULL AND deadline != ''
                            AND date(substr(deadline, 1, 10)) IS NOT NULL
                            AND date(substr(deadline, 1, 10)) >= COALESCE(%s::date, (NOW() AT TIME ZONE 'UTC')::date) + %s::interval
                            AND date(substr(deadline, 1, 10)) <= COALESCE(%s::date, (NOW() AT TIME ZONE 'UTC')::date) + %s::interval)
                           OR
                           ((deadline IS NULL OR deadline = ''
                             OR date(substr(deadline, 1, 10)) IS NULL)
                            AND date(substr(created_at::text, 1, 10)) >= COALESCE(%s::date, (NOW() AT TIME ZONE 'UTC')::date) + %s::interval)
                         )
                       ORDER BY
                         CASE WHEN deadline IS NOT NULL
                                   AND date(substr(deadline, 1, 10)) IS NOT NULL
                              THEN 0 ELSE 1 END ASC,
                         date(substr(deadline, 1, 10)) ASC,
                         created_at DESC""",
                    (user_id,
                     _as_of, f'-{int(overdue_grace_days)} days',
                     _as_of, f'+{int(horizon_days)} days',
                     _as_of, f'-{int(undated_recent_days)} days'))
                rows = [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] get_open_action_items failed: {e}")
            return []
        seen, deduped = set(), []
        for r in rows:
            key = ' '.join((r.get('task') or '').lower().split())
            if not key or key in seen:
                continue
            seen.add(key)
            deduped.append(r)
        known = {c['name'].strip().lower()
                 for c in (self.get_user_children(user_id) or []) if c.get('name')}
        if known:
            def keep(it):
                c = (it.get('child_name') or '').strip().lower()
                if (not c) or c in ('family', 'both', 'unknown') or c in known:
                    return True
                return (c.split() or [''])[0] in known
            deduped = [r for r in deduped if keep(r)]
        try:
            from family_filters import is_package_pickup_noise as _pkg_noise
            deduped = [r for r in deduped if not _pkg_noise(r.get('task') or '')]
        except Exception as _pe:
            print(f"[DB] package-pickup filter skipped: {_pe}")
        try:
            from family_filters import is_entertainment_festival_noise as _fest
            deduped = [r for r in deduped
                       if not _fest(r.get('task') or '',
                                    r.get('source_subject') or '')]
        except Exception as _fe:
            print(f"[DB] festival-marketing filter skipped: {_fe}")
        try:
            from family_filters import is_legal_boilerplate_task as _legal
            deduped = [r for r in deduped
                       if r.get('user_unhidden_at')
                       or not _legal(r.get('task') or '')]
        except Exception as _le:
            print(f"[DB] legal-boilerplate filter skipped: {_le}")
        return deduped

    def mark_action_hidden(self, user_id: str, item_id: str, reason: str) -> bool:
        """Action-side counterpart of mark_event_hidden. Same
        dismiss-refusal + user-kept semantics, plus the named-kid floor."""
        if _named_kid_hide_floor_enabled() and _reason_is_floored(reason):
            try:
                with self._connection() as conn:
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT task FROM action_items WHERE item_id = %s AND user_id = %s",
                        (item_id, user_id))
                    row = cur.fetchone()
                task = (row[0] if row else '') or ''
                if task and _names_exactly_one_registered_kid(
                        task, self.get_user_children(user_id)):
                    print(f"[named-kid-floor] refused {reason} hide "
                          f"uid={user_id} id={item_id} title={task!r}")
                    return False
            except Exception as _floor_e:
                print(f"[named-kid-floor] action floor check skipped (non-fatal): {_floor_e}")
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE action_items
                       SET hidden_at = %s, hidden_reason = %s
                       WHERE item_id = %s AND user_id = %s
                         AND dismissed_at IS NULL
                         AND user_unhidden_at IS NULL""",
                    (datetime.now(), reason, item_id, user_id),
                )
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] mark_action_hidden failed: {e}")
                return False

    def update_pending_event_title(self, user_id: str, event_id: str,
                                   title: str) -> bool:
        """Rename one stored event (parked-letter row edit). Mirrors
        database.update_pending_event_title. Never touches a dismissed row."""
        title = (title or '').strip()
        if not title:
            return False
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE pending_events SET title = %s "
                "WHERE event_id = %s AND user_id = %s AND dismissed_at IS NULL",
                (title, event_id, user_id))
            return cur.rowcount > 0

    def update_action_item_task(self, user_id: str, item_id: str,
                                task: str) -> bool:
        """Action-side counterpart of update_pending_event_title."""
        task = (task or '').strip()
        if not task:
            return False
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE action_items SET task = %s "
                "WHERE item_id = %s AND user_id = %s AND dismissed_at IS NULL",
                (task, item_id, user_id))
            return cur.rowcount > 0

    def set_item_child_name(self, user_id: str, kind: str, item_id: str,
                            child_name: str) -> bool:
        """Mirror of database.py's set_item_child_name."""
        table, idcol = (('pending_events', 'event_id') if kind == 'event'
                        else ('action_items', 'item_id'))
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                f'UPDATE {table} SET child_name = %s '
                f'WHERE {idcol} = %s AND user_id = %s',
                (child_name, item_id, user_id))
            return cur.rowcount > 0

    def update_pending_event_end_time_if_source(
            self, user_id: str, event_id: str, source_email_id: str,
            end_time: str) -> bool:
        """Mirror of database.py's update_pending_event_end_time_if_source."""
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE pending_events SET end_time = %s "
                "WHERE event_id = %s AND user_id = %s AND source_email_id = %s",
                (end_time, event_id, user_id, source_email_id))
            return cur.rowcount > 0

    def apply_briefing_state_updates(self, user_id: str, updates: list,
                                     current_sources: list,
                                     schedule_only: bool = False) -> dict:
        """Mirror of database.py's apply_briefing_state_updates. Delegates
        to `briefing_state_pg.py`, the Postgres-flavored twin of
        `briefing_state.py` -- same validation rules and rejection
        reasons, dialect-translated SQL. Built 2026-09-11; this method had
        no Postgres twin at all before (the writer proposal path for
        schedule-change / parent-decision corrections), even though it is
        called directly from `oneshot_digest.py`'s live one-brain send
        path."""
        from briefing_state_pg import apply_state_updates
        with self._connection() as conn:
            return apply_state_updates(
                conn, user_id, updates, current_sources,
                schedule_only=schedule_only)

    def register_briefing_item_source(self, user_id: str, item_kind: str,
                                      item_id: str, source: dict) -> bool:
        """Mirror of database.py's register_briefing_item_source."""
        from briefing_state_pg import register_item_source
        with self._connection() as conn:
            return register_item_source(
                conn, user_id, item_kind, item_id, source)

    def get_briefing_remember_state(self, user_id: str,
                                    keep_event=None) -> list:
        """Mirror of database.py's get_briefing_remember_state."""
        from briefing_state_pg import build_remember_state
        with self._connection() as conn:
            return build_remember_state(
                conn, user_id, keep_event=keep_event)

    def annotate_sms_candidates(self, user_id: str, events: list,
                                actions: list):
        """Mirror of database.py's annotate_sms_candidates."""
        from briefing_state_pg import annotate_sms_candidates
        with self._connection() as conn:
            return annotate_sms_candidates(conn, user_id, events, actions)

    def get_schedule_change_event_ids(self, user_id: str) -> set:
        """Mirror of database.py's get_schedule_change_event_ids."""
        with self._connection() as conn:
            cur = conn.cursor()
            cur.execute(
                'SELECT DISTINCT event_id FROM briefing_schedule_changes '
                'WHERE user_id=%s', (user_id,))
            return {row[0] for row in cur.fetchall()}

    def claim_briefing_change_ids(self, user_id: str, owner_id: str,
                                  change_ids: list) -> list:
        """Mirror of database.py's claim_briefing_change_ids. SQLite uses
        BEGIN IMMEDIATE plus a select-then-insert to reserve rows; Postgres
        has no BEGIN IMMEDIATE, so the race guard here is the INSERT's own
        conflict resolution instead of an app-level lock: `ON CONFLICT
        DO NOTHING RETURNING change_id` tells this call exactly which ids
        IT won, which is race-safe under concurrent claims in a way a
        plain select-then-insert is not. Same net result as the SQLite
        twin: unclaimed ids are claimed by this owner; ids already claimed
        by this SAME owner are still allowed; ids held by someone else are
        excluded. Order of the returned list matches `change_ids`."""
        if not change_ids:
            return []
        with self._connection() as conn:
            cur = conn.cursor()
            now = datetime.now()
            cur.execute(
                '''INSERT INTO briefing_change_claims
                       (change_id,user_id,owner_id,claimed_at)
                   SELECT unnest(%s::text[]), %s, %s, %s
                   ON CONFLICT (change_id) DO NOTHING
                   RETURNING change_id''',
                (change_ids, user_id, owner_id, now))
            newly_claimed = {row[0] for row in cur.fetchall()}
            remaining = [cid for cid in change_ids if cid not in newly_claimed]
            owners = {}
            if remaining:
                placeholders = ','.join('%s' for _ in remaining)
                cur.execute(
                    f'SELECT change_id, owner_id FROM briefing_change_claims '
                    f'WHERE change_id IN ({placeholders})', remaining)
                owners = {row[0]: row[1] for row in cur.fetchall()}
            allowed = newly_claimed | {
                cid for cid in remaining if owners.get(cid) == owner_id}
            return [cid for cid in change_ids if cid in allowed]

    def get_last_delivered_digest_snapshot(self, user_id: str):
        """Mirror of database.py's get_last_delivered_digest_snapshot."""
        with self._connection() as conn:
            cur = self._dict_cursor(conn)
            cur.execute(
                """SELECT h.digest_content, h.sent_at FROM digest_history h
                   WHERE h.user_id = %s AND h.resend_message_id IS NOT NULL
                     AND EXISTS (SELECT 1 FROM email_events e
                       WHERE e.event_type = 'email.delivered'
                         AND (e.user_id IS NULL OR e.user_id = h.user_id)
                         AND (e.digest_history_id IS NULL OR
                              CAST(e.digest_history_id AS TEXT) = CAST(h.id AS TEXT))
                         AND e.resend_message_id = h.resend_message_id)
                   ORDER BY h.sent_at DESC, h.id DESC LIMIT 1""",
                (user_id,),
            )
            row = cur.fetchone()
            return dict(row) if row else None

    def get_unconfirmed_schedule_changes(self, user_id: str) -> list:
        """Mirror of database.py's get_unconfirmed_schedule_changes. The
        `||` string concatenation and LIKE pattern are already portable
        Postgres syntax; only the placeholders and row shape differ."""
        with self._connection() as conn:
            cur = self._dict_cursor(conn)
            cur.execute(
                '''SELECT c.* FROM briefing_schedule_changes c
                   WHERE c.user_id=%s AND NOT EXISTS (
                     SELECT 1 FROM digest_history h
                     WHERE h.user_id=c.user_id
                       AND h.resend_message_id IS NOT NULL
                       AND h.digest_content LIKE '%%dn-briefing-change:' ||
                           c.change_id || '%%'
                       AND EXISTS (SELECT 1 FROM email_events e
                         WHERE e.event_type='email.delivered'
                           AND e.resend_message_id=h.resend_message_id
                           AND (e.user_id IS NULL OR e.user_id=h.user_id)
                           AND (e.digest_history_id IS NULL OR
                             CAST(e.digest_history_id AS TEXT)=CAST(h.id AS TEXT))))
                   ORDER BY c.accepted_at,c.change_id''', (user_id,))
            return [dict(row) for row in cur.fetchall()]

    def unhide_action(self, user_id: str, item_id: str,
                      source: str = KEEP_SOURCE_USER) -> bool:
        """Clear hidden_at/reason on an action item. Same `source` provenance
        semantics as unhide_event."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE action_items
                       SET hidden_at = NULL, hidden_reason = NULL,
                           user_unhidden_at = %s, user_unhidden_source = %s
                       WHERE item_id = %s AND user_id = %s""",
                    (datetime.now(), _keep_source(source), item_id, user_id),
                )
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] unhide_action failed: {e}")
                return False

    # Translation of database.Database.set_row_source_email_id. Same hard
    # kind->table map (imported by name rather than re-listed, so the two
    # backends cannot drift on which rows are repairable), %s placeholders.
    def set_row_source_email_id(self, kind: str, row_id: str,
                                gmail_id: str, user_id: str = '') -> bool:
        """Point one stored row's "See email" button at a different
        message, or at none. gmail_id='' clears the id and leaves
        source_subject so the button degrades to a subject search."""
        from database import Database as _SqliteDatabase
        table_key = _SqliteDatabase._SOURCE_LINK_TABLES.get(
            (kind or '').strip())
        if not table_key or not row_id:
            print(f"[DB] set_row_source_email_id refused kind={kind!r}")
            return False
        table, key_col = table_key
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                sql = (f"UPDATE {table} SET source_email_id = %s "
                       f"WHERE {key_col} = %s")
                params = [(gmail_id or '').strip() or None, row_id]
                if user_id:
                    sql += " AND user_id = %s"
                    params.append(user_id)
                cursor.execute(sql, params)
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] set_row_source_email_id failed: {e}")
                return False

    def is_action_hidden(self, item_id: str) -> bool:
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT hidden_at FROM action_items WHERE item_id = %s",
                    (item_id,),
                )
                row = cursor.fetchone()
                return row is not None and row[0] is not None
        except Exception:
            return False


    # ============ DIGEST_JOBS ============

    def create_digest_job(self, user_id: str, trigger_source: str = 'manual',
                          retry_count: int = 0, parent_job_id: str = None) -> str:
        """Create a digest job to track a digest attempt. Returns the job ID."""
        job_id = str(uuid.uuid4())
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO digest_jobs (id, user_id, status, trigger_source, retry_count, parent_job_id) "
                "VALUES (%s, %s, 'running', %s, %s, %s)",
                (job_id, user_id, trigger_source, retry_count, parent_job_id)
            )
        return job_id

    def record_horizon_empty_proof(self, user_id: str, proof_key: str,
                                   intended_slot: str,
                                   parent_job_id: str = None) -> str:
        """Atomically record one terminal no-email proof. Mirrors the
        SQLite twin exactly; `INSERT OR IGNORE` -> `ON CONFLICT (id) DO
        NOTHING`, `BEGIN IMMEDIATE` -> nothing (the whole `with
        self._connection()` block is already one transaction here)."""
        key = re.sub(r'[^A-Za-z0-9_.:-]+', '-', str(proof_key or '')).strip('-')
        slot = _normalize_utc_slot_iso(intended_slot)
        if not key or not slot:
            raise ValueError('horizon-empty proof requires key and slot')
        proof_id = f'horizon-empty:{key}'
        error = ('served without email: all rows begin beyond 90 days; '
                 f'slot_at={slot}')
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO digest_jobs
                       (id, user_id, status, trigger_source, error,
                        completed_at, retry_count, parent_job_id)
                   VALUES (%s, %s, 'success', 'horizon_empty', %s,
                           CURRENT_TIMESTAMP, 0, %s)
                   ON CONFLICT (id) DO NOTHING""",
                (proof_id, user_id, error, parent_job_id))
            dict_cursor = self._dict_cursor(conn)
            dict_cursor.execute(
                'SELECT * FROM digest_jobs WHERE id = %s',
                (proof_id,))
            row = dict_cursor.fetchone()
            proof = dict(row) if row else {}
            if (proof.get('user_id') != user_id
                    or proof.get('status') != 'success'
                    or proof.get('trigger_source') != 'horizon_empty'
                    or f'slot_at={slot}' not in str(proof.get('error') or '')):
                raise RuntimeError(
                    'horizon-empty proof key belongs to different facts')
        return proof_id

    def has_horizon_empty_proof_for_slot(
            self, user_id: str, intended_slot: str):
        """Fail-soft exact-slot lookup for a terminal no-email proof."""
        try:
            slot = _normalize_utc_slot_iso(intended_slot)
            if not slot:
                raise ValueError('horizon-empty lookup requires aware slot')
            error = ('served without email: all rows begin beyond 90 days; '
                     f'slot_at={slot}')
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT 1 FROM digest_jobs WHERE user_id = %s "
                    "AND trigger_source = 'horizon_empty' "
                    "AND status = 'success' AND error = %s LIMIT 1",
                    (user_id, error))
                row = cursor.fetchone()
            return row is not None
        except Exception as e:
            print(f"[DB] exact horizon-empty proof lookup failed: {e}")
            return None

    def complete_digest_job(self, job_id: str, status: str = 'success', error: str = None):
        """Mark a digest job as completed (success or failed).

        Same as database.py's twin, including releasing the briefing-build
        checkpoint lease the job holds (`Checkpoints.finish`).
        `briefing_checkpoints.Checkpoints` accepts a database object, so it
        runs on this backend's own connection (briefing_builds /
        briefing_checkpoints are Alembic 0046 tables)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT checkpoint_build_id, checkpoint_lease_token "
                "FROM digest_jobs WHERE id = %s", (job_id,))
            checkpoint = cursor.fetchone()
            cursor.execute(
                "UPDATE digest_jobs SET status = %s, error = %s, completed_at = %s WHERE id = %s",
                (status, error, datetime.now(), job_id)
            )
        if checkpoint and checkpoint[0] and checkpoint[1]:
            try:
                from briefing_checkpoints import Checkpoints, LeaseLostError
                terminal = ('completed' if status in {
                    'success', 'skipped', 'skipped_duplicate',
                    'duplicate_blocked'} else 'failed')
                Checkpoints(self, enabled=True).finish(
                    checkpoint[0], checkpoint[1], terminal)
            except LeaseLostError:
                pass
            except Exception as checkpoint_error:
                print(f"[briefing-checkpoint] finish failed for job {job_id}: "
                      f"{checkpoint_error}")

    def attach_digest_job_checkpoint(self, job_id: str, build_id: str,
                                     lease_token: str) -> None:
        """Persist the checkpoint lease owned by a running digest job."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE digest_jobs
                   SET checkpoint_build_id = %s, checkpoint_lease_token = %s
                   WHERE id = %s AND status = 'running'""",
                (build_id, lease_token, job_id))
            changed = cursor.rowcount
        if changed != 1:
            raise RuntimeError("digest job is no longer running")

    def renew_digest_job_checkpoint(self, job_id: str) -> bool:
        """Renew the live checkpoint lease attached to this digest job."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT checkpoint_build_id, checkpoint_lease_token "
                "FROM digest_jobs WHERE id = %s AND status = 'running'",
                (job_id,))
            row = cursor.fetchone()
        if not row or not row[0] or not row[1]:
            return False
        from briefing_checkpoints import Checkpoints
        return Checkpoints(self, enabled=True,
                           lease_seconds=4 * 60 * 60).renew(row[0], row[1])

    def get_digest_job(self, job_id: str) -> Optional[Dict]:
        """Get a digest job by ID."""
        # 2026-09-01: pass the knob explicitly. STALE_DIGEST_JOB_MINUTES
        # is the module DEFAULT (40); the live value is stale_job_minutes()
        # (75 in prod). A bare call here silently ran the sweep at 40 and
        # killed Becky's working 45-minute letter from an incidental job
        # lookup, while the watchdog itself was correctly using 75.
        self.expire_stale_digest_jobs(max_age_minutes=stale_job_minutes())
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM digest_jobs WHERE id = %s", (job_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def expire_stale_digest_jobs(self, max_age_minutes: int = STALE_DIGEST_JOB_MINUTES) -> List[Dict]:
        """Mark digest jobs stuck in 'running' for too long — same three-step
        recovery sequence as database.py (success-check guard, auto-retry
        once, give up + alert). See the SQLite docstring for the full
        rationale; this docstring covers only what's different here.

        Two translations of note:

        1. The IN (...)/NOT IN (...) trigger-source checks became
           `= ANY(%s)` / `NOT (... = ANY(%s))` over a Python list — Postgres's
           native array support means the whole SLOW_TRIGGERS tuple travels
           as one parameter, no dynamic placeholder-count string building
           needed (that was only required for SQLite's one-`?`-per-value
           style).

        2. The step-1 success-check used to need a NEW relative-date shape
           (`%s::timestamp + INTERVAL 'N minutes'` over a bound parameter,
           a job's own `created_at`). That upper bound was REMOVED from
           both backends on 2026-08-31 — a fixed window shorter than a
           letter takes made an already-sent job look unsent and mailed the
           family a second copy — so the check is now a plain
           `sent_at >= created_at` and the shape is gone from both.
        """
        SLOW_TRIGGERS = SLOW_DIGEST_JOB_TRIGGERS
        slow_age_minutes = 90

        retries_to_spawn = []

        with self._connection() as conn:
            cursor = conn.cursor()

            # Newest first — see the SQLite twin. A stale retry must not
            # look "live" to an older original in the same sweep.
            cursor.execute(
                f"""SELECT dj.id, dj.user_id, u.email, dj.trigger_source,
                          dj.created_at, dj.retry_count, dj.parent_job_id,
                          dj.checkpoint_build_id, dj.checkpoint_lease_token
                   FROM digest_jobs dj
                   LEFT JOIN users u ON u.id = dj.user_id
                   WHERE dj.status = 'running'
                   AND (
                       (dj.trigger_source = ANY(%s)
                            AND dj.created_at < (NOW() AT TIME ZONE 'UTC') - INTERVAL '{slow_age_minutes} minutes')
                       OR (NOT (dj.trigger_source = ANY(%s))
                            AND dj.created_at < (NOW() AT TIME ZONE 'UTC') - INTERVAL '{max_age_minutes} minutes')
                   )
                   ORDER BY dj.created_at DESC""",
                (list(SLOW_TRIGGERS), list(SLOW_TRIGGERS)),
            )
            stale_jobs = cursor.fetchall()

            if not stale_jobs:
                return []

            # Lazy-import the alert sender so a circular import in tests
            # doesn't crash the watchdog. Best-effort.
            try:
                from web_server import _send_admin_alert
            except Exception:
                _send_admin_alert = None

            for job in stale_jobs:
                (job_id, user_id, email, trigger_source, created_at, retry_count,
                 parent_job_id, checkpoint_build_id, checkpoint_lease_token) = job
                retry_count = retry_count or 0
                threshold = slow_age_minutes if trigger_source in SLOW_TRIGGERS else max_age_minutes

                # Durable briefing lease (same check as the SQLite twin): a
                # build that still holds a live, unexpired lease is working,
                # whatever its age. lease_expires_at is ISO text with a +00:00
                # suffix on both engines, compared as text.
                if checkpoint_build_id and checkpoint_lease_token:
                    cursor.execute(
                        """SELECT 1 FROM briefing_builds
                           WHERE build_id = %s AND status = 'active'
                             AND lease_token = %s
                             AND lease_expires_at > to_char(
                                 NOW() AT TIME ZONE 'UTC',
                                 'YYYY-MM-DD"T"HH24:MI:SS.US') || '+00:00'""",
                        (checkpoint_build_id, checkpoint_lease_token),
                    )
                    if cursor.fetchone():
                        print(f"[Watchdog] Job {job_id} left running: "
                              "durable briefing lease is live")
                        continue

                # In-process liveness (2026-09-13, Maisie): the build thread
                # that owns this row is usually still alive on this very
                # worker. Age alone called a healthy 95-minute freeze build
                # an orphan and spawned two more full builds. The durable
                # lease above is the real answer but is off in prod; this is
                # its process-local twin. A restart empties the registry, so
                # a row left 'running' by a dead process still expires
                # exactly as before. Past the ceiling the job is treated as
                # hung and the old path runs.
                _alive, _why = _job_liveness.watchdog_leaves_running(job_id)
                if _alive:
                    print(f"[Watchdog] Job {job_id} left running: {_why} "
                          f"(user={email or user_id})")
                    continue

                # Step 1: success-check. created_at here is a bound parameter
                # (this job's own timestamp), not 'now' — see docstring note 2.
                cursor.execute(
                    """SELECT id, sent_at FROM digest_history
                       WHERE user_id = %s
                         AND sent_at >= %s
                       ORDER BY sent_at ASC LIMIT 1""",
                    (user_id, created_at),
                )
                history_row = cursor.fetchone()
                if history_row:
                    cursor.execute(
                        "UPDATE digest_jobs SET status = 'success', error = %s, "
                        "completed_at = %s WHERE id = %s AND status = 'running'",
                        (
                            f'Auto-resolved: digest_history row {history_row[0]} confirms send at {history_row[1]}',
                            datetime.now(),
                            job_id,
                        ),
                    )
                    if cursor.rowcount:
                        print(
                            f"[Watchdog] Job {job_id} auto-resolved from digest_history (user={email or user_id})"
                        )
                    continue

                # Match the SQLite reconciliation before considering a retry:
                # a completed scheduled artifact makes an older overlapping
                # freeze build unnecessary. The releaser owns the send.
                if trigger_source == 'freeze_build':
                    cursor.execute(
                        """SELECT id, reasons, user_email, html, subject,
                                  recipients
                           FROM held_digests
                           WHERE user_id = %s AND status = 'held'
                             AND created_at >= %s
                           ORDER BY created_at DESC, id DESC""",
                        (user_id, created_at),
                    )
                    ready_hold = next((row for row in cursor.fetchall()
                                       if _is_ready_scheduled_freeze_hold(
                                           row[1], row[2], row[3], row[4],
                                           row[5], created_at)), None)
                    if ready_hold:
                        cursor.execute(
                            "UPDATE digest_jobs SET status = 'skipped', "
                            "error = %s, completed_at = %s "
                            "WHERE id = %s AND status = 'running' "
                            "AND EXISTS (SELECT 1 FROM held_digests "
                            "WHERE id = %s AND status = 'held')",
                            (
                                f'Auto-resolved: held_digests row '
                                f'{ready_hold[0]} is ready for its scheduled '
                                f'release; stale freeze build closed without retry',
                                datetime.now(), job_id, ready_hold[0],
                            ),
                        )
                        if cursor.rowcount:
                            print(f"[Watchdog] Job {job_id} closed: scheduled "
                                  f"freeze row {ready_hold[0]} is ready "
                                  f"(user={email or user_id})")
                        continue

                # Step 1b (after the success check, so an already-sent
                # job still resolves; 2026-09-02): a family's first two
                # letters are never called orphaned before
                # FIRST_LETTERS_JOB_MINUTES.
                _age = _job_age_minutes(created_at)
                if (_age is not None and _age < FIRST_LETTERS_JOB_MINUTES
                        and _inside_first_letters(cursor, user_id, '%s')):
                    print(f"[Watchdog] Job {job_id} left running: one of "
                          f"the family's first two letters, {_age:.0f} min "
                          f"in, patience is {FIRST_LETTERS_JOB_MINUTES} "
                          f"(user={email or user_id})")
                    continue

                # Step 2: respawn. Same predicate the SQLite backend
                # asks (digest_recovery.should_retry_orphan), imported by
                # name rather than re-implemented, so the two backends
                # cannot drift on how many second chances a killed letter
                # gets. Gated by DIGEST_RETRY_LADDER, default OFF =
                # give up after one, exactly as before.
                try:
                    import digest_recovery as _dr
                    _retry_again = _dr.should_retry_orphan(retry_count)
                except Exception:                 # noqa: BLE001 — fail-safe
                    _retry_again = (retry_count == 0)
                if _retry_again:
                    # A NEWER gather is still running — see SQLite twin.
                    # Becky 2026-08-31: retrying a dead pre-restart row
                    # piled a second gather onto the live one. The sibling
                    # must itself be fresh; a stale retry this sweep is
                    # about to give up is not a live gather. First-letters
                    # patience applies to the sibling too (see SQLite twin).
                    _sib_slow, _sib_max = slow_age_minutes, max_age_minutes
                    if _inside_first_letters(cursor, user_id, '%s'):
                        _sib_slow = max(_sib_slow, FIRST_LETTERS_JOB_MINUTES)
                        _sib_max = max(_sib_max, FIRST_LETTERS_JOB_MINUTES)
                    cursor.execute(
                        f"""SELECT id FROM digest_jobs WHERE user_id = %s
                            AND status = 'running' AND id != %s
                            AND created_at > %s
                            AND NOT (
                                (trigger_source = ANY(%s)
                                     AND created_at < (NOW() AT TIME ZONE 'UTC') - INTERVAL '{_sib_slow} minutes')
                                OR (NOT (trigger_source = ANY(%s))
                                     AND created_at < (NOW() AT TIME ZONE 'UTC') - INTERVAL '{_sib_max} minutes')
                            )
                            LIMIT 1""",
                        (user_id, job_id, created_at,
                         list(SLOW_TRIGGERS), list(SLOW_TRIGGERS)),
                    )
                    _newer = cursor.fetchone()
                    _already = any(r['user_id'] == user_id
                                   for r in retries_to_spawn)
                    if _newer or _already:
                        _live = (_newer[0] if _newer
                                 else 'retry already queued this sweep')
                        cursor.execute(
                            "UPDATE digest_jobs SET status = 'failed', error = %s, "
                            "completed_at = %s WHERE id = %s AND status = 'running'",
                            (
                                f'A newer letter is already being written '
                                f'({_live}); no retry spawned',
                                datetime.now(),
                                job_id,
                            ),
                        )
                        if cursor.rowcount:
                            print(
                                f"[Watchdog] Job {job_id} skipped retry — "
                                f"newer job still running ({_live}) "
                                f"(user={email or user_id})"
                            )
                        continue
                    # ATOMIC CLAIM — see the SQLite twin's docstring. Only
                    # the sweep that flips this row out of 'running' spawns
                    # the retry; concurrent sweeps see 0 rows and stop.
                    cursor.execute(
                        "UPDATE digest_jobs SET status = 'failed', error = %s, "
                        "completed_at = %s WHERE id = %s AND status = 'running'",
                        (
                            f'Stale after {threshold} minutes; auto-retry spawned',
                            datetime.now(),
                            job_id,
                        ),
                    )
                    if not cursor.rowcount:
                        print(
                            f"[Watchdog] Job {job_id} already claimed by another "
                            f"sweep — no retry spawned (user={email or user_id})"
                        )
                        continue
                    retries_to_spawn.append({
                        'user_id': user_id,
                        'trigger_source': trigger_source,
                        'original_job_id': job_id,
                        'retry_count': retry_count + 1,
                    })
                    print(
                        f"[Watchdog] Job {job_id} marked orphan, scheduling retry "
                        f"(user={email or user_id}, trigger={trigger_source})"
                    )
                    continue

                # Step 3: give up + alert. The per-failure alert below is
                # muted by ONESHOT_FAILCLOSED_ALERTS; the family-level
                # "got no briefing today" mail lives in
                # digest_recovery._alert_exhausted and is not muted.
                # Same atomic claim as step 2 — otherwise every concurrent
                # sweep sends the founder its own copy of this alert.
                cursor.execute(
                    "UPDATE digest_jobs SET status = 'failed', error = %s, "
                    "completed_at = %s WHERE id = %s AND status = 'running'",
                    (
                        f'Timed out after retry (exceeded {threshold} minutes twice)',
                        datetime.now(),
                        job_id,
                    ),
                )
                if not cursor.rowcount:
                    continue
                print(
                    f"[Watchdog] Job {job_id} giving up after "
                    f"{retry_count} retr{'y' if retry_count == 1 else 'ies'} "
                    f"(user={email or user_id}, trigger={trigger_source}) — "
                    f"this family has no letter unless recovery sends one"
                )
                if _send_admin_alert is not None:
                    try:
                        _send_admin_alert(
                            ("Action needed: DailyNest briefing timed out "
                             f"for {email or user_id}"),
                            ("Automatic timeout recovery is finished. "
                             f"Job {job_id} ({trigger_source}), the retry "
                             f"of {parent_job_id}, stayed running for more "
                             f"than {threshold} minutes.\n\nWhat to do: "
                             "Open /admin/digest-jobs, confirm no briefing "
                             "was sent, inspect the latest job, and rerun "
                             "only after fixing the failure."),
                        )
                    except Exception as e:
                        print(f"[Watchdog] Alert send failed: {e}")

        return retries_to_spawn

    def has_running_digest_job(self, user_id: str) -> bool:
        """True if this user has any digest_jobs row still 'running'.

        Does NOT expire stale jobs. Fail-closed (True) on error so a
        retry spawn never piles onto a gather we cannot see. Imported
        shape matches database.Database.has_running_digest_job.
        """
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT 1 FROM digest_jobs WHERE user_id = %s "
                    "AND status = 'running' LIMIT 1",
                    (user_id,),
                )
                row = cursor.fetchone()
            return row is not None
        except Exception as e:                       # noqa: BLE001 — fail-closed
            print(f"[DB] has_running_digest_job failed for {user_id} "
                  f"(treating as running): {e}")
            return True

    def get_latest_digest_job(self, user_id: str) -> Optional[Dict]:
        """Get the most recent digest job for a user."""
        # 2026-09-01: pass the knob explicitly. STALE_DIGEST_JOB_MINUTES
        # is the module DEFAULT (40); the live value is stale_job_minutes()
        # (75 in prod). A bare call here silently ran the sweep at 40 and
        # killed Becky's working 45-minute letter from an incidental job
        # lookup, while the watchdog itself was correctly using 75.
        self.expire_stale_digest_jobs(max_age_minutes=stale_job_minutes())
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM digest_jobs WHERE user_id = %s ORDER BY created_at DESC LIMIT 1",
                (user_id,)
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_latest_sending_digest_job(self, user_id: str) -> Optional[Dict]:
        """Mirror of database.py's get_latest_sending_digest_job: excludes
        the signup backfill ('initial_scan'), the exact-slot no-email proof
        ('horizon_empty') and the first-send readiness gate's 'skipped'."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM digest_jobs WHERE user_id = %s "
                "AND trigger_source NOT IN ('initial_scan', 'horizon_empty') "
                "AND status != 'skipped' "
                "ORDER BY created_at DESC LIMIT 1",
                (user_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def count_paused_digest_jobs_today(self) -> int:
        """Distinct users whose digest was skipped by DIGESTS_PAUSED today
        (UTC day) — the N in the once-a-day founder pause alert.

        §2.4 catalog: date('now') -> (NOW() AT TIME ZONE 'UTC')::date;
        date(created_at) -> created_at::date (a real TIMESTAMP column here,
        not TEXT, so no extra ::text cast needed per §2.18)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(DISTINCT user_id) FROM digest_jobs "
                "WHERE status = 'paused' AND created_at::date = (NOW() AT TIME ZONE 'UTC')::date"
            )
            row = cursor.fetchone()
            return int(row[0] if row else 0)

    # ============ DIGEST_HISTORY ============

    def log_digest(self, email_count: int, items_extracted: int, content: str,
                   user_id: str = None, digest_state: str = None,
                   resend_message_id: str = None, subject: str = None):
        """Log a sent digest for history.

        Returns the new digest_history row id (B1 phase 1, 2026-08-04 —
        RETURNING id, the §2.21 identity-PK idiom) so the render-manifest
        persist can link its 'sent' row. Additive: existing callers ignore
        the return value."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO digest_history
                   (user_id, email_count, items_extracted, digest_content,
                    digest_state, resend_message_id, subject)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)
                   RETURNING id""",
                (user_id, email_count, items_extracted, content,
                 digest_state, resend_message_id, subject)
            )
            row = cursor.fetchone()
            if user_id:
                from classroom_opening import receipt_keys
                cursor.executemany(
                    """INSERT INTO classroom_opening_receipts
                       (user_id, source_key) VALUES (%s, %s)
                       ON CONFLICT (user_id, source_key) DO NOTHING""",
                    [(user_id, key) for key in receipt_keys(content)],
                )
            return row[0] if row else None

    def get_classroom_opening_receipts(self, user_id: str, keys) -> set:
        """Return the requested classroom source keys already delivered."""
        import re
        valid = sorted({str(key) for key in (keys or [])
                        if re.fullmatch(r'[a-f0-9]{64}', str(key))})
        if not user_id or not valid:
            return set()
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT source_key FROM classroom_opening_receipts
                   WHERE user_id = %s AND source_key = ANY(%s)""",
                (user_id, valid),
            )
            return {row[0] for row in cursor.fetchall()}

    def set_digest_history_sent_at(self, history_id, sent_at: str) -> bool:
        """Re-date one digest_history row — see the SQLite twin. Same
        contract: the 'YYYY-MM-DD HH:MM:SS' UTC string the column stores."""
        if not history_id or not sent_at:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE digest_history SET sent_at = %s WHERE id = %s",
                (sent_at, history_id))
            return cursor.rowcount > 0


    def backdate_digest_job(self, job_id, stamp: str) -> bool:
        """Re-date one digest_jobs row (created_at AND completed_at) to
        the instant a letter really went. Only hand_send.record_external_letter
        uses this, so a letter mailed outside the app is filed under the
        send slot it belonged to, not the slot the record was typed in.
        `stamp` is the 'YYYY-MM-DD HH:MM:SS' UTC string the columns store."""
        if not job_id or not stamp:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE digest_jobs SET created_at = %s, completed_at = %s "
                "WHERE id = %s",
                (stamp, stamp, job_id))
            return cursor.rowcount > 0
    def get_recent_digest_subjects(self, user_id: str, days: int = 7) -> list:
        """Non-null BASE subjects of this user's digests sent in the last
        ``days`` days, newest first. Fail-soft to [] — a read error must
        never affect a send.

        §2.4 catalog case: datetime('now', ?) -> (NOW() AT TIME ZONE 'UTC')
        + %s::interval, the bound parameter string ('-7 days') reused
        verbatim."""
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT subject FROM digest_history
                       WHERE user_id = %s AND subject IS NOT NULL
                         AND sent_at >= (NOW() AT TIME ZONE 'UTC') + %s::interval
                       ORDER BY sent_at DESC LIMIT 20""",
                    (user_id, f'-{int(days)} days'))
                return [r[0] for r in cursor.fetchall() if r[0]]
        except Exception as e:
            print(f"[digest-history] recent-subjects read failed (fail-soft): {e}")
            return []

    def get_user_digest_history(self, user_id: str, limit: int = 10) -> List[Dict]:
        """Get recent digest history for a user."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT * FROM digest_history
                   WHERE user_id = %s
                   ORDER BY sent_at DESC
                   LIMIT %s""",
                (user_id, limit)
            )
            return [dict(row) for row in cursor.fetchall()]

    # ============ CLAUDE_CALLS (spend telemetry) ============

    def record_claude_call(self, caller: str, model: str,
                            input_tokens: int = 0, output_tokens: int = 0,
                            user_id: str = None, *,
                            provider: str = None, requested_model: str = None,
                            outcome: str = 'ok', duration_ms: int = None,
                            cache_read_tokens: int = 0,
                            cache_write_tokens: int = 0,
                            reasoning_tokens: int = 0,
                            billed_usd: float = None, job_id: str = None,
                            attempt: int = None, source_kind: str = None,
                            error_class: str = None) -> None:
        """See database.py's record_claude_call docstring — same
        positional signature, same keyword-only accounting-accuracy
        fields (cost plan Step G, 2026-09-15), same fail-soft contract."""
        if not caller:
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO claude_calls
                       (caller, model, input_tokens, output_tokens, user_id,
                        provider, requested_model, outcome, duration_ms,
                        cache_read_tokens, cache_write_tokens,
                        reasoning_tokens, billed_usd, job_id, attempt,
                        source_kind, error_class)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (caller, model or '', int(input_tokens or 0),
                     int(output_tokens or 0), user_id,
                     provider or '', requested_model or (model or ''),
                     outcome or 'ok', duration_ms,
                     int(cache_read_tokens or 0), int(cache_write_tokens or 0),
                     int(reasoning_tokens or 0), billed_usd,
                     job_id, attempt, source_kind, error_class)
                )
        except Exception as e:
            print(f"[claude_call] log failed: {e}")

    def get_claude_spend_rollup(self, days: int = 7) -> List[Dict]:
        """§2.4 catalog: datetime('now', '-N days') (inlined interval) ->
        (NOW() AT TIME ZONE 'UTC') + INTERVAL '-N days'. Same NULL-outcome-
        is-ok convention and column set as database.py's version."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT COALESCE(provider, '') AS provider,
                              caller, model,
                              COUNT(*) AS calls,
                              COALESCE(SUM(input_tokens), 0) AS input_tokens,
                              COALESCE(SUM(output_tokens), 0) AS output_tokens,
                              COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
                              COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
                              COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens,
                              SUM(CASE WHEN outcome IS NULL
                                        OR outcome IN ('ok', 'ok_no_usage')
                                   THEN 1 ELSE 0 END) AS ok_calls,
                              SUM(CASE WHEN outcome IS NOT NULL
                                        AND outcome NOT IN ('ok', 'ok_no_usage')
                                   THEN 1 ELSE 0 END) AS failed_calls,
                              SUM(billed_usd) AS billed_usd,
                              SUM(CASE WHEN billed_usd IS NOT NULL
                                   THEN 1 ELSE 0 END) AS billed_calls,
                              SUM(CASE WHEN billed_usd IS NULL
                                        AND COALESCE(input_tokens,0)+COALESCE(output_tokens,0)
                                            +COALESCE(cache_read_tokens,0)+COALESCE(cache_write_tokens,0)
                                            +COALESCE(reasoning_tokens,0) = 0
                                   THEN 1 ELSE 0 END) AS unknown_calls,
                              COALESCE(SUM(CASE WHEN billed_usd IS NULL THEN input_tokens ELSE 0 END), 0) AS unbilled_input_tokens,
                              COALESCE(SUM(CASE WHEN billed_usd IS NULL THEN output_tokens ELSE 0 END), 0) AS unbilled_output_tokens,
                              COALESCE(SUM(CASE WHEN billed_usd IS NULL THEN cache_read_tokens ELSE 0 END), 0) AS unbilled_cache_read_tokens,
                              COALESCE(SUM(CASE WHEN billed_usd IS NULL THEN cache_write_tokens ELSE 0 END), 0) AS unbilled_cache_write_tokens,
                              COALESCE(SUM(CASE WHEN billed_usd IS NULL THEN reasoning_tokens ELSE 0 END), 0) AS unbilled_reasoning_tokens
                       FROM claude_calls
                       WHERE called_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days)} days'
                       GROUP BY provider, caller, model
                       ORDER BY (COALESCE(SUM(input_tokens), 0) +
                                COALESCE(SUM(output_tokens), 0)) DESC""",
                )
                cols = [c[0] for c in cursor.description]
                rows = [dict(zip(cols, row)) for row in cursor.fetchall()]
                for r in rows:
                    r['provider'] = r.get('provider') or ''
                    r['ok_calls'] = int(r.get('ok_calls') or 0)
                    r['failed_calls'] = int(r.get('failed_calls') or 0)
                    r['billed_calls'] = int(r.get('billed_calls') or 0)
                    r['unknown_calls'] = int(r.get('unknown_calls') or 0)
                    for k in ('unbilled_input_tokens', 'unbilled_output_tokens',
                              'unbilled_cache_read_tokens', 'unbilled_cache_write_tokens',
                              'unbilled_reasoning_tokens'):
                        r[k] = int(r.get(k) or 0)
                return rows
        except Exception as e:
            print(f"[claude_spend] rollup failed: {e}")
            return []

    def get_claude_spend_daily(self, days: int = 30) -> List[Dict]:
        """See database.py's version. `day` is a 'YYYY-MM-DD' string via
        to_char, not a raw date object, so both backends return the same
        Python type."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT to_char(called_at, 'YYYY-MM-DD') AS day,
                              COALESCE(provider, '') AS provider,
                              caller, model,
                              COUNT(*) AS calls,
                              SUM(CASE WHEN outcome IS NULL
                                        OR outcome IN ('ok', 'ok_no_usage')
                                   THEN 1 ELSE 0 END) AS ok_calls,
                              SUM(CASE WHEN outcome IS NOT NULL
                                        AND outcome NOT IN ('ok', 'ok_no_usage')
                                   THEN 1 ELSE 0 END) AS failed_calls,
                              SUM(CASE WHEN outcome = 'timeout'
                                   THEN 1 ELSE 0 END) AS timeout_calls,
                              COALESCE(SUM(input_tokens), 0) AS input_tokens,
                              COALESCE(SUM(output_tokens), 0) AS output_tokens,
                              COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
                              COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
                              COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens,
                              SUM(billed_usd) AS billed_usd,
                              SUM(CASE WHEN billed_usd IS NOT NULL
                                   THEN 1 ELSE 0 END) AS billed_calls,
                              COALESCE(SUM(duration_ms), 0) AS duration_ms_total,
                              SUM(CASE WHEN billed_usd IS NULL
                                        AND COALESCE(input_tokens,0)+COALESCE(output_tokens,0)
                                            +COALESCE(cache_read_tokens,0)+COALESCE(cache_write_tokens,0)
                                            +COALESCE(reasoning_tokens,0) = 0
                                   THEN 1 ELSE 0 END) AS unknown_calls,
                              COALESCE(SUM(CASE WHEN billed_usd IS NULL THEN input_tokens ELSE 0 END), 0) AS unbilled_input_tokens,
                              COALESCE(SUM(CASE WHEN billed_usd IS NULL THEN output_tokens ELSE 0 END), 0) AS unbilled_output_tokens,
                              COALESCE(SUM(CASE WHEN billed_usd IS NULL THEN cache_read_tokens ELSE 0 END), 0) AS unbilled_cache_read_tokens,
                              COALESCE(SUM(CASE WHEN billed_usd IS NULL THEN cache_write_tokens ELSE 0 END), 0) AS unbilled_cache_write_tokens,
                              COALESCE(SUM(CASE WHEN billed_usd IS NULL THEN reasoning_tokens ELSE 0 END), 0) AS unbilled_reasoning_tokens
                       FROM claude_calls
                       WHERE called_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days)} days'
                       GROUP BY day, provider, caller, model
                       ORDER BY day, provider, caller""",
                )
                cols = [c[0] for c in cursor.description]
                rows = [dict(zip(cols, row)) for row in cursor.fetchall()]
                for r in rows:
                    r['provider'] = r.get('provider') or ''
                    for k in ('ok_calls', 'failed_calls', 'timeout_calls',
                              'billed_calls', 'unknown_calls'):
                        r[k] = int(r.get(k) or 0)
                    for k in ('unbilled_input_tokens', 'unbilled_output_tokens',
                              'unbilled_cache_read_tokens', 'unbilled_cache_write_tokens',
                              'unbilled_reasoning_tokens'):
                        r[k] = int(r.get(k) or 0)
                return rows
        except Exception as e:
            print(f"[claude_spend] daily failed: {e}")
            return []

    def count_letters_sent_by_day(self, days: int = 30) -> Dict[str, int]:
        """See database.py's version."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT to_char(sent_at, 'YYYY-MM-DD') AS day, COUNT(*) AS n
                       FROM digest_history
                       WHERE sent_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days)} days'
                       GROUP BY day""",
                )
                return {row[0]: row[1] for row in cursor.fetchall()}
        except Exception as e:
            print(f"[claude_spend] letters-by-day failed: {e}")
            return {}

    # ============ EMAIL_EVENTS (Resend webhook) ============

    def record_email_event(self, resend_event_id: str, event_type: str,
                            recipient_email: str = None,
                            resend_message_id: str = None,
                            occurred_at: str = None,
                            user_agent: str = None,
                            raw_payload: str = None) -> Dict:
        """Record an inbound Resend webhook event. Idempotent on
        resend_event_id (§2.3: INSERT OR IGNORE -> ON CONFLICT
        (resend_event_id) DO NOTHING, targeting the column's UNIQUE
        constraint).

        Side effect: when event_type == 'email.opened', denormalizes
        first-open onto the matching digest_history row. saved=True means
        committed or confirmed duplicate; a failed save must be retried."""
        out = {'inserted': False, 'matched_digest_history_id': None}
        if not resend_event_id or not event_type:
            return out
        out['saved'] = False

        digest_history_id = None
        user_id = None
        try:
            with self._connection() as conn:
                cur = self._dict_cursor(conn)
                if resend_message_id:
                    cur.execute(
                        "SELECT id, user_id FROM digest_history "
                        "WHERE resend_message_id = %s ORDER BY sent_at DESC LIMIT 1",
                        (resend_message_id,),
                    )
                    row = cur.fetchone()
                    if row:
                        digest_history_id = row['id']
                        user_id = row['user_id']
                if not digest_history_id and recipient_email:
                    cur.execute(
                        """SELECT dh.id, dh.user_id FROM digest_history dh
                           LEFT JOIN users u ON u.id = dh.user_id
                           WHERE LOWER(u.email) = LOWER(%s)
                             AND dh.sent_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-7 days'
                           ORDER BY dh.sent_at DESC LIMIT 1""",
                        (recipient_email,),
                    )
                    row = cur.fetchone()
                    if row:
                        digest_history_id = row['id']
                        user_id = row['user_id']
        except Exception:
            print("[email_event] digest lookup failed; event not saved")
            return out

        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    """INSERT INTO email_events
                       (resend_event_id, resend_message_id, event_type,
                        recipient_email, digest_history_id, user_id,
                        user_agent, occurred_at, raw_payload)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (resend_event_id) DO NOTHING""",
                    (resend_event_id, resend_message_id, event_type,
                     (recipient_email or '').lower() or None,
                     digest_history_id, user_id,
                     (user_agent or '')[:500] or None,
                     occurred_at, (raw_payload or '')[:4000] or None),
                )
                inserted = cur.rowcount > 0

                if inserted and event_type == 'email.opened' and digest_history_id:
                    cur.execute(
                        """UPDATE digest_history
                           SET opens_count = COALESCE(opens_count, 0) + 1,
                               opened_at = COALESCE(opened_at, %s)
                           WHERE id = %s""",
                        (occurred_at, digest_history_id),
                    )
            out['inserted'] = inserted
            out['saved'] = True
        except Exception:
            print("[email_event] save failed; event not saved")

        out['matched_digest_history_id'] = digest_history_id
        return out

    def get_open_rate_metrics(self, days_back: int = 7) -> Dict:
        """Aggregate digest open metrics over the last N days (sent/opened
        totals, by digest_state, by send-time bucket). Reads digest_history
        + users only — email_events itself isn't queried here, but this is
        the natural analytics companion to record_email_event's opened_at
        denormalization, so it's translated in the same batch.

        CAST(SUBSTR(u.digest_time, 1, 2) AS INTEGER): digest_time is TEXT
        (§2.9 — substr() on an already-TEXT column needs no translation),
        and CAST(... AS INTEGER) is standard portable SQL in both engines."""
        out = {
            'total_sent': 0, 'total_opened': 0, 'open_rate_pct': 0.0,
            'by_state': [], 'by_time_bucket': [],
        }
        try:
            with self._connection() as conn:
                cur = self._dict_cursor(conn)
                cur.execute(
                    f"""SELECT COUNT(*) AS sent,
                              SUM(CASE WHEN opened_at IS NOT NULL THEN 1 ELSE 0 END) AS opened
                       FROM digest_history
                       WHERE sent_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days_back)} days'""",
                )
                row = cur.fetchone()
                if row:
                    out['total_sent'] = row['sent'] or 0
                    out['total_opened'] = row['opened'] or 0
                    if out['total_sent']:
                        out['open_rate_pct'] = round(100.0 * out['total_opened'] / out['total_sent'], 1)

                cur.execute(
                    f"""SELECT digest_state AS state,
                              COUNT(*) AS sent,
                              SUM(CASE WHEN opened_at IS NOT NULL THEN 1 ELSE 0 END) AS opened
                       FROM digest_history
                       WHERE sent_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days_back)} days'
                         AND digest_state IS NOT NULL
                       GROUP BY digest_state
                       ORDER BY sent DESC""",
                )
                for r in cur.fetchall():
                    s = r['sent'] or 0
                    o = r['opened'] or 0
                    out['by_state'].append({
                        'state': r['state'],
                        'sent': s, 'opened': o,
                        'open_rate_pct': round(100.0 * o / s, 1) if s else 0.0,
                    })

                cur.execute(
                    f"""SELECT
                          CASE
                            WHEN CAST(SUBSTR(u.digest_time, 1, 2) AS INTEGER) BETWEEN 5 AND 10 THEN 'morning'
                            WHEN CAST(SUBSTR(u.digest_time, 1, 2) AS INTEGER) BETWEEN 11 AND 14 THEN 'midday'
                            WHEN CAST(SUBSTR(u.digest_time, 1, 2) AS INTEGER) BETWEEN 15 AND 20 THEN 'evening'
                            ELSE 'night'
                          END AS bucket,
                          COUNT(*) AS sent,
                          SUM(CASE WHEN dh.opened_at IS NOT NULL THEN 1 ELSE 0 END) AS opened
                       FROM digest_history dh
                       LEFT JOIN users u ON u.id = dh.user_id
                       WHERE dh.sent_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days_back)} days'
                       GROUP BY bucket
                       ORDER BY bucket""",
                )
                for r in cur.fetchall():
                    s = r['sent'] or 0
                    o = r['opened'] or 0
                    out['by_time_bucket'].append({
                        'bucket': r['bucket'],
                        'sent': s, 'opened': o,
                        'open_rate_pct': round(100.0 * o / s, 1) if s else 0.0,
                    })
        except Exception as e:
            print(f"[open_rate] aggregate failed: {e}")
        return out


    # ============ CHILD_HISTORY (timeline) ============

    # Timeline hidden-twin suppression — copied verbatim from database.py.
    # Plain standard SQL (EXISTS subqueries only, no SQLite-specific
    # functions), so it's portable to Postgres unchanged.
    _HISTORY_HIDDEN_TWIN_FILTER = (
        " AND NOT ("
        " (EXISTS (SELECT 1 FROM pending_events ph WHERE ph.user_id = child_history.user_id"
        "   AND ph.title = child_history.title AND ph.hidden_at IS NOT NULL)"
        "  OR EXISTS (SELECT 1 FROM action_items ah WHERE ah.user_id = child_history.user_id"
        "   AND ah.task = child_history.title AND ah.hidden_at IS NOT NULL))"
        " AND NOT EXISTS (SELECT 1 FROM pending_events pv WHERE pv.user_id = child_history.user_id"
        "   AND pv.title = child_history.title AND pv.hidden_at IS NULL AND pv.dismissed_at IS NULL)"
        " AND NOT EXISTS (SELECT 1 FROM action_items av WHERE av.user_id = child_history.user_id"
        "   AND av.task = child_history.title AND av.hidden_at IS NULL AND av.dismissed_at IS NULL)"
        " )"
    )

    def save_history_items(self, user_id: str, parsed_data: dict):
        """Save parsed digest items to child_history for the timeline. See
        database.py's docstring for the full memory_type/dedup rationale —
        this is a straight translation, no new gotchas: every query here is
        a simple parametrized SELECT/INSERT, and all the branching (multi-
        kid comma fan-out, marketing-sender/far-future write-path guards) is
        pure Python over already-translated helpers."""
        items_to_insert = []

        def _canon(raw):
            return self._canonicalize_for_write(
                user_id, raw, log_prefix='save_history_items'
            )

        for event in parsed_data.get('events', []):
            mtype = (event.get('memory_type') or '').strip().lower()
            if mtype not in ('durable', 'milestone', 'transactional'):
                mtype = 'durable'
            items_to_insert.append({
                'child_name': _canon(event.get('child', 'Family')),
                'item_type': 'event',
                'title': event.get('title', event.get('event', '')),
                'detail': event.get('description', ''),
                'item_date': event.get('date', ''),
                'source_email_id': event.get('gmail_id', ''),
                'source_sender': event.get('source_sender', ''),
                'source_subject': (event.get('source_subject_full')
                                   or event.get('source_subject') or ''),
                'memory_type': mtype,
            })

        for item in parsed_data.get('action_items', []):
            items_to_insert.append({
                'child_name': _canon(item.get('child', 'Family')),
                'item_type': 'action',
                'title': item.get('task', ''),
                'detail': item.get('details', ''),
                'item_date': item.get('deadline', ''),
                'source_email_id': item.get('gmail_id', ''),
                'source_sender': item.get('source_sender', ''),
                'source_subject': (item.get('source_subject_full')
                                   or item.get('source_subject') or ''),
                'memory_type': 'transactional',
            })

        for change in parsed_data.get('schedule_changes', []):
            items_to_insert.append({
                'child_name': _canon(change.get('child', 'Family')),
                'item_type': 'change',
                'title': change.get('change', ''),
                'detail': f"New time: {change.get('new_time')}" if change.get('new_time') else '',
                'item_date': change.get('date', ''),
                'source_email_id': change.get('gmail_id', ''),
                'source_sender': change.get('source_sender', ''),
                'source_subject': (change.get('source_subject_full')
                                   or change.get('source_subject') or ''),
                'memory_type': 'durable',
            })

        for item in parsed_data.get('items_to_bring', []):
            items_to_insert.append({
                'child_name': _canon(item.get('child', 'Family')),
                'item_type': 'bring',
                'title': item.get('item', ''),
                'detail': '',
                'item_date': item.get('date_needed', ''),
                'source_email_id': item.get('gmail_id', ''),
                'source_sender': item.get('source_sender', ''),
                'source_subject': (item.get('source_subject_full')
                                   or item.get('source_subject') or ''),
                'memory_type': 'transactional',
            })

        _expanded = []
        for item in items_to_insert:
            _cn = str(item.get('child_name') or '')
            if ',' in _cn:
                _seen = set()
                for _part in _cn.split(','):
                    _toks = _part.strip().split()
                    if not _toks:
                        continue
                    _first = _toks[0]
                    if _first.lower() in _seen:
                        continue
                    _seen.add(_first.lower())
                    _clone = dict(item)
                    _clone['child_name'] = _first
                    _expanded.append(_clone)
            else:
                _expanded.append(item)
        items_to_insert = _expanded

        try:
            from attribution_rules import is_marketing_sender as _is_mkt
        except Exception:
            _is_mkt = None
        _kept = []
        for item in items_to_insert:
            sender = item.get('source_sender') or ''
            try:
                if _is_mkt is not None and sender and _is_mkt(sender):
                    print(f"[History] Skipped marketing-sender twin "
                          f"(user {user_id}, sender {sender!r}, "
                          f"title {(item.get('title') or '')[:60]!r})")
                    continue
            except Exception:
                pass
            try:
                if _history_action_too_far_future(item.get('item_type'),
                                                  item.get('item_date')):
                    print(f"[History] Skipped far-future action "
                          f"(user {user_id}, date {item.get('item_date')!r}, "
                          f"title {(item.get('title') or '')[:60]!r})")
                    continue
            except Exception:
                pass
            _kept.append(item)
        items_to_insert = _kept

        if not items_to_insert:
            return

        with self._connection() as conn:
            cursor = conn.cursor()
            inserted = 0
            for item in items_to_insert:
                if not item['title']:
                    continue
                src_id = item.get('source_email_id') or ''
                if src_id:
                    cursor.execute(
                        """SELECT 1 FROM child_history
                           WHERE user_id = %s AND source_email_id = %s
                             AND title = %s LIMIT 1""",
                        (user_id, src_id, item['title'])
                    )
                    if cursor.fetchone():
                        continue
                normalized_new = _normalize_event_title(item['title'])
                cursor.execute(
                    """SELECT title FROM child_history
                       WHERE user_id = %s AND child_name = %s AND item_date = %s""",
                    (user_id, item['child_name'], item['item_date'])
                )
                is_duplicate = False
                for row in cursor.fetchall():
                    existing_title = row[0] or ''
                    if _events_are_similar(
                        _normalize_event_title(existing_title), normalized_new,
                        raw_a=existing_title, raw_b=item['title'] or '',
                    ):
                        is_duplicate = True
                        break
                if is_duplicate:
                    continue
                cursor.execute(
                    """INSERT INTO child_history
                       (id, user_id, child_name, item_type, title, detail,
                        item_date, source_email_id, source_sender,
                        source_subject, memory_type)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        str(uuid.uuid4()),
                        user_id,
                        item['child_name'],
                        item['item_type'],
                        item['title'],
                        item['detail'],
                        item['item_date'],
                        item['source_email_id'],
                        item.get('source_sender') or '',
                        item.get('source_subject') or '',
                        item['memory_type'],
                    )
                )
                inserted += 1
            if inserted:
                print(f"[History] Saved {inserted} new items for user {user_id}")

    def dedupe_child_history(self, user_id: str = None,
                             execute: bool = False) -> Dict:
        """Retro cleanup of duplicate child_history rows. See database.py's
        docstring for the full grouping/tiebreak rationale.

        The chunked `IN (...)` delete with dynamic `?`-per-value placeholder
        strings (SQLite's workaround for its bound-variable limit) becomes a
        single `= ANY(%s)` query over the full id list — same simplification
        already applied to forget_processed_email_ids, no chunking needed
        for this driver."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            query = (
                "SELECT id, user_id, source_email_id, title, created_at "
                "FROM child_history "
                "WHERE source_email_id IS NOT NULL AND source_email_id != ''"
            )
            params = []
            if user_id:
                query += " AND user_id = %s"
                params.append(user_id)
            cursor.execute(query, params)
            rows = cursor.fetchall()

        groups = {}
        for r in rows:
            key = (r['user_id'], r['source_email_id'],
                   _normalize_event_title(r['title'] or ''))
            groups.setdefault(key, []).append(r)

        to_delete = []
        sample = []
        for key, members in groups.items():
            if len(members) < 2:
                continue
            ordered = sorted(
                members,
                key=lambda x: ((x['created_at'] or ''), (x['id'] or '')),
            )
            keep = ordered[0]
            for dup in ordered[1:]:
                to_delete.append(dup['id'])
                if len(sample) < 25:
                    sample.append({
                        'user_id': dup['user_id'],
                        'title': dup['title'],
                        'source_email_id': dup['source_email_id'],
                        'deleted_id': dup['id'],
                        'kept_id': keep['id'],
                    })

        deleted = 0
        if execute and to_delete:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM child_history WHERE id = ANY(%s)", (to_delete,)
                )
                deleted = cursor.rowcount

        return {
            'scope': user_id or 'ALL',
            'executed': bool(execute),
            'groups_scanned': len(groups),
            'duplicate_rows_found': len(to_delete),
            'rows_deleted': deleted,
            'sample': sample,
        }

    def hygiene_child_history(self, user_id: str = None,
                              execute: bool = False) -> Dict:
        """Retro hygiene sweep over child_history. See database.py's
        docstring for the five delete classes (cross_kid_family_twin,
        marketing_junk, far_future_action, catalog_explosion,
        catalog_ambiguous — kept, not deleted). Pure-Python grouping/
        classification, unchanged; only the SQL placeholder style and the
        final chunked delete (same `= ANY(%s)` simplification as
        dedupe_child_history above) differ from the SQLite version."""
        try:
            from attribution_rules import is_marketing_sender as _is_mkt
        except Exception:
            _is_mkt = None

        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            q = ("SELECT id, user_id, child_name, item_type, title, "
                 "item_date, source_email_id, source_sender "
                 "FROM child_history")
            params = []
            if user_id:
                q += " WHERE user_id = %s"
                params.append(user_id)
            cursor.execute(q, params)
            rows = [dict(r) for r in cursor.fetchall()]

            sender_cache = {}
            for r in rows:
                s = (r.get('source_sender') or '').strip()
                if s:
                    r['_resolved_sender'] = s
                    continue
                src_id = r.get('source_email_id') or ''
                if not src_id:
                    r['_resolved_sender'] = ''
                    continue
                key = (r['user_id'], src_id)
                if key not in sender_cache:
                    cursor.execute(
                        """SELECT source_sender FROM pending_events
                           WHERE user_id = %s AND source_email_id = %s
                             AND source_sender IS NOT NULL AND source_sender != ''
                           LIMIT 1""",
                        (r['user_id'], src_id),
                    )
                    got = cursor.fetchone()
                    sender_cache[key] = (got['source_sender'] if got else '') or ''
                r['_resolved_sender'] = sender_cache[key]

        def _sender_for(row):
            return row.get('_resolved_sender') or ''

        fam_groups = {}
        for r in rows:
            if not (r.get('source_email_id') or ''):
                continue
            key = (r['user_id'], r['source_email_id'],
                   _normalize_event_title(r.get('title') or ''),
                   (r.get('item_date') or ''))
            fam_groups.setdefault(key, []).append(r)

        cross_kid_ids = set()
        cross_kid_sample = []
        _GENERIC = {'family', 'both', 'unknown', ''}
        for key, members in fam_groups.items():
            fam = [m for m in members
                   if (m.get('child_name') or '').strip().lower() in _GENERIC]
            kid = [m for m in members
                   if (m.get('child_name') or '').strip().lower() not in _GENERIC]
            if fam and kid:
                for m in fam:
                    cross_kid_ids.add(m['id'])
                    if len(cross_kid_sample) < 25:
                        cross_kid_sample.append({
                            'title': m.get('title'),
                            'dropped_child': m.get('child_name'),
                            'kept_child': kid[0].get('child_name'),
                        })

        marketing_ids = set()
        junk_title_ids = set()
        marketing_sample = []
        junk_sample = []
        for r in rows:
            title = r.get('title') or ''
            if _title_is_raw_dump(title):
                junk_title_ids.add(r['id'])
                if len(junk_sample) < 25:
                    junk_sample.append({'title': title,
                                        'child': r.get('child_name')})
                continue
            if _is_mkt is not None:
                sender = _sender_for(r)
                try:
                    if sender and _is_mkt(sender):
                        marketing_ids.add(r['id'])
                        if len(marketing_sample) < 25:
                            marketing_sample.append({'title': title,
                                                     'sender': sender})
                except Exception:
                    pass

        far_future_ids = set()
        far_future_sample = []
        for r in rows:
            if _history_action_too_far_future(r.get('item_type'),
                                              r.get('item_date')):
                far_future_ids.add(r['id'])
                if len(far_future_sample) < 25:
                    far_future_sample.append({'title': r.get('title'),
                                              'item_date': r.get('item_date')})

        by_source = {}
        for r in rows:
            src = r.get('source_email_id') or ''
            if not src:
                continue
            by_source.setdefault(src, []).append(r)

        catalog_option_ids = set()
        catalog_option_sample = []
        catalog_ambiguous = []
        for src, members in by_source.items():
            if len(members) <= 15:
                continue
            for m in members:
                if _title_is_catalog_option(m.get('title')):
                    catalog_option_ids.add(m['id'])
                    if len(catalog_option_sample) < 25:
                        catalog_option_sample.append({
                            'title': m.get('title'),
                            'source_email_id': src,
                            'child': m.get('child_name'),
                        })
                else:
                    if len(catalog_ambiguous) < 100:
                        catalog_ambiguous.append({
                            'title': m.get('title'),
                            'source_email_id': src,
                            'child': m.get('child_name'),
                            'item_date': m.get('item_date'),
                        })

        all_ids = (cross_kid_ids | marketing_ids | junk_title_ids
                   | far_future_ids | catalog_option_ids)

        deleted = 0
        if execute and all_ids:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM child_history WHERE id = ANY(%s)",
                    (list(all_ids),),
                )
                deleted = cursor.rowcount

        return {
            'scope': user_id or 'ALL',
            'executed': bool(execute),
            'rows_scanned': len(rows),
            'cross_kid_family_twin': {
                'count': len(cross_kid_ids), 'sample': cross_kid_sample},
            'marketing_sender': {
                'count': len(marketing_ids), 'sample': marketing_sample},
            'raw_dump_title': {
                'count': len(junk_title_ids), 'sample': junk_sample},
            'far_future_action': {
                'count': len(far_future_ids), 'sample': far_future_sample},
            'catalog_explosion': {
                'count': len(catalog_option_ids),
                'sample': catalog_option_sample},
            'catalog_ambiguous': {
                'count': len(catalog_ambiguous),
                'rows': catalog_ambiguous},
            'total_to_delete': len(all_ids),
            'rows_deleted': deleted,
        }

    def get_child_history(self, user_id: str, child_name: str = None,
                          search: str = None, limit: int = 50, offset: int = 0,
                          exclude_undated_actions: bool = False,
                          timeline_order: bool = False) -> List[Dict]:
        """Return child history items, newest first. See database.py's
        docstring for exclude_undated_actions/timeline_order semantics.

        §2.4/§2.9 catalog: date(substr(item_date,1,10)) is unchanged (parses
        an ISO date substring into a real Postgres `date` value, same as the
        pending_events translation); date('now') -> (NOW() AT TIME ZONE
        'UTC')::date. Both sides end up genuinely `date`-typed here (unlike
        §2.17's start_time case), so this is a real date comparison in both
        engines, not a lexicographic string one — no extra ::text cast
        needed."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            query = ("SELECT * FROM child_history WHERE user_id = %s"
                     + self._HISTORY_HIDDEN_TWIN_FILTER)
            params = [user_id]

            if child_name:
                query += " AND child_name = %s"
                params.append(child_name)

            if exclude_undated_actions:
                query += " AND NOT (item_type = 'action' AND " \
                         "(item_date IS NULL OR item_date = ''))"

            if search:
                query += " AND (title LIKE %s OR detail LIKE %s)"
                like = f"%{search}%"
                params.extend([like, like])

            if timeline_order:
                is_future = ("(item_date IS NOT NULL AND item_date != '' AND "
                             "date(substr(item_date,1,10)) > (NOW() AT TIME ZONE 'UTC')::date)")
                query += (
                    f" ORDER BY {is_future} ASC,"
                    f" CASE WHEN {is_future} THEN COALESCE(item_date, created_at::text) END ASC,"
                    f" COALESCE(item_date, created_at::text) DESC"
                    f" LIMIT %s OFFSET %s"
                )
            else:
                query += " ORDER BY COALESCE(item_date, created_at::text) DESC LIMIT %s OFFSET %s"
            params.extend([limit, offset])

            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    def upsert_class_life_entry(self, user_id: str, child_name: str,
                                narrative: str, headline_phrase: str = None,
                                source_email_id: str = None,
                                source_subject: str = None) -> str:
        if not narrative or not narrative.strip():
            return ''
        kid = (child_name or '').strip()
        if not kid or kid.lower() in ('family', 'unknown', 'both'):
            return ''
        kid = self._canonicalize_for_write(
            user_id, kid, log_prefix='upsert_class_life_entry'
        )
        gid = (source_email_id or '').strip() or ''
        with self._connection() as conn:
            cursor = conn.cursor()
            if gid:
                cursor.execute(
                    """SELECT id FROM class_life_history
                       WHERE user_id = %s AND child_name = %s AND source_email_id = %s""",
                    (user_id, kid, gid),
                )
                existing = cursor.fetchone()
                if existing:
                    cursor.execute(
                        """UPDATE class_life_history
                           SET narrative = %s, headline_phrase = %s,
                               source_subject = COALESCE(%s, source_subject)
                           WHERE id = %s""",
                        (narrative.strip(), (headline_phrase or '').strip() or None,
                         source_subject, existing[0]),
                    )
                    return existing[0]
            new_id = str(uuid.uuid4())
            cursor.execute(
                """INSERT INTO class_life_history
                   (id, user_id, child_name, narrative, headline_phrase,
                    source_email_id, source_subject)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (new_id, user_id, kid, narrative.strip(),
                 (headline_phrase or '').strip() or None,
                 gid or None, source_subject),
            )
            return new_id

    def get_class_life_for_week(self, user_id: str, days: int = 7) -> List[Dict]:
        """§2.4 catalog: datetime('now', ?) with a parametrized signed-days
        string -> (NOW() AT TIME ZONE 'UTC') + %s::interval."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT * FROM class_life_history
                   WHERE user_id = %s
                     AND created_at >= (NOW() AT TIME ZONE 'UTC') + %s::interval
                   ORDER BY created_at DESC""",
                (user_id, f'-{days} days'),
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_history_stats(self, user_id: str) -> Dict:
        """Return counts per child and per item type for the history
        timeline. Reuses _HISTORY_HIDDEN_TWIN_FILTER so the counts stay in
        sync with what get_child_history actually renders."""
        undated_action = "NOT (item_type = 'action' AND (item_date IS NULL OR item_date = ''))"
        hidden_twin = self._HISTORY_HIDDEN_TWIN_FILTER
        with self._connection() as conn:
            cursor = conn.cursor()

            cursor.execute(
                f"SELECT child_name, COUNT(*) as cnt FROM child_history WHERE user_id = %s AND {undated_action}{hidden_twin} GROUP BY child_name ORDER BY cnt DESC",
                (user_id,)
            )
            by_child = {row[0]: row[1] for row in cursor.fetchall()}

            cursor.execute(
                f"SELECT item_type, COUNT(*) as cnt FROM child_history WHERE user_id = %s AND {undated_action}{hidden_twin} GROUP BY item_type ORDER BY cnt DESC",
                (user_id,)
            )
            by_type = {row[0]: row[1] for row in cursor.fetchall()}

            total = sum(by_child.values())

            return {'by_child': by_child, 'by_type': by_type, 'total': total}

    def cleanup_old_records(self, days: int = 30, user_id: str = None):
        """§2.4 catalog: datetime('now', ?) (parametrized interval) ->
        (NOW() AT TIME ZONE 'UTC') + %s::interval; date('now', '-N days')
        (inlined, whole-day integer offset per the get_week_ahead_events
        precedent — interval addition would promote date to timestamp) ->
        ((NOW() AT TIME ZONE 'UTC')::date - N)::text, cast to text since
        it's compared against substr(start_time, 1, 10) (a TEXT column).

        UNDATED_EVENT_PERSIST third leg — mirrors database.cleanup_old_records:
        a date_stripped row is TOMBSTONED into the recoverable Hidden footer
        before it is ever eligible for the dateless hard-delete, so the 21-day
        render window closing can't quietly destroy it. Not flag-gated (it must
        keep protecting rows the flag already created after a rollback).

        Also carries the UNREACHABLE-ROW DELETE GUARD
        (PRESERVE_UNREACHABLE_ACTIONS, default OFF) — the Postgres twin of the
        block in database.cleanup_old_records. See that docstring for why
        deleting an undated parent_actionable != 1 row is unrecoverable. The
        two backends must not drift on this: the SQLite side is what runs today
        and the Postgres side is what runs after the migration, and the failure
        mode is silent either way."""
        _tombstone_sql = (
            "UPDATE pending_events "
            "   SET hidden_at = (NOW() AT TIME ZONE 'UTC'), "
            "       hidden_reason = 'undated_unconfirmed' "
            " WHERE confirmed = 0 "
            "   AND (start_time IS NULL OR start_time = '') "
            "   AND COALESCE(date_stripped, 0) = 1 "
            "   AND hidden_at IS NULL "
            "   AND dismissed_at IS NULL "
            "   AND created_at < (NOW() AT TIME ZONE 'UTC') + %s::interval")
        _undated_delete_guard = (
            " AND (COALESCE(date_stripped, 0) = 0"
            "      OR (hidden_at IS NOT NULL"
            f"          AND hidden_at < (NOW() AT TIME ZONE 'UTC')"
            f"              + INTERVAL '-{int(days)} days'))")
        _preserve_unreachable = False
        try:
            from user_config import env_flag
            _preserve_unreachable = env_flag('PRESERVE_UNREACHABLE_ACTIONS',
                                             default_on=False)
        except Exception as _pe:              # noqa: BLE001
            print(f"[DB-PG] PRESERVE_UNREACHABLE_ACTIONS read failed "
                  f"(defaulting OFF): {_pe}")
        _undated_keep = (
            " AND (parent_actionable = 1"
            "      OR hidden_at IS NOT NULL"
            "      OR dismissed_at IS NOT NULL)"
        ) if _preserve_unreachable else ""

        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                if user_id:
                    cursor.execute(_tombstone_sql + " AND user_id = %s",
                                   (f'-{days} days', user_id))
                else:
                    cursor.execute(_tombstone_sql, (f'-{days} days',))
            except Exception as e:                    # noqa: BLE001 — fail-open
                print(f"[cleanup] undated tombstone skipped (non-fatal): {e}")
            if user_id:
                cursor.execute(
                    """DELETE FROM processed_emails
                       WHERE processed_at < (NOW() AT TIME ZONE 'UTC') + %s::interval AND user_id = %s""",
                    (f'-{days} days', user_id)
                )
                cursor.execute(
                    f"""DELETE FROM pending_events
                       WHERE confirmed = 0 AND user_id = %s
                         AND (
                           (start_time IS NOT NULL AND start_time != ''
                            AND substr(start_time, 1, 10) < ((NOW() AT TIME ZONE 'UTC')::date - 3)::text)
                           OR
                           ((start_time IS NULL OR start_time = '')
                            AND created_at < (NOW() AT TIME ZONE 'UTC') + %s::interval
                            {_undated_delete_guard})
                         )""",
                    (user_id, f'-{days} days')
                )
                cursor.execute(
                    """DELETE FROM digest_history
                       WHERE sent_at < (NOW() AT TIME ZONE 'UTC') + %s::interval AND user_id = %s""",
                    (f'-{days} days', user_id)
                )
                cursor.execute(
                    """DELETE FROM digest_jobs
                       WHERE created_at < (NOW() AT TIME ZONE 'UTC') + %s::interval AND user_id = %s""",
                    (f'-{days} days', user_id)
                )
                cursor.execute(
                    f"""DELETE FROM action_items
                        WHERE user_id = %s
                          AND (
                            (done = 1 AND (done_at IS NULL OR done_at < (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days)} days'))
                            OR (deadline IS NOT NULL AND deadline != ''
                                AND substr(deadline, 1, 10) < ((NOW() AT TIME ZONE 'UTC')::date - {int(days)})::text)
                            OR ((deadline IS NULL OR deadline = '')
                                AND done = 0
                                AND created_at < (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days)} days'
                                {_undated_keep})
                          )""",
                    (user_id,)
                )
            else:
                cursor.execute(
                    """DELETE FROM processed_emails
                       WHERE processed_at < (NOW() AT TIME ZONE 'UTC') + %s::interval""",
                    (f'-{days} days',)
                )
                cursor.execute(
                    f"""DELETE FROM pending_events
                       WHERE confirmed = 0
                         AND (
                           (start_time IS NOT NULL AND start_time != ''
                            AND substr(start_time, 1, 10) < ((NOW() AT TIME ZONE 'UTC')::date - 3)::text)
                           OR
                           ((start_time IS NULL OR start_time = '')
                            AND created_at < (NOW() AT TIME ZONE 'UTC') + %s::interval
                            {_undated_delete_guard})
                         )""",
                    (f'-{days} days',)
                )
                cursor.execute(
                    """DELETE FROM digest_history
                       WHERE sent_at < (NOW() AT TIME ZONE 'UTC') + %s::interval""",
                    (f'-{days} days',)
                )
                cursor.execute(
                    """DELETE FROM digest_jobs
                       WHERE created_at < (NOW() AT TIME ZONE 'UTC') + %s::interval""",
                    (f'-{days} days',)
                )
                cursor.execute(
                    f"""DELETE FROM action_items
                        WHERE
                          (done = 1 AND (done_at IS NULL OR done_at < (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days)} days'))
                          OR (deadline IS NOT NULL AND deadline != ''
                              AND substr(deadline, 1, 10) < ((NOW() AT TIME ZONE 'UTC')::date - {int(days)})::text)
                          OR ((deadline IS NULL OR deadline = '')
                              AND done = 0
                              AND created_at < (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days)} days'
                              {_undated_keep})""",
                )


    # ============ HELD_DIGESTS (pre-send digest safety gate) ============
    # Backing store for digest_safety_gate.py. 'held' rows carry the exact
    # HTML snapshot for one-click release; 'alerted'/'pause_alert'/
    # 'contract_alert'/'contract_alert_suppressed' rows are lightweight
    # throttle markers (no html).
    #
    # held_digests.id is BIGINT GENERATED ALWAYS AS IDENTITY (§2.11) —
    # SQLite's `cur.lastrowid` becomes `INSERT ... RETURNING id` +
    # `cursor.fetchone()[0]`, exactly as §2.11 anticipated before any of
    # these 10 lastrowid call sites had actually been translated yet.

    def create_held_digest(self, user_id: str, user_email: str, reasons: str,
                           html: str, subject: str = None,
                           text_body: str = None, recipients: str = None,
                           status: str = 'held') -> int:
        """Persist a held digest (or an 'alerted' throttle marker). Returns
        the new row id."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO held_digests
                       (user_id, user_email, reasons, html, subject,
                        text_body, recipients, status)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                   RETURNING id""",
                (user_id, (user_email or '').lower().strip(), reasons, html,
                 subject, text_body, recipients, status))
            return cursor.fetchone()[0]

    def replace_held_digest(self, user_id: str, user_email: str, reasons: str,
                            html: str, subject: str = None,
                            text_body: str = None, recipients: str = None,
                            replace_reason_prefixes=()) -> int:
        """Atomically replace matching held snapshots for one family.

        A transaction-scoped advisory lock serializes concurrent builders for
        the same user. A failed insert rolls back the supersede, preserving the
        last sendable snapshot. Unrelated safety holds are outside the named
        prefix set and remain untouched.
        """
        prefixes = tuple(str(value or '') for value in
                         replace_reason_prefixes if str(value or ''))
        if not prefixes:
            raise ValueError('replace_reason_prefixes is required')
        clauses = []
        params = [user_id]
        for prefix in prefixes:
            clauses.append(
                "LEFT(COALESCE(reasons, ''), char_length(%s)) = %s")
            params.extend((prefix, prefix))
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT pg_advisory_xact_lock(hashtext(%s))',
                (str(user_id),))
            cursor.execute(
                "UPDATE held_digests SET status = 'superseded' "
                "WHERE user_id = %s AND status = 'held' AND ("
                + ' OR '.join(clauses) + ')', params)
            cursor.execute(
                """INSERT INTO held_digests
                       (user_id, user_email, reasons, html, subject,
                        text_body, recipients, status)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, 'held')
                   RETURNING id""",
                (user_id, (user_email or '').lower().strip(), reasons, html,
                 subject, text_body, recipients))
            return cursor.fetchone()[0]

    def get_held_digest(self, hold_id) -> Optional[Dict]:
        """Full row (including the html snapshot) for the release endpoint."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM held_digests WHERE id = %s", (hold_id,)
            )
            row = cursor.fetchone()
        return dict(row) if row else None

    def get_open_hold_for_user(self, user_id: str) -> Optional[Dict]:
        """Newest still-held row for legacy hold callers."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT id, user_id, user_email, created_at, reasons, status, "
                "       rerun_attempted_at, reminder_sent_at "
                "FROM held_digests WHERE user_id = %s "
                "AND status = 'held' "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (user_id,)
            )
            row = cursor.fetchone()
        return dict(row) if row else None

    def get_active_hold_for_user(self, user_id: str) -> Optional[Dict]:
        """Newest transport row that is parked or actively releasing."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT id, user_id, user_email, created_at, reasons, status, "
                "       rerun_attempted_at, reminder_sent_at "
                "FROM held_digests WHERE user_id = %s "
                "AND status IN ('held', 'releasing', "
                "               'released_partial', 'releasing_partial') "
                "AND (COALESCE(reasons, '') LIKE 'first_letter_freeze%%' "
                "     OR COALESCE(reasons, '') LIKE 'advance_snapshot%%') "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (user_id,)
            )
            row = cursor.fetchone()
        return dict(row) if row else None

    def get_open_safety_hold_for_user(self, user_id: str) -> Optional[Dict]:
        """Held safety-gate row, excluding timed transport snapshots."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT id, user_id, user_email, created_at, reasons, status, "
                "       rerun_attempted_at, reminder_sent_at "
                "FROM held_digests WHERE user_id = %s AND status = 'held' "
                "AND COALESCE(reasons, '') NOT LIKE 'first_letter_freeze%%' "
                "AND COALESCE(reasons, '') NOT LIKE 'advance_snapshot%%' "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (user_id,)
            )
            row = cursor.fetchone()
        return dict(row) if row else None

    def list_held_digests(self, status: str = None, limit: int = 50) -> List[Dict]:
        """Light listing for /admin/digest-gate/held — no html snapshot.
        status=None lists hold-lifecycle rows (everything except the
        'alerted'/'pause_alert' throttle markers)."""
        q = ("SELECT id, user_id, user_email, created_at, reasons, status, "
             "       subject, rerun_attempted_at, reminder_sent_at, "
             "       released_at, release_claimed_at "
             "FROM held_digests ")
        params = []
        if status:
            q += "WHERE status = %s "
            params.append(status)
        else:
            q += "WHERE status NOT IN ('alerted', 'pause_alert') "
        q += "ORDER BY created_at DESC, id DESC LIMIT %s"
        params.append(int(limit))
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(q, params)
            rows = cursor.fetchall()
        return [dict(r) for r in rows]

    def update_held_digest_status(self, hold_id, status: str) -> bool:
        """Flip a hold's status; release-style statuses also stamp
        released_at."""
        with self._connection() as conn:
            cursor = conn.cursor()
            if status in ('released', 'released_auto', 'released_partial',
                          'released_with_failures', 'expired'):
                cursor.execute(
                    "UPDATE held_digests SET status = %s, "
                    "released_at = CURRENT_TIMESTAMP WHERE id = %s",
                    (status, hold_id))
            else:
                cursor.execute(
                    "UPDATE held_digests SET status = %s WHERE id = %s",
                    (status, hold_id))
            return cursor.rowcount > 0

    def transition_held_digest_status(self, hold_id, expected_status: str,
                                      new_status: str) -> bool:
        """Compare-and-swap one hold lifecycle transition."""
        with self._connection() as conn:
            cursor = conn.cursor()
            if new_status in ('releasing', 'releasing_partial'):
                cursor.execute(
                    "UPDATE held_digests SET status = %s, "
                    "release_claimed_at = CURRENT_TIMESTAMP "
                    "WHERE id = %s AND status = %s",
                    (new_status, hold_id, expected_status))
            elif new_status in ('released', 'released_auto',
                                'released_partial',
                                'released_with_failures', 'expired'):
                cursor.execute(
                    "UPDATE held_digests SET status = %s, "
                    "released_at = CURRENT_TIMESTAMP, "
                    "release_claimed_at = NULL "
                    "WHERE id = %s AND status = %s",
                    (new_status, hold_id, expected_status))
            elif new_status == 'held':
                cursor.execute(
                    "UPDATE held_digests SET status = %s, "
                    "release_claimed_at = NULL "
                    "WHERE id = %s AND status = %s",
                    (new_status, hold_id, expected_status))
            else:
                cursor.execute(
                    "UPDATE held_digests SET status = %s "
                    "WHERE id = %s AND status = %s",
                    (new_status, hold_id, expected_status))
            return cursor.rowcount > 0

    def update_held_digest_delivery_state(self, hold_id, state,
                                          expected_status: str = None) -> bool:
        """Persist per-recipient progress while one release owner holds CAS."""
        payload = json.dumps(state or {}, sort_keys=True, separators=(',', ':'))
        with self._connection() as conn:
            cursor = conn.cursor()
            if expected_status:
                cursor.execute(
                    "UPDATE held_digests SET delivery_state = %s "
                    "WHERE id = %s AND status = %s",
                    (payload, hold_id, expected_status))
            else:
                cursor.execute(
                    "UPDATE held_digests SET delivery_state = %s WHERE id = %s",
                    (payload, hold_id))
            return cursor.rowcount > 0

    def freeze_held_digest_change_notices(self, hold_id, html, text_body,
                                          state, expected_status) -> bool:
        """Mirror of database.py's freeze_held_digest_change_notices --
        atomically freeze reserved notice bytes before a provider attempt.
        Built 2026-09-11; previously an inline UPDATE against a raw SQLite
        handle in `web_server.py`."""
        payload = json.dumps(state or {}, sort_keys=True, separators=(',', ':'))
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE held_digests SET html=%s,text_body=%s,delivery_state=%s "
                "WHERE id=%s AND status=%s",
                (html, text_body, payload, hold_id, expected_status))
            return cursor.rowcount > 0

    def log_held_digest_once(self, hold_id, user_id: str,
                             email_count: int, items_extracted: int,
                             content: str, digest_state: str = None,
                             subject: str = None,
                             resend_message_id: str = None,
                             sent_at: str = None):
        """Atomically attach exactly one digest_history row to a hold."""
        sent_at = _normalize_digest_history_sent_at(sent_at)
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT digest_history_id FROM held_digests "
                "WHERE id = %s FOR UPDATE", (hold_id,))
            row = cursor.fetchone()
            if not row:
                raise RuntimeError('held digest does not exist')
            if row[0] is not None:
                return row[0]
            cursor.execute(
                """INSERT INTO digest_history
                   (user_id, email_count, items_extracted, digest_content,
                    digest_state, resend_message_id, subject, sent_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s,
                           COALESCE(%s, CURRENT_TIMESTAMP))
                   RETURNING id""",
                (user_id, email_count, items_extracted, content,
                 digest_state, resend_message_id, subject, sent_at))
            history_id = cursor.fetchone()[0]
            cursor.execute(
                "UPDATE held_digests SET digest_history_id = %s "
                "WHERE id = %s", (history_id, hold_id))
            if user_id:
                # A parked letter carries the same classroom markers as a
                # live send; without this the paragraph replayed next day.
                from classroom_opening import receipt_keys
                cursor.executemany(
                    """INSERT INTO classroom_opening_receipts
                       (user_id, source_key) VALUES (%s, %s)
                       ON CONFLICT (user_id, source_key) DO NOTHING""",
                    [(user_id, key) for key in receipt_keys(content)],
                )
            return history_id

    def requeue_stale_held_digest_releases(self, minutes: int = 40) -> int:
        """Recover a worker crash after claim, before lifecycle completion."""
        minutes = max(1, min(int(minutes or 40), 120))
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id, status, delivery_state FROM held_digests "
                "WHERE status IN ('releasing', 'releasing_partial') "
                "AND release_claimed_at IS NOT NULL "
                "AND release_claimed_at < CURRENT_TIMESTAMP "
                "- (%s * INTERVAL '1 minute')",
                (minutes,))
            rows = cursor.fetchall()
            recovered = 0
            for hold_id, source_status, delivery_state in rows:
                target = _held_release_requeue_status(
                    delivery_state, source_status)
                cursor.execute(
                    "UPDATE held_digests SET status = %s, "
                    "release_claimed_at = NULL "
                    "WHERE id = %s AND status = %s",
                    (target, hold_id, source_status))
                recovered += int(cursor.rowcount or 0)
            return recovered

    def mark_hold_rerun_attempted(self, hold_id, commit: str = None) -> bool:
        """Stamp BEFORE attempting the fresh re-render; also records the
        running build's commit for the per-commit re-arm."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE held_digests SET rerun_attempted_at = CURRENT_TIMESTAMP, "
                "rerun_attempted_commit = %s WHERE id = %s", (commit, hold_id))
            return cursor.rowcount > 0

    def mark_hold_reminder_sent(self, hold_id) -> bool:
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE held_digests SET reminder_sent_at = CURRENT_TIMESTAMP "
                "WHERE id = %s AND reminder_sent_at IS NULL", (hold_id,))
            return cursor.rowcount > 0

    def get_holds_needing_resolved_followup(self,
                                            within_minutes: float = 30) -> List[Dict]:
        """Holds that RELEASED within `within_minutes` AFTER a STILL-HELD
        reminder was sent, with no resolved-followup sent yet. Fail-safe
        -> [].

        §2.4 catalog: julianday(a) - julianday(b) (two stored-column
        day-diff, both real TIMESTAMP columns here, no UTC-anchoring
        needed) -> EXTRACT(EPOCH FROM (a - b)), scaled to minutes (/60
        instead of the day-diff's /86400). datetime('now', '-1 day')
        (inlined interval) -> (NOW() AT TIME ZONE 'UTC') + INTERVAL
        '-1 day'."""
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT id, user_id, user_email, reminder_sent_at, released_at "
                    "FROM held_digests "
                    "WHERE status IN ('released', 'released_auto') "
                    "  AND reminder_sent_at IS NOT NULL "
                    "  AND released_at IS NOT NULL "
                    "  AND resolved_followup_sent_at IS NULL "
                    "  AND EXTRACT(EPOCH FROM (released_at - reminder_sent_at)) / 60.0 "
                    "      BETWEEN 0 AND %s "
                    "  AND released_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-1 day'",
                    (float(within_minutes),)
                )
                rows = cursor.fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            print(f"[DB] get_holds_needing_resolved_followup failed: {e}")
            return []

    def mark_hold_resolved_followup_sent(self, hold_id) -> bool:
        """Stamp the follow-up ONCE (WHERE it IS NULL) so concurrent sweeps
        can't double-send."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE held_digests SET resolved_followup_sent_at = "
                    "CURRENT_TIMESTAMP WHERE id = %s AND "
                    "resolved_followup_sent_at IS NULL", (hold_id,))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] mark_hold_resolved_followup_sent failed: {e}")
            return False

    def get_stale_holds(self, min_age_hours: float = 2) -> List[Dict]:
        """Still-held rows at least min_age_hours old, with computed
        age_hours, for the auto-expiry sweep.

        §2.4 catalog: julianday('now') - julianday(created_at) (hours-
        elapsed from now) -> EXTRACT(EPOCH FROM ((NOW() AT TIME ZONE 'UTC')
        - created_at)) / 3600.

        length(CAST(html AS BLOB)) (SQLite byte-length of a TEXT column,
        not character length) -> octet_length(html) — Postgres's direct
        byte-length function for a text column; `length(html)` would count
        characters, not bytes, and diverge on any multi-byte UTF-8 content."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT id, user_id, user_email, created_at, status, reasons, "
                "       rerun_attempted_at, rerun_attempted_commit, "
                "       reminder_sent_at, "
                "       octet_length(html) AS html_bytes, "
                "       EXTRACT(EPOCH FROM ((NOW() AT TIME ZONE 'UTC') - created_at)) / 3600.0 "
                "           AS age_hours "
                "FROM held_digests WHERE status = 'held' "
                "  AND EXTRACT(EPOCH FROM ((NOW() AT TIME ZONE 'UTC') - created_at)) / 3600.0 >= %s "
                "ORDER BY created_at ASC",
                (float(min_age_hours),)
            )
            rows = cursor.fetchall()
        return [dict(r) for r in rows]

    def update_held_digest_reasons(self, hold_id, reasons: str) -> bool:
        """Refresh a hold's reasons with the LATEST failed attempt's
        findings."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE held_digests SET reasons = %s WHERE id = %s",
                (reasons, hold_id))
            return cursor.rowcount > 0

    def record_gate_alert(self, user_id: str, user_email: str,
                          reasons: str) -> int:
        """Throttle marker for the send+alert path (status='alerted', no
        html snapshot)."""
        return self.create_held_digest(
            user_id=user_id, user_email=user_email, reasons=reasons,
            html=None, status='alerted')

    def gate_alert_sent_today(self, user_id: str) -> bool:
        """True when a send+alert email already went out for this user
        today (UTC day) — the <=1 alert per user per day throttle.

        §2.4 catalog: date(created_at) = date('now') (is-today check) ->
        created_at::date = (NOW() AT TIME ZONE 'UTC')::date."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM held_digests WHERE user_id = %s "
                "  AND status = 'alerted' "
                "  AND created_at::date = (NOW() AT TIME ZONE 'UTC')::date LIMIT 1",
                (user_id,)
            )
            row = cursor.fetchone()
        return row is not None

    # -------- DIGESTS_PAUSED full-pause switch

    def pause_alert_sent_today(self) -> bool:
        """True when the once-a-day 'digests are PAUSED' founder alert
        already went out today (UTC day)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM held_digests WHERE status = 'pause_alert' "
                "  AND created_at::date = (NOW() AT TIME ZONE 'UTC')::date LIMIT 1"
            )
            row = cursor.fetchone()
        return row is not None

    def record_pause_alert(self) -> int:
        """Daily marker row for the pause alert (status='pause_alert', no
        html — a throttle marker like 'alerted', never a hold)."""
        return self.create_held_digest(
            user_id='system', user_email='digests-paused',
            reasons='DIGESTS_PAUSED daily founder alert marker',
            html=None, status='pause_alert')

    # ---------- ASSEMBLY_CONTRACT fleet-wide daily alert throttle

    def contract_alert_sent_today(self) -> bool:
        """True when today's fleet-wide contract-violation alert email
        already went out (UTC day) — the <=1 alert per calendar day
        throttle."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM held_digests WHERE status = 'contract_alert' "
                "  AND created_at::date = (NOW() AT TIME ZONE 'UTC')::date LIMIT 1"
            )
            row = cursor.fetchone()
        return row is not None

    def record_contract_alert(self, reasons: str = None) -> int:
        """Daily marker for a SENT contract-violation alert (throttle
        marker, no html — never a hold). One per calendar day fleet-wide."""
        return self.create_held_digest(
            user_id='system', user_email='assembly-contract',
            reasons=(reasons or 'ASSEMBLY_CONTRACT daily alert marker'),
            html=None, status='contract_alert')

    def record_contract_alert_suppressed(self, reasons: str = None) -> int:
        """Marker for a contract violation whose alert email was
        THROTTLED (a later occurrence the same calendar day)."""
        return self.create_held_digest(
            user_id='system', user_email='assembly-contract',
            reasons=(reasons or 'ASSEMBLY_CONTRACT suppressed occurrence'),
            html=None, status='contract_alert_suppressed')

    def count_contract_alerts_suppressed_since_last(self) -> int:
        """How many contract violations had their alert email throttled
        since the last SENT alert — the batch count the next alert reports
        so no occurrence is silently dropped."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT MAX(created_at) FROM held_digests "
                "WHERE status = 'contract_alert'"
            )
            last = cursor.fetchone()
            last_at = last[0] if last else None
            if last_at:
                cursor.execute(
                    "SELECT COUNT(*) FROM held_digests "
                    "WHERE status = 'contract_alert_suppressed' "
                    "  AND created_at >= %s", (last_at,)
                )
            else:
                cursor.execute(
                    "SELECT COUNT(*) FROM held_digests "
                    "WHERE status = 'contract_alert_suppressed'"
                )
            row = cursor.fetchone()
        return int(row[0] if row else 0)


    # ============ AFFORDANCE_CLICKS ============

    def record_affordance_click(self, user_id: str, item_kind: str,
                                  item_id: str, affordance: str,
                                  source: str = 'digest',
                                  user_agent: str = None) -> None:
        """Log a single Dismiss / Edit / Who's got it? / See email /
        Mark done click. Idempotency-free by design — every click is its
        own row."""
        if not user_id or not affordance:
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO affordance_clicks
                       (user_id, item_kind, item_id, affordance, source, user_agent)
                       VALUES (%s, %s, %s, %s, %s, %s)""",
                    (user_id, item_kind or '', item_id or '',
                     affordance, source or 'digest', user_agent or '')
                )
        except Exception as e:
            print(f"[affordance_click] insert failed: {e}")

    def get_affordance_click_counts(self, user_id: str) -> dict:
        """Return total Edit and Dismiss clicks for a user across all
        sources. Fail-soft: returns zeros on any read error."""
        counts = {'edit': 0, 'dismiss': 0}
        if not user_id:
            return counts
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT affordance, COUNT(*) FROM affordance_clicks
                       WHERE user_id = %s AND affordance IN ('edit','dismiss')
                       GROUP BY affordance""",
                    (user_id,)
                )
                for aff, n in cursor.fetchall():
                    if aff in counts:
                        counts[aff] = n
        except Exception as e:
            print(f"[affordance_click counts] read failed: {e}")
        return counts

    def get_affordance_click_rates(self, days_back: int = 7) -> Dict:
        """Aggregate per-button click usage over the last N days.

        §2.4 catalog: datetime('now', '-N days') (inlined interval) ->
        (NOW() AT TIME ZONE 'UTC') + INTERVAL '-N days'. days_back is a
        trusted int (whitelisted by the caller per the SQLite docstring),
        embedded directly in the SQL text same as the original — not a
        bound parameter, so no placeholder-style change needed there."""
        out = {
            'total_sent': 0, 'total_clicks': 0, 'unique_clickers': 0,
            'by_affordance': [],
        }
        AFFORDANCE_LABELS = [
            ('add_to_calendar', '+ Calendar'),
            ('edit',            'Edit'),
            ('dismiss',         'Dismiss'),
            ('whos_got_it',     "Who's got it?"),
            ('see_email',       'See email'),
        ]
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    f"""SELECT COUNT(*) AS sent
                       FROM digest_history
                       WHERE sent_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days_back)} days'""",
                )
                row = cursor.fetchone()
                if row:
                    out['total_sent'] = row['sent'] or 0

                cursor.execute(
                    f"""SELECT affordance,
                              COUNT(*) AS clicks,
                              COUNT(DISTINCT user_id) AS unique_users
                       FROM affordance_clicks
                       WHERE clicked_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days_back)} days'
                         AND source = 'digest'
                       GROUP BY affordance""",
                )
                by_aff = {r['affordance']: (r['clicks'] or 0, r['unique_users'] or 0)
                          for r in cursor.fetchall()}

                cursor.execute(
                    f"""SELECT COUNT(*) AS clicks,
                              COUNT(DISTINCT user_id) AS unique_users
                       FROM affordance_clicks
                       WHERE clicked_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days_back)} days'
                         AND source = 'digest'""",
                )
                row = cursor.fetchone()
                if row:
                    out['total_clicks'] = row['clicks'] or 0
                    out['unique_clickers'] = row['unique_users'] or 0

                sent = out['total_sent']
                clickers = out['unique_clickers']
                for key, label in AFFORDANCE_LABELS:
                    clicks, unique_users = by_aff.get(key, (0, 0))
                    out['by_affordance'].append({
                        'affordance': key,
                        'label': label,
                        'clicks': clicks,
                        'unique_users': unique_users,
                        'per_send_pct': round(100.0 * clicks / sent, 1) if sent else 0.0,
                        'pct_of_clickers': round(100.0 * unique_users / clickers, 1) if clickers else 0.0,
                    })
        except Exception as e:
            print(f"[click_rate] aggregate failed: {e}")
        return out

    def get_per_user_engagement(self, days_back: int = 7,
                                  limit: int = 200) -> List[Dict]:
        """Per-user open + per-button click rollup over the last N days,
        for the /admin customer list. Same datetime('now', '-N days')
        translation as get_affordance_click_rates above; days_back/limit
        are both trusted ints embedded directly, matching the SQLite
        original's own f-string convention."""
        rows = []
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    f"""SELECT u.id AS user_id, u.email AS email,
                              COALESCE(d.sent, 0)            AS sent,
                              COALESCE(d.opened, 0)          AS opened,
                              COALESCE(a.edit_clicks, 0)     AS edit_clicks,
                              COALESCE(a.dismiss_clicks, 0)  AS dismiss_clicks,
                              COALESCE(a.whos_clicks, 0)     AS whos_clicks,
                              COALESCE(a.see_email_clicks, 0) AS see_email_clicks,
                              COALESCE(a.calendar_clicks, 0) AS calendar_clicks
                       FROM users u
                       LEFT JOIN (
                         SELECT user_id,
                                COUNT(*) AS sent,
                                SUM(CASE WHEN opened_at IS NOT NULL THEN 1 ELSE 0 END) AS opened
                         FROM digest_history
                         WHERE sent_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days_back)} days'
                         GROUP BY user_id
                       ) d ON d.user_id = u.id
                       LEFT JOIN (
                         SELECT user_id,
                                SUM(CASE WHEN affordance='edit'            THEN 1 ELSE 0 END) AS edit_clicks,
                                SUM(CASE WHEN affordance='dismiss'         THEN 1 ELSE 0 END) AS dismiss_clicks,
                                SUM(CASE WHEN affordance='whos_got_it'     THEN 1 ELSE 0 END) AS whos_clicks,
                                SUM(CASE WHEN affordance='see_email'       THEN 1 ELSE 0 END) AS see_email_clicks,
                                SUM(CASE WHEN affordance='add_to_calendar' THEN 1 ELSE 0 END) AS calendar_clicks
                         FROM affordance_clicks
                         WHERE clicked_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days_back)} days'
                           AND source = 'digest'
                         GROUP BY user_id
                       ) a ON a.user_id = u.id
                       WHERE u.is_active = 1
                       ORDER BY sent DESC
                       LIMIT {int(limit)}""",
                )
                for r in cursor.fetchall():
                    sent = r['sent'] or 0
                    opened = r['opened'] or 0
                    rows.append({
                        'user_id':          r['user_id'],
                        'email':            r['email'],
                        'sent':             sent,
                        'opened':           opened,
                        'open_rate_pct':    round(100.0 * opened / sent, 1) if sent else 0.0,
                        'edit_clicks':      r['edit_clicks'] or 0,
                        'dismiss_clicks':   r['dismiss_clicks'] or 0,
                        'whos_clicks':      r['whos_clicks'] or 0,
                        'see_email_clicks': r['see_email_clicks'] or 0,
                        'calendar_clicks':  r['calendar_clicks'] or 0,
                        'total_clicks': (
                            (r['edit_clicks'] or 0)
                            + (r['dismiss_clicks'] or 0)
                            + (r['whos_clicks'] or 0)
                            + (r['see_email_clicks'] or 0)
                            + (r['calendar_clicks'] or 0)
                        ),
                    })
        except Exception as e:
            print(f"[per_user_engagement] aggregate failed: {e}")
        return rows

    # ============ ITEM_ASSIGNMENTS ============

    def set_item_assignment(self, user_id: str, item_kind: str, item_id: str,
                             parent_id, assigned_by: str = None) -> bool:
        """Assign (or unassign — pass parent_id=None) an item to a parent.

        §2.3 catalog: INSERT OR REPLACE -> ON CONFLICT (item_id, item_kind)
        DO UPDATE. item_assignments' PK (item_id, item_kind) has no
        nullable component (§2.16 doesn't apply — both columns are
        NOT NULL), so this is a straight upsert, no UNIQUE-constraint
        workaround needed."""
        if item_kind not in ('action', 'event'):
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            if parent_id is None:
                cursor.execute(
                    "DELETE FROM item_assignments WHERE item_id = %s AND item_kind = %s AND user_id = %s",
                    (item_id, item_kind, user_id)
                )
            else:
                cursor.execute(
                    """INSERT INTO item_assignments
                       (item_id, item_kind, user_id, parent_id, assigned_by, assigned_at)
                       VALUES (%s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
                       ON CONFLICT (item_id, item_kind) DO UPDATE SET
                       user_id = EXCLUDED.user_id,
                       parent_id = EXCLUDED.parent_id,
                       assigned_by = EXCLUDED.assigned_by,
                       assigned_at = EXCLUDED.assigned_at""",
                    (item_id, item_kind, user_id, parent_id, assigned_by)
                )
            return True

    def get_item_assignment(self, user_id: str, item_kind: str, item_id: str) -> Optional[Dict]:
        """Get the current assignment for an item (or None if unassigned),
        joined with digest_parents for display_name etc."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT a.parent_id, a.assigned_at, a.assigned_by,
                          p.display_name, p.email, p.kind
                   FROM item_assignments a
                   JOIN digest_parents p ON a.parent_id = p.parent_id
                   WHERE a.item_id = %s AND a.item_kind = %s AND a.user_id = %s""",
                (item_id, item_kind, user_id)
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_assignments_for_items(self, user_id: str, item_specs: List[tuple]) -> Dict[tuple, Dict]:
        """Batch fetch assignments for many items at once (for digest
        render). item_specs is a list of (item_id, item_kind) tuples."""
        if not item_specs:
            return {}
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            placeholders = ' OR '.join(['(a.item_id = %s AND a.item_kind = %s)'] * len(item_specs))
            params = [user_id]
            for iid, ikind in item_specs:
                params.extend([iid, ikind])
            cursor.execute(
                f"""SELECT a.item_id, a.item_kind, a.parent_id, a.assigned_at,
                           p.display_name, p.email, p.kind
                    FROM item_assignments a
                    JOIN digest_parents p ON a.parent_id = p.parent_id
                    WHERE a.user_id = %s AND ({placeholders})""",
                params
            )
            out = {}
            for row in cursor.fetchall():
                d = dict(row)
                out[(d['item_id'], d['item_kind'])] = d
            return out

    # ============ DISMISS_SIGNALS ============

    def log_dismiss_signal(self, user_id: str, item_kind: str, item_id: str,
                            sender_domain: str = '', sender_normalized: str = '',
                            title_hash: str = '', source: str = 'row') -> None:
        """Append a row to dismiss_signals for the learning loop. Failure
        is non-fatal."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO dismiss_signals
                       (user_id, item_kind, item_id, sender_domain,
                        sender_normalized, title_hash, source)
                       VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                    (user_id, item_kind, item_id, sender_domain,
                     sender_normalized, title_hash, source or 'row'),
                )
        except Exception as e:
            print(f"[DB] log_dismiss_signal failed: {e}")

    def count_recent_dismisses_for_sender_domain(
        self, user_id: str, sender_domain: str, days: int = 30
    ) -> int:
        """A1 dismiss-rule lookup. Counts DISTINCT items dismissed by this
        user from this sender_domain in the last `days` days. Fail-soft
        to 0.

        §2.4 catalog: datetime('now', ?) (parametrized interval) ->
        (NOW() AT TIME ZONE 'UTC') + %s::interval, bound parameter string
        reused verbatim."""
        if not user_id or not sender_domain:
            return 0
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT COUNT(DISTINCT item_id)
                       FROM dismiss_signals
                       WHERE user_id = %s
                         AND LOWER(sender_domain) = LOWER(%s)
                         AND dismissed_at > (NOW() AT TIME ZONE 'UTC') + %s::interval""",
                    (user_id, sender_domain, f'-{int(days)} days'),
                )
                row = cursor.fetchone()
                return int(row[0] or 0)
        except Exception as e:
            print(f"[A1] count_recent_dismisses query failed: {e}")
            return 0

    # ============ ENGAGEMENT_EVENTS ============

    def log_engagement_event(
        self,
        user_id: str,
        item_kind: str,
        item_id: str,
        event_type: str,
        target_value: str = None,
        source: str = None,
    ) -> Optional[int]:
        """Append a row to engagement_events. Best-effort — a failure here
        MUST NOT block the user-facing assignment / calendar-add flow.

        §2.11: cursor.lastrowid -> INSERT ... RETURNING id +
        cursor.fetchone()[0], same idiom as create_held_digest."""
        if event_type not in ('assigned', 'calendar_added', 'email_viewed',
                               'item_edited', 'restored', 'marked_done'):
            print(f"[log_engagement_event] unknown event_type={event_type!r}")
            return None
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """INSERT INTO engagement_events
                       (user_id, item_kind, item_id, event_type,
                        target_value, source)
                       VALUES (%s, %s, %s, %s, %s, %s)
                       RETURNING id""",
                    (user_id, item_kind, item_id, event_type,
                     target_value, source),
                )
                return cursor.fetchone()[0]
            except Exception as e:
                print(f"[log_engagement_event] failed: {e}")
                return None


    # ============ WATCHED_SENDERS ============

    def add_watched_sender(self, user_id: str, sender_pattern: str, label: str = None) -> int:
        """Add a watched sender for a user.

        §2.11: cursor.lastrowid -> INSERT ... RETURNING id +
        cursor.fetchone()[0]."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO watched_senders (user_id, sender_pattern, label)
                   VALUES (%s, %s, %s)
                   RETURNING id""",
                (user_id, sender_pattern, label)
            )
            return cursor.fetchone()[0]

    def get_user_watched_senders(self, user_id: str) -> List[Dict]:
        """Get all watched senders for a user."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM watched_senders WHERE user_id = %s ORDER BY label, sender_pattern",
                (user_id,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def delete_watched_sender(self, sender_id: int):
        """Delete a watched sender."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM watched_senders WHERE id = %s", (sender_id,))

    # ============ BLOCKED SENDERS / DOMAINS ============

    def block_sender(self, user_id: str, sender_email: str) -> int:
        """Block a single sender email for a user. Idempotent — §2.3's
        INSERT OR IGNORE -> ON CONFLICT (user_id, sender_email) DO
        NOTHING, targeting the table's UNIQUE(user_id, sender_email)."""
        normalized = (sender_email or '').strip().lower()
        if not normalized:
            return 0
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO blocked_senders (user_id, sender_email) VALUES (%s, %s) "
                "ON CONFLICT (user_id, sender_email) DO NOTHING",
                (user_id, normalized),
            )
            cursor.execute(
                "SELECT id FROM blocked_senders WHERE user_id = %s AND sender_email = %s",
                (user_id, normalized),
            )
            row = cursor.fetchone()
            return row[0] if row else 0

    def block_domain(self, user_id: str, domain: str) -> int:
        """Block a whole email domain for a user."""
        normalized = (domain or '').strip().lower().lstrip('@')
        if not normalized:
            return 0
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO blocked_domains (user_id, domain) VALUES (%s, %s) "
                "ON CONFLICT (user_id, domain) DO NOTHING",
                (user_id, normalized),
            )
            cursor.execute(
                "SELECT id FROM blocked_domains WHERE user_id = %s AND domain = %s",
                (user_id, normalized),
            )
            row = cursor.fetchone()
            return row[0] if row else 0

    def unblock_sender(self, user_id: str, block_id: int):
        """Remove a blocked_senders row. user_id check enforces ownership."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM blocked_senders WHERE id = %s AND user_id = %s",
                (block_id, user_id),
            )

    def unblock_domain(self, user_id: str, block_id: int):
        """Remove a blocked_domains row. user_id check enforces ownership."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM blocked_domains WHERE id = %s AND user_id = %s",
                (block_id, user_id),
            )

    def get_blocked_senders(self, user_id: str) -> List[Dict]:
        """List all blocked single senders for a user."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM blocked_senders WHERE user_id = %s ORDER BY created_at DESC",
                (user_id,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_blocked_domains(self, user_id: str) -> List[Dict]:
        """List all blocked whole-domain entries for a user."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM blocked_domains WHERE user_id = %s ORDER BY created_at DESC",
                (user_id,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_user_priorities(self, user_id: str) -> Dict[str, List[str]]:
        user = self.get_user(user_id)
        if not user:
            return {'priorities': [], 'watch_keywords': [], 'skip_topics': []}

        def _parse(val):
            if not val:
                return []
            try:
                parsed = json.loads(val)
                return parsed if isinstance(parsed, list) else []
            except (json.JSONDecodeError, TypeError):
                return []

        return {
            'priorities': _parse(user.get('priorities')),
            'watch_keywords': _parse(user.get('watch_keywords')),
            'skip_topics': _parse(user.get('skip_topics')),
        }

    def set_user_priorities(self, user_id: str, priorities: List[str] = None,
                             watch_keywords: List[str] = None,
                             skip_topics: List[str] = None):
        updates = {}
        if priorities is not None:
            updates['priorities'] = json.dumps([p.strip() for p in priorities if p and p.strip()])
        if watch_keywords is not None:
            updates['watch_keywords'] = json.dumps([k.strip() for k in watch_keywords if k and k.strip()])
        if skip_topics is not None:
            updates['skip_topics'] = json.dumps([t.strip() for t in skip_topics if t and t.strip()])

        if not updates:
            return

        set_clause = ', '.join(f'{k} = %s' for k in updates.keys())
        values = list(updates.values()) + [user_id]

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f"UPDATE users SET {set_clause} WHERE id = %s", values)

    # ============ DIGEST_RECIPIENTS ============

    def add_recipient(self, user_id: str, email: str, name: str = None, relationship: str = None) -> str:
        """Add a digest recipient for a user. Also creates a digest_parents
        row so the recipient is immediately assignable in On Deck pickers."""
        recipient_id = str(uuid.uuid4())
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO digest_recipients (id, user_id, email, name, relationship)
                   VALUES (%s, %s, %s, %s, %s)""",
                (recipient_id, user_id, email, name, relationship)
            )
        try:
            self.ensure_recipient_parent(user_id, recipient_id)
        except Exception as e:
            print(f"[OnDeck] ensure_recipient_parent on add_recipient failed: {e}")
        return recipient_id

    def get_active_recipients_by_email(self, email: str) -> List[Dict]:
        """Active digest_recipients rows for this address (any household).
        SQLite parity: database.py:get_active_recipients_by_email."""
        email = (email or '').strip().lower()
        if not email:
            return []
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM digest_recipients "
                "WHERE lower(email) = %s AND is_active = 1 "
                "ORDER BY created_at DESC",
                (email,),
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_user_recipients(self, user_id: str) -> List[Dict]:
        """Get all active digest recipients for a user."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM digest_recipients WHERE user_id = %s AND is_active = 1 ORDER BY name",
                (user_id,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_recipient(self, recipient_id: str) -> Optional[Dict]:
        """Fetch ONE digest_recipients row by id, active or not.
        SQLite parity: database.py:get_recipient."""
        if not recipient_id:
            return None
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM digest_recipients WHERE id = %s",
                (recipient_id,)
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def deactivate_recipient(self, recipient_id: str, source: str) -> bool:
        """Turn ONE recipient row off and record who did it. Returns True only
        if this call flipped it (the one-email-per-removal gate).
        SQLite parity: database.py:deactivate_recipient."""
        if not recipient_id:
            return False
        source = (source or '').strip().lower()
        if source not in ('self', 'admin'):
            source = 'admin'
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE digest_recipients "
                "SET is_active = 0, unsubscribed_at = CURRENT_TIMESTAMP, "
                "    unsubscribe_source = %s "
                "WHERE id = %s AND is_active = 1",
                (source, recipient_id)
            )
            return cursor.rowcount > 0

    def get_self_removed_recipients(self, user_id: str) -> List[Dict]:
        """Recipient rows this user's co-parents took themselves OFF of.
        SQLite parity: database.py:get_self_removed_recipients."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM digest_recipients "
                "WHERE user_id = %s AND is_active = 0 "
                "  AND unsubscribe_source = 'self' "
                "ORDER BY unsubscribed_at DESC",
                (user_id,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def update_recipient(self, recipient_id: str, **kwargs):
        """Update a digest recipient's information."""
        allowed_fields = ['email', 'name', 'relationship', 'is_active']
        updates = {k: v for k, v in kwargs.items() if k in allowed_fields}
        if not updates:
            return

        set_clause = ', '.join(f'{k} = %s' for k in updates.keys())
        values = list(updates.values()) + [recipient_id]

        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f"UPDATE digest_recipients SET {set_clause} WHERE id = %s", values)

    def delete_recipient(self, recipient_id: str):
        """Delete a digest recipient."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM digest_recipients WHERE id = %s", (recipient_id,))

    # ============ ON DECK (digest_parents) ============

    def get_digest_parents(self, user_id: str) -> List[Dict]:
        """Get all assignable parents for a user — owner + active
        recipients + custom labels."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT p.*
                   FROM digest_parents p
                   LEFT JOIN digest_recipients r ON p.recipient_id = r.id
                   WHERE p.user_id = %s
                     AND (p.kind != 'recipient' OR r.is_active = 1)
                   ORDER BY
                     CASE p.kind
                       WHEN 'owner' THEN 0
                       WHEN 'recipient' THEN 1
                       WHEN 'label' THEN 2
                       ELSE 3
                     END,
                     p.created_at ASC""",
                (user_id,)
            )
            rows = cursor.fetchall()
            return [dict(r) for r in rows]

    def get_digest_parent(self, parent_id: str, user_id: str = None) -> Optional[Dict]:
        """Get a single digest_parent. If user_id is provided, scope to
        that user."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            if user_id:
                cursor.execute(
                    "SELECT * FROM digest_parents WHERE parent_id = %s AND user_id = %s",
                    (parent_id, user_id)
                )
            else:
                cursor.execute(
                    "SELECT * FROM digest_parents WHERE parent_id = %s",
                    (parent_id,)
                )
            row = cursor.fetchone()
            return dict(row) if row else None

    def ensure_owner_parent(self, user_id: str) -> Optional[str]:
        """Ensure the user has an 'owner' digest_parents row. Returns the
        parent_id of the owner row (creates if missing)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT parent_id FROM digest_parents WHERE user_id = %s AND kind = 'owner'",
                (user_id,)
            )
            row = cursor.fetchone()
            if row:
                return row[0]
            user = self.get_user(user_id)
            if not user:
                return None
            name = user.get('display_name') or ''
            email = user.get('email') or ''
            first = name.split()[0] if name else (email.split('@')[0] if email else 'You')
            parent_uuid = str(uuid.uuid4())
            try:
                cursor.execute(
                    "INSERT INTO digest_parents "
                    "(parent_id, user_id, user_account_id, recipient_id, display_name, email, kind) "
                    "VALUES (%s, %s, %s, NULL, %s, %s, 'owner')",
                    (parent_uuid, user_id, user_id, first, email)
                )
                return parent_uuid
            except Exception as e:
                print(f"[DB] ensure_owner_parent insert failed for {user_id}: {e}")
                return None

    def add_label_parent(self, user_id: str, display_name: str) -> Optional[str]:
        """Create a 'label' kind digest_parents row for a custom name like
        Grandma, Nanny, or Coach — assignable but not a recipient. Returns
        the new parent_id, or None on failure."""
        clean = (display_name or '').strip()[:60]
        if not clean:
            return None
        parent_uuid = str(uuid.uuid4())
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "INSERT INTO digest_parents "
                    "(parent_id, user_id, user_account_id, recipient_id, display_name, email, kind) "
                    "VALUES (%s, %s, NULL, NULL, %s, NULL, 'label')",
                    (parent_uuid, user_id, clean)
                )
                return parent_uuid
            except Exception as e:
                print(f"[DB] add_label_parent failed for {user_id}: {e}")
                return None

    def ensure_recipient_parent(self, user_id: str, recipient_id: str) -> Optional[str]:
        """Ensure a recipient has a digest_parents row. Returns parent_id."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT parent_id FROM digest_parents WHERE recipient_id = %s",
                (recipient_id,)
            )
            row = cursor.fetchone()
            if row:
                return row[0]
            cursor.execute(
                "SELECT email, name FROM digest_recipients WHERE id = %s AND user_id = %s",
                (recipient_id, user_id)
            )
            r = cursor.fetchone()
            if not r:
                return None
            email = r[0] or ''
            rname = r[1] or ''
            if not rname:
                rname = email.split('@')[0] if email else 'Recipient'
            first = rname.split()[0]
            parent_uuid = str(uuid.uuid4())
            try:
                cursor.execute(
                    "INSERT INTO digest_parents "
                    "(parent_id, user_id, user_account_id, recipient_id, display_name, email, kind) "
                    "VALUES (%s, %s, NULL, %s, %s, %s, 'recipient')",
                    (parent_uuid, user_id, recipient_id, first, email)
                )
                return parent_uuid
            except Exception as e:
                print(f"[DB] ensure_recipient_parent failed for recipient {recipient_id}: {e}")
                return None

    # ============ CONTENT_CATEGORIES ============

    def set_content_categories(self, user_id: str, categories: List[str]):
        """Set the content categories for a user (replaces existing)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM content_categories WHERE user_id = %s", (user_id,))
            for category in categories:
                cursor.execute(
                    "INSERT INTO content_categories (user_id, category) VALUES (%s, %s)",
                    (user_id, category)
                )

    def get_user_content_categories(self, user_id: str) -> List[str]:
        """Get active content categories for a user."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT category FROM content_categories WHERE user_id = %s AND is_active = 1",
                (user_id,)
            )
            return [row[0] for row in cursor.fetchall()]

    # ============ REFERRALS ============

    def create_referral(self, referrer_id: str, referred_id: str, status: str = 'converted') -> str:
        """Create a referral record. Returns the referral ID."""
        referral_id = str(uuid.uuid4())
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO referrals (id, referrer_user_id, referred_user_id, status)
                   VALUES (%s, %s, %s, %s)""",
                (referral_id, referrer_id, referred_id, status)
            )
        return referral_id

    def get_user_referral_count(self, user_id: str) -> int:
        """Get the number of users this user has referred."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM referrals WHERE referrer_user_id = %s",
                (user_id,)
            )
            return cursor.fetchone()[0]

    def get_referral_by_referred_user(self, referred_id: str) -> Optional[Dict]:
        """Return the referral row where this user was the one referred, if any."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM referrals WHERE referred_user_id = %s", (referred_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def mark_referral_converted(self, referral_id: str) -> None:
        """Flip a pending referral to converted. Scoped to status='pending'
        so a retried Stripe webhook can't grant the reward twice."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE referrals SET status = 'converted' WHERE id = %s AND status = 'pending'",
                (referral_id,)
            )


    # ============ LUP: learned_patterns / lup_aggregator_runs / filtered_items ============
    # See LUP.md (repo root) for the full architecture — read before changing
    # anything LUP-adjacent. These are pure CRUD/read translations of the
    # dismiss-learning state machine's backing store; the math/decision
    # logic itself lives in lup_aggregator.py (pure Python, no DB access,
    # not part of this translation surface). No FK on any of these three
    # tables' user_id (plain TEXT, unlike most other tables) — so none of
    # §2.20's class applies here.

    def insert_learned_pattern(
        self,
        user_id: str,
        feature_type: str,
        feature_value: str,
        state: str = 'observed',
        exposure_count: int = 0,
        dismiss_count: int = 0,
        positive_count: int = 0,
        baseline_dismiss_rate: float = None,
        net_signal: float = None,
    ) -> Optional[int]:
        """Seed-only insert for a (user_id, feature_type, feature_value)
        bucket. Idempotent via the UNIQUE index — returns the existing
        row's id without touching it on conflict.

        §2.3 + §2.11 combined: INSERT OR IGNORE -> ON CONFLICT DO NOTHING,
        and rather than a separate lastrowid fetch, RETURNING id doubles as
        both "was a row actually inserted" and "what's its id" in one round
        trip — a small optimization over the plain-rowcount check
        add_pending_event uses, since this method needs the id itself
        either way (inserted or pre-existing)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """INSERT INTO learned_patterns
                       (user_id, feature_type, feature_value, state,
                        exposure_count, dismiss_count, positive_count,
                        baseline_dismiss_rate, net_signal)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (user_id, feature_type, feature_value) DO NOTHING
                       RETURNING id""",
                    (user_id, feature_type, feature_value, state,
                     exposure_count, dismiss_count, positive_count,
                     baseline_dismiss_rate, net_signal),
                )
                row = cursor.fetchone()
                if row:
                    return row[0]
                cursor.execute(
                    """SELECT id FROM learned_patterns
                       WHERE user_id = %s AND feature_type = %s
                         AND feature_value = %s""",
                    (user_id, feature_type, feature_value),
                )
                row = cursor.fetchone()
                if row:
                    return int(row[0])
                print(
                    f"[insert_learned_pattern] insert ignored but "
                    f"recovery select found no row: "
                    f"user_id={user_id!r} feature_type={feature_type!r} "
                    f"feature_value={feature_value!r}"
                )
                return None
            except Exception as e:
                print(f"[insert_learned_pattern] failed: {e}")
                return None

    def get_active_patterns(self, user_id: str) -> List[Dict]:
        """Return all learned_patterns rows for the user where
        state = 'active' AND revoked_at IS NULL."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            try:
                cursor.execute(
                    """SELECT * FROM learned_patterns
                       WHERE user_id = %s
                         AND state = 'active'
                         AND revoked_at IS NULL
                       ORDER BY became_active_at DESC""",
                    (user_id,),
                )
                return [dict(r) for r in cursor.fetchall()]
            except Exception as e:
                print(f"[get_active_patterns] failed: {e}")
                return []

    def get_candidate_patterns(self, user_id: str) -> List[Dict]:
        """Return all learned_patterns rows for the user where
        state = 'candidate' AND revoked_at IS NULL."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            try:
                cursor.execute(
                    """SELECT * FROM learned_patterns
                       WHERE user_id = %s
                         AND state = 'candidate'
                         AND revoked_at IS NULL
                       ORDER BY became_candidate_at DESC""",
                    (user_id,),
                )
                return [dict(r) for r in cursor.fetchall()]
            except Exception as e:
                print(f"[get_candidate_patterns] failed: {e}")
                return []

    def get_observed_patterns(self, user_id: str, limit: int = 50) -> List[Dict]:
        """Return learned_patterns rows for the user in the 'observed'
        state (revoked_at IS NULL), newest-first by first_observed_at."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            try:
                cursor.execute(
                    """SELECT * FROM learned_patterns
                       WHERE user_id = %s
                         AND state = 'observed'
                         AND revoked_at IS NULL
                       ORDER BY first_observed_at DESC
                       LIMIT %s""",
                    (user_id, limit),
                )
                return [dict(r) for r in cursor.fetchall()]
            except Exception as e:
                print(f"[get_observed_patterns] failed: {e}")
                return []

    def get_pattern(self, pattern_id: int) -> Optional[Dict]:
        """Look up a single learned_patterns row by id."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            try:
                cursor.execute(
                    "SELECT * FROM learned_patterns WHERE id = %s",
                    (pattern_id,),
                )
                row = cursor.fetchone()
                return dict(row) if row else None
            except Exception as e:
                print(f"[get_pattern] failed: {e}")
                return None

    def update_pattern_state(self, pattern_id: int, new_state: str) -> bool:
        """Advance a learned_patterns row's state. Refuses to mutate a row
        whose state is already 'revoked'. On first transition to
        'candidate'/'active' sets the matching timestamp; always bumps
        last_computed_at."""
        if new_state not in ('observed', 'candidate', 'active'):
            print(f"[update_pattern_state] invalid new_state={new_state!r}")
            return False
        if new_state == 'candidate':
            ts_clause = (
                ", became_candidate_at = COALESCE(became_candidate_at, "
                "CURRENT_TIMESTAMP)"
            )
        elif new_state == 'active':
            ts_clause = (
                ", became_active_at = COALESCE(became_active_at, "
                "CURRENT_TIMESTAMP)"
            )
        else:
            ts_clause = ""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    f"""UPDATE learned_patterns
                        SET state = %s,
                            last_computed_at = CURRENT_TIMESTAMP
                            {ts_clause}
                        WHERE id = %s
                          AND state != 'revoked'""",
                    (new_state, pattern_id),
                )
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[update_pattern_state] failed: {e}")
                return False

    def get_pending_activation_footer_patterns(self, user_id: str) -> list:
        """Mirror of database.py's get_pending_activation_footer_patterns."""
        with self._connection() as conn:
            cur = self._dict_cursor(conn)
            cur.execute(
                """SELECT id, display_label, became_active_at
                   FROM learned_patterns
                   WHERE user_id = %s
                     AND state = 'active'
                     AND activation_footer_sent_at IS NULL
                   ORDER BY became_active_at ASC""",
                (user_id,),
            )
            return [dict(r) for r in cur.fetchall()]

    def mark_activation_footer_sent(self, pattern_id: int) -> bool:
        """Set activation_footer_sent_at, but only if currently NULL — the
        'fire once per pattern, ever' guard."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE learned_patterns
                       SET activation_footer_sent_at = CURRENT_TIMESTAMP
                       WHERE id = %s AND activation_footer_sent_at IS NULL""",
                    (pattern_id,),
                )
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[mark_activation_footer_sent] failed: {e}")
                return False

    def revoke_pattern(
        self,
        pattern_id: int,
        reason: str = 'user_revoked',
    ) -> bool:
        """Set state='revoked', revoked_at=CURRENT_TIMESTAMP,
        revoked_reason=reason. Idempotent — re-revoking returns False."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE learned_patterns
                       SET state = 'revoked',
                           revoked_at = CURRENT_TIMESTAMP,
                           revoked_reason = %s,
                           last_computed_at = CURRENT_TIMESTAMP
                       WHERE id = %s AND revoked_at IS NULL""",
                    (reason, pattern_id),
                )
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[revoke_pattern] failed: {e}")
                return False

    def update_pattern_counters(
        self,
        pattern_id: int,
        exposure_count: int,
        dismiss_count: int,
        positive_count: int,
        baseline_dismiss_rate: float,
        net_signal: float,
    ) -> bool:
        """Overwrite the cached rate snapshot on a learned_patterns row and
        bump last_computed_at. Does NOT change state."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE learned_patterns
                       SET exposure_count = %s,
                           dismiss_count = %s,
                           positive_count = %s,
                           baseline_dismiss_rate = %s,
                           net_signal = %s,
                           last_computed_at = CURRENT_TIMESTAMP
                       WHERE id = %s""",
                    (exposure_count, dismiss_count, positive_count,
                     baseline_dismiss_rate, net_signal, pattern_id),
                )
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[update_pattern_counters] failed: {e}")
                return False

    def update_pattern_evidence(
        self,
        pattern_id: int,
        display_label: str = None,
        evidence_dismisses: int = None,
        evidence_exposures: int = None,
        evidence_window_days: int = None,
    ) -> bool:
        """Update the B.0 evidence columns (display_label +
        numerator/denominator/window triplet) on a learned_patterns row.
        Separate from update_pattern_counters so callers can refresh the
        rate snapshot without touching the persisted display_label."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE learned_patterns
                       SET display_label        = COALESCE(%s, display_label),
                           evidence_dismisses   = COALESCE(%s, evidence_dismisses),
                           evidence_exposures   = COALESCE(%s, evidence_exposures),
                           evidence_window_days = COALESCE(%s, evidence_window_days),
                           last_computed_at     = CURRENT_TIMESTAMP
                       WHERE id = %s""",
                    (display_label, evidence_dismisses, evidence_exposures,
                     evidence_window_days, pattern_id),
                )
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[update_pattern_evidence] failed: {e}")
                return False

    def start_aggregator_run(self, run_id: str, user_id: str) -> Optional[int]:
        """Insert an 'in_progress' lup_aggregator_runs row for one
        (run_id, user_id) pair. Idempotent — same RETURNING-id-doubles-as-
        insert-check idiom as insert_learned_pattern above."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """INSERT INTO lup_aggregator_runs
                       (run_id, user_id, status)
                       VALUES (%s, %s, 'in_progress')
                       ON CONFLICT (run_id, user_id) DO NOTHING
                       RETURNING id""",
                    (run_id, user_id),
                )
                row = cursor.fetchone()
                if row:
                    return row[0]
                cursor.execute(
                    """SELECT id FROM lup_aggregator_runs
                       WHERE run_id = %s AND user_id = %s""",
                    (run_id, user_id),
                )
                row = cursor.fetchone()
                return int(row[0]) if row else None
            except Exception as e:
                print(f"[start_aggregator_run] failed: {e}")
                return None

    def complete_aggregator_run(
        self,
        row_id: int,
        status: str,
        stats: Dict = None,
        error: str = None,
    ) -> bool:
        """Mark a lup_aggregator_runs row complete with final stats."""
        if stats is None:
            stats = {}
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE lup_aggregator_runs
                       SET completed_at        = CURRENT_TIMESTAMP,
                           status              = %s,
                           patterns_observed   = %s,
                           patterns_candidate  = %s,
                           patterns_active     = %s,
                           patterns_revoked    = %s,
                           items_in_window     = %s,
                           duration_ms         = %s,
                           error               = %s
                       WHERE id = %s""",
                    (
                        status,
                        stats.get('patterns_observed', 0),
                        stats.get('patterns_candidate', 0),
                        stats.get('patterns_active', 0),
                        stats.get('patterns_revoked', 0),
                        stats.get('items_in_window', 0),
                        stats.get('duration_ms'),
                        error,
                        row_id,
                    ),
                )
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[complete_aggregator_run] failed: {e}")
                return False

    def log_filtered_item(
        self,
        user_id: str,
        item_kind: str,
        item_id: str,
        matched_patterns: str,
        final_score: float,
        digest_send_id: int = None,
        item_title_snapshot: str = None,
        source_sender_snapshot: str = None,
    ) -> Optional[int]:
        """Append a row to filtered_items when the renderer silently hides
        an item. Best-effort — failure here MUST NOT block the digest send.

        §2.11: cursor.lastrowid -> INSERT ... RETURNING id."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """INSERT INTO filtered_items
                       (user_id, item_kind, item_id, matched_patterns,
                        final_score, digest_send_id,
                        item_title_snapshot, source_sender_snapshot)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                       RETURNING id""",
                    (user_id, item_kind, item_id, matched_patterns,
                     final_score, digest_send_id,
                     item_title_snapshot, source_sender_snapshot),
                )
                return cursor.fetchone()[0]
            except Exception as e:
                print(f"[log_filtered_item] failed: {e}")
                return None

    def aggregator_user_completed_since(
        self,
        user_id: str,
        cutoff_iso: str,
    ) -> bool:
        """True if the user has a 'completed' aggregator run since
        cutoff_iso. Lets the paginated cron endpoint skip users already
        processed in the current cycle."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """SELECT 1 FROM lup_aggregator_runs
                       WHERE user_id = %s
                         AND status = 'completed'
                         AND completed_at >= %s
                       LIMIT 1""",
                    (user_id, cutoff_iso),
                )
                return cursor.fetchone() is not None
            except Exception as e:
                print(f"[aggregator_user_completed_since] failed: {e}")
                return False


    # ============ REAUTH / VACATION PAUSE / REPORT-A-MISTAKE (users columns) ============

    def mark_reauth_required(self, user_id: str) -> bool:
        """Stamp reauth_required_at on FIRST detection only (WHERE it IS
        NULL), so the founder gets exactly ONE alert per episode. Mints
        reconnect_episode_id if empty (2026-09-14, `169e0937`, which only
        ever touched database.py -- backfilled here) so the 3-email
        money-protection sequence has a stable unique key. Fail-safe ->
        False."""
        try:
            episode = str(uuid.uuid4())
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET reauth_required_at = %s, "
                    "reconnect_episode_id = COALESCE("
                    "NULLIF(reconnect_episode_id, ''), %s) "
                    "WHERE id = %s AND reauth_required_at IS NULL",
                    (datetime.now().isoformat(), episode, user_id))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] mark_reauth_required failed: {e}")
            return False

    def clear_reauth(self, user_id: str, keep_email_stamp: bool = False):
        """Clear the reauth pause. keep_email_stamp=True is the ADMIN unpause
        (does not re-arm the one-per-episode customer email — see the SQLite
        twin for the 2026-08-03 4-emails-in-30-minutes incident). A REAL
        reconnect (the default) also clears reconnect_episode_id so a future
        revocation starts a fresh episode, exactly as the SQLite twin does.
        Idempotent; never raises."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                if keep_email_stamp:
                    cursor.execute(
                        "UPDATE users SET reauth_required_at = NULL "
                        "WHERE id = %s", (user_id,))
                else:
                    cursor.execute(
                        "UPDATE users SET reauth_required_at = NULL, "
                        "reauth_email_sent_at = NULL, "
                        "reconnect_episode_id = NULL WHERE id = %s",
                        (user_id,))
        except Exception as e:
            print(f"[DB] clear_reauth failed: {e}")

    def mark_reauth_email_sent(self, user_id: str):
        """Record that the one-per-episode reconnect email was sent."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET reauth_email_sent_at = %s WHERE id = %s",
                    (datetime.now().isoformat(), user_id))
        except Exception as e:
            print(f"[DB] mark_reauth_email_sent failed: {e}")

    def is_reauth_required(self, user_id: str) -> bool:
        """True iff the user is currently paused for re-auth. Fail-safe ->
        False."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT reauth_required_at FROM users WHERE id = %s", (user_id,))
                row = cursor.fetchone()
                return bool(row and row[0])
        except Exception as e:
            print(f"[DB] is_reauth_required failed: {e}")
            return False

    PREVIEW_ALWAYS = 'always'

    def set_preview_mode(self, user_id: str, until=None) -> bool:
        """Put a user IN preview mode. Idempotent; stamps
        preview_started_at once."""
        if not user_id:
            return False
        val = (until or self.PREVIEW_ALWAYS)
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "UPDATE users SET preview_until = %s, "
                    "preview_started_at = COALESCE(preview_started_at, %s) "
                    "WHERE id = %s", (val, datetime.now(), user_id))
                return cur.rowcount > 0
        except Exception as e:
            print(f"[DB] set_preview_mode failed: {e}")
            return False

    def clear_preview_mode(self, user_id: str) -> bool:
        """GO LIVE: the family starts receiving their own digest."""
        if not user_id:
            return False
        try:
            with self._connection() as conn:
                cur = conn.cursor()
                cur.execute("UPDATE users SET preview_until = NULL "
                            "WHERE id = %s", (user_id,))
                return cur.rowcount > 0
        except Exception as e:
            print(f"[DB] clear_preview_mode failed: {e}")
            return False

    def is_previewing(self, user_id: str, today_iso: str = None) -> bool:
        """True when this user's digest must NOT go to them yet. Fail-CLOSED
        to False so a read error can never silently withhold a live
        customer's digest."""
        if not user_id:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT preview_until FROM users WHERE id = %s",
                    (user_id,))
                row = cursor.fetchone()
            val = (row[0] if row else None)
            if not val:
                return False
            val = str(val).strip()
            if val.lower() == self.PREVIEW_ALWAYS:
                return True
            today = today_iso or datetime.now().strftime('%Y-%m-%d')
            return val[:10] >= today
        except Exception as e:
            print(f"[DB] is_previewing failed (fail-open to live): {e}")
            return False

    def list_previewing_users(self) -> list:
        """Every user currently in preview mode, for the review surface."""
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT id, email, display_name, preview_until, "
                    "preview_started_at, wave_start_date FROM users "
                    "WHERE preview_until IS NOT NULL "
                    "ORDER BY preview_started_at")
                return [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] list_previewing_users failed: {e}")
            return []

    def set_pause_until(self, user_id: str, iso_date_or_none) -> bool:
        """Set (or clear) the vacation-pause resume date on a user row."""
        val = (iso_date_or_none or None)
        if val is not None:
            val = str(val).strip()[:10] or None
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET pause_until = %s WHERE id = %s",
                    (val, user_id))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] set_pause_until failed: {e}")
            return False

    def get_pause_until(self, user_id: str):
        """Return the user's pause_until ISO date string, or None. Fail-safe
        -> None."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT pause_until FROM users WHERE id = %s", (user_id,))
                row = cursor.fetchone()
                return (row[0] or None) if row else None
        except Exception as e:
            print(f"[DB] get_pause_until failed: {e}")
            return None

    def is_paused(self, user_id: str, today_iso: str = None) -> bool:
        """True iff the user has a pause_until date strictly in the future.
        Fail-safe -> False."""
        try:
            pu = self.get_pause_until(user_id)
            if not pu:
                return False
            if today_iso is None:
                today_iso = datetime.now().strftime('%Y-%m-%d')
            return str(pu)[:10] > str(today_iso)[:10]
        except Exception as e:
            print(f"[DB] is_paused failed: {e}")
            return False

    def set_digests_stopped(self, user_id: str, stopped: bool) -> bool:
        """Set (True) or clear (False) users.digests_stopped_at — the account
        holder's "stop my daily digests" switch (holder unsubscribe ladder).
        Touches ONLY digests_stopped_at, never is_active/billing. Mirrors the
        SQLite method; column added in migration 0011."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                if stopped:
                    cursor.execute(
                        "UPDATE users SET digests_stopped_at = NOW() "
                        "WHERE id = %s", (user_id,))
                else:
                    cursor.execute(
                        "UPDATE users SET digests_stopped_at = NULL "
                        "WHERE id = %s", (user_id,))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] set_digests_stopped failed: {e}")
            return False

    def get_digests_stopped_at(self, user_id: str):
        """Return digests_stopped_at, or None. Fail-safe -> None."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT digests_stopped_at FROM users WHERE id = %s",
                    (user_id,))
                row = cursor.fetchone()
                return (row[0] or None) if row else None
        except Exception as e:
            print(f"[DB] get_digests_stopped_at failed: {e}")
            return None

    def digests_stopped(self, user_id: str) -> bool:
        """True iff the account holder stopped their own digests. Fail-OPEN
        to False so a read error never skips a healthy customer's digest."""
        if not user_id:
            return False
        return self.get_digests_stopped_at(user_id) is not None

    def set_digest_copy_stopped(self, user_id: str, stopped: bool) -> bool:
        """Mirror of the SQLite method; column added in migration 0062."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                if stopped:
                    cursor.execute(
                        "UPDATE users SET digest_copy_stopped_at = "
                        "COALESCE(digest_copy_stopped_at, NOW()) "
                        "WHERE id = %s", (user_id,))
                else:
                    cursor.execute(
                        "UPDATE users SET digest_copy_stopped_at = NULL "
                        "WHERE id = %s", (user_id,))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] set_digest_copy_stopped failed: {e}")
            return False

    def digest_copy_stopped(self, user_id: str) -> bool:
        """True iff this user stopped their own copy. Fail-OPEN to False."""
        if not user_id:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT digest_copy_stopped_at FROM users WHERE id = %s",
                    (user_id,))
                row = cursor.fetchone()
                return bool(row and row[0])
        except Exception as e:
            print(f"[DB] digest_copy_stopped failed: {e}")
            return False

    def digest_copy_stopped_for_email(self, email: str) -> bool:
        """True iff an account with this address stopped its own copy."""
        addr = (email or '').strip().lower()
        if not addr:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT 1 FROM users WHERE LOWER(email) = %s "
                    "AND digest_copy_stopped_at IS NOT NULL LIMIT 1",
                    (addr,))
                return cursor.fetchone() is not None
        except Exception as e:
            print(f"[DB] digest_copy_stopped_for_email failed: {e}")
            return False

    def suppress_email(self, email: str, source: str = None) -> bool:
        """Mirror of the SQLite method; table added in migration 0062."""
        addr = (email or '').strip().lower()
        if not addr:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO email_suppressions (email, source) "
                    "VALUES (%s, %s) ON CONFLICT (email) DO NOTHING",
                    (addr, source))
                return True
        except Exception as e:
            print(f"[DB] suppress_email failed: {e}")
            return False

    def is_email_suppressed(self, email: str) -> bool:
        """Fails CLOSED: a read error reads as suppressed."""
        addr = (email or '').strip().lower()
        if not addr:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT 1 FROM email_suppressions WHERE email = %s",
                    (addr,))
                return cursor.fetchone() is not None
        except Exception as e:
            print(f"[DB] is_email_suppressed failed (treating as suppressed): {e}")
            return True

    def unsuppress_email(self, email: str) -> bool:
        addr = (email or '').strip().lower()
        if not addr:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM email_suppressions WHERE email = %s", (addr,))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] unsuppress_email failed: {e}")
            return False


    # ---- One permanent ID per item (item_identity.py, 2026-10-10) ----
    # Mirrors the SQLite methods; table added in migration 0064.

    def add_item_identity_link(self, user_id: str, kind: str, alias_id: str,
                               canonical_id: str, reason: str,
                               evidence: str = None) -> bool:
        if (not user_id or kind not in ('event', 'action') or not alias_id
                or not canonical_id or alias_id == canonical_id):
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO item_identity_links "
                    "(user_id, kind, alias_id, canonical_id, reason, evidence) "
                    "VALUES (%s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (user_id, kind, alias_id, canonical_id) "
                    "DO NOTHING",
                    (user_id, kind, str(alias_id), str(canonical_id),
                     reason, (evidence or '')[:500]))
                return (cursor.rowcount or 0) > 0
        except Exception as e:
            print(f"[DB] add_item_identity_link failed: {e}")
            return False

    def get_item_identity_links(self, user_id: str,
                                include_undone: bool = False) -> List[Dict]:
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT kind, alias_id, canonical_id, reason, evidence, "
                    "created_at, undone_at FROM item_identity_links "
                    "WHERE user_id = %s"
                    + ("" if include_undone else " AND undone_at IS NULL")
                    + " ORDER BY id",
                    (user_id,))
                return [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] get_item_identity_links failed: {e}")
            return []

    def undo_item_identity_links(self, user_id: str, kind: str,
                                 alias_id: str) -> int:
        if not user_id or not alias_id:
            return 0
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE item_identity_links SET undone_at = NOW() "
                    "WHERE user_id = %s AND kind = %s AND alias_id = %s "
                    "AND undone_at IS NULL",
                    (user_id, kind, str(alias_id)))
                return cursor.rowcount or 0
        except Exception as e:
            print(f"[DB] undo_item_identity_links failed: {e}")
            return 0

    def count_user_reports_today(self, user_id: str) -> int:
        """Number of kind='user_reported' quality events this user logged
        today (UTC day) — the rate-limit counter. Fail-safe -> 0 (the
        friendlier failure here, since this only gates an insert of
        harmless free text).

        §2.4 catalog: date(created_at) = date('now') ->
        created_at::date = (NOW() AT TIME ZONE 'UTC')::date."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT COUNT(*) FROM digest_quality_events "
                    "WHERE user_id = %s AND kind = 'user_reported' "
                    "AND created_at::date = (NOW() AT TIME ZONE 'UTC')::date",
                    (user_id,))
                row = cursor.fetchone()
                return int(row[0]) if row else 0
        except Exception as e:
            print(f"[DB] count_user_reports_today failed: {e}")
            return 0

    def get_user_reported_events_for_day(self, day_iso: str) -> List[Dict]:
        """Return kind='user_reported' quality events created on the given
        UTC day (YYYY-MM-DD), newest first. Fail-safe -> [].

        §2.4 catalog: date(created_at) = date(?) -> created_at::date =
        %s::date (both sides now genuinely `date`-typed, no cast-to-text
        needed — day_iso is a plain 'YYYY-MM-DD' string, not a computed
        expression, so this isn't §2.17's case)."""
        out = []
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT user_email, detail, created_at "
                    "FROM digest_quality_events "
                    "WHERE kind = 'user_reported' "
                    "AND created_at::date = %s::date "
                    "ORDER BY created_at DESC",
                    (day_iso,))
                out = [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] get_user_reported_events_for_day failed: {e}")
        return out

    def get_reauth_email_eligible_users(self) -> List[Dict]:
        """Unstopped paused users who have NOT yet received the reconnect email.
        Fail-safe -> []."""
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute("""
                    SELECT id, email, display_name, timezone, google_id,
                           digests_stopped_at FROM users
                    WHERE is_active = 1
                      AND NULLIF(CAST(digests_stopped_at AS TEXT), '') IS NULL
                      AND reauth_required_at IS NOT NULL
                      AND reauth_email_sent_at IS NULL
                """)
                return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] get_reauth_email_eligible_users failed: {e}")
            return []

    def get_users_with_dead_tokens(self) -> List[Dict]:
        """Active, not-yet-paused users in the dead-token state. Dead = no
        user_tokens row, OR their LATEST digest_jobs row failed with the
        re-auth error class. Email-first accounts whose Google identity is
        still a ``pending:`` placeholder have never connected a mailbox, so
        they are unfinished signups, not re-auth candidates (same as the
        SQLite twin). Fail-safe -> []."""
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute("""
                    SELECT u.id, u.email, u.display_name FROM users u
                    WHERE u.is_active = 1
                      AND u.reauth_required_at IS NULL
                      AND u.google_id IS NOT NULL
                      AND u.google_id != ''
                      AND u.google_id NOT LIKE 'pending:%'
                      AND (
                        NOT EXISTS (SELECT 1 FROM user_tokens t WHERE t.user_id = u.id)
                        OR EXISTS (
                          SELECT 1 FROM digest_jobs j
                          WHERE j.user_id = u.id
                            AND j.status = 'failed'
                            AND (j.error LIKE '%re-authenticate%'
                                 OR j.error LIKE '%No OAuth tokens%'
                                 OR j.error LIKE '%invalid_grant%'
                                 OR j.error LIKE '%expired or revoked%')
                            AND j.created_at = (
                              SELECT MAX(j2.created_at) FROM digest_jobs j2
                              WHERE j2.user_id = u.id)
                        )
                      )
                """)
                return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] get_users_with_dead_tokens failed: {e}")
            return []

    def mark_user_unsubscribed(self, user_id: str):
        """Opt a user out of marketing/announcement emails. Idempotent:
        preserves the original opt-out timestamp."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET email_unsubscribed_at = %s "
                "WHERE id = %s AND email_unsubscribed_at IS NULL",
                (datetime.now().isoformat(), user_id)
            )

    def is_user_unsubscribed(self, user_id: str) -> bool:
        """True if the user has opted out of marketing/announcement emails."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT email_unsubscribed_at FROM users WHERE id = %s", (user_id,)
            )
            row = cursor.fetchone()
            return bool(row and row[0])

    def get_summer_camp_blast_candidates(self) -> List[Dict]:
        """Audience for the one-time summer "tell us your camps" blast."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("""
                SELECT id, email, display_name, timezone
                  FROM users
                 WHERE is_active = 1
                   AND onboarding_complete = 1
                   AND email_unsubscribed_at IS NULL
                   AND summer_camp_email_sent_at IS NULL
                   AND email IS NOT NULL AND email != ''
            """)
            return [dict(row) for row in cursor.fetchall()]

    def mark_summer_camp_email_sent(self, user_id: str):
        """Record that the summer camp blast was sent. Idempotent."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET summer_camp_email_sent_at = %s "
                "WHERE id = %s AND summer_camp_email_sent_at IS NULL",
                (datetime.now().isoformat(), user_id)
            )

    def get_incomplete_onboarding_eligible_users(self) -> List[Dict]:
        """Users who Google-signed-in 24+ hours ago but never finished
        onboarding."""
        cutoff = (datetime.now() - timedelta(hours=24)).isoformat()
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("""
                SELECT id, email, display_name
                FROM users
                WHERE is_active = 1
                  AND (onboarding_complete IS NULL OR onboarding_complete = 0)
                  AND created_at <= %s
                  AND (grandfathered IS NULL OR grandfathered = 0)
                  AND incomplete_onboarding_email_sent_at IS NULL
            """, (cutoff,))
            return [dict(row) for row in cursor.fetchall()]

    def mark_incomplete_onboarding_email_sent(self, user_id: str):
        """Record that the incomplete-onboarding follow-up email was sent."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET incomplete_onboarding_email_sent_at = %s WHERE id = %s",
                (datetime.now().isoformat(), user_id)
            )

    def get_user_digest_count(self, user_id: str) -> int:
        """Total successful digests delivered to this user."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "SELECT COUNT(*) FROM digest_jobs WHERE user_id = %s AND status = 'success'",
                    (user_id,),
                )
                return cursor.fetchone()[0]
            except Exception:
                return 0

    # ============ WAITLIST ============

    def add_to_waitlist(self, email: str, source: str = None) -> bool:
        """Add an email to the waitlist. Returns True if new, False if
        already exists (§2.3-adjacent: catches the UNIQUE(email) violation
        directly, same structural approach as the SQLite original's
        sqlite3.IntegrityError catch, swapped for psycopg2's)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "INSERT INTO waitlist (id, email, source) VALUES (%s, %s, %s)",
                    (str(uuid.uuid4()), email.lower().strip(), source)
                )
                return True
            except psycopg2.IntegrityError:
                conn.rollback()
                return False

    def is_provider_notify_waitlisted(self, email: str) -> bool:
        """True when this address asked to wait for non-Gmail support."""
        if not (email or '').strip():
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM waitlist "
                "WHERE LOWER(email) = LOWER(%s) AND source = 'provider_notify' "
                "LIMIT 1",
                (email.strip(),),
            )
            return cursor.fetchone() is not None

    def get_waitlist_count(self) -> int:
        """Get the total number of people on the waitlist."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM waitlist")
            return cursor.fetchone()[0]

    def get_all_waitlist(self):
        """All waitlist entries, newest first, with a 'converted' flag."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("""
                SELECT w.email, w.source, w.created_at,
                       CASE WHEN u.id IS NOT NULL THEN 1 ELSE 0 END AS converted
                FROM waitlist w
                LEFT JOIN users u ON LOWER(u.email) = LOWER(w.email)
                ORDER BY w.created_at DESC
            """)
            return [dict(row) for row in cursor.fetchall()]

    def delete_waitlist_entry(self, email: str) -> int:
        """Delete a single waitlist entry. Returns rows deleted (0 or 1)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM waitlist WHERE LOWER(email) = LOWER(%s)", (email.strip(),))
            return cursor.rowcount

    def bulk_delete_waitlist(self, emails):
        """Delete multiple waitlist entries by email. Returns total deleted."""
        if not emails:
            return 0
        deleted = 0
        with self._connection() as conn:
            cursor = conn.cursor()
            for e in emails:
                cursor.execute("DELETE FROM waitlist WHERE LOWER(email) = LOWER(%s)", (e.strip(),))
                deleted += cursor.rowcount
        return deleted

    # ============ CHIEF OF STAFF CONTENT PIPELINE + BRIEFINGS ============

    def insert_draft_event(self, blog_page_id: str, blog_title: str,
                           event_type: str, notes: str = None) -> int:
        """Log a content pipeline event. §2.11: lastrowid -> RETURNING id."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO draft_events (blog_page_id, blog_title, event_type, notes)
                   VALUES (%s, %s, %s, %s)
                   RETURNING id""",
                (blog_page_id, blog_title, event_type, notes),
            )
            return cursor.fetchone()[0]

    def has_event_today(self, blog_page_id: str, event_type: str) -> bool:
        """Has an event of `event_type` been logged for this page on
        today's UTC date? §2.4: DATE(x) = DATE('now') ->
        x::date = (NOW() AT TIME ZONE 'UTC')::date."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT COUNT(*) FROM draft_events
                   WHERE blog_page_id = %s
                     AND event_type = %s
                     AND event_date::date = (NOW() AT TIME ZONE 'UTC')::date""",
                (blog_page_id, event_type),
            )
            row = cursor.fetchone()
            return bool(row and row[0] > 0)

    def has_recent_draft_event(self, event_type: str, days: int = 3,
                               blog_page_id: str = None) -> bool:
        """True if an event of this type landed in the last `days` UTC days.
        §2.4: datetime('now', '-N days') -> NOW() AT TIME ZONE 'UTC'
        + INTERVAL '-N days'."""
        days = max(0, int(days))
        cutoff = f"(NOW() AT TIME ZONE 'UTC') + INTERVAL '-{days} days'"
        with self._connection() as conn:
            cursor = conn.cursor()
            if blog_page_id:
                cursor.execute(
                    f"""SELECT COUNT(*) FROM draft_events
                       WHERE event_type = %s
                         AND blog_page_id = %s
                         AND event_date >= {cutoff}""",
                    (event_type, blog_page_id),
                )
            else:
                cursor.execute(
                    f"""SELECT COUNT(*) FROM draft_events
                       WHERE event_type = %s
                         AND event_date >= {cutoff}""",
                    (event_type,),
                )
            row = cursor.fetchone()
            return bool(row and row[0] > 0)

    def insert_briefing_snapshot(self, metrics: Dict) -> int:
        """Insert a new briefing snapshot row. Returns the new row id."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO briefing_snapshots (
                    signups_today, signups_this_week, signups_last_week,
                    mrr_cents, active_subscribers,
                    digests_sent_24h, digests_failed_24h,
                    customers_needing_attention, summary_text
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id""",
                (
                    metrics.get('signups_today', 0),
                    metrics.get('signups_this_week', 0),
                    metrics.get('signups_last_week', 0),
                    metrics.get('mrr_cents', 0),
                    metrics.get('active_subscribers', 0),
                    metrics.get('digests_sent_24h', 0),
                    metrics.get('digests_failed_24h', 0),
                    metrics.get('customers_needing_attention', 0),
                    metrics.get('summary_text'),
                ),
            )
            return cursor.fetchone()[0]

    def get_latest_briefing(self) -> Optional[Dict]:
        """Return the most recent briefing snapshot as a dict, or None."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM briefing_snapshots ORDER BY created_at DESC LIMIT 1"
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    # ============ ADMIN_ACTIONS ============

    def log_admin_action(self, action_type: str,
                          target_user_id: Optional[str] = None,
                          target_user_email: Optional[str] = None,
                          parameters: Optional[Dict] = None,
                          result_summary: Optional[str] = None,
                          rows_affected: Optional[int] = None,
                          ip_address: Optional[str] = None,
                          actor_note: Optional[str] = None) -> Optional[int]:
        """Append a row to admin_actions for forensic auditing. Best-effort
        — failure is non-fatal."""
        try:
            params_json = json.dumps(parameters) if parameters else None
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO admin_actions
                       (action_type, target_user_id, target_user_email,
                        parameters, result_summary, rows_affected,
                        ip_address, actor_note)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                       RETURNING id""",
                    (action_type, target_user_id, target_user_email,
                     params_json, result_summary, rows_affected,
                     ip_address, actor_note),
                )
                return cursor.fetchone()[0]
        except Exception as e:
            print(f"[DB] log_admin_action failed (non-fatal): {e}")
            return None

    # ============ CODE_TEST_SENDS ============

    def claim_code_test_send(self, send_key: str, email: str) -> bool:
        """Durable exactly-once claim for a code-queued test send. §2.3:
        INSERT OR IGNORE -> ON CONFLICT (send_key) DO NOTHING, targeting
        the primary key."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO code_test_sends (send_key, email) VALUES (%s, %s) "
                "ON CONFLICT (send_key) DO NOTHING",
                (send_key, email))
            return cursor.rowcount == 1

    def has_code_test_send(self, send_key: str) -> bool:
        """Peek whether send_key was already claimed. Does not insert."""
        if not send_key:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM code_test_sends WHERE send_key = %s LIMIT 1",
                (send_key,))
            return cursor.fetchone() is not None

    def release_code_test_send(self, send_key: str) -> bool:
        """Drop a claim so a failed attempt can retry. True if a row went."""
        if not send_key:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM code_test_sends WHERE send_key = %s",
                (send_key,))
            return cursor.rowcount > 0

    # ============ RADAR_RUN_SNAPSHOTS / RADAR_COMPARE_RESULTS ============

    def _deserialize_radar_run_snapshot(self, row: dict) -> dict:
        """Deserialize the digest_json column on a radar_run_snapshots row."""
        snapshot_id = row.get('snapshot_id', '<unknown>')
        val = row.get('digest_json')
        if isinstance(val, str):
            try:
                row['digest_json'] = json.loads(val)
            except (ValueError, TypeError):
                print(f"[radar] bad JSON in digest_json for {snapshot_id}")
                row['digest_json'] = None
        return row

    def add_radar_run_snapshot(self, snapshot_id: str, user_id: str,
                               user_email: str, digest_json) -> str:
        """Insert a per-run structured digest snapshot, then prune so only
        the newest RADAR_SNAPSHOTS_KEEP_PER_USER rows remain for this user.

        §2.21 (new): `ORDER BY created_at DESC, rowid DESC` has no direct
        Postgres equivalent — `rowid` is a SQLite-only implicit column,
        and this table's PK (`snapshot_id`) is a TEXT value, not a
        sequential integer, so there's no substitute column to tiebreak
        on. Dropped the tiebreak entirely rather than force one in;
        Postgres's TIMESTAMP has microsecond precision (vs SQLite's
        CURRENT_TIMESTAMP, second-granularity), which makes true ties far
        rarer here than in SQLite to begin with. This is a
        radar/dev-comparison table (not customer-facing), so the
        practical risk of this divergence is negligible — but the SAME
        pattern recurs ~9 more times in the still-untranslated
        radar-layer tables (observations/obs_links/radar_items), where it
        needs re-evaluating per table: some of those DO have a real
        autoincrement `id` column that can substitute for `rowid`
        directly (see get_radar_compare_results below for that case)."""
        if not isinstance(digest_json, str):
            digest_json = json.dumps(digest_json)
        email_norm = (user_email or '').strip().lower()
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO radar_run_snapshots
                    (snapshot_id, user_id, user_email, digest_json)
                VALUES (%s, %s, %s, %s)
            """, (snapshot_id, user_id, email_norm, digest_json))
            cursor.execute("""
                DELETE FROM radar_run_snapshots
                 WHERE user_id = %s
                   AND snapshot_id NOT IN (
                       SELECT snapshot_id FROM radar_run_snapshots
                        WHERE user_id = %s
                        ORDER BY created_at DESC
                        LIMIT %s)
            """, (user_id, user_id, self.RADAR_SNAPSHOTS_KEEP_PER_USER))
        return snapshot_id

    RADAR_SNAPSHOTS_KEEP_PER_USER = 30

    def get_latest_radar_run_snapshot(self, user_email: str) -> Optional[Dict]:
        """Return the newest radar run snapshot for a user email (digest_json
        deserialised), or None. See add_radar_run_snapshot's §2.21 note —
        no rowid-equivalent tiebreak available for this table."""
        email_norm = (user_email or '').strip().lower()
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM radar_run_snapshots WHERE user_email = %s "
                "ORDER BY created_at DESC LIMIT 1",
                (email_norm,)
            )
            row = cursor.fetchone()
        if row is None:
            return None
        return self._deserialize_radar_run_snapshot(dict(row))

    def add_radar_compare_result(self, run_date: str, user_email: str,
                                 result) -> None:
        """Append one account's daily old-vs-new comparator result."""
        if not isinstance(result, str):
            result = json.dumps(result)
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO radar_compare_results "
                "(run_date, user_email, result_json) VALUES (%s, %s, %s)",
                (run_date, (user_email or '').strip().lower(), result)
            )

    def get_radar_compare_results(self, user_email: str = None,
                                  days: int = 30) -> List[Dict]:
        """Comparator trend rows (newest first), optionally for one email,
        within the last `days` days.

        radar_compare_results HAS a real autoincrement `id` (BIGINT
        GENERATED ALWAYS AS IDENTITY), unlike radar_run_snapshots above —
        so `rowid DESC` substitutes directly and exactly as `id DESC`,
        no divergence here (contrast with §2.21's note)."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            params = [f'-{int(days)} days']
            where = "WHERE created_at >= (NOW() AT TIME ZONE 'UTC') + %s::interval"
            if user_email:
                where += " AND user_email = %s"
                params.append((user_email or '').strip().lower())
            cursor.execute(
                f"SELECT * FROM radar_compare_results {where} "
                "ORDER BY created_at DESC, id DESC",
                params
            )
            rows = cursor.fetchall()
        out = []
        for r in rows:
            row = dict(r)
            try:
                row['result_json'] = json.loads(row.get('result_json') or 'null')
            except (ValueError, TypeError):
                print(f"[radar-compare] bad JSON in result_json row {row.get('id')}")
                row['result_json'] = None
            out.append(row)
        return out


    def gate_day_stats(self, day_iso: str = None) -> Dict:
        """§2.4 catalog: date(col) = ? -> col::date = %s::date (same
        pattern as gate_alert_sent_today's date(created_at) = date('now')
        translation, here comparing to a bound day string instead of
        'now')."""
        if not day_iso:
            day_iso = (datetime.utcnow() - timedelta(days=1)).strftime('%Y-%m-%d')
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM digest_history "
                "WHERE sent_at::date = %s::date", (day_iso,))
            sent = cursor.fetchone()[0]
            cursor.execute(
                "SELECT COUNT(*) FROM held_digests "
                "WHERE status = 'alerted' AND created_at::date = %s::date",
                (day_iso,))
            alerted = cursor.fetchone()[0]
            cursor.execute(
                "SELECT COUNT(*) FROM held_digests "
                "WHERE status NOT IN ('alerted', 'pause_alert') "
                "  AND created_at::date = %s::date", (day_iso,))
            held = cursor.fetchone()[0]
            cursor.execute(
                "SELECT COUNT(*) FROM held_digests "
                "WHERE status IN ('released', 'released_auto') "
                "  AND released_at::date = %s::date", (day_iso,))
            released = cursor.fetchone()[0]
        return {'sent': int(sent), 'alerted': int(alerted),
                'held': int(held), 'released': int(released)}

    # ============ DIGEST_QUALITY_EVENTS / EDITOR_ACTIONS ============

    def log_quality_event(self, user_id: str = None, kind: str = '',
                          detail: str = None, severity: str = None,
                          user_email: str = None) -> None:
        """Append one pre-send quality event. Fail-soft: a logging failure
        must never affect a send."""
        if not kind:
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO digest_quality_events "
                    "(user_id, user_email, kind, detail, severity) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (user_id, user_email, kind, detail, severity))
        except Exception as e:
            print(f"[quality-events] log skipped (non-fatal): {e}")

    # ============ SCHOOL CALENDARS (Digest 2.0 spine) ============

    def upsert_school_calendar(self, school_key: str, school_name: str = '',
                               feed_url: str = '', source: str = 'manual',
                               status: str = 'active', source_url: str = '',
                               user_id: str = None,
                               registry_version=None) -> int:
        """Insert or update one school-scoped calendar. Returns id.

        Ported 2026-09-19 (Postgres-twin restore session) from the
        SQLite twin's `d58b542d` ("Add independent school calendar source
        URLs", 2026-09-18 -- landed the day after #433 deleted this file).
        See database.py's docstring for the full source_url rationale;
        this is a straight %s-placeholder translation, same CASE/COALESCE
        shape."""
        import school_calendar as _sc
        user_id = str(user_id or '').strip()
        if not user_id:
            raise ValueError('a school calendar can only be saved for one account')
        verified_source_url = _sc.valid_published_source_url(source_url)
        try:
            stored_version = (None if registry_version in (None, '')
                              else int(registry_version))
        except (TypeError, ValueError):
            stored_version = None
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT id, feed_url FROM school_calendars "
                "WHERE user_id = %s AND school_key = %s",
                (user_id, school_key,))
            row = cursor.fetchone()
            if row:
                cal_id = int(row['id'])
                incoming_feed_url = str(feed_url or '').strip()
                existing_feed_url = str(row['feed_url'] or '').strip()
                clear_stale_source_url = bool(
                    incoming_feed_url
                    and incoming_feed_url != existing_feed_url
                    and not verified_source_url)
                cursor.execute(
                    """UPDATE school_calendars
                          SET school_name = COALESCE(NULLIF(%s, ''), school_name),
                              feed_url = CASE WHEN %s != '' THEN %s ELSE feed_url END,
                              source_url = CASE
                                  WHEN %s != '' THEN %s
                                  WHEN %s THEN ''
                                  ELSE source_url
                              END,
                              source = COALESCE(NULLIF(%s, ''), source),
                              status = COALESCE(NULLIF(%s, ''), status),
                              registry_version = COALESCE(%s, registry_version)
                        WHERE id = %s""",
                    (school_name or '', incoming_feed_url, incoming_feed_url,
                     verified_source_url, verified_source_url,
                     clear_stale_source_url,
                     source or '', status or '', stored_version, cal_id))
                return cal_id
            cursor.execute(
                """INSERT INTO school_calendars
                       (user_id, school_key, school_name, feed_url, source_url,
                        source, status, registry_version)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                   RETURNING id""",
                (user_id, school_key, school_name or school_key, feed_url or '',
                 verified_source_url, source or 'manual', status or 'active',
                 stored_version))
            return int(cursor.fetchone()['id'])

    def get_school_calendar_by_key(self, school_key: str, user_id: str = None):
        """One account's calendar. No user id means no row."""
        user_id = str(user_id or '').strip()
        if not user_id or not (school_key or '').strip():
            return None
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM school_calendars "
                "WHERE user_id = %s AND school_key = %s",
                (user_id, school_key))
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_school_calendar(self, calendar_id: int):
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM school_calendars WHERE id = %s",
                (calendar_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def list_school_calendars(self, user_id: str = None):
        """Calendars for one account. Without an account, return nothing."""
        user_id = str(user_id or '').strip()
        if not user_id:
            return []
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM school_calendars WHERE user_id = %s "
                "ORDER BY school_name",
                (user_id,))
            return [dict(r) for r in cursor.fetchall()]

    def list_user_ids(self):
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id FROM users ORDER BY id")
            return [row[0] for row in cursor.fetchall()]

    def user_ids_for_exact_school(self, school: str):
        school = (school or '').strip()
        if not school:
            return []
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT DISTINCT c.user_id
                     FROM children c
                     JOIN users u ON u.id = c.user_id
                    WHERE TRIM(c.school) = %s
                      AND u.is_active = 1
                    ORDER BY c.user_id""",
                (school,))
            return [row[0] for row in cursor.fetchall()]

    def rekey_school_calendar(self, calendar_id: int, new_key: str,
                              user_id: str = None) -> bool:
        """Rename school_key inside one account."""
        new_key = (new_key or '').strip()
        user_id = str(user_id or '').strip()
        if not new_key or not calendar_id or not user_id:
            return False
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT id, user_id FROM school_calendars WHERE id = %s",
                (calendar_id,))
            current = cursor.fetchone()
            if not current or str(current['user_id'] or '') != user_id:
                return False
            cursor.execute(
                "SELECT id FROM school_calendars WHERE user_id = %s AND school_key = %s",
                (user_id, new_key))
            row = cursor.fetchone()
            if row and int(row['id']) != int(calendar_id):
                return False
            cursor.execute(
                "UPDATE school_calendars SET school_key = %s "
                "WHERE id = %s AND user_id = %s",
                (new_key, calendar_id, user_id))
            return cursor.rowcount > 0

    def touch_school_calendar(self, calendar_id: int, status: str = None,
                              last_error: str = None, fetched: bool = False):
        sets = []
        args = []
        if status is not None:
            sets.append('status = %s')
            args.append(status)
        if last_error is not None:
            sets.append('last_error = %s')
            args.append(last_error)
        if fetched:
            sets.append("last_fetched_at = NOW()")
        if not sets:
            return
        args.append(calendar_id)
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE school_calendars SET " + ', '.join(sets) + " WHERE id = %s",
                args)

    def replace_school_calendar_events(self, calendar_id: int, events,
                                       merge: bool = True) -> int:
        events = list(events or [])
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT user_id FROM school_calendars WHERE id = %s",
                (calendar_id,))
            owner = cursor.fetchone()
            owner_id = str(owner['user_id'] or '').strip() if owner else ''
            if not owner_id:
                return 0
            if not merge:
                cursor.execute(
                    "DELETE FROM school_calendar_events WHERE calendar_id = %s "
                    "AND user_id = %s",
                    (calendar_id, owner_id))
            n = 0
            for ev in events:
                date = (ev.get('date') or '')[:10]
                title = (ev.get('title') or '').strip()
                if not date or not title:
                    continue
                origin = (ev.get('event_origin') or '').strip().lower()[:40]
                own_fetch = 1 if origin == 'fetched' else 0
                cursor.execute(
                    """INSERT INTO school_calendar_events
                           (user_id, calendar_id, date, end_date, title, kind,
                            raw_uid, event_origin, own_fetch)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (calendar_id, date, title) DO UPDATE SET
                           end_date = EXCLUDED.end_date,
                           kind = EXCLUDED.kind,
                           raw_uid = CASE
                               WHEN EXCLUDED.raw_uid <> '' THEN EXCLUDED.raw_uid
                               ELSE school_calendar_events.raw_uid
                           END,
                           event_origin = CASE
                               WHEN EXCLUDED.event_origin = 'fetched'
                                 OR school_calendar_events.event_origin = 'fetched'
                                 THEN 'fetched'
                               WHEN EXCLUDED.event_origin IN
                                    ('upload', 'user_upload', 'manual', 'added')
                                 THEN EXCLUDED.event_origin
                               WHEN school_calendar_events.event_origin IN
                                    ('upload', 'user_upload', 'manual', 'added')
                                 THEN school_calendar_events.event_origin
                               WHEN EXCLUDED.event_origin <> ''
                                 THEN EXCLUDED.event_origin
                               ELSE school_calendar_events.event_origin
                           END,
                           own_fetch = CASE
                               WHEN EXCLUDED.event_origin = 'copied' THEN 0
                               WHEN EXCLUDED.own_fetch = 1
                                 OR school_calendar_events.own_fetch = 1
                                 OR EXCLUDED.event_origin = 'fetched'
                                 OR school_calendar_events.event_origin = 'fetched'
                                 THEN 1
                               ELSE COALESCE(school_calendar_events.own_fetch, 0)
                           END,
                           user_id = EXCLUDED.user_id""",
                    (owner_id, calendar_id, date, ev.get('end_date') or None, title,
                     ev.get('kind') or 'event', (ev.get('raw_uid') or '')[:200],
                     origin, own_fetch))
                n += 1
            return n

    def get_school_calendar_events(self, calendar_id: int, start: str = None,
                                   end: str = None, kinds=None):
        q = "SELECT * FROM school_calendar_events WHERE calendar_id = %s"
        args = [calendar_id]
        if start:
            q += " AND (date >= %s OR (end_date IS NOT NULL AND end_date >= %s))"
            args.extend([start, start])
        if end:
            q += " AND date <= %s"
            args.append(end)
        if kinds:
            q += " AND kind IN (%s)" % ','.join(['%s'] * len(list(kinds)))
            args.extend(list(kinds))
        q += " ORDER BY date, title"
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(q, args)
            return [dict(r) for r in cursor.fetchall()]

    def list_school_calendars_for_user(self, user_id: str):
        import school_calendar as _sc
        return _sc.calendars_for_user(self, user_id)

    def _school_keys_for_user(self, user_id: str):
        children = self.get_user_children(user_id) or []
        keys = []
        seen = set()
        try:
            import school_calendar as _sc
        except Exception:
            _sc = None
        stored = None
        if _sc:
            try:
                stored = self.list_school_calendars(user_id) or []
            except Exception:
                stored = []
        for c in children:
            raw = (c.get('school') or '').strip()
            if not raw:
                continue
            if _sc:
                for key in _sc.roster_calendar_keys(
                        raw, stored_calendars=stored):
                    if key and key not in seen:
                        seen.add(key)
                        keys.append(key)
            else:
                key = raw.lower()
                if key and key not in seen:
                    seen.add(key)
                    keys.append(key)
        return keys

    def get_school_calendar_events_for_user(self, user_id: str, start: str = None,
                                            end: str = None, kinds=None):
        import school_calendar as _sc
        cals = self.list_school_calendars_for_user(user_id)
        out = []
        for cal in cals:
            rows = self.get_school_calendar_events(
                cal['id'], start=start, end=end, kinds=kinds)
            for r in rows:
                r = dict(r)
                r['school_key'] = cal.get('school_key')
                r['school_name'] = cal.get('school_name')
                r['calendar_fetched'] = _sc.calendar_was_fetched(cal)
                r['calendar_source'] = cal.get('source') or ''
                # One resolver for both engines (the verified source_url
                # column, then the feed / source fallbacks).
                r['source_url'] = _sc.published_source_url(cal, r)
                out.append(r)
        out.sort(key=lambda r: ((r.get('date') or ''), r.get('title') or ''))
        return out

    def school_calendar_coverage(self):
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("""
                SELECT TRIM(c.school) AS school,
                       COUNT(DISTINCT c.user_id) AS family_count
                  FROM children c
                  JOIN users u ON u.id = c.user_id
                 WHERE TRIM(COALESCE(c.school, '')) != ''
                   AND u.is_active = 1
                 GROUP BY TRIM(c.school)
                 ORDER BY family_count DESC, school
            """)
            rows = cursor.fetchall()
        grouped = [{'school': r['school'],
                    'family_count': int(r['family_count'] or 0)} for r in rows]
        try:
            import school_calendar as _sc
            return _sc.decorate_coverage_rows(self, grouped)
        except Exception:
            return grouped

    def list_user_ids_for_school(self, school_key_val: str):
        raw_want = (school_key_val or '').strip()
        if not raw_want:
            return []
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("""
                SELECT DISTINCT c.user_id, TRIM(c.school) AS school
                  FROM children c
                  JOIN users u ON u.id = c.user_id
                 WHERE TRIM(COALESCE(c.school, '')) != ''
                   AND u.is_active = 1
            """)
            rows = cursor.fetchall()
        try:
            import school_calendar as _sc
        except Exception:
            return []
        want = _sc.school_key(raw_want)
        if not want:
            return []
        out, seen = [], set()
        for r in rows:
            if _sc.school_key(r['school']) != want:
                continue
            uid = r['user_id']
            if uid not in seen:
                seen.add(uid)
                out.append(uid)
        return out

    def insert_school_calendar_changes(self, calendar_id: int, changes) -> int:
        n = 0
        with self._connection() as conn:
            cursor = conn.cursor()
            for ch in changes or []:
                kind = (ch.get('change') or '').strip()
                if kind not in ('added', 'removed', 'moved'):
                    continue
                date = (ch.get('date') or '')[:10] or None
                old_date = (ch.get('old_date') or '')[:10] or None
                title = (ch.get('title') or '').strip()
                cursor.execute(
                    """SELECT id FROM school_calendar_changes
                        WHERE calendar_id = %s AND change = %s
                          AND COALESCE(date,'') = COALESCE(%s, '')
                          AND COALESCE(old_date,'') = COALESCE(%s, '')
                          AND COALESCE(title,'') = COALESCE(%s, '')
                          AND reported_at IS NULL
                        LIMIT 1""",
                    (calendar_id, kind, date, old_date, title))
                if cursor.fetchone():
                    continue
                cursor.execute(
                    "SELECT user_id FROM school_calendars WHERE id = %s",
                    (calendar_id,))
                owner = cursor.fetchone()
                owner_id = (owner[0] if owner else '') or ''
                if not str(owner_id).strip():
                    continue
                cursor.execute(
                    """INSERT INTO school_calendar_changes
                           (user_id, calendar_id, date, old_date, title, change)
                       VALUES (%s, %s, %s, %s, %s, %s)""",
                    (owner_id, calendar_id, date, old_date, title, kind))
                n += 1
        return n

    def list_unreported_school_calendar_changes(self, calendar_id: int):
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT * FROM school_calendar_changes
                    WHERE calendar_id = %s AND reported_at IS NULL
                    ORDER BY detected_at, id""",
                (calendar_id,))
            return [dict(r) for r in cursor.fetchall()]

    def mark_school_calendar_changes_reported(self, ids):
        ids = [int(i) for i in (ids or []) if i is not None]
        if not ids:
            return
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE school_calendar_changes SET reported_at = NOW() "
                "WHERE id IN (%s)" % ','.join(['%s'] * len(ids)),
                ids)

    def school_calendar_announced(self, user_id: str, calendar_id: int) -> bool:
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT 1 FROM school_calendar_announcements
                    WHERE user_id = %s AND calendar_id = %s""",
                (user_id, calendar_id))
            return bool(cursor.fetchone())

    def stamp_school_calendar_announcement(self, user_id: str, calendar_id: int):
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO school_calendar_announcements
                       (user_id, calendar_id) VALUES (%s, %s)
                   ON CONFLICT (user_id, calendar_id) DO NOTHING""",
                (user_id, calendar_id))

    def clear_school_calendar_announcements(self, calendar_id: int):
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM school_calendar_announcements WHERE calendar_id = %s",
                (calendar_id,))

    def log_editor_action(self, user_id: str = None, user_email: str = None,
                          digest_history_id: int = None, item_kind: str = None,
                          item_id: str = None, action: str = '',
                          from_value: str = None, to_value: str = None,
                          reason_class: str = None) -> None:
        """Append one DURABLE digest-editor audit row. Audit only — never
        read back into any routing/learning decision. Fail-soft."""
        if not action:
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO editor_actions "
                    "(user_id, user_email, digest_history_id, item_kind, "
                    " item_id, action, from_value, to_value, reason_class) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (user_id, user_email, digest_history_id, item_kind,
                     item_id, action, from_value, to_value, reason_class))
        except Exception as e:
            print(f"[editor-actions] log skipped (non-fatal): {e}")

    def quality_events_summary(self, start_iso: str, end_iso: str) -> Dict:
        """Aggregate quality events in [start_iso, end_iso) (UTC days) for
        the daily 'digest health' section.

        §2.4 catalog: date(created_at) >= ? / < ? -> created_at::date
        >= %s::date / < %s::date (start_iso/end_iso are plain
        'YYYY-MM-DD' strings, not computed expressions)."""
        out = {'auto_fixed': 0, 'hidden': 0, 'flagged': 0, 'held': 0,
               'sent': 0, 'flagged_by_type': {}, 'auto_fixed_by_type': {}}
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT kind, detail, COUNT(*) FROM digest_quality_events "
                    "WHERE created_at::date >= %s::date AND created_at::date < %s::date "
                    "GROUP BY kind, detail",
                    (start_iso, end_iso))
                rows = cursor.fetchall()
            for kind, detail, n in rows:
                n = int(n)
                if kind in out and isinstance(out[kind], int):
                    out[kind] += n
                if kind == 'flagged' and detail:
                    out['flagged_by_type'][detail] = \
                        out['flagged_by_type'].get(detail, 0) + n
                if kind == 'auto_fixed' and detail:
                    out['auto_fixed_by_type'][detail] = \
                        out['auto_fixed_by_type'].get(detail, 0) + n
        except Exception as e:
            print(f"[quality-events] summary skipped (non-fatal): {e}")
        return out

    def render_contract_events_last_24h(self) -> Dict:
        """Count RENDER CONTRACT shadow findings logged in the last 24
        hours. Fail-soft to a zeroed dict."""
        out = {'count': 0, 'rules': {}}
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT detail FROM digest_quality_events "
                    "WHERE kind = 'render_contract' "
                    "AND created_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-24 hours'"
                )
                rows = cursor.fetchall()
            out['count'] = len(rows)
            for (detail,) in rows:
                if not detail:
                    continue
                try:
                    payload = json.loads(detail)
                except (ValueError, TypeError):
                    continue
                for rule in (payload.get('rules') or []):
                    out['rules'][rule] = out['rules'].get(rule, 0) + 1
        except Exception as e:
            print(f"[render-contract] 24h count skipped (non-fatal): {e}")
        return out

    def date_conflict_events_last_24h(self) -> Dict:
        """Count DATE RECONCILE conflicts logged in the last 24 hours.
        Fail-soft to a zeroed dict."""
        out = {'count': 0, 'recency': 0, 'flag_only': 0}
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT detail FROM digest_quality_events "
                    "WHERE kind = 'date_conflict' "
                    "AND created_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-24 hours'"
                )
                rows = cursor.fetchall()
            out['count'] = len(rows)
            for (detail,) in rows:
                decided = ''
                if detail:
                    try:
                        decided = (json.loads(detail) or {}).get('decided_by', '')
                    except (ValueError, TypeError):
                        decided = ''
                if decided == 'flag_only':
                    out['flag_only'] += 1
                else:
                    out['recency'] += 1
        except Exception as e:
            print(f"[date-conflict] 24h count skipped (non-fatal): {e}")
        return out

    # ============ QA_FINDINGS ============

    def record_qa_findings(self, run_date: str, findings: List[Dict]) -> int:
        """Persist a batch of daily Digest Spot-Check QA findings.
        Fail-soft: additive telemetry must never affect a QA run's send
        outcome.

        conn.executemany() (a sqlite3-specific Connection convenience
        method) becomes cursor.executemany() — psycopg2 only exposes
        executemany on the cursor, not the connection."""
        rows = list(findings or [])
        if not rows:
            return 0
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.executemany(
                    "INSERT INTO qa_findings "
                    "(run_date, user_email, bucket, severity, check_id, "
                    " message, digest_date) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    [(run_date, f.get('user_email'), f.get('bucket'),
                      f.get('severity'), f.get('check_id'), f.get('message'),
                      f.get('digest_date')) for f in rows])
            return len(rows)
        except Exception as e:
            print(f"[qa-findings] record skipped (non-fatal): {e}")
            return 0

    def get_qa_findings(self, run_date: str) -> List[Dict]:
        """Return all persisted QA findings for a run_date, severity-first
        then user. Read-only."""
        order = ("CASE severity WHEN 'catastrophic' THEN 0 WHEN 'high' THEN 1 "
                 "WHEN 'major' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 "
                 "ELSE 2 END")
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    f"SELECT id, run_date, user_email, bucket, severity, "
                    f"check_id, message, digest_date, created_at "
                    f"FROM qa_findings WHERE run_date = %s "
                    f"ORDER BY {order}, user_email",
                    (run_date,))
                rows = cursor.fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            print(f"[qa-findings] read skipped (non-fatal): {e}")
            return []

    def get_recent_qa_findings(self, hours: int = 30) -> List[Dict]:
        """Return QA findings persisted within the last `hours`, newest
        first then severity. Fail-soft to []."""
        order = ("CASE severity WHEN 'catastrophic' THEN 0 WHEN 'high' THEN 1 "
                 "WHEN 'major' THEN 1 WHEN 'medium' THEN 2 WHEN 'low' THEN 3 "
                 "ELSE 2 END")
        try:
            cutoff = f"-{int(hours)} hours"
        except (TypeError, ValueError):
            cutoff = "-30 hours"
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    f"SELECT id, run_date, user_email, bucket, severity, "
                    f"check_id, message, digest_date, created_at "
                    f"FROM qa_findings "
                    f"WHERE created_at >= (NOW() AT TIME ZONE 'UTC') + %s::interval "
                    f"ORDER BY created_at DESC, {order}, user_email",
                    (cutoff,))
                rows = cursor.fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            print(f"[qa-findings] recent read skipped (non-fatal): {e}")
            return []

    # -- Finding fingerprints (repeat-offender loop closure) --

    def record_finding_sighting(self, fingerprint: str, user_email: str = None,
                                text: str = None, digest_date: str = None,
                                run_date: str = None) -> bool:
        """Stamp that a fingerprinted finding was seen in TODAY's report. At
        most one sighting per fingerprint per UTC day. Fail-soft."""
        fp = (fingerprint or '').strip()
        if not fp:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT 1 FROM digest_quality_events "
                    "WHERE kind = 'finding_seen' "
                    "AND created_at::date = (NOW() AT TIME ZONE 'UTC')::date "
                    "AND detail LIKE %s LIMIT 1",
                    (f'%"fp":{json.dumps(fp)},%',))
                dup = cursor.fetchone()
                if dup:
                    return False
                detail = json.dumps({
                    'fp': fp,
                    'text': (text or '')[:500],
                    'digest_date': digest_date or '',
                    'run_date': run_date or '',
                }, default=str, separators=(',', ':'))[:2000]
                cursor.execute(
                    "INSERT INTO digest_quality_events "
                    "(user_email, kind, detail, severity) "
                    "VALUES (%s, 'finding_seen', %s, 'info')",
                    (user_email, detail))
            return True
        except Exception as e:
            print(f"[finding-fingerprint] sighting record skipped: {e}")
            return False

    def get_finding_sighting_history(self, fingerprints=None,
                                     lookback_days: int = 45) -> Dict:
        """For each fingerprint, its sighting history within the lookback
        window. Read-only; fail-soft to {}."""
        try:
            want = None
            if fingerprints is not None:
                want = {(f or '').strip() for f in fingerprints if (f or '').strip()}
                if not want:
                    return {}
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT detail, created_at::date AS d "
                    "FROM digest_quality_events "
                    "WHERE kind = 'finding_seen' "
                    "AND created_at >= (NOW() AT TIME ZONE 'UTC') + %s::interval",
                    (f'-{int(lookback_days)} days',))
                rows = cursor.fetchall()
            hist = {}
            for detail, d in rows:
                if not detail:
                    continue
                try:
                    payload = json.loads(detail) or {}
                except (ValueError, TypeError):
                    continue
                fp = (payload.get('fp') or '').strip()
                if not fp or (want is not None and fp not in want):
                    continue
                rec = hist.setdefault(fp, {'days_set': set(), 'text': ''})
                if d:
                    rec['days_set'].add(str(d))
                if not rec['text'] and payload.get('text'):
                    rec['text'] = payload['text']
            out = {}
            for fp, rec in hist.items():
                days = sorted(rec['days_set'])
                if not days:
                    continue
                out[fp] = {
                    'first_seen': days[0],
                    'last_seen': days[-1],
                    'days': len(days),
                    'text': rec.get('text', ''),
                }
            return out
        except Exception as e:
            print(f"[finding-fingerprint] history read skipped: {e}")
            return {}

    # -- Coverage acknowledgements (2026-08-26) --

    COVERAGE_ACK_TTL_DAYS = 120

    def record_coverage_ack(self, user_email: str, kid_name: str,
                            activity: str, reason: str = None,
                            days_checked: int = None) -> bool:
        """Stamp "we looked in the inbox and there is nothing about this".
        Fail-soft. SQLite twin: database.Database.record_coverage_ack."""
        try:
            from digest_qa_checks import coverage_ack_key
            key = coverage_ack_key(user_email, kid_name, activity)
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[coverage-ack] key build skipped: {e}")
            return False
        if not key:
            return False
        try:
            detail = json.dumps({
                'key': key,
                'kid': (kid_name or '')[:120],
                'activity': (activity or '')[:200],
                'reason': (reason or '')[:300],
                'days_checked': int(days_checked or 0),
            }, default=str, separators=(',', ':'))[:2000]
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO digest_quality_events "
                    "(user_email, kind, detail, severity) "
                    "VALUES (%s, 'coverage_ack', %s, 'info')",
                    (user_email, detail))
            return True
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[coverage-ack] record skipped: {e}")
            return False

    def get_coverage_acks(self, lookback_days: int = None) -> Dict:
        """{coverage_ack_key: {'acked_on','reason'}} inside the TTL.
        Read-only; fail-soft to {}."""
        days = int(lookback_days or self.COVERAGE_ACK_TTL_DAYS)
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT detail, created_at::date AS d "
                    "FROM digest_quality_events "
                    "WHERE kind = 'coverage_ack' "
                    "AND created_at >= (NOW() AT TIME ZONE 'UTC') + %s::interval",
                    (f'-{days} days',))
                rows = cursor.fetchall()
            out = {}
            for detail, d in rows:
                try:
                    payload = json.loads(detail or '') or {}
                except (ValueError, TypeError):
                    continue
                key = (payload.get('key') or '').strip()
                if not key:
                    continue
                prev = out.get(key)
                if prev and str(prev.get('acked_on') or '') >= str(d or ''):
                    continue
                out[key] = {'acked_on': str(d) if d else '',
                            'reason': payload.get('reason') or ''}
            return out
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[coverage-ack] read skipped: {e}")
            return {}

    def finding_fix_signals_since(self, lookback_days: int = 45) -> List[Dict]:
        """Return positive 'this got worked on' signals per user in the
        window. Read-only; fail-soft to [].

        The dynamic `IN (?, ?, ?)` placeholder building for the fixed
        3-tuple of kinds becomes `= ANY(%s)` — same simplification used
        throughout this project (forget_processed_email_ids,
        expire_stale_digest_jobs, household_is_onboarded)."""
        kinds = ('admin_edit', 'deep_rescan_outcome', 'auto_fixed')
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT user_email, kind, created_at "
                    "FROM digest_quality_events "
                    "WHERE kind = ANY(%s) "
                    "AND created_at >= (NOW() AT TIME ZONE 'UTC') + %s::interval "
                    "AND user_email IS NOT NULL AND user_email != '' "
                    "ORDER BY created_at DESC",
                    (list(kinds), f'-{int(lookback_days)} days'))
                rows = cursor.fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            print(f"[finding-fingerprint] fix-signal read skipped: {e}")
            return []


    # ============ RADAR_ITEMS / OBSERVATIONS / OBS_LINKS ============
    # §2.21 applies to every ORDER BY in this section: all three tables'
    # PKs (item_id, obs_id, link_id) are TEXT, not sequential integers —
    # no rowid substitute exists for any of them, so every
    # `created_at DESC, rowid DESC` becomes `created_at DESC` alone.

    def _deserialize_radar_item(self, row: dict) -> dict:
        """Deserialize JSON columns on a radar_items row."""
        item_id = row.get('item_id', '<unknown>')
        for col in ('kids', 'facets', 'change_log'):
            val = row.get(col)
            if isinstance(val, str):
                try:
                    row[col] = json.loads(val)
                except (ValueError, TypeError):
                    print(f"[radar] bad JSON in {col} for {item_id}")
                    row[col] = None
        row.setdefault('description', None)
        row.setdefault('change_log', None)
        row.setdefault('org', None)
        return row

    def add_radar_item(self, item_id: str, user_id: str, kind: str, title: str,
                       household_id: str = None, date: str = None, time: str = None,
                       end_date: str = None, kids: list = None, facets: list = None,
                       status: str = 'active', status_reason: str = None,
                       category: str = None, description: str = None,
                       org: str = None) -> str:
        """Insert a new radar item. Returns item_id."""
        kids_json = json.dumps(kids) if kids is not None else None
        facets_json = json.dumps(facets) if facets is not None else None
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO radar_items
                    (item_id, household_id, user_id, kind, title, date, time,
                     end_date, kids, facets, status, status_reason, category,
                     description, org)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (item_id, household_id, user_id, kind, title, date, time,
                  end_date, kids_json, facets_json, status, status_reason,
                  category, description, org))
        return item_id

    def get_radar_item(self, item_id: str) -> Optional[Dict]:
        """Return a single radar_item by id, or None if not found."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM radar_items WHERE item_id = %s", (item_id,)
            )
            row = cursor.fetchone()
        if row is None:
            return None
        return self._deserialize_radar_item(dict(row))

    def get_radar_items_for_user(self, user_id: str,
                                 status: str = None) -> List[Dict]:
        """Return radar_items for a user, optionally filtered by status."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            if status is not None:
                cursor.execute(
                    "SELECT * FROM radar_items WHERE user_id = %s AND status = %s "
                    "ORDER BY created_at DESC",
                    (user_id, status)
                )
            else:
                cursor.execute(
                    "SELECT * FROM radar_items WHERE user_id = %s "
                    "ORDER BY created_at DESC",
                    (user_id,)
                )
            rows = cursor.fetchall()
        return [self._deserialize_radar_item(dict(r)) for r in rows]

    def update_radar_item_status(self, item_id: str, status: str,
                                 reason: str = None) -> None:
        """Update the status (and optional reason) of a radar item, bumping
        updated_at."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE radar_items
                      SET status = %s, status_reason = %s,
                          updated_at = CURRENT_TIMESTAMP
                    WHERE item_id = %s""",
                (status, reason, item_id)
            )

    def update_radar_item_fields(self, item_id: str, title: str = None,
                                 date: str = None, time: str = None,
                                 end_date: str = None, kids: list = None,
                                 facets: list = None, kind: str = None,
                                 description: str = None, org: str = None,
                                 change_log_entries: list = None) -> None:
        """Update mutable fields on a radar item. Only non-None arguments
        are applied. change_log_entries is APPENDED to the existing
        change_log (read-modify-write under the same connection), never
        overwritten."""
        updates = {}
        if title is not None:
            updates['title'] = title
        if date is not None:
            updates['date'] = date
        if time is not None:
            updates['time'] = time
        if end_date is not None:
            updates['end_date'] = end_date
        if kind is not None:
            updates['kind'] = kind
        if description is not None:
            updates['description'] = description
        if org is not None:
            updates['org'] = org
        if kids is not None:
            updates['kids'] = json.dumps(kids)
        if facets is not None:
            updates['facets'] = json.dumps(facets)
        if not updates and not change_log_entries:
            return
        with self._connection() as conn:
            cursor = conn.cursor()
            if change_log_entries:
                cursor.execute(
                    "SELECT change_log FROM radar_items WHERE item_id = %s",
                    (item_id,)
                )
                row = cursor.fetchone()
                existing = []
                if row and row[0]:
                    try:
                        existing = json.loads(row[0]) or []
                    except (ValueError, TypeError):
                        existing = []
                if not isinstance(existing, list):
                    existing = []
                existing.extend(change_log_entries)
                updates['change_log'] = json.dumps(existing)
            set_clause = ', '.join(f"{k} = %s" for k in updates)
            values = list(updates.values()) + [item_id]
            cursor.execute(
                f"UPDATE radar_items SET {set_clause}, updated_at = CURRENT_TIMESTAMP "
                f"WHERE item_id = %s",
                values
            )

    # ---- observations ----

    def _deserialize_observation(self, row: dict) -> dict:
        """Deserialize JSON columns on an observations row."""
        obs_id = row.get('obs_id', '<unknown>')
        for col in ('extracted', 'spans'):
            val = row.get(col)
            if isinstance(val, str):
                try:
                    row[col] = json.loads(val)
                except (ValueError, TypeError):
                    print(f"[radar] bad JSON in {col} for {obs_id}")
                    row[col] = None
        return row

    def add_observation(self, obs_id: str, user_id: str, source_email_id: str,
                        doc_ref: str, extracted, spans,
                        parse_version: int) -> str:
        """Insert an immutable observation record. Returns obs_id."""
        extracted_json = json.dumps(extracted) if extracted is not None else None
        spans_json = json.dumps(spans) if spans is not None else None
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO observations
                    (obs_id, user_id, source_email_id, doc_ref, extracted, spans, parse_version)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (obs_id, user_id, source_email_id, doc_ref,
                  extracted_json, spans_json, parse_version))
        return obs_id

    def get_observations_for_user(self, user_id: str) -> List[Dict]:
        """Return all observations for a user, newest first."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM observations WHERE user_id = %s ORDER BY created_at DESC",
                (user_id,)
            )
            rows = cursor.fetchall()
        return [self._deserialize_observation(dict(r)) for r in rows]

    # ---- obs_links ----

    def add_obs_link(self, link_id: str, obs_id: str, item_id: str,
                     decision: str, confidence: float = None,
                     decided_by: str = None, guard_verdict: str = None) -> str:
        """Insert an obs -> item link record. Returns link_id."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO obs_links
                    (link_id, obs_id, item_id, decision, confidence, decided_by, guard_verdict)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, (link_id, obs_id, item_id, decision, confidence, decided_by, guard_verdict))
        return link_id

    def get_obs_links_for_item(self, item_id: str) -> List[Dict]:
        """Return all obs_links for a given radar item, newest first."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM obs_links WHERE item_id = %s ORDER BY created_at DESC",
                (item_id,)
            )
            rows = cursor.fetchall()
        return [dict(r) for r in rows]

    def get_source_ids_for_radar_items(self, item_ids) -> Dict[str, set]:
        """item_id -> set of source_email_ids of the observations linked to
        that radar item (via obs_links).

        The chunked `IN (?, ?, ...)` (400-id batches, working around
        SQLite's bound-variable limit) becomes a single `= ANY(%s)` query
        over the full id list — same simplification used throughout this
        project; Postgres has no per-statement placeholder-count limit
        here since the whole list travels as one array parameter."""
        out: Dict[str, set] = {}
        ids = [str(i) for i in (item_ids or []) if i]
        if not ids:
            return out
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT l.item_id, o.source_email_id
                      FROM obs_links l
                      JOIN observations o ON o.obs_id = l.obs_id
                     WHERE l.item_id = ANY(%s)
                       AND o.source_email_id IS NOT NULL
                       AND o.source_email_id != ''""",
                (ids,),
            )
            rows = cursor.fetchall()
        for r in rows:
            out.setdefault(r['item_id'], set()).add(r['source_email_id'])
        return out


    # ============ LEGACY STATUS MIRROR (pending_events/action_items read) ============

    def get_legacy_rows_for_source_email(self, user_id: str,
                                         source_email_id: str) -> List[Dict]:
        """Read-only view of the legacy rows (pending_events + action_items)
        tied to one source email, with a single 'retired' flag. Used by
        radar_resolver to mirror verbs onto radar items during the
        side-by-side period."""
        out: List[Dict] = []
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT title,
                          (dismissed_at IS NOT NULL OR hidden_at IS NOT NULL)
                              AS retired
                     FROM pending_events
                    WHERE user_id = %s AND source_email_id = %s""",
                (user_id, source_email_id)
            )
            rows = cursor.fetchall()
            for r in rows:
                out.append({'table': 'pending_events', 'title': r['title'],
                            'retired': bool(r['retired'])})
            cursor.execute(
                """SELECT task AS title,
                          (dismissed_at IS NOT NULL OR hidden_at IS NOT NULL
                           OR done = 1) AS retired
                     FROM action_items
                    WHERE user_id = %s AND source_email_id = %s""",
                (user_id, source_email_id)
            )
            rows = cursor.fetchall()
            for r in rows:
                out.append({'table': 'action_items', 'title': r['title'],
                            'retired': bool(r['retired'])})
        return out

    # ============ CAPTURE_LOG ============
    # §2.21 applies here too: capture_log's PK (log_id) is TEXT, not a
    # sequential integer — every `ORDER BY created_at DESC, rowid DESC`
    # becomes `ORDER BY created_at DESC` alone, same as radar_run_snapshots/
    # radar_items/observations/obs_links before it.

    CAPTURE_LOG_KEEP_PER_USER = 3000

    def _prune_capture_log(self, conn, user_id: str) -> None:
        """Delete all but the newest CAPTURE_LOG_KEEP_PER_USER rows for a
        user. Caller supplies an open connection so this runs in the same
        transaction as the insert."""
        cursor = conn.cursor()
        cursor.execute("""
            DELETE FROM capture_log
             WHERE user_id = %s
               AND log_id NOT IN (
                   SELECT log_id FROM capture_log
                    WHERE user_id = %s
                    ORDER BY created_at DESC
                    LIMIT %s)
        """, (user_id, user_id, self.CAPTURE_LOG_KEEP_PER_USER))

    def log_capture(self, log_id: str, user_id: str, gmail_id: str,
                    sender: str, subject: str, verdict: str,
                    tier: str = None, reason: str = None) -> str:
        """Append a capture-or-drop log entry, then prune to the per-user
        window. Returns log_id."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("""
                INSERT INTO capture_log
                    (log_id, user_id, gmail_id, sender, subject, verdict, tier, reason)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, (log_id, user_id, gmail_id, sender, subject, verdict, tier, reason))
            self._prune_capture_log(conn, user_id)
        return log_id

    def log_captures_batch(self, rows: List[tuple]) -> int:
        """Append many capture_log entries in ONE transaction, then prune
        per affected user. Each row is the positional tuple matching
        log_capture's signature. Returns the number of rows inserted.

        conn.executemany() -> cursor.executemany() (psycopg2 only exposes
        executemany on the cursor, same DBAPI difference as
        record_qa_findings)."""
        rows = [r for r in (rows or []) if r]
        if not rows:
            return 0
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.executemany("""
                INSERT INTO capture_log
                    (log_id, user_id, gmail_id, sender, subject, verdict, tier, reason)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """, rows)
            for user_id in {r[1] for r in rows if r[1]}:
                self._prune_capture_log(conn, user_id)
        return len(rows)

    # ============ SCAN_DISPOSITIONS (B1 phase 0) ============

    def log_scan_dispositions_batch(self, rows: List[tuple]) -> int:
        """APPEND-ONLY batch insert into scan_dispositions; mirrors the
        SQLite twin exactly (no upsert / no unique (user_id, gmail_id) by
        design — B1 amendment B — so the original drop reason survives
        re-scans). 90-day prune rides the write path in the same
        transaction. Each row:
            (user_id, gmail_id, disposition, reason, tier, sender, subject)

        §2.4 catalog: datetime('now', '-90 days') ->
        (NOW() AT TIME ZONE 'UTC') - interval '90 days'."""
        rows = [r for r in (rows or []) if r]
        if not rows:
            return 0
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.executemany("""
                INSERT INTO scan_dispositions
                    (user_id, gmail_id, disposition, reason, tier, sender, subject)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
            """, rows)
            for user_id in {r[0] for r in rows if r[0]}:
                cursor.execute(
                    "DELETE FROM scan_dispositions WHERE user_id = %s "
                    "AND scanned_at < (NOW() AT TIME ZONE 'UTC') - interval '90 days'",
                    (user_id,))
        return len(rows)

    # ============ RENDER_MANIFESTS (B1 phase 1) ============

    def insert_render_manifest(self, user_id: str, status: str,
                               digest_history_id=None, local_date: str = None,
                               rows_json: str = None, state_json: str = None,
                               html_row_count: int = 0,
                               manifest_row_count: int = 0,
                               dropped_after_emit: int = 0,
                               untraced_rows: int = 0,
                               conservation_ok: int = None,
                               op_row_count: int = None,
                               tray_json: str = None):
        """One render_manifests row per send attempt (status 'sent'|'held').
        Returns the new row id (RETURNING id — §2.21 identity PK).

        op_row_count / tray_json (B1 phase 2a, 2026-08-07) ported here
        2026-09-19 (Postgres-twin restore session) -- a pre-existing gap
        that predates PR #433's deletion, caught by an ast-based
        signature-parity check while restoring. Both default None so
        every existing caller keeps its meaning: NULL = "this send
        predates the column", never 0."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO render_manifests
                       (user_id, status, digest_history_id, local_date,
                        rows_json, state_json, html_row_count,
                        manifest_row_count, dropped_after_emit,
                        untraced_rows, conservation_ok, op_row_count,
                        tray_json)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                   RETURNING id""",
                (user_id, status, digest_history_id, local_date,
                 rows_json, state_json, html_row_count, manifest_row_count,
                 dropped_after_emit, untraced_rows, conservation_ok,
                 op_row_count, tray_json))
            row = cursor.fetchone()
            return row[0] if row else None

    def get_recent_render_manifests(self, limit: int = 30) -> List[Dict]:
        """Newest render_manifests rows across all users, for the read-only
        /admin/manifest/status endpoint. Excludes rows_json / state_json
        (bulk payloads), same as the SQLite twin."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT rm.id, rm.user_id, u.email AS user_email,
                          rm.digest_history_id, rm.sent_at, rm.local_date,
                          rm.html_row_count, rm.manifest_row_count,
                          rm.dropped_after_emit, rm.untraced_rows,
                          rm.conservation_ok, rm.op_row_count, rm.status
                     FROM render_manifests rm
                LEFT JOIN users u ON u.id = rm.user_id
                 ORDER BY rm.id DESC LIMIT %s""",
                (int(limit),))
            return [dict(r) for r in cursor.fetchall()]

    def get_dropped_capture_log_since(self, hours: int = 24,
                                      limit: int = 2000) -> List[Dict]:
        """Every DROPPED capture_log row across ALL users in the last
        `hours`, newest first. Read-only, bounded by `limit`."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM capture_log "
                "WHERE verdict = 'dropped' "
                "AND created_at >= (NOW() AT TIME ZONE 'UTC') + %s::interval "
                "ORDER BY created_at DESC LIMIT %s",
                (f'-{int(hours)} hours', limit),
            )
            rows = cursor.fetchall()
        return [dict(r) for r in rows]

    def get_capture_log_sender_domains(self, user_id: str) -> set:
        """Every distinct sender DOMAIN in this user's capture_log (any
        verdict, over the retained window) — the scanner's 'have we ever
        seen this sender' set."""
        try:
            from sender_utils import extract_domain
        except Exception:
            return set()
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT DISTINCT sender FROM capture_log WHERE user_id = %s",
                (user_id,),
            )
            rows = cursor.fetchall()
        out = set()
        for r in rows:
            d = extract_domain((r[0] or ''))
            if d:
                out.add(d)
        return out

    def get_capture_log_for_user(self, user_id: str, verdict: str = None,
                                 limit: int = 200) -> List[Dict]:
        """Return capture log rows for a user, newest first. Optionally
        filter by verdict."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            if verdict is not None:
                cursor.execute(
                    "SELECT * FROM capture_log WHERE user_id = %s AND verdict = %s "
                    "ORDER BY created_at DESC LIMIT %s",
                    (user_id, verdict, limit)
                )
            else:
                cursor.execute(
                    "SELECT * FROM capture_log WHERE user_id = %s "
                    "ORDER BY created_at DESC LIMIT %s",
                    (user_id, limit)
                )
            rows = cursor.fetchall()
        return [dict(r) for r in rows]

    def get_scanner_seen_mail(self, user_id: str, limit: int = 2000) -> List[Dict]:
        """Every email the scanner has SEEN for this user (captured OR
        dropped), deduped by gmail_id — unions processed_emails with
        capture_log. Read-only. Fail-open to []."""
        if not user_id:
            return []
        seen = set()
        out: List[Dict] = []
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT email_id AS gid, COALESCE(sender,'') AS sender, "
                    "COALESCE(subject,'') AS subject, processed_at AS date "
                    "FROM processed_emails WHERE user_id = %s "
                    "ORDER BY processed_at DESC LIMIT %s",
                    (user_id, limit),
                )
                for r in cursor.fetchall():
                    gid = r['gid']
                    if not gid or gid in seen:
                        continue
                    seen.add(gid)
                    out.append({'gmail_id': gid, 'sender': r['sender'],
                                'subject': r['subject'], 'date': r['date']})
                cursor.execute(
                    "SELECT gmail_id AS gid, COALESCE(sender,'') AS sender, "
                    "COALESCE(subject,'') AS subject, created_at AS date "
                    "FROM capture_log WHERE user_id = %s "
                    "ORDER BY created_at DESC LIMIT %s",
                    (user_id, limit),
                )
                for r in cursor.fetchall():
                    gid = r['gid']
                    if not gid or gid in seen:
                        continue
                    seen.add(gid)
                    out.append({'gmail_id': gid, 'sender': r['sender'],
                                'subject': r['subject'], 'date': r['date']})
        except Exception as e:
            print(f"[DB] get_scanner_seen_mail failed: {e}")
            return []
        return out


    # ============ DETECTED_CAMPS ============

    def upsert_detected_camp(self, user_id: str, domain: str,
                             camp_name: str = None, confidence: float = None,
                             signals: str = None, email_count: int = None,
                             first_seen=None, last_seen=None) -> None:
        """Insert or refresh a detected camp row keyed on (user_id, domain).
        Idempotent. Preserves dismissed_at. Fail-soft. Mirrors the SQLite
        original's manual SELECT-then-branch (not ON CONFLICT) exactly —
        this table's UNIQUE(user_id, domain) would support an upsert, but
        the original doesn't use one, so this doesn't either."""
        if not user_id or not domain:
            return
        domain = domain.strip().lower()
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT 1 FROM detected_camps WHERE user_id = %s AND domain = %s",
                    (user_id, domain))
                exists = cursor.fetchone() is not None
                if exists:
                    cursor.execute(
                        "UPDATE detected_camps SET "
                        "camp_name = COALESCE(%s, camp_name), "
                        "confidence = COALESCE(%s, confidence), "
                        "signals = COALESCE(%s, signals), "
                        "email_count = COALESCE(%s, email_count), "
                        "first_seen = COALESCE(%s, first_seen), "
                        "last_seen = COALESCE(%s, last_seen) "
                        "WHERE user_id = %s AND domain = %s",
                        (camp_name, confidence, signals, email_count,
                         first_seen, last_seen, user_id, domain))
                else:
                    cursor.execute(
                        "INSERT INTO detected_camps "
                        "(user_id, domain, camp_name, confidence, signals, "
                        " email_count, first_seen, last_seen) "
                        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                        (user_id, domain, camp_name, confidence, signals,
                         email_count or 0, first_seen, last_seen))
        except Exception as e:
            print(f"[DB] upsert_detected_camp failed: {e}")

    def get_detected_camps(self, user_id: str,
                           include_dismissed: bool = False) -> List[Dict]:
        """Detected camps for a user, highest-confidence first. Excludes
        dismissed rows by default."""
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                q = ("SELECT * FROM detected_camps WHERE user_id = %s "
                     + ("" if include_dismissed else "AND dismissed_at IS NULL ")
                     + "ORDER BY confidence DESC, domain ASC")
                cursor.execute(q, (user_id,))
                rows = cursor.fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            print(f"[DB] get_detected_camps failed: {e}")
            return []

    def get_detected_camp_domains(self, user_id: str) -> set:
        """The set of ACTIVE (non-dismissed) detected camp domains for a
        user. Fail-open to empty set."""
        return {r['domain'] for r in self.get_detected_camps(user_id)
                if r.get('domain')}

    def dismiss_detected_camp(self, user_id: str, domain: str) -> None:
        """Soft-dismiss a detected camp (sets dismissed_at). Never deletes."""
        if not user_id or not domain:
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE detected_camps SET dismissed_at = %s "
                    "WHERE user_id = %s AND domain = %s",
                    (datetime.now(), user_id, domain.strip().lower()))
        except Exception as e:
            print(f"[DB] dismiss_detected_camp failed: {e}")

    def camp_unhide_sweep(self, camp_roots, today_iso: str,
                          execute: bool = False) -> Dict:
        """Find pending_events + action_items hidden as marketing_sender
        whose sending domain matches a camp-platform registrable root AND
        whose date/deadline is TODAY-or-future, then (when execute) un-hide
        them. DRY by default. See database.py's docstring for the full
        rationale.

        substr(...) comparisons here are TEXT-to-TEXT (start_time/deadline
        stay TEXT columns in Postgres, `today` is a plain 'YYYY-MM-DD'
        string parameter) — no cast needed, unlike §2.17's case which
        compared a TEXT column against a COMPUTED date/timestamp
        expression."""
        roots = {(r or '').lower().strip() for r in (camp_roots or set()) if r}
        today = (today_iso or '')[:10]
        out = {'events': [], 'actions': [], 'per_user': {},
               'executed': bool(execute)}
        if not roots or not today:
            return out

        def _root_of(sender):
            import re as _re
            m = _re.search(r'@([a-z0-9.\-]+)', (sender or '').lower())
            if not m:
                return ''
            dom = m.group(1).rstrip('.>')
            parts = dom.split('.')
            return '.'.join(parts[-2:]) if len(parts) >= 2 else dom

        def _bump(uid, title):
            u = out['per_user'].setdefault(
                uid, {'count': 0, 'titles': []})
            u['count'] += 1
            if len(u['titles']) < 25:
                u['titles'].append(title)

        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT event_id, user_id, title, source_sender, start_time "
                    "FROM pending_events "
                    "WHERE hidden_reason = 'marketing_sender' "
                    "AND source_sender IS NOT NULL "
                    "AND substr(COALESCE(start_time,''),1,10) >= %s",
                    (today,))
                ev_rows = cursor.fetchall()
                for r in ev_rows:
                    if _root_of(r['source_sender']) in roots:
                        out['events'].append(
                            {'event_id': r['event_id'], 'user_id': r['user_id'],
                             'title': r['title'], 'date': r['start_time']})
                        _bump(r['user_id'], r['title'])

                cursor.execute(
                    "SELECT a.item_id, a.user_id, a.task, a.deadline, "
                    "       p.sender AS snd "
                    "FROM action_items a "
                    "JOIN processed_emails p "
                    "  ON a.source_email_id = p.email_id "
                    " AND a.user_id = p.user_id "
                    "WHERE a.hidden_reason = 'marketing_sender' "
                    "AND (a.deadline IS NULL OR a.deadline = '' "
                    "     OR substr(a.deadline,1,10) >= %s)",
                    (today,))
                ac_rows = cursor.fetchall()
                for r in ac_rows:
                    if _root_of(r['snd']) in roots:
                        out['actions'].append(
                            {'item_id': r['item_id'], 'user_id': r['user_id'],
                             'task': r['task'], 'deadline': r['deadline']})
                        _bump(r['user_id'], r['task'])

                if execute:
                    for e in out['events']:
                        cursor.execute(
                            "UPDATE pending_events SET hidden_at = NULL, "
                            "hidden_reason = NULL, user_unhidden_at = %s, "
                            "user_unhidden_source = %s "
                            "WHERE event_id = %s AND user_id = %s",
                            (datetime.now(), KEEP_SOURCE_MACHINE,
                             e['event_id'], e['user_id']))
                    for a in out['actions']:
                        cursor.execute(
                            "UPDATE action_items SET hidden_at = NULL, "
                            "hidden_reason = NULL, user_unhidden_at = %s, "
                            "user_unhidden_source = %s "
                            "WHERE item_id = %s AND user_id = %s",
                            (datetime.now(), KEEP_SOURCE_MACHINE,
                             a['item_id'], a['user_id']))
        except Exception as e:
            print(f"[DB] camp_unhide_sweep failed: {e}")
            out['error'] = str(e)[:300]
        return out

    def camp_dated_items_health(self, camp_roots, days: int = 7) -> Dict:
        """Measure dated camp items created in the last `days`, split by
        whether they reached a digest or were hidden as marketing_sender.
        Read-only, fail-open to zeros. See database.py's docstring for the
        full rationale.

        `since` is passed as a native Python datetime (not a pre-formatted
        string) — psycopg2 adapts it directly against the TIMESTAMP
        column, no format-mismatch risk like get_pending_drips's."""
        roots = {(r or '').lower().strip() for r in (camp_roots or set()) if r}
        out = {'days': days, 'reached': 0, 'hidden_marketing': 0,
               'hidden_senders': [], 'dated_roots': []}
        if not roots:
            return out
        producing_roots = set()

        def _root_of(sender):
            import re as _re
            m = _re.search(r'@([a-z0-9.\-]+)', (sender or '').lower())
            if not m:
                return ''
            dom = m.group(1).rstrip('.>')
            parts = dom.split('.')
            return '.'.join(parts[-2:]) if len(parts) >= 2 else dom

        since = (datetime.now() - timedelta(days=days))
        sender_counts = {}
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT source_sender AS snd, hidden_reason, "
                    "       (start_time IS NOT NULL AND start_time != '') AS dated "
                    "FROM pending_events "
                    "WHERE created_at >= %s AND source_sender IS NOT NULL",
                    (since,))
                ev = cursor.fetchall()
                for r in ev:
                    if not r['dated']:
                        continue
                    rt = _root_of(r['snd'])
                    if rt not in roots:
                        continue
                    producing_roots.add(rt)
                    if r['hidden_reason'] == 'marketing_sender':
                        out['hidden_marketing'] += 1
                        sender_counts[r['snd']] = sender_counts.get(r['snd'], 0) + 1
                    elif not r['hidden_reason']:
                        out['reached'] += 1

                cursor.execute(
                    "SELECT p.sender AS snd, a.hidden_reason, "
                    "       (a.deadline IS NOT NULL AND a.deadline != '') AS dated "
                    "FROM action_items a "
                    "JOIN processed_emails p "
                    "  ON a.source_email_id = p.email_id "
                    " AND a.user_id = p.user_id "
                    "WHERE a.created_at >= %s",
                    (since,))
                ac = cursor.fetchall()
                for r in ac:
                    if not r['dated']:
                        continue
                    rt = _root_of(r['snd'])
                    if rt not in roots:
                        continue
                    producing_roots.add(rt)
                    if r['hidden_reason'] == 'marketing_sender':
                        out['hidden_marketing'] += 1
                        sender_counts[r['snd']] = sender_counts.get(r['snd'], 0) + 1
                    elif not r['hidden_reason']:
                        out['reached'] += 1
        except Exception as e:
            print(f"[DB] camp_dated_items_health failed: {e}")
            out['error'] = str(e)[:200]

        out['dated_roots'] = sorted(producing_roots)
        out['hidden_senders'] = sorted(
            ({'sender': s, 'n': n} for s, n in sender_counts.items()),
            key=lambda x: -x['n'])[:10]
        return out

    def detected_camps_cleanup(self, denylist_fn, execute: bool = False) -> Dict:
        """Soft-dismiss detected_camps rows whose domain is denylisted.
        Never hard-deletes. DRY by default."""
        out = {'matched': [], 'count': 0, 'executed': bool(execute)}
        if not callable(denylist_fn):
            return out
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT user_id, domain, camp_name, signals FROM detected_camps "
                    "WHERE dismissed_at IS NULL")
                rows = cursor.fetchall()
                for r in rows:
                    try:
                        hit = denylist_fn(r['domain'])
                    except Exception:
                        hit = False
                    # PROTECT (2026-07-24 incident): an unmistakable camp is
                    # never dismissed by a hygiene sweep, whatever the
                    # denylist says (same rule as the SQLite twin).
                    if hit and _camp_row_protected(
                            r['domain'], r['camp_name'], _row_signals(r)):
                        hit = False
                    if hit:
                        out['matched'].append(
                            {'user_id': r['user_id'], 'domain': r['domain'],
                             'camp_name': r['camp_name']})
                out['count'] = len(out['matched'])
                if execute and out['matched']:
                    now = datetime.now()
                    for m in out['matched']:
                        cursor.execute(
                            "UPDATE detected_camps SET dismissed_at = %s "
                            "WHERE user_id = %s AND domain = %s "
                            "AND dismissed_at IS NULL",
                            (now, m['user_id'], m['domain']))
        except Exception as e:
            print(f"[DB] detected_camps_cleanup failed: {e}")
            out['error'] = str(e)[:300]
        return out

    def detected_camps_restore(self, keepable_fn, execute: bool = False) -> Dict:
        """REPAIR: restore detected camps a past cleanup sweep wrongly
        dismissed. keepable_fn(domain, camp_name, signals) -> bool decides
        under CURRENT rules whether the row should exist. Clears
        dismissed_at only; never invents a row. DRY by default."""
        out = {'matched': [], 'count': 0, 'executed': bool(execute)}
        if not callable(keepable_fn):
            return out
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT user_id, domain, camp_name, email_count, signals "
                    "FROM detected_camps WHERE dismissed_at IS NOT NULL")
                rows = cursor.fetchall()
                for r in rows:
                    try:
                        ok = keepable_fn(r['domain'], r['camp_name'],
                                         _row_signals(r))
                    except Exception:
                        ok = False
                    if ok:
                        out['matched'].append({
                            'user_id': r['user_id'], 'domain': r['domain'],
                            'camp_name': r['camp_name'],
                            'email_count': r['email_count']})
                out['count'] = len(out['matched'])
                if execute and out['matched']:
                    for m in out['matched']:
                        cursor.execute(
                            "UPDATE detected_camps SET dismissed_at = NULL "
                            "WHERE user_id = %s AND domain = %s",
                            (m['user_id'], m['domain']))
        except Exception as e:
            print(f"[DB] detected_camps_restore failed: {e}")
            out['error'] = str(e)[:300]
        return out

    def detected_camps_person_name_cleanup(self, classify_fn,
                                            execute: bool = False) -> Dict:
        """Rewrite/dismiss detected_camps.camp_name values that are person
        names, not camp names. Never hard-deletes. DRY by default. See
        database.py's docstring for the classify_fn contract."""
        out = {'matched': [], 'count': 0, 'executed': bool(execute)}
        if not callable(classify_fn):
            return out
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT user_id, domain, camp_name, signals FROM detected_camps "
                    "WHERE dismissed_at IS NULL")
                rows = cursor.fetchall()
                plan = []
                for r in rows:
                    try:
                        action, value = classify_fn(r['camp_name'])
                    except Exception:
                        action, value = ('keep', r['camp_name'])
                    if action == 'keep':
                        continue
                    # PROTECT (2026-07-24 incident). A row headed for
                    # DISMISSAL that is really a camp keeps its protection and
                    # loses only the fabricated person name (rewritten to a
                    # domain-derived label). Same rule as the SQLite twin.
                    if (action != 'normalize' or not value) and \
                            _camp_row_protected(
                                r['domain'], r['camp_name'], _row_signals(r)):
                        derived = ''
                        try:
                            from camp_detection import _clean_camp_name
                            derived = _clean_camp_name('', r['domain']) or ''
                        except Exception:
                            derived = ''
                        if derived and derived != r['camp_name']:
                            action, value = 'normalize', derived
                        else:
                            continue
                    plan.append({
                        'user_id': r['user_id'], 'domain': r['domain'],
                        'camp_name': r['camp_name'], 'action': action,
                        'new_name': value if action == 'normalize' else None,
                    })
                out['matched'] = plan
                out['count'] = len(plan)
                if execute and plan:
                    now = datetime.now()
                    for m in plan:
                        if m['action'] == 'normalize' and m['new_name']:
                            cursor.execute(
                                "UPDATE detected_camps SET camp_name = %s "
                                "WHERE user_id = %s AND domain = %s "
                                "AND dismissed_at IS NULL",
                                (m['new_name'], m['user_id'], m['domain']))
                        else:
                            cursor.execute(
                                "UPDATE detected_camps SET dismissed_at = %s "
                                "WHERE user_id = %s AND domain = %s "
                                "AND dismissed_at IS NULL",
                                (now, m['user_id'], m['domain']))
        except Exception as e:
            print(f"[DB] detected_camps_person_name_cleanup failed: {e}")
            out['error'] = str(e)[:300]
        return out


    # ============ SMS ============
    # All four tables here (sms_optouts, sms_log, sms_moments,
    # sms_pending_confirms) already use a real autoincrement `id` in their
    # own ORDER BY clauses (never SQLite's `rowid`), so §2.21 doesn't apply
    # anywhere in this section — nothing to translate there.

    @staticmethod
    def _phone_last4(phone: str) -> str:
        """Copied verbatim (not imported) — this is a @staticmethod bound
        to the Database CLASS in database.py, not a module-level function,
        so it isn't in the pure-helpers import block at the top of this
        file. Trivial and DB-free either way."""
        digits = ''.join(c for c in (phone or '') if c.isdigit())
        return digits[-4:] if digits else ''

    def is_phone_opted_out(self, phone: str) -> bool:
        """True if this phone has an active STOP opt-out. Fail-CLOSED: any
        error returns True."""
        if not phone:
            return True
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT 1 FROM sms_optouts WHERE phone = %s LIMIT 1",
                    (phone.strip(),))
                row = cursor.fetchone()
            return row is not None
        except Exception as e:
            print(f"[sms] opt-out check failed, treating as opted-out: {e}")
            return True

    def add_sms_optout(self, phone: str, user_id: str = None) -> bool:
        """Persist a STOP opt-out. Idempotent — §2.3: INSERT OR IGNORE ->
        ON CONFLICT (phone) DO NOTHING, targeting the UNIQUE(phone)
        constraint."""
        if not phone:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO sms_optouts (phone, user_id) "
                    "VALUES (%s, %s) ON CONFLICT (phone) DO NOTHING",
                    (phone.strip(), user_id))
            return True
        except Exception as e:
            print(f"[sms] add opt-out failed (non-fatal): {e}")
            return False

    def remove_sms_optout(self, phone: str) -> bool:
        """Clear an opt-out (START/UNSTOP). Idempotent."""
        if not phone:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM sms_optouts WHERE phone = %s",
                               (phone.strip(),))
            return True
        except Exception as e:
            print(f"[sms] remove opt-out failed (non-fatal): {e}")
            return False

    def log_sms(self, direction: str, phone: str = '', body: str = '',
                status: str = '') -> None:
        """Append an SMS log row. Stores ONLY phone last-4 + a 40-char
        body preview. Fail-open."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO sms_log (direction, phone_last4, body_preview, status) "
                    "VALUES (%s, %s, %s, %s)",
                    (direction, self._phone_last4(phone),
                     (body or '')[:40], status))
        except Exception as e:
            print(f"[sms] log write failed (non-fatal): {e}")

    def get_sms_log(self, limit: int = 100) -> List[Dict]:
        """Recent SMS log rows, newest first. Read-only."""
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT id, direction, phone_last4, body_preview, status, "
                    "created_at FROM sms_log ORDER BY id DESC LIMIT %s",
                    (int(limit),))
                rows = cursor.fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            print(f"[sms] log read failed (non-fatal): {e}")
            return []

    def set_user_sms_optin(self, user_id: str, phone: str) -> bool:
        """Record explicit SMS consent: store the E.164 phone + stamp
        sms_opted_in_at. A prior STOP opt-out is NOT cleared (only START does)."""
        phone = (phone or '').strip()
        if not user_id or not phone:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET phone = %s, "
                    "sms_opted_in_at = CURRENT_TIMESTAMP WHERE id = %s",
                    (phone, user_id))
            return True
        except Exception as e:
            print(f"[sms] set opt-in failed (non-fatal): {e}")
            return False

    def clear_user_sms_optin(self, user_id: str) -> bool:
        """Clear SMS consent."""
        if not user_id:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET sms_opted_in_at = NULL WHERE id = %s",
                    (user_id,))
            return True
        except Exception as e:
            print(f"[sms] clear opt-in failed (non-fatal): {e}")
            return False

    def get_sms_optin_users(self) -> List[Dict]:
        """Active users who have personally opted into SMS."""
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT * FROM users WHERE is_active = 1 "
                    "AND phone IS NOT NULL AND phone != '' "
                    "AND sms_opted_in_at IS NOT NULL")
                rows = cursor.fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            print(f"[sms] opt-in user query failed (non-fatal): {e}")
            return []

    def claim_sms_moment(self, user_id: str, local_date: str,
                         purpose: str = 'right_moment',
                         item_keys: str = '') -> bool:
        """Atomically claim tonight's moment slot for a user. §2.3:
        INSERT OR IGNORE -> ON CONFLICT (user_id, local_date, purpose)
        DO NOTHING, checking rowcount == 1 (same idiom as
        add_pending_event's dedup insert)."""
        if not user_id or not local_date:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO sms_moments "
                    "(user_id, local_date, purpose, item_keys) "
                    "VALUES (%s, %s, %s, %s) "
                    "ON CONFLICT (user_id, local_date, purpose) DO NOTHING",
                    (user_id, local_date, purpose, item_keys or ''))
                return cursor.rowcount == 1
        except Exception as e:
            print(f"[sms-moment] claim failed (treating as claimed): {e}")
            return False

    def stamp_sms_moment(self, user_id: str, local_date: str,
                         status: str, purpose: str = 'right_moment') -> None:
        """Record the outcome ('sent' | 'failed') on tonight's claim."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE sms_moments SET status = %s, "
                    "sent_at = CASE WHEN %s = 'sent' THEN CURRENT_TIMESTAMP "
                    "ELSE sent_at END "
                    "WHERE user_id = %s AND local_date = %s AND purpose = %s",
                    (status, status, user_id, local_date, purpose))
        except Exception as e:
            print(f"[sms-moment] stamp failed (non-fatal): {e}")

    def get_sms_moment(self, user_id: str, local_date: str,
                       purpose: str = 'right_moment') -> Optional[Dict]:
        """Tonight's claim row for a user, or None."""
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT * FROM sms_moments WHERE user_id = %s "
                    "AND local_date = %s AND purpose = %s",
                    (user_id, local_date, purpose))
                row = cursor.fetchone()
            return dict(row) if row else None
        except Exception as e:
            print(f"[sms-moment] get failed (non-fatal): {e}")
            return None

    def count_sent_sms_moments(self, user_id: str) -> int:
        """How many moment texts this user has ever been sent."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT COUNT(*) FROM sms_moments "
                    "WHERE user_id = %s AND status = 'sent'",
                    (user_id,))
                row = cursor.fetchone()
            return int(row[0]) if row else 0
        except Exception as e:
            print(f"[sms-moment] count failed (non-fatal): {e}")
            return 0

    def get_last_digest_sent_at(self, user_id: str) -> Optional[str]:
        """MAX(sent_at) from digest_history for a user, or None."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT MAX(sent_at) FROM digest_history WHERE user_id = %s",
                    (user_id,))
                row = cursor.fetchone()
            return row[0] if row and row[0] else None
        except Exception as e:
            print(f"[sms-moment] last-digest lookup failed (non-fatal): {e}")
            return None

    # ---- Inbound-SMS confirm-before-add hold ----

    def add_sms_pending_confirm(self, message_sid: str, user_id: str,
                                owner_uid: str, payload: str) -> bool:
        """Park a parsed-but-unconfirmed SMS payload keyed by MessageSid.
        §2.3: INSERT OR IGNORE -> ON CONFLICT (message_sid) DO NOTHING,
        checking rowcount == 1."""
        message_sid = (message_sid or '').strip()
        if not message_sid or not user_id:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO sms_pending_confirms "
                    "(message_sid, user_id, owner_uid, payload) "
                    "VALUES (%s, %s, %s, %s) "
                    "ON CONFLICT (message_sid) DO NOTHING",
                    (message_sid, user_id, owner_uid, payload or ''))
                return cursor.rowcount == 1
        except Exception as e:
            print(f"[sms-inbound] pending-confirm insert failed (non-fatal): {e}")
            return False

    def get_newest_pending_confirm(self, user_id: str,
                                   max_age_hours: int = 48) -> Optional[Dict]:
        """The newest still-pending (un-consumed, un-expired) confirm hold
        for a user, or None.

        §2.4 catalog: datetime('now', ?) -> (NOW() AT TIME ZONE 'UTC') +
        %s::interval, bound parameter reused verbatim."""
        if not user_id:
            return None
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT * FROM sms_pending_confirms "
                    "WHERE user_id = %s AND status = 'pending' "
                    "AND created_at >= (NOW() AT TIME ZONE 'UTC') + %s::interval "
                    "ORDER BY id DESC LIMIT 1",
                    (user_id, f'-{int(max_age_hours)} hours'))
                row = cursor.fetchone()
            return dict(row) if row else None
        except Exception as e:
            print(f"[sms-inbound] pending-confirm read failed (non-fatal): {e}")
            return None

    def mark_pending_confirm_consumed(self, confirm_id: int) -> bool:
        """Flip a confirm hold to 'consumed' after its payload is
        committed."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE sms_pending_confirms SET status = 'consumed', "
                    "consumed_at = CURRENT_TIMESTAMP WHERE id = %s",
                    (int(confirm_id),))
            return True
        except Exception as e:
            print(f"[sms-inbound] pending-confirm consume failed (non-fatal): {e}")
            return False

    def get_moment_candidate_events(self, user_id: str,
                                    date_str: str) -> List[Dict]:
        """Live (not dismissed/hidden) events dated date_str (YYYY-MM-DD).

        `date(start_time) = %s`: start_time is TEXT and may hold either a
        bare date or a full datetime string. Confirmed directly against
        real Postgres that its function-style `date(text)` parses and
        truncates a full 'YYYY-MM-DD HH:MM:SS' string to just the date
        identically to SQLite's `date()` — an extension of §2.9's finding
        (unchanged even without an explicit substr() pre-truncation)."""
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT event_id, title, child_name, start_time, "
                    "created_at, source_email_id, thread_id, source_sender "
                    "FROM pending_events WHERE user_id = %s "
                    "AND date(start_time) = %s "
                    "AND dismissed_at IS NULL AND hidden_at IS NULL "
                    "ORDER BY created_at, event_id",
                    (user_id, date_str))
                rows = cursor.fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            print(f"[sms-moment] event query failed (non-fatal): {e}")
            return []

    def get_moment_candidate_actions(self, user_id: str,
                                     date_str: str) -> List[Dict]:
        """Live (not done/dismissed/hidden) action items due date_str.
        action_items has no sender column, so the sender (used to name the
        school or program on a text with no kid) comes from processed_emails."""
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT a.item_id, a.task, a.child_name, a.item_type, "
                    "a.deadline, a.created_at, a.source_email_id, "
                    "a.thread_id, pe.sender AS source_sender "
                    "FROM action_items a "
                    "LEFT JOIN processed_emails pe "
                    "ON pe.email_id = a.source_email_id "
                    "AND pe.user_id = a.user_id "
                    "WHERE a.user_id = %s "
                    "AND date(a.deadline) = %s AND a.done = 0 "
                    "AND a.dismissed_at IS NULL AND a.hidden_at IS NULL "
                    "ORDER BY a.created_at, a.item_id",
                    (user_id, date_str))
                rows = cursor.fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            print(f"[sms-moment] action query failed (non-fatal): {e}")
            return []


    # ============ DEMO_FUNNEL_LEADS ============

    def upsert_demo_funnel_lead(self, email: str,
                                 utm_source: str = None, utm_medium: str = None,
                                 utm_campaign: str = None, utm_content: str = None) -> int:
        """Insert a new demo-funnel lead, or return the existing row's id.
        Idempotent. §2.11: lastrowid -> RETURNING id."""
        normalized = (email or '').strip().lower()
        if not normalized:
            raise ValueError('email required')
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id FROM demo_funnel_leads WHERE email = %s",
                (normalized,),
            )
            row = cursor.fetchone()
            if row:
                return row[0]
            cursor.execute(
                """INSERT INTO demo_funnel_leads
                       (email, utm_source, utm_medium, utm_campaign, utm_content)
                   VALUES (%s, %s, %s, %s, %s)
                   RETURNING id""",
                (normalized, utm_source, utm_medium, utm_campaign, utm_content),
            )
            return cursor.fetchone()[0]

    def get_demo_funnel_lead(self, lead_id: int) -> Dict:
        """Fetch a single demo-funnel lead by id. Returns None if absent."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM demo_funnel_leads WHERE id = %s", (lead_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_demo_funnel_lead_by_email(self, email: str) -> Dict:
        """Fetch a lead by email."""
        normalized = (email or '').strip().lower()
        if not normalized:
            return None
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM demo_funnel_leads WHERE email = %s", (normalized,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def mark_demo_funnel_briefing_sent(self, lead_id: int, briefing_num: int,
                                        error: str = None):
        """Mark a briefing as sent (or failed) on the lead row."""
        if briefing_num not in (1, 2, 3):
            raise ValueError('briefing_num must be 1, 2, or 3')
        with self._connection() as conn:
            cursor = conn.cursor()
            if error:
                cursor.execute(
                    f"UPDATE demo_funnel_leads "
                    f"SET briefing_{briefing_num}_error = %s "
                    f"WHERE id = %s",
                    (error[:500], lead_id),
                )
            else:
                cursor.execute(
                    f"UPDATE demo_funnel_leads "
                    f"SET briefing_{briefing_num}_sent_at = CURRENT_TIMESTAMP, "
                    f"    briefing_{briefing_num}_error = NULL "
                    f"WHERE id = %s",
                    (lead_id,),
                )

    def mark_demo_funnel_lead_click(self, lead_id: int, briefing_num: int = None):
        """Mark that the lead clicked the OAuth CTA. Doesn't overwrite an
        earlier click."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT clicked_oauth_at FROM demo_funnel_leads WHERE id = %s",
                (lead_id,),
            )
            row = cursor.fetchone()
            if row and row[0]:
                return
            cursor.execute(
                """UPDATE demo_funnel_leads
                   SET clicked_oauth_from_briefing = %s,
                       clicked_oauth_at = CURRENT_TIMESTAMP
                   WHERE id = %s""",
                (briefing_num, lead_id),
            )

    def mark_demo_funnel_lead_unsubscribed(self, lead_id: int):
        """Lead clicked 'Skip the rest of the samples'. Idempotent, only
        fires for active demo leads."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE demo_funnel_leads
                   SET status = 'unsubscribed_demo'
                   WHERE id = %s AND status = 'demo_funnel'""",
                (lead_id,),
            )

    def mark_demo_funnel_lead_converted(self, lead_id: int, user_id: str,
                                         conversion_briefing: int = None):
        """Lead has completed OAuth -> real account. Idempotent — re-
        converting preserves the original conversion data."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT converted_at FROM demo_funnel_leads WHERE id = %s",
                (lead_id,),
            )
            row = cursor.fetchone()
            if row and row[0]:
                return
            cursor.execute(
                """UPDATE demo_funnel_leads
                   SET status = 'converted_oauth',
                       converted_at = CURRENT_TIMESTAMP,
                       converted_user_id = %s,
                       conversion_briefing = COALESCE(%s, conversion_briefing)
                   WHERE id = %s""",
                (user_id, conversion_briefing, lead_id),
            )

    def get_demo_funnel_leads_due(self, briefing_num: int) -> List[Dict]:
        """Fetch leads due for briefing N. See database.py's docstring for
        the full filter rationale.

        §2.4 catalog: datetime('now', '-20 hours') (inlined interval) ->
        (NOW() AT TIME ZONE 'UTC') + INTERVAL '-20 hours'."""
        if briefing_num not in (2, 3):
            raise ValueError('briefing_num must be 2 or 3 for due query')
        prev_num = briefing_num - 1
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                f"""SELECT * FROM demo_funnel_leads
                    WHERE status = 'demo_funnel'
                      AND briefing_{prev_num}_sent_at IS NOT NULL
                      AND briefing_{briefing_num}_sent_at IS NULL
                      AND briefing_{prev_num}_sent_at <= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-20 hours'
                """,
            )
            return [dict(row) for row in cursor.fetchall()]

    def list_demo_funnel_leads(self, limit: int = 200) -> List[Dict]:
        """For the /admin/demo-funnel page. Most-recent first."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM demo_funnel_leads ORDER BY signup_at DESC LIMIT %s",
                (limit,),
            )
            return [dict(row) for row in cursor.fetchall()]

    # ============ SENDER LOOKUPS (blocked_senders/blocked_domains/processed_emails) ============

    def is_sender_blocked(self, user_id: str, sender: str) -> bool:
        """Is this sender blocked for this user (exact email in
        blocked_senders, or its domain in blocked_domains)? Tolerant of
        malformed sender strings (returns False)."""
        if not sender:
            return False
        import re as _re
        m = _re.search(r'<?([\w.+\-]+@[\w.\-]+)>?', sender)
        if not m:
            return False
        email_addr = m.group(1).strip().lower()
        try:
            from sender_utils import extract_domain
            domain = (extract_domain(sender) or '').strip().lower()
        except Exception:
            domain = email_addr.rsplit('@', 1)[-1] if '@' in email_addr else ''
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT 1 FROM blocked_senders WHERE user_id = %s AND sender_email = %s LIMIT 1",
                    (user_id, email_addr),
                )
                if cursor.fetchone():
                    return True
                if domain:
                    cursor.execute(
                        "SELECT 1 FROM blocked_domains WHERE user_id = %s AND domain = %s LIMIT 1",
                        (user_id, domain),
                    )
                    if cursor.fetchone():
                        return True
        except Exception as e:
            print(f"[DB] is_sender_blocked failed for {sender!r}: {e}")
            return False
        return False

    def get_active_senders_for_user(self, user_id: str, days_back: int = 30, limit: int = 100) -> List[Dict]:
        """Deduped list of senders actually feeding this user's digest
        from processed_emails over the recent window, filtered to exclude
        blocked senders/domains.

        §2.4 catalog: datetime('now', '-N days') (inlined interval) ->
        (NOW() AT TIME ZONE 'UTC') + INTERVAL '-N days'."""
        try:
            from sender_utils import extract_domain
        except Exception:
            extract_domain = lambda s: ''
        import re as _re
        out = {}
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT sender, MAX(processed_at) AS last_seen, COUNT(*) AS n
                        FROM processed_emails
                        WHERE user_id = %s
                          AND processed_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days_back)} days'
                        GROUP BY sender
                        ORDER BY last_seen DESC
                        LIMIT %s""",
                    (user_id, limit),
                )
                for row in cursor.fetchall():
                    raw_sender, last_seen, n = row[0], row[1], row[2]
                    if not raw_sender:
                        continue
                    m = _re.search(r'<?([\w.+\-]+@[\w.\-]+)>?', raw_sender)
                    if not m:
                        continue
                    email_addr = m.group(1).strip().lower()
                    if email_addr in out:
                        out[email_addr]['count'] += n
                        if last_seen and (not out[email_addr]['last_seen']
                                          or last_seen > out[email_addr]['last_seen']):
                            out[email_addr]['last_seen'] = last_seen
                        continue
                    name_match = _re.match(r'^\s*"?([^<"]+?)"?\s*<', raw_sender)
                    display = name_match.group(1).strip() if name_match else email_addr
                    domain = (extract_domain(raw_sender) or '').strip().lower()
                    out[email_addr] = {
                        'sender_email': email_addr,
                        'display_name': display,
                        'domain': domain,
                        'count': n,
                        'last_seen': last_seen,
                    }
        except Exception as e:
            print(f"[DB] get_active_senders_for_user failed: {e}")
            return []
        blocked_emails = {b['sender_email'] for b in self.get_blocked_senders(user_id)}
        blocked_doms = {b['domain'] for b in self.get_blocked_domains(user_id)}
        filtered = [
            v for v in out.values()
            if v['sender_email'] not in blocked_emails
            and v['domain'] not in blocked_doms
        ]
        filtered.sort(key=lambda x: (x['last_seen'] or ''), reverse=True)
        return filtered


    # ============ DISCOVERED_KIDS / DISCOVERY_TELEMETRY ============
    # get_pending_or_dismissed_discovered_kid_names and
    # count_pending_events_per_child (called by list_pending_discovered_kids
    # below) are already translated earlier in this file (part of the
    # resolver-chain dependency batch).

    def record_texting_beta_request(self, email: str, phone: str) -> bool:
        """Store a texting-beta opt-in request. texting_beta_requests
        (migration 0008, mirroring database.py's inline CREATE TABLE) has
        phone as a true PRIMARY KEY, so the ON CONFLICT target is simply
        (phone) — no nullable-composite-key wrinkle here (§2.16 doesn't
        apply)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO texting_beta_requests (phone, email) VALUES (%s, %s) "
                "ON CONFLICT (phone) DO UPDATE SET "
                "email = excluded.email, requested_at = CURRENT_TIMESTAMP",
                (phone, (email or '').strip().lower()),
            )
            return True

    def dismiss_grade_prompt(self, child_id: str) -> bool:
        """Stamp children.grade_confirmed_at without changing the grade —
        used when a parent answers "No, edit" on the fall grade-advance
        prompt."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE children SET grade_confirmed_at = CURRENT_TIMESTAMP "
                "WHERE id = %s",
                (child_id,),
            )
            return cursor.rowcount > 0

    def update_discovered_kid_mention_count(self, user_id: str, name: str, count: int) -> None:
        """Set mention_count to MAX(existing, count) for the pending row
        matching (user_id, name). Never decreases the count."""
        if not name or not count or count <= 0:
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """UPDATE discovered_kids
                       SET mention_count = GREATEST(mention_count, %s)
                       WHERE user_id = %s AND LOWER(name) = LOWER(%s) AND status = 'pending'""",
                    (int(count), user_id, name.strip()),
                )
        except Exception as e:
            print(f"[DB] update_discovered_kid_mention_count failed for {name!r}: {e}")

    def get_discovery_signal_counts(self, user_id: str, name: str) -> Dict[str, int]:
        """Compute distinct-email + distinct-sender counts for a discovered
        kid name from pending_events rows attributed to them. See
        database.py's docstring for the full edge-case rationale (PDF
        uploads, pre-source_sender-migration rows)."""
        name_clean = (name or '').strip()
        if not name_clean:
            return {'distinct_email_count': 0, 'distinct_sender_count': 0}
        name_lower = name_clean.lower()
        try:
            from sender_utils import extract_domain
        except Exception:
            extract_domain = None
        email_ids = set()
        sender_domains = set()
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT event_id, source_email_id, source_sender
                       FROM pending_events
                       WHERE user_id = %s AND LOWER(child_name) = %s""",
                    (user_id, name_lower),
                )
                for row in cursor.fetchall():
                    event_id, eid, sender = row[0], row[1], row[2]
                    sender_lower = (sender or '').strip().lower()
                    if sender_lower == 'upload@dailynest.io':
                        if event_id:
                            email_ids.add(event_id)
                    elif eid:
                        email_ids.add(eid)
                    if sender and extract_domain:
                        d = (extract_domain(sender) or '').strip().lower()
                        if d:
                            sender_domains.add(d)
        except Exception as e:
            print(f"[DB] get_discovery_signal_counts failed for {name!r}: {e}")
        return {
            'distinct_email_count': len(email_ids),
            'distinct_sender_count': len(sender_domains),
        }

    def list_pending_discovered_kids(self, user_id: str,
                                       apply_threshold: bool = False) -> List[Dict]:
        """Return pending suggestions sorted by mention_count descending,
        filtering out anything sharing a word with a registered kid's
        name. See database.py's docstring for the full threshold
        rationale."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)

            cursor.execute(
                "SELECT name FROM children WHERE user_id = %s", (user_id,)
            )
            registered_word_sets = []
            for row in cursor.fetchall():
                name = (row['name'] or '').strip().lower()
                if name:
                    registered_word_sets.append(set(name.split()))

            cursor.execute(
                """SELECT * FROM discovered_kids
                   WHERE user_id = %s AND status = 'pending'
                   ORDER BY mention_count DESC, last_seen DESC""",
                (user_id,),
            )
            results = []
            for row in cursor.fetchall():
                d = dict(row)
                disc_name = (d.get('name') or '').strip().lower()
                if not disc_name:
                    continue
                disc_words = set(disc_name.split())
                if any(reg_words & disc_words for reg_words in registered_word_sets):
                    continue
                if d.get('sample_subjects'):
                    try:
                        d['sample_subjects'] = json.loads(d['sample_subjects'])
                    except (TypeError, ValueError):
                        d['sample_subjects'] = []
                results.append(d)

            if apply_threshold and results:
                per_kid = self.count_pending_events_per_child(user_id) or {}
                total_mentions = sum(per_kid.values())
                filtered = []
                for d in results:
                    mc = int(d.get('mention_count') or 0)
                    if mc >= 5:
                        filtered.append(d)
                        continue
                    if total_mentions > 0 and (mc / total_mentions) >= 0.20:
                        filtered.append(d)
                        continue
                results = filtered

            return results

    def mark_discovered_kid(self, suggestion_id: str, status: str):
        """Mark a discovered kid suggestion as 'added' or 'dismissed'."""
        if status not in ('added', 'dismissed', 'pending'):
            return
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE discovered_kids SET status = %s WHERE id = %s",
                (status, suggestion_id),
            )

    def dismiss_all_discovered_kids(self, user_id: str) -> int:
        """Bulk-mark every pending discovered-kid suggestion for this user
        as dismissed."""
        if not user_id:
            return 0
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE discovered_kids SET status = 'dismissed' "
                "WHERE user_id = %s AND status = 'pending'",
                (user_id,),
            )
            return cursor.rowcount

    def get_discovered_kid(self, suggestion_id: str) -> Optional[Dict]:
        """Get a single discovered_kid row by id (any status)."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM discovered_kids WHERE id = %s", (suggestion_id,))
            row = cursor.fetchone()
            return dict(row) if row else None

    def purge_old_discovery_telemetry(self, days: int = 90) -> int:
        """Hard-delete discovery_telemetry rows older than `days` days.
        System-wide, from the nightly scheduler.

        §2.4 catalog: datetime('now', ?) -> (NOW() AT TIME ZONE 'UTC') +
        %s::interval."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM discovery_telemetry "
                "WHERE created_at < (NOW() AT TIME ZONE 'UTC') + %s::interval",
                (f'-{int(days)} days',),
            )
            return cursor.rowcount

    def expire_old_discovered_kids(self, user_id: str, days: int = 14) -> int:
        """Auto-dismiss pending discovered_kid suggestions whose
        last_seen is older than N days."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE discovered_kids
                   SET status = 'dismissed'
                   WHERE user_id = %s
                     AND status = 'pending'
                     AND last_seen <= (NOW() AT TIME ZONE 'UTC') + %s::interval""",
                (user_id, f'-{int(days)} days'),
            )
            return cursor.rowcount

    def get_distinct_pending_child_names(self, user_id: str) -> List[str]:
        """Every distinct non-empty child_name across this user's
        pending_events (for auto-discovery of kids with only historical
        mentions)."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT DISTINCT child_name FROM pending_events
                   WHERE user_id = %s AND child_name IS NOT NULL AND child_name != ''""",
                (user_id,),
            )
            results = []
            for row in cursor.fetchall():
                name = (row[0] or '').strip()
                if name and name.lower() not in ('family', 'both', 'unknown'):
                    results.append(name)
            return results


    # ============ LEARNED_SENDERS / SENDER_KID_BINDINGS ============

    def upsert_learned_sender(self, user_id: str, domain: str,
                              classification: str) -> None:
        """Bind a sender domain to a classification, or increment its
        confidence if the same binding already exists. A different
        classification REPLACES and resets confidence to 1."""
        domain = (domain or '').strip().lower()
        if not domain or not classification:
            return
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT id, classification FROM learned_senders WHERE user_id = %s AND domain = %s",
                (user_id, domain),
            )
            row = cursor.fetchone()
            if row:
                if row['classification'] == classification:
                    cursor.execute(
                        "UPDATE learned_senders SET confidence = confidence + 1, "
                        "last_seen = CURRENT_TIMESTAMP WHERE id = %s",
                        (row['id'],),
                    )
                else:
                    cursor.execute(
                        "UPDATE learned_senders SET classification = %s, confidence = 1, "
                        "last_seen = CURRENT_TIMESTAMP WHERE id = %s",
                        (classification, row['id']),
                    )
            else:
                cursor.execute(
                    "INSERT INTO learned_senders (user_id, domain, classification) "
                    "VALUES (%s, %s, %s)",
                    (user_id, domain, classification),
                )

    def get_learned_sender(self, user_id: str, domain: str) -> Optional[Dict]:
        """Look up a binding by exact domain (case-insensitive)."""
        domain = (domain or '').strip().lower()
        if not domain:
            return None
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM learned_senders WHERE user_id = %s AND domain = %s",
                (user_id, domain),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def list_learned_senders(self, user_id: str) -> List[Dict]:
        """Return every learned sender binding for a user, newest first."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM learned_senders WHERE user_id = %s "
                "ORDER BY last_seen DESC",
                (user_id,),
            )
            return [dict(r) for r in cursor.fetchall()]

    def list_sender_kid_bindings_grouped(
        self, user_id: str, limit: int = 30
    ) -> List[Dict]:
        """Fetch sender-kid bindings for a user, grouped by domain, with
        binding-strength logic applied. See database.py's docstring for
        the full mode/threshold rationale — pure Python grouping over an
        already-translated-pattern SELECT, no new gotchas."""
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    """SELECT domain, kid_name, correction_count,
                              created_at, last_corrected_at
                       FROM sender_kid_bindings
                       WHERE user_id = %s
                       ORDER BY domain ASC, last_corrected_at DESC""",
                    (user_id,),
                )
                rows = [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            print(f"[Bindings] list_sender_kid_bindings_grouped failed: {e}")
            return []

        by_domain: Dict[str, List[Dict]] = {}
        for row in rows:
            d = (row.get('domain') or '').strip().lower()
            if not d:
                continue
            by_domain.setdefault(d, []).append(row)

        results = []
        for domain, group in by_domain.items():
            kids = [(r.get('kid_name') or '').strip() for r in group]
            most_recent = max((str(r.get('last_corrected_at') or '')) for r in group)

            if len(group) >= 2:
                mode = 'multi'
                default_kid = None
            else:
                sorted_group = sorted(
                    group,
                    key=lambda r: (
                        -(r.get('correction_count') or 0),
                        str(r.get('created_at') or ''),
                    ),
                )
                mode = 'single'
                default_kid = (sorted_group[0].get('kid_name') or '').strip() or None

            results.append({
                'domain': domain,
                'mode': mode,
                'default_kid': default_kid,
                'kids': kids,
                'last_corrected_at': most_recent,
            })

        results.sort(key=lambda r: r['last_corrected_at'], reverse=True)
        return results[:limit]

    def get_user_corrected_bindings(self, user_id: str) -> Dict[str, set]:
        """Map of {domain_lower: {kid_name, ...}} for USER-CORRECTED
        bindings only (source='correction'). Fail-open to {}."""
        out: Dict[str, set] = {}
        if not user_id:
            return out
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT domain, kid_name FROM sender_kid_bindings
                       WHERE user_id = %s
                         AND (source = 'correction' OR source IS NULL)""",
                    (user_id,),
                )
                for domain, kid_name in cursor.fetchall():
                    d = (domain or '').strip().lower()
                    k = (kid_name or '').strip()
                    if d and k:
                        out.setdefault(d, set()).add(k)
        except Exception as e:
            print(f"[Bindings] get_user_corrected_bindings failed: {e}")
            return {}
        return out

    def delete_learned_sender(self, user_id: str, domain: str) -> int:
        """Remove a single binding (admin tool). Returns rows deleted."""
        domain = (domain or '').strip().lower()
        if not domain:
            return 0
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM learned_senders WHERE user_id = %s AND domain = %s",
                (user_id, domain),
            )
            return cursor.rowcount

    # ============ LEARNED_MARKETING_SENDERS ============

    def get_active_marketing_domains(self, user_id: str = None) -> set:
        """Domains this account's learner has confirmed as marketing.

        No account means no learned domains.
        """
        uid = str(user_id or '').strip()
        if not uid or uid == '__quarantine__':
            return set()
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT domain FROM learned_marketing_senders "
                "WHERE status = 'active' AND user_id = %s",
                (uid,),
            )
            rows = cursor.fetchall()
            return {r[0] for r in rows}

    def get_cleared_marketing_domains(self, user_id: str = None) -> set:
        """Domains this account has exonerated — sticky, never re-flag."""
        uid = str(user_id or '').strip()
        if not uid or uid == '__quarantine__':
            return set()
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT domain FROM learned_marketing_senders "
                "WHERE status = 'cleared' AND user_id = %s",
                (uid,),
            )
            rows = cursor.fetchall()
            return {r[0] for r in rows}

    def upsert_learned_marketing_sender(self, domain: str, *, status: str,
                                        score: int = 0, reason: str = '',
                                        sample_subjects: str = '',
                                        user_count: int = 0,
                                        family_events: int = 0,
                                        user_id: str = None) -> None:
        """Insert/update one account's learned marketing sender."""
        domain = (domain or '').strip().lower()
        uid = str(user_id or '').strip()
        if not domain or not uid or uid == '__quarantine__':
            return
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO learned_marketing_senders
                       (user_id, domain, status, score, reason, sample_subjects,
                        user_count, family_events, first_flagged_at, last_evaluated_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                   ON CONFLICT(user_id, domain) DO UPDATE SET
                       status = excluded.status,
                       score = excluded.score,
                       reason = excluded.reason,
                       sample_subjects = excluded.sample_subjects,
                       user_count = excluded.user_count,
                       family_events = excluded.family_events,
                       last_evaluated_at = CURRENT_TIMESTAMP""",
                (uid, domain, status, score, reason, '',
                 user_count, family_events),
            )

    def clear_marketing_sender(self, domain: str, reason: str = 'manual',
                               user_id: str = None) -> int:
        """Exonerate a domain for this account. Returns rows touched."""
        domain = (domain or '').strip().lower()
        uid = str(user_id or '').strip()
        if not domain or not uid or uid == '__quarantine__':
            return 0
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO learned_marketing_senders
                       (user_id, domain, status, reason)
                   VALUES (%s, %s, 'cleared', %s)
                   ON CONFLICT(user_id, domain) DO UPDATE SET
                       status = 'cleared', reason = excluded.reason,
                       last_evaluated_at = CURRENT_TIMESTAMP""",
                (uid, domain, f'cleared: {reason}'[:80]),
            )
            return cursor.rowcount

    def activate_marketing_sender(self, domain: str, reason: str = 'manual',
                                  user_id: str = None) -> int:
        """Promote this account's reviewed shadow row. Never resurrects
        a cleared sender."""
        domain = (domain or '').strip().lower()
        uid = str(user_id or '').strip()
        if not domain or not uid or uid == '__quarantine__':
            return 0
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE learned_marketing_senders
                       SET status = 'active', reason = %s,
                           last_evaluated_at = CURRENT_TIMESTAMP
                   WHERE user_id = %s AND domain = %s AND status != 'cleared'""",
                (f'activated: {reason}'[:80], uid, domain),
            )
            return cursor.rowcount

    def list_learned_marketing_senders(self, user_id: str = None) -> List[Dict]:
        """Rows for the audit endpoint. One account when an id is given."""
        uid = str(user_id or '').strip()
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            if uid:
                cursor.execute(
                    "SELECT * FROM learned_marketing_senders WHERE user_id = %s "
                    "ORDER BY status, score DESC",
                    (uid,),
                )
            else:
                cursor.execute(
                    "SELECT * FROM learned_marketing_senders "
                    "ORDER BY status, score DESC"
                )
            return [dict(r) for r in cursor.fetchall()]


    # ============ SENDER_KID_SIGNALS (writers) ============

    def log_sender_kid_signals(
        self,
        user_id: str,
        sender_domain: str,
        email_id: str,
        signals: List[Dict],
    ) -> int:
        """Persist signals extracted from one email. Returns rows
        inserted. §2.3: INSERT OR IGNORE -> ON CONFLICT DO NOTHING,
        targeting the table's UNIQUE(user_id, email_id, sender_domain,
        signal_kind, signal_value)."""
        if not user_id or not sender_domain or not email_id or not signals:
            return 0
        inserted = 0
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                for sig in signals:
                    kind = (sig.get('kind') or '').strip()
                    value = (sig.get('value') or '').strip()
                    if not kind or not value:
                        continue
                    kid_match = sig.get('kid_match')
                    try:
                        cursor.execute(
                            """INSERT INTO sender_kid_signals
                               (user_id, sender_domain, email_id, signal_kind,
                                signal_value, kid_match)
                               VALUES (%s, %s, %s, %s, %s, %s)
                               ON CONFLICT (user_id, email_id, sender_domain, signal_kind, signal_value)
                               DO NOTHING""",
                            (user_id, sender_domain.lower(), email_id, kind,
                             value, kid_match),
                        )
                        if cursor.rowcount > 0:
                            inserted += 1
                    except Exception as e:
                        print(f"[log_sender_kid_signals] one-row fail: {e}")
        except Exception as e:
            print(f"[log_sender_kid_signals] batch failed: {e}")
        return inserted

    def list_sender_kid_quotes(
        self,
        user_id: str,
        sender_address: str,
        cutoff=None,
    ):
        """Prior salutation/grade/class quotes from THIS full address.

        Joins processed_emails.sender so we never key on domain. kid_name
        votes are excluded. Fail-open to []. Same contract as database.py."""
        if not user_id or not sender_address:
            return []
        try:
            from attribution_signals import (
                extract_sender_address, sender_memory_cutoff,
            )
            addr = extract_sender_address(sender_address) or (
                sender_address or '').strip().lower()
            if '@' not in addr:
                return []
            cut = cutoff or sender_memory_cutoff()
            cut_s = cut.isoformat() if hasattr(cut, 'isoformat') else str(cut)
        except Exception as e:
            print(f"[list_sender_kid_quotes] setup failed: {e}")
            return []
        out = []
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT s.signal_kind, s.signal_value, s.kid_match,
                              s.created_at, p.sender
                       FROM sender_kid_signals s
                       JOIN processed_emails p
                         ON p.user_id = s.user_id AND p.email_id = s.email_id
                       WHERE s.user_id = %s
                         AND s.signal_kind IN ('salutation', 'grade', 'class_id')
                         AND s.created_at::date >= %s::date""",
                    (user_id, cut_s),
                )
                rows = cursor.fetchall() or []
            for r in rows:
                try:
                    from attribution_signals import extract_sender_address
                    sender = r['sender'] if isinstance(r, dict) else r[4]
                    kind = r['signal_kind'] if isinstance(r, dict) else r[0]
                    value = r['signal_value'] if isinstance(r, dict) else r[1]
                    kid = r['kid_match'] if isinstance(r, dict) else r[2]
                    created = r['created_at'] if isinstance(r, dict) else r[3]
                    if extract_sender_address(sender or '') != addr:
                        continue
                    out.append({
                        'kind': kind,
                        'value': value,
                        'kid_match': kid,
                        'created_at': created,
                    })
                except Exception:
                    continue
        except Exception as e:
            print(f"[list_sender_kid_quotes] query failed: {e}")
            return []
        return out

    def aggregate_sender_kid_signals(
        self,
        user_id: str,
        sender_domain: Optional[str] = None,
        lookback_days: int = 365,
    ) -> List[Dict]:
        """Roll signals up into per-(sender_domain) summaries, recency-
        weighted. See database.py's docstring for the full weighting
        rationale and return-shape contract.

        §2.4 catalog: date(created_at) >= date('now', ?) -> created_at::date
        >= ((NOW() AT TIME ZONE 'UTC') + %s::interval)::date (both sides
        genuinely `date`-typed). julianday('now') - julianday(created_at)
        (day-diff-from-now, used inline in the CASE weighting) ->
        EXTRACT(EPOCH FROM ((NOW() AT TIME ZONE 'UTC') - created_at)) /
        86400."""
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                params = [user_id, f'-{int(lookback_days)} days']
                where = (
                    "WHERE user_id = %s AND created_at::date >= "
                    "((NOW() AT TIME ZONE 'UTC') + %s::interval)::date"
                )
                if sender_domain:
                    where += " AND sender_domain = %s"
                    params.append(sender_domain.lower())
                cursor.execute(
                    f"""SELECT sender_domain, signal_kind, signal_value,
                              kid_match,
                              COUNT(*) AS n_raw,
                              SUM(
                                CASE
                                  WHEN EXTRACT(EPOCH FROM ((NOW() AT TIME ZONE 'UTC') - created_at)) / 86400 <= 30  THEN 1.0
                                  WHEN EXTRACT(EPOCH FROM ((NOW() AT TIME ZONE 'UTC') - created_at)) / 86400 <= 90  THEN 0.5
                                  WHEN EXTRACT(EPOCH FROM ((NOW() AT TIME ZONE 'UTC') - created_at)) / 86400 <= 180 THEN 0.2
                                  ELSE 0.1
                                END
                              ) AS n_weighted,
                              COUNT(DISTINCT email_id) AS distinct_emails
                       FROM sender_kid_signals
                       {where}
                       GROUP BY sender_domain, signal_kind, signal_value, kid_match""",
                    tuple(params),
                )
                rows = cursor.fetchall()
        except Exception as e:
            print(f"[aggregate_sender_kid_signals] failed: {e}")
            return []

        per_sender: Dict[str, Dict] = {}
        for r in rows:
            sd = r['sender_domain']
            if sd not in per_sender:
                per_sender[sd] = {
                    'sender_domain': sd,
                    'total_signals': 0,
                    'distinct_emails': 0,
                    'kid_counts': {},
                    'dominant_kid': None,
                    'dominant_share': 0.0,
                    'ambiguous_signals': 0.0,
                }
            bucket = per_sender[sd]
            bucket['total_signals'] += r['n_raw']
            bucket['distinct_emails'] = max(
                bucket['distinct_emails'], r['distinct_emails']
            )
            n_weighted = float(r['n_weighted'] or 0)
            if r['kid_match']:
                bucket['kid_counts'][r['kid_match']] = (
                    bucket['kid_counts'].get(r['kid_match'], 0.0) + n_weighted
                )
            else:
                bucket['ambiguous_signals'] += n_weighted

        for sd, bucket in per_sender.items():
            kc = bucket['kid_counts']
            resolved_total = sum(kc.values())
            if resolved_total == 0:
                continue
            top_kid = max(kc, key=kc.get)
            bucket['dominant_kid'] = top_kid
            bucket['dominant_share'] = kc[top_kid] / resolved_total

        return list(per_sender.values())

    def auto_bind_sender_from_signals(
        self,
        user_id: str,
        sender_domain: str,
        kid_name: str,
        evidence_signal_count: int,
    ) -> bool:
        """Write or update an auto-binding from the aggregator. Respects
        the firewall: NEVER overwrites a row whose source is
        'correction'."""
        if not user_id or not sender_domain or not kid_name:
            return False
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    """SELECT source FROM sender_kid_bindings
                       WHERE user_id = %s AND domain = %s AND kid_name = %s""",
                    (user_id, sender_domain.lower(), kid_name),
                )
                existing = cursor.fetchone()
                if existing and (existing['source'] or 'correction') == 'correction':
                    return False
                cursor.execute(
                    """INSERT INTO sender_kid_bindings
                       (user_id, domain, kid_name, correction_count,
                        last_corrected_at, source)
                       VALUES (%s, %s, %s, %s, CURRENT_TIMESTAMP, 'auto')
                       ON CONFLICT(user_id, domain, kid_name) DO UPDATE SET
                         correction_count = excluded.correction_count,
                         last_corrected_at = CURRENT_TIMESTAMP,
                         source = 'auto'""",
                    (user_id, sender_domain.lower(), kid_name,
                     evidence_signal_count),
                )
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[auto_bind_sender_from_signals] failed: {e}")
            return False

    def log_attribution_correction(self, user_id: str, item_id: str,
                                   item_kind: str, source_email_id: str,
                                   sender_domain: str, field_changed: str,
                                   from_value: str = None, to_value: str = None,
                                   parser_confidence_at_time: float = None,
                                   sender_lock_applied: bool = False) -> None:
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO attribution_corrections
                       (user_id, item_id, item_kind, source_email_id,
                        sender_domain, field_changed, from_value, to_value,
                        parser_confidence_at_time, sender_lock_applied)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (user_id, item_id, item_kind, source_email_id or '',
                     (sender_domain or '').lower(), field_changed,
                     from_value, to_value,
                     parser_confidence_at_time,
                     1 if sender_lock_applied else 0),
                )
        except Exception as e:
            print(f"[DB] log_attribution_correction failed: {e}")

    def log_classification_outcome(self, user_id: str, source_email_id: str,
                                   sender_domain: str, classifier_decision: str,
                                   classifier_confidence: float = None,
                                   items_extracted_count: int = 0) -> None:
        """INSERT ... ON CONFLICT DO NOTHING on the unique (user_id,
        source_email_id) index so re-scans don't dupe (§2.3: INSERT OR
        IGNORE -> ON CONFLICT DO NOTHING)."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO classification_outcomes
                       (user_id, source_email_id, sender_domain,
                        classifier_decision, classifier_confidence,
                        items_extracted_count)
                       VALUES (%s, %s, %s, %s, %s, %s)
                       ON CONFLICT (user_id, source_email_id) DO NOTHING""",
                    (user_id, source_email_id,
                     (sender_domain or '').lower(),
                     classifier_decision,
                     classifier_confidence,
                     items_extracted_count or 0),
                )
        except Exception as e:
            print(f"[DB] log_classification_outcome failed: {e}")

    def propagate_kid_correction(self, user_id: str, item: Dict,
                                 from_kid: str, to_kid: str) -> Dict[str, int]:
        """A3 entity write-back. Propagates a Fix-It reassignment to
        extracted_entities (decrement from_kid, +3 boost to_kid),
        learned_senders (bind domain -> kid_relevant), and
        sender_kid_bindings (routing prior). See database.py's docstring
        for the full write-by-write rationale. All writes best-effort.

        §2.23 (new): the extracted_entities upsert's `mention_count =
        mention_count + 3` needed the target table name prefixed
        (`extracted_entities.mention_count + 3`) — a bare unqualified
        column reference in an ON CONFLICT DO UPDATE SET clause is
        genuinely AMBIGUOUS in Postgres (not just a style choice) when
        that column also exists on the implicit `excluded` pseudo-row,
        which it always does for any INSERT-shaped column. Confirmed
        directly: the bare form raises `AmbiguousColumn`. This is
        different from (and easy to conflate with) §2.3's `excluded.col`
        note — that's about the RIGHT side of `col = excluded.col`
        (already unambiguous); this is about self-referential arithmetic
        (`col = col + n`) reading the TARGET table's CURRENT value, which
        needs explicit qualification."""
        summary = {
            'entities_decremented': 0,
            'entities_boosted': 0,
            'sender_bound': 0,
            'activities_updated': 0,
            'binding_written': 0,
        }
        if not user_id or not from_kid or not to_kid:
            return summary
        from_kid = self._canonicalize_for_write(
            user_id, from_kid, log_prefix='propagate_kid_correction.from'
        )
        to_kid = self._canonicalize_for_write(
            user_id, to_kid, log_prefix='propagate_kid_correction.to'
        )
        if from_kid.strip().lower() == to_kid.strip().lower():
            return summary

        source_email_id = (item.get('source_email_id') or '').strip()
        sender = (item.get('source_sender') or item.get('sender') or '').strip().lower()

        domain = ''
        if '@' in sender:
            tail = sender.rsplit('@', 1)[-1]
            domain = tail.rstrip('>').strip()
        elif '<' in sender and '>' in sender:
            inner = sender.split('<', 1)[-1].rstrip('>').strip()
            if '@' in inner:
                domain = inner.rsplit('@', 1)[-1]

        if source_email_id:
            try:
                with self._connection() as conn:
                    cursor = self._dict_cursor(conn)
                    cursor.execute(
                        """SELECT id, entity_type, name, name_normalized,
                                  role_hint, mention_count
                           FROM extracted_entities
                           WHERE user_id = %s AND child_name = %s
                             AND source_email_id = %s""",
                        (user_id, from_kid, source_email_id),
                    )
                    rows = [dict(r) for r in cursor.fetchall()]

                for row in rows:
                    new_count = max(1, (row['mention_count'] or 1) - 1)
                    with self._connection() as conn:
                        cursor = conn.cursor()
                        cursor.execute(
                            "UPDATE extracted_entities SET mention_count = %s, "
                            "last_seen = CURRENT_TIMESTAMP WHERE id = %s",
                            (new_count, row['id']),
                        )
                    summary['entities_decremented'] += 1

                    new_id = str(uuid.uuid4())
                    with self._connection() as conn:
                        cursor = conn.cursor()
                        cursor.execute(
                            """INSERT INTO extracted_entities
                               (id, user_id, child_name, entity_type, name,
                                name_normalized, role_hint, source_email_id,
                                mention_count)
                               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                               ON CONFLICT(user_id, child_name, entity_type, name_normalized)
                               DO UPDATE SET
                                 mention_count = extracted_entities.mention_count + 3,
                                 last_seen = CURRENT_TIMESTAMP,
                                 source_email_id = COALESCE(excluded.source_email_id, extracted_entities.source_email_id)""",
                            (new_id, user_id, to_kid, row['entity_type'],
                             row['name'], row['name_normalized'],
                             row['role_hint'], source_email_id, 3),
                        )
                    summary['entities_boosted'] += 1
            except Exception as e:
                print(f"[A3] extracted_entities propagation failed: {e}")

        if domain:
            try:
                with self._connection() as conn:
                    cursor = self._dict_cursor(conn)
                    cursor.execute(
                        "SELECT id, classification, confidence FROM learned_senders "
                        "WHERE user_id = %s AND domain = %s",
                        (user_id, domain),
                    )
                    existing = cursor.fetchone()
                    if existing:
                        if existing['classification'] == 'skip':
                            cursor.execute(
                                "UPDATE learned_senders "
                                "SET classification = 'kid_relevant', "
                                "    confidence = 1, last_seen = CURRENT_TIMESTAMP "
                                "WHERE id = %s",
                                (existing['id'],),
                            )
                        else:
                            cursor.execute(
                                "UPDATE learned_senders "
                                "SET confidence = confidence + 1, "
                                "    last_seen = CURRENT_TIMESTAMP "
                                "WHERE id = %s",
                                (existing['id'],),
                            )
                    else:
                        cursor.execute(
                            "INSERT INTO learned_senders "
                            "(user_id, domain, classification, confidence) "
                            "VALUES (%s, %s, 'kid_relevant', 1)",
                            (user_id, domain),
                        )
                summary['sender_bound'] = 1
            except Exception as e:
                print(f"[A3] learned_senders bind failed: {e}")

        if domain and to_kid:
            try:
                with self._connection() as conn:
                    cursor = self._dict_cursor(conn)
                    cursor.execute(
                        "SELECT id FROM sender_kid_bindings "
                        "WHERE user_id = %s AND domain = %s "
                        "  AND LOWER(kid_name) = LOWER(%s)",
                        (user_id, domain, to_kid),
                    )
                    existing = cursor.fetchone()
                    if existing:
                        cursor.execute(
                            "UPDATE sender_kid_bindings SET "
                            "    correction_count = correction_count + 1, "
                            "    last_corrected_at = CURRENT_TIMESTAMP "
                            "WHERE id = %s",
                            (existing['id'],),
                        )
                    else:
                        cursor.execute(
                            "INSERT INTO sender_kid_bindings "
                            "    (user_id, domain, kid_name) "
                            "VALUES (%s, %s, %s)",
                            (user_id, domain, to_kid),
                        )
                summary['binding_written'] = 1
            except Exception as e:
                print(f"[A3] sender_kid_bindings write failed: {e}")

        return summary

    def resolve_classification_outcomes(self, observation_days: int = 7) -> Dict[str, int]:
        """Nightly resolver. Passing a real Python datetime as the bound
        cutoff parameter works identically to SQLite here — no
        isoformat()-vs-stored-format mismatch (§2.4-adjacent): psycopg2
        adapts a native datetime to the wire format directly, and SQLite's
        own (deprecated) default datetime adapter also produces a
        space-separated string, so both backends compare chronologically
        correct. Distinct from get_pending_drips/get_abandoned_billing_
        eligible_users, which explicitly call .isoformat() (T-separated)
        and hit the lexical-comparison trap under SQLite."""
        cutoff = datetime.now() - timedelta(days=observation_days)

        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT id, user_id, source_email_id, items_extracted_count
                   FROM classification_outcomes
                   WHERE observation_window_closed_at IS NULL
                     AND created_at < %s""",
                (cutoff,),
            )
            rows = [dict(r) for r in cursor.fetchall()]

        summary = {
            'rows_resolved': 0,
            'no_action': 0, 'confirmed': 0, 'rejected': 0,
            'corrected': 0, 'mixed': 0,
        }

        for row in rows:
            user_id = row['user_id']
            sei = row['source_email_id']
            items_count = row['items_extracted_count'] or 0

            confirmed = rejected = edit_count = 0
            last_at = None

            with self._connection() as conn:
                c = self._dict_cursor(conn)

                c.execute(
                    """SELECT
                         COALESCE(SUM(CASE WHEN done = 1 AND dismissed_at IS NULL THEN 1 ELSE 0 END), 0) AS c,
                         COALESCE(SUM(CASE WHEN dismissed_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS r,
                         MAX(COALESCE(done_at, dismissed_at)) AS last_at
                       FROM action_items
                       WHERE user_id = %s AND source_email_id = %s""",
                    (user_id, sei),
                )
                a = c.fetchone()
                confirmed += a['c'] or 0
                rejected += a['r'] or 0
                if a['last_at']:
                    last_at = a['last_at']

                c.execute(
                    """SELECT
                         COALESCE(SUM(CASE WHEN confirmed = 1 AND dismissed_at IS NULL THEN 1 ELSE 0 END), 0) AS c,
                         COALESCE(SUM(CASE WHEN dismissed_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS r,
                         MAX(dismissed_at) AS last_at
                       FROM pending_events
                       WHERE user_id = %s AND source_email_id = %s""",
                    (user_id, sei),
                )
                e = c.fetchone()
                confirmed += e['c'] or 0
                rejected += e['r'] or 0
                if e['last_at'] and (not last_at or e['last_at'] > last_at):
                    last_at = e['last_at']

                c.execute(
                    """SELECT COALESCE(COUNT(*), 0) AS n,
                              MAX(created_at) AS last_at
                       FROM attribution_corrections
                       WHERE user_id = %s AND source_email_id = %s""",
                    (user_id, sei),
                )
                cc = c.fetchone()
                edit_count = cc['n'] or 0
                if cc['last_at'] and (not last_at or cc['last_at'] > last_at):
                    last_at = cc['last_at']

            action_kinds = []
            if confirmed > 0: action_kinds.append('confirmed')
            if rejected > 0: action_kinds.append('rejected')
            if edit_count > 0: action_kinds.append('corrected')

            if items_count == 0 or len(action_kinds) == 0:
                user_action = 'no_action'
            elif len(action_kinds) == 1:
                user_action = action_kinds[0]
            else:
                user_action = 'mixed'

            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """UPDATE classification_outcomes
                       SET user_action = %s, user_action_at = %s,
                           observation_window_closed_at = CURRENT_TIMESTAMP
                       WHERE id = %s""",
                    (user_action, last_at, row['id']),
                )
            summary['rows_resolved'] += 1
            summary[user_action] = summary.get(user_action, 0) + 1

        return summary

    # ============ EVENT_ENTITIES / ENTITY_LINKS (Phase 0 rebuild) ============

    def get_entities_for_user(self, user_id: str, entity_kind: str = None,
                              block_key: str = None) -> List[Dict]:
        sql = "SELECT * FROM event_entities WHERE user_id = %s"
        params: list = [user_id]
        if entity_kind:
            sql += " AND entity_kind = %s"
            params.append(entity_kind)
        if block_key is not None:
            sql += " AND block_key = %s"
            params.append(block_key)
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(sql, params)
            return [dict(r) for r in cursor.fetchall()]

    def create_entity(self, user_id: str, title: str, entity_kind: str,
                      event_date: str = None, org_domain: str = None,
                      kids: List[str] = None, activity_type: str = None,
                      block_key: str = None, source_email_ids: List[str] = None,
                      household_id: str = None) -> str:
        entity_id = str(uuid.uuid4())
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO event_entities
                   (entity_id, user_id, household_id, title, entity_kind,
                    event_date, org_domain, kids, activity_type, block_key,
                    source_email_ids, mention_count, first_seen, last_seen)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1,
                           CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)""",
                (entity_id, user_id, household_id, title, entity_kind,
                 (event_date or None), (org_domain or None),
                 json.dumps(sorted(set(kids or []))),
                 (activity_type or None), (block_key or None),
                 json.dumps(sorted(set(source_email_ids or [])))),
            )
        return entity_id

    def accumulate_entity(self, entity_id: str, *, title: str = None,
                          event_date: str = None, org_domain: str = None,
                          kids: List[str] = None, activity_type: str = None,
                          source_email_ids: List[str] = None) -> None:
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM event_entities WHERE entity_id = %s",
                            (entity_id,))
            row = cursor.fetchone()
            if not row:
                return
            row = dict(row)
            new_title = row.get('title') or ''
            if title and len(title) > len(new_title):
                new_title = title
            cur_kids = set(json.loads(row.get('kids') or '[]'))
            for k in (kids or []):
                if k and k.strip().lower() not in ('family', 'unknown', ''):
                    cur_kids.add(k.strip())
            cur_srcs = set(json.loads(row.get('source_email_ids') or '[]'))
            for s in (source_email_ids or []):
                if s:
                    cur_srcs.add(s)
            cursor.execute(
                """UPDATE event_entities SET
                       title = %s,
                       event_date = COALESCE(event_date, %s),
                       org_domain = COALESCE(org_domain, %s),
                       activity_type = COALESCE(activity_type, %s),
                       kids = %s,
                       source_email_ids = %s,
                       mention_count = mention_count + 1,
                       last_seen = CURRENT_TIMESTAMP
                   WHERE entity_id = %s""",
                (new_title, (event_date or None), (org_domain or None),
                 (activity_type or None),
                 json.dumps(sorted(cur_kids)),
                 json.dumps(sorted(cur_srcs)), entity_id),
            )

    def update_entity_date(self, entity_id: str, new_date: str,
                           source_email_id: str = None) -> None:
        new_day = (new_date or '')[:10]
        if not new_day:
            return
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM event_entities WHERE entity_id = %s",
                            (entity_id,))
            row = cursor.fetchone()
            if not row:
                return
            row = dict(row)
            bk = row.get('block_key') or ''
            new_bk = bk
            parts = bk.split('|')
            if len(parts) >= 3:
                parts[1] = new_day
                new_bk = '|'.join(parts)
            srcs = set(json.loads(row.get('source_email_ids') or '[]'))
            if source_email_id:
                srcs.add(source_email_id)
            cursor.execute(
                """UPDATE event_entities SET
                       event_date = %s,
                       block_key = %s,
                       source_email_ids = %s,
                       last_seen = CURRENT_TIMESTAMP
                   WHERE entity_id = %s""",
                (new_day, new_bk, json.dumps(sorted(srcs)), entity_id))

    def link_item_to_entity(self, entity_id: str, user_id: str,
                            item_kind: str, item_id: str) -> bool:
        src_table = 'pending_events' if item_kind == 'event' else 'action_items'
        src_pk = 'event_id' if item_kind == 'event' else 'item_id'
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM entity_links WHERE item_kind = %s AND item_id = %s",
                (item_kind, item_id))
            already = cursor.fetchone() is not None
            cursor.execute(
                """INSERT INTO entity_links
                   (entity_id, user_id, item_kind, item_id)
                   VALUES (%s, %s, %s, %s)
                   ON CONFLICT (item_kind, item_id) DO NOTHING""",
                (entity_id, user_id, item_kind, item_id))
            cursor.execute(
                "UPDATE entity_links SET entity_id = %s, linked_at = CURRENT_TIMESTAMP "
                "WHERE item_kind = %s AND item_id = %s",
                (entity_id, item_kind, item_id))
            cursor.execute(
                f"UPDATE {src_table} SET canonical_id = %s WHERE {src_pk} = %s",
                (entity_id, item_id))
        return not already

    def set_entity_block_key(self, entity_id: str, block_key: str) -> None:
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE event_entities SET block_key = %s WHERE entity_id = %s",
                (block_key, entity_id))

    def get_links_for_entity(self, entity_id: str) -> List[Dict]:
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM entity_links WHERE entity_id = %s",
                            (entity_id,))
            return [dict(r) for r in cursor.fetchall()]

    # ============ EXTRACTED_ENTITIES (sender->kid routing priors) ============

    def upsert_extracted_entity(self, user_id: str, child_name: str,
                                entity_type: str, name: str,
                                role_hint: str = None,
                                source_email_id: str = None) -> str:
        if not name or not entity_type:
            return ''
        if entity_type not in ('person', 'place', 'activity', 'season_period'):
            return ''
        name_clean = name.strip()
        if not name_clean:
            return ''
        normalized = name_clean.lower()
        kid = (child_name or 'Family').strip() or 'Family'
        kid = self._canonicalize_for_write(
            user_id, kid, log_prefix='upsert_extracted_entity'
        )
        if ',' in kid:
            _last_id = ''
            _seen = set()
            for _part in kid.split(','):
                _toks = _part.strip().split()
                if not _toks:
                    continue
                _first = _toks[0]
                if _first.lower() in _seen:
                    continue
                _seen.add(_first.lower())
                _last_id = self.upsert_extracted_entity(
                    user_id, _first, entity_type, name,
                    role_hint=role_hint, source_email_id=source_email_id)
            return _last_id
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT id FROM extracted_entities
                   WHERE user_id = %s AND child_name = %s
                     AND entity_type = %s AND name_normalized = %s""",
                (user_id, kid, entity_type, normalized),
            )
            row = cursor.fetchone()
            if row:
                cursor.execute(
                    """UPDATE extracted_entities
                       SET mention_count = mention_count + 1,
                           last_seen = CURRENT_TIMESTAMP,
                           role_hint = COALESCE(%s, role_hint),
                           source_email_id = COALESCE(%s, source_email_id)
                       WHERE id = %s""",
                    (role_hint, source_email_id, row[0]),
                )
                return row[0]
            new_id = str(uuid.uuid4())
            cursor.execute(
                """INSERT INTO extracted_entities
                   (id, user_id, child_name, entity_type, name, name_normalized,
                    role_hint, source_email_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (new_id, user_id, kid, entity_type, name_clean, normalized,
                 role_hint, source_email_id),
            )
            return new_id

    def list_entities_for_child(self, user_id: str, child_name: str,
                                entity_type: str = None,
                                limit: int = 50) -> List[Dict]:
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            query = "SELECT * FROM extracted_entities WHERE user_id = %s AND child_name = %s"
            params: list = [user_id, child_name]
            if entity_type:
                query += " AND entity_type = %s"
                params.append(entity_type)
            query += " ORDER BY mention_count DESC, last_seen DESC LIMIT %s"
            params.append(limit)
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    def count_entities_for_child(self, user_id: str, child_name: str) -> Dict:
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT entity_type, COUNT(*) FROM extracted_entities
                   WHERE user_id = %s AND child_name = %s
                   GROUP BY entity_type""",
                (user_id, child_name),
            )
            return {row[0]: row[1] for row in cursor.fetchall()}

    # ============ SCAN_JOBS ============

    def create_scan_job(self, user_id: str) -> str:
        job_id = str(uuid.uuid4())
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO scan_jobs (id, user_id, status) VALUES (%s, %s, 'pending')",
                (job_id, user_id)
            )
        return job_id

    def update_scan_job(self, job_id: str, status: str, results: dict = None, error: str = None):
        with self._connection() as conn:
            cursor = conn.cursor()
            completed_at = datetime.now() if status in ('complete', 'failed') else None
            results_json = json.dumps(results) if results else None
            cursor.execute(
                """UPDATE scan_jobs
                   SET status = %s, results = %s, error = %s, completed_at = %s
                   WHERE id = %s""",
                (status, results_json, error, completed_at, job_id)
            )

    def get_scan_job(self, job_id: str) -> Optional[Dict]:
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM scan_jobs WHERE id = %s", (job_id,))
            row = cursor.fetchone()
            if row:
                result = dict(row)
                if result.get('results'):
                    result['results'] = json.loads(result['results'])
                return result
            return None

    # get_latest_scan_results (the Inbox Scan Preview feature's data read)
    # and cleanup_scan_jobs were both removed from database.py 2026-09-16
    # ("Retire legacy scan and repair paths", `739bf224`, which also
    # deleted templates/scan_preview.html and most of smart_scanner.py's
    # legacy paths); removed here to match (2026-09-19, Postgres-twin
    # restore session). scan_jobs the table is
    # still live (created, inserted, updated, selected elsewhere) -- only
    # this one maintenance sweep is gone.

    # ============ PDF_RETRY_QUEUE ============

    def enqueue_pdf_retry(self, user_id: str, gmail_id: str):
        if not user_id or not gmail_id:
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO pdf_retry_queue (user_id, gmail_id) "
                    "VALUES (%s, %s) ON CONFLICT (user_id, gmail_id) DO NOTHING",
                    (user_id, gmail_id))
        except Exception as e:
            print(f"[DB] enqueue_pdf_retry failed: {e}")

    def list_pdf_retry(self, user_id: str, max_attempts: int = 3):
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT gmail_id FROM pdf_retry_queue "
                    "WHERE user_id = %s AND attempts < %s ORDER BY created_at",
                    (user_id, max_attempts))
                return [r[0] for r in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] list_pdf_retry failed: {e}")
            return []

    def bump_pdf_retry(self, user_id: str, gmail_id: str):
        if not user_id or not gmail_id:
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE pdf_retry_queue SET attempts = attempts + 1, "
                    "last_attempt_at = CURRENT_TIMESTAMP "
                    "WHERE user_id = %s AND gmail_id = %s", (user_id, gmail_id))
        except Exception as e:
            print(f"[DB] bump_pdf_retry failed: {e}")

    def dequeue_pdf_retry(self, user_id: str, gmail_id: str):
        if not user_id or not gmail_id:
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM pdf_retry_queue WHERE user_id = %s AND gmail_id = %s",
                    (user_id, gmail_id))
        except Exception as e:
            print(f"[DB] dequeue_pdf_retry failed: {e}")

    # ============ CAMP_BACKFILL_QUEUE ============

    # §2.24 catalog: literal '%' in a LIKE pattern must be escaped as '%%'
    # whenever the query is executed WITH bound parameters — psycopg2 uses
    # Python %-style string substitution to splice in %s placeholders, so an
    # un-escaped '%camp%' is misread as a formatting directive ("tuple index
    # out of range") the instant a params tuple is passed. SQLite's ? paramstyle
    # has no such collision, so this only surfaces on the Postgres side.
    _CAMP_EMAIL_WHERE = (
        "source_email_id IS NOT NULL AND source_email_id != '' "
        "AND (lower(activity_type) = 'camp' "
        "     OR lower(source_sender) LIKE '%%camp%%' "
        "     OR lower(source_subject) LIKE '%%camp%%')")

    _CAMP_PROCESSED_WHERE = (
        "email_id IS NOT NULL AND email_id != '' "
        "AND (lower(sender) LIKE '%%camp%%' OR lower(subject) LIKE '%%camp%%')")

    _CAMP_BACKFILL_MAX_ATTEMPTS = 3

    def list_camp_email_ids(self, user_id: str):
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"SELECT DISTINCT source_email_id FROM pending_events "
                    f"WHERE user_id = %s AND {self._CAMP_EMAIL_WHERE} "
                    f"UNION "
                    f"SELECT DISTINCT email_id FROM processed_emails "
                    f"WHERE user_id = %s AND {self._CAMP_PROCESSED_WHERE}",
                    (user_id, user_id))
                return [r[0] for r in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] list_camp_email_ids failed: {e}")
            return []

    def list_camp_users(self):
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT u.id, u.email, COUNT(DISTINCT c.gid) AS n "
                    "FROM users u JOIN ("
                    "  SELECT user_id, source_email_id AS gid FROM pending_events "
                    f"   WHERE {self._CAMP_EMAIL_WHERE} "
                    "  UNION "
                    "  SELECT user_id, email_id AS gid FROM processed_emails "
                    f"   WHERE {self._CAMP_PROCESSED_WHERE} "
                    ") c ON c.user_id = u.id "
                    "GROUP BY u.id, u.email ORDER BY n DESC")
                return [(r[0], r[1], r[2]) for r in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] list_camp_users failed: {e}")
            return []

    def list_camp_emails_with_meta(self, user_id: str):
        if not user_id:
            return []
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT source_email_id AS gid, COALESCE(source_sender,'') AS snd, "
                    "       COALESCE(source_subject,'') AS subj "
                    f"FROM pending_events WHERE user_id = %s AND {self._CAMP_EMAIL_WHERE} "
                    "UNION "
                    "SELECT email_id AS gid, COALESCE(sender,'') AS snd, "
                    "       COALESCE(subject,'') AS subj "
                    f"FROM processed_emails WHERE user_id = %s AND {self._CAMP_PROCESSED_WHERE}",
                    (user_id, user_id))
                rows = cursor.fetchall()
            seen, out = set(), []
            for gid, snd, subj in rows:
                if gid in seen:
                    continue
                seen.add(gid)
                out.append((gid, snd, subj))
            return out
        except Exception as e:
            print(f"[DB] list_camp_emails_with_meta failed: {e}")
            return []

    def enqueue_camp_backfill(self, user_id: str, gmail_id: str):
        if not user_id or not gmail_id:
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO camp_backfill_queue (user_id, gmail_id) "
                    "VALUES (%s, %s) ON CONFLICT (user_id, gmail_id) DO NOTHING",
                    (user_id, gmail_id))
        except Exception as e:
            print(f"[DB] enqueue_camp_backfill failed: {e}")

    def claim_camp_backfill_batch(self, limit: int = 12):
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT user_id, gmail_id FROM camp_backfill_queue "
                    "WHERE status = 'pending' AND attempts < %s "
                    "ORDER BY updated_at LIMIT %s",
                    (self._CAMP_BACKFILL_MAX_ATTEMPTS, int(limit)))
                rows = cursor.fetchall()
                for uid, gid in rows:
                    cursor.execute(
                        "UPDATE camp_backfill_queue SET attempts = attempts + 1, "
                        "updated_at = CURRENT_TIMESTAMP "
                        "WHERE user_id = %s AND gmail_id = %s", (uid, gid))
                return [(r[0], r[1]) for r in rows]
        except Exception as e:
            print(f"[DB] claim_camp_backfill_batch failed: {e}")
            return []

    def mark_camp_backfill(self, user_id: str, gmail_id: str, status: str):
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE camp_backfill_queue SET status = %s, "
                    "updated_at = CURRENT_TIMESTAMP "
                    "WHERE user_id = %s AND gmail_id = %s", (status, user_id, gmail_id))
        except Exception as e:
            print(f"[DB] mark_camp_backfill failed: {e}")

    def camp_backfill_counts(self):
        out = {'pending': 0, 'done': 0, 'error': 0, 'stalled': 0, 'total': 0}
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT status, COUNT(*) FROM camp_backfill_queue GROUP BY status")
                for status, n in cursor.fetchall():
                    out['total'] += n
                    if status in out:
                        out[status] += n
                cursor.execute(
                    "SELECT COUNT(*) FROM camp_backfill_queue "
                    "WHERE status = 'pending' AND attempts >= %s",
                    (self._CAMP_BACKFILL_MAX_ATTEMPTS,))
                out['stalled'] = cursor.fetchone()[0]
                out['pending'] = max(0, out['pending'] - out['stalled'])
        except Exception as e:
            print(f"[DB] camp_backfill_counts failed: {e}")
        return out

    def reset_camp_backfill(self):
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM camp_backfill_queue")
        except Exception as e:
            print(f"[DB] reset_camp_backfill failed: {e}")

    def backfill_child_programs_from_camp(self) -> int:
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT id, camp FROM children "
                "WHERE programs IS NULL AND camp IS NOT NULL AND camp != ''"
            )
            rows = cursor.fetchall()
            n = 0
            for r in rows:
                names = [c.strip() for c in (r['camp'] or '').split(',') if c.strip()]
                if not names:
                    continue
                progs = [{'name': nm, 'type': 'day_camp'} for nm in names]
                cursor.execute(
                    "UPDATE children SET programs = %s WHERE id = %s",
                    (json.dumps(progs), r['id'])
                )
                n += 1
            if n:
                print(f"[DB Migration] Backfilled programs from camp for {n} child row(s)")
            return n

    # ============ PENDING_FORM_SUBMISSIONS ============

    def stash_pending_form(self, token: str, target_url: str,
                            form_data: Dict) -> bool:
        try:
            payload = json.dumps(form_data) if form_data else '{}'
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO pending_form_submissions
                       (token, target_url, form_data_json)
                       VALUES (%s, %s, %s)""",
                    (token, target_url, payload),
                )
            return True
        except Exception as e:
            print(f"[DB] stash_pending_form failed: {e}")
            return False

    def consume_pending_form(self, token: str,
                              max_age_minutes: int = 15) -> Optional[Dict]:
        try:
            cutoff = datetime.utcnow() - timedelta(minutes=max_age_minutes)
            cutoff_str = cutoff.strftime('%Y-%m-%d %H:%M:%S')
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT token, target_url, form_data_json, created_at "
                    "FROM pending_form_submissions WHERE token = %s",
                    (token,),
                )
                row = cursor.fetchone()
                if not row:
                    return None
                cursor.execute(
                    "DELETE FROM pending_form_submissions WHERE token = %s",
                    (token,),
                )
                created_at = row['created_at']
                # Postgres returns a real datetime for TIMESTAMP columns
                # (SQLite returns the raw stored string) — cast to str for
                # the same lexical cutoff comparison both backends use.
                if created_at and str(created_at) < cutoff_str:
                    return None  # expired
                form_data = json.loads(row['form_data_json'] or '{}')
                return {
                    'target_url': row['target_url'],
                    'form_data': form_data,
                }
        except Exception as e:
            print(f"[DB] consume_pending_form failed: {e}")
            return None

    def cleanup_expired_pending_forms(self, max_age_minutes: int = 15) -> int:
        try:
            cutoff = datetime.utcnow() - timedelta(minutes=max_age_minutes)
            cutoff_str = cutoff.strftime('%Y-%m-%d %H:%M:%S')
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "DELETE FROM pending_form_submissions WHERE created_at < %s",
                    (cutoff_str,),
                )
                return cursor.rowcount or 0
        except Exception as e:
            print(f"[DB] cleanup_expired_pending_forms failed: {e}")
            return 0

    # ============ SURVEY (in-digest school-recap survey) ============

    def mark_survey_answered(self, user_id: str, answer: str,
                             days_per_kid: dict = None) -> bool:
        ans = (answer or '').strip().lower()
        if ans not in ('yes', 'no', 'sometimes'):
            return False
        days_json = json.dumps(days_per_kid) if days_per_kid else None
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE users
                   SET receives_school_weekly_recap = %s,
                       school_recap_days_per_kid = %s,
                       survey_answered_at = CURRENT_TIMESTAMP
                   WHERE id = %s""",
                (ans, days_json, user_id),
            )
            return cursor.rowcount > 0

    def mark_survey_dismissed(self, user_id: str) -> bool:
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET survey_dismissed_at = CURRENT_TIMESTAMP WHERE id = %s",
                (user_id,),
            )
            return cursor.rowcount > 0

    def get_survey_state(self, user_id: str) -> dict:
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT receives_school_weekly_recap, school_recap_days_per_kid,
                          survey_answered_at, survey_dismissed_at
                   FROM users WHERE id = %s""",
                (user_id,),
            )
            row = cursor.fetchone()
            if not row:
                return {'answered_at': None, 'dismissed_at': None, 'answer': None, 'days_per_kid': None}
            d = dict(row)
            days = None
            if d.get('school_recap_days_per_kid'):
                try:
                    days = json.loads(d['school_recap_days_per_kid'])
                except Exception:
                    days = None
            return {
                'answered_at': d.get('survey_answered_at'),
                'dismissed_at': d.get('survey_dismissed_at'),
                'answer': d.get('receives_school_weekly_recap'),
                'days_per_kid': days,
            }

    # ============ GRADE ADVANCE ============

    def advance_child_grade(self, child_id: str) -> Optional[int]:
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT grade FROM children WHERE id = %s", (child_id,))
            row = cursor.fetchone()
            if row is None:
                return None
            cur = coerce_stored_grade(row['grade'])
            if not isinstance(cur, int) or cur < 0 or cur >= 12:
                return None
            new_grade = cur + 1
            new_text = _grade_int_to_current_grade_text(new_grade)
            cursor.execute(
                "UPDATE children SET grade = %s, current_grade = %s, "
                "grade_confirmed_at = CURRENT_TIMESTAMP WHERE id = %s",
                (new_grade, new_text, child_id),
            )
            return new_grade

    # ---- September grade AUTO-ADVANCE (admin batch) ----

    GRADE_ADVANCE_IDEMPOTENCE_DAYS = 305

    def plan_grade_advance_for_child(self, child: Dict, now=None) -> Optional[Dict]:
        """PURE planner — identical logic to database.py's, so both
        backends can never disagree on the plan; only execute_grade_advance_
        for_child differs (that one writes)."""
        now = now or datetime.now()
        name = (child.get('name') or '').strip()
        first = name.split()[0] if name else ''
        grade = coerce_stored_grade(child.get('grade'))
        school = (child.get('school') or '').strip()
        base = {
            'child_id': child.get('id'),
            'name': name,
            'first_name': first,
            'old_grade': grade,
            'old_label': grade_label_for(grade),
            'school': school,
        }

        def _skip(reason):
            d = dict(base)
            d.update({'new_grade': grade, 'new_grade_text': None,
                      'new_label': grade_label_for(grade),
                      'skipped': True, 'skip_reason': reason})
            return d

        def _recent(stamp):
            s = (stamp or '')
            if not isinstance(s, str):
                s = str(s)
            s = s.strip()
            if not s:
                return False
            dt = None
            try:
                dt = datetime.strptime(s[:19], '%Y-%m-%d %H:%M:%S')
            except ValueError:
                try:
                    dt = datetime.strptime(s[:10], '%Y-%m-%d')
                except ValueError:
                    dt = None
            return dt is not None and (now - dt) < timedelta(
                days=self.GRADE_ADVANCE_IDEMPOTENCE_DAYS)

        if not name:
            return None  # nameless row — nothing to advance or announce
        if grade is None:
            return _skip('grade_unknown')
        if grade <= -3:
            return _skip('not_in_school_yet')
        # Idempotence: already auto-advanced recently -> skip (re-run no-op).
        if _recent(child.get('grade_advanced_at')):
            return _skip('already_advanced_this_season')
        # A parent who set the grade in Settings this season already put it at the
        # correct current-year value — advancing +1 would over-shoot. Skip.
        if _recent(child.get('grade_confirmed_at')):
            return _skip('parent_confirmed_this_season')
        if grade >= 12:
            return _skip('at_top_grade')
        if not (-2 <= grade <= 11):
            return _skip('out_of_range')

        new_grade = grade + 1
        d = dict(base)
        d.update({
            'new_grade': new_grade,
            'new_grade_text': _grade_int_to_current_grade_text_full(new_grade),
            'new_label': grade_label_for(new_grade),
            'skipped': False,
            'skip_reason': None,
        })
        return d

    def execute_grade_advance_for_child(self, plan: Dict) -> bool:
        if not plan or plan.get('skipped') or not plan.get('child_id'):
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE children SET grade = %s, current_grade = %s, "
                "grade_advanced_at = CURRENT_TIMESTAMP WHERE id = %s",
                (plan['new_grade'], plan.get('new_grade_text'),
                 plan['child_id']),
            )
            return cursor.rowcount > 0

    # ============ CRITIC/JUDGE REVIEW SWEEPS + DATE DEMOTE/RESTORE ============

    _SWEEP_MARKER_COLS = frozenset({'critic_reviewed_at', 'judge_reviewed_at'})

    def get_renderable_items_for_critic_sweep(self, user_id: str,
                                              limit: int = 40,
                                              marker_col: str = 'critic_reviewed_at') -> dict:
        out = {'events': [], 'actions': []}
        if limit <= 0:
            return out
        if marker_col not in self._SWEEP_MARKER_COLS:
            print(f"[DB] get_renderable_items_for_critic_sweep: "
                  f"rejected marker_col={marker_col!r} (not whitelisted)")
            return out
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    f"""SELECT * FROM pending_events
                       WHERE user_id = %s
                         AND dismissed_at IS NULL
                         AND hidden_at IS NULL
                         AND {marker_col} IS NULL
                       ORDER BY created_at ASC
                       LIMIT %s""",
                    (user_id, int(limit)))
                out['events'] = [dict(r) for r in cursor.fetchall()]
                remaining = int(limit) - len(out['events'])
                if remaining > 0:
                    cursor.execute(
                        f"""SELECT * FROM action_items
                           WHERE user_id = %s
                             AND dismissed_at IS NULL
                             AND (done IS NULL OR done = 0)
                             AND hidden_at IS NULL
                             AND {marker_col} IS NULL
                           ORDER BY created_at ASC
                           LIMIT %s""",
                        (user_id, remaining))
                    out['actions'] = [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] get_renderable_items_for_critic_sweep failed: {e}")
        return out

    def count_unreviewed_renderable_items(self, user_id: str) -> int:
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """SELECT
                         (SELECT COUNT(*) FROM pending_events
                          WHERE user_id = %s AND dismissed_at IS NULL
                            AND hidden_at IS NULL AND critic_reviewed_at IS NULL)
                       + (SELECT COUNT(*) FROM action_items
                          WHERE user_id = %s AND dismissed_at IS NULL
                            AND (done IS NULL OR done = 0)
                            AND hidden_at IS NULL AND critic_reviewed_at IS NULL)""",
                    (user_id, user_id))
                return int(cursor.fetchone()[0] or 0)
        except Exception as e:
            print(f"[DB] count_unreviewed_renderable_items failed: {e}")
            return 0

    def mark_event_critic_reviewed(self, user_id: str, event_id: str) -> bool:
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE pending_events SET critic_reviewed_at = %s "
                    "WHERE event_id = %s AND user_id = %s",
                    (datetime.now(), event_id, user_id))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] mark_event_critic_reviewed failed: {e}")
            return False

    def mark_action_critic_reviewed(self, user_id: str, item_id: str) -> bool:
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE action_items SET critic_reviewed_at = %s "
                    "WHERE item_id = %s AND user_id = %s",
                    (datetime.now(), item_id, user_id))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] mark_action_critic_reviewed failed: {e}")
            return False

    def mark_event_judge_reviewed(self, user_id: str, event_id: str) -> bool:
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE pending_events SET judge_reviewed_at = %s "
                    "WHERE event_id = %s AND user_id = %s",
                    (datetime.now(), event_id, user_id))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] mark_event_judge_reviewed failed: {e}")
            return False

    def mark_action_judge_reviewed(self, user_id: str, item_id: str) -> bool:
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE action_items SET judge_reviewed_at = %s "
                    "WHERE item_id = %s AND user_id = %s",
                    (datetime.now(), item_id, user_id))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] mark_action_judge_reviewed failed: {e}")
            return False

    def demote_event_dateless(self, user_id: str, event_id: str) -> bool:
        """REVERSIBLE demote (2026-06-13 never-destroy fix) — see the SQLite
        docstring for the full rationale. Postgres evaluates every SET
        right-hand side against the pre-update row within a single UPDATE
        statement too (same as SQLite), so the CASE-guarded stash still
        captures the true original start_time even though the same
        statement also clears it."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE pending_events "
                    "SET demoted_start_time = CASE "
                    "        WHEN demoted_start_time IS NULL OR demoted_start_time = '' "
                    "        THEN start_time ELSE demoted_start_time END, "
                    "    demoted_end_time = CASE "
                    "        WHEN demoted_end_time IS NULL THEN end_time "
                    "        ELSE demoted_end_time END, "
                    "    start_time = '', end_time = NULL, all_day = 0, "
                    "    critic_reviewed_at = %s "
                    "WHERE event_id = %s AND user_id = %s "
                    "  AND dismissed_at IS NULL AND user_unhidden_at IS NULL",
                    (datetime.now(), event_id, user_id))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] demote_event_dateless failed: {e}")
            return False

    def restore_event_date(self, user_id: str, event_id: str) -> bool:
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE pending_events "
                    "SET start_time = demoted_start_time, "
                    "    end_time = demoted_end_time, "
                    "    demoted_start_time = NULL, demoted_end_time = NULL "
                    "WHERE event_id = %s AND user_id = %s "
                    "  AND demoted_start_time IS NOT NULL "
                    "  AND demoted_start_time != ''",
                    (event_id, user_id))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] restore_event_date failed: {e}")
            return False

    def demote_action_dateless(self, user_id: str, item_id: str) -> bool:
        # parent_actionable = 1 rides in the SAME statement as the deadline
        # null, deliberately — an undated action renders only when
        # todo_promotion.on_your_list_member passes it (parent_actionable == 1),
        # so nulling alone is a silent delete. Mirrors database.py; see the
        # docstring there and the invariant block in todo_promotion.py.
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE action_items "
                    "SET demoted_deadline = CASE "
                    "        WHEN demoted_deadline IS NULL OR demoted_deadline = '' "
                    "        THEN deadline ELSE demoted_deadline END, "
                    "    deadline = NULL, parent_actionable = 1, "
                    "    critic_reviewed_at = %s "
                    "WHERE item_id = %s AND user_id = %s "
                    "  AND dismissed_at IS NULL AND user_unhidden_at IS NULL",
                    (datetime.now(), item_id, user_id))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] demote_action_dateless failed: {e}")
            return False

    def restore_action_date(self, user_id: str, item_id: str) -> bool:
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE action_items "
                    "SET deadline = demoted_deadline, demoted_deadline = NULL "
                    "WHERE item_id = %s AND user_id = %s "
                    "  AND demoted_deadline IS NOT NULL "
                    "  AND demoted_deadline != ''",
                    (item_id, user_id))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] restore_action_date failed: {e}")
            return False

    # ============ HIDDEN ITEMS (digest footer + judge-relevance surface) ============

    def get_hidden_judge_relevance_rows(self, days: int = 30, limit: int = 500,
                                        user_id: str = None) -> list:
        """Mirrors database.py. The action_items half used to select a
        source_sender column that table has never had on EITHER backend, so it
        raised, and the shared try/except meant this method silently returned
        EVENTS ONLY — the reason judge_relevance ACTION hides were invisible to
        every shadow. Fixed on both backends 2026-08-02 (the judge over-drop
        remediation needs the action rows). The two SELECTs now sit in separate
        connections, which on Postgres also stops one failing statement from
        poisoning the other with 'current transaction is aborted'."""
        from database import judge_hide_window_start
        out = []
        since = judge_hide_window_start(days)
        if not since:
            return out
        _uf = " AND user_id = %s" if user_id else ""
        _args_e = [since] + ([user_id] if user_id else []) + [int(limit)]
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    f"""SELECT event_id AS id, title, child_name, source_sender,
                              source_subject, description, start_time, user_id
                       FROM pending_events
                       WHERE hidden_reason = 'judge_relevance'
                         AND hidden_at IS NOT NULL AND hidden_at >= %s
                         AND dismissed_at IS NULL{_uf}
                       ORDER BY hidden_at DESC LIMIT %s""",
                    _args_e)
                for r in cursor.fetchall():
                    out.append({'kind': 'event', 'id': r['id'], 'title': r['title'],
                                'child': r['child_name'], 'sender': r['source_sender'],
                                'subject': r['source_subject'],
                                'description': r['description'],
                                'date': r['start_time'], 'user_id': r['user_id']})
        except Exception as e:
            print(f"[DB] get_hidden_judge_relevance_rows (events) failed: {e}")
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    f"""SELECT item_id AS id, task AS title, child_name,
                              source_subject, deadline, user_id
                       FROM action_items
                       WHERE hidden_reason = 'judge_relevance'
                         AND hidden_at IS NOT NULL AND hidden_at >= %s
                         AND dismissed_at IS NULL{_uf}
                       ORDER BY hidden_at DESC LIMIT %s""",
                    _args_e)
                for r in cursor.fetchall():
                    out.append({'kind': 'action', 'id': r['id'], 'title': r['title'],
                                'child': r['child_name'], 'sender': '',
                                'subject': r['source_subject'],
                                'description': r['title'],
                                'date': r['deadline'], 'user_id': r['user_id']})
        except Exception as e:
            print(f"[DB] get_hidden_judge_relevance_rows (actions) failed: {e}")
        return out

    def get_hidden_family_noise_events(self, days: int = 60, limit: int = 800,
                                       user_id: str = None) -> list:
        """Mirrors database.py — currently-hidden EVENTS with hidden_reason
        exactly 'family_noise', for the FAMILY_NOISE_SUBJECT_RULE A/B replay."""
        from database import judge_hide_window_start
        out = []
        since = judge_hide_window_start(days)
        if not since:
            return out
        _uf = " AND user_id = %s" if user_id else ""
        _args = [since] + ([user_id] if user_id else []) + [int(limit)]
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    f"""SELECT event_id, title, child_name, source_sender,
                              source_subject, description, activity_type,
                              start_time, user_id, hidden_at
                       FROM pending_events
                       WHERE hidden_reason = 'family_noise'
                         AND hidden_at IS NOT NULL AND hidden_at >= %s
                         AND dismissed_at IS NULL{_uf}
                       ORDER BY hidden_at DESC LIMIT %s""",
                    _args)
                for r in cursor.fetchall():
                    out.append({'event_id': r['event_id'], 'title': r['title'],
                                'child_name': r['child_name'],
                                'source_sender': r['source_sender'],
                                'source_subject': r['source_subject'],
                                'description': r['description'],
                                'activity_type': r['activity_type'],
                                'start_time': r['start_time'],
                                'user_id': r['user_id'],
                                'hidden_at': r['hidden_at']})
        except Exception as e:
            print(f"[DB] get_hidden_family_noise_events failed: {e}")
        return out

    def get_oldest_judge_relevance_hidden_at(self, user_id: str = None) -> str:
        """Mirrors database.py: the earliest hidden_at across currently-hidden,
        non-dismissed 'judge_relevance' rows, window ignored. '' when none.
        One MIN() per table, each in its own connection so a failure on one
        cannot poison the other's transaction. Fail-safe -> ''."""
        oldest = ''
        for table in ('pending_events', 'action_items'):
            try:
                with self._connection() as conn:
                    cursor = conn.cursor()
                    _uf = " AND user_id = %s" if user_id else ""
                    cursor.execute(
                        f"""SELECT MIN(hidden_at) FROM {table}
                            WHERE hidden_reason = 'judge_relevance'
                              AND hidden_at IS NOT NULL
                              AND dismissed_at IS NULL{_uf}""",
                        ([user_id] if user_id else []))
                    row = cursor.fetchone()
                    val = str(row[0]) if row and row[0] else ''
                    if val and (not oldest or val < oldest):
                        oldest = val
            except Exception as e:  # noqa: BLE001 — one table must not abort
                print(f"[DB] get_oldest_judge_relevance_hidden_at "
                      f"({table}) failed: {e}")
        return oldest

    def get_hidden_judge_relevance_actions(self, user_id: str = None,
                                           limit: int = None,
                                           after_hidden_at: str = None,
                                           after_id: str = None) -> list:
        """Mirrors database.py — the item-1 replay population (ACTION rows
        still hidden with reason exactly 'judge_relevance'). No lookback
        window; `(done IS NULL OR done = 0)` matches the render queries;
        (hidden_at, item_id) cursor pagination, not offset. Fail-safe -> []."""
        out = []
        where = [
            "hidden_reason = 'judge_relevance'",
            "hidden_at IS NOT NULL",
            "dismissed_at IS NULL",
            "(done IS NULL OR done = 0)",
        ]
        args = []
        if user_id:
            where.append("user_id = %s")
            args.append(user_id)
        if after_hidden_at is not None:
            where.append(
                "(hidden_at > %s OR (hidden_at = %s AND item_id > %s))")
            args += [after_hidden_at, after_hidden_at, after_id or '']
        _lim = ""
        if limit:
            _lim = " LIMIT %s"
            args.append(int(limit))
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    f"""SELECT item_id AS id, task AS title, child_name,
                              source_subject, deadline, hidden_at, user_id
                       FROM action_items
                       WHERE {' AND '.join(where)}
                       ORDER BY hidden_at ASC, item_id ASC{_lim}""",
                    args)
                for r in cursor.fetchall():
                    out.append({'kind': 'action', 'id': r['id'],
                                'title': r['title'], 'child': r['child_name'],
                                'subject': r['source_subject'],
                                'date': r['deadline'],
                                'hidden_at': str(r['hidden_at'] or ''),
                                'user_id': r['user_id']})
        except Exception as e:
            print(f"[DB] get_hidden_judge_relevance_actions failed: {e}")
        return out

    def count_hidden_judge_relevance_actions(self, user_id: str = None) -> int:
        """Mirrors database.py: COUNT(*) over the same replay predicate.
        Fail-safe -> -1 (an unreadable count must never read as 'done')."""
        try:
            _uf = " AND user_id = %s" if user_id else ""
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT COUNT(*) FROM action_items
                       WHERE hidden_reason = 'judge_relevance'
                         AND hidden_at IS NOT NULL
                         AND dismissed_at IS NULL
                         AND (done IS NULL OR done = 0){_uf}""",
                    ([user_id] if user_id else []))
                row = cursor.fetchone()
                return int(row[0]) if row else -1
        except Exception as e:  # noqa: BLE001 — reporting only, never raise
            print(f"[DB] count_hidden_judge_relevance_actions failed: {e}")
            return -1

    def unhide_judge_replay_actions(self, targets: list, chunk: int = 200) -> dict:
        """Mirrors database.py: guarded un-hide of an EXPLICIT list of ACTION
        rows the railed judge kept. All five guards re-checked inside the
        UPDATE's own WHERE. Un-hide only; never deletes, never hides, never
        widens beyond the ids passed in. Fail-open per chunk."""
        res = {'requested': len(targets or []), 'unhidden': 0,
               'skipped_not_found': 0, 'skipped_wrong_reason': 0,
               'skipped_dismissed': 0, 'skipped_done': 0,
               'skipped_already_clear': 0, 'errors': 0, 'rows': []}
        targets = list(targets or [])
        step = max(1, int(chunk or 200))
        for start in range(0, len(targets), step):
            batch = targets[start:start + step]
            try:
                with self._connection() as conn:
                    cur = self._dict_cursor(conn)
                    for t in batch:
                        rid = t.get('id')
                        uid = t.get('user_id')
                        if not rid or not uid:
                            res['skipped_not_found'] += 1
                            continue
                        cur.execute(
                            "SELECT hidden_at, hidden_reason, dismissed_at, "
                            "done FROM action_items "
                            "WHERE item_id = %s AND user_id = %s",
                            (rid, uid))
                        row = cur.fetchone()
                        if row is None:
                            res['skipped_not_found'] += 1
                            continue
                        if row['dismissed_at'] is not None:
                            res['skipped_dismissed'] += 1
                            continue
                        if row['done']:
                            res['skipped_done'] += 1
                            continue
                        if row['hidden_reason'] is None and row['hidden_at'] is None:
                            res['skipped_already_clear'] += 1
                            continue
                        if row['hidden_reason'] != 'judge_relevance' \
                                or row['hidden_at'] is None:
                            res['skipped_wrong_reason'] += 1
                            continue
                        cur.execute(
                            "UPDATE action_items SET hidden_at = NULL, "
                            "hidden_reason = NULL, user_unhidden_at = %s, "
                            "user_unhidden_source = %s "
                            "WHERE item_id = %s AND user_id = %s "
                            "  AND hidden_reason = 'judge_relevance' "
                            "  AND hidden_at IS NOT NULL "
                            "  AND dismissed_at IS NULL "
                            "  AND (done IS NULL OR done = 0)",
                            (datetime.now(), KEEP_SOURCE_MACHINE, rid, uid))
                        if cur.rowcount > 0:
                            res['unhidden'] += 1
                            res['rows'].append(
                                {'id': rid, 'user_id': uid,
                                 'title': t.get('title'),
                                 'reason': t.get('reason')})
                        else:
                            res['skipped_wrong_reason'] += 1
                    # _connection() commits on clean exit / rolls back on error.
            except Exception as e:    # noqa: BLE001 — one chunk must not abort
                res['errors'] += 1
                print(f"[judge-replay] chunk failed (rows unchanged): {e}")
        return res

    def get_hidden_topics(self, user_id: str, days: int = 30) -> list:
        """§2.24 catalog: the LIKE 'judge_relevance:%' pattern is doubled to
        '%%' since this query runs with bound parameters."""
        out = []
        try:
            since = (datetime.now() - timedelta(days=max(1, int(days)))
                     ).strftime('%Y-%m-%d %H:%M:%S')
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    """SELECT title, child_name FROM pending_events
                       WHERE user_id = %s AND hidden_at IS NOT NULL
                         AND hidden_at >= %s AND dismissed_at IS NULL
                         AND (hidden_reason = 'judge_relevance'
                              OR hidden_reason LIKE 'judge_relevance:%%')""",
                    (user_id, since))
                for r in cursor.fetchall():
                    out.append({'title': r['title'], 'kid': r['child_name'],
                                'kind': 'event'})
                cursor.execute(
                    """SELECT task, child_name FROM action_items
                       WHERE user_id = %s AND hidden_at IS NOT NULL
                         AND hidden_at >= %s AND dismissed_at IS NULL
                         AND (hidden_reason = 'judge_relevance'
                              OR hidden_reason LIKE 'judge_relevance:%%')""",
                    (user_id, since))
                for r in cursor.fetchall():
                    out.append({'title': r['task'], 'kid': r['child_name'],
                                'kind': 'action'})
        except Exception as e:
            print(f"[DB] get_hidden_topics failed: {e}")
        return out

    def get_user_unhidden_topics(self, user_id: str) -> list:
        """Twin of database.Database.get_user_unhidden_topics, including the
        KEEP_PROVENANCE_VETO_ENABLED provenance filter (a NULL source is a row
        stamped before the column existed and still reads as the parent's)."""
        _prov = (" AND (user_unhidden_source IS NULL OR "
                 f"user_unhidden_source = '{KEEP_SOURCE_USER}')"
                 ) if _keep_provenance_veto_enabled() else ""
        out = []
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    f"""SELECT title, child_name FROM pending_events
                        WHERE user_id = %s AND user_unhidden_at IS NOT NULL
                        {_prov}""",
                    (user_id,))
                for r in cursor.fetchall():
                    out.append({'title': r['title'], 'kid': r['child_name'],
                                'kind': 'event'})
                cursor.execute(
                    f"""SELECT task, child_name FROM action_items
                        WHERE user_id = %s AND user_unhidden_at IS NOT NULL
                        {_prov}""",
                    (user_id,))
                for r in cursor.fetchall():
                    out.append({'title': r['task'], 'kid': r['child_name'],
                                'kind': 'action'})
        except Exception as e:
            print(f"[DB] get_user_unhidden_topics failed: {e}")
        return out

    def mass_unhide_topic_rematch(self, execute: bool = False,
                                  user_id: str = None) -> dict:
        res = {'count': 0, 'events': 0, 'actions': 0, 'sample': [],
               'executed': bool(execute)}
        try:
            _uf = " AND user_id = %s" if user_id else ""
            _args = [user_id] if user_id else []
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT title FROM pending_events
                        WHERE hidden_reason = 'judge_relevance:topic_rematch'{_uf}""",
                    _args)
                _ev = [r[0] for r in cursor.fetchall()]
                cursor.execute(
                    f"""SELECT task FROM action_items
                        WHERE hidden_reason = 'judge_relevance:topic_rematch'{_uf}""",
                    _args)
                _ac = [r[0] for r in cursor.fetchall()]
                res['events'] = len(_ev)
                res['actions'] = len(_ac)
                res['count'] = len(_ev) + len(_ac)
                res['sample'] = (_ev + _ac)[:25]
                if execute and res['count']:
                    cursor.execute(
                        f"""UPDATE pending_events
                            SET hidden_at = NULL, hidden_reason = NULL
                            WHERE hidden_reason = 'judge_relevance:topic_rematch'{_uf}""",
                        _args)
                    cursor.execute(
                        f"""UPDATE action_items
                            SET hidden_at = NULL, hidden_reason = NULL
                            WHERE hidden_reason = 'judge_relevance:topic_rematch'{_uf}""",
                        _args)
        except Exception as e:
            print(f"[DB] mass_unhide_topic_rematch failed: {e}")
        return res

    def get_hidden_items_for_user_since(self, user_id: str, since_iso: str,
                                        include_marketing: bool = False) -> dict:
        # Same asymmetry as the SQLite backend, via the SHARED fragment helper
        # so the two cannot drift on which hides stay recoverable:
        # MARKETING_EVENTS_IN_HIDDEN_FOOTER drops the exclusion for EVENTS only.
        # include_marketing=True is the admin left-out audit (every reason).
        out = {'events': [], 'actions': []}
        event_mkt = ('' if include_marketing
                     else _hidden_footer_marketing_sql('event'))
        action_mkt = ('' if include_marketing
                      else "AND (hidden_reason IS NULL OR hidden_reason != 'marketing_sender')")
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    f"""SELECT event_id, title, start_time, end_time, child_name,
                              hidden_at, hidden_reason, source_subject,
                              source_email_id, description
                       FROM pending_events
                       WHERE user_id = %s
                         AND hidden_at IS NOT NULL
                         AND hidden_at >= %s
                         AND dismissed_at IS NULL
                         {event_mkt}
                       ORDER BY hidden_at DESC""",
                    (user_id, since_iso),
                )
                for row in cursor.fetchall():
                    out['events'].append({
                        '_event_id': row['event_id'],
                        'event_id': row['event_id'],
                        'title': row['title'],
                        'date': row['start_time'],
                        'end_date': row['end_time'],
                        'child': row['child_name'],
                        'hidden_at': row['hidden_at'],
                        'hidden_reason': row['hidden_reason'],
                        'source_subject': row['source_subject'],
                        'gmail_id': row['source_email_id'],
                        'description': row['description'],
                    })
                # ACTIONS: exclusion stays in BOTH flag states for the
                # customer footer. Admin audit opts in.
                cursor.execute(
                    f"""SELECT item_id, task, deadline, child_name, item_type,
                              hidden_at, hidden_reason, source_subject,
                              source_email_id
                       FROM action_items
                       WHERE user_id = %s
                         AND hidden_at IS NOT NULL
                         AND hidden_at >= %s
                         AND dismissed_at IS NULL
                         {action_mkt}
                       ORDER BY hidden_at DESC""",
                    (user_id, since_iso),
                )
                for row in cursor.fetchall():
                    out['actions'].append({
                        '_action_id': row['item_id'],
                        'item_id': row['item_id'],
                        'task': row['task'],
                        'deadline': row['deadline'],
                        'child': row['child_name'],
                        'item_type': row['item_type'],
                        'hidden_at': row['hidden_at'],
                        'hidden_reason': row['hidden_reason'],
                        'source_subject': row['source_subject'],
                        'gmail_id': row['source_email_id'],
                    })
        except Exception as e:
            print(f"[DB] get_hidden_items_for_user_since failed: {e}")
        try:
            from family_filters import is_package_pickup_noise as _pkg_noise
            out['actions'] = [a for a in out['actions']
                              if not _pkg_noise(a.get('task') or '')]
        except Exception as _pe:
            print(f"[DB] hidden-box package-pickup filter skipped: {_pe}")
        return out

    def get_event_senders(self, user_id: str, event_ids: list) -> dict:
        """READ-ONLY {event_id: source_sender}. Twin of database.py's method -
        see that docstring for why the /digest/hidden org pill reads senders here
        instead of widening get_hidden_items_for_user_since. Fail-open to {}."""
        ids = [str(i) for i in (event_ids or []) if i]
        if not user_id or not ids:
            return {}
        out = {}
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    """SELECT event_id, source_sender
                       FROM pending_events
                       WHERE user_id = %s AND event_id = ANY(%s)""",
                    (user_id, ids),
                )
                for row in cursor.fetchall():
                    if row['source_sender']:
                        out[row['event_id']] = row['source_sender']
        except Exception as e:
            print(f"[DB] get_event_senders failed: {e}")
            return {}
        return out

    # ============ DIGEST SCHEDULING / BILLING-ELIGIBILITY / MISC ============

    def get_users_due_for_digest(self, current_time: datetime) -> List[Dict]:
        time_str = current_time.strftime('%H:%M')
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT * FROM users
                   WHERE is_active = 1
                   AND onboarding_complete = 1
                   AND digest_time = %s""",
                (time_str,)
            )
            return [dict(row) for row in cursor.fetchall()]

    def get_abandoned_billing_eligible_users(self) -> List[Dict]:
        """Named finding (not fixed here, mirrored faithfully): the SQLite
        original compares created_at (a stored TIMESTAMP-typed column) to a
        Python .isoformat() cutoff string ('T' separator) via lexical TEXT
        comparison — SQLite has no real date type, so this is a plain
        string compare, and the same-day 'T' vs space-separator mismatch
        can misjudge time-of-day within a shared calendar day (the same
        class of divergence as get_pending_drips, flagged separately).
        Under Postgres, comparing a real TIMESTAMP column to a bound text
        parameter parses the ISO string as an actual timestamp and compares
        chronologically — MORE correct here, not a bug this migration
        needs to work around. Not fixed on the SQLite side (out of this
        migration's scope); flagged for the same Phase 3 dual-write
        validation as get_pending_drips."""
        cutoff = (datetime.now() - timedelta(hours=24)).isoformat()
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("""
                SELECT id, email, display_name
                FROM users
                WHERE is_active = 1
                  AND onboarding_complete = 1
                  AND created_at <= %s
                  AND (grandfathered IS NULL OR grandfathered = 0)
                  AND (stripe_customer_id IS NULL OR stripe_customer_id = '')
                  AND abandoned_billing_email_sent_at IS NULL
            """, (cutoff,))
            return complimentary.drop_from([dict(row) for row in cursor.fetchall()])

    def mark_abandoned_billing_email_sent(self, user_id: str):
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET abandoned_billing_email_sent_at = %s WHERE id = %s",
                (datetime.now().isoformat(), user_id)
            )

    def is_user_entitled(self, user_id: str) -> bool:
        """Postgres twin of Database.is_user_entitled. Same predicate (from
        entitlement.entitled_sql), same fail-OPEN contract: unknown user or
        any error returns True."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"SELECT CASE WHEN {_entitled_sql('users', 'postgres')} "
                    f"THEN 1 ELSE 0 END FROM users WHERE id = %s",
                    (user_id,))
                row = cursor.fetchone()
            if row is None:
                return True          # no such user — not ours to gate
            if bool(row[0]):
                return True
            user = self.get_user(user_id)
            return complimentary.is_complimentary((user or {}).get('email'))
        except Exception as e:                       # noqa: BLE001 — fail-open
            print(f"[DB] is_user_entitled failed for {user_id} "
                  f"(treating as entitled): {e}")
            return True

    def is_household_entitled(self, household_id: str) -> bool:
        """Postgres twin of Database.is_household_entitled. Same predicate,
        same widest-of-three-signals logic, same fail-OPEN contract."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    f"""SELECT CASE WHEN (
                              h.stripe_subscription_id IS NOT NULL
                              OR EXISTS (SELECT 1 FROM users u
                                          WHERE u.household_id = h.id
                                            AND (u.is_active IS NULL OR u.is_active = 1)
                                            AND {_entitled_sql('u', 'postgres')})
                        ) THEN 1 ELSE 0 END
                        FROM households h WHERE h.id = %s""",
                    (household_id,))
                row = cursor.fetchone()
                if row is None:
                    return True          # no such household — not ours to gate
                if bool(row[0]):
                    return True
                cursor.execute(
                    "SELECT email FROM users WHERE household_id = %s "
                    "AND (is_active IS NULL OR is_active = 1)",
                    (household_id,))
                return any(complimentary.is_complimentary(m[0])
                           for m in cursor.fetchall())
        except Exception as e:                       # noqa: BLE001 — fail-open
            print(f"[DB] is_household_entitled failed for {household_id} "
                  f"(treating as entitled): {e}")
            return True

    def disengaged_winback_segment(self, days_back: int = 21,
                                    exclude_emails=None) -> Dict:
        """READ-ONLY win-back segment. §2.4 catalog: datetime('now',
        '-N days') (inlined interval) -> (NOW() AT TIME ZONE 'UTC') +
        INTERVAL '-N days'; datetime('now') -> (NOW() AT TIME ZONE 'UTC').
        days_back is a trusted int, embedded directly in the SQL text same
        as the original.

        One extra fix vs the SQLite original: the sort key's
        last_opened_at fallback (`item['last_opened_at'] or ''`) mixes a
        real datetime (Postgres's dict-cursor return for a TIMESTAMP
        column) with a str fallback — comparing datetime to str in a sort
        raises TypeError in Python 3. str()-cast first, same gotcha class
        as list_sender_kid_bindings_grouped's sort key elsewhere in this
        project."""
        exclude = {(e or '').lower().strip() for e in (exclude_emails or [])}
        out = {'open_data_available': True, 'days_back': int(days_back),
               'count': 0, 'segment': []}
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    f"""SELECT u.id AS user_id, u.email AS email,
                              COALESCE(d.sent, 0)   AS sent,
                              COALESCE(d.opened, 0) AS opened,
                              d.last_opened_at      AS last_opened_at
                       FROM users u
                       LEFT JOIN (
                         SELECT user_id,
                                COUNT(*) AS sent,
                                SUM(CASE WHEN opened_at IS NOT NULL THEN 1 ELSE 0 END) AS opened,
                                MAX(opened_at) AS last_opened_at
                         FROM digest_history
                         WHERE sent_at >= (NOW() AT TIME ZONE 'UTC') + INTERVAL '-{int(days_back)} days'
                         GROUP BY user_id
                       ) d ON d.user_id = u.id
                       WHERE u.is_active = 1
                         AND {_entitled_sql('u', 'postgres')}""",
                )
                rows = [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            print(f"[winback_segment] query failed: {e}")
            return out

        segment = []
        for r in rows:
            email = (r.get('email') or '').lower().strip()
            if not email or email in exclude:
                continue
            sent = r.get('sent') or 0
            opened = r.get('opened') or 0
            open_rate = round(100.0 * opened / sent, 1) if sent else 0.0
            if sent == 0:
                reason = (f'No digests sent in the last {int(days_back)} days — '
                          'unengaged (no recent delivery to open).')
            elif opened == 0:
                reason = (f'Received {sent} digest(s) in the last '
                          f'{int(days_back)} days, opened none.')
            else:
                reason = (f'Opened {opened} of {sent} digests '
                          f'({open_rate}% open rate) in the last '
                          f'{int(days_back)} days.')
            segment.append({
                'email': r.get('email'),
                'user_id': r.get('user_id'),
                'sent': sent,
                'opened': opened,
                'open_rate_pct': open_rate,
                'last_opened_at': r.get('last_opened_at'),
                'reason': reason,
            })

        def _rank(item):
            zero_open = 0 if item['opened'] == 0 else 1
            last = item['last_opened_at']
            last = str(last) if last else ''
            return (zero_open, item['open_rate_pct'], last, item['email'] or '')
        segment.sort(key=_rank)

        out['segment'] = segment
        out['count'] = len(segment)
        return out

    def get_digest_content(self, digest_id, user_id: str = None) -> Optional[str]:
        with self._connection() as conn:
            cursor = conn.cursor()
            if user_id:
                cursor.execute(
                    "SELECT digest_content FROM digest_history WHERE id = %s AND user_id = %s",
                    (digest_id, user_id)
                )
            else:
                cursor.execute(
                    "SELECT digest_content FROM digest_history WHERE id = %s",
                    (digest_id,)
                )
            row = cursor.fetchone()
            return row[0] if row else None

    def verify_ownership(self, table: str, record_id, user_id: str) -> bool:
        allowed_tables = {'children', 'watched_senders', 'digest_recipients'}
        if table not in allowed_tables:
            raise ValueError(f"Table '{table}' is not allowed for ownership checks")
        pk_col = 'id'
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"SELECT user_id FROM {table} WHERE {pk_col} = %s",
                (record_id,)
            )
            row = cursor.fetchone()
            if not row:
                return False
            return row[0] == user_id


    # ============ 2026-09-09 TRANSLATION SESSION, BATCH A ============
    # The methods `database.py` grew after the 2026-07-30 translation pass
    # that the letter-send path, the watchdog sweep and the recovery pass
    # reach. Ranked and inventoried in
    # docs/postgres/TRANSLATION_INVENTORY_2026-09-09.md. Same rules as the
    # rest of this file: same signature, same return shape, `?` -> `%s`,
    # datetime('now', ...) -> (NOW() AT TIME ZONE 'UTC') +/- interval,
    # INSERT OR IGNORE/REPLACE -> ON CONFLICT, shared pure-Python predicates
    # imported from database.py by name (measurement-parity rule).

    # ---- watchdog / recovery reads (missed_digest_watchdog, digest_recovery) ----

    def has_digest_job_since(self, user_id: str, since_utc_iso: str,
                             statuses=('success', 'duplicate_blocked'),
                             exclude_triggers=()):
        """Mirror of database.py's has_digest_job_since. `since_utc_iso` is
        the 'YYYY-MM-DD HH:MM:SS' string SQLite's CURRENT_TIMESTAMP writes;
        Postgres coerces that literal against the timestamp column, so the
        same string works on both backends. Fail-soft -> None."""
        try:
            marks = ','.join('%s' for _ in statuses)
            sql = (f"SELECT 1 FROM digest_jobs WHERE user_id = %s "
                   f"AND status IN ({marks}) AND created_at >= %s")
            params = [user_id, *statuses, since_utc_iso]
            skip = tuple(exclude_triggers or ())
            if skip:
                sql += (" AND (trigger_source IS NULL OR trigger_source "
                        f"NOT IN ({','.join('%s' for _ in skip)}))")
                params.extend(skip)
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(sql + " LIMIT 1", params)
                row = cursor.fetchone()
            return row is not None
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[DB] has_digest_job_since failed: {e}")
            return None

    def has_digest_history(self, user_id: str) -> bool:
        """Mirror of database.py's has_digest_history."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM digest_history WHERE user_id = %s LIMIT 1",
                (user_id,))
            row = cursor.fetchone()
        return row is not None

    def count_digest_history(self, user_id: str):
        """Mirror of database.py's count_digest_history. Fail-soft -> None."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT COUNT(*) FROM digest_history WHERE user_id = %s",
                    (user_id,))
                row = cursor.fetchone()
            return int(row[0]) if row else 0
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[DB] count_digest_history failed: {e}")
            return None

    def count_digest_history_since(self, days: int):
        """Mirror of database.py's count_digest_history_since. Fail-soft ->
        None."""
        try:
            cutoff = datetime.utcnow() - timedelta(days=int(days))
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT user_id, COUNT(*) FROM digest_history "
                    "WHERE sent_at >= %s GROUP BY user_id", (cutoff,))
                rows = cursor.fetchall()
            return {str(r[0]): int(r[1]) for r in rows if r[0] is not None}
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[DB] count_digest_history_since failed: {e}")
            return None

    def has_digest_history_for_any(self, user_ids) -> bool:
        """Mirror of database.py's has_digest_history_for_any."""
        ids = list(user_ids or [])
        if not ids:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            qmarks = ','.join('%s' for _ in ids)
            cursor.execute(
                f"SELECT 1 FROM digest_history WHERE user_id IN ({qmarks}) "
                f"LIMIT 1", ids)
            row = cursor.fetchone()
        return row is not None

    def has_running_initial_scan_job(self, user_id: str) -> bool:
        """Mirror of database.py's has_running_initial_scan_job."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM digest_jobs WHERE user_id = %s "
                "AND trigger_source = 'initial_scan' "
                "AND status = 'running' LIMIT 1",
                (user_id,))
            row = cursor.fetchone()
        return row is not None

    def has_running_freeze_build_job(self, user_id: str) -> bool:
        """Mirror of database.py's has_running_freeze_build_job."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM digest_jobs WHERE user_id = %s "
                "AND trigger_source = 'freeze_build' "
                "AND status = 'running' LIMIT 1",
                (user_id,))
            row = cursor.fetchone()
        return row is not None

    def has_successful_initial_scan(self, user_id: str) -> bool:
        """Mirror of database.py's has_successful_initial_scan."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT 1 FROM digest_jobs WHERE user_id = %s "
                "AND trigger_source = 'initial_scan' "
                "AND status = 'success' LIMIT 1",
                (user_id,))
            row = cursor.fetchone()
        return row is not None

    def count_digest_jobs_since(self, user_id: str, trigger_source: str,
                                 since_utc_iso: str, exclude_status: str = None):
        """Mirror of database.py's count_digest_jobs_since. Fail-soft -> None
        so `digest_recovery.attempts_today` can tell an error apart from a
        genuine zero and fail CLOSED (assume attempts are spent)."""
        try:
            sql = ("SELECT COUNT(*) FROM digest_jobs WHERE user_id = %s "
                   "AND trigger_source = %s AND created_at >= %s")
            params = [user_id, trigger_source, since_utc_iso]
            if exclude_status is not None:
                sql += " AND COALESCE(status, '') != %s"
                params.append(exclude_status)
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(sql, params)
                row = cursor.fetchone()
            return int(row[0]) if row else 0
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[DB] count_digest_jobs_since failed: {e}")
            return None

    def has_quality_event_since(self, user_id: str, kind: str,
                                since_utc_iso: str):
        """Dedup-marker read for the missed-digest watchdog. Fail-soft -> None
        so the caller abstains rather than alert-loops."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT 1 FROM digest_quality_events "
                    "WHERE user_id = %s AND kind = %s AND created_at >= %s LIMIT 1",
                    (user_id, kind, since_utc_iso))
                row = cursor.fetchone()
            return row is not None
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[DB] has_quality_event_since failed: {e}")
            return None

    def get_quality_events_for_days(self, day_isos, kinds) -> List[Dict]:
        """digest_quality_events rows of the given kinds created on any of
        the given UTC days ('YYYY-MM-DD'), newest first. date(created_at)
        -> created_at::date. Fail-safe -> []."""
        days = [d for d in (day_isos or []) if d]
        kinds = [k for k in (kinds or []) if k]
        if not days or not kinds:
            return []
        out = []
        try:
            qk = ','.join('%s' for _ in kinds)
            qd = ','.join('%s::date' for _ in days)
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    f"SELECT user_id, user_email, kind, detail, severity, "
                    f"created_at FROM digest_quality_events "
                    f"WHERE kind IN ({qk}) AND created_at::date IN ({qd}) "
                    f"ORDER BY created_at DESC",
                    (*kinds, *days))
                out = [dict(r) for r in cursor.fetchall()]
        except Exception as e:                       # noqa: BLE001 — fail-safe
            print(f"[DB] get_quality_events_for_days failed: {e}")
        return out

    def get_latest_quality_event_by_kind(self, kind: str):
        """Mirror of database.py's get_latest_quality_event_by_kind."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT created_at, severity, detail "
                "FROM digest_quality_events "
                "WHERE kind = %s "
                "ORDER BY created_at DESC LIMIT 1", (kind,))
            row = cursor.fetchone()
            return tuple(row) if row else None

    def get_recent_quality_events_by_kind(self, kind: str, limit: int = 10):
        """Mirror of database.py's get_recent_quality_events_by_kind."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT created_at, severity, detail "
                "FROM digest_quality_events "
                "WHERE kind = %s "
                "ORDER BY created_at DESC LIMIT %s", (kind, limit))
            return [tuple(r) for r in cursor.fetchall()]

    # ---- one-shot email claims on the users row ----

    def claim_signup_confirmation_email(self, user_id: str) -> bool:
        """Atomic one-caller claim, same mechanism as claim_first_digest."""
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET signup_confirmation_email_sent_at = CURRENT_TIMESTAMP "
                "WHERE id = %s AND signup_confirmation_email_sent_at IS NULL",
                (user_id,),
            )
            return cursor.rowcount == 1

    def claim_quiet_start_email(self, user_id: str) -> bool:
        """Atomic one-caller claim for the quiet-start email (digest_sender)."""
        if not user_id:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET quiet_start_email_sent_at = CURRENT_TIMESTAMP "
                "WHERE id = %s AND quiet_start_email_sent_at IS NULL",
                (user_id,),
            )
            return cursor.rowcount == 1

    # ---- parked-letter edit (parked_letter_edit.py) ----

    def update_held_digest_content(self, hold_id, html: str = None,
                                   subject: str = None,
                                   text_body: str = None) -> bool:
        """Replace a still-held row's content; only non-None fields change
        and only while status='held'."""
        sets, params = [], []
        if html is not None:
            sets.append('html = %s')
            params.append(html)
        if subject is not None:
            sets.append('subject = %s')
            params.append(subject)
        if text_body is not None:
            sets.append('text_body = %s')
            params.append(text_body)
        if not sets:
            return False
        params.append(hold_id)
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"UPDATE held_digests SET {', '.join(sets)} "
                "WHERE id = %s AND status = 'held'", params)
            return cursor.rowcount > 0

    # ---- family ledger (smart_scanner, claude_parser, digest_sender) ----

    # One definition on the SQLite side; read through the class so the two
    # backends cannot disagree on what counts as enrollment-grade evidence.
    _LEDGER_ENROLLMENT_KINDS = _SQLiteDatabase._LEDGER_ENROLLMENT_KINDS

    def _household_user_ids(self, user_id: str):
        """(household_id, [member user_ids]); fail-open to the single user."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT household_id FROM users WHERE id = %s", (user_id,))
                row = cursor.fetchone()
                hh = row[0] if row else None
                if not hh:
                    return None, [user_id]
                cursor.execute(
                    "SELECT id FROM users WHERE household_id = %s", (hh,))
                ids = [r[0] for r in cursor.fetchall()]
                return hh, (ids or [user_id])
        except Exception as e:
            print(f"[ledger] household resolve failed (fail-open solo): {e}")
            return None, [user_id]

    def add_ledger_evidence(self, user_id: str, org_key: str,
                            evidence_kind: str, org_domain: str = None,
                            org_name: str = None, evidence_email_id: str = None,
                            evidence_subject: str = None,
                            evidence_sender: str = None, evidence_date=None,
                            kid_name: str = None, strength: float = None,
                            source: str = 'scan') -> bool:
        """Append one evidence row. INSERT OR IGNORE -> bare ON CONFLICT DO
        NOTHING: idx_family_ledger_dedup is an EXPRESSION index
        (COALESCE(evidence_email_id, ''), COALESCE(kid_name, '')), and a
        target-less ON CONFLICT covers it without restating the expression.
        True only when a NEW row landed. Fail-soft False."""
        if not user_id or not org_key or not evidence_kind:
            return False
        try:
            hh, _ = self._household_user_ids(user_id)
            if strength is None:
                strength = {'payment': 1.0, 'registration': 1.0,
                            'waiver': 0.9, 'assignment': 0.9,
                            'mention': 0.2}.get(evidence_kind, 0.2)
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO family_ledger
                       (user_id, household_id, org_key, org_domain, org_name,
                        evidence_kind, evidence_email_id, evidence_subject,
                        evidence_sender, evidence_date, kid_name, strength,
                        source)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT DO NOTHING""",
                    (user_id, hh, org_key, org_domain, org_name,
                     evidence_kind, evidence_email_id, evidence_subject,
                     evidence_sender, evidence_date,
                     (kid_name or None), strength, source))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[ledger] add_ledger_evidence failed: {e}")
            return False

    def get_ledger_entries_for_user(self, user_id: str,
                                    include_revoked: bool = False):
        """Every ledger row visible to this user's household. Fail-open []."""
        if not user_id:
            return []
        try:
            _, ids = self._household_user_ids(user_id)
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                ph = ','.join(['%s'] * len(ids))
                q = (f"SELECT * FROM family_ledger WHERE user_id IN ({ph}) "
                     + ("" if include_revoked else "AND revoked_at IS NULL ")
                     + "ORDER BY org_key, created_at")
                cursor.execute(q, ids)
                return [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            print(f"[ledger] get_ledger_entries_for_user failed: {e}")
            return []

    def family_uses_org(self, user_id: str, org_key: str) -> bool:
        """Any unrevoked ENROLLMENT-GRADE row for this org in this household.
        Fail-open False (= no grant)."""
        if not user_id or not org_key:
            return False
        try:
            _, ids = self._household_user_ids(user_id)
            with self._connection() as conn:
                cursor = conn.cursor()
                ph = ','.join(['%s'] * len(ids))
                kph = ','.join(['%s'] * len(self._LEDGER_ENROLLMENT_KINDS))
                cursor.execute(
                    f"SELECT 1 FROM family_ledger WHERE user_id IN ({ph}) "
                    f"AND org_key = %s AND revoked_at IS NULL "
                    f"AND evidence_kind IN ({kph}) LIMIT 1",
                    ids + [org_key] + list(self._LEDGER_ENROLLMENT_KINDS))
                return cursor.fetchone() is not None
        except Exception as e:
            print(f"[ledger] family_uses_org failed: {e}")
            return False

    def ledger_kid_for_org(self, user_id: str, org_key: str):
        """The ONE kid bound to this org, or None (ambiguity and absence both
        abstain). Fail-open None."""
        if not user_id or not org_key:
            return None
        try:
            _, ids = self._household_user_ids(user_id)
            with self._connection() as conn:
                cursor = conn.cursor()
                ph = ','.join(['%s'] * len(ids))
                cursor.execute(
                    f"SELECT DISTINCT kid_name FROM family_ledger "
                    f"WHERE user_id IN ({ph}) AND org_key = %s "
                    f"AND revoked_at IS NULL AND kid_name IS NOT NULL "
                    f"AND kid_name != ''",
                    ids + [org_key])
                names = [r[0] for r in cursor.fetchall() if r[0]]
                return names[0] if len(names) == 1 else None
        except Exception as e:
            print(f"[ledger] ledger_kid_for_org failed: {e}")
            return None

    def revoke_ledger_entry(self, entry_id, reason: str = None) -> bool:
        """Soft-revoke one evidence row; never deletes."""
        if not entry_id:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE family_ledger SET revoked_at = CURRENT_TIMESTAMP, "
                    "revoked_reason = %s WHERE id = %s AND revoked_at IS NULL",
                    ((reason or 'admin_revoke'), entry_id))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[ledger] revoke_ledger_entry failed: {e}")
            return False

    # ---- judge verdict cache + shadow (judgment_layer) ----

    def get_judge_cached_verdict(self, input_hash: str,
                                 user_id: str = None) -> Optional[Dict]:
        """Cached judge row for this account's exact input, or None.

        A row saved without an account, or for a different account, is a miss.
        Fail-soft: any error reads as a miss."""
        if not input_hash or not str(user_id or '').strip():
            return None
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT input_hash, model, prompt_version, raw_response, "
                    "verdict_json, created_at, user_id FROM judge_verdict_cache "
                    "WHERE input_hash = %s AND user_id = %s",
                    (input_hash, str(user_id).strip()))
                row = cursor.fetchone()
                return dict(row) if row else None
        except Exception as e:
            print(f"[judge-cache] get failed: {e}")
            return None

    def put_judge_cached_verdict(self, input_hash: str, model: str,
                                 prompt_version: str, raw_response: str,
                                 verdict_json: str = None,
                                 user_id: str = None) -> bool:
        """Store (or refresh) one judge response. INSERT OR REPLACE deletes
        and re-inserts on SQLite, so created_at resets to its default; the
        ON CONFLICT DO UPDATE here sets created_at = DEFAULT to keep that
        exact semantic. Fail-soft False."""
        if not input_hash or not (raw_response or '').strip():
            return False
        if not str(user_id or '').strip():
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO judge_verdict_cache "
                    "(input_hash, model, prompt_version, raw_response, "
                    "verdict_json, user_id) VALUES (%s, %s, %s, %s, %s, %s) "
                    "ON CONFLICT (user_id, input_hash) DO UPDATE SET "
                    "model = EXCLUDED.model, "
                    "prompt_version = EXCLUDED.prompt_version, "
                    "raw_response = EXCLUDED.raw_response, "
                    "verdict_json = EXCLUDED.verdict_json, "
                    "created_at = DEFAULT",
                    (input_hash, model or '', prompt_version or '',
                     raw_response, verdict_json, str(user_id).strip()))
                return True
        except Exception as e:
            print(f"[judge-cache] put failed: {e}")
            return False

    def add_judge_shadow_result(self, input_hash: str, sonnet_verdict: str,
                                shadow_verdict: str, agree: bool,
                                sonnet_model: str = '', shadow_model: str = '',
                                disagreement_detail: str = None,
                                user_id: str = None) -> bool:
        """Record one judge-vs-shadow-model comparison. Fail-soft."""
        if not input_hash:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO judge_shadow_results "
                    "(input_hash, user_id, sonnet_model, shadow_model, "
                    "sonnet_verdict, shadow_verdict, agree, "
                    "disagreement_detail) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (input_hash, user_id, sonnet_model or '',
                     shadow_model or '', sonnet_verdict or '',
                     shadow_verdict or '', 1 if agree else 0,
                     disagreement_detail))
                return True
        except Exception as e:
            print(f"[judge-shadow] record failed: {e}")
            return False

    def get_judge_shadow_rows(self, days: int = 30,
                              limit: int = 5000) -> List[Dict]:
        """Shadow comparison rows from the last N days, newest first."""
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    f"""SELECT input_hash, user_id, sonnet_model, shadow_model,
                              sonnet_verdict, shadow_verdict, agree,
                              disagreement_detail, created_at
                       FROM judge_shadow_results
                       WHERE created_at >= (NOW() AT TIME ZONE 'UTC')
                                           - interval '{int(days)} days'
                       ORDER BY created_at DESC LIMIT %s""", (int(limit),))
                return [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            print(f"[judge-shadow] read failed: {e}")
            return []

    # ---- census bodies + census-grader window reads (B1 phase 2) ----

    # The caps and budget are one definition on the SQLite side.
    CENSUS_BODY_CHARS_CAP = _SQLiteDatabase.CENSUS_BODY_CHARS_CAP
    CENSUS_BODY_RETENTION_DAYS = _SQLiteDatabase.CENSUS_BODY_RETENTION_DAYS
    CENSUS_BODY_BYTES_BUDGET = _SQLiteDatabase.CENSUS_BODY_BYTES_BUDGET

    def census_bodies_bytes(self) -> int:
        """Total stored body bytes; fails CLOSED to the budget."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT COALESCE(SUM(LENGTH(body)), 0) FROM census_bodies")
                row = cursor.fetchone()
            return int((row or [0])[0] or 0)
        except Exception:
            return self.CENSUS_BODY_BYTES_BUDGET

    def log_census_bodies_batch(self, rows: List[tuple]) -> int:
        """Store the parser-ready body of captured emails: per-row cap,
        retention prune on the write path, total-byte budget that REFUSES
        the batch. UPSERT on (user_id, gmail_id) via the table's UNIQUE
        constraint. Returns rows written."""
        rows = [r for r in (rows or []) if r and r[0] and r[1]]
        if not rows:
            return 0
        used = self.census_bodies_bytes()
        if used >= self.CENSUS_BODY_BYTES_BUDGET:
            print(f"[census-bodies] REFUSED {len(rows)} row(s): stored "
                  f"{used} bytes is at/over the "
                  f"{self.CENSUS_BODY_BYTES_BUDGET}-byte budget. Nothing "
                  f"was written. Prune or raise the budget.")
            return 0
        prepared = []
        for (user_id, gmail_id, sent_at, subject, sender, body,
             truncated) in rows:
            b = (body or '')[:self.CENSUS_BODY_CHARS_CAP]
            prepared.append((str(user_id), str(gmail_id),
                             (sent_at or None), (subject or None),
                             (sender or None), b, len(b),
                             1 if truncated else 0))
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.executemany("""
                INSERT INTO census_bodies
                    (user_id, gmail_id, sent_at, subject, sender, body,
                     body_chars, parser_truncated)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (user_id, gmail_id) DO UPDATE SET
                    captured_at = CURRENT_TIMESTAMP,
                    sent_at = EXCLUDED.sent_at,
                    subject = EXCLUDED.subject,
                    sender = EXCLUDED.sender,
                    body = EXCLUDED.body,
                    body_chars = EXCLUDED.body_chars,
                    parser_truncated = EXCLUDED.parser_truncated
            """, prepared)
            cursor.execute(
                "DELETE FROM census_bodies WHERE captured_at < "
                "(NOW() AT TIME ZONE 'UTC') - interval "
                f"'{int(self.CENSUS_BODY_RETENTION_DAYS)} days'")
        return len(prepared)

    def get_census_bodies(self, user_id: str, gmail_ids=None) -> Dict:
        """{gmail_id: row dict} for one user, optionally narrowed."""
        ids = [str(g) for g in (gmail_ids or []) if g]
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            if ids:
                out = {}
                for i in range(0, len(ids), 400):
                    chunk = ids[i:i + 400]
                    # Built by concatenation, not %-formatting: the user_id
                    # placeholder is itself a %s and would be eaten.
                    q = ('SELECT * FROM census_bodies WHERE user_id = %s '
                         'AND gmail_id IN (' + ','.join(['%s'] * len(chunk))
                         + ')')
                    cursor.execute(q, [user_id] + chunk)
                    for r in cursor.fetchall():
                        out[r['gmail_id']] = dict(r)
                return out
            cursor.execute(
                'SELECT * FROM census_bodies WHERE user_id = %s', (user_id,))
            rows = cursor.fetchall()
        return {r['gmail_id']: dict(r) for r in rows}

    def get_max_fetch_truncations_since(self, hours: int = 24) -> List[Dict]:
        """scan_dispositions rows where the daily scan overran the cap."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT user_id, gmail_id, scanned_at, tier "
                "FROM scan_dispositions "
                "WHERE disposition = 'truncated' AND reason = 'max_fetch' "
                "AND scanned_at >= (NOW() AT TIME ZONE 'UTC') "
                f"- interval '{int(hours)} hours' "
                "ORDER BY scanned_at DESC")
            rows = cursor.fetchall()
        return [dict(r) for r in rows]

    def get_scan_dispositions_for_window(self, user_id: str, start_date: str,
                                         end_date: str) -> List[Dict]:
        """ONE user's scan_dispositions in [start_date, end_date), end-
        exclusive at midnight. A 'YYYY-MM-DD' bound coerces to midnight
        against the timestamp column, matching the SQLite string compare."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT * FROM scan_dispositions
                    WHERE user_id = %s
                      AND scanned_at >= %s AND scanned_at < %s
                 ORDER BY id""",
                (user_id, start_date, end_date))
            rows = cursor.fetchall()
        return [dict(r) for r in rows]

    def get_render_manifests_for_window(self, user_id: str, start_date: str,
                                        end_date: str) -> List[Dict]:
        """ONE user's render_manifests whose local day falls in
        [start_date, end_date). COALESCE(local_date, date(sent_at)) ->
        COALESCE(local_date, to_char(sent_at, 'YYYY-MM-DD')) because
        local_date is TEXT and Postgres will not COALESCE text with date."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT * FROM render_manifests
                    WHERE user_id = %s
                      AND COALESCE(local_date, to_char(sent_at, 'YYYY-MM-DD')) >= %s
                      AND COALESCE(local_date, to_char(sent_at, 'YYYY-MM-DD')) < %s
                 ORDER BY id""",
                (user_id, start_date, end_date))
            rows = cursor.fetchall()
        return [dict(r) for r in rows]

    # ---- QA finding repairs (digest_qa, morning_report) ----

    def record_finding_repaired(self, fingerprint: str, note: str = None,
                                user_email: str = None) -> bool:
        """Mark a fingerprinted QA finding REPAIRED (digest_quality_events,
        kind='finding_repaired'). Fail-soft False."""
        fp = (fingerprint or '').strip()
        if not fp:
            return False
        try:
            detail = json.dumps({
                'fp': fp,
                'note': (note or '')[:500],
            }, default=str, separators=(',', ':'))[:2000]
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO digest_quality_events "
                    "(user_email, kind, detail, severity) "
                    "VALUES (%s, 'finding_repaired', %s, 'info')",
                    (user_email, detail))
            return True
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[qa-repair] repair record skipped: {e}")
            return False

    def get_finding_repairs(self, lookback_days: int = 45) -> Dict:
        """{fingerprint: latest repaired_at 'YYYY-MM-DD HH:MM:SS'}. The
        SQLite side returns CURRENT_TIMESTAMP's text form; the datetime
        psycopg2 hands back is formatted to that same shape so the
        lexical compares in digest_qa / morning_report see one format."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT detail, created_at "
                    "FROM digest_quality_events "
                    "WHERE kind = 'finding_repaired' "
                    "AND created_at >= (NOW() AT TIME ZONE 'UTC') "
                    f"- interval '{int(lookback_days)} days'")
                rows = cursor.fetchall()
            out = {}
            for detail, created_at in rows:
                try:
                    fp = ((json.loads(detail) or {}).get('fp') or '').strip()
                except (ValueError, TypeError):
                    continue
                if isinstance(created_at, datetime):
                    created_at = created_at.strftime('%Y-%m-%d %H:%M:%S')
                if fp and (fp not in out or str(created_at) > out[fp]):
                    out[fp] = str(created_at)
            return out
        except Exception as e:                       # noqa: BLE001 — fail-soft
            print(f"[qa-repair] repairs read skipped: {e}")
            return {}

    # ---- entitlement interlock evidence (entitlement.py) ----

    WARNING_EVIDENCE_MAX_LEAD_DAYS = _SQLiteDatabase.WARNING_EVIDENCE_MAX_LEAD_DAYS
    _parse_naive_dt = staticmethod(_SQLiteDatabase._parse_naive_dt)

    def entitlement_warning_evidence(self, user_id: str,
                                     household_id=None) -> Dict:
        """Evidence that we TOLD this customer their digests were about to
        stop. Same two bounds as database.py (recency, plain trial expiry).
        The stamp columns come back as datetimes here; they are read as
        their isoformat() text so 'at' has the same shape as SQLite's stored
        string and the newest-stamp compare stays lexical on both.
        Fail-safe -> None."""
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cols = ("SELECT email, trial_ends_at, stripe_customer_id, "
                        "trial_ending_email_sent_at, "
                        "trial_ending_final_email_sent_at FROM users ")
                if household_id:
                    cursor.execute(
                        cols + "WHERE household_id = %s AND is_active = 1",
                        (household_id,))
                else:
                    cursor.execute(cols + "WHERE id = %s", (user_id,))
                rows = cursor.fetchall()
        except Exception as e:                       # noqa: BLE001 — fail-safe
            print(f"[DB] entitlement_warning_evidence failed for "
                  f"{user_id}: {e}")
            return None
        best_at, best_email = None, None
        for r in rows:
            stamp = None
            for col in ('trial_ending_email_sent_at',
                        'trial_ending_final_email_sent_at'):
                raw = r[col]
                if isinstance(raw, datetime):
                    raw = raw.isoformat()
                val = (raw or '').strip() if raw else ''
                if val and (stamp is None or val > stamp):
                    stamp = val
            if not stamp:
                continue
            if (r['stripe_customer_id'] or '').strip():
                print(f"[DB] warning stamp on {r['email']} ignored: the "
                      f"account has been through checkout, so this lapse is "
                      f"not the trial expiry that notice was about")
                continue
            ends = self._parse_naive_dt(r['trial_ends_at'])
            sent = self._parse_naive_dt(stamp)
            if ends is None or sent is None:
                continue                     # unverifiable -> not evidence
            if sent < ends - timedelta(days=self.WARNING_EVIDENCE_MAX_LEAD_DAYS):
                print(f"[DB] warning stamp on {r['email']} ignored: sent "
                      f"{stamp}, but the current trial ends {r['trial_ends_at']} "
                      f"— too far apart to be about the same lapse")
                continue
            if best_at is None or stamp > best_at:
                best_at, best_email = stamp, r['email']
        return {'warned': best_at is not None, 'at': best_at,
                'email': best_email}

    # ---- short-lived operational claims (web_server admin sends) ----

    def claim_code_test_send_ttl(self, send_key: str, email: str,
                                 ttl_seconds: int = 600) -> bool:
        """Delete a stale claim, then INSERT OR IGNORE -> ON CONFLICT
        (send_key) DO NOTHING. rowcount == 1 iff this caller inserted."""
        ttl = max(1, int(ttl_seconds))
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM code_test_sends "
                "WHERE send_key = %s "
                "AND done_at <= (NOW() AT TIME ZONE 'UTC') "
                "- (%s * interval '1 second')",
                (send_key, ttl))
            cursor.execute(
                "INSERT INTO code_test_sends (send_key, email) "
                "VALUES (%s, %s) ON CONFLICT (send_key) DO NOTHING",
                (send_key, email))
            return cursor.rowcount == 1

    def release_code_test_send_if_owner(self, send_key: str,
                                        owner: str) -> bool:
        """Release an expiring claim only when this worker still owns it."""
        if not send_key or not owner:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM code_test_sends "
                "WHERE send_key = %s AND email = %s",
                (send_key, owner))
            return cursor.rowcount > 0

    # ============ 2026-09-09 TRANSLATION SESSION, BATCH B ============
    # Billing webhooks, the CRM money-protection and onboarding lifecycle,
    # the trial-ending notice, connect tokens, the card-before-trial
    # experiment, partner rewards and the onboarding funnel. Same rules as
    # batch A above.

    # ---- Google identity attach (auth.py) ----

    def attach_google_identity(self, user_id: str, google_id: str) -> bool:
        """Bind a Google account to an account that has none (or the same
        one). UNIQUE(google_id) is the second guard: a collision raises
        psycopg2.IntegrityError, reported as a refusal, not a crash."""
        if not user_id or not google_id:
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users "
                    "   SET google_id = %s, last_login = CURRENT_TIMESTAMP "
                    " WHERE id = %s "
                    "   AND (google_id IS NULL OR google_id = '' "
                    "        OR google_id LIKE 'pending:%%' OR google_id = %s)",
                    (google_id, user_id, google_id),
                )
                return cursor.rowcount > 0
        except psycopg2.IntegrityError as e:
            print(f"[DB] attach_google_identity refused for {user_id}: {e}")
            return False

    # ---- connect tokens (magic-link Gmail connect) ----

    CONNECT_TOKEN_TTL_DAYS = _SQLiteDatabase.CONNECT_TOKEN_TTL_DAYS
    _hash_connect_token = staticmethod(_SQLiteDatabase._hash_connect_token)

    def mint_connect_token(self, user_id: str, ttl_days: int = None,
                            raw_token: str = None) -> str:
        """Create a connect link and return the RAW token, once. Generates
        the token internally (secrets.token_urlsafe) — an id-generator in
        dual_write.py's sense, so it must never be mirrored blindly. Same
        `raw_token` override as the SQLite twin (2026-09-09): lets a future
        dual-write shim pass the primary's already-generated token through
        instead of drawing a second, different one here. Default unchanged."""
        if not user_id:
            raise ValueError("mint_connect_token requires a user_id")
        ttl = self.CONNECT_TOKEN_TTL_DAYS if ttl_days is None else ttl_days
        raw = raw_token if raw_token is not None else secrets.token_urlsafe(32)
        token_hash = self._hash_connect_token(raw)
        expires_at = (datetime.utcnow() + timedelta(days=ttl)).strftime(
            '%Y-%m-%d %H:%M:%S')
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO connect_tokens (user_id, token_hash, expires_at) "
                "VALUES (%s, %s, %s)",
                (user_id, token_hash, expires_at),
            )
        return raw

    def fetch_connect_token(self, raw_token: str):
        """The row for a raw token whatever its state, or None."""
        if not raw_token:
            return None
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM connect_tokens WHERE token_hash = %s",
                (self._hash_connect_token(raw_token),),
            )
            row = cursor.fetchone()
        return dict(row) if row else None

    def verify_connect_token(self, raw_token: str):
        """user_id this token grants a connection for, or None. Pure read.
        expires_at is a datetime here (a text 'YYYY-MM-DD HH:MM:SS' on
        SQLite); str()[:19] reads both the same way."""
        row = self.fetch_connect_token(raw_token)
        if not row:
            return None
        if row.get('consumed_at') or row.get('revoked_at'):
            return None
        expires_at = row.get('expires_at')
        if expires_at:
            try:
                if datetime.strptime(str(expires_at)[:19],
                                     '%Y-%m-%d %H:%M:%S') < datetime.utcnow():
                    return None
            except (ValueError, TypeError):
                return None
        return row.get('user_id')

    def consume_connect_token(self, raw_token: str) -> bool:
        """Stamp consumed_at; True only for the call that consumed it."""
        if not raw_token:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE connect_tokens SET consumed_at = CURRENT_TIMESTAMP "
                " WHERE token_hash = %s AND consumed_at IS NULL AND revoked_at IS NULL",
                (self._hash_connect_token(raw_token),),
            )
            return cursor.rowcount > 0

    def revoke_connect_tokens_for_user(self, user_id: str) -> int:
        """Revoke every live connect token for a user; returns how many."""
        if not user_id:
            return 0
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE connect_tokens SET revoked_at = CURRENT_TIMESTAMP "
                " WHERE user_id = %s AND consumed_at IS NULL AND revoked_at IS NULL",
                (user_id,),
            )
            return cursor.rowcount

    # ---- card-before-trial experiment (trial_experiment.py) ----

    _TRIAL_EXPERIMENT_FIELDS = _SQLiteDatabase._TRIAL_EXPERIMENT_FIELDS

    def set_trial_card_arm(self, user_id: str, arm: str) -> bool:
        """Persist the arm on the user row + open the funnel log row. Sticky:
        the UPDATE only lands on a NULL/empty arm and the log insert is
        ON CONFLICT (user_id) DO NOTHING."""
        if arm not in ('card', 'no_card'):
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET trial_card_arm = %s WHERE id = %s "
                "AND (trial_card_arm IS NULL OR trial_card_arm = '')",
                (arm, user_id),
            )
            stuck = cursor.rowcount > 0
            if stuck:
                cursor.execute(
                    """INSERT INTO trial_experiment_log
                       (user_id, experiment, arm, assigned_at,
                        gmail_connected_at)
                       VALUES (%s, 'trial_card_required', %s,
                               CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                       ON CONFLICT (user_id) DO NOTHING""",
                    (user_id, arm),
                )
            return stuck

    def sync_trial_force_quota(self, applied_value: str, n: int) -> None:
        """Load a force-no-card burst once per distinct applied_value."""
        try:
            n = max(0, int(n))
        except (TypeError, ValueError):
            n = 0
        applied_value = applied_value or ''
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO trial_experiment_meta "
                "(experiment, force_remaining, force_applied_value) "
                "VALUES ('trial_card_required', 0, '') "
                "ON CONFLICT (experiment) DO NOTHING")
            cursor.execute(
                "SELECT force_applied_value FROM trial_experiment_meta "
                "WHERE experiment = 'trial_card_required'")
            row = cursor.fetchone()
            current = row[0] if row else ''
            if current == applied_value:
                return
            cursor.execute(
                "UPDATE trial_experiment_meta "
                "SET force_remaining = %s, force_applied_value = %s "
                "WHERE experiment = 'trial_card_required' "
                "AND force_applied_value = %s",
                (n, applied_value, current),
            )

    # ------------------------------------------------------------------
    # app_state: small key/value memory (run-now tokens, once-a-day claims)
    # ------------------------------------------------------------------

    def get_app_state(self, key: str) -> Optional[str]:
        """The stored value for `key`, or None when there is none."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT value FROM app_state WHERE key = %s", (key,))
            row = cursor.fetchone()
            return row[0] if row else None

    def set_app_state(self, key: str, value: str) -> None:
        """Upsert `key` and bump updated_at."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO app_state (key, value, updated_at) "
                "VALUES (%s, %s, now()) "
                "ON CONFLICT (key) DO UPDATE SET "
                "value = EXCLUDED.value, updated_at = EXCLUDED.updated_at",
                (key, value),
            )

    def claim_app_state(self, key: str, value: str) -> bool:
        """Atomically store `value`; True only if it was absent or different."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO app_state (key, value, updated_at) "
                "VALUES (%s, %s, now()) "
                "ON CONFLICT (key) DO UPDATE SET "
                "value = EXCLUDED.value, updated_at = EXCLUDED.updated_at "
                "WHERE app_state.value IS DISTINCT FROM EXCLUDED.value",
                (key, value),
            )
            return cursor.rowcount == 1

    def delete_app_state(self, key: str) -> None:
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM app_state WHERE key = %s", (key,))

    def prune_app_state(self, prefix: str, older_than_days: float) -> int:
        """Delete rows whose key starts with `prefix` and whose updated_at is
        more than `older_than_days` old. Returns how many were deleted.

        The prefix is matched literally (LIKE wildcards escaped). An empty
        prefix is refused, since it would mean "every old row".
        """
        if not prefix:
            raise ValueError('prune_app_state needs a non-empty prefix')
        escaped = (prefix.replace('\\', '\\\\').replace('%', '\\%')
                   .replace('_', '\\_'))
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM app_state WHERE key LIKE %s ESCAPE '\\' "
                "AND updated_at < now() - (%s * interval '1 day')",
                (escaped + '%', older_than_days),
            )
            return cursor.rowcount or 0

    def acquire_app_state_lease(self, key: str, owner: str,
                                ttl_seconds: float) -> bool:
        """Take the lease row `key` for `owner`. True only if this call now
        holds it. One statement: taken when the row is absent, when `owner`
        already holds it (refreshing updated_at), or when updated_at is
        older than `ttl_seconds` (a dead holder). Same contract as the
        SQLite twin."""
        ttl = float(ttl_seconds)
        if not ttl > 0:
            raise ValueError('acquire_app_state_lease needs ttl_seconds > 0')
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO app_state (key, value, updated_at) "
                "VALUES (%s, %s, now()) "
                "ON CONFLICT (key) DO UPDATE SET "
                "value = EXCLUDED.value, updated_at = EXCLUDED.updated_at "
                "WHERE app_state.value = EXCLUDED.value "
                "OR app_state.updated_at < now() - make_interval(secs => %s)",
                (key, owner, ttl),
            )
            return cursor.rowcount == 1

    def release_app_state_lease(self, key: str, owner: str) -> None:
        """Give the lease back, only if `owner` still holds it."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM app_state WHERE key = %s AND value = %s",
                (key, owner),
            )

    def get_trial_force_remaining(self) -> int:
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT force_remaining FROM trial_experiment_meta "
                "WHERE experiment = 'trial_card_required'")
            row = cursor.fetchone()
            try:
                return max(0, int(row[0])) if row else 0
            except (TypeError, ValueError):
                return 0

    def get_trial_force_state(self) -> Dict:
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT force_remaining, force_applied_value "
                "FROM trial_experiment_meta "
                "WHERE experiment = 'trial_card_required'")
            row = cursor.fetchone()
        if not row:
            return {'remaining': 0, 'applied_value': ''}
        try:
            remaining = max(0, int(row['force_remaining']))
        except (TypeError, ValueError):
            remaining = 0
        return {
            'remaining': remaining,
            'applied_value': row['force_applied_value'] or '',
        }

    def assign_trial_card_arm(self, user_id: str, hashed_arm: str):
        """Persist hashed_arm, or no_card if a force slot is claimed.
        Returns (arm, forced); a sticky existing arm is (existing, False)."""
        if hashed_arm not in ('card', 'no_card'):
            return None, False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT trial_card_arm FROM users WHERE id = %s", (user_id,))
            row = cursor.fetchone()
            if not row:
                return None, False
            existing = (row[0] or '').strip().lower()
            if existing in ('card', 'no_card'):
                return existing, False
            cursor.execute(
                "UPDATE trial_experiment_meta "
                "SET force_remaining = force_remaining - 1 "
                "WHERE experiment = 'trial_card_required' "
                "AND force_remaining > 0")
            forced = cursor.rowcount > 0
            arm = 'no_card' if forced else hashed_arm
            cursor.execute(
                "UPDATE users SET trial_card_arm = %s WHERE id = %s "
                "AND (trial_card_arm IS NULL OR trial_card_arm = '')",
                (arm, user_id),
            )
            if cursor.rowcount <= 0:
                if forced:
                    cursor.execute(
                        "UPDATE trial_experiment_meta "
                        "SET force_remaining = force_remaining + 1 "
                        "WHERE experiment = 'trial_card_required'")
                return None, False
            cursor.execute(
                """INSERT INTO trial_experiment_log
                   (user_id, experiment, arm, assigned_at,
                    gmail_connected_at, forced_no_card)
                   VALUES (%s, 'trial_card_required', %s,
                           CURRENT_TIMESTAMP, CURRENT_TIMESTAMP, %s)
                   ON CONFLICT (user_id) DO NOTHING""",
                (user_id, arm, 1 if forced else 0),
            )
            return arm, forced

    def mark_trial_experiment_event(self, user_id: str, field: str) -> bool:
        """Stamp one funnel timestamp, once (WHERE field IS NULL)."""
        if field not in self._TRIAL_EXPERIMENT_FIELDS:
            return False
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"UPDATE trial_experiment_log SET {field} = CURRENT_TIMESTAMP "
                f"WHERE user_id = %s AND {field} IS NULL",
                (user_id,),
            )
            return cursor.rowcount > 0

    def get_trial_experiment_log(self, user_id: str) -> Optional[Dict]:
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                "SELECT * FROM trial_experiment_log WHERE user_id = %s",
                (user_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_trial_experiment_funnel(self) -> List[Dict]:
        """Counts by arm for the admin readout."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("""
                SELECT arm,
                       COUNT(*) AS assigned,
                       COUNT(gmail_connected_at) AS gmail_connected,
                       COUNT(trial_started_at) AS trial_started,
                       COUNT(card_collected_at) AS card_collected,
                       COUNT(paid_at) AS paid,
                       COUNT(canceled_at) AS canceled,
                       COUNT(expired_at) AS expired,
                       COALESCE(SUM(forced_no_card), 0) AS forced_no_card
                FROM trial_experiment_log
                WHERE experiment = 'trial_card_required'
                GROUP BY arm
                ORDER BY arm
            """)
            return [dict(r) for r in cursor.fetchall()]

    def list_trial_experiment_open_trials(self) -> List[Dict]:
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("""
                SELECT user_id, arm, trial_started_at
                FROM trial_experiment_log
                WHERE experiment = 'trial_card_required'
                  AND trial_started_at IS NOT NULL
                  AND paid_at IS NULL
                  AND canceled_at IS NULL
                  AND expired_at IS NULL
            """)
            return [dict(r) for r in cursor.fetchall()]

    def get_trial_experiment_retention(self) -> List[Dict]:
        """Stay-rate after the free month, by arm. The Python fold is
        identical to database.py's (it already accepts a datetime
        trial_ends_at)."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("""
                SELECT l.arm, l.trial_started_at, l.paid_at, l.canceled_at,
                       l.expired_at, u.trial_ends_at
                FROM trial_experiment_log l
                JOIN users u ON u.id = l.user_id
                WHERE l.experiment = 'trial_card_required'
            """)
            rows = [dict(r) for r in cursor.fetchall()]
        now = datetime.now()
        by_arm = {}
        for r in rows:
            arm = r.get('arm') or ''
            bucket = by_arm.setdefault(arm, {
                'arm': arm, 'started': 0, 'still_in_trial': 0,
                'ended': 0, 'paid': 0, 'canceled': 0, 'expired': 0,
            })
            if not r.get('trial_started_at'):
                continue
            bucket['started'] += 1
            clock_over = False
            raw = r.get('trial_ends_at')
            if raw:
                try:
                    s = raw if isinstance(raw, datetime) else str(raw)
                    if isinstance(s, str):
                        s = s.strip().replace('Z', '+00:00')
                        end = datetime.fromisoformat(s)
                    else:
                        end = s
                    if getattr(end, 'tzinfo', None) is not None:
                        end = end.replace(tzinfo=None)
                    clock_over = now >= end
                except Exception:
                    clock_over = False
            ended = bool(
                r.get('paid_at') or r.get('canceled_at')
                or r.get('expired_at') or clock_over)
            if not ended:
                bucket['still_in_trial'] += 1
                continue
            bucket['ended'] += 1
            if r.get('paid_at'):
                bucket['paid'] += 1
            elif r.get('canceled_at'):
                bucket['canceled'] += 1
            else:
                bucket['expired'] += 1
        out = []
        for arm in sorted(by_arm):
            b = by_arm[arm]
            ended = b['ended']
            b['stay_rate_pct'] = (
                round(100.0 * b['paid'] / ended, 1) if ended else None)
            out.append(b)
        return out

    # ---- onboarding funnel (web_server) ----

    ONBOARDING_STEPS = _SQLiteDatabase.ONBOARDING_STEPS

    def log_onboarding_step(self, user_id: str, step: str) -> None:
        """One row per visit; best-effort, never blocks the page."""
        if step not in self.ONBOARDING_STEPS:
            print(f"[log_onboarding_step] unknown step={step!r}")
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO onboarding_step_events (user_id, step) "
                    "VALUES (%s, %s)",
                    (user_id, step),
                )
        except Exception as e:
            print(f"[log_onboarding_step] failed: {e}")

    def get_onboarding_funnel_by_step(self, days: int = 14) -> dict:
        """Distinct visitors who reached each onboarding screen in `days`."""
        out = {}
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                for step in self.ONBOARDING_STEPS:
                    cursor.execute(
                        "SELECT COUNT(DISTINCT user_id) FROM onboarding_step_events "
                        "WHERE step = %s AND created_at >= "
                        "(NOW() AT TIME ZONE 'UTC') - (%s * interval '1 day')",
                        (step, int(days)),
                    )
                    out[step] = (cursor.fetchone() or [0])[0]
        except Exception as e:
            print(f"[get_onboarding_funnel_by_step] failed: {e}")
            out = {s: None for s in self.ONBOARDING_STEPS}
        return out

    # ---- partner deals (partner_deals.py) ----

    def claim_partner_reward(self, partner_slug: str, referred_user_id: str) -> bool:
        """Reserve the one credit slot for this partner + new user. Mints
        its own row id (an id-generator for dual_write.py's purposes).
        INSERT OR IGNORE -> ON CONFLICT DO NOTHING on the (partner_slug,
        referred_user_id) unique index."""
        reward_id = str(uuid.uuid4())
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO partner_rewards
                   (id, partner_slug, referred_user_id)
                   VALUES (%s, %s, %s)
                   ON CONFLICT (partner_slug, referred_user_id) DO NOTHING""",
                (reward_id, partner_slug, referred_user_id),
            )
            return cursor.rowcount == 1

    def mark_partner_reward_granted(self, partner_slug: str, referred_user_id: str,
                                    grant_kind: str, grant_ref: str) -> None:
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE partner_rewards
                   SET granted_at = CURRENT_TIMESTAMP,
                       grant_kind = %s, grant_ref = %s
                   WHERE partner_slug = %s AND referred_user_id = %s""",
                (grant_kind, grant_ref, partner_slug, referred_user_id),
            )

    def count_partner_rewards(self, partner_slug: str, granted_only: bool = False) -> int:
        sql = "SELECT COUNT(*) FROM partner_rewards WHERE partner_slug = %s"
        if granted_only:
            sql += " AND granted_at IS NOT NULL"
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql, (partner_slug,))
            return cursor.fetchone()[0]

    def list_promo_price_exposure(self, promo_start: str, promo_cutoff: str,
                                  limit: int = 500) -> list:
        """Accounts promised a promo price whose checkout lands after it
        ends. DATE(col) >= DATE(?) -> col::date >= %s::date."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT email, created_at, trial_ends_at, trial_card_arm,
                          signup_cohort, is_active, stripe_customer_id
                   FROM users
                   WHERE COALESCE(grandfathered, 0) = 0
                     AND (stripe_subscription_id IS NULL
                          OR stripe_subscription_id = '')
                     AND created_at::date >= %s::date
                     AND created_at::date <= %s::date
                     AND trial_ends_at IS NOT NULL
                     AND trial_ends_at::date > %s::date
                   ORDER BY trial_ends_at ASC
                   LIMIT %s""",
                (promo_start, promo_cutoff, promo_cutoff, max(1, int(limit))),
            )
            out = []
            for row in cursor.fetchall():
                out.append({
                    'email': row[0],
                    'signed_up': row[1],
                    'free_time_ends': row[2],
                    'arm': row[3] or 'unassigned',
                    'cohort': row[4] or '',
                    'active': bool(row[5]),
                    'started_checkout': bool(row[6]),
                })
            return out

    def list_partner_signups(self, cohort: str, partner_slug: str = None,
                             limit: int = 200) -> list:
        """Who came through a partner's link, keyed off users.signup_cohort."""
        if not cohort:
            return []
        slug = partner_slug or ''
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """SELECT u.email, u.created_at, u.trial_ends_at,
                          u.stripe_customer_id, u.stripe_subscription_id,
                          u.is_active, r.granted_at, r.grant_kind
                   FROM users u
                   LEFT JOIN partner_rewards r
                     ON r.referred_user_id = u.id AND r.partner_slug = %s
                   WHERE LOWER(COALESCE(u.signup_cohort, '')) = LOWER(%s)
                   ORDER BY u.created_at DESC
                   LIMIT %s""",
                (slug, cohort, max(1, int(limit))),
            )
            out = []
            for row in cursor.fetchall():
                out.append({
                    'email': row[0],
                    'signed_up': row[1],
                    'trial_ends': row[2],
                    'reached_checkout': bool(row[3]),
                    'is_paying': bool(row[4]),
                    'active': bool(row[5]),
                    'partner_credited': bool(row[6]),
                    'credit_kind': row[7],
                })
            return out

    # ---- trial-ending notice (drip_scheduler, lifecycle) ----

    TRIAL_ENDING_LEAD_DAYS = _SQLiteDatabase.TRIAL_ENDING_LEAD_DAYS
    TRIAL_ENDING_FINAL_LEAD_DAYS = _SQLiteDatabase.TRIAL_ENDING_FINAL_LEAD_DAYS
    TRIAL_ENDING_MIN_GAP_HOURS = _SQLiteDatabase.TRIAL_ENDING_MIN_GAP_HOURS

    def _trial_ending_candidates(self, sent_column: str, lead_days: int,
                                 now: datetime = None) -> List[Dict]:
        """Shared body for the trial-ending notices. The SQLite side narrows
        on substr(trial_ends_at, 1, 10) because that column is text there;
        here it is a real timestamp, so the same one-day-widened date band
        is trial_ends_at::date BETWEEN lo AND hi, and Python does the exact
        (now, now+lead] comparison on both backends via _parse_naive_dt."""
        if sent_column not in ('trial_ending_email_sent_at',
                               'trial_ending_final_email_sent_at',
                               'trial_ending_courtesy_sent_at'):
            raise ValueError(f"unexpected column {sent_column!r}")
        extra = ('AND trial_ending_courtesy_sent_at IS NULL'
                 if sent_column == 'trial_ending_email_sent_at' else '')
        now = now or datetime.now()
        horizon = now + timedelta(days=lead_days)
        lo = (now - timedelta(days=1)).strftime('%Y-%m-%d')
        hi = (horizon + timedelta(days=1)).strftime('%Y-%m-%d')
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(f"""
                SELECT id, email, display_name, timezone, trial_ends_at,
                       stripe_customer_id, stripe_subscription_id,
                       digests_stopped_at, grandfathered,
                       trial_ending_email_sent_at,
                       trial_ending_final_email_sent_at,
                       trial_ending_courtesy_sent_at
                FROM users
                WHERE is_active = 1
                  AND onboarding_complete = 1
                  AND (grandfathered IS NULL OR grandfathered = 0)
                  AND trial_ends_at IS NOT NULL
                  AND {sent_column} IS NULL
                  {extra}
                  AND trial_ends_at::date >= %s::date
                  AND trial_ends_at::date <= %s::date
            """, (lo, hi))
            rows = [dict(r) for r in cursor.fetchall()]
        out = []
        for row in rows:
            ends = self._parse_naive_dt(row.get('trial_ends_at'))
            if ends is None:
                print(f"[TrialEnding] unparseable trial_ends_at for "
                      f"{row.get('email')}, skipping")
                continue
            if not (now < ends <= horizon):
                continue
            row['trial_end_dt'] = ends
            out.append(row)
        return out

    def get_trial_ending_eligible_users(self, lead_days: int = None,
                                        now: datetime = None) -> List[Dict]:
        lead = self.TRIAL_ENDING_LEAD_DAYS if lead_days is None else lead_days
        return self._trial_ending_candidates(
            'trial_ending_email_sent_at', lead, now=now)

    def get_trial_courtesy_eligible_users(self, lead_days: int = None,
                                          now: datetime = None) -> List[Dict]:
        lead = (self.TRIAL_ENDING_FINAL_LEAD_DAYS if lead_days is None
                else lead_days)
        return self._trial_ending_candidates(
            'trial_ending_courtesy_sent_at', lead, now=now)

    def get_trial_ending_final_eligible_users(self, lead_days: int = None,
                                              now: datetime = None) -> List[Dict]:
        lead = (self.TRIAL_ENDING_FINAL_LEAD_DAYS if lead_days is None
                else lead_days)
        now = now or datetime.now()
        cutoff = now - timedelta(hours=self.TRIAL_ENDING_MIN_GAP_HOURS)
        out = []
        for row in self._trial_ending_candidates(
                'trial_ending_final_email_sent_at', lead, now=now):
            first = self._parse_naive_dt(row.get('trial_ending_email_sent_at'))
            if first is None or first > cutoff:
                continue
            out.append(row)
        return out

    def mark_trial_ending_email_sent(self, user_id: str, final: bool = False,
                                     courtesy: bool = False):
        """Stamp the one-shot tracker for whichever notice just went out."""
        if courtesy:
            col = 'trial_ending_courtesy_sent_at'
        else:
            col = ('trial_ending_final_email_sent_at' if final
                   else 'trial_ending_email_sent_at')
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"UPDATE users SET {col} = %s WHERE id = %s",
                (datetime.now().isoformat(), user_id)
            )

    def mark_connect_stall_alerted(self, user_id: str):
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET connect_stall_alerted_at = %s WHERE id = %s",
                (datetime.now(), user_id))

    # ---- reconnect episodes, onboarding stamp, household count (lifecycle) ----

    def get_reauth_paused_users(self) -> List[Dict]:
        """Paused active users whose service is not stopped, including those
        who already received reconnect email 1 (the money-protection sequence
        sends 2 and 3). Carries `timezone`: the sequence only mails inside the
        customer's own local window. Fail-safe -> []."""
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute("""
                    SELECT id, email, display_name, timezone, household_id, is_active,
                           google_id,
                           reconnect_episode_id, reauth_required_at,
                           reauth_email_sent_at, digests_stopped_at
                    FROM users
                    WHERE is_active = 1
                      AND NULLIF(CAST(digests_stopped_at AS TEXT), '') IS NULL
                      AND reauth_required_at IS NOT NULL
                """)
                return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] get_reauth_paused_users failed: {e}")
            return []

    def ensure_reconnect_episode(self, user_id: str) -> str:
        """Return the current reconnect episode id, minting one if empty.
        Mints a uuid internally (an id-generator for dual_write.py's
        purposes, same as mark_reauth_required)."""
        minted = str(uuid.uuid4())
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT reconnect_episode_id FROM users WHERE id = %s",
                    (user_id,))
                row = cursor.fetchone()
                existing = ''
                if row:
                    existing = (row['reconnect_episode_id'] or '').strip()
                if existing:
                    return existing
                cursor.execute(
                    "UPDATE users SET reconnect_episode_id = %s "
                    "WHERE id = %s AND (reconnect_episode_id IS NULL "
                    "OR reconnect_episode_id = '')",
                    (minted, user_id))
                cursor.execute(
                    "SELECT reconnect_episode_id FROM users WHERE id = %s",
                    (user_id,))
                row = cursor.fetchone()
                if row and (row['reconnect_episode_id'] or '').strip():
                    return row['reconnect_episode_id']
                return minted
        except Exception as e:
            print(f"[DB] ensure_reconnect_episode failed: {e}")
        return minted

    def stamp_onboarding_completed(self, user_id: str, when=None) -> bool:
        """Set onboarding_completed_at once; True if this call wrote."""
        stamp = when.isoformat() if hasattr(when, 'isoformat') else (
            when or datetime.utcnow().isoformat())
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET onboarding_completed_at = %s "
                    "WHERE id = %s AND onboarding_completed_at IS NULL",
                    (stamp, user_id))
                return cursor.rowcount == 1
        except Exception as e:
            print(f"[DB] stamp_onboarding_completed failed: {e}")
            return False

    def count_active_household_members(self, household_id: str) -> int:
        if not household_id:
            return 0
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT COUNT(*) FROM users WHERE household_id = %s "
                    "AND (is_active IS NULL OR is_active = 1)",
                    (household_id,))
                return int(cursor.fetchone()[0] or 0)
        except Exception as e:
            print(f"[DB] count_active_household_members failed: {e}")
            return 0

    def household_earliest_active_member_created_at(self, household_id: str):
        """Mirror of database.py's household_earliest_active_member_created_at.
        Returns a datetime (Postgres timestamp), same convention as every
        other timestamp read here; the caller already tolerates either
        shape."""
        if not household_id:
            return None
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT MIN(created_at) FROM users "
                    "WHERE household_id = %s AND is_active = 1",
                    (household_id,))
                row = cursor.fetchone()
            return row[0] if row else None
        except Exception as e:
            print(f"[DB] household_earliest_active_member_created_at failed: {e}")
            return None

    def first_letters_candidate_user_ids(self, max_letters: int,
                                          recent_days: int = 30) -> list:
        """Mirror of database.py's first_letters_candidate_user_ids.
        §2.4 catalog: datetime('now', ?) -> (NOW() AT TIME ZONE 'UTC') +
        %s::interval, same idiom as get_dismissed_items_detailed."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT u.id FROM users u "
                "WHERE u.is_active = 1 AND u.onboarding_complete = 1 "
                "AND u.created_at >= (NOW() AT TIME ZONE 'UTC') + %s::interval "
                "AND (SELECT COUNT(*) FROM digest_history h "
                "     WHERE h.user_id = u.id) < %s",
                (f'-{int(recent_days)} days', max_letters))
            rows = cursor.fetchall()
        return [r[0] for r in rows]

    def active_onboarded_user_ids(self) -> list:
        """Mirror of database.py's active_onboarded_user_ids."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT u.id FROM users u "
                "WHERE u.is_active = 1 AND u.onboarding_complete = 1"
            )
            rows = cursor.fetchall()
        return [r[0] for r in rows]

    # ---- lifecycle send log (lifecycle.py) ----

    def insert_lifecycle_send(self, *, id: str, user_id: str,
                              household_id: str = None, campaign: str,
                              step: str, trigger: str = None,
                              template_version: str = None,
                              eligibility: str = None,
                              suppression_reason: str = None,
                              send_status: str, provider_message_id: str = None,
                              episode_id: str = '',
                              created_at: str = None) -> bool:
        """Claim the unique (user_id, campaign, step, episode_id) slot.
        Same rules as database.py: a 'sent' row refuses; a fresh (< 15 min)
        'claimed' row refuses; a failed or stale-claimed row is retaken by
        compare-and-swap on the exact (send_status, created_at) just read.
        lifecycle_sends.created_at is TEXT on both backends (the isoformat
        string the writer supplies), so the lexical compares are the same
        here. IntegrityError on the INSERT race reads as a duplicate."""
        episode_id = episode_id or ''
        now = created_at or datetime.utcnow().isoformat()
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT send_status, created_at FROM lifecycle_sends "
                    "WHERE user_id = %s AND campaign = %s AND step = %s "
                    "AND episode_id = %s",
                    (user_id, campaign, step, episode_id))
                existing = cursor.fetchone()
                if existing:
                    prior_status = (existing['send_status'] or '')
                    prior_created_at = (existing['created_at'] or '')
                    # Provider acceptance without a durable receipt is a
                    # terminal uncertainty. Never blindly resend it. The
                    # same applies to an explicit provider suppression.
                    if prior_status in ('sent', 'unknown', 'suppressed'):
                        return False
                    if prior_status == 'claimed':
                        claim_cutoff = (datetime.utcnow()
                                        - timedelta(minutes=15)).isoformat()
                        if prior_created_at > claim_cutoff:
                            return False
                    cursor.execute(
                        "UPDATE lifecycle_sends SET send_status = %s, "
                        "trigger = %s, template_version = %s, eligibility = %s, "
                        "suppression_reason = %s, provider_message_id = NULL, "
                        "created_at = %s "
                        "WHERE user_id = %s AND campaign = %s AND step = %s "
                        "AND episode_id = %s AND COALESCE(send_status, '') = %s "
                        "AND COALESCE(created_at, '') = %s",
                        (send_status, trigger, template_version, eligibility,
                         suppression_reason, now, user_id, campaign, step,
                         episode_id, prior_status, prior_created_at))
                    return cursor.rowcount > 0
                cursor.execute(
                    """INSERT INTO lifecycle_sends (
                           id, user_id, household_id, campaign, step, trigger,
                           template_version, eligibility, suppression_reason,
                           send_status, provider_message_id, episode_id,
                           created_at
                       ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (id, user_id, household_id, campaign, step, trigger,
                     template_version, eligibility, suppression_reason,
                     send_status, provider_message_id, episode_id, now))
                return True
        except psycopg2.IntegrityError:
            return False
        except Exception as e:
            print(f"[DB] insert_lifecycle_send failed: {e}")
            return False

    def insert_lifecycle_send_if_absent(self, *, id: str, user_id: str,
                                        household_id: str = None,
                                        campaign: str, step: str,
                                        trigger: str = None,
                                        template_version: str = None,
                                        eligibility: str = None,
                                        send_status: str = 'queued',
                                        provider_message_id: str = None,
                                        episode_id: str = '',
                                        created_at: str = None) -> bool:
        """Create a lifecycle queue row without reclaiming an existing row
        (founder alert payloads are immutable). `INSERT OR IGNORE` ->
        `ON CONFLICT (user_id, campaign, step, episode_id) DO NOTHING`,
        targeting idx_lifecycle_sends_idempotency."""
        episode_id = episode_id or ''
        now = created_at or datetime.utcnow().isoformat()
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """INSERT INTO lifecycle_sends (
                       id, user_id, household_id, campaign, step, trigger,
                       template_version, eligibility, suppression_reason,
                       send_status, provider_message_id, episode_id, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NULL, %s, %s, %s, %s)
                    ON CONFLICT (user_id, campaign, step, episode_id) DO NOTHING""",
                    (id, user_id, household_id, campaign, step, trigger,
                     template_version, eligibility, send_status,
                     provider_message_id, episode_id, now))
                cursor.execute(
                    "SELECT id FROM lifecycle_sends WHERE user_id = %s "
                    "AND campaign = %s AND step = %s AND episode_id = %s",
                    (user_id, campaign, step, episode_id))
                row = cursor.fetchone()
                return bool(row and row[0] == id)
        except Exception as e:
            print(f"[DB] insert_lifecycle_send_if_absent failed: {e}")
            return False

    def update_lifecycle_send_status(self, user_id: str, campaign: str,
                                     step: str, episode_id: str,
                                     send_status: str,
                                     provider_message_id: str = None,
                                     expected_created_at: str = None) -> bool:
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                sql = (
                    "UPDATE lifecycle_sends SET send_status = %s, "
                    "provider_message_id = COALESCE(%s, provider_message_id) "
                    "WHERE user_id = %s AND campaign = %s AND step = %s "
                    "AND episode_id = %s")
                params = [send_status, provider_message_id, user_id,
                          campaign, step, episode_id or '']
                if expected_created_at is not None:
                    sql += " AND send_status = 'claimed' AND created_at = %s"
                    params.append(expected_created_at)
                cursor.execute(sql, tuple(params))
                if cursor.rowcount != 1:
                    return False
                cursor.execute(
                    "SELECT send_status, provider_message_id, created_at "
                    "FROM lifecycle_sends WHERE user_id = %s AND campaign = %s "
                    "AND step = %s AND episode_id = %s",
                    (user_id, campaign, step, episode_id or ''))
                row = cursor.fetchone()
                if not row:
                    return False
                return ((row[0] or '') == send_status and
                        (not provider_message_id or
                         (row[1] or '') == provider_message_id) and
                        (expected_created_at is None or
                         (row[2] or '') == expected_created_at))
        except Exception as e:
            print(f"[DB] update_lifecycle_send_status failed: {e}")
            return False

    def get_lifecycle_send(self, user_id: str, campaign: str, step: str,
                           episode_id: str) -> Optional[Dict]:
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT * FROM lifecycle_sends "
                    "WHERE user_id = %s AND campaign = %s AND step = %s "
                    "AND episode_id = %s",
                    (user_id, campaign, step, episode_id or ''))
                row = cursor.fetchone()
                return dict(row) if row else None
        except Exception as e:
            print(f"[DB] get_lifecycle_send failed: {e}")
            return None

    def lifecycle_send_exists(self, user_id: str, campaign: str, step: str,
                              episode_id: str) -> bool:
        row = self.get_lifecycle_send(user_id, campaign, step, episode_id)
        return bool(row and (row.get('send_status') or '') == 'sent')

    def list_lifecycle_sends(self, user_id: str, campaign: str,
                             step: str) -> list:
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT * FROM lifecycle_sends "
                    "WHERE user_id = %s AND campaign = %s AND step = %s "
                    "AND send_status = 'sent' "
                    "ORDER BY created_at ASC",
                    (user_id, campaign, step))
                return [dict(r) for r in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] list_lifecycle_sends failed: {e}")
            return []

    def list_lifecycle_sends_for_campaign(self, campaign: str,
                                           statuses=None) -> List[Dict]:
        """Return lifecycle rows for a durable queue owned by one campaign.
        `IN (...)` -> `= ANY(%s)` (Postgres native array param, same idiom
        as expire_stale_digest_jobs' trigger-source check)."""
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                sql = "SELECT * FROM lifecycle_sends WHERE campaign = %s"
                args = [campaign]
                if statuses:
                    sql += " AND send_status = ANY(%s)"
                    args.append(list(statuses))
                sql += " ORDER BY created_at ASC"
                cursor.execute(sql, args)
                return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] list_lifecycle_sends_for_campaign failed: {e}")
            return []

    # ---- payment dunning episodes (billing webhooks via lifecycle.py) ----

    def set_payment_dunning(self, user_id: str, episode_id: str):
        """Open (or keep) a payment-failure episode; the start stamp is
        kept across Stripe retries of the same invoice."""
        if not user_id or not episode_id:
            return
        now = datetime.utcnow().isoformat()
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET payment_dunning_episode_id = %s, "
                    "payment_dunning_started_at = COALESCE("
                    "payment_dunning_started_at, %s) WHERE id = %s",
                    (episode_id, now, user_id))
        except Exception as e:
            print(f"[DB] set_payment_dunning failed: {e}")

    def clear_payment_dunning(self, user_id: str):
        if not user_id:
            return
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE users SET payment_dunning_episode_id = NULL, "
                    "payment_dunning_started_at = NULL WHERE id = %s",
                    (user_id,))
        except Exception as e:
            print(f"[DB] clear_payment_dunning failed: {e}")

    def list_open_payment_dunning(self) -> List[Dict]:
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute("""
                    SELECT id, email, display_name, timezone, household_id, is_active,
                           payment_dunning_episode_id,
                           payment_dunning_started_at,
                           stripe_subscription_id, stripe_customer_id
                    FROM users
                    WHERE payment_dunning_episode_id IS NOT NULL
                      AND payment_dunning_episode_id != ''
                """)
                return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] list_open_payment_dunning failed: {e}")
            return []

    # ============ 2026-09-09 TRANSLATION SESSION, BATCH C ============
    # The texting channel's correction paths, the weekly number, the grade
    # ask stamps, the founder-only account audits, and the one-time
    # remediation sweeps. Same rules as batches A and B above.

    # ---- inbound SMS corrections (sms_inbound.py) ----

    def attribute_sms_items_to_kid(self, user_id: str, source_email_id: str,
                                   kid_name: str,
                                   overwrite: bool = False) -> int:
        """Set child_name on the rows minted from ONE inbound SMS; returns
        rows updated. Default targets only kid-less rows."""
        if not (user_id and source_email_id and (kid_name or '').strip()):
            return 0
        kid = kid_name.strip()
        n = 0
        blank_filter = ("AND (child_name IS NULL OR child_name = '' "
                        "     OR lower(child_name) IN "
                        "        ('family','unknown','both'))")
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                for table in ('pending_events', 'action_items'):
                    cursor.execute(
                        f"UPDATE {table} SET child_name = %s, "
                        f"kid_write_source = 'user' "
                        f"WHERE user_id = %s AND source_email_id = %s "
                        f"{'' if overwrite else blank_filter}",
                        (kid, user_id, source_email_id))
                    n += cursor.rowcount or 0
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] kid attribution failed (non-fatal): {e}")
            return 0
        return n

    def undo_sms_source(self, user_id: str, source_email_id: str,
                        reason: str = 'user_undo') -> int:
        """Recoverably HIDE every row minted from ONE inbound message."""
        if not (user_id and source_email_id):
            return 0
        n = 0
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                for table in ('pending_events', 'action_items'):
                    cursor.execute(
                        f"UPDATE {table} SET hidden_at = CURRENT_TIMESTAMP, "
                        f"hidden_reason = %s "
                        f"WHERE user_id = %s AND source_email_id = %s "
                        f"AND hidden_at IS NULL",
                        (reason, user_id, source_email_id))
                    n += cursor.rowcount or 0
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] undo failed (non-fatal): {e}")
            return 0
        return n

    def rename_sms_source_title(self, user_id: str, source_email_id: str,
                                new_title: str) -> int:
        """Rewrite the title/task of every un-hidden row from ONE SMS."""
        new_title = (new_title or '').strip()
        if not (user_id and source_email_id and new_title):
            return 0
        n = 0
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                for table, col in (('pending_events', 'title'),
                                   ('action_items', 'task')):
                    cursor.execute(
                        f"UPDATE {table} SET {col} = %s "
                        f"WHERE user_id = %s AND source_email_id = %s "
                        f"AND hidden_at IS NULL",
                        (new_title, user_id, source_email_id))
                    n += cursor.rowcount or 0
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] rename failed (non-fatal): {e}")
            return 0
        return n

    def get_sms_source_items(self, user_id: str,
                             source_email_id: str) -> List[Dict]:
        """Un-hidden rows from ONE inbound SMS, normalized to
        kind/title/date/child_name."""
        if not (user_id and source_email_id):
            return []
        out = []
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute(
                    "SELECT title, start_time AS date, child_name "
                    "FROM pending_events "
                    "WHERE user_id = %s AND source_email_id = %s "
                    "AND hidden_at IS NULL",
                    (user_id, source_email_id))
                for row in cursor.fetchall():
                    d = dict(row)
                    d['kind'] = 'event'
                    out.append(d)
                cursor.execute(
                    "SELECT task AS title, deadline AS date, child_name "
                    "FROM action_items "
                    "WHERE user_id = %s AND source_email_id = %s "
                    "AND hidden_at IS NULL",
                    (user_id, source_email_id))
                for row in cursor.fetchall():
                    d = dict(row)
                    d['kind'] = 'action'
                    out.append(d)
        except Exception as e:                        # noqa: BLE001
            print(f"[sms] source items lookup failed (non-fatal): {e}")
            return []
        return out

    # THE WEEKLY NUMBER (weekly_number.py) and its snapshot methods
    # (save_weekly_number_snapshot / finish_weekly_number_snapshot /
    # get_previous_weekly_number_snapshot / get_latest_weekly_number_
    # snapshot) were retired from database.py 2026-09-16 ("Delete retired
    # Digest 1.0 infrastructure", `a56c3f8b`) along with weekly_number.py
    # and cron_weekly_number.py themselves -- Digest 1.0-era infrastructure
    # with no place in the Digest-2.0-only product. Removed here to match;
    # the weekly_number_snapshots table's migration (0023) stays as
    # historical schema record, same as every other retired table's
    # migration in this codebase (see tests/test_schema_drift.py's
    # _KNOWN_RETIRED_MIGRATION_TABLES).

    # ---- grade-ask one-shots + texting beta (web_server) ----

    def mark_grade_ask_sent(self, user_id: str) -> bool:
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET grade_ask_sent_at = CURRENT_TIMESTAMP "
                "WHERE id = %s AND grade_ask_sent_at IS NULL",
                (user_id,),
            )
            return cursor.rowcount > 0

    def mark_grade_prompt_dismissed(self, user_id: str) -> bool:
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE users SET grade_prompt_dismissed_at = CURRENT_TIMESTAMP "
                "WHERE id = %s",
                (user_id,),
            )
            return cursor.rowcount > 0

    def has_texting_beta_request(self, email: str) -> bool:
        """True if this email has an unapproved texting-beta request."""
        if not (email or '').strip():
            return False
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT 1 FROM texting_beta_requests "
                    "WHERE email = %s AND approved_at IS NULL LIMIT 1",
                    ((email or '').strip().lower(),),
                )
                return cursor.fetchone() is not None
        except Exception:
            return False

    # ---- founder-only account audits (web_server admin) ----

    def get_gmail_broken_users_audit(self) -> List[Dict]:
        """Every active user whose Gmail connection is broken or missing,
        with the raw fields the caller classifies on. `has_access_token`
        comes back as a real boolean here (SQLite renders the same
        expression as 0/1); both are truthy the same way. Fail-safe -> []."""
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                cursor.execute("""
                    SELECT
                        u.id, u.email, u.display_name, u.created_at,
                        u.is_active, u.google_id,
                        u.reauth_required_at, u.reauth_email_sent_at,
                        u.reconnect_episode_id,
                        u.digests_stopped_at, u.pause_until,
                        u.grandfathered, u.stripe_customer_id,
                        u.stripe_subscription_id, u.trial_ends_at,
                        t.access_token IS NOT NULL AS has_access_token,
                        t.refresh_token AS refresh_token_raw,
                        t.updated_at AS token_updated_at,
                        (SELECT MAX(sent_at) FROM digest_history dh
                          WHERE dh.user_id = u.id) AS last_digest_at,
                        (SELECT COUNT(*) FROM digest_history dh2
                          WHERE dh2.user_id = u.id) AS total_digests_sent,
                        (SELECT dj.status FROM digest_jobs dj
                          WHERE dj.user_id = u.id
                          ORDER BY dj.created_at DESC LIMIT 1) AS last_job_status,
                        (SELECT dj.error FROM digest_jobs dj
                          WHERE dj.user_id = u.id
                          ORDER BY dj.created_at DESC LIMIT 1) AS last_job_error,
                        (SELECT dj.created_at FROM digest_jobs dj
                          WHERE dj.user_id = u.id
                          ORDER BY dj.created_at DESC LIMIT 1) AS last_job_at,
                        (SELECT COUNT(*) FROM digest_jobs dj4
                          WHERE dj4.user_id = u.id
                            AND dj4.status = 'skipped_reauth') AS skipped_reauth_count,
                        (SELECT MAX(ls.created_at) FROM lifecycle_sends ls
                          WHERE ls.user_id = u.id AND ls.campaign = 'reconnect'
                            AND ls.send_status = 'sent') AS last_reconnect_lifecycle_sent_at
                    FROM users u
                    LEFT JOIN user_tokens t ON t.user_id = u.id
                    WHERE u.is_active = 1
                      AND (u.google_id IS NULL OR u.google_id NOT LIKE 'pending:%%')
                """, [])
                return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"[DB] get_gmail_broken_users_audit failed: {e}")
            return []

    def get_account_status_for_emails(self, emails: List[str]) -> List[Dict]:
        """Read-only account-cleanup lookup, one row of raw facts per
        email (own account, household co-members, recipient-of rows).
        Fail-safe -> []."""
        out = []
        try:
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                for raw_email in emails:
                    email = (raw_email or '').strip().lower()
                    if not email:
                        continue
                    row = {'email': email, 'own_user': None,
                           'own_children_count': 0, 'own_has_token': False,
                           'own_total_digests_sent': 0,
                           'own_household_other_members': [],
                           'recipient_of': []}
                    cursor.execute(
                        "SELECT id, email, is_active, created_at, "
                        "household_id, role, stripe_subscription_id, "
                        "grandfathered, trial_ends_at, reauth_required_at "
                        "FROM users WHERE lower(email) = %s", (email,))
                    own = cursor.fetchone()
                    if own:
                        own = dict(own)
                        row['own_user'] = own
                        cursor.execute(
                            "SELECT COUNT(*) AS n FROM children WHERE user_id = %s",
                            (own['id'],))
                        row['own_children_count'] = cursor.fetchone()['n']
                        cursor.execute(
                            "SELECT 1 AS one FROM user_tokens WHERE user_id = %s",
                            (own['id'],))
                        row['own_has_token'] = cursor.fetchone() is not None
                        cursor.execute(
                            "SELECT COUNT(*) AS n FROM digest_history WHERE user_id = %s",
                            (own['id'],))
                        row['own_total_digests_sent'] = cursor.fetchone()['n']
                        if own.get('household_id'):
                            cursor.execute(
                                "SELECT id, email, role, is_active FROM users "
                                "WHERE household_id = %s AND id != %s",
                                (own['household_id'], own['id']))
                            row['own_household_other_members'] = [
                                dict(r) for r in cursor.fetchall()]
                    cursor.execute("""
                        SELECT dr.id, dr.is_active AS recipient_is_active,
                               dr.relationship,
                               u.id AS owner_user_id, u.email AS owner_email,
                               u.is_active AS owner_is_active,
                               u.stripe_subscription_id AS owner_stripe_sub,
                               u.grandfathered AS owner_grandfathered
                        FROM digest_recipients dr
                        JOIN users u ON u.id = dr.user_id
                        WHERE lower(dr.email) = %s
                    """, (email,))
                    row['recipient_of'] = [dict(r) for r in cursor.fetchall()]
                    out.append(row)
        except Exception as e:
            print(f"[DB] get_account_status_for_emails failed: {e}")
            return []
        return out

    # ---- orphaned user references (admin cleanup) ----

    # The table list and the spec builder are pure Python on the SQLite
    # side (they only read self.USER_ID_CLEANUP_TABLES); shared by name.
    USER_ID_CLEANUP_TABLES = _SQLiteDatabase.USER_ID_CLEANUP_TABLES
    _orphan_scan_specs = _SQLiteDatabase._orphan_scan_specs

    def _existing_tables(self, cursor) -> set:
        """sqlite_master's table list, Postgres edition."""
        cursor.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'")
        return {r[0] for r in cursor.fetchall()}

    def find_orphaned_user_refs(self, sample_cap: int = 10) -> Dict:
        """READ-ONLY scan; {table: {count, action, sample}} for tables with
        orphans. On Postgres most of these are impossible by foreign key,
        which is exactly what this scan should then report as empty."""
        with self._connection() as conn:
            plain = conn.cursor()
            existing = self._existing_tables(plain)
            cursor = self._dict_cursor(conn)
            out = {}
            for spec in self._orphan_scan_specs(existing):
                table = spec['table']
                where = spec['where']
                plain.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}")
                count = plain.fetchone()[0]
                if not count:
                    continue
                cursor.execute(
                    f"SELECT * FROM {table} WHERE {where} LIMIT %s",
                    (int(sample_cap),))
                out[table] = {
                    'count': count,
                    'action': spec['action'],
                    'sample': [dict(r) for r in cursor.fetchall()],
                }
        return out

    def cleanup_orphaned_user_refs(self) -> Dict:
        """Apply find_orphaned_user_refs()'s plan in one transaction."""
        with self._connection() as conn:
            cursor = conn.cursor()
            existing = self._existing_tables(cursor)
            results = {}
            for spec in self._orphan_scan_specs(existing):
                table = spec['table']
                where = spec['where']
                action = spec['action']
                if action == 'delete':
                    cursor.execute(f"DELETE FROM {table} WHERE {where}")
                elif action == 'null_converted_user_id':
                    cursor.execute(
                        f"UPDATE demo_funnel_leads SET converted_user_id = NULL WHERE {where}"
                    )
                elif action == 'null_invited_by_user_id':
                    cursor.execute(
                        f"UPDATE users SET invited_by_user_id = NULL WHERE {where}"
                    )
                else:
                    continue
                if cursor.rowcount:
                    results[table] = cursor.rowcount
        return results

    # ---- one-time remediation sweeps (admin endpoints) ----

    _JUDGE_UNHIDE_TABLES = _SQLiteDatabase._JUDGE_UNHIDE_TABLES

    def unhide_judge_relevance_rows(self, targets: list, chunk: int = 200) -> dict:
        """Clear the machine hide on an EXPLICIT list of rows; every guard
        re-checked inside the UPDATE's own WHERE. Chunked, fail-open per
        chunk. Same result dict as database.py."""
        res = {'requested': len(targets or []), 'unhidden': 0,
               'skipped_not_found': 0, 'skipped_wrong_reason': 0,
               'skipped_dismissed': 0, 'skipped_already_clear': 0,
               'errors': 0, 'wrong_reason_breakdown': {}, 'rows': []}
        targets = list(targets or [])
        step = max(1, int(chunk or 200))
        for start in range(0, len(targets), step):
            batch = targets[start:start + step]
            try:
                with self._connection() as conn:
                    cur = self._dict_cursor(conn)
                    for t in batch:
                        kind = (t.get('kind') or '').strip()
                        rid = t.get('id')
                        uid = t.get('user_id')
                        spec = self._JUDGE_UNHIDE_TABLES.get(kind)
                        if not spec or not rid or not uid:
                            res['skipped_not_found'] += 1
                            continue
                        table, idcol = spec
                        cur.execute(
                            f"SELECT hidden_at, hidden_reason, dismissed_at "
                            f"FROM {table} WHERE {idcol} = %s AND user_id = %s",
                            (rid, uid))
                        row = cur.fetchone()
                        if row is None:
                            res['skipped_not_found'] += 1
                            continue
                        if row['dismissed_at'] is not None:
                            res['skipped_dismissed'] += 1
                            continue
                        if row['hidden_reason'] is None and row['hidden_at'] is None:
                            res['skipped_already_clear'] += 1
                            continue
                        if row['hidden_reason'] != 'judge_relevance':
                            res['skipped_wrong_reason'] += 1
                            _k = row['hidden_reason'] or 'NULL'
                            res['wrong_reason_breakdown'][_k] = \
                                res['wrong_reason_breakdown'].get(_k, 0) + 1
                            continue
                        cur.execute(
                            f"UPDATE {table} SET hidden_at = NULL, "
                            f"hidden_reason = NULL, user_unhidden_at = %s, "
                            f"user_unhidden_source = %s "
                            f"WHERE {idcol} = %s AND user_id = %s "
                            f"  AND hidden_reason = 'judge_relevance' "
                            f"  AND dismissed_at IS NULL",
                            (datetime.now(), KEEP_SOURCE_MACHINE, rid, uid))
                        if cur.rowcount > 0:
                            res['unhidden'] += 1
                            res['rows'].append(
                                {'kind': kind, 'id': rid, 'user_id': uid,
                                 'title': t.get('title'),
                                 'signal': t.get('reason')})
                            print(f"[participant-unhide] un-hid {kind}:{rid} "
                                  f"user={uid} signal={t.get('reason')} "
                                  f"{(t.get('title') or '')[:70]}")
                        else:
                            res['skipped_wrong_reason'] += 1
            except Exception as e:    # noqa: BLE001 — one chunk must not abort
                res['errors'] += 1
                print(f"[participant-unhide] chunk failed (rows unchanged): {e}")
        return res

    def unhide_user_submitted_judge_drops(self, execute: bool = False,
                                          user_id: str = None) -> dict:
        """Clear judge hides on rows the PARENT sent us herself (sms-/fwd-
        sources), never overriding her own dismissal. Dry-run by default.
        LIKE wildcards are doubled for psycopg2's own %-interpolation."""
        res = {'count': 0, 'events': 0, 'actions': 0, 'sample': [],
               'executed': bool(execute)}
        _src = ("(source_email_id LIKE 'sms-%%' "
                "OR source_email_id LIKE 'fwd-%%')")
        _where = (f"hidden_at IS NOT NULL "
                  f"AND hidden_reason LIKE 'judge_relevance%%' "
                  f"AND dismissed_at IS NULL AND {_src}")
        try:
            _uf = " AND user_id = %s" if user_id else ""
            _args = [user_id] if user_id else []
            with self._connection() as conn:
                cursor = self._dict_cursor(conn)
                for table, title_col, date_col, kind in (
                        ('pending_events', 'title', 'start_time', 'event'),
                        ('action_items', 'task', 'deadline', 'action')):
                    cursor.execute(
                        f"SELECT {title_col} AS title, {date_col} AS d, "
                        f"hidden_reason FROM {table} "
                        f"WHERE {_where}{_uf}", _args)
                    rows = cursor.fetchall()
                    res['count'] += len(rows)
                    res['events' if kind == 'event' else 'actions'] = len(rows)
                    for r in rows[:20]:
                        res['sample'].append(
                            {'kind': kind, 'title': r['title'],
                             'date': r['d'], 'reason': r['hidden_reason']})
                    if execute and rows:
                        cursor.execute(
                            f"UPDATE {table} SET hidden_at = NULL, "
                            f"hidden_reason = NULL "
                            f"WHERE {_where}{_uf}", _args)
        except Exception as e:                        # noqa: BLE001
            print(f"[unhide-user-submitted] failed (non-fatal): {e}")
            res['error'] = str(e)
        return res

    def repair_availability_actionable(self, user_id: str,
                                       item_id: str) -> bool:
        """Force parent_actionable = 1 on ONE undated, untouched action
        item; every guard inside the UPDATE's WHERE. Never raises."""
        try:
            with self._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE action_items SET parent_actionable = 1 "
                    "WHERE item_id = %s AND user_id = %s "
                    "  AND parent_actionable IS NULL "
                    "  AND (deadline IS NULL OR TRIM(deadline) = '') "
                    "  AND dismissed_at IS NULL "
                    "  AND (done IS NULL OR done = 0) "
                    "  AND hidden_at IS NULL",
                    (item_id, user_id))
                return cursor.rowcount > 0
        except Exception as e:
            print(f"[DB] repair_availability_actionable failed: {e}")
            return False

# ============ Phase 1 vertical-slice status: METHOD TRANSLATION COMPLETE ============
#
# 373 of database.py's 377 methods translated (~99%). The only methods
# without a database_pg.py counterpart are the 5 permanently-unported
# bootstrap methods below — every real, translatable method has one.
# Full batch-by-batch narrative (18+ batches) lives in the plan doc's
# §5/§6; this footer is now just a pointer, not a running log.
#
# Permanently unported, by design, not a to-do: `_get_connection`/
# `_init_db` and `backfill_household_schedules`/`backfill_households`/
# `normalize_school_names` — SQLite boot-only bootstrap machinery with
# no Postgres equivalent (schema comes from Alembic migrations instead).
#
# ✅ RESOLVED 2026-07-26 (search the plan doc for "RESOLVED" under the
# old "MUST-FIX-BEFORE-CUTOVER" heading for the full writeup):
# `delete_user` now finds EVERY households row where this user is the
# recorded primary_user_id (not just their current households.household_id)
# and, per household, either deletes it (solo / abandoned orphan) or
# promotes the remaining active member to primary (live paired household —
# never deleted). The broader-than-households.household_id lookup was a
# genuine mid-implementation discovery, not part of the original scope:
# _handle_pair_callback (auth.py) auto-creates a solo household for every
# invited partner via create_user() and then abandons it when repointing
# them into the shared household, so a narrower fix still hit
# ForeignKeyViolation on the ordinary case of a partner deleting their
# account. Billing is deliberately untouched (a separate, already-existing
# founder-review mechanism owns that). This was a real behavior change to
# database.py, mirrored into this file in the same change — not a
# translation, its own reviewed commit per the hub's explicit request.
#
# Two documented, deliberately-unfixed SQLite-vs-Postgres BEHAVIOR
# divergences remain parked for Phase 3 dual-write validation (search
# the plan doc for each name): `get_pending_drips` and
# `get_abandoned_billing_eligible_users` both do a lexical TEXT-vs-
# `.isoformat()` cutoff comparison that's buggy under SQLite (same-day
# time-of-day can misjudge) but becomes a correct chronological
# comparison under Postgres — more correct there, intentionally not
# "fixed" on the SQLite side since that's a product change outside this
# migration's scope.
#
# Full gotcha catalog: §2.1 through §2.24 in the plan doc, plus the two
# named findings above (`get_hidden_judge_relevance_rows`'s broken
# action_items query — mirrored not fixed at the time, then FIXED on both
# backends 2026-08-02 when the judge over-drop remediation needed the
# action rows it was swallowing) and the `delete_user` finding.
# Migrations `0001` through `0008` cover every table/column this
# translation touched, applied and verified against local dev, local
# test, and the real Render dev Postgres instances (18.4).
#
# Verified: the full `test_database_dual.py` + `test_schema_drift.py` +
# `test_relative_date_translation.py` suite is green against local
# Postgres 18.4 and the real Render dev instance; the full local test
# suite (SQLite-backed, unrelated to this file) is green with zero
# regressions from any batch in this effort.
