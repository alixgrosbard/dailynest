#!/usr/bin/env python3
"""Run the whole pytest suite against a local Postgres and report where the
app breaks (Postgres cutover item 4, docs/postgres/CUTOVER_PLAN.md).

    PG_SUITE_URL=postgresql://postgres@localhost:55432/postgres \
        python scripts/pg_suite_report.py            # run + report
    python scripts/pg_suite_report.py --parse-only   # re-group the last run

What it does:
  1. Runs `pytest tests/` with PG_SUITE_URL set (tests/conftest.py then builds
     a per-xdist-worker database from an alembic-migrated template, exports
     DATABASE_BACKEND=postgres, and truncates between tests), with xdist,
     `-p no:cacheprovider` and a JUnit XML.
  2. Groups every failure/error by root-cause signature (exception type +
     normalised message, plus the first app-code frame where it starts).
  3. Splits "the app breaks on Postgres" from "the test itself is
     SQLite-specific" (it opens sqlite3 directly / pokes `db.db_path`), and
     writes docs/postgres/PG_SUITE_REPORT.md.

Measurement only: it changes no application code. The default SQLite suite is
untouched (all the Postgres wiring in conftest is behind PG_SUITE_URL).
SUNSET: delete with the SQLite backend, or once the suite is green on
Postgres and runs in CI.
"""

import argparse
import collections
import datetime
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
DEFAULT_URL = 'postgresql://postgres@localhost:55432/postgres'
DEFAULT_WORKDIR = '/var/tmp/dn_pg/suite'
REPORT = os.path.join(ROOT, 'docs', 'postgres', 'PG_SUITE_REPORT.md')

APP, TESTSQL, UNCLASSIFIED, TIMEOUT, FKVIOL = 'app', 'test_sqlite', 'unclassified', 'timeout', 'fk'
CATEGORY_TITLES = {
    APP: 'App breaks on Postgres',
    TESTSQL: 'Test itself is SQLite-specific',
    FKVIOL: 'Foreign-key violation (test fixture inserts rows SQLite never checked)',
    TIMEOUT: 'Timeouts / hangs',
    UNCLASSIFIED: 'Assertion or other failure, no Postgres error seen (needs triage)',
}


FIXED_BY_THIS_SUITE = [
    '`web_server.py`: pair-invite expiry compared `datetime.strptime(invite["expires_at"], ...)`; a Postgres '
    'datetime raised, the except swallowed it, and an EXPIRED invite was treated as never expiring '
    '(`/pair/<token>`, `/pair/<token>/accept`, and `auth._handle_pair_callback`). One reader now: '
    '`time_utils.as_naive_datetime`.',
    '`web_server.py`: `/settings/dismissed` and the "Removed themselves" recipients section sliced/stripped '
    'datetimes as text; `/admin/unforge-keeps` returned RFC-822 timestamps and printed undo SQL that '
    'Postgres rejects (text into a TIMESTAMP column); the kid timeline month grouping/sort, the ICS DTSTAMP, '
    'the demo-funnel conversion-hours stat, the admin welcome-age check and the open-to-do age all '
    'assumed text timestamps.',
    '`briefing_state_pg.py`: was a hand-translated copy that had fallen behind (no self-contained '
    'source-backed amendments). It is now a 40-line adapter running `briefing_state.py` itself.',
    '`database_pg.py`: `add_pending_event` lacked the parent-decision reparse guard and the kid-scoped '
    'same-date fold (a sibling\'s event could fold into another kid\'s); `get_school_calendar_events_for_user` '
    'ignored the verified `source_url`; `clear_reauth` did not clear `reconnect_episode_id`; '
    '`get_reauth_paused_users` / `list_open_payment_dunning` omitted `timezone` (the reconnect and '
    'dunning mail windows are customer-local); `get_users_with_dead_tokens` counted unfinished '
    '`pending:` signups as dead Gmail; `get_latest_sending_digest_job` did not exclude `horizon_empty` '
    'proofs; `expire_stale_digest_jobs` ignored a live durable briefing lease; the detected-camps '
    'cleanup sweeps lacked the "an unmistakable camp is never dismissed" protection.',
    '`recall_review._events_for_coverage`: a probe query that fails aborts the whole Postgres transaction, '
    'which silently emptied the event list; the probe now has its own connection.',
    '`digest_qa.build_repair_queue`: compared a second-precision repair stamp with a microsecond '
    'Postgres timestamp, so a finding repaired in the same second stayed open.',
]


# --------------------------------------------------------------- collection

def sqlite_direct_files():
    """tests/*.py that open or import sqlite3 themselves. A failure whose
    origin is the test body of one of these is testing SQLite, not the app."""
    out = {}
    tdir = os.path.join(ROOT, 'tests')
    for name in sorted(os.listdir(tdir)):
        if not name.endswith('.py'):
            continue
        try:
            text = open(os.path.join(tdir, name), encoding='utf-8', errors='replace').read()
        except OSError:
            continue
        if re.search(r'^\s*(import sqlite3|from sqlite3 )|sqlite3\.connect|sqlite3\.Row', text, re.M):
            out['tests/' + name] = bool(re.search(r'sqlite3\.connect', text))
    return out


# ----------------------------------------------------------------- running

def run_pytest(args, workdir):
    os.makedirs(workdir, exist_ok=True)
    xml = os.path.join(workdir, 'junit.xml')
    log = os.path.join(workdir, 'pytest.log')
    env = dict(os.environ, PG_SUITE_URL=args.url)
    cmd = [sys.executable, '-m', 'pytest', args.paths, '-q', '-p', 'no:cacheprovider',
           '--tb=short', '-n', args.jobs, '--dist', 'loadfile',
           '--timeout', str(args.timeout), '--junitxml', xml,
           '-o', 'junit_family=xunit2'] + list(args.pytest_args)
    print('+', ' '.join(cmd), flush=True)
    with open(log, 'w') as fh:
        rc = subprocess.call(cmd, cwd=ROOT, env=env, stdout=fh, stderr=subprocess.STDOUT)
    print('pytest exit code', rc, '(log: %s)' % log, flush=True)
    return xml


# ----------------------------------------------------------------- parsing

FRAME_RE = re.compile(r'^(\S+?\.py):(\d+): ', re.M)
PG_ERR_RE = re.compile(r'(psycopg2\.(?:errors\.)?[A-Za-z_]+(?:Error|Violation|Failed|Function|Table|Column|Object|Syntax|Exception)?)'
                       r'\s*:\s*([^\n]+)')
# A Postgres message that reached the test only as text (an error response body,
# a logged line) rather than as a raised psycopg2 exception.
PG_PHRASE_RE = re.compile(
    r'((?:function|operator|column|relation|type) [^\n"\\]{0,80}? does not exist'
    r'|syntax error at or near [^\n\\]{0,30}'
    r'|invalid input syntax for type \w+[^\n\\]{0,40})')
SQLITE_ERR_RE = re.compile(r'(sqlite3\.[A-Za-z]+Error)\s*:\s*([^\n]+)')
SITE_MARKERS = ('site-packages', 'dist-packages', '/usr/lib/', '/lib/python', '<frozen')


def is_app_frame(path):
    p = path.replace('\\', '/')
    if any(m in p for m in SITE_MARKERS):
        return False
    if p.startswith('tests/') or '/tests/' in p or p.endswith('conftest.py'):
        return False
    if os.path.basename(p) == 'pg_compat.py':
        return False  # the mechanical layer; the caller is the interesting frame
    return True


def normalise(msg):
    msg = msg.strip()
    # keep short identifier-like quotes ('db_path', 'PostgresDatabase'); fold the
    # rest (values, SQL fragments) so one cause is one signature
    def _q(m):
        inner = m.group(1)
        return m.group(0) if re.fullmatch(r'[A-Za-z_][A-Za-z_0-9.]{0,60}', inner) else "'…'"
    msg = re.sub(r"'([^']{0,200})'", _q, msg)
    msg = re.sub(r'0x[0-9a-fA-F]+', '0x…', msg)
    msg = re.sub(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', '<uuid>', msg)
    msg = re.sub(r'\b\d{3,}\b', 'N', msg)
    msg = re.sub(r'\s+', ' ', msg)
    return msg[:150]


def test_id(classname, name, files):
    parts = classname.split('.')
    for i in range(len(parts), 0, -1):
        cand = '/'.join(parts[:i]) + '.py'
        if cand in files:
            rest = parts[i:]
            return '::'.join([cand] + rest + [name])
    return classname + '::' + name


def analyse(case_text, message):
    """Return (category, signature, origin) for one failing test."""
    text = case_text or ''
    frames = [(m.group(1), int(m.group(2))) for m in FRAME_RE.finditer(text)]
    app_frames = [f for f in frames if is_app_frame(f[0])]
    origin = '%s:%d' % app_frames[-1] if app_frames else None
    first_app = '%s:%d' % app_frames[0] if app_frames else None

    e_lines = [l[1:].strip() for l in text.splitlines() if l.startswith('E ')]
    head = e_lines[0] if e_lines else (message or '').splitlines()[0] if message else ''
    pg = PG_ERR_RE.search(text)
    sq = SQLITE_ERR_RE.search(text)
    if not pg:
        ph = PG_PHRASE_RE.search(text)
        if ph:
            pg = re.match(r'(psycopg2\.Error)\s*:\s*(.*)', 'psycopg2.Error: ' + ph.group(1))

    if 'Timeout' in head and ('pytest-timeout' in text or 'Timeout >' in head):
        return TIMEOUT, 'Timeout (test exceeded the per-test limit)', origin, first_app

    exc_type, exc_msg = '', head
    m = re.match(r'([A-Za-z_][\w.]*(?:Error|Exception|Exit|Warning|Failed|Violation|Function|Table|Column|Object))\s*:?\s*(.*)', head)
    if m:
        exc_type, exc_msg = m.group(1), m.group(2)
    elif head.startswith('assert') or 'AssertionError' in head:
        exc_type, exc_msg = 'AssertionError', head

    swallowed = False
    own_attr = exc_type == 'AttributeError' and 'PostgresDatabase' in exc_msg
    if pg and not exc_type.startswith('psycopg2') and not own_attr and (
            exc_type in ('AssertionError', '') or origin is None):
        exc_type, exc_msg = pg.group(1), pg.group(2)
        swallowed = True

    # trim the redundant module prefix: psycopg2.errors.X -> X
    short_type = exc_type.replace('psycopg2.errors.', 'psycopg2.')
    sig = '%s: %s' % (short_type or 'Failure', normalise(exc_msg))
    if swallowed:
        sig += '  [swallowed by app; test failed on the fallout]'

    if 'ForeignKeyViolation' in exc_type:
        return FKVIOL, sig, origin, first_app
    test_origin = origin is None
    sqlite_words = re.compile(r'sqlite|PRAGMA|db_path|rowid', re.I)
    if test_origin and not swallowed:
        # The error starts in the test body itself: SQLite-flavoured SQL or
        # attributes the test wrote, not something the app generated.
        if sq or sqlite_words.search(head + ' ' + exc_msg) \
                or exc_type.startswith('psycopg2'):
            return TESTSQL, sig, origin, first_app
    if sq and not pg:
        return TESTSQL, sig, origin, first_app
    if own_attr:
        # PostgresDatabase lacks a method SQLite's Database has: a real gap
        # in the Postgres backend, even though the call is written in a test.
        return APP, sig, origin, first_app
    if exc_type.startswith('psycopg2') or pg or origin:
        if exc_type == 'AssertionError' and not pg and not origin:
            return UNCLASSIFIED, sig, origin, first_app
        return APP, sig, origin, first_app
    return UNCLASSIFIED, sig, origin, first_app


sqlite_only_skips = collections.Counter()


def parse(xml_path, sqlite_files):
    sqlite_only_skips.clear()
    tree = ET.parse(xml_path)
    suites = [tree.getroot()] if tree.getroot().tag == 'testsuite' else list(tree.getroot())
    totals = collections.Counter()
    files = set(os.path.relpath(os.path.join(ROOT, 'tests', f), ROOT)
                for f in os.listdir(os.path.join(ROOT, 'tests')) if f.endswith('.py'))
    rows = []
    for suite in suites:
        for case in suite.iter('testcase'):
            totals['tests'] += 1
            kids = {c.tag: c for c in case}
            bad = kids.get('failure') if kids.get('failure') is not None else kids.get('error')
            if kids.get('skipped') is not None:
                totals['skipped'] += 1
                why = kids['skipped'].get('message') or ''
                if why.startswith('SQLite-only by design'):
                    totals['skipped_sqlite_only'] += 1
                    sqlite_only_skips[case.get('classname', '')] += 1
                elif why.startswith('SQLite boot migration'):
                    totals['skipped_sqlite_boot'] += 1
                continue
            if bad is None:
                totals['passed'] += 1
                continue
            totals['failed' if bad.tag == 'failure' else 'error'] += 1
            tid = test_id(case.get('classname', ''), case.get('name', ''), files)
            cat, sig, origin, first_app = analyse(bad.text or '', bad.get('message') or '')
            f = tid.split('::')[0]
            rows.append(dict(id=tid, file=f, kind=bad.tag, category=cat, signature=sig,
                             origin=origin, first_app=first_app,
                             sqlite_file=f in sqlite_files))
    return totals, rows


# ------------------------------------------------------------------ report

def group(rows, category):
    g = collections.OrderedDict()
    for r in rows:
        if r['category'] != category:
            continue
        g.setdefault(r['signature'], []).append(r)
    return sorted(g.items(), key=lambda kv: -len(kv[1]))


def md_group(items, limit):
    out = []
    for n, (sig, rs) in enumerate(items[:limit], 1):
        locs = collections.Counter(r['origin'] or '(test body)' for r in rs)
        loc_s = ', '.join('`%s` x%d' % (l, c) for l, c in locs.most_common(3))
        files = len({r['file'] for r in rs})
        ex = []
        for r in rs:
            if r['id'] not in ex:
                ex.append(r['id'])
            if len(ex) == 2:
                break
        out.append('%d. **%d tests** in %d files: `%s`\n   - starts at: %s\n%s'
                   % (n, len(rs), files, sig.replace('`', "'"), loc_s,
                      '\n'.join('   - e.g. `%s`' % e for e in ex)))
    return '\n'.join(out)


def hotspots(rows, limit=25):
    c = collections.Counter(r['origin'] for r in rows if r['category'] == APP and r['origin'])
    return c.most_common(limit)


def write_report(totals, rows, sqlite_files, workdir, path):
    failing = len(rows)
    by_cat = collections.Counter(r['category'] for r in rows)
    sqlite_file_fail = sum(1 for r in rows if r['sqlite_file'])
    sqlite_file_test_origin = sum(1 for r in rows if r['sqlite_file'] and r['category'] == TESTSQL)
    lines = []
    w = lines.append
    w('# Postgres suite report')
    w('')
    w('Generated %s by `scripts/pg_suite_report.py` (junit: `%s`). The script only runs and '
      'reads the suite; it changes no code.'
      % (datetime.datetime.now().strftime('%Y-%m-%d %H:%M'), os.path.join(workdir, 'junit.xml')))
    w('')
    w('## How to run')
    w('')
    w('```')
    w('# 1. local Postgres 16 on :55432 (restart if down)')
    w('runuser -u postgres -- /usr/lib/postgresql/16/bin/pg_ctl -D /var/tmp/dn_pg/data \\')
    w('  -o "-p 55432 -k /var/tmp/dn_pg -c listen_addresses=localhost" -l /var/tmp/dn_pg/pg.log start')
    w('# 2. whole suite on Postgres + this report (about the same wall time as the SQLite suite)')
    w('PG_SUITE_URL=postgresql://postgres@localhost:55432/postgres python scripts/pg_suite_report.py')
    w('# re-group the last run without re-running it')
    w('python scripts/pg_suite_report.py --parse-only')
    w('# one file / one test, by hand')
    w('PG_SUITE_URL=postgresql://postgres@localhost:55432/postgres python -m pytest tests/test_foo.py -x')
    w('```')
    w('')
    w('### How a test that touches SQLite is handled')
    w('')
    w('* A test whose only SQLite use is seeding or reading back a row (`sqlite3.connect(db.db_path)`, '
      '`datetime(\'now\', ..)`, `PRAGMA table_info`, reopening the file) goes through '
      '`tests/neutral_db.py` and runs on both engines.')
    w('* A test whose whole point is a SQLite internal (the `_init_db` boot migrations, `sqlite_master` / '
      '`PRAGMA` schema checks, the SQLite file backup, patching `sqlite3.connect`, `BEGIN IMMEDIATE` '
      'locks, a standalone SQLite customer file) carries `@pytest.mark.sqlite_only("reason")` and is '
      'skipped when `PG_SUITE_URL` is set. The reason is on the marker, and the skip count is in '
      'the totals below.')
    w('* The `_init_db()` / `backfill_households()` boot-migration tests are skipped automatically '
      '(`tests/conftest.py` detects the call in the test, its class or its fixtures).')
    w('')
    w('`PG_SUITE_URL` is an admin DSN. `tests/conftest.py` (only when it is set) builds '
      '`dn_suite_template` with `alembic upgrade head`, clones one database per xdist worker '
      '(`dn_suite_gw0`, ...), exports `DATABASE_BACKEND=postgres` + `DATABASE_URL`, and empties '
      'every table before each test (re-seeding rows a migration inserts, e.g. '
      '`trial_experiment_meta`). `PG_SUITE_KEEP=1` keeps the worker databases for inspection. '
      'Unset = the normal SQLite suite, unchanged.')
    w('')
    w('## Totals')
    w('')
    w('| | count |')
    w('|---|---|')
    for k in ('tests', 'passed', 'failed', 'error', 'skipped'):
        w('| %s | %d |' % (k, totals.get(k, 0)))
    w('| of the skipped: SQLite-only by design (`@pytest.mark.sqlite_only`) | %d |'
      % totals.get('skipped_sqlite_only', 0))
    w('| of the skipped: SQLite boot migration (`_init_db` / `backfill_*`, auto-detected) | %d |'
      % totals.get('skipped_sqlite_boot', 0))
    w('')
    if sqlite_only_skips:
        w('Tests skipped as SQLite-only by design, by file (the reason is on the marker in the '
          'test; a test that merely seeds a row through SQLite uses `tests/neutral_db.py` and '
          'runs on both engines instead):')
        w('')
        w('| tests | file |')
        w('|---|---|')
        for cls, n in sqlite_only_skips.most_common():
            w('| %d | `%s` |' % (n, re.sub(r'^tests\.(test_\w+)', r'tests/\1.py', cls)))
        w('')
    w('| Category (of %d failing/erroring) | tests |' % failing)
    w('|---|---|')
    for cat in (APP, TESTSQL, FKVIOL, TIMEOUT, UNCLASSIFIED):
        w('| %s | %d |' % (CATEGORY_TITLES[cat], by_cat.get(cat, 0)))
    w('')
    w('%d of the failures are in test files that import/open `sqlite3` themselves '
      '(%d of those classified as SQLite-specific tests; the rest started inside app code '
      'and stay in the app bucket). %d test files use sqlite3 directly in total.'
      % (sqlite_file_fail, sqlite_file_test_origin, len(sqlite_files)))
    w('')
    w('How a failure is classified: the traceback is read for the innermost frame that is '
      'application code (not `tests/`, not site-packages, not `pg_compat.py`). If a Postgres '
      'error is raised or was swallowed by the app (it shows in the captured output) the '
      'signature is that Postgres error. A failure with no app frame whose error mentions '
      'sqlite / PRAGMA / `db_path`, or that is a `sqlite3` error, is a SQLite-specific test.')
    w('')
    w('## App bugs this suite found, fixed in the 2026-10-01 triage pass')
    w('')
    w('Each was an app difference between the engines, not a test problem; each now has a test that runs on Postgres.')
    w('')
    for item in FIXED_BY_THIS_SUITE:
        w('* ' + item)
    w('')
    w('## App breaks on Postgres: top signatures')
    w('')
    app_items = group(rows, APP)
    w('%d distinct signatures across %d tests.' % (len(app_items), by_cat.get(APP, 0)))
    w('')
    w(md_group(app_items, 40))
    w('')
    w('### Hotspots: app file:line where failures start')
    w('')
    w('| count | location |')
    w('|---|---|')
    for loc, c in hotspots(rows):
        w('| %d | `%s` |' % (c, loc))
    w('')
    by_file = collections.Counter(loc.split(':')[0] for loc, c in
                                  [(r['origin'], 1) for r in rows if r['category'] == APP and r['origin']])
    w('### App files by failing tests')
    w('')
    w('| count | file |')
    w('|---|---|')
    for f, c in by_file.most_common(30):
        w('| %d | `%s` |' % (c, f))
    w('')
    w('## Test itself is SQLite-specific')
    w('')
    t_items = group(rows, TESTSQL)
    w('%d signatures across %d tests. These are not app bugs: the test reads a SQLite file '
      'directly, or uses `db.db_path` / `sqlite_master` / `PRAGMA`.' % (len(t_items), by_cat.get(TESTSQL, 0)))
    w('')
    w(md_group(t_items, 15))
    w('')
    w('Files that use sqlite3 directly (%d); failures in each:' % len(sqlite_files))
    w('')
    per_file = collections.Counter(r['file'] for r in rows)
    w('| file | opens sqlite3.connect | failing tests |')
    w('|---|---|---|')
    for f, conn in sorted(sqlite_files.items(), key=lambda kv: -per_file.get(kv[0], 0)):
        w('| `%s` | %s | %d |' % (f, 'yes' if conn else 'imports only', per_file.get(f, 0)))
    w('')
    w('## Foreign-key violations')
    w('')
    fk_items = group(rows, FKVIOL)
    w('%d signatures across %d tests. SQLite never enforced the foreign keys the Postgres '
      'schema has, so a test (or a fixture) that writes a child row for a user that does not '
      'exist, or deletes a parent first, passes on SQLite and fails here. Mostly fixtures; '
      'check the app-side ones (delete order) before dismissing.'
      % (len(fk_items), by_cat.get(FKVIOL, 0)))
    w('')
    w(md_group(fk_items, 15))
    w('')
    if by_cat.get(TIMEOUT):
        w('## Timeouts / hangs')
        w('')
        w(md_group(group(rows, TIMEOUT), 5))
        w('')
    w('## Needs triage (no Postgres error visible)')
    w('')
    u_items = group(rows, UNCLASSIFIED)
    w('%d signatures across %d tests. Usually a behaviour difference (ordering, case, '
      'timestamp type, boolean vs int) that does not raise.' % (len(u_items), by_cat.get(UNCLASSIFIED, 0)))
    w('')
    w(md_group(u_items, 20))
    w('')
    w('## Full failure list')
    w('')
    w('Per-test classification is in `%s`.' % os.path.join(workdir, 'failures.json'))
    w('')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as fh:
        fh.write('\n'.join(lines))
    return '\n'.join(lines)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--url', default=os.environ.get('PG_SUITE_URL') or DEFAULT_URL,
                    help='admin DSN of the local Postgres (default %(default)s)')
    ap.add_argument('--paths', default='tests/', help='what to hand pytest (default tests/)')
    ap.add_argument('-n', '--jobs', default='auto', help='xdist workers (default auto)')
    ap.add_argument('--timeout', type=int, default=120, help='per-test timeout seconds')
    ap.add_argument('--workdir', default=DEFAULT_WORKDIR)
    ap.add_argument('--out', default=REPORT)
    ap.add_argument('--parse-only', action='store_true',
                    help='skip the run; re-group <workdir>/junit.xml')
    ap.add_argument('pytest_args', nargs='*', help='extra args passed to pytest (after --)')
    args = ap.parse_args()

    xml = os.path.join(args.workdir, 'junit.xml')
    if not args.parse_only:
        xml = run_pytest(args, args.workdir)
    if not os.path.exists(xml):
        sys.exit('no junit xml at %s' % xml)
    sqlite_files = sqlite_direct_files()
    totals, rows = parse(xml, sqlite_files)
    with open(os.path.join(args.workdir, 'failures.json'), 'w') as fh:
        json.dump(rows, fh, indent=1)
    write_report(totals, rows, sqlite_files, args.workdir, args.out)
    by_cat = collections.Counter(r['category'] for r in rows)
    print('totals:', dict(totals))
    print('categories:', dict(by_cat))
    print('report:', args.out)


if __name__ == '__main__':
    main()
