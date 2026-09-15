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

    def apply_memory_decisions(self, user_id, snapshot, accepted, current_sources, build_id,
                               *, acceptance_time):
        self.calls.append(('apply_memory_decisions', accepted))
        return {'applied': [{'decision_key': 'keep-me'}], 'reused': [],
                'rejected': [{'decision_key': 'reject-me', 'reason': 'bad'}]}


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

    def apply_memory_decisions(self, user_id, snapshot, accepted, current_sources, build_id,
                               *, acceptance_time):
        self.calls.append(('apply_memory_decisions', accepted))
        return {'applied': [{'decision_key': item.get('decision_key') for item in accepted}],
                'reused': [], 'rejected': []}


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


def test_memory_mirror_filters_rejected_decisions(monkeypatch):
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    primary, secondary = _StubPrimary(), _StubSecondary()
    db = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    decisions = [{'decision_key': 'keep-me'}, {'decision_key': 'reject-me'}]
    result = db.apply_memory_decisions(
        'u1', {}, decisions, [], 'b1', acceptance_time='2026-09-14 03:00:00')
    assert result['rejected']
    assert secondary.calls == [('apply_memory_decisions', [decisions[0]])]


def test_memory_mirror_secondary_rejection_is_visible(monkeypatch):
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    primary, secondary = _StubPrimary(), _StubSecondary()
    secondary.apply_memory_decisions = lambda *args, **kwargs: {
        'applied': [], 'reused': [], 'rejected': [{'reason': 'bad'}]}
    db = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    db.apply_memory_decisions(
        'u1', {}, [{'decision_key': 'keep-me'}], [], 'b1',
        acceptance_time='2026-09-14 03:00:00')
    assert len(db.divergences) == 1


def test_memory_mirror_normalizes_decision_container(monkeypatch):
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    primary, secondary = _StubPrimary(), _StubSecondary()
    db = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    decision = {'decision_key': 'keep-me'}
    db.apply_memory_decisions(
        'u1', {}, {'decisions': [decision]}, [], 'b1',
        acceptance_time='2026-09-14 03:00:00')
    assert secondary.calls == [('apply_memory_decisions', [decision])]


def test_memory_mirror_normalizes_keyword_decision_container(monkeypatch):
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    primary, secondary = _StubPrimary(), _StubSecondary()
    db = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    decision = {'decision_key': 'keep-me'}
    db.apply_memory_decisions(
        user_id='u1', snapshot={}, accepted={'mutations': [decision]},
        current_sources=[], build_id='b1', acceptance_time='2026-09-14 03:00:00')
    assert secondary.calls == [('apply_memory_decisions', [decision])]


def test_memory_mirror_sanitizes_secondary_memory_exception(monkeypatch, capsys):
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    primary, secondary = _StubPrimary(), _StubSecondary()

    def fail_with_secret(*args, **kwargs):
        raise RuntimeError('PRIVATE-SOURCE-MARKER')

    secondary.apply_memory_decisions = fail_with_secret
    db = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    db.apply_memory_decisions(
        'u1', {}, [{'decision_key': 'keep-me'}], [], 'b1',
        acceptance_time='2026-09-14 03:00:00')
    captured = capsys.readouterr()
    assert 'PRIVATE-SOURCE-MARKER' not in captured.out
    assert 'PRIVATE-SOURCE-MARKER' not in repr(db.divergences)
    assert db.divergences[0]['error'] == 'RuntimeError: secondary memory write failed'


def test_real_memory_mirror_preserves_timestamps_and_snapshot_digest(
    monkeypatch, tmp_path,
):
    from database import Database

    primary = Database(db_path=str(tmp_path / 'primary.db'))
    secondary = Database(db_path=str(tmp_path / 'secondary.db'))
    owner = 'mirror-owner'
    for instance in (primary, secondary):
        with instance._connection() as conn:
            conn.execute(
                "INSERT INTO users (id,email,google_id) VALUES (?,?,?)",
                (owner, f'{owner}@example.com', f'{owner}-google'))
    decision = {
        'decision_key': 'mirror-context', 'action': 'create', 'kind': 'context',
        'context_id': 'mirror-context', 'revision': 0,
        'fields': {
            'context_type': 'pickup_policy',
            'description': 'Aunt Maya may pick up Jack after school.',
        },
        'source_email_id': 'mirror-mail',
        'source_mailbox_user_id': 'mirror-mailbox',
        'source_timestamp': '2026-09-12 09:00:00',
        'evidence_quote': 'Pickup policy: Aunt Maya may pick up Jack after school.',
    }
    source = {
        'gmail_id': 'mirror-mail', 'source_mailbox_user_id': 'mirror-mailbox',
        'source_timestamp': '2026-09-12 09:00:00', 'subject': 'Pickup policy',
        'body': 'Pickup policy: Aunt Maya may pick up Jack after school.',
    }
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    wrapper = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    result = wrapper.apply_memory_decisions(
        owner, {'owner_id': owner, 'facts': [], 'manifest': {}}, [decision],
        [source], 'mirror-build', acceptance_time='2026-09-14 03:00:00')
    assert result['applied'][0]['acceptance_time'] == '2026-09-14 03:00:00'
    assert wrapper.divergences == []

    snapshots = [instance.get_briefing_memory_snapshot(owner, '2026-09-14')
                 for instance in (primary, secondary)]
    assert snapshots[0]['manifest']['input_digest'] == snapshots[1]['manifest']['input_digest']
    rows = []
    for instance in (primary, secondary):
        with instance._connection() as conn:
            rows.append(conn.execute(
                "SELECT created_at, updated_at FROM briefing_context_facts "
                "WHERE user_id=? AND context_id=?",
                (owner, 'mirror-context')).fetchone())
    assert rows == [
        ('2026-09-14 03:00:00', '2026-09-14 03:00:00'),
        ('2026-09-14 03:00:00', '2026-09-14 03:00:00'),
    ]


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
