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
