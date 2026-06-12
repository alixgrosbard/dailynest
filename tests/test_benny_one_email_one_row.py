"""Defect 4, OLD engine (2026-06-11 founder test send): ONE email about one
party (the Benny invite) still rendered as FIVE scattered rows:

  EVENT  "Benny's 7th Birthday Party at The Dalton PE Center"  (promoted parent)
  EVENT  "Event at The Dalton School - PE Center, 200 E 87th St, New York"
         (Family, generic venue placeholder, no honoree anywhere accessible)
  TO-DO  "RSVP to Benny's 7th birthday party and coordinate drop-off for Jack"
  TO-DO  "RSVP for Benny's birthday party and plan drop-off"   (Family wording)
  TO-DO  "Make sure the Knicks gear is ready for Benny's party"

Why the folds left them loose (root causes pinned here):
  * the honoree cross-bin fold required keyed members to carry the PARTY's
    date — the RSVP/gear to-dos are undated, so they never qualified;
  * the keyless venue event ("Event at <location>") has no party/birthday
    token, so the generic-reference absorption rule skipped it;
  * the same-source fold buckets strictly by day, so the undated rows fell
    out and the dated remainder (2 rows) was under its threshold;
  * "Make sure ..." wasn't an instruction lead, so the classifier could
    read the gear to-do as its own anchor.

Contract: one email about one party yields ONE rendered row; every member's
text survives as a sub-line (display-only, recoverable).
"""
import datetime
import os
import sys

import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender

NY = pytz.timezone("America/New_York")
ANCHOR = NY.localize(datetime.datetime(2026, 6, 11, 7, 0))

SRC = "benny-1"
SUBJECT = "You're invited to Benny's 7th Birthday Party!"
SENDER = "Paperless Post <invitations@paperlesspost.com>"

ROW_PARENT = {
    "title": "Benny's 7th Birthday Party at The Dalton PE Center",
    "date": "2026-06-11 10:30", "child": "Jack", "event_id": "ev-parent",
    "id": "ev-parent", "gmail_id": SRC,
    "description": "Join us to celebrate Benny's 7th birthday from "
                   "10:30am-12pm at The Dalton School PE Center.",
    "source_subject_full": SUBJECT, "source_subject": SUBJECT,
    "source_sender": SENDER,
}
ROW_VENUE = {
    "title": "Event at The Dalton School - PE Center, 200 E 87th St, New York",
    "date": "2026-06-11 10:30", "child": "Family", "event_id": "ev-venue",
    "id": "ev-venue", "gmail_id": SRC,
    "source_subject_full": SUBJECT, "source_subject": SUBJECT,
    "source_sender": SENDER,
}
ROW_RSVP_JACK = {
    "task": "RSVP to Benny's 7th birthday party and coordinate drop-off for Jack",
    "deadline": "", "child": "Jack", "_action_id": "a-rsvp-jack",
    "gmail_id": SRC, "source_subject_full": SUBJECT,
    "source_subject": SUBJECT, "source_sender": SENDER, "urgency": "low",
}
ROW_RSVP_FAMILY = {
    "task": "RSVP for Benny's birthday party and plan drop-off",
    "deadline": "", "child": "Family", "_action_id": "a-rsvp-family",
    "gmail_id": SRC, "source_subject_full": SUBJECT,
    "source_subject": SUBJECT, "source_sender": SENDER, "urgency": "low",
}
ROW_GEAR = {
    "task": "Make sure the Knicks gear is ready for Benny's party",
    "deadline": "", "child": "Jack", "_action_id": "a-gear",
    "gmail_id": SRC, "source_subject_full": SUBJECT,
    "source_subject": SUBJECT, "source_sender": SENDER, "urgency": "low",
}


def _sender():
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._v2_local_now_cache = ANCHOR
    return s


def _render(actions, events):
    return _sender()._v2_render_sorted_rows([dict(a) for a in actions],
                                            [dict(e) for e in events])


def test_benny_five_rows_render_as_one():
    html = _render([ROW_RSVP_JACK, ROW_RSVP_FAMILY, ROW_GEAR],
                   [ROW_PARENT, ROW_VENUE])
    assert html.count("border-bottom:1px solid #E4DCD0") == 1, (
        "one email about one party must render ONE row")
    # the row leads with the party
    assert "Benny" in html
    # nothing is silently dropped — every member's text survives
    assert "Knicks gear" in html
    assert "coordinate drop-off for Jack" in html
    assert "plan drop-off" in html
    assert "The Dalton School" in html


def test_benny_order_does_not_matter():
    html = _render([ROW_GEAR, ROW_RSVP_FAMILY, ROW_RSVP_JACK],
                   [ROW_VENUE, ROW_PARENT])
    assert html.count("border-bottom:1px solid #E4DCD0") == 1
    assert "Knicks gear" in html


def test_two_parties_from_two_emails_never_merge():
    other = {
        "title": "Celina's 6th Birthday Party at Chelsea Piers",
        "date": "2026-06-11 15:00", "child": "Lucie",
        "event_id": "ev-celina", "id": "ev-celina", "gmail_id": "celina-9",
        "description": "Celebrate Celina's 6th birthday at Chelsea Piers.",
        "source_subject_full": "Celina's 6th Birthday Party",
        "source_sender": "Evite <invites@evite.com>",
    }
    html = _render([ROW_RSVP_JACK, ROW_RSVP_FAMILY, ROW_GEAR],
                   [ROW_PARENT, ROW_VENUE, other])
    assert "Celina" in html
    assert html.count("border-bottom:1px solid #E4DCD0") == 2, (
        "Benny folds to one row; Celina keeps her own")


def test_undated_todo_from_a_different_email_is_not_absorbed():
    stray = {
        "task": "Sign the field trip permission slip",
        "deadline": "", "child": "Jack", "_action_id": "a-stray",
        "gmail_id": "school-3",
        "source_subject_full": "Field trip Friday",
        "source_sender": "Maple Street School <office@maplestreet.org>",
        "urgency": "low",
    }
    html = _render([ROW_RSVP_JACK, ROW_RSVP_FAMILY, ROW_GEAR, stray],
                   [ROW_PARENT, ROW_VENUE])
    assert "permission slip" in html
    assert html.count("border-bottom:1px solid #E4DCD0") == 2, (
        "another email's undated to-do must stay its own row")


# ---- the same-source layer must hold even with NO honoree keys ----
# (the defect's general statement: "even when some members carry no honoree")

SCHOOL_SRC = "school-fair-1"
SCHOOL_SUBJECT = "Picture Day logistics for Lower School"
SCHOOL_SENDER = "Maple Street School <office@maplestreet.org>"


def _school_row(text, kind, i, dated=True):
    if kind == "event":
        return {"title": text, "date": "2026-06-12" if dated else "",
                "child": "Jack", "event_id": f"se{i}", "id": f"se{i}",
                "gmail_id": SCHOOL_SRC,
                "source_subject_full": SCHOOL_SUBJECT,
                "source_sender": SCHOOL_SENDER}
    return {"task": text, "deadline": "2026-06-12" if dated else "",
            "child": "Jack", "_action_id": f"sa{i}", "gmail_id": SCHOOL_SRC,
            "source_subject_full": SCHOOL_SUBJECT,
            "source_sender": SCHOOL_SENDER, "urgency": "low"}


def test_keyless_pile_with_undated_members_folds_to_one_row():
    """No honoree anywhere: a venue-placeholder event + dated and UNDATED
    instructions from one email must still fold to one row."""
    events = [
        _school_row("Event at Maple Street School - Main Gym", "event", 0),
        _school_row("Picture Day for Lower School students", "event", 1),
    ]
    actions = [
        _school_row("Return the photo order form", "action", 2),
        _school_row("Wear the class color shirt", "action", 3, dated=False),
        _school_row("Send in payment for the photo package", "action", 4,
                    dated=False),
    ]
    html = _render(actions, events)
    assert html.count("border-bottom:1px solid #E4DCD0") == 1, (
        "one email, one thing, one row — undated members included")
    assert "Wear the class color shirt" in html
    assert "photo order form" in html
    assert "Main Gym" in html


def test_fold_parent_plus_same_source_leftovers_still_one_row():
    """Interplay: when the honoree fold already built a parent with
    sub-lines, leftover same-email rows must join IT, not scatter because
    the parent was exempt and the remainder under-threshold."""
    pre_folded_parent = dict(ROW_PARENT)
    pre_folded_parent["_sublines"] = [
        {"text": "RSVP for Benny's birthday party and plan drop-off",
         "action": dict(ROW_RSVP_FAMILY), "kind": "action"},
    ]
    leftovers_a = [dict(ROW_GEAR), dict(ROW_RSVP_JACK)]
    leftovers_e = [dict(ROW_VENUE)]
    html = _render(leftovers_a, [pre_folded_parent] + leftovers_e)
    assert html.count("border-bottom:1px solid #E4DCD0") == 1
    assert "Knicks gear" in html
    assert "plan drop-off" in html
