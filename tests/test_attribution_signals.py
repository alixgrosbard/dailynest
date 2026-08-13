"""Unit tests for attribution_signals.extract_kid_signals.

Pure-function tests with synthetic email + children dicts. No DB,
no network. These lock the signal extraction rules against
accidental regression as we tune the patterns over time.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from attribution_signals import (
    extract_kid_signals, extract_sender_domain, extract_sender_address,
    sender_memory_cutoff,
    SIGNAL_KIND_KID_NAME, SIGNAL_KIND_CLASS_ID,
    SIGNAL_KIND_GRADE, SIGNAL_KIND_SALUTATION,
)


# ----- extract_sender_domain ---------------------------------------

def test_sender_domain_angle_bracketed():
    assert extract_sender_domain('Veronica Vazquez <vvazquez@ecfs.org>') == 'ecfs.org'


def test_sender_domain_bare_email():
    assert extract_sender_domain('vvazquez@ecfs.org') == 'ecfs.org'


def test_sender_domain_uppercase_normalized():
    assert extract_sender_domain('Foo <USER@ECFS.ORG>') == 'ecfs.org'


def test_sender_domain_no_at_returns_empty():
    assert extract_sender_domain('Some Random String') == ''


def test_sender_domain_empty_input():
    assert extract_sender_domain('') == ''
    assert extract_sender_domain(None) == ''


def test_sender_address_is_full_not_domain():
    assert extract_sender_address(
        'Teacher X <xavier.y@ecfs.org>') == 'xavier.y@ecfs.org'
    assert extract_sender_address('xavier.y@ecfs.org') == 'xavier.y@ecfs.org'
    assert extract_sender_address('Foo <USER@ECFS.ORG>') == 'user@ecfs.org'
    assert extract_sender_address('Some Random String') == ''
    assert extract_sender_address('') == ''
    assert extract_sender_address(None) == ''


def test_sender_memory_cutoff_keeps_same_year_june():
    from datetime import date
    assert sender_memory_cutoff(date(2026, 8, 13)) == date(2025, 8, 1)
    assert sender_memory_cutoff(date(2026, 1, 15)) == date(2025, 8, 1)


# ----- extract_kid_signals — basic cases ---------------------------

def test_no_children_returns_empty():
    email = {'subject': 'Anything', 'body': 'Anything'}
    assert extract_kid_signals(email, []) == []


def test_no_email_content_returns_empty():
    children = [{'name': 'Charles'}]
    assert extract_kid_signals({'subject': '', 'body': ''}, children) == []


def test_kid_first_name_in_body_produces_signal():
    """Kid first name appearing in body → kid_name signal pointing
    at that registered kid."""
    children = [{'name': 'Charles', 'school': 'ECFS'},
                {'name': 'Luca', 'school': 'ECFS'}]
    email = {
        'subject': 'Class trip update',
        'body': 'Just a reminder that Charles will need a sack lunch on Friday.',
    }
    sigs = extract_kid_signals(email, children)
    kid_name_sigs = [s for s in sigs if s['kind'] == SIGNAL_KIND_KID_NAME]
    assert len(kid_name_sigs) == 1
    assert kid_name_sigs[0]['value'] == 'Charles'
    assert kid_name_sigs[0]['kid_match'] == 'Charles'


def test_kid_name_word_boundary_prevents_false_match():
    """'Luca' must NOT match 'Lucas' (different kid, common collision)."""
    children = [{'name': 'Luca', 'school': 'ECFS'}]
    email = {
        'subject': 'Lucas Hernandez class roster',
        'body': 'Lucas will be in 1st grade next year.',
    }
    sigs = extract_kid_signals(email, children)
    kid_name_sigs = [s for s in sigs if s['kind'] == SIGNAL_KIND_KID_NAME]
    assert kid_name_sigs == [], f"unexpected match: {kid_name_sigs}"


def test_class_identifier_in_body_produces_signal():
    """Kid's class_identifier ("1S") in body → class_id signal."""
    children = [
        {'name': 'Charles', 'school': 'ECFS', 'class_identifier': '1S'},
        {'name': 'Luca', 'school': 'ECFS', 'class_identifier': 'PK4'},
    ]
    email = {
        'subject': 'Weekly update',
        'body': 'Hello 1S families, here is what we did this week.',
    }
    sigs = extract_kid_signals(email, children)
    class_sigs = [s for s in sigs if s['kind'] == SIGNAL_KIND_CLASS_ID]
    assert len(class_sigs) == 1
    assert class_sigs[0]['value'] == '1S'
    assert class_sigs[0]['kid_match'] == 'Charles'


def test_grade_keyword_resolves_to_single_matching_kid():
    """'Pre-K' in body → grade signal pointing at the only Pre-K kid."""
    children = [
        {'name': 'Charles', 'school': 'ECFS', 'grade': '1st'},
        {'name': 'Luca', 'school': 'ECFS', 'grade': 'Pre-K'},
    ]
    email = {
        'subject': 'Pre-K orientation',
        'body': 'Pre-K orientation will be on Sept 5.',
    }
    sigs = extract_kid_signals(email, children)
    grade_sigs = [s for s in sigs if s['kind'] == SIGNAL_KIND_GRADE]
    assert any(s['value'] == 'Pre-K' and s['kid_match'] == 'Luca'
               for s in grade_sigs), f"expected Pre-K→Luca, got {grade_sigs}"


def test_salutation_pattern_dear_pre_k_families():
    """Salutation like 'Dear Pre-K Families' → salutation signal."""
    children = [
        {'name': 'Luca', 'school': 'ECFS', 'grade': 'Pre-K'},
        {'name': 'Charles', 'school': 'ECFS', 'grade': '1st'},
    ]
    email = {
        'subject': 'Field trip',
        'body': 'Dear Pre-K Families,\n\nWe are going to the zoo next Friday.',
    }
    sigs = extract_kid_signals(email, children)
    sal_sigs = [s for s in sigs if s['kind'] == SIGNAL_KIND_SALUTATION]
    assert any(s['value'] == 'Pre-K' and s['kid_match'] == 'Luca'
               for s in sal_sigs), f"expected Pre-K salutation→Luca, got {sal_sigs}"


def test_grade_keyword_with_no_registered_kid_at_that_grade():
    """If no kid is in Pre-K, the signal still records but kid_match
    is None (ambiguous — bind decision deferred)."""
    children = [{'name': 'Charles', 'school': 'ECFS', 'grade': '1st'}]
    email = {'subject': 'Pre-K news', 'body': 'Pre-K is on holiday.'}
    sigs = extract_kid_signals(email, children)
    grade_sigs = [s for s in sigs if s['kind'] == SIGNAL_KIND_GRADE]
    assert len(grade_sigs) == 1
    assert grade_sigs[0]['value'] == 'Pre-K'
    assert grade_sigs[0]['kid_match'] is None, \
        f"expected None for ambiguous, got {grade_sigs[0]['kid_match']}"


# ----- de-duplication within a single email ------------------------

def test_duplicate_signal_collapsed_within_one_email():
    """If 'Charles' appears 4 times in the body, we record ONE signal,
    not four — we care about presence, not frequency, per email."""
    children = [{'name': 'Charles', 'school': 'ECFS'}]
    email = {
        'subject': 'Charles update',
        'body': 'Charles did well today. Charles brought a permission slip. '
                'Please remind Charles about the field trip.',
    }
    sigs = extract_kid_signals(email, children)
    name_sigs = [s for s in sigs if s['kind'] == SIGNAL_KIND_KID_NAME]
    assert len(name_sigs) == 1


# ----- realistic Heather-shaped scenarios --------------------------

def test_heather_scenario_school_closed_no_kid_signal():
    """A school-wide email like 'School closed for Memorial Day' from
    Sarah Shugar @ ecfs.org should produce ZERO kid_name/class_id
    signals — neither kid is named. The grade signals only fire if
    a grade word appears."""
    children = [
        {'name': 'Charles', 'school': 'ECFS', 'class_identifier': '1S'},
        {'name': 'Luca', 'school': 'ECFS', 'class_identifier': 'PK4', 'grade': 'Pre-K'},
    ]
    email = {
        'subject': 'School closed for Memorial Day',
        'body': 'ECFS will be closed Monday May 25 for Memorial Day. '
                'See you Tuesday!',
    }
    sigs = extract_kid_signals(email, children)
    # No kid first name, no class_id, no grade keyword (Pre-K not
    # mentioned). Only "memorial day" — but our extractor doesn't
    # encode holiday-as-signal. So expect empty.
    assert sigs == [], f"expected no signals, got {sigs}"


def test_heather_scenario_pre_k_specific_email_routes_to_luca():
    """A teacher emails 'Hi Pre-K Parents, our class trip is...'
    should produce a salutation signal pointing at Luca (the only
    Pre-K kid)."""
    children = [
        {'name': 'Charles', 'school': 'ECFS', 'class_identifier': '1S'},
        {'name': 'Luca', 'school': 'ECFS', 'grade': 'Pre-K'},
    ]
    email = {
        'subject': 'Class trip next Friday',
        'body': 'Hi Pre-K Parents,\n\nOur class will be visiting the zoo.',
    }
    sigs = extract_kid_signals(email, children)
    sal_sigs = [s for s in sigs if s['kind'] == SIGNAL_KIND_SALUTATION
                and s['value'] == 'Pre-K']
    assert sal_sigs, f"expected Pre-K salutation, got {sigs}"
    assert sal_sigs[0]['kid_match'] == 'Luca'


def test_class_id_too_short_skipped():
    """Single-character class_identifier ('K') is too generic — skip
    to avoid matching the letter K anywhere in the body."""
    children = [{'name': 'Sam', 'class_identifier': 'K'}]
    email = {'subject': 'Test', 'body': 'OK so we go to school today.'}
    sigs = extract_kid_signals(email, children)
    class_sigs = [s for s in sigs if s['kind'] == SIGNAL_KIND_CLASS_ID]
    assert class_sigs == [], f"expected no class_id sigs for 1-char id, got {class_sigs}"


def test_integer_grade_doesnt_crash():
    """SQLite is type-loose: children.grade may be stored as int 5
    instead of str '5th'. Pre-fix, extract_kid_signals called .strip()
    on an int and the whole email's extraction was dropped (Rachel
    Senio's 2026-05-28 backfill: 3 of 50 emails errored)."""
    children = [
        {'name': 'Emmie', 'grade': 5},          # int instead of str
        {'name': 'Myla',  'class_identifier': 3},  # int instead of str
    ]
    email = {'subject': 'Hello', 'body': 'Emmie has a great day at school.'}
    sigs = extract_kid_signals(email, children)
    name_sigs = [s for s in sigs if s['kind'] == SIGNAL_KIND_KID_NAME]
    assert len(name_sigs) == 1, f"Emmie kid_name signal expected, got {sigs}"
    assert name_sigs[0]['kid_match'] == 'Emmie'


def test_none_kid_fields_handled():
    """None for grade/class is fine — should produce no class/grade
    signals but not crash."""
    children = [{'name': 'Sam', 'grade': None, 'class_identifier': None}]
    email = {'subject': '', 'body': 'Sam has homework.'}
    sigs = extract_kid_signals(email, children)
    name_sigs = [s for s in sigs if s['kind'] == SIGNAL_KIND_KID_NAME]
    assert len(name_sigs) == 1
    assert name_sigs[0]['kid_match'] == 'Sam'


def test_integer_kid_name_doesnt_crash():
    """Pathological case: kid name stored as int. Coerce to str so
    no .strip() crash; the result is just a numeric 'name'."""
    children = [{'name': 12345}]
    email = {'subject': '', 'body': '12345 is here.'}
    # Should not crash. May or may not match (the int-as-string '12345'
    # could match the body) — we just assert no exception.
    sigs = extract_kid_signals(email, children)
    assert isinstance(sigs, list)


def test_max_signals_per_email_cap_respected():
    """Defensive cap prevents one chatty email from dominating signals."""
    children = [{'name': f'Kid{i}'} for i in range(50)]
    body = ' '.join(f'Kid{i}' for i in range(50))
    email = {'subject': '', 'body': body}
    sigs = extract_kid_signals(email, children, max_signals_per_email=10)
    assert len(sigs) <= 10
