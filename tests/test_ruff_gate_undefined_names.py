"""Regression pins for the 6 NameError-class bugs the minimal ruff CI gate
(PR #341, item 1.4 of the codebase-cleanup project) found on its first run.

Each bug was a name referenced with no import or no definition in scope —
the exact "this would crash at runtime" class the gate (`ruff.toml`: E9 +
F821 only) exists to catch in seconds instead of waiting on the full pytest
run. Three of the six were silently swallowed by a bare `except Exception`,
so fixing them is NOT a no-op: usage logging / a query that never ran
before now actually runs.

  - calendar_alert.is_kid_calendar_notice: dead code after its own `return`
    called an undefined `_kid_shaped_calendar_notice` (leading underscore,
    never defined). Unreachable at runtime either way -- pure cleanup.
  - claude_parser._focused_guide_extract: called `_log_claude` with no
    import in scope. Reachable, and swallowed by `except Exception: pass`,
    so usage telemetry for the `parser_camp_guide` caller silently never
    logged. Fixing it makes that logging start working.
  - database.Database.count_active_household_members: dead code after
    `return 0` referenced an undefined `minted`. Unreachable -- cleanup only.
  - main.run_week_ahead_for_user: used `google_auth_httplib2` with only
    `httplib2` imported. Reachable, and swallowed by the enclosing
    `except Exception`, so the Week Ahead email's action-item re-scan has
    been silently failing and falling back to events-only. Fixing it makes
    that scan actually run again.
  - web_server.admin_backup_restore_drill: called `json.dumps` with no
    `json` import anywhere in the module. Reachable, and swallowed by its
    own `except Exception`, so the drill's quality-event log line never
    wrote. Fixing it makes that log write start working.
  - web_server.admin_survey_stats: used `sqlite3.Row` with no `sqlite3`
    import anywhere in the module and NO surrounding try/except -- this
    admin endpoint 500'd on every real request. Fixing it makes the
    endpoint work at all.
"""
import inspect
import json as _real_json
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import calendar_alert as ca
import claude_parser as cp
import main as _main
import web_server
from database import Database

_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')


# ---------------------------------------------------------------------------
# The gate itself: run it exactly as CI does and expect zero findings.
# Covers all six sites (and guards against a new one appearing) in one
# pass; skipped, not failed, if ruff isn't on this machine -- CI installs
# its own pinned copy (see .github/workflows/lint.yml) independent of the
# pytest environment.
# ---------------------------------------------------------------------------

def test_ruff_e9_f821_clean_on_repo():
    ruff_bin = shutil.which('ruff')
    if not ruff_bin:
        pytest.skip("ruff not installed in this test environment; "
                    "CI installs its own pinned copy (see lint.yml)")
    result = subprocess.run(
        [ruff_bin, 'check', '.'],
        cwd=_ROOT, capture_output=True, text=True,
    )
    assert result.returncode == 0, (
        f"ruff found E9/F821 issues (see ruff.toml):\n{result.stdout}\n{result.stderr}")


# ---------------------------------------------------------------------------
# calendar_alert.py -- dead code, undefined `_kid_shaped_calendar_notice`
# ---------------------------------------------------------------------------

def test_is_kid_calendar_notice_has_no_dead_code():
    src = inspect.getsource(ca.is_kid_calendar_notice)
    # The undefined name has a leading underscore, unlike the real
    # `is_kid_shaped_calendar_notice` it was mistakenly paired with -- match
    # on `return _kid...` specifically so this doesn't false-positive on the
    # correct, still-present `is_kid_shaped_calendar_notice` call.
    assert 'return _kid_shaped_calendar_notice' not in src, (
        "the unreachable duplicate return referencing the undefined "
        "`_kid_shaped_calendar_notice` came back")
    # Behavior is unchanged: still the shared kid-shape test.
    assert src.count('return') == 1


# ---------------------------------------------------------------------------
# claude_parser.py -- `_log_claude` called with no import in scope
# ---------------------------------------------------------------------------

def test_focused_guide_extract_actually_logs_usage(monkeypatch):
    """Before the fix this call always raised NameError, silently swallowed
    by `except Exception: pass` -- usage was never logged. Prove the log
    call now actually happens (not just that it doesn't crash)."""
    logged = {}

    def _fake_log(resp, caller=None, model=None, **kw):
        logged['caller'] = caller
        logged['model'] = model

    monkeypatch.setattr('claude_usage.log', _fake_log, raising=False)

    class _Resp:
        content = []

    class _Msgs:
        def create(self, **kw):
            return _Resp()

    class _Client:
        messages = _Msgs()

    cp._focused_guide_extract('July 9 Water Day', _Client(), 'test-model')
    assert logged.get('caller') == 'parser_camp_guide'
    assert logged.get('model') == 'test-model'


# ---------------------------------------------------------------------------
# database.py -- dead code, undefined `minted`
# ---------------------------------------------------------------------------

def test_count_active_household_members_has_no_dead_code():
    src = inspect.getsource(Database.count_active_household_members)
    assert 'minted' not in src, (
        "the unreachable `return minted` referencing an undefined name came back")


def test_count_active_household_members_except_path_still_returns_zero(tmp_path, monkeypatch):
    """Prove the except branch's real behavior (return 0) survived removing
    the dead line after it."""
    db = Database(db_path=str(tmp_path / "test.db"))

    class _BoomConn:
        def __enter__(self):
            raise RuntimeError("simulated connection failure")

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(db, '_connection', lambda: _BoomConn())
    assert db.count_active_household_members('some-household') == 0


# ---------------------------------------------------------------------------
# main.py -- `google_auth_httplib2` used with only `httplib2` imported
# ---------------------------------------------------------------------------

def test_run_week_ahead_imports_google_auth_httplib2():
    src = inspect.getsource(_main.run_week_ahead_for_user)
    assert 'import google_auth_httplib2' in src, (
        "run_week_ahead_for_user uses google_auth_httplib2.AuthorizedHttp "
        "but no longer imports the module -- the Gmail action-item re-scan "
        "would silently fail again")
    assert 'httplib2' in src.split('import google_auth_httplib2', 1)[1].split('\n', 1)[0], (
        "httplib2 itself must still be imported on the same line")


# ---------------------------------------------------------------------------
# web_server.py -- module-level `json`, local `sqlite3` in admin_survey_stats
# ---------------------------------------------------------------------------

def test_web_server_has_module_level_json_import():
    # bare `json.dumps` in admin_backup_restore_drill must resolve
    assert getattr(web_server, 'json', None) is _real_json


def test_admin_backup_restore_drill_source_uses_module_json():
    src = inspect.getsource(web_server.admin_backup_restore_drill)
    assert 'json.dumps' in src


def test_admin_survey_stats_imports_sqlite3():
    src = inspect.getsource(web_server.admin_survey_stats)
    assert 'import sqlite3' in src


def test_admin_survey_stats_route_no_longer_500s(client, monkeypatch):
    """Before the fix this endpoint had NO surrounding try/except, so
    `sqlite3.Row` being undefined meant every real request crashed. Hit the
    route end-to-end and prove it now returns real data instead of a 500."""
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
    resp = client.get('/admin/survey-stats?key=test-admin-key')
    assert resp.status_code == 200
    body = resp.get_json()
    assert 'totals' in body
    assert body['totals']['active_users'] == 0
