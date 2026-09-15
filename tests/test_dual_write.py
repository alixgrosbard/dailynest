"""Tests for dual_write.py — the Phase 3 shim (dark by default, see
docs/postgres/CHARTER.md). These tests use small stub classes rather than
real Database/PostgresDatabase instances, so they exercise the SHIM's own
dispatch/error-isolation logic in isolation — fast, no SQLite/Postgres
required. The one exception is test_write_methods_exist_on_both_backends,
which checks the real classes to catch drift as database.py/database_pg.py
keep changing.
"""

import json
import os

import pytest

import dual_write
from briefing_memory import MemoryReceiptConflict
from database import Database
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


@pytest.mark.parametrize(
    'first_revision, second_revision', [(False, 0), (True, 1)],
)
def test_memory_mirror_rejects_conflicting_same_key_before_primary_write(
        monkeypatch, first_revision, second_revision):
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    primary, secondary = _StubPrimary(), _StubSecondary()
    db = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    decisions = [
        {'decision_key': 'same-key', 'kind': 'context',
         'context_id': 'accepted-context', 'revision': first_revision},
        {'decision_key': 'same-key', 'kind': 'event',
         'item_id': 'rejected-event', 'revision': second_revision},
    ]
    with pytest.raises(MemoryReceiptConflict, match='same-key'):
        db.apply_memory_decisions(
            'u1', {}, decisions, [], 'b1',
            acceptance_time='2026-09-14 03:00:00')
    assert primary.calls == []
    assert secondary.calls == []


def test_memory_mirror_allows_identical_same_key_duplicates(monkeypatch):
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    primary, secondary = _StubPrimary(), _StubSecondary()
    db = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    decision = {'decision_key': 'keep-me', 'kind': 'context',
                'context_id': 'same-input', 'revision': 0}
    result = db.apply_memory_decisions(
        'u1', {}, [decision, dict(decision)], [], 'b1',
        acceptance_time='2026-09-14 03:00:00')
    assert result['applied']
    assert secondary.calls == [('apply_memory_decisions', [decision, decision])]


def test_memory_mirror_ignores_model_owned_timestamp_fields(monkeypatch):
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    primary, secondary = _StubPrimary(), _StubSecondary()
    db = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    decision = {'decision_key': 'keep-me', 'kind': 'context',
                'context_id': 'same-input', 'revision': 0,
                'acceptance_time': 'model-stamp-a'}
    same_input = dict(decision, acceptance_time='model-stamp-b')
    db.apply_memory_decisions(
        'u1', {}, [decision, same_input], [], 'b1',
        acceptance_time='2026-09-14 03:00:00')
    assert secondary.calls == [('apply_memory_decisions', [decision, same_input])]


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


@pytest.mark.parametrize(
    'identity', [
        {'decision_key': ' keep-me '},
        {'memory_ref': ' keep-me '},
    ],
)
def test_memory_mirror_normalizes_padded_decision_identity(monkeypatch, identity):
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    primary, secondary = _StubPrimary(), _StubSecondary()
    db = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    decision = dict(identity, kind='context', context_id='same-input')
    db.apply_memory_decisions(
        'u1', {}, [decision], [], 'b1',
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


@pytest.fixture
def real_sqlite_pg_memory_pair(tmp_path):
    """Opt-in isolated SQLite-primary/Postgres-secondary memory stores."""
    admin_dsn = os.environ.get('DAILYNEST_MEMORY_PG_ADMIN_DSN', '').strip()
    if not admin_dsn:
        pytest.skip('set DAILYNEST_MEMORY_PG_ADMIN_DSN for real mirror cases')
    from alembic import command
    from alembic.config import Config
    from database_pg import PostgresDatabase, _POOLS
    from tests.test_briefing_memory_persistence import (
        _REPO_ROOT, _drop_postgres_case, _fresh_postgres_case,
    )

    name, dsn = _fresh_postgres_case()
    try:
        config = Config(os.path.join(_REPO_ROOT, 'alembic.ini'))
        config.set_main_option('sqlalchemy.url', dsn)
        command.upgrade(config, 'head')
        primary = Database(db_path=str(tmp_path / 'mirror-primary.db'))
        secondary = PostgresDatabase(dsn=dsn)
        yield primary, secondary
    finally:
        pool = _POOLS.pop(dsn, None)
        if pool is not None:
            pool.closeall()
        _drop_postgres_case(name)


def _insert_fixed_mirror_user(instance, owner):
    with instance._connection() as conn:
        if hasattr(conn, 'execute'):
            conn.execute(
                'INSERT INTO users (id,email,google_id) VALUES (?,?,?)',
                (owner, f'{owner}@example.com', f'{owner}-google'))
        else:
            cursor = conn.cursor()
            cursor.execute(
                'INSERT INTO users (id,email,google_id) VALUES (%s,%s,%s)',
                (owner, f'{owner}@example.com', f'{owner}-google'))


def _seed_fixed_mirror_event(instance, owner):
    instance.add_pending_event(
        'mirror-event', 'Practice', '2026-09-24 18:00:00',
        end_time='2026-09-24 20:00:00', user_id=owner,
        source_email_id='mirror-event-old',
        source_mailbox_user_id='mirror-event-mailbox')
    old_quote = 'Practice is September 24 from 6 PM to 8 PM'
    assert instance.register_briefing_item_source(owner, 'event', 'mirror-event', {
        'gmail_id': 'mirror-event-old',
        'source_mailbox_user_id': 'mirror-event-mailbox',
        'source_timestamp': '2026-09-14 12:00:00',
        'body': old_quote,
        '_schedule_field_evidence': {
            'start_time': old_quote, 'end_time': old_quote,
        },
    })


def _mirror_event_state(instance, owner, build):
    event = instance.get_pending_event('mirror-event')
    snapshot = instance.get_briefing_memory_snapshot(owner, '2026-09-15')
    fact = next(f for f in snapshot['facts'] if f['item_id'] == 'mirror-event')
    with instance._connection() as conn:
        if hasattr(conn, 'execute'):
            state = conn.execute(
                'SELECT revision, applied_at FROM briefing_item_state '
                'WHERE user_id=? AND item_kind=? AND item_id=?',
                (owner, 'event', 'mirror-event')).fetchone()
            changes = conn.execute(
                'SELECT accepted_at, old_value, new_value '
                'FROM briefing_schedule_changes WHERE user_id=? '
                'AND event_id=? ORDER BY change_id',
                (owner, 'mirror-event')).fetchall()
            receipt = conn.execute(
                'SELECT decision_key, input_fingerprint, result_json '
                'FROM briefing_memory_receipts WHERE user_id=? AND build_id=?',
                (owner, build)).fetchone()
        else:
            cursor = conn.cursor()
            cursor.execute(
                'SELECT revision, applied_at FROM briefing_item_state '
                'WHERE user_id=%s AND item_kind=%s AND item_id=%s',
                (owner, 'event', 'mirror-event'))
            state = cursor.fetchone()
            cursor.execute(
                'SELECT accepted_at, old_value, new_value '
                'FROM briefing_schedule_changes WHERE user_id=%s '
                'AND event_id=%s ORDER BY change_id',
                (owner, 'mirror-event'))
            changes = cursor.fetchall()
            cursor.execute(
                'SELECT decision_key, input_fingerprint, result_json '
                'FROM briefing_memory_receipts WHERE user_id=%s AND build_id=%s',
                (owner, build))
            receipt = cursor.fetchone()
    return {
        'event': (event['start_time'], event['end_time']),
        'fact': {
            'memory_ref': fact['memory_ref'],
            'revision': fact['revision'],
            'fields': {
                'start_time': fact['fields'].get('start_time'),
                'end_time': fact['fields'].get('end_time'),
            },
            'state': fact['state'],
            'source': fact['source'],
        },
        'state': tuple(state),
        'changes': [tuple(row) for row in changes],
        'manifest_digest': snapshot['manifest']['input_digest'],
        'receipt': (receipt[0], receipt[1],
                    json.loads(receipt[2]) if isinstance(receipt[2], str)
                    else receipt[2]),
    }


def test_real_event_mirror_matches_sqlite_primary_and_pg_secondary(
        monkeypatch, real_sqlite_pg_memory_pair):
    primary, secondary = real_sqlite_pg_memory_pair
    owner = 'fixed-mirror-event-owner'
    for instance in (primary, secondary):
        _insert_fixed_mirror_user(instance, owner)
        _seed_fixed_mirror_event(instance, owner)
    snapshot = primary.get_briefing_memory_snapshot(owner, '2026-09-15')
    source = {
        'gmail_id': 'mirror-event-new',
        'source_mailbox_user_id': 'mirror-event-mailbox',
        'source_timestamp': '2026-09-15 12:00:00',
        'subject': 'Practice moved',
        'body': 'Practice is September 24 from 6:30 PM to 8:30 PM',
    }
    fact = next(f for f in snapshot['facts'] if f['item_id'] == 'mirror-event')
    decision = {
        'decision_key': ' fixed-mirror-event-decision ',
        'memory_ref': fact['memory_ref'], 'item_id': 'mirror-event',
        'kind': 'event', 'revision': fact['revision'], 'action': 'update',
        'reason': 'new schedule confirmed',
        'values': {'start_time': '2026-09-24 18:30:00',
                   'end_time': '2026-09-24 20:30:00'},
        'source_email_id': source['gmail_id'],
        'source_mailbox_user_id': source['source_mailbox_user_id'],
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': source['body'],
        'field_quotes': {'start_time': source['body'],
                         'end_time': source['body']},
    }
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    wrapper = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    result = wrapper.apply_memory_decisions(
        owner, snapshot, [decision], [source], 'fixed-mirror-event-build',
        acceptance_time='2026-09-15 15:00:00+00:00')
    assert result['applied'][0]['acceptance_time'] == '2026-09-15 15:00:00+00:00'
    assert wrapper.divergences == []
    assert _mirror_event_state(
        primary, owner, 'fixed-mirror-event-build') == _mirror_event_state(
            secondary, owner, 'fixed-mirror-event-build')


def test_real_duplicate_key_mixed_batch_cannot_mirror_rejected_raw(
        monkeypatch, real_sqlite_pg_memory_pair):
    primary, secondary = real_sqlite_pg_memory_pair
    owner = 'fixed-duplicate-key-owner'
    for instance in (primary, secondary):
        _insert_fixed_mirror_user(instance, owner)
    source = {
        'gmail_id': 'fixed-context-mail',
        'source_mailbox_user_id': 'fixed-context-mailbox',
        'source_timestamp': '2026-09-15 12:00:00',
        'subject': 'Pickup policy',
        'body': 'Pickup policy: Aunt Maya may pick up Jack after school.',
    }
    context = {
        'decision_key': 'fixed-collision-key', 'action': 'create',
        'kind': 'context', 'context_id': 'fixed-context', 'revision': 0,
        'fields': {
            'context_type': 'pickup_policy',
            'description': 'Aunt Maya may pick up Jack after school.',
        },
        'source_email_id': source['gmail_id'],
        'source_mailbox_user_id': source['source_mailbox_user_id'],
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': source['body'],
    }
    rejected_event = {
        'decision_key': 'fixed-collision-key', 'kind': 'event',
        'item_id': 'rejected-event', 'memory_ref': 'missing-ref',
        'revision': 0, 'action': 'update', 'values': {'end_time': '20:30'},
    }
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    wrapper = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    with pytest.raises(MemoryReceiptConflict, match='fixed-collision-key'):
        wrapper.apply_memory_decisions(
            owner, {'owner_id': owner, 'facts': [], 'manifest': {}},
            [context, rejected_event], [source], 'fixed-collision-build',
            acceptance_time='2026-09-15 15:00:00+00:00')
    assert wrapper._secondary is None
    assert primary.get_briefing_memory_snapshot(owner, '2026-09-15')['facts'] == []
    assert secondary.get_briefing_memory_snapshot(owner, '2026-09-15')['facts'] == []


def test_real_context_parent_mirror_reuses_primary_identity_and_timestamp(
        monkeypatch, real_sqlite_pg_memory_pair):
    primary, secondary = real_sqlite_pg_memory_pair
    owner = 'fixed-context-parent-owner'
    for instance in (primary, secondary):
        _insert_fixed_mirror_user(instance, owner)
        source = {
            'gmail_id': 'fixed-parent-mail',
            'source_mailbox_user_id': 'fixed-parent-mailbox',
            'source_timestamp': '2026-09-14 12:00:00',
            'subject': 'Pickup policy',
            'body': 'Pickup policy: Aunt Maya may pick up Jack after school.',
        }
        decision = {
            'decision_key': 'fixed-parent-context', 'action': 'create',
            'kind': 'context', 'context_id': 'fixed-parent-context',
            'revision': 0,
            'fields': {'context_type': 'pickup_policy',
                       'description': 'Aunt Maya may pick up Jack after school.'},
            'source_email_id': source['gmail_id'],
            'source_mailbox_user_id': source['source_mailbox_user_id'],
            'source_timestamp': source['source_timestamp'],
            'evidence_quote': source['body'],
        }
        instance.apply_memory_decisions(
            owner, {'owner_id': owner, 'facts': [], 'manifest': {}},
            [decision], [source], 'fixed-parent-build',
            acceptance_time='2026-09-14 15:00:00+00:00')
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    wrapper = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    hidden = wrapper.hide_briefing_context(
        owner, 'fixed-parent-context', decision_id='fixed-parent-hide',
        applied_at='2026-09-15 03:00:00+00:00')
    assert hidden['applied']
    assert wrapper.divergences == []
    repeated = wrapper.hide_briefing_context(
        owner, 'fixed-parent-context', decision_id='fixed-parent-hide',
        applied_at='2026-09-15 03:01:00+00:00')
    assert repeated['reused']
    assert wrapper.divergences == []
    undone = wrapper.undo_briefing_context_hide(
        owner, 'fixed-parent-context', 'fixed-parent-hide',
        applied_at='2026-09-15 04:00:00+00:00')
    assert undone['applied']
    assert wrapper.divergences == []
    for instance in (primary, secondary):
        assert instance.get_briefing_memory_snapshot(
            owner, '2026-09-15')['facts'][0]['status'] == 'active'


def test_real_context_parent_mirror_catches_up_missing_hide_and_undo(
        monkeypatch, real_sqlite_pg_memory_pair):
    primary, secondary = real_sqlite_pg_memory_pair
    owner = 'fixed-context-parent-catchup'
    for instance in (primary, secondary):
        _insert_fixed_mirror_user(instance, owner)
        source = {
            'gmail_id': 'catchup-parent-mail',
            'source_mailbox_user_id': 'catchup-parent-mailbox',
            'source_timestamp': '2026-09-14 12:00:00',
            'subject': 'Pickup policy',
            'body': 'Pickup policy: Aunt Maya may pick up Jack after school.',
        }
        instance.apply_memory_decisions(
            owner, {'owner_id': owner, 'facts': [], 'manifest': {}}, [{
                'decision_key': 'catchup-parent-context', 'action': 'create',
                'kind': 'context', 'context_id': 'catchup-parent-context',
                'revision': 0,
                'fields': {'context_type': 'pickup_policy',
                           'description': 'Aunt Maya may pick up Jack after school.'},
                'source_email_id': source['gmail_id'],
                'source_mailbox_user_id': source['source_mailbox_user_id'],
                'source_timestamp': source['source_timestamp'],
                'evidence_quote': source['body'],
            }], [source], 'catchup-parent-build',
            acceptance_time='2026-09-14 15:00:00+00:00')
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    # Primary completed the Hide while the secondary was unavailable.
    primary.hide_briefing_context(owner, 'catchup-parent-context',
                                  decision_id='catchup-parent-hide',
                                  applied_at='2026-09-15 03:00:00+00:00')
    wrapper = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    replay = wrapper.hide_briefing_context(
        owner, 'catchup-parent-context', decision_id='catchup-parent-hide',
        applied_at='2026-09-15 03:05:00+00:00')
    assert replay['reused'] and not wrapper.divergences
    # Primary completed the Undo while the secondary missed that operation.
    primary.undo_briefing_context_hide(owner, 'catchup-parent-context',
                                       'catchup-parent-hide',
                                       applied_at='2026-09-15 04:00:00+00:00')
    undo = wrapper.undo_briefing_context_hide(
        owner, 'catchup-parent-context', 'catchup-parent-hide',
        applied_at='2026-09-15 04:05:00+00:00')
    assert undo['reused'] and not wrapper.divergences
    with secondary._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            'SELECT lifecycle_status,revision FROM briefing_context_facts '
            'WHERE user_id=%s AND context_id=%s',
            (owner, 'catchup-parent-context'))
        row = cursor.fetchone()
    assert row == ('active', 2)
    assert primary.get_briefing_memory_snapshot(owner, '2026-09-15') == \
        secondary.get_briefing_memory_snapshot(owner, '2026-09-15')
    audit_rows = []
    for instance in (primary, secondary):
        with instance._connection() as conn:
            cursor = conn if hasattr(conn, 'execute') else conn.cursor()
            query = ('SELECT decision_id,context_id,prior_lifecycle_status,\
                     applied_lifecycle_status,prior_revision,applied_revision,\
                     applied_at,undone_at,undo_applied_revision,undo_result\
                     FROM briefing_context_parent_decisions\
                     WHERE user_id=? ORDER BY decision_id')
            if not hasattr(conn, 'execute'):
                query = query.replace('?', '%s')
            result = cursor.execute(query, (owner,))
            audit_rows.append(result.fetchall() if hasattr(result, 'fetchall') else cursor.fetchall())
    assert audit_rows[0] == audit_rows[1]


def _seed_real_context_pair(primary, secondary, owner, context_id):
    for instance in (primary, secondary):
        _insert_fixed_mirror_user(instance, owner)
        source = {
            'gmail_id': f'{context_id}-mail',
            'source_mailbox_user_id': f'{context_id}-mailbox',
            'source_timestamp': '2026-09-14 12:00:00',
            'subject': 'Pickup policy',
            'body': 'Pickup policy: Aunt Maya may pick up Jack after school.',
        }
        instance.apply_memory_decisions(
            owner, {'owner_id': owner, 'facts': [], 'manifest': {}}, [{
                'decision_key': f'{context_id}-create', 'action': 'create',
                'kind': 'context', 'context_id': context_id, 'revision': 0,
                'fields': {'context_type': 'pickup_policy',
                           'description': 'Aunt Maya may pick up Jack after school.'},
                'source_email_id': source['gmail_id'],
                'source_mailbox_user_id': source['source_mailbox_user_id'],
                'source_timestamp': source['source_timestamp'],
                'evidence_quote': source['body'],
            }], [source], f'{context_id}-build',
            acceptance_time='2026-09-14 15:00:00+00:00')


def _real_context_audit(instance, owner):
    with instance._connection() as conn:
        cursor = conn if hasattr(conn, 'execute') else conn.cursor()
        query = ('SELECT decision_id,context_id,decision_action,prior_revision, '
                 'applied_revision,applied_at,undone_at,undo_applied_revision,undo_result '
                 'FROM briefing_context_parent_decisions WHERE user_id=? ORDER BY sequence_id')
        if not hasattr(conn, 'execute'):
            query = query.replace('?', '%s')
        result = cursor.execute(query, (owner,))
        return result.fetchall() if hasattr(result, 'fetchall') else cursor.fetchall()


def test_real_context_mirror_positional_and_keyword_replays_match_full_state(
        monkeypatch, real_sqlite_pg_memory_pair):
    primary, secondary = real_sqlite_pg_memory_pair
    owner, context_id = 'fixed-context-full-replay', 'fixed-context-full-replay'
    _seed_real_context_pair(primary, secondary, owner, context_id)
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    wrapper = DualWriteDatabase(primary, secondary_factory=lambda: secondary)

    hidden = wrapper.hide_briefing_context(
        owner, context_id, decision_id='full-replay-hide',
        applied_at='2026-09-15 03:00:00+00:00')
    assert hidden['applied']
    repeated = wrapper.hide_briefing_context(
        user_id=owner, context_id=context_id,
        decision_id='full-replay-hide', applied_at='2026-09-15 03:01:00+00:00')
    assert repeated['reused']
    undone = wrapper.undo_briefing_context_hide(
        user_id=owner, context_id=context_id,
        decision_id='full-replay-hide', applied_at='2026-09-15 04:00:00+00:00')
    assert undone['applied']
    assert wrapper.divergences == []
    assert primary.get_briefing_memory_snapshot(owner, '2026-09-15') == \
        secondary.get_briefing_memory_snapshot(owner, '2026-09-15')
    assert _real_context_audit(primary, owner) == _real_context_audit(secondary, owner)


def test_real_context_mirror_missing_predecessor_is_safe_visible_divergence(
        monkeypatch, real_sqlite_pg_memory_pair, capsys):
    primary, secondary = real_sqlite_pg_memory_pair
    owner, context_id = 'fixed-context-missing-predecessor', 'fixed-context-missing-predecessor'
    _seed_real_context_pair(primary, secondary, owner, context_id)
    primary.hide_briefing_context(owner, context_id,
                                  decision_id='missing-predecessor-hide',
                                  applied_at='2026-09-15 03:00:00+00:00')
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    wrapper = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    undone = wrapper.undo_briefing_context_hide(
        owner, context_id, 'missing-predecessor-hide',
        applied_at='2026-09-15 04:00:00+00:00')
    assert undone['applied']
    assert len(wrapper.divergences) == 1
    assert wrapper.divergences[0]['method'] == 'undo_briefing_context_hide'
    assert _real_context_audit(secondary, owner) == []
    assert secondary.get_briefing_memory_snapshot(owner, '2026-09-15')['facts'][0]['revision'] == 0
    captured = capsys.readouterr()
    assert 'Aunt Maya' not in captured.out
    assert 'Aunt Maya' not in repr(wrapper.divergences)


@pytest.mark.parametrize('failure', ['rejection', 'sql_error'])
def test_real_context_mirror_secondary_failure_logs_without_source_text(
        monkeypatch, real_sqlite_pg_memory_pair, capsys, failure):
    primary, secondary = real_sqlite_pg_memory_pair
    owner, context_id = 'fixed-context-secondary-failure', 'fixed-context-secondary-failure'
    _seed_real_context_pair(primary, secondary, owner, context_id)
    original = secondary.hide_briefing_context
    trigger_installed = False
    if failure == 'rejection':
        def reject(*args, **kwargs):
            return {'applied': [], 'reused': [],
                    'rejected': [{'reason': 'context_state_changed'}]}
        monkeypatch.setattr(secondary, 'hide_briefing_context', reject)
    else:
        # Exercise the real PostgreSQL driver error path. The trigger's
        # message intentionally contains source-like text; the mirror must
        # still emit only its safe generic divergence record.
        with secondary._connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "CREATE OR REPLACE FUNCTION dn_fail_real_context_audit() "
                "RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
                "RAISE EXCEPTION 'audit SQL failure: Aunt Maya may pick up Jack'; "
                "END; $$")
            cursor.execute(
                "CREATE TRIGGER dn_fail_real_context_parent BEFORE INSERT ON "
                "briefing_context_parent_decisions FOR EACH ROW EXECUTE FUNCTION "
                "dn_fail_real_context_audit()")
        trigger_installed = True
    monkeypatch.setenv('DUAL_WRITE_ENABLED', '1')
    wrapper = DualWriteDatabase(primary, secondary_factory=lambda: secondary)
    try:
        result = wrapper.hide_briefing_context(
            owner, context_id, decision_id='secondary-failure-hide',
            applied_at='2026-09-15 03:00:00+00:00')
        assert result['applied']
        assert len(wrapper.divergences) == 1
        assert wrapper.divergences[0]['method'] == 'hide_briefing_context'
        assert 'Aunt Maya' not in capsys.readouterr().out
        assert 'Aunt Maya' not in repr(wrapper.divergences)
        assert primary.get_briefing_memory_snapshot(owner, '2026-09-15')['facts'][0]['status'] == 'hidden'
        if failure == 'sql_error':
            assert secondary.get_briefing_memory_snapshot(
                owner, '2026-09-15')['facts'][0]['status'] == 'active'
            assert _real_context_audit(secondary, owner) == []
    finally:
        if trigger_installed:
            with secondary._connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    'DROP TRIGGER dn_fail_real_context_parent ON '
                    'briefing_context_parent_decisions')
                cursor.execute('DROP FUNCTION dn_fail_real_context_audit()')
        if failure == 'rejection':
            monkeypatch.setattr(secondary, 'hide_briefing_context', original)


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
