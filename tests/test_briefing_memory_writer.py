import json
from unittest.mock import MagicMock

import pytest

from briefing_memory import validate_memory_decisions


def _snapshot(*facts, owner='u1'):
    refs = [fact['memory_ref'] for fact in facts]
    return {
        'schema_version': 1,
        'owner_id': owner,
        'as_of': '2026-09-14',
        'facts': list(facts),
        'manifest': {'supplied_refs': refs, 'eligible_refs': refs},
    }


def _fact(ref='mem_event', *, owner='u1', revision=3, status='active',
          source_id='mail-1', mailbox='mailbox-a', title='School trip',
          time='09:00'):
    return {
        'memory_ref': ref, 'kind': 'event', 'item_id': 'event-1',
        'revision': revision, 'title': title, 'child': 'Jack',
        'date': '2026-09-20', 'time': time, 'status': status,
        'fields': {'start_time': '2026-09-20T09:00:00-04:00'},
        'source': {'source_id': source_id, 'source_timestamp': '2026-09-10 09:00:00',
                   'source_mailbox_user_id': mailbox,
                   'evidence_status': 'legacy_unverified'},
        'owner_id': owner,
    }


def _source(gmail_id='mail-1', mailbox='mailbox-a', body='School trip at nine'):
    return {'gmail_id': gmail_id, 'source_mailbox_user_id': mailbox,
            'subject': 'School trip', 'body': body,
            'source_timestamp': '2026-09-12 09:00:00'}


def test_empty_decisions_report_every_supplied_ref_as_unaccounted():
    snapshot = _snapshot(_fact('mem-event'), _fact('mem-other', title='Piano'))

    result = validate_memory_decisions(snapshot, [], current_sources=[])

    assert result['accepted'] == []
    assert set(result['unaccounted']) == {'mem-event', 'mem-other'}
    assert not any(item.get('action') in {'delete', 'done', 'complete'}
                   for item in result['rejected'])


def test_omitted_memory_row_is_not_a_completion_or_deletion():
    snapshot = _snapshot(_fact('mem-kept'), _fact('mem-omitted'))
    decision = {'memory_ref': 'mem-kept', 'revision': 3,
                'action': 'update', 'reason': 'still current', 'source_email_id': 'mail-1',
                'source_mailbox_user_id': 'mailbox-a',
                'source_timestamp': _source()['source_timestamp'],
                'evidence_quote': 'School trip at nine',
                'values': {'title': 'School trip'},
                'field_quotes': {'title': 'School trip at nine'}}

    result = validate_memory_decisions(snapshot, [decision], [_source()])

    assert [item['memory_ref'] for item in result['accepted']] == ['mem-kept']
    assert result['unaccounted'] == ['mem-omitted']
    assert all(item.get('action') not in {'delete', 'done', 'complete'}
               for item in result['accepted'] + result['rejected'])


@pytest.mark.parametrize('decision, reason', [
    ({'owner_id': 'other', 'revision': 3}, 'wrong_owner'),
    ({'revision': 2}, 'stale_revision'),
])
def test_memory_mutations_reject_wrong_owner_or_stale_revision(decision, reason):
    snapshot = _snapshot(_fact())
    base = {'memory_ref': 'mem_event', 'action': 'update',
            'reason': 'source confirms it',
            'source_email_id': 'mail-1',
            'source_mailbox_user_id': 'mailbox-a',
            'evidence_quote': 'School trip at nine'}
    base.update(decision)

    result = validate_memory_decisions(snapshot, [base], [_source()])

    assert result['accepted'] == []
    assert result['rejected'][0]['reason'] == reason
    assert result['unaccounted'] == ['mem_event']


def test_invented_source_quote_is_rejected_without_promoting_legacy_proof():
    snapshot = _snapshot(_fact())
    decision = {'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
                'reason': 'source correction',
                'source_email_id': 'mail-1',
                'source_mailbox_user_id': 'mailbox-a',
                'source_timestamp': _source()['source_timestamp'],
                'evidence_quote': 'The trip is tomorrow',
                'values': {'title': 'School trip'},
                'field_quotes': {'title': 'The trip is tomorrow'}}

    result = validate_memory_decisions(snapshot, [decision], [_source()])

    assert result['accepted'] == []
    assert result['rejected'][0]['reason'] == 'source_quote_not_found'


def test_email_quote_marker_and_folded_whitespace_are_admitted_for_both_quotes():
    source = _source(body=(
        'Hi Jack,\r\n'
        '> The school trip is Tuesday at 9:00 AM.\r\n'
        '> Please send the signed form with Jack.\r\n'
        'Thanks,\r\n'
        'Maya'))
    snapshot = _snapshot(_fact())
    decision = {
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'The quoted email confirms the schedule.',
        'source_email_id': source['gmail_id'],
        'source_mailbox_user_id': source['source_mailbox_user_id'],
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': ('The school trip is Tuesday at 9:00 AM. '
                          'Please send the signed form with Jack.'),
        'values': {'title': 'School trip'},
        'field_quotes': {
            'title': ('The school trip is Tuesday at 9:00 AM. '
                      'Please send the signed form with Jack.'),
        },
    }

    result = validate_memory_decisions(snapshot, [decision], [source])

    assert [item['memory_ref'] for item in result['accepted']] == ['mem_event']
    assert result['rejected'] == []


def test_email_quote_normalization_does_not_admit_a_near_match():
    source = _source(body=(
        'Hi Jack,\r\n'
        '> The school trip is Tuesday at 9:00 AM.\r\n'
        'Thanks,\r\n'
        'Maya'))
    snapshot = _snapshot(_fact())
    decision = {
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'The quoted email confirms the schedule.',
        'source_email_id': source['gmail_id'],
        'source_mailbox_user_id': source['source_mailbox_user_id'],
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': ('The school trip is Wednesday at 9:00 AM. '
                          'Please send the signed form with Jack.'),
        'values': {'title': 'School trip'},
        'field_quotes': {
            'title': ('The school trip is Wednesday at 9:00 AM. '
                      'Please send the signed form with Jack.'),
        },
    }

    result = validate_memory_decisions(snapshot, [decision], [source])

    assert result['accepted'] == []
    assert result['rejected'][0]['reason'] == 'source_quote_not_found'


def test_parent_hidden_item_cannot_be_mutated():
    snapshot = _snapshot(_fact(status='hidden'))
    decision = {'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
                'reason': 'source correction',
                'source_email_id': 'mail-1',
                'source_mailbox_user_id': 'mailbox-a',
                'evidence_quote': 'School trip at nine',
                'values': {'title': 'School trip'},
                'field_quotes': {'title': 'School trip at nine'}}

    result = validate_memory_decisions(snapshot, [decision], [_source()])

    assert result['accepted'] == []
    assert result['rejected'][0]['reason'] == 'parent_hidden'


def test_time_mutation_requires_a_quoted_time():
    snapshot = _snapshot(_fact())
    decision = {'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
                'reason': 'source correction',
                'values': {'time': '10:00'}, 'source_email_id': 'mail-1',
                'source_mailbox_user_id': 'mailbox-a',
                'source_timestamp': _source()['source_timestamp'],
                'evidence_quote': 'School trip'}

    result = validate_memory_decisions(snapshot, [decision], [_source()])

    assert result['accepted'] == []
    assert result['rejected'][0]['reason'] == 'time_quote_required'


def test_unknown_action_is_rejected():
    snapshot = _snapshot(_fact())
    result = validate_memory_decisions(
        snapshot, [{'memory_ref': 'mem_event', 'revision': 3,
                    'action': 'change', 'reason': 'not allowed'}], [])
    assert result['rejected'][0]['reason'] == 'unknown_action'


def test_resolve_is_deferred_until_task3_transactional_semantics():
    snapshot = _snapshot(_fact())
    result = validate_memory_decisions(snapshot, [{
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'resolve',
        'reason': 'resolved from the current source',
        'source_email_id': 'mail-1', 'source_mailbox_user_id': 'mailbox-a',
        'evidence_quote': 'School trip at nine',
    }], [_source()])
    assert result['rejected'][0]['reason'] == 'unsupported_action'


@pytest.mark.parametrize('values', [None, [], '', {'title': ''},
                                    {'title': None}, {'title': 123}])
def test_update_rejects_malformed_or_empty_values(values):
    snapshot = _snapshot(_fact())
    result = validate_memory_decisions(snapshot, [{
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'source correction', 'values': values,
        'source_email_id': 'mail-1', 'source_mailbox_user_id': 'mailbox-a',
        'evidence_quote': 'School trip at nine',
    }], [_source()])
    assert result['rejected'][0]['reason'] in {
        'values_required', 'malformed_values', 'invalid_value'}


@pytest.mark.parametrize('action', ['resolve', 'merge'])
def test_resolve_and_merge_are_explicitly_deferred_to_task3(action):
    snapshot = _snapshot(_fact())
    result = validate_memory_decisions(snapshot, [{
        'memory_ref': 'mem_event', 'revision': 3, 'action': action,
        'reason': 'deferred proposal', 'values': {'title': 'School trip'},
    }], [])
    assert result['rejected'][0]['reason'] == 'unsupported_action'


def test_time_quote_that_names_a_different_value_is_rejected():
    snapshot = _snapshot(_fact())
    result = validate_memory_decisions(snapshot, [{
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
            'reason': 'source correction', 'values': {'time': '10:00'},
            'source_email_id': 'mail-1', 'source_mailbox_user_id': 'mailbox-a',
            'source_timestamp': _source()['source_timestamp'],
        'evidence_quote': 'School trip at nine',
        'field_quotes': {'time': 'School trip at nine'},
    }], [_source()])
    assert result['rejected'][0]['reason'] == 'value_not_in_quote'


def test_source_not_newer_than_stored_source_is_rejected():
    snapshot = _snapshot(_fact())
    source = _source()
    source['source_timestamp'] = '2026-09-09 09:00:00'
    result = validate_memory_decisions(snapshot, [{
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'source correction', 'source_email_id': 'mail-1',
        'source_mailbox_user_id': 'mailbox-a',
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': 'School trip at nine',
        'values': {'title': 'School trip'},
        'field_quotes': {'title': 'School trip at nine'},
    }], [source])
    assert result['rejected'][0]['reason'] == 'stale_source'


def test_active_parent_decision_protects_row_from_memory_update():
    fact = _fact()
    fact['parent_decision'] = [{'decision_id': 'd1', 'decision_action': 'stop'}]
    snapshot = _snapshot(fact)
    result = validate_memory_decisions(snapshot, [{
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'source correction', 'source_email_id': 'mail-1',
        'source_mailbox_user_id': 'mailbox-a',
        'evidence_quote': 'School trip at nine',
        'values': {'title': 'School trip'},
        'field_quotes': {'title': 'School trip at nine'},
    }], [_source()])
    assert result['rejected'][0]['reason'] == 'parent_state_protected'


def test_hidden_keep_show_today_cannot_resurrect_parent_hidden_row():
    snapshot = _snapshot(_fact(status='hidden'))
    result = validate_memory_decisions(snapshot, [{
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'keep',
        'reason': 'show today', 'values': {'show_today': True},
    }], [])
    assert result['rejected'][0]['reason'] == 'parent_hidden'


def test_field_quote_cannot_authorize_fabricated_text_suffix():
    snapshot = _snapshot(_fact())
    result = validate_memory_decisions(snapshot, [{
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'source correction', 'values': {'title': 'School trip on Mars'},
            'source_email_id': 'mail-1', 'source_mailbox_user_id': 'mailbox-a',
            'source_timestamp': _source()['source_timestamp'],
        'evidence_quote': 'School trip at nine',
        'field_quotes': {'title': 'School trip at nine'},
    }], [_source()])
    assert result['rejected'][0]['reason'] == 'value_not_in_quote'


def test_each_field_quote_must_be_in_current_source():
    snapshot = _snapshot(_fact())
    result = validate_memory_decisions(snapshot, [{
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'source correction',
        'values': {'start_time': '2026-09-20 10:00:00'},
            'source_email_id': 'mail-1', 'source_mailbox_user_id': 'mailbox-a',
            'source_timestamp': _source()['source_timestamp'],
        'evidence_quote': 'School trip at nine',
        'field_quotes': {'start_time': 'September 20 at 10:00 AM'},
    }], [_source()])
    assert result['rejected'][0]['reason'] == 'field_quote_not_found'


@pytest.mark.parametrize('revision', [True, 3.0, '3', None])
def test_revision_must_be_a_real_integer(revision):
    snapshot = _snapshot(_fact())
    result = validate_memory_decisions(snapshot, [{
        'memory_ref': 'mem_event', 'revision': revision, 'action': 'keep',
        'reason': 'still relevant',
    }], [])
    assert result['rejected'][0]['reason'] == 'invalid_revision'


def test_date_only_change_is_supported_without_inventing_midnight():
    snapshot = _snapshot(_fact())
    source = _source(body='School trip is September 21')
    result = validate_memory_decisions(snapshot, [{
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'new date confirmed', 'values': {'date': '2026-09-21'},
        'source_email_id': 'mail-1', 'source_mailbox_user_id': 'mailbox-a',
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': 'School trip is September 21',
        'field_quotes': {'date': 'School trip is September 21'},
    }], [source])
    assert result['accepted'][0]['values'] == {'date': '2026-09-21'}


@pytest.mark.parametrize('current_clock', ['', 'not-a-clock'])
def test_stale_source_with_missing_or_unparseable_clock_is_rejected(
        current_clock):
    snapshot = _snapshot(_fact())
    source = _source()
    claimed_clock = source['source_timestamp']
    source['source_timestamp'] = current_clock
    result = validate_memory_decisions(snapshot, [{
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'source correction', 'source_email_id': 'mail-1',
        'source_mailbox_user_id': 'mailbox-a',
        'source_timestamp': claimed_clock,
        'evidence_quote': 'School trip at nine',
        'values': {'title': 'School trip'},
        'field_quotes': {'title': 'School trip at nine'},
    }], [source])
    assert result['rejected'][0]['reason'] == 'source_clock_required'


def test_merge_requires_known_distinct_destination():
    snapshot = _snapshot(_fact())
    result = validate_memory_decisions(snapshot, [{
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'merge',
        'reason': 'duplicate row', 'source_email_id': 'mail-1',
        'source_mailbox_user_id': 'mailbox-a',
        'evidence_quote': 'School trip at nine',
    }], [_source()])
    assert result['rejected'][0]['reason'] == 'unsupported_action'


def test_typed_memory_row_cannot_bind_an_action_fact_as_an_event():
    import oneshot_digest

    fact = _fact('mem-action')
    fact['kind'] = 'action'
    snapshot = _snapshot(fact)
    parsed = {'events': [{'_memory_ref': 'mem-action',
                          '_state_item_id': 'event-1',
                          '_memory_revision': 3,
                          'source_kind': 'memory'}], 'action_items': []}

    oneshot_digest._bind_typed_memory_rows(parsed, snapshot)

    assert '_stored_memory_identity' not in parsed['events'][0]
    assert parsed['events'][0]['_memory_binding_error'] == \
        'memory_identity_mismatch'


def test_typed_memory_rows_bind_same_item_id_by_exact_kind_and_ref():
    import oneshot_digest

    event = _fact('mem-event')
    action = _fact('mem-action', title='Buy supplies')
    action['kind'] = 'action'
    snapshot = _snapshot(event, action)
    parsed = {
        'events': [{'_memory_ref': 'mem-event', '_state_item_id': 'event-1',
                    '_memory_revision': 3, 'source_kind': 'memory'}],
        'action_items': [{'_memory_ref': 'mem-action',
                          '_state_item_id': 'event-1', '_memory_revision': 3,
                          'source_kind': 'memory'}],
    }

    oneshot_digest._bind_typed_memory_rows(parsed, snapshot)

    assert all(row.get('_stored_memory_identity') for rows in parsed.values()
               for row in rows if isinstance(row, dict))


def test_full_fact_wins_over_lean_memory_index_for_stored_receipt():
    import oneshot_digest

    fact = _fact()
    fact['source']['stored_receipt'] = {
        'kind': 'event', 'item_id': 'event-1',
        'source_email_id': 'mail-1', 'source_mailbox_user_id': 'mailbox-a',
        'source_ref': 'source-ref', 'source_quote': 'School trip at nine',
        'source_subject': 'School trip', 'source_sender': 'school@example.test',
        'source_body_digest': 'digest',
    }
    snapshot = _snapshot(fact)
    snapshot['_memory_index'] = [{
        'memory_ref': 'mem_event', 'kind': 'event', 'item_id': 'event-1',
        'revision': 3, 'source': {'source_id': '',
                                  'source_mailbox_user_id': ''},
    }]
    parsed = {'events': [{
        'source_kind': 'memory', '_memory_ref': 'mem_event',
        '_state_item_id': 'event-1', '_memory_revision': 3,
    }], 'action_items': []}

    oneshot_digest._bind_typed_memory_rows(parsed, snapshot)

    row = parsed['events'][0]
    assert row['_stored_memory_identity'] is True
    assert row['_memory_source_receipt']['source_email_id'] == 'mail-1'
    assert row['source_quote'] == 'School trip at nine'


def test_invalid_memory_binding_clears_all_trusted_claims():
    import oneshot_digest

    fact = _fact()
    snapshot = _snapshot(fact)
    parsed = {'events': [{
        '_memory_ref': 'mem_event', '_memory_revision': 2,
        '_state_item_id': 'wrong', 'source_kind': 'memory',
        'source_ref': 'legacy', 'source_email_id': 'mail-1',
        'source_subject': 'wrong', 'source_sender': 'wrong',
        'source_mailbox_user_id': 'mailbox-a', 'source_quote': 'quoted',
        'source_evidence': {'identity': 'wrong'},
        '_source_email_id_claim': 'mail-1',
        '_source_mailbox_user_id_claim': 'mailbox-a',
        '_source_grouped_input': True, '_source_binding_ref': 'x',
        '_stored_memory_identity': True, 'title': 'Readable',
    }], 'action_items': []}

    oneshot_digest._bind_typed_memory_rows(parsed, snapshot)
    row = parsed['events'][0]

    assert row['title'] == 'Readable'
    assert row['_memory_ref'] == 'mem_event'
    assert all(key not in row for key in (
        'source_kind', 'source_ref', 'source_email_id', 'source_subject',
        'source_sender', 'source_mailbox_user_id', 'source_quote',
        'source_evidence', '_source_email_id_claim',
        '_source_mailbox_user_id_claim', '_source_grouped_input',
        '_source_binding_ref', '_stored_memory_identity', '_state_item_id'))


def test_invalid_memory_identity_survives_real_normalization_without_rebind(
        monkeypatch):
    import oneshot_digest

    snapshot = _snapshot(_fact())
    data = {'summary': '', 'events': [{
        'title': 'Readable', 'source_kind': 'memory',
        'memory_ref': 'mem_event', 'memory_revision': 2,
        'item_id': 'wrong', 'source_email_id': 'mail-1',
    }], 'action_items': []}
    normalized, _resp, _data = oneshot_digest._normalize_and_bind_sources(
        data, [{'name': 'Jack'}], [], {'email': 'p@example.com'}, 'u1',
        MagicMock(), 'model', '', MagicMock(), 'test', True,
        memory_snapshot=snapshot)
    row = normalized['events'][0]
    assert row['_memory_binding_error'] == 'memory_identity_mismatch'
    assert row['title'] == 'Readable'
    assert 'source_email_id' not in row
    assert 'gmail_id' not in row


def test_arbitrary_memory_ref_without_snapshot_cannot_bypass_email_binding(
        monkeypatch):
    import oneshot_digest

    calls = []

    def fail_retry(*args, **kwargs):
        calls.append(True)
        raise RuntimeError('provider must not repair an untrusted claim')

    monkeypatch.setattr(oneshot_digest, '_messages_create', fail_retry)
    data = {'summary': '', 'events': [{
        'title': 'Untrusted', 'source_kind': 'email',
        'memory_ref': 'arbitrary', 'source_ref': 'missing',
        'source_evidence': {'identity': 'not present'},
    }], 'action_items': []}

    normalized, _resp, _data = oneshot_digest._normalize_and_bind_sources(
        data, [], [], {'email': 'p@example.com'}, 'u1', MagicMock(),
        'model', '', MagicMock(), 'test', True)

    assert calls == [True]
    assert normalized['events'][0]['source_kind'] == 'email'


def test_writer_boundary_localizes_offset_clock_and_retains_original():
    import oneshot_digest

    snapshot = _snapshot(_fact())
    snapshot['facts'][0]['fields']['start_time'] = '2026-09-15T00:30:00Z'
    snapshot['facts'][0]['date'] = '2026-09-15'
    snapshot['facts'][0]['time'] = '00:30'
    prepared = oneshot_digest._prepare_memory_snapshot(
        snapshot, 'America/New_York')

    assert prepared['facts'][0]['date'] == '2026-09-14'
    assert prepared['facts'][0]['time'] == '20:30'
    assert prepared['facts'][0]['_memory_original']['raw'] == \
        '2026-09-15T00:30:00Z'


def test_writer_boundary_does_not_restore_deliberately_stripped_date():
    import oneshot_digest

    snapshot = _snapshot(_fact())
    fact = snapshot['facts'][0]
    fact['date'] = None
    fact['time'] = None
    fact['date_stripped'] = True
    fact['fields']['date_stripped'] = 1
    fact['fields']['start_time'] = '2026-09-15T00:30:00Z'

    prepared = oneshot_digest._prepare_memory_snapshot(
        snapshot, 'America/New_York')

    assert prepared['facts'][0]['date'] is None
    assert prepared['facts'][0]['time'] is None
    assert '_memory_original' not in prepared['facts'][0]


def test_writer_boundary_does_not_localize_nested_all_day_date():
    import oneshot_digest

    snapshot = _snapshot(_fact())
    fact = snapshot['facts'][0]
    fact['date'] = '2026-09-15'
    fact['time'] = None
    fact['fields']['all_day'] = 1
    fact['fields']['start_time'] = '2026-09-15T00:30:00Z'

    prepared = oneshot_digest._prepare_memory_snapshot(
        snapshot, 'America/New_York')

    assert prepared['facts'][0]['date'] == '2026-09-15'
    assert prepared['facts'][0]['time'] is None
    assert '_memory_original' not in prepared['facts'][0]


def test_memory_pages_keep_bounded_identity_index_for_later_source_chunk(
        monkeypatch):
    import oneshot_digest

    facts = [_fact('mem-%d' % i, title='Trip %d' % i) for i in range(49)]
    snapshot = _snapshot(*facts)
    calls = []

    def fake_chunk(user, children, emails, today, client, model, uid, **kwargs):
        page = kwargs.get('memory_snapshot') or {}
        calls.append((emails, page))
        refs = [f['memory_ref'] for f in page.get('facts') or []]
        return {'summary': '', 'events': [], 'action_items': [],
                '_memory_decisions': {'reviewed_refs': refs, 'mutations': []}}

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', fake_chunk)
    out = oneshot_digest._brief_gathered(
        {'email': 'p@example.com'}, [{'name': 'Jack'}],
        [{'gmail_id': 'mail-1', 'subject': 'Update', 'body': 'update'}],
        '2026-09-14', object(), 'model', 'u1', chunk_size=1,
        memory_snapshot=snapshot, one_brain=True)

    assert len(calls) == 3
    assert [page['manifest']['page_refs'][0] for _emails, page in calls] == [
        'mem-0', 'mem-24', 'mem-48']
    assert any(row['memory_ref'] == 'mem-0'
               for row in calls[1][1]['_memory_index'])
    assert out['_memory_decisions']['reviewed_refs'] == [
        'mem-%d' % i for i in range(49)]


def test_oversized_memory_page_fails_before_provider_call(monkeypatch):
    import oneshot_digest

    fact = _fact()
    fact['fields']['description'] = 'x' * 40000
    snapshot = _snapshot(fact)
    calls = []

    def fake_chunk(*args, **kwargs):
        calls.append(True)
        return {'summary': '', 'events': [], 'action_items': []}

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', fake_chunk)
    with pytest.raises(ValueError, match='memory_snapshot.*capacity'):
        oneshot_digest._brief_gathered(
            {'email': 'p@example.com'}, [], [], '2026-09-14', object(),
            'model', 'u1', memory_snapshot=snapshot, one_brain=True)
    assert calls == []


def test_late_source_chunk_normalizes_update_from_earlier_memory_page(monkeypatch):
    import oneshot_digest

    facts = [_fact('mem-%d' % i, title='Trip %d' % i) for i in range(49)]
    snapshot = _snapshot(*facts)
    snapshot['facts'][0]['source']['source_id'] = 'mail-3'
    snapshot['facts'][0]['source']['stored_receipt'] = {
        'kind': 'event', 'item_id': 'event-1',
        'source_email_id': 'mail-3', 'source_mailbox_user_id': 'mailbox-a',
        'source_ref': 'source-ref', 'source_quote': 'Trip moved to September 21',
        'source_subject': 'Update 3', 'source_sender': '',
        'source_body_digest': 'digest',
    }
    response = MagicMock()
    calls = []

    monkeypatch.setattr(oneshot_digest, '_messages_create',
                        lambda *args, **kwargs: response)

    def fake_extract(*args, **kwargs):
        calls.append(args[2])  # prompt, which includes page metadata
        if len(calls) < 4:
            page_start = (len(calls) - 1) * 24
            data = {'summary': '', 'events': [], 'action_items': [],
                    'memory_decisions': {'reviewed_refs': [
                        'mem-%d' % i for i in range(
                            page_start, min(page_start + 24, 49))],
                        'mutations': []}}
        else:
            data = {'summary': '', 'events': [{
                'title': 'Trip 0', 'date': '2026-09-21', 'time': '09:00',
                'child': 'Jack', 'source_kind': 'memory',
                'memory_ref': 'mem-0', 'memory_revision': 3,
                'item_id': 'event-1', 'source_email_id': 'mail-3',
            }], 'action_items': [], 'memory_decisions': {
                'reviewed_refs': ['mem-0'], 'mutations': []}}
            data['memory_decisions']['mutations'] = [{
                'memory_ref': 'mem-0', 'revision': 3, 'action': 'update',
                'reason': 'later source moves the trip',
                'values': {'date': '2026-09-21'},
                    'source_email_id': 'mail-3',
                    'source_mailbox_user_id': 'mailbox-a',
                    'source_timestamp': '2026-09-15 09:00:00',
                'evidence_quote': 'Trip moved to September 21',
                'field_quotes': {'date': 'Trip moved to September 21'},
            }]
        return data, response

    monkeypatch.setattr(oneshot_digest, '_extract_json_or_nudge', fake_extract)
    out = oneshot_digest._brief_gathered(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], [
        {'gmail_id': 'mail-%d' % i, 'subject': 'Update %d' % i,
             'body': ('Trip moved to September 21' if i == 3 else
                      'update %d' % i),
             'source_timestamp': '2026-09-15 09:00:00'} for i in range(4)],
        '2026-09-14', MagicMock(), 'model', 'u1', chunk_size=1,
        memory_snapshot=snapshot, one_brain=True)

    assert len(calls) == 4
    row = out['events'][0]
    assert row['_memory_ref'] == 'mem-0'
    assert row['_stored_memory_identity'] is True
    assert row['source_email_id'] == 'mail-3'
    assert row['_memory_source_receipt']['source_quote'] == (
        'Trip moved to September 21')
    assert set(out['_memory_decisions']['reviewed_refs']) == {
        'mem-%d' % i for i in range(49)}
    accounting = validate_memory_decisions(
        snapshot, out['_memory_decisions'], [
            {'gmail_id': 'mail-3', 'source_mailbox_user_id': 'mailbox-a',
             'subject': 'Update 3',
             'body': 'Trip moved to September 21',
             'source_timestamp': '2026-09-15 09:00:00'}])
    assert [item['memory_ref'] for item in accounting['accepted']] == ['mem-0']


def test_right_split_retry_keeps_memory_identity_and_partial_accounting(
        monkeypatch):
    import oneshot_digest

    snapshot = _snapshot(_fact())
    calls = []

    def fake_chunk(user, children, emails, today, client, model, uid, **kwargs):
        calls.append((emails, kwargs.get('memory_snapshot')))
        if len(calls) == 1:
            raise json.JSONDecodeError('bad json', 'x', 0)
        reviewed = ['mem_event'] if len(calls) == 2 else []
        return {'summary': '', 'events': [], 'action_items': [],
                '_memory_decisions': {'reviewed_refs': reviewed,
                                      'mutations': []}}

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', fake_chunk)
    out = oneshot_digest._brief_gathered(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], [
            {'gmail_id': 'mail-1', 'subject': 'First', 'body': 'first'},
            {'gmail_id': 'mail-2', 'subject': 'Second', 'body': 'second'}],
        '2026-09-14', object(), 'model', 'u1', chunk_size=2,
        memory_snapshot=snapshot, one_brain=True)

    assert len(calls) == 3
    assert all(page and page['manifest']['page_index'] == 0
               for _emails, page in calls)
    assert out['_memory_decisions']['reviewed_refs'] == ['mem_event']


def test_reviewed_refs_are_compact_and_unknown_or_cross_owner_refs_unaccounted():
    snapshot = _snapshot(_fact('mem-event'))

    result = validate_memory_decisions(
        snapshot, [], current_sources=[], reviewed_refs=['mem-event', 'mem-nope'])

    assert result['reviewed_refs'] == ['mem-event']
    assert result['rejected'][0]['reason'] == 'unknown_memory_ref'
    assert result['unaccounted'] == []


def test_opt_in_prompt_contains_typed_memory_without_duplicate_memory_prose():
    import oneshot_digest

    snapshot = _snapshot(_fact())
    db = MagicMock()
    db.get_dismissed_titles.return_value = []
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = []
    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], [], '2026-09-14',
        remember_block='MEMORY:\nSHARED STATE (duplicate)\nOPEN TO-DOS (duplicate)',
        memory_snapshot=snapshot,
    )

    assert 'TYPED MEMORY' in prompt
    assert 'mem_event' in prompt
    assert 'SHARED STATE (duplicate)' not in prompt
    assert 'OPEN TO-DOS (duplicate)' not in prompt
    assert 'PREFERENCES (duplicate)' not in prompt


@pytest.mark.parametrize('controls_v2', [False, True])
def test_private_memory_prompt_exposes_exact_current_source_registry(
        monkeypatch, controls_v2):
    import digest_controls_config
    import oneshot_digest

    monkeypatch.setattr(digest_controls_config, 'enabled',
                        lambda: controls_v2)
    source = {
        'gmail_id': 'captured-mail-1',
        'source_mailbox_user_id': 'captured-mailbox',
        'source_timestamp': '2026-09-15T13:45:00+00:00',
        'sender': 'school@example.com', 'subject': 'Pickup policy',
        'date': 'Mon, 15 Sep 2026 13:45:00 +0000',
        'body': 'Pickup policy: call Maya.',
    }
    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], [source],
        '2026-09-15', memory_snapshot=_snapshot(owner='u1'),
        one_brain_override=False)

    assert 'PRIVATE CURRENT SOURCE REGISTRY' in prompt
    assert 'source_email_id=captured-mail-1' in prompt
    assert 'source_mailbox_user_id=captured-mailbox' in prompt
    assert 'source_timestamp=2026-09-15 13:45:00+00:00' in prompt
    if controls_v2:
        assert 'source_email_id and item_id are empty' in prompt


def test_private_source_registry_and_validator_share_clock_precedence():
    import oneshot_digest
    from briefing_memory import validate_new_context_proposals

    source = {
        'gmail_id': 'captured-mail-date',
        'source_mailbox_user_id': 'captured-mailbox',
        'date': '2026-09-12 09:00:00',
        'received_at': '2026-09-13 09:00:00',
        'subject': 'Pickup policy', 'body': 'Pickup policy: call Maya.',
    }
    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], [source],
        '2026-09-15', memory_snapshot=_snapshot(owner='u1'),
        one_brain_override=False)
    assert 'source_timestamp=2026-09-12 09:00:00' in prompt
    assert 'source_timestamp=2026-09-13 09:00:00' not in prompt
    proposal = {
        'response_ref': 'ctx-date-clock', 'reason': 'remember pickup',
        'fields': {'instructions': 'Call Maya'},
        'source_email_id': 'captured-mail-date',
        'source_mailbox_user_id': 'captured-mailbox',
        'source_timestamp': '2026-09-12 09:00:00',
        'evidence_quote': 'Pickup policy: call Maya',
        'field_quotes': {'instructions': 'Pickup policy: call Maya'},
    }
    result = validate_new_context_proposals(
        _snapshot(owner='u1'), [proposal], [source],
        {'ctx-date-clock': {'context_id': 'ctx-date-clock',
                            'decision_key': 'key-date-clock'}},
        build_id='build-date-clock', acceptance_time='2026-09-15 10:00:00')
    assert result['validated'][0]['source_timestamp'] == '2026-09-12 09:00:00'


def test_source_only_proposal_accounting_never_emits_mapped_application_input():
    from briefing_memory import validate_new_context_proposals

    source = _context_source()
    good = {
        'response_ref': 'ctx-pending', 'reason': 'remember pickup',
        'fields': {'instructions': 'Call Maya'},
        'source_email_id': source['gmail_id'],
        'source_mailbox_user_id': source['source_mailbox_user_id'],
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': source['body'],
        'field_quotes': {'instructions': source['body']},
    }
    mapped = {'ctx-pending': {'context_id': 'server-id',
                              'decision_key': 'decision-1'}}
    result = validate_new_context_proposals(
        _snapshot(owner='u1'), [good], [source], mapped,
        require_application_binding=False)
    assert result['validated'] == []
    assert result['accepted'] == []
    assert result['pending'][0]['reason'] == 'pending_frozen_binding'
    assert 'acceptance_time' not in result
    assert 'build_id' not in result

    bad = dict(good, evidence_quote='not in source',
               field_quotes={'instructions': 'not in source'})
    bad_result = validate_new_context_proposals(
        _snapshot(owner='u1'), [bad], [source], mapped,
        require_application_binding=False)
    assert bad_result['pending'] == []
    assert bad_result['rejected'][0]['reason'] == 'source_quote_not_found'


def test_source_only_duplicate_proposals_do_not_leave_pending_first_input():
    from briefing_memory import validate_new_context_proposals

    source = _context_source()
    base = {
        'response_ref': 'ctx-conflict', 'reason': 'remember pickup',
        'fields': {'instructions': 'Call Maya'},
        'source_email_id': source['gmail_id'],
        'source_mailbox_user_id': source['source_mailbox_user_id'],
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': source['body'],
        'field_quotes': {'instructions': source['body']},
    }
    result = validate_new_context_proposals(
        _snapshot(owner='u1'), [base, dict(base, fields={
            'instructions': 'Call Jordan'})], [source],
        {'ctx-conflict': {'context_id': 'server-id',
                          'decision_key': 'decision-1'}},
        require_application_binding=False)
    assert result['validated'] == []
    assert result['accepted'] == []
    assert result['pending'] == []
    assert result['conflicts'][0]['reason'] == (
        'conflicting_duplicate_response_ref')


@pytest.mark.parametrize('controls_v2', [False, True])
def test_actual_daily_writer_response_copies_captured_private_source_contract(
        monkeypatch, controls_v2):
    import digest_controls_config
    import oneshot_digest

    monkeypatch.setattr(digest_controls_config, 'enabled',
                        lambda: controls_v2)
    source = {
        'gmail_id': 'captured-daily-mail',
        'source_email_id': 'conflicting-alias-must-not-win',
        'source_mailbox_user_id': 'captured-daily-mailbox',
        'date': '2026-09-12 09:00:00',
        'received_at': '2026-09-13 09:00:00',
        'sender': 'school@example.com', 'subject': 'Pickup policy',
        'body': 'Pickup policy: call Maya.',
    }
    snapshot = _snapshot(owner='u1')
    prompts = []

    class Response:
        def __init__(self, text):
            self.content = [type('Block', (), {'text': text})()]

    def create(**kwargs):
        prompt = kwargs['messages'][0]['content']
        prompts.append(prompt)
        import re
        match = re.search(
            r'source_email_id=([^;]+); source_mailbox_user_id=([^;]+); '
            r'source_timestamp=([^\n]+)', prompt)
        assert match, prompt
        source_id, mailbox, clock = [item.strip() for item in match.groups()]
        response = {
            'summary': 'Pickup policy', 'events': [], 'action_items': [],
            'new_context_proposals': [{
                'response_ref': 'captured-ref',
                'reason': 'remember the current pickup instruction',
                'fields': {'instructions': 'Call Maya'},
                'source_email_id': source_id,
                'source_mailbox_user_id': mailbox,
                'source_timestamp': clock,
                'evidence_quote': 'Pickup policy: call Maya',
                'field_quotes': {'instructions': 'Pickup policy: call Maya'},
            }],
        }
        return Response(json.dumps(response))

    client = MagicMock()
    client.messages.create.side_effect = create
    parsed, _resp, data, used_lean = oneshot_digest._brief_daily(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], [source],
        '2026-09-15', client, 'model', 'u1', '', 'writer.daily',
        one_brain=True, memory_snapshot=snapshot)
    assert used_lean is False
    assert len(prompts) == 1
    assert 'source_email_id=captured-daily-mail' in prompts[0]
    assert 'conflicting-alias-must-not-win' not in prompts[0]
    proposal = parsed['_memory_new_context_proposals'][0]
    assert proposal['source_email_id'] == 'captured-daily-mail'
    assert proposal['source_mailbox_user_id'] == 'captured-daily-mailbox'
    assert proposal['source_timestamp'] == '2026-09-12 09:00:00'
    assert 'context_id' not in data['new_context_proposals'][0]
    assert 'owner_id' not in data['new_context_proposals'][0]


def test_private_memory_schema_includes_source_clock_for_mutations():
    import oneshot_digest

    block = oneshot_digest._typed_memory_block(_snapshot(owner='u1'))
    mutation_schema = block.split('"mutations":', 1)[1]
    assert '"source_timestamp": str' in mutation_schema


def test_private_memory_prompt_sends_duplicate_proof_once_without_changing_snapshot():
    import oneshot_digest

    fact = _fact()
    fact['evidence_records'] = [{'quote': 'School trip at nine'}]
    fact['source']['evidence_records'] = list(fact['evidence_records'])
    fact['fields']['provenance_json'] = '{"source":"mail-1"}'
    fact['state'] = {'provenance_json': fact['fields']['provenance_json']}
    snapshot = _snapshot(fact)

    block = oneshot_digest._typed_memory_block(snapshot)

    assert block.count('School trip at nine') == 1
    assert block.count('\\"source\\":\\"mail-1\\"') == 1
    assert fact['source']['evidence_records'] == fact['evidence_records']
    assert fact['state']['provenance_json'] == fact['fields']['provenance_json']

    fact['source']['evidence_records'] = [{'quote': 'Separate source proof'}]
    fact['state']['provenance_json'] = '{"source":"separate"}'
    block = oneshot_digest._typed_memory_block(snapshot)
    assert 'Separate source proof' in block
    assert 'separate' in block


def test_private_memory_schema_embeds_memory_contract_in_root_json_shape():
    import oneshot_digest

    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], [], '2026-09-14',
        memory_snapshot=_snapshot(owner='u1'), one_brain_override=True)
    shape = prompt.split('Return STRICT JSON, nothing else, exactly this shape:', 1)[1]
    shape = shape.split('Rules:', 1)[0]

    assert '"memory_decisions"' in shape
    assert '"new_context_proposals"' in shape
    assert '"context_display_requests"' in shape


def test_private_memory_prompt_accounts_for_every_current_source_without_flags():
    import oneshot_digest

    source = {
        'gmail_id': 'captured-mail-1',
        'source_mailbox_user_id': 'captured-mailbox',
        'source_timestamp': '2026-09-15T13:45:00+00:00',
        'sender': 'school@example.com', 'subject': 'Pickup policy',
        'date': 'Mon, 15 Sep 2026 13:45:00 +0000',
        'body': 'Ronnie picks up Jack on Mondays.',
    }
    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], [source],
        '2026-09-15', memory_snapshot=_snapshot(owner='u1'),
        one_brain_override=True)
    normalized = ' '.join(prompt.split())
    assert 'Every EMAIL above must receive your explicit memory decision' in normalized
    assert "retain every useful household or kids' coordination fact" in normalized
    assert "ignored_email_nums only when it has no useful household or kids' coordination context" in normalized
    assert 'standing instructions' in prompt.lower()


def test_private_memory_prompt_checks_same_day_events_and_carries_full_details():
    import oneshot_digest

    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], [], '2026-09-15',
        memory_snapshot=_snapshot(owner='u1'), one_brain_override=True)
    normalized = ' '.join(prompt.split())

    assert 'Check each current EMAIL for every distinct event dated today' in normalized
    assert 'a context proposal does not replace a same-day event row' in normalized
    assert 'carry its full verified time, location, child, description' in normalized
    assert 'never repeat source-day words such as today or tomorrow' in normalized


def test_private_memory_source_accounting_rejects_unaccounted_current_source():
    import oneshot_digest

    source = _source(gmail_id='unreviewed-mail')
    parsed = {'events': [], 'action_items': [],
              '_memory_new_context_proposals': [],
              '_ignored_email_nums': []}

    accounting = oneshot_digest._validate_memory_source_accounting(
        parsed, [source])

    assert accounting['incomplete'] is True
    assert accounting['missing'][0]['source_email_id'] == 'unreviewed-mail'


def test_private_memory_source_accounting_accepts_explicit_ignored_source():
    import oneshot_digest

    source = _source(gmail_id='irrelevant-mail')
    parsed = {'events': [], 'action_items': [],
              '_memory_new_context_proposals': [],
              '_ignored_email_nums': [1]}

    accounting = oneshot_digest._validate_memory_source_accounting(
        parsed, [source])

    assert accounting == {
        'incomplete': False, 'missing': [], 'accounted': [1],
        'ignored_email_nums': [1],
    }


def test_private_memory_source_accounting_accepts_server_derived_source_ignore_id():
    import oneshot_digest

    sources = [_source(gmail_id='ignored-mail')]
    accounting = oneshot_digest._validate_memory_source_accounting(
        {'events': [], 'action_items': [],
         '_ignored_source_ids': ['ignored-mail']}, sources)

    assert accounting == {
        'incomplete': False, 'missing': [], 'accounted': [1],
        'ignored_email_nums': [1],
    }


def test_private_memory_source_accounting_does_not_credit_ambiguous_ignore_id():
    import oneshot_digest

    sources = [
        _source(gmail_id="duplicate-mail", mailbox="mailbox-a"),
        _source(gmail_id="duplicate-mail", mailbox="mailbox-b"),
    ]
    accounting = oneshot_digest._validate_memory_source_accounting(
        {"events": [], "action_items": [],
         "_ignored_source_ids": ["duplicate-mail"]}, sources)

    assert accounting["incomplete"] is True
    assert accounting["accounted"] == []
    assert [item["email_num"] for item in accounting["missing"]] == [1, 2]


def test_private_memory_source_accounting_credits_verified_context_display():
    import oneshot_digest

    source = _source(gmail_id="pickup-mail")
    snapshot = {
        "facts": [{
            "kind": "context", "memory_ref": "mem-pickup",
            "item_id": "ctx-pickup", "revision": 0, "status": "active",
            "parent_decision": [],
            "source": {
                "source_id": "pickup-mail",
                "source_mailbox_user_id": "mailbox-a",
            },
        }],
    }
    parsed = {
        "events": [], "action_items": [],
        "_memory_context_display_requests": [{
            "memory_ref": "mem-pickup", "revision": 0,
            "section": "Today", "title": "Pickup plan",
        }],
    }

    accounting = oneshot_digest._validate_memory_source_accounting(
        parsed, [source], snapshot=snapshot)

    assert accounting == {
        "incomplete": False, "missing": [], "accounted": [1],
        "ignored_email_nums": [],
    }


@pytest.mark.parametrize("request_patch, fact_patch", [
    ({"revision": 1}, {}),
    ({}, {"status": "hidden"}),
    ({"fields": {"forged": "word"}}, {}),
    ({"item_id": "ctx-other"}, {}),
    ({}, {"owner_id": "other-owner"}),
])
def test_private_memory_source_accounting_rejects_invalid_context_display(
        request_patch, fact_patch):
    import oneshot_digest

    source = _source(gmail_id="pickup-mail")
    fact = {
        "kind": "context", "memory_ref": "mem-pickup",
        "item_id": "ctx-pickup", "revision": 0, "status": "active",
        "parent_decision": [], "source": {
            "source_id": "pickup-mail",
            "source_mailbox_user_id": "mailbox-a",
        },
    }
    fact.update(fact_patch)
    request = {
        "memory_ref": "mem-pickup", "revision": 0,
        "section": "Today", "title": "Pickup plan",
    }
    request.update(request_patch)
    accounting = oneshot_digest._validate_memory_source_accounting(
        {"events": [], "action_items": [],
         "_memory_context_display_requests": [request]},
        [source], snapshot={"facts": [fact]})

    assert accounting["incomplete"] is True
    assert accounting["missing"][0]["source_email_id"] == "pickup-mail"


def test_split_retry_maps_local_source_ignore_numbers_to_server_source_ids(
        monkeypatch):
    import oneshot_digest

    monkeypatch.setenv('ONESHOT_BRIEF_CHUNK_WORKERS', '1')
    sources = [_source(gmail_id=f'source-{index}') for index in range(1, 5)]

    def fake_chunk(_user, _children, emails, *_args, **_kwargs):
        if len(emails) == 4:
            raise json.JSONDecodeError('split this response', 'writer', 0)
        return {
            'summary': '', 'events': [], 'action_items': [],
            '_ignored_source_email_nums': [1],
        }

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', fake_chunk)
    result = oneshot_digest._brief_gathered(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], sources,
        '2026-09-15', object(), 'model', 'u1', caller='writer.split',
        one_brain=True, chunk_size=4, require_all=True)

    assert result['_ignored_source_ids'] == ['source-1', 'source-3']
    assert '_ignored_source_email_nums' not in result


def test_private_memory_source_accounting_rechecks_all_prompt_chunks(
        monkeypatch):
    import oneshot_digest

    sources = [
        _source(gmail_id='chunk-one'),
        _source(gmail_id='chunk-two'),
    ]
    snapshot = _snapshot(owner='u1')

    def fake_chunk(_user, _children, emails, *_args, **_kwargs):
        source = emails[0]
        if source['gmail_id'] == 'chunk-one':
            return {'summary': '', 'events': [{
                'title': 'Soccer', 'date': '2026-09-15',
                '_source_binding_ref': 'server-bound-chunk-one',
                'source_email_id': 'chunk-one',
                'source_mailbox_user_id': 'mailbox-a',
            }], 'action_items': []}
        return {'summary': '', 'events': [], 'action_items': [],
                '_ignored_email_nums': [1]}

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', fake_chunk)
    result = oneshot_digest._brief_gathered(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], sources,
        '2026-09-15', object(), 'model', 'u1', caller='writer.split',
        one_brain=True, chunk_size=1, require_all=True,
        memory_snapshot=snapshot)

    assert result['_memory_source_accounting'] == {
        'incomplete': False, 'missing': [], 'accounted': [1, 2],
        'ignored_email_nums': [2],
    }


def test_split_retry_remaps_local_ignored_numbers_to_global_sources(
        monkeypatch):
    import oneshot_digest

    monkeypatch.setenv('ONESHOT_BRIEF_CHUNK_WORKERS', '1')
    sources = [
        _source(gmail_id=f'split-source-{index}')
        for index in range(1, 5)
    ]
    calls = []

    def fake_chunk(_user, _children, emails, *_args, **_kwargs):
        calls.append([item['gmail_id'] for item in emails])
        if len(emails) == 4:
            raise json.JSONDecodeError('split this response', 'writer', 0)
        # Each retry half returns local source numbers. The first half ignores
        # its second source and the second half ignores its first source.
        return {
            'summary': '', 'events': [], 'action_items': [],
            '_ignored_email_nums': [2 if emails[0]['gmail_id'] ==
                                    'split-source-1' else 1],
        }

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', fake_chunk)
    result = oneshot_digest._brief_gathered(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], sources,
        '2026-09-15', object(), 'model', 'u1', caller='writer.split',
        one_brain=True, chunk_size=4, require_all=True)

    assert calls == [
        ['split-source-1', 'split-source-2', 'split-source-3',
         'split-source-4'],
        ['split-source-1', 'split-source-2'],
        ['split-source-3', 'split-source-4'],
    ]
    assert result['_ignored_email_nums'] == [2, 3]
    assert result['_ignored_email_ids'] == [
        'split-source-2', 'split-source-3']


def test_split_retry_union_preserves_same_local_ref_in_distinct_server_scopes(
        monkeypatch):
    import oneshot_digest

    monkeypatch.setenv('ONESHOT_BRIEF_CHUNK_WORKERS', '1')
    source_rows = [{
        'gmail_id': f'split-mail-{index}',
        'source_mailbox_user_id': 'split-mailbox',
        'source_timestamp': f'2026-09-{12 + index} 09:00:00',
        'subject': f'Pickup policy {index}',
        'body': f'Pickup policy: call Maya {index}.',
    } for index in range(4)]
    snapshot = _snapshot(owner='u1')
    calls = []

    def fake_chunk(_user, _children, emails, *_args, **kwargs):
        if len(emails) == 4:
            raise json.JSONDecodeError('split this response', 'writer', 0)
        scope = oneshot_digest._memory_response_scope(
            emails, kwargs.get('memory_snapshot'), 'writer.split')
        source = emails[0]
        raw = {
            'summary': '', 'events': [], 'action_items': [],
            'new_context_proposals': [{
                'response_ref': 'ctx1', 'reason': 'remember pickup',
                'fields': {'instructions': 'Call Maya'},
                'source_email_id': source['gmail_id'],
                'source_mailbox_user_id': source['source_mailbox_user_id'],
                'source_timestamp': source['source_timestamp'],
                'evidence_quote': source['body'],
                'field_quotes': {'instructions': source['body']},
            }],
        }
        parsed = oneshot_digest._normalize_parsed(
            raw, [{'name': 'Jack'}], one_brain=True)
        parsed = oneshot_digest._stamp_memory_response_scope(
            parsed, emails, kwargs.get('memory_snapshot'), 'writer.split')
        calls.append((scope, [row['gmail_id'] for row in emails]))
        return parsed

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', fake_chunk)
    result = oneshot_digest._brief_gathered(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], source_rows,
        '2026-09-15', object(), 'model', 'u1', caller='writer.split',
        one_brain=True, chunk_size=4, require_all=True,
        memory_snapshot=snapshot)
    proposals = result['_memory_new_context_proposals']
    assert [item['response_ref'] for item in proposals] == ['ctx1', 'ctx1']
    assert len({item['_memory_response_scope'] for item in proposals}) == 2
    assert [item[1] for item in calls] == [
        ['split-mail-0', 'split-mail-1'],
        ['split-mail-2', 'split-mail-3'],
    ]


def test_actual_chunk_writer_split_derives_proposal_source_from_prompt(
        monkeypatch):
    import oneshot_digest

    monkeypatch.setenv('ONESHOT_BRIEF_CHUNK_WORKERS', '1')
    source_rows = [{
        'gmail_id': f'actual-split-mail-{index}',
        'source_mailbox_user_id': 'actual-split-mailbox',
        'source_timestamp': f'2026-09-{12 + index} 09:00:00',
        'subject': f'Pickup policy {index}',
        'body': f'Pickup policy: call Maya {index}.',
    } for index in range(4)]
    calls = []

    class Response:
        def __init__(self, text):
            self.content = [type('Block', (), {'text': text})()]

    def create(**kwargs):
        prompt = kwargs['messages'][0]['content']
        calls.append(prompt)
        if len(calls) == 1:
            raise json.JSONDecodeError('split this response', 'writer', 0)
        import re
        match = re.search(
            r'source_email_id=([^;]+); source_mailbox_user_id=([^;]+); '
            r'source_timestamp=([^\n]+)', prompt)
        assert match, prompt
        source_id, mailbox, clock = [item.strip() for item in match.groups()]
        body_match = re.search(r'Body:\n(Pickup policy: call Maya \d+\.)', prompt)
        assert body_match, prompt
        quote = body_match.group(1)
        return Response(json.dumps({
            'summary': '', 'events': [], 'action_items': [],
            'new_context_proposals': [{
                'response_ref': 'ctx1', 'reason': 'remember pickup',
                'fields': {'instructions': 'Call Maya'},
                'source_email_id': source_id,
                'source_mailbox_user_id': mailbox,
                'source_timestamp': clock,
                'evidence_quote': quote,
                'field_quotes': {'instructions': quote},
            }],
        }))

    client = MagicMock()
    client.messages.create.side_effect = create
    result = oneshot_digest._brief_gathered(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], source_rows,
        '2026-09-15', client, 'model', 'u1', caller='writer.actual-split',
        one_brain=True, chunk_size=4, require_all=True,
        memory_snapshot=_snapshot(owner='u1'))
    proposals = result['_memory_new_context_proposals']
    assert len(calls) == 3
    assert [item['response_ref'] for item in proposals] == ['ctx1', 'ctx1']
    assert len({item['_memory_response_scope'] for item in proposals}) == 2
    assert {item['source_email_id'] for item in proposals} == {
        'actual-split-mail-0', 'actual-split-mail-2'}


def test_schema_shaped_memory_update_is_admitted_with_only_documented_fields():
    import oneshot_digest

    source = _source()
    response = {
        'summary': 'School trip', 'events': [], 'action_items': [],
        'memory_decisions': {
            'reviewed_refs': [],
            'mutations': [{
                'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
                'reason': 'the current email confirms the title',
                'values': {'title': 'School trip'},
                'source_email_id': source['gmail_id'],
                'source_mailbox_user_id': source['source_mailbox_user_id'],
                'source_timestamp': source['source_timestamp'],
                'evidence_quote': 'School trip at nine',
                'field_quotes': {'title': 'School trip at nine'},
            }],
        },
    }
    parsed = oneshot_digest._normalize_parsed(
        response, [{'name': 'Jack'}], one_brain=True)
    parsed = oneshot_digest._validate_memory_accounting(
        parsed, _snapshot(_fact()), [source])
    assert [item['memory_ref'] for item in
            parsed['_memory_accounting']['accepted']] == ['mem_event']


def test_default_prompt_and_checkpoint_do_not_gain_memory_transport():
    import oneshot_digest

    prompt = oneshot_digest.build_oneshot_prompt(
        {'email': 'p@example.com'}, [], [], '2026-09-14',
        remember_block='REMEMBER\n')
    assert 'REMEMBER\nEMAILS (' in prompt
    inputs = oneshot_digest._writer_checkpoint_inputs(
        {'id': 'u1'}, [], [], '2026-09-14', 'model', 'REMEMBER', True,
        extra={'caller': 'test', 'kind': 'daily'})
    assert 'memory' not in inputs['extra']


def test_runner_rejects_missing_owner_or_wrong_snapshot_day_before_model(
        temp_db):
    import oneshot_digest

    uid = temp_db.create_user('memory-guard@example.com', 'google-memory-guard', 'Pat')
    client = MagicMock()
    for snapshot in (_snapshot(_fact(), owner=''),
                     dict(_snapshot(_fact(), owner=uid), as_of='2026-09-13')):
        result = oneshot_digest.run_oneshot_digest(
            temp_db, uid, emails=[], persist=False, client=client,
            model='model', as_of='2026-09-14', check=False,
            memory_snapshot=snapshot)
        assert result['error'] in {'memory_snapshot owner required',
                                   'memory_snapshot day mismatch'}
    assert client.messages.create.call_count == 0


def test_empty_email_opt_in_run_uses_same_writer_and_preserves_memory_refs(
        temp_db, monkeypatch):
    import oneshot_digest

    uid = temp_db.create_user('memory-writer@example.com', 'google-memory', 'Pat')
    temp_db.add_child(uid, 'Jack')
    snapshot = _snapshot(_fact('mem_event'), owner=uid)
    monkeypatch.setattr(oneshot_digest, '_one_brain_enabled_for_run',
                        lambda *args, **kwargs: True)
    response = MagicMock()
    response.content = [MagicMock(text=json.dumps({
        'summary': 'School trip', 'events': [{
            'memory_ref': 'mem_event', 'item_id': 'event-1',
            'memory_revision': 3,
            'title': 'School trip', 'date': '2026-09-20', 'time': '9:00 AM',
            'child': 'Jack', 'source_kind': 'memory',
            'source_email_id': 'mail-1', 'source_quote': '',
        }], 'action_items': [], 'memory_decisions': {
            'reviewed_refs': ['mem_event'], 'mutations': []},
    }))]
    client = MagicMock()
    client.messages.create.return_value = response

    result = oneshot_digest.run_oneshot_digest(
        temp_db, uid, emails=[], persist=False, client=client,
        model='claude-sonnet-4-6', as_of='2026-09-14', check=False,
        memory_snapshot=snapshot)

    assert not result.get('error'), result
    assert result['_memory_accounting']['unaccounted'] == []
    assert result['events'][0]['_state_item_id'] == 'event-1'
    assert result['events'][0]['_memory_ref'] == 'mem_event'


def test_opt_in_snapshot_cannot_persist_through_legacy_paths(temp_db):
    import oneshot_digest

    uid = temp_db.create_user('memory-persist@example.com', 'google-memory-persist', 'Pat')
    with pytest.raises(ValueError, match='memory_snapshot.*persist'):
        oneshot_digest.run_oneshot_digest(
            temp_db, uid, emails=[], persist=True, memory_snapshot=_snapshot(_fact()))


def _context_fact(ref='mem-context', *, context_id='ctx-1', revision=2,
                  status='active', mailbox='mailbox-a'):
    return {
        'memory_ref': ref, 'kind': 'context', 'item_id': context_id,
        'revision': revision, 'title': 'Pickup policy', 'child': 'Jack',
        'date': None, 'time': None, 'status': status,
        'fields': {'context_type': 'pickup', 'instructions': 'Call Maya'},
        'source': {'source_id': 'mail-old', 'source_timestamp':
                   '2026-09-10 09:00:00',
                   'source_mailbox_user_id': mailbox},
        'owner_id': 'u1',
    }


def _context_source(mailbox='mailbox-a', body='Pickup policy: call Maya'):
    return {'gmail_id': 'mail-new', 'source_mailbox_user_id': mailbox,
            'subject': 'Pickup policy', 'body': body,
            'source_timestamp': '2026-09-12 09:00:00'}


def test_empty_explicit_snapshot_admits_new_context_contract_but_default_is_unchanged():
    import oneshot_digest

    empty = oneshot_digest._typed_memory_block({
        'owner_id': 'u1', 'facts': [], 'manifest': {'supplied_refs': []}})
    assert 'EMPTY SNAPSHOT' in empty
    assert 'new_context_proposals' in empty
    assert 'pickup policy' in empty.lower()
    assert oneshot_digest._typed_memory_block(None) == ''


def test_empty_snapshot_is_carried_as_one_writer_page():
    import oneshot_digest

    pages = oneshot_digest._memory_pages({
        'owner_id': 'u1', 'as_of': '2026-09-14', 'facts': [],
        'manifest': {'supplied_refs': []}})
    assert len(pages) == 1
    assert pages[0]['facts'] == []
    assert pages[0]['manifest']['page_index'] == 0


def test_huge_empty_snapshot_metadata_still_fails_closed_before_writer(
        monkeypatch):
    import oneshot_digest

    called = []
    monkeypatch.setattr(oneshot_digest, '_brief_chunk',
                        lambda *args, **kwargs: called.append(True))
    snapshot = {
        'owner_id': 'u1', 'as_of': '2026-09-14', 'facts': [],
        'manifest': {'supplied_refs': [], 'opaque_metadata': 'x' * 40000},
    }
    with pytest.raises(ValueError, match='memory_snapshot.*capacity'):
        oneshot_digest._brief_gathered(
            {'email': 'p@example.com'}, [], [], '2026-09-14', object(),
            'model', 'u1', memory_snapshot=snapshot, one_brain=True)
    assert called == []


def test_memory_pages_adapt_to_serialized_budget_and_keep_full_identity_index():
    import oneshot_digest

    facts = []
    for index in range(22):
        fact = _fact('mem-large-%d' % index, title='Fact %d' % index)
        fact['fields']['description'] = 'fact-%d ' % index + ('x' * 2200)
        facts.append(fact)
    snapshot = _snapshot(*facts)
    refs = [fact['memory_ref'] for fact in facts]

    pages = oneshot_digest._memory_pages(snapshot)

    assert len(pages) > 1
    page_refs = [ref for page in pages for ref in page['manifest']['page_refs']]
    assert page_refs == refs
    assert len(page_refs) == len(set(page_refs))
    for page in pages:
        serialized = json.dumps(page, sort_keys=True, default=str,
                                separators=(',', ':'))
        assert len(serialized) <= 32768
        assert page['_memory_capacity']['status'] == 'complete'
        assert page['_memory_index_capacity']['status'] == 'complete'
        assert [row['memory_ref'] for row in page['_memory_index']] == refs


def test_memory_pages_fail_closed_when_identity_index_exceeds_capacity():
    import oneshot_digest

    facts = [_fact("oversized-index-%d" % index,
                   title="x" * 17000) for index in range(2)]

    pages = oneshot_digest._memory_pages(_snapshot(*facts), page_size=1)

    assert pages
    assert all(page.get("_memory_capacity_error") is True for page in pages)
    assert all(page["_memory_index_capacity"]["status"] == "exceeded"
               for page in pages)


def test_brief_gathered_accepts_adaptive_memory_pages_without_source_emails(
        monkeypatch):
    import oneshot_digest

    facts = []
    for index in range(22):
        fact = _fact('mem-large-%d' % index, title='Fact %d' % index)
        fact['fields']['description'] = 'fact-%d ' % index + ('x' * 2200)
        facts.append(fact)
    snapshot = _snapshot(*facts)
    seen_pages = []

    def fake_chunk(user, children, emails, today, client, model, uid, **kwargs):
        page = kwargs['memory_snapshot']
        seen_pages.append(page)
        refs = [fact['memory_ref'] for fact in page.get('facts') or []]
        return {
            'summary': '', 'events': [], 'action_items': [],
            '_memory_decisions': {'reviewed_refs': refs, 'mutations': []},
        }

    monkeypatch.setattr(oneshot_digest, '_brief_chunk', fake_chunk)
    result = oneshot_digest._brief_gathered(
        {'email': 'p@example.com'}, [], [], '2026-09-14', object(),
        'model', 'u1', one_brain=True, memory_snapshot=snapshot)

    assert len(seen_pages) > 1
    assert all(not page.get('_memory_capacity_error') for page in seen_pages)
    assert result['_memory_accounting']['unaccounted'] == []
    assert result['_memory_decisions']['reviewed_refs'] == [
        fact['memory_ref'] for fact in facts]


def test_new_context_proposal_requires_frozen_server_binding_and_exact_source():
    from briefing_memory import validate_new_context_proposals

    snapshot = _snapshot(owner='u1')
    proposal = {
        '_memory_response_scope': 'scope-a', 'response_ref': 'ctx1',
        'reason': 'remember the pickup instruction',
        'fields': {'context_type': 'pickup', 'instructions': 'Call Maya'},
        'source_email_id': 'mail-new',
        'source_mailbox_user_id': 'mailbox-a',
        'source_timestamp': '2026-09-12 09:00:00',
        'evidence_quote': 'Pickup policy: call Maya',
        'field_quotes': {'instructions': 'Pickup policy: call Maya'},
    }
    kwargs = {'build_id': 'build-1', 'acceptance_time': '2026-09-14 08:00:00'}
    no_mapping = validate_new_context_proposals(
        snapshot, [proposal], [_context_source()], None, **kwargs)
    assert no_mapping['validated'] == []
    assert no_mapping['rejected'][0]['reason'] == 'frozen_mapping_required'

    mapped = validate_new_context_proposals(
        snapshot, [proposal], [_context_source()],
        {'scope-a': {'ctx1': {'context_id': 'ctx-server',
                              'decision_key': 'proposal-1'}}}, **kwargs)
    assert mapped['incomplete'] is False
    assert mapped['validated'][0]['context_id'] == 'ctx-server'
    assert mapped['validated'][0]['fields'] == {
        'context_type': 'pickup', 'instructions': 'Call Maya'}
    assert 'owner_id' not in mapped['validated'][0]


def test_new_context_can_use_exact_field_quote_when_summary_quote_is_inexact():
    from briefing_memory import validate_new_context_proposals

    source = _context_source(body='Pickup policy: call Maya at the side door')
    proposal = {
        '_memory_response_scope': 'scope-a', 'response_ref': 'ctx1',
        'reason': 'remember the pickup instruction',
        'fields': {'instructions': 'Call Maya at the side door'},
        'source_email_id': source['gmail_id'],
        'source_mailbox_user_id': source['source_mailbox_user_id'],
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': 'Pickup policy says call Maya at the side door',
        'field_quotes': {
            'instructions': 'call Maya at the side door',
        },
    }
    result = validate_new_context_proposals(
        _snapshot(owner='u1'), [proposal], [source],
        {'scope-a': {'ctx1': {'context_id': 'ctx-server',
                              'decision_key': 'proposal-1'}}},
        build_id='build-1', acceptance_time='2026-09-14 08:00:00')

    assert result['rejected'] == []
    assert result['validated'][0]['evidence_quote'] == (
        'call Maya at the side door')


def test_new_context_rejects_inexact_summary_and_foreign_field_quote():
    from briefing_memory import validate_new_context_proposals

    source = _context_source()
    proposal = {
        '_memory_response_scope': 'scope-a', 'response_ref': 'ctx1',
        'reason': 'remember the pickup instruction',
        'fields': {'instructions': 'Call Jordan'},
        'source_email_id': source['gmail_id'],
        'source_mailbox_user_id': source['source_mailbox_user_id'],
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': 'Pickup policy says call Jordan',
        'field_quotes': {'instructions': 'Call Jordan'},
    }
    result = validate_new_context_proposals(
        _snapshot(owner='u1'), [proposal], [source],
        {'scope-a': {'ctx1': {'context_id': 'ctx-server',
                              'decision_key': 'proposal-1'}}},
        build_id='build-1', acceptance_time='2026-09-14 08:00:00')

    assert result['validated'] == []
    assert result['rejected'][0]['reason'] == 'source_quote_not_found'


def test_memory_email_row_requires_exact_quote_from_its_own_body():
    import oneshot_digest
    from oneshot_source_binding import SourceBindingError

    source = _context_source(body='Bring the blue folder to school tomorrow.')
    row = {
        'task': 'Bring the blue folder', 'source_kind': 'email',
        'source_email_id': source['gmail_id'],
        'source_mailbox_user_id': source['source_mailbox_user_id'],
        'source_quote': 'Bring the blue folder to school tomorrow.',
    }
    oneshot_digest._require_exact_memory_source_quotes(
        {'action_items': [row]}, [source])

    row['source_quote'] = 'Please bring the blue folder tomorrow.'
    with pytest.raises(SourceBindingError, match='verbatim body source_quote'):
        oneshot_digest._require_exact_memory_source_quotes(
            {'action_items': [row]}, [source])

    row['source_quote'] = 'Bring the blue folder to school tomorrow.'
    wrong_source = dict(source, gmail_id='other-mail')
    with pytest.raises(SourceBindingError, match='verbatim body source_quote'):
        oneshot_digest._require_exact_memory_source_quotes(
            {'action_items': [row]}, [wrong_source])


def test_memory_quote_repair_uses_only_a_bound_literal_description():
    import oneshot_digest

    source = _context_source(body='Bring the blue folder to school tomorrow.')
    row = {
        'task': 'Bring the blue folder', 'source_kind': 'email',
        'source_email_id': source['gmail_id'],
        'source_mailbox_user_id': source['source_mailbox_user_id'],
        '_source_binding_ref': 'bound-source',
        'source_quote': 'Please bring the blue folder tomorrow.',
        'description': 'Bring the blue folder to school tomorrow.',
    }
    parsed = {'action_items': [row]}

    oneshot_digest._repair_exact_memory_source_quotes(parsed, [source])

    assert row['source_quote'] == row['description']
    oneshot_digest._require_exact_memory_source_quotes(parsed, [source])

    row['source_quote'] = 'Please bring the blue folder tomorrow.'
    row['description'] = 'Please bring the blue folder tomorrow.'
    oneshot_digest._repair_exact_memory_source_quotes(parsed, [source])
    assert row['source_quote'] == 'Please bring the blue folder tomorrow.'

    row['description'] = 'Bring the blue folder to school tomorrow.'
    row.pop('_source_binding_ref')
    oneshot_digest._repair_exact_memory_source_quotes(parsed, [source])
    assert row['source_quote'] == 'Please bring the blue folder tomorrow.'


def test_memory_quote_retry_does_not_transfer_inexact_proof():
    import oneshot_digest

    source = _context_source(body='Bring the blue folder to school tomorrow.')
    original = {
        'task': 'Bring the blue folder', 'source_kind': 'email',
        'source_email_id': source['gmail_id'],
        'source_mailbox_user_id': source['source_mailbox_user_id'],
        'source_quote': 'Please bring the blue folder tomorrow.',
    }
    retry = dict(original, _source_binding_ref='bound-source',
                 _source_quote_proof=oneshot_digest._SOURCE_QUOTE_PROOF)
    assert not oneshot_digest._copy_retry_source_metadata(
        original, retry, exact_quote_sources=[source])
    assert '_source_binding_ref' not in original

    retry['source_quote'] = 'Bring the blue folder to school tomorrow.'
    assert oneshot_digest._copy_retry_source_metadata(
        original, retry, exact_quote_sources=[source])
    assert original['source_quote'] == retry['source_quote']


def test_new_context_forbids_model_identity_and_conflicting_local_ref():
    from briefing_memory import validate_new_context_proposals

    snapshot = _snapshot(owner='u1')
    base = {
        '_memory_response_scope': 'scope-a', 'response_ref': 'ctx1',
        'reason': 'remember it', 'fields': {'instructions': 'Call Maya'},
        'source_email_id': 'mail-new', 'source_mailbox_user_id': 'mailbox-a',
        'source_timestamp': '2026-09-12 09:00:00',
        'evidence_quote': 'Pickup policy: call Maya',
        'field_quotes': {'instructions': 'Pickup policy: call Maya'},
    }
    forged = dict(base, context_id='model-chosen')
    conflicting = dict(base, fields={'instructions': 'Call Jordan'})
    result = validate_new_context_proposals(
        snapshot, [forged, conflicting], [_context_source()],
        {'scope-a': {'ctx1': {'context_id': 'ctx-server',
                              'decision_key': 'proposal-1'}}},
        build_id='build-1', acceptance_time='2026-09-14 08:00:00')
    assert any(item['reason'] == 'forbidden_trusted_metadata'
               for item in result['rejected'])
    assert any(item['reason'] == 'conflicting_duplicate_response_ref'
               for item in result['conflicts'])
    assert result['validated'] == []


def test_normalized_forged_metadata_is_still_rejected_and_conflict_is_not_partial():
    import oneshot_digest
    from briefing_memory import validate_new_context_proposals

    raw = {'response_ref': 'ctx1', 'context_id': 'forged',
           'item_id': 'forged-item', 'id': 'forged-id',
           'reason': 'remember it', 'fields': {'instructions': 'Call Maya'},
           'source_email_id': 'mail-new', 'source_mailbox_user_id': 'mailbox-a',
           'source_timestamp': '2026-09-12 09:00:00',
           'evidence_quote': 'Pickup policy: call Maya',
           'field_quotes': {'instructions': 'Pickup policy: call Maya'}}
    normalized = oneshot_digest._normalize_new_context_proposal(raw)
    result = validate_new_context_proposals(
        _snapshot(owner='u1'), [normalized, dict(normalized, fields={
            'instructions': 'Call Jordan'})], [_context_source()],
        {'ctx1': {'context_id': 'ctx-server', 'decision_key': 'proposal-1'}},
        build_id='build-1', acceptance_time='2026-09-14 08:00:00')
    assert result['validated'] == []
    assert result['rejected'][0]['reason'] == 'forbidden_trusted_metadata'
    assert any(item['reason'] == 'conflicting_duplicate_response_ref'
               for item in result['conflicts'])


@pytest.mark.parametrize('field', ['context_id', 'decision_key'])
def test_distinct_scoped_refs_cannot_share_server_context_or_receipt_key(field):
    from briefing_memory import validate_new_context_proposals

    source = _context_source()
    def proposal(scope, ref):
        return {
            '_memory_response_scope': scope, 'response_ref': ref,
            'reason': 'remember it', 'fields': {'instructions': 'Call Maya'},
            'source_email_id': source['gmail_id'],
            'source_mailbox_user_id': source['source_mailbox_user_id'],
            'source_timestamp': source['source_timestamp'],
            'evidence_quote': source['body'],
            'field_quotes': {'instructions': source['body']},
        }
    mapping = {'scope-a': {'ctx1': {'context_id': 'ctx-shared',
                                    'decision_key': 'key-a'}},
               'scope-b': {'ctx2': {'context_id': 'ctx-other',
                                    'decision_key': 'key-b'}}}
    mapping['scope-b']['ctx2'][field] = mapping['scope-a']['ctx1'][field]
    result = validate_new_context_proposals(
        _snapshot(owner='u1'), [proposal('scope-a', 'ctx1'),
                                proposal('scope-b', 'ctx2')], [source], mapping,
        build_id='build-1', acceptance_time='2026-09-14 08:00:00')
    assert result['validated'] == []
    assert any(item['reason'] == 'conflicting_frozen_mapping_binding'
               for item in result['conflicts'])


def test_existing_context_update_normalizes_values_to_fields_with_fixed_mapping():
    from briefing_memory import normalize_context_memory_updates

    fact = _context_fact()
    snapshot = _snapshot(fact)
    decision = {
        'kind': 'context', 'memory_ref': 'mem-context',
        'revision': 2, 'action': 'update', 'reason': 'new pickup instruction',
        'fields': {'instructions': 'Call Maya at the side door'},
        'source_email_id': 'mail-new', 'source_mailbox_user_id': 'mailbox-a',
        'source_timestamp': '2026-09-12 09:00:00',
        'evidence_quote': 'Pickup policy: call Maya at the side door',
        'field_quotes': {
            'instructions': 'Pickup policy: call Maya at the side door'},
    }
    result = normalize_context_memory_updates(
        snapshot, [decision],
        {'mem-context': {'context_id': 'ctx-1', 'decision_key': 'update-1'}},
        build_id='build-1', acceptance_time='2026-09-14 08:00:00',
        current_sources=[_context_source(
            body='Pickup policy: call Maya at the side door')])
    assert result['rejected'] == []
    assert result['validated'][0]['fields'] == {
        'instructions': 'Call Maya at the side door'}
    assert 'values' not in result['validated'][0]
    assert result['validated'][0]['context_id'] == 'ctx-1'


@pytest.mark.parametrize('status', ['inactive', 'resolved'])
def test_existing_context_update_rejects_non_active_lifecycle(status):
    from briefing_memory import validate_memory_decisions

    fact = _context_fact(status=status)
    result = validate_memory_decisions(
        _snapshot(fact), [{
            'kind': 'context', 'memory_ref': 'mem-context',
            'item_id': 'ctx-1', 'revision': 2, 'action': 'update',
            'reason': 'change instruction', 'fields': {'instructions': 'Call Maya'},
            'source_email_id': 'mail-new',
            'source_mailbox_user_id': 'mailbox-a',
            'source_timestamp': '2026-09-12 09:00:00',
            'evidence_quote': 'Pickup policy: call Maya',
            'field_quotes': {'instructions': 'Pickup policy: call Maya'},
        }], [_context_source()])
    assert result['accepted'] == []
    assert result['rejected'][0]['reason'] == 'inactive_context'


def test_existing_context_update_accepts_unique_current_coparent_source():
    from briefing_memory import validate_memory_decisions

    fact = _context_fact(mailbox='mailbox-a')
    decision = {
        'kind': 'context', 'memory_ref': 'mem-context', 'item_id': 'ctx-1',
        'revision': 2, 'action': 'update', 'reason': 'co-parent correction',
        'fields': {'instructions': 'Call Jordan'},
        'source_email_id': 'mail-new', 'source_mailbox_user_id': 'mailbox-b',
        'source_timestamp': '2026-09-12 09:00:00',
        'evidence_quote': 'Pickup policy: call Jordan',
        'field_quotes': {'instructions': 'Pickup policy: call Jordan'},
    }
    result = validate_memory_decisions(
        _snapshot(fact), [decision], [_context_source(
            mailbox='mailbox-b', body='Pickup policy: call Jordan')])
    assert [item['source_mailbox_user_id'] for item in result['accepted']] == [
        'mailbox-b']


def test_existing_event_update_accepts_unique_current_coparent_source():
    fact = _fact(source_id='mail-old', mailbox='mailbox-a')
    source = _source(gmail_id='mail-new', mailbox='mailbox-b',
                     body='School trip at nine')
    decision = {
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'co-parent correction', 'source_email_id': 'mail-new',
        'source_mailbox_user_id': 'mailbox-b',
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': 'School trip at nine',
        'values': {'title': 'School trip'},
        'field_quotes': {'title': 'School trip at nine'},
    }
    result = validate_memory_decisions(_snapshot(fact), [decision], [source])
    assert result['rejected'] == []
    assert result['accepted'][0]['source_mailbox_user_id'] == 'mailbox-b'


def test_existing_event_update_requires_explicit_current_source_id():
    fact = _fact(source_id='mail-new', mailbox='old-mailbox')
    source = _source(gmail_id='mail-new', mailbox='current-mailbox')
    decision = {
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'current source confirms title',
        'source_mailbox_user_id': 'current-mailbox',
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': 'School trip at nine',
        'values': {'title': 'School trip'},
        'field_quotes': {'title': 'School trip at nine'},
    }
    result = validate_memory_decisions(_snapshot(fact), [decision], [source])
    assert result['accepted'] == []
    assert result['rejected'][0]['reason'] == 'source_required'


def test_existing_event_update_requires_explicit_current_source_mailbox():
    fact = _fact(source_id='mail-old', mailbox='old-mailbox')
    source = _source(gmail_id='mail-new', mailbox='current-mailbox')
    decision = {
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'current source confirms title',
        'source_email_id': 'mail-new',
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': 'School trip at nine',
        'values': {'title': 'School trip'},
        'field_quotes': {'title': 'School trip at nine'},
    }
    result = validate_memory_decisions(_snapshot(fact), [decision], [source])
    assert result['accepted'] == []
    assert result['rejected'][0]['reason'] == 'source_mailbox_required'


@pytest.mark.parametrize('claimed_clock, expected_reason', [
    ('', 'source_timestamp_required'),
    ('2026-09-11 09:00:00', 'source_timestamp_mismatch'),
])
def test_existing_event_update_requires_matching_current_source_clock(
        claimed_clock, expected_reason):
    fact = _fact(source_id='mail-old', mailbox='old-mailbox')
    source = _source(gmail_id='mail-new', mailbox='current-mailbox')
    decision = {
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'current source confirms title',
        'source_email_id': 'mail-new',
        'source_mailbox_user_id': 'current-mailbox',
        'source_timestamp': claimed_clock,
        'evidence_quote': 'School trip at nine',
        'values': {'title': 'School trip'},
        'field_quotes': {'title': 'School trip at nine'},
    }
    result = validate_memory_decisions(_snapshot(fact), [decision], [source])
    assert result['accepted'] == []
    assert result['rejected'][0]['reason'] == expected_reason


def test_existing_update_without_mailbox_rejects_ambiguous_same_source_id():
    fact = _fact(source_id='mail-old', mailbox='mailbox-a')
    source_a = _source(gmail_id='mail-new', mailbox='mailbox-a')
    source_b = _source(gmail_id='mail-new', mailbox='mailbox-b')
    decision = {
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'new source', 'source_email_id': 'mail-new',
        'source_timestamp': source_a['source_timestamp'],
        'evidence_quote': 'School trip at nine',
        'values': {'title': 'School trip'},
        'field_quotes': {'title': 'School trip at nine'},
    }
    result = validate_memory_decisions(
        _snapshot(fact), [decision], [source_a, source_b])
    assert result['accepted'] == []
    assert result['rejected'][0]['reason'] == 'source_mailbox_required'


def test_existing_update_matches_canonical_source_aliases_for_coparent():
    fact = _fact(source_id='mail-old', mailbox='mailbox-a')
    source = {
        'source_email_id': 'mail-new', 'source_mailbox_id': 'mailbox-b',
        'subject': 'School trip', 'body': 'School trip at nine',
        'source_timestamp': '2026-09-12 09:00:00',
    }
    decision = {
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'co-parent correction', 'email_id': 'mail-new',
        'source_mailbox_id': 'mailbox-b',
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': 'School trip at nine',
        'values': {'title': 'School trip'},
        'field_quotes': {'title': 'School trip at nine'},
    }
    result = validate_memory_decisions(_snapshot(fact), [decision], [source])
    assert result['rejected'] == []
    assert result['accepted'][0]['source_email_id'] == 'mail-new'
    assert result['accepted'][0]['source_mailbox_user_id'] == 'mailbox-b'


@pytest.mark.parametrize('extra', [
    {'item_id': 'ctx-other'}, {'context_id': 'ctx-other'},
    {'item_id': 'ctx-1', 'context_id': 'ctx-other'},
])
def test_existing_context_rejects_each_forged_explicit_identity_alias(extra):
    from briefing_memory import validate_memory_decisions

    decision = {
        'kind': 'context', 'memory_ref': 'mem-context', 'revision': 2,
        'action': 'keep', 'reason': 'reviewed', **extra}
    result = validate_memory_decisions(
        _snapshot(_context_fact()), [decision], [])
    assert result['accepted'] == []
    assert result['rejected'][0]['reason'] == 'memory_identity_mismatch'


def test_union_keeps_same_local_ref_across_scopes_and_marks_same_scope_conflict():
    import oneshot_digest

    def chunk(scope, text):
        return {'summary': '', 'events': [], 'action_items': [],
                '_memory_response_scope': scope,
                '_memory_new_context_proposals': [{
                    'response_ref': 'ctx1', '_memory_response_scope': scope,
                    'reason': text, 'fields': {'instructions': text},
                }]}

    merged = oneshot_digest._union_parsed(
        [chunk('scope-a', 'Call Maya'), chunk('scope-b', 'Call Jordan'),
         chunk('scope-a', 'Call Jordan')], one_brain=True,
        children=[], today_iso='2026-09-14')
    assert len(merged['_memory_new_context_proposals']) == 1
    assert len(merged['_memory_proposal_conflicts']) == 1
    assert merged['_memory_proposal_conflicts'][0]['response_scope'] == 'scope-a'

    snapshot = {'owner_id': 'u1', 'facts': [],
                'manifest': {'input_digest': 'frozen'}}
    def actual(source_id, caller):
        parsed = oneshot_digest._normalize_parsed({
            'new_context_proposals': [{
                'response_ref': 'ctx1', 'reason': 'remember it',
                'fields': {'instructions': 'Call Maya'},
            }]}, [], one_brain=True)
        return oneshot_digest._stamp_memory_response_scope(
            parsed, [{'gmail_id': source_id}], snapshot, caller)
    actual_merged = oneshot_digest._union_parsed(
        [actual('mail-a', 'chunk-a'), actual('mail-b', 'chunk-b')],
        one_brain=True, children=[], today_iso='2026-09-14')
    assert len(actual_merged['_memory_new_context_proposals']) == 2
    assert len({item['_memory_response_scope'] for item in
                actual_merged['_memory_new_context_proposals']}) == 2
    child = chunk('scope-child', 'Call Maya')
    child['_memory_proposal_conflicts'] = [{
        'response_scope': 'scope-child', 'response_ref': 'ctx1',
        'reason': 'conflicting_duplicate_response_ref'}]
    nested = oneshot_digest._union_parsed(
        [child, chunk('scope-child', 'Call Maya')], one_brain=True,
        children=[], today_iso='2026-09-14')
    assert nested['_memory_new_context_proposals'] == []
    assert nested['_memory_proposal_conflicts']
    oneshot_digest._validate_memory_accounting(nested, snapshot, [])
    assert nested['_memory_admission_accounting']['incomplete'] is True
    assert nested['_memory_admission_accounting']['conflicts']


def test_normalization_keeps_compact_malformed_proposal_markers():
    import oneshot_digest

    source = _source()
    raw = {
        'summary': 'Readable.', 'events': [], 'action_items': [],
        'new_context_proposals': [{
            'response_ref': 'good', 'reason': 'remember pickup',
            'fields': {'instructions': 'Call Maya'},
            'source_email_id': source['gmail_id'],
            'source_mailbox_user_id': source['source_mailbox_user_id'],
            'source_timestamp': source['source_timestamp'],
            'evidence_quote': source['body'],
            'field_quotes': {'instructions': source['body']},
        }, 'not-an-object', {
            'response_ref': 'known-bad', 'reason': 'remember pickup',
            'fields': {'instructions': 42},
            'source_email_id': source['gmail_id'],
            'source_mailbox_user_id': source['source_mailbox_user_id'],
            'source_timestamp': source['source_timestamp'],
        }],
    }

    parsed = oneshot_digest._normalize_parsed(
        raw, [{'name': 'Jack'}], one_brain=True)

    assert len(parsed['_memory_new_context_proposals']) == 2
    assert [item['reason'] for item in parsed['_memory_proposal_errors']] == [
        'malformed_proposal', 'invalid_field_type']
    assert parsed['_memory_proposal_errors'][0]['source_status'] == 'unknown'
    assert parsed['_memory_proposal_errors'][1]['source_status'] == 'unknown'
    assert parsed['_memory_proposal_errors'][1]['fields'] == ['instructions']
    assert 'body' not in str(parsed['_memory_proposal_errors'])


def test_malformed_proposal_container_is_explicit_and_not_raw_payload():
    import oneshot_digest

    parsed = oneshot_digest._normalize_parsed(
        {'new_context_proposals': 'not-a-list'}, [], one_brain=True)

    assert parsed['_memory_new_context_proposals'] == []
    assert parsed['_memory_proposal_errors'] == [{
        'reason': 'malformed_proposal_container',
        'source_status': 'unknown', 'proposal_index': None,
        'response_ref': '', 'response_scope': 'unscoped',
    }]
    assert 'not-a-list' not in str(parsed['_memory_proposal_errors'])


def test_union_preserves_malformed_proposal_errors_once_per_response():
    import oneshot_digest

    error = {
        'reason': 'malformed_proposal', 'source_status': 'unknown',
        'proposal_index': 1, 'response_ref': '',
        'response_scope': 'scope-a',
    }
    merged = oneshot_digest._union_parsed([
        {'summary': '', 'events': [], 'action_items': [],
         '_memory_proposal_errors': [dict(error)]},
        {'summary': '', 'events': [], 'action_items': [],
         '_memory_proposal_errors': [dict(error)]},
    ], one_brain=True, children=[], today_iso='2026-09-14')

    assert merged['_memory_proposal_errors'] == [error]


def test_actual_daily_writer_keeps_malformed_proposal_through_source_retry(
        monkeypatch):
    import digest_controls_config
    import oneshot_digest

    monkeypatch.setattr(digest_controls_config, 'enabled', lambda: True)
    source = _source(gmail_id='retry-mail', body='Pickup policy: call Maya')
    snapshot = _snapshot(owner='u1')
    proposals = [{
        'response_ref': 'good', 'reason': 'remember pickup',
        'fields': {'instructions': 'Call Maya'},
        'source_email_id': source['gmail_id'],
        'source_mailbox_user_id': source['source_mailbox_user_id'],
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': source['body'],
        'field_quotes': {'instructions': source['body']},
    }, 'bad-scalar']

    class Response:
        def __init__(self, text):
            self.content = [type('Block', (), {'text': text})()]

    first = Response(json.dumps({
        'summary': 'Readable.', 'events': [{
            'title': 'Pickup', 'date': '2026-09-15', 'child': 'Jack',
        }], 'action_items': [], 'new_context_proposals': proposals,
    }))
    retry = Response(json.dumps({
        'summary': 'Readable.', 'events': [], 'action_items': [],
        'new_context_proposals': proposals,
    }))
    client = MagicMock()
    client.messages.create.side_effect = [first, retry]

    parsed, _resp, _data = oneshot_digest._normalize_and_bind_sources(
        json.loads(first.content[0].text), [{'name': 'Jack'}], [source],
        {'email': 'p@example.com'}, 'u1', client, 'model', 'prompt', first,
        'writer.retry', True, memory_snapshot=snapshot)

    assert len(client.messages.create.call_args_list) == 1
    assert len(parsed['_memory_proposal_errors']) == 1
    assert parsed['_memory_proposal_errors'][0]['reason'] == (
        'malformed_proposal')
    assert parsed['_memory_proposal_errors'][0]['response_scope'].startswith(
        'scope_')


def test_actual_daily_writer_accounts_unknown_and_known_proposal_errors(
        monkeypatch):
    import digest_controls_config
    import oneshot_digest

    monkeypatch.setattr(digest_controls_config, 'enabled', lambda: False)
    source = _source(gmail_id='accounting-mail',
                     body='Pickup policy: Call Maya')
    snapshot = _snapshot(owner='u1')
    valid = {
        'response_ref': 'good', 'reason': 'remember pickup',
        'fields': {'instructions': 'Call Maya'},
        'source_email_id': source['gmail_id'],
        'source_mailbox_user_id': source['source_mailbox_user_id'],
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': source['body'],
        'field_quotes': {'instructions': source['body']},
    }
    invalid_fields = dict(valid, response_ref='known-bad',
                          fields={'instructions': 42})
    response = MagicMock()
    response.content = [MagicMock(text=json.dumps({
        'summary': 'Readable.', 'events': [], 'action_items': [],
        'new_context_proposals': [valid, 'unknown-scalar', invalid_fields],
    }))]
    client = MagicMock()
    client.messages.create.return_value = response

    parsed, _resp, _data, _used_lean = oneshot_digest._brief_daily(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], [source],
        '2026-09-14', client, 'model', 'u1', '', 'writer.accounting',
        one_brain=True, memory_snapshot=snapshot)
    oneshot_digest._validate_memory_accounting(parsed, snapshot, [source])

    errors = parsed['_memory_proposal_errors']
    assert [item['reason'] for item in errors] == [
        'malformed_proposal', 'invalid_field_type']
    assert errors[0]['source_status'] == 'unknown'
    assert errors[1]['source_status'] == 'known'
    admission = parsed['_memory_admission_accounting']
    assert admission['incomplete'] is True
    rejected = admission['rejected']
    assert sum(item.get('reason') == 'malformed_proposal'
               for item in rejected) == 1
    assert sum(item.get('reason') == 'invalid_field_type'
               for item in rejected) == 1
    assert len(admission.get('pending') or []) == 1


def test_actual_daily_writer_accounts_malformed_proposal_container(monkeypatch):
    import digest_controls_config
    import oneshot_digest

    monkeypatch.setattr(digest_controls_config, 'enabled', lambda: False)
    source = _source(gmail_id='container-mail')
    snapshot = _snapshot(owner='u1')
    response = MagicMock()
    response.content = [MagicMock(text=json.dumps({
        'summary': 'Readable.', 'events': [], 'action_items': [],
        'new_context_proposals': 'malformed-container',
    }))]
    client = MagicMock()
    client.messages.create.return_value = response

    parsed, _resp, _data, _used_lean = oneshot_digest._brief_daily(
        {'email': 'p@example.com'}, [{'name': 'Jack'}], [source],
        '2026-09-14', client, 'model', 'u1', '', 'writer.container',
        one_brain=True, memory_snapshot=snapshot)
    oneshot_digest._validate_memory_accounting(parsed, snapshot, [source])

    assert parsed['_memory_proposal_errors'][0]['reason'] == (
        'malformed_proposal_container')
    assert parsed['_memory_admission_accounting']['incomplete'] is True
    assert parsed['_memory_admission_accounting']['rejected'][0]['reason'] == (
        'malformed_proposal_container')


def test_nested_malformed_proposal_error_is_privacy_bounded():
    import oneshot_digest

    leak = 'DO_NOT_RETAIN_PROVIDER_BODY'
    parsed = oneshot_digest._normalize_parsed({
        'new_context_proposals': [{
            'response_ref': {'nested': leak},
            'source_email_id': [leak],
            'source_mailbox_user_id': {'nested': leak},
            'fields': {'instructions': {'nested': leak}, leak: 42},
        }],
    }, [], one_brain=True)

    errors = parsed['_memory_proposal_errors']
    assert len(errors) == 1
    assert errors[0]['response_ref'] == ''
    assert 'source_email_id' not in errors[0]
    assert 'source_mailbox_user_id' not in errors[0]
    assert errors[0]['fields'] == ['instructions']
    assert leak not in str(errors)

    oneshot_digest._validate_memory_accounting(
        parsed, _snapshot(owner='u1'), [])
    assert leak not in str(parsed['_memory_admission_accounting'])


def test_union_sanitizes_nested_malformed_proposal_error_metadata():
    import oneshot_digest

    leak = 'DO_NOT_RETAIN_UNION_BODY'
    merged = oneshot_digest._union_parsed([{
        'summary': '', 'events': [], 'action_items': [],
        '_memory_proposal_errors': [{
            'reason': 'malformed_proposal',
            'source_status': {'nested': leak},
            'proposal_index': 3,
            'response_ref': {'nested': leak},
            'response_scope': {'nested': leak},
            'source_email_id': [leak],
            'source_mailbox_user_id': {'nested': leak},
            'fields': [{'nested': leak}, 'instructions'],
        }],
    }], one_brain=True, children=[], today_iso='2026-09-14')

    error = merged['_memory_proposal_errors'][0]
    assert error['proposal_index'] == 3
    assert error['response_ref'] == ''
    assert error['response_scope'] == 'unscoped'
    assert error['source_status'] == 'unknown'
    assert 'source_email_id' not in error
    assert 'source_mailbox_user_id' not in error
    assert error['fields'] == ['instructions']
    assert leak not in str(error)


def test_accounting_keeps_distinct_malformed_sibling_indexes():
    import oneshot_digest

    parsed = {
        'summary': '', 'events': [], 'action_items': [],
        '_memory_proposal_errors': [{
            'reason': 'malformed_proposal', 'source_status': 'unknown',
            'proposal_index': index, 'response_ref': '',
            'response_scope': 'scope-a',
        } for index in (0, 1)],
    }
    oneshot_digest._validate_memory_accounting(
        parsed, _snapshot(owner='u1'), [])

    rejected = parsed['_memory_admission_accounting']['rejected']
    assert [item['proposal_index'] for item in rejected] == [0, 1]


def test_accounting_sanitizes_explicit_nested_proposal_conflicts():
    import oneshot_digest

    leak = 'DO_NOT_RETAIN_CONFLICT_BODY'
    parsed = {
        'summary': '', 'events': [], 'action_items': [],
        '_memory_proposal_conflicts': [{
            'reason': 'conflicting_duplicate_response_ref',
            'response_scope': 's' * 129,
            'response_ref': {'nested': leak},
        }],
    }
    oneshot_digest._validate_memory_accounting(
        parsed, _snapshot(owner='u1'), [])

    conflict = parsed['_memory_admission_accounting']['conflicts'][0]
    assert conflict['reason'] == 'conflicting_duplicate_response_ref'
    assert conflict['response_scope'] == 'unscoped'
    assert conflict['response_ref'] == ''
    assert leak not in str(conflict)


def test_actual_oversized_daily_writer_receives_typed_memory_snapshot(
        temp_db, monkeypatch):
    import digest_controls_config
    import oneshot_digest

    monkeypatch.setattr(digest_controls_config, 'enabled', lambda: False)
    uid = temp_db.create_user('memory-chunks@example.com',
                              'google-memory-chunks', 'Pat')
    temp_db.add_child(uid, 'Jack')
    monkeypatch.setattr(oneshot_digest, '_one_brain_enabled_for_run',
                        lambda *args, **kwargs: True)
    snapshot = _snapshot(_fact(owner=uid), owner=uid)
    emails = [{
        'gmail_id': f'chunk-mail-{index}',
        'source_mailbox_user_id': 'mailbox-a',
        'source_timestamp': '2026-09-14 09:00:00',
        'subject': f'Pickup update {index}',
        'body': f'Pickup update {index}.',
    } for index in range(41)]
    response = MagicMock()
    response.content = [MagicMock(text=json.dumps({
        'summary': 'Pickup update', 'events': [{
            'title': 'Pickup update', 'date': '2026-09-15', 'child': 'Jack',
        }], 'action_items': [],
    }))]
    client = MagicMock()
    client.messages.create.return_value = response
    prompts = []
    def capture_create(**kwargs):
        prompts.append(kwargs['messages'][0]['content'])
        return response

    client.messages.create.side_effect = capture_create
    result = oneshot_digest.run_oneshot_digest(
        temp_db, uid, emails=emails, persist=False, client=client,
        model='model', as_of='2026-09-14', check=False,
        memory_snapshot=snapshot)

    assert not result.get('error'), result
    assert len(prompts) == 2
    assert all('TYPED MEMORY' in prompt for prompt in prompts)


def test_oversized_daily_writer_without_memory_keeps_default_prompt_shape(
        temp_db, monkeypatch):
    import digest_controls_config
    import oneshot_digest

    monkeypatch.setattr(digest_controls_config, 'enabled', lambda: False)
    uid = temp_db.create_user('no-memory-chunks@example.com',
                              'google-no-memory-chunks', 'Pat')
    temp_db.add_child(uid, 'Jack')
    monkeypatch.setattr(oneshot_digest, '_one_brain_enabled_for_run',
                        lambda *args, **kwargs: True)
    emails = [{
        'gmail_id': f'plain-chunk-mail-{index}',
        'source_mailbox_user_id': 'mailbox-a',
        'source_timestamp': '2026-09-14 09:00:00',
        'subject': f'Pickup update {index}',
        'body': f'Pickup update {index}.',
    } for index in range(41)]
    response = MagicMock()
    response.content = [MagicMock(text=json.dumps({
        'summary': 'Pickup update', 'events': [{
            'title': 'Pickup update', 'date': '2026-09-15', 'child': 'Jack',
        }], 'action_items': [],
    }))]
    client = MagicMock()
    prompts = []

    def capture_create(**kwargs):
        prompts.append(kwargs['messages'][0]['content'])
        return response

    client.messages.create.side_effect = capture_create
    result = oneshot_digest.run_oneshot_digest(
        temp_db, uid, emails=emails, persist=False, client=client,
        model='model', as_of='2026-09-14', check=False)

    assert not result.get('error'), result
    assert len(prompts) == 2
    assert all('TYPED MEMORY' not in prompt for prompt in prompts)


def test_frozen_new_context_normalization_is_byte_stable():
    from briefing_memory import normalize_new_context_proposals

    proposal = {
        '_memory_response_scope': 'scope-a', 'response_ref': 'ctx1',
        'reason': 'remember it', 'fields': {'instructions': 'Call Maya'},
        'source_email_id': 'mail-new', 'source_mailbox_user_id': 'mailbox-a',
        'source_timestamp': '2026-09-12 09:00:00',
        'evidence_quote': 'Pickup policy: call Maya',
        'field_quotes': {'instructions': 'Pickup policy: call Maya'},
    }
    mapping = {'scope-a': {'ctx1': {'context_id': 'ctx-server',
                                    'decision_key': 'proposal-1'}}}
    kwargs = {'build_id': 'build-1', 'acceptance_time': '2026-09-14 08:00:00',
              'current_sources': [_context_source()]}
    one = normalize_new_context_proposals(
        _snapshot(owner='u1'), [proposal], mapping, **kwargs)
    two = normalize_new_context_proposals(
        _snapshot(owner='u1'), [proposal], mapping, **kwargs)
    assert json.dumps(one, sort_keys=True) == json.dumps(two, sort_keys=True)
    assert one['validated'][0]['acceptance_time'] == '2026-09-14 08:00:00'


def test_frozen_new_context_inputs_can_cross_the_low_level_sqlite_apply_api(
        temp_db):
    from briefing_memory import normalize_new_context_proposals

    uid = temp_db.create_user('new-context@example.com', 'new-context-google')
    snapshot = {'owner_id': uid, 'facts': [],
                'manifest': {'supplied_refs': []}}
    source = _context_source(body='Pickup policy: call Maya')
    proposal = {
        '_memory_response_scope': 'scope-a', 'response_ref': 'ctx1',
        'reason': 'remember pickup policy',
        'fields': {'context_type': 'pickup', 'instructions': 'Call Maya'},
        'source_email_id': source['gmail_id'],
        'source_mailbox_user_id': source['source_mailbox_user_id'],
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': source['body'],
        'field_quotes': {'instructions': source['body']},
    }
    normalized = normalize_new_context_proposals(
        snapshot, [proposal],
        {'scope-a': {'ctx1': {'context_id': 'ctx-server',
                              'decision_key': 'new-context-1'}}},
        build_id='build-1', acceptance_time='2026-09-14 08:00:00',
        current_sources=[source])
    applied = temp_db.apply_memory_decisions(
        uid, snapshot, normalized['validated'], [source], 'build-1',
        acceptance_time='2026-09-14 08:00:00')
    assert applied['rejected'] == []
    assert applied['applied'][0]['context_id'] == 'ctx-server'
    fact = temp_db.get_briefing_memory_snapshot(uid, '2026-09-14')['facts'][0]
    assert fact['fields']['instructions'] == 'Call Maya'


def test_context_source_aliases_are_canonicalized_before_storage(temp_db):
    uid = temp_db.create_user('alias-context@example.com', 'alias-context-google')
    source = {'source_email_id': 'alias-mail', 'source_mailbox_id': 'alias-box',
              'source_timestamp': '2026-09-12 09:00:00',
              'subject': 'Pickup policy', 'body': 'Pickup policy: call Maya'}
    decision = {
        'kind': 'context', 'context_id': 'ctx-alias',
        'decision_key': 'ctx-alias', 'action': 'create', 'revision': 0,
        'fields': {'instructions': 'call Maya'},
        'source_email_id': 'alias-mail', 'source_mailbox_id': 'alias-box',
        'source_timestamp': source['source_timestamp'],
        'evidence_quote': source['body'],
    }
    result = temp_db.apply_memory_decisions(
        uid, {'owner_id': uid, 'facts': [], 'manifest': {}}, [decision],
        [source], 'alias-build', acceptance_time='2026-09-14 08:00:00')
    assert result['rejected'] == []
    fact = temp_db.get_briefing_memory_snapshot(uid, '2026-09-14')['facts'][0]
    assert fact['source']['source_id'] == 'alias-mail'
    assert fact['source']['source_mailbox_user_id'] == 'alias-box'
