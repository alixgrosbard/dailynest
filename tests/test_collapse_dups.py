"""Tests for collapsing event+action duplicates into one row (2026-05-30).

The same real thing was being extracted as both an event AND an action (pajama
party, transportation deadline), showing twice. Collapse keeps the event and
moves the action's grounded "why" onto it — but must NOT merge two genuinely
different topics, and must NOT collapse a prerequisite action.
"""
from main import _collapse_duplicate_actions_into_events


def test_collapses_bring_into_event_and_transfers_why():
    pd = {
        "events": [{"title": "Oak Room pajama party", "date": "2026-06-02", "child": "Lucie"}],
        "items_to_bring": [{"item": "Coziest pajamas", "date_needed": "2026-06-02",
                            "child": "Lucie", "_why": "Pajama party is June 2."}],
        "action_items": [],
    }
    out = _collapse_duplicate_actions_into_events(pd)
    assert out["items_to_bring"] == []                              # bring collapsed away
    assert len(out["events"]) == 1
    assert out["events"][0]["_why"] == "Pajama party is June 2."    # why moved to the kept event


def test_collapses_each_dup_but_keeps_distinct_topics_separate():
    pd = {
        "events": [
            {"title": "Transportation Deadline (2026-27)", "date": "2026-06-05", "child": "Family"},
            {"title": "Selby bus routes contract deadline", "date": "2026-06-01", "child": "Family"},
        ],
        "action_items": [
            {"task": "Submit Student Transportation Form for 2026-27", "deadline": "2026-06-05", "child": "Family"},
            {"task": "Complete Selby bus route contract", "deadline": "2026-06-01", "child": "Family"},
        ],
        "items_to_bring": [],
    }
    out = _collapse_duplicate_actions_into_events(pd)
    # each action collapses into its matching event; the two distinct topics
    # (transportation form vs Selby) are NOT merged together.
    assert out["action_items"] == []
    assert len(out["events"]) == 2


def test_does_not_collapse_a_prerequisite_action():
    pd = {
        "events": [{"title": "Field trip to the zoo", "date": "2026-06-05", "child": "Jack"}],
        "action_items": [{"task": "Sign the permission slip", "deadline": "2026-06-05", "child": "Jack"}],
        "items_to_bring": [],
    }
    out = _collapse_duplicate_actions_into_events(pd)
    # "permission slip" shares no distinctive word with "field trip to the zoo"
    assert len(out["action_items"]) == 1


def test_different_day_is_not_collapsed():
    pd = {
        "events": [{"title": "Pajama party", "date": "2026-06-02", "child": "Lucie"}],
        "items_to_bring": [{"item": "Pajamas", "date_needed": "2026-06-09", "child": "Lucie"}],
        "action_items": [],
    }
    out = _collapse_duplicate_actions_into_events(pd)
    assert len(out["items_to_bring"]) == 1   # same words but different day -> kept
