"""B1 phase 0 — scan_dispositions drop-side ledger (SCAN_DISPOSITIONS_ENABLED).

The scanner's _flush_capture_log already finalizes EVERY verdict (pre-filter
tier drops recorded at _record_verdict, AI-tier drops finalized against the
kid_related_ids set, provisional trust-floor/amnesty rows re-resolved). Phase
0 appends those finalized verdicts to a SEPARATE append-only table for the
consenting accounts, gating future grader phases.

Pinned here:
  1. A pre-AI tier drop and an AI-tier drop both land in scan_dispositions.
  2. APPEND-ONLY (amendment B): two scans -> two rows; the OLDEST row keeps
     the original drop reason, never overwritten by a re-scan.
  3. Consent is the hard boundary: a non-consented account writes NOTHING,
     flag or no flag.
  4. capture_log is untouched (amendment C) — same rows either way, and a
     dispositions failure never costs a capture_log row.
  5. Flag OFF (the default) writes nothing.
"""
import os
import sqlite3
import sys
import uuid
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from smart_scanner import SmartScanner, _scan_dispositions_enabled
from weekly_number import CONSENTED_ACCOUNTS

FLAG = 'SCAN_DISPOSITIONS_ENABLED'
CONSENTED_EMAIL = 'alixgrosbard@gmail.com'
assert CONSENTED_EMAIL in CONSENTED_ACCOUNTS


# --------------------------------------------------------------------------
# fixtures (mirrors tests/test_capture_log_wiring.py)
# --------------------------------------------------------------------------

@pytest.fixture
def mock_gmail():
    gmail = MagicMock()
    gmail.service = MagicMock()
    return gmail


def _fresh_db(tmp_path):
    os.environ['DATABASE_PATH'] = str(tmp_path / 'scan_dispo.db')
    from database import Database
    return Database()


def _mk_user(db, email):
    uid = str(uuid.uuid4())
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, is_active) "
            "VALUES (?, ?, ?, 1)", (uid, email, 'g-' + uid))
        conn.commit()
    return uid


def _scanner(mock_gmail, db, uid):
    with patch('smart_scanner.anthropic') as mock_anthropic_module:
        mock_client = MagicMock()
        mock_anthropic_module.Anthropic.return_value = mock_client
        s = SmartScanner(gmail_client=mock_gmail, user_id=uid, db=db)
        s.client = mock_client
        return s


@pytest.fixture
def consented(mock_gmail, tmp_path):
    db = _fresh_db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    return _scanner(mock_gmail, db, uid), db, uid


@pytest.fixture
def not_consented(mock_gmail, tmp_path):
    db = _fresh_db(tmp_path)
    uid = _mk_user(db, 'parent@example.com')
    return _scanner(mock_gmail, db, uid), db, uid


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    monkeypatch.delenv('CAPTURE_LOG_ENABLED', raising=False)


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.delenv('CAPTURE_LOG_ENABLED', raising=False)


def _email(eid, sender, subject='', snippet=''):
    return {'id': eid, 'sender': sender, 'subject': subject,
            'snippet': snippet}


def _dispo_rows(db, uid):
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(
            'SELECT * FROM scan_dispositions WHERE user_id = ? '
            'ORDER BY scanned_at, id', (uid,)).fetchall()]


# --------------------------------------------------------------------------
# gate function
# --------------------------------------------------------------------------

def test_flag_default_off(flag_off):
    assert _scan_dispositions_enabled() is False


def test_flag_truthy_values(monkeypatch):
    for val in ('1', 'true', 'yes', 'on'):
        monkeypatch.setenv(FLAG, val)
        assert _scan_dispositions_enabled() is True
    for val in ('0', 'false', 'off', ''):
        monkeypatch.setenv(FLAG, val)
        assert _scan_dispositions_enabled() is False


# --------------------------------------------------------------------------
# 1. drops are written — pre-AI tier and AI tier
# --------------------------------------------------------------------------

def test_pre_ai_tier_drop_written(consented, flag_on):
    s, db, uid = consented
    db.block_domain(uid, 'blocked.com')
    s._keyword_pre_filter([_email('e0', 'x@blocked.com', 'hi')])
    s._flush_capture_log(kid_related_ids=set())
    rows = _dispo_rows(db, uid)
    assert len(rows) == 1
    assert rows[0]['disposition'] == 'dropped'
    assert rows[0]['tier'] == 'user_block'
    assert rows[0]['gmail_id'] == 'e0'
    assert rows[0]['reason'] == 'blocked domain'


def test_ai_tier_drop_written(consented, flag_on):
    s, db, uid = consented
    e = _email('eai', 'unknown@example.com', 'Something ambiguous')
    auto, remaining = s._keyword_pre_filter([e])
    assert remaining and remaining[0]['id'] == 'eai'
    s._flush_capture_log(kid_related_ids=set())
    rows = _dispo_rows(db, uid)
    assert len(rows) == 1
    assert rows[0]['disposition'] == 'dropped'
    assert rows[0]['tier'] == 'ai_not_kid_related'


def test_captures_are_written_too(consented, flag_on):
    """The ledger is EVERY verdict, not just drops — the grader phases need
    the captured side as denominator."""
    s, db, uid = consented
    s._keyword_pre_filter(
        [_email('ec', 'office@ramapocamp.com', 'Camp summer schedule')])
    s._flush_capture_log(kid_related_ids=set())
    rows = _dispo_rows(db, uid)
    assert len(rows) == 1
    assert rows[0]['disposition'] == 'captured'


# --------------------------------------------------------------------------
# 2. append-only: no upsert, original reason preserved in the oldest row
# --------------------------------------------------------------------------

def test_two_scans_two_rows_first_reason_preserved(consented, flag_on):
    s, db, uid = consented
    # Scan 1: dropped by the user blocklist.
    db.block_domain(uid, 'gonesoon.com')
    s._keyword_pre_filter([_email('e-re', 'x@gonesoon.com', 'hello')])
    s._flush_capture_log(kid_related_ids=set())
    # Scan 2: block removed; the SAME email now falls through to the AI tier
    # and is rejected there — a different verdict for the same gmail_id.
    with db._connection() as conn:
        conn.execute('DELETE FROM blocked_domains WHERE user_id = ?', (uid,))
        conn.commit()
    s._keyword_pre_filter([_email('e-re', 'x@gonesoon.com', 'hello')])
    s._flush_capture_log(kid_related_ids=set())

    rows = [r for r in _dispo_rows(db, uid) if r['gmail_id'] == 'e-re']
    assert len(rows) == 2, 'append-only: a re-scan must ADD a row, not upsert'
    # oldest first (ORDER BY scanned_at, id): the original drop reason lives
    assert rows[0]['tier'] == 'user_block'
    assert rows[0]['reason'] == 'blocked domain'
    assert rows[1]['tier'] == 'ai_not_kid_related'


# --------------------------------------------------------------------------
# 3. consent boundary
# --------------------------------------------------------------------------

def test_non_consented_account_writes_nothing(not_consented, flag_on):
    s, db, uid = not_consented
    db.block_domain(uid, 'blocked.com')
    s._keyword_pre_filter([_email('e0', 'x@blocked.com', 'hi')])
    s._flush_capture_log(kid_related_ids=set())
    assert _dispo_rows(db, uid) == []
    # capture_log still gets its row — consent gates ONLY the new ledger
    cap = db.get_capture_log_for_user(uid)
    assert len(cap) == 1 and cap[0]['tier'] == 'user_block'


# --------------------------------------------------------------------------
# 4. capture_log untouched (amendment C)
# --------------------------------------------------------------------------

def test_capture_log_rows_identical_with_flag_on(consented, flag_on):
    s, db, uid = consented
    db.block_domain(uid, 'blocked.com')
    s._keyword_pre_filter([_email('e0', 'x@blocked.com', 'hi'),
                           _email('eai', 'unknown@example.com', 'ambiguous')])
    s._flush_capture_log(kid_related_ids=set())
    cap = db.get_capture_log_for_user(uid)
    assert sorted((r['gmail_id'], r['verdict'], r['tier']) for r in cap) == [
        ('e0', 'dropped', 'user_block'),
        ('eai', 'dropped', 'ai_not_kid_related'),
    ]


def test_dispositions_failure_never_costs_capture_log_rows(consented, flag_on):
    s, db, uid = consented
    db.log_scan_dispositions_batch = MagicMock(
        side_effect=RuntimeError('dispositions on fire'))
    s._keyword_pre_filter([_email('ec', 'office@ramapocamp.com',
                                  'Camp summer schedule')])
    s._flush_capture_log(kid_related_ids=set())   # must not raise
    cap = db.get_capture_log_for_user(uid)
    assert len(cap) == 1, 'a dispositions failure must never cost capture_log'


# --------------------------------------------------------------------------
# 5. flag OFF writes nothing
# --------------------------------------------------------------------------

def test_flag_off_writes_nothing(consented, flag_off):
    s, db, uid = consented
    db.block_domain(uid, 'blocked.com')
    s._keyword_pre_filter([_email('e0', 'x@blocked.com', 'hi')])
    s._flush_capture_log(kid_related_ids=set())
    assert _dispo_rows(db, uid) == []
    assert len(db.get_capture_log_for_user(uid)) == 1


# --------------------------------------------------------------------------
# 90-day prune rides the write path
# --------------------------------------------------------------------------

def test_prune_removes_only_rows_older_than_90_days(consented, flag_on):
    s, db, uid = consented
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO scan_dispositions "
            "(user_id, gmail_id, scanned_at, disposition, reason, tier, "
            " sender, subject) "
            "VALUES (?, 'ancient', datetime('now', '-120 days'), 'dropped', "
            "        'old reason', 'user_block', 's', 'x')", (uid,))
        conn.commit()
    s._keyword_pre_filter([_email('e-new', 'x@unknown-co.com', 'ambiguous')])
    s._flush_capture_log(kid_related_ids=set())
    ids = [r['gmail_id'] for r in _dispo_rows(db, uid)]
    assert 'ancient' not in ids
    assert 'e-new' in ids
