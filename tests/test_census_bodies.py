"""B1 phase 2a — census_bodies (CENSUS_BODY_CAPTURE_ENABLED).

The parser's main pass stores the EXACT parser-ready body it just built, so a
future grader judges extraction against the bytes the parser actually read
rather than a re-fetch that can differ (link_fetcher splices live URL text
into the body at scan time and the parser raises its own cap when it sees
that marker, so a re-fetch of a changed or 404'd URL grades different text).

This is the only place the product retains customer email CONTENT at rest, so
the guards are the test surface:

  1. Flag default OFF -> zero writes, and the prompt text is byte-identical.
  2. Consent is the hard boundary -> a non-consented account writes NOTHING,
     flag or no flag (mirrors scan_dispositions).
  3. Per-row 12,000-char cap — a stored body must never be LONGER than what
     the parser read.
  4. 42-day retention pruned on the write path.
  5. A byte budget that REFUSES writes loudly rather than filling the disk.
  6. Upsert, not append — the body of one email is one fact, and a re-scan
     must not accumulate copies.
  7. A write failure can never affect a parse.
  8. census_bodies leaves with the account (delete_user).
"""
import os
import sqlite3
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import claude_parser
from claude_parser import ClaudeParser, _census_body_capture_enabled
from weekly_number import CONSENTED_ACCOUNTS

FLAG = 'CENSUS_BODY_CAPTURE_ENABLED'
CONSENTED_EMAIL = 'alixgrosbard@gmail.com'
assert CONSENTED_EMAIL in CONSENTED_ACCOUNTS
NOT_CONSENTED_EMAIL = 'parent@example.com'
assert NOT_CONSENTED_EMAIL not in CONSENTED_ACCOUNTS


def _db(tmp_path):
    from database import Database
    return Database(db_path=os.path.join(str(tmp_path), 'census.db'))


def _mk_user(db, email):
    uid = str(uuid.uuid4())
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, is_active) "
            "VALUES (?, ?, ?, 1)", (uid, email, 'g-' + uid))
        conn.commit()
    return uid


def _parser(db, uid, email):
    return ClaudeParser(db=db, user_id=uid, user_email=email)


def _emails(n=2, body='Field day is Friday. Bring a water bottle.'):
    return [{'id': f'gm-{i}', 'sender': f'office{i}@maplestreet.org',
             'subject': f'Newsletter {i}', 'body': body,
             'date': 'Thu, 11 Jun 2026 09:00:00 -0400'} for i in range(n)]


def _rows(db, uid=None):
    with db._connection() as conn:
        conn.row_factory = sqlite3.Row
        q = 'SELECT * FROM census_bodies'
        args = ()
        if uid:
            q += ' WHERE user_id = ?'
            args = (uid,)
        return [dict(r) for r in conn.execute(q + ' ORDER BY id', args)]


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv(FLAG, '1')


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)


# ---------------------------------------------------------------------------
# 1. the gate
# ---------------------------------------------------------------------------

def test_flag_default_off(flag_off):
    assert _census_body_capture_enabled() is False


def test_flag_truthy_values(monkeypatch):
    for val in ('1', 'true', 'yes', 'on'):
        monkeypatch.setenv(FLAG, val)
        assert _census_body_capture_enabled() is True
    for val in ('0', 'false', 'off', '', 'garbage'):
        monkeypatch.setenv(FLAG, val)
        assert _census_body_capture_enabled() is False


def test_flag_off_writes_nothing_and_prompt_text_is_identical(flag_off,
                                                              tmp_path):
    db = _db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    p = _parser(db, uid, CONSENTED_EMAIL)
    text_off = p._format_emails_for_prompt(_emails())
    assert _rows(db) == []

    os.environ[FLAG] = '1'
    try:
        text_on = p._format_emails_for_prompt(_emails())
    finally:
        del os.environ[FLAG]
    assert text_on == text_off, (
        'capture must not change a single byte of the prompt')
    assert len(_rows(db)) == 2


# ---------------------------------------------------------------------------
# 2. consent is the hard boundary
# ---------------------------------------------------------------------------

def test_non_consented_account_writes_nothing(flag_on, tmp_path):
    db = _db(tmp_path)
    uid = _mk_user(db, NOT_CONSENTED_EMAIL)
    p = _parser(db, uid, NOT_CONSENTED_EMAIL)
    p._format_emails_for_prompt(_emails())
    assert _rows(db) == []


def test_consented_account_writes_the_exact_prompt_body(flag_on, tmp_path):
    db = _db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    p = _parser(db, uid, CONSENTED_EMAIL)
    emails = _emails(1)
    text = p._format_emails_for_prompt(emails)
    rows = _rows(db, uid)
    assert len(rows) == 1
    body, truncated = p.prepare_email_body_for_prompt(emails[0])
    assert rows[0]['body'] == body
    assert rows[0]['body'] in text, 'the stored body IS the prompt body'
    assert rows[0]['body_chars'] == len(body)
    assert rows[0]['parser_truncated'] == (1 if truncated else 0)
    assert rows[0]['subject'] == 'Newsletter 0'
    assert rows[0]['sender'] == 'office0@maplestreet.org'
    assert rows[0]['sent_at'] == '2026-06-11 (Thursday)'


def test_missing_user_email_falls_back_to_the_db_row(flag_on, tmp_path):
    """Some parser call sites do not pass user_email; consent must still be
    resolvable, and must still REFUSE a non-consented account."""
    db = _db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    p = ClaudeParser(db=db, user_id=uid)
    p._format_emails_for_prompt(_emails(1))
    assert len(_rows(db, uid)) == 1

    uid2 = _mk_user(db, NOT_CONSENTED_EMAIL)
    p2 = ClaudeParser(db=db, user_id=uid2)
    p2._format_emails_for_prompt(_emails(1))
    assert _rows(db, uid2) == []


# ---------------------------------------------------------------------------
# 3-6. the storage guards
# ---------------------------------------------------------------------------

def test_per_row_char_cap(tmp_path):
    db = _db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    long_body = 'x' * 50000
    n = db.log_census_bodies_batch(
        [(uid, 'gm-long', '2026-06-11', 's', 'f', long_body, False)])
    assert n == 1
    row = _rows(db, uid)[0]
    assert len(row['body']) == db.CENSUS_BODY_CHARS_CAP == 12000
    assert row['body_chars'] == 12000


def test_upsert_not_append(tmp_path):
    db = _db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    db.log_census_bodies_batch([(uid, 'gm-1', '2026-06-11', 's', 'f',
                                 'first', False)])
    db.log_census_bodies_batch([(uid, 'gm-1', '2026-06-11', 's', 'f',
                                 'second, longer', True)])
    rows = _rows(db, uid)
    assert len(rows) == 1, 'one email is one fact, not two verdicts'
    assert rows[0]['body'] == 'second, longer'
    assert rows[0]['parser_truncated'] == 1


def test_retention_prune_rides_the_write_path(tmp_path):
    db = _db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO census_bodies (user_id, gmail_id, captured_at, body,"
            " body_chars) VALUES (?, 'ancient', datetime('now', '-60 days'),"
            " 'old', 3)", (uid,))
        conn.commit()
    db.log_census_bodies_batch([(uid, 'gm-new', '2026-06-11', 's', 'f',
                                 'new', False)])
    ids = [r['gmail_id'] for r in _rows(db, uid)]
    assert 'ancient' not in ids and 'gm-new' in ids


def test_byte_budget_refuses_loudly_rather_than_filling_the_disk(tmp_path,
                                                                capsys):
    db = _db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    db.log_census_bodies_batch([(uid, 'gm-1', None, None, None,
                                 'a' * 5000, False)])
    db.CENSUS_BODY_BYTES_BUDGET = 100         # already over
    n = db.log_census_bodies_batch([(uid, 'gm-2', None, None, None,
                                     'b' * 100, False)])
    assert n == 0
    assert 'REFUSED' in capsys.readouterr().out
    assert [r['gmail_id'] for r in _rows(db, uid)] == ['gm-1']


def test_bytes_helper_fails_closed(tmp_path, monkeypatch):
    """An unreadable size must not license an unbounded write."""
    db = _db(tmp_path)
    monkeypatch.setattr(db, '_connection', lambda *a, **kw: 1 / 0)
    assert db.census_bodies_bytes() == db.CENSUS_BODY_BYTES_BUDGET


# ---------------------------------------------------------------------------
# 7. fail-open
# ---------------------------------------------------------------------------

def test_write_failure_never_affects_the_parse(flag_on, tmp_path, capsys):
    db = _db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    p = _parser(db, uid, CONSENTED_EMAIL)
    db.log_census_bodies_batch = lambda rows: (_ for _ in ()).throw(
        RuntimeError('census table on fire'))
    text = p._format_emails_for_prompt(_emails())
    assert '--- EMAIL 1 ---' in text and '--- EMAIL 2 ---' in text
    assert 'census-bodies' in capsys.readouterr().out


def test_shadow_run_writes_land_in_the_shadow_db(flag_on, tmp_path):
    """sim_september / september_class_audit reach the same function with a
    SHADOW self.db, so their writes cannot pollute the real corpus."""
    real = _db(tmp_path)
    uid = _mk_user(real, CONSENTED_EMAIL)
    from database import Database
    shadow = Database(db_path=os.path.join(str(tmp_path), 'shadow.db'))
    _mk_user(shadow, CONSENTED_EMAIL)
    # same user_id in the shadow file, as the sim seeds it
    with shadow._connection() as conn:
        conn.execute('UPDATE users SET id = ? WHERE email = ?',
                     (uid, CONSENTED_EMAIL))
        conn.commit()
    p = _parser(shadow, uid, CONSENTED_EMAIL)
    p._format_emails_for_prompt(_emails())
    assert len(_rows(shadow, uid)) == 2
    assert _rows(real, uid) == []


# ---------------------------------------------------------------------------
# 8. account deletion
# ---------------------------------------------------------------------------

def test_bodies_leave_with_the_account(tmp_path):
    db = _db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    db.log_census_bodies_batch([(uid, 'gm-1', None, None, None, 'body',
                                 False)])
    assert len(_rows(db, uid)) == 1
    assert 'census_bodies' in db.USER_ID_CLEANUP_TABLES
    db.delete_user(uid)
    assert _rows(db, uid) == []


def test_get_census_bodies_reads_back_by_gmail_id(tmp_path):
    db = _db(tmp_path)
    uid = _mk_user(db, CONSENTED_EMAIL)
    db.log_census_bodies_batch([
        (uid, 'gm-1', None, None, None, 'one', False),
        (uid, 'gm-2', None, None, None, 'two', False),
    ])
    got = db.get_census_bodies(uid, ['gm-2'])
    assert set(got) == {'gm-2'} and got['gm-2']['body'] == 'two'
    assert set(db.get_census_bodies(uid)) == {'gm-1', 'gm-2'}
