"""Defect 6 (2026-06-11 founder screenshot, Daniel's row): a Google-Calendar
invite's machine chrome rendered as CONTENT, and the RSVP nag rendered twice.

Observed detail lines on one row:
  * "Add event on Fri. Jun. 12 at 2:00pm EDT to your calendar"
    (calendar-invite boilerplate shipped as a description line)
  * the RSVP nag BOTH as a description line AND as a sub-line.

Contract:
  (a) calendar-boilerplate patterns ("Add event on ... to your calendar",
      "Going? Yes/No/Maybe", "view on Google Calendar") are stripped from
      descriptions / sub-lines / folded lines at the same sanitize
      chokepoint as entities/dashes — both engines;
  (b) when a row's sub-lines carry text near-identical to the description
      line, it renders ONCE — the sub-line wins (it has affordances).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from title_utils import strip_calendar_boilerplate
from digest_sender import DigestSender

BOILER_ADD = "Add event on Fri. Jun. 12 at 2:00pm EDT to your calendar"
BOILER_GOING = "Going? Yes/No/Maybe"
BOILER_VIEW = "view on Google Calendar"
NAG = "RSVP for Daniel's 4th Birthday Party if you haven't done so yet"


def _sender():
    return DigestSender(None, "https://dailynest.io", None, user_id=None)


# ---- (a) the shared strip helper ----

def test_strip_add_event_line():
    assert strip_calendar_boilerplate(BOILER_ADD) == ""


def test_strip_going_yes_no_maybe():
    assert strip_calendar_boilerplate(BOILER_GOING) == ""


def test_strip_view_on_google_calendar():
    assert strip_calendar_boilerplate(BOILER_VIEW) == ""


def test_strip_combined_chrome_blob():
    blob = f"{BOILER_ADD} {BOILER_GOING} {BOILER_VIEW}"
    assert strip_calendar_boilerplate(blob) == ""


def test_real_content_around_chrome_survives():
    s = ("Pizza and cake after the ceremony. "
         f"{BOILER_ADD}. Bring a swimsuit and towel.")
    out = strip_calendar_boilerplate(s)
    assert "Pizza and cake" in out
    assert "swimsuit and towel" in out
    assert "to your calendar" not in out


def test_innocent_calendar_mentions_untouched():
    s = "Please add the bake sale to your calendar of family traditions"
    assert strip_calendar_boilerplate(s) == s
    s2 = "Mark your calendar: Field Day is Friday"
    assert strip_calendar_boilerplate(s2) == s2


# ---- (a) production event row: chrome never renders as content ----

def test_event_row_never_ships_calendar_chrome():
    s = _sender()
    row = s._v2_render_event_row({
        "title": "Daniel's 4th Birthday Party",
        "date": "2026-06-12 14:00",
        "child": "Jack",
        "description": f"{BOILER_ADD} {BOILER_GOING} {BOILER_VIEW}",
    })
    assert "Add event on" not in row
    assert "Going?" not in row
    assert "Google Calendar" not in row


def test_event_row_sublines_strip_chrome():
    s = _sender()
    row = s._v2_render_event_row({
        "title": "Daniel's 4th Birthday Party",
        "date": "2026-06-12 14:00",
        "child": "Jack",
        "_sublines": [
            {"text": BOILER_ADD, "action": None, "kind": "action"},
            {"text": "Drop off at the blue gym doors", "action": None,
             "kind": "action"},
        ],
    })
    assert "Add event on" not in row
    assert "Drop off at the blue gym doors" in row


def test_event_row_folded_lines_strip_chrome():
    s = _sender()
    row = s._v2_render_event_row({
        "title": "Daniel's 4th Birthday Party",
        "date": "2026-06-12 14:00",
        "child": "Jack",
        "_folded_lines": [BOILER_ADD, "Bus leaves at 9:15 sharp"],
    })
    assert "Add event on" not in row
    assert "Bus leaves at 9:15 sharp" in row


# ---- (b) description vs sub-line: render once, sub-line wins ----

def test_nag_in_description_and_subline_renders_once():
    s = _sender()
    row = s._v2_render_event_row({
        "title": "Daniel's 4th Birthday Party",
        "date": "2026-06-12 14:00",
        "child": "Jack",
        "description": NAG,
        "_sublines": [
            {"text": NAG, "action": None, "kind": "action"},
            {"text": "Drop off at the blue gym doors", "action": None,
             "kind": "action"},
        ],
    })
    assert row.count("haven&#x27;t done so yet") == 1, (
        "the nag must render once — the sub-line wins")


def test_action_row_description_deduped_against_sublines():
    s = _sender()
    row = s._v2_render_action_row({
        "task": "Daniel's 4th Birthday Party",
        "deadline": "2026-06-12",
        "child": "Jack",
        "description": NAG,
        "_sublines": [
            {"text": NAG, "action": None},
            {"text": "Drop off at the blue gym doors", "action": None},
        ],
    })
    assert row.count("haven&#x27;t done so yet") == 1


def test_distinct_description_still_renders_alongside_sublines():
    s = _sender()
    row = s._v2_render_event_row({
        "title": "Spring Concert",
        "date": "2026-06-12 14:00",
        "child": "Jack",
        "description": "Doors open 30 minutes early for grandparents.",
        "_sublines": [
            {"text": "Drop off at the blue gym doors", "action": None,
             "kind": "action"},
            {"text": "Wear the white concert shirt", "action": None,
             "kind": "action"},
        ],
    })
    assert "Doors open 30 minutes early" in row
    assert "Drop off at the blue gym doors" in row


# ---- (a) new engine: the same chrome never reaches a radar row ----

def test_radar_clean_item_text_strips_chrome():
    from radar_brief import _clean_item_text
    it = _clean_item_text({
        "title": "Daniel's 4th Birthday Party",
        "kind": "dated",
        "description": f"{BOILER_ADD} {BOILER_GOING}",
        "facets": [{"text": BOILER_VIEW}, {"text": "Bring a wrapped book"}],
        "kids": ["Jack"],
    })
    assert "Add event on" not in (it.get("description") or "")
    texts = [f.get("text") for f in it["facets"]]
    assert "Bring a wrapped book" in texts
    assert all("Google Calendar" not in (t or "") for t in texts)
