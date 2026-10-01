"""FIRST_DIGEST_ON_SCHEDULE_ENABLED — the first-touch redesign (2026-08-04).

Born from a real incident: a new customer's first-ever email was a thin
"Your day's clear" digest sent by a watchdog retry race. Under the flag:
  - _fire_first_digest_async runs ONLY the 30-day backfill (one initial_scan
    job identity; no instant send, no orphanable per-source job row).
  - The first REAL digest is the next regularly scheduled one, gated in
    main.run_digest_for_household on backfill completion ('running' only —
    a FAILED backfill never holds a send).
  - scheduler catch-up stops counting non-sending jobs (initial_scan,
    gate skips) as delivered, so the post-backfill catch-up actually fires.
  - The signup confirmation names when the first briefing arrives instead
    of promising "within the hour"; the gmail-connected notice goes
    time-true.
  - The missed-digest watchdog learns the intentional-quiet skip reason
    'first_digest_pending'.

House rule under test everywhere: flag OFF (unset) = byte-identical
instant-send flow.
"""

import os
import sqlite3
import sys
import threading as _threading_mod
from datetime import datetime, time as dtime, timedelta, timezone

import pytest
from tests.neutral_db import session as neutral_session
import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import digest_safety_gate as gate


FLAG = 'FIRST_DIGEST_ON_SCHEDULE_ENABLED'


# ---------------------------------------------------------------- helpers ---

class _SyncThread:
    """Runs the target synchronously on start() so daemon-thread work is
    deterministic in tests."""
    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self._target = target
        self._args = args or ()
        self._kwargs = kwargs or {}

    def start(self):
        if self._target:
            self._target(*self._args, **self._kwargs)


class _CaptureThread:
    """Records (target, args, kwargs) without running anything; instances
    land in the shared `dispatched` list."""
    dispatched = []

    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self._rec = (target, args, kwargs or {})

    def start(self):
        _CaptureThread.dispatched.append(self._rec)


def _mint_tokens(db, uid):
    with neutral_session(db) as conn:
        conn.execute(
            "INSERT INTO user_tokens (user_id, access_token, refresh_token) "
            "VALUES (?, ?, ?)", (uid, 'a', 'r'))


def _job_rows(db, uid):
    with neutral_session(db) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM digest_jobs WHERE user_id = ? ORDER BY created_at",
            (uid,)).fetchall()
        return [dict(r) for r in rows]


def _add_job(db, uid, trigger_source, status, minutes_ago=0, anchor=None):
    """`anchor` (a UTC datetime) stamps created_at relative to a SIMULATED
    clock instead of the real one. The watchdog tests run the check at a
    simulated local noon, so a job stamped 'minutes_ago' from the REAL clock
    lands before that day's slot window whenever the suite runs overnight UTC
    (a clock-of-day flake that has nothing to do with the engine)."""
    jid = db.create_digest_job(uid, trigger_source=trigger_source)
    with neutral_session(db) as conn:
        if status != 'running':
            conn.execute(
                "UPDATE digest_jobs SET status = ?, completed_at = "
                "CURRENT_TIMESTAMP WHERE id = ?", (status, jid))
        if anchor is not None:
            conn.execute(
                "UPDATE digest_jobs SET created_at = ? WHERE id = ?",
                ((anchor - timedelta(minutes=int(minutes_ago))).strftime(
                    '%Y-%m-%d %H:%M:%S'), jid))
        elif minutes_ago:
            conn.execute(
                "UPDATE digest_jobs SET created_at = "
                f"datetime('now', '-{int(minutes_ago)} minutes') WHERE id = ?",
                (jid,))
    return jid


def _safe_tz():
    """A timezone where local time is comfortably mid-day right now, so a
    digest_time of '00:00' plus small created_at offsets can never straddle
    the local midnight boundary regardless of when the suite runs."""
    for z in ('America/New_York', 'Asia/Tokyo', 'Europe/London'):
        if 2 <= datetime.now(pytz.timezone(z)).hour <= 21:
            return z
    return 'UTC'


# =================================================================== flag ===

class TestFlagReader:
    def test_default_off(self, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        assert gate.first_digest_on_schedule_enabled() is False

    @pytest.mark.parametrize('v', ['0', 'false', 'no', 'off', ''])
    def test_offish_values(self, monkeypatch, v):
        monkeypatch.setenv(FLAG, v)
        assert gate.first_digest_on_schedule_enabled() is False

    @pytest.mark.parametrize('v', ['1', 'true', 'yes', 'on'])
    def test_truthy_values(self, monkeypatch, v):
        monkeypatch.setenv(FLAG, v)
        assert gate.first_digest_on_schedule_enabled() is True

    def test_registered_in_known_flags(self, app):
        import web_server
        assert any(name == FLAG for name, _k, _c in web_server._KNOWN_FLAGS)

    def test_email_service_proxy_matches_canonical(self, monkeypatch):
        import email_service
        monkeypatch.setenv(FLAG, '1')
        assert email_service.first_digest_on_schedule_enabled() is True
        monkeypatch.delenv(FLAG, raising=False)
        assert email_service.first_digest_on_schedule_enabled() is False


# ============================================= Step 1: the fire function ===

class TestFireFirstDigest:
    def _wire(self, monkeypatch, temp_db):
        """Synchronous thread + recorded pipeline calls + silenced founder
        email surfaces."""
        import web_server, main
        calls = {'initial_scan': [], 'digest': [], 'notify': [], 'alerts': []}
        monkeypatch.setattr(_threading_mod, 'Thread', _SyncThread)

        def fake_scan(uid, hours_back=720, job_id=None):
            # Mirror the real contract: job_id=None -> the scan creates its
            # own initial_scan job and completes it (main.py:4793).
            calls['initial_scan'].append(
                {'uid': uid, 'hours_back': hours_back, 'job_id': job_id})
            if job_id is None:
                job_id = temp_db.create_digest_job(
                    uid, trigger_source='initial_scan')
            temp_db.complete_digest_job(job_id, status='success')
            return {'emails_scanned': 0}

        monkeypatch.setattr(main, 'run_initial_scan_for_user', fake_scan)
        monkeypatch.setattr(
            main, 'run_digest_for_user',
            lambda uid, **kw: calls['digest'].append({'uid': uid, **kw}))
        monkeypatch.setattr(
            web_server, '_notify_new_signup',
            lambda uid: calls['notify'].append(uid))
        monkeypatch.setattr(
            web_server, '_send_admin_alert',
            lambda subject, details=None, **kw: calls['alerts'].append(subject))
        return calls

    def _user(self, temp_db, email='fire@example.com', gid='g-fire'):
        uid = temp_db.create_user(email, gid, 'Fire')
        _mint_tokens(temp_db, uid)
        # A first digest fires only for an ONBOARDED account (2026-08-09):
        # the scan matches against registered children, so the seam in
        # _fire_first_digest_async refuses before onboarding completes. Every
        # real caller is post-onboarding; this fixture was simply missing the
        # flag. See tests/test_first_digest_needs_onboarding.py.
        temp_db.update_user(uid, onboarding_complete=1)
        return uid

    def test_flag_off_instant_send_flow_unchanged(self, app, temp_db,
                                                  monkeypatch):
        """Byte-identical regression: flag OFF still creates the per-source
        job row AND runs Phase 2 (the instant send)."""
        monkeypatch.delenv(FLAG, raising=False)
        import web_server
        calls = self._wire(monkeypatch, temp_db)
        uid = self._user(temp_db)

        web_server._fire_first_digest_async(uid, source='onboarding')

        jobs = _job_rows(temp_db, uid)
        assert sorted(j['trigger_source'] for j in jobs) == [
            'initial_scan', 'onboarding']
        assert len(calls['initial_scan']) == 1
        assert len(calls['digest']) == 1
        onboarding_job = next(j for j in jobs
                              if j['trigger_source'] == 'onboarding')
        assert calls['digest'][0]['job_id'] == onboarding_job['id']
        assert calls['notify'] == [], \
            'signup alerts belong to account creation, not briefing work'

    def test_flag_on_creates_only_the_initial_scan_job_and_never_sends(
            self, app, temp_db, monkeypatch):
        """Spec test 2: connect creates ONLY an initial_scan job — no send
        job, no send. One user action = one job identity, so there is no
        per-source row for the stale-job watchdog to orphan and retry."""
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv('SIGNUP_CONFIRMATION_EMAIL', '1')
        import web_server
        calls = self._wire(monkeypatch, temp_db)
        uid = self._user(temp_db)

        web_server._fire_first_digest_async(uid, source='connect_attach')

        jobs = _job_rows(temp_db, uid)
        assert [j['trigger_source'] for j in jobs] == ['initial_scan']
        assert jobs[0]['status'] == 'success'
        assert calls['digest'] == [], 'no instant send under the flag'
        assert len(calls['initial_scan']) == 1
        assert calls['initial_scan'][0]['job_id'] is None, \
            'the scan must own its job identity'
        assert calls['notify'] == [], \
            'a first briefing must not impersonate a new signup'

    def test_flag_on_claim_still_single_fire(self, app, temp_db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv('SIGNUP_CONFIRMATION_EMAIL', '1')
        import web_server
        calls = self._wire(monkeypatch, temp_db)
        uid = self._user(temp_db, email='claim2@example.com', gid='g-c2')

        web_server._fire_first_digest_async(uid, source='onboarding')
        web_server._fire_first_digest_async(uid, source='billing_success')

        assert len(calls['initial_scan']) == 1, 'second fire loses the claim'
        assert len(_job_rows(temp_db, uid)) == 1

    def test_flag_on_backfill_failure_alerts_and_keeps_claim(
            self, app, temp_db, monkeypatch):
        """A failed backfill alerts the founder (Dani-shape) and does NOT
        release the claim — there was no send to fail, and the failure
        ladder recovers via the stale-job retry + the gate not holding on
        'failed'."""
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv('SIGNUP_CONFIRMATION_EMAIL', '1')
        import web_server, main
        calls = self._wire(monkeypatch, temp_db)

        def boom(uid, hours_back=720, job_id=None):
            raise RuntimeError('gmail exploded')
        monkeypatch.setattr(main, 'run_initial_scan_for_user', boom)
        uid = self._user(temp_db, email='bf@example.com', gid='g-bf')

        web_server._fire_first_digest_async(uid, source='onboarding')

        assert any('backfill failed' in a for a in calls['alerts'])
        assert calls['digest'] == []
        # Claim not released: a re-fire must not restart the pipeline.
        assert temp_db.claim_first_digest(uid) is False

    def test_flag_on_mailbox_guard_still_skips_without_burning_claim(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        import web_server
        calls = self._wire(monkeypatch, temp_db)
        uid = temp_db.create_user('nomb@example.com', 'g-nomb', 'NoMb')
        # no tokens minted

        web_server._fire_first_digest_async(uid, source='onboarding')

        assert calls['initial_scan'] == []
        assert _job_rows(temp_db, uid) == []
        assert temp_db.claim_first_digest(uid) is True, 'claim not burned'

    # ------------------------------------------ Step 4b: the loud warning

    def test_loud_warning_when_confirmation_email_off(self, app, temp_db,
                                                      monkeypatch, capsys):
        """Spec test 8: flag on + SIGNUP_CONFIRMATION_EMAIL off = an
        OAuth-path customer gets no immediate email at all. Loud, per-signup,
        non-fatal (CARD_FREE/ENTITLEMENT precedent)."""
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.delenv('SIGNUP_CONFIRMATION_EMAIL', raising=False)
        import web_server
        self._wire(monkeypatch, temp_db)
        uid = self._user(temp_db, email='warn@example.com', gid='g-warn')

        web_server._fire_first_digest_async(uid, source='connect_attach')

        out = capsys.readouterr().out
        assert 'WARNING' in out
        assert 'SIGNUP_CONFIRMATION_EMAIL' in out
        assert FLAG in out

    def test_no_warning_when_confirmation_email_on(self, app, temp_db,
                                                   monkeypatch, capsys):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv('SIGNUP_CONFIRMATION_EMAIL', '1')
        import web_server
        self._wire(monkeypatch, temp_db)
        uid = self._user(temp_db, email='nowarn@example.com', gid='g-nw')

        web_server._fire_first_digest_async(uid, source='connect_attach')

        out = capsys.readouterr().out
        assert 'SIGNUP_CONFIRMATION_EMAIL is off' not in out

    def test_flag_off_no_warning_even_with_confirmation_off(
            self, app, temp_db, monkeypatch, capsys):
        monkeypatch.delenv(FLAG, raising=False)
        monkeypatch.delenv('SIGNUP_CONFIRMATION_EMAIL', raising=False)
        import web_server
        self._wire(monkeypatch, temp_db)
        uid = self._user(temp_db, email='off@example.com', gid='g-off')

        web_server._fire_first_digest_async(uid, source='onboarding')

        assert 'SIGNUP_CONFIRMATION_EMAIL is off' not in capsys.readouterr().out


# ========================================= Step 2: the readiness gate ======

class TestFirstSendReadinessGate:
    """main.run_digest_for_household — the one seam scheduled + catch_up
    both route through (the solo shortcut sits behind it)."""

    def _household(self, temp_db, email='gate@example.com', gid='g-g1'):
        uid = temp_db.create_user(email, gid, 'Gate')
        _mint_tokens(temp_db, uid)
        temp_db.update_user(uid, onboarding_complete=1)
        return uid, temp_db.get_user(uid)['household_id']

    def _wire_main(self, monkeypatch, temp_db):
        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        called = []
        monkeypatch.setattr(
            main, 'run_digest_for_user',
            lambda user_id, **kw: called.append({'uid': user_id, **kw}))
        return called

    def test_20_does_not_wait_for_the_retired_backfill(self, temp_db,
                                                       monkeypatch):
        """The 2.0 writer owns its source gather, so an old 1.0 backfill job
        cannot hold a customer letter."""
        monkeypatch.setenv(FLAG, '1')
        import main
        uid, hh_id = self._household(temp_db)
        called = self._wire_main(monkeypatch, temp_db)
        _add_job(temp_db, uid, 'initial_scan', 'running')
        jid = temp_db.create_digest_job(uid, trigger_source='scheduled')

        main.run_digest_for_household(hh_id, job_id=jid)
        assert [c['uid'] for c in called] == [uid]

    def test_flag_on_backfill_done_sends_normally(self, temp_db, monkeypatch):
        """Spec test 3b: after the backfill succeeds, the scheduled send
        goes out."""
        monkeypatch.setenv(FLAG, '1')
        import main
        uid, hh_id = self._household(temp_db, email='done@example.com',
                                     gid='g-g2')
        called = self._wire_main(monkeypatch, temp_db)
        _add_job(temp_db, uid, 'initial_scan', 'success')

        main.run_digest_for_household(hh_id)
        assert [c['uid'] for c in called] == [uid]

    def test_flag_on_failed_backfill_never_holds_the_send(self, temp_db,
                                                          monkeypatch):
        """Spec test 3c, the failure ladder's load-bearing rung: the gate
        checks 'running', NOT 'not yet succeeded' — a permanently failed
        backfill sends whatever exists rather than going dark."""
        monkeypatch.setenv(FLAG, '1')
        import main
        uid, hh_id = self._household(temp_db, email='fail@example.com',
                                     gid='g-g3')
        called = self._wire_main(monkeypatch, temp_db)
        _add_job(temp_db, uid, 'initial_scan', 'failed')

        main.run_digest_for_household(hh_id)
        assert [c['uid'] for c in called] == [uid]

    def test_flag_on_prior_send_bypasses_the_gate(self, temp_db, monkeypatch):
        """An established customer with a running admin backfill is NOT a
        first-touch case: prior digest_history means the gate never holds."""
        monkeypatch.setenv(FLAG, '1')
        import main
        uid, hh_id = self._household(temp_db, email='est@example.com',
                                     gid='g-g4')
        called = self._wire_main(monkeypatch, temp_db)
        temp_db.log_digest(email_count=2, items_extracted=1,
                           content='<html>d</html>', user_id=uid)
        _add_job(temp_db, uid, 'initial_scan', 'running')

        main.run_digest_for_household(hh_id)
        assert [c['uid'] for c in called] == [uid]

    def test_flag_off_running_backfill_does_not_gate(self, temp_db,
                                                     monkeypatch):
        """Byte-identical regression: flag OFF, the identical no-history +
        running-backfill shape sends exactly as today."""
        monkeypatch.delenv(FLAG, raising=False)
        import main
        uid, hh_id = self._household(temp_db, email='bi@example.com',
                                     gid='g-g5')
        called = self._wire_main(monkeypatch, temp_db)
        _add_job(temp_db, uid, 'initial_scan', 'running')

        main.run_digest_for_household(hh_id)
        assert [c['uid'] for c in called] == [uid]

    def test_flag_on_gate_error_fails_open_to_sending(self, temp_db,
                                                      monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        import main
        uid, hh_id = self._household(temp_db, email='fo@example.com',
                                     gid='g-g6')
        called = self._wire_main(monkeypatch, temp_db)
        _add_job(temp_db, uid, 'initial_scan', 'running')

        def boom():
            raise RuntimeError('flag reader exploded')
        monkeypatch.setattr(gate, 'first_digest_on_schedule_enabled', boom)

        main.run_digest_for_household(hh_id)
        assert [c['uid'] for c in called] == [uid], 'an error must SEND'

    def test_retired_backfill_gate_is_absent_from_both_entry_points(
            self, temp_db, monkeypatch):
        import inspect, main
        src = inspect.getsource(main.run_digest_for_user)
        assert 'first_digest_backfill_pending' not in src
        assert 'first_digest_backfill_pending' not in inspect.getsource(
            main.run_digest_for_household)


# ===================================== Step 3: catch-up delivered check ====

class TestCatchUpDeliveredCheck:
    def _scheduler(self, temp_db):
        pytest.importorskip('apscheduler')
        from scheduler import MultiUserScheduler
        s = MultiUserScheduler.__new__(MultiUserScheduler)
        s.db = temp_db
        return s

    def _household(self, temp_db, monkeypatch, email='cu@example.com',
                   gid='g-cu'):
        import billing
        monkeypatch.setattr(billing, 'get_subscription_status',
                            lambda uid: {'status': 'active'})
        uid = temp_db.create_user(email, gid, 'CatchUp')
        _mint_tokens(temp_db, uid)
        temp_db.update_user(uid, onboarding_complete=1)
        hh_id = temp_db.get_user(uid)['household_id']
        tz = _safe_tz()
        with neutral_session(temp_db) as conn:
            conn.execute(
                "UPDATE households SET digest_time = '00:00', timezone = ? "
                "WHERE id = ?", (tz, hh_id))
            # These tests model an ESTABLISHED account whose slot passed
            # today (the 6:55pm-signup shapes set the slot to 00:00 so it is
            # always in the past). Since the account-age guard (2026-08-30),
            # a slot that predates users.created_at is not "missed" — the
            # Maisie/Felicia fix — so the fixture account must predate its
            # slot for the delivered-job logic under test to be reached.
            conn.execute(
                "UPDATE users SET created_at = datetime('now', '-2 days') "
                "WHERE id = ?", (uid,))
        return uid, temp_db.fetch_household(hh_id)

    def _run(self, temp_db, monkeypatch, household):
        _CaptureThread.dispatched = []
        import scheduler as sched_mod
        monkeypatch.setattr(sched_mod.threading, 'Thread', _CaptureThread)
        self._scheduler(temp_db)._catch_up_missed_household_digests(
            [household])
        return _CaptureThread.dispatched

    def test_flag_off_initial_scan_success_counts_as_delivered(
            self, temp_db, monkeypatch):
        """Byte-identical regression: today's behavior treats ANY success
        job (including initial_scan) as up-to-date."""
        monkeypatch.delenv(FLAG, raising=False)
        uid, hh = self._household(temp_db, monkeypatch)
        _add_job(temp_db, uid, 'initial_scan', 'success', minutes_ago=1)

        assert self._run(temp_db, monkeypatch, hh) == []

    def test_horizon_empty_success_stops_catch_up_without_history(
            self, temp_db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        uid, hh = self._household(
            temp_db, monkeypatch,
            email='future-only@example.com', gid='g-future-only')
        import digest_recovery
        temp_db.record_horizon_empty_proof(
            uid, proof_key='catch-up-slot',
            intended_slot=digest_recovery.slot_identity_utc(
                temp_db.get_user(uid), datetime.now(timezone.utc)))

        assert temp_db.get_user_digest_history(uid, limit=10) == []
        assert self._run(temp_db, monkeypatch, hh) == []

    def test_late_prior_slot_horizon_proof_does_not_block_today_catch_up(
            self, temp_db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        uid, hh = self._household(
            temp_db, monkeypatch,
            email='late-old-proof@example.com', gid='g-late-old-proof')
        import digest_recovery
        now = datetime.now(timezone.utc)
        current_slot = datetime.fromisoformat(
            digest_recovery.slot_identity_utc(temp_db.get_user(uid), now))
        temp_db.record_horizon_empty_proof(
            uid, proof_key='yesterday-released-late',
            intended_slot=(current_slot - timedelta(days=1)).isoformat())

        assert digest_recovery.has_letter_today(
            temp_db, temp_db.get_user(uid), now) is False
        assert temp_db.get_latest_sending_digest_job(uid) is None
        assert len(self._run(temp_db, monkeypatch, hh)) == 1

    def test_flag_on_initial_scan_success_does_not_eat_the_catch_up(
            self, temp_db, monkeypatch):
        """The 7:05pm-signup shape: only a completed backfill on record —
        that never delivered a digest, so catch-up must fire."""
        monkeypatch.setenv(FLAG, '1')
        uid, hh = self._household(temp_db, monkeypatch,
                                  email='cu2@example.com', gid='g-cu2')
        _add_job(temp_db, uid, 'initial_scan', 'success', minutes_ago=1)

        dispatched = self._run(temp_db, monkeypatch, hh)
        assert len(dispatched) == 1
        job = temp_db.get_latest_digest_job(uid)
        assert job['trigger_source'] == 'catch_up'

    def test_flag_on_gate_skip_then_backfill_done_catch_up_sends(
            self, temp_db, monkeypatch):
        """Spec test 4, the 6:55pm scenario end to end: signup (initial_scan
        success), scheduled run gate-skipped, catch-up pass dispatches — and
        the dispatched run passes the readiness gate and reaches the send
        pipeline."""
        monkeypatch.setenv(FLAG, '1')
        uid, hh = self._household(temp_db, monkeypatch,
                                  email='cu3@example.com', gid='g-cu3')
        # 6:55 signup -> backfill job; 7:00 scheduled run -> gate skip row.
        _add_job(temp_db, uid, 'initial_scan', 'success', minutes_ago=35)
        jid = _add_job(temp_db, uid, 'scheduled', 'running', minutes_ago=30)
        temp_db.complete_digest_job(jid, status='skipped',
                                    error='first_digest_backfill_pending')

        dispatched = self._run(temp_db, monkeypatch, hh)
        assert len(dispatched) == 1, \
            'the gate skip must not read as delivered'

        # Drive the dispatched household run: backfill is complete, so the
        # readiness gate opens and the send pipeline is reached.
        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        sent = []
        monkeypatch.setattr(main, 'run_digest_for_user',
                            lambda user_id, **kw: sent.append(user_id))
        target, args, kwargs = dispatched[0]
        target(*args, **kwargs)
        assert sent == [uid]

    def test_flag_on_backfill_still_running_waits(self, temp_db, monkeypatch):
        """While the backfill is in flight, catch-up defers (the existing
        'already in progress' check) — the next pass sends."""
        monkeypatch.setenv(FLAG, '1')
        uid, hh = self._household(temp_db, monkeypatch,
                                  email='cu4@example.com', gid='g-cu4')
        _add_job(temp_db, uid, 'initial_scan', 'running', minutes_ago=5)

        assert self._run(temp_db, monkeypatch, hh) == []

    def test_flag_on_real_send_still_counts_as_delivered(
            self, temp_db, monkeypatch):
        """An admin backfill AFTER today's real send must not trigger a
        duplicate digest: the latest SENDING job is what's judged."""
        monkeypatch.setenv(FLAG, '1')
        uid, hh = self._household(temp_db, monkeypatch,
                                  email='cu5@example.com', gid='g-cu5')
        _add_job(temp_db, uid, 'scheduled', 'success', minutes_ago=10)
        _add_job(temp_db, uid, 'initial_scan', 'success', minutes_ago=1)

        assert self._run(temp_db, monkeypatch, hh) == []

    def test_flag_on_regular_household_latest_job_is_sending_unaffected(
            self, temp_db, monkeypatch):
        """A normal household whose latest job IS a sending job never takes
        the new branch at all."""
        monkeypatch.setenv(FLAG, '1')
        uid, hh = self._household(temp_db, monkeypatch,
                                  email='cu6@example.com', gid='g-cu6')
        _add_job(temp_db, uid, 'scheduled', 'success', minutes_ago=5)

        assert self._run(temp_db, monkeypatch, hh) == []


# ============================================ Step 4: welcome-email copy ===

class TestWelcomeEmailCopy:
    _FORBIDDEN = ('scan', 'backfill', ' job', 'process')

    def test_flag_on_confirmation_names_the_schedule_not_the_hour(
            self, monkeypatch):
        """Spec test 6: the outcome-framed sentence carries the schedule
        phrase; no engineering vocabulary anywhere. Founder edit,
        2026-08-05: plain "Welcome to DailyNest." headline (no callback to
        a prior message that never happened), one clean sentence naming
        when the first briefing arrives, and a real reply invitation
        (reply_to is hi@dailynest.io on every send)."""
        monkeypatch.setenv(FLAG, '1')
        from email_service import build_signup_confirmation_email
        email = build_signup_confirmation_email(
            'Sarah', 'tomorrow at 7 AM', 'every day', '7 AM')
        for body in (email['html_body'], email['text_body']):
            assert 'tomorrow at 7 AM' in body
            assert 'within the hour' not in body
            assert 'Welcome to DailyNest' in body
            assert "That's everything" not in body
            assert 'Reply to this email with any questions' in body
            low = body.lower()
            for word in self._FORBIDDEN:
                assert word not in low, f'forbidden vocabulary: {word!r}'

    def test_flag_off_confirmation_copy_byte_identical(self, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        from email_service import build_signup_confirmation_email
        on = build_signup_confirmation_email(
            'Sarah', 'tomorrow at 7 AM', 'every day', '7 AM')
        monkeypatch.delenv(FLAG, raising=False)
        off = build_signup_confirmation_email(
            'Sarah', 'tomorrow at 7 AM', 'every day', '7 AM')
        assert 'within the hour' in off['html_body']
        assert 'within the hour' in off['text_body']
        assert on != off

    def test_flag_on_gmail_connected_goes_time_true(self, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        from email_service import build_gmail_connected_email
        _subj, html, text = build_gmail_connected_email(
            'Sarah', 'sarah@example.com')
        for body in (html, text):
            assert 'is on its way' not in body
            assert 'arrives at your scheduled time' in body
            low = body.lower()
            for word in self._FORBIDDEN:
                assert word not in low, f'forbidden vocabulary: {word!r}'

    def test_flag_off_gmail_connected_byte_identical(self, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        from email_service import build_gmail_connected_email
        _subj, html, text = build_gmail_connected_email(
            'Sarah', 'sarah@example.com')
        assert 'Your first briefing is on its way.' in html
        assert 'Your first briefing is on its way.' in text


# ================================== Step 6: watchdog first_digest_pending ==

class TestWatchdogFirstDigestPending:
    @pytest.fixture(autouse=True)
    def _no_stripe(self, monkeypatch):
        import missed_digest_watchdog as mdw
        monkeypatch.setattr(mdw, '_billing_canceled', lambda uid: False)

    def _mk_household(self, db, email, gid):
        uid = db.create_user(email, gid, 'WD')
        _mint_tokens(db, uid)
        hh_id = db.get_user(uid)['household_id']
        with neutral_session(db) as conn:
            conn.execute(
                "UPDATE users SET onboarding_complete = 1, trial_ends_at = ? "
                "WHERE id = ?",
                ((datetime.now() + timedelta(days=30)).isoformat(), uid))
            conn.execute(
                "UPDATE households SET digest_time = '07:00', "
                f"timezone = '{_safe_tz()}', digest_frequency = 'daily', "
                "digest_days = 'everyday', "
                "created_at = '2020-01-01 00:00:00' WHERE id = ?", (hh_id,))
        return uid, hh_id

    def _noon(self):
        # _safe_tz(), not a hardcoded New York. _add_job stamps created_at
        # from the REAL clock ("-N minutes") while the check below runs at a
        # SIMULATED local noon, so in a timezone whose local midnight has
        # only just passed -- New York any time between 04:00 and ~05:30 UTC
        # -- a job "90 minutes ago" lands BEFORE today's window and the
        # first_digest_pending / sent_today skips silently stop firing.
        # These tests then fail for everyone who runs the suite overnight,
        # which is exactly when deploys happen. _safe_tz already exists in
        # this file for this precise class of bug; this class was not using
        # it.
        z = pytz.timezone(_safe_tz())
        today = datetime.now(z).date()
        return z.localize(
            datetime.combine(today, dtime(12, 0))).astimezone(pytz.utc)

    def test_flag_on_gap_window_skips_as_first_digest_pending(
            self, temp_db, monkeypatch):
        """Spec test 7a: no prior send + an initial_scan job created today =
        the redesign working, not an outage — no alert."""
        monkeypatch.setenv(FLAG, '1')
        import missed_digest_watchdog as mdw
        uid, _hh = self._mk_household(temp_db, 'wd1@example.com', 'g-wd1')
        # The gap shape: backfill done, scheduled run gate-skipped.
        _add_job(temp_db, uid, 'initial_scan', 'success', minutes_ago=90,
                 anchor=self._noon())
        jid = _add_job(temp_db, uid, 'scheduled', 'running', minutes_ago=60,
                       anchor=self._noon())
        temp_db.complete_digest_job(jid, status='skipped',
                                    error='first_digest_backfill_pending')
        alerts = []
        out = mdw.check_missed_digests(
            temp_db, now_utc=self._noon(), enabled=True,
            send_alert_fn=lambda s, b: alerts.append(s))
        assert out['skipped'].get('first_digest_pending') == 1
        assert out['missed'] == []
        assert alerts == []

    def test_flag_on_normal_missed_household_still_alerts(
            self, temp_db, monkeypatch):
        """Spec test 7b: a household with NO backfill today (and no send)
        still alerts exactly as before."""
        monkeypatch.setenv(FLAG, '1')
        import missed_digest_watchdog as mdw
        uid, _hh = self._mk_household(temp_db, 'wd2@example.com', 'g-wd2')
        alerts = []
        out = mdw.check_missed_digests(
            temp_db, now_utc=self._noon(), enabled=True,
            send_alert_fn=lambda s, b: alerts.append(s))
        assert [m['primary_user_id'] for m in out['missed']] == [uid]
        assert len(alerts) == 1

    def test_flag_on_established_customer_with_backfill_not_skipped(
            self, temp_db, monkeypatch):
        """A customer WITH prior sends is never classified first_digest_
        pending — an admin backfill can't silence a real miss for her."""
        monkeypatch.setenv(FLAG, '1')
        import missed_digest_watchdog as mdw
        uid, _hh = self._mk_household(temp_db, 'wd3@example.com', 'g-wd3')
        temp_db.log_digest(email_count=1, items_extracted=1,
                           content='<html>d</html>', user_id=uid)
        _add_job(temp_db, uid, 'initial_scan', 'failed', minutes_ago=90,
                 anchor=self._noon())
        out = mdw.check_missed_digests(
            temp_db, now_utc=self._noon(), enabled=True,
            send_alert_fn=lambda s, b: None)
        assert out['skipped'].get('first_digest_pending') is None
        assert [m['primary_user_id'] for m in out['missed']] == [uid]

    def test_flag_off_same_shape_keeps_todays_taxonomy(self, temp_db,
                                                       monkeypatch):
        """Byte-identical regression: flag OFF, the initial_scan success is
        (as today) read by the sent-today check — reason unchanged, and the
        new skip reason never appears."""
        monkeypatch.delenv(FLAG, raising=False)
        import missed_digest_watchdog as mdw
        uid, _hh = self._mk_household(temp_db, 'wd4@example.com', 'g-wd4')
        _add_job(temp_db, uid, 'initial_scan', 'success', minutes_ago=90,
                 anchor=self._noon())
        out = mdw.check_missed_digests(
            temp_db, now_utc=self._noon(), enabled=True,
            send_alert_fn=lambda s, b: None)
        assert out['skipped'].get('first_digest_pending') is None
        assert out['skipped'].get('sent_today') == 1
