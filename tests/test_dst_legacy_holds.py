"""Holds parked by the pre-fix slot math keep an hour-early release time.

The fix reads the corrected time at release; nothing saved is rewritten.
Every stored value below is what the OLD code wrote.
"""
import datetime as _datetime_module
import json
from datetime import datetime, timedelta, timezone

import pytest

import first_letter_freeze as flf
import overnight_hold
from database import Database
from tests.test_first_letter_freeze import _mk_user, _old_letters


def _utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


NY = {'digest_time': '07:00', 'timezone': 'America/New_York'}
LA = {'digest_time': '07:00', 'timezone': 'America/Los_Angeles'}
PHX = {'digest_time': '07:00', 'timezone': 'America/Phoenix'}


def _reason(**meta):
    return flf.REASON_PREFIX + '|' + json.dumps(meta)


def _slot_reason(slot, release):
    return _reason(slot_at=slot.isoformat(), release_at=release.isoformat())


LEGACY_FALL = _slot_reason(_utc(2026, 11, 1, 11, 0), _utc(2026, 11, 1, 11, 1))


def test_legacy_fall_back_slot_hold_waits_for_the_real_slot():
    assert flf.freeze_due(LEGACY_FALL, now=_utc(2026, 11, 1, 11, 1)) is True
    assert flf.freeze_due(LEGACY_FALL, now=_utc(2026, 11, 1, 11, 1),
                          user=NY) is False
    assert flf.freeze_due(LEGACY_FALL, now=_utc(2026, 11, 1, 12, 0),
                          user=NY) is False
    assert flf.freeze_due(LEGACY_FALL, now=_utc(2026, 11, 1, 12, 1),
                          user=NY) is True


def test_hold_written_by_the_new_code_is_unchanged():
    reason = _slot_reason(_utc(2026, 11, 1, 12, 0), _utc(2026, 11, 1, 12, 1))
    assert flf.dst_corrected_release_at(flf.freeze_meta(reason), NY) is None
    assert flf.freeze_due(reason, now=_utc(2026, 11, 1, 12, 0), user=NY) is False
    assert flf.freeze_due(reason, now=_utc(2026, 11, 1, 12, 1), user=NY) is True


def test_legacy_overnight_hold_moves_to_six_am_standard_time():
    delay = overnight_hold.RELEASE_DELAY_SECONDS
    stored = _utc(2026, 11, 1, 10, 0) + timedelta(seconds=delay)  # 05:01 EST
    reason = _reason(release_at=stored.isoformat(), overnight_hold=True)
    assert flf.freeze_due(reason, now=_utc(2026, 11, 1, 10, 30)) is True
    assert flf.freeze_due(reason, now=_utc(2026, 11, 1, 10, 30), user=NY) is False
    assert flf.freeze_due(
        reason, now=_utc(2026, 11, 1, 11, 0) + timedelta(seconds=delay - 1),
        user=NY) is False
    assert flf.freeze_due(
        reason, now=_utc(2026, 11, 1, 11, 0) + timedelta(seconds=delay),
        user=NY) is True


def test_legacy_overnight_hold_across_spring_forward_comes_earlier():
    delay = overnight_hold.RELEASE_DELAY_SECONDS
    # Old code: 06:00 EST carried into the EDT day = 07:00 EDT.
    stored = _utc(2027, 3, 14, 11, 0) + timedelta(seconds=delay)
    reason = _reason(release_at=stored.isoformat(), overnight_hold=True)
    fixed = flf.dst_corrected_release_at(flf.freeze_meta(reason), NY)
    assert fixed == _utc(2027, 3, 14, 10, 0) + timedelta(seconds=delay)


def test_one_hour_schedule_change_on_an_ordinary_day_is_left_alone():
    # Parked for 07:00 NY, then the customer moved to 08:00 (an hour off).
    user = {'digest_time': '08:00', 'timezone': 'America/New_York'}
    reason = _slot_reason(_utc(2026, 10, 20, 11, 0), _utc(2026, 10, 20, 11, 1))
    assert flf.dst_corrected_release_at(flf.freeze_meta(reason), user) is None
    assert flf.freeze_due(reason, now=_utc(2026, 10, 20, 11, 1), user=user)


def test_legacy_spring_forward_slot_hold_is_corrected_earlier():
    # Old code on 2027-03-13: 07:00 EST carried into the EDT day = 08:00 EDT.
    reason = _slot_reason(_utc(2027, 3, 14, 12, 0), _utc(2027, 3, 14, 12, 1))
    assert flf.dst_corrected_release_at(
        flf.freeze_meta(reason), NY) == _utc(2027, 3, 14, 11, 1)
    assert flf.freeze_due(reason, now=_utc(2027, 3, 14, 11, 1), user=NY)
    assert not flf.freeze_due(reason, now=_utc(2027, 3, 14, 11, 0), user=NY)


def test_pacific_fall_back_is_corrected_and_phoenix_never_is():
    reason = _slot_reason(_utc(2026, 11, 1, 14, 0), _utc(2026, 11, 1, 14, 1))
    assert flf.dst_corrected_release_at(
        flf.freeze_meta(reason), LA) == _utc(2026, 11, 1, 15, 1)
    assert flf.dst_corrected_release_at(flf.freeze_meta(reason), PHX) is None
    assert flf.freeze_due(reason, now=_utc(2026, 11, 1, 14, 1), user=PHX)


def test_unreadable_values_fall_back_to_the_stored_time():
    reason = _reason(release_at=_utc(2026, 11, 1, 11, 1).isoformat(),
                     slot_at='not-a-time')
    assert flf.freeze_due(reason, now=_utc(2026, 11, 1, 11, 1), user=NY) is True


# ------------------------------------------------------------ the sweep

class _FakeDatetime(datetime):
    frozen = None

    @classmethod
    def utcnow(cls):
        return cls.frozen.replace(tzinfo=None)


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / 'dst.db'))


class _Sweep:
    def __init__(self, db, monkeypatch):
        self.db = db
        self.monkeypatch = monkeypatch
        self.sent = []
        import web_server
        self.ws = web_server

        def _send(hold, recipients, **kw):
            if not kw.get('preflight_only'):
                self.sent.append(hold['id'])
            return list(recipients), []

        monkeypatch.setattr(web_server, '_send_held_digest_snapshot', _send)
        monkeypatch.setattr(web_server, 'Database', lambda: db)

    def at(self, moment):
        fake = type('FakeDT', (_FakeDatetime,), {'frozen': moment})
        self.monkeypatch.setattr(_datetime_module, 'datetime', fake)
        try:
            self.ws._release_expired_review_holds()
        finally:
            self.monkeypatch.setattr(_datetime_module, 'datetime', datetime)


def _park_legacy(db, uid, email, reason):
    meta = json.loads(reason.split('|', 1)[1])
    meta['account_ownership'] = {'recipient': uid, 'rows': 0, 'owners': []}
    return db.create_held_digest(
        uid, email, flf.REASON_PREFIX + '|' + json.dumps(meta),
        '<p>frozen letter</p>', subject='Test subject',
        text_body='frozen letter', recipients=json.dumps([email]))


def test_sweep_holds_a_legacy_letter_until_the_real_slot(db, monkeypatch):
    uid = _mk_user(db, email='legacy@example.com', gid='g-legacy')
    _old_letters(db, uid)
    hid = _park_legacy(db, uid, 'legacy@example.com', LEGACY_FALL)
    sweep = _Sweep(db, monkeypatch)

    sweep.at(_utc(2026, 11, 1, 11, 1))
    assert sweep.sent == []
    assert db.get_held_digest(hid)['status'] == 'held'

    sweep.at(_utc(2026, 11, 1, 12, 1))
    assert sweep.sent == [hid]
    assert db.get_held_digest(hid)['status'] == 'released'

    sweep.at(_utc(2026, 11, 1, 12, 5))
    assert sweep.sent == [hid]


def test_partial_release_never_takes_the_correction(db, monkeypatch):
    uid = _mk_user(db, email='partial@example.com', gid='g-partial')
    _old_letters(db, uid)
    hid = _park_legacy(db, uid, 'partial@example.com', LEGACY_FALL)
    assert db.transition_held_digest_status(hid, 'held', 'released_partial')
    seen = []
    real = flf.freeze_due

    def spy(reason, now=None, user=None):
        seen.append(user)
        return real(reason, now=now, user=user)

    monkeypatch.setattr(flf, 'freeze_due', spy)
    sweep = _Sweep(db, monkeypatch)
    sweep.at(_utc(2026, 11, 1, 11, 1))
    assert all(u is None for u in seen)


def test_overdue_check_uses_the_same_correction():
    """The late-letter guard and the watchdog must not call a legacy hold
    late an hour before the releaser will actually send it."""
    import first_letter_freeze as flf
    from datetime import datetime, timezone
    user = {'timezone': 'America/New_York', 'digest_time': '07:00'}
    reason = flf.REASON_PREFIX + '|' + json.dumps({
        'slot_at': '2026-11-01T11:00:00+00:00',
        'release_at': '2026-11-01T11:01:00+00:00'})
    at = datetime(2026, 11, 1, 11, 30, tzinfo=timezone.utc)
    assert flf.freeze_overdue_by(reason, 15, now=at) is True
    assert flf.freeze_overdue_by(reason, 15, now=at, user=user) is False
    later = datetime(2026, 11, 1, 12, 20, tzinfo=timezone.utc)
    assert flf.freeze_overdue_by(reason, 15, now=later, user=user) is True
