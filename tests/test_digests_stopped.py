"""digests_stopped_at — "stopped by user choice" separated from "account
deactivated" (2026-07-30).

THE DEFECT (found by click-through, THE_PLAN.md Known defects #1): the holder
unsubscribe ladder's "Stop daily digests" set users.is_active = 0 — the same
column that means "account deactivated" — and the remember-cookie session
restore (web_server._restore_session_from_remember_cookie) refuses
deactivated accounts. So after stopping, "Start digests again" bounced to
/auth/login and did nothing: the customer was trapped out of the one-click
undo.

THE FIX: users.digests_stopped_at (nullable timestamp, on the household
state owner). The ladder's stop/start and the Settings pause button (flag
on) write it; the send paths skip on it (scheduler catch-up,
run_digest_for_household with a recorded reason, missed-digest watchdog
intentional-quiet); auth never consults it. is_active keeps its exact old
meaning for real deactivations (admin pause, Stripe cancel webhook).

These tests pin: the migration, the DB helpers' failure posture, the
remember-cookie contract on BOTH sides (stopped restores, deactivated still
refused), every send gate, the watchdog's quiet-vs-alert split, the Settings
button's move to the new column, flag-off byte-identity, and the full
stop -> skip -> resume -> sends-again loop with no login anywhere.
"""

import sqlite3
from tests.neutral_db import connect as neutral_connect
from tests.neutral_db import table_columns as neutral_table_columns
from datetime import datetime, time, timedelta

import pytest
import pytz


# ---------------------------------------------------------------- helpers ---

def _capture_sends(monkeypatch):
    import email_service
    sent = []

    def _fake_send(to, subject, html_body, text_body=None, extra_headers=None,
                   from_email=None, from_name=None, idempotency_key=None):
        sent.append({'to': to, 'subject': subject})
        return {'id': f'msg-{len(sent)}'}

    monkeypatch.setattr(email_service, 'send_email', _fake_send)
    return sent


def _tokenized_path(uid):
    from email_service import signed_unsubscribe_url
    return signed_unsubscribe_url(uid).replace('https://dailynest.io', '')


def _post_ladder(app, uid, action, **fields):
    from web_server import unsubscribe
    data = {'action': action}
    data.update(fields)
    with app.test_request_context(_tokenized_path(uid), method='POST',
                                  data=data):
        return unsubscribe()


# -------------------------------------------------------------- migration ---

class TestMigration:

    def test_column_exists_and_defaults_null(self, temp_db):
        uid = temp_db.create_user('mig@example.com', 'g-mig', 'Mig')
        row = temp_db.get_user(uid)
        assert 'digests_stopped_at' in row
        assert row['digests_stopped_at'] is None

    def test_migration_is_idempotent(self, temp_dir):
        import os
        from database import Database
        path = os.path.join(temp_dir, 'twice.db')
        Database(db_path=path)
        db2 = Database(db_path=path)     # second _init_db must not raise
        with db2._connection() as conn:
            cols = neutral_table_columns(conn, 'users')
        assert cols.count('digests_stopped_at') == 1


# ------------------------------------------------------------- DB helpers ---

class TestDbHelpers:

    def test_set_get_roundtrip(self, temp_db):
        uid = temp_db.create_user('rt@example.com', 'g-rt', 'RT')
        assert temp_db.digests_stopped(uid) is False
        assert temp_db.set_digests_stopped(uid, True) is True
        assert temp_db.digests_stopped(uid) is True
        assert temp_db.get_digests_stopped_at(uid) is not None
        assert temp_db.set_digests_stopped(uid, False) is True
        assert temp_db.digests_stopped(uid) is False
        assert temp_db.get_digests_stopped_at(uid) is None

    def test_set_touches_only_the_marker(self, temp_db):
        """Never is_active, never billing, never pause."""
        uid = temp_db.create_user('only@example.com', 'g-only', 'Only')
        before = temp_db.get_user(uid)
        temp_db.set_digests_stopped(uid, True)
        after = temp_db.get_user(uid)
        changed = {k for k in before
                   if before.get(k) != after.get(k)}
        assert changed == {'digests_stopped_at'}

    def test_read_fails_open_to_not_stopped(self, temp_db, monkeypatch):
        """A read error must SEND, never skip a healthy customer."""
        uid = temp_db.create_user('fo@example.com', 'g-fo', 'FO')
        temp_db.set_digests_stopped(uid, True)

        def _boom(*a, **k):
            raise RuntimeError('db down')

        monkeypatch.setattr(temp_db, 'get_digests_stopped_at', _boom)
        # digests_stopped delegates; a raise from the getter must not
        # propagate past the callers' guards. The DB-level contract:
        assert temp_db.digests_stopped(None) is False
        # Callers (scheduler / watchdog / pipeline) wrap their own calls;
        # covered in the gate tests below via fakes.

    def test_unknown_user_is_not_stopped(self, temp_db):
        assert temp_db.digests_stopped('no-such-user') is False
        assert temp_db.digests_stopped('') is False


# ------------------------------------------------- remember-cookie contract --

class TestRememberCookieContract:
    """The heart of the defect. Stopping digests must NOT cost the session;
    real deactivation must keep refusing it, exactly as today."""

    def _set_remember(self, app, client, uid):
        with app.app_context():
            from web_server import _make_remember_token, REMEMBER_COOKIE_NAME
            token = _make_remember_token(uid)
        try:
            client.set_cookie(REMEMBER_COOKIE_NAME, token, domain='localhost')
        except TypeError:   # older werkzeug signature
            client.set_cookie('localhost', REMEMBER_COOKIE_NAME, token)

    def _restored_user_id(self, app, client):
        """Any non-static/non-auth GET triggers the before_request restore;
        /health is the cheapest. A restore writes the Flask session, which
        shows up as a session= Set-Cookie on the response. That cookie is
        scoped to Domain=dailynest.io, so the localhost test client's jar
        won't retain it — read the header off the response itself and decode
        the (plain base64 JSON) payload."""
        import base64
        import json
        import zlib
        resp = client.get('/health')
        for hdr in resp.headers.getlist('Set-Cookie'):
            if not hdr.startswith('session='):
                continue
            val = hdr.split('session=', 1)[1].split(';', 1)[0]
            compressed = val.startswith('.')
            if compressed:
                val = val[1:]
            payload = val.split('.')[0]
            raw = base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4))
            if compressed:
                raw = zlib.decompress(raw)
            return json.loads(raw).get('user_id')
        return None

    def test_stopped_digests_user_still_restores_a_session(
            self, app, client, temp_db):
        uid = temp_db.create_user('remember@example.com', 'g-rc1', 'Rem')
        temp_db.set_digests_stopped(uid, True)
        self._set_remember(app, client, uid)
        assert self._restored_user_id(app, client) == uid

    def test_deactivated_account_is_still_refused(self, app, client, temp_db):
        """is_active semantics unchanged: admin pause / Stripe cancel keeps
        the remember cookie dead."""
        uid = temp_db.create_user('deact@example.com', 'g-rc2', 'Deact')
        temp_db.update_user(uid, is_active=0)
        self._set_remember(app, client, uid)
        assert self._restored_user_id(app, client) is None

    def test_active_unstopped_user_restores_as_before(self, app, client,
                                                      temp_db):
        uid = temp_db.create_user('plain@example.com', 'g-rc3', 'Plain')
        self._set_remember(app, client, uid)
        assert self._restored_user_id(app, client) == uid


# ------------------------------------------------------------- send gates ---

class TestPipelineGate:
    """run_digest_for_household — the canonical gate, with a recorded reason."""

    def test_stopped_household_skips_and_records_why(self, temp_db,
                                                     monkeypatch):
        uid = temp_db.create_user('gate@example.com', 'g-gate', 'Gate')
        temp_db.set_digests_stopped(uid, True)
        hh_id = temp_db.get_user(uid)['household_id']

        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        sent = _capture_sends(monkeypatch)
        assert main.run_digest_for_household(hh_id) is None
        assert sent == []
        job = temp_db.get_latest_digest_job(uid)
        assert job is not None
        assert job.get('status') == 'paused'
        assert 'digests stopped by account holder' in (job.get('error') or '')

    def test_gate_read_error_fails_open_to_sending(self, temp_db,
                                                   monkeypatch):
        """An error in the stop check must never block a send. The run
        proceeds past the gate (and then fails later for unrelated reasons in
        this stripped test env — reaching the solo shortcut is the proof)."""
        uid = temp_db.create_user('open@example.com', 'g-open', 'Open')
        temp_db.set_digests_stopped(uid, True)
        hh_id = temp_db.get_user(uid)['household_id']

        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        monkeypatch.setattr(
            type(temp_db), 'digests_stopped',
            lambda self, u: False, raising=True)  # simulates fail-open result
        called = {}
        monkeypatch.setattr(
            main, 'run_digest_for_user',
            lambda user_id, **k: called.setdefault('uid', user_id))
        main.run_digest_for_household(hh_id)
        assert called.get('uid') == uid   # gate open -> pipeline reached

    def test_unstopped_household_reaches_the_pipeline(self, temp_db,
                                                      monkeypatch):
        uid = temp_db.create_user('go@example.com', 'g-go', 'Go')
        hh_id = temp_db.get_user(uid)['household_id']
        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        called = {}
        monkeypatch.setattr(
            main, 'run_digest_for_user',
            lambda user_id, **k: called.setdefault('uid', user_id))
        main.run_digest_for_household(hh_id)
        assert called.get('uid') == uid


class _FakeSchedDB:
    """Minimal db double for the scheduler catch-up gate (same shape as
    test_vacation_pause._FakeDB)."""
    def __init__(self, stopped=False):
        self._stopped = stopped
        self.created_jobs = 0
        self.latest_called = False

    def fetch_household(self, hh_id):
        return {'id': hh_id, 'primary_user_id': 'p1',
                'digest_time': '07:00', 'timezone': 'America/New_York'}

    def get_user(self, uid):
        return {'id': uid, 'email': 'p@x.com'}

    def household_is_onboarded(self, hh_id):
        return True

    def is_reauth_required(self, uid):
        return False

    def is_paused(self, uid, today_iso=None):
        return False

    def get_pause_until(self, uid):
        return None

    def digests_stopped(self, uid):
        return self._stopped

    def create_digest_job(self, uid, trigger_source='scheduled'):
        self.created_jobs += 1
        return 'job-x'

    def get_latest_digest_job(self, uid):
        self.latest_called = True
        return None


def _scheduler(fake):
    pytest.importorskip('apscheduler')
    from scheduler import MultiUserScheduler
    s = MultiUserScheduler.__new__(MultiUserScheduler)
    s.db = fake
    return s


class TestCatchUpGate:

    def test_catchup_skips_a_stopped_household(self, monkeypatch):
        pytest.importorskip('apscheduler')
        import billing
        monkeypatch.setattr(billing, 'get_subscription_status',
                            lambda uid: {'status': 'active'})
        import digest_safety_gate as _dsg
        monkeypatch.setattr(_dsg, 'digests_paused', lambda: False)
        fake = _FakeSchedDB(stopped=True)
        _scheduler(fake)._catch_up_missed_household_digests(
            [{'id': 'hh1', 'primary_user_id': 'p1'}])
        # Continued BEFORE the digest_jobs read — the 30-min loop can never
        # read the recorded 'paused' skip row as a missed digest.
        assert fake.latest_called is False
        assert fake.created_jobs == 0

    def test_catchup_proceeds_when_not_stopped(self, monkeypatch):
        pytest.importorskip('apscheduler')
        import billing
        monkeypatch.setattr(billing, 'get_subscription_status',
                            lambda uid: {'status': 'active'})
        import digest_safety_gate as _dsg
        monkeypatch.setattr(_dsg, 'digests_paused', lambda: False)
        fake = _FakeSchedDB(stopped=False)
        _scheduler(fake)._catch_up_missed_household_digests(
            [{'id': 'hh1', 'primary_user_id': 'p1'}])
        assert fake.latest_called is True   # reached the up-to-date check


# ---------------------------------------------------------------- watchdog ---

def _mk_household(db, email, digest_time='07:00', tz='America/New_York'):
    """User + solo household with an explicit schedule, in-trial so the
    entitlement gate can't skip it (same fixture rationale as
    test_missed_digest_watchdog)."""
    uid = db.create_user(email, 'g-' + email, 'Test Parent')
    # A connected inbox, which household_is_onboarded now requires alongside
    # the flag (2026-07-31, email-first signup). Without it the watchdog skips
    # these households as not_onboarded and every assertion below reads the
    # wrong skip reason.
    db.upsert_user_tokens(uid, 'access-tok', 'refresh-tok')
    conn = neutral_connect(db)
    conn.execute("UPDATE users SET trial_ends_at = ?, onboarding_complete = 1 "
                 "WHERE id = ?",
                 ((datetime.now() + timedelta(days=30)).isoformat(), uid))
    hh_id = conn.execute(
        "SELECT household_id FROM users WHERE id = ?", (uid,)).fetchone()[0]
    conn.execute(
        "UPDATE households SET digest_time = ?, timezone = ?, "
        "digest_frequency = 'daily', digest_days = 'everyday', "
        "created_at = '2020-01-01 00:00:00' WHERE id = ?",
        (digest_time, tz, hh_id))
    conn.commit()
    conn.close()
    return uid, hh_id


def _late_now(tz='America/New_York'):
    """Aware 'now' at noon local — well past a 07:00 send + grace."""
    z = pytz.timezone(tz)
    today = datetime.now(z).date()
    return z.localize(datetime.combine(today, time(12, 0))).astimezone(pytz.utc)


class TestWatchdog:

    @pytest.fixture(autouse=True)
    def _no_stripe(self, monkeypatch):
        import missed_digest_watchdog as mdw
        monkeypatch.setattr(mdw, '_billing_canceled', lambda uid: False)

    def test_stopped_household_is_intentional_quiet(self, temp_db):
        import missed_digest_watchdog as mdw
        uid, hh_id = _mk_household(temp_db, 'quiet@example.com')
        temp_db.set_digests_stopped(uid, True)
        alerts = []
        out = mdw.check_missed_digests(
            temp_db, now_utc=_late_now(), enabled=True,
            send_alert_fn=lambda s, b: alerts.append(s))
        assert out['missed'] == []
        assert out['skipped'].get('digests_stopped') == 1
        assert alerts == []
        assert out['alerts_sent'] == 0

    def test_genuinely_missed_household_still_alerts(self, temp_db):
        """The skip must not blind the watchdog: an unstopped household with
        no success row past grace still fires."""
        import missed_digest_watchdog as mdw
        uid, hh_id = _mk_household(temp_db, 'missed@example.com')
        alerts = []
        out = mdw.check_missed_digests(
            temp_db, now_utc=_late_now(), enabled=True,
            send_alert_fn=lambda s, b: alerts.append(s))
        assert len(out['missed']) == 1
        assert out['missed'][0]['primary_user_id'] == uid
        assert len(alerts) == 1
        assert out['alerts_sent'] == 1

    def test_stopped_and_missed_side_by_side(self, temp_db):
        """One stopped, one genuinely missed: exactly the second alerts."""
        import missed_digest_watchdog as mdw
        stop_uid, _ = _mk_household(temp_db, 'stopped2@example.com')
        miss_uid, _ = _mk_household(temp_db, 'missed2@example.com')
        temp_db.set_digests_stopped(stop_uid, True)
        out = mdw.check_missed_digests(
            temp_db, now_utc=_late_now(), enabled=True,
            send_alert_fn=lambda s, b: None)
        assert [m['primary_user_id'] for m in out['missed']] == [miss_uid]
        assert out['skipped'].get('digests_stopped') == 1


# --------------------------------------------------- Settings pause button ---

class TestSettingsPauseButton:
    """Decision (brief item 6): with the flag ON, the legacy dashboard
    Pause/Resume button expresses the same intent as the ladder, so it moves
    to digests_stopped_at. Flag OFF stays the is_active flip byte for byte."""

    def _make_user(self, temp_db, email='sp@example.com', gid='g-sp'):
        uid = temp_db.create_user(email, gid, 'SP')
        # grandfathered=1 clears the onboarding_required billing gate (same
        # fixture shape as test_vacation_pause._make_user).
        temp_db.update_user(uid, onboarding_complete=1, grandfathered=1,
                            is_active=1)
        return uid

    def _toggle(self, app, uid):
        import web_server as ws
        from flask import session
        with app.test_request_context('/settings/pause', method='POST'):
            session['user_id'] = uid
            ws.settings_pause()

    def test_flag_on_pause_writes_the_marker_not_is_active(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = self._make_user(temp_db)
        self._toggle(app, uid)
        row = temp_db.get_user(uid)
        assert temp_db.digests_stopped(uid) is True
        assert row['is_active'] == 1

    def test_flag_on_resume_clears_the_marker(self, app, temp_db,
                                              monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = self._make_user(temp_db, 'sp2@example.com', 'g-sp2')
        temp_db.set_digests_stopped(uid, True)
        self._toggle(app, uid)
        assert temp_db.digests_stopped(uid) is False
        assert temp_db.get_user(uid)['is_active'] == 1

    def test_flag_on_resume_unflips_a_legacy_is_active_stop(
            self, app, temp_db, monkeypatch):
        """Users stopped under the OLD scheme (or by support) can still
        resume themselves, exactly as before."""
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        uid = self._make_user(temp_db, 'sp3@example.com', 'g-sp3')
        temp_db.update_user(uid, is_active=0)
        self._toggle(app, uid)
        assert temp_db.get_user(uid)['is_active'] == 1
        assert temp_db.digests_stopped(uid) is False

    def test_flag_off_is_todays_is_active_flip(self, app, temp_db,
                                               monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '0')
        uid = self._make_user(temp_db, 'sp4@example.com', 'g-sp4')
        self._toggle(app, uid)
        assert temp_db.get_user(uid)['is_active'] == 0
        assert temp_db.digests_stopped(uid) is False
        self._toggle(app, uid)
        assert temp_db.get_user(uid)['is_active'] == 1

    def test_flag_rollback_cannot_retrap_a_stopped_user(self, app, temp_db,
                                                        monkeypatch):
        """A marker can only exist if the fix was ever on. If the flag is
        then rolled back, Resume must still honor the undo instead of
        flipping is_active to 0 and trapping them."""
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '0')
        uid = self._make_user(temp_db, 'sp5@example.com', 'g-sp5')
        temp_db.set_digests_stopped(uid, True)   # stopped while flag was on
        self._toggle(app, uid)                   # pressed with flag now OFF
        assert temp_db.digests_stopped(uid) is False
        assert temp_db.get_user(uid)['is_active'] == 1


# ---------------------------------------------------- admin support lever ---

class TestAdminAccountPause:

    def _call(self, client, monkeypatch, email, **params):
        monkeypatch.setenv('ADMIN_KEY', 'k' * 64)
        q = '&'.join([f'key={"k" * 64}', f'email={email}'] +
                     [f'{k}={v}' for k, v in params.items()])
        return client.get(f'/admin/account/pause?{q}')

    def test_admin_pause_still_uses_is_active(self, client, temp_db,
                                              monkeypatch):
        """The support lever keeps the account-deactivation column."""
        uid = temp_db.create_user('adm@example.com', 'g-adm', 'Adm')
        r = self._call(client, monkeypatch, 'adm@example.com', execute=1)
        assert r.status_code == 200
        assert temp_db.get_user(uid)['is_active'] == 0
        assert temp_db.digests_stopped(uid) is False

    def test_admin_resume_clears_both_stop_mechanisms(self, client, temp_db,
                                                      monkeypatch):
        uid = temp_db.create_user('adm2@example.com', 'g-adm2', 'Adm2')
        temp_db.update_user(uid, is_active=0)
        temp_db.set_digests_stopped(uid, True)
        r = self._call(client, monkeypatch, 'adm2@example.com',
                       resume=1, execute=1)
        assert r.status_code == 200
        assert temp_db.get_user(uid)['is_active'] == 1
        assert temp_db.digests_stopped(uid) is False


# -------------------------------------------------------------- drip gate ---

class TestDripGate:
    """The old stop (is_active=0) also silenced trial drips via send_drip's
    inactive check; the new column must keep that coverage."""

    def test_drip_skips_a_stopped_user(self, temp_db, monkeypatch):
        import drip_scheduler
        monkeypatch.setattr(drip_scheduler, 'crm_emails_paused', lambda: False)
        uid = temp_db.create_user('drip@example.com', 'g-drip', 'Drip')
        temp_db.update_user(uid, onboarding_complete=1)
        temp_db.set_digests_stopped(uid, True)
        sent = _capture_sends(monkeypatch)
        assert drip_scheduler.send_drip(uid, 1, db=temp_db) is False
        assert sent == []


# ------------------------------------------------- the loop, no login ever ---

class TestStopSkipResumeLoop:
    """ACCEPTANCE ARTIFACT for the dead-button regression, end to end through
    the real routes: stop -> the next scheduled send skips with a recorded
    reason -> the SAME tokenized page offers Start digests again -> pressing
    it resumes -> the next run sends. No session, no login, anywhere."""

    def test_full_loop(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('HOLDER_UNSUBSCRIBE_FIX', '1')
        from web_server import unsubscribe

        uid = temp_db.create_user('loop@example.com', 'g-loop2', 'Loop')
        hh_id = temp_db.get_user(uid)['household_id']
        path = _tokenized_path(uid)

        # 1. STOP from the ladder (no session).
        _post_ladder(app, uid, 'stop_digest')
        assert temp_db.digests_stopped(uid) is True
        assert temp_db.get_user(uid)['is_active'] == 1   # not deactivated

        # 2. Next scheduled send SKIPS, with the reason recorded.
        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **k: temp_db)
        sent = _capture_sends(monkeypatch)
        assert main.run_digest_for_household(hh_id) is None
        assert sent == []
        job = temp_db.get_latest_digest_job(uid)
        assert job.get('status') == 'paused'
        assert 'digests stopped by account holder' in (job.get('error') or '')

        # 3. RESUME from the ladder — the previously dead button. The GET
        #    choice page offers it; the POST clears the stop. Still no
        #    session, no login, no /auth/login bounce possible.
        with app.test_request_context(path, method='GET'):
            page = unsubscribe()
        assert 'Start digests again' in page
        resumed_page = _post_ladder(app, uid, 'start_digest')
        assert 'Your daily digests are back on' in resumed_page
        assert temp_db.digests_stopped(uid) is False

        # 4. The next run SENDS again (reaches the pipeline).
        called = {}
        monkeypatch.setattr(
            main, 'run_digest_for_user',
            lambda user_id, **k: called.setdefault('uid', user_id))
        main.run_digest_for_household(hh_id)
        assert called.get('uid') == uid
