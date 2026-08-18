"""Post-payment signup confirmation email (2026-07-31).

The founder paid, landed on the dashboard, and got nothing back. The only
welcome we had was drip 1, scheduled two hours AFTER the first digest, so the
sequence read pay, silence, digest, welcome.

What's pinned here:
  - the digest-time line is computed from HER schedule in HER timezone, and
    says "today" only when it really is today;
  - the send happens once, ever, even under a refresh;
  - flag off is a total no-op that doesn't burn the claim;
  - it does NOT honor CRM_EMAILS_PAUSED (transactional, deliberate);
  - no em dash reaches the copy (house rule).
"""
import os
import sys
from datetime import datetime

import pytest
import pytz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from email_service import (build_signup_confirmation_email,  # noqa: E402
                           next_digest_phrase,
                           signup_confirmation_enabled)


def _et(y, mo, d, h, mi=0):
    """A naive-UTC `now` corresponding to the given wall clock in New York,
    which is what the server actually hands us (datetime.utcnow())."""
    tz = pytz.timezone('America/New_York')
    return tz.localize(datetime(y, mo, d, h, mi)).astimezone(pytz.utc) \
             .replace(tzinfo=None)


# ============ next_digest_phrase: the day is the part we can get wrong ======

def test_evening_signup_says_tomorrow():
    # Thursday 9 PM ET, digest at 7 AM daily.
    out = next_digest_phrase('07:00', 'daily', 'everyday', 'America/New_York',
                             now=_et(2026, 7, 30, 21))
    assert out['when'] == 'tomorrow at 7 AM'
    assert out['cadence'] == 'every day'


def test_predawn_signup_says_today_not_tomorrow():
    # 3 AM ET: her 7 AM digest is four hours away, TODAY. Saying "tomorrow"
    # here would be a 24-hour lie on the one fact the email exists to state.
    out = next_digest_phrase('07:00', 'daily', 'everyday', 'America/New_York',
                             now=_et(2026, 7, 30, 3))
    assert out['when'] == 'today at 7 AM'


def test_late_pacific_signup_is_tomorrow_in_her_timezone_not_utc():
    # 9 PM Pacific on Jul 30 is 4 AM UTC on Jul 31. Computing in UTC would
    # answer "today at 7 AM" and be a day off for every West Coast customer.
    tz = pytz.timezone('America/Los_Angeles')
    now_utc = tz.localize(datetime(2026, 7, 30, 21)).astimezone(pytz.utc) \
                .replace(tzinfo=None)
    out = next_digest_phrase('07:00', 'daily', 'everyday',
                             'America/Los_Angeles', now=now_utc)
    assert out['when'] == 'tomorrow at 7 AM'
    assert out['next_at'].astimezone(tz).date() == datetime(2026, 7, 31).date()


def test_signup_exactly_at_digest_time_rolls_to_the_next_one():
    # 7:00 AM on the dot. The cron for this minute has fired or is firing;
    # promising it again would be a digest she never gets.
    out = next_digest_phrase('07:00', 'daily', 'everyday', 'America/New_York',
                             now=_et(2026, 7, 30, 7))
    assert out['when'] == 'tomorrow at 7 AM'


def test_pm_digest_same_day_signup_says_today():
    out = next_digest_phrase('19:00', 'daily', 'everyday', 'America/New_York',
                             now=_et(2026, 7, 30, 9))
    assert out['when'] == 'today at 7 PM'


def test_weekdays_only_skips_the_weekend_and_names_the_day():
    # Friday 9 PM ET, weekdays-only. Next is Monday, not "tomorrow".
    out = next_digest_phrase('07:00', 'daily', 'weekdays', 'America/New_York',
                             now=_et(2026, 7, 31, 21))  # Fri Jul 31 2026
    assert out['when'] == 'Monday at 7 AM'
    assert out['cadence'] == 'every weekday'


def test_weekly_names_the_weekday_in_the_cadence():
    out = next_digest_phrase('07:00', 'weekly', 'mon', 'America/New_York',
                             now=_et(2026, 7, 30, 21))  # Thu
    assert out['when'] == 'Monday at 7 AM'
    assert out['cadence'] == 'every Monday'


def test_twice_daily_names_both_times():
    out = next_digest_phrase('07:00,15:00', 'twice_daily', 'everyday',
                             'America/New_York', now=_et(2026, 7, 30, 9))
    assert out['time_label'] == '7 AM and 3 PM'
    assert out['cadence'] == 'twice a day'
    assert out['when'] == 'today at 3 PM'


def test_twice_daily_with_one_stored_time_mirrors_the_scheduler_plus_eight():
    # scheduler.py invents the second slot as (hour + 8) % 24 when only one
    # time is stored. The email has to name the same two.
    out = next_digest_phrase('07:00', 'twice_daily', 'everyday',
                             'America/New_York', now=_et(2026, 7, 30, 9))
    assert out['time_label'] == '7 AM and 3 PM'


def test_half_hour_time_keeps_its_minutes():
    out = next_digest_phrase('07:30', 'daily', 'everyday', 'America/New_York',
                             now=_et(2026, 7, 30, 21))
    assert out['when'] == 'tomorrow at 7:30 AM'


def test_midnight_and_noon_read_as_people_say_them():
    assert next_digest_phrase('00:00', 'daily', 'everyday', 'America/New_York',
                              now=_et(2026, 7, 30, 21))['time_label'] == '12 AM'
    assert next_digest_phrase('12:00', 'daily', 'everyday', 'America/New_York',
                              now=_et(2026, 7, 30, 3))['time_label'] == '12 PM'


def test_missing_and_garbage_schedule_falls_back_to_seven_am_daily():
    for bad in (None, '', 'not-a-time', '99:99'):
        out = next_digest_phrase(bad, None, None, None,
                                 now=_et(2026, 7, 30, 21))
        assert out['time_label'] == '7 AM'
        assert out['when'] == 'tomorrow at 7 AM'


def test_unusable_timezone_does_not_raise():
    out = next_digest_phrase('07:00', 'daily', 'everyday', 'Mars/Olympus',
                             now=_et(2026, 7, 30, 21))
    assert out['when'] == 'tomorrow at 7 AM'


# ============ the copy ======================================================

def _all_copy(email):
    return '\n'.join([email['subject'], email['html_body'], email['text_body']])


def test_copy_carries_no_em_dash():
    email = build_signup_confirmation_email('Alix', 'tomorrow at 7 AM',
                                            'every day', '7 AM')
    body = _all_copy(email)
    assert '—' not in body
    assert '&mdash;' not in body


def test_copy_names_the_computed_time_not_a_hardcoded_seven():
    """The approved copy names the RECURRING time, not the next-fire day, so
    `when` no longer appears in the body. What must never appear is a time she
    did not choose."""
    email = build_signup_confirmation_email('Alix', 'today at 6:15 PM',
                                            'every weekday', '6:15 PM')
    body = _all_copy(email)
    assert '6:15 PM' in body
    assert 'every weekday' in body
    assert '7 AM' not in body


def test_copy_sets_expectations_about_the_catch_up_first_digest():
    email = build_signup_confirmation_email('Alix', 'tomorrow at 7 AM',
                                            'every day', '7 AM')
    text = email['text_body']
    assert '30 days' in text
    assert 'dashboard' in text.lower()


def test_copy_survives_a_missing_first_name():
    email = build_signup_confirmation_email('', 'tomorrow at 7 AM',
                                            'every day', '7 AM')
    assert "That's everything." in email['text_body']
    assert "That's everything, ." not in email['text_body']
    assert "That's everything, ." not in email['html_body']


def test_html_uses_the_shared_branded_shell():
    email = build_signup_confirmation_email('Alix', 'tomorrow at 7 AM',
                                            'every day', '7 AM')
    html = email['html_body']
    assert '#FDF8F3' in html                      # cream page
    # The brand-kit wordmark, as a PNG: this is an EMAIL, and Gmail does not
    # render SVG in email. See tests/test_email_logo_is_png.py for the scan
    # that keeps every email surface on the raster.
    assert 'logo-horizontal-336.png' in html
    assert 'logo-horizontal.svg' not in html
    assert 'Fraunces' in html and 'Nunito' in html


# ============ the flag ======================================================

def test_flag_defaults_off(monkeypatch):
    monkeypatch.delenv('SIGNUP_CONFIRMATION_EMAIL', raising=False)
    assert signup_confirmation_enabled() is False


def test_flag_reads_env_at_call_time(monkeypatch):
    monkeypatch.setenv('SIGNUP_CONFIRMATION_EMAIL', '1')
    assert signup_confirmation_enabled() is True
    monkeypatch.setenv('SIGNUP_CONFIRMATION_EMAIL', '0')
    assert signup_confirmation_enabled() is False


# ============ the send site: once, ever =====================================

@pytest.fixture
def sender(monkeypatch, app):
    """Run _send_signup_confirmation_async synchronously and record sends."""
    import web_server
    import email_service

    sent = []

    def _fake_send(to_email, user_name, when, cadence, time_label):
        sent.append({'to': to_email, 'name': user_name, 'when': when,
                     'cadence': cadence, 'time_label': time_label})

    monkeypatch.setattr(email_service, 'send_signup_confirmation_email',
                        _fake_send)

    class _SyncThread:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None):
            self._target, self._args = target, args
            self._kwargs = kwargs or {}

        def start(self):
            self._target(*self._args, **self._kwargs)

    monkeypatch.setattr(web_server.threading, 'Thread', _SyncThread)
    return sent


def _make_user(digest_time='07:00', tz='America/New_York', sync=True):
    """A user post-onboarding. `sync=True` mirrors what /onboard/plan does
    (sync_household_schedule_from_primary, moved there in the 2026-08-03
    two-screen split), which is what makes the households row agree with the
    users row by the time /billing/success runs."""
    from database import Database
    db = Database()
    uid = db.create_user('parent@example.com', 'google-signup-conf',
                         display_name='Alix Grosbard')
    db.update_user(uid, digest_time=digest_time, timezone=tz,
                   digest_frequency='daily', digest_days='everyday')
    if sync:
        db.sync_household_schedule_from_primary(uid)
    return uid


def test_flag_off_sends_nothing_and_leaves_the_claim_unburned(sender, monkeypatch):
    from database import Database
    import web_server
    monkeypatch.delenv('SIGNUP_CONFIRMATION_EMAIL', raising=False)
    uid = _make_user()

    web_server._send_signup_confirmation_async(uid)
    assert sender == []
    # The claim must still be available, so flipping the flag on later still
    # confirms the next customer rather than silently skipping her.
    assert Database().claim_signup_confirmation_email(uid) is True


def test_sends_once_and_a_refresh_sends_nothing(sender, monkeypatch):
    import web_server
    monkeypatch.setenv('SIGNUP_CONFIRMATION_EMAIL', '1')
    uid = _make_user()

    web_server._send_signup_confirmation_async(uid)
    web_server._send_signup_confirmation_async(uid)   # page refresh
    web_server._send_signup_confirmation_async(uid)   # re-driven webhook

    assert len(sender) == 1
    assert sender[0]['to'] == 'parent@example.com'
    assert sender[0]['name'] == 'Alix Grosbard'


def test_send_uses_the_users_real_schedule(sender, monkeypatch):
    import web_server
    monkeypatch.setenv('SIGNUP_CONFIRMATION_EMAIL', '1')
    uid = _make_user(digest_time='18:30', tz='America/Los_Angeles')

    web_server._send_signup_confirmation_async(uid)
    assert len(sender) == 1
    assert sender[0]['time_label'] == '6:30 PM'
    assert sender[0]['when'].endswith('at 6:30 PM')


def test_household_row_wins_when_the_two_schedules_disagree(sender, monkeypatch):
    """scheduler._schedule_household_digest fires off the HOUSEHOLD row, so
    that is the time the customer will actually receive. If the users row ever
    drifts from it (a sync that didn't run), quoting the users row would name a
    time no cron honors, which is the single worst thing this email can do."""
    import web_server
    from database import Database
    monkeypatch.setenv('SIGNUP_CONFIRMATION_EMAIL', '1')
    # sync=False leaves the household on its 07:00 signup placeholder while
    # the users row says 18:30.
    uid = _make_user(digest_time='18:30', tz='America/New_York', sync=False)
    hh = Database().get_user(uid).get('household_id')
    assert hh, 'expected create_user to auto-create a household'

    web_server._send_signup_confirmation_async(uid)
    assert sender[0]['time_label'] == '7 AM'


def test_crm_pause_does_not_suppress_it(sender, monkeypatch):
    """DELIBERATE and load-bearing: this is a purchase confirmation, not
    nurture. Someone who just paid is owed a receipt of setup whether or not
    the marketing sequence is running. If this test ever fails because someone
    chained the send to CRM_EMAILS_PAUSED, that is a product decision to make
    on purpose, not a cleanup."""
    import web_server
    monkeypatch.setenv('SIGNUP_CONFIRMATION_EMAIL', '1')
    monkeypatch.setenv('CRM_EMAILS_PAUSED', '1')
    from drip_scheduler import crm_emails_paused
    assert crm_emails_paused() is True

    uid = _make_user()
    web_server._send_signup_confirmation_async(uid)
    assert len(sender) == 1


def test_send_failure_is_swallowed(sender, monkeypatch):
    import web_server
    import email_service
    monkeypatch.setenv('SIGNUP_CONFIRMATION_EMAIL', '1')

    def _boom(*a, **k):
        raise RuntimeError('resend is down')

    monkeypatch.setattr(email_service, 'send_signup_confirmation_email', _boom)
    uid = _make_user()
    web_server._send_signup_confirmation_async(uid)   # must not raise


def test_unknown_user_is_a_no_op(sender, monkeypatch):
    import web_server
    monkeypatch.setenv('SIGNUP_CONFIRMATION_EMAIL', '1')
    web_server._send_signup_confirmation_async('no-such-user')
    assert sender == []


# ============ drip 1 is retired =============================================
# It was the welcome until 2026-07-31, then briefly the "about that first
# digest" explainer. That explainer now rides at the top of the first digest
# itself, so there is nothing left for a separate email two hours later to do.

def test_drip_1_is_retired():
    from drip_emails import get_drip_email, DRIP_SCHEDULE
    assert get_drip_email(1, digest_time='07:00') is None
    assert 1 not in DRIP_SCHEDULE


def test_a_straggler_drip_1_row_is_skipped_not_crashed(temp_db, monkeypatch):
    """Existing user_drips rows still point at drip 1. The scheduler must
    treat a None template as a skip, exactly as it does for retired 5 and 6,
    and must not send anything.

    temp_db, not a bare Database(): the bare form wrote a real row into the
    checkout's data/dailynest.db, so the test passed once and then failed
    every later run on the users.google_id UNIQUE constraint (found
    2026-08-17)."""
    import drip_scheduler
    monkeypatch.setenv('CRM_EMAILS_PAUSED', '0')
    sent = []
    monkeypatch.setattr('email_service.send_email',
                        lambda **kw: sent.append(kw))

    uid = temp_db.create_user('straggler@example.com', 'g-straggler',
                              display_name='Straggler')
    temp_db.update_user(uid, onboarding_complete=1, is_active=1)

    assert drip_scheduler.send_drip(uid, 1, db=temp_db) is False
    assert sent == []


# ============ the flag is registered so /admin/flags can report it ==========

def test_flag_is_in_the_known_flags_registry():
    import web_server
    names = {n for n, _kind, _chain in web_server._KNOWN_FLAGS}
    assert 'SIGNUP_CONFIRMATION_EMAIL' in names


def test_admin_preview_requires_the_key(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'right-key')
    r = client.get('/admin/preview-signup-confirmation?key=wrong&email=a@b.com')
    assert r.status_code == 404
