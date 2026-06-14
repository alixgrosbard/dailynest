"""Title election in the resolver (Gate 0, 2026-06-14). The consolidation passes
being retired did collapse AND title promotion; the resolver must own the
canonical title or it ships the spike's naming regression ("Thanks for RSVPing
to Daniel's party" winning over "Daniel's 7th Birthday Party").

Election (reuses shared helpers; boilerplate-lead list per the gate doc):
promote RSVP-imperatives; non-placeholder > placeholder; non-boilerplate >
calendar/RSVP/reminder wrapper; honoree-bearing preferred; else longer.
Deterministic — the SE's commit-suite tier.
"""
import os
import tempfile
import datetime as dt

from radar_resolver import (_promote_title, _is_boilerplate_title, _elect_title,
                            resolve_run)
from database import Database


# --- _promote_title (named helper reuse) ---------------------------------------

def test_promote_rsvp_imperative_to_party_phrase():
    assert _promote_title("RSVP for Daniel's 7th Birthday Party") == "Daniel's 7th Birthday Party"
    # non-RSVP titles unchanged
    assert _promote_title("Daniel's 7th Birthday Party") == "Daniel's 7th Birthday Party"
    assert _promote_title("Seussical KIDS Summer Camp") == "Seussical KIDS Summer Camp"


# --- _is_boilerplate_title ------------------------------------------------------

def test_boilerplate_leads_detected():
    for t in ["Thanks for RSVPing to Daniel's party", "You're confirmed for the party",
              "Reminder: Daniel's Birthday Party this Saturday",
              "Confirmation: your spot is reserved", "RSVP confirmed"]:
        assert _is_boilerplate_title(t) is True, t


def test_real_names_not_boilerplate():
    for t in ["Daniel's 7th Birthday Party", "Seussical KIDS Summer Camp",
              "Spring Concert", "Field trip to the museum"]:
        assert _is_boilerplate_title(t) is False, t


# --- _elect_title ---------------------------------------------------------------

def test_clean_name_beats_boilerplate_either_order():
    assert _elect_title("Daniel's 7th Birthday Party",
                        "Thanks for RSVPing to Daniel's party") == "Daniel's 7th Birthday Party"
    assert _elect_title("Thanks for RSVPing to Daniel's party",
                        "Daniel's 7th Birthday Party") == "Daniel's 7th Birthday Party"


def test_enriched_title_beats_bare_phrase():
    assert _elect_title("Benny's birthday party at Chelsea Piers",
                        "Benny's birthday party") == "Benny's birthday party at Chelsea Piers"


def test_rsvp_imperative_promoted_then_beats_reminder():
    assert _elect_title("RSVP for Daniel's 7th Birthday Party",
                        "Reminder: party stuff") == "Daniel's 7th Birthday Party"


def test_honoree_preferred_over_generic():
    assert _elect_title("Daniel's Party", "School event") == "Daniel's Party"


# --- write path stores the elected/promoted title -------------------------------

def _db():
    db = Database(db_path=os.path.join(tempfile.mkdtemp(), "t.db"))
    uid = db.create_user("title@x.com", "g-title", "T")
    db.add_child(uid, "Sawyer")
    return db, uid


def _resolve_one(db, uid, title):
    parsed = {"events": [{"title": title, "date": "2026-06-20 14:00",
                          "child": "Sawyer", "source_email_id": "e1",
                          "source_subject": title}],
              "action_items": [], "items_to_bring": [], "schedule_changes": []}
    resolve_run(db, uid, "title@x.com", parsed, dt.date(2026, 6, 13), llm_call=None)
    return db.get_radar_items_for_user(uid, status="active")


def test_new_item_promotes_rsvp_imperative():
    db, uid = _db()
    items = _resolve_one(db, uid, "RSVP for Daniel's 7th Birthday Party")
    assert items[0]["title"] == "Daniel's 7th Birthday Party"


def test_new_item_preserves_enriched_and_non_party():
    db, uid = _db()
    assert _resolve_one(db, uid, "Benny's birthday party at Chelsea Piers")[0]["title"] \
        == "Benny's birthday party at Chelsea Piers"
    db2, uid2 = _db()
    assert _resolve_one(db2, uid2, "Seussical KIDS Summer Camp at PPAC")[0]["title"] \
        == "Seussical KIDS Summer Camp at PPAC"
