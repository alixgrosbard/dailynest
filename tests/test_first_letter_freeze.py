"""First-letter freeze (FIRST_LETTER_FREEZE, 2026-08-30).

Build a new family's first two letters early, park the exact bytes,
send the frozen snapshot at their slot. Pins the flag-off no-op, the
due/not-due release clock, the eligibility guards (first two, not the
fleet), the sender stamp, the releaser branch, the skip on
run_digest_for_user before the 2.0 live branch, and the immutability
of non-held rows.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest
from tests.neutral_db import session as neutral_session

import first_letter_freeze as flf
from database import Database

FLAG = 'FIRST_LETTER_FREEZE'


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'freeze.db'))


@pytest.fixture(autouse=True)
def clear_worker_build_registry():
    """A mocked dispatcher must not leak fake worker capacity to later tests."""
    with flf._in_flight_lock:
        flf._in_flight.clear()
    yield
    with flf._in_flight_lock:
        flf._in_flight.clear()


def _old_letters(db, uid, n=1):
    """Letters sent weeks ago. log_digest stamps the wall clock, so a letter
    logged at 4am ET would count as today's letter for a 7am family and
    make these tests fail only at that hour."""
    for _ in range(n):
        db.log_digest(5, 3, '<p>old letter</p>', user_id=uid)
    with db._connection() as conn:
        conn.execute(
            "UPDATE digest_history SET sent_at = ? WHERE user_id = ?",
            ((datetime.now(timezone.utc) - timedelta(days=30))
             .strftime('%Y-%m-%d %H:%M:%S'), uid))


def _mk_user(db, email='frozen@example.com', gid='g-frozen',
             digest_time='07:00', tz='America/New_York'):
    uid = db.create_user(email, gid, 'Frozen Parent')
    db.update_user(uid, onboarding_complete=1)
    with neutral_session(db) as conn:
        conn.execute("INSERT INTO user_tokens (user_id, access_token, "
                     "refresh_token) VALUES (?, ?, ?)", (uid, 'a', 'r'))
        conn.execute("UPDATE users SET digest_time = ?, timezone = ? "
                     "WHERE id = ?", (digest_time, tz, uid))
    return uid


def _freeze_reason(release_at):
    return flf.REASON_PREFIX + '|' + json.dumps({
        'release_at': release_at, 'email_count': 5, 'items_count': 3,
        'digest_state': 'normal', 'base_subject': 'Test subject'})


def _ownership_proof(uid):
    """The proof a real park writes after the ownership check passes."""
    return {'recipient': uid, 'rows': 0, 'owners': []}


def _park(db, uid, email, release_at, html='<p>frozen letter</p>'):
    meta = json.loads(_freeze_reason(release_at).split('|', 1)[1])
    meta['account_ownership'] = _ownership_proof(uid)
    reason = flf.REASON_PREFIX + '|' + json.dumps(meta)
    return db.create_held_digest(
        uid, email, reason, html,
        subject='Test subject', text_body='frozen letter',
        recipients=json.dumps([email]))


def _park_advance(db, uid, email, release_at,
                  html='<p>advance letter</p>'):
    reason = flf.ADVANCE_SNAPSHOT_PREFIX + '|' + json.dumps({
        'release_at': release_at, 'letter_ledger_version': 1,
        'account_ownership': _ownership_proof(uid),
    })
    return db.create_held_digest(
        uid, email, reason, html, subject='Advance subject',
        text_body='advance letter', recipients=json.dumps([email]))


def _current_horizon_marker(db, uid, *, founder_test=False):
    """Create a due marker bound to the user's current UTC send slot."""
    now = datetime.now(timezone.utc)
    # Use New York around UTC midnight so subtracting one minute stays on
    # the same local date. Everywhere else UTC is the simplest stable clock.
    tz = 'America/New_York' if now.hour == 0 else 'UTC'
    import pytz
    local_now = now.astimezone(pytz.timezone(tz))
    slot_local = (local_now - timedelta(minutes=1)).replace(
        second=0, microsecond=0)
    with neutral_session(db) as conn:
        conn.execute(
            'UPDATE users SET digest_time = ?, timezone = ? WHERE id = ?',
            (slot_local.strftime('%H:%M'), tz, uid))
    slot = slot_local.astimezone(timezone.utc)
    release = slot + timedelta(seconds=flf.RELEASE_DELAY_SECONDS)
    prefix = (flf.REASON_PREFIX if founder_test
              else flf.ADVANCE_SNAPSHOT_PREFIX)
    reason = prefix + '|' + json.dumps({
        'slot_at': slot.isoformat(),
        'release_at': release.isoformat(),
        'no_send': 'horizon_empty',
        'founder_test': founder_test,
        'items_count': 0,
    })
    hid = db.create_held_digest(
        uid, 'frozen@example.com', reason,
        '<html><p>Internal no-send marker.</p></html>',
        subject='DailyNest')
    return hid, reason


# ------------------------------------------------------------- flag off

class TestFlagOff:
    def test_tick_is_idle(self, db, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        out = flf.freeze_tick(db)
        assert out['dispatched'] == 0
        assert 'flag off' in out['skips']

    def test_sender_never_stamped(self, db, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        uid = _mk_user(db)
        jid = db.create_digest_job(uid, trigger_source='freeze_build')

        class S:
            pass
        s = S()
        assert flf.maybe_mark_sender(s, db, db.get_user(uid), jid) is False
        assert not hasattr(s, '_freeze_park')

    def test_scheduled_path_never_skips(self, db, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        uid = _mk_user(db)
        _park(db, uid, 'frozen@example.com',
              datetime.now(timezone.utc).isoformat())
        assert flf.skip_for_open_freeze(db, uid) is False

    def test_live_ledger_advance_marker_is_not_a_review_flag(self, db,
                                                              monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        uid = _mk_user(db)
        jid = db.create_digest_job(uid, trigger_source='freeze_build')
        monkeypatch.setattr(
            flf, 'release_at_for',
            lambda _user: '2026-09-02T11:01:00+00:00')

        class S:
            pass

        sender = S()
        slot = datetime.now(timezone.utc) + timedelta(hours=2)
        assert flf.maybe_mark_advance_sender(
            sender, db, db.get_user(uid), jid,
            advance_context={
                'slot_at': slot.isoformat(),
                'release_at': (slot + timedelta(minutes=1)).isoformat(),
            }) is True
        assert sender._freeze_park['automatic_advance_snapshot'] is True
        assert sender._freeze_park['slot_at'] == slot.isoformat()

    def test_orphaned_freeze_job_fails_closed_instead_of_sending_early(
            self, db, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        monkeypatch.delenv('LETTER_LEDGER_LIVE_ENABLED', raising=False)
        uid = _mk_user(db)
        jid = db.create_digest_job(uid, trigger_source='freeze_build')

        class S:
            pass

        with pytest.raises(RuntimeError, match='cannot arm a parked snapshot'):
            flf.arm_sender_for_job(
                S(), db, db.get_user(uid), jid, automatic=False)

    def test_normal_sender_survives_an_unavailable_job_lookup(
            self, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)

        class BrokenDB:
            def get_digest_job(self, _job_id):
                raise RuntimeError('database busy')

        class S:
            pass

        assert flf.arm_sender_for_job(
            S(), BrokenDB(), {'email': 'normal@example.com'}, 'job-normal',
            automatic=False) is False

    def test_enabled_freeze_keeps_an_unavailable_job_lookup_fail_closed(
            self, monkeypatch):
        monkeypatch.setenv(FLAG, '1')

        class BrokenDB:
            def get_digest_job(self, _job_id):
                raise RuntimeError('database busy')

        class S:
            pass

        with pytest.raises(RuntimeError, match='database busy'):
            flf.arm_sender_for_job(
                S(), BrokenDB(), {'email': 'normal@example.com'},
                'job-normal', automatic=False)

    def test_known_scheduled_job_never_reads_the_optional_advance_row(
            self, monkeypatch):
        monkeypatch.setenv(FLAG, '1')

        class BrokenDB:
            def get_digest_job(self, _job_id):
                raise AssertionError('ordinary scheduled send queried job')

        class S:
            pass

        assert flf.arm_sender_for_job(
            S(), BrokenDB(), {'email': 'normal@example.com'}, 'job-normal',
            automatic=False, trigger_source='scheduled') is False


# ------------------------------------------------------------ due clock

class TestFreezeDue:
    def test_not_due_before_release_at(self):
        later = (datetime.now(timezone.utc)
                 + timedelta(hours=2)).isoformat()
        assert flf.freeze_due(_freeze_reason(later)) is False

    def test_due_after_release_at(self):
        earlier = (datetime.now(timezone.utc)
                   - timedelta(minutes=1)).isoformat()
        assert flf.freeze_due(_freeze_reason(earlier)) is True

    def test_naive_now_is_treated_as_utc(self):
        later = (datetime.now(timezone.utc)
                 + timedelta(hours=2)).isoformat()
        assert flf.freeze_due(_freeze_reason(later),
                              now=datetime.utcnow()) is False

    def test_unreadable_release_at_is_due(self):
        """A frozen letter must never strand past its morning."""
        assert flf.freeze_due(flf.REASON_PREFIX + '|{"release_at": "??"}') \
            is True
        assert flf.freeze_due(flf.REASON_PREFIX) is True

    def test_automatic_advance_snapshot_uses_the_same_timed_releaser(self):
        later = (datetime.now(timezone.utc)
                 + timedelta(hours=2)).isoformat()
        reason = flf.ADVANCE_SNAPSHOT_PREFIX + '|' + json.dumps({
            'release_at': later})
        assert flf.is_freeze_hold(reason) is True
        assert flf.is_reviewable_freeze_hold(reason) is False
        assert flf.freeze_due(reason) is False

    def test_classroom_opening_counts_as_rendered_advance_content(self):
        reason = flf.ADVANCE_SNAPSHOT_PREFIX + '|{}'
        html = '<section data-dn-classroom-opening="1">One spot</section>'
        assert flf.automatic_snapshot_has_rendered_rows(reason, html) is True

    def test_horizon_marker_for_2359_slot_is_due_after_midnight(self):
        import pytz

        eastern = pytz.timezone('America/New_York')
        slot = eastern.localize(datetime(2026, 9, 18, 23, 59))
        release = slot + timedelta(seconds=flf.RELEASE_DELAY_SECONDS)
        reason = flf.ADVANCE_SNAPSHOT_PREFIX + '|' + json.dumps({
            'slot_at': slot.astimezone(timezone.utc).isoformat(),
            'release_at': release.astimezone(timezone.utc).isoformat(),
            'no_send': 'horizon_empty',
        })
        user = {
            'id': 'u-midnight', 'timezone': 'America/New_York',
            'digest_time': '23:59',
        }

        state, intended = flf.horizon_empty_marker_state(
            reason, user, now=(release + timedelta(seconds=30)).astimezone(
                timezone.utc))

        assert state == 'due'
        assert intended == slot.astimezone(timezone.utc).isoformat()

    def test_overnight_horizon_marker_is_due_at_morning_release(self):
        import pytz

        eastern = pytz.timezone('America/New_York')
        slot = eastern.localize(datetime(2026, 9, 18, 19, 0))
        release = eastern.localize(datetime(2026, 9, 19, 6, 1))
        reason = flf.ADVANCE_SNAPSHOT_PREFIX + '|' + json.dumps({
            'slot_at': slot.astimezone(timezone.utc).isoformat(),
            'release_at': release.astimezone(timezone.utc).isoformat(),
            'no_send': 'horizon_empty',
            'overnight_hold': True,
        })
        user = {
            'id': 'u-overnight', 'timezone': 'America/New_York',
            'digest_time': '19:00',
        }

        state, intended = flf.horizon_empty_marker_state(
            reason, user, now=release + timedelta(seconds=30))

        assert state == 'due'
        assert intended == slot.astimezone(timezone.utc).isoformat()

    def test_second_daily_slot_marker_is_valid_for_its_exact_slot(self):
        slot = datetime(2026, 9, 18, 11, 0, tzinfo=timezone.utc)
        release = slot + timedelta(seconds=flf.RELEASE_DELAY_SECONDS)
        reason = flf.ADVANCE_SNAPSHOT_PREFIX + '|' + json.dumps({
            'slot_at': slot.isoformat(),
            'release_at': release.isoformat(),
            'no_send': 'horizon_empty',
        })
        user = {
            'id': 'u-two-slots', 'timezone': 'UTC',
            'digest_time': '07:00,11:00',
        }

        state, intended = flf.horizon_empty_marker_state(
            reason, user, now=release + timedelta(seconds=30))

        assert state == 'due'
        assert intended == slot.isoformat()

    def test_automatic_snapshot_with_bad_release_time_is_expired(self):
        reason = flf.ADVANCE_SNAPSHOT_PREFIX + '|{"release_at": "??"}'

        assert flf.automatic_snapshot_expired(reason) is True

    def test_automatic_snapshot_cannot_send_after_its_staleness_ceiling(self):
        now = datetime(2026, 9, 1, 20, 0, tzinfo=timezone.utc)
        reason = flf.ADVANCE_SNAPSHOT_PREFIX + '|' + json.dumps({
            'release_at': '2026-09-01T11:00:00+00:00',
        })

        assert flf.automatic_snapshot_expired(reason, now=now) is True

    def test_normal_first_letter_keeps_legacy_due_behavior(self):
        assert flf.automatic_snapshot_expired(
            flf.REASON_PREFIX + '|{"release_at": "??"}') is False


# ---------------------------------------------------------- eligibility

class TestEligibility:
    def _now_before_slot(self, db, uid, minutes_before):
        """An aware 'now' that lands minutes_before the user's next slot."""
        import digest_recovery
        user = db.get_user(uid)
        now = datetime.now(timezone.utc)
        slot = digest_recovery.scheduled_send_local(user, now)
        if slot <= now.astimezone(slot.tzinfo):
            # Ask for tomorrow's slot instead of adding a day: the slot
            # carries a fixed UTC offset, so slot + 1 day is an hour off
            # across a clock change (Oct 31 -> Nov 1).
            slot = digest_recovery.scheduled_send_local(
                user, now + timedelta(days=1))
        return (slot - timedelta(minutes=minutes_before)) \
            .astimezone(timezone.utc)

    def test_new_family_in_window_is_eligible(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        uid = _mk_user(db)
        now = self._now_before_slot(db, uid, 90)
        ok, why = flf.eligible(db, db.get_user(uid), now)
        assert ok, why

    def test_live_ledger_founder_gets_an_advance_build_without_review_flag(
            self, db, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        monkeypatch.setenv('LETTER_LEDGER_LIVE_ENABLED', '1')
        monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
        monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
        monkeypatch.setenv('FIRST_LETTER_FREEZE_COUNT', '0')
        uid = _mk_user(
            db, email='alixgrosbard@gmail.com', gid='g-founder')
        now = self._now_before_slot(db, uid, 120)

        ok, why = flf.eligible(db, db.get_user(uid), now)

        assert ok, why
        assert uid in flf._candidates(db)

    def test_live_ledger_uses_20_without_retired_master_switch(
            self, db, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        monkeypatch.setenv('LETTER_LEDGER_LIVE_ENABLED', '1')
        monkeypatch.delenv('ONESHOT_DIGEST_ENABLED', raising=False)
        monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
        uid = _mk_user(
            db, email='alixgrosbard@gmail.com', gid='g-founder')
        now = self._now_before_slot(db, uid, 120)

        ok, _why = flf.eligible(db, db.get_user(uid), now)

        assert ok is True

    def test_live_ledger_cannot_dispatch_a_multi_slot_account(
            self, db, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        monkeypatch.setenv('LETTER_LEDGER_LIVE_ENABLED', '1')
        monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
        monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
        uid = _mk_user(
            db, email='alixgrosbard@gmail.com', gid='g-founder',
            digest_time='07:00,19:00')
        now = self._now_before_slot(db, uid, 120)

        ok, _why = flf.eligible(db, db.get_user(uid), now)

        assert ok is False
        assert uid not in flf._candidates(db)

    def test_live_flag_cannot_dispatch_a_legacy_first_letter_family(
            self, db, monkeypatch):
        """Live ledger scope and legacy review scope are separate gates."""
        monkeypatch.delenv(FLAG, raising=False)
        monkeypatch.setenv('LETTER_LEDGER_LIVE_ENABLED', '1')
        monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
        monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
        founder = _mk_user(
            db, email='alixgrosbard@gmail.com', gid='g-founder')
        customer = _mk_user(
            db, email='new-family@example.com', gid='g-customer')

        candidates = flf._candidates(db)

        assert founder in candidates
        assert customer not in candidates
        now = self._now_before_slot(db, customer, 120)
        ok, why = flf.eligible(db, db.get_user(customer), now)
        assert ok is False
        assert why == 'legacy freeze flag off'

    def test_too_close_to_slot_is_not(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        uid = _mk_user(db)
        now = self._now_before_slot(db, uid, 5)
        ok, why = flf.eligible(db, db.get_user(uid), now)
        assert not ok and 'too close' in why

    def test_outside_lead_window_is_not(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        uid = _mk_user(db)
        now = self._now_before_slot(db, uid, 60 * (flf.lead_hours() + 2))
        ok, why = flf.eligible(db, db.get_user(uid), now)
        assert not ok

    def test_established_family_is_not(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        uid = _mk_user(db)
        for _ in range(flf.freeze_count()):
            db.log_digest(5, 3, '<p>old letter</p>', user_id=uid)
        now = self._now_before_slot(db, uid, 90)
        ok, why = flf.eligible(db, db.get_user(uid), now)
        assert not ok and 'first-letters' in why

    def test_open_freeze_hold_blocks_a_second_build(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        uid = _mk_user(db)
        _park(db, uid, 'frozen@example.com',
              datetime.now(timezone.utc).isoformat())
        now = self._now_before_slot(db, uid, 90)
        ok, why = flf.eligible(db, db.get_user(uid), now)
        assert not ok and 'already waiting' in why

    def test_accounts_env_narrows(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv('FIRST_LETTER_FREEZE_ACCOUNTS',
                           'someoneelse@example.com')
        uid = _mk_user(db)
        now = self._now_before_slot(db, uid, 90)
        ok, why = flf.eligible(db, db.get_user(uid), now)
        assert not ok and 'ACCOUNTS' in why


# ----------------------------------------------------------- sender mark

class TestSenderMark:
    def test_automatic_advance_context_uses_the_job_day(self):
        class Db:
            def get_digest_job(self, _job_id):
                return {
                    'trigger_source': 'freeze_build',
                    'created_at': '2026-09-01 09:00:00',
                }

        user = {
            'email': 'alixgrosbard@gmail.com',
            'timezone': 'America/New_York', 'digest_time': '07:00',
        }

        context = flf.require_advance_build_context(
            Db(), user, 'job-1',
            now=datetime(2026, 9, 1, 9, 5, tzinfo=timezone.utc))

        assert context['delivery_day'] == '2026-09-01'
        assert context['release_at'] == '2026-09-01T11:01:00+00:00'

    def test_stale_automatic_build_cannot_roll_forward_to_tomorrow(self):
        class Db:
            def get_digest_job(self, _job_id):
                return {
                    'trigger_source': 'freeze_build',
                    'created_at': '2026-09-01 09:00:00',
                }

        user = {
            'email': 'alixgrosbard@gmail.com',
            'timezone': 'America/New_York', 'digest_time': '07:00',
        }

        with pytest.raises(RuntimeError, match='scheduled slot has passed'):
            flf.require_advance_build_context(
                Db(), user, 'job-1',
                now=datetime(2026, 9, 1, 11, 1, tzinfo=timezone.utc))

    def test_advance_job_lookup_error_refuses_the_early_send(self):
        class Db:
            def get_digest_job(self, _job_id):
                raise RuntimeError('database unavailable')

        class S:
            pass

        with pytest.raises(RuntimeError, match='database unavailable'):
            flf.arm_sender_for_job(
                S(), Db(), {'id': 'u1'}, 'job-1', automatic=True)

    def test_freeze_build_trigger_stamps(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        uid = _mk_user(db)
        jid = db.create_digest_job(uid, trigger_source='freeze_build')

        class S:
            pass
        s = S()
        assert flf.maybe_mark_sender(s, db, db.get_user(uid), jid) is True
        assert s._freeze_park['release_at']
        # release_at parses and sits in the future
        release = datetime.fromisoformat(s._freeze_park['release_at'])
        assert release > datetime.now(timezone.utc) - timedelta(minutes=5)

    def test_ordinary_trigger_does_not(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        uid = _mk_user(db)
        jid = db.create_digest_job(uid, trigger_source='scheduled')

        class S:
            pass
        s = S()
        assert flf.maybe_mark_sender(s, db, db.get_user(uid), jid) is False
        assert not hasattr(s, '_freeze_park')

    def test_past_window_family_sends_instead_of_parking(self, db,
                                                         monkeypatch):
        """A manual send that landed between dispatch and render moves
        the family past the window — the build must send, not park #3."""
        monkeypatch.setenv(FLAG, '1')
        uid = _mk_user(db)
        for _ in range(flf.freeze_count()):
            db.log_digest(5, 3, '<p>old</p>', user_id=uid)
        jid = db.create_digest_job(uid, trigger_source='freeze_build')

        class S:
            pass
        s = S()
        assert flf.maybe_mark_sender(s, db, db.get_user(uid), jid) is False


# ------------------------------------------------------- scheduled skip

class TestFreezeCount:
    """Founder 2026-08-31: first two letters only, not the fleet."""

    def test_unset_is_two(self, monkeypatch):
        monkeypatch.delenv('FIRST_LETTER_FREEZE_COUNT', raising=False)
        assert flf.freeze_count() == 2

    def test_clamps_to_five(self, monkeypatch):
        monkeypatch.setenv('FIRST_LETTER_FREEZE_COUNT', '99')
        assert flf.freeze_count() == 5

    def test_zero_is_a_real_off(self, monkeypatch):
        monkeypatch.setenv('FIRST_LETTER_FREEZE_COUNT', '0')
        assert flf.freeze_count() == 0

    def test_junk_falls_back_to_two(self, monkeypatch):
        monkeypatch.setenv('FIRST_LETTER_FREEZE_COUNT', 'nope')
        assert flf.freeze_count() == 2

    def test_the_sweep_does_not_scan_the_fleet(self):
        """Keep it for the first two. Growing _candidates past that
        window is the fleet expand Alix said no to.

        2026-09-09: the recency SQL moved into
        database.py/database_pg.py's first_letters_candidate_user_ids (a
        Postgres migration fix -- SQLite's datetime('now', '-30 days') has
        no Postgres equivalent by that name), so the 30-day window now
        shows up as _candidates' own call argument instead of a literal in
        its SQL text."""
        import inspect
        src = inspect.getsource(flf._candidates)
        assert 'freeze_count()' in src
        assert 'recent_days=30' in src
        elig = inspect.getsource(flf.eligible)
        assert 'within_first_letters' in elig


class TestScheduledSkip:
    def test_open_freeze_row_skips_the_rebuild(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        uid = _mk_user(db)
        _park(db, uid, 'frozen@example.com',
              datetime.now(timezone.utc).isoformat())
        assert flf.skip_for_open_freeze(db, uid) is True

    def test_freeze_build_job_is_exempt(self, db, monkeypatch):
        """The freeze build itself must reach the renderer."""
        monkeypatch.setenv(FLAG, '1')
        uid = _mk_user(db)
        _park(db, uid, 'frozen@example.com',
              datetime.now(timezone.utc).isoformat())
        jid = db.create_digest_job(uid, trigger_source='freeze_build')
        assert flf.skip_for_open_freeze(db, uid, jid) is False

    def test_no_hold_means_normal_build(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        uid = _mk_user(db)
        assert flf.skip_for_open_freeze(db, uid) is False

    def test_advance_snapshot_skips_scheduled_rebuild_without_review_flag(
            self, db, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        monkeypatch.setenv('LETTER_LEDGER_LIVE_ENABLED', '1')
        monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
        uid = _mk_user(
            db, email='alixgrosbard@gmail.com', gid='g-founder')
        _park_advance(
            db, uid, 'alixgrosbard@gmail.com',
            datetime.now(timezone.utc).isoformat())
        scheduled = db.create_digest_job(uid, trigger_source='scheduled')
        advance = db.create_digest_job(uid, trigger_source='freeze_build')

        assert flf.skip_for_open_freeze(db, uid, scheduled) is True
        assert flf.skip_for_open_freeze(db, uid, advance) is False


class TestAbandonRebuild:
    """The one skip seam both send paths call. A parked letter must
    close the rebuild as skipped so 7am does not rewrite it."""

    def test_marks_the_job_skipped(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        uid = _mk_user(db)
        _park(db, uid, 'frozen@example.com',
              datetime.now(timezone.utc).isoformat())
        jid = db.create_digest_job(uid, trigger_source='scheduled')
        assert flf.abandon_rebuild(db, uid, jid, where='test') is True
        job = db.get_digest_job(jid)
        assert job['status'] == 'skipped'
        assert 'owns this letter' in (job.get('error') or '')

    def test_freeze_build_is_not_abandoned(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        uid = _mk_user(db)
        _park(db, uid, 'frozen@example.com',
              datetime.now(timezone.utc).isoformat())
        jid = db.create_digest_job(uid, trigger_source='freeze_build')
        assert flf.abandon_rebuild(db, uid, jid) is False
        assert db.get_digest_job(jid)['status'] != 'skipped'

    def test_flag_off_is_a_no_op(self, db, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        uid = _mk_user(db)
        _park(db, uid, 'frozen@example.com',
              datetime.now(timezone.utc).isoformat())
        jid = db.create_digest_job(uid, trigger_source='scheduled')
        assert flf.abandon_rebuild(db, uid, jid) is False

    def test_user_path_skips_before_the_live_branch(self):
        """Felicia / Rachel hole: 2.0 live returns inside
        run_digest_for_user and never saw the household skip."""
        import inspect
        import main
        src = inspect.getsource(main.run_digest_for_user)
        assert 'abandon_rebuild' in src
        assert src.find('abandon_rebuild') < src.find(
            '_run_oneshot_live_digest')
        hh = inspect.getsource(main.run_digest_for_household)
        assert 'abandon_rebuild' in hh

    def test_run_digest_for_user_returns_without_rebuilding(
            self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **kw: db)
        uid = _mk_user(db, email='skipuser@example.com', gid='g-skip')
        _park(db, uid, 'skipuser@example.com',
              datetime.now(timezone.utc).isoformat())
        jid = db.create_digest_job(uid, trigger_source='scheduled')

        class _CredsCalled(Exception):
            pass

        def _boom(_uid):
            raise _CredsCalled(_uid)

        import auth
        monkeypatch.setattr(auth, 'get_user_credentials', _boom)
        assert main.run_digest_for_user(uid, job_id=jid) is None
        job = db.get_digest_job(jid)
        assert job['status'] == 'skipped'

    def test_admin_preview_is_not_skipped(self, db, monkeypatch):
        """A non-prod render_variant still rebuilds so she can look."""
        monkeypatch.setenv(FLAG, '1')
        import main
        monkeypatch.setattr(main, 'Database', lambda *a, **kw: db)
        uid = _mk_user(db, email='preview@example.com', gid='g-prev')
        _park(db, uid, 'preview@example.com',
              datetime.now(timezone.utc).isoformat())
        jid = db.create_digest_job(uid, trigger_source='direct')

        class _CredsCalled(Exception):
            pass

        import auth
        monkeypatch.setattr(auth, 'get_user_credentials',
                            lambda _uid: (_ for _ in ()).throw(
                                _CredsCalled(_uid)))
        with pytest.raises(_CredsCalled):
            main.run_digest_for_user(
                uid, job_id=jid, render_variant='new')


# ------------------------------------------------------------- releaser

class TestReleaser:
    def _run_releaser(self, db, monkeypatch):
        import web_server
        sent_calls = []
        monkeypatch.setattr(
            web_server, '_send_held_digest_snapshot',
            lambda hold, recipients, **kwargs: (
                sent_calls.append((hold['id'], list(recipients)))
                or (list(recipients), [])))
        monkeypatch.setattr(web_server, 'Database', lambda: db)
        web_server._release_expired_review_holds()
        return sent_calls

    def test_due_freeze_row_sends_exact_snapshot(self, db, monkeypatch):
        uid = _mk_user(db)
        past = (datetime.now(timezone.utc)
                - timedelta(minutes=2)).isoformat()
        hid = _park(db, uid, 'frozen@example.com', past)
        sent = self._run_releaser(db, monkeypatch)
        assert sent and sent[0][0] == hid
        hold = db.get_held_digest(hid)
        assert hold['status'] == 'released'
        # The release wrote the same history row a normal send writes.
        with neutral_session(db) as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM digest_history WHERE user_id = ?",
                (uid,)).fetchone()
        assert row[0] == 1
        # ...and minted a success job row so the catch-up loop reads
        # today as delivered instead of re-firing every 30 minutes.
        job = db.get_latest_digest_job(uid)
        assert job['trigger_source'] == 'freeze_release'
        assert job['status'] == 'success'

    def test_not_yet_due_freeze_row_waits(self, db, monkeypatch):
        uid = _mk_user(db)
        future = (datetime.now(timezone.utc)
                  + timedelta(hours=2)).isoformat()
        hid = _park(db, uid, 'frozen@example.com', future)
        sent = self._run_releaser(db, monkeypatch)
        assert sent == []
        assert db.get_held_digest(hid)['status'] == 'held'

    def test_due_zero_row_automatic_snapshot_is_blocked(
            self, db, monkeypatch):
        import email_service
        uid = _mk_user(db)
        past = (datetime.now(timezone.utc)
                - timedelta(minutes=2)).isoformat()
        hid = _park_advance(
            db, uid, 'frozen@example.com', past,
            html='<html><p>We found nothing.</p></html>')
        provider_calls = []
        monkeypatch.setattr(
            email_service, 'send_email',
            lambda **kwargs: (provider_calls.append(kwargs)
                              or {'id': 'founder-hold-alert-1'}))

        sent = self._run_releaser(db, monkeypatch)
        repeated = self._run_releaser(db, monkeypatch)

        assert sent == []
        assert repeated == []
        assert db.get_held_digest(hid)['status'] == 'release_failed_empty'
        assert len(provider_calls) == 1
        row = db.get_lifecycle_send(
            'founder', 'founder_ops', 'incident', f'held-delivery:{hid}')
        assert row['send_status'] == 'sent'
        assert row['provider_message_id'] == 'founder-hold-alert-1'
        assert row['episode_id'] == f'held-delivery:{hid}'

    def test_due_horizon_empty_marker_retires_without_sending_or_alerting(
            self, db, monkeypatch):
        uid = _mk_user(db)
        hid, _reason = _current_horizon_marker(db, uid)
        alerts = []
        founder_alerts = []
        monkeypatch.setattr(
            flf, 'alert_advance_failure',
            lambda subject, body: alerts.append((subject, body)) or True)
        monkeypatch.setattr(
            'founder_ops.send_founder_alert',
            lambda *args, **kwargs: founder_alerts.append((args, kwargs))
            or {'status': 'submitted'})

        sent = self._run_releaser(db, monkeypatch)

        assert sent == []
        assert db.get_held_digest(hid)['status'] == 'superseded'
        assert alerts == []
        assert founder_alerts == []
        with neutral_session(db) as conn:
            assert conn.execute(
                'SELECT COUNT(*) FROM digest_history WHERE user_id = ?',
                (uid,)).fetchone()[0] == 0
        proof = db.get_latest_digest_job(uid)
        assert proof['trigger_source'] == 'horizon_empty'
        assert proof['status'] == 'success'
        assert 'without email' in proof['error']

    def test_horizon_empty_marker_stays_held_until_service_proof_succeeds(
            self, db, monkeypatch):
        uid = _mk_user(db)
        hid, _reason = _current_horizon_marker(db, uid)
        real_record = db.record_horizon_empty_proof
        monkeypatch.setattr(
            db, 'record_horizon_empty_proof',
            lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError('db busy')))

        assert self._run_releaser(db, monkeypatch) == []
        assert db.get_held_digest(hid)['status'] == 'held'

        monkeypatch.setattr(db, 'record_horizon_empty_proof', real_record)
        assert self._run_releaser(db, monkeypatch) == []
        assert db.get_held_digest(hid)['status'] == 'superseded'
        assert db.get_latest_digest_job(uid)['trigger_source'] == 'horizon_empty'

    def test_stale_horizon_empty_marker_expires_without_service_proof(
            self, db, monkeypatch):
        import digest_recovery

        uid = _mk_user(db, tz='UTC')
        user = db.get_user(uid)
        now = datetime.now(timezone.utc)
        current_slot = digest_recovery.scheduled_send_local(user, now)
        stale_slot = current_slot - timedelta(days=1)
        reason = flf.ADVANCE_SNAPSHOT_PREFIX + '|' + json.dumps({
            'slot_at': stale_slot.astimezone(timezone.utc).isoformat(),
            'release_at': (stale_slot + timedelta(
                seconds=flf.RELEASE_DELAY_SECONDS)).astimezone(
                    timezone.utc).isoformat(),
            'no_send': 'horizon_empty', 'items_count': 0,
        })
        hid = db.create_held_digest(
            uid, 'frozen@example.com', reason, '<html></html>')

        assert self._run_releaser(db, monkeypatch) == []

        assert db.get_held_digest(hid)['status'] == 'expired'
        with neutral_session(db) as conn:
            assert conn.execute(
                "SELECT COUNT(*) FROM digest_jobs "
                "WHERE user_id = ? AND trigger_source = 'horizon_empty'",
                (uid,)).fetchone()[0] == 0
        assert digest_recovery.has_letter_today(
            db, db.get_user(uid), datetime.now(timezone.utc)) is False
        assert db.get_active_hold_for_user(uid) is None

    def test_invalid_horizon_empty_marker_fails_closed_without_service_proof(
            self, db, monkeypatch):
        import digest_recovery

        uid = _mk_user(db, tz='UTC')
        reason = flf.ADVANCE_SNAPSHOT_PREFIX + '|' + json.dumps({
            'slot_at': 'not-a-slot', 'release_at': 'not-a-release',
            'no_send': 'horizon_empty', 'items_count': 0,
        })
        hid = db.create_held_digest(
            uid, 'frozen@example.com', reason, '<html></html>')

        assert self._run_releaser(db, monkeypatch) == []

        assert db.get_held_digest(hid)['status'] == 'expired'
        with neutral_session(db) as conn:
            assert conn.execute(
                "SELECT COUNT(*) FROM digest_jobs "
                "WHERE user_id = ? AND trigger_source = 'horizon_empty'",
                (uid,)).fetchone()[0] == 0
        assert digest_recovery.has_letter_today(
            db, db.get_user(uid), datetime.now(timezone.utc)) is False

    def test_horizon_empty_marker_must_claim_ownership_before_proof(
            self, db, monkeypatch):
        uid = _mk_user(db)
        hid, _reason = _current_horizon_marker(db, uid)
        real_transition = db.transition_held_digest_status

        def lose_claim(hold_id, expected, new):
            if hold_id == hid and expected == 'held' and new == 'releasing':
                return False
            return real_transition(hold_id, expected, new)

        monkeypatch.setattr(db, 'transition_held_digest_status', lose_claim)

        assert self._run_releaser(db, monkeypatch) == []
        assert db.get_held_digest(hid)['status'] == 'held'
        with neutral_session(db) as conn:
            assert conn.execute(
                "SELECT COUNT(*) FROM digest_jobs "
                "WHERE user_id = ? AND trigger_source = 'horizon_empty'",
                (uid,)).fetchone()[0] == 0

    def test_horizon_empty_service_proof_is_idempotent_for_one_marker(
            self, db, monkeypatch):
        uid = _mk_user(db)
        hid, _reason = _current_horizon_marker(db, uid)

        assert self._run_releaser(db, monkeypatch) == []
        assert db.get_held_digest(hid)['status'] == 'superseded'
        # Simulate a crash after the proof committed but before retirement.
        assert db.update_held_digest_status(hid, 'held') is True
        assert self._run_releaser(db, monkeypatch) == []

        with neutral_session(db) as conn:
            rows = conn.execute(
                "SELECT id, status, error FROM digest_jobs "
                "WHERE user_id = ? AND trigger_source = 'horizon_empty'",
                (uid,)).fetchall()
        assert len(rows) == 1
        assert rows[0][1] == 'success'
        assert 'slot_at=' in rows[0][2]
        assert db.get_held_digest(hid)['status'] == 'superseded'

    def test_atomic_horizon_proof_never_enters_generic_stale_job_retry(
            self, db):
        uid = _mk_user(db)
        proof_id = db.record_horizon_empty_proof(
            uid, proof_key='hold-77',
            intended_slot='2026-09-18T11:00:00+00:00',
            parent_job_id='held_digest:77')
        with neutral_session(db) as conn:
            conn.execute(
                "UPDATE digest_jobs SET created_at = datetime('now', '-1 day'), "
                "completed_at = datetime('now', '-1 day') WHERE id = ?",
                (proof_id,))

        expired = db.expire_stale_digest_jobs(max_age_minutes=1)

        assert expired == []
        proof = db.get_digest_job(proof_id)
        assert proof['status'] == 'success'
        with neutral_session(db) as conn:
            assert conn.execute(
                'SELECT COUNT(*) FROM digest_jobs WHERE user_id = ?',
                (uid,)).fetchone()[0] == 1

    def test_horizon_proof_normalizes_and_matches_only_its_utc_slot(self, db):
        uid = _mk_user(db)
        proof_id = db.record_horizon_empty_proof(
            uid, proof_key='normalized-slot',
            intended_slot='2026-09-18T07:00:00-04:00')

        proof = db.get_digest_job(proof_id)
        assert 'slot_at=2026-09-18T11:00:00+00:00' in proof['error']
        assert db.has_horizon_empty_proof_for_slot(
            uid, '2026-09-18T11:00:00Z') is True
        assert db.has_horizon_empty_proof_for_slot(
            uid, '2026-09-18T15:00:00Z') is False

    def test_founder_test_horizon_marker_retires_without_service_proof(
            self, db, monkeypatch):
        uid = _mk_user(db, email=flf.FOUNDER_TEST_EMAIL)
        hid, reason = _current_horizon_marker(
            db, uid, founder_test=True)
        assert flf.is_founder_test_hold(reason) is True

        assert self._run_releaser(db, monkeypatch) == []

        assert db.get_held_digest(hid)['status'] == 'superseded'
        with neutral_session(db) as conn:
            assert conn.execute(
                "SELECT COUNT(*) FROM digest_jobs "
                "WHERE user_id = ? AND trigger_source = 'horizon_empty'",
                (uid,)).fetchone()[0] == 0

    def test_due_automatic_snapshot_with_a_rendered_row_releases(
            self, db, monkeypatch):
        uid = _mk_user(db)
        past = (datetime.now(timezone.utc)
                - timedelta(minutes=2)).isoformat()
        hid = _park_advance(
            db, uid, 'frozen@example.com', past,
            html='<table data-dn-one-brain-row="1"><tr></tr></table>')

        sent = self._run_releaser(db, monkeypatch)

        assert sent and sent[0][0] == hid
        assert db.get_held_digest(hid)['status'] == 'released'

    def test_stale_automatic_snapshot_expires_and_alerts_without_sending(
            self, db, monkeypatch):
        uid = _mk_user(db)
        stale = (datetime.now(timezone.utc)
                 - timedelta(hours=7)).isoformat()
        hid = _park_advance(db, uid, 'frozen@example.com', stale)
        alerts = []
        monkeypatch.setattr(
            flf, 'alert_advance_failure',
            lambda subject, body: alerts.append((subject, body)) or True)

        sent = self._run_releaser(db, monkeypatch)

        assert sent == []
        assert db.get_held_digest(hid)['status'] == 'expired'
        assert len(alerts) == 1
        assert 'stale' in alerts[0][0].lower()

    def test_already_lettered_family_is_superseded_not_double_sent(
            self, db, monkeypatch):
        """A manual send raced ahead — the frozen copy must die quietly."""
        uid = _mk_user(db)
        past = (datetime.now(timezone.utc)
                - timedelta(minutes=2)).isoformat()
        hid = _park(db, uid, 'frozen@example.com', past)
        import digest_recovery
        monkeypatch.setattr(digest_recovery, 'has_letter_today',
                            lambda db_, user, now: True)
        sent = self._run_releaser(db, monkeypatch)
        assert sent == []
        assert db.get_held_digest(hid)['status'] == 'superseded'

    def test_hand_edit_is_what_sends(self, db, monkeypatch):
        """The whole point: the stored (edited) bytes go out verbatim."""
        uid = _mk_user(db)
        past = (datetime.now(timezone.utc)
                - timedelta(minutes=2)).isoformat()
        hid = _park(db, uid, 'frozen@example.com', past,
                    html='<p>machine draft</p>')
        assert db.update_held_digest_content(
            hid, html='<p>hand-fixed</p>') is True

        import web_server
        captured = {}
        monkeypatch.setattr(
            web_server, '_send_held_digest_snapshot',
            lambda hold, recipients, **kwargs: (
                captured.update(html=hold['html'])
                or (list(recipients), [])))
        monkeypatch.setattr(web_server, 'Database', lambda: db)
        web_server._release_expired_review_holds()
        assert captured.get('html') == '<p>hand-fixed</p>'


# ------------------------------------------------------------ edit rules

class TestReviewSurface:
    """The founder is NOT the reviewer (2026-08-30). The letter's whole
    contents must reach the app log, and nothing may be emailed to her."""

    def test_manifest_prints_every_row(self, capsys):
        parsed = {
            'events': [{'title': 'First day at Riverside',
                        'child': 'Paisley', 'date': '2026-09-02'}],
            'action_items': [{'task': 'Sign the media release form',
                              'child': 'Paisley', 'deadline': '2026-09-01'}],
            'schedule_changes': [{'title': 'Early dismissal',
                                  'child': 'Family', 'date': '2026-09-04'}],
            'items_to_bring': [{'item': 'Water bottle', 'child': 'Paisley'}],
            'summary': 'Two forms are due before the first day.',
            '_email_count': 41,
        }
        flf.log_review_manifest(7, 'felicia@example.com', 'Subj',
                                '2026-08-30T11:01:00+00:00',
                                parsed_data=parsed, html='<p>x</p>')
        out = capsys.readouterr().out
        assert 'BEGIN hold_id=7' in out and 'END hold_id=7' in out
        assert 'rows=4' in out and 'emails_read=41' in out
        # 2026-09-01: counts only. The log is a third party's pipeline and
        # it was carrying medication notes; no row text may appear.
        for needle in ('First day at Riverside', 'Sign the media release',
                       'Early dismissal', 'Water bottle', 'Paisley',
                       'Two forms are due', 'Subj'):
            assert needle not in out
        assert 'events=1' in out and 'todos=1' in out
        assert 'user=felicia' in out and 'felicia@example.com' not in out

    def test_no_founder_email_helper_survives(self):
        """Pinned: reintroducing an email-the-founder path is the defect."""
        assert not hasattr(flf, 'notify_founder_frozen')
        import inspect
        import digest_sender
        src = inspect.getsource(inspect.unwrap(
            digest_sender.DigestSender.generate_and_send))
        assert 'notify_founder_frozen' not in src
        assert 'log_review_manifest' in src

    def test_manifest_survives_a_junk_payload(self, capsys):
        assert flf.log_review_manifest(1, 'a@b.c', 's', 'when',
                                       parsed_data=None, html='') is True


class TestDiscardLever:
    def test_named_hold_is_superseded_and_rebuilds(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        uid = _mk_user(db)
        hid = _park(db, uid, 'frozen@example.com',
                    (datetime.now(timezone.utc)
                     + timedelta(hours=2)).isoformat())
        monkeypatch.setenv('FREEZE_DISCARD_HOLDS', str(hid))
        assert flf.discard_rejected_holds(db) == 1
        assert db.get_held_digest(hid)['status'] == 'superseded'
        # ...and with no open hold the family is buildable again.
        assert flf.skip_for_open_freeze(db, uid) is False

    def test_discarded_snapshot_dispatches_again_on_the_same_tick(
            self, db, monkeypatch):
        import digest_recovery

        monkeypatch.setenv(FLAG, '1')
        uid = _mk_user(db)
        user = db.get_user(uid)
        now = datetime.now(timezone.utc)
        slot = digest_recovery.scheduled_send_local(user, now)
        if slot <= now.astimezone(slot.tzinfo):
            slot = digest_recovery.scheduled_send_local(
                user, now + timedelta(days=1))
        now = (slot - timedelta(hours=2)).astimezone(timezone.utc)
        hid = _park(
            db, uid, 'frozen@example.com',
            (slot + timedelta(minutes=1)).astimezone(timezone.utc).isoformat())
        monkeypatch.setenv('FREEZE_DISCARD_HOLDS', str(hid))
        dispatched = []
        monkeypatch.setattr(
            flf, '_dispatch',
            lambda _db, got_uid: dispatched.append(got_uid) or 'replacement')

        result = flf.freeze_tick(db, now=now)

        assert result['discarded'] == 1
        assert result['dispatched'] == 1
        assert dispatched == [uid]
        assert db.get_held_digest(hid)['status'] == 'superseded'

    def test_unset_lever_touches_nothing(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.delenv('FREEZE_DISCARD_HOLDS', raising=False)
        uid = _mk_user(db)
        hid = _park(db, uid, 'frozen@example.com',
                    datetime.now(timezone.utc).isoformat())
        assert flf.discard_rejected_holds(db) == 0
        assert db.get_held_digest(hid)['status'] == 'held'

    def test_unknown_id_is_a_no_op(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv('FREEZE_DISCARD_HOLDS', '999999')
        uid = _mk_user(db)
        hid = _park(db, uid, 'frozen@example.com',
                    datetime.now(timezone.utc).isoformat())
        assert flf.discard_rejected_holds(db) == 0
        assert db.get_held_digest(hid)['status'] == 'held'


class TestEditRules:
    def test_released_rows_are_immutable(self, db):
        uid = _mk_user(db)
        hid = _park(db, uid, 'frozen@example.com',
                    datetime.now(timezone.utc).isoformat())
        db.update_held_digest_status(hid, 'released')
        assert db.update_held_digest_content(hid, html='<p>x</p>') is False


# -------------------------------------------------- wasted May-1 lookback

class TestWastedLookback:
    def test_empty_store_releases_a_spent_claim(self, db, monkeypatch):
        import oneshot_digest
        uid = _mk_user(db)
        released = {}
        monkeypatch.setattr(oneshot_digest, '_lookback_already_claimed',
                            lambda db_, u: True)
        monkeypatch.setattr(oneshot_digest, '_release_may1_lookback',
                            lambda db_, u: released.setdefault('uid', u))
        assert flf.maybe_release_wasted_lookback(
            db, db.get_user(uid)) is True
        assert released['uid'] == uid

    def test_a_full_store_keeps_its_claim(self, db, monkeypatch):
        import oneshot_digest
        uid = _mk_user(db)
        monkeypatch.setattr(oneshot_digest, '_lookback_already_claimed',
                            lambda db_, u: True)
        monkeypatch.setattr(
            flf, '_store_row_count',
            lambda db_, u, t: flf.EMPTY_STORE_MAX_ROWS + 5)
        called = {}
        monkeypatch.setattr(oneshot_digest, '_release_may1_lookback',
                            lambda db_, u: called.setdefault('hit', True))
        assert flf.maybe_release_wasted_lookback(
            db, db.get_user(uid)) is False
        assert not called

    def test_unspent_claim_is_left_alone(self, db, monkeypatch):
        import oneshot_digest
        uid = _mk_user(db)
        monkeypatch.setattr(oneshot_digest, '_lookback_already_claimed',
                            lambda db_, u: False)
        assert flf.maybe_release_wasted_lookback(
            db, db.get_user(uid)) is False


# ------------------------------------------- a park is not a sent letter

class TestParkIsNotASentLetter:
    """A parked build delivered nothing.

    Found in live review 2026-08-30: a park finalized its job as 'success',
    so digest_recovery.has_letter_today read the family as already served.
    That silently blocked Felicia's rebuild after her hold was discarded —
    and, far worse, would have told the recovery sweep a family had a
    letter on a morning its release failed and they had none.
    """

    def test_parked_sender_closes_the_job_as_skipped(self, db, monkeypatch):
        import main
        uid = _mk_user(db, email='park@example.com', gid='g-park')
        jid = db.create_digest_job(uid, trigger_source='freeze_build')

        class S:
            _freeze_parked = True

        assert main._finalize_freeze_park(db, jid, S()) is True
        job = db.get_digest_job(jid)
        assert job['status'] == 'skipped'

    def test_a_real_send_is_untouched(self, db):
        import main
        uid = _mk_user(db, email='sent@example.com', gid='g-sent')
        jid = db.create_digest_job(uid, trigger_source='scheduled')

        class S:
            pass

        assert main._finalize_freeze_park(db, jid, S()) is False
        job = db.get_digest_job(jid)
        assert job['status'] != 'skipped'

    def test_a_parked_family_does_not_read_as_lettered(self, db,
                                                       monkeypatch):
        """The property that matters: after a park, the recovery sweep and
        the freeze's own eligibility must still see an unserved family."""
        import digest_recovery
        import main
        from datetime import datetime, timezone
        uid = _mk_user(db, email='unserved@example.com', gid='g-unserved')
        jid = db.create_digest_job(uid, trigger_source='freeze_build')

        class S:
            _freeze_parked = True

        main._finalize_freeze_park(db, jid, S())
        user = db.get_user(uid)
        assert digest_recovery.has_letter_today(
            db, user, datetime.now(timezone.utc)) is False

    def test_a_success_job_still_reads_as_lettered(self, db):
        """Inverse: a genuine send must still stop the sweep."""
        import digest_recovery
        from datetime import datetime, timezone
        uid = _mk_user(db, email='served@example.com', gid='g-served')
        jid = db.create_digest_job(uid, trigger_source='scheduled')
        db.complete_digest_job(jid, status='success')
        user = db.get_user(uid)
        assert digest_recovery.has_letter_today(
            db, user, datetime.now(timezone.utc)) is True

    def test_the_sender_sets_the_flag_on_park(self):
        """Pinned at source: the park block must stamp _freeze_parked, or
        the caller silently records a delivery that never happened."""
        import inspect
        import digest_sender
        src = inspect.getsource(inspect.unwrap(
            digest_sender.DigestSender.generate_and_send))
        assert '_freeze_parked = True' in src
PREBUILD = 'DIGEST_PREBUILD_ENABLED'


class TestPrebuild:
    """DIGEST_PREBUILD_ENABLED: every family, scheduled never writes,
    park fail does not send. Flag off stays first-two-only."""

    def _now_before_slot(self, db, uid, minutes_before):
        import digest_recovery
        user = db.get_user(uid)
        now = datetime.now(timezone.utc)
        slot = digest_recovery.scheduled_send_local(user, now)
        if slot <= now.astimezone(slot.tzinfo):
            # Ask for tomorrow's slot instead of adding a day: the slot
            # carries a fixed UTC offset, so slot + 1 day is an hour off
            # across a clock change (Oct 31 -> Nov 1).
            slot = digest_recovery.scheduled_send_local(
                user, now + timedelta(days=1))
        return (slot - timedelta(minutes=minutes_before)) \
            .astimezone(timezone.utc)

    def _on(self, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv(PREBUILD, '1')
        monkeypatch.delenv('DIGEST_PREBUILD_ACCOUNTS', raising=False)
        monkeypatch.delenv('FIRST_LETTER_FREEZE_ACCOUNTS', raising=False)
        flf._household_list_failed = False

    def test_flag_off_is_first_letters_only(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.delenv(PREBUILD, raising=False)
        uid = _mk_user(db)
        for _ in range(flf.freeze_count()):
            db.log_digest(5, 3, '<p>old letter</p>', user_id=uid)
        now = self._now_before_slot(db, uid, 90)
        ok, why = flf.eligible(db, db.get_user(uid), now)
        assert not ok and 'first-letters' in why
        assert flf.prebuild_enabled() is False

    def test_prebuild_alone_is_a_no_op(self, db, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        monkeypatch.setenv(PREBUILD, '1')
        assert flf.prebuild_enabled() is False
        uid = _mk_user(db)
        jid = db.create_digest_job(uid, trigger_source='scheduled')
        assert flf.skip_scheduled_write(
            db, uid, jid, user=db.get_user(uid)) is False

    def test_established_family_is_eligible(self, db, monkeypatch):
        self._on(monkeypatch)
        uid = _mk_user(db)
        _old_letters(db, uid, 20)
        now = self._now_before_slot(db, uid, 90)
        ok, why = flf.eligible(db, db.get_user(uid), now)
        assert ok, why
        assert uid in flf._candidates(db)

    def test_evening_family_eligible_at_4pm_not_10am(self, db, monkeypatch):
        self._on(monkeypatch)
        uid = _mk_user(db, digest_time='19:00')
        user = db.get_user(uid)
        assert flf.lead_hours_for(user) == 3
        ok_4pm, why = flf.eligible(
            db, user, self._now_before_slot(db, uid, 180))
        assert ok_4pm, why
        ok_10am, why = flf.eligible(
            db, user, self._now_before_slot(db, uid, 9 * 60))
        assert not ok_10am and 'lead window' in why

    def test_morning_lead_is_six_hours(self, db, monkeypatch):
        self._on(monkeypatch)
        uid = _mk_user(db, digest_time='07:00')
        user = db.get_user(uid)
        assert flf.lead_hours_for(user) == 6
        ok, why = flf.eligible(
            db, user, self._now_before_slot(db, uid, 5 * 60 + 30))
        assert ok, why

    def test_too_close_is_allowed(self, db, monkeypatch):
        self._on(monkeypatch)
        uid = _mk_user(db)
        now = self._now_before_slot(db, uid, 5)
        ok, why = flf.eligible(db, db.get_user(uid), now)
        assert ok, why

    def test_first_letter_too_close_still_refuses(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.delenv(PREBUILD, raising=False)
        uid = _mk_user(db)
        now = self._now_before_slot(db, uid, 5)
        ok, why = flf.eligible(db, db.get_user(uid), now)
        assert not ok and 'too close' in why

    def test_leftover_first_letter_accounts_do_not_block_fleet(
            self, db, monkeypatch):
        self._on(monkeypatch)
        monkeypatch.setenv('FIRST_LETTER_FREEZE_ACCOUNTS',
                           'someoneelse@example.com')
        uid = _mk_user(db)
        now = self._now_before_slot(db, uid, 90)
        ok, why = flf.eligible(db, db.get_user(uid), now)
        assert ok, why

    def test_prebuild_accounts_narrows_only(self, db, monkeypatch):
        self._on(monkeypatch)
        monkeypatch.setenv('DIGEST_PREBUILD_ACCOUNTS',
                           'someoneelse@example.com')
        uid = _mk_user(db)
        for _ in range(20):
            db.log_digest(5, 3, '<p>old letter</p>', user_id=uid)
        now = self._now_before_slot(db, uid, 90)
        ok, why = flf.eligible(db, db.get_user(uid), now)
        assert not ok and 'first-letters' in why
        assert flf.user_on_prebuild(db.get_user(uid)) is False

    def test_scheduled_job_skips_with_no_hold(self, db, monkeypatch):
        self._on(monkeypatch)
        uid = _mk_user(db)
        jid = db.create_digest_job(uid, trigger_source='scheduled')
        assert flf.skip_scheduled_write(
            db, uid, jid, user=db.get_user(uid)) is True
        jid_cu = db.create_digest_job(uid, trigger_source='catch_up')
        assert flf.skip_scheduled_write(
            db, uid, jid_cu, user=db.get_user(uid)) is True

    def test_freeze_recovery_admin_still_write(self, db, monkeypatch):
        self._on(monkeypatch)
        uid = _mk_user(db)
        user = db.get_user(uid)
        for src in ('freeze_build', 'recovery', 'admin', 'direct'):
            jid = db.create_digest_job(uid, trigger_source=src)
            assert flf.skip_scheduled_write(db, uid, jid, user=user) is False, src

    def test_prebuild_off_scheduled_with_no_hold_still_writes(
            self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.delenv(PREBUILD, raising=False)
        uid = _mk_user(db)
        jid = db.create_digest_job(uid, trigger_source='scheduled')
        assert flf.skip_scheduled_write(
            db, uid, jid, user=db.get_user(uid)) is False

    def test_recovery_and_established_freeze_build_park(
            self, db, monkeypatch):
        self._on(monkeypatch)
        uid = _mk_user(db)
        for _ in range(20):
            db.log_digest(5, 3, '<p>old</p>', user_id=uid)
        user = db.get_user(uid)

        class S:
            pass

        s = S()
        jid = db.create_digest_job(uid, trigger_source='freeze_build')
        assert flf.maybe_mark_sender(s, db, user, jid) is True
        assert s._freeze_must_park is True
        assert s._freeze_park['release_at']

        s2 = S()
        jid_r = db.create_digest_job(uid, trigger_source='recovery')
        assert flf.maybe_mark_sender(s2, db, user, jid_r) is True
        assert s2._freeze_must_park is True

        s3 = S()
        jid_s = db.create_digest_job(uid, trigger_source='scheduled')
        assert flf.maybe_mark_sender(s3, db, user, jid_s) is False
        assert not hasattr(s3, '_freeze_park')

    def test_past_slot_releases_soon_not_tomorrow(self, db, monkeypatch):
        self._on(monkeypatch)
        uid = _mk_user(db, digest_time='07:00')
        user = db.get_user(uid)
        import digest_recovery
        now = datetime.now(timezone.utc)
        slot = digest_recovery.scheduled_send_local(user, now)
        if slot > now.astimezone(slot.tzinfo):
            now = (slot + timedelta(hours=2)).astimezone(timezone.utc)
        release = datetime.fromisoformat(flf.release_at_for(user, now))
        delta = (release - now).total_seconds()
        assert 0 < delta < 120

    def test_prebuild_off_past_slot_waits_until_tomorrow(
            self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.delenv(PREBUILD, raising=False)
        uid = _mk_user(db, digest_time='07:00')
        user = db.get_user(uid)
        import digest_recovery
        now = datetime.now(timezone.utc)
        slot = digest_recovery.scheduled_send_local(user, now)
        # Always two hours past today's slot. Only moving the clock when the
        # slot was still ahead left an evening run nine hours from tomorrow's
        # 7am, under the 12-hour bar, so this failed every night.
        now = (slot + timedelta(hours=2)).astimezone(timezone.utc)
        release = datetime.fromisoformat(flf.release_at_for(user, now))
        assert (release - now).total_seconds() > 12 * 3600

        intended = datetime.fromisoformat(flf.slot_at_for(user, now))
        assert release == intended + timedelta(
            seconds=flf.RELEASE_DELAY_SECONDS)

    def test_late_prebuild_slot_and_release_share_todays_intended_slot(
            self, db, monkeypatch):
        self._on(monkeypatch)
        uid = _mk_user(db, digest_time='07:00', tz='UTC')
        user = db.get_user(uid)
        slot = datetime(2026, 9, 18, 7, 0, tzinfo=timezone.utc)
        now = slot + timedelta(hours=2)

        intended_raw, release_raw = flf.slot_and_release_at_for(user, now)
        intended = datetime.fromisoformat(intended_raw)
        release = datetime.fromisoformat(release_raw)

        assert intended == slot
        assert release == now + timedelta(seconds=flf.RELEASE_DELAY_SECONDS)
        reason = flf.ADVANCE_SNAPSHOT_PREFIX + '|' + json.dumps({
            'slot_at': intended_raw, 'release_at': release_raw,
            'no_send': 'horizon_empty',
        })
        state, _ = flf.horizon_empty_marker_state(
            reason, user, now=release + timedelta(seconds=1))
        assert state == 'due'

    def test_stale_onboarding_flag_still_gets_a_letter(self, db, monkeypatch):
        """Scheduler treats a prior send as onboarded. Prebuild must too,
        or 7:00 skips them and freeze never writes."""
        self._on(monkeypatch)
        uid = _mk_user(db, email='stale@example.com', gid='g-stale')
        db.update_user(uid, onboarding_complete=0)
        _old_letters(db, uid)
        user = db.get_user(uid)
        assert uid in flf._candidates(db)
        now = self._now_before_slot(db, uid, 90)
        ok, why = flf.eligible(db, user, now)
        assert ok, why
        jid = db.create_digest_job(uid, trigger_source='scheduled')
        assert flf.skip_scheduled_write(db, uid, jid, user=user) is True

    def test_never_served_account_is_not_a_prebuild_candidate(
            self, db, monkeypatch):
        self._on(monkeypatch)
        uid = db.create_user('half@example.com', 'g-half', 'Half')
        assert uid not in flf._candidates(db)
        jid = db.create_digest_job(uid, trigger_source='scheduled')
        assert flf.skip_scheduled_write(
            db, uid, jid, user=db.get_user(uid)) is False

    def test_paired_partner_does_not_get_a_second_letter(
            self, db, monkeypatch):
        self._on(monkeypatch)
        primary = _mk_user(db, email='primary@example.com', gid='g-pri')
        partner = _mk_user(db, email='partner@example.com', gid='g-par')
        hh_id = db.get_user(primary)['household_id']
        db.update_user(partner, household_id=hh_id, role='partner')
        now = self._now_before_slot(db, primary, 90)
        assert primary in flf._candidates(db)
        assert partner not in flf._candidates(db)
        ok_p, why = flf.eligible(db, db.get_user(primary), now)
        assert ok_p, why
        ok_k, why = flf.eligible(db, db.get_user(partner), now)
        assert not ok_k
        jid = db.create_digest_job(partner, trigger_source='scheduled')
        assert flf.skip_scheduled_write(
            db, partner, jid, user=db.get_user(partner)) is True

    def test_legacy_scan_blip_keeps_household_primaries(self, db, monkeypatch):
        self._on(monkeypatch)
        uid = _mk_user(db, email='kept@example.com', gid='g-kept')
        legacy = db.create_user('legacy@example.com', 'g-leg', 'Legacy')
        with neutral_session(db) as conn:
            conn.execute("UPDATE users SET household_id = NULL WHERE id = ?",
                         (legacy,))
        orig = db.get_user

        def boom(i):
            if i == legacy:
                raise RuntimeError('blip')
            return orig(i)

        monkeypatch.setattr(db, 'get_user', boom)
        assert uid in flf._prebuild_candidates(db)

    def test_household_list_failure_does_not_silence_the_fleet(
            self, db, monkeypatch):
        self._on(monkeypatch)
        uid = _mk_user(db, email='fleet@example.com', gid='g-fleet')

        def boom():
            raise RuntimeError('down')

        monkeypatch.setattr(db, 'get_active_households', boom)
        assert flf._prebuild_candidates(db) == []
        jid = db.create_digest_job(uid, trigger_source='scheduled')
        assert flf.skip_scheduled_write(
            db, uid, jid, user=db.get_user(uid)) is False

    def test_household_list_failure_does_not_race_an_in_flight_freeze(
            self, db, monkeypatch):
        self._on(monkeypatch)
        uid = _mk_user(db, email='inflight@example.com', gid='g-inf')
        db.create_digest_job(uid, trigger_source='freeze_build')

        def boom():
            raise RuntimeError('down')

        monkeypatch.setattr(db, 'get_active_households', boom)
        flf._prebuild_candidates(db)
        jid = db.create_digest_job(uid, trigger_source='scheduled')
        assert flf.skip_scheduled_write(
            db, uid, jid, user=db.get_user(uid)) is True


@pytest.mark.parametrize('helper_cls', [TestEligibility, TestPrebuild])
@pytest.mark.parametrize('wall_now,expected_now', [
    ('2026-10-31T06:00:00+00:00', '2026-10-31T10:55:00+00:00'),
    ('2026-10-31T12:59:00+00:00', '2026-11-01T11:55:00+00:00'),
    ('2026-11-01T06:00:00+00:00', '2026-11-01T11:55:00+00:00'),
    ('2026-03-07T13:00:00+00:00', '2026-03-08T10:55:00+00:00'),
])
def test_before_slot_helpers_keep_local_time_across_dst(
        db, monkeypatch, helper_cls, wall_now, expected_now):
    """Five minutes before 7am stays 6:55am across both clock changes."""
    import digest_recovery
    wall_now = datetime.fromisoformat(wall_now)
    expected_now = datetime.fromisoformat(expected_now)

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return (wall_now.astimezone(tz) if tz is not None
                    else wall_now.replace(tzinfo=None))

    monkeypatch.setattr(__name__ + '.datetime', FrozenDateTime)
    uid = _mk_user(db)
    now = helper_cls()._now_before_slot(db, uid, 5)
    slot = digest_recovery.scheduled_send_local(db.get_user(uid), now)

    assert now == expected_now
    assert slot - now.astimezone(slot.tzinfo) == timedelta(minutes=5)
