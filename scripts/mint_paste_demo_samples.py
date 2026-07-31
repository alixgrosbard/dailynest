#!/usr/bin/env python3
"""Mint the frozen fixtures behind the /try sample cards.

Runs each sample email in paste_demo_samples.SAMPLES through the REAL
parser (the same user-submitted path production uses) and prints the
fixture JSON. It does NOT write the file and it does NOT mark anything
verified — a human reads the rows first and decides whether they are good
enough to show a stranger.

    export ANTHROPIC_API_KEY=...
    python3 scripts/mint_paste_demo_samples.py            # all samples
    python3 scripts/mint_paste_demo_samples.py camp_week  # just one
    python3 scripts/mint_paste_demo_samples.py --write    # write the file

--write still leaves verified=false on every sample. Flipping that flag is
a deliberate human act: open paste_demo_fixtures.json, read the rows, set
"verified": true on the ones that are genuinely correct AND genuinely
impressive, and delete or replace the ones that are not.

If a sample parses badly, change the SAMPLE. Never edit the parsed output
by hand — the entire point is that the page shows real output we checked.

Costs one Claude call per sample.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import paste_demo          # noqa: E402
import paste_demo_samples  # noqa: E402


def _preview(key, fx, today_iso):
    """Render the fixture the way the page will, so the operator reads
    what the visitor would actually see — the email AND the rows, since a
    mismatch between them is the thing worth catching by eye."""
    parsed = fx.get('parsed') or {}
    sample = paste_demo_samples.SAMPLES_BY_KEY[key]
    shift = paste_demo_samples.week_shift_days(parsed, today_iso)
    rows = paste_demo.build_rows(
        paste_demo_samples.shift_parsed(parsed, shift), today_iso=today_iso)
    print(f"\n{'=' * 68}\n{key} — {len(rows)} row(s)\n{'=' * 68}")
    print(paste_demo_samples.concretize(sample, shift))
    print(f"\n--- becomes ---")
    if not rows:
        print("  NOTHING RENDERED. This sample cannot ship as-is.")
    for r in rows:
        print(f"  {r['date_label']:<16} {r['title']}"
              f"   [{r['kid']} · {r['kind_label']}]")
    # The drift check, by eye and by assertion: every row date must be a
    # date the email actually names.
    body = paste_demo_samples.body_dates(sample, shift)
    stray = sorted({r['date_iso'] for r in rows} - body)
    if stray:
        print(f"\n  !! ROW DATES NOT IN THE EMAIL: {stray}")
        print("     Do not freeze this until you understand why.")


def main():
    args = [a for a in sys.argv[1:]]
    write = '--write' in args
    only = next((a for a in args if not a.startswith('-')), None)

    if not os.environ.get('ANTHROPIC_API_KEY'):
        print("ANTHROPIC_API_KEY is not set. This script calls the real "
              "model on purpose; there is no offline mode.", file=sys.stderr)
        return 2

    from time_utils import today_iso as _today
    today = _today('America/New_York')

    out = paste_demo_samples.mint(only=only)
    for key, fx in out['samples'].items():
        _preview(key, fx, today)

    blob = json.dumps(out, indent=2, sort_keys=True) + '\n'
    if write:
        path = paste_demo_samples.FIXTURES_PATH
        if only and os.path.exists(path):
            # Minting one sample must not wipe the others.
            with open(path, encoding='utf-8') as f:
                existing = json.load(f)
            existing.setdefault('samples', {}).update(out['samples'])
            blob = json.dumps(existing, indent=2, sort_keys=True) + '\n'
        with open(path, 'w', encoding='utf-8') as f:
            f.write(blob)
        print(f"\nWrote {path}")
        print('Every sample is verified=false. Read the rows above, then '
              'set "verified": true only on the ones you would put in '
              'front of a customer.')
    else:
        print("\n--- fixture JSON (not written; pass --write) ---")
        print(blob)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
