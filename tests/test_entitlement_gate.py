"""Entitlement send gate (2026-07-29, Richard Brummer incident).

A customer whose trial expired months ago, with no Stripe customer and no
subscription, kept receiving scheduled digests (16 of them) until he emailed
the founder to ask us to stop. Fleet-wide: 14 accounts in that state, several
30+ digests past expiry. Root cause: the scheduler builds sends from
`is_active = 1` with no entitlement check, while the CORRECT predicate had
existed all along inside the win-back segment query.

These tests pin four things:
  1. ONE definition of "entitled" — the win-back query and the send-path gate
     build their SQL from the same template (no second, drifting copy).
  2. The gate matrix: paying / grandfathered / in-trial all still send;
     expired-trial-no-subscription and NULL-trial-no-subscription do not
     (when the flag is on).
  3. Flag OFF is byte-identical to today: everyone with is_active=1 sends.
  4. The B3 missed-digest watchdog does NOT alert on a deliberately
     entitlement-skipped household — otherwise flipping the flag would turn
     the fix into 14 daily false alarms.

TIMEZONE DISCIPLINE (mirrors tests/test_missed_digest_watchdog.py): no test
pins a calendar date or compares against the real wall clock; synthetic
"now" values are built from today's computed local date and injected.
"""

import os
import sqlite3
import sys
import uuid
from datetime import datetime, time, timedelta

import pytest
import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import entitlement
import missed_digest_watchdog as mdw
from database import Database


# --------------------------------------------------------------------------
# Fixtures / helpers
# --------------------------------------------------------------------------

@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'entitlement.db'))


@pytest.fixture(autouse=True)
def _flag_off(monkeypatch):
    """Every test states its own flag intent explicitly. Start from OFF so a
    stray env var in the developer's shell can't make these pass/fail."""
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)


def _flag_on(monkeypatch):
    monkeypatch.setenv('ENTITLEMENT_ENFORCEMENT_ENABLED', '1')


def _iso(days_from_now):
    """auth.py stores trial_ends_at as `datetime.now().isoformat()`."""
    return (datetime.now() + timedelta(days=days_from_now)).isoformat()


def _mk_user(db, email=None, **overrides):
    """Create a user (auto-creates their solo household) and apply raw column
    overrides so we can reproduce exact production states."""
    email = email or f'u{uuid.uuid4().hex[:8]}@example.com'
    uid = db.create_user(email, 'g-' + uuid.uuid4().hex[:8], 'Test Parent')
    # Connected inbox: every real account has one, and household_is_onboarded
    # requires it alongside onboarding_complete since 2026-07-31 (email-first
    # signup). Without it these households read as never-connected and the
    # scheduler/watchdog skip them before the entitlement gate is ever reached.
    db.upsert_user_tokens(uid, 'access-tok', 'refresh-tok')
    if overrides:
        conn = sqlite3.connect(str(db.db_path))
        sets = ', '.join(f"{k} = ?" for k in overrides)
        conn.execute(f"UPDATE users SET {sets} WHERE id = ?",
                     (*overrides.values(), uid))
        conn.commit()
        conn.close()
    return uid


def _household_of(db, uid):
    return db.get_user(uid).get('household_id')


# ---- THE ACCEPTANCE FIXTURE: Richard's exact production state -------------

def _richard(db):
    """rjbrummer@gmail.com as measured in prod on 2026-07-29:
    is_active=1, stripe_customer_id NULL, stripe_subscription_id NULL,
    not grandfathered, trial_ends_at long past -> status 'trial_expired'.
    Onboarded, so the scheduler really does schedule + run him today."""
    uid = _mk_user(
        db, 'richard@example.com',
        is_active=1,
        onboarding_complete=1,
        grandfathered=0,
        stripe_customer_id=None,
        stripe_subscription_id=None,
        trial_ends_at=_iso(-120),
        # His trial ended 120 days ago, so the account long predates any
        # of today's slots. Matters since the catch-up account-age guard
        # (2026-08-30): an account created mid-test reads as newer than a
        # midnight digest slot and is correctly not "catch-up-able".
        created_at=_iso(-150),
    )
    return uid, _household_of(db, uid)


def _quality_events(db, uid, kind=entitlement.SKIP_KIND):
    conn = sqlite3.connect(str(db.db_path))
    rows = conn.execute(
        "SELECT kind, detail, severity FROM digest_quality_events "
        "WHERE user_id = ? AND kind = ?", (uid, kind)).fetchall()
    conn.close()
    return rows


def _digest_jobs(db, uid):
    conn = sqlite3.connect(str(db.db_path))
    rows = conn.execute(
        "SELECT status, trigger_source FROM digest_jobs WHERE user_id = ?",
        (uid,)).fetchall()
    conn.close()
    return rows


# --------------------------------------------------------------------------
# 1. ONE definition of "entitled"
# --------------------------------------------------------------------------

class TestSingleDefinition:
    def test_predicate_text_is_generated_not_hardcoded(self):
        sql = entitlement.entitled_sql('u', 'sqlite')
        assert 'u.stripe_subscription_id IS NOT NULL' in sql
        assert 'u.grandfathered = 1' in sql
        assert 'u.trial_ends_at IS NOT NULL' in sql
        assert "u.trial_ends_at > datetime('now')" in sql
        assert sql.startswith('(') and sql.endswith(')')

    def test_alias_is_honored(self):
        assert 'users.grandfathered = 1' in entitlement.entitled_sql('users')

    def test_postgres_dialect_differs_only_in_the_clock(self):
        lite = entitlement.entitled_sql('u', 'sqlite')
        pg = entitlement.entitled_sql('u', 'postgres')
        assert lite.replace("datetime('now')", "(NOW() AT TIME ZONE 'UTC')") == pg

    def test_unknown_dialect_raises_rather_than_guessing(self):
        with pytest.raises(ValueError):
            entitlement.entitled_sql('u', 'mysql')

    @pytest.mark.parametrize('module_name', ['database', 'database_pg'])
    def test_no_second_copy_of_the_predicate_survives(self, module_name):
        """The whole point of the extraction: the send path and the win-back
        segment must not be able to drift. The template's OUTPUT never appears
        in either backend's source (it's f-string interpolated), so a literal
        trial/grandfathered test in the SQL there is a hand-written second
        copy. A future one fails here."""
        import importlib
        mod = importlib.import_module(module_name)
        src = open(mod.__file__).read()
        for copied in ("OR grandfathered = 1", "OR u.grandfathered = 1",
                       "trial_ends_at > datetime('now')",
                       "trial_ends_at > (NOW() AT TIME ZONE 'UTC')"):
            assert copied not in src, (
                f"{module_name}.py hardcodes the entitlement predicate "
                f"({copied!r}) — build it from entitlement.entitled_sql()")


# --------------------------------------------------------------------------
# 2. is_user_entitled matrix
# --------------------------------------------------------------------------

class TestIsUserEntitled:
    def test_paying_subscriber_is_entitled(self, db):
        uid = _mk_user(db, stripe_subscription_id='sub_123')
        assert db.is_user_entitled(uid) is True

    def test_grandfathered_is_entitled(self, db):
        uid = _mk_user(db, grandfathered=1, trial_ends_at=_iso(-400))
        assert db.is_user_entitled(uid) is True

    def test_in_trial_is_entitled(self, db):
        uid = _mk_user(db, trial_ends_at=_iso(5))
        assert db.is_user_entitled(uid) is True

    def test_expired_trial_no_subscription_is_not_entitled(self, db):
        uid = _mk_user(db, trial_ends_at=_iso(-30))
        assert db.is_user_entitled(uid) is False

    def test_null_trial_ends_at_no_subscription_is_not_entitled(self, db):
        uid = _mk_user(db, trial_ends_at=None)
        assert db.is_user_entitled(uid) is False

    def test_null_trial_ends_at_with_subscription_is_entitled(self, db):
        """NULL trial date must never make a paying customer look unentitled."""
        uid = _mk_user(db, trial_ends_at=None, stripe_subscription_id='sub_9')
        assert db.is_user_entitled(uid) is True

    def test_unknown_user_fails_open(self, db):
        assert db.is_user_entitled('no-such-user') is True

    def test_db_error_fails_open(self, db, monkeypatch):
        def _boom(*a, **k):
            raise sqlite3.OperationalError('disk go away')
        monkeypatch.setattr(db, '_connection', _boom)
        assert db.is_user_entitled('anything') is True

    def test_richard_is_not_entitled(self, db):
        uid, _ = _richard(db)
        assert db.is_user_entitled(uid) is False


class TestIsHouseholdEntitled:
    """The household is the billing unit. A paired household's subscription
    can sit on EITHER member's row, so a primary-only check could take a
    paying household dark."""

    def _pair(self, db):
        """Primary (expired trial) + partner, sharing one household."""
        primary = _mk_user(db, 'primary@x.com', trial_ends_at=_iso(-60))
        hh = _household_of(db, primary)
        partner = _mk_user(db, 'partner@x.com', trial_ends_at=_iso(-60),
                           household_id=hh, role='partner')
        return primary, partner, hh

    def test_solo_expired_household_is_not_entitled(self, db):
        uid, hh = _richard(db)
        assert db.is_household_entitled(hh) is False

    def test_solo_paying_household_is_entitled(self, db):
        uid = _mk_user(db, stripe_subscription_id='sub_1')
        assert db.is_household_entitled(_household_of(db, uid)) is True

    def test_partner_subscription_keeps_the_household_entitled(self, db):
        primary, partner, hh = self._pair(db)
        assert db.is_user_entitled(primary) is False       # primary alone: no
        db.update_user_billing(partner, stripe_subscription_id='sub_partner')
        assert db.is_household_entitled(hh) is True        # household: yes

    def test_subscription_mirrored_onto_the_household_row_counts(self, db):
        """backfill_households mirrors a member's sub onto households; an
        admin merge can leave it there alone. Widest signal wins."""
        uid, hh = _richard(db)
        conn = sqlite3.connect(str(db.db_path))
        conn.execute("UPDATE households SET stripe_subscription_id = 'sub_hh' "
                     "WHERE id = ?", (hh,))
        conn.commit()
        conn.close()
        assert db.is_household_entitled(hh) is True

    def test_inactive_entitled_member_does_not_keep_it_alive(self, db):
        primary, partner, hh = self._pair(db)
        conn = sqlite3.connect(str(db.db_path))
        conn.execute("UPDATE users SET is_active = 0, "
                     "stripe_subscription_id = 'sub_old' WHERE id = ?",
                     (partner,))
        conn.commit()
        conn.close()
        assert db.is_household_entitled(hh) is False

    def test_unknown_household_fails_open(self, db):
        assert db.is_household_entitled('no-such-household') is True

    def test_db_error_fails_open(self, db, monkeypatch):
        monkeypatch.setattr(db, '_connection',
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError('x')))
        assert db.is_household_entitled('anything') is True


# --------------------------------------------------------------------------
# 3. should_skip_send — the flag
# --------------------------------------------------------------------------

class TestShouldSkipSend:
    def test_flag_off_never_skips_even_for_expired(self, db):
        uid, _ = _richard(db)
        assert entitlement.should_skip_send(db, uid) is False

    def test_flag_on_skips_expired(self, db, monkeypatch):
        _flag_on(monkeypatch)
        uid, _ = _richard(db)
        assert entitlement.should_skip_send(db, uid) is True

    def test_flag_on_keeps_entitled(self, db, monkeypatch):
        _flag_on(monkeypatch)
        for kwargs in ({'stripe_subscription_id': 'sub_1'},
                       {'grandfathered': 1},
                       {'trial_ends_at': _iso(3)}):
            uid = _mk_user(db, **kwargs)
            assert entitlement.should_skip_send(db, uid) is False

    @pytest.mark.parametrize('raw,expected', [
        ('1', True), ('true', True), ('TRUE', True), ('yes', True),
        ('on', True), (' On ', True),
        ('0', False), ('false', False), ('', False), ('maybe', False),
    ])
    def test_flag_parsing(self, monkeypatch, raw, expected):
        monkeypatch.setenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raw)
        assert entitlement.enforcement_enabled() is expected

    def test_flag_is_read_at_call_time(self, db, monkeypatch):
        uid, _ = _richard(db)
        assert entitlement.should_skip_send(db, uid) is False
        _flag_on(monkeypatch)
        assert entitlement.should_skip_send(db, uid) is True
        monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED')
        assert entitlement.should_skip_send(db, uid) is False

    def test_gate_fails_open_when_the_read_raises(self, db, monkeypatch):
        _flag_on(monkeypatch)

        class _Boom:
            def is_user_entitled(self, uid):
                raise RuntimeError('nope')

            def is_household_entitled(self, hh):
                raise RuntimeError('nope')
        assert entitlement.should_skip_send(_Boom(), 'x') is False
        assert entitlement.should_skip_send(_Boom(), 'x', household_id='h') is False

    def test_household_id_routes_to_the_household_check(self, db, monkeypatch):
        _flag_on(monkeypatch)
        uid, hh = _richard(db)
        assert entitlement.should_skip_send(db, uid, household_id=hh) is True
        # A subscription anywhere in the household keeps the send.
        conn = sqlite3.connect(str(db.db_path))
        conn.execute("UPDATE households SET stripe_subscription_id = 'sub_hh' "
                     "WHERE id = ?", (hh,))
        conn.commit()
        conn.close()
        assert entitlement.should_skip_send(db, uid, household_id=hh) is False
        assert entitlement.should_skip_send(db, uid) is True   # user-level still no


# --------------------------------------------------------------------------
# 4. record_skip — the skip is never silent, and never spams
# --------------------------------------------------------------------------

class TestRecordSkip:
    def test_records_one_row_with_a_clear_reason(self, db):
        uid, hh = _richard(db)
        assert entitlement.record_skip(db, uid, household_id=hh,
                                       timezone_str='America/New_York',
                                       user_email='richard@example.com') is True
        rows = _quality_events(db, uid)
        assert len(rows) == 1
        kind, detail, severity = rows[0]
        assert kind == 'digest_skipped_unentitled'
        assert 'not_entitled' in detail
        assert hh in detail
        assert severity == 'info'

    def test_deduped_to_one_row_per_local_day(self, db):
        """The catch-up loop runs every 30 minutes; without dedup this would
        be ~48 rows/day/user."""
        uid, hh = _richard(db)
        for _ in range(5):
            entitlement.record_skip(db, uid, household_id=hh,
                                    timezone_str='America/New_York')
        assert len(_quality_events(db, uid)) == 1

    def test_never_raises_on_a_broken_db(self):
        class _Boom:
            def has_quality_event_since(self, *a, **k):
                raise RuntimeError('nope')
        assert entitlement.record_skip(_Boom(), 'u') is False

    def test_writes_even_when_the_dedup_read_fails(self, db, monkeypatch):
        """A recorded skip matters more than a duplicate-free table."""
        uid, hh = _richard(db)
        monkeypatch.setattr(db, 'has_quality_event_since',
                            lambda *a, **k: None)   # fail-soft None
        assert entitlement.record_skip(db, uid, household_id=hh) is True
        assert len(_quality_events(db, uid)) == 1

    def test_does_not_touch_the_user_row(self, db):
        uid, hh = _richard(db)
        before = db.get_user(uid)
        entitlement.record_skip(db, uid, household_id=hh)
        after = db.get_user(uid)
        assert after['is_active'] == before['is_active'] == 1
        assert after['trial_ends_at'] == before['trial_ends_at']
        assert after['stripe_subscription_id'] is None


# --------------------------------------------------------------------------
# 5. Scheduler send path — the acceptance artifact
# --------------------------------------------------------------------------

def _scheduler(db):
    pytest.importorskip('apscheduler')
    from scheduler import MultiUserScheduler
    s = MultiUserScheduler.__new__(MultiUserScheduler)   # no TokenManager
    s.db = db
    return s


@pytest.fixture
def _billing_active(monkeypatch):
    """billing.get_subscription_status builds its own Database() against the
    default path — keep these hermetic. 'active' here means "not the explicit
    Stripe cancellation", which is all the scheduler's existing gate checks;
    the entitlement gate is what we're actually exercising."""
    import billing
    monkeypatch.setattr(billing, 'get_subscription_status',
                        lambda uid: {'status': 'active'})


@pytest.fixture
def _capture_run(monkeypatch):
    calls = []
    import main
    monkeypatch.setattr(main, 'run_digest_for_household',
                        lambda hh_id, job_id=None, **_kwargs: calls.append(hh_id))
    return calls


class TestScheduledSendPath:
    def test_scheduler_threads_its_known_trigger_into_the_pipeline(
            self, db, monkeypatch, _billing_active):
        _uid, hh = _richard(db)
        seen = {}
        import main

        def capture(household_id, job_id=None, **kwargs):
            seen.update({
                'household_id': household_id,
                'job_id': job_id,
                'trigger': kwargs.get('_job_trigger_source'),
            })

        monkeypatch.setattr(main, 'run_digest_for_household', capture)
        _scheduler(db)._run_household_digest(hh)

        assert seen['household_id'] == hh
        assert seen['job_id']
        assert seen['trigger'] == 'scheduled'

    def test_richard_still_receives_with_flag_off(self, db, _billing_active,
                                                  _capture_run):
        """ACCEPTANCE: flag OFF = today's behavior, byte-identical."""
        uid, hh = _richard(db)
        _scheduler(db)._run_household_digest(hh)
        assert _capture_run == [hh]
        assert len(_digest_jobs(db, uid)) == 1
        assert _quality_events(db, uid) == []

    def test_richard_is_skipped_with_flag_on(self, db, monkeypatch,
                                             _billing_active, _capture_run):
        """ACCEPTANCE: flag ON = skipped, recorded, nothing mutated."""
        _flag_on(monkeypatch)
        uid, hh = _richard(db)
        _scheduler(db)._run_household_digest(hh)

        assert _capture_run == []                       # no send
        assert _digest_jobs(db, uid) == []              # gated BEFORE job row
        rows = _quality_events(db, uid)
        assert len(rows) == 1 and rows[0][0] == 'digest_skipped_unentitled'
        assert 'not_entitled' in rows[0][1]

        user = db.get_user(uid)                          # untouched
        assert user['is_active'] == 1
        assert user['stripe_subscription_id'] is None

    @pytest.mark.parametrize('state', [
        {'stripe_subscription_id': 'sub_live'},
        {'grandfathered': 1},
        {'trial_ends_at': _iso(4)},
    ])
    def test_entitled_users_still_send_with_flag_on(self, db, monkeypatch,
                                                    _billing_active,
                                                    _capture_run, state):
        _flag_on(monkeypatch)
        uid = _mk_user(db, onboarding_complete=1, **state)
        hh = _household_of(db, uid)
        _scheduler(db)._run_household_digest(hh)
        assert _capture_run == [hh]
        assert len(_digest_jobs(db, uid)) == 1

    def test_gate_fails_open_on_error(self, db, monkeypatch, _billing_active,
                                      _capture_run):
        """An entitlement read that blows up must SEND, not go dark."""
        _flag_on(monkeypatch)
        uid, hh = _richard(db)
        monkeypatch.setattr(db, 'is_household_entitled',
                            lambda _hh: (_ for _ in ()).throw(RuntimeError('x')))
        _scheduler(db)._run_household_digest(hh)
        assert _capture_run == [hh]

    def test_paired_household_paying_via_the_partner_still_sends(
            self, db, monkeypatch, _billing_active, _capture_run):
        """The failure this would otherwise cause is the worst one available:
        taking a PAYING household dark."""
        _flag_on(monkeypatch)
        primary = _mk_user(db, 'p@x.com', onboarding_complete=1,
                           trial_ends_at=_iso(-60))
        hh = _household_of(db, primary)
        partner = _mk_user(db, 'q@x.com', trial_ends_at=_iso(-60),
                           household_id=hh, role='partner',
                           stripe_subscription_id='sub_partner')
        _scheduler(db)._run_household_digest(hh)
        assert _capture_run == [hh]
        assert _quality_events(db, primary) == []


class TestCatchUpPath:
    """Catch-up must not be a back door around the gate — and must not spam
    telemetry, since it runs every 30 minutes."""

    def _household_row(self, db, hh):
        return db.fetch_household(hh)

    def _run_catchup(self, db, hh, monkeypatch):
        import main
        monkeypatch.setattr(main, 'run_digest_for_household',
                            lambda hh_id, job_id=None, **_kwargs: None)
        row = dict(self._household_row(db, hh))
        # Force "the scheduled time has passed" so catch-up is eligible.
        row['digest_time'] = '00:01'
        _scheduler(db)._catch_up_missed_household_digests([row])

    def test_catch_up_fires_with_flag_off(self, db, monkeypatch,
                                          _billing_active):
        uid, hh = _richard(db)
        self._run_catchup(db, hh, monkeypatch)
        assert len(_digest_jobs(db, uid)) == 1
        assert _digest_jobs(db, uid)[0][1] == 'catch_up'

    def test_catch_up_skips_with_flag_on(self, db, monkeypatch,
                                         _billing_active):
        _flag_on(monkeypatch)
        uid, hh = _richard(db)
        self._run_catchup(db, hh, monkeypatch)
        assert _digest_jobs(db, uid) == []
        assert len(_quality_events(db, uid)) == 1

    def test_repeated_catch_up_passes_record_once(self, db, monkeypatch,
                                                  _billing_active):
        _flag_on(monkeypatch)
        uid, hh = _richard(db)
        for _ in range(4):
            self._run_catchup(db, hh, monkeypatch)
        assert len(_quality_events(db, uid)) == 1


# --------------------------------------------------------------------------
# 6. Watchdog interaction — the fix must not read as an outage
# --------------------------------------------------------------------------

def _local_today_at(tz_str, hour, minute=0):
    tz = pytz.timezone(tz_str)
    today = datetime.now(tz).date()
    return tz.localize(datetime.combine(today, time(hour, minute)))


class _Capture:
    def __init__(self):
        self.calls = []

    def __call__(self, subject, body):
        self.calls.append((subject, body))


@pytest.fixture(autouse=True)
def _no_stripe_in_watchdog(monkeypatch):
    monkeypatch.setattr(mdw, '_billing_canceled', lambda uid: False)


def _shape_household(db, hh, digest_time='07:00', tz='America/New_York'):
    conn = sqlite3.connect(str(db.db_path))
    conn.execute(
        "UPDATE households SET digest_time = ?, timezone = ?, "
        "digest_frequency = 'daily', digest_days = 'everyday', "
        "created_at = '2020-01-01 00:00:00' WHERE id = ?",
        (digest_time, tz, hh))
    conn.commit()
    conn.close()


class TestWatchdogDoesNotFalseAlarm:
    def test_entitlement_skipped_household_is_not_alerted(self, db, monkeypatch):
        """THE key interaction: with enforcement on, an unentitled household
        has no success row BY DESIGN. Alerting on it would turn the fix into
        14 daily false alarms."""
        _flag_on(monkeypatch)
        uid, hh = _richard(db)
        _shape_household(db, hh)
        now = _local_today_at('America/New_York', 12)   # well past 07:00 + grace
        cap = _Capture()

        out = mdw.check_missed_digests(db, now_utc=now.astimezone(pytz.utc),
                                       send_alert_fn=cap, enabled=True)

        assert out['missed'] == []
        assert out['alerts_sent'] == 0
        assert out['skipped'].get('not_entitled') == 1
        assert cap.calls == []
        assert _quality_events(db, uid, mdw.ALERT_KIND) == []

    def test_same_household_still_alerts_with_flag_off(self, db):
        """Flag OFF: the scheduler WOULD have sent, so a missing digest is a
        real miss and the watchdog behaves exactly as it does today."""
        uid, hh = _richard(db)
        _shape_household(db, hh)
        now = _local_today_at('America/New_York', 12)
        cap = _Capture()

        out = mdw.check_missed_digests(db, now_utc=now.astimezone(pytz.utc),
                                       send_alert_fn=cap, enabled=True)

        assert len(out['missed']) == 1
        assert out['missed'][0]['primary_user_id'] == uid
        assert out['alerts_sent'] == 1
        assert len(cap.calls) == 1

    def test_entitled_household_still_alerts_with_flag_on(self, db, monkeypatch):
        """The gate must not over-suppress: a paying customer who went dark
        is still the exact case this watchdog exists for."""
        _flag_on(monkeypatch)
        uid = _mk_user(db, onboarding_complete=1, stripe_subscription_id='sub_x')
        hh = _household_of(db, uid)
        _shape_household(db, hh)
        now = _local_today_at('America/New_York', 12)
        cap = _Capture()

        out = mdw.check_missed_digests(db, now_utc=now.astimezone(pytz.utc),
                                       send_alert_fn=cap, enabled=True)

        assert len(out['missed']) == 1
        assert out['missed'][0]['primary_user_id'] == uid
        assert out['alerts_sent'] == 1

    def test_watchdog_entitlement_check_fails_open(self, db, monkeypatch):
        """A broken entitlement read must KEEP the alert, not silence it."""
        _flag_on(monkeypatch)
        uid, hh = _richard(db)
        _shape_household(db, hh)
        monkeypatch.setattr(db, 'is_household_entitled',
                            lambda _hh: (_ for _ in ()).throw(RuntimeError('x')))
        monkeypatch.setattr(entitlement, 'should_skip_send',
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError('x')))
        now = _local_today_at('America/New_York', 12)
        cap = _Capture()

        out = mdw.check_missed_digests(db, now_utc=now.astimezone(pytz.utc),
                                       send_alert_fn=cap, enabled=True)
        assert len(out['missed']) == 1
        assert out['alerts_sent'] == 1


# --------------------------------------------------------------------------
# 7. Win-back query behavior unchanged after the helper extraction
# --------------------------------------------------------------------------

class TestWinbackUnchanged:
    def _emails(self, db):
        seg = db.disengaged_winback_segment(days_back=21, exclude_emails=set())
        return {r['email'] for r in seg['segment']}

    def test_includes_paying_grandfathered_and_in_trial(self, db):
        paying = _mk_user(db, 'paying@x.com', stripe_subscription_id='sub_1')
        gf = _mk_user(db, 'gf@x.com', grandfathered=1)
        trial = _mk_user(db, 'trial@x.com', trial_ends_at=_iso(7))
        got = self._emails(db)
        assert {'paying@x.com', 'gf@x.com', 'trial@x.com'} <= got
        assert all(db.is_user_entitled(u) for u in (paying, gf, trial))

    def test_excludes_expired_trial_and_null_trial(self, db):
        _mk_user(db, 'expired@x.com', trial_ends_at=_iso(-10))
        _mk_user(db, 'nulltrial@x.com', trial_ends_at=None)
        got = self._emails(db)
        assert 'expired@x.com' not in got
        assert 'nulltrial@x.com' not in got

    def test_excludes_inactive_users(self, db):
        _mk_user(db, 'gone@x.com', is_active=0, stripe_subscription_id='sub_2')
        assert 'gone@x.com' not in self._emails(db)

    def test_exclude_emails_still_honored(self, db):
        _mk_user(db, 'founder@x.com', stripe_subscription_id='sub_3')
        seg = db.disengaged_winback_segment(days_back=21,
                                            exclude_emails={'founder@x.com'})
        assert 'founder@x.com' not in {r['email'] for r in seg['segment']}
