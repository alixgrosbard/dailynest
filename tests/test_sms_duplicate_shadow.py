"""
Tests for sms_duplicate_shadow.py, the inert offline duplicate-to-do study
for the nightly SMS.

EVERYTHING HERE IS SYNTHETIC. Invented children (Mia, Theo, Zoe), invented
programs (Maplewood Elementary, Cedar Ridge Day Camp), `.example` domains and
made-up task wording. No real customer text, name, address or draft appears in
this file, and none may be added.

Layout: positive controls first (the helper CAN merge, so every must-not-merge
test below is not vacuous), then one test per reason it must keep both items,
then the existing rules' own drops, then safety, golden-text parity with the
live SMS path, and inertness.
"""

import ast
import copy
import os
import re
from datetime import datetime

import pytest
import pytz

import sms_duplicate_shadow as shadow
import sms_moments

NY = pytz.timezone('America/New_York')
NOW_IN_WINDOW = NY.localize(datetime(2026, 7, 9, 20, 10))
TOMORROW = '2026-07-10'
LATER_DAY = '2026-07-11'
LAST = '2026-01-01 00:00:00'
OLD = '2020-01-01 00:00:00'
ACCT = 'acct-maple-1'
OTHER_ACCT = 'acct-cedar-2'
SHARED_TASK = 'task-shared'

SENDER_SCHOOL = 'Maplewood Elementary <office@maplewood.example>'
SENDER_CAMP = 'Cedar Ridge Day Camp <hello@cedarridge.example>'
SENDER_STRANGER = 'noreply@elsewhere.example'

CHILDREN = [
    {'name': 'Mia Finch', 'school': 'Maplewood Elementary',
     'camp': 'Cedar Ridge Day Camp'},
    {'name': 'Theo Finch', 'school': 'Maplewood Elementary'},
]

UPLOAD = "Upload Mia's immunization records to the school nurse"
SUBMIT = "Submit vaccine records online to the school nurse"


def act(item_id, task, kid='Mia', thread='', source='', deadline=TOMORROW,
        sender=SENDER_SCHOOL, user_id=ACCT, created_at=OLD,
        item_type='action', task_id=None):
    row = {'item_id': item_id, 'task': task, 'child_name': kid,
           'item_type': item_type, 'deadline': deadline,
           'created_at': created_at, 'source_email_id': source,
           'thread_id': thread, 'source_sender': sender}
    if user_id is not None:
        row['user_id'] = user_id
    if task_id is not None:
        row['task_id'] = task_id
    return row


def evt(event_id, title, kid='', thread='', source='', user_id=ACCT,
        created_at=OLD):
    row = {'event_id': event_id, 'title': title, 'child_name': kid,
           'created_at': created_at, 'source_email_id': source,
           'thread_id': thread, 'source_sender': SENDER_SCHOOL}
    if user_id is not None:
        row['user_id'] = user_id
    return row


def run(actions, events=(), children=CHILDREN, acct=ACCT, existing=None):
    return shadow.shadow_compare(acct, list(events), list(actions), LAST,
                                 children, existing)


def live(actions, events=()):
    return sms_moments.qualify_items(
        copy.deepcopy(list(events)), copy.deepcopy(list(actions)), LAST)


def pair_blockers(row_a, row_b, children=CHILDREN, acct=ACCT):
    """The module's own verdict on two rows, whatever the live rules did."""
    roster = shadow._roster(children)
    registered = sms_moments._registered_programs(children)
    facets = []
    for row in (row_a, row_b):
        item = sms_moments.qualify_items([], [copy.deepcopy(row)], LAST)[0]
        facets.append(shadow._facets(item, row, roster, registered))
    return shadow._blockers(facets[0], facets[1], acct)


def shared_pair(task_a, task_b, **b_changes):
    """Two rows that fully verify, on one thread, from two different emails,
    sharing one task ID. `b_changes` overrides row B so a test changes
    exactly one thing."""
    a = act('a', task_a, thread='t-shared', source='em-a',
            task_id=SHARED_TASK)
    b = act('b', task_b, thread='t-shared', source='em-b',
            task_id=SHARED_TASK)
    b.update(b_changes)
    return a, b


def assert_kept_both(result, blocker, existing_dropped=1):
    counts = result['counts']
    assert result['stood_down'] is False
    assert len(result['items']) == 2
    assert counts['shadow_merged'] == 0
    assert counts['shadow_kept'] == 2
    assert counts['existing_dropped'] == existing_dropped
    if existing_dropped:
        assert counts['existing_dropped_shadow_keeps'] == existing_dropped
    assert counts.get(f'shadow_keeps_because_{blocker}') == existing_dropped


# ---------------------------------------------------------------------------
# Positive controls
# ---------------------------------------------------------------------------

def test_p1_merges_a_verified_pair_the_existing_rules_keep_apart():
    a = act('a', UPLOAD, thread='t-1', source='em-1', task_id=SHARED_TASK)
    b = act('b', SUBMIT, thread='t-2', source='em-2', task_id=SHARED_TASK)
    assert len(live([a, b])) == 2          # existing rules keep both
    assert pair_blockers(a, b) == []
    res = run([a, b])
    assert res['stood_down'] is False
    c = res['counts']
    assert c['candidates_before_existing_rules'] == 2
    assert c['existing_kept'] == 2
    assert c['existing_dropped'] == 0
    assert c['shadow_merged'] == 1
    assert c['shadow_kept'] == 1
    assert c['existing_kept_shadow_merges'] == 1
    assert len(res['items']) == 1
    assert res['items'][0]['key'] == 'a'


def test_p3_identical_identifiers_do_not_block():
    a = act('a', 'Upload Form 2 to the school nurse', thread='t-1',
            source='em-1', task_id=SHARED_TASK)
    b = act('b', 'Submit Form 2 online to the school nurse', thread='t-2',
            source='em-2', task_id=SHARED_TASK)
    assert pair_blockers(a, b) == []
    res = run([a, b])
    assert res['stood_down'] is False
    assert res['counts']['shadow_merged'] == 1


def test_p2_same_thread_pair_is_dropped_by_both():
    a, b = shared_pair(UPLOAD, SUBMIT)
    assert len(live([a, b])) == 1
    res = run([a, b])
    c = res['counts']
    assert c['existing_dropped'] == 1
    assert c['existing_dropped_same_thread'] == 1
    assert c['existing_dropped_shadow_agrees'] == 1
    assert c.get('existing_dropped_shadow_keeps', 0) == 0
    assert c['shadow_merged'] == 1
    assert len(res['items']) == 1


# ---------------------------------------------------------------------------
# Must not merge: each starts from the verified pair and changes ONE thing
# ---------------------------------------------------------------------------

def test_different_programs_for_the_same_child_stay_apart():
    a, b = shared_pair(UPLOAD, UPLOAD, source_sender=SENDER_CAMP)
    assert_kept_both(run([a, b]), 'program_different')


def test_unknown_program_is_unverified_not_equal():
    a, b = shared_pair(UPLOAD, SUBMIT, source_sender=SENDER_STRANGER)
    a['source_sender'] = SENDER_STRANGER
    assert_kept_both(run([a, b]), 'program_unverified')


def test_different_recipients_stay_apart():
    front_office = "Upload Mia's immunization records to the front office"
    a, b = shared_pair(UPLOAD, front_office)
    assert_kept_both(run([a, b]), 'recipient_different')
    # With less shared wording and different threads the existing rules keep
    # both too; the module still names the reason.
    a2 = act('a', UPLOAD, thread='t-1', source='em-1', task_id=SHARED_TASK)
    b2 = act('b', "Upload vaccine records to the front office",
             thread='t-2', source='em-2', task_id=SHARED_TASK)
    assert len(live([a2, b2])) == 2
    assert pair_blockers(a2, b2) == ['recipient_different']


def test_consent_form_versus_vaccine_records_stay_apart():
    consent = "Upload Mia's consent form to the school nurse"
    a, b = shared_pair(UPLOAD, consent)
    assert_kept_both(run([a, b]), 'document_different')


def test_upload_versus_bring_in_stay_apart():
    bring = "Bring in Mia's immunization records to the school nurse"
    a, b = shared_pair(UPLOAD, bring)
    assert_kept_both(run([a, b]), 'delivery_different')


def test_overlapping_child_labels_stay_apart():
    a, b = shared_pair(UPLOAD, UPLOAD, child_name='Mia,Theo')
    assert_kept_both(run([a, b]), 'child_overlap')


@pytest.mark.parametrize('label', ['', 'Family', 'Unknown', 'Both'])
def test_unnamed_child_label_is_unverified(label):
    a, b = shared_pair(UPLOAD, UPLOAD, child_name=label)
    assert_kept_both(run([a, b]), 'child_unverified')


def test_child_not_on_the_roster_is_unverified():
    text = "Upload Zoe's immunization records to the school nurse"
    a, b = shared_pair(text, text)
    a['child_name'] = b['child_name'] = 'Zoe'
    assert_kept_both(run([a, b]), 'child_unverified')


def test_text_naming_another_roster_child_is_unverified():
    text = "Upload Theo's immunization records to the school nurse"
    a, b = shared_pair(text, text)       # labelled Mia, but names Theo
    assert_kept_both(run([a, b]), 'child_unverified')


def test_empty_roster_is_unverified():
    a, b = shared_pair(UPLOAD, SUBMIT)
    for roster in (None, []):
        res = run([a, b], children=roster)
        assert_kept_both(res, 'child_unverified')


def test_different_children_stay_apart():
    a = act('a', UPLOAD, kid='Mia', thread='t-1', source='em-1',
            task_id=SHARED_TASK)
    b = act('b', "Upload Theo's immunization records to the school nurse",
            kid='Theo', thread='t-1', source='em-1', task_id=SHARED_TASK)
    assert len(live([a, b])) == 2        # existing rules keep per-kid twins
    assert pair_blockers(a, b) == ['child_different']
    res = run([a, b])
    assert res['counts']['shadow_merged'] == 0
    assert len(res['items']) == 2


@pytest.mark.parametrize('text_a,text_b', [
    ('Upload Form A to the school nurse', 'Upload Form B to the school nurse'),
    ('Upload dose 1 record to the school nurse',
     'Upload dose 2 record to the school nurse'),
    ('Upload sketch #10 form to the school nurse',
     'Upload sketch #11 form to the school nurse'),
])
def test_different_numeric_identifiers_stay_apart(text_a, text_b):
    a = act('a', text_a, thread='t-1', source='em-1', task_id=SHARED_TASK)
    b = act('b', text_b, thread='t-2', source='em-2', task_id=SHARED_TASK)
    assert len(live([a, b])) == 1        # existing rules fold these twins
    assert pair_blockers(a, b) == ['identifier_different']
    res = run([a, b])
    assert_kept_both(res, 'identifier_different')
    assert res['counts']['existing_dropped_word_overlap'] == 1


@pytest.mark.parametrize('text_a,text_b', [
    ('Upload the consent form and email the waiver to the school nurse',
     'Email the consent form and upload the waiver to the school nurse'),
    ('Sign the consent form and upload the waiver to the school nurse',
     'Upload the consent form and sign the waiver to the school nurse'),
])
def test_compound_tasks_cannot_be_cross_assigned(text_a, text_b):
    a, b = shared_pair(text_a, text_b)
    assert pair_blockers(a, b) == ['compound_unverified']
    assert_kept_both(run([a, b]), 'compound_unverified')


def test_a_single_multi_valued_facet_still_verifies():
    a = act('a', 'Bring the signed consent form to the school nurse',
            task_id=SHARED_TASK)
    b = act('b', 'Sign and bring the consent form to the school nurse',
            task_id=SHARED_TASK)
    assert pair_blockers(a, b) == []


def test_plural_keyword_is_not_an_identifier():
    norm = shadow._normalize('Upload the forms and return in two weeks')
    assert not [i for i in shadow._identifiers(norm) if i.startswith('kw:')]
    for text in ('Form A', 'form #2', 'form#2', 'dose 1'):
        got = shadow._identifiers(shadow._normalize(text))
        assert any(i.startswith('kw:') for i in got), text


def test_singular_versus_plural_document_stays_apart():
    a, b = shared_pair('Upload the consent form to the school nurse',
                       'Upload the consent forms to the school nurse')
    assert pair_blockers(a, b) == ['document_different']


def test_via_the_portal_verifies():
    a = act('a', 'Send the consent form to the school nurse via the portal',
            task_id=SHARED_TASK)
    b = act('b', 'Upload the consent form to the school nurse',
            task_id=SHARED_TASK)
    assert pair_blockers(a, b) == []


def test_several_distinct_tasks_in_one_email_all_survive():
    rows = [
        act('a', UPLOAD, thread='t-1', source='em-1'),
        act('b', "Pay the field trip fee online", thread='t-1',
            source='em-1'),
        act('c', "Sign Mia's permission slip", thread='t-1', source='em-1'),
    ]
    assert len(live(rows)) == 1
    res = run(rows)
    c = res['counts']
    assert c['existing_kept'] == 1
    assert c['existing_dropped'] == 2
    assert c['existing_dropped_same_email'] == 2
    assert c['existing_dropped_shadow_keeps'] == 2
    assert c['shadow_merged'] == 0
    assert len(res['items']) == 3


def test_different_due_days_stay_apart():
    a, b = shared_pair(UPLOAD, SUBMIT, deadline=LATER_DAY)
    assert_kept_both(run([a, b]), 'due_day_different')


@pytest.mark.parametrize('deadline', ['', None, 'tomorrow', '2026-13-45'])
def test_missing_or_invalid_due_day_is_unverified(deadline):
    a, b = shared_pair(UPLOAD, SUBMIT, deadline=deadline)
    assert_kept_both(run([a, b]), 'due_day_unverified')


def test_different_obligations_stay_apart():
    a, b = shared_pair("Upload Mia's immunization records to the school nurse",
                       "Review Mia's immunization records with the school "
                       "nurse")
    blockers = pair_blockers(a, b)
    assert 'obligation_different' in blockers
    res = run([a, b])
    assert res['counts']['shadow_merged'] == 0
    assert len(res['items']) == 2


# ---------------------------------------------------------------------------
# Document types stay distinct; no merge without a verified common task ID
# ---------------------------------------------------------------------------

MED_AUTH = "Upload the medication authorization form to the school nurse"
MED_ADMIN = "Upload the medication administration form to the school nurse"


def test_medication_authorization_and_administration_forms_stay_apart():
    # No source ids, no task ids: existing rules and shadow both keep both.
    a = act('a', MED_AUTH)
    b = act('b', MED_ADMIN)
    assert 'document_different' in pair_blockers(a, b)
    res = run([a, b])
    assert res['stood_down'] is False
    assert len(res['items']) == 2
    assert res['counts']['shadow_merged'] == 0
    assert res['counts']['possible_matches_without_task_id'] == 0


def test_medication_forms_stay_apart_on_one_thread():
    a = act('a', MED_AUTH, thread='t-1', source='em-1')
    b = act('b', MED_ADMIN, thread='t-1', source='em-2')
    assert 'document_different' in pair_blockers(a, b)
    res = run([a, b])
    assert len(res['items']) == 2
    assert res['counts']['shadow_merged'] == 0
    assert res['counts']['possible_matches_without_task_id'] == 0


def test_a_common_task_id_does_not_merge_different_medication_forms():
    a, b = shared_pair(MED_AUTH, MED_ADMIN)
    assert pair_blockers(a, b) == ['document_different']
    res = run([a, b])
    assert len(res['items']) == 2
    assert res['counts']['shadow_merged'] == 0
    assert res['counts']['possible_matches_without_task_id'] == 0


def test_medication_form_is_its_own_document_too():
    a, b = shared_pair(MED_AUTH,
                       "Upload the medication form to the school nurse")
    assert pair_blockers(a, b) == ['document_different']


@pytest.mark.parametrize('doc_a,doc_b', [
    ('health form', 'physical form'),
    ('physical form', 'medical form'),
    ('health form', 'medical form'),
    ('immunization record', 'immunization certificate'),
    ('immunization record', 'immunization card'),
    ('permission slip', 'permission form'),
    ('waiver', 'release form'),
    ('emergency contact form', 'emergency card'),
    ('consent', 'consent form'),
    ('consent form', 'consent forms'),
    ('registration', 'registration form'),
    ('allergy plan', 'allergy action plan'),
    ('medication form', 'medicine authorization form'),
])
def test_document_wording_is_never_collapsed(doc_a, doc_b):
    a, b = shared_pair(f"Upload the {doc_a} to the school nurse",
                       f"Upload the {doc_b} to the school nurse")
    assert pair_blockers(a, b) == ['document_different']
    res = run([a, b])
    assert len(res['items']) == 2
    assert res['counts']['shadow_merged'] == 0


@pytest.mark.parametrize('doc_a,doc_b', [
    ('tuition', 'deposit'), ('tuition', 'balance'), ('balance', 'deposit'),
    ('invoice', 'fee'), ('payment', 'dues'),
])
def test_payment_wording_is_never_collapsed(doc_a, doc_b):
    a, b = shared_pair(f"Pay the {doc_a} online to the school nurse",
                       f"Pay the {doc_b} online to the school nurse")
    assert 'document_different' in pair_blockers(a, b)
    res = run([a, b])
    assert len(res['items']) == 2
    assert res['counts']['shadow_merged'] == 0


def test_the_narrow_vaccine_synonym_still_verifies():
    a, b = shared_pair("Upload vaccine records to the school nurse",
                       "Upload immunization records to the school nurse")
    assert pair_blockers(a, b) == []
    c, d = shared_pair("Upload shot records to the school nurse",
                       "Upload immunization records to the school nurse")
    assert pair_blockers(c, d) == []
    res = run([a, b])
    assert res['counts']['shadow_merged'] == 1


def test_a_matching_pair_without_task_ids_is_only_a_possible_match():
    a = act('a', UPLOAD, thread='t-1', source='em-1')
    b = act('b', SUBMIT, thread='t-2', source='em-2')
    assert pair_blockers(a, b) == ['task_id_unverified']
    res = run([a, b])
    c = res['counts']
    assert res['stood_down'] is False
    assert len(res['items']) == 2
    assert c['shadow_merged'] == 0
    assert c['existing_kept_shadow_merges'] == 0
    assert c['possible_matches_without_task_id'] == 1


def test_same_thread_pair_without_task_ids_is_kept_by_the_shadow():
    a = act('a', UPLOAD, thread='t-1', source='em-1')
    b = act('b', SUBMIT, thread='t-1', source='em-2')
    assert len(live([a, b])) == 1
    res = run([a, b])
    c = res['counts']
    assert len(res['items']) == 2
    assert c['existing_dropped_shadow_keeps'] == 1
    assert c['shadow_keeps_because_task_id_unverified'] == 1
    assert c['possible_matches_without_task_id'] == 1
    assert c['existing_dropped_shadow_agrees'] == 0


def test_a_task_id_on_one_side_only_is_unverified():
    a, b = shared_pair(UPLOAD, SUBMIT)
    b.pop('task_id')
    assert pair_blockers(a, b) == ['task_id_unverified']
    res = run([a, b])
    assert len(res['items']) == 2
    assert res['counts']['possible_matches_without_task_id'] == 1


def test_different_task_ids_stay_apart():
    a, b = shared_pair(UPLOAD, SUBMIT, task_id='task-other')
    assert pair_blockers(a, b) == ['task_id_different']
    res = run([a, b])
    assert len(res['items']) == 2
    assert res['counts']['shadow_merged'] == 0
    assert res['counts']['possible_matches_without_task_id'] == 0
    assert res['counts']['shadow_keeps_because_task_id_different'] == 1


def test_a_common_task_id_does_not_rescue_another_blocker():
    bring = "Bring in Mia's immunization records to the school nurse"
    a, b = shared_pair(UPLOAD, bring)
    assert pair_blockers(a, b) == ['delivery_different']
    assert_kept_both(run([a, b]), 'delivery_different')


def test_a_blank_task_id_is_no_task_id():
    a, b = shared_pair(UPLOAD, SUBMIT, task_id='  ')
    assert pair_blockers(a, b) == ['task_id_unverified']


def test_possible_matches_are_counted_once_per_candidate():
    rows = [act('a', UPLOAD, thread='t-1', source='em-1'),
            act('b', SUBMIT, thread='t-2', source='em-2'),
            act('c', "Submit Mia's vaccine records online to the school nurse",
                thread='t-3', source='em-3')]
    res = run(rows)
    assert len(res['items']) == 3
    assert res['counts']['possible_matches_without_task_id'] == 2


def test_possible_matches_count_is_always_present():
    assert 'possible_matches_without_task_id' in shadow.REASON_CODES
    for rows in ([], [act('a', UPLOAD)], [act('a', MED_AUTH),
                                         act('b', MED_ADMIN)]):
        res = run(rows)
        assert res['stood_down'] is False
        assert res['counts']['possible_matches_without_task_id'] in (0, 1)
    assert run([])['counts']['possible_matches_without_task_id'] == 0


def test_document_values_never_enter_counts():
    a, b = shared_pair(MED_AUTH, MED_ADMIN)
    for code in run([a, b])['counts']:
        assert code in shadow.REASON_CODES
        assert 'medication' not in code


def test_two_accounts_never_see_each_others_rows():
    rows_a = [act('a1', UPLOAD, thread='t-1', source='em-1',
                  user_id='acct-a', task_id='task-a'),
              act('a2', SUBMIT, thread='t-2', source='em-2',
                  user_id='acct-a', task_id='task-a')]
    rows_b = [act('b1', UPLOAD, thread='t-1', source='em-1',
                  user_id='acct-b', task_id='task-b'),
              act('b2', SUBMIT, thread='t-2', source='em-2',
                  user_id='acct-b', task_id='task-b')]
    first = run(rows_a, acct='acct-a')
    other = run(rows_b, acct='acct-b')
    again = run(rows_a, acct='acct-a')
    assert first == again
    assert [i['key'] for i in first['items']] == ['a1']
    assert [i['key'] for i in other['items']] == ['b1']
    assert first['counts'] == other['counts']
    mutable = [name for name, value in vars(shadow).items()
               if not name.startswith('__')
               and isinstance(value, (dict, list, set, bytearray))]
    assert mutable == []


def _spy_qualify(monkeypatch):
    calls = []
    real = shadow._live_qualify

    def spy(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(shadow, '_live_qualify', spy)
    return calls


def _mia_rows():
    return [act('a1', UPLOAD, thread='t-1', source='em-1', user_id='acct-a',
                task_id='task-a'),
            act('a2', SUBMIT, thread='t-2', source='em-2', user_id='acct-a',
                task_id='task-a')]


def _theo_rows():
    text = "Upload Theo's immunization records to the school nurse"
    return [act('b1', text, kid='Theo', thread='t-3', source='em-3',
                user_id='acct-b', task_id='task-b')]


def _assert_nothing_handed_back(res, code, existing=None):
    assert res['stood_down'] is True
    assert res['counts'] == {code: 1}
    assert res['items'] == []
    if existing is not None:
        assert res['items'] is not existing


def test_one_list_mixing_two_accounts_hands_back_nothing():
    rows = _mia_rows() + _theo_rows()
    res = run(rows, acct='acct-a')
    _assert_nothing_handed_back(res, 'stood_down_mixed_accounts')
    existing = live(rows)
    assert existing
    res = run(rows, acct='acct-a', existing=existing)
    _assert_nothing_handed_back(res, 'stood_down_mixed_accounts', existing)


def test_a_foreign_event_row_stands_down():
    events = [evt('e1', 'Pajama Day', kid='Theo', user_id='acct-b')]
    res = run(_mia_rows(), events=events, acct='acct-a')
    _assert_nothing_handed_back(res, 'stood_down_mixed_accounts')


@pytest.mark.parametrize('stamp', ['absent', 'blank'])
def test_unstamped_action_rows_hand_back_nothing(stamp):
    a, b = shared_pair(UPLOAD, SUBMIT)
    for row in (a, b):
        if stamp == 'absent':
            row.pop('user_id')
        else:
            row['user_id'] = '  '
    res = run([a, b])
    _assert_nothing_handed_back(res, 'stood_down_missing_account')
    existing = live([a, b])
    res = run([a, b], existing=existing)
    _assert_nothing_handed_back(res, 'stood_down_missing_account', existing)


def test_one_unstamped_row_among_stamped_rows_stands_down():
    a, b = shared_pair(UPLOAD, SUBMIT)
    b.pop('user_id')
    res = run([a, b])
    _assert_nothing_handed_back(res, 'stood_down_missing_account')


@pytest.mark.parametrize('stamp', ['absent', 'blank'])
def test_an_unstamped_event_row_stands_down(stamp):
    event = evt('e1', 'Pajama Day', kid='Theo', thread='t-4', source='em-4',
                user_id=None if stamp == 'absent' else '')
    rows = _mia_rows()
    res = run(rows, events=[event], acct='acct-a')
    _assert_nothing_handed_back(res, 'stood_down_missing_account')
    existing = live(rows, [event])
    res = run(rows, events=[event], acct='acct-a', existing=existing)
    _assert_nothing_handed_back(res, 'stood_down_missing_account', existing)


def test_a_foreign_row_beats_an_unstamped_row():
    rows = _mia_rows() + _theo_rows()
    rows.append(act('c1', SUBMIT, thread='t-9', source='em-9', user_id=None))
    res = run(rows, acct='acct-a')
    _assert_nothing_handed_back(res, 'stood_down_mixed_accounts')


def test_a_child_row_stamped_for_another_account_stands_down():
    kids = copy.deepcopy(CHILDREN)
    kids[1]['user_id'] = 'acct-b'
    res = run(_mia_rows(), children=kids, acct='acct-a')
    _assert_nothing_handed_back(res, 'stood_down_mixed_accounts')


def test_child_rows_without_a_stamp_or_with_ours_are_fine():
    kids = copy.deepcopy(CHILDREN)
    kids[0]['user_id'] = 'acct-a'
    res = run(_mia_rows(), children=kids, acct='acct-a')
    assert res['stood_down'] is False
    assert res['counts']['shadow_merged'] == 1


@pytest.mark.parametrize('account_id', ['', '   ', None])
def test_blank_account_id_hands_back_nothing(account_id):
    a, b = shared_pair(UPLOAD, SUBMIT)
    res = shadow.shadow_compare(account_id, [], [a, b], LAST, CHILDREN)
    _assert_nothing_handed_back(res, 'stood_down_no_account')
    existing = live([a, b])
    res = shadow.shadow_compare(account_id, [], [a, b], LAST, CHILDREN,
                                existing)
    _assert_nothing_handed_back(res, 'stood_down_no_account', existing)


def test_the_live_qualifier_is_never_asked_before_ownership_is_proven(
        monkeypatch):
    calls = _spy_qualify(monkeypatch)
    mixed = _mia_rows() + _theo_rows()
    unstamped = [act('a', UPLOAD, user_id=None)]
    shadow.shadow_compare('acct-a', [], mixed, LAST, CHILDREN, live(mixed))
    shadow.shadow_compare('acct-a', [], unstamped, LAST, CHILDREN)
    shadow.shadow_compare('', [], _mia_rows(), LAST, CHILDREN)
    shadow.shadow_compare(None, [], _mia_rows(), LAST, CHILDREN)
    kids = copy.deepcopy(CHILDREN)
    kids[0]['user_id'] = 'acct-b'
    shadow.shadow_compare('acct-a', [], _mia_rows(), LAST, kids)
    assert calls == []
    shadow.shadow_compare('acct-a', [], _mia_rows(), LAST, CHILDREN)
    assert calls


def test_pair_level_account_check_still_blocks_an_unstamped_row():
    a, b = shared_pair(UPLOAD, SUBMIT)
    a.pop('user_id')
    assert 'account_unverified' in pair_blockers(a, b)
    b2 = act('b2', SUBMIT, task_id=SHARED_TASK, user_id='acct-other')
    assert 'account_unverified' in pair_blockers(
        act('a2', UPLOAD, task_id=SHARED_TASK), b2)


def test_an_action_and_an_event_about_one_thing_both_stay():
    action = act('a', "Dress Theo for Splash Day at Cedar Ridge", kid='Theo',
                 thread='t-1', source='em-1')
    event = evt('e1', 'Splash Day (Week 2)', kid='Theo', thread='t-2',
                source='em-2')
    assert len(live([action], [event])) == 1       # existing rule 3
    res = run([action], [event])
    c = res['counts']
    assert c['existing_dropped'] == 1
    assert c['existing_dropped_word_overlap'] == 1
    assert c['shadow_keeps_because_not_two_tasks'] == 1
    assert c['shadow_merged'] == 0
    assert len(res['items']) == 2


def test_unexplained_wording_keeps_both():
    a, b = shared_pair(
        "Sign the field trip consent form and return to Ms. Rivera in the "
        "folder",
        "Sign the photo consent form and return to Ms. Rivera in the folder")
    assert len(live([a, b])) == 1
    res = run([a, b])
    assert_kept_both(res, 'detail_different')
    assert pair_blockers(a, b) == ['detail_different']


def test_identical_leftover_wording_still_keeps_both():
    text = "Upload the sunscreen consent form to the school nurse"
    a, b = shared_pair(text, text.replace('Upload', 'Submit') + ' online')
    assert pair_blockers(a, b) == ['detail_unverified']


def test_unstated_recipient_is_unverified():
    a, b = shared_pair(UPLOAD, "Upload Mia's immunization records")
    assert_kept_both(run([a, b]), 'recipient_unverified')


def test_unstated_delivery_is_unverified():
    a, b = shared_pair(UPLOAD,
                       "Submit Mia's immunization records to the school nurse")
    assert_kept_both(run([a, b]), 'delivery_unverified')


def test_unstated_document_is_unverified():
    a, b = shared_pair(UPLOAD, "Upload Mia's paperwork to the school nurse")
    blockers = pair_blockers(a, b)
    assert 'document_different' in blockers or 'document_unverified' \
        in blockers
    res = run([a, b])
    assert res['counts']['shadow_merged'] == 0


def test_recipient_after_an_infinitive_is_not_a_recipient():
    facets = shadow._recipients(
        shadow._normalize("Return the form to sign by Friday"))
    assert facets == set()


def test_honorific_period_does_not_end_the_recipient():
    got = shadow._recipients(
        shadow._normalize("Send it to Dr. Larkin by email"))
    assert got == {'dr larkin'}


# ---------------------------------------------------------------------------
# What the existing rules already drop is tracked separately
# ---------------------------------------------------------------------------

def test_existing_drop_same_email():
    rows = [act('a', UPLOAD, thread='t-1', source='em-1'),
            act('b', "Pay the field trip fee online", thread='t-2',
                source='em-1')]
    c = run(rows)['counts']
    assert c['existing_dropped'] == 1
    assert c['existing_dropped_same_email'] == 1
    assert 'existing_dropped_same_thread' not in c


def test_existing_drop_same_thread():
    rows = [act('a', UPLOAD, thread='t-1', source='em-1'),
            act('b', "Pay the field trip fee online", thread='t-1',
                source='em-2')]
    c = run(rows)['counts']
    assert c['existing_dropped_same_thread'] == 1
    assert 'existing_dropped_same_email' not in c


def test_existing_drop_same_text():
    rows = [act('a', UPLOAD, thread='t-1', source='em-1'),
            act('b', UPLOAD + '.', thread='t-2', source='em-2')]
    c = run(rows)['counts']
    assert c['existing_dropped_same_text'] == 1


def test_existing_drop_word_overlap():
    rows = [act('a', UPLOAD, thread='t-1', source='em-1'),
            act('b', "Upload Mia's vaccine records to the school nurse",
                thread='t-2', source='em-2')]
    c = run(rows)['counts']
    assert c['existing_dropped'] == 1
    assert c['existing_dropped_word_overlap'] == 1


def test_connective_fragments_never_become_candidates():
    rows = [act('a', UPLOAD, thread='t-1', source='em-1'),
            act('b', 'Alternatively, mail a check to the front office',
                thread='t-2', source='em-2')]
    res = run(rows)
    assert res['counts']['candidates_before_existing_rules'] == 1
    assert len(res['items']) == 1


def test_rows_not_yet_surfaced_never_become_candidates():
    rows = [act('a', UPLOAD, thread='t-1', source='em-1'),
            act('b', SUBMIT, thread='t-2', source='em-2',
                created_at='2026-02-01 00:00:00')]
    res = run(rows)
    assert res['counts']['candidates_before_existing_rules'] == 1
    assert res['counts']['shadow_merged'] == 0


def test_no_digest_sent_means_no_candidates():
    rows = [act('a', UPLOAD, thread='t-1', source='em-1')]
    res = shadow.shadow_compare(ACCT, [], rows, None, CHILDREN)
    assert res['stood_down'] is False
    assert res['counts']['candidates_before_existing_rules'] == 0
    assert res['items'] == []


def test_empty_input_is_a_clean_success():
    res = run([])
    assert res['stood_down'] is False
    assert res['items'] == []
    assert res['counts']['candidates_before_existing_rules'] == 0


def test_baseline_mismatch_hands_back_the_existing_rules_own_answer():
    rows = [act('a', UPLOAD, thread='t-1', source='em-1')]
    wrong = [{'kind': 'form_due', 'priority': 0, 'text': 'Something else',
              'kid': 'Mia', 'key': 'a', 'source': 'em-1', 'thread': 't-1',
              'sender': SENDER_SCHOOL}]
    res = run(rows, existing=wrong)
    assert res['stood_down'] is True
    assert res['counts'] == {'stood_down_baseline_mismatch': 1}
    assert res['items'] == live(rows)
    assert res['items'] is not wrong


def test_matching_existing_items_may_carry_a_program_key():
    rows = [act('a', UPLOAD, thread='t-1', source='em-1')]
    existing = live(rows)
    existing[0]['program'] = 'Maplewood Elementary'
    res = run(rows, existing=existing)
    assert res['stood_down'] is False


# ---------------------------------------------------------------------------
# Safety invariants
# ---------------------------------------------------------------------------

def _scenarios():
    """(name, kwargs) covering success and every stand-down path."""
    ok = [act('a', UPLOAD, thread='t-1', source='em-1'),
          act('b', SUBMIT, thread='t-2', source='em-2')]
    mixed = [act('a', UPLOAD, thread='t-1', source='em-1', user_id='acct-a'),
             act('b', SUBMIT, thread='t-2', source='em-2', user_id='acct-b')]
    unstamped = [act('a', UPLOAD, thread='t-1', source='em-1',
                     user_id=None)]
    events = [evt('e1', 'Pajama Day', kid='Theo', thread='t-3',
                  source='em-3')]
    wrong = [{'kind': 'form_due', 'priority': 0, 'text': 'Other',
              'kid': '', 'key': 'zz', 'source': '', 'thread': '',
              'sender': ''}]
    return [
        ('success', dict(acct=ACCT, actions=ok, events=events,
                         existing=live(ok, events))),
        ('success_no_existing', dict(acct=ACCT, actions=ok, events=events,
                                     existing=None)),
        ('no_account', dict(acct='', actions=ok, events=events,
                            existing=live(ok, events))),
        ('mixed', dict(acct='acct-a', actions=mixed, events=[],
                       existing=live(mixed))),
        ('unstamped', dict(acct=ACCT, actions=unstamped, events=[],
                           existing=live(unstamped))),
        ('mismatch', dict(acct=ACCT, actions=ok, events=events,
                          existing=wrong)),
    ]


@pytest.mark.parametrize('name', [s[0] for s in _scenarios()])
def test_inputs_are_never_mutated(name):
    kw = dict(_scenarios())[name]
    snap = copy.deepcopy(kw)
    children = copy.deepcopy(CHILDREN)
    res = shadow.shadow_compare(kw['acct'], kw['events'], kw['actions'],
                                LAST, children, kw['existing'])
    assert kw == snap
    assert children == CHILDREN
    assert isinstance(res['items'], list)


@pytest.mark.parametrize('stage', [
    '_live_qualify', '_live_consolidate', '_candidates', '_replay_existing',
    '_roster', '_facets', '_blockers', '_replay_shadow', '_drop_label',
])
def test_inputs_are_never_mutated_on_a_forced_error(stage, monkeypatch):
    rows = [act('a', UPLOAD, thread='t-1', source='em-1'),
            act('b', "Upload Mia's immunization records to the front office",
                thread='t-1', source='em-2')]
    existing = live(rows)
    snap = copy.deepcopy((rows, existing, CHILDREN))
    _boom(monkeypatch, stage)
    res = shadow.shadow_compare(ACCT, [], rows, LAST, CHILDREN, existing)
    assert (rows, existing, CHILDREN) == snap
    assert res['stood_down'] is True


def test_returned_items_are_copies():
    rows = [act('a', UPLOAD, thread='t-1', source='em-1'),
            act('b', "Pay the field trip fee online", thread='t-2',
                source='em-2')]
    snap = copy.deepcopy(rows)
    res = run(rows)
    assert len(res['items']) == 2
    for item in res['items']:
        item['text'] = 'MUTATED'
        item['kid'] = 'MUTATED'
    assert rows == snap
    again = run(rows)
    assert all(i['text'] != 'MUTATED' for i in again['items'])


def test_returned_text_is_the_live_text_byte_for_byte():
    rows = [act('a', UPLOAD, thread='t-1', source='em-1'),
            act('b', SUBMIT, thread='t-2', source='em-2'),
            act('c', "Pay the field trip fee online", kid='Theo',
                thread='t-3', source='em-3')]
    events = [evt('e1', 'Pajama Day  ', kid='Theo', thread='t-4',
                  source='em-4')]
    per_row = {}
    for row in rows:
        per_row[row['item_id']] = live([row])[0]['text']
    per_row['e1'] = live([], events)[0]['text']
    res = run(rows, events)
    assert res['items']
    for item in res['items']:
        assert item['text'] == per_row[item['key']]


def test_counts_keys_and_values_are_closed_and_plain():
    for _name, kw in _scenarios():
        res = shadow.shadow_compare(kw['acct'], kw['events'], kw['actions'],
                                    LAST, CHILDREN, kw['existing'])
        for key, value in res['counts'].items():
            assert key in shadow.REASON_CODES
            assert re.fullmatch(r'[a-z_]+', key)
            assert type(value) is int


def test_every_reason_code_is_lowercase_underscore():
    assert all(re.fullmatch(r'[a-z_]+', c) for c in shadow.REASON_CODES)


def test_every_blocker_has_a_reason_code():
    for code in shadow._BLOCKERS:
        assert f'shadow_keeps_because_{code}' in shadow.REASON_CODES


def test_counts_line_drops_unknown_keys_and_non_int_values():
    line = shadow.counts_line({
        'shadow_kept': 2, 'existing_kept': 3, 'not_a_code': 1,
        'shadow_merged': True, 'existing_dropped': 1.0,
        'shadow_keeps_because_detail_different': '4',
        'child_name': 9,
    })
    assert line == '[sms-dup-shadow] existing_kept=3 shadow_kept=2'


def test_counts_line_survives_garbage():
    assert shadow.counts_line(None) == '[sms-dup-shadow]'
    assert shadow.counts_line('nope') == '[sms-dup-shadow]'
    assert shadow.counts_line({}) == '[sms-dup-shadow]'


def test_counts_line_is_sorted():
    line = shadow.counts_line({'shadow_kept': 1, 'existing_kept': 2,
                               'existing_dropped': 0})
    assert line == ('[sms-dup-shadow] existing_dropped=0 existing_kept=2 '
                    'shadow_kept=1')


SENTINELS = ('zqxkidname', 'zqxtasktext', 'zqxsender', 'zqxmedicine',
             'zqxboom', 'zqxacct', 'zqxitemid')


def _pii_rows():
    sender = 'Zqxsender Elementary <zqxsender@zqxschool.example>'
    return [
        act('zqxitemid1', "Upload Zqxkidname's zqxmedicine immunization "
            "records to the zqxtasktext nurse", kid='Zqxkidname',
            thread='zqx-t1', source='zqx-e1', sender=sender,
            user_id='zqxacct'),
        act('zqxitemid2', "Submit zqxmedicine vaccine records online to the "
            "zqxtasktext nurse", kid='Zqxkidname', thread='zqx-t2',
            source='zqx-e2', sender=sender, user_id='zqxacct'),
    ]


def _assert_no_sentinels(*blobs):
    joined = ' '.join(str(b) for b in blobs).lower()
    for s in SENTINELS:
        assert s not in joined


def test_counts_carry_no_personal_text(capsys):
    roster = [{'name': 'Zqxkidname Q', 'school': 'Zqxsender Elementary'}]
    res = shadow.shadow_compare('zqxacct', [], _pii_rows(), LAST, roster)
    _assert_no_sentinels(repr(res['counts']),
                         shadow.counts_line(res['counts']))
    captured = capsys.readouterr()
    assert captured.out == '' and captured.err == ''


def test_a_forced_error_message_never_reaches_counts(monkeypatch, capsys):
    def boom(*a, **k):
        raise RuntimeError('zqxboom zqxkidname zqxmedicine')

    monkeypatch.setattr(shadow, '_facets', boom)
    roster = [{'name': 'Zqxkidname Q', 'school': 'Zqxsender Elementary'}]
    res = shadow.shadow_compare('zqxacct', [], _pii_rows(), LAST, roster)
    assert res['stood_down'] is True
    assert res['counts'] == {'stood_down_error': 1}
    _assert_no_sentinels(repr(res['counts']),
                         shadow.counts_line(res['counts']))
    captured = capsys.readouterr()
    assert captured.out == '' and captured.err == ''


def _boom(monkeypatch, stage):
    def boom(*a, **k):
        raise RuntimeError('zqxboom')
    monkeypatch.setattr(shadow, stage, boom)


@pytest.mark.parametrize('stage', [
    '_live_qualify', '_live_consolidate', '_candidates', '_replay_existing',
    '_roster', '_facets', '_blockers', '_replay_shadow', '_drop_label',
])
def test_forced_error_in_any_stage_stands_down(stage, monkeypatch):
    rows = [act('a', UPLOAD, thread='t-1', source='em-1'),
            act('b', "Upload Mia's immunization records to the front office",
                thread='t-1', source='em-2')]
    existing = live(rows)
    _boom(monkeypatch, stage)
    res = shadow.shadow_compare(ACCT, [], rows, LAST, CHILDREN, existing)
    assert res['stood_down'] is True
    assert res['counts'] == {'stood_down_error': 1}
    if stage == '_live_qualify':
        # The baseline is not proven yet, so nothing is handed back.
        assert res['items'] == []
    else:
        assert res['items'] is existing
        assert res['items'] == live(rows)


@pytest.mark.parametrize('stage', [
    '_candidates', '_replay_existing', '_roster', '_facets', '_blockers',
    '_replay_shadow', '_drop_label', '_live_consolidate',
])
def test_forced_error_falls_back_to_the_existing_answer(stage, monkeypatch):
    rows = [act('a', UPLOAD, thread='t-1', source='em-1'),
            act('b', "Upload Mia's immunization records to the front office",
                thread='t-1', source='em-2')]
    expected = live(rows)
    _boom(monkeypatch, stage)
    res = shadow.shadow_compare(ACCT, [], rows, LAST, CHILDREN)
    assert res['stood_down'] is True
    assert res['counts'] == {'stood_down_error': 1}
    assert res['items'] == expected


def test_forced_error_before_any_baseline_returns_an_empty_list(monkeypatch):
    _boom(monkeypatch, '_live_qualify')
    res = shadow.shadow_compare(ACCT, [], [act('a', UPLOAD)], LAST, CHILDREN)
    assert res['stood_down'] is True
    assert res['counts'] == {'stood_down_error': 1}
    assert res['items'] == []


def test_the_live_consolidate_raising_is_contained(monkeypatch):
    rows = [act('a', UPLOAD, thread='t-1', source='em-1')]

    def boom(items):
        raise RuntimeError('zqxboom')

    monkeypatch.setattr(sms_moments, '_consolidate', boom)
    res = shadow.shadow_compare(ACCT, [], rows, LAST, CHILDREN)
    assert res['stood_down'] is True
    assert res['counts'] == {'stood_down_error': 1}


@pytest.mark.parametrize('bad', [object(), 5, [object()], [None],
                                 ['not a row']])
def test_garbage_input_never_raises(bad):
    for events, actions in ((bad, []), ([], bad)):
        res = shadow.shadow_compare(ACCT, events, actions, LAST, CHILDREN)
        assert res['stood_down'] is True
        assert res['counts'] == {'stood_down_error': 1}


def test_garbage_existing_items_never_raise():
    res = shadow.shadow_compare(ACCT, [], [act('a', UPLOAD)], LAST,
                                CHILDREN, 'not a list')
    assert res['stood_down'] is True
    assert res['counts'] == {'stood_down_error': 1}
    assert res['items'] == []


# ---------------------------------------------------------------------------
# Byte-for-byte parity of the live SMS text
# ---------------------------------------------------------------------------

LONG_TASK = (
    "Return the signed Cedar Ridge Day Camp medical authorization packet, "
    "the swim test waiver, the sunscreen consent slip and the allergy "
    "action plan to the front office before the first day of camp starts")

GOLDEN_FIRST_EVER = (
    "Due tomorrow: Upload Mia's immunization records to the school nurse."
    " - DailyNest Reply STOP to opt out.")
GOLDEN_LONG = (
    "Due tomorrow: Return the signed Cedar Ridge Day Camp medical "
    "authorization packet, the swim test waiver, the sunscreen consent "
    "slip and the... - DailyNest")
GOLDEN_MULTI = (
    "Due tomorrow, Mia: Upload Mia's immunization records to the school "
    "nurse. Sign Mia's permission slip. Theo: Pay Theo's field trip fee "
    "online. Return Theo's library book. Pajama Day tomorrow! Lay out "
    "pajamas for Theo tonight. - DailyNest")


def _scenario_rows(name):
    if name == 'first_ever':
        return [], [act('a', UPLOAD, thread='t-1', source='em-1')], True
    if name == 'long':
        return [], [act('a', LONG_TASK, thread='t-1', source='em-1')], False
    return ([evt('e1', 'Pajama Day', kid='Theo', thread='t-5',
                 source='em-5')],
            [act('a', UPLOAD, thread='t-1', source='em-1'),
             act('b', "Pay Theo's field trip fee online", kid='Theo',
                 thread='t-2', source='em-2'),
             act('c', "Sign Mia's permission slip", thread='t-3',
                 source='em-3'),
             act('d', "Return Theo's library book", kid='Theo',
                 thread='t-4', source='em-4')],
            False)


GOLDENS = {'first_ever': GOLDEN_FIRST_EVER, 'long': GOLDEN_LONG,
           'multi': GOLDEN_MULTI}


def _live_text(events, actions, first_ever):
    items = sms_moments.qualify_items(events, actions, LAST)
    sms_moments.attach_programs(items, CHILDREN)
    return sms_moments.build_moment_text(items, first_ever=first_ever)


@pytest.mark.parametrize('forced_error', [False, True])
@pytest.mark.parametrize('name', ['first_ever', 'long', 'multi'])
def test_live_text_is_byte_identical_around_a_shadow_run(
        name, forced_error, monkeypatch):
    events, actions, first_ever = _scenario_rows(name)
    before = _live_text(events, actions, first_ever)
    assert before == GOLDENS[name]
    snap = copy.deepcopy((events, actions))
    if forced_error:
        _boom(monkeypatch, '_facets')
    res = shadow.shadow_compare(ACCT, events, actions, LAST, CHILDREN)
    assert res['stood_down'] is forced_error
    assert (events, actions) == snap
    assert _live_text(events, actions, first_ever) == before == GOLDENS[name]


def test_long_item_is_truncated_before_the_signature():
    assert GOLDEN_LONG.endswith('... - DailyNest')
    assert len(GOLDEN_LONG) <= 160
    assert GOLDEN_FIRST_EVER.endswith(' Reply STOP to opt out.')


@pytest.mark.parametrize('name', ['first_ever', 'long', 'multi'])
def test_text_built_from_stand_down_items_equals_the_live_text(
        name, monkeypatch):
    events, actions, first_ever = _scenario_rows(name)
    existing = sms_moments.qualify_items(copy.deepcopy(events),
                                         copy.deepcopy(actions), LAST)
    _boom(monkeypatch, '_facets')
    res = shadow.shadow_compare(ACCT, events, actions, LAST, CHILDREN,
                                existing)
    assert res['stood_down'] is True
    assert res['counts'] == {'stood_down_error': 1}
    assert res['items'] is existing
    items = copy.deepcopy(res['items'])
    sms_moments.attach_programs(items, CHILDREN)
    assert sms_moments.build_moment_text(items, first_ever=first_ever) \
        == GOLDENS[name]


# --- database-backed parity (preview, endpoint, delivery) -------------------

DB_EMAIL = 'parent@maplewood.example'
GOLDEN_DB_BODY = (
    "Due tomorrow, Mia: Upload Mia's immunization records to the school "
    "nurse. Theo: Pay Theo's field trip fee online. Pajama Day tomorrow! "
    "Lay out pajamas for Theo tonight. - DailyNest Reply STOP to opt out.")


@pytest.fixture
def sms_flags(monkeypatch):
    monkeypatch.setenv('SMS_ENABLED', '1')
    monkeypatch.setenv('SMS_MOMENTS_ENABLED', '1')


def _seed(db):
    uid = db.create_user(DB_EMAIL, 'google-' + DB_EMAIL, 'Parent')
    db.update_user(uid, onboarding_complete=1, timezone='America/New_York')
    db.set_user_sms_optin(uid, '+12025550123')
    db.add_action_item(item_id='ai1', task=UPLOAD, user_id=uid,
                       deadline=TOMORROW, child_name='Mia',
                       item_type='action')
    db.add_action_item(item_id='ai2', task="Pay Theo's field trip fee online",
                       user_id=uid, deadline=TOMORROW, child_name='Theo',
                       item_type='action')
    db.add_pending_event(event_id='ev1', title='Pajama Day',
                         start_time=TOMORROW, child_name='Theo', user_id=uid)
    with db._connection() as conn:
        conn.execute("UPDATE action_items SET created_at = ?", (OLD,))
        conn.execute("UPDATE pending_events SET created_at = ?", (OLD,))
    db.log_digest(1, 1, 'digest body', user_id=uid)
    return uid


def _shadow_on_db_rows(db, uid):
    events = db.get_moment_candidate_events(uid, TOMORROW)
    actions = db.get_moment_candidate_actions(uid, TOMORROW)
    for row in events + actions:
        row['user_id'] = uid
    last = sms_moments._ts_str(db.get_last_digest_sent_at(uid))
    return shadow.shadow_compare(uid, events, actions, last,
                                 db.get_user_children(uid))


def test_preview_parity_around_a_shadow_run(temp_db, sms_flags):
    uid = _seed(temp_db)
    user = temp_db.get_user(uid)
    before = copy.deepcopy(
        sms_moments.evaluate_user(temp_db, user, NOW_IN_WINDOW))
    assert before['body'] == GOLDEN_DB_BODY
    res = _shadow_on_db_rows(temp_db, uid)
    assert res['stood_down'] is False
    after = copy.deepcopy(
        sms_moments.evaluate_user(temp_db, user, NOW_IN_WINDOW))
    assert after == before
    assert after['body'] == GOLDEN_DB_BODY


def test_moment_preview_endpoint_parity(client, temp_db, sms_flags,
                                        monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'testadminkey')
    monkeypatch.setattr(sms_moments, '_local_now',
                        lambda tz, now=None: NOW_IN_WINDOW)
    uid = _seed(temp_db)
    url = ('/admin/sms/moment-preview?key=testadminkey'
           f'&user={DB_EMAIL.replace("@", "%40")}')
    before = client.get(url).get_json()
    assert before['body'] == GOLDEN_DB_BODY
    _shadow_on_db_rows(temp_db, uid)
    after = client.get(url).get_json()
    assert after == before


def test_delivery_parity_after_the_shadow_has_run(temp_db, sms_flags,
                                                  monkeypatch):
    uid = _seed(temp_db)
    _shadow_on_db_rows(temp_db, uid)
    sends = []

    def _fake_send(to, body, db=None, user_tz='America/New_York',
                   force=False):
        sends.append({'to': to, 'body': body, 'force': force})
        return {'sent': True}

    monkeypatch.setattr(sms_moments.sms_service, 'send_sms', _fake_send)
    result = sms_moments.run_moment_tick(temp_db, NOW_IN_WINDOW)
    assert result['sent'] == [(DB_EMAIL, 'sent')]
    assert [s['body'] for s in sends] == [GOLDEN_DB_BODY]
    assert sends[0]['force'] is False


# ---------------------------------------------------------------------------
# Inertness
# ---------------------------------------------------------------------------

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULE_PATH = os.path.join(REPO_ROOT, 'sms_duplicate_shadow.py')
_SKIP_DIRS = {'tests', 'venv', 'env', 'node_modules', 'site-packages',
              '__pycache__'}


def test_nothing_else_mentions_the_module():
    offenders = []
    for root, dirs, files in os.walk(REPO_ROOT):
        dirs[:] = [d for d in dirs
                   if not d.startswith('.') and d not in _SKIP_DIRS]
        for name in files:
            path = os.path.join(root, name)
            if not name.endswith('.py') or path == MODULE_PATH:
                continue
            with open(path, encoding='utf-8', errors='ignore') as fh:
                if 'sms_duplicate_shadow' in fh.read():
                    offenders.append(os.path.relpath(path, REPO_ROOT))
    assert offenders == []


def test_sms_moments_does_not_mention_the_module():
    with open(os.path.join(REPO_ROOT, 'sms_moments.py'),
              encoding='utf-8') as fh:
        assert 'sms_duplicate_shadow' not in fh.read()


_ALLOWED_IMPORTS = {'copy', 're', 'datetime', 'sms_moments'}
_ALLOWED_SMS_ATTRS = {
    'qualify_items', '_consolidate', '_clean', '_content_words', '_kid_set',
    '_squash', '_ts_str', '_registered_programs', '_program_from_registered',
    '_program_from_display_name', '_text_names_program'}
_FORBIDDEN_CALLS = {'print', 'open', 'eval', 'exec', '__import__'}
_FORBIDDEN_NAMES = {'os', 'logging', 'sms_service', 'evaluate_user',
                    'run_moment_tick', 'build_moment_text', 'send_sms'}


def _module_tree():
    with open(MODULE_PATH, encoding='utf-8') as fh:
        return ast.parse(fh.read())


def test_module_imports_only_the_allowed_modules():
    imported = set()
    for node in ast.walk(_module_tree()):
        if isinstance(node, ast.Import):
            imported.update(a.name.split('.')[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or '').split('.')[0])
    assert imported == _ALLOWED_IMPORTS


def test_module_uses_only_allowlisted_sms_moments_attributes():
    used = set()
    for node in ast.walk(_module_tree()):
        if (isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == 'sms_moments'):
            used.add(node.attr)
    assert used
    assert used <= _ALLOWED_SMS_ATTRS


def test_module_has_no_forbidden_calls_or_references():
    for node in ast.walk(_module_tree()):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in _FORBIDDEN_CALLS
        if isinstance(node, ast.Name):
            assert node.id not in _FORBIDDEN_NAMES
        if isinstance(node, ast.Attribute):
            assert node.attr not in _FORBIDDEN_NAMES
            assert node.attr not in _FORBIDDEN_CALLS


def test_module_source_has_no_output_or_environment_access():
    with open(MODULE_PATH, encoding='utf-8') as fh:
        source = fh.read()
    for needle in ('print(', 'open(', 'os.environ', 'logging', 'requests',
                   'sqlite', 'getenv'):
        assert needle not in source


def test_module_has_a_sunset_line():
    with open(MODULE_PATH, encoding='utf-8') as fh:
        assert 'SUNSET' in fh.read()
