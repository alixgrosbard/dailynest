"""CRM onboarding lifecycle (Emails 1–6, 10–12).

Default OFF. When ON: welcome at onboarding complete, first-briefing +2h,
texting/household/checkup on day 4/9/16, incomplete-signup 10–12 at 2h.
Catch-up Email 6 dry-runs unless CRM_CATCHUP_EMAIL_ENABLED is also on.
Does not unpause nurture. Replaces the 24h incomplete-onboarding rescue.
"""
from datetime import datetime, timedelta
from unittest import mock

import pytest

from database import Database
import drip_scheduler
import lifecycle
import web_server


ON_FLAG = 'CRM_ONBOARDING_LIFECYCLE_ENABLED'
CATCH_FLAG = 'CRM_CATCHUP_EMAIL_ENABLED'


class Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return {'id': f're_{len(self.calls)}'}

    @property
    def subjects(self):
        return [c['subject'] for c in self.calls]


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'onboard.db'))


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv(ON_FLAG, '1')
    monkeypatch.setenv('CRM_EMAILS_PAUSED', '1')
    monkeypatch.delenv(CATCH_FLAG, raising=False)


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.delenv(ON_FLAG, raising=False)
    monkeypatch.delenv(CATCH_FLAG, raising=False)


def _user(db, email='mom@example.com', name='Sarah Klein', **updates):
    uid = db.create_user(email, f'g-{email}', name)
    if updates:
        db.update_user(uid, **updates)
    return db.get_user(uid)


def _age(db, user, created=None, onboarded=None):
    if created is not None:
        with db._connection() as conn:
            conn.execute(
                "UPDATE users SET created_at = ? WHERE id = ?",
                (created.isoformat(), user['id']))
            conn.commit()
    if onboarded is not None:
        db.update_user(user['id'], onboarding_complete=1,
                       onboarding_completed_at=onboarded.isoformat())
    return db.get_user(user['id'])


# ---------------------------------------------------------------------------
# Flag
# ---------------------------------------------------------------------------

def test_flag_defaults_off(flag_off):
    assert lifecycle.onboarding_lifecycle_enabled() is False
    assert lifecycle.catchup_email_enabled() is False


def test_flag_on(flag_on):
    assert lifecycle.onboarding_lifecycle_enabled() is True


def test_flags_registered():
    names = [n for n, _k, _c in web_server._KNOWN_FLAGS]
    assert ON_FLAG in names
    assert CATCH_FLAG in names
    catch = [r for r in web_server._KNOWN_FLAGS if r[0] == CATCH_FLAG][0]
    assert catch[2] == ON_FLAG


def test_flag_off_sends_nothing(db, flag_off):
    rec = Recorder()
    _user(db, onboarding_complete=1)
    out = lifecycle.process_onboarding_lifecycle(db, sender=rec)
    assert out.get('skipped_disabled') is True
    assert rec.calls == []


# ---------------------------------------------------------------------------
# Email 1
# ---------------------------------------------------------------------------

def test_welcome_sends_once(db, flag_on):
    rec = Recorder()
    user = _user(db, onboarding_complete=1)
    assert lifecycle.maybe_send_welcome(db, user, sender=rec) == 'sent'
    assert rec.subjects == ["Welcome to DailyNest"]
    user = db.get_user(user['id'])
    assert user.get('onboarding_completed_at')
    assert lifecycle.maybe_send_welcome(db, user, sender=rec) == 'duplicate'
    assert len(rec.calls) == 1


def test_welcome_skips_when_disconnected(db, flag_on):
    rec = Recorder()
    user = _user(db, onboarding_complete=1)
    db.mark_reauth_required(user['id'])
    user = db.get_user(user['id'])
    assert lifecycle.maybe_send_welcome(db, user, sender=rec) == 'suppressed_disconnected'
    assert rec.calls == []
def test_texting_suppressed_if_already_used(db, flag_on):
    rec = Recorder()
    now = datetime(2026, 8, 13, 15, 0, 0)
    user = _age(db, _user(db), onboarded=now - timedelta(days=5))
    db.update_user(user['id'], sms_opted_in_at=now.isoformat())
    lifecycle.process_onboarding_tips(db, now=now, sender=rec)
    assert 'The stuff that never makes it to Gmail' not in rec.subjects


def test_household_suppressed_if_recipient_added(db, flag_on):
    rec = Recorder()
    now = datetime(2026, 8, 13, 15, 0, 0)
    user = _age(db, _user(db), onboarded=now - timedelta(days=10))
    db.add_recipient(user['id'], 'dad@example.com', 'Dad', 'partner')
    lifecycle.process_onboarding_tips(db, now=now, sender=rec)
    assert 'Share the load' not in rec.subjects
def test_old_customers_do_not_get_tips_without_stamp(db, flag_on):
    rec = Recorder()
    now = datetime(2026, 8, 13, 15, 0, 0)
    user = _user(db, onboarding_complete=1)
    db.log_digest(0, 0, 'hi', user_id=user['id'])
    lifecycle.process_onboarding_tips(db, now=now, sender=rec)
    assert rec.calls == []


# ---------------------------------------------------------------------------
# Catch-up 6
# ---------------------------------------------------------------------------

def test_catchup_dry_run_does_not_send(db, flag_on):
    rec = Recorder()
    user = _user(db, onboarding_complete=1)
    db.log_digest(0, 0, 'hi', user_id=user['id'])
    out = lifecycle.process_catchup(db, sender=rec)
    assert out['dry_run'] == 1
    assert rec.calls == []
    assert user['email'] in out['would_send']


def test_catchup_execute_sends_once(db, flag_on, monkeypatch):
    monkeypatch.setenv(CATCH_FLAG, '1')
    rec = Recorder()
    user = _user(db, onboarding_complete=1)
    db.log_digest(0, 0, 'hi', user_id=user['id'])
    # Thursday 10:00 America/New_York
    now = datetime(2026, 8, 13, 14, 0, 0)
    out = lifecycle.process_catchup(db, now=now, sender=rec)
    assert rec.subjects == ['A few DailyNest things you may have missed']
    assert out.get('sent') == 1
    html = rec.calls[0]['html_body']
    headers = rec.calls[0]['extra_headers']
    assert f"/unsubscribe?u={user['id']}&amp;t=" in html
    assert 'Unsubscribe</a>' in html
    assert f"/unsubscribe?u={user['id']}&t=" in headers['List-Unsubscribe']
    assert headers['List-Unsubscribe-Post'] == 'List-Unsubscribe=One-Click'
    from email_service import verify_unsubscribe_token
    tok = html.split('&amp;t=')[1].split('"')[0]
    assert verify_unsubscribe_token(user['id'], tok) is True
    lifecycle.process_catchup(db, now=now, sender=rec)
    assert len(rec.calls) == 1


def test_catchup_headlines_are_bold_and_cta_names_dashboard():
    built = lifecycle.build_catchup_email('Alix')
    html = built['html_body']
    assert '<strong>Your briefing is yours to control.</strong>' in html
    assert '<strong>You can text DailyNest too.</strong>' in html
    assert '<strong>You can share the load.</strong>' in html
    assert 'Open my Dashboard' in html
    assert 'https://dailynest.io/dashboard' in html
    assert 'Open my Dashboard' in built['text_body']


def test_vague_dailynest_ctas_now_name_dashboard():
    for builder in (
        lifecycle.build_welcome_email,
        lifecycle.build_checkup_email,
    ):
        built = builder('Alix')
        assert 'Open my Dashboard' in built['html_body']
        assert 'Open my Dashboard' in built['text_body']
        assert 'https://dailynest.io/dashboard' in built['html_body']
        assert 'View my DailyNest' not in built['html_body']
        assert 'Check my DailyNest' not in built['html_body']


def test_catchup_waits_for_10_or_11_local(db, flag_on, monkeypatch):
    monkeypatch.setenv(CATCH_FLAG, '1')
    rec = Recorder()
    user = _user(db, onboarding_complete=1)
    db.log_digest(0, 0, 'hi', user_id=user['id'])
    # Thursday 9:00 ET
    lifecycle.process_catchup(db, now=datetime(2026, 8, 13, 13, 0, 0), sender=rec)
    assert rec.calls == []
    # Thursday 11:00 ET
    lifecycle.process_catchup(db, now=datetime(2026, 8, 13, 15, 0, 0), sender=rec)
    assert rec.subjects == ['A few DailyNest things you may have missed']


def test_catchup_skips_weekend(db, flag_on, monkeypatch):
    monkeypatch.setenv(CATCH_FLAG, '1')
    rec = Recorder()
    user = _user(db, onboarding_complete=1)
    db.log_digest(0, 0, 'hi', user_id=user['id'])
    # Saturday 10:00 ET
    lifecycle.process_catchup(db, now=datetime(2026, 8, 15, 14, 0, 0), sender=rec)
    assert rec.calls == []


def test_catchup_skips_unsubscribed(db, flag_on, monkeypatch):
    monkeypatch.setenv(CATCH_FLAG, '1')
    rec = Recorder()
    user = _user(db, onboarding_complete=1)
    db.log_digest(0, 0, 'hi', user_id=user['id'])
    db.mark_user_unsubscribed(user['id'])
    out = lifecycle.process_catchup(
        db, now=datetime(2026, 8, 13, 14, 0, 0), sender=rec)
    assert rec.calls == []
    assert user['email'] not in (out.get('would_send') or [])


def test_catchup_skips_new_welcome_recipients(db, flag_on, monkeypatch):
    monkeypatch.setenv(CATCH_FLAG, '1')
    rec = Recorder()
    user = _user(db, onboarding_complete=1)
    lifecycle.maybe_send_welcome(db, user, sender=rec)
    db.log_digest(0, 0, 'hi', user_id=user['id'])
    rec.calls.clear()
    out = lifecycle.process_catchup(db, sender=rec)
    assert rec.calls == []
    assert out.get('sent') is None or out.get('sent', 0) == 0


# ---------------------------------------------------------------------------
# Emails 10–12
# ---------------------------------------------------------------------------

def test_email_10_after_two_hours_without_gmail(db, flag_on):
    rec = Recorder()
    now = datetime(2026, 8, 13, 15, 0, 0)
    uid = db.create_user('mom@example.com', 'pending:mom@example.com', 'Sarah Klein')
    user = db.get_user(uid)
    _age(db, db.get_user(user['id']), created=now - timedelta(hours=3))
    lifecycle.process_incomplete_signup(db, now=now, sender=rec)
    assert rec.subjects == ['Finish setting up DailyNest']


def test_email_11_after_twelve_hours(db, flag_on):
    rec = Recorder()
    now = datetime(2026, 8, 13, 14, 0, 0)  # 10:00 America/New_York
    uid = db.create_user('mom@example.com', 'pending:mom@example.com', 'Sarah Klein')
    user = db.get_user(uid)
    user = _age(db, db.get_user(user['id']), created=now - timedelta(hours=20))
    lifecycle.process_incomplete_signup(db, now=now, sender=rec)
    assert rec.subjects == ['Finish setting up DailyNest']
    lifecycle.process_incomplete_signup(
        db, now=now + timedelta(days=1), sender=rec)
    assert rec.subjects[-1] == 'Still want to try DailyNest?'
    lifecycle.process_incomplete_signup(
        db, now=now + timedelta(days=2), sender=rec)
    assert rec.subjects.count('Still want to try DailyNest?') == 1


def test_non_gmail_waitlist_never_gets_signup_reminders(db, flag_on):
    rec = Recorder()
    now = datetime(2026, 9, 23, 14, 0, 0)
    email = 'outlook-parent@example.com'
    uid = db.create_user(email, f'pending:{email}', 'Jess')
    _age(db, db.get_user(uid), created=now - timedelta(days=7))
    db.add_to_waitlist(email, source='provider_notify')

    result = lifecycle.process_incomplete_signup(db, now=now, sender=rec)

    assert result == {}
    assert rec.calls == []
    assert db.get_lifecycle_send(
        uid, 'signup', 'signup_10', lifecycle.SIGNUP_EPISODE) is None


def test_email_12_needs_gmail_and_unfinished_onboarding(db, flag_on):
    rec = Recorder()
    now = datetime(2026, 8, 13, 15, 0, 0)
    user = _age(db, _user(db), created=now - timedelta(hours=3))
    db.upsert_user_tokens(user['id'], 'access', 'refresh')
    lifecycle.process_incomplete_signup(db, now=now, sender=rec)
    assert rec.subjects == ["You're almost done setting up DailyNest"]


def test_email_12_does_not_fire_without_gmail(db, flag_on):
    rec = Recorder()
    now = datetime(2026, 8, 13, 15, 0, 0)
    _age(db, _user(db), created=now - timedelta(hours=3))
    lifecycle.process_incomplete_signup(db, now=now, sender=rec)
    assert "You're almost done setting up DailyNest" not in rec.subjects


@pytest.mark.parametrize('state', [
    {'reauth_required_at': '2026-09-13 19:00:00'},
    {'onboarding_complete': 1,
     'onboarding_completed_at': '2026-08-31 12:00:00'},
])
def test_missing_tokens_do_not_restart_setup_for_prior_customers(
        db, flag_on, state):
    """Deleting or healing a prior connection must not turn it into signup."""
    rec = Recorder()
    now = datetime(2026, 9, 14, 14, 0, 0)  # 10:00 America/New_York
    user = _age(db, _user(db, email='prior@example.com'),
                created=now - timedelta(days=14))
    db.update_user(user['id'], **state)

    lifecycle.process_incomplete_signup(db, now=now, sender=rec)

    assert rec.calls == []


def test_prior_digest_is_positive_evidence_against_never_connected(
        db, flag_on):
    rec = Recorder()
    now = datetime(2026, 9, 14, 14, 0, 0)
    uid = db.create_user('served@example.com', 'pending:served@example.com',
                         'Served')
    user = _age(db, db.get_user(uid), created=now - timedelta(days=14))
    db.log_digest(0, 0, 'served', user_id=user['id'])

    lifecycle.process_incomplete_signup(db, now=now, sender=rec)

    assert rec.calls == []


def test_history_read_failure_does_not_guess_never_connected(
        db, flag_on, monkeypatch):
    rec = Recorder()
    now = datetime(2026, 9, 14, 14, 0, 0)
    uid = db.create_user('unknown@example.com', 'pending:unknown@example.com',
                         'Unknown')
    user = _age(db, db.get_user(uid), created=now - timedelta(days=14))
    monkeypatch.setattr(db, 'get_user_digest_history',
                        lambda *args, **kwargs: (_ for _ in ()).throw(
                            RuntimeError('history unavailable')))

    lifecycle.process_incomplete_signup(db, now=now, sender=rec)

    assert rec.calls == []


def test_email_first_signup_can_finish_setup_before_connecting_gmail(
        db, flag_on):
    rec = Recorder()
    now = datetime(2026, 9, 14, 14, 0, 0)
    uid = db.create_user('pending@example.com', 'pending:pending@example.com',
                         'Pat')
    db.update_user(uid, onboarding_complete=1,
                   onboarding_completed_at='2026-09-14 07:00:00')
    user = _age(db, db.get_user(uid), created=now - timedelta(hours=3))

    lifecycle.process_incomplete_signup(db, now=now, sender=rec)

    assert rec.subjects == ['Finish setting up DailyNest']


def test_old_incomplete_rescue_skipped_when_flag_on(db, flag_on):
    rec = Recorder()
    with mock.patch('email_service.send_incomplete_onboarding_email', rec):
        drip_scheduler.process_incomplete_onboarding_emails(db)
    assert rec.calls == []


def test_old_incomplete_rescue_still_runs_when_flag_off(db, flag_off, monkeypatch):
    monkeypatch.setattr(drip_scheduler, '_rescue_email_time_gate_enabled',
                        lambda: False)
    user = _user(db)
    with db._connection() as conn:
        conn.execute(
            "UPDATE users SET created_at = ? WHERE id = ?",
            ((datetime.utcnow() - timedelta(hours=30)
              ).strftime('%Y-%m-%d %H:%M:%S'), user['id']))
        conn.commit()
    user = db.get_user(user['id'])
    rec = mock.Mock()
    with mock.patch('email_service.send_incomplete_onboarding_email', rec):
        drip_scheduler.process_incomplete_onboarding_emails(
            db, now_utc=datetime(2026, 8, 13, 14, 0, 0))
    rec.assert_called_once()
    assert rec.call_args.kwargs['to_email'] == user['email']


# ---------------------------------------------------------------------------
# Emails 3 and 4 wait for 10-11:59 in HER timezone (Alix, 2026-09-06).
# The gate existed and was never called; Patricia Ryfa got "Share the
# load" at 9:26pm ET on 2026-09-08. Never again.
# ---------------------------------------------------------------------------

def test_tips_never_fire_at_9pm_local(db, flag_on):
    rec = Recorder()
    # 01:26 UTC = 9:26pm ET, the exact minute it happened.
    now = datetime(2026, 9, 9, 1, 26, 0)
    user = _age(db, _user(db, timezone='America/New_York'),
                onboarded=now - timedelta(days=10))
    lifecycle.process_onboarding_tips(db, now=now, sender=rec)
    assert rec.calls == [], rec.subjects


def test_tips_fire_in_her_morning_and_only_then(db, flag_on):
    rec = Recorder()
    user = _age(db, _user(db, timezone='America/Los_Angeles'),
                onboarded=datetime(2026, 8, 29, 12, 0, 0))
    # 15:00 UTC = 8am Pacific: too early for her, even though it is 11am ET.
    lifecycle.process_onboarding_tips(db, now=datetime(2026, 9, 9, 15, 0, 0), sender=rec)
    assert rec.calls == []
    # 17:30 UTC = 10:30am Pacific: now.
    lifecycle.process_onboarding_tips(db, now=datetime(2026, 9, 9, 17, 30, 0), sender=rec)
    assert 'Share the load' in rec.subjects
