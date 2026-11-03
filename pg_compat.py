"""SQLite-style connection API on top of a psycopg2 connection.

Postgres cutover item 2 (docs/postgres/CUTOVER_PLAN.md). About fifty modules
outside `database.py` / `database_pg.py` open `db._connection()` themselves
and talk to it the way sqlite3 taught them to:

    with db._connection() as conn:
        rows = conn.execute("SELECT * FROM t WHERE a = ?", (1,)).fetchall()
        rows[0]['email']; rows[0][0]; dict(rows[0]); rows[0].keys()
        conn.row_factory = sqlite3.Row
        cur = conn.cursor(); cur.execute(...); cur.fetchone(); cur.rowcount

`CompatConnection` wraps the pooled psycopg2 connection so all of that keeps
working, and it still proxies everything else (`commit`, `rollback`,
`cursor(cursor_factory=...)`, `autocommit`, ...) to the real connection, so
`database_pg.py`'s own methods behave as they did.

This is the MECHANICAL layer only. It does NOT rewrite SQLite SQL functions
(`datetime()`, `strftime`, `INSERT OR IGNORE`, `PRAGMA`, `rowid`,
`sqlite_master`, `json_extract`, ...); those are ported per call site and
tracked by tests/test_postgres_portable_sql.py. Known behavioural gaps it
cannot hide: `cursor.lastrowid` (use RETURNING), a failed statement aborts the
whole Postgres transaction (SQLite carries on), and `except sqlite3.Error`
does not catch psycopg2 errors.

Placeholder rule (the part that must not corrupt psycopg2-style SQL, because
database_pg.py's own SQL goes through this too): outside quoted strings,
quoted identifiers, comments and dollar-quoted bodies,
  * SQL that already contains `%s` / `%(name)s`, or contains no `?`, passes
    through untouched (so a jsonb `?` operator in backend SQL is never
    mangled);
  * otherwise every `?` becomes `%s` and every literal `%` (anywhere, even
    inside a string) becomes `%%`, because psycopg2 interpolates the whole
    statement once parameters are given;
  * no parameters (omitted, None, or empty) means the statement is sent as is,
    so a bare `LIKE 'a%'` keeps working.
Named `:name` parameters are not translated.

SUNSET: deleted when the last `?`-style call site outside the backends is
ported (the guard test's backlog reaches zero) or SQLite is removed.
"""

import functools

_NOARGS = object()


@functools.lru_cache(maxsize=4096)
def _rewrite(sql):
    """Return (translated_sql, n_qmarks, has_pyformat) for `sql`.

    `translated_sql` is the SQLite-style reading: `?` -> `%s`, every `%`
    -> `%%`. Quoted strings/identifiers, `--` and `/* */` comments and
    `$tag$ ... $tag$` bodies are copied through (with `%` escaped) and their
    `?` is left alone.
    """
    out = []
    n_q = 0
    pyformat = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch in ("'", '"'):
            # quoted string / identifier; a doubled quote is an escape
            j = i + 1
            while j < n:
                if sql[j] == ch:
                    if j + 1 < n and sql[j + 1] == ch:
                        j += 2
                        continue
                    break
                j += 1
            out.append(sql[i:j + 1].replace('%', '%%'))
            i = j + 1
        elif ch == '-' and sql.startswith('--', i):
            j = sql.find('\n', i)
            j = n if j == -1 else j
            out.append(sql[i:j].replace('%', '%%'))
            i = j
        elif ch == '/' and sql.startswith('/*', i):
            j = sql.find('*/', i + 2)
            j = n if j == -1 else j + 2
            out.append(sql[i:j].replace('%', '%%'))
            i = j
        elif ch == '$':
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == '_'):
                j += 1
            if j < n and sql[j] == '$' and not (i > 0 and (sql[i - 1].isalnum() or sql[i - 1] == '_')):
                tag = sql[i:j + 1]
                end = sql.find(tag, j + 1)
                end = n if end == -1 else end + len(tag)
                out.append(sql[i:end].replace('%', '%%'))
                i = end
            else:
                out.append(ch)
                i += 1
        elif ch == '?':
            n_q += 1
            out.append('%s')
            i += 1
        elif ch == '%':
            nxt = sql[i + 1] if i + 1 < n else ''
            if nxt == 's' or nxt == '(':
                pyformat = True
            out.append('%%')
            i += 1
        else:
            out.append(ch)
            i += 1
    return ''.join(out), n_q, pyformat


def prepare(sql, params=_NOARGS):
    """Return (sql, params) ready for `psycopg2` `cursor.execute`."""
    if params is _NOARGS or params is None:
        return sql, None
    if not isinstance(params, dict) and len(params) == 0:
        return sql, None
    if isinstance(params, dict):
        return sql, params
    translated, n_q, pyformat = _rewrite(sql)
    if pyformat or n_q == 0:
        return sql, params
    return translated, params


class CompatRow(tuple):
    """A result row readable like `sqlite3.Row`: `row['col']` (case
    insensitive), `row[0]`, `dict(row)`, `row.keys()`, unpacking, `len`."""

    def __new__(cls, values, keys):
        self = super().__new__(cls, values)
        self._keys = tuple(keys)
        return self

    def __reduce__(self):
        return (CompatRow, (tuple(self), self._keys))

    def keys(self):
        return list(self._keys)

    def __getitem__(self, item):
        if isinstance(item, str):
            try:
                return tuple.__getitem__(self, self._keys.index(item))
            except ValueError:
                low = item.lower()
                for idx, key in enumerate(self._keys):
                    if key.lower() == low:
                        return tuple.__getitem__(self, idx)
                raise IndexError('No item with that key') from None
        return tuple.__getitem__(self, item)

    def get(self, key, default=None):
        try:
            return self[key]
        except (IndexError, KeyError):
            return default

    def __repr__(self):
        return 'CompatRow(%r)' % (dict(zip(self._keys, tuple(self))),)


class CompatCursor:
    """Wraps a psycopg2 cursor: SQLite-style placeholders in, `CompatRow`
    out. Dict-style cursors (RealDictCursor etc.) keep their own rows."""

    def __init__(self, raw, trace=None):
        self._raw = raw
        # sqlite3 `conn.set_trace_callback(fn)` equivalent: fn(sql) is called
        # with each statement (after placeholder translation) just before it
        # runs. A one-item list so the connection can change it later.
        self._trace = trace if trace is not None else [None]

    def _emit(self, sql):
        fn = self._trace[0]
        if fn is not None:
            try:
                fn(sql)
            except Exception:
                pass

    def _wrap(self, row):
        if row is not None and type(row) is tuple:
            desc = self._raw.description
            if desc:
                return CompatRow(row, [d[0] for d in desc])
        return row

    def execute(self, sql, params=_NOARGS):
        sql, params = prepare(sql, params)
        self._emit(sql)
        if params is None:
            self._raw.execute(sql)
        else:
            self._raw.execute(sql, params)
        return self

    def executemany(self, sql, seq_of_params):
        seq = list(seq_of_params)
        if seq:
            sql, _ = prepare(sql, seq[0] if len(seq[0]) else _NOARGS)
        self._emit(sql)
        self._raw.executemany(sql, seq)
        return self

    def fetchone(self):
        return self._wrap(self._raw.fetchone())

    def fetchall(self):
        return [self._wrap(r) for r in self._raw.fetchall()]

    def fetchmany(self, *args, **kwargs):
        return [self._wrap(r) for r in self._raw.fetchmany(*args, **kwargs)]

    def __iter__(self):
        for row in self._raw:
            yield self._wrap(row)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._raw.close()
        return False

    def __getattr__(self, name):
        return getattr(self._raw, name)


class CompatConnection:
    """Wraps a psycopg2 connection with sqlite3's `execute` conveniences."""

    def __init__(self, raw):
        object.__setattr__(self, '_raw', raw)
        object.__setattr__(self, 'row_factory', None)
        object.__setattr__(self, '_trace', [None])

    def set_trace_callback(self, callback):
        """sqlite3's `set_trace_callback`: call `callback(sql)` for every
        statement run through this connection (None turns it off)."""
        self._trace[0] = callback

    def cursor(self, *args, **kwargs):
        return CompatCursor(self._raw.cursor(*args, **kwargs), self._trace)

    def execute(self, sql, params=_NOARGS):
        return self.cursor().execute(sql, params)

    def executemany(self, sql, seq_of_params):
        return self.cursor().executemany(sql, seq_of_params)

    def __setattr__(self, name, value):
        if name == 'row_factory':
            # sqlite3.Row assignment: rows here are always CompatRow.
            object.__setattr__(self, name, value)
        else:
            setattr(self._raw, name, value)

    def __getattr__(self, name):
        return getattr(self._raw, name)
