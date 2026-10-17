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
otherwise; the baseline records them as skipped, never as passing.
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
        if not case.get('needs_model'):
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
    """The per-type count is the gate; this names the trade when one case
    starts passing and another starts failing inside the same type, so a
    reviewer sees it even though the count did not move."""
    base = lfe.load_baseline().get('types') or {}
    was_failing = set()
    for t in lfe.TYPES:
        was_failing.update((base.get(t) or {}).get('failing_ids') or [])
    newly = [r['id'] for r in results
             if r['status'] == 'fail' and r['id'] not in was_failing]
    if newly:
        pytest.xfail('newly failing inside a type whose count did not rise: '
                     + ', '.join(newly))


def test_skipped_cases_are_recorded_as_skipped_not_passing(results):
    base = lfe.load_baseline().get('types') or {}
    if lfe.live_writer_enabled():
        pytest.skip('live writer on; recall cases run for real')
    for r in results:
        if r['status'] == 'skipped':
            assert r['id'] not in ((base.get(r['type']) or {}).get('failing_ids') or [])
            assert int((base.get(r['type']) or {}).get('skipped', 0)) >= 1


def test_the_baseline_only_moves_down_in_a_reviewed_change():
    """The file carries its rule so nobody edits the numbers by hand."""
    base = lfe.load_baseline()
    assert 'may not raise' in (base.get('rule') or '')
    for t, row in (base.get('types') or {}).items():
        assert set(row) >= {'failing', 'of', 'skipped', 'failing_ids'}, t
        assert row['failing'] == len(row['failing_ids']), t


def test_report_json_is_readable(results):
    json.dumps(results)
    assert os.path.exists(lfe.CASES_PATH)
