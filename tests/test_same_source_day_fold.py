"""GENERAL same-source same-day fold (2026-06-12) — the founder-mandated
step-back after the safety gate's `unfolded_source` MAJOR check flagged 5+
customer digests carrying 6-16 same-day rows exploded from ONE source email
(nehaleelaruch 6, rachel.senio 6, anne.s.bruder 16, samanthasrappaport 13).

The existing folds (honoree party, camp first-day prep) each cover one shape.
This is the general rule that replaces the whack-a-mole: ONE email that
yields a pile (>= 4) of same-day rows renders as ONE parent row whose title
comes from the source email subject (cleaned), with every member as a
full-text sub-line carrying its own signed affordances.

Contract under test:
  * runs AFTER the honoree + camp folds (they take precedence; rows already
    folded/parented are exempt);
  * buckets by source email id (gmail_id/source_email_id), falling back to
    exact source_subject+sender when ids are missing; never across sources;
  * same-day strictly; threshold 4;
  * folding is presentation only — every member's text survives;
  * distinctive_conflict does NOT block within a bucket (one email = one
    context), EXCEPT >= 2 distinct party honorees: those rows stay loose;
  * kid pill: the single non-Family kid when exactly one, else Family;
  * LOGISTICS_FOLD_DISABLED kill switch; fail-open;
  * the rendered parent carries the data-dn-fold marker the safety gate's
    `unfolded_source` check recognizes — the gate passes on the same render.
"""
import datetime
import re
import uuid

import pytz
import pytest

import digest_safety_gate as gate
from digest_sender import (
    DigestSender,
    _clean_fold_subject,
    _fold_subject_is_generic,
    fold_source_marker,
)


NOW_DAY = "2026-06-11"               # Thursday
FOLD_DAY = "2026-06-12"              # Friday — inside "this week"
NY = pytz.timezone("America/New_York")

FAIR_SUBJECT = "Spring Fair Volunteer & Schedule Details"
FAIR_SENDER = "Maple Street PTA <pta@maplestreetpta.org>"

FAIR_EVENT_TITLES = [
    "Bake sale table opens at the gym entrance",
    "Dunk tank fundraiser behind the cafeteria",
    "Face painting booth in the art room",
    "Silent auction closes in the library",
    "Raffle drawing on the main stage",
    "Used book swap in the front courtyard",
    "Petting zoo visit on the lower field",
    "Food trucks parked along the service drive",
    "Closing sing-along near the flagpole",
]
FAIR_EVENT_DESC = "Sensory-friendly hour from 9 to 10 in the art room"

FAIR_ACTION_TASKS = [
    "Sign up to run the ticket booth for one shift",
    "Send in two dozen nut-free cookies",
    "Return the volunteer waiver form",
    "Drop off raffle prizes at the front office",
]


def _sender(db=None, user_id=None):
    s = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    s._v2_local_now_cache = NY.localize(datetime.datetime(2026, 6, 11, 7, 0))
    return s


def _fair_events():
    out = []
    for i, title in enumerate(FAIR_EVENT_TITLES):
        ev = {"title": title, "child": "Jack", "date": FOLD_DAY,
              "gmail_id": "fair-1", "event_id": f"fev{i}", "id": f"fev{i}",
              "source_subject_full": FAIR_SUBJECT,
              "source_sender": FAIR_SENDER}
        if i == 2:
            ev["description"] = FAIR_EVENT_DESC
        out.append(ev)
    return out


def _fair_actions():
    return [
        {"task": task, "child": "Jack", "deadline": FOLD_DAY,
         "gmail_id": "fair-1", "_action_id": f"fa{i}",
         "source_subject_full": FAIR_SUBJECT, "source_sender": FAIR_SENDER}
        for i, task in enumerate(FAIR_ACTION_TASKS)
    ]


def _row_titles(html):
    """The kid-pill + title line of every rendered row, tags stripped."""
    out = []
    for m in re.findall(r'letter-spacing:-0\.1px;">(.*?)</div>', html):
        out.append(re.sub(r"<[^>]+>", "", m))
    return out


@pytest.fixture
def fair_db(temp_db):
    uid = temp_db.create_user(f"parent-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Sam")
    temp_db.update_user(uid, timezone="America/New_York")
    return temp_db, uid


# ---------------------------------------------------------------------------
# THE INTEGRATION REPRO — 13 same-day rows from ONE email, driven through the
# REAL path (_v2_bucket_items -> _v2_render_sorted_rows), then the safety
# gate's unfolded_source check on the same render.
# ---------------------------------------------------------------------------

def _render_fold_day(db, uid, parsed_data):
    s = _sender(db, uid)
    _sc, actions, this_week, _cu = s._v2_bucket_items(parsed_data)
    day_actions = [a for a in actions
                   if (a.get("deadline") or "")[:10] == FOLD_DAY]
    day_events = [e for e in this_week
                  if (e.get("date") or "")[:10] == FOLD_DAY]
    return s._v2_render_sorted_rows(day_actions, day_events)


def test_thirteen_rows_one_email_render_as_one_row(fair_db):
    db, uid = fair_db
    parsed = {"events": _fair_events(), "action_items": _fair_actions()}
    html = _render_fold_day(db, uid, parsed)
    rows = _row_titles(html)
    assert len(rows) == 1, f"expected ONE parent row, got {len(rows)}: {rows}"
    # Title from the (non-generic) source email subject.
    assert "Spring Fair Volunteer" in rows[0]


def test_thirteen_rows_every_text_survives_the_fold(fair_db):
    db, uid = fair_db
    parsed = {"events": _fair_events(), "action_items": _fair_actions()}
    html = _render_fold_day(db, uid, parsed)
    for text in FAIR_EVENT_TITLES + FAIR_ACTION_TASKS:
        probe = text.split(" for ")[0]   # signed-url params may carry 'for'
        assert probe in html, f"folded member text lost: {text!r}"
    # The one member description survives too.
    assert "Sensory-friendly hour" in html


def test_thirteen_rows_gate_unfolded_source_passes_on_same_render(fair_db):
    db, uid = fair_db
    parsed = {"events": _fair_events(), "action_items": _fair_actions()}
    html = _render_fold_day(db, uid, parsed)
    findings = gate.check_unfolded_source(html, parsed)
    assert findings == [], (
        f"gate must see the fold on the rendered HTML: {findings}")


def test_unfolded_render_still_fires_the_gate_check(fair_db, monkeypatch):
    monkeypatch.setenv("LOGISTICS_FOLD_DISABLED", "1")
    db, uid = fair_db
    parsed = {"events": _fair_events(), "action_items": _fair_actions()}
    html = _render_fold_day(db, uid, parsed)
    findings = gate.check_unfolded_source(html, parsed)
    assert [f.check_id for f in findings] == ["unfolded_source"]


def test_fold_marker_matches_gate_mirror():
    """digest_sender.fold_source_marker and the gate's import-free mirror
    must never drift — the marker is the contract between them."""
    assert fold_source_marker("fair-1", FOLD_DAY) == \
        gate._fold_marker("fair-1", FOLD_DAY)
    assert fold_source_marker("fair-1", f"{FOLD_DAY} 10:30") == \
        gate._fold_marker("fair-1", FOLD_DAY)


def test_folded_sublines_keep_signed_affordances(fair_db):
    db, uid = fair_db
    parsed = {"events": _fair_events(), "action_items": _fair_actions()}
    html = _render_fold_day(db, uid, parsed)
    # Every member id appears in a signed link (Edit/Dismiss/+ Cal go
    # through the signers with the member's own id).
    for member_id in (["fa0", "fa1", "fa2", "fa3"]
                      + [f"fev{i}" for i in range(9)]):
        assert member_id in html, f"no signed link for member {member_id}"


def test_no_em_dashes_reach_the_customer(fair_db):
    db, uid = fair_db
    events = _fair_events()
    events[0]["title"] = events[0]["title"].replace("opens", "opens —")
    parsed = {"events": events, "action_items": _fair_actions()}
    html = _render_fold_day(db, uid, parsed)
    assert "—" not in html and "&mdash;" not in html


# ---------------------------------------------------------------------------
# Unit behavior of the fold pass itself.
# ---------------------------------------------------------------------------

def _mk_events(n, gmail_id="g1", date=FOLD_DAY, child="Jack", **extra):
    return [dict({"title": f"Distinct fair station number {i} entirely",
                  "child": child, "date": date, "gmail_id": gmail_id,
                  "event_id": f"e{gmail_id}{i}"}, **extra)
            for i in range(n)]


def _mk_actions(n, gmail_id="g1", deadline=FOLD_DAY, child="Jack", **extra):
    return [dict({"task": f"Handle station chore number {i} entirely",
                  "child": child, "deadline": deadline, "gmail_id": gmail_id,
                  "_action_id": f"a{gmail_id}{i}"}, **extra)
            for i in range(n)]


def test_three_rows_do_not_fold():
    s = _sender()
    actions, events = s._v2_fold_same_source_day([], _mk_events(3))
    assert len(events) == 3
    assert not any(e.get("_sublines") for e in events)


def test_four_rows_fold_to_one_parent():
    s = _sender()
    actions, events = s._v2_fold_same_source_day([], _mk_events(4))
    assert len(events) == 1
    parent = events[0]
    assert len(parent.get("_sublines") or []) == 4
    # The parent is synthetic — it must not carry a member's identity.
    assert not parent.get("event_id") and not parent.get("id")


def test_mixed_bins_fold_under_an_event_anchor():
    s = _sender()
    actions, events = s._v2_fold_same_source_day(_mk_actions(2), _mk_events(2))
    assert actions == []
    assert len(events) == 1
    texts = " | ".join(x["text"] for x in events[0]["_sublines"])
    assert "chore number 0" in texts and "station number 1" in texts


def test_action_only_bucket_folds_in_the_actions_bin():
    s = _sender()
    actions, events = s._v2_fold_same_source_day(_mk_actions(5), [])
    assert events == []
    assert len(actions) == 1
    assert len(actions[0]["_sublines"]) == 5
    assert (actions[0].get("deadline") or "")[:10] == FOLD_DAY


def test_never_folds_across_source_emails():
    s = _sender()
    events = _mk_events(3, gmail_id="g1") + _mk_events(3, gmail_id="g2")
    actions, out = s._v2_fold_same_source_day([], events)
    assert len(out) == 6
    assert not any(e.get("_sublines") for e in out)


def test_never_folds_across_days():
    s = _sender()
    events = _mk_events(3) + _mk_events(3, date="2026-06-13")
    # Re-distinguish ids so they're 6 distinct rows on 2 days, one email.
    for i, e in enumerate(events):
        e["event_id"] = f"x{i}"
    actions, out = s._v2_fold_same_source_day([], events)
    assert len(out) == 6


def test_source_email_id_fallback_buckets_like_gmail_id():
    s = _sender()
    events = _mk_events(4)
    for e in events:
        e["source_email_id"] = e.pop("gmail_id")
    actions, out = s._v2_fold_same_source_day([], events)
    assert len(out) == 1


def test_subject_plus_sender_fallback_when_ids_missing():
    s = _sender()
    events = _mk_events(4)
    for e in events:
        e.pop("gmail_id")
        e["source_subject_full"] = FAIR_SUBJECT
        e["source_sender"] = FAIR_SENDER
    actions, out = s._v2_fold_same_source_day([], events)
    assert len(out) == 1
    assert "Spring Fair Volunteer" in out[0]["title"]


def test_rows_with_no_source_identity_never_fold():
    s = _sender()
    events = _mk_events(4)
    for e in events:
        e.pop("gmail_id")
    actions, out = s._v2_fold_same_source_day([], events)
    assert len(out) == 4


def test_already_folded_parent_is_exempt_and_not_absorbed():
    s = _sender()
    rep = {"title": "First day of camp at Camp Ramapo", "child": "Jack",
           "date": FOLD_DAY, "gmail_id": "g1", "event_id": "rep",
           "_sublines": [{"text": "Pack 2 towels", "action": None,
                          "kind": "action"}]}
    events = [rep] + _mk_events(4)
    actions, out = s._v2_fold_same_source_day([], events)
    titles = [e.get("title") for e in out]
    assert "First day of camp at Camp Ramapo" in titles
    assert len(out) == 2          # the untouched rep + ONE new fold parent
    assert out[1 - titles.index("First day of camp at Camp Ramapo")] \
        .get("_sublines")
    # The rep's own sub-lines are untouched (not merged into the new fold).
    assert len(rep["_sublines"]) == 1


def test_two_distinct_honorees_stay_loose_rest_folds():
    s = _sender()
    events = _mk_events(4)
    events += [
        {"title": "Pick up cake for Mia's birthday party", "child": "Jack",
         "date": FOLD_DAY, "gmail_id": "g1", "event_id": "hm"},
        {"title": "RSVP for Noah's birthday party", "child": "Jack",
         "date": FOLD_DAY, "gmail_id": "g1", "event_id": "hn"},
    ]
    actions, out = s._v2_fold_same_source_day([], events)
    titles = [e.get("title") or "" for e in out]
    assert any("Mia" in t for t in titles), "Mia row must stay loose"
    assert any("Noah" in t for t in titles), "Noah row must stay loose"
    assert len(out) == 3          # Mia + Noah + one fold parent
    parent = next(e for e in out if e.get("_sublines"))
    sub = " | ".join(x["text"] for x in parent["_sublines"])
    assert "Mia" not in sub and "Noah" not in sub


def test_single_honoree_bucket_folds_together():
    """One email = one context: a single honoree's rows fold WITH the rest;
    distinctive_conflict (different numbers etc.) never blocks in-bucket."""
    s = _sender()
    events = [
        {"title": "Mia's 6th birthday party starts at 2pm", "child": "Jack",
         "date": FOLD_DAY, "gmail_id": "g1", "event_id": "h1"},
        {"title": "Pick up the cake order number 78", "child": "Jack",
         "date": FOLD_DAY, "gmail_id": "g1", "event_id": "h2"},
        {"title": "Park at lot 3 across the street", "child": "Jack",
         "date": FOLD_DAY, "gmail_id": "g1", "event_id": "h3"},
        {"title": "Goody bags handed out at the door", "child": "Jack",
         "date": FOLD_DAY, "gmail_id": "g1", "event_id": "h4"},
    ]
    actions, out = s._v2_fold_same_source_day([], events)
    assert len(out) == 1
    assert len(out[0]["_sublines"]) == 4


def test_kid_pill_single_kid_else_family():
    s = _sender()
    _a, out = s._v2_fold_same_source_day([], _mk_events(4, child="Lucie"))
    assert out[0]["child"] == "Lucie"
    events = _mk_events(2, child="Lucie") + _mk_events(2, child="Jack")
    for i, e in enumerate(events):
        e["event_id"] = f"k{i}"
    _a, out = s._v2_fold_same_source_day([], events)
    assert out[0]["child"] == "Family"


def test_kill_switch_disables_the_fold(monkeypatch):
    monkeypatch.setenv("LOGISTICS_FOLD_DISABLED", "1")
    s = _sender()
    events = _mk_events(6)
    actions, out = s._v2_fold_same_source_day([], list(events))
    assert out == events


def test_parent_carries_fold_marker():
    s = _sender()
    _a, out = s._v2_fold_same_source_day([], _mk_events(4))
    assert out[0].get("_fold_markers") == [fold_source_marker("g1", FOLD_DAY)]


# ---------------------------------------------------------------------------
# Title construction.
# ---------------------------------------------------------------------------

def test_title_from_subject_cleaned():
    s = _sender()
    events = _mk_events(
        4, source_subject_full="Fwd: Spring Fair Details \U0001F389 — read",
        source_sender=FAIR_SENDER)
    _a, out = s._v2_fold_same_source_day([], events)
    assert out[0]["title"] == "Spring Fair Details, read"


def test_generic_subject_gets_org_prefix():
    s = _sender()
    events = _mk_events(4, source_subject_full="Weekly Update",
                        source_sender=FAIR_SENDER)
    _a, out = s._v2_fold_same_source_day([], events)
    assert out[0]["title"] == "Maple Street PTA: Weekly Update"


def test_no_subject_falls_back_to_org_count_date():
    s = _sender()
    events = _mk_events(4, source_sender=FAIR_SENDER)
    _a, out = s._v2_fold_same_source_day([], events)
    assert out[0]["title"] == "Maple Street PTA: 4 items for Jun 12"


def test_no_subject_no_org_falls_back_to_count_date():
    s = _sender()
    _a, out = s._v2_fold_same_source_day([], _mk_events(4))
    assert out[0]["title"] == "4 items for Jun 12"


# ---------------------------------------------------------------------------
# Subject-cleaning helpers.
# ---------------------------------------------------------------------------

def test_clean_fold_subject_entities_and_emoji():
    assert _clean_fold_subject("Spring Fair &amp; Field Day \U0001F31E") == \
        "Spring Fair & Field Day"


def test_clean_fold_subject_strips_reply_prefixes():
    assert _clean_fold_subject("Re: Fwd: Spring Fair") == "Spring Fair"


def test_clean_fold_subject_softens_dashes():
    out = _clean_fold_subject("Fair news — what to bring")
    assert "—" not in out and "what to bring" in out


def test_clean_fold_subject_word_boundary_truncation():
    long = ("Everything families need to know about the all-school "
            "spring carnival happening on the main field this Saturday")
    out = _clean_fold_subject(long)
    assert len(out) <= 73
    assert out.endswith("...")
    body = out[:-3]
    assert long.startswith(body)        # cut at a word boundary, no mid-word
    assert not body.endswith(" ")


def test_generic_subject_detector():
    assert _fold_subject_is_generic("Weekly Update")
    assert _fold_subject_is_generic("Reminder")
    assert _fold_subject_is_generic("This Week's News")
    assert _fold_subject_is_generic("")
    assert not _fold_subject_is_generic("Spring Fair Volunteer Details")
    assert not _fold_subject_is_generic("Camp Ramapo Newsletter")
