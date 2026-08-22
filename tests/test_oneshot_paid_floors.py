"""Paid-quality floors on Digest 2.0 normalize. Offline, no model."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
import oneshot_xai_compare as cmp


def test_prek_orientation_family_relabels_to_lucie():
    data = {
        'events': [{
            'title': 'ECFS: Pre-K Orientation',
            'date': '2026-09-09', 'time': '9:00 AM',
            'child': 'Family',
        }],
        'action_items': [],
    }
    out = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    assert out['events'][0]['child'] == 'Lucie'


def test_handbook_stays_family():
    data = {
        'events': [],
        'action_items': [{
            'task': 'Sign the ECFS Handbook Attestation',
            'child': 'Family',
        }],
    }
    out = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    assert out['action_items'][0]['child'] == 'Family'


def test_picnic_rsvp_gets_event_date():
    data = {
        'events': [{
            'title': 'ECFS Welcome Picnic',
            'date': '2026-09-08', 'child': 'Lucie',
        }],
        'action_items': [{
            'task': 'RSVP to the Welcome Picnic',
            'child': 'Lucie',
        }],
    }
    out = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    assert out['action_items'][0]['deadline'] == '2026-09-08'


def test_ambiguous_rsvp_stays_undated():
    data = {
        'events': [
            {'title': 'Welcome Picnic', 'date': '2026-09-08', 'child': 'Lucie'},
            {'title': 'Link Family picnic', 'date': '2026-09-12',
             'child': 'Lucie'},
        ],
        'action_items': [{
            'task': 'RSVP to the picnic',
            'child': 'Lucie',
        }],
    }
    out = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    assert out['action_items'][0]['deadline'] is None


def test_two_grade_title_does_not_guess():
    data = {
        'events': [{
            'title': 'Pre-K and 1st Grade Family Night',
            'date': '2026-09-12', 'child': 'Family',
        }],
        'action_items': [],
    }
    out = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    assert out['events'][0]['child'] == 'Family'


def test_named_kid_not_overwritten():
    data = {
        'events': [{
            'title': 'Pre-K Orientation',
            'date': '2026-09-09', 'child': 'Jack',
        }],
        'action_items': [],
    }
    out = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    assert out['events'][0]['child'] == 'Jack'


def test_register_if_you_have_not_is_not_weak():
    assert oneshot_digest._is_weak_todo(
        'Register Jack for Soccer Stars if you have not') is False
    assert oneshot_digest._is_weak_todo(
        'If interested in running for City Council') is True


def test_prompt_keeps_unfinished_registration():
    p = oneshot_digest.build_oneshot_prompt(
        cmp.ALIX_USER, cmp.ALIX_KIDS, cmp.KEEP_EMAILS, cmp.TODAY_ISO)
    assert 'if you have not already' in p
    assert 'names one kid' in p and 'grade belongs to THAT kid' in p
