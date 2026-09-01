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
        # window does NOT cover them.
        for i in range(letters):
            conn.execute(
                "INSERT INTO digest_history (user_id, sent_at, subject) "
                "VALUES (?, datetime('now', ?), ?)",
                (uid, f'-{i + 1} days', f'old letter {i}'))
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
        monkeypatch.setenv(COHORT, '7')
        uid = _mk_user(db, 'established@x.com', 'g1', letters=9)
        assert uid in flf._candidates(db)

    def test_new_family_is_ordered_before_the_wave(self, db, monkeypatch):
        """MAX_DISPATCH_PER_TICK is 2. A brand-new customer's first
        letter must never queue behind 26 established families."""
        monkeypatch.setenv(COHORT, '7')
        established = _mk_user(db, 'old@x.com', 'g1', letters=9)
        newbie = _mk_user(db, 'new@x.com', 'g2', letters=0)
        ids = flf._candidates(db)
        assert ids.index(newbie) < ids.index(established)

    def test_no_duplicate_ids(self, db, monkeypatch):
        monkeypatch.setenv(COHORT, '7')
        _mk_user(db, 'new@x.com', 'g2', letters=0)
        ids = flf._candidates(db)
        assert len(ids) == len(set(ids))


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
