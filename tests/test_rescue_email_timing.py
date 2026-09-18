"""Two bugs fixed together (2026-08-02), both in the 24-hour rescue email
pipeline (abandoned-billing + incomplete-onboarding):

1. The eligibility cutoff (database.py) compared a `.isoformat()` string
   ('...T...') against created_at, a TEXT column stored in SQLite's
   CURRENT_TIMESTAMP format ('... ...'). 'T' (0x54) sorts above ' ' (0x20),
   so on any same-calendar-date row the lexical comparison fired hours
   early. Confirmed in prod: a 10:47pm signup got the rescue email at
   1:15am (~2.5h later); an 11:57pm signup got it 40 minutes later.

2. Even with the cutoff fixed, nothing stopped an email from firing at
   1am/3am/whenever a user happened to cross the 24-hour mark in server
   time. The founder asked for a Mon-Fri 10:00-10:59 LOCAL (recipient's own
   users.timezone) send window, mirroring the existing summer-camp-blast
   pattern (see test_summer_blast.py).
"""
import os
from datetime import datetime, timedelta

import pytz
import pytest

from drip_scheduler import (
    _is_good_rescue_email_send_time,
    _rescue_email_time_gate_enabled,
    process_abandoned_billing_emails,
    process_incomplete_onboarding_emails,
)


def _set_created_at(db, uid, dt):
    """Write created_at directly, in SQLite's own CURRENT_TIMESTAMP format
    (space separator, no microseconds, no 'T') so tests exercise the exact
    TEXT format real rows are stored in."""
    with db._connection() as conn:
        conn.execute(
            "UPDATE users SET created_at = ? WHERE id = ?",
            (dt.strftime('%Y-%m-%d %H:%M:%S'), uid),
        )


class TestCutoffBugFix:
    """Requirement 1 + 2: real datetime math, not a re-test of the string
    comparison in isolation. Each case creates a real user row, backdates
    created_at with a real timedelta relative to `datetime.now()`, and reads
    the eligibility query's own real-time cutoff (no mocking of `now`)."""

    def test_abandoned_billing_2_5_hours_ago_not_eligible(self, temp_db):
        # The exact class of case confirmed in prod tonight: signed up a
        # couple hours ago, nowhere near the real 24h mark.
        uid = temp_db.create_user("billed2h@x.com", "g-b2h", "Sam")
        temp_db.update_user(uid, onboarding_complete=1)
        _set_created_at(temp_db, uid, datetime.now() - timedelta(hours=2, minutes=30))
        ids = [u['id'] for u in temp_db.get_abandoned_billing_eligible_users()]
        assert uid not in ids

    def test_abandoned_billing_40_minutes_ago_not_eligible(self, temp_db):
        uid = temp_db.create_user("billed40m@x.com", "g-b40m", "Sam")
        temp_db.update_user(uid, onboarding_complete=1)
        _set_created_at(temp_db, uid, datetime.now() - timedelta(minutes=40))
        ids = [u['id'] for u in temp_db.get_abandoned_billing_eligible_users()]
        assert uid not in ids

    def test_abandoned_billing_24_plus_hours_ago_is_still_eligible(self, temp_db):
        # No regression on the real, intended case.
        uid = temp_db.create_user("billed25h@x.com", "g-b25h", "Sam")
        temp_db.update_user(uid, onboarding_complete=1)
        _set_created_at(temp_db, uid, datetime.now() - timedelta(hours=25))
        ids = [u['id'] for u in temp_db.get_abandoned_billing_eligible_users()]
        assert uid in ids

    def test_incomplete_onboarding_2_5_hours_ago_not_eligible(self, temp_db):
        uid = temp_db.create_user("onb2h@x.com", "g-o2h", "Sam")
        # onboarding_complete defaults to 0/NULL — leave it alone.
        _set_created_at(temp_db, uid, datetime.now() - timedelta(hours=2, minutes=30))
        ids = [u['id'] for u in temp_db.get_incomplete_onboarding_eligible_users()]
        assert uid not in ids

    def test_incomplete_onboarding_40_minutes_ago_not_eligible(self, temp_db):
        uid = temp_db.create_user("onb40m@x.com", "g-o40m", "Sam")
        _set_created_at(temp_db, uid, datetime.now() - timedelta(minutes=40))
        ids = [u['id'] for u in temp_db.get_incomplete_onboarding_eligible_users()]
        assert uid not in ids

    def test_incomplete_onboarding_24_plus_hours_ago_is_still_eligible(self, temp_db):
        uid = temp_db.create_user("onb25h@x.com", "g-o25h", "Sam")
        _set_created_at(temp_db, uid, datetime.now() - timedelta(hours=25))
        ids = [u['id'] for u in temp_db.get_incomplete_onboarding_eligible_users()]
        assert uid in ids


class TestTimeOfDayGateHelper:
    """Direct tests of the Mon-Fri 10:00-10:59 local-hour helper."""

    # Monday, 2026-08-03 (a real Monday).
    MON_10AM_ET = datetime(2026, 8, 3, 14, 0, tzinfo=pytz.utc)   # 10:00 EDT
    MON_11AM_ET = datetime(2026, 8, 3, 15, 0, tzinfo=pytz.utc)   # 11:00 EDT
    SAT_10AM_ET = datetime(2026, 8, 8, 14, 0, tzinfo=pytz.utc)   # Saturday 10am EDT
    SUN_10AM_ET = datetime(2026, 8, 9, 14, 0, tzinfo=pytz.utc)   # Sunday 10am EDT

    def test_weekday_10am_local_is_good(self):
        assert _is_good_rescue_email_send_time('America/New_York', now_utc=self.MON_10AM_ET)

    def test_weekday_11am_local_is_not_good(self):
        assert not _is_good_rescue_email_send_time('America/New_York', now_utc=self.MON_11AM_ET)

    def test_saturday_10am_local_is_skipped(self):
        assert not _is_good_rescue_email_send_time('America/New_York', now_utc=self.SAT_10AM_ET)

    def test_sunday_10am_local_is_skipped(self):
        assert not _is_good_rescue_email_send_time('America/New_York', now_utc=self.SUN_10AM_ET)

    def test_different_timezone_is_evaluated_in_its_own_local_hour(self):
        # 14:00 UTC is 10am EDT (NY) but only 7am PDT (LA) on the same Monday.
        assert not _is_good_rescue_email_send_time('America/Los_Angeles', now_utc=self.MON_10AM_ET)
        # 17:00 UTC is 10am PDT.
        la_10am = datetime(2026, 8, 3, 17, 0, tzinfo=pytz.utc)
        assert _is_good_rescue_email_send_time('America/Los_Angeles', now_utc=la_10am)

    def test_missing_timezone_falls_back_to_america_new_york(self):
        assert _is_good_rescue_email_send_time(None, now_utc=self.MON_10AM_ET)
        assert _is_good_rescue_email_send_time('', now_utc=self.MON_10AM_ET)

    def test_invalid_timezone_string_falls_back_rather_than_crashing(self):
        # Same fallback convention as digest_sender._v2_now_local / scheduler.py.
        assert _is_good_rescue_email_send_time('Not/A/Real/Zone', now_utc=self.MON_10AM_ET)
        assert not _is_good_rescue_email_send_time('Not/A/Real/Zone', now_utc=self.MON_11AM_ET)


class TestDSTCorrectness:
    """pytz (real tz-aware conversion), not a naive fixed UTC offset — proven
    by checking the SAME UTC instant maps to a different local hour on
    either side of the US spring-forward transition (2026-03-08)."""

    def test_utc_offset_shifts_across_dst_boundary(self):
        # Monday 2026-03-02 (before the Mar 8 shift): NY is EST, UTC-5.
        # 15:00 UTC == 10:00 EST.
        pre_dst = datetime(2026, 3, 2, 15, 0, tzinfo=pytz.utc)
        assert _is_good_rescue_email_send_time('America/New_York', now_utc=pre_dst)

        # Monday 2026-03-16 (after the shift): NY is EDT, UTC-4. The SAME
        # UTC hour is now 11am local, not the target window.
        same_utc_hour_post_dst = datetime(2026, 3, 16, 15, 0, tzinfo=pytz.utc)
        assert not _is_good_rescue_email_send_time('America/New_York', now_utc=same_utc_hour_post_dst)

        # The correct UTC instant for 10am EDT after the shift is 14:00 UTC.
        post_dst = datetime(2026, 3, 16, 14, 0, tzinfo=pytz.utc)
        assert _is_good_rescue_email_send_time('America/New_York', now_utc=post_dst)


class TestProcessorTimeGate:
    """End-to-end through the two processors: a genuinely-eligible user is
    held (not sent, sent_at stays NULL) outside the window, sent inside it,
    and picked up on a later tick without a second send."""

    MON_10AM_ET = datetime(2026, 8, 3, 14, 0, tzinfo=pytz.utc)
    MON_3AM_ET = datetime(2026, 8, 3, 7, 0, tzinfo=pytz.utc)  # the 1am/3am class of bug

    def _abandoned_billing_user(self, temp_db, email, with_tokens=True):
        # Eligibility (get_abandoned_billing_eligible_users) reads the REAL
        # wall clock, so created_at is backdated from real datetime.now() —
        # only the time-of-day GATE uses the injected now_utc, via each
        # test's process_*(now_utc=...) call.
        #
        # with_tokens: the card email only makes sense for a customer who
        # HAS a connected mailbox (2026-08-17 no-mailbox skip), so the
        # default here mirrors the customer the email was written for.
        uid = temp_db.create_user(email, 'g-' + email, "Sam")
        temp_db.update_user(uid, onboarding_complete=1, timezone='America/New_York')
        _set_created_at(temp_db, uid, datetime.now() - timedelta(hours=25))
        if with_tokens:
            temp_db.upsert_user_tokens(uid, 'at-test', 'rt-test')
        return uid

    def _incomplete_onboarding_user(self, temp_db, email):
        uid = temp_db.create_user(email, 'g-' + email, "Sam")
        temp_db.update_user(uid, timezone='America/New_York')
        _set_created_at(temp_db, uid, datetime.now() - timedelta(hours=25))
        return uid

    def _stub_founder_alert(self, monkeypatch, sink):
        import drip_scheduler
        monkeypatch.setattr(
            drip_scheduler, '_alert_founder_about_stuck_signup',
            lambda user, kind, **kwargs: sink.append((user.get('email'), kind)))

    def test_abandoned_billing_held_outside_window(self, temp_db, monkeypatch):
        monkeypatch.delenv('CARD_FREE_TRIAL_ENABLED', raising=False)
        monkeypatch.delenv('RESCUE_EMAIL_TIME_GATE_ENABLED', raising=False)  # default ON
        uid = self._abandoned_billing_user(temp_db, 'ab_wrong@x.com')
        sent = []
        alerts = []
        self._stub_founder_alert(monkeypatch, alerts)
        import email_service
        monkeypatch.setattr(email_service, 'send_abandoned_billing_email',
                             lambda to_email, user_name: sent.append(to_email))
        process_abandoned_billing_emails(db=temp_db, now_utc=self.MON_3AM_ET)
        assert sent == []
        assert alerts == []  # never claim "the rescue email just went out"
        assert temp_db.get_user(uid)['abandoned_billing_email_sent_at'] is None

    def test_founder_copy_is_escaped_and_truthful_when_customer_send_fails(
            self, monkeypatch):
        import drip_scheduler
        captured = {}

        def queue(subject, body, **kwargs):
            captured.update(subject=subject, body=body,
                            html=kwargs.get('html_body'))
            return {'status': 'queued', 'durable': True}

        monkeypatch.setattr('founder_ops.send_founder_alert', queue)
        drip_scheduler._alert_founder_about_stuck_signup(
            {'id': 'u-copy', 'email': 'a<b>@x.com',
             'display_name': '<img src=x>', 'created_at': 'today'},
            kind='abandoned_billing', db=object(),
            customer_send_succeeded=False)
        assert 'could not be sent' in captured['body']
        assert 'sent automatically' not in captured['body']
        assert 'Stripe Checkout' not in captured['body']
        assert '<img' not in captured['html']
        assert '&lt;img' in captured['html']

    def test_abandoned_billing_sent_inside_window(self, temp_db, monkeypatch):
        monkeypatch.delenv('CARD_FREE_TRIAL_ENABLED', raising=False)
        monkeypatch.delenv('RESCUE_EMAIL_TIME_GATE_ENABLED', raising=False)
        uid = self._abandoned_billing_user(temp_db, 'ab_right@x.com')
        sent = []
        alerts = []
        self._stub_founder_alert(monkeypatch, alerts)
        import email_service
        monkeypatch.setattr(email_service, 'send_abandoned_billing_email',
                             lambda to_email, user_name: sent.append(to_email))
        process_abandoned_billing_emails(db=temp_db, now_utc=self.MON_10AM_ET)
        assert sent == ['ab_right@x.com']
        assert len(alerts) == 1
        assert temp_db.get_user(uid)['abandoned_billing_email_sent_at'] is not None

    def test_incomplete_onboarding_held_outside_window(self, temp_db, monkeypatch):
        uid = self._incomplete_onboarding_user(temp_db, 'io_wrong@x.com')
        sent = []
        alerts = []
        self._stub_founder_alert(monkeypatch, alerts)
        import email_service
        monkeypatch.setattr(email_service, 'send_incomplete_onboarding_email',
                             lambda to_email, user_name: sent.append(to_email))
        process_incomplete_onboarding_emails(db=temp_db, now_utc=self.MON_3AM_ET)
        assert sent == []
        assert alerts == []
        assert temp_db.get_user(uid)['incomplete_onboarding_email_sent_at'] is None

    def test_incomplete_onboarding_sent_inside_window(self, temp_db, monkeypatch):
        uid = self._incomplete_onboarding_user(temp_db, 'io_right@x.com')
        sent = []
        alerts = []
        self._stub_founder_alert(monkeypatch, alerts)
        import email_service
        monkeypatch.setattr(email_service, 'send_incomplete_onboarding_email',
                             lambda to_email, user_name: sent.append(to_email))
        process_incomplete_onboarding_emails(db=temp_db, now_utc=self.MON_10AM_ET)
        assert sent == ['io_right@x.com']
        assert len(alerts) == 1
        assert temp_db.get_user(uid)['incomplete_onboarding_email_sent_at'] is not None

    def test_saturday_10am_local_is_held_not_sent(self, temp_db, monkeypatch):
        uid = self._incomplete_onboarding_user(temp_db, 'io_sat@x.com')
        sat_10am_et = datetime(2026, 8, 8, 14, 0, tzinfo=pytz.utc)
        sent = []
        self._stub_founder_alert(monkeypatch, [])
        import email_service
        monkeypatch.setattr(email_service, 'send_incomplete_onboarding_email',
                             lambda to_email, user_name: sent.append(to_email))
        process_incomplete_onboarding_emails(db=temp_db, now_utc=sat_10am_et)
        assert sent == []
        assert temp_db.get_user(uid)['incomplete_onboarding_email_sent_at'] is None

    def test_held_then_sent_on_a_later_tick_at_the_right_local_time(self, temp_db, monkeypatch):
        """Requirement 5: an eligible-but-wrong-time user is skipped without
        being marked sent, and a later processor run at the correct local
        time sends and stamps it — no manual intervention needed."""
        uid = self._incomplete_onboarding_user(temp_db, 'io_later@x.com')
        sent = []
        alerts = []
        self._stub_founder_alert(monkeypatch, alerts)
        import email_service
        monkeypatch.setattr(email_service, 'send_incomplete_onboarding_email',
                             lambda to_email, user_name: sent.append(to_email))

        # First tick: wrong time of day. Held.
        process_incomplete_onboarding_emails(db=temp_db, now_utc=self.MON_3AM_ET)
        assert sent == []
        assert temp_db.get_user(uid)['incomplete_onboarding_email_sent_at'] is None

        # Later tick, same day, correct local hour: sends and stamps.
        process_incomplete_onboarding_emails(db=temp_db, now_utc=self.MON_10AM_ET)
        assert sent == ['io_later@x.com']
        assert temp_db.get_user(uid)['incomplete_onboarding_email_sent_at'] is not None

        # A subsequent tick at the SAME good hour does not double-send —
        # the row no longer comes back from the eligibility query.
        process_incomplete_onboarding_emails(db=temp_db, now_utc=self.MON_10AM_ET)
        assert sent == ['io_later@x.com']

    def test_customer_floor_remains_when_legacy_gate_is_disabled(self, temp_db, monkeypatch):
        """The rollback flag may remove the old weekday restriction, but it
        cannot permit an overnight customer send."""
        monkeypatch.setenv('RESCUE_EMAIL_TIME_GATE_ENABLED', '0')
        uid = self._incomplete_onboarding_user(temp_db, 'io_gateoff@x.com')
        sent = []
        self._stub_founder_alert(monkeypatch, [])
        import email_service
        monkeypatch.setattr(email_service, 'send_incomplete_onboarding_email',
                             lambda to_email, user_name: sent.append(to_email))
        process_incomplete_onboarding_emails(db=temp_db, now_utc=self.MON_3AM_ET)
        assert sent == []
        process_incomplete_onboarding_emails(db=temp_db, now_utc=self.MON_10AM_ET)
        assert sent == ['io_gateoff@x.com']

    def test_gate_enabled_helper_defaults_on(self, monkeypatch):
        monkeypatch.delenv('RESCUE_EMAIL_TIME_GATE_ENABLED', raising=False)
        assert _rescue_email_time_gate_enabled() is True
        monkeypatch.setenv('RESCUE_EMAIL_TIME_GATE_ENABLED', '0')
        assert _rescue_email_time_gate_enabled() is False


class TestNoMailboxSkip:
    """2026-08-17 (linzkgeorge / kevin.p.king / kalyanivasan): the
    abandoned-billing eligibility matches email-first signups who bailed at
    Gmail CONNECT, not at the card — the card step comes after connect on
    that path, so "one card-entry away" is factually wrong for them and
    lands alongside the connect/reconnect series as a conflicting CTA.
    The processor now skips no-token users WITHOUT stamping sent_at, so the
    card email fires on a later tick once they connect and it is true."""

    MON_10AM_ET = datetime(2026, 8, 3, 14, 0, tzinfo=pytz.utc)

    def _user(self, temp_db, email, with_tokens):
        uid = temp_db.create_user(email, 'g-' + email, "Sam")
        temp_db.update_user(uid, onboarding_complete=1, timezone='America/New_York')
        _set_created_at(temp_db, uid, datetime.now() - timedelta(hours=25))
        if with_tokens:
            temp_db.upsert_user_tokens(uid, 'at-test', 'rt-test')
        return uid

    def _wire(self, monkeypatch, sent, alerts):
        import drip_scheduler
        import email_service
        monkeypatch.setattr(
            drip_scheduler, '_alert_founder_about_stuck_signup',
            lambda user, kind, **kwargs: alerts.append((user.get('email'), kind)))
        monkeypatch.setattr(email_service, 'send_abandoned_billing_email',
                            lambda to_email, user_name: sent.append(to_email))

    def test_no_mailbox_user_is_skipped_and_stays_eligible(self, temp_db, monkeypatch):
        monkeypatch.delenv('CARD_FREE_TRIAL_ENABLED', raising=False)
        uid = self._user(temp_db, 'nomailbox@x.com', with_tokens=False)
        sent, alerts = [], []
        self._wire(monkeypatch, sent, alerts)
        process_abandoned_billing_emails(db=temp_db, now_utc=self.MON_10AM_ET)
        assert sent == []
        # The founder still hears about the stall, labeled for what it IS
        # (Gmail connect, not billing) — one alert, not silence.
        assert alerts == [('nomailbox@x.com', 'stalled_at_connect')]
        assert temp_db.get_user(uid)['connect_stall_alerted_at'] is not None
        # sent_at stays NULL: once she connects Gmail, the next tick sends.
        assert temp_db.get_user(uid)['abandoned_billing_email_sent_at'] is None
        # A second tick does not repeat the alert.
        process_abandoned_billing_emails(db=temp_db, now_utc=self.MON_10AM_ET)
        assert alerts == [('nomailbox@x.com', 'stalled_at_connect')]

    def test_connected_user_still_gets_the_card_email(self, temp_db, monkeypatch):
        monkeypatch.delenv('CARD_FREE_TRIAL_ENABLED', raising=False)
        uid = self._user(temp_db, 'hasmailbox@x.com', with_tokens=True)
        sent, alerts = [], []
        self._wire(monkeypatch, sent, alerts)
        process_abandoned_billing_emails(db=temp_db, now_utc=self.MON_10AM_ET)
        assert sent == ['hasmailbox@x.com']
        assert len(alerts) == 1
        assert temp_db.get_user(uid)['abandoned_billing_email_sent_at'] is not None

    def test_skipped_user_sends_after_connecting(self, temp_db, monkeypatch):
        """The deferral is the point: connect Gmail -> next tick sends."""
        monkeypatch.delenv('CARD_FREE_TRIAL_ENABLED', raising=False)
        uid = self._user(temp_db, 'later@x.com', with_tokens=False)
        sent, alerts = [], []
        self._wire(monkeypatch, sent, alerts)
        process_abandoned_billing_emails(db=temp_db, now_utc=self.MON_10AM_ET)
        assert sent == []
        assert [k for _, k in alerts] == ['stalled_at_connect']
        temp_db.upsert_user_tokens(uid, 'at-test', 'rt-test')
        process_abandoned_billing_emails(db=temp_db, now_utc=self.MON_10AM_ET)
        assert sent == ['later@x.com']
        # Both stall stages produced exactly one correctly-labeled alert.
        assert [k for _, k in alerts] == ['stalled_at_connect',
                                         'abandoned_billing']

    def test_token_read_error_fails_open_to_sending(self, temp_db, monkeypatch):
        """A broken token lookup must not silence the rescue funnel."""
        monkeypatch.delenv('CARD_FREE_TRIAL_ENABLED', raising=False)
        self._user(temp_db, 'failopen@x.com', with_tokens=False)
        sent, alerts = [], []
        self._wire(monkeypatch, sent, alerts)
        monkeypatch.setattr(
            type(temp_db), 'get_user_tokens',
            lambda self, user_id: (_ for _ in ()).throw(RuntimeError('boom')))
        process_abandoned_billing_emails(db=temp_db, now_utc=self.MON_10AM_ET)
        assert sent == ['failopen@x.com']
