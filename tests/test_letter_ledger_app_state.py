"""The letter ledger's per-family memory lives in the database.

It used to be JSON files (and an fcntl build lock, a `.actions` queue file
and its lock file) on the Render disk (docs/postgres/DISK_FILES_INVENTORY.md).
The promises that have to survive the move: a corrupt ledger is never
replaced with a blank one, a legacy file is carried across exactly once, two
builds of one family cannot both write, and a parent's taps are applied in
the order she made them.
"""

import json
import threading

import pytest
from tests.neutral_db import session as neutral_session

import app_state
import letter_ledger_engine as engine
import letter_ledger_live as live

FOUNDER = 'alixgrosbard@gmail.com'
DAY = '2026-09-01'


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    monkeypatch.setenv('LETTER_LEDGER_LIVE_ENABLED', '1')
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('LETTER_LEDGER_LIVE_ACCOUNTS', raising=False)
    monkeypatch.setattr(engine, 'ledger_dir',
                        lambda: str(tmp_path / 'letter_ledger'))
    monkeypatch.setattr(live, 'live_dir',
                        lambda: str(tmp_path / 'letter_ledger' / 'live'))


def _state_with_row():
    state = engine.blank_state(FOUNDER)
    state['initialized_at'] = DAY
    state['rows']['r1'] = engine.new_row(
        'r1', {'kind': 'action', 'task': 'Return the medical form'}, DAY)
    return state


# ------------------------------------------------------------- key layout

def test_a_ledger_inside_the_ledger_dir_is_keyed_by_its_relative_path(tmp_path):
    assert engine.path_key(engine.state_path(FOUNDER)) == (
        'ledger:alixgrosbard.json')
    assert engine.path_key(live.state_path(FOUNDER)).startswith(
        'ledger:live/alixgrosbard-')
    outside = str(tmp_path / 'elsewhere' / 'x.json')
    assert engine.path_key(outside) == (
        'ledger:abs:' + outside)


def test_saving_a_ledger_writes_no_file(tmp_path):
    engine.save_state(_state_with_row(), FOUNDER)
    engine.save_state(_state_with_row(), FOUNDER)
    assert not (tmp_path / 'letter_ledger').exists()
    assert engine.load_state(FOUNDER)['rows']['r1']['title'] == (
        'Return the medical form')


# ---------------------------------------------------- legacy carried once

def test_a_legacy_ledger_file_is_read_once_by_the_live_loader(tmp_path):
    path = live.state_path(FOUNDER)
    import os
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as handle:
        json.dump(_state_with_row(), handle)

    got = live._load_live_state(FOUNDER, path)
    assert 'r1' in got['rows']
    assert app_state.get(engine.path_key(path)) is not None

    # The row is now the truth: changing the old file changes nothing.
    with open(path, 'w', encoding='utf-8') as handle:
        json.dump(engine.blank_state(FOUNDER), handle)
    assert 'r1' in live._load_live_state(FOUNDER, path)['rows']


def test_a_legacy_action_queue_file_is_carried_across_once(tmp_path):
    path = live.state_path(FOUNDER)
    queue_path = live.parent_action_path(FOUNDER, path=path)
    import os
    os.makedirs(os.path.dirname(queue_path), exist_ok=True)
    items = [
        {'id': 'a1', 'row_id': 'r1', 'action': 'dismiss', 'day': DAY},
        {'id': 'a2', 'row_id': 'r1', 'action': 'undismiss', 'day': DAY},
    ]
    with open(queue_path, 'w', encoding='utf-8') as handle:
        for item in items:
            handle.write(json.dumps(item) + '\n')
        handle.write('not json\n')

    with live._action_queue_lock(queue_path):
        got = live._read_parent_actions(queue_path)
    assert [item['id'] for item in got] == ['a1', 'a2']

    live._ack_parent_actions(FOUNDER, ['a1', 'a2'], path)
    with live._action_queue_lock(queue_path):
        # Acked actions are not resurrected from the old file.
        assert live._read_parent_actions(queue_path) == []


# --------------------------------------------------------- corrupt memory

def test_corrupt_stored_value_is_quarantined_prev_restored_and_raises(
        monkeypatch):
    alerts = []
    monkeypatch.setattr(
        'first_letter_freeze.alert_advance_failure',
        lambda subject, body: alerts.append(subject) or True)
    good = _state_with_row()
    engine.save_state(good, FOUNDER)
    newer = _state_with_row()
    newer['rows']['r1']['title'] = 'Newer'
    engine.save_state(newer, FOUNDER)             # prev = good
    key = engine.path_key(engine.state_path(FOUNDER))
    app_state.set(key, '{"rows":')

    with pytest.raises(engine.LedgerStateCorrupt):
        engine.load_state(FOUNDER)

    assert len(alerts) == 1
    with neutral_session(app_state._db()) as conn:
        quarantined = conn.execute(
            "SELECT value FROM app_state WHERE key LIKE ?",
            ('ledger_quarantine:alixgrosbard.json:%',)).fetchall()
    assert [row[0] for row in quarantined] == ['{"rows":']
    # The previous good copy is what the next read finds -- never blank.
    assert engine.load_state(FOUNDER)['rows']['r1']['title'] == (
        'Return the medical form')


def test_corrupt_stored_value_with_no_previous_copy_is_not_blanked(
        monkeypatch):
    monkeypatch.setattr(
        'first_letter_freeze.alert_advance_failure', lambda *_a: True)
    key = engine.path_key(engine.state_path(FOUNDER))
    app_state.set(key, 'garbage')
    with pytest.raises(engine.LedgerStateCorrupt):
        engine.load_state(FOUNDER)
    assert app_state.get(key) is None             # moved aside, not rewritten
    # A second read is a plain "no ledger", the quarantine row keeps the bad
    # value for a person to look at.
    assert engine.load_state(FOUNDER)['rows'] == {}


def test_rebuild_keeps_the_old_ledger_and_its_previous_copy(monkeypatch):
    engine.save_state(_state_with_row(), FOUNDER)
    engine.save_state(_state_with_row(), FOUNDER)
    moved = engine.quarantine_state_for_rebuild(FOUNDER, DAY)
    assert moved.startswith('ledger_rebuilt:alixgrosbard.json:' + DAY)
    assert json.loads(app_state.get(moved))['rows']['r1']
    assert app_state.get(moved + ':prev') is not None
    assert app_state.get(
        engine.path_key(engine.state_path(FOUNDER))) is None
    assert engine.load_state(FOUNDER)['rows'] == {}


# ------------------------------------------------------------ build lock

def test_two_builds_for_one_family_second_is_refused(monkeypatch):
    seen = {}

    def second():
        with live._build_lock(FOUNDER):
            seen['got'] = True

    with live._build_lock(FOUNDER):
        with pytest.raises(live.LedgerBusyError):
            second()
        # A different family is unaffected.
        with live._build_lock('someone@example.com'):
            pass
    assert 'got' not in seen
    with live._build_lock(FOUNDER):                # released in finally
        pass


def test_a_build_while_another_runs_returns_an_error_not_a_second_write(
        monkeypatch):
    class Db:
        def get_user(self, _uid):
            return {'digest_time': '07:00'}

    with live._build_lock(FOUNDER):
        out = live.build_letter(
            Db(), 'u1', FOUNDER, day=DAY, emails=[],
            full_brief=lambda: (_ for _ in ()).throw(
                AssertionError('a second build wrote')))
    assert 'another letter ledger build is running' in out['error']
    assert not engine.state_exists(live.state_path(FOUNDER))


def test_a_lease_left_by_a_dead_build_expires(monkeypatch):
    owner = 'dead-build'
    key = 'lock:ledger_build:' + live._local(FOUNDER)
    assert app_state.acquire_lease(key, owner, 3600)
    with pytest.raises(live.LedgerBusyError):
        with live._build_lock(FOUNDER):
            pass
    with neutral_session(app_state._db()) as conn:
        conn.execute(
            "UPDATE app_state SET updated_at = datetime('now', '-2 hours') "
            "WHERE key = ?", (key,))
    with live._build_lock(FOUNDER) as lease:
        lease.refresh()


# --------------------------------------------------------- parent actions

def test_parent_actions_keep_click_order_across_queue_and_drain():
    path = live.state_path(FOUNDER)
    engine.save_state(_state_with_row(), FOUNDER, path=path)

    with live._build_lock(FOUNDER):                 # a build owns the ledger
        first = live.dismiss_row(FOUNDER, 'r1', day=DAY)
        second = live.undismiss_row(FOUNDER, 'r1', day=DAY)
        third = live.dismiss_row(FOUNDER, 'r1', day=DAY)
    assert first['queued'] and second['queued'] and third['queued']
    queue_path = live.parent_action_path(FOUNDER, path=path)
    with live._action_queue_lock(queue_path):
        queued = live._read_parent_actions(queue_path)
    assert [item['action'] for item in queued] == [
        'dismiss', 'undismiss', 'dismiss']

    # The next click drains the queue first, in order, then applies itself.
    final = live.undismiss_row(FOUNDER, 'r1', day=DAY)
    assert final['ok'] and not final.get('queued')
    saved = engine.load_state(FOUNDER, path=path)
    assert saved['rows']['r1']['status'] == 'open'
    assert [h['mode'] for h in saved['history']] == [
        'parent_dismiss', 'parent_undismiss', 'parent_dismiss',
        'parent_undismiss']
    with live._action_queue_lock(queue_path):
        assert live._read_parent_actions(queue_path) == []


def test_concurrent_queue_and_drain_lose_no_click():
    path = live.state_path(FOUNDER)
    queue_path = live.parent_action_path(FOUNDER, path=path)
    errors = []
    queued_ids = []
    guard = threading.Lock()

    def click(n):
        try:
            item = live._queue_parent_action(
                FOUNDER, 'r1', 'dismiss' if n % 2 == 0 else 'undismiss',
                DAY, path)
            with guard:
                queued_ids.append(item['id'])
        except Exception as err:                    # pragma: no cover
            errors.append(err)

    threads = [threading.Thread(target=click, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    with live._action_queue_lock(queue_path):
        stored = live._read_parent_actions(queue_path)
    assert sorted(item['id'] for item in stored) == sorted(queued_ids)

    # Ack-by-id removes exactly those ids and keeps the order of the rest.
    keep = stored[-3:]
    live._ack_parent_actions(
        FOUNDER, [item['id'] for item in stored[:-3]], path)
    with live._action_queue_lock(queue_path):
        assert [i['id'] for i in live._read_parent_actions(queue_path)] == [
            i['id'] for i in keep]


def test_the_queue_lock_is_exclusive_and_gives_up_after_a_bounded_wait(
        monkeypatch):
    monkeypatch.setattr(live, 'QUEUE_LOCK_WAIT_SECONDS', 0.2)
    queue_path = live.parent_action_path(FOUNDER)
    with live._action_queue_lock(queue_path):
        with pytest.raises(live.ActionQueueLockTimeout):
            with live._action_queue_lock(queue_path):
                pass
    with live._action_queue_lock(queue_path):       # free again
        pass
