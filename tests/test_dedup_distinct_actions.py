"""Regression (found by the noise harness, 2026-06-03): _v2_dedup_actions
collapsed DIFFERENT parties because generic words ('rsvp','birthday','party')
alone cleared the 60% overlap threshold and the distinguishing NAME was a
single token (plus an orphan "s" from the possessive). Distinct-subject
actions must never collapse; true duplicates still must.
"""
from unittest.mock import MagicMock
from digest_sender import DigestSender


def _s():
    return DigestSender(MagicMock(), 'http://x', None, user_id=None)


def test_distinct_rsvps_not_collapsed():
    acts = [{'task': f"RSVP to {n}'s birthday party", 'child': 'Family'}
            for n in ['Mia', 'Jack', 'Sofia', 'Liam', 'Ava']]
    assert len(_s()._v2_dedup_actions(acts)) == 5


def test_true_duplicate_actions_collapse():
    acts = [{'task': "RSVP to Mia's birthday party", 'child': 'Family'},
            {'task': "RSVP to Mia's birthday party", 'child': 'Family'}]
    assert len(_s()._v2_dedup_actions(acts)) == 1


def test_distinct_forms_preserved():
    acts = [{'task': "Sign the permission slip", 'child': 'Family'},
            {'task': "Sign the field trip form", 'child': 'Family'}]
    assert len(_s()._v2_dedup_actions(acts)) == 2


def test_bring_overextraction_still_dedups():
    # The original purpose: a "Bring: a dollar" item_to_bring duplicating an
    # action with the same words still collapses.
    acts = [{'task': "Send Lucie with a dollar for the bracelet", 'child': 'Lucie'},
            {'task': "Bring a dollar for the bracelet", 'child': 'Lucie'}]
    assert len(_s()._v2_dedup_actions(acts)) == 1


def test_numbered_series_not_collapsed():
    # A differing NUMBER is a series discriminator — "Slot 1".."Slot 5" and
    # "Camp Week 3" vs "Week 4" must all survive (regression caught by the
    # noise harness when an over-broad single-char filter dropped digits).
    acts = [{'task': f"Pay for Slot {i}", 'child': 'Family'} for i in range(1, 6)]
    assert len(_s()._v2_dedup_actions(acts)) == 5
    weeks = [{'task': "Camp Week 3 forms", 'child': 'Family'},
             {'task': "Camp Week 4 forms", 'child': 'Family'}]
    assert len(_s()._v2_dedup_actions(weeks)) == 2
