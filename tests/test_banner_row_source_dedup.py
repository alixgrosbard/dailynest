"""Defect 5 (2026-06-12 spot-check, allisonrothbart): a photo-permission
notice rendered TWICE at the top of the digest — once as the red-flag
schedule-change banner, once as a Today/Family row — both extracted from the
SAME email.

The existing cross-section dedup in _v2_bucket_items is date-keyed and only
looks at EVENTS, so it missed this pair (the banner-vs-action pairing, and
any pair where the banner carries no date). The new pass keys on the shared
source email id (gmail_id/source_email_id) + >= 0.7 token containment and
suppresses the ROW — the banner is the more prominent surface; the content
still ships in the same digest.
"""

import datetime

import pytz

from digest_sender import DigestSender

NY = pytz.timezone("America/New_York")

TODAY = "2026-06-12"
GMAIL_ID = "msg-photo-permission-1"

BANNER_TEXT = ("Photo permission notice: students will be photographed at "
               "the end of year celebration. Opt out by emailing the office.")
ROW_TEXT = "Photo permission notice for the end of year celebration"


def _sender():
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._v2_local_now_cache = NY.localize(datetime.datetime(2026, 6, 12, 7, 0))
    return s


def _parsed(action=None, event=None, banner_gmail=GMAIL_ID):
    return {
        "schedule_changes": [
            {"change": BANNER_TEXT, "date": TODAY, "child": "Family",
             "gmail_id": banner_gmail},
        ],
        "action_items": [action] if action else [],
        "events": [event] if event else [],
        "items_to_bring": [],
        "coming_up": [],
    }


def _bucket(s, parsed):
    return s._v2_bucket_items(parsed)


# ---- the observed shape: banner + same-email Today row --------------------------

def test_action_row_duplicating_banner_from_same_email_suppressed():
    s = _sender()
    action = {"task": ROW_TEXT, "deadline": TODAY, "child": "Family",
              "gmail_id": GMAIL_ID, "_action_id": "act-photo"}
    sc, actions, this_week, coming_up = _bucket(s, _parsed(action=action))
    assert len(sc) == 1, "banner must keep rendering"
    assert not any("photo permission" in (a.get("task") or "").lower()
                   for a in actions), "the duplicate row must be suppressed"


def test_event_row_duplicating_banner_from_same_email_suppressed():
    s = _sender()
    event = {"title": ROW_TEXT, "date": TODAY, "child": "Family",
             "gmail_id": GMAIL_ID}
    sc, actions, this_week, coming_up = _bucket(s, _parsed(event=event))
    assert len(sc) == 1
    titles = [(e.get("title") or "").lower() for e in this_week + coming_up]
    assert not any("photo permission" in t for t in titles)


def test_dateless_banner_still_covers_same_email_row():
    # The date-keyed pass skips dateless banners; the source-keyed pass
    # must not.
    s = _sender()
    parsed = _parsed(action={"task": ROW_TEXT, "deadline": TODAY,
                             "child": "Family", "gmail_id": GMAIL_ID,
                             "_action_id": "act-photo"})
    parsed["schedule_changes"][0]["date"] = ""
    sc, actions, _tw, _cu = _bucket(s, parsed)
    assert not any("photo permission" in (a.get("task") or "").lower()
                   for a in actions)


# ---- conservatism: different email / different content stay ---------------------

def test_row_from_a_different_email_is_kept():
    s = _sender()
    action = {"task": ROW_TEXT, "deadline": TODAY, "child": "Family",
              "gmail_id": "another-email", "_action_id": "act-photo"}
    sc, actions, _tw, _cu = _bucket(s, _parsed(action=action))
    assert any("photo permission" in (a.get("task") or "").lower()
               for a in actions), "different source email must be kept"


def test_unrelated_task_from_same_email_is_kept():
    s = _sender()
    action = {"task": "Sign the aquarium trip permission slip and pay online",
              "deadline": TODAY, "child": "Family",
              "gmail_id": GMAIL_ID, "_action_id": "act-other"}
    sc, actions, _tw, _cu = _bucket(s, _parsed(action=action))
    assert any("aquarium" in (a.get("task") or "").lower() for a in actions)


def test_suppressed_ids_recorded_as_intentional_drops():
    # The today_safety re-injection honors _v2_canonical_dropped_action_ids;
    # a suppressed today row must land there or it comes right back.
    s = _sender()
    action = {"task": ROW_TEXT, "deadline": TODAY, "child": "Family",
              "gmail_id": GMAIL_ID, "_action_id": "act-photo"}
    _bucket(s, _parsed(action=action))
    assert "act-photo" in getattr(s, "_v2_canonical_dropped_action_ids", set())
