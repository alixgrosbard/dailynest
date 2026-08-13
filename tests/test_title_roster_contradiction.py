"""TITLE_ROSTER_CONTRADICTION — the buried-kid fix (spec §3, 2026-08-03).

THE CLASS: an item's own headline may not name a set of registered kids that
excludes the kid it is labelled with. The item's own text outranks any
email-level inference. Anchor (meg.murphy07, 2026-07-31): the email "Register
Charlie and/or Louie for ECFS fall after school programs" was labelled Eddie —
the extraction model stamped Eddie at EMAIL scope and the evidence classifier
laundered the guess into 'enrolled_program' by finding "Fieldston Middle"
elsewhere in the body. Every deterministic pass was exonerated; nothing
downstream was allowed to contradict the label until this branch.

Shape: a second, weaker-frame branch inside the ONE existing override pass
(apply_title_kid_override), gated by its own default-OFF sub-flag chained to
TITLE_KID_OVERRIDE_ENABLED. Reuses _registered_names_in_text verbatim (so
_COMMON_WORD_NAMES protection comes free), the user-correction guard, and the
party-invite skip. Only ever CORRECTS a wrong specific claim, never
manufactures one (Family/Both/blank/unregistered/multi-kid labels untouched).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from attribution_rules import (
    apply_title_kid_override, PROFILE_RESOLUTION_SOURCES,
    _title_roster_contradiction_enabled)

FLAG = 'TITLE_ROSTER_CONTRADICTION'

KIDS = [{'name': 'Charlie', 'school': 'Ethical Culture Fieldston School'},
        {'name': 'Louie', 'school': 'Ethical Culture Fieldston School'},
        {'name': 'Eddie', 'school': 'Fieldston Middle'}]

ANCHOR = 'Register Charlie and/or Louie for ECFS fall after school programs'


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.delenv('CLUE_ATTRIBUTION_ENABLED', raising=False)
    yield


def test_folded_into_door_when_clue_on(monkeypatch):
    """CLUE_ATTRIBUTION_ENABLED on → this flag is a no-op alias."""
    monkeypatch.setenv(FLAG, '1')
    monkeypatch.setenv('CLUE_ATTRIBUTION_ENABLED', '1')
    assert _title_roster_contradiction_enabled() is False


def _res(actions=None, events=None):
    return {'events': list(events or []), 'action_items': list(actions or []),
            'schedule_changes': [], 'items_to_bring': []}


def _ai(task, child, **kw):
    d = {'task': task, 'child_name': child, 'deadline': '2026-09-01',
         'source_sender': 'Sheyla Ortiz Pena <sortizpena@ecfs.org>'}
    d.update(kw)
    return d


# ---------------------------------------------------------------------------
# The flag
# ---------------------------------------------------------------------------

def test_flag_default_off():
    assert _title_roster_contradiction_enabled() is False


@pytest.mark.parametrize('val', ['1', 'true', 'yes', 'on'])
def test_flag_on_values(monkeypatch, val):
    monkeypatch.setenv(FLAG, val)
    assert _title_roster_contradiction_enabled() is True


# ---------------------------------------------------------------------------
# 1. the anchor
# ---------------------------------------------------------------------------

def test_anchor_corrected_when_flag_on(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    res = _res(actions=[_ai(ANCHOR, 'Eddie')])
    assert apply_title_kid_override(res, KIDS) == 1
    it = res['action_items'][0]
    assert it['child_name'] == 'Charlie,Louie'
    assert it['child'] == 'Charlie,Louie'
    assert it['kid_resolution_source'] == 'title_roster_contradiction'
    assert it['_routing_source'] == 'title_roster_contradiction'
    assert 'old=Eddie' in it['kid_resolution_detail']


def test_anchor_untouched_when_flag_off():
    res = _res(actions=[_ai(ANCHOR, 'Eddie')])
    assert apply_title_kid_override(res, KIDS) == 0
    assert res['action_items'][0]['child_name'] == 'Eddie'


def test_provenance_value_registered():
    assert 'title_roster_contradiction' in PROFILE_RESOLUTION_SOURCES


# ---------------------------------------------------------------------------
# 1b. TWO OR MORE named kids required (narrowed 2026-08-03, adversarial
# review). Every measured len-1 firing was a FALSE POSITIVE that moved a
# CORRECT label onto a sibling, because a lone bare first name in a headline
# is usually somebody ELSE with that name.
# ---------------------------------------------------------------------------

SINGLE_NAME_FALSE_POSITIVES = [
    "RSVP to Charlie Bergman's birthday party",
    'Return the signed permission slip to Ms. Charlie Wilson',
    'Pay the deposit for the Charlie Parker jazz workshop',
    'Confirm carpool: Charlie drives Tuesday',
    'Charlie Swim Group Photos',
]


@pytest.mark.parametrize('title', SINGLE_NAME_FALSE_POSITIVES)
def test_single_named_kid_never_fires(monkeypatch, title):
    monkeypatch.setenv(FLAG, '1')
    res = _res(events=[{'title': title, 'child': 'Eddie',
                        'source_sender': 'swim@ecfs.org'}])
    assert apply_title_kid_override(res, KIDS) == 0
    assert res['events'][0]['child'] == 'Eddie'


# ---------------------------------------------------------------------------
# 2. the labelled kid IS named -> not a contradiction
# ---------------------------------------------------------------------------

def test_current_kid_also_named_is_a_noop(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    res = _res(actions=[_ai("Bring Charlie's old cleats for Eddie", 'Eddie')])
    assert apply_title_kid_override(res, KIDS) == 0
    assert res['action_items'][0]['child_name'] == 'Eddie'


# ---------------------------------------------------------------------------
# 3. Family / Both / blank / unregistered labels are never touched
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('label', ['Family', 'Both', '', 'Unknown', 'Marisol'])
def test_non_specific_or_unregistered_label_is_a_noop(monkeypatch, label):
    monkeypatch.setenv(FLAG, '1')
    res = _res(actions=[_ai(ANCHOR, label)])
    assert apply_title_kid_override(res, KIDS) == 0
    assert res['action_items'][0]['child_name'] == label


# ---------------------------------------------------------------------------
# 4. multi-kid current label -> out of scope
# ---------------------------------------------------------------------------

def test_multi_kid_label_is_a_noop(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    res = _res(actions=[_ai(ANCHOR, 'Eddie,Louie')])
    assert apply_title_kid_override(res, KIDS) == 0
    assert res['action_items'][0]['child_name'] == 'Eddie,Louie'


# ---------------------------------------------------------------------------
# 5. user-correction guard: sender domain bound to the current kid
# ---------------------------------------------------------------------------

def test_user_corrected_binding_is_a_noop(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    res = _res(actions=[_ai(ANCHOR, 'Eddie')])
    bindings = {'ecfs.org': {'eddie'}}
    assert apply_title_kid_override(res, KIDS,
                                    corrected_bindings=bindings) == 0
    assert res['action_items'][0]['child_name'] == 'Eddie'


# ---------------------------------------------------------------------------
# 6. party-invite recovery rows are skipped
# ---------------------------------------------------------------------------

def test_party_invite_recovery_is_a_noop(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    res = _res(events=[{'title': "Charlie and Louie's Bowling Party",
                        'child': 'Eddie',
                        '_recovered_from': 'party_invite',
                        'source_sender': 'invites@paperlesspost.com'}])
    assert apply_title_kid_override(res, KIDS) == 0
    assert res['events'][0]['child'] == 'Eddie'


# ---------------------------------------------------------------------------
# 7. _COMMON_WORD_NAMES protection comes free from the shared comparator
# ---------------------------------------------------------------------------

GRACE_KIDS = [{'name': 'Grace', 'school': 'PS 41'},
              {'name': 'Eddie', 'school': 'PS 41'}]


def test_common_word_name_bare_mention_never_fires(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    # "grace" as an ordinary word: never a roster claim. Pinned with a SECOND
    # real name present so the >=2 floor is not what is doing the work — the
    # _COMMON_WORD_NAMES protection has to be what abstains.
    kids = GRACE_KIDS + [{'name': 'Louie', 'school': 'PS 41'}]
    res = _res(actions=[
        _ai('Grace period ends Friday; Louie lunch balances due', 'Eddie')])
    assert apply_title_kid_override(res, kids) == 0
    assert res['action_items'][0]['child_name'] == 'Eddie'


def test_common_word_name_possessive_fires(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    # Possessive form is a real claim — but note "Grace's" is ALSO the
    # ownership frame, so the FIRST branch handles it (title_explicit), which
    # is correct and pinned here: provenance stays title_explicit.
    res = _res(actions=[_ai("Grace's recital costume due Friday", 'Eddie')])
    assert apply_title_kid_override(res, GRACE_KIDS) == 1
    it = res['action_items'][0]
    assert it['child_name'] == 'Grace'
    assert it['kid_resolution_source'] == 'title_explicit'


def test_one_frame_plus_bare_other_kid_stays_frame_branch_abstain(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    # "for Grace" frames one kid but Eddie is bare-named -> the FRAME branch's
    # others_named abstain skips the item entirely (spec: the roster branch
    # only runs on the len(frame) != 1 abstain). Pinned: no-op.
    kids = GRACE_KIDS + [{'name': 'Louie', 'school': 'PS 41'}]
    res = _res(actions=[_ai('Pack skates for Grace and Eddie', 'Louie')])
    assert apply_title_kid_override(res, kids) == 0
    assert res['action_items'][0]['child_name'] == 'Louie'


def test_two_framed_kids_fall_through_to_roster_branch(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    # TWO framed kids -> len(frame) != 1 -> the frame branch abstains and the
    # roster branch corrects: both named kids exclude the label Louie. The
    # common-word name Grace counts here only because of its "for Grace"
    # context (the shared comparator's protection).
    kids = GRACE_KIDS + [{'name': 'Louie', 'school': 'PS 41'}]
    res = _res(actions=[_ai('Pack skates for Grace and for Eddie', 'Louie')])
    assert apply_title_kid_override(res, kids) == 1
    it = res['action_items'][0]
    assert it['child_name'] == 'Grace,Eddie'
    assert it['kid_resolution_source'] == 'title_roster_contradiction'


# ---------------------------------------------------------------------------
# 8. the existing ownership-frame branch is unchanged (regression pin)
# ---------------------------------------------------------------------------

HEATHER_TITLE = ("Complete Charles's 2026-2027 Ethical Culture Authorized "
                 "Student Pickup form")
HEATHER_KIDS = [{'name': 'Charles', 'school': 'ECFS'},
                {'name': 'Luca', 'school': 'ECFS'}]


@pytest.mark.parametrize('flag_on', [False, True])
def test_ownership_frame_branch_unchanged(monkeypatch, flag_on):
    if flag_on:
        monkeypatch.setenv(FLAG, '1')
    res = _res(events=[{'title': HEATHER_TITLE, 'child': 'Luca',
                        'source_sender': 'alerts@magnushealth.com'}])
    assert apply_title_kid_override(res, HEATHER_KIDS) == 1
    it = res['events'][0]
    assert it['child_name'] == 'Charles'
    assert it['kid_resolution_source'] == 'title_explicit'


def test_both_children_named_keeps_its_single_kid_label(monkeypatch):
    """KNOWN ABSTAIN, pinned deliberately (reviewer's trace). "Consent Forms
    for Tatum Fleck and for Eleanor Fleck" labelled Eleanor reaches the
    branch (2 names) but abstains, because the labelled kid IS among them —
    there is no CONTRADICTION, only an incomplete label.

    Why abstain rather than union the label: this branch's licence is to
    CORRECT a claim the item's own text contradicts. Widening a label to the
    union would let it MANUFACTURE a claim, and the union is wrong whenever
    the second name is context rather than a second subject ("Consent form
    for Tatum, due before Eleanor's trip"). Multi-subject expansion is a
    different class and needs its own measurement, not a free ride here."""
    monkeypatch.setenv(FLAG, '1')
    kids = [{'name': 'Tatum', 'school': 'Sapling'},
            {'name': 'Eleanor', 'school': 'Sapling'},
            {'name': 'Sawyer', 'school': 'Sapling'}]
    res = _res(actions=[_ai('Consent Forms for Tatum Fleck and for '
                            'Eleanor Fleck', 'Eleanor')])
    assert apply_title_kid_override(res, kids) == 0
    assert res['action_items'][0]['child_name'] == 'Eleanor'


def test_no_names_in_title_is_a_noop(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    res = _res(actions=[_ai("Register for fall after school programs at "
                            "your child's school", 'Eddie')])
    assert apply_title_kid_override(res, KIDS) == 0
    assert res['action_items'][0]['child_name'] == 'Eddie'


def test_off_state_shadow_counter_prints_would_correct(capsys):
    res = _res(actions=[_ai(ANCHOR, 'Eddie')])
    apply_title_kid_override(res, KIDS)
    out = capsys.readouterr().out
    assert 'title-roster would-correct' in out
    assert res['action_items'][0]['child_name'] == 'Eddie'
