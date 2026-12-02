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


def _writer(passed=True, missed=0):
    runs = [{'run': i, 'pass': passed or i != 1,
             'keep_missed': 0 if passed or i != 1 else missed}
            for i in (1, 2, 3)]
    return {'runs': runs, 'pass_all': all(r['pass'] for r in runs),
            'errors': 0}


def _ocr(passed=True, missing=0, invented=0, errors=0):
    return {'pass_all': passed, 'missing_total': missing,
            'invented_total': invented, 'errors': errors}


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
    monkeypatch.setattr(bench, 'bench_ocr', lambda m, runs=2: (ocr or {})[m])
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
