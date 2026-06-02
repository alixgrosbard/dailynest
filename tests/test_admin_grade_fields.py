"""_admin_grade_to_fields: map an admin-supplied grade name/number to the
(integer grade, current_grade text) pair so a founder-set grade BOTH displays
in Settings (the INTEGER column) AND filters correctly (the TEXT token the
grade guard reads first). Regression anchor: setting integer 0 alone makes a
real 'Kindergarten' event mismatch-and-hide for a kindergartner.
"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

from web_server import _admin_grade_to_fields as f


def test_kindergarten():
    assert f('Kindergarten') == (0, 'kindergarten')
    assert f('kindergarten') == (0, 'kindergarten')
    assert f('K') == (0, 'kindergarten')


def test_nursery_buckets_to_daycare_preschool_int_keeps_nursery_token():
    # Display label is -2 ("Daycare or preschool"); guard token stays 'nursery'
    # (which the level mapper treats as lower division).
    assert f('Nursery School') == (-2, 'nursery')
    assert f('nursery') == (-2, 'nursery')
    assert f('preschool') == (-2, 'nursery')
    assert f('Daycare') == (-2, 'nursery')


def test_baby_not_in_school():
    assert f('None/Baby') == (-3, None)
    assert f('baby') == (-3, None)
    assert f('Not in school yet') == (-3, None)


def test_pre_k():
    assert f('Pre-K') == (-1, 'pre-k')
    assert f('prek') == (-1, 'pre-k')


def test_ordinals():
    assert f('1st') == (1, '1st grade')
    assert f('2nd') == (2, '2nd grade')
    assert f('3rd') == (3, '3rd grade')
    assert f('11th') == (11, '11th grade')
    assert f('12th grade') == (12, '12th grade')


def test_zero_maps_to_kindergarten_not_0th():
    # A bare 0 must become kindergarten, never '0th grade'.
    assert f('0') == (0, 'kindergarten')


def test_empty():
    assert f('') == (None, None)
    assert f(None) == (None, None)
