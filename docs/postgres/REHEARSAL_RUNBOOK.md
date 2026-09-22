# Postgres rehearsal — one-command runbook

For Alix or the hub, running attempt 6 (or any later attempt) on Render, inside
the quiet window (02:00–08:00 UTC, skip 07:15–07:50 — the SQLite backup).
Confirm `curl https://dailynest.io/deploy-safety` says safe before touching
anything that restarts the box; this script itself does not restart anything
or touch SQLite except to read it.

## What changed since the Aug 3 attempts (read this first)

The `claude_calls` failure from attempts 1–3 is **already fixed** — root
cause confirmed, not "unconfirmed" as `CHECKPOINT_2.md` said until today. It
was the savepoint-per-row duplicate storm on a resumed run (see
`CHECKPOINT_2.md`'s new entry below). Today's session added five more fixes
on top, all proven against a real local Postgres running the actual Alembic
schema at head (0041) and a real SQLite database built through
`database.py`'s own `_init_db()` — not just read, actually run:

1. **Target guard.** `--execute` now refuses to run unless `--expect-db-name`
   matches Postgres's own `current_database()`. This is new and required —
   see step 2 below.
2. **Snapshot.** Reads a point-in-time copy of SQLite (via SQLite's own
   online backup API) before touching anything, so a multi-hour run can't
   see an inconsistent state if the live app is still writing.
3. **Streaming.** No longer loads a whole table into memory before
   inserting.
4. **Sequence fix.** A resumed table (one that's already fully migrated)
   now gets its identity sequence bumped too — this was silently skipped
   before, which wouldn't have broken the rehearsal but would have broken
   the first real insert after cutover.
5. **Stricter "clean" verdict.** An unexpected insert error or a column
   present in SQLite but missing in Postgres now fails the run
   (`exit_code = 1`) even when the row-count math still lines up. Previously
   these could hide inside a "Clean." message.

There's also a brand new second script, `postgres_backfill_verify.py`,
that runs after a clean `--execute` and checks the thing row counts can't:
exact primary-key parity (every SQLite row not in Postgres accounted for by
the run's own skip log), row-by-row content hashes, and identity sequence
sanity. It found one more real thing today (see step 4 below) and got fixed
on the spot.

## Step 0 — reset and upgrade the target database FIRST (added 2026-09-20)

**Do not skip this. As of 2026-09-20 the rehearsal would have failed without
it, and the failure was proven locally, not guessed at.**

Two things are wrong with `dailynest_dev_pg` right now, measured directly
against it on 2026-09-20 via a read-only query:

1. **It is 26 migrations behind.** `alembic_version` says `0028`; the repo's
   head that day was `0054` (it has since moved; the paste below reads the
   current one). It has 79 tables; a database at that head has 96 that the
   backfill wants to fill. Every table added since 0028 simply is not there,
   and the backfill would report them as "sqlite-only, not backfilled" and
   move on — silently losing them from the rehearsal.
2. **It still holds data from the August 3 attempts:** 76 users, 1,383
   `digest_history` rows, 169,328 `claude_calls` rows.

The second one is the dangerous one, because of how resumability works.
`postgres_backfill.py` decides a table is already migrated when
`dest_count >= source_count` (see the `Resumability:` comment in
`run_backfill`). Stale rows sitting in a table make that test pass for the
wrong reason, so the table is skipped and **nothing real gets copied into
it**.

Proven locally on 2026-09-20 against a head-0054 Postgres: seed `users`
with 9 leftover rows, point the backfill at a SQLite holding 5 real users,
and the run inserts **zero** users, then fails every table that has a
foreign key into `users`. The script does not call that clean — it exits
with `⚠️ UNEXPECTED INSERT ERRORS` — so this is a wasted quiet window, not
a corrupted database. But it is still a wasted window, and for a table whose
counts happened to line up it could look clean.

**As of 2026-09-20 the script enforces both of these itself.** `--execute`
now refuses to start when the target's `alembic_version` is behind the
repo's head, and when the target holds rows whose primary keys are not in
the source. A dry run warns instead of refusing, so step 1 surfaces both
before the window is spent. So this step is now about *fixing* the target
rather than remembering to check it -- but do it first anyway, because the
script will just stop you otherwise.

(The emptiness question is asked as "are these rows foreign", not "is this
table empty", on purpose: a freshly migrated database is not empty --
migration 0040 seeds a row into `trial_experiment_meta` and SQLite's own
`_init_db` seeds the same key. A genuine resume after a dropped connection
is therefore never blocked; its rows came from this source and share its
keys. `--resume` exists only for the case where you are resuming against a
*newer* source snapshot.)

So, before step 1:

```bash
# Confirm what you're about to wipe. Expect alembic_version = 0028 and
# non-zero row counts if nobody has done this yet.
psql "<the dailynest_dev_pg connection string>" -c \
  "SELECT (SELECT version_num FROM alembic_version) AS head,
          (SELECT count(*) FROM users) AS users,
          (SELECT count(*) FROM digest_history) AS digests;"

# Reset it. This is the DEV database -- dailynest_dev_pg -- and it holds
# nothing but leftovers from rehearsal attempts 1-5. Read the name in the
# connection string out loud before you run this.
psql "<the dailynest_dev_pg connection string>" -c \
  "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"

# Bring it to the repo's current head.
cd /opt/render/project/src
DATABASE_URL="<the dailynest_dev_pg connection string>" python3 -m alembic upgrade head

# Confirm: the version should match `alembic heads`, and users should be 0.
# Do not expect a frozen number. Head was 0054 on 2026-09-20 and has moved.
psql "<the dailynest_dev_pg connection string>" -c \
  "SELECT (SELECT version_num FROM alembic_version) AS head,
          (SELECT count(*) FROM users) AS users;"
```

Verified 2026-09-20 against a local Postgres 16: the chain runs clean from
scratch to 0054, and `0028 -> 0054` also runs clean with rows already in
`users` and `children` and preserves them — so if you would rather upgrade
in place than drop, the upgrade itself is safe. **The stale rows are still a
problem either way**, so drop-and-recreate is the recommended path.

### The one-paste version (for Alix)

In Render: open **dailynest-dev-pg**, copy its **External Database URL**.
Then open the **dailynest** web service, go to its **Shell** tab, and paste
these two things, one after the other.

First (with the real link pasted in place of the angle brackets):

```bash
export DATABASE_URL='<paste the External Database URL here>'
```

Then this, exactly as-is:

```bash
python3 - <<'PY'
import os, re, subprocess, psycopg2

def repo_head():
    """Same question the copy tool asks: the one revision nothing else
    names as its parent. Read from the files on this machine, so a newer
    migration does not leave this paste expecting yesterday's number."""
    versions = os.path.join(os.getcwd(), 'migrations', 'versions')
    rev_re = re.compile(r"""^revision(?::\s*str)?\s*=\s*['"]([^'"]+)['"]""", re.M)
    down_re = re.compile(
        r"""^down_revision(?::\s*[^=\n]+)?\s*=\s*(?:['"]([^'"]+)['"]|None)""", re.M)
    revisions, parents = set(), set()
    if not os.path.isdir(versions):
        return ''
    for name in sorted(os.listdir(versions)):
        if not name.endswith('.py') or name.startswith('__'):
            continue
        text = open(os.path.join(versions, name), encoding='utf-8').read()
        match = rev_re.search(text)
        if not match:
            continue
        revisions.add(match.group(1))
        for down in down_re.finditer(text):
            if down.group(1):
                parents.add(down.group(1))
    heads = revisions - parents
    return heads.pop() if len(heads) == 1 else ''

expected = repo_head()
if not expected:
    raise SystemExit('STOPPED: could not read the version this code expects. Nothing changed.')
conn = psycopg2.connect(os.environ['DATABASE_URL']); conn.autocommit = True
cur = conn.cursor()
cur.execute('SELECT current_database()')
name = cur.fetchone()[0]
if name != 'dailynest_dev_pg':
    raise SystemExit('STOPPED: this is "%s", not the practice database. Nothing changed.' % name)
try:
    cur.execute('SELECT count(*) FROM users'); had = cur.fetchone()[0]
except Exception:
    had = '?'
print('Emptying practice database "%s" (had %s users). Rebuilding to version %s...' % (name, had, expected))
cur.execute('DROP SCHEMA public CASCADE; CREATE SCHEMA public;')
print('Empty. Rebuilding it to match the code...')
subprocess.run(['python3', '-m', 'alembic', 'upgrade', 'head'], check=True)
cur.execute('SELECT version_num FROM alembic_version'); v = cur.fetchone()[0]
cur.execute('SELECT count(*) FROM users'); u = cur.fetchone()[0]
if v != expected or u != 0:
    raise SystemExit('STOPPED: version %s (wanted %s), users %s (wanted 0). Do not start the copy.' % (v, expected, u))
print('\nDONE. Version %s matches the code, users 0.' % v)
PY
```

It prints what it is about to empty, empties it, rebuilds it to match the
code, and prints the result. It **refuses to touch anything whose
`current_database()` is not `dailynest_dev_pg`**, so a wrong link pasted by
mistake stops with "Nothing changed" instead of wiping a real database.
It also refuses to start if it cannot read a single version from the
migration files on that machine, and it stops with a loud line if the
rebuild did not land on that version with zero users.

Verified 2026-09-20 in both directions against a real Postgres: it takes a
database seeded to the exact broken state (0028, 76 leftover users) to
the then-current head (`0054`) with 0 users, and it refuses and leaves a
differently-named database untouched. On 2026-09-22 the zip-code migration
moved head to `0055`, so the paste no longer names a version. It reads
whatever this checkout's files say, which is the same checkout
`alembic upgrade head` builds.

Expect it to end with `DONE. Version <that version> matches the code, users 0`.
If it stops instead, do not start step 1. The backfill would refuse anyway.

A Shell session does not restart the web service, so this is safe to do
outside a deploy window. It only ever touches the practice database.

## Step 0b — one read-only check against production SQLite

SQLite lets a column declared `INTEGER` hold the text `"1st"`. Postgres does
not, and the backfill will reject every such row as an unexpected insert
error. This was hit on 2026-09-20 in local rehearsal (on `children.grade`,
with synthetic data — the app's own `add_child` signature types `grade` as
`int`, so production is probably fine, but "probably" is not a measurement).

Run this against production SQLite before spending the window. Expect `0`:

```sql
SELECT count(*) FROM children
 WHERE grade IS NOT NULL AND typeof(grade) NOT IN ('integer', 'null');
```

If it is not 0, decide what those rows should become **before** the run, not
during it.

## Step 1 — dry run first, always

```bash
cd /opt/render/project/src
python3 scripts/postgres_backfill.py \
    --sqlite-path /var/data/dailynest.db \
    --database-url "<the dailynest_dev_pg connection string from the Render dashboard>"
```

No `--expect-db-name` needed for dry-run (zero writes either way), but it
prints a warning if you skip it — read the warning, confirm the database
name it names is really `dailynest_dev_pg`. Read the printed table/row
totals. If anything looks off before spending the real window on it, stop
here.

## Step 2 — the real run

```bash
python3 scripts/postgres_backfill.py --execute \
    --sqlite-path /var/data/dailynest.db \
    --database-url "<the dailynest_dev_pg connection string from the Render dashboard>" \
    --expect-db-name dailynest_dev_pg
```

`--expect-db-name` is mandatory now — the script exits 1 immediately if you
omit it or if it doesn't match. This is the one thing standing between a
mistyped `DATABASE_URL` and writing to the wrong Postgres database; don't
skip it, don't paste a value you haven't looked at.

If the connection drops mid-run (attempt 1's failure mode, still possible on
a bad network moment even with keepalives now in place): re-run the exact
same command. Already-migrated tables are detected and skipped automatically
— including their sequence bump, as of today's fix.

Read the final line. It's one of:

- **"Clean."** with green math on row counts, no unexpected errors, no
  dropped columns → go to step 3.
- **Anything with a ⚠️** → stop. Read which of the three conditions tripped
  (verification mismatch / unexpected insert errors / dropped columns) and
  what tables. Don't proceed to step 3 on a run that isn't clean.

## Step 3 — the independent parity check

```bash
python3 scripts/postgres_backfill_verify.py \
    --sqlite-path /var/data/dailynest.db \
    --database-url "<the dailynest_dev_pg connection string from the Render dashboard>" \
    --expect-db-name dailynest_dev_pg \
    --backfill-report /tmp/dailynest_backfill_reports/postgres_backfill_report_<TIMESTAMP FROM STEP 2>.json
```

This is a second, independent look — it doesn't trust step 2's own
bookkeeping, it re-derives everything from what's actually sitting in both
databases. "CLEAN" here plus "Clean." from step 2 together are the bar for
calling the rehearsal done — neither one alone is enough.

Known, accepted gap: it prints a list of tables it couldn't verify ("no
comparable PK"). As of today's real run against the real schema, that's
exactly one table, `school_calendar_announcements`, which genuinely has no
declared primary key in SQLite either — nothing to fix, just a table this
method can't key-compare. If that list grows to include anything else,
that's worth a look before calling the run clean.

## Step 4 — write the report

Copy the summary lines from both scripts (table counts, row totals, the
CLEAN/NOT CLEAN verdicts) into `CHECKPOINT_2.md`. **Never commit the raw
JSON report files to git** — they contain real user_ids once run against
production SQLite. If the full report is worth keeping, store it somewhere
access-controlled, not in this repo.

## If it's NOT clean

Every failure mode now prints which of four things happened (row-count
mismatch, unexpected insert error, dropped column, or a `postgres_backfill_verify.py`
finding) and which table. That's a diagnosis, not a mystery — read it, fix
the specific thing, re-run from step 1. Don't guess at a cause the way
attempt 3 had to.
