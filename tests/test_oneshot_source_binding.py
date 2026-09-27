import pytest
import json
from types import SimpleNamespace

import oneshot_source_binding as sb
import oneshot_digest as od
from digest_sender import DigestSender


def test_window_merge_keeps_same_gmail_id_from_distinct_mailboxes():
    recent = [{'gmail_id': 'collision',
               'source_mailbox_user_id': 'mailbox-a'}]
    older = [{'gmail_id': 'collision',
              'source_mailbox_user_id': 'mailbox-b'},
             {'gmail_id': 'collision',
              'source_mailbox_user_id': 'mailbox-a'}]
    assert od._merge_window_emails(recent, older) == [recent[0], older[0]]


def test_window_reconstruction_stamps_fetch_mailbox_user_when_details_omit_it():
    row = od._window_email_from_details(
        'gmail-1', {'sender': 'School <school@example.org>',
                    'subject': 'Update', 'body': 'A real update.'},
        user_id='mailbox-user-1')

    assert row['source_mailbox_user_id'] == 'mailbox-user-1'


def _emails():
    return [{
        'gmail_id': 'gmail-root-1',
        'subject': 'September information',
        'sender': 'School Office <office@example.org>',
        'body': 'Please read the attached calendar.',
        'source_parts': [{
            'kind': 'ics_event', 'locator': 'invite.ics:event:0',
            'title': 'invite.ics',
            'body': 'SUMMARY:Picture Day\nDTSTART:20260918',
        }],
    }]


def test_attachment_citation_projects_to_parent_gmail_message():
    registry = sb.build_registry(_emails(), account_scope='user-1',
                                 mailbox_user_id='mailbox-user-1')
    child = next(e for e in registry.entries if e.parent_ref)
    parsed = {'events': [{
        'title': 'School pictures', 'date': '2026-09-18',
        'source_kind': 'email', 'source_ref': child.source_ref,
        'source_evidence': {'identity': 'SUMMARY:Picture Day',
                            'date': 'DTSTART:20260918'},
    }], 'action_items': []}

    sb.bind_parsed_rows(parsed, registry)

    row = parsed['events'][0]
    assert row['gmail_id'] == 'gmail-root-1'
    assert row['source_email_id'] == 'gmail-root-1'
    assert row['source_subject'] == 'September information'
    assert row['source_mailbox_user_id'] == 'mailbox-user-1'
    assert 'Please read the attached calendar.' not in repr(row)
    snapshot = sb.take_archive_snapshot(row)
    assert snapshot['body'] == 'Please read the attached calendar.'


def test_same_root_parent_and_attachment_date_evidence_is_allowed():
    emails = [{
        'gmail_id': 'gmail-root-1',
        'subject': 'September information',
        'sender': 'School Office <office@example.org>',
        'body': 'Please read the attached calendar.',
        'source_parts': [{
            'kind': 'ics_event', 'locator': 'invite.ics:event:0',
            'body': 'SUMMARY:Picture Day\nDTSTART:20260918',
        }],
    }]
    registry = sb.build_registry(emails, account_scope='user-1',
                                 mailbox_user_id='mailbox-user-1')
    root = next(entry for entry in registry.entries if not entry.parent_ref)
    attachment = next(entry for entry in registry.entries if entry.parent_ref)
    parsed = {'events': [{
        'title': 'School pictures', 'date': '2026-09-18',
        'source_kind': 'email', 'source_ref': root.source_ref,
        'source_evidence': {
            'identity': 'Please read the attached calendar',
            'date': {'source_ref': attachment.source_ref,
                     'quote': 'DTSTART:20260918'},
        },
    }], 'action_items': []}

    sb.bind_parsed_rows(parsed, registry)

    assert parsed['events'][0]['gmail_id'] == 'gmail-root-1'
    assert parsed['events'][0]['_source_field_refs']['date'] == attachment.source_ref


def test_cross_root_companion_date_evidence_keeps_primary_source():
    emails = [
        {'gmail_id': 'primary', 'subject': 'School notice', 'sender': 'School',
         'body': 'Picture Day details.'},
        {'gmail_id': 'unrelated', 'subject': 'Other notice', 'sender': 'School',
         'body': 'Picture Day is September 18.'},
    ]
    registry = sb.build_registry(emails, account_scope='user-1',
                                 mailbox_user_id='mailbox-user-1')
    primary, unrelated = registry.entries
    parsed = {'events': [{
        'title': 'Picture Day', 'date': '2026-09-18',
        'source_kind': 'email', 'source_ref': primary.source_ref,
        'source_evidence': {
            'identity': 'Picture Day details',
            'date': {'source_ref': unrelated.source_ref,
                     'quote': 'Picture Day is September 18'},
        },
    }], 'action_items': []}

    sb.bind_parsed_rows(parsed, registry)
    assert parsed['events'][0]['gmail_id'] == 'primary'
    assert parsed['events'][0]['_source_field_refs']['date'] == unrelated.source_ref


def test_direct_date_evidence_must_match_the_row_date():
    registry = sb.build_registry([{
        'gmail_id': 'newsletter', 'subject': 'Scout newsletter',
        'sender': 'Scouting America',
        'body': ('E.B. Halloween All-Scout Weekend is October 23 - 25, 2026. '
                 'The August 15, 2026 MB Midway is at capacity.'),
    }], 'user-1', mailbox_user_id='mailbox-user-1')
    source = registry.entries[0]
    parsed = {'events': [{
        'title': 'Emerald Bay Halloween', 'date': '2026-11-07',
        'source_kind': 'email', 'source_ref': source.source_ref,
        'source_evidence': {
            'identity': 'E.B. Halloween All-Scout Weekend',
            'date': 'October 23 - 25, 2026',
        },
    }], 'action_items': []}

    with pytest.raises(sb.SourceBindingError, match='date evidence'):
        sb.bind_parsed_rows(parsed, registry)


def test_direct_date_range_accepts_a_day_inside_the_range():
    registry = sb.build_registry([{
        'gmail_id': 'newsletter', 'subject': 'Scout newsletter',
        'sender': 'Scouting America',
        'body': 'E.B. Halloween All-Scout Weekend is October 23 - 25, 2026.',
    }], 'user-1', mailbox_user_id='mailbox-user-1')
    source = registry.entries[0]
    parsed = {'events': [{
        'title': 'Emerald Bay Halloween', 'date': '2026-10-24',
        'source_kind': 'email', 'source_ref': source.source_ref,
        'source_evidence': {
            'identity': 'E.B. Halloween All-Scout Weekend',
            'date': 'October 23 - 25, 2026',
        },
    }], 'action_items': []}

    sb.bind_parsed_rows(parsed, registry)

    assert parsed['events'][0]['gmail_id'] == 'newsletter'


@pytest.mark.parametrize('quote,row_date', [
    ('2026-09-18', '2026-09-18'),
    ('DTSTART:20260918', '2026-09-18'),
    ('Friday, September 18', '2026-09-18'),
])
def test_full_quote_supported_dates_match_the_row(quote, row_date):
    registry = sb.build_registry([{
        'gmail_id': 'explicit-date', 'subject': 'School notice',
        'sender': 'School', 'body': f'Picture Day is {quote}.',
    }], 'user-1', mailbox_user_id='mailbox-user-1')
    source = registry.entries[0]
    parsed = {'events': [{
        'title': 'Picture Day', 'date': row_date,
        'source_kind': 'email', 'source_ref': source.source_ref,
        'source_evidence': {'identity': 'Picture Day', 'date': quote},
    }], 'action_items': []}

    sb.bind_parsed_rows(parsed, registry)
    assert parsed['events'][0]['gmail_id'] == 'explicit-date'


@pytest.mark.parametrize('quote,row_date', [
    ('2026-09-17', '2026-09-18'),
    ('September 17, 2026', '2026-09-18'),
])
def test_full_quote_supported_dates_reject_explicit_mismatch(quote, row_date):
    registry = sb.build_registry([{
        'gmail_id': 'explicit-mismatch', 'subject': 'School notice',
        'sender': 'School', 'body': f'Picture Day is {quote}.',
    }], 'user-1', mailbox_user_id='mailbox-user-1')
    source = registry.entries[0]
    parsed = {'events': [{
        'title': 'Picture Day', 'date': row_date,
        'source_kind': 'email', 'source_ref': source.source_ref,
        'source_evidence': {'identity': 'Picture Day', 'date': quote},
    }], 'action_items': []}

    with pytest.raises(sb.SourceBindingError, match='date evidence'):
        sb.bind_parsed_rows(parsed, registry)


def test_relative_date_without_a_trusted_reference_remains_unclassified():
    registry = sb.build_registry([{
        'gmail_id': 'relative', 'subject': 'School notice',
        'sender': 'School', 'body': 'Picture Day is tomorrow.',
    }], 'user-1', mailbox_user_id='mailbox-user-1')
    source = registry.entries[0]
    parsed = {'events': [{
        'title': 'Picture Day', 'date': '2026-09-18',
        'source_kind': 'email', 'source_ref': source.source_ref,
        'source_evidence': {
            'identity': 'Picture Day', 'date': 'tomorrow',
        },
    }], 'action_items': []}

    sb.bind_parsed_rows(parsed, registry)
    assert parsed['events'][0]['gmail_id'] == 'relative'


@pytest.mark.parametrize('quote,row_date', [
    ('9/13', '2026-09-14'),
    ('Sept. 18', '2026-09-19'),
    ('2026-09-13 through 2026-09-15', '2026-09-14'),
    ('September 13, 2026 through September 15, 2026', '2026-09-14'),
    ('September 18 and 19, 2026', '2026-09-19'),
    ('September 18,19,2026', '2026-09-19'),
    ('September 18 & 19, 2026', '2026-09-19'),
    ('9/13/2026 - 9/15/2026', '2026-09-14'),
])
def test_unsupported_date_forms_do_not_become_false_contradictions(
        quote, row_date):
    registry = sb.build_registry([{
        'gmail_id': 'unsupported-date', 'subject': 'School notice',
        'sender': 'School', 'body': f'Picture Day is {quote}.',
    }], 'user-1', mailbox_user_id='mailbox-user-1')
    source = registry.entries[0]
    parsed = {'events': [{
        'title': 'Picture Day', 'date': row_date,
        'source_kind': 'email', 'source_ref': source.source_ref,
        'source_evidence': {'identity': 'Picture Day', 'date': quote},
    }], 'action_items': []}

    sb.bind_parsed_rows(parsed, registry)
    assert parsed['events'][0]['gmail_id'] == 'unsupported-date'


def test_unknown_or_cross_account_reference_is_rejected():
    ours = sb.build_registry(_emails(), account_scope='user-1')
    theirs = sb.build_registry(_emails(), account_scope='user-2')
    ref = theirs.entries[-1].source_ref
    parsed = {'events': [{'title': 'School pictures', 'source_kind': 'email',
                          'source_ref': ref,
                          'source_evidence': {'identity': 'SUMMARY:Picture Day'}}],
              'action_items': []}
    with pytest.raises(sb.SourceBindingError, match='unknown source_ref'):
        sb.bind_parsed_rows(parsed, ours)


def test_generic_quote_does_not_bind_even_with_known_reference():
    mail = [{'gmail_id': 'g1', 'subject': 'Book fair',
             'sender': 'Library', 'body': 'See you there.'}]
    registry = sb.build_registry(mail, account_scope='u1')
    parsed = {'events': [{'title': 'Fall harvest festival',
                          'source_kind': 'email',
                          'source_ref': registry.entries[0].source_ref,
                          'source_evidence': {'identity': 'See you there'}}],
              'action_items': []}
    with pytest.raises(sb.SourceBindingError, match='substantive'):
        sb.bind_parsed_rows(parsed, registry)


def test_memory_requires_server_restorable_identity_and_text_cannot_be_claimed():
    registry = sb.build_registry(_emails(), account_scope='u1')
    parsed = {
        'events': [{'title': 'Stored event', 'source_kind': 'memory',
                    '_state_item_id': 'event-1',
                    '_source_email_id_claim': 'stored-gmail-id'}],
        'action_items': [],
    }
    sb.bind_parsed_rows(parsed, registry, memory_sources={
        'event-1': {'source_email_id': 'stored-gmail-id'}})
    assert parsed['events'][0].get('gmail_id') is None
    parsed['action_items'] = [{'task': 'Claimed text', 'source_kind': 'text'}]
    with pytest.raises(sb.SourceBindingError, match='text source not offered'):
        sb.bind_parsed_rows(parsed, registry, memory_sources={
            'event-1': {'source_email_id': 'stored-gmail-id'}})


def test_forged_memory_pair_is_rejected_against_server_memory_map():
    registry = sb.build_registry(_emails(), 'u1')
    parsed = {'events': [{'title': 'Stored event', 'source_kind': 'memory',
                          '_state_item_id': 'event-1',
                          '_source_email_id_claim': 'forged-gmail'}],
              'action_items': []}
    with pytest.raises(sb.SourceBindingError, match='memory source mismatch'):
        sb.bind_parsed_rows(parsed, registry, memory_sources={
            'event-1': {'source_email_id': 'real-gmail'}})


def test_synthetic_transport_ids_are_not_registered_as_gmail():
    emails = [{'gmail_id': 'fwd-internal', 'subject': 'Forward',
               'sender': 'Parent', 'body': 'Picture Day'}]
    assert not sb.build_registry(emails, 'u1').entries


def test_missing_current_email_citation_fails_the_whole_binding():
    registry = sb.build_registry(_emails(), account_scope='u1')
    parsed = {'events': [{'title': 'School pictures',
                          'source_kind': 'email'}], 'action_items': []}
    with pytest.raises(sb.SourceBindingError, match='missing source_ref'):
        sb.bind_parsed_rows(parsed, registry)


def test_quote_shared_by_two_messages_cannot_bind_by_reference_alone():
    emails = [
        {'gmail_id': 'g1', 'subject': 'Weekly update', 'sender': 'School',
         'body': 'Picture Day is coming soon.'},
        {'gmail_id': 'g2', 'subject': 'Weekly update', 'sender': 'School',
         'body': 'Picture Day is coming soon.'},
    ]
    registry = sb.build_registry(emails, 'u1')
    parsed = {'events': [{'title': 'Picture Day', 'source_kind': 'email',
                          'source_ref': registry.entries[1].source_ref,
                          'source_evidence': {'identity': 'Picture Day'}}],
              'action_items': []}
    with pytest.raises(sb.SourceBindingError, match='does not identify one source'):
        sb.bind_parsed_rows(parsed, registry)


def test_same_gmail_id_in_two_mailboxes_is_not_one_source():
    emails = [
        {'gmail_id': 'same-id', 'source_mailbox_user_id': 'mailbox-a',
         'subject': 'Reminder', 'sender': 'School',
         'body': 'Picture Day is coming. Wear blue.'},
        {'gmail_id': 'same-id', 'source_mailbox_user_id': 'mailbox-b',
         'subject': 'Reminder', 'sender': 'Other school',
         'body': 'Picture Day is coming. Wear red.'},
    ]
    registry = sb.build_registry(emails, 'household-owner')
    parsed = {'events': [{'title': 'Picture Day', 'source_kind': 'email',
                          'source_ref': registry.entries[0].source_ref,
                          'source_evidence': {'identity': 'Picture Day'}}],
              'action_items': []}
    with pytest.raises(sb.SourceBindingError,
                       match='does not identify one source'):
        sb.bind_parsed_rows(parsed, registry)


def test_same_thread_quoted_replies_do_not_make_root_ambiguous():
    original = {
        'gmail_id': 'root-message', 'threadId': 'thread-1',
        'message_id': '<root@example.org>',
        'subject': 'Family Fun School Kickoff Event', 'sender': 'School',
        'body': ('Family Fun School Kickoff Event is Friday, September 18 '
                 'between 5:00PM-7:00PM.'),
    }
    replies = [
        {'gmail_id': 'reply-1', 'threadId': 'thread-1',
         'message_id': '<reply1@example.org>',
         'in_reply_to': '<root@example.org>',
         'references': '<root@example.org>', 'subject': 'Re: Family Fun School Kickoff Event',
         'sender': 'Parent A', 'body': 'We will be there.\n\nQuoted: ' + original['body']},
        {'gmail_id': 'reply-2', 'threadId': 'thread-1',
         'message_id': '<reply2@example.org>',
         'in_reply_to': '<root@example.org>',
         'references': '<root@example.org> <reply1@example.org>',
         'subject': 'Re: Family Fun School Kickoff Event', 'sender': 'Parent B',
         'body': 'Count us in.\n\nQuoted: ' + original['body']},
    ]
    # Gmail windows are newest-first; the root may appear after descendants.
    registry = sb.build_registry([replies[1], replies[0], original], 'parent@example.com',
                                 mailbox_user_id='mailbox-1')
    root = next(e for e in registry.entries if e.root_gmail_id == 'root-message')
    assert root.thread_id == 'thread-1'
    assert next(e for e in registry.entries
                if e.root_gmail_id == 'reply-1').in_reply_to == '<root@example.org>'
    parsed = {'events': [{
        'title': 'Family Fun Kickoff', 'date': '2026-09-18 17:00',
        'time': '5:00 PM', 'source_kind': 'email',
        'source_ref': root.source_ref,
        '_source_grouped_input': True,
        'source_evidence': {
            'identity': 'Family Fun School Kickoff Event',
            'date': 'Friday, September 18',
            'time': 'between 5:00PM-7:00PM',
        },
    }], 'action_items': []}
    sb.bind_parsed_rows(parsed, registry, require_groups=True)
    assert parsed['events'][0]['gmail_id'] == 'root-message'


def test_same_thread_reply_ancestry_allows_attachment_root_source():
    original = {
        'gmail_id': 'root-message', 'threadId': 'thread-1',
        'message_id': '<root@example.org>', 'subject': 'Weekly update',
        'sender': 'School', 'body': 'See attached calendar.',
        'source_parts': [{'kind': 'pdf', 'locator': 'calendar.pdf',
                          'title': 'calendar.pdf',
                          'body': 'Family Fun School Kickoff Event Friday, September 18.'}],
    }
    reply = {
        'gmail_id': 'reply-1', 'threadId': 'thread-1',
        'message_id': '<reply@example.org>', 'in_reply_to': '<root@example.org>',
        'references': '<root@example.org>', 'subject': 'Re: Weekly update',
        'sender': 'Parent', 'body': 'Quoted Family Fun School Kickoff Event Friday, September 18.',
        'source_parts': [{'kind': 'pdf', 'locator': 'reply.pdf',
                          'title': 'reply.pdf',
                          'body': 'Family Fun School Kickoff Event Friday, September 18.'}],
    }
    registry = sb.build_registry([reply, original], 'parent@example.com',
                                 mailbox_user_id='mailbox-1')
    attachment = next(e for e in registry.entries
                      if e.parent_ref and e.root_gmail_id == 'root-message')
    parsed = {'events': [{
        'title': 'Family Fun Kickoff', 'date': '2026-09-18',
        'source_kind': 'email', 'source_ref': attachment.source_ref,
        '_source_grouped_input': True,
        'source_evidence': {'identity': 'Family Fun School Kickoff Event',
                            'date': 'Friday, September 18'},
    }], 'action_items': []}
    sb.bind_parsed_rows(parsed, registry, require_groups=True)
    assert parsed['events'][0]['gmail_id'] == 'root-message'
    reply_root = next(e for e in registry.entries
                      if not e.parent_ref and e.root_gmail_id == 'reply-1')
    parsed['events'][0]['source_evidence']['date'] = {
        'source_ref': reply_root.source_ref,
        'quote': 'Friday, September 18',
    }
    with pytest.raises(sb.SourceBindingError):
        sb.bind_parsed_rows(parsed, registry, require_groups=True)
    reply_attachment = next(e for e in registry.entries
                            if e.parent_ref and e.root_gmail_id == 'reply-1')
    parsed['events'][0]['source_ref'] = reply_attachment.source_ref
    with pytest.raises(sb.SourceBindingError):
        sb.bind_parsed_rows(parsed, registry, require_groups=True)


def test_reply_ancestry_cycle_stays_fail_closed():
    emails = [
        {'gmail_id': 'root', 'threadId': 'thread-1',
         'message_id': '<root@example.org>', 'subject': 'Family Fun',
         'sender': 'School', 'body': 'Family Fun Friday, September 18.'},
        {'gmail_id': 'a', 'threadId': 'thread-1',
         'message_id': '<a@example.org>', 'in_reply_to': '<root@example.org>',
         'references': '<root@example.org> <b@example.org>',
         'subject': 'Re: Family Fun', 'sender': 'Parent A',
         'body': 'Quoted Family Fun Friday, September 18.'},
        {'gmail_id': 'b', 'threadId': 'thread-1',
         'message_id': '<b@example.org>', 'in_reply_to': '<root@example.org>',
         'references': '<root@example.org> <a@example.org>',
         'subject': 'Re: Family Fun', 'sender': 'Parent B',
         'body': 'Quoted Family Fun Friday, September 18.'},
    ]
    registry = sb.build_registry(emails, 'parent@example.com',
                                 mailbox_user_id='mailbox-1')
    root = next(e for e in registry.entries if e.root_gmail_id == 'root')
    parsed = {'events': [{
        'title': 'Family Fun', 'date': '2026-09-18',
        'source_kind': 'email', 'source_ref': root.source_ref,
        '_source_grouped_input': True,
        'source_evidence': {'identity': 'Family Fun',
                            'date': 'Friday, September 18'},
    }], 'action_items': []}
    with pytest.raises(sb.SourceBindingError):
        sb.bind_parsed_rows(parsed, registry, require_groups=True)


def test_same_thread_rule_rejects_cross_thread_or_nonroot_selection():
    original = {
        'gmail_id': 'root-message', 'threadId': 'thread-1',
        'message_id': '<root@example.org>', 'subject': 'Family Fun',
        'sender': 'School', 'body': 'Family Fun Friday, September 18.',
    }
    reply = {
        'gmail_id': 'reply-1', 'threadId': 'thread-2',
        'message_id': '<reply@example.org>',
        'in_reply_to': '<root@example.org>',
        'references': '<root@example.org>', 'subject': 'Re: Family Fun',
        'sender': 'Parent', 'body': 'Quoted Family Fun Friday, September 18.',
    }
    registry = sb.build_registry([original, reply], 'parent@example.com',
                                 mailbox_user_id='mailbox-1')
    def parsed(ref):
        return {'events': [{
            'title': 'Family Fun', 'date': '2026-09-18',
            'source_kind': 'email', 'source_ref': ref,
            '_source_grouped_input': True,
            'source_evidence': {'identity': 'Family Fun',
                                'date': 'Friday, September 18'},
        }], 'action_items': []}
    with pytest.raises(sb.SourceBindingError):
        sb.bind_parsed_rows(parsed(registry.entries[0].source_ref), registry,
                            require_groups=True)
    with pytest.raises(sb.SourceBindingError):
        sb.bind_parsed_rows(parsed(registry.entries[1].source_ref), registry,
                            require_groups=True)


def test_same_thread_rule_does_not_override_wrong_year_evidence():
    original = {
        'gmail_id': 'root-message', 'threadId': 'thread-1',
        'message_id': '<root@example.org>', 'subject': 'Family Fun',
        'sender': 'School', 'body': 'Family Fun Friday, September 18, 2025.',
    }
    reply = {
        'gmail_id': 'reply-1', 'threadId': 'thread-1',
        'message_id': '<reply@example.org>',
        'in_reply_to': '<root@example.org>',
        'references': '<root@example.org>', 'subject': 'Re: Family Fun',
        'sender': 'Parent',
        'body': 'Quoted Family Fun Friday, September 18, 2025.',
    }
    registry = sb.build_registry([original, reply], 'parent@example.com',
                                 mailbox_user_id='mailbox-1')
    parsed = {'events': [{
        'title': 'Family Fun', 'date': '2026-09-18',
        'source_kind': 'email', 'source_ref': registry.entries[0].source_ref,
        '_source_grouped_input': True,
        'source_evidence': {'identity': 'Family Fun',
                            'date': 'Friday, September 18'},
    }], 'action_items': []}
    with pytest.raises(sb.SourceBindingError,
                       match='does not identify one source'):
        sb.bind_parsed_rows(parsed, registry, require_groups=True)


@pytest.mark.parametrize('use_companion_ref', [False, True])
def test_same_thread_attachment_date_year_is_checked_in_selected_source_part(
        use_companion_ref):
    original = {
        'gmail_id': 'root-message', 'threadId': 'thread-1',
        'message_id': '<root@example.org>', 'subject': 'Weekly update',
        'sender': 'School', 'body': 'See attachment.',
        'source_parts': [{'kind': 'pdf', 'locator': 'calendar.pdf',
                          'body': ('Family Fun Friday, September 18, 2025. '
                                   'District year 2026 footer.')}],
    }
    reply = {
        'gmail_id': 'reply-1', 'threadId': 'thread-1',
        'message_id': '<reply@example.org>',
        'in_reply_to': '<root@example.org>',
        'references': '<root@example.org>', 'subject': 'Re: Weekly update',
        'sender': 'Parent',
        'body': 'Quoted Family Fun Friday, September 18, 2025.',
    }
    registry = sb.build_registry([reply, original], 'parent@example.com',
                                 mailbox_user_id='mailbox-1')
    attachment = next(entry for entry in registry.entries
                      if entry.parent_ref and entry.root_gmail_id == 'root-message')
    date_evidence = 'September 18'
    if use_companion_ref:
        date_evidence = {'source_ref': attachment.source_ref,
                         'quote': date_evidence}
    parsed = {'events': [{
        'title': 'Family Fun', 'date': '2026-09-18', 'source_kind': 'email',
        'source_ref': attachment.source_ref, '_source_grouped_input': True,
        'source_evidence': {
            'identity': 'Family Fun',
            'date': date_evidence,
        },
    }], 'action_items': []}
    with pytest.raises(sb.SourceBindingError,
                       match='does not identify one source'):
        sb.bind_parsed_rows(parsed, registry, require_groups=True)


@pytest.mark.parametrize('prefix', [
    '2025 SCHOOL CALENDAR\n' + ('x ' * 70),
    'ACADEMIC YEAR\n2025\n' + ('x ' * 70),
])
def test_same_thread_attachment_omitted_year_rejects_distant_source_year(prefix):
    original = {
        'gmail_id': 'root-message', 'threadId': 'thread-1',
        'message_id': '<root@example.org>', 'subject': 'Weekly update',
        'sender': 'School', 'body': 'See attachment.',
        'source_parts': [{'kind': 'pdf', 'locator': 'calendar.pdf',
                          'body': prefix + 'Family Fun September 18.'}],
    }
    reply = {
        'gmail_id': 'reply-1', 'threadId': 'thread-1',
        'message_id': '<reply@example.org>', 'in_reply_to': '<root@example.org>',
        'references': '<root@example.org>', 'subject': 'Re: Weekly update',
        'sender': 'Parent', 'body': 'Quoted Family Fun September 18.',
    }
    registry = sb.build_registry([reply, original], 'parent@example.com',
                                 mailbox_user_id='mailbox-1')
    attachment = next(entry for entry in registry.entries
                      if entry.parent_ref and entry.root_gmail_id == 'root-message')
    parsed = {'events': [{
        'title': 'Family Fun', 'date': '2026-09-18', 'source_kind': 'email',
        'source_ref': attachment.source_ref, '_source_grouped_input': True,
        'source_evidence': {'identity': 'Family Fun', 'date': 'September 18'},
    }], 'action_items': []}
    with pytest.raises(sb.SourceBindingError,
                       match='does not identify one source'):
        sb.bind_parsed_rows(parsed, registry, require_groups=True)


def test_best_effort_records_bounded_reason_and_clears_it_on_rebind():
    registry = sb.build_registry([{
        'gmail_id': 'root-message', 'subject': 'Good notice',
        'sender': 'School', 'body': 'Good event is on 2026-09-18.',
    }], 'parent@example.com')
    row = {'title': 'Good event', 'date': '2026-09-18',
           'source_kind': 'email', 'source_ref': 'osrc_missing',
           '_source_binding_reason': 'old_failure',
           'source_evidence': {'identity': 'Good event',
                               'date': '2026-09-18'}}
    parsed = {'events': [row], 'action_items': []}
    sb.bind_parsed_rows_best_effort(parsed, registry)
    assert row['_source_binding_reason'] == 'unknown_source_ref'

    row['source_ref'] = registry.entries[0].source_ref
    sb.bind_parsed_rows_best_effort(parsed, registry)
    assert '_source_binding_reason' not in row
    assert row['source_email_id'] == 'root-message'


def test_explicit_date_contradiction_leaves_email_row_unlinked_in_fallback():
    registry = sb.build_registry([{
        'gmail_id': 'newsletter', 'subject': 'Scout newsletter',
        'sender': 'Scouting America',
        'body': 'Halloween weekend is October 23-25, 2026.',
    }], 'parent@example.com', mailbox_user_id='mailbox-1')
    source = registry.entries[0]
    row = {
        'title': 'Halloween', 'date': '2026-11-07',
        'source_kind': 'email', 'source_ref': source.source_ref,
        'source_evidence': {
            'identity': 'Halloween weekend',
            'date': 'October 23-25, 2026',
        },
    }

    sb.bind_parsed_rows_best_effort({'events': [row], 'action_items': []},
                                   registry)

    assert row['_source_binding_reason'] == 'date_evidence_mismatch'
    assert not row.get('gmail_id')
    assert not row.get('source_email_id')


def test_quoted_reply_ambiguity_without_provider_ancestry_stays_fail_closed():
    emails = [
        {'gmail_id': 'root-message', 'threadId': 'thread-1',
         'subject': 'Family Fun School Kickoff Event', 'sender': 'School',
         'body': 'Family Fun School Kickoff Event Friday, September 18.'},
        {'gmail_id': 'reply-1', 'threadId': 'thread-1',
         'subject': 'Re: Family Fun School Kickoff Event', 'sender': 'Parent',
         'body': 'Quoted Family Fun School Kickoff Event Friday, September 18.'},
    ]
    registry = sb.build_registry(emails, 'parent@example.com',
                                 mailbox_user_id='mailbox-1')
    parsed = {'events': [{
        'title': 'Family Fun Kickoff', 'date': '2026-09-18',
        'source_kind': 'email', 'source_ref': registry.entries[0].source_ref,
        '_source_grouped_input': True,
        'source_evidence': {'identity': 'Family Fun School Kickoff Event',
                            'date': 'Friday, September 18'},
    }], 'action_items': []}
    with pytest.raises(sb.SourceBindingError,
                       match='does not identify one source'):
        sb.bind_parsed_rows(parsed, registry, require_groups=True)
    assert parsed['events'][0]['_source_binding_reason'] == 'ambiguous_source_identity'


def test_short_identity_can_use_exact_source_quote_to_bind_one_root():
    sentence = 'Moonlight Picnic is Friday, October 16, 2026 from 5:30pm-7:30pm.'
    emails = [
        {'gmail_id': 'picnic-1', 'subject': 'School notice',
         'sender': 'School', 'body': sentence},
        {'gmail_id': 'picnic-2', 'subject': 'Forwarded notice',
         'sender': 'Parent', 'body': 'Moonlight Picnic details are below.'},
    ]
    registry = sb.build_registry(emails, 'parent@example.com',
                                 mailbox_user_id='mailbox-1')
    source = next(e for e in registry.entries
                  if e.root_gmail_id == 'picnic-1')
    parsed = {'events': [{
        'title': 'Moonlight Picnic', 'date': '2026-10-16', 'time': '5:30 PM',
        'source_kind': 'email', 'source_ref': source.source_ref,
        'source_quote': sentence,
        'source_evidence': {
            'identity': 'Picnic',
            'date': 'Friday, October 16, 2026',
            'time': '5:30pm-7:30pm',
        },
    }], 'action_items': []}

    sb.bind_parsed_rows(parsed, registry)

    row = parsed['events'][0]
    assert row['gmail_id'] == 'picnic-1'
    assert row['source_evidence']['identity'] == sentence


def _short_identity_row(registry, source, *, identity='Moonlight Picnic',
                        quote=None, title='Moonlight Picnic',
                        date='2026-10-16', time='5:30 PM'):
    return {'title': title, 'date': date, 'time': time,
            'source_kind': 'email', 'source_ref': source.source_ref,
            'source_quote': quote or (
                'Moonlight Picnic is Friday, October 16, 2026 from '
                '5:30pm-7:30pm.'),
            'source_evidence': {
                'identity': identity,
                'date': 'Friday, October 16, 2026',
                'time': '5:30pm-7:30pm',
            }}


def test_short_identity_fallback_rejects_generic_identity():
    emails = [{'gmail_id': 'notice', 'subject': 'School notice',
               'sender': 'School',
               'body': 'Save the date for Moonlight Picnic on October 16.'}]
    registry = sb.build_registry(emails, 'parent@example.com',
                                 mailbox_user_id='mailbox-1')
    row = _short_identity_row(
        registry, registry.entries[0], identity='Save the date',
        title='Save the date')

    with pytest.raises(sb.SourceBindingError):
        sb.bind_parsed_rows({'events': [row], 'action_items': []}, registry)


def test_short_identity_fallback_rejects_unrelated_quote():
    emails = [{'gmail_id': 'notice', 'subject': 'School notice',
               'sender': 'School',
               'body': ('Starlight Concert is Friday, October 16, 2026 '
                        'from 5:30pm-7:30pm.') }]
    registry = sb.build_registry(emails, 'parent@example.com',
                                 mailbox_user_id='mailbox-1')
    row = _short_identity_row(
        registry, registry.entries[0],
        identity='Picnic',
        quote=('Starlight Concert is Friday, October 16, 2026 '
               'from 5:30pm-7:30pm.'))

    with pytest.raises(sb.SourceBindingError):
        sb.bind_parsed_rows({'events': [row], 'action_items': []}, registry)


def test_short_identity_fallback_rejects_missing_identity_with_valid_quote():
    registry = sb.build_registry([{
        'gmail_id': 'notice', 'subject': 'School notice', 'sender': 'School',
        'body': 'Moonlight Picnic is Friday, October 16, 2026 from 5:30pm-7:30pm.',
    }], 'parent@example.com', mailbox_user_id='mailbox-1')
    row = _short_identity_row(registry, registry.entries[0], identity='')

    with pytest.raises(sb.SourceBindingError):
        sb.bind_parsed_rows({'events': [row], 'action_items': []}, registry)


def test_short_identity_fallback_rejects_valid_quote_with_wrong_row_date():
    registry = sb.build_registry([{
        'gmail_id': 'notice', 'subject': 'School notice', 'sender': 'School',
        'body': 'Moonlight Picnic is Friday, October 16, 2026 from 5:30pm-7:30pm.',
    }], 'parent@example.com', mailbox_user_id='mailbox-1')
    row = _short_identity_row(registry, registry.entries[0], identity='Picnic',
                              date='2026-10-17')

    with pytest.raises(sb.SourceBindingError, match='date evidence'):
        sb.bind_parsed_rows({'events': [row], 'action_items': []}, registry)


def test_short_identity_fallback_rejects_quote_from_wrong_source_ref():
    emails = [
        {'gmail_id': 'selected', 'subject': 'Selected notice',
               'sender': 'School', 'body': 'Moonlight Picnic details are below.'},
        {'gmail_id': 'quoted', 'subject': 'Quoted notice', 'sender': 'School',
         'body': 'Moonlight Picnic is Friday, October 16, 2026 from 5:30pm-7:30pm.'},
    ]
    registry = sb.build_registry(emails, 'parent@example.com',
                                 mailbox_user_id='mailbox-1')
    row = _short_identity_row(registry, registry.entries[0], identity='Picnic')

    with pytest.raises(sb.SourceBindingError):
        sb.bind_parsed_rows({'events': [row], 'action_items': []}, registry)


def test_short_identity_fallback_rejects_quote_from_other_mailbox():
    emails = [
        {'gmail_id': 'selected', 'source_mailbox_user_id': 'mailbox-a',
         'subject': 'Selected notice', 'sender': 'School',
         'body': 'Moonlight Picnic details are below.'},
        {'gmail_id': 'quoted', 'source_mailbox_user_id': 'mailbox-b',
         'subject': 'Quoted notice', 'sender': 'School',
         'body': 'Moonlight Picnic is Friday, October 16, 2026 from 5:30pm-7:30pm.'},
    ]
    registry = sb.build_registry(emails, 'parent@example.com',
                                 mailbox_user_id='mailbox-a')
    source = next(e for e in registry.entries if e.root_gmail_id == 'selected')
    row = _short_identity_row(registry, source, identity='Picnic')

    with pytest.raises(sb.SourceBindingError):
        sb.bind_parsed_rows({'events': [row], 'action_items': []}, registry)


def test_short_identity_fallback_rejects_ambiguous_matching_roots():
    sentence = ('Moonlight Picnic is Friday, October 16, 2026 from '
                '5:30pm-7:30pm.')
    emails = [
        {'gmail_id': 'first', 'subject': 'First notice', 'sender': 'School',
         'body': sentence},
        {'gmail_id': 'second', 'subject': 'Second notice', 'sender': 'School',
         'body': sentence},
    ]
    registry = sb.build_registry(emails, 'parent@example.com',
                                 mailbox_user_id='mailbox-1')
    row = _short_identity_row(registry, registry.entries[0], identity='Picnic',
                              quote=sentence)

    with pytest.raises(sb.SourceBindingError, match='does not identify one source'):
        sb.bind_parsed_rows({'events': [row], 'action_items': []}, registry)


def test_short_identity_fallback_is_atomic_when_a_later_row_fails():
    registry = sb.build_registry([{
        'gmail_id': 'notice', 'subject': 'School notice', 'sender': 'School',
        'body': 'Moonlight Picnic is Friday, October 16, 2026 from 5:30pm-7:30pm.',
    }], 'parent@example.com', mailbox_user_id='mailbox-1')
    first = _short_identity_row(registry, registry.entries[0], identity='Picnic')
    second = _short_identity_row(registry, registry.entries[0],
                                 identity='Unknown', title='Unknown')
    parsed = {'events': [first, second], 'action_items': []}

    with pytest.raises(sb.SourceBindingError):
        sb.bind_parsed_rows(parsed, registry)

    assert first['source_evidence']['identity'] == 'Picnic'
    assert 'gmail_id' not in first
    assert 'source_email_id' not in first


def test_prompt_keeps_same_gmail_id_sources_from_two_mailboxes_distinct(
        monkeypatch):
    monkeypatch.delenv('DIGEST_CONTROLS_V2', raising=False)
    emails = [
        {'gmail_id': 'same-id', 'source_mailbox_user_id': 'mailbox-a',
         'subject': 'Blue notice', 'sender': 'School', 'body': 'Wear blue.'},
        {'gmail_id': 'same-id', 'source_mailbox_user_id': 'mailbox-b',
         'subject': 'Red notice', 'sender': 'School', 'body': 'Wear red.'},
    ]
    registry = sb.build_registry(emails, 'parent@example.com')
    prompt = od.build_oneshot_prompt(
        {'email': 'parent@example.com'}, [], emails, '2026-09-10',
        one_brain_override=True)
    assert registry.entries[0].source_ref in prompt
    assert registry.entries[1].source_ref in prompt


def test_controls_prompt_uses_opaque_source_refs_and_source_evidence(monkeypatch):
    monkeypatch.delenv('DIGEST_CONTROLS_V2', raising=False)
    prompt = od.build_oneshot_prompt(
        {'email': 'parent@example.com'}, [], _emails(), '2026-09-10',
        one_brain_override=True)
    registry = sb.build_registry(_emails(), 'parent@example.com')
    assert registry.entries[0].source_ref in prompt
    assert '"source_ref"' in prompt
    assert '"source_evidence"' in prompt
    assert 'gmail-root-1' not in prompt


@pytest.mark.parametrize('upgrade_flag', ['BRIEFING_UPGRADES_ENABLED',
                                           'BRIEFING_CHANGES_ENABLED'])
def test_state_update_schema_uses_numbers_when_source_refs_are_hidden(
        monkeypatch, upgrade_flag):
    monkeypatch.setenv('DIGEST_CONTROLS_V2', '0')
    monkeypatch.setenv(upgrade_flag, '1')
    allowlist = ('BRIEFING_UPGRADES_ALLOWLIST'
                 if upgrade_flag == 'BRIEFING_UPGRADES_ENABLED'
                 else 'BRIEFING_CHANGES_ALLOWLIST')
    monkeypatch.setenv(allowlist, 'parent@example.com')

    prompt = od.build_oneshot_prompt(
        {'email': 'parent@example.com'}, [], _emails(), '2026-09-10',
        one_brain_override=True)

    assert '"source_email_nums": [int]' in prompt
    assert '"source_refs": ["exact SOURCE ref"]' not in prompt


def test_state_update_schema_uses_refs_when_registry_is_exposed(monkeypatch):
    monkeypatch.delenv('DIGEST_CONTROLS_V2', raising=False)
    monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
    monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', 'parent@example.com')

    prompt = od.build_oneshot_prompt(
        {'email': 'parent@example.com'}, [], _emails(), '2026-09-10',
        one_brain_override=True)

    assert '"source_refs": ["exact SOURCE ref"]' in prompt
    assert '"source_email_nums": [int]' not in prompt


def test_normalize_retains_source_citation_privately(monkeypatch):
    monkeypatch.delenv('DIGEST_CONTROLS_V2', raising=False)
    row = od._normalize_parsed({'events': [{
        'title': 'School pictures', 'date': '2026-09-18',
        'source_kind': 'email', 'source_ref': 'osrc_example',
        'source_evidence': {'identity': 'SUMMARY:Picture Day'},
    }]}, [], one_brain=True)['events'][0]
    assert row['source_kind'] == 'email'
    assert row['source_ref'] == 'osrc_example'
    assert row['source_evidence']['identity'] == 'SUMMARY:Picture Day'


def test_memory_prompt_preserves_exact_mailbox_owner(monkeypatch):
    monkeypatch.delenv('DIGEST_CONTROLS_V2', raising=False)
    class DB:
        def get_open_action_items(self, *_args, **_kwargs):
            return [{'item_id': 'a1', 'task': 'Return form',
                     'source_email_id': 'gmail-1',
                     'source_subject': 'Forms',
                     'source_mailbox_user_id': 'mailbox-2'}]
        def get_week_ahead_events(self, *_args, **_kwargs): return []
        def get_dismissed_titles(self, *_args, **_kwargs): return []
        def get_digest_history(self, *_args, **_kwargs): return []
    block = od.build_remember_block(
        DB(), 'household-owner', 'parent@example.com', '2026-09-10')
    assert '"source_mailbox_user_id": "mailbox-2"' in block


def test_invalid_citation_gets_one_full_writer_correction(monkeypatch):
    registry = sb.build_registry(_emails(), 'parent@example.com')
    child = next(e for e in registry.entries if e.parent_ref)
    bad = {'events': [{'title': 'School pictures', 'date': '2026-09-18',
                       'source_kind': 'email'}], 'action_items': []}
    good = {'events': [], 'action_items': [], 'source_groups': [{
        'source_ref': child.source_ref,
        'events': [{
            'title': 'School pictures', 'date': '2026-09-18',
            'source_evidence': {'identity': 'SUMMARY:Picture Day',
                                'date': 'DTSTART:20260918'},
        }], 'action_items': []}]}
    response = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(good))])
    calls = []
    monkeypatch.setattr(od, '_messages_create',
                        lambda client, **kwargs: calls.append(kwargs) or response)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *args, **kwargs: None)

    parsed, used, used_data = od._normalize_and_bind_sources(
        bad, [], _emails(), {'email': 'parent@example.com'}, 'mailbox-user-1',
        object(), 'model', 'original prompt',
        SimpleNamespace(content=[SimpleNamespace(text=json.dumps(bad))]),
        'test', True)

    assert len(calls) == 1
    assert parsed['events'][0]['gmail_id'] == 'gmail-root-1'
    assert parsed['events'][0]['source_mailbox_user_id'] == 'mailbox-user-1'
    assert od.verified_source_update(parsed['events'][0]) == {
        'source_email_id': 'gmail-root-1',
        'source_subject': 'September information',
        'source_sender': 'School Office <office@example.org>',
        'source_mailbox_user_id': 'mailbox-user-1',
    }
    assert used is response
    assert used_data == bad


def test_normal_source_binding_keeps_verified_proof_without_correction(
        monkeypatch):
    emails = [{
        'gmail_id': 'picnic-1', 'subject': 'School notice', 'sender': 'School',
        'body': 'Moonlight Picnic is Friday, October 16, 2026 from 5:30pm-7:30pm.',
    }]
    registry = sb.build_registry(emails, 'parent@example.com',
                                 mailbox_user_id='mailbox-user-1')
    source = registry.entries[0]
    data = {'events': [], 'action_items': [], 'source_groups': [{
        'source_ref': source.source_ref,
        'events': [{
            'title': 'Moonlight Picnic', 'date': '2026-10-16',
            'time': '5:30 PM', 'source_quote': (
                'Moonlight Picnic is Friday, October 16, 2026 '
                'from 5:30pm-7:30pm.'),
            'source_evidence': {
                'identity': 'Picnic',
                'date': 'Friday, October 16, 2026',
                'time': '5:30pm-7:30pm',
            },
        }],
        'action_items': [],
    }]}
    response = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(data))])
    calls = []
    monkeypatch.setattr(od, '_messages_create',
                        lambda client, **kwargs: calls.append(kwargs))
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *args, **kwargs: None)

    parsed, used, used_data = od._normalize_and_bind_sources(
        data, [], emails, {'email': 'parent@example.com'},
        'mailbox-user-1', object(), 'model', 'original prompt', response,
        'test', True)

    assert calls == []
    assert used is response
    assert used_data['events'][0]['title'] == 'Moonlight Picnic'
    assert od.verified_source_update(parsed['events'][0]) == {
        'source_email_id': 'picnic-1',
        'source_subject': 'School notice',
        'source_sender': 'School',
        'source_mailbox_user_id': 'mailbox-user-1',
    }


def test_memory_writer_retries_inexact_email_quote_without_changing_item(
        monkeypatch):
    emails = [{
        'gmail_id': 'picnic-memory', 'subject': 'School notice',
        'sender': 'School', 'source_mailbox_user_id': 'mailbox-user-1',
        'body': 'Moonlight Picnic is Friday, October 16, 2026.',
    }]
    source = sb.build_registry(
        emails, 'parent@example.com', mailbox_user_id='mailbox-user-1').entries[0]
    event = {
        'title': 'Moonlight Picnic', 'date': '2026-10-16',
        'source_evidence': {
            'identity': 'Moonlight Picnic is Friday',
            'date': 'October 16, 2026',
        },
    }
    bad = {'events': [], 'action_items': [], 'source_groups': [{
        'source_ref': source.source_ref,
        'events': [dict(event, source_quote='Moonlight Picnic happens Friday')],
        'action_items': [],
    }]}
    good = {'events': [], 'action_items': [], 'source_groups': [{
        'source_ref': source.source_ref,
        'events': [dict(event, source_quote=(
            'Moonlight Picnic is Friday, October 16, 2026.'))],
        'action_items': [],
    }]}
    retry = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(good))])
    calls = []
    monkeypatch.setattr(od, '_messages_create',
                        lambda _client, **kwargs: calls.append(kwargs) or retry)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_args, **_kwargs: None)

    parsed, used, _ = od._normalize_and_bind_sources(
        bad, [], emails, {'email': 'parent@example.com'}, 'mailbox-user-1',
        object(), 'model', 'original prompt',
        SimpleNamespace(content=[SimpleNamespace(text=json.dumps(bad))]),
        'test', True, memory_snapshot={
            'owner_id': 'mailbox-user-1', 'facts': [],
            'manifest': {'supplied_refs': []},
        })

    assert len(calls) == 1
    assert used is retry
    assert parsed['events'][0]['source_quote'] == (
        'Moonlight Picnic is Friday, October 16, 2026.')


def test_grouped_rsvp_binding_keeps_deadline_but_rejects_true_mismatch(
        monkeypatch):
    emails = [{
        'gmail_id': 'picnic-2', 'subject': 'Family bulletin',
        'sender': 'School',
        'body': 'Moonlight Picnic is Saturday, September 26, 2026. '
                'RSVP by Tuesday, September 22.',
    }]
    source = sb.build_registry(
        emails, 'parent@example.com', mailbox_user_id='mailbox-user-2').entries[0]
    data = {'events': [], 'action_items': [], 'source_groups': [{
        'source_ref': source.source_ref,
        'events': [{
            'title': 'Moonlight Picnic', 'date': '2026-09-26',
            'source_evidence': {
                'identity': 'Moonlight Picnic is Saturday, September 26',
                'date': 'Saturday, September 26, 2026',
            },
            'source_quote': 'Moonlight Picnic is Saturday, September 26, 2026.',
        }],
        'action_items': [{
            'task': 'RSVP for Moonlight Picnic', 'deadline': '2026-09-22',
            'description': 'RSVP deadline for Saturday Moonlight Picnic.',
            'related_event_title': 'Moonlight Picnic',
            'related_event_date': '2026-09-26',
            'source_evidence': {
                'identity': 'RSVP by Tuesday, September 22',
                'date': 'Tuesday, September 22',
            },
            'source_quote': 'RSVP by Tuesday, September 22.',
        }],
    }]}
    response = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(data))])
    monkeypatch.setattr(od, '_messages_create', lambda *_a, **_k: None)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_a, **_k: None)

    parsed, _used, _used_data = od._normalize_and_bind_sources(
        data, [], emails, {'email': 'parent@example.com'}, 'mailbox-user-2',
        object(), 'model', 'prompt', response, 'test', True)

    action = parsed['action_items'][0]
    assert od.verified_source_update(parsed['events'][0]) == {
        'source_email_id': 'picnic-2', 'source_subject': 'Family bulletin',
        'source_sender': 'School',
        'source_mailbox_user_id': 'mailbox-user-2',
    }
    assert od.verified_source_update(action) == {
        'source_email_id': 'picnic-2', 'source_subject': 'Family bulletin',
        'source_sender': 'School',
        'source_mailbox_user_id': 'mailbox-user-2',
    }
    assert action['deadline'] == '2026-09-22'
    assert od.weekday_mismatch_findings(parsed) == []

    action['description'] = 'RSVP deadline for Monday Moonlight Picnic.'
    assert len(od.weekday_mismatch_findings(parsed)) == 1


def test_source_correction_reorders_only_proven_metadata(monkeypatch):
    emails = [
        {'gmail_id': 'gmail-picture', 'subject': 'Picture notice',
         'sender': 'School', 'body': 'Picture Day is 2026-09-18.'},
        {'gmail_id': 'gmail-field', 'subject': 'Field notice',
         'sender': 'School', 'body': 'Field Day is 2026-09-19.'},
    ]
    registry = sb.build_registry(emails, 'parent@example.com')
    bad = {'events': [
        {'title': 'Picture Day', 'date': '2026-09-18', 'source_kind': 'email'},
        {'title': 'Field Day', 'date': '2026-09-19', 'source_kind': 'email'},
    ], 'action_items': []}
    retry = {'source_groups': [
        {'source_ref': registry.entries[1].source_ref, 'events': [{
            'title': 'Field Day', 'date': '2026-09-19',
            'source_evidence': {'identity': 'Field Day', 'date': '2026-09-19'}}]},
        {'source_ref': registry.entries[0].source_ref, 'events': [{
            'title': 'Picture Day', 'date': '2026-09-18',
            'source_evidence': {'identity': 'Picture Day', 'date': '2026-09-18'}}]},
    ]}
    first = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(bad))])
    corrected = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(retry))])
    monkeypatch.setattr(od, '_messages_create', lambda *_a, **_k: corrected)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_a, **_k: None)
    parsed, _, _ = od._normalize_and_bind_sources(
        bad, [], emails, {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt', first, 'test', True)
    assert [row['title'] for row in parsed['events']] == [
        'Picture Day', 'Field Day']
    assert [row['source_email_id'] for row in parsed['events']] == [
        'gmail-picture', 'gmail-field']


@pytest.mark.parametrize('claims', [
    {'source_email_id': 'abcdef1234567890'},
    {'source_mailbox_user_id': 'untrusted-mailbox'},
    {'source_email_id': 'abcdef1234567890',
     'source_mailbox_user_id': 'untrusted-mailbox'},
])
def test_correction_replaces_source_claims_without_rewriting_facts(
        monkeypatch, claims):
    import day_highlights as dh

    emails = [{'gmail_id': 'gmail-picture', 'subject': 'Picture notice',
               'sender': 'School', 'body': 'Picture Day is 2026-09-18.'}]
    entry = sb.build_registry(emails, 'parent@example.com').entries[0]
    facts = {'title': 'Picture Day', 'date': '2026-09-18', 'child': 'Alex',
             'description': 'Bring the form', 'location': 'School hall',
             'item_id': 'original-item',
             'day_highlight': {'category': 'one_time_event',
                               'as_of': '2026-09-18', 'confidence': 'high',
                               'evidence_quote': 'Picture Day'}}
    original = {'events': [{**facts, 'source_kind': 'email', **claims}],
                'action_items': [],
                'state_updates': [{'kind': 'event', 'item_id': 'original-item',
                                   'source_refs': [entry.source_ref]}]}
    corrected = {'source_groups': [{'source_ref': entry.source_ref,
                                    'events': [{**facts, 'source_evidence': {
                                        'identity': 'Picture Day',
                                        'date': '2026-09-18'}}]}],
                 'action_items': [], 'state_updates': []}
    first = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(original))])
    retry = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(corrected))])
    monkeypatch.setattr(od, '_messages_create', lambda *_a, **_k: retry)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_a, **_k: None)
    with dh.preview_diagnostics() as collector:
        parsed, _, data = od._normalize_and_bind_sources(
            original, [{'name': 'Alex'}], emails,
            {'email': 'parent@example.com'}, 'mailbox-1', object(),
            'model', 'prompt', first, 'test', True)
        diagnostics = dh.preview_diagnostics_payload(collector)
    row = parsed['events'][0]
    assert row['title'] == 'Picture Day' and row['date'] == '2026-09-18'
    assert row['child'] == 'Alex' and row['description'] == 'Bring the form'
    assert row['location'] == 'School hall'
    assert row['_state_item_id'] == 'original-item'
    assert row['day_highlight'] == facts['day_highlight']
    assert row['source_email_id'] == 'gmail-picture'
    assert row['source_mailbox_user_id'] == 'mailbox-1'
    assert not row['_source_email_id_claim']
    assert not row['_source_mailbox_user_id_claim']
    assert od.verified_source_update(row)
    assert parsed['_state_updates'][0]['source_email_ids'] == ['gmail-picture']
    assert parsed['_state_updates'][0]['item_id'] == 'original-item'
    assert data == original
    assert diagnostics['stages']['post_binding_initial'] == {}
    assert diagnostics['stages']['post_binding_correction'] == {
        'tags': 1, 'invocations': 1}


def test_correction_preserves_originally_valid_sibling(monkeypatch):
    import day_highlights as dh

    emails = [
        {'gmail_id': 'gmail-a', 'subject': 'A notice', 'sender': 'School',
         'body': 'Picture Day is 2026-09-18.'},
        {'gmail_id': 'gmail-b', 'subject': 'B notice', 'sender': 'School',
         'body': 'Field Day is 2026-09-19.'},
    ]
    registry = sb.build_registry(emails, 'parent@example.com')
    original = {
        'events': [{'title': 'Picture Day', 'date': '2026-09-18',
                    'source_kind': 'email'}],
        'state_updates': [{'source_refs': [registry.entries[1].source_ref],
                           'kind': 'event'}],
        'source_groups': [{'source_ref': registry.entries[1].source_ref,
                           'events': [{'title': 'Field Day',
                                       'date': '2026-09-19',
                                       'source_evidence': {
                                           'identity': 'Field Day',
                                           'date': '2026-09-19'}}]}],
        'action_items': [],
    }
    retry = {
        'events': [{'title': 'Field Day', 'date': '2026-09-19',
                    'source_kind': 'email'}],
        'state_updates': [{'source_refs': [registry.entries[0].source_ref],
                           'kind': 'event'}],
        'source_groups': [{'source_ref': registry.entries[0].source_ref,
                           'events': [{'title': 'Picture Day',
                                       'date': '2026-09-18',
                                       'source_evidence': {
                                           'identity': 'Picture Day',
                                           'date': '2026-09-18'}}]}],
        'action_items': [],
    }
    first = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(original))])
    corrected = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(retry))])
    monkeypatch.setattr(od, '_messages_create', lambda *_a, **_k: corrected)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_a, **_k: None)
    with dh.preview_diagnostics() as collector:
        parsed, _, used_data = od._normalize_and_bind_sources(
            original, [], emails, {'email': 'parent@example.com'}, 'mailbox-1',
            object(), 'model', 'prompt', first, 'test', True)
        diagnostics = dh.preview_diagnostics_payload(collector)
    rows = {row['title']: row for row in parsed['events']}
    assert rows['Picture Day']['source_email_id'] == 'gmail-a'
    assert rows['Field Day']['source_email_id'] == 'gmail-b'
    assert parsed['_state_updates'][0]['source_email_ids'] == ['gmail-b']
    assert parsed['_state_updates'][0]['source_mailbox_user_ids'] == [
        'mailbox-1']
    assert used_data['source_groups'][0]['source_ref'] == registry.entries[1].source_ref
    assert diagnostics['stages']['post_binding_initial'] == {}
    assert diagnostics['stages']['post_binding_correction'] == {
        'tags': 0, 'invocations': 1}


def test_correction_duplicate_editorial_rows_rejects_source_transfer(monkeypatch):
    emails = [{'gmail_id': 'gmail-a', 'subject': 'A notice',
               'sender': 'School', 'body': 'Picture Day is 2026-09-18.'}]
    registry = sb.build_registry(emails, 'parent@example.com')
    original = {'events': [{'title': 'Picture Day', 'date': '2026-09-18',
                            'source_kind': 'email'}], 'action_items': []}
    retry = {'source_groups': [{'source_ref': registry.entries[0].source_ref,
                                'events': [
                                    {'title': 'Picture Day', 'date': '2026-09-18',
                                     'source_evidence': {
                                         'identity': 'Picture Day',
                                         'date': '2026-09-18'}},
                                    {'title': 'Picture Day', 'date': '2026-09-18',
                                     'source_evidence': {
                                         'identity': 'Picture Day',
                                         'date': '2026-09-18'}},
                                ]}], 'action_items': []}
    response = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(original))])
    corrected = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(retry))])
    monkeypatch.setattr(od, '_messages_create', lambda *_a, **_k: corrected)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_a, **_k: None)
    parsed, _, _ = od._normalize_and_bind_sources(
        original, [], emails, {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt', response, 'test', True)
    assert parsed['events'][0].get('source_email_id') == ''
    assert not parsed['events'][0].get('_source_binding_ref')


def test_correction_cannot_promote_memory_to_email(monkeypatch):
    emails = [{'gmail_id': 'gmail-a', 'subject': 'A notice',
               'sender': 'School', 'body': 'Picture Day is 2026-09-18.'}]
    registry = sb.build_registry(emails, 'parent@example.com')
    original = {'events': [{'title': 'Stored', 'date': '2026-09-18',
                            'source_kind': 'memory', 'item_id': 'stored-1'},
                           {'title': 'Picture Day', 'date': '2026-09-18',
                            'source_kind': 'email'}], 'action_items': []}
    retry = {'source_groups': [{'source_ref': registry.entries[0].source_ref,
                                'events': [{'title': 'Stored', 'date': '2026-09-18',
                                            'source_evidence': {
                                                'identity': 'Picture Day',
                                                'date': '2026-09-18'}}]}],
             'events': [{'title': 'Picture Day', 'date': '2026-09-18',
                         'source_kind': 'email'}], 'action_items': []}
    response = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(original))])
    corrected = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(retry))])
    monkeypatch.setattr(od, '_messages_create', lambda *_a, **_k: corrected)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_a, **_k: None)
    parsed, _, _ = od._normalize_and_bind_sources(
        original, [], emails, {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt', response, 'test', True)
    stored = next(row for row in parsed['events'] if row['title'] == 'Stored')
    assert stored['source_kind'] == 'memory'
    assert not stored.get('source_email_id')


@pytest.mark.parametrize('kind', ['text', 'calendar'])
def test_correction_cannot_promote_non_email_kind(monkeypatch, kind):
    emails = [{'gmail_id': 'gmail-a', 'subject': 'A notice',
               'sender': 'School', 'body': 'Picture Day is 2026-09-18.'}]
    registry = sb.build_registry(emails, 'parent@example.com')
    original = {'events': [{'title': 'Picture Day', 'date': '2026-09-18',
                            'source_kind': kind}], 'action_items': []}
    retry = {'source_groups': [{'source_ref': registry.entries[0].source_ref,
                                'events': [{'title': 'Picture Day',
                                            'date': '2026-09-18',
                                            'source_evidence': {
                                                'identity': 'Picture Day',
                                                'date': '2026-09-18'}}]}],
             'action_items': []}
    response = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(original))])
    corrected = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(retry))])
    monkeypatch.setattr(od, '_messages_create', lambda *_a, **_k: corrected)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_a, **_k: None)
    parsed, _, _ = od._normalize_and_bind_sources(
        original, [], emails, {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt', response, 'test', True)
    row = parsed['events'][0]
    assert row['source_kind'] == kind
    assert not row.get('source_email_id')


def test_corrected_source_survives_daily_checkpoint_reload(monkeypatch):
    emails = [{'gmail_id': 'gmail-a', 'subject': 'A notice',
               'sender': 'School', 'body': 'Picture Day is 2026-09-18.'}]
    registry = sb.build_registry(emails, 'parent@example.com')
    original = {'events': [{'title': 'Picture Day', 'date': '2026-09-18',
                            'source_kind': 'email'}], 'action_items': []}
    corrected = {'source_groups': [{'source_ref': registry.entries[0].source_ref,
                                    'events': [{'title': 'Picture Day',
                                                'date': '2026-09-18',
                                                'source_evidence': {
                                                    'identity': 'Picture Day',
                                                    'date': '2026-09-18'}}]}],
                 'action_items': []}
    first = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(original))])
    retry = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(corrected))])
    calls = iter([first, retry])
    call_count = []
    monkeypatch.setattr(od, '_messages_create',
                        lambda *_a, **_k: call_count.append(1) or next(calls))
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_a, **_k: None)

    class Checkpoint:
        def __init__(self):
            self.payload = None

        def load(self, stage, _inputs):
            assert stage == 'writer-daily'
            return json.loads(json.dumps(self.payload)) if self.payload else None

        def save(self, stage, _inputs, payload):
            assert stage == 'writer-daily'
            self.payload = json.loads(json.dumps(payload))

    checkpoint = Checkpoint()
    first_out, _, first_data, _ = od._brief_daily(
        {'email': 'parent@example.com'}, [], emails, '2026-09-18', object(),
        'model', 'mailbox-1', '', 'test', one_brain=True,
        checkpoint_context=checkpoint)
    assert first_data == original
    assert od.verified_source_update(first_out['events'][0])
    import oneshot_source_binding as binding
    binding._ARCHIVE_SNAPSHOTS.clear()

    out, response, data, used_lean = od._brief_daily(
        {'email': 'parent@example.com'}, [], emails, '2026-09-18',
        object(), 'model', 'mailbox-1', '', 'test', one_brain=True,
        checkpoint_context=checkpoint)
    assert response is None and data == first_data and used_lean is False
    assert od.verified_source_update(out['events'][0])
    assert out['events'][0].get('_source_archive_token') in \
        binding._ARCHIVE_SNAPSHOTS
    assert len(call_count) == 2


def test_malformed_source_correction_still_ships_the_letter(monkeypatch):
    bad = {'events': [{'title': 'School pictures', 'source_kind': 'email'}],
           'action_items': []}
    retry = SimpleNamespace(content=[SimpleNamespace(text='not JSON')])
    monkeypatch.setattr(od, '_messages_create', lambda _client, **_kwargs: retry)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_args, **_kwargs: None)

    parsed, _, _ = od._normalize_and_bind_sources(
        bad, [], _emails(), {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt',
        SimpleNamespace(content=[SimpleNamespace(text=json.dumps(bad))]),
        'test', True)

    assert parsed['events'][0]['title'] == 'School pictures'


def test_source_correction_that_drops_rows_still_ships_the_original_letter(
        monkeypatch):
    bad = {'events': [{'title': 'Picture Day', 'source_kind': 'email'}],
           'action_items': []}
    correction = {'events': [], 'action_items': []}
    response = SimpleNamespace(content=[SimpleNamespace(
        text=json.dumps(correction))])
    monkeypatch.setattr(od, '_messages_create', lambda _client, **_kwargs: response)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_args, **_kwargs: None)

    parsed, _, _ = od._normalize_and_bind_sources(
        bad, [], _emails(), {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt',
        SimpleNamespace(content=[SimpleNamespace(text=json.dumps(bad))]),
        'test', True)

    assert parsed['events'][0]['title'] == 'Picture Day'


def test_failed_source_correction_salvages_valid_email_rows_in_mixed_letter(
        monkeypatch):
    emails = [{
        'gmail_id': 'gmail-root-1',
        'subject': 'September information',
        'sender': 'School Office <office@example.org>',
        'body': 'Picture Day is on 2026-09-18.',
    }]
    registry = sb.build_registry(emails, 'parent@example.com')
    root = next(entry for entry in registry.entries if not entry.parent_ref)
    bad = {
        'events': [{
            'title': 'Stored event', 'source_kind': 'memory',
            'item_id': 'missing-memory-id', 'source_email_id': 'missing-source',
        }],
        'action_items': [],
        'source_groups': [{
            'source_ref': root.source_ref,
            'events': [{
                'title': 'School pictures', 'date': '2026-09-18',
                'source_evidence': {
                    'identity': 'Picture Day',
                    'date': '2026-09-18',
                },
            }],
            'action_items': [],
        }],
    }
    response = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(bad))])
    monkeypatch.setattr(od, '_messages_create',
                        lambda _client, **_kwargs: response)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_args, **_kwargs: None)

    parsed, _, _ = od._normalize_and_bind_sources(
        bad, [], emails, {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt', response, 'test', True)

    valid = next(row for row in parsed['events']
                 if row['title'] == 'School pictures')
    invalid = next(row for row in parsed['events']
                   if row['title'] == 'Stored event')
    assert valid['gmail_id'] == 'gmail-root-1'
    assert valid['source_email_id'] == 'gmail-root-1'
    assert valid['_source_binding_ref'] == root.source_ref
    assert valid['_source_quote_proof'] is od._SOURCE_QUOTE_PROOF
    assert not invalid.get('gmail_id')
    assert not invalid.get('_source_binding_ref')


def test_malformed_group_salvage_preserves_valid_sibling_proof(
        monkeypatch):
    emails = [{
        'gmail_id': 'gmail-root-1',
        'subject': 'September information',
        'sender': 'School Office <office@example.org>',
        'body': 'Picture Day is on 2026-09-18.',
    }]
    root = sb.build_registry(emails, 'parent@example.com').entries[0]
    data = {
        'events': [], 'action_items': [],
        'source_groups': [
            {
                'source_ref': root.source_ref,
                'events': [{
                    'title': 'School pictures', 'date': '2026-09-18',
                    'source_evidence': {
                        'identity': 'Picture Day',
                        'date': '2026-09-18',
                    },
                }],
                'action_items': [],
            },
            {
                'source_ref': root.source_ref,
                # A malformed sibling group must not make the valid group
                # lose its exact source proof.
                'events': {
                    'title': 'Unproven editorial row',
                    'date': '2026-09-19',
                },
                'action_items': [],
            },
        ],
    }
    response = SimpleNamespace(content=[SimpleNamespace(
        text=json.dumps(data))])
    calls = []
    monkeypatch.setattr(od, '_messages_create',
                        lambda *_args, **_kwargs: calls.append(True))
    monkeypatch.setattr(od, '_log_oneshot_call',
                        lambda *_args, **_kwargs: None)

    parsed, _, used_data = od._normalize_and_bind_sources(
        data, [], emails, {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt', response, 'test', True)

    valid = next(row for row in parsed['events']
                 if row['title'] == 'School pictures')
    unproven = next(row for row in parsed['events']
                    if row['title'] == 'Unproven editorial row')
    assert valid['source_email_id'] == 'gmail-root-1'
    assert valid['_source_binding_ref'] == root.source_ref
    assert valid['_source_quote_proof'] is od._SOURCE_QUOTE_PROOF
    assert unproven.get('source_email_id') == ''
    assert unproven.get('_source_binding_ref') is None
    assert unproven.get('_source_quote_proof') is None
    assert not unproven.get('_source_grouped_input')
    assert not unproven.get('source_ref')
    assert not unproven.get('_source_binding_reason')
    assert unproven.get('source_kind') == ''
    assert used_data['events'][0]['_source_grouped_input'] is True
    assert used_data['events'][1].get('_source_grouped_input') is not True
    assert calls == []


def test_malformed_group_salvage_strips_forged_binding_markers(
        monkeypatch):
    emails = [{
        'gmail_id': '1a23456789abc001',
        'subject': 'September information',
        'sender': 'School Office <office@example.org>',
        'body': 'Picture Day is on 2026-09-18.',
    }]
    root = sb.build_registry(emails, 'parent@example.com',
                             mailbox_user_id='mailbox-1').entries[0]
    forged = {
        'title': 'Forged source row', 'date': '2026-09-18',
        'source_kind': 'email', 'source_ref': root.source_ref,
        '_source_grouped_input': True,
        '_source_binding_ref': root.source_ref,
        '_source_quote_proof': od._SOURCE_QUOTE_PROOF,
        'source_evidence': {'identity': 'Picture Day',
                            'date': '2026-09-18'},
    }
    data = {
        'events': [
            forged,
            {'title': 'Text reminder', 'date': '2026-09-19',
             'source_kind': 'sms', 'source_ref': root.source_ref,
             '_source_grouped_input': True},
            {'title': 'Calendar closure', 'date': '2026-09-20',
             'source_kind': 'calendar', 'source_ref': root.source_ref,
             '_source_grouped_input': True},
            {'title': 'Stored memory', 'date': '2026-09-21',
             'source_kind': 'memory', 'source_ref': root.source_ref,
             '_source_grouped_input': True},
        ],
        'action_items': [],
        'source_groups': [{
            'source_ref': root.source_ref,
            'events': [{
                'title': 'Valid picture day', 'date': '2026-09-18',
                'source_evidence': {'identity': 'Picture Day',
                                    'date': '2026-09-18'},
            }],
            'action_items': [],
        }, {
            'source_ref': root.source_ref,
            'events': forged,
            'action_items': [],
        }],
    }
    original = json.loads(json.dumps(data))
    response = SimpleNamespace(content=[SimpleNamespace(
        text=json.dumps(data))])
    calls = []
    monkeypatch.setattr(od, '_messages_create',
                        lambda *_args, **_kwargs: calls.append(True))
    monkeypatch.setattr(od, '_log_oneshot_call',
                        lambda *_args, **_kwargs: None)

    parsed, _, _ = od._normalize_and_bind_sources(
        data, [], emails, {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt', response, 'test', True)

    valid = next(row for row in parsed['events']
                 if row['title'] == 'Valid picture day')
    assert valid['gmail_id'] == '1a23456789abc001'
    assert valid['source_mailbox_user_id'] == 'mailbox-1'
    assert valid['_source_quote_proof'] is od._SOURCE_QUOTE_PROOF
    forged_rows = [row for row in parsed['events']
                   if row['title'] == 'Forged source row']
    assert len(forged_rows) == 2
    for row in forged_rows:
        assert row['source_kind'] == 'email'
        assert not row.get('source_ref')
        assert not row.get('_source_grouped_input')
        assert not row.get('_source_binding_ref')
        assert not row.get('_source_quote_proof')
        assert row.get('_source_binding_reason') == 'missing_source_group'
        assert not row.get('source_email_id')
    for kind in ('sms', 'calendar', 'memory'):
        row = next(row for row in parsed['events']
                   if row['source_kind'] == kind)
        assert row.get('source_ref') == root.source_ref
        assert not row.get('_source_grouped_input')
    assert data == original
    assert calls == []


def test_nonlist_groups_do_not_let_top_level_email_marker_bypass_binding(
        monkeypatch):
    emails = [{
        'gmail_id': '1a23456789abc001',
        'subject': 'September information',
        'sender': 'School Office <office@example.org>',
        'body': 'Picture Day is on 2026-09-18.',
    }]
    root = sb.build_registry(emails, 'parent@example.com',
                             mailbox_user_id='mailbox-1').entries[0]
    row = {
        'title': 'Forged top-level source', 'date': '2026-09-18',
        'source_kind': 'email', 'source_ref': root.source_ref,
        '_source_grouped_input': True,
        'source_evidence': {'identity': 'Picture Day',
                            'date': '2026-09-18'},
    }
    data = {'events': [row], 'action_items': [],
            'source_groups': 'malformed-shape'}
    original = json.loads(json.dumps(data))
    response = SimpleNamespace(content=[SimpleNamespace(
        text=json.dumps(data))])
    calls = []
    monkeypatch.setattr(od, '_messages_create',
                        lambda *_args, **_kwargs: calls.append(True))

    parsed, _, _ = od._normalize_and_bind_sources(
        data, [], emails, {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt', response, 'test', True)

    saved = parsed['events'][0]
    assert saved['source_kind'] == 'email'
    assert not saved.get('source_ref')
    assert not saved.get('_source_grouped_input')
    assert not saved.get('source_email_id')
    assert saved.get('_source_binding_reason') == 'missing_source_group'
    assert data == original
    assert calls == []


@pytest.mark.parametrize('failure', ['provider', 'invalid_json', 'drop_rows',
                                    'retry_binding'])
def test_mixed_fallback_salvages_email_source_for_each_correction_failure(
        monkeypatch, failure):
    emails = [{'gmail_id': 'gmail-root-1', 'subject': 'September information',
               'sender': 'School Office <office@example.org>',
               'body': 'Picture Day is on 2026-09-18.'}]
    registry = sb.build_registry(emails, 'parent@example.com')
    root = registry.entries[0]
    bad = {'events': [
        {'title': 'Stored event', 'source_kind': 'memory',
         'item_id': 'missing-memory-id', 'source_email_id': 'missing-source'},
    ], 'action_items': [], 'source_groups': [{
        'source_ref': root.source_ref,
        'events': [{'title': 'School pictures', 'date': '2026-09-18',
                    'source_evidence': {'identity': 'Picture Day',
                                        'date': '2026-09-18'}}],
        'action_items': [],
    }]}
    if failure == 'invalid_json':
        response = SimpleNamespace(content=[SimpleNamespace(text='not JSON')])
    elif failure == 'drop_rows':
        response = SimpleNamespace(content=[SimpleNamespace(
            text=json.dumps({'events': [], 'action_items': []}))])
    else:
        response = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(bad))])

    def create(_client, **_kwargs):
        if failure == 'provider':
            raise RuntimeError('provider unavailable')
        return response

    monkeypatch.setattr(od, '_messages_create', create)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_args, **_kwargs: None)
    parsed, _, _ = od._normalize_and_bind_sources(
        bad, [], emails, {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt', response, 'test', True)
    valid = next(row for row in parsed['events']
                 if row['title'] == 'School pictures')
    assert valid['source_email_id'] == 'gmail-root-1'
    assert valid['_source_quote_proof'] is od._SOURCE_QUOTE_PROOF
    invalid = next(row for row in parsed['events']
                   if row['title'] == 'Stored event')
    assert not invalid.get('source_email_id')


@pytest.mark.parametrize('invalid_case', ['unknown_ref', 'wrong_quote',
                                          'ambiguous_quote'])
def test_mixed_fallback_persists_good_source_and_renders_see_email(
        monkeypatch, temp_db, invalid_case):
    monkeypatch.setenv('SECRET_KEY', 'source-fallback-test-secret')
    emails = [
        {'gmail_id': '1a23456789abc001', 'subject': 'Good notice',
         'sender': 'School <school@example.org>',
         'body': 'Good event is on 2026-09-18.'},
    ]
    if invalid_case == 'ambiguous_quote':
        emails.extend([
            {'gmail_id': '1a23456789abc002', 'subject': 'Shared notice',
                 'sender': 'School <school@example.org>',
                 'body': 'Ambiguous event details for Casey on 2026-09-18.'},
            {'gmail_id': '1a23456789abc003', 'subject': 'Shared notice',
                 'sender': 'School <school@example.org>',
                 'body': 'Ambiguous event details for Riley on 2026-09-18.'},
        ])
    registry = sb.build_registry(emails, 'parent@example.com')
    good = next(entry for entry in registry.entries
                if entry.root_gmail_id == '1a23456789abc001')
    bad_ref = ('osrc_missing' if invalid_case == 'unknown_ref' else
               next(entry for entry in registry.entries
                    if entry.root_gmail_id != '1a23456789abc001').source_ref
               if invalid_case == 'ambiguous_quote' else good.source_ref)
    bad_evidence = ({'identity': 'Ambiguous event details',
                     'date': '2026-09-18'}
                    if invalid_case == 'ambiguous_quote' else
                    {'identity': 'Wrong words absent from source'}
                    if invalid_case == 'wrong_quote' else
                    {'identity': 'Bad item'})
    bad = {'events': [], 'action_items': [], 'source_groups': [
        {'source_ref': good.source_ref, 'events': [{
            'title': 'Good event', 'date': '2026-09-18',
            'child': 'Casey',
            'source_evidence': {'identity': 'Good event',
                                'date': '2026-09-18'},
        }], 'action_items': []},
        {'source_ref': bad_ref, 'events': [{
            'title': 'Bad item', 'date': '2026-09-18', 'child': 'Casey',
            'source_evidence': bad_evidence,
        }], 'action_items': []},
    ]}
    response = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(bad))])
    monkeypatch.setattr(od, '_messages_create',
                        lambda _client, **_kwargs: response)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_args, **_kwargs: None)
    user_id = temp_db.create_user('parent@example.com', 'google-parent')
    parsed, _, _ = od._normalize_and_bind_sources(
        bad, [{'name': 'Casey'}], emails, {'email': 'parent@example.com'}, user_id,
        object(), 'model', 'prompt', response, 'test', True)

    good_row = next(row for row in parsed['events']
                    if row['title'] == 'Good event')
    bad_row = next(row for row in parsed['events']
                   if row['title'] == 'Bad item')
    assert good_row['source_email_id'] == '1a23456789abc001'
    assert good_row['_source_quote_proof'] is od._SOURCE_QUOTE_PROOF
    assert not bad_row.get('source_email_id')
    assert not bad_row.get('_source_quote_proof')

    temp_db.add_pending_event('good-event', 'Good event', '2026-09-18',
                              user_id=user_id, child_name='Casey')
    persisted = od.persist_one_brain_letter(
        temp_db, user_id, parsed, 'https://dailynest.io')['events']
    saved = next(row for row in persisted if row['title'] == 'Good event')
    assert saved['event_id'] == 'good-event'
    assert saved['source_email_id'] == '1a23456789abc001'
    assert temp_db.get_pending_event('good-event')['source_email_id'] == (
        '1a23456789abc001')
    assert not next(row for row in persisted if row['title'] == 'Bad item').get(
        'source_email_id')
    url = DigestSender(None, 'https://dailynest.io', temp_db,
                       user_id=user_id)._v2_source_url(
                           saved['gmail_id'], item=saved)
    assert '/email/item/event/' in url
    assert 's=1a23456789abc001' in url


def test_uncorrectable_citation_still_ships_the_letter(monkeypatch):
    emails = [
        {'gmail_id': 'g1', 'subject': 'Weekly update', 'sender': 'School',
         'body': 'Picture Day is coming soon.'},
        {'gmail_id': 'g2', 'subject': 'Weekly update', 'sender': 'School',
         'body': 'Picture Day is coming soon.'},
    ]
    registry = sb.build_registry(emails, 'u1')
    bad = {'events': [], 'action_items': [], 'source_groups': [{
        'source_ref': registry.entries[1].source_ref,
        'events': [{'title': 'Picture Day',
                    'source_evidence': {'identity': 'Picture Day'}}],
        'action_items': [],
    }]}
    response = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(bad))])
    calls = []
    monkeypatch.setattr(od, '_messages_create',
                        lambda client, **kwargs: calls.append(kwargs) or response)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *args, **kwargs: None)

    parsed, _, _ = od._normalize_and_bind_sources(
        bad, [], emails, {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt',
        SimpleNamespace(content=[SimpleNamespace(text=json.dumps(bad))]),
        'test', True)

    assert len(calls) == 1
    assert parsed['events'][0]['title'] == 'Picture Day'
    assert not parsed['events'][0].get('gmail_id')
    assert not parsed['events'][0].get('_source_binding_ref')


def test_ship_without_proven_links_logs_and_returns_parsed(capsys):
    parsed = {'events': [{'title': 'School pictures'}], 'action_items': []}
    result = od._ship_without_proven_links(
        parsed, sb.SourceBindingError('test error'))
    assert result is parsed
    out = capsys.readouterr().out
    assert '[oneshot] source-bind: shipping letter without proven links:' in out
    assert 'test error' in out


def test_source_group_transport_stamps_group_ref_on_each_row():
    grouped = {'events': [], 'action_items': [], 'source_groups': [{
        'source_ref': 'osrc_one',
        'events': [{'title': 'Picture Day'}],
        'action_items': [{'task': 'Return form'}],
    }]}
    expanded = sb.expand_source_groups(grouped)
    assert expanded['events'][0]['source_ref'] == 'osrc_one'
    assert expanded['events'][0]['source_kind'] == 'email'
    assert expanded['action_items'][0]['source_ref'] == 'osrc_one'


def test_source_group_duplicate_coalescing_keeps_richer_original_row():
    data = {
        'events': [{
            'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
            'description': 'Campus event', 'source_kind': 'email',
            'source_ref': 'osrc-home', 'related_event_date': '2026-09-26',
        }],
        'action_items': [{
            'task': 'RSVP for Homecoming', 'deadline': '2026-09-22',
            'child': 'Jack', 'description': 'RSVP deadline',
            'source_kind': 'email', 'source_ref': 'osrc-home',
            'related_event_title': 'Homecoming',
        }],
        'source_groups': [{
            'source_ref': 'osrc-home',
            'events': [{
                'title': 'Homecoming', 'date': '2026-09-26',
                'child': 'Jack', 'description': 'Campus event',
            }],
            'action_items': [{
                'task': 'RSVP for Homecoming', 'deadline': '2026-09-22',
                'child': 'Jack', 'description': 'RSVP deadline',
            }],
        }],
    }

    merged = sb.coalesce_source_group_duplicates(sb.expand_source_groups(data))

    assert len(merged['events']) == 1
    assert len(merged['action_items']) == 1
    assert merged['events'][0]['_source_grouped_input'] is True
    assert merged['events'][0]['related_event_date'] == '2026-09-26'
    assert merged['action_items'][0]['related_event_title'] == 'Homecoming'


def test_source_group_duplicate_coalescing_does_not_merge_distinct_rows():
    data = {
        'events': [{
            'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
            'description': 'Campus event', 'source_kind': 'email',
            'source_ref': 'osrc-home',
        }, {
            'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
            'description': 'Volunteer shift', 'source_kind': 'email',
            'source_ref': 'osrc-home',
        }, {
            'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
            'description': 'Campus event', 'source_kind': 'email',
            'source_ref': 'osrc-other',
        }],
        'action_items': [],
    }

    merged = sb.coalesce_source_group_duplicates(data)

    assert len(merged['events']) == 3


def test_source_correction_coalesces_duplicate_top_level_and_grouped_rows(
        monkeypatch):
    emails = _emails()
    entry = next(entry for entry in sb.build_registry(
        emails, 'parent@example.com').entries if entry.parent_ref)
    original = {
        'events': [{
            'title': 'School pictures', 'date': '2026-09-18',
            'source_kind': 'email', 'source_ref': entry.source_ref,
            'source_evidence': {'identity': 'SUMMARY:Picture Day',
                                'date': 'DTSTART:20260918'},
        }],
        'action_items': [],
        'source_groups': [{
            'source_ref': entry.source_ref,
            'events': [{
                'title': 'School pictures', 'date': '2026-09-18',
                'source_evidence': {'identity': 'SUMMARY:Picture Day',
                                    'date': 'DTSTART:20260918'},
            }],
            'action_items': [],
        }],
    }
    corrected = {
        'events': [], 'action_items': [],
        'source_groups': [{
            'source_ref': entry.source_ref,
            'events': [{
                'title': 'School pictures', 'date': '2026-09-18',
                'source_evidence': {'identity': 'SUMMARY:Picture Day',
                                    'date': 'DTSTART:20260918'},
            }],
            'action_items': [],
        }],
    }
    corrected_response = SimpleNamespace(
        content=[SimpleNamespace(text=json.dumps(corrected))])
    monkeypatch.setattr(od, '_messages_create',
                        lambda *_args, **_kwargs: corrected_response)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_args, **_kwargs: None)

    first_response = SimpleNamespace(
        content=[SimpleNamespace(text=json.dumps(original))])
    parsed, used, _ = od._normalize_and_bind_sources(
        original, [], emails, {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt',
        first_response,
        'test', True)

    assert used is first_response
    assert len(parsed['events']) == 1
    assert parsed['events'][0]['_source_binding_ref'] == entry.source_ref
    assert parsed['events'][0]['_source_quote_proof'] is od._SOURCE_QUOTE_PROOF


def test_source_correction_still_rejects_removing_a_distinct_editorial_row(
        monkeypatch):
    emails = [{
        'gmail_id': 'gmail-1', 'subject': 'School update',
        'sender': 'School', 'body': 'Picture Day and Field Day are listed.',
    }]
    entry = sb.build_registry(emails, 'parent@example.com').entries[0]
    original = {
        'events': [{
            'title': 'Picture Day', 'date': '2026-09-18',
            'source_kind': 'email', 'source_ref': entry.source_ref,
            'source_evidence': {'identity': 'Picture Day',
                                'date': 'Picture Day'},
        }, {
            'title': 'Field Day', 'date': '2026-09-19',
            'source_kind': 'email', 'source_ref': entry.source_ref,
            'source_evidence': {'identity': 'Field Day',
                                'date': 'Field Day'},
        }],
        'action_items': [],
    }
    corrected = {
        'events': [{
            'title': 'Picture Day', 'date': '2026-09-18',
            'source_kind': 'email', 'source_ref': entry.source_ref,
            'source_evidence': {'identity': 'Picture Day',
                                'date': 'Picture Day'},
        }],
        'action_items': [],
    }
    corrected_response = SimpleNamespace(
        content=[SimpleNamespace(text=json.dumps(corrected))])
    monkeypatch.setattr(od, '_messages_create',
                        lambda *_args, **_kwargs: corrected_response)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_args, **_kwargs: None)
    first_response = SimpleNamespace(
        content=[SimpleNamespace(text=json.dumps(original))])

    parsed, used, _ = od._normalize_and_bind_sources(
        original, [], emails, {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt', first_response, 'test', True)

    assert used is first_response
    assert len(parsed['events']) == 2


@pytest.mark.parametrize('rows, expected_count', [
    ([
        {'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
         'description': 'Campus', 'source_kind': 'email',
         'source_ref': 'osrc-one'},
        {'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
         'description': 'Campus', 'source_kind': 'email',
         'source_ref': 'osrc-one'},
    ], 2),
    ([
        {'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
         'description': 'Campus', 'source_kind': 'email',
         'source_ref': 'osrc-one'},
        {'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
         'description': 'Campus', 'source_kind': 'email',
         'source_ref': 'osrc-one', '_source_grouped_input': True},
        {'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
         'description': 'Campus', 'source_kind': 'email',
         'source_ref': 'osrc-one', '_source_grouped_input': True},
    ], 3),
    ([
        {'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
         'description': 'Campus', 'source_kind': 'email',
         'source_ref': 'osrc-one'},
        {'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Lucie',
         'description': 'Campus', 'source_kind': 'email',
         'source_ref': 'osrc-one', '_source_grouped_input': True},
    ], 2),
    ([
        {'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
         'description': 'Campus', 'source_kind': 'email',
         'source_ref': 'osrc-one', '_source_grouped_input': True},
        {'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
         'description': 'Campus', 'source_kind': 'email',
         'source_ref': 'osrc-one', '_source_grouped_input': True},
    ], 2),
    ([
        {'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
         'description': 'Campus', 'end_time': '4:00 PM',
         'source_kind': 'email', 'source_ref': 'osrc-one'},
        {'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
         'description': 'Campus', 'end_time': '5:00 PM',
         'source_kind': 'email', 'source_ref': 'osrc-one',
         '_source_grouped_input': True},
    ], 2),
    ([
        {'task': 'RSVP', 'deadline': '2026-09-22', 'child': 'Jack',
         'description': 'RSVP', 'related_event_title': 'Homecoming',
         'source_kind': 'email', 'source_ref': 'osrc-one'},
        {'task': 'RSVP', 'deadline': '2026-09-22', 'child': 'Jack',
         'description': 'RSVP', 'related_event_title': 'Open School Night',
         'source_kind': 'email', 'source_ref': 'osrc-one',
         '_source_grouped_input': True},
    ], 2),
    ([
        {'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
         'description': 'Campus', 'source_kind': 'email',
         'source_ref': 'osrc-one',
         'source_evidence': {'identity': 'Homecoming'}},
        {'title': 'Homecoming', 'date': '2026-09-26', 'child': 'Jack',
         'description': 'Campus', 'source_kind': 'email',
         'source_ref': 'osrc-one', '_source_grouped_input': True,
         'source_evidence': {'identity': 'Different event'}},
    ], 2),
])
def test_source_group_coalescing_leaves_ambiguous_or_conflicting_rows(rows,
                                                                       expected_count):
    row_key = 'action_items' if any('task' in row for row in rows) else 'events'
    result = sb.coalesce_source_group_duplicates({
        'events': [] if row_key == 'action_items' else rows,
        'action_items': rows if row_key == 'action_items' else []})
    assert len(result[row_key]) == expected_count


def test_state_update_source_refs_resolve_without_email_numbers(monkeypatch):
    registry = sb.build_registry(_emails(), 'parent@example.com')
    root = next(e for e in registry.entries if not e.parent_ref)
    data = {'events': [], 'action_items': [], 'state_updates': [{
        'kind': 'event', 'item_id': 'stored-1',
        'source_refs': [root.source_ref],
    }]}
    response = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(data))])
    parsed, _, _ = od._normalize_and_bind_sources(
        data, [], _emails(), {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt', response, 'test', True)
    assert parsed['_state_updates'][0]['source_email_ids'] == ['gmail-root-1']
    assert parsed['_state_updates'][0]['source_mailbox_user_ids'] == ['mailbox-1']


def test_binding_is_atomic_when_a_later_row_is_invalid():
    registry = sb.build_registry(_emails(), 'u1')
    child = next(e for e in registry.entries if e.parent_ref)
    first = {'title': 'School pictures', 'date': '2026-09-18',
             'source_kind': 'email', 'source_ref': child.source_ref,
             'source_evidence': {'identity': 'SUMMARY:Picture Day',
                                 'date': 'DTSTART:20260918'}}
    parsed = {'events': [first, {'title': 'Other', 'source_kind': 'email'}],
              'action_items': []}
    with pytest.raises(sb.SourceBindingError):
        sb.bind_parsed_rows(parsed, registry)
    assert 'gmail_id' not in first


def test_memory_must_be_restored_from_exact_store_before_send():
    parsed = {'events': [{'title': 'Stored', 'source_kind': 'memory'}],
              'action_items': []}
    with pytest.raises(sb.SourceBindingError, match='not restored'):
        sb.require_restored_memory(parsed)
    parsed['events'][0]['_stored_source_provenance'] = True
    sb.require_restored_memory(parsed)


def test_cross_root_companion_date_citation_keeps_primary_see_email():
    emails = [
        {'gmail_id': 'rsvp-mail', 'subject': 'Please respond', 'sender': 'Host',
         'body': 'Please RSVP for Maya’s class picnic.'},
        {'gmail_id': 'date-mail', 'subject': 'Class calendar', 'sender': 'Teacher',
         'body': 'Maya’s class picnic is September 18.'},
    ]
    registry = sb.build_registry(emails, 'u1', mailbox_user_id='u1')
    primary, companion = registry.entries
    parsed = {'events': [], 'action_items': [{
        'task': 'RSVP for Maya’s class picnic', 'deadline': '2026-09-18',
        'source_kind': 'email', 'source_ref': primary.source_ref,
        'source_evidence': {
            'identity': 'RSVP for Maya’s class picnic',
            'date': {'source_ref': companion.source_ref,
                     'quote': 'class picnic is September 18'},
        },
    }]}
    sb.bind_parsed_rows(parsed, registry)
    row = parsed['action_items'][0]
    assert row['gmail_id'] == 'rsvp-mail'
    assert row['_source_field_refs']['date'] == companion.source_ref


def test_foreign_companion_reference_is_rejected():
    ours = sb.build_registry(_emails(), 'u1')
    foreign = sb.build_registry(_emails(), 'u2').entries[0]
    primary = ours.entries[0]
    parsed = {'events': [{
        'title': 'School pictures', 'date': '2026-09-18',
        'source_kind': 'email', 'source_ref': primary.source_ref,
        'source_evidence': {
            'identity': 'Please read the attached calendar',
            'date': {'source_ref': foreign.source_ref, 'quote': 'September'},
        }}], 'action_items': []}
    with pytest.raises(sb.SourceBindingError, match='unknown field source_ref'):
        sb.bind_parsed_rows(parsed, ours)


def test_identical_duplicate_sources_choose_newest_registry_entry():
    emails = [
        {'gmail_id': 'newest', 'subject': 'Picture Day reminder',
         'sender': 'School', 'body': 'Picture Day is September 18.'},
        {'gmail_id': 'older', 'subject': 'Picture Day reminder',
         'sender': 'School', 'body': 'Picture Day is September 18.'},
    ]
    registry = sb.build_registry(emails, 'u1')
    parsed = {'events': [{
        'title': 'Picture Day', 'date': '2026-09-18',
        'source_kind': 'email', 'source_ref': registry.entries[0].source_ref,
        'source_evidence': {'identity': 'Picture Day',
                            'date': 'September 18'},
    }], 'action_items': []}
    sb.bind_parsed_rows(parsed, registry)
    assert parsed['events'][0]['gmail_id'] == 'newest'


@pytest.mark.parametrize(('body', 'identity'), [
    ('Réunion école demain', 'Réunion école'),
    ('明天学校开放日', '学校开放日'),
])
def test_unicode_identity_evidence_binds_to_its_exact_source(body, identity):
    registry = sb.build_registry([{
        'gmail_id': 'unicode-source', 'subject': 'Family notice',
        'sender': 'School', 'body': body,
    }], 'u1')
    parsed = {'events': [{
        'title': identity, 'source_kind': 'email',
        'source_ref': registry.entries[0].source_ref,
        'source_evidence': {'identity': identity},
    }], 'action_items': []}

    sb.bind_parsed_rows(parsed, registry)

    assert parsed['events'][0]['source_email_id'] == 'unicode-source'


def test_registry_proof_preserves_an_all_numeric_gmail_message_id():
    registry = sb.build_registry([{
        'gmail_id': '1234567890123456', 'subject': 'Picture Day',
        'sender': 'School', 'body': 'Picture Day is September 18.',
    }], 'u1', mailbox_user_id='u1')
    parsed = {'events': [{
        'title': 'Picture Day', 'date': '2026-09-18',
        'source_kind': 'email', 'source_ref': registry.entries[0].source_ref,
        'source_evidence': {'identity': 'Picture Day',
                            'date': 'September 18'},
    }], 'action_items': []}
    sb.bind_parsed_rows(parsed, registry)
    row = parsed['events'][0]
    row['_source_quote_proof'] = od._SOURCE_QUOTE_PROOF
    row['_source_quote_proof_source'] = (
        row['source_email_id'], row['source_subject'], row['source_sender'],
        row['source_mailbox_user_id'])

    assert od.verified_source_update(row)['source_email_id'] == \
        '1234567890123456'


@pytest.mark.parametrize('source_id', [
    'sms-thread-42', 'fwd-submission-42', 'direct-source:event-42',
])
def test_exact_memory_keeps_a_known_non_gmail_origin(source_id):
    parsed = {'events': [{
        'title': 'Stored family event', 'date': '2026-09-18',
        'child': 'Maya', 'source_kind': 'memory',
        '_state_item_id': 'event-42', '_source_email_id_claim': source_id,
    }], 'action_items': []}
    sb.bind_parsed_rows(parsed, sb.build_registry([], 'u1'), memory_sources={
        'event-42': {'source_email_id': source_id},
    })
    od.attach_source_from_store(parsed, open_events=[{
        'event_id': 'event-42', 'title': 'Stored family event',
        'start_time': '2026-09-18', 'child_name': 'Maya',
        'source_email_id': source_id, 'source_subject': 'Stored source',
    }], require_exact=True)

    sb.require_restored_memory(parsed)
    assert parsed['events'][0]['source_email_id'] == source_id


def test_exact_blank_source_memory_is_kept_without_inventing_a_link():
    parsed = {'events': [{
        'title': 'Stored family event', 'date': '2026-09-18',
        'child': 'Maya', 'source_kind': 'memory',
        '_state_item_id': 'event-blank', '_source_email_id_claim': '',
        'source_subject': 'Unrelated current message',
        'source_sender': 'Wrong sender',
    }], 'action_items': []}
    sb.bind_parsed_rows(parsed, sb.build_registry([], 'u1'), memory_sources={
        'event-blank': {'source_email_id': ''},
    })
    od.attach_source_from_store(parsed, open_events=[{
        'event_id': 'event-blank', 'title': 'Stored family event',
        'start_time': '2026-09-18', 'child_name': 'Maya',
        'source_email_id': '', 'source_subject': '',
    }], require_exact=True)
    od.attach_source_from_emails(parsed, [{
        'gmail_id': 'wrong-current', 'subject': 'Unrelated current message',
        'sender': 'Wrong sender', 'body': 'Stored family event September 18',
    }], require_subject_proof=True)
    od._gate_source_links(parsed, [])

    sb.require_restored_memory(parsed)
    row = parsed['events'][0]
    assert row['_stored_memory_identity'] is True
    assert not row.get('source_email_id')
    assert not row.get('source_subject')
    assert od.verified_source_update(row) is None
    assert od.verified_stored_control_id(row, 'event') == 'event-blank'


def test_enabled_native_archive_uses_only_bound_server_snapshot(monkeypatch):
    import native_sources
    monkeypatch.setattr(native_sources, 'enabled', lambda: True)
    calls = []
    db = SimpleNamespace(save_native_source=lambda *args: calls.append(args) or args[1])
    row = {'_source_binding_ref': 'osrc_1', 'gmail_id': 'gmail-1',
           'source_mailbox_user_id': 'mailbox-1',
           '_source_archive_token': sb._hold_archive_snapshot({
               'source_ref': 'osrc_1', 'source_email_id': 'gmail-1',
               'source_mailbox_user_id': 'mailbox-1',
               'source_subject': 'Notice', 'source_sender': 'School',
               'body': 'Original full body', 'raw_html': '<p>Original</p>',
               'truncated': False})}
    od._archive_bound_native_source(db, 'owner-1', row)
    assert calls[0] == ('owner-1', 'gmail-1', 'mailbox-1', 'Notice',
                        'School', 'Original full body', '<p>Original</p>', False)


def test_gmail_details_keep_unaugmented_body_through_registry_and_archive(monkeypatch):
    import native_sources
    monkeypatch.setattr(native_sources, 'enabled', lambda: True)
    details = {
        'sender': 'School', 'subject': 'Picture Day', 'date': '2026-09-10',
        'body': 'Original body\n\n[Attachment text]\nAugmented PDF contents',
        'raw_html': '<p>Original HTML</p>',
        '_source_archive_body': 'Original body',
        'source_mailbox_user_id': 'mailbox-1', 'body_truncated': True,
    }
    email = od._window_email_from_details('gmail-1', details)
    registry = sb.build_registry([email], 'owner-1')
    ref = registry.entries[0].source_ref
    parsed = {'events': [{
        'title': 'Picture Day', 'source_kind': 'email', 'source_ref': ref,
        'source_evidence': {'identity': 'Original body'},
    }], 'action_items': []}
    sb.bind_parsed_rows(parsed, registry)
    calls = []
    db = SimpleNamespace(save_native_source=lambda *args: calls.append(args) or args[1])
    od._archive_bound_native_source(db, 'owner-1', parsed['events'][0])
    assert calls == [('owner-1', 'gmail-1', 'mailbox-1', 'Picture Day',
                      'School', 'Original body', '<p>Original HTML</p>', True)]


def test_lean_writer_input_keeps_full_body_for_selected_archive():
    body = 'Picture Day is September 18. ' + ('details ' * 1000)
    lean = od._lean_emails([{'gmail_id': 'g1', 'subject': 'Picture Day',
                             'sender': 'School', 'body': body}])
    assert len(lean[0]['body']) < len(body)
    entry = sb.build_registry(lean, 'u1').entries[0]
    assert entry.archive_body == body

    lean_again = od._lean_emails(lean)
    assert sb.build_registry(lean_again, 'u1').entries[0].archive_body == body


def test_enabled_native_archive_rejects_forged_or_missing_snapshot(monkeypatch):
    import native_sources
    monkeypatch.setattr(native_sources, 'enabled', lambda: True)
    row = {'_source_binding_ref': 'osrc_1', 'gmail_id': 'gmail-1',
           'source_mailbox_user_id': 'mailbox-1',
           '_source_archive_token': sb._hold_archive_snapshot({
               'source_ref': 'osrc_1',
               'source_email_id': 'different',
               'source_mailbox_user_id': 'mailbox-1'})}
    with pytest.raises(od._NativeSourceArchiveError):
        od._archive_bound_native_source(SimpleNamespace(), 'owner-1', row)


@pytest.mark.parametrize('source_id', ['fwd-submission-1', 'sms-thread-1'])
def test_enabled_native_archive_skips_explicit_non_gmail_source(monkeypatch,
                                                                source_id):
    import native_sources
    monkeypatch.setattr(native_sources, 'enabled', lambda: True)
    row = {'_source_binding_ref': 'osrc_non_native', 'gmail_id': source_id,
           'source_mailbox_user_id': 'mailbox-1',
           '_source_archive_token': sb._hold_archive_snapshot({
               'source_ref': 'osrc_non_native', 'source_email_id': source_id,
               'source_mailbox_user_id': 'mailbox-1'})}
    od._archive_bound_native_source(SimpleNamespace(), 'owner-1', row)
    assert '_source_archive_token' not in row


def test_disabled_native_archive_scrubs_process_local_snapshot(monkeypatch):
    import native_sources
    monkeypatch.setattr(native_sources, 'enabled', lambda: False)
    row = {'_source_binding_ref': 'osrc_1', 'gmail_id': 'gmail-1',
           'source_mailbox_user_id': 'mailbox-1',
           '_source_archive_token': sb._hold_archive_snapshot({
               'source_ref': 'osrc_1', 'source_email_id': 'gmail-1',
               'source_mailbox_user_id': 'mailbox-1', 'body': 'private'})}
    od._archive_bound_native_source(SimpleNamespace(), 'owner-1', row)
    assert '_source_archive_token' not in row
    assert 'private' not in repr(row)


def test_parked_bound_row_refetches_exact_source_after_process_restart(
        monkeypatch):
    import native_sources
    monkeypatch.setattr(native_sources, 'enabled', lambda: True)
    registry = sb.build_registry([{
        'gmail_id': 'gmail-parked', 'subject': 'Original notice',
        'sender': 'School', 'body': 'Picture Day is September 18.',
    }], 'owner@example.com', mailbox_user_id='mailbox-1')
    row = {'title': 'Picture Day', 'date': '2026-09-18',
           'source_kind': 'email', 'source_ref': registry.entries[0].source_ref,
           'source_evidence': {'identity': 'Picture Day',
                               'date': 'September 18'}}
    parsed = {'events': [row], 'action_items': []}
    sb.bind_parsed_rows(parsed, registry)
    parked = json.loads(json.dumps(parsed))['events'][0]
    sb._ARCHIVE_SNAPSHOTS.clear()
    monkeypatch.setattr(od, '_refetch_native_source_snapshot',
                        lambda mailbox, gid: {
                            'source_email_id': gid,
                            'source_mailbox_user_id': mailbox,
                            'source_subject': 'Original notice',
                            'source_sender': 'School',
                            'body': 'Picture Day is September 18.',
                            'raw_html': '', 'truncated': False})
    calls = []
    db = SimpleNamespace(save_native_source=lambda *args: calls.append(args) or args[1])

    od._archive_bound_native_source(db, 'owner-1', parked)

    assert calls[0][1:3] == ('gmail-parked', 'mailbox-1')
    assert '_source_archive_token' not in parked


def test_archive_refetch_authorization_failure_blocks_cross_user_capture(
        monkeypatch):
    import native_sources
    monkeypatch.setattr(native_sources, 'enabled', lambda: True)
    monkeypatch.setattr(od, '_refetch_native_source_snapshot',
                        lambda mailbox, gid: {
                            'source_email_id': gid,
                            'source_mailbox_user_id': mailbox,
                            'source_subject': '', 'source_sender': '',
                            'body': 'body', 'raw_html': '', 'truncated': False})
    row = {'_source_binding_ref': 'osrc_serialized', 'gmail_id': 'gmail-1',
           'source_mailbox_user_id': 'foreign-mailbox'}
    db = SimpleNamespace(save_native_source=lambda *_args: (_ for _ in ()).throw(
        ValueError('Native source mailbox is not authorized')))
    with pytest.raises(od._NativeSourceArchiveError,
                       match='archive failed'):
        od._archive_bound_native_source(db, 'owner-1', row)


def test_multiple_rows_from_one_email_keep_independent_archive_handles():
    registry = sb.build_registry([{
        'gmail_id': 'gmail-shared', 'subject': 'School dates',
        'sender': 'School',
        'body': 'Picture Day is September 18. Field Day is September 19.',
    }], 'owner', mailbox_user_id='owner')
    ref = registry.entries[0].source_ref
    parsed = {'events': [
        {'title': 'Picture Day', 'source_kind': 'email', 'source_ref': ref,
         'source_evidence': {'identity': 'Picture Day'}},
        {'title': 'Field Day', 'source_kind': 'email', 'source_ref': ref,
         'source_evidence': {'identity': 'Field Day'}},
    ], 'action_items': []}
    sb.bind_parsed_rows(parsed, registry)
    tokens = [row['_source_archive_token'] for row in parsed['events']]
    assert len(set(tokens)) == 2
    assert all(sb.take_archive_snapshot(row)['source_email_id'] == 'gmail-shared'
               for row in parsed['events'])


def test_archive_snapshot_cache_is_bounded_and_old_handles_refetch(monkeypatch):
    sb._ARCHIVE_SNAPSHOTS.clear()
    first = sb._hold_archive_snapshot({'source_ref': 'first'})
    for index in range(sb._ARCHIVE_SNAPSHOT_CAP):
        sb._hold_archive_snapshot({'source_ref': str(index)})
    assert len(sb._ARCHIVE_SNAPSHOTS) == sb._ARCHIVE_SNAPSHOT_CAP
    assert first not in sb._ARCHIVE_SNAPSHOTS


@pytest.mark.parametrize('groups', [
    [{'events': [{'title': 'Picture Day'}],
      'action_items': [{'task': 'Bring a hat'}]}],
    [None, {'source_ref': 'bad', 'events': [{'title': 'Picture Day'}, None],
            'action_items': [{'task': 'Bring a hat'}]}],
    {'events': {'title': 'Picture Day'},
     'action_items': {'task': 'Bring a hat'}},
])
def test_malformed_groups_preserve_editorial_rows_without_proof(monkeypatch, groups):
    bad = {'events': [{'title': 'Original top-level row'}],
           'source_groups': groups, 'summary': 'Original summary'}
    original = json.loads(json.dumps(bad))
    response = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(bad))])
    monkeypatch.setattr(od, '_messages_create',
                        lambda *_args, **_kw: pytest.fail('unexpected correction'))
    parsed, used, used_data = od._normalize_and_bind_sources(
        bad, [], _emails(), {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt', response, 'test', True)
    assert [row['title'] for row in parsed['events']] == [
        'Original top-level row', 'Picture Day']
    assert parsed['action_items'][0]['task'] == 'Bring a hat'
    assert used_data['summary'] == 'Original summary'
    assert len(used_data['events']) == 2
    assert bad == original
    assert used is response
    for row in parsed['events'] + parsed['action_items']:
        assert od.verified_source_update(row) is None
        assert not row.get('_source_binding_ref')


@pytest.mark.parametrize('failure', [TimeoutError, ConnectionError, RuntimeError])
def test_source_correction_provider_failure_keeps_original_letter(monkeypatch, failure):
    bad = {'events': [{'title': 'Picture Day', 'source_kind': 'email'}],
           'action_items': [], 'summary': 'Original summary'}
    response = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(bad))])
    def fail(*_args, **_kwargs):
        raise failure('private provider details')
    monkeypatch.setattr(od, '_messages_create', fail)
    parsed, used, used_data = od._normalize_and_bind_sources(
        bad, [], _emails(), {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt', response, 'test', True)
    assert parsed['events'][0]['title'] == 'Picture Day'
    assert used_data == bad
    assert used is response
    assert od.verified_source_update(parsed['events'][0]) is None


@pytest.mark.parametrize('correction', [
    {'events': [], 'action_items': [], 'summary': 'Changed'},
    {'source_groups': [{'events': [{'title': 'Changed'}]}]},
    {'events': [{'title': 'Picture Day', 'source_kind': 'email'}],
     'action_items': [], 'summary': 'Changed'},
])
def test_rejected_correction_keeps_original_raw_data(monkeypatch, correction):
    bad = {'events': [{'title': 'Picture Day', 'source_kind': 'email'}],
           'action_items': [], 'summary': 'Original summary'}
    response = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(bad))])
    retry = SimpleNamespace(content=[SimpleNamespace(text=json.dumps(correction))])
    monkeypatch.setattr(od, '_messages_create', lambda *_args, **_kw: retry)
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *_args, **_kw: None)
    parsed, used, used_data = od._normalize_and_bind_sources(
        bad, [], _emails(), {'email': 'parent@example.com'}, 'mailbox-1',
        object(), 'model', 'prompt', response, 'test', True)
    assert parsed['events'][0]['title'] == 'Picture Day'
    assert used_data == bad
    assert used is response
