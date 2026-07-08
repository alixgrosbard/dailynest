"""Camp-wide kid EXPANSION (default-OFF, CAMP_WIDE_KIDS).

Founder-reported (Jul 8, real, her own digest): the action "Dress Lucie in her
favorite team jersey, shirt, or hat for Favorite Team Day at Ramapo Country Day
Camp" was tagged Lucie ONLY — but BOTH Jack and Lucie attend Ramapo, and the
email is camp-WIDE. The parser sewed "Lucie" into the title it composed, so the
existing shared-camp fan-out (which treats a kid-named title as authoritative)
skips it. This pass reads the SOURCE email body instead: because "Lucie" does NOT
appear in the source, the personalization was invented -> expand to both siblings
and rewrite the title 'Dress Lucie in her ...' -> 'Dress Jack & Lucie in their...'.

The KEY difference from apply_shared_camp_fanout: the guard here checks the SOURCE
subject/body, not the item's own title.
"""
import copy

import attribution_rules as ar


RAMAPO_SENDER = "Ramapo Country Day Camp <office@ramapocamp.com>"

# Roster order Jack, Lucie -> expansion produces "Jack,Lucie" / "Jack & Lucie".
def _roster():
    return [
        {"name": "Jack", "camp": "Camp Ramapo"},
        {"name": "Lucie", "camp": "Camp Ramapo"},
    ]


# Source email whose body says NOTHING kid-specific (camp-wide notice). Note the
# tagged kid's name ("Lucie") is ABSENT from subject + body.
CAMP_WIDE_BODY = (
    "Hi families! This Wednesday is Favorite Team Day at Ramapo Country Day Camp. "
    "Please have your camper wear their favorite team jersey, shirt, or hat. "
    "See you at drop-off!"
)


def _lookup(body=CAMP_WIDE_BODY, subject="Favorite Team Day this Wednesday!"):
    return {"g1": {"subject": subject, "body": body}}


def _action(child="Lucie", title=None, **extra):
    it = {
        "task": None,  # actions use 'task'; use 'title' here for parity w/ founder row
        "title": title or "Dress Lucie in her favorite team jersey, shirt, or hat "
                          "for Favorite Team Day at Ramapo Country Day Camp",
        "source_sender": RAMAPO_SENDER,
        "source_subject": "Favorite Team Day this Wednesday!",
        "gmail_id": "g1",
        "child_name": child,
        "description": "",
    }
    it.pop("task")
    it.update(extra)
    return it


# ---- The exact founder shape --------------------------------------------------

def test_ramapo_theme_day_expands_and_rewrites_title():
    data = {"action_items": [_action()]}
    n = ar.apply_camp_wide_kids(data, _roster(), source_lookup=_lookup())
    assert n == 1
    it = data["action_items"][0]
    assert it["child_name"] == "Jack,Lucie"
    assert it["_routing_source"] == "camp_wide_kids"
    assert it["title"] == (
        "Dress Jack & Lucie in their favorite team jersey, shirt, or hat "
        "for Favorite Team Day at Ramapo Country Day Camp"
    )


def test_original_kid_always_retained():
    # Expansion, never a move: Lucie must still be present after expansion.
    data = {"action_items": [_action(child="Lucie")]}
    ar.apply_camp_wide_kids(data, _roster(), source_lookup=_lookup())
    kids = data["action_items"][0]["child_name"].split(",")
    assert "Lucie" in kids


# ---- KEY CHECK: kid named IN the source -> genuinely kid-specific, untouched ---

def test_kid_named_in_source_body_untouched():
    body = (
        "Hi! Lucie's swim group moves to 10am on Wednesday for Favorite Team Day. "
        "Please have Lucie wear her favorite team jersey."
    )
    data = {"action_items": [_action(child="Lucie")]}
    n = ar.apply_camp_wide_kids(
        data, _roster(),
        source_lookup={"g1": {"subject": "Lucie's swim group", "body": body}})
    assert n == 0
    assert data["action_items"][0]["child_name"] == "Lucie"
    assert data["action_items"][0]["title"].startswith("Dress Lucie")


def test_kid_named_only_in_source_subject_untouched():
    data = {"action_items": [_action(child="Lucie")]}
    n = ar.apply_camp_wide_kids(
        data, _roster(),
        source_lookup={"g1": {"subject": "A note about Lucie", "body": CAMP_WIDE_BODY}})
    assert n == 0
    assert data["action_items"][0]["child_name"] == "Lucie"


# ---- Single-enrolled-kid camp untouched ---------------------------------------

def test_single_enrolled_kid_camp_untouched():
    # Only Lucie attends Ramapo; Jack is at a different camp -> not shared.
    roster = [
        {"name": "Jack", "camp": "Camp Winaukee"},
        {"name": "Lucie", "camp": "Camp Ramapo"},
    ]
    data = {"action_items": [_action(child="Lucie")]}
    n = ar.apply_camp_wide_kids(data, roster, source_lookup=_lookup())
    assert n == 0
    assert data["action_items"][0]["child_name"] == "Lucie"


# ---- Already multi-kid -> no-op -----------------------------------------------

def test_already_multi_kid_noop():
    data = {"action_items": [_action(child="Jack,Lucie",
                                     title="Water Day at Ramapo")]}
    n = ar.apply_camp_wide_kids(data, _roster(), source_lookup=_lookup())
    assert n == 0
    assert data["action_items"][0]["child_name"] == "Jack,Lucie"


# ---- Title fallback: pills expand, title kept ---------------------------------

def test_title_name_twice_keeps_title_expands_pills():
    # Name appears twice -> ambiguous rewrite -> pills-only fallback.
    title = "Lucie needs Lucie's jersey for Favorite Team Day at Ramapo"
    data = {"action_items": [_action(child="Lucie", title=title)]}
    n = ar.apply_camp_wide_kids(data, _roster(), source_lookup=_lookup())
    assert n == 1
    it = data["action_items"][0]
    assert it["child_name"] == "Jack,Lucie"     # pills expanded
    assert it["title"] == title                  # title untouched


def test_possessive_name_in_title_keeps_title_expands_pills():
    title = "Bring Lucie's jersey for Favorite Team Day at Ramapo"
    data = {"action_items": [_action(child="Lucie", title=title)]}
    n = ar.apply_camp_wide_kids(data, _roster(), source_lookup=_lookup())
    assert n == 1
    it = data["action_items"][0]
    assert it["child_name"] == "Jack,Lucie"
    assert it["title"] == title  # possessive chain -> not rewritten


def test_title_without_kid_name_expands_pills_only():
    # A camp-wide title carrying no kid name at all: pills expand, title unchanged.
    title = "Wear a favorite team jersey for Favorite Team Day at Ramapo"
    data = {"action_items": [_action(child="Lucie", title=title)]}
    n = ar.apply_camp_wide_kids(data, _roster(), source_lookup=_lookup())
    assert n == 1
    it = data["action_items"][0]
    assert it["child_name"] == "Jack,Lucie"
    assert it["title"] == title


# ---- Non-camp sender untouched ------------------------------------------------

def test_non_camp_sender_untouched():
    it = _action(child="Lucie",
                 source_sender="PTA News <news@school.org>",
                 title="Dress Lucie for Spirit Day")
    data = {"action_items": [it]}
    n = ar.apply_camp_wide_kids(
        data, _roster(),
        source_lookup={"g1": {"subject": "Spirit Day", "body": "Wear school colors."}})
    assert n == 0
    assert data["action_items"][0]["child_name"] == "Lucie"


# ---- Roster-order canonicalization --------------------------------------------

def test_roster_order_canonicalization():
    # Reverse the roster (Lucie first) -> expansion follows roster order.
    roster = [
        {"name": "Lucie", "camp": "Camp Ramapo"},
        {"name": "Jack", "camp": "Camp Ramapo"},
    ]
    data = {"action_items": [_action(child="Jack",
                                     title="Dress Jack for Favorite Team Day at Ramapo")]}
    n = ar.apply_camp_wide_kids(data, roster, source_lookup=_lookup())
    assert n == 1
    assert data["action_items"][0]["child_name"] == "Lucie,Jack"


# ---- her/his/hers -> their/theirs pronoun mapping -----------------------------

def test_his_maps_to_their_case_preserving():
    title = "Dress Jack in his favorite jersey for Favorite Team Day at Ramapo"
    data = {"action_items": [_action(child="Jack", title=title)]}
    ar.apply_camp_wide_kids(data, _roster(), source_lookup=_lookup())
    assert data["action_items"][0]["title"] == (
        "Dress Jack & Lucie in their favorite jersey for Favorite Team Day at Ramapo"
    )


def test_capitalized_her_maps_to_their():
    title = "Lucie brings Her jersey to Favorite Team Day at Ramapo"
    data = {"action_items": [_action(child="Lucie", title=title)]}
    ar.apply_camp_wide_kids(data, _roster(), source_lookup=_lookup())
    assert data["action_items"][0]["title"] == (
        "Jack & Lucie brings Their jersey to Favorite Team Day at Ramapo"
    )


# ---- Events + schedule_changes flow the same way ------------------------------

def test_events_child_name_field():
    ev = {
        "title": "Favorite Team Day - Lucie",
        "source_sender": RAMAPO_SENDER,
        "source_subject": "Favorite Team Day",
        "gmail_id": "g1",
        "child_name": "Lucie",
    }
    data = {"events": [ev]}
    n = ar.apply_camp_wide_kids(data, _roster(), source_lookup=_lookup())
    assert n == 1
    assert data["events"][0]["child_name"] == "Jack,Lucie"


def test_schedule_change_child_field():
    sc = {
        "change": "Early pickup for Lucie",
        "source_sender": RAMAPO_SENDER,
        "source_subject": "Early pickup",
        "gmail_id": "g1",
        "child": "Lucie",   # schedule_changes use 'child', not 'child_name'
    }
    data = {"schedule_changes": [sc]}
    n = ar.apply_camp_wide_kids(data, _roster(), source_lookup=_lookup())
    assert n == 1
    assert data["schedule_changes"][0]["child"] == "Jack,Lucie"


# ---- Fail-open / no source lookup ---------------------------------------------

def test_no_source_lookup_falls_back_to_subject_only():
    # No lookup: KEY CHECK runs against the stored subject only. Subject here does
    # NOT name Lucie, camp matches via sender/subject tokens -> still expands.
    it = _action(child="Lucie", source_subject="Favorite Team Day at Ramapo")
    it["source_subject_full"] = "Favorite Team Day at Ramapo Country Day Camp"
    data = {"action_items": [it]}
    n = ar.apply_camp_wide_kids(data, _roster(), source_lookup=None)
    assert n == 1
    assert data["action_items"][0]["child_name"] == "Jack,Lucie"


def test_single_kid_family_noop():
    # A one-kid family can never camp-share.
    roster = [{"name": "Lucie", "camp": "Camp Ramapo"}]
    data = {"action_items": [_action(child="Lucie")]}
    n = ar.apply_camp_wide_kids(data, roster, source_lookup=_lookup())
    assert n == 0


def test_blank_attribution_out_of_scope():
    # This pass ONLY touches items tagged to exactly one kid. A blank/Family item
    # is the fan-out's / explicit-name's job, not ours.
    data = {"action_items": [_action(child="")]}
    n = ar.apply_camp_wide_kids(data, _roster(), source_lookup=_lookup())
    assert n == 0


# ---- Flag wiring (default-OFF) ------------------------------------------------

def test_flag_off_is_byte_identical():
    import claude_parser
    # Flag OFF -> the function is never called, so the data is untouched. Mirror
    # the gated wiring in the parser.
    data = {"action_items": [_action(child="Lucie")]}
    before = copy.deepcopy(data)
    if claude_parser._camp_wide_kids_enabled():
        ar.apply_camp_wide_kids(data, _roster(), source_lookup=_lookup())
    assert data == before


def test_flag_reader_truthy_values(monkeypatch):
    import claude_parser
    for val in ("1", "true", "yes", "on", "TRUE", "On"):
        monkeypatch.setenv("CAMP_WIDE_KIDS", val)
        assert claude_parser._camp_wide_kids_enabled() is True
    for val in ("0", "false", "no", "off", ""):
        monkeypatch.setenv("CAMP_WIDE_KIDS", val)
        assert claude_parser._camp_wide_kids_enabled() is False
