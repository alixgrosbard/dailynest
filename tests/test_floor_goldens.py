"""Deterministic (no-API) floor tests over the frozen 2026-07-06 adjudications.

These lock the two SAFETY FLOORS on the human-adjudicated MUST-SHOW set that the
judge-golden cases (eval/judge_golden/judge_00{71..98}) encode as ground truth:

  1. FULFILL-FLOOR LOGISTICS (judge_consumer._has_fulfill_signal): the durable-
     judgment Part 0 logistics class — a sleepaway-camp phone call home, a
     session-end / departure day, a scheduled 1:1 lesson — is KEPT even when the
     upstream judge would drop an un-attributable camp row. The same detector must
     NOT over-keep the correct-drop recaps / week markers / open houses.

  2. NAMED-KID FLOOR (database.mark_event_hidden / mark_action_hidden, gated on
     NAMED_KID_HIDE_FLOOR): a recoverable hide under a FLOORED reason
     (grade_mismatch / judge_relevance / critic_cleanup / duplicate) is REFUSED for
     a row whose title/task names EXACTLY ONE registered kid — including the Lily
     child-safety alert, which must never hide under ANY floored reason. Sender/
     source-class reasons (marketing_sender / family_noise) are deliberately NOT
     floored.

Titles are read straight from the golden JSON so the floor tests and the goldens
cannot drift. Pure + offline: no LLM, no network. The named-kid surface uses a
real SQLite Database in a tmp dir.
"""
import os
import uuid

import pytest

import judge_consumer as jc
from database import Database, _reason_is_floored
from eval.judge_runner import load_cases


# --- golden lookup ---------------------------------------------------------
_CASES = {c.id: c for c in load_cases()}


def _case(cid):
    c = _CASES.get(cid)
    assert c is not None, f"missing golden {cid!r} — the floor test is out of sync"
    return c


# ---------------------------------------------------------------------------
# FLOOR 1 — fulfill-floor logistics KEEPS the Camp Walden + lesson must-show set
# ---------------------------------------------------------------------------

# (golden id) -> the logistics show cases whose titles the detector must pass.
FULFILL_KEEP_IDS = [
    "judge_0078_camp_phone_call_bodie_show",
    "judge_0079_camp_departure_day_bodie_show",
    "judge_0080_music_lesson_hazel_show",
]


@pytest.mark.parametrize("cid", FULFILL_KEEP_IDS)
def test_fulfill_floor_keeps_logistics_show(cid):
    c = _case(cid)
    kept = jc._has_fulfill_signal(
        c.entity.title,
        description=c.entity.source_excerpt,
        sender=c.entity.source_sender,
        kid_names=c.context.kid_names(),
    )
    assert kept is True, f"{cid}: fulfill floor should KEEP {c.entity.title!r}"


# The correct-drop camp recaps / markers / open houses must NOT be over-kept.
FULFILL_DROP_IDS = [
    "judge_0088_camp_daily_update_recap_drop",
    "judge_0089_camp_session_week_marker_drop",
    "judge_0090_camp_rookie_day_openhouse_drop",
]


@pytest.mark.parametrize("cid", FULFILL_DROP_IDS)
def test_fulfill_floor_does_not_overkeep_drops(cid):
    c = _case(cid)
    kept = jc._has_fulfill_signal(
        c.entity.title,
        description=c.entity.source_excerpt,
        sender=c.entity.source_sender,
        kid_names=c.context.kid_names(),
    )
    assert kept is False, f"{cid}: fulfill floor must NOT keep {c.entity.title!r}"


# ---------------------------------------------------------------------------
# FLOOR 2 — _reason_is_floored classification (the gate the named-kid floor uses)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("reason", [
    "grade_mismatch",
    "judge_relevance",
    "judge_relevance:topic_rematch",
    "critic_cleanup",
    "critic_cleanup:duplicate",
    "duplicate",
    "fuzzy_dedup",
])
def test_floored_reasons(reason):
    assert _reason_is_floored(reason) is True, reason


@pytest.mark.parametrize("reason", ["marketing_sender", "family_noise", ""])
def test_unfloored_reasons(reason):
    assert _reason_is_floored(reason) is False, reason


# ---------------------------------------------------------------------------
# FLOOR 2 — named-kid floor REFUSES a floored hide of a single-named-kid row
# ---------------------------------------------------------------------------

# (golden id, surface): the single-named-kid MUST-SHOW rows and where they live.
# Each names EXACTLY ONE registered kid, so a floored-reason hide must be refused.
NAMED_KID_ROWS = [
    ("judge_0071_lost_and_found_jack_show", "event"),
    ("judge_0076_reusable_bag_kindergarten_celebration_oliver_show", "event"),
    ("judge_0077_aspen_report_card_oliver_show", "event"),
    ("judge_0072_dance_release_form_kinsley_show", "action"),
    ("judge_0073_awards_medal_pickup_caroline_show", "action"),
    ("judge_0075_gabb_safety_alert_lily_show", "action"),
]


@pytest.fixture
def db(tmp_path):
    return Database(db_path=str(tmp_path / "floor.db"))


def _mk_user_with_roster(db, roster):
    uid = db.create_user("alixgrosbard@gmail.com", "g-" + uuid.uuid4().hex[:8])
    for name in roster:
        db.add_child(uid, name)
    return uid


def _insert(db, uid, kind, title):
    _id = str(uuid.uuid4())
    if kind == "event":
        db.add_pending_event(event_id=_id, title=title, start_time="2026-06-20",
                             child_name=None, user_id=uid,
                             source_sender="office@example-school.org",
                             source_email_id="src-" + _id[:6])
    else:
        db.add_action_item(item_id=_id, task=title, user_id=uid)
    return _id


def _is_hidden(db, uid, kind, _id):
    col, tbl, key = (("event_id", "pending_events", _id) if kind == "event"
                     else ("item_id", "action_items", _id))
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            f"SELECT hidden_at FROM {tbl} WHERE {col} = ? AND user_id = ?",
            (key, uid))
        row = cur.fetchone()
    return bool(row and row[0])


@pytest.mark.parametrize("cid,kind", NAMED_KID_ROWS)
def test_named_kid_floor_refuses_floored_hide(db, cid, kind, monkeypatch):
    monkeypatch.setenv("NAMED_KID_HIDE_FLOOR", "1")
    c = _case(cid)
    roster = c.expected.attribution_kids  # exactly the single named kid
    assert len(roster) == 1, f"{cid}: expected a single-named-kid golden"
    uid = _mk_user_with_roster(db, roster)
    title = c.entity.title
    _id = _insert(db, uid, kind, title)

    hide = db.mark_event_hidden if kind == "event" else db.mark_action_hidden
    # A floored heuristic must be REFUSED and the row must stay visible.
    assert hide(uid, _id, "judge_relevance") is False, f"{cid}: hide not refused"
    assert not _is_hidden(db, uid, kind, _id), f"{cid}: row was hidden anyway"


def test_named_kid_floor_refuses_grade_mismatch_too(db, monkeypatch):
    """The grade-guard over-fire is the exact June regression: a single-named-kid
    row must survive a grade_mismatch hide."""
    monkeypatch.setenv("NAMED_KID_HIDE_FLOOR", "1")
    c = _case("judge_0071_lost_and_found_jack_show")
    # Two registered kids; only Jack is named -> still 'exactly one' -> refused.
    uid = _mk_user_with_roster(db, ["Jack", "Maya"])
    _id = _insert(db, uid, "event", c.entity.title)
    assert db.mark_event_hidden(uid, _id, "grade_mismatch") is False
    assert not _is_hidden(db, uid, "event", _id)


def test_safety_alert_never_hidden_under_any_floored_reason(db, monkeypatch):
    """The Lily Gabb self-harm alert is the exhibit case: it must survive EVERY
    floored reason. (marketing_sender / family_noise are not floored and a safety
    alert never carries them.)"""
    monkeypatch.setenv("NAMED_KID_HIDE_FLOOR", "1")
    c = _case("judge_0075_gabb_safety_alert_lily_show")
    uid = _mk_user_with_roster(db, ["Lily"])
    for reason in ("judge_relevance", "judge_relevance:topic_rematch",
                   "grade_mismatch", "critic_cleanup", "duplicate"):
        _id = _insert(db, uid, "action", c.entity.title)
        assert db.mark_action_hidden(uid, _id, reason) is False, reason
        assert not _is_hidden(db, uid, "action", _id), reason


# ---------------------------------------------------------------------------
# Scope guards: the floor is OFF by default and never touches unfloored reasons
# ---------------------------------------------------------------------------

def test_flag_off_is_byte_identical_hide_succeeds(db, monkeypatch):
    monkeypatch.delenv("NAMED_KID_HIDE_FLOOR", raising=False)
    c = _case("judge_0071_lost_and_found_jack_show")
    uid = _mk_user_with_roster(db, ["Jack"])
    _id = _insert(db, uid, "event", c.entity.title)
    # Flag off -> the named-kid floor is inert; the hide goes through as before.
    assert db.mark_event_hidden(uid, _id, "judge_relevance") is True
    assert _is_hidden(db, uid, "event", _id)


def test_marketing_reason_not_floored_hide_succeeds(db, monkeypatch):
    monkeypatch.setenv("NAMED_KID_HIDE_FLOOR", "1")
    c = _case("judge_0072_dance_release_form_kinsley_show")
    uid = _mk_user_with_roster(db, ["Kinsley"])
    _id = _insert(db, uid, "action", c.entity.title)
    # Even with the flag on, a sender-class reason is NOT floored -> hide succeeds.
    assert db.mark_action_hidden(uid, _id, "marketing_sender") is True
    assert _is_hidden(db, uid, "action", _id)
