"""No new SQLite-only SQL may appear outside the two database backends.

The Postgres cutover (docs/postgres/CUTOVER_PLAN.md, item 2) needs every
database call to work on Postgres. `database.py` / `database_pg.py` are
already translated method by method; about fifty other modules open
`db._connection()` and write SQL by hand, and `pg_compat.py` only covers the
mechanical API (`conn.execute`, `?` placeholders, row access). What it cannot
cover is SQL that only SQLite understands. This test names every such
construct in application code and holds the count as a CEILING that only
goes down, same idea as tests/test_disk_files_are_listed.py:

  * a module not on ALLOWLIST gains a SQLite-only construct  -> fail
  * a module on ALLOWLIST gains MORE of them                  -> fail
  * a module on ALLOWLIST has FEWER (or none) than listed     -> fail until
    the ALLOWLIST number is lowered (or the entry deleted), so the list is
    always the true backlog.

Port a call site (use CURRENT_TIMESTAMP / `NOW() - INTERVAL`, `ON CONFLICT`,
`information_schema`, `app_state`, ...), then lower its number here. When the
dict is empty the cutover's item 2 is done.

What is flagged: inside string literals that look like SQL (they contain an
uppercase SELECT / INSERT / UPDATE / DELETE / FROM / WHERE, or PRAGMA /
sqlite_master / last_insert_rowid): datetime( date( strftime( julianday(
INSERT OR, PRAGMA, rowid, sqlite_master, json_extract( last_insert_rowid
group_concat( ifnull(. Plus every `sqlite3.connect(` call (opening the SQLite
file directly instead of going through the backend). Docstrings and comments
never count, and Python's own `datetime.strftime(...)` is not SQL so it is
not seen. Static and best effort: a statement assembled across several
variables can hide a construct, so a clean list is necessary, not sufficient;
the Postgres test run (cutover item 4) is the other half.

Run `python tests/test_postgres_portable_sql.py` to print the backlog.
"""

import ast
import os
import re
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Tests, one-off scripts and migrations are not application code; the two
# backends are the only modules allowed to speak SQLite SQL directly.
SKIP_DIRS = {'tests', 'scripts', 'migrations', 'data', '__pycache__',
             'node_modules', 'docs', 'static', 'templates'}
SKIP_FILES = {'database.py', 'database_pg.py'}

LOOKS_LIKE_SQL = re.compile(
    r'\b(SELECT|INSERT|UPDATE|DELETE|FROM|WHERE)\b|PRAGMA|sqlite_master'
    r'|last_insert_rowid')

# construct name -> pattern (matched inside SQL-looking string literals).
CONSTRUCTS = {
    'datetime(': re.compile(r'\bdatetime\s*\(', re.I),
    'date(': re.compile(r'\bdate\s*\(', re.I),
    'strftime(': re.compile(r'\bstrftime\s*\(', re.I),
    'julianday(': re.compile(r'\bjulianday\s*\(', re.I),
    'INSERT OR': re.compile(r'\bINSERT\s+OR\s+(IGNORE|REPLACE|ABORT|FAIL|ROLLBACK)\b', re.I),
    'PRAGMA': re.compile(r'\bPRAGMA\b', re.I),
    'rowid': re.compile(r'\browid\b', re.I),
    'sqlite_master': re.compile(r'\bsqlite_master\b', re.I),
    'json_extract(': re.compile(r'\bjson_extract\s*\(', re.I),
    'last_insert_rowid': re.compile(r'\blast_insert_rowid\b', re.I),
    'group_concat(': re.compile(r'\bgroup_concat\s*\(', re.I),
    'ifnull(': re.compile(r'\bifnull\s*\(', re.I),
}
CONNECT = 'sqlite3.connect('

# {module: number of hits}. Today's backlog; it may only go down.
# Modules that keep SQLite on purpose after the cutover. They are not
# backlog: each opens its OWN SQLite file (or is the dialect shim), never
# the main database. Listed here, with why, instead of hidden in a count.
SEPARATE_SQLITE = {
    'db_portable.py': 'the dialect shim itself: PRAGMA / sqlite_master '
                      'behind an engine check',
    'letter_ledger_journal.py': 'the ledger journal is its own SQLite file '
                                '(founder 2026-10-01: may restart)',
    'letter_ledger_writer.py': 'writes that journal file',
    'letter_ledger_shadow.py': 'snapshots that journal file to R2',
    'backup_service.py': 'snapshots the SQLite file; on Postgres it backs '
                         'up the pg_export copy instead',
    'pg_export.py': 'writes the backup copy of Postgres as a SQLite file',
}

# The backlog: SQLite-only SQL against the MAIN database still to port.
ALLOWLIST = {
    'source_link_release_audit.py': 1,  # operator tool on an explicit SQLite
                                        # file path; port or retire at cutover
}


def _is_docstring(node, parents):
    parent = parents.get(id(node))
    if not isinstance(parent, ast.Expr):
        return False
    owner = parents.get(id(parent))
    return (isinstance(owner, (ast.Module, ast.ClassDef, ast.FunctionDef,
                               ast.AsyncFunctionDef))
            and owner.body and owner.body[0] is parent)


def _text_of(node):
    """The text of a string expression ('a' 'b', f'..{x}..', 'a' + 'b'), or
    None when it is not one. Interpolated parts become '{}'."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for v in node.values:
            parts.append(v.value if isinstance(v, ast.Constant)
                         and isinstance(v.value, str) else '{}')
        return ''.join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _text_of(node.left), _text_of(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _sqlite_aliases(tree):
    """Names the module binds to the sqlite3 module."""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == 'sqlite3':
                    names.add(a.asname or 'sqlite3')
    return names


def _hits_in_source(source, filename='<src>'):
    """Counter {construct: occurrences} for one module's source."""
    tree = ast.parse(source, filename=filename)
    parents = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[id(child)] = parent
    hits = Counter()
    # Only the outermost string expression of a '+' chain is read, so a
    # statement split over several literals is judged as one.
    inner = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            for sub in ast.walk(node):
                if sub is not node:
                    inner.add(id(sub))
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            if _text_of(node) is not None:
                for sub in ast.walk(node):
                    if sub is not node:
                        inner.add(id(sub))
    for node in ast.walk(tree):
        if id(node) in inner:
            continue
        text = _text_of(node)
        if text is None or _is_docstring(node, parents):
            continue
        if not LOOKS_LIKE_SQL.search(text):
            continue
        for name, pattern in CONSTRUCTS.items():
            n = len(pattern.findall(text))
            if n:
                hits[name] += n
    aliases = _sqlite_aliases(tree)
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == 'connect'
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in aliases):
            hits[CONNECT] += 1
    return hits


def _scan():
    found = {}
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS and not d.startswith('.')]
        for name in filenames:
            if not name.endswith('.py'):
                continue
            rel = os.path.relpath(os.path.join(dirpath, name), ROOT).replace(os.sep, '/')
            if rel in SKIP_FILES or rel in SEPARATE_SQLITE:
                continue
            with open(os.path.join(dirpath, name), encoding='utf-8') as f:
                hits = _hits_in_source(f.read(), rel)
            if hits:
                found[rel] = hits
    return found


def _report(found):
    total = sum(sum(c.values()) for c in found.values())
    by_construct = Counter()
    for c in found.values():
        by_construct.update(c)
    lines = ['SQLite-only SQL backlog outside the backends: %d hits in %d modules'
             % (total, len(found)),
             'by construct: ' + ', '.join('%s %d' % kv for kv in by_construct.most_common())]
    for rel, c in sorted(found.items(), key=lambda kv: -sum(kv[1].values()))[:15]:
        lines.append('  %4d  %s  (%s)' % (sum(c.values()), rel,
                                          ', '.join('%s %d' % kv for kv in c.most_common())))
    return '\n'.join(lines)


def test_sqlite_only_sql_backlog_only_goes_down():
    found = _scan()
    counts = {m: sum(c.values()) for m, c in found.items()}
    print('\n' + _report(found))

    new = {m: n for m, n in counts.items() if m not in ALLOWLIST}
    grew = {m: (ALLOWLIST[m], n) for m, n in counts.items()
            if m in ALLOWLIST and n > ALLOWLIST[m]}
    shrank = {m: (ALLOWLIST[m], counts.get(m, 0)) for m in ALLOWLIST
              if counts.get(m, 0) < ALLOWLIST[m]}
    problems = []
    if new:
        problems.append(
            'New SQLite-only SQL in modules not on the backlog: %s. Postgres '
            'will reject it. Write it portably (CURRENT_TIMESTAMP, NOW() - '
            'INTERVAL, ON CONFLICT, information_schema, app_state) or put it '
            'in a backend method.' % {m: dict(found[m]) for m in new})
    if grew:
        problems.append(
            'SQLite-only SQL went UP (allowed, now): %s. Port the new code '
            'instead of adding to the backlog.' % grew)
    if shrank:
        problems.append(
            'The backlog shrank (allowed, now) -- lower these in ALLOWLIST so '
            'the list stays honest (delete an entry that reached 0): %s'
            % shrank)
    assert not problems, '\n'.join(problems)


def test_the_guard_sees_sqlite_only_sql_and_ignores_python_dates():
    """A guard that finds nothing proves nothing: prove it fires, and prove
    it does not fire on Python's own datetime.strftime or on prose."""
    planted = (
        '"""Mentions SELECT datetime(x) only in a docstring."""\n'
        'import sqlite3 as sq\n'
        'import datetime\n'
        'def f(c):\n'
        '    c.execute("SELECT datetime(a), strftime(\'%Y\', b) FROM t")\n'
        '    c.execute("INSERT OR IGNORE INTO t VALUES (1)")\n'
        '    c.execute(f"SELECT * FROM {t} WHERE rowid = 1")\n'
        '    c.execute("SELECT 1 " + "FROM sqlite_master")\n'
        '    c.execute("PRAGMA table_info(t)")\n'
        '    sq.connect("x.db")\n'
        '    return datetime.datetime.now().strftime("%Y-%m-%d")\n')
    hits = _hits_in_source(planted)
    assert hits == Counter({
        'datetime(': 1, 'strftime(': 1, 'INSERT OR': 1, 'rowid': 1,
        'sqlite_master': 1, 'PRAGMA': 1, CONNECT: 1}), hits

    clean = (
        'import datetime\n'
        'def g(c):\n'
        '    c.execute("SELECT created_at FROM t WHERE x > CURRENT_TIMESTAMP")\n'
        '    note = "the date( function is SQLite only"\n'
        '    return datetime.datetime.now().strftime("%Y-%m-%d"), date(2026, 1, 1)\n')
    assert _hits_in_source(clean) == Counter()


def test_the_scan_skips_the_two_backends_and_tests():
    found = _scan()
    assert 'database.py' not in found and 'database_pg.py' not in found
    assert not any(m.startswith(('tests/', 'migrations/', 'scripts/')) for m in found)


if __name__ == '__main__':
    print(_report(_scan()))
    print('\nALLOWLIST = {')
    for rel, c in sorted(_scan().items()):
        print("    %r: %d," % (rel, sum(c.values())))
    print('}')


def test_separate_sqlite_modules_still_exist_and_still_use_sqlite():
    """An entry here must stay true: if a listed module stops using SQLite
    (or is deleted), remove it from SEPARATE_SQLITE."""
    for rel in SEPARATE_SQLITE:
        path = os.path.join(ROOT, rel)
        assert os.path.exists(path), f'{rel} is listed but gone'
        with open(path, encoding='utf-8') as f:
            text = f.read()
        assert 'sqlite' in text.lower(), (
            f'{rel} no longer mentions sqlite; drop it from SEPARATE_SQLITE')
