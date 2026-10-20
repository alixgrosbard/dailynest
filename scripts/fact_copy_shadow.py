#!/usr/bin/env python3
"""Build the fact-copy shadow letter from one grader capture. Mails nobody.

    python scripts/fact_copy_shadow.py CAPTURE.json [--writer ROWS.json]
        [--delivered DELIVERED.html] [--kids KIDS.json] [--tz ZONE]
        [--out DIR] [--reader]

CAPTURE.json is one file from /admin/grader-captures (customer emails;
keep it private and never commit it). Without --writer the real writer is
called once (needs the writer's API key); with --writer the rows in that
file are used as the writer's answer, so no model is called.

--delivered is the Resend HTML of the letter the family got. Without it the
page says the delivered letter was not available; a letter is never graded
against nothing.

--out writes the shadow letter, the comparison page and a JSON summary to
that folder. Without --out both pages go to the shadow folder through
oneshot_digest.save_shadow_artifact (the same place /admin/oneshot-shadows
reads).

Every capture's inventory is printed first: a capture missing any source,
attachment, invite or send-time context is labelled incomplete, and an
incomplete capture is ungraded, never clean.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('capture')
    ap.add_argument('--writer')
    ap.add_argument('--delivered')
    ap.add_argument('--kids')
    ap.add_argument('--tz', default='America/New_York')
    ap.add_argument('--label', default='family')
    ap.add_argument('--out')
    ap.add_argument('--reader', action='store_true',
                    help='also run the independent second reader (another vendor than '
                         'the writer; one call per email part)')
    ap.add_argument('--writer-model', help='the model that wrote --writer rows; the '
                    'reader refuses to run without it, so it can prove another vendor')
    args = ap.parse_args(argv)

    import fact_copy_compare as fcc
    with open(args.capture, encoding='utf-8') as fh:
        capture = json.load(fh)
    inv = fcc.inventory(capture)
    print(f'capture: {inv["status"]}, {inv["emails_read"]} emails read, '
          f'{len(inv["filtered_before_writer"])} filtered before the writer')
    for r in inv['reasons']:
        print(f'  - {r}')

    kids = []
    if args.kids:
        with open(args.kids, encoding='utf-8') as fh:
            kids = json.load(fh)
    writer = None
    if args.writer:
        with open(args.writer, encoding='utf-8') as fh:
            writer = json.load(fh)
    delivered = {'html': '', 'source': 'missing',
                 'why': 'no delivered letter given (--delivered)'}
    if args.delivered:
        with open(args.delivered, encoding='utf-8') as fh:
            delivered = {'html': fh.read(), 'source': 'resend', 'why': ''}

    result = fcc.run_family(capture, children=kids,
                            user_id=str(capture.get('user_id') or 'shadow'),
                            tz_name=args.tz, family_label=args.label,
                            delivered=delivered, writer_payload=writer,
                            with_reader=args.reader, writer_model=args.writer_model or '')
    if result.get('reader_error'):
        print(result['reader_error'])
    summary = {'inventory_status': inv['status'], 'refused': result['refused'],
               'report': result['report'], 'differences': result['differences'],
               'writer': result['writer'],
               'reader_usage': result['report'].get('reader_usage') or {}}
    print(json.dumps(summary, indent=1, default=str))
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        day = inv['letter_day'] or 'day'
        for name, body in ((f'shadow_{day}.html', result['shadow_html']),
                           (f'compare_{day}.html', result['page']),
                           (f'summary_{day}.json', json.dumps(summary, indent=1, default=str))):
            with open(os.path.join(args.out, name), 'w', encoding='utf-8') as fh:
                fh.write(body or '')
        print(f'written to {args.out}')
        return 0
    import oneshot_digest as od
    if result['shadow_html']:
        od.save_shadow_artifact('fact-copy-shadow@example.com',
                                '[fact copy shadow]', result['shadow_html'])
    od.save_shadow_artifact('fact-copy-compare@example.com',
                            '[fact copy comparison]', result['page'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
