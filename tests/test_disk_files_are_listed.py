"""No new file may quietly appear beside the database on the Render disk.

A file next to dailynest.db (or under /var/data, or in the temp folder)
pins the web service to that one disk: Render must stop the old box before
starting the new one, so every deploy takes the site down, and a second web
instance or a separate letter worker cannot see the file at all.
docs/postgres/DISK_FILES_INVENTORY.md is the plan for moving them all off;
this test is its step 1, the guard that keeps the list true. Same idea as
tests/test_flag_registry_is_honest.py.

It fails when:
  (a) a module uses a disk-location marker and is not on ALLOWLIST below --
      add it to docs/postgres/DISK_FILES_INVENTORY.md AND to ALLOWLIST, or
      better, keep the state in the `app_state` table (see app_state.py);
  (b) a module on ALLOWLIST no longer uses any marker -- the feature moved
      off the disk, so remove the stale entry;
  (c) an allowlisted module is not named in the inventory document (except
      the ones that only own the path to the database itself).

The scan is static and best effort: it reads each module's syntax tree (so a
docstring or comment that merely mentions /var/data does not count) and
looks for the markers in MARKERS. It cannot see a path assembled some other
way, which is why the inventory is still a document a person keeps honest.
"""

import ast
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INVENTORY = os.path.join(ROOT, 'docs', 'postgres', 'DISK_FILES_INVENTORY.md')

# Application code lives at the top level and in a couple of subfolders.
# Tests, one-off scripts and migrations are not application code.
SKIP_DIRS = {'tests', 'scripts', 'migrations', 'data', '__pycache__',
             'node_modules'}

# Calls that resolve a folder on the disk or in the temp directory.
MARKER_CALLS = {
    'gettempdir', 'shadow_artifact_dir', '_marker_dir', '_disk_dir',
    '_expire_marker_dir',
}
# Substrings of a string constant that name a disk location.
MARKER_ENV = 'DATABASE_PATH'
MARKER_VAR_DATA = '/var/data'
MARKER_TMP_PREFIX = '/tmp/'

OWNS_DB = 'owns the database path'

ALLOWLIST = {
    # -- the database itself ------------------------------------------------
    'database.py': OWNS_DB + ' (SQLite file); goes away at the Postgres cutover',
    'letter_facts_eval.py':
        'the letter facts check (a development harness, never run by the web '
        'service): points each case\'s build at a temporary folder so nothing '
        'it writes lands beside the real database (inventory: already covered '
        'elsewhere)',
    'verified_reader_exam.py':
        'the verified reader\'s fixed exam (a development harness, never run '
        'by the web service): points each run at a temporary folder so '
        'nothing it writes lands beside the real database (inventory: '
        'already covered elsewhere)',
    'writer_path_bench.py':
        'the writer benchmark\'s customer-path runner (a development harness '
        'started by hand, never run by the web service): points each run at '
        'a temporary folder so nothing it writes lands beside the real '
        'database (inventory: already covered elsewhere)',
    'attachment_transcripts.py':
        'opens the SQLite file by path for a user-email lookup; goes with '
        'the Postgres cutover (inventory: the database itself)',
    'backup_service.py':
        'snapshots the SQLite file to R2 (inventory: off-site backup)',
    # -- real state on the disk (inventory: "Real state") --------------------
    'school_calendar_search.py':
        'reads the old school_calendar_searches.json / '
        'school_calendar_search_last.json / run-now and day dot-files once to '
        'migrate them into app_state; delete after the deploy that moved '
        'them has run',
    'grader_capture.py':
        'grader_captures/ beside the database: pilot letters\' source emails '
        'for the offline grader, kept off R2 on purpose (inventory: reports)',
    'web_server.py':
        '/tmp/dailynest_scheduler.lock (inventory: scheduler lock)',
    'letter_ledger_engine.py':
        'ledger memory moved to app_state (old files read once); run '
        'reports go to R2 via report_store; this folder is only the fallback when the R2 env vars are not set, and the legacy read (inventory: letter ledger)',
    'letter_ledger_shadow.py':
        'journal SQLite works in the temp folder and is snapshotted to R2 '
        'after each run; run reports go to R2 via report_store; this folder is only the fallback when the R2 env vars are not set, and the legacy read; also opens the database read-only by '
        'path (inventory: letter ledger)',
    # -- moved to app_state; the old dot-file is read once to carry it in ----
    'board_sweep.py':
        'reads the old board_sweep_state.json once to migrate it into '
        'app_state; state_path() also stays because board_tidy.py reads its '
        'own old state file from the same folder once, to migrate it '
        '(inventory: board sweep, board tidy)',
    'letter_outage_pager.py':
        'reads the old letter_outage_pager.json once to migrate it into '
        'app_state (its lock is now a database lease); delete after the '
        'deploy that moved it has run (inventory: letter outage pager)',
    'source_link_cleanup.py':
        'reads the old .source_link_cleanup_cursor.json / run-now / day '
        'dot-files once to migrate them into app_state; delete after the '
        'deploy that moved them has run',
    'waitlist_launch_state.py':
        'reads the old waitlist_launch_sent.json once to migrate it into '
        'app_state; delete after the deploy that moved it has run',
    'digest_recovery.py':
        'reads the old .digest_recovery_run_now dot-file once to migrate it '
        'into app_state; delete after the deploy that moved it has run',
    'coverage_sweep.py':
        'reads the old .coverage_sweep_run_now / .coverage_sweep_day '
        'dot-files once to migrate them into app_state; delete after the '
        'deploy that moved them has run',
    'dress_rehearsal.py':
        'reads the old .dress_rehearsal_run_now / .dress_rehearsal_claimed '
        'dot-files once to migrate them into app_state; delete after the '
        'deploy that moved them has run',
    'drip_scheduler.py':
        'reads the old .drip_backlog_expire_now dot-file once to migrate it '
        'into app_state; delete after the deploy that moved it has run',
    'parked_letter_edit.py':
        'reads an old parked_rows/<hold>.json once to migrate it into '
        'app_state; delete after the deploy that moved it has run '
        '(inventory: fix a parked letter\'s rows)',
    'blog_live.py':
        'reads the old blog_overlay.json once to migrate it into app_state; '
        'delete after the deploy that moved it has run (inventory: blog '
        'posts published without a deploy)',
    'school_location.py':
        'reads the old school ZIP overlay JSON once to migrate it into '
        'app_state; delete after the deploy that moved it has run '
        '(inventory: weather, school placed by hand)',
    'weather_line.py':
        'reads the old weather_zip_points.json cache once to migrate it into '
        'app_state; delete after the deploy that moved it has run '
        '(inventory: weather forecast points)',
    # -- reports and caches (inventory: "Reports Alix reads", "Caches") ------
    'oneshot_digest.py':
        'shadow copies: reports go to R2 via report_store; this folder is only the fallback when the R2 env vars are not set, and the legacy read; shadow_artifact_dir() also names the folder '
        'other modules read their old dot-files from once (inventory: '
        'Digest 2.0 shadow copies)',
    'simple_letter.py':
        'simple letter test runs: the run artifact (and its source ledger) '
        'goes to R2 via report_store beside the shadow copies; this folder '
        'is only the fallback when the R2 env vars are not set (inventory: '
        'Digest 2.0 shadow copies)',
    'verified_reader.py':
        'verified reader shadow runs: the run report and scrubbed store '
        'snapshot go to R2 via report_store beside the shadow copies; this '
        'folder is only the fallback when the R2 env vars are not set '
        '(inventory: Digest 2.0 shadow copies)',
    'digest_policy_gate.py':
        'reports: reports go to R2 via report_store; this folder is only the fallback when the R2 env vars are not set, and the legacy read; nightly claims moved to app_state (old claim files '
        'read once) (inventory: four-policy nightly gate)',
}


def _is_docstring(node, parents):
    parent = parents.get(id(node))
    if not isinstance(parent, ast.Expr):
        return False
    owner = parents.get(id(parent))
    return (isinstance(owner, (ast.Module, ast.ClassDef, ast.FunctionDef,
                               ast.AsyncFunctionDef))
            and owner.body and owner.body[0] is parent)


def _markers_in(path):
    with open(path, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=path)
    parents = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parents[id(child)] = parent
    found = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                and not _is_docstring(node, parents)):
            if MARKER_ENV in node.value:
                found.add(MARKER_ENV)
            if MARKER_VAR_DATA in node.value:
                found.add(MARKER_VAR_DATA)
            if node.value.startswith(MARKER_TMP_PREFIX):
                found.add(MARKER_TMP_PREFIX)
        elif isinstance(node, ast.Call):
            func = node.func
            name = (func.id if isinstance(func, ast.Name)
                    else func.attr if isinstance(func, ast.Attribute) else None)
            if name in MARKER_CALLS:
                found.add(name + '(')
    return found


def _scan():
    hits = {}
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS and not d.startswith('.')]
        for name in filenames:
            if not name.endswith('.py'):
                continue
            path = os.path.join(dirpath, name)
            markers = _markers_in(path)
            if markers:
                rel = os.path.relpath(path, ROOT).replace(os.sep, '/')
                hits[rel] = markers
    return hits


def test_every_module_that_uses_the_disk_is_listed():
    unlisted = {m: sorted(k) for m, k in _scan().items() if m not in ALLOWLIST}
    assert not unlisted, (
        'These modules touch the Render disk (or the temp folder) and are not '
        'on the allowlist: %s. A file beside the database pins the web '
        'service to its disk and makes every deploy stop the old box first. '
        'Add a row to docs/postgres/DISK_FILES_INVENTORY.md and an entry to '
        'ALLOWLIST in tests/test_disk_files_are_listed.py, or store the state '
        'in the app_state table instead (see app_state.py).' % unlisted)


def test_the_allowlist_has_no_stale_entries():
    hits = _scan()
    stale = sorted(m for m in ALLOWLIST if m not in hits)
    assert not stale, (
        'These modules are on the allowlist but no longer use a disk '
        'marker, so the file moved off the disk: %s. Remove them from '
        'ALLOWLIST here and mark them moved in '
        'docs/postgres/DISK_FILES_INVENTORY.md.' % stale)


def test_every_allowlisted_module_is_named_in_the_inventory():
    with open(INVENTORY, encoding='utf-8') as f:
        doc = f.read()
    missing = sorted(
        m for m, why in ALLOWLIST.items()
        if not why.startswith(OWNS_DB) and os.path.basename(m) not in doc)
    assert not missing, (
        'docs/postgres/DISK_FILES_INVENTORY.md does not mention: %s. Add a '
        'row for each so the plan for moving off the disk stays complete.'
        % missing)


def test_the_guard_actually_sees_a_planted_file_use(tmp_path):
    """A guard that finds nothing proves nothing: prove it fires."""
    planted = tmp_path / 'planted.py'
    planted.write_text(
        '"""Mentions /var/data/x only in prose."""\n'
        'import os\n'
        'PATH = os.environ.get("DATABASE_PATH")\n'
        'def f():\n'
        '    return _marker_dir()\n')
    assert _markers_in(str(planted)) == {'DATABASE_PATH', '_marker_dir('}
    prose = tmp_path / 'prose.py'
    prose.write_text('"""Lives in /var/data/x."""\n# DATABASE_PATH gettempdir()\n')
    assert _markers_in(str(prose)) == set()
