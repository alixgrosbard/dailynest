"""B4 — capture-log honesty: record the emails that vanish.

Emails died in the metadata loop and the body-fetch loop with a bare
`continue` — no record anywhere — and when a scan's listing exceeded the
fetch cap the overflow count was only a stdout print. The scoreboard and any
gap report were blind to all three. Now each loss writes a capture_log row
(existing table, new verdict VALUES, no schema change):

  - 'metadata_failed'  one row per metadata-fetch loss, exception class in
                       reason
  - 'body_failed'      one row per body-fetch loss of a classified
                       kid-related email (exception class or 'EmptyResponse')
  - 'list_truncated'   ONE summary row per over-cap scan,
                       reason='listed=N fetched=M' (never a row per
                       unfetched id)

plus a per-scan stats dict (scanner.last_scan_stats) carrying the
listed/fetched/failed counts. Everything is fail-soft: a capture_log write
failure must never affect the scan. The drop-review net queries
verdict='dropped' only, so the new verdicts never pollute it.
"""
import os
import sys
import uuid
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from smart_scanner import SmartScanner
from tests.test_max_fetch_truncation import MAX_FETCH, _wire_list


def _fresh_db(tmp_path):
    os.environ['DATABASE_PATH'] = str(tmp_path / 'capture_honesty.db')
    from database import Database
    return Database()


def _mk_user(db, email='parent@example.com'):
    uid = str(uuid.uuid4())
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, is_active) "
            "VALUES (?, ?, ?, 1)", (uid, email, 'g-' + uid))
        conn.commit()
    return uid


@pytest.fixture(autouse=True)
def _capture_enabled():
    os.environ.pop('CAPTURE_LOG_ENABLED', None)
    yield
    os.environ.pop('CAPTURE_LOG_ENABLED', None)


@pytest.fixture
def scanner_with_db(tmp_path):
    db = _fresh_db(tmp_path)
    uid = _mk_user(db)
    gmail = MagicMock()
    gmail.service = MagicMock()
    with patch('smart_scanner.anthropic') as m:
        m.Anthropic.return_value = MagicMock()
        s = SmartScanner(gmail_client=gmail, user_id=uid, db=db)
        s.client = MagicMock()
    s.service = MagicMock()
    return s, db, uid


def _rows(db, uid, verdict):
    with db._connection() as conn:
        import sqlite3
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(
            "SELECT * FROM capture_log WHERE user_id = ? AND verdict = ?",
            (uid, verdict)).fetchall()]


# --------------------------------------------------------------------------
# 1. metadata-fetch failure -> 'metadata_failed' row
# --------------------------------------------------------------------------

class TestMetadataFailed:
    def _wire_with_failures(self, service, total, failing_ids):
        _wire_list(service, total=total)
        orig_get = service.users().messages().get.side_effect

        def _get(userId, id, format, metadataHeaders):
            if id in failing_ids:
                raise ConnectionError('socket dropped')
            return orig_get(userId=userId, id=id, format=format,
                            metadataHeaders=metadataHeaders)
        service.users().messages().get.side_effect = _get

    def test_failure_writes_row_with_exception_class(self, scanner_with_db):
        s, db, uid = scanner_with_db
        failing = {'m00003', 'm00007'}
        self._wire_with_failures(s.service, total=50, failing_ids=failing)
        with patch.object(SmartScanner, '_build_scan_query',
                          return_value='q'):
            meta = s._fetch_email_metadata(hours_back=24)
        # scan outcome: the failed ids are simply absent, as before
        assert len(meta) == 48
        assert not {m['id'] for m in meta} & failing
        rows = _rows(db, uid, 'metadata_failed')
        assert {r['gmail_id'] for r in rows} == failing
        assert all(r['reason'] == 'ConnectionError' for r in rows)
        # no truncation row for an under-cap scan
        assert _rows(db, uid, 'list_truncated') == []

    def test_no_failures_no_rows(self, scanner_with_db):
        s, db, uid = scanner_with_db
        _wire_list(s.service, total=20)
        with patch.object(SmartScanner, '_build_scan_query',
                          return_value='q'):
            s._fetch_email_metadata(hours_back=24)
        assert _rows(db, uid, 'metadata_failed') == []

    def test_write_failure_does_not_break_scan(self, scanner_with_db):
        s, db, uid = scanner_with_db
        self._wire_with_failures(s.service, total=30,
                                 failing_ids={'m00001'})
        db.log_captures_batch = MagicMock(side_effect=RuntimeError('boom'))
        with patch.object(SmartScanner, '_build_scan_query',
                          return_value='q'):
            meta = s._fetch_email_metadata(hours_back=24)
        assert len(meta) == 29  # scan outcome unchanged

    def test_kill_switch_suppresses_rows(self, scanner_with_db):
        s, db, uid = scanner_with_db
        os.environ['CAPTURE_LOG_ENABLED'] = '0'
        self._wire_with_failures(s.service, total=30,
                                 failing_ids={'m00001'})
        with patch.object(SmartScanner, '_build_scan_query',
                          return_value='q'):
            s._fetch_email_metadata(hours_back=24)
        assert _rows(db, uid, 'metadata_failed') == []


# --------------------------------------------------------------------------
# 2. list truncation -> ONE 'list_truncated' summary row with both counts
# --------------------------------------------------------------------------

class TestListTruncated:
    def test_over_cap_writes_one_summary_row(self, scanner_with_db):
        # NOTE: the fetch loop stops listing one page past the cap
        # (fetch_limit = MAX_FETCH + 200), so listed=N is a floor when the
        # inbox extends further. Keep the fixture within that bound so the
        # full listing is counted.
        s, db, uid = scanner_with_db
        total = MAX_FETCH + 150
        _wire_list(s.service, total=total)
        with patch.object(SmartScanner, '_build_scan_query',
                          return_value='q'):
            s._fetch_email_metadata(hours_back=24)
        rows = _rows(db, uid, 'list_truncated')
        assert len(rows) == 1  # one summary row, never one per unfetched id
        assert rows[0]['reason'] == f'listed={total} fetched={MAX_FETCH}'
        assert rows[0]['gmail_id'] is None
        # no per-id rows for the unfetched overflow
        assert _rows(db, uid, 'metadata_failed') == []

    def test_under_cap_writes_no_truncation_row(self, scanner_with_db):
        s, db, uid = scanner_with_db
        _wire_list(s.service, total=MAX_FETCH - 10)
        with patch.object(SmartScanner, '_build_scan_query',
                          return_value='q'):
            s._fetch_email_metadata(hours_back=24)
        assert _rows(db, uid, 'list_truncated') == []


# --------------------------------------------------------------------------
# 3. body-fetch failure -> 'body_failed' row
# --------------------------------------------------------------------------

class TestBodyFailed:
    def test_exception_and_empty_both_recorded(self, scanner_with_db):
        s, db, uid = scanner_with_db

        def _details(eid):
            if eid == 'bad':
                raise TimeoutError('deadline')
            if eid == 'empty':
                return None
            return {'id': eid, 'subject': 'ok'}
        s.gmail._get_email_details = MagicMock(side_effect=_details)

        emails = s._fetch_full_emails(['ok1', 'bad', 'empty', 'ok2'])
        # scan outcome: only the fetchable emails, as before
        assert [e['id'] for e in emails] == ['ok1', 'ok2']
        rows = {r['gmail_id']: r for r in _rows(db, uid, 'body_failed')}
        assert set(rows) == {'bad', 'empty'}
        assert rows['bad']['reason'] == 'TimeoutError'
        assert rows['empty']['reason'] == 'EmptyResponse'

    def test_write_failure_does_not_break_fetch(self, scanner_with_db):
        s, db, uid = scanner_with_db
        s.gmail._get_email_details = MagicMock(
            side_effect=RuntimeError('gone'))
        db.log_captures_batch = MagicMock(side_effect=RuntimeError('boom'))
        emails = s._fetch_full_emails(['a', 'b'])
        assert emails == []  # outcome unchanged, no raise

    def test_no_failures_no_rows(self, scanner_with_db):
        s, db, uid = scanner_with_db
        s.gmail._get_email_details = MagicMock(
            side_effect=lambda eid: {'id': eid})
        s._fetch_full_emails(['a', 'b'])
        assert _rows(db, uid, 'body_failed') == []


# --------------------------------------------------------------------------
# 4. per-scan stats dict carries the counts
# --------------------------------------------------------------------------

class TestScanStats:
    def test_stats_surface_listed_fetched_failed(self, scanner_with_db):
        s, db, uid = scanner_with_db
        total = MAX_FETCH + 100
        _wire_list(s.service, total=total)
        orig_get = s.service.users().messages().get.side_effect

        def _get(userId, id, format, metadataHeaders):
            if id == 'm00002':
                raise ConnectionError('x')
            return orig_get(userId=userId, id=id, format=format,
                            metadataHeaders=metadataHeaders)
        s.service.users().messages().get.side_effect = _get

        with patch.object(SmartScanner, '_build_scan_query',
                          return_value='q'):
            s._fetch_email_metadata(hours_back=24)

        assert s.last_scan_stats == {
            'listed': total,
            'fetched': MAX_FETCH,
            'metadata_failed': 1,
            'body_failed': 0,
            'list_truncated': True,
        }

        # body-fetch failures increment the same dict
        s.gmail._get_email_details = MagicMock(
            side_effect=RuntimeError('gone'))
        s._fetch_full_emails(['z1'])
        assert s.last_scan_stats['body_failed'] == 1


# --------------------------------------------------------------------------
# 5. the drop-review net is not polluted by the new verdicts
# --------------------------------------------------------------------------

class TestDropReviewIsolation:
    def test_new_verdicts_invisible_to_dropped_queries(self, scanner_with_db):
        s, db, uid = scanner_with_db
        total = MAX_FETCH + 50
        _wire_list(s.service, total=total)
        orig_get = s.service.users().messages().get.side_effect

        def _get(userId, id, format, metadataHeaders):
            if id == 'm00005':
                raise ConnectionError('x')
            return orig_get(userId=userId, id=id, format=format,
                            metadataHeaders=metadataHeaders)
        s.service.users().messages().get.side_effect = _get

        with patch.object(SmartScanner, '_build_scan_query',
                          return_value='q'):
            s._fetch_email_metadata(hours_back=24)
        assert db.get_capture_log_for_user(uid, verdict='dropped') == []
        assert db.get_dropped_capture_log_since(hours=24) == []
