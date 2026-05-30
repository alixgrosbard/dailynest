"""Canonical cheap fixes (founder-gated), shipped ahead of the durable matcher.

S4: the grade-mismatch guard re-applied to DB-resurfaced Coming Up events.
"""
import main

FOUNDER = "alixgrosbard@gmail.com"
_KIDS_1ST = [{"name": "Jack", "current_grade": "1st"},
             {"name": "Lucie", "current_grade": "nursery"}]


def _events():
    return [
        {"title": "5th Grade Celebration", "start_time": "2026-06-08"},
        {"title": "Family Friday Picnic", "start_time": "2026-06-05"},
    ]


def test_s4_hides_grade_mismatch_for_founder():
    out = main._grade_guard_resurfaced_events(_events(), _KIDS_1ST, FOUNDER)
    titles = [e["title"] for e in out]
    assert "5th Grade Celebration" not in titles   # hidden — no kid in 5th
    assert "Family Friday Picnic" in titles         # kept — no grade named


def test_s4_noop_for_non_allowlisted_user():
    out = main._grade_guard_resurfaced_events(_events(), _KIDS_1ST, "someone-else@x.com")
    assert [e["title"] for e in out] == [e["title"] for e in _events()]  # untouched


def test_s4_noop_when_no_registered_grades():
    kids = [{"name": "Jack"}, {"name": "Lucie"}]   # no grades entered
    out = main._grade_guard_resurfaced_events(_events(), kids, FOUNDER)
    assert len(out) == 2  # can't judge -> keep all


def test_s4_keeps_matching_grade():
    kids = [{"name": "Olen", "current_grade": "5th"}]
    out = main._grade_guard_resurfaced_events(_events(), kids, FOUNDER)
    assert "5th Grade Celebration" in [e["title"] for e in out]  # kid IS in 5th


def test_s4_fail_open_on_bad_input():
    # children is not a list of dicts -> the guard must not raise, returns input
    sentinel = _events()
    out = main._grade_guard_resurfaced_events(sentinel, "not-a-list", FOUNDER)
    assert out is sentinel


# ---- S3: suppress resurfaced dismissed items (founder-gated) ----

import uuid


def _fp(title, kid="Family", date="2026-06-05", thread=""):
    return {"title": title, "child_name": kid, "date": date, "thread_id": thread}


def _coming(title, kid="Family", date="2026-06-05", thread=""):
    return {"title": title, "child_name": kid, "start_time": date, "thread_id": thread}


def test_s3_suppresses_resurfaced_dismissed_by_title_and_date():
    coming = [
        _coming("Submit Student Transportation Form for 2026-27"),
        _coming("Family Friday Picnic"),
    ]
    dismissed = [_fp("Submit Student Transportation Form for 2026-27")]
    out = main._suppress_resurfaced_dismissed(coming, dismissed, FOUNDER)
    titles = [e["title"] for e in out]
    assert "Submit Student Transportation Form for 2026-27" not in titles
    assert "Family Friday Picnic" in titles


def test_s3_keeps_recurring_next_occurrence_same_thread_diff_date():
    # The #1-fear case the review caught: weekly chess shares ONE Gmail thread
    # across weeks; the parser emits one row per occurrence on a DIFFERENT date.
    # Dismissing this week's occurrence must NEVER drop next week's.
    coming = [_coming("Chess Club", kid="Maya", date="2026-05-13", thread="t-chess")]
    dismissed = [_fp("Chess Club", kid="Maya", date="2026-05-06", thread="t-chess")]
    out = main._suppress_resurfaced_dismissed(coming, dismissed, FOUNDER)
    assert len(out) == 1, "recurring next-occurrence (forward date) must be kept"


def test_s3_does_not_suppress_different_kid_same_title_date():
    # Picture Day dismissed for Jack must NOT suppress Picture Day for Lucie.
    coming = [_coming("Picture Day", kid="Lucie")]
    dismissed = [_fp("Picture Day", kid="Jack")]
    out = main._suppress_resurfaced_dismissed(coming, dismissed, FOUNDER)
    assert [e["title"] for e in out] == ["Picture Day"]


def test_s3_does_not_suppress_different_date_no_thread():
    coming = [_coming("Bake Sale", date="2026-06-20")]
    dismissed = [_fp("Bake Sale", date="2026-06-05")]   # different day, no thread
    out = main._suppress_resurfaced_dismissed(coming, dismissed, FOUNDER)
    assert len(out) == 1   # not a match -> kept


def test_s3_noop_for_non_allowlisted_user():
    coming = [_coming("Submit Student Transportation Form for 2026-27")]
    dismissed = [_fp("Submit Student Transportation Form for 2026-27")]
    out = main._suppress_resurfaced_dismissed(coming, dismissed, "other@x.com")
    assert len(out) == 1   # untouched off-allowlist


def test_s3_fail_open_on_bad_input():
    sentinel = [_coming("X")]
    out = main._suppress_resurfaced_dismissed(sentinel, "not-a-list", FOUNDER)
    assert out is sentinel


def test_s3_db_fingerprints_only_returns_dismissed(temp_db):
    uid = temp_db.create_user("s3@x.com", "g-s3", "S3")
    live = str(uuid.uuid4())
    dead = str(uuid.uuid4())
    temp_db.add_pending_event(live, "Live Event", "2026-06-05", user_id=uid,
                              child_name="Family", thread_id="th-live")
    temp_db.add_pending_event(dead, "Dead Event", "2026-06-06", user_id=uid,
                              child_name="Jack", thread_id="th-dead")
    temp_db.dismiss_event(uid, dead)
    fps = temp_db.get_dismissed_event_fingerprints(uid)
    titles = [f["title"] for f in fps]
    assert "Dead Event" in titles
    assert "Live Event" not in titles
    dead_fp = next(f for f in fps if f["title"] == "Dead Event")
    assert dead_fp["child_name"] == "Jack"
    assert dead_fp["date"] == "2026-06-06"
    assert dead_fp["thread_id"] == "th-dead"
