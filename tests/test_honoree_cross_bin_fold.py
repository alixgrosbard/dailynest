"""Cross-bin honoree fold (2026-06-11): the founder's morning digest showed
Benny's party as FIVE separate Today rows even with the action-side logistics
fold live. Root cause verified in code:

  1. ``_v2_fold_logistics`` runs inside ``_v2_bucket_items`` on the ACTIONS bin
     only (digest_sender.py, `actions = self._v2_fold_logistics(actions)`).
     Logistics-shaped EVENT rows (written by the party-event synthesis 48bed2d
     and by stored pending_events) never pass through it, so the "Note:
     siblings...", "Have child wear Knicks gear..." rows rendered as loose
     EVENT rows with their own + Calendar buttons.
  2. The real party event carried the generic title "Event at The Dalton
     School - Physical Education Center" — the honoree only appears in its
     DESCRIPTION, which ``event_key`` (title-only) never saw.
  3. The two action rows ("Arrive...", "Decide whether...") were re-injected
     RAW from the durable action_items store by the TODAY SAFETY NET, which
     runs AFTER the action-side fold — so they bypassed it and rendered loose.

The fix is a render-time CROSS-BIN HONOREE FOLD in ``_v2_render_sorted_rows``:
same-day rows from BOTH bins bucket by honoree; a true party EVENT becomes the
parent; everything else nests as full-text sub-lines with their own signed
links. Display-only, recoverable, LOGISTICS_FOLD_DISABLED kill switch.
"""
import datetime
import os
import re
import uuid

import pytz
import pytest

from digest_sender import DigestSender


TODAY = "2026-06-11"
NY = pytz.timezone("America/New_York")

ROW_ARRIVE = "Arrive at Benny's birthday party promptly at 10:30am"
ROW_SIBLINGS = ("Note: siblings cannot be accommodated at the party due to "
                "class size constraints, do not bring siblings")
ROW_KNICKS = ("Have child wear Knicks gear to Benny's birthday party "
              "(special request from the birthday boy)")
ROW_PARTY_TITLE = "Event at The Dalton School - Physical Education Center"
ROW_PARTY_DESC = "This is Benny's 7th Birthday Party, running 10:30am-12pm."
ROW_DROPOFF = ("Decide whether to use drop-off option at Benny's birthday "
               "party (drop off is optional)")


def _sender(db=None, user_id=None):
    s = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    # Pin "now" to 7:00 AM local on the party day so 10:30am is in the future
    # and nothing is dropped by the elapsed-today filter.
    s._v2_local_now_cache = NY.localize(datetime.datetime(2026, 6, 11, 7, 0))
    return s


def _benny_events():
    return [
        {"title": ROW_SIBLINGS, "child": "Family", "date": TODAY,
         "gmail_id": "e1", "event_id": "ev2"},
        {"title": ROW_KNICKS, "child": "Family", "date": TODAY,
         "gmail_id": "e2", "event_id": "ev3"},
        {"title": ROW_PARTY_TITLE, "description": ROW_PARTY_DESC,
         "child": "Family", "date": f"{TODAY} 10:30", "gmail_id": "e1",
         "event_id": "ev4"},
    ]


def _benny_actions():
    return [
        {"task": ROW_ARRIVE, "child": "Jack", "deadline": TODAY,
         "gmail_id": "e1", "_action_id": "a1"},
        {"task": ROW_DROPOFF, "child": "Jack", "deadline": TODAY,
         "gmail_id": "e3", "_action_id": "a5"},
    ]


def _row_titles(html):
    """The kid-pill + title line of every rendered row, tags stripped."""
    out = []
    for m in re.findall(r'letter-spacing:-0\.1px;">(.*?)</div>', html):
        out.append(re.sub(r"<[^>]+>", "", m))
    return out


# ---------------------------------------------------------------------------
# THE REPRO — the five real rows from the founder's 2026-06-11 digest, driven
# through the REAL path: _v2_bucket_items -> today split -> section render
# (exactly what build does), with the actions arriving via the durable store +
# TODAY SAFETY NET like production.
# ---------------------------------------------------------------------------

@pytest.fixture
def benny_db(temp_db):
    uid = temp_db.create_user(f"founder-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Alix")
    temp_db.update_user(uid, timezone="America/New_York")
    # Raw INSERT (not add_action_item) so the write-time fuzzy dedup doesn't
    # collapse them — production carried both rows with distinct item_ids.
    with temp_db._connection() as conn:
        for aid, task, src in (("a1", ROW_ARRIVE, "e1"),
                               ("a5", ROW_DROPOFF, "e3")):
            conn.execute(
                "INSERT INTO action_items (item_id, user_id, task, deadline,"
                " child_name, source_email_id, urgency, done)"
                " VALUES (?, ?, ?, ?, 'Jack', ?, 'low', 0)",
                (aid, uid, task, TODAY, src))
        conn.commit()
    return temp_db, uid


def _render_today(db, uid, parsed_data):
    s = _sender(db, uid)
    _sc, actions, this_week, _cu = s._v2_bucket_items(parsed_data)
    today_actions = [a for a in actions
                     if (a.get("deadline") or "")[:10] == TODAY]
    today_events = [e for e in this_week
                    if (e.get("date") or "")[:10] == TODAY]
    s._v2_active_section_label = "today"
    html = s._v2_render_sorted_rows(today_actions, today_events)
    s._v2_active_section_label = None
    return html


def test_benny_five_row_repro_folds_to_one_parent_row(benny_db):
    db, uid = benny_db
    html = _render_today(db, uid, {"events": _benny_events()})
    rows = _row_titles(html)

    # Exactly ONE top-level row...
    assert len(rows) == 1, f"expected ONE parent row, got {len(rows)}: {rows}"
    # ...whose title was PROMOTED from the description, not the generic
    # "Event at <location>" shape.
    assert "Benny" in rows[0] and "7th Birthday Party" in rows[0]
    assert "Event at The Dalton School" not in rows[0]
    # Location + time moved into the subtitle.
    assert "The Dalton School - Physical Education Center" in html
    assert "10:30am-12pm" in html
    # Kid pill: Jack is the only non-Family kid in the bucket.
    assert rows[0].startswith("Jack")

    # All four logistics survive as full-text sub-lines — nothing dropped.
    assert "Arrive at Benny" in html and "promptly at 10:30am" in html
    assert "siblings cannot be accommodated" in html
    assert "Knicks gear" in html
    assert "drop off is optional" in html

    # Parent row keeps + Calendar; sub-lines keep their own signed links.
    assert "+ Calendar" in html
    assert html.count(">Dismiss</a>") >= 4   # parent + sub-lines
    assert "/track?" in html                 # signed/tracked links present

    # No em-dashes ever reach the customer.
    assert "—" not in html and "&mdash;" not in html


def test_benny_sub_lines_keep_signed_edit_and_dismiss_links(benny_db):
    db, uid = benny_db
    html = _render_today(db, uid, {"events": _benny_events()})
    # The action members' ids and the event members' ids all appear in
    # signed links (Edit/Dismiss go through signed_track_url with the id).
    for member_id in ("a1", "a5", "ev2", "ev3"):
        assert member_id in html, f"no signed link for folded member {member_id}"


# ---------------------------------------------------------------------------
# Guards — the Gabe/Celina lesson.
# ---------------------------------------------------------------------------

def test_two_honorees_same_day_never_merge():
    s = _sender()
    events = [
        {"title": "Event at Chelsea Piers", "child": "Family",
         "description": "This is Gabe's 6th Birthday Party, running 1pm-3pm.",
         "date": f"{TODAY} 13:00", "gmail_id": "g1", "event_id": "evg"},
        {"title": "Event at the Bronx Zoo", "child": "Family",
         "description": "Celina's Birthday Party, 2pm-4pm.",
         "date": f"{TODAY} 14:00", "gmail_id": "c1", "event_id": "evc"},
    ]
    actions = [
        {"task": "Bring a gift to Gabe's birthday party", "child": "Jack",
         "deadline": TODAY, "gmail_id": "g1", "_action_id": "ag"},
        {"task": "RSVP for Celina's birthday party", "child": "Lucie",
         "deadline": TODAY, "gmail_id": "c1", "_action_id": "ac"},
    ]
    out_actions, out_events = s._v2_fold_honoree_cross_bin(actions, events)
    # Two parents survive — one per honoree — and each absorbed ONLY its own
    # logistic.
    assert len(out_events) == 2
    assert out_actions == []
    by_title = {e["title"]: e for e in out_events}
    gabe = next(e for e in out_events if "Gabe" in e["title"])
    celina = next(e for e in out_events if "Celina" in e["title"])
    gabe_sub = " | ".join(x["text"] for x in gabe["_sublines"])
    celina_sub = " | ".join(x["text"] for x in celina["_sublines"])
    assert "gift" in gabe_sub.lower() and "celina" not in gabe_sub.lower()
    assert "rsvp" in celina_sub.lower() and "gabe" not in celina_sub.lower()


def test_no_party_event_in_bucket_means_no_cross_bin_fold():
    s = _sender()
    # Logistics-shaped rows only — no true party event. The cross-bin fold
    # must leave both bins untouched (the action-side bucket fold owns this).
    events = [{"title": ROW_KNICKS, "child": "Family", "date": TODAY,
               "gmail_id": "e2", "event_id": "ev3"}]
    actions = [{"task": ROW_DROPOFF, "child": "Jack", "deadline": TODAY,
                "gmail_id": "e3", "_action_id": "a5"}]
    out_actions, out_events = s._v2_fold_honoree_cross_bin(
        list(actions), list(events))
    assert out_actions == actions
    assert out_events == events


def test_cross_day_rows_never_fold():
    s = _sender()
    events = [
        {"title": ROW_PARTY_TITLE, "description": ROW_PARTY_DESC,
         "child": "Family", "date": f"{TODAY} 10:30", "gmail_id": "e1",
         "event_id": "ev4"},
        # Same honoree, DIFFERENT day -> must stay loose.
        {"title": ROW_KNICKS, "child": "Family", "date": "2026-06-12",
         "gmail_id": "e2", "event_id": "ev3"},
    ]
    actions = [{"task": ROW_DROPOFF, "child": "Jack",
                "deadline": "2026-06-13", "gmail_id": "e3",
                "_action_id": "a5"}]
    out_actions, out_events = s._v2_fold_honoree_cross_bin(actions, events)
    assert len(out_events) == 2
    assert len(out_actions) == 1
    parent = next(e for e in out_events if e.get("event_id") == "ev4")
    assert not parent.get("_sublines")


def test_keyless_logistic_from_other_email_not_absorbed():
    s = _sender()
    events = _benny_events()
    events[0]["gmail_id"] = "unrelated-email"     # the keyless siblings note
    actions = _benny_actions()
    out_actions, out_events = s._v2_fold_honoree_cross_bin(actions, events)
    titles = [e["title"] for e in out_events]
    assert any("siblings cannot be accommodated" in t for t in titles), (
        "keyless row from a different email must stay loose")


def test_kill_switch_disables_the_fold(monkeypatch):
    monkeypatch.setenv("LOGISTICS_FOLD_DISABLED", "1")
    s = _sender()
    actions, events = _benny_actions(), _benny_events()
    out_actions, out_events = s._v2_fold_honoree_cross_bin(
        list(actions), list(events))
    assert out_actions == actions
    assert out_events == events


def test_already_folded_action_rep_expands_into_sublines():
    """A bucket-time action-fold rep (synthetic headline + _sublines) absorbs
    member-by-member: each ORIGINAL full text becomes its own sub-line."""
    s = _sender()
    a1 = {"task": ROW_ARRIVE, "child": "Jack", "deadline": TODAY,
          "gmail_id": "e1", "_action_id": "a1"}
    a5 = {"task": ROW_DROPOFF, "child": "Jack", "deadline": TODAY,
          "gmail_id": "e3", "_action_id": "a5"}
    folded = s._v2_fold_logistics([a1, a5])
    assert len(folded) == 1 and folded[0].get("_sublines")
    out_actions, out_events = s._v2_fold_honoree_cross_bin(
        folded, _benny_events())
    assert out_actions == []
    parent = next(e for e in out_events if "Benny" in (e.get("title") or ""))
    texts = " | ".join(x["text"] for x in parent["_sublines"])
    assert "promptly at 10:30am" in texts
    assert "drop off is optional" in texts
    # The synthetic "Benny's birthday party" headline itself is NOT a sub-line.
    assert not any(x["text"].strip().lower() == "benny's birthday party"
                   for x in parent["_sublines"])


def test_rendered_output_has_no_em_dashes(benny_db):
    db, uid = benny_db
    events = _benny_events()
    # Feed an em-dash through a member text — render must soften it.
    events[0]["title"] = events[0]["title"].replace(
        "constraints,", "constraints —")
    html = _render_today(db, uid, {"events": events})
    assert "—" not in html and "&mdash;" not in html
