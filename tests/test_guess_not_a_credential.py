"""GUESS_NOT_A_CREDENTIAL — a rescue credential must be evidence, and
'inferred' is not evidence (spec REV 2 §9, 2026-08-03).

The class: attribution is decided at EMAIL scope and consumed at ITEM scope.
The extraction model stamps one kid per email; the evidence classifier can
launder that guess into a credential; participation_reason then treats the
label as proof of participation (`attributed_kid`) — so a guess rescues the
row the guess was stamped on. Circular.

The fix is ONE general rule, no vocabulary: `participation_reason` gains an
`evidence` parameter, and the `attributed_kid` credential is refused when the
evidence class is 'inferred' (attribution_rules.EVIDENCE_INFERRED — literally
"a guess"). Everything grounded in the item's OWN text (kid_named /
enrolled_org / program_context / marker_activity) still fires. ''/NULL is
grandfathered (legacy rows keep the credential), and the default evidence=""
keeps the two other production callers (judge_sweep, the recovery endpoint)
byte-identical without edits.

Flag: GUESS_NOT_A_CREDENTIAL, default OFF, chained to JUDGE_PARTICIPANT_FLOOR.
Direction: HIDES MORE — the show->hide set of a dry-run A/B must be
hand-inspected before any flip. The hide stays double-gated by
JUDGE_RENDER_SHADOW (nothing hides in shadow mode — pinned below).
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

import pytest

import judge_consumer as jc

# Re-use the participant-floor test harness + its REAL production tables.
from test_judge_participant_floor import (
    LAURA_KIDS, LAURA_ORGS, LAURA_REAL, MEG_KIDS, MEG_ORGS, MEG_REAL)
from test_judge_consumer import _FakeDB, _SeqClient


ALL_FLAGS = ('GUESS_NOT_A_CREDENTIAL', 'ADULT_GUESS_UNLABEL',
             'JUDGE_PARTICIPANT_FLOOR', 'JUDGE_RELEVANCE_RAILS_ENABLED',
             'JUDGE_FULFILL_FLOOR', 'JUDGE_ACTIONABLE_FLOOR')


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for f in ALL_FLAGS:
        monkeypatch.delenv(f, raising=False)
    yield


# ---------------------------------------------------------------------------
# The flag — default OFF, read at call time
# ---------------------------------------------------------------------------

def test_flag_default_off():
    assert jc.guess_not_a_credential_enabled() is False


@pytest.mark.parametrize('val', ['1', 'true', 'yes', 'on'])
def test_flag_on_values(monkeypatch, val):
    monkeypatch.setenv('GUESS_NOT_A_CREDENTIAL', val)
    assert jc.guess_not_a_credential_enabled() is True


@pytest.mark.parametrize('val', ['0', 'false', 'no', 'off', '', 'garbage'])
def test_flag_off_values(monkeypatch, val):
    monkeypatch.setenv('GUESS_NOT_A_CREDENTIAL', val)
    assert jc.guess_not_a_credential_enabled() is False


# ---------------------------------------------------------------------------
# §9.8 item 1 — evidence="" is byte-identical to today for every REAL row in
# the participant-floor tables (the default keeps legacy callers unchanged)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('title,child,desc,sender', LAURA_REAL + MEG_REAL)
def test_default_evidence_identical_to_today(title, child, desc, sender):
    kids = LAURA_KIDS if (title, child, desc, sender) in LAURA_REAL else MEG_KIDS
    orgs = LAURA_ORGS if (title, child, desc, sender) in LAURA_REAL else MEG_ORGS
    base = jc.participation_reason(title, description=desc, sender=sender,
                                   kid_names=kids, child_name=child,
                                   org_names=orgs)
    with_param = jc.participation_reason(title, description=desc, sender=sender,
                                         kid_names=kids, child_name=child,
                                         org_names=orgs, evidence="")
    assert with_param == base and base != ""


# ---------------------------------------------------------------------------
# §9.8 items 2-6 — the credential rule itself
# ---------------------------------------------------------------------------

def test_inferred_plus_registered_label_and_nothing_else_returns_empty():
    assert jc.participation_reason(
        'SH91 Board Cocktails', kid_names=['Florie'], child_name='Florie',
        evidence='inferred') == ''


def test_inferred_but_kid_named_in_title_still_fires():
    # The grounded twin: the guess is refused, the child is not.
    assert jc.participation_reason(
        "Florie's Recital Photos", kid_names=['Florie'], child_name='Florie',
        evidence='inferred') == 'kid_named'


def test_inferred_but_family_org_in_title_still_fires():
    assert jc.participation_reason(
        'Yogalates at Fieldston', kid_names=['Charlie'], child_name='Charlie',
        org_names=['Ethical Culture Fieldston School'],
        evidence='inferred') == 'enrolled_org'


@pytest.mark.parametrize('ev', ['named_in_source', 'enrolled_program',
                                'user_binding', 'single_kid_household'])
def test_grounded_evidence_keeps_the_credential(ev):
    assert jc.participation_reason(
        'SH91 Board Cocktails', kid_names=['Florie'], child_name='Florie',
        evidence=ev) == 'attributed_kid'


@pytest.mark.parametrize('ev', ['', None])
def test_null_evidence_is_grandfathered(ev):
    # Legacy rows (the largest fleet bucket) keep the credential.
    assert jc.participation_reason(
        'SH91 Board Cocktails', kid_names=['Florie'], child_name='Florie',
        evidence=ev) == 'attributed_kid'


def test_inferred_case_and_whitespace_normalized():
    assert jc.participation_reason(
        'SH91 Board Cocktails', kid_names=['Florie'], child_name='Florie',
        evidence=' Inferred ') == ''


# ---------------------------------------------------------------------------
# §9.8 item 7 — _RX_ADULT_NONKID is UNCHANGED. Pin the five-token pattern so a
# future session cannot quietly grow the veto slot into an adult word list (a
# veto there kills EVERY tier, including kid_named — the North Star direction).
# ---------------------------------------------------------------------------

def test_adult_nonkid_veto_pattern_is_pinned_five_tokens():
    assert jc._RX_ADULT_NONKID.pattern == (
        r"\balumni\b|\broad closure\b|\broad closed\b|\blane closure\b|\bgala\b")


# ---------------------------------------------------------------------------
# §9.8 item 8 — the wrong-name specimens: with evidence='inferred' every one
# loses the guessed credential; the roster-named twin keeps its grounded floor
# ---------------------------------------------------------------------------

SPECIMENS = [
    ('SH91 Board Cocktails', 'Florie'),
    ('Yogalates', 'Charlie'),
    ('Strength Training for Men over 60', 'Charlie'),
    ("Justin & Maddie's Wedding in Milan", 'Cody'),
    ("Julietta's Bridal Shower", 'Eddie'),
    ('Meet Susan Skerritt Mayoral Candidate', 'Eddie'),
]


@pytest.mark.parametrize('title,kid', SPECIMENS)
def test_specimens_lose_the_guessed_credential(title, kid):
    assert jc.participation_reason(
        title, kid_names=[kid], child_name=kid, evidence='inferred') == ''


@pytest.mark.parametrize('title,kid', SPECIMENS)
def test_specimens_keep_the_credential_when_not_inferred(title, kid):
    # Flag-OFF / legacy state: the credential still protects (byte-identity).
    assert jc.participation_reason(
        title, kid_names=[kid], child_name=kid, evidence='') == 'attributed_kid'


def test_bar_mitzvah_grounded_twin_still_floors():
    # The item's own title names the roster kid -> kid_named fires even with
    # the guess refused.
    assert jc.participation_reason(
        "Eddie's Bar Mitzvah at the JCC", kid_names=['Eddie'],
        child_name='Eddie', evidence='inferred') == 'kid_named'


def test_bar_mitzvah_gala_literal_is_prior_behavior_not_ours():
    # PRE-EXISTING behavior pin, NOT part of this change: the literal spec
    # phrase "at the JCC gala" trips the pre-existing 'gala' hard veto, so it
    # returns '' in BOTH flag states, before and after this change. The veto
    # slot is deliberately untouched (§9.1); if this is wrong it is a
    # separate, founder-visible decision about _RX_ADULT_NONKID.
    for ev in ('', 'inferred'):
        assert jc.participation_reason(
            "Eddie's Bar Mitzvah at the JCC gala", kid_names=['Eddie'],
            child_name='Eddie', evidence=ev) == ''


# ---------------------------------------------------------------------------
# §9.8 item 9 + integration — the consumer call site
# ---------------------------------------------------------------------------

def _v(rel='show', audience='parent', kids=None):
    return {'relevance': rel, 'audience': audience,
            'kids': [{'name': k, 'confidence': 0.95} for k in (kids or [])],
            'self_sufficient': True, 'privacy_sensitive': False}


KIDS = [{'name': 'Florie', 'grade': '3', 'school': 'PS 41', 'camp': ''}]


def _pd_inferred(title='SH91 Board Cocktails'):
    return {'events': [{'event_id': 'e1', 'title': title,
                        'child_name': 'Florie', 'description': '',
                        '_attribution_evidence': 'inferred'}]}


def test_flag_off_consumer_passes_default_floor_still_keeps(monkeypatch):
    # OFF = byte-identical: the guessed credential still vetoes the drop.
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', '1')
    db = _FakeDB()
    pd = _pd_inferred()
    s = jc.apply_judge(db, 'u1', pd, KIDS, _SeqClient([_v(rel='drop')]),
                       'm', shadow=False)
    assert s['participant_floor_kept'] == 1
    assert s['credential_refused'] == 0
    assert db.hidden == []
    assert pd['events'][0]['child_name'] == 'Florie'


def test_flag_on_guess_refused_drop_stands_recoverable_hide(monkeypatch):
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', '1')
    monkeypatch.setenv('GUESS_NOT_A_CREDENTIAL', '1')
    db = _FakeDB()
    pd = _pd_inferred()
    s = jc.apply_judge(db, 'u1', pd, KIDS, _SeqClient([_v(rel='drop')]),
                       'm', shadow=False)
    assert s['participant_floor_kept'] == 0
    assert s['credential_refused'] == 1
    # Recoverable hide, never a delete: mark_event_hidden w/ judge_relevance.
    assert db.hidden == [('event', 'e1', 'judge_relevance')]
    assert pd['events'] == []


def test_flag_on_grounded_signal_still_keeps(monkeypatch):
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', '1')
    monkeypatch.setenv('GUESS_NOT_A_CREDENTIAL', '1')
    db = _FakeDB()
    pd = {'events': [{'event_id': 'e1', 'title': 'Yogalates at Fieldston',
                      'child_name': 'Charlie', 'description': '',
                      '_attribution_evidence': 'inferred'}]}
    kids = [{'name': 'Charlie', 'grade': '3',
             'school': 'Ethical Culture Fieldston School', 'camp': ''}]
    s = jc.apply_judge(db, 'u1', pd, kids, _SeqClient([_v(rel='drop')]),
                       'm', shadow=False)
    assert s['participant_floor_kept'] == 1
    assert db.hidden == []
    # Drop-path keep does NOT strip the label (unlabelling is the show-path
    # A2's job, gated on the judge's adult verdict — the principled asymmetry).
    assert pd['events'][0]['child_name'] == 'Charlie'


def test_flag_on_grounded_evidence_class_keeps_credential(monkeypatch):
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', '1')
    monkeypatch.setenv('GUESS_NOT_A_CREDENTIAL', '1')
    db = _FakeDB()
    pd = {'events': [{'event_id': 'e1', 'title': 'SH91 Board Cocktails',
                      'child_name': 'Florie', 'description': '',
                      '_attribution_evidence': 'named_in_source'}]}
    s = jc.apply_judge(db, 'u1', pd, KIDS, _SeqClient([_v(rel='drop')]),
                       'm', shadow=False)
    assert s['participant_floor_kept'] == 1
    assert db.hidden == []
    assert pd['events'][0]['child_name'] == 'Florie'


def test_flag_on_null_evidence_grandfathered(monkeypatch):
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', '1')
    monkeypatch.setenv('GUESS_NOT_A_CREDENTIAL', '1')
    db = _FakeDB()
    pd = {'events': [{'event_id': 'e1', 'title': 'SH91 Board Cocktails',
                      'child_name': 'Florie', 'description': ''}]}
    s = jc.apply_judge(db, 'u1', pd, KIDS, _SeqClient([_v(rel='drop')]),
                       'm', shadow=False)
    assert s['participant_floor_kept'] == 1
    assert db.hidden == []


def test_interlock_shadow_mode_hides_nothing_even_with_flag_on(monkeypatch):
    # THE INTERLOCK: prod runs JUDGE_RENDER_SHADOW=1 -> apply_judge runs with
    # shadow=True -> the refused credential can only ever log 'would_hide'.
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', '1')
    monkeypatch.setenv('GUESS_NOT_A_CREDENTIAL', '1')
    db = _FakeDB()
    pd = _pd_inferred()
    s = jc.apply_judge(db, 'u1', pd, KIDS, _SeqClient([_v(rel='drop')]),
                       'm', shadow=True)
    assert s['credential_refused'] == 1
    assert db.hidden == []
    assert pd['events'][0]['child_name'] == 'Florie'
    assert [w['action'] for w in s['items']] == ['would_hide']


def test_evidence_of_reads_both_keys():
    assert jc._evidence_of({'_attribution_evidence': 'inferred'}) == 'inferred'
    assert jc._evidence_of({'attribution_evidence': 'inferred'}) == 'inferred'
    assert jc._evidence_of({}) == ''
    assert jc._evidence_of({'attribution_evidence': None}) == ''


def test_off_state_shadow_counter_logs_would_refuse(monkeypatch, capsys):
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', '1')

    class _QDB(_FakeDB):
        def __init__(self):
            super().__init__()
            self.quality = []

        def log_quality_event(self, **kw):
            self.quality.append(kw)

    db = _QDB()
    pd = _pd_inferred()
    jc.apply_judge(db, 'u1', pd, KIDS, _SeqClient([_v(rel='drop')]),
                   'm', shadow=False)
    out = capsys.readouterr().out
    assert 'would-refuse' in out
    assert any(q.get('detail', '').startswith('would-refuse:inferred')
               for q in db.quality)
    # And the row itself was untouched (floor still kept it).
    assert pd['events'][0]['child_name'] == 'Florie'
