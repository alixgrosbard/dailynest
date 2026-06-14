"""Never-drop guard for the Tier B semantic-reconcile pass.

Anchor incident (2026-06-07): the merge step dropped Gabe's and Celina's birthday
parties (both dated that day, both correctly in the DB) from the founder's digest,
because the merge filter never checked that two events called "the same" are
actually the same real-world thing. These tests pin the two protections that make
the fold safe to re-enable:
  1. distinctive_conflict / safe_merge_group — different honorees (or week numbers,
     or begins-vs-ends) can NEVER be merged.
  2. dropped_honorees — a belt-and-suspenders check the caller uses to roll the
     whole pass back if a party vanished anyway.
"""

from reconcile_guard import distinctive_conflict, safe_merge_group, dropped_honorees
from semantic_reconciliation import reconcile_semantically


def _e(title, date=None, kid="Family"):
    return {"title": title, "date": date, "child": kid}


# --- distinctive_conflict --------------------------------------------------

def test_different_honorees_conflict():
    # The exact 2026-06-07 drop: two different parties, same day.
    assert distinctive_conflict("Gabe's birthday party", "Celina's birthday party")


def test_same_honoree_no_conflict():
    assert not distinctive_conflict(
        "Arrive at Benny's birthday party", "Wear Knicks gear to Benny's birthday party")


def test_different_week_numbers_conflict():
    assert distinctive_conflict("Week 1 Theme Day", "Week 8 Green Out")


def test_begins_vs_ends_conflict():
    assert distinctive_conflict("Camp begins", "Camp ends")


def test_vague_appointment_pair_no_conflict():
    # The legit merge the AI exists for — no distinctive markers either side.
    assert not distinctive_conflict("Appointment at the office", "Dr. Goldman 1pm checkup")


# --- safe_merge_group ------------------------------------------------------

def test_safe_merge_group_blocks_distinct_parties():
    grp = [_e("Gabe's birthday party", "2026-06-07"),
           _e("Celina's birthday party", "2026-06-07")]
    assert not safe_merge_group(grp)


def test_safe_merge_group_allows_true_duplicate():
    grp = [_e("Appointment", "2026-06-11"),
           _e("Dr. Goldman orthodontist 1pm", "2026-06-11")]
    assert safe_merge_group(grp)


def test_safe_merge_group_blocks_three_when_one_conflicts():
    grp = [_e("Appointment", "2026-06-11"),
           _e("Dr. Goldman 1pm", "2026-06-11"),
           _e("Mia's birthday party", "2026-06-11")]
    assert not safe_merge_group(grp)


# --- dropped_honorees (rollback trigger) -----------------------------------

def test_dropped_honorees_detects_vanished_party():
    before = [_e("Gabe's birthday party"), _e("Celina's birthday party")]
    after = [_e("Gabe's birthday party")]          # Celina merged away -> dropped
    assert dropped_honorees(before, after) == {"celina"}


def test_dropped_honorees_clean_when_all_present():
    before = [_e("Gabe's birthday party"), _e("Celina's birthday party")]
    after = [_e("Gabe's birthday party"), _e("Celina's birthday party")]
    assert dropped_honorees(before, after) == set()


def test_dropped_honorees_ignores_unhonored_merge():
    # A legit duplicate-appointment merge removes a row but no honoree -> no rollback.
    before = [_e("Appointment"), _e("Dr. Goldman 1pm")]
    after = [_e("Dr. Goldman 1pm")]
    assert dropped_honorees(before, after) == set()


# --- end-to-end through the live pass --------------------------------------

def _ev(title, date, child="Family", event_id=None):
    return {"title": title, "child": child, "child_name": child, "date": date,
            "start_time": date, "description": "", "activity_type": "",
            "event_id": event_id}


def _merge_stub(*title_substrs):
    """An llm_call that proposes merging the events whose titles contain the given
    substrings — i.e. the worst case the guard must survive."""
    def _call(compact):
        items = compact["items"]
        ids = []
        for sub in title_substrs:
            for it in items:
                if sub.lower() in (it.get("title") or "").lower():
                    ids.append(it["id"])
                    break
        return {"nest": [], "merge": [{"events": ids, "confidence": 0.99, "reason": ""}]}
    return _call


def test_e2e_gabe_celina_both_survive_even_when_ai_says_merge():
    # The 2026-06-07 incident, reproduced: the AI proposes merging the two parties.
    gabe = _ev("Gabe's birthday party", "2026-06-07", "Family", "E1")
    celina = _ev("Celina's birthday party", "2026-06-07", "Family", "E2")
    pd = {"events": [gabe, celina], "coming_up": [], "action_items": []}
    res = reconcile_semantically(pd, [], _merge_stub("Gabe", "Celina"))
    titles = {e["title"] for e in pd["events"]}
    assert "Gabe's birthday party" in titles
    assert "Celina's birthday party" in titles      # NOT dropped
    assert res["applied"]["merged"] == 0            # the unsafe merge was refused


def test_e2e_true_duplicate_appointment_still_merges():
    # The legit case the AI exists for must still collapse to one row.
    a = _ev("Appointment", "2026-06-11 13:00", "Mia", "E1")
    b = _ev("Dr. Goldman orthodontist", "2026-06-11 13:00", "Mia", "E2")
    pd = {"events": [a, b], "coming_up": [], "action_items": []}
    res = reconcile_semantically(pd, [], _merge_stub("Appointment", "Goldman"))
    assert res["applied"]["merged"] == 1
    assert len(pd["events"]) == 1                    # collapsed to one
    assert res["rolled_back"] is None                # no false rollback


# --------------------------------------------------------------------------- #
# N2 — authorized guard strengthening (2026-06-14): different ACTIVITY/PROGRAM
# token => different real-world camp, must not merge. P2 (same camp, worded
# differently) must STILL be allowed (canary).
# --------------------------------------------------------------------------- #
from reconcile_guard import distinctive_conflict, _program_activity


def test_program_activity_extraction():
    assert _program_activity("Summer Art Camp registration confirmed") == "art"
    assert _program_activity("Summer Sports Camp registration confirmed") == "sports"
    assert _program_activity("Soccer League sign-ups") == "soccer"
    assert _program_activity("musical theater camp starts Monday") == "theater"
    # season / generic modifier before camp is NOT an activity
    assert _program_activity("Seussical KIDS Summer Camp at PPAC") is None
    assert _program_activity("Welcome to Plymouth Performing Arts summer camp") is None
    assert _program_activity("Picture day") is None


def test_n2_different_activity_camps_conflict():
    # THE N2 fix: these two are different camps -> must conflict (block merge).
    assert distinctive_conflict("Summer Art Camp registration confirmed",
                                "Summer Sports Camp registration confirmed") is True
    assert distinctive_conflict("Soccer Camp", "Chess Camp") is True
    assert distinctive_conflict("Dance Class", "Science Class") is True


def test_p2_same_camp_worded_differently_does_not_conflict():
    # CANARY: the same camp described three ways must NOT be blocked, or P2
    # stops collapsing. (Immediate-before-camp tokens are summer/summer/theater;
    # only one is a lexicon activity, so no pair has BOTH set + different.)
    p2 = ["Seussical KIDS Summer Camp at PPAC",
          "Welcome to Plymouth Performing Arts summer camp",
          "Your child's musical theater camp starts Monday"]
    for i in range(len(p2)):
        for j in range(i + 1, len(p2)):
            assert distinctive_conflict(p2[i], p2[j]) is False, (p2[i], p2[j])


def test_same_activity_camp_still_merges():
    # Same activity before the program word -> NOT a conflict (still mergeable).
    assert distinctive_conflict("Summer Art Camp", "Art Camp welcome packet") is False


def test_existing_markers_unchanged():
    # Regression: honoree / session-number / begins-ends still conflict.
    assert distinctive_conflict("Gabe's birthday party", "Celina's birthday party") is True
    assert distinctive_conflict("Camp Ramaquois Week 1", "Camp Ramaquois Week 8") is True
    assert distinctive_conflict("Camp starts June 25", "Camp ends August 14") is True
    # and a genuine same-thing pair still passes
    assert distinctive_conflict("Spring Concert", "Spring Concert") is False
