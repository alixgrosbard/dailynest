"""Alix digest-1 / digest-5 check-in. Must not pile onto CRM Email 2."""
from datetime import datetime, timedelta

import pytest

from database import Database
import lifecycle
import web_server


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
    return Database(db_path=str(tmp_path / 'checkin.db'))


def _user(db, email='mom@example.com', name='Sarah Klein', **updates):
    uid = db.create_user(email, f'g-{email}', name)
    if updates:
        db.update_user(uid, **updates)
    return db.get_user(uid)


def test_flag_defaults_off(monkeypatch):
    monkeypatch.delenv('FOUNDER_CHECKIN_ENABLED', raising=False)
    assert lifecycle.founder_checkin_enabled() is False


def test_flag_registered():
    names = [n for n, _k, _c in web_server._KNOWN_FLAGS]
    assert 'FOUNDER_CHECKIN_ENABLED' in names
    src = open(web_server.__file__).read()
    assert "('FOUNDER_CHECKIN_ENABLED', 'bool', None)" in src


def test_old_customers_are_not_a_catchup(db, monkeypatch):
    monkeypatch.delenv('FOUNDER_CHECKIN_ENABLED', raising=False)
    monkeypatch.delenv('ONESHOT_DIGEST_ENABLED', raising=False)
    user = _user(db, onboarding_complete=1)
    for _ in range(8):
        db.log_digest(0, 0, 'hi', user_id=user['id'])
    rec = Recorder()
    assert lifecycle.note_founder_checkin_digest(db, user) == 'skipped'
    out = lifecycle.process_founder_checkin(db, sender=rec)
    assert rec.calls == []
    assert out == {}


def test_live_allowlist_friends_do_not_get_checkin(db, monkeypatch):
    """2.0 friends have been members for months. The 'trying it out'
    note is for new users only (founder 2026-08-15). A leftover digest
    tick from before this fix must not send the letter either."""
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    monkeypatch.delenv('FOUNDER_CHECKIN_ENABLED', raising=False)
    now = datetime(2026, 8, 15, 11, 0, 0)
    rec = Recorder()
    for email in ('alixgrosbard@gmail.com', 'jpkafenbaum@gmail.com',
                  'beckykatzdavis@gmail.com'):
        user = _user(db, email=email)
        assert lifecycle.founder_checkin_applies(user) is False
        assert lifecycle.note_founder_checkin_digest(db, user, now=now) == 'skipped'
        lifecycle.record_send(
            db, user, lifecycle.FOUNDER_CHECKIN_CAMPAIGN, 'digest_day',
            episode_id='2026-08-15', trigger='digest_sent',
            send_status='sent', eligibility='tick',
            created_at=now.isoformat())
    lifecycle.process_founder_checkin(
        db, now=now + timedelta(hours=3), sender=rec)
    assert rec.calls == []


def _tick_days(db, user, base, n):
    """n briefings on n consecutive local days."""
    for i in range(n):
        assert lifecycle.note_founder_checkin_digest(
            db, user, now=base + timedelta(days=i)) == 'ticked'


def test_first_note_waits_for_three_briefings(db, monkeypatch):
    """Founder 2026-08-30: "make sure it's after I get a couple." One
    briefing is not a couple, and two hours after it is not either."""
    monkeypatch.setenv('FOUNDER_CHECKIN_ENABLED', '1')
    monkeypatch.delenv('ONESHOT_DIGEST_ENABLED', raising=False)
    user = _user(db, email='new.mom@example.com', onboarding_complete=1,
                 onboarding_completed_at='2026-08-15T10:00:00')
    base = datetime(2026, 8, 15, 11, 0, 0)

    _tick_days(db, user, base, 1)
    rec = Recorder()
    lifecycle.process_founder_checkin(
        db, now=base + timedelta(days=1), sender=rec)
    assert rec.calls == []

    _tick_days(db, user, base + timedelta(days=1), 1)
    lifecycle.process_founder_checkin(
        db, now=base + timedelta(days=2), sender=rec)
    assert rec.calls == [], 'two briefings is not a couple yet'

    _tick_days(db, user, base + timedelta(days=2), 1)
    lifecycle.process_founder_checkin(
        db, now=base + timedelta(days=2, hours=1), sender=rec)
    assert rec.calls == [], 'third briefing still owes the +2h wait'
    lifecycle.process_founder_checkin(
        db, now=base + timedelta(days=2, hours=2), sender=rec)
    assert rec.subjects == ['A note from Alix at DailyNest']


def test_new_user_digest_1_waits_two_hours(db, monkeypatch):
    monkeypatch.setenv('FOUNDER_CHECKIN_ENABLED', '1')
    monkeypatch.delenv('ONESHOT_DIGEST_ENABLED', raising=False)
    user = _user(db, email='new.mom@example.com', onboarding_complete=1,
                 onboarding_completed_at='2026-08-15T10:00:00')
    now = datetime(2026, 8, 15, 11, 0, 0)
    assert lifecycle.note_founder_checkin_digest(db, user, now=now) == 'ticked'
    assert lifecycle.note_founder_checkin_digest(db, user, now=now) == 'duplicate'
    _tick_days(db, user, now + timedelta(days=1), 2)
    third = now + timedelta(days=2)
    rec = Recorder()
    lifecycle.process_founder_checkin(db, now=third + timedelta(hours=1), sender=rec)
    assert rec.calls == []
    lifecycle.process_founder_checkin(db, now=third + timedelta(hours=2), sender=rec)
    assert rec.subjects == ['A note from Alix at DailyNest']
    html = rec.calls[0]['html_body']
    assert "Hey, it's Alix, founder of DailyNest. I wanted to check in." in html
    assert "If a name is wrong or something doesn't look right, reply here and we'll fix it." in html
    assert 'Thanks for trying it out.' in html
    assert 'I read' not in html
    assert 'I looked' not in html
    assert rec.calls[0]['from_name'] == 'Alix at DailyNest'
    rec2 = Recorder()
    lifecycle.process_founder_checkin(db, now=third + timedelta(hours=3), sender=rec2)
    assert rec2.calls == []


def test_second_note_after_seven_briefings(db, monkeypatch):
    """The gap between the two notes is unchanged (was 1 -> 5, now 3 -> 7),
    so they never land two days apart."""
    monkeypatch.setenv('FOUNDER_CHECKIN_ENABLED', '1')
    user = _user(db, email='new.mom@example.com', onboarding_complete=1,
                 onboarding_completed_at='2026-08-15T10:00:00')
    rec = Recorder()
    base = datetime(2026, 8, 15, 11, 0, 0)
    _tick_days(db, user, base, 7)
    lifecycle.process_founder_checkin(
        db, now=base + timedelta(days=2, hours=2), sender=rec)
    assert rec.subjects == ['A note from Alix at DailyNest']
    rec5 = Recorder()
    lifecycle.process_founder_checkin(
        db, now=base + timedelta(days=5, hours=2), sender=rec5)
    assert rec5.calls == [], 'six briefings is too early for the second note'
    lifecycle.process_founder_checkin(
        db, now=base + timedelta(days=6, hours=2), sender=rec5)
    assert rec5.subjects == ['Checking in from Alix']
    html = rec5.calls[0]['html_body']
    assert 'Quick check-in. Anything look off this week?' in html
    assert "Let me know and we'll fix it." in html
    assert 'I read' not in html


def test_widen_flag_needs_onboarding_stamp(db, monkeypatch):
    monkeypatch.setenv('FOUNDER_CHECKIN_ENABLED', '1')
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    old = _user(db, onboarding_complete=1)
    assert lifecycle.founder_checkin_applies(old) is False
    friend = _user(db, email='alixgrosbard@gmail.com', onboarding_complete=1)
    assert lifecycle.founder_checkin_applies(friend) is False
    new = _user(db, email='new@example.com', onboarding_complete=1,
                onboarding_completed_at='2026-08-15T10:00:00')
    new = db.get_user(new['id'])
    assert lifecycle.founder_checkin_applies(new) is True


def test_email2_waits_a_day_when_checkin_applies(db, monkeypatch):
    monkeypatch.setenv('CRM_ONBOARDING_LIFECYCLE_ENABLED', '1')
    monkeypatch.setenv('FOUNDER_CHECKIN_ENABLED', '1')
    rec = Recorder()
    now = datetime(2026, 8, 13, 15, 0, 0)
    user = _user(db)
    db.update_user(user['id'], onboarding_complete=1,
                   onboarding_completed_at=(now - timedelta(hours=3)).isoformat())
    user = db.get_user(user['id'])
    db.log_digest(0, 0, 'hi', user_id=user['id'])
    with db._connection() as conn:
        conn.execute(
            "UPDATE digest_history SET sent_at = ? WHERE user_id = ?",
            ((now - timedelta(hours=3)).isoformat(), user['id']))
        conn.commit()
    lifecycle.process_onboarding_tips(db, now=now, sender=rec)
    assert rec.calls == []
    lifecycle.process_onboarding_tips(
        db, now=now + timedelta(hours=24), sender=rec)
    assert rec.subjects == [
        'A few things you can do with your DailyNest briefing']


def test_unsubscribed_is_skipped(db, monkeypatch):
    monkeypatch.setenv('FOUNDER_CHECKIN_ENABLED', '1')
    user = _user(db, email='new.mom@example.com', onboarding_complete=1,
                 onboarding_completed_at='2026-08-15T10:00:00')
    with db._connection() as conn:
        conn.execute(
            "UPDATE users SET email_unsubscribed_at = ? WHERE id = ?",
            ('2026-08-15T00:00:00', user['id']))
        conn.commit()
    user = db.get_user(user['id'])
    assert lifecycle.note_founder_checkin_digest(db, user) == 'skipped'
