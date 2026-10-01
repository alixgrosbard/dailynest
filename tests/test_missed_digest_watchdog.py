"""Missed-digest watchdog (brief B3): expected-send computation across
timezones, alert firing, one-per-household-per-day dedup, partner-role
no-false-alarm, shadow (flag off) mode, and fail-softness.

TIMEZONE DISCIPLINE (mistakes-ledger M3): no test pins a calendar date and
none compares against the real wall clock. Every test builds a synthetic
"now" from TODAY'S COMPUTED date in the household's own timezone at an
explicit hour, injects it into check_missed_digests, and writes
digest_jobs.created_at explicitly relative to that same anchor. Nothing
here rots at midnight or across DST because the code under test only ever
sees the injected clock and the explicitly-written timestamps.
"""

import sqlite3
from tests.neutral_db import connect as neutral_connect
from datetime import datetime, time, timedelta

import pytest
import pytz

import missed_digest_watchdog as mdw


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def _local_today_at(tz_str: str, hour: int, minute: int = 0) -> datetime:
    """Aware local datetime: today's COMPUTED date in tz at hour:minute."""
    tz = pytz.timezone(tz_str)
    today = datetime.now(tz).date()
    return tz.localize(datetime.combine(today, time(hour, minute)))


def _utc(dt: datetime) -> datetime:
    return dt.astimezone(pytz.utc)


def _utc_str(dt: datetime) -> str:
    return _utc(dt).strftime('%Y-%m-%d %H:%M:%S')


_FAR_PAST_CREATED_AT = '2020-01-01 00:00:00'  # always before any synthetic "now"


def _mk_household(db, email, digest_time='07:00', tz='America/New_York',
                  freq='daily', days='everyday', onboarded=True,
                  created_at_utc=None):
    """Create a user (auto-creates their solo household) and shape the
    household row's schedule fields.

    The user is stamped as IN-TRIAL (trial_ends_at 30 days out) because
    that's what auth.py does for every real signup, and because these tests
    are all about households that SHOULD have received a digest. Without it
    the fixture describes an unentitled account, which the entitlement send
    gate (entitlement.py, 2026-07-29) deliberately skips — the watchdog then
    correctly abstains and every assertion here would be testing the wrong
    thing whenever ENTITLEMENT_ENFORCEMENT_ENABLED is on.

    households.created_at is explicitly backdated to a fixed far-past
    sentinel by default (rather than left as whatever the real wall clock
    was when the test ran) so the not_yet_a_customer_at_expected_time check
    can never accidentally fire depending on what time of day the suite
    runs — same TIMEZONE DISCIPLINE rule as the rest of this file. Pass
    created_at_utc (an aware datetime) to control it explicitly for tests
    that exercise that check."""
    uid = db.create_user(email, 'g-' + email, 'Test Parent')
    conn = neutral_connect(db)
    conn.execute(
        "UPDATE users SET trial_ends_at = ? WHERE id = ?",
        ((datetime.now() + timedelta(days=30)).isoformat(), uid))
    if onboarded:
        conn.execute("UPDATE users SET onboarding_complete = 1 WHERE id = ?", (uid,))
    hh_id = conn.execute(
        "SELECT household_id FROM users WHERE id = ?", (uid,)).fetchone()[0]
    created_at_str = (_utc_str(created_at_utc) if created_at_utc is not None
                      else _FAR_PAST_CREATED_AT)
    conn.execute(
        "UPDATE households SET digest_time = ?, timezone = ?, "
        "digest_frequency = ?, digest_days = ?, created_at = ? WHERE id = ?",
        (digest_time, tz, freq, days, created_at_str, hh_id))
    conn.commit()
    conn.close()
    if onboarded:
        # ...and a connected inbox, which household_is_onboarded requires
        # alongside the flag since 2026-07-31 (email-first signup). Same
        # rationale as trial_ends_at above: without it the fixture describes a
        # half-finished account the scheduler never touches, so every "should
        # have received a digest" assertion would be testing the wrong thing.
        # After conn.close() on purpose — the raw connection above holds a
        # write lock until it commits, and SQLite would reject this insert.
        db.upsert_user_tokens(uid, 'access-tok', 'refresh-tok')
    return uid, hh_id


def _add_job(db, uid, status, created_local_dt):
    """digest_jobs row with an explicitly-written created_at (UTC string,
    the CURRENT_TIMESTAMP format) relative to the test's anchor."""
    jid = db.create_digest_job(uid, trigger_source='scheduled')
    conn = neutral_connect(db)
    conn.execute("UPDATE digest_jobs SET status = ?, created_at = ? WHERE id = ?",
                 (status, _utc_str(created_local_dt), jid))
    conn.commit()
    conn.close()
    return jid


def _marker_count(db, uid):
    conn = neutral_connect(db)
    n = conn.execute(
        "SELECT COUNT(*) FROM digest_quality_events "
        "WHERE user_id = ? AND kind = ?", (uid, mdw.ALERT_KIND)).fetchone()[0]
    conn.close()
    return n


class _Capture:
    def __init__(self):
        self.calls = []

    def __call__(self, subject, body):
        self.calls.append((subject, body))


@pytest.fixture(autouse=True)
def _no_stripe(monkeypatch):
    """Billing reads its own Database() (default path) — keep unit tests
    hermetic. Individual tests override to exercise the canceled skip."""
    monkeypatch.setattr(mdw, '_billing_canceled', lambda uid: False)


# --------------------------------------------------------------------------
# expected_send_local — timezone + schedule computation (mirrors scheduler)
# --------------------------------------------------------------------------

class TestExpectedSendLocal:
    def test_expected_time_is_in_households_own_timezone(self):
        now_ny = _local_today_at('America/New_York', 12, 0)
        for tz in ('America/New_York', 'America/Los_Angeles', 'Europe/London'):
            hh = {'timezone': tz, 'digest_time': '07:00',
                  'digest_frequency': 'daily', 'digest_days': 'everyday'}
            exp = mdw.expected_send_local(hh, _utc(now_ny))
            assert exp is not None
            assert exp.strftime('%H:%M') == '07:00'
            # And it is an aware local time in THAT tz, not the caller's.
            assert exp.utcoffset() is not None

    def test_defaults_mirror_scheduler(self):
        # No fields at all -> 07:00 America/New_York, daily.
        now = _utc(_local_today_at('America/New_York', 12))
        exp = mdw.expected_send_local({}, now)
        assert exp is not None and exp.strftime('%H:%M') == '07:00'

    def test_first_parseable_time_wins_like_scheduler(self):
        now = _utc(_local_today_at('America/New_York', 23))
        hh = {'timezone': 'America/New_York', 'digest_time': 'garbage,19:00'}
        exp = mdw.expected_send_local(hh, now)
        assert exp.strftime('%H:%M') == '19:00'
        hh2 = {'timezone': 'America/New_York', 'digest_time': '07:00,19:00'}
        assert mdw.expected_send_local(hh2, now).strftime('%H:%M') == '07:00'

    def test_unparseable_timezone_abstains(self):
        now = _utc(_local_today_at('America/New_York', 12))
        assert mdw.expected_send_local({'timezone': 'Mars/Olympus'}, now) is None

    def test_weekdays_gating_no_expectation_on_weekend(self):
        # Computed next Saturday (never a pinned date).
        tz = pytz.timezone('America/New_York')
        today = datetime.now(tz).date()
        saturday = today + timedelta(days=(5 - today.weekday()) % 7)
        now = tz.localize(datetime.combine(saturday, time(12, 0)))
        hh = {'timezone': 'America/New_York', 'digest_time': '07:00',
              'digest_frequency': 'daily', 'digest_days': 'weekdays'}
        assert mdw.expected_send_local(hh, _utc(now)) is None
        # And a weekday (the following Monday) does expect a send.
        monday = saturday + timedelta(days=2)
        now_mon = tz.localize(datetime.combine(monday, time(12, 0)))
        assert mdw.expected_send_local(hh, _utc(now_mon)) is not None

    def test_weekly_gating_only_fires_on_its_day(self):
        tz = pytz.timezone('America/New_York')
        today = datetime.now(tz).date()
        wednesday = today + timedelta(days=(2 - today.weekday()) % 7)
        now_wed = _utc(tz.localize(datetime.combine(wednesday, time(12, 0))))
        hh = {'timezone': 'America/New_York', 'digest_time': '07:00',
              'digest_frequency': 'weekly', 'digest_days': 'wed'}
        assert mdw.expected_send_local(hh, now_wed) is not None
        hh_thu = dict(hh, digest_days='thu')
        assert mdw.expected_send_local(hh_thu, now_wed) is None
        # Invalid weekly token falls back to 'mon' like the scheduler.
        monday = today + timedelta(days=(0 - today.weekday()) % 7)
        now_mon = _utc(tz.localize(datetime.combine(monday, time(12, 0))))
        hh_bad = dict(hh, digest_days='funday')
        assert mdw.expected_send_local(hh_bad, now_mon) is not None


# --------------------------------------------------------------------------
# The check itself
# --------------------------------------------------------------------------

class TestMissedAlert:
    def test_alert_fires_on_missing_send(self, temp_db):
        uid, hh_id = _mk_household(temp_db, 'missed@example.com')
        now = _local_today_at('America/New_York', 8, 0)   # 07:00 + 30m grace passed
        cap = _Capture()
        out = mdw.check_missed_digests(temp_db, now_utc=_utc(now),
                                       send_alert_fn=cap, enabled=True)
        assert out['households_checked'] == 1
        assert len(out['missed']) == 1
        rec = out['missed'][0]
        assert rec['email'] == 'missed@example.com'
        assert rec['household_id'] == hh_id
        assert rec['expected_local'].endswith('07:00')
        assert rec['reason'] == 'no_success_job_today'
        assert out['alerts_sent'] == 1
        assert len(cap.calls) == 1
        subject, body = cap.calls[0]
        assert subject == (
            'Action needed: 1 household missed today\'s briefing')
        assert 'missed@example.com' in body
        assert 'What to do:' in body
        assert _marker_count(temp_db, uid) == 1

    def test_dedup_holds_on_second_sweep(self, temp_db):
        uid, _ = _mk_household(temp_db, 'dedup@example.com')
        cap = _Capture()
        first = _utc(_local_today_at('America/New_York', 8, 0))
        out1 = mdw.check_missed_digests(temp_db, now_utc=first,
                                        send_alert_fn=cap, enabled=True)
        assert out1['alerts_sent'] == 1
        # Ten minutes later — the next cron tick.
        out2 = mdw.check_missed_digests(
            temp_db, now_utc=first + timedelta(minutes=10),
            send_alert_fn=cap, enabled=True)
        assert out2['alerts_sent'] == 0
        assert out2['missed'] == []
        assert out2['deduped'] == 1
        assert out2['skipped'].get('already_alerted_today') == 1
        assert len(cap.calls) == 1                # still exactly one email
        assert _marker_count(temp_db, uid) == 1   # still exactly one marker

    def test_success_today_no_alert(self, temp_db):
        uid, _ = _mk_household(temp_db, 'sent@example.com')
        _add_job(temp_db, uid, 'success', _local_today_at('America/New_York', 7, 5))
        cap = _Capture()
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 9, 0)),
            send_alert_fn=cap, enabled=True)
        assert out['missed'] == [] and out['alerts_sent'] == 0
        assert out['skipped'].get('sent_today') == 1
        assert cap.calls == []

    def test_horizon_proof_is_exact_to_one_multi_slot(self, temp_db):
        uid, _ = _mk_household(
            temp_db, 'watch-two-slot@example.com',
            digest_time='07:00,11:00', tz='UTC')
        seven = _local_today_at('UTC', 7, 0)
        temp_db.record_horizon_empty_proof(
            uid, proof_key='watch-seven', intended_slot=seven.isoformat())

        first = mdw.check_missed_digests(
            temp_db, now_utc=_utc(seven + timedelta(minutes=31)),
            send_alert_fn=_Capture(), enabled=True)
        second = mdw.check_missed_digests(
            temp_db, now_utc=_utc(seven + timedelta(hours=4, minutes=30)),
            send_alert_fn=_Capture(), enabled=True)

        assert first['skipped'].get('sent_today') == 1
        assert len(second['missed']) == 1

    def test_duplicate_blocked_counts_as_sent(self, temp_db):
        uid, _ = _mk_household(temp_db, 'dupe@example.com')
        _add_job(temp_db, uid, 'duplicate_blocked',
                 _local_today_at('America/New_York', 7, 5))
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 9, 0)),
            send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('sent_today') == 1

    def test_yesterdays_success_does_not_cover_today(self, temp_db):
        uid, _ = _mk_household(temp_db, 'stale@example.com')
        _add_job(temp_db, uid, 'success',
                 _local_today_at('America/New_York', 7, 5) - timedelta(days=1))
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 9, 0)),
            send_alert_fn=_Capture(), enabled=True)
        assert len(out['missed']) == 1

    def test_failed_job_today_still_alerts(self, temp_db):
        uid, _ = _mk_household(temp_db, 'failed@example.com')
        _add_job(temp_db, uid, 'failed', _local_today_at('America/New_York', 7, 1))
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 9, 0)),
            send_alert_fn=_Capture(), enabled=True)
        assert len(out['missed']) == 1

    def test_running_job_today_waits(self, temp_db):
        uid, _ = _mk_household(temp_db, 'running@example.com')
        _add_job(temp_db, uid, 'running', _local_today_at('America/New_York', 7, 55))
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 8, 0)),
            send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('job_running_today') == 1

    def test_parked_freeze_letter_does_not_false_alarm(self, temp_db):
        """2026-09-01 evidence: norafmurphy@gmail.com and
        karyn.marciniak@gmail.com both had a first-letter-freeze build
        parked for their own (later) send slot, and the watchdog paged the
        founder anyway because nothing in digest_jobs said a letter was
        already waiting. A hold whose release_at is still in the future
        must never read as a missed digest."""
        import json as _json
        import first_letter_freeze as _flf
        uid, _ = _mk_household(temp_db, 'frozen@example.com')
        now = _local_today_at('America/New_York', 8, 0)   # past grace
        release_at = _utc(now + timedelta(hours=1)).isoformat()
        reasons = _flf.REASON_PREFIX + '|' + _json.dumps(
            {'release_at': release_at})
        temp_db.create_held_digest(
            user_id=uid, user_email='frozen@example.com', reasons=reasons,
            html='<html>frozen</html>', subject='s', text_body='t',
            recipients=_json.dumps(['frozen@example.com']))
        out = mdw.check_missed_digests(temp_db, now_utc=_utc(now),
                                       send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('letter_parked_for_later_slot') == 1

    def test_freeze_letter_past_release_still_alarms(self, temp_db):
        """A freeze hold whose own release_at has already passed and is
        STILL sitting unsent is a genuine problem — it falls back to the
        normal alert logic, same as any other missed digest."""
        import json as _json
        import first_letter_freeze as _flf
        uid, _ = _mk_household(temp_db, 'stuckfrozen@example.com')
        now = _local_today_at('America/New_York', 8, 0)
        release_at = _utc(now - timedelta(hours=1)).isoformat()
        reasons = _flf.REASON_PREFIX + '|' + _json.dumps(
            {'release_at': release_at})
        temp_db.create_held_digest(
            user_id=uid, user_email='stuckfrozen@example.com',
            reasons=reasons, html='<html>frozen</html>', subject='s',
            text_body='t', recipients=_json.dumps(['stuckfrozen@example.com']))
        out = mdw.check_missed_digests(temp_db, now_utc=_utc(now),
                                       send_alert_fn=_Capture(), enabled=True)
        assert len(out['missed']) == 1

    def test_within_grace_no_alert(self, temp_db):
        _mk_household(temp_db, 'grace@example.com')
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 7, 15)),
            send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('before_grace') == 1

    def test_timezone_isolation_only_the_late_household_alerts(self, temp_db):
        """NY 08:00 is LA 05:00: the NY 7am household is late, the LA 7am
        household has not even reached its send time. One alert only."""
        uid_ny, _ = _mk_household(temp_db, 'ny@example.com', tz='America/New_York')
        _mk_household(temp_db, 'la@example.com', tz='America/Los_Angeles')
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 8, 0)),
            send_alert_fn=_Capture(), enabled=True)
        assert out['households_checked'] == 2
        assert [m['email'] for m in out['missed']] == ['ny@example.com']
        assert out['skipped'].get('before_grace') == 1
        assert uid_ny  # (used for clarity; the assertion above is the point)


class TestSlotWindow:
    """The 'sent today' check now asks digest_recovery's per-SLOT question
    (slot_window_start_utc) instead of 'since local midnight'. A stale job
    that crossed midnight for a PREVIOUS slot must not silently satisfy a
    later slot's own check."""

    def test_stale_cross_midnight_job_does_not_cover_todays_slot(self, temp_db):
        uid, _ = _mk_household(temp_db, 'crossmidnight@example.com',
                               digest_time='07:00')
        # A retried job for what was really YESTERDAY's slot only
        # succeeded a few minutes after today's local midnight.
        _add_job(temp_db, uid, 'success',
                 _local_today_at('America/New_York', 0, 15))
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 8, 0)),
            send_alert_fn=_Capture(), enabled=True)
        assert len(out['missed']) == 1, (
            "a job that landed after midnight for a PRIOR slot must not "
            "be read as evidence today's own 07:00 slot was covered")

    def test_job_within_todays_slot_window_still_counts(self, temp_db):
        """No regression: a normal same-morning send still satisfies the
        check."""
        uid, _ = _mk_household(temp_db, 'normal@example.com',
                               digest_time='07:00')
        _add_job(temp_db, uid, 'success',
                 _local_today_at('America/New_York', 6, 50))
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 9, 0)),
            send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('sent_today') == 1


class TestPartnerRole:
    def test_partner_member_does_not_false_alarm(self, temp_db):
        """A paired household's ONE digest is recorded under the primary's
        user_id; the partner has no digest_jobs rows of their own. The check
        keys on primary_user_id, so a covered household stays quiet."""
        uid_p, hh_id = _mk_household(temp_db, 'primary@example.com')
        uid_partner = temp_db.create_user('partner@example.com', 'g-partner', 'Partner')
        conn = neutral_connect(temp_db)
        partner_auto_hh = conn.execute(
            "SELECT household_id FROM users WHERE id = ?",
            (uid_partner,)).fetchone()[0]
        conn.execute(
            "UPDATE users SET household_id = ?, role = 'partner', "
            "onboarding_complete = 1 WHERE id = ?", (hh_id, uid_partner))
        conn.execute("UPDATE households SET is_active = 0 WHERE id = ?",
                     (partner_auto_hh,))
        conn.commit()
        conn.close()
        # The household's one send succeeded today, under the PRIMARY.
        _add_job(temp_db, uid_p, 'success', _local_today_at('America/New_York', 7, 3))
        cap = _Capture()
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 10, 0)),
            send_alert_fn=cap, enabled=True)
        assert out['households_checked'] == 1    # the paired household only
        assert out['missed'] == []
        assert out['alerts_sent'] == 0
        assert cap.calls == []


class TestNotYetACustomerAtExpectedTime:
    """The beckygorlin false alarm (2026-08-03): a household whose account
    didn't exist yet at today's expected local send time must not alarm —
    the expected send for them doesn't really begin until their NEXT
    occurrence of that local time."""

    def test_signup_after_expected_time_does_not_alarm(self, temp_db):
        expected = _local_today_at('America/New_York', 6, 0)
        signup = expected.replace(hour=17, minute=55)      # 5:55pm, same day
        uid, hh_id = _mk_household(
            temp_db, 'beckygorlin@example.com', digest_time='06:00',
            created_at_utc=signup)
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(signup + timedelta(minutes=20)),
            send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('not_yet_a_customer_at_expected_time') == 1

    def test_household_created_well_before_expected_still_alerts(self, temp_db):
        """No regression: a household that existed hours before its own
        expected send, with no successful job, still alarms."""
        uid, hh_id = _mk_household(
            temp_db, 'oldcustomer@example.com', digest_time='06:00',
            created_at_utc=_local_today_at('America/New_York', 2, 0))
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 7, 0)),
            send_alert_fn=_Capture(), enabled=True)
        assert len(out['missed']) == 1
        assert out['missed'][0]['reason'] == 'no_success_job_today'

    def test_boundary_created_at_equal_to_expected_still_alerts(self, temp_db):
        """created_at exactly equal to the expected send time is treated as
        'existed in time' (inclusive) -- only STRICTLY-after expected is
        skipped. Documented choice: a signup at the very instant of the
        scheduled send had a real chance to be scheduled."""
        expected = _local_today_at('America/New_York', 6, 0)
        uid, hh_id = _mk_household(
            temp_db, 'boundary@example.com', digest_time='06:00',
            created_at_utc=expected)
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(expected + timedelta(minutes=45)),
            send_alert_fn=_Capture(), enabled=True)
        assert len(out['missed']) == 1
        assert out['missed'][0]['reason'] == 'no_success_job_today'


class TestFlagAndFailSoft:
    def test_default_is_shadow_mode(self, temp_db, monkeypatch):
        monkeypatch.delenv('MISSED_DIGEST_ALERT_ENABLED', raising=False)
        assert mdw.alerts_enabled() is False
        uid, _ = _mk_household(temp_db, 'shadow@example.com')
        cap = _Capture()
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 8, 0)),
            send_alert_fn=cap)                    # enabled from env -> OFF
        assert out['enabled'] is False
        assert len(out['missed']) == 1            # still REPORTS in the JSON
        assert out['alerts_sent'] == 0
        assert cap.calls == []
        assert _marker_count(temp_db, uid) == 0   # shadow writes no marker

    def test_env_flag_read_at_call_time(self, temp_db, monkeypatch):
        monkeypatch.setenv('MISSED_DIGEST_ALERT_ENABLED', '1')
        assert mdw.alerts_enabled() is True
        uid, _ = _mk_household(temp_db, 'flag@example.com')
        cap = _Capture()
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 8, 0)),
            send_alert_fn=cap)
        assert out['enabled'] is True
        assert out['alerts_sent'] == 1
        assert _marker_count(temp_db, uid) == 1

    def test_send_failure_writes_no_marker_so_next_sweep_retries(self, temp_db):
        uid, _ = _mk_household(temp_db, 'sendfail@example.com')
        def _boom(subject, body):
            raise RuntimeError('resend down')
        now = _utc(_local_today_at('America/New_York', 8, 0))
        out = mdw.check_missed_digests(temp_db, now_utc=now,
                                       send_alert_fn=_boom, enabled=True)
        assert out['alerts_sent'] == 0
        assert any('alert send failed' in e for e in out['errors'])
        assert _marker_count(temp_db, uid) == 0
        # Next sweep still sees the miss (no dedup marker was written).
        cap = _Capture()
        out2 = mdw.check_missed_digests(temp_db,
                                        now_utc=now + timedelta(minutes=10),
                                        send_alert_fn=cap, enabled=True)
        assert out2['alerts_sent'] == 1

    def test_not_onboarded_household_stays_quiet(self, temp_db):
        _mk_household(temp_db, 'never@example.com', onboarded=False)
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 8, 0)),
            send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('not_onboarded') == 1

    def test_vacation_paused_household_stays_quiet(self, temp_db):
        uid, _ = _mk_household(temp_db, 'vacay@example.com')
        tz = pytz.timezone('America/New_York')
        resume = (datetime.now(tz).date() + timedelta(days=3)).isoformat()
        temp_db.set_pause_until(uid, resume)
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 8, 0)),
            send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('vacation_paused') == 1

    def test_billing_canceled_household_stays_quiet(self, temp_db, monkeypatch):
        _mk_household(temp_db, 'gone@example.com')
        monkeypatch.setattr(mdw, '_billing_canceled', lambda uid: True)
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 8, 0)),
            send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('billing_canceled') == 1

    def test_reauth_household_stays_quiet(self, temp_db, monkeypatch):
        """2026-09-02: a dead/expired Gmail connection is intentional quiet
        (the same state digest_recovery._intentionally_quiet calls "needs
        to reconnect Gmail"), not a page-the-founder outage — it already
        has its own reconnect-rescue emails. This used to alert."""
        _mk_household(temp_db, 'reauth@example.com')
        monkeypatch.setattr(type(temp_db), 'is_reauth_required',
                            lambda self, uid: True, raising=False)
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 8, 0)),
            send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('reauth_required') == 1

    def test_check_never_raises_on_broken_db(self):
        class _Broken:
            def get_active_households(self):
                raise RuntimeError('db is gone')
        out = mdw.check_missed_digests(_Broken(), enabled=True,
                                       send_alert_fn=_Capture())
        assert out['missed'] == []
        assert out['alerts_sent'] == 0
        assert any('check error' in e for e in out['errors'])

    def test_one_broken_household_does_not_block_the_rest(self, temp_db, monkeypatch):
        _mk_household(temp_db, 'ok@example.com')
        real = temp_db.get_active_households
        def _with_poison():
            rows = real()
            return [{'id': 'poison', 'primary_user_id': 'nope',
                     'timezone': object()}] + rows   # tz join will blow up
        monkeypatch.setattr(temp_db, 'get_active_households', _with_poison)
        cap = _Capture()
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 8, 0)),
            send_alert_fn=cap, enabled=True)
        assert out['households_checked'] == 2
        assert [m['email'] for m in out['missed']] == ['ok@example.com']
        assert out['alerts_sent'] == 1

    def test_jobs_query_error_abstains(self, temp_db, monkeypatch):
        _mk_household(temp_db, 'qerr@example.com')
        monkeypatch.setattr(type(temp_db), 'has_digest_job_since',
                            lambda self, *a, **k: None, raising=False)
        cap = _Capture()
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 8, 0)),
            send_alert_fn=cap, enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('jobs_query_error') == 1
        assert cap.calls == []


class TestSweepWiring:
    def test_recovery_runs_before_missed_alerts(self, temp_dir, monkeypatch):
        """A recovery dispatch gets a chance to create its running job first."""
        import os as _os
        from database import Database
        db_path = _os.path.join(temp_dir, 'sweep-order.db')
        _orig_init = Database.__init__

        def _patched(self, **kwargs):
            _orig_init(self, db_path=db_path)

        monkeypatch.setattr(Database, '__init__', _patched)
        import web_server
        import digest_recovery
        calls = []
        monkeypatch.setattr(
            digest_recovery, 'recovery_tick',
            lambda db: calls.append('recovery') or {'enabled': True})
        monkeypatch.setattr(
            mdw, 'check_missed_digests',
            lambda db: calls.append('missed') or {'enabled': True})

        web_server.run_watchdog_sweep()

        assert calls.index('recovery') < calls.index('missed')

    def test_run_watchdog_sweep_includes_missed_digest_check(self, temp_dir, monkeypatch):
        """The EXISTING sweep (cron target /admin/watchdog/sweep) carries the
        check's JSON, and a check blow-up stays non-fatal to the sweep."""
        import os as _os
        from database import Database
        db_path = _os.path.join(temp_dir, 'sweep.db')
        _orig_init = Database.__init__
        def _patched(self, **kwargs):
            _orig_init(self, db_path=db_path)
        monkeypatch.setattr(Database, '__init__', _patched)
        import web_server
        import digest_policy_gate as dpg
        monkeypatch.setattr(
            dpg, 'daily_tick',
            lambda db: {'started': ['parent@example.com'], 'skipped': ''})
        out = web_server.run_watchdog_sweep()
        assert 'missed_digest_check' in out
        mdc = out['missed_digest_check']
        assert 'households_checked' in mdc and 'missed' in mdc
        assert mdc['enabled'] in (True, False)
        assert out['digest_policy_gate'] == {
            'started': ['parent@example.com'], 'skipped': ''}

        # Fail-soft: the check exploding never breaks the retry sweep.
        monkeypatch.setattr(mdw, 'check_missed_digests',
                            lambda db: (_ for _ in ()).throw(RuntimeError('boom')))
        out2 = web_server.run_watchdog_sweep()
        assert out2['missed_digest_check'] == {'error': 'boom'}
        assert 'retries_spawned' in out2
