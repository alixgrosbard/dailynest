"""SOURCE_LINK_PROOF — a "See email" button must open the email the row
actually came from.

Lauren (lcfreeman@gmail.com) reported on 2026-08-31 that the links in
her briefings were "mostly linking to the wrong emails"; the founder had
seen the same thing in her own letter that morning. In the letter
delivered to Lauren at 14:18 UTC that day, 8 of 31 rows pointed at ONE
Gmail message — among them a birthday-party invitation and a
district-wide bell-schedule notice that could not have come from it.

The cause was that `attach_source_from_emails` resolved a row to an
email by the model's `source_email_num` ALONE:

  1. A conserved / REMEMBER row came from no email in the window at all,
     but rule 11 of the writer prompt REQUIRES those rows and the schema
     asks every row for a number, so the model writes one anyway.
  2. A chunked letter numbers emails 1..n INSIDE ITS OWN SLICE and
     nothing renumbers on merge, so a later pass over the merged window
     resolves chunk 2's "EMAIL 2" to chunk 1's second message.

`_source_email_for` already refused index-only resolution for the
checker's evidence and for the founder's one-brain letters. These tests
pin that the same proof now guards the fleet's links, that OFF is
byte-identical, and that an unprovable row loses its id (so the button
degrades to a Gmail subject search) instead of opening a stranger's
mail.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest as od


EMAILS = [
    {'gmail_id': 'aaa111', 'sender': 'ase@wildwood.org',
     'subject': 'Wildwood ASE: Fall session begins Monday',
     'body': 'Fall session begins Monday.'},
    {'gmail_id': 'bbb222', 'sender': 'office@pusd.org',
     'subject': 'PUSD: regular bell schedule begins',
     'body': 'Bell schedule.'},
    {'gmail_id': 'ccc333', 'sender': 'maddiesmom@gmail.com',
     'subject': "Maddie's Squishy Dumpling Birthday Party",
     'body': 'Party Sep 11, 4-6pm.'},
]


@pytest.fixture(autouse=True)
def _default_state(monkeypatch):
    """Unset = ON, the way it ships. The old index-first path is only
    reachable by explicitly turning the kill switch off."""
    monkeypatch.delenv('SOURCE_LINK_PROOF', raising=False)
    yield


def _off():
    return od.forced_flags({'SOURCE_LINK_PROOF': False})


def _on():
    return od.forced_flags({'SOURCE_LINK_PROOF': True})


def _row(**kw):
    row = {'title': 'Row', 'date': '2026-09-11', 'child': 'Isabelle',
           'source_subject': '', 'source_email_num': None, 'gmail_id': ''}
    row.update(kw)
    return row


# ---------------------------------------------------------------- the defect

def test_the_old_path_lets_a_memory_row_steal_email_one():
    """The reported symptom, reproduced. A conserved row that came from
    no email still carries a number, and the index alone is trusted."""
    parsed = {'events': [_row(title='Return library books',
                              source_subject='Library books are due',
                              source_email_num=1)],
              'action_items': []}
    with _off():
        od.attach_source_from_emails(parsed, EMAILS)
    assert parsed['events'][0]['gmail_id'] == 'aaa111'
    # And the row is renamed too: the org prefix is read off this sender.
    assert parsed['events'][0]['source_sender'] == 'ase@wildwood.org'


def test_on_refuses_the_unproven_index():
    parsed = {'events': [_row(title='Return library books',
                              source_subject='Library books are due',
                              source_email_num=1)],
              'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, EMAILS)
    row = parsed['events'][0]
    assert row['gmail_id'] == ''
    assert not row.get('source_sender')


def test_on_keeps_a_link_the_row_can_prove():
    parsed = {'events': [_row(title='Fall session begins',
                              source_subject='Wildwood ASE: Fall session '
                                             'begins Monday',
                              source_email_num=1)],
              'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, EMAILS)
    assert parsed['events'][0]['gmail_id'] == 'aaa111'


def test_unmatched_quote_does_not_block_matching_index_and_exact_subject():
    emails = [{
        'gmail_id': 'picture-day-source',
        'sender': 'Example School <school@example.org>',
        'subject': 'Picture Day uniform reminder',
        'body': 'Picture Day is Friday. Please wear their uniform shirt.',
    }]
    parsed = {'events': [_row(
        title='Picture Day', date='2026-09-18',
        source_subject='Picture Day uniform reminder',
        source_email_num=1,
        source_quote='wear the uniform shirt')],
        'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, emails)
    row = parsed['events'][0]
    assert row['gmail_id'] == 'picture-day-source'
    assert row['source_email_id'] == 'picture-day-source'
    assert row['source_subject'] == 'Picture Day uniform reminder'


def test_unmatched_quote_cannot_rescue_an_index_with_a_mismatched_subject():
    emails = [{
        'gmail_id': 'book-fair-source',
        'subject': 'Book fair reminder',
        'body': 'The book fair is Friday.',
    }]
    parsed = {'events': [_row(
        title='Picture Day', source_subject='Picture Day uniform reminder',
        source_email_num=1, source_quote='wear the uniform shirt')],
        'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, emails)
    assert parsed['events'][0]['gmail_id'] == ''


def test_ambiguous_quote_blocks_index_and_subject_fallback():
    emails = [
        {'gmail_id': 'picture-day-one',
         'subject': 'Picture Day uniform reminder',
         'body': 'Picture Day is Friday.'},
        {'gmail_id': 'picture-day-two',
         'subject': 'Picture Day uniform reminder',
         'body': 'Picture Day is Friday.'},
    ]
    parsed = {'events': [_row(
        title='Picture Day', source_subject='Picture Day uniform reminder',
        source_email_num=1, source_quote='Picture Day is Friday')],
        'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, emails)
    assert parsed['events'][0]['gmail_id'] == ''


def test_on_resolves_by_subject_when_the_number_is_wrong():
    """The chunk case: the number belongs to another slice, the subject
    is the row's own. Proof follows the subject, not the number."""
    parsed = {'events': [_row(title='Birthday party',
                              source_subject="Maddie's Squishy Dumpling "
                                             "Birthday Party",
                              source_email_num=1)],
              'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, EMAILS)
    assert parsed['events'][0]['gmail_id'] == 'ccc333'


def test_on_keeps_a_real_id_it_cannot_disprove():
    """A stored id the window can neither confirm nor contradict stays:
    the store's word beats no evidence. Only positive proof of a
    DIFFERENT message may correct it (test below)."""
    parsed = {'events': [_row(title='Bell schedule',
                              source_subject='a subject not in this window',
                              gmail_id='bbb222', source_email_num=None)],
              'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, EMAILS)
    assert parsed['events'][0]['gmail_id'] == 'bbb222'


def test_proof_corrects_a_stale_stored_wrong_id():
    """Codex review, 2026-08-31 (P1): yesterday's mis-stamped id rides
    back in through persist + conserve, and fill-only stamping kept
    `wrong999` forever while logging the row as resolved. Positive
    subject proof of the real message now corrects the id AND the
    sender the org prefix is read from."""
    parsed = {'events': [_row(title='Bell schedule',
                              source_subject='PUSD: regular bell schedule '
                                             'begins',
                              gmail_id='wrong999',
                              source_sender='ase@wildwood.org')],
              'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, EMAILS)
    assert parsed['events'][0]['gmail_id'] == 'bbb222'
    assert parsed['events'][0]['source_sender'] == 'office@pusd.org'


def test_duplicate_subjects_are_ambiguous_not_first_wins():
    """Codex review, 2026-08-31 (P1): by_subject deduplicates identical
    subjects, so two "Weekly Update from Room 5" emails looked like ONE
    unique hit and the first silently won. Under proof, twins resolve
    nothing — the button degrades to a subject search."""
    twins = [
        {'gmail_id': 'week1', 'sender': 'room5@ps.org',
         'subject': 'Weekly Update from Room 5'},
        {'gmail_id': 'week2', 'sender': 'room5@ps.org',
         'subject': 'Weekly Update from Room 5'},
    ]
    parsed = {'events': [_row(title='Bake sale Friday',
                              source_subject='Weekly Update from Room 5')],
              'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, twins)
    assert parsed['events'][0]['gmail_id'] == ''


def test_duplicate_subjects_with_an_agreeing_number_still_resolve():
    """The one honest tie-break twins allow: the model's number names one
    of them and the subject confirms it."""
    twins = [
        {'gmail_id': 'week1', 'sender': 'room5@ps.org',
         'subject': 'Weekly Update from Room 5'},
        {'gmail_id': 'week2', 'sender': 'room5@ps.org',
         'subject': 'Weekly Update from Room 5'},
    ]
    parsed = {'events': [_row(title='Bake sale Friday',
                              source_subject='Weekly Update from Room 5',
                              source_email_num=2)],
              'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, twins)
    assert parsed['events'][0]['gmail_id'] == 'week2'


def test_exact_persisted_source_id_beats_a_conflicting_current_subject():
    """A MEMORY row may cite an older message while the model copies a
    subject from today's window. The stable id is stronger provenance."""
    parsed = {'events': [_row(
        title='Harbor Dance fall classes',
        gmail_id='historical-dance-email',
        source_email_id='historical-dance-email',
        _stored_source_provenance=True,
        source_subject='PUSD: regular bell schedule begins',
        source_email_num=2)], 'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, EMAILS)
    row = parsed['events'][0]
    assert row['gmail_id'] == 'historical-dance-email'
    assert row['source_email_id'] == 'historical-dance-email'


def test_exact_source_id_resolves_conflicting_aliases_and_source_fields():
    parsed = {'events': [_row(
        title='Bell schedule', gmail_id='wrong999',
        source_email_id='bbb222', source_subject=EMAILS[0]['subject'],
        source_sender=EMAILS[0]['sender'], _stored_source_provenance=True)],
        'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, EMAILS)
    row = parsed['events'][0]
    assert row['gmail_id'] == 'bbb222'
    assert row['source_email_id'] == 'bbb222'
    assert row['source_subject'] == EMAILS[1]['subject']
    assert row['source_sender'] == EMAILS[1]['sender']


def test_wrong_quote_cannot_move_an_exact_existing_source_id():
    parsed = {'events': [_row(
        title='Bell schedule', gmail_id='bbb222',
        source_email_id='bbb222', source_subject=EMAILS[1]['subject'],
        source_quote='words that do not occur in any fetched message',
        _stored_source_provenance=True)],
        'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, EMAILS)
    row = parsed['events'][0]
    assert row['gmail_id'] == 'bbb222'
    assert row['source_email_id'] == 'bbb222'
    assert row['source_subject'] == EMAILS[1]['subject']


def test_unmatched_quote_fallback_cannot_move_a_stored_source():
    current = [{
        'gmail_id': 'new-picture-day-source',
        'sender': 'Example School <school@example.org>',
        'subject': 'Picture Day uniform reminder',
        'body': ('Picture Day uniform reminder for every student. '
                 'Please wear their uniform shirt.'),
    }]
    parsed = {'events': [_row(
        title='Picture Day uniform reminder',
        gmail_id='stored-picture-day-source',
        source_email_id='stored-picture-day-source',
        source_subject='Picture Day details from last week',
        _stored_source_provenance=True,
        source_email_num=1,
        source_quote='wear the uniform shirt')],
        'action_items': []}
    # Even a writer-returned subject matching today's indexed email cannot
    # replace durable provenance through the grammatical-quote fallback.
    parsed['events'][0]['source_subject'] = current[0]['subject']
    with _on():
        od.attach_source_from_emails(parsed, current)
    row = parsed['events'][0]
    assert row['gmail_id'] == 'stored-picture-day-source'
    assert row['source_email_id'] == 'stored-picture-day-source'
    assert od.verified_source_update(row) is None


def test_unproved_quote_blocks_subject_fallback():
    parsed = {'events': [_row(
        title='Bell schedule', source_subject=EMAILS[0]['subject'],
        source_quote='words that do not occur in any fetched message')],
        'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, EMAILS)
    assert parsed['events'][0]['gmail_id'] == ''


def test_quote_reresolution_synchronizes_every_source_field():
    parsed = {'events': [_row(
        title='Birthday party', source_subject='Wrong current subject',
        source_quote='Party Sep 11, 4-6pm.')], 'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, EMAILS)
    row = parsed['events'][0]
    assert row['gmail_id'] == 'ccc333'
    assert row['source_email_id'] == 'ccc333'
    assert row['source_subject'] == EMAILS[2]['subject']
    assert row['source_sender'] == EMAILS[2]['sender']
    # This is a new row, so there is no existing durable source to update.
    assert od.verified_source_update(row) is None


def test_writer_cannot_forge_verified_source_update_marker():
    parsed = od._normalize_parsed({'events': [{
        'title': 'Forged source', 'date': '2026-09-11',
        'source_email_id': 'ccc333',
        'source_subject': EMAILS[2]['subject'],
        '_source_quote_proof': True,
    }]}, [], one_brain=True)
    assert od.verified_source_update(parsed['events'][0]) is None


def test_verified_source_update_is_bound_to_the_quoted_source_tuple():
    stored = [{
        'event_id': 'robotics-event', 'title': 'Robotics Showcase North Hall',
        'start_time': '2026-09-11', 'child_name': 'Isabelle',
        'source_email_id': 'old-robotics', 'source_subject': 'Old details'}]
    current = [{
        'gmail_id': 'new-robotics', 'sender': 'Robotics Club',
        'subject': 'Robotics Showcase update',
        'body': 'Robotics Showcase moved to North Hall this Friday.'}]
    parsed = {'events': [_row(
        title='Robotics Showcase North Hall', date='2026-09-11',
        child='Isabelle', _state_item_id='robotics-event',
        source_quote='Robotics Showcase moved to North Hall')],
        'action_items': []}
    with _on():
        od.attach_source_from_store(parsed, stored, [], require_exact=True)
        od.attach_source_from_emails(parsed, current,
                                     require_subject_proof=True)
    row = parsed['events'][0]
    assert od.verified_source_update(row) is not None
    row['source_email_id'] = 'later-unverified-source'
    row['gmail_id'] = 'later-unverified-source'
    assert od.verified_source_update(row) is None


# ------------------------------------------------- slice-local numbers

def test_clear_email_num_drops_a_slice_local_index():
    parsed = {'events': [_row(title='Fall session begins',
                              source_subject='Wildwood ASE: Fall session '
                                             'begins Monday',
                              source_email_num=1)],
              'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, EMAILS, clear_email_num=True)
    assert parsed['events'][0]['source_email_num'] is None


def test_a_cleared_row_cannot_be_remapped_by_a_merged_window():
    """Chunk 2's row, resolved inside its own slice, then merged. The
    global pass must not reuse the old number against the new list."""
    chunk2 = [{'gmail_id': 'ccc333', 'sender': 'maddiesmom@gmail.com',
               'subject': "Maddie's Squishy Dumpling Birthday Party",
               'body': 'Party.'}]
    parsed = {'events': [_row(title='Birthday party',
                              source_subject="Maddie's Squishy Dumpling "
                                             "Birthday Party",
                              source_email_num=1)],
              'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, chunk2, clear_email_num=True)
        od.attach_source_from_emails(parsed, EMAILS + chunk2)
    assert parsed['events'][0]['gmail_id'] == 'ccc333'


# ------------------------------------------------------------ from the store

STORED = [{'title': 'Soccer', 'source_email_id': 'zzz999',
           'source_subject': 'PSC Fall Rec: season info',
           'start_time': ''}]


def test_the_old_path_lets_a_one_word_stored_row_donate_its_email():
    parsed = {'events': [_row(title='Soccer practice moved to Thursday',
                              date='')],
              'action_items': []}
    with _off():
        od.attach_source_from_store(parsed, STORED, [])
    assert parsed['events'][0]['gmail_id'] == 'zzz999'


def test_on_needs_two_agreeing_dates_for_a_fuzzy_title():
    parsed = {'events': [_row(title='Soccer practice moved to Thursday',
                              date='')],
              'action_items': []}
    with _on():
        od.attach_source_from_store(parsed, STORED, [])
    assert parsed['events'][0]['gmail_id'] == ''


def test_on_still_takes_an_exact_title_match():
    parsed = {'events': [_row(title='Soccer', date='')], 'action_items': []}
    with _on():
        od.attach_source_from_store(parsed, STORED, [])
    assert parsed['events'][0]['gmail_id'] == 'zzz999'


def test_on_takes_a_fuzzy_title_when_both_dates_agree():
    stored = [dict(STORED[0], start_time='2026-09-12')]
    parsed = {'events': [_row(title='Soccer practice', date='2026-09-12')],
              'action_items': []}
    with _on():
        od.attach_source_from_store(parsed, stored, [])
    assert parsed['events'][0]['gmail_id'] == 'zzz999'


def test_store_exact_match_corrects_a_filled_bogus_source_pair():
    parsed = {'events': [_row(
        title='Soccer', date='', gmail_id='wrong999',
        source_email_id='wrong999', source_subject='Wrong message')],
        'action_items': []}
    with _on():
        od.attach_source_from_store(parsed, STORED, [])
    row = parsed['events'][0]
    assert row['gmail_id'] == 'zzz999'
    assert row['source_email_id'] == 'zzz999'
    assert row['source_subject'] == 'PSC Fall Rec: season info'
    assert od.verified_source_update(row) is None


def test_store_repeated_exact_title_without_a_date_is_ambiguous():
    stored = [
        dict(STORED[0], source_email_id='week1', start_time='2026-09-12'),
        dict(STORED[0], source_email_id='week2', start_time='2026-09-19'),
    ]
    parsed = {'events': [_row(title='Soccer', date='')], 'action_items': []}
    with _on():
        od.attach_source_from_store(parsed, stored, [])
    assert parsed['events'][0]['gmail_id'] == ''


def test_store_item_id_restores_source_after_writer_paraphrases_title():
    stored = [dict(STORED[0], event_id='event-1',
                   start_time='2026-09-12', child_name='Isabelle')]
    parsed = {'events': [_row(
        title='Fall soccer practice', date='2026-09-12',
        child='Isabelle', _state_item_id='event-1')],
        'action_items': []}
    with _on():
        od.attach_source_from_store(parsed, stored, [], require_exact=True)
    row = parsed['events'][0]
    assert row['gmail_id'] == 'zzz999'
    assert row['source_email_id'] == 'zzz999'


def test_store_item_id_cannot_borrow_source_across_event_dates():
    stored = [dict(STORED[0], event_id='event-1',
                   start_time='2026-09-12', child_name='Lucie')]
    parsed = {'events': [_row(
        title='Fall soccer practice', date='2026-09-19', child='Lucie',
        _state_item_id='event-1')], 'action_items': []}
    with _on():
        od.attach_source_from_store(parsed, stored, [], require_exact=True)
    assert parsed['events'][0]['gmail_id'] == ''


def test_store_item_id_requires_the_same_child_including_blank():
    stored = [dict(STORED[0], event_id='event-1',
                   start_time='2026-09-12', child_name='')]
    parsed = {'events': [_row(
        title='Fall soccer practice', date='2026-09-12', child='Lucie',
        _state_item_id='event-1')], 'action_items': []}
    with _on():
        od.attach_source_from_store(parsed, stored, [], require_exact=True)
    assert parsed['events'][0]['gmail_id'] == ''


def test_store_first_prevents_current_school_email_rebinding_memory_event():
    stored = [{
        'event_id': 'dance-event',
        'title': 'Harbor Dance fall classes',
        'start_time': '2026-09-16 15:30', 'child_name': 'Avery',
        'source_email_id': 'historical-dance-source',
        'source_subject': 'Harbor Dance fall session details',
    }]
    school = [{
        'gmail_id': 'current-school-source',
        'sender': 'Example School <school@example.org>',
        'subject': 'Welcome back, Example School families!',
        'body': 'Welcome back to school.',
    }]
    parsed = {'events': [_row(
        title='Harbor Dance fall classes', date='2026-09-16',
        child='Avery', source_subject=school[0]['subject'],
        source_email_num=1)], 'action_items': []}
    with _on():
        od.attach_source_from_store(parsed, stored, [], require_exact=True)
        od.attach_source_from_emails(parsed, school,
                                     require_subject_proof=True)
    row = parsed['events'][0]
    assert row['gmail_id'] == 'historical-dance-source'
    assert row['source_email_id'] == 'historical-dance-source'
    assert row['source_subject'] == 'Harbor Dance fall session details'


def test_generic_quote_cannot_move_an_exact_stored_event_to_unrelated_email():
    stored = [{
        'event_id': 'harvest-event', 'title': 'Fall Harvest Festival',
        'start_time': '2026-10-03 11:00', 'child_name': 'Avery',
        'source_email_id': 'harvest-source',
        'source_subject': 'Fall Harvest Festival details',
    }]
    unrelated = [{
        'gmail_id': 'book-fair-source', 'sender': 'Library <lib@example.org>',
        'subject': 'Book fair reminder',
        'body': 'The book fair is open after school. We hope to see you there.',
    }]
    parsed = {'events': [_row(
        title='Fall Harvest Festival', date='2026-10-03', time='11:00 AM',
        child='Avery', _state_item_id='harvest-event',
        source_quote='see you there')], 'action_items': []}
    with _on():
        od.attach_source_from_store(parsed, stored, [], require_exact=True)
        od.attach_source_from_emails(parsed, unrelated,
                                     require_subject_proof=True)
    row = parsed['events'][0]
    assert row['gmail_id'] == 'harvest-source'
    assert row['source_email_id'] == 'harvest-source'
    assert row['source_subject'] == 'Fall Harvest Festival details'
    assert od.verified_source_update(row) is None


def test_generic_quote_cannot_mint_a_new_unrelated_source_link():
    unrelated = [{
        'gmail_id': 'book-fair-source', 'sender': 'Library <lib@example.org>',
        'subject': 'Book fair reminder',
        'body': 'The book fair is open after school. We hope to see you there.',
    }]
    parsed = {'events': [_row(
        title='Fall Harvest Festival', date='2026-10-03',
        child='Avery', source_quote='see you there',
        source_subject='Book fair reminder',
        source_sender='Library <lib@example.org>')], 'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, unrelated,
                                     require_subject_proof=True)
    row = parsed['events'][0]
    assert row['gmail_id'] == ''
    assert row['source_email_id'] == ''
    assert row['source_subject'] == ''
    assert row['source_sender'] == ''
    assert od.verified_source_update(row) is None
    from types import SimpleNamespace
    from digest_sender import DigestSender
    sender = SimpleNamespace(user_id='u1', base_url='https://example.test')
    assert DigestSender._v2_source_url(
        sender, row['gmail_id'], row['source_subject'], row) == ''


def test_remember_block_preserves_exact_stored_source_lineage():
    from unittest.mock import MagicMock
    db = MagicMock()
    db.get_briefing_remember_state.return_value = []
    db.get_dismissed_titles.return_value = []
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = [{
        'event_id': 'event-1', 'title': 'Harbor Dance fall classes',
        'start_time': '2026-09-16 15:30', 'child_name': 'Avery',
        'source_email_id': 'historical-dance-source',
        'source_subject': 'Harbor Dance fall session details',
    }]
    db.get_user_digest_history.return_value = []
    block = od.build_remember_block(
        db, 'u1', 'family@example.com', '2026-09-09')
    assert '"item_id": "event-1"' in block
    assert '"source_email_id": "historical-dance-source"' in block
    assert '"source_subject": "Harbor Dance fall session details"' in block


@pytest.mark.parametrize('controls_v2', [False, True])
@pytest.mark.parametrize('pilot', [False, True])
@pytest.mark.parametrize('schedule', [False, True])
def test_writer_schema_has_one_item_id_per_row_with_or_without_pilot(
        monkeypatch, pilot, controls_v2, schedule):
    monkeypatch.setenv('DIGEST_CONTROLS_V2', '1' if controls_v2 else '0')
    if pilot:
        monkeypatch.setenv('BRIEFING_UPGRADES_ENABLED', '1')
        monkeypatch.setenv('BRIEFING_UPGRADES_ALLOWLIST', 'pilot@example.com')
    else:
        monkeypatch.delenv('BRIEFING_UPGRADES_ENABLED', raising=False)
        monkeypatch.delenv('BRIEFING_UPGRADES_ALLOWLIST', raising=False)
    if schedule:
        monkeypatch.setenv('BRIEFING_CHANGES_ENABLED', '1')
        monkeypatch.setenv('BRIEFING_CHANGES_ALLOWLIST', 'pilot@example.com')
    else:
        monkeypatch.delenv('BRIEFING_CHANGES_ENABLED', raising=False)
        monkeypatch.delenv('BRIEFING_CHANGES_ALLOWLIST', raising=False)
    prompt = od.build_oneshot_prompt(
        {'display_name': 'Parent', 'email': 'pilot@example.com'}, [], [],
        '2026-09-09', one_brain_override=True)
    schema = prompt.split('Rules:', 1)[0]
    events_schema = schema.split('"events": [', 1)[1].split('],', 1)[0]
    actions_schema = schema.split('"action_items": [', 1)[1].split(']', 1)[0]
    expected = 1 if controls_v2 or pilot or schedule else 0
    assert events_schema.count('"item_id"') == expected
    assert actions_schema.count('"item_id"') == expected


def test_controls_switch_off_restores_source_free_memory_lines(monkeypatch):
    from unittest.mock import MagicMock
    monkeypatch.setenv('DIGEST_CONTROLS_V2', '0')
    db = MagicMock()
    db.get_briefing_remember_state.return_value = []
    db.get_dismissed_titles.return_value = []
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = [{
        'event_id': 'event-1', 'title': 'Harbor Dance fall classes',
        'start_time': '2026-09-16', 'child_name': 'Avery',
        'source_email_id': 'historical-dance-source',
        'source_subject': 'Harbor Dance fall session details'}]
    db.get_user_digest_history.return_value = []
    block = od.build_remember_block(
        db, 'u1', 'family@example.com', '2026-09-09')
    assert 'SOURCE {' not in block
    assert 'historical-dance-source' not in block


def test_controls_switch_defaults_on_and_is_registered_as_killswitch(
        monkeypatch):
    import digest_controls_config as config
    import web_server
    monkeypatch.delenv(config.FLAG, raising=False)
    assert config.enabled()
    monkeypatch.setenv(config.FLAG, '0')
    assert not config.enabled()
    assert (config.FLAG, 'killsw', None) in web_server._KNOWN_FLAGS


def test_memory_source_id_and_item_id_survive_normalization():
    parsed = od._normalize_parsed({'events': [{
        'title': 'Dance class', 'date': '2026-09-16',
        'item_id': 'event-1', 'source_email_id': 'dance-source',
        'source_subject': 'Fall session',
    }]}, [], one_brain=True)
    row = parsed['events'][0]
    assert row['_state_item_id'] == 'event-1'
    assert row['_source_email_id_claim'] == 'dance-source'
    assert row['source_email_id'] == ''
    assert row['gmail_id'] == ''


def test_model_source_id_claim_never_becomes_a_link_without_proof():
    parsed = od._normalize_parsed({'events': [{
        'title': 'Dance class', 'date': '2026-09-16',
        'source_email_id': 'unrelated-valid-looking-id',
        'source_subject': 'No matching subject',
    }]}, [], one_brain=True)
    with _on():
        od.attach_source_from_store(parsed, [], [], require_exact=True)
        od.attach_source_from_emails(parsed, EMAILS,
                                     require_subject_proof=True)
    row = parsed['events'][0]
    assert row['gmail_id'] == ''
    assert row['source_email_id'] == ''


# ------------------------------------------------------------------ OFF is OFF

def test_the_kill_switch_restores_the_old_path(capsys):
    """Everything the old path did, it still does. The only difference
    OFF may make is a log line."""
    rows = [_row(title='A', source_subject='Wildwood ASE: Fall session '
                                           'begins Monday',
                 source_email_num=1),
            _row(title='B', source_subject='no such subject anywhere',
                 source_email_num=2),
            _row(title='C', source_subject='')]
    parsed = {'events': rows, 'action_items': []}
    with _off():
        od.attach_source_from_emails(parsed, EMAILS)
    assert [r['gmail_id'] for r in parsed['events']] == \
        ['aaa111', 'bbb222', '']
    assert [r.get('source_email_num') for r in parsed['events']] == [1, 2, None]
    assert '[source-link] shadow' in capsys.readouterr().out


def test_shadow_counts_what_the_flip_would_change(capsys):
    parsed = {'events': [_row(title='B',
                              source_subject='no such subject anywhere',
                              source_email_num=2)],
              'action_items': []}
    with _off():
        od.attach_source_from_emails(parsed, EMAILS)
    out = capsys.readouterr().out
    assert 'would_blank=1' in out


# ------------------------------------------------- ON is the default now

def test_default_is_proven_for_everyone(capsys):
    """Founder, 2026-08-31: "can we fix the links for everyone first
    please". Unset env = proof, no flag flip required."""
    parsed = {'events': [_row(title='Return library books',
                              source_subject='Library books are due',
                              source_email_num=1)],
              'action_items': []}
    od.attach_source_from_emails(parsed, EMAILS)
    assert parsed['events'][0]['gmail_id'] == ''
    assert '[source-link] rows=1 resolved=0 unresolved=1' \
        in capsys.readouterr().out


def test_default_is_proven_on_the_store_path():
    parsed = {'events': [_row(title='Soccer practice moved to Thursday',
                              date='')],
              'action_items': []}
    od.attach_source_from_store(parsed, STORED, [])
    assert parsed['events'][0]['gmail_id'] == ''


def test_env_zero_is_the_way_back(monkeypatch):
    monkeypatch.setenv('SOURCE_LINK_PROOF', '0')
    parsed = {'events': [_row(title='Return library books',
                              source_subject='Library books are due',
                              source_email_num=1)],
              'action_items': []}
    od.attach_source_from_emails(parsed, EMAILS)
    assert parsed['events'][0]['gmail_id'] == 'aaa111'


def test_proof_refuses_the_longest_subject_tiebreak():
    """Self-review before merge. `_unique_substring` breaks a multi-hit
    tie by preferring the longest subject — which is still a GUESS
    between candidate emails, and two emails both containing the row's
    cited subject is precisely the ambiguity this change exists to
    refuse. The legacy path keeps the tie-break; proof does not."""
    window = [
        {'gmail_id': 'longer', 'sender': 'a@ps.org',
         'subject': 'Back to School Night for Grades 3 through 5'},
        {'gmail_id': 'shorter', 'sender': 'b@ps.org',
         'subject': 'Back to School Night for Grades 3'},
    ]
    # Cited subject matches NEITHER email exactly, but sits inside both.
    row = {'title': 'Back to school night', 'date': '2026-09-10',
           'source_subject': 'Back to School Night for Grades',
           'source_email_num': None, 'gmail_id': ''}
    parsed = {'events': [dict(row)], 'action_items': []}
    with _on():
        od.attach_source_from_emails(parsed, window)
    assert parsed['events'][0]['gmail_id'] == ''

    legacy = {'events': [dict(row)], 'action_items': []}
    with _off():
        od.attach_source_from_emails(legacy, window)
    assert legacy['events'][0]['gmail_id'] == 'longer'
