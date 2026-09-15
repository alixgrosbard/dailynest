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
                'evidence_quote': 'The trip is tomorrow',
                'values': {'title': 'School trip'},
                'field_quotes': {'title': 'The trip is tomorrow'}}

    result = validate_memory_decisions(snapshot, [decision], [_source()])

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
        'evidence_quote': 'School trip is September 21',
        'field_quotes': {'date': 'School trip is September 21'},
    }], [source])
    assert result['accepted'][0]['values'] == {'date': '2026-09-21'}


def test_stale_source_with_missing_or_unparseable_clock_is_rejected():
    snapshot = _snapshot(_fact())
    source = _source()
    source['source_timestamp'] = ''
    result = validate_memory_decisions(snapshot, [{
        'memory_ref': 'mem_event', 'revision': 3, 'action': 'update',
        'reason': 'source correction', 'source_email_id': 'mail-1',
        'source_mailbox_user_id': 'mailbox-a',
        'evidence_quote': 'School trip at nine',
        'values': {'title': 'School trip'},
        'field_quotes': {'title': 'School trip at nine'},
    }], [source])
    assert result['rejected'][0]['reason'] == 'stale_source'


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
