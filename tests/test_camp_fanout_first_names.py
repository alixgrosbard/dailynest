"""Camp-fanout must emit FIRST names, matching apply_explicit_name_attribution.

apply_explicit_name_attribution routes via _registered_first_names (first names
only), but _shared_camp_attending_kids used to emit FULL roster names. When the
roster stores full names ("Jack Smith", "Lucie Smith"), the two paths produced
different multi-kid child_name formats. Align camp-fanout to first names so all
multi-kid values share one format; preserve roster order and dedup.
"""
import re

import attribution_rules as ar


RAMAPO_SENDER = "Ramapo Country Day Camp <office@ramapocamp.com>"


def _tokens(raw):
    return set(re.findall(r'[a-z0-9]+', (raw or '').lower()))


def _full_name_roster():
    return [
        {"name": "Lucie Smith", "camp": "Camp Ramapo"},
        {"name": "Jack Smith", "camp": "Camp Ramapo"},
    ]


def test_attending_kids_emit_first_names_from_full_roster():
    toks = _tokens(RAMAPO_SENDER + " Water Day")
    kids = ar._shared_camp_attending_kids(_full_name_roster(), toks)
    assert kids == ["Lucie", "Jack"]  # first names, roster order


def test_fanout_value_is_first_names_only():
    data = {"events": [{
        "title": "Water Day (Week 3)",
        "source_sender": RAMAPO_SENDER,
        "source_subject": "Water Day (Week 3)",
        "description": "",
        "child_name": "Lucie",
    }]}
    changed = ar.apply_shared_camp_fanout(data, _full_name_roster())
    assert changed == 1
    assert data["events"][0]["child_name"] == "Lucie,Jack"


def test_first_name_dedup_when_siblings_share_first_name():
    # Two kids named "Jack" on the roster collapse to a single "Jack" token.
    roster = [
        {"name": "Jack Smith", "camp": "Camp Ramapo"},
        {"name": "Jack Jones", "camp": "Camp Ramapo"},
        {"name": "Lucie Smith", "camp": "Camp Ramapo"},
    ]
    toks = _tokens(RAMAPO_SENDER + " Water Day")
    assert ar._shared_camp_attending_kids(roster, toks) == ["Jack", "Lucie"]


def test_already_correct_first_name_value_is_noop():
    # The dedup/no-op guard still fires when the value already matches.
    data = {"events": [{
        "title": "Water Day",
        "source_sender": RAMAPO_SENDER,
        "source_subject": "Water Day",
        "description": "",
        "child_name": "Lucie,Jack",
    }]}
    changed = ar.apply_shared_camp_fanout(data, _full_name_roster())
    assert changed == 0
    assert data["events"][0]["child_name"] == "Lucie,Jack"


def test_single_word_roster_unchanged():
    # Names already stored as first names are byte-identical to before.
    roster = [
        {"name": "Lucie", "camp": "Camp Ramapo"},
        {"name": "Jack", "camp": "Camp Ramapo"},
    ]
    toks = _tokens(RAMAPO_SENDER + " Water Day")
    assert ar._shared_camp_attending_kids(roster, toks) == ["Lucie", "Jack"]
