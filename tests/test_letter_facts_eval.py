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


def test_no_case_crashes_or_fails_to_build(results):
    """A crash or a build error is never an ordinary failure (Astra, PR 665):
    in a type where every case already fails, a broken build path would
    leave the count unchanged and CI green. Any error fails the build,
    whatever the baseline says."""
    bad = lfe.errors(results)
    detail = []
    for r in bad:
        detail.append(f"  {r['id']} ({r['type']})")
        detail.extend(f'    - {f}' for f in r['failures'])
    assert not bad, ('cases that could not be graded:\n' + '\n'.join(detail))


def test_the_baseline_file_is_not_worse_than_the_copy_on_main():
    """The committed baseline may only move down. Regenerating the file
    after a regression and committing it must not pass CI (Astra, PR 665),
    so the file is compared with main's copy, type by type. On a checkout
    with no reachable main, or before the file first lands on main, there
    is nothing to compare and the per-run check above still applies."""
    on_main = lfe.baseline_on_main()
    if not on_main:
        pytest.skip('no baseline on main to compare with')
    worse = lfe.baseline_regressions(lfe.load_baseline(), on_main)
    assert not worse, (
        'the committed baseline allows more failures than the copy on main: '
        + '; '.join(worse))


def test_the_baseline_command_refuses_to_raise_a_count(tmp_path, monkeypatch):
    """The command itself will not save a higher count without an explicit
    override, and never saves while a case errored."""
    monkeypatch.setattr(lfe, 'BASELINE_PATH', str(tmp_path / 'baseline.json'))
    monkeypatch.setattr(lfe, 'FIXTURE_DIR', str(tmp_path))
    ok = [{'id': 'a', 'type': 'wrong_date', 'status': 'fail', 'failures': ['x'], 'rows': []}]
    lfe.write_baseline(ok)
    worse = ok + [{'id': 'b', 'type': 'wrong_date', 'status': 'fail',
                   'failures': ['y'], 'rows': []}]
    with pytest.raises(RuntimeError, match='refusing to raise'):
        lfe.write_baseline(worse)
    with pytest.raises(RuntimeError, match='errors'):
        lfe.write_baseline(ok + [{'id': 'c', 'type': 'repeat', 'status': 'error',
                                  'failures': ['crashed'], 'rows': []}])
    assert lfe.load_baseline()['types']['wrong_date']['failing'] == 1
    # The override exists for a local rebuild of the set; CI still compares
    # the committed file with main's copy.
    lfe.write_baseline(worse, allow_worse=True)
    assert lfe.load_baseline()['types']['wrong_date']['failing'] == 2


def test_a_crash_is_reported_as_an_error_not_a_failure(monkeypatch):
    def boom(_case):
        raise RuntimeError('harness broke')
    monkeypatch.setattr(lfe, 'build_case', boom)
    r = lfe.run_case({'id': 'x', 'type': 'wrong_date', 'writer': {}, 'emails': [],
                      'expect': [], 'letter_day': '2026-10-16'})
    assert r['status'] == 'error'
    assert lfe.counts([r])['wrong_date']['errors'] == 1
    assert lfe.counts([r])['wrong_date']['failing'] == 0
    assert lfe.errors([r]) == [r]


_FAIL_CLOSED_CASE = {'id': 'x', 'type': 'cross_account', 'writer': {},
                     'emails': [], 'expect': [], 'letter_day': '2026-10-16',
                     'fail_closed_ok': True}


def test_only_the_structured_account_isolation_refusal_passes_a_fail_closed_case(monkeypatch):
    """Astra, round 2: a case marked fail_closed_ok must not go green on
    just any returned error. Only the structured refusal, with no letter
    output, is a pass; everything else stays an error."""
    refusal = {'error': 'row from another account', 'rows': [], 'html': '',
               'error_code': lfe.ACCOUNT_ISOLATION_REFUSAL}
    monkeypatch.setattr(lfe, 'build_case', lambda _c: dict(refusal))
    assert lfe.run_case(_FAIL_CLOSED_CASE)['status'] == 'pass'
    # The same refusal on a case that did not ask for it is an error.
    assert lfe.run_case(dict(_FAIL_CLOSED_CASE, fail_closed_ok=False))['status'] == 'error'


def test_an_unrelated_build_error_on_the_fail_closed_case_is_still_an_error(monkeypatch):
    monkeypatch.setattr(lfe, 'build_case',
                        lambda _c: {'error': 'writer returned nothing', 'rows': [],
                                    'html': '', 'error_code': ''})
    r = lfe.run_case(_FAIL_CLOSED_CASE)
    assert r['status'] == 'error'
    assert 'not the structured account-isolation refusal' in r['failures'][0]
    # A different structured code is not the privacy refusal either.
    monkeypatch.setattr(lfe, 'build_case',
                        lambda _c: {'error': 'quota', 'rows': [], 'html': '',
                                    'error_code': 'rate_limited'})
    assert lfe.run_case(_FAIL_CLOSED_CASE)['status'] == 'error'


def test_a_refusal_that_still_handed_back_rows_is_not_a_refusal(monkeypatch):
    monkeypatch.setattr(lfe, 'build_case',
                        lambda _c: {'error': 'refused', 'html': '',
                                    'error_code': lfe.ACCOUNT_ISOLATION_REFUSAL,
                                    'rows': [], 'rows_returned_with_error': 1})
    assert lfe.run_case(_FAIL_CLOSED_CASE)['status'] == 'error'
    monkeypatch.setattr(lfe, 'build_case',
                        lambda _c: {'error': 'refused', 'html': '<p>letter</p>',
                                    'error_code': lfe.ACCOUNT_ISOLATION_REFUSAL,
                                    'rows': []})
    assert lfe.run_case(_FAIL_CLOSED_CASE)['status'] == 'error'


def test_a_letter_that_prints_the_other_accounts_row_always_fails():
    """The real fixture, on today's code: the build does not refuse, the
    row prints, and the case is a FAIL (never a pass, never an error)."""
    case = next(c for c in lfe.load_cases()
                if c['id'] == 'a_row_from_another_mailbox_is_dropped')
    assert case.get('fail_closed_ok') is True
    r = lfe.run_case(case)
    assert r['status'] in ('fail', 'pass')
    if r['status'] == 'pass':
        # Only a structured refusal may pass this case; a pass with rows
        # printed would be the hole Astra named.
        assert r.get('note', '').startswith('build refused to send (account isolation)')
    else:
        assert any('Grandparents' in f for f in r['failures'])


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
