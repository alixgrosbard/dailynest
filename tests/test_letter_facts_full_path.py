"""The letter facts check, FULL PATH mode (see letter_facts_eval.py).

Astra's consolidated plan (Oct 19): the component run switches off the
first letters' second read, the same-fact judge, the date second read,
reminder memory, the clean letter and the checker, even with the real
writer on. It is a component test, not proof of the complete path.

The full path runs each case with every flag at its code default plus the
values recorded from the live site, calls the engine the way main.py calls
it, gathers the mail through the live loader, and answers every model step
from ``canned_replies.json``. It keeps its own baseline under the same
rules as the component run: a newly failing case fails, a count may only go
down, the committed file is compared with main's copy, and any error fails
whatever the baseline says. A step with no canned reply is an error, never
a skip and never a pass, because every one of those steps is fail-open.
"""
import json
import os
from contextlib import ExitStack
from unittest.mock import patch

import pytest

import letter_facts_eval as lfe

FULL = lfe.FULL_PATH


@pytest.fixture(scope='module')
def results():
    out = lfe.run_all(mode=FULL)
    # The live run keeps every real model reply for review, so a person
    # can replace the hand-written canned replies with recorded ones.
    record_to = os.environ.get('LETTER_FACTS_RECORD_PATH')
    if lfe.live_writer_enabled() and record_to:
        with open(record_to, 'w', encoding='utf-8') as fh:
            json.dump(lfe.recorded_replies(out), fh, indent=2)
    return out


live_only_skip = pytest.mark.skipif(
    lfe.live_writer_enabled(),
    reason='live run: the real models answer, the canned file is not read')


# ------------------------------------------------------------ the run

def test_a_full_path_baseline_is_recorded():
    base = lfe.load_baseline(FULL)
    assert base.get('types'), (
        'no full-path baseline; run '
        '`python letter_facts_eval.py baseline --full-path` and commit it')
    assert base.get('mode') == FULL
    for t in lfe.TYPES:
        assert t in base['types'], f'full-path baseline has no entry for {t}'


def test_no_case_errors_in_the_full_path(results):
    """A crash, a build error or a step with no canned reply fails the
    build whatever the baseline says."""
    bad = lfe.errors(results)
    detail = []
    for r in bad:
        detail.append(f"  {r['id']}")
        detail.extend(f'    - {f}' for f in r['failures'][:4])
    assert not bad, ('full-path cases that could not be graded:\n'
                     + '\n'.join(detail)
                     + '\nA new step needs a canned reply: '
                       'python letter_facts_eval.py seed-canned (then read it)')


@pytest.mark.parametrize('mistake_type', lfe.TYPES)
def test_no_mistake_type_gets_worse_in_the_full_path(results, mistake_type):
    base = lfe.load_baseline(FULL).get('types') or {}
    allowed = int((base.get(mistake_type) or {}).get('failing', 0))
    now = lfe.counts(results)[mistake_type]
    detail = []
    for r in results:
        if r['type'] == mistake_type and r['status'] == 'fail':
            detail.append(f"  {r['id']}")
            detail.extend(f'    - {f}' for f in r['failures'])
    assert now['failing'] <= allowed, (
        f"{mistake_type}: {now['failing']} failing in the full path, the "
        f"baseline allows {allowed}.\n" + '\n'.join(detail))


def test_a_case_that_passed_before_still_passes_in_the_full_path(results):
    base = lfe.load_baseline(FULL).get('types') or {}
    was_failing = set()
    for t in lfe.TYPES:
        was_failing.update((base.get(t) or {}).get('failing_ids') or [])
    newly = [r['id'] for r in results
             if r['status'] == 'fail' and r['id'] not in was_failing]
    assert not newly, f'passed on the full-path baseline, fail now: {newly}'


def test_the_full_path_baseline_is_not_looser_than_mains():
    on_main = lfe.baseline_on_main(FULL)
    if not on_main:
        pytest.skip('main has no full-path baseline yet (first PR)')
    worse = lfe.baseline_regressions(lfe.load_baseline(FULL), on_main)
    assert not worse, '; '.join(worse)


@live_only_skip
def test_every_canned_reply_is_still_asked_for(results):
    """A canned reply nobody asked for is a step the build stopped
    reaching: the full path would then prove less than it claims."""
    stale = {r['id']: r['canned_unused'] for r in results
             if r.get('canned_unused')}
    assert not stale, (f'stale canned replies: {json.dumps(stale, indent=1)}\n'
                       'Read why the step is no longer reached before '
                       'removing its reply.')


def test_the_full_path_reaches_the_steps_the_component_run_turns_off(results):
    """The point of the mode. Every one-brain case reaches the opening
    letters' second read, and the date second read runs on a letter with a
    dated row; the component run reaches neither."""
    reached = lfe.steps_reached(results)
    graded = [r for r in results if r['status'] != 'skipped']
    assert graded
    for r in graded:
        assert 'second_read' in reached[r['id']], r['id']
    assert sum('date_second_read' in reached[r['id']] for r in graded) >= 20
    assert any('same_fact_judge' in reached[r['id']] for r in graded)


def test_the_steps_reached_match_the_baseline(results):
    """A step appearing or disappearing is a change in what the full path
    tests, so it goes through a reviewed baseline, never silently."""
    base = lfe.load_baseline(FULL).get('steps_reached') or {}
    now = lfe.steps_reached(results)
    if lfe.live_writer_enabled():
        # Real replies can lead to more calls (a second pass over a row the
        # second read added); a step the canned run reaches and the live run
        # does not is a step that silently did not run.
        moved = {cid: sorted(set(base.get(cid) or []) - set(steps))
                 for cid, steps in now.items()
                 if set(base.get(cid) or []) - set(steps)}
    else:
        moved = {cid: {'baseline': base.get(cid), 'now': steps}
                 for cid, steps in now.items() if base.get(cid) != steps}
    assert not moved, json.dumps(moved, indent=1)


# ------------------------------------------------------ the canned replies

def test_every_canned_reply_says_who_wrote_it():
    canned = lfe.load_canned()
    assert canned, 'canned_replies.json is empty'
    for cid, steps in canned.items():
        for step, replies in steps.items():
            assert isinstance(replies, list) and replies, (cid, step)
            for entry in replies:
                assert entry.get('recorded_by'), (cid, step)
                json.loads(entry['text'])


def test_canned_reply_case_ids_are_real_cases():
    ids = {c['id'] for c in lfe.load_cases()}
    assert set(lfe.load_canned()) <= ids


def _wire_case():
    return {
        'id': 'wire_left_out', 'type': 'recall', 'letter_day': '2026-10-19',
        'emails': [{
            'id': 'nl1', 'sent': 'Mon, 19 Oct 2026 08:00:00 -0400',
            'sender': 'Ms. Rivera <rivera@hillcrest-elem.example>',
            'subject': 'Class news',
            'body': ('Hi families,\n\nPicture day is Thursday, October 22. '
                     'The science museum field trip is Friday, October 23; '
                     'please send a bag lunch.\n\nMs. Rivera')}],
        'writer': {'events': [{
            'title': 'Picture day', 'date': '2026-10-22', 'child': 'Maya',
            'description': '', 'source_email_num': 1,
            'source_subject': 'Class news',
            'source_quote': 'Picture day is Thursday, October 22'}],
            'action_items': []},
        'expect': [{'find': {'title_has': 'field trip'}, 'date': '2026-10-23'}],
    }


def _neutral(step, n=1):
    return [{'text': json.dumps(lfe.NEUTRAL_REPLIES[step]),
             'recorded_by': 'test'}] * n


def test_a_canned_reply_is_what_the_letter_gets():
    """Wiring proof: a second-read reply naming the field trip the writer
    left out adds it to the full-path letter; the component run never asks
    and never adds it."""
    canned = {
        'school_calendar_lookup': _neutral('school_calendar_lookup'),
        'date_second_read': _neutral('date_second_read', 2),
        'second_read': [{'recorded_by': 'test', 'text': json.dumps({
            'additions': [{'kind': 'event', 'title': 'Science museum field trip',
                           'date': '2026-10-23', 'child': 'Maya',
                           'source_email_num': 1,
                           'source_quote': 'The science museum field trip is '
                                           'Friday, October 23'}],
            'details': [], 'twins': []})}],
    }
    case = _wire_case()
    with patch.object(lfe, 'load_canned', lambda: {case['id']: canned}):
        full = lfe.run_case(case, mode=FULL)
    comp = lfe.run_case(case)
    assert full['status'] == 'pass', full['failures']
    assert comp['status'] == 'fail'
    assert [c['step'] for c in full['model_calls']].count('second_read') == 1
    assert full['canned_unused'] == []


def test_a_step_with_no_canned_reply_is_an_error_not_a_pass():
    case = _wire_case()
    case['expect'] = [{'find': {'title_has': 'Picture'}, 'date': '2026-10-22'}]
    canned = {'school_calendar_lookup': _neutral('school_calendar_lookup'),
              'date_second_read': _neutral('date_second_read', 2)}
    with patch.object(lfe, 'load_canned', lambda: {case['id']: canned}):
        r = lfe.run_case(case, mode=FULL)
    assert r['status'] == 'error'
    assert any('second_read call 1 has no canned reply' in f for f in r['failures'])
    # The component run of the same case passes: the gap is the step.
    assert lfe.run_case(case)['status'] == 'pass'


def test_a_step_called_more_often_than_recorded_is_an_error():
    """The same-fact judge is asked twice on this case; with one reply
    recorded, the second ask is an error."""
    case = next(c for c in lfe.load_cases()
                if c['id'] == 'two_practices_same_day_stay_two')
    canned = json.loads(json.dumps(lfe.load_canned()[case['id']]))
    assert len(canned['same_fact_judge']) == 2
    canned['same_fact_judge'] = canned['same_fact_judge'][:1]
    with patch.object(lfe, 'load_canned', lambda: {case['id']: canned}):
        r = lfe.run_case(case, mode=FULL)
    assert r['status'] == 'error'
    assert any('same_fact_judge call 2' in f for f in r['failures'])


def test_an_unasked_canned_reply_is_reported():
    case = _wire_case()
    case['expect'] = [{'find': {'title_has': 'Picture'}, 'date': '2026-10-22'}]
    canned = {'school_calendar_lookup': _neutral('school_calendar_lookup'),
              'date_second_read': _neutral('date_second_read', 1),
              'second_read': _neutral('second_read'),
              'checker': _neutral('checker')}
    with patch.object(lfe, 'load_canned', lambda: {case['id']: canned}):
        r = lfe.run_case(case, mode=FULL)
    assert r['status'] == 'pass'
    assert r['canned_unused'] == ['checker: 1 of 1 canned reply never asked for']


def _call_from(filename, func='f'):
    ns = {'lfe': lfe}
    exec(compile(f'def {func}():\n    return lfe.step_of_call()\n',
                 filename, 'exec'), ns)
    return ns[func]()


def test_step_names_come_from_the_caller():
    assert _call_from('/x/date_second_read.py') == 'date_second_read'
    assert _call_from('/x/first_letter_read.py') == 'second_read'
    assert _call_from('/x/same_fact_judge.py') == 'same_fact_judge'
    assert _call_from('/x/oneshot_digest.py', 'run_check') == 'checker'
    assert _call_from('/x/oneshot_digest.py', '_brief_daily') == 'writer'
    # An engine function that is not the writer is never assumed to be.
    assert _call_from('/x/oneshot_digest.py', 'some_new_reader') == \
        'other:oneshot_digest.some_new_reader'
    assert _call_from('/x/somewhere_new.py').startswith('other:')


# ------------------------------------------------------- the configuration

def test_the_full_path_clears_flags_the_suite_sets(monkeypatch):
    """conftest.py turns several steps off for the whole suite; the full
    path must not inherit that, or it is the component run again."""
    monkeypatch.setenv('SAME_FACT_JUDGE_ENABLED', '0')
    monkeypatch.setenv('DATE_SECOND_READ', '0')
    monkeypatch.setenv('FIRST_LETTERS_SECOND_READ', '0')
    monkeypatch.setenv('CHECK_VENDOR', 'off')
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'real-looking-key')
    monkeypatch.setenv('CODE_TEST_SENDS_DISABLED', '1')
    with ExitStack() as stack:
        report = lfe._apply_full_path_env(stack, live=False)
        for name in ('SAME_FACT_JUDGE_ENABLED', 'DATE_SECOND_READ',
                     'FIRST_LETTERS_SECOND_READ', 'CHECK_VENDOR'):
            assert name not in os.environ, name
            assert name in report['cleared']
        # The suite's never-send guard stays; keys are placeholders.
        assert os.environ.get('CODE_TEST_SENDS_DISABLED') == '1'
        assert os.environ['ANTHROPIC_API_KEY'] == lfe.CANNED_KEY
        assert os.environ['ONESHOT_ONE_BRAIN_TWO_LAYER'] == '1'
        assert report['forced'] == lfe.FULL_PATH_FORCED
    assert os.environ['SAME_FACT_JUDGE_ENABLED'] == '0'  # restored after


def test_the_live_full_path_keeps_the_real_keys(monkeypatch):
    monkeypatch.setenv('XAI_API_KEY', 'live-key')
    with ExitStack() as stack:
        lfe._apply_full_path_env(stack, live=True)
        assert os.environ.get('XAI_API_KEY') == 'live-key'


def test_recorded_config_values_are_applied_and_checked(tmp_path, monkeypatch):
    path = tmp_path / 'recorded.json'
    path.write_text(json.dumps({'values': {'WEATHER_LINE_ENABLED': '1'}}))
    monkeypatch.setattr(lfe, 'RECORDED_CONFIG_PATH', str(path))
    with ExitStack() as stack:
        report = lfe._apply_full_path_env(stack, live=False)
        assert os.environ['WEATHER_LINE_ENABLED'] == '1'
        assert report['applied'] == {'WEATHER_LINE_ENABLED': '1'}
    path.write_text(json.dumps({'values': {'ONESHOT_ONE_BRAIN_TWO_LAYER': '0'}}))
    with ExitStack() as stack, pytest.raises(ValueError, match='forces'):
        lfe._apply_full_path_env(stack, live=False)
    path.write_text(json.dumps({'values': {'OPENAI_API_KEY': 'x'}}))
    with pytest.raises(ValueError, match='API key'):
        lfe.load_recorded_config()
    path.write_text(json.dumps({'values': {'DATE_SECOND_READ': 1}}))
    with pytest.raises(ValueError, match='string'):
        lfe.load_recorded_config()


def test_the_committed_recorded_config_says_who_recorded_it():
    data = json.load(open(lfe.RECORDED_CONFIG_PATH, encoding='utf-8'))
    assert data.get('recorded_by'), 'recorded_config.json must name who recorded it'
    assert isinstance(data.get('values'), dict)
    lfe.load_recorded_config()


def test_admin_flags_output_becomes_a_recorded_config():
    flags = {'flags': {
        'DATE_SECOND_READ': {'set': True, 'value': 'act', 'allowed': ['act', 'shadow', 'off'],
                             'default': 'act', 'effective_value': 'act'},
        'CARRY_FORWARD_ENABLED': {'set': True, 'on': True, 'effective': True,
                                  'default': 'on'},
        'WEATHER_LINE_ENABLED': {'set': True, 'on': False, 'effective': False,
                                 'default': 'off'},
        'FREEZE_LEAD_HOURS': {'set': True, 'value': 3},
        'ONE_THING_ACCOUNTS': {'set': True, 'count': 4, 'effective': True},
        'CLEAN_LETTER': {'set': False, 'on': True, 'effective': True,
                         'default': 'on'},
    }}
    cfg = lfe.config_from_admin_flags(flags, 'Alix, 2026-10-20')
    assert cfg['values'] == {'CARRY_FORWARD_ENABLED': '1', 'DATE_SECOND_READ': 'act',
                             'FREEZE_LEAD_HOURS': '3', 'WEATHER_LINE_ENABLED': '0'}
    assert 'ONE_THING_ACCOUNTS' in cfg['not_recordable']
    assert 'CLEAN_LETTER' not in cfg['values']  # not set: code default runs
    assert cfg['recorded_by'] == 'Alix, 2026-10-20'


def test_component_mode_is_unchanged_by_the_full_path_code():
    """The component baseline, its env and its file stay as they were."""
    assert lfe.baseline_path() == lfe.BASELINE_PATH
    assert lfe.baseline_path(FULL) == lfe.FULL_BASELINE_PATH
    assert lfe._ENV['DATE_SECOND_READ'] == '0'
    assert lfe._ENV['CHECK_VENDOR'] == 'off'
    assert lfe.load_baseline().get('harness') == lfe.HARNESS_VERSION


def test_an_unknown_engine_call_on_the_writer_client_is_an_error():
    """A model call from an engine function that is not the writer, made on
    the client the build was handed for its writer, must not be answered
    with the writer's rows; it has no canned reply and errors."""
    rec = lfe.StepRecorder({'id': 'x', 'writer': {'events': [], 'action_items': []}},
                           {}, live=False)
    stand_in = lfe._WriterStandIn(rec, live=False)
    ns = {'stand_in': stand_in}
    exec(compile('def some_new_reader():\n    return stand_in.messages.create(model="m")\n',
                 '/x/oneshot_digest.py', 'exec'), ns)
    with pytest.raises(lfe.CannedReplyMissing):
        ns['some_new_reader']()
    assert rec.missing and rec.missing[0].startswith('other:oneshot_digest.some_new_reader')


def test_a_failed_live_model_call_is_an_error_for_its_step():
    """Timeout, 401, no credit: recorded against the step and re-raised,
    never swallowed as "found nothing"."""
    rec = lfe.StepRecorder({'id': 'x', 'writer': None}, {}, live=True)

    class _Dead:
        def create(self, **kw):
            raise TimeoutError('read timed out')
    wrapped = lfe._RecordingMessages(_Dead(), rec)
    ns = {'wrapped': wrapped}
    exec(compile('def read():\n    return wrapped.create(model="m")\n',
                 '/x/date_second_read.py', 'exec'), ns)
    with pytest.raises(TimeoutError):
        ns['read']()
    assert rec.missing == ['date_second_read: the live model call failed '
                           '(TimeoutError: read timed out)']
    assert rec.calls[-1]['source'] == 'FAILED'


def test_a_failed_live_call_makes_the_case_an_error(monkeypatch):
    """End to end: a live run whose second readers all fail is an ERROR
    for the case, not a quiet pass."""
    import llm_client
    monkeypatch.setenv('LETTER_FACTS_LIVE_WRITER', '1')

    class _Dead:
        class messages:
            @staticmethod
            def create(**kw):
                raise RuntimeError('401 invalid x-api-key')
    for name in ('make_client', 'make_anthropic_check_client',
                 'make_openai_check_client', 'make_openai_writer_client'):
        monkeypatch.setattr(llm_client, name, lambda *a, **k: _Dead())
    case = next(c for c in lfe.load_cases()
                if c['id'] == 'range_becomes_one_later_day')
    r = lfe.run_case(case, mode=FULL)
    assert r['status'] == 'error'
    assert any('live model call failed' in f and '401' in f for f in r['failures'])


def test_the_checker_is_never_reached_on_a_one_brain_letter(results):
    """Stated in the docs and the PR: on these letters the checker and the
    deep review do not run, here or on the site."""
    for steps in lfe.steps_reached(results).values():
        assert 'checker' not in steps and 'deep_review' not in steps
