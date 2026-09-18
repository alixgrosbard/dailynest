import json

import oneshot_digest as od
import oneshot_source_binding as sb


def _bound_parsed(owner_id='owner-1', account_scope=None):
    account_scope = account_scope or owner_id
    emails = [{
        'gmail_id': '1a23456789abc001',
        'subject': 'Synthetic school notice',
        'sender': 'School <school@example.org>',
        'body': 'Picture Day is on September 18, 2026.',
        'source_mailbox_user_id': owner_id,
    }]
    root = sb.build_registry(
        emails, account_scope, mailbox_user_id=owner_id).entries[0]
    data = {
        'events': [], 'action_items': [], 'source_groups': [{
            'source_ref': root.source_ref,
            'events': [{
                'title': 'Picture Day', 'date': '2026-09-18',
                'child': 'Casey',
                'source_evidence': {'identity': 'Picture Day',
                                    'date': 'September 18, 2026'},
            }], 'action_items': [],
        }],
    }
    data = sb.expand_source_groups(data)
    parsed = od._normalize_parsed(data, [{'name': 'Casey'}], one_brain=True)
    sb.bind_parsed_rows(
        parsed, sb.build_registry(
            emails, account_scope, mailbox_user_id=owner_id),
        require_groups=True)
    row = parsed['events'][0]
    row['_source_quote_proof'] = od._SOURCE_QUOTE_PROOF
    row['_source_quote_proof_source'] = (
        row['source_email_id'], row['source_subject'], row['source_sender'],
        row['source_mailbox_user_id'])
    return emails, parsed


def test_checkpoint_json_restore_rebinds_exact_source_proof():
    emails, parsed = _bound_parsed()
    assert od.verified_source_update(parsed['events'][0])
    restored = json.loads(json.dumps(parsed))
    assert od.verified_source_update(restored['events'][0]) is None
    rebound = od._restore_source_binding_proofs(restored, emails, 'owner-1')
    assert od.verified_source_update(rebound['events'][0]) == {
        'source_email_id': '1a23456789abc001',
        'source_subject': 'Synthetic school notice',
        'source_sender': 'School <school@example.org>',
        'source_mailbox_user_id': 'owner-1',
    }
    assert rebound['events'][0]['_source_quote_proof'] is od._SOURCE_QUOTE_PROOF


def test_restart_restore_rearchives_source_and_does_not_touch_sibling():
    emails, parsed = _bound_parsed()
    restored = json.loads(json.dumps(parsed))
    restored['events'].append({
        'title': 'Picture Day', 'date': '2026-09-18', 'child': 'Other',
        'source_kind': 'email', '_source_grouped_input': False})
    token = restored['events'][0].get('_source_archive_token')
    import oneshot_source_binding as binding
    binding._ARCHIVE_SNAPSHOTS.clear()
    rebound = od._restore_source_binding_proofs(restored, emails, 'owner-1')
    assert od.verified_source_update(rebound['events'][0])
    assert rebound['events'][0].get('_source_archive_token')
    assert rebound['events'][0]['_source_archive_token'] != token
    assert not rebound['events'][1].get('source_email_id')
    assert not rebound['events'][1].get('_source_quote_proof')


def test_checkpoint_rebind_uses_original_email_account_scope():
    emails, parsed = _bound_parsed('mailbox-1', 'parent@example.org')
    restored = json.loads(json.dumps(parsed))
    rebound = od._restore_source_binding_proofs(
        restored, emails, 'mailbox-1', account_scope='parent@example.org')
    assert od.verified_source_update(rebound['events'][0])


def test_checkpoint_rebind_rejects_changed_evidence_and_source_ref():
    emails, parsed = _bound_parsed()
    restored = json.loads(json.dumps(parsed))
    row = restored['events'][0]
    row['source_evidence']['identity'] = 'Different unsupported event'
    od._restore_source_binding_proofs(restored, emails, 'owner-1')
    assert od.verified_source_update(restored['events'][0]) is None

    restored = json.loads(json.dumps(parsed))
    restored['events'][0]['source_ref'] = 'osrc_unknown_checkpoint'
    od._restore_source_binding_proofs(restored, emails, 'owner-1')
    assert od.verified_source_update(restored['events'][0]) is None

    restored = json.loads(json.dumps(parsed))
    restored['events'][0]['source_ref'] = 'osrc_' + ('f' * 24)
    od._restore_source_binding_proofs(restored, emails, 'owner-1')
    assert od.verified_source_update(restored['events'][0]) is None


def test_checkpoint_rebind_rejects_foreign_mailbox_registry():
    emails, parsed = _bound_parsed()
    emails[0]['source_mailbox_user_id'] = 'different-owner'
    restored = json.loads(json.dumps(parsed))
    od._restore_source_binding_proofs(restored, emails, 'different-owner')
    assert od.verified_source_update(restored['events'][0]) is None
    assert restored['events'][0].get('_source_quote_proof') is not \
        od._SOURCE_QUOTE_PROOF


def test_checkpoint_rebind_rebases_chunk_local_source_reference():
    emails, _ = _bound_parsed('owner-1', 'parent@example.org')
    emails = [{'gmail_id': '1a23456789abc002', 'subject': 'Other',
               'sender': 'Other <other@example.org>', 'body': 'Other.'
              , 'source_mailbox_user_id': 'owner-1'}] + emails
    local = sb.build_registry(
        emails[1:], 'parent@example.org', mailbox_user_id='owner-1').entries[0]
    data = {'events': [], 'action_items': [], 'source_groups': [{
        'source_ref': local.source_ref,
        'events': [{'title': 'Picture Day', 'date': '2026-09-18',
                    'child': 'Casey',
                    'source_evidence': {'identity': 'Picture Day',
                                        'date': 'September 18, 2026'}}],
        'action_items': [],
    }]}
    data = sb.expand_source_groups(data)
    parsed = od._normalize_parsed(data, [{'name': 'Casey'}], one_brain=True)
    sb.bind_parsed_rows(parsed, sb.build_registry(
        emails[1:], 'parent@example.org', mailbox_user_id='owner-1'),
        require_groups=True)
    restored = json.loads(json.dumps(parsed))
    rebound = od._restore_source_binding_proofs(
        restored, emails, 'owner-1', account_scope='parent@example.org')
    assert od.verified_source_update(rebound['events'][0])
    assert rebound['events'][0]['source_email_id'] == '1a23456789abc001'


def test_gathered_checkpoint_restore_rebases_chunk_source(monkeypatch):
    emails, _ = _bound_parsed('owner-1', 'parent@example.org')
    emails = [{'gmail_id': '1a23456789abc002', 'subject': 'Other',
               'sender': 'Other <other@example.org>', 'body': 'Other.',
               'source_mailbox_user_id': 'owner-1'}] + emails
    local = sb.build_registry(
        emails[1:], 'parent@example.org', mailbox_user_id='owner-1').entries[0]
    data = {'events': [], 'action_items': [], 'source_groups': [{
        'source_ref': local.source_ref,
        'events': [{'title': 'Picture Day', 'date': '2026-09-18',
                    'child': 'Casey',
                    'source_evidence': {'identity': 'Picture Day',
                                        'date': 'September 18, 2026'}}],
        'action_items': [],
    }]}
    parsed = od._normalize_parsed(
        sb.expand_source_groups(data), [{'name': 'Casey'}], one_brain=True)
    sb.bind_parsed_rows(parsed, sb.build_registry(
        emails[1:], 'parent@example.org', mailbox_user_id='owner-1'),
        require_groups=True)
    restored = json.loads(json.dumps(parsed))

    class Checkpoint:
        def load(self, _stage, _inputs):
            return {'parsed': restored}

    monkeypatch.setattr(od, '_writer_source_emails', lambda value, *_: value)
    monkeypatch.setattr(od, '_stamp_calendar_facts', lambda value, *_: value)
    monkeypatch.setattr(od, 'cap_brief_emails', lambda value, *_args, **_kw: value)
    out = od._brief_gathered(
        {'email': 'parent@example.org'}, [{'name': 'Casey'}], emails,
        '2026-09-18', object(), 'model', 'owner-1', chunk_size=1,
        one_brain=True, checkpoint_context=Checkpoint())
    assert od.verified_source_update(out['events'][0])


def test_chunk_rebase_rewrites_companion_field_reference():
    unrelated = {'gmail_id': '1a23456789abc009', 'subject': 'Unrelated',
                 'sender': 'Other <other@example.org>', 'body': 'Other.',
                 'source_mailbox_user_id': 'owner-1'}
    companion = {'gmail_id': '1a23456789abc008', 'subject': 'Calendar',
                 'sender': 'School <school@example.org>',
                 'body': 'Picture Day is September 18, 2026.',
                 'source_mailbox_user_id': 'owner-1'}
    target = {'gmail_id': '1a23456789abc007', 'subject': 'Notice',
              'sender': 'School <school@example.org>',
              'body': 'Picture Day school notice.',
              'source_mailbox_user_id': 'owner-1'}
    local_registry = sb.build_registry(
        [companion, target], 'parent@example.org', mailbox_user_id='owner-1')
    primary, companion_entry = local_registry.entries[1], local_registry.entries[0]
    data = {'events': [], 'action_items': [], 'source_groups': [{
        'source_ref': primary.source_ref,
        'events': [{'title': 'Picture Day', 'date': {
            'source_ref': companion_entry.source_ref,
            'quote': 'Picture Day is September 18, 2026'},
                    'child': 'Casey',
                    'source_evidence': {'identity': 'Picture Day school notice'}}],
        'action_items': [],
    }]}
    parsed = od._normalize_parsed(
        sb.expand_source_groups(data), [{'name': 'Casey'}], one_brain=True)
    sb.bind_parsed_rows(parsed, local_registry, require_groups=True)
    restored = json.loads(json.dumps(parsed))
    out = od._restore_source_binding_proofs(
        restored, [unrelated, companion, target], 'owner-1',
        account_scope='parent@example.org')
    assert od.verified_source_update(out['events'][0])
    def contains(value, needle):
        if isinstance(value, dict):
            return any(contains(item, needle) for item in value.values())
        if isinstance(value, list):
            return any(contains(item, needle) for item in value)
        return value == needle
    assert not contains(out['events'][0], companion_entry.source_ref)


def test_daily_checkpoint_restore_rebinds_proof_before_return(monkeypatch):
    emails, parsed = _bound_parsed('owner-1', 'parent@example.org')
    restored = json.loads(json.dumps(parsed))

    class Checkpoint:
        def load(self, _stage, _inputs):
            return {'parsed': restored, 'data': {}, 'used_lean': False}

    out, response, data, used_lean = od._brief_daily(
        {'email': 'parent@example.org'}, [{'name': 'Casey'}], emails,
        '2026-09-18', object(), 'model', 'owner-1', '', 'test',
        one_brain=True, checkpoint_context=Checkpoint())
    assert response is None and data == {} and used_lean is False
    assert od.verified_source_update(out['events'][0])
    assert out['events'][0]['_source_mailbox_proof'][0] is \
        od._VERIFIED_SOURCE_MAILBOX


def test_rebound_checkpoint_updates_existing_blank_control(temp_db):
    user_id = temp_db.create_user('parent@example.org', 'google-parent')
    temp_db.add_child(user_id, 'Casey')
    emails, parsed = _bound_parsed(user_id, 'parent@example.org')
    temp_db.add_pending_event(
        'picture-day', 'Picture Day', '2026-09-18',
        user_id=user_id, child_name='Casey')
    restored = json.loads(json.dumps(parsed))
    rebound = od._restore_source_binding_proofs(
        restored, emails, user_id, account_scope='parent@example.org')
    persisted = od.persist_one_brain_letter(
        temp_db, user_id, rebound, 'https://dailynest.io')
    saved = next(row for row in persisted['events']
                 if row.get('title') == 'Picture Day')
    assert saved['source_email_id'] == '1a23456789abc001'
    row = temp_db.get_pending_event('picture-day')
    assert row['source_email_id'] == '1a23456789abc001'
    assert row['source_mailbox_user_id'] == user_id
