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
