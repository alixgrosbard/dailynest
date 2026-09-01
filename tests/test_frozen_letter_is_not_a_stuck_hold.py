"""A parked pre-built letter is not a stuck hold (2026-09-01).

FREEZE_COHORT_HOURS builds every family's letter FREEZE_LEAD_HOURS (5)
before their slot and parks the exact bytes in held_digests. A healthy
frozen letter therefore sits status='held' for hours BY DESIGN — well
past digest_safety_gate.HOLD_RERUN_AFTER_HOURS (2).

The stale-hold sweep was written for a SAFETY-GATE hold, where "still
held" means a letter that failed its checks and nobody looked. Pointed
at a frozen letter it did two wrong things:

  1. Fired a fresh re-render at the family. first_letter_freeze's
     abandon_rebuild then no-ops it (an open freeze hold IS the skip
     condition), so it only ever burned a job row and a log line.
  2. Emailed the founder "DailyNest digest STILL HELD". norafmurphy's
     00:01 UTC letter, parked 14:16 and perfectly healthy, produced one
     at 19:10 UTC. Fleet-wide that is one false alarm per family per
     day, which is how a real alarm gets ignored.

NOT YET DUE is the whole test. A frozen letter whose release_at has
PASSED and is still held is genuinely stuck (the releaser failed) and
keeps both the reminder and the 48h expiry — it just never gets the
pointless re-render.
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import digest_safety_gate as gate  # noqa: E402
import first_letter_freeze as flf  # noqa: E402
from database import Database  # noqa: E402


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'test.db'))
    return Database(db_path=str(tmp_path / 'test.db'))


@pytest.fixture
def alerts(monkeypatch):
    out = []
    monkeypatch.setattr(gate, '_send_founder_alert',
                        lambda subject, body: out.append(subject))
    return out


def _user(db, email='parent@example.com'):
    return db.create_user(email, 'g-' + email, 'Test Parent')


def _hold(db, uid, reasons, age_hours=3.0, email='parent@example.com'):
    hold_id = db.create_held_digest(
        user_id=uid, user_email=email, reasons=reasons,
        html='<html>the reviewed bytes</html>', subject='s',
        text_body='t', recipients=json.dumps([email]))
    with db._connection() as conn:
        conn.execute(
            "UPDATE held_digests SET created_at = "
            "datetime('now', ?) WHERE id = ?",
            (f'-{age_hours} hours', hold_id))
    return hold_id


def _age_rerun(db, minutes=30):
    """Push every recorded rerun attempt back past HOLD_RERUN_INFLIGHT_MIN.
    In production wall-clock does this; in a test the attempt is always
    seconds old, and the sweep rightly defers the reminder while a
    threaded rerun may still be finishing."""
    with db._connection() as conn:
        conn.execute(
            "UPDATE held_digests SET rerun_attempted_at = "
            "datetime('now', ?) WHERE rerun_attempted_at IS NOT NULL",
            (f'-{minutes} minutes',))


def _freeze_reasons(release_at):
    return flf.REASON_PREFIX + '|' + json.dumps(
        {'release_at': release_at.isoformat()})


def _future(hours=4):
    return datetime.now(timezone.utc) + timedelta(hours=hours)


def _past(hours=1):
    return datetime.now(timezone.utc) - timedelta(hours=hours)


# ------------------------------------------------- the false-alarm class

def test_waiting_frozen_letter_gets_no_rerun(db, alerts):
    uid = _user(db)
    _hold(db, uid, _freeze_reasons(_future()))
    reruns = []
    gate.process_stale_holds(db, rerun_fn=reruns.append, threaded=False)
    assert reruns == [], 'a letter waiting for its slot must not rebuild'


def test_waiting_frozen_letter_never_alarms_the_founder(db, alerts):
    """The norafmurphy case. Two passes, because the reminder only fires
    on the pass AFTER the rerun is marked."""
    uid = _user(db, 'norafmurphy@example.com')
    _hold(db, uid, _freeze_reasons(_future()),
          email='norafmurphy@example.com')
    for _ in range(3):
        gate.process_stale_holds(db, rerun_fn=lambda u: None, threaded=False)
    assert alerts == [], f'healthy parked letter alarmed the founder: {alerts}'


def test_waiting_frozen_letter_is_left_held(db, alerts):
    """Not expired, not released, not touched — the releaser owns it."""
    uid = _user(db)
    hold_id = _hold(db, uid, _freeze_reasons(_future()))
    gate.process_stale_holds(db, rerun_fn=lambda u: None, threaded=False)
    assert (db.get_held_digest(hold_id) or {}).get('status') == 'held'


def test_waiting_frozen_letter_keeps_its_reviewed_bytes(db, alerts):
    """The end of the path, not the entrance. Whatever the sweep does, the
    parked HTML a reviewer saw must still be the HTML on the row."""
    uid = _user(db)
    hold_id = _hold(db, uid, _freeze_reasons(_future()))
    before = (db.get_held_digest(hold_id) or {}).get('html')
    for _ in range(3):
        gate.process_stale_holds(db, rerun_fn=lambda u: None, threaded=False)
    assert (db.get_held_digest(hold_id) or {}).get('html') == before


def test_no_rerun_marker_is_burned_while_waiting(db, alerts):
    """A waiting letter must not spend its one-per-commit rerun claim, or
    a genuinely stuck one later in the day would find it already spent."""
    uid = _user(db)
    hold_id = _hold(db, uid, _freeze_reasons(_future()))
    gate.process_stale_holds(db, rerun_fn=lambda u: None, threaded=False)
    assert not (db.get_held_digest(hold_id) or {}).get('rerun_attempted_at')


# ------------------------------------------- a genuinely stuck frozen row

def test_overdue_frozen_letter_still_alarms(db, alerts):
    """Past its slot and still held means the RELEASER failed. That is a
    real alarm and must survive this change."""
    uid = _user(db)
    _hold(db, uid, _freeze_reasons(_past()))
    gate.process_stale_holds(db, rerun_fn=lambda u: None, threaded=False)
    _age_rerun(db)
    gate.process_stale_holds(db, rerun_fn=lambda u: None, threaded=False)
    assert any('STILL HELD' in a for a in alerts), \
        'an overdue parked letter must still reach the founder'


def test_overdue_frozen_letter_gets_no_pointless_rerun(db, alerts):
    """abandon_rebuild skips any build while the hold is open, so the
    re-render can only burn a job row."""
    uid = _user(db)
    _hold(db, uid, _freeze_reasons(_past()))
    reruns = []
    for _ in range(3):
        gate.process_stale_holds(db, rerun_fn=reruns.append, threaded=False)
    assert reruns == []


def test_frozen_letter_still_expires_at_48h(db, alerts):
    """The 48h backstop is untouched; a stranded row must not live forever."""
    uid = _user(db)
    hold_id = _hold(db, uid, _freeze_reasons(_past()), age_hours=60)
    gate.process_stale_holds(db, rerun_fn=lambda u: None, threaded=False)
    assert (db.get_held_digest(hold_id) or {}).get('status') == 'expired'


# ------------------------------------------------- ordinary holds unchanged

def test_a_real_safety_gate_hold_is_untouched(db, alerts):
    uid = _user(db)
    _hold(db, uid, json.dumps(['broken']))
    reruns = []
    gate.process_stale_holds(db, rerun_fn=reruns.append, threaded=False)
    assert reruns == [uid], 'a genuinely stuck hold must still rebuild'


def test_a_real_safety_gate_hold_still_alarms(db, alerts):
    uid = _user(db)
    _hold(db, uid, json.dumps(['broken']))
    gate.process_stale_holds(db, rerun_fn=lambda u: None, threaded=False)
    _age_rerun(db)
    gate.process_stale_holds(db, rerun_fn=lambda u: None, threaded=False)
    assert any('STILL HELD' in a for a in alerts)


def test_unreadable_reason_falls_back_to_today_behaviour(db, alerts):
    """Fail toward treating it as a normal hold: a spurious re-render is
    caught downstream, a swallowed stuck hold is not."""
    uid = _user(db)
    _hold(db, uid, flf.REASON_PREFIX + '|not json at all')
    reruns = []
    gate.process_stale_holds(db, rerun_fn=reruns.append, threaded=False)
    # Unparseable release_at reads as DUE (a frozen letter must never
    # strand), so it is treated as overdue: no rerun, but it will alarm.
    assert reruns == []
    _age_rerun(db)
    gate.process_stale_holds(db, rerun_fn=lambda u: None, threaded=False)
    assert any('STILL HELD' in a for a in alerts)
