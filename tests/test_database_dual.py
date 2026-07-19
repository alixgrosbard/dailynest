"""Dual-backend tests for the Postgres migration's translated method slice
(see docs/handoffs/POSTGRES_MIGRATION_PLAN.md §5-6).

Every test in this file runs against BOTH `Database` (database.py, SQLite —
always available, always runs) and `PostgresDatabase` (database_pg.py,
Postgres — skipped cleanly if no test Postgres is reachable). The point is
to make behavioral drift between the two backends a test failure, not
something a human has to notice by comparing two independently-written test
files. As more of database_pg.py gets built out, its test coverage should
grow HERE, not in a parallel Postgres-only file — that's what let the
original test_database_pg.py silently diverge from what database.py's own
tests actually assert.

Local Postgres setup this was developed against:
    brew install postgresql@16 && brew services start postgresql@16
    createdb dailynest_test
    DATABASE_URL=postgresql://$USER@localhost/dailynest_test \
        python3 -m alembic upgrade head
    DATABASE_URL=postgresql://$USER@localhost/dailynest_test \
        pytest tests/test_database_dual.py -v
"""

import os
import uuid

import pytest

from database import Database

try:
    import psycopg2
except ImportError:
    psycopg2 = None

PG_TEST_DSN = os.environ.get("PG_TEST_URL") or os.environ.get("DATABASE_URL")


def _pg_reachable():
    if psycopg2 is None or not PG_TEST_DSN:
        return False
    try:
        conn = psycopg2.connect(PG_TEST_DSN)
        conn.close()
        return True
    except Exception:  # noqa: BLE001
        return False


_PG_AVAILABLE = _pg_reachable()

if _PG_AVAILABLE:
    from database_pg import PostgresDatabase

_PG_SKIP_REASON = (
    "no test Postgres reachable — set DATABASE_URL or PG_TEST_URL, "
    "see this file's docstring for local setup"
)

_PG_TRUNCATE_TABLES = ['processed_emails', 'processed_stripe_events', 'user_tokens',
                        'households', 'users']


def _truncate_pg(instance):
    with instance._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"TRUNCATE {', '.join(_PG_TRUNCATE_TABLES)} CASCADE")


@pytest.fixture(params=[
    'sqlite',
    pytest.param('postgres', marks=pytest.mark.skipif(not _PG_AVAILABLE, reason=_PG_SKIP_REASON)),
])
def db(request, tmp_path):
    """Yields a Database (SQLite) or PostgresDatabase instance, same public
    API either way. Isolation strategy differs per backend (fresh temp file
    vs truncate-in-place) because that's the natural fit for each engine —
    the guarantee (a clean table before and after each test) is the same."""
    backend = request.param
    if backend == 'sqlite':
        db_path = tmp_path / "test.db"
        yield Database(db_path=str(db_path))
    else:
        instance = PostgresDatabase(dsn=PG_TEST_DSN)
        _truncate_pg(instance)
        yield instance
        _truncate_pg(instance)


def _make_user(db_, **overrides):
    kwargs = dict(email=f"{uuid.uuid4().hex}@example.com", google_id=uuid.uuid4().hex,
                  display_name="Test Parent")
    kwargs.update(overrides)
    return db_.create_user(**kwargs)


def _fetch_one_dict(db_, table, where_col, where_val):
    """Backend-agnostic single-row fetch, for the one test that needs to
    inspect a row database.py/database_pg.py don't already return as a dict
    via a public method."""
    with db_._connection() as conn:
        cursor = conn.cursor()
        placeholder = '?' if isinstance(db_, Database) else '%s'
        cursor.execute(f"SELECT * FROM {table} WHERE {where_col} = {placeholder}", (where_val,))
        row = cursor.fetchone()
        if row is None:
            return None
        cols = [c[0] for c in cursor.description]
        return dict(zip(cols, row))


# ============ users ============

def test_create_and_get_user(db):
    user_id = _make_user(db, display_name="Jane Doe")
    user = db.get_user(user_id)
    assert user is not None
    assert user['display_name'] == "Jane Doe"
    assert user['is_active'] == 1  # INTEGER-as-boolean per §2.6 — stays int, not True


def test_create_user_auto_creates_household(db):
    """create_user's household side effect (database.py:3318-3346) must
    survive translation — household_id should be set, not left NULL."""
    user_id = _make_user(db)
    user = db.get_user(user_id)
    assert user['household_id'] is not None
    assert user['role'] == 'primary'
    household = db.fetch_household(user['household_id'])
    assert household is not None
    assert household['primary_user_id'] == user_id
    assert household['billing_tier'] == 'individual'


def test_get_user_by_email_and_google_id(db):
    email = f"{uuid.uuid4().hex}@example.com"
    google_id = uuid.uuid4().hex
    user_id = _make_user(db, email=email, google_id=google_id)
    assert db.get_user_by_email(email)['id'] == user_id
    assert db.get_user_by_google_id(google_id)['id'] == user_id
    assert db.get_user_by_email("nobody@nowhere.com") is None


def test_update_user_only_touches_allowed_fields(db):
    user_id = _make_user(db)
    updated = db.update_user(user_id, display_name="New Name", not_a_real_field="x")
    assert updated is True
    user = db.get_user(user_id)
    assert user['display_name'] == "New Name"


def test_update_user_no_allowed_fields_returns_false(db):
    user_id = _make_user(db)
    assert db.update_user(user_id, not_a_real_field="x") is False


def test_update_user_billing(db):
    user_id = _make_user(db)
    db.update_user_billing(user_id, stripe_customer_id="cus_123")
    assert db.get_user_by_stripe_customer("cus_123")['id'] == user_id


def test_get_active_users_excludes_inactive(db):
    active_id = _make_user(db)
    inactive_id = _make_user(db)
    db.update_user(inactive_id, is_active=0)
    active_ids = {u['id'] for u in db.get_active_users()}
    assert active_id in active_ids
    assert inactive_id not in active_ids


def test_get_active_households(db):
    user_id = _make_user(db)
    user = db.get_user(user_id)
    households = db.get_active_households()
    assert any(h['id'] == user['household_id'] for h in households)


# ============ user_tokens — ON CONFLICT DO UPDATE (gotcha §2.3) ============

def test_upsert_user_tokens_insert_then_update(db):
    user_id = _make_user(db)
    db.upsert_user_tokens(user_id, access_token="tok1", refresh_token="ref1")
    tokens = db.get_user_tokens(user_id)
    assert tokens['access_token'] == "tok1"
    assert tokens['refresh_token'] == "ref1"

    # Second call must UPDATE in place (same user_id), not insert a second row.
    db.upsert_user_tokens(user_id, access_token="tok2", refresh_token="ref2")
    tokens = db.get_user_tokens(user_id)
    assert tokens['access_token'] == "tok2"
    assert tokens['refresh_token'] == "ref2"


def test_upsert_user_tokens_null_refresh_keeps_old_value(db):
    """The upsert's COALESCE(excluded.refresh_token, user_tokens.refresh_token)
    clause — a refresh with refresh_token=None must not clobber a
    previously-stored refresh token. This is the one piece of real logic
    in the upsert, worth its own test."""
    user_id = _make_user(db)
    db.upsert_user_tokens(user_id, access_token="tok1", refresh_token="ref1")
    db.upsert_user_tokens(user_id, access_token="tok2", refresh_token=None)
    tokens = db.get_user_tokens(user_id)
    assert tokens['access_token'] == "tok2"
    assert tokens['refresh_token'] == "ref1"  # preserved, not overwritten with NULL


def test_delete_user_tokens(db):
    user_id = _make_user(db)
    db.upsert_user_tokens(user_id, access_token="tok1", refresh_token="ref1")
    db.delete_user_tokens(user_id)
    assert db.get_user_tokens(user_id) is None


# ============ processed_stripe_events — INSERT OR IGNORE (gotcha §2.3) ============

def test_stripe_event_idempotency(db):
    assert db.is_stripe_event_processed("evt_1") is False
    db.mark_stripe_event_processed("evt_1", "checkout.session.completed")
    assert db.is_stripe_event_processed("evt_1") is True

    # Re-marking the same event_id must not raise (ON CONFLICT DO NOTHING /
    # INSERT OR IGNORE, depending on backend — behavior must match).
    db.mark_stripe_event_processed("evt_1", "checkout.session.completed")
    assert db.is_stripe_event_processed("evt_1") is True


def test_stripe_event_processed_ignores_blank_id(db):
    db.mark_stripe_event_processed("", "some.event")
    assert db.is_stripe_event_processed("") is False


# ============ processed_emails — INSERT OR REPLACE (gotcha §2.3) ============

def test_email_dedup_per_user(db):
    user_id = _make_user(db)
    assert db.is_email_processed("msg_1", user_id) is False
    db.mark_email_processed("msg_1", "Subject A", "sender@a.com", user_id)
    assert db.is_email_processed("msg_1", user_id) is True


def test_email_dedup_replace_updates_fields(db):
    """INSERT OR REPLACE semantics: re-marking the same (email_id, user_id)
    must update subject/sender in place, not raise a duplicate-key error."""
    user_id = _make_user(db)
    db.mark_email_processed("msg_1", "Original Subject", "a@x.com", user_id)
    db.mark_email_processed("msg_1", "Updated Subject", "b@y.com", user_id)

    row = _fetch_one_dict(db, 'processed_emails', 'email_id', 'msg_1')
    assert row is not None
    assert row['subject'] == "Updated Subject"
    assert row['sender'] == "b@y.com"


def test_email_dedup_legacy_no_user_id(db):
    """Legacy single-user mode (user_id=None) — is_email_processed's other
    branch. Also gotcha §2.16's regression test: processed_emails' composite
    key is UNIQUE not PRIMARY KEY specifically so this doesn't reject on
    Postgres."""
    assert db.is_email_processed("msg_legacy") is False
    db.mark_email_processed("msg_legacy", "Subject", "sender@a.com", user_id=None)
    assert db.is_email_processed("msg_legacy") is True
