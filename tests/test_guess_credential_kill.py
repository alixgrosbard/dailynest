"""GUESS_NOT_A_CREDENTIAL — built 2026-08-03, KILLED before shipping.

These are KILL PINS, not feature tests. The idea was to refuse the participant
floor's `attributed_kid` credential when a row's attribution evidence is
'inferred' (a guess). Adversarial review killed it:

  1. It violates the founder's directive by construction — the mechanism IS
     "inability to attribute reduces visibility", which she ruled must never
     happen.
  2. It buys nothing against the measured disparity (family_noise ~89% of the
     gap; judge_relevance FLAT).
  3. It loses real protection, shaped against our own audience: the fulfill
     floor's context co-signal keys on \\.edu\\b, so independent-school .org
     senders (ecfs.org, dalton.org, horacemann.org) had no second net —
     suburban NYC/LA/DC private-school families exactly.

What these tests defend: the ordinary school-parent items the narrowing would
have exposed are STILL protected, and no environment variable can re-arm the
behavior. What survives from the effort is measurement only: the `evidence`
parameter (no production decision path passes it) and an observation counter.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

import pytest

import judge_consumer as jc
from test_judge_participant_floor import (
    LAURA_KIDS, LAURA_ORGS, LAURA_REAL, MEG_KIDS, MEG_ORGS, MEG_REAL)
from test_judge_consumer import _FakeDB, _SeqClient


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for f in ('GUESS_NOT_A_CREDENTIAL', 'ADULT_GUESS_UNLABEL',
              'JUDGE_PARTICIPANT_FLOOR', 'JUDGE_RELEVANCE_RAILS_ENABLED'):
        monkeypatch.delenv(f, raising=False)
    yield


# ---------------------------------------------------------------------------
# THE KILL: the flag does not exist, and setting the env var does nothing
# ---------------------------------------------------------------------------

def test_flag_helper_is_gone():
    assert not hasattr(jc, 'guess_not_a_credential_enabled')


KIDS = [{'name': 'Charlie', 'grade': '3',
         'school': 'Ethical Culture Fieldston School', 'camp': ''}]

# The measured casualties of the killed narrowing: ordinary school-parent
# items whose ONLY protection is the kid label on the row.
CASUALTIES = [
    'Label Friday lunch as LUNCH #2 and pack it separately',
    'Complete the health form',
    'Picture Day is Tuesday',
    'Sign the field trip permission slip',
    'Registration for Fall After School Programming is Open',
]


@pytest.mark.parametrize('title', CASUALTIES)
@pytest.mark.parametrize('env', [None, '1'])
def test_casualties_stay_protected_whatever_the_env_says(monkeypatch, title,
                                                         env):
    """The whole point of the kill. An .org independent-school row with a
    guessed label survives a judge drop, and no env var re-arms the
    narrowing."""
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', '1')
    if env:
        monkeypatch.setenv('GUESS_NOT_A_CREDENTIAL', env)
    db = _FakeDB()
    pd = {'events': [{'event_id': 'e1', 'title': title,
                      'child_name': 'Charlie', 'description': '',
                      'source_sender': 'office@ecfs.org',
                      '_attribution_evidence': 'inferred'}]}
    v = {'relevance': 'drop', 'audience': 'parent', 'kids': [],
         'self_sufficient': True, 'privacy_sensitive': False}
    s = jc.apply_judge(db, 'u1', pd, KIDS, _SeqClient([v]), 'm', shadow=False)
    assert s['participant_floor_kept'] == 1
    assert db.hidden == []                       # nothing hidden
    assert pd['events'] and pd['events'][0]['child_name'] == 'Charlie'


@pytest.mark.parametrize('title,child,desc,sender', LAURA_REAL + MEG_REAL)
def test_real_rows_still_protected(title, child, desc, sender):
    kids = LAURA_KIDS if (title, child, desc, sender) in LAURA_REAL else MEG_KIDS
    orgs = LAURA_ORGS if (title, child, desc, sender) in LAURA_REAL else MEG_ORGS
    assert jc.participation_reason(title, description=desc, sender=sender,
                                   kid_names=kids, child_name=child,
                                   org_names=orgs) != ''


# ---------------------------------------------------------------------------
# What survives: the measurement parameter, used by nothing that decides
# ---------------------------------------------------------------------------

def test_evidence_param_is_measurement_only_and_still_works():
    # Callers that ask the counterfactual explicitly still get it...
    assert jc.participation_reason(
        'SH91 Board Cocktails', kid_names=['Florie'], child_name='Florie',
        evidence='inferred') == ''
    # ...and the DEFAULT (what every production path uses) protects.
    assert jc.participation_reason(
        'SH91 Board Cocktails', kid_names=['Florie'],
        child_name='Florie') == 'attributed_kid'


def test_grounded_signals_are_unaffected_by_the_counterfactual():
    assert jc.participation_reason(
        "Florie's Recital Photos", kid_names=['Florie'], child_name='Florie',
        evidence='inferred') == 'kid_named'


def test_observation_counter_fires_without_changing_behavior(monkeypatch,
                                                             capsys):
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', '1')

    class _QDB(_FakeDB):
        def __init__(self):
            super().__init__()
            self.quality = []

        def log_quality_event(self, **kw):
            self.quality.append(kw)

    db = _QDB()
    pd = {'events': [{'event_id': 'e1', 'title': 'SH91 Board Cocktails',
                      'child_name': 'Charlie', 'description': '',
                      '_attribution_evidence': 'inferred'}]}
    v = {'relevance': 'drop', 'audience': 'adult', 'kids': [],
         'self_sufficient': True, 'privacy_sensitive': False}
    s = jc.apply_judge(db, 'u1', pd, KIDS, _SeqClient([v]), 'm', shadow=False)
    assert s['guess_only_protected'] == 1
    assert s['participant_floor_kept'] == 1      # counted, still KEPT
    assert db.hidden == []
    assert any(q.get('detail') == 'guess-only-protected' for q in db.quality)
    assert 'guess-only-protected' in capsys.readouterr().out


# ---------------------------------------------------------------------------
# The veto slot stays small (a veto there kills EVERY tier, incl. kid_named)
# ---------------------------------------------------------------------------

def test_adult_nonkid_veto_pattern_is_pinned_five_tokens():
    assert jc._RX_ADULT_NONKID.pattern == (
        r"\balumni\b|\broad closure\b|\broad closed\b|\blane closure\b|\bgala\b")


def test_evidence_of_reads_both_keys():
    assert jc._evidence_of({'_attribution_evidence': 'inferred'}) == 'inferred'
    assert jc._evidence_of({'attribution_evidence': 'inferred'}) == 'inferred'
    assert jc._evidence_of({}) == ''
    assert jc._evidence_of({'attribution_evidence': None}) == ''
