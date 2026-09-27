"""Apply a completed immutable dry-run audit without Gmail or credential reads.

The original audit stays byte-for-byte unchanged. A separate private cursor
binds resumable CAS writes to those exact original bytes and code versions.
Traversal completion is never a claim that unresolved source links are verified.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import time

import source_link_release_audit as audit
import source_link_repair as repairs

EVIDENCE = ('supported', 'unsupported', 'insufficient', 'unreadable', 'thin_evidence', 'out_of_scope')
MUTATIONS = ('clear_attempted', 'cleared', 'cas_conflicts', 'write_failed')


def _hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _validated_plan(raw, database):
    try:
        state = json.loads(raw)
        if type(state['schema']) is not int or state['schema'] != 1:
            raise ValueError('Unsupported audit schema')
        if state['execute'] is not False:
            raise ValueError('Only a dry-run audit can be applied')
        if Path(state['database']).resolve() != database:
            raise ValueError('Audit database mismatch')
        if (state['audit_version'] != _hash(audit.__file__)
                or state['verdict_version'] != _hash(repairs.__file__)):
            raise ValueError('Audit or verdict version mismatch')
        sources = state['sources']
        if not isinstance(sources, list) or type(state['cursor']) is not int or state['cursor'] != len(sources):
            raise ValueError('Audit is incomplete')
        plan, rows, seen_rows, seen_sources = [], [], set(), set()
        counts = {key: 0 for key in EVIDENCE}
        for source in sources:
            uid, gid = source['user_id'], source['source_id']
            if not isinstance(uid, str) or not uid or not isinstance(gid, str) or not gid:
                raise ValueError('Invalid source identity')
            if (uid, gid) in seen_sources:
                raise ValueError('Duplicate source group')
            seen_sources.add((uid, gid))
            snapshots = source['rows']
            if not isinstance(snapshots, list) or not snapshots:
                raise ValueError('Missing source snapshots')
            by_key = {}
            for row in snapshots:
                key = audit._row_key(row)
                if (row['user_id'] != uid or row['source_email_id'] != gid
                        or row['kind'] not in audit.TABLES or not isinstance(row['id'], str) or not row['id']
                        or key in seen_rows):
                    raise ValueError('Invalid or duplicate row identity')
                for field in ('source_subject', 'label', 'child_name'):
                    if row[field] is not None and not isinstance(row[field], str):
                        raise ValueError('Invalid snapshot fields')
                seen_rows.add(key)
                by_key[key] = row
                rows.append(row)
            result = source['result']
            for key in (*EVIDENCE, *MUTATIONS):
                if type(result[key]) is not int or result[key] < 0:
                    raise ValueError('Invalid audit counters')
            if sum(result[key] for key in EVIDENCE) != len(snapshots) or any(result[key] for key in MUTATIONS):
                raise ValueError('Inconsistent dry-run counters')
            actions = source['actions']
            if not isinstance(actions, list) or len(actions) != result['unsupported']:
                raise ValueError('Unsupported actions do not match verdict totals')
            acted = set()
            for action in actions:
                key = (uid, action['kind'], action['row_id'])
                row = by_key.get(key)
                if (not row or key in acted or action['verdict'] != 'unlink' or action['to_id'] != ''
                        or action['from_id'] != gid or action.get('user_id', uid) != uid
                        or action.get('claimed') != (row['source_subject'] or '')
                        or action.get('label') != row['label']):
                    raise ValueError('Action does not match its audited snapshot')
                acted.add(key)
                plan.append((uid, row, action))
            for key in EVIDENCE:
                counts[key] += result[key]
        rows.sort(key=lambda row: (row['user_id'], row['source_email_id'], row['kind'], row['id']))
        if audit._fingerprint(rows) != state['snapshot_fingerprint']:
            raise ValueError('Snapshot fingerprint mismatch')
        return state, plan, counts
    except (KeyError, TypeError, IndexError, json.JSONDecodeError) as exc:
        raise ValueError('Corrupt audit manifest') from exc


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Duplicate JSON key in review decisions')
        result[key] = value
    return result


def _reviewed_plan(review_path, original_hash, plan, *, execute):
    """A heuristic flag never authorizes a write without an explicit review."""
    counts = {'flagged_rows': len(plan), 'approved_repairs': 0, 'preserved_rows': 0,
              'unresolved_rows': 0, 'unreviewed_rows': len(plan)}
    if review_path is None:
        if execute:
            raise ValueError('Execute requires a private review-decisions file')
        return plan, counts, None
    path = Path(review_path).resolve(strict=True)
    repo = Path(__file__).resolve().parent
    if repo in path.parents or not path.is_file() or stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError('Review decisions must be a private file outside the repository (mode 0600)')
    raw = path.read_bytes()
    try:
        review = json.loads(raw, object_pairs_hook=_unique_object)
        if not isinstance(review, dict) or set(review) != {'schema', 'original_bytes_sha256', 'decisions'}:
            raise ValueError('Unknown or missing review manifest keys')
        if type(review['schema']) is not int or review['schema'] != 1:
            raise ValueError('Unsupported review schema')
        if review['original_bytes_sha256'] != original_hash:
            raise ValueError('Review audit hash mismatch: original audit changed')
        if not isinstance(review['decisions'], list):
            raise ValueError('Review decisions must be a list')
        known = {(uid, row['kind'], row['id']) for uid, row, _action in plan}
        decisions = {}
        counter = {'confirmed_mismatch': 'approved_repairs',
                   'keep': 'preserved_rows', 'unresolved': 'unresolved_rows'}
        for decision in review['decisions']:
            if (not isinstance(decision, dict) or set(decision) !=
                    {'user_id', 'kind', 'row_id', 'disposition', 'reason'}):
                raise ValueError('Unknown or missing review decision keys')
            if any(not isinstance(decision[field], str) or not decision[field].strip()
                   for field in decision):
                raise ValueError('Review identity, disposition and reason must be nonblank strings')
            key = (decision['user_id'], decision['kind'], decision['row_id'])
            if key not in known or key in decisions:
                raise ValueError('Unknown or duplicate audited row in review decisions')
            disposition = decision['disposition']
            if disposition not in counter:
                raise ValueError('Unknown review disposition')
            decisions[key] = disposition
            counts[counter[disposition]] += 1
        counts['unreviewed_rows'] = len(plan) - len(decisions)
        approved = [entry for entry in plan if decisions.get(
            (entry[0], entry[1]['kind'], entry[1]['id'])) == 'confirmed_mismatch']
        return approved if execute else plan, counts, hashlib.sha256(raw).hexdigest()
    except (TypeError, KeyError, json.JSONDecodeError) as exc:
        raise ValueError('Corrupt review decisions manifest') from exc


def apply_page(database_path, audit_dir, report_dir, *, execute=False,
               max_rows=100, max_seconds=60, quiet=None, review_decisions=None):
    """Preview flags by default; execute only individually reviewed mismatches.

    The max-rows cap covers consumed actions, not message reads (there are
    none). A clock/quiet boundary leaves the current action unconsumed. A CAS
    conflict is reported and skipped; a DB write error pauses for a later retry.
    """
    if max_rows < 1 or max_seconds <= 0:
        raise ValueError('Budgets must be positive')
    started = time.monotonic()
    database = Path(database_path).resolve(strict=True)
    source_dir = Path(audit_dir).resolve(strict=True)
    output = Path(report_dir).resolve()
    repo = Path(__file__).resolve().parent
    if (output == source_dir or source_dir in output.parents or output in source_dir.parents
            or output == repo or repo in output.parents):
        raise ValueError('Use a distinct private report directory outside audit and repository')
    # Cooperate with the original audit lock, without creating/editing it.
    with open(source_dir / '.lock', 'rb') as source_lock:
        fcntl.flock(source_lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        raw = (source_dir / 'cursor.json').read_bytes()
        original, plan, evidence = _validated_plan(raw, database)
        original_hash = hashlib.sha256(raw).hexdigest()
        plan, review_counts, review_hash = _reviewed_plan(
            review_decisions, original_hash, plan, execute=execute)
        output.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(output, 0o700)
        fd = os.open(output / '.lock', os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, 'w') as output_lock:
            os.fchmod(output_lock.fileno(), 0o600)
            fcntl.flock(output_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            path = output / 'cursor.json'
            binding = {'schema': 1, 'execute': bool(execute), 'database': str(database),
                       'audit_dir': str(source_dir), 'original_bytes_sha256': original_hash,
                       'review_bytes_sha256': review_hash,
                       'apply_version': _hash(__file__)}
            if path.exists():
                cursor = json.loads(path.read_text())
                if any(cursor.get(key) != value for key, value in binding.items()):
                    raise ValueError('Original plan, review decisions, mode, database or apply code changed; use a new report directory')
                if (type(cursor.get('action_cursor')) is not int
                        or not 0 <= cursor['action_cursor'] <= len(plan)
                        or any(type(cursor.get(key)) is not int or cursor[key] < 0 for key in (*MUTATIONS, 'previewed'))):
                    raise ValueError('Corrupt apply cursor')
                consumed = (cursor['cleared'] + cursor['cas_conflicts']
                            if execute else cursor['previewed'])
                if (cursor['action_cursor'] != consumed
                        or (execute and cursor['previewed'])
                        or (not execute and any(cursor[key] for key in MUTATIONS))
                        or cursor['clear_attempted'] != sum(cursor[key] for key in
                            ('cleared', 'cas_conflicts', 'write_failed'))):
                    raise ValueError('Inconsistent apply cursor counters')
            else:
                if any(file.name != '.lock' for file in output.iterdir()):
                    raise ValueError('Report directory is not empty')
                cursor = {**binding, 'action_cursor': 0, 'previewed': 0,
                          **{key: 0 for key in MUTATIONS}}
                audit._save(path, cursor)
            if quiet is None:
                from digest_qa import quiet_window_state
                quiet = lambda: quiet_window_state()[0]
            def allowed():
                return time.monotonic() - started < max_seconds and (not execute or bool(quiet()))
            processed = 0
            stopped = ''
            while cursor['action_cursor'] < len(plan) and processed < max_rows:
                if not allowed():
                    stopped = 'time_or_quiet_window'
                    break
                uid, row, action = plan[cursor['action_cursor']]
                if execute:
                    writer = audit._CASWriter(database, [row], allowed)
                    repairs.apply_repairs(writer, uid, [action], execute=True)
                    if writer.paused:
                        stopped = 'time_or_quiet_window'
                        break
                    # The existing writer increments changed before its
                    # transaction exits. A failed COMMIT is not a clear;
                    # normalize this single-action result without altering
                    # the audit helper whose hash binds live evidence.
                    if writer.failed:
                        writer.changed = writer.conflicts = 0
                    for key, value in (('clear_attempted', writer.attempted), ('cleared', writer.changed),
                                       ('cas_conflicts', writer.conflicts), ('write_failed', writer.failed)):
                        cursor[key] += value
                    if writer.failed:
                        stopped = 'write_failed'
                        audit._save(path, cursor)
                        break
                else:
                    cursor['previewed'] += 1
                cursor['action_cursor'] += 1
                processed += 1
                audit._save(path, cursor)
            remaining = len(plan) - cursor['action_cursor']
            report = {key: cursor[key] for key in (*MUTATIONS, 'previewed')}
            report.update(execute=bool(execute), planned_repairs=len(plan), actions_remaining=remaining,
                          rows_processed_this_page=processed, plan_traversed=(remaining == 0),
                          fully_verified=False, gmail_reads=0,
                          mutation='clear_reviewed_mismatch_email_id_and_subject',
                          original_bytes_sha256=original_hash, review_bytes_sha256=review_hash,
                          coverage_cutoff=original['coverage_cutoff'],
                          stopped_by=stopped or ('row_budget' if remaining else ''),
                          preview_limitation='Preview counts flagged rows, not approvals; execute requires confirmed_mismatch decisions and enforces live applicability by CAS.')
            report.update({'evidence_' + key: value for key, value in evidence.items()})
            report.update(review_counts)
            audit._save(output / 'report.json', report)
            return report
