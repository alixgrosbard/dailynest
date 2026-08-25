"""B1 phase 2a — MAX_FETCH truncation becomes a DB fact.

`smart_scanner._fetch_email_metadata` bounds the per-message metadata loop at
MAX_FETCH = 400. When Gmail's list is longer, the overflow is discarded and
until 2026-08-07 the ENTIRE record of that was one `print()`. Render logs are
not queryable from outside, so a ceiling that two live accounts hit on EVERY
daily 24h scan — losing 70-200 emails a day, permanently — was invisible to
every instrument the product has.

Discarded mail never reaches a verdict, so it never gets an ordinary
scan_dispositions row either. Without an explicit truncation row the census
would claim full coverage over a truncated population and the grader's
DEGRADED rail could never fire.

One row, and the shape is load-bearing:
    gmail_id = NULL          (the point is we never learned which they were)
    disposition = 'truncated'
    reason = 'max_fetch'
    tier = str(list_total)   (how much mail actually matched the query)

Same append-only table, same SCAN_DISPOSITIONS_ENABLED flag, same
CONSENTED_ACCOUNTS boundary, already in the account-deletion cleanup.
"""
import os
import sqlite3
import sys
import uuid
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from smart_scanner import SmartScanner
from weekly_number import CONSENTED_ACCOUNTS

FLAG = 'SCAN_DISPOSITIONS_ENABLED'
CONSENTED_EMAIL = 'alixgrosbard@gmail.com'
assert CONSENTED_EMAIL in CONSENTED_ACCOUNTS
NOT_CONSENTED_EMAIL = 'parent@example.com'
assert NOT_CONSENTED_EMAIL not in CONSENTED_ACCOUNTS

MAX_FETCH = 400


@pytest.fixture(autouse=True)
def _pin_cap(monkeypatch):
    """The code's default cap is env-tunable (SCAN_MAX_FETCH, default has
    moved 400 -> 600 since this file was written). Pin the cap these
    fixtures were sized against so the truncation actually triggers."""
    monkeypatch.setenv('SCAN_MAX_FETCH', str(MAX_FETCH))


def _db(tmp_path):
    from database import Database
    return Database(db_path=os.path.join(str(tmp_path), 'trunc.db'))


def _mk_user(db, email):
    uid = str(uuid.uuid4())
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, is_active) "
            "VALUES (?, ?, ?, 1)", (uid, email, 'g-' + uid))
        conn.commit()
    return uid


def _scanner(db, uid, list_total):
    """A SmartScanner whose Gmail list() returns `list_total` message ids and
    whose per-message get() always fails, so _fetch_email_metadata does the
    list + truncation work and then returns nothing. The truncation write is
    what we are testing; the metadata loop is not."""
    gmail = MagicMock()
    service = MagicMock()
    # One page, no nextPageToken, so the paging loop stops after it. Uses
    # return_value (not side_effect) because the scanner also runs a
    # social-tab telemetry list() before the main one.
    service.users.return_value.messages.return_value.list.return_value \
        .execute.return_value = {
            'messages': [{'id': f'm{i}'} for i in range(list_total)]}
    service.users.return_value.messages.return_value.get.return_value \
        .execute.side_effect = RuntimeError('metadata unavailable')
    gmail.service = service
    with patch('smart_scanner.anthropic') as mod:
        mod.Anthropic.return_value = MagicMock()
        s = SmartScanner(gmail_client=gmail, user_id=uid, db=db)
        s.client = MagicMock()
    s.service = service
    return s


def _rows(db, uid):
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(
            'SELECT * FROM scan_dispositions WHERE user_id = ? ORDER BY id',
            (uid,))]


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv(FLAG, '1')


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)


def test_truncation_writes_one_row_naming_the_real_total(flag_on, tmp_path):
    db = _db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    s = _scanner(db, uid, MAX_FETCH + 137)
    s._fetch_email_metadata(hours_back=24)
    rows = _rows(db, uid)
    assert len(rows) == 1
    assert rows[0]['gmail_id'] is None
    assert rows[0]['disposition'] == 'truncated'
    assert rows[0]['reason'] == 'max_fetch'
    assert rows[0]['tier'] == str(MAX_FETCH + 137), (
        'tier carries how much mail the query actually matched, which is the '
        'only way to size the loss')
    assert rows[0]['subject'] == 'hours_back=24'


def test_no_truncation_writes_no_row(flag_on, tmp_path):
    db = _db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    s = _scanner(db, uid, MAX_FETCH)          # exactly at the cap, not over
    s._fetch_email_metadata(hours_back=24)
    assert _rows(db, uid) == []


def test_flag_off_writes_nothing(flag_off, tmp_path):
    db = _db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    s = _scanner(db, uid, MAX_FETCH + 50)
    s._fetch_email_metadata(hours_back=24)
    assert _rows(db, uid) == []


def test_non_consented_account_writes_nothing(flag_on, tmp_path):
    db = _db(tmp_path)
    uid = _mk_user(db, NOT_CONSENTED_EMAIL)
    s = _scanner(db, uid, MAX_FETCH + 50)
    s._fetch_email_metadata(hours_back=24)
    assert _rows(db, uid) == []


def test_write_failure_never_breaks_the_scan(flag_on, tmp_path, capsys):
    db = _db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    s = _scanner(db, uid, MAX_FETCH + 50)
    db.log_scan_dispositions_batch = lambda rows: (_ for _ in ()).throw(
        RuntimeError('dispositions on fire'))
    s._fetch_email_metadata(hours_back=24)     # must not raise
    assert 'truncation disposition write failed' in capsys.readouterr().out


def test_catch_up_window_is_distinguishable_from_a_daily_scan(flag_on,
                                                              tmp_path):
    """A catch-up scan hitting the ceiling is a different fact from a daily
    scan hitting it, and the grader needs to tell them apart."""
    db = _db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    s = _scanner(db, uid, MAX_FETCH + 10)
    s._fetch_email_metadata(hours_back=720)
    assert _rows(db, uid)[0]['subject'] == 'hours_back=720'
