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
import delivered_letter_history as history  # noqa: E402


def _delivered(db, user_id, day):
    rows = history.digest_rows_in_window(
        db, user_id, day, history.shift_days(day, 1))
    if not rows:
        return '', 'no send that day'
    row = rows[-1]
    return history.fetch_delivered_html(row.get('resend_message_id'),
                                        row.get('digest_content'))


def _seed(rows, day, email):
    state = lle.blank_state(email)
    for i, row in enumerate(rows, 1):
        rid = f'r{i}'
        state['rows'][rid] = lle.new_row(
            rid, {'kind': 'event', 'title': row['title'],
                  'child': row['child']}, day)
    return state


def run_fleet(day_a, day_b, limit):
    """The child-change rate across families, two nights, by stored row id.

    The measurement half of the finding on 2026-08-28: one surviving row
    in five came back under a different child's name. Without a way to
    re-run this, nobody can tell whether a fix worked -- so it lives in
    the repo rather than in a session transcript.

    Read-only and deliberately serial. It is one Resend fetch per letter
    and it is not the sort of job to fan out: the last time a per-family
    loop ran wide against an external API on this project it took the
    site down. `--limit` caps it.
    """
    if not (day_a and day_b):
        sys.exit('--all needs --from and --to')
    from database import Database
    db = Database()
    with db._connection() as conn:
        users = conn.execute(
            "SELECT id, email FROM users WHERE is_active = 1 "
            "ORDER BY email LIMIT ?", (int(limit),)).fetchall()

    kept = flips = gone = fams = 0
    print(f'{day_a} -> {day_b}, by stored row id\n')
    for uid, email in users:
        a, src_a = _delivered(db, uid, day_a)
        b, src_b = _delivered(db, uid, day_b)
        if not a or not b:
            print(f'  {email:34} unread ({src_a} / {src_b})')
            continue
        d = lle.compare_shipped_pair(a, b)
        if not d['kept']:
            continue
        fams += 1
        kept += d['kept']
        gone += len(d['gone'])
        flips += len(d['changed_child'])
        print(f'  {email:34} kept {d["kept"]:3}  gone {len(d["gone"]):3}  '
              f'child changed {len(d["changed_child"]):3}')
        for r in d['changed_child']:
            print(f'        {(r["was"] or "-"):>10} -> {(r["now"] or "-"):<10} '
                  f'{r["title"][:52]}')
    if not kept:
        sys.exit('\nnothing readable in that window -- no number to report')
    print(f'\n{fams} families. {kept} rows survived the night, {flips} of them '
          f'({100 * flips // kept}%) came back under a different child.')
    print(f'{gone} rows did not come back -- an UPPER BOUND on amnesia, not a '
          f'rate: this does not exclude rows whose date simply passed.')
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--user')
    ap.add_argument('--from', dest='day_a')
    ap.add_argument('--to', dest='day_b')
    ap.add_argument('--html-a')
    ap.add_argument('--html-b')
    ap.add_argument('--all', action='store_true',
                    help='every active family, two nights, child-change rate')
    ap.add_argument('--limit', type=int, default=25)
    args = ap.parse_args()

    if args.all:
        return run_fleet(args.day_a, args.day_b, args.limit)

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

    # EXACT first. Both delivered letters name their own rows in their
    # affordance links, so for any row in both there is nothing to infer.
    exact = lle.compare_shipped_pair(a, b)
    print(f'{email}: {day_a} ({exact["rows_a"]} rows, {src_a}) '
          f'-> {day_b} ({exact["rows_b"]} rows, {src_b})\n')
    print('BY STORED ROW ID -- no guessing:')
    print(f'  rows that name themselves    {exact["identified_a"]} '
          f'-> {exact["identified_b"]}'
          + (f'   ({exact["unidentified_a"]}/{exact["unidentified_b"]} did not)'
             if exact['unidentified_a'] or exact['unidentified_b'] else ''))
    print(f'  same row, both mornings      {exact["kept"]}')
    print(f'  GONE overnight               {len(exact["gone"])}'
          f'   <- what the ledger would keep')
    print(f'  new                          {len(exact["arrived"])}')
    print(f'  same row, DIFFERENT CHILD    {len(exact["changed_child"])}')
    print(f'  same row, retitled           {len(exact["changed_title"])}')
    if exact['rendered_twice']:
        print(f'  ONE STORED ROW RENDERED TWICE {len(exact["rendered_twice"])}')
        for r in exact['rendered_twice']:
            print(f'    letter {r["side"]}: {r["titles"][0][:34]} '
                  f'/ {r["titles"][1][:34]}')
    if exact['changed_child']:
        print('\nTHE SAME ROW WORE A DIFFERENT CHILD\'S NAME:')
        for r in exact['changed_child']:
            print(f'  {r["was"] or "-"} -> {r["now"] or "-"}   {r["title"][:58]}')
    if exact['gone']:
        print('\nGONE OVERNIGHT (by id, so this is not a rewording):')
        for r in exact['gone']:
            print(f'  {r["title"][:66]} ({r["child"] or "-"})')

    diff = lle.compare_to_shipped(_seed(rows_a, day_a, email), b,
                                  day=day_b or None)
    print('\nBY TITLE, the way the ledger will have to do it live '
          '(no stored ids on a shadow row):')
    print(f'  carried word-for-word        {diff["both"]}')
    print(f'  still there, but changed     '
          f'{len(diff["same_words_not_matched"])}')
    print(f'  gone overnight               {len(diff["only_in_ledger"])}')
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
