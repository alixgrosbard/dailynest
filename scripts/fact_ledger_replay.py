"""Run the fact change ledger over the letter facts fixture.

For every case in ``tests/fixtures/letter_facts/cases.json`` this builds the
letter the way ``letter_facts_eval`` does (real one-brain build with the
case's canned writer rows, real renderer, temp database, no network), with
``FACT_CHANGE_LEDGER=1``, and prints which step changed which fact.

    python scripts/fact_ledger_replay.py            # every case
    python scripts/fact_ledger_replay.py CASE_ID    # one case
    python scripts/fact_ledger_replay.py --json     # the raw ledgers

Shadow artifacts land in a temporary folder that is deleted afterwards;
nothing is sent and no real database is touched. The first step ("writer")
lists every row the canned writer produced; it is printed as a count, not
row by row, because it is the starting point, not a change.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
from unittest.mock import patch

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)


def replay(case):
    import fact_change_ledger
    import letter_facts_eval
    with tempfile.TemporaryDirectory(prefix='fact-ledger-') as tmp, \
            patch.dict(os.environ, {fact_change_ledger.FLAG: '1'}), \
            patch('report_store.configured', lambda: False), \
            patch('oneshot_digest.shadow_artifact_dir', lambda: tmp):
        fact_change_ledger._last[:] = []
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                out = letter_facts_eval.build_case(case)
        except Exception as e:  # noqa: BLE001
            return {'error': repr(e)}, None
        return out, fact_change_ledger.last()


def main(argv):
    import letter_facts_eval
    as_json = '--json' in argv
    ids = [a for a in argv if not a.startswith('--')]
    cases = letter_facts_eval.load_cases()
    if ids:
        cases = [c for c in cases if c['id'] in ids]
    dump = {}
    if not as_json:
        import fact_change_ledger
        print(fact_change_ledger.PARTIAL_NOTE)
    for case in cases:
        if case.get('needs_model') and not letter_facts_eval.live_writer_enabled():
            print(f"\n== {case['id']} ({case['type']}): skipped, needs a real writer")
            continue
        out, led = replay(case)
        if as_json:
            dump[case['id']] = led.as_dict() if led else None
            continue
        err = (out or {}).get('error') or ''
        print(f"\n== {case['id']} ({case['type']})"
              + (f"  build ended: {err}" if err else ''))
        if led is None:
            print('   no ledger recorded')
            continue
        for s in led.steps:
            if s['step'] == 'writer':
                print(f"   writer: {s['rows']} rows")
                continue
            for ch in s['changes']:
                if ch['change'] in ('changed', 'replaced'):
                    what = '; '.join(f'{f}: {a!r} -> {b!r}'
                                     for f, (a, b) in ch['fields'].items())
                    if ch['change'] == 'replaced':
                        what = (f"replaces {ch.get('replaces')} (same words, "
                                f"different email)"
                                + (f'; {what}' if what else ''))
                else:
                    what = ch['change']
                print(f"   {s['step']}: {ch['row']} {ch['label']}: {what}")
    if as_json:
        print(json.dumps(dump, indent=1, default=str))


if __name__ == '__main__':
    main(sys.argv[1:])
