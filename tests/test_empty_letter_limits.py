"""An empty letter is held, never mailed, and no longer re-read forever."""
import os
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app_state
import empty_letter_limits as ell
import oneshot_digest as od

DAY = '2026-11-18'
NOW = datetime(2026, 11, 18, 15, 0, tzinfo=timezone.utc)


@pytest.fixture
def store(monkeypatch):
    data = {}
    monkeypatch.setattr(app_state, 'get', lambda k: data.get(k))
    monkeypatch.setattr(app_state, 'set', lambda k, v: data.__setitem__(k, v))
    monkeypatch.delenv('EMPTY_LETTER_RETRY_LIMITS', raising=False)
    return data


def _holds(n, user='u1', last=NOW):
    for i in range(n):
        ell.record_hold(user, DAY, now_utc=last)


def test_switch(monkeypatch):
    monkeypatch.delenv('EMPTY_LETTER_RETRY_LIMITS', raising=False)
    assert ell.enabled()
    for v in ('0', 'false', 'No', ' OFF '):
        monkeypatch.setenv('EMPTY_LETTER_RETRY_LIMITS', v)
        assert not ell.enabled()
    monkeypatch.setenv('EMPTY_LETTER_RETRY_LIMITS', '1')
    assert ell.enabled()


def test_fail_open_on_broken_app_state(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('db down')
    monkeypatch.setattr(app_state, 'get', boom)
    monkeypatch.setattr(app_state, 'set', boom)
    monkeypatch.delenv('EMPTY_LETTER_RETRY_LIMITS', raising=False)
    assert ell.rescue_done_today('u1', DAY) is False
    ell.mark_rescue_done('u1', DAY)
    ell.record_hold('u1', DAY)
    assert ell.catch_up_must_wait('u1', DAY) == (False, '')


def test_no_record_allows(store):
    assert ell.catch_up_must_wait('u1', DAY, now_utc=NOW) == (False, '')


def test_one_hold_allows_immediate_retry(store):
    _holds(1)
    assert ell.catch_up_must_wait('u1', DAY, now_utc=NOW) == (False, '')


def test_two_recent_holds_wait(store):
    _holds(2)
    wait, why = ell.catch_up_must_wait(
        'u1', DAY, now_utc=NOW + timedelta(hours=1))
    assert wait and why


def test_old_second_hold_allows(store):
    _holds(2)
    assert ell.catch_up_must_wait(
        'u1', DAY, now_utc=NOW + timedelta(hours=3, minutes=1)) == (False, '')


def test_four_holds_stop_for_the_day(store):
    _holds(4)
    wait, why = ell.catch_up_must_wait(
        'u1', DAY, now_utc=NOW + timedelta(hours=10))
    assert wait and 'tomorrow' in why


def test_new_day_resets(store):
    _holds(4)
    assert ell.catch_up_must_wait('u1', '2026-11-19', now_utc=NOW) == (False, '')


def test_other_family_unaffected(store):
    _holds(4)
    assert ell.catch_up_must_wait('u2', DAY, now_utc=NOW) == (False, '')


def test_switch_off_never_waits(store, monkeypatch):
    _holds(4)
    monkeypatch.setenv('EMPTY_LETTER_RETRY_LIMITS', '0')
    assert ell.catch_up_must_wait('u1', DAY, now_utc=NOW) == (False, '')


# ---- ensure_one_brain_letter_has_row -------------------------------------

def _empty():
    return {'summary': '', 'events': [], 'action_items': [],
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}


@pytest.fixture
def wired(monkeypatch, store):
    calls = {'rescue': 0}
    outcome = {'stamp': 'searched'}

    def fake_rescue(user_id, parsed, children, emails, today_iso, client,
                    model, **kw):
        calls['rescue'] += 1
        parsed['_empty_rescue'] = outcome['stamp']
        if outcome['stamp'] == 'error':
            parsed['error'] = od.EMPTY_LETTER_RESCUE_ERROR
        return parsed, list(emails)

    monkeypatch.setattr(od, 'rescue_empty_letter', fake_rescue)
    monkeypatch.setattr(od, 'stamp_stored_school_days',
                        lambda db, uid, em, parsed, today: parsed)
    monkeypatch.setattr(od, 'recover_published_school_days',
                        lambda parsed, *a, **k: parsed)
    import stored_letter_recovery
    monkeypatch.setattr(stored_letter_recovery, 'review_stored_candidates',
                        lambda db, uid, parsed, emails, *a, **k:
                        (parsed, emails))
    return calls, outcome


def _ensure(live):
    return od.ensure_one_brain_letter_has_row(
        MagicMock(), 'u1', 'a@b.c', _empty(), [], [], DAY, object(),
        'm', live=live)


def test_live_runs_lookback_once_then_skips_but_still_holds(wired, store):
    calls, _ = wired
    parsed, _e = _ensure(True)
    assert calls['rescue'] == 1
    assert parsed['error'] == od.EMPTY_LETTER_HOLD_ERROR
    assert ell.rescue_done_today('u1', DAY)
    parsed, _e = _ensure(True)
    assert calls['rescue'] == 1
    assert parsed['_empty_rescue'] == 'skip_done_today'
    assert parsed['error'] == od.EMPTY_LETTER_HOLD_ERROR
    assert parsed['_empty_hold'] is True


def test_not_live_never_reads_or_writes_markers(wired, store):
    calls, _ = wired
    _ensure(False)
    _ensure(False)
    assert calls['rescue'] == 2
    assert store == {}
    # even with a marker present, a shadow still runs the look-back
    ell.mark_rescue_done('u1', DAY)
    _ensure(False)
    assert calls['rescue'] == 3


def test_errored_rescue_is_not_marked_done(wired, store):
    calls, outcome = wired
    outcome['stamp'] = 'error'
    _ensure(True)
    assert not ell.rescue_done_today('u1', DAY)
    _ensure(True)
    assert calls['rescue'] == 2


@pytest.mark.parametrize('stamp', ['searched', 'nothing_found'])
def test_a_lookback_that_found_nothing_is_marked(wired, store, stamp):
    _, outcome = wired
    outcome['stamp'] = stamp
    _ensure(True)
    assert ell.rescue_done_today('u1', DAY)


def test_a_lookback_that_recovered_rows_is_not_marked(wired, store):
    """If that build dies before it saves, the retry must look again."""
    calls, outcome = wired
    outcome['stamp'] = 'recovered'
    _ensure(True)
    assert not ell.rescue_done_today('u1', DAY)
    _ensure(True)
    assert calls['rescue'] == 2


def test_skip_injected_is_not_marked(wired, store):
    _, outcome = wired
    outcome['stamp'] = 'skip_injected'
    _ensure(True)
    assert not ell.rescue_done_today('u1', DAY)


def test_switch_off_live_behaves_as_before(wired, store, monkeypatch):
    calls, _ = wired
    monkeypatch.setenv('EMPTY_LETTER_RETRY_LIMITS', '0')
    _ensure(True)
    _ensure(True)
    assert calls['rescue'] == 2
    assert store == {}


def test_scheduler_gate_is_the_decision_function():
    """No cheap pattern exists for driving the catch-up loop end to end, so
    the decision function is tested above and the wiring is checked here."""
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), 'scheduler.py')).read()
    gate = src.index('empty_letter_limits')
    shared = src.index('ONE SHARED LIMIT ON EXTRA BUILDS')
    create = src.index("create_digest_job(primary_uid, trigger_source='catch_up')")
    assert gate < shared < create
