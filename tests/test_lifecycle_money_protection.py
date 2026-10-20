"""CRM money-protection (Emails 7–9, 14–15, 21–24).

Default OFF. When ON: 3-email Gmail reconnect, trial 14/15 split, failed-card
dunning, cancel confirmation. Billing still sends while Gmail is disconnected.
Nurture stays paused. No catch-up send.
"""
from datetime import datetime, timedelta, timezone
from unittest import mock
from zoneinfo import ZoneInfo

import pytest

from database import Database
import drip_scheduler
import lifecycle
import main
import web_server
import founder_notify


FLAG = 'CRM_MONEY_PROTECTION_ENABLED'
# 10:00 America/New_York on a daylight-time date. The customer-local
# lifecycle window is part of the behavior under test.
MORNING_UTC = datetime(2026, 8, 13, 14, 0, 0)


def _current_morning_utc():
    """Return today's 10:00 New York instant as a UTC-naive datetime."""
    local = datetime.now(ZoneInfo('America/New_York')).replace(
        hour=10, minute=0, second=0, microsecond=0)
    return local.astimezone(timezone.utc).replace(tzinfo=None)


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
    return Database(db_path=str(tmp_path / 'lifecycle.db'))


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    monkeypatch.setenv('CRM_EMAILS_PAUSED', '1')  # nurture stays paused
    monkeypatch.delenv('REAUTH_RESCUE_ENABLED', raising=False)
    monkeypatch.delenv('TRIAL_ENDING_EMAIL_ENABLED', raising=False)


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.delenv('REAUTH_RESCUE_ENABLED', raising=False)
    monkeypatch.delenv('TRIAL_ENDING_EMAIL_ENABLED', raising=False)


def _user(db, email='mom@example.com', name='Sarah Klein', **updates):
    uid = db.create_user(email, f'g-{email}', name)
    if updates:
        db.update_user(uid, **updates)
    return db.get_user(uid)


def _pause(db, user):
    db.mark_reauth_required(user['id'])
    return db.get_user(user['id'])


def _trial_user(db, email, days, subscription=None, **updates):
    user = _user(db, email=email, onboarding_complete=1, **updates)
    ends = datetime.now() + timedelta(days=days)
    db.update_user(user['id'], trial_ends_at=ends.isoformat(),
                   onboarding_complete=1)
    if subscription:
        db.update_user_billing(user['id'], stripe_customer_id='cus_' + email,
                               stripe_subscription_id=subscription)
    return db.get_user(user['id'])


# ---------------------------------------------------------------------------
# Flag + registry
# ---------------------------------------------------------------------------

def test_flag_defaults_off(flag_off):
    assert lifecycle.money_protection_enabled() is False


def test_flag_on(flag_on):
    assert lifecycle.money_protection_enabled() is True


def test_flag_registered_in_admin_flags():
    names = [n for n, _k, _c in web_server._KNOWN_FLAGS]
    assert FLAG in names
    row = [r for r in web_server._KNOWN_FLAGS if r[0] == FLAG][0]
    assert row[1] == 'bool'
    assert row[2] is None  # not chained to the inverted CRM pause


def test_flag_off_hourly_bundle_sends_nothing(db, flag_off):
    rec = Recorder()
    user = _pause(db, _user(db))
    out = lifecycle.process_money_protection(db, sender=rec)
    assert out == {'skipped_disabled': True}
    assert rec.calls == []
    assert db.get_lifecycle_send(
        user['id'], 'reconnect', 'reconnect_1',
        user.get('reconnect_episode_id') or '') is None


def test_flag_off_payment_webhook_sends_nothing(db, flag_off):
    rec = Recorder()
    user = _user(db)
    out = lifecycle.on_invoice_payment_failed(
        db, user, {'id': 'in_1', 'subscription': 'sub_1',
                   'next_payment_attempt': 999}, sender=rec)
    assert out == 'skipped_disabled'
    assert rec.calls == []


# ---------------------------------------------------------------------------
# Reconnect 7–9
# ---------------------------------------------------------------------------

def test_exactly_three_reconnect_emails_then_stop(db, flag_on):
    rec = Recorder()
    user = _pause(db, _user(db, 'disc@example.com'))
    t0 = MORNING_UTC

    assert lifecycle.process_reconnect_sequence(db, now=t0, sender=rec)['sent'] == 1
    assert rec.subjects == ['DailyNest needs your Gmail reconnected']

    # Next hour: still waiting on the 2-day delay.
    lifecycle.process_reconnect_sequence(
        db, now=t0 + timedelta(hours=1), sender=rec)
    assert rec.subjects == ['DailyNest needs your Gmail reconnected']

    # Day 2: email 8.
    lifecycle.process_reconnect_sequence(
        db, now=t0 + timedelta(days=2), sender=rec)
    assert rec.subjects[-1] == 'Your Gmail is still disconnected from DailyNest'

    # Day 6 (only 4 days after #2): still waiting.
    lifecycle.process_reconnect_sequence(
        db, now=t0 + timedelta(days=6), sender=rec)
    assert len(rec.calls) == 2

    # Day 7: email 9 (5 days after #2).
    lifecycle.process_reconnect_sequence(
        db, now=t0 + timedelta(days=7), sender=rec)
    assert rec.subjects[-1] == 'Last reminder to reconnect DailyNest'
    assert len(rec.calls) == 3

    # A week later: no fourth email.
    lifecycle.process_reconnect_sequence(
        db, now=t0 + timedelta(days=21), sender=rec)
    assert len(rec.calls) == 3
    assert 'Reconnect Gmail' in rec.calls[0]['html_body']
    assert 'force_consent=1' in rec.calls[0]['html_body']


def test_three_reconnect_steps_have_distinct_founder_receipts_for_pending_user(
        db, flag_on, monkeypatch):
    """Each customer step gets one durable founder receipt, with setup copy
    for an email-first account that never connected Google."""
    customer = Recorder()
    founder = Recorder()
    monkeypatch.setattr(founder_notify, '_default_sender', founder)
    uid = db.create_user('pending-receipts@example.com',
                         'pending:pending-receipts@example.com', 'Sam')
    user = _pause(db, db.get_user(uid))
    t0 = MORNING_UTC

    lifecycle.process_reconnect_sequence(db, now=t0, sender=customer)
    lifecycle.process_reconnect_sequence(
        db, now=t0 + timedelta(days=4), sender=customer)
    lifecycle.process_reconnect_sequence(
        db, now=t0 + timedelta(days=12), sender=customer)
    lifecycle.process_reconnect_sequence(
        db, now=t0 + timedelta(days=21), sender=customer)

    assert len(customer.calls) == 3
    assert len(founder.calls) == 3
    assert [call['subject'] for call in founder.calls] == [
        'DailyNest: First Gmail setup reminder submitted for pending-receipts@example.com',
        'DailyNest: Second Gmail setup reminder submitted for pending-receipts@example.com',
        'DailyNest: Final Gmail setup reminder submitted for pending-receipts@example.com',
    ]
    assert all('Gmail reconnect reminder' not in call['text_body']
               for call in founder.calls)
    assert all('Gmail setup reminder' in call['text_body']
               for call in founder.calls)
    assert all('delivery is unconfirmed' in call[body].lower()
               for call in founder.calls for body in ('html_body', 'text_body'))
    plan = founder_notify.recovery_plan(
        db, db.get_user(user['id']), 'pending_never_connected')
    assert 'stopped' in plan.lower()
    assert 'enabled' not in plan.lower()


def test_duplicate_hourly_job_does_not_duplicate_sends(db, flag_on):
    rec = Recorder()
    _pause(db, _user(db, 'dup@example.com'))
    t0 = MORNING_UTC
    lifecycle.process_reconnect_sequence(db, now=t0, sender=rec)
    lifecycle.process_reconnect_sequence(db, now=t0, sender=rec)
    assert len(rec.calls) == 1


class TestInFlightClaimBlocks:
    """2026-08-15 double-send (linzkgeorge / kevin.p.king, 'Your Gmail is
    still disconnected' twice ~250ms apart): reconnect 2/3 dispatch from
    TWO hourly jobs whose ticks align, and a row still in 'claimed' (send
    in flight) was 'retried in place' by the second thread — the claim was
    never exclusive during the send window. A FRESH claim must block; a
    STALE one (crashed send) must still retry."""

    def _claim(self, db, user, created_at):
        return lifecycle.record_send(
            db, user, 'reconnect', 'reconnect_2', episode_id='ep-1',
            trigger='gmail_disconnected', send_status='claimed',
            eligibility='eligible', created_at=created_at)

    def test_fresh_claim_blocks_a_concurrent_second_claim(self, db):
        user = _user(db, 'inflight@example.com')
        # Real wall clock: the staleness check reads real utcnow.
        assert self._claim(db, user, datetime.utcnow().isoformat()) is True
        assert self._claim(db, user, datetime.utcnow().isoformat()) is False

    def test_stale_claim_is_closed_without_a_second_customer_send(self, db):
        """An ambiguous stale customer claim is closed rather than resent."""
        user = _user(db, 'crashed@example.com')
        stale = (datetime.utcnow() - timedelta(minutes=20)).isoformat()
        assert self._claim(db, user, stale) is True
        assert self._claim(db, user, datetime.utcnow().isoformat()) is False
        assert db.get_lifecycle_send(
            user['id'], 'reconnect', 'reconnect_2', 'ep-1')['send_status'] == 'unknown'

    def test_sent_row_still_blocks_forever(self, db):
        user = _user(db, 'done@example.com')
        assert self._claim(db, user, datetime.utcnow().isoformat()) is True
        db.update_lifecycle_send_status(
            user['id'], 'reconnect', 'reconnect_2', 'ep-1',
            send_status='sent', provider_message_id='re_1')
        stale_later = (datetime.utcnow() + timedelta(hours=2)).isoformat()
        assert self._claim(db, user, stale_later) is False

    def test_failed_row_retries_immediately(self, db):
        """A Resend blip ('failed') keeps the pre-fix behavior: retry on
        the very next tick, no 15-minute wait."""
        user = _user(db, 'blip@example.com')
        assert self._claim(db, user, datetime.utcnow().isoformat()) is True
        db.update_lifecycle_send_status(
            user['id'], 'reconnect', 'reconnect_2', 'ep-1',
            send_status='failed')
        assert self._claim(db, user, datetime.utcnow().isoformat()) is True


@pytest.mark.sqlite_only("the race harness swaps Database._connection for a sqlite3.Connection subclass that pauses threads on a barrier")
class TestStaleReclaimIsAtomic:
    """Cursor Bugbot review of PR 57 (2026-08-17): the fresh-claim fix above
    only closes the race during the send window. The RECLAIM of a stale
    'claimed' (or a 'failed') row was still an unconditional UPDATE — two
    threads that both read the same stale/failed snapshot in
    insert_lifecycle_send's SELECT would BOTH pass the check and BOTH
    UPDATE, both getting True and both dispatching a send. Same bug, moved
    from the fresh-claim window into the reclaim window.

    This drives two REAL threads through a genuine SELECT/UPDATE
    interleaving (not just an assertion of intended behavior): a wrapped
    connection pauses each thread on a Barrier immediately after its SELECT
    returns, so both threads' UPDATEs race for real against the same prior
    row state, exactly as two aligned hourly jobs would."""

    def _install_race_point(self, monkeypatch, db, n_threads):
        """Wrap Database._connection so every call pauses on a Barrier right
        after the lifecycle_sends SELECT, forcing n_threads readers to all
        see the same pre-write row state before any of them UPDATEs."""
        import sqlite3
        import threading as _threading
        from contextlib import contextmanager

        barrier = _threading.Barrier(n_threads)

        # sqlite3.Connection/.Cursor are C-level objects: instances refuse
        # arbitrary attribute assignment ('cursor' object attribute is
        # read-only), so the interception has to be a real subclass wired
        # in via connect()'s factory=, not a per-instance monkeypatch.
        class _RacyCursor(sqlite3.Cursor):
            def execute(self, sql, params=()):
                result = super().execute(sql, params)
                if sql.strip().startswith(
                        'SELECT send_status, created_at FROM lifecycle_sends'):
                    try:
                        barrier.wait(timeout=5)
                    except _threading.BrokenBarrierError:
                        pass
                return result

        class _RacyConnection(sqlite3.Connection):
            def cursor(self, *args, **kwargs):
                return super().cursor(_RacyCursor)

        @contextmanager
        def _racy_connection(self):
            conn = sqlite3.connect(self.db_path, timeout=10,
                                   factory=_RacyConnection)
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

        monkeypatch.setattr(type(db), '_connection', _racy_connection)

    def _claim(self, db, user, created_at, results, idx):
        results[idx] = lifecycle.record_send(
            db, user, 'reconnect', 'reconnect_2', episode_id='ep-1',
            trigger='gmail_disconnected', send_status='claimed',
            eligibility='eligible', created_at=created_at)

    def test_two_concurrent_stale_reclaims_only_one_wins(self, db, monkeypatch):
        user = _user(db, 'racestale@example.com')
        stale = (datetime.utcnow() - timedelta(minutes=20)).isoformat()
        # Seed the stale claimed row through the UNPATCHED path first.
        assert lifecycle.record_send(
            db, user, 'reconnect', 'reconnect_2', episode_id='ep-1',
            trigger='gmail_disconnected', send_status='claimed',
            eligibility='eligible', created_at=stale) is True

        self._install_race_point(monkeypatch, db, n_threads=2)
        results = [None, None]
        import threading
        t1 = threading.Thread(target=self._claim, args=(
            db, user, datetime.utcnow().isoformat(), results, 0))
        t2 = threading.Thread(target=self._claim, args=(
            db, user, datetime.utcnow().isoformat(), results, 1))
        t1.start(); t2.start()
        t1.join(timeout=10); t2.join(timeout=10)

        # Neither caller may resend an ambiguous stale customer attempt.
        assert sorted(results) == [False, False]
        assert db.get_lifecycle_send(
            user['id'], 'reconnect', 'reconnect_2', 'ep-1')['send_status'] == 'unknown'

    def test_two_concurrent_failed_retries_only_one_wins(self, db, monkeypatch):
        user = _user(db, 'racefailed@example.com')
        assert lifecycle.record_send(
            db, user, 'reconnect', 'reconnect_2', episode_id='ep-1',
            trigger='gmail_disconnected', send_status='claimed',
            eligibility='eligible',
            created_at=datetime.utcnow().isoformat()) is True
        db.update_lifecycle_send_status(
            user['id'], 'reconnect', 'reconnect_2', 'ep-1',
            send_status='failed')

        self._install_race_point(monkeypatch, db, n_threads=2)
        results = [None, None]
        import threading
        t1 = threading.Thread(target=self._claim, args=(
            db, user, datetime.utcnow().isoformat(), results, 0))
        t2 = threading.Thread(target=self._claim, args=(
            db, user, datetime.utcnow().isoformat(), results, 1))
        t1.start(); t2.start()
        t1.join(timeout=10); t2.join(timeout=10)

        assert sorted(results) == [False, True]


class TestNeverConnectedCopy:
    """2026-08-17: email-first signups who never attached Google (google_id
    still 'pending:') are swept into this sequence by the dead-token
    backfill, and the standard copy claims DailyNest 'can no longer access'
    an inbox it never had. They get connect-framed copy instead; a real
    dead token keeps the reconnect copy."""

    def _pending_user(self, db, email):
        uid = db.create_user(email, f'pending:{email}', 'Sam')
        return db.get_user(uid)

    def test_never_connected_gets_connect_copy(self, db, flag_on):
        rec = Recorder()
        user = _pause(db, self._pending_user(db, 'neverconn@example.com'))
        t0 = MORNING_UTC
        lifecycle.process_reconnect_sequence(db, now=t0, sender=rec)
        assert rec.subjects == ['Connect your Gmail to start DailyNest']
        assert 'no longer access' not in rec.calls[0]['html_body']
        assert 'Connect Gmail' in rec.calls[0]['html_body']
        # Full three-step cadence with honest subjects, then stop.
        lifecycle.process_reconnect_sequence(
            db, now=t0 + timedelta(days=4), sender=rec)
        lifecycle.process_reconnect_sequence(
            db, now=t0 + timedelta(days=12), sender=rec)
        lifecycle.process_reconnect_sequence(
            db, now=t0 + timedelta(days=21), sender=rec)
        assert rec.subjects == [
            'Connect your Gmail to start DailyNest',
            'Your first digest is waiting on Gmail',
            'Last reminder to connect DailyNest',
        ]
        for call in rec.calls:
            assert 'no longer access' not in call['html_body']
            assert 'still can' not in call['html_body']
            assert '\n\nDailyNest\n' in call['text_body']
            assert '          DailyNest\n        </p>' in call['html_body']

    def test_claimed_user_keeps_reconnect_copy(self, db, flag_on):
        rec = Recorder()
        _pause(db, _user(db, 'realtokendied@example.com'))
        lifecycle.process_reconnect_sequence(
            db, now=MORNING_UTC, sender=rec)
        assert rec.subjects == ['DailyNest needs your Gmail reconnected']

    def test_builder_default_is_reconnect_copy(self):
        """No caller regression: omitting the flag = the original email."""
        built = lifecycle.build_reconnect_email(2, 'Sam', 'x@example.com')
        assert built['subject'] == (
            'Your Gmail is still disconnected from DailyNest')
        assert built['text_body'].endswith('DailyNest\n')
        assert '          DailyNest\n        </p>' in built['html_body']


def test_new_disconnect_after_reconnect_starts_a_new_episode(db, flag_on):
    rec = Recorder()
    user = _pause(db, _user(db, 'again@example.com'))
    t0 = MORNING_UTC
    lifecycle.process_reconnect_sequence(db, now=t0, sender=rec)
    first_episode = db.get_user(user['id'])['reconnect_episode_id']
    assert first_episode

    db.clear_reauth(user['id'])  # real reconnect
    cleared = db.get_user(user['id'])
    assert not cleared.get('reconnect_episode_id')
    assert not cleared.get('reauth_required_at')

    user = _pause(db, cleared)
    second_episode = user['reconnect_episode_id']
    assert second_episode and second_episode != first_episode

    lifecycle.process_reconnect_sequence(
        db, now=t0 + timedelta(days=1), sender=rec)
    assert len(rec.calls) == 2
    assert rec.subjects == [
        'DailyNest needs your Gmail reconnected',
        'DailyNest needs your Gmail reconnected',
    ]


def test_admin_unpause_keeps_episode_so_sequence_does_not_restart(db, flag_on):
    rec = Recorder()
    user = _pause(db, _user(db, 'admin@example.com'))
    t0 = MORNING_UTC
    lifecycle.process_reconnect_sequence(db, now=t0, sender=rec)
    episode = db.get_user(user['id'])['reconnect_episode_id']

    db.clear_reauth(user['id'], keep_email_stamp=True)
    assert db.get_user(user['id'])['reconnect_episode_id'] == episode
    assert db.get_user(user['id'])['reauth_email_sent_at']

    # Token still dead: re-pause continues the SAME episode, so email 1
    # does not fire again. Email 2 is still 2 days out.
    db.mark_reauth_required(user['id'])
    lifecycle.process_reconnect_sequence(
        db, now=t0 + timedelta(hours=1), sender=rec)
    assert len(rec.calls) == 1
    lifecycle.process_reconnect_sequence(
        db, now=t0 + timedelta(days=2), sender=rec)
    assert len(rec.calls) == 2
    assert rec.subjects[-1] == 'Your Gmail is still disconnected from DailyNest'


def test_money_protection_reconnect_does_not_need_reauth_rescue_flag(
        db, flag_on, monkeypatch):
    """The drip sweep stamps the pause but no longer sends anything itself —
    the hourly money-protection job owns Emails 7–9 (running the sequence in
    both places made it fire twice an hour). REAUTH_RESCUE_ENABLED stays unset
    throughout: the sequence must not need it, and the legacy one-email path
    must stay silent while money protection is on."""
    rec = Recorder()
    monkeypatch.setattr('email_service.send_email', rec)
    founder_rec = Recorder()
    monkeypatch.setattr(founder_notify, '_default_sender', founder_rec)
    dead = _user(db, 'jsedlis@example.com')
    alerts = []
    fake_ws = mock.Mock()
    fake_ws._send_admin_alert = lambda s, b: alerts.append((s, b))
    monkeypatch.setitem(__import__('sys').modules, 'web_server', fake_ws)
    drip_scheduler.process_reauth_rescue(db, now_utc=MORNING_UTC)
    assert db.is_reauth_required(dead['id']) is True
    assert rec.calls == []
    assert len(founder_rec.calls) == 1
    lifecycle.process_reconnect_sequence(db, now=MORNING_UTC, sender=rec)
    assert len(rec.calls) == 1
    assert len(founder_rec.calls) == 2
    assert rec.subjects[0] == 'DailyNest needs your Gmail reconnected'


def test_legacy_reauth_path_untouched_when_flag_off(db, flag_off, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr('email_service.send_email', rec)
    founder_rec = Recorder()
    monkeypatch.setattr(founder_notify, '_default_sender', founder_rec)
    monkeypatch.setenv('REAUTH_RESCUE_ENABLED', '1')
    _user(db, 'legacy@example.com')
    alerts = []
    fake_ws = mock.Mock()
    fake_ws._send_admin_alert = lambda s, b: alerts.append((s, b))
    monkeypatch.setitem(__import__('sys').modules, 'web_server', fake_ws)
    drip_scheduler.process_reauth_rescue(db, now_utc=MORNING_UTC)
    assert len(rec.calls) == 1
    assert len(founder_rec.calls) == 2
    assert rec.subjects[0] == 'DailyNest needs your Gmail reconnected'


def test_in_pipeline_pause_sends_email_in_customer_window(db, flag_on, monkeypatch):
    rec = Recorder()
    monkeypatch.setattr('email_service.send_email', rec)
    founder_rec = Recorder()
    monkeypatch.setattr(founder_notify, '_default_sender', founder_rec)
    alerts = []
    fake_ws = mock.Mock()
    fake_ws._send_admin_alert = lambda s, b: alerts.append((s, b))
    monkeypatch.setitem(__import__('sys').modules, 'web_server', fake_ws)
    monkeypatch.setattr(lifecycle, '_now', lambda: MORNING_UTC)
    user = _user(db, 'now@example.com')
    jid = db.create_digest_job(user['id'], trigger_source='scheduled')
    main._handle_reauth_pause(
        db, user['id'], user, jid, ValueError('Please re-authenticate.'))
    assert db.is_reauth_required(user['id']) is True
    assert len(rec.calls) == 1
    assert rec.subjects[0] == 'DailyNest needs your Gmail reconnected'
    assert len(founder_rec.calls) == 2
    assert founder_rec.subjects[0] == 'Gmail disconnected: now@example.com'
    assert 'What happened:' in founder_rec.calls[0]['text_body']
    assert 'What DailyNest did:' in founder_rec.calls[0]['text_body']


# ---------------------------------------------------------------------------
# Trial 14 / 15
# ---------------------------------------------------------------------------

PRICE = {'amount': '$240', 'period': 'one year'}
def test_email_14_skips_when_list_price_unreadable(db, flag_on):
    rec = Recorder()
    _trial_user(db, 'noprice@example.com', days=6.5)
    out = lifecycle.process_trial_conversion_emails(
        db, sender=rec, price_terms=None)
    assert rec.calls == []
    assert out.get('skip_no_price') == 1


def test_billing_still_sends_while_gmail_is_disconnected(db, flag_on):
    rec = Recorder()
    user = _trial_user(db, 'both@example.com', days=6.5)
    # Measure the trial end from the same 10am the send uses. Measured from
    # the wall clock, a late-evening ET run put "today's 10am" 13 hours
    # behind "now", pushed the end past the 7-day window, and failed.
    morning = _current_morning_utc()
    db.update_user(user['id'],
                   trial_ends_at=(morning + timedelta(days=6.5)).isoformat())
    _pause(db, db.get_user(user['id']))
    lifecycle.process_trial_conversion_emails(
        db, now=morning, sender=rec, price_terms=PRICE)
    lifecycle.process_reconnect_sequence(db, now=MORNING_UTC, sender=rec)
    assert 'Add a payment method to keep DailyNest' in rec.subjects
    assert 'DailyNest needs your Gmail reconnected' in rec.subjects


def test_trial_money_protection_sends_even_when_crm_is_paused(
        db, flag_on):
    rec = Recorder()
    _trial_user(db, 'pausedcrm@example.com', days=6.5)
    out = drip_scheduler.process_trial_ending_emails(db=db, sender=rec)
    # process_trial_ending_emails does not take price_terms; Email 14 will
    # try Stripe and skip. Pin the DISPATCH: we did not take the CRM-pause
    # no-op path.
    assert out != {'skipped_crm_paused': True}


def test_trial_dispatch_uses_lifecycle_when_flag_on(db, flag_on):
    rec = Recorder()
    _trial_user(db, 'dispatch@example.com', days=6.5)
    with mock.patch.object(lifecycle, 'process_trial_conversion_emails',
                           return_value={'sent': 1}) as mocked:
        out = drip_scheduler.process_trial_ending_emails(db=db, sender=rec)
    assert out == {'sent': 1}
    mocked.assert_called_once()


# ---------------------------------------------------------------------------
# Payment 21–23 + cancel 24
# ---------------------------------------------------------------------------

def test_payment_21_then_22_after_three_days(db, flag_on, monkeypatch):
    rec = Recorder()
    user = _user(db, 'fail@example.com')
    invoice = {
        'id': 'in_1', 'subscription': 'sub_fail',
        'customer': 'cus_fail', 'next_payment_attempt': 1700000000,
        'period_end': 1700000000,
    }
    monkeypatch.setattr(lifecycle, '_now', lambda: MORNING_UTC)
    assert lifecycle.on_invoice_payment_failed(
        db, user, invoice, sender=rec) == 'sent'
    assert len(rec.calls) == 1
    assert 'Update payment' in rec.calls[0]['html_body']

    sent21 = lifecycle.last_sent_at(
        db, user['id'], 'payment_failure', 'payment_21', 'sub_fail')

    # Same-day dunning sweep: too early for email 22.
    lifecycle.process_payment_dunning(db, now=sent21, sender=rec)
    assert len(rec.calls) == 1

    lifecycle.process_payment_dunning(
        db, now=sent21 + timedelta(days=3), sender=rec)
    assert len(rec.calls) == 2
    assert rec.subjects[-1] == 'Please update your DailyNest payment method'

    # Duplicate sweep: no third 22.
    lifecycle.process_payment_dunning(
        db, now=sent21 + timedelta(days=4), sender=rec)
    assert len(rec.calls) == 2


def test_payment_22_suppressed_after_invoice_paid(db, flag_on):
    rec = Recorder()
    user = _user(db, 'recovered@example.com')
    invoice = {
        'id': 'in_2', 'subscription': 'sub_ok',
        'next_payment_attempt': 1700000000,
    }
    t0 = MORNING_UTC
    lifecycle.on_invoice_payment_failed(db, user, invoice, sender=rec)
    lifecycle.on_invoice_paid(db, user)
    lifecycle.process_payment_dunning(
        db, now=t0 + timedelta(days=3), sender=rec)
    assert len(rec.calls) == 1


def test_payment_23_on_last_stripe_retry(db, flag_on):
    rec = Recorder()
    user = _user(db, 'last@example.com')
    first = {
        'id': 'in_3', 'subscription': 'sub_last',
        'next_payment_attempt': 1700000000, 'period_end': 1700000000,
    }
    last = {
        'id': 'in_3', 'subscription': 'sub_last',
        'next_payment_attempt': None, 'period_end': 1700000000,
    }
    lifecycle.on_invoice_payment_failed(db, user, first, sender=rec)
    lifecycle.on_invoice_payment_failed(db, user, last, sender=rec)
    assert len(rec.calls) == 2
    assert rec.subjects[-1] == 'Your DailyNest membership needs attention'


def test_first_failure_that_is_also_last_retry_sends_21_and_23(db, flag_on):
    rec = Recorder()
    user = _user(db, 'only@example.com')
    invoice = {
        'id': 'in_4', 'subscription': 'sub_only',
        'next_payment_attempt': None, 'period_end': 1700000000,
    }
    lifecycle.on_invoice_payment_failed(db, user, invoice, sender=rec)
    assert len(rec.calls) == 2
    assert rec.subjects[0] != rec.subjects[1]


def test_cancel_email_once(db, flag_on):
    rec = Recorder()
    user = _user(db, 'bye@example.com', name='Sarah Klein')
    sub = {
        'id': 'sub_bye', 'customer': 'cus_bye',
        'current_period_end': 1893456000,  # 2030-01-01
    }
    assert lifecycle.on_subscription_cancelled(db, user, sub, sender=rec) == 'sent'
    assert lifecycle.on_subscription_cancelled(db, user, sub, sender=rec) == 'duplicate'
    assert len(rec.calls) == 1
    assert rec.subjects[0] == 'Your DailyNest membership has been canceled'
    assert 'Tell us why' in rec.calls[0]['html_body']
    assert 'Sarah' in rec.calls[0]['html_body']


def test_failed_send_can_retry(db, flag_on):
    user = _pause(db, _user(db, 'retry@example.com'))
    t0 = MORNING_UTC

    class Rejected(Exception):
        status_code = 422

        class _Response:
            status_code = 422

            @staticmethod
            def json():
                return {'name': 'invalid_request'}

        response = _Response()

    def boom(**kwargs):
        raise Rejected('provider rejected this request')

    lifecycle.process_reconnect_sequence(db, now=t0, sender=boom)
    episode = db.get_user(user['id'])['reconnect_episode_id']
    row = db.get_lifecycle_send(user['id'], 'reconnect', 'reconnect_1', episode)
    assert row['send_status'] == 'failed'

    rec = Recorder()
    lifecycle.process_reconnect_sequence(db, now=t0, sender=rec)
    assert len(rec.calls) == 1
    row = db.get_lifecycle_send(user['id'], 'reconnect', 'reconnect_1', episode)
    assert row['send_status'] == 'sent'


def test_lifecycle_sends_leave_with_the_account(db, flag_on):
    rec = Recorder()
    user = _pause(db, _user(db, 'gone@example.com'))
    lifecycle.process_reconnect_sequence(db, now=MORNING_UTC, sender=rec)
    uid = user['id']
    assert db.get_lifecycle_send(
        uid, 'reconnect', 'reconnect_1',
        db.get_user(uid)['reconnect_episode_id'])
    db.delete_user(uid)
    with db._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM lifecycle_sends WHERE user_id = ?",
            (uid,)).fetchone()[0]
    assert n == 0


def test_copy_has_no_emdash():
    built = lifecycle.build_reconnect_email(1, 'Sarah', 'mom@example.com')
    blob = built['subject'] + built['html_body'] + built['text_body']
    for ch in ('—', '&mdash;'):
        assert ch not in blob
    for step in (1, 2, 3):
        pay = lifecycle.build_payment_failed_email(step, 'Sarah', 'Friday')
        blob = pay['html_body'] + pay['text_body']
        for ch in ('—', '&mdash;'):
            assert ch not in blob


def test_email_15_is_gone(db, flag_on):
    """Alix 2026-09-06: a customer with a card on file already agreed to
    the charge, and Stripe's receipt lands the next day. Deleted."""
    assert not hasattr(lifecycle, 'build_trial_card_email')
    user = _user(db, trial_ends_at=(datetime.utcnow() + timedelta(days=1)).isoformat(),
                 stripe_subscription_id='sub_live')
    rec = Recorder()
    lifecycle.process_trial_conversion_emails(
        db, now=_current_morning_utc(), sender=rec)
    assert rec.calls == []
