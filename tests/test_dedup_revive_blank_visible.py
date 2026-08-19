"""DEDUP_REVIVE_BLANK_VISIBLE (default OFF) — the VISIBLE half of the
blank-vs-named-twin problem.

Anchor: the briefing already shows "Field trip" with Lucie on it, and that
Lucie was a GUESS. A new email about the same trip arrives door-blank ("we
now know we should not put a name on it"). Today the fold keeps one row
(good) and keeps Lucie (bad): the honest unlabeled version is eaten and the
parent keeps seeing the wrong name.

ON = still fold (no duplicate trip), then UNCONFIRM the survivor:
child_name='', door_kid_source='blank', kid_write_source='machine' when the
restamp column exists. A parent's own edit (kid_write_source='user') and a
real clue (door_kid_source in _DOOR_REAL_CLUE_SOURCES) are never cleared.
Dismissed twins belong to DEDUP_SCOPE_ASYMMETRY_GUARD, not this flag.

Every assertion runs against the SHARED predicate + orchestrator
(database._dedup_revive_blank_unconfirms / _maybe_unconfirm_blank_survivor,
which database_pg imports by name), so SQLite and Postgres cannot drift.
"""
import uuid

import pytest

from database import (
    _dedup_revive_blank_unconfirms,
    _dedup_revive_blank_visible_enabled,
    _DOOR_REAL_CLUE_SOURCES,
    _kid_scope_set,
)


def _add_action(db, task, deadline=None, child=None, src=None,
                item_type='action', user='u1', door=None):
    return db.add_action_item(str(uuid.uuid4()), task, user, deadline=deadline,
                              child_name=child, source_email_id=src,
                              item_type=item_type, door_kid_source=door)


def _add_event(db, title, start, child=None, src=None, user='u1', door=None):
    return db.add_pending_event(str(uuid.uuid4()), title, start,
                                child_name=child, source_email_id=src,
                                user_id=user, door_kid_source=door)


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.setenv('DEDUP_REVIVE_BLANK_VISIBLE', '1')
    yield


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.delenv('DEDUP_REVIVE_BLANK_VISIBLE', raising=False)
    yield


# ---- the flag itself -------------------------------------------------------

def test_flag_defaults_off(flag_off):
    assert _dedup_revive_blank_visible_enabled() is False


def test_flag_reads_truthy_values(monkeypatch):
    for v in ('1', 'true', 'YES', 'on'):
        monkeypatch.setenv('DEDUP_REVIVE_BLANK_VISIBLE', v)
        assert _dedup_revive_blank_visible_enabled() is True
    for v in ('0', 'false', '', 'garbage'):
        monkeypatch.setenv('DEDUP_REVIVE_BLANK_VISIBLE', v)
        assert _dedup_revive_blank_visible_enabled() is False


# ---- the shared predicate --------------------------------------------------

def test_predicate_is_inert_when_flag_off(flag_off):
    assert _dedup_revive_blank_unconfirms(
        set(), 'blank', 'Lucie', None, None, None) is False


def test_predicate_fires_only_on_the_full_case(flag_on):
    # door-blank incoming + visible guessed-name survivor -> UNCONFIRM
    assert _dedup_revive_blank_unconfirms(
        set(), 'blank', 'Lucie', None, None, None) is True
    # incoming door did not say blank (None = door never ran) -> name stays
    assert _dedup_revive_blank_unconfirms(
        set(), None, 'Lucie', None, None, None) is False
    assert _dedup_revive_blank_unconfirms(
        set(), '', 'Lucie', None, None, None) is False
    # incoming names a kid itself -> not this flag's case
    assert _dedup_revive_blank_unconfirms(
        {'jack'}, 'blank', 'Lucie', None, None, None) is False
    # survivor dismissed -> the asymmetry guard owns dismissed twins
    assert _dedup_revive_blank_unconfirms(
        set(), 'blank', 'Lucie', '2026-08-09', None, None) is False
    # survivor generic (Family/blank) -> nothing to unconfirm
    assert _dedup_revive_blank_unconfirms(
        set(), 'blank', 'Family', None, None, None) is False
    assert _dedup_revive_blank_unconfirms(
        set(), 'blank', '', None, None, None) is False


def test_predicate_protects_user_writes_and_real_clues(flag_on):
    # a parent's own edit is never cleared
    assert _dedup_revive_blank_unconfirms(
        set(), 'blank', 'Lucie', None, None, 'user') is False
    # a real clue is never cleared — all six spec'd sources
    for clue in sorted(_DOOR_REAL_CLUE_SOURCES):
        assert _dedup_revive_blank_unconfirms(
            set(), 'blank', 'Lucie', None, clue, None) is False, clue
    # promoter leftovers / NULL / 'blank' on a named row are guesses
    for guess in (None, '', 'blank', 'promoter', 'camp_fallback'):
        assert _dedup_revive_blank_unconfirms(
            set(), 'blank', 'Lucie', None, guess, None) is True, guess


def test_predicate_clue_vocabulary_is_the_spec_list():
    assert _DOOR_REAL_CLUE_SOURCES == frozenset({
        'clue_title_names', 'clue_title_contradiction', 'clue_grade',
        'clue_class', 'clue_typed_program', 'clue_sender_memory',
    })


def test_predicate_fails_open_on_bad_input(flag_on):
    class _Boom:
        def __bool__(self):
            raise RuntimeError('boom')

    # An exception must leave today's behaviour (name stays) in place.
    assert _dedup_revive_blank_unconfirms(
        _Boom(), 'blank', 'Lucie', None, None, None) is False


# ---- database_pg parity ----------------------------------------------------

def test_database_pg_imports_the_same_objects():
    """Parity is by IMPORT, not by re-implementation, so the two backends
    cannot drift. If someone forks the logic, this test is the tripwire."""
    import database_pg
    import database
    assert database_pg._dedup_revive_blank_unconfirms \
        is database._dedup_revive_blank_unconfirms
    assert database_pg._maybe_unconfirm_blank_survivor \
        is database._maybe_unconfirm_blank_survivor


def test_both_backends_call_the_helper_at_every_fold():
    """Three action stages (2b/2c/2) + two event folds (rescan-drift,
    same-date) per backend. A missing call site would silently keep the
    guessed name at that fold, which is exactly the failure this pins."""
    import inspect
    import database_pg
    import database
    for mod, cls in ((database, database.Database),
                     (database_pg, database_pg.PostgresDatabase)):
        actions = inspect.getsource(cls.add_action_item)
        events = inspect.getsource(cls.add_pending_event)
        assert actions.count('_maybe_unconfirm_blank_survivor(') == 3, \
            f"{mod.__name__}: expected 3 action call sites"
        assert events.count('_maybe_unconfirm_blank_survivor(') == 2, \
            f"{mod.__name__}: expected 2 event call sites"


# ---- end-to-end, actions (SQLite) -----------------------------------------

def test_off_blank_folds_and_name_stays(temp_db, flag_off):
    """TODAY'S BEHAVIOUR, pinned: OFF is byte-identical — the fold happens
    and the guessed name survives."""
    a = _add_action(temp_db, 'Sign the field trip form',
                    deadline='2026-09-01', child='Lucie', src='em-1')
    b = _add_action(temp_db, 'Sign the field trip form',
                    deadline='2026-09-01', child='', src='em-2', door='blank')
    assert a == b
    stored = temp_db.get_action_item(a)
    assert stored['child_name'] == 'Lucie'


def test_on_blank_folds_and_guess_is_cleared(temp_db, flag_on):
    """The whole point: still one row (no duplicate trip), but the survivor
    loses the unsupported guess."""
    a = _add_action(temp_db, 'Sign the field trip form',
                    deadline='2026-09-01', child='Lucie', src='em-1')
    b = _add_action(temp_db, 'Sign the field trip form',
                    deadline='2026-09-01', child='', src='em-2', door='blank')
    assert a == b
    stored = temp_db.get_action_item(a)
    assert stored['child_name'] == ''
    assert stored['door_kid_source'] == 'blank'
    assert stored.get('dismissed_at') is None


def test_on_incoming_without_door_blank_keeps_the_name(temp_db, flag_on):
    """A merely-unattributed arrival (door never ran) is NOT the door saying
    blank. The name stays."""
    a = _add_action(temp_db, 'Sign the field trip form',
                    deadline='2026-09-02', child='Lucie', src='em-1')
    b = _add_action(temp_db, 'Sign the field trip form',
                    deadline='2026-09-02', child='Family', src='em-2')
    assert a == b
    assert temp_db.get_action_item(a)['child_name'] == 'Lucie'


def test_on_dismissed_twin_is_untouched(temp_db, flag_on, monkeypatch):
    """Dismissed twins belong to DEDUP_SCOPE_ASYMMETRY_GUARD, not here.
    With that guard OFF the fold still happens and the name stays."""
    monkeypatch.delenv('DEDUP_SCOPE_ASYMMETRY_GUARD', raising=False)
    a = _add_action(temp_db, 'Sign the field trip form',
                    deadline='2026-09-03', child='Lucie', src='em-1')
    temp_db.dismiss_action_item('u1', a)
    b = _add_action(temp_db, 'Sign the field trip form',
                    deadline='2026-09-03', child='', src='em-2', door='blank')
    assert a == b
    stored = temp_db.get_action_item(a)
    assert stored['child_name'] == 'Lucie'
    assert stored['dismissed_at'] is not None


def test_on_real_clue_survivor_keeps_the_name(temp_db, flag_on):
    """A name a real clue put there (her name in the title, her grade only,
    that teacher's old greeting) is not a guess."""
    a = _add_action(temp_db, 'Sign the field trip form',
                    deadline='2026-09-04', child='Lucie', src='em-1',
                    door='clue_title_names')
    b = _add_action(temp_db, 'Sign the field trip form',
                    deadline='2026-09-04', child='', src='em-2', door='blank')
    assert a == b
    stored = temp_db.get_action_item(a)
    assert stored['child_name'] == 'Lucie'
    assert stored['door_kid_source'] == 'clue_title_names'


def test_on_user_write_survivor_keeps_the_name(temp_db, flag_on):
    """If the parent put the name there herself, we leave it. The restamp
    column (kid_write_source) is not on main yet, so add it here the way the
    restamp migration will and stamp a user write."""
    with temp_db._connection() as conn:
        try:
            conn.execute(
                "ALTER TABLE action_items ADD COLUMN kid_write_source TEXT")
            conn.commit()
        except Exception:
            pass  # already added by a prior test in this session
    a = _add_action(temp_db, 'Sign the field trip form',
                    deadline='2026-09-05', child='Lucie', src='em-1')
    with temp_db._connection() as conn:
        conn.execute(
            "UPDATE action_items SET kid_write_source = 'user' "
            "WHERE item_id = ?", (a,))
        conn.commit()
    b = _add_action(temp_db, 'Sign the field trip form',
                    deadline='2026-09-05', child='', src='em-2', door='blank')
    assert a == b
    stored = temp_db.get_action_item(a)
    assert stored['child_name'] == 'Lucie'
    assert stored['kid_write_source'] == 'user'


def test_on_machine_stamp_written_when_column_exists(temp_db, flag_on):
    """When the restamp column exists and the unconfirm fires, the survivor
    is stamped kid_write_source='machine' so a later parent tap wins."""
    with temp_db._connection() as conn:
        try:
            conn.execute(
                "ALTER TABLE action_items ADD COLUMN kid_write_source TEXT")
            conn.commit()
        except Exception:
            pass
    a = _add_action(temp_db, 'Sign the field trip form',
                    deadline='2026-09-06', child='Lucie', src='em-1')
    b = _add_action(temp_db, 'Sign the field trip form',
                    deadline='2026-09-06', child='', src='em-2', door='blank')
    assert a == b
    stored = temp_db.get_action_item(a)
    assert stored['child_name'] == ''
    assert stored['door_kid_source'] == 'blank'
    assert stored['kid_write_source'] == 'machine'


def test_on_both_generic_still_folds_untouched(temp_db, flag_on):
    """Reminder spam: generic into generic still folds and there is no name
    to unconfirm (survivor scope is empty)."""
    a = _add_action(temp_db, 'Return the library book',
                    deadline='2026-09-07', child='Family', src='em-1')
    b = _add_action(temp_db, 'Return the library book',
                    deadline='2026-09-07', child='', src='em-2', door='blank')
    assert a == b
    assert temp_db.get_action_item(a)['child_name'] == 'Family'


def test_on_disjoint_kid_scopes_still_blocked(temp_db, flag_on):
    """Kid-named into a DIFFERENT kid-named twin is still the existing
    disjoint-scope guard's business — two rows, both names intact."""
    a = _add_action(temp_db, 'Bring water shoes', deadline='2026-09-08',
                    child='Aurora', src='em-1')
    b = _add_action(temp_db, 'Bring water shoes', deadline='2026-09-08',
                    child='Anaya', src='em-2')
    assert a != b
    assert temp_db.get_action_item(a)['child_name'] == 'Aurora'
    assert temp_db.get_action_item(b)['child_name'] == 'Anaya'


def test_on_amount_signature_stage_clears_guess(temp_db, flag_on):
    """Stage 2c (different wording, same bill) — same unconfirm applies."""
    a = _add_action(temp_db, 'Pay $35.00 (Extended Day)',
                    deadline='2026-09-09', child='Lucie', src='em-1')
    b = _add_action(temp_db, 'Pay upcoming amount of $35.00 now',
                    deadline='2026-09-09', child='', src='em-2', door='blank')
    assert a == b
    assert temp_db.get_action_item(a)['child_name'] == ''


def test_on_fuzzy_stage_clears_guess(temp_db, flag_on):
    """Stage 2 (word-overlap follow-up email) — same unconfirm applies."""
    a = _add_action(temp_db, 'Complete the Selby bus contract form',
                    deadline='2026-09-10', child='Lucie', src='em-1')
    b = _add_action(temp_db, 'Complete Selby bus contract form please',
                    deadline='2026-09-10', child='', src='em-2', door='blank')
    assert a == b
    assert temp_db.get_action_item(a)['child_name'] == ''


# ---- end-to-end, events (SQLite) -------------------------------------------

def test_off_event_fold_keeps_guess(temp_db, flag_off):
    a = _add_event(temp_db, 'Field trip to the aquarium',
                   '2026-09-15T09:00:00', child='Lucie', src='em-1')
    b = _add_event(temp_db, 'Field trip to the aquarium',
                   '2026-09-15T09:00:00', child='', src='em-2', door='blank')
    assert a == b
    assert temp_db.get_pending_event(a)['child_name'] == 'Lucie'


def test_on_event_fold_clears_guess(temp_db, flag_on):
    a = _add_event(temp_db, 'Field trip to the aquarium',
                   '2026-09-15T09:00:00', child='Lucie', src='em-1')
    b = _add_event(temp_db, 'Field trip to the aquarium',
                   '2026-09-15T09:00:00', child='', src='em-2', door='blank')
    assert a == b
    stored = temp_db.get_pending_event(a)
    assert stored['child_name'] == ''
    assert stored['door_kid_source'] == 'blank'


def test_on_event_fold_keeps_real_clue_kid(temp_db, flag_on):
    """A survivor whose name came from a real clue stays named even when a
    door-blank copy of the same event arrives."""
    a = _add_event(temp_db, 'Field trip to the botanic garden',
                   '2026-09-16T09:00:00', child='Lucie', src='em-1',
                   door='clue_grade')
    b = _add_event(temp_db, 'Field trip to the botanic garden',
                   '2026-09-16T09:00:00', child='', src='em-2', door='blank')
    assert a == b
    assert temp_db.get_pending_event(a)['child_name'] == 'Lucie'


def test_on_dismissed_event_twin_untouched(temp_db, flag_on):
    a = _add_event(temp_db, 'Field trip to the zoo',
                   '2026-09-17T09:00:00', child='Lucie', src='em-1')
    temp_db.dismiss_event('u1', a)
    b = _add_event(temp_db, 'Field trip to the zoo',
                   '2026-09-17T09:00:00', child='', src='em-2', door='blank')
    assert a == b
    stored = temp_db.get_pending_event(a)
    assert stored['child_name'] == 'Lucie'
    assert stored['dismissed_at'] is not None


def test_generic_labels_all_yield_empty_scope():
    # The precondition the survivor-names-a-kid check rests on.
    for generic in ('', 'Family', 'Unknown', 'Both', None):
        assert _kid_scope_set(generic) == set()
