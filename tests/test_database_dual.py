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

import json
import os
import uuid
from datetime import datetime, timedelta, timezone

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
                        'households', 'users', 'pending_events', 'action_items',
                        'digest_jobs', 'digest_history', 'child_history',
                        'held_digests', 'affordance_clicks', 'item_assignments',
                        'digest_parents', 'dismiss_signals', 'engagement_events',
                        'watched_senders', 'blocked_senders', 'blocked_domains',
                        'digest_recipients', 'content_categories', 'referrals',
                        'learned_patterns', 'lup_aggregator_runs', 'filtered_items',
                        'household_invites', 'user_drips', 'email_events',
                        'waitlist', 'draft_events', 'briefing_snapshots',
                        'admin_actions', 'code_test_sends', 'radar_run_snapshots',
                        'radar_compare_results', 'digest_quality_events',
                        'qa_findings', 'editor_actions', 'radar_items',
                        'observations', 'obs_links', 'capture_log',
                        'detected_camps', 'sms_optouts', 'sms_log',
                        'sms_moments', 'sms_pending_confirms', 'demo_funnel_leads',
                        'discovered_kids', 'discovery_telemetry',
                        'learned_senders', 'learned_marketing_senders',
                        'sender_kid_bindings', 'sender_kid_signals',
                        'extracted_entities', 'event_entities', 'entity_links',
                        'scan_jobs', 'pdf_retry_queue', 'camp_backfill_queue',
                        'pending_form_submissions', 'claude_calls',
                        'classification_outcomes', 'attribution_corrections',
                        'class_life_history', 'texting_beta_requests']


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


def test_submitted_source_roundtrip_scope_and_immutable_identity(db, monkeypatch):
    monkeypatch.setenv('ENCRYPTION_KEY', 'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    owner, other = _make_user(db), _make_user(db)
    args = (owner, 'fwd-original', owner, 'Actual subject', 'Actual sender', 'Actual body')
    assert db.save_submitted_source(*args) == 'fwd-original'
    assert db.save_submitted_source(*args) == 'fwd-original'
    assert db.get_submitted_source(other, 'fwd-original') is None
    retained = db.get_submitted_source(owner, 'fwd-original')
    assert retained['source_kind'] == 'forwarded_email'
    assert retained['body'] == 'Actual body'
    with pytest.raises(ValueError, match='different content'):
        db.save_submitted_source(*args[:-1], 'Different body')
    assert db.get_submitted_source(owner, 'fwd-original') == retained
    assert db.delete_user(owner)
    assert db.get_submitted_source(owner, 'fwd-original') is None


def test_submitted_source_partner_deletion_removes_retained_content(db, monkeypatch):
    monkeypatch.setenv('ENCRYPTION_KEY', 'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')
    owner, partner = _make_user(db), _make_user(db)
    db.update_user(partner, household_id=db.get_user(owner)['household_id'], role='partner')
    db.save_submitted_source(owner,'fwd-partner',partner,'Subject','Sender','Body')
    assert db.get_submitted_source(owner,'fwd-partner')['submitting_user_id'] == partner
    assert db.delete_user(partner)
    assert db.get_submitted_source(owner,'fwd-partner') is None


def test_item_source_mailbox_is_explicit_without_legacy_backfill(db):
    owner = _make_user(db)
    db.add_pending_event('mail-event','Mail event','2099-10-10',user_id=owner,
                         source_email_id='native-mail',source_mailbox_user_id=owner)
    db.add_action_item('mail-action','Mail task',owner,source_email_id='native-mail',
                       source_mailbox_user_id=owner)
    assert db.get_pending_event('mail-event')['source_mailbox_user_id'] == owner
    assert db.get_action_item('mail-action')['source_mailbox_user_id'] == owner
    db.add_pending_event('legacy-event','Another old event','2099-10-11',user_id=owner,
                         source_email_id='old-mail')
    assert db.get_pending_event('legacy-event')['source_mailbox_user_id'] is None


def test_event_metadata_comes_from_explicit_source_mailbox(db):
    owner, mailbox = _make_user(db), _make_user(db)
    db.mark_email_processed('shared-id','Wrong owner subject','wrong@example.com',user_id=owner)
    db.mark_email_processed('shared-id','Actual mailbox subject','school@example.com',user_id=mailbox)
    db.add_pending_event('mail-event','Event','2099-10-10',user_id=owner,
                         source_email_id='shared-id',source_mailbox_user_id=mailbox)
    row = db.get_pending_event('mail-event')
    assert row['source_subject'] == 'Actual mailbox subject'
    assert row['source_sender'] == 'school@example.com'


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


def _insert_event(db_, user_id, event_id=None, title="Test Event", start_time=None,
                   **overrides):
    """Raw-SQL row insert for pending_events, bypassing add_pending_event
    (not translated yet — see database_pg.py's bottom-of-file note). Only
    the columns these tests actually exercise are exposed as kwargs."""
    event_id = event_id or uuid.uuid4().hex
    start_time = start_time or (datetime.now(timezone.utc) + timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
    cols = {'event_id': event_id, 'user_id': user_id, 'title': title, 'start_time': start_time}
    cols.update(overrides)
    placeholder = '?' if isinstance(db_, Database) else '%s'
    col_names = ', '.join(cols.keys())
    placeholders = ', '.join([placeholder] * len(cols))
    with db_._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO pending_events ({col_names}) VALUES ({placeholders})",
            list(cols.values()),
        )
    return event_id


def _set_digest_job_created_at(db_, job_id, dt):
    """Backdate a digest_jobs row's created_at for staleness tests — the
    real create_digest_job doesn't take a created_at param (it's always
    'now' at insert time), so this is the direct-SQL escape hatch."""
    placeholder = '?' if isinstance(db_, Database) else '%s'
    with db_._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE digest_jobs SET created_at = {placeholder} WHERE id = {placeholder}",
            (dt, job_id),
        )


def _set_held_digest_fields(db_, hold_id, **fields):
    """Direct-SQL setter for held_digests columns that no public method
    writes with a caller-controlled value (created_at, reminder_sent_at,
    released_at) — needed to construct specific age/race scenarios for the
    julianday/EXTRACT-based staleness and resolved-followup queries."""
    placeholder = '?' if isinstance(db_, Database) else '%s'
    set_clause = ', '.join(f"{col} = {placeholder}" for col in fields)
    with db_._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE held_digests SET {set_clause} WHERE id = {placeholder}",
            (*fields.values(), hold_id),
        )


def _insert_digest_history(db_, user_id, sent_at, subject=None):
    """Raw-SQL row insert for digest_history with an explicit sent_at —
    log_digest always stamps CURRENT_TIMESTAMP, but the watchdog's
    success-check guard needs a precisely-controlled sent_at relative to
    a job's created_at."""
    placeholder = '?' if isinstance(db_, Database) else '%s'
    with db_._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO digest_history (user_id, sent_at, subject, email_count, items_extracted) "
            f"VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder})",
            (user_id, sent_at, subject, 1, 1),
        )


def _insert_action(db_, user_id, item_id=None, task="Test Task", **overrides):
    """Raw-SQL row insert for action_items, bypassing add_action_item (not
    translated yet)."""
    item_id = item_id or uuid.uuid4().hex
    cols = {'item_id': item_id, 'user_id': user_id, 'task': task}
    cols.update(overrides)
    placeholder = '?' if isinstance(db_, Database) else '%s'
    col_names = ', '.join(cols.keys())
    placeholders = ', '.join([placeholder] * len(cols))
    with db_._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO action_items ({col_names}) VALUES ({placeholders})",
            list(cols.values()),
        )
    return item_id


def _insert_child_history_row(db_, user_id, row_id=None, child_name="Jack",
                               item_type="event", title="Test Event", **overrides):
    """Raw-SQL row insert for child_history, bypassing save_history_items's
    dedup/canonicalization logic — used by dedupe/hygiene tests that need
    exact control over what rows exist, independent of the write path."""
    row_id = row_id or uuid.uuid4().hex
    cols = {'id': row_id, 'user_id': user_id, 'child_name': child_name,
            'item_type': item_type, 'title': title}
    cols.update(overrides)
    placeholder = '?' if isinstance(db_, Database) else '%s'
    col_names = ', '.join(cols.keys())
    placeholders = ', '.join([placeholder] * len(cols))
    with db_._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO child_history ({col_names}) VALUES ({placeholders})",
            list(cols.values()),
        )
    return row_id


def _insert_digest_parent(db_, user_id, parent_id=None, display_name="Co-parent",
                           **overrides):
    """Raw-SQL row insert for digest_parents — item_assignments FKs to
    this table, and no add_* method for digest_parents is translated yet,
    so tests that need a real parent_id insert one directly."""
    parent_id = parent_id or uuid.uuid4().hex
    cols = {'parent_id': parent_id, 'user_id': user_id, 'display_name': display_name}
    cols.update(overrides)
    placeholder = '?' if isinstance(db_, Database) else '%s'
    col_names = ', '.join(cols.keys())
    placeholders = ', '.join([placeholder] * len(cols))
    with db_._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO digest_parents ({col_names}) VALUES ({placeholders})",
            list(cols.values()),
        )
    return parent_id


def _insert_discovered_kid(db_, user_id, name, row_id=None, status='pending',
                            mention_count=1, **overrides):
    """Raw-SQL row insert for discovered_kids — upsert_discovered_kid
    (the real write path) isn't translated yet, so tests that need a
    real row insert one directly."""
    row_id = row_id or uuid.uuid4().hex
    cols = {'id': row_id, 'user_id': user_id, 'name': name, 'status': status,
            'mention_count': mention_count}
    cols.update(overrides)
    placeholder = '?' if isinstance(db_, Database) else '%s'
    col_names = ', '.join(cols.keys())
    placeholders = ', '.join([placeholder] * len(cols))
    with db_._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO discovered_kids ({col_names}) VALUES ({placeholders})",
            list(cols.values()),
        )
    return row_id


def _insert_sender_kid_binding(db_, user_id, domain, kid_name, row_id=None, **overrides):
    """Raw-SQL row insert for sender_kid_bindings — its real writers
    (auto_bind_sender_from_signals, propagate_kid_correction) aren't
    translated yet, so tests insert rows directly."""
    cols = {'user_id': user_id, 'domain': domain, 'kid_name': kid_name}
    cols.update(overrides)
    placeholder = '?' if isinstance(db_, Database) else '%s'
    col_names = ', '.join(cols.keys())
    placeholders = ', '.join([placeholder] * len(cols))
    with db_._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO sender_kid_bindings ({col_names}) VALUES ({placeholders})",
            list(cols.values()),
        )


def _insert_quality_event(db_, kind, user_id=None, user_email=None, detail=None,
                           created_at=None):
    """Raw-SQL row insert for digest_quality_events — log_quality_event
    itself isn't translated yet (a separate, lower-priority batch), but
    count_user_reports_today/get_user_reported_events_for_day need real
    rows to read."""
    cols = {'kind': kind, 'user_id': user_id, 'user_email': user_email, 'detail': detail}
    if created_at is not None:
        cols['created_at'] = created_at
    placeholder = '?' if isinstance(db_, Database) else '%s'
    col_names = ', '.join(cols.keys())
    placeholders = ', '.join([placeholder] * len(cols))
    with db_._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO digest_quality_events ({col_names}) VALUES ({placeholders})",
            list(cols.values()),
        )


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


def test_upsert_user_tokens_null_scopes_keeps_old_value(db):
    """COALESCE(excluded.scopes, user_tokens.scopes) — a token refresh
    that stores scopes=None must not erase a Calendar grant."""
    user_id = _make_user(db)
    db.upsert_user_tokens(
        user_id, access_token="tok1", refresh_token="ref1",
        scopes='["https://www.googleapis.com/auth/gmail.readonly",'
               '"https://www.googleapis.com/auth/calendar.events"]')
    db.upsert_user_tokens(user_id, access_token="tok2", refresh_token="ref2",
                          scopes=None)
    tokens = db.get_user_tokens(user_id)
    assert tokens['access_token'] == "tok2"
    assert 'calendar.events' in (tokens['scopes'] or '')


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


# ---- C1 source disposition ledger (must behave identically on both backends) ----
def test_disposition_written_when_passed_dual(db):
    """Amendment C1: passing disposition records it + reason + timestamp,
    identically on SQLite and Postgres."""
    user_id = _make_user(db)
    db.mark_email_processed("msg_c1a", "Picture Day", "s@dalton.org", user_id,
                            disposition="captured",
                            disposition_reason="school_token")
    row = _fetch_one_dict(db, 'processed_emails', 'email_id', 'msg_c1a')
    assert row is not None
    assert row['disposition'] == "captured"
    assert row['disposition_reason'] == "school_token"
    assert row['disposition_at'] is not None


def test_disposition_null_when_not_passed_dual(db):
    """The old 3-arg call path leaves the ledger columns NULL on both
    backends — never a bogus disposition."""
    user_id = _make_user(db)
    db.mark_email_processed("msg_c1b", "Note", "s@dalton.org", user_id)
    row = _fetch_one_dict(db, 'processed_emails', 'email_id', 'msg_c1b')
    assert row is not None
    assert row['disposition'] is None
    assert row['disposition_reason'] is None
    assert row['disposition_at'] is None


def test_remark_without_disposition_preserves_prior_dual(db):
    """A later no-disposition re-mark must NOT null a disposition written on an
    earlier scan — the DO UPDATE SET list omits the ledger columns on both
    backends. (SQLite's ON CONFLICT DO UPDATE mirrors Postgres here; the C1
    change moved SQLite off INSERT OR REPLACE precisely so this holds.)"""
    user_id = _make_user(db)
    db.mark_email_processed("msg_c1c", "Sub", "s@dalton.org", user_id,
                            disposition="captured",
                            disposition_reason="camp_recall")
    db.mark_email_processed("msg_c1c", "Sub v2", "s2@dalton.org", user_id)
    row = _fetch_one_dict(db, 'processed_emails', 'email_id', 'msg_c1c')
    # subject/sender refreshed, disposition preserved.
    assert row['subject'] == "Sub v2"
    assert row['sender'] == "s2@dalton.org"
    assert row['disposition'] == "captured"
    assert row['disposition_reason'] == "camp_recall"


def test_disposition_overwritten_when_repassed_dual(db):
    """Re-marking WITH a new disposition overwrites the prior one on both
    backends (the DO UPDATE SET list includes the ledger columns in that
    branch)."""
    user_id = _make_user(db)
    db.mark_email_processed("msg_c1d", "Sub", "s@dalton.org", user_id,
                            disposition="captured", disposition_reason="ai_kid_related")
    db.mark_email_processed("msg_c1d", "Sub", "s@dalton.org", user_id,
                            disposition="captured", disposition_reason="school_token")
    row = _fetch_one_dict(db, 'processed_emails', 'email_id', 'msg_c1d')
    assert row['disposition_reason'] == "school_token"


def test_disposition_does_not_change_dedupe_dual(db):
    """The annotation must not change which emails is_email_processed sees —
    identical dedupe behavior on both backends whether or not a disposition
    was recorded."""
    user_id = _make_user(db)
    assert db.is_email_processed("msg_c1e", user_id) is False
    db.mark_email_processed("msg_c1e", "Sub", "s@dalton.org", user_id,
                            disposition="captured", disposition_reason="school_token")
    assert db.is_email_processed("msg_c1e", user_id) is True


# ============ children ============

def test_get_user_children_decodes_json_columns(db):
    """§2.8 catalog exercise: keywords/allergies/etc. are JSON-encoded TEXT
    columns, decoded on read. Real values, not empty lists, so a cast-only
    bug (e.g. json.loads silently failing and falling through to []) would
    show up as a wrong assertion, not just a crash."""
    user_id = _make_user(db)
    child_id = uuid.uuid4().hex
    placeholder = '?' if isinstance(db, Database) else '%s'
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO children (id, user_id, name, keywords, allergies) "
            f"VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder})",
            (child_id, user_id, "Jack", json.dumps(["soccer", "piano"]), json.dumps(["peanuts"])),
        )
    children = db.get_user_children(user_id)
    assert len(children) == 1
    assert children[0]['name'] == "Jack"
    assert children[0]['keywords'] == ["soccer", "piano"]
    assert children[0]['allergies'] == ["peanuts"]


# ============ pending_events — read/lifecycle ============

def test_get_pending_event_and_count_per_child(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Recital", child_name="Jack")
    _insert_event(db, user_id, title="Field Trip", child_name="Jack")
    _insert_event(db, user_id, title="Assembly", child_name="Lucie")

    counts = db.count_pending_events_per_child(user_id)
    assert counts == {'jack': 2, 'lucie': 1}


def test_get_pending_event_by_id(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id, title="Spring Concert")
    event = db.get_pending_event(event_id)
    assert event is not None
    assert event['title'] == "Spring Concert"
    assert db.get_pending_event("nonexistent") is None


def test_confirm_event_lifecycle(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id)
    assert db.is_event_confirmed(event_id) is False
    db.confirm_event(event_id, "gcal_evt_123")
    assert db.is_event_confirmed(event_id) is True
    event = db.get_pending_event(event_id)
    assert event['calendar_event_id'] == "gcal_evt_123"


def test_dismiss_and_undismiss_event(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id)
    assert db.is_event_dismissed(event_id) is False

    assert db.dismiss_event(user_id, event_id) is True
    assert db.is_event_dismissed(event_id) is True
    # Idempotent: dismissing an already-dismissed event returns False
    # (the WHERE dismissed_at IS NULL guard matches nothing the second time).
    assert db.dismiss_event(user_id, event_id) is False

    assert db.undismiss_event(user_id, event_id) is True
    assert db.is_event_dismissed(event_id) is False


def test_hide_and_unhide_event(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id)
    assert db.is_event_hidden(event_id) is False

    assert db.mark_event_hidden(user_id, event_id, "duplicate") is True
    assert db.is_event_hidden(event_id) is True

    event = db.get_pending_event(event_id)
    assert event['hidden_reason'] == "duplicate"

    assert db.unhide_event(user_id, event_id) is True
    assert db.is_event_hidden(event_id) is False


def test_mark_event_hidden_refuses_dismissed_rows(db):
    """The WHERE clause's dismissed_at IS NULL guard — a dismissed event
    can't also be hidden through this path."""
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id)
    db.dismiss_event(user_id, event_id)
    assert db.mark_event_hidden(user_id, event_id, "duplicate") is False
    assert db.is_event_hidden(event_id) is False


def test_get_unconfirmed_events_excludes_past_and_confirmed(db):
    """§2.4 catalog exercise: date('now') -> (NOW() AT TIME ZONE 'UTC')::date."""
    user_id = _make_user(db)
    future = (datetime.now(timezone.utc) + timedelta(days=5)).strftime('%Y-%m-%d %H:%M:%S')
    past = (datetime.now(timezone.utc) - timedelta(days=5)).strftime('%Y-%m-%d %H:%M:%S')

    future_id = _insert_event(db, user_id, title="Future", start_time=future)
    _insert_event(db, user_id, title="Past", start_time=past)
    confirmed_id = _insert_event(db, user_id, title="Confirmed", start_time=future, confirmed=1)

    results = {e['event_id'] for e in db.get_unconfirmed_events(user_id)}
    assert future_id in results
    assert confirmed_id not in results  # confirmed=1 excluded
    # past event excluded by the date('now') filter — this IS the catalog's
    # UTC-anchoring rule doing real work, not a trivial assertion.
    assert all(e['title'] != "Past" for e in db.get_unconfirmed_events(user_id))


def test_get_week_ahead_events_window_and_dedup(db):
    """§2.4 catalog exercise: date('now', '+61 days') -> whole-day integer
    offset. Also exercises the same-date/similar-title dedup."""
    user_id = _make_user(db)
    in_window = (datetime.now(timezone.utc) + timedelta(days=30)).strftime('%Y-%m-%d %H:%M:%S')
    out_of_window = (datetime.now(timezone.utc) + timedelta(days=90)).strftime('%Y-%m-%d %H:%M:%S')

    in_id = _insert_event(db, user_id, title="Book Fair", start_time=in_window)
    out_id = _insert_event(db, user_id, title="Way Out There", start_time=out_of_window)

    results = {e['event_id'] for e in db.get_week_ahead_events(user_id)}
    assert in_id in results
    assert out_id not in results


def test_get_week_ahead_events_as_of_anchors_the_window(db):
    """USER_LOCAL_AS_OF: both backends must honor the parent-local anchor day
    identically, and must be byte-identical when it is omitted. The Postgres
    twin translates it as COALESCE(%s::date, (NOW() AT TIME ZONE 'UTC')::date),
    which is exactly the kind of thing that silently diverges — hence here."""
    user_id = _make_user(db)
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).strftime('%Y-%m-%d')
    tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).strftime('%Y-%m-%d')
    past_id = _insert_event(db, user_id, title="Parent's today", start_time=yesterday)
    future_id = _insert_event(db, user_id, title="Tomorrow", start_time=tomorrow)

    server = {e['event_id'] for e in db.get_week_ahead_events(user_id)}
    assert past_id not in server          # the live defect: dropped in SQL
    assert future_id in server
    # Omitting the parameter and passing None are the same query.
    assert server == {e['event_id'] for e in db.get_week_ahead_events(user_id, as_of=None)}

    local = {e['event_id'] for e in db.get_week_ahead_events(user_id, as_of=yesterday)}
    assert past_id in local               # anchored a day back, it survives
    assert server <= local                # only adds, never removes


def test_get_open_action_items_as_of_anchors_the_window(db):
    user_id = _make_user(db)
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).strftime('%Y-%m-%d')
    due_today_local = _insert_action(db, user_id, task="Costume tonight",
                                     deadline=yesterday)

    server = {a['item_id'] for a in db.get_open_action_items(user_id)}
    assert due_today_local not in server  # grace is 0, so nothing absorbs it
    assert server == {a['item_id'] for a in db.get_open_action_items(user_id, as_of=None)}

    local = {a['item_id'] for a in db.get_open_action_items(user_id, as_of=yesterday)}
    assert due_today_local in local


def test_get_dismissed_items_detailed_window(db):
    """§2.4 catalog exercise: datetime('now', ?) with the parametrized
    signed-interval string reused verbatim as the Postgres interval.

    `days` is always a positive "look back N days" count in real callers
    (see database.py's default of 60) — this test proves the window
    filter actually filters by backdating a real dismissed_at via direct
    SQL, rather than passing a nonsensical negative `days` to force
    exclusion (which produces an invalid doubled-sign interval string like
    '--1 days' and isn't a real call shape this method needs to handle)."""
    user_id = _make_user(db)
    recent_id = _insert_event(db, user_id, title="Recent Dismiss")
    old_id = _insert_event(db, user_id, title="Old Dismiss")
    db.dismiss_event(user_id, recent_id)
    db.dismiss_event(user_id, old_id)

    old_dismissed_at = (datetime.now(timezone.utc) - timedelta(days=90))
    placeholder = '?' if isinstance(db, Database) else '%s'
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE pending_events SET dismissed_at = {placeholder} WHERE event_id = {placeholder}",
            (old_dismissed_at, old_id),
        )

    results = {d['id'] for d in db.get_dismissed_items_detailed(user_id, days=60)}
    assert recent_id in results
    assert old_id not in results  # outside the 60-day window — the filter is doing real work


# ============ action_items — read/lifecycle ============

def test_get_action_item_by_id(db):
    user_id = _make_user(db)
    item_id = _insert_action(db, user_id, task="Sign permission slip")
    item = db.get_action_item(item_id)
    assert item is not None
    assert item['task'] == "Sign permission slip"


def test_mark_action_done_and_undone(db):
    user_id = _make_user(db)
    item_id = _insert_action(db, user_id)
    assert db.is_action_done(item_id) is False
    db.mark_action_done(item_id)
    assert db.is_action_done(item_id) is True
    db.mark_action_undone(item_id)
    assert db.is_action_done(item_id) is False


def test_dismiss_and_undismiss_action_item(db):
    user_id = _make_user(db)
    item_id = _insert_action(db, user_id)
    assert db.is_action_dismissed(item_id) is False
    assert db.dismiss_action_item(user_id, item_id) is True
    assert db.is_action_dismissed(item_id) is True
    assert db.undismiss_action_item(user_id, item_id) is True
    assert db.is_action_dismissed(item_id) is False


def test_hide_and_unhide_action_item(db):
    user_id = _make_user(db)
    item_id = _insert_action(db, user_id)
    assert db.mark_action_hidden(user_id, item_id, "duplicate") is True
    assert db.is_action_hidden(item_id) is True
    assert db.unhide_action(user_id, item_id) is True
    assert db.is_action_hidden(item_id) is False


def test_get_done_actions(db):
    user_id = _make_user(db)
    done_id = _insert_action(db, user_id, task="Done task", done=1)
    _insert_action(db, user_id, task="Not done")
    results = {a['item_id'] for a in db.get_done_actions(user_id)}
    assert done_id in results
    assert len(results) == 1


def test_update_item_attribution_and_date_for_event_and_action(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id, child_name="Jack")
    item_id = _insert_action(db, user_id, child_name="Jack")

    assert db.update_item_attribution_and_date(
        user_id, 'event', event_id, new_child="Lucie") is True
    assert db.get_pending_event(event_id)['child_name'] == "Lucie"

    assert db.update_item_attribution_and_date(
        user_id, 'action', item_id, new_date="2026-08-01") is True
    assert db.get_action_item(item_id)['deadline'] == "2026-08-01"

    # Invalid item_kind returns False without touching anything.
    assert db.update_item_attribution_and_date(
        user_id, 'not_a_kind', event_id, new_child="X") is False


def test_get_open_decisions_dated_and_undated(db):
    """§2.4 catalog exercise: the compound date(substr(...)) >=/<=
    date('now', ?) pattern, parametrized offsets reused verbatim."""
    user_id = _make_user(db)
    near_deadline = (datetime.now(timezone.utc) + timedelta(days=3)).strftime('%Y-%m-%d')
    far_deadline = (datetime.now(timezone.utc) + timedelta(days=60)).strftime('%Y-%m-%d')

    near_id = _insert_action(db, user_id, task="RSVP soon", deadline=near_deadline)
    far_id = _insert_action(db, user_id, task="RSVP way later", deadline=far_deadline)
    undated_id = _insert_action(db, user_id, task="No deadline", deadline=None)

    results = {a['item_id'] for a in db.get_open_decisions(user_id, within_days=10)}
    assert near_id in results
    assert far_id not in results  # outside the within_days=10 window
    assert undated_id in results  # undated-but-recent bucket


def test_get_open_action_items_excludes_done_dismissed_hidden(db):
    user_id = _make_user(db)
    open_id = _insert_action(db, user_id, task="Open task")
    done_id = _insert_action(db, user_id, task="Done task", done=1)

    results = {a['item_id'] for a in db.get_open_action_items(user_id)}
    assert open_id in results
    assert done_id not in results

    db.dismiss_action_item(user_id, open_id)
    results_after_dismiss = {a['item_id'] for a in db.get_open_action_items(user_id)}
    assert open_id not in results_after_dismiss


# ============ add_pending_event / add_action_item ============
# The two methods deferred out of the first pending_events/action_items
# batch (see database_pg.py's bottom-of-file note) — full dependency
# chain (child-name canonicalization, title cleaning, multi-stage dedup)
# translated as its own pass. These tests exercise the DEDUP behavior
# specifically, since that's where the real risk lives — a wrong dedup
# translation either duplicates rows the app expects to be singular, or
# silently merges two genuinely different items.

def test_add_pending_event_creates_row(db):
    user_id = _make_user(db)
    event_id = db.add_pending_event(
        event_id=uuid.uuid4().hex, title="Spring Concert",
        start_time="2026-08-15 18:00:00", user_id=user_id,
    )
    event = db.get_pending_event(event_id)
    assert event is not None
    assert event['title'] == "Spring Concert"


def test_add_pending_event_dedups_same_date_similar_title(db):
    """The idx_pending_events_dedup EXPRESSION index translation — two
    calls with a similar title on the same date must collapse to one
    row, both via the Python similarity pre-check AND (if that somehow
    missed it) the ON CONFLICT DO NOTHING + recovery-SELECT fallback."""
    user_id = _make_user(db)
    first_id = db.add_pending_event(
        event_id=uuid.uuid4().hex, title="Brownstone Annual Benefit and Auction",
        start_time="2026-08-15 18:00:00", user_id=user_id,
    )
    second_id = db.add_pending_event(
        event_id=uuid.uuid4().hex, title="The Brownstone Annual Benefit and Auction",
        start_time="2026-08-15 20:00:00", user_id=user_id,
    )
    assert second_id == first_id  # collapsed, not a new row
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"SELECT COUNT(*) FROM pending_events WHERE user_id = {'?' if isinstance(db, Database) else '%s'}",
            (user_id,),
        )
        assert cursor.fetchone()[0] == 1


def test_digest_control_identity_preserves_children_and_full_occurrence(db):
    user_id = _make_user(db)
    base = {'title': 'Soccer practice', 'date': '2026-09-17',
            'time': '4:00 PM', 'child': 'Jack', 'gmail_id': 'source-a'}
    first = db.persist_digest_control_row(user_id, 'event', base, 'control-one')
    repeat = db.persist_digest_control_row(user_id, 'event', base, 'unused')
    sibling = db.persist_digest_control_row(
        user_id, 'event', dict(base, child='Lucie'), 'control-two')
    later = db.persist_digest_control_row(
        user_id, 'event', dict(base, time='5:00 PM'), 'control-three')
    assert first['event_id'] == repeat['event_id'] == 'control-one'
    assert {first['event_id'], sibling['event_id'], later['event_id']} == {
        'control-one', 'control-two', 'control-three'}
    assert db.dismiss_event(user_id, first['event_id'])
    repeated = db.persist_digest_control_row(user_id, 'event', base, 'unused')
    assert repeated['dismissed_at']
    assert not db.get_pending_event(sibling['event_id'])['dismissed_at']


def test_digest_action_control_identity_does_not_use_fuzzy_matching(db):
    user_id = _make_user(db)
    db.add_action_item('old-action', 'Return medical permission form for camp', user_id,
                       deadline='2026-09-17', child_name='Jack')
    base = {'task': 'Return medical permission form', 'deadline': '2026-09-17',
            'child': 'Jack', 'gmail_id': 'source-a'}
    first = db.persist_digest_control_row(user_id, 'action', base, 'new-action')
    assert first['item_id'] == 'new-action'
    db.mark_action_done(first['item_id'])
    repeat = db.persist_digest_control_row(user_id, 'action', base, 'unused')
    assert repeat['item_id'] == first['item_id']
    assert repeat['done']
    assert not db.get_action_item('old-action')['done']


def test_add_pending_event_different_dates_not_deduped(db):
    user_id = _make_user(db)
    id_a = db.add_pending_event(
        event_id=uuid.uuid4().hex, title="Field Day",
        start_time="2026-08-15 10:00:00", user_id=user_id,
    )
    id_b = db.add_pending_event(
        event_id=uuid.uuid4().hex, title="Field Day",
        start_time="2026-09-01 10:00:00", user_id=user_id,
    )
    assert id_a != id_b


def test_add_pending_event_canonicalizes_registered_kid(db):
    """_canonicalize_for_write -> _resolve_to_existing_child tier 2
    (first-token match): a registered "Jack Smith" should absorb an
    incoming child_name of just "Jack"."""
    user_id = _make_user(db)
    child_id = uuid.uuid4().hex
    placeholder = '?' if isinstance(db, Database) else '%s'
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO children (id, user_id, name) VALUES ({placeholder}, {placeholder}, {placeholder})",
            (child_id, user_id, "Jack Smith"),
        )
    event_id = db.add_pending_event(
        event_id=uuid.uuid4().hex, title="Recital",
        start_time="2026-08-15 18:00:00", user_id=user_id, child_name="Jack",
    )
    event = db.get_pending_event(event_id)
    assert event['child_name'] == "Jack Smith"


def test_add_action_item_creates_row(db):
    user_id = _make_user(db)
    item_id = db.add_action_item(
        item_id=uuid.uuid4().hex, task="Sign permission slip", user_id=user_id,
        deadline="2026-08-01",
    )
    item = db.get_action_item(item_id)
    assert item is not None
    assert item['task'] == "Sign permission slip"


def test_add_action_item_stage1_dedup_same_email(db):
    """Stage 1 rescoped 2026-07-27: same source email + same NORMALIZED TASK
    dedupes (re-parse idempotency preserved); a DIFFERENT task from the same
    email is a real second item and must persist. The old key (email + type
    only) silently dropped every second task from one source — the founder's
    bake-sale note ("Monday - cupcakes / Tuesday - brownies") kept only the
    cupcakes, and multi-deadline school newsletters hit the same collapse."""
    user_id = _make_user(db)
    first_id = db.add_action_item(
        item_id=uuid.uuid4().hex, task="RSVP for field trip", user_id=user_id,
        source_email_id="msg_1", item_type="action",
    )
    # Same email, same task (re-parse) -> deduped to the first row.
    reparse_id = db.add_action_item(
        item_id=uuid.uuid4().hex, task="RSVP for field trip", user_id=user_id,
        source_email_id="msg_1", item_type="action",
    )
    assert reparse_id == first_id
    # Same email, DIFFERENT task -> its own row.
    second_id = db.add_action_item(
        item_id=uuid.uuid4().hex, task="Bring brownies for the bake sale",
        user_id=user_id, source_email_id="msg_1", item_type="action",
    )
    assert second_id != first_id


def test_add_action_item_stage2b_exact_twin_dedup(db):
    """Stage 2b: identical normalized task text, same deadline date,
    DIFFERENT source_email_id — still collapses (the reminder-email-spam
    case, five daily reminders each re-storing the same task verbatim)."""
    user_id = _make_user(db)
    first_id = db.add_action_item(
        item_id=uuid.uuid4().hex, task="Bring water shoes",
        user_id=user_id, deadline="2026-08-01", source_email_id="msg_a",
    )
    second_id = db.add_action_item(
        item_id=uuid.uuid4().hex, task="Bring water shoes",
        user_id=user_id, deadline="2026-08-01", source_email_id="msg_b",
    )
    assert second_id == first_id


def test_add_action_item_stage2c_amount_signature_dedup(db):
    """Stage 2c: same dollar amount + deadline date, totally different
    phrasing, no shared vocabulary — still collapses on the amount alone."""
    user_id = _make_user(db)
    first_id = db.add_action_item(
        item_id=uuid.uuid4().hex, task="Pay $35.00 (Extended Day)",
        user_id=user_id, deadline="2026-08-01", source_email_id="msg_a",
    )
    second_id = db.add_action_item(
        item_id=uuid.uuid4().hex, task="Pay upcoming amount of $35.00 for after-school",
        user_id=user_id, deadline="2026-08-01", source_email_id="msg_b",
    )
    assert second_id == first_id


def test_add_action_item_different_kids_not_merged(db):
    """The cross-kid guard: two DIFFERENT kids' same-amount same-day
    payments must NOT merge, even though Stage 2c's amount signature
    matches — kid-scope disjointness blocks it."""
    user_id = _make_user(db)
    first_id = db.add_action_item(
        item_id=uuid.uuid4().hex, task="Pay $35.00 Extended Day",
        user_id=user_id, deadline="2026-08-01", child_name="Aurora",
        source_email_id="msg_a",
    )
    second_id = db.add_action_item(
        item_id=uuid.uuid4().hex, task="Pay $35.00 Extended Day",
        user_id=user_id, deadline="2026-08-01", child_name="Anaya",
        source_email_id="msg_b",
    )
    assert second_id != first_id  # both kids keep their own row


def test_add_action_item_canonicalizes_registered_kid(db):
    user_id = _make_user(db)
    child_id = uuid.uuid4().hex
    placeholder = '?' if isinstance(db, Database) else '%s'
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO children (id, user_id, name) VALUES ({placeholder}, {placeholder}, {placeholder})",
            (child_id, user_id, "Lucie Fontaine"),
        )
    item_id = db.add_action_item(
        item_id=uuid.uuid4().hex, task="Sign form", user_id=user_id,
        child_name="Lucie",
    )
    item = db.get_action_item(item_id)
    assert item['child_name'] == "Lucie Fontaine"


# ============ children CRUD ============

def test_add_child_creates_row_with_json_fields(db):
    user_id = _make_user(db)
    child_id = db.add_child(
        user_id, name="Jack Smith", school="Ethical Culture",
        keywords=["Mrs. Lee", "Room 12"], allergies=["peanuts"],
    )
    children = db.get_user_children(user_id)
    assert len(children) == 1
    assert children[0]['id'] == child_id
    assert children[0]['keywords'] == ["Mrs. Lee", "Room 12"]
    assert children[0]['allergies'] == ["peanuts"]


def test_add_child_dedups_against_existing(db):
    """Write-time dedup via _resolve_to_existing_child — a second add_child
    call for a name that first-token-matches an existing registered kid
    returns the EXISTING id, doesn't create a second row."""
    user_id = _make_user(db)
    first_id = db.add_child(user_id, name="Jack Smith")
    second_id = db.add_child(user_id, name="Jack", school="Some Other School")
    assert second_id == first_id
    assert len(db.get_user_children(user_id)) == 1


def test_add_child_dismisses_matching_discovered_kid(db):
    user_id = _make_user(db)
    discovered_id = uuid.uuid4().hex
    placeholder = '?' if isinstance(db, Database) else '%s'
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO discovered_kids (id, user_id, name, status) "
            f"VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder})",
            (discovered_id, user_id, "Jack", "pending"),
        )
    db.add_child(user_id, name="Jack")
    row = _fetch_one_dict(db, 'discovered_kids', 'id', discovered_id)
    assert row['status'] == 'added'


def test_update_child_basic_fields(db):
    """Uses a school name with no entry in school_aliases's normalization
    table, so the assertion isn't coupled to that table's contents (which
    "Riverdale" -> "Riverdale Country School" would have been)."""
    user_id = _make_user(db)
    child_id = db.add_child(user_id, name="Lucie")
    db.update_child(child_id, school="Some Made Up School Name XYZ")
    children = db.get_user_children(user_id)
    assert children[0]['school'] == "Some Made Up School Name XYZ"


def test_update_child_stamps_grade_confirmed_only_on_real_change(db):
    user_id = _make_user(db)
    child_id = db.add_child(user_id, name="Jonah", grade=3)
    db.update_child(child_id, stamp_grade_confirmed=True, grade=3)  # no-op value
    row = _fetch_one_dict(db, 'children', 'id', child_id)
    assert row['grade_confirmed_at'] is None  # unchanged grade never stamps

    db.update_child(child_id, stamp_grade_confirmed=True, grade=4)  # real change
    row = _fetch_one_dict(db, 'children', 'id', child_id)
    assert row['grade_confirmed_at'] is not None


def test_delete_child(db):
    user_id = _make_user(db)
    child_id = db.add_child(user_id, name="Temporary Kid")
    db.delete_child(child_id)
    assert db.get_user_children(user_id) == []


# ============ kid_profiles ============

def test_update_and_get_kid_profile(db):
    user_id = _make_user(db)
    db.update_kid_profile(user_id, "Vivienne", school="PS 87", teacher="Ms. Chen")
    profile = db.get_kid_profile(user_id, "Vivienne")
    assert profile is not None
    assert profile['current_school'] == "PS 87"
    assert profile['current_teacher'] == "Ms. Chen"
    assert profile['current_activities'] == []


def test_update_kid_profile_merges_activities_not_replaces(db):
    user_id = _make_user(db)
    db.update_kid_profile(user_id, "Jack", activities=["soccer"])
    db.update_kid_profile(user_id, "Jack", activities=["piano"])
    profile = db.get_kid_profile(user_id, "Jack")
    assert set(profile['current_activities']) == {"soccer", "piano"}


def test_update_kid_profile_activity_dedup_case_insensitive(db):
    user_id = _make_user(db)
    db.update_kid_profile(user_id, "Jack", activities=["Soccer"])
    db.update_kid_profile(user_id, "Jack", activities=["soccer"])  # same, different case
    profile = db.get_kid_profile(user_id, "Jack")
    assert profile['current_activities'] == ["Soccer"]  # not duplicated


def test_update_kid_profile_canonicalizes_registered_kid(db):
    """Routes through _resolve_canonical_kid_name — a registered "Vivienne
    Davis" absorbs the parser's "Vivienne" extraction into one profile."""
    user_id = _make_user(db)
    db.add_child(user_id, name="Vivienne Davis")
    db.update_kid_profile(user_id, "Vivienne", school="PS 87")
    assert db.get_kid_profile(user_id, "Vivienne Davis") is not None
    assert db.get_kid_profile(user_id, "Vivienne") is None  # stored under canonical name only


def test_update_kid_profile_multikid_comma_fanout(db):
    user_id = _make_user(db)
    db.update_kid_profile(user_id, "Lucie,Jack", school="Riverdale")
    assert db.get_kid_profile(user_id, "Lucie")['current_school'] == "Riverdale"
    assert db.get_kid_profile(user_id, "Jack")['current_school'] == "Riverdale"


# ============ processed_emails (forget) ============

def test_forget_processed_email_ids_deletes_only_named_ids(db):
    user_id = _make_user(db)
    db.mark_email_processed("gmail-1", "Subject 1", "a@x.com", user_id=user_id)
    db.mark_email_processed("gmail-2", "Subject 2", "b@x.com", user_id=user_id)
    db.mark_email_processed("gmail-3", "Subject 3", "c@x.com", user_id=user_id)

    deleted = db.forget_processed_email_ids(user_id, ["gmail-1", "gmail-3", "not-there"])

    assert deleted == 2
    assert db.is_email_processed("gmail-1", user_id=user_id) is False
    assert db.is_email_processed("gmail-2", user_id=user_id) is True
    assert db.is_email_processed("gmail-3", user_id=user_id) is False


def test_forget_processed_email_ids_empty_input_is_noop(db):
    user_id = _make_user(db)
    db.mark_email_processed("gmail-1", "Subject 1", "a@x.com", user_id=user_id)
    assert db.forget_processed_email_ids(user_id, []) == 0
    assert db.forget_processed_email_ids(None, ["gmail-1"]) == 0
    assert db.is_email_processed("gmail-1", user_id=user_id) is True


# ============ digest_jobs ============

def test_create_complete_and_get_digest_job(db):
    user_id = _make_user(db)
    job_id = db.create_digest_job(user_id, trigger_source="manual")
    job = db.get_digest_job(job_id)
    assert job is not None
    assert job['status'] == 'running'
    assert job['trigger_source'] == 'manual'
    assert job['completed_at'] is None

    db.complete_digest_job(job_id, status='success')
    job = db.get_digest_job(job_id)
    assert job['status'] == 'success'
    assert job['completed_at'] is not None
    assert job['error'] is None


def test_complete_digest_job_records_error(db):
    user_id = _make_user(db)
    job_id = db.create_digest_job(user_id)
    db.complete_digest_job(job_id, status='failed', error="boom")
    job = db.get_digest_job(job_id)
    assert job['status'] == 'failed'
    assert job['error'] == "boom"


def _claimed_job(db_):
    """A running digest job holding a live briefing-build lease, built the
    way briefing_checkpoint_lifecycle does it."""
    from briefing_checkpoints import Checkpoints
    user_id = _make_user(db_)
    job_id = db_.create_digest_job(user_id, trigger_source="scheduled")
    store = Checkpoints(db_, enabled=True)
    claim = store.claim(user_id, "2026-10-01T11:00:00Z", "daily", 1, "worker-1")
    assert claim.acquired
    db_.attach_digest_job_checkpoint(job_id, claim.build_id, claim.lease_token)
    return user_id, job_id, claim


def _build_row(db_, build_id):
    return _fetch_one_dict(db_, 'briefing_builds', 'build_id', build_id)


def test_complete_digest_job_finishes_the_checkpoint_lease(db):
    """database.py releases the briefing-build lease when its job ends; the
    Postgres twin used to skip that and leave the build 'active' forever."""
    user_id, job_id, claim = _claimed_job(db)
    try:
        assert _build_row(db, claim.build_id)['status'] == 'active'
        db.complete_digest_job(job_id, status='success')
        build = _build_row(db, claim.build_id)
        assert build['status'] == 'completed'
        assert build['lease_token'] is None
        assert build['finished_at']
        assert db.get_digest_job(job_id)['status'] == 'success'
    finally:
        _fetch_delete_build(db, claim.build_id)


def test_complete_digest_job_failed_marks_the_build_failed(db):
    user_id, job_id, claim = _claimed_job(db)
    try:
        db.complete_digest_job(job_id, status='failed', error='boom')
        assert _build_row(db, claim.build_id)['status'] == 'failed'
    finally:
        _fetch_delete_build(db, claim.build_id)


def test_complete_digest_job_survives_a_lost_checkpoint_lease(db):
    """A lease that already expired or moved on must not stop the job from
    being marked complete (LeaseLostError is swallowed, as on SQLite)."""
    from briefing_checkpoints import Checkpoints
    user_id, job_id, claim = _claimed_job(db)
    try:
        Checkpoints(db, enabled=True).finish(
            claim.build_id, claim.lease_token, 'abandoned')
        db.complete_digest_job(job_id, status='success')
        job = db.get_digest_job(job_id)
        assert job['status'] == 'success'
        assert _build_row(db, claim.build_id)['status'] == 'abandoned'
    finally:
        _fetch_delete_build(db, claim.build_id)


def test_renew_digest_job_checkpoint_extends_the_live_lease(db):
    user_id, job_id, claim = _claimed_job(db)
    try:
        before = _build_row(db, claim.build_id)['lease_expires_at']
        assert db.renew_digest_job_checkpoint(job_id) is True
        after = _build_row(db, claim.build_id)['lease_expires_at']
        assert after > before   # renew uses the 4-hour lease, claim used 5 min
        db.complete_digest_job(job_id, status='success')
        # A finished job has no live lease to renew.
        assert db.renew_digest_job_checkpoint(job_id) is False
    finally:
        _fetch_delete_build(db, claim.build_id)


def test_renew_digest_job_checkpoint_without_a_lease_is_false(db):
    job_id = db.create_digest_job(_make_user(db))
    assert db.renew_digest_job_checkpoint(job_id) is False
    assert db.renew_digest_job_checkpoint('no-such-job') is False


def _fetch_delete_build(db_, build_id):
    placeholder = '?' if isinstance(db_, Database) else '%s'
    with db_._connection() as conn:
        conn.cursor().execute(
            f"DELETE FROM briefing_builds WHERE build_id = {placeholder}",
            (build_id,))


def test_get_latest_digest_job_returns_most_recent(db):
    user_id = _make_user(db)
    older = db.create_digest_job(user_id)
    _set_digest_job_created_at(
        db, older, datetime.now(timezone.utc) - timedelta(minutes=5))
    newer = db.create_digest_job(user_id)

    latest = db.get_latest_digest_job(user_id)
    assert latest['id'] == newer
    assert latest['id'] != older


def test_expire_stale_digest_jobs_success_check_guard(db):
    """Step 1: a digest_history row within the success-check window means
    the job actually completed — mark success, no retry, no alert."""
    user_id = _make_user(db)
    job_id = db.create_digest_job(user_id)
    created = datetime.now(timezone.utc) - timedelta(minutes=20)
    _set_digest_job_created_at(db, job_id, created)
    _insert_digest_history(db, user_id, created + timedelta(minutes=2))

    retries = db.expire_stale_digest_jobs(max_age_minutes=10)

    assert retries == []
    job = db.get_digest_job(job_id)
    assert job['status'] == 'success'
    assert 'Auto-resolved' in job['error']


def test_expire_stale_digest_jobs_auto_retry_once(db):
    """Step 2: no matching digest_history row, retry_count == 0 -> mark
    failed (deploy-orphan message), spawn exactly one retry entry."""
    user_id = _make_user(db)
    # established family: two letters weeks ago (a family inside their
    # first two letters gets FIRST_LETTERS_JOB_MINUTES; 2026-09-02)
    for _d in (30, 15):
        _insert_digest_history(db, user_id, datetime.now(timezone.utc) - timedelta(days=_d))
    job_id = db.create_digest_job(user_id, trigger_source="scheduled")
    _set_digest_job_created_at(
        db, job_id, datetime.now(timezone.utc) - timedelta(minutes=20))

    retries = db.expire_stale_digest_jobs(max_age_minutes=10)

    assert len(retries) == 1
    assert retries[0]['original_job_id'] == job_id
    assert retries[0]['user_id'] == user_id
    assert retries[0]['retry_count'] == 1
    job = db.get_digest_job(job_id)
    assert job['status'] == 'failed'
    assert 'auto-retry spawned' in job['error']
    assert 'Killed during deploy' not in job['error']


def _create_ready_freeze_hold(db, user_id, created_at, reasons=None,
                              html='<p>ready</p>'):
    reasons = reasons or (
        'first_letter_freeze|'
        + json.dumps({'release_at': (
            created_at + timedelta(hours=4)).isoformat()})
    )
    hold_id = db.create_held_digest(
        user_id, 'parent@example.com', reasons, html,
        subject='Ready letter', text_body='Ready letter',
        recipients=json.dumps(['parent@example.com']),
    )
    _set_held_digest_fields(db, hold_id, created_at=created_at)
    return hold_id


def _count_digest_history(db, user_id):
    placeholder = '?' if isinstance(db, Database) else '%s'
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f'SELECT COUNT(*) FROM digest_history WHERE user_id = {placeholder}',
            (user_id,),
        )
        return cursor.fetchone()[0]


def test_expire_stale_freeze_build_skips_retry_when_its_hold_is_ready(db):
    user_id = _make_user(db)
    for days_ago in (30, 15):
        _insert_digest_history(
            db, user_id,
            datetime.now(timezone.utc) - timedelta(days=days_ago),
        )
    job_id = db.create_digest_job(user_id, trigger_source='freeze_build')
    created = datetime.now(timezone.utc) - timedelta(minutes=120)
    _set_digest_job_created_at(db, job_id, created)
    hold_id = _create_ready_freeze_hold(
        db, user_id, created + timedelta(minutes=45))

    assert db.expire_stale_digest_jobs(max_age_minutes=10) == []

    job = db.get_digest_job(job_id)
    assert job['status'] == 'skipped'
    assert f'held_digests row {hold_id}' in job['error']
    assert 'ready for its scheduled release' in job['error']
    assert _count_digest_history(db, user_id) == 2


@pytest.mark.parametrize('invalid_hold', [
    'older',
    'ordinary',
    'malformed',
    'empty_envelope',
    'wrong_recipient',
    'naive_release_at',
    'future_day',
])
def test_expire_stale_freeze_build_ignores_unrelated_holds(db, invalid_hold):
    user_id = _make_user(db)
    for days_ago in (30, 15):
        _insert_digest_history(
            db, user_id,
            datetime.now(timezone.utc) - timedelta(days=days_ago),
        )
    job_id = db.create_digest_job(user_id, trigger_source='freeze_build')
    created = datetime.now(timezone.utc) - timedelta(minutes=120)
    _set_digest_job_created_at(db, job_id, created)
    if invalid_hold == 'older':
        hold_created = created - timedelta(minutes=1)
        reasons = None
    elif invalid_hold == 'ordinary':
        hold_created = created + timedelta(minutes=45)
        reasons = json.dumps(['manual_review'])
    elif invalid_hold in ('malformed', 'empty_envelope'):
        hold_created = created + timedelta(minutes=45)
        reasons = ('first_letter_freeze|not-json'
                   if invalid_hold == 'malformed' else None)
    elif invalid_hold == 'naive_release_at':
        hold_created = created + timedelta(minutes=45)
        reasons = ('first_letter_freeze|'
                   + json.dumps({'release_at': (
                       created + timedelta(hours=4)).replace(
                           tzinfo=None).isoformat()}))
    elif invalid_hold == 'future_day':
        hold_created = created + timedelta(minutes=45)
        reasons = ('first_letter_freeze|'
                   + json.dumps({'release_at': (
                       created + timedelta(hours=48)).isoformat()}))
    else:
        hold_created = created + timedelta(minutes=45)
        reasons = None
    html = '' if invalid_hold == 'empty_envelope' else '<p>ready</p>'
    hold_id = _create_ready_freeze_hold(
        db, user_id, hold_created, reasons=reasons, html=html)
    if invalid_hold == 'wrong_recipient':
        _set_held_digest_fields(
            db, hold_id, recipients=json.dumps(['other@example.com']))

    retries = db.expire_stale_digest_jobs(max_age_minutes=10)

    assert len(retries) == 1
    assert retries[0]['original_job_id'] == job_id
    assert db.get_digest_job(job_id)['status'] == 'failed'


def test_expire_stale_freeze_build_ready_hold_claim_is_one_shot(db):
    user_id = _make_user(db)
    for days_ago in (30, 15):
        _insert_digest_history(
            db, user_id,
            datetime.now(timezone.utc) - timedelta(days=days_ago),
        )
    job_id = db.create_digest_job(user_id, trigger_source='freeze_build')
    created = datetime.now(timezone.utc) - timedelta(minutes=120)
    _set_digest_job_created_at(db, job_id, created)
    _create_ready_freeze_hold(db, user_id, created + timedelta(minutes=45))

    assert db.expire_stale_digest_jobs(max_age_minutes=10) == []
    first = db.get_digest_job(job_id)
    assert db.expire_stale_digest_jobs(max_age_minutes=10) == []
    second = db.get_digest_job(job_id)

    assert first['status'] == second['status'] == 'skipped'
    assert first['completed_at'] == second['completed_at']


def test_ready_freeze_resolution_keeps_hold_status_in_atomic_claim():
    import inspect
    from database_pg import PostgresDatabase

    for implementation in (Database, PostgresDatabase):
        source = inspect.getsource(implementation.expire_stale_digest_jobs)
        assert 'EXISTS (SELECT 1 FROM held_digests' in source
        assert "WHERE id = ? AND status = 'held'" in source or (
            "WHERE id = %s AND status = 'held'" in source)


def test_expire_stale_digest_jobs_skips_retry_when_newer_job_running(db):
    """Becky 2026-08-31: a dead pre-restart row went stale while a live
    gather on the new box was still running. Retrying the dead one piled
    a second CampLinkReader onto the live one. Mark the dead row failed
    and do not spawn."""
    user_id = _make_user(db)
    # established family: two letters weeks ago (a family inside their
    # first two letters gets FIRST_LETTERS_JOB_MINUTES; 2026-09-02)
    for _d in (30, 15):
        _insert_digest_history(db, user_id, datetime.now(timezone.utc) - timedelta(days=_d))
    dead = db.create_digest_job(user_id, trigger_source="admin")
    live = db.create_digest_job(user_id, trigger_source="admin")
    _set_digest_job_created_at(
        db, dead, datetime.now(timezone.utc) - timedelta(minutes=20))
    _set_digest_job_created_at(
        db, live, datetime.now(timezone.utc) - timedelta(minutes=2))

    retries = db.expire_stale_digest_jobs(max_age_minutes=10)

    assert retries == []
    dead_row = db.get_digest_job(dead)
    live_row = db.get_digest_job(live)
    assert dead_row['status'] == 'failed'
    assert 'newer letter is already being written' in dead_row['error']
    assert live_row['status'] == 'running'
    assert db.has_running_digest_job(user_id) is True


def test_expire_stale_digest_jobs_two_stale_spawn_one_retry(db):
    """Two dead running rows for one family must not become two gathers."""
    user_id = _make_user(db)
    # established family: two letters weeks ago (a family inside their
    # first two letters gets FIRST_LETTERS_JOB_MINUTES; 2026-09-02)
    for _d in (30, 15):
        _insert_digest_history(db, user_id, datetime.now(timezone.utc) - timedelta(days=_d))
    older = db.create_digest_job(user_id, trigger_source="catch_up")
    newer = db.create_digest_job(user_id, trigger_source="catch_up")
    _set_digest_job_created_at(
        db, older, datetime.now(timezone.utc) - timedelta(minutes=25))
    _set_digest_job_created_at(
        db, newer, datetime.now(timezone.utc) - timedelta(minutes=20))

    retries = db.expire_stale_digest_jobs(max_age_minutes=10)

    assert len(retries) == 1
    assert retries[0]['original_job_id'] in (older, newer)
    older_row = db.get_digest_job(older)
    newer_row = db.get_digest_job(newer)
    assert older_row['status'] == 'failed'
    assert newer_row['status'] == 'failed'


def test_expire_stale_digest_jobs_stale_retry_does_not_block_original(db):
    """Original + dead retry, both stale. The retry is about to be given
    up, so it must not count as a live gather that blocks the original."""
    user_id = _make_user(db)
    # established family (first-letters families get longer patience)
    for _d in (30, 15):
        _insert_digest_history(db, user_id, datetime.now(timezone.utc) - timedelta(days=_d))
    original = db.create_digest_job(user_id, trigger_source="catch_up")
    retry = db.create_digest_job(
        user_id, trigger_source="catch_up", retry_count=1,
        parent_job_id=original)
    _set_digest_job_created_at(
        db, original, datetime.now(timezone.utc) - timedelta(minutes=25))
    _set_digest_job_created_at(
        db, retry, datetime.now(timezone.utc) - timedelta(minutes=20))

    retries = db.expire_stale_digest_jobs(max_age_minutes=10)

    assert len(retries) == 1
    assert retries[0]['original_job_id'] == original
    assert db.get_digest_job(original)['status'] == 'failed'
    assert db.get_digest_job(retry)['status'] == 'failed'


def test_expire_stale_digest_jobs_first_letters_retry_still_live(db):
    """A first-letters family's retry is left running until
    FIRST_LETTERS_JOB_MINUTES, so it still counts as a live gather and the
    long-dead original must not start a second one beside it."""
    user_id = _make_user(db)
    original = db.create_digest_job(user_id, trigger_source="catch_up")
    retry = db.create_digest_job(
        user_id, trigger_source="catch_up", retry_count=1,
        parent_job_id=original)
    _set_digest_job_created_at(
        db, original, datetime.now(timezone.utc) - timedelta(minutes=200))
    _set_digest_job_created_at(
        db, retry, datetime.now(timezone.utc) - timedelta(minutes=50))

    retries = db.expire_stale_digest_jobs(max_age_minutes=10)

    assert retries == []
    assert db.get_digest_job(retry)['status'] == 'running'


def test_has_running_digest_job_false_when_idle(db):
    user_id = _make_user(db)
    assert db.has_running_digest_job(user_id) is False
    jid = db.create_digest_job(user_id, trigger_source="scheduled")
    assert db.has_running_digest_job(user_id) is True
    with db._connection() as conn:
        ph = '?' if isinstance(db, Database) else '%s'
        conn.execute(
            f"UPDATE digest_jobs SET status = 'failed' WHERE id = {ph}",
            (jid,))
    assert db.has_running_digest_job(user_id) is False


def test_expire_stale_digest_jobs_give_up_and_alert(db):
    """Step 3: retry_count already >= 1 and still stuck -> mark failed
    with the give-up message, no further retry spawned for this job."""
    user_id = _make_user(db)
    # established family: two letters weeks ago (a family inside their
    # first two letters gets FIRST_LETTERS_JOB_MINUTES; 2026-09-02)
    for _d in (30, 15):
        _insert_digest_history(db, user_id, datetime.now(timezone.utc) - timedelta(days=_d))
    job_id = db.create_digest_job(user_id, trigger_source="scheduled", retry_count=1)
    _set_digest_job_created_at(
        db, job_id, datetime.now(timezone.utc) - timedelta(minutes=20))

    retries = db.expire_stale_digest_jobs(max_age_minutes=10)

    assert retries == []
    job = db.get_digest_job(job_id)
    assert job['status'] == 'failed'
    assert 'Timed out after retry' in job['error']


def test_expire_stale_digest_jobs_respects_slow_trigger_threshold(db):
    """A slow trigger (initial_scan) gets 90 minutes, not the default 10 —
    a May 1 / 120-day-floor backfill can outrun the old 30-minute bound.
    A job 20 minutes old shouldn't be touched yet."""
    user_id = _make_user(db)
    job_id = db.create_digest_job(user_id, trigger_source="initial_scan")
    _set_digest_job_created_at(
        db, job_id, datetime.now(timezone.utc) - timedelta(minutes=20))

    retries = db.expire_stale_digest_jobs(max_age_minutes=10)

    assert retries == []
    job = db.get_digest_job(job_id)
    assert job['status'] == 'running'  # not yet stale under the 90-min slow threshold


def test_expire_stale_digest_jobs_may1_scan_not_stale_at_45_min(db):
    """May 1 / 120-day-floor backfill can run past the old 30-minute bound."""
    user_id = _make_user(db)
    job_id = db.create_digest_job(user_id, trigger_source="initial_scan")
    _set_digest_job_created_at(
        db, job_id, datetime.now(timezone.utc) - timedelta(minutes=45))

    retries = db.expire_stale_digest_jobs(max_age_minutes=10)

    assert retries == []
    job = db.get_digest_job(job_id)
    assert job['status'] == 'running'


def test_expire_stale_digest_jobs_connect_attach_gets_slow_threshold(db):
    """Real prod bug, 2026-08-03: connect_attach runs the identical 30-day
    backfill + first-send pipeline as initial_scan but was missing from
    SLOW_TRIGGERS, so a legitimately-still-running 14-minute connect_attach
    job got retried as 'stuck' at the 10-minute default -- both the
    original and the spawned retry then completed and each sent a real
    digest, duplicating a brand-new user's first email. A job 20 minutes
    old must not be touched yet, same as initial_scan."""
    user_id = _make_user(db)
    job_id = db.create_digest_job(user_id, trigger_source="connect_attach")
    _set_digest_job_created_at(
        db, job_id, datetime.now(timezone.utc) - timedelta(minutes=20))

    retries = db.expire_stale_digest_jobs(max_age_minutes=10)

    assert retries == []
    job = db.get_digest_job(job_id)
    assert job['status'] == 'running'


def test_expire_stale_digest_jobs_onboarding_no_card_gets_slow_threshold(db):
    """Same class as the connect_attach case above (dn-principal review,
    2026-08-03): onboarding_no_card is the CARD_FREE_TRIAL_ENABLED path's
    _fire_first_digest_async call site, running the identical 30-day
    backfill + first-send pipeline. Also missing from SLOW_TRIGGERS -- would
    duplicate-send the moment that flag is flipped on. A job 20 minutes old
    must not be touched yet, same as initial_scan/connect_attach."""
    user_id = _make_user(db)
    job_id = db.create_digest_job(user_id, trigger_source="onboarding_no_card")
    _set_digest_job_created_at(
        db, job_id, datetime.now(timezone.utc) - timedelta(minutes=20))

    retries = db.expire_stale_digest_jobs(max_age_minutes=10)

    assert retries == []
    job = db.get_digest_job(job_id)
    assert job['status'] == 'running'


def test_get_latest_digest_job_does_not_expire_at_12_min(db):
    """Dashboard / catch-up call get_latest_digest_job, which expires
    stale jobs at the DEFAULT cutoff. A 2.0 brief at 12 minutes is still
    writing; marking it failed here would let catch-up start a second
    letter (jenna.p.wood 2026-08-24)."""
    from database import STALE_DIGEST_JOB_MINUTES
    user_id = _make_user(db)
    job_id = db.create_digest_job(user_id, trigger_source="scheduled")
    _set_digest_job_created_at(
        db, job_id, datetime.now(timezone.utc) - timedelta(minutes=12))

    latest = db.get_latest_digest_job(user_id)
    assert latest['id'] == job_id
    assert latest['status'] == 'running'
    assert STALE_DIGEST_JOB_MINUTES == 40


def test_get_latest_digest_job_expires_past_default_cutoff(db):
    """Once a daily job is older than STALE_DIGEST_JOB_MINUTES, a
    dashboard poll should still mark it failed (no retry spawn from
    this path — the watchdog sweep is the retry caller)."""
    user_id = _make_user(db)
    for _d in (30, 15):
        _insert_digest_history(db, user_id, datetime.now(timezone.utc) - timedelta(days=_d))
    job_id = db.create_digest_job(user_id, trigger_source="scheduled")
    _set_digest_job_created_at(
        db, job_id, datetime.now(timezone.utc) - timedelta(minutes=50))

    latest = db.get_latest_digest_job(user_id)
    assert latest['id'] == job_id
    assert latest['status'] == 'failed'


def test_expire_stale_digest_jobs_default_is_shared_constant(db):
    """SQLite and Postgres must share STALE_DIGEST_JOB_MINUTES as the
    default. A split between the two backends is the collision this wait
    exists to stop."""
    import inspect
    from database import STALE_DIGEST_JOB_MINUTES
    default = inspect.signature(
        type(db).expire_stale_digest_jobs
    ).parameters['max_age_minutes'].default
    assert default == STALE_DIGEST_JOB_MINUTES == 40


def test_count_paused_digest_jobs_today(db):
    user1 = _make_user(db)
    user2 = _make_user(db)
    job1 = db.create_digest_job(user1)
    db.complete_digest_job(job1, status='paused')
    job2 = db.create_digest_job(user2)
    db.complete_digest_job(job2, status='paused')
    # A non-paused job shouldn't count.
    job3 = db.create_digest_job(user1)
    db.complete_digest_job(job3, status='success')

    assert db.count_paused_digest_jobs_today() == 2


# ============ digest_history ============

def test_log_digest_and_get_user_digest_history(db):
    user_id = _make_user(db)
    db.log_digest(email_count=3, items_extracted=5, content="<html>digest</html>",
                   user_id=user_id, digest_state="today_populated",
                   resend_message_id="msg-1", subject="Your kids' week")

    history = db.get_user_digest_history(user_id, limit=10)
    assert len(history) == 1
    row = history[0]
    assert row['email_count'] == 3
    assert row['items_extracted'] == 5
    assert row['digest_content'] == "<html>digest</html>"
    assert row['digest_state'] == "today_populated"
    assert row['resend_message_id'] == "msg-1"
    assert row['subject'] == "Your kids' week"


def test_get_user_digest_history_respects_limit_and_order(db):
    """sent_at defaults to CURRENT_TIMESTAMP (second-granularity), so three
    log_digest calls back-to-back can tie on sent_at within one test run —
    controlling sent_at explicitly is what actually exercises ORDER BY,
    not just insertion order."""
    user_id = _make_user(db)
    now = datetime.now(timezone.utc)
    for i in range(3):
        _insert_digest_history(db, user_id, now - timedelta(minutes=3 - i),
                                subject=f"digest-{i}")
    history = db.get_user_digest_history(user_id, limit=2)
    assert len(history) == 2
    # Most recent sent_at first.
    assert history[0]['subject'] == "digest-2"
    assert history[1]['subject'] == "digest-1"


def test_get_recent_digest_subjects_window(db):
    user_id = _make_user(db)
    now = datetime.now(timezone.utc)
    _insert_digest_history(db, user_id, now - timedelta(days=1), subject="Recent subject")
    _insert_digest_history(db, user_id, now - timedelta(days=10), subject="Old subject")
    _insert_digest_history(db, user_id, now - timedelta(days=2), subject=None)

    subjects = db.get_recent_digest_subjects(user_id, days=7)

    assert subjects == ["Recent subject"]


def test_get_recent_digest_subjects_no_user_id_returns_empty(db):
    assert db.get_recent_digest_subjects(None) == []


# ============ child_history ============

def test_save_history_items_creates_rows_per_type(db):
    user_id = _make_user(db)
    parsed = {
        'events': [{'child': 'Jack', 'title': 'Field Day', 'description': 'bring hat',
                    'date': '2026-08-01', 'gmail_id': 'g1'}],
        'action_items': [{'child': 'Jack', 'task': 'Sign form', 'details': '',
                           'deadline': '2026-08-02', 'gmail_id': 'g2'}],
        'schedule_changes': [{'child': 'Jack', 'change': 'Early dismissal',
                               'new_time': '1pm', 'date': '2026-08-03', 'gmail_id': 'g3'}],
        'items_to_bring': [{'child': 'Jack', 'item': 'Water bottle',
                             'date_needed': '2026-08-04', 'gmail_id': 'g4'}],
    }
    db.save_history_items(user_id, parsed)
    history = db.get_child_history(user_id, child_name="Jack")
    by_type = {h['item_type']: h for h in history}
    assert set(by_type) == {'event', 'action', 'change', 'bring'}
    assert by_type['event']['memory_type'] == 'durable'
    assert by_type['action']['memory_type'] == 'transactional'
    assert by_type['change']['detail'] == "New time: 1pm"


def test_save_history_items_exact_dedup_same_source_email(db):
    user_id = _make_user(db)
    parsed = {'events': [{'child': 'Jack', 'title': 'Field Day', 'date': '2026-08-01',
                          'gmail_id': 'same-email'}]}
    db.save_history_items(user_id, parsed)
    db.save_history_items(user_id, parsed)  # re-run of the same digest
    history = db.get_child_history(user_id, child_name="Jack")
    assert len(history) == 1


def test_save_history_items_fuzzy_dedup_similar_title_same_date(db):
    user_id = _make_user(db)
    db.save_history_items(user_id, {'events': [
        {'child': 'Jack', 'title': 'Field Day 2026', 'date': '2026-08-01', 'gmail_id': 'a'}]})
    db.save_history_items(user_id, {'events': [
        {'child': 'Jack', 'title': 'Field Day', 'date': '2026-08-01', 'gmail_id': 'b'}]})
    history = db.get_child_history(user_id, child_name="Jack")
    assert len(history) == 1  # similar title + same date collapses


def test_save_history_items_multikid_fanout(db):
    """No source_email_id on purpose: the write-path's exact-dedup guard
    (user_id, source_email_id, title) is NOT scoped by child_name, so two
    fan-out clones sharing one gmail_id would have the second silently
    skipped as an 'already saved' twin of the first — a real, pre-existing
    quirk of database.py, not something this test is trying to fix.
    Leaving source_email_id blank isolates the fan-out expansion itself
    from that unrelated guard."""
    user_id = _make_user(db)
    db.save_history_items(user_id, {'events': [
        {'child': 'Lucie,Jack', 'title': 'Sibling Day', 'date': '2026-08-01'}]})
    assert len(db.get_child_history(user_id, child_name="Lucie")) == 1
    assert len(db.get_child_history(user_id, child_name="Jack")) == 1


def test_save_history_items_skips_marketing_sender(db):
    user_id = _make_user(db)
    db.save_history_items(user_id, {'events': [
        {'child': 'Jack', 'title': 'Big Sale', 'date': '2026-08-01', 'gmail_id': 'a',
         'source_sender': 'deals@mg.chuckecheese.com'}]})
    assert db.get_child_history(user_id, child_name="Jack") == []


def test_save_history_items_skips_far_future_action(db):
    user_id = _make_user(db)
    db.save_history_items(user_id, {'action_items': [
        {'child': 'Jack', 'task': 'Sign form', 'deadline': '2030-01-01', 'gmail_id': 'a'}]})
    assert db.get_child_history(user_id, child_name="Jack") == []


def test_get_child_history_excludes_undated_actions(db):
    user_id = _make_user(db)
    _insert_child_history_row(db, user_id, item_type='action', title="Undated to-do",
                               item_date='')
    _insert_child_history_row(db, user_id, item_type='action', title="Dated to-do",
                               item_date='2026-08-01')
    history = db.get_child_history(user_id, exclude_undated_actions=True)
    titles = {h['title'] for h in history}
    assert titles == {"Dated to-do"}


def test_get_child_history_search_matches_title_and_detail(db):
    user_id = _make_user(db)
    _insert_child_history_row(db, user_id, title="Field Day", detail="bring a hat")
    _insert_child_history_row(db, user_id, title="Something Else", detail="unrelated")
    results = db.get_child_history(user_id, search="hat")
    assert len(results) == 1
    assert results[0]['title'] == "Field Day"


def test_dedupe_child_history_dry_run_then_execute(db):
    user_id = _make_user(db)
    _insert_child_history_row(db, user_id, title="Field Day", source_email_id="same-email",
                               created_at=datetime(2026, 1, 1))
    _insert_child_history_row(db, user_id, title="Field Day", source_email_id="same-email",
                               created_at=datetime(2026, 1, 2))

    dry = db.dedupe_child_history(user_id=user_id, execute=False)
    assert dry['duplicate_rows_found'] == 1
    assert dry['rows_deleted'] == 0
    assert len(db.get_child_history(user_id)) == 2  # dry run touched nothing

    result = db.dedupe_child_history(user_id=user_id, execute=True)
    assert result['rows_deleted'] == 1
    assert len(db.get_child_history(user_id)) == 1


def test_hygiene_child_history_cross_kid_family_twin(db):
    user_id = _make_user(db)
    _insert_child_history_row(db, user_id, child_name="Family", title="Field Day",
                               item_date="2026-08-01", source_email_id="same-email")
    _insert_child_history_row(db, user_id, child_name="Jack", title="Field Day",
                               item_date="2026-08-01", source_email_id="same-email")
    result = db.hygiene_child_history(user_id=user_id, execute=True)
    assert result['cross_kid_family_twin']['count'] == 1
    remaining = db.get_child_history(user_id)
    assert len(remaining) == 1
    assert remaining[0]['child_name'] == "Jack"


def test_hygiene_child_history_far_future_action(db):
    user_id = _make_user(db)
    _insert_child_history_row(db, user_id, item_type='action', title="Far future to-do",
                               item_date="2030-01-01")
    result = db.hygiene_child_history(user_id=user_id, execute=True)
    assert result['far_future_action']['count'] == 1
    assert db.get_child_history(user_id) == []


def test_get_history_stats(db):
    user_id = _make_user(db)
    _insert_child_history_row(db, user_id, child_name="Jack", item_type='event', title="A")
    _insert_child_history_row(db, user_id, child_name="Jack", item_type='action',
                               title="B", item_date="2026-08-01")
    _insert_child_history_row(db, user_id, child_name="Lucie", item_type='event', title="C")

    stats = db.get_history_stats(user_id)
    assert stats['total'] == 3
    assert stats['by_child']['Jack'] == 2
    assert stats['by_child']['Lucie'] == 1
    assert stats['by_type']['event'] == 2
    assert stats['by_type']['action'] == 1


# ============ held_digests ============

def test_create_and_get_held_digest(db):
    user_id = _make_user(db)
    hold_id = db.create_held_digest(user_id, "parent@example.com", reasons="[\"major\"]",
                                     html="<html>digest</html>", subject="Your week")
    hold = db.get_held_digest(hold_id)
    assert hold is not None
    assert hold['user_email'] == "parent@example.com"
    assert hold['html'] == "<html>digest</html>"
    assert hold['status'] == 'held'


def test_get_open_hold_for_user_returns_newest_held(db):
    user_id = _make_user(db)
    older = db.create_held_digest(user_id, "p@x.com", reasons="[]", html="a")
    db.update_held_digest_status(older, 'released')
    newer = db.create_held_digest(user_id, "p@x.com", reasons="[]", html="b")

    open_hold = db.get_open_hold_for_user(user_id)
    assert open_hold is not None
    assert open_hold['id'] == newer


def test_get_open_hold_for_user_none_when_nothing_held(db):
    user_id = _make_user(db)
    assert db.get_open_hold_for_user(user_id) is None


def test_releasing_transport_row_is_active_but_not_an_open_safety_hold(db):
    user_id = _make_user(db)
    hold_id = db.create_held_digest(
        user_id, "p@x.com",
        reasons='advance_snapshot|{"release_at":"later"}', html="a")
    assert db.transition_held_digest_status(
        hold_id, 'held', 'releasing') is True

    assert db.get_open_hold_for_user(user_id) is None
    active = db.get_active_hold_for_user(user_id)
    assert active['id'] == hold_id
    assert active['status'] == 'releasing'


def test_partial_transport_row_stays_active_until_every_release_closes(db):
    user_id = _make_user(db)
    hold_id = db.create_held_digest(
        user_id, "p@x.com",
        reasons='advance_snapshot|{"release_at":"later"}', html="a")
    assert db.transition_held_digest_status(
        hold_id, 'held', 'released_partial') is True

    active = db.get_active_hold_for_user(user_id)

    assert active['id'] == hold_id
    assert active['status'] == 'released_partial'


def test_newer_safety_hold_cannot_hide_an_active_timed_snapshot(db):
    user_id = _make_user(db)
    timed_id = db.create_held_digest(
        user_id, "p@x.com",
        reasons='advance_snapshot|{"release_at":"later"}', html="timed")
    db.create_held_digest(
        user_id, "p@x.com", reasons='["major"]', html="safety")

    active = db.get_active_hold_for_user(user_id)

    assert active['id'] == timed_id
    assert active['reasons'].startswith('advance_snapshot|')


def test_advance_snapshot_is_never_an_open_safety_gate_hold(db):
    user_id = _make_user(db)
    db.create_held_digest(
        user_id, "p@x.com",
        reasons='advance_snapshot|{"release_at":"later"}', html="a")

    assert db.get_open_safety_hold_for_user(user_id) is None


def test_replace_held_digest_keeps_one_matching_snapshot(db):
    user_id = _make_user(db)
    old = db.create_held_digest(
        user_id, "p@x.com",
        reasons='first_letter_freeze|{"release_at":"later"}',
        html="old")
    unrelated = db.create_held_digest(
        user_id, "p@x.com", reasons='["major"]', html="safety")

    new = db.replace_held_digest(
        user_id, "p@x.com",
        reasons='advance_snapshot|{"release_at":"later"}',
        html="new", subject="New", text_body="new text",
        recipients='["p@x.com"]',
        replace_reason_prefixes=(
            'first_letter_freeze', 'advance_snapshot'))

    assert db.get_held_digest(old)['status'] == 'superseded'
    assert db.get_held_digest(new)['status'] == 'held'
    assert db.get_held_digest(new)['html'] == 'new'
    assert db.get_held_digest(unrelated)['status'] == 'held'

    newest = db.replace_held_digest(
        user_id, "p@x.com",
        reasons='advance_snapshot|{"release_at":"later"}',
        html="newest",
        replace_reason_prefixes=(
            'first_letter_freeze', 'advance_snapshot'))
    assert db.get_held_digest(new)['status'] == 'superseded'
    assert db.get_held_digest(newest)['status'] == 'held'
    matching = [
        row for row in db.list_held_digests(status='held', limit=20)
        if row['user_id'] == user_id and (
            row['reasons'].startswith('first_letter_freeze')
            or row['reasons'].startswith('advance_snapshot'))
    ]
    assert [row['id'] for row in matching] == [newest]


def test_list_held_digests_excludes_throttle_markers_by_default(db):
    user_id = _make_user(db)
    db.create_held_digest(user_id, "p@x.com", reasons="[]", html="a", status='held')
    db.record_gate_alert(user_id, "p@x.com", reasons="[]")
    db.record_pause_alert()

    listing = db.list_held_digests()
    statuses = {row['status'] for row in listing}
    assert 'held' in statuses
    assert 'alerted' not in statuses
    assert 'pause_alert' not in statuses

    only_alerted = db.list_held_digests(status='alerted')
    assert all(row['status'] == 'alerted' for row in only_alerted)
    assert len(only_alerted) == 1


def test_update_held_digest_status_stamps_released_at_only_for_release_statuses(db):
    user_id = _make_user(db)
    hold_id = db.create_held_digest(user_id, "p@x.com", reasons="[]", html="a")

    db.update_held_digest_status(hold_id, 'held')  # non-release status
    hold = db.get_held_digest(hold_id)
    assert hold['released_at'] is None

    db.update_held_digest_status(hold_id, 'released')
    hold = db.get_held_digest(hold_id)
    assert hold['status'] == 'released'
    assert hold['released_at'] is not None


def test_held_digest_release_claim_is_compare_and_swap(db):
    user_id = _make_user(db)
    hold_id = db.create_held_digest(
        user_id, "p@x.com", reasons="[]", html="a")

    assert db.transition_held_digest_status(
        hold_id, 'held', 'releasing') is True
    assert db.transition_held_digest_status(
        hold_id, 'held', 'releasing') is False
    claimed = db.get_held_digest(hold_id)
    assert claimed['status'] == 'releasing'
    assert claimed['release_claimed_at'] is not None

    assert db.transition_held_digest_status(
        hold_id, 'releasing', 'released') is True
    released = db.get_held_digest(hold_id)
    assert released['status'] == 'released'
    assert released['released_at'] is not None


def test_stale_release_claim_can_retry_with_the_same_snapshot(db):
    user_id = _make_user(db)
    hold_id = db.create_held_digest(
        user_id, "p@x.com", reasons="[]", html="a")
    assert db.transition_held_digest_status(
        hold_id, 'held', 'releasing') is True
    _set_held_digest_fields(
        db, hold_id,
        release_claimed_at=datetime.now(timezone.utc) - timedelta(minutes=20))

    assert db.requeue_stale_held_digest_releases(minutes=10) == 1
    retriable = db.get_held_digest(hold_id)
    assert retriable['status'] == 'held'
    assert retriable['release_claimed_at'] is None


def test_stale_first_claim_with_primary_sent_recovers_as_partial(db):
    user_id = _make_user(db, email='primary@example.com')
    hold_id = db.create_held_digest(
        user_id, 'primary@example.com', reasons='advance_snapshot|{}',
        html='a', recipients=json.dumps([
            'primary@example.com', 'co@example.com']))
    state = {
        'version': 1,
        'primary': 'primary@example.com',
        'order': ['primary@example.com', 'co@example.com'],
        'history_written': False,
        'recipients': {
            'primary@example.com': {
                'address': 'primary@example.com', 'status': 'sent',
            },
            'co@example.com': {
                'address': 'co@example.com', 'status': 'pending',
            },
        },
    }
    assert db.update_held_digest_delivery_state(hold_id, state) is True
    assert db.transition_held_digest_status(
        hold_id, 'held', 'releasing') is True
    _set_held_digest_fields(
        db, hold_id,
        release_claimed_at=(
            datetime.now(timezone.utc) - timedelta(minutes=45)))

    assert db.requeue_stale_held_digest_releases(minutes=40) == 1
    recovered = db.get_held_digest(hold_id)
    assert recovered['status'] == 'released_partial'
    assert recovered['release_claimed_at'] is None


def test_stale_first_claim_with_only_coparent_sent_recovers_as_held(db):
    user_id = _make_user(db, email='primary@example.com')
    hold_id = db.create_held_digest(
        user_id, 'primary@example.com', reasons='advance_snapshot|{}',
        html='a', recipients=json.dumps([
            'primary@example.com', 'co@example.com']))
    state = {
        'version': 1,
        'primary': 'primary@example.com',
        'order': ['primary@example.com', 'co@example.com'],
        'history_written': False,
        'recipients': {
            'primary@example.com': {
                'address': 'primary@example.com', 'status': 'failed',
            },
            'co@example.com': {
                'address': 'co@example.com', 'status': 'sent',
            },
        },
    }
    assert db.update_held_digest_delivery_state(hold_id, state) is True
    assert db.transition_held_digest_status(
        hold_id, 'held', 'releasing') is True
    _set_held_digest_fields(
        db, hold_id,
        release_claimed_at=(
            datetime.now(timezone.utc) - timedelta(minutes=45)))

    assert db.requeue_stale_held_digest_releases(minutes=40) == 1
    recovered = db.get_held_digest(hold_id)
    assert recovered['status'] == 'held'
    assert recovered['release_claimed_at'] is None


def test_partial_recipient_progress_is_durable_and_recovers_to_partial(db):
    user_id = _make_user(db)
    hold_id = db.create_held_digest(
        user_id, "p@x.com", reasons="advance_snapshot|{}", html="a")
    state = {
        'primary': 'p@x.com', 'history_written': True,
        'recipients': {
            'p@x.com': {'address': 'p@x.com', 'status': 'sent'},
            'co@x.com': {'address': 'co@x.com', 'status': 'failed'},
        },
    }
    assert db.update_held_digest_delivery_state(hold_id, state) is True
    assert json.loads(
        db.get_held_digest(hold_id)['delivery_state'])['primary'] == 'p@x.com'
    assert db.transition_held_digest_status(
        hold_id, 'held', 'released_partial') is True
    assert db.transition_held_digest_status(
        hold_id, 'released_partial', 'releasing_partial') is True
    _set_held_digest_fields(
        db, hold_id,
        release_claimed_at=(
            datetime.now(timezone.utc) - timedelta(minutes=45)))

    assert db.requeue_stale_held_digest_releases(minutes=40) == 1
    assert db.get_held_digest(hold_id)['status'] == 'released_partial'


def test_held_digest_history_write_is_transactionally_idempotent(db):
    user_id = _make_user(db)
    hold_id = db.create_held_digest(
        user_id, "p@x.com",
        reasons='advance_snapshot|{}', html="<p>exact</p>")

    first = db.log_held_digest_once(
        hold_id, user_id=user_id, email_count=4, items_extracted=3,
        content='<p>exact</p>', digest_state='today_populated',
        subject='Exact')
    second = db.log_held_digest_once(
        hold_id, user_id=user_id, email_count=4, items_extracted=3,
        content='<p>exact</p>', digest_state='today_populated',
        subject='Exact')

    assert first == second
    assert db.get_held_digest(hold_id)['digest_history_id'] == first
    with db._connection() as conn:
        cursor = conn.cursor()
        placeholder = '?' if isinstance(db, Database) else '%s'
        cursor.execute(
            f'SELECT COUNT(*) FROM digest_history WHERE user_id = {placeholder}',
            (user_id,))
        assert cursor.fetchone()[0] == 1


def test_mark_hold_rerun_attempted(db):
    user_id = _make_user(db)
    hold_id = db.create_held_digest(user_id, "p@x.com", reasons="[]", html="a")
    assert db.mark_hold_rerun_attempted(hold_id, commit="abc123") is True
    hold = db.get_held_digest(hold_id)
    assert hold['rerun_attempted_at'] is not None
    assert hold['rerun_attempted_commit'] == "abc123"


def test_mark_hold_reminder_sent_is_idempotent(db):
    user_id = _make_user(db)
    hold_id = db.create_held_digest(user_id, "p@x.com", reasons="[]", html="a")
    assert db.mark_hold_reminder_sent(hold_id) is True
    # Second call: reminder_sent_at is already set, so the WHERE guard
    # means this claims nothing.
    assert db.mark_hold_reminder_sent(hold_id) is False


def test_get_holds_needing_resolved_followup(db):
    user_id = _make_user(db)
    hold_id = db.create_held_digest(user_id, "p@x.com", reasons="[]", html="a")
    db.update_held_digest_status(hold_id, 'released')
    now = datetime.now(timezone.utc)
    _set_held_digest_fields(
        db, hold_id,
        reminder_sent_at=now - timedelta(minutes=10),
        released_at=now - timedelta(minutes=5),  # released 5 min after reminder
    )

    followups = db.get_holds_needing_resolved_followup(within_minutes=30)
    assert len(followups) == 1
    assert followups[0]['id'] == hold_id


def test_get_holds_needing_resolved_followup_excludes_already_sent(db):
    user_id = _make_user(db)
    hold_id = db.create_held_digest(user_id, "p@x.com", reasons="[]", html="a")
    db.update_held_digest_status(hold_id, 'released')
    now = datetime.now(timezone.utc)
    _set_held_digest_fields(
        db, hold_id,
        reminder_sent_at=now - timedelta(minutes=10),
        released_at=now - timedelta(minutes=5),
    )
    db.mark_hold_resolved_followup_sent(hold_id)

    followups = db.get_holds_needing_resolved_followup(within_minutes=30)
    assert followups == []


def test_mark_hold_resolved_followup_sent_is_idempotent(db):
    user_id = _make_user(db)
    hold_id = db.create_held_digest(user_id, "p@x.com", reasons="[]", html="a")
    assert db.mark_hold_resolved_followup_sent(hold_id) is True
    assert db.mark_hold_resolved_followup_sent(hold_id) is False


def test_get_stale_holds_age_and_html_bytes(db):
    user_id = _make_user(db)
    hold_id = db.create_held_digest(user_id, "p@x.com", reasons="[]", html="hello")
    _set_held_digest_fields(
        db, hold_id, created_at=datetime.now(timezone.utc) - timedelta(hours=5))

    stale = db.get_stale_holds(min_age_hours=2)
    assert len(stale) == 1
    assert stale[0]['id'] == hold_id
    assert stale[0]['html_bytes'] == 5
    assert stale[0]['age_hours'] >= 4.9


def test_get_stale_holds_excludes_recent(db):
    user_id = _make_user(db)
    db.create_held_digest(user_id, "p@x.com", reasons="[]", html="hello")
    assert db.get_stale_holds(min_age_hours=2) == []


def test_update_held_digest_reasons(db):
    user_id = _make_user(db)
    hold_id = db.create_held_digest(user_id, "p@x.com", reasons="[\"first\"]", html="a")
    db.update_held_digest_reasons(hold_id, "[\"second\", \"third\"]")
    hold = db.get_held_digest(hold_id)
    assert hold['reasons'] == "[\"second\", \"third\"]"


def test_gate_alert_throttle(db):
    user_id = _make_user(db)
    assert db.gate_alert_sent_today(user_id) is False
    db.record_gate_alert(user_id, "p@x.com", reasons="[\"major\"]")
    assert db.gate_alert_sent_today(user_id) is True
    # A different user isn't affected by another user's throttle marker.
    other_user = _make_user(db)
    assert db.gate_alert_sent_today(other_user) is False


def test_pause_alert_throttle(db):
    assert db.pause_alert_sent_today() is False
    db.record_pause_alert()
    assert db.pause_alert_sent_today() is True


def test_contract_alert_throttle_and_suppressed_count(db):
    """created_at values are set explicitly, anchored to NOON UTC today
    rather than derived from live wall-clock 'now', for two independent
    reasons: (1) SQLite's CURRENT_TIMESTAMP has only second-granularity, so
    rapid inserts within one test can tie and make the >= last_at boundary
    check flaky (the same class of issue the digest_history ordering test
    hit earlier); (2) subtracting minutes from live 'now' risks crossing a
    real UTC midnight boundary if the test happens to run close to one,
    which would break contract_alert_sent_today's date(created_at) =
    date('now') check for a reason having nothing to do with the code
    under test. Noon UTC keeps every timestamp in this test safely on the
    same calendar day regardless of when it actually runs."""
    assert db.contract_alert_sent_today() is False
    assert db.count_contract_alerts_suppressed_since_last() == 0

    anchor = datetime.now(timezone.utc).replace(
        hour=12, minute=0, second=0, microsecond=0)
    s1 = db.record_contract_alert_suppressed("first violation")
    _set_held_digest_fields(db, s1, created_at=anchor - timedelta(minutes=10))
    s2 = db.record_contract_alert_suppressed("second violation")
    _set_held_digest_fields(db, s2, created_at=anchor - timedelta(minutes=9))
    assert db.count_contract_alerts_suppressed_since_last() == 2

    sent_id = db.record_contract_alert("alert sent")
    _set_held_digest_fields(db, sent_id, created_at=anchor - timedelta(minutes=5))
    assert db.contract_alert_sent_today() is True
    # Suppressed count resets relative to the just-sent alert.
    assert db.count_contract_alerts_suppressed_since_last() == 0

    s3 = db.record_contract_alert_suppressed("third violation, after the sent alert")
    _set_held_digest_fields(db, s3, created_at=anchor - timedelta(minutes=1))
    assert db.count_contract_alerts_suppressed_since_last() == 1


# ============ affordance_clicks ============

def test_record_and_count_affordance_clicks(db):
    user_id = _make_user(db)
    db.record_affordance_click(user_id, "event", "e1", "edit")
    db.record_affordance_click(user_id, "event", "e1", "edit")
    db.record_affordance_click(user_id, "action", "a1", "dismiss")
    db.record_affordance_click(user_id, "event", "e1", "see_email")  # not counted

    counts = db.get_affordance_click_counts(user_id)
    assert counts == {'edit': 2, 'dismiss': 1}


def test_get_affordance_click_counts_no_user_id(db):
    assert db.get_affordance_click_counts(None) == {'edit': 0, 'dismiss': 0}


def test_get_affordance_click_rates(db):
    user_id = _make_user(db)
    db.log_digest(email_count=1, items_extracted=1, content="x", user_id=user_id)
    db.record_affordance_click(user_id, "event", "e1", "dismiss", source='digest')
    db.record_affordance_click(user_id, "event", "e2", "dismiss", source='digest')
    db.record_affordance_click(user_id, "action", "a1", "edit", source='digest')
    # Different source — excluded from the digest-scoped aggregate.
    db.record_affordance_click(user_id, "action", "a1", "edit", source='dashboard')

    rates = db.get_affordance_click_rates(days_back=7)
    assert rates['total_sent'] == 1
    assert rates['total_clicks'] == 3
    assert rates['unique_clickers'] == 1
    by_key = {row['affordance']: row for row in rates['by_affordance']}
    assert by_key['dismiss']['clicks'] == 2
    assert by_key['edit']['clicks'] == 1


def test_get_per_user_engagement(db):
    user_id = _make_user(db)
    db.log_digest(email_count=1, items_extracted=1, content="x", user_id=user_id)
    db.record_affordance_click(user_id, "event", "e1", "edit", source='digest')
    db.record_affordance_click(user_id, "event", "e1", "add_to_calendar", source='digest')

    rows = db.get_per_user_engagement(days_back=7, limit=200)
    row = next(r for r in rows if r['user_id'] == user_id)
    assert row['sent'] == 1
    assert row['edit_clicks'] == 1
    assert row['calendar_clicks'] == 1
    assert row['total_clicks'] == 2


# ============ item_assignments ============

def test_set_and_get_item_assignment(db):
    user_id = _make_user(db)
    parent_id = _insert_digest_parent(db, user_id, display_name="Co-parent Sam")

    assert db.set_item_assignment(user_id, "event", "e1", parent_id) is True
    assignment = db.get_item_assignment(user_id, "event", "e1")
    assert assignment is not None
    assert assignment['display_name'] == "Co-parent Sam"
    assert assignment['parent_id'] == parent_id


def test_set_item_assignment_reassign_upserts(db):
    user_id = _make_user(db)
    p1 = _insert_digest_parent(db, user_id, display_name="Parent One")
    p2 = _insert_digest_parent(db, user_id, display_name="Parent Two")

    db.set_item_assignment(user_id, "event", "e1", p1)
    db.set_item_assignment(user_id, "event", "e1", p2)  # reassign

    assignment = db.get_item_assignment(user_id, "event", "e1")
    assert assignment['parent_id'] == p2


def test_set_item_assignment_none_unassigns(db):
    user_id = _make_user(db)
    parent_id = _insert_digest_parent(db, user_id)
    db.set_item_assignment(user_id, "event", "e1", parent_id)
    db.set_item_assignment(user_id, "event", "e1", None)
    assert db.get_item_assignment(user_id, "event", "e1") is None


def test_set_item_assignment_rejects_bad_item_kind(db):
    user_id = _make_user(db)
    parent_id = _insert_digest_parent(db, user_id)
    assert db.set_item_assignment(user_id, "bogus", "e1", parent_id) is False


def test_get_assignments_for_items_batch(db):
    user_id = _make_user(db)
    parent_id = _insert_digest_parent(db, user_id, display_name="Co-parent")
    db.set_item_assignment(user_id, "event", "e1", parent_id)
    db.set_item_assignment(user_id, "action", "a1", parent_id)

    result = db.get_assignments_for_items(
        user_id, [("e1", "event"), ("a1", "action"), ("e2", "event")])
    assert set(result.keys()) == {("e1", "event"), ("a1", "action")}
    assert result[("e1", "event")]['display_name'] == "Co-parent"


def test_get_assignments_for_items_empty_input(db):
    user_id = _make_user(db)
    assert db.get_assignments_for_items(user_id, []) == {}


# ============ dismiss_signals ============

def test_log_dismiss_signal_and_count_recent(db):
    user_id = _make_user(db)
    db.log_dismiss_signal(user_id, "event", "e1", sender_domain="chuckecheese.com")
    db.log_dismiss_signal(user_id, "event", "e2", sender_domain="ChuckECheese.com")
    # Re-dismiss of the same item shouldn't double-count (DISTINCT item_id).
    db.log_dismiss_signal(user_id, "event", "e1", sender_domain="chuckecheese.com")

    count = db.count_recent_dismisses_for_sender_domain(user_id, "chuckecheese.com", days=30)
    assert count == 2


def test_count_recent_dismisses_excludes_old(db):
    user_id = _make_user(db)
    placeholder = '?' if isinstance(db, Database) else '%s'
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO dismiss_signals (user_id, item_kind, item_id, "
            f"sender_domain, dismissed_at) VALUES "
            f"({placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder})",
            (user_id, "event", "e1", "old-sender.com",
             datetime.now(timezone.utc) - timedelta(days=60)),
        )
    count = db.count_recent_dismisses_for_sender_domain(user_id, "old-sender.com", days=30)
    assert count == 0


def test_count_recent_dismisses_no_user_or_domain(db):
    assert db.count_recent_dismisses_for_sender_domain(None, "x.com") == 0
    assert db.count_recent_dismisses_for_sender_domain("u1", None) == 0


# ============ engagement_events ============

def test_log_engagement_event_returns_id(db):
    user_id = _make_user(db)
    row_id = db.log_engagement_event(user_id, "event", "e1", "calendar_added")
    assert row_id is not None


def test_log_engagement_event_rejects_unknown_type(db):
    user_id = _make_user(db)
    assert db.log_engagement_event(user_id, "event", "e1", "bogus_type") is None


# ============ watched_senders ============

def test_add_get_delete_watched_sender(db):
    user_id = _make_user(db)
    sender_id = db.add_watched_sender(user_id, "camp@example.com", label="Camp")
    assert sender_id is not None

    senders = db.get_user_watched_senders(user_id)
    assert len(senders) == 1
    assert senders[0]['sender_pattern'] == "camp@example.com"
    assert senders[0]['label'] == "Camp"

    db.delete_watched_sender(sender_id)
    assert db.get_user_watched_senders(user_id) == []


# ============ blocked_senders / blocked_domains ============

def test_block_sender_is_idempotent(db):
    user_id = _make_user(db)
    id1 = db.block_sender(user_id, "Spam@Example.com")
    id2 = db.block_sender(user_id, "spam@example.com")  # same, different case
    assert id1 == id2
    blocked = db.get_blocked_senders(user_id)
    assert len(blocked) == 1
    assert blocked[0]['sender_email'] == "spam@example.com"


def test_block_sender_empty_returns_zero(db):
    user_id = _make_user(db)
    assert db.block_sender(user_id, "") == 0


def test_block_domain_strips_at_sign(db):
    user_id = _make_user(db)
    block_id = db.block_domain(user_id, "@Fieldston.org")
    domains = db.get_blocked_domains(user_id)
    assert len(domains) == 1
    assert domains[0]['domain'] == "fieldston.org"
    assert domains[0]['id'] == block_id


def test_unblock_sender_scoped_to_user(db):
    user_id = _make_user(db)
    other_user = _make_user(db)
    block_id = db.block_sender(user_id, "spam@example.com")

    db.unblock_sender(other_user, block_id)  # wrong user, no-op
    assert len(db.get_blocked_senders(user_id)) == 1

    db.unblock_sender(user_id, block_id)
    assert db.get_blocked_senders(user_id) == []


def test_unblock_domain_scoped_to_user(db):
    user_id = _make_user(db)
    other_user = _make_user(db)
    block_id = db.block_domain(user_id, "fieldston.org")

    db.unblock_domain(other_user, block_id)  # wrong user, no-op
    assert len(db.get_blocked_domains(user_id)) == 1

    db.unblock_domain(user_id, block_id)
    assert db.get_blocked_domains(user_id) == []


# ============ digest_recipients / digest_parents ============

def test_add_recipient_creates_digest_parent(db):
    user_id = _make_user(db)
    recipient_id = db.add_recipient(user_id, "coparent@example.com", name="Sam Jones")

    recipients = db.get_user_recipients(user_id)
    assert len(recipients) == 1
    assert recipients[0]['email'] == "coparent@example.com"

    parents = db.get_digest_parents(user_id)
    parent_kinds = {p['kind'] for p in parents}
    assert 'recipient' in parent_kinds
    recipient_parent = next(p for p in parents if p['kind'] == 'recipient')
    assert recipient_parent['display_name'] == "Sam"  # first name only
    assert recipient_parent['recipient_id'] == recipient_id


def test_update_recipient_only_touches_allowed_fields(db):
    user_id = _make_user(db)
    recipient_id = db.add_recipient(user_id, "coparent@example.com", name="Sam")
    db.update_recipient(recipient_id, name="Samantha", not_a_real_field="ignored")
    recipients = db.get_user_recipients(user_id)
    assert recipients[0]['name'] == "Samantha"


def test_update_recipient_no_allowed_fields_is_noop(db):
    user_id = _make_user(db)
    recipient_id = db.add_recipient(user_id, "coparent@example.com", name="Sam")
    db.update_recipient(recipient_id, not_a_real_field="ignored")  # should not raise
    recipients = db.get_user_recipients(user_id)
    assert recipients[0]['name'] == "Sam"


def test_delete_recipient(db):
    user_id = _make_user(db)
    recipient_id = db.add_recipient(user_id, "coparent@example.com", name="Sam")
    db.delete_recipient(recipient_id)
    assert db.get_user_recipients(user_id) == []


def test_get_user_recipients_excludes_inactive(db):
    user_id = _make_user(db)
    recipient_id = db.add_recipient(user_id, "coparent@example.com", name="Sam")
    db.update_recipient(recipient_id, is_active=0)
    assert db.get_user_recipients(user_id) == []


def test_get_digest_parents_excludes_inactive_recipient(db):
    user_id = _make_user(db)
    recipient_id = db.add_recipient(user_id, "coparent@example.com", name="Sam")
    db.update_recipient(recipient_id, is_active=0)
    parents = db.get_digest_parents(user_id)
    assert all(p['kind'] != 'recipient' for p in parents)


def test_get_digest_parent_scoped_to_user(db):
    user_id = _make_user(db)
    other_user = _make_user(db)
    recipient_id = db.add_recipient(user_id, "coparent@example.com", name="Sam")
    parents = db.get_digest_parents(user_id)
    parent_id = next(p for p in parents if p['kind'] == 'recipient')['parent_id']

    assert db.get_digest_parent(parent_id, user_id=user_id) is not None
    assert db.get_digest_parent(parent_id, user_id=other_user) is None
    assert db.get_digest_parent(parent_id) is not None  # no scope = any user


def test_ensure_recipient_parent_is_idempotent(db):
    user_id = _make_user(db)
    recipient_id = db.add_recipient(user_id, "coparent@example.com", name="Sam")
    parents_before = db.get_digest_parents(user_id)
    # add_recipient already called ensure_recipient_parent once; calling
    # again must return the SAME parent_id, not create a duplicate.
    parent_id_again = db.ensure_recipient_parent(user_id, recipient_id)
    parents_after = db.get_digest_parents(user_id)
    assert len(parents_before) == len(parents_after)
    assert parent_id_again == next(
        p for p in parents_after if p['kind'] == 'recipient')['parent_id']


# ============ content_categories ============

def test_set_and_get_content_categories(db):
    user_id = _make_user(db)
    db.set_content_categories(user_id, ["SCHOOL", "SPORTS"])
    assert set(db.get_user_content_categories(user_id)) == {"SCHOOL", "SPORTS"}


def test_set_content_categories_replaces_existing(db):
    user_id = _make_user(db)
    db.set_content_categories(user_id, ["SCHOOL"])
    db.set_content_categories(user_id, ["DANCE"])
    assert db.get_user_content_categories(user_id) == ["DANCE"]


# ============ referrals ============

def test_create_and_get_referral(db):
    referrer = _make_user(db)
    referred = _make_user(db)
    referral_id = db.create_referral(referrer, referred, status='pending')

    assert db.get_user_referral_count(referrer) == 1
    row = db.get_referral_by_referred_user(referred)
    assert row is not None
    assert row['id'] == referral_id
    assert row['status'] == 'pending'


def test_mark_referral_converted_only_from_pending(db):
    referrer = _make_user(db)
    referred = _make_user(db)
    referral_id = db.create_referral(referrer, referred, status='pending')

    db.mark_referral_converted(referral_id)
    row = db.get_referral_by_referred_user(referred)
    assert row['status'] == 'converted'


def test_get_referral_by_referred_user_none(db):
    user_id = _make_user(db)
    assert db.get_referral_by_referred_user(user_id) is None


# ============ learned_patterns (LUP) ============

def test_insert_learned_pattern_is_idempotent(db):
    user_id = _make_user(db)
    id1 = db.insert_learned_pattern(user_id, "activity_type", "sports")
    id2 = db.insert_learned_pattern(user_id, "activity_type", "sports",
                                     exposure_count=99)  # should be ignored
    assert id1 == id2
    pattern = db.get_pattern(id1)
    assert pattern['exposure_count'] == 0  # untouched by the second call


def test_get_active_candidate_observed_patterns(db):
    user_id = _make_user(db)
    active_id = db.insert_learned_pattern(user_id, "activity_type", "sports")
    candidate_id = db.insert_learned_pattern(user_id, "grade", "3rd")
    observed_id = db.insert_learned_pattern(user_id, "kid_match", "unregistered")
    db.update_pattern_state(active_id, "candidate")
    db.update_pattern_state(active_id, "active")
    db.update_pattern_state(candidate_id, "candidate")

    active = db.get_active_patterns(user_id)
    candidate = db.get_candidate_patterns(user_id)
    observed = db.get_observed_patterns(user_id)

    assert {p['id'] for p in active} == {active_id}
    assert {p['id'] for p in candidate} == {candidate_id}
    assert {p['id'] for p in observed} == {observed_id}


def test_update_pattern_state_sets_timestamps_once(db):
    user_id = _make_user(db)
    pattern_id = db.insert_learned_pattern(user_id, "activity_type", "sports")
    db.update_pattern_state(pattern_id, "candidate")
    first = db.get_pattern(pattern_id)
    assert first['became_candidate_at'] is not None

    # Demote back to observed, then re-promote — became_candidate_at must
    # NOT change (COALESCE preserves first-entry timestamp).
    db.update_pattern_state(pattern_id, "observed")
    db.update_pattern_state(pattern_id, "candidate")
    second = db.get_pattern(pattern_id)
    assert second['became_candidate_at'] == first['became_candidate_at']


def test_update_pattern_state_refuses_revoked(db):
    user_id = _make_user(db)
    pattern_id = db.insert_learned_pattern(user_id, "activity_type", "sports")
    db.revoke_pattern(pattern_id)
    assert db.update_pattern_state(pattern_id, "active") is False
    assert db.get_pattern(pattern_id)['state'] == 'revoked'


def test_update_pattern_state_rejects_invalid_state(db):
    user_id = _make_user(db)
    pattern_id = db.insert_learned_pattern(user_id, "activity_type", "sports")
    assert db.update_pattern_state(pattern_id, "bogus") is False


def test_mark_activation_footer_sent_fires_once(db):
    user_id = _make_user(db)
    pattern_id = db.insert_learned_pattern(user_id, "activity_type", "sports")
    assert db.mark_activation_footer_sent(pattern_id) is True
    assert db.mark_activation_footer_sent(pattern_id) is False  # already set


def test_revoke_pattern_is_idempotent_and_terminal(db):
    user_id = _make_user(db)
    pattern_id = db.insert_learned_pattern(user_id, "activity_type", "sports")
    assert db.revoke_pattern(pattern_id) is True
    assert db.revoke_pattern(pattern_id) is False  # already revoked
    assert db.get_pattern(pattern_id)['state'] == 'revoked'


def test_update_pattern_counters(db):
    user_id = _make_user(db)
    pattern_id = db.insert_learned_pattern(user_id, "activity_type", "sports")
    db.update_pattern_counters(pattern_id, exposure_count=10, dismiss_count=8,
                                positive_count=0, baseline_dismiss_rate=0.3,
                                net_signal=0.5)
    pattern = db.get_pattern(pattern_id)
    assert pattern['exposure_count'] == 10
    assert pattern['dismiss_count'] == 8
    assert pattern['baseline_dismiss_rate'] == 0.3


def test_update_pattern_evidence_preserves_unset_fields(db):
    user_id = _make_user(db)
    pattern_id = db.insert_learned_pattern(user_id, "activity_type", "sports")
    db.update_pattern_evidence(pattern_id, display_label="Sports",
                                evidence_dismisses=6, evidence_exposures=8,
                                evidence_window_days=180)
    db.update_pattern_evidence(pattern_id, evidence_dismisses=7)  # partial update
    pattern = db.get_pattern(pattern_id)
    assert pattern['display_label'] == "Sports"  # unchanged
    assert pattern['evidence_dismisses'] == 7  # updated
    assert pattern['evidence_exposures'] == 8  # unchanged


def test_get_pattern_not_found(db):
    assert db.get_pattern(999999) is None


# ============ lup_aggregator_runs ============

def test_start_aggregator_run_is_idempotent(db):
    user_id = _make_user(db)
    id1 = db.start_aggregator_run("run-1", user_id)
    id2 = db.start_aggregator_run("run-1", user_id)  # same run_id+user_id
    assert id1 == id2


def _cutoff_str(dt):
    """Match the codebase's own cutoff_iso convention (grep web_server.py:
    `.strftime('%Y-%m-%d %H:%M:%S')`) — space-separated, naive, no
    microseconds/offset. A Python .isoformat() string ('T' separator,
    '+00:00' offset, microseconds) lexicographically compares WRONG
    against SQLite's CURRENT_TIMESTAMP format ('2026-07-21 23:24:40' <
    '2026-07-21T23:19:40...' string-sorts before it despite being
    chronologically later, since ' ' < 'T' in ASCII) — a test-writing
    trap, not a translation bug."""
    return dt.strftime('%Y-%m-%d %H:%M:%S')


def test_complete_aggregator_run(db):
    user_id = _make_user(db)
    row_id = db.start_aggregator_run("run-1", user_id)
    ok = db.complete_aggregator_run(
        row_id, status='completed',
        stats={'patterns_observed': 3, 'patterns_active': 1})
    assert ok is True

    assert db.aggregator_user_completed_since(
        user_id, _cutoff_str(datetime.now(timezone.utc) - timedelta(minutes=5))) is True
    assert db.aggregator_user_completed_since(
        user_id, _cutoff_str(datetime.now(timezone.utc) + timedelta(minutes=5))) is False


def test_aggregator_user_completed_since_false_when_not_completed(db):
    user_id = _make_user(db)
    db.start_aggregator_run("run-1", user_id)  # still in_progress
    assert db.aggregator_user_completed_since(
        user_id, _cutoff_str(datetime.now(timezone.utc) - timedelta(minutes=5))) is False


# ============ filtered_items ============

def test_log_filtered_item_returns_id(db):
    user_id = _make_user(db)
    row_id = db.log_filtered_item(
        user_id, "action", "a1", matched_patterns='[["activity_type","sports"]]',
        final_score=0.9, item_title_snapshot="Soccer practice",
        source_sender_snapshot="coach@example.com")
    assert row_id is not None


# ============ households / household_invites ============

def test_sync_household_schedule_from_primary(db):
    user_id = _make_user(db)
    hh_id = db.get_user(user_id)['household_id']
    db.update_user(user_id, timezone="America/Chicago", digest_time="07:30",
                    digest_frequency="daily", digest_days="weekdays")

    assert db.sync_household_schedule_from_primary(user_id) is True

    hh = db.fetch_household(hh_id)
    assert hh['timezone'] == "America/Chicago"
    assert hh['digest_time'] == "07:30"


def test_sync_household_schedule_from_primary_false_for_non_primary(db):
    user_id = _make_user(db)
    hh_id = db.get_user(user_id)['household_id']
    partner_id = _make_user(db)
    db.update_user(partner_id, household_id=hh_id, role='partner')

    assert db.sync_household_schedule_from_primary(partner_id) is False
    # A user id that doesn't exist at all also returns False.
    assert db.sync_household_schedule_from_primary("nonexistent-user") is False


def test_create_household_invite_cancels_prior(db):
    user_id = _make_user(db)
    hh_id = db.get_user(user_id)['household_id']

    first = db.create_household_invite(hh_id, user_id, "partner1@example.com", "Sam")
    second = db.create_household_invite(hh_id, user_id, "partner2@example.com", "Alex")

    refetched_first = db.fetch_household_invite_by_token(first['token'])
    assert refetched_first['cancelled_at'] is not None
    refetched_second = db.fetch_household_invite_by_token(second['token'])
    assert refetched_second['cancelled_at'] is None


def test_mark_household_invite_accepted(db):
    user_id = _make_user(db)
    hh_id = db.get_user(user_id)['household_id']
    invite = db.create_household_invite(hh_id, user_id, "partner@example.com", "Sam")
    partner_id = _make_user(db)

    assert db.mark_household_invite_accepted(invite['id'], partner_id) is True
    accepted = db.fetch_household_invite_by_token(invite['token'])
    assert accepted['accepted_user_id'] == partner_id
    assert accepted['accepted_at'] is not None

    # Re-accepting the same invite fails (already accepted).
    assert db.mark_household_invite_accepted(invite['id'], partner_id) is False


def test_count_household_members_and_fetch_active_primary_first(db):
    user_id = _make_user(db)
    hh_id = db.get_user(user_id)['household_id']
    partner_id = _make_user(db)
    db.update_user(partner_id, household_id=hh_id, role='partner')

    assert db.count_household_members(hh_id) == 2
    members = db.fetch_active_users_for_household(hh_id)
    assert members[0]['id'] == user_id  # primary first
    assert {m['id'] for m in members} == {user_id, partner_id}


def test_count_household_members_excludes_inactive(db):
    user_id = _make_user(db)
    hh_id = db.get_user(user_id)['household_id']
    partner_id = _make_user(db)
    db.update_user(partner_id, household_id=hh_id, role='partner', is_active=0)

    assert db.count_household_members(hh_id) == 1


def test_household_is_onboarded_via_onboarding_complete(db):
    user_id = _make_user(db)
    hh_id = db.get_user(user_id)['household_id']
    assert db.household_is_onboarded(hh_id) is False
    db.update_user(user_id, onboarding_complete=1)
    # Onboarded but no connected inbox: not schedulable (2026-07-31,
    # email-first signup). Every user who exists today has tokens.
    assert db.household_is_onboarded(hh_id) is False
    db.upsert_user_tokens(user_id, "access-tok", "refresh-tok")
    assert db.household_is_onboarded(hh_id) is True


def test_household_is_onboarded_via_prior_digest_history(db):
    user_id = _make_user(db)
    hh_id = db.get_user(user_id)['household_id']
    assert db.household_is_onboarded(hh_id) is False
    db.log_digest(email_count=1, items_extracted=1, content="x", user_id=user_id)
    assert db.household_is_onboarded(hh_id) is True


def test_household_is_onboarded_false_with_no_active_members(db):
    assert db.household_is_onboarded("nonexistent-household") is False


def test_fetch_household_recipients_dedupes_by_email(db):
    user_id = _make_user(db, email="parent@example.com", display_name="Parent")
    hh_id = db.get_user(user_id)['household_id']
    db.add_recipient(user_id, "coparent@example.com", name="Co-parent")
    # Same email as the primary user, different case — should dedupe.
    with db._connection() as conn:
        cursor = conn.cursor()
        placeholder = '?' if isinstance(db, Database) else '%s'
        cursor.execute(
            f"UPDATE digest_recipients SET household_id = {placeholder} WHERE user_id = {placeholder}",
            (hh_id, user_id))

    recipients = db.fetch_household_recipients(hh_id)
    emails = {r['email'].lower() for r in recipients}
    assert emails == {"parent@example.com", "coparent@example.com"}


# ============ user_drips ============

def test_schedule_and_get_pending_drips(db):
    user_id = _make_user(db)
    # Far enough back to be due whatever the earliest drip's day_offset is.
    # Was 1 day, which stopped being enough when drip 1 (day 0 + 2h) was
    # retired 2026-08-01 and day 2 became the front of the sequence.
    signup = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=30)
    db.schedule_user_drips(user_id, signup_date=signup)

    pending = db.get_pending_drips(current_time=datetime.now())
    assert len(pending) > 0
    assert all(p['user_id'] == user_id for p in pending)
    assert all(p['status'] == 'pending' for p in pending)


def test_pending_drips_not_early_for_same_day_scheduled_at(db):
    """dn-principal, 2026-08-02: get_pending_drips had the identical T-vs-
    space lexical cutoff bug as the rescue emails -- a drip scheduled a few
    hours later THIS SAME CALENDAR DAY read as already-due. Real repro: a
    drip scheduled 3 hours in the future, same day, must not be pending."""
    user_id = _make_user(db)
    now = datetime.now()
    with db._connection() as conn:
        cursor = conn.cursor()
        placeholder = '?' if isinstance(db, Database) else '%s'
        future_today = now + timedelta(hours=3)
        cursor.execute(
            f"INSERT INTO user_drips (user_id, drip_number, scheduled_at, "
            f"status) VALUES ({placeholder}, {placeholder}, {placeholder}, "
            f"'pending')",
            (user_id, 99, future_today))
        conn.commit()
    pending = db.get_pending_drips(current_time=now)
    assert not any(p['drip_number'] == 99 for p in pending), (
        "drip scheduled 3h in the future (same calendar day) read as due")


def test_schedule_user_drips_is_idempotent(db):
    user_id = _make_user(db)
    db.schedule_user_drips(user_id)
    db.schedule_user_drips(user_id)  # re-run must not duplicate rows
    with db._connection() as conn:
        cursor = conn.cursor()
        placeholder = '?' if isinstance(db, Database) else '%s'
        cursor.execute(
            f"SELECT COUNT(*) FROM user_drips WHERE user_id = {placeholder}",
            (user_id,))
        count_first = cursor.fetchone()[0]
    db.schedule_user_drips(user_id)
    with db._connection() as conn:
        cursor = conn.cursor()
        placeholder = '?' if isinstance(db, Database) else '%s'
        cursor.execute(
            f"SELECT COUNT(*) FROM user_drips WHERE user_id = {placeholder}",
            (user_id,))
        count_second = cursor.fetchone()[0]
    assert count_first == count_second


def test_mark_drip_sent(db):
    user_id = _make_user(db)
    db.schedule_user_drips(user_id)
    db.mark_drip_sent(user_id, 1)
    pending = db.get_pending_drips(
        current_time=datetime.now() + timedelta(days=30))
    assert all(p['drip_number'] != 1 for p in pending)


# ============ get_all_user_events (pending_events calendar feed) ============

def test_get_all_user_events_within_range(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="In range",
                   start_time=(datetime.now(timezone.utc) + timedelta(days=5)).strftime('%Y-%m-%d %H:%M:%S'))
    _insert_event(db, user_id, title="Out of range",
                   start_time=(datetime.now(timezone.utc) + timedelta(days=200)).strftime('%Y-%m-%d %H:%M:%S'))

    events = db.get_all_user_events(user_id, days_back=90, days_forward=90)
    titles = {e['title'] for e in events}
    assert titles == {"In range"}


def test_get_all_user_events_excludes_dismissed(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Dismissed event",
                  start_time=(datetime.now(timezone.utc) + timedelta(days=5)).strftime('%Y-%m-%d %H:%M:%S'),
                  dismissed_at=datetime.now(timezone.utc))
    events = db.get_all_user_events(user_id)
    assert events == []


# ============ email_events ============

def test_record_email_event_is_idempotent(db):
    user_id = _make_user(db)
    result1 = db.record_email_event("evt-1", "email.delivered", recipient_email="p@x.com")
    result2 = db.record_email_event("evt-1", "email.delivered", recipient_email="p@x.com")
    assert result1['inserted'] is True
    assert result2['inserted'] is False
    assert result1['saved'] is True
    assert result2['saved'] is True


def test_record_email_event_save_failure_is_explicit_and_does_not_log_private_data(db, monkeypatch, capsys):
    from contextlib import contextmanager
    @contextmanager
    def unavailable():
        raise RuntimeError('private recipient payload')
        yield
    monkeypatch.setattr(db, '_connection', unavailable)
    result = db.record_email_event('evt-unavailable', 'email.opened')
    assert result['saved'] is False and result['inserted'] is False
    assert 'private recipient payload' not in capsys.readouterr().out


def test_recovery_engagement_isolates_campaign_and_full_episode(db):
    uid = _make_user(db)
    episode = '2026-10-01T12:00:00+00:00'
    for index, (campaign, key) in enumerate([
        ('gmail_renewal', '2026-10-01'),
        ('gmail_renewal_recovery', '2026-10-01T08:00:00+00:00'),
        ('gmail_renewal_recovery', episode),
    ]):
        db.insert_lifecycle_send(id=f'send-{index}', user_id=uid, campaign=campaign,
            step='recovery_1', episode_id=key, send_status='sent', provider_message_id=f'provider-{index}')
    db.record_email_event('wrong-campaign', 'email.opened', resend_message_id='provider-0')
    db.record_email_event('wrong-episode', 'email.opened', resend_message_id='provider-1')
    kwargs = {'campaign': 'gmail_renewal_recovery', 'episode_id': episode}
    assert db.gmail_renewal_engagement(uid, '2026-10-01', **kwargs) == {'opened': False, 'clicked': None}
    db.record_email_event('right-episode', 'email.opened', resend_message_id='provider-2')
    assert db.gmail_renewal_engagement(uid, '2026-10-01', **kwargs) == {'opened': True, 'clicked': None}


def test_record_email_event_matches_by_resend_message_id(db):
    user_id = _make_user(db)
    db.log_digest(email_count=1, items_extracted=1, content="x", user_id=user_id,
                   resend_message_id="msg-1")
    result = db.record_email_event("evt-1", "email.delivered", resend_message_id="msg-1")
    assert result['matched_digest_history_id'] is not None


def test_record_email_event_opened_denormalizes_onto_digest_history(db):
    user_id = _make_user(db)
    db.log_digest(email_count=1, items_extracted=1, content="x", user_id=user_id,
                   resend_message_id="msg-1")
    db.record_email_event("evt-1", "email.opened", resend_message_id="msg-1",
                           occurred_at="2026-07-21 10:00:00")

    history = db.get_user_digest_history(user_id)
    assert history[0]['opens_count'] == 1
    assert history[0]['opened_at'] is not None

    # A second open increments the count but doesn't overwrite the first
    # opened_at (COALESCE keeps the earliest).
    db.record_email_event("evt-2", "email.opened", resend_message_id="msg-1",
                           occurred_at="2026-07-21 11:00:00")
    history = db.get_user_digest_history(user_id)
    assert history[0]['opens_count'] == 2


def test_record_email_event_no_id_or_type_is_noop(db):
    assert db.record_email_event(None, "email.opened") == {
        'inserted': False, 'matched_digest_history_id': None}
    assert db.record_email_event("evt-1", None) == {
        'inserted': False, 'matched_digest_history_id': None}


def test_get_open_rate_metrics(db):
    user_id = _make_user(db)
    db.update_user(user_id, digest_time="07:00")
    db.log_digest(email_count=1, items_extracted=1, content="x", user_id=user_id,
                   digest_state="today_populated", resend_message_id="msg-1")
    db.record_email_event("evt-1", "email.opened", resend_message_id="msg-1",
                           occurred_at="2026-07-21 07:05:00")

    metrics = db.get_open_rate_metrics(days_back=7)
    assert metrics['total_sent'] == 1
    assert metrics['total_opened'] == 1
    assert metrics['open_rate_pct'] == 100.0
    by_state = {row['state']: row for row in metrics['by_state']}
    assert by_state['today_populated']['opened'] == 1
    by_bucket = {row['bucket']: row for row in metrics['by_time_bucket']}
    assert by_bucket['morning']['sent'] == 1


# ============ reauth / vacation pause / report-a-mistake ============

def test_reauth_lifecycle(db):
    """reauth_required_at isn't in update_user's allowed_fields, so tests
    set it directly via raw SQL — mirroring how the real re-auth flow
    stamps it (a dedicated code path outside update_user)."""
    user_id = _make_user(db)
    assert db.is_reauth_required(user_id) is False
    with db._connection() as conn:
        cursor = conn.cursor()
        placeholder = '?' if isinstance(db, Database) else '%s'
        cursor.execute(
            f"UPDATE users SET reauth_required_at = {placeholder} WHERE id = {placeholder}",
            (datetime.now(timezone.utc), user_id))
    assert db.is_reauth_required(user_id) is True

    db.mark_reauth_email_sent(user_id)
    eligible = db.get_reauth_email_eligible_users()
    assert user_id not in {u['id'] for u in eligible}  # already sent

    db.clear_reauth(user_id)
    assert db.is_reauth_required(user_id) is False


def test_get_users_with_dead_tokens_no_tokens_row(db):
    user_id = _make_user(db)
    dead = db.get_users_with_dead_tokens()
    assert user_id in {u['id'] for u in dead}


def test_get_users_with_dead_tokens_excludes_users_with_tokens(db):
    user_id = _make_user(db)
    db.upsert_user_tokens(user_id, access_token="a", refresh_token="r",
                           token_expiry=datetime.now(timezone.utc) + timedelta(hours=1))
    dead = db.get_users_with_dead_tokens()
    assert user_id not in {u['id'] for u in dead}


def test_pause_lifecycle(db):
    user_id = _make_user(db)
    assert db.get_pause_until(user_id) is None
    assert db.is_paused(user_id) is False

    future = (datetime.now(timezone.utc) + timedelta(days=5)).strftime('%Y-%m-%d')
    assert db.set_pause_until(user_id, future) is True
    assert db.get_pause_until(user_id) == future
    assert db.is_paused(user_id) is True

    assert db.set_pause_until(user_id, None) is True
    assert db.get_pause_until(user_id) is None
    assert db.is_paused(user_id) is False


def test_count_user_reports_today_and_get_for_day(db):
    user_id = _make_user(db)
    _insert_quality_event(db, "user_reported", user_id=user_id, user_email="p@x.com",
                           detail="wrong kid")
    _insert_quality_event(db, "auto_fixed", user_id=user_id)  # different kind, not counted

    assert db.count_user_reports_today(user_id) == 1
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    events = db.get_user_reported_events_for_day(today)
    assert len(events) == 1
    assert events[0]['detail'] == "wrong kid"


def test_mark_and_check_unsubscribed(db):
    user_id = _make_user(db)
    assert db.is_user_unsubscribed(user_id) is False
    db.mark_user_unsubscribed(user_id)
    assert db.is_user_unsubscribed(user_id) is True


def test_summer_camp_blast_candidates(db):
    user_id = _make_user(db)
    db.update_user(user_id, onboarding_complete=1)
    candidates = db.get_summer_camp_blast_candidates()
    assert user_id in {u['id'] for u in candidates}

    db.mark_summer_camp_email_sent(user_id)
    candidates = db.get_summer_camp_blast_candidates()
    assert user_id not in {u['id'] for u in candidates}


def test_incomplete_onboarding_eligible_users(db):
    user_id = _make_user(db)
    with db._connection() as conn:
        cursor = conn.cursor()
        placeholder = '?' if isinstance(db, Database) else '%s'
        cursor.execute(
            f"UPDATE users SET created_at = {placeholder} WHERE id = {placeholder}",
            (datetime.now(timezone.utc) - timedelta(hours=48), user_id))

    eligible = db.get_incomplete_onboarding_eligible_users()
    assert user_id in {u['id'] for u in eligible}

    db.mark_incomplete_onboarding_email_sent(user_id)
    eligible = db.get_incomplete_onboarding_eligible_users()
    assert user_id not in {u['id'] for u in eligible}


def test_get_user_digest_count(db):
    user_id = _make_user(db)
    job1 = db.create_digest_job(user_id)
    db.complete_digest_job(job1, status='success')
    job2 = db.create_digest_job(user_id)
    db.complete_digest_job(job2, status='failed')
    assert db.get_user_digest_count(user_id) == 1


# ============ waitlist ============

def test_add_to_waitlist_and_dedup(db):
    assert db.add_to_waitlist("Waitlist@Example.com", source="landing") is True
    assert db.add_to_waitlist("waitlist@example.com", source="landing") is False
    assert db.get_waitlist_count() == 1


def test_get_all_waitlist_shows_converted(db):
    db.add_to_waitlist("convert@example.com")
    _make_user(db, email="convert@example.com")
    entries = db.get_all_waitlist()
    assert entries[0]['converted'] == 1


def test_delete_waitlist_entry(db):
    db.add_to_waitlist("bye@example.com")
    assert db.delete_waitlist_entry("BYE@example.com") == 1
    assert db.get_waitlist_count() == 0


def test_bulk_delete_waitlist(db):
    db.add_to_waitlist("a@example.com")
    db.add_to_waitlist("b@example.com")
    assert db.bulk_delete_waitlist(["a@example.com", "b@example.com", "c@example.com"]) == 2


# ============ draft_events / briefing_snapshots ============

def test_insert_draft_event_and_has_event_today(db):
    db.insert_draft_event("page-1", "My Blog Post", "drafted")
    assert db.has_event_today("page-1", "drafted") is True
    assert db.has_event_today("page-1", "publish_reminder_sent") is False


def test_has_recent_draft_event(db):
    db.insert_draft_event("page-2", "This week's post", "this_weeks_pick")
    assert db.has_recent_draft_event("this_weeks_pick", days=3) is True
    assert db.has_recent_draft_event("this_weeks_pick", days=3, blog_page_id="page-2") is True
    assert db.has_recent_draft_event("this_weeks_pick", days=3, blog_page_id="other") is False
    assert db.has_recent_draft_event("published", days=3) is False


def test_insert_and_get_latest_briefing(db):
    db.insert_briefing_snapshot({'signups_today': 3, 'mrr_cents': 100000,
                                  'summary_text': "All quiet"})
    latest = db.get_latest_briefing()
    assert latest['signups_today'] == 3
    assert latest['summary_text'] == "All quiet"


def test_get_latest_briefing_none_when_empty(db):
    assert db.get_latest_briefing() is None


# ============ admin_actions ============

def test_log_admin_action_returns_id(db):
    row_id = db.log_admin_action("forget_emails", target_user_email="p@x.com",
                                  parameters={'days': 30}, rows_affected=5)
    assert row_id is not None


# ============ code_test_sends ============

def test_claim_code_test_send_is_exactly_once(db):
    assert db.claim_code_test_send("key-1", "p@x.com") is True
    assert db.claim_code_test_send("key-1", "p@x.com") is False


def test_has_code_test_send_peeks_without_inserting(db):
    assert db.has_code_test_send("key-peek") is False
    assert db.has_code_test_send("") is False
    assert db.claim_code_test_send("key-peek", "p@x.com") is True
    assert db.has_code_test_send("key-peek") is True
    assert db.claim_code_test_send("key-peek", "p@x.com") is False
    assert db.has_code_test_send("key-peek") is True


def test_release_code_test_send_allows_reclaim(db):
    assert db.claim_code_test_send("key-rel", "p@x.com") is True
    assert db.release_code_test_send("key-rel") is True
    assert db.has_code_test_send("key-rel") is False
    assert db.claim_code_test_send("key-rel", "p@x.com") is True
    assert db.release_code_test_send("") is False


# ============ radar_run_snapshots / radar_compare_results ============

def test_add_and_get_latest_radar_run_snapshot(db):
    user_id = _make_user(db)
    db.add_radar_run_snapshot("snap-1", user_id, "p@x.com", {'events': [1, 2]})
    latest = db.get_latest_radar_run_snapshot("p@x.com")
    assert latest['snapshot_id'] == "snap-1"
    assert latest['digest_json'] == {'events': [1, 2]}


def test_add_radar_run_snapshot_prunes_old_rows(db):
    user_id = _make_user(db)
    old_keep = db.RADAR_SNAPSHOTS_KEEP_PER_USER
    db.RADAR_SNAPSHOTS_KEEP_PER_USER = 2
    try:
        db.add_radar_run_snapshot("snap-1", user_id, "p@x.com", {})
        db.add_radar_run_snapshot("snap-2", user_id, "p@x.com", {})
        db.add_radar_run_snapshot("snap-3", user_id, "p@x.com", {})
        with db._connection() as conn:
            cursor = conn.cursor()
            placeholder = '?' if isinstance(db, Database) else '%s'
            cursor.execute(
                f"SELECT COUNT(*) FROM radar_run_snapshots WHERE user_id = {placeholder}",
                (user_id,))
            count = cursor.fetchone()[0]
        assert count == 2
    finally:
        db.RADAR_SNAPSHOTS_KEEP_PER_USER = old_keep


def test_get_latest_radar_run_snapshot_none_when_missing(db):
    assert db.get_latest_radar_run_snapshot("nobody@example.com") is None


def test_add_and_get_radar_compare_results(db):
    db.add_radar_compare_result("2026-07-21", "P@x.com", {'match': True})
    results = db.get_radar_compare_results(user_email="p@x.com", days=30)
    assert len(results) == 1
    assert results[0]['result_json'] == {'match': True}


def test_get_radar_compare_results_filters_by_email(db):
    db.add_radar_compare_result("2026-07-21", "a@x.com", {'x': 1})
    db.add_radar_compare_result("2026-07-21", "b@x.com", {'x': 2})
    results = db.get_radar_compare_results(user_email="a@x.com", days=30)
    assert len(results) == 1


# ============ digest_quality_events / editor_actions ============

def test_log_quality_event_and_summary(db):
    user_id = _make_user(db)
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    tomorrow = (datetime.now(timezone.utc) + timedelta(days=1)).strftime('%Y-%m-%d')
    db.log_quality_event(user_id=user_id, kind='auto_fixed', detail='date_fix',
                          user_email="p@x.com")
    db.log_quality_event(user_id=user_id, kind='flagged', detail='bad_kid',
                          user_email="p@x.com")

    summary = db.quality_events_summary(today, tomorrow)
    assert summary['auto_fixed'] == 1
    assert summary['flagged'] == 1
    assert summary['auto_fixed_by_type'] == {'date_fix': 1}
    assert summary['flagged_by_type'] == {'bad_kid': 1}


def test_log_quality_event_noop_without_kind(db):
    db.log_quality_event(kind='')  # must not raise
    summary = db.quality_events_summary("2020-01-01", "2020-01-02")
    assert summary['auto_fixed'] == 0


def test_log_editor_action_is_recorded(db):
    user_id = _make_user(db)
    db.log_editor_action(user_id=user_id, user_email="p@x.com", item_kind="event",
                          item_id="e1", action="reattribute", from_value="Jack",
                          to_value="Lucie")
    with db._connection() as conn:
        cursor = conn.cursor()
        placeholder = '?' if isinstance(db, Database) else '%s'
        cursor.execute(
            f"SELECT COUNT(*) FROM editor_actions WHERE user_id = {placeholder}",
            (user_id,))
        count = cursor.fetchone()[0]
    assert count == 1


def test_render_contract_events_last_24h(db):
    db.log_quality_event(kind='render_contract',
                          detail='{"rules": ["rule_a", "rule_a", "rule_b"]}')
    result = db.render_contract_events_last_24h()
    assert result['count'] == 1
    assert result['rules'] == {'rule_a': 2, 'rule_b': 1}


def test_date_conflict_events_last_24h(db):
    db.log_quality_event(kind='date_conflict', detail='{"decided_by": "flag_only"}')
    db.log_quality_event(kind='date_conflict', detail='{"decided_by": "recency"}')
    result = db.date_conflict_events_last_24h()
    assert result['count'] == 2
    assert result['flag_only'] == 1
    assert result['recency'] == 1


# ============ qa_findings ============

def test_record_and_get_qa_findings(db):
    inserted = db.record_qa_findings("2026-07-21", [
        {'user_email': 'a@x.com', 'bucket': 'novel', 'severity': 'catastrophic',
         'check_id': 'c1', 'message': 'bad', 'digest_date': 'Jul 21'},
        {'user_email': 'b@x.com', 'bucket': 'known', 'severity': 'low',
         'check_id': 'c2', 'message': 'minor'},
    ])
    assert inserted == 2

    findings = db.get_qa_findings("2026-07-21")
    assert len(findings) == 2
    assert findings[0]['severity'] == 'catastrophic'  # ordered worst-first


def test_record_qa_findings_empty_list_is_noop(db):
    assert db.record_qa_findings("2026-07-21", []) == 0


def test_get_recent_qa_findings(db):
    db.record_qa_findings("2026-07-21", [
        {'user_email': 'a@x.com', 'bucket': 'novel', 'severity': 'high',
         'check_id': 'c1', 'message': 'bad'},
    ])
    recent = db.get_recent_qa_findings(hours=30)
    assert len(recent) == 1


# ============ finding fingerprints ============

def test_record_finding_sighting_once_per_day(db):
    assert db.record_finding_sighting("fp-1", user_email="p@x.com",
                                       text="Wrong kid on Field Day") is True
    # Same fingerprint, same UTC day -> no new sighting.
    assert db.record_finding_sighting("fp-1", user_email="p@x.com",
                                       text="Wrong kid on Field Day") is False


def test_record_finding_sighting_empty_fingerprint(db):
    assert db.record_finding_sighting("") is False


def test_get_finding_sighting_history(db):
    db.record_finding_sighting("fp-1", user_email="p@x.com", text="Wrong kid")
    history = db.get_finding_sighting_history(fingerprints=["fp-1"], lookback_days=45)
    assert "fp-1" in history
    assert history["fp-1"]['days'] == 1
    assert history["fp-1"]['text'] == "Wrong kid"


def test_get_finding_sighting_history_scoped_to_fingerprints(db):
    db.record_finding_sighting("fp-1", user_email="p@x.com", text="A")
    db.record_finding_sighting("fp-2", user_email="p@x.com", text="B")
    history = db.get_finding_sighting_history(fingerprints=["fp-1"])
    assert set(history.keys()) == {"fp-1"}


def test_finding_fix_signals_since(db):
    db.log_quality_event(kind='auto_fixed', user_email="p@x.com")
    db.log_quality_event(kind='flagged', user_email="p@x.com")  # not a fix signal
    signals = db.finding_fix_signals_since(lookback_days=45)
    assert len(signals) == 1
    assert signals[0]['kind'] == 'auto_fixed'


# ============ radar_items ============

def test_add_and_get_radar_item(db):
    user_id = _make_user(db)
    item_id = uuid.uuid4().hex
    db.add_radar_item(item_id, user_id, kind="event", title="Field Day",
                       date="2026-08-01", kids=["Jack"], facets=["school"])
    item = db.get_radar_item(item_id)
    assert item['title'] == "Field Day"
    assert item['kids'] == ["Jack"]
    assert item['facets'] == ["school"]
    assert item['status'] == 'active'


def test_get_radar_item_not_found(db):
    assert db.get_radar_item("nonexistent") is None


def test_get_radar_items_for_user_filters_by_status(db):
    user_id = _make_user(db)
    id1 = uuid.uuid4().hex
    id2 = uuid.uuid4().hex
    db.add_radar_item(id1, user_id, kind="event", title="A", status="active")
    db.add_radar_item(id2, user_id, kind="event", title="B", status="resolved")

    active = db.get_radar_items_for_user(user_id, status="active")
    assert {i['item_id'] for i in active} == {id1}

    all_items = db.get_radar_items_for_user(user_id)
    assert {i['item_id'] for i in all_items} == {id1, id2}


def test_update_radar_item_status(db):
    user_id = _make_user(db)
    item_id = uuid.uuid4().hex
    db.add_radar_item(item_id, user_id, kind="event", title="A")
    db.update_radar_item_status(item_id, "resolved", reason="dismissed")
    item = db.get_radar_item(item_id)
    assert item['status'] == 'resolved'
    assert item['status_reason'] == 'dismissed'


def test_update_radar_item_fields_only_applies_non_none(db):
    user_id = _make_user(db)
    item_id = uuid.uuid4().hex
    db.add_radar_item(item_id, user_id, kind="event", title="Original",
                       description="orig desc")
    db.update_radar_item_fields(item_id, title="Updated")
    item = db.get_radar_item(item_id)
    assert item['title'] == "Updated"
    assert item['description'] == "orig desc"  # untouched


def test_update_radar_item_fields_appends_change_log(db):
    user_id = _make_user(db)
    item_id = uuid.uuid4().hex
    db.add_radar_item(item_id, user_id, kind="event", title="A")
    db.update_radar_item_fields(item_id, change_log_entries=[
        {'field': 'title', 'from': 'A', 'to': 'B', 'source_obs': 'obs1', 'at': 'now'}])
    db.update_radar_item_fields(item_id, change_log_entries=[
        {'field': 'date', 'from': None, 'to': '2026-08-01', 'source_obs': 'obs2', 'at': 'later'}])
    item = db.get_radar_item(item_id)
    assert len(item['change_log']) == 2
    assert item['change_log'][0]['field'] == 'title'
    assert item['change_log'][1]['field'] == 'date'


def test_update_radar_item_fields_noop_when_nothing_to_update(db):
    user_id = _make_user(db)
    item_id = uuid.uuid4().hex
    db.add_radar_item(item_id, user_id, kind="event", title="A")
    db.update_radar_item_fields(item_id)  # must not raise
    assert db.get_radar_item(item_id)['title'] == "A"


# ============ observations / obs_links ============

def test_add_and_get_observations_for_user(db):
    user_id = _make_user(db)
    db.add_observation("obs-1", user_id, "gmail-1", "doc-ref-1",
                        extracted={'title': 'Field Day'}, spans=[[0, 10]],
                        parse_version=1)
    observations = db.get_observations_for_user(user_id)
    assert len(observations) == 1
    assert observations[0]['extracted'] == {'title': 'Field Day'}
    assert observations[0]['spans'] == [[0, 10]]


def test_add_and_get_obs_links_for_item(db):
    user_id = _make_user(db)
    item_id = uuid.uuid4().hex
    db.add_radar_item(item_id, user_id, kind="event", title="A")
    db.add_observation("obs-1", user_id, "gmail-1", "doc-ref-1", {}, [], 1)
    db.add_obs_link("link-1", "obs-1", item_id, decision="matched",
                     confidence=0.9, decided_by="rule_x")

    links = db.get_obs_links_for_item(item_id)
    assert len(links) == 1
    assert links[0]['decision'] == 'matched'
    assert links[0]['confidence'] == 0.9


def test_get_source_ids_for_radar_items(db):
    user_id = _make_user(db)
    item_id = uuid.uuid4().hex
    db.add_radar_item(item_id, user_id, kind="event", title="A")
    db.add_observation("obs-1", user_id, "gmail-1", "doc-ref-1", {}, [], 1)
    db.add_observation("obs-2", user_id, "gmail-2", "doc-ref-2", {}, [], 1)
    db.add_obs_link("link-1", "obs-1", item_id, decision="matched")
    db.add_obs_link("link-2", "obs-2", item_id, decision="matched")

    result = db.get_source_ids_for_radar_items([item_id])
    assert result[item_id] == {"gmail-1", "gmail-2"}


def test_get_source_ids_for_radar_items_empty_input(db):
    assert db.get_source_ids_for_radar_items([]) == {}
    assert db.get_source_ids_for_radar_items(None) == {}


# ============ get_legacy_rows_for_source_email ============

def test_get_legacy_rows_for_source_email(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Field Day", source_email_id="gmail-1")
    _insert_action(db, user_id, task="Sign form", source_email_id="gmail-1")

    rows = db.get_legacy_rows_for_source_email(user_id, "gmail-1")
    by_table = {r['table']: r for r in rows}
    assert by_table['pending_events']['title'] == "Field Day"
    assert by_table['pending_events']['retired'] is False
    assert by_table['action_items']['title'] == "Sign form"
    assert by_table['action_items']['retired'] is False


def test_get_legacy_rows_for_source_email_retired_flags(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Dismissed Event", source_email_id="gmail-1",
                   dismissed_at=datetime.now(timezone.utc))
    _insert_action(db, user_id, task="Done Task", source_email_id="gmail-1", done=1)

    rows = db.get_legacy_rows_for_source_email(user_id, "gmail-1")
    by_table = {r['table']: r for r in rows}
    assert by_table['pending_events']['retired'] is True
    assert by_table['action_items']['retired'] is True


# ============ capture_log ============

def test_log_capture_and_get_for_user(db):
    user_id = _make_user(db)
    db.log_capture("log-1", user_id, "gmail-1", "school@example.com",
                    "Field Day", "captured", tier="tier_2")
    db.log_capture("log-2", user_id, "gmail-2", "spam@example.com",
                    "Sale!", "dropped", reason="marketing_sender")

    all_rows = db.get_capture_log_for_user(user_id)
    assert len(all_rows) == 2
    dropped = db.get_capture_log_for_user(user_id, verdict="dropped")
    assert len(dropped) == 1
    assert dropped[0]['reason'] == "marketing_sender"


def test_log_captures_batch(db):
    user_id = _make_user(db)
    rows = [
        ("log-1", user_id, "gmail-1", "a@x.com", "Subj 1", "captured", None, None),
        ("log-2", user_id, "gmail-2", "b@x.com", "Subj 2", "dropped", None, "promo"),
    ]
    inserted = db.log_captures_batch(rows)
    assert inserted == 2
    assert len(db.get_capture_log_for_user(user_id)) == 2


def test_log_captures_batch_empty_is_noop(db):
    assert db.log_captures_batch([]) == 0
    assert db.log_captures_batch(None) == 0


def test_capture_log_prunes_to_keep_per_user(db):
    user_id = _make_user(db)
    old_keep = db.CAPTURE_LOG_KEEP_PER_USER
    db.CAPTURE_LOG_KEEP_PER_USER = 2
    try:
        db.log_capture("log-1", user_id, "gmail-1", "a@x.com", "S1", "captured")
        db.log_capture("log-2", user_id, "gmail-2", "a@x.com", "S2", "captured")
        db.log_capture("log-3", user_id, "gmail-3", "a@x.com", "S3", "captured")
        assert len(db.get_capture_log_for_user(user_id)) == 2
    finally:
        db.CAPTURE_LOG_KEEP_PER_USER = old_keep


def test_get_dropped_capture_log_since(db):
    user_id = _make_user(db)
    db.log_capture("log-1", user_id, "gmail-1", "a@x.com", "S1", "dropped")
    db.log_capture("log-2", user_id, "gmail-2", "a@x.com", "S2", "captured")
    dropped = db.get_dropped_capture_log_since(hours=24)
    assert len(dropped) == 1
    assert dropped[0]['verdict'] == 'dropped'


def test_get_capture_log_sender_domains(db):
    user_id = _make_user(db)
    db.log_capture("log-1", user_id, "gmail-1", "teacher@ecfs.org", "S1", "captured")
    db.log_capture("log-2", user_id, "gmail-2", "coach@ecfs.org", "S2", "captured")
    db.log_capture("log-3", user_id, "gmail-3", "spam@other.com", "S3", "dropped")

    domains = db.get_capture_log_sender_domains(user_id)
    assert domains == {"ecfs.org", "other.com"}


def test_get_scanner_seen_mail_unions_processed_and_capture(db):
    user_id = _make_user(db)
    db.mark_email_processed("gmail-1", "Subject 1", "a@x.com", user_id=user_id)
    db.log_capture("log-1", user_id, "gmail-2", "b@x.com", "Subject 2", "dropped")

    seen = db.get_scanner_seen_mail(user_id)
    gids = {s['gmail_id'] for s in seen}
    assert gids == {"gmail-1", "gmail-2"}


def test_get_scanner_seen_mail_no_user_id(db):
    assert db.get_scanner_seen_mail(None) == []
    assert db.get_scanner_seen_mail("") == []


# ============ detected_camps ============

def test_upsert_detected_camp_insert_then_update(db):
    user_id = _make_user(db)
    db.upsert_detected_camp(user_id, "Camp-Example.com", camp_name="Camp Example",
                             confidence=0.8, email_count=3)
    camps = db.get_detected_camps(user_id)
    assert len(camps) == 1
    assert camps[0]['domain'] == "camp-example.com"
    assert camps[0]['camp_name'] == "Camp Example"

    # Re-upsert: COALESCE means passing None leaves camp_name untouched,
    # but a new confidence value overwrites.
    db.upsert_detected_camp(user_id, "camp-example.com", confidence=0.95)
    camps = db.get_detected_camps(user_id)
    assert camps[0]['camp_name'] == "Camp Example"
    assert camps[0]['confidence'] == 0.95


def test_upsert_detected_camp_missing_args_noop(db):
    user_id = _make_user(db)
    db.upsert_detected_camp(user_id, "")  # no domain
    db.upsert_detected_camp("", "camp.com")  # no user_id
    assert db.get_detected_camps(user_id) == []


def test_get_detected_camps_excludes_dismissed_by_default(db):
    user_id = _make_user(db)
    db.upsert_detected_camp(user_id, "camp-a.com", camp_name="Camp A", confidence=0.9)
    db.upsert_detected_camp(user_id, "camp-b.com", camp_name="Camp B", confidence=0.5)
    db.dismiss_detected_camp(user_id, "camp-a.com")

    active = db.get_detected_camps(user_id)
    assert {c['domain'] for c in active} == {"camp-b.com"}

    everything = db.get_detected_camps(user_id, include_dismissed=True)
    assert {c['domain'] for c in everything} == {"camp-a.com", "camp-b.com"}


def test_get_detected_camp_domains(db):
    user_id = _make_user(db)
    db.upsert_detected_camp(user_id, "camp-a.com", camp_name="Camp A")
    db.upsert_detected_camp(user_id, "camp-b.com", camp_name="Camp B")
    db.dismiss_detected_camp(user_id, "camp-b.com")
    assert db.get_detected_camp_domains(user_id) == {"camp-a.com"}


def test_camp_unhide_sweep_dry_run_vs_execute(db):
    user_id = _make_user(db)
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    future_date = (datetime.now(timezone.utc) + timedelta(days=5)).strftime('%Y-%m-%d %H:%M:%S')
    _insert_event(db, user_id, title="Camp Bus Schedule",
                   source_sender="news@mg.campexample.com",
                   start_time=future_date, hidden_reason='marketing_sender',
                   hidden_at=datetime.now(timezone.utc))

    dry = db.camp_unhide_sweep({"campexample.com"}, today, execute=False)
    assert len(dry['events']) == 1
    assert dry['executed'] is False

    # Dry run must not have mutated anything.
    with db._connection() as conn:
        cursor = conn.cursor()
        placeholder = '?' if isinstance(db, Database) else '%s'
        cursor.execute(
            f"SELECT hidden_at FROM pending_events WHERE user_id = {placeholder}",
            (user_id,))
        still_hidden = cursor.fetchone()[0]
    assert still_hidden is not None

    result = db.camp_unhide_sweep({"campexample.com"}, today, execute=True)
    assert result['executed'] is True
    assert len(result['events']) == 1


def test_camp_unhide_sweep_no_roots_or_date_returns_empty(db):
    result = db.camp_unhide_sweep(set(), "2026-08-01")
    assert result == {'events': [], 'actions': [], 'per_user': {}, 'executed': False}


def test_camp_dated_items_health(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Reached Camp Item",
                   source_sender="news@mg.campexample.com",
                   start_time=(datetime.now(timezone.utc) + timedelta(days=2)).strftime('%Y-%m-%d %H:%M:%S'))
    _insert_event(db, user_id, title="Hidden Camp Item",
                   source_sender="news@mg.campexample.com",
                   start_time=(datetime.now(timezone.utc) + timedelta(days=2)).strftime('%Y-%m-%d %H:%M:%S'),
                   hidden_reason='marketing_sender')

    health = db.camp_dated_items_health({"campexample.com"}, days=7)
    assert health['reached'] == 1
    assert health['hidden_marketing'] == 1
    assert health['hidden_senders'][0]['sender'] == "news@mg.campexample.com"


def test_camp_dated_items_health_no_roots_returns_zeros(db):
    health = db.camp_dated_items_health(set(), days=7)
    assert health['reached'] == 0
    assert health['hidden_marketing'] == 0


def test_detected_camps_cleanup_dry_run_and_execute(db):
    user_id = _make_user(db)
    db.upsert_detected_camp(user_id, "personal-gmail.com", camp_name="Personal")
    db.upsert_detected_camp(user_id, "realcamp.org", camp_name="Real Camp")

    denylist_fn = lambda domain: domain == "personal-gmail.com"

    dry = db.detected_camps_cleanup(denylist_fn, execute=False)
    assert dry['count'] == 1
    assert len(db.get_detected_camps(user_id)) == 2  # dry run: nothing dismissed yet

    result = db.detected_camps_cleanup(denylist_fn, execute=True)
    assert result['count'] == 1
    active = db.get_detected_camps(user_id)
    assert {c['domain'] for c in active} == {"realcamp.org"}


def test_detected_camps_cleanup_not_callable_returns_empty(db):
    result = db.detected_camps_cleanup(None)
    assert result == {'matched': [], 'count': 0, 'executed': False}


def test_detected_camps_person_name_cleanup_normalize(db):
    user_id = _make_user(db)
    db.upsert_detected_camp(user_id, "ecfs.org", camp_name="Erik Landgren at ECFS")

    def classify(name):
        if "at ECFS" in name:
            return ('normalize', 'ECFS')
        return ('keep', name)

    result = db.detected_camps_person_name_cleanup(classify, execute=True)
    assert result['count'] == 1
    camps = db.get_detected_camps(user_id)
    assert camps[0]['camp_name'] == "ECFS"


def test_detected_camps_person_name_cleanup_dismiss(db):
    user_id = _make_user(db)
    db.upsert_detected_camp(user_id, "domain.com", camp_name="Layla DeLuca")

    def classify(name):
        return ('dismiss', None)

    db.detected_camps_person_name_cleanup(classify, execute=True)
    assert db.get_detected_camps(user_id) == []
    assert len(db.get_detected_camps(user_id, include_dismissed=True)) == 1


# ============ sms_optouts / sms_log ============

def test_sms_optout_lifecycle(db):
    assert db.is_phone_opted_out("+15551234567") is False
    assert db.add_sms_optout("+15551234567") is True
    assert db.is_phone_opted_out("+15551234567") is True
    # Idempotent re-add.
    assert db.add_sms_optout("+15551234567") is True
    assert db.remove_sms_optout("+15551234567") is True
    assert db.is_phone_opted_out("+15551234567") is False


def test_is_phone_opted_out_no_phone_fails_closed(db):
    assert db.is_phone_opted_out(None) is True
    assert db.is_phone_opted_out("") is True


def test_log_sms_and_get_sms_log(db):
    db.log_sms(direction="outbound", phone="+15551234567",
               body="Your kid's field day is tomorrow!", status="sent")
    logs = db.get_sms_log()
    assert len(logs) == 1
    assert logs[0]['phone_last4'] == "4567"
    assert logs[0]['direction'] == "outbound"
    assert "field day" in logs[0]['body_preview']


def test_phone_last4_short_number(db):
    db.log_sms(direction="outbound", phone="123", body="x")
    logs = db.get_sms_log()
    assert logs[0]['phone_last4'] == "123"


# ============ SMS opt-in ============

def test_set_and_clear_user_sms_optin(db):
    user_id = _make_user(db)
    assert db.set_user_sms_optin(user_id, "+15551234567") is True
    users = db.get_sms_optin_users()
    assert user_id in {u['id'] for u in users}

    db.clear_user_sms_optin(user_id)
    users = db.get_sms_optin_users()
    assert user_id not in {u['id'] for u in users}


def test_set_user_sms_optin_keeps_prior_optout(db):
    # A settings-form save must not undo a STOP; only a START text does.
    user_id = _make_user(db)
    db.add_sms_optout("+15551234567")
    db.set_user_sms_optin(user_id, "+15551234567")
    assert db.is_phone_opted_out("+15551234567") is True


def test_set_user_sms_optin_missing_args(db):
    assert db.set_user_sms_optin(None, "+15551234567") is False
    assert db.set_user_sms_optin("u1", "") is False


# ============ sms_moments ============

def test_claim_sms_moment_is_exactly_once(db):
    user_id = _make_user(db)
    assert db.claim_sms_moment(user_id, "2026-07-21") is True
    assert db.claim_sms_moment(user_id, "2026-07-21") is False  # already claimed


def test_stamp_and_get_sms_moment(db):
    user_id = _make_user(db)
    db.claim_sms_moment(user_id, "2026-07-21", item_keys="e1,e2")
    db.stamp_sms_moment(user_id, "2026-07-21", "sent")
    moment = db.get_sms_moment(user_id, "2026-07-21")
    assert moment['status'] == 'sent'
    assert moment['sent_at'] is not None
    assert moment['item_keys'] == "e1,e2"


def test_stamp_sms_moment_failed_does_not_set_sent_at(db):
    user_id = _make_user(db)
    db.claim_sms_moment(user_id, "2026-07-21")
    db.stamp_sms_moment(user_id, "2026-07-21", "failed")
    moment = db.get_sms_moment(user_id, "2026-07-21")
    assert moment['status'] == 'failed'
    assert moment['sent_at'] is None


def test_count_sent_sms_moments(db):
    user_id = _make_user(db)
    db.claim_sms_moment(user_id, "2026-07-20")
    db.stamp_sms_moment(user_id, "2026-07-20", "sent")
    db.claim_sms_moment(user_id, "2026-07-21")
    db.stamp_sms_moment(user_id, "2026-07-21", "failed")
    assert db.count_sent_sms_moments(user_id) == 1


def test_get_last_digest_sent_at(db):
    user_id = _make_user(db)
    assert db.get_last_digest_sent_at(user_id) is None
    db.log_digest(email_count=1, items_extracted=1, content="x", user_id=user_id)
    assert db.get_last_digest_sent_at(user_id) is not None


# ============ sms_pending_confirms ============

def test_add_sms_pending_confirm_is_exactly_once(db):
    user_id = _make_user(db)
    assert db.add_sms_pending_confirm("sid-1", user_id, user_id, '{"event":"x"}') is True
    assert db.add_sms_pending_confirm("sid-1", user_id, user_id, '{"event":"y"}') is False


def test_get_newest_pending_confirm(db):
    user_id = _make_user(db)
    db.add_sms_pending_confirm("sid-1", user_id, user_id, '{"a":1}')
    db.add_sms_pending_confirm("sid-2", user_id, user_id, '{"a":2}')
    newest = db.get_newest_pending_confirm(user_id, max_age_hours=48)
    assert newest['message_sid'] == "sid-2"


def test_get_newest_pending_confirm_excludes_consumed(db):
    user_id = _make_user(db)
    db.add_sms_pending_confirm("sid-1", user_id, user_id, '{"a":1}')
    with db._connection() as conn:
        cursor = conn.cursor()
        placeholder = '?' if isinstance(db, Database) else '%s'
        cursor.execute(
            f"SELECT id FROM sms_pending_confirms WHERE message_sid = {placeholder}",
            ("sid-1",))
        confirm_id = cursor.fetchone()[0]
    db.mark_pending_confirm_consumed(confirm_id)
    assert db.get_newest_pending_confirm(user_id) is None


def test_get_newest_pending_confirm_none_for_user(db):
    user_id = _make_user(db)
    assert db.get_newest_pending_confirm(user_id) is None


# ============ moment candidate events/actions ============

def test_get_moment_candidate_events(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Field Day", start_time="2026-08-01 09:00:00")
    _insert_event(db, user_id, title="Other Day", start_time="2026-08-02 09:00:00")
    events = db.get_moment_candidate_events(user_id, "2026-08-01")
    assert len(events) == 1
    assert events[0]['title'] == "Field Day"


def test_get_moment_candidate_events_excludes_hidden(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Hidden Event", start_time="2026-08-01 09:00:00",
                  hidden_at=datetime.now(timezone.utc))
    events = db.get_moment_candidate_events(user_id, "2026-08-01")
    assert events == []


def test_get_moment_candidate_actions(db):
    user_id = _make_user(db)
    _insert_action(db, user_id, task="Sign form", deadline="2026-08-01", done=0)
    _insert_action(db, user_id, task="Other task", deadline="2026-08-02", done=0)
    actions = db.get_moment_candidate_actions(user_id, "2026-08-01")
    assert len(actions) == 1
    assert actions[0]['task'] == "Sign form"


def test_get_moment_candidate_actions_carry_the_sender(db):
    """The 8pm text names the school or program when no kid is known;
    action_items has no sender column, so it comes from processed_emails."""
    user_id = _make_user(db)
    db.mark_email_processed("em-1", "Library week", "Riverside School <office@riverside.org>",
                            user_id=user_id)
    _insert_action(db, user_id, task="Return library books", deadline="2026-08-01",
                   done=0, source_email_id="em-1")
    _insert_action(db, user_id, task="No source", deadline="2026-08-01", done=0)
    actions = {a['task']: a for a in db.get_moment_candidate_actions(user_id, "2026-08-01")}
    assert len(actions) == 2
    assert actions["Return library books"]['source_sender'] == "Riverside School <office@riverside.org>"
    assert actions["No source"]['source_sender'] is None


def test_get_moment_candidate_events_carry_the_sender(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Pajama Day", start_time="2026-08-01 09:00:00",
                  source_sender="Riverside School <office@riverside.org>")
    events = db.get_moment_candidate_events(user_id, "2026-08-01")
    assert events[0]['source_sender'] == "Riverside School <office@riverside.org>"


def test_get_moment_candidate_actions_excludes_done(db):
    user_id = _make_user(db)
    _insert_action(db, user_id, task="Done task", deadline="2026-08-01", done=1)
    actions = db.get_moment_candidate_actions(user_id, "2026-08-01")
    assert actions == []


# ============ demo_funnel_leads ============

def test_upsert_demo_funnel_lead_is_idempotent(db):
    id1 = db.upsert_demo_funnel_lead("Lead@Example.com", utm_source="ig")
    id2 = db.upsert_demo_funnel_lead("lead@example.com", utm_source="fb")
    assert id1 == id2
    lead = db.get_demo_funnel_lead(id1)
    assert lead['utm_source'] == "ig"  # first submission wins


def test_upsert_demo_funnel_lead_requires_email(db):
    with pytest.raises(ValueError):
        db.upsert_demo_funnel_lead("")


def test_get_demo_funnel_lead_by_email(db):
    lead_id = db.upsert_demo_funnel_lead("lead@example.com")
    lead = db.get_demo_funnel_lead_by_email("LEAD@example.com")
    assert lead['id'] == lead_id


def test_get_demo_funnel_lead_by_email_none(db):
    assert db.get_demo_funnel_lead_by_email("nobody@example.com") is None
    assert db.get_demo_funnel_lead_by_email("") is None


def test_mark_demo_funnel_briefing_sent_success_and_error(db):
    lead_id = db.upsert_demo_funnel_lead("lead@example.com")
    db.mark_demo_funnel_briefing_sent(lead_id, 1)
    lead = db.get_demo_funnel_lead(lead_id)
    assert lead['briefing_1_sent_at'] is not None
    assert lead['briefing_1_error'] is None

    db.mark_demo_funnel_briefing_sent(lead_id, 2, error="SMTP timeout")
    lead = db.get_demo_funnel_lead(lead_id)
    assert lead['briefing_2_error'] == "SMTP timeout"
    assert lead['briefing_2_sent_at'] is None


def test_mark_demo_funnel_briefing_sent_rejects_bad_num(db):
    lead_id = db.upsert_demo_funnel_lead("lead@example.com")
    with pytest.raises(ValueError):
        db.mark_demo_funnel_briefing_sent(lead_id, 4)


def test_mark_demo_funnel_lead_click_first_click_wins(db):
    lead_id = db.upsert_demo_funnel_lead("lead@example.com")
    db.mark_demo_funnel_lead_click(lead_id, briefing_num=1)
    db.mark_demo_funnel_lead_click(lead_id, briefing_num=2)  # should not overwrite
    lead = db.get_demo_funnel_lead(lead_id)
    assert lead['clicked_oauth_from_briefing'] == 1


def test_mark_demo_funnel_lead_unsubscribed_only_from_demo_funnel_status(db):
    lead_id = db.upsert_demo_funnel_lead("lead@example.com")
    db.mark_demo_funnel_lead_unsubscribed(lead_id)
    lead = db.get_demo_funnel_lead(lead_id)
    assert lead['status'] == 'unsubscribed_demo'


def test_mark_demo_funnel_lead_converted_is_idempotent(db):
    lead_id = db.upsert_demo_funnel_lead("lead@example.com")
    user_id = _make_user(db)
    db.mark_demo_funnel_lead_converted(lead_id, user_id, conversion_briefing=1)
    first = db.get_demo_funnel_lead(lead_id)
    assert first['status'] == 'converted_oauth'
    assert first['converted_user_id'] == user_id

    other_user = _make_user(db)
    db.mark_demo_funnel_lead_converted(lead_id, other_user, conversion_briefing=2)
    second = db.get_demo_funnel_lead(lead_id)
    assert second['converted_user_id'] == user_id  # unchanged, already converted


def test_get_demo_funnel_leads_due(db):
    lead_id = db.upsert_demo_funnel_lead("lead@example.com")
    with db._connection() as conn:
        cursor = conn.cursor()
        placeholder = '?' if isinstance(db, Database) else '%s'
        cursor.execute(
            f"UPDATE demo_funnel_leads SET briefing_1_sent_at = {placeholder} WHERE id = {placeholder}",
            (datetime.now(timezone.utc) - timedelta(hours=25), lead_id))

    due = db.get_demo_funnel_leads_due(2)
    assert lead_id in {d['id'] for d in due}


def test_get_demo_funnel_leads_due_rejects_bad_briefing_num(db):
    with pytest.raises(ValueError):
        db.get_demo_funnel_leads_due(1)


def test_list_demo_funnel_leads(db):
    db.upsert_demo_funnel_lead("a@example.com")
    db.upsert_demo_funnel_lead("b@example.com")
    leads = db.list_demo_funnel_leads()
    assert len(leads) == 2


# ============ sender lookups ============

def test_is_sender_blocked_by_email(db):
    user_id = _make_user(db)
    db.block_sender(user_id, "spam@example.com")
    assert db.is_sender_blocked(user_id, "Spammer <spam@example.com>") is True
    assert db.is_sender_blocked(user_id, "friend@example.com") is False


def test_is_sender_blocked_by_domain(db):
    user_id = _make_user(db)
    db.block_domain(user_id, "spamdomain.com")
    assert db.is_sender_blocked(user_id, "anyone@spamdomain.com") is True


def test_is_sender_blocked_malformed_sender(db):
    user_id = _make_user(db)
    assert db.is_sender_blocked(user_id, "not-an-email") is False
    assert db.is_sender_blocked(user_id, "") is False


def test_get_active_senders_for_user_excludes_blocked(db):
    user_id = _make_user(db)
    db.mark_email_processed("gmail-1", "Subject", "Teacher <teacher@school.org>",
                             user_id=user_id)
    db.mark_email_processed("gmail-2", "Subject", "Spam <spam@spammer.com>",
                             user_id=user_id)
    db.block_sender(user_id, "spam@spammer.com")

    senders = db.get_active_senders_for_user(user_id)
    emails = {s['sender_email'] for s in senders}
    assert emails == {"teacher@school.org"}
    assert senders[0]['display_name'] == "Teacher"


# ============ discovered_kids / discovery_telemetry ============

def test_dismiss_grade_prompt(db):
    user_id = _make_user(db)
    child_id = db.add_child(user_id, name="Jack")
    assert db.dismiss_grade_prompt(child_id) is True
    profile = _fetch_one_dict(db, 'children', 'id', child_id)
    assert profile['grade_confirmed_at'] is not None


def test_update_discovered_kid_mention_count_never_decreases(db):
    user_id = _make_user(db)
    _insert_discovered_kid(db, user_id, "Oliver", mention_count=3)
    db.update_discovered_kid_mention_count(user_id, "Oliver", 10)
    kid = db.get_discovered_kid(
        _fetch_one_dict(db, 'discovered_kids', 'user_id', user_id)['id'])
    assert kid['mention_count'] == 10

    db.update_discovered_kid_mention_count(user_id, "Oliver", 2)  # lower, ignored
    kid = db.get_discovered_kid(kid['id'])
    assert kid['mention_count'] == 10


def test_update_discovered_kid_mention_count_noop_bad_args(db):
    user_id = _make_user(db)
    db.update_discovered_kid_mention_count(user_id, "", 5)  # no name
    db.update_discovered_kid_mention_count(user_id, "Oliver", 0)  # zero count
    assert db.get_pending_or_dismissed_discovered_kid_names(user_id) == []


def test_get_discovery_signal_counts(db):
    """Distinct titles/event_ids on purpose: pending_events has a unique
    dedup index on (user_id, date, normalized title), so two rows with
    the same default title and the same computed start_time would
    collide."""
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Practice", child_name="Oliver",
                   source_email_id="gmail-1", source_sender="coach@team.com")
    _insert_event(db, user_id, title="Field Trip", child_name="Oliver",
                   source_email_id="gmail-2", source_sender="teacher@school.org")
    counts = db.get_discovery_signal_counts(user_id, "Oliver")
    assert counts['distinct_email_count'] == 2
    assert counts['distinct_sender_count'] == 2


def test_get_discovery_signal_counts_pdf_upload(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, event_id="ev-1", child_name="Oliver",
                   source_email_id="", source_sender="upload@dailynest.io")
    counts = db.get_discovery_signal_counts(user_id, "Oliver")
    assert counts['distinct_email_count'] == 1


def test_get_discovery_signal_counts_empty_name(db):
    user_id = _make_user(db)
    assert db.get_discovery_signal_counts(user_id, "") == {
        'distinct_email_count': 0, 'distinct_sender_count': 0}


def test_list_pending_discovered_kids_excludes_registered_name_overlap(db):
    user_id = _make_user(db)
    db.add_child(user_id, name="Oliver Davis")
    _insert_discovered_kid(db, user_id, "Oliver", mention_count=5)
    _insert_discovered_kid(db, user_id, "Ava", mention_count=3)

    pending = db.list_pending_discovered_kids(user_id)
    names = {p['name'] for p in pending}
    assert names == {"Ava"}


def test_list_pending_discovered_kids_sorted_by_mention_count(db):
    user_id = _make_user(db)
    _insert_discovered_kid(db, user_id, "Ava", mention_count=2)
    _insert_discovered_kid(db, user_id, "Ben", mention_count=8)
    pending = db.list_pending_discovered_kids(user_id)
    assert [p['name'] for p in pending] == ["Ben", "Ava"]


def test_mark_discovered_kid(db):
    user_id = _make_user(db)
    kid_id = _insert_discovered_kid(db, user_id, "Ava")
    db.mark_discovered_kid(kid_id, "added")
    kid = db.get_discovered_kid(kid_id)
    assert kid['status'] == 'added'


def test_mark_discovered_kid_rejects_bad_status(db):
    user_id = _make_user(db)
    kid_id = _insert_discovered_kid(db, user_id, "Ava")
    db.mark_discovered_kid(kid_id, "bogus")
    kid = db.get_discovered_kid(kid_id)
    assert kid['status'] == 'pending'  # unchanged


def test_dismiss_all_discovered_kids(db):
    user_id = _make_user(db)
    _insert_discovered_kid(db, user_id, "Ava")
    _insert_discovered_kid(db, user_id, "Ben")
    count = db.dismiss_all_discovered_kids(user_id)
    assert count == 2
    assert db.list_pending_discovered_kids(user_id) == []


def test_get_discovered_kid_not_found(db):
    assert db.get_discovered_kid("nonexistent") is None


def test_expire_old_discovered_kids(db):
    user_id = _make_user(db)
    old_id = _insert_discovered_kid(
        db, user_id, "Ava",
        last_seen=datetime.now(timezone.utc) - timedelta(days=20))
    recent_id = _insert_discovered_kid(
        db, user_id, "Ben",
        last_seen=datetime.now(timezone.utc) - timedelta(days=1))

    expired = db.expire_old_discovered_kids(user_id, days=14)
    assert expired == 1
    assert db.get_discovered_kid(old_id)['status'] == 'dismissed'
    assert db.get_discovered_kid(recent_id)['status'] == 'pending'


def test_purge_old_discovery_telemetry(db):
    user_id = _make_user(db)
    old_created = datetime.now(timezone.utc) - timedelta(days=100)
    recent_created = datetime.now(timezone.utc) - timedelta(days=1)
    placeholder = '?' if isinstance(db, Database) else '%s'
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO discovery_telemetry (id, user_id, path, created_at) "
            f"VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder})",
            (uuid.uuid4().hex, user_id, "path_3", old_created))
        cursor.execute(
            f"INSERT INTO discovery_telemetry (id, user_id, path, created_at) "
            f"VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder})",
            (uuid.uuid4().hex, user_id, "path_3", recent_created))

    deleted = db.purge_old_discovery_telemetry(days=90)
    assert deleted == 1


def test_get_distinct_pending_child_names(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Event A", child_name="Oliver")
    _insert_event(db, user_id, title="Event B", child_name="Ava")
    _insert_event(db, user_id, title="Event C", child_name="Family")

    names = db.get_distinct_pending_child_names(user_id)
    assert set(names) == {"Oliver", "Ava"}


# ============ learned_senders ============

def test_upsert_learned_sender_insert_then_reinforce(db):
    user_id = _make_user(db)
    db.upsert_learned_sender(user_id, "School.org", "school:Riverdale")
    binding = db.get_learned_sender(user_id, "school.org")
    assert binding['classification'] == "school:Riverdale"
    assert binding['confidence'] == 1

    db.upsert_learned_sender(user_id, "school.org", "school:Riverdale")  # same
    binding = db.get_learned_sender(user_id, "school.org")
    assert binding['confidence'] == 2


def test_upsert_learned_sender_different_classification_resets(db):
    user_id = _make_user(db)
    db.upsert_learned_sender(user_id, "sender.com", "skip")
    db.upsert_learned_sender(user_id, "sender.com", "skip")
    db.upsert_learned_sender(user_id, "sender.com", "school:Foo")  # switch
    binding = db.get_learned_sender(user_id, "sender.com")
    assert binding['classification'] == "school:Foo"
    assert binding['confidence'] == 1


def test_upsert_learned_sender_noop_bad_args(db):
    user_id = _make_user(db)
    db.upsert_learned_sender(user_id, "", "skip")
    db.upsert_learned_sender(user_id, "domain.com", "")
    assert db.list_learned_senders(user_id) == []


def test_get_learned_sender_not_found(db):
    user_id = _make_user(db)
    assert db.get_learned_sender(user_id, "nonexistent.com") is None
    assert db.get_learned_sender(user_id, "") is None


def test_list_learned_senders(db):
    user_id = _make_user(db)
    db.upsert_learned_sender(user_id, "a.com", "skip")
    db.upsert_learned_sender(user_id, "b.com", "school:Foo")
    senders = db.list_learned_senders(user_id)
    assert len(senders) == 2


def test_delete_learned_sender(db):
    user_id = _make_user(db)
    db.upsert_learned_sender(user_id, "a.com", "skip")
    assert db.delete_learned_sender(user_id, "a.com") == 1
    assert db.list_learned_senders(user_id) == []


def test_delete_learned_sender_empty_domain(db):
    user_id = _make_user(db)
    assert db.delete_learned_sender(user_id, "") == 0


# ============ sender_kid_bindings ============

def test_list_sender_kid_bindings_grouped_single_mode(db):
    user_id = _make_user(db)
    _insert_sender_kid_binding(db, user_id, "school.org", "Jack", correction_count=3)
    grouped = db.list_sender_kid_bindings_grouped(user_id)
    assert len(grouped) == 1
    assert grouped[0]['mode'] == 'single'
    assert grouped[0]['default_kid'] == "Jack"
    assert grouped[0]['kids'] == ["Jack"]


def test_list_sender_kid_bindings_grouped_multi_mode(db):
    user_id = _make_user(db)
    _insert_sender_kid_binding(db, user_id, "school.org", "Jack")
    _insert_sender_kid_binding(db, user_id, "school.org", "Lucie")
    grouped = db.list_sender_kid_bindings_grouped(user_id)
    assert len(grouped) == 1
    assert grouped[0]['mode'] == 'multi'
    assert grouped[0]['default_kid'] is None
    assert set(grouped[0]['kids']) == {"Jack", "Lucie"}


def test_list_sender_kid_bindings_grouped_no_user(db):
    assert db.list_sender_kid_bindings_grouped(None) == []
    assert db.list_sender_kid_bindings_grouped("") == []


def test_get_user_corrected_bindings_excludes_auto(db):
    user_id = _make_user(db)
    _insert_sender_kid_binding(db, user_id, "school.org", "Jack", source='correction')
    _insert_sender_kid_binding(db, user_id, "camp.com", "Lucie", source='auto')
    bindings = db.get_user_corrected_bindings(user_id)
    assert bindings == {"school.org": {"Jack"}}


def test_get_user_corrected_bindings_no_user(db):
    assert db.get_user_corrected_bindings(None) == {}


# ============ learned_marketing_senders ============

def test_upsert_learned_marketing_sender_and_domains(db):
    db.upsert_learned_marketing_sender(
        "marketing.com", status="active", score=80, user_id="user-1")
    assert db.get_active_marketing_domains("user-1") == {"marketing.com"}
    assert db.get_active_marketing_domains("user-2") == set()
    assert db.get_active_marketing_domains() == set()
    assert db.get_cleared_marketing_domains("user-1") == set()


def test_upsert_learned_marketing_sender_updates_existing(db):
    db.upsert_learned_marketing_sender(
        "marketing.com", status="active", score=50, user_id="user-1")
    db.upsert_learned_marketing_sender(
        "marketing.com", status="active", score=90, user_id="user-1")
    senders = db.list_learned_marketing_senders("user-1")
    assert len(senders) == 1
    assert senders[0]['score'] == 90


def test_clear_marketing_sender_is_sticky(db):
    db.upsert_learned_marketing_sender(
        "school.org", status="active", score=60, user_id="user-1")
    db.clear_marketing_sender("school.org", reason="false positive", user_id="user-1")
    assert db.get_cleared_marketing_domains("user-1") == {"school.org"}
    assert db.get_active_marketing_domains("user-1") == set()


def test_activate_marketing_sender_never_resurrects_cleared(db):
    db.upsert_learned_marketing_sender(
        "school.org", status="active", score=60, user_id="user-1")
    db.clear_marketing_sender("school.org", user_id="user-1")
    result = db.activate_marketing_sender("school.org", user_id="user-1")
    assert result == 0
    assert db.get_cleared_marketing_domains("user-1") == {"school.org"}


def test_activate_marketing_sender_promotes_shadow(db):
    db.upsert_learned_marketing_sender(
        "suspect.com", status="shadow", score=70, user_id="user-1")
    result = db.activate_marketing_sender("suspect.com", user_id="user-1")
    assert result == 1
    assert db.get_active_marketing_domains("user-1") == {"suspect.com"}
    assert db.get_active_marketing_domains("user-2") == set()


# ============ sender_kid_signals ============

def test_log_sender_kid_signals_is_idempotent(db):
    user_id = _make_user(db)
    signals = [{'kind': 'name_mention', 'value': 'Jack', 'kid_match': 'Jack'}]
    inserted1 = db.log_sender_kid_signals(user_id, "school.org", "gmail-1", signals)
    inserted2 = db.log_sender_kid_signals(user_id, "school.org", "gmail-1", signals)
    assert inserted1 == 1
    assert inserted2 == 0  # duplicate, already logged


def test_log_sender_kid_signals_skips_incomplete_signals(db):
    user_id = _make_user(db)
    signals = [{'kind': '', 'value': 'Jack'}, {'kind': 'name_mention', 'value': ''}]
    assert db.log_sender_kid_signals(user_id, "school.org", "gmail-1", signals) == 0


def test_log_sender_kid_signals_empty_args(db):
    user_id = _make_user(db)
    assert db.log_sender_kid_signals(user_id, "school.org", "gmail-1", []) == 0
    assert db.log_sender_kid_signals(None, "school.org", "gmail-1", [{'kind': 'x', 'value': 'y'}]) == 0


def test_aggregate_sender_kid_signals_dominant_kid(db):
    """distinct_emails is a per-(signal_kind, signal_value, kid_match)
    group MAX, not a sender-wide SUM (matches database.py's own
    `bucket['distinct_emails'] = max(...)`, not an accumulator) — so two
    Jack-mention emails plus one Lucie-mention email yields max(2, 1) = 2,
    not 3."""
    user_id = _make_user(db)
    db.log_sender_kid_signals(user_id, "school.org", "gmail-1", [
        {'kind': 'name_mention', 'value': 'Jack', 'kid_match': 'Jack'}])
    db.log_sender_kid_signals(user_id, "school.org", "gmail-2", [
        {'kind': 'name_mention', 'value': 'Jack', 'kid_match': 'Jack'}])
    db.log_sender_kid_signals(user_id, "school.org", "gmail-3", [
        {'kind': 'name_mention', 'value': 'Lucie', 'kid_match': 'Lucie'}])

    results = db.aggregate_sender_kid_signals(user_id)
    assert len(results) == 1
    bucket = results[0]
    assert bucket['sender_domain'] == "school.org"
    assert bucket['dominant_kid'] == "Jack"
    assert bucket['distinct_emails'] == 2


def test_aggregate_sender_kid_signals_scoped_to_domain(db):
    user_id = _make_user(db)
    db.log_sender_kid_signals(user_id, "a.com", "gmail-1", [
        {'kind': 'name_mention', 'value': 'Jack', 'kid_match': 'Jack'}])
    db.log_sender_kid_signals(user_id, "b.com", "gmail-2", [
        {'kind': 'name_mention', 'value': 'Lucie', 'kid_match': 'Lucie'}])

    results = db.aggregate_sender_kid_signals(user_id, sender_domain="a.com")
    assert len(results) == 1
    assert results[0]['sender_domain'] == "a.com"


def test_aggregate_sender_kid_signals_no_user(db):
    assert db.aggregate_sender_kid_signals(None) == []


def test_auto_bind_sender_from_signals_creates_and_updates(db):
    user_id = _make_user(db)
    assert db.auto_bind_sender_from_signals(user_id, "School.org", "Jack", 5) is True
    bindings = db.list_sender_kid_bindings_grouped(user_id)
    assert bindings[0]['default_kid'] == "Jack"

    assert db.auto_bind_sender_from_signals(user_id, "school.org", "Jack", 10) is True
    with db._connection() as conn:
        cursor = conn.cursor()
        placeholder = '?' if isinstance(db, Database) else '%s'
        cursor.execute(
            f"SELECT correction_count FROM sender_kid_bindings WHERE user_id = {placeholder}",
            (user_id,))
        assert cursor.fetchone()[0] == 10


def test_auto_bind_sender_from_signals_never_overwrites_correction(db):
    user_id = _make_user(db)
    _insert_sender_kid_binding(db, user_id, "school.org", "Jack", source='correction')
    result = db.auto_bind_sender_from_signals(user_id, "school.org", "Jack", 5)
    assert result is False


# ============ propagate_kid_correction ============

def test_propagate_kid_correction_full_flow(db):
    user_id = _make_user(db)
    db.add_child(user_id, name="Jack")
    db.add_child(user_id, name="Lucie")
    with db._connection() as conn:
        cursor = conn.cursor()
        placeholder = '?' if isinstance(db, Database) else '%s'
        cursor.execute(
            f"INSERT INTO extracted_entities (id, user_id, child_name, entity_type, "
            f"name, name_normalized, source_email_id, mention_count) VALUES "
            f"({placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, "
            f"{placeholder}, {placeholder}, {placeholder})",
            (uuid.uuid4().hex, user_id, "Jack", "person", "Coach Bob", "coach bob",
             "gmail-1", 2))

    item = {'source_email_id': 'gmail-1', 'source_sender': 'coach@team.com'}
    summary = db.propagate_kid_correction(user_id, item, "Jack", "Lucie")

    assert summary['entities_decremented'] == 1
    assert summary['entities_boosted'] == 1
    assert summary['sender_bound'] == 1
    assert summary['binding_written'] == 1

    with db._connection() as conn:
        cursor = conn.cursor()
        placeholder = '?' if isinstance(db, Database) else '%s'
        cursor.execute(
            f"SELECT mention_count FROM extracted_entities WHERE user_id = {placeholder} "
            f"AND child_name = {placeholder}",
            (user_id, "Jack"))
        assert cursor.fetchone()[0] == 1  # decremented, floored at 1

        cursor.execute(
            f"SELECT mention_count FROM extracted_entities WHERE user_id = {placeholder} "
            f"AND child_name = {placeholder}",
            (user_id, "Lucie"))
        assert cursor.fetchone()[0] == 3  # boosted by 3 from a fresh insert

    binding = db.get_learned_sender(user_id, "team.com")
    assert binding['classification'] == "kid_relevant"

    grouped = db.list_sender_kid_bindings_grouped(user_id)
    assert grouped[0]['default_kid'] == "Lucie"


def test_propagate_kid_correction_noop_same_kid(db):
    user_id = _make_user(db)
    item = {'source_email_id': 'gmail-1', 'source_sender': 'coach@team.com'}
    summary = db.propagate_kid_correction(user_id, item, "Jack", "Jack")
    assert summary == {
        'entities_decremented': 0, 'entities_boosted': 0, 'sender_bound': 0,
        'activities_updated': 0, 'binding_written': 0,
    }


def test_propagate_kid_correction_missing_args(db):
    summary = db.propagate_kid_correction(None, {}, "Jack", "Lucie")
    assert summary['entities_decremented'] == 0


# ============ event_entities / entity_links ============

def test_create_entity_and_get_entities_for_user(db):
    user_id = _make_user(db)
    entity_id = db.create_entity(user_id, "Soccer practice", "event",
                                  event_date="2026-08-01", org_domain="team.com",
                                  kids=["Jack", "Lucie"], activity_type="sports",
                                  block_key="event|2026-08-01|team.com")
    assert entity_id

    rows = db.get_entities_for_user(user_id)
    assert len(rows) == 1
    assert rows[0]['title'] == "Soccer practice"
    assert rows[0]['entity_kind'] == "event"
    assert json.loads(rows[0]['kids']) == ["Jack", "Lucie"]

    filtered = db.get_entities_for_user(user_id, entity_kind="task")
    assert filtered == []

    by_block = db.get_entities_for_user(user_id, block_key="event|2026-08-01|team.com")
    assert len(by_block) == 1


def test_accumulate_entity_unions_kids_and_fills_nulls(db):
    user_id = _make_user(db)
    entity_id = db.create_entity(user_id, "Soccer", "event", kids=["Jack"])

    db.accumulate_entity(entity_id, title="Soccer practice (longer)",
                          event_date="2026-08-02", org_domain="team.com",
                          kids=["Lucie", "family"],
                          source_email_ids=["gmail-1"])

    row = db.get_entities_for_user(user_id)[0]
    assert row['title'] == "Soccer practice (longer)"
    assert row['event_date'] == "2026-08-02"
    assert row['org_domain'] == "team.com"
    assert sorted(json.loads(row['kids'])) == ["Jack", "Lucie"]
    assert json.loads(row['source_email_ids']) == ["gmail-1"]
    assert row['mention_count'] == 2

    # A second date never overwrites the first (COALESCE-fill only).
    db.accumulate_entity(entity_id, event_date="2026-09-09")
    row = db.get_entities_for_user(user_id)[0]
    assert row['event_date'] == "2026-08-02"


def test_accumulate_entity_missing_entity_is_noop(db):
    db.accumulate_entity("does-not-exist", title="X")  # must not raise


def test_update_entity_date_overwrites_and_reblocks(db):
    user_id = _make_user(db)
    entity_id = db.create_entity(user_id, "Soccer", "event",
                                  event_date="2026-08-01",
                                  block_key="event|2026-08-01|team.com",
                                  source_email_ids=["gmail-1"])

    db.update_entity_date(entity_id, "2026-08-15T10:00:00", source_email_id="gmail-2")

    row = db.get_entities_for_user(user_id)[0]
    assert row['event_date'] == "2026-08-15"
    assert row['block_key'] == "event|2026-08-15|team.com"
    assert sorted(json.loads(row['source_email_ids'])) == ["gmail-1", "gmail-2"]


def test_update_entity_date_empty_date_is_noop(db):
    user_id = _make_user(db)
    entity_id = db.create_entity(user_id, "Soccer", "event", event_date="2026-08-01")
    db.update_entity_date(entity_id, "")
    row = db.get_entities_for_user(user_id)[0]
    assert row['event_date'] == "2026-08-01"


def test_set_entity_block_key(db):
    user_id = _make_user(db)
    entity_id = db.create_entity(user_id, "Soccer", "event")
    db.set_entity_block_key(entity_id, "event|2026-08-01|team.com")
    row = db.get_entities_for_user(user_id)[0]
    assert row['block_key'] == "event|2026-08-01|team.com"


def test_link_item_to_entity_creates_link_and_sets_canonical_id(db):
    user_id = _make_user(db)
    entity_id = db.create_entity(user_id, "Soccer", "event")
    event_id = _insert_event(db, user_id)

    created = db.link_item_to_entity(entity_id, user_id, "event", event_id)
    assert created is True

    links = db.get_links_for_entity(entity_id)
    assert len(links) == 1
    assert links[0]['item_id'] == event_id
    assert links[0]['item_kind'] == "event"

    row = _fetch_one_dict(db, 'pending_events', 'event_id', event_id)
    assert row['canonical_id'] == entity_id

    # Idempotent: linking the same row again returns False (already linked).
    created_again = db.link_item_to_entity(entity_id, user_id, "event", event_id)
    assert created_again is False


def test_link_item_to_entity_repoints_to_new_entity(db):
    user_id = _make_user(db)
    entity_a = db.create_entity(user_id, "Soccer A", "event")
    entity_b = db.create_entity(user_id, "Soccer B", "event")
    event_id = _insert_event(db, user_id)

    db.link_item_to_entity(entity_a, user_id, "event", event_id)
    db.link_item_to_entity(entity_b, user_id, "event", event_id)

    links = db.get_links_for_entity(entity_b)
    assert len(links) == 1
    assert db.get_links_for_entity(entity_a) == []

    row = _fetch_one_dict(db, 'pending_events', 'event_id', event_id)
    assert row['canonical_id'] == entity_b


def test_get_links_for_entity_empty(db):
    assert db.get_links_for_entity("does-not-exist") == []


# ============ extracted_entities (upsert / list / count) ============

def test_upsert_extracted_entity_creates_then_increments(db):
    user_id = _make_user(db)
    db.add_child(user_id, name="Jack")

    entity_id = db.upsert_extracted_entity(user_id, "Jack", "person", "Coach Bob",
                                            role_hint="coach", source_email_id="gmail-1")
    assert entity_id

    entities = db.list_entities_for_child(user_id, "Jack")
    assert len(entities) == 1
    assert entities[0]['mention_count'] == 1
    assert entities[0]['name'] == "Coach Bob"

    entity_id_2 = db.upsert_extracted_entity(user_id, "Jack", "person", "coach bob",
                                              source_email_id="gmail-2")
    assert entity_id_2 == entity_id

    entities = db.list_entities_for_child(user_id, "Jack")
    assert len(entities) == 1
    assert entities[0]['mention_count'] == 2
    assert entities[0]['source_email_id'] == "gmail-2"


def test_upsert_extracted_entity_invalid_inputs_return_empty(db):
    user_id = _make_user(db)
    assert db.upsert_extracted_entity(user_id, "Jack", "person", "") == ''
    assert db.upsert_extracted_entity(user_id, "Jack", "not_a_real_kind", "X") == ''
    assert db.upsert_extracted_entity(user_id, "Jack", "person", "   ") == ''


def test_upsert_extracted_entity_multi_kid_fanout(db):
    user_id = _make_user(db)
    db.add_child(user_id, name="Jack")
    db.add_child(user_id, name="Lucie")

    entity_id = db.upsert_extracted_entity(user_id, "Jack,Lucie", "activity", "Soccer")
    assert entity_id

    jack_entities = db.list_entities_for_child(user_id, "Jack")
    lucie_entities = db.list_entities_for_child(user_id, "Lucie")
    assert len(jack_entities) == 1
    assert len(lucie_entities) == 1
    assert jack_entities[0]['name'] == "Soccer"
    assert lucie_entities[0]['name'] == "Soccer"


def test_list_entities_for_child_filters_by_type_and_orders(db):
    user_id = _make_user(db)
    db.add_child(user_id, name="Jack")
    id_a = db.upsert_extracted_entity(user_id, "Jack", "person", "Coach Bob")
    db.upsert_extracted_entity(user_id, "Jack", "place", "The Gym")
    db.upsert_extracted_entity(user_id, "Jack", "person", "Coach Bob")  # bump mention_count

    people = db.list_entities_for_child(user_id, "Jack", entity_type="person")
    assert len(people) == 1
    assert people[0]['id'] == id_a
    assert people[0]['mention_count'] == 2

    everything = db.list_entities_for_child(user_id, "Jack")
    assert len(everything) == 2


def test_count_entities_for_child(db):
    user_id = _make_user(db)
    db.add_child(user_id, name="Jack")
    db.upsert_extracted_entity(user_id, "Jack", "person", "Coach Bob")
    db.upsert_extracted_entity(user_id, "Jack", "person", "Ms. Smith")
    db.upsert_extracted_entity(user_id, "Jack", "place", "The Gym")

    counts = db.count_entities_for_child(user_id, "Jack")
    assert counts == {'person': 2, 'place': 1}


def test_count_entities_for_child_no_entities(db):
    user_id = _make_user(db)
    assert db.count_entities_for_child(user_id, "Jack") == {}


# ============ scan_jobs ============

def test_create_and_get_scan_job(db):
    user_id = _make_user(db)
    job_id = db.create_scan_job(user_id)
    assert job_id

    job = db.get_scan_job(job_id)
    assert job['user_id'] == user_id
    assert job['status'] == 'pending'
    assert job['results'] is None
    assert job['completed_at'] is None


def test_get_scan_job_missing(db):
    assert db.get_scan_job("does-not-exist") is None


def test_update_scan_job_complete_sets_results_and_completed_at(db):
    user_id = _make_user(db)
    job_id = db.create_scan_job(user_id)

    db.update_scan_job(job_id, "complete", results={"found": 3})

    job = db.get_scan_job(job_id)
    assert job['status'] == 'complete'
    assert job['results'] == {"found": 3}
    assert job['completed_at'] is not None


def test_update_scan_job_failed_sets_error(db):
    user_id = _make_user(db)
    job_id = db.create_scan_job(user_id)

    db.update_scan_job(job_id, "failed", error="boom")

    job = db.get_scan_job(job_id)
    assert job['status'] == 'failed'
    assert job['error'] == "boom"
    assert job['completed_at'] is not None


def test_update_scan_job_in_progress_leaves_completed_at_null(db):
    user_id = _make_user(db)
    job_id = db.create_scan_job(user_id)

    db.update_scan_job(job_id, "in_progress")

    job = db.get_scan_job(job_id)
    assert job['status'] == 'in_progress'
    assert job['completed_at'] is None


# test_get_latest_scan_results_returns_most_recent_complete,
# test_get_latest_scan_results_ignores_incomplete_and_resultless,
# test_get_latest_scan_results_no_jobs and test_cleanup_scan_jobs_removes_
# old_rows removed 2026-09-19 (Postgres-twin restore session).
# get_latest_scan_results and cleanup_scan_jobs were both removed from
# database.py 2026-09-16 ("Retire legacy scan and repair paths",
# `739bf224`, which also deleted templates/scan_preview.html -- the
# Inbox Scan Preview feature these methods served). scan_jobs the table
# is still live; only these two maintenance/read methods are gone.

# ============ pdf_retry_queue ============

def test_enqueue_and_list_pdf_retry(db):
    user_id = _make_user(db)
    db.enqueue_pdf_retry(user_id, "gmail-1")
    db.enqueue_pdf_retry(user_id, "gmail-2")

    ids = db.list_pdf_retry(user_id)
    assert ids == ["gmail-1", "gmail-2"]


def test_enqueue_pdf_retry_is_idempotent_does_not_reset_attempts(db):
    user_id = _make_user(db)
    db.enqueue_pdf_retry(user_id, "gmail-1")
    db.bump_pdf_retry(user_id, "gmail-1")
    db.bump_pdf_retry(user_id, "gmail-1")

    db.enqueue_pdf_retry(user_id, "gmail-1")  # re-enqueue must not reset attempts

    row = _fetch_one_dict(db, 'pdf_retry_queue', 'gmail_id', 'gmail-1')
    assert row['attempts'] == 2


def test_enqueue_pdf_retry_missing_args_is_noop(db):
    db.enqueue_pdf_retry(None, None)  # must not raise


def test_list_pdf_retry_respects_max_attempts_cap(db):
    user_id = _make_user(db)
    db.enqueue_pdf_retry(user_id, "under-cap")
    db.enqueue_pdf_retry(user_id, "over-cap")
    for _ in range(3):
        db.bump_pdf_retry(user_id, "over-cap")

    ids = db.list_pdf_retry(user_id, max_attempts=3)
    assert ids == ["under-cap"]


def test_list_pdf_retry_no_user(db):
    assert db.list_pdf_retry(None) == []


def test_bump_pdf_retry_increments_attempts_and_last_attempt_at(db):
    user_id = _make_user(db)
    db.enqueue_pdf_retry(user_id, "gmail-1")

    db.bump_pdf_retry(user_id, "gmail-1")

    row = _fetch_one_dict(db, 'pdf_retry_queue', 'gmail_id', 'gmail-1')
    assert row['attempts'] == 1
    assert row['last_attempt_at'] is not None


def test_dequeue_pdf_retry_removes_row(db):
    user_id = _make_user(db)
    db.enqueue_pdf_retry(user_id, "gmail-1")

    db.dequeue_pdf_retry(user_id, "gmail-1")

    assert db.list_pdf_retry(user_id) == []


# ============ camp_backfill_queue + camp email selection ============

def test_list_camp_email_ids_unions_events_and_processed(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Camp event",
                   source_email_id="gmail-camp-1", activity_type="camp")
    db.mark_email_processed("gmail-camp-2", "Sign up for Camp Sunshine",
                            "info@campsunshine.com", user_id=user_id)
    db.mark_email_processed("gmail-not-camp", "Weekly newsletter",
                            "school@school.org", user_id=user_id)

    ids = set(db.list_camp_email_ids(user_id))
    assert ids == {"gmail-camp-1", "gmail-camp-2"}


def test_list_camp_email_ids_no_user(db):
    assert db.list_camp_email_ids(None) == []


def test_list_camp_users_counts_and_orders_busiest_first(db):
    user_a = _make_user(db)
    user_b = _make_user(db)
    _insert_event(db, user_a, title="Camp A1", source_email_id="a1", activity_type="camp")
    _insert_event(db, user_a, title="Camp A2", source_email_id="a2", activity_type="camp")
    _insert_event(db, user_b, title="Camp B1", source_email_id="b1", activity_type="camp")

    rows = db.list_camp_users()
    by_id = {r[0]: r[2] for r in rows}
    assert by_id[user_a] == 2
    assert by_id[user_b] == 1
    assert rows[0][0] == user_a  # busiest first


def test_list_camp_emails_with_meta_dedupes_by_gmail_id(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Camp event", source_email_id="gmail-camp-1",
                  activity_type="camp", source_sender="camp@campsunshine.com",
                  source_subject="Welcome to Camp Sunshine")
    db.mark_email_processed("gmail-camp-1", "Welcome to Camp Sunshine",
                            "camp@campsunshine.com", user_id=user_id)

    rows = db.list_camp_emails_with_meta(user_id)
    assert len(rows) == 1
    assert rows[0][0] == "gmail-camp-1"


def test_list_camp_emails_with_meta_no_user(db):
    assert db.list_camp_emails_with_meta(None) == []


def test_enqueue_claim_mark_camp_backfill_full_flow(db):
    user_id = _make_user(db)
    db.enqueue_camp_backfill(user_id, "gmail-1")
    db.enqueue_camp_backfill(user_id, "gmail-2")

    batch = db.claim_camp_backfill_batch(limit=10)
    claimed_ids = {gid for _, gid in batch}
    assert claimed_ids == {"gmail-1", "gmail-2"}

    row = _fetch_one_dict(db, 'camp_backfill_queue', 'gmail_id', 'gmail-1')
    assert row['attempts'] == 1
    assert row['status'] == 'pending'

    db.mark_camp_backfill(user_id, "gmail-1", "done")
    row = _fetch_one_dict(db, 'camp_backfill_queue', 'gmail_id', 'gmail-1')
    assert row['status'] == 'done'

    counts = db.camp_backfill_counts()
    assert counts['done'] == 1
    assert counts['pending'] == 1
    assert counts['total'] == 2


def test_enqueue_camp_backfill_idempotent(db):
    user_id = _make_user(db)
    db.enqueue_camp_backfill(user_id, "gmail-1")
    db.enqueue_camp_backfill(user_id, "gmail-1")  # must not raise / duplicate

    row = _fetch_one_dict(db, 'camp_backfill_queue', 'gmail_id', 'gmail-1')
    assert row is not None


def test_claim_camp_backfill_batch_respects_attempt_cap(db):
    user_id = _make_user(db)
    db.enqueue_camp_backfill(user_id, "stalled")
    for _ in range(3):
        db.claim_camp_backfill_batch(limit=10)  # bumps attempts each time

    batch = db.claim_camp_backfill_batch(limit=10)
    assert batch == []

    counts = db.camp_backfill_counts()
    assert counts['stalled'] == 1
    assert counts['pending'] == 0


def test_camp_backfill_counts_empty(db):
    counts = db.camp_backfill_counts()
    assert counts == {'pending': 0, 'done': 0, 'error': 0, 'stalled': 0, 'total': 0}


def test_reset_camp_backfill_clears_queue(db):
    user_id = _make_user(db)
    db.enqueue_camp_backfill(user_id, "gmail-1")
    db.enqueue_camp_backfill(user_id, "gmail-2")

    db.reset_camp_backfill()

    counts = db.camp_backfill_counts()
    assert counts['total'] == 0


def test_backfill_child_programs_from_camp_converts_csv_to_programs(db):
    user_id = _make_user(db)
    child_id = db.add_child(user_id, name="Jack", camp="Camp Sunshine, Camp Rivers")

    n = db.backfill_child_programs_from_camp()
    assert n == 1

    child = _fetch_one_dict(db, 'children', 'id', child_id)
    programs = json.loads(child['programs'])
    assert programs == [
        {'name': 'Camp Sunshine', 'type': 'day_camp'},
        {'name': 'Camp Rivers', 'type': 'day_camp'},
    ]


def test_backfill_child_programs_from_camp_skips_already_backfilled(db):
    user_id = _make_user(db)
    db.add_child(user_id, name="Jack", camp="Camp Sunshine")
    db.backfill_child_programs_from_camp()

    n = db.backfill_child_programs_from_camp()  # second run: nothing left to do
    assert n == 0


# ============ pending_form_submissions ============

def test_stash_and_consume_pending_form(db):
    token = uuid.uuid4().hex
    ok = db.stash_pending_form(token, "/some/target", {"field": "value"})
    assert ok is True

    result = db.consume_pending_form(token)
    assert result == {'target_url': "/some/target", 'form_data': {"field": "value"}}


def test_consume_pending_form_is_single_use(db):
    token = uuid.uuid4().hex
    db.stash_pending_form(token, "/some/target", {"a": 1})

    first = db.consume_pending_form(token)
    assert first is not None

    second = db.consume_pending_form(token)
    assert second is None


def test_consume_pending_form_missing_token(db):
    assert db.consume_pending_form("does-not-exist") is None


def test_consume_pending_form_expired_returns_none_but_still_deletes(db):
    token = uuid.uuid4().hex
    db.stash_pending_form(token, "/some/target", {"a": 1})

    placeholder = '?' if isinstance(db, Database) else '%s'
    old_dt = (datetime.now(timezone.utc) - timedelta(minutes=30)).replace(tzinfo=None)
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE pending_form_submissions SET created_at = {placeholder} "
            f"WHERE token = {placeholder}",
            (old_dt, token),
        )

    assert db.consume_pending_form(token, max_age_minutes=15) is None

    # Deleted even though expired (single-use, no indefinite-retry leak).
    row = _fetch_one_dict(db, 'pending_form_submissions', 'token', token)
    assert row is None


def test_stash_pending_form_defaults_empty_form_data(db):
    token = uuid.uuid4().hex
    db.stash_pending_form(token, "/some/target", None)
    result = db.consume_pending_form(token)
    assert result == {'target_url': "/some/target", 'form_data': {}}


def test_cleanup_expired_pending_forms_deletes_old_rows(db):
    old_token = uuid.uuid4().hex
    fresh_token = uuid.uuid4().hex
    db.stash_pending_form(old_token, "/old", {})
    db.stash_pending_form(fresh_token, "/fresh", {})

    placeholder = '?' if isinstance(db, Database) else '%s'
    old_dt = (datetime.now(timezone.utc) - timedelta(minutes=30)).replace(tzinfo=None)
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE pending_form_submissions SET created_at = {placeholder} "
            f"WHERE token = {placeholder}",
            (old_dt, old_token),
        )

    deleted = db.cleanup_expired_pending_forms(max_age_minutes=15)
    assert deleted == 1

    assert _fetch_one_dict(db, 'pending_form_submissions', 'token', old_token) is None
    assert _fetch_one_dict(db, 'pending_form_submissions', 'token', fresh_token) is not None


def test_cleanup_expired_pending_forms_no_expired_rows(db):
    db.stash_pending_form(uuid.uuid4().hex, "/fresh", {})
    assert db.cleanup_expired_pending_forms(max_age_minutes=15) == 0


# ============ survey (in-digest school-recap survey) ============

def test_mark_survey_answered_and_get_survey_state(db):
    user_id = _make_user(db)
    ok = db.mark_survey_answered(user_id, "yes",
                                  days_per_kid={"family": ["mon", "wed"]})
    assert ok is True

    state = db.get_survey_state(user_id)
    assert state['answer'] == "yes"
    assert state['days_per_kid'] == {"family": ["mon", "wed"]}
    assert state['answered_at'] is not None
    assert state['dismissed_at'] is None


def test_mark_survey_answered_rejects_invalid_answer(db):
    user_id = _make_user(db)
    ok = db.mark_survey_answered(user_id, "maybe")
    assert ok is False

    state = db.get_survey_state(user_id)
    assert state['answer'] is None


def test_mark_survey_answered_no_days_per_kid(db):
    user_id = _make_user(db)
    db.mark_survey_answered(user_id, "no")
    state = db.get_survey_state(user_id)
    assert state['answer'] == "no"
    assert state['days_per_kid'] is None


def test_mark_survey_dismissed(db):
    user_id = _make_user(db)
    ok = db.mark_survey_dismissed(user_id)
    assert ok is True

    state = db.get_survey_state(user_id)
    assert state['dismissed_at'] is not None
    assert state['answer'] is None


def test_get_survey_state_missing_user(db):
    state = db.get_survey_state("does-not-exist")
    assert state == {'answered_at': None, 'dismissed_at': None,
                      'answer': None, 'days_per_kid': None}


# ============ grade advance ============

def test_advance_child_grade_increments_and_stamps_confirmed(db):
    user_id = _make_user(db)
    child_id = db.add_child(user_id, name="Jack", grade=3)

    new_grade = db.advance_child_grade(child_id)
    assert new_grade == 4

    row = _fetch_one_dict(db, 'children', 'id', child_id)
    assert int(row['grade']) == 4     # raw column: TEXT on Postgres (0059)
    assert row['current_grade'] is not None
    assert row['grade_confirmed_at'] is not None


def test_advance_child_grade_refuses_top_grade(db):
    user_id = _make_user(db)
    child_id = db.add_child(user_id, name="Jack", grade=12)
    assert db.advance_child_grade(child_id) is None


def test_advance_child_grade_refuses_sentinel_negative(db):
    user_id = _make_user(db)
    child_id = db.add_child(user_id, name="Jack", grade=-2)
    assert db.advance_child_grade(child_id) is None


def test_advance_child_grade_missing_child(db):
    assert db.advance_child_grade("does-not-exist") is None


def test_plan_grade_advance_for_child_normal_advance(db):
    child = {'id': 'c1', 'name': 'Jack Smith', 'grade': 3, 'school': 'PS 1'}
    plan = db.plan_grade_advance_for_child(child, now=datetime(2026, 9, 1))
    assert plan['skipped'] is False
    assert plan['new_grade'] == 4
    assert plan['old_grade'] == 3
    assert plan['first_name'] == 'Jack'


def test_plan_grade_advance_for_child_skips_unknown_grade(db):
    child = {'id': 'c1', 'name': 'Jack', 'grade': None}
    plan = db.plan_grade_advance_for_child(child, now=datetime(2026, 9, 1))
    assert plan['skipped'] is True
    assert plan['skip_reason'] == 'grade_unknown'


def test_plan_grade_advance_for_child_skips_already_advanced_this_season(db):
    recent = (datetime(2026, 9, 1) - timedelta(days=30)).strftime('%Y-%m-%d %H:%M:%S')
    child = {'id': 'c1', 'name': 'Jack', 'grade': 3, 'grade_advanced_at': recent}
    plan = db.plan_grade_advance_for_child(child, now=datetime(2026, 9, 1))
    assert plan['skipped'] is True
    assert plan['skip_reason'] == 'already_advanced_this_season'


def test_plan_grade_advance_for_child_nameless_returns_none(db):
    child = {'id': 'c1', 'name': '', 'grade': 3}
    assert db.plan_grade_advance_for_child(child, now=datetime(2026, 9, 1)) is None


def test_plan_grade_advance_for_child_at_top_grade(db):
    child = {'id': 'c1', 'name': 'Jack', 'grade': 12}
    plan = db.plan_grade_advance_for_child(child, now=datetime(2026, 9, 1))
    assert plan['skipped'] is True
    assert plan['skip_reason'] == 'at_top_grade'


def test_execute_grade_advance_for_child_applies_plan(db):
    user_id = _make_user(db)
    child_id = db.add_child(user_id, name="Jack", grade=3)
    child_row = _fetch_one_dict(db, 'children', 'id', child_id)
    plan = db.plan_grade_advance_for_child(dict(child_row), now=datetime(2026, 9, 1))

    ok = db.execute_grade_advance_for_child(plan)
    assert ok is True

    row = _fetch_one_dict(db, 'children', 'id', child_id)
    # children.grade is INTEGER on SQLite and TEXT on Postgres (migration
    # 0059): a raw read returns 4 and '4'. The app coerces on its own reads.
    assert str(row['grade']) == '4'
    assert row['grade_advanced_at'] is not None


def test_execute_grade_advance_for_child_noop_on_skipped_plan(db):
    plan = {'skipped': True, 'child_id': 'c1', 'new_grade': 4}
    assert db.execute_grade_advance_for_child(plan) is False


def test_execute_grade_advance_for_child_noop_on_none_plan(db):
    assert db.execute_grade_advance_for_child(None) is False


# ============ critic/judge review sweeps + demote/restore ============

def test_get_renderable_items_for_critic_sweep_splits_across_bins(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Event 1")
    _insert_action(db, user_id, task="Action 1")

    out = db.get_renderable_items_for_critic_sweep(user_id, limit=40)
    assert len(out['events']) == 1
    assert len(out['actions']) == 1


def test_get_renderable_items_for_critic_sweep_excludes_reviewed(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id, title="Event 1")
    db.mark_event_critic_reviewed(user_id, event_id)

    out = db.get_renderable_items_for_critic_sweep(user_id, limit=40)
    assert out['events'] == []


def test_get_renderable_items_for_critic_sweep_rejects_bad_marker_col(db):
    user_id = _make_user(db)
    out = db.get_renderable_items_for_critic_sweep(
        user_id, marker_col="hidden_at; DROP TABLE users")
    assert out == {'events': [], 'actions': []}


def test_get_renderable_items_for_critic_sweep_zero_limit(db):
    user_id = _make_user(db)
    assert db.get_renderable_items_for_critic_sweep(user_id, limit=0) == \
        {'events': [], 'actions': []}


def test_get_renderable_items_for_critic_sweep_judge_marker(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id, title="Event 1")
    db.mark_event_critic_reviewed(user_id, event_id)  # critic done, judge not

    out = db.get_renderable_items_for_critic_sweep(
        user_id, marker_col="judge_reviewed_at")
    assert len(out['events']) == 1


def test_count_unreviewed_renderable_items(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id, title="Event 1")
    _insert_action(db, user_id, task="Action 1")
    assert db.count_unreviewed_renderable_items(user_id) == 2

    db.mark_event_critic_reviewed(user_id, event_id)
    assert db.count_unreviewed_renderable_items(user_id) == 1


def test_mark_event_and_action_critic_reviewed(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id)
    item_id = _insert_action(db, user_id)

    assert db.mark_event_critic_reviewed(user_id, event_id) is True
    assert db.mark_action_critic_reviewed(user_id, item_id) is True

    ev = _fetch_one_dict(db, 'pending_events', 'event_id', event_id)
    ac = _fetch_one_dict(db, 'action_items', 'item_id', item_id)
    assert ev['critic_reviewed_at'] is not None
    assert ac['critic_reviewed_at'] is not None


def test_mark_event_and_action_judge_reviewed(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id)
    item_id = _insert_action(db, user_id)

    assert db.mark_event_judge_reviewed(user_id, event_id) is True
    assert db.mark_action_judge_reviewed(user_id, item_id) is True

    ev = _fetch_one_dict(db, 'pending_events', 'event_id', event_id)
    ac = _fetch_one_dict(db, 'action_items', 'item_id', item_id)
    assert ev['judge_reviewed_at'] is not None
    assert ac['judge_reviewed_at'] is not None


def test_mark_event_critic_reviewed_missing_row_returns_false(db):
    user_id = _make_user(db)
    assert db.mark_event_critic_reviewed(user_id, "does-not-exist") is False


def test_demote_and_restore_event_date(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id, start_time="2026-08-01 10:00:00",
                             end_time="2026-08-01 11:00:00")

    demoted = db.demote_event_dateless(user_id, event_id)
    assert demoted is True

    row = _fetch_one_dict(db, 'pending_events', 'event_id', event_id)
    assert row['start_time'] == ''
    assert row['end_time'] is None
    assert row['demoted_start_time'] == "2026-08-01 10:00:00"
    assert row['demoted_end_time'] == "2026-08-01 11:00:00"
    assert row['critic_reviewed_at'] is not None

    restored = db.restore_event_date(user_id, event_id)
    assert restored is True

    row = _fetch_one_dict(db, 'pending_events', 'event_id', event_id)
    assert row['start_time'] == "2026-08-01 10:00:00"
    assert row['end_time'] == "2026-08-01 11:00:00"
    assert row['demoted_start_time'] is None
    assert row['demoted_end_time'] is None


def test_demote_event_dateless_second_demote_does_not_overwrite_stash(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id, start_time="2026-08-01 10:00:00",
                             end_time="2026-08-01 11:00:00")
    db.demote_event_dateless(user_id, event_id)
    db.demote_event_dateless(user_id, event_id)  # re-demote: stash unchanged

    row = _fetch_one_dict(db, 'pending_events', 'event_id', event_id)
    assert row['demoted_start_time'] == "2026-08-01 10:00:00"


def test_restore_event_date_noop_when_not_demoted(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id)
    assert db.restore_event_date(user_id, event_id) is False


def test_demote_and_restore_action_date(db):
    user_id = _make_user(db)
    item_id = _insert_action(db, user_id, deadline="2026-08-01")

    demoted = db.demote_action_dateless(user_id, item_id)
    assert demoted is True

    row = _fetch_one_dict(db, 'action_items', 'item_id', item_id)
    assert row['deadline'] is None
    assert row['demoted_deadline'] == "2026-08-01"
    assert row['critic_reviewed_at'] is not None

    restored = db.restore_action_date(user_id, item_id)
    assert restored is True

    row = _fetch_one_dict(db, 'action_items', 'item_id', item_id)
    assert row['deadline'] == "2026-08-01"
    assert row['demoted_deadline'] is None


def test_restore_action_date_noop_when_not_demoted(db):
    user_id = _make_user(db)
    item_id = _insert_action(db, user_id)
    assert db.restore_action_date(user_id, item_id) is False


# ============ hidden items (digest footer + judge-relevance surface) ============

def _hidden_ts():
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def test_get_hidden_judge_relevance_rows(db):
    """The cross-backend bug this test used to PIN is fixed on both backends
    (2026-08-02): the action_items query selected a source_sender column that
    table has never had, so it raised, the shared try/except swallowed it, and
    action-item judge-relevance hides never surfaced here. The judge over-drop
    remediation has to see those rows, so both halves now run in their own
    connection and BOTH kinds come back."""
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Hidden Event",
                   hidden_at=_hidden_ts(), hidden_reason='judge_relevance')
    _insert_event(db, user_id, title="Other Hidden Event",
                   hidden_at=_hidden_ts(), hidden_reason='family_noise')
    _insert_action(db, user_id, task="Hidden Action",
                   hidden_at=_hidden_ts(), hidden_reason='judge_relevance')

    rows = db.get_hidden_judge_relevance_rows(days=30)
    assert [r['kind'] for r in rows] == ['event', 'action']
    assert rows[0]['title'] == "Hidden Event"
    assert rows[1]['title'] == "Hidden Action"
    # An action has no sender column; its description mirrors _entity_in's
    # fallback (the task text) so the replayed detectors see the same input.
    assert rows[1]['sender'] == ''
    assert rows[1]['description'] == "Hidden Action"


def test_get_hidden_judge_relevance_rows_scoped_to_user(db):
    user_a = _make_user(db)
    user_b = _make_user(db)
    _insert_event(db, user_a, title="A's Event",
                   hidden_at=_hidden_ts(), hidden_reason='judge_relevance')
    _insert_event(db, user_b, title="B's Event",
                   hidden_at=_hidden_ts(), hidden_reason='judge_relevance')

    rows = db.get_hidden_judge_relevance_rows(days=30, user_id=user_a)
    assert len(rows) == 1
    assert rows[0]['title'] == "A's Event"


def test_get_hidden_topics_includes_topic_rematch_children(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Direct Judge Hide",
                   hidden_at=_hidden_ts(), hidden_reason='judge_relevance')
    _insert_event(db, user_id, title="Rematch Child",
                   hidden_at=_hidden_ts(), hidden_reason='judge_relevance:topic_rematch')
    _insert_event(db, user_id, title="Family Noise",
                   hidden_at=_hidden_ts(), hidden_reason='family_noise')

    topics = db.get_hidden_topics(user_id, days=30)
    titles = {t['title'] for t in topics}
    assert titles == {"Direct Judge Hide", "Rematch Child"}


def test_get_user_unhidden_topics(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Recovered Event",
                   user_unhidden_at=_hidden_ts())
    _insert_action(db, user_id, task="Recovered Action",
                   user_unhidden_at=_hidden_ts())
    _insert_event(db, user_id, title="Never Recovered")

    topics = db.get_user_unhidden_topics(user_id)
    titles = {t['title'] for t in topics}
    assert titles == {"Recovered Event", "Recovered Action"}


def test_mass_unhide_topic_rematch_dry_run_vs_execute(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id, title="Rematch Event",
                             hidden_at=_hidden_ts(),
                             hidden_reason='judge_relevance:topic_rematch')
    _insert_event(db, user_id, title="Plain Judge Hide",
                  hidden_at=_hidden_ts(), hidden_reason='judge_relevance')

    dry = db.mass_unhide_topic_rematch(execute=False)
    assert dry['count'] == 1
    assert dry['executed'] is False

    row = _fetch_one_dict(db, 'pending_events', 'event_id', event_id)
    assert row['hidden_at'] is not None  # dry run touched nothing

    result = db.mass_unhide_topic_rematch(execute=True)
    assert result['count'] == 1
    assert result['executed'] is True

    row = _fetch_one_dict(db, 'pending_events', 'event_id', event_id)
    assert row['hidden_at'] is None
    assert row['hidden_reason'] is None

    # The plain judge_relevance hide (not topic_rematch) must survive untouched.
    plain = db.get_hidden_judge_relevance_rows(days=30, user_id=user_id)
    assert len(plain) == 1
    assert plain[0]['title'] == "Plain Judge Hide"


def test_get_hidden_items_for_user_since_excludes_marketing_and_dismissed(db):
    user_id = _make_user(db)
    _insert_event(db, user_id, title="Hidden Visible", start_time="2026-08-01 10:00:00",
                  hidden_at=_hidden_ts(), hidden_reason='family_noise')
    _insert_event(db, user_id, title="Hidden Marketing",
                  hidden_at=_hidden_ts(), hidden_reason='marketing_sender')
    _insert_event(db, user_id, title="Hidden Dismissed",
                  hidden_at=_hidden_ts(), hidden_reason='family_noise',
                  dismissed_at=_hidden_ts())
    _insert_action(db, user_id, task="Hidden Action Visible",
                   hidden_at=_hidden_ts(), hidden_reason='family_noise')

    since = (datetime.now(timezone.utc) - timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
    out = db.get_hidden_items_for_user_since(user_id, since)

    event_titles = {e['title'] for e in out['events']}
    assert event_titles == {"Hidden Visible"}
    action_tasks = {a['task'] for a in out['actions']}
    assert action_tasks == {"Hidden Action Visible"}


def test_get_hidden_items_for_user_since_no_hidden_items(db):
    user_id = _make_user(db)
    since = (datetime.now(timezone.utc) - timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
    out = db.get_hidden_items_for_user_since(user_id, since)
    assert out == {'events': [], 'actions': []}


def test_plan_grade_advance_for_child_idempotent_with_real_db_stamp(db):
    """Regression: grade_advanced_at as read back from the DB is a real
    datetime object under Postgres (not the string SQLite returns) — the
    idempotence check must handle both without raising."""
    user_id = _make_user(db)
    child_id = db.add_child(user_id, name="Jack", grade=3)
    plan1 = db.plan_grade_advance_for_child(
        dict(_fetch_one_dict(db, 'children', 'id', child_id)))
    db.execute_grade_advance_for_child(plan1)

    child_row = dict(_fetch_one_dict(db, 'children', 'id', child_id))
    plan2 = db.plan_grade_advance_for_child(child_row)  # now() defaults to real now
    assert plan2['skipped'] is True
    assert plan2['skip_reason'] == 'already_advanced_this_season'


# ============ digest scheduling / billing-eligibility / misc ============

def test_claim_first_digest_wins_exactly_once(db):
    user_id = _make_user(db)
    assert db.claim_first_digest(user_id) is True
    assert db.claim_first_digest(user_id) is False  # already claimed


def test_claim_first_digest_no_user_id(db):
    assert db.claim_first_digest(None) is False


def test_release_first_digest_allows_reclaim(db):
    user_id = _make_user(db)
    db.claim_first_digest(user_id)
    assert db.release_first_digest(user_id) is True
    assert db.claim_first_digest(user_id) is True


def test_mark_and_unmark_roster_confirmed(db):
    user_id = _make_user(db)
    assert db.mark_roster_confirmed(user_id) is True
    row = _fetch_one_dict(db, 'users', 'id', user_id)
    assert row['roster_confirmed_at'] is not None

    assert db.unmark_roster_confirmed(user_id) is True
    row = _fetch_one_dict(db, 'users', 'id', user_id)
    assert row['roster_confirmed_at'] is None


def test_delete_user_removes_row_and_child_data(db):
    user_id = _make_user(db)
    child_id = db.add_child(user_id, name="Jack")
    event_id = _insert_event(db, user_id)

    deleted = db.delete_user(user_id)
    assert deleted is True
    assert db.get_user(user_id) is None
    assert _fetch_one_dict(db, 'children', 'id', child_id) is None
    assert _fetch_one_dict(db, 'pending_events', 'event_id', event_id) is None


def test_delete_user_missing_user_returns_false(db):
    assert db.delete_user("does-not-exist") is False


def test_delete_user_solo_household_deletes_household_row(db):
    """2026-07-26 fix (see the plan doc's MUST-FIX-BEFORE-CUTOVER writeup):
    households.primary_user_id REFERENCES users(id) NOT NULL, no ON DELETE
    clause, and every signed-up user has a household (create_user
    auto-creates a 1-person one). Deleting a solo household's only member
    also deletes the household — an empty container once the user is gone.
    Confirmed against BOTH backends now: SQLite no longer silently orphans
    the row, and Postgres's real FK enforcement no longer raises
    ForeignKeyViolation on this, the ordinary case."""
    user_id = _make_user(db)
    household_id = db.get_user(user_id)['household_id']

    deleted = db.delete_user(user_id)
    assert deleted is True
    assert db.get_user(user_id) is None
    assert db.fetch_household(household_id) is None


def test_delete_user_paired_partner_leaves_household_survives_untouched(db):
    """The non-primary member deleting their account must not disturb the
    shared household at all — the primary keeps their household, role, and
    data. This also exercises the realistic production shape: partner_id
    is built exactly like _handle_pair_callback (auth.py) builds a real
    invited partner — create_user() first (auto-creating partner_id's OWN
    solo household as its primary), then repointed into the shared
    household via update_user(household_id=...). That first solo household
    is abandoned but still extant, exactly like every real invited partner
    in production carries today; delete_user must clean IT up too (not
    just decline to touch the shared one), or the FK still blocks this
    exact delete under Postgres."""
    primary_id = _make_user(db)
    household_id = db.get_user(primary_id)['household_id']
    partner_id = _make_user(db)
    partner_stale_household_id = db.get_user(partner_id)['household_id']
    db.update_user(partner_id, household_id=household_id, role='partner')
    db.add_child(primary_id, name="Jack")

    deleted = db.delete_user(partner_id)
    assert deleted is True
    assert db.get_user(partner_id) is None

    hh = db.fetch_household(household_id)
    assert hh is not None
    assert hh['primary_user_id'] == primary_id
    primary_row = db.get_user(primary_id)
    assert primary_row is not None
    assert primary_row['role'] == 'primary'
    assert len(db.get_user_children(primary_id)) == 1

    # The partner's own abandoned solo household (from before pairing) is
    # cleaned up too — it's an orphan with no members, not the shared one.
    assert db.fetch_household(partner_stale_household_id) is None


def test_delete_user_paired_primary_leaves_partner_promoted(db):
    """HARD INVARIANT (per the hub's product decision): deleting a shared
    household out from under an active second parent must be IMPOSSIBLE.
    When the PRIMARY deletes their account, the remaining partner is
    promoted to primary and keeps their household, kids, and data. Billing
    tier is deliberately left untouched — cancel_subscription_on_account_
    delete (billing.py) already alerts the founder to review it by hand."""
    primary_id = _make_user(db)
    household_id = db.get_user(primary_id)['household_id']
    partner_id = _make_user(db)
    db.update_user(partner_id, household_id=household_id, role='partner')
    db.add_child(partner_id, name="Lucie")

    deleted = db.delete_user(primary_id)
    assert deleted is True
    assert db.get_user(primary_id) is None

    hh = db.fetch_household(household_id)
    assert hh is not None, "household must survive — a live second parent depends on it"
    assert hh['primary_user_id'] == partner_id
    assert hh['billing_tier'] == 'individual'  # untouched, not auto-reverted

    partner_row = db.get_user(partner_id)
    assert partner_row is not None
    assert partner_row['role'] == 'primary'
    assert partner_row['household_id'] == household_id
    assert len(db.get_user_children(partner_id)) == 1


def test_delete_user_no_current_household_id_still_cleans_up_owned_household(db):
    """The household lookup is keyed on households.primary_user_id, NOT
    users.household_id — so even if a user's household_id has been nulled
    out (or was never set), a household row where they're still the
    recorded primary is found and cleaned up. Confirms the fix isn't
    accidentally scoped too narrowly to "their current household" only."""
    user_id = _make_user(db)
    original_household_id = db.get_user(user_id)['household_id']
    placeholder = '?' if isinstance(db, Database) else '%s'
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE users SET household_id = NULL WHERE id = {placeholder}",
            (user_id,))

    deleted = db.delete_user(user_id)
    assert deleted is True
    assert db.get_user(user_id) is None
    assert db.fetch_household(original_household_id) is None


def test_delete_user_cancels_own_open_household_invite(db):
    """2026-07-31 fix: an invite this user sent (as inviter) that's still
    open — nobody accepted or cancelled it yet — must not survive as a
    dangling, still-clickable pointer into a household whose inviter just
    disappeared. delete_user cancels it."""
    inviter_id = _make_user(db)
    household_id = db.get_user(inviter_id)['household_id']
    invite = db.create_household_invite(household_id, inviter_id,
                                        'partner@example.com', 'Partner')

    deleted = db.delete_user(inviter_id)
    assert deleted is True

    after = db.fetch_household_invite_by_token(invite['token'])
    if isinstance(db, Database):
        assert after is not None        # row itself survives (audit trail)
        assert after['cancelled_at'] is not None
        assert after['accepted_at'] is None
    else:
        # Postgres: inviter_user_id / household_id are enforced foreign
        # keys, so a row naming a deleted inviter cannot survive. What
        # matters is the same: the link is not left open and clickable.
        assert after is None or after['cancelled_at'] is not None


def test_delete_user_leaves_accepted_household_invite_untouched(db):
    """An ALREADY-ACCEPTED invite is resolved historical audit trail, not a
    dangling live pointer — delete_user must not touch it even when the
    original inviter is later deleted."""
    inviter_id = _make_user(db)
    household_id = db.get_user(inviter_id)['household_id']
    partner_id = _make_user(db)
    invite = db.create_household_invite(household_id, inviter_id,
                                        'partner@example.com', 'Partner')
    db.mark_household_invite_accepted(invite['id'], partner_id)

    db.delete_user(inviter_id)

    after = db.fetch_household_invite_by_token(invite['token'])
    if isinstance(db, Database):
        assert after is not None
        assert after['accepted_at'] is not None
        assert after['cancelled_at'] is None    # untouched
    else:
        # Postgres cannot keep a row whose inviter_user_id is gone; the
        # partner's account and membership never depended on it.
        assert after is None or after['accepted_at'] is not None
    assert db.get_user(partner_id) is not None


def test_delete_solo_user_with_open_invite_removes_the_household_too(db):
    """Deleting the last member of a household deletes the household row.
    On Postgres household_invites.household_id is an enforced FK, so the
    household's invites must be cleared first or the DELETE is refused."""
    uid = _make_user(db)
    household_id = db.get_user(uid)['household_id']
    db.create_household_invite(household_id, uid, 'friend@example.com', 'Friend')
    db.create_household_invite(household_id, uid, 'other@example.com', 'Other')

    assert db.delete_user(uid) is True
    assert db.get_user(uid) is None
    assert db.fetch_household(household_id) is None


def test_delete_primary_keeps_household_and_partners_other_references(db):
    """Paired primary deleted: the partner is promoted and keeps the
    household. Rows in the partner's own lists that point at the deleted
    account (a co-parent row linked to it, an assignment to its parent row)
    must not block the delete."""
    owner = _make_user(db)
    partner = _make_user(db)
    hh = db.get_user(owner)['household_id']
    db.update_user(partner, household_id=hh, role='partner')
    owner_parent = _insert_digest_parent(db, owner, display_name='Owner')
    # partner's own list names the owner's ACCOUNT as a recipient
    partner_parent = _insert_digest_parent(db, partner, display_name='Owner too',
                                           user_account_id=owner)
    db.set_item_assignment(owner, 'event', 'e-owner', owner_parent)
    # an assignment the partner made TO the owner's parent row
    db.set_item_assignment(partner, 'event', 'e-partner', owner_parent,
                           assigned_by=partner_parent)
    invite = db.create_household_invite(hh, owner, 'x@example.com', 'X')
    db.mark_household_invite_accepted(invite['id'], partner)

    assert db.delete_user(owner) is True
    assert db.get_user(owner) is None
    survivor = db.get_user(partner)
    assert survivor['role'] == 'primary'
    assert db.fetch_household(hh)['primary_user_id'] == partner
    with db._connection() as conn:
        cur = conn.cursor()
        marker = '?' if isinstance(db, Database) else '%s'
        # the partner's assignment row survives, unassigned (raw read: the
        # public getter joins digest_parents, so it hides a parentless row)
        cur.execute("SELECT parent_id, assigned_by FROM item_assignments "
                    "WHERE item_id = 'e-partner'")
        assert tuple(cur.fetchone()) == (None, partner_parent)
        cur.execute("SELECT count(*) FROM item_assignments "
                    "WHERE item_id = 'e-owner'")
        assert cur.fetchone()[0] == 0
        cur.execute(f"SELECT user_account_id FROM digest_parents "
                    f"WHERE parent_id = {marker}", (partner_parent,))
        assert cur.fetchone()[0] is None


def test_delete_user_clears_observation_links(db):
    """obs_links has no user_id of its own and FKs both observations and
    radar_items, so it has to go before them."""
    uid = _make_user(db)
    marker = '?' if isinstance(db, Database) else '%s'
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(f"INSERT INTO radar_items (item_id, user_id, kind, title, status) "
                    f"VALUES ({marker},{marker},'event','Picnic','open')",
                    ('ri-1', uid))
        cur.execute(f"INSERT INTO observations (obs_id, user_id) "
                    f"VALUES ({marker},{marker})", ('ob-1', uid))
        cur.execute(f"INSERT INTO obs_links (link_id, obs_id, item_id, decision) "
                    f"VALUES ({marker},{marker},{marker},'match')",
                    ('ol-1', 'ob-1', 'ri-1'))

    assert db.delete_user(uid) is True
    with db._connection() as conn:
        cur = conn.cursor()
        for table in ('radar_items', 'observations', 'obs_links'):
            cur.execute(f"SELECT count(*) FROM {table}")
            assert cur.fetchone()[0] == 0, table


def _make_orphaned_household(db_, with_other_member=False):
    """Build a household whose primary_user_id no longer resolves to a
    users row — the exact class this repair tool targets. Deletes the
    primary_user_id row directly (bypassing delete_user's own cleanup) so
    the household is left genuinely orphaned, mirroring how the OLD, unfixed
    admin_delete_user actually produced these in production."""
    primary_id = _make_user(db_)
    household_id = db_.get_user(primary_id)['household_id']
    other_id = None
    if with_other_member:
        other_id = _make_user(db_)
        db_.update_user(other_id, household_id=household_id, role='partner')
    placeholder = '?' if isinstance(db_, Database) else '%s'
    if not isinstance(db_, Database):
        # households.primary_user_id REFERENCES users(id) is enforced on
        # Postgres, so an orphaned household cannot be created there at all
        # (this scan can only ever come back empty). SQLite-only scenario.
        pytest.skip('Postgres enforces households.primary_user_id; '
                    'orphaned households cannot exist')
    with db_._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(f"DELETE FROM users WHERE id = {placeholder}", (primary_id,))
    return household_id, primary_id, other_id


def test_find_orphaned_households_no_other_member_plans_deactivate(db):
    household_id, primary_id, _ = _make_orphaned_household(db)
    _make_user(db)   # a normal, healthy household — must not appear in the scan

    found = db.find_orphaned_households()
    ids = {f['household_id']: f for f in found}
    assert household_id in ids
    rec = ids[household_id]
    assert rec['primary_user_id'] == primary_id
    assert rec['other_members'] == []
    assert rec['planned_action'] == 'deactivate'


def test_find_orphaned_households_with_other_member_plans_promote(db):
    household_id, primary_id, other_id = _make_orphaned_household(db, with_other_member=True)

    found = db.find_orphaned_households()
    ids = {f['household_id']: f for f in found}
    rec = ids[household_id]
    assert [m['id'] for m in rec['other_members']] == [other_id]
    assert rec['planned_action'] == 'promote_member'


def test_find_orphaned_households_is_read_only(db):
    """Dry-run scan performs zero writes — the household row is untouched."""
    household_id, _, _ = _make_orphaned_household(db)
    before = db.fetch_household(household_id)

    db.find_orphaned_households()

    after = db.fetch_household(household_id)
    assert after == before


def test_repair_orphaned_household_deactivates_solo(db):
    household_id, primary_id, _ = _make_orphaned_household(db)

    result = db.repair_orphaned_household(household_id)
    assert result == {'household_id': household_id, 'action': 'deactivate'}

    hh = db.fetch_household(household_id)
    assert hh is not None, "must NEVER hard-delete — repair must stay reversible"
    assert hh['is_active'] == 0
    assert hh['primary_user_id'] == primary_id   # left as historical fact, not rewritten


def test_repair_orphaned_household_promotes_remaining_member(db):
    household_id, primary_id, other_id = _make_orphaned_household(db, with_other_member=True)
    db.add_child(other_id, name="Jack")

    result = db.repair_orphaned_household(household_id)
    assert result == {'household_id': household_id, 'action': 'promote_member',
                      'new_primary_user_id': other_id}

    hh = db.fetch_household(household_id)
    assert hh is not None
    assert hh['primary_user_id'] == other_id
    assert (hh['is_active'] is None) or (hh['is_active'] == 1)
    other_row = db.get_user(other_id)
    assert other_row['role'] == 'primary'
    assert len(db.get_user_children(other_id)) == 1


def test_repair_orphaned_household_noop_when_not_actually_orphaned(db):
    user_id = _make_user(db)
    household_id = db.get_user(user_id)['household_id']

    result = db.repair_orphaned_household(household_id)
    assert result is None
    hh = db.fetch_household(household_id)
    assert hh['primary_user_id'] == user_id   # untouched


def test_repair_orphaned_household_noop_when_missing(db):
    assert db.repair_orphaned_household('does-not-exist') is None


def test_get_users_due_for_digest(db):
    user_id = _make_user(db)
    db.update_user(user_id, onboarding_complete=1, digest_time="07:00")
    other_user = _make_user(db)
    db.update_user(other_user, onboarding_complete=1, digest_time="19:00")

    due = db.get_users_due_for_digest(datetime(2026, 8, 1, 7, 0))
    assert len(due) == 1
    assert due[0]['id'] == user_id


def test_get_users_due_for_digest_skips_incomplete_onboarding(db):
    user_id = _make_user(db)
    db.update_user(user_id, digest_time="07:00")  # onboarding_complete left 0

    due = db.get_users_due_for_digest(datetime(2026, 8, 1, 7, 0))
    assert due == []


def _set_user_column(db_, user_id, **cols):
    placeholder = '?' if isinstance(db_, Database) else '%s'
    with db_._connection() as conn:
        cursor = conn.cursor()
        for col, val in cols.items():
            cursor.execute(
                f"UPDATE users SET {col} = {placeholder} WHERE id = {placeholder}",
                (val, user_id))


def test_get_abandoned_billing_eligible_users(db):
    user_id = _make_user(db)
    db.update_user(user_id, onboarding_complete=1)
    old_created = (datetime.now(timezone.utc) - timedelta(hours=48)).strftime('%Y-%m-%d %H:%M:%S')
    _set_user_column(db, user_id, created_at=old_created)

    eligible = db.get_abandoned_billing_eligible_users()
    assert len(eligible) == 1
    assert eligible[0]['id'] == user_id


def test_get_abandoned_billing_eligible_users_excludes_recent_signup(db):
    user_id = _make_user(db)
    db.update_user(user_id, onboarding_complete=1)
    # created_at defaults to "now" — well within the 24h window.
    assert db.get_abandoned_billing_eligible_users() == []


def test_get_abandoned_billing_eligible_users_excludes_already_paying(db):
    user_id = _make_user(db)
    db.update_user(user_id, onboarding_complete=1)
    old_created = (datetime.now(timezone.utc) - timedelta(hours=48)).strftime('%Y-%m-%d %H:%M:%S')
    _set_user_column(db, user_id, created_at=old_created, stripe_customer_id="cus_123")

    assert db.get_abandoned_billing_eligible_users() == []


def test_mark_abandoned_billing_email_sent(db):
    user_id = _make_user(db)
    db.update_user(user_id, onboarding_complete=1)
    old_created = (datetime.now(timezone.utc) - timedelta(hours=48)).strftime('%Y-%m-%d %H:%M:%S')
    _set_user_column(db, user_id, created_at=old_created)

    db.mark_abandoned_billing_email_sent(user_id)

    assert db.get_abandoned_billing_eligible_users() == []


def test_disengaged_winback_segment_ranks_zero_opens_first(db):
    user_a = _make_user(db)
    user_b = _make_user(db)
    db.update_user(user_a, grandfathered=1)
    db.update_user(user_b, grandfathered=1)

    db.log_digest(5, 3, "<html>a</html>", user_id=user_a)
    db.log_digest(5, 3, "<html>b</html>", user_id=user_b)
    log_id = db.get_user_digest_history(user_b, limit=1)[0]['id']
    placeholder = '?' if isinstance(db, Database) else '%s'
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE digest_history SET opened_at = CURRENT_TIMESTAMP WHERE id = {placeholder}",
            (log_id,))

    result = db.disengaged_winback_segment(days_back=21)
    assert result['open_data_available'] is True
    by_email_opened = {s['email']: s['opened'] for s in result['segment']}
    a_email = db.get_user(user_a)['email']
    b_email = db.get_user(user_b)['email']
    assert by_email_opened[a_email] == 0
    assert by_email_opened[b_email] == 1
    # Zero-open user ranks before the opened user.
    emails_in_order = [s['email'] for s in result['segment']]
    assert emails_in_order.index(a_email) < emails_in_order.index(b_email)


def test_disengaged_winback_segment_excludes_emails(db):
    user_id = _make_user(db)
    db.update_user(user_id, grandfathered=1)
    email = db.get_user(user_id)['email']

    result = db.disengaged_winback_segment(days_back=21, exclude_emails=[email])
    assert result['segment'] == []


def test_disengaged_winback_segment_excludes_inactive_and_non_paying(db):
    user_id = _make_user(db)  # not grandfathered, no subscription, no trial
    result = db.disengaged_winback_segment(days_back=21)
    emails = {s['email'] for s in result['segment']}
    assert db.get_user(user_id)['email'] not in emails


def test_is_user_entitled_matrix(db):
    """Both backends must agree on "entitled" — they build the predicate from
    the same entitlement.entitled_sql() template, only the clock expression
    differs. (2026-07-29 entitlement send gate.)"""
    from datetime import datetime as _dt, timedelta as _td

    paying = _make_user(db)
    db.update_user_billing(paying, stripe_subscription_id='sub_dual')
    assert db.is_user_entitled(paying) is True

    gf = _make_user(db)
    db.update_user(gf, grandfathered=1)
    assert db.is_user_entitled(gf) is True

    in_trial = _make_user(db)
    db.update_user(in_trial,
                   trial_ends_at=(_dt.now() + _td(days=5)).isoformat(' '))
    assert db.is_user_entitled(in_trial) is True

    expired = _make_user(db)
    db.update_user(expired,
                   trial_ends_at=(_dt.now() - _td(days=30)).isoformat(' '))
    assert db.is_user_entitled(expired) is False

    no_trial = _make_user(db)   # NULL trial_ends_at, no sub, not grandfathered
    assert db.is_user_entitled(no_trial) is False


def test_is_user_entitled_unknown_user_fails_open(db):
    assert db.is_user_entitled('no-such-user-id') is True


def test_get_digest_content(db):
    user_id = _make_user(db)
    db.log_digest(5, 3, "<html>hi</html>", user_id=user_id)
    log_id = db.get_user_digest_history(user_id, limit=1)[0]['id']
    content = db.get_digest_content(log_id)
    assert content == "<html>hi</html>"


def test_get_digest_content_scoped_to_wrong_user_returns_none(db):
    user_id = _make_user(db)
    other_user = _make_user(db)
    db.log_digest(5, 3, "<html>hi</html>", user_id=user_id)
    log_id = db.get_user_digest_history(user_id, limit=1)[0]['id']
    assert db.get_digest_content(log_id, user_id=other_user) is None
    assert db.get_digest_content(log_id, user_id=user_id) == "<html>hi</html>"


def test_get_digest_content_missing(db):
    assert db.get_digest_content(999999) is None


def test_verify_ownership_true_and_false(db):
    user_id = _make_user(db)
    other_user = _make_user(db)
    child_id = db.add_child(user_id, name="Jack")

    assert db.verify_ownership('children', child_id, user_id) is True
    assert db.verify_ownership('children', child_id, other_user) is False


def test_verify_ownership_missing_record(db):
    user_id = _make_user(db)
    assert db.verify_ownership('children', 'does-not-exist', user_id) is False


def test_verify_ownership_rejects_disallowed_table(db):
    user_id = _make_user(db)
    with pytest.raises(ValueError):
        db.verify_ownership('users', user_id, user_id)


def test_ensure_owner_parent_creates_and_is_idempotent(db):
    user_id = _make_user(db)
    parent_id = db.ensure_owner_parent(user_id)
    assert parent_id

    again = db.ensure_owner_parent(user_id)
    assert again == parent_id


def test_add_label_parent(db):
    user_id = _make_user(db)
    parent_id = db.add_label_parent(user_id, "  Grandma  ")
    assert parent_id

    row = _fetch_one_dict(db, 'digest_parents', 'parent_id', parent_id)
    assert row['display_name'] == "Grandma"
    assert row['kind'] == "label"


def test_add_label_parent_empty_name_returns_none(db):
    user_id = _make_user(db)
    assert db.add_label_parent(user_id, "   ") is None


# ============ get_user_by_phone ============

def test_get_user_by_phone(db):
    user_id = _make_user(db)
    db.update_user(user_id, phone="+15551234567")
    user = db.get_user_by_phone("+15551234567")
    assert user['id'] == user_id


def test_get_user_by_phone_no_match(db):
    assert db.get_user_by_phone("+15559999999") is None


def test_get_user_by_phone_empty_input(db):
    assert db.get_user_by_phone("") is None


# ============ upsert_discovered_kid ============

def test_upsert_discovered_kid_creates_then_merges(db):
    user_id = _make_user(db)
    kid_id = db.upsert_discovered_kid(user_id, "Jack", inferred_school="PS 1",
                                       sample_subjects=["Subject A"])
    assert kid_id

    row = _fetch_one_dict(db, 'discovered_kids', 'id', kid_id)
    assert row['mention_count'] == 1
    assert row['inferred_school'] == "PS 1"

    kid_id_2 = db.upsert_discovered_kid(user_id, "jack", sample_subjects=["Subject B"])
    assert kid_id_2 == kid_id

    row = _fetch_one_dict(db, 'discovered_kids', 'id', kid_id)
    assert row['mention_count'] == 2
    assert json.loads(row['sample_subjects']) == ["Subject A", "Subject B"]


def test_upsert_discovered_kid_does_not_reopen_dismissed(db):
    user_id = _make_user(db)
    kid_id = db.upsert_discovered_kid(user_id, "Jack")
    placeholder = '?' if isinstance(db, Database) else '%s'
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE discovered_kids SET status = 'dismissed' WHERE id = {placeholder}",
            (kid_id,))

    kid_id_2 = db.upsert_discovered_kid(user_id, "Jack")
    assert kid_id_2 == kid_id
    row = _fetch_one_dict(db, 'discovered_kids', 'id', kid_id)
    assert row['mention_count'] == 1  # unchanged — never reopened


def test_upsert_discovered_kid_empty_name(db):
    user_id = _make_user(db)
    assert db.upsert_discovered_kid(user_id, "  ") == ''


# ============ claude_calls (record_claude_call / get_claude_spend_rollup) ============

def test_record_claude_call_and_get_spend_rollup(db):
    user_id = _make_user(db)
    db.record_claude_call("claude_parser", "claude-sonnet-4-6",
                          input_tokens=100, output_tokens=50, user_id=user_id)
    db.record_claude_call("claude_parser", "claude-sonnet-4-6",
                          input_tokens=200, output_tokens=75, user_id=user_id)
    db.record_claude_call("smart_scanner", "claude-sonnet-4-6",
                          input_tokens=10, output_tokens=5, user_id=user_id)

    rollup = db.get_claude_spend_rollup(days=7)
    by_caller = {r['caller']: r for r in rollup}
    assert by_caller['claude_parser']['calls'] == 2
    assert by_caller['claude_parser']['input_tokens'] == 300
    assert by_caller['claude_parser']['output_tokens'] == 125
    assert by_caller['smart_scanner']['calls'] == 1
    # Ordered by total tokens desc.
    assert rollup[0]['caller'] == 'claude_parser'


def test_record_claude_call_missing_caller_is_noop(db):
    db.record_claude_call("", "claude-sonnet-4-6")  # must not raise
    assert db.get_claude_spend_rollup(days=7) == []


def test_get_claude_spend_rollup_excludes_old_calls(db):
    db.record_claude_call("claude_parser", "claude-sonnet-4-6", input_tokens=1)
    placeholder = '?' if isinstance(db, Database) else '%s'
    old_dt = datetime.now(timezone.utc) - timedelta(days=30)
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE claude_calls SET called_at = {placeholder}",
            (old_dt.replace(tzinfo=None),))

    assert db.get_claude_spend_rollup(days=7) == []


# ============ get_sender_history_entities ============

def test_get_sender_history_entities(db):
    user_id = _make_user(db)
    db.mark_email_processed("gmail-1", "Soccer practice", "coach@team.com",
                            user_id=user_id)
    db.upsert_extracted_entity(user_id, "Jack", "person", "Coach Bob",
                               source_email_id="gmail-1")

    rows = db.get_sender_history_entities(user_id, days=180)
    assert len(rows) == 1
    assert rows[0]['sender'] == "coach@team.com"
    assert rows[0]['child_name'] == "Jack"


def test_get_sender_history_entities_no_user(db):
    assert db.get_sender_history_entities(None) == []


def test_get_sender_history_entities_drops_unmatched_source_email(db):
    user_id = _make_user(db)
    # No processed_emails row for gmail-2 -> inner join drops it.
    db.upsert_extracted_entity(user_id, "Jack", "person", "Coach Bob",
                               source_email_id="gmail-2")
    assert db.get_sender_history_entities(user_id, days=180) == []


# ============ class_life_history ============

def test_upsert_and_get_class_life_entry(db):
    user_id = _make_user(db)
    db.add_child(user_id, name="Jack")
    entry_id = db.upsert_class_life_entry(
        user_id, "Jack", "Jack had a great week in art class.",
        headline_phrase="Great week in art", source_email_id="gmail-1",
        source_subject="Weekly Newsletter")
    assert entry_id

    entries = db.get_class_life_for_week(user_id, days=7)
    assert len(entries) == 1
    assert entries[0]['narrative'] == "Jack had a great week in art class."


def test_upsert_class_life_entry_dedups_by_source_email(db):
    user_id = _make_user(db)
    db.add_child(user_id, name="Jack")
    id1 = db.upsert_class_life_entry(user_id, "Jack", "First version",
                                     source_email_id="gmail-1")
    id2 = db.upsert_class_life_entry(user_id, "Jack", "Updated version",
                                     source_email_id="gmail-1")
    assert id1 == id2

    entries = db.get_class_life_for_week(user_id, days=7)
    assert len(entries) == 1
    assert entries[0]['narrative'] == "Updated version"


def test_upsert_class_life_entry_empty_narrative_returns_empty(db):
    user_id = _make_user(db)
    assert db.upsert_class_life_entry(user_id, "Jack", "   ") == ''


def test_upsert_class_life_entry_generic_kid_returns_empty(db):
    user_id = _make_user(db)
    assert db.upsert_class_life_entry(user_id, "family", "Some narrative") == ''


def test_get_class_life_for_week_excludes_old_entries(db):
    user_id = _make_user(db)
    db.add_child(user_id, name="Jack")
    entry_id = db.upsert_class_life_entry(user_id, "Jack", "Old narrative",
                                          source_email_id="gmail-1")
    placeholder = '?' if isinstance(db, Database) else '%s'
    old_dt = (datetime.now(timezone.utc) - timedelta(days=30)).replace(tzinfo=None)
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE class_life_history SET created_at = {placeholder} WHERE id = {placeholder}",
            (old_dt, entry_id))

    assert db.get_class_life_for_week(user_id, days=7) == []


# ============ cleanup_old_records ============

def _backdate(db_, table, id_col, id_val, date_col, dt):
    placeholder = '?' if isinstance(db_, Database) else '%s'
    with db_._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE {table} SET {date_col} = {placeholder} WHERE {id_col} = {placeholder}",
            (dt, id_val))


def test_cleanup_old_records_removes_old_processed_emails(db):
    user_id = _make_user(db)
    db.mark_email_processed("gmail-1", "Subject", "sender@x.com", user_id=user_id)
    old_dt = (datetime.now(timezone.utc) - timedelta(days=60)).replace(tzinfo=None)
    _backdate(db, 'processed_emails', 'email_id', 'gmail-1', 'processed_at', old_dt)

    db.cleanup_old_records(days=30, user_id=user_id)

    assert _fetch_one_dict(db, 'processed_emails', 'email_id', 'gmail-1') is None


def test_cleanup_old_records_keeps_future_unconfirmed_events(db):
    user_id = _make_user(db)
    future = (datetime.now(timezone.utc) + timedelta(days=30)).strftime('%Y-%m-%d %H:%M:%S')
    event_id = _insert_event(db, user_id, start_time=future, confirmed=0)

    db.cleanup_old_records(days=30, user_id=user_id)

    assert _fetch_one_dict(db, 'pending_events', 'event_id', event_id) is not None


def test_cleanup_old_records_removes_past_unconfirmed_events(db):
    user_id = _make_user(db)
    past = (datetime.now(timezone.utc) - timedelta(days=10)).strftime('%Y-%m-%d %H:%M:%S')
    event_id = _insert_event(db, user_id, start_time=past, confirmed=0)

    db.cleanup_old_records(days=30, user_id=user_id)

    assert _fetch_one_dict(db, 'pending_events', 'event_id', event_id) is None


def test_cleanup_old_records_removes_old_completed_action(db):
    user_id = _make_user(db)
    old_done_at = (datetime.now(timezone.utc) - timedelta(days=60)).strftime('%Y-%m-%d %H:%M:%S')
    item_id = _insert_action(db, user_id, done=1, done_at=old_done_at)

    db.cleanup_old_records(days=30, user_id=user_id)

    assert _fetch_one_dict(db, 'action_items', 'item_id', item_id) is None


def test_cleanup_old_records_no_user_scopes_globally(db):
    user_id = _make_user(db)
    db.mark_email_processed("gmail-1", "Subject", "sender@x.com", user_id=user_id)
    old_dt = (datetime.now(timezone.utc) - timedelta(days=60)).replace(tzinfo=None)
    _backdate(db, 'processed_emails', 'email_id', 'gmail-1', 'processed_at', old_dt)

    db.cleanup_old_records(days=30)  # no user_id -> global cleanup

    assert _fetch_one_dict(db, 'processed_emails', 'email_id', 'gmail-1') is None


# ============ gate_day_stats ============

def test_gate_day_stats(db):
    user_id = _make_user(db)
    day = "2026-08-01"
    _insert_digest_history(db, user_id, sent_at=f"{day} 10:00:00")
    hold_id = db.create_held_digest(user_id, "x@example.com", "reasons", "<html></html>",
                                    status='alerted')
    _set_held_digest_fields(db, hold_id, created_at=f"{day} 09:00:00")

    stats = db.gate_day_stats(day)
    assert stats['sent'] == 1
    assert stats['alerted'] == 1


def test_gate_day_stats_defaults_to_yesterday(db):
    stats = db.gate_day_stats()
    assert set(stats.keys()) == {'sent', 'alerted', 'held', 'released'}


# ============ get_user_priorities / set_user_priorities ============

def test_set_and_get_user_priorities(db):
    user_id = _make_user(db)
    db.set_user_priorities(user_id, priorities=["soccer", "  piano  "],
                           watch_keywords=["urgent"], skip_topics=["spam"])

    prefs = db.get_user_priorities(user_id)
    assert prefs['priorities'] == ["soccer", "piano"]
    assert prefs['watch_keywords'] == ["urgent"]
    assert prefs['skip_topics'] == ["spam"]


def test_set_user_priorities_partial_update_leaves_others_unset(db):
    user_id = _make_user(db)
    db.set_user_priorities(user_id, priorities=["soccer"])
    db.set_user_priorities(user_id, watch_keywords=["urgent"])

    prefs = db.get_user_priorities(user_id)
    assert prefs['priorities'] == ["soccer"]
    assert prefs['watch_keywords'] == ["urgent"]


def test_get_user_priorities_missing_user(db):
    prefs = db.get_user_priorities("does-not-exist")
    assert prefs == {'priorities': [], 'watch_keywords': [], 'skip_topics': []}


def test_set_user_priorities_all_none_is_noop(db):
    user_id = _make_user(db)
    db.set_user_priorities(user_id)  # must not raise
    prefs = db.get_user_priorities(user_id)
    assert prefs == {'priorities': [], 'watch_keywords': [], 'skip_topics': []}


# ============ delete_reparse_targets ============

def test_delete_reparse_targets_removes_unprotected_rows(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id, source_email_id="gmail-1", confirmed=0)
    item_id = _insert_action(db, user_id, source_email_id="gmail-1", done=0)

    events_deleted, actions_deleted = db.delete_reparse_targets(user_id, "gmail-1")
    assert events_deleted == 1
    assert actions_deleted == 1
    assert _fetch_one_dict(db, 'pending_events', 'event_id', event_id) is None
    assert _fetch_one_dict(db, 'action_items', 'item_id', item_id) is None


def test_delete_reparse_targets_protects_confirmed_event(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id, source_email_id="gmail-1", confirmed=1)

    events_deleted, _ = db.delete_reparse_targets(user_id, "gmail-1")
    assert events_deleted == 0
    assert _fetch_one_dict(db, 'pending_events', 'event_id', event_id) is not None


def test_delete_reparse_targets_protects_done_action(db):
    user_id = _make_user(db)
    item_id = _insert_action(db, user_id, source_email_id="gmail-1", done=1)

    _, actions_deleted = db.delete_reparse_targets(user_id, "gmail-1")
    assert actions_deleted == 0
    assert _fetch_one_dict(db, 'action_items', 'item_id', item_id) is not None


def test_delete_reparse_targets_missing_args(db):
    assert db.delete_reparse_targets(None, "gmail-1") == (0, 0)


# ============ attribution_corrections / classification_outcomes ============

def test_log_attribution_correction(db):
    user_id = _make_user(db)
    event_id = _insert_event(db, user_id)
    db.log_attribution_correction(user_id, event_id, "event", "gmail-1",
                                  "School.org", "child_name",
                                  from_value="Jack", to_value="Lucie",
                                  parser_confidence_at_time=0.8,
                                  sender_lock_applied=True)

    row = _fetch_one_dict(db, 'attribution_corrections', 'item_id', event_id)
    assert row['sender_domain'] == "school.org"
    assert row['from_value'] == "Jack"
    assert row['to_value'] == "Lucie"
    assert row['sender_lock_applied'] == 1


def test_log_classification_outcome_dedups(db):
    user_id = _make_user(db)
    db.log_classification_outcome(user_id, "gmail-1", "School.org", "kid_relevant",
                                  classifier_confidence=0.9, items_extracted_count=2)
    db.log_classification_outcome(user_id, "gmail-1", "School.org", "skip")  # dup, ignored

    row = _fetch_one_dict(db, 'classification_outcomes', 'source_email_id', 'gmail-1')
    assert row['classifier_decision'] == "kid_relevant"  # first write wins


def test_resolve_classification_outcomes_buckets_confirmed(db):
    user_id = _make_user(db)
    db.log_classification_outcome(user_id, "gmail-1", "school.org", "kid_relevant",
                                  items_extracted_count=1)
    item_id = _insert_action(db, user_id, source_email_id="gmail-1",
                             done=1, done_at="2020-01-01 00:00:00")
    placeholder = '?' if isinstance(db, Database) else '%s'
    old_dt = (datetime.now(timezone.utc) - timedelta(days=10)).replace(tzinfo=None)
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE classification_outcomes SET created_at = {placeholder} "
            f"WHERE source_email_id = {placeholder}",
            (old_dt, "gmail-1"))

    summary = db.resolve_classification_outcomes(observation_days=7)
    assert summary['rows_resolved'] == 1
    assert summary['confirmed'] == 1

    row = _fetch_one_dict(db, 'classification_outcomes', 'source_email_id', 'gmail-1')
    assert row['user_action'] == 'confirmed'
    assert row['observation_window_closed_at'] is not None


def test_resolve_classification_outcomes_no_action_when_nothing_extracted(db):
    user_id = _make_user(db)
    db.log_classification_outcome(user_id, "gmail-1", "school.org", "skip",
                                  items_extracted_count=0)
    placeholder = '?' if isinstance(db, Database) else '%s'
    old_dt = (datetime.now(timezone.utc) - timedelta(days=10)).replace(tzinfo=None)
    with db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE classification_outcomes SET created_at = {placeholder}",
            (old_dt,))

    summary = db.resolve_classification_outcomes(observation_days=7)
    assert summary['no_action'] == 1


def test_resolve_classification_outcomes_skips_recent_rows(db):
    user_id = _make_user(db)
    db.log_classification_outcome(user_id, "gmail-1", "school.org", "kid_relevant",
                                  items_extracted_count=1)
    # created_at defaults to "now" — inside the observation window, not yet resolved.
    summary = db.resolve_classification_outcomes(observation_days=7)
    assert summary['rows_resolved'] == 0


# ============ preview mode ============

def test_set_and_clear_preview_mode(db):
    user_id = _make_user(db)
    assert db.set_preview_mode(user_id, until="2026-09-01") is True

    row = _fetch_one_dict(db, 'users', 'id', user_id)
    assert row['preview_until'] == "2026-09-01"
    assert row['preview_started_at'] is not None

    assert db.clear_preview_mode(user_id) is True
    row = _fetch_one_dict(db, 'users', 'id', user_id)
    assert row['preview_until'] is None


def test_set_preview_mode_defaults_to_always(db):
    user_id = _make_user(db)
    db.set_preview_mode(user_id)
    row = _fetch_one_dict(db, 'users', 'id', user_id)
    assert row['preview_until'] == 'always'


def test_set_preview_mode_stamps_started_at_once(db):
    user_id = _make_user(db)
    db.set_preview_mode(user_id, until="2026-09-01")
    first = _fetch_one_dict(db, 'users', 'id', user_id)['preview_started_at']

    db.set_preview_mode(user_id, until="2026-10-01")
    second = _fetch_one_dict(db, 'users', 'id', user_id)['preview_started_at']
    assert str(first) == str(second)


def test_set_preview_mode_no_user_id(db):
    assert db.set_preview_mode(None) is False


def test_is_previewing_always(db):
    user_id = _make_user(db)
    db.set_preview_mode(user_id, until="always")
    assert db.is_previewing(user_id) is True


def test_is_previewing_date_not_yet_expired(db):
    user_id = _make_user(db)
    db.set_preview_mode(user_id, until="2026-12-31")
    assert db.is_previewing(user_id, today_iso="2026-08-01") is True


def test_is_previewing_date_expired(db):
    user_id = _make_user(db)
    db.set_preview_mode(user_id, until="2026-01-01")
    assert db.is_previewing(user_id, today_iso="2026-08-01") is False


def test_is_previewing_no_preview_set(db):
    user_id = _make_user(db)
    assert db.is_previewing(user_id) is False


def test_is_previewing_no_user_id(db):
    assert db.is_previewing(None) is False


def test_list_previewing_users(db):
    user_a = _make_user(db)
    user_b = _make_user(db)
    db.set_preview_mode(user_a, until="always")

    rows = db.list_previewing_users()
    assert len(rows) == 1
    assert rows[0]['id'] == user_a


def test_list_previewing_users_empty(db):
    _make_user(db)
    assert db.list_previewing_users() == []


# ============ texting_beta_requests ============

def test_record_texting_beta_request_creates_then_refreshes(db):
    ok = db.record_texting_beta_request("Parent@Example.com", "+15551234567")
    assert ok is True

    row = _fetch_one_dict(db, 'texting_beta_requests', 'phone', '+15551234567')
    assert row['email'] == "parent@example.com"
    first_requested_at = row['requested_at']

    ok2 = db.record_texting_beta_request("new@example.com", "+15551234567")
    assert ok2 is True
    row = _fetch_one_dict(db, 'texting_beta_requests', 'phone', '+15551234567')
    assert row['email'] == "new@example.com"  # refreshed, not duplicated


# ============ detected_camps_restore ============

def test_detected_camps_restore_dry_run_and_execute(db):
    user_id = _make_user(db)
    db.upsert_detected_camp(user_id, "campmohawk.com", camp_name="Camp Mohawk")
    db.upsert_detected_camp(user_id, "spam-domain.com", camp_name="Spam Domain")
    db.dismiss_detected_camp(user_id, "campmohawk.com")
    db.dismiss_detected_camp(user_id, "spam-domain.com")

    def keepable_fn(domain, camp_name, signals):
        return 'camp' in domain  # only campmohawk.com qualifies

    dry = db.detected_camps_restore(keepable_fn, execute=False)
    assert dry['count'] == 1
    assert dry['matched'][0]['domain'] == "campmohawk.com"
    assert dry['executed'] is False

    # Dry run touched nothing.
    still_dismissed = db.get_detected_camps(user_id, include_dismissed=True)
    assert all(c['dismissed_at'] is not None for c in still_dismissed
               if c['domain'] == "campmohawk.com")

    result = db.detected_camps_restore(keepable_fn, execute=True)
    assert result['count'] == 1
    assert result['executed'] is True

    active = db.get_detected_camps(user_id)
    assert {c['domain'] for c in active} == {"campmohawk.com"}
    # spam-domain.com stays dismissed.
    everything = db.get_detected_camps(user_id, include_dismissed=True)
    spam_row = next(c for c in everything if c['domain'] == "spam-domain.com")
    assert spam_row['dismissed_at'] is not None


def test_detected_camps_restore_not_callable_returns_empty(db):
    out = db.detected_camps_restore("not-a-function")
    assert out == {'matched': [], 'count': 0, 'executed': False}


def test_update_user_accepts_the_same_columns_on_both_backends(db):
    """update_user silently drops any column not in its allow-list, so a
    column missing from one backend's list is a write that vanishes only
    there (onboarding_completed_at was missing from Postgres)."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent

    def allowed(src):
        m = re.search(r"def update_user\(self.*?allowed_fields = \[(.*?)\]",
                      (root / src).read_text(), re.S)
        return set(re.findall(r"'([^']+)'", m.group(1)))

    assert allowed('database.py') == allowed('database_pg.py')

    uid = _make_user(db)
    assert db.update_user(uid, onboarding_complete=1,
                          onboarding_completed_at='2026-08-15T10:00:00') is True
    stamped = db.get_user(uid)['onboarding_completed_at']
    assert stamped is not None and str(stamped).startswith('2026-08-15')


def test_machine_hidden_row_is_resurrected_by_its_rearrival_on_both_backends(
        db, monkeypatch):
    """DEDUP_RESURRECT_MACHINE_HIDES: a re-arrival that dedups onto a
    machine-hidden row makes it visible again (events and actions); a parent's
    dismissal still wins. Postgres had none of the seven call sites."""
    monkeypatch.setenv('DEDUP_RESURRECT_MACHINE_HIDES', '1')
    uid = _make_user(db)
    eid = db.add_pending_event('ev-1', 'Visiting Day', '2099-08-02 00:00:00',
                               user_id=uid, source_email_id='em-1')
    assert db.mark_event_hidden(uid, eid, 'judge_relevance')
    again = db.add_pending_event('ev-2', 'Visiting Day', '2099-08-02 00:00:00',
                                 user_id=uid, source_email_id='em-2')
    assert again == eid
    assert db.get_pending_event(eid)['hidden_at'] is None

    aid = db.add_action_item('ai-1', 'Return the form', uid,
                             source_email_id='em-1', item_type='action')
    assert db.mark_action_hidden(uid, aid, 'judge_relevance')
    assert db.add_action_item('ai-2', 'Return the form', uid,
                              source_email_id='em-1', item_type='action') == aid
    assert db.get_action_item(aid)['hidden_at'] is None
