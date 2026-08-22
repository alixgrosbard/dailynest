#!/usr/bin/env python3
"""Live Grok quality checks for Digest 2.0. Does not send customer mail.

Usage (in this session, after XAI_API_KEY is set):

    ONESHOT_XAI_ENABLED=1 python3 scripts/compare_oneshot_xai.py ping
    ONESHOT_XAI_ENABLED=1 python3 scripts/compare_oneshot_xai.py packs

Do not put the key in Render. Do not flip production. Tests only.
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_xai_compare as cmp  # noqa: E402


def _require_live():
    if not os.environ.get('XAI_API_KEY', '').strip():
        sys.exit('XAI_API_KEY is missing. Tests only — do not put this in Render.')
    os.environ['ONESHOT_XAI_ENABLED'] = '1'


def main(argv):
    cmd = (argv[1] if len(argv) > 1 else 'packs').strip().lower()
    _require_live()
    if cmd == 'ping':
        result = cmp.ping()
        print(json.dumps(result, indent=2))
        sys.exit(0 if result.get('ok') else 1)
    if cmd == 'packs':
        runs = int(os.environ.get('XAI_COMPARE_RUNS') or '3')
        report = cmp.run_all_live(runs=runs)
        print(cmp.report_text(report))
        print(json.dumps({
            'pass': report.get('pass'),
            'ping': report.get('ping'),
            'packs': [
                {'pack': p['pack'], 'pass': p['pass'],
                 'runs': [
                     {'run': r['run'], 'pass': r['pass'],
                      'missed': (r.get('keep') or {}).get('missed'),
                      'junk': (r.get('junk') or {}).get('hits'),
                      'error': r.get('error')}
                     for r in p.get('results') or []]}
                for p in report.get('packs') or []
            ],
        }, indent=2))
        sys.exit(0 if report.get('pass') else 1)
    sys.exit('usage: compare_oneshot_xai.py [ping|packs]')


if __name__ == '__main__':
    main(sys.argv)
