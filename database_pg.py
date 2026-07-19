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

import os
import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Dict, List, Optional

import psycopg2
import psycopg2.extras
import psycopg2.pool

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


class PostgresDatabase:
    """Postgres-backed counterpart to `database.py`'s `Database` class.

    Same public method names/signatures/return shapes as `Database` for
    every method implemented here — callers (once Phase 3 wires this in)
    should not need to know which engine they're talking to.
    """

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
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            self._pool.putconn(conn)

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
                     landing_path: str = None, referer_url: str = None) -> str:
        """Create a new user and return their ID. Also creates their
        1-person household, matching database.py's create_user side effect."""
        user_id = str(uuid.uuid4())
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO users
                   (id, email, google_id, display_name, signup_cohort,
                    utm_source, utm_medium, utm_campaign, utm_content,
                    landing_path, referer_url)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (user_id, email, google_id, display_name, signup_cohort,
                 utm_source, utm_medium, utm_campaign, utm_content,
                 landing_path, referer_url)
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
            return dict(row) if row else None

    def get_user_by_email(self, email: str) -> Optional[Dict]:
        """Get a user by email."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM users WHERE email = %s", (email,))
            row = cursor.fetchone()
            return dict(row) if row else None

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
                           'camp_nudge_dismissed_at', 'phone', 'sms_opted_in_at']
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

    def get_active_users(self) -> List[Dict]:
        """Get all active users."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("SELECT * FROM users WHERE is_active = 1")
            return [dict(row) for row in cursor.fetchall()]

    def get_active_households(self) -> List[Dict]:
        """Return all active households (is_active=1 or NULL)."""
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute("""
                SELECT * FROM households
                 WHERE (is_active IS NULL OR is_active = 1)
            """)
            return [dict(row) for row in cursor.fetchall()]

    # ============ HOUSEHOLDS (partial — only what create_user needs) ============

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

    # ============ TOKEN MANAGEMENT ============
    # upsert_user_tokens is gotcha §2.3's easy case: SQLite's
    # `ON CONFLICT(user_id) DO UPDATE ... excluded.col` syntax is already
    # Postgres-compatible almost verbatim (Postgres wants EXCLUDED, but
    # unquoted identifiers are case-insensitive in both, so `excluded.col`
    # parses fine unchanged). Only the placeholder style needed to change.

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
                   scopes = excluded.scopes,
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

    def delete_user_tokens(self, user_id: str):
        """Delete OAuth tokens for a user."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM user_tokens WHERE user_id = %s", (user_id,))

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

    def mark_email_processed(self, email_id: str, subject: str, sender: str, user_id: str = None):
        """Mark an email as processed."""
        with self._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """INSERT INTO processed_emails
                   (email_id, user_id, subject, sender, processed_at)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (email_id, user_id) DO UPDATE SET
                   subject = EXCLUDED.subject,
                   sender = EXCLUDED.sender,
                   processed_at = EXCLUDED.processed_at""",
                (email_id, user_id, subject, sender, datetime.now())
            )


# ============ Phase 1 vertical-slice status ============
#
# Translated so far (21 of database.py's 364 methods): the full USERS group
# (create/get/update/billing/active-list), token management, Stripe webhook
# idempotency, processed_emails dedupe, and enough of HOUSEHOLDS for
# create_user's side effect to work end-to-end. Chosen because together
# they exercise every upsert gotcha in §2.3 (plain insert, ON CONFLICT DO
# UPDATE, INSERT OR IGNORE, INSERT OR REPLACE) against a real local
# Postgres, not just read on paper.
#
# Verified: tests/test_database_pg.py passes against a local Postgres 16
# instance (`dailynest_test` database, schema applied via
# `alembic upgrade head`).
#
# NOT yet translated (all of database.py's other 343 methods) — most
# valuable next targets, in order: pending_events / action_items (the
# other hot-write core tables), the relative-date SQL group (§2.4 — needs
# its own careful pass, not a mechanical port), and children/kid_profiles
# (exercises the JSON-blob-as-TEXT columns from §2.8). See the plan doc's
# "What's NOT done yet" section for the exact resumption point.
