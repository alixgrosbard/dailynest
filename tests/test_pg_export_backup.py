"""After the cutover the nightly off-site backup copies Postgres.

Before this, `backup_service.run_backup` refused with "the SQLite-file backup
does not apply" once DATABASE_BACKEND=postgres, so the first night on
Postgres would have been the first night with no off-site copy. Now Postgres
is exported into a SQLite file with the app's own schema (`pg_export.py`)
and goes through the same gzip, encryption, upload and restore drill.
"""

import datetime as dt
import decimal
import gzip
import sqlite3
import uuid
from urllib.parse import urlsplit, urlunsplit

import pytest

import backup_service as bk
import pg_export

try:
    import psycopg2
except ImportError:  # pragma: no cover
    psycopg2 = None

import os

_BASE = os.environ.get('PG_TEST_URL') or os.environ.get('PG_SUITE_URL') or ''


def _admin_url():
    return _BASE


def _reachable():
    if psycopg2 is None or not _BASE:
        return False
    try:
        psycopg2.connect(_BASE, connect_timeout=3).close()
        return True
    except Exception:  # noqa: BLE001
        return False


pytestmark = pytest.mark.skipif(not _reachable(),
                                reason='no test Postgres (PG_TEST_URL)')


@pytest.fixture
def pg_dsn():
    name = 'dn_export_%s' % uuid.uuid4().hex[:8]
    admin = psycopg2.connect(_admin_url())
    admin.autocommit = True
    admin.cursor().execute('CREATE DATABASE %s' % name)
    admin.close()
    parts = urlsplit(_BASE)
    dsn = urlunsplit(parts._replace(path='/' + name))
    conn = psycopg2.connect(dsn)
    cur = conn.cursor()
    cur.execute("""CREATE TABLE users (
        id TEXT PRIMARY KEY, google_id TEXT, email TEXT, created_at TIMESTAMP,
        onboarding_complete BOOLEAN, digest_time TEXT)""")
    cur.execute("""CREATE TABLE only_in_postgres (
        id SERIAL PRIMARY KEY, amount NUMERIC(10,2), payload JSONB,
        stamped TIMESTAMPTZ, day DATE, blob BYTEA)""")
    cur.execute("CREATE TABLE alembic_version (version_num TEXT)")
    cur.execute("INSERT INTO alembic_version VALUES ('0060')")
    cur.execute("INSERT INTO users VALUES "
                "('u1','g1','a@x.com','2026-09-30 12:34:56',true,'07:00'),"
                "('u2','g2','b@x.com',NULL,false,NULL)")
    cur.execute(
        "INSERT INTO only_in_postgres (amount, payload, stamped, day, blob) "
        "VALUES (12.50, '{\"k\": [1, 2]}', '2026-10-01 03:00:00+00', "
        "'2026-10-01', '\\x0102')")
    for i in range(25):
        cur.execute("INSERT INTO users (id, google_id, email) "
                    "VALUES (%s, %s, %s)",
                    ('b%d' % i, 'gb%d' % i, 'b%d@x.com' % i))
    conn.commit()
    conn.close()
    yield dsn
    admin = psycopg2.connect(_admin_url())
    admin.autocommit = True
    admin.cursor().execute('DROP DATABASE IF EXISTS %s WITH (FORCE)' % name)
    admin.close()


def test_export_copies_every_row_in_sqlite_shape(pg_dsn, tmp_path):
    dst = str(tmp_path / 'snap.db')
    out = pg_export.export_to_sqlite(dst, dsn=pg_dsn, batch_rows=10)
    assert out['per_table']['users'] == 27
    assert out['per_table']['only_in_postgres'] == 1
    assert 'alembic_version' not in out['per_table']

    conn = sqlite3.connect(dst)
    try:
        assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        u1 = conn.execute(
            "SELECT email, created_at, onboarding_complete, digest_time "
            "FROM users WHERE id='u1'").fetchone()
        assert u1 == ('a@x.com', '2026-09-30 12:34:56', 1, '07:00')
        assert conn.execute(
            "SELECT onboarding_complete FROM users WHERE id='u2'"
        ).fetchone()[0] == 0
        # The app's own SQLite schema: users has its usual columns.
        cols = {r[1] for r in conn.execute('PRAGMA table_info(users)')}
        assert {'household_id', 'timezone'} <= cols
        # The seeded rows _init_db writes are gone; only Postgres's remain.
        assert conn.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 27
        row = conn.execute(
            'SELECT amount, payload, stamped, day, blob '
            'FROM only_in_postgres').fetchone()
        assert row[0] == 12.5
        assert row[1] == '{"k": [1, 2]}'
        assert row[2] == '2026-10-01 03:00:00'
        assert row[3] == '2026-10-01'
        assert row[4] == b'\x01\x02'
    finally:
        conn.close()


def test_a_constraint_drift_never_drops_rows(pg_dsn, tmp_path):
    conn = psycopg2.connect(pg_dsn)
    conn.cursor().execute(
        "INSERT INTO users (id, google_id, email) VALUES ('nog', NULL, 'n@x')")
    conn.commit()
    conn.close()
    dst = str(tmp_path / 'snap.db')
    out = pg_export.export_to_sqlite(dst, dsn=pg_dsn, batch_rows=10)
    assert out['untyped_tables'] == ['users']
    assert out['per_table']['users'] == 28
    c = sqlite3.connect(dst)
    assert c.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 28
    c.close()


def test_export_never_overwrites_a_file(pg_dsn, tmp_path):
    dst = tmp_path / 'full.db'
    dst.write_bytes(b'something')
    with pytest.raises(RuntimeError):
        pg_export.export_to_sqlite(str(dst), dsn=pg_dsn)
    assert dst.read_bytes() == b'something'


def test_nightly_backup_on_postgres_uploads_a_restorable_copy(
        pg_dsn, tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    store = {}

    class _Body:
        def __init__(self, b):
            self._b = b

        def read(self):
            return self._b

    class _S3:
        def put_object(self, Bucket=None, Key=None, Body=None):
            store[Key] = Body

        def head_object(self, Bucket=None, Key=None):
            return {'ContentLength': len(store[Key])}

        def get_object(self, Bucket=None, Key=None):
            return {'Body': _Body(store[Key])}

        def get_paginator(self, name):
            class _P:
                def paginate(self, **k):
                    yield {'Contents': [{'Key': x} for x in store]}
            return _P()

        def delete_object(self, Bucket=None, Key=None):
            store.pop(Key, None)

    key = Fernet.generate_key().decode()
    monkeypatch.setenv('BACKUP_ENCRYPTION_KEY', key)
    for k, v in (('R2_ENDPOINT_URL', 'https://r2'), ('R2_BUCKET', 'b'),
                 ('R2_ACCESS_KEY_ID', 'a'), ('R2_SECRET_ACCESS_KEY', 's')):
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(bk, '_s3_client', lambda: _S3())
    monkeypatch.setenv('DATABASE_BACKEND', 'postgres')
    monkeypatch.setenv('DATABASE_URL', pg_dsn)
    # The SQLite path must never be read on Postgres.
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'absent' / 'x.db'))

    summary = bk.run_backup()
    assert summary['ok'] is True, summary
    assert summary['source'] == 'postgres'
    assert summary['rows'] == 28

    plain = gzip.decompress(Fernet(key.encode()).decrypt(store[summary['key']]))
    assert plain[:16] == b'SQLite format 3\x00'

    drill = bk.run_restore_drill(summary['key'])
    assert drill['ok'] is True, drill
    assert drill['users_count'] == 27


def test_values_convert_like_sqlite_would_store_them():
    v = pg_export._sqlite_value
    assert v(True) == 1 and v(False) == 0
    assert v(decimal.Decimal('1.5')) == 1.5
    assert v(dt.datetime(2026, 1, 2, 3, 4, 5)) == '2026-01-02 03:04:05'
    aware = dt.datetime(2026, 1, 2, 3, 4, 5,
                        tzinfo=dt.timezone(dt.timedelta(hours=-4)))
    assert v(aware) == '2026-01-02 07:04:05'
    assert v({'a': 1}) == '{"a": 1}'
    assert v(memoryview(b'x')) == b'x'
