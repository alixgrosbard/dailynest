"""B1 — newest-first initial scan.

An ad signup's FIRST digest was built from the OLDEST ~400 of the ~600
messages a 30-day initial scan lists: _fetch_email_metadata treats every
hours_back > 24 as a catch-up and keeps the oldest slice when MAX_FETCH
binds. The newest ~200 (this week's actionable mail) were the part dropped,
while the signup preview (prefer_newest=True) showed the opposite — the paid
first impression contradicted the preview that sold it.

Fix: run_initial_scan_for_user passes prefer_newest=True through scan().

Pins:
  1. scan(prefer_newest=True) forwards the flag to _fetch_email_metadata.
  2. A wide (>24h) fetch with prefer_newest=True keeps the NEWEST slice
     when the cap binds.
  3. Regression: the daily 24h path is unchanged (newest-first, no flag
     needed), and a wide catch-up WITHOUT the flag still keeps the oldest
     slice (that behavior is load-bearing for scheduler catch-up).
  4. main.run_initial_scan_for_user's scan call passes prefer_newest=True.
"""
import os
import sys
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from smart_scanner import SmartScanner
from tests.test_max_fetch_truncation import MAX_FETCH, _scanner, _wire_list


# --------------------------------------------------------------------------
# 1. scan() forwards prefer_newest to _fetch_email_metadata
# --------------------------------------------------------------------------

def test_scan_forwards_prefer_newest():
    s = _scanner()
    captured = {}

    def _fake_fetch(hours_back, prefer_newest=False):
        captured['hours_back'] = hours_back
        captured['prefer_newest'] = prefer_newest
        return []

    s._fetch_email_metadata = _fake_fetch
    s.scan(hours_back=720, prefer_newest=True)
    assert captured == {'hours_back': 720, 'prefer_newest': True}


def test_scan_default_is_not_newest_first():
    """Default stays False so catch-up callers keep oldest-first untouched."""
    s = _scanner()
    captured = {}

    def _fake_fetch(hours_back, prefer_newest=False):
        captured['prefer_newest'] = prefer_newest
        return []

    s._fetch_email_metadata = _fake_fetch
    s.scan(hours_back=72)
    assert captured['prefer_newest'] is False


# --------------------------------------------------------------------------
# 2. wide window + prefer_newest keeps the NEWEST slice under the cap
# --------------------------------------------------------------------------

def test_initial_scan_window_keeps_newest_slice(capsys):
    """720h (30-day initial scan) overrunning the cap with prefer_newest=True
    keeps the newest MAX_FETCH messages. IDs encode age: m00000 newest."""
    total = MAX_FETCH + 300  # ~700 listed, like a busy 30-day inbox
    s = _scanner()
    _wire_list(s.service, total=total)
    with patch.object(SmartScanner, '_build_scan_query', return_value='q'):
        meta = s._fetch_email_metadata(hours_back=720, prefer_newest=True)
    ids = {m['id'] for m in meta}
    assert len(ids) == MAX_FETCH
    assert 'm00000' in ids                 # newest survives
    assert f"m{total - 1:05d}" not in ids  # oldest dropped
    out = capsys.readouterr().out
    assert 'newest-first' in out


# --------------------------------------------------------------------------
# 3. regressions: daily path byte-identical, catch-up still oldest-first
# --------------------------------------------------------------------------

def test_daily_24h_path_unchanged(capsys):
    """The daily scan never passes the flag and keeps newest-first."""
    total = MAX_FETCH + 150
    s = _scanner()
    _wire_list(s.service, total=total)
    with patch.object(SmartScanner, '_build_scan_query', return_value='q'):
        meta = s._fetch_email_metadata(hours_back=24)
    ids = {m['id'] for m in meta}
    assert len(ids) == MAX_FETCH
    assert 'm00000' in ids
    assert f"m{total - 1:05d}" not in ids


def test_catch_up_without_flag_still_keeps_oldest(capsys):
    """Scheduler catch-up / forget-emails re-parse (wide window, no flag)
    must still recover the at-risk oldest tail."""
    total = MAX_FETCH + 150
    s = _scanner()
    _wire_list(s.service, total=total)
    with patch.object(SmartScanner, '_build_scan_query', return_value='q'):
        meta = s._fetch_email_metadata(hours_back=72)
    ids = {m['id'] for m in meta}
    assert f"m{total - 1:05d}" in ids      # oldest kept
    assert 'm00000' not in ids             # newest dropped
    out = capsys.readouterr().out
    assert 'oldest-first' in out


# --------------------------------------------------------------------------
# 4. the initial-scan entry point actually passes the flag
# --------------------------------------------------------------------------

def test_run_initial_scan_passes_prefer_newest():
    """Pin main.run_initial_scan_for_user -> scanner.scan(prefer_newest=True)
    without a real DB/OAuth stack: stub every collaborator, capture the scan
    call, and let the empty-scan early-return end the run."""
    import main as main_mod

    scan_calls = {}

    class _FakeScanner:
        def __init__(self, **kwargs):
            pass

        def scan(self, hours_back=24, prefer_newest=False):
            scan_calls['hours_back'] = hours_back
            scan_calls['prefer_newest'] = prefer_newest
            return []  # early-return path: no parser, no persistence

    fake_db = MagicMock()
    fake_db.get_user.return_value = {'id': 'u1', 'email': 'p@x.com',
                                     'timezone': 'America/New_York'}
    fake_db.create_digest_job.return_value = 'job1'

    fake_creds = MagicMock()

    class _BareGmailClient:  # main uses GmailClient.__new__ + attr assignment
        pass

    with patch.object(main_mod, 'Database', return_value=fake_db), \
         patch.object(main_mod, 'load_config', return_value={}), \
         patch.object(main_mod, 'SmartScanner', _FakeScanner), \
         patch.object(main_mod, 'GmailClient', _BareGmailClient), \
         patch('auth.get_user_credentials', return_value=fake_creds), \
         patch('googleapiclient.discovery.build', return_value=MagicMock()):
        counts = main_mod.run_initial_scan_for_user('u1', hours_back=720)

    assert scan_calls == {'hours_back': 720, 'prefer_newest': True}
    assert counts['emails_scanned'] == 0
