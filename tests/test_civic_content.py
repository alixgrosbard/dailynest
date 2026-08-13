"""Adult civic / electoral content never belongs in a kid digest — and school
civics, which uses the identical vocabulary, must survive untouched.

The live anchor (2026-08-11, lcfreeman@gmail.com): a town newsletter minted
"If interested in running for City Council as a non-incumbent, submit candidate
nomination paperwork before the extended deadline" as a dated personal to-do,
and the SMS layer queued it as a text due tomorrow.
"""
import os

import civic_content


ANCHOR = ("If interested in running for City Council as a non-incumbent, "
          "submit candidate nomination paperwork before the extended deadline")


def test_the_live_anchor_is_flagged():
    assert civic_content.should_hide({'task': ANCHOR}) is True


def test_skerritt_mayoral_meet_is_flagged_even_on_a_kid_pill():
    """Meg digest: 'Meet Susan Skerritt Mayoral Candidate' sat on Eddie.
    Civic must see the words, not the pill."""
    row = {'title': 'Meet Susan Skerritt Mayoral Candidate',
           'child_name': 'Eddie'}
    assert civic_content.should_hide(row) is True
    assert civic_content.is_adult_civic(row['title']) is True


def test_adult_civic_vocabulary_is_flagged():
    for text in (
        'Vote in the municipal election on November 4',
        'Voter registration closes Friday at City Hall',
        'Zoning board public hearing on the Elm Street development',
        'Ballot measure B would raise the parcel tax',
        'Town council meeting agenda posted',
        'Request an absentee ballot before the deadline',
        'Contact your representative about the transit bill',
    ):
        assert civic_content.should_hide({'task': text}) is True, text


def test_school_civics_is_kid_content_and_survives():
    """Same words, different world. A blunt matcher eats these; this one
    must not (north star: her kid's own school in the hidden list is a
    blocking defect, not a precision tradeoff)."""
    for text in (
        'Student council election speeches Friday',
        'Mock election in 4th grade civics class',
        'Class president votes are due Monday',
        'School board meeting about the calendar change',
        'Model UN registration deadline',
        'PTA vote on the fundraiser',
        'Debate team tryouts',
    ):
        assert civic_content.should_hide({'task': text}) is False, text


def test_a_kid_hook_always_wins():
    """Civic words plus a real child signal = keep. The hook is the whole
    safety margin, so each kind of hook is pinned."""
    assert civic_content.should_hide(
        {'task': 'Your child can tour City Hall with the 3rd grade'}) is False
    assert civic_content.should_hide(
        {'task': 'Field trip to City Hall'}) is False
    assert civic_content.should_hide(
        {'task': 'City Hall visit', 'activity_type': 'school'}) is False
    assert civic_content.should_hide(
        {'task': 'Jack is in the City Hall parade'}, ['Jack']) is False


def test_generic_meeting_words_are_not_a_kid_hook():
    """The trap this module exists to avoid: membership_org_filter keeps
    anything containing 'meeting' or 'register', which is exactly the
    vocabulary civic content uses ('register to vote', 'council meeting')."""
    import membership_org_filter as mof
    row = {'task': 'Register to vote before the primary election meeting'}
    assert mof.has_child_specific_hook(row) is True     # too generous here
    assert civic_content.should_hide(row) is True       # this module is not


def test_ordinary_kid_items_are_never_touched():
    for text in (
        'Dress Lucie in WHITE for Jr Olympics at Ramapo Country Day Camp',
        'Sign the aquarium permission slip',
        'Pay the $326.09 tuition balance',
        'Pack a swimsuit and towel for water day',
        'Early dismissal Wednesday',
    ):
        assert civic_content.should_hide({'task': text}) is False, text


def test_evaluate_partitions_without_mutating():
    items = [{'task': ANCHOR}, {'task': 'Pack a towel for water day'}]
    kept, dropped = civic_content.evaluate(items)
    assert len(kept) == 1 and len(dropped) == 1
    assert kept[0]['task'].startswith('Pack')
    assert len(items) == 2          # source list untouched


def test_empty_and_malformed_rows_are_safe():
    for row in (None, {}, {'task': ''}, {'task': None}, 'not a dict', 42):
        assert civic_content.should_hide(row) is False


def test_filter_defaults_off(monkeypatch):
    monkeypatch.delenv('CIVIC_CONTENT_FILTER', raising=False)
    assert civic_content.filter_enabled() is False
    monkeypatch.setenv('CIVIC_CONTENT_FILTER', '1')
    assert civic_content.filter_enabled() is True
    monkeypatch.setenv('CIVIC_CONTENT_FILTER', '0')
    assert civic_content.filter_enabled() is False


def test_source_subject_is_read_too():
    """The row's own task can be bland while the subject carries the tell."""
    row = {'task': 'Submit the paperwork before the deadline',
           'source_subject': 'Piedmont City Council candidate filing period'}
    assert civic_content.should_hide(row) is True
