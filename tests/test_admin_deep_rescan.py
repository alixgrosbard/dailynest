"""Tool 1: /admin/deep-rescan — Gmail-level targeted re-parse.

Fetch specific Gmail messages by sender+window via the user's OAuth token, run
the normal classification, then persist via the SAME reparse seam scans use.

Covers: key-gate, param validation, dry-run fetches metadata only (no parse),
processed-skip honored, include_processed forgets-then-parses, the 25-message
cap, and that persistence goes through reparse_emails_for_user (the same
function the targeted reparse path calls — no forked parse path).
"""
import importlib
import json
import os
import tempfile

import pytest


# --------------------------------------------------------------------------
# Fake Gmail service — supports .users().messages().list() and .get().
# --------------------------------------------------------------------------
class _FakeMessagesApi:
    def __init__(self, store):
        self._store = store  # {gmail_id: {'subject':..,'date':..}}

    def list(self, userId=None, q=None, maxResults=None, pageToken=None):
        ids = list(self._store.keys())[: (maxResults or 100)]
        payload = {'messages': [{'id': i} for i in ids]}
        return _Exec(payload)

    def get(self, userId=None, id=None, format=None, metadataHeaders=None):
        m = self._store.get(id, {})
        headers = [
            {'name': 'Subject', 'value': m.get('subject', '')},
            {'name': 'Date', 'value': m.get('date', '')},
        ]
        return _Exec({'payload': {'headers': headers}})


class _Exec:
    def __init__(self, payload):
        self._payload = payload

    def execute(self):
        return self._payload


class _FakeUsers:
    def __init__(self, store):
        self._m = _FakeMessagesApi(store)

    def messages(self):
        return self._m


class _FakeService:
    def __init__(self, store):
        self._u = _FakeUsers(store)

    def users(self):
        return self._u


class _FakeGmailClient:
    def __init__(self, store):
        self.service = _FakeService(store)


# --------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------
@pytest.fixture
def admin_key(monkeypatch):
    key = 'test-admin-key-only'
    monkeypatch.setenv('ADMIN_KEY', key)
    return key


@pytest.fixture
def db_path(monkeypatch):
    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    monkeypatch.setenv('DATABASE_PATH', path)
    yield path
    try:
        os.unlink(path)
    except OSError:
        pass


@pytest.fixture
def seeded_db(db_path):
    """User + one processed_emails row (gmail-old) so we can test the skip."""
    from database import Database
    db = Database(db_path)
    uid = 'uid-dr-1'
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, timezone, is_active) "
            "VALUES (?, ?, ?, ?, 1)",
            (uid, 'jen.k.himmel@gmail.com', 'g-dr-1', 'America/New_York'),
        )
        conn.execute(
            "INSERT INTO processed_emails (email_id, user_id, subject, sender, "
            "processed_at) VALUES (?, ?, ?, ?, datetime('now'))",
            ('gmail-old', uid, 'Old camp email', 'camp@horacemann.org'),
        )
        conn.commit()
    return db_path, uid


# Gmail store: one already-processed message + one fresh one.
_GMAIL_STORE = {
    'gmail-old': {'subject': 'HMLD week 1', 'date': 'Mon, 01 Jun 2026'},
    'gmail-new': {'subject': 'HMLD week 2', 'date': 'Mon, 08 Jun 2026'},
}


@pytest.fixture
def wired(seeded_db, admin_key, monkeypatch):
    """Reload web_server with env set, then wire the Gmail + pipeline seams.
    Returns (client, calls) where calls records what reparse was invoked with."""
    import web_server
    importlib.reload(web_server)
    web_server.app.config['TESTING'] = True

    import auth
    import main
    import smart_scanner

    monkeypatch.setattr(auth, 'get_user_credentials', lambda uid: object())
    monkeypatch.setattr(
        main, '_build_gmail_client_from_creds',
        lambda creds: _FakeGmailClient(dict(_GMAIL_STORE)))

    # Fake scanner: classify everything fetched as kid-related.
    class _FakeScanner:
        def __init__(self, **kw):
            pass

        def _fetch_full_emails(self, ids):
            return [{'id': i, 'sender': 'camp@horacemann.org',
                     'subject': _GMAIL_STORE.get(i, {}).get('subject', ''),
                     'snippet': ''} for i in ids]

        def _keyword_pre_filter(self, emails):
            return ([e['id'] for e in emails], [])  # all auto-included

        def _classify_emails(self, remaining):
            return [e['id'] for e in remaining]

    monkeypatch.setattr(smart_scanner, 'SmartScanner', _FakeScanner)

    calls = {}

    def _fake_reparse(user_id, gmail_ids, pace_seconds=2.0):
        calls['user_id'] = user_id
        calls['gmail_ids'] = list(gmail_ids)
        return {'emails': len(gmail_ids), 'events_persisted': len(gmail_ids),
                'actions_persisted': 0, 'errors': 0}

    monkeypatch.setattr(main, 'reparse_emails_for_user', _fake_reparse)

    return web_server.app.test_client(), calls


# --------------------------------------------------------------------------
# key-gate + validation
# --------------------------------------------------------------------------
def test_404_without_key(wired):
    client, _ = wired
    r = client.get('/admin/deep-rescan?user=jen.k.himmel@gmail.com&sender=horacemann.org')
    assert r.status_code == 404


def test_400_missing_user(wired, admin_key):
    client, _ = wired
    r = client.get(f'/admin/deep-rescan?key={admin_key}&sender=horacemann.org')
    assert r.status_code == 400


def test_400_missing_sender(wired, admin_key):
    client, _ = wired
    r = client.get(f'/admin/deep-rescan?key={admin_key}&user=jen.k.himmel@gmail.com')
    assert r.status_code == 400


def test_404_unknown_user(wired, admin_key):
    client, _ = wired
    r = client.get(
        f'/admin/deep-rescan?key={admin_key}&user=nobody@x.com&sender=horacemann.org')
    assert r.status_code == 404


# --------------------------------------------------------------------------
# dry-run: metadata only, no parse
# --------------------------------------------------------------------------
def test_dry_run_lists_metadata_no_parse(wired, admin_key):
    client, calls = wired
    r = client.get(
        f'/admin/deep-rescan?key={admin_key}&user=jen.k.himmel@gmail.com'
        f'&sender=horacemann.org&days=30')
    body = json.loads(r.data)
    assert body['mode'] == 'dry_run'
    assert body['total_matched'] == 2
    subjects = {m['subject'] for m in body['messages']}
    assert subjects == {'HMLD week 1', 'HMLD week 2'}
    # reparse must NOT have been called in dry-run.
    assert calls == {}


def test_dry_run_flags_already_processed(wired, admin_key):
    client, _ = wired
    body = json.loads(client.get(
        f'/admin/deep-rescan?key={admin_key}&user=jen.k.himmel@gmail.com'
        f'&sender=horacemann.org').data)
    by_id = {m['gmail_id']: m for m in body['messages']}
    assert by_id['gmail-old']['already_processed'] is True
    assert by_id['gmail-new']['already_processed'] is False
    # Default (no include_processed) would parse only the 1 unprocessed one.
    assert body['already_processed'] == 1
    assert body['would_parse'] == 1


# --------------------------------------------------------------------------
# execute: processed-skip vs include_processed
# --------------------------------------------------------------------------
def test_execute_skips_already_processed(wired, admin_key):
    client, calls = wired
    body = json.loads(client.get(
        f'/admin/deep-rescan?key={admin_key}&user=jen.k.himmel@gmail.com'
        f'&sender=horacemann.org&execute=1').data)
    # gmail-old is skipped; only gmail-new is parsed.
    assert calls['gmail_ids'] == ['gmail-new']
    assert body['forgotten'] == 0
    assert body['classified_kid_related'] == 1


def test_execute_include_processed_forgets_then_parses(wired, admin_key, seeded_db):
    db_path, uid = seeded_db
    client, calls = wired
    body = json.loads(client.get(
        f'/admin/deep-rescan?key={admin_key}&user=jen.k.himmel@gmail.com'
        f'&sender=horacemann.org&execute=1&include_processed=1').data)
    # BOTH messages parse now; the old one was forgotten first.
    assert set(calls['gmail_ids']) == {'gmail-old', 'gmail-new'}
    assert body['forgotten'] == 1
    # The processed_emails row for gmail-old was deleted.
    from database import Database
    db = Database(db_path)
    with db._connection() as c:
        n = c.execute(
            "SELECT COUNT(*) FROM processed_emails WHERE user_id=? AND email_id=?",
            (uid, 'gmail-old')).fetchone()[0]
    assert n == 0


# --------------------------------------------------------------------------
# persistence goes through the reparse seam (not a forked parse path)
# --------------------------------------------------------------------------
def test_persist_uses_reparse_seam(wired, admin_key):
    client, calls = wired
    client.get(
        f'/admin/deep-rescan?key={admin_key}&user=jen.k.himmel@gmail.com'
        f'&sender=horacemann.org&execute=1')
    # The endpoint delegated to reparse_emails_for_user with the target user_id.
    assert calls['user_id'] == 'uid-dr-1'
    assert 'gmail_ids' in calls


# --------------------------------------------------------------------------
# 25-message cap
# --------------------------------------------------------------------------
def test_message_cap_25(wired, admin_key, monkeypatch):
    client, _ = wired
    import web_server
    # Feed a store of 40 fresh messages; the cap must bound the list to 25.
    big_store = {f'gmail-{i}': {'subject': f's{i}', 'date': 'd'}
                 for i in range(40)}
    import main
    monkeypatch.setattr(
        main, '_build_gmail_client_from_creds',
        lambda creds: _FakeGmailClient(big_store))
    body = json.loads(client.get(
        f'/admin/deep-rescan?key={admin_key}&user=jen.k.himmel@gmail.com'
        f'&sender=horacemann.org').data)
    assert body['total_matched'] == web_server.DEEP_RESCAN_MAX_MESSAGES == 25
