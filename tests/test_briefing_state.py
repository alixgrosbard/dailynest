import sqlite3
import json
from unittest.mock import MagicMock

import pytest

import sms_moments

QUOTE = 'This field trip is canceled today'


def _src(gmail_id, timestamp='2026-09-09 15:00:00'):
    return {'gmail_id': gmail_id, 'source_timestamp': timestamp, 'body': QUOTE}


@pytest.fixture
def conn():
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.executescript('''
        CREATE TABLE pending_events (
            event_id TEXT PRIMARY KEY, user_id TEXT, title TEXT,
            start_time TEXT, child_name TEXT, source_email_id TEXT);
        CREATE TABLE action_items (
            item_id TEXT PRIMARY KEY, user_id TEXT, task TEXT,
            deadline TEXT, child_name TEXT, source_email_id TEXT,
            done INTEGER DEFAULT 0, done_at TEXT);
        CREATE TABLE parent_item_decisions (
            decision_id TEXT PRIMARY KEY, user_id TEXT, item_kind TEXT,
            item_id TEXT, old_date TEXT, new_date TEXT, undone_at TEXT);
    ''')
    from briefing_state import ensure_briefing_state_schema
    ensure_briefing_state_schema(db)
    return db


def _event(conn, event_id='trip', user='u1', child='Mia',
           start='2026-09-10', source='invite'):
    conn.execute('INSERT INTO pending_events VALUES (?,?,?,?,?,?)',
                 (event_id, user, 'Field trip, pack lunch', start, child, source))
    from briefing_state import register_item_source
    register_item_source(conn, user, 'event', event_id, {
        'gmail_id': source, 'date': '2026-09-08 12:00:00'})


def _action(conn, item_id='slip', user='u1', child='Mia',
            due='2026-09-10', source='invite'):
    conn.execute('INSERT INTO action_items VALUES (?,?,?,?,?,?,0,NULL)',
                 (item_id, user, 'Sign the field trip slip', due, child, source))
    from briefing_state import register_item_source
    register_item_source(conn, user, 'action', item_id, {
        'gmail_id': source, 'date': '2026-09-08 12:00:00'})


def test_current_cancellation_updates_stored_event_and_blocks_linked_sms(conn):
    from briefing_state import apply_state_updates, annotate_sms_candidates
    _event(conn)
    _action(conn)
    result = apply_state_updates(conn, 'u1', [{
        'kind': 'event', 'item_id': 'trip', 'status': 'canceled',
            'source_email_ids': ['cancel-mail'],
            'evidence_quote': QUOTE,
        'source_timestamp': '2026-09-09 15:00:00',
    }, {
        'kind': 'action', 'item_id': 'slip', 'linked_event_id': 'trip',
            'source_email_ids': ['cancel-mail'],
            'evidence_quote': QUOTE,
        'source_timestamp': '2026-09-09 15:00:00',
    }], [_src('cancel-mail')])
    assert [x['item_id'] for x in result['accepted']] == ['trip', 'slip']

    events, actions = annotate_sms_candidates(
        conn, 'u1', [dict(conn.execute(
            "SELECT *, '2020-01-01 00:00:00' created_at FROM pending_events"
        ).fetchone())], [dict(conn.execute(
            "SELECT *, 'action' item_type, '2020-01-01 00:00:00' created_at "
            "FROM action_items").fetchone())])
    assert sms_moments.qualify_items(
        events, actions, '2026-09-09 16:00:00') == []


def test_matching_confirmation_completes_only_named_task_and_keeps_trip(conn):
    from briefing_state import apply_state_updates
    _event(conn)
    _action(conn, 'slip')
    _action(conn, 'lunch', source='newsletter')
    result = apply_state_updates(conn, 'u1', [{
        'kind': 'action', 'item_id': 'slip', 'status': 'completed',
        'linked_event_id': 'trip', 'source_email_ids': ['receipt'],
        'evidence_quote': QUOTE,
        'source_timestamp': '2026-09-09 17:00:00',
    }], [_src('receipt', '2026-09-09 17:00:00')])
    assert len(result['accepted']) == 1
    assert conn.execute("SELECT done FROM action_items WHERE item_id='slip'").fetchone()[0] == 1
    assert conn.execute("SELECT done FROM action_items WHERE item_id='lunch'").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM pending_events WHERE event_id='trip'").fetchone()[0] == 1


def test_foreign_id_and_unseen_evidence_are_skipped_without_blocking_valid_update(conn):
    from briefing_state import apply_state_updates
    _event(conn, 'mine')
    _event(conn, 'foreign', user='u2')
    result = apply_state_updates(conn, 'u1', [
        {'kind': 'event', 'item_id': 'foreign', 'status': 'canceled',
         'source_email_ids': ['current'], 'source_timestamp': '2026-09-09 15:00:00'},
        {'kind': 'event', 'item_id': 'mine', 'status': 'canceled',
         'source_email_ids': ['invented'], 'source_timestamp': '2026-09-09 15:00:00'},
        {'kind': 'event', 'item_id': 'mine', 'status': 'canceled',
         'source_email_ids': ['current'], 'source_timestamp': '2026-09-09 15:00:00',
         'evidence_quote': QUOTE},
    ], [_src('current')])
    # Only the valid same-user target reaches quote validation.
    assert len(result['accepted']) == 1
    assert len(result['skipped']) == 2


def test_newer_reschedule_keeps_id_and_stale_source_cannot_revert(conn):
    from briefing_state import apply_state_updates
    _event(conn, start='2026-09-10 15:00:00')
    newer = {'kind': 'event', 'item_id': 'trip',
             'values': {'start_time': '2026-09-10 14:00:00'},
             'source_email_ids': ['new'],
             'evidence_quote': QUOTE,
             'source_timestamp': '2026-09-09 18:00:00'}
    stale = {'kind': 'event', 'item_id': 'trip',
             'values': {'start_time': '2026-09-10 15:00:00'},
             'source_email_ids': ['old'],
             'evidence_quote': QUOTE,
             'source_timestamp': '2026-09-09 17:00:00'}
    assert apply_state_updates(conn, 'u1', [newer], [
        _src('new', '2026-09-09 18:00:00')
    ])['accepted']
    result = apply_state_updates(conn, 'u1', [stale], [
        _src('old', '2026-09-09 17:00:00')
    ])
    row = conn.execute("SELECT event_id,start_time FROM pending_events").fetchone()
    assert tuple(row) == ('trip', '2026-09-10 14:00:00')
    assert result['skipped'][0]['reason'] == 'stale_source'


def test_parent_correction_turns_newer_source_into_conflict_not_reversal(conn):
    from briefing_state import apply_state_updates
    _event(conn)
    conn.execute("INSERT INTO parent_item_decisions VALUES "
                 "('d1','u1','event','trip','2026-09-10','2026-09-12',NULL)")
    result = apply_state_updates(conn, 'u1', [{
        'kind': 'event', 'item_id': 'trip',
        'values': {'start_time': '2026-09-11'},
        'source_email_ids': ['new'], 'source_timestamp': '2026-09-09 18:00:00',
        'evidence_quote': QUOTE,
    }], [_src('new', '2026-09-09 18:00:00')])
    assert not result['accepted']
    assert result['conflicts'][0]['reason'] == 'parent_decision_conflict'
    assert conn.execute("SELECT start_time FROM pending_events").fetchone()[0] == '2026-09-10'


def test_link_requires_exact_event_same_user_child_and_occurrence(conn):
    from briefing_state import apply_state_updates
    _event(conn)
    _event(conn, 'other-day', start='2026-09-17')
    _event(conn, 'other-child', child='Leo')
    _action(conn)
    current = [_src('mail', '2026-09-09 12:00:00')]
    for linked in ('other-day', 'other-child'):
        result = apply_state_updates(conn, 'u1', [{
            'kind': 'action', 'item_id': 'slip', 'linked_event_id': linked,
                'source_email_ids': ['mail'], 'source_timestamp': '2026-09-09 12:00:00',
                'evidence_quote': QUOTE,
        }], current)
        assert result['skipped'][0]['reason'] == 'invalid_event_link'


def test_source_clock_comes_from_fetched_source_not_writer_claim(conn):
    from briefing_state import apply_state_updates
    _event(conn)
    result = apply_state_updates(conn, 'u1', [{
        'kind': 'event', 'item_id': 'trip', 'status': 'canceled',
        'source_email_ids': ['mail'],
        'source_timestamp': '2099-01-01 00:00:00',
    }], [{'gmail_id': 'mail', 'date': 'Wed, 09 Sep 2026 15:00:00 -0400'}])
    assert result['skipped'][0]['reason'] == 'source_timestamp_mismatch'


def test_remember_context_exposes_exact_targets_and_state(conn):
    from briefing_state import apply_state_updates, build_remember_state
    _event(conn)
    apply_state_updates(conn, 'u1', [{
        'kind': 'event', 'item_id': 'trip', 'status': 'canceled',
        'source_email_ids': ['mail'],
        'evidence_quote': QUOTE,
    }], [{'gmail_id': 'mail', 'date': 'Wed, 09 Sep 2026 15:00:00 -0400',
          'body': QUOTE}])
    remembered = build_remember_state(conn, 'u1')
    assert remembered == [{
        'kind': 'event', 'item_id': 'trip',
        'title': 'Field trip, pack lunch', 'child': 'Mia',
        'date': '2026-09-10', 'canceled': True,
        'linked_event_id': None,
        'source_timestamp': '2026-09-09 19:00:00+00:00', 'revision': 1,
    }]


def test_first_update_must_be_newer_than_registered_original_source(conn):
    from briefing_state import apply_state_updates, register_item_source
    _event(conn)
    assert register_item_source(conn, 'u1', 'event', 'trip', {
        'gmail_id': 'invite', 'date': 'Wed, 09 Sep 2026 18:00:00 -0400'})
    conn.execute("UPDATE briefing_item_state SET source_timestamp=? "
                 "WHERE item_kind='event' AND item_id='trip'",
                 ('2026-09-09 22:00:00+00:00',))
    result = apply_state_updates(conn, 'u1', [{
        'kind': 'event', 'item_id': 'trip', 'status': 'canceled',
        'source_email_ids': ['old'],
        'evidence_quote': QUOTE,
    }], [{'gmail_id': 'old', 'date': 'Wed, 09 Sep 2026 17:00:00 -0400',
          'body': QUOTE}])
    assert result['skipped'][0]['reason'] == 'stale_source'


def test_completion_is_not_blocked_by_unrelated_kid_correction(conn):
    from briefing_state import apply_state_updates
    _action(conn)
    conn.execute("INSERT INTO parent_item_decisions VALUES "
                 "('d1','u1','action','slip',NULL,NULL,NULL)")
    result = apply_state_updates(conn, 'u1', [{
        'kind': 'action', 'item_id': 'slip', 'status': 'completed',
        'source_email_ids': ['receipt'],
        'evidence_quote': QUOTE,
    }], [{'gmail_id': 'receipt', 'date': 'Wed, 09 Sep 2026 17:00:00 -0400',
          'body': QUOTE}])
    assert result['accepted']
    assert conn.execute("SELECT done FROM action_items").fetchone()[0] == 1


def test_wrong_kind_status_or_values_are_skipped_without_mutation(conn):
    from briefing_state import apply_state_updates
    _event(conn)
    _action(conn)
    updates = [
        {'kind': 'event', 'item_id': 'trip', 'status': 'completed'},
        {'kind': 'action', 'item_id': 'slip', 'status': 'canceled'},
        {'kind': 'action', 'item_id': 'slip',
         'values': {'start_time': '2026-09-11'}},
    ]
    for update in updates:
        update.update(source_email_ids=['mail'], evidence_quote=QUOTE)
    result = apply_state_updates(conn, 'u1', updates, [_src('mail')])
    assert [x['reason'] for x in result['skipped']] == [
        'invalid_status', 'invalid_status', 'invalid_values']
    assert conn.execute("SELECT start_time FROM pending_events").fetchone()[0] == '2026-09-10'
    assert conn.execute("SELECT done FROM action_items").fetchone()[0] == 0


def test_normal_writer_run_maps_real_source_and_accepts_cancellation(
        temp_db, monkeypatch):
    import oneshot_digest
    uid = temp_db.create_user('pilot@example.com', 'google-pilot', 'Pat')
    temp_db.add_child(uid, 'Mia')
    temp_db.add_pending_event('trip', 'Field trip, pack lunch',
                              '2026-09-10', user_id=uid,
                              child_name='Mia', source_email_id='invite')
    temp_db.register_briefing_item_source(uid, 'event', 'trip', {
        'gmail_id': 'invite', 'date': '2026-09-08 12:00:00'})
    monkeypatch.setenv('BRIEFING_UPGRADES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_UPGRADES_ALLOWLIST', 'pilot@example.com')
    monkeypatch.setattr(oneshot_digest, '_one_brain_enabled_for_run',
                        lambda *a, **k: True)
    reply = json.dumps({
        'summary': 'The field trip was canceled.',
        'events': [{'title': 'Field trip, pack lunch', 'date': '2026-09-10',
                    'time': '', 'child': 'Mia', 'location': '',
                    'description': 'Canceled.', 'source_subject': 'Trip update',
                    'source_email_num': 1, 'source_quote': QUOTE,
                    'layer': 'must_know'}],
        'action_items': [],
        'state_updates': [{'kind': 'event', 'item_id': 'trip',
                           'status': 'canceled', 'values': {},
                           'linked_event_id': '', 'source_email_nums': [1],
                           'evidence_quote': QUOTE}],
    })
    client = MagicMock()
    response = MagicMock()
    block = MagicMock(); block.text = reply
    response.content = [block]
    response.usage.input_tokens = 1; response.usage.output_tokens = 1
    client.messages.create.return_value = response
    source = {'gmail_id': 'cancel-mail', 'sender': 'School',
              'subject': 'Trip update', 'date': '2026-09-09 15:00:00',
              'body': QUOTE}

    out = oneshot_digest.run_oneshot_digest(
        temp_db, uid, emails=[source], persist=True, client=client,
        model='claude-sonnet-4-6', as_of='2026-09-09', check=False)
    assert out['_state_update_result']['accepted'][0]['item_id'] == 'trip'
    assert out['events'][0]['event_id'] == 'trip'
    assert out['events'][0]['_state_status'] == 'canceled'
