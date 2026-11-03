#!/usr/bin/env python3
"""Replay the second read of dates on a saved letter build. Applies nothing.

    python scripts/date_second_read_replay.py CAPTURE.json [--day YYYY-MM-DD]
    python scripts/date_second_read_replay.py --rows rows.json --emails emails.json

CAPTURE.json is one grader capture (grader_capture.py, the files
/admin/grader-captures serves): its `letter_rows` are the rows the letter
kept and its `emails` are what the writer read, with `writer_text` as the
body. --rows / --emails take a plain `{"events": [...], "action_items":
[...]}` and a list of `{gmail_id, date, sender, subject, body}`.

Runs the REAL reader (the letter checker's house; needs its API key) in
shadow mode and prints every verdict, what code would have done with it,
and why a verdict was withheld. Nothing is written anywhere.
"""
import argparse
import json
import sys
from datetime import date

sys.path.insert(0, '.')


def _from_capture(cap):
    rows = cap.get('letter_rows') or {}
    parsed = {'events': list(rows.get('events') or []),
              'action_items': list(rows.get('action_items') or [])}
    emails = []
    for rec in cap.get('emails') or []:
        if not isinstance(rec, dict) or rec.get('unreadable'):
            continue
        em = dict(rec)
        em['gmail_id'] = str(rec.get('id') or rec.get('gmail_id') or '')
        em['body'] = rec.get('writer_text') or rec.get('body') or ''
        if not em.get('date'):
            em['date'] = rec.get('received_at') or ''
        emails.append(em)
    day = cap.get('letter_day') or ''
    return parsed, emails, day


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('capture', nargs='?')
    ap.add_argument('--rows')
    ap.add_argument('--emails')
    ap.add_argument('--day')
    ap.add_argument('--model')
    args = ap.parse_args(argv)
    if args.capture:
        with open(args.capture, encoding='utf-8') as fh:
            parsed, emails, day = _from_capture(json.load(fh))
    elif args.rows and args.emails:
        with open(args.rows, encoding='utf-8') as fh:
            parsed = json.load(fh)
        with open(args.emails, encoding='utf-8') as fh:
            emails = json.load(fh)
        day = ''
    else:
        ap.error('give a capture file, or --rows and --emails')
    day = args.day or day or date.today().isoformat()

    import date_second_read as dsr
    summary = dsr.read_letter(parsed, emails, letter_day=day, act=False,
                              model=args.model)
    print()
    print(f"letter day {day}: {summary['rows']} rows with a reachable source, "
          f"{summary['asked']} asked, {len(summary['changes'])} would change, "
          f"{summary['withheld']} withheld (reader said wrong, code could not prove it)")
    if summary.get('error'):
        print('reader error:', summary['error'])
    if summary.get('distrusted'):
        print(f"reader distrusted: wanted to change {summary['distrusted']} rows")
    print()
    for v in summary['verdicts']:
        mark = {'ok': ' ', 'unsure': '?'}.get(v['action'], '*')
        print(f"{mark} [{v['idx']}] {v['kind']} {v['date'] or '(undated)'} "
              f"{v['title']!r}: {v['verdict']} -> {v['action']}"
              + (f" ({v['reason']})" if v['reason'] else ''))
        if v.get('quote'):
            print(f"      quote: {v['quote']!r}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
