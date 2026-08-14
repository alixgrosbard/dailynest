"""CLUE_ATTRIBUTION_ENABLED — unique breadcrumbs, unlabeled if unknown.

Last persist-time writer of a kid pill. Three pins from the 2026-08-13
Meg/Becky digest read + the Google picnic gold example:

  1. Headline names 2+ registered kids -> those kids. A sibling who is
     NOT in the headline is replaced, never kept (Sawyer: Eddie on
     Charlie+Louie).
  2. Grade band in this email uniquely identifies one registered kid
     -> that kid (picnic: Pre-K + Kindergarten -> Lucie, not Jack).
     Two kids in the band -> leave unlabeled.
  3. Shared school domain is not a clue. Flag OFF is never invoked
     (parser wraps the call in enabled()).

Not a scanner tier. Catalog-hide strings are Meg/Becky retro only.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import clue_attribution as clue


FLAG = 'CLUE_ATTRIBUTION_ENABLED'

MEG_KIDS = [
    {'name': 'Charlie', 'current_grade': '3rd', 'grade': 3,
     'school': 'Ethical Culture Fieldston School'},
    {'name': 'Louie', 'current_grade': 'Kindergarten', 'grade': 0,
     'school': 'Ethical Culture Fieldston School'},
    {'name': 'Eddie', 'current_grade': '6th', 'grade': 6,
     'school': 'Fieldston Middle'},
]

PICNIC_KIDS = [
    {'name': 'Lucie', 'current_grade': 'Pre-K', 'grade': -1},
    {'name': 'Jack', 'current_grade': '1st', 'grade': 1},
]

SAWYER = 'Register Charlie and/or Louie for ECFS fall after school programs'
PICNIC_BLOB = (
    'Welcome Picnic. Dear Pre-K and Kindergarten Families, '
    'Tuesday September 8 5-6:30pm Sheep Meadow.'
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    yield


def test_flag_default_off():
    assert clue.enabled() is False


@pytest.mark.parametrize('val', ['1', 'true', 'yes', 'on'])
def test_flag_on_values(monkeypatch, val):
    monkeypatch.setenv(FLAG, val)
    assert clue.enabled() is True


def test_parser_only_calls_when_enabled():
    """OFF = byte-identical: the parser never invokes apply_to_parsed."""
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / 'claude_parser.py'
    text = src.read_text()
    assert 'if _clue.enabled():' in text
    assert '_clue.apply_to_parsed(' in text
    on_idx = text.find('if _clue.enabled():')
    call_idx = text.find('_clue.apply_to_parsed(')
    assert on_idx != -1 and call_idx > on_idx


def test_sawyer_eddie_becomes_charlie_louie():
    it = {'title': SAWYER, 'child': 'Eddie', 'child_name': 'Eddie'}
    src = clue.apply_to_item(it, MEG_KIDS)
    assert src == 'clue_title_contradiction'
    assert it['child'] == 'Charlie,Louie'
    assert 'Eddie' not in it['child']


def test_sawyer_family_fills_named_kids():
    it = {'task': SAWYER, 'child_name': 'Family'}
    src = clue.apply_to_item(it, MEG_KIDS)
    assert src == 'clue_title_names'
    assert it['child_name'] == 'Charlie,Louie'


def test_sawyer_already_correct_is_noop():
    it = {'title': SAWYER, 'child': 'Charlie,Louie'}
    assert clue.apply_to_item(it, MEG_KIDS) is None
    assert it['child'] == 'Charlie,Louie'


def test_picnic_prek_and_k_resolves_lucie_not_jack():
    it = {
        'title': 'Welcome Picnic',
        'description': PICNIC_BLOB,
        'child': 'Unknown',
    }
    src = clue.apply_to_item(it, PICNIC_KIDS)
    assert src == 'clue_grade'
    assert it['child'] == 'Lucie'


def test_picnic_kindergarten_families_does_not_match_prek_kid():
    """Current stored grade must sit in the named band. Pre-K is not K."""
    it = {
        'title': 'Welcome Picnic',
        'description': 'Dear Kindergarten Families, Tuesday at Sheep Meadow.',
        'child': 'Unknown',
    }
    assert clue.apply_to_item(it, PICNIC_KIDS) == 'blank'
    assert it['child'] == ''
    assert it['door_kid_source'] == 'blank'


def test_two_kids_in_grade_band_stays_unlabeled():
    kids = [
        {'name': 'Lucie', 'current_grade': 'Pre-K', 'grade': -1},
        {'name': 'Jack', 'current_grade': 'Kindergarten', 'grade': 0},
    ]
    it = {
        'title': 'Welcome Picnic',
        'description': PICNIC_BLOB,
        'child': 'Unknown',
    }
    assert clue.apply_to_item(it, kids) == 'blank'
    assert it['child'] == ''
    assert it['door_kid_source'] == 'blank'


def test_shared_school_domain_is_not_a_clue():
    """No unique clue → blank the promoter's guessed sibling."""
    it = {
        'title': 'ECFS weekly newsletter',
        'description': 'From Ethical Culture Fieldston School. See ecfs.org.',
        'source_subject': 'News from ECFS',
        'child': 'Eddie',
    }
    assert clue.apply_to_item(it, MEG_KIDS) == 'blank'
    assert it['child'] == ''
    assert it['door_kid_source'] == 'blank'


def test_single_named_headline_is_not_stolen_by_grade_band():
    it = {
        'title': "Charlie's soccer tryout",
        'description': 'Dear Kindergarten Families',
        'child': 'Charlie',
    }
    assert clue.apply_to_item(it, MEG_KIDS) is None
    assert it['child'] == 'Charlie'


def test_apply_to_parsed_counts_changes():
    parsed = {
        'events': [],
        'action_items': [{'task': SAWYER, 'child': 'Eddie'}],
    }
    n = clue.apply_to_parsed(parsed, MEG_KIDS)
    assert n == 1
    assert parsed['action_items'][0]['child'] == 'Charlie,Louie'

    picnic = {
        'events': [{'title': 'Welcome Picnic',
                    'description': PICNIC_BLOB, 'child': 'Unknown'}],
        'action_items': [],
    }
    n2 = clue.apply_to_parsed(picnic, PICNIC_KIDS)
    assert n2 == 1
    assert picnic['events'][0]['child'] == 'Lucie'


def test_party_invite_is_skipped():
    it = {'title': SAWYER, 'child': 'Eddie',
          '_recovered_from': 'party_invite'}
    assert clue.apply_to_item(it, MEG_KIDS) is None
    assert it['child'] == 'Eddie'


def test_catalog_hide_nory_meg():
    assert clue.catalog_hide_reason(
        'meg.murphy07@gmail.com',
        'NORY Explorers Week 3 (Boston & NYC)') == 'family_noise'


def test_catalog_hide_ecfs_survey_meg():
    assert clue.catalog_hide_reason(
        'meg.murphy07@gmail.com',
        'Complete Summer at ECFS feedback survey') == 'family_noise'


def test_catalog_hide_raebo_meg():
    assert clue.catalog_hide_reason(
        'meg.murphy07@gmail.com',
        "Raebo's Rooftop Bar & Grille Summerfest 2.0") == 'family_noise'


def test_catalog_unlabel_gyfl_on_millie_only():
    assert clue.catalog_hide_reason(
        'beckykatzdavis@gmail.com',
        'GYFL Flag Football - Week 1', 'Millie') == 'unlabel'
    assert clue.catalog_hide_reason(
        'beckykatzdavis@gmail.com',
        'GYFL Flag Football - Week 1', 'Oliver') is None


def test_catalog_does_not_touch_fencing():
    assert clue.catalog_hide_reason(
        'beckykatzdavis@gmail.com',
        'Elite Chess & Sabre Fencing Summer Camp - Last Day',
        '') is None


def test_catalog_hide_is_email_scoped():
    assert clue.catalog_hide_reason(
        'someone.else@example.com',
        'NORY Explorers Week 3') is None
    assert clue.catalog_hide_reason(
        'meg.murphy07@gmail.com',
        'GYFL Flag Football - Week 1', 'Millie') is None


def test_catalog_atp_june_becky():
    assert clue.catalog_hide_reason(
        'beckykatzdavis@gmail.com',
        'Select ATP Camp session(s): Session 1 (6/24-6/28)') == 'family_noise'


def test_unique_kid_from_grade_band_direct():
    assert clue.unique_kid_from_grade_band(PICNIC_BLOB, PICNIC_KIDS) == 'Lucie'
    assert clue.unique_kid_from_grade_band(
        'Dear 6th grade families', MEG_KIDS) == 'Eddie'
    assert clue.unique_kid_from_grade_band(
        'A note from school', MEG_KIDS) is None


TEACHER_X_QUOTES = [
    {'kind': 'salutation', 'value': 'Pre-K', 'kid_match': 'Lucie',
     'created_at': '2026-06-10'},
]


def test_teacher_memory_welcome_fills_field_trip():
    """Today's Teacher X field trip names no grade. June welcome said
    Dear Pre-K Parents. That quote is the picnic clue, one envelope later."""
    it = {
        'title': 'Field trip to the farm',
        'description': 'Please send a lunch.',
        'child': 'Unknown',
        'source_sender': 'Teacher X <xavier.y@ecfs.org>',
    }
    src = clue.apply_to_item(it, PICNIC_KIDS, sender_quotes=TEACHER_X_QUOTES)
    assert src == 'clue_sender_memory'
    assert it['child'] == 'Lucie'


def test_teacher_memory_two_grades_disqualifies():
    quotes = list(TEACHER_X_QUOTES) + [
        {'kind': 'salutation', 'value': '1st', 'kid_match': 'Jack',
         'created_at': '2026-06-11'},
    ]
    it = {'title': 'Field trip to the farm', 'child': 'Unknown'}
    assert clue.apply_to_item(it, PICNIC_KIDS, sender_quotes=quotes) == 'blank'
    assert it['child'] == ''


def test_teacher_memory_ignores_kid_name_votes():
    quotes = [{'kind': 'kid_name', 'value': 'Lucie', 'kid_match': 'Lucie',
               'created_at': '2026-06-10'}]
    it = {'title': 'Field trip to the farm', 'child': 'Unknown'}
    assert clue.apply_to_item(it, PICNIC_KIDS, sender_quotes=quotes) == 'blank'
    assert it['child'] == ''


def test_teacher_memory_expired_before_cutoff():
    quotes = [{'kind': 'salutation', 'value': 'Pre-K', 'kid_match': 'Lucie',
               'created_at': '2025-06-10'}]
    it = {'title': 'Field trip to the farm', 'child': 'Unknown'}
    assert clue.apply_to_item(it, PICNIC_KIDS, sender_quotes=quotes) == 'blank'
    assert it['child'] == ''


def test_teacher_memory_dies_when_roster_grade_moves():
    quotes = list(TEACHER_X_QUOTES)
    kids = [
        {'name': 'Lucie', 'current_grade': '1st', 'grade': 1},
        {'name': 'Jack', 'current_grade': '2nd', 'grade': 2},
    ]
    it = {'title': 'Field trip to the farm', 'child': 'Unknown'}
    assert clue.apply_to_item(it, kids, sender_quotes=quotes) == 'blank'
    assert it['child'] == ''


def test_this_email_grade_beats_teacher_memory():
    it = {
        'title': 'Welcome Picnic',
        'description': PICNIC_BLOB,
        'child': 'Unknown',
    }
    quotes = [{'kind': 'salutation', 'value': '1st', 'kid_match': 'Jack',
               'created_at': '2026-06-10'}]
    src = clue.apply_to_item(it, PICNIC_KIDS, sender_quotes=quotes)
    assert src == 'clue_grade'
    assert it['child'] == 'Lucie'


def test_headline_reads_item_field():
    it = {'item': SAWYER, 'child': 'Eddie'}
    src = clue.apply_to_item(it, MEG_KIDS)
    assert src == 'clue_title_contradiction'
    assert it['child'] == 'Charlie,Louie'


def test_genuine_family_is_kept():
    it = {
        'title': 'ECFS weekly newsletter',
        'child': 'Family',
        '_child_model_raw': 'Family',
    }
    assert clue.apply_to_item(it, MEG_KIDS) is None
    assert it['child'] == 'Family'


def test_catchall_family_is_blanked():
    it = {
        'title': 'ECFS weekly newsletter',
        'child': 'Family',
        '_child_model_raw': 'Unknown',
    }
    assert clue.apply_to_item(it, MEG_KIDS) == 'blank'
    assert it['child'] == ''
    assert it['door_kid_source'] == 'blank'


def test_family_without_provenance_is_kept():
    it = {'title': 'ECFS weekly newsletter', 'child': 'Family'}
    assert clue.apply_to_item(it, MEG_KIDS) is None
    assert it['child'] == 'Family'


def test_blanking_keeps_model_provenance():
    it = {
        'title': 'ECFS weekly newsletter',
        'child': 'Eddie',
        '_child_model_raw': 'Eddie',
    }
    assert clue.apply_to_item(it, MEG_KIDS) == 'blank'
    assert it['_child_model_raw'] == 'Eddie'
    assert it['door_kid_source'] == 'blank'


def test_already_blank_is_noop():
    it = {'title': 'ECFS weekly newsletter', 'child': '',
          'door_kid_source': 'blank'}
    assert clue.apply_to_item(it, MEG_KIDS) is None
    assert it['child'] == ''


def test_door_kid_is_blank_helper():
    assert clue.door_kid_is_blank({'door_kid_source': 'blank'}) is True
    assert clue.door_kid_is_blank({'_routing_source': 'clue_blank'}) is True
    assert clue.door_kid_is_blank({'door_kid_source': 'clue_grade'}) is False
    assert clue.door_kid_is_blank({}) is False
    assert clue.door_kid_is_blank(None) is False


def test_picnic_stamps_door_source():
    it = {
        'title': 'Welcome Picnic',
        'description': PICNIC_BLOB,
        'child': 'Unknown',
    }
    assert clue.apply_to_item(it, PICNIC_KIDS) == 'clue_grade'
    assert it['door_kid_source'] == 'clue_grade'
    assert 'kid_resolution_source' not in it
