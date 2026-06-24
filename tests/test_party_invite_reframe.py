"""Founder ruling 2026-06-24: a party-platform invite with no parseable in-body
date should still become the party EVENT (PARTY_INVITE_REFRAME), not a bare
"RSVP to..." to-do; a reminder must not become a second row. Default-OFF.
"""
import os
import claude_parser as cp


def _set(v):
    if v is None:
        os.environ.pop("PARTY_INVITE_REFRAME", None)
    else:
        os.environ["PARTY_INVITE_REFRAME"] = v


def _invite(gid, subj="You're invited!", body="Sammy's 5th Birthday Party! Join us. RSVP soon.",
            sender="invites@paperlesspost.com"):
    return {"id": gid, "subject": subj, "body": body, "sender": sender,
            "date": "2026-06-20T10:00:00Z"}


def test_flag_off_no_event_for_undated_invite():
    _set(None)
    res = {"events": [], "action_items": []}
    added = cp.recover_party_invite_events(res, [_invite("g1")], known_children=[])
    assert added == [] and res["events"] == []          # legacy: to-do stands alone


def test_flag_on_undated_invite_becomes_event():
    _set("1")
    try:
        res = {"events": [], "action_items": [
            {"task": "RSVP to Sammy's 5th Birthday", "gmail_id": "g1"}]}
        added = cp.recover_party_invite_events(res, [_invite("g1")], known_children=[])
        assert len(added) == 1
        ev = added[0]
        assert "Sammy" in ev["title"] and "Birthday" in ev["title"]
        assert not ev["title"].lower().startswith("rsvp")   # the EVENT, not a to-do
        # the orphan RSVP to-do is folded (related_event_title set)
        assert res["action_items"][0].get("related_event_title") == ev["title"]
    finally:
        _set(None)


def test_flag_on_reminder_does_not_duplicate():
    _set("1")
    try:
        # an existing party event (from the original invite) + a reminder email
        res = {"events": [{"title": "Sammy's 5th Birthday Party", "date": "",
                           "gmail_id": "g1"}], "action_items": []}
        reminder = _invite("g2", subj="Reminder: RSVP to Sammy's party",
                           body="Reminder! Sammy's 5th Birthday Party. Please RSVP.")
        added = cp.recover_party_invite_events(res, [reminder], known_children=[])
        assert added == []                                  # no second row (#4)
    finally:
        _set(None)


def test_flag_on_low_signal_no_honoree_not_fabricated():
    _set("1")
    try:
        res = {"events": [], "action_items": []}
        # no honoree name anywhere -> must NOT fabricate an event
        bland = _invite("g3", subj="You have a new card", body="View your card. RSVP.")
        added = cp.recover_party_invite_events(res, [bland], known_children=[])
        assert added == []
    finally:
        _set(None)
