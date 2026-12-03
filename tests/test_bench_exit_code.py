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
              args=()):
    monkeypatch.setattr(bench.llm_client, 'oneshot_xai_enabled', lambda: True)
    monkeypatch.setattr(bench, 'bench_writer',
                        lambda m, runs=3: (writer or {})[m])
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
