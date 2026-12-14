"""The cheaper-model bench must report failure, not success, when a model
misses or invents a fact. model_cost_bench.main() returns 1 (and the
script exits 1) so the letter-facts-live bench run turns red.

No network: bench_* functions are replaced by canned results, or the real
flyer bench runs against a fake client.
"""
import json
import os
import re
import sys
import types

import pytest

LABEL = 'code defaults, not live settings'

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import model_cost_bench as bench  # noqa: E402


@pytest.fixture(autouse=True)
def _model_settings_do_not_leak(monkeypatch):
    """The bench is a script: it writes the two model settings straight into
    os.environ. Registering both names here makes pytest put them back after
    each test, so a bench test cannot change the writer for a later test."""
    for name in (bench.llm_client.WRITER_MODEL_ENV, 'IMAGE_OCR_MODEL'):
        monkeypatch.setenv(name, os.environ.get(name, ''))


def _writer(passed=True, missed=0):
    runs = [{'run': i, 'pass': passed or i != 1,
             'keep_missed': 0 if passed or i != 1 else missed}
            for i in (1, 2, 3)]
    return {'runs': runs, 'pass_all': all(r['pass'] for r in runs),
            'errors': 0}


def _ocr(passed=True, missing=0, invented=0, errors=0, rejected=0):
    return {'pass_all': passed, 'missing_total': missing,
            'invented_total': invented, 'rejected_total': rejected,
            'errors': errors}


def _report(**kw):
    rep = {'writer': {}, 'ocr': {}, 'checker': {}}
    rep.update(kw)
    return rep


def test_a_clean_report_has_no_failures():
    rep = _report(writer={'grok-4.6': _writer(), 'grok-4.3': _writer()},
                  ocr={'grok-4.3': _ocr()},
                  checker={'gpt-5.6-sol': {'ok': True}})
    assert bench.evaluate(rep) == []


def test_a_skipped_checker_is_not_a_failure():
    rep = _report(checker={'gpt-5.6-sol': {'skipped': 'no key'}})
    assert bench.evaluate(rep) == []


def test_an_empty_report_has_no_failures():
    assert bench.evaluate(_report()) == []


def test_a_writer_that_misses_checklist_items_fails():
    rep = _report(writer={'grok-4.3': _writer(passed=False, missed=3)})
    out = bench.evaluate(rep)
    assert len(out) == 1 and 'writer grok-4.3' in out[0]
    assert '3 checklist items missed' in out[0]


def test_a_picture_model_that_misses_a_fact_fails():
    out = bench.evaluate(_report(ocr={'grok-4.3': _ocr(False, missing=2)}))
    assert len(out) == 1 and 'ocr grok-4.3' in out[0]
    assert '2 facts missed' in out[0]


def test_a_picture_model_that_invents_a_fact_fails():
    out = bench.evaluate(_report(ocr={'grok-4.3': _ocr(False, invented=1)}))
    assert len(out) == 1 and '1 invented' in out[0]


def test_a_picture_model_whose_only_problem_is_rejected_reads_fails():
    out = bench.evaluate(_report(ocr={'grok-4.3': _ocr(False, rejected=2)}))
    assert len(out) == 1 and 'ocr grok-4.3' in out[0]
    assert '2 reads rejected' in out[0]
    assert '0 facts missed' in out[0] and '0 invented' in out[0]


def test_an_errored_call_fails_even_if_the_rest_passed():
    out = bench.evaluate(_report(ocr={'grok-4.3': _ocr(True, errors=1)}))
    assert len(out) == 1


def test_a_checker_that_does_not_answer_fails():
    out = bench.evaluate(_report(checker={'gpt-5.6-sol': {'ok': False,
                                                          'error': 'boom'}}))
    assert out == ['checker gpt-5.6-sol: boom']


def _run_main(monkeypatch, capsys, writer=None, ocr=None, checker=None,
              args=(), writer_older=None, calls=None, shows=None):
    monkeypatch.setattr(bench.llm_client, 'oneshot_xai_enabled', lambda: True)

    def fake_writer(m, runs=3, path='older', second_readers=True,
                    show_engine_log=False):
        if calls is not None:
            calls.append((m, path, second_readers))
        if shows is not None:
            shows.append(show_engine_log)
        pool = writer_older if (path == 'older'
                                and writer_older is not None) else writer
        return (pool or {})[m]

    monkeypatch.setattr(bench, 'bench_writer', fake_writer)
    monkeypatch.setattr(bench, 'bench_ocr', lambda m, runs=2, flyer_set='made_up': (ocr or {})[m])
    monkeypatch.setattr(bench, 'bench_checker',
                        lambda m: (checker or {})[m])
    code = bench.main(list(args))
    return code, capsys.readouterr().out


def test_main_exits_zero_when_every_model_passes(monkeypatch, capsys):
    code, out = _run_main(
        monkeypatch, capsys,
        writer={'grok-4.6': _writer(), 'grok-4.3': _writer()},
        ocr={'grok-4.3': _ocr()}, checker={},
        args=['--ocr-models', 'grok-4.3', '--checker-models', 'none'])
    assert code == 0
    assert 'BENCH PASSED' in out and 'BENCH FAILED' not in out


def test_main_exits_one_when_a_candidate_misses_items(monkeypatch, capsys):
    code, out = _run_main(
        monkeypatch, capsys,
        writer={'grok-4.6': _writer(), 'grok-4.3': _writer(False, 3)},
        args=['--ocr-models', 'none', '--checker-models', 'none'])
    assert code == 1
    assert 'BENCH FAILED' in out and '[candidate] writer grok-4.3' in out
    assert 'REPORT_JSON' in out   # the numbers are still printed


def test_main_exits_one_when_a_picture_candidate_invents(monkeypatch, capsys):
    code, out = _run_main(
        monkeypatch, capsys, ocr={'grok-4.3': _ocr(False, invented=2)},
        args=['--writer-models', 'none', '--ocr-models', 'grok-4.3',
              '--checker-models', 'none'])
    assert code == 1 and 'BENCH FAILED' in out


def test_main_exits_one_when_only_reads_were_rejected(monkeypatch, capsys):
    code, out = _run_main(
        monkeypatch, capsys, ocr={'grok-4.3': _ocr(False, rejected=1)},
        args=['--writer-models', 'none', '--ocr-models', 'grok-4.3',
              '--checker-models', 'none'])
    assert code == 1
    assert 'BENCH FAILED' in out
    assert 'uncertain, cut-off or incomplete read' in out
    assert '1 reads rejected' in out


def test_main_passes_the_flyer_set_to_the_picture_bench(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(bench.llm_client, 'oneshot_xai_enabled', lambda: True)
    monkeypatch.setattr(
        bench, 'bench_ocr',
        lambda m, runs=2, flyer_set='made_up': seen.append(flyer_set) or _ocr())
    code = bench.main(['--writer-models', 'none', '--ocr-models', 'grok-4.3',
                       '--checker-models', 'none', '--flyer-set', 'realistic'])
    assert code == 0 and seen == ['realistic']
    seen.clear()
    bench.main(['--writer-models', 'none', '--ocr-models', 'grok-4.3',
                '--checker-models', 'none'])
    assert seen == ['made_up']


def test_the_baseline_is_held_to_the_same_bar_and_labeled(monkeypatch,
                                                           capsys):
    code, out = _run_main(
        monkeypatch, capsys,
        writer={'grok-4.6': _writer(False, 2)},
        args=['--writer-models', 'grok-4.6', '--ocr-models', 'none',
              '--checker-models', 'none'])
    assert code == 1 and '[baseline] writer grok-4.6' in out


def test_main_still_returns_2_without_the_xai_switch(monkeypatch):
    monkeypatch.setattr(bench.llm_client, 'oneshot_xai_enabled',
                        lambda: False)
    assert bench.main([]) == 2


def test_the_script_exit_status_is_main_s_return_value():
    src = open(os.path.join(ROOT, 'model_cost_bench.py')).read()
    assert re.search(r"if __name__ == '__main__':\s+sys\.exit\(main\(\)\)",
                     src)


def test_a_real_picture_bench_run_with_a_bad_read_is_a_failure(monkeypatch):
    """End to end through bench_ocr and flyer_checks: the model answers
    every picture with nothing useful, the report fails."""
    pytest.importorskip('PIL')
    from test_flyer_checks import _bench_with_reads
    out = _bench_with_reads(monkeypatch, ['unreadable'] * 6)
    assert out['pass_all'] is False
    assert bench.evaluate({'ocr': {'grok-4.3': out}})


def test_a_cut_off_read_with_every_fact_makes_main_exit_one(monkeypatch,
                                                            capsys):
    """Every flyer's exact words, but each reply hit the token limit on
    every attempt: the facts are all there and the run still fails."""
    pytest.importorskip('PIL')
    import flyer_checks as fc
    from test_flyer_checks import _bench_with_reads
    reads = [fc.source_text(s) for s in fc.FLYERS]
    out = _bench_with_reads(monkeypatch, reads, ['max_tokens'] * 6)
    assert out['missing_total'] == 0 and out['invented_total'] == 0
    assert out['rejected_total'] == 6
    monkeypatch.setattr(bench.llm_client, 'oneshot_xai_enabled', lambda: True)
    monkeypatch.setattr(bench, 'bench_ocr', lambda m, runs=2, flyer_set='made_up': out)
    code = bench.main(['--writer-models', 'none', '--ocr-models', 'grok-4.3',
                       '--checker-models', 'none'])
    assert code == 1
    assert 'BENCH FAILED' in capsys.readouterr().out


def test_the_workflow_cannot_swallow_the_bench_failure():
    path = os.path.join(ROOT, '.github', 'workflows', 'letter-facts-live.yml')
    if not os.path.exists(path):
        pytest.skip('workflow file not present in this checkout')
    text = open(path).read()
    start = text.index('- name: Cheaper-model bench')
    step = text[start:]
    assert 'python3 model_cost_bench.py' in step
    assert 'continue-on-error' not in step
    assert '|| true' not in step
    assert '|| :' not in step
    # No later step of the job could re-mark it green.
    assert 'continue-on-error' not in text.split('jobs:')[1]


def test_the_writer_bench_reports_why_and_both_checklists(monkeypatch, capsys):
    """A letter that follows today's writer rules (undated RSVP, handbook
    not labelled Family) passes the current checklist; the report also
    says how the Aug 23 checklist would have scored it, with reasons made
    of labels only."""
    import oneshot_xai_compare as cmp
    letter = {
        'events': [
            {'title': 'Empire Baseball practice', 'date': '2026-09-02',
             'child': 'Jack'},
            {'title': 'Welcome Picnic', 'date': '2026-09-08',
             'child': 'Lucie'},
            {'title': 'Pre-K Orientation', 'date': '2026-09-09',
             'child': 'Lucie'},
            {'title': 'First day of school', 'date': '2026-09-10',
             'child': 'Jack'},
            {'title': 'Chess lessons begin', 'date': '2026-09-10',
             'child': 'Jack'}],
        'action_items': [
            {'task': 'Upload OTC form to Magnus', 'child': 'Jack'},
            {'task': 'Upload immunization records to Magnus',
             'child': 'Lucie'},
            {'task': 'RSVP for the Welcome Picnic zzqx', 'child': 'Lucie'},
            {'task': 'Register for Soccer Stars', 'child': 'Jack'},
            {'task': 'Sign the Handbook Attestation', 'child': 'Lucie'}],
        '_actions_before_cap': 6,
    }
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setattr(bench.llm_client, 'make_client',
                        lambda **kw: types.SimpleNamespace(
                            messages=types.SimpleNamespace()))
    monkeypatch.setattr(cmp, '_run_brief',
                        lambda emails, client: dict(letter))
    out = bench.bench_writer('grok-4.3', runs=2)
    assert out['pass_all'] is True
    assert out['path'] == 'older' and out['runs'][0]['path'] == 'older'
    run = out['runs'][0]
    assert run['keep_missed'] == 0 and run['keep_missed_items'] == []
    assert run['n_actions_before_cap'] == 6
    assert run['keep_missed_before_revision'] == 2
    old = run['keep_missed_items_before_revision']
    assert any('rsvp, picnic' in line and '2026-09-08' in line
               for line in old)
    assert any('handbook' in line and 'Family' in line for line in old)
    assert 'zzqx' not in json.dumps(out)   # no letter text in the report


def test_main_prints_the_checklist_revisions_before_a_writer_run(
        monkeypatch, capsys):
    code, out = _run_main(
        monkeypatch, capsys, writer={'grok-4.3': _writer()},
        args=['--writer-models', 'grok-4.3', '--ocr-models', 'none',
              '--checker-models', 'none'])
    assert code == 0
    assert out.count('CHECKLIST REVISED') == 2
    assert 'must be undated' in out
    handbook_line = next(line for line in out.splitlines()
                         if 'CHECKLIST REVISED handbook' in line)
    now_part = handbook_line.split(' | now: ', 1)[1].split(' | why:', 1)[0]
    assert 'Lucie/Unknown' in now_part
    assert 'Lucie/Unknown/Family' not in now_part
    assert 'Family' not in now_part
    code, out = _run_main(
        monkeypatch, capsys,
        args=['--writer-models', 'none', '--ocr-models', 'none',
              '--checker-models', 'none'])
    assert 'CHECKLIST REVISED' not in out


def test_a_bench_run_inside_a_test_leaves_no_model_setting_behind(monkeypatch):
    import oneshot_xai_compare as cmp
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setattr(bench.llm_client, 'make_client',
                        lambda **kw: types.SimpleNamespace(
                            messages=types.SimpleNamespace()))
    monkeypatch.setattr(cmp, '_run_brief',
                        lambda emails, client: {'events': [],
                                                'action_items': []})
    bench.bench_writer('grok-4.3', runs=1)
    assert os.environ[bench.llm_client.WRITER_MODEL_ENV] == 'grok-4.3'
    monkeypatch.undo()
    for name in (bench.llm_client.WRITER_MODEL_ENV, 'IMAGE_OCR_MODEL'):
        assert not os.environ.get(name)


# ---------------------------------------------------------------------------
# Writer paths: production by default, older for comparison
# ---------------------------------------------------------------------------

def _report_json(out):
    line = next(x for x in out.splitlines() if x.startswith('REPORT_JSON '))
    return json.loads(line.split('REPORT_JSON ', 1)[1])


def _path_writer(path, passed=True, missed=0, **extra):
    res = dict(_writer(passed, missed), path=path)
    for run in res['runs']:
        run['path'] = path
    res.update(extra)
    return res


_NO_OTHER_PARTS = ['--ocr-models', 'none', '--checker-models', 'none']


def test_the_default_writer_path_is_production_with_second_readers(
        monkeypatch, capsys):
    calls = []
    code, out = _run_main(
        monkeypatch, capsys, writer={'grok-4.3': _path_writer('production')},
        args=['--writer-models', 'grok-4.3'] + _NO_OTHER_PARTS, calls=calls)
    assert code == 0
    assert calls == [('grok-4.3', 'production', True)]
    assert _report_json(out)['writer_path'] == 'production'
    assert 'WRITER_PATH production:' in out
    assert 'WRITER_PATH older:' not in out
    assert 'WRITER grok-4.3 {' in out
    assert '"path": "production"' in out


def test_writer_path_older_runs_the_older_mode(monkeypatch, capsys):
    calls = []
    code, out = _run_main(
        monkeypatch, capsys, writer={'grok-4.3': _path_writer('older')},
        args=['--writer-models', 'grok-4.3', '--writer-path', 'older']
        + _NO_OTHER_PARTS, calls=calls)
    assert code == 0
    assert [c[:2] for c in calls] == [('grok-4.3', 'older')]
    assert _report_json(out)['writer_path'] == 'older'
    assert 'WRITER_PATH older:' in out and 'WRITER_OLDER' not in out


def test_second_readers_off_reaches_the_production_run(monkeypatch, capsys):
    calls = []
    _run_main(
        monkeypatch, capsys, writer={'grok-4.3': _path_writer('production')},
        args=['--writer-models', 'grok-4.3', '--second-readers', 'off']
        + _NO_OTHER_PARTS, calls=calls)
    assert calls == [('grok-4.3', 'production', False)]


def test_writer_path_both_puts_production_in_the_deciding_slot(
        monkeypatch, capsys):
    calls = []
    code, out = _run_main(
        monkeypatch, capsys,
        writer={'grok-4.3': _path_writer('production')},
        writer_older={'grok-4.3': _path_writer('older')},
        args=['--writer-models', 'grok-4.3', '--writer-path', 'both']
        + _NO_OTHER_PARTS, calls=calls)
    assert code == 0
    assert [c[:2] for c in calls] == [('grok-4.3', 'production'),
                                      ('grok-4.3', 'older')]
    rep = _report_json(out)
    assert rep['writer_path'] == 'both'
    assert rep['writer']['grok-4.3']['path'] == 'production'
    assert rep['writer_older']['grok-4.3']['path'] == 'older'
    assert 'WRITER grok-4.3 {' in out and 'WRITER_OLDER grok-4.3 {' in out
    assert 'WRITER_PATH production:' in out and 'WRITER_PATH older:' in out


def test_a_failing_older_result_alone_does_not_fail_a_both_run(
        monkeypatch, capsys):
    code, out = _run_main(
        monkeypatch, capsys,
        writer={'grok-4.3': _path_writer('production')},
        writer_older={'grok-4.3': _path_writer('older', False, 3)},
        args=['--writer-models', 'grok-4.3', '--writer-path', 'both']
        + _NO_OTHER_PARTS)
    assert code == 0
    assert 'BENCH PASSED' in out and 'BENCH FAILED' not in out
    assert 'WRITER_OLDER grok-4.3' in out


def test_a_failing_production_result_fails_a_both_run(monkeypatch, capsys):
    code, out = _run_main(
        monkeypatch, capsys,
        writer={'grok-4.3': _path_writer('production', False, 2)},
        writer_older={'grok-4.3': _path_writer('older')},
        args=['--writer-models', 'grok-4.3', '--writer-path', 'both']
        + _NO_OTHER_PARTS)
    assert code == 1
    assert '[candidate] writer grok-4.3 [production path; ' + LABEL + ']' in out


def test_the_failure_line_names_the_path():
    prod = _path_writer('production', False, 3)
    older = _path_writer('older', False, 3)
    out = bench.evaluate(_report(writer={'grok-4.3': prod}))
    assert out[0].startswith('writer grok-4.3 [production path; ' + LABEL
                             + ']: 1 of 3 runs failed (3 checklist items missed in total')
    out = bench.evaluate(_report(writer={'grok-4.3': older}))
    assert out[0].startswith('writer grok-4.3 [older path; ' + LABEL
                             + ']: 1 of 3 runs failed')
    out = bench.evaluate(_report(writer={'grok-4.3': _writer(False, 3)},
                                 writer_path='older'))
    assert '[older path; ' + LABEL + ']' in out[0]


def test_a_run_that_was_not_faithful_says_so_in_the_failure_line():
    res = _path_writer('production')
    res['runs'][1]['pass'] = False
    res['runs'][1]['problems'] = ['a checker client could not be built for '
                                  'the date_second_read step (RuntimeError), '
                                  'so that second reader did not run']
    res['pass_all'] = False
    out = bench.evaluate(_report(writer={'grok-4.3': res}))
    assert len(out) == 1
    assert out[0].startswith('writer grok-4.3 [production path; ' + LABEL
                            + ']: 1 of 3')
    assert ('; the run was not a faithful production-path run: a checker '
            'client could not be built') in out[0]


def test_the_older_comparison_never_produces_a_failure():
    rep = _report(writer={'grok-4.3': _path_writer('production')},
                  writer_older={'grok-4.3': _path_writer('older', False, 3)})
    assert bench.evaluate(rep) == []


def test_history_prints_the_saved_runs_with_their_path_and_checklist(
        monkeypatch, capsys):
    monkeypatch.setattr(bench.llm_client, 'oneshot_xai_enabled',
                        lambda: False)
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    assert bench.main(['--history']) == 0
    out = capsys.readouterr().out
    lines = [x for x in out.splitlines() if x.startswith('HISTORY ')]
    assert len(lines) == 4
    assert all('path=older checklist=aug23' in x for x in lines)
    assert any(x.startswith('HISTORY 2026-12-01 ') and 'grok-4.6: passed 0 '
                           'of 3, missed per run [3, 3, 3], 117.1s avg, '
                           '$0.2019 list' in x for x in lines)
    assert any('46901430112' in x and 'grok-4.3' in x
               and 'missed per run [3, 3, 2]' in x for x in lines)
    assert 'WRITER' not in out and 'THIS RUN' not in out


def test_a_missing_history_file_is_one_line_and_never_a_failure(
        monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(bench, 'HISTORY_PATH', str(tmp_path / 'nope.json'))
    assert bench.main(['--history']) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1 and lines[0].startswith('HISTORY unavailable')
    bad = tmp_path / 'bad.json'
    bad.write_text('{not json')
    monkeypatch.setattr(bench, 'HISTORY_PATH', str(bad))
    assert bench.saved_history_lines()[0].startswith('HISTORY unavailable')
    code, out = _run_main(
        monkeypatch, capsys, writer={'grok-4.3': _path_writer('production')},
        args=['--writer-models', 'grok-4.3'] + _NO_OTHER_PARTS)
    assert code == 0 and 'HISTORY unavailable' in out


def test_a_writer_run_prints_this_run_beside_the_history(monkeypatch,
                                                         capsys):
    prod = _path_writer('production', seconds_avg=41.2, list_usd=0.0612,
                        second_reader_usage={'list_usd': 0.0123})
    older = _path_writer('older', seconds_avg=20.0, list_usd=0.0217)
    code, out = _run_main(
        monkeypatch, capsys, writer={'grok-4.3': prod},
        writer_older={'grok-4.3': older},
        args=['--writer-models', 'grok-4.3', '--writer-path', 'both']
        + _NO_OTHER_PARTS)
    assert code == 0
    lines = out.splitlines()
    assert sum(1 for x in lines if x.startswith('HISTORY ')) == 4
    this = [x for x in lines if x.startswith('THIS RUN ')]
    assert this == [
        'THIS RUN path=production checklist=dec2026 grok-4.3: passed 3 of 3, '
        'missed per run [0, 0, 0], 41.2s avg, $0.0612 list, second readers '
        '$0.0123, settings: ' + LABEL,
        'THIS RUN path=older checklist=dec2026 grok-4.3: passed 3 of 3, '
        'missed per run [0, 0, 0], 20.0s avg, $0.0217 list, settings: '
        + LABEL]
    last_history = max(i for i, x in enumerate(lines)
                       if x.startswith('HISTORY '))
    first_this = min(i for i, x in enumerate(lines)
                     if x.startswith('THIS RUN '))
    last_writer = max(i for i, x in enumerate(lines)
                      if x.startswith('WRITER')
                      and not x.startswith('WRITER_SETTINGS'))
    assert last_writer < last_history < first_this


def test_second_reader_cost_unknown_is_said_not_shown_as_zero(monkeypatch,
                                                              capsys):
    prod = _path_writer('production', seconds_avg=1.0, list_usd=0.01,
                        second_reader_usage={'list_usd': None})
    _code, out = _run_main(
        monkeypatch, capsys, writer={'grok-4.3': prod},
        args=['--writer-models', 'grok-4.3'] + _NO_OTHER_PARTS)
    line = next(x for x in out.splitlines() if x.startswith('THIS RUN '))
    assert line.endswith(', second readers cost unknown, settings: ' + LABEL)


def test_the_step_summary_carries_the_writer_history(monkeypatch, tmp_path):
    summary = tmp_path / 'summary.md'
    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(summary))
    rep = _report(writer={'grok-4.3': _path_writer(
        'production', seconds_avg=1.0, list_usd=0.01,
        second_reader_usage={'list_usd': 0.001})})
    bench._write_step_summary(rep, [])
    text = summary.read_text()
    assert '### Writer history' in text
    assert text.count('- HISTORY ') == 4
    assert '- THIS RUN path=production checklist=dec2026 grok-4.3' in text
    summary.write_text('')
    bench._write_step_summary(_report(), [])
    assert 'Writer history' not in summary.read_text()


def test_record_flags_writes_the_record_and_needs_no_key(monkeypatch, capsys,
                                                         tmp_path):
    import writer_path_bench as wpb
    saved = tmp_path / 'flags_page.json'
    saved.write_text(json.dumps({'flags': {
        'A_BOOL': {'set': True, 'on': True, 'effective': True},
        'AN_ENUM': {'set': True, 'value': 'shadow', 'allowed': ['off', 'shadow']},
        'A_LIST': {'set': True, 'count': 2, 'effective': True},
        'NOT_SET': {'set': False, 'on': False},
    }}))
    target = tmp_path / 'production_flags.json'
    monkeypatch.setattr(wpb, 'FLAGS_RECORD_PATH', str(target))
    monkeypatch.setattr(bench.llm_client, 'oneshot_xai_enabled',
                        lambda: False)
    code = bench.main(['--record-flags', str(saved), '--recorded-by',
                       'Alix, Dec 3 2026'])
    out = capsys.readouterr().out
    assert code == 0
    rec = json.loads(target.read_text())
    assert rec['recorded_by'] == 'Alix, Dec 3 2026'
    assert rec['values'] == {'A_BOOL': '1', 'AN_ENUM': 'shadow'}
    assert list(rec['not_recordable']) == ['A_LIST']
    assert rec['unset'] == ['NOT_SET']
    assert '2 value(s)' in out and 'A_LIST' in out
    assert 'shadow' not in out


def test_record_flags_needs_to_know_who_recorded(monkeypatch, tmp_path):
    saved = tmp_path / 'flags_page.json'
    saved.write_text('{"flags": {}}')
    with pytest.raises(SystemExit) as exc:
        bench.main(['--record-flags', str(saved)])
    assert exc.value.code == 2


def test_record_flags_on_an_unreadable_file_is_exit_two(capsys, tmp_path):
    code = bench.main(['--record-flags', str(tmp_path / 'missing.json'),
                       '--recorded-by', 'me'])
    assert code == 2
    assert 'could not record the flags' in capsys.readouterr().out


# ---------------------------------------------------------------------------
# bench_writer on both paths, with fake clients
# ---------------------------------------------------------------------------

@pytest.fixture
def offline_production(monkeypatch):
    """The production path with a fake writer and a fake checker: no network,
    and the switches the shared test setup turns off at their code defaults."""
    import socket
    import test_writer_path_bench as twp
    attempts = []

    def refuse(self, address, *a, **k):
        attempts.append(address)
        raise OSError('the network is blocked in this test')

    monkeypatch.setattr(socket.socket, 'connect', refuse)
    for name in twp.SUITE_SWITCHES:
        monkeypatch.delenv(name, raising=False)
    state = twp.CheckerState()

    def build(*_a, **_k):
        state.builds += 1
        return twp.FakeChecker(state)

    for name in ('make_check_client', 'make_openai_check_client',
                 'make_anthropic_check_client'):
        monkeypatch.setattr(bench.llm_client, name, build)
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    yield twp
    assert attempts == []


def _use_writer(monkeypatch, writer):
    monkeypatch.setattr(bench.llm_client, 'make_client', lambda **kw: writer)


RUN_FIELDS = {
    'run', 'path', 'kid_match', 'pass', 'keep_missed', 'keep_missed_items',
    'keep_of', 'keep_missed_before_revision', 'keep_missed_items_before_revision',
    'junk_hits', 'builds_ok', 'n_events', 'n_actions', 'n_events_engine',
    'n_actions_engine', 'todos_not_printed', 'hidden_rows',
    'second_readers', 'problems', 'error', 'engine_log_tags', 'settings'}


def test_bench_writer_on_the_production_path_reports_the_run_fields(
        monkeypatch, offline_production):
    twp = offline_production
    _use_writer(monkeypatch, twp.FakeWriter(twp.writer_payload()))
    out = bench.bench_writer('grok-4.3', runs=2, path='production')
    assert out['path'] == 'production' and out['pass_all'] is True
    assert len(out['runs']) == 2
    run = out['runs'][0]
    assert set(run) == RUN_FIELDS
    assert run['path'] == 'production' and run['pass'] is True
    assert run['keep_missed'] == 0 and run['keep_of'] == 10
    assert run['keep_missed_items'] == []
    assert run['keep_missed_before_revision'] == 2
    assert run['junk_hits'] == 0 and run['builds_ok'] is True
    assert (run['n_events'], run['n_actions']) == (5, 6)
    assert (run['n_events_engine'], run['n_actions_engine']) == (5, 6)
    assert run['todos_not_printed'] == 0 and run['hidden_rows'] == 0
    assert run['problems'] == [] and run['error'] is None
    assert run['engine_log_tags'].get('[date-second-read]', 0) > 0
    readers = run['second_readers']
    assert 'calls' not in readers and readers['enabled'] is True
    assert readers['usage']['calls'] >= 2
    assert out['path_report']['one_brain'] is True
    assert out['path_report']['flags'] == LABEL
    usage = out['second_reader_usage']
    assert usage['calls'] >= 4 and usage['errors'] == 0
    assert usage['list_usd'] is None
    assert usage['served_models'] == ['fake-checker']
    assert out['calls'] == 2   # the writer's own calls only, one per run
    assert out['served_models'] == ['fake-writer']


def test_the_production_path_checklist_miss_is_labelled(monkeypatch,
                                                         offline_production):
    twp = offline_production
    _use_writer(monkeypatch, twp.FakeWriter(
        twp.writer_payload(rsvp_deadline='2026-09-08')))
    out = bench.bench_writer('grok-4.3', runs=1, path='production')
    run = out['runs'][0]
    assert out['pass_all'] is False and run['pass'] is False
    assert run['keep_missed'] == 1
    assert 'must be undated' in run['keep_missed_items'][0]
    assert run['keep_missed_before_revision'] == 1
    assert 'must be undated' not in run['keep_missed_items_before_revision'][0]
    failures = bench.evaluate({'writer': {'grok-4.3': out}})
    assert failures[0].startswith(
        'writer grok-4.3 [production path; ' + LABEL + ']: 1 of 1')


def test_a_production_run_with_a_down_second_reader_cannot_pass(
        monkeypatch, offline_production):
    twp = offline_production

    def no_key(*_a, **_k):
        raise RuntimeError('no key')
    for name in ('make_check_client', 'make_openai_check_client',
                 'make_anthropic_check_client'):
        monkeypatch.setattr(bench.llm_client, name, no_key)
    _use_writer(monkeypatch, twp.FakeWriter(twp.writer_payload()))
    out = bench.bench_writer('grok-4.3', runs=1, path='production')
    run = out['runs'][0]
    assert run['keep_missed'] == 0 and run['problems']
    assert run['pass'] is False and out['pass_all'] is False
    failures = bench.evaluate({'writer': {'grok-4.3': out}})
    assert '; the run was not a faithful production-path run: ' in failures[0]


def test_second_readers_off_leaves_no_second_reader_cost(
        monkeypatch, offline_production):
    twp = offline_production
    _use_writer(monkeypatch, twp.FakeWriter(twp.writer_payload()))
    out = bench.bench_writer('grok-4.3', runs=1, path='production',
                             second_readers=False)
    assert out['pass_all'] is True
    assert out['runs'][0]['second_readers']['enabled'] is False
    assert out['second_reader_usage']['calls'] == 0
    assert out['second_reader_usage']['list_usd'] == 0.0


def test_the_second_reader_list_price_is_summed_per_served_model(
        monkeypatch, offline_production):
    twp = offline_production
    _use_writer(monkeypatch, twp.FakeWriter(twp.writer_payload()))
    priced = {'fake-checker': (1.0, 2.0)}
    monkeypatch.setattr(
        bench.llm_pricing, 'estimate_usd',
        lambda model, i, o, c=0, *a, **k: (
            None if model not in priced else
            (i * priced[model][0] + o * priced[model][1]) / 1e6))
    out = bench.bench_writer('grok-4.3', runs=1, path='production')
    usage = out['second_reader_usage']
    expected = round((usage['input_tokens'] * 1.0
                      + usage['output_tokens'] * 2.0) / 1e6, 4)
    assert usage['list_usd'] == expected and expected > 0


def test_no_letter_text_reaches_the_production_bench_output(
        monkeypatch, offline_production):
    twp = offline_production
    payload = twp.writer_payload()
    for row in payload['events']:
        row['title'] += ' ' + twp.MARKER
        row['description'] += ' ' + twp.MARKER
    for row in payload['action_items']:
        row['task'] += ' ' + twp.MARKER
        row['description'] = twp.MARKER
    _use_writer(monkeypatch, twp.FakeWriter(payload))
    out = bench.bench_writer('grok-4.3', runs=1, path='production')
    text = json.dumps(out)
    assert twp.MARKER not in text
    assert 'Magnus' not in text and 'Picnic' not in text


def test_show_engine_log_is_off_by_default_and_reaches_the_production_run(
        monkeypatch, capsys):
    shows = []
    _run_main(
        monkeypatch, capsys, writer={'grok-4.3': _path_writer('production')},
        args=['--writer-models', 'grok-4.3'] + _NO_OTHER_PARTS, shows=shows)
    assert shows == [False]
    _run_main(
        monkeypatch, capsys, writer={'grok-4.3': _path_writer('production')},
        args=['--writer-models', 'grok-4.3', '--show-engine-log']
        + _NO_OTHER_PARTS, shows=shows)
    assert shows == [False, True]


def test_the_production_bench_prints_no_letter_text_to_the_log(
        monkeypatch, capsys, offline_production):
    twp = offline_production
    _use_writer(monkeypatch, twp.FakeWriter(twp.marker_payload()))
    out = bench.bench_writer('grok-4.3', runs=1, path='production')
    seen = capsys.readouterr()
    assert twp.MARKER not in json.dumps(out)
    assert twp.MARKER not in seen.out and twp.MARKER not in seen.err
    assert out['runs'][0]['engine_log_tags']
    _use_writer(monkeypatch, twp.FakeWriter(twp.marker_payload()))
    bench.bench_writer('grok-4.3', runs=1, path='production',
                       show_engine_log=True)
    shown = capsys.readouterr().out
    assert shown.startswith('ENGINE LOG: ') and twp.MARKER in shown


def test_the_older_path_output_is_unchanged_except_for_the_path_keys(
        monkeypatch):
    import oneshot_xai_compare as cmp
    letter = {
        'events': [
            {'title': 'Empire Baseball practice', 'date': '2026-09-02',
             'child': 'Jack'}],
        'action_items': [
            {'task': 'RSVP for the Welcome Picnic', 'child': 'Lucie'}],
        '_actions_before_cap': 6,
    }
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setattr(bench.llm_client, 'make_client',
                        lambda **kw: types.SimpleNamespace(
                            messages=types.SimpleNamespace()))
    monkeypatch.setattr(cmp, '_run_brief',
                        lambda emails, client: dict(letter))
    out = bench.bench_writer('grok-4.3', runs=1, path='older')
    assert out['path'] == 'older'
    assert set(out['runs'][0]) == {
        'run', 'path', 'settings', 'kid_match', 'pass', 'keep_missed',
        'keep_missed_items', 'keep_of', 'keep_missed_before_revision',
        'keep_missed_items_before_revision', 'junk_hits', 'builds_ok',
        'n_events', 'n_actions', 'n_actions_before_cap', 'error'}
    assert 'path_report' not in out and 'second_reader_usage' not in out
    default = bench.bench_writer('grok-4.3', runs=1)
    assert default['path'] == 'older' and default['runs'][0]['path'] == 'older'


def test_an_unknown_writer_path_is_refused():
    with pytest.raises(ValueError):
        bench.bench_writer('grok-4.3', runs=1, path='newest')


# ---------------------------------------------------------------------------
# which kid rule scored a run
# ---------------------------------------------------------------------------

PRODUCTION_RULE_LINE = (
    'WRITER_KID_RULE production: a kid tag must be exactly the child the '
    'answer key names; a combined tag such as Jack & Lucie fails a '
    'one-child row')
OLDER_RULE_LINE = (
    'WRITER_KID_RULE older: a combined tag such as Jack & Lucie counts for '
    'either child (the rule the earlier runs were scored with)')


def test_bench_writer_production_says_the_exact_rule_scored_it(
        monkeypatch, offline_production):
    twp = offline_production
    _use_writer(monkeypatch, twp.FakeWriter(twp.writer_payload()))
    out = bench.bench_writer('grok-4.3', runs=2, path='production')
    assert out['kid_match'] == 'exact'
    assert [r['kid_match'] for r in out['runs']] == ['exact', 'exact']
    assert out['pass_all'] is True


def _gold_older_letter(picnic_child='Lucie'):
    return {
        'events': [
            {'title': 'Empire Baseball practice', 'date': '2026-09-02',
             'child': 'Jack'},
            {'title': 'Welcome Picnic', 'date': '2026-09-08',
             'child': picnic_child},
            {'title': 'Pre-K Orientation', 'date': '2026-09-09',
             'child': 'Lucie'},
            {'title': 'First day of school', 'date': '2026-09-10',
             'child': 'Jack'},
            {'title': 'Chess lessons begin', 'date': '2026-09-10',
             'child': 'Jack'}],
        'action_items': [
            {'task': 'Upload OTC form to Magnus', 'child': 'Jack'},
            {'task': 'Upload immunization records to Magnus',
             'child': 'Lucie'},
            {'task': 'RSVP for the Welcome Picnic', 'child': 'Lucie'},
            {'task': 'Register for Soccer Stars', 'child': 'Jack'},
            {'task': 'Sign the Handbook Attestation', 'child': 'Lucie'}],
        '_actions_before_cap': 5,
    }


def test_the_older_path_keeps_the_lenient_kid_rule(monkeypatch):
    """Reproducibility of the older mode: a letter whose picnic event is
    tagged 'Jack & Lucie' still passes that row there, and says which rule
    scored it. The same letter through the exact rule misses the row."""
    import oneshot_xai_compare as cmp
    letter = _gold_older_letter(picnic_child='Jack & Lucie')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setattr(bench.llm_client, 'make_client',
                        lambda **kw: types.SimpleNamespace(
                            messages=types.SimpleNamespace()))
    monkeypatch.setattr(cmp, '_run_brief',
                        lambda emails, client: dict(letter))
    out = bench.bench_writer('grok-4.3', runs=1, path='older')
    assert out['kid_match'] == 'combined label counts'
    run = out['runs'][0]
    assert run['kid_match'] == 'combined label counts'
    assert run['pass'] is True and run['keep_missed'] == 0
    exact = cmp.summarize_run(letter, exact_kid=True)
    assert exact['pass'] is False
    assert [m['needles'] for m in exact['keep']['missed']] == [('picnic',)]
    assert 'Jack & Lucie' in exact['keep']['missed'][0]['why']


def test_the_older_path_kid_rule_is_on_an_errored_run_too(monkeypatch):
    import oneshot_xai_compare as cmp

    def boom(emails, client):
        raise RuntimeError('writer down')

    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setattr(bench.llm_client, 'make_client',
                        lambda **kw: types.SimpleNamespace(
                            messages=types.SimpleNamespace()))
    monkeypatch.setattr(cmp, '_run_brief', boom)
    out = bench.bench_writer('grok-4.3', runs=1, path='older')
    assert out['runs'][0]['kid_match'] == 'combined label counts'
    assert out['runs'][0]['pass'] is False


def test_main_prints_both_kid_rule_lines_for_both_paths(monkeypatch, capsys):
    code, out = _run_main(
        monkeypatch, capsys,
        writer={'grok-4.3': _path_writer('production')},
        writer_older={'grok-4.3': _path_writer('older')},
        args=['--writer-models', 'grok-4.3', '--writer-path', 'both']
        + _NO_OTHER_PARTS)
    assert code == 0
    assert PRODUCTION_RULE_LINE in out.splitlines()
    assert OLDER_RULE_LINE in out.splitlines()
    assert out.count('WRITER_KID_RULE') == 2


def test_main_prints_only_the_production_kid_rule_by_default(
        monkeypatch, capsys):
    code, out = _run_main(
        monkeypatch, capsys, writer={'grok-4.3': _path_writer('production')},
        args=['--writer-models', 'grok-4.3'] + _NO_OTHER_PARTS)
    assert code == 0
    assert PRODUCTION_RULE_LINE in out.splitlines()
    assert 'WRITER_KID_RULE older' not in out


def test_main_prints_only_the_older_kid_rule_for_the_older_path(
        monkeypatch, capsys):
    code, out = _run_main(
        monkeypatch, capsys, writer={'grok-4.3': _path_writer('older')},
        args=['--writer-models', 'grok-4.3', '--writer-path', 'older']
        + _NO_OTHER_PARTS)
    assert code == 0
    assert OLDER_RULE_LINE in out.splitlines()
    assert 'WRITER_KID_RULE production' not in out


def test_the_kid_rule_lines_have_no_em_dash():
    assert '\u2014' not in PRODUCTION_RULE_LINE + OLDER_RULE_LINE


# ---------------------------------------------------------------------------
# the label on every writer result a person reads
# ---------------------------------------------------------------------------

NOTE = ('The switches ran at the values written in the code (plus the '
        'one-brain switch and the safety switches the benchmark forces, and '
        "anything the run's own environment sets), not the values the live "
        'site runs with, because '
        'tests/fixtures/writer_bench/production_flags.json has not been '
        'filled from a saved copy of the live admin flags page '
        '(model_cost_bench.py --record-flags).')


@pytest.fixture
def recorded_flags(monkeypatch, tmp_path):
    import writer_path_bench as wpb
    rec = wpb.empty_flags_record()
    rec.update({'recorded_by': 'Alix, Dec 14', 'recorded_at': 'Dec 14',
                'values': {'DATE_SECOND_READ': 'act'}})
    target = tmp_path / 'recorded_flags.json'
    wpb.write_flags_record(rec, str(target))
    monkeypatch.setattr(wpb, 'FLAGS_RECORD_PATH', str(target))
    return wpb.flags_label(rec)


def test_the_label_and_note_are_exact_and_empty_once_recorded():
    import writer_path_bench as wpb
    empty = wpb.empty_flags_record()
    assert wpb.NO_RECORD_LABEL == LABEL
    assert wpb.flags_label(empty) == LABEL
    assert wpb.settings_note(empty) == wpb.NO_RECORD_NOTE == NOTE
    recorded = dict(empty, recorded_by='x', recorded_at='y')
    assert wpb.settings_note(recorded) == ''
    assert LABEL not in wpb.flags_label(recorded)


def test_this_run_lines_carry_the_label_on_both_paths():
    rep = _report(writer={'grok-4.3': _path_writer('production')},
                  writer_older={'grok-4.3': _path_writer('older')})
    prod, older = bench.this_run_lines(rep)
    assert prod.endswith('settings: ' + LABEL)
    assert older.endswith('settings: ' + LABEL)


def test_a_writer_failure_line_names_the_label():
    out = bench.evaluate(_report(
        writer={'grok-4.3': _path_writer('production', False, 2)}))
    assert LABEL in out[0]


def test_the_step_summary_heading_labels_writer_results(monkeypatch,
                                                         tmp_path):
    summary = tmp_path / 'summary.md'
    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(summary))
    rep = _report(writer={'grok-4.3': _path_writer('production')})
    bench._write_step_summary(rep, [])
    lines = summary.read_text().splitlines()
    assert lines[0].startswith('## Cheaper-model bench: passed')
    assert lines[2] == '**Writer results: ' + LABEL + '.** ' + NOTE
    assert lines[4] == 'Every model that ran passed.'

    summary.write_text('')
    bench._write_step_summary(rep, ['writer grok-4.3 [production path; '
                                    + LABEL + ']: 1 of 3 runs failed'])
    lines = summary.read_text().splitlines()
    assert lines[2].startswith('**Writer results: ' + LABEL)
    assert lines[4].startswith('- writer grok-4.3')

    summary.write_text('')
    bench._write_step_summary(_report(ocr={'grok-4.3': _ocr()}), [])
    text = summary.read_text()
    assert 'Writer results' not in text and LABEL not in text


@pytest.mark.parametrize('passing', [True, False])
def test_main_prints_the_settings_line_beside_the_verdict(monkeypatch, capsys,
                                                         passing):
    code, out = _run_main(
        monkeypatch, capsys,
        writer={'grok-4.3': _path_writer('production', passing, 2)},
        args=['--writer-models', 'grok-4.3'] + _NO_OTHER_PARTS)
    lines = out.splitlines()
    want = 'WRITER_SETTINGS ' + LABEL + ': ' + NOTE
    assert lines.count(want) == 1
    verdict = next(i for i, x in enumerate(lines)
                   if x.startswith('BENCH '))
    assert lines.index(want) == verdict - 1
    assert code == (0 if passing else 1)
    assert lines[verdict].startswith(
        'BENCH PASSED' if passing else 'BENCH FAILED')


def test_main_prints_no_settings_line_without_writer_results(monkeypatch,
                                                              capsys):
    code, out = _run_main(
        monkeypatch, capsys, ocr={'grok-4.3': _ocr()},
        args=['--writer-models', 'none', '--ocr-models', 'grok-4.3',
              '--checker-models', 'none'])
    assert code == 0 and 'WRITER_SETTINGS' not in out


def test_every_run_and_result_of_both_paths_carry_the_settings(
        monkeypatch, offline_production):
    twp = offline_production
    _use_writer(monkeypatch, twp.FakeWriter(twp.writer_payload()))
    prod = bench.bench_writer('grok-4.3', runs=2, path='production')
    assert prod['settings'] == LABEL
    assert [r['settings'] for r in prod['runs']] == [LABEL, LABEL]

    import oneshot_xai_compare as cmp

    def boom(emails, client):
        raise RuntimeError('writer down')
    monkeypatch.setattr(cmp, '_run_brief', boom)
    older = bench.bench_writer('grok-4.3', runs=2, path='older')
    assert older['settings'] == LABEL
    assert [r['settings'] for r in older['runs']] == [LABEL, LABEL]
    assert all(r['error'] for r in older['runs'])


def test_a_recorded_flags_file_changes_only_the_production_wording(
        monkeypatch, capsys, tmp_path, recorded_flags):
    assert LABEL not in recorded_flags
    prod = _path_writer('production', settings=recorded_flags)
    older = _path_writer('older')
    rep = _report(writer={'grok-4.3': prod},
                  writer_older={'grok-4.3': older})
    prod_line, older_line = bench.this_run_lines(rep)
    assert prod_line.endswith('settings: ' + recorded_flags)
    assert LABEL not in prod_line
    assert older_line.endswith('settings: ' + LABEL)

    summary = tmp_path / 'summary.md'
    monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(summary))
    bench._write_step_summary(_report(writer={'grok-4.3': prod}), [])
    heading = summary.read_text().splitlines()[2]
    assert heading == 'Writer results: ' + recorded_flags + '.'
    assert LABEL not in heading

    code, out = _run_main(
        monkeypatch, capsys, writer={'grok-4.3': prod},
        args=['--writer-models', 'grok-4.3'] + _NO_OTHER_PARTS)
    assert code == 0
    line = next(x for x in out.splitlines()
                if x.startswith('WRITER_SETTINGS'))
    assert line == 'WRITER_SETTINGS ' + recorded_flags
    assert LABEL not in line


def test_a_recorded_production_run_reads_the_label_from_the_record(
        monkeypatch, offline_production, recorded_flags):
    twp = offline_production
    _use_writer(monkeypatch, twp.FakeWriter(twp.writer_payload()))
    out = bench.bench_writer('grok-4.3', runs=1, path='production')
    assert out['settings'] == recorded_flags
    assert out['runs'][0]['settings'] == recorded_flags
    assert out['path_report']['flags'] == recorded_flags
    assert LABEL not in bench.this_run_lines({'writer': {'grok-4.3': out}})[0]


def test_the_step_summary_and_settings_line_name_each_path_when_they_differ(
        monkeypatch, capsys, tmp_path, recorded_flags):
    prod = _path_writer('production', settings=recorded_flags)
    code, out = _run_main(
        monkeypatch, capsys, writer={'grok-4.3': prod},
        writer_older={'grok-4.3': _path_writer('older')},
        args=['--writer-models', 'grok-4.3', '--writer-path', 'both']
        + _NO_OTHER_PARTS)
    line = next(x for x in out.splitlines()
                if x.startswith('WRITER_SETTINGS'))
    assert line == ('WRITER_SETTINGS older path: ' + LABEL
                    + '; production path: ' + recorded_flags)
