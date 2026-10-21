"""Tests for backup_service — the off-site encrypted DB backup (DARK).

No network. The R2/boto3 layer is replaced by an in-memory fake S3 client
injected via monkeypatch on backup_service._s3_client, so boto3 need not be
installed to run these.
"""

import gzip
import os
import sqlite3
import tempfile
from datetime import date, datetime, timezone

import pytest

import backup_service as bk


# --------------------------------------------------------------------------
# Fake S3 (R2) — in-memory, mirrors just the boto3 surface run_backup uses.
# --------------------------------------------------------------------------

class _FakePaginator:
    def __init__(self, store):
        self._store = store

    def paginate(self, Bucket=None, Prefix='', **kwargs):
        contents = [{'Key': k} for k in sorted(self._store)
                    if k.startswith(Prefix)]
        yield {'Contents': contents}


class FakeS3:
    def __init__(self):
        self.store = {}          # key -> bytes
        self.deleted = []

    def put_object(self, Bucket=None, Key=None, Body=None):
        self.store[Key] = Body if isinstance(Body, bytes) else bytes(Body)
        return {}

    def head_object(self, Bucket=None, Key=None):
        if Key not in self.store:
            raise KeyError(Key)
        return {'ContentLength': len(self.store[Key])}

    def list_objects_v2(self, Bucket=None, Prefix='', MaxKeys=1000, **kwargs):
        keys = [k for k in sorted(self.store) if k.startswith(Prefix)]
        return {'Contents': [{'Key': k} for k in keys[:MaxKeys]]}

    def get_paginator(self, name):
        return _FakePaginator(self.store)

    def delete_object(self, Bucket=None, Key=None):
        self.store.pop(Key, None)
        self.deleted.append(Key)
        return {}


@pytest.fixture
def r2(monkeypatch):
    """A configured, connected fake R2 + all required env set."""
    fake = FakeS3()
    from cryptography.fernet import Fernet
    monkeypatch.setenv('BACKUP_ENCRYPTION_KEY', Fernet.generate_key().decode())
    monkeypatch.setenv('R2_ENDPOINT_URL', 'https://acct.r2.cloudflarestorage.com')
    monkeypatch.setenv('R2_BUCKET', 'dailynest-backups')
    monkeypatch.setenv('R2_ACCESS_KEY_ID', 'ak')
    monkeypatch.setenv('R2_SECRET_ACCESS_KEY', 'sk')
    monkeypatch.setattr(bk, '_s3_client', lambda: fake)
    return fake


def _make_db(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE users (id TEXT, email TEXT)")
    conn.executemany("INSERT INTO users VALUES (?, ?)",
                     [('u1', 'a@x.com'), ('u2', 'b@x.com')])
    conn.commit()
    conn.close()


# --------------------------------------------------------------------------
# Snapshot produces a valid, queryable sqlite file.
# --------------------------------------------------------------------------

def test_snapshot_produces_valid_sqlite(tmp_path):
    src = str(tmp_path / 'live.db')
    dst = str(tmp_path / 'snap.db')
    _make_db(src)
    bk._snapshot(src, dst)

    conn = sqlite3.connect(dst)
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == 'ok'
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 2
    conn.close()


# --------------------------------------------------------------------------
# Encrypt/decrypt round-trip restores identical bytes.
# --------------------------------------------------------------------------

def test_encrypt_decrypt_roundtrip(tmp_path):
    from cryptography.fernet import Fernet
    key = Fernet.generate_key().decode()

    plain = str(tmp_path / 'blob.gz')
    payload = b'\x1f\x8b' + os.urandom(4096)   # arbitrary gzip-ish bytes
    with open(plain, 'wb') as f:
        f.write(payload)

    enc = str(tmp_path / 'blob.gz.enc')
    bk._encrypt_file(plain, enc, key)

    with open(enc, 'rb') as f:
        token = f.read()
    assert token != payload                    # actually encrypted
    restored = Fernet(key.encode()).decrypt(token)
    assert restored == payload


@pytest.mark.sqlite_only("backs up the SQLite database file; on Postgres the backup path is a different job (pg_dump) and short-circuits")
def test_gzip_then_encrypt_then_reverse_matches_snapshot(tmp_path, r2):
    """End-to-end of the transform chain WITHOUT the network: the object we
    upload must, once decrypted + gunzipped, be a byte-identical sqlite file
    that still queries. This is the restore drill in miniature."""
    src = str(tmp_path / 'live.db')
    _make_db(src)
    orig = os.environ.get('DATABASE_PATH')
    os.environ['DATABASE_PATH'] = src
    try:
        summary = bk.run_backup()
    finally:
        if orig is None:
            os.environ.pop('DATABASE_PATH', None)
        else:
            os.environ['DATABASE_PATH'] = orig

    assert summary['ok'] is True, summary
    key = summary['key']
    token = r2.store[key]

    from cryptography.fernet import Fernet
    fkey = os.environ['BACKUP_ENCRYPTION_KEY']
    gz = Fernet(fkey.encode()).decrypt(token)
    raw = gzip.decompress(gz)

    out = str(tmp_path / 'restored.db')
    with open(out, 'wb') as f:
        f.write(raw)
    conn = sqlite3.connect(out)
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == 'ok'
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 2
    conn.close()


@pytest.mark.sqlite_only("backs up the SQLite database file; on Postgres the backup path is a different job (pg_dump) and short-circuits")
def test_sqlite_backup_stages_all_files_in_temp_dir_and_cleans_up(
        tmp_path, r2, monkeypatch):
    """Keep the live disk clear by staging and cleaning every backup file
    outside the SQLite database directory, while preserving a restorable copy."""
    source_dir = tmp_path / 'persistent'
    staging_dir = tmp_path / 'temporary'
    source_dir.mkdir()
    staging_dir.mkdir()
    src = str(source_dir / 'live.db')
    _make_db(src)
    monkeypatch.setenv('DATABASE_PATH', src)
    monkeypatch.setattr(tempfile, 'tempdir', str(staging_dir))

    created_dirs = []
    real_mkstemp = tempfile.mkstemp

    def record_mkstemp_dir(*args, **kwargs):
        created_dirs.append(kwargs.get('dir'))
        return real_mkstemp(*args, **kwargs)

    monkeypatch.setattr(tempfile, 'mkstemp', record_mkstemp_dir)
    summary = bk.run_backup()

    assert summary['ok'] is True, summary
    assert len(created_dirs) == 3
    assert {os.path.abspath(path) for path in created_dirs} == {
        str(staging_dir.resolve())
    }
    assert sorted(path.name for path in source_dir.iterdir()) == ['live.db']
    assert list(staging_dir.iterdir()) == []

    from cryptography.fernet import Fernet
    token = r2.store[summary['key']]
    gz = Fernet(os.environ['BACKUP_ENCRYPTION_KEY'].encode()).decrypt(token)
    restored = str(tmp_path / 'restored.db')
    with open(restored, 'wb') as f:
        f.write(gzip.decompress(gz))
    conn = sqlite3.connect(restored)
    assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    assert conn.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 2
    conn.close()


# --------------------------------------------------------------------------
# Retention filter picks the right keys.
# --------------------------------------------------------------------------

def test_retention_victims_by_date():
    today = date(2026, 7, 15)
    keys = [
        'dailynest/dailynest-2026-07-15.db.gz.enc',   # today — keep
        'dailynest/dailynest-2026-07-01.db.gz.enc',   # 14 days — keep
        'dailynest/dailynest-2026-06-15.db.gz.enc',   # 30 days — keep (== cutoff)
        'dailynest/dailynest-2026-06-14.db.gz.enc',   # 31 days — DELETE
        'dailynest/dailynest-2026-05-01.db.gz.enc',   # old — DELETE
        'dailynest/unrelated-object.txt',             # not ours — never touched
        'dailynest/dailynest-garbage.db.gz.enc',      # unparseable — skipped
    ]
    victims = bk._retention_victims(keys, today)
    assert set(victims) == {
        'dailynest/dailynest-2026-06-14.db.gz.enc',
        'dailynest/dailynest-2026-05-01.db.gz.enc',
    }


def test_key_date_parsing():
    assert bk._key_date('dailynest/dailynest-2026-07-15.db.gz.enc') == \
        date(2026, 7, 15)
    assert bk._key_date('dailynest/other.txt') is None
    assert bk._key_date('dailynest/dailynest-nope.db.gz.enc') is None


@pytest.mark.sqlite_only("backs up the SQLite database file; on Postgres the backup path is a different job (pg_dump) and short-circuits")
def test_run_backup_applies_retention(tmp_path, r2, monkeypatch):
    src = str(tmp_path / 'live.db')
    _make_db(src)
    monkeypatch.setenv('DATABASE_PATH', src)

    # Seed an ancient object that retention must delete.
    r2.store['dailynest/dailynest-2020-01-01.db.gz.enc'] = b'old'

    summary = bk.run_backup()
    assert summary['ok'] is True, summary
    assert 'dailynest/dailynest-2020-01-01.db.gz.enc' in summary['deleted_old']
    assert 'dailynest/dailynest-2020-01-01.db.gz.enc' not in r2.store


# --------------------------------------------------------------------------
# Config gating: missing env is reported, not raised.
# --------------------------------------------------------------------------

@pytest.mark.sqlite_only("backs up the SQLite database file; on Postgres the backup path is a different job (pg_dump) and short-circuits")
def test_missing_config_short_circuits(tmp_path, monkeypatch):
    for v in ('BACKUP_ENCRYPTION_KEY', 'R2_ENDPOINT_URL', 'R2_BUCKET',
              'R2_ACCESS_KEY_ID', 'R2_SECRET_ACCESS_KEY'):
        monkeypatch.delenv(v, raising=False)
    summary = bk.run_backup()
    assert summary['ok'] is False
    assert 'missing config' in summary['error']
    assert 'R2_BUCKET' in summary['error']


def test_backup_enabled_flag(monkeypatch):
    monkeypatch.delenv('BACKUP_ENABLED', raising=False)
    assert bk.backup_enabled() is False
    monkeypatch.setenv('BACKUP_ENABLED', 'on')
    assert bk.backup_enabled() is True
    monkeypatch.setenv('BACKUP_ENABLED', 'false')
    assert bk.backup_enabled() is False


# --------------------------------------------------------------------------
# Disabled flag => the scheduler wrapper does not invoke run_backup.
# Mirrors the _db_backup_tick body in web_server._start_scheduler.
# --------------------------------------------------------------------------

def test_scheduler_wrapper_skips_when_disabled(monkeypatch):
    monkeypatch.delenv('BACKUP_ENABLED', raising=False)
    called = {'n': 0}
    monkeypatch.setattr(bk, 'run_backup',
                        lambda: called.__setitem__('n', called['n'] + 1))

    def tick():
        if not bk.backup_enabled():
            return
        bk.run_backup()

    tick()
    assert called['n'] == 0

    monkeypatch.setenv('BACKUP_ENABLED', '1')
    tick()
    assert called['n'] == 1


# --------------------------------------------------------------------------
# Event recording + read-back.
# --------------------------------------------------------------------------

def test_record_and_read_backup_events(temp_db):
    ok = {'ok': True, 'key': 'dailynest/dailynest-2026-07-15.db.gz.enc',
          'bytes': 4096, 'duration_s': 0.4, 'deleted_old': [], 'error': None}
    bk.record_backup_event(temp_db, ok)
    fail = {'ok': False, 'key': 'x', 'bytes': 0, 'duration_s': 0.1,
            'deleted_old': [], 'error': 'boom'}
    bk.record_backup_event(temp_db, fail)

    latest = bk.latest_backup_event(temp_db)
    assert latest is not None
    assert latest['severity'] == 'error'
    assert latest['summary']['error'] == 'boom'

    events = bk.recent_backup_events(temp_db, limit=10)
    assert len(events) == 2
    severities = {e['severity'] for e in events}
    assert severities == {'info', 'error'}


# --------------------------------------------------------------------------
# Admin endpoint — auth + dry-run shape (no network, no execute).
# --------------------------------------------------------------------------

def test_admin_backup_run_requires_key(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'secret')
    r = client.get('/admin/backup/run')
    assert r.status_code == 404
    r = client.get('/admin/backup/run?key=wrong')
    assert r.status_code == 404


def test_admin_backup_run_dry_run_shape(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'secret')
    # Config incomplete => connectivity skipped, no boto3 import attempted.
    for v in ('R2_ENDPOINT_URL', 'R2_BUCKET', 'R2_ACCESS_KEY_ID',
              'R2_SECRET_ACCESS_KEY', 'BACKUP_ENCRYPTION_KEY'):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.delenv('BACKUP_ENABLED', raising=False)

    r = client.get('/admin/backup/run?key=secret')
    assert r.status_code == 200
    data = r.get_json()
    assert data['mode'] == 'dry_run'
    assert data['backup_enabled'] is False
    assert data['config_complete'] is False
    assert 'R2_BUCKET' in data['missing_config']
    assert data['connectivity'] == 'skipped (config incomplete)'
    assert data['would_key'].startswith('dailynest/dailynest-')


def test_admin_backup_run_dry_run_probes_connectivity(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'secret')
    from cryptography.fernet import Fernet
    monkeypatch.setenv('BACKUP_ENCRYPTION_KEY', Fernet.generate_key().decode())
    monkeypatch.setenv('R2_ENDPOINT_URL', 'https://x.r2.cloudflarestorage.com')
    monkeypatch.setenv('R2_BUCKET', 'b')
    monkeypatch.setenv('R2_ACCESS_KEY_ID', 'ak')
    monkeypatch.setenv('R2_SECRET_ACCESS_KEY', 'sk')
    fake = FakeS3()
    fake.store['dailynest/dailynest-2026-07-14.db.gz.enc'] = b'x'
    monkeypatch.setattr(bk, '_s3_client', lambda: fake)

    r = client.get('/admin/backup/run?key=secret')
    assert r.status_code == 200
    data = r.get_json()
    assert data['config_complete'] is True
    assert data['connectivity'] == 'ok'
    assert 'dailynest/dailynest-2026-07-14.db.gz.enc' in \
        data['existing_backup_sample']


def test_admin_backup_status_shape(client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'secret')
    bk.record_backup_event(temp_db, {'ok': True, 'key': 'k', 'bytes': 10,
                                     'duration_s': 0.2, 'deleted_old': [],
                                     'error': None})
    r = client.get('/admin/backup/status?key=secret')
    assert r.status_code == 200
    data = r.get_json()
    assert data['count'] == 1
    assert data['events'][0]['severity'] == 'info'


def test_admin_backup_status_requires_key(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'secret')
    assert client.get('/admin/backup/status').status_code == 404


# --------------------------------------------------------------------------
# Morning report backup line.
# --------------------------------------------------------------------------

def test_morning_report_backup_line_silent_when_off(temp_db, monkeypatch):
    monkeypatch.delenv('BACKUP_ENABLED', raising=False)
    from morning_report import backup_health_lines
    assert backup_health_lines(temp_db) == []


def test_morning_report_backup_line_healthy(temp_db, monkeypatch):
    monkeypatch.setenv('BACKUP_ENABLED', '1')
    now = datetime(2026, 7, 15, 10, 0, 0)
    # A success logged ~2h ago.
    with temp_db._connection() as conn:
        conn.execute(
            "INSERT INTO digest_quality_events (kind, detail, severity, "
            "created_at) VALUES ('db_backup', ?, 'info', ?)",
            ('{"ok": true, "bytes": 2097152}', '2026-07-15 08:00:00'))
    from morning_report import backup_health_lines
    lines = backup_health_lines(temp_db, now=now)
    assert lines[0] == 'BACKUP'
    assert 'Healthy' in lines[1]
    assert '2.0 MB' in lines[1]


def test_morning_report_backup_line_stale_alarms(temp_db, monkeypatch):
    monkeypatch.setenv('BACKUP_ENABLED', '1')
    now = datetime(2026, 7, 15, 10, 0, 0)
    with temp_db._connection() as conn:
        conn.execute(
            "INSERT INTO digest_quality_events (kind, detail, severity, "
            "created_at) VALUES ('db_backup', ?, 'info', ?)",
            ('{"ok": true, "bytes": 100}', '2026-07-13 08:00:00'))  # >26h
    from morning_report import backup_health_lines
    lines = backup_health_lines(temp_db, now=now)
    assert 'BACKUP MISSING/FAILED' in lines[1]


def test_morning_report_backup_line_no_success_alarms(temp_db, monkeypatch):
    monkeypatch.setenv('BACKUP_ENABLED', '1')
    with temp_db._connection() as conn:
        conn.execute(
            "INSERT INTO digest_quality_events (kind, detail, severity) "
            "VALUES ('db_backup', ?, 'error')",
            ('{"ok": false, "error": "boom"}',))
    from morning_report import backup_health_lines
    lines = backup_health_lines(temp_db)
    assert 'BACKUP MISSING/FAILED' in lines[1]


def test_restore_drill_round_trip(tmp_path, monkeypatch):
    """End-to-end drill against a fake in-memory R2: a real sqlite file is
    snapshotted, gzipped, Fernet-encrypted, 'uploaded', then run_restore_drill
    must download, decrypt, gunzip, and verify integrity + a users count."""
    import gzip
    import sqlite3
    from cryptography.fernet import Fernet
    import backup_service as bk

    # A tiny real database with a users table.
    src = tmp_path / 'seed.db'
    conn = sqlite3.connect(str(src))
    conn.execute('CREATE TABLE users (id TEXT)')
    conn.executemany('INSERT INTO users VALUES (?)', [('u1',), ('u2',)])
    conn.commit(); conn.close()

    key = Fernet.generate_key()
    monkeypatch.setenv('BACKUP_ENCRYPTION_KEY', key.decode())
    monkeypatch.setenv('R2_ENDPOINT_URL', 'https://example.r2')
    monkeypatch.setenv('R2_BUCKET', 'b')
    monkeypatch.setenv('R2_ACCESS_KEY_ID', 'a')
    monkeypatch.setenv('R2_SECRET_ACCESS_KEY', 's')

    enc = Fernet(key).encrypt(gzip.compress(src.read_bytes()))

    class _Body:
        def __init__(self, b): self._b = b
        def read(self): return self._b

    class _FakeS3:
        def head_object(self, Bucket, Key): return {'ContentLength': len(enc)}
        def get_object(self, Bucket, Key): return {'Body': _Body(enc)}
        def list_objects_v2(self, Bucket, Prefix):
            return {'Contents': [{'Key': bk.KEY_PREFIX + 'dailynest-2026-07-18.db.gz.enc'}]}

    monkeypatch.setattr(bk, '_s3_client', lambda: _FakeS3())
    out = bk.run_restore_drill()
    assert out['ok'] is True, out
    assert out['integrity'] == 'ok'
    assert out['users_count'] == 2
    assert out['restored_bytes'] > 0


def test_restore_drill_wrong_key_fails_closed(tmp_path, monkeypatch):
    import gzip
    import sqlite3
    from cryptography.fernet import Fernet
    import backup_service as bk
    src = tmp_path / 'seed.db'
    c = sqlite3.connect(str(src)); c.execute('CREATE TABLE users (id TEXT)')
    c.commit(); c.close()
    enc = Fernet(Fernet.generate_key()).encrypt(gzip.compress(src.read_bytes()))
    monkeypatch.setenv('BACKUP_ENCRYPTION_KEY', Fernet.generate_key().decode())
    for k, v in (('R2_ENDPOINT_URL', 'https://x'), ('R2_BUCKET', 'b'),
                 ('R2_ACCESS_KEY_ID', 'a'), ('R2_SECRET_ACCESS_KEY', 's')):
        monkeypatch.setenv(k, v)

    class _Body:
        def __init__(self, b): self._b = b
        def read(self): return self._b

    class _FakeS3:
        def head_object(self, Bucket, Key): return {'ContentLength': len(enc)}
        def get_object(self, Bucket, Key): return {'Body': _Body(enc)}

    monkeypatch.setattr(bk, '_s3_client', lambda: _FakeS3())
    out = bk.run_restore_drill(key='dailynest/x.db.gz.enc')
    assert out['ok'] is False
    assert out['error']
