"""Repair only duplicate rows in a reviewed hold without sending or hiding."""
import copy
import hashlib
import json
from contextlib import contextmanager
from pathlib import Path

import pytest

import app_state
import parked_letter_edit as ple
from tests.test_parked_letter_edit import db, client, _park


def _keys():
    with app_state._db()._connection() as conn:
        return {r[0] for r in conn.execute('SELECT key FROM app_state')}


def repeated():
    return {'_one_brain_two_layer': True, 'events': [
        {'title': 'ECFS: 2nd Grade Open School Night', 'date': '2026-09-17',
         'time': '6:00 PM', 'child': 'Sam', 'event_id': 'old-event',
         '_editorial_layer': 'worth_knowing'},
        {'title': 'Ethical Culture: 2nd Grade Open School Night',
         'date': '2026-09-17', 'time': '6:00 PM', 'child': 'Sam',
         '_editorial_layer': 'worth_knowing'},
        {'title': 'Pack the library book', 'date': '2026-09-18',
         'child': 'Sam', '_editorial_layer': 'worth_knowing'},
    ], 'action_items': [], 'schedule_changes': [], 'items_to_bring': []}


def setup(db):
    uid, hid = _park(db, parsed=repeated())
    db.add_child(uid, 'Sam', school='Ethical Culture Fieldston School')
    return uid, hid


@pytest.fixture(autouse=True)
def no_send_or_fetch(monkeypatch):
    import email_service
    import oneshot_digest

    def forbidden(*args, **kwargs):
        pytest.fail('refold attempted a send, inbox fetch or model call')
    monkeypatch.setattr(email_service, 'send_email', forbidden)
    monkeypatch.setattr(oneshot_digest, '_oneshot_client', forbidden)
    monkeypatch.setattr(oneshot_digest, '_fetch_window_emails', forbidden)
    monkeypatch.setattr(ple, 'store_hide', forbidden)
    monkeypatch.setattr(ple, 'store_retitle', forbidden)


def test_preview_is_read_only_and_returns_folded_render(db, monkeypatch):
    uid, hid = setup(db)
    hold = copy.deepcopy(db.get_held_digest(hid))
    saved_bytes = app_state.get(ple._key(hid))
    before_keys = _keys()
    statements = []
    connection = db._connection
    @contextmanager
    def traced():
        with connection() as conn:
            conn.set_trace_callback(statements.append)
            yield conn
    monkeypatch.setattr(db, '_connection', traced)
    result = ple.refold(db, hid)
    assert result['dry_run'] is True and result['changed'] is True
    assert len(result['before_rows']) == 3 and len(result['after_rows']) == 2
    assert result['html'].count('<!--dn-row-->') == 2
    assert result['text'] and 'library book' in result['text']
    assert result['original_html_sha256'] == hashlib.sha256(hold['html'].encode()).hexdigest()
    assert db.get_held_digest(hid) == hold
    assert app_state.get(ple._key(hid)) == saved_bytes
    assert _keys() == before_keys
    assert not [sql for sql in statements if sql.lstrip().upper().startswith(
        ('INSERT', 'UPDATE', 'DELETE', 'REPLACE', 'CREATE', 'ALTER'))]


def test_execute_preserves_hold_metadata_and_saves_recoverable_rows(db):
    uid, hid = setup(db)
    before = db.get_held_digest(hid)
    saved = ple.load_rows(hid)
    preview = ple.refold(db, hid)
    result = ple.refold(db, hid, execute=True,
                        expected_html_sha256=preview['original_html_sha256'])
    after = db.get_held_digest(hid)
    assert result['dry_run'] is False
    assert after['html'] == preview['html'] and after['text_body'] == preview['text']
    assert {k: v for k, v in after.items() if k not in ('html', 'text_body')} == {
        k: v for k, v in before.items() if k not in ('html', 'text_body')}
    updated = ple.load_rows(hid)
    assert len(updated['parsed']['events']) == 2
    for field in ('recipients', 'now_local', 'email_count'):
        assert updated[field] == saved[field]
    backup = json.loads(app_state.get(result['backup_key']))
    assert result['backup_key'].startswith(f'parked_rows_backup:{hid}:')
    # The backup is JSON: Postgres timestamps come back as datetimes, which
    # serialise to the same 'YYYY-MM-DD HH:MM:SS.ffffff' text SQLite stored.
    assert backup['hold'] == json.loads(json.dumps(before, default=str))
    assert backup['saved'] == saved
    with db._connection() as conn:
        assert conn.execute('SELECT count(*) FROM digest_history WHERE user_id=?', (uid,)).fetchone()[0] == 0


@pytest.mark.parametrize('expected', [None, '0' * 64])
def test_execute_refuses_missing_or_stale_preview_hash(db, expected):
    uid, hid = setup(db)
    before, saved = db.get_held_digest(hid), app_state.get(ple._key(hid))
    with pytest.raises((ValueError, RuntimeError), match='hash|changed'):
        ple.refold(db, hid, execute=True, expected_html_sha256=expected)
    assert db.get_held_digest(hid) == before
    assert app_state.get(ple._key(hid)) == saved


def test_missing_snapshot_or_nonheld_letter_is_refused(db):
    uid, hid = _park(db, save=False)
    with pytest.raises(RuntimeError):
        ple.refold(db, hid)
    ple.save_rows(hid, repeated(), 7, ['becky@example.com'])
    db.update_held_digest_status(hid, 'released')
    with pytest.raises(RuntimeError, match='no longer parked'):
        ple.refold(db, hid)


def test_no_folds_leaves_content_and_snapshot_untouched(db, monkeypatch):
    uid, hid = setup(db)
    saved = ple.load_rows(hid)
    saved['parsed']['events'].pop(1)
    ple.save_rows(hid, saved['parsed'], 7, saved['recipients'], saved['now_local'])
    before, saved_bytes = db.get_held_digest(hid), app_state.get(ple._key(hid))
    monkeypatch.setattr(ple, 'rerender', lambda *a, **k: pytest.fail('no-op rendered'))
    result = ple.refold(db, hid, execute=True,
                        expected_html_sha256=hashlib.sha256(before['html'].encode()).hexdigest())
    assert result['changed'] is False
    assert db.get_held_digest(hid) == before
    assert app_state.get(ple._key(hid)) == saved_bytes


def test_hold_changed_during_render_cannot_be_overwritten(db, monkeypatch):
    uid, hid = setup(db)
    preview = ple.refold(db, hid)
    original = ple.rerender
    saved = app_state.get(ple._key(hid))
    def race(*args, **kwargs):
        output = original(*args, **kwargs)
        db.update_held_digest_content(hid, html='newer operator edit')
        return output
    monkeypatch.setattr(ple, 'rerender', race)
    with pytest.raises(RuntimeError, match='changed|parked'):
        ple.refold(db, hid, execute=True,
                   expected_html_sha256=preview['original_html_sha256'])
    assert db.get_held_digest(hid)['html'] == 'newer operator edit'
    assert app_state.get(ple._key(hid)) == saved


def test_failed_rows_write_puts_the_held_bytes_back(db, monkeypatch):
    uid, hid = setup(db)
    before, saved = db.get_held_digest(hid), app_state.get(ple._key(hid))
    real_set = app_state.set

    def fail_rows(key, value):
        if key == ple._key(hid):
            raise RuntimeError('database unavailable')
        return real_set(key, value)
    monkeypatch.setattr(app_state, 'set', fail_rows)
    with pytest.raises(RuntimeError, match='database unavailable'):
        ple.refold(db, hid, execute=True,
            expected_html_sha256=hashlib.sha256(before['html'].encode()).hexdigest())
    assert db.get_held_digest(hid) == before
    assert app_state.get(ple._key(hid)) == saved


def test_failed_held_update_leaves_stored_rows_and_writes_nothing_else(db, monkeypatch):
    uid, hid = setup(db)
    before, saved = db.get_held_digest(hid), app_state.get(ple._key(hid))
    original = ple.rerender

    def release_meanwhile(*args, **kwargs):
        out = original(*args, **kwargs)
        db.update_held_digest_status(hid, 'released')
        return out
    monkeypatch.setattr(ple, 'rerender', release_meanwhile)
    preview = ple.refold(db, hid)
    with pytest.raises(RuntimeError, match='parked|changed'):
        ple.refold(db, hid, execute=True,
                   expected_html_sha256=preview['original_html_sha256'])
    assert app_state.get(ple._key(hid)) == saved
    assert db.get_held_digest(hid)['html'] == before['html']


def test_stale_edit_is_refused_when_the_rows_changed_after_the_preview(db, monkeypatch):
    uid, hid = setup(db)
    preview = ple.refold(db, hid)
    original = ple.rerender

    def edit_rows_meanwhile(*args, **kwargs):
        out = original(*args, **kwargs)
        rows = ple.load_rows(hid)
        ple.save_rows(hid, rows['parsed'], rows['email_count'] + 1,
                      rows['recipients'], now_local=rows['now_local'])
        return out
    monkeypatch.setattr(ple, 'rerender', edit_rows_meanwhile)
    held_before = db.get_held_digest(hid)
    with pytest.raises(RuntimeError, match='saved rows changed'):
        ple.refold(db, hid, execute=True,
                   expected_html_sha256=preview['original_html_sha256'])
    assert db.get_held_digest(hid) == held_before
    assert ple.load_rows(hid)['email_count'] == 8


def test_invalid_render_refuses_to_change_hold_or_snapshot(db, monkeypatch):
    uid, hid = setup(db)
    before, saved = db.get_held_digest(hid), app_state.get(ple._key(hid))
    monkeypatch.setattr(ple, 'rerender', lambda *a, **k: ('<html>empty</html>', 'text', 'subject'))
    with pytest.raises(RuntimeError, match='rendered rows'):
        ple.refold(db, hid, execute=True,
            expected_html_sha256=hashlib.sha256(before['html'].encode()).hexdigest())
    assert db.get_held_digest(hid) == before
    assert app_state.get(ple._key(hid)) == saved


def test_admin_post_requires_auth_and_defaults_to_preview(client, db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'refold-secret')
    uid, hid = setup(db)
    assert client.post('/admin/freeze/refold', json={'hold_id': hid}).status_code == 404
    assert client.get('/admin/freeze/refold').status_code == 405
    before = db.get_held_digest(hid)
    response = client.post('/admin/freeze/refold', json={'hold_id': hid},
                           headers={'X-Admin-Key': 'refold-secret'})
    assert response.status_code == 200
    assert response.get_json()['dry_run'] is True
    assert db.get_held_digest(hid) == before
    payload = {'hold_id': hid, 'execute': 1}
    headers = {'X-Admin-Key': 'refold-secret'}
    assert client.post('/admin/freeze/refold', json=payload, headers=headers).status_code == 400
    payload['expected_html_sha256'] = response.get_json()['original_html_sha256']
    executed = client.post('/admin/freeze/refold', json=payload, headers=headers)
    assert executed.status_code == 200 and executed.get_json()['dry_run'] is False
    assert db.get_held_digest(hid)['html'] == response.get_json()['html']


@pytest.mark.parametrize('broken', ['clock', 'hold', 'empty', 'review'])
def test_incomplete_or_unreviewable_saved_snapshot_is_refused(db, broken):
    uid, hid = setup(db)
    saved = ple.load_rows(hid)
    if broken == 'clock':
        saved['now_local'] = None
    elif broken == 'hold':
        saved['hold_id'] = hid + 1
    elif broken == 'empty':
        saved['parsed'] = {}
    else:
        db.update_held_digest_reasons(hid, 'unrelated_gate')
    app_state.set(ple._key(hid), json.dumps(saved))
    before = db.get_held_digest(hid)
    with pytest.raises(RuntimeError):
        ple.refold(db, hid)
    assert db.get_held_digest(hid) == before
