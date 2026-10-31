"""RE-AUTH RESCUE (2026-07-06, jsedlis revoked-token incident).

Dead Google tokens PAUSE a user (stamp reauth_required_at, job 'skipped_reauth',
ONE founder alert) instead of failing + alerting every 30 min. The scheduler +
catch-up skip paused users; a successful re-auth clears the stamp and resumes.
A branded reconnect email sends once per episode behind REAUTH_RESCUE_ENABLED.
"""
import os
import sys
import types
import uuid
import contextlib
from datetime import datetime

import pytest

from database import Database
import main
import drip_scheduler
import email_service
import lifecycle
import founder_notify


# 10:00 America/New_York on a daylight-time date. Reauth reminders are now
# held until this customer-local window.
MORNING_UTC = datetime(2026, 8, 13, 14, 0, 0)


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'reauth.db'))


@contextlib.contextmanager
def _flag(value):
    prev = os.environ.get('REAUTH_RESCUE_ENABLED')
    if value is None:
        os.environ.pop('REAUTH_RESCUE_ENABLED', None)
    else:
        os.environ['REAUTH_RESCUE_ENABLED'] = value
    try:
        yield
    finally:
        if prev is None:
            os.environ.pop('REAUTH_RESCUE_ENABLED', None)
        else:
            os.environ['REAUTH_RESCUE_ENABLED'] = prev


@contextlib.contextmanager
def _stub_admin_alert(sink):
    """Stub web_server so the lazy `from web_server import _send_admin_alert`
    resolves to a counter without importing the real Flask app."""
    prev = sys.modules.get('web_server')
    prev_sender = founder_notify._default_sender
    sys.modules['web_server'] = types.SimpleNamespace(
        _send_admin_alert=lambda subj, body: sink.append((subj, body)))
    founder_notify._default_sender = (
        lambda **kw: sink.append((kw.get('subject'), kw.get('text_body'))) or
        {'id': 'founder-test'})
    try:
        yield
    finally:
        founder_notify._default_sender = prev_sender
        if prev is None:
            sys.modules.pop('web_server', None)
        else:
            sys.modules['web_server'] = prev


def _user(db, email='u@x.com'):
    return db.create_user(email, 'g-' + uuid.uuid4().hex[:8])


# ------------------------------------------------------------ detection helper

def test_is_reauth_error_classifies():
    assert main._is_reauth_error(ValueError("No OAuth tokens found for user x. Please re-authenticate."))
    assert main._is_reauth_error(ValueError("OAuth token expired or revoked for user x. Please re-authenticate."))
    assert main._is_reauth_error(Exception("invalid_grant"))
    assert not main._is_reauth_error(ValueError("No recipients configured"))
    assert not main._is_reauth_error(Exception("Anthropic timeout"))


# ------------------------------------------------------------------ DB surface

def test_migration_idempotent(tmp_path):
    p = str(tmp_path / 'm.db')
    Database(db_path=p)
    Database(db_path=p)   # second init must not raise (columns already exist)
    d = Database(db_path=p)
    uid = _user(d)
    assert d.is_reauth_required(uid) is False


def test_mark_reauth_required_stamps_once(db):
    uid = _user(db)
    assert db.mark_reauth_required(uid) is True    # newly stamped
    assert db.mark_reauth_required(uid) is False   # already set -> single alert
    assert db.is_reauth_required(uid) is True


def test_clear_reauth_clears_both(db):
    uid = _user(db)
    db.mark_reauth_required(uid)
    db.mark_reauth_email_sent(uid)
    db.clear_reauth(uid)
    assert db.is_reauth_required(uid) is False
    assert db.get_reauth_email_eligible_users() == []


def test_email_eligible_only_stamped_unsent(db):
    uid = _user(db, 'a@x.com')
    other = _user(db, 'b@x.com')   # not stamped
    db.mark_reauth_required(uid)
    ids = [u['id'] for u in db.get_reauth_email_eligible_users()]
    assert uid in ids and other not in ids
    db.mark_reauth_email_sent(uid)
    assert uid not in [u['id'] for u in db.get_reauth_email_eligible_users()]


def test_dead_tokens_backfill_detects_missing_tokens_and_failed_job(db):
    # No user_tokens row -> dead.
    no_tok = _user(db, 'notok@x.com')
    # Has a failed re-auth job -> dead.
    failed = _user(db, 'failed@x.com')
    jid = db.create_digest_job(failed, trigger_source='scheduled')
    db.complete_digest_job(jid, status='failed',
                           error='ValueError: ... Please re-authenticate.')
    # Already stamped -> excluded.
    stamped = _user(db, 'stamped@x.com')
    db.mark_reauth_required(stamped)
    found = {u['id'] for u in db.get_users_with_dead_tokens()}
    assert no_tok in found
    assert failed in found
    assert stamped not in found


# ----------------------------------------------------------- pause handler

def test_handle_reauth_pause_stamps_job_and_single_alert(db):
    uid = _user(db, 'pause@x.com')
    user = db.get_user(uid)
    alerts = []
    with _stub_admin_alert(alerts), _flag(None):
        jid1 = db.create_digest_job(uid, trigger_source='scheduled')
        r1 = main._handle_reauth_pause(db, uid, user, jid1,
                                       ValueError('Please re-authenticate.'))
        jid2 = db.create_digest_job(uid, trigger_source='scheduled')
        r2 = main._handle_reauth_pause(db, uid, user, jid2,
                                       ValueError('Please re-authenticate.'))
    assert r1 is None and r2 is None
    assert db.get_digest_job(jid1)['status'] == 'skipped_reauth'
    assert db.get_digest_job(jid2)['status'] == 'skipped_reauth'
    assert db.is_reauth_required(uid) is True
    assert len(alerts) == 1   # ONE alert across both detections


def test_pause_flag_off_sends_no_email(db, monkeypatch):
    sends = []
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kw: sends.append(kw))
    uid = _user(db, 'noemail@x.com')
    user = db.get_user(uid)
    alerts = []
    with _stub_admin_alert(alerts), _flag(None):   # flag OFF
        jid = db.create_digest_job(uid)
        main._handle_reauth_pause(db, uid, user, jid, ValueError('re-authenticate'))
    assert db.is_reauth_required(uid) is True   # pause still works
    assert sends == []                          # but no email


def test_pause_flag_on_sends_email_once(db, monkeypatch):
    sends = []
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kw: sends.append(kw))
    uid = _user(db, 'sendme@x.com')
    user = db.get_user(uid)
    alerts = []
    with _stub_admin_alert(alerts), _flag('1'):
        monkeypatch.setattr(lifecycle, '_now', lambda: MORNING_UTC)
        jid = db.create_digest_job(uid)
        main._handle_reauth_pause(db, uid, user, jid, ValueError('re-authenticate'))
        # a second detection in the same episode must NOT re-send
        main._maybe_send_reauth_email(db, uid)
    assert len(sends) == 1
    assert sends[0]['subject'] == 'DailyNest needs your Gmail reconnected'


# --------------------------------------------------------- drip sweep

def test_process_reauth_rescue_backfills_and_alerts(db, monkeypatch):
    sends = []
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kw: sends.append(kw))
    dead = _user(db, 'jsedlis@x.com')       # no tokens -> dead
    alerts = []
    with _stub_admin_alert(alerts), _flag('1'):
        drip_scheduler.process_reauth_rescue(db, now_utc=MORNING_UTC)
    assert db.is_reauth_required(dead) is True   # backfilled + paused
    assert len(alerts) == 2                       # status + submission receipt
    assert len(sends) == 1                        # one customer send attempt (flag on)
    assert alerts[0][0] == 'Gmail disconnected: jsedlis@x.com'
    assert alerts[1][0].startswith('DailyNest: Gmail reconnect reminder submitted')
    assert 'delivery is unconfirmed' in alerts[1][1].lower()
    assert 'What happened:' in alerts[0][1]
    assert 'What DailyNest did:' in alerts[0][1]
    assert ('Internal follow-up: DailyNest operations: Review Admin if the '
            'customer needs a personal follow-up.') in alerts[0][1]
    assert 'No founder action is requested.' in alerts[0][1]
    assert 'What you need to do:' not in alerts[0][1]


def test_process_reauth_rescue_flag_off_no_email(db, monkeypatch):
    sends = []
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kw: sends.append(kw))
    dead = _user(db, 'jsedlis2@x.com')
    alerts = []
    with _stub_admin_alert(alerts), _flag(None):
        drip_scheduler.process_reauth_rescue(db)
    assert db.is_reauth_required(dead) is True   # still paused (unconditional)
    assert sends == []                            # no email (flag off)


# --------------------------------------------------------- email copy

def test_reconnect_email_copy_and_no_emdash():
    html = email_service._build_reauth_rescue_html('Jamie')
    text = email_service._build_reauth_rescue_text('Jamie')
    assert 'until you reconnect Gmail' in html
    assert 'school and activity email' in html
    assert 'Reconnect Gmail' in html
    assert email_service.REAUTH_RECONNECT_URL in html
    assert email_service.REAUTH_RECONNECT_URL in text
    # Must force the full consent screen so a revoked-token user gets a fresh
    # refresh_token (a silent re-auth can return none, leaving them broken).
    assert 'force_consent=1' in email_service.REAUTH_RECONNECT_URL
    assert 'Hi Jamie,' in html
    # House rule: no em-dashes in customer copy.
    for ch in ('—', '&mdash;'):
        assert ch not in html
        assert ch not in text
    for unsupported in ('password change', 'security review', 'today',
                        'tomorrow morning', 'picks up right where'):
        assert unsupported not in html
        assert unsupported not in text


def test_legacy_reconnect_sender_uses_canonical_lifecycle_copy(monkeypatch):
    sends = []
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kwargs: sends.append(kwargs))

    email_service.send_reauth_reconnect_email('parent@example.com', 'Jamie')

    expected = lifecycle.build_reconnect_email(
        1, 'Jamie', 'parent@example.com')
    assert sends[0]['subject'] == expected['subject']
    assert "DailyNest can’t read new school and activity email" in sends[0]['html_body']
    assert expected['text_body'] in sends[0]['text_body']
    assert 'Manage preferences' in sends[0]['html_body']
    assert 'Unsubscribe' in sends[0]['html_body']
    assert 'Manage preferences' in sends[0]['text_body']
    assert 'Unsubscribe' in sends[0]['text_body']


def test_reauth_rescue_enabled_reads_env():
    with _flag(None):
        assert email_service.reauth_rescue_enabled() is False
    with _flag('1'):
        assert email_service.reauth_rescue_enabled() is True
    with _flag('off'):
        assert email_service.reauth_rescue_enabled() is False


# ------------------------------ FIX 1: transient refresh != re-auth

def _tm_with_refresh_error(db, monkeypatch, err):
    """A TokenManager whose creds.refresh() raises `err`, with token_tokens +
    decrypt stubbed so get_credentials reaches the refresh branch."""
    import token_manager as tm
    tmgr = tm.TokenManager(db)
    monkeypatch.setattr(tm, 'decrypt_token', lambda t: t)

    class FakeCreds:
        def __init__(self, **kw):
            self.refresh_token = 'r'
            self.expired = True
            self.valid = False
            self.token = 'a'

        def refresh(self, request):
            raise err

    monkeypatch.setattr(tm, 'Credentials', FakeCreds)
    monkeypatch.setattr(tm, 'Request', lambda: object())
    monkeypatch.setattr(db, 'get_user_tokens',
                        lambda uid: {'access_token': 'a', 'refresh_token': 'r',
                                     'token_expiry': None})
    deleted = []
    monkeypatch.setattr(
        db, 'delete_user_tokens_if_matches',
        lambda uid, expected: deleted.append(uid) or True)
    return tmgr, deleted


def test_invalid_grant_classifies_as_reauth(db, monkeypatch):
    tmgr, deleted = _tm_with_refresh_error(db, monkeypatch,
                                           Exception('invalid_grant: token revoked'))
    with pytest.raises(ValueError) as ei:
        tmgr.get_credentials('u1')
    assert main._is_reauth_error(ei.value)   # -> pauses
    assert deleted == ['u1']                  # revoked tokens deleted


def test_transient_refresh_error_is_not_reauth(db, monkeypatch):
    for err in (ConnectionError('connection reset'),
                TimeoutError('deadline exceeded'),
                Exception('HTTP 503 Service Unavailable')):
        tmgr, deleted = _tm_with_refresh_error(db, monkeypatch, err)
        with pytest.raises(ValueError) as ei:
            tmgr.get_credentials('u1')
        assert not main._is_reauth_error(ei.value)          # -> normal failed path
        assert 'Transient token refresh error' in str(ei.value)
        assert deleted == []                                # tokens NOT deleted


# ------------------------------ FIX 2: admin unpause endpoint

def test_admin_reauth_clear_endpoint(tmp_path, monkeypatch):
    pytest.importorskip('apscheduler')     # web_server imports the scheduler
    dbpath = str(tmp_path / 'endpoint.db')
    monkeypatch.setenv('DATABASE_PATH', dbpath)
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
    import importlib
    import web_server as ws
    importlib.reload(ws)   # rebind Database() default path + ADMIN_KEY read
    d = Database(db_path=dbpath)
    uid = d.create_user('paused@x.com', 'g-endpoint')
    d.mark_reauth_required(uid)
    d.mark_reauth_email_sent(uid)

    client = ws.app.test_client()
    # 404 without the key (fail-closed).
    assert client.post('/admin/reauth/clear?user=paused@x.com').status_code == 404
    # Clears both columns with the key.
    resp = client.post('/admin/reauth/clear?key=test-admin-key&user=paused@x.com')
    assert resp.status_code == 200
    assert resp.get_json()['reauth_required'] is False
    assert d.is_reauth_required(uid) is False
    assert d.get_reauth_email_eligible_users() == []   # sent_at cleared too


# --------------------------------------------------------- scheduler skip

class _FakeDB:
    """Minimal db double recording whether the scheduler proceeded past the
    re-auth gate (create_digest_job / get_latest_digest_job are the first calls
    AFTER the gate in each path)."""
    def __init__(self, reauth=True):
        self._reauth = reauth
        self.created_jobs = 0
        self.latest_called = False

    def fetch_household(self, hh_id):
        return {'id': hh_id, 'primary_user_id': 'p1',
                'digest_time': '07:00', 'timezone': 'America/New_York'}

    def is_reauth_required(self, uid):
        return self._reauth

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
    pytest.importorskip('apscheduler')   # scheduler.py imports apscheduler
    from scheduler import MultiUserScheduler
    s = MultiUserScheduler.__new__(MultiUserScheduler)
    s.db = fake
    return s


def test_run_household_skips_when_reauth(monkeypatch):
    pytest.importorskip('apscheduler')
    import billing
    monkeypatch.setattr(billing, 'get_subscription_status',
                        lambda uid: {'status': 'active'})
    fake = _FakeDB(reauth=True)
    _scheduler(fake)._run_household_digest('hh1')
    assert fake.created_jobs == 0    # gate skipped BEFORE job creation


def test_catchup_skips_when_reauth(monkeypatch):
    pytest.importorskip('apscheduler')
    import billing
    monkeypatch.setattr(billing, 'get_subscription_status',
                        lambda uid: {'status': 'active'})
    import digest_safety_gate as _dsg
    monkeypatch.setattr(_dsg, 'digests_paused', lambda: False)
    fake = _FakeDB(reauth=True)
    households = [{'id': 'hh1', 'primary_user_id': 'p1'}]
    _scheduler(fake)._catch_up_missed_household_digests(households)
    assert fake.latest_called is False   # continued BEFORE the latest-job check


# --------------------------------------------------------- resume clears state

def test_resume_clears_columns(db):
    # Simulate what auth.handle_oauth_callback does on a successful re-auth.
    uid = _user(db, 'resume@x.com')
    db.mark_reauth_required(uid)
    db.mark_reauth_email_sent(uid)
    assert db.is_reauth_required(uid) is True
    db.clear_reauth(uid)   # the resume call
    assert db.is_reauth_required(uid) is False
    # a fresh episode can stamp + become email-eligible again
    assert db.mark_reauth_required(uid) is True
    assert uid in [u['id'] for u in db.get_reauth_email_eligible_users()]
