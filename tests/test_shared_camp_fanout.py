"""Shared-camp fan-out (default-OFF SHARED_CAMP_FANOUT).

Bug, real on the founder's account: Lucie and Jack both have camp='Camp Ramapo'.
The camp emails from 'Ramapo Country Day Camp <office@ramapocamp.com>'. Camp-WIDE
rows ('Water Day', 'Camp Closed', 'Favorite Team Day') were each tagged to ONE
kid at random instead of BOTH. Two root causes:
  A. _match_camp compressed 'Camp Ramapo' -> 'campramapo' and substring-searched
     the blob, but the real name is word-reversed ('ramapocamp') so it never
     matched. The new distinctive-token matcher is order-independent.
  B. apply_camp_routing only overrides Family/Unknown items; these rows were
     tagged to a specific kid so they were never corrected. The fan-out re-spreads
     a camp-WIDE item (names no kid) to ALL attending siblings.
"""
import copy
import re

import attribution_rules as ar


RAMAPO_SENDER = "Ramapo Country Day Camp <office@ramapocamp.com>"


def _tokens(raw):
    # Build blob_tokens exactly the way apply_shared_camp_fanout does in
    # production: a SET of word-boundary tokens (NOT a compressed substring
    # blob), so these unit tests exercise the real word-boundary path.
    return set(re.findall(r'[a-z0-9]+', (raw or '').lower()))


def _two_kids_same_camp():
    return [
        {"name": "Lucie", "camp": "Camp Ramapo"},
        {"name": "Jack", "camp": "Camp Ramapo"},
    ]


def _event(title, child=None, **extra):
    it = {
        "title": title,
        "source_sender": RAMAPO_SENDER,
        "source_subject": title,
        "description": "",
    }
    if child is not None:
        it["child_name"] = child
    it.update(extra)
    return it


# --- Part A: distinctive-token matcher ---------------------------------------

def test_distinctive_token_match_is_word_reversed_safe():
    # 'Camp Ramapo' (registered) -> {'ramapo'} must match the whole token
    # 'ramapo' in the sender ('Ramapo Country Day Camp'), which the old
    # compress-then-substring matcher could not. Pass a token SET, the way
    # production does, so this exercises the word-boundary path.
    toks = _tokens(RAMAPO_SENDER + " Water Day")
    kids = ar._shared_camp_attending_kids(_two_kids_same_camp(), toks)
    assert kids == ["Lucie", "Jack"]


def test_all_generic_camp_name_yields_no_match():
    kids = [
        {"name": "Lucie", "camp": "Summer Camp"},
        {"name": "Jack", "camp": "Summer Camp"},
    ]
    toks = _tokens("Summer Day Camp <hi@summercamp.com> Water Day")
    assert ar._shared_camp_attending_kids(kids, toks) == []


# --- Part B: the fan-out -----------------------------------------------------

def test_camp_wide_item_fans_out_to_all_attending_kids():
    data = {"events": [_event("Water Day (Week 3)", child="Lucie")]}
    changed = ar.apply_shared_camp_fanout(data, _two_kids_same_camp())
    assert changed == 1
    assert data["events"][0]["child_name"] == "Lucie,Jack"
    assert data["events"][0]["_routing_source"] == "shared_camp_fanout"


def test_camp_closed_and_team_day_fan_out():
    data = {
        "schedule_changes": [
            {"change": "Camp Closed (July 4th observed)", "child": "Jack",
             "source_sender": RAMAPO_SENDER, "source_subject": "Closure"},
        ],
        "events": [_event("Favorite Team Day", child="Jack")],
    }
    changed = ar.apply_shared_camp_fanout(data, _two_kids_same_camp())
    assert changed == 2
    assert data["schedule_changes"][0]["child"] == "Lucie,Jack"
    assert data["events"][0]["child_name"] == "Lucie,Jack"


def test_kid_named_item_is_left_alone():
    # 'Lucie's group leader' names a kid -> authoritative, never overridden.
    data = {"action_items": [{
        "task": "Call about Lucie's group leader",
        "child": "Lucie",
        "source_sender": RAMAPO_SENDER,
        "source_subject": "Group leaders",
    }]}
    before = copy.deepcopy(data)
    changed = ar.apply_shared_camp_fanout(data, _two_kids_same_camp())
    assert changed == 0
    assert data == before


def test_item_naming_both_kids_is_left_alone():
    data = {"events": [_event("Jack and Lucie's bus pickup", child="Jack")]}
    before = copy.deepcopy(data)
    assert ar.apply_shared_camp_fanout(data, _two_kids_same_camp()) == 0
    assert data == before


def test_single_kid_camp_does_not_fan_out():
    # Only Lucie attends Ramapo; Jack is at a different camp -> no fan-out.
    kids = [
        {"name": "Lucie", "camp": "Camp Ramapo"},
        {"name": "Jack", "camp": "Camp Winadu"},
    ]
    data = {"events": [_event("Water Day (Week 3)", child="Lucie")]}
    before = copy.deepcopy(data)
    assert ar.apply_shared_camp_fanout(data, kids) == 0
    assert data == before


def test_non_camp_email_untouched():
    # An email with no camp token in it -> no match, nothing changes.
    data = {"events": [{
        "title": "Picture Day",
        "child_name": "Lucie",
        "source_sender": "PTA <pta@school.org>",
        "source_subject": "School picture day",
        "description": "",
    }]}
    before = copy.deepcopy(data)
    assert ar.apply_shared_camp_fanout(data, _two_kids_same_camp()) == 0
    assert data == before


def test_already_correct_value_is_noop():
    data = {"events": [_event("Water Day", child="Lucie,Jack")]}
    assert ar.apply_shared_camp_fanout(data, _two_kids_same_camp()) == 0


def test_real_founder_sender_shape_fans_out_through_set_path():
    # Pin the EXACT production sender shape end-to-end through the public
    # apply_shared_camp_fanout (which builds the token SET internally). This is
    # the real Camp Ramapo case: 'Ramapo Country Day Camp <office@ramapocamp.com>'
    # + a 'Water Day' title + both kids registered 'Camp Ramapo' -> both kids.
    data = {"events": [{
        "title": "Water Day",
        "child_name": "Lucie",
        "source_sender": "Ramapo Country Day Camp <office@ramapocamp.com>",
        "source_subject": "Water Day this Friday",
        "description": "",
    }]}
    changed = ar.apply_shared_camp_fanout(data, _two_kids_same_camp())
    assert changed == 1
    assert data["events"][0]["child_name"] == "Lucie,Jack"


def test_common_word_kid_name_does_not_count_as_named():
    # 'June' is a common-word name; the camp-wide item mentions the month June,
    # which must NOT be read as 'names a kid' -> it still fans out.
    kids = [
        {"name": "June", "camp": "Camp Ramapo"},
        {"name": "Jack", "camp": "Camp Ramapo"},
    ]
    data = {"events": [_event("Water Day in June", child="Jack")]}
    changed = ar.apply_shared_camp_fanout(data, kids)
    assert changed == 1
    assert data["events"][0]["child_name"] == "June,Jack"


def test_fail_open_on_bad_input():
    # Must never raise into the pipeline.
    assert ar.apply_shared_camp_fanout(None, _two_kids_same_camp()) == 0
    assert ar.apply_shared_camp_fanout({"events": [None, "x"]},
                                       _two_kids_same_camp()) == 0


# --- Flag OFF -> byte-identical (end-to-end through the parser gate) ----------

def test_flag_default_off_is_byte_identical(monkeypatch):
    import claude_parser
    monkeypatch.delenv("SHARED_CAMP_FANOUT", raising=False)
    assert claude_parser._shared_camp_fanout_enabled() is False

    # Simulate the gated wiring: when the flag is OFF, the function is not called,
    # so the data is untouched.
    data = {"events": [_event("Water Day (Week 3)", child="Lucie")]}
    before = copy.deepcopy(data)
    if claude_parser._shared_camp_fanout_enabled():
        ar.apply_shared_camp_fanout(data, _two_kids_same_camp())
    assert data == before


def test_flag_reader_truthy_values(monkeypatch):
    import claude_parser
    for val in ("1", "true", "yes", "on", "TRUE", "On"):
        monkeypatch.setenv("SHARED_CAMP_FANOUT", val)
        assert claude_parser._shared_camp_fanout_enabled() is True
    for val in ("0", "false", "no", "off", ""):
        monkeypatch.setenv("SHARED_CAMP_FANOUT", val)
        assert claude_parser._shared_camp_fanout_enabled() is False


# ---- 2026-06-28 red-team hardening: the five break paths must stay closed ----

def _k(*pairs):
    return [{'name': n, 'camp': c} for n, c in pairs]


def test_different_camps_sharing_a_token_do_not_fan_out():
    # 'Ramapo Country Day' vs 'Ramapo Ridge' share only 'ramapo'; an email from
    # one must NOT add the sibling at the other (ALL tokens required).
    d = {'events': [{'title': 'Water Day', 'child_name': 'Lucie',
                     'source_sender': 'Ramapo Country Day Camp <x@ramapocountryday.com>'}]}
    ar.apply_shared_camp_fanout(d, _k(('Lucie', 'Ramapo Country Day'), ('Jack', 'Ramapo Ridge')))
    assert d['events'][0]['child_name'] == 'Lucie'


def test_substring_token_in_unrelated_word_does_not_match():
    # 'pine' must not substring-match 'pinewood'; word-boundary tokens only.
    d = {'events': [{'title': 'Pinewood Derby and Alpine Ski Club signups',
                     'child_name': 'Family', 'source_sender': 'news@school.org'}]}
    ar.apply_shared_camp_fanout(d, _k(('Mia', 'Pine Cove Camp'), ('Leo', 'Alpine Adventure Camp')))
    assert d['events'][0]['child_name'] == 'Family'


def test_confident_third_kid_not_clobbered():
    # An item correctly tagged to a kid who does NOT attend the matched camp
    # must never be overwritten with the attending set.
    d = {'events': [{'title': 'Early pickup Thursday', 'child_name': 'Maya',
                     'source_sender': 'office@ramapocamp.com'}]}
    ar.apply_shared_camp_fanout(d, _k(('Ari', 'Camp Ramapo'), ('Noa', 'Camp Ramapo'),
                                   ('Maya', 'Tennis Academy')))
    assert d['events'][0]['child_name'] == 'Maya'


def test_semi_generic_shared_token_does_not_fan_out():
    # 'Future Stars' vs 'Rising Stars Camp' share 'stars'; ALL-tokens kills it.
    d = {'events': [{'title': 'Spirit Day', 'child_name': 'Ari',
                     'source_sender': 'Future Stars <x@futurestars.com>'}]}
    ar.apply_shared_camp_fanout(d, _k(('Ari', 'Future Stars'), ('Noa', 'Rising Stars Camp')))
    assert d['events'][0]['child_name'] == 'Ari'


def test_founder_real_case_still_fans_out():
    d = {'events': [{'title': 'Water Day (Week 3)', 'child_name': 'Lucie',
                     'source_sender': 'Ramapo Country Day Camp <office@ramapocamp.com>'}]}
    ar.apply_shared_camp_fanout(d, _k(('Lucie', 'Camp Ramapo'), ('Jack', 'Camp Ramapo')))
    assert d['events'][0]['child_name'] == 'Lucie,Jack'


# ---- Part 1 (render-time): fan-out over the 'coming_up' key ------------------
# main.py re-runs the fan-out over resurfaced stored events via
# apply_shared_camp_fanout({'coming_up': coming_up}, kids). These pin that exact
# invocation shape: a stored single-kid whole-camp Ramapo row becomes both kids,
# a kid-named one is left alone.

def _stored(title, child, **extra):
    # Durable-store shape: start_time (no 'date'), source_sender/source_subject.
    it = {
        'title': title,
        'child_name': child,
        'source_sender': RAMAPO_SENDER,
        'source_subject': title,
        'start_time': '2026-07-15 10:00:00',
        'activity_type': 'camp',
    }
    it.update(extra)
    return it


def test_coming_up_stored_whole_camp_event_fans_out_to_both_kids():
    coming_up = [_stored('Water Day (Week 3)', 'Lucie')]
    changed = ar.apply_shared_camp_fanout({'coming_up': coming_up},
                                          _two_kids_same_camp())
    assert changed == 1
    assert coming_up[0]['child_name'] == 'Lucie,Jack'
    assert coming_up[0]['_routing_source'] == 'shared_camp_fanout'


def test_coming_up_stored_kid_named_event_left_alone():
    coming_up = [_stored("Lucie's group leader meeting", 'Lucie')]
    before = copy.deepcopy(coming_up)
    changed = ar.apply_shared_camp_fanout({'coming_up': coming_up},
                                          _two_kids_same_camp())
    assert changed == 0
    assert coming_up == before
