import sqlite3

import pytest

from database import Database
from tests.test_briefing_memory_persistence import memory_db


QUOTE = 'Practice is September 24 from 6 PM to 8 PM'
NEW_QUOTE = 'Practice is September 24 from 6 PM to 8:30 PM'
SEED_BODY = QUOTE + '. Please sign and submit the field trip slip.'


def _raw_connection(db):
    if isinstance(db, Database):
        conn = db._get_connection()
        conn.row_factory = sqlite3.Row
        return conn, conn.close
    conn = db._pool.getconn()
    return conn, lambda: db._pool.putconn(conn)


def _sql_parts(db):
    return ('?',) if isinstance(db, Database) else ('%s',)


def _seed(db):
    uid = db.create_user('transaction@example.com', 'transaction-google')
    db.add_pending_event(
        'practice', 'Practice', '2026-09-24 18:00:00',
        end_time='2026-09-24 20:00:00', user_id=uid,
        source_email_id='old-mail')
    assert db.register_briefing_item_source(
        uid, 'event', 'practice', {
            'gmail_id': 'old-mail',
            'date': '2026-09-04 12:00:00',
            'body': SEED_BODY,
            '_schedule_field_evidence': {
                'start_time': QUOTE,
                'end_time': QUOTE,
            },
        })
    db.add_action_item(
        'slip', 'Sign the field trip slip', uid,
        child_name='Mia', deadline='2026-09-24', source_email_id='old-mail')
    assert db.register_briefing_item_source(
        uid, 'action', 'slip', {
            'gmail_id': 'old-mail',
            'date': '2026-09-04 12:00:00',
            'body': SEED_BODY,
        })
    return uid


def _source(db, source_id='new-mail', stamp='2026-09-08 12:00:00',
            body=NEW_QUOTE):
    return {
        'gmail_id': source_id,
        'date': stamp,
        'body': body,
    }


def _cancel_update():
    return {
        'kind': 'event',
        'item_id': 'practice',
        'status': 'canceled',
        'source_email_ids': ['cancel-mail'],
        'evidence_quote': 'Practice is canceled today',
    }


def _complete_update():
    return {
        'kind': 'action',
        'item_id': 'slip',
        'status': 'completed',
        'source_email_ids': ['complete-mail'],
        'evidence_quote': 'The field trip slip was signed and submitted',
    }


def _apply(db, conn, uid, updates, sources, *, schedule_only=False,
           commit=False, applied_at='2026-09-15 03:00:00+00:00'):
    if isinstance(db, Database):
        from briefing_state import apply_state_updates
    else:
        from briefing_state_pg import apply_state_updates
    return apply_state_updates(
        conn, uid, updates, sources, schedule_only=schedule_only,
        commit=commit, applied_at=applied_at)


def _receipt_insert(db, conn, uid, key='synthetic'):
    placeholder, = _sql_parts(db)
    conn.cursor().execute(
        f'INSERT INTO briefing_memory_receipts '
        f'(user_id,build_id,decision_key,input_fingerprint,result_json,created_at) '
        f'VALUES ({placeholder},{placeholder},{placeholder},{placeholder},'
        f'{placeholder},{placeholder})',
        (uid, 'transaction-build', key, 'fingerprint', '{}',
         '2026-09-15 03:00:00+00:00'))


def _integrity_error(db):
    if isinstance(db, Database):
        return sqlite3.IntegrityError
    from psycopg2.errors import UniqueViolation
    return UniqueViolation


def _scalar(db, query, params=()):
    placeholder = '?' if isinstance(db, Database) else '%s'
    conn, release = _raw_connection(db)
    try:
        cursor = conn.cursor()
        cursor.execute(query.replace('?', placeholder), params)
        return cursor.fetchone()[0]
    finally:
        release()


def test_caller_owned_state_and_schedule_changes_rollback_with_outer_work(
        memory_db):
    uid = _seed(memory_db)
    conn, release = _raw_connection(memory_db)
    try:
        placeholder, = _sql_parts(memory_db)
        conn.cursor().execute(
            f'INSERT INTO pending_events '
            f'(event_id,user_id,title,start_time) VALUES '
            f'({placeholder},{placeholder},{placeholder},{placeholder})',
            ('unrelated', uid, 'Unrelated', '2026-09-25 08:00:00'))
        sources = [
            _source(memory_db, 'cancel-mail', '2026-09-09 12:00:00',
                    'Practice is canceled today'),
            _source(memory_db, 'complete-mail', '2026-09-09 13:00:00',
                    'The field trip slip was signed and submitted'),
            _source(memory_db),
        ]
        result = _apply(memory_db, conn, uid, [{
            'kind': 'event', 'item_id': 'practice', 'confirmed': True,
            'values': {'end_time': '2026-09-24 20:30:00'},
            'field_quotes': {'end_time': NEW_QUOTE},
            'source_email_ids': ['new-mail'],
            'evidence_quote': NEW_QUOTE,
        }], [_source(memory_db)], schedule_only=True)
        assert result['accepted'][0]['changes']
        updates = [_cancel_update(), _complete_update()]
        result = _apply(memory_db, conn, uid, updates, sources)
        assert [row['item_id'] for row in result['accepted']] == [
            'practice', 'slip']

        cursor = conn.cursor()
        cursor.execute(
            f'SELECT canceled FROM briefing_item_state WHERE user_id={placeholder} '
            f'AND item_id={placeholder}', (uid, 'practice'))
        assert cursor.fetchone()[0] == 1
        cursor.execute(
            f'SELECT done FROM action_items WHERE user_id={placeholder} '
            f'AND item_id={placeholder}', (uid, 'slip'))
        assert cursor.fetchone()[0] == 1
        cursor.execute(
            f'SELECT done_at FROM action_items WHERE user_id={placeholder} '
            f'AND item_id={placeholder}', (uid, 'slip'))
        assert str(cursor.fetchone()[0]) == '2026-09-09 13:00:00'
        cursor.execute(
            f'SELECT count(*) FROM briefing_schedule_changes '
            f'WHERE user_id={placeholder}', (uid,))
        assert cursor.fetchone()[0] == 1
        if isinstance(memory_db, Database):
            assert conn.in_transaction
        else:
            import psycopg2.extensions
            assert conn.get_transaction_status() == \
                psycopg2.extensions.TRANSACTION_STATUS_INTRANS
        conn.rollback()
    finally:
        release()

    assert memory_db.get_pending_event('unrelated') is None
    assert memory_db.get_pending_event('practice')['start_time'] == \
        '2026-09-24 18:00:00'
    assert memory_db.get_pending_event('practice')['end_time'] == \
        '2026-09-24 20:00:00'
    assert memory_db.get_action_item('slip')['done'] == 0
    assert _scalar(
        memory_db,
        "SELECT canceled FROM briefing_item_state WHERE user_id=? AND item_id=?",
        (uid, 'practice')) == 0
    assert _scalar(
        memory_db,
        "SELECT revision FROM briefing_item_state WHERE user_id=? AND item_id=?",
        (uid, 'practice')) == 0
    assert _scalar(
        memory_db,
        "SELECT count(*) FROM briefing_schedule_changes WHERE user_id=?",
        (uid,)) == 0


def test_outer_receipt_commit_and_real_receipt_error_are_atomic(memory_db):
    uid = _seed(memory_db)
    conn, release = _raw_connection(memory_db)
    try:
        result = _apply(
            memory_db, conn, uid, [_cancel_update()],
            [_source(memory_db, 'cancel-mail', '2026-09-07 12:00:00',
                     'Practice is canceled today')])
        assert result['accepted']
        _receipt_insert(memory_db, conn, uid)
        conn.commit()
    finally:
        release()

    assert _scalar(
        memory_db,
        'SELECT canceled FROM briefing_item_state WHERE user_id=? AND item_id=?',
        (uid, 'practice')) == 1
    conn, release = _raw_connection(memory_db)
    try:
        duplicate = _receipt_insert
        result = _apply(
            memory_db, conn, uid, [{
                'kind': 'event', 'item_id': 'practice', 'status': 'active',
                'source_email_ids': ['reactivate-mail'],
                'evidence_quote': 'Practice is active again',
            }], [_source(memory_db, 'reactivate-mail', '2026-09-09 12:00:00',
                         'Practice is active again')])
        assert result['accepted']
        with pytest.raises(_integrity_error(memory_db)):
            duplicate(memory_db, conn, uid)
        conn.rollback()
    finally:
        release()

    assert _scalar(
        memory_db,
        'SELECT canceled FROM briefing_item_state WHERE user_id=? AND item_id=?',
        (uid, 'practice')) == 1


def test_caller_timestamp_roundtrips_and_source_clock_stays_evidence_clock(
        memory_db):
    uid = _seed(memory_db)
    conn, release = _raw_connection(memory_db)
    acceptance = '2026-09-15 03:00:00+00:00'
    source = _source(memory_db, 'schedule-mail', '2026-09-08 12:00:00')
    try:
        result = _apply(memory_db, conn, uid, [{
            'kind': 'event', 'item_id': 'practice', 'confirmed': True,
            'values': {'end_time': '2026-09-24 20:30:00'},
            'field_quotes': {'end_time': NEW_QUOTE},
            'source_email_ids': ['schedule-mail'],
            'evidence_quote': NEW_QUOTE,
        }], [source], schedule_only=True, applied_at=acceptance)
        assert result['accepted']
        placeholder, = _sql_parts(memory_db)
        cursor = conn.cursor()
        cursor.execute(
            f'SELECT applied_at, source_timestamp FROM briefing_item_state '
            f'WHERE user_id={placeholder} AND item_id={placeholder}',
            (uid, 'practice'))
        applied_at, source_timestamp = cursor.fetchone()
        assert str(applied_at) == acceptance
        assert str(source_timestamp) == '2026-09-08 12:00:00'
        cursor.execute(
            f'SELECT accepted_at, source_timestamp FROM briefing_schedule_changes '
            f'WHERE user_id={placeholder} AND event_id={placeholder}',
            (uid, 'practice'))
        accepted_at, change_source_timestamp = cursor.fetchone()
        assert str(accepted_at) == acceptance
        assert str(change_source_timestamp) == '2026-09-08 12:00:00'
        conn.rollback()
    finally:
        release()


@pytest.mark.parametrize('bad_timestamp', ['', None, 'not-a-clock'])
def test_caller_owned_mode_rejects_missing_or_invalid_timestamp_before_mutation(
        memory_db, bad_timestamp):
    uid = _seed(memory_db)
    conn, release = _raw_connection(memory_db)
    try:
        with pytest.raises(ValueError, match='applied_at'):
            _apply(memory_db, conn, uid, [_cancel_update()], [
                _source(memory_db, 'cancel-mail', '2026-09-07 12:00:00',
                        'Practice is canceled today')], applied_at=bad_timestamp)
        if isinstance(memory_db, Database):
            assert not conn.in_transaction
    finally:
        release()
    assert memory_db.get_pending_event('practice')['start_time'] == \
        '2026-09-24 18:00:00'


def test_default_call_still_commits_authoritative_update(memory_db):
    uid = _seed(memory_db)
    if isinstance(memory_db, Database):
        from briefing_state import apply_state_updates
    else:
        from briefing_state_pg import apply_state_updates
    conn, release = _raw_connection(memory_db)
    try:
        result = apply_state_updates(
            conn, uid, [_cancel_update()],
            [_source(memory_db, 'cancel-mail', '2026-09-07 12:00:00',
                     'Practice is canceled today')])
    finally:
        release()
    assert result['accepted']
    assert _scalar(
        memory_db,
        'SELECT canceled FROM briefing_item_state WHERE user_id=? AND item_id=?',
        (uid, 'practice')) == 1
