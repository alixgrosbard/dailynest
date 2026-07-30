#!/usr/bin/env python3
"""Acceptance artifact for CLOSURE_DAY_MERGE_ABSTAIN — RENDERED DIGEST BYTES.

The defect: with CLOSURE_SCHEDULE_CHANGE_ROUTING=1, "No school" on Sep 23 AND
Sep 24 rendered as ONE row. digest_sender._v2_dedup_events' closure branch keeps
both days (it was built to), and the FINAL consolidate_event_lists call in
_generate_html_v2 then merged them anyway — event_consolidation._same_event's
non-camp branch has no date gate at all, deliberately, so that one thing
announced across emails with drifting dates still folds.

This script renders the SAME inputs twice through the canonical render path
(DigestSender._generate_html_v2 — the bytes the parent receives, not parser
dicts) with the flag OFF and then ON, and prints, per case, the rendered rows
and whether each day's date token survives into the bytes.

  CASE A  two consecutive no-school days      1 row  ->  2 rows
  CASE B  a three-day break                   1 row  ->  3 rows
  CASE C1 CONTROL one camp, adjacent-day drift          1 row  ->  1 row
  CASE C2 CONTROL one camp series, 7-day gaps           1 row  ->  1 row
  CASE D  closure + early dismissal, adjacent days      unchanged

C1/C2 are the regression that matters most: the non-camp branch's missing date
gate is LOAD-BEARING for camp/recurring-series consolidation, so the abstain has
to be invisible to it. CASE D pins that an early dismissal (deliberately NOT in
the closure vocabulary) is untouched.

Usage:  python3 scripts/acceptance_closure_day_abstain.py
"""
import copy
import datetime
import os
import re
import sys
import tempfile
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

# The routing flag is the precondition for the defect; the camp flags have to be
# ON or the camp controls are not controls.
os.environ.setdefault('CLOSURE_SCHEDULE_CHANGE_ROUTING', '1')
os.environ.setdefault('CAMP_SERIES_FOLD', '1')
os.environ.setdefault('CONSOLIDATION_OVERMERGE_GUARD', '1')

import pytz  # noqa: E402

from database import Database  # noqa: E402
from digest_sender import DigestSender  # noqa: E402

NY = pytz.timezone('America/New_York')
NOW = NY.localize(datetime.datetime(2026, 9, 1, 7, 0))
FLAG = 'CLOSURE_DAY_MERGE_ABSTAIN'


def _db():
    d = tempfile.mkdtemp()
    db = Database(db_path=os.path.join(d, 'acceptance.db'))
    uid = db.create_user(f'acc-{uuid.uuid4().hex[:8]}@example.com',
                         uuid.uuid4().hex, 'Pat')
    db.update_user(uid, timezone='America/New_York')
    db.add_child(uid, 'Caroline', grade='2', school='Maple Elementary')
    return db, uid


DB, UID = _db()


def _sender():
    s = DigestSender(None, 'https://dailynest.io', DB, user_id=UID)
    s._v2_local_now_cache = NOW
    return s


def _stored(date_iso, change='No school'):
    return {'title': change, 'start_time': date_iso, 'child_name': 'Family',
            'memory_type': 'schedule_change', 'source_email_id': 'm-closures',
            'id': f'sc-{date_iso}', 'event_id': f'sc-{date_iso}'}


def _closures(days, change='No school'):
    iso = [f'2026-09-{d}' for d in days]
    return {'summary': '', 'events': [], 'action_items': [], 'items_to_bring': [],
            'schedule_changes': [{'change': change, 'date': d, 'type': 'closure',
                                  'child': 'Family'} for d in iso],
            'coming_up': [_stored(d, change) for d in iso]}


def _camp_rows(days):
    return [{'title': "Caroline's swim class", 'date': f'2026-09-{n:02d} 10:00',
             'child': 'Caroline', 'gmail_id': f'ramapo-{n}', 'id': f'c{n}',
             'event_id': f'c{n}', 'activity_type': 'camp',
             'source_sender': 'Camp Ramapo <info@campramapo.com>',
             'source_subject_full': 'Ramapo daily update'} for n in days]


def _camp_parsed(days):
    return {'summary': '', 'events': [], 'action_items': [], 'items_to_bring': [],
            'schedule_changes': [], 'coming_up': _camp_rows(days)}


def _early_dismissal_parsed():
    return {'summary': '', 'events': [], 'action_items': [], 'items_to_bring': [],
            'schedule_changes': [
                {'change': 'No school', 'date': '2026-09-23', 'type': 'closure',
                 'child': 'Family'},
                {'change': 'Early dismissal at 12:00pm for all grades',
                 'date': '2026-09-24', 'type': 'early_dismissal',
                 'child': 'Family'}],
            'coming_up': [
                _stored('2026-09-23'),
                _stored('2026-09-24',
                        'Early dismissal at 12:00pm for all grades')]}


CASES = [
    ('CASE A  two-day closure (Sep 23 + Sep 24)',
     _closures, ((23, 24),), 'no school', ['Sep 23', 'Sep 24']),
    ('CASE B  three-day break (Sep 23-25)',
     _closures, ((23, 24, 25),), 'no school', ['Sep 23', 'Sep 24', 'Sep 25']),
    ('CASE C1 CONTROL camp, adjacent-day drift (must stay ONE row)',
     _camp_parsed, ((8, 9, 10),), 'swim class', ['Sep 8', 'Sep 9', 'Sep 10']),
    ('CASE C2 CONTROL camp series, 7-day gaps (must stay ONE row)',
     _camp_parsed, ((8, 15, 22),), 'swim class', ['Sep 8', 'Sep 15', 'Sep 22']),
    ('CASE D  closure Sep 23 + early dismissal Sep 24',
     _early_dismissal_parsed, (), 'no school', ['Sep 23', 'Sep 24']),
]


def _rows_with(html, needle):
    out = []
    for r in re.findall(r'<tr[^>]*>.*?</tr>', html, re.S | re.I):
        if needle.lower() in r.lower():
            out.append(re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', r)).strip())
    return out


def run(mode):
    if mode == 'ON':
        os.environ[FLAG] = '1'
    else:
        os.environ.pop(FLAG, None)
    print('=' * 74)
    print(f'{FLAG} = {os.environ.get(FLAG, "<unset>")}   ({mode})')
    print('=' * 74)
    counts = {}
    for label, builder, args, needle, tokens in CASES:
        parsed = builder(*args)
        html = _sender()._generate_html_v2(copy.deepcopy(parsed), email_count=4)
        rows = _rows_with(html, needle)
        counts[label] = len(rows)
        print(f'--- {label} ---')
        print(f'    rendered rows containing {needle!r}: {len(rows)}')
        for r in rows:
            print('      |', r[:200])
        for t in tokens:
            print(f'      date token {t!r} in bytes: {t in html}')
        if label.startswith('CASE D'):
            for r in _rows_with(html, 'early dismissal'):
                print('      | (early dismissal row)', r[:180])
        print()
    return counts


if __name__ == '__main__':
    before = run('OFF')
    after = run('ON')
    print('=' * 74)
    print('DELTA (rows before -> after)')
    print('=' * 74)
    for k in before:
        flag = '  <-- FIXED' if after[k] != before[k] else '  (unchanged)'
        print(f'  {before[k]} -> {after[k]}  {k}{flag}')
