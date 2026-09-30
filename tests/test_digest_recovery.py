"""A letter killed by a restart gets sent anyway, once, to a named family.

The incident this covers: 2026-08-26, three deploys inside the 7am ET
send wave. The founder's scheduled job was orphaned, the watchdog's one
retry was killed too, and after that nothing looked at her again.

TIMEZONE DISCIPLINE (mistakes-ledger M3): no test pins a calendar date
and none reads the real wall clock for an assertion. Every test builds a
synthetic "now" from TODAY'S COMPUTED date in the account's own timezone
and writes every timestamp relative to that same anchor.

Nothing here makes a network call: dispatch is always injected.
"""

import os
import sqlite3
from datetime import datetime, time, timedelta

import pytest
import pytz

import digest_recovery as dr


# --------------------------------------------------------------------- #
# Helpers                                                                #
# --------------------------------------------------------------------- #

def _local_today_at(tz_str, hour, minute=0):
    tz = pytz.timezone(tz_str)
    today = datetime.now(tz).date()
    return tz.localize(datetime.combine(today, time(hour, minute)))


def _utc(dt):
    return dt.astimezone(pytz.utc)


def _utc_str(dt):
    return _utc(dt).strftime('%Y-%m-%d %H:%M:%S')


def _mk_user(db, email, digest_time='07:00', tz='America/New_York'):
    uid = db.create_user(email, 'g-' + email, 'Test Parent')
    conn = sqlite3.connect(str(db.db_path))
    conn.execute(
        "UPDATE users SET trial_ends_at = ?, onboarding_complete = 1, "
        "digest_time = ?, timezone = ? WHERE id = ?",
        ((datetime.now() + timedelta(days=30)).isoformat(),
         digest_time, tz, uid))
    hh_id = conn.execute(
        "SELECT household_id FROM users WHERE id = ?", (uid,)).fetchone()[0]
    conn.execute(
        "UPDATE households SET digest_time = ?, timezone = ? WHERE id = ?",
        (digest_time, tz, hh_id))
    conn.commit()
    conn.close()
    db.upsert_user_tokens(uid, 'access-tok', 'refresh-tok')
    return uid, hh_id


def _established(db, uid):
    """Two letters delivered weeks ago: an established family, so the
    ordinary watchdog patience applies (a family inside their first two
    letters gets FIRST_LETTERS_JOB_MINUTES; 2026-09-02, Kristin)."""
    conn = sqlite3.connect(str(db.db_path))
    for days in (30, 15):
        conn.execute(
            "INSERT INTO digest_history (user_id, email_count, "
            "items_extracted, digest_content, sent_at) "
            f"VALUES (?, 1, 1, 'x', datetime('now', '-{days} days'))",
            (uid,))
    conn.commit()
    conn.close()


def _add_job(db, uid, status, when_local, trigger='scheduled'):
    jid = db.create_digest_job(uid, trigger_source=trigger)
    conn = sqlite3.connect(str(db.db_path))
    conn.execute(
        "UPDATE digest_jobs SET status = ?, created_at = ? WHERE id = ?",
        (status, _utc_str(when_local), jid))
    conn.commit()
    conn.close()
    return jid


def _add_history(db, uid, when_local):
    conn = sqlite3.connect(str(db.db_path))
    conn.execute(
        "INSERT INTO digest_history (user_id, sent_at, subject) "
        "VALUES (?, ?, ?)",
        (uid, _utc_str(when_local), 'Briefing'))
    conn.commit()
    conn.close()


def test_horizon_empty_success_stops_recovery_without_claiming_an_email(
        temp_db):
    uid, _ = _mk_user(temp_db, 'alix@example.com')
    now = _utc(_local_today_at('America/New_York', 9))
    temp_db.record_horizon_empty_proof(
        uid, proof_key='today-seven',
        intended_slot=dr.slot_identity_utc(temp_db.get_user(uid), now))

    assert temp_db.get_user_digest_history(uid, limit=10) == []
    assert dr.has_letter_today(temp_db, temp_db.get_user(uid), now) is True
    assert dr.assess(temp_db, 'alix@example.com', now=now)['recover'] is False


def test_horizon_empty_proof_only_serves_its_exact_multi_slot_identity(
        temp_db):
    uid, _ = _mk_user(
        temp_db, 'two-slots@example.com', digest_time='07:00,11:00',
        tz='UTC')
    today = datetime.now(pytz.utc).date()
    seven = pytz.utc.localize(datetime.combine(today, time(7, 0)))
    temp_db.record_horizon_empty_proof(
        uid, proof_key='seven', intended_slot=seven.isoformat())

    assert dr.has_letter_today(
        temp_db, temp_db.get_user(uid), seven + timedelta(minutes=30)) is True
    assert dr.has_letter_today(
        temp_db, temp_db.get_user(uid),
        seven + timedelta(hours=4, minutes=30)) is False


class _Dispatch:
    """Stands in for the real pipeline. Records, never sends."""

    def __init__(self):
        self.calls = []

    def __call__(self, db, user_id, job_id):
        self.calls.append((user_id, job_id))


class _Alert:
    def __init__(self):
        self.calls = []

    def __call__(self, subject, body):
        self.calls.append((subject, body))


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, temp_dir):
    for var in ('DIGEST_RECOVERY_ENABLED', 'DIGEST_RECOVERY_ACCOUNTS',
                'DIGEST_RECOVERY_RUN_NOW', 'DIGEST_RETRY_LADDER',
                'DIGEST_MAX_ORPHAN_RETRIES', 'DIGESTS_PAUSED'):
        monkeypatch.delenv(var, raising=False)
    # Keep the run-now marker out of the real disk folder, and the
    # app_state table it now lives in out of the real database.
    monkeypatch.setattr(dr, '_marker_dir', lambda: temp_dir)
    monkeypatch.setenv('DATABASE_PATH', os.path.join(temp_dir, 'app_state.db'))
    dr._in_flight.clear()


# --------------------------------------------------------------------- #
# The retry ladder                                                       #
# --------------------------------------------------------------------- #

class TestRetryLadder:
    def test_first_orphan_always_retries_flag_or_not(self, monkeypatch):
        assert dr.should_retry_orphan(0) is True
        monkeypatch.setenv('DIGEST_RETRY_LADDER', '1')
        assert dr.should_retry_orphan(0) is True

    def test_flag_off_gives_up_after_one_exactly_as_before(self):
        assert dr.should_retry_orphan(1) is False
        assert dr.should_retry_orphan(2) is False

    def test_flag_on_retries_an_interrupted_retry(self, monkeypatch):
        monkeypatch.setenv('DIGEST_RETRY_LADDER', 'on')
        assert dr.should_retry_orphan(1) is True

    def test_ladder_is_capped(self, monkeypatch):
        monkeypatch.setenv('DIGEST_RETRY_LADDER', '1')
        assert dr.should_retry_orphan(2) is False
        monkeypatch.setenv('DIGEST_MAX_ORPHAN_RETRIES', '3')
        assert dr.should_retry_orphan(2) is True
        assert dr.should_retry_orphan(3) is False

    def test_cap_is_bounded_against_a_silly_value(self, monkeypatch):
        monkeypatch.setenv('DIGEST_MAX_ORPHAN_RETRIES', '99')
        assert dr.max_orphan_retries() == 4
        monkeypatch.setenv('DIGEST_MAX_ORPHAN_RETRIES', 'nonsense')
        assert dr.max_orphan_retries() == dr.DEFAULT_MAX_ORPHAN_RETRIES

    def test_garbage_retry_count_is_treated_as_the_first_try(self):
        assert dr.should_retry_orphan(None) is True
        assert dr.should_retry_orphan('') is True


class TestBackendsShareThePredicate:
    def test_sqlite_backend_asks_digest_recovery(self):
        import inspect
        import database
        src = inspect.getsource(database.Database.expire_stale_digest_jobs)
        assert 'should_retry_orphan' in src
        assert 'newer letter is already being written' in src

    def test_postgres_backend_asks_the_same_function(self):
        # Read the source rather than import it: psycopg2 is not installed
        # in the test image, and the point of the assertion is that the two
        # backends cannot drift on the predicate, not that pg imports.
        import pathlib
        src = pathlib.Path('database_pg.py').read_text(encoding='utf-8')
        assert 'should_retry_orphan' in src
        assert 'newer letter is already being written' in src
        assert 'def has_running_digest_job' in src


# --------------------------------------------------------------------- #
# Who is owed a letter                                                   #
# --------------------------------------------------------------------- #

class TestAssess:
    def test_a_family_past_their_time_with_nothing_is_recovered(self, temp_db):
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        now = _utc(_local_today_at('America/New_York', 9))
        verdict = dr.assess(temp_db, 'alix@example.com', now=now)
        assert verdict['recover'] is True
        assert verdict['user_id'] == uid

    def test_a_letter_already_sent_today_stops_everything(self, temp_db):
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        _add_history(temp_db, uid, _local_today_at('America/New_York', 7))
        now = _utc(_local_today_at('America/New_York', 9))
        verdict = dr.assess(temp_db, 'alix@example.com', now=now)
        assert verdict['recover'] is False
        assert 'already has' in verdict['skip']

    def test_a_successful_job_today_also_stops_it(self, temp_db):
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        _add_job(temp_db, uid, 'success',
                 _local_today_at('America/New_York', 7))
        now = _utc(_local_today_at('America/New_York', 9))
        assert dr.assess(temp_db, 'alix@example.com', now=now)['recover'] is False

    def test_yesterdays_letter_does_not_count_as_todays(self, temp_db):
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        _add_history(temp_db, uid,
                     _local_today_at('America/New_York', 7) - timedelta(days=1))
        now = _utc(_local_today_at('America/New_York', 9))
        assert dr.assess(temp_db, 'alix@example.com', now=now)['recover'] is True

    def test_before_their_send_time_we_wait(self, temp_db):
        _mk_user(temp_db, 'alix@example.com')
        now = _utc(_local_today_at('America/New_York', 6))
        verdict = dr.assess(temp_db, 'alix@example.com', now=now)
        assert verdict['recover'] is False
        assert 'not their send time' in verdict['skip']

    def test_the_grace_period_is_respected(self, temp_db):
        _mk_user(temp_db, 'alix@example.com')
        just_after = _utc(_local_today_at('America/New_York', 7, 5))
        assert dr.assess(temp_db, 'alix@example.com',
                         now=just_after)['recover'] is False
        past_grace = _utc(_local_today_at('America/New_York', 7, 25))
        assert dr.assess(temp_db, 'alix@example.com',
                         now=past_grace)['recover'] is True

    def test_the_run_now_token_relaxes_only_the_clock(self, temp_db):
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        before = _utc(_local_today_at('America/New_York', 6))
        assert dr.assess(temp_db, 'alix@example.com', now=before,
                         force=True)['recover'] is True
        # ...but never over a letter she already has.
        _add_history(temp_db, uid, _local_today_at('America/New_York', 5))
        assert dr.assess(temp_db, 'alix@example.com', now=before,
                         force=True)['recover'] is False

    def test_a_running_job_is_not_raced(self, temp_db):
        # The job keeps the created_at create_digest_job writes rather than
        # being back-dated. _job_running reads get_latest_digest_job, which
        # runs the stale sweep first, and that sweep reads the REAL clock —
        # so a back-dated 'running' row silently becomes 'failed' whenever
        # the suite happens to run more than 25 minutes past the hour the
        # test picked, and the assertion below flips. A fresh row is
        # 'running' at every hour of the day.
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        temp_db.create_digest_job(uid, trigger_source='scheduled')
        now = _utc(_local_today_at('America/New_York', 12))
        verdict = dr.assess(temp_db, 'alix@example.com', now=now)
        assert verdict['recover'] is False
        assert 'running' in verdict['skip']

    def test_attempts_are_capped_for_the_day(self, temp_db):
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        for hour in (8, 9, 10):
            _add_job(temp_db, uid, 'failed',
                     _local_today_at('America/New_York', hour),
                     trigger=dr.TRIGGER)
        now = _utc(_local_today_at('America/New_York', 11))
        verdict = dr.assess(temp_db, 'alix@example.com', now=now)
        assert verdict['recover'] is False
        assert verdict['exhausted'] is True

    def test_yesterdays_attempts_do_not_count_against_today(self, temp_db):
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        for hour in (8, 9, 10):
            _add_job(temp_db, uid, 'failed',
                     _local_today_at('America/New_York', hour)
                     - timedelta(days=1), trigger=dr.TRIGGER)
        now = _utc(_local_today_at('America/New_York', 11))
        assert dr.assess(temp_db, 'alix@example.com', now=now)['recover'] is True

    def test_an_unknown_address_is_skipped_not_crashed(self, temp_db):
        now = _utc(_local_today_at('America/New_York', 9))
        verdict = dr.assess(temp_db, 'nobody@example.com', now=now)
        assert verdict['recover'] is False
        assert verdict['skip'] == 'no account'

    def test_a_paused_fleet_sends_nothing(self, temp_db, monkeypatch):
        _mk_user(temp_db, 'alix@example.com')
        monkeypatch.setenv('DIGESTS_PAUSED', '1')
        now = _utc(_local_today_at('America/New_York', 9))
        verdict = dr.assess(temp_db, 'alix@example.com', now=now)
        assert verdict['recover'] is False
        assert 'paused' in verdict['skip']

    def test_a_holder_who_stopped_digests_is_left_alone(self, temp_db,
                                                       monkeypatch):
        _mk_user(temp_db, 'alix@example.com')
        monkeypatch.setattr(type(temp_db), 'digests_stopped',
                            lambda self, uid: True)
        now = _utc(_local_today_at('America/New_York', 9))
        assert dr.assess(temp_db, 'alix@example.com',
                         now=now)['recover'] is False

    def test_an_unreadable_history_fails_closed(self, temp_db, monkeypatch):
        _mk_user(temp_db, 'alix@example.com')

        def _boom(self, uid, limit=10):
            raise RuntimeError('disk gone')

        monkeypatch.setattr(type(temp_db), 'get_user_digest_history', _boom)
        now = _utc(_local_today_at('America/New_York', 9))
        verdict = dr.assess(temp_db, 'alix@example.com', now=now)
        assert verdict['recover'] is False, \
            'an unreadable history must never authorise a second letter'


# --------------------------------------------------------------------- #
# Doing it                                                               #
# --------------------------------------------------------------------- #

class TestRunRecovery:
    def test_it_sends_and_opens_a_recovery_job(self, temp_db, monkeypatch):
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        monkeypatch.setenv('DIGEST_RECOVERY_ENABLED', '1')
        monkeypatch.setenv('DIGEST_RECOVERY_ACCOUNTS', 'alix@example.com')
        sent = _Dispatch()
        now = _utc(_local_today_at('America/New_York', 9))
        out = dr.run_recovery(temp_db, now=now, dispatch=sent)
        assert len(out['recovered']) == 1
        assert len(sent.calls) == 1 and sent.calls[0][0] == uid
        assert dr.attempts_today(temp_db, temp_db.get_user(uid), now) == 1

    def test_running_it_twice_does_not_send_twice(self, temp_db, monkeypatch):
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        monkeypatch.setenv('DIGEST_RECOVERY_ENABLED', '1')
        monkeypatch.setenv('DIGEST_RECOVERY_ACCOUNTS', 'alix@example.com')
        sent = _Dispatch()
        now = _utc(_local_today_at('America/New_York', 9))
        dr.run_recovery(temp_db, now=now, dispatch=sent)
        # The first pass leaves a 'running' job behind, exactly as the real
        # pipeline would, so the second pass must decline.
        out2 = dr.run_recovery(temp_db, now=now, dispatch=sent)
        assert out2['recovered'] == []
        assert len(sent.calls) == 1

    def test_a_letter_landing_between_passes_stops_the_second(
            self, temp_db, monkeypatch):
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        monkeypatch.setenv('DIGEST_RECOVERY_ENABLED', '1')
        monkeypatch.setenv('DIGEST_RECOVERY_ACCOUNTS', 'alix@example.com')
        sent = _Dispatch()
        now = _utc(_local_today_at('America/New_York', 9))
        dr.run_recovery(temp_db, now=now, dispatch=sent)
        conn = sqlite3.connect(str(temp_db.db_path))
        conn.execute("UPDATE digest_jobs SET status = 'success'")
        conn.commit()
        conn.close()
        _add_history(temp_db, uid, _local_today_at('America/New_York', 9))
        later = _utc(_local_today_at('America/New_York', 10))
        assert dr.run_recovery(temp_db, now=later,
                               dispatch=sent)['recovered'] == []
        assert len(sent.calls) == 1

    def test_nobody_named_means_nobody_recovered(self, temp_db, monkeypatch):
        _mk_user(temp_db, 'alix@example.com')
        monkeypatch.setenv('DIGEST_RECOVERY_ENABLED', '1')
        sent = _Dispatch()
        now = _utc(_local_today_at('America/New_York', 9))
        out = dr.run_recovery(temp_db, now=now, dispatch=sent)
        assert out['accounts'] == []
        assert sent.calls == []

    def test_an_unnamed_family_is_never_touched(self, temp_db, monkeypatch):
        _mk_user(temp_db, 'alix@example.com')
        _mk_user(temp_db, 'someone.else@example.com')
        monkeypatch.setenv('DIGEST_RECOVERY_ENABLED', '1')
        monkeypatch.setenv('DIGEST_RECOVERY_ACCOUNTS', 'alix@example.com')
        sent = _Dispatch()
        now = _utc(_local_today_at('America/New_York', 9))
        dr.run_recovery(temp_db, now=now, dispatch=sent)
        assert [c[0] for c in sent.calls] == [
            temp_db.get_user_by_email('alix@example.com')['id']]


class TestGaveUpAlert:
    def test_a_family_with_nothing_left_is_reported_once(self, temp_db,
                                                         monkeypatch):
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        monkeypatch.setenv('DIGEST_RECOVERY_ENABLED', '1')
        monkeypatch.setenv('DIGEST_RECOVERY_ACCOUNTS', 'alix@example.com')
        for hour in (8, 9, 10):
            _add_job(temp_db, uid, 'failed',
                     _local_today_at('America/New_York', hour),
                     trigger=dr.TRIGGER)
        alert = _Alert()
        now = _utc(_local_today_at('America/New_York', 11))
        out = dr.run_recovery(temp_db, now=now, dispatch=_Dispatch(),
                              send_alert_fn=alert)
        assert out['exhausted'] == 1
        assert len(alert.calls) == 1
        assert alert.calls[0][0] == (
            'Action needed: 1 family still has no briefing today')
        assert 'Automatic recovery is finished' in alert.calls[0][1]
        assert 'What to do:' in alert.calls[0][1]
        # ...and not again on the next sweep.
        out2 = dr.run_recovery(temp_db, now=now, dispatch=_Dispatch(),
                               send_alert_fn=alert)
        assert out2['exhausted'] == 0
        assert len(alert.calls) == 1

    def test_no_alert_while_attempts_remain(self, temp_db, monkeypatch):
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        monkeypatch.setenv('DIGEST_RECOVERY_ENABLED', '1')
        monkeypatch.setenv('DIGEST_RECOVERY_ACCOUNTS', 'alix@example.com')
        _add_job(temp_db, uid, 'failed',
                 _local_today_at('America/New_York', 8), trigger=dr.TRIGGER)
        alert = _Alert()
        now = _utc(_local_today_at('America/New_York', 9))
        dr.run_recovery(temp_db, now=now, dispatch=_Dispatch(),
                        send_alert_fn=alert)
        assert alert.calls == []


class TestTick:
    def test_flag_off_sends_nothing_but_names_who_would_be(self, temp_db,
                                                          monkeypatch):
        _mk_user(temp_db, 'alix@example.com')
        monkeypatch.setenv('DIGEST_RECOVERY_ACCOUNTS', 'alix@example.com')
        monkeypatch.setattr(dr, '_dispatch', lambda *a, **k: pytest.fail(
            'shadow mode must never dispatch'))
        now = _utc(_local_today_at('America/New_York', 9))
        out = dr.recovery_tick(temp_db, now=now)
        assert out['enabled'] is False
        assert out['would_recover'] == ['alix@example.com']

    def test_the_run_now_token_fires_once_per_value(self, temp_db,
                                                    monkeypatch):
        monkeypatch.setenv('DIGEST_RECOVERY_RUN_NOW', 'go-2026-08-26-a')
        assert dr.run_now_requested() is True
        assert dr.run_now_requested() is False, \
            'the same token must never fire twice, restart or not'
        monkeypatch.setenv('DIGEST_RECOVERY_RUN_NOW', 'go-2026-08-26-b')
        assert dr.run_now_requested() is True

    def test_no_token_is_not_a_run(self, temp_db):
        assert dr.run_now_requested() is False


# --------------------------------------------------------------------- #
# End to end: the sweep, and the ladder against a real digest_jobs table  #
# --------------------------------------------------------------------- #

def _make_stale(db, uid, minutes, retry_count=0, status='running'):
    """A digest_jobs row that the stale sweep will judge as orphaned."""
    jid = db.create_digest_job(uid, trigger_source='scheduled',
                               retry_count=retry_count)
    conn = sqlite3.connect(str(db.db_path))
    conn.execute(
        "UPDATE digest_jobs SET status = ?, created_at = "
        "datetime('now', ?) WHERE id = ?",
        (status, f'-{minutes} minutes', jid))
    conn.commit()
    conn.close()
    return jid


class TestLadderAgainstTheRealTable:
    def test_a_first_orphan_is_respawned_either_way(self, temp_db):
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        _established(temp_db, uid)
        _make_stale(temp_db, uid, 40, retry_count=0)
        assert len(temp_db.expire_stale_digest_jobs(max_age_minutes=25)) == 1

    def test_an_interrupted_retry_is_abandoned_with_the_flag_off(self,
                                                                temp_db):
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        _established(temp_db, uid)
        jid = _make_stale(temp_db, uid, 40, retry_count=1)
        assert temp_db.expire_stale_digest_jobs(max_age_minutes=25) == []
        conn = sqlite3.connect(str(temp_db.db_path))
        status = conn.execute(
            "SELECT status FROM digest_jobs WHERE id = ?", (jid,)).fetchone()[0]
        conn.close()
        assert status == 'failed'

    def test_an_interrupted_retry_is_respawned_with_the_flag_on(
            self, temp_db, monkeypatch):
        monkeypatch.setenv('DIGEST_RETRY_LADDER', '1')
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        _established(temp_db, uid)
        _make_stale(temp_db, uid, 40, retry_count=1)
        spawned = temp_db.expire_stale_digest_jobs(max_age_minutes=25)
        assert len(spawned) == 1
        assert spawned[0]['retry_count'] == 2
        assert spawned[0]['user_id'] == uid

    def test_the_ladder_still_ends(self, temp_db, monkeypatch):
        monkeypatch.setenv('DIGEST_RETRY_LADDER', '1')
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        _established(temp_db, uid)
        _make_stale(temp_db, uid, 40, retry_count=2)
        assert temp_db.expire_stale_digest_jobs(max_age_minutes=25) == []

    def test_a_letter_that_actually_sent_is_never_respawned(
            self, temp_db, monkeypatch):
        monkeypatch.setenv('DIGEST_RETRY_LADDER', '1')
        uid, _ = _mk_user(temp_db, 'alix@example.com')
        _make_stale(temp_db, uid, 40, retry_count=1)
        conn = sqlite3.connect(str(temp_db.db_path))
        created = conn.execute(
            "SELECT created_at FROM digest_jobs WHERE user_id = ?",
            (uid,)).fetchone()[0]
        conn.execute(
            "INSERT INTO digest_history (user_id, sent_at, subject) "
            "VALUES (?, ?, ?)", (uid, created, 'Briefing'))
        conn.commit()
        conn.close()
        assert temp_db.expire_stale_digest_jobs(max_age_minutes=25) == []


class TestTheSweepCallsUs:
    def test_the_watchdog_sweep_reports_the_recovery_pass(self, temp_dir,
                                                          monkeypatch):
        monkeypatch.setenv('DATABASE_PATH', str(temp_dir) + '/sweep.db')
        import web_server
        out = web_server.run_watchdog_sweep()
        assert 'recovery' in out
        assert out['recovery'].get('enabled') is False

    def test_shadow_mode_never_dispatches(self, temp_db, monkeypatch):
        _mk_user(temp_db, 'alix@example.com')
        monkeypatch.setenv('DIGEST_RECOVERY_ACCOUNTS', 'alix@example.com')
        monkeypatch.setattr(dr, '_dispatch', lambda *a, **k: pytest.fail(
            'shadow mode must never send'))
        now = _utc(_local_today_at('America/New_York', 9))
        out = dr.recovery_tick(temp_db, now=now)
        assert out['enabled'] is False
        assert out['would_recover'] == ['alix@example.com']
