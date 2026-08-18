"""Grade-level attribution veto (default-OFF, GRADE_LEVEL_ATTRIBUTION_VETO).

Founder-reported (jpkafenbaum, real): two NYC "3K registration" emails ("Summer
registration for 3K seat at East 57th Street", "East 57th 3K Acceptance") each
addressed only "your child" — neither named a kid. The parser invented a name,
tagging the 3K events/actions to Spencer (grade -3, not enrolled) and Mason
(grade 0, K) at random. The 3K items belong to JULIAN — grade -2, the only
3K-age kid on the roster.

The veto reattributes a program-LEVEL item (3K/4K/UPK/Pre-K/K/'Nth grade') to
the ONE registered kid of that level when the tagged kid's grade contradicts the
level AND the tagged kid's name is absent from the source email (invented
personalization). If the tagged kid IS named in the source, faithful extraction
wins — the item is left untouched and the contradiction is logged.
"""
import copy

import attribution_rules as ar
from grade_utils import program_level_rank, kid_grade_rank, NOT_ENROLLED


# jp's roster. Grades are the raw children.grade INTEGERS:
#   Julian -2 (Daycare/preschool = 3K age), Mason 0 (K), Spencer -3 (not enrolled).
def _jp_roster():
    return [
        {"name": "Julian", "grade": -2},
        {"name": "Mason", "grade": 0},
        {"name": "Spencer", "grade": -3},
    ]


# The real source subjects — neither names a kid.
_SRC_3K_SEAT = {
    "subject": "Summer registration for 3K seat at East 57th Street",
    "body": "You are receiving this email because you accepted a 3K seat for "
            "your child at our East 57th Street location. Please bring your "
            "child with you to register.",
}
_SRC_ACCEPTANCE = {
    "subject": "East 57th 3K Acceptance",
    "body": "Congratulations! You have accepted a seat at the District 2 3K/"
            "Pre-K Center. Please bring your child to registration.",
}


# ---- grade_utils token/rank parsing ----

def test_program_level_rank_3k_maps_to_minus_two():
    assert program_level_rank("Complete the 3K registration packet") == -2
    assert program_level_rank("3-K Acceptance") == -2
    assert program_level_rank("Gather documents for 3K appointment") == -2


def test_program_level_rank_prek_and_4k_map_to_minus_one():
    assert program_level_rank("Pre-K welcome packet") == -1
    assert program_level_rank("4K orientation") == -1
    assert program_level_rank("UPK registration night") == -1


def test_program_level_rank_kindergarten_and_grades():
    assert program_level_rank("Kindergarten picnic") == 0
    assert program_level_rank("5th Grade Celebration") == 5
    assert program_level_rank("nothing gradey here") is None


def test_kid_grade_rank_ints_and_labels():
    assert kid_grade_rank(-2) == -2          # Julian, 3K age
    assert kid_grade_rank(0) == 0            # Mason, K
    assert kid_grade_rank(-3) == NOT_ENROLLED  # Spencer, not in school
    assert kid_grade_rank("Pre-K") == -1
    assert kid_grade_rank("Daycare or preschool") == -2
    assert kid_grade_rank("5th grade") == 5
    assert kid_grade_rank("") is None


# ---- the veto itself ----

def test_jp_3k_event_tagged_spencer_moves_to_julian():
    data = {"events": [{
        "title": "Gather required documents for Spencer's 3K registration "
                 "appointment (proof of age, immunization records)",
        "child_name": "Spencer",
        "gmail_id": "g1",
    }]}
    moved, contra = ar.apply_grade_level_attribution_veto(
        data, _jp_roster(), source_lookup={"g1": _SRC_3K_SEAT})
    assert moved == 1
    assert data["events"][0]["child_name"] == "Julian"
    assert data["events"][0]["_routing_source"] == "grade_level_veto"
    assert contra == []


def test_jp_3k_action_tagged_mason_moves_to_julian():
    data = {"action_items": [{
        "task": "Schedule and attend the East 57th Street 3K registration "
                "appointment via SignUpGenius; bring your child in person",
        "child_name": "Mason",
        "gmail_id": "g2",
    }]}
    moved, contra = ar.apply_grade_level_attribution_veto(
        data, _jp_roster(), source_lookup={"g2": _SRC_ACCEPTANCE})
    assert moved == 1
    assert data["action_items"][0]["child_name"] == "Julian"
    assert contra == []


def test_move_rewrites_invented_possessive_in_title():
    # The pill moves Spencer -> Julian AND the invented "Spencer's" in the title
    # is swapped to "Julian's" so pill and text agree.
    data = {"events": [{
        "title": "Gather required documents for Spencer's 3K registration "
                 "appointment",
        "child_name": "Spencer",
        "gmail_id": "g1",
    }]}
    moved, _ = ar.apply_grade_level_attribution_veto(
        data, _jp_roster(), source_lookup={"g1": _SRC_3K_SEAT})
    assert moved == 1
    assert data["events"][0]["child_name"] == "Julian"
    assert "Spencer" not in data["events"][0]["title"]
    assert "Julian's 3K registration" in data["events"][0]["title"]


def test_named_in_source_title_never_rewritten():
    # from-kid IS named in source -> the item is NOT moved and the title is left
    # exactly as the email said it (we never rewrite faithful extraction).
    src = {"subject": "Spencer's 3K seat",
           "body": "Spencer has accepted a 3K seat. Bring Spencer to register."}
    original = "Gather documents for Spencer's 3K registration appointment"
    data = {"events": [{"title": original, "child_name": "Spencer",
                        "gmail_id": "g3"}]}
    moved, contra = ar.apply_grade_level_attribution_veto(
        data, _jp_roster(), source_lookup={"g3": src})
    assert moved == 0
    assert data["events"][0]["title"] == original  # untouched
    assert contra and contra[0]["reason"] == "tagged_kid_named_in_source"


def test_tagged_kid_named_in_source_is_left_alone_and_logged():
    # Same 3K item, but this time the SOURCE really names Spencer -> faithful
    # extraction wins. Not moved; logged as a contradiction for QA.
    src = {"subject": "Spencer's 3K seat at East 57th",
           "body": "Spencer has accepted a 3K seat. Bring Spencer to register."}
    data = {"events": [{
        "title": "Gather documents for Spencer's 3K registration appointment",
        "child_name": "Spencer",
        "gmail_id": "g3",
    }]}
    moved, contra = ar.apply_grade_level_attribution_veto(
        data, _jp_roster(), source_lookup={"g3": src})
    assert moved == 0
    assert data["events"][0]["child_name"] == "Spencer"  # untouched
    assert len(contra) == 1
    assert contra[0]["reason"] == "tagged_kid_named_in_source"
    assert contra[0]["tagged_kid"] == "Spencer"
    assert contra[0]["matched_kid"] == "Julian"


def test_two_kids_match_level_is_ambiguous_untouched():
    # Two 3K-age kids (both grade -2) -> ambiguous, never guess.
    roster = [
        {"name": "Julian", "grade": -2},
        {"name": "Twin", "grade": -2},
        {"name": "Mason", "grade": 0},
    ]
    data = {"events": [{
        "title": "3K registration packet due",
        "child_name": "Mason",
        "gmail_id": "g1",
    }]}
    moved, contra = ar.apply_grade_level_attribution_veto(
        data, roster, source_lookup={"g1": _SRC_3K_SEAT})
    assert moved == 0
    assert data["events"][0]["child_name"] == "Mason"
    assert contra and contra[0]["reason"] == "multiple_kids_match_level"


def test_no_kid_matches_level_untouched():
    # No 3K-age kid on the roster -> nothing to route to.
    roster = [
        {"name": "Mason", "grade": 0},
        {"name": "Ella", "grade": 3},
    ]
    data = {"events": [{
        "title": "3K registration packet due",
        "child_name": "Mason",
        "gmail_id": "g1",
    }]}
    moved, contra = ar.apply_grade_level_attribution_veto(
        data, roster, source_lookup={"g1": _SRC_3K_SEAT})
    assert moved == 0
    assert data["events"][0]["child_name"] == "Mason"
    assert contra and contra[0]["reason"] == "no_kid_matches_level"


def _jp_live_roster():
    """Julian's stored grade in prod is Pre-K (-1), not daycare (-2).
    Spencer is a baby. Mason is 1st. Do not "fix" Julian's grade."""
    return [
        {"name": "Julian", "grade": -1},
        {"name": "Mason", "grade": 1},
        {"name": "Spencer", "grade": -3},
    ]


def test_live_jp_3k_on_baby_moves_to_julian_hedge():
    # We do not know if Julian is 3K or Pre-K. On Jordan's account only,
    # 3K items go to him. Title rewrite too.
    data = {"action_items": [{
        "task": "Complete and bring registration packet for Spencer's 3K "
                "enrollment",
        "child_name": "Spencer",
        "gmail_id": "g2",
    }]}
    moved, contra = ar.apply_grade_level_attribution_veto(
        data, _jp_live_roster(), source_lookup={"g2": _SRC_ACCEPTANCE},
        user_email="jpkafenbaum@gmail.com")
    assert moved == 1
    assert data["action_items"][0]["child_name"] == "Julian"
    assert "Spencer" not in data["action_items"][0]["task"]
    assert "Julian" in data["action_items"][0]["task"]
    assert contra == []


def test_same_roster_without_jp_email_does_not_move_3k():
    # The hedge is Jordan-only. Same grades, same 3K packet, other family
    # → exact-rank finds nobody → leave it. Not a fleet band fallback.
    data = {"action_items": [{
        "task": "Complete and bring registration packet for Spencer's 3K "
                "enrollment",
        "child_name": "Spencer",
        "gmail_id": "g2",
    }]}
    moved, contra = ar.apply_grade_level_attribution_veto(
        data, _jp_live_roster(), source_lookup={"g2": _SRC_ACCEPTANCE},
        user_email="someone.else@gmail.com")
    assert moved == 0
    assert data["action_items"][0]["child_name"] == "Spencer"
    assert contra and contra[0]["reason"] == "no_kid_matches_level"


def test_live_jp_prek_on_spencer_moves_to_julian():
    data = {"action_items": [{
        "task": "Book Wednesday registration slot for Spencer at Pre-K "
                "Center Midtown East",
        "child_name": "Spencer",
        "gmail_id": "g2",
    }]}
    moved, contra = ar.apply_grade_level_attribution_veto(
        data, _jp_live_roster(), source_lookup={"g2": _SRC_ACCEPTANCE})
    assert moved == 1
    assert data["action_items"][0]["child_name"] == "Julian"
    assert contra == []


def test_two_prek_kids_3k_untouched_without_hedge():
    # No exact -2 kid. Fleet rule does not pick a Pre-K sibling.
    roster = [
        {"name": "Julian", "grade": -1},
        {"name": "Louie", "grade": -1},
        {"name": "Spencer", "grade": -3},
    ]
    data = {"events": [{
        "title": "3K registration packet due",
        "child_name": "Spencer",
        "gmail_id": "g1",
    }]}
    moved, contra = ar.apply_grade_level_attribution_veto(
        data, roster, source_lookup={"g1": _SRC_3K_SEAT})
    assert moved == 0
    assert data["events"][0]["child_name"] == "Spencer"
    assert contra and contra[0]["reason"] == "no_kid_matches_level"


def test_tagged_kid_grade_matches_level_untouched():
    # A 3K item already tagged to the 3K kid -> no contradiction, no move.
    data = {"events": [{
        "title": "3K registration packet",
        "child_name": "Julian",
        "gmail_id": "g1",
    }]}
    moved, contra = ar.apply_grade_level_attribution_veto(
        data, _jp_roster(), source_lookup={"g1": _SRC_3K_SEAT})
    assert moved == 0
    assert data["events"][0]["child_name"] == "Julian"


def test_item_without_level_untouched():
    data = {"events": [{
        "title": "Bring a towel for swim lessons",
        "child_name": "Mason",
        "gmail_id": "g1",
    }]}
    moved, _ = ar.apply_grade_level_attribution_veto(
        data, _jp_roster(), source_lookup={"g1": {"subject": "x", "body": "y"}})
    assert moved == 0
    assert data["events"][0]["child_name"] == "Mason"


def test_multi_kid_and_generic_tags_out_of_scope():
    data = {"events": [
        {"title": "3K packet", "child_name": "Mason,Spencer", "gmail_id": "g1"},
        {"title": "3K packet", "child_name": "Family", "gmail_id": "g1"},
        {"title": "3K packet", "child_name": "", "gmail_id": "g1"},
    ]}
    moved, _ = ar.apply_grade_level_attribution_veto(
        data, _jp_roster(), source_lookup={"g1": _SRC_3K_SEAT})
    assert moved == 0


def test_single_kid_family_is_noop():
    data = {"events": [{
        "title": "3K packet", "child_name": "Mason", "gmail_id": "g1"}]}
    moved, _ = ar.apply_grade_level_attribution_veto(
        data, [{"name": "Mason", "grade": 0}],
        source_lookup={"g1": _SRC_3K_SEAT})
    assert moved == 0


def test_source_subject_fallback_when_no_lookup():
    # No source_lookup: the veto reads the item's stored source_subject. The
    # subject names no kid, so the move still fires (the stored-row sweep path).
    data = {"events": [{
        "title": "Gather documents for Spencer's 3K registration appointment",
        "child_name": "Spencer",
        "source_subject": "Summer registration for 3K seat at East 57th Street",
    }]}
    moved, contra = ar.apply_grade_level_attribution_veto(
        data, _jp_roster(), source_lookup=None)
    assert moved == 1
    assert data["events"][0]["child_name"] == "Julian"


def test_fail_open_on_bad_input():
    # A non-dict item must not raise.
    data = {"events": ["not a dict", {"title": "3K", "child_name": "Mason",
                                      "gmail_id": "g1"}]}
    moved, _ = ar.apply_grade_level_attribution_veto(
        data, _jp_roster(), source_lookup={"g1": _SRC_3K_SEAT})
    assert moved == 1  # the valid item still processed; the string skipped


def test_original_data_untouched_when_no_match():
    roster = [{"name": "Mason", "grade": 0}, {"name": "Ella", "grade": 3}]
    data = {"events": [{"title": "Field trip", "child_name": "Mason",
                        "gmail_id": "g1"}]}
    snapshot = copy.deepcopy(data)
    ar.apply_grade_level_attribution_veto(
        data, roster, source_lookup={"g1": {"subject": "x", "body": "y"}})
    assert data == snapshot


# ---- parser flag gating (default-OFF, GRADE_LEVEL_ATTRIBUTION_VETO) ----

def test_flag_defaults_off(monkeypatch):
    import claude_parser
    monkeypatch.delenv("GRADE_LEVEL_ATTRIBUTION_VETO", raising=False)
    assert claude_parser._grade_level_attribution_veto_enabled() is False


def test_flag_reader_truthy_values(monkeypatch):
    import claude_parser
    for val in ("1", "true", "yes", "on", "TRUE", "On"):
        monkeypatch.setenv("GRADE_LEVEL_ATTRIBUTION_VETO", val)
        assert claude_parser._grade_level_attribution_veto_enabled() is True
    for val in ("0", "false", "no", "off", ""):
        monkeypatch.setenv("GRADE_LEVEL_ATTRIBUTION_VETO", val)
        assert claude_parser._grade_level_attribution_veto_enabled() is False


def test_flag_off_is_byte_identical(monkeypatch):
    import claude_parser
    monkeypatch.delenv("GRADE_LEVEL_ATTRIBUTION_VETO", raising=False)
    # Mirror the gated wiring: flag OFF -> pass never runs -> data untouched.
    data = {"events": [{"title": "3K registration packet",
                        "child_name": "Spencer", "gmail_id": "g1"}]}
    before = copy.deepcopy(data)
    if claude_parser._grade_level_attribution_veto_enabled():
        ar.apply_grade_level_attribution_veto(
            data, _jp_roster(), source_lookup={"g1": _SRC_3K_SEAT})
    assert data == before


def test_veto_moves_pill_but_does_not_rewrite_church_name():
    # tyrrellandmichael 2026-08-17: 3rd-grade row tagged to sibling John
    # because the cathedral is in the title. Moving the pill to Caroline
    # must not paste her name over "St. John the Divine".
    roster = [
        {"name": "John", "grade": 1},
        {"name": "Caroline", "grade": 3},
    ]
    original = "3rd Grade concert at St. John the Divine"
    data = {"events": [{
        "title": original,
        "child_name": "John",
        "gmail_id": "g1",
    }]}
    src = {
        "subject": "3rd Grade concert this Sunday",
        "body": "Join us for the grade concert at the cathedral.",
    }
    moved, contra = ar.apply_grade_level_attribution_veto(
        data, roster, source_lookup={"g1": src})
    assert moved == 1
    assert data["events"][0]["child_name"] == "Caroline"
    assert data["events"][0]["title"] == original
    assert contra == []


# ---- shadow invented-name counter (log-only, no flag, no mutation) ----

def test_shadow_counts_name_absent_from_source():
    data = {"events": [{
        "title": "Gather Spencer's 3K documents",
        "child_name": "Spencer",
        "gmail_id": "g1",
    }]}
    before = copy.deepcopy(data)
    n = ar.count_invented_name_attributions(
        data, _jp_roster(), source_lookup={"g1": _SRC_3K_SEAT},
        user_label="jp@x.com")
    assert n == 1
    assert data == before  # NEVER mutates


def test_shadow_does_not_count_name_present_in_source():
    src = {"subject": "Spencer's 3K seat",
           "body": "Bring Spencer to registration."}
    data = {"events": [{"title": "3K docs", "child_name": "Spencer",
                        "gmail_id": "g1"}]}
    n = ar.count_invented_name_attributions(
        data, _jp_roster(), source_lookup={"g1": src})
    assert n == 0


def test_shadow_ignores_generic_and_multi_kid_tags():
    data = {"events": [
        {"title": "3K docs", "child_name": "Family", "gmail_id": "g1"},
        {"title": "3K docs", "child_name": "Mason,Spencer", "gmail_id": "g1"},
        {"title": "3K docs", "child_name": "", "gmail_id": "g1"},
    ]}
    n = ar.count_invented_name_attributions(
        data, _jp_roster(), source_lookup={"g1": _SRC_3K_SEAT})
    assert n == 0


def test_shadow_uses_source_subject_fallback():
    data = {"action_items": [{
        "task": "Schedule Mason's 3K appointment",
        "child_name": "Mason",
        "source_subject": "East 57th 3K Acceptance",
    }]}
    n = ar.count_invented_name_attributions(
        data, _jp_roster(), source_lookup=None)
    assert n == 1
