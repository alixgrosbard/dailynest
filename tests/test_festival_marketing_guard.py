"""Defect 2 (2026-06-11 founder test sends): "Camp Flog Gnaw" — a music
FESTIVAL's marketing email — extracted as 5 kid rows because the scanner's
camp force-include tier (Tier 1.5) saw "Camp" in the sender and fired.

Observed rows:
  EVENT  "Camp Flog Gnaw Carnival 2026 - Day 2" (Nov 15)
  EVENT  "Purchase Camp Flog Gnaw Advance Sale passes (General Admission,
          VIP, or Super VIP) starting at 11am PT today before they sell out"
  TO-DO  "Book a Camp Flog Gnaw Hotel Package before rooms sell out"
  TO-DO  "Join the Camp Flog Gnaw waitlist (event is now sold out)"
  TO-DO  "Sign up for Camp Flog Gnaw email and/or SMS updates on the
          festival website"

Contract:
  (a) scanner: the camp force-include tier must NOT fire when entertainment-
      festival signals dominate (>= 2 distinct of festival/carnival/lineup/
      passes/GA/VIP/sold out/waitlist/hotel package/presale) AND there is no
      school/kid context;
  (b) stored rows matching the same signals are hidden via the existing
      recoverable family-noise hide path (hidden_reason='family_noise'),
      and the durable to-do chokepoint (get_open_action_items) filters them;
  (c) CONSERVATIVE: a real day-camp email mentioning "carnival day" with
      kid/school context must NOT be caught.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from family_filters import (
    apply_family_noise_guard,
    is_entertainment_festival_noise,
)
from smart_scanner import SmartScanner

FLOG_SENDER = "Camp Flog Gnaw <noreply@campfloggnaw.com>"
FLOG_SUBJECT = "Camp Flog Gnaw Carnival 2026 - Advance Sale starts today"
FLOG_SNIPPET = ("Purchase Camp Flog Gnaw Advance Sale passes (General "
                "Admission, VIP, or Super VIP) starting at 11am PT today "
                "before they sell out. Book a Camp Flog Gnaw Hotel Package. "
                "Join the waitlist - the event is now sold out. See the "
                "full lineup on the festival website.")

ROW_EVENT_DAY2 = "Camp Flog Gnaw Carnival 2026 - Day 2"
ROW_EVENT_PASSES = ("Purchase Camp Flog Gnaw Advance Sale passes (General "
                    "Admission, VIP, or Super VIP) starting at 11am PT "
                    "today before they sell out")
ROW_TODO_HOTEL = "Book a Camp Flog Gnaw Hotel Package before rooms sell out"
ROW_TODO_WAITLIST = "Join the Camp Flog Gnaw waitlist (event is now sold out)"
ROW_TODO_SMS = ("Sign up for Camp Flog Gnaw email and/or SMS updates on the "
                "festival website")

# A REAL day camp's carnival-day email — must never be caught.
CAMP_SENDER = "Ramapo Country Day Camp <info@ramapocountryday.com>"
CAMP_SUBJECT = "Carnival Day this Friday!"
CAMP_SNIPPET = ("Campers should arrive by 9am for Carnival Day. Drop-off at "
                "the main gate as usual; counselors will walk groups over. "
                "The packing list is attached.")


# ---- (a) scanner force-include guard ----

def test_festival_email_is_not_force_included():
    inc, why = SmartScanner._camp_recall_include(
        FLOG_SENDER, FLOG_SUBJECT, FLOG_SNIPPET, set())
    assert inc is False, f"festival marketing force-included via {why!r}"


def test_real_camp_carnival_day_still_force_included():
    inc, why = SmartScanner._camp_recall_include(
        CAMP_SENDER, CAMP_SUBJECT, CAMP_SNIPPET, set())
    assert inc is True, "a real camp's carnival-day email must stay included"


def test_camp_logistics_email_unaffected():
    inc, _ = SmartScanner._camp_recall_include(
        "Spring Lake Day Camp <office@springlakedaycamp.com>",
        "First day of camp - what to bring",
        "Drop-off begins at 8:45. The packing list and health forms are due.",
        set())
    assert inc is True


# ---- the shared signal detector ----

def test_each_observed_row_with_its_subject_is_festival_noise():
    for row in (ROW_EVENT_DAY2, ROW_EVENT_PASSES, ROW_TODO_HOTEL,
                ROW_TODO_WAITLIST, ROW_TODO_SMS):
        assert is_entertainment_festival_noise(row, FLOG_SUBJECT), row


def test_passes_row_is_festival_noise_standalone():
    assert is_entertainment_festival_noise(ROW_EVENT_PASSES)


def test_single_signal_titles_are_not_noise_alone():
    # one weak signal with no corroboration must not hide a row
    assert not is_entertainment_festival_noise("Spring Carnival")
    assert not is_entertainment_festival_noise("Buy pool passes for summer")


def test_kid_school_context_vetoes_the_signal():
    assert not is_entertainment_festival_noise(
        "Carnival Day this Friday!",
        "Campers should arrive by 9am. Drop-off at the main gate. "
        "Counselors will walk groups over.")
    assert not is_entertainment_festival_noise(
        "School musical tickets - general admission passes on sale",
        "PTA families: students perform Friday in the school auditorium.")


# ---- (b) recoverable hide path for already-stored rows ----

def test_noise_guard_hides_festival_rows_deterministically():
    items = [
        {"title": ROW_EVENT_DAY2, "child": "Jack", "event_id": "e1",
         "source_subject": FLOG_SUBJECT, "source_sender": FLOG_SENDER},
        {"title": "Field Day", "child": "Jack", "event_id": "e2",
         "source_subject": "Field Day reminder",
         "source_sender": "Maple Street School <office@maplestreet.org>"},
    ]
    kept, filtered = apply_family_noise_guard(items, item_kind="event",
                                              use_llm=False)
    kept_titles = [i.get("title") for i in kept]
    assert "Field Day" in kept_titles
    assert ROW_EVENT_DAY2 not in kept_titles
    assert any(i.get("title") == ROW_EVENT_DAY2
               and i.get("_filter_reason") == "family_noise"
               for i in filtered), "must ride the recoverable hide path"


def test_noise_guard_catches_kid_attributed_festival_rows():
    """Festival marketing mis-attributed to a kid must still hide — the
    family-attribution gate doesn't protect it (high-precision signals)."""
    items = [{"task": ROW_TODO_WAITLIST, "child": "Jack", "item_id": "a1",
              "source_subject": FLOG_SUBJECT}]
    kept, filtered = apply_family_noise_guard(items, item_kind="action",
                                              use_llm=False)
    assert kept == []
    assert filtered and filtered[0]["_filter_reason"] == "family_noise"


def test_real_camp_carnival_row_survives_the_guard():
    items = [{"title": "Carnival Day", "child": "Lucie", "event_id": "e3",
              "source_subject": CAMP_SUBJECT,
              "description": "Campers should arrive by 9am; counselors will "
                             "walk groups over from drop-off."}]
    kept, filtered = apply_family_noise_guard(items, item_kind="event",
                                              use_llm=False)
    assert [i.get("title") for i in kept] == ["Carnival Day"]
    assert filtered == []


# ---- (b) durable to-do chokepoint ----

def test_get_open_action_items_filters_festival_rows():
    from database import Database
    tmp = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(tmp, "t.db"))
        uid = db.create_user("parent@example.com", "g-1", "Test Parent")
        db.add_action_item("ai-flog", ROW_TODO_HOTEL, uid, deadline=None,
                           urgency="low", child_name="Jack",
                           source_email_id="g-flog",
                           source_subject=FLOG_SUBJECT)
        db.add_action_item("ai-slip", "Return the permission slip", uid,
                           deadline=None, urgency="high", child_name="Jack",
                           source_email_id="g-school",
                           source_subject="Permission slip due")
        tasks = [r.get("task") for r in db.get_open_action_items(uid)]
        assert "Return the permission slip" in tasks
        assert ROW_TODO_HOTEL not in tasks
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
