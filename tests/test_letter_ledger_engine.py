"""W3 shadow engine.

The tests that matter most are the refusals. An engine that carries rows
forward is only safe if it is very hard to move one, so most of what is
pinned here is what the engine DECLINES to do: fold two look-alike rows,
overwrite a filled field on a repair, resurrect a row she settled, or act
on a quote it cannot find in the mail it cited.

Two named cases from the build brief have their own tests and are the
blocking ones: Betty's three children each hold a Breck health form with
the same title, and Alix has four Pre-K days sharing a title AND a kid.
If either ever folds, the engine is wrong.
"""

import json
import os
import sys
from datetime import datetime

import pytest

import letter_ledger as ll
import letter_ledger_engine as e


DAY = '2026-09-03'


@pytest.fixture(autouse=True)
def _on(monkeypatch, tmp_path):
    # The ledger and its claims live in app_state, i.e. this temp database.
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    monkeypatch.setenv('LETTER_LEDGER_SHADOW_ENABLED', '1')
    # Artifacts and claims live under ledger_dir(), which otherwise
    # writes to /var/data. A missing prod disk must not make a test
    # look like the engine crashed.
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path / 'letter_ledger'))


def mail(num_body, gmail_id='g1', subject='From school', sender='office@school.org'):
    return {'gmail_id': gmail_id, 'subject': subject, 'sender': sender,
            'date': DAY, 'body': num_body}


def seeded(rows):
    state = e.blank_state('alixgrosbard@gmail.com')
    for i, r in enumerate(rows, 1):
        rid = f'r{i}'
        state['rows'][rid] = e.new_row(rid, r, '2026-09-01',
                                       evidence=r.get('_evidence', ''))
    return state


# ---------------------------------------------------------------------------
# Scope and the flag
# ---------------------------------------------------------------------------

def test_flag_off_means_off(monkeypatch):
    monkeypatch.delenv('LETTER_LEDGER_SHADOW_ENABLED', raising=False)
    assert not e.shadow_enabled()
    assert not e.shadow_enabled_for('alixgrosbard@gmail.com')


def test_env_may_only_narrow_never_widen(monkeypatch):
    monkeypatch.setenv('LETTER_LEDGER_SHADOW_ACCOUNTS',
                       'someone.else@gmail.com,alixgrosbard@gmail.com')
    assert e.shadow_scope() == frozenset({'alixgrosbard@gmail.com'})
    assert not e.shadow_enabled_for('someone.else@gmail.com')


def test_explicitly_approved_households_can_run_no_send_shadows(monkeypatch):
    monkeypatch.delenv('LETTER_LEDGER_SHADOW_ACCOUNTS', raising=False)
    assert e.shadow_enabled_for('beckykatzdavis@gmail.com')
    assert e.shadow_enabled_for('NoraFMurphy@gmail.com')
    assert not e.shadow_enabled_for('someone.else@gmail.com')


def test_nobody_else_is_in_scope():
    assert e.shadow_scope() == e.SHADOW_ALLOWLIST
    assert not e.shadow_enabled_for('bettyojones@gmail.com')


def test_a_run_for_someone_else_does_nothing(tmp_path):
    out = e.run_shadow_day(None, 'u1', 'bettyojones@gmail.com', day=DAY,
                           path=str(tmp_path / 'x.json'))
    assert out['skipped']
    assert not out['ok']
    assert not os.path.exists(str(tmp_path / 'x.json'))


# ---------------------------------------------------------------------------
# THE FOLDS THAT MUST NEVER HAPPEN
# ---------------------------------------------------------------------------

def test_three_children_three_identical_health_forms_stay_three():
    """Betty's Anne, John and Mary each need the Breck form. One title."""
    state = seeded([
        {'kind': 'action', 'title': 'Submit health enrollment to Breck School',
         'child': 'Anne', 'date': '2026-09-10'},
        {'kind': 'action', 'title': 'Submit health enrollment to Breck School',
         'child': 'John', 'date': '2026-09-10'},
        {'kind': 'action', 'title': 'Submit health enrollment to Breck School',
         'child': 'Mary', 'date': '2026-09-10'},
    ])
    body = 'Reminder: submit health enrollment to Breck School by Sept 10.'
    ops = [{'op': 'remove', 'id': 'r2', 'reason': 'duplicate of r1',
            'email': 1, 'quote': 'submit health enrollment'}]
    state, log = e.apply_ops(state, ops, [mail(body)], DAY)
    # The model may still ASK for a fold. What it may never do is get one
    # by accident: this remove is a real op and it removes exactly r2 --
    # never r1 and r3 along with it, which is what a title-matched
    # suppression would have done.
    titles = [r['id'] for r in e.open_entries(state)]
    assert titles == ['r1', 'r3']
    assert [l['id'] for l in log if l['verdict'] == 'applied'] == ['r2']


def test_four_pre_k_days_same_title_same_kid_stay_four():
    """Alix's Sep 14/16/17/18 Whole Group days are four school days."""
    body = ('Whole Group days for Pre-K families are September 14, 16, 17 '
            'and 18.')
    state = seeded([
        {'kind': 'event', 'title': 'Pre-K Whole Group', 'child': 'Lucie',
         'date': d, '_evidence': e._norm_quote(body)} for d in
        ('2026-09-14', '2026-09-16', '2026-09-17', '2026-09-18')])
    # A repair that would collapse them by re-dating one onto another is
    # refused, because every one of those dates is already filled.
    ops = [{'op': 'repair', 'id': 'r2', 'field': 'date',
            'value': '2026-09-14', 'quote': 'September 14, 16, 17'}]
    state, log = e.apply_ops(state, ops, [mail(body)], DAY)
    assert len(e.open_entries(state)) == 4
    assert sorted(r['date'] for r in e.open_entries(state)) == [
        '2026-09-14', '2026-09-16', '2026-09-17', '2026-09-18']
    assert log[0]['reason'] == 'field already filled'


def test_an_add_that_resembles_an_open_row_is_still_an_add():
    state = seeded([{'kind': 'action', 'title': 'Submit health form',
                     'child': 'Anne', 'date': '2026-09-10'}])
    body = 'Please submit health form for Anne by September 10.'
    ops = [{'op': 'add', 'kind': 'action', 'title': 'Submit health form',
            'child': 'Anne', 'date': '2026-09-10', 'email': 1,
            'quote': 'submit health form'}]
    state, log = e.apply_ops(state, ops, [mail(body)], DAY)
    rows = e.open_entries(state)
    assert len(rows) == 2                      # a duplicate, never a fold
    assert 'kept separate on purpose' in rows[1]['notes'][0]


def test_same_thread_same_kid_same_date_retitle_updates_instead_of_duplication():
    state = seeded([{
        'kind': 'action', 'title': 'Register for fall soccer',
        'child': 'Anne', 'date': '2026-09-10',
        'source_thread_id': 'thread-soccer',
    }])
    source = mail(
        'Fall soccer registration for Anne is due September 10.',
        gmail_id='g-soccer', subject='Fall soccer registration')
    source['thread_id'] = 'thread-soccer'
    state, log = e.apply_ops(state, [{
        'op': 'add', 'kind': 'action',
        'title': 'Fall soccer registration', 'child': 'Anne',
        'date': '2026-09-10', 'email': 1,
        'quote': 'Fall soccer registration for Anne',
    }], [source], DAY)

    rows = e.open_entries(state)
    assert len(rows) == 1
    assert rows[0]['id'] == 'r1'
    assert rows[0]['title'] == 'Fall soccer registration'
    assert log[0]['converted_from_add'] is True


def test_same_thread_same_date_different_kids_stay_distinct_rows():
    state = seeded([])
    source = mail(
        'Submit health enrollment to Breck School for Anne, John, and Mary '
        'by September 10.', gmail_id='g-health', subject='Health forms')
    source['thread_id'] = 'thread-health'
    ops = [{
        'op': 'add', 'kind': 'action',
        'title': 'Submit health enrollment to Breck School',
        'child': child, 'date': '2026-09-10', 'email': 1,
        'quote': 'health enrollment to Breck School for Anne, John, and Mary',
    } for child in ('Anne', 'John', 'Mary')]

    state, _log = e.apply_ops(state, ops, [source], DAY)

    assert [row['child'] for row in e.open_entries(state)] == [
        'Anne', 'John', 'Mary']


def test_one_writer_can_corroborate_a_reworded_reminder_without_a_second_row():
    state = seeded([{
        'kind': 'event', 'title': 'Back to School Night',
        'date': '2026-09-10', 'gmail_id': 'g-original',
        'source_subject': 'Save the date',
    }])
    reminder = mail(
        'Reminder for families: Back to School Night is September 10.',
        gmail_id='g-reminder', subject='Back to School Night reminder')
    reminder['thread_id'] = 'thread-school-night'
    ops = [{
        'op': 'corroborate', 'id': 'r1', 'email': 1,
        'quote': 'Back to School Night is September 10',
    }]

    state, log = e.apply_ops(state, ops, [reminder], DAY)

    rows = e.open_entries(state)
    assert len(rows) == 1
    assert rows[0]['title'] == 'Back to School Night'
    assert rows[0]['gmail_id'] == 'g-original'
    assert rows[0]['corroborating_sources'] == [{
        'gmail_id': 'g-reminder',
        'source_subject': 'Back to School Night reminder',
        'source_thread_id': 'thread-school-night',
    }]
    assert log[0]['verdict'] == 'applied'


def test_corroborate_cannot_attach_an_unrelated_email_to_a_row():
    state = seeded([{
        'kind': 'event', 'title': 'Back to School Night',
        'date': '2026-09-10', 'gmail_id': 'g-original',
    }])
    ops = [{
        'op': 'corroborate', 'id': 'r1', 'email': 1,
        'quote': 'Soccer practice is Thursday',
    }]

    state, log = e.apply_ops(
        state, ops, [mail('Soccer practice is Thursday.', gmail_id='g2')], DAY)

    assert len(e.open_entries(state)) == 1
    assert not state['rows']['r1'].get('corroborating_sources')
    assert log[0]['verdict'] == 'skipped'
    assert log[0]['reason'] == 'that email is not about this row'


def test_ops_prompt_gives_reworded_same_fact_a_non_deleting_home():
    prompt = e.build_ops_prompt(
        [], [e.new_row('r1', {
            'kind': 'event', 'title': 'Back to School Night',
            'date': '2026-09-10',
        }, DAY)], [mail(
            'Reminder: Back to School Night is still September 10.')], DAY)

    assert '"op": "corroborate"' in prompt
    assert 'same actual fact' in prompt
    assert __import__('re').search(
        r'different child, date, time, or\s+location', prompt.lower())


def test_an_op_can_never_wander_onto_a_lookalike():
    """Ops address rows by id. An unknown id is refused, not resolved by
    title onto whichever row looks closest."""
    state = seeded([{'kind': 'event', 'title': 'Picture day', 'child': 'Jack'}])
    ops = [{'op': 'remove', 'id': 'r99', 'email': 1, 'quote': 'picture day',
            'reason': 'cancelled'}]
    state, log = e.apply_ops(state, ops, [mail('Picture day is cancelled.')], DAY)
    assert len(e.open_entries(state)) == 1
    assert log[0]['reason'] == 'no such row'


# ---------------------------------------------------------------------------
# Admission: a quote is necessary, not sufficient
# ---------------------------------------------------------------------------

def test_an_unverifiable_quote_leaves_yesterday_alone():
    state = seeded([{'kind': 'event', 'title': 'Soccer practice',
                     'child': 'Jack', 'date': '2026-09-05'}])
    ops = [{'op': 'update', 'id': 'r1', 'field': 'date',
            'value': '2026-09-06', 'email': 1,
            'quote': 'practice moves to Sunday'}]
    state, log = e.apply_ops(state, ops, [mail('Nothing about soccer here.')], DAY)
    assert e.open_entries(state)[0]['date'] == '2026-09-05'
    assert log[0]['verdict'] == 'skipped'
    assert 'quote not found' in log[0]['reason']


def test_a_quote_too_short_to_prove_anything_is_refused():
    state = seeded([{'kind': 'event', 'title': 'Soccer', 'child': 'Jack'}])
    ops = [{'op': 'remove', 'id': 'r1', 'email': 1, 'quote': 'is'}]
    state, log = e.apply_ops(state, ops, [mail('Soccer is cancelled.')], DAY)
    assert e.open_entries(state)[0]['status'] == 'open'


def test_a_short_quote_with_a_digit_does_prove_something():
    assert e.quote_verifies('Sep 11', 'the trip is Sep 11 this year')
    assert e.quote_verifies('Pre-K', 'Dear Pre-K families')
    assert not e.quote_verifies('at', 'meet at noon')


def test_an_op_citing_no_email_is_refused():
    state = seeded([{'kind': 'event', 'title': 'Soccer', 'child': 'Jack'}])
    ops = [{'op': 'remove', 'id': 'r1', 'quote': 'soccer is cancelled'}]
    state, log = e.apply_ops(state, ops, [mail('Soccer is cancelled.')], DAY)
    assert e.open_entries(state)[0]['status'] == 'open'
    assert log[0]['reason'] == 'cites no email'


def test_a_citation_out_of_range_is_a_citation_to_nothing():
    state = seeded([{'kind': 'event', 'title': 'Soccer', 'child': 'Jack'}])
    ops = [{'op': 'remove', 'id': 'r1', 'email': 7,
            'quote': 'soccer is cancelled'}]
    state, log = e.apply_ops(state, ops, [mail('Soccer is cancelled.')], DAY)
    assert log[0]['reason'] == 'cites no email'


def test_a_roundup_can_neither_add_nor_date_a_row(monkeypatch):
    monkeypatch.setattr(e, 'is_primary', lambda em, self_email='': False)
    state = seeded([{'kind': 'event', 'title': 'Theme Day', 'child': 'Jack'}])
    ops = [
        {'op': 'update', 'id': 'r1', 'field': 'date', 'value': '2026-09-04',
         'email': 1, 'quote': 'Ramapo Camp Theme Day'},
        {'op': 'add', 'kind': 'event', 'title': 'Ramapo Camp Theme Day',
         'child': 'Jack', 'email': 1, 'quote': 'Ramapo Camp Theme Day'},
    ]
    state, log = e.apply_ops(
        state, ops, [mail('Your brief: Ramapo Camp Theme Day is Thursday.')], DAY)
    assert not e.open_entries(state)[0]['date']
    assert len(e.open_entries(state)) == 1
    assert all('round-up' in l['reason'] for l in log)


# ---------------------------------------------------------------------------
# Lane 2: repair is additive-only
# ---------------------------------------------------------------------------

def test_repair_fills_a_missing_date_from_the_rows_own_email():
    state = seeded([{'kind': 'action', 'title': 'Pre-register for imaging',
                     'child': 'Jack', 'date': '',
                     '_evidence': e._norm_quote(
                         'Your appointment is Thursday September 10 at 9:15am.')}])
    ops = [{'op': 'repair', 'id': 'r1', 'field': 'date',
            'value': '2026-09-10', 'quote': 'Thursday September 10'}]
    state, log = e.apply_ops(state, ops, [], DAY)
    assert e.open_entries(state)[0]['date'] == '2026-09-10'
    assert log[0]['verdict'] == 'applied'


def test_repair_may_never_overwrite_a_filled_field():
    state = seeded([{'kind': 'event', 'title': 'Field trip', 'child': 'Jack',
                     'date': '2026-09-10',
                     '_evidence': e._norm_quote('The trip is September 12.')}])
    ops = [{'op': 'repair', 'id': 'r1', 'field': 'date',
            'value': '2026-09-12', 'quote': 'September 12'}]
    state, log = e.apply_ops(state, ops, [], DAY)
    assert e.open_entries(state)[0]['date'] == '2026-09-10'
    assert log[0]['reason'] == 'field already filled'


def test_repair_may_not_touch_the_title():
    state = seeded([{'kind': 'event', 'title': 'Field trip', 'child': 'Jack',
                     '_evidence': e._norm_quote('Zoo trip on Friday.')}])
    ops = [{'op': 'repair', 'id': 'r1', 'field': 'title', 'value': 'Zoo trip',
            'quote': 'Zoo trip'}]
    state, log = e.apply_ops(state, ops, [], DAY)
    assert e.open_entries(state)[0]['title'] == 'Field trip'
    assert log[0]['reason'] == 'not a repairable field'


def test_a_row_with_no_stored_evidence_cannot_be_repaired():
    state = seeded([{'kind': 'event', 'title': 'Field trip', 'child': 'Jack'}])
    ops = [{'op': 'repair', 'id': 'r1', 'field': 'date', 'value': '2026-09-12',
            'quote': 'September 12'}]
    state, log = e.apply_ops(state, ops, [], DAY)
    assert 'no evidence' in log[0]['reason']


# ---------------------------------------------------------------------------
# Precedence: her tap, and what beats it
# ---------------------------------------------------------------------------

def test_her_correction_outranks_the_models_inference():
    state = seeded([{'kind': 'event', 'title': 'Recital', 'child': 'Lucie',
                     'date': '2026-09-20',
                     '_evidence': e._norm_quote('Recital, September 20.')}])
    state = e.parent_correct(state, 'r1', 'date', '2026-09-21', day=DAY)
    ops = [{'op': 'repair', 'id': 'r1', 'field': 'date', 'value': '2026-09-20',
            'quote': 'September 20'}]
    state, log = e.apply_ops(state, ops, [], DAY)
    assert e.open_entries(state)[0]['date'] == '2026-09-21'


def test_new_mail_from_school_beats_her_correction_but_says_so():
    state = seeded([{'kind': 'event', 'title': 'Recital', 'child': 'Lucie',
                     'date': '2026-09-20'}])
    state = e.parent_correct(state, 'r1', 'date', '2026-09-21', day=DAY)
    ops = [{'op': 'update', 'id': 'r1', 'field': 'date', 'value': '2026-09-25',
            'email': 1, 'quote': 'the recital has moved to September 25'}]
    state, log = e.apply_ops(
        state, ops, [mail('Note: the recital has moved to September 25.')], DAY)
    row = e.open_entries(state)[0]
    assert row['date'] == '2026-09-25'
    assert any('superseded' in n for n in row['notes'])
    assert 'date' not in row['corrected_fields']


def test_every_later_school_change_still_says_it_changed_since_parent_edit():
    state = seeded([{
        'kind': 'event', 'title': 'Recital', 'child': 'Lucie',
        'date': '2026-09-20',
    }])
    state = e.parent_correct(state, 'r1', 'date', '2026-09-21', day=DAY)

    for changed_day, value in (
            ('2026-09-04', '2026-09-25'),
            ('2026-09-05', '2026-09-26')):
        state, log = e.apply_ops(state, [{
            'op': 'update', 'id': 'r1', 'field': 'date', 'value': value,
            'email': 1, 'quote': f'recital moved to {value}',
        }], [mail(f'The recital moved to {value}.')], changed_day)
        assert log[0]['verdict'] == 'applied'

    row = state['rows']['r1']
    assert row['date'] == '2026-09-26'
    assert len(row['superseded_corrections']) == 2
    parsed = e.to_parsed(state)
    assert parsed['events'][0]['_changed_since_parent_edit'] is True


def test_invalid_model_date_cannot_replace_a_proved_date():
    state = seeded([{
        'kind': 'event', 'title': 'Recital', 'child': 'Lucie',
        'date': '2026-09-20',
    }])
    ops = [{
        'op': 'update', 'id': 'r1', 'field': 'date',
        'value': 'next Thursday', 'email': 1,
        'quote': 'the recital is next Thursday',
    }]

    state, log = e.apply_ops(
        state, ops, [mail('The recital is next Thursday.')], DAY)

    assert state['rows']['r1']['date'] == '2026-09-20'
    assert log[0]['verdict'] == 'skipped'
    assert log[0]['reason'] == 'invalid date'


def test_parent_corrected_child_is_proof_and_survives_the_scrubber():
    children = [{'name': 'Lucie'}, {'name': 'Jack'}]
    state = seeded([{
        'kind': 'event', 'title': 'Soccer practice', 'child': '',
        '_evidence': 'Weekly practice is Tuesday.',
    }])
    state = e.parent_correct(state, 'r1', 'child', 'Lucie', day=DAY)

    changed = e.scrub_unsure_kids(state, children)

    assert changed == 0
    assert state['rows']['r1']['child'] == 'Lucie'
    assert 'child' in state['rows']['r1']['corrected_fields']


def test_an_update_points_see_email_at_the_message_that_proves_the_change():
    state = seeded([{
        'kind': 'event', 'title': 'Recital', 'child': 'Lucie',
        'date': '2026-09-20', 'gmail_id': 'g-old',
        'source_subject': 'Original recital date',
    }])
    ops = [{
        'op': 'update', 'id': 'r1', 'field': 'date',
        'value': '2026-09-25', 'email': 1,
        'quote': 'the recital has moved to September 25',
    }]
    state, log = e.apply_ops(
        state, ops, [mail(
            'The recital has moved to September 25.',
            gmail_id='g-change', subject='New recital date')], DAY)

    assert log[0]['verdict'] == 'applied'
    row = e.open_entries(state)[0]
    assert row['gmail_id'] == 'g-change'
    assert row['source_subject'] == 'New recital date'
    assert row['source_history'][0]['gmail_id'] == 'g-old'


def test_a_row_she_settled_does_not_come_back():
    state = seeded([{'kind': 'action', 'title': 'Pay the camp deposit',
                     'child': 'Jack', 'date': '2026-09-10'}])
    state['rows']['r1']['status'] = 'dismissed'
    state['rows']['r1']['last_seen'] = DAY
    ops = [{'op': 'add', 'kind': 'action', 'title': 'Pay the camp deposit',
            'child': 'Jack', 'date': '2026-09-10', 'email': 1,
            'quote': 'pay the camp deposit'}]
    state, log = e.apply_ops(
        state, ops, [mail('Reminder: pay the camp deposit.')], DAY)
    assert e.open_entries(state) == []
    assert 'settled' in log[0]['reason']


def test_a_settled_row_does_not_come_back_under_a_new_id():
    state = seeded([{'kind': 'action', 'title': 'Pay the camp deposit',
                     'child': 'Jack', 'date': '2026-09-10'}])
    state['rows']['r1']['status'] = 'dismissed'
    state['rows']['r1']['last_seen'] = DAY
    ops = [{'op': 'add', 'kind': 'action', 'title': 'Pay the camp deposit',
            'child': 'Jack', 'date': '2026-09-10', 'email': 1,
            'quote': 'pay the camp deposit'}]
    state, _ = e.apply_ops(state, ops, [mail('pay the camp deposit')], DAY)
    assert list(state['rows']) == ['r1']


def test_a_row_that_merely_vanished_keeps_its_own_history():
    """The 27%. It was never settled, so it is still on the ledger with
    its first_seen intact -- it does not arrive tomorrow as a stranger."""
    state = seeded([{'kind': 'event', 'title': 'First Day of School',
                     'child': 'Anne', 'date': '2026-09-08'}])
    state, _ = e.apply_ops(state, [], [mail('Unrelated mail.')], DAY)
    row = e.open_entries(state)[0]
    assert row['id'] == 'r1'
    assert row['first_seen'] == '2026-09-01'


def test_a_dismissal_from_last_season_does_not_suppress_this_years_form():
    state = seeded([{'kind': 'action', 'title': 'Submit the health form',
                     'child': 'Anne', 'date': '2026-09-10'}])
    state['rows']['r1']['status'] = 'dismissed'
    state['rows']['r1']['last_seen'] = '2025-09-01'      # a year ago
    ops = [{'op': 'add', 'kind': 'action', 'title': 'Submit the health form',
            'child': 'Anne', 'date': '2026-09-10', 'email': 1,
            'quote': 'submit the health form'}]
    state, log = e.apply_ops(state, ops, [mail('Submit the health form.')], DAY)
    assert len(e.open_entries(state)) == 1
    assert e.open_entries(state)[0]['id'] == 'r2'


# ---------------------------------------------------------------------------
# The quiet day, and the shape of a run
# ---------------------------------------------------------------------------

def test_no_ops_means_the_list_is_word_for_word_yesterdays():
    rows = [{'kind': 'event', 'title': 'Back to School Night', 'child': 'Jack',
             'date': '2026-09-11', 'description': 'Doors at 6.'},
            {'kind': 'action', 'title': 'Return the media release',
             'child': 'Lucie', 'date': '2026-09-09'}]
    state = seeded(rows)
    before = json.dumps(e.to_parsed(state), sort_keys=True)
    state, log = e.apply_ops(state, [], [mail('Newsletter, nothing new.')], DAY)
    assert json.dumps(e.to_parsed(state), sort_keys=True) == before
    assert log == []


def test_mail_already_read_is_not_read_again():
    state = e.blank_state('alixgrosbard@gmail.com')
    state['seen_gmail_ids'] = ['g1']
    assert e.new_mail([mail('x', gmail_id='g1'), mail('y', gmail_id='g2')],
                      state) == [mail('y', gmail_id='g2')]


def test_seeding_is_one_full_write_and_only_on_the_first_morning():
    state = e.blank_state('alixgrosbard@gmail.com')
    parsed = {'events': [{'title': 'Picnic', 'child': 'Lucie',
                          'date': '2026-09-08', 'gmail_id': 'g1'}],
              'action_items': [{'task': 'RSVP to the picnic', 'child': 'Lucie',
                                'deadline': '2026-09-05', 'gmail_id': 'g1'}]}
    state, seeded_ids = e.seed_from_parsed(
        state, parsed, [mail('Picnic on the 8th. RSVP by the 5th.')], DAY)
    assert len(seeded_ids) == 2
    assert state['seen_gmail_ids'] == ['g1']
    assert state['rows']['r1']['evidence']          # repair has something to read
    assert state['rows']['r2']['kind'] == 'action'


def test_the_ledger_renders_as_the_parsed_shape_the_renderer_eats():
    state = seeded([{'kind': 'event', 'title': 'Picnic', 'child': 'Lucie',
                     'date': '2026-09-08'},
                    {'kind': 'action', 'title': 'RSVP', 'child': 'Lucie',
                     'date': '2026-09-05'}])
    parsed = e.to_parsed(state, email_count=12)
    assert [k for k in ('summary', 'events', 'action_items',
                        'schedule_changes', 'items_to_bring', 'coming_up')
            if k not in parsed] == []
    assert parsed['events'][0]['title'] == 'Picnic'
    assert parsed['action_items'][0]['deadline'] == '2026-09-05'
    assert parsed['action_items'][0]['parent_actionable'] == 1
    assert parsed['_email_count'] == 12


def test_the_ledger_selects_the_complete_chronological_renderer():
    state = seeded([
        {'kind': 'event', 'title': 'Field Day', 'child': 'Lucie',
         'date': '2026-09-08', 'gmail_id': 'mail-1',
         'source_subject': 'September dates'},
        {'kind': 'action', 'title': 'Return the field trip form',
         'child': 'Jack', 'date': '2026-09-05', 'gmail_id': 'mail-2',
         'source_subject': 'Field trip form'},
    ])

    parsed = e.to_parsed(state, email_count=2)

    assert parsed['_one_brain_two_layer'] is True
    assert parsed['_letter_ledger_due_ids'] == ['r1', 'r2']
    assert parsed['events'][0]['_ledger_id'] == 'r1'
    assert parsed['events'][0]['gmail_id'] == 'mail-1'
    assert parsed['action_items'][0]['_ledger_id'] == 'r2'
    assert parsed['action_items'][0]['gmail_id'] == 'mail-2'


def test_the_ledger_supplies_the_renderer_through_day_ninety():
    """The adaptive renderer cannot choose 90 days if intake stops at 60."""
    state = seeded([
        {'kind': 'event', 'title': 'Day 61', 'date': '2026-11-02'},
        {'kind': 'action', 'title': 'Day 90', 'date': '2026-12-01'},
        {'kind': 'event', 'title': 'Day 91', 'date': '2026-12-02'},
    ])

    parsed = e.to_parsed(state, day='2026-09-02')

    assert [row['title'] for row in parsed['events']] == ['Day 61']
    assert [row['task'] for row in parsed['action_items']] == ['Day 90']
    assert parsed['_letter_ledger_due_ids'] == ['r1', 'r2']
    assert parsed['_letter_ledger_carried_ids'] == ['r3']


def test_floor_hidden_metadata_is_supplied_through_day_ninety_with_its_date():
    state = seeded([
        {'kind': 'event', 'title': 'Hidden day 61', 'date': '2026-11-02'},
        {'kind': 'event', 'title': 'Hidden day 91', 'date': '2026-12-02'},
    ])
    for row in state['rows'].values():
        row['status'] = 'floor_hidden'
        row['floor_name'] = 'test_floor'

    parsed = e.to_parsed(state, day='2026-09-02')

    assert parsed['_letter_ledger_floor_hidden'] == [{
        'id': 'r1', 'title': 'Hidden day 61', 'date': '2026-11-02',
        'floor_name': 'test_floor', 'floor_reason': '',
    }]


def test_day_seventy_five_twins_do_not_mutate_durable_floor_state():
    state = seeded([
        {'kind': 'event', 'title': 'Winter concert', 'date': '2026-11-16'},
        {'kind': 'event', 'title': 'Winter concert', 'date': '2026-11-16'},
    ])
    for row in state['rows'].values():
        row['gmail_id'] = 'same-source'
        row['child'] = 'Lucie'

    updated, log = e.apply_render_floors(
        state, '2026-09-02', children=[], findings=[])

    assert log == []
    assert [row['status'] for row in updated['rows'].values()] == [
        'open', 'open']


# ---------------------------------------------------------------------------
# State on disk
# ---------------------------------------------------------------------------

def _stored(path, prefix='ledger'):
    import app_state
    return app_state.get(e.path_key(path, prefix))


def _alerts(monkeypatch):
    alerts = []
    monkeypatch.setattr(
        'first_letter_freeze.alert_advance_failure',
        lambda subject, body: alerts.append((subject, body)) or True)
    return alerts


def _quarantined(path):
    import app_state
    prefix = f'{e.LEDGER_QUARANTINE_KEY}:{e._path_suffix(path)}:'
    with app_state._db()._connection() as conn:
        rows = conn.execute(
            "SELECT key, value FROM app_state WHERE key LIKE ?",
            (prefix + '%',)).fetchall()
    return [(r[0], r[1]) for r in rows]


def test_an_unreadable_ledger_never_reads_as_a_fresh_start(
        tmp_path, monkeypatch):
    import app_state
    p = str(tmp_path / 'broken.json')
    app_state.set(e.path_key(p), '{not json')
    alerts = _alerts(monkeypatch)

    with pytest.raises(e.LedgerStateCorrupt):
        e.load_state('alixgrosbard@gmail.com', path=p)

    assert _stored(p) is None
    quarantined = _quarantined(p)
    assert len(quarantined) == 1 and quarantined[0][1] == '{not json'
    assert len(alerts) == 1


def test_a_database_that_cannot_be_read_never_reads_as_a_blank_ledger(
        tmp_path, monkeypatch):
    import app_state

    def broken(key):
        raise RuntimeError('database unreachable')

    monkeypatch.setattr(app_state, 'get', broken)
    with pytest.raises(RuntimeError):
        e.load_state('alixgrosbard@gmail.com', path=str(tmp_path / 's.json'))


def test_a_ledger_file_from_before_the_move_is_carried_across_once(tmp_path):
    import app_state
    p = tmp_path / 'old.json'
    state = seeded([{'kind': 'event', 'title': 'Picnic', 'child': 'Lucie'}])
    p.write_text(json.dumps(state))
    got = e.load_state('alixgrosbard@gmail.com', path=str(p))
    assert got['rows']['r1']['title'] == 'Picnic'
    assert _stored(str(p)) is not None
    # The file is not read again: setting the row aside (a rebuild) must not
    # bring the old file back from the dead.
    app_state.delete(e.path_key(str(p)))
    assert e.load_state('alixgrosbard@gmail.com',
                        path=str(p))['rows'] == {}
    p.write_text(json.dumps(seeded([{'kind': 'event', 'title': 'Other'}])))
    assert e.load_state('alixgrosbard@gmail.com',
                        path=str(p))['rows'] == {}


def test_a_corrupt_ledger_file_from_before_the_move_is_quarantined_not_blanked(
        tmp_path, monkeypatch):
    p = tmp_path / 'old.json'
    p.write_text('{"rows":')
    alerts = _alerts(monkeypatch)
    with pytest.raises(e.LedgerStateCorrupt):
        e.load_state('alixgrosbard@gmail.com', path=str(p))
    assert _quarantined(str(p))[0][1] == '{"rows":'
    assert len(alerts) == 1


def test_different_paths_are_different_ledgers(tmp_path):
    a = str(tmp_path / 'a.json')
    b = str(tmp_path / 'b.json')
    e.save_state(seeded([{'kind': 'event', 'title': 'A'}]),
                 'x@example.com', path=a)
    assert e.load_state('x@example.com', path=b)['rows'] == {}
    inside = os.path.join(e.ledger_dir(), 'fam.json')
    assert e.path_key(inside) == 'ledger:fam.json'
    assert e.path_key(a).startswith('ledger:abs:')


def test_state_round_trips(tmp_path):
    p = str(tmp_path / 's.json')
    state = seeded([{'kind': 'event', 'title': 'Picnic', 'child': 'Lucie'}])
    e.save_state(state, 'alixgrosbard@gmail.com', path=p)
    assert e.load_state('alixgrosbard@gmail.com', path=p)['rows']['r1']['title'] \
        == 'Picnic'


def test_no_ledger_file_is_written_any_more(tmp_path):
    p = tmp_path / 'durable.json'
    state = seeded([{'kind': 'event', 'title': 'Picnic'}])
    e.save_state(state, 'alixgrosbard@gmail.com', path=str(p))
    assert list(tmp_path.glob('durable.json*')) == []
    assert e.load_state('alixgrosbard@gmail.com', path=str(p))['rows']['r1'][
        'title'] == 'Picnic'


def test_artifact_names_outside_our_own_are_refused():
    assert e.read_artifact('../../etc/passwd') is None
    assert e.read_artifact('run.html') is None
    assert e.read_artifact('2026-09-03_070000_alixgrosbard.html.evil') is None


def test_two_runs_of_one_day_do_not_overwrite_each_other(tmp_path, monkeypatch):
    monkeypatch.setattr(e, 'artifact_dir', lambda: str(tmp_path))
    a = e.save_artifact('alixgrosbard@gmail.com', 'json', '{"run": 1}', DAY)
    b = e.save_artifact('alixgrosbard@gmail.com', 'json', '{"run": 2}',
                        '2026-09-04')
    assert a != b
    assert os.path.basename(a).startswith(DAY + '_')
    assert e.read_artifact(os.path.basename(a)) == b'{"run": 1}'
    listed = {x['name']: x for x in e.list_artifacts()}
    assert os.path.basename(a) in listed and os.path.basename(b) in listed
    assert listed[os.path.basename(a)]['bytes'] == len(b'{"run": 1}')


def test_artifacts_go_through_the_report_store(monkeypatch):
    import report_store
    calls = []
    monkeypatch.setattr(
        report_store, 'put',
        lambda key, body, ctype='x', *, fallback_dir=None:
        calls.append((key, ctype, fallback_dir)) or 'r2://b/reports/' + key)
    out = e.save_artifact('alixgrosbard@gmail.com', 'html', '<p/>', DAY)
    assert out.startswith('r2://b/reports/letter_ledger_runs/')
    assert calls[0][0].startswith('letter_ledger_runs/')
    assert calls[0][1].startswith('text/html')
    assert calls[0][2] == e.artifact_dir()


def test_a_failed_artifact_store_returns_none_and_never_raises(monkeypatch):
    import report_store
    monkeypatch.setattr(report_store, 'put', lambda *a, **k: None)
    assert e.save_artifact('alixgrosbard@gmail.com', 'json', '{}', DAY) is None

    def boom(*a, **k):
        raise RuntimeError('store down')
    monkeypatch.setattr(report_store, 'put', boom)
    assert e.save_artifact('alixgrosbard@gmail.com', 'json', '{}', DAY) is None


def test_a_full_disk_does_not_throw_away_the_days_list(tmp_path, monkeypatch):
    """The list is the day. The report files are a copy of it."""
    p = str(tmp_path / 's.json')
    monkeypatch.setattr(e, 'artifact_dir', lambda: '/proc/nope/nowhere')
    out = e.run_shadow_day(
        None, 'u1', 'alixgrosbard@gmail.com', day=DAY,
        emails=[mail('Picnic on the 8th.', gmail_id='g1')],
        full_brief=lambda: {'events': [{'title': 'Picnic', 'child': 'Lucie',
                                        'date': '2026-09-08', 'gmail_id': 'g1'}],
                            'action_items': []},
        render=lambda parsed: ('<html/>', '', 's'),
        shipped_html='', path=p)
    assert out['ok']
    assert out['mode'] == 'seed'
    assert out.get('html_path') is None
    assert out.get('json_path') is None
    assert e.load_state('alixgrosbard@gmail.com', path=p)['rows']['r1']['title'] \
        == 'Picnic'


# ---------------------------------------------------------------------------
# The comparison
# ---------------------------------------------------------------------------

def test_every_difference_against_the_shipped_letter_is_explained(monkeypatch):
    state = seeded([{'kind': 'event', 'title': 'Back to School Night',
                     'child': 'Jack', 'date': '2026-09-11'},
                    {'kind': 'event', 'title': 'Pre-K Whole Group',
                     'child': 'Lucie', 'date': '2026-09-14'}])
    monkeypatch.setattr(e, 'rows_from_shipped', lambda html: [
        {'title': 'Back to School Night', 'child': 'Jack'},
        {'title': 'Bus route change', 'child': 'Jack'}])
    diff = e.compare_to_shipped(state, '<html/>', day='2026-09-01')
    assert diff['both'] == 1
    assert diff['only_in_ledger'][0]['title'] == 'Pre-K Whole Group'
    # Names the confound rather than asserting amnesia: the shipped letter
    # went through the pre-send checker, the ledger's letter did not.
    assert 'checker hid it' in diff['only_in_ledger'][0]['why']
    assert diff['only_in_shipped'][0]['title'] == 'Bus route change'
    assert diff['only_in_shipped'][0]['why']


def test_day_seventy_five_row_uses_same_adaptive_projection_as_output(
        monkeypatch):
    state = seeded([{
        'kind': 'event', 'title': 'Winter concert', 'child': 'Jack',
        'date': '2026-11-15',
    }])
    monkeypatch.setattr(e, 'rows_from_shipped', lambda _html: [
        {'title': 'Winter concert', 'child': 'Jack'}])

    diff = e.compare_to_shipped(state, '<html/>', day='2026-09-01')

    assert diff['ledger_rows'] == 1
    assert diff['both'] == 1
    assert diff['only_in_ledger'] == []
    assert diff['only_in_shipped'] == []


def test_a_letter_we_could_not_read_is_not_graded_as_empty(tmp_path):
    calls = {'n': 0}

    def brief():
        calls['n'] += 1
        return {'events': [{'title': 'Picnic', 'child': 'Lucie',
                            'date': '2026-09-08', 'gmail_id': 'g1'}],
                'action_items': []}

    out = e.run_shadow_day(
        None, 'u1', 'alixgrosbard@gmail.com', day=DAY,
        emails=[mail('Picnic on the 8th.')], full_brief=brief,
        render=lambda p: ('<html/>', '', 'subject'),
        shipped_html='', path=str(tmp_path / 's.json'))
    assert out['ok']
    assert out['diff'] is None
    assert 'not graded rather than graded as empty' in out['diff_note']


def test_a_full_run_seeds_then_takes_ops_and_never_writes_twice(tmp_path):
    p = str(tmp_path / 's.json')
    briefs = {'n': 0}

    def brief():
        briefs['n'] += 1
        return {'events': [{'title': 'Picnic', 'child': 'Lucie',
                            'date': '2026-09-08', 'gmail_id': 'g1'}],
                'action_items': []}

    day1 = e.run_shadow_day(
        None, 'u1', 'alixgrosbard@gmail.com', day='2026-09-03',
        emails=[mail('Picnic on the 8th.', gmail_id='g1')], full_brief=brief,
        render=lambda parsed: ('<html/>', '', 'day one'),
        shipped_html='', path=p)
    assert day1['mode'] == 'seed' and day1['rows'] == 1 and briefs['n'] == 1

    ops_calls = {'n': 0}

    def fake_ops(children, rows, emails, today_iso, **kw):
        ops_calls['n'] += 1
        return ([{'op': 'add', 'kind': 'action', 'title': 'Bring a dish',
                  'child': 'Lucie', 'email': 1, 'quote': 'bring a dish'}],
                {'model': 'test'})

    import letter_ledger_engine as mod
    real = mod.request_ops
    mod.request_ops = fake_ops
    try:
        day2 = e.run_shadow_day(
            None, 'u1', 'alixgrosbard@gmail.com', day='2026-09-04',
            emails=[mail('Picnic on the 8th.', gmail_id='g1'),
                    mail('Please bring a dish.', gmail_id='g2')],
            full_brief=brief,
            render=lambda parsed: ('<html/>', '', 'day two'),
            shipped_html='', path=p)
    finally:
        mod.request_ops = real

    assert day2['mode'] == 'ops'
    assert briefs['n'] == 1            # never a second full write
    assert ops_calls['n'] == 1         # exactly one model call
    assert day2['new_mail'] == 1       # only the mail it had not read
    assert day2['rows'] == 2
    assert day2['ops_applied'] == 1


def test_seed_day_keeps_a_calendar_fact_even_when_writer_omits_it(tmp_path):
    captured = {}
    cal = mail(
        '', gmail_id='cal-1',
        subject='Ellie Soccer Practice @ Weekly from 5:05pm to 6:05pm on Tuesday',
        sender='calendar-notification@google.com')

    def render(parsed):
        captured['parsed'] = parsed
        return '<html/>', '', 'calendar'

    out = e.run_shadow_day(
        None, 'u1', 'alixgrosbard@gmail.com', day='2026-09-01',
        emails=[cal], children=[{'name': 'Ellie'}],
        full_brief=lambda: {'events': [], 'action_items': []},
        render=render, shipped_html='', path=str(tmp_path / 'calendar.json'))

    assert out['ok'] is True
    assert out['source_rows_added'] == 1
    assert [row['title'] for row in captured['parsed']['events']] == [
        'Ellie Soccer Practice']


def test_calendar_fact_is_not_also_offered_to_the_ops_writer(
        tmp_path, monkeypatch):
    path = str(tmp_path / 'calendar-ops.json')
    state = seeded([{
        'kind': 'event', 'title': 'Existing school day',
        'date': '2026-09-08',
    }])
    e.save_state(state, 'alixgrosbard@gmail.com', path=path)
    cal = mail(
        '', gmail_id='cal-2',
        subject='Ellie Soccer Practice @ Weekly from 5:05pm to 6:05pm on Tuesday',
        sender='calendar-notification@google.com')

    def forbidden(*_args, **_kwargs):
        raise AssertionError('calendar facts went through the editorial writer')

    monkeypatch.setattr(e, 'request_ops', forbidden)
    out = e.run_shadow_day(
        None, 'u1', 'alixgrosbard@gmail.com', day='2026-09-01',
        emails=[cal], children=[{'name': 'Ellie'}],
        render=lambda parsed: ('<html/>', '', 'calendar'),
        shipped_html='', path=path)

    assert out['ok'] is True
    assert out['source_rows_added'] == 1
    assert out['mode'] == 'source'


def test_calendar_reminder_uses_stable_identity_and_cannot_resurrect_a_hide():
    children = [{'name': 'Ellie'}]
    first = mail(
        '', gmail_id='cal-first',
        subject=('Ellie Soccer Practice @ Tue Sep 8, 2026 5:05pm - '
                 '6:05pm'),
        sender='calendar-notification@google.com')
    reminder = dict(first, gmail_id='cal-reminder')

    state, added = e.inject_calendar_alert_rows(
        e.blank_state('alixgrosbard@gmail.com'), [first], children, DAY)
    assert added == ['r1']
    assert e.parent_dismiss(state, 'r1', day=DAY) is True

    state, changed = e.inject_calendar_alert_rows(
        state, [reminder], children, '2026-09-02')

    assert changed == []
    assert e.open_entries(state) == []
    assert list(state['rows']) == ['r1']


def test_calendar_reminder_cannot_overwrite_a_parent_correction():
    children = [{'name': 'Ellie'}]
    state, _ = e.admit_source_rows(
        e.blank_state('alixgrosbard@gmail.com'), [{
            'kind': 'event', 'title': 'Ellie Soccer Practice',
            'date': '2026-09-08', 'time': '5:05 PM',
            'source_kind': 'google_calendar',
            'source_uid': 'google_calendar|ellie-soccer',
            '_provenance': 'calendar_alert',
            '_evidence': 'Ellie Soccer Practice is Tuesday at 5:05 PM.',
        }], DAY, children=children)
    state = e.parent_correct(
        state, 'r1', 'time', '5:15 PM', day='2026-09-04')

    state, changed = e.admit_source_rows(state, [{
        'kind': 'event', 'title': 'Ellie Soccer Practice reminder',
        'date': '2026-09-08', 'time': '5:05 PM',
        'source_kind': 'google_calendar',
        'source_uid': 'google_calendar|ellie-soccer',
        '_source_change': 'event',
        '_provenance': 'calendar_alert',
        '_evidence': 'Reminder for Ellie Soccer Practice at 5:05 PM.',
    }], '2026-09-05', children=children)

    assert changed == []
    assert state['rows']['r1']['time'] == '5:15 PM'
    assert 'time' in state['rows']['r1']['corrected_fields']


def test_explicit_calendar_update_can_supersede_a_parent_correction():
    state, _ = e.admit_source_rows(
        e.blank_state('alixgrosbard@gmail.com'), [{
            'kind': 'event', 'title': 'Soccer Practice',
            'date': '2026-09-08', 'time': '5:05 PM',
            'source_kind': 'google_calendar',
            'source_uid': 'google_calendar|soccer',
            '_provenance': 'calendar_alert',
        }], DAY)
    state = e.parent_correct(
        state, 'r1', 'time', '5:15 PM', day='2026-09-04')

    state, changed = e.admit_source_rows(state, [{
        'kind': 'event', 'title': 'Soccer Practice',
        'date': '2026-09-08', 'time': '5:30 PM',
        'source_kind': 'google_calendar',
        'source_uid': 'google_calendar|soccer',
        '_source_change': 'update',
        '_provenance': 'calendar_alert',
    }], '2026-09-05')

    assert changed == ['r1']
    assert state['rows']['r1']['time'] == '5:30 PM'
    assert 'time' not in state['rows']['r1']['corrected_fields']
    assert any('superseded' in note for note in state['rows']['r1']['notes'])


def test_calendar_cancel_cannot_retarget_a_same_title_different_date_row():
    state, _ = e.admit_source_rows(
        e.blank_state('alixgrosbard@gmail.com'), [{
            'kind': 'event', 'title': 'Soccer Practice',
            'date': '2026-09-08', 'source_kind': 'google_calendar',
            'source_uid': 'calendar|soccer|2026-09-08',
            '_provenance': 'calendar_alert',
        }], DAY)

    state, changed = e.admit_source_rows(state, [{
        'kind': 'event', 'title': 'Soccer Practice',
        'date': '2026-09-15', 'source_kind': 'google_calendar',
        'source_uid': 'calendar|soccer|2026-09-15',
        'canceled': True, '_source_change': 'cancel',
        '_provenance': 'calendar_alert',
    }], '2026-09-02')

    assert changed == ['r2']
    assert state['rows']['r1']['date'] == '2026-09-08'
    assert state['rows']['r1']['title'] == 'Soccer Practice'
    assert state['rows']['r2']['date'] == '2026-09-15'
    assert state['rows']['r2']['title'] == 'Canceled: Soccer Practice'


def test_calendar_cancel_updates_one_calendar_row_only_on_exact_date():
    state, _ = e.admit_source_rows(
        e.blank_state('alixgrosbard@gmail.com'), [{
            'kind': 'event', 'title': 'Soccer Practice',
            'date': '2026-09-08', 'source_kind': 'google_calendar',
            'source_uid': 'calendar|invite-a',
            '_provenance': 'calendar_alert',
        }], DAY)

    state, changed = e.admit_source_rows(state, [{
        'kind': 'event', 'title': 'Soccer Practice',
        'date': '2026-09-08', 'source_kind': 'google_calendar',
        'source_uid': 'calendar|cancel-b',
        'canceled': True, '_source_change': 'cancel',
        '_provenance': 'calendar_alert',
    }], '2026-09-02')

    assert changed == ['r1']
    assert len(state['rows']) == 1
    assert state['rows']['r1']['title'] == 'Canceled: Soccer Practice'


def test_calendar_update_keeps_a_child_proved_by_the_rows_stored_evidence():
    children = [{'name': 'Ellie'}, {'name': 'Ruby'}]
    state, _ = e.admit_source_rows(
        e.blank_state('alixgrosbard@gmail.com'), [{
            'kind': 'event', 'title': 'Ellie Soccer Practice',
            'date': '2026-09-08', 'child': 'Ellie',
            'source_kind': 'google_calendar', 'source_uid': 'calendar|ellie',
            '_evidence': 'Ellie Soccer Practice is Tuesday at 5:05 PM.',
            '_provenance': 'calendar_alert',
        }], DAY, children=children)
    assert state['rows']['r1']['child'] == 'Ellie'

    state, _ = e.admit_source_rows(state, [{
        'kind': 'event', 'title': 'Soccer Practice',
        'date': '2026-09-08', 'source_kind': 'google_calendar',
        'source_uid': 'calendar|ellie', '_source_change': 'update',
        '_provenance': 'calendar_alert',
    }], '2026-09-02', children=children)

    assert state['rows']['r1']['child'] == 'Ellie'


def test_published_school_facts_enter_without_choosing_a_child():
    class SchoolDb:
        def get_school_calendar_events_for_user(self, *_args, **_kwargs):
            return [{
                'title': 'Field Day', 'date': '2026-09-18',
                'kind': 'school_day', 'school_name': 'Avenues',
                'raw_uid': 'field-day-2026',
            }]

    state, added = e.inject_published_school_rows(
        e.blank_state('alixgrosbard@gmail.com'), SchoolDb(), 'u1',
        '2026-09-01', children=[{'name': 'Mecca', 'school': 'Avenues'}])

    assert added == ['r1']
    row = e.open_entries(state)[0]
    assert row['title'] == 'Field Day'
    assert row['child'] == ''
    assert row['provenance'] == 'school_calendar'
    assert row['source_label'] == 'Avenues published calendar'


def test_published_school_source_uid_updates_one_row_in_place():
    class SchoolDb:
        date = '2026-09-18'

        def get_school_calendar_events_for_user(self, *_args, **_kwargs):
            return [{
                'title': 'Field Day', 'date': self.date,
                'kind': 'school_day', 'school_name': 'Avenues',
                'raw_uid': 'field-day-2026',
                'source_url': 'https://school.example/calendar',
            }]

    source = SchoolDb()
    state, added = e.inject_published_school_rows(
        e.blank_state('alixgrosbard@gmail.com'), source, 'u1',
        '2026-09-01')
    assert added == ['r1']

    source.date = '2026-09-19'
    state, changed = e.inject_published_school_rows(
        state, source, 'u1', '2026-09-02')

    assert changed == ['r1']
    rows = e.open_entries(state)
    assert len(rows) == 1
    assert rows[0]['date'] == '2026-09-19'
    assert rows[0]['source_url'] == 'https://school.example/calendar'


def test_published_school_source_reads_the_rest_of_the_academic_year():
    class SchoolDb:
        asked = None

        def get_school_calendar_events_for_user(self, *_args, **kwargs):
            self.asked = kwargs
            return [{
                'title': 'Spring Field Day', 'date': '2027-05-21',
                'school_key': 'eisenhower', 'school_name': 'Eisenhower',
                'raw_uid': 'spring-field-day',
                'source_url': 'https://school.example/calendar',
            }]

    source = SchoolDb()
    state, added = e.inject_published_school_rows(
        e.blank_state('parent@example.com'), source, 'u1', '2026-09-01')

    assert source.asked == {'start': '2026-09-01', 'end': '2027-07-31'}
    assert added == ['r1']
    assert e.open_entries(state)[0]['title'] == 'Spring Field Day'


def test_same_calendar_uid_at_two_schools_keeps_two_facts():
    class SchoolDb:
        def get_school_calendar_events_for_user(self, *_args, **_kwargs):
            return [
                {
                    'title': 'Field Day', 'date': '2026-09-18',
                    'school_key': 'avenues', 'school_name': 'Avenues',
                    'raw_uid': 'field-day',
                },
                {
                    'title': 'Field Day', 'date': '2026-09-25',
                    'school_key': 'breck', 'school_name': 'Breck',
                    'raw_uid': 'field-day',
                },
            ]

    state, added = e.inject_published_school_rows(
        e.blank_state('alixgrosbard@gmail.com'), SchoolDb(), 'u1',
        '2026-09-01')

    assert added == ['r1', 'r2']
    assert [(row['location'], row['date']) for row in e.open_entries(state)] \
        == [('Avenues', '2026-09-18'), ('Breck', '2026-09-25')]


def test_published_source_enters_the_same_editorial_evidence_lane_as_mail():
    candidate = {
        'kind': 'event', 'title': 'Field Day', 'date': '2026-09-18',
        'location': 'Eisenhower', 'source_kind': 'school_calendar',
        'source_label': 'Eisenhower published calendar',
        'source_url': 'https://school.example/calendar',
        'source_uid': 'school_calendar|eisenhower|field-day',
        '_provenance': 'school_calendar',
    }
    evidence = e.source_evidence_emails(
        e.blank_state('parent@example.com'), [candidate], DAY)

    assert len(evidence) == 1
    assert evidence[0]['_ledger_direct_source'] == candidate
    assert 'Field Day' in evidence[0]['body']
    assert '2026-09-18' in evidence[0]['body']
    assert evidence[0]['gmail_id'].startswith('direct-source:')

    ops = [{
        'op': 'add', 'kind': 'event', 'title': 'Field Day',
        'date': '2026-09-18', 'email': 1,
        'quote': 'Field Day',
    }]
    state, log = e.apply_ops(
        e.blank_state('parent@example.com'), ops, evidence, DAY)

    assert log[0]['verdict'] == 'applied'
    row = e.open_entries(state)[0]
    assert row['source_kind'] == 'school_calendar'
    assert row['source_url'] == 'https://school.example/calendar'
    assert row['source_uid'] == 'school_calendar|eisenhower|field-day'
    assert row['gmail_id'] == ''


def test_one_writer_may_explicitly_ignore_a_non_family_source_fact():
    candidate = {
        'kind': 'event', 'title': "Superintendent's Listening Tour",
        'date': '2026-09-18', 'source_kind': 'school_calendar',
        'source_label': 'School published calendar',
        'source_url': 'https://school.example/calendar',
        'source_uid': 'school_calendar|district|listening-tour',
        '_provenance': 'school_calendar',
    }
    evidence = e.source_evidence_emails(
        e.blank_state('parent@example.com'), [candidate], DAY)
    ops = [{
        'op': 'ignore_source', 'email': 1,
        'reason': 'adult district listening session',
        'quote': "Superintendent's Listening Tour",
    }]

    state, log = e.apply_ops(
        e.blank_state('parent@example.com'), ops, evidence, DAY)

    assert e.open_entries(state) == []
    assert log[0]['verdict'] == 'applied'
    assert state['source_decisions'][0]['decision'] == 'ignore'
    assert state['source_decisions'][0]['title'] == (
        "Superintendent's Listening Tour")
    assert e.source_evidence_emails(state, [candidate], DAY) == []


def test_writer_must_account_for_every_direct_source_fact():
    evidence = e.source_evidence_emails(
        e.blank_state('parent@example.com'), [{
            'kind': 'event', 'title': 'Picture Retake Day',
            'date': '2026-10-22', 'source_kind': 'school_calendar',
            'source_uid': 'school|picture-retake',
        }], DAY)

    with pytest.raises(RuntimeError, match='left a direct source undecided'):
        e.validate_direct_source_coverage([], evidence)

    ops = [{
        'op': 'add', 'kind': 'event', 'title': 'Picture Retake Day',
        'date': '2026-10-22', 'email': 1, 'quote': 'Picture Retake Day',
    }]
    e.validate_direct_source_coverage(ops, evidence)


def test_writer_must_explicitly_account_for_every_new_primary_email():
    evidence = e.require_evidence_decisions([
        mail('Field Day is September 18.', gmail_id='field-day'),
        mail('Quarterly tax documents are ready.', gmail_id='adult-mail'),
    ])
    ops = [{
        'op': 'add', 'kind': 'event', 'title': 'Field Day',
        'date': '2026-09-18', 'email': 1, 'quote': 'Field Day',
    }]

    with pytest.raises(RuntimeError, match='left evidence undecided: 2'):
        e.validate_evidence_coverage(ops, evidence)

    ops.append({
        'op': 'ignore_mail', 'email': 2,
        'reason': 'adult tax document', 'quote': 'tax documents',
    })
    e.validate_evidence_coverage(ops, evidence)


def test_writer_can_explicitly_ignore_non_kid_mail_with_an_audit_record():
    evidence = e.require_evidence_decisions([
        mail('Quarterly tax documents are ready.', gmail_id='adult-mail'),
    ])
    ops = [{
        'op': 'ignore_mail', 'email': 1,
        'reason': 'adult tax document', 'quote': 'tax documents',
    }]

    state, log = e.apply_ops(
        e.blank_state('parent@example.com'), ops, evidence, DAY)

    assert log[0]['verdict'] == 'applied'
    assert state['evidence_decisions'] == [{
        'gmail_id': 'adult-mail',
        'subject': 'From school',
        'date': DAY,
        'decision': 'ignore',
        'reason': 'adult tax document',
        'decided_at': DAY,
    }]


def test_one_refused_op_keeps_the_whole_evidence_decision_unread():
    evidence = e.require_evidence_decisions([
        mail('Field Day is September 18. Bring a water bottle.',
             gmail_id='field-day'),
    ])
    ops = [
        {
            'op': 'add', 'kind': 'event', 'title': 'Field Day',
            'date': '2026-09-18', 'email': 1, 'quote': 'Field Day',
        },
        {
            'op': 'add', 'kind': 'action', 'title': 'Bring a water bottle',
            'email': 1, 'quote': 'words the source never said',
        },
    ]
    state, log = e.apply_ops(
        e.blank_state('parent@example.com'), ops, evidence, DAY)

    assert [item['verdict'] for item in log] == ['applied', 'skipped']
    with pytest.raises(RuntimeError, match='evidence decision 1 was refused'):
        e.validate_evidence_application(ops, log, evidence)


def test_opening_writer_cannot_silently_omit_primary_mail():
    evidence = e.require_evidence_decisions([
        mail('Mecca starts first grade today.', gmail_id='first-day'),
    ])

    with pytest.raises(RuntimeError, match='left evidence undecided: 1'):
        e.validate_seed_evidence_coverage({
            'events': [], 'action_items': [],
        }, evidence)

    parsed = {
        'events': [], 'action_items': [],
        '_ignored_email_nums': [1],
    }
    e.validate_seed_evidence_coverage(parsed, evidence)
    state, _seeded = e.seed_from_parsed(
        e.blank_state('parent@example.com'), parsed, evidence, DAY)
    assert state['evidence_decisions'][0]['gmail_id'] == 'first-day'


def test_opening_writer_cannot_seed_a_row_without_source_evidence():
    evidence = e.require_evidence_decisions([
        mail('Quarterly tax documents are ready.', gmail_id='adult-mail'),
    ])
    parsed = {
        'events': [{
            'title': 'Invented school carnival', 'date': '2026-09-20',
        }],
        'action_items': [],
        '_ignored_email_nums': [1],
    }

    e.validate_seed_evidence_coverage(parsed, evidence)
    with pytest.raises(RuntimeError, match='opening row has no source'):
        e.validate_seed_row_evidence(parsed, evidence)


def test_published_source_change_updates_its_fact_without_a_fake_email_link():
    state, _ = e.admit_source_rows(
        e.blank_state('parent@example.com'), [{
            'kind': 'event', 'title': 'Field Day', 'date': '2026-09-25',
            'source_kind': 'school_calendar',
            'source_label': 'School published calendar',
            'source_url': 'https://school.example/calendar',
            'source_uid': 'school|field-day',
            '_provenance': 'school_calendar',
        }], DAY)
    evidence = e.source_evidence_emails(state, [{
        'kind': 'event', 'title': 'Field Day', 'date': '2026-09-26',
        'source_kind': 'school_calendar',
        'source_label': 'School published calendar',
        'source_url': 'https://school.example/calendar',
        'source_uid': 'school|field-day',
        '_provenance': 'school_calendar',
    }], '2026-09-04')
    ops = [{
        'op': 'update', 'id': 'r1', 'field': 'date',
        'value': '2026-09-26', 'email': 1,
        'quote': 'Date: 2026-09-26',
    }]

    state, log = e.apply_ops(state, ops, evidence, '2026-09-04')

    assert log[0]['verdict'] == 'applied'
    row = e.open_entries(state)[0]
    assert row['date'] == '2026-09-26'
    assert row['source_kind'] == 'school_calendar'
    assert row['source_url'] == 'https://school.example/calendar'
    assert row['gmail_id'] == ''


def test_opening_writer_accounts_for_direct_sources_without_downstream_filter():
    evidence = e.source_evidence_emails(
        e.blank_state('parent@example.com'), [
            {
                'kind': 'event', 'title': 'Field Day',
                'date': '2026-09-25', 'source_kind': 'school_calendar',
                'source_label': 'School published calendar',
                'source_url': 'https://school.example/calendar',
                'source_uid': 'school|field-day',
                '_provenance': 'school_calendar',
            },
            {
                'kind': 'event', 'title': 'Prospective Family School Tour',
                'date': '2026-09-28', 'source_kind': 'school_calendar',
                'source_label': 'School published calendar',
                'source_url': 'https://school.example/calendar',
                'source_uid': 'school|tour',
                '_provenance': 'school_calendar',
            },
        ], DAY)
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{
            'title': 'School: Field Day', 'date': '2026-09-25',
            'source_email_num': 1,
        }],
        'action_items': [],
        '_ignored_source_email_nums': [2],
    }

    e.validate_seed_direct_source_coverage(parsed, evidence)
    state, seeded_ids = e.seed_from_parsed(
        e.blank_state('parent@example.com'), parsed, evidence, DAY)

    assert seeded_ids == ['r1']
    row = e.open_entries(state)[0]
    assert row['source_uid'] == 'school|field-day'
    assert row['source_url'] == 'https://school.example/calendar'
    assert row['gmail_id'] == ''
    assert state['source_decisions'][0]['source_uid'] == 'school|tour'


def test_opening_writer_cannot_silently_omit_a_direct_source():
    evidence = e.source_evidence_emails(
        e.blank_state('parent@example.com'), [{
            'kind': 'event', 'title': 'Picture Day',
            'date': '2026-09-15', 'source_kind': 'school_calendar',
            'source_uid': 'school|picture-day',
        }], DAY)

    with pytest.raises(RuntimeError, match='left a direct source undecided'):
        e.validate_seed_direct_source_coverage({
            'events': [], 'action_items': [],
        }, evidence)


def test_seed_confidence_requires_resolved_gmail_id_and_title_support():
    emails = [mail(
        'Field Day is September 18.', gmail_id='field-day',
        subject='September calendar')]
    parsed = {
        'events': [
            {
                'title': 'Field Day', 'date': '2026-09-18',
                'gmail_id': 'field-day',
            },
            {
                'title': 'Picture Day', 'date': '2026-09-19',
                'source_email_num': 1,
            },
        ],
        'action_items': [],
    }

    state, _seeded = e.seed_from_parsed(
        e.blank_state('parent@example.com'), parsed, emails, DAY)

    assert state['rows']['r1']['confidence'] == e.HIGH
    assert state['rows']['r2']['confidence'] == e.LOW


def test_quote_verified_update_promotes_a_low_row_and_reports_it():
    state = seeded([{
        'kind': 'event', 'title': 'Field Day', 'date': '2026-09-18',
    }])
    state['rows']['r1']['confidence'] = e.LOW
    ops = [{
        'op': 'update', 'id': 'r1', 'field': 'date',
        'value': '2026-09-19', 'email': 1,
        'quote': 'Field Day moved to September 19',
    }]

    state, log = e.apply_ops(
        state, ops,
        [mail('Field Day moved to September 19.', gmail_id='new-date')],
        DAY)

    assert state['rows']['r1']['confidence'] == e.HIGH
    assert log[0]['low_promoted'] is True


def test_low_rows_are_labeled_unconfirmed_in_the_ops_prompt():
    row = e.new_row('r1', {
        'kind': 'event', 'title': 'Field Day', 'date': '2026-09-18',
    }, DAY, evidence='field day is september 18', confidence=e.LOW)

    prompt = e.build_ops_prompt([], [row], [], DAY)

    assert 'UNCONFIRMED — re-examine' in prompt


def test_one_off_past_event_ages_without_aging_an_overdue_task():
    state = seeded([
        {'kind': 'event', 'title': 'Yesterday field day',
         'date': '2026-08-31'},
        {'kind': 'action', 'title': 'Return the overdue form',
         'date': '2026-08-31'},
    ])

    changed = e.advance_and_age_rows(state, '2026-09-01')

    assert changed == ['r1']
    assert [row['title'] for row in e.open_entries(state)] == [
        'Return the overdue form']
    assert state['rows']['r1']['status'] == 'aged'


def test_the_read_receipt_list_is_bounded(monkeypatch):
    monkeypatch.setattr(e, 'SEEN_IDS_KEPT', 5)
    state = e.blank_state('alixgrosbard@gmail.com')
    state, _ = e.apply_ops(
        state, [], [mail('x', gmail_id=f'g{i}') for i in range(20)], DAY)
    assert state['seen_gmail_ids'] == [f'g{i}' for i in range(15, 20)]


def test_corrupt_state_is_quarantined_alerted_and_skips_the_day(
        tmp_path, monkeypatch):
    import app_state
    path = tmp_path / 'family.json'
    previous = seeded([{
        'kind': 'event', 'title': 'Field Day', 'date': '2026-09-18',
    }])
    app_state.set(e.path_key(str(path), e.LEDGER_PREV_KEY),
                  json.dumps(previous))
    app_state.set(e.path_key(str(path)), '{"rows":')
    alerts = _alerts(monkeypatch)

    report = e.run_shadow_day(
        None, 'u1', 'alixgrosbard@gmail.com', day=DAY, emails=[],
        full_brief=lambda: (_ for _ in ()).throw(
            AssertionError('a corrupt ledger started over')),
        render=lambda _parsed: ('<html/>', '', 'subject'),
        shipped_html='', path=str(path))

    assert report['state_corrupt'] is True
    assert report['ok'] is False
    assert json.loads(_stored(str(path))) == previous
    quarantined = _quarantined(str(path))
    assert len(quarantined) == 1
    assert quarantined[0][1] == '{"rows":'
    assert len(alerts) == 1
    # The ledger the next run reads is the restored previous one.
    assert e.load_state('alixgrosbard@gmail.com',
                        path=str(path)) == previous


def test_save_state_keeps_the_previous_file(tmp_path):
    path = tmp_path / 'family.json'
    first = seeded([{'kind': 'event', 'title': 'Field Day'}])
    second = seeded([{'kind': 'event', 'title': 'Picture Day'}])

    e.save_state(first, 'parent@example.com', path=str(path))
    e.save_state(second, 'parent@example.com', path=str(path))

    assert e.load_state('parent@example.com', path=str(path)) == second
    assert json.loads(_stored(str(path), e.LEDGER_PREV_KEY)) == first


def test_the_report_carries_what_was_applied_not_only_what_was_refused(tmp_path):
    p = str(tmp_path / 's.json')
    e.run_shadow_day(
        None, 'u1', 'alixgrosbard@gmail.com', day='2026-09-03',
        emails=[mail('Picnic on the 8th.', gmail_id='g1')],
        full_brief=lambda: {'events': [{'title': 'Picnic', 'child': 'Lucie',
                                        'date': '2026-09-08',
                                        'gmail_id': 'g1'}],
                            'action_items': []},
        render=lambda parsed: ('<html/>', '', 's'), shipped_html='', path=p)

    import letter_ledger_engine as mod
    real = mod.request_ops
    mod.request_ops = lambda *a, **kw: (
        [{'op': 'add', 'kind': 'event', 'title': 'Book fair', 'child': 'Jack',
          'email': 1, 'quote': 'the book fair'},
         {'op': 'remove', 'id': 'r99', 'email': 1, 'quote': 'the book fair'}],
        {'model': 'test'})
    try:
        out = e.run_shadow_day(
            None, 'u1', 'alixgrosbard@gmail.com', day='2026-09-04',
            emails=[mail('Picnic on the 8th.', gmail_id='g1'),
                    mail('Save the date for the book fair.', gmail_id='g2')],
            render=lambda parsed: ('<html/>', '', 's'), shipped_html='', path=p)
    finally:
        mod.request_ops = real
    verdicts = [(l['op'], l['verdict']) for l in out['op_log']]
    assert verdicts == [('add', 'applied'), ('remove', 'skipped')]


# ---------------------------------------------------------------------------
# The admin surface, and OFF being genuinely off
# ---------------------------------------------------------------------------

def test_the_admin_surface_exists_and_the_flag_is_registered():
    import web_server as ws
    assert sorted(str(r) for r in ws.app.url_map.iter_rules()
                  if str(r).startswith('/admin/letter-ledger')) == [
        '/admin/letter-ledger', '/admin/letter-ledger/run',
        '/admin/letter-ledger/view']
    assert 'LETTER_LEDGER_SHADOW_ENABLED' in [f[0] for f in ws._KNOWN_FLAGS]


def test_nothing_in_a_send_path_imports_this_engine():
    """OFF is byte-identical by construction, not by measurement: no
    module that builds or sends a letter reaches this one."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    for name in ('main.py', 'digest_sender.py', 'oneshot_digest.py',
                 'scheduler.py', 'email_service.py', 'digest_recovery.py'):
        assert 'letter_ledger_engine' not in (root / name).read_text(), name


def test_a_ledger_row_whose_date_has_passed_is_not_reported_as_a_loss(monkeypatch):
    state = seeded([{'kind': 'event', 'title': 'Labor Day picnic',
                     'child': 'Jack', 'date': '2026-09-01'}])
    monkeypatch.setattr(e, 'rows_from_shipped', lambda html: [])
    diff = e.compare_to_shipped(state, '<html/>', day='2026-09-10')
    assert diff['only_in_ledger'][0]['expected'] is False
    assert 'right to drop it' in diff['only_in_ledger'][0]['why']


def test_a_shipped_row_the_ledger_settled_is_named_as_settled(monkeypatch):
    state = seeded([{'kind': 'action', 'title': 'Pay the camp deposit',
                     'child': 'Jack', 'date': '2026-09-10'}])
    state['rows']['r1']['status'] = 'dismissed'
    monkeypatch.setattr(e, 'rows_from_shipped', lambda html: [
        {'title': 'Pay the camp deposit', 'child': 'Jack'}])
    diff = e.compare_to_shipped(state, '<html/>', day=DAY)
    only = diff['only_in_shipped'][0]
    assert only['settled_as'] == 'r1'
    assert 'no memory and wrote it again' in only['why']


# ---------------------------------------------------------------------------
# A quote proves the words, not the subject
# ---------------------------------------------------------------------------

def test_a_stray_quote_from_unrelated_mail_cannot_kill_a_row():
    """The one place a real row can vanish for good. Five characters
    lifted out of any new email must not settle any open row."""
    state = seeded([{'kind': 'action', 'title': 'Return the media release',
                     'child': 'Lucie', 'date': '2026-09-09'}])
    ops = [{'op': 'remove', 'id': 'r1', 'reason': 'cancelled', 'email': 1,
            'quote': 'the book fair is cancelled'}]
    state, log = e.apply_ops(
        state, ops, [mail('Note: the book fair is cancelled.')], DAY)
    assert e.open_entries(state)[0]['status'] == 'open'
    assert log[0]['reason'] == 'that email is not about this row'


def test_mail_that_names_the_row_may_settle_it():
    state = seeded([{'kind': 'action', 'title': 'Return the media release',
                     'child': 'Lucie', 'date': '2026-09-09'}])
    ops = [{'op': 'complete', 'id': 'r1', 'email': 1,
            'quote': 'we have received your media release'}]
    state, log = e.apply_ops(
        state, ops,
        [mail('Thank you - we have received your media release for Lucie.')],
        DAY)
    assert e.open_entries(state) == []
    assert log[0]['verdict'] == 'applied'


def test_a_rows_own_email_is_always_about_it():
    row = {'title': 'Something with no shared words at all',
           'gmail_id': 'g1'}
    assert e.email_is_about_row(row, mail('unrelated text', gmail_id='g1'))
    assert not e.email_is_about_row(row, mail('unrelated text', gmail_id='g2'))


def test_an_unrelated_email_cannot_move_a_date_either():
    state = seeded([{'kind': 'event', 'title': 'Back to School Night',
                     'child': 'Jack', 'date': '2026-09-11'}])
    ops = [{'op': 'update', 'id': 'r1', 'field': 'date', 'value': '2026-09-25',
            'email': 1, 'quote': 'moved to September 25'}]
    state, log = e.apply_ops(
        state, ops, [mail('The book fair moved to September 25.')], DAY)
    assert e.open_entries(state)[0]['date'] == '2026-09-11'
    assert log[0]['reason'] == 'that email is not about this row'


def test_the_senders_address_is_not_evidence_that_mail_is_about_a_row():
    """Every email from the school office contains the word 'school'.
    Counting the sender made every row about every message."""
    row = {'title': 'Back to School Night', 'gmail_id': 'g1'}
    assert not e.email_is_about_row(
        row, mail('The book fair moved to September 25.', gmail_id='g2',
                  sender='office@school.org', subject='From school'))
    assert e.email_is_about_row(
        row, mail('Back to School Night is September 25.', gmail_id='g2'))


def test_five_near_identical_pre_k_rows_from_a_real_letter_stay_five(monkeypatch):
    """The titles below are read verbatim out of Alix's real 2.0 letter of
    2026-08-27: five Pre-K Transition rows, one kid, near-identical
    wording, four of them sharing 'Whole Group'. The ledger holds them on
    their own five dates. The comparison must return five matched and
    nothing lost -- not one row and four ghosts."""
    real = [
        'Ethical Culture Fieldston School: Pre-K Transition, Group A & B (short day)',
        'Ethical Culture Fieldston School: Pre-K Transition, Whole Group (8:45-11:30)',
        'Ethical Culture Fieldston School: Pre-K Transition, Group A (10:30-11:30)',
        'Ethical Culture Fieldston School: Pre-K Transition, Whole Group 8:45 to lunch',
        'Ethical Culture Fieldston School: Pre-K Transition, Lunch for Group B',
    ]
    dates = ['2026-09-14', '2026-09-15', '2026-09-16', '2026-09-17',
             '2026-09-18']
    state = seeded([{'kind': 'event', 'title': t, 'child': 'Lucie', 'date': d}
                    for t, d in zip(real, dates)])
    monkeypatch.setattr(e, 'rows_from_shipped',
                        lambda html: [{'title': t, 'child': 'Lucie'}
                                      for t in real])
    diff = e.compare_to_shipped(state, '<html/>', day='2026-09-10')
    assert diff['ledger_rows'] == 5
    assert diff['shipped_rows'] == 5
    assert diff['both'] == 5
    assert diff['only_in_ledger'] == []
    assert diff['only_in_shipped'] == []


# ---------------------------------------------------------------------------
# "Lost" and "re-attributed overnight" are different findings
# ---------------------------------------------------------------------------

def test_a_row_whose_kid_pill_changed_overnight_is_not_reported_as_lost(monkeypatch):
    """Alix's real letters, 2026-08-26 -> 08-27: four of Lucie's rows came
    back on Jack, 'First day of school' among them. The matcher refuses to
    pair them, and it is right to -- but calling that a loss hides a
    wrong-kid defect inside an amnesia number."""
    state = seeded([{'kind': 'event', 'child': 'Lucie',
                     'title': 'Ethical Culture Fieldston School: First day of school'}])
    monkeypatch.setattr(e, 'rows_from_shipped', lambda html: [
        {'title': 'Ethical Culture Fieldston School: First day of school',
         'child': 'Jack'}])
    diff = e.compare_to_shipped(state, '<html/>', day=DAY)
    assert diff['only_in_ledger'] == []
    assert diff['only_in_shipped'] == []
    said = diff['same_words_not_matched'][0]
    assert 'kid pill changed (Lucie -> Jack)' in said['why']


def test_a_title_that_only_grew_a_clock_is_not_reported_as_lost(monkeypatch):
    """Same corpus: "Mattheo's 8th Birthday Party" came back as
    "...Party 12 pm". W2 refuses on the differing number, which is what
    keeps Week 9 from Week 11 -- so name the reason instead of counting
    one loss and one arrival."""
    state = seeded([{'kind': 'event', 'title': "Mattheo's 8th Birthday Party",
                     'child': 'Jack'}])
    monkeypatch.setattr(e, 'rows_from_shipped', lambda html: [
        {'title': "Mattheo's 8th Birthday Party 12 pm", 'child': 'Jack'}])
    diff = e.compare_to_shipped(state, '<html/>', day=DAY)
    assert diff['only_in_ledger'] == []
    # Since the 2026-09-02 instrument fix the delivered side loses its
    # display clock before matching, so this is a plain match rather
    # than an explained refusal.
    assert diff['only_in_shipped'] == []
    assert diff['both'] == 1
    assert diff['same_words_not_matched'] == []


def test_explaining_a_difference_never_pairs_two_real_rows():
    """The explainer is looser than the matcher on purpose, so it must
    never be reachable from anything that changes a ledger. Betty's three
    forms still refuse each other where it counts."""
    a = {'title': 'Submit health enrollment to Breck School', 'child': 'Anne',
         'date': '2026-09-10'}
    b = {'title': 'Submit health enrollment to Breck School', 'child': 'John',
         'date': '2026-09-10'}
    assert e.refusal_between(a, b)          # explainable, and still refused
    assert ll.same_row(a, b) == 0
    assert not e._settled_lookalike({'rows': {'r1': dict(a, id='r1',
                                                        status='dismissed',
                                                        last_seen=DAY)}},
                                    b, DAY)


# ---------------------------------------------------------------------------
# Two delivered letters, compared by the row ids they carry
# ---------------------------------------------------------------------------

def _shipped(rows):
    """Minimal stand-in for rows_from_shipped's output."""
    return [{'title': t, 'child': c, 'item_kind': 'event', 'item_id': i}
            for t, c, i in rows]


def test_two_delivered_letters_compare_by_stored_id(monkeypatch):
    seen = {}

    def fake(html):
        return seen[html]

    seen['A'] = _shipped([('First day of school', 'Lucie', 'id-1'),
                          ('Camp last day', 'Jack', 'id-2')])
    seen['B'] = _shipped([('First day of school', 'Jack', 'id-1'),
                          ('Book fair', 'Jack', 'id-3')])
    monkeypatch.setattr(e, 'rows_from_shipped', fake)
    d = e.compare_shipped_pair('A', 'B')
    assert d['kept'] == 1
    assert [r['title'] for r in d['gone']] == ['Camp last day']
    assert [r['title'] for r in d['arrived']] == ['Book fair']
    assert d['changed_child'] == [
        {'id': 'id-1', 'title': 'First day of school',
         'was': 'Lucie', 'now': 'Jack'}]


def test_a_row_that_only_gained_a_clock_is_a_retitle_not_a_loss(monkeypatch):
    monkeypatch.setattr(e, 'rows_from_shipped', lambda h: _shipped(
        [("Mattheo's 8th Birthday Party", 'Jack', 'id-1')] if h == 'A'
        else [("Mattheo's 8th Birthday Party 12 pm", 'Jack', 'id-1')]))
    d = e.compare_shipped_pair('A', 'B')
    assert d['gone'] == [] and d['arrived'] == []
    assert d['changed_title'][0]['now'].endswith('12 pm')


def test_family_and_a_blank_pill_are_the_same_absence_of_a_name():
    assert e.normalize_kid_label('Family') == e.normalize_kid_label('')
    assert e.normalize_kid_label('Lucie') != e.normalize_kid_label('Jack')


def test_rows_with_no_id_are_counted_apart_not_folded_into_the_exact_numbers(
        monkeypatch):
    monkeypatch.setattr(e, 'rows_from_shipped', lambda h: (
        _shipped([('A row', 'Jack', 'id-1')])
        + [{'title': 'No id here', 'child': 'Jack', 'item_kind': '',
            'item_id': ''}]))
    d = e.compare_shipped_pair('A', 'B')
    assert d['rows_a'] == 2 and d['identified_a'] == 1
    assert d['unidentified_a'] == 1
    assert d['kept'] == 1


def test_the_delivered_letter_really_does_carry_row_ids():
    """Not a mock: the affordance links in 2.0's own markup name kind and
    id, which is what makes an exact day-over-day measurement possible."""
    html = (
        '<div style="font-family:\'Fraunces\',Georgia,serif;font-size:17px;'
        'line-height:1.3">First day of school</div>'
        '<span style="border-radius:100px;">Lucie</span>'
        '<a href="https://dailynest.io/track?u=U&kind=event'
        '&id=2384eb44-7643-459e-ba54-4f365f2bd8c2'
        '&aff=add_to_calendar">+ Calendar</a>')
    rows = e.rows_from_shipped(html)
    assert rows[0]['item_id'] == '2384eb44-7643-459e-ba54-4f365f2bd8c2'
    assert rows[0]['item_kind'] == 'event'


# ---------------------------------------------------------------------------
# The daily tick. Once a day, in the quiet band, or not at all.
# ---------------------------------------------------------------------------

class _FakeDB:
    def get_user_by_email(self, email):
        return {'id': 'u1', 'email': email}


def test_the_tick_does_nothing_while_the_flag_is_off(monkeypatch):
    monkeypatch.delenv('LETTER_LEDGER_SHADOW_ENABLED', raising=False)
    out = e.daily_tick(_FakeDB())
    assert out['ran'] == [] and out['skipped'] == 'flag off'


def test_the_tick_refuses_to_run_during_a_send_window(monkeypatch):
    """It spends a model call and a Gmail fetch on the one web worker.
    That is the shape of job that took the site down during the 7am wave
    on 2026-08-26, so the clock gate is not optional."""
    spawned = []
    monkeypatch.setattr(e, 'spawn_shadow_day',
                        lambda *a, **kw: spawned.append(a))
    out = e.daily_tick(_FakeDB(), now_utc=datetime(2026, 9, 3, 11, 30))
    assert spawned == []
    assert 'send window' in out['skipped']


def _spawn_stub(spawned):
    """Stands in for spawn_shadow_day, keeping its real contract: it takes
    the day's claim and answers None when the day is already spent."""
    def fake(user_id, email, day=None, force=False):
        if not force and not e.claim_day(email, day):
            return None
        spawned.append((email, day))
        return 'thread'
    return fake


def test_the_tick_runs_once_in_the_quiet_band(monkeypatch, tmp_path):
    monkeypatch.setenv('LETTER_LEDGER_SHADOW_ACCOUNTS',
                       'alixgrosbard@gmail.com')
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    spawned = []
    monkeypatch.setattr(e, 'spawn_shadow_day', _spawn_stub(spawned))
    out = e.daily_tick(_FakeDB(), now_utc=datetime(2026, 9, 3, 2, 30))
    assert out['ran'] == ['alixgrosbard@gmail.com']
    assert spawned == [('alixgrosbard@gmail.com', '2026-09-03')]


def test_the_tick_caps_a_large_scope_at_eight_families(monkeypatch, tmp_path):
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    accounts = frozenset(f'family{i:02d}@example.com' for i in range(20))
    monkeypatch.setattr(e, 'shadow_scope', lambda: accounts)
    monkeypatch.setattr(e, 'load_state', lambda email: e.blank_state(email))
    spawned = []
    monkeypatch.setattr(
        e, 'spawn_shadow_day',
        lambda user_id, email, day=None, force=False:
        spawned.append(email) or 'thread')

    out = e.daily_tick(_FakeDB(), now_utc=datetime(2026, 9, 3, 2, 30))

    assert len(spawned) == 8
    assert len(out['ran']) == 8


def test_shadow_run_refuses_while_advance_build_is_in_flight(
        monkeypatch, tmp_path):
    import first_letter_freeze

    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    monkeypatch.setattr(
        first_letter_freeze, 'build_in_flight', lambda: True, raising=False)
    started = []
    monkeypatch.setattr(
        e, 'run_shadow_day', lambda *a, **kw: started.append(a) or {'ok': True})

    thread = e.spawn_shadow_day(
        'u1', 'alixgrosbard@gmail.com', day=DAY, force=True)

    assert thread is None
    assert started == []


def test_shadow_families_run_serially(monkeypatch, tmp_path):
    import database
    import threading
    import time

    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    import app_state
    _real_db = database.Database()
    # app_state still needs the real (temp) database.
    monkeypatch.setattr(app_state, '_db', lambda: _real_db)
    monkeypatch.setattr(database, 'Database', lambda: object())
    gate = threading.Event()
    first_started = threading.Event()
    guard = threading.Lock()
    active = {'now': 0, 'maximum': 0}

    def slow_run(*args, **kwargs):
        with guard:
            active['now'] += 1
            active['maximum'] = max(active['maximum'], active['now'])
            first_started.set()
        gate.wait(1)
        with guard:
            active['now'] -= 1
        return {'ok': True, 'mode': 'quiet'}

    monkeypatch.setattr(e, 'run_shadow_day', slow_run)
    first = e.spawn_shadow_day('u1', 'one@example.com', day=DAY, force=True)
    assert first_started.wait(1)
    second = e.spawn_shadow_day('u2', 'two@example.com', day=DAY, force=True)
    time.sleep(0.05)
    assert active['maximum'] == 1
    gate.set()
    first.join(1)
    second.join(1)


def test_the_tick_does_not_run_a_second_time_the_same_day(monkeypatch, tmp_path):
    monkeypatch.setenv('LETTER_LEDGER_SHADOW_ACCOUNTS',
                       'alixgrosbard@gmail.com')
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    state = e.blank_state('alixgrosbard@gmail.com')
    state['history'] = [{'day': '2026-09-03', 'mode': 'ops'}]
    e.save_state(state, 'alixgrosbard@gmail.com')
    spawned = []
    monkeypatch.setattr(e, 'spawn_shadow_day',
                        lambda *a, **kw: spawned.append(a))
    out = e.daily_tick(_FakeDB(), now_utc=datetime(2026, 9, 3, 2, 30))
    assert spawned == [] and out['ran'] == []


def test_a_missing_letter_walks_back_a_few_days_rather_than_reporting_none():
    """The tick fires around 02:30 UTC and her letter goes out near 11:00,
    so today's does not exist yet. Reading yesterday's is honest;
    reporting 'no letter' would not be."""
    seen = []

    class DB:
        pass

    import delivered_letter_history as history

    def rows(db, uid, start, end):
        seen.append(start)
        return ([{'resend_message_id': 'm1', 'digest_content': '<html/>'}]
                if start == '2026-09-02' else [])

    orig_rows = history.digest_rows_in_window
    orig_fetch = history.fetch_delivered_html
    history.digest_rows_in_window = rows
    history.fetch_delivered_html = (
        lambda mid, stored, **kw: ('<html/>', 'resend'))
    try:
        html, source = e.shipped_letter_html(DB(), 'u1', '2026-09-03')
    finally:
        history.digest_rows_in_window = orig_rows
        history.fetch_delivered_html = orig_fetch
    assert html == '<html/>'
    assert source == 'resend (2026-09-02)'      # says which morning it read
    assert seen == ['2026-09-03', '2026-09-02']


# ---------------------------------------------------------------------------
# A quiet day costs nothing
# ---------------------------------------------------------------------------

def test_no_new_mail_and_nothing_to_repair_makes_no_model_call(tmp_path):
    p = str(tmp_path / 's.json')
    e.run_shadow_day(
        None, 'u1', 'alixgrosbard@gmail.com', day='2026-09-03',
        emails=[mail('Picnic on the 8th.', gmail_id='g1')],
        full_brief=lambda: {'events': [{'title': 'Picnic', 'child': 'Lucie',
                                        'date': '2026-09-08', 'time': '17:00',
                                        'gmail_id': 'g1'}],
                            'action_items': []},
        render=lambda parsed: ('<html/>', '', 's'), shipped_html='', path=p)

    import letter_ledger_engine as mod
    called = {'n': 0}
    real = mod.request_ops

    def counted(*a, **kw):
        called['n'] += 1
        return [], {}

    mod.request_ops = counted
    try:
        out = e.run_shadow_day(
            None, 'u1', 'alixgrosbard@gmail.com', day='2026-09-04',
            emails=[mail('Picnic on the 8th.', gmail_id='g1')],
            render=lambda parsed: ('<html/>', '', 's'), shipped_html='', path=p)
    finally:
        mod.request_ops = real
    assert out['mode'] == 'quiet'
    assert called['n'] == 0
    assert out['rows'] == 1


def test_a_row_with_a_gap_is_still_worth_asking_about_on_a_quiet_day():
    state = seeded([{'kind': 'event', 'title': 'Imaging appointment',
                     'child': 'Jack', 'date': '',
                     '_evidence': 'appointment is thursday september 10'}])
    assert e.has_work(state, [])
    state['rows']['r1']['repair_tried'] = DAY
    assert not e.has_work(state, [])          # one attempt, not one a morning


def test_a_row_is_offered_to_repair_once_in_its_life(tmp_path):
    p = str(tmp_path / 's.json')
    e.run_shadow_day(
        None, 'u1', 'alixgrosbard@gmail.com', day='2026-09-03',
        emails=[mail('Imaging appointment for Jack.', gmail_id='g1')],
        full_brief=lambda: {'events': [], 'action_items': [
            {'task': 'Pre-register for imaging', 'child': 'Jack',
             'deadline': '', 'gmail_id': 'g1'}]},
        render=lambda parsed: ('<html/>', '', 's'), shipped_html='', path=p)

    import letter_ledger_engine as mod
    calls = {'n': 0}
    real = mod.request_ops
    mod.request_ops = lambda *a, **kw: (calls.__setitem__('n', calls['n'] + 1)
                                        or ([{
                                            'op': 'no_repair', 'id': 'r1',
                                            'reason': 'source has no date',
                                        }], {'model': 't'}))
    try:
        for day in ('2026-09-04', '2026-09-05', '2026-09-06'):
            e.run_shadow_day(
                None, 'u1', 'alixgrosbard@gmail.com', day=day,
                emails=[mail('Imaging appointment for Jack.', gmail_id='g1')],
                render=lambda parsed: ('<html/>', '', 's'),
                shipped_html='', path=p)
    finally:
        mod.request_ops = real
    assert calls['n'] == 1
    assert e.load_state('x', path=p)['rows']['r1']['repair_tried'] == '2026-09-04'


def test_only_rows_the_writer_mentions_spend_their_repair_attempt(
        tmp_path, monkeypatch):
    path = str(tmp_path / 'repair.json')
    state = e.blank_state('alixgrosbard@gmail.com')
    state['initialized_at'] = '2026-09-01'
    for index in range(1, 6):
        row = e.new_row(
            f'r{index}', {
                'kind': 'event', 'title': f'Unconfirmed event {index}',
                'date': '',
            }, '2026-09-01', evidence=f'event {index} needs a date',
            confidence=e.LOW)
        state['rows'][row['id']] = row
    e.save_state(state, 'alixgrosbard@gmail.com', path=path)
    monkeypatch.setattr(e, 'request_ops', lambda *_a, **_k: ([
        {
            'op': 'repair', 'id': 'r1', 'field': 'date',
            'value': '2026-09-10', 'quote': 'event 1 needs a date',
        },
        {
            'op': 'no_repair', 'id': 'r2',
            'reason': 'source has no date',
        },
    ], {'model': 'test'}))

    report = e.run_shadow_day(
        None, 'u1', 'alixgrosbard@gmail.com', day='2026-09-04',
        emails=[], render=lambda _parsed: ('<html/>', '', 'subject'),
        shipped_html='', path=path)

    assert report['ok'] is True
    saved = e.load_state('x', path=path)
    assert saved['rows']['r1']['repair_tried'] == '2026-09-04'
    assert saved['rows']['r2']['repair_tried'] == '2026-09-04'
    assert all('repair_tried' not in saved['rows'][f'r{i}']
               for i in (3, 4, 5))


def test_the_prompt_only_shows_evidence_for_rows_repair_can_still_act_on():
    tried = {'id': 'r1', 'kind': 'event', 'title': 'Old row', 'child': '',
             'date': '', 'time': '', 'evidence': 'SECRET-ALREADY-TRIED',
             'repair_tried': '2026-09-01'}
    fresh = {'id': 'r2', 'kind': 'event', 'title': 'New row', 'child': '',
             'date': '', 'time': '', 'evidence': 'STILL-OPEN-EVIDENCE'}
    prompt = e.build_ops_prompt([], [tried, fresh], [], DAY)
    assert 'SECRET-ALREADY-TRIED' not in prompt
    assert 'STILL-OPEN-EVIDENCE' in prompt


def test_the_seed_day_briefs_the_window_it_already_fetched(monkeypatch,
                                                           tmp_path):
    """A second Gmail fetch is a DIFFERENT window, so the seeded rows
    would cite emails this run never saw and every one would be minted
    with no evidence -- which is what Lane 2 reads to repair a date."""
    seen = {}

    class FakeOneshot:
        @staticmethod
        def run_oneshot_digest(db, user_id, **kw):
            seen.update(kw)
            return {'events': [{'title': 'Picnic', 'child': 'Lucie',
                                'date': '2026-09-08', 'gmail_id': 'g1'}],
                    'action_items': []}

    monkeypatch.setitem(sys.modules, 'oneshot_digest', FakeOneshot)
    window = [mail('Picnic on the 8th.', gmail_id='g1')]
    out = e.run_shadow_day(
        None, 'u1', 'alixgrosbard@gmail.com', day=DAY, emails=window,
        render=lambda p: ('<html/>', '', 's'), shipped_html='',
        path=str(tmp_path / 's.json'))
    assert out['mode'] == 'seed'
    assert seen['emails'] == window
    assert seen['persist'] is False
    assert not seen.get('first_double_check')   # that reviewer emails her
    state = e.load_state('alixgrosbard@gmail.com', path=str(tmp_path / 's.json'))
    assert state['rows']['r1']['evidence']      # repair has something to read


def test_two_watchdog_processes_ticking_at_once_produce_one_run(monkeypatch,
                                                                tmp_path):
    """The sweep runs from two independent processes -- a cron every 10
    minutes and the in-process scheduler every 5. Checking the history
    and then spawning is a read-then-write across processes, so both can
    pass and both spend a model call."""
    monkeypatch.setenv('LETTER_LEDGER_SHADOW_ACCOUNTS',
                       'alixgrosbard@gmail.com')
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    spawned = []
    monkeypatch.setattr(e, 'spawn_shadow_day', _spawn_stub(spawned))
    when = datetime(2026, 9, 3, 2, 30)
    first = e.daily_tick(_FakeDB(), now_utc=when)
    second = e.daily_tick(_FakeDB(), now_utc=when)     # the other process
    assert first['ran'] == ['alixgrosbard@gmail.com']
    assert second['ran'] == []
    assert len(spawned) == 1


def test_the_claim_is_per_day_so_tomorrow_still_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    assert e.claim_day('alixgrosbard@gmail.com', '2026-09-03')
    assert not e.claim_day('alixgrosbard@gmail.com', '2026-09-03')
    assert e.claim_day('alixgrosbard@gmail.com', '2026-09-04')


def test_an_unreadable_store_refuses_the_run_rather_than_doubling_it(
        monkeypatch):
    import app_state

    def broken(*a, **k):
        raise RuntimeError('database unreachable')

    monkeypatch.setattr(app_state, 'claim', broken)
    assert not e.claim_day('alixgrosbard@gmail.com', '2026-09-03')


def test_a_claim_spent_on_the_old_disk_file_still_counts(
        monkeypatch, tmp_path):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    folder = tmp_path / 'letter_ledger' / 'claims'
    folder.mkdir(parents=True)
    (folder / 'alixgrosbard_2026-09-03').write_text('')
    assert not e.claim_day('alixgrosbard@gmail.com', '2026-09-03')
    assert e.claim_day('alixgrosbard@gmail.com', '2026-09-04')


def test_a_run_that_died_before_asking_anything_hands_the_day_back(
        monkeypatch, tmp_path):
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    assert e.claim_day('alixgrosbard@gmail.com', DAY)
    assert not e.claim_day('alixgrosbard@gmail.com', DAY)
    assert e.release_day('alixgrosbard@gmail.com', DAY)
    assert e.claim_day('alixgrosbard@gmail.com', DAY)


def test_releasing_a_day_nobody_claimed_is_harmless(monkeypatch, tmp_path):
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    assert not e.release_day('alixgrosbard@gmail.com', DAY)


# ---------------------------------------------------------------------------
# A family that cannot be read tonight is skipped, not retried every tick.
# Nora, 2026-09-14/15: no Gmail tokens, ~70 claim-fail-release loops a night.
# ---------------------------------------------------------------------------

class _TokenlessDB(_FakeDB):
    """A family whose token row was deleted outright (no reauth mark)."""
    def get_user_tokens(self, user_id):
        return None

    def is_paused(self, user_id, today_iso=None):
        return False

    def digests_stopped(self, user_id):
        return False

    def is_reauth_required(self, user_id):
        return False


class _ReadableDB(_TokenlessDB):
    def get_user_tokens(self, user_id):
        return {'access_token': 'a', 'refresh_token': 'r'}


class _ReconnectDB(_ReadableDB):
    def is_reauth_required(self, user_id):
        return True


def test_no_gmail_tokens_is_a_reason_not_to_run_the_shadow():
    user = {'id': 'u1', 'email': 'nora@example.com', 'is_active': 1}
    assert e.shadow_skip_reason(_TokenlessDB(), user) == 'no Gmail tokens'


def test_a_reconnect_mark_is_a_reason_not_to_run_the_shadow():
    user = {'id': 'u1', 'email': 'nora@example.com', 'is_active': 1}
    assert e.shadow_skip_reason(_ReconnectDB(), user) == \
        'needs to reconnect Gmail'


def test_a_readable_family_has_no_skip_reason():
    user = {'id': 'u1', 'email': 'alixgrosbard@gmail.com', 'is_active': 1}
    assert e.shadow_skip_reason(_ReadableDB(), user) == ''


def test_an_unreadable_answer_runs_the_shadow_as_before():
    """Both reads fail open: a DB that cannot answer is not evidence that
    the family is quiet."""
    class Broken(_FakeDB):
        def get_user_tokens(self, user_id):
            raise RuntimeError('db locked')
    user = {'id': 'u1', 'email': 'x@example.com', 'is_active': 1}
    assert e.shadow_skip_reason(Broken(), user) == ''
    assert e.shadow_skip_reason(_FakeDB(), user) == ''


def test_the_tick_skips_a_tokenless_family_without_claiming_the_day(
        monkeypatch, tmp_path, capsys):
    """No claim is taken, so if she reconnects later in the window the
    next tick still gets her shadow; and the skip is logged once, not
    once per five-minute tick."""
    monkeypatch.setenv('LETTER_LEDGER_SHADOW_ACCOUNTS', 'alixgrosbard@gmail.com')
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    e._quiet_skip_logged.clear()
    spawned = []
    monkeypatch.setattr(e, 'spawn_shadow_day', _spawn_stub(spawned))

    first = e.daily_tick(_TokenlessDB(), now_utc=datetime(2026, 9, 15, 2, 30))
    second = e.daily_tick(_TokenlessDB(), now_utc=datetime(2026, 9, 15, 2, 35))

    assert spawned == []
    assert first['ran'] == [] and second['ran'] == []
    assert first['quiet'] == [('alixgrosbard@gmail.com', 'no Gmail tokens')]
    assert second['quiet'] == [('alixgrosbard@gmail.com', 'no Gmail tokens')]
    assert e.claim_day('alixgrosbard@gmail.com', '2026-09-15')  # never claimed
    out = capsys.readouterr().out
    assert out.count('shadow skipped for alixgrosbard@gmail.com') == 1


def test_a_family_that_reconnects_mid_window_still_gets_her_shadow(
        monkeypatch, tmp_path):
    monkeypatch.setenv('LETTER_LEDGER_SHADOW_ACCOUNTS', 'alixgrosbard@gmail.com')
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    e._quiet_skip_logged.clear()
    spawned = []
    monkeypatch.setattr(e, 'spawn_shadow_day', _spawn_stub(spawned))

    e.daily_tick(_TokenlessDB(), now_utc=datetime(2026, 9, 15, 2, 30))
    assert spawned == []
    out = e.daily_tick(_ReadableDB(), now_utc=datetime(2026, 9, 15, 3, 30))
    assert out['ran'] == ['alixgrosbard@gmail.com']
    assert spawned == [('alixgrosbard@gmail.com', '2026-09-15')]


def test_a_readable_family_ticks_exactly_as_before(monkeypatch, tmp_path):
    monkeypatch.setenv('LETTER_LEDGER_SHADOW_ACCOUNTS',
                       'alixgrosbard@gmail.com')
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    spawned = []
    monkeypatch.setattr(e, 'spawn_shadow_day', _spawn_stub(spawned))
    out = e.daily_tick(_ReadableDB(), now_utc=datetime(2026, 9, 15, 2, 30))
    assert out['ran'] == ['alixgrosbard@gmail.com'] and out['quiet'] == []


@pytest.mark.parametrize('error', [
    'No OAuth tokens found for user u1',
    'Token expired or revoked. Please re-authenticate.',
    'invalid_grant: Token has been expired or revoked.',
    'The credentials do not contain the necessary fields need to refresh',
])
def test_a_reauth_class_failure_keeps_the_day_claim(error):
    assert e.shadow_failure_keeps_claim(error)


@pytest.mark.parametrize('error', [
    '', None, 'HttpError 503 backend error', 'timed out reading Gmail',
    'RuntimeError: db locked',
])
def test_a_transient_failure_still_hands_the_day_back(error):
    assert not e.shadow_failure_keeps_claim(error)


def test_a_run_that_fails_on_missing_tokens_does_not_hand_the_day_back(
        monkeypatch, tmp_path):
    """The old release-on-failure made the next 5-minute tick claim, fail
    and release again all night. Nothing about the next tick fixes a
    missing token, so the claim stays until tomorrow."""
    import database
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    import app_state
    _real_db = database.Database()
    # app_state still needs the real (temp) database.
    monkeypatch.setattr(app_state, '_db', lambda: _real_db)
    monkeypatch.setattr(database, 'Database', lambda: object())
    monkeypatch.setattr(
        e, 'run_shadow_day',
        lambda *a, **kw: {'ok': False,
                          'error': 'No OAuth tokens found for user u1'})

    thread = e.spawn_shadow_day('u1', 'nora@example.com', day=DAY)
    assert thread is not None
    thread.join(2)

    assert not e.claim_day('nora@example.com', DAY)


def test_a_run_that_fails_on_a_gmail_hiccup_still_hands_the_day_back(
        monkeypatch, tmp_path):
    import database
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    import app_state
    _real_db = database.Database()
    # app_state still needs the real (temp) database.
    monkeypatch.setattr(app_state, '_db', lambda: _real_db)
    monkeypatch.setattr(database, 'Database', lambda: object())
    monkeypatch.setattr(
        e, 'run_shadow_day',
        lambda *a, **kw: {'ok': False, 'error': 'HttpError 503 backend'})

    thread = e.spawn_shadow_day('u1', 'alixgrosbard@gmail.com', day=DAY)
    assert thread is not None
    thread.join(2)

    assert e.claim_day('alixgrosbard@gmail.com', DAY)


# ---------------------------------------------------------------------------
# The same guarantee, end to end, through the REAL 2.0 renderer
# ---------------------------------------------------------------------------
#
# Everything above proves the ENGINE does not fold. That is not the whole
# promise: the ledger's rows still go through digest_sender's own
# duplicate-folding on the way to a letter, so a row this module carried
# faithfully could still be deleted one layer down. These two run the real
# renderer and count what a parent would actually see.

def _rendered(temp_db, rows):
    import oneshot_digest as od
    uid = temp_db.create_user('alixgrosbard@gmail.com', 'Alix')
    for kid in sorted({r['child'] for r in rows if r.get('child')}):
        temp_db.add_child(uid, kid)
    state = e.blank_state('alixgrosbard@gmail.com')
    for i, row in enumerate(rows, 1):
        state['rows'][f'r{i}'] = e.new_row(f'r{i}', row, '2026-09-01')
    html, _text, _subject = od.render_oneshot_html(
        temp_db, uid, e.to_parsed(state))
    return e.rows_from_shipped(html)


def test_bettys_three_health_forms_survive_the_real_renderer(temp_db):
    rows = [{'kind': 'action',
             'title': 'Submit health enrollment to Breck School',
             'child': kid, 'date': '2026-09-10'}
            for kid in ('Anne', 'John', 'Mary')]
    out = _rendered(temp_db, rows)
    assert len(out) == 3
    assert sorted(r['child'] for r in out) == ['Anne', 'John', 'Mary']


def test_alixs_four_pre_k_days_survive_the_real_renderer(temp_db):
    rows = [{'kind': 'event', 'title': 'Pre-K Whole Group', 'child': 'Lucie',
             'date': d}
            for d in ('2026-09-14', '2026-09-16', '2026-09-17', '2026-09-18')]
    assert len(_rendered(temp_db, rows)) == 4


def test_a_day_whose_letter_would_not_draw_says_so(tmp_path):
    """The exit criterion is three clean mornings. A day where the ledger
    advanced but the render blew up is not one of them, and must not read
    like one."""
    def boom(parsed):
        raise RuntimeError('renderer exploded')

    out = e.run_shadow_day(
        None, 'u1', 'alixgrosbard@gmail.com', day=DAY,
        emails=[mail('Picnic on the 8th.', gmail_id='g1')],
        full_brief=lambda: {'events': [{'title': 'Picnic', 'child': 'Lucie',
                                        'date': '2026-09-08',
                                        'gmail_id': 'g1'}],
                            'action_items': []},
        render=boom, shipped_html='', path=str(tmp_path / 's.json'))
    assert out['rendered'] is False
    assert 'renderer exploded' in out['render_error']
    state = e.load_state('x', path=str(tmp_path / 's.json'))
    assert state['history'][-1]['rendered'] is False


def test_the_subject_names_a_row_the_letter_actually_shows(temp_db, monkeypatch):
    """Spec invariant: nothing in the subject or the preheader that is not
    a rendered row. The preheader defect it was written for -- the model's
    leftover summary, composed before hides and folds -- cannot happen
    here, because the ledger renders with an empty summary and the
    preheader falls back to a greeting."""
    # Pinned off: on a Sunday (family clock) the Sunday subject
    # "The week ahead" replaces the one being tested.
    monkeypatch.setenv("SUNDAY_PLANNING", "0")
    import oneshot_digest as od
    from letter_grader import check_subject_matches_body, parse_letter
    uid = temp_db.create_user('alixgrosbard@gmail.com', 'Alix')
    temp_db.add_child(uid, 'Lucie')
    state = e.blank_state('alixgrosbard@gmail.com')
    rows = [{'kind': 'event', 'title': 'Welcome Picnic', 'child': 'Lucie',
             'date': '2026-09-08'},
            {'kind': 'action', 'title': 'Return the media release',
             'child': 'Lucie', 'date': '2026-09-09'}]
    for i, r in enumerate(rows, 1):
        state['rows'][f'r{i}'] = e.new_row(f'r{i}', r, '2026-09-01')
    parsed = e.to_parsed(state)
    assert parsed['summary'] == ''
    html, _text, subject = od.render_oneshot_html(temp_db, uid, parsed)
    shown = parse_letter(html)
    assert len(shown['rows']) == 2
    assert check_subject_matches_body(subject, shown) == []


# ---------------------------------------------------------------------------
# The admin surface a human actually reads
# ---------------------------------------------------------------------------

KEY = 'k' * 40


@pytest.fixture
def admin(client, monkeypatch, tmp_path):
    monkeypatch.setenv('ADMIN_KEY', KEY)
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path / 'll'))
    return client


def test_the_page_reads_with_no_ledger_yet(admin):
    r = admin.get(f'/admin/letter-ledger?key={KEY}')
    assert r.status_code == 200
    assert b'Nothing yet' in r.data
    # The scope is never empty, so the account still gets a line -- it
    # just says the list has not started.
    assert (b'0 open rows (0 due in the next 60 days), 0 emails read, '
            b'last days: none') in r.data


def test_the_page_shows_where_the_list_stands_and_flags_a_bad_morning(admin):
    state = e.blank_state('alixgrosbard@gmail.com')
    state['rows']['r1'] = e.new_row(
        'r1', {'kind': 'event', 'title': 'Picnic', 'child': 'Lucie'},
        '2026-09-01')
    state['history'] = [
        {'day': '2026-09-01', 'mode': 'seed', 'applied': 3, 'skipped': 0,
         'rendered': True},
        {'day': '2026-09-02', 'mode': 'ops', 'applied': 1, 'skipped': 2,
         'rendered': False},
    ]
    e.save_state(state, 'alixgrosbard@gmail.com')
    e.save_artifact('alixgrosbard@gmail.com', 'html', '<p>letter</p>',
                    '2026-09-02')

    body = admin.get(f'/admin/letter-ledger?key={KEY}').data.decode()
    assert '1 open rows' in body
    assert '2026-09-01 (seed, +3/-0)' in body
    assert 'LETTER DID NOT DRAW' in body           # the bad morning is named

    import re
    m = re.search(r'file=([0-9-]+_[0-9]+_[a-z]+\.html)', body)
    assert m
    view = admin.get(f'/admin/letter-ledger/view?key={KEY}&file={m.group(1)}')
    assert view.status_code == 200
    assert b'<p>letter</p>' in view.data


def test_the_admin_surface_is_closed_without_the_key(admin):
    assert admin.get('/admin/letter-ledger?key=wrong').status_code == 404
    assert admin.get('/admin/letter-ledger/view?key=wrong').status_code == 404
    assert admin.get('/admin/letter-ledger/run?key=wrong').status_code == 404


def test_the_viewer_refuses_a_path_that_walks_out_of_its_folder(admin):
    r = admin.get(f'/admin/letter-ledger/view?key={KEY}&file=../../etc/passwd')
    assert r.status_code == 404


def test_a_run_is_dry_unless_asked_and_refuses_anyone_out_of_scope(
        admin, monkeypatch):
    monkeypatch.setenv('LETTER_LEDGER_SHADOW_ENABLED', '1')
    from database import Database
    Database().create_user('alixgrosbard@gmail.com', 'Alix')

    dry = admin.get(
        f'/admin/letter-ledger/run?key={KEY}&user=alixgrosbard@gmail.com')
    assert dry.get_json()['dry_run'] is True
    assert dry.get_json()['sends_email'] is False
    assert dry.get_json()['writes_customer_tables'] is False

    out = admin.get(f'/admin/letter-ledger/run?key={KEY}&user=betty@gmail.com')
    assert out.status_code == 400
    assert 'scope' in out.get_json()


def test_a_run_refuses_while_the_flag_is_off(admin, monkeypatch):
    monkeypatch.delenv('LETTER_LEDGER_SHADOW_ENABLED', raising=False)
    r = admin.get(f'/admin/letter-ledger/run?key={KEY}'
                  f'&user=alixgrosbard@gmail.com&execute=1')
    assert r.status_code == 400
    assert 'off' in r.get_json()['error']


def test_one_stored_row_rendered_twice_is_reported_not_swallowed(monkeypatch):
    """Seen in Alix's real 27 August letter: one stored id rendered under
    two different titles. Keeping the first is fine for a report; being
    quiet about it is not."""
    monkeypatch.setattr(e, 'rows_from_shipped', lambda h: _shipped(
        [('First day of school', 'Lucie', 'id-1'),
         ('Pre-K Transition, Whole Group', 'Lucie', 'id-1')]))
    d = e.compare_shipped_pair('A', 'B')
    assert d['identified_a'] == 1
    assert d['rendered_twice'][0]['id'] == 'id-1'
    assert d['rendered_twice'][0]['titles'] == [
        'First day of school', 'Pre-K Transition, Whole Group']


# ---------------------------------------------------------------------------
# Two findings from Cursor's Bugbot on PR #210
# ---------------------------------------------------------------------------

def test_a_quote_from_anywhere_the_model_could_read_verifies():
    """The prompt showed 3000 characters and verification searched 1400,
    so a model quoting a real sentence from the second half of a long
    school mail had its op refused for "quote not found" -- the engine
    punishing the model for reading what it was given. One constant now
    feeds both, and this pins them together."""
    tail = 'The picnic has moved to September 25'
    em = mail('A' * 2000 + f' {tail}. ' + 'B' * 500, subject='Update')
    prompt = e.build_ops_prompt([], [], [em], DAY)
    assert tail.lower() in prompt.lower()          # the model can read it
    assert e.quote_verifies(tail, e.evidence_of(em))   # and gets credit
    assert e.email_is_about_row({'title': 'Welcome Picnic moved'}, em)


def test_what_the_model_is_shown_is_exactly_what_code_will_check():
    """Not just 'big enough today' -- the same constant, so they cannot
    drift apart again."""
    body = ''.join(f'line{i} ' for i in range(2000))
    em = mail(body)
    shown = e.build_ops_prompt([], [], [em], DAY).split('Body:\n', 1)[1]
    shown = shown.split('\n\nAnswer with JSON', 1)[0].strip()
    checkable = e.evidence_of(em)
    assert e._norm_quote(shown) in checkable


def test_the_admin_button_cannot_spend_a_second_model_call(monkeypatch,
                                                           tmp_path):
    """A second click, or a click while the quiet-window tick was
    running, bought two Gmail fetches, two model calls, and a family
    ledger decided by whichever thread finished last."""
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    started = []

    import threading

    class _NoopThread:
        def __init__(self, *a, **kw):
            started.append(kw.get('name'))

        def start(self):
            pass

    monkeypatch.setattr(threading, 'Thread', _NoopThread)
    first = e.spawn_shadow_day('u1', 'alixgrosbard@gmail.com', day=DAY)
    second = e.spawn_shadow_day('u1', 'alixgrosbard@gmail.com', day=DAY)
    forced = e.spawn_shadow_day('u1', 'alixgrosbard@gmail.com', day=DAY,
                                force=True)

    assert first is not None
    assert second is None                 # the button is not exempt
    assert forced is not None             # the founder can still insist
    assert len(started) == 2


def test_the_admin_route_says_why_it_refused(admin, monkeypatch, tmp_path):
    monkeypatch.setenv('LETTER_LEDGER_SHADOW_ENABLED', '1')
    from database import Database
    Database().create_user('alixgrosbard@gmail.com', 'Alix')
    monkeypatch.setattr(e, 'spawn_shadow_day', lambda *a, **kw: None)
    r = admin.get(f'/admin/letter-ledger/run?key={KEY}'
                  f'&user=alixgrosbard@gmail.com&execute=1')
    body = r.get_json()
    assert body['started'] is False
    assert 'already been run' in body['reason']
    assert 'force=1' in body['rerun_anyway']


def test_a_failed_forced_retry_does_not_hand_back_someone_elses_claim(
        monkeypatch, tmp_path):
    """Bugbot's finding on the fix for its own earlier finding: `force`
    skipped the claim but the cleanup released one anyway, so a forced
    retry that died early freed the day and the next unforced click
    started a second Gmail fetch and model call."""
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path))
    monkeypatch.setattr(e, 'run_shadow_day',
                        lambda *a, **kw: {'ok': False, 'error': 'boom'})

    import threading

    class _Now:
        def __init__(self, target=None, **kw):
            self._target = target

        def start(self):
            self._target()

    monkeypatch.setattr(threading, 'Thread', _Now)

    assert e.spawn_shadow_day('u1', 'alixgrosbard@gmail.com', day=DAY)
    # the ordinary run died early, so it gives its own day back
    assert e.claim_day('alixgrosbard@gmail.com', DAY)

    # a forced retry also dies early -- and must not free the day it
    # never claimed
    assert e.spawn_shadow_day('u1', 'alixgrosbard@gmail.com', day=DAY,
                              force=True)
    assert not e.claim_day('alixgrosbard@gmail.com', DAY)


KIDS = [
    {'name': 'Jack', 'grade': 1, 'school': 'ECFS'},
    {'name': 'Lucie', 'grade': -1, 'school': 'ECFS'},
]


def test_ops_prompt_says_leave_the_kid_blank_when_unsure():
    prompt = e.build_ops_prompt(KIDS, [], [], DAY)
    assert 'Never write Family as "I don\'t know."' in prompt
    assert 'already names the school' in prompt


def test_add_without_proof_blanks_the_kid():
    state = seeded([])
    ops = [{'op': 'add', 'kind': 'event', 'title': 'ECFS Picture Day',
            'child': 'Jack', 'email': 1, 'quote': 'Picture day is Friday'}]
    state, log = e.apply_ops(
        state, ops, [mail('Picture day is Friday. Wear uniforms.')], DAY,
        children=KIDS)
    assert log[0]['verdict'] == 'applied'
    assert e.open_entries(state)[0]['child'] == ''


def test_add_keeps_a_kid_the_quote_names():
    state = seeded([])
    ops = [{'op': 'add', 'kind': 'event', 'title': 'Soccer',
            'child': 'Jack', 'email': 1,
            'quote': 'Jack has practice Thursday'}]
    state, log = e.apply_ops(
        state, ops, [mail('Jack has practice Thursday at 4.')], DAY,
        children=KIDS)
    assert e.open_entries(state)[0]['child'] == 'Jack'


def test_repair_child_without_proof_is_refused():
    state = seeded([{
        'kind': 'event', 'title': 'Picture Day', 'child': '',
        '_evidence': e._norm_quote('Picture day is Friday. Wear uniforms.'),
    }])
    ops = [{'op': 'repair', 'id': 'r1', 'field': 'child',
            'value': 'Jack', 'quote': 'Picture day is Friday'}]
    state, log = e.apply_ops(state, ops, [], DAY, children=KIDS)
    assert e.open_entries(state)[0]['child'] == ''
    assert log[0]['verdict'] == 'skipped'
    assert log[0]['reason'] == 'kid not proved'


def test_repair_child_from_unique_grade_is_allowed():
    state = seeded([{
        'kind': 'event', 'title': 'Orientation', 'child': '',
        '_evidence': e._norm_quote('Dear Pre-K families, orientation is Tuesday.'),
    }])
    ops = [{'op': 'repair', 'id': 'r1', 'field': 'child',
            'value': 'Lucie', 'quote': 'Dear Pre-K families'}]
    state, log = e.apply_ops(state, ops, [], DAY, children=KIDS)
    assert log[0]['verdict'] == 'applied'
    assert e.open_entries(state)[0]['child'] == 'Lucie'


def test_add_family_from_families_are_reminded_blanks_the_kid():
    state = seeded([])
    ops = [{'op': 'add', 'kind': 'event', 'title': 'Picture Day',
            'child': 'Family', 'email': 1,
            'quote': 'Families are reminded to wear uniforms'}]
    state, log = e.apply_ops(
        state, ops,
        [mail('Families are reminded to wear uniforms on Friday.')], DAY,
        children=KIDS)
    assert log[0]['verdict'] == 'applied'
    kid = (e.open_entries(state)[0].get('child') or '').strip()
    assert kid.lower() in ('', 'unknown')


def test_seed_blanks_a_catch_all_family_tag():
    state = e.blank_state('alixgrosbard@gmail.com')
    parsed = {'events': [{'title': 'ECFS Picture Day', 'child': 'Family',
                          'date': '2026-09-18', 'gmail_id': 'g1'}],
              'action_items': []}
    state, ids = e.seed_from_parsed(
        state, parsed,
        [mail('Picture day is Friday. Wear uniforms.', gmail_id='g1')],
        DAY, children=KIDS)
    assert ids
    kid = (state['rows']['r1'].get('child') or '').strip()
    assert kid.lower() in ('', 'unknown')


def test_seed_keeps_a_kid_the_title_names():
    state = e.blank_state('alixgrosbard@gmail.com')
    parsed = {'events': [{'title': "Jack's baseball game", 'child': 'Jack',
                          'date': '2026-09-02', 'gmail_id': 'g1'}],
              'action_items': []}
    state, _ids = e.seed_from_parsed(
        state, parsed, [mail('Jack has a game Thursday.', gmail_id='g1')],
        DAY, children=KIDS)
    assert state['rows']['r1']['child'] == 'Jack'


def test_seed_unique_grade_family_becomes_lucie():
    state = e.blank_state('alixgrosbard@gmail.com')
    parsed = {'events': [{'title': 'ECFS: Pre-K Orientation',
                          'child': 'Family', 'date': '2026-09-09',
                          'gmail_id': 'g1'}],
              'action_items': []}
    state, _ids = e.seed_from_parsed(
        state, parsed, [mail('Dear Pre-K families, orientation is Tuesday.',
                             gmail_id='g1')],
        DAY, children=KIDS)
    assert state['rows']['r1']['child'] == 'Lucie'


def test_scrub_blanks_old_family_dumps_and_keeps_a_real_family_night():
    state = seeded([
        {'kind': 'event', 'title': 'ECFS Picture Day', 'child': 'Family',
         '_evidence': e._norm_quote('Picture day is Friday. Wear uniforms.')},
        {'kind': 'event', 'title': 'ECFS Family picnic', 'child': 'Family',
         '_evidence': e._norm_quote('Join us for the family picnic.')},
    ])
    n = e.scrub_unsure_kids(state, KIDS)
    assert n == 1
    by_title = {r['title']: r['child'] for r in e.open_entries(state)}
    picture = (by_title['ECFS Picture Day'] or '').strip()
    assert picture.lower() in ('', 'unknown')
    assert by_title['ECFS Family picnic'] == 'Family'


def test_scrub_skips_when_the_roster_is_missing():
    state = seeded([
        {'kind': 'event', 'title': "Jack's baseball game", 'child': 'Jack',
         '_evidence': e._norm_quote('Jack has a game Thursday.')},
    ])
    assert e.scrub_unsure_kids(state, None) == 0
    assert e.scrub_unsure_kids(state, []) == 0
    assert e.open_entries(state)[0]['child'] == 'Jack'


def test_children_read_failure_does_not_look_like_an_empty_roster():
    class Boom:
        def get_user_children(self, user_id):
            raise RuntimeError('db down')

    assert e._children(Boom(), 'u1') is None


def test_parent_can_dismiss_and_restore_an_undated_ledger_row():
    state = e.blank_state('parent@example.com')
    state['rows']['r1'] = e.new_row(
        'r1', {'kind': 'action', 'task': 'Return the medical form'}, DAY)

    assert e.parent_dismiss(state, 'r1', day=DAY) is True
    assert e.to_parsed(state)['_letter_ledger_due_ids'] == []
    assert state['rows']['r1']['dismissed_by'] == 'parent'

    assert e.parent_undismiss(state, 'r1', day='2026-09-02') is True
    assert e.to_parsed(state)['_letter_ledger_due_ids'] == ['r1']
    assert state['rows']['r1']['status'] == 'open'


def test_code_floor_hidden_row_stays_hidden_until_parent_undo(monkeypatch):
    state = seeded([{
        'kind': 'action',
        'title': 'Nordy Club member RSVP for A Month of Beauty',
        'date': '',
    }])
    monkeypatch.setenv('ONESHOT_JUNK_NEEDLES_FLOOR', '1')

    state, log = e.apply_render_floors(state, DAY, children=[])

    row = state['rows']['r1']
    assert row['status'] == 'floor_hidden'
    assert row['floor_name'] == 'junk_needles_floor'
    assert log == [{
        'op': 'floor_hide', 'id': 'r1',
        'floor': 'junk_needles_floor',
        'reason': 'frozen junk needle: nordy club',
    }]
    assert e.open_entries(state) == []
    assert e.repairable_rows(e.open_entries(state)) == []
    assert e.to_parsed(state)['action_items'] == []

    next_day, second_log = e.apply_render_floors(
        state, '2026-09-04', children=[])
    assert second_log == []
    assert next_day['rows']['r1']['status'] == 'floor_hidden'

    assert e.parent_undismiss(next_day, 'r1', day='2026-09-04') is True
    assert next_day['rows']['r1']['status'] == 'open'
    assert next_day['rows']['r1']['floor_name'] == ''
    assert e.to_parsed(next_day)['action_items'][0]['task'].startswith(
        'Nordy Club')


def test_diff_samples_high_rows_carried_unchanged_for_three_days(monkeypatch):
    state = e.blank_state('parent@example.com')
    old = e.new_row(
        'r1', {'kind': 'event', 'title': 'Field Day',
               'date': '2026-09-20'}, '2026-09-01',
        evidence='Field Day is September 20 on the school field.',
        confidence=e.HIGH)
    recent = e.new_row(
        'r2', {'kind': 'event', 'title': 'Picture Day',
               'date': '2026-09-21'}, '2026-09-04',
        evidence='Picture Day is September 21.', confidence=e.HIGH)
    low = e.new_row(
        'r3', {'kind': 'event', 'title': 'Maybe a picnic',
               'date': '2026-09-22'}, '2026-09-01',
        evidence='Maybe a picnic.', confidence=e.LOW)
    state['rows'] = {row['id']: row for row in (old, recent, low)}
    monkeypatch.setattr(e, 'rows_from_shipped', lambda _html: [])

    report = e.compare_to_shipped(state, '<html/>', day='2026-09-05')

    assert report['carried_rows_sample'] == [{
        'id': 'r1', 'title': 'Field Day', 'child': '',
        'date': '2026-09-20', 'carried_days': 4,
        'evidence_excerpt': 'Field Day is September 20 on the school field.',
    }]


def test_run_report_counts_high_low_and_promotions(tmp_path, monkeypatch):
    path = str(tmp_path / 'confidence.json')
    state = e.blank_state('alixgrosbard@gmail.com')
    state['initialized_at'] = '2026-09-01'
    state['rows']['r1'] = e.new_row(
        'r1', {'kind': 'event', 'title': 'Field Day', 'date': ''},
        '2026-09-01', evidence='Field Day is September 18.',
        confidence=e.LOW)
    state['rows']['r2'] = e.new_row(
        'r2', {'kind': 'event', 'title': 'Picture Day',
               'date': '2026-09-20'}, '2026-09-01',
        evidence='Picture Day is September 20.', confidence=e.HIGH)
    e.save_state(state, 'alixgrosbard@gmail.com', path=path)
    monkeypatch.setattr(e, 'request_ops', lambda *_a, **_kw: ([{
        'op': 'repair', 'id': 'r1', 'field': 'date',
        'value': '2026-09-18', 'quote': 'Field Day is September 18',
    }], {'model': 'test'}))

    report = e.run_shadow_day(
        None, 'u1', 'alixgrosbard@gmail.com', day='2026-09-05',
        emails=[], render=lambda _parsed: ('<html/>', '', 'subject'),
        shipped_html='', path=path)

    assert (report['high'], report['low'], report['low_promoted']) == (2, 0, 1)
