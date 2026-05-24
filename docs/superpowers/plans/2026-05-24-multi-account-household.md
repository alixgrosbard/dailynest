# Multi-Account Household Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship a "household" model that lets one DailyNest subscription pair two real user accounts so both parents' Gmail inboxes feed one shared daily digest. Existing single users are silently migrated to 1-person households with no user-facing change.

**Architecture:** Introduce a `households` table that sits above `users`. State tables (events, action items, kids, etc.) gain a `household_id` column and read by household. The digest pipeline shifts from per-user to per-household, looping over each member's Gmail. Billing introduces a household Stripe price ($25/month annual or $28/month) that triggers at the moment a partner accepts an invite.

**Spec:** `docs/superpowers/specs/2026-05-23-multi-account-household-design.md`

**Tech Stack:** Flask, SQLite, APScheduler, Resend (transactional email), Stripe (subscriptions), Google OAuth, pytest (existing test suite at `tests/`).

---

## File structure

### New files

| Path | Responsibility |
|---|---|
| `templates/pair.html` | Trust page partner sees at `/pair/<token>` before OAuth |
| `templates/pair_invalid.html` | Expired or cancelled invite page |
| `templates/pair_youre_in.html` | Post-OAuth landing for the new partner |
| `scripts/send_household_announcement.py` | One-shot announcement email to all current customers |
| `tests/test_households.py` | CRUD + migration + scheduler tests for the household model |
| `tests/test_pairing_flow.py` | Routes + OAuth-branch tests for the invite flow |
| `tests/test_household_billing.py` | Billing transition tests (upgrade, grandfathered short-circuit, cancellation) |

### Modified files

| Path | What changes |
|---|---|
| `database.py` | New tables (`households`, `household_invites`), migration block, new CRUD methods (`insert_household`, `fetch_household`, `fetch_active_users_for_household`, `fetch_household_recipients`, `update_household_schedule`, invite CRUD, `add_household_id_columns`, `backfill_households`) |
| `auth.py` | New branch in `handle_oauth_callback` that detects `session['pair_token']` and creates a partner user inside the inviter's household |
| `web_server.py` | New routes (`POST /household/invite`, `GET /pair/<token>`, `POST /pair/<token>/accept`, `POST /admin/household/unpair`, `POST /admin/household/merge`). Dashboard pill + modal + banner additions. |
| `email_service.py` | `send_household_invite(inviter_name, partner_first_name, partner_email, token)` Resend template + `send_household_announcement(user)` for the one-shot announcement |
| `main.py` | Rename `run_digest_for_user` → `run_digest_for_household`. Keep a thin adapter `run_digest_for_user(user_id)` that resolves the household and delegates, so any existing call sites continue to work. |
| `smart_scanner.py` | No signature change — already accepts `(user, creds)`. Call site moves to a loop in `main.py`. |
| `claude_parser.py` | Add `dedup_raw_emails(raw_emails)` helper that collapses duplicates by `(normalized_subject, sender, sent_date)` before extraction. State writes accept `household_id`. |
| `digest_sender.py` | Add `send_household_digest(household_id)`. Recipient list builder uses household members + `digest_recipients`. |
| `scheduler.py` | Switch from per-user jobs (`digest_<user_id>`) to per-household jobs (`digest_household_<household_id>`). Rename `_load_user_jobs` → `_load_household_jobs`, `update_user_schedule` → `update_household_schedule`. |
| `billing.py` | New `upgrade_to_household(household_id)`. Webhook handler sets `households.is_active = 0` when primary's sub cancels. |
| `templates/dashboard_v3.html` | New "Add another inbox" pill (conditional on `household.member_count == 1`). Disambiguation tooltips on both pills. One-time dismissable banner. Modal markup. Hide "Manage billing" link for `role='partner'` users. |
| `templates/landing.html` | New "Scan one inbox / Scan both parents' inboxes" tier toggle above the existing Annual/Monthly toggle. JS refactor for tier×cadence lookup. CTA href params. |
| `CLAUDE.md` | Add a "Household model" subsection under "Database tables" describing the new tables and the pairing flow at a high level. |

### Render dashboard changes (manual)

- Create two new Stripe prices: household annual ($300/yr) + household monthly ($28/mo).
- Add env vars to the web service: `STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID`, `STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID`.

---

## Phase overview (8 phases, ~2 weeks)

| Phase | What ships | Deploy-safe? |
|---|---|---|
| 1 | Schema + migration. Every existing user becomes a 1-person household silently. | YES — no behavior change |
| 2 | Per-household digest pipeline. 1-person households run identically to before. | YES — no behavior change |
| 3 | Pairing flow backend (routes + email + OAuth branch). No dashboard UI yet. | YES — feature not visible until phase 4 |
| 4 | Billing wiring. Pair-accept triggers Stripe upgrade. | YES — exercised only via API in phase 4 |
| 5 | Dashboard "Add another inbox" pill + modal + tooltips + banner | YES — feature now live for users |
| 6 | Homepage pricing card tier toggle. New customers can sign up for household. | YES — independent of phases 1-5 (can ship anytime after billing) |
| 7 | Admin endpoints (unpair, merge). | YES |
| 8 | End-to-end QA, manual verification, announcement email send. | Final |

Each phase ends with a green test suite and is independently deployable. Phases 1-4 are invisible to users — the dashboard pill in phase 5 is what "launches" the feature for existing customers.

---

# Phase 1: Schema foundation + migration

**Goal:** Add `households` and `household_invites` tables, add `household_id` to all state tables, and run a one-shot backfill that puts every existing user into a 1-person household. No behavior changes.

## Task 1.1: Add `households` table + minimal CRUD

**Files:**
- Modify: `database.py` (add to `_init_db` and add CRUD methods near the end of the class)
- Test: `tests/test_households.py` (NEW)

- [ ] **Step 1: Write the failing test for table creation + insert**

Create `tests/test_households.py`:

```python
"""Tests for the household model (Phase 1: schema)."""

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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_households.py -v`
Expected: FAIL (`insert_household`, `fetch_household` do not exist).

- [ ] **Step 3: Add the schema in `database.py:_init_db()`**

Find the section in `database.py` that ends the last `CREATE TABLE IF NOT EXISTS` block (right before the `try/except` migration helpers). Add the `households` table creation:

```python
cursor.execute("""
    CREATE TABLE IF NOT EXISTS households (
        id TEXT PRIMARY KEY,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        primary_user_id TEXT NOT NULL,
        billing_tier TEXT NOT NULL DEFAULT 'individual',
        stripe_subscription_id TEXT,
        timezone TEXT NOT NULL DEFAULT 'America/New_York',
        digest_time TEXT NOT NULL DEFAULT '07:00',
        digest_frequency TEXT NOT NULL DEFAULT 'daily',
        digest_days TEXT NOT NULL DEFAULT 'everyday',
        is_active INTEGER NOT NULL DEFAULT 1,
        FOREIGN KEY (primary_user_id) REFERENCES users(id)
    )
""")
```

- [ ] **Step 4: Add `insert_household` and `fetch_household` methods on the `Database` class**

Add near the bottom of `database.py` (before the closing of the `Database` class), following the existing CRUD style:

```python
def insert_household(self, primary_user_id, billing_tier, stripe_subscription_id,
                     timezone, digest_time, digest_frequency, digest_days):
    """Create a new household row. Returns the household id (uuid hex)."""
    hh_id = uuid.uuid4().hex
    with self._connection() as conn:
        conn.execute("""
            INSERT INTO households (id, primary_user_id, billing_tier,
                                    stripe_subscription_id, timezone, digest_time,
                                    digest_frequency, digest_days)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (hh_id, primary_user_id, billing_tier, stripe_subscription_id,
              timezone, digest_time, digest_frequency, digest_days))
        conn.commit()
    return hh_id

def fetch_household(self, household_id):
    """Return household row as dict, or None if missing."""
    with self._connection() as conn:
        row = conn.execute(
            "SELECT * FROM households WHERE id = ?", (household_id,)
        ).fetchone()
    return dict(row) if row else None
```

Verify `import uuid` is at the top of `database.py` (it almost certainly is, but add if missing).

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/test_households.py::TestHouseholdsTable -v`
Expected: All 3 tests PASS.

- [ ] **Step 6: Commit**

```bash
git add database.py tests/test_households.py
git commit -m "households: add households table + insert/fetch CRUD"
```

---

## Task 1.2: Add `household_invites` table + invite CRUD

**Files:**
- Modify: `database.py`
- Test: `tests/test_households.py` (extend)

- [ ] **Step 1: Write failing tests for invite CRUD**

Append to `tests/test_households.py`:

```python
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
        temp_db.mark_household_invite_accepted(invite['id'], partner_user_id)
        refreshed = temp_db.fetch_household_invite_by_token(invite['token'])
        assert refreshed['accepted_at'] is not None
        assert refreshed['accepted_user_id'] == partner_user_id
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_households.py::TestHouseholdInvites -v`
Expected: FAIL (invite CRUD methods don't exist).

- [ ] **Step 3: Add the `household_invites` table in `_init_db()`**

Right after the `households` table block from Task 1.1, add:

```python
cursor.execute("""
    CREATE TABLE IF NOT EXISTS household_invites (
        id TEXT PRIMARY KEY,
        household_id TEXT NOT NULL,
        inviter_user_id TEXT NOT NULL,
        partner_email TEXT NOT NULL,
        partner_first_name TEXT,
        token TEXT NOT NULL UNIQUE,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        expires_at TIMESTAMP NOT NULL,
        accepted_at TIMESTAMP,
        accepted_user_id TEXT,
        cancelled_at TIMESTAMP,
        FOREIGN KEY (household_id) REFERENCES households(id),
        FOREIGN KEY (inviter_user_id) REFERENCES users(id)
    )
""")
cursor.execute(
    "CREATE INDEX IF NOT EXISTS idx_household_invites_token ON household_invites(token)"
)
cursor.execute(
    "CREATE INDEX IF NOT EXISTS idx_household_invites_household ON household_invites(household_id)"
)
```

- [ ] **Step 4: Add invite CRUD methods**

Add to the `Database` class:

```python
def create_household_invite(self, household_id, inviter_user_id, partner_email,
                            partner_first_name):
    """Create an invite, auto-cancelling any prior pending invite for the same household.

    Returns the new invite as a dict.
    """
    import secrets
    from datetime import datetime, timedelta

    invite_id = uuid.uuid4().hex
    token = secrets.token_urlsafe(32)
    expires_at = (datetime.utcnow() + timedelta(days=7)).strftime('%Y-%m-%d %H:%M:%S')

    with self._connection() as conn:
        # Cancel any prior pending invite for this household
        conn.execute("""
            UPDATE household_invites
               SET cancelled_at = CURRENT_TIMESTAMP
             WHERE household_id = ?
               AND accepted_at IS NULL
               AND cancelled_at IS NULL
        """, (household_id,))

        conn.execute("""
            INSERT INTO household_invites (id, household_id, inviter_user_id,
                                           partner_email, partner_first_name,
                                           token, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (invite_id, household_id, inviter_user_id, partner_email,
              partner_first_name, token, expires_at))
        conn.commit()

    return self.fetch_household_invite_by_token(token)

def fetch_household_invite_by_token(self, token):
    """Return invite row by token, or None."""
    with self._connection() as conn:
        row = conn.execute(
            "SELECT * FROM household_invites WHERE token = ?", (token,)
        ).fetchone()
    return dict(row) if row else None

def mark_household_invite_accepted(self, invite_id, accepted_user_id):
    """Mark invite as accepted. Does nothing if invite doesn't exist."""
    with self._connection() as conn:
        conn.execute("""
            UPDATE household_invites
               SET accepted_at = CURRENT_TIMESTAMP,
                   accepted_user_id = ?
             WHERE id = ?
        """, (accepted_user_id, invite_id))
        conn.commit()
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/test_households.py::TestHouseholdInvites -v`
Expected: All 5 tests PASS.

- [ ] **Step 6: Commit**

```bash
git add database.py tests/test_households.py
git commit -m "households: add household_invites table + invite CRUD with cancel-prior semantics"
```

---

## Task 1.3: Add new columns to `users` table + migration

**Files:**
- Modify: `database.py`
- Test: `tests/test_households.py`

- [ ] **Step 1: Write failing test for user columns**

Append to `tests/test_households.py`:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_households.py::TestUserHouseholdColumns -v`
Expected: FAIL (columns missing or `update_user` rejects `household_id`).

- [ ] **Step 3: Add column migrations in `_init_db()`**

Find the cluster of `try/except` migration blocks that add user columns (search for `ALTER TABLE users ADD COLUMN`). Add a new one at the end of that cluster:

```python
try:
    cursor.execute("SELECT household_id FROM users LIMIT 1")
except sqlite3.OperationalError:
    cursor.execute("ALTER TABLE users ADD COLUMN household_id TEXT")
    cursor.execute("ALTER TABLE users ADD COLUMN role TEXT DEFAULT 'primary'")
    cursor.execute("ALTER TABLE users ADD COLUMN invited_by_user_id TEXT")
    cursor.execute("ALTER TABLE users ADD COLUMN invite_accepted_at TIMESTAMP")
```

- [ ] **Step 4: Allow `update_user` to accept the new fields**

Find the `allowed_fields` list in the `update_user` method (around `database.py:1907`). Add the new columns:

```python
allowed_fields = ['display_name', 'digest_time', 'timezone', 'onboarding_complete',
                  'is_active', 'last_login', 'digest_frequency', 'digest_days',
                  'grandfathered', 'trial_ends_at', 'saturday_recap_enabled',
                  'seen_first_saturday_recap', 'first_assign_nudge_seen_at',
                  'partner_nudge_dismissed_at', 'explainer_dismissed_at',
                  'household_id', 'role', 'invited_by_user_id', 'invite_accepted_at']
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/test_households.py::TestUserHouseholdColumns -v`
Expected: 2 tests PASS.

- [ ] **Step 6: Commit**

```bash
git add database.py tests/test_households.py
git commit -m "households: add household_id, role, invited_by_user_id, invite_accepted_at to users"
```

---

## Task 1.4: Add `household_id` column to all state tables

**Files:**
- Modify: `database.py`
- Test: `tests/test_households.py`

- [ ] **Step 1: Write failing test that asserts every state table has household_id**

Append to `tests/test_households.py`:

```python
class TestStateTableHouseholdColumn:
    STATE_TABLES = [
        'children', 'pending_events', 'action_items', 'digest_history',
        'digest_jobs', 'content_categories', 'watched_senders', 'child_history',
        'digest_recipients', 'digest_parents', 'item_assignments',
        'kid_profiles', 'extracted_entities', 'learned_senders',
    ]

    def test_all_state_tables_have_household_id_column(self, temp_db):
        with temp_db._connection() as conn:
            for table in self.STATE_TABLES:
                cols = [row['name'] for row in conn.execute(f"PRAGMA table_info({table})")]
                assert 'household_id' in cols, f"{table} missing household_id"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_households.py::TestStateTableHouseholdColumn -v`
Expected: FAIL — first table fails the assertion.

- [ ] **Step 3: Add a single migration block that adds `household_id` to all state tables**

In `_init_db()` after the user-columns block from Task 1.3, add:

```python
_STATE_TABLES_FOR_HOUSEHOLD = [
    'children', 'pending_events', 'action_items', 'digest_history',
    'digest_jobs', 'content_categories', 'watched_senders', 'child_history',
    'digest_recipients', 'digest_parents', 'item_assignments',
    'kid_profiles', 'extracted_entities', 'learned_senders',
]
for _table in _STATE_TABLES_FOR_HOUSEHOLD:
    try:
        cursor.execute(f"SELECT household_id FROM {_table} LIMIT 1")
    except sqlite3.OperationalError:
        cursor.execute(f"ALTER TABLE {_table} ADD COLUMN household_id TEXT")
    # idempotent index for the new lookup column
    try:
        cursor.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{_table}_household ON {_table}(household_id)"
        )
    except sqlite3.OperationalError:
        pass
```

Note: this loop only adds the column. The backfill (populating `household_id` from each row's `user_id`) is Task 1.5.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_households.py::TestStateTableHouseholdColumn -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add database.py tests/test_households.py
git commit -m "households: add household_id column + index to all state tables"
```

---

## Task 1.5: Backfill — every existing user becomes a 1-person household

**Files:**
- Modify: `database.py` (add backfill function + call it from `_init_db()`)
- Test: `tests/test_households.py`

- [ ] **Step 1: Write failing test for backfill**

Append to `tests/test_households.py`:

```python
class TestBackfill:
    def test_existing_users_get_one_person_households(self, temp_db):
        # Pre-existing users
        u1 = temp_db.create_user("alice@example.com", "g-alice", "Alice")
        u2 = temp_db.create_user("bob@example.com", "g-bob", "Bob")
        temp_db.update_user(u1, grandfathered=1, stripe_subscription_id='sub_alice')
        temp_db.update_user(u2, stripe_subscription_id='sub_bob')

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
        temp_db.add_child(uid, name="Kiddo", school="ABC", grade_or_class="1")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        # Verify the child row picked up the household_id
        with temp_db._connection() as conn:
            row = conn.execute(
                "SELECT household_id FROM children WHERE user_id = ?", (uid,)
            ).fetchone()
            assert row['household_id'] == hh_id
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_households.py::TestBackfill -v`
Expected: FAIL — `backfill_households` doesn't exist.

- [ ] **Step 3: Implement `backfill_households` method**

Add to the `Database` class:

```python
def backfill_households(self):
    """Idempotent backfill: every user without a household_id gets a 1-person household.
    Also populates household_id on all state tables.

    Safe to run multiple times; only acts on rows where household_id IS NULL.
    """
    state_tables = [
        'children', 'pending_events', 'action_items', 'digest_history',
        'digest_jobs', 'content_categories', 'watched_senders', 'child_history',
        'digest_recipients', 'digest_parents', 'item_assignments',
        'kid_profiles', 'extracted_entities', 'learned_senders',
    ]

    with self._connection() as conn:
        users_without_household = conn.execute("""
            SELECT id, stripe_subscription_id, timezone, digest_time,
                   digest_frequency, digest_days, grandfathered, is_active
              FROM users
             WHERE household_id IS NULL
        """).fetchall()

        for user in users_without_household:
            hh_id = uuid.uuid4().hex
            tier = 'grandfathered' if (user['grandfathered'] or 0) else 'individual'
            conn.execute("""
                INSERT INTO households (id, primary_user_id, billing_tier,
                                        stripe_subscription_id, timezone, digest_time,
                                        digest_frequency, digest_days, is_active)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                hh_id, user['id'], tier,
                user['stripe_subscription_id'],
                user['timezone'] or 'America/New_York',
                user['digest_time'] or '07:00',
                user['digest_frequency'] or 'daily',
                user['digest_days'] or 'everyday',
                user['is_active'] if user['is_active'] is not None else 1,
            ))
            conn.execute(
                "UPDATE users SET household_id = ?, role = 'primary' WHERE id = ?",
                (hh_id, user['id'])
            )

        # Populate household_id on state tables for rows still missing it
        for table in state_tables:
            conn.execute(f"""
                UPDATE {table}
                   SET household_id = (SELECT household_id FROM users WHERE users.id = {table}.user_id)
                 WHERE household_id IS NULL
                   AND user_id IS NOT NULL
            """)

        conn.commit()
```

- [ ] **Step 4: Wire backfill into `_init_db()` (runs automatically on app start)**

At the end of `_init_db()` (after all the `try/except` migration blocks), add:

```python
# One-shot backfill — idempotent, only acts on rows with NULL household_id
self.backfill_households()
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/test_households.py::TestBackfill -v`
Expected: All 3 tests PASS.

- [ ] **Step 6: Run the full test suite to make sure we didn't break anything**

Run: `pytest tests/ -v`
Expected: All tests PASS (any pre-existing tests + the new household tests).

- [ ] **Step 7: Commit**

```bash
git add database.py tests/test_households.py
git commit -m "households: backfill existing users into 1-person households + populate state tables"
```

---

## Task 1.6: Snapshot prod and dry-run the migration locally

**Files:**
- Create: `scripts/dryrun_household_migration.py`

- [ ] **Step 1: Write the dry-run script**

```python
"""
Dry-run the household migration against a copy of the prod SQLite database.

Usage:
    1. Download /var/data/dailynest.db from Render into /tmp/dailynest-prod.db
    2. python scripts/dryrun_household_migration.py /tmp/dailynest-prod.db

The script:
  - Copies the snapshot to /tmp/dailynest-migration-test.db (never touches the source)
  - Runs Database._init_db() against the copy (triggers migrations + backfill)
  - Asserts every user has a household_id
  - Asserts every state-table row has a household_id where user_id is set
  - Prints summary counts
"""

import shutil
import sys
import os

# Ensure project root is on path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database


def main():
    if len(sys.argv) != 2:
        print("usage: python scripts/dryrun_household_migration.py <path-to-snapshot.db>")
        sys.exit(1)

    src = sys.argv[1]
    if not os.path.exists(src):
        print(f"snapshot not found: {src}")
        sys.exit(1)

    dst = "/tmp/dailynest-migration-test.db"
    shutil.copy(src, dst)
    print(f"Copied snapshot to {dst}")

    db = Database(db_path=dst)
    print("Migration + backfill ran successfully.")

    with db._connection() as conn:
        n_users = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()['c']
        n_users_missing = conn.execute(
            "SELECT COUNT(*) AS c FROM users WHERE household_id IS NULL"
        ).fetchone()['c']
        n_households = conn.execute("SELECT COUNT(*) AS c FROM households").fetchone()['c']

        print(f"Users: {n_users}  (missing household_id: {n_users_missing})")
        print(f"Households: {n_households}")

        assert n_users_missing == 0, "Migration left some users without a household_id"
        assert n_households == n_users, "Expected one household per user after backfill"

        # Spot-check state tables
        for table in ['children', 'pending_events', 'action_items', 'digest_recipients']:
            total = conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()['c']
            missing = conn.execute(
                f"SELECT COUNT(*) AS c FROM {table} WHERE household_id IS NULL AND user_id IS NOT NULL"
            ).fetchone()['c']
            print(f"  {table}: total={total}, missing_household_id (with user_id)={missing}")
            assert missing == 0, f"{table} has rows with user_id but no household_id"

    print("\nDry-run OK — migration is safe.")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Document how to run it (do NOT execute against prod yet)**

This script is for manual use right before the phase-1 deploy. The actual exercise:

1. SSH to Render web shell (or use the disk-snapshot UI).
2. `cp /var/data/dailynest.db /tmp/snapshot.db`
3. Download to local machine.
4. Run `python scripts/dryrun_household_migration.py /tmp/snapshot.db`.
5. Verify output: zero missing household_ids, households == users count.

No commit step needed if you only ran the dry-run — nothing changes in the repo.

- [ ] **Step 3: Commit the script**

```bash
git add scripts/dryrun_household_migration.py
git commit -m "households: dry-run script for the migration against a prod snapshot"
```

---

## Phase 1 acceptance criteria

- [ ] `pytest tests/test_households.py -v` is green (all 13+ tests pass)
- [ ] `pytest tests/ -v` is green (no regressions in existing tests)
- [ ] Running `python scripts/dryrun_household_migration.py /tmp/snapshot.db` against a copy of prod completes with "Dry-run OK"
- [ ] On the dev box, restarting the Flask app twice in a row produces no errors and no duplicate households (idempotency)

When all green: **Phase 1 is deploy-safe.** Push to main; Render auto-deploys; on boot, `_init_db()` runs the migration + backfill. Verify with the health check + `/admin/health?key=…`.

---

# Phase 2: Per-household digest pipeline

**Goal:** Switch the digest pipeline from per-user to per-household. For a 1-person household (i.e., everyone today), behavior must be byte-identical.

## Task 2.1: Add `fetch_active_users_for_household` and `fetch_household_recipients`

**Files:**
- Modify: `database.py`
- Test: `tests/test_households.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_households.py`:

```python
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
        # Plus an existing digest_recipient on that household
        temp_db.add_digest_recipient(u1, "grandma@example.com", "Grandma")
        # Re-run backfill so the new digest_recipient row picks up household_id
        temp_db.backfill_households()

        recipients = temp_db.fetch_household_recipients(hh_id)
        emails = sorted([r['email'] for r in recipients])
        assert "a@example.com" in emails
        assert "b@example.com" in emails
        assert "grandma@example.com" in emails
        # No duplicates
        assert len(emails) == len(set(emails))
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_households.py::TestHouseholdQueries -v`
Expected: FAIL — methods don't exist.

- [ ] **Step 3: Implement the methods on `Database`**

```python
def fetch_active_users_for_household(self, household_id):
    """Return all active (is_active=1) users belonging to a household."""
    with self._connection() as conn:
        rows = conn.execute("""
            SELECT * FROM users
             WHERE household_id = ?
               AND (is_active IS NULL OR is_active = 1)
             ORDER BY (role = 'primary') DESC, created_at ASC
        """, (household_id,)).fetchall()
    return [dict(r) for r in rows]

def fetch_household_recipients(self, household_id):
    """Return all delivery targets for a household digest.

    Combines household members' own emails + every row in digest_recipients
    keyed to this household. Deduplicates by email (case-insensitive).
    Returns list of dicts with keys: email, display_name.
    """
    seen = {}
    members = self.fetch_active_users_for_household(household_id)
    for m in members:
        key = (m['email'] or '').strip().lower()
        if key and key not in seen:
            seen[key] = {'email': m['email'], 'display_name': m.get('display_name') or ''}
    with self._connection() as conn:
        rows = conn.execute("""
            SELECT email, display_name FROM digest_recipients
             WHERE household_id = ?
        """, (household_id,)).fetchall()
    for r in rows:
        key = (r['email'] or '').strip().lower()
        if key and key not in seen:
            seen[key] = {'email': r['email'], 'display_name': r['display_name'] or ''}
    return list(seen.values())
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_households.py::TestHouseholdQueries -v`
Expected: All 3 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add database.py tests/test_households.py
git commit -m "households: fetch_active_users_for_household + fetch_household_recipients"
```

---

## Task 2.2: Raw-email dedup helper in `claude_parser.py`

**Files:**
- Modify: `claude_parser.py`
- Test: `tests/test_parser_validators.py` (extend) or new `tests/test_parser_dedup.py`

- [ ] **Step 1: Write a failing test**

Create `tests/test_parser_dedup.py`:

```python
"""Tests for the cross-inbox raw-email dedup pass added for households."""

from claude_parser import dedup_raw_emails


def _email(subject, sender, sent_date, message_id, body="hello"):
    return {
        'subject': subject,
        'sender': sender,
        'sent_date': sent_date,
        'message_id': message_id,
        'body': body,
    }


class TestDedupRawEmails:
    def test_passes_through_unique_emails(self):
        a = _email("Picture Day", "school@abc.edu", "2026-05-20", "msg-1")
        b = _email("Soccer Practice", "coach@xyz.org", "2026-05-20", "msg-2")
        out = dedup_raw_emails([a, b])
        assert len(out) == 2

    def test_collapses_same_subject_sender_date(self):
        a = _email("Picture Day Reminder!", "school@abc.edu", "2026-05-20", "msg-mom")
        b = _email("Picture Day Reminder!", "school@abc.edu", "2026-05-20", "msg-dad")
        out = dedup_raw_emails([a, b])
        assert len(out) == 1

    def test_normalizes_whitespace_and_case_in_subject(self):
        a = _email("  Picture Day  ", "school@abc.edu", "2026-05-20", "m1")
        b = _email("picture day",       "school@abc.edu", "2026-05-20", "m2")
        out = dedup_raw_emails([a, b])
        assert len(out) == 1

    def test_different_dates_are_not_dedup(self):
        a = _email("Picture Day", "school@abc.edu", "2026-05-20", "m1")
        b = _email("Picture Day", "school@abc.edu", "2026-05-21", "m2")
        out = dedup_raw_emails([a, b])
        assert len(out) == 2

    def test_handles_empty_input(self):
        assert dedup_raw_emails([]) == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_parser_dedup.py -v`
Expected: FAIL — `dedup_raw_emails` doesn't exist.

- [ ] **Step 3: Implement `dedup_raw_emails` in `claude_parser.py`**

Add near the top of `claude_parser.py` (after imports, before the main extractor classes):

```python
def dedup_raw_emails(raw_emails):
    """Collapse duplicate copies of the same kid-related email across inboxes.

    Two parents in one household often receive the same school/activity email
    (cc'd, group-list, forwarded). We dedup by (normalized_subject, sender, sent_date)
    BEFORE the Claude extraction pass — saves AI cost and prevents two action
    items from one underlying event.

    The first occurrence wins (so we keep the message_id we already have).
    """
    seen_keys = set()
    deduped = []
    for email in raw_emails:
        subject = (email.get('subject') or '').strip().lower()
        # Collapse internal whitespace
        subject = ' '.join(subject.split())
        sender = (email.get('sender') or '').strip().lower()
        sent_date = (email.get('sent_date') or '').strip()
        key = (subject, sender, sent_date)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        deduped.append(email)
    return deduped
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_parser_dedup.py -v`
Expected: All 5 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add claude_parser.py tests/test_parser_dedup.py
git commit -m "households: dedup_raw_emails helper to collapse same-email copies across inboxes"
```

---

## Task 2.3: Rename `run_digest_for_user` → `run_digest_for_household` with compat shim

**Files:**
- Modify: `main.py`
- Modify: `scheduler.py` (only the call site, not the scheduling logic — that's Task 2.4)
- Test: `tests/test_digest.py` (extend)

- [ ] **Step 1: Write a failing test for the new entry point**

Append to `tests/test_digest.py` (or create a new section in the existing class):

```python
class TestRunDigestForHousehold:
    def test_solo_household_calls_per_user_pipeline(self, temp_db, monkeypatch):
        """For a 1-person household, the household-level entry point should
        behave identically to the old per-user one."""
        uid = temp_db.create_user("solo@example.com", "g-s", "Solo")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']

        called_with = []

        # Stub out the actual scan + parse + send so we just verify the orchestration
        import main
        monkeypatch.setattr(main, "_scan_user_inbox", lambda user, creds: [])
        monkeypatch.setattr(main, "_parse_and_persist",
                            lambda hh_id, raw_emails: called_with.append(('parse', hh_id, len(raw_emails))))
        monkeypatch.setattr(main, "_send_household_digest",
                            lambda hh_id: called_with.append(('send', hh_id)))
        monkeypatch.setattr(main, "_get_credentials_for_user", lambda uid: object())

        main.run_digest_for_household(hh_id, db=temp_db)

        assert ('parse', hh_id, 0) in called_with
        assert ('send', hh_id) in called_with

    def test_compat_shim_run_digest_for_user_delegates(self, temp_db, monkeypatch):
        uid = temp_db.create_user("a@b.com", "g-a", "A")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']

        called = []
        import main
        monkeypatch.setattr(main, "run_digest_for_household",
                            lambda hh, db=None: called.append(hh))

        main.run_digest_for_user(uid, db=temp_db)
        assert called == [hh_id]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_digest.py::TestRunDigestForHousehold -v`
Expected: FAIL — `run_digest_for_household` and helpers don't exist.

- [ ] **Step 3: Refactor `main.py` to expose `run_digest_for_household` + compat shim**

Locate the existing `run_digest_for_user(user_id)` function in `main.py`. Refactor as follows:

```python
# Existing run_digest_for_user becomes a thin shim
def run_digest_for_user(user_id, db=None):
    """Compatibility shim — resolves the user's household and delegates.

    Kept so any older call sites (manual admin tools, ad-hoc scripts) keep
    working. New callers should use run_digest_for_household directly.
    """
    if db is None:
        db = Database()
    user = db.get_user(user_id)
    if not user or not user.get('household_id'):
        # Defensive: if a user somehow has no household, backfill creates one
        db.backfill_households()
        user = db.get_user(user_id)
    return run_digest_for_household(user['household_id'], db=db)


def run_digest_for_household(household_id, db=None):
    """Orchestrate one digest for a household.

    - Loops over each active member's Gmail, scans for kid-related email.
    - Dedupes duplicate copies of the same email across inboxes.
    - Runs the existing parse + persist pipeline (state is household-scoped).
    - Sends one digest per recipient (household members + digest_recipients).
    """
    if db is None:
        db = Database()
    hh = db.fetch_household(household_id)
    if not hh:
        return

    members = db.fetch_active_users_for_household(household_id)
    raw_emails = []
    for user in members:
        creds = _get_credentials_for_user(user['id'])
        if not creds:
            log_inbox_degraded(household_id, user['id'], reason='token_invalid')
            continue
        try:
            raw_emails.extend(_scan_user_inbox(user, creds))
        except Exception as e:
            log_inbox_degraded(household_id, user['id'], reason=f'scan_error: {e}')

    from claude_parser import dedup_raw_emails
    raw_emails = dedup_raw_emails(raw_emails)

    _parse_and_persist(household_id, raw_emails)
    _send_household_digest(household_id)
```

Refactor the existing scan/parse/send blocks in `main.py` into the three helpers (`_scan_user_inbox`, `_parse_and_persist`, `_send_household_digest`). If those exact helpers don't exist yet, extract them from whatever inline code is in the current `run_digest_for_user`. Keep behavior byte-identical for a 1-person household.

Add a helper:

```python
def _get_credentials_for_user(user_id):
    """Return refreshed Google credentials for this user, or None if invalid/revoked."""
    from token_manager import get_credentials
    try:
        return get_credentials(user_id)
    except Exception:
        return None


def log_inbox_degraded(household_id, user_id, reason):
    """Emit a structured log line so admin alerts can pick this up later."""
    import logging
    logging.warning(
        "household_inbox_degraded household=%s user=%s reason=%s",
        household_id, user_id, reason
    )
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_digest.py::TestRunDigestForHousehold -v`
Expected: 2 tests PASS.

- [ ] **Step 5: Run the full digest test suite**

Run: `pytest tests/test_digest.py -v`
Expected: All tests still PASS (1-person household behavior is unchanged).

- [ ] **Step 6: Commit**

```bash
git add main.py tests/test_digest.py
git commit -m "households: run_digest_for_household entry point + compat shim for run_digest_for_user"
```

---

## Task 2.4: Switch APScheduler to per-household jobs

**Files:**
- Modify: `scheduler.py`
- Modify: `web_server.py` (anywhere `update_user_schedule` is called)
- Test: `tests/test_households.py`

- [ ] **Step 1: Write a failing test for per-household job ID**

Append to `tests/test_households.py`:

```python
class TestSchedulerPerHousehold:
    def test_household_job_id_format(self):
        from scheduler import household_job_id
        assert household_job_id("abc123") == "digest_household_abc123"

    def test_update_household_schedule_uses_household_settings(self, temp_db, monkeypatch):
        uid = temp_db.create_user("a@b.com", "g-a", "A")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        # Change the household's preferred time
        with temp_db._connection() as conn:
            conn.execute(
                "UPDATE households SET digest_time = '08:30', timezone = 'America/Los_Angeles' WHERE id = ?",
                (hh_id,)
            )
            conn.commit()

        from scheduler import Scheduler
        sched = Scheduler(db=temp_db)
        scheduled = []
        monkeypatch.setattr(sched, "_apscheduler_add_job",
                            lambda job_id, hour, minute, tz, callable_: scheduled.append((job_id, hour, minute, tz)))
        sched.update_household_schedule(hh_id)

        assert scheduled
        job_id, hour, minute, tz = scheduled[0]
        assert job_id == f"digest_household_{hh_id}"
        assert hour == 8
        assert minute == 30
        assert tz == 'America/Los_Angeles'
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_households.py::TestSchedulerPerHousehold -v`
Expected: FAIL — `household_job_id`, `update_household_schedule` missing.

- [ ] **Step 3: Refactor `scheduler.py` to per-household jobs**

Open `scheduler.py`. Add a helper at module top:

```python
def household_job_id(household_id):
    return f"digest_household_{household_id}"
```

Add a method on the `Scheduler` class. Find the existing `update_user_schedule` (or equivalent) and add alongside it:

```python
def update_household_schedule(self, household_id):
    """Schedule (or reschedule) the digest job for one household.

    Reads digest_time + timezone from the households table. Removes any
    existing job with the same id first.
    """
    hh = self.db.fetch_household(household_id)
    if not hh or not hh.get('is_active'):
        # Inactive — make sure no job is scheduled
        self._remove_job(household_job_id(household_id))
        return

    digest_time = hh.get('digest_time') or '07:00'
    try:
        hour, minute = digest_time.split(':')
        hour, minute = int(hour), int(minute)
    except (ValueError, AttributeError):
        hour, minute = 7, 0
    tz = hh.get('timezone') or 'America/New_York'
    job_id = household_job_id(household_id)

    # Remove existing job (idempotent reschedule)
    self._remove_job(job_id)

    # Schedule the new job
    self._apscheduler_add_job(
        job_id=job_id,
        hour=hour,
        minute=minute,
        tz=tz,
        callable_=lambda: self._run_household_digest(household_id),
    )


def _run_household_digest(self, household_id):
    """Threaded wrapper around run_digest_for_household, matching the launch-night resilience pattern."""
    import threading
    def _do():
        from main import run_digest_for_household
        try:
            run_digest_for_household(household_id, db=self.db)
        except Exception as e:
            import logging
            logging.exception("household digest failed household=%s err=%s", household_id, e)
    threading.Thread(target=_do, daemon=True).start()


def _remove_job(self, job_id):
    """Remove an APScheduler job if it exists. No-op otherwise."""
    try:
        self._scheduler.remove_job(job_id)
    except Exception:
        pass  # job not present
```

Add `_load_household_jobs(self)` that mirrors the existing `_load_user_jobs`:

```python
def _load_household_jobs(self):
    """Load digest jobs for every active household at boot time."""
    with self.db._connection() as conn:
        rows = conn.execute(
            "SELECT id FROM households WHERE is_active = 1"
        ).fetchall()
    for row in rows:
        self.update_household_schedule(row['id'])


# Keep the old name as an alias so any external callers don't break
def _load_user_jobs(self):
    return self._load_household_jobs()
```

Also keep `update_user_schedule(user_id)` as a thin compat shim:

```python
def update_user_schedule(self, user_id):
    """Compat shim — resolves the user's household and reschedules it."""
    user = self.db.get_user(user_id)
    if user and user.get('household_id'):
        self.update_household_schedule(user['household_id'])
```

- [ ] **Step 4: In `web_server.py`, find and update the call site at `/billing/success`**

Search for `update_user_schedule(` and confirm the call site at the post-billing success route still works (the compat shim handles it). No edit needed unless tests fail.

- [ ] **Step 5: Add a one-time job-cleanup helper for the deploy**

In `scheduler.py`, add to the `Scheduler` boot sequence:

```python
def _cleanup_legacy_per_user_jobs(self):
    """One-time cleanup: remove any legacy job IDs that match the old per-user pattern.

    Old format: digest_<user_id>
    New format: digest_household_<household_id>

    Idempotent — safe to run on every boot. Runs once per process start; APScheduler
    won't re-add the old jobs because _load_household_jobs is the only place jobs come from.
    """
    try:
        for job in list(self._scheduler.get_jobs()):
            if job.id.startswith("digest_") and not job.id.startswith("digest_household_"):
                self._scheduler.remove_job(job.id)
    except Exception:
        pass
```

Call `self._cleanup_legacy_per_user_jobs()` once during scheduler startup BEFORE `_load_household_jobs()` runs.

- [ ] **Step 6: Run tests to verify they pass**

Run: `pytest tests/test_households.py::TestSchedulerPerHousehold -v`
Expected: PASS.

Run: `pytest tests/ -v`
Expected: All tests PASS.

- [ ] **Step 7: Commit**

```bash
git add scheduler.py tests/test_households.py
git commit -m "households: per-household APScheduler jobs + legacy job cleanup + compat shim"
```

---

## Phase 2 acceptance criteria

- [ ] `pytest tests/ -v` is green
- [ ] A 1-person household runs `run_digest_for_household` and produces identical state-table writes vs the legacy `run_digest_for_user`
- [ ] After boot, exactly one APScheduler job exists per active household — no legacy `digest_<user_id>` jobs remain
- [ ] Manual smoke: trigger `run_digest_for_user(<your_user_id>)` from a Python REPL on a copy of the dev db — output matches pre-refactor behavior

When green: **Phase 2 is deploy-safe.** Push to main, watch the next scheduled digests on prod fire successfully.

---

# Phase 3: Pairing flow backend

**Goal:** Add the routes and email plumbing so an authenticated primary user can invite a partner, the partner can OAuth, and a partner user is created inside the inviter's household. No dashboard UI in this phase — exercised via curl/Postman.

## Task 3.1: Add `send_household_invite` to `email_service.py`

**Files:**
- Modify: `email_service.py`
- Test: `tests/test_pairing_flow.py` (NEW)

- [ ] **Step 1: Write failing test**

Create `tests/test_pairing_flow.py`:

```python
"""Tests for the household pairing flow (invite + OAuth + partner creation)."""

import pytest


class TestSendHouseholdInvite:
    def test_send_household_invite_calls_resend_with_correct_payload(self, monkeypatch):
        import email_service
        captured = {}

        def fake_resend_send(to_email, subject, html, **kw):
            captured['to_email'] = to_email
            captured['subject'] = subject
            captured['html'] = html
            return {'id': 'test-resend-id'}

        monkeypatch.setattr(email_service, "sendgrid_send", fake_resend_send)

        result = email_service.send_household_invite(
            inviter_name="Alix",
            partner_first_name="Jeff",
            partner_email="jeff@example.com",
            token="abc123token",
            base_url="https://dailynest.io",
        )
        assert result['id'] == 'test-resend-id'
        assert captured['to_email'] == "jeff@example.com"
        assert "Alix" in captured['subject']
        assert "DailyNest" in captured['subject']
        # Body contains the pair link with the token
        assert "https://dailynest.io/pair/abc123token" in captured['html']
        # Body uses the v2 brand shell (blue brand bar, two-tone wordmark)
        assert 'class="brand-bar"' in captured['html'] or '#4A7AE5' in captured['html']
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_pairing_flow.py::TestSendHouseholdInvite -v`
Expected: FAIL.

- [ ] **Step 3: Implement `send_household_invite` in `email_service.py`**

Find where other branded v2 emails live (e.g., `_build_rescue_v2_html` or `_build_lup_announcement_v2_html`). Add a sibling builder + sender:

```python
def _build_household_invite_html(inviter_name, partner_first_name, pair_url):
    """Branded v2 HTML for the household-pairing invite email."""
    # Mirrors the v2 shell used by other transactional emails:
    # blue brand bar, two-tone wordmark, white card with coral top-rule.
    safe_partner = partner_first_name or "there"
    safe_inviter = inviter_name or "Your partner"
    return f"""
<!DOCTYPE html>
<html><head><meta charset="utf-8"></head>
<body style="margin:0;padding:0;background:#FDF8F3;font-family:Nunito,Arial,sans-serif;color:#1A1A1F;">
  <div class="brand-bar" style="background:#4A7AE5;height:6px;width:100%;"></div>
  <div style="max-width:560px;margin:0 auto;padding:24px;">
    <div style="text-align:center;padding:20px 0;">
      <span style="font-family:Nunito,Arial,sans-serif;font-weight:800;font-size:22px;letter-spacing:-0.5px;">
        <span style="color:#4A7AE5;">Daily</span><span style="color:#E8726A;">Nest</span>
      </span>
    </div>
    <div style="background:#FFFFFF;border:1px solid #E4DCD0;border-top:3px solid #E8726A;
                border-radius:14px;padding:28px;">
      <h2 style="font-family:Fraunces,Georgia,serif;font-weight:600;font-size:24px;
                 line-height:1.25;margin:0 0 16px;color:#1A1A1F;">
        {safe_inviter} added you to her DailyNest household.
      </h2>
      <p style="font-size:16px;line-height:1.55;margin:0 0 14px;color:#1A1A1F;">
        Hi {safe_partner},
      </p>
      <p style="font-size:16px;line-height:1.55;margin:0 0 14px;color:#1A1A1F;">
        {safe_inviter} uses DailyNest to keep on top of kid emails — school, activities,
        appointments. Pickup changes, picture days, permission slips, soccer schedules.
        She added you so DailyNest can include your inbox too. You'll both get one
        daily summary.
      </p>
      <p style="text-align:center;margin:28px 0 18px;">
        <a href="{pair_url}" style="display:inline-block;background:#4A7AE5;color:#FFFFFF;
                  text-decoration:none;font-family:Nunito,Arial,sans-serif;font-weight:700;
                  font-size:15px;padding:14px 28px;border-radius:999px;">
          Connect my Gmail
        </a>
      </p>
      <p style="font-size:13px;line-height:1.5;color:#6B6F76;margin:16px 0 0;text-align:center;">
        Read-only Gmail access. You can revoke anytime.
      </p>
    </div>
    <p style="font-size:12px;color:#6B6F76;text-align:center;margin:20px 0 0;">
      DailyNest · <a href="mailto:hi@dailynest.io" style="color:#6B6F76;">hi@dailynest.io</a>
    </p>
  </div>
</body></html>
"""


def send_household_invite(inviter_name, partner_first_name, partner_email, token, base_url):
    """Send the branded household-invite email via Resend."""
    pair_url = f"{base_url.rstrip('/')}/pair/{token}"
    subject = f"{inviter_name or 'Your partner'} added you to her DailyNest household."
    html = _build_household_invite_html(inviter_name, partner_first_name, pair_url)
    return sendgrid_send(to_email=partner_email, subject=subject, html=html)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_pairing_flow.py::TestSendHouseholdInvite -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add email_service.py tests/test_pairing_flow.py
git commit -m "households: send_household_invite branded v2 email"
```

---

## Task 3.2: Add `POST /household/invite` route

**Files:**
- Modify: `web_server.py`
- Test: `tests/test_pairing_flow.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_pairing_flow.py`:

```python
class TestInviteRoute:
    def _login(self, client, app, db, role='primary', household_member_count=1):
        """Create a primary user in a 1-person household and log them in."""
        from database import Database
        d = Database()
        uid = d.create_user("primary@example.com", "g-primary", "Primary")
        d.backfill_households()
        hh_id = d.get_user(uid)['household_id']
        if household_member_count == 2:
            uid2 = d.create_user("partner@example.com", "g-partner", "Partner")
            d.update_user(uid2, household_id=hh_id, role='partner')
        d.update_user(uid, role=role)
        with client.session_transaction() as sess:
            sess['user_id'] = uid
        return uid, hh_id

    def test_invite_creates_row_and_sends_email(self, client, app, monkeypatch):
        from database import Database
        d = Database()
        uid = d.create_user("primary@example.com", "g-p", "Primary")
        d.backfill_households()
        with client.session_transaction() as sess:
            sess['user_id'] = uid

        captured = {}
        import email_service
        monkeypatch.setattr(email_service, "send_household_invite",
                            lambda **kw: captured.update(kw) or {'id': 'r1'})

        resp = client.post('/household/invite', data={
            'partner_email': 'jeff@example.com',
            'partner_first_name': 'Jeff',
        })
        assert resp.status_code in (200, 302)
        # Verify the invite row exists
        hh_id = d.get_user(uid)['household_id']
        with d._connection() as conn:
            row = conn.execute(
                "SELECT * FROM household_invites WHERE household_id = ?", (hh_id,)
            ).fetchone()
        assert row is not None
        assert row['partner_email'] == 'jeff@example.com'
        # Verify the email was sent with the correct token
        assert captured['partner_email'] == 'jeff@example.com'
        assert captured['token'] == row['token']

    def test_invite_blocks_when_partner_email_already_a_customer(self, client, app):
        from database import Database
        d = Database()
        primary_uid = d.create_user("primary@example.com", "g-p", "Primary")
        d.create_user("jeff@example.com", "g-jeff", "Jeff")  # already a customer
        d.backfill_households()
        with client.session_transaction() as sess:
            sess['user_id'] = primary_uid

        resp = client.post('/household/invite', data={
            'partner_email': 'jeff@example.com',
            'partner_first_name': 'Jeff',
        })
        assert resp.status_code == 409  # Conflict
        body = resp.get_data(as_text=True)
        assert 'support@dailynest.io' in body or 'already' in body.lower()

    def test_invite_blocks_when_household_already_has_partner(self, client, app):
        from database import Database
        d = Database()
        uid = d.create_user("p@example.com", "g-p", "P")
        d.backfill_households()
        hh_id = d.get_user(uid)['household_id']
        # Add an existing partner
        partner_uid = d.create_user("existing@example.com", "g-e", "Existing")
        d.update_user(partner_uid, household_id=hh_id, role='partner')
        with client.session_transaction() as sess:
            sess['user_id'] = uid

        resp = client.post('/household/invite', data={
            'partner_email': 'jeff@example.com',
            'partner_first_name': 'Jeff',
        })
        assert resp.status_code == 409
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_pairing_flow.py::TestInviteRoute -v`
Expected: FAIL — `/household/invite` doesn't exist.

- [ ] **Step 3: Implement the route in `web_server.py`**

Find a sensible place (near other authenticated user routes). Add:

```python
@app.route('/household/invite', methods=['POST'])
def household_invite():
    """Send a partner-invite email. The current user must be primary of a 1-person household."""
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'error': 'auth_required'}), 401

    db = Database()
    user = db.get_user(user_id)
    if not user or user.get('role') != 'primary':
        return jsonify({'error': 'only_primary_can_invite'}), 403

    household_id = user.get('household_id')
    if not household_id:
        return jsonify({'error': 'no_household'}), 400

    # Block if household already has a partner
    members = db.fetch_active_users_for_household(household_id)
    if len(members) >= 2:
        return jsonify({
            'error': 'household_full',
            'message': "Your household already has a partner. To make changes, email support@dailynest.io."
        }), 409

    partner_email = (request.form.get('partner_email') or '').strip().lower()
    partner_first_name = (request.form.get('partner_first_name') or '').strip()
    if not partner_email or '@' not in partner_email:
        return jsonify({'error': 'invalid_email'}), 400

    # Block if partner email already has a DailyNest account
    if db.get_user_by_email(partner_email):
        return jsonify({
            'error': 'already_customer',
            'message': "This email already has a DailyNest account. To merge accounts, email support@dailynest.io."
        }), 409

    # Create invite + send email
    invite = db.create_household_invite(
        household_id=household_id,
        inviter_user_id=user_id,
        partner_email=partner_email,
        partner_first_name=partner_first_name,
    )

    from email_service import send_household_invite as _send_invite
    base_url = request.url_root.rstrip('/')
    try:
        _send_invite(
            inviter_name=user.get('display_name') or 'Your partner',
            partner_first_name=partner_first_name,
            partner_email=partner_email,
            token=invite['token'],
            base_url=base_url,
        )
    except Exception as e:
        import logging
        logging.exception("household_invite_email_failed: %s", e)
        # Don't fail the request — the user can retry; the invite row exists.

    return jsonify({'ok': True, 'invite_id': invite['id']}), 200
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_pairing_flow.py::TestInviteRoute -v`
Expected: All 3 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add web_server.py tests/test_pairing_flow.py
git commit -m "households: POST /household/invite route with already-customer + already-paired guards"
```

---

## Task 3.3: Add `GET /pair/<token>` trust page

**Files:**
- Modify: `web_server.py`
- Create: `templates/pair.html`
- Create: `templates/pair_invalid.html`
- Test: `tests/test_pairing_flow.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_pairing_flow.py`:

```python
class TestPairLandingPage:
    def test_valid_token_renders_trust_page(self, client, app):
        from database import Database
        d = Database()
        uid = d.create_user("a@b.com", "g-a", "A")
        d.backfill_households()
        hh_id = d.get_user(uid)['household_id']
        invite = d.create_household_invite(hh_id, uid, "p@example.com", "P")

        resp = client.get(f'/pair/{invite["token"]}')
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert 'Continue with Google' in body
        assert 'kid-related' in body or 'school, activities, appointments' in body

    def test_invalid_token_renders_invalid_page(self, client, app):
        resp = client.get('/pair/totally-not-a-real-token')
        assert resp.status_code == 200  # render the friendly page, not 404
        body = resp.get_data(as_text=True)
        assert 'no longer active' in body.lower()

    def test_expired_token_renders_expired_page(self, client, app):
        from database import Database
        from datetime import datetime, timedelta
        d = Database()
        uid = d.create_user("a@b.com", "g-a", "A")
        d.backfill_households()
        hh_id = d.get_user(uid)['household_id']
        invite = d.create_household_invite(hh_id, uid, "p@example.com", "P")
        # Force the expiry into the past
        with d._connection() as conn:
            past = (datetime.utcnow() - timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
            conn.execute("UPDATE household_invites SET expires_at = ? WHERE id = ?",
                         (past, invite['id']))
            conn.commit()

        resp = client.get(f'/pair/{invite["token"]}')
        body = resp.get_data(as_text=True)
        assert resp.status_code == 200
        assert 'expired' in body.lower()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_pairing_flow.py::TestPairLandingPage -v`
Expected: FAIL — route + templates don't exist.

- [ ] **Step 3: Create `templates/pair.html`**

```html
{% extends "base.html" %}
{% block content %}
<div class="container" style="max-width:560px;margin:48px auto;padding:24px;text-align:center;">
  <h1 style="font-family:Fraunces,Georgia,serif;font-weight:600;font-size:32px;line-height:1.2;color:var(--ink);margin:0 0 18px;">
    {{ inviter_name }} invited you to her <em style="font-style:italic;color:var(--blue);">DailyNest household.</em>
  </h1>
  <p style="font-size:17px;line-height:1.55;color:var(--text);margin:0 0 18px;">
    DailyNest will scan your inbox for kid-related email — school, activities, appointments,
    picture days, permission slips. It only reads, never sends. You can revoke access anytime.
  </p>
  <p style="font-size:17px;line-height:1.55;color:var(--text);margin:0 0 28px;">
    You'll see the same daily digest {{ inviter_name }} does.
  </p>
  <form action="{{ url_for('pair_accept', token=token) }}" method="post" style="margin:0;">
    <button type="submit" class="cta" style="background:var(--blue);color:#fff;border:none;
            font-family:Nunito,sans-serif;font-weight:700;font-size:15px;
            padding:14px 28px;border-radius:999px;cursor:pointer;">
      Continue with Google
    </button>
  </form>
  <p style="font-size:13px;color:var(--text-mute);margin:22px 0 0;">
    Read-only Gmail access. Cancel anytime from your DailyNest dashboard.
  </p>
</div>
{% endblock %}
```

- [ ] **Step 4: Create `templates/pair_invalid.html`**

```html
{% extends "base.html" %}
{% block content %}
<div class="container" style="max-width:520px;margin:64px auto;padding:24px;text-align:center;">
  <h1 style="font-family:Fraunces,Georgia,serif;font-weight:600;font-size:28px;line-height:1.25;color:var(--ink);margin:0 0 14px;">
    {% if reason == 'expired' %}
      This invite expired.
    {% else %}
      This invite is no longer active.
    {% endif %}
  </h1>
  <p style="font-size:16px;line-height:1.55;color:var(--text);margin:0;">
    {% if reason == 'expired' %}
      Ask {{ inviter_name or 'whoever invited you' }} to send you a new one.
    {% else %}
      The link may have been replaced by a newer invite or already used.
    {% endif %}
  </p>
</div>
{% endblock %}
```

- [ ] **Step 5: Add the route in `web_server.py`**

```python
@app.route('/pair/<token>', methods=['GET'])
def pair_landing(token):
    """Trust page partner sees after clicking the invite email link."""
    db = Database()
    invite = db.fetch_household_invite_by_token(token)
    if not invite:
        return render_template('pair_invalid.html', reason='invalid', inviter_name=None)

    if invite.get('cancelled_at') or invite.get('accepted_at'):
        return render_template('pair_invalid.html', reason='used',
                               inviter_name=_resolve_inviter_name(db, invite))

    from datetime import datetime
    try:
        expires_at = datetime.strptime(invite['expires_at'], '%Y-%m-%d %H:%M:%S')
    except (ValueError, TypeError):
        expires_at = None
    if expires_at and expires_at < datetime.utcnow():
        return render_template('pair_invalid.html', reason='expired',
                               inviter_name=_resolve_inviter_name(db, invite))

    return render_template('pair.html',
                           inviter_name=_resolve_inviter_name(db, invite),
                           token=token)


def _resolve_inviter_name(db, invite):
    inviter = db.get_user(invite['inviter_user_id'])
    return inviter.get('display_name') if inviter else 'Your partner'
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `pytest tests/test_pairing_flow.py::TestPairLandingPage -v`
Expected: 3 tests PASS.

- [ ] **Step 7: Commit**

```bash
git add web_server.py templates/pair.html templates/pair_invalid.html tests/test_pairing_flow.py
git commit -m "households: GET /pair/<token> trust page + expired/invalid friendly pages"
```

---

## Task 3.4: Add `POST /pair/<token>/accept` + OAuth-callback partner branch

**Files:**
- Modify: `web_server.py`
- Modify: `auth.py`
- Create: `templates/pair_youre_in.html`
- Test: `tests/test_pairing_flow.py`

- [ ] **Step 1: Write failing tests**

Append to `tests/test_pairing_flow.py`:

```python
class TestPairAcceptAndOAuthBranch:
    def test_post_accept_stores_token_in_session_and_redirects_to_oauth(self, client, app):
        from database import Database
        d = Database()
        uid = d.create_user("a@b.com", "g-a", "A")
        d.backfill_households()
        hh_id = d.get_user(uid)['household_id']
        invite = d.create_household_invite(hh_id, uid, "p@example.com", "P")

        resp = client.post(f'/pair/{invite["token"]}/accept', follow_redirects=False)
        # Should redirect into the Google OAuth flow
        assert resp.status_code == 302
        # Session now has the pair token
        with client.session_transaction() as sess:
            assert sess.get('pair_token') == invite['token']

    def test_oauth_callback_with_pair_token_creates_partner_user_in_household(self, app, monkeypatch):
        """When the OAuth callback fires AND session has a pair_token, we should
        create a partner row in the inviter's household, not a brand-new account."""
        from database import Database
        d = Database()
        primary_uid = d.create_user("primary@example.com", "g-p", "Primary")
        d.backfill_households()
        hh_id = d.get_user(primary_uid)['household_id']
        invite = d.create_household_invite(hh_id, primary_uid, "jeff@example.com", "Jeff")

        # Patch the OAuth helper so we don't actually call Google
        import auth
        monkeypatch.setattr(auth, "_fetch_google_userinfo",
                            lambda creds: {'email': 'jeff@example.com', 'sub': 'g-jeff', 'name': 'Jeff'})
        monkeypatch.setattr(auth, "_complete_oauth_exchange", lambda req: object())
        from token_manager import store_tokens
        monkeypatch.setattr("token_manager.store_tokens", lambda uid, creds: None)

        with app.test_client() as client:
            with client.session_transaction() as sess:
                sess['pair_token'] = invite['token']
            resp = client.get('/auth/callback?state=test&code=test', follow_redirects=False)
            # Should land on the "you're in" page
            assert resp.status_code == 302
            assert '/dashboard' in resp.headers.get('Location', '') or 'pair' in resp.headers.get('Location', '')

        # Verify partner user was created in the inviter's household
        partner = d.get_user_by_email('jeff@example.com')
        assert partner is not None
        assert partner['household_id'] == hh_id
        assert partner['role'] == 'partner'
        assert partner['invited_by_user_id'] == primary_uid

        # Verify invite was marked accepted
        invite_after = d.fetch_household_invite_by_token(invite['token'])
        assert invite_after['accepted_at'] is not None
        assert invite_after['accepted_user_id'] == partner['id']
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_pairing_flow.py::TestPairAcceptAndOAuthBranch -v`
Expected: FAIL.

- [ ] **Step 3: Add the `POST /pair/<token>/accept` route**

In `web_server.py`:

```python
@app.route('/pair/<token>/accept', methods=['POST'])
def pair_accept(token):
    """Store the pair token in session and kick off Google OAuth.

    The OAuth callback in auth.py reads session['pair_token'] and routes to the
    partner-creation branch if present.
    """
    db = Database()
    invite = db.fetch_household_invite_by_token(token)
    if not invite or invite.get('accepted_at') or invite.get('cancelled_at'):
        return redirect(url_for('pair_landing', token=token))

    from datetime import datetime
    try:
        expires_at = datetime.strptime(invite['expires_at'], '%Y-%m-%d %H:%M:%S')
        if expires_at < datetime.utcnow():
            return redirect(url_for('pair_landing', token=token))
    except (ValueError, TypeError):
        pass

    session['pair_token'] = token
    return redirect(url_for('auth_login'))
```

- [ ] **Step 4: Branch `auth.py:handle_oauth_callback` for pair-token flow**

Locate `handle_oauth_callback` in `auth.py` (around line 274 per the engineer agent's report). Add a check near the top, after credentials are exchanged and userinfo is fetched:

```python
def handle_oauth_callback(request):
    # ... existing credential exchange + userinfo fetch ...

    pair_token = session.pop('pair_token', None)
    if pair_token:
        return _handle_pair_callback(pair_token, userinfo, creds)

    # ... existing flow continues unchanged for normal sign-in ...
```

Add the helper to `auth.py`:

```python
def _handle_pair_callback(pair_token, userinfo, creds):
    """OAuth callback variant for the household-pairing flow.

    Validates the invite, creates a partner user in the inviter's household,
    stores their credentials, marks the invite accepted, and redirects to the
    'you're in' landing page.
    """
    from database import Database
    from token_manager import store_tokens
    from flask import session, redirect, url_for, render_template

    db = Database()
    invite = db.fetch_household_invite_by_token(pair_token)
    if not invite or invite.get('accepted_at') or invite.get('cancelled_at'):
        return redirect(url_for('pair_landing', token=pair_token))

    partner_email = (userinfo.get('email') or '').strip().lower()
    if not partner_email:
        return redirect(url_for('pair_landing', token=pair_token))

    # Race-condition guard: if the OAuthed email is already a DailyNest user,
    # don't silently merge. Bail out and let the user contact support.
    if db.get_user_by_email(partner_email):
        return render_template('pair_invalid.html', reason='already_customer', inviter_name=None)

    # Create the partner row inside the inviter's household
    partner_uid = db.create_user(
        email=partner_email,
        google_id=userinfo.get('sub'),
        display_name=userinfo.get('name') or invite.get('partner_first_name') or '',
    )
    db.update_user(
        partner_uid,
        household_id=invite['household_id'],
        role='partner',
        invited_by_user_id=invite['inviter_user_id'],
        invite_accepted_at=_now_iso(),
        is_active=1,
        onboarding_complete=1,  # partner inherits the inviter's onboarding state
    )

    # Store partner's Gmail credentials
    store_tokens(partner_uid, creds)

    # Mark the invite accepted
    db.mark_household_invite_accepted(invite['id'], partner_uid)

    # Trigger Stripe upgrade if non-grandfathered (Phase 4 wires this up)
    try:
        from billing import upgrade_to_household
        upgrade_to_household(invite['household_id'])
    except Exception as e:
        import logging
        logging.exception("billing.upgrade_to_household failed: %s", e)

    # Log the partner in
    session['user_id'] = partner_uid

    return redirect(url_for('pair_youre_in'))


def _now_iso():
    from datetime import datetime
    return datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
```

- [ ] **Step 5: Create `templates/pair_youre_in.html`**

```html
{% extends "base.html" %}
{% block content %}
<div class="container" style="max-width:520px;margin:64px auto;padding:24px;text-align:center;">
  <h1 style="font-family:Fraunces,Georgia,serif;font-weight:600;font-size:32px;line-height:1.2;color:var(--ink);margin:0 0 16px;">
    You're <em style="font-style:italic;color:var(--blue);">in.</em>
  </h1>
  <p style="font-size:17px;line-height:1.55;color:var(--text);margin:0 0 28px;">
    Your inbox is now connected. The next daily digest will include school emails
    from both of you.
  </p>
  <a href="{{ url_for('dashboard') }}" class="cta" style="display:inline-block;
            background:var(--blue);color:#fff;text-decoration:none;
            font-family:Nunito,sans-serif;font-weight:700;font-size:15px;
            padding:14px 28px;border-radius:999px;">
    Open my dashboard
  </a>
</div>
{% endblock %}
```

Add a tiny route in `web_server.py`:

```python
@app.route('/pair/youre-in')
def pair_youre_in():
    return render_template('pair_youre_in.html')
```

- [ ] **Step 6: Stub `upgrade_to_household` so the OAuth flow doesn't blow up before Phase 4**

In `billing.py`, add a no-op stub that Phase 4 will replace:

```python
def upgrade_to_household(household_id):
    """Phase 4 will wire this to Stripe. For now, it's a no-op so the pairing
    flow can complete during Phase 3 without breaking."""
    import logging
    logging.info("upgrade_to_household stub called household=%s — Stripe wiring lands in Phase 4", household_id)
```

- [ ] **Step 7: Run tests to verify they pass**

Run: `pytest tests/test_pairing_flow.py::TestPairAcceptAndOAuthBranch -v`
Expected: 2 tests PASS.

- [ ] **Step 8: Run the full pairing test suite**

Run: `pytest tests/test_pairing_flow.py -v`
Expected: All tests PASS.

- [ ] **Step 9: Commit**

```bash
git add web_server.py auth.py billing.py templates/pair_youre_in.html tests/test_pairing_flow.py
git commit -m "households: POST /pair/<token>/accept + OAuth-callback partner branch + you're-in landing"
```

---

## Phase 3 acceptance criteria

- [ ] `pytest tests/test_pairing_flow.py -v` is green
- [ ] `pytest tests/ -v` is green
- [ ] Manual curl test on dev box:
  - Log in as a test user, `curl -X POST -F 'partner_email=test+partner@example.com' -F 'partner_first_name=Test' http://localhost:5000/household/invite` → 200 + invite row appears in DB
  - GET `/pair/<token>` renders the trust page
  - POST `/pair/<token>/accept` (browser, since it kicks off OAuth) → completes the flow

When green: **Phase 3 is deploy-safe.** Push to main. Pairing flow exists backend-wise but is not surfaced in the dashboard yet.

---

# Phase 4: Billing wiring

**Goal:** When a partner accepts an invite, the inviter's Stripe subscription transitions from individual to household tier (unless they're grandfathered). Cancellation propagates to both household members.

## Task 4.1: Create the two new Stripe prices (manual + env vars)

This is a manual operation in the Stripe dashboard, not a code change. Document it as a checkbox task so it's not skipped.

- [ ] **Step 1: Create the household-annual price in Stripe**

In the Stripe dashboard:
1. Products → "DailyNest" (or whatever the main product is named)
2. Add price: $300.00 USD, recurring annually
3. Copy the price ID (`price_1...`). This is `STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID`.

- [ ] **Step 2: Create the household-monthly price in Stripe**

1. Same product, add another price: $28.00 USD, recurring monthly
2. Copy the price ID. This is `STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID`.

- [ ] **Step 3: Add both env vars to the Render web service**

In the Render dashboard → web service → Environment, add:
- `STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID` = (the annual price ID)
- `STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID` = (the monthly price ID)

Save. (Render restarts the service automatically.)

- [ ] **Step 4: Mirror locally for tests**

Add to your local `.env` (or `config.yaml` if that's the project convention — check `config.yaml.example`):
```
STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID=price_test_annual_household
STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID=price_test_monthly_household
```

No commit needed for this task (no code changes).

---

## Task 4.2: Implement `upgrade_to_household` with grandfathered short-circuit

**Files:**
- Modify: `billing.py`
- Test: `tests/test_household_billing.py` (NEW)

- [ ] **Step 1: Write failing tests**

Create `tests/test_household_billing.py`:

```python
"""Tests for the billing transition on household pair-accept."""

import pytest


class TestUpgradeToHousehold:
    def test_grandfathered_household_skips_stripe_call(self, temp_db, monkeypatch):
        uid = temp_db.create_user("g@example.com", "g-g", "G")
        temp_db.update_user(uid, grandfathered=1, stripe_subscription_id='sub_g')
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']

        called = []
        import billing
        monkeypatch.setattr(billing, "_stripe_subscription_modify",
                            lambda *a, **kw: called.append((a, kw)))
        monkeypatch.setattr(billing, "_resolve_household_price_id",
                            lambda hh: 'price_test_household_annual')

        billing.upgrade_to_household(hh_id, db=temp_db)
        assert called == []  # Stripe never touched
        # billing_tier unchanged for grandfathered
        hh = temp_db.fetch_household(hh_id)
        assert hh['billing_tier'] == 'grandfathered'

    def test_non_grandfathered_household_modifies_stripe_sub(self, temp_db, monkeypatch):
        uid = temp_db.create_user("paid@example.com", "g-p", "Paid")
        temp_db.update_user(uid, stripe_subscription_id='sub_paid')
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']

        called = []
        import billing
        monkeypatch.setattr(billing, "_stripe_subscription_modify",
                            lambda sub_id, items, proration_behavior=None: called.append((sub_id, items, proration_behavior)))
        monkeypatch.setattr(billing, "_resolve_household_price_id",
                            lambda hh: 'price_test_household_annual')

        billing.upgrade_to_household(hh_id, db=temp_db)
        assert len(called) == 1
        sub_id, items, proration = called[0]
        assert sub_id == 'sub_paid'
        assert items[0]['price'] == 'price_test_household_annual'
        # tier flipped to household
        hh = temp_db.fetch_household(hh_id)
        assert hh['billing_tier'] == 'household'

    def test_household_without_stripe_sub_does_not_crash(self, temp_db, monkeypatch):
        """A trial user (no Stripe sub yet) should not error — billing kicks in
        at trial-end when the normal sub-creation path runs."""
        uid = temp_db.create_user("trial@example.com", "g-t", "Trial")
        temp_db.backfill_households()
        hh_id = temp_db.get_user(uid)['household_id']
        # No stripe_subscription_id set

        called = []
        import billing
        monkeypatch.setattr(billing, "_stripe_subscription_modify",
                            lambda *a, **kw: called.append(a))

        billing.upgrade_to_household(hh_id, db=temp_db)
        assert called == []
        # Tier flipped but Stripe never touched
        hh = temp_db.fetch_household(hh_id)
        assert hh['billing_tier'] == 'household'
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_household_billing.py -v`
Expected: FAIL (function is a stub from Phase 3).

- [ ] **Step 3: Implement `upgrade_to_household`**

Replace the stub in `billing.py`:

```python
import os
from database import Database


def upgrade_to_household(household_id, db=None):
    """Transition a household to the household billing tier.

    - Grandfathered households: no Stripe change, tier stays 'grandfathered'.
    - Households without a Stripe sub (still in trial): tier flipped, Stripe untouched
      (the upgrade lands at trial-end when the normal sub-creation runs).
    - Otherwise: modify the existing Stripe subscription onto the household price,
      with proration for annual and no proration for monthly.
    """
    if db is None:
        db = Database()
    hh = db.fetch_household(household_id)
    if not hh:
        return

    if hh.get('billing_tier') == 'grandfathered':
        return  # grandfathered users never get a price change

    sub_id = hh.get('stripe_subscription_id')
    if not sub_id:
        # Trial user — flip the tier but don't touch Stripe yet
        _set_household_tier(db, household_id, 'household')
        return

    target_price_id = _resolve_household_price_id(hh)
    if not target_price_id:
        import logging
        logging.error("upgrade_to_household: no STRIPE_HOUSEHOLD_*_PRICE_ID configured")
        return

    # Determine current cadence to pick proration behavior.
    # Annual customers get prorated; monthly customers shift at next cycle.
    current_cadence = _resolve_current_cadence(sub_id)
    proration = 'create_prorations' if current_cadence == 'annual' else 'none'

    items = [{'price': target_price_id}]
    _stripe_subscription_modify(sub_id, items, proration_behavior=proration)
    _set_household_tier(db, household_id, 'household')


def _resolve_household_price_id(household):
    """Pick the right household price ID (annual vs monthly) based on the
    customer's current subscription cadence. Default to annual."""
    sub_id = household.get('stripe_subscription_id')
    cadence = _resolve_current_cadence(sub_id) if sub_id else 'annual'
    if cadence == 'monthly':
        return os.environ.get('STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID')
    return os.environ.get('STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID')


def _resolve_current_cadence(stripe_subscription_id):
    """Return 'annual' or 'monthly' for a Stripe subscription. Defaults to 'annual'
    if we can't determine it (safer choice — proration is the friendlier default)."""
    try:
        import stripe
        sub = stripe.Subscription.retrieve(stripe_subscription_id)
        interval = sub['items']['data'][0]['price']['recurring']['interval']
        return 'monthly' if interval == 'month' else 'annual'
    except Exception:
        return 'annual'


def _stripe_subscription_modify(stripe_subscription_id, items, proration_behavior='create_prorations'):
    """Thin wrapper around stripe.Subscription.modify so tests can patch it."""
    import stripe
    # Replace items rather than appending — we want exactly one price on the sub
    sub = stripe.Subscription.retrieve(stripe_subscription_id)
    existing_item_id = sub['items']['data'][0]['id']
    update_items = [{'id': existing_item_id, 'price': items[0]['price']}]
    stripe.Subscription.modify(
        stripe_subscription_id,
        items=update_items,
        proration_behavior=proration_behavior,
    )


def _set_household_tier(db, household_id, tier):
    with db._connection() as conn:
        conn.execute(
            "UPDATE households SET billing_tier = ? WHERE id = ?",
            (tier, household_id),
        )
        conn.commit()
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_household_billing.py -v`
Expected: 3 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add billing.py tests/test_household_billing.py
git commit -m "households: upgrade_to_household with grandfathered + trial + cadence handling"
```

---

## Task 4.3: Webhook — cancel propagates to both household members

**Files:**
- Modify: `billing.py` (extend the existing webhook handler)
- Test: `tests/test_household_billing.py`

- [ ] **Step 1: Write failing test**

Append to `tests/test_household_billing.py`:

```python
class TestSubscriptionCancellationWebhook:
    def test_primary_cancel_deactivates_both_household_members(self, temp_db, monkeypatch):
        primary_uid = temp_db.create_user("p@example.com", "g-p", "P")
        temp_db.update_user(primary_uid, stripe_subscription_id='sub_p', stripe_customer_id='cus_p')
        temp_db.backfill_households()
        hh_id = temp_db.get_user(primary_uid)['household_id']
        partner_uid = temp_db.create_user("partner@example.com", "g-partner", "Partner")
        temp_db.update_user(partner_uid, household_id=hh_id, role='partner', is_active=1)

        # Simulate the webhook event for sub cancellation
        import billing
        event = {
            'type': 'customer.subscription.deleted',
            'data': {'object': {'customer': 'cus_p', 'id': 'sub_p'}},
        }
        billing.handle_stripe_webhook_event(event, db=temp_db)

        primary_after = temp_db.get_user(primary_uid)
        partner_after = temp_db.get_user(partner_uid)
        assert primary_after['is_active'] == 0
        assert partner_after['is_active'] == 0
        hh_after = temp_db.fetch_household(hh_id)
        assert hh_after['is_active'] == 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_household_billing.py::TestSubscriptionCancellationWebhook -v`
Expected: FAIL — webhook handler doesn't propagate to household.

- [ ] **Step 3: Extend the webhook handler in `billing.py`**

Find the existing Stripe webhook handler (search for `customer.subscription.deleted` or similar). Add a household-aware path:

```python
def handle_stripe_webhook_event(event, db=None):
    """Dispatch a Stripe webhook to the right handler."""
    if db is None:
        db = Database()
    event_type = event.get('type', '')
    obj = event.get('data', {}).get('object', {})

    if event_type in ('customer.subscription.deleted', 'customer.subscription.paused'):
        _deactivate_household_for_customer(db, obj.get('customer'))
    # ... existing handlers continue ...


def _deactivate_household_for_customer(db, stripe_customer_id):
    """Mark the household and all its members inactive when the primary's sub ends."""
    if not stripe_customer_id:
        return
    with db._connection() as conn:
        # Find the primary user via stripe_customer_id
        row = conn.execute(
            "SELECT id, household_id FROM users WHERE stripe_customer_id = ?",
            (stripe_customer_id,)
        ).fetchone()
        if not row:
            return
        hh_id = row['household_id']
        if not hh_id:
            # Pre-migration user (shouldn't happen post-Phase 1, but be safe)
            conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (row['id'],))
            conn.commit()
            return
        conn.execute(
            "UPDATE users SET is_active = 0 WHERE household_id = ?",
            (hh_id,)
        )
        conn.execute(
            "UPDATE households SET is_active = 0 WHERE id = ?",
            (hh_id,)
        )
        conn.commit()
```

If the existing webhook handler is structured differently (e.g., dispatched in `web_server.py`), wire the new helper from there.

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_household_billing.py -v`
Expected: All tests PASS.

- [ ] **Step 5: Commit**

```bash
git add billing.py tests/test_household_billing.py
git commit -m "households: Stripe cancel webhook deactivates whole household, not just primary"
```

---

## Phase 4 acceptance criteria

- [ ] `pytest tests/test_household_billing.py -v` is green
- [ ] `pytest tests/ -v` is green
- [ ] Stripe test-mode end-to-end:
  - Create a test customer on the individual annual price
  - Trigger `upgrade_to_household` (via REPL or a temporary admin endpoint)
  - Verify in Stripe dashboard: subscription now on household annual price; one prorated invoice item created
  - Cancel the sub in the Stripe portal → webhook fires → both household members in DB are `is_active = 0`

When green: **Phase 4 is deploy-safe.** Push to main; pairing acceptance now correctly drives Stripe.

---

# Phase 5: Dashboard UX (pill, modal, tooltips, banner)

**Goal:** Surface the pairing feature to existing users via the dashboard. The previous phases are exercised here for real.

## Task 5.1: Add `member_count` to the dashboard context

**Files:**
- Modify: `web_server.py` (the `/dashboard` route)
- Modify: `database.py` (add `count_household_members` helper)
- Test: `tests/test_households.py`

- [ ] **Step 1: Write failing test for `count_household_members`**

Append to `tests/test_households.py`:

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_households.py::TestHouseholdMemberCount -v`
Expected: FAIL.

- [ ] **Step 3: Add the helper**

```python
def count_household_members(self, household_id):
    """Count active members of a household."""
    with self._connection() as conn:
        row = conn.execute("""
            SELECT COUNT(*) AS c FROM users
             WHERE household_id = ?
               AND (is_active IS NULL OR is_active = 1)
        """, (household_id,)).fetchone()
    return row['c']
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_households.py::TestHouseholdMemberCount -v`
Expected: PASS.

- [ ] **Step 5: Pass `household_member_count` into the dashboard template context**

In `web_server.py`, find the `dashboard()` route (the v3 path). Add to the render context:

```python
# Inside the dashboard route, after user is loaded:
household_member_count = (
    db.count_household_members(user['household_id'])
    if user.get('household_id') else 1
)
household = db.fetch_household(user['household_id']) if user.get('household_id') else None

# ... add to render_template kwargs:
return render_template('dashboard_v3.html',
    # ... existing kwargs ...
    household_member_count=household_member_count,
    household=household,
    user_role=user.get('role') or 'primary',
)
```

- [ ] **Step 6: Commit**

```bash
git add database.py web_server.py tests/test_households.py
git commit -m "households: count_household_members helper + dashboard context"
```

---

## Task 5.2: Add "Add another inbox" pill + tooltips to `dashboard_v3.html`

**Files:**
- Modify: `templates/dashboard_v3.html`

This task has no automated test — it's pure markup. Manual smoke test below.

- [ ] **Step 1: Locate the action pills row**

In `templates/dashboard_v3.html`, find the section that renders pills like "Upload schedule PDF", "Add a recipient", "Send a test digest", "Settings". The pills are typically a `<div class="action-pills">` or similar.

- [ ] **Step 2: Add the new "Add another inbox" pill conditional on member_count == 1**

After the "Send a test digest" pill, add:

```html
{% if household_member_count == 1 and user_role == 'primary' %}
<button type="button" class="action-pill" id="add-partner-pill"
        onclick="document.getElementById('add-partner-modal').showModal()">
  <span class="pill-icon">
    <!-- Reuse the existing pill-icon style -->
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none">
      <circle cx="8" cy="6" r="2.5" stroke="currentColor" stroke-width="1.5"/>
      <path d="M3.5 13c0-2.49 2.015-4.5 4.5-4.5s4.5 2.01 4.5 4.5"
            stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/>
    </svg>
  </span>
  Add another inbox
  <span class="pill-help" tabindex="0" aria-label="Help"
        title="Just want someone to receive your daily digest by email? Use Add a recipient instead — works for a partner, caretaker, or grandparent.">?</span>
</button>
{% endif %}
```

- [ ] **Step 3: Add a tooltip to the existing "Add a recipient" pill**

Find the "Add a recipient" pill in the template. Add a `?` help span next to it:

```html
<!-- Inside the existing Add a recipient pill -->
<span class="pill-help" tabindex="0" aria-label="Help"
      title="Want your partner's inbox to feed the digest too, and share an account? Use Add another inbox instead.">?</span>
```

- [ ] **Step 4: Add CSS for `.pill-help` if not already styled**

In the same template or in the relevant CSS block, add:

```css
.pill-help {
  display: inline-block;
  width: 16px;
  height: 16px;
  margin-left: 6px;
  border-radius: 50%;
  background: var(--cream-deep);
  color: var(--text-mute);
  font-size: 11px;
  font-weight: 700;
  line-height: 16px;
  text-align: center;
  cursor: help;
}
.pill-help:hover { background: var(--blue); color: #fff; }
```

- [ ] **Step 5: Manual smoke test**

Run the dev server, log in as a test user (1-person household). Confirm:
- "Add another inbox" pill appears in the action row
- "?" tooltip on "Add a recipient" shows the right message on hover
- "?" tooltip on "Add another inbox" shows the right message on hover

- [ ] **Step 6: Commit**

```bash
git add templates/dashboard_v3.html
git commit -m "households: 'Add another inbox' pill + disambiguation tooltips on both pills"
```

---

## Task 5.3: Add the "Add another inbox" modal

**Files:**
- Modify: `templates/dashboard_v3.html`

- [ ] **Step 1: Add modal markup at the bottom of the dashboard template**

Right before `{% endblock %}`, add:

```html
{% if household_member_count == 1 and user_role == 'primary' %}
<dialog id="add-partner-modal" class="dn-modal">
  <form method="post" action="{{ url_for('household_invite') }}" id="add-partner-form">
    <button type="button" class="dn-modal-close" onclick="document.getElementById('add-partner-modal').close()" aria-label="Close">&times;</button>
    <h2 class="dn-modal-h2">Add another inbox.</h2>
    <p class="dn-modal-body">They'll connect their Gmail so DailyNest sees both inboxes. You'll share one daily digest with everything from both.</p>
    <p class="dn-modal-body-small">This is different from adding a recipient. Partners share their inbox AND get their own DailyNest account. Recipients just receive your daily digest by email.</p>

    <label class="dn-modal-label">Partner first name
      <input type="text" name="partner_first_name" required maxlength="64">
    </label>
    <label class="dn-modal-label">Partner email
      <input type="email" name="partner_email" required>
    </label>

    <p class="dn-modal-pricing">
      {% if household and household.billing_tier == 'grandfathered' %}
        Included at no extra cost as a founding member.
      {% elif user.trial_ends_at and user.trial_ends_at > now_iso %}
        No charge during your trial. After your trial ends, your plan will be $25/month (billed annually) instead of $20/month (billed annually).
      {% elif household_cadence == 'monthly' %}
        Your plan will move from $24/month to $28/month starting your next billing cycle.
      {% else %}
        Your plan will move from $20/month (billed annually) to $25/month (billed annually). We'll charge the prorated difference (about ${{ prorated_upgrade_amount }}) when your partner accepts the invite.
      {% endif %}
    </p>

    <button type="submit" class="dn-modal-cta">Send invitation</button>
  </form>
</dialog>

<style>
.dn-modal {
  border: none; border-radius: 16px; padding: 32px;
  background: var(--paper); max-width: 480px; width: 90%;
  font-family: Nunito, sans-serif; color: var(--text);
}
.dn-modal::backdrop { background: rgba(26,26,31,0.4); }
.dn-modal-close { position: absolute; top: 12px; right: 16px; background: none;
  border: none; font-size: 24px; cursor: pointer; color: var(--text-mute); }
.dn-modal-h2 { font-family: Fraunces, serif; font-weight: 600; font-size: 24px;
  margin: 0 0 14px; color: var(--ink); }
.dn-modal-body { font-size: 15px; line-height: 1.5; margin: 0 0 10px; }
.dn-modal-body-small { font-size: 13px; line-height: 1.5; color: var(--text-mute); margin: 0 0 22px; }
.dn-modal-label { display: block; font-weight: 700; font-size: 13px; margin-bottom: 14px; }
.dn-modal-label input { display: block; width: 100%; padding: 10px 12px; margin-top: 4px;
  border: 1px solid var(--line); border-radius: 8px; font: inherit; box-sizing: border-box; }
.dn-modal-pricing { font-size: 13px; line-height: 1.5; color: var(--text);
  background: var(--cream-deep); padding: 12px 14px; border-radius: 8px; margin: 16px 0 22px; }
.dn-modal-cta { background: var(--blue); color: #fff; border: none;
  font-family: Nunito, sans-serif; font-weight: 700; font-size: 15px;
  padding: 12px 22px; border-radius: 999px; cursor: pointer; width: 100%; }
</style>
{% endif %}
```

- [ ] **Step 2: Pass the extra context vars in `web_server.py` dashboard route**

```python
from datetime import datetime
now_iso = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')

# Compute prorated upgrade for annual customers
prorated_upgrade_amount = 0
household_cadence = 'annual'
if household and household.get('stripe_subscription_id'):
    try:
        from billing import _resolve_current_cadence
        household_cadence = _resolve_current_cadence(household['stripe_subscription_id'])
    except Exception:
        pass
if household_cadence == 'annual' and household and not household.get('billing_tier') == 'grandfathered':
    # Rough estimate; real proration math comes from Stripe at modify-time
    # $60/yr delta × months_remaining / 12; default 6 months remaining if we can't tell
    prorated_upgrade_amount = 30  # safe midpoint placeholder for the modal display

return render_template('dashboard_v3.html',
    # ... existing kwargs ...
    household_member_count=household_member_count,
    household=household,
    user_role=user.get('role') or 'primary',
    now_iso=now_iso,
    household_cadence=household_cadence,
    prorated_upgrade_amount=prorated_upgrade_amount,
)
```

- [ ] **Step 3: Manual smoke test**

Open `/dashboard` as a test user. Click "Add another inbox" pill. Modal opens. Pricing line matches user state (grandfathered vs trial vs active annual). Submit with a test partner email → invite email is sent → invite row created in DB.

- [ ] **Step 4: Commit**

```bash
git add templates/dashboard_v3.html web_server.py
git commit -m "households: 'Add another inbox' modal with tier-aware pricing line"
```

---

## Task 5.4: Add the one-time post-deploy banner

**Files:**
- Modify: `database.py` (add `partner_announcement_dismissed_at` column)
- Modify: `web_server.py` (dashboard route + dismiss endpoint)
- Modify: `templates/dashboard_v3.html`

- [ ] **Step 1: Add the column**

In `_init_db()`, add to the user-column migrations:

```python
try:
    cursor.execute("SELECT partner_announcement_dismissed_at FROM users LIMIT 1")
except sqlite3.OperationalError:
    cursor.execute("ALTER TABLE users ADD COLUMN partner_announcement_dismissed_at TIMESTAMP")
```

Also add `partner_announcement_dismissed_at` to the `update_user` `allowed_fields` list.

- [ ] **Step 2: Add a dismiss endpoint**

In `web_server.py`:

```python
@app.route('/household/banner/dismiss', methods=['POST'])
def dismiss_partner_banner():
    user_id = session.get('user_id')
    if not user_id:
        return jsonify({'error': 'auth_required'}), 401
    db = Database()
    from datetime import datetime
    db.update_user(user_id, partner_announcement_dismissed_at=datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S'))
    return jsonify({'ok': True})
```

- [ ] **Step 3: Render the banner conditionally in `dashboard_v3.html`**

Near the top of the dashboard content block, add:

```html
{% if household_member_count == 1 and user_role == 'primary' and not user.partner_announcement_dismissed_at %}
<div class="dn-banner" id="partner-banner">
  <div class="dn-banner-body">
    <strong>Add another inbox.</strong>
    DailyNest can now see both parents' inboxes and roll everything into one digest.
    Different from adding a recipient — partners share their inbox and get their own account.
  </div>
  <div class="dn-banner-actions">
    <button type="button" onclick="document.getElementById('add-partner-modal').showModal()" class="dn-banner-cta">Add another inbox</button>
    <button type="button" id="partner-banner-dismiss" class="dn-banner-dismiss">Dismiss</button>
  </div>
</div>
<script>
document.getElementById('partner-banner-dismiss').addEventListener('click', function() {
  fetch('/household/banner/dismiss', {method: 'POST'})
    .then(function() { document.getElementById('partner-banner').style.display = 'none'; });
});
</script>
<style>
.dn-banner { background: var(--cream-deep); border: 1px solid var(--line);
  border-radius: 12px; padding: 16px 20px; margin: 0 0 20px;
  display: flex; align-items: center; gap: 16px; }
.dn-banner-body { flex: 1; font-size: 14px; line-height: 1.5; color: var(--text); }
.dn-banner-actions { display: flex; gap: 8px; flex-shrink: 0; }
.dn-banner-cta { background: var(--blue); color: #fff; border: none;
  font-family: Nunito, sans-serif; font-weight: 700; font-size: 13px;
  padding: 8px 16px; border-radius: 999px; cursor: pointer; }
.dn-banner-dismiss { background: transparent; color: var(--text-mute); border: none;
  font-size: 13px; cursor: pointer; padding: 8px 12px; }
</style>
{% endif %}
```

- [ ] **Step 4: Hide "Manage billing" link for partners**

Find the Settings / billing link in `dashboard_v3.html`. Wrap with:

```html
{% if user_role == 'primary' %}
  <a href="{{ url_for('billing_portal') }}">Manage billing</a>
{% endif %}
```

- [ ] **Step 5: Manual smoke test**

Load `/dashboard` as a 1-person primary user → banner appears. Click "Dismiss" → banner disappears + DB column is set. Reload → banner stays hidden.

- [ ] **Step 6: Commit**

```bash
git add database.py web_server.py templates/dashboard_v3.html
git commit -m "households: dismissable post-deploy banner + hide Manage billing for partner role"
```

---

## Phase 5 acceptance criteria

- [ ] All test files pass: `pytest tests/ -v`
- [ ] Manual smoke on dev:
  - 1-person primary user sees pill, banner, and modal works
  - 2-person household: pill, banner, and modal are absent
  - Partner role: cannot see "Manage billing"
- [ ] Tooltips render on hover/focus

When green: **Phase 5 is the user-visible launch.** Push to main; existing customers now see the new feature. Send the announcement email (Task 8.x).

---

# Phase 6: Homepage pricing card tier toggle

**Goal:** Add the "Scan one inbox" / "Scan both parents' inboxes" toggle to `templates/landing.html` so new customers can sign up directly for the household tier.

## Task 6.1: Add the tier toggle markup

**Files:**
- Modify: `templates/landing.html`

This is a markup + JS change. No backend test.

- [ ] **Step 1: Insert the tier toggle above the existing cadence toggle**

Find `landing.html:706-709` (the existing Annual/Monthly toggle). Right above it, add a new tier toggle:

```html
<div class="lp-toggle lp-tier-toggle" role="tablist" aria-label="Inbox tier" style="margin-bottom: 8px;">
  <button type="button" id="lp-tier-individual" class="active" role="tab" aria-selected="true">Scan one inbox</button>
  <button type="button" id="lp-tier-household" role="tab" aria-selected="false">Scan both parents' inboxes</button>
</div>
```

The existing `.lp-toggle` CSS should mostly work. If the labels wrap, widen the toggle container — add a `style="width: 100%; max-width: 480px;"` if needed.

- [ ] **Step 2: Add 3 conditional household feature lines**

Find the `<ul>` of features at `landing.html:716-724`. Add three hidden `<li>` elements that the JS reveals when household is selected:

```html
<li class="lp-feature-household" style="display:none;">Both parents get their own DailyNest account</li>
<li class="lp-feature-household" style="display:none;">Shared events, action items, and calendar adds</li>
<li class="lp-feature-household" style="display:none;">One household digest, no extra cost when your partner joins later</li>
```

- [ ] **Step 3: Refactor the JS at `landing.html:763-810`**

Replace the existing IIFE with a tier-aware version:

```html
<script>
(function() {
    var hamburger = document.getElementById('lp-hamburger');
    var menu = document.getElementById('lp-nav-menu');
    if (hamburger && menu) {
        hamburger.addEventListener('click', function() {
            hamburger.classList.toggle('open');
            menu.classList.toggle('open');
        });
    }

    var btnA = document.getElementById('lp-toggle-annual');
    var btnM = document.getElementById('lp-toggle-monthly');
    var btnI = document.getElementById('lp-tier-individual');
    var btnH = document.getElementById('lp-tier-household');
    var amt = document.getElementById('lp-price-amount');
    var per = document.getElementById('lp-price-per');
    var cad = document.getElementById('lp-price-cadence');
    var cardCta = document.getElementById('lp-card-cta');
    var cardCtaBase = cardCta ? cardCta.getAttribute('href').split('?')[0] : '';

    var state = {tier: 'individual', cadence: 'annual'};

    function priceFor(tier, cadence) {
        if (tier === 'household' && cadence === 'annual')  return {amt: '$25', cad: '$300/year, billed annually. Save 11% vs. monthly.'};
        if (tier === 'household' && cadence === 'monthly') return {amt: '$28', cad: 'Billed monthly. Cancel anytime.'};
        if (tier === 'individual' && cadence === 'monthly') return {amt: '$24', cad: 'Billed monthly. Cancel anytime.'};
        // default: individual annual
        return {amt: '$20', cad: '$240/year, billed annually. Save 17% vs. monthly.'};
    }

    function renderPrice() {
        var p = priceFor(state.tier, state.cadence);
        amt.textContent = p.amt;
        per.textContent = '/month';
        cad.textContent = p.cad;

        // Show household-only features when household tier is selected
        var hhFeatures = document.querySelectorAll('.lp-feature-household');
        hhFeatures.forEach(function(el) {
            el.style.display = (state.tier === 'household') ? '' : 'none';
        });

        // CTA href
        if (cardCta) {
            var params = [];
            if (state.tier === 'household') params.push('plan=household');
            if (state.cadence === 'monthly' && state.tier === 'household') params.push('cadence=monthly');
            if (state.cadence === 'monthly' && state.tier === 'individual') params.push('plan=monthly');
            // Preserve existing cohort param if present
            var sep = cardCtaBase.indexOf('?') === -1 ? '?' : '&';
            var href = cardCtaBase + (params.length ? (sep + params.join('&')) : '');
            cardCta.setAttribute('href', href);
        }
    }

    function setTier(tier) {
        state.tier = tier;
        btnI.classList.toggle('active', tier === 'individual');
        btnH.classList.toggle('active', tier === 'household');
        btnI.setAttribute('aria-selected', tier === 'individual');
        btnH.setAttribute('aria-selected', tier === 'household');
        renderPrice();
    }
    function setCadence(cadence) {
        state.cadence = cadence;
        btnA.classList.toggle('active', cadence === 'annual');
        btnM.classList.toggle('active', cadence === 'monthly');
        btnA.setAttribute('aria-selected', cadence === 'annual');
        btnM.setAttribute('aria-selected', cadence === 'monthly');
        renderPrice();
    }

    if (btnI && btnH) {
        btnI.addEventListener('click', function() { setTier('individual'); });
        btnH.addEventListener('click', function() { setTier('household'); });
    }
    if (btnA && btnM) {
        btnA.addEventListener('click', function() { setCadence('annual'); });
        btnM.addEventListener('click', function() { setCadence('monthly'); });
    }
    renderPrice();  // initialize
})();
</script>
```

- [ ] **Step 4: Handle the Mother's Day variant**

Wrap the tier toggle markup in a `{% if hero_variant != 'mothers-day' %}` block so the seasonal variant stays single-tier:

```html
{% if hero_variant != 'mothers-day' %}
<div class="lp-toggle lp-tier-toggle" role="tablist" ...>
  ...
</div>
{% endif %}
```

Also wrap the 3 household feature `<li>`s in the same conditional.

- [ ] **Step 5: Manual smoke test**

Run the dev server. Open `/` (landing). Confirm:
- The tier toggle is visible above Annual/Monthly
- Default state: "Scan one inbox" + "Annual", price reads $20
- Click "Scan both parents' inboxes" → price flips to $25/month annual + 3 extra features appear
- Click "Monthly" → price reads $28
- Click "Scan one inbox" + "Monthly" → price reads $24
- CTA href updates accordingly (open dev tools, inspect `<a id="lp-card-cta">`)

Also test the Mother's Day variant: `/` with that variant active → only the Annual/Monthly toggle is shown, no tier toggle.

- [ ] **Step 6: Commit**

```bash
git add templates/landing.html
git commit -m "households: 'Scan one inbox / Scan both parents inboxes' tier toggle on landing.html"
```

---

## Task 6.2: Wire the `?plan=household` query param into checkout

**Files:**
- Modify: `web_server.py` and/or `billing.py` (find where `?plan=monthly` is currently read for the existing flow)

- [ ] **Step 1: Find where `?plan=monthly` is read**

Search the codebase:

```bash
grep -rn 'plan=monthly\|plan.*monthly\|request.args.get..plan' .
```

This usually lives in the signup/onboarding/billing routes. Find the function that resolves the Stripe price ID.

- [ ] **Step 2: Extend the resolver to handle `plan=household`**

Wherever the existing logic resolves `plan` param, add the household branch:

```python
plan = request.args.get('plan') or session.get('signup_plan') or 'individual'
cadence = request.args.get('cadence') or session.get('signup_cadence') or 'annual'

if plan == 'household':
    if cadence == 'monthly':
        price_id = os.environ.get('STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID')
    else:
        price_id = os.environ.get('STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID')
elif plan == 'monthly':
    price_id = os.environ.get('STRIPE_INDIVIDUAL_MONTHLY_PRICE_ID')  # or whatever the current var is
else:
    price_id = os.environ.get('STRIPE_PRICE_ID')  # default individual annual
```

Also: persist `plan` and `cadence` into the session at the entry point, so they survive the redirect to Google OAuth and back.

For new household-tier signups, after the Stripe sub is created, immediately set `households.billing_tier = 'household'` on their auto-created household.

- [ ] **Step 3: Manual smoke**

Visit `/?plan=household` → step through signup → confirm Stripe is set up on the household price.

- [ ] **Step 4: Commit**

```bash
git add web_server.py billing.py
git commit -m "households: checkout flow honors ?plan=household&cadence= params"
```

---

## Phase 6 acceptance criteria

- [ ] Landing page tier toggle behaves correctly across all 4 tier×cadence combinations
- [ ] `?plan=household` flow signs the user up on the household Stripe price
- [ ] Mother's Day variant unaffected

When green: **Phase 6 is deploy-safe.** Push to main; new visitors can buy the household tier directly.

---

# Phase 7: Admin endpoints

## Task 7.1: `POST /admin/household/unpair`

**Files:**
- Modify: `web_server.py`
- Modify: `billing.py` (add `revert_to_individual` helper)
- Test: `tests/test_household_billing.py`

- [ ] **Step 1: Write failing test**

Append to `tests/test_household_billing.py`:

```python
class TestAdminUnpair:
    def test_unpair_removes_partner_and_reverts_billing(self, client, app, monkeypatch):
        import os
        os.environ['ADMIN_KEY'] = 'test-admin-key'

        from database import Database
        d = Database()
        primary = d.create_user("p@example.com", "g-p", "P")
        d.update_user(primary, stripe_subscription_id='sub_p')
        d.backfill_households()
        hh_id = d.get_user(primary)['household_id']
        with d._connection() as conn:
            conn.execute("UPDATE households SET billing_tier = 'household' WHERE id = ?", (hh_id,))
            conn.commit()
        partner = d.create_user("partner@example.com", "g-partner", "Partner")
        d.update_user(partner, household_id=hh_id, role='partner')

        import billing
        called = []
        monkeypatch.setattr(billing, "_stripe_subscription_modify",
                            lambda sub_id, items, proration_behavior=None: called.append(sub_id))

        resp = client.post(f'/admin/household/unpair?key=test-admin-key&household_id={hh_id}')
        assert resp.status_code == 200

        # Partner is deactivated
        partner_after = d.get_user(partner)
        assert partner_after['is_active'] == 0 or partner_after.get('household_id') != hh_id
        # Primary still exists, household tier reverted
        hh_after = d.fetch_household(hh_id)
        assert hh_after['billing_tier'] == 'individual'

    def test_unpair_requires_admin_key(self, client, app):
        import os
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        resp = client.post('/admin/household/unpair?key=wrong&household_id=abc')
        assert resp.status_code == 404
```

- [ ] **Step 2: Implement the endpoint**

```python
@app.route('/admin/household/unpair', methods=['POST'])
def admin_household_unpair():
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    household_id = request.args.get('household_id', '')
    if not household_id:
        return {'error': 'household_id required'}, 400

    db = Database()
    hh = db.fetch_household(household_id)
    if not hh:
        return {'error': 'household not found'}, 404

    # Remove the partner (the non-primary member)
    members = db.fetch_active_users_for_household(household_id)
    for m in members:
        if m['id'] != hh['primary_user_id']:
            db.update_user(m['id'], is_active=0)

    # Revert billing tier to individual
    from billing import revert_to_individual
    try:
        revert_to_individual(household_id, db=db)
    except Exception as e:
        import logging
        logging.exception("revert_to_individual failed: %s", e)

    # Reschedule the digest job (now a 1-person household again)
    try:
        app._scheduler.update_household_schedule(household_id)
    except Exception:
        pass

    return {'ok': True, 'household_id': household_id}, 200
```

- [ ] **Step 3: Implement `revert_to_individual` in `billing.py`**

```python
def revert_to_individual(household_id, db=None):
    """Move a household subscription from household tier back to individual.

    Used by the admin unpair endpoint. Grandfathered tier stays grandfathered.
    """
    if db is None:
        db = Database()
    hh = db.fetch_household(household_id)
    if not hh or hh.get('billing_tier') == 'grandfathered':
        return

    sub_id = hh.get('stripe_subscription_id')
    target_price_id = os.environ.get('STRIPE_PRICE_ID')  # individual annual default
    if sub_id and target_price_id:
        _stripe_subscription_modify(sub_id, [{'price': target_price_id}], proration_behavior='create_prorations')

    _set_household_tier(db, household_id, 'individual')
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_household_billing.py::TestAdminUnpair -v`
Expected: 2 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add web_server.py billing.py tests/test_household_billing.py
git commit -m "households: POST /admin/household/unpair + revert_to_individual"
```

---

## Task 7.2: `POST /admin/household/merge` (v1 admin tool)

For v1, this is intentionally minimal — the admin runs it carefully with the two user IDs already identified. Self-serve merge is Phase 2.

**Files:**
- Modify: `web_server.py`
- Test: `tests/test_pairing_flow.py`

- [ ] **Step 1: Write failing test**

Append to `tests/test_pairing_flow.py`:

```python
class TestAdminMerge:
    def test_merge_collapses_two_individual_households(self, client, app):
        import os
        os.environ['ADMIN_KEY'] = 'test-admin-key'
        from database import Database
        d = Database()
        winner = d.create_user("w@example.com", "g-w", "Winner")
        loser = d.create_user("l@example.com", "g-l", "Loser")
        d.update_user(winner, stripe_subscription_id='sub_winner')
        d.update_user(loser, stripe_subscription_id='sub_loser')
        d.backfill_households()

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
        # Loser's stripe sub was nulled out (admin cancels it manually in Stripe)
        assert loser_after['stripe_subscription_id'] is None
        # Winner's household tier flipped to household
        hh = d.fetch_household(winner_hh_id)
        assert hh['billing_tier'] in ('household', 'grandfathered')
```

- [ ] **Step 2: Implement the endpoint**

```python
@app.route('/admin/household/merge', methods=['POST'])
def admin_household_merge():
    admin_key = request.args.get('key', '')
    expected_key = os.environ.get('ADMIN_KEY', '')
    if not expected_key or admin_key != expected_key:
        return {'error': 'not found'}, 404

    winner_uid = request.args.get('winner_user_id', '')
    loser_uid = request.args.get('loser_user_id', '')
    if not winner_uid or not loser_uid or winner_uid == loser_uid:
        return {'error': 'winner_user_id and loser_user_id required and must differ'}, 400

    db = Database()
    winner = db.get_user(winner_uid)
    loser = db.get_user(loser_uid)
    if not winner or not loser:
        return {'error': 'user not found'}, 404

    winner_hh_id = winner.get('household_id')
    loser_hh_id = loser.get('household_id')
    if not winner_hh_id or not loser_hh_id:
        return {'error': 'one or both users have no household — re-run backfill first'}, 500

    if winner_hh_id == loser_hh_id:
        return {'error': 'users already share a household'}, 400

    # Move loser into winner's household
    db.update_user(loser_uid,
                   household_id=winner_hh_id,
                   role='partner',
                   stripe_subscription_id=None,  # admin must cancel the loser's sub manually in Stripe
                   stripe_customer_id=None)

    # Repoint loser's state-table rows to winner's household
    state_tables = [
        'children', 'pending_events', 'action_items', 'digest_history',
        'digest_jobs', 'content_categories', 'watched_senders', 'child_history',
        'digest_recipients', 'digest_parents', 'item_assignments',
        'kid_profiles', 'extracted_entities', 'learned_senders',
    ]
    with db._connection() as conn:
        for table in state_tables:
            conn.execute(
                f"UPDATE {table} SET household_id = ? WHERE household_id = ?",
                (winner_hh_id, loser_hh_id)
            )
        # Mark the loser's household inactive (don't delete — leaves an audit trail)
        conn.execute("UPDATE households SET is_active = 0 WHERE id = ?", (loser_hh_id,))
        conn.commit()

    # Flip winner's tier to household (unless grandfathered)
    from billing import upgrade_to_household
    upgrade_to_household(winner_hh_id, db=db)

    # Reschedule the winner's household job
    try:
        app._scheduler.update_household_schedule(winner_hh_id)
    except Exception:
        pass
    # Remove the loser's old job
    try:
        from scheduler import household_job_id
        app._scheduler._remove_job(household_job_id(loser_hh_id))
    except Exception:
        pass

    return {
        'ok': True,
        'winner_household_id': winner_hh_id,
        'partner_user_id': loser_uid,
        'reminder': 'Manually cancel the loser Stripe subscription in the Stripe dashboard if any',
    }, 200
```

- [ ] **Step 3: Run tests to verify they pass**

Run: `pytest tests/test_pairing_flow.py::TestAdminMerge -v`
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add web_server.py tests/test_pairing_flow.py
git commit -m "households: POST /admin/household/merge for collapsing two single accounts into one household"
```

---

## Phase 7 acceptance criteria

- [ ] `pytest tests/ -v` is green
- [ ] `/admin/household/unpair` and `/admin/household/merge` are documented in `CLAUDE.md` under the admin URLs section

When green: **Phase 7 is deploy-safe.**

---

# Phase 8: Documentation + announcement email

## Task 8.1: Update `CLAUDE.md`

- [ ] **Step 1: Add a "Household model" subsection under "Database tables"**

In `CLAUDE.md`, after the existing database tables table, add:

```markdown
### Household model

DailyNest is built around a household, not a user. Every customer belongs to a household
(`users.household_id`). A 1-person household is the default. Paired households have 2 members
who share a `households` row and all kid-state (events, action items, kids, dismissals).
The pairing flow is in `web_server.py:household_invite` + `auth.py:_handle_pair_callback`.

- `households` — billing tier, schedule, primary user
- `household_invites` — pending pair invites with 7-day expiry

Billing tiers: `individual` (default new customers), `household` ($25/month annual or $28/month
when paired non-grandfathered), `grandfathered` (pre-2026-04-28 users, preserved across pairing).
```

- [ ] **Step 2: Add new admin URLs**

Under "Key URLs" → admin section:

```markdown
- **Admin household unpair:** https://dailynest.io/admin/household/unpair?key=...&household_id=...
- **Admin household merge:** https://dailynest.io/admin/household/merge?key=...&winner_user_id=...&loser_user_id=...
```

- [ ] **Step 3: Add the new env vars**

Under "Env vars" → web service section:

```markdown
- `STRIPE_HOUSEHOLD_ANNUAL_PRICE_ID` — Stripe price ID for the household tier billed annually ($300/yr)
- `STRIPE_HOUSEHOLD_MONTHLY_PRICE_ID` — Stripe price ID for the household tier billed monthly ($28/mo)
```

- [ ] **Step 4: Add a "Recent work" entry for today (2026-05-24)**

At the top of "Recent work":

```markdown
**May 24, 2026 — Multi-account household model shipped.** New `households` + `household_invites`
tables. Every existing user silently migrated to a 1-person household. New "Add another inbox"
dashboard pill triggers an invite flow; partner OAuths and gets their own dashboard inside
the inviter's household. Shared events / action items / kids / dismissals. New billing tier
($25/mo annual or $28/mo) for paired non-grandfathered households; grandfathered users pair
at no upcharge. Homepage gets a "Scan one inbox / Scan both parents' inboxes" tier toggle.
Spec: `docs/superpowers/specs/2026-05-23-multi-account-household-design.md`. Plan:
`docs/superpowers/plans/2026-05-24-multi-account-household.md`.
```

- [ ] **Step 5: Commit**

```bash
git add CLAUDE.md
git commit -m "docs: CLAUDE.md household model section + admin URLs + Stripe env vars + recent work"
```

---

## Task 8.2: Announcement email script (one-shot send)

**Files:**
- Create: `scripts/send_household_announcement.py`
- Modify: `email_service.py` (add `send_household_announcement` builder)

- [ ] **Step 1: Add the announcement email builder + sender to `email_service.py`**

```python
def _build_household_announcement_html(user, household):
    """Branded v2 HTML for the household-announcement email."""
    is_grandfathered = (household and household.get('billing_tier') == 'grandfathered')
    first_name = (user.get('display_name') or 'there').split()[0]
    pricing_block = (
        "<p style='font-size:15px;line-height:1.55;margin:0 0 14px;color:#1A1A1F;'>"
        "As a founding customer, this is included at no extra cost."
        "</p>"
        if is_grandfathered else
        "<p style='font-size:15px;line-height:1.55;margin:0 0 14px;color:#1A1A1F;'>"
        "The household tier is $25/month (billed annually) or $28/month. "
        "Since you're on the annual plan, we'll charge the prorated difference "
        "(a few dollars depending on how much of your year is left) when your partner accepts."
        "</p>"
    )
    return f"""
<!DOCTYPE html>
<html><head><meta charset="utf-8"></head>
<body style="margin:0;padding:0;background:#FDF8F3;font-family:Nunito,Arial,sans-serif;color:#1A1A1F;">
  <div style="background:#4A7AE5;height:6px;width:100%;"></div>
  <div style="max-width:560px;margin:0 auto;padding:24px;">
    <div style="text-align:center;padding:20px 0;">
      <span style="font-weight:800;font-size:22px;letter-spacing:-0.5px;">
        <span style="color:#4A7AE5;">Daily</span><span style="color:#E8726A;">Nest</span>
      </span>
    </div>
    <div style="background:#FFFFFF;border:1px solid #E4DCD0;border-top:3px solid #E8726A;border-radius:14px;padding:28px;">
      <h2 style="font-family:Fraunces,Georgia,serif;font-weight:600;font-size:22px;line-height:1.3;margin:0 0 16px;">
        Now you can add another inbox.
      </h2>
      <p style="font-size:15px;line-height:1.55;margin:0 0 14px;">Hi {first_name},</p>
      <p style="font-size:15px;line-height:1.55;margin:0 0 14px;">
        If you and your partner both get kid emails — school, activities, appointments,
        pickup changes, soccer schedules, picture day reminders — DailyNest can now see
        both of your inboxes and roll everything into one daily digest.
      </p>
      <p style="font-size:15px;line-height:1.55;margin:0 0 14px;">
        This is different from adding a recipient. A recipient gets a copy of your digest
        by email (good for a caretaker, grandparent, or partner who just wants the daily summary).
        A partner shares their inbox AND gets their own DailyNest account. You'll both see
        the same events, action items, and dismissals.
      </p>
      {pricing_block}
      <p style="text-align:center;margin:24px 0 0;">
        <a href="https://dailynest.io/dashboard" style="display:inline-block;background:#4A7AE5;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:15px;padding:12px 24px;border-radius:999px;">
          Open my dashboard
        </a>
      </p>
    </div>
    <p style="font-size:12px;color:#6B6F76;text-align:center;margin:20px 0 0;">
      DailyNest · <a href="mailto:hi@dailynest.io" style="color:#6B6F76;">hi@dailynest.io</a>
    </p>
  </div>
</body></html>
"""


def send_household_announcement(user, household):
    html = _build_household_announcement_html(user, household)
    subject = "Now you can add another inbox"
    return sendgrid_send(to_email=user['email'], subject=subject, html=html)
```

- [ ] **Step 2: Write the one-shot send script**

Create `scripts/send_household_announcement.py`:

```python
"""
One-shot announcement email to every active customer who hasn't been notified yet
about the household-pairing feature.

Usage:
    python scripts/send_household_announcement.py --dry-run
    python scripts/send_household_announcement.py --execute --limit 50
    python scripts/send_household_announcement.py --execute  # send to all eligible

Eligibility:
  - is_active = 1
  - household_id IS NOT NULL
  - household has exactly 1 member (no partner yet)
  - household.created_at < deploy date (already-existing customers only)
  - partner_announcement_dismissed_at IS NULL (idempotent; user can dismiss in-app)

The script marks each sent user with partner_announcement_dismissed_at so re-running
the script doesn't double-send.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database
from email_service import send_household_announcement


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--limit', type=int, default=None)
    args = parser.parse_args()
    if not args.dry_run and not args.execute:
        print("specify --dry-run or --execute")
        sys.exit(1)

    db = Database()
    with db._connection() as conn:
        rows = conn.execute("""
            SELECT u.id, u.email, u.display_name, u.household_id
              FROM users u
              JOIN households h ON h.id = u.household_id
             WHERE u.is_active = 1
               AND u.household_id IS NOT NULL
               AND u.role = 'primary'
               AND u.partner_announcement_dismissed_at IS NULL
               AND (SELECT COUNT(*) FROM users WHERE household_id = u.household_id AND is_active = 1) = 1
             ORDER BY u.created_at ASC
        """).fetchall()

    if args.limit:
        rows = rows[:args.limit]
    print(f"{'[DRY-RUN]' if args.dry_run else '[EXECUTE]'} {len(rows)} users to notify.")

    sent = 0
    for r in rows:
        user = dict(r)
        hh = db.fetch_household(user['household_id'])
        print(f"  -> {user['email']} ({hh.get('billing_tier')})")
        if args.execute:
            try:
                send_household_announcement(user, hh)
                from datetime import datetime
                db.update_user(user['id'],
                               partner_announcement_dismissed_at=datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S'))
                sent += 1
            except Exception as e:
                print(f"     ERROR: {e}")
            time.sleep(0.3)  # gentle rate limit

    print(f"\nDone. Sent: {sent}/{len(rows)}")


if __name__ == '__main__':
    main()
```

- [ ] **Step 3: Run dry-run on dev DB**

```bash
python scripts/send_household_announcement.py --dry-run
```

Expected: lists every active 1-person primary user without actually sending.

- [ ] **Step 4: Commit the script + email builder**

```bash
git add email_service.py scripts/send_household_announcement.py
git commit -m "households: announcement email one-shot script + branded v2 builder"
```

---

## Task 8.3: End-to-end manual test plan (the spec's testing section, made checkable)

Run these on the dev box (or the live site, carefully) AFTER all prior phases are deployed.

- [ ] **Migration dry-run.** Snapshot prod SQLite → run `scripts/dryrun_household_migration.py` on the copy → confirms zero missing household_ids
- [ ] **End-to-end pairing.** Create a test Gmail. Log in as a test primary user. Click "Add another inbox" pill → fill modal → send invite → check the partner Gmail inbox for the branded email → click pair link → OAuth → verify on dev DB: partner user row exists with `household_id` matching the inviter, `role='partner'`, invite row marked accepted
- [ ] **Dedup.** Forward the same school email to both test inboxes (cc both addresses). Run the household's digest manually. Verify only one event extracted; only one Claude call billed
- [ ] **Billing.** Stripe test mode. Test customer on individual annual → trigger pair-accept via test flow → verify Stripe sub items updated to household annual price with proration. Then test grandfathered: set `billing_tier='grandfathered'` first → confirm Stripe is NOT touched
- [ ] **Scheduler.** After pairing, restart the app. Confirm exactly one APScheduler job exists for the household (no legacy per-user jobs)
- [ ] **Cancellation.** Cancel the primary's Stripe sub via portal → webhook fires → confirm both users `is_active = 0` and household `is_active = 0`
- [ ] **Token-revoke.** Manually invalidate the partner's stored token (`UPDATE user_tokens SET refresh_token = 'broken' WHERE user_id = ?`). Run the household digest. Verify it sends from only the primary's inbox; admin log line appears (`household_inbox_degraded`)
- [ ] **Phase 0 safety check.** Before flipping the scheduler, run the per-household pipeline alongside the per-user one for 24h on a copy of prod data. Compare outputs. Confirm no divergence

When all checked: **Phase 8 complete. Feature is fully shipped.**

---

# Self-review (run before handoff)

This section is the writer's own audit, included so the executor knows the plan was checked.

- **Spec coverage:** Architecture (Phase 1+2), Data model (Phase 1), Pairing flow UX+backend (Phases 3+5), Digest pipeline (Phase 2), Existing customer upgrade flow (Phase 5+4+8.2), Homepage pricing card (Phase 6), Billing (Phase 4), Migration (Phase 1), Testing (Phase 8.3). All sections of the spec have at least one task.
- **Placeholder scan:** No "TBD", "implement later", or vague "add appropriate error handling" — every step has concrete code or a concrete command.
- **Type consistency:** `household_id` used uniformly throughout. `fetch_household`, `insert_household`, `fetch_active_users_for_household`, `fetch_household_recipients`, `count_household_members`, `update_household_schedule`, `create_household_invite`, `fetch_household_invite_by_token`, `mark_household_invite_accepted`, `backfill_households`, `upgrade_to_household`, `revert_to_individual`, `dedup_raw_emails`, `run_digest_for_household` — names are consistent across all phases.
- **Open questions in the spec:** "exact Stripe price IDs" — resolved in Task 4.1 (manual creation). "Add another inbox pill copy" — resolved with the explicit string. "learned_senders household_id" — populated in the migration but functionally per-user in v1 (documented). "partner self-promote to primary" — deferred to Phase 2 (out of scope, in spec's deferred list).

---

# Execution handoff

**Plan complete and saved to `docs/superpowers/plans/2026-05-24-multi-account-household.md`. Two execution options:**

**1. Subagent-Driven (recommended)** — I dispatch a fresh subagent per task, review between tasks, fast iteration. Best for a plan this size — each task is small enough to fit one subagent's context, and the review-between-tasks pattern catches drift early.

**2. Inline Execution** — Execute tasks in this session using executing-plans, batch execution with checkpoints. Better for tighter feedback loops but uses this session's context.

**Which approach?**
