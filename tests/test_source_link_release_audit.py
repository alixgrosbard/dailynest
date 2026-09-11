"""Release audit pages cover sources, never confuse coverage with correctness."""
import json
import sqlite3

import pytest

from source_link_release_audit import run_page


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


def test_pages_advance_all_distinct_user_sources_and_resume_without_rereads(db_path, tmp_path):
    for i in range(205):
        add(db_path, 'u1', f'r{i}', f'm{i:03}')
    add(db_path, 'u1', 'duplicate-source-row', 'm000')
    add(db_path, 'u2', 'other-user', 'm000')
    calls = []
    def factory(uid):
        def read(gid):
            calls.append((uid, gid))
            return BODY
        return read
    folder = tmp_path / 'audit'
    first = run_page(db_path, folder, factory, max_sources=200)
    assert first['sources_visited'] == 200
    assert first['all_sources_visited'] is False
    second = run_page(db_path, folder, factory, max_sources=200)
    assert second['sources_visited'] == 206
    assert second['supported'] == 207
    assert second['all_sources_visited'] is True
    assert second['fully_supported'] is True
    assert len(calls) == len(set(calls)) == 206
    assert ('u1', 'm000') in calls and ('u2', 'm000') in calls
    assert run_page(db_path, folder, factory)['sources_visited'] == 206
    assert len(calls) == 206


def test_unreadable_insufficient_and_new_rows_never_become_quality_done(db_path, tmp_path):
    add(db_path, 'u1', 'r1', 'm1')
    add(db_path, 'u1', 'r2', 'm2', title='Reminder')
    folder = tmp_path / 'audit'
    report = run_page(db_path, folder, lambda uid: lambda gid: None if gid == 'm1' else BODY)
    assert report['all_sources_visited'] is True
    assert report['fully_supported'] is False
    assert report['unreadable'] == 1
    assert report['insufficient'] == 1
    add(db_path, 'u1', 'new', 'new-source')
    report = run_page(db_path, folder, lambda uid: pytest.fail('Finished source fetched'))
    assert report['current_uncovered_rows'] == 1
    assert report['fully_supported'] is False


def test_dry_run_never_mutates_and_cannot_resume_as_execute(db_path, tmp_path):
    add(db_path, 'u1', 'r1', 'm1')
    folder = tmp_path / 'audit'
    report = run_page(db_path, folder, lambda uid: lambda gid: WRONG)
    assert report['unsupported'] == 1
    assert report['clear_attempted'] == report['cleared'] == 0
    with sqlite3.connect(db_path) as conn:
        assert conn.execute('SELECT source_email_id FROM pending_events').fetchone()[0] == 'm1'
    with pytest.raises(ValueError, match='mode'):
        run_page(db_path, folder, lambda uid: None, execute=True, quiet=lambda: True)




def test_private_artifacts_and_no_customer_content_in_report(db_path, tmp_path):
    add(db_path, 'u1', 'r1', 'm1', title='Private blue dragon rehearsal')
    folder = tmp_path / 'audit'
    run_page(db_path, folder, lambda uid: lambda gid: BODY)
    assert folder.stat().st_mode & 0o777 == 0o700
    for file in folder.iterdir():
        assert file.stat().st_mode & 0o777 == 0o600
    report = (folder / 'report.json').read_text()
    assert 'Private blue' not in report
    assert 'u1' not in report
    assert 'm1' not in report



def test_changed_snapshot_row_is_out_of_scope_not_verified(db_path, tmp_path):
    add(db_path, 'u1', 'r1', 'm1')
    add(db_path, 'u1', 'r2', 'm2')
    folder = tmp_path / 'audit'
    run_page(db_path, folder, lambda uid: lambda gid: BODY, max_sources=1)
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE pending_events SET title='Changed after snapshot' WHERE event_id='r2'")
    report = run_page(db_path, folder, lambda uid: pytest.fail('Changed source fetched'))
    assert report['out_of_scope'] == 1
    assert report['fully_supported'] is False


def test_cli_default_is_dry_and_never_imports_web_worker_or_sends(db_path, tmp_path, monkeypatch, capsys):
    from scripts import audit_source_links_release as cli
    add(db_path, 'u1', 'r1', 'm1')
    monkeypatch.setattr(cli, 'gmail_reader_factory', lambda path: lambda uid: lambda gid: WRONG)
    assert cli.main(['--database', str(db_path), '--report-dir', str(tmp_path / 'cli')]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report['execute'] is False
    assert report['cleared'] == 0
    assert report['unsupported'] == 1



def test_new_pass_retries_unreadable_sources_and_old_done_marker_is_irrelevant(db_path, tmp_path):
    add(db_path, 'u1', 'r1', 'm1')
    (tmp_path / '.source_link_cleanup_cursor.json').write_text(json.dumps({'done': ['u1']}))
    first = run_page(db_path, tmp_path / 'first', lambda uid: None)
    assert first['unreadable'] == 1
    assert first['fully_supported'] is False
    second = run_page(db_path, tmp_path / 'second', lambda uid: lambda gid: BODY)
    assert second['supported'] == 1
    assert second['fully_supported'] is True


def test_changed_audit_version_refuses_to_reuse_coverage(db_path, tmp_path):
    add(db_path, 'u1', 'r1', 'm1')
    folder = tmp_path / 'audit'
    run_page(db_path, folder, lambda uid: lambda gid: BODY)
    state = json.loads((folder / 'cursor.json').read_text())
    state['audit_version'] = 'obsolete'
    (folder / 'cursor.json').write_text(json.dumps(state))
    with pytest.raises(ValueError, match='version'):
        run_page(db_path, folder, lambda uid: pytest.fail('Stale pass reused'))




@pytest.mark.parametrize('quiet_now', [True, False])
def test_original_audit_refuses_to_apply_heuristic_flags(db_path, tmp_path, quiet_now):
    add(db_path, 'u1', 'r1', 'm1')
    with pytest.raises(ValueError, match='reviewed'):
        run_page(db_path, tmp_path / 'audit', lambda uid: pytest.fail('Reader accessed'),
                 execute=True, quiet=lambda: quiet_now)
    with sqlite3.connect(db_path) as conn:
        assert conn.execute('SELECT source_email_id,source_subject FROM pending_events').fetchone() == ('m1', 'School details')
