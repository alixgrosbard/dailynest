"""Regression: tonight's (2026-06-10) 9:15 PM production digest hero summary
said "Today is a big one -- make sure you're at 79th St." — but the 79th St
bus pickups were 8:00 AM / 2:50 PM / 4:55 PM, all already past. The rows were
correctly demoted, but the narrative/summary path still referenced them.

Fixes under test:
1. parser side — the summary INPUT set excludes elapsed timed today items the
   same way the row renderer does (filter_elapsed_today_items).
2. render side — an evening send whose today items have ALL elapsed never
   ships the AI summary (it described a day that's over); deterministic
   forward-looking copy ships instead.
3. '--' double-hyphen from AI output is sanitized to a comma in the narrative.
"""
import datetime as _dt

from claude_parser import filter_elapsed_today_items
from digest_sender import DigestSender

NOW_EVENING = _dt.datetime(2026, 6, 10, 21, 15)
NOW_MORNING = _dt.datetime(2026, 6, 10, 9, 0)

# Tonight's real shape: three timed 79th St pickups, all elapsed by 9:15 PM.
ELAPSED_TODAY_EVENTS = [
    {"child": "Lucie", "title": "Camp bus pickup at 79th St", "date": "2026-06-10 08:00"},
    {"child": "Lucie", "title": "Camp bus drop-off at 79th St", "date": "2026-06-10 14:50"},
    {"child": "Lucie", "title": "Late bus drop-off at 79th St", "date": "2026-06-10 16:55"},
]

SUMMARY_79TH = "Today is a big one -- make sure you're at 79th St."


def _sender(now):
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._cached_user_email = "anyone@example.com"
    s._v2_now_local = lambda: now
    return s


# ---- 1. parser-side input filter ----

def test_elapsed_timed_today_events_are_excluded_from_summary_input():
    results = {"events": list(ELAPSED_TODAY_EVENTS), "action_items": [],
               "schedule_changes": [], "items_to_bring": []}
    out = filter_elapsed_today_items(results, NOW_EVENING)
    assert out["events"] == []


def test_future_timed_and_dateonly_and_tomorrow_items_are_kept():
    results = {
        "events": [
            {"title": "Tonight concert", "date": "2026-06-10 21:45"},   # still ahead
            {"title": "All-day spirit day", "date": "2026-06-10"},       # date-only
            {"title": "Tomorrow field day", "date": "2026-06-11 08:00"},
        ],
        "action_items": [
            {"task": "Form due 3pm today", "deadline": "2026-06-10 15:00"},  # elapsed
            {"task": "Form due tomorrow", "deadline": "2026-06-11"},
        ],
        "schedule_changes": [
            {"change": "Early pickup happened", "date": "2026-06-10 12:00"},  # elapsed
        ],
        "items_to_bring": [
            {"item": "Towel", "date_needed": "2026-06-11"},
        ],
    }
    out = filter_elapsed_today_items(results, NOW_EVENING)
    assert [e["title"] for e in out["events"]] == [
        "Tonight concert", "All-day spirit day", "Tomorrow field day"]
    assert [a["task"] for a in out["action_items"]] == ["Form due tomorrow"]
    assert out["schedule_changes"] == []
    assert [b["item"] for b in out["items_to_bring"]] == ["Towel"]


def test_filter_never_mutates_the_input():
    results = {"events": list(ELAPSED_TODAY_EVENTS), "action_items": [],
               "schedule_changes": [], "items_to_bring": []}
    filter_elapsed_today_items(results, NOW_EVENING)
    assert len(results["events"]) == 3


# ---- 2. render-side evening guard ----

def test_evening_summary_with_only_elapsed_today_items_is_vetoed():
    s = _sender(NOW_EVENING)
    html = s._v2_narrative_html({"summary": SUMMARY_79TH}, [], [],
                                list(ELAPSED_TODAY_EVENTS), [], state=None)
    assert "79th" not in html
    assert "big one" not in html


def test_evening_summary_kept_when_a_today_item_is_still_live():
    live = list(ELAPSED_TODAY_EVENTS) + [
        {"child": "Lucie", "title": "Evening recital", "date": "2026-06-10 21:45"}]
    s = _sender(NOW_EVENING)
    html = s._v2_narrative_html({"summary": SUMMARY_79TH}, [], [], live, [], state=None)
    assert "79th" in html


def test_morning_summary_unaffected_by_the_guard():
    s = _sender(NOW_MORNING)
    html = s._v2_narrative_html({"summary": SUMMARY_79TH}, [], [],
                                list(ELAPSED_TODAY_EVENTS), [], state=None)
    assert "79th" in html


# ---- 3. '--' sanitization in the narrative ----

def test_double_hyphen_in_ai_summary_becomes_a_comma():
    s = _sender(NOW_MORNING)
    html = s._v2_narrative_html({"summary": SUMMARY_79TH}, [], [],
                                list(ELAPSED_TODAY_EVENTS), [], state=None)
    assert "--" not in html
    assert "Today is a big one, make sure" in html


def test_em_dash_in_ai_summary_becomes_a_comma():
    s = _sender(NOW_MORNING)
    html = s._v2_narrative_html(
        {"summary": "Quick heads up — the picnic moved to the gym."},
        [], [], list(ELAPSED_TODAY_EVENTS), [], state=None)
    assert "—" not in html and "&#8212;" not in html
    assert "heads up, the picnic" in html
