"""
Shared pytest fixtures for DailyNest tests.

This file also patches missing third-party modules (google, cryptography,
anthropic) so the test suite runs without installing those heavy packages.
"""

import os
import sys
import threading
import types
import tempfile
import shutil

import pytest

# Route tests reload web_server, whose boot hook spawns a daemon thread that
# processes TEST_SEND_QUEUE against whatever DATABASE_PATH the test set —
# racing later fixtures' Database init ("database is locked" flakes). The
# hook honors this kill switch (web_server._run_code_test_sends); production
# never sets it. Direct tests of code_test_sends.process_queued_test_sends
# are unaffected (the gate lives in the boot hook, not the processor).
os.environ.setdefault('CODE_TEST_SENDS_DISABLED', '1')

# Same race for the render-probe boot lane (account_diagnostics.
# RENDER_PROBE_QUEUE): its claim writes + dry-run render in the boot daemon
# thread race route-test temp DBs. Honored by the web_server boot hook only;
# direct tests of account_diagnostics.process_queued_render_probes are
# unaffected. Production never sets it.
os.environ.setdefault('RENDER_PROBES_DISABLED', '1')

# Same again for the fleet extraction trial boot lane (account_diagnostics.
# EXTRACT_TRIAL_QUEUE): its claim writes race route-test temp DBs, and its
# default path builds real Gmail clients + makes Sonnet calls. Honored by
# the web_server boot hook only; direct tests of
# process_queued_extract_trials are unaffected. Production never sets it.
os.environ.setdefault('EXTRACT_TRIALS_DISABLED', '1')

# The REAL APScheduler must never run in the test process: web_server
# starts it at import time, its 1-minute send_hold_releaser dispatches a
# thread that lands inside any test patching threading.Thread (capture-list
# pollution: test_first_digest_needs_onboarding saw
# '_release_expired_review_holds' in its fired-work list), and every
# interval job's `Database()` writes into whichever test's temp DB the
# `app` fixture has patched in at that moment (row pollution:
# test_orphaned_household_repair counted phantom orphans). Honored by
# web_server._start_scheduler; production never sets it.
os.environ.setdefault('SCHEDULER_DISABLED', '1')

# Same again for the account-diagnostics boot lane (account_diagnostics.
# process_queued_diagnostics): its 'diag:' claim writes race route-test temp
# DBs, and its default gather_account_diagnostic builds a real Gmail client.
# This is the boot lane that had no kill switch until 2026-07-17; leaving it
# armed made test_morning_report's dry endpoint flaky whenever a route test
# (e.g. test_home_v4) booted web_server first. Honored by the web_server boot
# hook only; direct tests of process_queued_diagnostics are unaffected.
# Production never sets it.
os.environ.setdefault('ACCOUNT_DIAG_DISABLED', '1')

# The published-school-calendar lookup (school_calendar.ensure_calendars_for_user,
# unset = ON for every family since 2026-09-09) runs inside every live
# letter build. Its default fetchers reach the real internet (school sites,
# district PDFs, 15s timeout each, up to 14 fetches per school) and the
# real model, so with it armed the admin/freeze/engine tests spent minutes
# per family on CI and the suite ran past its 45-minute clock. Off here by
# default; tests of the lookup itself delete this variable and hand in fake
# fetchers (tests/test_school_calendar_always_looks.py). Production never
# sets it.
os.environ.setdefault('SCHOOL_CALENDAR_LOOKUP', '0')

# ============ Module-level mocking for uninstalled packages ============
# These must happen before any project code is imported.

from unittest.mock import MagicMock

def _ensure_mock_module(name):
    """Insert a MagicMock into sys.modules if not already present,
    and wire it as an attribute on its parent mock module."""
    if name in sys.modules:
        return sys.modules[name]
    mock = MagicMock()
    sys.modules[name] = mock
    # Wire parent.child so `from parent.child import X` works
    parts = name.rsplit(".", 1)
    if len(parts) == 2:
        parent_name, child_attr = parts
        parent = _ensure_mock_module(parent_name)
        setattr(parent, child_attr, mock)
    return mock


_MISSING_MODULES = [
    # google namespace
    "google",
    "google.oauth2",
    "google.oauth2.credentials",
    "google.auth",
    "google.auth.transport",
    "google.auth.transport.requests",
    "google_auth_oauthlib",
    "google_auth_oauthlib.flow",
    "googleapiclient",
    "googleapiclient.discovery",
    "googleapiclient.errors",
    # cryptography (used by token_manager)
    "cryptography",
    "cryptography.fernet",
    # anthropic (used by smart_scanner)
    "anthropic",
    # openai (used by llm_client for the letter checker only)
    "openai",
]

for mod_name in _MISSING_MODULES:
    _ensure_mock_module(mod_name)

# Provide a usable Fernet mock that round-trips encrypt/decrypt
_fernet_mod = sys.modules["cryptography.fernet"]


class _FakeFernet:
    def __init__(self, key=None):
        pass

    def encrypt(self, data):
        return b"enc:" + data

    def decrypt(self, data):
        if isinstance(data, bytes) and data.startswith(b"enc:"):
            return data[4:]
        return data

    @staticmethod
    def generate_key():
        return b"fake-fernet-key-for-testing-only!"


_fernet_mod.Fernet = _FakeFernet

# Provide a usable Credentials mock
_creds_mod = sys.modules["google.oauth2.credentials"]


class _FakeCredentials:
    def __init__(self, token=None, refresh_token=None, token_uri=None,
                 client_id=None, client_secret=None, scopes=None, **kw):
        self.token = token
        self.refresh_token = refresh_token
        self.token_uri = token_uri
        self.client_id = client_id
        self.client_secret = client_secret
        self.scopes = scopes
        self.expired = False
        self.valid = True
        self.expiry = None


_creds_mod.Credentials = _FakeCredentials

# Mock gmail_client module (project-internal but may not be importable
# if it has heavy dependencies at the top level)
if "gmail_client" not in sys.modules:
    _gmail_mod = types.ModuleType("gmail_client")
    _gmail_mod.GmailClient = MagicMock
    _gmail_mod.GMAIL_READ_RETRIES = 3

    def _stub_execute_read(request):
        """Mirrors the real gmail_client._execute_read so callers that do
        `from gmail_client import _execute_read` (oneshot_digest,
        roundup_corroboration) keep working against this lightweight
        stub and against test fakes whose execute() takes no kwargs."""
        try:
            return request.execute(num_retries=_gmail_mod.GMAIL_READ_RETRIES)
        except TypeError as e:
            msg = str(e)
            if 'num_retries' not in msg or 'unexpected keyword' not in msg:
                raise
            return request.execute()

    _gmail_mod._execute_read = _stub_execute_read
    sys.modules["gmail_client"] = _gmail_mod

# Provide HttpError on the googleapiclient.errors mock
_errors_mod = sys.modules["googleapiclient.errors"]
_errors_mod.HttpError = type("HttpError", (Exception,), {})

# Ensure project root is on sys.path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


# ============ Fixtures ============

@pytest.fixture(autouse=True)
def _deterministic_check_vendor(monkeypatch):
    """Who checks a letter depends on which API keys exist, so a key in
    the developer's shell would otherwise change what the suite asserts.
    Tests that care set these themselves."""
    for name in ('CHECK_VENDOR', 'CHECK_OPENAI_MODEL', 'OPENAI_API_KEY'):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _ledger_journal_beside_test_db(request, monkeypatch):
    """The ledger journal's working copy lives in a shared temp folder in
    production (it is off the persistent disk). Tests that exercise it set
    DATABASE_PATH to a per-test folder, so point the working copy at that
    folder instead, or parallel workers would share one journal file.
    Only test_letter_ledger* files get this; the production default is
    pinned in tests/test_report_store.py."""
    name = os.path.basename(str(getattr(request.node, 'fspath', '')))
    if not name.startswith('test_letter_ledger'):
        return
    import importlib
    from pathlib import Path
    mod = importlib.import_module('letter_ledger_shadow')

    def _beside_db():
        override = (os.environ.get('LETTER_LEDGER_JOURNAL_DIR') or '').strip()
        if override:
            return Path(override)
        db = os.environ.get('DATABASE_PATH') or '/var/data/dailynest.db'
        return Path(db).resolve().parent / 'letter_ledger' / 'journal'

    monkeypatch.setattr(mod, '_journal_dir', _beside_db)


@pytest.fixture
def temp_dir():
    """Create a temporary directory that is cleaned up after the test.

    Route handlers all over web_server.py kick off real background daemon
    threads (the Twilio SMS webhook, assorted /admin async triggers, ...)
    that open their own `Database()` connection against whatever db_path
    was live when they were spawned -- the same temp path this fixture
    hands out via the `app`/`client` fixtures. Locally these threads finish
    almost instantly and the race never shows. On a loaded CI runner
    running the full ~15,800-test suite, a spawned thread can still be
    mid-write when this fixture's teardown removes the directory out from
    under it, and sqlite reports that as "disk I/O error" -- observed as
    `[sms-inbound] unexpected error (swallowed): OperationalError: disk I/O
    error` in the full-suite log, with the actual test-level fallout
    landing on whichever unrelated, timing-sensitive test happens to be
    running at that moment (a different pair each run). Give any thread
    spawned during the test a bounded window to finish before the
    directory goes away, so completion -- not survival past the test --
    decides whether it can still touch the now-removed path.
    """
    d = tempfile.mkdtemp()
    before = set(threading.enumerate())
    yield d
    for t in set(threading.enumerate()) - before:
        if t.is_alive():
            t.join(timeout=5)
    shutil.rmtree(d, ignore_errors=True)


@pytest.fixture
def temp_db(temp_dir):
    """Database instance backed by a temporary SQLite file."""
    from database import Database
    db_path = os.path.join(temp_dir, "test.db")
    return Database(db_path=db_path)


@pytest.fixture
def app(temp_dir, monkeypatch):
    """Flask test app with test configuration.

    Patches Database so every route uses the temporary database and patches
    auth decorators so protected routes can be exercised without real OAuth.
    """
    db_path = os.path.join(temp_dir, "test.db")

    # Patch Database to always use the temp path
    from database import Database
    _orig_init = Database.__init__

    def _patched_init(self, **kwargs):
        _orig_init(self, db_path=db_path)

    monkeypatch.setattr(Database, "__init__", _patched_init)

    from web_server import app as flask_app
    overrides = {
        "TESTING": True,
        "SECRET_KEY": "test-secret-key",
        "SERVER_NAME": "localhost",
    }
    # Put the global app back afterwards. A leftover SERVER_NAME makes every
    # later request for another host (dailynest.io, join.dailynest.io) a 404,
    # which failed the /health tests whenever they shared a worker with a
    # file that used this fixture.
    saved = {key: flask_app.config.get(key) for key in overrides}
    missing = [key for key in overrides if key not in flask_app.config]
    flask_app.config.update(overrides)
    try:
        yield flask_app
    finally:
        flask_app.config.update(saved)
        for key in missing:
            flask_app.config.pop(key, None)


@pytest.fixture
def client(app):
    """Flask test client."""
    return app.test_client()


@pytest.fixture
def mock_user():
    """Sample user dictionary matching the shape returned by Database.get_user."""
    return {
        "id": "user-test-1234",
        "email": "parent@example.com",
        "google_id": "google-999",
        "display_name": "Test Parent",
        "digest_time": "19:00",
        "timezone": "America/New_York",
        "onboarding_complete": 1,
        "is_active": 1,
        "created_at": "2025-01-01 00:00:00",
        "last_login": "2025-01-02 00:00:00",
    }


@pytest.fixture
def sample_parsed_data():
    """Sample data structure returned by the Claude parser."""
    return {
        "summary": "Two events and one action item this week.",
        "events": [
            {
                "title": "Spring Concert",
                "date": "2025-04-15",
                "child": "Jack",
                "location": "School Auditorium",
                "description": "Annual spring concert",
                "all_day": False,
                "source_subject": "Spring Concert Reminder",
            },
        ],
        "action_items": [
            {
                "task": "Sign permission slip",
                "child": "Lucie",
                "deadline": "2025-04-10",
                "urgency": "high",
                "source_subject": "Field Trip Permission",
            },
        ],
        "schedule_changes": [
            {
                "child": "Jack",
                "change": "Early dismissal at 12:30",
                "date": "2025-04-12",
                "new_time": "12:30",
                "source_subject": "Schedule Change Notice",
            },
        ],
        "items_to_bring": [
            {
                "item": "Sunscreen and hat",
                "child": "Lucie",
                "date_needed": "2025-04-15",
                "notes": "Field day",
            },
        ],
    }
