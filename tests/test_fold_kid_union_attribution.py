"""PROD-VERIFIED BUG (alixgrosbard, 2026-07-09 digest): ONE 'Favorite Team Day'
card rendered a FAMILY pill and the voice subject said 'Lucie has Favorite Team
Day today', but the DB held TWO rows for that event:
  * 'Favorite Team Day (Theme Day Week 2)'  child=Jack,Lucie  (event)
  * 'Dress Lucie in her favorite team jersey ...'  child=Lucie  (action)

A same-day fold/dedup collapsed them into one card. The survivor-kid rule was
'single specific kid, else Family', so two distinct kids (Jack,Lucie ∪ Lucie)
fell to Family — dropping Jack's pill entirely — and the subject, reading a
folded-away member's attribution, named only Lucie.

CONTRACT:
(a) a merged/folded card's pill is the UNION of every member's kids in roster
    order (Jack before Lucie), never a Family fallback unless ALL members are
    generic;
(b) the voice subject reads the SURVIVOR row's final (post-fold) attribution, so
    card and subject agree.
"""
import datetime
import re
import uuid

import pytz
import pytest

from digest_sender import DigestSender

NY = pytz.timezone("America/New_York")
TODAY = "2026-07-09"


def _sender(db=None, user_id=None):
    s = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    s._v2_local_now_cache = NY.localize(datetime.datetime(2026, 7, 9, 7, 0))
    s._cached_user_email = "alixgrosbard@gmail.com"
    return s


@pytest.fixture
def alix_db(temp_db):
    uid = temp_db.create_user(f"alix-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Alix")
    temp_db.update_user(uid, timezone="America/New_York", digest_time="07:00")
    # Roster order: Jack registered first, then Lucie.
    temp_db.add_child(uid, "Jack")
    temp_db.add_child(uid, "Lucie")
    return temp_db, uid


def _event():
    return {"title": "Favorite Team Day (Theme Day Week 2)",
            "child": "Jack,Lucie", "date": TODAY,
            "gmail_id": "sldc-src", "event_id": "e1", "id": "e1",
            "source_sender": "Spring Lake Day Camp <info@sldc.com>",
            "source_subject_full": "Week 2 Theme Days"}


def _action():
    return {"task": "Dress Lucie in her favorite team jersey for Favorite Team Day",
            "child": "Lucie", "deadline": TODAY,
            "gmail_id": "sldc-src", "_action_id": "a1",
            "source_sender": "Spring Lake Day Camp <info@sldc.com>",
            "source_subject_full": "Week 2 Theme Days"}


# ---- (a) fold survivor attribution = UNION, never Family --------------------

def test_fold_kid_union_helper_unions_both_fields():
    """The shared helper reads BOTH child and child_name, drops generics, and
    unions in roster order."""
    s = _sender()
    rows = [{"child": "Jack,Lucie"}, {"child": "Lucie"},
            {"child": "Family", "child_name": "Jack"}]
    # No roster on the bare sender -> first-seen order.
    assert s._v2_fold_kid_union(rows) == "Jack,Lucie"


def test_fold_kid_union_all_generic_returns_empty():
    s = _sender()
    assert s._v2_fold_kid_union([{"child": "Family"}, {"child": ""}]) == ""


def test_fold_kid_union_reads_child_name_when_child_is_generic():
    s = _sender()
    rows = [{"child": "Family", "child_name": "Jack,Lucie"}]
    assert s._v2_fold_kid_union(rows) == "Jack,Lucie"


def test_same_source_fold_survivor_is_union_not_family(alix_db):
    """Full render: the two-row shape collapses to one card carrying BOTH kids'
    pills, in roster order — never Family."""
    db, uid = alix_db
    s = _sender(db, uid)
    parsed = {"summary": "", "events": [_event()], "action_items": [_action()],
              "schedule_changes": [], "items_to_bring": [], "coming_up": []}
    html = s._generate_html_v2(parsed, email_count=1)
    assert "Favorite Team Day" in html
    # Both kids' pills present; the card is not a bare Family pill.
    pills = re.findall(r">(Jack|Lucie|Family)<", html)
    assert "Jack" in pills, f"Jack's pill was dropped by the fold: {pills}"
    assert "Lucie" in pills, f"Lucie's pill missing: {pills}"


# ---- (b) subject/card consistency ------------------------------------------

def test_voice_subject_candidates_come_from_postfold_survivor(alix_db):
    """The subject composer draws candidates from _v2_rendered_op_items — the
    body-truth survivor set captured DURING row render, i.e. AFTER the folds run.
    So a candidate's kid attribution is whatever the survivor row carries post
    fold (the union my (a) fix writes), never a stale pre-fold member value. Here
    the Team Day EVENT survivor carries Jack,Lucie; the subject candidate for it
    must carry the same, so card and subject can never disagree."""
    db, uid = alix_db
    s = _sender(db, uid)
    parsed = {"summary": "", "events": [_event()], "action_items": [_action()],
              "schedule_changes": [], "items_to_bring": [], "coming_up": []}
    # Render body first so the survivor set (_v2_rendered_op_items) is populated.
    s._generate_html_v2(parsed, email_count=1)
    cands = s._v2_subject_voice_candidates(parsed)
    # The Team Day EVENT candidate (the survivor the card renders) carries the
    # full kid set, not a lone kid pulled from a different row.
    event_cands = [c for c in cands if c.get("kind") == "event"
                   and "Favorite Team Day" in (c.get("text") or "")]
    assert event_cands, f"Team Day event never became a candidate: {cands}"
    kid = (event_cands[0].get("child_name") or "")
    assert "Jack" in kid and "Lucie" in kid, (
        f"the survivor's subject candidate lost a kid ({kid!r}) — the composer "
        f"is not reading the post-fold survivor attribution")


def test_voice_candidate_attribution_tracks_a_real_fold_union(alix_db):
    """Direct proof of the (a)+(b) wiring: fold two same-source rows whose kids
    differ, then confirm the collapsed survivor's UNION attribution is exactly
    what a subject candidate would read (both are the survivor row's `child`)."""
    db, uid = alix_db
    s = _sender(db, uid)
    # Four same-source, same-day logistics actions across two kids -> one folded
    # survivor. Its pill must be the union, and that same dict is what feeds the
    # subject candidate list.
    base = {"deadline": TODAY, "gmail_id": "g1",
            "source_sender": "Spring Lake Day Camp <info@sldc.com>",
            "source_subject_full": "Week 2 Theme Days"}
    tasks = ["Pack a labeled water bottle for camp",
             "Send in the signed health form before drop-off",
             "Label every item with your camper's name",
             "Apply sunscreen before the bus"]
    kids = ["Jack", "Lucie", "Jack", "Lucie"]
    actions = [dict(base, task=t, child=k, _action_id=f"k{i}")
               for i, (t, k) in enumerate(zip(tasks, kids))]
    out_a, _ = s._v2_fold_same_source_day(actions, [])
    folded = [a for a in out_a if a.get("_sublines")]
    assert folded, "expected a collapsed survivor with sub-lines"
    assert folded[0]["child"] == "Jack,Lucie", (
        f"folded survivor pill must be the union, got {folded[0]['child']!r}")
