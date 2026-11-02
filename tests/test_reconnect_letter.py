"""A family whose Gmail access died still gets a briefing (2026-11-01).

Alix: "Keep sending the briefing after Gmail dies, with reconnect on top."
Before this the scheduler skipped the household outright, so the family's
first sign of trouble was silence. These tests hold:

  1. The letter is built only from stored rows, through the same filters
     the empty-letter rescue uses, and never when there is nothing saved.
  2. Every guard fails closed to no letter: switch off, stopped, paused,
     never had a letter, inbox still readable.
  3. The pause handler still does everything it did (job skipped_reauth,
     one founder alert, the reconnect email) and the letter ride is
     non-fatal.
  4. The block opens the letter on both surfaces with the family's own
     signed button, and an ordinary letter is byte-identical.
"""
import os
import sys
import uuid
from datetime import date, datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reconnect_letter as rl
from database import Database
from digest_sender import DigestSender


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'reconnect.db'))


def _family(db, email='parent@example.com', *, letters=1, trial=True):
    uid = db.create_user(email, 'g-' + uuid.uuid4().hex[:8], 'Taylor')
    db.update_user(uid, timezone='America/New_York')
    if trial:
        far = (datetime.utcnow() + timedelta(days=200)).isoformat()
        db.update_user(uid, trial_ends_at=far)
    for _ in range(letters):
        db.log_digest(12, 3, '<html>old letter</html>', user_id=uid,
                      subject='DailyNest: old')
    # Yesterday's letter, so today's duplicate guard does not read it as
    # today's.
    with db._connection() as conn:
        conn.execute("UPDATE digest_history SET sent_at = ? WHERE user_id = ?",
                     ((datetime.utcnow() - timedelta(days=1)).isoformat(), uid))
    return uid


def _stop_service(db, uid):
    with db._connection() as conn:
        conn.execute("UPDATE users SET digests_stopped_at = ? WHERE id = ?",
                     (datetime.utcnow().isoformat(), uid))


def _store(db, uid, today):
    soon = (today + timedelta(days=3)).isoformat()
    db.add_pending_event(f'ev-{uuid.uuid4().hex[:6]}', 'Soccer practice',
                         f'{soon}T16:00:00', child_name='Jack',
                         source_email_id='gm-1', user_id=uid,
                         source_subject='Soccer this week',
                         source_sender='coach@club.org')
    db.add_action_item(f'ac-{uuid.uuid4().hex[:6]}', 'Sign the field trip permission form',
                       uid, deadline=(today + timedelta(days=5)).isoformat(),
                       urgency='high', child_name='Jack', source_email_id='gm-2',
                       source_subject='Field trip form')


# ---- eligibility ---------------------------------------------------------

def test_guards_fail_closed_to_no_letter(db, monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    uid = _family(db)
    user = db.get_user(uid)
    assert rl.eligibility(db, user) == 'inbox_readable'
    db.mark_reauth_required(uid)
    user = db.get_user(uid)
    assert rl.eligibility(db, user) == ''
    monkeypatch.setenv(rl.FLAG, '0')
    assert rl.eligibility(db, user) == 'switch_off'
    monkeypatch.delenv(rl.FLAG)
    fresh = _family(db, 'new@example.com', letters=0)
    db.mark_reauth_required(fresh)
    assert rl.eligibility(db, db.get_user(fresh)) == 'never_had_a_letter'
    _stop_service(db, uid)
    assert rl.eligibility(db, db.get_user(uid)) == 'service_stopped'


def test_build_takes_only_saved_rows_and_nothing_when_empty(db, monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    today = date.today()
    uid = _family(db)
    db.mark_reauth_required(uid)
    user = db.get_user(uid)
    assert rl.build(db, user, today.isoformat()) is None
    _store(db, uid, today)
    parsed = rl.build(db, user, today.isoformat())
    titles = [e['title'] for e in parsed['events']]
    tasks = [a['task'] for a in parsed['action_items']]
    assert titles == ['Soccer practice']
    assert tasks and 'permission form' in tasks[0]
    assert all(r.get('_from_store') for r in parsed['events'] + parsed['action_items'])
    assert parsed['_reconnect_letter'] is True


def test_notice_names_the_day_access_ended_and_the_account(db, monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    uid = _family(db)
    db.mark_reauth_required(uid)
    user = db.get_user(uid)
    block = rl.notice(user, 'https://dailynest.io')
    assert block['lead'] == "We can't see your inbox to include new events & to-dos."
    assert block['body'] == 'Reauthorize Gmail access to keep DailyNest emails coming.'
    assert block['lapsed'] == '2026-11-01' or block['lapsed'].startswith('20')
    assert block['url'].startswith('https://dailynest.io/renew-gmail/')
    assert block['account'] == 'parent@example.com'
    user['reauth_required_at'] = None
    assert rl.notice(user)['lapsed'] == ''


# ---- the letter -----------------------------------------------------------

def test_the_block_opens_the_letter_on_both_surfaces(db, monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.setenv('RENEWAL_BANNER', '0')
    today = date.today()
    uid = _family(db)
    db.mark_reauth_required(uid)
    _store(db, uid, today)
    user = db.get_user(uid)
    parsed = rl.build(db, user, today.isoformat())
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    sender._oneshot_path = True
    sender._cached_user_email = 'parent@example.com'
    sender._reconnect_notice = rl.notice(user)
    html = sender._generate_html_v2_one_brain(dict(parsed), 0)
    text = sender._generate_text_one_brain(dict(parsed))
    assert rl.MARKER in html
    assert html.index(rl.MARKER) < html.rindex('Soccer practice')
    assert 'Reauthorize Gmail' in html and '/renew-gmail/' in html
    assert text.index("We can't see your inbox") < text.index('Soccer practice')
    assert 'Reauthorize Gmail: https://dailynest.io/renew-gmail/' in text


def test_an_ordinary_letter_is_byte_identical(db, monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.setenv('RENEWAL_BANNER', '0')
    uid = _family(db)
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    sender._oneshot_path = True
    parsed = {'_one_brain_two_layer': True,
              'events': [{'event_id': 'e1', 'title': 'Soccer practice',
                          'date': date.today().isoformat(), 'child': 'Jack'}],
              'action_items': []}
    html = sender._generate_html_v2_one_brain(dict(parsed), 1)
    assert rl.MARKER not in html
    monkeypatch.setattr(DigestSender, '_one_brain_reconnect_html', lambda self: '')
    monkeypatch.setattr(DigestSender, '_one_brain_reconnect_text', lambda self: [])
    assert sender._generate_html_v2_one_brain(dict(parsed), 1) == html


# ---- the pause handler sends it, non-fatally ------------------------------

def test_pause_handler_mails_the_store_letter_and_keeps_its_old_duties(db, monkeypatch):
    import main
    import email_service
    import digest_sender as ds
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.setenv('RENEWAL_BANNER', '0')
    monkeypatch.delenv('REAUTH_RESCUE_ENABLED', raising=False)
    sends = []
    monkeypatch.setattr(email_service, 'send_email',
                        lambda **kw: sends.append(kw) or {'id': f'r-{len(sends)}'})
    alerts = []
    import founder_notify
    monkeypatch.setattr(founder_notify, '_default_sender',
                        lambda **kw: alerts.append(kw) or {'id': 'f'})
    today = date.today()
    uid = _family(db)
    _store(db, uid, today)
    user = db.get_user(uid)
    jid = db.create_digest_job(uid, trigger_source='scheduled')
    # 2026-11-02: store rows reached the sender with no owner stamped and
    # the account screen refused every reconnect letter. Hand the pause
    # handler rows that name nobody, as a fresh store build does.
    real_build = rl.build

    def bare_build(*args, **kwargs):
        parsed = real_build(*args, **kwargs)
        for key in ('events', 'action_items'):
            for row in parsed.get(key) or []:
                for owner_key in ('user_id', 'account_id', 'owner_id'):
                    row.pop(owner_key, None)
        # The suite's autouse fixture stamps ownership on every send; this
        # test is about the reconnect path doing it itself, so opt out.
        parsed['_ownership_unproven'] = True
        return parsed
    monkeypatch.setattr(rl, 'build', bare_build)
    result = main._handle_reauth_pause(
        db, uid, user, jid, ValueError('Please re-authenticate.'),
        recipient_emails=['parent@example.com', 'coparent@example.com'],
        base_url='https://dailynest.io', trigger_source='scheduled')
    assert result is None
    assert db.get_digest_job(jid)['status'] == 'skipped_reauth'
    assert db.is_reauth_required(uid) is True
    letters = [s for s in sends if 'Reconnect Gmail to keep your DailyNest briefing' in s.get('subject', '')]
    assert len(letters) == 2, [s.get('subject') for s in sends]
    body = letters[0].get('html_body') or letters[0].get('html') or ''
    assert rl.MARKER in body and 'Soccer practice' in body
    # The letter is on the record, so tomorrow's guards see it.
    assert db.count_digest_history(uid) >= 2


def test_pause_handler_is_unharmed_when_the_letter_cannot_be_built(db, monkeypatch):
    import main
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.delenv('REAUTH_RESCUE_ENABLED', raising=False)
    import founder_notify
    monkeypatch.setattr(founder_notify, '_default_sender', lambda **kw: {'id': 'f'})
    monkeypatch.setattr(rl, 'build', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom')))
    uid = _family(db)
    user = db.get_user(uid)
    jid = db.create_digest_job(uid, trigger_source='scheduled')
    assert main._handle_reauth_pause(db, uid, user, jid, ValueError('re-authenticate')) is None
    assert db.get_digest_job(jid)['status'] == 'skipped_reauth'


def test_scheduler_no_longer_skips_a_lapsed_family_unless_switched_off(monkeypatch):
    import inspect
    import scheduler
    src = inspect.getsource(scheduler)
    assert 'reconnect_letter.enabled()' in src
    monkeypatch.setenv(rl.FLAG, '0')
    assert rl.enabled() is False
    monkeypatch.delenv(rl.FLAG)
    assert rl.enabled() is True


# ---- the wording firms up with time (Alix 2026-11-02) ---------------------

def test_the_block_wording_moves_with_the_days_since_the_lapse(db, monkeypatch):
    """The letter never stops; the block on top gets firmer each week.
    The day it names is the lapse day on the record, never a guess."""
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    uid = _family(db)
    db.mark_reauth_required(uid)
    user = db.get_user(uid)
    user['reauth_required_at'] = '2026-11-01T12:00:00'

    first = rl.notice(user, today_iso='2026-11-03')
    assert first['stage'] == 0
    assert first['lead'] == "We can't see your inbox to include new events & to-dos."
    assert first['body'] == 'Reauthorize Gmail access to keep DailyNest emails coming.'

    still_first_week = rl.notice(user, today_iso='2026-11-07')
    assert still_first_week['stage'] == 0

    second = rl.notice(user, today_iso='2026-11-08')
    assert second['stage'] == 1
    assert second['lead'] == "Still can't see your inbox."
    assert second['body'] == ('This briefing only has what we saved before '
                              "Nov 1. Anything new since then isn't in it.")

    third = rl.notice(user, today_iso='2026-11-15')
    assert third['stage'] == 2
    assert third['lead'] == 'This briefing is running on old information.'
    assert third['body'] == ("We haven't been able to read your inbox since "
                             'Nov 1, so new events and to-dos are missing. '
                             'Reauthorize Gmail to get them back.')
    much_later = rl.notice(user, today_iso='2027-01-20')
    assert much_later['stage'] == 2
    for block in (first, second, third, much_later):
        assert block['button'] == 'Reauthorize Gmail'
        assert block['url'].startswith('https://dailynest.io/renew-gmail/')


def test_no_lapse_day_on_the_record_means_the_first_wording_and_no_date(db, monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    uid = _family(db)
    user = db.get_user(uid)
    user['reauth_required_at'] = None
    block = rl.notice(user, today_iso='2027-01-20')
    assert block['stage'] == 0
    assert block['lapsed'] == ''
    assert 'since' not in block['body'] and 'before' not in block['body']


def test_the_later_wordings_render_on_both_surfaces(db, monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret')
    monkeypatch.setenv('RENEWAL_BANNER', '0')
    today = date.today()
    uid = _family(db)
    db.mark_reauth_required(uid)
    _store(db, uid, today)
    user = db.get_user(uid)
    user['reauth_required_at'] = (today - timedelta(days=20)).isoformat()
    parsed = rl.build(db, user, today.isoformat())
    sender = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    sender._oneshot_path = True
    sender._cached_user_email = 'parent@example.com'
    sender._reconnect_notice = rl.notice(user, today_iso=today.isoformat())
    html = sender._generate_html_v2_one_brain(dict(parsed), 0)
    text = sender._generate_text_one_brain(dict(parsed))
    assert 'running on old information' in html
    assert 'running on old information' in text
    assert html.index(rl.MARKER) < html.rindex('Soccer practice')
