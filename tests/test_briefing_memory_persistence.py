import json
import os
import re
import uuid

import pytest
from alembic import command
from alembic.config import Config

from briefing_memory import MemoryReceiptConflict
from database import Database


_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_PG_ADMIN_DSN = os.environ.get("DAILYNEST_MEMORY_PG_ADMIN_DSN", "").strip()
_PG_CASE_PREFIX = "ledger_memory_case_"

if _PG_ADMIN_DSN:
    from sqlalchemy.engine import make_url

    _PG_ADMIN_URL = make_url(_PG_ADMIN_DSN)
    if _PG_ADMIN_URL.host not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError("DAILYNEST_MEMORY_PG_ADMIN_DSN must target loopback")
else:
    _PG_ADMIN_URL = None


def _quote_identifier(value):
    assert re.fullmatch(r"[a-z0-9_]+", value)
    return '"' + value + '"'


def _fresh_postgres_case():
    import psycopg2

    name = _PG_CASE_PREFIX + uuid.uuid4().hex[:16]
    admin = psycopg2.connect(_PG_ADMIN_DSN)
    admin.autocommit = True
    try:
        with admin.cursor() as cursor:
            cursor.execute("CREATE DATABASE " + _quote_identifier(name))
    finally:
        admin.close()
    dsn = _PG_ADMIN_URL.set(database=name).render_as_string(hide_password=False)
    return name, dsn


def _drop_postgres_case(name):
    import psycopg2

    admin = psycopg2.connect(_PG_ADMIN_DSN)
    admin.autocommit = True
    try:
        with admin.cursor() as cursor:
            cursor.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname=%s AND pid <> pg_backend_pid()", (name,))
            cursor.execute("DROP DATABASE " + _quote_identifier(name))
    finally:
        admin.close()


@pytest.fixture(params=(
    "sqlite",
    pytest.param(
        "postgres",
        marks=pytest.mark.skipif(
            not _PG_ADMIN_DSN,
            reason="set DAILYNEST_MEMORY_PG_ADMIN_DSN for real PostgreSQL cases",
        ),
    ),
))
def memory_db(request, tmp_path):
    """Fresh isolated backend, with PostgreSQL always using the task fixture."""
    if request.param == "sqlite":
        yield Database(db_path=str(tmp_path / "memory.db"))
        return

    name, dsn = _fresh_postgres_case()
    from database_pg import PostgresDatabase, _POOLS
    instance = None
    try:
        config = Config(os.path.join(_REPO_ROOT, "alembic.ini"))
        config.set_main_option("sqlalchemy.url", dsn)
        command.upgrade(config, "head")
        instance = PostgresDatabase(dsn=dsn)
        yield instance
    finally:
        pool = _POOLS.pop(dsn, None)
        if pool is not None:
            pool.closeall()
        _drop_postgres_case(name)


def _source(source_id='pickup-mail', mailbox='mailbox-a', stamp='2026-09-12 09:00:00'):
    return {
        'gmail_id': source_id,
        'source_mailbox_user_id': mailbox,
        'source_timestamp': stamp,
        'subject': 'Pickup policy',
        'body': 'Pickup policy: Aunt Maya may pick up Jack after school.',
    }


def _decision(context_id='ctx-pickup', *, action='create', revision=0,
             fields=None, source_id='pickup-mail', mailbox='mailbox-a',
             quote='Pickup policy: Aunt Maya may pick up Jack after school.'):
    return {
        'decision_key': context_id,
        'action': action,
        'kind': 'context',
        'context_id': context_id,
        'revision': revision,
        'fields': fields or {
            'context_type': 'pickup_policy',
            'description': 'Aunt Maya may pick up Jack after school.',
        },
        'source_email_id': source_id,
        'source_mailbox_user_id': mailbox,
        'source_timestamp': '2026-09-12 09:00:00',
        'evidence_quote': quote,
    }


def test_context_survives_next_day_read_and_roundtrips_evidence(memory_db):
    uid = 'context-owner'
    uid = memory_db.create_user('context@example.com', 'context-google')
    applied = memory_db.apply_memory_decisions(
        uid, {'owner_id': uid, 'facts': [], 'manifest': {}},
        [_decision()], [_source()], 'build-1',
        acceptance_time='2026-09-14 03:00:00')

    assert applied['applied'][0]['context_id'] == 'ctx-pickup'
    fact = next(f for f in memory_db.get_briefing_memory_snapshot(uid, '2026-09-13')['facts']
                if f['kind'] == 'context')
    assert fact['item_id'] == 'ctx-pickup'
    assert fact['status'] == 'active'
    assert fact['fields']['description'].startswith('Aunt Maya')
    assert fact['source']['source_mailbox_user_id'] == 'mailbox-a'
    assert fact['source']['source_id'] == 'pickup-mail'
    assert len(fact['source']['source_version']) == 64
    assert fact['source']['evidence_status'] == 'verified'
    assert fact['evidence_records']['description']['evidence_status'] == 'verified'
    assert fact['evidence_records']['context_type']['evidence_status'] == 'metadata'


def test_context_source_and_owner_guards_preserve_previous_row(memory_db):
    uid = memory_db.create_user('context@example.com', 'context-google')
    other = memory_db.create_user('other@example.com', 'other-google')
    memory_db.apply_memory_decisions(uid, {'owner_id': uid, 'facts': [], 'manifest': {}},
                                    [_decision()], [_source()], 'build-1',
                                    acceptance_time='2026-09-14 03:00:00')

    forged = _decision(action='update', revision=0,
                       fields={'description': 'Forged policy'}, quote='not in mail')
    forged['memory_ref'] = 'mem_' + 'wrong'
    result = memory_db.apply_memory_decisions(uid, {'owner_id': uid, 'facts': [], 'manifest': {}},
                                             [forged], [_source()], 'build-2',
                                             acceptance_time='2026-09-14 03:01:00')
    assert result['rejected'][0]['reason'] == 'source_quote_not_found'
    assert memory_db.get_briefing_memory_snapshot(uid, '2026-09-14')['facts'][-1]['fields']['description'].startswith('Aunt Maya')

    foreign = _decision(context_id='ctx-foreign')
    foreign['owner_id'] = other
    foreign_result = memory_db.apply_memory_decisions(uid, {'owner_id': other, 'facts': [], 'manifest': {}},
                                                     [foreign], [_source()], 'build-3',
                                                     acceptance_time='2026-09-14 03:02:00')
    assert foreign_result['rejected'][0]['reason'] == 'wrong_owner'


def test_receipt_retry_reuses_and_conflict_is_visible(memory_db):
    uid = 'receipt-owner'
    uid = memory_db.create_user('receipt@example.com', 'receipt-google')
    snapshot = {'owner_id': uid, 'facts': [], 'manifest': {}}
    decision = _decision(context_id='ctx-receipt')
    first = memory_db.apply_memory_decisions(uid, snapshot, [decision], [_source()], 'build-r',
                                             acceptance_time='2026-09-14 03:00:00')
    second = memory_db.apply_memory_decisions(uid, snapshot, [decision], [_source()], 'build-r',
                                              acceptance_time='2026-09-14 03:00:00')
    assert second['reused'][0]['context_id'] == first['applied'][0]['context_id']
    conflicting = dict(decision, fields={'description': 'Different policy'})
    with pytest.raises(MemoryReceiptConflict):
        memory_db.apply_memory_decisions(uid, snapshot, [conflicting], [_source()], 'build-r',
                                         acceptance_time='2026-09-14 03:00:00')
    assert len(memory_db.get_briefing_memory_snapshot(uid, '2026-09-14')['facts']) == 1


def test_update_requires_revision_and_newer_source(memory_db):
    uid = 'revision-owner'
    uid = memory_db.create_user('revision@example.com', 'revision-google')
    snapshot = {'owner_id': uid, 'facts': [], 'manifest': {}}
    memory_db.apply_memory_decisions(uid, snapshot, [_decision()], [_source()], 'build-1',
                                     acceptance_time='2026-09-14 03:00:00')
    snapshot = memory_db.get_briefing_memory_snapshot(uid, '2026-09-14')
    ref = snapshot['facts'][0]['memory_ref']
    stale = _decision(action='update', revision=0,
                      fields={'description': 'Aunt Maya may pick up Jack after school.'},
                      quote='Pickup policy: Aunt Maya may pick up Jack after school.')
    stale['memory_ref'] = ref
    result = memory_db.apply_memory_decisions(uid, snapshot, [stale], [_source()], 'build-2',
                                              acceptance_time='2026-09-14 03:01:00')
    assert result['rejected'][0]['reason'] == 'stale_source'
    newer = _source(stamp='2026-09-13 09:00:00')
    update = _decision(action='update', revision=0,
                       fields={'description': 'Updated policy'},
                       quote='Pickup policy: Aunt Maya may pick up Jack after school.')
    update['source_timestamp'] = newer['source_timestamp']
    update['decision_key'] = 'ctx-pickup-update'
    update['memory_ref'] = ref
    update['fields'] = {'description': 'Updated policy: Aunt Maya may pick up Jack after school.'}
    update['evidence_quote'] = 'Updated policy: Aunt Maya may pick up Jack after school.'
    newer['body'] = update['evidence_quote']
    result = memory_db.apply_memory_decisions(uid, snapshot, [update], [newer], 'build-3',
                                              acceptance_time='2026-09-14 03:02:00')
    assert result['applied'][0]['revision'] == 1


def test_sparse_update_keeps_untouched_field_provenance(memory_db):
    uid = memory_db.create_user('provenance@example.com', 'provenance-google')
    source_a = _source('mail-a', 'mailbox-a', '2026-09-12 09:00:00')
    source_a['body'] = 'Pickup policy: Aunt Maya may pick up Jack after school. Contact: 555-0100.'
    decision = _decision(fields={
        'context_type': 'pickup_policy',
        'description': 'Aunt Maya may pick up Jack after school.',
        'contact': '555-0100',
    }, source_id='mail-a')
    decision['evidence_records'] = {
        'description': 'Pickup policy: Aunt Maya may pick up Jack after school.',
        'contact': 'Contact: 555-0100.',
    }
    memory_db.apply_memory_decisions(uid, {'owner_id': uid, 'facts': [], 'manifest': {}},
                                   [decision], [source_a], 'build-a',
                                   acceptance_time='2026-09-14 03:00:00')
    snap = memory_db.get_briefing_memory_snapshot(uid, '2026-09-14')
    ref = snap['facts'][0]['memory_ref']
    source_b = _source('mail-b', 'mailbox-a', '2026-09-13 09:00:00')
    source_b['body'] = 'Updated policy: Aunt Maya may pick up Jack after school.'
    update = _decision(action='update', revision=0, source_id='mail-b',
                       fields={'description': 'Updated policy: Aunt Maya may pick up Jack after school.'},
                       quote=source_b['body'])
    update['memory_ref'] = ref
    update['source_email_id'] = 'mail-b'
    update['source_timestamp'] = source_b['source_timestamp']
    update['decision_key'] = 'ctx-pickup-sparse'
    memory_db.apply_memory_decisions(uid, snap, [update], [source_b], 'build-b',
                                     acceptance_time='2026-09-14 03:01:00')
    fact = memory_db.get_briefing_memory_snapshot(uid, '2026-09-14')['facts'][0]
    assert fact['fields']['contact'] == '555-0100'
    assert fact['evidence_records']['contact']['source_email_id'] == 'mail-a'
    assert fact['evidence_records']['description']['source_email_id'] == 'mail-b'


def test_account_deletion_does_not_delete_another_owner_context(memory_db):
    first, second = 'delete-owner', 'keep-owner'
    first = memory_db.create_user('delete@example.com', 'delete-google')
    second = memory_db.create_user('keep@example.com', 'keep-google')
    snapshot = {'owner_id': first, 'facts': [], 'manifest': {}}
    memory_db.apply_memory_decisions(first, snapshot, [_decision('ctx-delete')], [_source()], 'build-1',
                                     acceptance_time='2026-09-14 03:00:00')
    memory_db.apply_memory_decisions(second, {'owner_id': second, 'facts': [], 'manifest': {}},
                                   [_decision('ctx-keep')], [_source()], 'build-2',
                                   acceptance_time='2026-09-14 03:00:00')
    assert memory_db.delete_user(first)
    assert not memory_db.get_briefing_memory_snapshot(second, '2026-09-14')['facts'] == []


def test_receipt_failure_rolls_back_context_row(memory_db, monkeypatch):
    uid = memory_db.create_user('atomic@example.com', 'atomic-google')
    import briefing_memory
    original = briefing_memory._execute

    def fail_receipt(conn, sql, params=()):
        if 'INSERT INTO briefing_memory_receipts' in sql:
            raise RuntimeError('receipt write failed')
        return original(conn, sql, params)

    monkeypatch.setattr(briefing_memory, '_execute', fail_receipt)
    with pytest.raises(RuntimeError, match='receipt write failed'):
        memory_db.apply_memory_decisions(
            uid, {'owner_id': uid, 'facts': [], 'manifest': {}},
            [_decision()], [_source()], 'atomic-build',
            acceptance_time='2026-09-14 03:00:00')
    assert memory_db.get_briefing_memory_snapshot(uid, '2026-09-14')['facts'] == []


def _concurrent_calls(callable_, count=2):
    """Start calls together so backend locking, not test ordering, decides."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    barrier = Barrier(count)

    def invoke():
        barrier.wait(timeout=10)
        return callable_()

    with ThreadPoolExecutor(max_workers=count) as executor:
        futures = [executor.submit(invoke) for _ in range(count)]
        return [future.result(timeout=30) for future in futures]


def test_concurrent_identical_creates_apply_once_and_reuse_once(memory_db):
    uid = memory_db.create_user('concurrent-create@example.com', 'concurrent-create-google')
    snapshot = {'owner_id': uid, 'facts': [], 'manifest': {}}
    decision = _decision('ctx-concurrent')

    results = _concurrent_calls(lambda: memory_db.apply_memory_decisions(
        uid, snapshot, [decision], [_source()], 'concurrent-build',
        acceptance_time='2026-09-14 03:00:00'))

    assert sorted(bool(result['applied']) for result in results) == [False, True]
    assert sorted(bool(result['reused']) for result in results) == [False, True]
    assert len(memory_db.get_briefing_memory_snapshot(uid, '2026-09-14')['facts']) == 1


def test_concurrent_competing_updates_one_wins_cas(memory_db):
    uid = memory_db.create_user('concurrent-update@example.com', 'concurrent-update-google')
    memory_db.apply_memory_decisions(
        uid, {'owner_id': uid, 'facts': [], 'manifest': {}},
        [_decision('ctx-cas')], [_source()], 'cas-create',
        acceptance_time='2026-09-14 03:00:00')
    snapshot = memory_db.get_briefing_memory_snapshot(uid, '2026-09-14')
    ref = snapshot['facts'][0]['memory_ref']

    sources = [
        _source('cas-a', stamp='2026-09-13 09:00:00'),
        _source('cas-b', stamp='2026-09-13 09:00:00'),
    ]
    decisions = []
    for source, label in zip(sources, ('A', 'B')):
        decision = _decision(
            'ctx-cas', action='update', revision=0, source_id=source['gmail_id'],
            fields={'description': f'Updated policy {label}: Aunt Maya may pick up Jack after school.'},
            quote=f'Updated policy {label}: Aunt Maya may pick up Jack after school.')
        decision.update({
            'memory_ref': ref,
            'decision_key': f'cas-update-{label}',
            'source_timestamp': source['source_timestamp'],
        })
        source['body'] = decision['evidence_quote']
        decisions.append(decision)

    from threading import Lock
    pairs = iter(zip(decisions, sources))
    pair_lock = Lock()

    def run_update():
        with pair_lock:
            decision, source = next(pairs)
        return memory_db.apply_memory_decisions(
            uid, snapshot, [decision], [source], 'cas-updates',
            acceptance_time='2026-09-14 03:01:00')

    results = _concurrent_calls(run_update)

    assert sum(bool(result['applied']) for result in results) == 1
    rejected = [item for result in results for item in result['rejected']]
    assert [item['reason'] for item in rejected] == ['stale_revision']
    assert memory_db.get_briefing_memory_snapshot(uid, '2026-09-14')['facts'][0]['revision'] == 1


def test_receipt_failure_preserves_caller_transaction_and_unrelated_write(memory_db, monkeypatch):
    uid = memory_db.create_user('caller-transaction@example.com', 'caller-transaction-google')
    event_id = 'unrelated-event-' + uuid.uuid4().hex
    if isinstance(memory_db, Database):
        conn = memory_db._get_connection()
        release = conn.close
    else:
        conn = memory_db._pool.getconn()
        release = lambda: memory_db._pool.putconn(conn)
    import briefing_memory
    original = briefing_memory._execute

    try:
        placeholder = '?' if isinstance(memory_db, Database) else '%s'
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO pending_events (event_id,user_id,title,start_time) "
            f"VALUES ({placeholder},{placeholder},{placeholder},{placeholder})",
            (event_id, uid, 'Unrelated event', '2026-09-15 08:00:00'))

        def fail_receipt(connection, sql, params=()):
            if 'INSERT INTO briefing_memory_receipts' in sql:
                raise RuntimeError('receipt write failed')
            return original(connection, sql, params)

        monkeypatch.setattr(briefing_memory, '_execute', fail_receipt)
        with pytest.raises(RuntimeError, match='receipt write failed'):
                briefing_memory.apply_memory_decisions(
                    conn, uid, {'owner_id': uid, 'facts': [], 'manifest': {}},
                [_decision('ctx-caller-transaction')], [_source()], 'caller-build',
                acceptance_time='2026-09-14 03:00:00')
        conn.commit()
    finally:
        release()

    assert memory_db.get_pending_event(event_id)['title'] == 'Unrelated event'
    assert not [fact for fact in memory_db.get_briefing_memory_snapshot(
        uid, '2026-09-14')['facts'] if fact['kind'] == 'context']


def test_snapshot_uses_repeatable_read_without_rolling_back_caller(memory_db):
    uid = memory_db.create_user('snapshot-transaction@example.com', 'snapshot-transaction-google')
    if isinstance(memory_db, Database):
        snapshot = memory_db.get_briefing_memory_snapshot(uid, '2026-09-14')
        assert snapshot['owner_id'] == uid
        return

    import briefing_memory
    conn = memory_db._pool.getconn()
    try:
        cursor = conn.cursor()
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        cursor.execute(
            "INSERT INTO pending_events (event_id,user_id,title,start_time) "
            "VALUES (%s,%s,%s,%s)",
            ('snapshot-event', uid, 'Snapshot event', '2026-09-15 08:00:00'))
        snapshot = briefing_memory.read_memory_snapshot(conn, uid, '2026-09-14')
        cursor.execute("SHOW transaction_isolation")
        assert cursor.fetchone()[0] == 'repeatable read'
        cursor.execute("SELECT title FROM pending_events WHERE event_id=%s", ('snapshot-event',))
        assert cursor.fetchone()[0] == 'Snapshot event'
        conn.commit()
    finally:
        memory_db._pool.putconn(conn)
    assert snapshot['owner_id'] == uid


def test_acceptance_time_is_required_and_persisted_as_server_time(memory_db):
    uid = memory_db.create_user('acceptance-time@example.com', 'acceptance-time-google')
    snapshot = {'owner_id': uid, 'facts': [], 'manifest': {}}
    with pytest.raises(ValueError, match='acceptance_time'):
        memory_db.apply_memory_decisions(
            uid, snapshot, [_decision('ctx-missing-time')], [_source()], 'missing-time',
            acceptance_time='')

    accepted_at = '2026-09-14 03:00:00+00:00'
    result = memory_db.apply_memory_decisions(
        uid, snapshot, [_decision('ctx-server-time')], [_source()], 'server-time',
        acceptance_time=accepted_at)
    assert result['applied'][0]['acceptance_time'] == accepted_at
    placeholder = '?' if isinstance(memory_db, Database) else '%s'
    with memory_db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"SELECT created_at, updated_at FROM briefing_context_facts "
            f"WHERE user_id={placeholder} AND context_id={placeholder}",
            (uid, 'ctx-server-time'))
        assert cursor.fetchone() == (accepted_at, accepted_at)
        cursor.execute(
            f"SELECT created_at FROM briefing_memory_receipts "
            f"WHERE user_id={placeholder} AND build_id={placeholder}",
            (uid, 'server-time'))
        assert cursor.fetchone()[0] == accepted_at


@pytest.mark.parametrize('corruption', [
    'missing_record', 'mismatched_value', 'blank_mailbox', 'blank_id',
    'invalid_clock', 'invalid_version',
])
def test_corrupt_field_proof_is_unavailable_but_good_field_stays_verified(
    memory_db, corruption,
):
    uid = memory_db.create_user(
        f'proof-{corruption}@example.com', f'proof-{corruption}-google')
    source = _source()
    source['body'] += ' Contact: 555-0100.'
    decision = _decision(fields={
        'context_type': 'pickup_policy',
        'description': 'Aunt Maya may pick up Jack after school.',
        'contact': '555-0100',
    })
    decision['evidence_records'] = {
        'description': decision['evidence_quote'],
        'contact': 'Contact: 555-0100.',
    }
    memory_db.apply_memory_decisions(
        uid, {'owner_id': uid, 'facts': [], 'manifest': {}}, [decision],
        [source], 'proof-build', acceptance_time='2026-09-14 03:00:00')

    placeholder = '?' if isinstance(memory_db, Database) else '%s'
    with memory_db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"SELECT evidence_records_json FROM briefing_context_facts "
            f"WHERE user_id={placeholder} AND context_id={placeholder}",
            (uid, decision['context_id']))
        evidence = json.loads(cursor.fetchone()[0])
        evidence['context_type'] = {
            'value': 'forged classification', 'evidence_status': 'verified',
            'evidence_quote': 'not a factual quote',
        }
        if corruption == 'missing_record':
            evidence.pop('contact')
        elif corruption == 'mismatched_value':
            evidence['contact']['value'] = '555-9999'
        elif corruption == 'blank_mailbox':
            evidence['contact']['source_mailbox_user_id'] = ''
        elif corruption == 'blank_id':
            evidence['contact']['source_email_id'] = ''
        elif corruption == 'invalid_clock':
            evidence['contact']['source_timestamp'] = 'not-a-clock'
        else:
            evidence['contact']['source_version'] = 'not-a-fingerprint'
        cursor.execute(
            f"UPDATE briefing_context_facts SET evidence_records_json={placeholder} "
            f"WHERE user_id={placeholder} AND context_id={placeholder}",
            (json.dumps(evidence, sort_keys=True), uid, decision['context_id']))
    fact = next(f for f in memory_db.get_briefing_memory_snapshot(
        uid, '2026-09-14')['facts'] if f['kind'] == 'context')
    assert fact['source']['evidence_status'] == 'unavailable'
    assert fact['evidence_records']['description']['evidence_status'] == 'verified'
    assert fact['evidence_records'].get('contact', {}).get(
        'evidence_status') == 'unavailable'
    assert fact['fields']['context_type'] == 'pickup_policy'
    assert fact['evidence_records']['context_type'] == {
        'value': 'pickup_policy', 'evidence_status': 'metadata'}


def test_email_id_and_source_mailbox_id_aliases_bind_evidence_and_receipt(memory_db):
    uid = memory_db.create_user('alias-source@example.com', 'alias-source-google')
    source = {
        'email_id': 'alias-mail',
        'source_mailbox_id': 'alias-mailbox',
        'source_timestamp': '2026-09-12 09:00:00',
        'subject': 'Alias policy',
        'body': 'Alias policy: Aunt Maya may pick up Jack after school.',
    }
    decision = _decision('ctx-alias', quote=source['body'])
    decision['source_email_id'] = 'alias-mail'
    decision['source_mailbox_user_id'] = 'alias-mailbox'
    memory_db.apply_memory_decisions(
        uid, {'owner_id': uid, 'facts': [], 'manifest': {}}, [decision],
        [source], 'alias-build', acceptance_time='2026-09-14 03:00:00')
    fact = next(f for f in memory_db.get_briefing_memory_snapshot(
        uid, '2026-09-14')['facts'] if f['kind'] == 'context')
    evidence = fact['evidence_records']['description']
    assert evidence['source_email_id'] == 'alias-mail'
    assert evidence['source_mailbox_user_id'] == 'alias-mailbox'

    changed_source = dict(source, body=source['body'] + ' Updated.')
    with pytest.raises(MemoryReceiptConflict):
        memory_db.apply_memory_decisions(
            uid, {'owner_id': uid, 'facts': [], 'manifest': {}}, [decision],
            [changed_source], 'alias-build', acceptance_time='2026-09-14 03:00:00')


def test_mixed_event_action_scope_keeps_siblings_parent_state_and_owner_boundary(memory_db):
    owner = memory_db.create_user('mixed-owner@example.com', 'mixed-owner-google')
    foreign = memory_db.create_user('mixed-foreign@example.com', 'mixed-foreign-google')
    memory_db.add_action_item(
        'sibling-jack', 'Same title', owner, child_name='Jack', source_email_id='mix-a')
    memory_db.add_action_item(
        'sibling-lucie', 'Same title', owner, child_name='Lucie', source_email_id='mix-b')
    memory_db.add_action_item(
        'foreign-sibling', 'Same title', foreign, child_name='Jack', source_email_id='mix-f')
    memory_db.add_pending_event(
        'hidden-date-only', 'School closed', '2026-09-20', user_id=owner,
        date_stripped=True)
    assert memory_db.mark_event_hidden(owner, 'hidden-date-only', 'judge_relevance')
    assert memory_db.save_parent_item_correction(
        owner, 'action', 'sibling-jack', new_child='Jamie')

    placeholder = '?' if isinstance(memory_db, Database) else '%s'
    with memory_db._connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"INSERT INTO briefing_item_state "
            f"(user_id,item_kind,item_id,source_email_id,source_timestamp,"
            f"applied_at,revision,provenance_json) VALUES "
            f"({placeholder},{placeholder},{placeholder},{placeholder},{placeholder},"
            f"{placeholder},{placeholder},{placeholder})",
            (owner, 'action', 'sibling-lucie', 'mix-b', '2026-09-12 09:00:00',
             '2026-09-14 03:00:00', 0, '{}'))
    snapshot = memory_db.get_briefing_memory_snapshot(owner, '2026-09-14')
    facts = {fact['item_id']: fact for fact in snapshot['facts']}
    assert set(facts) == {'sibling-jack', 'sibling-lucie', 'hidden-date-only'}
    assert facts['sibling-jack']['parent_decision']
    assert facts['sibling-lucie']['revision'] == 0
    assert facts['hidden-date-only']['status'] == 'hidden'
    assert facts['hidden-date-only']['date'] is None
    assert facts['hidden-date-only']['time'] is None
    assert 'foreign-sibling' not in facts
