"""Camp first-day cross-bin fold (2026-06-11): the founder's morning digest
showed the SAME Ramapo first-day-of-camp content THREE times for Mon Jun 29:

  1. The ACTION-bin camp-prep fold row "First day of camp prep list (Ramapo
     Country Day Camp)" with 6 sub-lines (working as designed in isolation).
  2. An EVENT-bin umbrella row "Ramapo Country Day Label all of Jack's and
     Lucie's camp belongings before first day" with 4 bold folded lines —
     one of which (the bathing-suit instruction) DUPLICATES a row-1 sub-line.
  3. A second EVENT-bin umbrella row "Prepare first-day camp packing for Jack
     and Lucie: 2 towels, ..." with a sunscreen To-do line.

The party-side cross-bin honoree fold (6607757) can't see these — no honoree.
Fix: a sibling CAMP FIRST-DAY CROSS-BIN FOLD in ``_v2_render_sorted_rows``
that buckets same-date, same-camp, first-day-prep-shaped rows from BOTH bins
under the richest event-bin umbrella row, promotes the parent title to
"First day of camp – {Camp Name}", and renders near-identical instructions
ONCE (normalized >= 0.85 token overlap / containment) while keeping every
distinct line + every member's own signed links. Same guards as the honoree
fold: never across dates, never across camps, reconcile_guard's
distinctive_conflict (clock-times stripped), party rows always take
precedence. LOGISTICS_FOLD_DISABLED kill switch, fail-open.
"""
import datetime
import re
import uuid

import pytz
import pytest

from digest_sender import DigestSender
import logistics_grouping as lg


TODAY = "2026-06-29"
NY = pytz.timezone("America/New_York")

SENDER = "Ramapo Country Day Camp <office@ramapocamp.com>"

# Row 2 — event-bin umbrella (the guide email) + its four bold folded lines.
R2_TITLE = ("Ramapo Country Day Label all of Jack's and Lucie's camp "
            "belongings before first day")
R2_DESC = "Ramapo Country Day Camp summer session for Jack and Lucie."
FL_BATHING = ("Send child to camp wearing a bathing suit under their clothes "
              "ready for their first swim on the first day")
FL_ZIPLOC = ("Send child to camp on first day with 1 large labeled Ziploc bag "
             "filled with a full change of clothes including socks and sneakers")
FL_BUS = ("Bus 13: pick-up 8:00 AM at 79th St. & Columbus - NW Corner; "
          "drop-off 4:45 PM same location (camp transportation). "
          "Note: mini day for Lucie.")
FL_BACKPACK = ("Ensure child's backpack (provided by Ramapo) is used all "
               "summer for camp")

# Row 3 — second event-bin umbrella (the packing email) + sunscreen to-do.
R3_TITLE = ("Prepare first-day camp packing for Jack and Lucie: 2 towels, "
            "2 bathing suits, sweatshirt/pants, pool shoes, spray sunscreen + "
            "face stick, water bottle, labeled Ziploc with full change of clothes")
R3_DESC = "Summer camp at Ramapo Country Day Camp (camp closed July 3)"
SUNSCREEN = ("Send child to camp on first day with 1 bottle of spray "
             "sunscreen and 1 face stick")

# Row 1 — the six prep tasks the bucket-time camp-prep fold groups into
# "First day of camp prep list (Ramapo Country Day Camp)". Full email-length
# strings (like production) — the bucket-time _v2_dedup_actions 60%-overlap
# pass collapses over-abbreviated variants before any fold runs.
A1 = "Label ALL of your child's belongings before the first day of camp"
A2 = "Pack 2 towels in a disposable bag"
A3 = "Pack 1 sweatshirt/pants in your child's backpack"
A4 = "Pack 1 pair of pool shoes"
A5 = "Pack a labeled water bottle"
A6 = "Send child wearing a bathing suit under clothes"
PREP_SIX = [A1, A2, A3, A4, A5, A6]


def _sender(db=None, user_id=None):
    s = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    # Pin "now" to 7:00 AM local on the first day of camp.
    s._v2_local_now_cache = NY.localize(datetime.datetime(2026, 6, 29, 7, 0))
    return s


def _events():
    return [
        {"title": R2_TITLE, "description": R2_DESC, "child": "Family",
         "date": TODAY, "gmail_id": "e-guide", "event_id": "ev-guide",
         "source_sender": SENDER,
         "_folded_lines": [FL_BATHING, FL_ZIPLOC, FL_BUS, FL_BACKPACK]},
        {"title": R3_TITLE, "description": R3_DESC, "child": "Family",
         "date": TODAY, "gmail_id": "e-pack", "event_id": "ev-pack",
         "source_sender": SENDER,
         "_attached_actions": [
             {"task": SUNSCREEN, "deadline": TODAY, "_action_id": "a7"}]},
    ]


def _prep_actions():
    # Kid-specific (Lucie) like production — the events are Family rows, so
    # the conservative RSVP-attach pass (same effective kid required) leaves
    # the prep rep as its own row, exactly as in the founder's digest.
    return [{"task": t, "child": "Lucie", "deadline": TODAY,
             "gmail_id": "e-pack", "source_sender": SENDER,
             "_action_id": f"a{i + 1}"} for i, t in enumerate(PREP_SIX)]


def _row_titles(html):
    """The kid-pill + title line of every rendered row, tags stripped."""
    out = []
    for m in re.findall(r'letter-spacing:-0\.1px;">(.*?)</div>', html):
        out.append(re.sub(r"<[^>]+>", "", m))
    return out


# ---------------------------------------------------------------------------
# THE REPRO — the three real Mon Jun 29 umbrella rows from the founder's
# digest, driven through the REAL path (_v2_bucket_items -> today split ->
# section render), exactly like tests/test_honoree_cross_bin_fold.py.
# ---------------------------------------------------------------------------

@pytest.fixture
def camp_db(temp_db):
    uid = temp_db.create_user(f"founder-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Alix")
    temp_db.update_user(uid, timezone="America/New_York")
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


def test_camp_three_umbrella_rows_fold_to_one_parent(camp_db):
    db, uid = camp_db
    html = _render_today(db, uid, {"events": _events(),
                                   "action_items": _prep_actions()})
    rows = _row_titles(html)

    # Exactly ONE top-level row, with the clean promoted title.
    assert len(rows) == 1, f"expected ONE parent row, got {len(rows)}: {rows}"
    assert "First day of camp" in rows[0]
    assert "Ramapo Country Day Camp" in rows[0]
    # The raw umbrella titles are no longer top-level titles.
    assert not any(r.startswith("Prepare first-day") for r in rows)

    # Every DISTINCT instruction renders: Bus 13, Ziploc, sunscreen, backpack,
    # towels, sweatshirt/pants, pool shoes, water bottle.
    assert "Bus 13" in html
    assert "Ziploc" in html
    assert "spray sunscreen" in html
    assert "backpack" in html
    assert "towels" in html
    assert "sweatshirt/pants" in html
    assert "pool shoes" in html
    assert "water bottle" in html
    # The "(camp closed July 3)" note survives.
    assert "camp closed July 3" in html

    # SUB-LINE DEDUPE: the bathing-suit instruction appeared in row 1 (action
    # sub-line) AND row 2 (folded line) — it must render exactly ONCE.
    assert html.count("wearing a bathing suit") == 1

    # Parent keeps + Calendar.
    assert "+ Calendar" in html
    assert "/track?" in html
    # No em-dashes ever reach the customer.
    assert "—" not in html and "&mdash;" not in html


def test_camp_fold_sublines_keep_every_member_link(camp_db):
    db, uid = camp_db
    html = _render_today(db, uid, {"events": _events(),
                                   "action_items": _prep_actions()})
    # All six prep actions, the sunscreen to-do, and the folded event keep
    # their own signed links (the bathing-suit dedupe must TRANSFER a6's
    # links onto the kept line, never drop them). Match the /track id=
    # param, not a bare substring (hex sigs can contain 'a4').
    for member_id in ("a1", "a2", "a3", "a4", "a5", "a6", "a7"):
        assert f"id={member_id}&" in html, (
            f"no signed link for folded member {member_id}")
    assert "id=ev-pack&" in html, "no signed link for the folded event row"


def test_promoted_title_not_repeated_as_subline(camp_db):
    # P-2 (Becky, 2026-07): the card 'First day of camp at Mohawk Day Camp via
    # CampSite' showed the SAME string again as one of its own sub-lines — a
    # member event whose title equalled the promoted title slipped past the
    # _add() restatement dedupe (which only anchors on the parent description +
    # attached actions). It must render exactly once.
    db, uid = camp_db
    db.add_child(uid, "Chloe", camp="Mohawk Day Camp via CampSite")
    s = _sender(db, uid)
    sender = "Mohawk Day Camp via CampSite <info@mohawkdaycamp.com>"
    events = [
        {"title": "First day of camp", "description": "Session begins Monday.",
         "child": "Chloe", "date": TODAY, "gmail_id": "e-p", "event_id": "ev-p",
         "source_sender": sender,
         "_folded_lines": ["Bring a labeled water bottle"]},
        # Duplicate reminder whose title already bakes in the camp name.
        {"title": "First day of camp at Mohawk Day Camp via CampSite",
         "description": "", "child": "Chloe", "date": TODAY,
         "gmail_id": "e-d", "event_id": "ev-d", "source_sender": sender},
    ]
    _oa, oe = s._v2_fold_camp_firstday_cross_bin([], events)
    today = [e for e in oe if (e.get("date") or "")[:10] == TODAY]
    assert len(today) == 1
    parent = today[0]
    ptitle_norm = lg.normalize_instruction(parent["title"])
    sub_texts = [(x.get("text") if isinstance(x, dict) else x)
                 for x in (parent.get("_sublines") or [])]
    assert all(lg.normalize_instruction(t or "") != ptitle_norm
               for t in sub_texts), (
        f"promoted title {parent['title']!r} repeated as sub-line: {sub_texts}")
    # The genuine prep instruction still survives the dedupe.
    assert any("water bottle" in (t or "") for t in sub_texts)


def test_bus_and_backpack_render_once_each(camp_db):
    db, uid = camp_db
    html = _render_today(db, uid, {"events": _events(),
                                   "action_items": _prep_actions()})
    assert html.count("Bus 13") == 1
    assert html.count("79th St.") == 1


# ---------------------------------------------------------------------------
# Guards.
# ---------------------------------------------------------------------------

def test_different_dates_never_fold():
    s = _sender()
    events = _events() + [
        # Same camp, NEXT day (Jun 30) — must stay its own row.
        {"title": "First day of mini camp session at Ramapo Country Day Camp",
         "child": "Lucie", "date": "2026-06-30", "gmail_id": "e-guide",
         "event_id": "ev-mini", "source_sender": SENDER},
    ]
    out_actions, out_events = s._v2_fold_camp_firstday_cross_bin([], events)
    jun30 = [e for e in out_events
             if (e.get("date") or "")[:10] == "2026-06-30"]
    assert len(jun30) == 1
    assert jun30[0]["title"].startswith("First day of mini camp")
    assert not jun30[0].get("_sublines")
    # The two Jun 29 umbrellas still folded into one.
    jun29 = [e for e in out_events
             if (e.get("date") or "")[:10] == TODAY]
    assert len(jun29) == 1


def test_two_camps_same_day_never_merge():
    s = _sender()
    events = _events() + [
        {"title": "First day at Camp Vega: label all belongings and pack trunk",
         "description": "Camp Vega summer session begins.",
         "child": "Lucie", "date": TODAY, "gmail_id": "e-vega",
         "event_id": "ev-vega",
         "source_sender": "Camp Vega <hello@campvega.com>"},
    ]
    actions = [{"task": "Pack 2 towels and goggles for the first day of Camp Vega",
                "child": "Lucie", "deadline": TODAY, "gmail_id": "e-vega2",
                "source_sender": "Camp Vega <hello@campvega.com>",
                "_action_id": "av1"}]
    out_actions, out_events = s._v2_fold_camp_firstday_cross_bin(
        actions, events)
    assert len(out_events) == 2          # one parent per camp
    assert out_actions == []             # the Vega action folded under Vega
    ramapo = next(e for e in out_events if "Ramapo" in (e.get("title") or ""))
    vega = next(e for e in out_events if "Vega" in (e.get("title") or ""))
    ramapo_sub = " | ".join(x["text"] for x in ramapo.get("_sublines") or [])
    vega_sub = " | ".join(x["text"] for x in vega.get("_sublines") or [])
    assert "vega" not in ramapo_sub.lower()
    assert "ramapo" not in vega_sub.lower()
    assert "goggles" in vega_sub.lower()


def test_party_rows_take_precedence_over_camp_bucket():
    """A same-day party (honoree-keyed) is NEVER eaten by the camp bucket —
    the honoree fold runs first and camp bucketing skips honoree-keyed rows."""
    s = _sender()
    events = _events() + [
        {"title": "Event at The Dalton School - Physical Education Center",
         "description": "This is Benny's 7th Birthday Party, running 10:30am-12pm.",
         "child": "Family", "date": f"{TODAY} 10:30", "gmail_id": "p1",
         "event_id": "ev-party"},
        # Honoree-keyed AND camp-flavored — belongs to Benny, never to Ramapo.
        {"title": "Pack a gift for Benny's birthday party at camp",
         "child": "Jack", "date": TODAY, "gmail_id": "p1",
         "event_id": "ev-gift"},
    ]
    actions = _prep_actions()
    a2, e2 = s._v2_fold_honoree_cross_bin(actions, events)
    out_actions, out_events = s._v2_fold_camp_firstday_cross_bin(a2, e2)

    party = next(e for e in out_events if "Benny" in (e.get("title") or ""))
    party_sub = " | ".join(x["text"] for x in party.get("_sublines") or [])
    assert "gift" in party_sub.lower()
    camp = next(e for e in out_events
                if "First day of camp" in (e.get("title") or ""))
    camp_sub = " | ".join(x["text"] for x in camp.get("_sublines") or [])
    assert "benny" not in camp_sub.lower()
    assert "gift" not in camp_sub.lower()


def test_session_number_conflict_blocks_member_but_clock_times_do_not(monkeypatch):
    # The session-number distinctive_conflict guard is the GATE-OFF contract:
    # gate-ON intentionally relaxes it (bare digit-runs stripped so "8:00"/"79th"
    # can't read as session numbers). Pin the kill switch so this asserts the
    # gate-OFF behavior. (The default-ON flip in commit 09189bb left this test
    # exercising the empty-email default-ON path; pinning it OFF restores intent.)
    monkeypatch.setenv("CAMP_FIRSTDAY_SENDER_BUCKET", "0")
    s = _sender()
    events = [
        {"title": ("First day of Session 1 at Ramapo Country Day Camp: label "
                   "all belongings and pack towels for camp"),
         "child": "Lucie", "date": TODAY, "gmail_id": "s1",
         "event_id": "ev-s1", "source_sender": SENDER},
        # DIFFERENT session number -> distinctive_conflict must block it.
        {"title": "Ramapo Country Day Camp Session 2 first day packing checklist",
         "child": "Lucie", "date": TODAY, "gmail_id": "s2",
         "event_id": "ev-s2", "source_sender": SENDER},
        # A clock time is NOT a session number (stripped before the check).
        {"title": "Bus pickup 8:00 AM on first day of camp at Ramapo Country Day",
         "child": "Lucie", "date": TODAY, "gmail_id": "s3",
         "event_id": "ev-s3", "source_sender": SENDER},
    ]
    out_actions, out_events = s._v2_fold_camp_firstday_cross_bin([], events)
    assert len(out_events) == 2
    blocked = next(e for e in out_events if "Session 2" in (e.get("title") or ""))
    assert not blocked.get("_sublines")
    parent = next(e for e in out_events if e is not blocked)
    parent_sub = " | ".join(x["text"] for x in parent.get("_sublines") or [])
    assert "bus pickup" in parent_sub.lower()


def test_promoted_parent_title_with_unique_content_survives_as_subline():
    """Title promotion must never silently drop instruction text that lives
    ONLY in the parent's original umbrella title."""
    s = _sender()
    events = [
        {"title": ("Bring a rash guard and water shoes on the first day of "
                   "camp at Ramapo Country Day Camp"),
         "child": "Lucie", "date": TODAY, "gmail_id": "e-rash",
         "event_id": "ev-rash", "source_sender": SENDER},
    ]
    actions = [{"task": "Pack 2 towels for the first day of camp at Ramapo",
                "child": "Lucie", "deadline": TODAY, "gmail_id": "e-rash",
                "source_sender": SENDER, "_action_id": "ar1"}]
    out_actions, out_events = s._v2_fold_camp_firstday_cross_bin(
        actions, events)
    assert out_actions == []
    assert len(out_events) == 1
    parent = out_events[0]
    assert parent["title"].startswith("First day of camp")
    texts = " | ".join(x["text"] for x in parent["_sublines"])
    assert "rash guard" in texts          # the original title's unique content
    assert "towels" in texts


def test_covered_umbrella_title_is_not_restated():
    """...but when every distinctive token of the original umbrella title
    already renders elsewhere on the folded row, it is NOT restated."""
    s = _sender()
    out_actions, out_events = s._v2_fold_camp_firstday_cross_bin(
        _prep_actions(), _events())
    parent = next(e for e in out_events
                  if (e.get("title") or "").startswith("First day of camp"))
    texts = [x["text"] for x in parent["_sublines"]]
    assert not any(t.startswith("Ramapo Country Day Label all") for t in texts)


def test_no_event_bin_umbrella_means_no_fold():
    """Action rows alone (no first-day EVENT parent) are the bucket-time
    camp-prep fold's domain — the cross-bin pass must not touch them."""
    s = _sender()
    actions = _prep_actions()
    out_actions, out_events = s._v2_fold_camp_firstday_cross_bin(
        list(actions), [])
    assert out_actions == actions
    assert out_events == []


def test_kill_switch_disables_the_fold(monkeypatch):
    monkeypatch.setenv("LOGISTICS_FOLD_DISABLED", "1")
    s = _sender()
    events = _events()
    actions = _prep_actions()
    out_actions, out_events = s._v2_fold_camp_firstday_cross_bin(
        list(actions), list(events))
    assert out_actions == actions
    assert out_events == events


# ---------------------------------------------------------------------------
# logistics_grouping helpers.
# ---------------------------------------------------------------------------

def test_umbrella_rows_are_firstday_prep_shaped():
    assert lg.is_camp_firstday_prep(R2_TITLE, R2_DESC)
    assert lg.is_camp_firstday_prep(R3_TITLE, R3_DESC)
    assert lg.is_camp_firstday_prep(
        "First day of camp prep list (Ramapo Country Day Camp)")
    assert lg.is_camp_firstday_prep(SUNSCREEN)


def test_non_camp_or_non_prep_rows_are_not_firstday_prep_shaped():
    assert not lg.is_camp_firstday_prep("First day of school for Jack")
    assert not lg.is_camp_firstday_prep("RSVP for Ramapo Country Day Camp visiting day")
    assert not lg.is_camp_firstday_prep("Soccer practice at Riverside Park")


def test_camp_name_tokens_survive_word_order():
    # The _match_camp lesson: "Camp Ramapo" vs "Ramapo Country Day Camp"
    # must still read as the same camp.
    a = lg.camp_name_tokens("Camp Ramapo")
    b = lg.camp_name_tokens("Ramapo Country Day Camp summer session")
    assert a & b == {"ramapo"}
    assert not (lg.camp_name_tokens("Camp Vega packing list") & b)


def test_camp_display_name_prefers_the_full_name():
    assert lg.camp_display_name(R3_DESC) == "Ramapo Country Day Camp"
    assert lg.camp_display_name("See you at Camp Vega!") == "Camp Vega"
    assert lg.camp_display_name("summer camp drop-off") is None


def _elite_cluster():
    """Alix 2026-08-15: Lucie's Elite Gymnastics items, folded under
    'Camp Ramapo: camp prep' because she is enrolled at Ramapo."""
    return [
        {
            "row": {
                "title": "NYC Elite Gymnastics: Shining Starz class begins",
                "child": "Lucie",
                "description": (
                    "Tuesdays 4:30–5:20 PM; currently on waitlist, "
                    "confirm enrollment status before this date."
                ),
                "source_sender": (
                    "NYC Elite Gymnastics <info@nycelitegym.com>"
                ),
            },
            "text": "NYC Elite Gymnastics: Shining Starz class begins",
            "desc": (
                "Tuesdays 4:30–5:20 PM; currently on waitlist, "
                "confirm enrollment status before this date."
            ),
            "kind": "event",
            "domain": None,
        },
        {
            "row": {
                "task": (
                    "Monitor Lucie's waitlist status for NYC Elite "
                    "Gymnastics Shining Starz"
                ),
                "child": "Lucie",
            },
            "text": (
                "Monitor Lucie's waitlist status for NYC Elite "
                "Gymnastics Shining Starz"
            ),
            "desc": "",
            "kind": "action",
            "domain": None,
        },
        {
            "row": {
                "task": (
                    "Accept NYC Elite required policies for fall gymnastics"
                ),
                "child": "Lucie",
            },
            "text": (
                "Accept NYC Elite required policies for fall gymnastics"
            ),
            "desc": "",
            "kind": "action",
            "domain": None,
        },
    ]


def _generic_prep_cluster():
    return [
        {
            "row": {
                "task": "Pack 2 towels in a disposable bag",
                "child": "Lucie",
                "description": "",
            },
            "text": "Pack 2 towels in a disposable bag",
            "desc": "",
            "kind": "action",
            "domain": None,
        },
        {
            "row": {
                "task": "Label ALL of your child's belongings",
                "child": "Lucie",
            },
            "text": "Label ALL of your child's belongings",
            "desc": "",
            "kind": "action",
            "domain": None,
        },
    ]


def test_registered_camp_does_not_rename_elite_cluster(camp_db):
    db, uid = camp_db
    db.add_child(uid, "Lucie", camp="Camp Ramapo")
    s = _sender(db, uid)
    name = s._v2_camp_cluster_display_name(_elite_cluster())
    assert name is None or "ramapo" not in name.lower(), name
    blob = (name or "").lower()
    assert "ramapo" not in blob


def test_registered_camp_still_names_nameless_prep(camp_db):
    db, uid = camp_db
    db.add_child(uid, "Lucie", camp="Camp Ramapo")
    s = _sender(db, uid)
    assert s._v2_camp_cluster_display_name(_generic_prep_cluster()) == (
        "Camp Ramapo"
    )


def test_elite_fold_never_promotes_to_ramapo_camp_prep(camp_db):
    db, uid = camp_db
    db.add_child(uid, "Lucie", camp="Camp Ramapo")
    s = _sender(db, uid)
    date = "2026-09-01"
    events = [{
        "title": "NYC Elite Gymnastics: Shining Starz class begins",
        "description": (
            "Tuesdays 4:30–5:20 PM; currently on waitlist, "
            "confirm enrollment status before this date."
        ),
        "child": "Lucie", "date": date, "gmail_id": "e-elite",
        "event_id": "ev-elite",
        "source_sender": "NYC Elite Gymnastics <info@nycelitegym.com>",
    }]
    actions = [
        {"task": "Monitor Lucie's waitlist status for NYC Elite Gymnastics Shining Starz",
         "child": "Lucie", "deadline": date, "gmail_id": "e-wl",
         "_action_id": "a-wl"},
        {"task": "Accept NYC Elite required policies for fall gymnastics",
         "child": "Lucie", "deadline": date, "gmail_id": "e-pol",
         "_action_id": "a-pol"},
    ]
    oa, oe = s._v2_fold_camp_firstday_cross_bin(actions, events)
    titles = [e.get("title") or "" for e in oe]
    titles += [a.get("task") or a.get("title") or "" for a in oa]
    blob = " | ".join(titles)
    assert "Camp Ramapo: camp prep" not in blob, blob
    assert "Ramapo" not in blob, blob


def test_near_identical_instruction_dedupe():
    assert lg.instructions_near_identical(A6, FL_BATHING)
    assert lg.instructions_near_identical(
        "Pack 2 towels", "Pack 2 towels in a disposable bag")
    # Distinct items must NEVER be deduped.
    assert not lg.instructions_near_identical("Pack 2 towels",
                                              "Pack 2 bathing suits")
    assert not lg.instructions_near_identical(FL_ZIPLOC, SUNSCREEN)
    assert not lg.instructions_near_identical(FL_BUS, FL_BACKPACK)
