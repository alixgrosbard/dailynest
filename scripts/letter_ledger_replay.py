#!/usr/bin/env python3
"""Replay two delivered letters through the letter ledger's comparison.

Answers, for one family and one night: how much of yesterday's letter
survived, how much the ledger would have carried, and -- the part the
plain amnesia number hides -- how much is still there but wearing a
different kid's name.

Read-only. No model call, no mailbox, no database write. It reads the
DELIVERED HTML from Resend (the bytes Gmail showed her), which is the
house rule for grading a letter, and falls back to the send-time stored
copy only when Resend cannot answer.

    python3 scripts/letter_ledger_replay.py --user alixgrosbard@gmail.com \
        --from 2026-08-26 --to 2026-08-27

    python3 scripts/letter_ledger_replay.py --html-a a.html --html-b b.html

Needs RESEND_API_KEY and a readable DATABASE_PATH for the --user form;
the --html form needs neither and runs anywhere.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import letter_ledger_engine as lle          # noqa: E402


def _delivered(db, user_id, day):
    import resend_grader as rg
    rows = rg._digest_rows_in_window(db, user_id, day, rg._shift_days(day, 1))
    if not rows:
        return '', 'no send that day'
    row = rows[-1]
    return rg._fetch_delivered_html(row.get('resend_message_id'),
                                    row.get('digest_content'))


def _seed(rows, day, email):
    state = lle.blank_state(email)
    for i, row in enumerate(rows, 1):
        rid = f'r{i}'
        state['rows'][rid] = lle.new_row(
            rid, {'kind': 'event', 'title': row['title'],
                  'child': row['child']}, day)
    return state


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--user')
    ap.add_argument('--from', dest='day_a')
    ap.add_argument('--to', dest='day_b')
    ap.add_argument('--html-a')
    ap.add_argument('--html-b')
    args = ap.parse_args()

    if args.html_a and args.html_b:
        email = args.user or 'file@local'
        day_a, day_b = args.day_a or '', args.day_b or ''
        a = open(args.html_a, encoding='utf-8').read()
        b = open(args.html_b, encoding='utf-8').read()
        src_a = src_b = 'file'
    else:
        if not (args.user and args.day_a and args.day_b):
            ap.error('need --user with --from/--to, or --html-a/--html-b')
        from database import Database
        db = Database()
        user = db.get_user_by_email(args.user)
        if not user:
            sys.exit(f'no such user: {args.user}')
        email, day_a, day_b = args.user, args.day_a, args.day_b
        a, src_a = _delivered(db, user['id'], day_a)
        b, src_b = _delivered(db, user['id'], day_b)

    if not a or not b:
        # A day we could not read is not a day with nothing in it.
        sys.exit(f'could not read both letters (day one: {src_a}, '
                 f'day two: {src_b}) -- refusing to report a number')

    rows_a = lle.rows_from_shipped(a)
    rows_b = lle.rows_from_shipped(b)
    diff = lle.compare_to_shipped(_seed(rows_a, day_a, email), b,
                                  day=day_b or None)

    print(f'{email}: {day_a} ({len(rows_a)} rows, {src_a}) '
          f'-> {day_b} ({len(rows_b)} rows, {src_b})\n')
    print(f'  carried word-for-word        {diff["both"]}')
    print(f'  still there, but changed     '
          f'{len(diff["same_words_not_matched"])}')
    print(f'  gone overnight               {len(diff["only_in_ledger"])}'
          f'   <- what the ledger would keep')
    print(f'  new in the second letter     {len(diff["only_in_shipped"])}')

    if diff['same_words_not_matched']:
        print('\nSAME THING IN BOTH LETTERS, not matched:')
        for r in diff['same_words_not_matched']:
            print(f'  [{r["id"]}] {r["title"][:64]}')
            print(f'        now: {r["shipped_title"][:64]}')
            print(f'        {r["why"].split("because ", 1)[-1]}')
    if diff['only_in_ledger']:
        print('\nGONE OVERNIGHT:')
        for r in diff['only_in_ledger']:
            print(f'  [{r["id"]}] {r["title"][:66]} ({r["child"] or "-"})')
            print(f'        {r["why"]}')
    if diff['only_in_shipped']:
        print('\nONLY IN THE SECOND LETTER:')
        for r in diff['only_in_shipped']:
            print(f'  {r["title"][:66]} ({r["child"] or "-"})')


if __name__ == '__main__':
    main()
