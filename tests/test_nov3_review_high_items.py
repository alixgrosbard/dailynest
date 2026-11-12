"""The three "high" items left from the Nov 3 code review (2026-11-12).

1. Weekdays-only and weekly families got catch-up letters on their days off:
   the catch-up loop never read digest_days / digest_frequency.
2. Letter builds shared the 10-thread pool with the once-a-minute jobs, the
   minute jobs had APScheduler's one-second grace, and catch-up / recovery
   started extra builds with no shared limit.
3. A partner who joined by invite was sent to the payment page, and
   cancelling any one member's plan switched the whole family off.
"""

import datetime as _dt

import pytest
import pytz

from tests.neutral_db import session as neutral_session

_DAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')


# --------------------------------------------------------------------- #
# Catch-up helpers (same shape as tests/test_catch_up_account_age.py)    #
# --------------------------------------------------------------------- #

class _CaptureThread:
    dispatched = []

    def __init__(self, target=None, args=(), kwargs=None, daemon=None):
        self._rec = (target, args, kwargs or {})

    def start(self):
        _CaptureThread.dispatched.append(self._rec)


def _safe_tz():
    for z in ('America/New_York', 'Asia/Tokyo', 'Europe/London'):
        if 2 <= _dt.datetime.now(pytz.timezone(z)).hour <= 21:
            return z
    return 'UTC'


def _scheduler(db):
    pytest.importorskip('apscheduler')
    from scheduler import MultiUserScheduler
    s = MultiUserScheduler.__new__(MultiUserScheduler)
    s.db = db
    return s


def _missed_household(db, monkeypatch, email, gid, frequency='daily',
                      days='everyday'):
    """An established account whose slot (00:00 local) has passed today
    with nothing delivered: a real miss, unless today is a day off."""
    import billing
    monkeypatch.setattr(billing, 'get_subscription_status',
                        lambda uid: {'status': 'active'})
    uid = db.create_user(email, gid, 'Days')
    with neutral_session(db) as conn:
        conn.execute(
            "INSERT INTO user_tokens (user_id, access_token, refresh_token) "
            "VALUES (?, ?, ?)", (uid, 'a', 'r'))
    db.update_user(uid, onboarding_complete=1)
    hh_id = db.get_user(uid)['household_id']
    with neutral_session(db) as conn:
        conn.execute(
            "UPDATE households SET digest_time = '00:00', timezone = ?, "
            "digest_frequency = ?, digest_days = ? WHERE id = ?",
            (_safe_tz(), frequency, days, hh_id))
        conn.execute(
            "UPDATE users SET created_at = datetime('now', '-3 days') "
            "WHERE id = ?", (uid,))
    return uid, db.fetch_household(hh_id)


def _run_catch_up(db, monkeypatch, household):
    _CaptureThread.dispatched = []
    import scheduler as sched_mod
    monkeypatch.setattr(sched_mod.threading, 'Thread', _CaptureThread)
    _scheduler(db)._catch_up_missed_household_digests([household])
    return _CaptureThread.dispatched


def _today_token():
    return _DAYS[_dt.datetime.now(pytz.timezone(_safe_tz())).weekday()]


# --------------------------------------------------------------------- #
# 1. A day off is not a missed letter                                    #
# --------------------------------------------------------------------- #

def test_weekly_family_gets_no_catch_up_on_another_day(temp_db, monkeypatch):
    other_day = _DAYS[(_DAYS.index(_today_token()) + 1) % 7]
    uid, hh = _missed_household(temp_db, monkeypatch, 'weekly@example.com',
                                'g-wk', frequency='weekly', days=other_day)
    assert _run_catch_up(temp_db, monkeypatch, hh) == []
    assert temp_db.get_latest_digest_job(uid) is None


def test_weekly_family_still_catches_up_on_its_own_day(temp_db, monkeypatch):
    uid, hh = _missed_household(temp_db, monkeypatch, 'weekly2@example.com',
                                'g-wk2', frequency='weekly',
                                days=_today_token())
    assert len(_run_catch_up(temp_db, monkeypatch, hh)) == 1
    assert temp_db.get_latest_digest_job(uid)['trigger_source'] == 'catch_up'


def test_weekdays_family_follows_the_weekday_rule(temp_db, monkeypatch):
    """Saturday and Sunday: nothing. Monday to Friday: the real miss is
    still caught up. Whichever day the suite runs, one half is checked."""
    uid, hh = _missed_household(temp_db, monkeypatch, 'wkdays@example.com',
                                'g-wd', days='weekdays')
    dispatched = _run_catch_up(temp_db, monkeypatch, hh)
    if _today_token() in ('sat', 'sun'):
        assert dispatched == []
    else:
        assert len(dispatched) == 1


def test_weekdays_family_gets_nothing_on_a_weekend(temp_db, monkeypatch):
    """Pin the weekend half on any day: freeze the scheduler's clock on a
    Saturday afternoon and run the real catch-up."""
    import scheduler as sched_mod
    uid, hh = _missed_household(temp_db, monkeypatch, 'wkend@example.com',
                                'g-we', days='weekdays')
    saturday = _dt.datetime(2026, 11, 14, 17, 0, tzinfo=pytz.utc)
    assert saturday.weekday() == 5

    class _Frozen(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return saturday.astimezone(tz) if tz else saturday.replace(
                tzinfo=None)

    monkeypatch.setattr(sched_mod, 'datetime', _Frozen)
    assert _run_catch_up(temp_db, monkeypatch, hh) == []
    assert temp_db.get_latest_digest_job(uid) is None


def test_everyday_family_unchanged(temp_db, monkeypatch):
    uid, hh = _missed_household(temp_db, monkeypatch, 'every@example.com',
                                'g-ev')
    assert len(_run_catch_up(temp_db, monkeypatch, hh)) == 1


# --------------------------------------------------------------------- #
# 2. Letters have their own pool; extra builds share one limit           #
# --------------------------------------------------------------------- #

def test_letter_crons_run_in_their_own_pool(temp_db):
    pytest.importorskip('apscheduler')
    from scheduler import MultiUserScheduler, LETTER_EXECUTOR
    s = MultiUserScheduler(db=temp_db)
    s.scheduler.start(paused=True)
    try:
        hh = {'id': 'hh-pool', 'digest_time': '07:00,19:00',
              'timezone': 'America/New_York',
              'digest_frequency': 'twice_daily', 'digest_days': 'everyday'}
        s._schedule_household_digest(hh)
        for jid in ('digest_household_hh-pool', 'digest_household_hh-pool_2'):
            job = s.scheduler.get_job(jid)
            assert job.executor == LETTER_EXECUTOR
            assert job.misfire_grace_time == 3600   # its own grace, kept
    finally:
        s.scheduler.shutdown(wait=False)


def test_legacy_per_user_cron_also_runs_in_the_letters_pool(temp_db):
    pytest.importorskip('apscheduler')
    from scheduler import MultiUserScheduler, LETTER_EXECUTOR
    s = MultiUserScheduler(db=temp_db)
    s.scheduler.start(paused=True)
    try:
        s._schedule_user_digest_legacy({
            'id': 'u-legacy', 'digest_time': '07:00',
            'timezone': 'America/New_York', 'digest_frequency': 'daily',
            'digest_days': 'everyday'})
        job = s.scheduler.get_job('digest_u-legacy')
        assert job.executor == LETTER_EXECUTOR
    finally:
        s.scheduler.shutdown(wait=False)


def test_minute_jobs_get_minutes_of_grace_not_one_second(temp_db):
    pytest.importorskip('apscheduler')
    from apscheduler.triggers.interval import IntervalTrigger
    from scheduler import MultiUserScheduler, MINUTE_JOB_GRACE_SECONDS
    s = MultiUserScheduler(db=temp_db)
    s.scheduler.start(paused=True)
    try:
        s.scheduler.add_job(func=lambda: None,
                            trigger=IntervalTrigger(minutes=1), id='tick')
        job = s.scheduler.get_job('tick')
        assert job.executor == 'default'
        assert job.misfire_grace_time == MINUTE_JOB_GRACE_SECONDS >= 60
        assert job.coalesce is True
    finally:
        s.scheduler.shutdown(wait=False)


def test_scheduler_without_letters_pool_falls_back_to_default(temp_db):
    pytest.importorskip('apscheduler')
    from apscheduler.schedulers.background import BackgroundScheduler
    s = _scheduler(temp_db)
    s.scheduler = BackgroundScheduler()
    assert s._letter_executor() == 'default'


@pytest.fixture
def live_builds():
    """Register N fake live builds in this process's liveness registry."""
    import job_liveness
    job_liveness._reset_for_tests()

    def _set(n):
        job_liveness._reset_for_tests()
        for i in range(n):
            job_liveness.mark_running(f'live-{i}', f'u-{i}')
    yield _set
    job_liveness._reset_for_tests()


@pytest.mark.parametrize('busy,expect_dispatch', [
    (14, True), (15, False), (30, False)])
def test_catch_up_waits_while_the_box_is_busy(temp_db, monkeypatch,
                                              live_builds, busy,
                                              expect_dispatch):
    import send_window
    assert send_window.MAX_EXTRA_BUILDS_IN_FLIGHT == 15
    live_builds(busy)
    uid, hh = _missed_household(temp_db, monkeypatch,
                                f'busy{busy}@example.com', f'g-b{busy}')
    dispatched = _run_catch_up(temp_db, monkeypatch, hh)
    assert bool(dispatched) is expect_dispatch
    if not expect_dispatch:
        assert temp_db.get_latest_digest_job(uid) is None, (
            'a deferred catch-up must not leave a job row behind')


def test_rows_a_dead_process_left_running_do_not_hold_catch_up(
        temp_db, monkeypatch, live_builds):
    """After a restart mid-wave, digest_jobs still says 'running' for the
    letters the old process was writing. Those are not live builds and
    must not block the catch-up that rescues the families they missed."""
    live_builds(0)
    for i in range(20):
        temp_db.create_digest_job(f'dead-{i}', trigger_source='scheduled')
    uid, hh = _missed_household(temp_db, monkeypatch, 'afterboot@example.com',
                                'g-ab')
    assert len(_run_catch_up(temp_db, monkeypatch, hh)) == 1


def test_a_hung_build_stops_counting_at_the_ceiling(live_builds, monkeypatch):
    import datetime as dt
    import job_liveness
    live_builds(3)
    later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(
        minutes=job_liveness.liveness_max_minutes() + 1)
    assert job_liveness.live_count() == 3
    assert job_liveness.live_count(now=later) == 0


@pytest.mark.parametrize('busy,expect_recover', [
    (0, True), (15, False)])
def test_recovery_waits_while_the_box_is_busy(monkeypatch, live_builds, busy,
                                              expect_recover):
    import digest_recovery
    live_builds(busy)
    monkeypatch.setattr(
        digest_recovery, 'assess',
        lambda db, email, now=None, force=False: {
            'email': email, 'recover': True, 'skip': '', 'attempts': 0,
            'user_id': 'u-rec', 'exhausted': False})

    class _DB:
        def create_digest_job(self, user_id, trigger_source=None):
            return 'job-1'

    sent = []
    verdict = digest_recovery.recover_one(
        _DB(), 'r@example.com',
        dispatch=lambda db, uid, jid: sent.append((uid, jid)))
    digest_recovery._in_flight.discard('u-rec')
    assert verdict['recover'] is expect_recover
    assert bool(sent) is expect_recover
    if not expect_recover:
        assert 'letters already being written' in verdict['skip']


def test_busy_recovery_tick_does_not_spend_the_run_now_token(
        monkeypatch, live_builds):
    import digest_recovery
    live_builds(15)
    monkeypatch.setattr(digest_recovery, 'recovery_enabled', lambda: True)
    spent = []
    monkeypatch.setattr(digest_recovery, 'run_now_requested',
                        lambda: spent.append(1) or True)
    out = digest_recovery.recovery_tick(object())
    assert spent == [], 'the token must not be read on a pass that waits'
    assert out['recovered'] == [] and 'waiting' in out


def test_recovery_owes_nothing_on_a_day_off(temp_db):
    import digest_recovery
    uid = temp_db.create_user('rdays@example.com', 'g-rd', 'R')
    hh_id = temp_db.get_user(uid)['household_id']
    with neutral_session(temp_db) as conn:
        conn.execute(
            "UPDATE households SET digest_days = 'weekdays', "
            "timezone = 'America/New_York' WHERE id = ?", (hh_id,))
    user = temp_db.get_user(uid)
    saturday = _dt.datetime(2026, 11, 14, 17, 0, tzinfo=pytz.utc)
    friday = _dt.datetime(2026, 11, 13, 17, 0, tzinfo=pytz.utc)
    assert digest_recovery.owed_a_letter_today(temp_db, user, saturday) is False
    assert digest_recovery.owed_a_letter_today(temp_db, user, friday) is True


def test_recovery_assess_skips_a_day_off_even_when_forced(temp_db,
                                                          monkeypatch):
    import digest_recovery
    uid = temp_db.create_user('rday2@example.com', 'g-rd2', 'R')
    monkeypatch.setattr(digest_recovery, '_intentionally_quiet',
                        lambda db, user: '')
    monkeypatch.setattr(digest_recovery, 'owed_a_letter_today',
                        lambda db, user, now: False)
    verdict = digest_recovery.assess(temp_db, 'rday2@example.com', force=True)
    assert verdict['recover'] is False
    assert verdict['skip'] == 'not one of their send days'


# --------------------------------------------------------------------- #
# 3. A partner is covered by the family's plan                           #
# --------------------------------------------------------------------- #

def _set(db, uid, **fields):
    """Billing columns are not on update_user's list; write them directly,
    as tests/test_household_billing.py does."""
    if not fields:
        return
    cols = ', '.join(f'{k} = ?' for k in fields)
    with neutral_session(db) as conn:
        conn.execute(f"UPDATE users SET {cols} WHERE id = ?",
                     (*fields.values(), uid))


def _pair(db, primary_fields, partner_email='partner@example.com'):
    primary = db.create_user('primary@example.com', 'g-prim', 'Prim')
    db.update_user(primary, onboarding_complete=1)
    _set(db, primary, **primary_fields)
    hh_id = db.get_user(primary)['household_id']
    partner = db.create_user(partner_email, 'g-part', 'Part')
    db.update_user(partner, household_id=hh_id, role='partner', is_active=1,
                   onboarding_complete=1)
    return primary, partner, hh_id


@pytest.mark.parametrize('fields,covered', [
    ({'stripe_customer_id': 'cus_1'}, True),
    ({'grandfathered': 1}, True),
    ({}, False),
])
def test_partner_is_covered_when_the_other_parent_passes_the_gate(
        temp_db, fields, covered):
    from auth import household_pays_for
    _, partner, _ = _pair(temp_db, fields)
    assert household_pays_for(temp_db, temp_db.get_user(partner)) is covered


def test_partner_is_not_covered_by_a_switched_off_parent(temp_db):
    from auth import household_pays_for
    primary, partner, _ = _pair(temp_db, {'stripe_customer_id': 'cus_1'})
    temp_db.update_user(primary, is_active=0)
    assert household_pays_for(temp_db, temp_db.get_user(partner)) is False


def test_solo_user_is_never_covered_by_themself(temp_db):
    from auth import household_pays_for
    uid = temp_db.create_user('solo@example.com', 'g-solo', 'Solo')
    assert household_pays_for(temp_db, temp_db.get_user(uid)) is False


def test_partner_reaches_the_dashboard_not_the_card_page(app, monkeypatch):
    from database import Database
    from flask import session
    import auth
    db = Database()
    _, partner, _ = _pair(db, {'stripe_customer_id': 'cus_1'})

    @auth.onboarding_required
    def _view():
        return 'dashboard'

    with app.test_request_context('/dashboard'):
        session['user_id'] = partner
        assert _view() == 'dashboard'


def test_unpaid_partner_still_meets_the_card_page(app, monkeypatch):
    from database import Database
    from flask import session
    import auth
    db = Database()
    _, partner, _ = _pair(db, {})

    @auth.onboarding_required
    def _view():
        return 'dashboard'

    with app.test_request_context('/dashboard'):
        session['user_id'] = partner
        resp = _view()
        assert resp != 'dashboard'
        assert '/billing/setup-required' in resp.headers['Location']


def test_card_page_sends_a_covered_partner_to_the_dashboard(app):
    from database import Database
    from flask import session
    import web_server
    db = Database()
    _, partner, _ = _pair(db, {'stripe_customer_id': 'cus_1'})
    with app.test_request_context('/billing/setup-required'):
        session['user_id'] = partner
        resp = web_server.billing_setup_required()
        assert resp.status_code == 302
        assert '/dashboard' in resp.headers['Location']


# --------------------------------------------------------------------- #
# 3b. Cancelling one member's plan                                       #
# --------------------------------------------------------------------- #

def _cancel(temp_db, monkeypatch, customer, sub):
    import billing
    monkeypatch.setattr(billing, 'Database', lambda: temp_db)
    billing._on_subscription_cancelled({'customer': customer, 'id': sub})


def test_partner_cancelling_a_mistaken_plan_keeps_the_family_on(
        temp_db, monkeypatch):
    primary, partner, hh_id = _pair(
        temp_db, {'stripe_customer_id': 'cus_p',
                  'stripe_subscription_id': 'sub_p'})
    _set(temp_db, partner, stripe_customer_id='cus_x',
         stripe_subscription_id='sub_x')
    _cancel(temp_db, monkeypatch, 'cus_x', 'sub_x')
    assert temp_db.fetch_household(hh_id)['is_active'] == 1
    assert temp_db.get_user(primary)['is_active'] == 1
    assert temp_db.get_user(partner)['is_active'] == 1
    assert temp_db.get_user(partner)['stripe_subscription_id'] is None
    assert temp_db.get_user(primary)['stripe_subscription_id'] == 'sub_p'


def test_grandfathered_parent_keeps_the_family_on(temp_db, monkeypatch):
    primary, partner, hh_id = _pair(temp_db, {'grandfathered': 1})
    _set(temp_db, partner, stripe_customer_id='cus_x',
         stripe_subscription_id='sub_x')
    _cancel(temp_db, monkeypatch, 'cus_x', 'sub_x')
    assert temp_db.fetch_household(hh_id)['is_active'] == 1


def test_last_paying_member_cancelling_switches_the_family_off(
        temp_db, monkeypatch):
    primary, partner, hh_id = _pair(
        temp_db, {'stripe_customer_id': 'cus_p',
                  'stripe_subscription_id': 'sub_p'})
    _cancel(temp_db, monkeypatch, 'cus_p', 'sub_p')
    assert temp_db.fetch_household(hh_id)['is_active'] == 0
    assert temp_db.get_user(primary)['is_active'] == 0
    assert temp_db.get_user(partner)['is_active'] == 0


def test_unreadable_members_still_switch_the_family_off(temp_db, monkeypatch):
    primary, partner, hh_id = _pair(
        temp_db, {'stripe_customer_id': 'cus_p',
                  'stripe_subscription_id': 'sub_p'})
    _set(temp_db, partner, stripe_subscription_id='sub_x')

    def _boom(_hh):
        raise RuntimeError('db blinked')

    monkeypatch.setattr(temp_db, 'fetch_active_users_for_household', _boom)
    _cancel(temp_db, monkeypatch, 'cus_p', 'sub_p')
    assert temp_db.fetch_household(hh_id)['is_active'] == 0


def test_unpaid_subscription_does_not_keep_the_family_on(temp_db,
                                                          monkeypatch):
    import billing
    primary, partner, hh_id = _pair(
        temp_db, {'stripe_customer_id': 'cus_p',
                  'stripe_subscription_id': 'sub_p'})
    _set(temp_db, partner, stripe_subscription_id='sub_unpaid')
    monkeypatch.setattr(billing, '_subscription_still_live',
                        lambda sub_id: sub_id != 'sub_unpaid')
    _cancel(temp_db, monkeypatch, 'cus_p', 'sub_p')
    assert temp_db.fetch_household(hh_id)['is_active'] == 0


def test_live_subscription_keeps_the_family_on(temp_db, monkeypatch):
    import billing
    primary, partner, hh_id = _pair(
        temp_db, {'stripe_customer_id': 'cus_p',
                  'stripe_subscription_id': 'sub_p'})
    _set(temp_db, partner, stripe_subscription_id='sub_live')
    monkeypatch.setattr(billing, '_subscription_still_live',
                        lambda sub_id: sub_id == 'sub_live')
    _cancel(temp_db, monkeypatch, 'cus_p', 'sub_p')
    assert temp_db.fetch_household(hh_id)['is_active'] == 1


def test_parent_mid_no_card_trial_keeps_the_family_on(temp_db, monkeypatch):
    import auth
    primary, partner, hh_id = _pair(temp_db, {})
    _set(temp_db, partner, stripe_customer_id='cus_x',
         stripe_subscription_id='sub_x')
    monkeypatch.setattr(auth, '_no_card_trial_open',
                        lambda member: member.get('id') == primary)
    _cancel(temp_db, monkeypatch, 'cus_x', 'sub_x')
    assert temp_db.fetch_household(hh_id)['is_active'] == 1


def test_stripe_says_unpaid_is_not_live(monkeypatch):
    import billing
    monkeypatch.setattr(billing.stripe.Subscription, 'retrieve',
                        lambda sub_id: {'status': 'unpaid'})
    assert billing._subscription_still_live('sub_1') is False
    monkeypatch.setattr(billing.stripe.Subscription, 'retrieve',
                        lambda sub_id: {'status': 'active'})
    assert billing._subscription_still_live('sub_1') is True


def test_stripe_error_keeps_a_subscription_live(monkeypatch):
    import billing

    def _boom(sub_id):
        raise RuntimeError('stripe down')

    monkeypatch.setattr(billing.stripe.Subscription, 'retrieve', _boom)
    assert billing._subscription_still_live('sub_1') is True
