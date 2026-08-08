"""Morning-report SCAN CEILING tripwire (2026-08-08).

MAX_FETCH can only ever be raised to cover today's known-heaviest accounts.
This section is how tomorrow's heaviest account gets caught by the founder's
morning email instead of by a customer noticing missing content. Quiet day
(no account hit the cap) renders no section at all.
"""
from unittest.mock import MagicMock

from morning_report import truncation_ceiling_lines, _live_scan_max_fetch


def _row(user_id, tier, scanned_at='2026-08-08 10:00:00'):
    return {'user_id': user_id, 'gmail_id': 'g1', 'scanned_at': scanned_at,
            'tier': str(tier)}


def _db(rows):
    db = MagicMock()
    db.get_max_fetch_truncations_since.return_value = rows
    return db


def test_empty_renders_no_section():
    assert truncation_ceiling_lines(_db([])) == []


def test_missing_db_method_fails_open():
    db = MagicMock(spec=[])  # no get_max_fetch_truncations_since attr
    assert truncation_ceiling_lines(db) == []


def test_db_error_fails_open():
    db = MagicMock()
    db.get_max_fetch_truncations_since.side_effect = RuntimeError("boom")
    assert truncation_ceiling_lines(db) == []


def test_one_account_over_cap_renders_a_line(monkeypatch):
    monkeypatch.delenv('SCAN_MAX_FETCH', raising=False)
    db = _db([_row('user-abc12345', 650)])
    lines = truncation_ceiling_lines(db)
    assert any('user-abc' in l and '650' in l for l in lines)
    assert any('+50 over cap' in l for l in lines)


def test_multiple_scans_same_user_keeps_worst_only():
    db = _db([_row('user-abc', 610), _row('user-abc', 720),
              _row('user-abc', 605)])
    lines = truncation_ceiling_lines(db)
    body = '\n'.join(lines)
    assert body.count('user-abc') == 1
    assert '720' in body


def test_respects_scan_max_fetch_override(monkeypatch):
    monkeypatch.setenv('SCAN_MAX_FETCH', '500')
    assert _live_scan_max_fetch() == 500
    db = _db([_row('user-xyz', 550)])
    lines = truncation_ceiling_lines(db)
    assert any('cap=500' in l for l in lines)
    assert any('+50 over cap' in l for l in lines)
    monkeypatch.delenv('SCAN_MAX_FETCH', raising=False)


def test_invalid_scan_max_fetch_falls_back_to_600(monkeypatch):
    monkeypatch.setenv('SCAN_MAX_FETCH', 'not-a-number')
    assert _live_scan_max_fetch() == 600
    monkeypatch.delenv('SCAN_MAX_FETCH', raising=False)
