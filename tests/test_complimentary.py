"""Complimentary families never pay (Emily Arsenault, 2026-09-10).

A listed address stays on letters and never gets billing / pay-now mail
or the founder stalled-at-billing alert, even if the grandfathered
column is still 0.
"""
from datetime import datetime, timedelta
import pytest

import complimentary
import drip_scheduler
import entitlement
import lifecycle
from database import Database

EMILY = 'emily.arsenault@gmail.com'
STRANGER = 'stranger.parent@example.com'


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'comp.db'))


def _user(db, email, **updates):
    uid = db.create_user(email, 'g-' + email, 'Sam')
    if updates:
        db.update_user(uid, **updates)
    return uid


def _backdate(db, uid, hours=25):
    created = (datetime.now() - timedelta(hours=hours)).strftime(
        '%Y-%m-%d %H:%M:%S')
    with db._connection() as conn:
        conn.execute(
            "UPDATE users SET created_at = ? WHERE id = ?",
            (created, uid),
        )


class TestList:
    def test_emily_is_on_the_list(self):
        assert complimentary.is_complimentary(EMILY)
        assert complimentary.is_complimentary('Emily.Arsenault@gmail.com')
        assert not complimentary.is_complimentary(STRANGER)
        assert not complimentary.is_complimentary('')
        assert not complimentary.is_complimentary(None)

    def test_apply_marks_only_listed_addresses(self):
        emily = complimentary.apply_to_user(
            {'email': EMILY, 'grandfathered': 0})
        assert emily['grandfathered'] == 1
        stranger = complimentary.apply_to_user(
            {'email': STRANGER, 'grandfathered': 0})
        assert stranger['grandfathered'] == 0


class TestReadsAndEligibility:
    def test_get_user_treats_emily_as_free(self, db):
        uid = _user(db, EMILY)
        with db._connection() as conn:
            raw = conn.execute(
                "SELECT grandfathered FROM users WHERE id = ?",
                (uid,)).fetchone()[0]
        assert not raw
        assert db.get_user(uid)['grandfathered'] == 1
        assert db.get_user_by_email(EMILY)['grandfathered'] == 1
        assert db.get_user_by_email_ci('Emily.Arsenault@Gmail.com')['grandfathered'] == 1

    def test_stranger_read_is_unchanged(self, db):
        uid = _user(db, STRANGER)
        assert db.get_user(uid).get('grandfathered') in (0, None)

    def test_abandoned_billing_skips_emily_even_if_column_is_off(self, db):
        emily = _user(db, EMILY, onboarding_complete=1)
        stranger = _user(db, STRANGER, onboarding_complete=1)
        _backdate(db, emily)
        _backdate(db, stranger)
        ids = [u['id'] for u in db.get_abandoned_billing_eligible_users()]
        assert emily not in ids
        assert stranger in ids

    def test_stamp_writes_the_column(self, db):
        uid = _user(db, EMILY)
        with db._connection() as conn:
            complimentary.stamp_sqlite(conn)
            conn.commit()
            raw = conn.execute(
                "SELECT grandfathered FROM users WHERE id = ?",
                (uid,)).fetchone()[0]
        assert raw == 1


class TestLettersKeepGoing:
    def test_expired_trial_emily_is_still_entitled(self, db):
        ended = (datetime.now() - timedelta(days=2)).isoformat()
        uid = _user(db, EMILY)
        db.update_user(uid, trial_ends_at=ended, onboarding_complete=1)
        assert db.is_user_entitled(uid) is True

    def test_expired_trial_stranger_is_not(self, db):
        ended = (datetime.now() - timedelta(days=2)).isoformat()
        uid = _user(db, STRANGER)
        db.update_user(uid, trial_ends_at=ended, onboarding_complete=1)
        assert db.is_user_entitled(uid) is False

    def test_enforcement_does_not_skip_emily(self, db, monkeypatch):
        monkeypatch.setenv('ENTITLEMENT_ENFORCEMENT_ENABLED', '1')
        ended = (datetime.now() - timedelta(days=2)).isoformat()
        uid = _user(db, EMILY)
        db.update_user(uid, trial_ends_at=ended, onboarding_complete=1)
        assert entitlement.should_skip_send(db, uid) is False


class TestNoBillingMail:
    def test_processor_does_not_mail_or_alert(self, db, monkeypatch):
        monkeypatch.delenv('CARD_FREE_TRIAL_ENABLED', raising=False)
        monkeypatch.delenv('RESCUE_EMAIL_TIME_GATE_ENABLED', raising=False)
        uid = _user(db, EMILY, onboarding_complete=1,
                    timezone='America/New_York')
        _backdate(db, uid)
        db.upsert_user_tokens(uid, 'at', 'rt')
        sent = []
        alerts = []
        monkeypatch.setattr(
            drip_scheduler, '_alert_founder_about_stuck_signup',
            lambda user, kind, **kwargs: alerts.append((user.get('email'), kind)))
        import email_service
        monkeypatch.setattr(
            email_service, 'send_abandoned_billing_email',
            lambda to_email, user_name: sent.append(to_email))
        now = datetime(2026, 8, 3, 14, 0)  # 10am ET
        import pytz
        drip_scheduler.process_abandoned_billing_emails(
            db=db, now_utc=pytz.utc.localize(now))
        assert sent == []
        assert alerts == []
        assert db.get_user(uid).get('abandoned_billing_email_sent_at') is None

    def test_founder_alert_itself_refuses_emily(self, monkeypatch):
        sent = []
        monkeypatch.setattr(
            'email_service.send_email',
            lambda **kw: sent.append(kw.get('subject')))
        drip_scheduler._alert_founder_about_stuck_signup(
            {'email': EMILY, 'display_name': 'Emily', 'created_at': 'x'},
            kind='abandoned_billing')
        assert sent == []

    def test_lifecycle_treats_emily_as_grandfathered(self):
        assert lifecycle._grandfathered({'email': EMILY, 'grandfathered': 0})
        assert not lifecycle._grandfathered(
            {'email': STRANGER, 'grandfathered': 0})
