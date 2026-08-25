"""AUDIENCE-FIT veto — always-on correctness floor.

A specific-kid pill whose kid the source email never named, on a row
whose audience evidence contradicts that kid, loses the name. Blank,
never a guess. The row always survives. Shared by the 1.0 parser and
the Digest 2.0 engine. Names/titles here are synthetic on purpose —
the rule is the class, not the households that reported it.
"""
import copy

import attribution_rules as ar


def _roster():
    # grade ints: Marcus 3rd grade, Dana 8th grade, Priya K.
    return [
        {"name": "Marcus", "grade": 3},
        {"name": "Dana", "grade": 8},
        {"name": "Priya", "grade": 0},
    ]


# A club email that names NO kid (the invented-personalization shape).
_SRC_CLUB = {
    "subject": "This weekend's U18 Premier fixtures",
    "body": "Match details for the U18 Premier squad are below. Arrive 45 "
            "minutes before kickoff. Both home and away jerseys.",
}

_SRC_NO_KID = {
    "subject": "League updates",
    "body": "Schedules are posted on the portal.",
}


# --------------------------------------------------------------- band parsing

def test_u_age_parses():
    assert ar._audience_age_band("Premier U18 Game vs. Athens FC") == (16, 18)
    assert ar._audience_age_band("U-12 tryouts Saturday") == (10, 12)


def test_n_and_under_parses():
    assert ar._audience_age_band("10 & Under tennis tournament") == (3, 10)
    assert ar._audience_age_band("12 and under swim meet") == (3, 12)


def test_ages_range_parses():
    assert ar._audience_age_band("Ages 6-10 fall clinic") == (6, 10)
    assert ar._audience_age_band("Camp for 3-7 yrs") == (3, 7)


def test_two_digit_team_code_is_deliberately_unparsed():
    # "17/18B" is ambiguous between birth years 2017/18 (an 8-9yo team) and
    # ages 17/18 (a U18 team). A wrong read here would CREATE the wrong-kid
    # class, so it must not parse.
    assert ar._audience_age_band("Thunder 17/18B Green Game") is None


def test_course_codes_and_big_numbers_do_not_parse():
    assert ar._audience_age_band("Room U182 orientation") is None
    assert ar._audience_age_band("Highway 20 & under construction") is None


def test_band_contradiction_has_a_one_year_grace():
    # grade 3 -> age window (7, 10). A band touching 11 is compatible.
    assert ar._band_contradicts_rank((16, 18), 3) is True
    assert ar._band_contradicts_rank((11, 12), 3) is False
    assert ar._band_contradicts_rank((3, 10), 8) is True   # 8th gr = (12,15)
    assert ar._band_contradicts_rank((6, 10), 3) is False  # fits
    assert ar._band_contradicts_rank((16, 18), None) is False


# ------------------------------------------------------- class 1: age band

def test_u18_game_on_third_grader_blanks():
    data = {"events": [{
        "title": "Marcus -- Rapids United FC U18 Premier Game vs. Athens FC",
        "child": "Marcus",
        "gmail_id": "g1",
    }]}
    blanked, details = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup={"g1": _SRC_CLUB})
    assert blanked == 1
    assert data["events"][0]["child"] == ""
    assert data["events"][0]["_routing_source"] == "audience_fit_blank"
    assert "age_band" in details[0]["reason"]
    # The invented name comes off the title too.
    assert "Marcus" not in data["events"][0]["title"]
    assert "U18 Premier Game" in data["events"][0]["title"]


def test_ten_and_under_on_eighth_grader_blanks():
    data = {"action_items": [{
        "task": "Register for the 10 & Under tennis tournament",
        "child": "Dana",
        "gmail_id": "g1",
    }]}
    blanked, _ = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup={"g1": _SRC_NO_KID})
    assert blanked == 1
    assert data["action_items"][0]["child"] == ""


def test_band_that_fits_the_kid_is_untouched():
    data = {"events": [{
        "title": "U9 Fall Festival Game",
        "child": "Marcus",     # grade 3 -> window (7,10); U9 = (7,9) fits
        "gmail_id": "g1",
    }]}
    before = copy.deepcopy(data)
    blanked, _ = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup={"g1": _SRC_NO_KID})
    assert blanked == 0
    assert data == before


def test_kid_named_in_source_is_never_touched():
    # Faithful extraction wins even over a contradicting band — same gate as
    # the grade-level veto.
    data = {"events": [{
        "title": "Rapids United FC U18 Premier Game",
        "child": "Marcus",
        "gmail_id": "g1",
    }]}
    src = {"g1": {"subject": "U18 fixtures",
                  "body": "Marcus is listed as a training player this week."}}
    before = copy.deepcopy(data)
    blanked, _ = ar.apply_audience_fit_veto(data, _roster(), source_lookup=src)
    assert blanked == 0
    assert data == before


def test_two_digit_team_code_alone_is_untouched():
    # The documented conservatism: "17/18B" alone can't prove a band.
    data = {"events": [{
        "title": "Thunder 17/18B Green Game vs. Athens FC",
        "child": "Marcus",
        "gmail_id": "g1",
    }]}
    src = {"g1": {"subject": "Tomorrow: Thunder 17/18B Green Game",
                  "body": "Game details below."}}
    before = copy.deepcopy(data)
    blanked, _ = ar.apply_audience_fit_veto(data, _roster(), source_lookup=src)
    assert blanked == 0
    assert data == before


def test_u18_in_source_subject_fires_even_when_title_says_17_18():
    # The team code stays unparsed, but the source SUBJECT saying U18 is
    # unambiguous — the exact shape of the anchor case.
    data = {"events": [{
        "title": "Thunder 17/18B Green Game vs. Athens FC",
        "child": "Marcus",
        "gmail_id": "g1",
    }]}
    src = {"g1": {"subject": "U18 Premier: Thunder 17/18B Green schedule",
                  "body": "Game details below."}}
    blanked, _ = ar.apply_audience_fit_veto(data, _roster(), source_lookup=src)
    assert blanked == 1
    assert data["events"][0]["child"] == ""


def test_unknown_grade_cannot_prove_a_contradiction():
    roster = [{"name": "Marcus", "grade": None}, {"name": "Dana", "grade": 8}]
    data = {"events": [{
        "title": "U18 Premier Game",
        "child": "Marcus",
        "gmail_id": "g1",
    }]}
    before = copy.deepcopy(data)
    blanked, _ = ar.apply_audience_fit_veto(
        data, roster, source_lookup={"g1": _SRC_NO_KID})
    assert blanked == 0
    assert data == before


def test_birth_year_pair_contradicts_a_third_grader():
    # Dynamic years so the test does not rot: a birth-year pair that makes
    # the team 17-18 years old TODAY always contradicts a 3rd grader.
    from datetime import datetime
    y = datetime.now().year
    data = {"events": [{
        "title": f"{y - 18}/{y - 17} Boys travel roster announced",
        "child": "Marcus",
        "gmail_id": "g1",
    }]}
    blanked, _ = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup={"g1": _SRC_NO_KID})
    assert blanked == 1


# ------------------------------------------ class 2: gendered recruitment

def test_register_your_daughter_on_unnamed_kid_blanks():
    data = {"action_items": [{
        "task": "Register your daughter for the Girls Try Hockey for Free "
                "clinic at the ice arena",
        "child": "Marcus",
        "gmail_id": "g1",
    }]}
    blanked, details = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup={"g1": _SRC_NO_KID})
    assert blanked == 1
    assert data["action_items"][0]["child"] == ""
    assert details[0]["reason"] == "gendered_recruitment"


def test_girls_signup_clinic_on_unnamed_kid_blanks():
    data = {"action_items": [{
        "task": "Sign up for the Fall Girls Learn to Play program",
        "child": "Marcus",
        "gmail_id": "g1",
    }]}
    blanked, _ = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup={"g1": _SRC_NO_KID})
    assert blanked == 1


def test_gender_word_without_recruitment_cue_is_untouched():
    # An enrolled girls-team newsletter for a correctly-bound kid must not
    # lose its pill: gender alone is not the tell, recruitment is.
    data = {"events": [{
        "title": "Girls varsity soccer team photo day",
        "child": "Dana",
        "gmail_id": "g1",
    }]}
    before = copy.deepcopy(data)
    blanked, _ = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup={"g1": _SRC_NO_KID})
    assert blanked == 0
    assert data == before


def test_gendered_recruitment_with_kid_named_in_source_is_untouched():
    data = {"action_items": [{
        "task": "Register your daughter for the Girls Try Hockey clinic",
        "child": "Dana",
        "gmail_id": "g1",
    }]}
    src = {"g1": {"subject": "For Dana",
                  "body": "Dana skated with us last season."}}
    before = copy.deepcopy(data)
    blanked, _ = ar.apply_audience_fit_veto(data, _roster(), source_lookup=src)
    assert blanked == 0
    assert data == before


def test_girls_signup_on_family_blast_blanks_even_if_tagged_kid_in_source():
    """Frances 2026-08-25: Girls Learn to Play tagged Anthony because
    the mailing listed every kid. Blank the pill. The row stays."""
    data = {"action_items": [{
        "task": "Register for Fall Girls Learn to Play program at "
                "Long Beach Ice Arena",
        "child": "Marcus",
        "gmail_id": "g1",
    }]}
    src = {"g1": {"subject": "Fall programs",
                  "body": "Marcus, Dana, and Priya — hockey sign-up is open."}}
    blanked, details = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup=src)
    assert blanked == 1
    assert data["action_items"][0]["child"] == ""
    assert details[0]["reason"] == "gendered_recruitment"


def test_store_floor_girls_signup_without_kid_in_title_blanks():
    data = {"action_items": [{
        "task": "Register for Fall Girls Learn to Play program",
        "child": "Marcus",
        "_from_store": True,
    }]}
    blanked, _ = ar.apply_audience_fit_veto(data, _roster())
    assert blanked == 1
    assert data["action_items"][0]["child"] == ""


def test_store_floor_girls_signup_with_kid_in_title_stays():
    data = {"action_items": [{
        "task": "Register Dana for Fall Girls Learn to Play program",
        "child": "Dana",
        "_from_store": True,
    }]}
    before = copy.deepcopy(data)
    blanked, _ = ar.apply_audience_fit_veto(data, _roster())
    assert blanked == 0
    assert data == before


def test_store_floor_age_band_still_untouched():
    """Saved homework still skips age-band without a source email."""
    data = {"events": [{
        "title": "U18 Premier Game vs. Athens FC",
        "child": "Marcus",
        "_from_store": True,
        "gmail_id": "g1",
    }]}
    before = copy.deepcopy(data)
    blanked, _ = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup={"g1": _SRC_NO_KID})
    assert blanked == 0
    assert data == before


# ---------------------------------------- class 3: sibling personalization

def test_folder_from_one_kids_class_tagged_to_brothers_blanks():
    # The take-home-folder shape: the source email is personalized to
    # exactly one registered kid (Priya, the kindergartner); the item is
    # tagged to her brothers, neither of whom the email names.
    data = {"events": [{
        "title": "Green take-home folder: reading program info + letter "
                 "study assessment",
        "child": "Marcus,Dana",
        "gmail_id": "g1",
    }]}
    src = {"g1": {"subject": "Priya's green folder came home today",
                  "body": "Please review the contents of Priya's folder and "
                          "return the signed page."}}
    blanked, details = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup=src)
    assert blanked == 1
    assert data["events"][0]["child"] == ""
    assert details[0]["reason"] == "sibling_personalization:Priya"


def test_source_naming_a_tagged_kid_is_untouched():
    data = {"events": [{
        "title": "Green take-home folder",
        "child": "Marcus,Dana",
        "gmail_id": "g1",
    }]}
    src = {"g1": {"subject": "Folder", "body": "Dana's folder is attached."}}
    before = copy.deepcopy(data)
    blanked, _ = ar.apply_audience_fit_veto(data, _roster(), source_lookup=src)
    assert blanked == 0
    assert data == before


def test_source_naming_two_other_kids_is_ambiguous_untouched():
    data = {"events": [{
        "title": "Field trip forms",
        "child": "Marcus",
        "gmail_id": "g1",
    }]}
    src = {"g1": {"subject": "Forms",
                  "body": "Dana and Priya both have forms due."}}
    before = copy.deepcopy(data)
    blanked, _ = ar.apply_audience_fit_veto(data, _roster(), source_lookup=src)
    assert blanked == 0
    assert data == before


def test_source_naming_nobody_with_no_marker_is_untouched():
    # The invented-name shadow counter's known false-positive class (a legit
    # school/keyword route where the email never names the kid) stays
    # untouched: no marker, no named sibling, no action.
    data = {"events": [{
        "title": "PTO meeting Thursday",
        "child": "Marcus",
        "gmail_id": "g1",
    }]}
    before = copy.deepcopy(data)
    blanked, _ = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup={"g1": _SRC_NO_KID})
    assert blanked == 0
    assert data == before


# ----------------------------------------------------------- hard boundaries

def test_generic_tags_are_out_of_scope():
    data = {"events": [
        {"title": "U18 Premier Game", "child": "Family", "gmail_id": "g1"},
        {"title": "U18 Premier Game", "child": "Unknown", "gmail_id": "g1"},
        {"title": "U18 Premier Game", "child": "", "gmail_id": "g1"},
    ]}
    before = copy.deepcopy(data)
    blanked, _ = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup={"g1": _SRC_CLUB})
    assert blanked == 0
    assert data == before


def test_user_written_label_is_never_touched():
    data = {"events": [{
        "title": "U18 Premier Game",
        "child": "Marcus",
        "kid_write_source": "user",
        "gmail_id": "g1",
    }]}
    before = copy.deepcopy(data)
    blanked, _ = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup={"g1": _SRC_CLUB})
    assert blanked == 0
    assert data == before


def test_conserved_store_age_band_is_never_touched():
    """Saved homework still skips age-band. Gendered recruitment on a
    leftover store row may blank the pill (Frances Girls Learn to Play)."""
    data = {"events": [{
        "title": "U18 Premier Game vs. Athens FC",
        "child": "Marcus",
        "_conserved": True,
        "gmail_id": "g1",
    }]}
    before = copy.deepcopy(data)
    blanked, _ = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup={"g1": _SRC_CLUB})
    assert blanked == 0
    assert data == before


def test_conserved_girls_signup_without_kid_in_title_blanks():
    data = {"action_items": [{
        "task": "Register your daughter for the Girls clinic",
        "child": "Marcus",
        "_conserved": True,
        "gmail_id": "g1",
    }]}
    blanked, _ = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup={"g1": _SRC_NO_KID})
    assert blanked == 1
    assert data["action_items"][0]["child"] == ""


def test_unregistered_tag_is_left_to_other_passes():
    data = {"events": [{
        "title": "U18 Premier Game",
        "child": "Zephyr",
        "gmail_id": "g1",
    }]}
    before = copy.deepcopy(data)
    blanked, _ = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup={"g1": _SRC_CLUB})
    assert blanked == 0
    assert data == before


def test_never_mutates_on_error_and_never_raises():
    blanked, details = ar.apply_audience_fit_veto(None, None)
    assert blanked == 0
    assert details == []


def test_row_always_survives_a_blank():
    data = {"events": [{
        "title": "Rapids United FC U18 Premier Game",
        "child": "Marcus",
        "gmail_id": "g1",
    }]}
    ar.apply_audience_fit_veto(data, _roster(),
                               source_lookup={"g1": _SRC_CLUB})
    assert len(data["events"]) == 1, "the veto blanks pills, never rows"


# ----------------------------------------------------- title neutral strip

def test_strip_invented_name_possessive():
    assert ar.strip_invented_name_to_neutral(
        "Marcus's Rapids United U18 Game", "Marcus") == \
        "Rapids United U18 Game"


def test_strip_invented_name_prefix():
    assert ar.strip_invented_name_to_neutral(
        "Marcus -- Rapids United U18 Game", "Marcus") == \
        "Rapids United U18 Game"


def test_strip_keeps_honorific_place_names():
    out = ar.strip_invented_name_to_neutral(
        "St. John the Divine choir rehearsal", "John")
    assert out == "St. John the Divine choir rehearsal"


def test_strip_never_returns_empty():
    assert ar.strip_invented_name_to_neutral("Marcus", "Marcus") == "Marcus"


# ------------------------------------------------------------- always-on floor

def test_no_kill_switch():
    import claude_parser
    assert not hasattr(claude_parser, '_audience_fit_veto_enabled')


def test_oneshot_engine_blanks_without_any_flag(monkeypatch):
    # The rule is a floor, not a dark switch: even with every related
    # env var unset, Digest 2.0's post-brief pass takes the name off.
    for key in ('AUDIENCE_FIT_VETO', 'GRADE_LEVEL_ATTRIBUTION_VETO'):
        monkeypatch.delenv(key, raising=False)
    import oneshot_digest
    parsed = {"events": [{
        "title": "Marcus -- Rapids United U18 Game",
        "child": "Marcus",
        "gmail_id": "g1",
    }]}
    children = [
        {"name": "Marcus", "grade": 3},
        {"name": "Dana", "grade": 8},
    ]
    emails = [{"id": "g1", "subject": "This weekend's U18 Premier fixtures",
               "body": "Arrive 45 minutes before kickoff."}]
    oneshot_digest._apply_oneshot_attribution_fixes(parsed, children, emails)
    assert parsed["events"][0]["child"] == ""
    assert "Marcus" not in parsed["events"][0]["title"]


def test_oneshot_engine_blanks_store_girls_signup(monkeypatch):
    """Digest 2.0 seeds leftover store rows, then this pass. A girls
    signup tagged to a boy must lose the pill and keep the row."""
    for key in ('AUDIENCE_FIT_VETO', 'GRADE_LEVEL_ATTRIBUTION_VETO'):
        monkeypatch.delenv(key, raising=False)
    import oneshot_digest
    parsed = {"action_items": [{
        "task": "Register for Fall Girls Learn to Play program at "
                "Long Beach Ice Arena",
        "child": "Marcus",
        "_from_store": True,
    }]}
    children = [
        {"name": "Marcus", "grade": 3},
        {"name": "Dana", "grade": 8},
    ]
    oneshot_digest._apply_oneshot_attribution_fixes(parsed, children, [])
    assert parsed["action_items"][0]["child"] == ""
    assert parsed["action_items"][0]["_audience_fit_reason"] == (
        "gendered_recruitment")
    assert len(parsed["action_items"]) == 1


def test_oneshot_engine_blanks_family_blast_girls_signup(monkeypatch):
    """A family blast naming every kid is not faithful extraction of
    the tagged boy onto a girls signup."""
    for key in ('AUDIENCE_FIT_VETO', 'GRADE_LEVEL_ATTRIBUTION_VETO'):
        monkeypatch.delenv(key, raising=False)
    import oneshot_digest
    parsed = {"action_items": [{
        "task": "Register for Fall Girls Learn to Play program at "
                "Long Beach Ice Arena",
        "child": "Marcus",
        "gmail_id": "g1",
    }]}
    children = [
        {"name": "Marcus", "grade": 3},
        {"name": "Dana", "grade": 8},
        {"name": "Priya", "grade": 0},
    ]
    emails = [{"id": "g1", "subject": "Fall programs",
               "body": "Marcus, Dana, and Priya — hockey sign-up is open."}]
    oneshot_digest._apply_oneshot_attribution_fixes(parsed, children, emails)
    assert parsed["action_items"][0]["child"] == ""
    assert len(parsed["action_items"]) == 1


def test_register_your_daughter_in_the_email_body_blanks():
    # The ask often lives in the greeting, not the extracted title.
    data = {"action_items": [{
        "task": "Hockey clinic at the ice arena",
        "child": "Marcus",
        "gmail_id": "g1",
    }]}
    src = {"g1": {
        "subject": "Try Hockey for Free",
        "body": "Parents: register your daughter this Saturday at the rink.",
    }}
    blanked, details = ar.apply_audience_fit_veto(
        data, _roster(), source_lookup=src)
    assert blanked == 1
    assert data["action_items"][0]["child"] == ""
    assert details[0]["reason"] == "gendered_recruitment"
