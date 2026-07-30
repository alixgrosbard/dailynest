"""VACATION PAUSE (/settings/pause, 2026-07-15).

A customer can pause their household's digest for 1/2 weeks or until a chosen
date (max 60 days). While pause_until is in the future the scheduled AND
catch-up sends are skipped; a paused day is never retro-sent when the pause
lifts. Pausing never touches is_active, billing, or recipients — Resume just
clears pause_until.
"""
import os
import sys
import uuid
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

from database import Database


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'pause.db'))


def _user(db, email='u@x.com'):
    return db.create_user(email, 'g-' + uuid.uuid4().hex[:8])


def _iso(days=0):
    return (datetime.now().date() + timedelta(days=days)).strftime('%Y-%m-%d')


# --------------------------------------------------------------- CRUD surface

def test_migration_idempotent(tmp_path):
    p = str(tmp_path / 'm.db')
    Database(db_path=p)
    Database(db_path=p)   # second init must not raise
    d = Database(db_path=p)
    uid = _user(d)
    assert d.get_pause_until(uid) is None
    assert d.is_paused(uid) is False


def test_set_and_get_pause_until_roundtrip(db):
    uid = _user(db)
    future = _iso(7)
    assert db.set_pause_until(uid, future) is True
    assert db.get_pause_until(uid) == future
    assert db.is_paused(uid) is True


def test_resume_clears_pause(db):
    uid = _user(db)
    db.set_pause_until(uid, _iso(7))
    assert db.set_pause_until(uid, None) is True
    assert db.get_pause_until(uid) is None
    assert db.is_paused(uid) is False


def test_resume_does_not_touch_is_active_or_billing(db):
    """Resume (and pause) leave is_active untouched — pausing must never
    deactivate the account."""
    uid = _user(db)
    db.update_user(uid, is_active=1)
    db.set_pause_until(uid, _iso(7))
    assert db.get_user(uid)['is_active'] == 1   # pause didn't deactivate
    db.set_pause_until(uid, None)
    assert db.get_user(uid)['is_active'] == 1   # resume didn't touch it either


def test_is_paused_boundaries(db):
    uid = _user(db)
    # Past date -> not paused.
    db.set_pause_until(uid, _iso(-1))
    assert db.is_paused(uid) is False
    # Today -> the resume day IS a send day (pause_until is the first day back),
    # so is_paused compares strictly greater-than -> today reads as NOT paused.
    db.set_pause_until(uid, _iso(0))
    assert db.is_paused(uid) is False
    # Future -> paused.
    db.set_pause_until(uid, _iso(1))
    assert db.is_paused(uid) is True


def test_is_paused_respects_explicit_today(db):
    uid = _user(db)
    db.set_pause_until(uid, '2026-07-20')
    assert db.is_paused(uid, today_iso='2026-07-19') is True   # before resume
    assert db.is_paused(uid, today_iso='2026-07-20') is False  # resume day sends
    assert db.is_paused(uid, today_iso='2026-07-21') is False  # after


# --------------------------------------------------------- scheduler skip

class _FakeDB:
    """Minimal db double for scheduler paths. Records whether the run
    proceeded past the pause gate (create_digest_job / get_latest_digest_job
    are the first calls AFTER the gate)."""
    def __init__(self, paused_until=None):
        self._pause = paused_until
        self.created_jobs = 0
        self.latest_called = False

    def fetch_household(self, hh_id):
        return {'id': hh_id, 'primary_user_id': 'p1',
                'digest_time': '07:00', 'timezone': 'America/New_York'}

    def is_reauth_required(self, uid):
        return False

    def digests_stopped(self, uid):
        # Holder "stop my digests" gate (2026-07-30) sits next to the pause
        # gate in catch-up; not stopped here so pause tests stay pure.
        return False

    def is_paused(self, uid, today_iso=None):
        if not self._pause:
            return False
        if today_iso is None:
            today_iso = datetime.now().strftime('%Y-%m-%d')
        return str(self._pause)[:10] > str(today_iso)[:10]

    def get_pause_until(self, uid):
        return self._pause

    def create_digest_job(self, uid, trigger_source='scheduled'):
        self.created_jobs += 1
        return 'job-x'

    def get_user(self, uid):
        return {'id': uid, 'email': 'p@x.com'}

    def household_is_onboarded(self, hh_id):
        return True

    def get_latest_digest_job(self, uid):
        self.latest_called = True
        return None


def _scheduler(fake):
    pytest.importorskip('apscheduler')
    from scheduler import MultiUserScheduler
    s = MultiUserScheduler.__new__(MultiUserScheduler)
    s.db = fake
    return s


def test_run_household_skips_when_paused(monkeypatch):
    pytest.importorskip('apscheduler')
    import billing
    monkeypatch.setattr(billing, 'get_subscription_status',
                        lambda uid: {'status': 'active'})
    fake = _FakeDB(paused_until=_iso(5))   # paused 5 days out
    _scheduler(fake)._run_household_digest('hh1')
    assert fake.created_jobs == 0    # gate skipped BEFORE job creation


def test_run_household_proceeds_when_not_paused(monkeypatch):
    pytest.importorskip('apscheduler')
    import billing
    monkeypatch.setattr(billing, 'get_subscription_status',
                        lambda uid: {'status': 'active'})
    # Stub the actual run so we only assert the gate was passed (job created).
    import main
    monkeypatch.setattr(main, 'run_digest_for_household',
                        lambda hh_id, job_id=None: None)
    fake = _FakeDB(paused_until=None)
    _scheduler(fake)._run_household_digest('hh1')
    assert fake.created_jobs == 1    # passed the pause gate -> job created


def test_run_household_proceeds_when_pause_expired(monkeypatch):
    """A past pause_until reads as not-paused -> the send proceeds normally
    (resume is automatic, no action needed)."""
    pytest.importorskip('apscheduler')
    import billing
    monkeypatch.setattr(billing, 'get_subscription_status',
                        lambda uid: {'status': 'active'})
    import main
    monkeypatch.setattr(main, 'run_digest_for_household',
                        lambda hh_id, job_id=None: None)
    fake = _FakeDB(paused_until=_iso(-2))   # pause lifted 2 days ago
    _scheduler(fake)._run_household_digest('hh1')
    assert fake.created_jobs == 1


def test_catchup_skips_when_paused(monkeypatch):
    pytest.importorskip('apscheduler')
    import billing
    monkeypatch.setattr(billing, 'get_subscription_status',
                        lambda uid: {'status': 'active'})
    import digest_safety_gate as _dsg
    monkeypatch.setattr(_dsg, 'digests_paused', lambda: False)
    fake = _FakeDB(paused_until=_iso(5))
    households = [{'id': 'hh1', 'primary_user_id': 'p1'}]
    _scheduler(fake)._catch_up_missed_household_digests(households)
    # Continued BEFORE building the scheduled-today math / latest-job check ->
    # a paused day is never retro-sent.
    assert fake.latest_called is False
    assert fake.created_jobs == 0


def test_catchup_proceeds_when_pause_expired(monkeypatch):
    """Once pause_until has passed, catch-up evaluates normally — is_paused is
    False so it reaches the latest-job check (and would fire today's digest,
    not the skipped days)."""
    pytest.importorskip('apscheduler')
    import billing
    monkeypatch.setattr(billing, 'get_subscription_status',
                        lambda uid: {'status': 'active'})
    import digest_safety_gate as _dsg
    monkeypatch.setattr(_dsg, 'digests_paused', lambda: False)
    fake = _FakeDB(paused_until=_iso(-1))   # lifted yesterday
    households = [{'id': 'hh1', 'primary_user_id': 'p1'}]
    _scheduler(fake)._catch_up_missed_household_digests(households)
    assert fake.latest_called is True   # reached the up-to-date check


# --------------------------------------------------------- route round-trip

def _route_env(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')


def _make_user(temp_db, email='parent@example.com', gid='g-pause-1'):
    uid = temp_db.create_user(email, gid, 'Alix')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1,
                        is_active=1, display_name='Alix')
    return uid


def test_pause_set_route_1week(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db)
    with app.test_request_context('/settings/pause/set', method='POST',
                                  data={'option': '1week'}):
        session['user_id'] = uid
        ws.settings_pause_set()
    pu = temp_db.get_pause_until(uid)
    assert pu is not None
    expected = (datetime.now().date() + timedelta(days=7)).strftime('%Y-%m-%d')
    assert pu == expected


def test_pause_set_route_caps_at_60_days(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db)
    far = (datetime.now().date() + timedelta(days=200)).strftime('%Y-%m-%d')
    with app.test_request_context('/settings/pause/set', method='POST',
                                  data={'option': 'date', 'until': far}):
        session['user_id'] = uid
        ws.settings_pause_set()
    pu = temp_db.get_pause_until(uid)
    cap = (datetime.now().date() + timedelta(days=60)).strftime('%Y-%m-%d')
    assert pu == cap   # capped to 60 days out


def test_pause_set_route_rejects_past_date(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db)
    past = (datetime.now().date() - timedelta(days=3)).strftime('%Y-%m-%d')
    with app.test_request_context('/settings/pause/set', method='POST',
                                  data={'option': 'date', 'until': past}):
        session['user_id'] = uid
        ws.settings_pause_set()
    assert temp_db.get_pause_until(uid) is None   # not set


def test_pause_resume_route_clears(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db)
    temp_db.set_pause_until(uid, (datetime.now().date() + timedelta(days=7))
                            .strftime('%Y-%m-%d'))
    with app.test_request_context('/settings/pause/resume', method='POST'):
        session['user_id'] = uid
        ws.settings_pause_resume()
    assert temp_db.get_pause_until(uid) is None
    # Resume didn't deactivate the account.
    assert temp_db.get_user(uid)['is_active'] == 1


def test_pause_page_renders_resume_when_paused(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db)
    resume = (datetime.now().date() + timedelta(days=7))
    temp_db.set_pause_until(uid, resume.strftime('%Y-%m-%d'))
    with app.test_request_context('/settings/pause'):
        session['user_id'] = uid
        html = ws.settings_pause_page()
    assert 'Resume now' in html
    assert resume.strftime('%b %-d') in html


def test_pause_page_renders_options_when_not_paused(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db)
    with app.test_request_context('/settings/pause'):
        session['user_id'] = uid
        html = ws.settings_pause_page()
    assert 'Pause for 1 week' in html
    assert 'Pause for 2 weeks' in html
    assert 'Resume now' not in html
