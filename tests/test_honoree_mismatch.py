"""Fix 1 (2026-06-11 QA, beckykatzdavis): title/description honoree MISMATCH.

Real finding: an event titled "Ainsley's 6th Birthday Party" (June 20) whose
DESCRIPTION read "Bowling party for Max's 6th birthday" — title and body about
two DIFFERENT parties. Root cause: the "richer description wins" adoption paths
(database.add_pending_event's two same-event update branches, and
event_consolidation.select_survivor's folded facet lines) adopt a description
without checking that its party HONOREE matches the kept title's honoree. A
generic re-extract title ("6th Birthday Party") fuzzy-matches the stored
Ainsley row (containment after normalization, and no LEADING possessor so the
possessor-mismatch guard never fires), and Max's longer description gets
grafted onto Ainsley's title.

The guard: reconcile_guard.description_honoree_conflict(title, description) —
True only when BOTH carry a party-honoree phrase and the honorees differ. On
conflict the adoption is REFUSED (existing description kept / facet line not
folded / subtitle suppressed at render) and a greppable `[honoree-mismatch]`
line is logged. One-sided honorees never block: a party row's description
legitimately may not re-name the honoree, and a generic-titled party event
often names its honoree ONLY in the description (the cross-bin fold case).
"""

import sqlite3
from tests.neutral_db import connect as neutral_connect

import pytest

from reconcile_guard import description_honoree_conflict
from event_consolidation import select_survivor
from digest_sender import DigestSender


AINSLEY_TITLE = "Ainsley's 6th Birthday Party"
MAX_DESC = ("Bowling party for Max's 6th birthday at Bowlero Chelsea, "
            "please RSVP by Friday")
AINSLEY_DESC = ("Bowling party for Ainsley's 6th birthday at Bowlero Chelsea, "
                "please RSVP by Friday")
NEUTRAL_DESC = ("Bowling at Bowlero Chelsea, arrive 15 minutes early and "
                "wear bowling socks please")


# ---- the guard itself --------------------------------------------------------

def test_conflict_on_different_honorees():
    assert description_honoree_conflict(AINSLEY_TITLE, MAX_DESC)


def test_no_conflict_same_honoree():
    assert not description_honoree_conflict(AINSLEY_TITLE, AINSLEY_DESC)


def test_no_conflict_when_description_names_no_honoree():
    # A clock time / date in the desc must not block (prose numbers are noise).
    assert not description_honoree_conflict(
        AINSLEY_TITLE, "Party on June 20 at 2:30pm, bring a gift")


def test_no_conflict_when_title_names_no_honoree():
    # Generic-titled party events name the honoree ONLY in the description
    # (the legit cross-bin case) — must never block.
    assert not description_honoree_conflict(
        "Event at The Dalton School - PE Center",
        "This is Benny's 7th Birthday Party, running 10:30am-12pm.")


def test_no_conflict_on_empty_inputs():
    assert not description_honoree_conflict('', MAX_DESC)
    assert not description_honoree_conflict(AINSLEY_TITLE, '')
    assert not description_honoree_conflict(None, None)


# ---- durable chokepoint 1: add_pending_event same-date update branch ---------

def _fetch_event(temp_db, event_id):
    conn = neutral_connect(temp_db)
    conn.row_factory = sqlite3.Row
    row = conn.execute(
        "SELECT * FROM pending_events WHERE event_id = ?", (event_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def test_same_date_update_refuses_conflicting_description(temp_db):
    uid = temp_db.create_user("becky@example.com", "g-b", "Becky")
    first = temp_db.add_pending_event(
        event_id="ev-ainsley", title=AINSLEY_TITLE,
        start_time="2026-06-20 14:00", description="Join us to celebrate!",
        user_id=uid, child_name="Oliver")
    # Re-extract with a GENERIC title (no leading possessor, containment match)
    # carrying Max's longer description — the exact wrong-merge disguise.
    second = temp_db.add_pending_event(
        event_id="ev-max", title="6th Birthday Party",
        start_time="2026-06-20", description=MAX_DESC, user_id=uid)
    assert second == first                      # fuzzy dedup matched, as live
    row = _fetch_event(temp_db, first)
    assert row["title"] == AINSLEY_TITLE
    assert row["description"] == "Join us to celebrate!"   # adoption REFUSED


def test_same_date_update_still_adopts_same_honoree_description(temp_db):
    uid = temp_db.create_user("b2@example.com", "g-b2", "B2")
    first = temp_db.add_pending_event(
        event_id="ev-a2", title=AINSLEY_TITLE,
        start_time="2026-06-20 14:00", description="Join us!", user_id=uid)
    temp_db.add_pending_event(
        event_id="ev-a3", title="6th Birthday Party",
        start_time="2026-06-20", description=AINSLEY_DESC, user_id=uid)
    row = _fetch_event(temp_db, first)
    assert row["description"] == AINSLEY_DESC   # richer same-party desc wins


def test_same_date_update_still_adopts_neutral_description(temp_db):
    uid = temp_db.create_user("b3@example.com", "g-b3", "B3")
    first = temp_db.add_pending_event(
        event_id="ev-a4", title=AINSLEY_TITLE,
        start_time="2026-06-20 14:00", description="Join us!", user_id=uid)
    temp_db.add_pending_event(
        event_id="ev-a5", title="6th Birthday Party",
        start_time="2026-06-20", description=NEUTRAL_DESC, user_id=uid)
    row = _fetch_event(temp_db, first)
    assert row["description"] == NEUTRAL_DESC   # no honoree -> enrichment OK


def test_title_adoption_refused_when_it_conflicts_with_kept_description(temp_db):
    # Symmetric hazard: existing generic title + Ainsley description; a LONGER
    # Max title arrives with no description. Adopting it would graft Max's
    # title onto Ainsley's body — refuse the title adoption too.
    uid = temp_db.create_user("b4@example.com", "g-b4", "B4")
    first = temp_db.add_pending_event(
        event_id="ev-a6", title="6th Birthday Party",
        start_time="2026-06-20 14:00", description=AINSLEY_DESC, user_id=uid)
    temp_db.add_pending_event(
        event_id="ev-a7", title="Max's 6th Birthday Party at Bowlero",
        start_time="2026-06-20", description=None, user_id=uid)
    row = _fetch_event(temp_db, first)
    assert row["title"] == "6th Birthday Party"
    assert row["description"] == AINSLEY_DESC


# ---- durable chokepoint 2: add_pending_event rescan-drift branch -------------

def test_rescan_drift_refuses_conflicting_description(temp_db):
    uid = temp_db.create_user("b5@example.com", "g-b5", "B5")
    first = temp_db.add_pending_event(
        event_id="ev-d1", title=AINSLEY_TITLE,
        start_time="2026-06-20 14:00", description="Join us to celebrate!",
        user_id=uid, source_email_id="em-1")
    # Backdate created_at so the drift branch's >5min gate passes.
    conn = neutral_connect(temp_db)
    conn.execute(
        "UPDATE pending_events SET created_at = datetime('now', '-1 hour') "
        "WHERE event_id = ?", (first,))
    conn.commit()
    conn.close()
    # Same email re-parsed later: drifted date + conflicting longer desc.
    second = temp_db.add_pending_event(
        event_id="ev-d2", title="6th Birthday Party",
        start_time="2026-06-21", description=MAX_DESC, user_id=uid,
        source_email_id="em-1")
    assert second == first
    row = _fetch_event(temp_db, first)
    assert row["description"] == "Join us to celebrate!"   # adoption REFUSED


def test_rescan_drift_still_adopts_same_honoree_description(temp_db):
    uid = temp_db.create_user("b6@example.com", "g-b6", "B6")
    first = temp_db.add_pending_event(
        event_id="ev-d3", title=AINSLEY_TITLE,
        start_time="2026-06-20 14:00", description="Join us!", user_id=uid,
        source_email_id="em-2")
    conn = neutral_connect(temp_db)
    conn.execute(
        "UPDATE pending_events SET created_at = datetime('now', '-1 hour') "
        "WHERE event_id = ?", (first,))
    conn.commit()
    conn.close()
    temp_db.add_pending_event(
        event_id="ev-d4", title="6th Birthday Party",
        start_time="2026-06-21", description=AINSLEY_DESC, user_id=uid,
        source_email_id="em-2")
    row = _fetch_event(temp_db, first)
    assert row["description"] == AINSLEY_DESC


# ---- durable chokepoint 3: event_consolidation.select_survivor ---------------

def test_select_survivor_refuses_conflicting_folded_line():
    base = {"title": AINSLEY_TITLE, "date": "2026-06-20",
            "description": "Celebrate with us at Bowlero Chelsea — pizza, "
                           "cake and two lanes reserved for the kids"}
    twin = {"title": "6th Birthday Party", "date": "2026-06-20",
            "description": MAX_DESC}
    surv = select_survivor([base, twin])
    assert surv["title"].startswith("Ainsley")
    assert all("max" not in (ln or "").lower()
               for ln in surv.get("_folded_lines") or [])


def test_select_survivor_keeps_neutral_folded_line():
    base = {"title": AINSLEY_TITLE, "date": "2026-06-20",
            "description": "Celebrate with us at Bowlero Chelsea — pizza, "
                           "cake and two lanes reserved for the kids"}
    twin = {"title": "6th Birthday Party", "date": "2026-06-20",
            "description": NEUTRAL_DESC}
    surv = select_survivor([base, twin])
    assert any("bowling socks" in (ln or "").lower()
               for ln in surv.get("_folded_lines") or [])


# ---- render belt-and-suspenders: description subtitle suppressed -------------

def test_render_suppresses_foreign_honoree_subtitle():
    item = {"title": AINSLEY_TITLE, "description": MAX_DESC}
    html = DigestSender._v2_why_subtitle(item)
    assert "Max" not in html                    # subtitle suppressed
    assert "Bowling party" not in html


def test_render_keeps_same_honoree_subtitle():
    item = {"title": AINSLEY_TITLE, "description": AINSLEY_DESC}
    html = DigestSender._v2_why_subtitle(item)
    assert "Bowling party" in html


def test_render_keeps_honoree_desc_under_generic_title():
    # The legit cross-bin shape: generic title, honoree only in description.
    item = {"title": "Event at The Dalton School - PE Center",
            "description": "This is Benny's 7th Birthday Party, "
                           "running 10:30am-12pm at the PE Center."}
    html = DigestSender._v2_why_subtitle(item)
    assert "Benny" in html
