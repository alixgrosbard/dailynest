"""Save what each pilot family's letter was built from (Oct 15).

Astra could fully check 0 of 20 old letters because no build kept the list
of emails the writer was handed. From now on a live one-brain build for the
four pilot families writes that list, with the text the writer saw, to the
persistent disk, and the offline grader reads it back.
"""
import json
import os
import sys
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import grader_capture as gc
import oneshot_digest as od

PILOT = 'alixgrosbard@gmail.com'
TODAY = '2026-10-15'


def _point_disk_at(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    return tmp_path / 'grader_captures'


def _email(gid, subject, body, **extra):
    row = {'id': gid, 'threadId': 't' + gid, 'received_at': '1760500000000',
           'date': 'Wed, 15 Oct 2026 07:00:00 -0400',
           'sender': 'Teacher <t@school.org>', 'subject': subject,
           'body': body, '_source_archive_body': body}
    row.update(extra)
    return row


def test_a_pilot_build_writes_every_input_and_kept_row(tmp_path, monkeypatch):
    root = _point_disk_at(tmp_path, monkeypatch)
    emails = [_email('g1', 'Picture day', 'Picture day is Friday.\n[PDF] form',
                     _source_archive_body='Picture day is Friday.',
                     has_pdf=True)]
    gathered = emails + [_email('g2', 'Your DailyNest briefing', 'ours')]
    parsed = {'summary': 's',
              'events': [{'title': 'Picture day', 'date': '2026-10-17',
                          'gmail_id': 'g1', '_check_hidden': False}],
              'action_items': [{'task': 'Sign form', 'gmail_id': 'g1'}]}

    name = gc.capture(7, PILOT, TODAY, emails=emails, gathered=gathered,
                      remember='REMEMBER: soccer Tuesday',
                      open_actions=[{'id': 3, 'task': 'Pay lunch'}],
                      open_events=[{'id': 9, 'title': 'Soccer'}],
                      parsed=parsed, path='one-brain')

    rec = json.loads((root / '7' / name).read_text())
    assert rec['letter_day'] == TODAY and rec['user_id'] == '7'
    assert rec['emails'][0]['id'] == 'g1'
    assert rec['emails'][0]['writer_text'].endswith('[PDF] form')
    assert rec['emails'][0]['writer_text_cut'] is False
    assert [g['id'] for g in rec['gathered']] == ['g1', 'g2']
    assert rec['remember_block'] == 'REMEMBER: soccer Tuesday'
    assert rec['open_actions'][0]['task'] == 'Pay lunch'
    assert rec['letter_rows']['events'][0]['gmail_id'] == 'g1'
    assert rec['letter_rows']['action_items'][0]['task'] == 'Sign form'
    assert rec['path'] == 'one-brain'


def test_other_families_are_never_captured(tmp_path, monkeypatch):
    root = _point_disk_at(tmp_path, monkeypatch)
    assert gc.capture(8, 'someone@example.com', TODAY, emails=[]) is None
    assert not root.exists()


def test_a_capture_failure_never_raises(tmp_path, monkeypatch):
    _point_disk_at(tmp_path, monkeypatch)
    monkeypatch.setattr(gc.os, 'makedirs',
                        lambda *a, **k: (_ for _ in ()).throw(OSError('full')))
    assert gc.capture(7, PILOT, TODAY, emails=[]) is None


def test_old_captures_are_deleted_on_the_next_write(tmp_path, monkeypatch):
    root = _point_disk_at(tmp_path, monkeypatch)
    first = gc.capture(7, PILOT, TODAY, emails=[])
    old = root / '7' / first
    past = time.time() - (gc.KEEP_DAYS + 1) * 86400
    os.utime(old, (past, past))
    gc.capture(7, PILOT, TODAY, emails=[])
    assert not old.exists()
    assert len(list((root / '7').iterdir())) == 1


def test_reading_refuses_any_name_we_did_not_write(tmp_path, monkeypatch):
    _point_disk_at(tmp_path, monkeypatch)
    name = gc.capture(7, PILOT, TODAY, emails=[])
    assert gc.read_capture(7, name)
    assert gc.read_capture(7, '../8/' + name) is not None  # basename only
    assert gc.read_capture(8, name) is None                # other family
    assert gc.read_capture(7, '../../dailynest.db') is None
    listed = gc.list_captures(7)
    assert listed[0]['file'] == name and listed[0]['emails'] == 0


def _db():
    db = MagicMock()
    db.get_user.return_value = {'id': 7, 'email': PILOT,
                                'display_name': 'Alix'}
    db.get_user_children.return_value = [{'name': 'Lucie'}]
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = []
    return db


def _writer(rows):
    def respond(_client, **kwargs):
        return SimpleNamespace(content=[SimpleNamespace(
            type='text', text=json.dumps(rows))], usage=None)
    return respond


def test_the_live_one_brain_build_captures_after_it_saves(tmp_path,
                                                          monkeypatch):
    root = _point_disk_at(tmp_path, monkeypatch)
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    monkeypatch.setattr(od, '_messages_create', _writer({
        'events': [{'title': 'Picture day', 'date': '2026-10-17',
                    'child': 'Lucie', 'source_email_num': 1}],
        'action_items': []}))
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *a, **k: None)
    saved = []
    monkeypatch.setattr(od, 'persist_one_brain_letter',
                        lambda db, uid, parsed, base: saved.append(1) or parsed)
    monkeypatch.setattr(od, 'record_writer_plan', lambda *a, **k: None)
    monkeypatch.setattr(od, '_store_one_brain_date_corrections',
                        lambda *a, **k: None)
    monkeypatch.setattr(od, 'apply_writer_state_updates',
                        lambda db, uid, parsed, emails, **k: parsed)
    monkeypatch.setattr(od, 'build_remember_block',
                        lambda *a, **k: 'REMEMBER BLOCK')

    emails = [_email('g1', 'Picture day Friday',
                     'Picture day is Friday Oct 17 for Lucie.')]
    out = od.run_oneshot_digest(_db(), 7, emails=emails, persist=True,
                                as_of=TODAY, check=False,
                                school_retry_emails=[],
                                school_retry_may1_emails=[])

    assert 'error' not in out, out.get('error')
    assert saved == [1]
    files = list((root / '7').iterdir())
    assert len(files) == 1
    rec = json.loads(files[0].read_text())
    assert [e['id'] for e in rec['emails']] == ['g1']
    assert [g['id'] for g in rec['gathered']] == ['g1']
    assert rec['remember_block'] == 'REMEMBER BLOCK'
    assert any(r.get('title') for r in rec['letter_rows']['events'])


def test_a_shadow_build_captures_nothing(tmp_path, monkeypatch):
    root = _point_disk_at(tmp_path, monkeypatch)
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    monkeypatch.setattr(od, '_messages_create', _writer({
        'events': [{'title': 'Picture day', 'date': '2026-10-17',
                    'child': 'Lucie'}], 'action_items': []}))
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *a, **k: None)
    monkeypatch.setattr(od, 'build_remember_block', lambda *a, **k: '')
    od.run_oneshot_digest(_db(), 7, emails=[_email('g1', 'x', 'Picture day')],
                          persist=False, as_of=TODAY, check=False,
                          school_retry_emails=[], school_retry_may1_emails=[])
    assert not root.exists()


def test_the_admin_page_needs_the_key_and_reads_one_family(tmp_path,
                                                           monkeypatch):
    _point_disk_at(tmp_path, monkeypatch)
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
    import web_server
    users = {PILOT: {'id': 7, 'email': PILOT}}
    monkeypatch.setattr(web_server.Database, 'get_user_by_email_ci',
                        lambda self, e: users.get((e or '').lower()))
    name = gc.capture(7, PILOT, TODAY, emails=[_email('g1', 'x', 'y')])
    with web_server.app.test_client() as c:
        assert c.get(f'/admin/grader-captures?user={PILOT}').status_code == 404
        listing = c.get('/admin/grader-captures?key=test-admin-key'
                        f'&user={PILOT}').get_json()
        assert listing['capturing'] is True
        assert listing['captures'][0]['file'] == name
        one = c.get('/admin/grader-captures?key=test-admin-key'
                    f'&user={PILOT}&file={name}')
        assert one.status_code == 200
        assert json.loads(one.data)['emails'][0]['id'] == 'g1'
        bad = c.get('/admin/grader-captures?key=test-admin-key'
                    f'&user={PILOT}&file=..%2Fsecret.json')
        assert bad.status_code == 404


def test_saved_text_is_cut_the_way_the_writer_cuts_it(tmp_path, monkeypatch):
    root = _point_disk_at(tmp_path, monkeypatch)
    long_body = 'Soccer. ' * 10000
    parsed = {'_writer_plan': {'shortened': 2, 'left_out': 1}}
    name = gc.capture(7, PILOT, TODAY, emails=[_email('g1', 'x', long_body)],
                      parsed=parsed, caller='oneshot_digest')
    rec = json.loads((root / '7' / name).read_text())
    assert rec['emails'][0]['writer_text_cut'] is True
    assert len(rec['emails'][0]['writer_text']) <= od.MAX_BODY_CHARS + 200
    assert rec['emails'][0]['body_chars'] == len(long_body)
    assert rec['writer_plan'] == {'shortened': 2, 'left_out': 1}
    assert rec['caller'] == 'oneshot_digest'


def test_the_oldest_captures_go_when_the_folder_is_too_big(tmp_path,
                                                           monkeypatch):
    root = _point_disk_at(tmp_path, monkeypatch)
    first = gc.capture(7, PILOT, TODAY, emails=[])
    past = time.time() - 60
    os.utime(root / '7' / first, (past, past))
    monkeypatch.setattr(gc, 'MAX_TOTAL_BYTES', 1)
    other = gc.capture(8, 'beckykatzdavis@gmail.com', TODAY, emails=[])
    assert not (root / '7' / first).exists()
    assert (root / '8' / other).exists()   # the newest is never removed


def test_a_half_written_file_is_never_left_behind(tmp_path, monkeypatch):
    root = _point_disk_at(tmp_path, monkeypatch)
    monkeypatch.setattr(gc.json, 'dump',
                        lambda *a, **k: (_ for _ in ()).throw(ValueError('x')))
    assert gc.capture(7, PILOT, TODAY, emails=[]) is None
    assert list((root / '7').iterdir()) == []


def test_a_real_uuid_user_id_is_captured(tmp_path, monkeypatch):
    """Production ids are UUID strings; the first cut called int() on them
    and every capture from Oct 15 to 17 was skipped."""
    root = _point_disk_at(tmp_path, monkeypatch)
    uid = 'f6c53b4b-5615-4f1e-8928-294b45eebce5'
    name = gc.capture(uid, PILOT, TODAY, emails=[_email('g1', 'x', 'y')])
    assert name is not None
    rec = json.loads((root / uid / name).read_text())
    assert rec['user_id'] == uid
    assert gc.list_captures(uid)[0]['file'] == name
    assert gc.read_capture(uid, name)


def test_a_user_id_that_could_leave_the_folder_is_refused(tmp_path,
                                                          monkeypatch):
    root = _point_disk_at(tmp_path, monkeypatch)
    for bad in ('../escape', 'a/b', '..', ''):
        assert gc.capture(bad, PILOT, TODAY, emails=[]) is None
        assert gc.list_captures(bad) == []
        assert gc.read_capture(bad, '2026-10-15T000000Z_abcdef.json') is None
    assert not root.exists() or not any(root.iterdir())
