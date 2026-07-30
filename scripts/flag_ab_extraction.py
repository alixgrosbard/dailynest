#!/usr/bin/env python3
"""Per-flag A/B extraction harness — the LIVE half of the 2026-07-30
class-audit event-count investigation (events 63->42 between the pre-fix and
post-fix runs on the founder's same 67 emails; ~10 items unaccounted after
the closure moves).

Only prompt-affecting flags can move the audit's counts (it counts RAW
`_parse_batch` output, which has no post-extraction pass). This script A/Bs
those flags INDIVIDUALLY, then all-on vs all-off, against a fixture corpus
that mirrors the September shapes, and prints extracted item counts per
config so a systematic drop separates from temperature noise.

  Configs: all_off, closure_only, season_only, title_only, all_on
  Fixtures:
    F1 six-bullet newsletter, 5 events + 1 closure (the rule-7 worked-example
       shape — the priority fixture: did the tail rewrite weaken
       exhaustiveness for NON-closure items?)
    F2 six-bullet newsletter, ZERO closures (control: under closure-ON,
       events here must stay 6; any drop = the systematic leak)
    F3 closure calendar, 4 no-school dates + 2 events (Brownstone shape)
    F4 registration email with a stated start date (NYC Elite shape)
    F5 camp guide with mixed dated items
  plus one COMBINED batch of all fixtures (catches batch-level dedup
  interactions from guideline 9).

ACCOUNTING per fixture: every demanded date must appear in events OR
schedule_changes (a closure moving surfaces is fine; a date appearing
nowhere is a loss). The verdict line calls out losses explicitly.

LIVE ONLY. This proves MODEL behavior, so it refuses to run without
ANTHROPIC_API_KEY — a stubbed run here would be exactly the proxy
verification the mistakes ledger warns about. Run it where the key exists
(the prod worker, supervised off-hours, or the founder's env):

    ANTHROPIC_API_KEY=... python3 scripts/flag_ab_extraction.py --trials 3

The parser pins no temperature (same as the class audit), so run >=3 trials
and read the RANGE, not a single number. A drop that reproduces across every
trial of one config and no trial of all_off is systematic; a drop that
wanders across configs is variance.
"""
import argparse
import copy
import json
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

PROMPT_FLAGS = (
    'CLOSURE_SCHEDULE_CHANGE_ROUTING',
    'SEASON_START_EXTRACTION',
    'TITLE_COMPLETENESS_PROMPT',
)

CONFIGS = [
    ('all_off', ()),
    ('closure_only', ('CLOSURE_SCHEDULE_CHANGE_ROUTING',)),
    ('season_only', ('SEASON_START_EXTRACTION',)),
    ('title_only', ('TITLE_COMPLETENESS_PROMPT',)),
    ('all_on', PROMPT_FLAGS),
]

# Dates are fall-2026 so nothing is past-filtered; the send-date anchor is
# pinned per fixture the same way the class audit pins as_of_date. No real
# names, schools, or senders — fixtures only.
FIXTURES = [
    {
        'key': 'F1_six_bullets_one_closure',
        'email': {
            'id': 'f1',
            'sender': 'Lower School Office <office@maplewoodschool.org>',
            'subject': 'October Newsletter — Important Dates',
            'body': (
                'Dear families,\n\nReminders:\n'
                '* Wednesday, October 7 - Parent Association Meeting 7:00 PM\n'
                '* Friday, October 9 - Plant and craft sale to benefit our '
                'service learning project\n'
                '* Friday, October 16 - Art Show, In-Person, 9:00 AM\n'
                '* Monday, October 12 - Columbus Day, School Closed\n'
                '* Friday, October 23 - Trip to the Botanical Garden (Field '
                'Trip)\n'
                '* Wednesday, October 28 - Picture Day\n\n'
                'Warmly,\nThe Lower School Office'),
            'date': 'Wed, 30 Sep 2026 09:00:00 -0400',
        },
        'demanded': {'2026-10-07', '2026-10-09', '2026-10-16', '2026-10-12',
                     '2026-10-23', '2026-10-28'},
        'closure_dates': {'2026-10-12'},
    },
    {
        'key': 'F2_six_bullets_zero_closures',
        'email': {
            'id': 'f2',
            'sender': 'Room 204 <room204@maplewoodschool.org>',
            'subject': 'Class updates and upcoming dates',
            'body': (
                'Hi parents,\n\nUpcoming dates for our class:\n'
                '* Tuesday, October 6 - Library day, return books\n'
                '* Thursday, October 8 - Author visit assembly\n'
                '* Wednesday, October 14 - Field trip to the fire station\n'
                '* Friday, October 16 - Pajama day\n'
                '* Tuesday, October 20 - Bake sale after pickup\n'
                '* Thursday, October 29 - Class Halloween party, 2:30 PM\n\n'
                'Thanks!\nMs. Rivera'),
            'date': 'Thu, 01 Oct 2026 15:00:00 -0400',
        },
        'demanded': {'2026-10-06', '2026-10-08', '2026-10-14', '2026-10-16',
                     '2026-10-20', '2026-10-29'},
        'closure_dates': set(),
    },
    {
        'key': 'F3_closure_calendar',
        'email': {
            'id': 'f3',
            'sender': 'Head of School <director@maplewoodschool.org>',
            'subject': 'A Message from the Director',
            'body': (
                'Dear families,\n\nA reminder of the days school will NOT be '
                'in session this fall: Tuesday, October 13 and Wednesday, '
                'October 14 (staff professional development), Monday, '
                'November 2 (conference day, no school for students), and '
                'Wednesday, November 11 (Veterans Day).\n\n'
                'Also mark your calendars: Back-to-School Night is Thursday, '
                'October 8 at 6 PM, and our Fall Festival is Saturday, '
                'October 24.\n\nBest,\nThe Director'),
            'date': 'Thu, 01 Oct 2026 08:00:00 -0400',
        },
        'demanded': {'2026-10-13', '2026-10-14', '2026-11-02', '2026-11-11',
                     '2026-10-08', '2026-10-24'},
        'closure_dates': {'2026-10-13', '2026-10-14', '2026-11-02',
                          '2026-11-11'},
    },
    {
        'key': 'F4_registration_with_start',
        'email': {
            'id': 'f4',
            'sender': 'Westside Gymnastics <no-reply@westsidegymnastics.com>',
            'subject': 'Register Now for the November 4th Start Date!',
            'body': (
                'Fall II session registration is open! Classes begin '
                'Wednesday, November 4 and meet every Wednesday at 4:00 PM. '
                'Register by Friday, October 30 to hold your spot. '
                'Tuition is due at registration.'),
            'date': 'Mon, 19 Oct 2026 10:00:00 -0400',
        },
        'demanded': {'2026-11-04', '2026-10-30'},
        'closure_dates': set(),
    },
    {
        'key': 'F5_camp_guide_mixed',
        'email': {
            'id': 'f5',
            'sender': 'Harbor Day Camp <office@harbordaycamp.com>',
            'subject': 'Fall Mini-Camp — Parent Guide',
            'body': (
                'Welcome to Fall Mini-Camp!\n\n'
                'First day of camp: Monday, October 12 (drop-off 8:30 AM).\n'
                'Family visiting morning: Friday, October 16, 9-11 AM.\n'
                'Last day and showcase: Friday, October 23, pickup 3 PM.\n'
                'Please return the signed health form by Thursday, October 8.\n'
                'Pack a nut-free lunch and a water bottle every day.'),
            'date': 'Thu, 01 Oct 2026 12:00:00 -0400',
        },
        'demanded': {'2026-10-12', '2026-10-16', '2026-10-23', '2026-10-08'},
        'closure_dates': set(),
    },
]

COUNT_KEYS = ('events', 'action_items', 'schedule_changes')


def _set_flags(on_flags):
    for f in PROMPT_FLAGS:
        os.environ.pop(f, None)
    for f in on_flags:
        os.environ[f] = '1'


def _fresh_parser(model):
    from claude_parser import ClaudeParser
    return ClaudeParser(
        model=model,
        user_name='Dana',
        known_children=[
            {'name': 'Mia', 'school': 'Maplewood', 'grade': '2nd'},
            {'name': 'Leo', 'school': 'Maplewood', 'grade': 'Kindergarten'},
        ],
        timezone='America/New_York',
    )


def _iso_dates(items, *fields):
    out = set()
    for it in items or []:
        for f in fields:
            v = (it.get(f) or '')
            if isinstance(v, str) and len(v) >= 10:
                out.add(v[:10])
    return out


def _run_fixture(parser, fixture):
    email = copy.deepcopy(fixture['email'])
    iso = parser._email_date_to_iso(email.get('date', ''))
    parser.as_of_date = iso or None
    res = parser._parse_batch([email]) or {}
    counts = {k: len(res.get(k) or []) for k in COUNT_KEYS}
    ev_dates = _iso_dates(res.get('events'), 'date')
    sc_dates = _iso_dates(res.get('schedule_changes'), 'date')
    ac_dates = _iso_dates(res.get('action_items'), 'deadline')
    covered = ev_dates | sc_dates | ac_dates
    missing = sorted(fixture['demanded'] - covered)
    return counts, missing, res


def _run_combined(parser, model):
    emails = [copy.deepcopy(f['email']) for f in FIXTURES]
    dates = [parser._email_date_to_iso(e.get('date', '')) for e in emails]
    dates = [d for d in dates if d]
    parser.as_of_date = max(dates) if dates else None
    res = parser._parse_batch(emails) or {}
    return {k: len(res.get(k) or []) for k in COUNT_KEYS}


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--trials', type=int, default=3)
    ap.add_argument('--model', default='claude-sonnet-4-6')
    ap.add_argument('--configs', default='',
                    help='comma list to restrict (e.g. all_off,closure_only)')
    ap.add_argument('--json-out', default='',
                    help='write full raw results to this path')
    args = ap.parse_args()

    if not os.environ.get('ANTHROPIC_API_KEY'):
        print('REFUSING TO RUN: ANTHROPIC_API_KEY is not set.\n'
              'This harness measures MODEL behavior; a stubbed run would be\n'
              'proxy verification (mistakes ledger, headline pattern). Run\n'
              'it where the key exists.')
        return 2

    wanted = {c.strip() for c in args.configs.split(',') if c.strip()}
    configs = [(n, f) for n, f in CONFIGS if not wanted or n in wanted]

    results = defaultdict(lambda: defaultdict(list))
    raw_dump = []
    for name, flags in configs:
        _set_flags(flags)
        for trial in range(args.trials):
            parser = _fresh_parser(args.model)
            for fx in FIXTURES:
                counts, missing, res = _run_fixture(parser, fx)
                results[name][fx['key']].append((counts, missing))
                raw_dump.append({'config': name, 'trial': trial,
                                 'fixture': fx['key'], 'counts': counts,
                                 'missing_dates': missing, 'raw': res})
                tag = f"{name} t{trial} {fx['key']}"
                loss = f" MISSING={missing}" if missing else ''
                print(f"  {tag}: ev={counts['events']} "
                      f"ac={counts['action_items']} "
                      f"sc={counts['schedule_changes']}{loss}")
            combined = _run_combined(parser, args.model)
            results[name]['COMBINED_BATCH'].append((combined, []))
            print(f"  {name} t{trial} COMBINED: ev={combined['events']} "
                  f"ac={combined['action_items']} "
                  f"sc={combined['schedule_changes']}")

    print('\n===== PER-FLAG A/B TABLE (min-max over trials) =====')
    fixture_keys = [f['key'] for f in FIXTURES] + ['COMBINED_BATCH']
    header = f"{'config':<14}" + ''.join(f"{k[:26]:<28}" for k in fixture_keys)
    print(header)
    for name, _ in configs:
        row = f"{name:<14}"
        for fk in fixture_keys:
            runs = results[name].get(fk, [])
            if not runs:
                row += f"{'-':<28}"
                continue
            evs = [c['events'] for c, _m in runs]
            scs = [c['schedule_changes'] for c, _m in runs]
            row += f"{f'ev {min(evs)}-{max(evs)} sc {min(scs)}-{max(scs)}':<28}"
        print(row)

    print('\n===== VERDICTS =====')
    exit_code = 0
    # F2 is the sharpest systematic-leak detector: zero closures, so the
    # closure prompt has NOTHING to route — any event drop vs all_off that
    # holds across every trial is the mechanism.
    for cfg in ('closure_only', 'all_on'):
        base = results.get('all_off', {}).get('F2_six_bullets_zero_closures')
        test = results.get(cfg, {}).get('F2_six_bullets_zero_closures')
        if base and test:
            b = [c['events'] for c, _m in base]
            t = [c['events'] for c, _m in test]
            if max(t) < min(b):
                print(f"SYSTEMATIC LOSS: {cfg} F2 events {t} vs all_off {b} "
                      f"— every trial below the all_off floor on a fixture "
                      f"with no closures to route.")
                exit_code = 1
            else:
                print(f"ok: {cfg} F2 events {t} vs all_off {b} — no drop "
                      f"beyond trial variance.")
    # Date-loss check everywhere: a demanded date covered by NO surface.
    for name, _ in configs:
        for fk, runs in results[name].items():
            for i, (_c, missing) in enumerate(runs):
                if missing:
                    print(f"DATE LOST: {name} t{i} {fk} missing {missing}")
                    exit_code = 1
    if exit_code == 0:
        print('No systematic loss and no lost dates on this corpus. If the '
              'audit delta persists, it is variance — pin temperature or '
              're-baseline with repeated runs.')
    if args.json_out:
        with open(args.json_out, 'w') as fh:
            json.dump(raw_dump, fh, indent=1, default=str)
        print(f"raw results -> {args.json_out}")
    return exit_code


if __name__ == '__main__':
    sys.exit(main())
