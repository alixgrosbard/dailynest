"""Late-letter guard (LATE_LETTER_GUARD, 2026-09-26): "Every letter has a
promised send time. If it has not actually sent 15 minutes after that
time, it is late, whatever the cause."

Three pieces, one switch (`late_letter_guard.enabled()`, unset = ON):

1. missed_digest_watchdog: the ordinary founder-alert grace is 15 minutes
   (was 30).
2. missed_digest_watchdog: a parked (first-letter-freeze) letter is exempt
   from that alert only while its own release_at is still in the future,
   plus a 15-minute grace for the once-a-minute releaser -- past that it
   alerts like any other missed digest instead of being skipped forever.
3. first_letter_freeze.skip_for_open_freeze: the scheduler's catch-up loop
   stops deferring to a parked letter once it is more than 60 minutes past
   its own release_at, and discards the stale hold so it cannot release
   later behind a fresh catch-up letter.

Reuses the household/job fixtures from test_missed_digest_watchdog.py and
the held-digest fixtures from test_first_letter_freeze.py rather than
re-inventing them, per repo convention (see e.g. test_roundup_source.py).
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(__file__))

import pytest

import first_letter_freeze as flf
import late_letter_guard as llg
import missed_digest_watchdog as mdw
from database import Database
from test_missed_digest_watchdog import (
    _Capture,
    _local_today_at,
    _marker_count,
    _mk_household,
    _utc,
)


@pytest.fixture(autouse=True)
def _no_stripe(monkeypatch):
    """Same hermetic-billing guard as test_missed_digest_watchdog.py:
    billing.get_subscription_status opens its OWN default-path Database(),
    not the test's temp_db, so leave it stubbed rather than depend on that
    happening to resolve to 'not canceled' for a user it can't see."""
    monkeypatch.setattr(mdw, '_billing_canceled', lambda uid: False)


# --------------------------------------------------------------------------
# Flag itself
# --------------------------------------------------------------------------

class TestFlag:
    def test_unset_is_on(self, monkeypatch):
        monkeypatch.delenv('LATE_LETTER_GUARD', raising=False)
        assert llg.enabled() is True

    @pytest.mark.parametrize('off_value', ['0', 'false', 'no', 'off', 'OFF'])
    def test_off_values_disable_it(self, monkeypatch, off_value):
        monkeypatch.setenv('LATE_LETTER_GUARD', off_value)
        assert llg.enabled() is False

    @pytest.mark.parametrize('on_value', ['1', 'true', 'yes', 'on', 'garbage'])
    def test_anything_else_is_on(self, monkeypatch, on_value):
        # Matches the same OFFISH wordlist /admin/flags uses for every other
        # 'killsw'-kind entry: only the named OFF spellings turn it off.
        monkeypatch.setenv('LATE_LETTER_GUARD', on_value)
        assert llg.enabled() is True


# --------------------------------------------------------------------------
# 1. Ordinary (non-parked) letter: 15 minutes when the guard is on, 30 when
#    it is off.
# --------------------------------------------------------------------------

class TestOrdinaryLetterThreshold:
    def test_guard_on_alerts_at_16_minutes(self, monkeypatch, temp_db):
        monkeypatch.delenv('LATE_LETTER_GUARD', raising=False)
        _mk_household(temp_db, 'late16@example.com')
        out = mdw.check_missed_digests(
            temp_db,
            now_utc=_utc(_local_today_at('America/New_York', 7, 16)),
            send_alert_fn=_Capture(), enabled=True)
        assert len(out['missed']) == 1

    def test_guard_on_does_not_alert_at_15_minutes(self, monkeypatch, temp_db):
        monkeypatch.delenv('LATE_LETTER_GUARD', raising=False)
        _mk_household(temp_db, 'grace15@example.com')
        out = mdw.check_missed_digests(
            temp_db,
            now_utc=_utc(_local_today_at('America/New_York', 7, 15)),
            send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('before_grace') == 1

    def test_guard_off_restores_the_old_30_minute_grace(self, monkeypatch,
                                                          temp_db):
        monkeypatch.setenv('LATE_LETTER_GUARD', '0')
        _mk_household(temp_db, 'legacy30@example.com')
        # 16 minutes late: the NEW rule would alert, the OLD 30-minute
        # grace must not.
        still_quiet = mdw.check_missed_digests(
            temp_db,
            now_utc=_utc(_local_today_at('America/New_York', 7, 16)),
            send_alert_fn=_Capture(), enabled=True)
        assert still_quiet['missed'] == []
        assert still_quiet['skipped'].get('before_grace') == 1
        # 31 minutes late: byte-identical to the pre-2026-09-26 threshold.
        now_late = mdw.check_missed_digests(
            temp_db,
            now_utc=_utc(_local_today_at('America/New_York', 7, 31)),
            send_alert_fn=_Capture(), enabled=True)
        assert len(now_late['missed']) == 1


# --------------------------------------------------------------------------
# 2. Parked letter: fine only while release_at (plus 15 minutes of
#    releaser slack) is still ahead.
# --------------------------------------------------------------------------

def _park_reason(release_at_iso):
    return flf.REASON_PREFIX + '|' + json.dumps({'release_at': release_at_iso})


class TestParkedLetterInWatchdog:
    def test_future_release_is_not_late(self, monkeypatch, temp_db):
        monkeypatch.delenv('LATE_LETTER_GUARD', raising=False)
        uid, _ = _mk_household(temp_db, 'future@example.com')
        now = _local_today_at('America/New_York', 8, 0)  # well past grace
        release_at = _utc(now + timedelta(hours=1)).isoformat()
        temp_db.create_held_digest(
            user_id=uid, user_email='future@example.com',
            reasons=_park_reason(release_at), html='<html>x</html>',
            subject='s', text_body='t',
            recipients=json.dumps(['future@example.com']))
        out = mdw.check_missed_digests(temp_db, now_utc=_utc(now),
                                       send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('letter_parked_for_later_slot') == 1

    def test_14_minutes_past_release_is_not_late(self, monkeypatch, temp_db):
        monkeypatch.delenv('LATE_LETTER_GUARD', raising=False)
        uid, _ = _mk_household(temp_db, 'fourteen@example.com')
        now = _local_today_at('America/New_York', 8, 0)
        release_at = _utc(now - timedelta(minutes=14)).isoformat()
        temp_db.create_held_digest(
            user_id=uid, user_email='fourteen@example.com',
            reasons=_park_reason(release_at), html='<html>x</html>',
            subject='s', text_body='t',
            recipients=json.dumps(['fourteen@example.com']))
        out = mdw.check_missed_digests(temp_db, now_utc=_utc(now),
                                       send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('letter_parked_for_later_slot') == 1

    def test_16_minutes_past_release_is_late_and_alerts_once(
            self, monkeypatch, temp_db):
        monkeypatch.delenv('LATE_LETTER_GUARD', raising=False)
        uid, _ = _mk_household(temp_db, 'sixteen@example.com')
        now = _local_today_at('America/New_York', 8, 0)
        release_at = _utc(now - timedelta(minutes=16)).isoformat()
        temp_db.create_held_digest(
            user_id=uid, user_email='sixteen@example.com',
            reasons=_park_reason(release_at), html='<html>x</html>',
            subject='s', text_body='t',
            recipients=json.dumps(['sixteen@example.com']))
        cap = _Capture()
        out = mdw.check_missed_digests(temp_db, now_utc=_utc(now),
                                       send_alert_fn=cap, enabled=True)
        assert len(out['missed']) == 1
        assert out['missed'][0]['email'] == 'sixteen@example.com'
        assert out['alerts_sent'] == 1
        assert len(cap.calls) == 1
        assert _marker_count(temp_db, uid) == 1

        # Existing per-household-per-day dedup still holds: a second sweep
        # ten minutes later must not alert or mark a second time.
        out2 = mdw.check_missed_digests(
            temp_db, now_utc=_utc(now) + timedelta(minutes=10),
            send_alert_fn=cap, enabled=True)
        assert out2['missed'] == []
        assert out2['alerts_sent'] == 0
        assert out2['skipped'].get('already_alerted_today') == 1
        assert len(cap.calls) == 1
        assert _marker_count(temp_db, uid) == 1

    def test_guard_off_alarms_the_moment_release_has_passed(
            self, monkeypatch, temp_db):
        """The exact pre-2026-09-26 rule: no grace buffer at all past
        release_at -- freeze_due() alone decides, so even one minute past
        release reads as a genuine miss (this is what commit 288e0dd9's
        rule looked like before the 15-minute guard existed)."""
        monkeypatch.setenv('LATE_LETTER_GUARD', '0')
        uid, _ = _mk_household(temp_db, 'legacyparked@example.com')
        now = _local_today_at('America/New_York', 8, 0)
        release_at = _utc(now - timedelta(minutes=1)).isoformat()
        temp_db.create_held_digest(
            user_id=uid, user_email='legacyparked@example.com',
            reasons=_park_reason(release_at), html='<html>x</html>',
            subject='s', text_body='t',
            recipients=json.dumps(['legacyparked@example.com']))
        out = mdw.check_missed_digests(temp_db, now_utc=_utc(now),
                                       send_alert_fn=_Capture(), enabled=True)
        assert len(out['missed']) == 1

    def test_guard_off_still_exempts_a_future_release(self, monkeypatch,
                                                        temp_db):
        monkeypatch.setenv('LATE_LETTER_GUARD', '0')
        uid, _ = _mk_household(temp_db, 'legacyfuture@example.com')
        now = _local_today_at('America/New_York', 8, 0)
        release_at = _utc(now + timedelta(hours=1)).isoformat()
        temp_db.create_held_digest(
            user_id=uid, user_email='legacyfuture@example.com',
            reasons=_park_reason(release_at), html='<html>x</html>',
            subject='s', text_body='t',
            recipients=json.dumps(['legacyfuture@example.com']))
        out = mdw.check_missed_digests(temp_db, now_utc=_utc(now),
                                       send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('letter_parked_for_later_slot') == 1


# --------------------------------------------------------------------------
# first_letter_freeze.freeze_overdue_by -- the shared predicate itself
# --------------------------------------------------------------------------

class TestFreezeOverdueBy:
    def test_future_release_is_not_overdue(self):
        now = datetime.now(timezone.utc)
        reason = _park_reason((now + timedelta(hours=1)).isoformat())
        assert flf.freeze_overdue_by(reason, 15, now=now) is False

    def test_just_inside_the_window_is_not_overdue(self):
        now = datetime.now(timezone.utc)
        reason = _park_reason((now - timedelta(minutes=14)).isoformat())
        assert flf.freeze_overdue_by(reason, 15, now=now) is False

    def test_just_past_the_window_is_overdue(self):
        now = datetime.now(timezone.utc)
        reason = _park_reason((now - timedelta(minutes=16)).isoformat())
        assert flf.freeze_overdue_by(reason, 15, now=now) is True

    def test_unreadable_release_at_is_overdue(self):
        now = datetime.now(timezone.utc)
        assert flf.freeze_overdue_by(flf.REASON_PREFIX, 15, now=now) is True
        bad = flf.REASON_PREFIX + '|' + json.dumps({'release_at': '??'})
        assert flf.freeze_overdue_by(bad, 15, now=now) is True


# --------------------------------------------------------------------------
# 3. Catch-up loop: stop deferring to (and discard) a hold more than 60
#    minutes past its own release_at.
# --------------------------------------------------------------------------

@pytest.fixture
def flz_db(tmp_path):
    return Database(db_path=str(tmp_path / 'late-letter-freeze.db'))


def _mk_freeze_user(db, email='frozen@example.com'):
    uid = db.create_user(email, 'g-' + email, 'Frozen Parent')
    db.update_user(uid, onboarding_complete=1)
    with db._connection() as conn:
        conn.execute("INSERT INTO user_tokens (user_id, access_token, "
                     "refresh_token) VALUES (?, ?, ?)", (uid, 'a', 'r'))
    return uid


class TestCatchUpStopsDeferring:
    def test_stale_reviewable_hold_is_discarded_and_no_longer_deferred(
            self, monkeypatch, flz_db):
        monkeypatch.delenv('LATE_LETTER_GUARD', raising=False)
        uid = _mk_freeze_user(flz_db)
        release_at = (datetime.now(timezone.utc)
                      - timedelta(minutes=61)).isoformat()
        hold_id = flz_db.create_held_digest(
            uid, 'frozen@example.com', _park_reason(release_at),
            '<html>stale</html>', subject='s', text_body='t',
            recipients=json.dumps(['frozen@example.com']))

        assert flf.skip_for_open_freeze(flz_db, uid) is False
        assert flz_db.get_held_digest(hold_id)['status'] == 'superseded'

    def test_hold_inside_60_minutes_still_defers_and_is_untouched(
            self, monkeypatch, flz_db):
        monkeypatch.delenv('LATE_LETTER_GUARD', raising=False)
        monkeypatch.setenv('FIRST_LETTER_FREEZE', '1')
        uid = _mk_freeze_user(flz_db)
        release_at = (datetime.now(timezone.utc)
                      - timedelta(minutes=30)).isoformat()
        hold_id = flz_db.create_held_digest(
            uid, 'frozen@example.com', _park_reason(release_at),
            '<html>fresh</html>', subject='s', text_body='t',
            recipients=json.dumps(['frozen@example.com']))

        assert flf.skip_for_open_freeze(flz_db, uid) is True
        assert flz_db.get_held_digest(hold_id)['status'] == 'held'

    def test_advance_snapshot_stale_hold_is_also_discarded(
            self, monkeypatch, flz_db):
        monkeypatch.delenv('LATE_LETTER_GUARD', raising=False)
        uid = _mk_freeze_user(flz_db)
        release_at = (datetime.now(timezone.utc)
                      - timedelta(minutes=90)).isoformat()
        reason = flf.ADVANCE_SNAPSHOT_PREFIX + '|' + json.dumps(
            {'release_at': release_at})
        hold_id = flz_db.create_held_digest(
            uid, 'frozen@example.com', reason,
            '<html>stale advance</html>', subject='s', text_body='t',
            recipients=json.dumps(['frozen@example.com']))

        assert flf.skip_for_open_freeze(flz_db, uid) is False
        assert flz_db.get_held_digest(hold_id)['status'] == 'superseded'

    def test_guard_off_defers_forever_even_when_very_stale(
            self, monkeypatch, flz_db):
        """The exact pre-2026-09-26 behavior: no upper bound at all."""
        monkeypatch.setenv('LATE_LETTER_GUARD', '0')
        monkeypatch.setenv('FIRST_LETTER_FREEZE', '1')
        uid = _mk_freeze_user(flz_db)
        release_at = (datetime.now(timezone.utc)
                      - timedelta(hours=27)).isoformat()
        hold_id = flz_db.create_held_digest(
            uid, 'frozen@example.com', _park_reason(release_at),
            '<html>very stale</html>', subject='s', text_body='t',
            recipients=json.dumps(['frozen@example.com']))

        assert flf.skip_for_open_freeze(flz_db, uid) is True
        assert flz_db.get_held_digest(hold_id)['status'] == 'held'

    def test_founder_test_hold_is_never_discarded_even_when_stale(
            self, monkeypatch, flz_db):
        monkeypatch.delenv('LATE_LETTER_GUARD', raising=False)
        uid = flz_db.create_user(
            'alixgrosbard@gmail.com', 'g-founder', 'Founder')
        flz_db.update_user(uid, onboarding_complete=1)
        release_at = (datetime.now(timezone.utc)
                      - timedelta(hours=5)).isoformat()
        reason = flf.REASON_PREFIX + '|' + json.dumps(
            {'release_at': release_at, 'founder_test': True})
        hold_id = flz_db.create_held_digest(
            uid, 'alixgrosbard@gmail.com', reason,
            '<html>test park</html>', subject='s', text_body='t',
            recipients=json.dumps(['alixgrosbard@gmail.com']))

        assert flf.skip_for_open_freeze(flz_db, uid) is False
        # Never mailed either way, but staleness must not touch it -- the
        # releaser retires a founder-test hold on its own at its slot.
        assert flz_db.get_held_digest(hold_id)['status'] == 'held'


class TestStaleDiscardNeverTouchesALetterMidSend:
    """Review fix: the catch-up lookup also returns rows that are sending
    or partly sent. Superseding one of those and building fresh would mail
    some recipients twice, so only a row still just waiting is discarded."""

    @pytest.mark.parametrize('status', ['releasing', 'released_partial',
                                        'releasing_partial'])
    def test_a_stale_hold_that_is_sending_is_not_discarded(
            self, monkeypatch, flz_db, status):
        monkeypatch.delenv('LATE_LETTER_GUARD', raising=False)
        uid = _mk_freeze_user(flz_db)
        release_at = (datetime.now(timezone.utc)
                      - timedelta(minutes=120)).isoformat()
        hold_id = flz_db.create_held_digest(
            uid, 'frozen@example.com', _park_reason(release_at),
            '<html>sending</html>', subject='s', text_body='t',
            recipients=json.dumps(['frozen@example.com']))
        with flz_db._connection() as conn:
            conn.execute("UPDATE held_digests SET status = ? WHERE id = ?",
                         (status, hold_id))

        flf.skip_for_open_freeze(flz_db, uid)
        assert flz_db.get_held_digest(hold_id)['status'] == status

    def test_a_hold_with_no_release_time_is_not_discarded(
            self, monkeypatch, flz_db):
        monkeypatch.delenv('LATE_LETTER_GUARD', raising=False)
        uid = _mk_freeze_user(flz_db)
        hold_id = flz_db.create_held_digest(
            uid, 'frozen@example.com', flf.REASON_PREFIX,
            '<html>no stamp</html>', subject='s', text_body='t',
            recipients=json.dumps(['frozen@example.com']))

        flf.skip_for_open_freeze(flz_db, uid)
        assert flz_db.get_held_digest(hold_id)['status'] == 'held'
