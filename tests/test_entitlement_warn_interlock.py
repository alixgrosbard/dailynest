"""THE WARNING INTERLOCK (ENTITLEMENT_WARN_INTERLOCK, 2026-08-07).

The incident: ENTITLEMENT_ENFORCEMENT_ENABLED was on in production and
eleven customers had no digest for seven days. Ten of them had been
receiving digests happily -- 22 or 23 each -- right up to 29-31 July. They
did not churn and nothing broke; the switch turned them off. None of them
was told: TRIAL_ENDING_EMAIL_ENABLED was off and CRM_EMAILS_PAUSED was on,
and trial_ending_email_sent_at was NULL on all eleven. The email that
exists precisely so "the customer's first signal isn't the product going
quiet" had never been sent, and nothing in the code required it to be.

These tests pin the requirement:

  1. THE ONE THAT MATTERS -- a customer who was never warned STILL RECEIVES
     HER DIGEST with the interlock on, and is skipped with it off. Asserted
     on the SEND DECISION (did main.run_digest_for_household get called),
     not on any intermediate boolean.
  2. A warned customer is still correctly skipped, on either warning column.
  3. Flag OFF is byte-identical: same send decision, same telemetry rows,
     whether or not the customer was warned.
  4. Every failure mode fails open IN THE CUSTOMER'S FAVOUR (keep sending).
  5. The override is recorded, once per local day, and never silently.
  6. The missed-digest watchdog moves WITH the interlock: an account the
     interlock keeps sending to is not "deliberately skipped", so a real
     miss still alerts.

TIMEZONE DISCIPLINE (mirrors tests/test_entitlement_gate.py): no test pins
a calendar date or compares against the real wall clock.
"""

import os
import sqlite3
import sys
import uuid
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import entitlement
import missed_digest_watchdog as mdw
from database import Database


# --------------------------------------------------------------------------
# Fixtures / helpers (same shapes as tests/test_entitlement_gate.py)
# --------------------------------------------------------------------------

@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'interlock.db'))


@pytest.fixture(autouse=True)
def _flags_off(monkeypatch):
    """Every test states its own flag intent. Start from OFF so a stray env
    var in the developer's shell can't make these pass or fail."""
    monkeypatch.delenv('ENTITLEMENT_ENFORCEMENT_ENABLED', raising=False)
    monkeypatch.delenv('ENTITLEMENT_WARN_INTERLOCK', raising=False)


def _enforcement_on(monkeypatch):
    monkeypatch.setenv('ENTITLEMENT_ENFORCEMENT_ENABLED', '1')


def _interlock_on(monkeypatch):
    monkeypatch.setenv('ENTITLEMENT_WARN_INTERLOCK', '1')


def _iso(days_from_now):
    return (datetime.now() + timedelta(days=days_from_now)).isoformat()


def _mk_user(db, email=None, **overrides):
    email = email or f'u{uuid.uuid4().hex[:8]}@example.com'
    uid = db.create_user(email, 'g-' + uuid.uuid4().hex[:8], 'Test Parent')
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


def _expired_unwarned(db, email='never.told@example.com'):
    """One of the eleven, as measured: active, onboarded, trial long over, no
    Stripe anything, and NOT ONE of the two trial-ending notices ever sent."""
    uid = _mk_user(
        db, email,
        is_active=1, onboarding_complete=1, grandfathered=0,
        stripe_customer_id=None, stripe_subscription_id=None,
        trial_ends_at=_iso(-9),
        trial_ending_email_sent_at=None,
        trial_ending_final_email_sent_at=None,
    )
    return uid, _household_of(db, uid)


def _warn(db, uid, final=False):
    col = ('trial_ending_final_email_sent_at' if final
           else 'trial_ending_email_sent_at')
    conn = sqlite3.connect(str(db.db_path))
    conn.execute(f"UPDATE users SET {col} = ? WHERE id = ?",
                 (datetime.now().isoformat(), uid))
    conn.commit()
    conn.close()


def _events(db, uid, kind=None):
    conn = sqlite3.connect(str(db.db_path))
    if kind:
        rows = conn.execute(
            "SELECT kind, detail, severity FROM digest_quality_events "
            "WHERE user_id = ? AND kind = ?", (uid, kind)).fetchall()
    else:
        rows = conn.execute(
            "SELECT kind, detail, severity FROM digest_quality_events "
            "WHERE user_id = ? ORDER BY id", (uid,)).fetchall()
    conn.close()
    return rows


def _digest_jobs(db, uid):
    conn = sqlite3.connect(str(db.db_path))
    rows = conn.execute(
        "SELECT id, trigger_source FROM digest_jobs WHERE user_id = ?",
        (uid,)).fetchall()
    conn.close()
    return rows


def _scheduler(db):
    pytest.importorskip('apscheduler')
    from scheduler import MultiUserScheduler
    s = MultiUserScheduler.__new__(MultiUserScheduler)   # no TokenManager
    s.db = db
    return s


@pytest.fixture
def _billing_active(monkeypatch):
    import billing
    monkeypatch.setattr(billing, 'get_subscription_status',
                        lambda uid: {'status': 'active'})


@pytest.fixture
def _capture_run(monkeypatch):
    """THE send decision. Appended to iff a digest actually runs."""
    calls = []
    import main
    monkeypatch.setattr(main, 'run_digest_for_household',
                        lambda hh_id, job_id=None: calls.append(hh_id))
    return calls


# --------------------------------------------------------------------------
# 1. THE ONE THAT MATTERS
# --------------------------------------------------------------------------

class TestNeverWarnedStillGetsHerDigest:
    def test_unwarned_customer_is_skipped_with_the_interlock_off(
            self, db, monkeypatch, _billing_active, _capture_run):
        """Today's production behavior, and the incident: enforcement on,
        never warned, digest stops."""
        _enforcement_on(monkeypatch)
        uid, hh = _expired_unwarned(db)
        _scheduler(db)._run_household_digest(hh)

        assert _capture_run == []                       # no send
        assert _digest_jobs(db, uid) == []
        assert [r[0] for r in _events(db, uid)] == [entitlement.SKIP_KIND]

    def test_unwarned_customer_still_receives_with_the_interlock_on(
            self, db, monkeypatch, _billing_active, _capture_run):
        """THE ACCEPTANCE ARTIFACT. Same account, same enforcement flag, one
        more flag on: the digest goes out."""
        _enforcement_on(monkeypatch)
        _interlock_on(monkeypatch)
        uid, hh = _expired_unwarned(db)
        _scheduler(db)._run_household_digest(hh)

        assert _capture_run == [hh]                     # SENT
        assert len(_digest_jobs(db, uid)) == 1
        kinds = [r[0] for r in _events(db, uid)]
        assert entitlement.SKIP_KIND not in kinds       # not skipped
        assert kinds == [entitlement.OVERRIDE_KIND]     # and not silent

    def test_the_override_says_why_and_is_not_info_severity(
            self, db, monkeypatch, _billing_active, _capture_run):
        _enforcement_on(monkeypatch)
        _interlock_on(monkeypatch)
        uid, hh = _expired_unwarned(db)
        _scheduler(db)._run_household_digest(hh)

        (kind, detail, severity), = _events(db, uid)
        assert kind == entitlement.OVERRIDE_KIND
        assert 'never_warned' in detail
        assert hh in detail
        assert severity == 'warning'

    def test_the_customer_row_is_not_touched(self, db, monkeypatch,
                                             _billing_active, _capture_run):
        _enforcement_on(monkeypatch)
        _interlock_on(monkeypatch)
        uid, hh = _expired_unwarned(db)
        before = db.get_user(uid)
        _scheduler(db)._run_household_digest(hh)
        after = db.get_user(uid)
        assert after['is_active'] == before['is_active'] == 1
        assert after['trial_ends_at'] == before['trial_ends_at']
        assert after['trial_ending_email_sent_at'] is None


# --------------------------------------------------------------------------
# 2. A warned customer is still skipped -- the gate keeps working
# --------------------------------------------------------------------------

class TestWarnedCustomerIsStillSkipped:
    @pytest.mark.parametrize('final', [False, True])
    def test_warned_on_either_column_is_skipped(self, db, monkeypatch,
                                                _billing_active, _capture_run,
                                                final):
        _enforcement_on(monkeypatch)
        _interlock_on(monkeypatch)
        uid, hh = _expired_unwarned(db)
        _warn(db, uid, final=final)
        _scheduler(db)._run_household_digest(hh)

        assert _capture_run == []                       # skipped as designed
        assert [r[0] for r in _events(db, uid)] == [entitlement.SKIP_KIND]

    def test_a_warned_partner_warns_the_household(self, db, monkeypatch,
                                                  _billing_active,
                                                  _capture_run):
        """The household is the billing unit and the trial clock sits on
        whichever member's row carries it, so one warned member is the
        household warned."""
        _enforcement_on(monkeypatch)
        _interlock_on(monkeypatch)
        primary = _mk_user(db, 'p@x.com', onboarding_complete=1,
                           trial_ends_at=_iso(-30))
        hh = _household_of(db, primary)
        partner = _mk_user(db, 'q@x.com', trial_ends_at=_iso(-30),
                           household_id=hh, role='partner')
        _warn(db, partner)
        _scheduler(db)._run_household_digest(hh)
        assert _capture_run == []
        assert [r[0] for r in _events(db, primary)] == [entitlement.SKIP_KIND]

    def test_an_entitled_household_never_records_an_override(
            self, db, monkeypatch, _billing_active, _capture_run):
        """An ordinary paying send must not grow a telemetry row."""
        _enforcement_on(monkeypatch)
        _interlock_on(monkeypatch)
        uid = _mk_user(db, onboarding_complete=1,
                       stripe_subscription_id='sub_live')
        hh = _household_of(db, uid)
        _scheduler(db)._run_household_digest(hh)
        assert _capture_run == [hh]
        assert _events(db, uid) == []


# --------------------------------------------------------------------------
# 3. FLAG OFF IS BYTE-IDENTICAL -- the differential test
# --------------------------------------------------------------------------

class TestFlagOffIsByteIdentical:
    """A false byte-identical claim has shipped here before. This does not
    claim it: it runs the SAME two accounts (one warned, one not) through
    the whole scheduler path with the interlock off, and asserts the send
    decisions and the telemetry rows are indistinguishable -- i.e. warning
    state has zero effect on anything when the flag is unset."""

    def _run(self, db, monkeypatch, capture, warned):
        uid, hh = _expired_unwarned(db, email=f'{uuid.uuid4().hex[:6]}@x.com')
        if warned:
            _warn(db, uid)
        _scheduler(db)._run_household_digest(hh)
        return {'sent': hh in capture,
                'jobs': len(_digest_jobs(db, uid)),
                'events': [(k, s) for k, _d, s in _events(db, uid)]}

    def test_warning_state_changes_nothing_with_enforcement_on_interlock_off(
            self, db, monkeypatch, _billing_active, _capture_run):
        _enforcement_on(monkeypatch)
        unwarned = self._run(db, monkeypatch, _capture_run, warned=False)
        warned = self._run(db, monkeypatch, _capture_run, warned=True)
        assert unwarned == warned
        assert unwarned == {'sent': False, 'jobs': 0,
                            'events': [(entitlement.SKIP_KIND, 'info')]}

    def test_warning_state_changes_nothing_with_both_flags_off(
            self, db, monkeypatch, _billing_active, _capture_run):
        unwarned = self._run(db, monkeypatch, _capture_run, warned=False)
        warned = self._run(db, monkeypatch, _capture_run, warned=True)
        assert unwarned == warned
        assert unwarned == {'sent': True, 'jobs': 1, 'events': []}

    def test_interlock_alone_does_nothing_when_enforcement_is_off(
            self, db, monkeypatch, _billing_active, _capture_run):
        """The interlock constrains the gate; with the gate off it must not
        invent behavior of its own (no override rows for everybody)."""
        _interlock_on(monkeypatch)
        uid, hh = _expired_unwarned(db)
        _scheduler(db)._run_household_digest(hh)
        assert _capture_run == [hh]
        assert _events(db, uid) == []

    def test_predicate_is_unchanged_for_every_entitled_shape(self, db,
                                                             monkeypatch):
        _enforcement_on(monkeypatch)
        _interlock_on(monkeypatch)
        for state in ({'stripe_subscription_id': 'sub_live'},
                      {'grandfathered': 1},
                      {'trial_ends_at': _iso(4)}):
            uid = _mk_user(db, onboarding_complete=1, **state)
            assert entitlement.should_skip_send(
                db, uid, household_id=_household_of(db, uid)) is False


# --------------------------------------------------------------------------
# 4. Fail-open, always in the customer's favour
# --------------------------------------------------------------------------

class TestFailsOpenInTheCustomersFavour:
    def test_an_unreadable_warning_column_keeps_sending(self, db, monkeypatch,
                                                        _billing_active,
                                                        _capture_run):
        _enforcement_on(monkeypatch)
        _interlock_on(monkeypatch)
        uid, hh = _expired_unwarned(db)
        _warn(db, uid)          # she WAS warned, but we cannot read it
        monkeypatch.setattr(
            db, 'entitlement_warning_evidence',
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError('no column')))
        _scheduler(db)._run_household_digest(hh)
        assert _capture_run == [hh]      # error -> send, never go dark

    def test_a_none_evidence_result_keeps_sending(self, db, monkeypatch):
        _enforcement_on(monkeypatch)
        _interlock_on(monkeypatch)
        uid, hh = _expired_unwarned(db)
        _warn(db, uid)
        monkeypatch.setattr(db, 'entitlement_warning_evidence',
                            lambda *a, **k: None)
        assert entitlement.should_skip_send(db, uid, household_id=hh) is False

    def test_warning_evidence_helper_is_fail_open(self):
        class _Boom:
            def entitlement_warning_evidence(self, *a, **k):
                raise RuntimeError('nope')
        assert entitlement.warning_evidence(_Boom(), 'u') == (False, None)

    def test_override_record_never_raises_on_a_broken_db(self, monkeypatch):
        _enforcement_on(monkeypatch)
        _interlock_on(monkeypatch)

        class _Boom:
            def is_user_entitled(self, uid):
                raise RuntimeError('nope')
        assert entitlement.record_override_if_applicable(_Boom(), 'u') is False

    def test_a_failed_override_write_does_not_stop_the_send(
            self, db, monkeypatch, _billing_active, _capture_run):
        _enforcement_on(monkeypatch)
        _interlock_on(monkeypatch)
        uid, hh = _expired_unwarned(db)
        monkeypatch.setattr(
            db, 'log_quality_event',
            lambda **k: (_ for _ in ()).throw(RuntimeError('disk full')))
        _scheduler(db)._run_household_digest(hh)
        assert _capture_run == [hh]


# --------------------------------------------------------------------------
# 5. The override telemetry: recorded, deduped, read at call time
# --------------------------------------------------------------------------

class TestOverrideTelemetry:
    def test_repeated_passes_record_once_per_local_day(self, db, monkeypatch,
                                                       _billing_active,
                                                       _capture_run):
        """The catch-up loop runs every 30 minutes; undeduped this would be
        ~48 rows/day/user, which is how telemetry becomes noise."""
        _enforcement_on(monkeypatch)
        _interlock_on(monkeypatch)
        uid, hh = _expired_unwarned(db)
        for _ in range(5):
            _scheduler(db)._run_household_digest(hh)
        assert len(_events(db, uid, entitlement.OVERRIDE_KIND)) == 1
        assert len(_capture_run) == 5      # every one of them still SENT

    def test_the_override_carries_the_customer_email(self, db, monkeypatch,
                                                     _billing_active,
                                                     _capture_run):
        _enforcement_on(monkeypatch)
        _interlock_on(monkeypatch)
        uid, hh = _expired_unwarned(db, email='rollup.me@example.com')
        _scheduler(db)._run_household_digest(hh)
        conn = sqlite3.connect(str(db.db_path))
        (email,) = conn.execute(
            "SELECT user_email FROM digest_quality_events WHERE kind = ?",
            (entitlement.OVERRIDE_KIND,)).fetchone()
        conn.close()
        assert email == 'rollup.me@example.com'

    @pytest.mark.parametrize('raw,expected', [
        ('1', True), ('true', True), ('YES', True), ('on', True),
        ('0', False), ('false', False), ('', False), ('maybe', False),
    ])
    def test_flag_parsing(self, monkeypatch, raw, expected):
        monkeypatch.setenv('ENTITLEMENT_WARN_INTERLOCK', raw)
        assert entitlement.warn_interlock_enabled() is expected

    def test_flag_is_read_at_call_time(self, db, monkeypatch):
        _enforcement_on(monkeypatch)
        uid, hh = _expired_unwarned(db)
        assert entitlement.should_skip_send(db, uid, household_id=hh) is True
        _interlock_on(monkeypatch)
        assert entitlement.should_skip_send(db, uid, household_id=hh) is False
        monkeypatch.delenv('ENTITLEMENT_WARN_INTERLOCK')
        assert entitlement.should_skip_send(db, uid, household_id=hh) is True


# --------------------------------------------------------------------------
# 6. The watchdog moves WITH the interlock
# --------------------------------------------------------------------------

class TestWatchdogStaysConsistent:
    """missed_digest_watchdog suppresses its alert for a household the
    scheduler DELIBERATELY skipped. If the interlock makes us send, the
    suppression must lift -- otherwise a genuine send failure on one of
    these accounts is silent for a second time."""

    def test_unwarned_account_is_not_treated_as_deliberately_skipped(
            self, db, monkeypatch):
        _enforcement_on(monkeypatch)
        _interlock_on(monkeypatch)
        uid, hh = _expired_unwarned(db)
        assert mdw._entitlement_skipped(db, uid, household_id=hh) is False

    def test_warned_account_is_still_treated_as_deliberately_skipped(
            self, db, monkeypatch):
        _enforcement_on(monkeypatch)
        _interlock_on(monkeypatch)
        uid, hh = _expired_unwarned(db)
        _warn(db, uid)
        assert mdw._entitlement_skipped(db, uid, household_id=hh) is True


# --------------------------------------------------------------------------
# 7. The evidence predicate itself
# --------------------------------------------------------------------------

class TestWarningEvidence:
    def test_no_notice_is_not_warned(self, db):
        uid, hh = _expired_unwarned(db)
        assert entitlement.warning_evidence(db, uid, hh) == (False, None)

    def test_the_newest_of_the_two_columns_wins(self, db):
        uid, hh = _expired_unwarned(db)
        conn = sqlite3.connect(str(db.db_path))
        conn.execute("UPDATE users SET trial_ending_email_sent_at = ?, "
                     "trial_ending_final_email_sent_at = ? WHERE id = ?",
                     ('2026-07-01T00:00:00', '2026-07-04T00:00:00', uid))
        conn.commit()
        conn.close()
        warned, at = entitlement.warning_evidence(db, uid, hh)
        assert warned is True
        assert at.startswith('2026-07-04')

    def test_an_inactive_member_does_not_warn_the_household(self, db):
        primary = _mk_user(db, 'p2@x.com', onboarding_complete=1,
                           trial_ends_at=_iso(-30))
        hh = _household_of(db, primary)
        gone = _mk_user(db, 'gone@x.com', household_id=hh, role='partner',
                        is_active=0)
        _warn(db, gone)
        assert entitlement.warning_evidence(db, primary, hh)[0] is False
