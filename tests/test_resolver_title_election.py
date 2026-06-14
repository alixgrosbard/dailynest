"""Title election in the resolver (2026-06-14, review Q2 — prerequisite for
deleting the consolidation passes). The retired passes did collapse AND title
promotion; the resolver must own the canonical *rank* or it ships the naming
regression the spike showed ("Thanks for RSVPing to Daniel's party" winning).

Design: RANK, don't rewrite. A title that LEADS with its clean event phrase
beats a wrapper/instruction that buries it — but titles are stored raw, so
enrichment ("... at Chelsea Piers") and instruction content ("Knicks gear")
are never truncated. Pure-function, deterministic (no LLM) — the SE's
commit-suite tier.
"""
import os
import tempfile
import datetime as dt

from radar_resolver import _leads_with_event_phrase, _richer_title, resolve_run
from database import Database


# --- helper: _leads_with_event_phrase ------------------------------------------

def test_clean_and_enriched_names_lead_with_phrase():
    assert _leads_with_event_phrase("Daniel's 7th Birthday Party") is True
    assert _leads_with_event_phrase("Benny's birthday party at Chelsea Piers") is True


def test_wrappers_and_instructions_do_not_lead_with_phrase():
    assert _leads_with_event_phrase("Thanks for RSVPing to Daniel's party") is False
    assert _leads_with_event_phrase("Reminder: Daniel's Birthday Party this Saturday") is False
    assert _leads_with_event_phrase("Have child wear Knicks gear to Benny's birthday party") is False


def test_non_party_titles_have_no_phrase():
    for t in ["Seussical KIDS Summer Camp at PPAC", "Spring Concert",
              "Field trip to the science museum", "Pay $326 tuition by Friday"]:
        assert _leads_with_event_phrase(t) is False


# --- _richer_title ranking ------------------------------------------------------

def test_clean_event_name_beats_wrapper():
    assert _richer_title("Daniel's 7th Birthday Party",
                         "Thanks for RSVPing to Daniel's party") is True
    assert _richer_title("Thanks for RSVPing to Daniel's party",
                         "Daniel's 7th Birthday Party") is False


def test_enriched_title_replaces_bare_phrase():
    # both lead with the phrase -> longer (enriched) wins; nothing truncated
    assert _richer_title("Benny's birthday party at Chelsea Piers",
                         "Benny's birthday party") is True


def test_instruction_never_clobbers_clean_name():
    assert _richer_title("Have child wear Knicks gear to Benny's birthday party",
                         "Benny's 7th Birthday Party") is False


# --- write path stores titles RAW (no promotion / no mangling) ------------------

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


def test_titles_stored_raw_not_mangled():
    db, uid = _db()
    # enriched party name preserved verbatim
    items = _resolve_one(db, uid, "Benny's birthday party at Chelsea Piers")
    assert items[0]["title"] == "Benny's birthday party at Chelsea Piers"
    # non-party title preserved verbatim
    db2, uid2 = _db()
    items2 = _resolve_one(db2, uid2, "Seussical KIDS Summer Camp at PPAC")
    assert items2[0]["title"] == "Seussical KIDS Summer Camp at PPAC"
