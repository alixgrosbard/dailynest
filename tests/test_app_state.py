"""app_state: the small key/value table that replaced the run-now and
once-a-day dot-files on the Render disk (docs/postgres/DISK_FILES_INVENTORY.md).

The Postgres twin of the four Database methods is covered in
tests/test_database_dual_translation.py; this file covers the `app_state`
helper module and what the modules that moved onto it promise.
"""

import os
import threading
from datetime import datetime

import pytest

import app_state


@pytest.fixture(autouse=True)
def _own_database(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'app_state.db'))


def test_get_set_delete_round_trip():
    assert app_state.get('k') is None
    app_state.set('k', 'v1')
    assert app_state.get('k') == 'v1'
    app_state.set('k', 'v2')
    assert app_state.get('k') == 'v2'
    app_state.delete('k')
    assert app_state.get('k') is None


def test_claim_is_true_for_absent_or_different_and_false_for_same():
    assert app_state.claim('day', '2026-09-30') is True
    assert app_state.claim('day', '2026-09-30') is False
    assert app_state.claim('day', '2026-10-01') is True
    assert app_state.get('day') == '2026-10-01'


def test_claim_has_exactly_one_winner_when_many_ask_at_once():
    wins = []
    barrier = threading.Barrier(8)

    def go():
        barrier.wait()
        wins.append(app_state.claim('race', 'today'))

    threads = [threading.Thread(target=go) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert wins.count(True) == 1 and wins.count(False) == 7


def test_migrate_legacy_file_carries_an_old_value_in(tmp_path):
    old = tmp_path / '.old_token'
    old.write_text('spent-token\n')
    app_state.migrate_legacy_file('run_now:x', str(old))
    assert app_state.get('run_now:x') == 'spent-token'


def test_migrate_legacy_file_never_overwrites_the_table(tmp_path):
    old = tmp_path / '.old_token'
    old.write_text('older')
    app_state.set('run_now:x', 'newer')
    app_state.migrate_legacy_file('run_now:x', str(old))
    assert app_state.get('run_now:x') == 'newer'


def test_migrate_legacy_file_swallows_a_missing_or_empty_file(tmp_path):
    app_state.migrate_legacy_file('k', str(tmp_path / 'nope'))
    assert app_state.get('k') is None
    empty = tmp_path / 'empty'
    empty.write_text('  \n')
    app_state.migrate_legacy_file('k', str(empty))
    assert app_state.get('k') is None


def test_migrate_legacy_file_swallows_an_unreachable_database(tmp_path, monkeypatch):
    old = tmp_path / '.old'
    old.write_text('x')

    def boom(*a, **k):
        raise RuntimeError('db down')

    monkeypatch.setattr(app_state, 'get', boom)
    app_state.migrate_legacy_file('k', str(old))    # must not raise


def _age(key, days):
    """Make a row look `days` old (test setup only)."""
    from datetime import datetime, timedelta
    when = (datetime.utcnow() - timedelta(days=days)).strftime('%Y-%m-%d %H:%M:%S')
    with app_state._db()._connection() as conn:
        conn.execute("UPDATE app_state SET updated_at = ? WHERE key = ?",
                     (when, key))


def test_prune_deletes_only_old_rows_under_the_prefix():
    app_state.set('day_claim:x:old', '1')
    app_state.set('day_claim:x:new', '1')
    app_state.set('day_claim:y:old', '1')
    _age('day_claim:x:old', 20)
    _age('day_claim:y:old', 20)
    assert app_state.prune('day_claim:x:', 14) == 1
    assert app_state.get('day_claim:x:old') is None
    assert app_state.get('day_claim:x:new') == '1'
    assert app_state.get('day_claim:y:old') == '1'      # other prefix, kept
    assert app_state.prune('day_claim:x:', 14) == 0     # nothing left to do


def test_prune_treats_underscore_and_percent_in_the_prefix_literally():
    app_state.set('a_b:old', '1')
    app_state.set('aXb:old', '1')
    app_state.set('a%b:old', '1')
    app_state.set('a\\b:old', '1')
    for k in ('a_b:old', 'aXb:old', 'a%b:old', 'a\\b:old'):
        _age(k, 30)
    assert app_state.prune('a_b:', 14) == 1
    assert app_state.get('aXb:old') == '1'
    assert app_state.prune('a%b:', 14) == 1
    assert app_state.get('aXb:old') == '1'
    assert app_state.prune('a\\b:', 14) == 1
    assert app_state.get('aXb:old') == '1'


def test_prune_is_case_sensitive_and_refuses_an_empty_prefix():
    app_state.set('Day:old', '1')
    _age('Day:old', 30)
    assert app_state.prune('day:', 14) == 0
    assert app_state.get('Day:old') == '1'
    with pytest.raises(ValueError):
        app_state.prune('', 14)
    assert app_state.get('Day:old') == '1'


def test_get_json_and_set_json_round_trip():
    assert app_state.get_json('j') is None
    assert app_state.get_json('j', {}) == {}
    app_state.set_json('j', {'b': [1, 2], 'a': 'x'})
    assert app_state.get_json('j') == {'b': [1, 2], 'a': 'x'}
    assert app_state.get('j') == '{"a": "x", "b": [1, 2]}'    # sorted keys


def test_get_json_returns_the_default_for_text_that_is_not_json():
    app_state.set('j', 'not json {')
    assert app_state.get_json('j') is None
    assert app_state.get_json('j', 'fallback') == 'fallback'


def test_migrate_legacy_json_file_carries_a_json_file_in(tmp_path):
    old = tmp_path / 'old.json'
    old.write_text('{"done": ["u1"], "n": 2}')
    app_state.migrate_legacy_json_file('cursor:x', str(old))
    assert app_state.get_json('cursor:x') == {'done': ['u1'], 'n': 2}


def test_migrate_legacy_json_file_never_overwrites_the_table(tmp_path):
    old = tmp_path / 'old.json'
    old.write_text('{"v": "older"}')
    app_state.set_json('cursor:x', {'v': 'newer'})
    app_state.migrate_legacy_json_file('cursor:x', str(old))
    assert app_state.get_json('cursor:x') == {'v': 'newer'}


def test_migrate_legacy_json_file_swallows_bad_input(tmp_path, monkeypatch):
    app_state.migrate_legacy_json_file('k', str(tmp_path / 'nope'))
    bad = tmp_path / 'bad.json'
    bad.write_text('{ not json')
    app_state.migrate_legacy_json_file('k', str(bad))
    assert app_state.get('k') is None

    def boom(*a, **k):
        raise RuntimeError('db down')
    good = tmp_path / 'good.json'
    good.write_text('{}')
    monkeypatch.setattr(app_state, 'get', boom)
    app_state.migrate_legacy_json_file('k', str(good))    # must not raise


# --------------------------------------------------------------------- #
# The modules that moved onto it                                         #
# --------------------------------------------------------------------- #

def test_a_token_spent_on_disk_before_the_move_does_not_fire_again(
        tmp_path, monkeypatch):
    import coverage_sweep as cs
    monkeypatch.setattr(cs, '_marker_dir', lambda: str(tmp_path))
    (tmp_path / '.coverage_sweep_run_now').write_text('tuesday')
    monkeypatch.setenv('COVERAGE_SWEEP_RUN_NOW', 'tuesday')
    assert cs.pending_run_now_token() == ''
    monkeypatch.setenv('COVERAGE_SWEEP_RUN_NOW', 'wednesday')
    assert cs.pending_run_now_token() == 'wednesday'


def test_a_day_claimed_on_disk_before_the_move_stays_claimed(
        tmp_path, monkeypatch):
    import coverage_sweep as cs
    monkeypatch.setattr(cs, '_marker_dir', lambda: str(tmp_path))
    (tmp_path / '.coverage_sweep_day').write_text('2026-08-27')
    assert cs.claim_today(now_utc=datetime(2026, 8, 27, 2, 20)) is False
    assert cs.claim_today(now_utc=datetime(2026, 8, 28, 2, 20)) is True


def test_only_one_of_two_sweeps_can_spend_the_same_token(tmp_path, monkeypatch):
    import coverage_sweep as cs
    monkeypatch.setattr(cs, '_marker_dir', lambda: str(tmp_path))
    assert cs.consume_run_now('tuesday') is True
    assert cs.consume_run_now('tuesday') is False


def test_a_day_claim_that_cannot_be_remembered_still_runs(monkeypatch):
    """Refusing would mean never running at all, which is worse."""
    import coverage_sweep as cs

    def boom(*a, **k):
        raise RuntimeError('db down')

    monkeypatch.setattr(app_state, 'claim', boom)
    assert cs.claim_today() is True


def test_a_token_that_cannot_be_remembered_refuses(monkeypatch):
    import coverage_sweep as cs
    import digest_recovery as dr

    def boom(*a, **k):
        raise RuntimeError('db down')

    monkeypatch.setattr(app_state, 'claim', boom)
    monkeypatch.setenv('DIGEST_RECOVERY_RUN_NOW', 'go')
    assert dr.run_now_requested() is False
    assert cs.consume_run_now('tuesday') is False


def test_rehearsals_done_on_disk_before_the_move_are_not_done_twice(
        tmp_path, monkeypatch):
    import dress_rehearsal
    monkeypatch.setattr(dress_rehearsal, '_marker_dir', lambda: str(tmp_path))
    target = datetime(2026, 9, 30, 7, 0)
    key = dress_rehearsal._claim_key('mom@example.com', target)
    (tmp_path / '.dress_rehearsal_claimed').write_text(key + '\n')
    assert dress_rehearsal.claim_rehearsal('mom@example.com', target) is False
    assert dress_rehearsal.claim_rehearsal('other@example.com', target) is True
    assert dress_rehearsal.claim_rehearsal('other@example.com', target) is False


def test_no_dot_file_is_written_any_more(tmp_path, monkeypatch):
    import coverage_sweep as cs
    import digest_recovery as dr
    import dress_rehearsal
    import drip_scheduler
    import school_calendar_search as scs
    import source_link_cleanup as slc
    for mod, attr in ((cs, '_marker_dir'), (dr, '_marker_dir'),
                      (dress_rehearsal, '_marker_dir'), (slc, '_marker_dir'),
                      (drip_scheduler, '_expire_marker_dir'),
                      (scs, '_disk_dir')):
        monkeypatch.setattr(mod, attr, lambda: str(tmp_path))
    monkeypatch.setenv('COVERAGE_SWEEP_RUN_NOW', 'a')
    monkeypatch.setenv('DIGEST_RECOVERY_RUN_NOW', 'a')
    monkeypatch.setenv('DRESS_REHEARSAL_RUN_NOW', 'a')
    monkeypatch.setenv('SOURCE_LINK_CLEANUP_RUN_NOW', 'a')
    monkeypatch.setenv('DRIP_BACKLOG_EXPIRE_NOW', 'a')
    monkeypatch.setenv('SCHOOL_CALENDAR_WEB_SEARCH_RUN_NOW', 'a')
    cs.consume_run_now('a'); cs.claim_today()
    dr.run_now_requested()
    dress_rehearsal.run_now_requested()
    dress_rehearsal.claim_rehearsal('a@b.c', datetime(2026, 9, 30, 7, 0))
    slc.consume_run_now('a'); slc.claim_today()
    drip_scheduler.expire_backlog_requested()
    scs.consume_run_now('a'); scs.claim_today()
    dots = [n for n in os.listdir(tmp_path) if n.startswith('.')]
    assert dots == [], f'these still write dot-files: {dots}'


# --------------------------------------------------------------------- #
# Rehearsal claims are pruned                                            #
# --------------------------------------------------------------------- #

def test_old_rehearsal_claims_are_pruned_once_a_day(tmp_path, monkeypatch):
    import dress_rehearsal as dr
    monkeypatch.setattr(dr, '_marker_dir', lambda: str(tmp_path))
    old_target = datetime(2026, 9, 1, 7, 0)
    fresh_target = datetime(2026, 9, 30, 7, 0)
    old_key = dr._CLAIM_KEY_PREFIX + dr._claim_key('old@example.com', old_target)
    app_state.set(old_key, '1')
    _age(old_key, 20)
    # Another day-claim family that must never be touched.
    app_state.set('day_claim:coverage_sweep', '2026-09-01')
    _age('day_claim:coverage_sweep', 40)

    assert dr.claim_rehearsal('new@example.com', fresh_target) is True
    assert app_state.get(old_key) is None
    assert app_state.get('day_claim:coverage_sweep') == '2026-09-01'
    assert app_state.get(dr._PRUNE_DAY_KEY)             # today's date

    # A second claim the same day does not prune again.
    app_state.set(old_key, '1')
    _age(old_key, 20)
    assert dr.claim_rehearsal('newer@example.com', fresh_target) is True
    assert app_state.get(old_key) == '1'


def test_recent_rehearsal_claims_survive_the_prune(tmp_path, monkeypatch):
    import dress_rehearsal as dr
    monkeypatch.setattr(dr, '_marker_dir', lambda: str(tmp_path))
    target = datetime(2026, 9, 30, 7, 0)
    assert dr.claim_rehearsal('mom@example.com', target) is True
    app_state.delete(dr._PRUNE_DAY_KEY)                 # force a prune pass
    assert dr.claim_rehearsal('other@example.com', target) is True
    assert dr.claim_rehearsal('mom@example.com', target) is False   # still claimed


def test_a_failed_prune_never_stops_a_rehearsal(tmp_path, monkeypatch):
    import dress_rehearsal as dr
    monkeypatch.setattr(dr, '_marker_dir', lambda: str(tmp_path))

    def boom(*a, **k):
        raise RuntimeError('prune blew up')
    monkeypatch.setattr(app_state, 'prune', boom)
    assert dr.claim_rehearsal('mom@example.com', datetime(2026, 9, 30, 7, 0)) is True


# ---------------------------------------------------------------------------
# leases: a lock kept in the database instead of an fcntl file lock
# ---------------------------------------------------------------------------

def test_lease_is_taken_when_absent_and_refused_to_a_second_owner():
    assert app_state.acquire_lease('lock:x', 'alice', 60) is True
    assert app_state.acquire_lease('lock:x', 'bob', 60) is False
    assert app_state.get('lock:x') == 'alice'          # bob changed nothing


def _stamp(key):
    with app_state._db()._connection() as conn:
        return conn.execute(
            "SELECT updated_at FROM app_state WHERE key = ?", (key,)).fetchone()[0]


def test_the_same_owner_can_take_its_own_lease_again_and_refreshes_it():
    assert app_state.acquire_lease('lock:x', 'alice', 60) is True
    _age('lock:x', 30 / 86400)                         # 30 seconds old, ttl 60
    aged = _stamp('lock:x')
    assert app_state.acquire_lease('lock:x', 'alice', 60) is True
    assert app_state.get('lock:x') == 'alice'
    assert _stamp('lock:x') > aged                     # moved forward to now


def test_an_expired_lease_is_taken_over_and_a_live_one_is_not():
    assert app_state.acquire_lease('lock:x', 'alice', 60) is True
    _age('lock:x', 1 / 24 / 60 * 2)                    # two minutes old
    assert app_state.acquire_lease('lock:x', 'bob', 600) is False   # ttl not up
    assert app_state.acquire_lease('lock:x', 'bob', 60) is True     # ttl up
    assert app_state.get('lock:x') == 'bob'
    assert app_state.acquire_lease('lock:x', 'alice', 60) is False  # bob is live


def test_release_only_lets_go_of_your_own_lease():
    app_state.acquire_lease('lock:x', 'alice', 60)
    app_state.release_lease('lock:x', 'bob')           # not the holder
    assert app_state.get('lock:x') == 'alice'
    app_state.release_lease('lock:x', 'alice')
    assert app_state.get('lock:x') is None
    app_state.release_lease('lock:x', 'alice')         # nothing to release: fine
    assert app_state.acquire_lease('lock:x', 'bob', 60) is True


def test_a_taken_over_holder_cannot_release_the_new_holders_lease():
    app_state.acquire_lease('lock:x', 'alice', 60)
    _age('lock:x', 1)
    assert app_state.acquire_lease('lock:x', 'bob', 60) is True
    app_state.release_lease('lock:x', 'alice')         # alice woke up late
    assert app_state.get('lock:x') == 'bob'


def test_a_lease_needs_a_positive_ttl():
    for bad in (0, -5):
        with pytest.raises(ValueError):
            app_state.acquire_lease('lock:x', 'alice', bad)
    assert app_state.get('lock:x') is None


def test_leases_on_different_keys_do_not_block_each_other():
    assert app_state.acquire_lease('lock:a', 'alice', 60) is True
    assert app_state.acquire_lease('lock:b', 'bob', 60) is True


def test_lease_has_exactly_one_holder_when_many_ask_at_once():
    wins = []
    barrier = threading.Barrier(8)

    def go(n):
        barrier.wait()
        wins.append((n, app_state.acquire_lease('lock:race', 'owner-%d' % n, 60)))

    threads = [threading.Thread(target=go, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    winners = [n for n, ok in wins if ok]
    assert len(winners) == 1
    assert app_state.get('lock:race') == 'owner-%d' % winners[0]
