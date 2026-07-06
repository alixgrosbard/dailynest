"""CM-1 — set-based cross-kid dedup guard.

The old cross-kid guard compared child_name STRINGS for inequality, so a
multi-kid follow-up ('benjamin,jonah') would not dedup against a dismissed
single-kid row ('jonah') — the dismissed item could resurrect. The guard now
compares kid SCOPES as sets and blocks a merge ONLY when both name specific
kids AND the scopes are DISJOINT. Overlap / subset / superset dedups.
"""
import uuid

from database import _kid_scope_set


def _add(db, task, deadline=None, child=None, src=None, item_type='action',
         user='u1'):
    return db.add_action_item(str(uuid.uuid4()), task, user, deadline=deadline,
                              child_name=child, source_email_id=src,
                              item_type=item_type)


# ---- helper ---------------------------------------------------------------

def test_kid_scope_set_first_token_and_generics():
    assert _kid_scope_set('Benjamin,Jonah') == {'benjamin', 'jonah'}
    assert _kid_scope_set('Jack Smith') == {'jack'}
    assert _kid_scope_set('Jack Smith,Lucie Smith') == {'jack', 'lucie'}
    assert _kid_scope_set('Family') == set()
    assert _kid_scope_set('') == set()
    assert _kid_scope_set(None) == set()
    assert _kid_scope_set('Jonah, Family') == {'jonah'}


# ---- exact-twin (Stage 2b) -------------------------------------------------

def test_superset_dedups_against_single_kid_row(temp_db):
    a = _add(temp_db, 'Bring water shoes', deadline='2026-07-01',
             child='Jonah', src='em-1')
    b = _add(temp_db, 'Bring water shoes', deadline='2026-07-01',
             child='Benjamin,Jonah', src='em-2')
    assert a == b  # overlap -> dedup, dismissal on the 'Jonah' row holds


def test_subset_dedups_against_multi_kid_row(temp_db):
    a = _add(temp_db, 'Bring water shoes', deadline='2026-07-01',
             child='Benjamin,Jonah', src='em-1')
    b = _add(temp_db, 'Bring water shoes', deadline='2026-07-01',
             child='Jonah', src='em-2')
    assert a == b


def test_disjoint_kids_same_task_stay_separate(temp_db):
    a = _add(temp_db, 'Bring water shoes', deadline='2026-07-01',
             child='Aurora', src='em-1')
    b = _add(temp_db, 'Bring water shoes', deadline='2026-07-01',
             child='Anaya', src='em-2')
    assert a != b


def test_disjoint_multi_kid_sets_stay_separate(temp_db):
    a = _add(temp_db, 'Bring water shoes', deadline='2026-07-01',
             child='Aurora,Mia', src='em-1')
    b = _add(temp_db, 'Bring water shoes', deadline='2026-07-01',
             child='Anaya,Zoe', src='em-2')
    assert a != b


def test_generic_vs_named_still_dedups(temp_db):
    a = _add(temp_db, 'Bring water shoes', deadline='2026-07-01',
             child='Family', src='em-1')
    b = _add(temp_db, 'Bring water shoes', deadline='2026-07-01',
             child='Benjamin,Jonah', src='em-2')
    assert a == b  # one side generic -> empty scope, never disjoint-blocked


# ---- amount-signature (Stage 2c) ------------------------------------------

def test_amount_superset_dedups(temp_db):
    a = _add(temp_db, 'Pay $35.00 for Extended Day', deadline='2026-07-01',
             child='Jonah', src='em-1')
    b = _add(temp_db, 'Pay upcoming amount of $35.00', deadline='2026-07-01',
             child='Benjamin,Jonah', src='em-2')
    assert a == b


def test_amount_disjoint_stays_separate(temp_db):
    a = _add(temp_db, 'Pay $35.00 for Extended Day', deadline='2026-07-01',
             child='Aurora', src='em-1')
    b = _add(temp_db, 'Pay upcoming amount of $35.00', deadline='2026-07-01',
             child='Anaya', src='em-2')
    assert a != b


# ---- fuzzy (Stage 2) -------------------------------------------------------

def test_fuzzy_superset_dedups(temp_db):
    a = _add(temp_db, 'Return the signed permission slip for the class trip',
             deadline='2026-07-01', child='Jonah', src='em-1')
    b = _add(temp_db, 'Return signed permission slip for class trip',
             deadline='2026-07-01', child='Benjamin,Jonah', src='em-2')
    assert a == b


def test_fuzzy_disjoint_stays_separate(temp_db):
    a = _add(temp_db, 'Return the signed permission slip for the class trip',
             deadline='2026-07-01', child='Aurora', src='em-1')
    b = _add(temp_db, 'Return signed permission slip for class trip',
             deadline='2026-07-01', child='Anaya', src='em-2')
    assert a != b
