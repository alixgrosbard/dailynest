"""Frozen audit application never rereads Gmail or guesses replacement sources."""
import json
import hashlib
import sqlite3

import pytest

from source_link_release_audit import run_page
from source_link_audit_apply import apply_page


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / 'store.db'
    with sqlite3.connect(path) as conn:
        conn.executescript('''
        CREATE TABLE users(id TEXT PRIMARY KEY,is_active INTEGER);
        CREATE TABLE pending_events(event_id TEXT PRIMARY KEY,user_id TEXT,title TEXT,
          child_name TEXT,source_email_id TEXT,source_subject TEXT);
        CREATE TABLE action_items(item_id TEXT PRIMARY KEY,user_id TEXT,task TEXT,
          child_name TEXT,source_email_id TEXT,source_subject TEXT);
        INSERT INTO users VALUES ('u1',1),('u2',1),('inactive',0);
        ''')
    return path


def add(path, uid, rid, gid, title='Blue dragon rehearsal'):
    with sqlite3.connect(path) as conn:
        conn.execute('INSERT INTO pending_events VALUES (?,?,?,?,?,?)',
                     (rid, uid, title, 'Ada', gid, 'School details'))


BODY = ('School details', 'Blue dragon rehearsal is on Thursday. Please bring your costumes and shoes to the school hall. Families are invited to watch our special show this week.')
WRONG = ('Lunch menu', 'Our cafeteria serves sandwiches and fruit today. Students may choose milk or water with their meals. Please check your account balance before the next school week begins.')



def completed(db_path, folder, count=2):
    for index in range(count):
        add(db_path, 'u1', f'r{index}', f'm{index}')
    run_page(db_path, folder, lambda uid: lambda gid: WRONG)


def reviewed(folder, decisions=None):
    """Explicitly approve only these synthetic known-wrong test fixtures."""
    path = folder.with_name(folder.name + '-review.json')
    if path.exists() and decisions is None:
        return path
    raw = (folder / 'cursor.json').read_bytes()
    original = json.loads(raw)
    if decisions is None:
        decisions = [{'user_id': source['user_id'], 'kind': action['kind'],
                      'row_id': action['row_id'], 'disposition': 'confirmed_mismatch',
                      'reason': 'Synthetic lunch menu does not describe the rehearsal.'}
                     for source in original['sources'] for action in source['actions']]
    path.write_text(json.dumps({'schema': 1,
        'original_bytes_sha256': hashlib.sha256(raw).hexdigest(), 'decisions': decisions}))
    path.chmod(0o600)
    return path


def edit_cursor(folder, change):
    path = folder / 'cursor.json'
    value = json.loads(path.read_text())
    change(value)
    path.write_text(json.dumps(value))


def test_preview_never_changes_rows_or_original_audit(db_path, tmp_path):
    audit = tmp_path / 'audit'
    completed(db_path, audit)
    before = (audit / 'cursor.json').read_bytes()
    result = apply_page(db_path, audit, tmp_path / 'preview')
    assert result['planned_repairs'] == result['previewed'] == 2
    assert result['cleared'] == result['clear_attempted'] == 0
    assert result['fully_verified'] is False
    assert (audit / 'cursor.json').read_bytes() == before
    with sqlite3.connect(db_path) as conn:
        assert conn.execute('SELECT count(*) FROM pending_events WHERE source_email_id IS NOT NULL').fetchone()[0] == 2


@pytest.mark.parametrize('damage', ['mode', 'incomplete', 'version', 'audit_version', 'fingerprint', 'action', 'duplicate'])
def test_rejects_invalid_or_incomplete_evidence_before_writing(db_path, tmp_path, damage):
    audit = tmp_path / 'audit'
    completed(db_path, audit)
    def corrupt(state):
        if damage == 'mode': state['execute'] = True
        elif damage == 'incomplete': state['cursor'] = 1
        elif damage == 'version': state['verdict_version'] = 'old'
        elif damage == 'audit_version': state['audit_version'] = 'old'
        elif damage == 'fingerprint': state['snapshot_fingerprint'] = 'bad'
        elif damage == 'duplicate': state['sources'][0]['actions'] *= 2
        else: state['sources'][0]['actions'][0]['from_id'] = 'another-source'
    edit_cursor(audit, corrupt)
    with pytest.raises(ValueError):
        apply_page(db_path, audit, tmp_path / 'apply', execute=True, review_decisions=reviewed(audit), quiet=lambda: True)
    with sqlite3.connect(db_path) as conn:
        assert conn.execute('SELECT count(*) FROM pending_events WHERE source_email_id IS NOT NULL').fetchone()[0] == 2


def test_bound_pages_and_resume_do_not_repeat_writes(db_path, tmp_path):
    audit, output = tmp_path / 'audit', tmp_path / 'apply'
    completed(db_path, audit)
    first = apply_page(db_path, audit, output, execute=True, review_decisions=reviewed(audit), max_rows=1, quiet=lambda: True)
    assert first['cleared'] == 1 and first['actions_remaining'] == 1
    second = apply_page(db_path, audit, output, execute=True, review_decisions=reviewed(audit), max_rows=1, quiet=lambda: True)
    assert second['cleared'] == second['clear_attempted'] == 2
    assert second['actions_remaining'] == 0
    again = apply_page(db_path, audit, output, execute=True, review_decisions=reviewed(audit), quiet=lambda: True)
    assert again['cleared'] == 2 and again['rows_processed_this_page'] == 0


def test_quiet_pause_keeps_action_unconsumed_and_concurrent_edit_conflicts(db_path, tmp_path):
    audit, output = tmp_path / 'audit', tmp_path / 'apply'
    completed(db_path, audit)
    first = apply_page(db_path, audit, output, execute=True, review_decisions=reviewed(audit), quiet=lambda: False)
    assert first['clear_attempted'] == 0 and first['actions_remaining'] == 2
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE pending_events SET source_email_id='new' WHERE event_id='r0'")
    second = apply_page(db_path, audit, output, execute=True, review_decisions=reviewed(audit), quiet=lambda: True)
    assert second['cleared'] == 1 and second['cas_conflicts'] == 1
    assert second['fully_verified'] is False
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT source_email_id FROM pending_events WHERE event_id='r0'").fetchone()[0] == 'new'


def test_original_plan_bytes_are_frozen_on_resume(db_path, tmp_path):
    audit, output = tmp_path / 'audit', tmp_path / 'apply'
    completed(db_path, audit)
    apply_page(db_path, audit, output, execute=True, review_decisions=reviewed(audit), max_rows=1, quiet=lambda: True)
    path = audit / 'cursor.json'
    path.write_bytes(path.read_bytes() + b'\n')
    with pytest.raises(ValueError, match='changed'):
        apply_page(db_path, audit, output, execute=True, review_decisions=reviewed(audit), quiet=lambda: True)


def test_unreadable_and_insufficient_are_reported_unresolved(db_path, tmp_path):
    add(db_path, 'u1', 'r0', 'm0')
    add(db_path, 'u1', 'r1', 'm1', title='Reminder')
    audit = tmp_path / 'audit'
    run_page(db_path, audit, lambda uid: lambda gid: None if gid == 'm0' else BODY)
    result = apply_page(db_path, audit, tmp_path / 'apply', execute=True, review_decisions=reviewed(audit), quiet=lambda: True)
    assert result['evidence_unreadable'] == result['evidence_insufficient'] == 1
    assert result['planned_repairs'] == result['cleared'] == 0
    assert result['fully_verified'] is False


def test_quiet_window_ending_between_writes_resumes_without_reapplying(db_path, tmp_path):
    audit, output = tmp_path / 'audit', tmp_path / 'apply'
    completed(db_path, audit)
    def before_any_clear():
        with sqlite3.connect(db_path) as conn:
            return conn.execute('SELECT count(*) FROM pending_events WHERE source_email_id IS NULL').fetchone()[0] == 0
    first = apply_page(db_path, audit, output, execute=True, review_decisions=reviewed(audit), quiet=before_any_clear)
    assert first['cleared'] == 1 and first['actions_remaining'] == 1
    second = apply_page(db_path, audit, output, execute=True, review_decisions=reviewed(audit), quiet=lambda: True)
    assert second['cleared'] == 2 and second['cas_conflicts'] == 0


def test_execute_cannot_reuse_preview_cursor_or_another_database(db_path, tmp_path):
    audit, preview = tmp_path / 'audit', tmp_path / 'preview'
    completed(db_path, audit)
    apply_page(db_path, audit, preview)
    with pytest.raises(ValueError, match='mode'):
        apply_page(db_path, audit, preview, execute=True, review_decisions=reviewed(audit), quiet=lambda: True)
    other = tmp_path / 'other.db'
    other.touch()
    with pytest.raises(ValueError, match='database'):
        apply_page(other, audit, tmp_path / 'apply', execute=True, review_decisions=reviewed(audit), quiet=lambda: True)


def test_cli_has_no_source_recheck_or_send_and_defaults_to_preview(db_path, tmp_path, monkeypatch, capsys):
    import source_link_repair
    from scripts import apply_source_links_audit as cli
    audit = tmp_path / 'audit'
    completed(db_path, audit)
    monkeypatch.setattr(source_link_repair, 'plan_content_repairs',
                        lambda *a, **kw: pytest.fail('Apply tried to reevaluate source'))
    result = cli.main(['--database', str(db_path), '--audit-dir', str(audit),
                       '--report-dir', str(tmp_path / 'preview')])
    assert result == 0
    report = json.loads(capsys.readouterr().out)
    assert report['execute'] is False and report['gmail_reads'] == 0
    assert report['clear_attempted'] == 0


def test_corrupt_action_progress_cannot_skip_repairs(db_path, tmp_path):
    audit, output = tmp_path / 'audit', tmp_path / 'apply'
    completed(db_path, audit)
    apply_page(db_path, audit, output, execute=True, review_decisions=reviewed(audit), max_rows=1, quiet=lambda: True)
    edit_cursor(output, lambda state: state.update(action_cursor=2))
    with pytest.raises(ValueError, match='cursor'):
        apply_page(db_path, audit, output, execute=True, review_decisions=reviewed(audit), quiet=lambda: True)


def test_commit_failure_is_not_counted_as_clear_and_resumes_same_action(db_path, tmp_path, monkeypatch):
    from contextlib import contextmanager
    import source_link_release_audit as original_helper
    audit, output = tmp_path / 'audit', tmp_path / 'apply'
    completed(db_path, audit, count=1)
    real_connection = original_helper._connection
    @contextmanager
    def commit_failure(path, write=False):
        conn = sqlite3.connect(path)
        try:
            yield conn
            conn.rollback()
            raise sqlite3.OperationalError('Simulated commit failure')
        finally:
            conn.close()
    monkeypatch.setattr(original_helper, '_connection', commit_failure)
    failed = apply_page(db_path, audit, output, execute=True, review_decisions=reviewed(audit), quiet=lambda: True)
    assert failed['cleared'] == 0
    assert failed['write_failed'] == 1 and failed['actions_remaining'] == 1
    with sqlite3.connect(db_path) as conn:
        assert conn.execute('SELECT source_email_id FROM pending_events').fetchone()[0] == 'm0'
    monkeypatch.setattr(original_helper, '_connection', real_connection)
    retried = apply_page(db_path, audit, output, execute=True, review_decisions=reviewed(audit), quiet=lambda: True)
    assert retried['cleared'] == 1 and retried['clear_attempted'] == 2
    assert retried['actions_remaining'] == 0


def test_execute_requires_review_manifest_before_any_write(db_path, tmp_path):
    audit = tmp_path / 'audit'
    completed(db_path, audit)
    with pytest.raises(ValueError, match='review-decisions'):
        apply_page(db_path, audit, tmp_path / 'apply', execute=True, quiet=lambda: True)
    assert not (tmp_path / 'apply').exists()
    with sqlite3.connect(db_path) as conn:
        assert conn.execute('SELECT COUNT(*) FROM pending_events WHERE source_email_id IS NOT NULL').fetchone()[0] == 2


def test_only_confirmed_mismatches_write_keep_unresolved_and_unreviewed_survive(db_path, tmp_path):
    audit = tmp_path / 'audit'
    completed(db_path, audit, count=4)
    original = (audit / 'cursor.json').read_bytes()
    decisions = [{'user_id': 'u1', 'kind': 'event', 'row_id': f'r{index}',
                  'disposition': disposition, 'reason': reason}
                 for index, disposition, reason in [
                     (0, 'confirmed_mismatch', 'Reviewed cafeteria body; this is a rehearsal item.'),
                     (1, 'keep', 'The registration attachment is the relevant source.'),
                     (2, 'unresolved', 'The linked attachment could not be inspected.')]]
    review = reviewed(audit, decisions)
    preview = apply_page(db_path, audit, tmp_path / 'preview', review_decisions=review)
    assert preview['previewed'] == preview['flagged_rows'] == 4
    assert preview['approved_repairs'] == 1
    result = apply_page(db_path, audit, tmp_path / 'apply', execute=True,
                        review_decisions=review, quiet=lambda: True)
    assert result['flagged_rows'] == 4
    assert result['approved_repairs'] == result['preserved_rows'] == 1
    assert result['unresolved_rows'] == result['unreviewed_rows'] == 1
    assert result['planned_repairs'] == result['clear_attempted'] == result['cleared'] == 1
    assert result['actions_remaining'] == 0 and result['plan_traversed']
    assert result['fully_verified'] is False
    assert result['review_bytes_sha256'] == hashlib.sha256(review.read_bytes()).hexdigest()
    assert (audit / 'cursor.json').read_bytes() == original
    with sqlite3.connect(db_path) as conn:
        assert conn.execute('SELECT event_id,source_email_id FROM pending_events ORDER BY event_id').fetchall() == [
            ('r0', None), ('r1', 'm1'), ('r2', 'm2'), ('r3', 'm3')]


def test_empty_review_manifest_approves_nothing(db_path, tmp_path):
    audit = tmp_path / 'audit'
    completed(db_path, audit)
    review = reviewed(audit, [])
    result = apply_page(db_path, audit, tmp_path / 'apply', execute=True,
                        review_decisions=review, quiet=lambda: True)
    assert result['flagged_rows'] == result['unreviewed_rows'] == 2
    assert result['approved_repairs'] == result['cleared'] == result['clear_attempted'] == 0
    assert result['fully_verified'] is False


@pytest.mark.parametrize('damage', [
    'unknown-row', 'wrong-user', 'wrong-kind', 'duplicate-row', 'blank-reason',
    'unknown-disposition', 'unknown-top-key', 'unknown-decision-key',
    'missing-reason', 'audit-hash', 'duplicate-json-key', 'public-file',
])
def test_invalid_review_fails_closed_before_writing(db_path, tmp_path, damage):
    audit = tmp_path / 'audit'
    completed(db_path, audit)
    review = reviewed(audit)
    data = json.loads(review.read_text())
    first = data['decisions'][0]
    if damage == 'unknown-row': first['row_id'] = 'absent'
    elif damage == 'wrong-user': first['user_id'] = 'u2'
    elif damage == 'wrong-kind': first['kind'] = 'action'
    elif damage == 'duplicate-row': data['decisions'].append(dict(first))
    elif damage == 'blank-reason': first['reason'] = ' \n '
    elif damage == 'unknown-disposition': first['disposition'] = 'unsupported'
    elif damage == 'unknown-top-key': data['approve_all'] = True
    elif damage == 'unknown-decision-key': first['approved'] = True
    elif damage == 'missing-reason': first.pop('reason')
    elif damage == 'audit-hash': data['original_bytes_sha256'] = '0' * 64
    review.write_text(json.dumps(data))
    if damage == 'duplicate-json-key':
        review.write_text(review.read_text().replace('"schema": 1', '"schema": 1, "schema": 1'))
    elif damage == 'public-file':
        review.chmod(0o644)
    with pytest.raises(ValueError):
        apply_page(db_path, audit, tmp_path / 'apply', execute=True,
                    review_decisions=review, quiet=lambda: True)
    assert not (tmp_path / 'apply').exists()
    with sqlite3.connect(db_path) as conn:
        assert conn.execute('SELECT COUNT(*) FROM pending_events WHERE source_email_id IS NOT NULL').fetchone()[0] == 2


@pytest.mark.parametrize('change', ['whitespace', 'disposition'])
def test_changed_review_bytes_are_rejected_on_resume(db_path, tmp_path, change):
    audit, output = tmp_path / 'audit', tmp_path / 'apply'
    completed(db_path, audit)
    review = reviewed(audit)
    first = apply_page(db_path, audit, output, execute=True, review_decisions=review,
                        max_rows=1, quiet=lambda: True)
    assert first['cleared'] == 1
    if change == 'whitespace':
        review.write_bytes(review.read_bytes() + b'\n')
    else:
        data = json.loads(review.read_text())
        data['decisions'][1]['disposition'] = 'keep'
        review.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='review decisions.*changed'):
        apply_page(db_path, audit, output, execute=True,
                    review_decisions=review, quiet=lambda: True)
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT source_email_id FROM pending_events WHERE event_id='r1'").fetchone()[0] == 'm1'


def test_cli_execute_requires_review_manifest(db_path, tmp_path, capsys):
    from scripts import apply_source_links_audit as cli
    audit = tmp_path / 'audit'
    completed(db_path, audit)
    code = cli.main(['--database', str(db_path), '--audit-dir', str(audit),
                     '--report-dir', str(tmp_path / 'apply'), '--execute'])
    assert code == 1
    assert json.loads(capsys.readouterr().err)['report_written'] is False
    assert not (tmp_path / 'apply').exists()


def test_review_identity_separates_same_row_id_across_users_and_kinds(db_path, tmp_path):
    audit = tmp_path / 'audit'
    add(db_path, 'u1', 'same-id', 'm0')
    add(db_path, 'u2', 'same-id-other-user', 'm1')
    with sqlite3.connect(db_path) as conn:
        conn.execute('INSERT INTO action_items VALUES (?,?,?,?,?,?)',
                     ('same-id', 'u1', 'Blue dragon rehearsal', 'Ada', 'm2', 'School details'))
    run_page(db_path, audit, lambda uid: lambda gid: WRONG)
    review = reviewed(audit, [{'user_id': 'u1', 'kind': 'action', 'row_id': 'same-id',
                              'disposition': 'confirmed_mismatch',
                              'reason': 'Reviewed this action source: unrelated cafeteria menu.'}])
    result = apply_page(db_path, audit, tmp_path / 'apply', execute=True,
                        review_decisions=review, quiet=lambda: True)
    assert result['flagged_rows'] == 3
    assert result['approved_repairs'] == result['cleared'] == 1
    assert result['unreviewed_rows'] == 2
    with sqlite3.connect(db_path) as conn:
        assert conn.execute('SELECT source_email_id FROM action_items').fetchone()[0] is None
        assert conn.execute('SELECT source_email_id FROM pending_events ORDER BY source_email_id').fetchall() == [('m0',), ('m1',)]


def test_cli_passes_explicit_private_review_manifest(db_path, tmp_path, capsys, monkeypatch):
    from scripts import apply_source_links_audit as cli
    import digest_qa
    monkeypatch.setattr(digest_qa, 'quiet_window_state', lambda: (True, 'test'))
    audit = tmp_path / 'audit'
    completed(db_path, audit)
    review = reviewed(audit, [{'user_id': 'u1', 'kind': 'event', 'row_id': 'r1',
                              'disposition': 'confirmed_mismatch',
                              'reason': 'Reviewed source contains only an unrelated lunch menu.'}])
    code = cli.main(['--database', str(db_path), '--audit-dir', str(audit),
                     '--report-dir', str(tmp_path / 'apply'), '--execute',
                     '--review-decisions', str(review)])
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report['cleared'] == report['approved_repairs'] == report['unreviewed_rows'] == 1
