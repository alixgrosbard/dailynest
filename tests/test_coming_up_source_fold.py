"""Defect 3 (2026-06-11 founder test send): the same-source fold didn't cover
the Coming Up (Looking Ahead) section — the ECFS TRP tuition-insurance email
rendered SIX rows on Mon Jun 15:

  manual payment / take-no-action / review brochure / watch video /
  review statement / mail a check

This is the one-thing shape (one decision — the TRP election; every row an
instruction about it) and must COLLAPSE to one row in Coming Up, exactly as
it would in Today/This Week.

Also pinned: coming-up rows that arrive in the durable-store shape
(`start_time`, no `date`) still bucket and fold — the fold's bucket key and
the render sort key read both fields.
"""
import datetime
import os
import sys

import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender
from logistics_grouping import classify_same_source_bucket

NY = pytz.timezone("America/New_York")
# Thursday Jun 11 anchor -> end of week Sunday Jun 14 -> Jun 15 is Coming Up.
ANCHOR = NY.localize(datetime.datetime(2026, 6, 11, 7, 0))
TRP_DAY = "2026-06-15"

TRP_SUBJECT = "Tuition Refund Plan (TRP) enrollment - action required by June 15"
TRP_SENDER = "ECFS Business Office <businessoffice@ecfs.org>"

TRP_TASKS = [
    "Submit a manual payment for the Tuition Refund Plan if you do not "
    "authorize the charge",
    "Take no action if you wish to keep the Tuition Refund Plan coverage",
    "Review the Tuition Refund Plan brochure",
    "Watch the Tuition Refund Plan video",
    "Review your tuition insurance statement",
    "Mail a check to the business office if paying by mail",
]


def _sender():
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._v2_local_now_cache = ANCHOR
    return s


def _trp_actions():
    return [
        {"task": t, "deadline": TRP_DAY, "child": "Jack", "urgency": "low",
         "gmail_id": "trp-1", "_action_id": f"trp-a{i}",
         "source_subject_full": TRP_SUBJECT, "source_subject": TRP_SUBJECT,
         "source_sender": TRP_SENDER}
        for i, t in enumerate(TRP_TASKS)
    ]


# ---- the shared classifier: this shape is ONE THING ----

def test_trp_bucket_is_one_thing():
    cls = classify_same_source_bucket(
        [{"text": t, "clock": "", "kind": "action"} for t in TRP_TASKS])
    assert cls["one_thing"] is True, (
        "six instructions about one TRP decision must classify one-thing, "
        f"got anchors={cls.get('anchors')}")


# ---- render: Coming Up collapses the pile to ONE row ----

def test_trp_six_rows_collapse_in_coming_up_render():
    s = _sender()
    html = s._v2_render_sorted_rows(_trp_actions(), [])
    assert html.count("data-dn-fold") == 1, "expected ONE collapsed parent"
    # the parent leads with the email's one thing (cleaned subject)
    assert "Tuition Refund Plan" in html
    # every member's full text survives as a sub-line
    assert "Take no action if you wish" in html
    assert "Mail a check to the business office" in html
    assert "Watch the Tuition Refund Plan video" in html
    # no member renders as its own full row (full rows carry the date eyebrow)
    assert html.count("border-bottom:1px solid #E4DCD0") == 1


def test_trp_collapses_via_full_digest_render():
    s = _sender()
    parsed = {"summary": "", "events": [], "action_items": _trp_actions(),
              "schedule_changes": [], "items_to_bring": [], "coming_up": []}
    html = s._generate_html_v2(parsed, email_count=1)
    assert html.count("data-dn-fold") == 1
    assert "Take no action if you wish" in html
    # collapsed (one full row), not merely banner-grouped (six full rows)
    assert html.count("border-bottom:1px solid #E4DCD0") == 1


# ---- store-shaped events (start_time, no date) still bucket + fold ----

def test_store_shape_events_fold_by_start_time():
    s = _sender()
    events = [
        {"title": f"Tuition Refund Plan: step {i}",
         "start_time": f"{TRP_DAY} 09:00", "child": "Jack",
         "source_email_id": "trp-1", "event_id": f"trp-e{i}",
         "source_subject": TRP_SUBJECT, "source_sender": TRP_SENDER}
        for i in range(4)
    ]
    html = s._v2_render_sorted_rows([], events)
    assert html.count("data-dn-fold") == 1, (
        "store-shaped rows (start_time only) must still bucket by day")


def test_store_shape_events_sort_by_start_time():
    s = _sender()
    early = {"title": "Early thing", "start_time": "2026-06-16 08:00",
             "child": "Jack"}
    late = {"title": "Late thing", "start_time": "2026-06-20 08:00",
            "child": "Jack"}
    html = s._v2_render_sorted_rows([], [late, early])
    assert html.index("Early thing") < html.index("Late thing")


# ---- distinct piles still group (never collapse) — unchanged semantics ----

def test_distinct_events_in_coming_up_still_banner_group():
    s = _sender()
    titles = ["Bake sale table opens at the gym entrance",
              "Dunk tank fundraiser behind the cafeteria",
              "Silent auction closes in the library",
              "Petting zoo visit on the lower field"]
    events = [
        {"title": t, "date": TRP_DAY, "child": "Jack", "gmail_id": "fair-9",
         "event_id": f"f{i}", "source_subject_full": "Spring Fair details",
         "source_sender": "Maple Street PTA <pta@maplestreetpta.org>"}
        for i, t in enumerate(titles)
    ]
    html = s._v2_render_sorted_rows([], events)
    assert "From Maple Street PTA" in html
    for t in titles:
        assert t in html
    # grouped, not collapsed: every member keeps a full row
    assert html.count("border-bottom:1px solid #E4DCD0") == 4
