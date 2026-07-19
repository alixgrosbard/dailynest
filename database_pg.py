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
import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Dict, List, Optional

# Pure-Python helpers with no DB dependency — reused directly from
# database.py rather than duplicated. Translating a helper function that
# never touches sqlite3 would just be copy-pasting Python for no reason.
from database import (
    _normalize_event_title,
    _events_are_similar,
    _named_kid_hide_floor_enabled,
    _reason_is_floored,
    _names_exactly_one_registered_kid,
)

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


    # ============ CHILDREN (partial — only what pending_events/action_items need) ============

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
                for json_field in ('keywords', 'allergies', 'activities', 'nicknames', 'programs'):
                    if child.get(json_field):
                        try:
                            child[json_field] = json.loads(child[json_field])
                        except (TypeError, ValueError):
                            child[json_field] = []
                children.append(child)
            return children

    # ============ PENDING_EVENTS — read/lifecycle methods ============
    # add_pending_event and its dedup-lookup twin find_pending_event_id's
    # INSERT path are deliberately NOT translated in this batch — see the
    # note at the bottom of this file. Everything else in the pending_events
    # CRUD/lifecycle surface is here.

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

    def get_week_ahead_events(self, user_id: str) -> list:
        """Get all upcoming pending events for a user (next 60 days).
        Deduplicates events with similar titles on the same date, and
        filters out events for children the user has not added.

        §2.4 catalog: date('now') -> (NOW() AT TIME ZONE 'UTC')::date;
        date('now', '+61 days') -> whole-day integer offset, not +INTERVAL
        (interval addition promotes date to timestamp — confirmed gotcha).
        Plus the ::text cast from get_unconfirmed_events above — start_time
        and end_time are both TEXT columns, and Postgres won't compare text
        to date/timestamp without an explicit cast (unlike SQLite's dynamic
        typing, which does the comparison as plain strings either way).
        """
        with self._connection() as conn:
            cursor = self._dict_cursor(conn)
            cursor.execute(
                """SELECT * FROM pending_events
                   WHERE user_id = %s
                   AND (start_time >= (NOW() AT TIME ZONE 'UTC')::date::text
                        OR end_time >= (NOW() AT TIME ZONE 'UTC')::date::text)
                   AND start_time < ((NOW() AT TIME ZONE 'UTC')::date + 61)::text
                   AND dismissed_at IS NULL
                   AND hidden_at IS NULL
                   ORDER BY start_time ASC""",
                (user_id,)
            )
            rows = [dict(row) for row in cursor.fetchall()]

        grouped = {}
        for row in rows:
            date_part = (row.get('start_time') or '')[:10]
            key = (date_part, _normalize_event_title(row.get('title', '')))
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

    def unhide_event(self, user_id: str, event_id: str) -> bool:
        """Clear hidden_at/reason on an event."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE pending_events
                       SET hidden_at = NULL, hidden_reason = NULL,
                           user_unhidden_at = %s
                       WHERE event_id = %s AND user_id = %s""",
                    (datetime.now(), event_id, user_id),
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

    # ============ ACTION_ITEMS — read/lifecycle methods ============
    # add_action_item's INSERT path is deliberately NOT translated in this
    # batch — see the note at the bottom of this file.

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
                              undated_recent_days: int = 30) -> List[Dict]:
        """Durable OPEN action items for the holistic briefing, analogous to
        get_week_ahead_events (events). Same §2.4 UTC-anchored translation
        as get_open_decisions."""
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
                         created_at DESC""",
                    (user_id,
                     f'-{int(overdue_grace_days)} days',
                     f'+{int(horizon_days)} days',
                     f'-{int(undated_recent_days)} days'))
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

    def unhide_action(self, user_id: str, item_id: str) -> bool:
        """Clear hidden_at/reason on an action item."""
        with self._connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    """UPDATE action_items
                       SET hidden_at = NULL, hidden_reason = NULL,
                           user_unhidden_at = %s
                       WHERE item_id = %s AND user_id = %s""",
                    (datetime.now(), item_id, user_id),
                )
                return cursor.rowcount > 0
            except Exception as e:
                print(f"[DB] unhide_action failed: {e}")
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


# ============ Phase 1 vertical-slice status ============
#
# Translated so far (50 of database.py's 364 methods): the full USERS group,
# token management, Stripe webhook idempotency, processed_emails dedupe,
# enough of HOUSEHOLDS for create_user's side effect, get_user_children
# (first real exercise of §2.8's JSON-blob-as-TEXT columns), and the full
# read/lifecycle surface of pending_events + action_items (get/confirm/
# dismiss/undismiss/hide/unhide/is_*, plus the digest-facing listing
# methods get_week_ahead_events, get_open_decisions, get_open_action_items).
#
# Deliberately NOT translated in this batch: add_pending_event and
# add_action_item. Read the source before assuming these are simple
# INSERTs — they aren't. Both call a title-cleaning module (title_utils),
# a multi-level child-name canonicalization resolver
# (_canonicalize_for_write -> _resolve_to_existing_child ->
# _resolve_canonical_kid_name, none of which are translated yet), and
# add_pending_event additionally runs a re-scan drift-dedup pass with its
# own relative-date query. Translating either faithfully means translating
# that whole dependency chain first — a genuinely separate, dedicated unit
# of work, not something to rush into the same batch as everything else
# here. Next up.
#
# Verified: tests/test_database_dual.py passes both backends (34 test
# functions x 2 backends = 68 total) against local Postgres 18.4 and the
# real Render dev instance. Every relative-date call site in this batch
# applies the §2.4 catalog's UTC-anchoring rule — and surfaced two more
# gotchas along the way (§2.17 TEXT-vs-date comparison, §2.18 substr() on
# a real timestamp column) that weren't visible from reading the source.
#
# NOT yet translated (~314 of database.py's other methods) — next targets:
# add_pending_event/add_action_item's full dependency chain (children
# canonicalization resolvers + title_utils), then children/kid_profiles
# (exercises the JSON-blob-as-TEXT columns from §2.8), then round out
# processed_emails/digest_jobs/digest_history. See the plan doc's "What's
# NOT done yet" section for the exact resumption point.
