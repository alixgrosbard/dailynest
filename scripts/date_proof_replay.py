#!/usr/bin/env python3
"""Replay saved letters through the OLD and the NEW date-check rules.

Answers: if the date check had been acting on these letters, which rows
would the new rules treat differently from the old ones? Born 2026-10-05
after acting mode moved January ski lessons onto a booking email's own date
and erased about 70 real dates.

Read-only. No network, no Gmail, no database, no model call. Original-email
fetching is off, so a row whose email is not in the saved window is simply
"unreachable" under both rule sets.

    python3 scripts/date_proof_replay.py letters.json
    python3 scripts/date_proof_replay.py letters.json --old-ref origin/main
    python3 scripts/date_proof_replay.py letters.json --old-file old_date_proof.py

`letters.json` is a list of saved letters:

    [{"user": "family-07", "today": "2026-10-02",
      "rows": [{"title": "...", "date": "2027-01-17", "gmail_id": "g1"},
               {"task": "...", "deadline": "2026-10-20", "gmail_id": "g2"}],
      "emails": [{"gmail_id": "g1", "date": "Fri, 02 Oct 2026 10:00:00 -0400",
                  "subject": "...", "body": "..."}]}]

A row with a `task` is a to-do, any other row is an event. The OLD rules
are `date_proof.py` as it stood at `--old-ref` (default origin/main), read
with `git show`; once the new rules are merged, point `--old-ref` at the
commit before them, or pass `--old-file`.

The real replay (the last three to five days of delivered letters) needs
someone with production access to export those letters; this tool only
runs what it is given.
"""
import argparse
import contextlib
import copy
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_old_from_git(ref):
    src = subprocess.run(['git', 'show', f'{ref}:date_proof.py'], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout
    path = os.path.join(tempfile.mkdtemp(), 'date_proof_old.py')
    with open(path, 'w') as fh:
        fh.write(src)
    return load_module(path, 'date_proof_old')


def _kind(row):
    return 'action' if 'task' in row or row.get('kind') == 'action' else 'event'


def _key(kind):
    return 'deadline' if kind == 'action' else 'date'


def _title(row, kind):
    return str(row.get('task' if kind == 'action' else 'title') or '')


def _run(module, letter, **extra):
    """Run one rule set over a deep copy of the letter; return
    ({row index: outcome}, summary)."""
    rows = copy.deepcopy(letter.get('rows') or [])
    parsed = {'events': [], 'action_items': []}
    index = {}
    for i, row in enumerate(rows):
        kind = _kind(row)
        parsed['action_items' if kind == 'action' else 'events'].append(row)
        index[id(row)] = (i, kind)
    reasons = {}
    real_judge = module.judge

    def spy(row, kind, reading, *a, **k):
        out = real_judge(row, kind, reading, *a, **k)
        reasons[id(row)] = out[2]
        return out
    module.judge = spy
    try:
        # The module logs one line per row; the replay prints its own report.
        with contextlib.redirect_stdout(io.StringIO()):
            summary = module.prove_letter_dates(
                parsed, letter.get('emails') or [], act=True,
                fetch_source=None, **extra)
    finally:
        module.judge = real_judge
    outcomes = {}
    for row_id, (i, kind) in index.items():
        row = rows[i]
        outcomes[i] = {
            'kind': kind,
            'before': str(letter['rows'][i].get(_key(kind)) or '')[:10],
            'after': str(row.get(_key(kind)) or '')[:10],
            'verdict': row.get('_date_proof') or 'not checked',
            'reason': row.get('_date_proof_reason') or reasons.get(row_id, ''),
        }
    return outcomes, summary


def replay(letters, old, new):
    """Every row whose outcome differs between the two rule sets."""
    diffs = []
    for letter in letters:
        extra_new = {}
        if letter.get('today'):
            extra_new['today'] = letter['today']
        # The old rules take no build day (they never had one).
        old_out, _ = _run(old, letter)
        new_out, _ = _run(new, letter, **extra_new)
        for i, n in new_out.items():
            o = old_out[i]
            if (o['after'], o['verdict']) == (n['after'], n['verdict']):
                continue
            row = letter['rows'][i]
            diffs.append({'user': letter.get('user', ''),
                          'title': _title(row, n['kind']), 'old': o, 'new': n})
    return diffs


def _say(side):
    if side['after'] == side['before']:
        what = 'left the date alone'
    elif side['after']:
        what = f"moved it to {side['after']}"
    else:
        what = 'erased the date ("date to confirm")'
    why = f" ({side['reason']})" if side['reason'] else ''
    return f'{what}{why}'


def describe(diff):
    n, o = diff['new'], diff['old']
    return (f"{diff['user']}: \"{diff['title'][:70]}\" ({n['kind']}, "
            f"written date {n['before'] or 'none'})\n"
            f"    old rules: {_say(o)}\n"
            f"    new rules: {_say(n)}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('letters', help='JSON file of saved letters')
    ap.add_argument('--old-ref', default='origin/main',
                    help='git ref holding the OLD date_proof.py')
    ap.add_argument('--old-file', help='path to the OLD date_proof.py')
    args = ap.parse_args(argv)
    with open(args.letters) as fh:
        letters = json.load(fh)
    old = (load_module(args.old_file, 'date_proof_old') if args.old_file
           else load_old_from_git(args.old_ref))
    import date_proof as new
    diffs = replay(letters, old, new)
    print(f'{len(letters)} letters replayed; {len(diffs)} rows come out '
          f'differently under the new rules.')
    for d in diffs:
        print()
        print(describe(d))
    return 0


if __name__ == '__main__':
    sys.exit(main())
