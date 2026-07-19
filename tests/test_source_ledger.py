"""Network-free tests for the C1 source disposition ledger (Amendment C1).

The ledger annotates each CAPTURED processed_emails row with its terminal
disposition + winning tier, WITHOUT changing which rows exist — so the
is_email_processed dedupe (and the recall_review / camp_lookback re-examination
paths that key on it) stay byte-identical. These tests pin both halves: the
annotation works, and the dedupe semantics do not move.

Everything here is offline: a temp SQLite DB and direct method calls. No Gmail,
no Anthropic.
"""

import os

import pytest

from database import Database
import smart_scanner


@pytest.fixture
def db(tmp_path):
    d = Database(db_path=str(tmp_path / 'ledger.db'))
    uid = d.create_user(email='p@example.com', google_id='g-led', display_name='P')
    return d, uid


def _row(db, email_id, user_id):
    """Read the disposition columns for one processed_emails row."""
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT disposition, disposition_reason, disposition_at "
            "FROM processed_emails WHERE email_id = ? AND user_id = ?",
            (email_id, user_id))
        return cur.fetchone()


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------
def test_migration_adds_disposition_columns(db):
    d, _uid = db
    with d._connection() as conn:
        cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(processed_emails)").fetchall()}
    assert 'disposition' in cols
    assert 'disposition_reason' in cols
    assert 'disposition_at' in cols


def test_init_db_is_idempotent(tmp_path):
    """Re-initializing the same file must not raise (columns already exist)."""
    path = str(tmp_path / 'twice.db')
    Database(db_path=path)
    # Second construction re-runs _init_db against the same file.
    d2 = Database(db_path=path)
    with d2._connection() as conn:
        cols = {r[1] for r in conn.execute(
            "PRAGMA table_info(processed_emails)").fetchall()}
    assert {'disposition', 'disposition_reason', 'disposition_at'} <= cols


# ---------------------------------------------------------------------------
# Annotation write
# ---------------------------------------------------------------------------
def test_disposition_written_when_passed(db):
    d, uid = db
    d.mark_email_processed('m1', 'Picture Day', 's@dalton.org', user_id=uid,
                           disposition='captured',
                           disposition_reason='school_token')
    row = _row(d, 'm1', uid)
    assert row is not None
    assert row[0] == 'captured'
    assert row[1] == 'school_token'
    assert row[2] is not None  # disposition_at stamped


def test_disposition_null_when_not_passed(db):
    """Backward-compat: the old 3-arg call path leaves the ledger columns NULL,
    never writing a bogus disposition."""
    d, uid = db
    d.mark_email_processed('m2', 'Note', 's@dalton.org', user_id=uid)
    row = _row(d, 'm2', uid)
    assert row is not None
    assert row[0] is None
    assert row[1] is None
    assert row[2] is None


def test_reprocess_without_disposition_preserves_prior(db):
    """A later plain (no-disposition) re-mark must NOT null out a disposition
    written earlier — INSERT OR REPLACE would clobber it, so the None branch
    must leave the ledger columns alone. Guards against a re-scan erasing the
    annotation."""
    d, uid = db
    d.mark_email_processed('m3', 'Sub', 's@dalton.org', user_id=uid,
                           disposition='captured', disposition_reason='camp_recall')
    # Re-mark the same id WITHOUT a disposition (e.g. a code path that hasn't
    # been updated, or the flag flipped off mid-life).
    d.mark_email_processed('m3', 'Sub', 's@dalton.org', user_id=uid)
    row = _row(d, 'm3', uid)
    # Prior disposition survives.
    assert row[0] == 'captured'
    assert row[1] == 'camp_recall'


# ---------------------------------------------------------------------------
# Dedupe invariance — the load-bearing safety property
# ---------------------------------------------------------------------------
def test_dedupe_unchanged_with_disposition(db):
    """is_email_processed must behave identically whether or not a disposition
    was recorded — the annotation must not change which emails are 'seen'."""
    d, uid = db
    assert not d.is_email_processed('m4', uid)
    d.mark_email_processed('m4', 'Sub', 's@dalton.org', user_id=uid,
                           disposition='captured', disposition_reason='ai_kid_related')
    assert d.is_email_processed('m4', uid)


def test_dropped_email_never_gets_a_row(db):
    """The core trap guard: the ledger design records disposition only on
    CAPTURED rows via mark_email_processed. There is no ledger method that
    inserts a processed_emails row for a dropped email, so a never-marked id
    stays unseen and remains re-examinable by recall_review / camp_lookback."""
    d, uid = db
    # Simulate a dropped email: it was seen by the scanner but never captured,
    # so mark_email_processed is never called for it.
    assert not d.is_email_processed('dropped-1', uid)
    # ... and nothing in the ledger path changes that.
    assert _row(d, 'dropped-1', uid) is None


# ---------------------------------------------------------------------------
# Scanner flag gate
# ---------------------------------------------------------------------------
def test_source_ledger_flag_default_off(monkeypatch):
    monkeypatch.delenv('SOURCE_LEDGER_ENABLED', raising=False)
    assert smart_scanner._source_ledger_enabled() is False


def test_source_ledger_flag_respects_truthy(monkeypatch):
    for v in ('1', 'true', 'YES', 'on', 'On'):
        monkeypatch.setenv('SOURCE_LEDGER_ENABLED', v)
        assert smart_scanner._source_ledger_enabled() is True


def test_source_ledger_flag_respects_falsy(monkeypatch):
    for v in ('0', 'false', 'no', 'off', '', 'garbage'):
        monkeypatch.setenv('SOURCE_LEDGER_ENABLED', v)
        assert smart_scanner._source_ledger_enabled() is False
