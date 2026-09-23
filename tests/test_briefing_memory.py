import json
import sqlite3
import pytest

from briefing_memory import (
    _context_source,
    _source,
    _source_quote_is_present,
    memory_prompt,
    read_memory_snapshot,
)
from briefing_state import _source_quote_in_body


def test_source_quote_matching_ignores_only_inline_email_artifacts():
    source = (
        ">>>>> Please email the school office <schooloffice@example.org> and\n"
        ">>>>> Morgan Vale about attendance and the bus."
    )
    quote = "Please email the school office and Morgan Vale about attendance and the bus."

    assert _source_quote_in_body(source, quote)
    assert _source_quote_in_body(
        source,
        "Please email the school office <schooloffice@example.org> and "
        "Morgan Vale about attendance and the bus.",
    )


@pytest.mark.parametrize("quote", [
    "Please email the school office and Morgan Vail about attendance and the bus.",
    "Please email the school office and Morgan Vale about the bus.",
    "Please do not email the school office and Morgan Vale about attendance and the bus.",
    "Please email the school office <school office> and Morgan Vale about attendance and the bus.",
    "Please email the school office <wrong@example.org> and Morgan Vale about attendance and the bus.",
])
def test_source_quote_matching_rejects_changed_missing_or_untrusted_text(quote):
    source = (
        ">>>>> Please email the school office <schooloffice@example.org> and\n"
        ">>>>> Morgan Vale about attendance and the bus."
    )

    assert not _source_quote_in_body(source, quote)


@pytest.mark.parametrize("source", [
    ">>>>> Please email the school office <do not> and\n"
    ">>>>> Morgan Vale about attendance and the bus.",
    ">>>>> Please email the school office <school office> and\n"
    ">>>>> Morgan Vale about attendance and the bus.",
    ">>>>> Please email the school office <school..office@example.org> and\n"
    ">>>>> Morgan Vale about attendance and the bus.",
])
def test_source_quote_matching_keeps_non_email_angle_text_in_boundary(source):
    quote = "Please email the school office and Morgan Vale about attendance and the bus."

    assert not _source_quote_in_body(source, quote)


def test_source_quote_presence_uses_the_same_verified_transport_matching():
    source = {
        "subject": "2S routing",
        "body": (
            ">>>>> Please email the school office <schooloffice@example.org> and\n"
            ">>>>> Morgan Vale about attendance and the bus."
        ),
    }

    assert _source_quote_is_present(
        source,
        "Please email the school office and Morgan Vale about attendance and the bus.",
    )


def test_context_proposal_validation_accepts_verified_inline_email_quote():
    source = {
        "gmail_id": "mail-2s",
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-14T14:20:33Z",
        "subject": "2S routing",
        "body": (
            ">>>>> Please email the school office <schooloffice@example.org> and\n"
            ">>>>> Morgan Vale about attendance and the bus."
        ),
    }
    proposal = {
        "response_ref": "ctx-2s-routing",
        "source_email_id": "mail-2s",
        "source_mailbox_user_id": "mailbox-a",
        "source_timestamp": "2026-09-14T14:20:33Z",
        "evidence_quote": (
            "Please email the school office and Morgan Vale about attendance and the bus."
        ),
        "fields": {
            "context_type": "contact",
            "instructions": (
                "Please email the school office and Morgan Vale about attendance and the bus."
            ),
        },
    }

    bound, reason = _context_source(proposal, [source])

    assert reason is None
    assert bound is not None


def test_snapshot_preserves_missing_time_and_parent_decision_and_digest(temp_db):
    uid = 'owner-memory'
    temp_db.create_user(uid, 'owner@example.com')
    temp_db.add_pending_event('date-only', 'School closed', '2026-09-20', user_id=uid)
    with _real_conn(temp_db) as conn:
        conn.execute("""INSERT INTO parent_item_decisions
            (decision_id,user_id,item_kind,item_id,title_normalized)
            VALUES ('d1',?,'event','date-only','school closed')""", (uid,))
        conn.commit()
        snapshot = read_memory_snapshot(conn, uid, '2026-09-14')
    fact = snapshot['facts'][0]
    assert fact['time'] is None
    assert fact['parent_decision'][0]['decision_id'] == 'd1'
    assert snapshot['manifest']['eligible_refs'] == snapshot['manifest']['supplied_refs']
    assert len(snapshot['manifest']['input_digest']) == 64
    assert 'access_token' not in memory_prompt(snapshot)


def test_manifest_has_no_silent_cap(temp_db):
    uid = 'owner-memory'
    temp_db.create_user(uid, 'owner@example.com')
    for index in range(45):
        temp_db.add_action_item(f'item-{index}', f'Task {index}', uid)
    snapshot = temp_db.get_briefing_memory_snapshot(uid, '2026-09-14')
    manifest = snapshot['manifest']
    assert len(snapshot['facts']) == 45
    assert set(manifest['eligible_refs']) == set(manifest['supplied_refs']) | set(manifest['pending_refs'])


def _real_conn(db):
    conn = sqlite3.connect(db.db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _state(conn, uid, kind, item_id, *, source='mail', clock='2026-09-10 09:00:00',
           revision=1, canceled=0, linked=None, provenance=None):
    conn.execute("""INSERT INTO briefing_item_state
        (user_id,item_kind,item_id,canceled,linked_event_id,source_series_key,
         source_email_id,source_timestamp,revision,provenance_json)
        VALUES (?,?,?,?,?,?,?,?,?,?)""", (
        uid, kind, item_id, canceled, linked, None, source, clock, revision,
        json.dumps(provenance) if provenance is not None else '{}'))


def test_real_schema_keeps_siblings_and_user_scope(temp_db):
    uid, other = 'owner-memory', 'other-memory'
    temp_db.create_user(uid, 'owner@example.com')
    temp_db.create_user(other, 'other@example.com')
    temp_db.add_action_item('jack-form', 'Return form', uid, deadline='2026-09-16', child_name='Jack')
    temp_db.add_action_item('lucie-form', 'Return form', uid, deadline='2026-09-16', child_name='Lucie')
    temp_db.add_action_item('other-form', 'Return form', other, deadline='2026-09-16', child_name='Other')
    snapshot = temp_db.get_briefing_memory_snapshot(uid, '2026-09-14')
    assert {fact['item_id'] for fact in snapshot['facts']} == {'jack-form', 'lucie-form'}


def test_real_schema_parses_timed_date_only_all_day_and_stripped(temp_db):
    uid = 'date-memory'
    temp_db.create_user(uid, 'date@example.com')
    temp_db.add_pending_event('timed', 'Timed', '2026-09-20T15:30:00Z', user_id=uid)
    temp_db.add_pending_event('date-only', 'Date only', '2026-09-21', user_id=uid)
    temp_db.add_pending_event('all-day', 'All day', '2026-09-22T00:00:00', user_id=uid, all_day=True)
    temp_db.add_pending_event('stripped', 'Unsupported date', '2026-09-23', user_id=uid)
    with _real_conn(temp_db) as conn:
        conn.execute("UPDATE pending_events SET date_stripped=1 WHERE event_id='stripped'")
        conn.execute("UPDATE pending_events SET event_group_id=42, memory_type='durable', school_calendar_audience='Pre-K', date_authority=2, attribution_evidence='roster' WHERE event_id='timed'")
        conn.commit()
        snapshot = read_memory_snapshot(conn, uid, '2026-09-14')
    facts = {fact['item_id']: fact for fact in snapshot['facts']}
    assert (facts['timed']['date'], facts['timed']['time']) == ('2026-09-20', '15:30')
    assert facts['timed']['fields']['start_time'] == '2026-09-20T15:30:00Z'
    assert facts['timed']['fields']['event_group_id'] == 42
    assert facts['timed']['fields']['memory_type'] == 'durable'
    assert facts['timed']['fields']['school_calendar_audience'] == 'Pre-K'
    assert facts['timed']['fields']['date_authority'] == 2
    assert facts['timed']['fields']['attribution_evidence'] == 'roster'
    assert (facts['date-only']['date'], facts['date-only']['time']) == ('2026-09-21', None)
    assert (facts['all-day']['date'], facts['all-day']['time']) == ('2026-09-22', None)
    assert (facts['stripped']['date'], facts['stripped']['time'], facts['stripped']['date_stripped']) == (None, None, True)


def test_real_schema_state_is_authoritative_and_source_provenance_is_conservative(temp_db):
    uid = 'state-memory'
    temp_db.create_user(uid, 'state@example.com')
    temp_db.add_pending_event('cancelled', 'Cancelled', '2026-09-20', user_id=uid,
                              source_email_id='old-mail', source_mailbox_user_id='mailbox-1')
    with _real_conn(temp_db) as conn:
        _state(conn, uid, 'event', 'cancelled', source='accepted-mail', clock='2026-09-10 11:00:00',
               revision=7, canceled=1, linked='event-link',
               provenance={'source_email_ids': ['accepted-mail'], 'source_timestamp': '2026-09-10 11:00:00'})
        conn.commit()
        fact = read_memory_snapshot(conn, uid, '2026-09-14')['facts'][0]
    assert fact['status'] == 'canceled'
    assert fact['revision'] == 7
    assert fact['fields']['linked_event_id'] == 'event-link'
    assert fact['source']['source_id'] == 'accepted-mail'
    assert fact['source']['source_timestamp'] == '2026-09-10 11:00:00'
    assert fact['source']['source_mailbox_user_id'] == ''
    assert fact['source']['original_source'] == {
        'source_id': 'old-mail', 'source_mailbox_user_id': 'mailbox-1'}
    assert fact['source']['evidence_status'] == 'legacy_unverified'
    assert fact['source']['accepted_update_provenance']['source_email_ids'] == ['accepted-mail']


def test_real_register_source_revision_zero_is_preserved_and_digest_changes(temp_db):
    uid = 'revision-memory'
    temp_db.create_user(uid, 'revision@example.com')
    temp_db.add_pending_event('revision', 'Revision', '2026-09-20', user_id=uid,
                              source_email_id='mail')
    temp_db.register_briefing_item_source(
        uid, 'event', 'revision',
        {'gmail_id': 'mail', 'date': '2026-09-10 09:00:00', 'body': 'Revision'})
    with _real_conn(temp_db) as conn:
        zero = read_memory_snapshot(conn, uid, '2026-09-14')
        assert zero['facts'][0]['revision'] == 0
        conn.execute("UPDATE briefing_item_state SET revision=1 WHERE item_id='revision'")
        conn.commit()
        one = read_memory_snapshot(conn, uid, '2026-09-14')
    assert one['facts'][0]['revision'] == 1
    assert zero['manifest']['input_digest'] != one['manifest']['input_digest']


def test_real_schema_source_id_without_validated_provenance_is_legacy(temp_db):
    uid = 'legacy-source-memory'
    temp_db.create_user(uid, 'legacy@example.com')
    temp_db.add_pending_event('legacy', 'Legacy', '2026-09-20', user_id=uid,
                              source_email_id='mail-only')
    with _real_conn(temp_db) as conn:
        _state(conn, uid, 'event', 'legacy', source='mail-only', clock='2026-09-10 11:00:00', provenance={})
        conn.commit()
        fact = read_memory_snapshot(conn, uid, '2026-09-14')['facts'][0]
    assert fact['source']['evidence_status'] == 'legacy_unverified'


def test_state_source_with_colliding_or_equal_id_never_inherits_row_mailbox(temp_db):
    uid = 'source-pair-memory'
    temp_db.create_user(uid, 'source-pair@example.com')
    temp_db.add_pending_event('same-id', 'Same ID', '2026-09-20', user_id=uid,
                              source_email_id='same-id', source_mailbox_user_id='old-mailbox')
    with _real_conn(temp_db) as conn:
        _state(conn, uid, 'event', 'same-id', source='same-id', clock='2026-09-11 11:00:00')
        conn.commit()
        fact = read_memory_snapshot(conn, uid, '2026-09-14')['facts'][0]
    assert fact['source']['source_mailbox_user_id'] == ''
    assert fact['source']['original_source'] == {
        'source_id': 'same-id', 'source_mailbox_user_id': 'old-mailbox'}


def test_state_source_quote_stays_with_original_row_source():
    source = _source(
        {'source_email_id': 'same-id', 'source_mailbox_user_id': 'old-mailbox',
         'evidence_quote': 'Original source words'},
        {'source_email_id': 'same-id', 'source_timestamp': '2026-09-11 11:00:00',
         'provenance_json': '{}'},
    )
    assert 'evidence_quote' not in source
    assert source['original_source']['evidence_quote'] == 'Original source words'


def test_without_state_original_source_pair_is_preserved_as_legacy(temp_db):
    uid = 'legacy-pair-memory'
    temp_db.create_user(uid, 'legacy-pair@example.com')
    temp_db.add_pending_event('legacy-pair', 'Legacy pair', '2026-09-20', user_id=uid,
                              source_email_id='legacy-mail', source_mailbox_user_id='mailbox')
    snapshot = temp_db.get_briefing_memory_snapshot(uid, '2026-09-14')
    source = snapshot['facts'][0]['source']
    assert source['source_id'] == 'legacy-mail'
    assert source['source_mailbox_user_id'] == 'mailbox'
    assert source['evidence_status'] == 'legacy_unverified'


def test_real_schema_series_target_and_undo_semantics_do_not_resurrect(temp_db):
    uid = 'series-memory'
    temp_db.create_user(uid, 'series@example.com')
    for item_id, day in [('jack-1', '2026-09-20'), ('jack-2', '2026-09-27'), ('lucie-1', '2026-09-20')]:
        temp_db.add_pending_event(item_id, 'Practice', day, user_id=uid, child_name='Jack' if item_id.startswith('jack') else 'Lucie', source_email_id='series-mail')
    with _real_conn(temp_db) as conn:
        conn.execute("UPDATE pending_events SET source_series_key='series-1', series_key_evidence='series proof' WHERE user_id=? AND child_name='Jack'", (uid,))
        conn.execute("""INSERT INTO parent_item_decisions
            (decision_id,user_id,item_kind,item_id,scope,source_email_id,source_series_key,
             series_subject_child,decision_action,title_normalized,old_child,new_child)
            VALUES ('series-stop',?,?,?,?,?,?,?,?,?,?,?)""", (uid, 'event', 'jack-1', 'series', 'series-mail', 'series-1', 'Jack', 'stop', 'practice', 'Jack', 'Jack'))
        conn.execute("""INSERT INTO parent_decision_targets
            (decision_id,item_kind,item_id,old_child,applied_child)
            VALUES ('series-stop','event','jack-1','Jack','Jack'),('series-stop','event','jack-2','Jack','Jack')""")
        conn.execute("UPDATE parent_item_decisions SET undone_at='2026-09-14' WHERE decision_id='series-stop'")
        conn.execute("""INSERT INTO parent_item_decisions
            (decision_id,user_id,item_kind,item_id,scope,source_email_id,source_series_key,
             series_subject_child,decision_action,title_normalized,old_child,new_child,undone_at)
            VALUES ('series-undone',?,?,?,?,?,?,?,?,?,?,?,?)""", (uid, 'event', 'jack-1', 'series', 'series-mail', 'series-1', 'Jack', 'stop', 'practice', 'Jack', 'Jack', '2026-09-14'))
        conn.commit()
        snapshot = read_memory_snapshot(conn, uid, '2026-09-14')
    # The later undone series action wins for that series, so no target gets a
    # stale decision that could resurrect a stopped occurrence.
    assert all(not fact['parent_decision'] for fact in snapshot['facts'])


def test_real_parent_series_targets_and_occurrence_undo_follow_database_semantics(temp_db):
    uid = 'parent-memory'
    temp_db.create_user(uid, 'parent@example.com')
    for item_id, day in [('e1', '2026-09-20'), ('e2', '2026-09-27')]:
        temp_db.add_pending_event(item_id, 'Practice', day, user_id=uid,
                                  child_name='Jack', source_email_id='series-mail')
    with _real_conn(temp_db) as conn:
        conn.execute("UPDATE pending_events SET source_series_key='series-2', series_key_evidence='proof' WHERE user_id=?", (uid,))
        conn.commit()
    series_decision = temp_db.save_parent_series_stop(uid, 'event', 'e1')
    assert series_decision
    with _real_conn(temp_db) as conn:
        stopped = read_memory_snapshot(conn, uid, '2026-09-14')
    assert {fact['item_id'] for fact in stopped['facts'] if fact['parent_decision']} == {'e1', 'e2'}
    assert temp_db.undo_parent_series_stop(uid, series_decision, 'event', 'e1')
    with _real_conn(temp_db) as conn:
        restored = read_memory_snapshot(conn, uid, '2026-09-14')
    assert all(not fact['parent_decision'] for fact in restored['facts'])

    first = temp_db.save_parent_item_correction(uid, 'event', 'e1', new_date='2026-09-21')
    second = temp_db.save_parent_item_correction(uid, 'event', 'e1', new_date='2026-09-22')
    assert first and second and temp_db.undo_parent_decision(uid, second, 'event', 'e1')
    with _real_conn(temp_db) as conn:
        fact = next(f for f in read_memory_snapshot(conn, uid, '2026-09-14')['facts'] if f['item_id'] == 'e1')
    assert fact['parent_decision'][0]['decision_id'] == first


def test_real_statuses_include_done_and_dismissed(temp_db):
    uid = 'status-memory'
    temp_db.create_user(uid, 'status@example.com')
    temp_db.add_action_item('done', 'Done', uid)
    temp_db.add_pending_event('dismissed', 'Dismissed', '2026-09-20', user_id=uid)
    temp_db.add_pending_event('hidden', 'Hidden', '2026-09-21', user_id=uid)
    temp_db.add_pending_event('kept', 'Kept', '2026-09-22', user_id=uid)
    with _real_conn(temp_db) as conn:
        conn.execute("UPDATE action_items SET done=1 WHERE item_id='done'")
        conn.execute("UPDATE pending_events SET dismissed_at='2026-09-14' WHERE event_id='dismissed'")
        conn.execute("UPDATE pending_events SET hidden_at='2026-09-14', hidden_reason='judge_relevance' WHERE event_id='hidden'")
        conn.execute("UPDATE pending_events SET hidden_at='2026-09-14', user_unhidden_at='2026-09-14', user_unhidden_source='user' WHERE event_id='kept'")
        conn.commit()
        facts = {f['item_id']: f for f in read_memory_snapshot(conn, uid, '2026-09-14')['facts']}
    assert facts['done']['status'] == 'done'
    assert facts['dismissed']['status'] == 'dismissed'
    assert facts['hidden']['status'] == 'hidden'
    assert facts['hidden']['fields']['hidden_reason'] == 'judge_relevance'
    assert facts['kept']['status'] == 'active'
    assert facts['kept']['fields']['user_unhidden_source'] == 'user'


def test_real_schema_digest_changes_for_day_revision_source_and_parent(temp_db):
    uid = 'digest-memory'
    temp_db.create_user(uid, 'digest@example.com')
    temp_db.add_pending_event('event', 'Event', '2026-09-20', user_id=uid, source_email_id='mail')
    with _real_conn(temp_db) as conn:
        _state(conn, uid, 'event', 'event', source='mail', revision=1,
               provenance={'source_email_ids': ['mail'], 'source_timestamp': '2026-09-10 09:00:00'})
        conn.commit()
        first = read_memory_snapshot(conn, uid, '2026-09-14')
        second = read_memory_snapshot(conn, uid, '2026-09-15')
        conn.execute("UPDATE briefing_item_state SET revision=2 WHERE item_id='event'")
        conn.commit()
        third = read_memory_snapshot(conn, uid, '2026-09-14')
        conn.execute("""UPDATE briefing_item_state
            SET source_email_id='mail-2', source_timestamp='2026-09-11 09:00:00',
                provenance_json='{"source_email_ids":["mail-2"],"source_timestamp":"2026-09-11 09:00:00"}'
            WHERE item_id='event'""")
        conn.commit()
        source_changed = read_memory_snapshot(conn, uid, '2026-09-14')
        conn.execute("""INSERT INTO parent_item_decisions
            (decision_id,user_id,item_kind,item_id,title_normalized,new_child)
            VALUES ('d','digest-memory','event','event','event','Jack')""")
        conn.commit()
        fourth = read_memory_snapshot(conn, uid, '2026-09-14')
    assert len({first['manifest']['input_digest'], second['manifest']['input_digest'],
                third['manifest']['input_digest'], source_changed['manifest']['input_digest'],
                fourth['manifest']['input_digest']}) == 5


def test_missing_required_table_and_any_failure_restore_row_factory(temp_db):
    uid = 'failure-memory'
    temp_db.create_user(uid, 'failure@example.com')
    conn = _real_conn(temp_db)
    original = conn.row_factory
    conn.execute('DROP TABLE action_items')
    with pytest.raises(ValueError, match='action_items'):
        read_memory_snapshot(conn, uid, '2026-09-14')
    assert conn.row_factory is original
    conn.close()


def test_failure_after_row_factory_switch_restores_factory(temp_db):
    uid = 'failure-after-switch'
    temp_db.create_user(uid, 'failure-after@example.com')
    conn = _real_conn(temp_db)
    original = conn.row_factory
    def authorizer(action, arg1, arg2, dbname, source):
        if action == sqlite3.SQLITE_READ and arg1 == 'pending_events':
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    conn.set_authorizer(authorizer)
    with pytest.raises(sqlite3.DatabaseError):
        read_memory_snapshot(conn, uid, '2026-09-14')
    assert conn.row_factory is original
    conn.close()


def test_read_uses_one_transaction_without_taking_over_callers_transaction(temp_db):
    uid = 'transaction-memory'
    temp_db.create_user(uid, 'transaction@example.com')
    conn = _real_conn(temp_db)
    conn.execute('BEGIN')
    read_memory_snapshot(conn, uid, '2026-09-14')
    assert conn.in_transaction
    conn.rollback()
    conn.close()


def test_real_schema_authorizer_observes_no_write_operations(temp_db):
    uid = 'readonly-memory'
    temp_db.create_user(uid, 'readonly@example.com')
    temp_db.add_pending_event('read', 'Read', '2026-09-20', user_id=uid)
    conn = _real_conn(temp_db)
    writes = []
    def authorizer(action, arg1, arg2, dbname, source):
        if action in {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE,
                      sqlite3.SQLITE_ALTER_TABLE, sqlite3.SQLITE_DROP_TABLE}:
            writes.append((action, arg1, arg2))
        return sqlite3.SQLITE_OK
    conn.set_authorizer(authorizer)
    read_memory_snapshot(conn, uid, '2026-09-14')
    assert writes == []
    conn.close()
