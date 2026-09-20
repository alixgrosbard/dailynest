"""DEDUP_SCOPE_ASYMMETRY_GUARD (default OFF) — the one UNRECOVERABLE loss path
in add_action_item's kid-scope dedup.

`_kid_scope_set` returns the EMPTY set for a generic label (blank / Family /
Unknown / Both), and every stage's cross-kid guard reads

    if _new_set and _row_set and _new_set.isdisjoint(_row_set): continue

so with `_new_set` empty the guard CANNOT fire and an unattributed incoming
row folds into any same-task/same-date row that names a specific kid. The fold
returns the EXISTING id, so the incoming row is never stored. When the
existing row is DISMISSED that is terminal: `_maybe_resurrect_hidden_row`
no-ops on `dismissed_at`, and the Hidden-footer query filters
`dismissed_at IS NULL`. The item is never stored, never hidden, never in the
footer, never rendered — the cardinal-sin class.

This matters more after PROMOTION_RESPECTS_ABSTENTION, which deliberately
enlarges the unattributed population. Hence the flip order: this guard first.

Every assertion below is run against BOTH backends' predicate
(`database._dedup_scope_asymmetry_blocks`, which `database_pg` imports by name
rather than re-implementing) so SQLite and Postgres cannot drift on an
invariant whose entire failure mode is invisibility.
"""
import uuid

import pytest

from database import (
    _dedup_scope_asymmetry_blocks,
    _dedup_scope_asymmetry_guard_enabled,
    _kid_scope_set,
)


def _add(db, task, deadline=None, child=None, src=None, item_type='action',
         user='u1'):
    return db.add_action_item(str(uuid.uuid4()), task, user, deadline=deadline,
                              child_name=child, source_email_id=src,
                              item_type=item_type)


@pytest.fixture
def guard_on(monkeypatch):
    monkeypatch.setenv('DEDUP_SCOPE_ASYMMETRY_GUARD', '1')
    yield


@pytest.fixture
def guard_off(monkeypatch):
    monkeypatch.delenv('DEDUP_SCOPE_ASYMMETRY_GUARD', raising=False)
    yield


# ---- the flag itself -------------------------------------------------------

def test_flag_defaults_off(guard_off):
    assert _dedup_scope_asymmetry_guard_enabled() is False


def test_flag_reads_truthy_values(monkeypatch):
    for v in ('1', 'true', 'YES', 'on'):
        monkeypatch.setenv('DEDUP_SCOPE_ASYMMETRY_GUARD', v)
        assert _dedup_scope_asymmetry_guard_enabled() is True
    for v in ('0', 'false', '', 'garbage'):
        monkeypatch.setenv('DEDUP_SCOPE_ASYMMETRY_GUARD', v)
        assert _dedup_scope_asymmetry_guard_enabled() is False


# ---- the shared predicate --------------------------------------------------

def test_predicate_is_inert_when_flag_off(guard_off):
    assert _dedup_scope_asymmetry_blocks(set(), {'jonah'}, '2026-08-09') is False


def test_predicate_blocks_only_the_three_way_case(guard_on):
    # empty incoming + named existing + dismissed -> BLOCK
    assert _dedup_scope_asymmetry_blocks(set(), {'jonah'}, '2026-08-09') is True
    # existing not dismissed -> normal fold
    assert _dedup_scope_asymmetry_blocks(set(), {'jonah'}, None) is False
    # both generic -> the genuine reminder-spam re-arrival, still folds
    assert _dedup_scope_asymmetry_blocks(set(), set(), '2026-08-09') is False
    # incoming names a kid -> the existing disjointness guard owns this case
    assert _dedup_scope_asymmetry_blocks({'jonah'}, {'jonah'}, '2026-08-09') is False
    assert _dedup_scope_asymmetry_blocks({'aurora'}, {'jonah'}, '2026-08-09') is False


def test_predicate_fails_open_on_bad_input(guard_on):
    class _Boom:
        def __bool__(self):
            raise RuntimeError('boom')

    # An exception must leave today's behaviour (the fold) in place.
    assert _dedup_scope_asymmetry_blocks(_Boom(), {'jonah'}, 'x') is False


def test_generic_labels_all_yield_empty_scope():
    # The precondition the whole guard rests on.
    for generic in ('', 'Family', 'Unknown', 'Both', None):
        assert _kid_scope_set(generic) == set()


# ---- database_pg parity ----------------------------------------------------

def test_database_pg_imports_the_same_predicate():
    """Parity is by IMPORT, not by re-implementation, so the two backends
    cannot drift. If someone forks the logic, this test is the tripwire."""
    import database_pg
    import database
    assert database_pg._dedup_scope_asymmetry_blocks \
        is database._dedup_scope_asymmetry_blocks


def test_database_pg_selects_dismissed_at_at_all_three_stages():
    """The guard needs `dismissed_at` in each stage's SELECT list. A silent
    KeyError there would be caught by the outer fail-open and the guard would
    quietly never fire, which is exactly the failure this pins."""
    import inspect
    import database_pg
    import database
    for mod in (database_pg, database):
        cls = (database_pg.PostgresDatabase
               if mod is database_pg else database.Database)
        src = inspect.getsource(cls.add_action_item)
        selects = [ln for ln in src.splitlines()
                   if 'item_id, task, child_name' in ln]
        assert len(selects) == 3, f"{mod.__name__}: expected 3 dedup SELECTs"
        for ln in selects:
            assert 'dismissed_at' in ln, f"{mod.__name__}: {ln.strip()!r}"


# ---- end-to-end, SQLite ----------------------------------------------------

def test_off_unattributed_folds_into_dismissed_kid_row(temp_db, guard_off):
    """TODAY'S BEHAVIOUR, pinned. This is the loss the guard closes: the
    unattributed arrival returns the dismissed row's id and is never stored."""
    a = _add(temp_db, 'Bring water shoes', deadline='2026-07-01',
             child='Jonah', src='em-1')
    temp_db.dismiss_action_item('u1', a)
    b = _add(temp_db, 'Bring water shoes', deadline='2026-07-01',
             child='Family', src='em-2')
    assert a == b


def test_on_unattributed_does_not_fold_into_dismissed_kid_row(
        temp_db, guard_on):
    a = _add(temp_db, 'Bring water shoes', deadline='2026-07-01',
             child='Jonah', src='em-1')
    temp_db.dismiss_action_item('u1', a)
    b = _add(temp_db, 'Bring water shoes', deadline='2026-07-01',
             child='Family', src='em-2')
    assert a != b
    # ...and it is really STORED, not merely given a different id.
    stored = temp_db.get_action_item(b)
    assert stored is not None
    assert (stored.get('task') or '') == 'Bring water shoes'
    assert stored.get('dismissed_at') is None


def test_on_unknown_and_blank_are_treated_the_same_as_family(
        temp_db, guard_on):
    for generic in ('Unknown', '', None, 'Both'):
        a = _add(temp_db, f'Sign the {generic!r} form', deadline='2026-07-02',
                 child='Jonah', src=f'em-a-{generic}')
        temp_db.dismiss_action_item('u1', a)
        b = _add(temp_db, f'Sign the {generic!r} form', deadline='2026-07-02',
                 child=generic, src=f'em-b-{generic}')
        assert a != b, generic


def test_on_non_dismissed_kid_row_still_folds(temp_db, guard_on):
    """The guard is scoped to the UNRECOVERABLE case only. A visible row still
    absorbs the unattributed re-arrival, so reminder-spam collapse survives."""
    a = _add(temp_db, 'Bring water shoes', deadline='2026-07-03',
             child='Jonah', src='em-1')
    b = _add(temp_db, 'Bring water shoes', deadline='2026-07-03',
             child='Family', src='em-2')
    assert a == b


def test_on_both_generic_still_folds_even_when_dismissed(temp_db, guard_on):
    """The genuine re-arrival case. Two generic rows share no kid claim, so
    there is no sibling's decision to inherit."""
    a = _add(temp_db, 'Return the library book', deadline='2026-07-04',
             child='Family', src='em-1')
    temp_db.dismiss_action_item('u1', a)
    b = _add(temp_db, 'Return the library book', deadline='2026-07-04',
             child='Unknown', src='em-2')
    assert a == b


def test_on_kid_named_into_dismissed_kid_named_unchanged(temp_db, guard_on):
    """Overlapping scopes still fold (a dismissal on the narrower row holds),
    and disjoint scopes still stay separate. Neither is this guard's business."""
    a = _add(temp_db, 'Bring water shoes', deadline='2026-07-05',
             child='Jonah', src='em-1')
    temp_db.dismiss_action_item('u1', a)
    b = _add(temp_db, 'Bring water shoes', deadline='2026-07-05',
             child='Benjamin,Jonah', src='em-2')
    assert a == b

    c = _add(temp_db, 'Bring water shoes', deadline='2026-07-06',
             child='Aurora', src='em-3')
    temp_db.dismiss_action_item('u1', c)
    d = _add(temp_db, 'Bring water shoes', deadline='2026-07-06',
             child='Anaya', src='em-4')
    assert c != d


def test_on_amount_signature_stage(temp_db, guard_on):
    """Stage 2c has the same empty-scope hole. Different wording, same bill."""
    a = _add(temp_db, 'Pay $35.00 (Extended Day)', deadline='2026-07-07',
             child='Jonah', src='em-1')
    temp_db.dismiss_action_item('u1', a)
    b = _add(temp_db, 'Pay upcoming amount of $35.00 now', deadline='2026-07-07',
             child='Family', src='em-2')
    assert a != b


def test_off_amount_signature_stage_folds(temp_db, guard_off):
    a = _add(temp_db, 'Pay $35.00 (Extended Day)', deadline='2026-07-07',
             child='Jonah', src='em-1')
    temp_db.dismiss_action_item('u1', a)
    b = _add(temp_db, 'Pay upcoming amount of $35.00 now', deadline='2026-07-07',
             child='Family', src='em-2')
    assert a == b


def test_on_fuzzy_stage(temp_db, guard_on):
    """Stage 2 (word-overlap) — the stage whose own comment already records
    this hazard in the other direction."""
    a = _add(temp_db, 'Complete the Selby bus contract form', deadline='2026-07-08',
             child='Jonah', src='em-1')
    temp_db.dismiss_action_item('u1', a)
    b = _add(temp_db, 'Complete Selby bus contract form please',
             deadline='2026-07-08', child='Family', src='em-2')
    assert a != b


def test_off_fuzzy_stage_folds(temp_db, guard_off):
    a = _add(temp_db, 'Complete the Selby bus contract form', deadline='2026-07-08',
             child='Jonah', src='em-1')
    temp_db.dismiss_action_item('u1', a)
    b = _add(temp_db, 'Complete Selby bus contract form please',
             deadline='2026-07-08', child='Family', src='em-2')
    assert a == b


def test_stage1_same_source_email_is_untouched(temp_db, guard_on):
    """Stage 1 keys on source_email_id and reads no kid scope at all. The
    guard must not have leaked into it — a genuine same-email re-parse still
    dedups."""
    a = _add(temp_db, 'Bring water shoes', deadline='2026-07-09',
             child='Jonah', src='em-same')
    temp_db.dismiss_action_item('u1', a)
    b = _add(temp_db, 'Bring water shoes', deadline='2026-07-09',
             child='Family', src='em-same')
    assert a == b
