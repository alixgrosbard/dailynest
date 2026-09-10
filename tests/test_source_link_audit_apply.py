"""Frozen audit application never rereads Gmail or guesses replacement sources."""
import json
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
        apply_page(db_path, audit, tmp_path / 'apply', execute=True, quiet=lambda: True)
    with sqlite3.connect(db_path) as conn:
        assert conn.execute('SELECT count(*) FROM pending_events WHERE source_email_id IS NOT NULL').fetchone()[0] == 2


def test_bound_pages_and_resume_do_not_repeat_writes(db_path, tmp_path):
    audit, output = tmp_path / 'audit', tmp_path / 'apply'
    completed(db_path, audit)
    first = apply_page(db_path, audit, output, execute=True, max_rows=1, quiet=lambda: True)
    assert first['cleared'] == 1 and first['actions_remaining'] == 1
    second = apply_page(db_path, audit, output, execute=True, max_rows=1, quiet=lambda: True)
    assert second['cleared'] == second['clear_attempted'] == 2
    assert second['actions_remaining'] == 0
    again = apply_page(db_path, audit, output, execute=True, quiet=lambda: True)
    assert again['cleared'] == 2 and again['rows_processed_this_page'] == 0


def test_quiet_pause_keeps_action_unconsumed_and_concurrent_edit_conflicts(db_path, tmp_path):
    audit, output = tmp_path / 'audit', tmp_path / 'apply'
    completed(db_path, audit)
    first = apply_page(db_path, audit, output, execute=True, quiet=lambda: False)
    assert first['clear_attempted'] == 0 and first['actions_remaining'] == 2
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE pending_events SET source_email_id='new' WHERE event_id='r0'")
    second = apply_page(db_path, audit, output, execute=True, quiet=lambda: True)
    assert second['cleared'] == 1 and second['cas_conflicts'] == 1
    assert second['fully_verified'] is False
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT source_email_id FROM pending_events WHERE event_id='r0'").fetchone()[0] == 'new'


def test_original_plan_bytes_are_frozen_on_resume(db_path, tmp_path):
    audit, output = tmp_path / 'audit', tmp_path / 'apply'
    completed(db_path, audit)
    apply_page(db_path, audit, output, execute=True, max_rows=1, quiet=lambda: True)
    path = audit / 'cursor.json'
    path.write_bytes(path.read_bytes() + b'\n')
    with pytest.raises(ValueError, match='changed'):
        apply_page(db_path, audit, output, execute=True, quiet=lambda: True)


def test_unreadable_and_insufficient_are_reported_unresolved(db_path, tmp_path):
    add(db_path, 'u1', 'r0', 'm0')
    add(db_path, 'u1', 'r1', 'm1', title='Reminder')
    audit = tmp_path / 'audit'
    run_page(db_path, audit, lambda uid: lambda gid: None if gid == 'm0' else BODY)
    result = apply_page(db_path, audit, tmp_path / 'apply', execute=True, quiet=lambda: True)
    assert result['evidence_unreadable'] == result['evidence_insufficient'] == 1
    assert result['planned_repairs'] == result['cleared'] == 0
    assert result['fully_verified'] is False


def test_quiet_window_ending_between_writes_resumes_without_reapplying(db_path, tmp_path):
    audit, output = tmp_path / 'audit', tmp_path / 'apply'
    completed(db_path, audit)
    def before_any_clear():
        with sqlite3.connect(db_path) as conn:
            return conn.execute('SELECT count(*) FROM pending_events WHERE source_email_id IS NULL').fetchone()[0] == 0
    first = apply_page(db_path, audit, output, execute=True, quiet=before_any_clear)
    assert first['cleared'] == 1 and first['actions_remaining'] == 1
    second = apply_page(db_path, audit, output, execute=True, quiet=lambda: True)
    assert second['cleared'] == 2 and second['cas_conflicts'] == 0


def test_execute_cannot_reuse_preview_cursor_or_another_database(db_path, tmp_path):
    audit, preview = tmp_path / 'audit', tmp_path / 'preview'
    completed(db_path, audit)
    apply_page(db_path, audit, preview)
    with pytest.raises(ValueError, match='mode'):
        apply_page(db_path, audit, preview, execute=True, quiet=lambda: True)
    other = tmp_path / 'other.db'
    other.touch()
    with pytest.raises(ValueError, match='database'):
        apply_page(other, audit, tmp_path / 'apply', execute=True, quiet=lambda: True)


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
    apply_page(db_path, audit, output, execute=True, max_rows=1, quiet=lambda: True)
    edit_cursor(output, lambda state: state.update(action_cursor=2))
    with pytest.raises(ValueError, match='cursor'):
        apply_page(db_path, audit, output, execute=True, quiet=lambda: True)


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
    failed = apply_page(db_path, audit, output, execute=True, quiet=lambda: True)
    assert failed['cleared'] == 0
    assert failed['write_failed'] == 1 and failed['actions_remaining'] == 1
    with sqlite3.connect(db_path) as conn:
        assert conn.execute('SELECT source_email_id FROM pending_events').fetchone()[0] == 'm0'
    monkeypatch.setattr(original_helper, '_connection', real_connection)
    retried = apply_page(db_path, audit, output, execute=True, quiet=lambda: True)
    assert retried['cleared'] == 1 and retried['clear_attempted'] == 2
    assert retried['actions_remaining'] == 0
