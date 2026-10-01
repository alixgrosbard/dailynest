"""The backend switch and the SQLite-style compatibility connection
(docs/postgres/CUTOVER_PLAN.md items 2 and 3).

Parts that need no server (the env switch, SQL placeholder rewriting, row
access, the wrapper against a stub cursor) always run. Parts that need a real
Postgres are skipped cleanly when none is reachable, same pattern as
tests/test_database_dual.py:

    PG_TEST_URL=postgresql://postgres@localhost:55432/dailynest_test \
        python -m pytest tests/test_db_backend_switch.py -v
"""

import os
import pickle
import sqlite3
import uuid

import pytest

import db_backend
import pg_compat
from database import Database

try:
    import psycopg2
except ImportError:  # pragma: no cover
    psycopg2 = None

PG_TEST_DSN = os.environ.get("PG_TEST_URL") or os.environ.get("DATABASE_URL")


def _pg_reachable():
    if psycopg2 is None or not PG_TEST_DSN:
        return False
    try:
        psycopg2.connect(PG_TEST_DSN).close()
        return True
    except Exception:  # noqa: BLE001
        return False


_PG_AVAILABLE = _pg_reachable()
needs_pg = pytest.mark.skipif(
    not _PG_AVAILABLE,
    reason="no test Postgres reachable: set PG_TEST_URL (see this file's docstring)")


@pytest.fixture(autouse=True)
def _clean_backend_env(monkeypatch):
    monkeypatch.delenv('DATABASE_BACKEND', raising=False)
    monkeypatch.delenv('DATABASE_URL', raising=False)


# ----------------------------------------------------------------- the switch

def test_default_is_sqlite_and_unchanged(tmp_path):
    assert db_backend.backend() == 'sqlite'
    assert not db_backend.is_postgres()
    path = tmp_path / 'x.db'
    db = Database(db_path=str(path))
    assert type(db) is Database
    assert isinstance(db, Database)
    assert db.db_path == path and path.exists()
    uid = db.create_user('a@example.com', 'g1', 'A')
    assert db.get_user(uid)['email'] == 'a@example.com'


@pytest.mark.parametrize('value', ['', '  ', 'sqlite', 'SQLite', ' sqlite '])
def test_sqlite_spellings_are_sqlite(monkeypatch, tmp_path, value):
    monkeypatch.setenv('DATABASE_BACKEND', value)
    assert db_backend.backend() == 'sqlite'
    assert type(Database(db_path=str(tmp_path / 'x.db'))) is Database


@pytest.mark.parametrize('value', ['mysql', 'postgresql', 'pg', '1', 'true', 'sqlite3'])
def test_unknown_value_fails_loudly(monkeypatch, tmp_path, value):
    monkeypatch.setenv('DATABASE_BACKEND', value)
    with pytest.raises(ValueError, match='DATABASE_BACKEND'):
        db_backend.backend()
    with pytest.raises(ValueError, match='DATABASE_BACKEND'):
        Database(db_path=str(tmp_path / 'x.db'))
    assert not (tmp_path / 'x.db').exists()


def test_postgres_without_a_dsn_fails_loudly(monkeypatch, tmp_path):
    monkeypatch.setenv('DATABASE_BACKEND', 'postgres')
    assert db_backend.is_postgres()
    with pytest.raises(ValueError, match='DATABASE_URL'):
        Database(db_path=str(tmp_path / 'x.db'))
    assert not (tmp_path / 'x.db').exists()


@needs_pg
def test_postgres_returns_the_postgres_backend_and_skips_sqlite(monkeypatch, tmp_path):
    from database_pg import PostgresDatabase
    monkeypatch.setenv('DATABASE_BACKEND', 'postgres')
    monkeypatch.setenv('DATABASE_URL', PG_TEST_DSN)
    path = tmp_path / 'never.db'
    db = Database(db_path=str(path))
    assert type(db) is PostgresDatabase
    # PostgresDatabase is not a subclass of Database: isinstance changes meaning.
    assert not isinstance(db, Database)
    assert not path.exists()           # no SQLite file was opened
    assert db.dsn == PG_TEST_DSN


@needs_pg
@pytest.mark.sqlite_only("asserts which engine Database() builds from DATABASE_BACKEND; the Postgres suite forces every Database() onto Postgres")
def test_backend_is_read_at_construction_time(monkeypatch, tmp_path):
    from database_pg import PostgresDatabase
    monkeypatch.setenv('DATABASE_URL', PG_TEST_DSN)
    monkeypatch.setenv('DATABASE_BACKEND', 'postgres')
    assert type(Database()) is PostgresDatabase
    monkeypatch.delenv('DATABASE_BACKEND')
    assert type(Database(db_path=str(tmp_path / 'a.db'))) is Database
    monkeypatch.setenv('DATABASE_BACKEND', 'sqlite')
    assert type(Database(db_path=str(tmp_path / 'b.db'))) is Database


@needs_pg
def test_a_subclass_of_database_stays_sqlite(monkeypatch, tmp_path):
    monkeypatch.setenv('DATABASE_BACKEND', 'postgres')
    monkeypatch.setenv('DATABASE_URL', PG_TEST_DSN)

    class Sub(Database):
        pass

    sub = Sub(db_path=str(tmp_path / 's.db'))
    assert isinstance(sub, Database) and (tmp_path / 's.db').exists()


@needs_pg
def test_the_postgres_backend_does_not_recurse_into_the_switch(monkeypatch):
    """database_pg imports Database for class constants; constructing the
    Postgres backend (and calling a method) must not re-enter Database()."""
    from database_pg import PostgresDatabase
    monkeypatch.setenv('DATABASE_BACKEND', 'postgres')
    monkeypatch.setenv('DATABASE_URL', PG_TEST_DSN)
    db = Database()
    assert isinstance(db, PostgresDatabase)
    assert db.get_user('no-such-user') is None


# ------------------------------------------------- SQL rewriting (no server)

@pytest.mark.parametrize('sql,params,expected_sql', [
    ('SELECT * FROM t WHERE a = ? AND b = ?', (1, 2),
     'SELECT * FROM t WHERE a = %s AND b = %s'),
    # a '?' inside a string literal is data, not a placeholder
    ("SELECT * FROM t WHERE note = 'why?' AND a = ?", (1,),
     "SELECT * FROM t WHERE note = 'why?' AND a = %s"),
    ('SELECT * FROM t WHERE "weird?col" = ?', (1,),
     'SELECT * FROM t WHERE "weird?col" = %s'),
    ("SELECT 'it''s ?' , ?", (1,), "SELECT 'it''s ?' , %s"),
    # literal % must be escaped once parameters are bound
    ("SELECT * FROM t WHERE name LIKE 'a%' AND a = ?", (1,),
     "SELECT * FROM t WHERE name LIKE 'a%%' AND a = %s"),
    # comments and dollar-quoted bodies
    ('SELECT ? -- really?\n', (1,), 'SELECT %s -- really?\n'),
    ('SELECT /* ?? */ ?', (1,), 'SELECT /* ?? */ %s'),
    ("SELECT $$what?$$, ?", (1,), 'SELECT $$what?$$, %s'),
])
def test_qmark_placeholders_become_pyformat(sql, params, expected_sql):
    assert pg_compat.prepare(sql, params) == (expected_sql, params)


@pytest.mark.parametrize('sql,params', [
    # already psycopg2-style: untouched (the backends' own SQL goes through here)
    ('SELECT * FROM t WHERE a = %s', (1,)),
    ("SELECT * FROM t WHERE a = %s AND name LIKE '%%x'", (1,)),
    # a jsonb ? operator beside %s is not a placeholder
    ("SELECT data ? 'k' FROM t WHERE a = %s", (1,)),
    ('SELECT * FROM t WHERE a = %(a)s', {'a': 1}),
    # no '?' at all
    ('SELECT * FROM t WHERE a = 1', (1,)),
])
def test_psycopg2_style_sql_is_left_alone(sql, params):
    assert pg_compat.prepare(sql, params) == (sql, params)


@pytest.mark.parametrize('params', [(), [], None])
def test_no_parameters_sends_the_statement_as_is(params):
    sql = "SELECT * FROM t WHERE name LIKE 'a%' AND x = 'q?'"
    assert pg_compat.prepare(sql, params) == (sql, None)
    assert pg_compat.prepare(sql) == (sql, None)


class _StubCursor:
    description = (('id',), ('name',))

    def __init__(self, rows):
        self.rows, self.calls, self.rowcount, self.closed = rows, [], 7, False

    def execute(self, *a):
        self.calls.append(('execute',) + a)

    def executemany(self, *a):
        self.calls.append(('executemany',) + a)

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchall(self):
        out, self.rows = self.rows, []
        return out

    def fetchmany(self, n=1):
        out, self.rows = self.rows[:n], self.rows[n:]
        return out

    def __iter__(self):
        return iter(self.fetchall())

    def close(self):
        self.closed = True


class _StubConn:
    def __init__(self, rows=()):
        self.cur = _StubCursor(list(rows))
        self.autocommit = False
        self.commits = 0

    def cursor(self, *a, **kw):
        self.cur.cursor_args = (a, kw)
        return self.cur

    def commit(self):
        self.commits += 1


def test_wrapper_translates_and_returns_the_cursor():
    stub = _StubConn([(1, 'a')])
    conn = pg_compat.CompatConnection(stub)
    cur = conn.execute('SELECT id, name FROM t WHERE id = ?', (1,))
    assert stub.cur.calls == [('execute', 'SELECT id, name FROM t WHERE id = %s', (1,))]
    assert isinstance(cur, pg_compat.CompatCursor)
    assert cur.rowcount == 7                     # proxied attribute
    row = cur.fetchone()
    assert row['id'] == 1 and row[1] == 'a' and row['NAME'] == 'a'
    assert cur.fetchone() is None
    conn.execute('DELETE FROM t')                # no params: no params passed
    assert stub.cur.calls[-1] == ('execute', 'DELETE FROM t')


def test_wrapper_executemany_and_proxying():
    stub = _StubConn()
    conn = pg_compat.CompatConnection(stub)
    conn.executemany('INSERT INTO t VALUES (?, ?)', [(1, 'a'), (2, 'b')])
    assert stub.cur.calls == [
        ('executemany', 'INSERT INTO t VALUES (%s, %s)', [(1, 'a'), (2, 'b')])]
    conn.executemany('INSERT INTO t VALUES (?, ?)', [])      # empty is harmless
    conn.row_factory = sqlite3.Row                           # ignored, no error
    conn.autocommit = True                                   # everything else proxies
    assert stub.autocommit is True
    assert not hasattr(stub, 'row_factory')
    conn.commit()
    assert stub.commits == 1
    conn.cursor(cursor_factory='X')
    assert stub.cur.cursor_args == ((), {'cursor_factory': 'X'})


def test_dict_style_rows_pass_through_untouched():
    stub = _StubConn([{'id': 1}])
    row = pg_compat.CompatConnection(stub).cursor().execute('SELECT 1').fetchone()
    assert row == {'id': 1} and type(row) is dict


def test_compat_row_behaves_like_sqlite3_row():
    row = pg_compat.CompatRow((1, 'x@e.com', None), ('id', 'email', 'note'))
    assert row['email'] == row[1] == 'x@e.com'
    assert row['EMAIL'] == 'x@e.com'
    assert row[-1] is None and row[0:2] == (1, 'x@e.com')
    assert row.keys() == ['id', 'email', 'note']
    assert dict(row) == {'id': 1, 'email': 'x@e.com', 'note': None}
    assert len(row) == 3 and list(row) == [1, 'x@e.com', None]
    a, b, c = row
    assert (a, b, c) == (1, 'x@e.com', None)
    assert row.get('nope', 'd') == 'd'
    with pytest.raises(IndexError):
        row['nope']
    assert pickle.loads(pickle.dumps(row)) == row
    assert pickle.loads(pickle.dumps(row))['email'] == 'x@e.com'
    assert row == (1, 'x@e.com', None)


# --------------------------------------- the compat connection on real Postgres

@pytest.fixture
def pgdb():
    from database_pg import PostgresDatabase
    return PostgresDatabase(dsn=PG_TEST_DSN)


@pytest.fixture
def table(pgdb):
    name = 'compat_scratch_' + uuid.uuid4().hex[:10]
    with pgdb._connection() as conn:
        conn.execute(f'CREATE TABLE {name} (id INTEGER, name TEXT, note TEXT)')
    yield name
    with pgdb._connection() as conn:
        conn.execute(f'DROP TABLE IF EXISTS {name}')


@needs_pg
def test_placeholders_and_literal_question_mark(pgdb, table):
    with pgdb._connection() as conn:
        conn.execute(f'INSERT INTO {table} (id, name, note) VALUES (?, ?, ?)',
                     (1, 'Ann', 'what?'))
        conn.execute(f"INSERT INTO {table} (id, name, note) VALUES (2, 'Bob', 'x')")
        rows = conn.execute(
            f"SELECT id FROM {table} WHERE note = 'what?' AND name = ?",
            ('Ann',)).fetchall()
        assert [r['id'] for r in rows] == [1]
        # literal % in a LIKE with bound parameters
        like = conn.execute(
            f"SELECT id FROM {table} WHERE name LIKE 'A%' AND id = ?", (1,)).fetchall()
        assert [r[0] for r in like] == [1]
        # and with no parameters at all
        assert conn.execute(
            f"SELECT count(*) AS n FROM {table} WHERE name LIKE '%o%'").fetchone()['n'] == 1


@needs_pg
def test_row_access_by_key_index_dict_and_keys(pgdb, table):
    with pgdb._connection() as conn:
        conn.execute(f'INSERT INTO {table} VALUES (?, ?, ?)', (5, 'Cy', None))
        row = conn.execute(f'SELECT id, name, note FROM {table}').fetchone()
        assert row['name'] == row[1] == 'Cy'
        assert row[0] == 5 and row['note'] is None
        assert dict(row) == {'id': 5, 'name': 'Cy', 'note': None}
        assert row.keys() == ['id', 'name', 'note']
        i, n, _ = row
        assert (i, n) == (5, 'Cy')


@needs_pg
def test_rowcount_fetchone_none_and_executemany(pgdb, table):
    with pgdb._connection() as conn:
        cur = conn.executemany(f'INSERT INTO {table} (id, name) VALUES (?, ?)',
                               [(1, 'a'), (2, 'b'), (3, 'c')])
        assert cur.rowcount == 3
        upd = conn.execute(f'UPDATE {table} SET note = ? WHERE id > ?', ('n', 1))
        assert upd.rowcount == 2
        assert conn.execute(f'SELECT * FROM {table} WHERE id = ?', (99,)).fetchone() is None
        assert conn.execute(f'DELETE FROM {table} WHERE id = ?', (1,)).rowcount == 1
        assert conn.execute(f'DELETE FROM {table} WHERE id = ?', (1,)).rowcount == 0
        cur = conn.cursor()
        cur.execute(f'SELECT id FROM {table} ORDER BY id')
        assert [r['id'] for r in cur] == [2, 3]


@needs_pg
def test_row_factory_assignment_is_harmless(pgdb, table):
    with pgdb._connection() as conn:
        conn.row_factory = sqlite3.Row
        conn.execute(f'INSERT INTO {table} (id) VALUES (?)', (1,))
        assert conn.execute(f'SELECT id FROM {table}').fetchone()['id'] == 1


@needs_pg
def test_commit_on_success_and_rollback_on_error(pgdb, table):
    with pgdb._connection() as conn:
        conn.execute(f'INSERT INTO {table} (id) VALUES (?)', (1,))
    with pgdb._connection() as conn:                  # a new block sees the commit
        assert conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0] == 1
    with pytest.raises(RuntimeError):
        with pgdb._connection() as conn:
            conn.execute(f'INSERT INTO {table} (id) VALUES (?)', (2,))
            raise RuntimeError('boom')
    with pgdb._connection() as conn:                  # rolled back
        assert conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0] == 1


@needs_pg
def test_the_backends_own_psycopg2_style_use_is_unchanged(pgdb, table):
    import psycopg2.extras
    with pgdb._connection() as conn:
        cur = conn.cursor()                                   # bare cursor
        cur.execute(f'INSERT INTO {table} (id, name) VALUES (%s, %s)', (1, 'a'))
        cur.execute(f'SELECT id, name FROM {table} WHERE id = %s', (1,))
        assert cur.fetchone()[0] == 1
        dcur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        dcur.execute(f'SELECT id, name FROM {table}')
        row = dcur.fetchone()
        assert type(row) is psycopg2.extras.RealDictRow and row['name'] == 'a'
        # a jsonb "?" operator beside %s is not rewritten
        cur.execute("SELECT '{\"k\": 1}'::jsonb ? %s", ('k',))
        assert cur.fetchone()[0] is True
        # '%' in a statement with no parameters is a literal
        cur.execute(f"SELECT count(*) FROM {table} WHERE name LIKE 'a%'")
        assert cur.fetchone()[0] == 1
        conn.rollback()
        assert conn.closed == 0                               # proxied attribute


@needs_pg
def test_a_real_backend_method_still_works_through_the_wrapper(pgdb):
    uid = pgdb.create_user(f'{uuid.uuid4().hex}@example.com', uuid.uuid4().hex, 'T')
    try:
        assert pgdb.get_user(uid)['display_name'] == 'T'
        with pgdb._connection() as conn:                      # mixed use, same db
            row = conn.execute('SELECT email FROM users WHERE id = ?', (uid,)).fetchone()
            assert row['email'].endswith('@example.com')
    finally:
        pgdb.delete_user(uid)
