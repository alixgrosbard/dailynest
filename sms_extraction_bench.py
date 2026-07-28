"""
Extraction test-bench for user-submitted SMS content.

WHY THIS EXISTS (consultant audit, 2026-07-28). The founder was the only
oracle for extraction quality. Every SMS test INJECTS the parsed result
(tests/test_sms_photo_capture.py `_run(..., parsed, ...)`), so the suite
proves the plumbing and can never catch an extraction regression — the
camp newsletter returned 2 of 4 dated items three separate times and CI
was green throughout. Worse, the "fix" was guarded by
`assert 'EXTRACT EVERY DATED ITEM' in header`, which asserts the prompt
contains a sentence I wrote, not that four dates produce four items.

This runs the REAL ClaudeParser (user_submitted=True, exactly as inbound
SMS builds it) over frozen transcriptions of the founder's actual
screenshots, and checks EVERY expected date came back. It runs
server-side via /admin/sms/extraction-bench, where ANTHROPIC_API_KEY
lives — so a prompt change is proven BEFORE it reaches her phone.

Read-only: builds a parser, parses text, compares. Writes nothing, sends
nothing, touches no user state.
"""

import json
import os


# Frozen transcriptions of REAL founder screenshots + what MUST come back.
# expect_dates is the contract: every one of these must appear on some
# extracted item. Extra items are fine (over-extraction is cheap); a
# missing date is the failure that costs trust.
CASES = [
    {
        'name': 'camp_newsletter_4_dates',
        'note': "Founder screenshot 2026-07-26. Returned 2 of 4 THREE times.",
        'text': (
            "Riverside Day Camp\n"
            "Week 6 Newsletter\n\n"
            "What a week! The campers built rockets and only two landed in "
            "the pond.\n\n"
            "Coming up\n\n"
            "- Visiting Day is Sunday, August 9 - gates open 10am\n"
            "- Color War kicks off Tuesday, August 11\n"
            "- Last day of camp: Friday, August 14\n\n"
            "Action required: The medication form is due back by Monday, "
            "August 3. Campers without it cannot attend the overnight."),
        'expect_dates': ['2026-08-03', '2026-08-09', '2026-08-11',
                         '2026-08-14'],
    },
    {
        'name': 'spirit_week_5_days',
        'note': 'Five theme days, each on its own weekday.',
        'text': (
            "MAPLE GROVE ELEMENTARY\n"
            "Spirit Week\n"
            "September 14 - 18\n"
            "Monday: Pajama Day - wear PJs to school\n"
            "Tuesday: Crazy Hair Day\n"
            "Wednesday: Jersey Day - favorite team\n"
            "Thursday: Twin Day - pair up with a friend\n"
            "Friday: School Colors - green and gold\n"
            "Note: Friday is also an early dismissal at 12:15 for staff "
            "development."),
        'expect_dates': ['2026-09-14', '2026-09-15', '2026-09-16',
                         '2026-09-17', '2026-09-18'],
    },
    {
        'name': 'bake_sale_two_days',
        'note': "Founder's typed note. Two to-dos, two different days.",
        'text': ("Bake sale - ethical culture\n"
                 "Monday - bring cupcakes\n"
                 "Tuesday- bring brownies"),
        'expect_dates': [],          # relative days; count-only below
        'expect_min_items': 2,
    },
    {
        'name': 'carpool_thread_time_change',
        'note': 'Conversation screenshot. Must not be skipped as chatter.',
        'text': ("Soccer Carpool (4)\n\n"
                 "Yesterday 7:41 PM\n\n"
                 "Reminder: practice moves to Thursday this week, field 4 "
                 "at Riverside\n\n"
                 "5:30 not 5:00! Coach has a conflict\n\n"
                 "got it, I can drive Thursday\n\n"
                 "Amazing. Also they need shin guards, a few kids forgot "
                 "last time"),
        'expect_dates': [],
        'expect_min_items': 2,       # the practice change + shin guards
    },
]


def _extracted_dates(parsed: dict) -> list:
    out = []
    for key, field in (('events', 'date'), ('schedule_changes', 'date'),
                       ('action_items', 'deadline'),
                       ('items_to_bring', 'date_needed')):
        for it in (parsed.get(key) or []):
            if isinstance(it, dict):
                d = (it.get(field) or '')[:10]
                if d:
                    out.append(d)
    return out


def _count_items(parsed: dict) -> int:
    return sum(len(parsed.get(k) or []) for k in
               ('events', 'action_items', 'schedule_changes',
                'items_to_bring'))


def _titles(parsed: dict) -> list:
    out = []
    for key, fields in (('events', ('title',)),
                        ('schedule_changes', ('change',)),
                        ('action_items', ('task',)),
                        ('items_to_bring', ('item',))):
        for it in (parsed.get(key) or []):
            if isinstance(it, dict):
                t = next((it.get(f) for f in fields if it.get(f)), '')
                if t:
                    out.append(t)
    return out


def run_bench(db, user, only=None, parser_factory=None) -> dict:
    """Parse every case with the REAL user-submitted parser and report
    pass/fail per case. parser_factory is an injectable seam so the unit
    test can run offline; production passes None and gets the real one."""
    results = []
    for case in CASES:
        if only and case['name'] != only:
            continue
        email = {
            'id': f"bench-{case['name']}",
            'gmail_id': f"bench-{case['name']}",
            'subject': 'Text from you',
            'body': case['text'],
            'sender': 'bench',
            'source_sender': 'bench',
        }
        try:
            if parser_factory is not None:
                parser = parser_factory(user, db)
            else:
                from forward_in import _default_parser
                parser = _default_parser(
                    db, user, user.get('timezone') or 'America/New_York')
            parsed = parser.parse_emails([email]) or {}
        except Exception as e:                        # noqa: BLE001
            results.append({'case': case['name'], 'passed': False,
                            'error': f'{type(e).__name__}: {e}'})
            continue

        got_dates = _extracted_dates(parsed)
        missing = [d for d in (case.get('expect_dates') or [])
                   if d not in got_dates]
        n = _count_items(parsed)
        min_items = case.get('expect_min_items',
                             len(case.get('expect_dates') or []))
        passed = (not missing) and n >= min_items
        results.append({
            'case': case['name'],
            'note': case.get('note', ''),
            'passed': passed,
            'items': n,
            'expected_min_items': min_items,
            'expected_dates': case.get('expect_dates') or [],
            'got_dates': sorted(set(got_dates)),
            'missing_dates': missing,
            'titles': _titles(parsed),
        })

    passed = sum(1 for r in results if r.get('passed'))
    return {
        'ok': True,
        'passed': passed,
        'failed': len(results) - passed,
        'verdict': 'PASS' if passed == len(results) else 'FAIL',
        'results': results,
        'note': ('Runs the REAL parser (user_submitted=True) over frozen '
                 'founder screenshots. A missing date is the failure that '
                 'costs trust; extra items are acceptable.'),
    }
