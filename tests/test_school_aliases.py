"""Tests for school name normalization.

Neha Ruch 2026-05-28: Bodie's school = "Ethical Culture", Lyla's =
"ECFS", plus a stray "ethical culture fieldston". All three should
collapse to "Ethical Culture Fieldston School" so multi-kid-same-school
logic (SHARED-SCHOOL OVERRIDE prompt rule, lopsided check, A2, A3) all
fire correctly for her household without her having to fix anything.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from school_aliases import normalize_school_name, is_known_alias


# ----- ECFS variants ---------------------------------------------

def test_ecfs_acronym_normalizes_to_canonical():
    assert normalize_school_name('ECFS') == 'Ethical Culture Fieldston School'


def test_ecfs_lowercase_variant_normalizes():
    assert normalize_school_name('ecfs') == 'Ethical Culture Fieldston School'


def test_ethical_culture_short_form_normalizes():
    assert normalize_school_name('Ethical Culture') == 'Ethical Culture Fieldston School'


def test_ethical_culture_fieldston_no_school_suffix_normalizes():
    assert normalize_school_name('Ethical Culture Fieldston') == 'Ethical Culture Fieldston School'


def test_lowercase_full_variant_normalizes():
    assert normalize_school_name('ethical culture fieldston') == 'Ethical Culture Fieldston School'


def test_fieldston_alone_normalizes():
    assert normalize_school_name('Fieldston') == 'Ethical Culture Fieldston School'


def test_fieldston_middle_normalizes_to_the_same_school():
    """Meg typed Eddie as Fieldston Middle; it is still ECFS."""
    assert normalize_school_name('Fieldston Middle') == (
        'Ethical Culture Fieldston School')
    assert normalize_school_name('Fieldston Lower') == (
        'Ethical Culture Fieldston School')
    from school_calendar import school_key
    assert school_key('Fieldston Middle') == school_key('ECFS')
    assert school_key('Fieldston Lower') == school_key(
        'Ethical Culture Fieldston School')


def test_already_canonical_idempotent():
    """Calling normalize on the canonical form returns the same string."""
    canonical = 'Ethical Culture Fieldston School'
    assert normalize_school_name(canonical) == canonical


# ----- Other major schools ---------------------------------------

def test_brearley_with_and_without_the_normalize():
    assert normalize_school_name('Brearley') == 'The Brearley School'
    assert normalize_school_name('The Brearley') == 'The Brearley School'
    assert normalize_school_name('the brearley school') == 'The Brearley School'


def test_brownstone_normalize():
    assert normalize_school_name('brownstone') == 'The Brownstone School'


def test_dalton_normalize():
    assert normalize_school_name('Dalton') == 'The Dalton School'


# ----- Edge cases -------------------------------------------------

def test_empty_input_returns_empty():
    assert normalize_school_name('') == ''
    assert normalize_school_name(None) == ''


def test_whitespace_only_returns_empty():
    assert normalize_school_name('   ') == ''


def test_extra_whitespace_handled():
    assert normalize_school_name('  ECFS  ') == 'Ethical Culture Fieldston School'
    assert normalize_school_name('Ethical    Culture') == 'Ethical Culture Fieldston School'


def test_unknown_school_returns_trimmed_input():
    """Schools not in the alias dict pass through (trimmed)."""
    assert normalize_school_name('Some Random Private School') == 'Some Random Private School'
    assert normalize_school_name('  Some Random Private School  ') == 'Some Random Private School'


def test_is_known_alias_helper():
    assert is_known_alias('ECFS') is True
    assert is_known_alias('Ethical Culture Fieldston School') is True  # self-mapping is also "known"
    assert is_known_alias('Some Random School') is False
    assert is_known_alias('') is False
    assert is_known_alias(None) is False


def test_little_acres_is_the_childrens_center():
    assert normalize_school_name('Little Acres') == "Walnut Acres Children's Center"
    assert normalize_school_name("Walnut Acres Children's Center") == (
        "Walnut Acres Children's Center")
    assert normalize_school_name('walnut acres childrens center') == (
        "Walnut Acres Children's Center")


def test_walnut_acres_is_not_the_childrens_center():
    """Patricia typed Walnut Acres for the elementary. Do not fold it onto
    the children's center."""
    assert normalize_school_name('Walnut Acres') == 'Walnut Acres'
    assert normalize_school_name('Walnut Acres Elementary School') == (
        'Walnut Acres Elementary School')


def test_neha_three_variants_all_canonicalize_to_same():
    """Reproduce Neha's exact case — 3 variant strings, one canonical
    target. After migration, Bodie + Lyla both have the same school."""
    a = normalize_school_name('Ethical Culture')
    b = normalize_school_name('ECFS')
    c = normalize_school_name('ethical culture fieldston')
    assert a == b == c == 'Ethical Culture Fieldston School', (
        f'Neha variants must all canonicalize: a={a} b={b} c={c}'
    )
