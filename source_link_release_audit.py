"""Bounded, resumable SQLite release audit. No sends, schedules, or new policy.

Each report directory is one immutable coverage snapshot and one mode. Use a
new directory for a fresh pass or to execute after a dry run. Artifacts contain
private row evidence, never email bodies; stdout should contain report counts
only. Sources unresolved by the existing content test remain unresolved.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
from datetime import datetime, timezone
from contextlib import contextmanager

import source_link_repair as repairs

TABLES = {'event': ('pending_events', 'event_id', 'title'),
          'action': ('action_items', 'item_id', 'task')}
COUNTS = ('supported', 'unsupported', 'insufficient', 'unreadable',
          'thin_evidence', 'out_of_scope', 'clear_attempted', 'cleared',
          'cas_conflicts', 'write_failed')


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'))


def _fingerprint(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


@contextmanager
def _connection(path, write=False):
    conn = sqlite3.connect(Path(path).resolve().as_uri() + ('?mode=rw' if write else '?mode=ro'),
                           uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def _inventory(path):
    rows = []
    with _connection(path) as conn:
        for kind, (table, key, label) in TABLES.items():
            rows.extend(dict(row, kind=kind) for row in conn.execute(
                f'SELECT r.{key} AS id,r.user_id,r.{label} AS label,r.child_name,'
                f'r.source_email_id,r.source_subject FROM {table} r '
                'JOIN users u ON u.id=r.user_id WHERE u.is_active=1 '
                "AND trim(coalesce(r.source_email_id,''))<>''"))
    return sorted(rows, key=lambda row: (row['user_id'], row['source_email_id'], row['kind'], row['id']))


def _row_key(row):
    return (row['user_id'], row['kind'], row['id'])


def _save(path, data):
    temporary = path.with_suffix('.tmp')
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(data, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    os.chmod(path, 0o600)


class _CASWriter:
    """Existing apply_repairs uses this writer; only audited unlink CAS allowed.

    Clear both disproven source fields: retaining the wrong subject would turn
    the broken direct link into a search for that same unrelated email. Item
    title, child, date, description and visibility remain unchanged.
    """
    def __init__(self, path, rows, allowed):
        self.path, self.allowed = path, allowed
        self.rows = {_row_key(row): row for row in rows}
        self.attempted = self.changed = self.conflicts = self.failed = 0
        self.paused = False

    def set_row_source_email_id(self, kind, row_id, gmail_id, user_id=''):
        if gmail_id:
            self.failed += 1
            return False
        if not self.allowed():
            self.paused = True
            return False
        row = self.rows.get((user_id, kind, row_id))
        if not row:
            self.conflicts += 1
            return False
        table, key, label = TABLES[kind]
        self.attempted += 1
        try:
            with _connection(self.path, write=True) as conn:
                conn.execute('BEGIN IMMEDIATE')
                if not self.allowed():
                    self.paused = True
                    return False
                updated = conn.execute(
                    f'UPDATE {table} SET source_email_id=NULL,source_subject=NULL WHERE {key}=? AND user_id=? '
                    "AND coalesce(source_email_id,'')=? AND coalesce(source_subject,'')=? "
                    f"AND coalesce({label},'')=? AND coalesce(child_name,'')=? "
                    'AND EXISTS(SELECT 1 FROM users WHERE id=? AND is_active=1)',
                    (row_id, user_id, row['source_email_id'], row.get('source_subject') or '',
                     row.get('label') or '', row.get('child_name') or '', user_id))
                if updated.rowcount:
                    self.changed += 1
                    return True
                self.conflicts += 1
                return False
        except sqlite3.Error:
            self.failed += 1
            return False


def run_page(database_path, report_dir, body_reader, *, max_sources=100,
             max_seconds=60, execute=False, quiet=None):
    """Visit at most max_sources distinct (user,source) groups in this page.

    body_reader(user_id) returns a Gmail read callable, or None. No mailbox
    search, mail sending, existing cleanup markers, or subject repair is used.
    An interrupted evaluated source resumes from its saved verdict, not a new
    Gmail read. A completed pass is coverage only, never proof of correctness.
    """
    if max_sources < 1 or max_seconds <= 0:
        raise ValueError('Budgets must be positive')
    db_path = Path(database_path).resolve(strict=True)
    folder = Path(report_dir).resolve()
    repo = Path(__file__).resolve().parent
    if folder == repo or repo in folder.parents:
        raise ValueError('Private report directory must be outside the repository')
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(folder, 0o700)
    lock_fd = os.open(folder / '.lock', os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(lock_fd, 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return _run_locked(db_path, folder, body_reader, max_sources,
                           max_seconds, execute, quiet)


def _run_locked(db_path, folder, body_reader, max_sources, max_seconds, execute, quiet):
    started = time.monotonic()
    if quiet is None:
        from digest_qa import quiet_window_state
        quiet = lambda: quiet_window_state()[0]
    def allowed():
        return time.monotonic() - started < max_seconds and (not execute or bool(quiet()))
    version = hashlib.sha256(Path(repairs.__file__).read_bytes()).hexdigest()
    audit_version = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    state_path = folder / 'cursor.json'
    if state_path.exists():
        state = json.loads(state_path.read_text())
        if state['execute'] != bool(execute):
            raise ValueError('Audit mode differs; use a new report directory')
        if (state['database'] != str(db_path) or state['verdict_version'] != version
                or state.get('audit_version') != audit_version):
            raise ValueError('Database or verdict version changed; start a fresh report directory')
    else:
        rows = _inventory(db_path)
        groups = {}
        for row in rows:
            groups.setdefault((row['user_id'], row['source_email_id']), []).append(row)
        state = {'schema': 1, 'database': str(db_path), 'execute': bool(execute),
                 'coverage_cutoff': datetime.now(timezone.utc).isoformat(),
                 'snapshot_fingerprint': _fingerprint(rows), 'verdict_version': version,
                 'audit_version': audit_version,
                 'cursor': 0, 'sources': [{'user_id': uid, 'source_id': gid, 'rows': grouped}
                                        for (uid, gid), grouped in groups.items()]}
        _save(state_path, state)
    original = {_row_key(row): row for source in state['sources'] for row in source['rows']}
    readers = {}
    visited_this_page = reads_this_page = 0
    while state['cursor'] < len(state['sources']) and visited_this_page < max_sources and allowed():
        source = state['sources'][state['cursor']]
        uid, gid = source['user_id'], source['source_id']
        if 'result' not in source:
            current = {_row_key(row): row for row in _inventory(db_path)}
            rows = [row for row in source['rows'] if current.get(_row_key(row)) == row]
            skipped = len(source['rows']) - len(rows)
            got = None
            if rows:
                try:
                    if uid not in readers:
                        readers[uid] = body_reader(uid)
                    if not allowed():
                        break
                    if readers[uid]:
                        reads_this_page += 1
                        got = readers[uid](gid)
                except Exception:
                    # Never persist/log provider errors (may contain tokens).
                    got = None
            actions, stats = repairs.plan_content_repairs(rows, lambda source_id: got, max_ids=1)
            stats['out_of_scope'] += skipped
            source['result'] = {key: stats.get(key, 0) for key in COUNTS}
            source['actions'] = actions
            # Persist evidence BEFORE changes. Resume never re-fetches a
            # source just because execution was interrupted between writes.
            _save(state_path, state)
        if execute and source['actions']:
            while source.get('action_cursor', 0) < len(source['actions']) and allowed():
                action_index = source.get('action_cursor', 0)
                writer = _CASWriter(db_path, source['rows'], allowed)
                repairs.apply_repairs(writer, uid, [source['actions'][action_index]], execute=True)
                # A quiet/time boundary is a pause, not a consumed repair.
                # If no CAS reached the database, resume this same action.
                if writer.paused:
                    break
                for key, value in (('clear_attempted', writer.attempted), ('cleared', writer.changed),
                                   ('cas_conflicts', writer.conflicts), ('write_failed', writer.failed)):
                    source['result'][key] += value
                source['action_cursor'] = action_index + 1
                _save(state_path, state)
            if source.get('action_cursor', 0) < len(source['actions']):
                break
        state['cursor'] += 1
        visited_this_page += 1
        _save(state_path, state)
    counts = {key: sum(source.get('result', {}).get(key, 0) for source in state['sources'])
              for key in COUNTS}
    current = _inventory(db_path)
    uncovered = sum(original.get(_row_key(row)) != row for row in current)
    total_rows = len(original)
    exhausted = state['cursor'] == len(state['sources'])
    report = {**counts, 'execute': bool(execute), 'coverage_cutoff': state['coverage_cutoff'],
              'snapshot_fingerprint': state['snapshot_fingerprint'], 'verdict_version': version,
              'audit_version': audit_version,
              'mutation': 'clear_unsupported_email_id_and_subject',
              'total_rows': total_rows, 'total_sources': len(state['sources']),
              'sources_visited': state['cursor'], 'sources_left': len(state['sources']) - state['cursor'],
              'sources_processed_this_page': visited_this_page, 'gmail_reads_this_page': reads_this_page,
              'all_sources_visited': exhausted, 'current_uncovered_rows': uncovered,
              'fully_supported': exhausted and not uncovered and counts['supported'] == total_rows,
              'stopped_by': '' if exhausted else ('source_budget' if visited_this_page >= max_sources else 'time_or_quiet_window')}
    _save(folder / 'report.json', report)
    return report
