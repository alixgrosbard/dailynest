"""Only one running copy of the site runs the scheduler.

The /tmp file lock only picks a worker on one machine. Once the disk comes
off the web service, a no-downtime deploy runs two machines for a minute or
two, and each would start its own scheduler: two of every catch-up pass and
send-hold release. The database lease (`scheduler_lease.py`) picks one.
"""

import threading
from datetime import datetime, timedelta

import pytest

import app_state
import scheduler_lease as sl


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    monkeypatch.delenv('SCHEDULER_LEASE', raising=False)
    monkeypatch.setattr(sl, '_OWNER', 'box-a:1:aaaa')
    sl._held.clear()
    yield
    sl._held.clear()


def _age_lease(seconds):
    when = (datetime.utcnow() - timedelta(seconds=seconds)).strftime(
        '%Y-%m-%d %H:%M:%S')
    with app_state._db()._connection() as conn:
        conn.execute("UPDATE app_state SET updated_at = ? WHERE key = ?",
                     (when, sl.LEASE_KEY))


def _no_sleep(_s):
    return None


# ------------------------------------------------------------- the switch

def test_switch_is_on_unless_turned_off(monkeypatch):
    assert sl.enabled()
    for off in ('0', 'false', 'off', 'no'):
        monkeypatch.setenv('SCHEDULER_LEASE', off)
        assert not sl.enabled()
    monkeypatch.setenv('SCHEDULER_LEASE', '1')
    assert sl.enabled()


# ------------------------------------------------------- against a real row

def test_first_copy_takes_it_second_copy_waits():
    assert sl.wait_for_lease(sleep=_no_sleep)
    assert sl.held()
    assert app_state.get(sl.LEASE_KEY) == 'box-a:1:aaaa'
    # Another machine asks: refused while box A keeps renewing.
    assert not app_state.acquire_lease(sl.LEASE_KEY, 'box-b:1:bbbb',
                                       sl.TTL_SECONDS)


def test_second_copy_takes_over_when_first_stops_renewing(monkeypatch):
    assert sl.wait_for_lease(sleep=_no_sleep)
    _age_lease(sl.TTL_SECONDS + 5)
    assert app_state.acquire_lease(sl.LEASE_KEY, 'box-b:1:bbbb',
                                   sl.TTL_SECONDS)
    assert app_state.get(sl.LEASE_KEY) == 'box-b:1:bbbb'


def test_release_lets_the_next_copy_in_at_once():
    assert sl.wait_for_lease(sleep=_no_sleep)
    sl.release()
    assert not sl.held()
    assert app_state.get(sl.LEASE_KEY) is None
    assert app_state.acquire_lease(sl.LEASE_KEY, 'box-b:1:bbbb',
                                   sl.TTL_SECONDS)


def test_release_never_frees_someone_elses_lease():
    assert sl.wait_for_lease(sleep=_no_sleep)
    _age_lease(sl.TTL_SECONDS + 5)
    assert app_state.acquire_lease(sl.LEASE_KEY, 'box-b:1:bbbb',
                                   sl.TTL_SECONDS)
    sl.release()
    assert app_state.get(sl.LEASE_KEY) == 'box-b:1:bbbb'


def test_waiting_copy_polls_until_the_holder_goes():
    app_state.acquire_lease(sl.LEASE_KEY, 'box-b:1:bbbb', sl.TTL_SECONDS)
    polls = []

    def _sleep(s):
        polls.append(s)
        if len(polls) == 3:
            app_state.release_lease(sl.LEASE_KEY, 'box-b:1:bbbb')

    assert sl.wait_for_lease(sleep=_sleep, poll_seconds=7)
    assert polls == [7, 7, 7]
    assert app_state.get(sl.LEASE_KEY) == 'box-a:1:aaaa'


def test_wait_can_be_stopped():
    app_state.acquire_lease(sl.LEASE_KEY, 'box-b:1:bbbb', sl.TTL_SECONDS)
    stop = threading.Event()

    def _sleep(_s):
        stop.set()

    assert sl.wait_for_lease(sleep=_sleep, stop=stop) is False
    assert not sl.held()


# ------------------------------------------------------ failures and loss

def test_database_error_never_counts_as_holding_it():
    calls = []

    def _acquire(key, owner, ttl):
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError('database unreachable')
        return True

    assert sl.wait_for_lease(acquire=_acquire, sleep=_no_sleep)
    assert len(calls) == 3


def test_heartbeat_stops_scheduler_when_another_copy_took_over():
    answers = iter([True, True, False])
    lost = threading.Event()
    sl._held.set()
    t = sl.start_heartbeat(lost.set, acquire=lambda *a: next(answers),
                           sleep=_no_sleep, daemon=True)
    t.join(2)
    assert lost.is_set()
    assert not sl.held()


def test_heartbeat_rides_out_a_short_database_blip():
    clock = [0.0]
    seq = iter(['err', 'err', True, 'stop'])
    stop = threading.Event()
    lost = threading.Event()

    def _acquire(*_a):
        v = next(seq)
        if v == 'err':
            raise RuntimeError('blip')
        if v == 'stop':
            stop.set()
            return True
        return v

    def _sleep(_s):
        clock[0] += 10

    t = sl.start_heartbeat(lost.set, acquire=_acquire, sleep=_sleep,
                           ttl_seconds=90, clock=lambda: clock[0], stop=stop)
    t.join(2)
    assert not lost.is_set()


def test_heartbeat_gives_up_after_failing_longer_than_the_ttl():
    clock = [0.0]
    lost = threading.Event()

    def _acquire(*_a):
        raise RuntimeError('down')

    def _sleep(_s):
        clock[0] += 30

    sl._held.set()
    t = sl.start_heartbeat(lost.set, acquire=_acquire, sleep=_sleep,
                           ttl_seconds=90, clock=lambda: clock[0])
    t.join(2)
    assert lost.is_set()
    assert not sl.held()


def test_status_names_the_holder():
    sl.wait_for_lease(sleep=_no_sleep)
    s = sl.status()
    assert s['held_here'] and s['holder'] == 'box-a:1:aaaa'


# ------------------------------------------------------ wired into the site

def test_scheduler_start_waits_for_the_lease_before_building():
    src = open('web_server.py').read()
    start = src.index('def _start_scheduler():')
    body = src[start:src.index('def _on_scheduler_lease_lost', start)]
    wait = body.index('_sl.wait_for_lease()')
    build = body.index('scheduler = MultiUserScheduler()')
    beat = body.index('_sl.start_heartbeat(')
    assert wait < build < beat
