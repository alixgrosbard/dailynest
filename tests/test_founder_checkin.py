"""Alix's check-in note. One letter, after seven briefings.

Founder 2026-08-30: "merge them and send one at the later date. warm the
note up a little." The digest-1 and digest-5 notes became one.
Must not pile onto CRM Email 2.
"""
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


def test_the_note_waits_for_seven_briefings(db, monkeypatch):
    """Six briefings is not enough; the seventh still owes the +2h wait."""
    monkeypatch.setenv('FOUNDER_CHECKIN_ENABLED', '1')
    monkeypatch.delenv('ONESHOT_DIGEST_ENABLED', raising=False)
    user = _user(db, email='new.mom@example.com', onboarding_complete=1,
                 onboarding_completed_at='2026-08-15T10:00:00')
    base = datetime(2026, 8, 15, 11, 0, 0)
    rec = Recorder()

    _tick_days(db, user, base, 6)
    lifecycle.process_founder_checkin(
        db, now=base + timedelta(days=6), sender=rec)
    assert rec.calls == [], 'six briefings is too early'

    _tick_days(db, user, base + timedelta(days=6), 1)
    lifecycle.process_founder_checkin(
        db, now=base + timedelta(days=6, hours=1), sender=rec)
    assert rec.calls == [], 'seventh briefing still owes the +2h wait'
    lifecycle.process_founder_checkin(
        db, now=base + timedelta(days=6, hours=2), sender=rec)
    assert rec.subjects == ['Checking in from Alix']


def test_it_is_one_note_not_two(db, monkeypatch):
    """The two notes were merged. Seven more briefings must not produce a
    second letter."""
    monkeypatch.setenv('FOUNDER_CHECKIN_ENABLED', '1')
    user = _user(db, email='new.mom@example.com', onboarding_complete=1,
                 onboarding_completed_at='2026-08-15T10:00:00')
    base = datetime(2026, 8, 15, 11, 0, 0)
    _tick_days(db, user, base, 14)
    rec = Recorder()
    for day in range(7, 15):
        lifecycle.process_founder_checkin(
            db, now=base + timedelta(days=day, hours=2), sender=rec)
    assert rec.subjects == ['Checking in from Alix']


def test_a_customer_mid_flight_on_the_old_notes_is_left_alone(db, monkeypatch):
    """Anyone who already had either old note has heard from Alix. The
    merged note is not a second helping for them."""
    monkeypatch.setenv('FOUNDER_CHECKIN_ENABLED', '1')
    base = datetime(2026, 8, 15, 11, 0, 0)
    for legacy in lifecycle.LEGACY_CHECKIN_STEPS:
        user = _user(db, email=f'{legacy}@example.com', onboarding_complete=1,
                     onboarding_completed_at='2026-08-15T10:00:00')
        lifecycle.record_send(
            db, user, lifecycle.FOUNDER_CHECKIN_CAMPAIGN, legacy,
            episode_id=lifecycle.FOUNDER_CHECKIN_EPISODE,
            trigger='legacy', send_status='sent', eligibility='eligible',
            created_at=base.isoformat())
        _tick_days(db, user, base, 7)
    rec = Recorder()
    lifecycle.process_founder_checkin(
        db, now=base + timedelta(days=6, hours=2), sender=rec)
    assert rec.calls == []


def test_the_warmed_up_copy(db, monkeypatch):
    monkeypatch.setenv('FOUNDER_CHECKIN_ENABLED', '1')
    monkeypatch.delenv('ONESHOT_DIGEST_ENABLED', raising=False)
    user = _user(db, email='new.mom@example.com', name='Sarah Klein',
                 onboarding_complete=1,
                 onboarding_completed_at='2026-08-15T10:00:00')
    base = datetime(2026, 8, 15, 11, 0, 0)
    _tick_days(db, user, base, 7)
    rec = Recorder()
    lifecycle.process_founder_checkin(
        db, now=base + timedelta(days=6, hours=2), sender=rec)
    assert rec.subjects == ['Checking in from Alix']
    html = rec.calls[0]['html_body']
    assert 'Hi Sarah,' in html, 'greeted by name'
    assert ("It's Alix, the founder of DailyNest. You've had a few briefings "
            "now, so I wanted to say hello and see how it's going.") in html
    assert ("If a name is wrong, a date is off, or something just doesn't "
            "look right, hit reply. It comes straight to me and we'll fix "
            "it.") in html
    assert "Thanks for giving it a try. I'm really glad you're here." in html
    # Standing rules: never claim Alix read anything, and no em dashes.
    assert 'I read' not in html
    assert 'I looked' not in html
    assert '—' not in html
    assert '—' not in rec.calls[0]['text_body']
    assert rec.calls[0]['from_name'] == 'Alix at DailyNest'
    rec2 = Recorder()
    lifecycle.process_founder_checkin(
        db, now=base + timedelta(days=6, hours=3), sender=rec2)
    assert rec2.calls == []


def test_a_nameless_customer_gets_hi_there(db):
    built = lifecycle.build_founder_checkin_email('')
    assert built['text_body'].startswith('Hi there,')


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


def test_email2_no_longer_waits_a_day(db, monkeypatch):
    """The buttons email used to wait an extra 24h so it never shared a
    morning with the Alix note in this same +2h slot. The note moved to the
    seventh briefing, so it goes back to its designed +2h."""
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
