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

# Signed links read SECRET_KEY from the environment (signing_secret.py). With
# it unset they now use a random per-process key instead of a known default,
# so give the suite the same fixed value production-like tests have always
# signed with. Tests of the "no key" path delete it themselves.
os.environ.setdefault('SECRET_KEY', 'dev-secret-key-change-in-prod')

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

# ============ Opt-in: run the whole suite against Postgres ============
# Postgres cutover item 4 (docs/postgres/CUTOVER_PLAN.md). Set PG_SUITE_URL to
# an ADMIN DSN on a local Postgres (e.g. postgresql://postgres@localhost:55432/
# postgres) and every `Database()` in the suite becomes the Postgres backend,
# pointed at a per-xdist-worker database cloned from a template that
# `alembic upgrade head` built. Unset = none of this runs and the SQLite suite
# is untouched. Driver: scripts/pg_suite_report.py. SUNSET: delete with the
# SQLite backend (or once the suite is green on Postgres and runs in CI).
PG_SUITE_URL = os.environ.get('PG_SUITE_URL', '').strip()
_PG_SUITE_STATE = {}
_PG_TEMPLATE_DB = 'dn_suite_template'
_PG_SEED_TABLE = '_pg_suite_seed'


def _pg_suite_dsn(admin_url, dbname):
    from urllib.parse import urlsplit, urlunsplit
    parts = urlsplit(admin_url)
    return urlunsplit((parts.scheme, parts.netloc, '/' + dbname, parts.query, ''))


def _pg_suite_alembic_head():
    root = os.path.join(os.path.dirname(__file__), '..')
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    cfg = Config(os.path.join(root, 'alembic.ini'))
    cfg.set_main_option('script_location', os.path.join(root, 'migrations'))
    return ScriptDirectory.from_config(cfg).get_current_head()


def _pg_suite_build_template(admin_url):
    """(Re)build dn_suite_template at alembic head if missing or stale, then
    snapshot any rows the migrations seeded into _pg_suite_seed. Caller holds
    the file lock."""
    import subprocess
    import psycopg2
    head = _pg_suite_alembic_head()
    admin = psycopg2.connect(_pg_suite_dsn(admin_url, 'postgres'))
    admin.autocommit = True
    try:
        cur = admin.cursor()
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (_PG_TEMPLATE_DB,))
        exists = cur.fetchone() is not None
        current = None
        if exists:
            try:
                c = psycopg2.connect(_pg_suite_dsn(admin_url, _PG_TEMPLATE_DB))
                try:
                    k = c.cursor()
                    k.execute("SELECT version_num FROM alembic_version")
                    row = k.fetchone()
                    current = row[0] if row else None
                    k.execute("SELECT to_regclass(%s)", (_PG_SEED_TABLE,))
                    if k.fetchone()[0] is None:
                        current = None
                finally:
                    c.close()
            except Exception:
                current = None
        if current == head:
            return
        if exists:
            cur.execute("DROP DATABASE %s WITH (FORCE)" % _PG_TEMPLATE_DB)
        # UTF8 explicitly: this cluster's default is SQL_ASCII, which makes
        # psycopg2 reject every non-ASCII string (curly quotes, middle dots),
        # an artifact production's UTF8 database does not have.
        cur.execute("CREATE DATABASE %s ENCODING 'UTF8' LC_COLLATE 'C' "
                    "LC_CTYPE 'C' TEMPLATE template0" % _PG_TEMPLATE_DB)
    finally:
        admin.close()
    url = _pg_suite_dsn(admin_url, _PG_TEMPLATE_DB)
    root = os.path.join(os.path.dirname(__file__), '..')
    env = dict(os.environ, DATABASE_URL=url)
    res = subprocess.run([sys.executable, '-m', 'alembic', '-c', 'alembic.ini',
                          'upgrade', 'head'], cwd=root, env=env,
                         capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError('alembic upgrade head failed for the PG suite '
                           'template:\n' + res.stdout[-2000:] + res.stderr[-4000:])
    c = psycopg2.connect(url)
    try:
        k = c.cursor()
        k.execute("CREATE TABLE %s (tbl text PRIMARY KEY, rows jsonb NOT NULL)" % _PG_SEED_TABLE)
        k.execute("SELECT table_name FROM information_schema.tables "
                  "WHERE table_schema='public' AND table_type='BASE TABLE' "
                  "AND table_name NOT IN ('alembic_version', %s)", (_PG_SEED_TABLE,))
        for (t,) in k.fetchall():
            k.execute('SELECT count(*) FROM "%s"' % t)
            if k.fetchone()[0]:
                k.execute('INSERT INTO %s SELECT %%s, jsonb_agg(to_jsonb(x)) FROM "%s" x'
                          % (_PG_SEED_TABLE, t), (t,))
        c.commit()
    finally:
        c.close()


def _pg_suite_setup():
    import fcntl
    import tempfile
    import psycopg2
    worker = os.environ.get('PYTEST_XDIST_WORKER', 'master')
    dbname = 'dn_suite_%s' % worker
    lock_path = os.path.join(tempfile.gettempdir(), 'dn_suite_template.lock')
    with open(lock_path, 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            _pg_suite_build_template(PG_SUITE_URL)
            admin = psycopg2.connect(_pg_suite_dsn(PG_SUITE_URL, 'postgres'))
            admin.autocommit = True
            try:
                cur = admin.cursor()
                cur.execute("DROP DATABASE IF EXISTS %s WITH (FORCE)" % dbname)
                cur.execute("CREATE DATABASE %s TEMPLATE %s" % (dbname, _PG_TEMPLATE_DB))
                # The dual-backend and migration-tooling tests drop and
                # rebuild tables in whatever PG_TEST_URL names. Give them a
                # scratch database of their own, or they would wipe the
                # suite database out from under every later test.
                cur.execute("DROP DATABASE IF EXISTS %s_scratch WITH (FORCE)" % dbname)
                cur.execute("CREATE DATABASE %s_scratch TEMPLATE %s"
                            % (dbname, _PG_TEMPLATE_DB))
            finally:
                admin.close()
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    url = _pg_suite_dsn(PG_SUITE_URL, dbname)
    _PG_SUITE_STATE.update(dbname=dbname, url=url)
    os.environ['DATABASE_BACKEND'] = 'postgres'
    os.environ['DATABASE_URL'] = url
    os.environ['PG_TEST_URL'] = _pg_suite_dsn(PG_SUITE_URL, dbname + '_scratch')


if PG_SUITE_URL:
    _pg_suite_setup()

def pytest_configure(config):
    config.addinivalue_line(
        'markers',
        "sqlite_only(reason): the test's whole point is a SQLite internal "
        "(a db_path file, PRAGMA / sqlite_master, the _init_db boot "
        "migrations, sqlite3 date functions in the SQL under test). It is "
        "skipped when the suite runs against Postgres (PG_SUITE_URL set) and "
        "runs as always otherwise. A test that merely uses SQLite to seed a "
        "row should use tests/neutral_db.py instead, not this marker.")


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


# The live-writer gate must call the installed SDK, never the unit-test mock.
# Import it before the mock list (and before mocked SDK dependencies).
if os.environ.get('LETTER_FACTS_LIVE_WRITER') == '1':
    try:
        import anthropic as _live_anthropic
    except ImportError as exc:
        raise RuntimeError(
            'LETTER_FACTS_LIVE_WRITER=1 requires the installed anthropic SDK; '
            'live writer checks cannot use a mock.') from exc
    if (not isinstance(_live_anthropic, types.ModuleType)
            or not isinstance(getattr(_live_anthropic, 'Anthropic', None), type)):
        raise RuntimeError(
            'LETTER_FACTS_LIVE_WRITER=1 requires the real anthropic SDK; '
            'anthropic is already mocked.')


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
def _clean_letter_off_unless_asked(monkeypatch):
    """The clean letter (clean_letter.py) is on by default for four real
    accounts, the founder's among them, and hundreds of renderer tests use
    her address to pin the ordinary letter. Off here; tests/test_clean_letter.py
    turns it back on for itself."""
    monkeypatch.setenv('CLEAN_LETTER', '0')
    # Same for the founder-only openers (since_yesterday.py,
    # tomorrow_prep.py): on by default for her address, off for the
    # suite; their own test files turn them back on.
    monkeypatch.setenv('SINCE_YESTERDAY', '0')
    monkeypatch.setenv('TOMORROW_PREP', '0')
    # Reminder memory (founder-only) and the nightly school calendar web
    # search are on by default since 2026-10-10; off for the suite, and
    # their own test files turn them back on.
    monkeypatch.setenv('REMINDER_MEMORY_ENABLED', '0')
    monkeypatch.setenv('SCHOOL_CALENDAR_WEB_SEARCH', '0')
    monkeypatch.setenv('SCHOOL_CALENDAR_WEB_SEARCH_EXECUTE', '0')
    # The AI repeat-spotter (same_fact_judge.py) is on for every family
    # since 2026-10-10; off for the suite so no letter test reaches a real
    # model. Its own tests set or clear it themselves.
    monkeypatch.setenv('SAME_FACT_JUDGE_ENABLED', '0')
    # The second read of dates and times before a send (date_second_read.py)
    # is on for every family since 2026-10-15 and makes one model call per
    # live letter; off for the suite. tests/test_date_second_read.py turns
    # it back on for itself.
    monkeypatch.setenv('DATE_SECOND_READ', '0')
    # The verified reader's shadow tick (verified_reader_daily.py) is a kill
    # switch, on by default since 2026-11-01; off for the suite so no test
    # reaches a real inbox or model. Its own tests turn it back on.
    monkeypatch.setenv('VERIFIED_READER_SHADOW', '0')
    # The founder's morning note (morning_note.py) replaces the sectioned
    # business report by default and asks a model to write it; off for the
    # suite so the report tests keep pinning the old renderer and no test
    # reaches a real model. tests/test_morning_note.py turns it back on.
    monkeypatch.setenv('MORNING_NOTE', '0')
    # The 2026-11-18 cost cuts are kill switches, on by default in the
    # product. Off for the suite so the older tests keep pinning the
    # behaviour each switch restores (the paid source-correction call,
    # the unlimited empty-letter retries, reading every attached image,
    # the nightly ledger shadow tick) and so no test opens the real
    # picture-memory store. Each cut's own test file turns it back on:
    # test_source_correction_skip, test_empty_letter_limits,
    # test_ocr_signature_floor, test_attachment_transcripts,
    # test_maintain_mode.
    monkeypatch.setenv('SOURCE_CORRECTION_SKIP', '0')
    monkeypatch.setenv('EMPTY_LETTER_RETRY_LIMITS', '0')
    monkeypatch.setenv('OCR_SKIP_SIGNATURE_IMAGES', '0')
    monkeypatch.setenv('ATTACHMENT_TRANSCRIPT_REUSE_ENABLED', '0')
    monkeypatch.setenv('TEST_LANES_PAUSED', '0')


@pytest.fixture(autouse=True)
def _letter_fixtures_belong_to_the_test_account(monkeypatch):
    """Hand-built letter rows in the suite belong to that test account.

    The product records ownership when a row is built from an account's
    own mail, and the send refuses a row that still names nobody. These
    fixtures never went through that builder. Recording the account here
    keeps the other letter tests about the thing they are testing.

    A test that sets ``_ownership_unproven`` on the briefing is proving
    the refusal, so this fixture leaves those rows alone.
    """
    import functools
    import digest_sender
    original = digest_sender.DigestSender.generate_and_send

    @functools.wraps(original)
    def wrapped(self, to_emails, parsed_data, email_count, dry_run=False):
        if (not dry_run and getattr(self, 'user_id', None)
                and isinstance(parsed_data, dict)
                and not parsed_data.get('_ownership_unproven')):
            from account_boundary import carry_source_owner
            carry_source_owner(self.user_id, parsed_data)
        return original(
            self, to_emails, parsed_data, email_count, dry_run=dry_run)

    monkeypatch.setattr(
        digest_sender.DigestSender, 'generate_and_send', wrapped)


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


# ============ Postgres suite: clean slate per test (opt-in) ============

if PG_SUITE_URL:
    import psycopg2 as _pg2

    @pytest.fixture(scope='session', autouse=True)
    def _pg_suite_session():
        yield
        try:
            import database_pg
            for pool in list(database_pg._POOLS.values()):
                try:
                    pool.closeall()
                except Exception:
                    pass
            database_pg._POOLS.clear()
        except Exception:
            pass
        if os.environ.get('PG_SUITE_KEEP') == '1':
            return
        try:
            admin = _pg2.connect(_pg_suite_dsn(PG_SUITE_URL, 'postgres'))
            admin.autocommit = True
            for name in (_PG_SUITE_STATE['dbname'],
                         _PG_SUITE_STATE['dbname'] + '_scratch'):
                admin.cursor().execute("DROP DATABASE IF EXISTS %s WITH (FORCE)"
                                       % name)
            admin.close()
        except Exception:
            pass

    _PG_TABLE_COUNT_SQL = ("SELECT count(*) FROM information_schema.tables "
                           "WHERE table_schema='public' "
                           "AND table_type='BASE TABLE'")

    def _pg_suite_connect():
        conn = _PG_SUITE_STATE.get('conn')
        if conn is not None and not conn.closed:
            # Some modules create their own tables at runtime (judge_restore_log,
            # the business report ones, ...). They exist only on the SQLite
            # database of the test that made them; left in the shared worker
            # database they would leak into every later test (one test counts
            # every table with a user_id column). One cheap count per test
            # notices a stray table and puts the schema back to the template's.
            cur = conn.cursor()
            cur.execute(_PG_TABLE_COUNT_SQL)
            if cur.fetchone()[0] != _PG_SUITE_STATE.get('table_count'):
                base = _PG_SUITE_STATE['template_tables']
                cur.execute("SELECT table_name FROM information_schema.tables "
                            "WHERE table_schema='public' "
                            "AND table_type='BASE TABLE'")
                for (t,) in cur.fetchall():
                    if t not in base:
                        cur.execute('DROP TABLE IF EXISTS "%s" CASCADE' % t)
                cur.execute(_PG_TABLE_COUNT_SQL)
                if cur.fetchone()[0] != _PG_SUITE_STATE.get('table_count'):
                    conn.close()          # still different: rebuild the lists
                    conn = None
        if conn is None or conn.closed:
            conn = _pg2.connect(_PG_SUITE_STATE['url'])
            conn.autocommit = True
            cur = conn.cursor()
            cur.execute(_PG_TABLE_COUNT_SQL)
            _PG_SUITE_STATE['table_count'] = cur.fetchone()[0]
            cur.execute("SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema='public' AND table_type='BASE TABLE' "
                        "AND table_name NOT IN ('alembic_version', %s)",
                        (_PG_SEED_TABLE,))
            tables = sorted(r[0] for r in cur.fetchall())
            if 'template_tables' not in _PG_SUITE_STATE:
                _PG_SUITE_STATE['template_tables'] = set(tables) | {
                    'alembic_version', _PG_SEED_TABLE}
            cur.execute('SELECT tbl FROM %s' % _PG_SEED_TABLE)
            seeded = sorted(r[0] for r in cur.fetchall())
            # table -> sequences it owns (identity / serial), so a table that
            # was filled and emptied inside a test still gets its ids reset.
            cur.execute("SELECT t.relname, s.relname FROM pg_depend d "
                        "JOIN pg_class t ON t.oid = d.refobjid "
                        "JOIN pg_class s ON s.oid = d.objid AND s.relkind = 'S' "
                        "WHERE d.deptype IN ('a', 'i')")
            seq_owner = {}
            for t, sq in cur.fetchall():
                seq_owner[sq] = t
            _PG_SUITE_STATE.update(
                conn=conn, tables=tables, seeded=seeded, seq_owner=seq_owner,
                exists_sql=' UNION ALL '.join(
                    'SELECT \'%s\' WHERE EXISTS (SELECT 1 FROM "%s")' % (t, t)
                    for t in tables if t not in seeded))
        return conn

    def _pg_suite_dirty(cur):
        """Tables with rows, or whose id sequence has been used. One cheap
        round trip instead of a 0.4s TRUNCATE of all ~100 tables per test."""
        dirty = set()
        cur.execute(_PG_SUITE_STATE['exists_sql'])
        dirty.update(r[0] for r in cur.fetchall())
        cur.execute("SELECT sequencename FROM pg_sequences "
                    "WHERE schemaname = 'public' AND last_value IS NOT NULL")
        owner = _PG_SUITE_STATE['seq_owner']
        for (sq,) in cur.fetchall():
            if sq in owner:
                dirty.add(owner[sq])
        # seeded tables are handled by delete + re-insert, not truncate
        return sorted(dirty - set(_PG_SUITE_STATE['seeded']))

    def _pg_suite_reset():
        conn = _pg_suite_connect()
        cur = conn.cursor()
        dirty = _pg_suite_dirty(cur)
        if dirty:
            sql = ('TRUNCATE ' + ', '.join('"%s"' % t for t in dirty)
                   + ' RESTART IDENTITY CASCADE')
            try:
                cur.execute("SET lock_timeout = '15s'")
                cur.execute(sql)
            except Exception:
                # A leaked thread / pooled connection still holds a lock: kill
                # every other session on this worker DB and start the pool over.
                cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                            "WHERE datname = current_database() AND pid <> pg_backend_pid()")
                try:
                    import database_pg
                    database_pg._POOLS.clear()
                except Exception:
                    pass
                cur.execute(sql)
        for t in _PG_SUITE_STATE['seeded']:
            cur.execute('DELETE FROM "%s"' % t)
            cur.execute('INSERT INTO "%s" SELECT * FROM jsonb_populate_recordset('
                        'NULL::"%s", (SELECT rows FROM %s WHERE tbl = %%s))'
                        % (t, t, _PG_SEED_TABLE), (t,))

    def _pg_suite_install_db_path_isolation():
        """A SQLite test that opens `Database(db_path=a)` and then
        `Database(db_path=b)` gets two EMPTY databases. Under Postgres every
        Database() lands on the worker database, so the second one saw the
        first one's users (`users_email_key` / `users_google_id_key`
        violations). Keep that observable behaviour: the first distinct path
        in a test is the worker database, every further distinct path is a
        fresh clone of the template, dropped when the test ends. Re-opening
        a path already seen returns the same database, like a file would."""
        import database
        if getattr(database.Database, '_pg_suite_isolated', False):
            return
        orig_new = database.Database.__new__

        def _new(cls, *args, **kwargs):
            if cls is database.Database:
                path = kwargs.get('db_path', args[0] if args else None)
                if path is not None:
                    seen = _PG_SUITE_STATE.setdefault('paths', {})
                    key = os.fspath(path)
                    if key not in seen:
                        if not seen:
                            seen[key] = _PG_SUITE_STATE['url']
                        else:
                            name = '%s_alt%d' % (_PG_SUITE_STATE['dbname'],
                                                 len(seen))
                            admin = _pg2.connect(
                                _pg_suite_dsn(PG_SUITE_URL, 'postgres'))
                            admin.autocommit = True
                            try:
                                cur = admin.cursor()
                                cur.execute('DROP DATABASE IF EXISTS %s '
                                            'WITH (FORCE)' % name)
                                cur.execute('CREATE DATABASE %s TEMPLATE %s'
                                            % (name, _PG_TEMPLATE_DB))
                            finally:
                                admin.close()
                            seen[key] = _pg_suite_dsn(PG_SUITE_URL, name)
                            _PG_SUITE_STATE.setdefault('clones', []).append(name)
                    if seen[key] != _PG_SUITE_STATE['url']:
                        from database_pg import PostgresDatabase
                        return PostgresDatabase(dsn=seen[key])
            return orig_new(cls, *args, **kwargs)

        database.Database.__new__ = staticmethod(_new)
        database.Database._pg_suite_isolated = True

    # SQLite does not enforce foreign keys, so a fixture can write a child row
    # for a user id it never created ('u1', 'uid-mkt-footer', ...). Postgres
    # does. For the entry points those fixtures use, create a bare users row
    # first (only when it is missing), which is what SQLite effectively let
    # them get away with. Test-only: the app's own writes are untouched.
    _FK_STUB_USER_METHODS = ('add_pending_event', 'add_action_item',
                             'upsert_user_tokens', 'log_digest')

    def _pg_suite_install_user_stubs():
        import functools
        import inspect
        from database_pg import PostgresDatabase
        if getattr(PostgresDatabase, '_pg_suite_user_stubs', False):
            return

        def wrap(name):
            orig = getattr(PostgresDatabase, name)
            sig = inspect.signature(orig)

            @functools.wraps(orig)
            def method(self, *args, **kwargs):
                try:
                    uid = sig.bind(self, *args, **kwargs).arguments.get('user_id')
                except TypeError:
                    uid = None
                if uid:
                    with self._connection() as conn:
                        conn.cursor().execute(
                            'INSERT INTO users (id, email, google_id) '
                            'VALUES (%s, %s, %s) ON CONFLICT DO NOTHING',
                            (uid, '%s@pg-suite-stub.test' % uid, 'pg-stub-' + uid))
                return orig(self, *args, **kwargs)
            setattr(PostgresDatabase, name, method)

        for name in _FK_STUB_USER_METHODS:
            wrap(name)
        PostgresDatabase._pg_suite_user_stubs = True

    def _pg_suite_drop_clones():
        names = _PG_SUITE_STATE.pop('clones', [])
        _PG_SUITE_STATE.pop('paths', None)
        if not names:
            return
        try:
            import database_pg
            for dsn in [d for d in list(database_pg._POOLS)
                        if any(d.rstrip('/').endswith('/' + n) for n in names)]:
                try:
                    database_pg._POOLS.pop(dsn).closeall()
                except Exception:
                    pass
            admin = _pg2.connect(_pg_suite_dsn(PG_SUITE_URL, 'postgres'))
            admin.autocommit = True
            for n in names:
                admin.cursor().execute('DROP DATABASE IF EXISTS %s WITH (FORCE)' % n)
            admin.close()
        except Exception:
            pass

    # SQLite boot migrations that were deliberately never ported to
    # PostgresDatabase (docs/postgres/TRANSLATION_INVENTORY_2026-09-09.md):
    # Alembic owns the schema and create_user already files a new user into
    # its household. A test that calls one of these directly (in its body, its
    # class, or a fixture it uses) is testing the SQLite boot path.
    _SQLITE_BOOT_CALLS = ('.backfill_households(',
                          '.backfill_household_schedules(',
                          '._init_db(')

    def _pg_suite_calls_sqlite_boot(item):
        import inspect
        funcs = [getattr(item, 'function', None), getattr(item, 'cls', None)]
        info = getattr(item, '_fixtureinfo', None)
        for defs in (getattr(info, 'name2fixturedefs', None) or {}).values():
            funcs.extend(getattr(d, 'func', None) for d in defs)
        for fn in funcs:
            if fn is None:
                continue
            try:
                src = inspect.getsource(fn)
            except (OSError, TypeError):
                continue
            if any(call in src for call in _SQLITE_BOOT_CALLS):
                return True
        return False

    def pytest_collection_modifyitems(config, items):
        skip = pytest.mark.skip(
            reason='SQLite boot migration (backfill_households / '
                   'backfill_household_schedules / _init_db) is intentionally '
                   'not ported to Postgres; Alembic owns the schema')
        for item in items:
            marker = item.get_closest_marker('sqlite_only')
            if marker is not None:
                why = (marker.args[0] if marker.args
                       else marker.kwargs.get('reason', 'SQLite internals'))
                item.add_marker(pytest.mark.skip(
                    reason='SQLite-only by design: %s' % why))
            elif _pg_suite_calls_sqlite_boot(item):
                item.add_marker(skip)

    @pytest.fixture(autouse=True)
    def _pg_suite_clean_slate():
        # Tests may monkeypatch/delete these; make sure the next Database()
        # still lands on this worker's Postgres.
        os.environ['DATABASE_BACKEND'] = 'postgres'
        os.environ['DATABASE_URL'] = _PG_SUITE_STATE['url']
        _pg_suite_install_db_path_isolation()
        _pg_suite_install_user_stubs()
        _PG_SUITE_STATE.pop('paths', None)
        _pg_suite_reset()
        yield
        _pg_suite_drop_clones()


@pytest.fixture(autouse=True)
def _no_real_dns_for_outbound_guards(monkeypatch, request):
    """The SSRF guards resolve hostnames. Tests use made-up names with
    injected fetchers, so resolve every non-IP-literal name to a public
    address instead of touching real DNS. Tests that exercise the guard
    patch `school_calendar._resolve_host` / `link_fetcher._resolve_all`
    themselves (their patch lands after this one), or opt out with
    @pytest.mark.real_resolver."""
    if request.node.get_closest_marker('real_resolver'):
        yield
        return
    import net_safety
    real = net_safety.resolve_all
    import ipaddress as _ip

    def fake(host):
        try:
            _ip.ip_address(host)
            return [host]
        except ValueError:
            return ['93.184.216.34']
    monkeypatch.setattr(net_safety, 'resolve_all', fake)
    yield
