"""The pager's memory lives in the database, guarded by a database lease.

It used to be `letter_outage_pager.json` and an `fcntl` lock beside
dailynest.db on the Render disk (docs/postgres/DISK_FILES_INVENTORY.md). A
file on that disk pins the web service to it, and a file lock cannot guard a
second box. The promise that has to survive the move: two letters failing at
the same instant can never both start a paid agent or both email the founder.
"""

import json
import os
import threading
from datetime import datetime, timedelta, timezone

import pytest

import app_state
import letter_outage_pager as pager
import oneshot_digest


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    monkeypatch.delenv('CURSOR_API_KEY', raising=False)
    monkeypatch.delenv('CURSOR_OUTAGE_WEBHOOK_URL', raising=False)
    monkeypatch.delenv('CURSOR_OUTAGE_WEBHOOK_KEY', raising=False)
    monkeypatch.delenv('LETTER_OUTAGE_MAX_AGENTS', raising=False)
    monkeypatch.setattr(
        pager, 'fetch_agent_run',
        lambda *a, **k: {'missing': False, 'agent_id': (a[0] if a else ''),
                         'url': 'https://cursor.com/agents/x',
                         'run_id': 'run-1', 'run_status': 'RUNNING'})


def _at(minute=0):
    return datetime(2026, 9, 12, 8, minute, tzinfo=timezone.utc)


def _subject(who):
    return f'DailyNest: 2.0 digest failed closed for {who}@example.com'


BODY = 'Source bind uniqueness raised'


def _age_lock(days):
    when = (datetime.utcnow() - timedelta(days=days)).strftime(
        '%Y-%m-%d %H:%M:%S')
    with app_state._db()._connection() as conn:
        conn.execute("UPDATE app_state SET updated_at = ? WHERE key = ?",
                     (when, pager.LOCK_KEY))


# ------------------------------------------------------------ where it lives

def test_state_is_a_database_row_and_no_file_appears(tmp_path):
    pager.note_failclosed(_subject('amy'), BODY, now=_at())
    state = app_state.get_json(pager.STATE_KEY)
    assert state['day'] == '2026-09-12'
    assert len(state['sigs']['source_bind']['families']) == 1
    assert not os.path.exists(pager.state_path())
    assert not os.path.exists(pager.state_path() + '.lock')
    assert not os.path.exists(pager.state_path() + '.tmp')
    assert sorted(p.name for p in tmp_path.iterdir()
                  if p.name.startswith('letter_outage')) == []


def test_the_lease_is_given_back_after_every_call():
    pager.note_failclosed(_subject('amy'), BODY, now=_at())
    assert app_state.get(pager.LOCK_KEY) is None
    pager.sweep_active_incidents(now=_at(5))
    assert app_state.get(pager.LOCK_KEY) is None


def test_the_old_file_is_carried_across_once(tmp_path, monkeypatch):
    """A day already noted on disk before the move still counts: the next
    household is the SECOND one and starts the agent."""
    day = pager._today_et(_at())
    with open(pager.state_path(), 'w', encoding='utf-8') as fh:
        json.dump({'day': day, 'launches': 0, 'sigs': {'source_bind': {
            'families': [pager._household_key(_subject('amy'))],
            'alerted': 1}}}, fh)
    started = []
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    monkeypatch.setattr(
        pager, 'start_agent',
        lambda *a, **k: started.append(1) or {
            'url': 'https://cursor.com/agents/bc-x', 'agent_id': 'bc-x',
            'run_id': 'run-1'})
    out = pager.note_failclosed(_subject('ben'), BODY, now=_at(1))
    assert out['families'] == 2 and out['copy'] == 'agent'
    assert started == [1]
    # The file is not read again: the row wins, even if the file changes.
    with open(pager.state_path(), 'w', encoding='utf-8') as fh:
        json.dump({'day': day, 'launches': 0, 'sigs': {}}, fh)
    third = pager.note_failclosed(_subject('cam'), BODY, now=_at(2))
    assert third['families'] == 3 and started == [1]


# ------------------------------------------------------------ the lease

def test_a_lease_timeout_raises_a_clear_error(monkeypatch):
    monkeypatch.setattr(pager, 'LOCK_WAIT_SECONDS', 0.2)
    assert app_state.acquire_lease(pager.LOCK_KEY, 'someone-else', 60)
    with pytest.raises(pager.PagerLockTimeout):
        pager._with_lock(pager.state_path())
    with pytest.raises(pager.PagerLockTimeout):
        pager.note_failclosed(_subject('amy'), BODY, now=_at())
    with pytest.raises(pager.PagerLockTimeout):
        pager.sweep_active_incidents(now=_at())
    assert app_state.get(pager.LOCK_KEY) == 'someone-else'   # never stolen


def test_the_founder_email_still_goes_when_the_lease_times_out(monkeypatch):
    """oneshot_digest.maybe_alert_failclosed fails open to the plain email."""
    monkeypatch.setattr(pager, 'LOCK_WAIT_SECONDS', 0.2)
    assert app_state.acquire_lease(pager.LOCK_KEY, 'someone-else', 60)
    sent = []
    import notifications
    monkeypatch.setattr(
        notifications, 'send_alert_email',
        lambda subject, body, **k: sent.append(subject) or {
            'durable': True, 'status': 'queued'})
    oneshot_digest.maybe_alert_failclosed(_subject('amy'), BODY)
    assert len(sent) == 1


def test_a_lease_whose_holder_died_is_taken_over(monkeypatch):
    assert app_state.acquire_lease(pager.LOCK_KEY, 'dead-holder', 60)
    _age_lock(1)
    lease = pager._with_lock(pager.state_path())
    assert app_state.get(pager.LOCK_KEY) != 'dead-holder'
    lease.close()
    assert app_state.get(pager.LOCK_KEY) is None


def test_a_waiter_gets_the_lease_when_the_holder_lets_go(monkeypatch):
    monkeypatch.setattr(pager, 'LOCK_WAIT_SECONDS', 5)
    first = pager._with_lock(pager.state_path())
    got = []

    def waiter():
        lease = pager._with_lock(pager.state_path())
        got.append(True)
        lease.close()

    t = threading.Thread(target=waiter)
    t.start()
    t.join(0.3)
    assert got == []                     # still waiting
    first.close()
    t.join(5)
    assert got == [True]


def test_close_is_safe_twice_and_after_a_takeover():
    lease = pager._with_lock(pager.state_path())
    _age_lock(1)
    assert app_state.acquire_lease(pager.LOCK_KEY, 'new-holder', 60)
    lease.close()                        # must not free new-holder's lease
    lease.close()
    assert app_state.get(pager.LOCK_KEY) == 'new-holder'


def test_a_failed_release_never_raises(monkeypatch):
    lease = pager._with_lock(pager.state_path())

    def boom(*a, **k):
        raise RuntimeError('db down')

    monkeypatch.setattr(app_state, 'release_lease', boom)
    lease.close()                        # the lease just expires on its own


def test_an_unreachable_database_is_an_error_not_an_unguarded_run(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('db down')

    monkeypatch.setattr(app_state, 'acquire_lease', boom)
    with pytest.raises(RuntimeError):
        pager.note_failclosed(_subject('amy'), BODY, now=_at())


# ------------------------------------------------------------ state reads

def test_unreadable_state_is_an_empty_state(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('db down')

    monkeypatch.setattr(app_state, 'get_json', boom)
    assert pager._load_state(pager.state_path(), '2026-09-12') == {
        'day': '2026-09-12', 'sigs': {}, 'launches': 0}


def test_state_that_is_not_a_dict_is_an_empty_state():
    app_state.set(pager.STATE_KEY, '["not", "a", "dict"]')
    assert pager._load_state(pager.state_path(), '2026-09-12')['sigs'] == {}
    app_state.set(pager.STATE_KEY, '{ not json')
    assert pager._load_state(pager.state_path(), '2026-09-12')['sigs'] == {}


def test_a_failed_write_propagates(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('db down')

    monkeypatch.setattr(app_state, 'set_json', boom)
    with pytest.raises(RuntimeError):
        pager._dump_state(pager.state_path(), {'day': 'x', 'sigs': {}})


def test_a_new_eastern_day_keeps_a_running_helper_and_resets_the_cap():
    app_state.set_json(pager.STATE_KEY, {
        'day': '2026-09-11', 'launches': 2, 'sigs': {
            'source_bind': {'claimed': True, 'status': 'running',
                            'families': ['a', 'b']},
            'schema': {'claimed': True, 'status': 'finished',
                       'families': ['c']}}})
    state = pager._load_state(pager.state_path(), '2026-09-12')
    assert state['launches'] == 0
    assert list(state['sigs']) == ['source_bind']


# ------------------------------------------------------------ the race

def test_two_reports_at_once_launch_exactly_one_agent(monkeypatch):
    """The whole point of the lock. One family is already on the books;
    several more fail in the same instant. Exactly one of them may claim the
    launch, so exactly one paid agent starts."""
    monkeypatch.setenv('CURSOR_API_KEY', 'test-key')
    launched = []
    lock = threading.Lock()

    def fake_start(category, families, now=None, idempotency_key=None,
                   error_cls='', agent_id=None):
        with lock:
            launched.append((category, idempotency_key))
        return {'url': 'https://cursor.com/agents/bc-x',
                'agent_id': agent_id or 'bc-x', 'run_id': 'run-1'}

    monkeypatch.setattr(pager, 'start_agent', fake_start)
    first = pager.note_failclosed(_subject('amy'), BODY, now=_at())
    assert pager.acknowledge_alert(first) is True

    results = []
    errors = []
    barrier = threading.Barrier(6)

    def go(who):
        barrier.wait()
        try:
            results.append(pager.note_failclosed(
                _subject(who), BODY, now=_at(1)))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=go, args=(w,))
               for w in ('ben', 'cam', 'dan', 'eve', 'fay', 'gus')]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)

    assert errors == []
    assert len(results) == 6
    assert len(launched) == 1
    assert [r for r in results if r['copy'] == 'agent'] != []
    state = app_state.get_json(pager.STATE_KEY)
    assert state['launches'] == 1
    assert len(state['sigs']['source_bind']['families']) == 7
    # A pending launch alert is offered to every caller until it is
    # acknowledged, always under the ONE alert key the founder outbox dedupes
    # on, so the founder is mailed once however many callers see it.
    keys = {r.get('alert_key') for r in results if r.get('email')}
    assert keys == {'letter-outage:2026-09-12:source_bind:agent'}
    assert app_state.get(pager.LOCK_KEY) is None


def test_the_same_household_failing_at_once_is_one_family(
        monkeypatch):
    """Four reports for one household at once are still one family."""
    results = []
    barrier = threading.Barrier(4)

    def go():
        barrier.wait()
        results.append(pager.note_failclosed(
            _subject('amy'), BODY, now=_at(), household_id='hh-1'))

    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    state = app_state.get_json(pager.STATE_KEY)
    assert len(state['sigs']['source_bind']['families']) == 1
    assert len(results) == 4
