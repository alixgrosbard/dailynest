"""The letter facts check runs on every change (see letter_facts_eval.py).

Invented school emails with known right answers go through the real
one-brain build and the real renderer, with the writer's typical mistake
already made. Today's code fails most of them; that score is the starting
line in ``tests/fixtures/letter_facts/baseline.json``. A change may only
lower it: more failures in any mistake type fails the build, with the
newly failing cases named. Lowering it is done in a reviewed change with
``python letter_facts_eval.py baseline``.

Cases marked ``needs_model`` (the recall floor from issue #649) need a real
writer. They run only with ``LETTER_FACTS_LIVE_WRITER=1`` and are skipped
otherwise; the baseline records them as skipped, never as passing. With
the switch on (the nightly and release-candidate run in
``letter-facts-live.yml``) a skipped case is a failure, and the result
names the writer vendor and model that ran.

Three rules Astra named on Oct 19, each pinned below: a case that passed
before must still pass (a swap inside one type's count is a failure, not
an expected failure); the display check reads the rendered row only and
never borrows a time, place or last day from the draft; and the stored
record has its own check (``expect_stored``).
"""
import json
import os

import pytest

import letter_facts_eval as lfe


@pytest.fixture(scope='module')
def results():
    return lfe.run_all()


def test_every_case_has_a_type_and_at_least_one_expectation():
    for case in lfe.load_cases():
        assert case['type'] in lfe.TYPES, case['id']
        assert case.get('expect'), f"{case['id']} checks nothing"
        assert case.get('emails'), f"{case['id']} has no emails"
        if case.get('path') == 'fact_copy':
            assert (case.get('fact_writer') or {}).get('rows'), (
                f"{case['id']} has no fact-copy writer rows")
            assert not case.get('expect_stored'), (
                f"{case['id']}: the fact-copy path is shadow only and stores nothing")
        elif not case.get('needs_model'):
            assert case.get('writer') is not None, f"{case['id']} has no writer rows"


def test_no_case_names_a_real_family():
    """Every sender and address in the fixture is invented (.example)."""
    raw = open(lfe.CASES_PATH, encoding='utf-8').read()
    for case in lfe.load_cases():
        for em in case['emails']:
            assert em['sender'].rstrip('>').endswith('.example'), em['sender']
    assert '@gmail.com' not in raw
    assert 'dailynest.io/email/' not in raw


def test_a_baseline_is_recorded():
    base = lfe.load_baseline()
    assert base.get('types'), (
        'no baseline; run `python letter_facts_eval.py baseline` and commit it')
    for t in lfe.TYPES:
        assert t in base['types'], f'baseline has no entry for {t}'


@pytest.mark.parametrize('mistake_type', lfe.TYPES)
def test_no_mistake_type_gets_worse_than_the_baseline(results, mistake_type):
    base = lfe.load_baseline().get('types') or {}
    allowed = int((base.get(mistake_type) or {}).get('failing', 0))
    now = lfe.counts(results)[mistake_type]
    detail = []
    for r in results:
        if r['type'] == mistake_type and r['status'] == 'fail':
            detail.append(f"  {r['id']}")
            detail.extend(f'    - {f}' for f in r['failures'])
    assert now['failing'] <= allowed, (
        f"{mistake_type}: {now['failing']} failing, the baseline allows {allowed}.\n"
        + '\n'.join(detail)
        + '\nIf this change is right, lower the baseline in a reviewed change: '
          'python letter_facts_eval.py baseline')


def test_a_case_that_passed_before_still_passes(results):
    """A case that passed on the baseline must still pass. The per-type
    count alone let one case start failing while another started passing
    in the same type with CI green (Astra, Oct 19: a newly failing case is
    never an expected failure). This fails the build and names the case."""
    base = lfe.load_baseline().get('types') or {}
    was_failing = set()
    for t in lfe.TYPES:
        was_failing.update((base.get(t) or {}).get('failing_ids') or [])
    newly = [r for r in results
             if r['status'] == 'fail' and r['id'] not in was_failing]
    detail = []
    for r in newly:
        detail.append(f"  {r['id']} ({r['type']})")
        detail.extend(f'    - {f}' for f in r['failures'])
    assert not newly, ('cases that passed on the baseline and fail now:\n'
                       + '\n'.join(detail))


def test_newly_failing_case_fails_even_when_the_type_count_holds():
    """The exact swap Astra reproduced: one case fixed, another broken,
    same type, same count. The gate must go red."""
    base = {'types': {'wrong_date': {'failing': 1, 'of': 2, 'skipped': 0,
                                     'failing_ids': ['old']}}}
    results = [
        {'id': 'old', 'type': 'wrong_date', 'status': 'pass', 'failures': [], 'rows': []},
        {'id': 'new', 'type': 'wrong_date', 'status': 'fail', 'failures': ['x'], 'rows': []},
    ]
    assert lfe.compare_to_baseline(results, base) == []  # count held
    was = set(base['types']['wrong_date']['failing_ids'])
    newly = [r['id'] for r in results if r['status'] == 'fail' and r['id'] not in was]
    assert newly == ['new']


def test_skipped_cases_are_recorded_as_skipped_not_passing(results):
    base = lfe.load_baseline().get('types') or {}
    if lfe.live_writer_enabled():
        pytest.skip('live writer on; recall cases run for real')
    for r in results:
        if r['status'] == 'skipped':
            assert r['id'] not in ((base.get(r['type']) or {}).get('failing_ids') or [])
            assert int((base.get(r['type']) or {}).get('skipped', 0)) >= 1


def test_a_live_run_never_skips_its_real_writer_case(results):
    """The nightly / release-candidate run: with the switch on, every
    needs_model case must have run against a named writer. A run that
    skipped them (no key) must be red, not green."""
    gaps = lfe.live_run_gaps(results)
    assert not gaps, '\n'.join(gaps)


def test_live_run_gaps_name_a_skip_and_a_missing_writer(monkeypatch):
    monkeypatch.setenv('LETTER_FACTS_LIVE_WRITER', '1')
    skipped = [{'id': 'r', 'type': 'recall', 'status': 'skipped', 'failures': [],
                'rows': [], 'writer': {'vendor': 'none', 'model': ''}}]
    gaps = lfe.live_run_gaps(skipped)
    assert any('still skipped' in g for g in gaps)
    assert any('no case ran against the real writer' in g for g in gaps)
    unnamed = [{'id': 'r', 'type': 'recall', 'status': 'pass', 'failures': [],
                'rows': [], 'writer': {'vendor': 'xai', 'model': ''}}]
    assert any('model is not recorded' in g for g in lfe.live_run_gaps(unnamed))
    named = [{'id': 'r', 'type': 'recall', 'status': 'pass', 'failures': [],
              'rows': [], 'writer': {'vendor': 'xai', 'model': 'grok-4.6'}}]
    assert lfe.live_run_gaps(named) == []
    monkeypatch.delenv('LETTER_FACTS_LIVE_WRITER')
    assert lfe.live_run_gaps(skipped) == []


def test_the_live_switch_keeps_the_writer_key_and_the_canned_run_drops_it(monkeypatch):
    from contextlib import ExitStack
    monkeypatch.setenv('XAI_API_KEY', 'test-key')
    with ExitStack() as stack:
        lfe._apply_env(stack, {}, live=False)
        assert 'XAI_API_KEY' not in os.environ
    with ExitStack() as stack:
        lfe._apply_env(stack, {}, live=True)
        assert os.environ.get('XAI_API_KEY') == 'test-key'
        # Every OTHER model call stays off on a live run.
        assert os.environ.get('CHECK_VENDOR') == 'off'
        assert os.environ.get('DATE_SECOND_READ') == '0'


def test_the_display_check_reads_only_what_the_row_printed():
    """Astra's reproduction: a draft row with a time, a place and a last
    day; a rendered row showing none of them. The old view credited all
    three from the draft. Now the displayed facts are empty, the draft
    values are reported beside them for the reader, and provenance still
    comes from the draft."""
    parsed = {'events': [{'title': 'Third grade play', 'time': '6:30 PM',
                          'location': 'Harmon Hall', 'end_date': '2026-10-23',
                          'source_mailbox_user_id': 'u1'}],
              'action_items': []}
    rendered = {'kind': 'event', 'title': 'Third grade play', 'date': '2026-10-22',
                'end_date': '', 'time': '', 'description': 'Doors open at 6:00.',
                'kids': ['Maya']}
    v = lfe._row_view(rendered, parsed)
    assert v['time'] == ''
    assert v['location'] == ''
    assert v['end_date'] == ''
    assert v['draft_location'] == 'Harmon Hall'
    assert v['source_mailbox'] == 'u1'
    fails = lfe._check_rows(
        [{'find': {'title_has': 'play'}, 'time_has': '6:30',
          'location_has': 'Harmon Hall', 'end_date': '2026-10-23'}],
        [v], '')
    assert len(fails) == 3, fails
    # The same row with the place actually printed in the detail line.
    shown = dict(rendered, description='Harmon Hall · Doors open at 6:00.',
                 time='6:30 PM', end_date='2026-10-23')
    v2 = lfe._row_view(shown, parsed)
    assert v2['location'] == 'Harmon Hall'
    assert lfe._check_rows(
        [{'find': {'title_has': 'play'}, 'time_has': '6:30',
          'location_has': 'Harmon Hall', 'end_date': '2026-10-23'}],
        [v2], '') == []


def test_the_stored_record_has_its_own_check(tmp_path):
    """``expect_stored`` grades what the build wrote to the tables, apart
    from what printed, so a hidden-but-stored row and a printed-but-not-
    stored fact are each visible."""
    from database import Database
    db = Database(str(tmp_path / 'f.db'))
    uid = db.create_user('stored@example.com', 'g-stored', display_name='S')
    eid = db.add_pending_event(
        event_id='ev-1', title='Science fair', start_time='2026-10-30 09:00',
        end_time='2026-10-31', description='Bring the poster.',
        child_name='Maya', user_id=uid)
    db.add_action_item(item_id='ac-1', task='Sign the field trip form',
                       user_id=uid, deadline='2026-10-28', child_name='Maya')
    assert db.mark_event_hidden(uid, eid, 'parent_life')
    stored = lfe._stored_rows(db, uid)
    assert sorted(r['kind'] for r in stored) == ['action', 'event']
    ev = next(r for r in stored if r['kind'] == 'event')
    assert ev['hidden'] and ev['hidden_reason'] == 'parent_life'
    assert ev['date'] == '2026-10-30' and ev['end_date'] == '2026-10-31'
    assert ev['time'] == '09:00'
    fails = lfe._check_rows(
        [{'label': 'fair', 'find': {'kind': 'event', 'title_has': 'Science'},
          'date': '2026-10-30', 'end_date': '2026-10-31', 'time_has': '09:00',
          'hidden': True},
         {'label': 'form', 'find': {'kind': 'action', 'title_has': 'form'},
          'date': '2026-10-28', 'hidden': False}],
        stored, 'stored: ')
    assert fails == [], fails
    fails = lfe._check_rows(
        [{'label': 'fair', 'find': {'kind': 'event', 'title_has': 'Science'},
          'hidden': False}], stored, 'stored: ')
    assert fails and fails[0].startswith('stored: fair: hidden is True')


def test_a_real_case_grades_the_rendered_row_and_the_stored_row_apart():
    """On the real fixture, the two checks read two different things: the
    rendered rows carry what printed; the stored rows carry what the
    build wrote. A case may ask about both."""
    case = next(c for c in lfe.load_cases()
                if c['id'] == 'correct_dash_and_dotted_am_stay_right')
    built = lfe.build_case(case)
    assert not built.get('error'), built.get('error')
    assert built['stored'], 'the build stored nothing'
    ev = next(r for r in built['stored'] if r['kind'] == 'event')
    assert ev['date'] == '2026-10-21'
    assert ev['location'] == ''  # the store has no place column
    rendered = next(r for r in built['rows'] if r['kind'] == 'event')
    assert rendered['time'] == '10:00 AM'
    assert rendered['draft_time'] == '10:00 AM'


def test_blank_ok_never_lets_a_wrong_value_pass():
    import letter_facts_eval as lfe
    row = {'kind': 'action', 'title': 'Pay for the trip', 'date': '', 'end_date': '', 'time': '',
           'location': '', 'kids': [], 'text': 'Pay for the trip $16; $8', 'calendar': False,
           'description': '', 'section': 'To do', 'nested': False}
    exp = [{'find': {'kind': 'action', 'title_has': 'Pay'}, 'text_has': ['$15', '$7'], 'blank_ok': True}]
    assert lfe._check_rows(exp, [row], '')
    row2 = dict(row, text='Pay for the trip $200 per child')
    assert lfe._check_rows([{'find': {'kind': 'action'}, 'text_has': '$20 per child', 'blank_ok': True}], [row2], '')
    bare = dict(row, text='Pay for the trip')
    assert lfe._check_rows([{'find': {'kind': 'action'}, 'text_has': 'only if your payment remains outstanding',
                             'blank_ok': True}], [bare], '')
    blank = dict(row, text='Pay for the trip; deadline unclear', date='')
    assert not lfe._check_rows([{'find': {'kind': 'action'}, 'text_has': '$15', 'date': '2026-10-23',
                                 'blank_ok': True}], [blank], '')
    wrong_day = dict(row, date='2026-10-24')
    assert lfe._check_rows([{'find': {'kind': 'action'}, 'date': '2026-10-23', 'blank_ok': True}], [wrong_day], '')


def test_expected_values_match_whole_values_only():
    import letter_facts_eval as lfe
    assert not lfe._has('$15', 'Tickets $150')
    assert not lfe._has('$20', 'Zoo trip $20 per child')
    assert lfe._has('$20 per child', 'Zoo trip $20 per child; due Friday')
    assert lfe._has('$20', 'Zoo trip $20; due Friday')
    assert not lfe._has('1:00 PM', '11:00 PM')
    assert not lfe._has('Room 1', 'Room 12')
    assert not lfe._has('Room 1', 'Room 1A')
    assert lfe._has('Room 12', 'in Room 12')


def test_a_wrong_printed_condition_always_fails():
    """Review round 17 (Astra D): a check line or a neutral-note title
    excuses a MISSING condition, never a wrong one that is printed."""
    import letter_facts_eval as lfe
    base = {'kind': 'action', 'title': 'Pack a lunch', 'date': '', 'end_date': '', 'time': '',
            'location': '', 'kids': [], 'calendar': False, 'description': '', 'section': 'To do',
            'nested': False}
    exp = [{'find': {'kind': 'action'}, 'text_has': 'only if attending', 'blank_ok': True}]
    wrong = dict(base, text='Pack a lunch only if staying home; check: may be only for some families')
    assert lfe._check_rows(exp, [wrong], '')
    note = dict(base, title='Note from Ms. Ortiz', text='Note from Ms. Ortiz: pack a lunch unless staying home')
    assert lfe._check_rows([dict(exp[0], find={'kind': 'action'})], [note], '')
    # Controls: a missing condition beside its check line, or a bare
    # neutral note, still passes; the right condition always passes.
    missing = dict(base, text='Pack a lunch; check: may be only for some families')
    assert not lfe._check_rows(exp, [missing], '')
    bare_note = dict(base, title='Note from Ms. Ortiz', text='Note from Ms. Ortiz: pack a lunch')
    assert not lfe._check_rows(exp, [bare_note], '')
    right = dict(base, text='Pack a lunch only if attending')
    assert not lfe._check_rows(exp, [right], '')


def test_any_printed_condition_not_in_the_source_fails():
    """Review round 18: a printed condition must be in the source emails,
    whatever the expectation checks (even beside the right one, or on a
    row whose expectation names no condition)."""
    import letter_facts_eval as lfe
    base = {'kind': 'action', 'title': 'Pack a lunch', 'date': '', 'end_date': '', 'time': '',
            'location': '', 'kids': [], 'calendar': False, 'description': '', 'section': 'To do',
            'nested': False}
    case = {'path': 'fact_copy', 'emails': [{'subject': 'Trip', 'body': 'Please pack a lunch only if attending.'}],
            'expect': [{'find': {'kind': 'action'}, 'text_has': 'only if attending'}]}
    both = dict(base, text='Pack a lunch only if attending; only if staying home')
    assert lfe.check_expectations(case, {'rows': [both]})
    other = dict(case, expect=[{'find': {'kind': 'action'}}])
    wrong = dict(base, text='Pack a lunch unless staying home')
    assert lfe.check_expectations(other, {'rows': [wrong]})
    # Controls: the source's own condition passes; check lines are not conditions.
    right = dict(base, text='Pack a lunch only if attending; check: may be only for some families')
    assert not lfe.check_expectations(case, {'rows': [right]})
    assert not lfe.check_expectations(other, {'rows': [dict(base, text='Pack a lunch')]})
