"""Grown-up-only rows get a floor, not just a polite request in the prompt.

Anchor, from the letter Gmail actually showed (Resend HTML
9d1bdd0c-1179-4d30-8dea-c09c19eeea27, ashleywdeitch@gmail.com,
2026-08-26 08:17 ET): the subject, the grey preview line AND the entire
Today section were two NYC Parks volunteer stewardship shifts. Her kids are
Cody, Oliver and Teddy; neither row mentions any of them.

The writer is only ASKED to leave adult content out (prompt rule 4a), and
the read-back that shipped this morning is a second model that can miss it
the same way -- it did, on this letter. A floor is the shape that survives
a model ignoring a prompt.

The second half of these tests is the one that matters: a blunt matcher
that eats a school volunteer day or a staff-only closure is worse than the
bug. A staff-only day at her kid's school means no school for her kid.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import oneshot_digest


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv('ONESHOT_ADULT_ONLY_FLOOR', '1')


KIDS = [{'name': 'Cody'}, {'name': 'Oliver'}, {'name': 'Teddy'}]

# The two rows exactly as they rendered.
DEITCH_TODAY = [
    {'title': 'PlacePartner Opportunity: Sakura Park and Claremont '
              'at W 122nd St',
     'date': '2026-08-26',
     'description': 'Volunteer stewardship opportunity with field staff '
                    'and ParkTenders, 9:00 am-12:00 pm.'},
    {'title': 'PlacePartner Opportunity: West Harlem Forest Tree Club',
     'date': '2026-08-26',
     'description': 'Volunteer stewardship opportunity with field staff '
                    'and ParkTenders, 1:30-3:00 pm.'},
]


def _titles(findings):
    return sorted(f['title'] for f in findings)


def test_the_live_deitch_rows_are_flagged():
    found = oneshot_digest.adult_only_findings(
        {'events': list(DEITCH_TODAY)}, KIDS)
    assert len(found) == 2
    for f in found:
        assert f['cls'] == 'adult_only'
        assert f['action'] == 'hide'      # recoverable, Hidden footer


def test_caregiver_hiring_is_flagged():
    parsed = {'action_items': [
        {'task': 'Interview the nanny candidate Thursday'},
        {'task': 'Send the babysitter agency our reference check'},
        {'task': 'Book a trial day with the au pair'},
    ]}
    assert len(oneshot_digest.adult_only_findings(parsed, KIDS)) == 3


def test_himmel_salary_talk_and_nanny_agency_are_flagged():
    """Jen Himmel's Saturday letter (2026-09-19 Resend HTML): a nanny
    search's money and paperwork side shipped alongside the interview
    rows. Neither had 'hire'/'interview'/'candidate' before this."""
    parsed = {'action_items': [
        {'task': 'Send Catherine the nanny salary range'},
        {'task': 'Complete the Yaya Agency intake form'},
    ], 'events': [
        {'title': 'Zoom with Sara',
         'description': 'Catherine confirmed a nanny interview with Sara '
                         'and sent sample questions.'},
    ]}
    found = oneshot_digest.adult_only_findings(parsed, KIDS)
    titles = {f['title'] for f in found}
    assert titles == {
        'Send Catherine the nanny salary range',
        'Complete the Yaya Agency intake form',
        'Zoom with Sara',
    }
    assert all(f['cls'] == 'adult_only' and f['action'] == 'hide'
               for f in found)


# ---- the half that matters: what must NEVER be flagged -------------------

def test_a_caregiver_doing_normal_kid_logistics_stays():
    """A nanny word alone is not hiring. This is her actual childcare."""
    parsed = {'action_items': [
        {'task': 'Nanny does pickup Tuesday at 3'},
        {'task': 'Leave a note for the babysitter about the peanut allergy'},
        {'task': 'Pay the sitter for Friday'},
    ]}
    assert oneshot_digest.adult_only_findings(parsed, KIDS) == []


def test_a_staff_only_school_day_stays():
    """No school for her kid IS the news. Hiding it is a worse bug than
    the one this floor exists to fix."""
    parsed = {'events': [
        {'title': 'Faculty and Staff Professional Development Day',
         'description': 'No classes for students.'},
        {'title': 'Teacher In-Service Day - school closed'},
    ]}
    assert oneshot_digest.adult_only_findings(parsed, KIDS) == []


def test_ordinary_school_volunteering_stays():
    parsed = {'action_items': [
        {'task': 'Sign up to volunteer at the PS 87 book fair'},
        {'task': 'Volunteer for Field Day'},
    ], 'events': [{'title': 'Parent volunteer orientation'}]}
    assert oneshot_digest.adult_only_findings(parsed, KIDS) == []


def test_a_row_naming_a_registered_kid_is_never_hidden():
    parsed = {'action_items': [
        {'task': "Interview a nanny candidate for Oliver's afternoons"},
    ]}
    assert oneshot_digest.adult_only_findings(parsed, KIDS) == []


def test_a_row_another_check_already_hid_is_skipped():
    """Same marker the sibling errand floor reads, so two floors cannot
    both claim the same row."""
    parsed = {'events': [dict(DEITCH_TODAY[0], _check_hidden=True)]}
    assert oneshot_digest.adult_only_findings(parsed, KIDS) == []


def test_malformed_rows_do_not_crash_the_detector():
    parsed = {'events': [42, None, 'junk'], 'action_items': [None]}
    assert oneshot_digest.adult_only_findings(parsed, KIDS) == []


def test_the_finding_actually_removes_the_row_and_spares_the_kid_row():
    """A finding nobody applies is a finding that changes nothing. The
    wrong-kid relabel shipped broken for exactly this reason."""
    parsed = {'events': [
        dict(DEITCH_TODAY[0]),
        {'title': 'First gymnastics class', 'date': '2026-09-01',
         'description': 'First session of the enrolled fall class.'},
    ]}
    acted = oneshot_digest.apply_check_actions(
        parsed, oneshot_digest.adult_only_findings(parsed, KIDS))
    assert acted == {'hide': 1}
    assert parsed['events'][0].get('_check_hidden')
    assert not parsed['events'][1].get('_check_hidden')


# ---- the flag ------------------------------------------------------------

def test_off_is_byte_identical(monkeypatch):
    monkeypatch.delenv('ONESHOT_ADULT_ONLY_FLOOR', raising=False)
    assert not oneshot_digest.adult_only_floor_enabled()
    assert oneshot_digest.adult_only_findings(
        {'events': list(DEITCH_TODAY)}, KIDS) == []


def test_flag_is_read_at_call_time(monkeypatch):
    monkeypatch.setenv('ONESHOT_ADULT_ONLY_FLOOR', '0')
    assert not oneshot_digest.adult_only_floor_enabled()
    monkeypatch.setenv('ONESHOT_ADULT_ONLY_FLOOR', 'on')
    assert oneshot_digest.adult_only_floor_enabled()


def test_flag_is_registered_in_the_admin_list():
    """A flag nobody can see the state of is a flag nobody can roll back."""
    import re
    src = open(os.path.join(os.path.dirname(__file__), '..',
                            'web_server.py')).read()
    assert re.search(r"\('ONESHOT_ADULT_ONLY_FLOOR',\s*'bool',\s*None\)", src)
