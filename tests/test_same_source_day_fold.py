"""GENERAL same-source same-day fold (2026-06-12) + the founder's correction
(2026-06-12 late): "what if it's a school email with 10 different events?"

ONE source email that yields a pile (>= 4) of same-day rows is handled by a
one-thing test (logistics_grouping.classify_same_source_bucket):

  * ONE-THING cluster (at most ONE anchor row; the rest restatement/
    logistics-shaped) -> collapse to ONE parent row titled from the cleaned
    source subject, every member a full-text sub-line with its own signed
    affordances. (The Benny / camp-prep shape, generalized.)
  * DISTINCT-EVENTS pile (members carrying their own distinctive tokens /
    own clock times) -> GROUP, don't collapse: one muted source banner
    ("From {Org}: {cleaned subject}") above EVERY member as its own FULL
    row with all affordances. Nothing demoted to sub-lines.
  * MIXED -> logistics members that match a specific event attach to it as
    sub-lines; the remaining distinct rows render under the banner.

Contract under test:
  * runs AFTER the honoree + camp folds (they take precedence; rows already
    folded/parented are exempt);
  * buckets by source email id (gmail_id/source_email_id), falling back to
    exact source_subject+sender when ids are missing; never across sources;
  * same-day strictly; threshold 4; both bins;
  * presentation only — every member's text survives, nothing dropped;
  * >= 2 distinct party honorees force the grouped (never-collapsed) shape;
  * kid pill on a collapsed parent: the UNION of member kids (roster order),
    Family only when every member is generic;
  * LOGISTICS_FOLD_DISABLED kill switch; fail-open;
  * the render carries the data-dn-fold marker (on the collapsed parent's
    sub-line block OR on the source banner) — the safety gate's
    `unfolded_source` check passes on the same render either way.
"""
import datetime
import re
import uuid

import pytz
import pytest

import digest_safety_gate as gate
from digest_sender import (
    DigestSender,
    _camp_group_key,
    _clean_fold_subject,
    _fold_subject_is_generic,
    fold_source_marker,
)
from logistics_grouping import classify_same_source_bucket


NOW_DAY = "2026-06-11"               # Thursday
FOLD_DAY = "2026-06-12"              # Friday — inside "this week"
NY = pytz.timezone("America/New_York")

FAIR_SUBJECT = "Spring Fair Volunteer & Schedule Details"
FAIR_SENDER = "Maple Street PTA <pta@maplestreetpta.org>"

# 9 DISTINCT events from one email — each its own real thing.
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

# 4 instruction-led to-dos from the same email (logistics-shaped).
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
    """The kid-pill + title line of every rendered ROW, tags stripped.
    The source banner uses a different style, so it never counts."""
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
# THE INTEGRATION REPRO — 13 same-day rows (9 DISTINCT events + 4 logistics)
# from ONE email, driven through the REAL path (_v2_bucket_items ->
# _v2_render_sorted_rows), then the safety gate on the same render.
# Distinct events must GROUP under a banner, not collapse.
# ---------------------------------------------------------------------------

def _render_fold_day(db, uid, parsed_data):
    s = _sender(db, uid)
    _sc, actions, this_week, _cu = s._v2_bucket_items(parsed_data)
    day_actions = [a for a in actions
                   if (a.get("deadline") or "")[:10] == FOLD_DAY]
    day_events = [e for e in this_week
                  if (e.get("date") or "")[:10] == FOLD_DAY]
    return s._v2_render_sorted_rows(day_actions, day_events)


def test_distinct_pile_groups_under_banner_every_member_a_full_row(fair_db):
    db, uid = fair_db
    parsed = {"events": _fair_events(), "action_items": _fair_actions()}
    html = _render_fold_day(db, uid, parsed)
    rows = _row_titles(html)
    # 9 distinct events + 4 unmatched logistics = 13 FULL rows.
    assert len(rows) == 13, f"expected 13 full rows, got {len(rows)}: {rows}"
    for title in FAIR_EVENT_TITLES:
        assert any(title in r for r in rows), f"not a row: {title!r}"
    # ONE banner above them, org + cleaned subject.
    assert html.count("From Maple Street PTA: Spring Fair Volunteer") == 1


def test_distinct_pile_members_keep_their_own_affordances(fair_db):
    db, uid = fair_db
    parsed = {"events": _fair_events(), "action_items": _fair_actions()}
    html = _render_fold_day(db, uid, parsed)
    # Every member id appears in a signed link; every event row keeps its
    # own + Calendar.
    for member_id in (["fa0", "fa1", "fa2", "fa3"]
                      + [f"fev{i}" for i in range(9)]):
        assert member_id in html, f"no signed link for member {member_id}"
    # 9 events + 4 dated to-dos: dated to-dos gained their own + Calendar in
    # the 2026-07-18 founder batch (7ce3080), so every dated member row now
    # carries the affordance.
    assert html.count("+ Calendar") == 13
    # The one member description survives too.
    assert "Sensory-friendly hour" in html


def test_distinct_pile_gate_unfolded_source_passes_on_same_render(fair_db):
    db, uid = fair_db
    parsed = {"events": _fair_events(), "action_items": _fair_actions()}
    html = _render_fold_day(db, uid, parsed)
    assert fold_source_marker("fair-1", FOLD_DAY) in html
    findings = gate.check_unfolded_source(html, parsed)
    assert findings == [], (
        f"gate must see the banner marker on the rendered HTML: {findings}")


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


def test_no_em_dashes_reach_the_customer(fair_db):
    db, uid = fair_db
    events = _fair_events()
    events[0]["title"] = events[0]["title"].replace("opens", "opens —")
    parsed = {"events": events, "action_items": _fair_actions()}
    html = _render_fold_day(db, uid, parsed)
    assert "—" not in html and "&mdash;" not in html


# ---------------------------------------------------------------------------
# ONE-THING regression (the Benny / field-trip shape): one anchor + logistics
# still collapses to ONE row with sub-lines.
# ---------------------------------------------------------------------------

TRIP_SUBJECT = "Science Museum Field Trip on Friday"
TRIP_SENDER = "Maple Street School <office@maplestreet.org>"


def _trip_rows():
    event = {"title": "Field trip to the science museum", "child": "Jack",
             "date": FOLD_DAY, "gmail_id": "trip-1", "event_id": "tev0",
             "id": "tev0", "source_subject_full": TRIP_SUBJECT,
             "source_sender": TRIP_SENDER}
    tasks = ["Pack a disposable lunch and a water bottle",
             "Send in $12 for museum admission",
             "Return the signed permission slip"]
    actions = [{"task": t, "child": "Jack", "deadline": FOLD_DAY,
                "gmail_id": "trip-1", "_action_id": f"ta{i}",
                "source_subject_full": TRIP_SUBJECT,
                "source_sender": TRIP_SENDER}
               for i, t in enumerate(tasks)]
    return [event], actions


def test_one_thing_cluster_still_collapses_to_one_row(fair_db):
    db, uid = fair_db
    events, actions = _trip_rows()
    parsed = {"events": events, "action_items": actions}
    html = _render_fold_day(db, uid, parsed)
    rows = _row_titles(html)
    assert len(rows) == 1, f"expected ONE collapsed row, got {rows}"
    assert "Science Museum Field Trip" in rows[0]
    # Every member survives as a sub-line; no banner on a collapse.
    for text in ["Field trip to the science museum",
                 "Pack a disposable lunch", "museum admission",
                 "signed permission slip"]:
        assert text in html
    assert "From Maple Street School" not in html
    assert fold_source_marker("trip-1", FOLD_DAY) in html
    assert gate.check_unfolded_source(html, parsed) == []


# ---------------------------------------------------------------------------
# MIXED — 1 event + 3 matching logistics + 2 distinct events: the logistics
# attach to their event as sub-lines; the distinct events stay full rows
# under the banner. The logistics live in the EVENT bin (the Benny shape —
# instruction lines the parser stored as events): action-bin logistics are
# already claimed earlier by _v2_attach_rsvp_actions_to_events, which is the
# same attach semantics one pass sooner.
# ---------------------------------------------------------------------------

MIX_SUBJECT = "Friday at Maple Street: Concert, Book Fair & Bake Sale"


def _mixed_rows():
    titles = [
        "Spring Concert in the auditorium",        # anchor
        "Book fair opens in the library",          # distinct
        "Bake sale in the gym lobby",              # distinct
        "Arrive early for the Spring Concert",     # logistics -> concert
        "Wear black for the Spring Concert",       # logistics -> concert
        "Return the Spring Concert slip",          # logistics -> concert
    ]
    return [{"title": t, "child": "Jack", "date": FOLD_DAY,
             "gmail_id": "mix-1", "event_id": f"me{i}", "id": f"me{i}",
             "source_subject_full": MIX_SUBJECT,
             "source_sender": TRIP_SENDER}
            for i, t in enumerate(titles)]


def test_mixed_bucket_attaches_logistics_and_banners_distinct_events(fair_db):
    db, uid = fair_db
    events = _mixed_rows()
    parsed = {"events": events, "action_items": []}
    s = _sender(db, uid)
    html = s._v2_render_sorted_rows([], [dict(e) for e in events])
    rows = _row_titles(html)
    assert len(rows) == 3, f"expected 3 full rows, got {rows}"
    for t in ["Spring Concert in the auditorium",
              "Book fair opens in the library",
              "Bake sale in the gym lobby"]:
        assert any(t in r for r in rows), f"not a row: {t!r}"
    # The 3 logistics survive as sub-lines (not rows).
    for t in ["Arrive early", "Wear black", "Return the Spring Concert slip"]:
        assert t in html
        assert not any(t in r for r in rows)
    # Banner + gate (6 same-source rows >= the gate threshold: only the
    # rendered banner marker keeps this render green).
    assert "From Maple Street School:" in html
    assert gate.check_unfolded_source(html, parsed) == []


def test_mixed_bucket_unit_shape():
    s = _sender()
    events = _mixed_rows()
    out_actions, out_events = s._v2_fold_same_source_day([], events)
    # The 3 logistics fold under the concert; distinct events stay rows.
    assert out_actions == []
    assert len(out_events) == 3
    concert = next(e for e in out_events if "Concert" in e["title"])
    sub = " | ".join(x["text"] for x in concert["_sublines"])
    assert "Arrive early" in sub and "Wear black" in sub
    # Every surviving row is stamped with the same banner group.
    gids = {(e.get("_source_group") or {}).get("gid") for e in out_events}
    assert gids == {fold_source_marker("mix-1", FOLD_DAY)}


# ---------------------------------------------------------------------------
# Unit behavior of the fold pass itself.
# ---------------------------------------------------------------------------

def _mk_events(n, gmail_id="g1", date=FOLD_DAY, child="Jack", **extra):
    """n DISTINCT same-day events from one email (different numbers =
    different real-world instances)."""
    return [dict({"title": f"Distinct fair station number {i} entirely",
                  "child": child, "date": date, "gmail_id": gmail_id,
                  "event_id": f"e{gmail_id}{i}"}, **extra)
            for i in range(n)]


_LOGI_TASKS = ["Send in the signed waiver form",
               "Pack a towel and extra socks",
               "Bring a labeled water bottle",
               "Wear sneakers for the field",
               "Label every piece of clothing"]


def _mk_logi_actions(n, gmail_id="g1", deadline=FOLD_DAY, child="Jack",
                     **extra):
    """n instruction-led (logistics-shaped) same-day to-dos from one email."""
    return [dict({"task": _LOGI_TASKS[i % len(_LOGI_TASKS)],
                  "child": child, "deadline": deadline, "gmail_id": gmail_id,
                  "_action_id": f"a{gmail_id}{i}"}, **extra)
            for i in range(n)]


def test_two_rows_do_not_fold():
    # Below the fold floor (lowered 4 -> 3 on 2026-06-14): a 2-row source
    # pile is left to stand on its own.
    s = _sender()
    actions, events = s._v2_fold_same_source_day([], _mk_events(2))
    assert len(events) == 2
    assert not any(e.get("_sublines") or e.get("_source_group")
                   for e in events)


def test_three_distinct_rows_group_under_banner_not_collapse():
    # At the lowered floor (3), three distinct same-source same-day events
    # now GROUP under one banner — full rows preserved, nothing collapsed.
    s = _sender()
    actions, events = s._v2_fold_same_source_day([], _mk_events(3))
    assert len(events) == 3, "distinct events must stay full rows"
    assert not any(e.get("_sublines") for e in events)
    gids = {(e.get("_source_group") or {}).get("gid") for e in events}
    assert gids == {fold_source_marker("g1", FOLD_DAY)}


def test_three_logistics_rows_collapse_to_one_parent():
    # At the lowered floor (3), a 3-row logistics (one-thing) pile collapses
    # to one synthetic parent + sub-lines.
    s = _sender()
    actions, events = s._v2_fold_same_source_day(_mk_logi_actions(3), [])
    assert events == []
    assert len(actions) == 1
    parent = actions[0]
    assert len(parent.get("_sublines") or []) == 3
    assert not parent.get("_action_id") and not parent.get("id")
    assert (parent.get("deadline") or "")[:10] == FOLD_DAY


def test_four_distinct_rows_group_under_banner_not_collapse():
    s = _sender()
    actions, events = s._v2_fold_same_source_day([], _mk_events(4))
    assert len(events) == 4, "distinct events must stay full rows"
    assert not any(e.get("_sublines") for e in events)
    gids = {(e.get("_source_group") or {}).get("gid") for e in events}
    assert gids == {fold_source_marker("g1", FOLD_DAY)}


def test_four_logistics_rows_collapse_to_one_parent():
    s = _sender()
    actions, events = s._v2_fold_same_source_day(_mk_logi_actions(4), [])
    assert events == []
    assert len(actions) == 1
    parent = actions[0]
    assert len(parent.get("_sublines") or []) == 4


# ---------------------------------------------------------------------------
# STACK-SAFETY: fold + camp reserve. When the fold collapses a camp pile into
# a synthetic parent, that parent must carry its camp key so the byte-budget
# per-camp reserve still recognizes it. The risky case is a TITLE-detected
# camp relayed through a generic-platform sender: the parent's title becomes
# the cleaned (non-camp) subject, so without the stamp _is_camp_row(parent)
# reads False and the camp key is lost between the two passes.
# ---------------------------------------------------------------------------

def test_collapsed_title_detected_camp_parent_carries_camp_key():
    s = _sender()
    # One camp-titled anchor (camp via TITLE, not sender) + two instruction-led
    # logistics, all one generic-relay email with a GENERIC subject -> the
    # classifier collapses to a synthetic parent whose title is the cleaned
    # generic subject (not camp-shaped) and whose sender is not a camp domain.
    anchor = {"title": "Camp Ramaquois first day orientation", "child": "Jack",
              "date": FOLD_DAY, "gmail_id": "camp-relay-1", "event_id": "cr0",
              "source_sender": "noreply@dashplatform.com",
              "source_subject_full": "Your weekly update"}
    logi = [
        {"task": "Pack a labeled water bottle and a towel", "child": "Jack",
         "deadline": FOLD_DAY, "gmail_id": "camp-relay-1", "_action_id": "cra1",
         "source_sender": "noreply@dashplatform.com",
         "source_subject_full": "Your weekly update"},
        {"task": "Send in the signed health form before drop-off", "child": "Jack",
         "deadline": FOLD_DAY, "gmail_id": "camp-relay-1", "_action_id": "cra2",
         "source_sender": "noreply@dashplatform.com",
         "source_subject_full": "Your weekly update"},
    ]
    actions, events = s._v2_fold_same_source_day(logi, [anchor])
    parent = next((e for e in events if e.get("_sublines")), None)
    assert parent is not None, "the camp pile must collapse to one parent"
    # The parent's own title is no longer camp-shaped...
    from activity_normalize import is_camp_title
    assert not is_camp_title(parent.get("title")), (
        "precondition: the synthetic title is the cleaned generic subject")
    # ...but the stamp carries the camp identity into the reserve's keyer.
    assert _camp_group_key(parent) == "dashplatform.com", (
        "folded camp parent must carry its camp key into the byte-budget "
        "reserve (fold + camp-reserve stack-safety)")
    # The parent is synthetic (seated on the event anchor) — no member identity.
    assert not parent.get("event_id") and not parent.get("id")


def test_one_event_plus_logistics_folds_under_the_events_bin():
    s = _sender()
    event = {"title": "Class picnic at the park pavilion", "child": "Jack",
             "date": FOLD_DAY, "gmail_id": "g1", "event_id": "pe0"}
    actions, events = s._v2_fold_same_source_day(_mk_logi_actions(3), [event])
    assert actions == []
    assert len(events) == 1
    texts = " | ".join(x["text"] for x in events[0]["_sublines"])
    assert "Class picnic" in texts and "signed waiver" in texts


def test_never_folds_across_source_emails():
    # 2 rows per source (each below the floor of 3): the combined input clears
    # the function's entry guard, but each source buckets separately and
    # neither folds — proving the keyer never merges across source emails.
    s = _sender()
    events = _mk_events(2, gmail_id="g1") + _mk_events(2, gmail_id="g2")
    actions, out = s._v2_fold_same_source_day([], events)
    assert len(out) == 4
    assert not any(e.get("_sublines") or e.get("_source_group") for e in out)


def test_never_folds_across_days():
    # 2 rows per day (each below the floor of 3): same email id, two days,
    # neither day's bucket folds — proving the keyer never merges across days.
    s = _sender()
    events = _mk_events(2) + _mk_events(2, date="2026-06-13")
    for i, e in enumerate(events):
        e["event_id"] = f"x{i}"
    actions, out = s._v2_fold_same_source_day([], events)
    assert len(out) == 4
    assert not any(e.get("_sublines") or e.get("_source_group") for e in out)


def test_source_email_id_fallback_buckets_like_gmail_id():
    s = _sender()
    actions = _mk_logi_actions(4)
    for a in actions:
        a["source_email_id"] = a.pop("gmail_id")
    out_a, out_e = s._v2_fold_same_source_day(actions, [])
    assert len(out_a) == 1 and len(out_a[0]["_sublines"]) == 4


def test_subject_plus_sender_fallback_when_ids_missing():
    s = _sender()
    actions = _mk_logi_actions(4)
    for a in actions:
        a.pop("gmail_id")
        a["source_subject_full"] = FAIR_SUBJECT
        a["source_sender"] = FAIR_SENDER
    out_a, _e = s._v2_fold_same_source_day(actions, [])
    assert len(out_a) == 1
    assert "Spring Fair Volunteer" in out_a[0]["task"]


def test_rows_with_no_source_identity_never_fold():
    s = _sender()
    events = _mk_events(4)
    for e in events:
        e.pop("gmail_id")
    actions, out = s._v2_fold_same_source_day([], events)
    assert len(out) == 4
    assert not any(e.get("_source_group") for e in out)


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
    assert len(out) == 5          # the untouched rep + 4 banner-grouped rows
    assert not rep.get("_source_group")
    # The rep's own sub-lines are untouched (not merged into the group).
    assert len(rep["_sublines"]) == 1


def test_two_distinct_honorees_never_collapse_rows_stay_visible():
    """Two different parties in one email: the bucket renders GROUPED —
    every row stays a full row (the Gabe/Celina lesson: a fold must never
    bury one party under another)."""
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
    assert len(out) == 6, "nothing may collapse when 2 honorees are present"
    assert any("Mia" in t for t in titles)
    assert any("Noah" in t for t in titles)
    assert not any(e.get("_sublines") for e in out)


def test_kid_pill_union_on_collapse():
    """A collapsed parent's pill is the UNION of member kids, never a Family
    fallback while any specific kid is present (2026-07-09 fix). One kid stays
    that kid; two kids fan into both pills, not Family."""
    s = _sender()
    out_a, _e = s._v2_fold_same_source_day(
        _mk_logi_actions(4, child="Lucie"), [])
    assert out_a[0]["child"] == "Lucie"
    actions = (_mk_logi_actions(2, child="Lucie")
               + _mk_logi_actions(2, child="Jack"))
    for i, a in enumerate(actions):
        a["_action_id"] = f"k{i}"
        a["task"] = _LOGI_TASKS[i]          # 4 distinct logistics lines
    out_a, _e = s._v2_fold_same_source_day(actions, [])
    # No roster on the bare sender -> first-seen order (Lucie before Jack).
    assert out_a[0]["child"] == "Lucie,Jack"


def test_kill_switch_disables_the_fold(monkeypatch):
    monkeypatch.setenv("LOGISTICS_FOLD_DISABLED", "1")
    s = _sender()
    events = _mk_events(6)
    actions, out = s._v2_fold_same_source_day([], list(events))
    assert out == events


def test_collapse_parent_carries_fold_marker():
    s = _sender()
    out_a, _e = s._v2_fold_same_source_day(_mk_logi_actions(4), [])
    assert out_a[0].get("_fold_markers") == \
        [fold_source_marker("g1", FOLD_DAY)]


def test_banner_group_gid_is_the_fold_marker():
    s = _sender()
    _a, out = s._v2_fold_same_source_day([], _mk_events(4))
    for e in out:
        assert e["_source_group"]["gid"] == fold_source_marker("g1", FOLD_DAY)
        assert e["_source_group"]["banner"]


# ---------------------------------------------------------------------------
# The one-thing classifier itself (shared with radar_brief — never forked).
# ---------------------------------------------------------------------------

def _m(text, clock="", kind="event"):
    return {"text": text, "clock": clock, "kind": kind}


def test_classifier_one_anchor_plus_instructions_is_one_thing():
    cls = classify_same_source_bucket([
        _m("Field trip to the science museum"),
        _m("Pack a disposable lunch", kind="action"),
        _m("Return the permission slip", kind="action"),
        _m("Send in $12 for admission", kind="action"),
    ])
    assert cls["one_thing"] is True
    assert cls["anchor"] == 0


def test_classifier_all_instructions_is_one_thing():
    cls = classify_same_source_bucket(
        [_m(t, kind="action") for t in _LOGI_TASKS[:4]])
    assert cls["one_thing"] is True


def test_classifier_distinct_tokens_make_distinct_anchors():
    cls = classify_same_source_bucket([
        _m("Bake sale table opens at the gym entrance"),
        _m("Dunk tank fundraiser behind the cafeteria"),
        _m("Face painting booth in the art room"),
        _m("Raffle drawing on the main stage"),
    ])
    assert cls["one_thing"] is False
    assert len(cls["anchors"]) == 4


def test_classifier_own_clock_time_is_a_distinct_event():
    cls = classify_same_source_bucket([
        _m("Soccer practice at the field", clock="15:00"),
        _m("Soccer practice at the field", clock="17:00"),
        _m("Soccer practice at the field", clock="15:00"),
        _m("Soccer practice at the field"),
    ])
    assert cls["one_thing"] is False


def test_classifier_restatement_containment_folds_into_anchor():
    cls = classify_same_source_bucket([
        _m("Spring Concert in the auditorium"),
        _m("Spring Concert", kind="action"),
        _m("The Spring Concert details", kind="action"),
        _m("Reminder", kind="action"),               # no tokens of its own
    ])
    assert cls["one_thing"] is True
    assert cls["anchor"] == 0


def test_classifier_two_honorees_force_grouping():
    cls = classify_same_source_bucket([
        _m("Pick up cake for Mia's birthday party", kind="action"),
        _m("RSVP for Noah's birthday party", kind="action"),
        _m("Bring a towel", kind="action"),
        _m("Pack sunscreen", kind="action"),
    ])
    assert cls["one_thing"] is False


def test_classifier_honoree_logistics_only_attach_to_same_honoree():
    cls = classify_same_source_bucket([
        _m("Mia's 6th Birthday Party"),
        _m("Noah's karate showcase performance"),
        _m("RSVP for Mia's birthday party", kind="action"),
        _m("Bring sneakers", kind="action"),
    ])
    assert cls["one_thing"] is False
    assert 2 in cls["attach"][0]          # Mia logistics ride with Mia
    assert 2 not in (cls["attach"].get(1) or [])


# ---------------------------------------------------------------------------
# Collapse-title construction (one-thing path).
# ---------------------------------------------------------------------------

def test_title_from_subject_cleaned():
    s = _sender()
    actions = _mk_logi_actions(
        4, source_subject_full="Fwd: Spring Fair Details \U0001F389 — read",
        source_sender=FAIR_SENDER)
    out_a, _e = s._v2_fold_same_source_day(actions, [])
    assert out_a[0]["task"] == "Spring Fair Details, read"


def test_generic_subject_gets_org_prefix():
    s = _sender()
    actions = _mk_logi_actions(4, source_subject_full="Weekly Update",
                               source_sender=FAIR_SENDER)
    out_a, _e = s._v2_fold_same_source_day(actions, [])
    assert out_a[0]["task"] == "Maple Street PTA: Weekly Update"


def test_no_subject_falls_back_to_org_count_date():
    s = _sender()
    actions = _mk_logi_actions(4, source_sender=FAIR_SENDER)
    out_a, _e = s._v2_fold_same_source_day(actions, [])
    assert out_a[0]["task"] == "Maple Street PTA: 4 items for Jun 12"


def test_no_subject_no_org_falls_back_to_count_date():
    s = _sender()
    out_a, _e = s._v2_fold_same_source_day(_mk_logi_actions(4), [])
    assert out_a[0]["task"] == "4 items for Jun 12"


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


# ---------------------------------------------------------------------------
# Camp-prep over-extraction collapse (2026-06-13, laurajill PPAC defect).
# One camp "Final Camp Info" email exploded into ~30 dated "events"; the
# checklist lines must be recognized as instructions ABOUT the camp and
# collapse to ONE camp row, not render as a banner over dozens of full rows.
# ---------------------------------------------------------------------------

from logistics_grouping import is_instruction_lead


def test_camp_prep_instruction_shapes_recognized():
    # These real PPAC lines used to be counted as distinct events because they
    # didn't lead with a known instruction verb.
    for t in [
        "If student uses an Epi-pen or inhaler: provide TWO non-expired",
        "Explain to Sawyer that productions include lead roles",
        "Set aside time Monday-Thursday evenings for Sawyer to practice",
        "Reschedule any conflicting appointments during camp week",
        "Personally review all behavior rules with Sawyer",
        "Inform performance guests: no food or drinks in the theater",
        "Purchase tickets ($15 each) for the Friday performances",
        "Provide a protective case for the phone",
        "Store electronic devices in the backpack during camp hours",
    ]:
        assert is_instruction_lead(t) is True, t


def test_camp_prep_pile_collapses_to_one_camp_row():
    # The PPAC shape: one real anchor (Monday auditions) + a pile of camp-prep
    # instructions. Must classify as one_thing (collapse), not distinct.
    cls = classify_same_source_bucket([
        _m("Monday auditions (morning) and cast announcement (afternoon)"),
        _m("Reschedule any conflicting appointments during camp week"),
        _m("If student uses an Epi-pen: provide TWO non-expired epi-pens"),
        _m("Explain to Sawyer that all roles are of equal importance"),
        _m("Set aside time Monday-Thursday evenings to practice"),
        _m("Personally review all behavior rules with Sawyer"),
        _m("Do NOT pack chewing gum"),
        _m("Have Sawyer bathe or shower each morning"),
        _m("Send a refillable water bottle each camp day"),
        _m("Purchase tickets for the Friday performance"),
    ])
    assert cls["one_thing"] is True


def test_distinct_school_events_not_overcollapsed_by_new_verbs():
    # GUARD: the new camp-prep verbs must NOT collapse a genuine pile of
    # distinct, NAMED same-day school events into one row (the founder's
    # "school email with 10 different events" correction). None of these lead
    # with an instruction verb, so each stays its own anchor.
    cls = classify_same_source_bucket([
        _m("Spring Concert in the auditorium", clock="18:00"),
        _m("Kindergarten Graduation ceremony", clock="09:00"),
        _m("Book Fair in the library"),
        _m("Fifth Grade Moving Up Day"),
        _m("PTA Ice Cream Social on the lawn"),
    ])
    assert cls["one_thing"] is False
    assert len(cls["anchors"]) == 5


# ---------------------------------------------------------------------------
# Shared-seam hardening (2026-06-13 review #5): the classifier is the SPOF for
# BOTH tracks. Make alignment robust, not lucky, and prove the merge-safety
# guard is actually wired (the old try/except: pass could lose it silently).
# ---------------------------------------------------------------------------

from logistics_grouping import _get_distinctive_conflict


def _camp_bucket(anchor_kind):
    # one real anchor + camp-prep instructions, anchor tagged with the given kind
    return classify_same_source_bucket([
        _m("Field trip to the science museum", kind=anchor_kind),
        _m("Pack a disposable lunch", kind="action"),
        _m("Return the permission slip", kind="action"),
        _m("Send in $12 for admission", kind="action"),
    ])


def test_classifier_robust_to_radar_dated_kind():
    # digest_sender passes kind='event'; radar items are kind='dated'. The
    # classifier must treat them identically WITHOUT relying on every caller
    # converting first.
    ev = _camp_bucket("event")
    dated = _camp_bucket("dated")
    assert ev["one_thing"] is True
    assert dated["one_thing"] is True
    assert ev["anchor"] == dated["anchor"] == 0


def test_dated_anchor_outranks_action_in_distinct_pile():
    # A dated (radar-shape) event beats an action for the anchor slot, same as
    # an 'event' would — proves 'dated' is treated event-like, not last.
    cls = classify_same_source_bucket([
        _m("Pay the $640 tuition refund plan by Friday", kind="action"),
        _m("Spring Concert in the auditorium", clock="18:00", kind="dated"),
    ])
    # The dated concert (index 1) is the stronger anchor candidate.
    assert 1 in (cls.get("anchors") or [cls.get("anchor")])


def test_distinctive_conflict_guard_is_wired():
    # The merge-safety rail must be importable, not silently absent.
    fn = _get_distinctive_conflict()
    assert callable(fn)
    # And it actually discriminates: two different honorees conflict.
    assert fn("Mia's birthday party", "Noah's birthday party") is True
    assert fn("Spring Concert", "Spring Concert") is False
