"""DIGESTS_PAUSED — the literal full-pause switch.

Founder directive 2026-06-12: "pause all the emails until we are 100% sure
of the quality."

Contract under test:
  - DIGESTS_PAUSED (env, read at call time, default OFF): when on,
    run_digest_for_user returns early BEFORE scanning/sending for every
    non-test-bed account. The digest_jobs row is marked 'paused' and a
    greppable '[digests-paused]' line is logged.
  - Founder/test-bed accounts still run — the loop must keep proving quality.
  - The founder gets ONE alert the FIRST time the pause skips anyone in a
    day ("DailyNest digests are PAUSED — N skipped today"), not per-user spam.
  - Digests only: drips and transactional email are untouched (this module
    never touches drip_scheduler).
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import main
from database import Database


class _CredsCalled(Exception):
    """Sentinel raised in place of the OAuth credential load — proves the
    pipeline got PAST the pause gate (the pause must skip before any
    scan-stage work)."""


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = Database(db_path=str(tmp_path / 'paused.db'))
    monkeypatch.setattr(main, 'Database', lambda *a, **kw: db)

    alerts = []
    import notifications
    def capture_alert(subject, body, recipient=None, **kwargs):
        alerts.append({'subject': subject, 'body': body})
        # The production wrapper now requires a durable provider-shaped
        # result before it records the pause marker.
        return {'id': 'pause-receipt-1', 'durable': True,
                'status': 'submitted'}

    monkeypatch.setattr(notifications, 'send_alert_email', capture_alert)

    def sentinel(user_id):
        raise _CredsCalled(user_id)
    import auth
    monkeypatch.setattr(auth, 'get_user_credentials', sentinel)
    return db, alerts


def _user(db, email='customer@example.com'):
    uid = db.create_user(email, 'google-%s' % email, 'Test Parent')
    # A connected inbox. Since 2026-07-31 run_digest_for_user skips an account
    # that has never connected Gmail (status 'skipped_never_connected') before
    # it reaches the credential load, so without this the tests below that
    # assert a run gets PAST the pause gate would never reach their sentinel.
    db.upsert_user_tokens(uid, 'access-tok', 'refresh-tok')
    return uid


def _paused_alerts(alerts):
    return [a for a in alerts if 'PAUSED' in a['subject']]


def test_digests_paused_default_off(monkeypatch):
    import digest_safety_gate as gate
    monkeypatch.delenv('DIGESTS_PAUSED', raising=False)
    assert gate.digests_paused() is False


@pytest.mark.parametrize('v', ['1', 'true', 'yes', 'on', 'TRUE'])
def test_digests_paused_on_values(monkeypatch, v):
    import digest_safety_gate as gate
    monkeypatch.setenv('DIGESTS_PAUSED', v)
    assert gate.digests_paused() is True


@pytest.mark.parametrize('v', ['0', 'false', 'no', 'off', ''])
def test_digests_paused_off_values(monkeypatch, v):
    import digest_safety_gate as gate
    monkeypatch.setenv('DIGESTS_PAUSED', v)
    assert gate.digests_paused() is False


def test_paused_customer_is_skipped_before_scan(env, monkeypatch, capsys):
    """The core behavior: paused customer run returns early — no OAuth load,
    no scan, no send — and the job is marked 'paused'."""
    db, alerts = env
    monkeypatch.setenv('DIGESTS_PAUSED', '1')
    uid = _user(db)

    result = main.run_digest_for_user(uid)   # must NOT reach the creds load

    assert result is None
    job = db.get_latest_digest_job(uid)
    assert job is not None
    assert job['status'] == 'paused'
    assert '[digests-paused]' in capsys.readouterr().out
    # No digest of any kind was produced.
    assert db.get_user_digest_history(uid, 5) == []


def test_paused_founder_still_runs(env, monkeypatch):
    """Founder/test-bed accounts must keep sending — the loop keeps running
    so quality can actually be verified."""
    db, alerts = env
    monkeypatch.setenv('DIGESTS_PAUSED', '1')
    uid = _user(db, email='alixgrosbard@gmail.com')

    with pytest.raises(_CredsCalled):
        main.run_digest_for_user(uid)

    job = db.get_latest_digest_job(uid)
    assert job['status'] != 'paused', 'founder must get PAST the pause gate'
    assert _paused_alerts(alerts) == [], 'no pause alert for a non-skip'


def test_pause_alert_sent_once_per_day(env, monkeypatch):
    db, alerts = env
    monkeypatch.setenv('DIGESTS_PAUSED', '1')
    u1 = _user(db, 'one@example.com')
    u2 = _user(db, 'two@example.com')

    main.run_digest_for_user(u1)
    main.run_digest_for_user(u2)

    pa = _paused_alerts(alerts)
    assert len(pa) == 1, 'exactly ONE founder alert per day, not per user'
    assert pa[0]['subject'] == 'DailyNest digests are PAUSED: 1 skipped today'
    # Both skips are still individually recorded as paused jobs.
    assert db.get_latest_digest_job(u1)['status'] == 'paused'
    assert db.get_latest_digest_job(u2)['status'] == 'paused'


def test_pause_default_off_runs_normally(env, monkeypatch):
    db, alerts = env
    monkeypatch.delenv('DIGESTS_PAUSED', raising=False)
    uid = _user(db)
    with pytest.raises(_CredsCalled):
        main.run_digest_for_user(uid)
    assert db.get_latest_digest_job(uid)['status'] != 'paused'
    assert _paused_alerts(alerts) == []


def test_pause_markers_do_not_pollute_held_listing(env, monkeypatch):
    """The once-a-day alert marker rides in held_digests but must never show
    up on /admin/digest-gate/held."""
    db, alerts = env
    monkeypatch.setenv('DIGESTS_PAUSED', '1')
    uid = _user(db)
    main.run_digest_for_user(uid)
    assert db.list_held_digests() == []


def test_paused_paired_household_skips_before_member_scans(env, monkeypatch):
    """run_digest_for_household scans every member inbox BEFORE delegating
    to run_digest_for_user — the pause must short-circuit ahead of that
    scan, not just ahead of the send."""
    db, alerts = env
    monkeypatch.setenv('DIGESTS_PAUSED', '1')
    u1 = _user(db, 'mom@example.com')
    u2 = _user(db, 'dad@example.com')
    members = [db.get_user(u1), db.get_user(u2)]
    monkeypatch.setattr(db, 'fetch_active_users_for_household',
                        lambda hh: members)

    def boom(*a, **kw):
        raise AssertionError('paused household must not scan member inboxes')
    monkeypatch.setattr(main, '_household_oneshot_source_loader', boom)

    result = main.run_digest_for_household('hh-1')

    assert result is None
    assert db.get_latest_digest_job(u1)['status'] == 'paused'
    assert len(_paused_alerts(alerts)) == 1


def test_paused_household_with_testbed_member_still_runs(env, monkeypatch):
    """A household containing a test-bed member keeps running (the scan
    proceeds; the per-user gate decides about the send)."""
    db, alerts = env
    monkeypatch.setenv('DIGESTS_PAUSED', '1')
    u1 = _user(db, 'alixgrosbard@gmail.com')
    u2 = _user(db, 'partner@example.com')
    members = [db.get_user(u1), db.get_user(u2)]
    monkeypatch.setattr(db, 'fetch_active_users_for_household',
                        lambda hh: members)

    class _ScanReached(Exception):
        pass

    def scan_sentinel(*a, **kw):
        raise _ScanReached()
    monkeypatch.setattr(main, '_household_oneshot_source_loader', scan_sentinel)

    with pytest.raises(_ScanReached):
        main.run_digest_for_household('hh-2')
    assert _paused_alerts(alerts) == []


def test_paused_scheduler_catchup_does_not_refire(env, monkeypatch):
    """The 30-min scheduler reload's catch-up pass must not re-fire paused
    households every interval (no job row, no thread, no log spam). When the
    env flag is unset, the very next pass catches everyone up."""
    db, alerts = env
    monkeypatch.setenv('DIGESTS_PAUSED', '1')
    uid = _user(db, 'late@example.com')
    db.update_user(uid, onboarding_complete=1)

    import billing
    monkeypatch.setattr(billing, 'get_subscription_status',
                        lambda u: {'status': 'active'})
    import scheduler as sched_mod
    s = sched_mod.MultiUserScheduler(db=db)
    household = {'id': 'hh-x', 'primary_user_id': uid,
                 'digest_time': '00:00', 'timezone': 'America/New_York'}

    s._catch_up_missed_household_digests([household])

    assert db.get_latest_digest_job(uid) is None, (
        'paused catch-up must not even create a job row')
