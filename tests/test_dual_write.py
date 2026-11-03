"""Tests for dual_write.py — the Phase 3 shim (dark by default, see
docs/postgres/CHARTER.md). These tests use small stub classes rather than
real Database/PostgresDatabase instances, so they exercise the SHIM's own
dispatch/error-isolation logic in isolation — fast, no SQLite/Postgres
required. The one exception is test_write_methods_exist_on_both_backends,
which checks the real classes to catch drift as database.py/database_pg.py
keep changing.
"""

import os

import pytest

import dual_write
from dual_write import DualWriteDatabase, WRITE_METHODS, dual_write_enabled


class _StubPrimary:
    def __init__(self):
        self.calls = []

    def get_user(self, user_id):
        self.calls.append(('get_user', user_id))
        return {'id': user_id, 'email': 'x@example.com'}

    def update_user(self, user_id, **kwargs):
        self.calls.append(('update_user', user_id, kwargs))
        return True

    def mark_survey_answered(self, user_id, answer):
        self.calls.append(('mark_survey_answered', user_id, answer))
        return True


class _StubSecondary:
    def __init__(self, raise_on=None):
        self.calls = []
        self._raise_on = raise_on or set()

    def update_user(self, user_id, **kwargs):
        if 'update_user' in self._raise_on:
            raise RuntimeError("secondary boom")
        self.calls.append(('update_user', user_id, kwargs))
        return True

    def mark_survey_answered(self, user_id, answer):
        self.calls.append(('mark_survey_answered', user_id, answer))
        return True


@pytest.fixture(autouse=True)
def _clear_flag(monkeypatch):
    monkeypatch.delenv('DUAL_WRITE_ENABLED', raising=False)


def test_dual_write_enabled_reads_env_at_call_time(monkeypatch):
    assert dual_write_enabled() is False
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    assert dual_write_enabled() is True
    monkeypatch.setenv('DUAL_WRITE_ENABLED', 'true')
    assert dual_write_enabled() is True
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '0')
    assert dual_write_enabled() is False


def test_flag_off_never_touches_secondary(monkeypatch):
    monkeypatch.delenv('DUAL_WRITE_ENABLED', raising=False)
    primary = _StubPrimary()
    factory_calls = []

    def factory():
        factory_calls.append(1)
        return _StubSecondary()

    db = DualWriteDatabase(primary, secondary_factory=factory)
    result = db.update_user('u1', display_name='New Name')

    assert result is True
    assert primary.calls == [('update_user', 'u1', {'display_name': 'New Name'})]
    assert factory_calls == []  # secondary never even constructed


def test_flag_on_mirrors_write_method_to_secondary(monkeypatch):
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    primary = _StubPrimary()
    secondary = _StubSecondary()

    db = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    result = db.mark_survey_answered('u1', 'yes')

    assert result is True  # primary's return value
    assert primary.calls == [('mark_survey_answered', 'u1', 'yes')]
    assert secondary.calls == [('mark_survey_answered', 'u1', 'yes')]


def test_flag_on_read_method_never_mirrored(monkeypatch):
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    primary = _StubPrimary()
    factory_calls = []

    def factory():
        factory_calls.append(1)
        return _StubSecondary()

    db = DualWriteDatabase(primary, secondary_factory=factory)
    result = db.get_user('u1')

    assert result == {'id': 'u1', 'email': 'x@example.com'}
    assert factory_calls == []  # get_user isn't in WRITE_METHODS -> never mirrored


def test_secondary_failure_is_caught_and_logged_not_raised(monkeypatch):
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    primary = _StubPrimary()
    secondary = _StubSecondary(raise_on={'update_user'})

    db = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    result = db.update_user('u1', display_name='New Name')  # must not raise

    assert result is True  # primary's result still comes back
    assert len(db.divergences) == 1
    assert db.divergences[0]['method'] == 'update_user'
    assert 'secondary boom' in db.divergences[0]['error']


def test_secondary_factory_none_is_safe(monkeypatch):
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    primary = _StubPrimary()
    db = DualWriteDatabase(primary, secondary_factory=None)

    result = db.update_user('u1', display_name='New Name')  # must not raise
    assert result is True
    assert db.divergences == []  # nothing to mirror to -> silently a no-op


def test_secondary_constructed_lazily_only_once(monkeypatch):
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    primary = _StubPrimary()
    factory_calls = []

    def factory():
        factory_calls.append(1)
        return _StubSecondary()

    db = DualWriteDatabase(primary, secondary_factory=factory)
    db.update_user('u1', display_name='A')
    db.update_user('u1', display_name='B')

    assert len(factory_calls) == 1  # built once, reused


def test_non_write_attribute_passthrough(monkeypatch):
    primary = _StubPrimary()
    db = DualWriteDatabase(primary)
    # 'calls' is not a method on _StubPrimary that's callable in the
    # WRITE_METHODS sense (it's a list) -- confirm plain passthrough works
    # for arbitrary primary attributes, not just methods.
    assert db.calls == []


def test_write_methods_exist_on_both_backends():
    """Regression guard: every name in WRITE_METHODS must exist as a real
    method on BOTH Database and PostgresDatabase, or the shim would raise
    AttributeError trying to mirror it. This is exactly the class of gap
    the module docstring describes finding by hand (add_judge_shadow_result
    etc.) -- this test makes it a standing, automatic check instead of a
    one-time audit that goes stale as both files keep changing."""
    from database import Database
    from database_pg import PostgresDatabase

    missing_sqlite = [m for m in WRITE_METHODS if not hasattr(Database, m)]
    missing_pg = [m for m in WRITE_METHODS if not hasattr(PostgresDatabase, m)]

    assert missing_sqlite == [], (
        f"WRITE_METHODS contains names not on Database: {missing_sqlite}")
    assert missing_pg == [], (
        f"WRITE_METHODS contains names not on PostgresDatabase: {missing_pg} "
        f"-- these need translating in database_pg.py before they can be "
        f"dual-written, or removing from WRITE_METHODS if they're not real "
        f"write paths.")


def test_write_methods_does_not_include_known_id_generating_methods():
    """The id-generating methods listed in the module docstring must never
    appear in WRITE_METHODS -- calling them on both backends independently
    would give the same conceptual row two different ids. This test exists
    so a future edit can't silently re-add one of these without deliberately
    reading (and updating) the module docstring's reasoning first."""
    id_generating = {
        'create_user', 'add_child', 'create_entity', 'add_recipient',
        'create_scan_job', 'create_referral', 'create_digest_job',
        'upsert_discovered_kid', 'upsert_extracted_entity',
        'update_kid_profile', 'upsert_class_life_entry',
        'ensure_owner_parent', 'ensure_recipient_parent',
        'add_label_parent', 'create_held_digest', 'insert_household',
        'create_household_invite', 'add_to_waitlist', 'add_watched_sender',
        'insert_briefing_snapshot', 'insert_draft_event', 'log_admin_action',
        'propagate_kid_correction', 'resolve_classification_outcomes',
        'save_history_items', 'start_aggregator_run',
        'upsert_demo_funnel_lead',
    }
    overlap = id_generating & WRITE_METHODS
    assert overlap == set(), (
        f"ID-generating methods must not be in WRITE_METHODS: {overlap}")


def test_write_methods_excludes_non_pk_id_generating_methods():
    """Found 2026-09-01: mark_reauth_required doesn't create a new
    primary-keyed row (it's an UPDATE), so it dodged the id-generation scan
    the test above pins -- but it mints its own reconnect_episode_id via
    uuid.uuid4() independently inside the method body. Dual-writing it
    naively would give SQLite and Postgres two different episode ids for
    the same reauth episode, silently, forever. Same failure shape as a
    primary-key mismatch, narrower blast radius. Removed from WRITE_METHODS
    the same session this was found; this test is what stops it from
    quietly coming back."""
    non_pk_id_generating = {'mark_reauth_required'}
    overlap = non_pk_id_generating & WRITE_METHODS
    assert overlap == set(), (
        f"Methods that mint their own non-PK identifying value must not be "
        f"in WRITE_METHODS (dual-write would give each backend a different "
        f"value): {overlap}")


def test_dual_write_audit_is_clean():
    """Runs the mechanical re-derivation (scripts/dual_write_audit.py) as a
    standing test, not a one-time manual read. Fails if a future edit adds
    a WRITE_METHODS entry that doesn't exist on both backends, or that
    carries an id-generation pattern (PK or the non-PK case above) --
    exactly the two ways this file's own safety claims can go stale.
    Deliberately does NOT fail on new write-capable methods that aren't yet
    in WRITE_METHODS (candidates_not_yet_covered) -- deciding to cover a
    new method is a judgment call for a human, not something this test
    should force."""
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))
    import dual_write_audit

    result = dual_write_audit.audit()
    assert result['missing_from_database_py'] == [], result
    assert result['missing_from_database_pg_py'] == [], result
    assert result['id_gen_violations'] == [], result
    assert result['clean'] is True, result


def test_unsubscribe_scope_writes_are_mirrored(monkeypatch):
    """A partner's own-copy stop and an address opt-out must reach the second
    database too, or a later switch would quietly start mailing people who
    said stop (Astra's review of PR 616)."""
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')

    class _Rec:
        def __init__(self):
            self.calls = []

        def __getattr__(self, name):
            def _m(*a, **k):
                self.calls.append((name, a, k))
                return True
            return _m

    primary, secondary = _Rec(), _Rec()
    db = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    db.set_digest_copy_stopped('u1', True)
    db.suppress_email('a@example.com', source='address_link')
    db.unsuppress_email('a@example.com')
    expected = [
        ('set_digest_copy_stopped', ('u1', True), {}),
        ('suppress_email', ('a@example.com',), {'source': 'address_link'}),
        ('unsuppress_email', ('a@example.com',), {}),
    ]
    assert primary.calls == expected
    assert secondary.calls == expected
