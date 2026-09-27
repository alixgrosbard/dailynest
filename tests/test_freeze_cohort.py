"""Pre-builder cohort widening (FREEZE_COHORT_HOURS, 2026-09-01).

Meg Roth's 8pm letter was built four times on 2026-08-31 and killed
four times — three by silent worker crashes, one by a deploy. Nothing
she got was late; she got nothing. The fix is not a faster build, it is
building somewhere a crash is survivable: pre-build in the quiet hours,
park the exact bytes, and let the slot do a mail-out instead of a
13-minute render.

This pins the widening itself:
  * OFF (unset) is byte-identical — an established family never freezes.
  * ON, scope widens by the family's OWN local send hour, not a UTC hour.
  * Widening is SCOPE ONLY: every customer-protecting guard still runs.
  * A brand-new family is never queued behind the wave.

North star (docs/DIGEST_NORTHSTAR.md) question 1 — "could this remove
something real?" — is why every guard is re-pinned here rather than
assumed: a cohort family who already has a letter, or is paused, or has
a job running, must still be refused.
"""

from datetime import datetime, timedelta, timezone

import pytest

import first_letter_freeze as flf
from database import Database

FLAG = 'FIRST_LETTER_FREEZE'
COHORT = 'FREEZE_COHORT_HOURS'


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'cohort.db'))


def _mk_user(db, email, gid, digest_time='07:00', tz='America/New_York',
             letters=0):
    uid = db.create_user(email, gid, 'Cohort Parent')
    db.update_user(uid, onboarding_complete=1)
    with db._connection() as conn:
        conn.execute("INSERT INTO user_tokens (user_id, access_token, "
                     "refresh_token) VALUES (?, ?, ?)", (uid, 'a', 'r'))
        conn.execute("UPDATE users SET digest_time = ?, timezone = ? "
                     "WHERE id = ?", (digest_time, tz, uid))
        # Established = has already had letters, so the first-letters
        # window does NOT cover them. Anchor these to the test clock rather
        # than SQLite's wall clock so a late-night run cannot turn yesterday's
        # fixture into a letter from the last four hours.
        for i in range(letters):
            sent_at = (datetime(2026, 9, 1, 7, 0, tzinfo=timezone.utc)
                       - timedelta(days=i + 1)).strftime(
                           '%Y-%m-%d %H:%M:%S')
            conn.execute(
                "INSERT INTO digest_history (user_id, sent_at, subject) "
                "VALUES (?, ?, ?)",
                (uid, sent_at, f'old letter {i}'))
    return uid


def _now_local(hour, tz='America/New_York'):
    """A UTC 'now' that is `hour` o'clock in tz, on a fixed date."""
    from zoneinfo import ZoneInfo
    local = datetime(2026, 9, 1, hour, 0, tzinfo=ZoneInfo(tz))
    return local.astimezone(timezone.utc)


# ------------------------------------------------------- the switch itself

class TestCohortParsing:
    def test_unset_is_empty(self, monkeypatch):
        monkeypatch.delenv(COHORT, raising=False)
        assert flf.cohort_hours() == set()

    def test_single_hour(self, monkeypatch):
        monkeypatch.setenv(COHORT, '7')
        assert flf.cohort_hours() == {7}

    def test_comma_list_and_spaces(self, monkeypatch):
        monkeypatch.setenv(COHORT, ' 7, 19 ')
        assert flf.cohort_hours() == {7, 19}

    def test_junk_is_ignored_not_fatal(self, monkeypatch):
        monkeypatch.setenv(COHORT, '7,banana,,99,-3')
        assert flf.cohort_hours() == {7}


class TestInCohort:
    def test_false_when_unset(self, monkeypatch):
        monkeypatch.delenv(COHORT, raising=False)
        user = {'email': 'a@b.com', 'digest_time': '07:00',
                'timezone': 'America/New_York'}
        assert flf.in_cohort(user, _now_local(3)) is False

    def test_matches_local_hour_not_utc_hour(self, monkeypatch):
        """7am in New York and 7am in Chicago are different UTC hours.
        Both are the 7am wave and both must match."""
        monkeypatch.setenv(COHORT, '7')
        ny = {'email': 'ny@b.com', 'digest_time': '07:00',
              'timezone': 'America/New_York'}
        chi = {'email': 'chi@b.com', 'digest_time': '07:00',
               'timezone': 'America/Chicago'}
        now = _now_local(3)
        assert flf.in_cohort(ny, now) is True
        assert flf.in_cohort(chi, now) is True

    def test_other_wave_does_not_match(self, monkeypatch):
        monkeypatch.setenv(COHORT, '7')
        evening = {'email': 'pm@b.com', 'digest_time': '19:00',
                   'timezone': 'America/New_York'}
        assert flf.in_cohort(evening, _now_local(3)) is False

    def test_fails_closed_on_garbage_user(self, monkeypatch):
        monkeypatch.setenv(COHORT, '7')
        assert flf.in_cohort(None, _now_local(3)) is False

    def test_missing_digest_time_is_not_swept_into_the_wave(self,
                                                            monkeypatch):
        """scheduled_send_local() defaults a missing time to 07:00.
        Trusting that would enrol every NULL-slot row in the 7am wave."""
        monkeypatch.setenv(COHORT, '7')
        for blank in (None, '', '   '):
            user = {'email': 'x@b.com', 'digest_time': blank,
                    'timezone': 'America/New_York'}
            assert flf.in_cohort(user, _now_local(3)) is False


# ------------------------------------------------------------- OFF is a no-op

class TestOffIsIdentical:
    def test_established_family_not_eligible_when_unset(self, db,
                                                        monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.delenv(COHORT, raising=False)
        monkeypatch.setenv('FREEZE_LEAD_HOURS', '10')
        uid = _mk_user(db, 'established@x.com', 'g1', letters=9)
        user = db.get_user(uid)
        ok, why = flf.eligible(db, user, _now_local(3))
        assert ok is False
        assert why == 'past the first-letters window'

    def test_candidates_excludes_established_when_unset(self, db,
                                                        monkeypatch):
        monkeypatch.delenv(COHORT, raising=False)
        uid = _mk_user(db, 'established@x.com', 'g1', letters=9)
        assert uid not in flf._candidates(db)


# -------------------------------------------------------------- ON widens

class TestOnWidens:
    def test_established_morning_family_becomes_eligible(self, db,
                                                         monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv(COHORT, '7')
        monkeypatch.setenv('FREEZE_LEAD_HOURS', '10')
        uid = _mk_user(db, 'meg@x.com', 'g1', letters=9)
        user = db.get_user(uid)
        ok, why = flf.eligible(db, user, _now_local(3))
        assert ok is True, why

    def test_established_evening_family_still_refused(self, db,
                                                      monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv(COHORT, '7')
        monkeypatch.setenv('FREEZE_LEAD_HOURS', '10')
        uid = _mk_user(db, 'pm@x.com', 'g2', digest_time='19:00',
                       letters=9)
        user = db.get_user(uid)
        ok, why = flf.eligible(db, user, _now_local(3))
        assert ok is False
        assert why == 'past the first-letters window'

    def test_candidates_includes_established_when_set(self, db,
                                                      monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv(COHORT, '7')
        uid = _mk_user(db, 'established@x.com', 'g1', letters=9)
        assert uid in flf._candidates(db)

    def test_new_family_is_ordered_before_the_wave(self, db, monkeypatch):
        """MAX_DISPATCH_PER_TICK is 2. A brand-new customer's first
        letter must never queue behind 26 established families."""
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv(COHORT, '7')
        established = _mk_user(db, 'old@x.com', 'g1', letters=9)
        newbie = _mk_user(db, 'new@x.com', 'g2', letters=0)
        ids = flf._candidates(db)
        assert ids.index(newbie) < ids.index(established)

    def test_no_duplicate_ids(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv(COHORT, '7')
        _mk_user(db, 'new@x.com', 'g2', letters=0)
        ids = flf._candidates(db)
        assert len(ids) == len(set(ids))

    def test_established_freeze_build_is_parked_for_its_slot(
            self, db, monkeypatch):
        """A cohort build is an advance snapshot, never an early send."""
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv(COHORT, '7')
        uid = _mk_user(db, 'meg@x.com', 'g1', letters=9)
        jid = db.create_digest_job(uid, trigger_source='freeze_build')

        class Sender:
            pass

        sender = Sender()
        assert flf.maybe_mark_sender(
            sender, db, db.get_user(uid), jid) is True
        assert sender._freeze_park['release_at']


# ------------------------------------------- widening is SCOPE ONLY (north star Q1)

class TestGuardsStillApply:
    def _cohort_user(self, db, monkeypatch, **kw):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv(COHORT, '7')
        monkeypatch.setenv('FREEZE_LEAD_HOURS', '10')
        return _mk_user(db, 'meg@x.com', 'g1', letters=9, **kw)

    def test_already_has_a_letter_today_is_refused(self, db, monkeypatch):
        uid = self._cohort_user(db, monkeypatch)
        now = _now_local(3)
        # Anchored to the test's own clock, not datetime('now'): their
        # local day starts at 04:00 UTC, so a wall-clock insert makes
        # this test pass or fail depending on the hour it is run.
        sent_at = (now - timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')
        with db._connection() as conn:
            conn.execute("INSERT INTO digest_history (user_id, sent_at, "
                         "subject) VALUES (?, ?, ?)",
                         (uid, sent_at, 'today'))
        ok, why = flf.eligible(db, db.get_user(uid), now)
        assert ok is False
        assert 'already has a letter today' in why

    def test_inactive_account_is_refused(self, db, monkeypatch):
        uid = self._cohort_user(db, monkeypatch)
        db.update_user(uid, is_active=0)
        ok, why = flf.eligible(db, db.get_user(uid), _now_local(3))
        assert ok is False
        assert 'quiet' in why

    def test_too_close_to_slot_is_refused(self, db, monkeypatch):
        uid = self._cohort_user(db, monkeypatch)
        ok, why = flf.eligible(db, db.get_user(uid), _now_local(6, ) +
                               timedelta(minutes=55))
        assert ok is False
        assert 'too close' in why

    def test_outside_lead_window_is_refused(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv(COHORT, '7')
        monkeypatch.setenv('FREEZE_LEAD_HOURS', '3')
        uid = _mk_user(db, 'meg@x.com', 'g1', letters=9)
        ok, why = flf.eligible(db, db.get_user(uid), _now_local(1))
        assert ok is False
        assert 'outside the lead window' in why

    def test_outside_the_lead_window_beats_a_letter_from_the_last_slot(
            self, db, monkeypatch):
        """A late letter from last night is still recent, but it is not
        why we refuse to pre-build at 1am. The lead window is the real
        reason — check it first so the log names the right guard."""
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv(COHORT, '7')
        monkeypatch.setenv('FREEZE_LEAD_HOURS', '3')
        uid = _mk_user(db, 'meg@x.com', 'g1', letters=9)
        now = _now_local(1)
        sent_at = (now - timedelta(hours=2)).strftime('%Y-%m-%d %H:%M:%S')
        with db._connection() as conn:
            conn.execute("INSERT INTO digest_history (user_id, sent_at, "
                         "subject) VALUES (?, ?, ?)",
                         (uid, sent_at, 'last night'))
        ok, why = flf.eligible(db, db.get_user(uid), now)
        assert ok is False
        assert 'outside the lead window' in why
        assert 'already has a letter' not in why


# --------------------------------------- the third gate: does it PARK? (live bug)

class TestCohortBuildActuallyParks:
    """2026-09-01, in production: with FREEZE_COHORT_HOURS set fleet-wide,
    skreismann's pre-build dispatched at 16:04 UTC and MAILED at 16:12 —
    about five hours before their ~21:00 slot.

        [freeze] build dispatched for skreismann@gmail.com — parks for
                 review, sends at their slot
        [send-hold] reviewer skip — manual-review park cut, sending now
        Email sent to skreismann@gmail.com via Resend

    Three gates decide a freeze letter's fate and all three must agree:
    eligible() decides whether to BUILD early, _candidates() decides who
    is considered, and maybe_mark_sender() decides whether the built
    letter PARKS. Widening the first two and not the third gives a
    cohort family the worst of both worlds — an early build AND an early
    send. These pin the third gate, which nothing covered before.
    """

    class _Sender:
        pass

    def _freeze_job(self, db, uid, trigger='freeze_build'):
        return db.create_digest_job(uid, trigger_source=trigger)

    def test_cohort_family_gets_the_park_stamp(self, db, monkeypatch):
        """The regression itself. Established (letters=9) evening family,
        their hour in the cohort: the build must park, not send."""
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv(COHORT, '17')
        uid = _mk_user(db, 'skreismann@x.com', 'g1',
                       digest_time='17:00', letters=9)
        user = db.get_user(uid)
        sender = self._Sender()
        assert flf.maybe_mark_sender(
            sender, db, user, self._freeze_job(db, uid)) is True
        assert getattr(sender, '_freeze_park', None)
        assert sender._freeze_park['user_email'] == 'skreismann@x.com'

    def test_first_letters_family_still_parks(self, db, monkeypatch):
        """The original behavior is untouched by the widening."""
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.delenv(COHORT, raising=False)
        uid = _mk_user(db, 'new@x.com', 'g2', letters=0)
        sender = self._Sender()
        assert flf.maybe_mark_sender(
            sender, db, db.get_user(uid), self._freeze_job(db, uid)) is True

    def test_established_family_outside_the_cohort_does_not_park(
            self, db, monkeypatch):
        """A 7am family while only the evening wave is enrolled is not a
        freeze family at all — nothing should have dispatched them, and
        if something did, the letter sends rather than parking forever."""
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv(COHORT, '17')
        uid = _mk_user(db, 'morning@x.com', 'g3',
                       digest_time='07:00', letters=9)
        sender = self._Sender()
        assert flf.maybe_mark_sender(
            sender, db, db.get_user(uid), self._freeze_job(db, uid)) is False
        assert getattr(sender, '_freeze_park', None) is None

    def test_established_family_never_parks_when_cohort_unset(
            self, db, monkeypatch):
        """OFF is byte-identical: the flag being unset restores exactly
        the first-letters-only behavior."""
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.delenv(COHORT, raising=False)
        uid = _mk_user(db, 'established@x.com', 'g4',
                       digest_time='17:00', letters=9)
        sender = self._Sender()
        assert flf.maybe_mark_sender(
            sender, db, db.get_user(uid), self._freeze_job(db, uid)) is False

    def test_a_normal_scheduled_run_never_parks(self, db, monkeypatch):
        """Only a job the pre-builder itself dispatched may park. A
        cohort family's ordinary 5pm scheduled run must still mail."""
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv(COHORT, '17')
        uid = _mk_user(db, 'skreismann@x.com', 'g5',
                       digest_time='17:00', letters=9)
        sender = self._Sender()
        assert flf.maybe_mark_sender(
            sender, db, db.get_user(uid),
            self._freeze_job(db, uid, trigger='scheduled')) is False

    def test_flag_off_never_parks(self, db, monkeypatch):
        monkeypatch.setenv(FLAG, '0')
        monkeypatch.setenv(COHORT, '17')
        uid = _mk_user(db, 'skreismann@x.com', 'g6',
                       digest_time='17:00', letters=9)
        sender = self._Sender()
        assert flf.maybe_mark_sender(
            sender, db, db.get_user(uid), self._freeze_job(db, uid)) is False

    def test_missing_digest_time_does_not_park(self, db, monkeypatch):
        """Same fail-closed rule as in_cohort: we will not park a letter
        against a send slot we cannot prove."""
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv(COHORT, '7')
        uid = _mk_user(db, 'nulltime@x.com', 'g7', letters=9)
        with db._connection() as conn:
            conn.execute("UPDATE users SET digest_time = NULL WHERE id = ?",
                         (uid,))
        sender = self._Sender()
        assert flf.maybe_mark_sender(
            sender, db, db.get_user(uid), self._freeze_job(db, uid)) is False

    def test_every_dispatch_gate_agrees_with_the_park_gate(
            self, db, monkeypatch):
        """The invariant behind the bug, stated directly: anyone the
        pre-builder is willing to BUILD early must also be someone it
        will PARK. If these two ever disagree again, this fails."""
        monkeypatch.setenv(FLAG, '1')
        monkeypatch.setenv(COHORT, '7,17')
        monkeypatch.setenv('FREEZE_LEAD_HOURS', '10')
        for email, gid, slot in (('a@x.com', 'h1', '07:00'),
                                 ('b@x.com', 'h2', '17:00')):
            uid = _mk_user(db, email, gid, digest_time=slot, letters=9)
            user = db.get_user(uid)
            now = _now_local(int(slot[:2])) - timedelta(hours=4)
            ok, why = flf.eligible(db, user, now)
            assert ok is True, why
            sender = self._Sender()
            assert flf.maybe_mark_sender(
                sender, db, user, self._freeze_job(db, uid)) is True, (
                f'{email} builds early but does not park — that is the '
                'skreismann bug')
