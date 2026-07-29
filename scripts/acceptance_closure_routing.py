#!/usr/bin/env python3
"""Acceptance artifact for the closure class (CLOSURE_SCHEDULE_CHANGE_ROUTING).

The anchor is the real Sept-2025 corpus case: ONE email demanding four
no-school dates (Sep 23, Sep 24, Oct 2, Oct 13). Before the fix that email
produced ZERO schedule_changes; the closure class scored 0% full extraction.

Two modes, printed loudly so nobody mistakes one for the other:

  LIVE      ANTHROPIC_API_KEY is set -> the real model, the real prompt.
            This is the only mode that proves the MODEL routes closures.
  PLUMBING  no key -> the model response is stubbed. Proves only that a
            correctly-routed extraction survives the parser and lands in the
            schedule-change surface, not that the model produces it.

Then the extraction is driven through the canonical render path
(DigestSender._v2_bucket_items + _v2_render_schedule_changes_block) at FOUR
clocks, because the red-flag box carries only changes within 2 days and a
closure has to survive from the day it is announced to the day it lands:
  Sep 1   parse day, all four weeks out -> ordinary rows, nothing lost
  Sep 22  Sep 23 + Sep 24 imminent      -> red-flag block
  Oct 1   Oct 2 imminent                -> red-flag block
  Oct 12  Oct 13 imminent               -> red-flag block
Dates beyond the 30-day render horizon (DIGEST_RENDER_HORIZON_DAYS) are out of
scope on purpose; the script only asks that nothing INSIDE the horizon is
missing.

Usage:  python3 scripts/acceptance_closure_routing.py
"""
import datetime
import json
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

FLAG = 'CLOSURE_SCHEDULE_CHANGE_ROUTING'
os.environ.setdefault(FLAG, '1')

import pytz  # noqa: E402

from claude_parser import ClaudeParser  # noqa: E402
from digest_sender import DigestSender  # noqa: E402

NY = pytz.timezone('America/New_York')

# Month/day are the corpus's own; the year is moved forward so the dates are
# future-valid (the parser drops past dates, which would mask the routing).
FOUR_DATES = ['2026-09-23', '2026-09-24', '2026-10-02', '2026-10-13']

EMAIL = {
    'id': 'm-closures',
    'sender': 'Lower School Office <office@brownstone.org>',
    'subject': 'Important dates: fall calendar reminders',
    'body': (
        'Dear families,\n\n'
        'A few calendar reminders for the weeks ahead:\n'
        '* Tuesday, September 23 - No School\n'
        '* Wednesday, September 24 - No School\n'
        '* Thursday, October 2 - No School (Yom Kippur)\n'
        '* Monday, October 13 - No School (Professional Development Day)\n'
        '* Friday, October 17 - Picture Day\n\n'
        'Please plan childcare accordingly.\n'
    ),
    'date': 'Tue, 01 Sep 2026 09:00:00 -0400',
}

STUB = {
    'events': [
        {'title': 'Picture Day', 'date': '2026-10-17', 'child': 'Family',
         'activity_type': 'school', 'source_email_num': 1},
    ],
    'action_items': [],
    'items_to_bring': [],
    'schedule_changes': [
        {'change': 'No school', 'date': '2026-09-23', 'type': 'closure',
         'child': 'Family', 'source_email_num': 1},
        {'change': 'No school', 'date': '2026-09-24', 'type': 'closure',
         'child': 'Family', 'source_email_num': 1},
        {'change': 'No school: Yom Kippur', 'date': '2026-10-02',
         'type': 'closure', 'child': 'Family', 'source_email_num': 1},
        {'change': 'No school: professional development day',
         'date': '2026-10-13', 'type': 'closure', 'child': 'Family',
         'source_email_num': 1},
    ],
}


class _StubResp:
    stop_reason = 'end_turn'

    def __init__(self, payload):
        self.content = [types.SimpleNamespace(text=json.dumps(payload))]


class _StubMessages:
    def create(self, **kwargs):
        prompt = kwargs['messages'][0]['content']
        if 'EMAILS TO ANALYZE' not in prompt:
            return _StubResp({'events': [], 'action_items': [],
                              'schedule_changes': [], 'items_to_bring': []})
        return _StubResp(STUB)


def extract():
    live = bool(os.environ.get('ANTHROPIC_API_KEY'))
    parser = ClaudeParser(
        user_name='Alix',
        known_children=[{'name': 'Jack'}],
        user_email='alixgrosbard@gmail.com',
        timezone='America/New_York',
    )
    if not live:
        parser.client = types.SimpleNamespace(messages=_StubMessages())
    print('MODE:', 'LIVE (real model, real prompt)' if live
          else 'PLUMBING ONLY (model response stubbed; no ANTHROPIC_API_KEY)')
    return parser.parse_emails([dict(EMAIL)]), live


def render_at(parsed, when, fresh=True):
    """Drive the canonical render path. `fresh=True` = the digest that runs the
    same day the email was parsed (today's parse feeds the box). `fresh=False` =
    a LATER day: the extraction is gone, only the stored pending_events rows
    (loaded into coming_up) remain, which is how a closure has to survive until
    the day it matters."""
    s = DigestSender(None, 'https://dailynest.io', None, user_id=None)
    s._v2_local_now_cache = NY.localize(when)
    # main.py persists each schedule_change into pending_events and re-loads it
    # into coming_up before the render; mirror that here.
    # get_week_ahead_events returns FUTURE rows only (start_time >= today).
    today_iso = when.strftime('%Y-%m-%d')
    coming_up = [{'title': c['change'], 'start_time': c['date'],
                  'child_name': c.get('child') or 'Family',
                  'memory_type': 'schedule_change',
                  'source_email_id': 'm-closures'}
                 for c in (parsed.get('schedule_changes') or [])
                 if (c.get('date') or '')[:10] >= today_iso]
    coming_up += [{'title': e['title'], 'start_time': e['date'],
                   'child_name': e.get('child') or 'Family',
                   'source_email_id': 'm-closures'}
                  for e in (parsed.get('events') or [])
                  if (e.get('date') or '')[:10] >= today_iso]
    data = {
        'schedule_changes': list(parsed.get('schedule_changes') or []) if fresh else [],
        'events': list(parsed.get('events') or []) if fresh else [],
        'action_items': list(parsed.get('action_items') or []) if fresh else [],
        'items_to_bring': [],
        'coming_up': coming_up,
    }
    changes, _actions, this_week, coming = s._v2_bucket_items(data)
    html = s._v2_render_schedule_changes_block(changes)
    rows = list(this_week) + list(coming)
    return changes, html, rows


def before_baseline():
    """What the corpus actually measured (verdict as_event_only): the same four
    dates extracted as ORDINARY EVENTS, flag off. Shows the surface they land
    on today."""
    os.environ[FLAG] = '0'
    try:
        parsed = {'events': [{'title': c['change'], 'date': c['date'],
                              'child': 'Family'}
                             for c in STUB['schedule_changes']]
                  + list(STUB['events']),
                  'action_items': [], 'items_to_bring': [],
                  'schedule_changes': []}
        blk, _html, rows = render_at(parsed, datetime.datetime(2026, 9, 22, 7, 0),
                                     fresh=True)
        print('\n=== BEFORE (corpus verdict as_event_only, flag OFF) '
              '@ Sep 22 ===')
        print(f"  schedule-change block: {[c['date'] for c in blk] or 'empty'}")
        print(f"  ordinary rows        : "
              f"{[(r.get('date'), r.get('title')) for r in rows]}")
        print('  -> a day with NO SCHOOL renders like something to attend.')
    finally:
        os.environ[FLAG] = '1'


def main():
    before_baseline()
    parsed, live = extract()
    changes = parsed.get('schedule_changes') or []
    got = sorted({(c.get('date') or '')[:10] for c in changes})

    print('\n=== EXTRACTION ===')
    for c in sorted(changes, key=lambda x: x.get('date') or ''):
        print(f"  schedule_change  {c.get('date')}  type={c.get('type')!r}  "
              f"{c.get('change')!r}")
    for e in (parsed.get('events') or []):
        print(f"  event            {e.get('date')}  {e.get('title')!r}")
    missing = [d for d in FOUR_DATES if d not in got]
    print(f"\n  four demanded dates: {FOUR_DATES}")
    print(f"  as schedule_change : {got}")
    print(f"  MISSING            : {missing or 'none'}")
    ev_dates = {(e.get('date') or '')[:10] for e in (parsed.get('events') or [])}
    print(f"  closure dates leaking into events: "
          f"{sorted(ev_dates & set(FOUR_DATES)) or 'none'}")

    clocks = (
        (datetime.datetime(2026, 9, 1, 7, 0), True,
         'Sep 1, parse day (all four weeks out)'),
        (datetime.datetime(2026, 9, 22, 7, 0), False,
         'Sep 22, three weeks later (Sep 23/24 imminent)'),
        (datetime.datetime(2026, 10, 1, 7, 0), False,
         'Oct 1, a month later (Oct 2 imminent)'),
        (datetime.datetime(2026, 10, 12, 7, 0), False,
         'Oct 12, six weeks later (Oct 13 imminent)'),
    )
    lost = []
    for when, fresh, label in clocks:
        blk, html, rows = render_at(parsed, when, fresh=fresh)
        print(f"\n=== RENDER @ {label} ===")
        print(f"  schedule-change block: {[c['date'] for c in blk] or 'empty'}")
        for c in blk:
            assert c['change'][:20] in html, 'block row did not render'
        print(f"  ordinary rows        : "
              f"{[(r.get('date') or r.get('start_time'), r.get('title')) for r in rows]}")
        boxed = {(c.get('date') or '')[:10] for c in blk}
        rowed = {((r.get('date') or r.get('start_time') or '')[:10]) for r in rows}
        today_iso = when.strftime('%Y-%m-%d')
        horizon = (when + datetime.timedelta(days=30)).strftime('%Y-%m-%d')
        due = [d for d in FOUR_DATES if today_iso <= d <= horizon]
        print(f"  in the 30-day render horizon: {due}")
        missing_here = [d for d in due if d not in boxed and d not in rowed]
        print(f"  MISSING from the digest     : {missing_here or 'none'}")
        imminent = [d for d in due
                    if (datetime.datetime.strptime(d, '%Y-%m-%d') - when).days <= 2]
        print(f"  imminent, and in the red-flag block: "
              f"{[d for d in imminent if d in boxed]} "
              f"(expected {imminent})")
        lost += missing_here
        if [d for d in imminent if d not in boxed]:
            lost.append('not-boxed')

    ok = not missing and not lost
    print('\nRESULT:', 'PASS' if ok else 'FAIL',
          '(LIVE)' if live else '(plumbing only, not model proof)')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
