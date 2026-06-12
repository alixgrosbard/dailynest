"""Stacked-affordances fix (2026-06-12 rebuild, task 4 — founder screenshot,
camp fold).

Observed: the fold's LAST sub-line rendered "+ Cal · Edit · Dismiss"
immediately followed by the parent's "+ Calendar · Edit · Dismiss · Who's
got it?" — reads as doubled buttons.

Contract:
  * sub-lines carry ONLY a compact "Edit · Dismiss" (10px, muted) — the
    per-sub-line "+ Cal" is dropped; the parent's "+ Calendar" covers the
    thing;
  * a 1px hairline divider (--line #E4DCD0) renders between the last
    sub-line and the parent affordance row;
  * the rendered fold has exactly ONE parent affordance row.
"""
import datetime
import os
import sys

import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender

NY = pytz.timezone("America/New_York")
ANCHOR = NY.localize(datetime.datetime(2026, 6, 11, 7, 0))

SRC = "benny-fold-1"
SUBJECT = "You're invited to Benny's 7th Birthday Party!"
SENDER = "Paperless Post <invitations@paperlesspost.com>"


def _sender():
    s = DigestSender(None, "https://dailynest.io", None, user_id="u-fold")
    s._v2_local_now_cache = ANCHOR
    return s


def _party_rows():
    """The proven one-thing fold shape (Benny, defect 4): a promoted parent,
    a venue-placeholder EVENT (its sub-line gets event affordances — the
    '+ Cal' stack in the founder screenshot), and instruction to-dos."""
    events = [
        {"title": "Benny's 7th Birthday Party at The Dalton PE Center",
         "date": "2026-06-11 10:30", "child": "Jack",
         "event_id": "ev-parent", "id": "ev-parent", "gmail_id": SRC,
         "description": "Join us to celebrate Benny's 7th birthday from "
                        "10:30am-12pm at The Dalton School PE Center.",
         "source_subject_full": SUBJECT, "source_subject": SUBJECT,
         "source_sender": SENDER},
        {"title": "Event at The Dalton School - PE Center, 200 E 87th St",
         "date": "2026-06-11 10:30", "child": "Family",
         "event_id": "ev-venue", "id": "ev-venue", "gmail_id": SRC,
         "source_subject_full": SUBJECT, "source_subject": SUBJECT,
         "source_sender": SENDER},
    ]
    actions = [
        {"task": "Make sure the Knicks gear is ready for Benny's party",
         "deadline": "", "child": "Jack", "_action_id": "a-gear",
         "gmail_id": SRC, "source_subject_full": SUBJECT,
         "source_subject": SUBJECT, "source_sender": SENDER,
         "urgency": "low"},
        {"task": "RSVP for Benny's birthday party and plan drop-off",
         "deadline": "", "child": "Family", "_action_id": "a-rsvp",
         "gmail_id": SRC, "source_subject_full": SUBJECT,
         "source_subject": SUBJECT, "source_sender": SENDER,
         "urgency": "low"},
    ]
    return actions, events


def _render_fold():
    actions, events = _party_rows()
    return _sender()._v2_render_sorted_rows(actions, events)


def test_fold_renders_one_row():
    html = _render_fold()
    assert html.count("border-bottom:1px solid #E4DCD0") == 1


def test_sublines_carry_no_plus_cal():
    html = _render_fold()
    assert "+ Cal<" not in html, "per-sub-line + Cal must be dropped"


def test_exactly_one_parent_affordance_row():
    html = _render_fold()
    # The parent affordance row is the single margin-top:10px container; the
    # parent's + Calendar appears exactly once in the whole fold.
    assert html.count('<div style="margin-top:10px;">') == 1
    assert html.count("+ Calendar</a>") == 1


def test_hairline_divider_between_sublines_and_parent_affordances():
    html = _render_fold()
    assert "height:1px" in html and "#E4DCD0" in html
    # The divider sits AFTER the last sub-line and BEFORE the parent
    # affordance row.
    div_idx = html.find("height:1px")
    aff_idx = html.find('<div style="margin-top:10px;">')
    sub_idx = html.rfind("&middot;&nbsp;")
    assert sub_idx < div_idx < aff_idx


def test_event_subline_affordances_have_no_cal_link():
    s = _sender()
    member = {"id": "ev-bus", "title": "Bus pickup", "date": "2026-06-12"}
    out = s._v2_event_subline_affordances(member)
    assert "+ Cal" not in out
